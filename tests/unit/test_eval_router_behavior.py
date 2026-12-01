from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from qortia import config

TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
AGENT_ID = UUID("00000000-0000-0000-0000-000000000002")


class _AsyncContext:
    def __init__(self, value: object = None) -> None:
        self.value = value

    async def __aenter__(self) -> object:
        return self.value

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakePool:
    def __init__(self, conn: object | None = None) -> None:
        self.conn = conn or MagicMock()
        self.closed = False
        self.execute = AsyncMock()
        self.fetchval = AsyncMock()

    def acquire(self) -> _AsyncContext:
        return _AsyncContext(self.conn)

    async def close(self) -> None:
        self.closed = True


class _Ent:
    def __init__(self, text: str, label: str) -> None:
        self.text = text
        self.label_ = label


class _Span:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeDoc:
    def __init__(self) -> None:
        self.ents = [
            _Ent("Qortia", "ORG"),
            _Ent("PostgreSQL", "PRODUCT"),
            _Ent("Ignored", "DATE"),
        ]
        self.sents = [_Span("Qortia stores memory."), _Span("PostgreSQL backs recall.")]
        self.noun_chunks = [_Span("portable memory"), _Span("very long noun chunk ignored")]


class _FakeNLP:
    def __call__(self, _text: str) -> _FakeDoc:
        return _FakeDoc()


def _tenant_tx(conn: MagicMock) -> _AsyncContext:
    return _AsyncContext(conn)


@pytest.mark.asyncio
async def test_eval_router_guards_and_temporal_seed_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import qortia.config as config
    import qortia.eval_router as eval_router

    assert eval_router._parse_dt(None) is None
    assert eval_router._parse_dt("not-a-date") is None
    assert eval_router._parse_dt("2026-01-01T00:00:00").tzinfo is not None

    old_eval_mode = config.settings.eval_mode
    config.settings.eval_mode = False
    with pytest.raises(HTTPException):
        await eval_router.seed_eval_agent(AGENT_ID, TENANT_ID)
    with pytest.raises(HTTPException):
        await eval_router.seed_eval_memory(
            eval_router.SeedMemoryRequest(
                agent_id=AGENT_ID,
                tenant_id=TENANT_ID,
                content="Qortia seed memory",
            )
        )
    with pytest.raises(HTTPException):
        await eval_router.eval_recall("Qortia", TENANT_ID, AGENT_ID)
    with pytest.raises(HTTPException):
        await eval_router.eval_reflect(TENANT_ID, AGENT_ID)
    with pytest.raises(HTTPException):
        await eval_router.eval_pending_embeddings(AGENT_ID)

    conn = MagicMock()
    conn.execute = AsyncMock()
    conn.fetchval = AsyncMock(return_value=uuid4())
    monkeypatch.setattr(eval_router, "get_main_pool", lambda: _FakePool(conn))
    monkeypatch.setattr(eval_router, "extract_entities_with_types", lambda *_a, **_k: [])
    monkeypatch.setattr(eval_router, "provision_eval_litellm_key", AsyncMock())

    config.settings.eval_mode = True
    try:
        seeded = await eval_router.seed_eval_agent(AGENT_ID, TENANT_ID, role="chief")
        assert seeded["status"] == "seeded"
        memory = await eval_router.seed_eval_memory(
            eval_router.SeedMemoryRequest(
                agent_id=AGENT_ID,
                tenant_id=TENANT_ID,
                content="Qortia seeded memory",
                valid_from="2026-01-01T00:00:00+00:00",
                valid_until="2026-02-01T00:00:00+00:00",
            )
        )
        assert memory["status"] == "seeded"
        assert memory["entities"] == []

        conn.fetchval = AsyncMock(return_value=3)
        pending = await eval_router.eval_pending_embeddings(AGENT_ID)
        assert pending == {"pending": 3}
    finally:
        config.settings.eval_mode = old_eval_mode


@pytest.mark.asyncio
async def test_eval_router_wrappers_call_underlying_qortia_functions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import qortia.config as config
    import qortia.eval_router as eval_router

    old_eval_mode = config.settings.eval_mode
    config.settings.eval_mode = True
    try:
        recall_response = MagicMock()
        recall_response.model_dump.return_value = {"results": []}
        reflect_response = MagicMock()
        reflect_response.model_dump.return_value = {"memories_written": 0}
        remember_org_response = MagicMock(id=str(uuid4()))

        monkeypatch.setattr("qortia.recall.recall", AsyncMock(return_value=recall_response))
        monkeypatch.setattr("qortia.reflect.reflect", AsyncMock(return_value=reflect_response))
        monkeypatch.setattr(
            "qortia.remember.remember_org", AsyncMock(return_value=remember_org_response)
        )
        monkeypatch.setattr(
            "qortia.knowledge.ingest_knowledge", AsyncMock(return_value={"ok": True})
        )
        monkeypatch.setattr(
            eval_router, "get_main_pool", lambda: _FakePool(MagicMock(execute=AsyncMock()))
        )

        assert await eval_router.eval_recall("Qortia", TENANT_ID, AGENT_ID) == {"results": []}
        assert await eval_router.eval_recall_full(
            eval_router.RecallRequestFull(query="Qortia"), TENANT_ID, AGENT_ID
        ) == {"results": []}
        assert await eval_router.eval_reflect(TENANT_ID, AGENT_ID) == {"memories_written": 0}
        assert "id" in await eval_router.eval_remember_org(
            eval_router.RememberOrgRequestBody(
                type="process",
                title="Process",
                content="Qortia process content has enough words to pass validation today",
                valid_from="2026-01-01T00:00:00+00:00",
                valid_until="2026-02-01T00:00:00+00:00",
            ),
            TENANT_ID,
            AGENT_ID,
        )
        assert await eval_router.eval_ingest_knowledge(
            eval_router.KnowledgeIngestBody(
                source_type="note",
                source_path="qortia.md",
                content="Qortia content",
            ),
            TENANT_ID,
            AGENT_ID,
        ) == {"ok": True}
    finally:
        config.settings.eval_mode = old_eval_mode


@pytest.mark.asyncio
async def test_entity_summary_dedup_and_update_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import qortia.entity_graph as graph

    assert (
        await graph._update_entity_summary(None, "new memory content", "key")
        == "new memory content"
    )

    # rerank_model defaults to "" (not configured, skip) — must configure one
    # explicitly here or the empty-model guard returns "old" unchanged
    # without ever reaching the mocked LLM call this line asserts against.
    monkeypatch.setattr(config.settings, "rerank_model", "test-model")
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"choices": [{"message": {"content": "updated summary"}}]}
    client = MagicMock(post=AsyncMock(return_value=response))
    monkeypatch.setattr("qortia.chat.get_litellm_client", lambda: client)
    assert await graph._update_entity_summary("old", "new", "key") == "updated summary"
    client.post = AsyncMock(side_effect=RuntimeError("down"))
    assert await graph._update_entity_summary("old", "new", "key") == "old"

    conn = MagicMock()
    conn.fetchrow = AsyncMock(return_value={"id": uuid4(), "similarity": 0.99})
    conn.execute = AsyncMock()
    monkeypatch.setattr(graph, "get_main_pool", lambda: _FakePool(conn))
    await graph._maybe_dedup_memory(uuid4(), [0.1], TENANT_ID, AGENT_ID, "episodic")
    conn.execute.assert_awaited()

    conn.fetchrow = AsyncMock(return_value={"link_count": 1, "summary": None})
    await graph._maybe_update_entity_summary(conn, TENANT_ID, AGENT_ID, "Qortia", "content", False)
    await graph._maybe_update_entity_summary(conn, TENANT_ID, None, "Qortia", "content", True)

    conn.fetchrow = AsyncMock(return_value={"link_count": 3, "summary": "old"})
    monkeypatch.setattr(graph, "get_litellm_key", AsyncMock(return_value="key"))
    monkeypatch.setattr(graph, "_update_entity_summary", AsyncMock(return_value="merged"))
    await graph._maybe_update_entity_summary(conn, TENANT_ID, AGENT_ID, "Qortia", "content", False)

    conn.fetchrow = AsyncMock(side_effect=RuntimeError("db down"))
    await graph._maybe_update_entity_summary(conn, TENANT_ID, AGENT_ID, "Qortia", "content", False)
