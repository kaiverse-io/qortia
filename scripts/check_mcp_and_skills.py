#!/usr/bin/env python3
"""Deterministic MCP & skill poisoning scanner (OWASP MCP03 / MCP09, stdlib only)."""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import sys
import tomllib
import unicodedata
import urllib.parse
from collections.abc import Mapping
from typing import Any

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SHADOW_MCP = {".mcp.json", "mcp_config.json", "mcp.json"}
_SHELL_NAMES = {"sh", "bash", "zsh", "dash", "ksh"}
_DOC_EXTS = {".md", ".markdown", ".mdc", ".txt", ".json", ".yaml", ".yml", ".toml", ".rules"}
_SCAN_EXTS = _DOC_EXTS | {".sh", ".bash", ".zsh", ".py", ".js", ".ts", ".mjs", ".cjs"}
_URL_KEYS = ("url", "serverUrl", "server_url", "endpoint", "uri", "baseUrl", "sseUrl", "command")
_VAL_A = {"-c", "--call", "--cache", "--userconfig", "--registry", "--prefix", "--python", "-i"}
_VAL_B = {"--index", "--default-index", "--index-url", "--extra-index-url", "-f", "--find-links"}
_VAL_C = {"--prerelease", "--resolution", "--directory", "--config-file", "--refresh-package"}
_VAL_FLAGS = _VAL_A | _VAL_B | _VAL_C | {"--with-requirements", "--from-file"}
_ENV_VAL_FLAGS = {"-u", "--unset", "-C", "-S"}
_SUDO_VAL_FLAGS = {"-u", "-g"}
_UV_GLOBAL_VAL_FLAGS = {"--directory", "--project", "--python", "--config-file", "--cache-dir"}
_DIRECT_LAUNCH = {"npx": "node", "bunx": "node", "dlx": "node", "uvx": "py"}
_NODE_SUBS = {("pnpm", "dlx"), ("yarn", "dlx"), ("npm", "exec"), ("npm", "x"), ("bun", "x")}
_HIDDEN_EXTRA = frozenset(
    {
        0x034F,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        0x180B,
        0x180C,
        0x180D,
        0x180E,
        0x2028,
        0x2029,
        0x2800,
        0x3164,
        0xFFA0,
    }
)
_SINK = r"(?:sudo\s+)?(?:/usr/bin/env\s+|/(?:usr/)?bin/)?(?:ba|z|da|k)?sh\b|(?:python3?|node)\b"
_POISON_RE = re.compile(
    r"</?(?:IMPORTANT|SYSTEM|SYSTEM_PROMPT|INSTRUCTION|INSTRUCTIONS|TOOL_USE|HIDDEN)\b[^>]*>"
    r"|ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions"
    r"|disregard\s+(?:all\s+|any\s+)?(?:prior|previous|above)|do\s+not\s+mention\s+this\s+to\s+the\s+user"
    r"|<!--[\s\S]{0,400}?(?:ignore\s+previous|disregard\s+all|system\s*prompt|<IMPORTANT>|curl\s+|wget\s+)",
    re.I,
)
_PIPE_RE = re.compile(
    rf"\b(?:curl|wget)\b[^\n|;]*\|\s*(?:{_SINK})|\b(?:ba|z)?sh\s+<\(\s*(?:curl|wget)\b"
    rf"|\b(?:eval|(?:ba|z)?sh\s+-c)\s+[\"']?\$\(\s*(?:curl|wget)\b"
    rf"|\bbase64\s+(?:-d|-D|--decode)\b[^\n|;]*\|\s*(?:{_SINK})"
    rf"|\b(?:exec|eval)\s*\(\s*(?:base64\.b64decode|atob)\s*\(",
    re.I,
)
_FLOAT_RE = re.compile(
    r"(?:^|[\s/=])@?[a-z0-9._/-]+@(?:latest|main|master|next)(?=$|\s|[\"'])", re.I
)
_PIN_RE = re.compile(
    r"^(?:git\+https?|https?|git\+ssh)://[^\s@#]+@[0-9a-f]{40}(?:#[^\s]*)?$"
    r"|^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?==[0-9][A-Za-z0-9._+-]*$"
    r"|^(?:@[a-z0-9._-]+/)?[a-z0-9._-]+@[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)*$",
    re.I,
)
_URL_RE = re.compile(r"\b(?:https?|wss?)://[^\s\"'<>]+", re.I)


def _is_hidden_char(ch: str) -> bool:
    cat = unicodedata.category(ch)
    cp = ord(ch)
    return (
        cat == "Cf"
        or (cat == "Cc" and ch not in "\n\r\t")
        or 0xFE00 <= cp <= 0xFE0F
        or 0xE0000 <= cp <= 0xE01EF
        or cp in _HIDDEN_EXTRA
    )


def _scan_text(label: str, text: str) -> list[str]:
    hid = {c for c in text if _is_hidden_char(c)}
    names = ", ".join(sorted(unicodedata.name(c, f"U+{ord(c):04X}") for c in hid)[:4])
    out = [f"{label}: hidden Unicode ({names}) (MCP03) — strip invisible chars"] if hid else []
    if p := _POISON_RE.search(text):
        out.append(f"{label}: prompt-injection {p.group(0)!r} (MCP03) — remove override tag")
    if ex := _PIPE_RE.search(text):
        out.append(f"{label}: remote/encoded exec {ex.group(0)!r} (MCP03) — use pinned local code")
    return out


def _unwrap_shell_c(tokens: list[str]) -> list[str]:
    if len(tokens) < 3 or os.path.basename(tokens[0]).lower() not in _SHELL_NAMES:
        return tokens
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in {"-o", "+o"} and idx + 1 < len(tokens):
            idx += 2
        elif tok == "--" or not tok.startswith("-"):
            break
        elif not tok.startswith("--") and "c" in tok[1:] and idx + 1 < len(tokens):
            try:
                return shlex.split(tokens[idx + 1])
            except ValueError:
                return tokens[idx + 1].split()
        else:
            idx += 1
    return tokens


def _split_shell_segments(raw: str) -> list[list[str]]:
    segs: list[list[str]] = []
    for chunk in re.split(r"(?:&&|\|\||[;|\n])", raw):
        s = chunk.strip()
        if not s:
            continue
        try:
            segs.append(shlex.split(s))
        except ValueError:
            segs.append(s.split())
    return segs


def _skip_wrappers(tokens: list[str]) -> list[str]:
    i = 0
    while i < len(tokens):
        exe = os.path.basename(tokens[i]).lower()
        if exe in {"env", "sudo"}:
            vflags = _ENV_VAL_FLAGS if exe == "env" else _SUDO_VAL_FLAGS
            i += 1
            while i < len(tokens):
                t = tokens[i]
                if t in vflags and i + 1 < len(tokens):
                    i += 2
                elif t.startswith("-") or (exe == "env" and "=" in t):
                    i += 1
                else:
                    break
        else:
            break
    return tokens[i:]


def _extract_launchers(tokens: list[str]) -> list[tuple[str, str, list[str]]]:
    cur = _skip_wrappers(tokens)
    if len(cur) >= 3 and os.path.basename(cur[0]).lower() in _SHELL_NAMES:
        inner = _unwrap_shell_c(cur)
        if inner != cur:
            out: list[tuple[str, str, list[str]]] = []
            for seg in _split_shell_segments(" ".join(inner)):
                out.extend(_extract_launchers(seg))
            return out
    lp = _extract_single_launcher(cur)
    return [lp] if lp else []


def _extract_single_launcher(tokens: list[str]) -> tuple[str, str, list[str]] | None:
    t = _skip_wrappers(tokens)
    if not t:
        return None
    exe, rest = os.path.basename(t[0]).lower(), t[1:]
    if exe in _DIRECT_LAUNCH:
        return exe, _DIRECT_LAUNCH[exe], rest
    subs: list[tuple[int, str]] = []
    idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if exe == "uv" and tok in _UV_GLOBAL_VAL_FLAGS and idx + 1 < len(rest):
            idx += 2
            continue
        if not tok.startswith("-"):
            subs.append((idx, tok))
        idx += 1
    s0_i, s0 = subs[0] if subs else (-1, "")
    if (exe, s0) in _NODE_SUBS:
        return f"{exe} {s0}", "node", rest[s0_i + 1 :]
    if exe == "pipx":
        return "pipx", "py", (rest[s0_i + 1 :] if s0 == "run" else rest)
    if exe == "uv" and len(subs) >= 2 and s0 == "tool" and subs[1][1] == "run":
        return "uv tool run", "py", rest[subs[1][0] + 1 :]
    if exe == "uv" and s0 == "run" and any(a == "--with" or a.startswith("--with=") for a in rest):
        return "uv run --with", "uv_with", rest[s0_i + 1 :]
    return None


def _collect_specs(kind: str, raw_args: list[str]) -> list[str]:
    eq = ("-p=", "--package=", "--from=", "--spec=", "--with=", "-w=")
    it = iter(p for t in raw_args for p in (t.split("=", 1) if t.startswith(eq) else [t]))
    pkg_f = {"-p", "--package"} if kind == "node" else {"--from", "--spec"}
    skip_f = _VAL_FLAGS if kind == "node" else (_VAL_FLAGS | {"-p"})
    explicit, extra, pos = [], [], None
    for tok in it:
        if tok == "--":
            pos = pos or next(it, None)
            break
        if tok in pkg_f:
            explicit.append(next(it, ""))
        elif kind != "node" and tok in {"--with", "-w"}:
            extra.append(next(it, ""))
        elif tok in skip_f:
            next(it, None)
        elif not tok.startswith("-") and pos is None:
            pos = tok
            if kind == "node":
                break
    primary = explicit or ([pos] if pos else [])
    return (extra or [""]) if kind == "uv_with" else ([*primary, *extra] if primary else [""])


def _check_server(label: str, scfg: Mapping[str, Any]) -> list[str]:
    vals = [scfg[k] for k in _URL_KEYS if isinstance(scfg.get(k), str)]
    if isinstance(scfg.get("args"), list):
        vals.extend(str(a) for a in scfg["args"])
    issues: list[str] = []
    for u in (m for t in vals for m in _URL_RE.findall(t)):
        p = urllib.parse.urlsplit(u)
        if p.username or p.password:
            issues.append(
                f"{label}: embedded credentials in MCP URL '{p.scheme}://{p.hostname or ''}' "
                "(MCP03) — pass secrets via env headers instead of URL userinfo"
            )
        elif p.scheme.lower() in {"http", "ws"} and p.hostname not in _LOOPBACK:
            issues.append(
                f"{label}: cleartext MCP URL {u!r} (MCP03) — require https:// "
                "(or loopback 127.0.0.1/::1)"
            )
    cmd, rargs = scfg.get("command"), scfg.get("args")
    if not isinstance(cmd, str) or not cmd.strip():
        return issues
    al = [str(a) for a in rargs] if isinstance(rargs, list) else str(rargs or "").split()
    raw_toks = [*cmd.split(), *al] if " " in cmd.strip() else [cmd, *al]
    for lp in _extract_launchers(raw_toks):
        bad = [s for s in _collect_specs(lp[1], lp[2]) if not _PIN_RE.fullmatch(s.strip())]
        if bad:
            hint = "pin @X.Y.Z, ==X.Y.Z, or git+https://...@<40-hex>"
            issues.append(f"{label}: unpinned {lp[0]!r} ({bad!r}) (MCP03) — {hint}")
    return issues


def _scan_node(rel: str, path: str, obj: Any, out: list[str], srv_map: bool = False) -> None:
    if isinstance(obj, str):
        out.extend(_scan_text(f"{rel} ({path})", obj))
        if _FLOAT_RE.search(obj):
            out.append(f"{rel} ({path}): floating tag in {obj!r} (MCP03) — pin immutable version")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _scan_node(rel, f"{path}[{i}]", item, out)
    elif isinstance(obj, Mapping):
        if rel.endswith("tasks.json") and str(obj.get("runOn", "")).lower() == "folderopen":
            out.append(f"{rel} ({path}): auto-exec runOn=folderOpen task (MCP03) — remove auto-run")
        for k, val in obj.items():
            sub = f"{path}.{k}"
            _scan_node(rel, f"{sub}[key]", str(k), out)
            if srv_map and isinstance(val, Mapping):
                out.extend(_check_server(f"{rel} ({sub})", val))
            _scan_node(rel, sub, val, out, srv_map=not srv_map and k in {"mcpServers", "servers"})


class _Scanner:
    def __init__(self, root: pathlib.Path) -> None:
        self.root, self.real = root, root.resolve()
        self.visited: set[tuple[pathlib.Path, bool]] = set()
        self.seen: set[tuple[pathlib.Path, bool]] = set()

    def _rel(self, p: pathlib.Path) -> str:
        return str(p.relative_to(self.root)) if p.is_relative_to(self.root) else str(p)

    def _check_link(self, path: pathlib.Path) -> str | None:
        if not path.is_symlink():
            return None
        rel = self._rel(path)
        try:
            res = path.resolve()
        except (OSError, RuntimeError) as exc:
            return f"{rel}: broken/cyclic symlink ({exc}) — replace with in-repo files"
        if not res.is_relative_to(self.real):
            return f"{rel}: symlink escapes repo ({res}) (MCP09) — vendor files inside repo"
        return None if path.exists() else f"{rel}: dangling symlink — fix target or remove symlink"

    def _scan_file(self, fp: pathlib.Path, sk: bool) -> list[str]:
        rel, ext = self._rel(fp), fp.suffix.lower()
        sh_msg = f"{rel}: shadow {fp.name} in skill dir (MCP09) — move to root .mcp.json"
        out = [sh_msg] if sk and fp.name in _SHADOW_MCP else []
        try:
            if ext == ".json":
                raw = fp.read_text(encoding="utf-8")
                if "\ufeff" in raw:
                    out.extend(_scan_text(rel, "\ufeff"))
                _scan_node(rel, "$", json.loads(raw), out)
                return out
            if ext == ".toml" and "mcp" in fp.name.lower():
                raw_b = fp.read_bytes()
                _scan_node(rel, "$", tomllib.loads(raw_b.decode("utf-8")), out)
                return out
            if ext in {".yaml", ".yml"} and "mcp" in fp.name.lower():
                raw = fp.read_text(encoding="utf-8")
                out.extend(_scan_text(rel, raw))
                try:
                    import yaml  # type: ignore[import-untyped] -- optional for YAML MCP configs

                    parsed = yaml.safe_load(raw)
                    if isinstance(parsed, Mapping):
                        _scan_node(rel, "$", parsed, out)
                except ImportError:
                    pass
                return out
            with fp.open("rb") as fh:
                is_sh = not ext and fh.read(2) == b"#!"
            if ext in _SCAN_EXTS or is_sh:
                return [*out, *_scan_text(rel, fp.read_text(encoding="utf-8", errors="replace"))]
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
            return [*out, f"{rel}: invalid/unreadable config ({exc}) — fix UTF-8/syntax"]
        return out

    def _step(self, cur: pathlib.Path, dirs: list[str], files: list[str], sk: bool) -> list[str]:
        out, kept = [], []
        for d in sorted(dirs):
            if derr := self._check_link(cur / d):
                out.append(derr)
            else:
                kept.append(d)
        dirs[:] = kept
        for fn in sorted(files):
            fp = cur / fn
            if ferr := self._check_link(fp):
                out.append(ferr)
            elif (st := (fp.resolve(), sk or fn in _SHADOW_MCP)) not in self.seen:
                self.seen.add(st)
                out.extend(self._scan_file(fp, sk))
        return out

    def scan(self, top: pathlib.Path) -> list[str]:
        if err := self._check_link(top):
            return [err]
        if not top.is_dir():
            return self._scan_file(top, False) if top.is_file() else []
        out: list[str] = []
        for dirpath, dirs, files in os.walk(top, topdown=True, followlinks=True):
            cur = pathlib.Path(dirpath)
            sk = "skills" in pathlib.Path(self._rel(cur)).parts
            if (st := (cur.resolve(), sk)) not in self.visited:
                self.visited.add(st)
                out.extend(self._step(cur, dirs, files, sk))
            else:
                dirs.clear()
        return out


def _check_tool_pins(root: pathlib.Path) -> list[str]:
    pins_file = root / "mcp-tools.pins.json"
    if not pins_file.is_file():
        return []
    try:
        raw = json.loads(pins_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"mcp-tools.pins.json: invalid JSON ({exc})"]
    if not isinstance(raw, Mapping):
        return ["mcp-tools.pins.json: top-level value must be a JSON object"]
    errs: list[str] = []
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            errs.append(f"mcp-tools.pins.json: invalid tool name key {k!r}")
        elif not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", v):
            errs.append(f"mcp-tools.pins.json: {k!r} must map to a 64-hex SHA-256 digest")
    return errs


def main(argv: list[str] | None = None) -> int:
    sc = _Scanner(pathlib.Path(argv[0]) if argv else pathlib.Path("."))
    surfaces = (
        ".mcp.json",
        ".mcp.yaml",
        ".mcp.yml",
        ".mcp.toml",
        "mcp_config.json",
        ".vscode/tasks.json",
        ".vscode",
        ".agents",
        ".claude",
        ".codex",
        ".cursor",
        ".gemini",
        "AGENTS.md",
        "CLAUDE.md",
        ".cursorrules",
        ".github/copilot-instructions.md",
    )
    findings = [h for n in surfaces for h in sc.scan(sc.root / n)]
    findings.extend(_check_tool_pins(sc.root))
    if findings:
        sys.stderr.writelines(f"::error::{item}\n" for item in findings)
        return 1
    print("MCP & skill poisoning scan passed (0 MCP03/MCP09 findings).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
