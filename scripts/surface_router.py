"""Deterministic diff-surface router and hook decision evaluator (stdlib only)."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable
from typing import Any

SURFACE_GLOBS: dict[str, tuple[str, ...]] = {
    "auth_security": (
        "auth/**",
        "**/auth/**",
        "auth.py",
        "auth_*.py",
        "*_auth.py",
        "*security*",
        "*oauth*",
        "*jwt*",
        "*rbac*",
        "iam/**",
        "**/iam/**",
        "iam.py",
        "iam_*.py",
        "*_iam.py",
        "*permissions*",
        "tokens.py",
        "auth_token*",
        "*_token.py",
        "token_*.py",
        "*secret*",
        "policy/**",
        "**/policy/**",
        "policy.py",
        "*sandbox*",
        "CODEOWNERS",
        ".mcp.json",
        "**/.mcp.json",
        "mcp_config.json",
        ".opengrep/**",
        "scripts/workflow_guard.py",
        "scripts/workflow_guard_rules.py",
        "scripts/surface_router.py",
        "scripts/check_anti_slop.py",
        "scripts/check_outcomes.py",
        "scripts/check_chassis_parity.py",
        "scripts/check_crap.py",
        "scripts/check_dry.py",
        "scripts/check_mcp_and_skills.py",
    ),
    "prompts_agents": (
        "prompts/**",
        ".agents/**",
        ".claude/**",
        ".codex/**",
        "CONSTITUTION.md",
        "AGENTS.md",
        "CLAUDE.md",
        "**/agent_contract/**",
    ),
    "infra_ci": (
        "infra/**",
        ".github/workflows/**",
        "Dockerfile*",
        "cloudbuild*.yaml",
        "cloudbuild*.yml",
        ".devcontainer/**",
        "justfile",
        ".importlinter",
        ".pre-commit-config.yaml",
    ),
    "core": (
        "src/*/core/**",
        "src/*/core.py",
        "src/*/domain/**",
        "src/*/domain.py",
        "src/*/domain_*.py",
    ),
    "state_machine": (
        "specs/**",
        "docs/models/**",
    ),
    "deps": (
        "pyproject.toml",
        "uv.lock",
        "package.json",
        "package-lock.json",
        "renovate.json*",
    ),
}

HIGH_RISK_SURFACES: frozenset[str] = frozenset(
    {"auth_security", "prompts_agents", "infra_ci", "core", "state_machine"}
)

_STATE_DIFF_RE = re.compile(
    r"^\+(?!\+\+\s).*\b(Enum|IntEnum|StrEnum|Literal\[|status\b|state\b|transition|lock\b|retry)\b",
    re.MULTILINE,
)

_DOCS_EXTENSIONS: tuple[str, ...] = (".md", ".markdown", ".rst", ".txt", ".adoc")
_ALLOWED_ROOT_DOC_BASENAMES: frozenset[str] = frozenset(
    {"README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE.md", "llms.txt"}
)
_PROTECTED_DOC_BASENAMES: frozenset[str] = frozenset(
    {"CONSTITUTION.md", "OUTCOMES.md", "AGENTS.md", "CLAUDE.md"}
)
_NON_DOC_PREFIXES: tuple[str, ...] = (
    "prompts/",
    ".agents/",
    ".claude/",
    ".codex/",
    ".github/",
    "specs/",
    "docs/models/",
)
_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "apply_patch",
        "write_file",
        "edit_file",
        "Write",
        "Edit",
        "MultiEdit",
    }
)
_SHELL_TOOLS: frozenset[str] = frozenset({"run_command", "Bash"})
_CLOSE_OR_MERGE_RE = re.compile(r"\bgh\s+(?:issue\s+close|pr\s+merge)\b")


def _norm_path(path: str) -> str:
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _matches_any(path: str, globs: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1]
    for pat in globs:
        if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(name, pat):
            return True
        if "**/" in pat and fnmatch.fnmatch(path, pat.replace("**/", "", 1)):
            return True
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if path == prefix or path.startswith(prefix + "/"):
                return True
    return False


def is_doc_or_chore_only(paths: Iterable[str]) -> bool:
    """Return True when every changed path is non-steering documentation in an allowed location."""
    cleaned = [_norm_path(p) for p in paths if p and p.strip()]
    if not cleaned:
        return True
    for p in cleaned:
        base = p.rsplit("/", 1)[-1]
        if base in _PROTECTED_DOC_BASENAMES or p.startswith(_NON_DOC_PREFIXES):
            return False
        if "/" not in p:
            if p in _ALLOWED_ROOT_DOC_BASENAMES:
                continue
            return False
        if p.startswith("docs/") or p.lower().endswith(_DOCS_EXTENSIONS):
            continue
        return False
    return True


def classify_paths(
    paths: Iterable[str],
    *,
    diff_text_by_path: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Map changed repo paths (and optional added-line diffs) to risk surfaces."""
    cleaned = sorted({_norm_path(p) for p in paths if p and p.strip()})
    if not cleaned:
        return {}
    if is_doc_or_chore_only(cleaned):
        return {"docs_only": cleaned}

    surfaces: dict[str, list[str]] = {}
    for p in cleaned:
        for surface, globs in SURFACE_GLOBS.items():
            if _matches_any(p, globs):
                surfaces.setdefault(surface, []).append(p)
        if (
            diff_text_by_path
            and p in diff_text_by_path
            and p.endswith(".py")
            and _STATE_DIFF_RE.search(diff_text_by_path[p])
        ):
            surfaces.setdefault("state_machine", []).append(p)
        elif "/" not in p and p.lower().endswith(".md") and p not in _ALLOWED_ROOT_DOC_BASENAMES:
            surfaces.setdefault("prompts_agents", []).append(p)
    return {k: sorted(set(v)) for k, v in surfaces.items()}


def evaluate_pre_tool_use(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    mode: str,
    has_t1_record: bool,
) -> dict[str, str]:
    """Deterministically enforce RO/PLAN mode-lock and evidence-gated issue close / PR merge."""
    norm_mode = mode.strip().upper()
    if norm_mode in ("RO", "PLAN") and tool_name in _WRITE_TOOLS:
        return {
            "decision": "deny",
            "reason": f"Mode lock ({norm_mode}): file mutation via {tool_name} is forbidden.",
        }

    if tool_name in _SHELL_TOOLS:
        cmd = str((args or {}).get("CommandLine") or (args or {}).get("command") or "")
        if _CLOSE_OR_MERGE_RE.search(cmd) and not has_t1_record:
            return {
                "decision": "deny",
                "reason": (
                    "Evidence-gated close: T1 verification record required before "
                    "gh issue close / pr merge."
                ),
            }

    return {"decision": "allow"}


def evaluate_stop_hook(
    changed_paths: Iterable[str],
    *,
    continuation_active: bool,
    ran_targeted_test: bool,
    ran_surface_audit: bool,
    diff_text_by_path: dict[str, str] | None = None,
) -> dict[str, str]:
    """Block Stop once per turn when high-risk surfaces changed without test + audit."""
    if continuation_active:
        return {"decision": "allow"}
    paths = [_norm_path(p) for p in changed_paths if p and p.strip()]
    if not paths or is_doc_or_chore_only(paths):
        return {"decision": "allow"}

    surfaces = classify_paths(paths, diff_text_by_path=diff_text_by_path)
    risky = sorted(s for s in surfaces if s in HIGH_RISK_SURFACES)
    if not risky or (ran_targeted_test and ran_surface_audit):
        return {"decision": "allow"}

    missing: list[str] = []
    if not ran_targeted_test:
        missing.append("targeted test")
    if not ran_surface_audit:
        missing.append("surface audit")
    return {
        "decision": "continue",
        "reason": f"Diff touches {', '.join(risky)}; run {' + '.join(missing)} before finishing.",
    }
