from __future__ import annotations

import hashlib
import json
import logging

from fastapi import Depends, HTTPException

from qortia.auth import AgentIdentity, require_agent
from qortia.common import assert_agent_active
from qortia.db import get_main_pool, tenant_transaction
from qortia.knowledge import extract_entities_with_types
from qortia.models import (
    ForgetRequest,
    ForgetResponse,
    RememberOrgRequest,
    RememberOrgResponse,
)
from qortia.remember._core import (
    router,
)

logger = logging.getLogger(__name__)

# BCP-47 codes supported by xx_ent_wiki_sm routing in knowledge.py
_SUPPORTED_INDIC_LANGS = frozenset({"hi", "bn", "ta", "te", "mr"})


try:
    from langdetect import DetectorFactory as _DetectorFactory
    from langdetect import detect

    _DetectorFactory.seed = 0  # deterministic output across calls
except ImportError:  # pragma: no cover
    detect = None


@router.post("/v1/remember-org", response_model=RememberOrgResponse)
async def remember_org(
    body: RememberOrgRequest,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
) -> RememberOrgResponse:
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)

        # Role check fires second (Q80) — enum check already done by Pydantic
        if body.type in ("process", "decision_log"):
            role = await conn.fetchval(
                "SELECT role FROM qortia_agents WHERE id = $1 AND tenant_id = $2",
                agent.agent_id,
                agent.tenant_id,
            )
            if role != "chief":
                raise HTTPException(403, f"Only chief agent can write type '{body.type}'")

        try:
            entities = extract_entities_with_types(body.content, lang=body.lang)
        except Exception as exc:  # noqa: BLE001 -- best-effort org forget audit hook
            logger.warning({"event": "ner_extraction_failed", "error": str(exc)})
            entities = []

        if body.type == "handoff":
            row_id = await conn.fetchval(
                """
                INSERT INTO org_memory
                    (tenant_id, type, title, content, author_id, entities, lang,
                     min_clearance, audience)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING id
            """,
                agent.tenant_id,
                body.type,
                body.title,
                body.content,
                agent.agent_id,
                json.dumps(entities),
                body.lang,
                body.min_clearance,
                body.audience,
            )
        else:
            row_id = await conn.fetchval(
                """
                INSERT INTO org_memory
                    (tenant_id, type, title, content, author_id, entities, lang,
                     min_clearance, audience, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, now())
                ON CONFLICT (tenant_id, type, title)
                WHERE type IN ('process', 'decision_log')
                DO UPDATE SET
                    content      = EXCLUDED.content,
                    author_id    = EXCLUDED.author_id,
                    entities     = EXCLUDED.entities,
                    lang         = EXCLUDED.lang,
                    min_clearance = EXCLUDED.min_clearance,
                    audience     = EXCLUDED.audience,
                    updated_at   = now()
                RETURNING id
            """,
                agent.tenant_id,
                body.type,
                body.title,
                body.content,
                agent.agent_id,
                json.dumps(entities),
                body.lang,
                body.min_clearance,
                body.audience,
            )

        await conn.execute(
            """
            INSERT INTO memory_history
                (tenant_id, agent_id, operation, target_table, target_id, content_hash, metadata)
            VALUES ($1, $2, 'remember_org', 'org_memory', $3, $4, $5)
        """,
            agent.tenant_id,
            agent.agent_id,
            row_id,
            hashlib.sha256(body.content.encode()).hexdigest(),
            json.dumps({"type": body.type, "author_id": str(agent.agent_id)}),
        )

    return RememberOrgResponse(id=str(row_id))


@router.post("/v1/forget", response_model=ForgetResponse)
async def forget(
    body: ForgetRequest,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
) -> ForgetResponse:
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)

        hm = await conn.fetchrow(
            "SELECT id, agent_id, type, content FROM hindsight_memories"
            " WHERE id = $1 AND agent_id = $2",
            body.id,
            agent.agent_id,
        )
        om = None
        if hm is None:
            om = await conn.fetchrow(
                "SELECT id, author_id, type, content FROM org_memory"
                " WHERE id = $1 AND tenant_id = $2",
                body.id,
                agent.tenant_id,
            )

        if hm is None and om is None:
            raise HTTPException(404, "Memory not found")

        if hm is not None:
            if hm["agent_id"] != agent.agent_id:
                raise HTTPException(403, "Cannot delete another agent's memory")
            table, row, content = "hindsight_memories", hm, hm["content"]
        else:
            assert om is not None  # guarded by `if hm is None and om is None` raise above
            mem_type = om["type"]
            if mem_type in ("org_chart", "weekly_summary"):
                raise HTTPException(403, f"Cannot delete type '{mem_type}'")
            if mem_type == "handoff" and om["author_id"] != agent.agent_id:
                raise HTTPException(403, "Cannot delete another agent's handoff")
            if mem_type in ("process", "decision_log"):
                role = await conn.fetchval(
                    "SELECT role FROM qortia_agents WHERE id = $1 AND tenant_id = $2",
                    agent.agent_id,
                    agent.tenant_id,
                )
                if role != "chief":
                    raise HTTPException(403, f"Only chief can delete type '{mem_type}'")
            table, row, content = "org_memory", om, om["content"]

        content_hash = hashlib.sha256(content.encode()).hexdigest()
        await conn.execute(f"DELETE FROM {table} WHERE id = $1", row["id"])  # noqa: S608

        # Obsidian Layer: Cleanup entity graph
        await conn.execute(
            """
            UPDATE qortia_entities
            SET linked_memory_ids = array_remove(linked_memory_ids, $1),
                updated_at = now()
            WHERE $1 = ANY(linked_memory_ids)
              AND tenant_id = $2
            """,
            row["id"],
            agent.tenant_id,
        )
        # Cross-memory link cleanup (16i)
        await conn.execute(
            """
            DELETE FROM memory_links
            WHERE (source_id = $1 OR target_id = $1)
              AND tenant_id = $2
            """,
            row["id"],
            agent.tenant_id,
        )
        await conn.execute(
            """
            INSERT INTO memory_history
                (tenant_id, agent_id, operation, target_table, target_id, content_hash, metadata)
            VALUES ($1, $2, 'forget', $3, $4, $5, $6)
        """,
            agent.tenant_id,
            agent.agent_id,
            table,
            row["id"],
            content_hash,
            json.dumps({"type": row["type"]}),
        )

    return ForgetResponse(id=str(row["id"]))
