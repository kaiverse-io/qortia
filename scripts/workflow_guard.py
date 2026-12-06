#!/usr/bin/env python3
"""Deterministic repository workflow-guard hook for Antigravity and Claude Code.

Reuses `surface_router` from sibling `scripts/surface_router.py` so surface matching
never drifts across tools or machines. Uses stdlib only.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time


def _load_surface_router():
    path = pathlib.Path(__file__).resolve().parent / "surface_router.py"
    spec = importlib.util.spec_from_file_location("surface_router", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sr = _load_surface_router()

STATE_DIR = pathlib.Path.home() / ".local" / "state" / "workflow-guard"

IRREVERSIBLE_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:"
    r"gh\s+(?:issue\s+close|pr\s+merge)\b|"
    r"git\s+push\s+(?:--force(?:-with-lease)?|-f)\b|"
    r"git\s+reset\s+--hard\b"
    r")"
)
DESTRUCTIVE_RM_RE = re.compile(
    r"(?:^|[;&|]\s*)rm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+"
    r"(?!/tmp/|/private/tmp/|\./\.(?:pytest|mypy|ruff)_cache\b|\$\w*tmp)"
)
SECRET_RE = re.compile(
    r"(gh[pousr]_[A-Za-z0-9_]{12,}|AIza[0-9A-Za-z\-_]{20,}|"
    r"sk-[A-Za-z0-9\-_]{16,}|AKIA[0-9A-Z]{16}|"
    r"Bearer\s+[A-Za-z0-9\-._~+/]+=*)"
)


def _scrub(text: str, limit: int = 240) -> str:
    cleaned = SECRET_RE.sub("[REDACTED]", text.replace("\n", " ").strip())
    return cleaned[:limit] + ("..." if len(cleaned) > limit else "")


def _classify_command(cmd: str) -> str | None:
    first_line = cmd.strip().splitlines()[0] if cmd.strip() else ""
    if IRREVERSIBLE_RE.search(first_line):
        return (
            "Irreversible repository/PR/GitHub action detected. "
            "Confirm intent and target branch/PR before executing."
        )
    if DESTRUCTIVE_RM_RE.search(first_line):
        return "Recursive force delete outside /tmp detected. Confirm target path."
    return None


def _log_friction(*, tool: str, cwd: str, target: str, error: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tool": tool,
        "cwd": cwd,
        "target": _scrub(target, 160),
        "error": _scrub(error, 240),
    }
    with (STATE_DIR / "friction.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def _extract_claude_error(payload: dict) -> str:
    err = str(payload.get("error") or "").strip()
    if err:
        return err
    resp = payload.get("tool_response")
    if isinstance(resp, dict):
        if resp.get("is_error") or resp.get("error"):
            return str(resp.get("error") or resp.get("stderr") or "tool error").strip()
        code = resp.get("exit_code")
        if isinstance(code, int) and code != 0:
            stderr = str(resp.get("stderr") or "").strip()
            return f"exit {code}: {stderr}" if stderr else f"exit {code}"
    return ""


def _uncommitted_risk_reason(payload: dict, conv_key: str) -> str | None:
    cwd = str(payload.get("cwd") or "")
    git_exe = shutil.which("git")
    if not cwd or not os.path.isdir(cwd) or not git_exe:
        return None
    try:
        proc = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
            [git_exe, "-C", cwd, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    paths = [
        line[3:].strip().split(" -> ")[-1] for line in proc.stdout.splitlines() if len(line) > 3
    ]
    surfaces = sr.classify_paths(paths)
    risky = sorted(s for s in surfaces if s in sr.HIGH_RISK_SURFACES)
    if not risky:
        return None

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    seen_file = STATE_DIR / "stop-seen.json"
    conv_id = str(payload.get(conv_key) or cwd)
    digest = hashlib.sha256("\n".join(sorted(paths)).encode("utf-8")).hexdigest()[:16]
    key = f"{conv_id}:{digest}"
    try:
        seen = json.loads(seen_file.read_text(encoding="utf-8"))
        if not isinstance(seen, list):
            seen = []
    except (OSError, json.JSONDecodeError):
        seen = []
    if key in seen:
        return None

    seen_file.write_text(json.dumps((seen + [key])[-50:]), encoding="utf-8")
    skills = ["/adversarial-audit"]
    if "state_machine" in risky:
        skills.append("/state-machine-audit")
    return (
        f"Uncommitted high-risk surfaces ({', '.join(risky)}) in {', '.join(paths[:4])}. "
        f"Verify via {' and '.join(skills)} checklist and note ## Unknowns if any."
    )


def _handle_antigravity_pre_tool(payload: dict) -> dict:
    args = (payload.get("toolCall") or {}).get("args") or {}
    cmd = str(args.get("CommandLine") or args.get("Command") or "")
    reason = _classify_command(cmd)
    return {"decision": "ask", "reason": reason} if reason else {"decision": "allow"}


def _handle_antigravity_post_tool(payload: dict) -> dict:
    err = str(payload.get("error") or "").strip()
    if not err:
        return {}
    tc = payload.get("toolCall") or {}
    args = tc.get("args") or {}
    target = str(args.get("CommandLine") or args.get("Command") or args.get("Path") or "")
    _log_friction(
        tool=str(tc.get("name") or ""),
        cwd=str(payload.get("cwd") or ""),
        target=target,
        error=err,
    )
    return {}


def _handle_antigravity_stop(payload: dict) -> dict:
    if payload.get("continuationActive"):
        return {}
    if payload.get("terminationReason") not in (None, "", "NO_TOOL_CALL"):
        return {}
    reason = _uncommitted_risk_reason(payload, "conversationId")
    return {"decision": "continue", "reason": reason} if reason else {}


def _handle_claude_pre_tool(payload: dict) -> dict:
    ti = payload.get("tool_input") or {}
    cmd = str(ti.get("command") or "")
    reason = _classify_command(cmd)
    if not reason:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }


def _handle_claude_post_tool(payload: dict) -> dict:
    err = _extract_claude_error(payload)
    if not err:
        return {}
    ti = payload.get("tool_input") or {}
    target = str(ti.get("command") or ti.get("file_path") or "")
    _log_friction(
        tool=str(payload.get("tool_name") or ""),
        cwd=str(payload.get("cwd") or ""),
        target=target,
        error=err,
    )
    return {}


def _handle_claude_stop(payload: dict) -> dict:
    if payload.get("stop_hook_active"):
        return {}
    reason = _uncommitted_risk_reason(payload, "session_id")
    return {"decision": "block", "reason": reason} if reason else {}


_HANDLERS = {
    "antigravity-pre-tool": _handle_antigravity_pre_tool,
    "antigravity-post-tool": _handle_antigravity_post_tool,
    "antigravity-stop": _handle_antigravity_stop,
    "claude-pre-tool": _handle_claude_pre_tool,
    "claude-post-tool": _handle_claude_post_tool,
    "claude-stop": _handle_claude_stop,
}


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--harness":
        sys.stdout.write("{}\n")
        return 0
    mode = sys.argv[2]
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        fallback = {"decision": "allow"} if mode == "antigravity-pre-tool" else {}
        sys.stdout.write(json.dumps(fallback) + "\n")
        return 0

    handler = _HANDLERS.get(mode)
    out = handler(payload) if handler else {}
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
