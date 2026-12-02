"""Shared helpers for qortia integration tests."""

from __future__ import annotations

import pytest

from tests.integration.conftest import MOCK_EMBEDDING

VECTOR_LITERAL = "[" + ",".join(str(v) for v in MOCK_EMBEDDING) + "]"


def memory_payload(memory_type: str, content: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {"type": memory_type, "content": content}
    payload.update(extra)
    return payload


def patch_entity_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    entities = [("Qortia", "ORG"), ("PostgreSQL", "PRODUCT")]

    import qortia.knowledge as knowledge_pkg
    import qortia.remember._core as remember_mod

    knowledge_nlp = importlib.import_module("qortia.knowledge._nlp")

    monkeypatch.setattr(knowledge_pkg, "extract_entities_with_types", lambda *_a, **_k: entities)
    monkeypatch.setattr(knowledge_nlp, "extract_entities_with_types", lambda *_a, **_k: entities)
    monkeypatch.setattr(knowledge_nlp, "extract_entities", lambda *_a, **_k: ["Qortia"])
    monkeypatch.setattr(remember_mod, "extract_entities_with_types", lambda *_a, **_k: entities)


def patch_knowledge_index(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    import qortia.knowledge._tasks as knowledge_tasks

    knowledge_nlp = importlib.import_module("qortia.knowledge._nlp")

    def _stub_index_fields(heading: str, text: str, lang: str = "en") -> dict[str, str]:
        return {
            "index_summary": text[:200],
            "index_entities": '["Qortia", "PostgreSQL"]',
            "index_questions": f'["{heading or "Qortia retrieval"}"]',
        }

    monkeypatch.setattr(knowledge_nlp, "extract_index_fields", _stub_index_fields)
    monkeypatch.setattr(knowledge_tasks, "extract_index_fields", _stub_index_fields)
