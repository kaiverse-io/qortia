from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter

from qortia import config
from qortia.auth import get_litellm_key
from qortia.db import get_main_pool, tenant_transaction
from qortia.embeddings import embed_text as _get_embedding
from qortia.embeddings import validate_embedding_config as validate_embedding_dimensions
from qortia.entity_graph import (
    _maybe_dedup_memory,
    _populate_graph_batch,
)
from qortia.entity_graph import (
    _maybe_update_entity_summary as _maybe_update_entity_summary,
)
from qortia.entity_graph import (
    _update_entity_summary as _update_entity_summary,
)

# Re-export for callers/tests that historically imported from reflect.
__all__ = ("validate_embedding_dimensions",)

from qortia.reflect._core import (
    EMBEDDING_BATCH_SIZE,
    _call_litellm_reflect,
    _write_reflections,
)

logger = logging.getLogger(__name__)
router = APIRouter()


async def run_archival_task() -> None:
    while True:
        await asyncio.sleep(86400 * 7)  # weekly
        await _archive_old_episodic_memories()
        await _purge_expired_short_term_memories()


async def _archive_old_episodic_memories() -> None:
    try:
        async with get_main_pool().acquire() as conn:
            result = await conn.execute(
                """
                UPDATE hindsight_memories
                SET tier = 'archive'
                WHERE type = 'episodic'
                  AND tier = 'active'
                  AND created_at < now() - interval '30 days'
                  AND importance < 0.4
                  AND recall_count < 3
                """
            )
            archived = int(result.split()[-1])
            if archived > 0:
                logger.info({"event": "memories_archived", "count": archived})
    except Exception as exc:
        logger.warning({"event": "archival_task_failed", "error": str(exc)})


async def _purge_expired_short_term_memories() -> None:
    try:
        async with get_main_pool().acquire() as conn:
            result = await conn.execute(
                """
                DELETE FROM hindsight_memories
                WHERE type = 'short_term' AND expires_at < now()
                """
            )
            purged = int(result.split()[-1])
            if purged > 0:
                logger.info({"event": "short_term_memories_purged", "count": purged})
    except Exception as exc:
        logger.warning({"event": "short_term_purge_failed", "error": str(exc)})


# ── Embedding worker ─────────────────────────────────────────


async def run_embedding_worker() -> None:
    while True:
        await asyncio.sleep(10)
        await _process_embedding_batch()
        await _populate_graph_batch()


async def _process_embedding_batch() -> None:
    # Step 1: claim rows outside a long-held transaction
    rows: list[dict] = []  # type: ignore[type-arg]
    async with get_main_pool().acquire() as conn:
        async with conn.transaction():
            hindsight = await conn.fetch(
                """
                SELECT id, tenant_id, agent_id, content AS text_to_embed, lang,
                       'hindsight_memories' AS tbl
                FROM hindsight_memories
                WHERE embedding IS NULL AND embedding_attempts < 3
                ORDER BY tenant_id, created_at ASC
                LIMIT $1
                FOR UPDATE SKIP LOCKED
            """,
                EMBEDDING_BATCH_SIZE,
            )

            org_mem = await conn.fetch(
                """
                SELECT id, tenant_id, content AS text_to_embed, lang, 'org_memory' AS tbl
                FROM org_memory
                WHERE embedding IS NULL AND embedding_attempts < 3
                ORDER BY tenant_id, created_at ASC
                LIMIT $1
                FOR UPDATE SKIP LOCKED
            """,
                EMBEDDING_BATCH_SIZE,
            )

            org_know = await conn.fetch(
                """
                SELECT id, tenant_id, index_summary AS text_to_embed, lang, 'org_knowledge' AS tbl
                FROM org_knowledge
                WHERE embedding IS NULL AND embedding_attempts < 3
                ORDER BY tenant_id, created_at ASC
                LIMIT $1
                FOR UPDATE SKIP LOCKED
            """,
                EMBEDDING_BATCH_SIZE,
            )

            entities = await conn.fetch(
                """
                SELECT id, tenant_id, entity_text AS text_to_embed, 'qortia_entities' AS tbl
                FROM qortia_entities
                WHERE embedding IS NULL AND embedding_attempts < 3
                ORDER BY tenant_id, created_at ASC
                LIMIT $1
                FOR UPDATE SKIP LOCKED
            """,
                EMBEDDING_BATCH_SIZE,
            )

            rows = [
                dict(r) for r in list(hindsight) + list(org_mem) + list(org_know) + list(entities)
            ]

    # Group by tenant_id (standalone: one configured LiteLLM key; batch stays per-tenant)
    from collections import defaultdict

    rows_by_tenant = defaultdict(list)
    for row in rows:
        rows_by_tenant[str(row["tenant_id"])].append(row)

    for tenant_id_str, tenant_rows in rows_by_tenant.items():
        try:
            litellm_key = await get_litellm_key(tenant_id_str)
        except Exception as exc:
            logger.error(
                {
                    "event": "embedding_key_fetch_failed",
                    "tenant_id": tenant_id_str,
                    "error": str(exc),
                }
            )
            continue
        for row in tenant_rows:
            await _embed_single_row(row, litellm_key)


async def _embed_single_row(row: dict, litellm_key: str) -> None:  # type: ignore[type-arg]
    if not row.get("text_to_embed"):
        return
    # G5: skip embedding for short_term — BM25-only; embedding wastes storage (ADR-105)
    if row.get("tbl") == "hindsight_memories" and row.get("type") == "short_term":
        logger.info(
            {
                "event": "embedding_skipped",
                "reason": "short_term_mrl",
                "memory_id": str(row["id"]),
            }
        )
        return
    try:
        embedding = await _get_embedding(
            row["text_to_embed"],
            litellm_key,
            tenant_id=str(row["tenant_id"]),
        )
        async with get_main_pool().acquire() as conn:
            await conn.execute(
                f"UPDATE {row['tbl']} SET embedding = $1::vector WHERE id = $2",  # noqa: S608
                str(embedding),
                row["id"],
            )
        # Cross-memory linking (16i) — only for hindsight_memories
        if row["tbl"] == "hindsight_memories":
            from qortia.links import _find_similar_memories, _upsert_memory_links

            similar = await _find_similar_memories(
                memory_id=row["id"],
                embedding=embedding,
                tenant_id=row["tenant_id"],
                agent_id=row["agent_id"],
            )
            await _upsert_memory_links(row["id"], similar, row["tenant_id"])
            # G3: post-embed dedup for episodic/experiential only (ADR-105)
            if row.get("type") in ("episodic", "experiential"):
                await _maybe_dedup_memory(
                    row["id"], embedding, row["tenant_id"], row["agent_id"], row["type"]
                )
    except Exception as exc:
        async with get_main_pool().acquire() as conn:
            await conn.execute(
                f"UPDATE {row['tbl']} SET embedding_attempts = embedding_attempts + 1 "  # noqa: S608
                "WHERE id = $1",
                row["id"],
            )
            attempts = await conn.fetchval(
                f"SELECT embedding_attempts FROM {row['tbl']} WHERE id = $1",  # noqa: S608
                row["id"],
            )
        if attempts and attempts >= 3:
            logger.warning(
                {
                    "event": "embedding_failed",
                    "table": row["tbl"],
                    "row_id": str(row["id"]),
                    "attempts": attempts,
                    "error": str(exc),
                }
            )


# ── Background reflection trigger ────────────────────────────


async def run_background_reflection_trigger() -> None:
    """Supervised background task: triggers reflection for agents idle > window
    that have accumulated at least `reflection_threshold` new episodic memories."""
    while True:
        await asyncio.sleep(config.settings.idle_reflection_interval_s)
        await _trigger_idle_reflections()


async def _trigger_idle_reflections() -> None:
    try:
        async with get_main_pool().acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT a.id AS agent_id, a.tenant_id
                FROM qortia_agents a
                WHERE a.status = 'active'
                  AND a.reflection_counter >= $1
                  AND a.updated_at < now() - ($2 * interval '1 hour')
                  AND EXISTS (
                      SELECT 1 FROM hindsight_memories hm
                      WHERE hm.agent_id = a.id
                      LIMIT 1
                  )
                LIMIT 50
                """,
                config.settings.reflection_threshold,
                config.settings.idle_reflection_window_h,
            )
        for row in rows:
            await _reflect_agent(UUID(str(row["agent_id"])), UUID(str(row["tenant_id"])))
    except Exception as exc:
        logger.warning({"event": "idle_reflection_trigger_failed", "error": str(exc)})


async def _reflect_agent(agent_id: UUID, tenant_id: UUID) -> None:
    """Run reflection for a single agent from the background trigger.

    Mirrors the HTTP /v1/reflect endpoint logic but accepts raw UUIDs rather than
    an AgentIdentity so it can be called without an inbound JWT context.
    """
    from qortia.remember import _fetch_agent_clearance

    try:
        clearance_order, agent_division = await _fetch_agent_clearance(agent_id, tenant_id)
        recent: list[dict[str, Any]] = []
        existing: list[dict[str, Any]] = []

        async with tenant_transaction(
            get_main_pool(),
            tenant_id,
            agent_id,
            memory_clearance_order=clearance_order,
            agent_division=agent_division,
        ) as conn:
            status = await conn.fetchval(
                "SELECT status FROM qortia_agents WHERE id = $1 AND tenant_id = $2",
                agent_id,
                tenant_id,
            )
            if status != "active":
                return

            recent = await conn.fetch(
                """
                SELECT content FROM hindsight_memories
                WHERE agent_id = $1
                  AND type IN ('episodic', 'experiential')
                  AND tier = 'active'
                  AND (expires_at IS NULL OR expires_at > now())
                  AND created_at > now() - interval '7 days'
                ORDER BY created_at DESC LIMIT 30
                """,
                agent_id,
            )
            existing = await conn.fetch(
                """
                SELECT id, type, content, embedding FROM hindsight_memories
                WHERE agent_id = $1
                  AND type IN ('mental_model', 'lesson')
                  AND is_consolidated = true
                ORDER BY importance DESC
                """,
                agent_id,
            )

        if not recent:
            return  # nothing to reflect on

        model = config.settings.rerank_model
        if not model:
            # Silent, matching the line above — an automatic loop over up to
            # 50 agents per trigger cycle has no caller to report an error
            # to, and this is a static, global setting: logging it once per
            # eligible agent per cycle would just be repeated noise for one
            # unchanging fact. /v1/reflect (the explicit, caller-facing
            # path) raises instead — see its own guard for why the two
            # differ.
            return
        litellm_key = await get_litellm_key(str(tenant_id))

        reflections = await _call_litellm_reflect(
            model=model,
            recent=[r["content"] for r in recent],
            existing=[
                {"id": str(r["id"]), "type": r["type"], "content": r["content"]} for r in existing
            ],
            litellm_key=litellm_key,
            agent_id=agent_id,
            tenant_id=tenant_id,
        )

        existing_embeddings: dict[str, list[float] | None] = {
            str(r["id"]): list(r["embedding"]) if r.get("embedding") else None for r in existing
        }
        new_embeddings: dict[int, list[float] | None] = {}
        for i, r in enumerate(reflections):
            if r["action"] in ("CREATE", "UPDATE"):
                try:
                    new_embeddings[i] = await _get_embedding(r["content"], litellm_key)
                except Exception as exc:
                    logger.warning({"event": "reflect_embed_failed", "error": str(exc)})
                    new_embeddings[i] = None

        await _write_reflections(
            agent_id=agent_id,
            tenant_id=tenant_id,
            reflections=reflections,
            new_embeddings=new_embeddings,
            existing_embeddings=existing_embeddings,
            existing=list(existing),
            clearance_order=clearance_order,
            agent_division=agent_division,
        )
    except Exception as exc:
        logger.warning(
            {
                "event": "background_reflect_failed",
                "qortia.agent_id": str(agent_id),
                "qortia.tenant_id": str(tenant_id),
                "error": str(exc),
            }
        )
