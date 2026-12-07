---
kind: reference
status: active
audience: developer
last_reviewed: "2026-12-07"
---

# Feature map

> Where each user-visible feature starts, what code owns it, and which tests pin its behaviour.
> An agent reads this before searching the tree: the right file should be one lookup away, not a
> grep. Add a row in the same PR that adds the feature; `ARCHITECTURE.md` describes components,
> this describes what users can do with them.

| Feature | Entry point | Code | Tests |
|---|---|---|---|
| Remember & batch ingest | `POST /v1/remember` | `src/qortia/remember/` | `tests/unit/test_recall_remember_coverage.py`, `tests/integration/test_qortia.py` |
| Hybrid recall & reranking | `POST /v1/recall` | `src/qortia/recall/` | `tests/unit/test_recall_helpers_behavior.py`, `tests/integration/test_qortia.py` |
| Reflection & consolidation | `POST /v1/reflect` | `src/qortia/reflect/` | `tests/unit/test_reflect_behavior.py` |
| Entity graph & knowledge | `POST /v1/knowledge/graph` | `src/qortia/knowledge/` | `tests/unit/test_knowledge_behavior.py`, `tests/integration/test_links_and_graph.py` |
| Platform-admin provisioning | `POST /v1/admin/tenants`, `qortia-admin` | `src/qortia/admin_router.py`, `src/qortia/provisioning.py` | `tests/unit/test_admin_router.py`, `tests/integration/test_provisioning_api.py` |
| Eval internal API | `GET /v1/internal/eval/pending-embeddings` | `src/qortia/eval_router.py` | `tests/unit/test_eval_router_behavior.py`, `tests/integration/test_eval_and_recall_db.py` |
| Background workers | `qortia-worker` | `src/qortia/workers.py` | `tests/unit/test_workers_entrypoint.py` |
