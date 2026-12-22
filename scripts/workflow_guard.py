#!/usr/bin/env python3
"""Deterministic repository workflow-guard hook for Antigravity and Claude Code (stdlib only)."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import surface_router as sr
from workflow_guard_rules import (
    _classify_cred_path,
    _classify_self_mod,
    _git_out,
    classify_command,
)

__all__ = ["_classify_cred_path", "_classify_self_mod", "_git_out", "classify_command", "main"]

STATE_DIR = pathlib.Path.home() / ".local" / "state" / "workflow-guard"
_EXIT_CODE_RE = re.compile(r"Command exited with code (\d+)\b")
_WRITE_TOOL_NAMES = frozenset(
    {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "apply_patch",
        "Write",
        "Edit",
        "MultiEdit",
        "NotebookEdit",
    }
)
_AG_KEYS = ("CommandLine", "Command", "TargetFile", "Path", "SearchPath", "DirectoryPath", "Query")
_ALLOW_STOP = (None, "", "NO_TOOL_CALL")
_MODES_A = ("antigravity-pre-tool", "claude-pre-tool", "antigravity-post-tool")
_MODES_B = ("claude-post-tool", "claude-post-tool-failure", "antigravity-stop", "claude-stop")
_VALID_MODES = frozenset((*_MODES_A, *_MODES_B))
SECRET_RE = re.compile(
    r"(github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9_]{12,}|"
    r"AIza[0-9A-Za-z\-_]{20,}|ya29\.[0-9A-Za-z\-_]+|"
    r"sk-[A-Za-z0-9\-_]{16,}|A[KS]IA[0-9A-Z]{16}|"
    r"Bearer\s+[A-Za-z0-9\-._~+/]+=*|://[^/\s:@]+:[^/\s@]+@)"
)


def _resolve_repo_root(payload: dict) -> str:
    wps = payload.get("workspacePaths")
    exp = str(payload.get("cwd") or (wps[0] if isinstance(wps, list) and wps else ""))
    fb = str(pathlib.Path(__file__).resolve().parents[1])
    for cand in (exp or os.getcwd() or fb, *(() if exp else (fb,))):
        rc, out = _git_out(cand, "rev-parse", "--show-toplevel")
        if rc == 0 and out.strip():
            return out.strip()
    return exp or fb


def _log_friction(
    *, tool: str, cwd: str, target: str, error: str, phase: str = "post_tool", rule_id: str = ""
) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    rc, out = _git_out(cwd, "rev-parse", "--show-toplevel")
    c_val = (out.strip() if (rc == 0 and out.strip()) else cwd) or os.getcwd()
    t_val = SECRET_RE.sub("[REDACTED]", target.replace("\n", " ").strip())[:160]
    e_val = SECRET_RE.sub("[REDACTED]", error.replace("\n", " ").strip())[:240]
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    row = dict(ts=ts, phase=phase, tool=tool, cwd=c_val, rule_id=rule_id, target=t_val, error=e_val)
    with (STATE_DIR / "friction.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _extract_transcript_cmd_error(transcript_path: str) -> str:
    if not transcript_path or not os.path.isfile(transcript_path):
        return ""
    try:
        with open(transcript_path, "rb") as fh:
            head = fh.read(2048).decode("utf-8", errors="replace").split("Command output:", 1)[0]
            if m := _EXIT_CODE_RE.search(head):
                return f"Command exited with code {int(m.group(1))}" if int(m.group(1)) != 0 else ""
            fh.seek(max(0, os.path.getsize(transcript_path) - 262144), os.SEEK_SET)
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    for ln in reversed(tail.splitlines()):
        hdr = ln.split("Command output:", 1)[0] if "Command exited with code" in ln else ""
        if m := _EXIT_CODE_RE.search(hdr):
            return f"Command exited with code {int(m.group(1))}" if int(m.group(1)) != 0 else ""
    return ""


def _extract_claude_error(payload: dict) -> str:
    if err := str(payload.get("error") or "").strip():
        return err
    resp = payload.get("tool_response") or payload.get("toolUseResult")
    if not isinstance(resp, dict):
        return ""
    if resp.get("is_error") or resp.get("error"):
        return str(resp.get("error") or resp.get("stderr") or "tool error").strip()
    if isinstance(code := resp.get("exit_code"), int) and code != 0:
        stderr = str(resp.get("stderr") or "").strip()
        return f"exit {code}: {stderr}" if stderr else f"exit {code}"
    return ""


def _diff_by_path(cwd: str, paths: list[str]) -> tuple[dict[str, str], str]:
    by_path: dict[str, str] = {}
    rc, out = _git_out(cwd, "diff", "-U0", "HEAD", "--", *paths)
    raw_diff, cur = (out if rc == 0 else ""), None
    for line in raw_diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:].strip()
            by_path.setdefault(cur, "")
        elif cur is not None and line.startswith("+"):
            by_path[cur] = f"{by_path[cur]}\n{line}" if by_path[cur] else line
    for rel in paths:
        fpath = pathlib.Path(cwd) / rel
        if rel not in by_path and fpath.is_file() and fpath.stat().st_size <= 65536:
            txt = fpath.read_text(encoding="utf-8", errors="replace")
            by_path[rel] = "\n".join(f"+{ln}" for ln in txt.splitlines())
    material = f"{sorted(paths)}--{raw_diff}--{sorted(by_path.items())}"
    return by_path, hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _record_stop_seen(key: str) -> bool:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    seen_file = STATE_DIR / "stop-seen.json"
    with (STATE_DIR / "stop-seen.lock").open("a+", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        try:
            raw_seen = json.loads(seen_file.read_text(encoding="utf-8"))
            seen = raw_seen if isinstance(raw_seen, list) else []
        except (OSError, json.JSONDecodeError):
            seen = []
        if key not in seen:
            seen_file.write_text(json.dumps([*seen, key][-100:]), encoding="utf-8")
            return True
    return False


def _uncommitted_risk_reason(payload: dict, conv_key: str) -> str | None:
    cwd = _resolve_repo_root(payload)
    rc, status_out = _git_out(cwd, "status", "--porcelain")
    if rc != 0 or not status_out.strip():
        return None
    paths = [ln[3:].strip().split(" -> ")[-1] for ln in status_out.splitlines() if len(ln) > 3]
    diff_map, digest = _diff_by_path(cwd, paths)
    surfaces = sr.classify_paths(paths, diff_text_by_path=diff_map)
    risky = sorted(s for s in surfaces if s in sr.HIGH_RISK_SURFACES)
    if not risky or not _record_stop_seen(f"{payload.get(conv_key) or cwd}:{digest}"):
        return None
    skills = [
        "/adversarial-audit",
        "/open-code-review-delegate",
        *(["/state-machine-audit"] if "state_machine" in risky else []),
    ]
    return (
        f"Uncommitted high-risk surfaces ({', '.join(risky)}) in {', '.join(paths[:4])}. "
        f"Run `just preflight`, verify via {' and '.join(skills)}, and list Unknowns."
    )


def _claude_decision(d: str, r: str) -> dict:
    inner = dict(hookEventName="PreToolUse", permissionDecision=d, permissionDecisionReason=r)
    return {"hookSpecificOutput": inner}


def _handle_pre_tool(mode: str, payload: dict) -> dict:
    is_ag, cwd = mode.startswith("antigravity"), _resolve_repo_root(payload)
    if cwd and (pathlib.Path(cwd) / ".agents" / "PAUSE").exists():
        pause = ".agents/PAUSE kill-switch is active; wait for operator to remove it."
        return {"decision": "ask", "reason": pause} if is_ag else _claude_decision("ask", pause)
    if is_ag:
        tc = payload.get("toolCall") or {}
        tname, args = str(tc.get("name") or ""), tc.get("args") or {}
        cmd = path_arg = next((str(args[k]) for k in _AG_KEYS if args.get(k)), "")
        tool_label, is_cmd = tname or "run_command", tname in ("", "run_command")
    else:
        ti, tname = payload.get("tool_input") or {}, str(payload.get("tool_name") or "Bash")
        cmd = str(ti.get("command") or "")
        path_arg = str(ti.get("file_path") or ti.get("path") or ti.get("SearchPath") or "")
        tool_label, is_cmd = tname or "Bash", tname in ("", "Bash")
    v = classify_command(cmd, cwd) if is_cmd else _classify_cred_path(path_arg, cwd)
    if v is None and not is_cmd and tool_label in _WRITE_TOOL_NAMES:
        v = _classify_self_mod(path_arg, cwd)
    if v:
        tgt, err = (cmd if is_cmd else path_arg), f"{v[0]}: {v[1]}"
        _log_friction(
            tool=tool_label,
            cwd=cwd,
            target=tgt,
            error=err,
            phase="pre_tool_blocked",
            rule_id=f"pre_tool_{v[0]}",
        )
    if is_ag:
        return {"decision": "allow"} if v is None else {"decision": v[0], "reason": v[1]}
    return {} if v is None else _claude_decision(v[0], v[1])


def _handle_post_tool(mode: str, payload: dict) -> dict:
    cwd = _resolve_repo_root(payload)
    if mode.startswith("antigravity"):
        tc = payload.get("toolCall") or {}
        tname, args = str(tc.get("name") or ""), tc.get("args") or {}
        tp = str(payload.get("transcriptPath") or "")
        err = str(payload.get("error") or "").strip() or (
            _extract_transcript_cmd_error(tp) if tname == "run_command" else ""
        )
        target = next((str(args[k]) for k in _AG_KEYS if args.get(k)), "")
    else:
        ti = payload.get("tool_input") or {}
        tname, err = str(payload.get("tool_name") or ""), _extract_claude_error(payload)
        target = str(ti.get("command") or ti.get("file_path") or ti.get("path") or "")
    if err:
        _log_friction(tool=tname, cwd=cwd, target=target, error=err)
    return {}


def _handle_stop(mode: str, payload: dict) -> dict:
    if mode.startswith("antigravity"):
        if payload.get("continuationActive") or payload.get("terminationReason") not in _ALLOW_STOP:
            return {"decision": "allow"}
        r = _uncommitted_risk_reason(payload, "conversationId")
        return {"decision": "continue", "reason": r} if r else {"decision": "allow"}
    r = None if payload.get("stop_hook_active") else _uncommitted_risk_reason(payload, "session_id")
    return {"decision": "block", "reason": r} if r else {}


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--harness":
        sys.stdout.write("{}\n")
        return 0
    mode, raw = sys.argv[2], sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise json.JSONDecodeError("expected object", raw, 0)
    except json.JSONDecodeError:
        msg = "Malformed PreToolUse hook JSON; refusing fail-closed."
        ag_fb, cl_fb = dict(decision="deny", reason=msg), _claude_decision("deny", msg)
        fb = {"antigravity-pre-tool": ag_fb, "claude-pre-tool": cl_fb}
        sys.stdout.write(json.dumps(fb.get(mode, {})) + "\n")
        return 0
    h = (
        _handle_pre_tool
        if "-pre-" in mode
        else (_handle_post_tool if "-post-" in mode else _handle_stop)
    )
    sys.stdout.write(json.dumps(h(mode, payload) if mode in _VALID_MODES else {}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
