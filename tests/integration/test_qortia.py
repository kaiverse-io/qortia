"""Qortia API integration tests."""

from __future__ import annotations

import json

from tests.integration.conftest import (
    _call,
    create_active_agent,
    fresh_agent_headers,
    make_agent_headers,
)


def _active_agent(loop, conn, tenant_id: str) -> str:
    return create_active_agent(conn, tenant_id)


# ── root ──────────────────────────────────────────────────────────────────────


def test_root_redirects_to_docs(app_client, _session_loop) -> None:
    r = _call(_session_loop, app_client.get("/", follow_redirects=False))
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/docs"


# ── remember ──────────────────────────────────────────────────────────────────


def test_remember_requires_auth(app_client, _session_loop) -> None:
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "episodic",
                        "content": "something happened today in the system",
                    }
                ]
            },
        ),
    )
    assert r.status_code == 401


def test_remember_inactive_agent_403(app_client, _session_loop) -> None:
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "episodic",
                        "content": "something happened today in the system",
                    }
                ]
            },
            headers=fresh_agent_headers(),
        ),
    )
    assert r.status_code == 403


def test_remember_empty_batch_422(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember", json={"memories": []}, headers=make_agent_headers(aid, tenant_id)
        ),
    )
    assert r.status_code == 422


def test_remember_invalid_type_422(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "org_chart",
                        "content": "something happened today in the system",
                    }
                ]
            },
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 422


def test_remember_batch_atomicity(app_client, _session_loop, committed_conn, tenant_id) -> None:
    """All inserts + counter increment in one transaction."""
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    headers = make_agent_headers(aid, tenant_id)

    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "episodic",
                        "content": "event one happened today in the system",
                    },
                    {
                        "type": "episodic",
                        "content": "event two happened today in the system",
                    },
                    {
                        "type": "lesson",
                        "content": "learned something important about the system today",
                    },
                ]
            },
            headers=headers,
        ),
    )
    assert r.status_code == 200
    assert len(r.json()["ids"]) == 3

    count = committed_conn.fetchval(
        "SELECT COUNT(*) FROM hindsight_memories WHERE agent_id = $1", aid
    )
    assert count == 3

    counter = committed_conn.fetchval(
        "SELECT reflection_counter FROM qortia_agents WHERE id = $1", aid
    )
    assert counter == 2  # only episodic memories increment counter


def test_remember_entities_extracted(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "decision",
                        "content": "chose PostgreSQL for the database storage layer",
                    }
                ]
            },
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 200

    row = committed_conn.fetchval(
        "SELECT entities FROM hindsight_memories WHERE agent_id = $1", aid
    )
    assert row is not None
    assert isinstance(json.loads(row), list)


# ── remember-org ──────────────────────────────────────────────────────────────


def test_remember_org_handoff(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember-org",
            json={
                "type": "handoff",
                "title": "Completed auth",
                "content": "Done with the task successfully today for the entire team",
            },
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 200
    assert "id" in r.json()


def test_remember_org_process_requires_chief(
    app_client, _session_loop, committed_conn, tenant_id
) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)  # engineer
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember-org",
            json={
                "type": "process",
                "title": "Deploy",
                "content": "How we deploy the application to production servers every time",
            },
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 403


def test_remember_org_invalid_type_422(
    app_client, _session_loop, committed_conn, tenant_id
) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember-org",
            json={
                "type": "org_chart",
                "title": "t",
                "content": "content for the org memory handoff here now",
            },
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 422


# ── recall ────────────────────────────────────────────────────────────────────


def test_recall_requires_auth(app_client, _session_loop) -> None:
    r = _call(_session_loop, app_client.post("/v1/recall", json={"query": "test"}))
    assert r.status_code == 401


def test_recall_empty_query_422(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/recall", json={"query": ""}, headers=make_agent_headers(aid, tenant_id)
        ),
    )
    assert r.status_code == 422


def test_recall_invalid_scope_422(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.post(
            "/v1/recall",
            json={"query": "test", "scope": "invalid"},
            headers=make_agent_headers(aid, tenant_id),
        ),
    )
    assert r.status_code == 422


def test_recall_returns_results(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    headers = make_agent_headers(aid, tenant_id)

    _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "decision",
                        "content": "chose PostgreSQL for the database storage layer",
                    }
                ]
            },
            headers=headers,
        ),
    )

    r = _call(
        _session_loop,
        app_client.post(
            "/v1/recall",
            json={
                "query": "database",
                "scope": "private",
            },
            headers=headers,
        ),
    )
    assert r.status_code == 200
    assert "results" in r.json()


def test_recall_entities_filter(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    headers = make_agent_headers(aid, tenant_id)

    _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "decision",
                        "content": "chose PostgreSQL for the database storage layer",
                    },
                ]
            },
            headers=headers,
        ),
    )

    r = _call(
        _session_loop,
        app_client.post(
            "/v1/recall",
            json={
                "query": "database",
                "scope": "private",
                "entities": ["PostgreSQL"],
            },
            headers=headers,
        ),
    )
    assert r.status_code == 200


# ── context ───────────────────────────────────────────────────────────────────


def test_context_requires_agent_auth(app_client, _session_loop) -> None:
    r = _call(_session_loop, app_client.get("/v1/context"))
    assert r.status_code == 401


def test_context_structure(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    r = _call(
        _session_loop,
        app_client.get("/v1/context", headers=make_agent_headers(aid, tenant_id)),
    )
    assert r.status_code == 200
    data = r.json()
    for key in ("org_chart", "processes", "handoffs", "memories"):
        assert key in data
    for key in ("mental_models", "decisions", "lessons"):
        assert key in data["memories"]


# ── forget ────────────────────────────────────────────────────────────────────


def test_forget_own_memory(app_client, _session_loop, committed_conn, tenant_id) -> None:
    aid = _active_agent(_session_loop, committed_conn, tenant_id)
    headers = make_agent_headers(aid, tenant_id)

    r = _call(
        _session_loop,
        app_client.post(
            "/v1/remember",
            json={
                "memories": [
                    {
                        "type": "episodic",
                        "content": "to be forgotten after this test runs today",
                    }
                ]
            },
            headers=headers,
        ),
    )
    mem_id = r.json()["ids"][0]

    r = _call(
        _session_loop,
        app_client.post("/v1/forget", json={"id": mem_id}, headers=headers),
    )
    assert r.status_code == 200

    count = committed_conn.fetchval("SELECT COUNT(*) FROM hindsight_memories WHERE id = $1", mem_id)
    assert count == 0


# ── reflect ───────────────────────────────────────────────────────────────────
