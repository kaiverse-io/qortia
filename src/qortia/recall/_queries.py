from __future__ import annotations

import logging

from fastapi import APIRouter

from qortia import config
from qortia.auth import AgentIdentity
from qortia.db import get_main_pool, tenant_transaction
from qortia.embeddings import embed_query as _embed_query
from qortia.models import (
    RecallRequest,
    RecallResult,
)
from qortia.recall_helpers import (
    _bm25_normalization,
    _entity_filter_clause,
    _lang_filter_clause,
    _sort_by_importance,
    _temporal_filter_clause,
    _to_result,
    _type_filter_clause,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Type-routed strategies ───────────────────────────────────


async def _recall_decisions(body: RecallRequest, agent: AgentIdentity) -> list[RecallResult]:
    if body.scope not in ("private", "all", "archive"):
        return []
    tier_clause = "AND tier = 'archive'" if body.scope == "archive" else "AND tier = 'active'"
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=3)
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        norm = _bm25_normalization(body.query)
        rows = await conn.fetch(
            f"""
            SELECT id, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   ts_rank_cd(content_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM hindsight_memories
            WHERE agent_id = $2
              AND type = 'decision'
              AND content_tsv @@ plainto_tsquery('simple', $1)
              {tier_clause}
              AND (expires_at IS NULL OR expires_at > now())
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
            ORDER BY rank DESC, created_at DESC
            LIMIT 10
        """,  # noqa: S608
            body.query,
            agent.agent_id,
            *entity_params,
        )
    return _sort_by_importance([_to_result(dict(r), "private") for r in rows])


async def _recall_lessons(body: RecallRequest, agent: AgentIdentity) -> list[RecallResult]:
    if body.scope not in ("private", "all", "archive"):
        return []
    tier_clause = "AND tier = 'archive'" if body.scope == "archive" else "AND tier = 'active'"
    query_embedding = await _embed_query(body.query, agent.tenant_id, lang=body.lang or "en")
    if query_embedding is None:
        return []
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=3)
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   1 - (embedding <=> $1::vector) AS score
            FROM hindsight_memories
            WHERE agent_id = $2
              AND type = 'lesson'
              AND embedding IS NOT NULL
              {tier_clause}
              AND (expires_at IS NULL OR expires_at > now())
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
            ORDER BY embedding <=> $1::vector
            LIMIT 10
        """,  # noqa: S608
            str(query_embedding),
            agent.agent_id,
            *entity_params,
        )
    return _sort_by_importance(
        [_to_result(dict(r), "private") for r in rows if (r.get("score") or 0) >= 0.35]
    )


async def _recall_episodic(body: RecallRequest, agent: AgentIdentity) -> list[RecallResult]:
    if body.scope not in ("private", "all", "archive"):
        return []
    tier_clause = "AND tier = 'archive'" if body.scope == "archive" else "AND tier = 'active'"
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=3)
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        norm = _bm25_normalization(body.query)
        rows = await conn.fetch(
            f"""
            SELECT id, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   ts_rank_cd(content_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM hindsight_memories
            WHERE agent_id = $2
              AND type = 'episodic'
              AND (
                content_tsv @@ plainto_tsquery('simple', $1)
                OR created_at > now() - interval '7 days'
              )
              {tier_clause}
              AND (expires_at IS NULL OR expires_at > now())
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
            ORDER BY
                CASE WHEN content_tsv @@ plainto_tsquery('simple', $1) THEN 0 ELSE 1 END,
                rank DESC,
                created_at DESC
            LIMIT 10
        """,  # noqa: S608
            body.query,
            agent.agent_id,
            *entity_params,
        )
    return _sort_by_importance([_to_result(dict(r), "private") for r in rows])


async def _recall_short_term(body: RecallRequest, agent: AgentIdentity) -> list[RecallResult]:
    # short_term memories are always in active tier — archive scope is meaningless
    if body.scope == "archive":
        raise ValueError("scope='archive' is not supported for type='short_term'")
    if body.scope not in ("private", "all"):
        return []
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=3)
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        norm = _bm25_normalization(body.query)
        rows = await conn.fetch(
            f"""
            SELECT id, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   ts_rank_cd(content_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM hindsight_memories
            WHERE agent_id = $2
              AND type = 'short_term'
              AND content_tsv @@ plainto_tsquery('simple', $1)
              AND tier = 'active'
              AND (expires_at IS NULL OR expires_at > now())
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
            ORDER BY rank DESC, created_at DESC
            LIMIT 10
        """,  # noqa: S608
            body.query,
            agent.agent_id,
            *entity_params,
        )
    return _sort_by_importance([_to_result(dict(r), "private") for r in rows])


# ── Full hybrid pipeline ─────────────────────────────────────


async def _bm25_private(body: RecallRequest, agent: AgentIdentity) -> list[RecallResult]:
    tier_clause = "AND tier = 'archive'" if body.scope == "archive" else "AND tier = 'active'"
    # type param is $3; entity param shifts to $4 when type filter is active
    type_clause, type_params = _type_filter_clause(body.type, param=3)
    entity_clause, entity_params = _entity_filter_clause(
        body.entities, base_param=3 + len(type_params)
    )
    temporal_clause, temporal_params = _temporal_filter_clause(
        body.as_of, param=3 + len(type_params) + len(entity_params)
    )
    lang_clause, lang_params = _lang_filter_clause(
        body.lang,
        param=3 + len(type_params) + len(entity_params) + len(temporal_params),
    )
    limit = (
        config.settings.recall_private_result_limit * config.settings.recall_search_fetch_multiplier
    )
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        norm = _bm25_normalization(body.query)
        rows = await conn.fetch(
            f"""
            SELECT id, type, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier, valid_from, valid_until,
                   ts_rank_cd(content_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM hindsight_memories
            WHERE agent_id = $2
              AND content_tsv @@ plainto_tsquery('simple', $1)
              AND type != 'short_term'
              {tier_clause}
              AND (expires_at IS NULL OR expires_at > now())
              {type_clause}
              {entity_clause}
              {temporal_clause}
              {lang_clause}
            ORDER BY rank DESC LIMIT {limit}
        """,  # noqa: S608
            body.query,
            agent.agent_id,
            *type_params,
            *entity_params,
            *temporal_params,
            *lang_params,
        )
    return [_to_result(dict(r), "private") for r in rows]


async def _vector_private(
    body: RecallRequest, agent: AgentIdentity, qe: list[float]
) -> list[RecallResult]:
    tier_clause = "AND tier = 'archive'" if body.scope == "archive" else "AND tier = 'active'"
    # type param is $3; entity param shifts to $4 when type filter is active
    type_clause, type_params = _type_filter_clause(body.type, param=3)
    entity_clause, entity_params = _entity_filter_clause(
        body.entities, base_param=3 + len(type_params)
    )
    temporal_clause, temporal_params = _temporal_filter_clause(
        body.as_of, param=3 + len(type_params) + len(entity_params)
    )
    lang_clause, lang_params = _lang_filter_clause(
        body.lang,
        param=3 + len(type_params) + len(entity_params) + len(temporal_params),
    )
    limit = (
        config.settings.recall_private_result_limit * config.settings.recall_search_fetch_multiplier
    )
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, type, content, importance, created_at, recall_count, last_recalled_at,
                   confidence_multiplier, valid_from, valid_until,
                   1 - (embedding <=> $1::vector) AS score
            FROM hindsight_memories
            WHERE agent_id = $2
              AND embedding IS NOT NULL
              AND type != 'short_term'
              {tier_clause}
              AND (expires_at IS NULL OR expires_at > now())
              AND (valid_until IS NULL OR valid_until > now())
              {type_clause}
              {entity_clause}
              {temporal_clause}
              {lang_clause}
            ORDER BY embedding <=> $1::vector LIMIT {limit}
        """,  # noqa: S608
            str(qe),
            agent.agent_id,
            *type_params,
            *entity_params,
            *temporal_params,
            *lang_params,
        )
    return [_to_result(dict(r), "private") for r in rows]


async def _bm25_org(
    body: RecallRequest,
    agent: AgentIdentity,
    clearance_order: int,
    agent_division: str,
) -> list[RecallResult]:
    # Explicit clearance predicates: RLS tenant_visibility_read is bypassed by the
    # platform_write policy for qortia_platform (ADR-080 §0.8 fix).
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=5)
    lang_clause, lang_params = _lang_filter_clause(body.lang, param=5 + len(entity_params))
    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=clearance_order,
        agent_division=agent_division,
    ) as conn:
        norm = _bm25_normalization(body.query)
        limit = (
            config.settings.recall_org_result_limit * config.settings.recall_search_fetch_multiplier
        )
        rows = await conn.fetch(
            f"""
            SELECT id, type, content, NULL::float AS importance,
                   created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   ts_rank_cd(content_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM org_memory
            WHERE tenant_id = $2
              AND content_tsv @@ plainto_tsquery('simple', $1)
              AND ($3 >= (SELECT level_order FROM qortia_clearance_levels
                           WHERE level_name = org_memory.min_clearance))
              AND ($4 = ANY(audience) OR 'all' = ANY(audience))
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
              {lang_clause}
            ORDER BY rank DESC LIMIT {limit}
        """,  # noqa: S608
            body.query,
            agent.tenant_id,
            clearance_order,
            agent_division,
            *entity_params,
            *lang_params,
        )
    return [_to_result(dict(r), "org") for r in rows]


async def _vector_org(
    body: RecallRequest,
    agent: AgentIdentity,
    qe: list[float],
    clearance_order: int,
    agent_division: str,
) -> list[RecallResult]:
    entity_clause, entity_params = _entity_filter_clause(body.entities, base_param=5)
    lang_clause, lang_params = _lang_filter_clause(body.lang, param=5 + len(entity_params))
    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=clearance_order,
        agent_division=agent_division,
    ) as conn:
        limit = (
            config.settings.recall_org_result_limit * config.settings.recall_search_fetch_multiplier
        )
        rows = await conn.fetch(
            f"""
            SELECT id, type, content, NULL::float AS importance,
                   created_at, recall_count, last_recalled_at,
                   confidence_multiplier,
                   1 - (embedding <=> $1::vector) AS score
            FROM org_memory
            WHERE tenant_id = $2
              AND embedding IS NOT NULL
              AND ($3 >= (SELECT level_order FROM qortia_clearance_levels
                           WHERE level_name = org_memory.min_clearance))
              AND ($4 = ANY(audience) OR 'all' = ANY(audience))
              AND (valid_until IS NULL OR valid_until > now())
              {entity_clause}
              {lang_clause}
            ORDER BY embedding <=> $1::vector LIMIT {limit}
        """,  # noqa: S608
            str(qe),
            agent.tenant_id,
            clearance_order,
            agent_division,
            *entity_params,
            *lang_params,
        )
    return [_to_result(dict(r), "org") for r in rows]


async def _bm25_knowledge(
    body: RecallRequest,
    agent: AgentIdentity,
    clearance_order: int,
    agent_division: str,
) -> list[RecallResult]:
    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=clearance_order,
        agent_division=agent_division,
    ) as conn:
        norm = _bm25_normalization(body.query)
        limit = (
            config.settings.recall_knowledge_result_limit
            * config.settings.recall_search_fetch_multiplier
        )
        rows = await conn.fetch(
            f"""
            SELECT id, 'knowledge' AS type, content, NULL::float AS importance,
                   created_at, recall_count, last_recalled_at,
                   ts_rank_cd(index_tsv, plainto_tsquery('simple', $1), {norm}) AS rank
            FROM org_knowledge
            WHERE tenant_id = $2
              AND index_tsv @@ plainto_tsquery('simple', $1)
              AND ($3 >= (SELECT level_order FROM qortia_clearance_levels
                           WHERE level_name = org_knowledge.min_clearance))
              AND ($4 = ANY(audience) OR 'all' = ANY(audience))
            ORDER BY rank DESC LIMIT {limit}
        """,  # noqa: S608
            body.query,
            agent.tenant_id,
            clearance_order,
            agent_division,
        )
    return [_to_result(dict(r), "knowledge") for r in rows]


async def _vector_knowledge(
    body: RecallRequest,
    agent: AgentIdentity,
    qe: list[float],
    clearance_order: int,
    agent_division: str,
) -> list[RecallResult]:
    async with tenant_transaction(
        get_main_pool(),
        agent.tenant_id,
        agent.agent_id,
        memory_clearance_order=clearance_order,
        agent_division=agent_division,
    ) as conn:
        limit = (
            config.settings.recall_knowledge_result_limit
            * config.settings.recall_search_fetch_multiplier
        )
        rows = await conn.fetch(
            f"""
            SELECT id, 'knowledge' AS type, content, NULL::float AS importance,
                   created_at, recall_count, last_recalled_at,
                   1 - (embedding <=> $1::vector) AS score
            FROM org_knowledge
            WHERE tenant_id = $2
              AND embedding IS NOT NULL
              AND ($3 >= (SELECT level_order FROM qortia_clearance_levels
                           WHERE level_name = org_knowledge.min_clearance))
              AND ($4 = ANY(audience) OR 'all' = ANY(audience))
            ORDER BY embedding <=> $1::vector
            LIMIT {limit}
        """,  # noqa: S608
            str(qe),
            agent.tenant_id,
            clearance_order,
            agent_division,
        )
    results = []
    for r in rows:
        result = _to_result(dict(r), "knowledge")
        result._embedding = qe  # used by MMR
        results.append(result)
    return results


# ── RRF fusion ───────────────────────────────────────────────


# ── Access tracking ──────────────────────────────────────────
