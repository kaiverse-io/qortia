from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Coroutine
from typing import Any
from uuid import UUID

from fastapi import Depends, Header

from qortia.auth import AgentIdentity, require_agent
from qortia.db import get_main_pool, tenant_transaction
from qortia.embeddings import embed_query as _embed_query
from qortia.models import (
    OutcomeRequest,
    OutcomeResponse,
    RecallRequest,
    RecallResponse,
    RecallResult,
)
from qortia.recall._queries import (
    _bm25_knowledge,
    _bm25_org,
    _bm25_private,
    _recall_decisions,
    _recall_episodic,
    _recall_lessons,
    _recall_short_term,
    _vector_knowledge,
    _vector_org,
    _vector_private,
    router,
)
from qortia.recall_helpers import (
    _apply_char_budget,
    _keyword_boost,
    _mmr,
    _resolve_max_chars,
    _rrf_fuse,
)
from qortia.recall_rerank import _bfs_entity_traversal, _llm_rerank

logger = logging.getLogger(__name__)
_BACKGROUND_TASKS: set[asyncio.Task[object]] = set()


def _spawn_background_task(coro: Coroutine[Any, Any, Any]) -> asyncio.Task[object]:
    task: asyncio.Task[object] = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


# ── Type-routed strategies ───────────────────────────────────


async def _record_recall_access(
    results: list[RecallResult],
    tenant_id: UUID,
    agent_id: UUID,
    memory_clearance_order: int = 2,
    agent_division: str = "all",
) -> None:
    by_table: dict[str, list[str]] = defaultdict(list)
    for r in results:
        table = (
            "hindsight_memories"
            if r.scope == "private"
            else "org_memory"
            if r.scope == "org"
            else "org_knowledge"
        )
        by_table[table].append(r.id)
    try:
        async with tenant_transaction(
            get_main_pool(),
            tenant_id,
            agent_id,
            memory_clearance_order=memory_clearance_order,
            agent_division=agent_division,
        ) as conn:
            for table, ids in by_table.items():
                await conn.execute(
                    f"""
                    UPDATE {table}
                    SET recall_count = recall_count + 1,
                        last_recalled_at = now()
                    WHERE id = ANY($1::uuid[])
                      AND tenant_id = $2
                    """,  # noqa: S608
                    ids,
                    tenant_id,
                )
    except Exception as exc:  # noqa: BLE001 -- graceful recall stage fallback
        logger.warning({"event": "recall_access_tracking_failed", "error": str(exc)})
        try:
            from qortia.telemetry import qortia_recall_degraded

            qortia_recall_degraded.add(
                1, {"reason": "access_failed", "qortia.tenant_id": str(tenant_id)}
            )
        except Exception:  # noqa: S110, BLE001 -- metrics emission must not mask access-log failure
            pass


@router.post("/v1/outcome", response_model=OutcomeResponse)
async def report_outcome(
    body: OutcomeRequest,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
) -> OutcomeResponse:
    """ADR-125 Phase 2, exposed over HTTP. `_record_work_order_outcome` decays
    confidence_multiplier on every memory `X-Work-Order-Id` implicated on
    `/v1/recall` (Phase 1) -- the only thing that ever calls it was, until
    this endpoint, a unit test. In the platform this was ported from, the
    caller was a separate work-orders service's router; Qortia standalone
    owns no such concept, so any caller correlating its own task/work-order
    lifecycle with recalls it made can report the outcome directly."""
    from qortia.common import assert_agent_active

    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=agent.clearance_order,
        agent_division=agent.division,
    ) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)

    await _record_work_order_outcome(
        work_order_id=body.work_order_id,
        tenant_id=agent.tenant_id,
        agent_id=agent.agent_id,
        outcome=body.outcome,
        memory_clearance_order=agent.clearance_order,
        agent_division=agent.division,
    )
    return OutcomeResponse(work_order_id=str(body.work_order_id), outcome=body.outcome)


async def _record_work_order_outcome(
    work_order_id: UUID,
    tenant_id: UUID,
    agent_id: UUID,
    outcome: str,  # "SUCCESS" | "MINOR_FAILURE" | "CRITICAL_FAILURE"
    memory_clearance_order: int = 2,
    agent_division: str = "all",
) -> None:
    """Record WO outcome and decay confidence_multiplier on implicated memories.

    ADR-125 Phase 2.
    """
    multipliers = {"SUCCESS": 1.05, "MINOR_FAILURE": 0.85, "CRITICAL_FAILURE": 0.60}
    multiplier = multipliers.get(outcome, 1.0)

    try:
        async with tenant_transaction(
            get_main_pool(),
            tenant_id,
            agent_id,
            memory_clearance_order=memory_clearance_order,
            agent_division=agent_division,
        ) as conn:
            # Fetch implicated memory IDs from session reads
            rows = await conn.fetch(
                "SELECT DISTINCT memory_id FROM qortia_session_reads "
                "WHERE work_order_id = $1 AND tenant_id = $2",
                work_order_id,
                tenant_id,
            )
            memory_ids = [str(r["memory_id"]) for r in rows]
            memory_count = len(memory_ids)

            # Update confidence_multiplier on each implicated memory (floor 0.10, cap 1.0)
            if memory_ids:
                await conn.execute(
                    """
                    UPDATE hindsight_memories
                    SET confidence_multiplier =
                        GREATEST(0.10, LEAST(1.0, confidence_multiplier * $1))
                    WHERE id = ANY($2::uuid[]) AND tenant_id = $3
                    """,
                    multiplier,
                    memory_ids,
                    tenant_id,
                )

            # Insert outcome record (ON CONFLICT DO NOTHING — idempotent)
            await conn.execute(
                """
                INSERT INTO qortia_outcome_records
                    (tenant_id, agent_id, work_order_id, outcome, memory_count)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (work_order_id) DO NOTHING
                """,
                tenant_id,
                agent_id,
                work_order_id,
                outcome,
                memory_count,
            )
    except Exception as exc:  # noqa: BLE001 -- graceful recall stage fallback
        logger.warning({"event": "outcome_record_failed", "error": str(exc)})


async def _log_session_reads(
    results: list[RecallResult],
    tenant_id: UUID,
    agent_id: UUID,
    work_order_id: UUID,
    memory_clearance_order: int = 2,
    agent_division: str = "all",
) -> None:
    """Fire-and-forget: log recalled private memory IDs against the work order (ADR-125 Phase 1)."""
    private_ids = [r.id for r in results if r.scope == "private"]
    if not private_ids:
        return
    try:
        async with tenant_transaction(
            get_main_pool(),
            tenant_id,
            agent_id,
            memory_clearance_order=memory_clearance_order,
            agent_division=agent_division,
        ) as conn:
            await conn.execute(
                """
                INSERT INTO qortia_session_reads
                    (tenant_id, agent_id, work_order_id, memory_id)
                SELECT $1, $2, $3, unnest($4::uuid[])
                """,
                tenant_id,
                agent_id,
                work_order_id,
                private_ids,
            )
    except Exception as exc:  # noqa: BLE001 -- graceful recall stage fallback
        logger.warning({"event": "session_reads_log_failed", "error": str(exc)})


# ── POST /v1/recall ──────────────────────────────────────────


async def _hybrid_recall_pipeline(  # noqa: C901
    body: RecallRequest,
    agent: AgentIdentity,
    clearance_order: int,
    agent_division: str,
) -> list[RecallResult]:
    """Full hybrid search pipeline: BM25+vector across scopes, entity graph
    boost, BFS traversal, MMR/RRF fusion, and cross-memory link expansion."""
    query_embedding = await _embed_query(body.query, agent.tenant_id, lang=body.lang or "en")
    tasks = []

    if body.scope in ("private", "all", "archive"):
        tasks.append(_bm25_private(body, agent))
        if query_embedding:
            tasks.append(_vector_private(body, agent, query_embedding))

    if body.scope in ("org", "all"):
        tasks.append(_bm25_org(body, agent, clearance_order, agent_division))
        if query_embedding:
            tasks.append(_vector_org(body, agent, query_embedding, clearance_order, agent_division))

    if body.scope in ("knowledge", "all"):
        tasks.append(_bm25_knowledge(body, agent, clearance_order, agent_division))
        if query_embedding:
            tasks.append(
                _vector_knowledge(body, agent, query_embedding, clearance_order, agent_division)
            )

    result_sets = await asyncio.gather(*tasks, return_exceptions=True)

    memory_results: list[RecallResult] = []
    knowledge_candidates: list[RecallResult] = []

    for rs in result_sets:
        if isinstance(rs, Exception):
            logger.warning({"event": "recall_search_error", "error": str(rs)})
            try:
                from qortia.telemetry import (
                    qortia_recall_degraded,
                )

                qortia_recall_degraded.add(
                    1,
                    {
                        "reason": "search_error",
                        "qortia.tenant_id": str(agent.tenant_id),
                    },
                )
            except Exception:  # noqa: S110, BLE001 -- metrics emission must not break recall loop
                pass
            continue
        for r in list(rs):  # type: ignore[arg-type]
            if r.scope == "knowledge":
                knowledge_candidates.append(r)
            else:
                memory_results.append(r)

    # ── Entity Graph Boost (The Obsidian Layer) ──
    from qortia.knowledge import extract_entities

    try:
        query_entities = extract_entities(body.query)
    except Exception:  # noqa: BLE001 -- graceful recall stage fallback
        query_entities = []
    entity_links: set[str] = set()
    top_entity_summary: str | None = None
    if query_entities:
        async with tenant_transaction(
            get_main_pool(),
            agent.tenant_id,
            agent.agent_id,
            memory_clearance_order=clearance_order,
            agent_division=agent_division,
        ) as conn:
            linked_rows = await conn.fetch(
                """
                SELECT unnest(linked_memory_ids) as mem_id, summary
                FROM qortia_entities
                WHERE tenant_id = $1
                  AND (agent_id IS NULL OR agent_id = $2)
                  AND entity_text = ANY($3::text[])
                  AND max_clearance_order <= $4
            """,
                agent.tenant_id,
                agent.agent_id,
                query_entities,
                clearance_order,
            )
            entity_links = {str(r["mem_id"]) for r in linked_rows}
            top_entity_summary = next((r["summary"] for r in linked_rows if r["summary"]), None)

    fused_memory = _rrf_fuse(memory_results, entity_links=entity_links)

    # 2-hop BFS traversal — surfaces memories reachable via entity co-occurrence
    if entity_links and query_embedding:
        async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
            seed_rows = await conn.fetch(
                """
                SELECT id FROM qortia_entities
                WHERE tenant_id = $1
                  AND (agent_id IS NULL OR agent_id = $2)
                  AND entity_text = ANY($3::text[])
                  AND max_clearance_order <= $4
                """,
                agent.tenant_id,
                agent.agent_id,
                query_entities,
                clearance_order,
            )
        seed_ids = [r["id"] for r in seed_rows]
        bfs_boosts = await _bfs_entity_traversal(
            query_embedding, seed_ids, agent.tenant_id, agent.agent_id
        )
        if bfs_boosts:
            # Merge BFS boosts into entity_links for a second RRF pass
            combined_links = entity_links | set(bfs_boosts.keys())
            fused_memory = _rrf_fuse(memory_results, entity_links=combined_links)

    if query_embedding and knowledge_candidates:
        for kc in knowledge_candidates:
            boost = _keyword_boost(body.query, kc.content)
            kc._score = kc._score * (1.0 + boost)
        knowledge_results = _mmr(
            query_embedding=query_embedding,
            candidates=knowledge_candidates,
            min_score=0.30,
        )
    else:
        knowledge_results = knowledge_candidates[:4]

    # Cross-memory link expansion (16i) — expand top-5 fused results with linked memories
    if fused_memory and query_embedding:
        from qortia.links import _expand_with_links

        fused_memory = await _expand_with_links(fused_memory, agent.tenant_id, agent.agent_id)

    results = fused_memory + knowledge_results

    # Attach entity summary to the top result if available
    if top_entity_summary and results:
        results[0].entity_summary = top_entity_summary

    return results


@router.post("/v1/recall", response_model=RecallResponse)
async def recall(  # noqa: C901
    body: RecallRequest,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
    x_work_order_id: str | None = Header(default=None, alias="X-Work-Order-Id"),
) -> RecallResponse:
    from qortia.common import assert_agent_active

    clearance_order, agent_division = agent.clearance_order, agent.division

    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=clearance_order,
        agent_division=agent_division,
    ) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)

    results: list[RecallResult] = []

    if body.type == "decision":
        results = await _recall_decisions(body, agent)
    elif body.type == "lesson":
        results = await _recall_lessons(body, agent)
    elif body.type == "episodic":
        results = await _recall_episodic(body, agent)
    elif body.type == "short_term":
        results = await _recall_short_term(body, agent)
    else:
        results = await _hybrid_recall_pipeline(body, agent, clearance_order, agent_division)

    if body.rerank and len(results) >= 2:
        results = await _llm_rerank(body.query, results, agent)

    effective_max_chars = _resolve_max_chars(body.max_chars)
    if effective_max_chars > 0:
        # After rerank, so the budget is applied to final order, not pre-rerank
        # order — and before the access-recording/session-log side effects
        # below, so they only touch what's actually returned. A result dropped
        # here was never shown to the caller; recording recall_count/
        # last_recalled_at on it anyway would inflate its future ranking for
        # an access that didn't happen.
        results = _apply_char_budget(results, effective_max_chars)

    async def _safe_record_recall_access() -> None:
        try:
            await _record_recall_access(
                results,
                agent.tenant_id,
                agent.agent_id,
                memory_clearance_order=clearance_order,
                agent_division=agent_division,
            )
        except Exception as exc:  # noqa: BLE001 -- background access logging must not crash
            logger.warning({"event": "recall_access_record_failed", "error": str(exc)})

    _spawn_background_task(_safe_record_recall_access())

    if isinstance(x_work_order_id, str) and x_work_order_id:
        try:
            wo_uuid = UUID(x_work_order_id)
        except ValueError:
            wo_uuid = None
        if wo_uuid is not None:

            async def _safe_log_session_reads() -> None:
                await _log_session_reads(
                    results,
                    agent.tenant_id,
                    agent.agent_id,
                    wo_uuid,
                    memory_clearance_order=clearance_order,
                    agent_division=agent_division,
                )

            _spawn_background_task(_safe_log_session_reads())

    logger.info(
        {
            "event": "recall_executed",
            "agent_id": str(agent.agent_id),
            "qortia.tenant_id": str(agent.tenant_id),
            "scope": body.scope,
            "result_count": len(results),
            "work_order_id": x_work_order_id if isinstance(x_work_order_id, str) else None,
        }
    )

    return RecallResponse(results=results)
