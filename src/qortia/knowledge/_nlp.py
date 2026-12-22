from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import APIRouter

logger = logging.getLogger(__name__)

# ── spaCy singleton ──────────────────────────────────────────

_nlp = None

# Single canonical label set for English NER — used by all extraction functions.
EN_ENTITY_LABELS = frozenset({"ORG", "PERSON", "PRODUCT", "GPE", "NORP", "FAC", "WORK_OF_ART"})
HEADING_PATTERN = re.compile(r"^(#{2,3})\s+(.+)$", re.MULTILINE)

# ── Indic NER routing (spaCy) ────────────────────────────────

# hi/bn/ta/te/mr -> xx_ent_wiki_sm (multilingual)
_INDIC_MODEL: dict[str, str] = {
    "hi": "xx_ent_wiki_sm",
    "bn": "xx_ent_wiki_sm",
    "ta": "xx_ent_wiki_sm",
    "te": "xx_ent_wiki_sm",
    "mr": "xx_ent_wiki_sm",
}
INDIC_NER_LANGS = frozenset(_INDIC_MODEL)
# Maps xx_ent_wiki_sm labels → qortia_entities_entity_type_check allowed values.
# MISC has no meaningful equivalent — drop it rather than pollute the graph.
_INDIC_LABEL_MAP: dict[str, str] = {"PER": "PERSON", "ORG": "ORG", "LOC": "GPE"}

_SUPPORTED_LANGS = INDIC_NER_LANGS | {"en"}

_indic_pipelines: dict[str, Any] = {}  # spaCy model name -> loaded Language


def _get_indic_pipeline(lang: str) -> Any:
    """Load and cache the spaCy pipeline for an Indic language. Fails fast on missing model.

    Cached by model name, not by `lang`: every entry in `_INDIC_MODEL` currently maps to the
    same "xx_ent_wiki_sm" string, so keying by `lang` loaded and held five independent copies
    of one multilingual model in memory — real weight for zero behavioural difference, since a
    loaded spaCy pipeline has no per-`lang` state and is safe to share across the languages
    routed to it. Found by reproducing an OOM kill under real traffic that exercises all five
    Indic languages against one process in sequence — the crash landed loading the fifth.
    """
    model = _INDIC_MODEL[lang]
    if model not in _indic_pipelines:
        import spacy

        try:
            _indic_pipelines[model] = spacy.load(model)
            logger.info({"event": "spacy_model_loaded", "model": model, "lang": lang})
        except OSError:
            logger.exception(
                {
                    "event": "spacy_model_load_failed",
                    "model": model,
                    "lang": lang,
                }
            )
            raise
    return _indic_pipelines[model]


def load_spacy_model() -> None:
    global _nlp
    import spacy

    _nlp = spacy.load("en_core_web_sm")
    logger.info({"event": "spacy_model_loaded", "model": "en_core_web_sm"})
    # Optional: warm Indic pipeline when installed. Missing model must not
    # fail English NER startup (OSS installs often ship en_core_web_sm only).
    try:
        _get_indic_pipeline("hi")
    except Exception as exc:  # noqa: BLE001 -- optional Indic NER warmup is non-fatal
        logger.info({"event": "indic_ner_warmup_skipped", "error": str(exc)})


def get_nlp() -> object | None:  # spaCy Language — avoid hard dep on spacy type stubs
    return _nlp


def extract_entities(text: str, lang: str = "en") -> list[str]:
    """
    Extract NER entity texts. Routes to Indic spaCy models or en_core_web_sm.
    Best-effort — caller wraps in try/except and falls back to [].
    Returns text only (label stripped) for backward-compatible callers.
    """
    if lang not in _SUPPORTED_LANGS:
        # Not a failure: any lang outside _SUPPORTED_LANGS falls back to en_core_web_sm by
        # design (the whole point of _SUPPORTED_LANGS/_INDIC_MODEL is "these five route to
        # the multilingual model, everything else routes here"). Previously WARNING, which
        # put this on the same level as ner_model_not_loaded/ner_extraction_failed below —
        # genuine failures — so a real failure had no way to stand out from routine fallback
        # traffic in the logs (ARCHITECTURE.md Known Limitations has the concrete case this
        # caused: the xx_ent_wiki_sm dependency was never installed and the failure it
        # produced was indistinguishable, at a glance, from this line).
        logger.info({"event": "ner_lang_fallback_to_en", "lang": lang})
    if lang in INDIC_NER_LANGS:
        doc = _get_indic_pipeline(lang)(text)
        return list(dict.fromkeys(ent.text for ent in doc.ents if ent.label_ in _INDIC_LABEL_MAP))[
            :20
        ]
    nlp = get_nlp()
    if nlp is None:
        logger.warning({"event": "ner_model_not_loaded", "lang": lang})
        return []
    doc = nlp(text)  # type: ignore[operator]
    return list(dict.fromkeys(ent.text for ent in doc.ents if ent.label_ in EN_ENTITY_LABELS))[:20]


def extract_entities_with_types(text: str, lang: str = "en") -> list[tuple[str, str]]:
    """
    Extract NER entities with their label. Routes to Indic spaCy models or en_core_web_sm.
    Returns list of (entity_text, label). Best-effort — caller wraps in try/except.
    """
    if lang not in _SUPPORTED_LANGS:
        # Not a failure: any lang outside _SUPPORTED_LANGS falls back to en_core_web_sm by
        # design (the whole point of _SUPPORTED_LANGS/_INDIC_MODEL is "these five route to
        # the multilingual model, everything else routes here"). Previously WARNING, which
        # put this on the same level as ner_model_not_loaded/ner_extraction_failed below —
        # genuine failures — so a real failure had no way to stand out from routine fallback
        # traffic in the logs (ARCHITECTURE.md Known Limitations has the concrete case this
        # caused: the xx_ent_wiki_sm dependency was never installed and the failure it
        # produced was indistinguishable, at a glance, from this line).
        logger.info({"event": "ner_lang_fallback_to_en", "lang": lang})
    if lang in INDIC_NER_LANGS:
        doc = _get_indic_pipeline(lang)(text)
        seen: dict[str, str] = {}
        for ent in doc.ents:
            mapped = _INDIC_LABEL_MAP.get(ent.label_)
            if mapped and ent.text not in seen:
                seen[ent.text] = mapped
        return list(seen.items())[:20]
    nlp = get_nlp()
    if nlp is None:
        logger.warning({"event": "ner_model_not_loaded", "lang": lang})
        return []
    doc = nlp(text)  # type: ignore[operator]
    seen_en: dict[str, str] = {}
    for ent in doc.ents:
        if ent.label_ in EN_ENTITY_LABELS and ent.text not in seen_en:
            seen_en[ent.text] = ent.label_
    return list(seen_en.items())[:20]


# ── Section splitting ────────────────────────────────────────


def estimate_tokens(text: str) -> int:
    return int(len(text.split()) * 1.3)


def split_into_sections(content: str) -> list[dict[str, str]]:
    matches = list(HEADING_PATTERN.finditer(content))

    sections: list[dict[str, str]] = []

    if not matches:
        raw = _paragraph_split(content, title="")
        return [s for s in raw if estimate_tokens(s["text"]) >= 50]

    pre = content[: matches[0].start()].strip()
    if pre and estimate_tokens(pre) >= 50:
        sections.append({"heading": "Introduction", "text": pre})

    for i, match in enumerate(matches):
        heading_text = match.group(2).strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        section_text = content[start:end].strip()

        if estimate_tokens(section_text) > 2000:
            sections.extend(_paragraph_split(section_text, title=heading_text))
        elif estimate_tokens(section_text) >= 50:
            sections.append({"heading": heading_text, "text": section_text})
        elif sections:
            sections[-1]["text"] += "\n\n" + section_text

    return sections


def _paragraph_split(text: str, title: str) -> list[dict[str, str]]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[dict] = []  # type: ignore[type-arg]
    current = ""
    for para in paragraphs:
        candidate = (current + "\n\n" + para).strip() if current else para
        if estimate_tokens(candidate) > 2000 and current:
            chunks.append({"heading": title, "text": current})
            current = para
        else:
            current = candidate
    if current:
        chunks.append({"heading": title, "text": current})
    return chunks


# ── PageIndex extraction ─────────────────────────────────────


def extract_index_fields(heading: str, text: str, lang: str = "en") -> dict[str, Any]:
    """Build PageIndex fields for a section.

    When spaCy isn't installed/loaded (common OSS local boot), degrade to a
    whitespace summary so knowledge ingest still writes rows — BM25/vector
    recall can proceed; entity-rich index fields stay empty until NER is wired.
    """
    entities: list[str] = []
    noun_chunks: list[str] = []
    summary = ""

    try:
        if lang in INDIC_NER_LANGS:
            doc = _get_indic_pipeline(lang)(text)
            entities = list(
                dict.fromkeys(ent.text for ent in doc.ents if ent.label_ in _INDIC_LABEL_MAP)
            )[:10]
            sentences = list(doc.sents)
            summary = " ".join(s.text.strip() for s in sentences[:2])
        else:
            nlp = get_nlp()
            if nlp is None:
                raise RuntimeError("spacy_en_not_loaded")
            doc = nlp(text)  # type: ignore[operator]
            entities = list(
                dict.fromkeys(ent.text for ent in doc.ents if ent.label_ in EN_ENTITY_LABELS)
            )[:10]
            sentences = list(doc.sents)
            noun_chunks = list(
                dict.fromkeys(
                    chunk.text.lower() for chunk in doc.noun_chunks if len(chunk.text.split()) <= 4
                )
            )[:10]
            summary = " ".join(s.text.strip() for s in sentences[:2])
    except Exception as exc:  # noqa: BLE001 -- NER failure degrades to punctuation summary
        logger.warning({"event": "index_fields_ner_degraded", "lang": lang, "error": str(exc)})
        # First ~2 sentences by punctuation — good enough for index_summary BM25.
        parts = [
            p.strip() for p in text.replace("!", ".").replace("?", ".").split(".") if p.strip()
        ]
        summary = ". ".join(parts[:2])
        if summary and not summary.endswith("."):
            summary += "."

    if not summary:
        summary = text[:500].strip()

    questions = [heading, *noun_chunks] if heading else noun_chunks

    return {
        "index_summary": summary,
        "index_entities": json.dumps(entities),
        "index_questions": json.dumps(questions),
    }


# ── Router ───────────────────────────────────────────────────

router = APIRouter()


router = APIRouter()
