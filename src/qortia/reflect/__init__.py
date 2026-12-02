"""Reflection endpoint and background workers."""

from qortia.embeddings import embed_text as _get_embedding  # noqa: F401 -- re-export
from qortia.entity_graph import (
    _maybe_dedup_memory as _maybe_dedup_memory,
)
from qortia.entity_graph import (
    _populate_graph_batch as _populate_graph_batch,
)
from qortia.reflect._core import (
    DEDUP_LOOKBACK_DAYS as DEDUP_LOOKBACK_DAYS,
)
from qortia.reflect._core import (
    DEDUP_SIMILARITY_THRESHOLD as DEDUP_SIMILARITY_THRESHOLD,
)
from qortia.reflect._core import (
    EMBEDDING_BATCH_SIZE as EMBEDDING_BATCH_SIZE,
)
from qortia.reflect._core import (
    REFLECTION_THRESHOLD as REFLECTION_THRESHOLD,
)
from qortia.reflect._core import (
    STABILITY_THRESHOLD as STABILITY_THRESHOLD,
)
from qortia.reflect._core import (
    _build_reflect_prompt as _build_reflect_prompt,
)
from qortia.reflect._core import (
    _call_litellm_reflect as _call_litellm_reflect,
)
from qortia.reflect._core import (
    _compute_stability_scores as _compute_stability_scores,
)
from qortia.reflect._core import (
    _maybe_update_entity_summary as _maybe_update_entity_summary,
)
from qortia.reflect._core import (
    _update_entity_summary as _update_entity_summary,
)
from qortia.reflect._core import (
    _write_reflections as _write_reflections,
)
from qortia.reflect._core import (
    reflect as reflect,
)
from qortia.reflect._core import (
    router as router,
)
from qortia.reflect._core import (
    validate_embedding_dimensions as validate_embedding_dimensions,
)
from qortia.reflect._workers import (
    _archive_old_episodic_memories as _archive_old_episodic_memories,
)
from qortia.reflect._workers import (
    _embed_single_row as _embed_single_row,
)
from qortia.reflect._workers import (
    _process_embedding_batch as _process_embedding_batch,
)
from qortia.reflect._workers import (
    _purge_expired_short_term_memories as _purge_expired_short_term_memories,
)
from qortia.reflect._workers import (
    _reflect_agent as _reflect_agent,
)
from qortia.reflect._workers import (
    _trigger_idle_reflections as _trigger_idle_reflections,
)
from qortia.reflect._workers import (
    run_archival_task as run_archival_task,
)
from qortia.reflect._workers import (
    run_background_reflection_trigger as run_background_reflection_trigger,
)
from qortia.reflect._workers import (
    run_embedding_worker as run_embedding_worker,
)
