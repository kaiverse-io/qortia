from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
from uuid import UUID

from fastapi import Depends, HTTPException

from qortia.auth import AgentIdentity, require_agent
from qortia.common import assert_agent_active
from qortia.db import get_main_pool, tenant_transaction
from qortia.knowledge._nlp import extract_index_fields, router, split_into_sections
from qortia.leader import LOCK_KEY_WEEKLY_SUMMARY, try_acquire_leader
from qortia.models import KnowledgeIngestRequest


@router.post("/v1/knowledge")
async def ingest_knowledge(
    body: KnowledgeIngestRequest,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
) -> dict:  # type: ignore[type-arg]
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)
        role = await conn.fetchval(
            "SELECT role FROM qortia_agents WHERE id = $1 AND tenant_id = $2",
            agent.agent_id,
            agent.tenant_id,
        )
        if role != "chief":
            raise HTTPException(403, "Only chief agent can ingest knowledge")

    sections = split_into_sections(body.content)
    incoming_hashes = [hashlib.sha256(s["text"].encode()).hexdigest() for s in sections]

    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        existing = await conn.fetch(
            """
            SELECT chunk_index, content_hash FROM org_knowledge
            WHERE tenant_id = $1 AND source_path = $2
            ORDER BY chunk_index ASC
        """,
            agent.tenant_id,
            body.source_path,
        )

        existing_hashes = [r["content_hash"] for r in existing]

        if len(existing_hashes) == len(incoming_hashes) and existing_hashes == incoming_hashes:
            return {
                "sections_created": 0,
                "sections_deduped": len(sections),
                "source_path": body.source_path,
            }

        if existing:
            await conn.execute(
                "DELETE FROM org_knowledge WHERE tenant_id = $1 AND source_path = $2",
                agent.tenant_id,
                body.source_path,
            )

        sections_created = 0
        sections_deduped = 0

        for idx, (section, content_hash) in enumerate(zip(sections, incoming_hashes)):  # noqa: B905
            index_fields = extract_index_fields(section["heading"], section["text"], lang=body.lang)

            existing_embedding = await conn.fetchval(
                """
                SELECT embedding FROM org_knowledge
                WHERE tenant_id = $1 AND content_hash = $2
                LIMIT 1
            """,
                agent.tenant_id,
                content_hash,
            )

            await conn.execute(
                """
                INSERT INTO org_knowledge (
                    tenant_id, source_type, source_path, chunk_index,
                    content, content_hash,
                    index_summary, index_questions, index_entities,
                    embedding, author_id, metadata, lang, min_clearance, audience
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
            """,
                agent.tenant_id,
                body.source_type,
                body.source_path,
                idx,
                section["text"],
                content_hash,
                index_fields["index_summary"],
                index_fields["index_questions"],
                index_fields["index_entities"],
                existing_embedding,
                agent.agent_id,
                json.dumps(body.metadata or {}),
                body.lang,
                body.min_clearance,
                body.audience,
            )

            if existing_embedding is not None:
                sections_deduped += 1
            else:
                sections_created += 1

        await conn.execute(
            """
            INSERT INTO memory_history
                (tenant_id, agent_id, operation, target_table, target_id, metadata)
            VALUES ($1, $2, 'knowledge_ingest', 'org_knowledge', NULL, $3)
        """,
            agent.tenant_id,
            agent.agent_id,
            json.dumps(
                {
                    "source_path": body.source_path,
                    "sections_created": sections_created,
                    "sections_deduped": sections_deduped,
                }
            ),
        )

    return {
        "sections_created": sections_created,
        "sections_deduped": sections_deduped,
        "source_path": body.source_path,
    }


@router.delete("/v1/knowledge/{source_path:path}")
async def delete_knowledge(
    source_path: str,
    agent: AgentIdentity = Depends(require_agent),  # noqa: B008
) -> dict:  # type: ignore[type-arg]
    async with tenant_transaction(get_main_pool(), agent.tenant_id, agent.agent_id) as conn:
        await assert_agent_active(agent.agent_id, agent.tenant_id, conn)
        role = await conn.fetchval(
            "SELECT role FROM qortia_agents WHERE id = $1 AND tenant_id = $2",
            agent.agent_id,
            agent.tenant_id,
        )
        if role != "chief":
            raise HTTPException(403, "Only chief agent can delete knowledge")

        result = await conn.execute(
            "DELETE FROM org_knowledge WHERE tenant_id = $1 AND source_path = $2",
            agent.tenant_id,
            source_path,
        )
        chunks_deleted = int(result.split()[-1])

        await conn.execute(
            """
            INSERT INTO memory_history
                (tenant_id, agent_id, operation, target_table, target_id,
                 content_hash, metadata)
            VALUES ($1, $2, 'knowledge_delete', 'org_knowledge', NULL, NULL, $3)
        """,
            agent.tenant_id,
            agent.agent_id,
            json.dumps({"source_path": source_path, "chunks_deleted": chunks_deleted}),
        )

    return {"source_path": source_path, "chunks_deleted": chunks_deleted}


# ── Weekly summary background task ──────────────────────────


def build_weekly_summary(handoffs: list[dict]) -> str:  # type: ignore[type-arg]
    parts = []
    for h in sorted(handoffs, key=lambda x: x["created_at"], reverse=True):
        date = h["created_at"].strftime("%Y-%m-%d")
        agent_name = h.get("agent_name") or "Unknown"
        parts.append(f"[{agent_name} | {date}]\n{h['content'].strip()}")
    return "\n\n---\n\n".join(parts)


async def run_weekly_summary_task() -> None:
    while True:
        await asyncio.sleep(86400)
        async with try_acquire_leader(get_main_pool(), LOCK_KEY_WEEKLY_SUMMARY) as is_leader:
            if is_leader:
                await _run_weekly_summary_cycle()


async def _run_weekly_summary_cycle() -> None:
    async with get_main_pool().acquire() as conn:
        tenants = await conn.fetch(
            "SELECT id, weekly_summary_last_run_at FROM qortia_tenants WHERE status = 'active'"
        )

    import hashlib as _hashlib

    for tenant in tenants:
        tenant_id = tenant["id"]
        day_offset = int(_hashlib.md5(str(tenant_id).encode()).hexdigest(), 16) % 7  # noqa: S324
        if datetime.date.today().weekday() != day_offset:
            continue
        await _summarise_tenant(tenant_id, tenant["weekly_summary_last_run_at"])


async def _summarise_tenant(tenant_id: UUID, last_run_at: object) -> None:
    async with get_main_pool().acquire() as conn:
        async with conn.transaction():
            locked = await conn.fetchrow(
                "SELECT id FROM qortia_tenants WHERE id = $1 FOR UPDATE SKIP LOCKED",
                tenant_id,
            )
            if not locked:
                return

            if (
                last_run_at
                and (
                    datetime.datetime.now(datetime.UTC) - last_run_at  # type: ignore[operator]
                ).days
                < 7
            ):
                return

            handoffs = await conn.fetch(
                """
                SELECT om.title, om.content, om.created_at, om.lang, a.name AS agent_name
                FROM org_memory om
                LEFT JOIN qortia_agents a ON a.id = om.author_id
                WHERE om.tenant_id = $1
                  AND om.type = 'handoff'
                  AND om.created_at > now() - interval '7 days'
                ORDER BY om.created_at DESC
            """,
                tenant_id,
            )

            if len(handoffs) < 3:
                return

            summary_content = build_weekly_summary(list(handoffs))

            from collections import Counter

            lang_counts: Counter[str] = Counter(h["lang"] for h in handoffs if h.get("lang"))
            dominant_lang = lang_counts.most_common(1)[0][0] if lang_counts else "en"

            await conn.execute(
                """
                INSERT INTO org_memory (tenant_id, type, title, content, author_id, entities, lang)
                VALUES ($1, 'weekly_summary', $2, $3, NULL, '[]', $4)
            """,
                tenant_id,
                f"Weekly Summary — {datetime.date.today().isoformat()}",
                summary_content,
                dominant_lang,
            )

            await conn.execute(
                "UPDATE qortia_tenants SET weekly_summary_last_run_at = now() WHERE id = $1",
                tenant_id,
            )
