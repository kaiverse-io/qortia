#!/usr/bin/env python3
"""Pure shell/path classification rules for workflow_guard (stdlib only)."""

from __future__ import annotations

import os
import pathlib
import posixpath
import re
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Sequence

_SEPARATORS = frozenset(";\n\r()|&") | {"&&", "||"}
_SHELL_BINS = frozenset(["sh", "bash", "zsh", "dash", "ksh"])
_WRAPPERS = frozenset(["command", "nohup", "time", "builtin"])
_INTERPRETERS = frozenset(["python", "python3", "node", "ruby", "perl", "php", "lua", "awk", "sed"])
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_QUOTED_STR_RE = re.compile(r"""['"]([^'"]+)['"]""")
_SELF_MOD_SUFFIXES = (
    "/.claude/settings.json",
    "/.agents/hooks.json",
    "/.vscode/tasks.json",
    "/.envrc",
)
_GIT_ARG_FLAGS = frozenset(["-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"])
_PUSH_VAL_FLAGS = frozenset(["-o", "--push-option", "--receive-pack", "--exec", "--repo"])
_XARGS_VAL_FLAGS = frozenset(["-I", "-J", "-L", "-n", "-P", "-s", "-a", "-d", "-E", "-e"])
_ENV_SUDO_FLAGS = frozenset(["-u", "-C", "-S", "-g"])
_SYS_TMP = posixpath.normpath(tempfile.gettempdir())
_SAFE_TMP_PREFIXES = (f"{_SYS_TMP}/", "/" + "tmp/", "/private/" + "tmp/")
_SAFE_CACHE_DIRS = frozenset([".pytest_cache", ".mypy_cache", ".ruff_cache"])
_SAFE_ENV_NAMES = frozenset(
    [".env.example", ".env.sample", ".env.template", ".env.schema", ".env.test"]
)
_META_BINS = frozenset(["ls", "stat", "test", "[", "chmod"])
_MAIN_REFS = ("main", "master", "refs/heads/main", "refs/heads/master")
_KEYCHAIN_OPS = frozenset(
    ["find-generic-password", "find-internet-password", "dump-keychain", "export"]
)
_CRED_A = ("/.aws/credentials", "/.aws/config", "/.aws/sso/cache/", "/.config/gh/hosts.yml")
_CRED_B = ("/.config/gcloud/credentials.db", "/.config/gcloud/access_tokens.db", "/.npmrc")
_CRED_C = ("/.config/gcloud/application_default_credentials.json", "/.docker/config.json")
_CRED_D = ("/.git-credentials", "/.kube/config", "/Library/Keychains/", "/.netrc", "/.pypirc")
_CRED_SUBSTRINGS = (*_CRED_A, *_CRED_B, *_CRED_C, *_CRED_D)


def _git_out(cwd: str, *args: str) -> tuple[int, str]:
    if not (cwd and os.path.isdir(cwd) and (git_exe := shutil.which("git"))):
        return 1, ""
    try:
        proc = subprocess.run(  # noqa: S603 -- git resolved via shutil.which
            [git_exe, "-C", cwd, *args], capture_output=True, text=True, timeout=2, check=False
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _tokenize(cmd: str) -> list[str]:
    spaced = cmd.replace("\r\n", "\n").replace("\n", " ; ")
    try:
        lexer = shlex.shlex(spaced, posix=True, punctuation_chars=";|&()")
        lexer.whitespace = " \t"
        return list(lexer)
    except ValueError:
        return re.sub(r"([;|&\(\)])", r" \1 ", spaced).split()


def _extract_subshells(cmd: str) -> list[str]:
    found: list[str] = []
    i, n = 0, len(cmd)
    while i < n:
        if cmd[i : i + 2] in ("$(", "<(", ">("):
            depth, start, j = 1, i + 2, i + 2
            while j < n and depth:
                if cmd[j : j + 2] in ("$(", "<(", ">("):
                    depth, j = depth + 1, j + 2
                    continue
                depth += (cmd[j] == "(") - (cmd[j] == ")")
                j += 1
            if start < j - 1:
                found.append(cmd[start : j - 1])
            i = j
        elif cmd[i] == "`":
            end = cmd.find("`", i + 1)
            if end > i + 1:
                found.append(cmd[i + 1 : end])
                i = end + 1
            else:
                i += 1
        else:
            i += 1
    return found


def _split_segments(cmd: str, *, depth: int = 0) -> list[list[str]]:
    if depth < 3:
        cmd = " ; ".join([cmd, *_extract_subshells(cmd)])
    segments, cur = [], []
    for tok in _tokenize(cmd):
        if tok in _SEPARATORS or (tok and set(tok) <= {";", "|", "&"}):
            if cur:
                segments.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        segments.append(cur)
    expanded: list[list[str]] = []
    for seg in segments:
        expanded.append(seg)
        if depth < 3 and (payload := _extract_shell_c(seg)):
            expanded.extend(_split_segments(payload, depth=depth + 1))
    return expanded


def _consume_flags(
    toks: Sequence[str], i: int, vflags: frozenset[str], env: list[str] | None = None, skip: int = 0
) -> int:
    while i < len(toks):
        t = toks[i]
        if env is not None and _ENV_ASSIGN_RE.match(t):
            env.append(t)
            i += 1
        elif t in vflags and i + 1 < len(toks):
            i += 2
        elif t == "--":
            return min(i + 1 + skip, len(toks))
        elif t.startswith("-"):
            i += 1
        else:
            break
    return min(i + skip, len(toks))


def _unwrap_prefix(tokens: Sequence[str]) -> tuple[list[str], list[str]]:
    env_vars: list[str] = []
    idx = 0
    while idx < len(tokens):
        tok, base = tokens[idx], pathlib.PurePosixPath(tokens[idx]).name
        if _ENV_ASSIGN_RE.match(tok):
            env_vars.append(tok)
            idx += 1
        elif base in _WRAPPERS:
            idx += 1
        elif base in ("env", "sudo"):
            idx = _consume_flags(tokens, idx + 1, _ENV_SUDO_FLAGS, env_vars)
        elif base == "timeout":
            idx = _consume_flags(tokens, idx + 1, frozenset({"-k", "-s"}), None, 1)
        elif base == "nice":
            idx = _consume_flags(tokens, idx + 1, frozenset({"-n"}), None)
        elif base == "xargs":
            idx = _consume_flags(tokens, idx + 1, _XARGS_VAL_FLAGS, None)
        else:
            break
    return env_vars, list(tokens[idx:])


def _extract_shell_c(tokens: Sequence[str]) -> str | None:
    _, core = _unwrap_prefix(tokens)
    base = pathlib.PurePosixPath(core[0]).name if core else ""
    if base == "eval" and len(core) > 1:
        return " ".join(core[1:])
    if base not in _SHELL_BINS:
        return None
    idx = 1
    while idx < len(core):
        tok = core[idx]
        if tok in ("-o", "+o") and idx + 1 < len(core):
            idx += 2
        elif tok == "--" or not tok.startswith("-"):
            return None
        elif not tok.startswith("--") and "c" in tok[1:]:
            return core[idx + 1] if idx + 1 < len(core) else None
        else:
            idx += 1
    return None


def _is_safe_rm_target(raw: str) -> bool:
    if not raw or raw.startswith("-"):
        return True
    if ".." in raw.replace("\\", "/").split("/"):
        return False
    if re.match(r"^\$\{?TMPDIR\}?/.+", raw):
        return True
    norm = posixpath.normpath(raw.rstrip("/") or "/")
    if norm in ("/", ".", "..") or norm.startswith("../"):
        return False
    in_tmp = any(norm == p.rstrip("/") or norm.startswith(p) for p in _SAFE_TMP_PREFIXES)
    return norm.lstrip("./") in _SAFE_CACHE_DIRS or in_tmp


def _classify_git_push(args: Sequence[str], cwd: str = "") -> tuple[str, str] | None:
    if any(a in ("-f", "--force") or a.startswith(("--force-with-lease", "+")) for a in args):
        return ("ask", "Irreversible force-push detected. Confirm intent and target branch.")
    non_flags, has_repo_opt, i = [], False, 0
    while i < len(args):
        a = args[i]
        if a in _PUSH_VAL_FLAGS and i + 1 < len(args):
            has_repo_opt = has_repo_opt or (a == "--repo")
            i += 2
            continue
        has_repo_opt = has_repo_opt or a.startswith("--repo=")
        if not a.startswith("-"):
            non_flags.append(a)
        i += 1
    targets = non_flags if has_repo_opt else (non_flags[1:] if len(non_flags) >= 2 else [])
    hits_main = any(t.lstrip("+").split(":")[-1] in _MAIN_REFS for t in targets)
    is_del = bool({"--delete", "-d"} & set(args))
    if not targets and not is_del and cwd:
        rc, br = _git_out(cwd, "symbolic-ref", "--short", "HEAD")
        hits_main = hits_main or (rc == 0 and br.strip() in _MAIN_REFS)
    if "--all" in args or "--mirror" in args or (hits_main and not is_del):
        return ("ask", "Direct push targeting main/master detected. Use a feature branch PR.")
    return None


def _classify_git(core: Sequence[str], cwd: str = "") -> tuple[str, str] | None:
    if any("core.hookspath" in tok.lower() for tok in core[1:]):
        return ("deny", "Overriding git core.hooksPath is forbidden; fix the failing hook instead.")
    si = _consume_flags(core, 1, _GIT_ARG_FLAGS)
    sub, args = (core[si], list(core[si + 1 :])) if si < len(core) else ("", [])
    short_n = any(a.startswith("-") and not a.startswith("--") and "n" in a[1:] for a in args)
    if "--no-verify" in args or (sub == "commit" and short_n):
        return ("deny", "Bypassing git hooks (--no-verify / -n) is forbidden; fix the check.")
    if sub == "commit" and any("co-authored-by:" in a.lower() for a in args):
        return ("deny", "Co-authored-by trailers are forbidden by repository policy.")
    if sub == "push":
        return _classify_git_push(args, cwd=cwd)
    if sub == "reset" and "--hard" in args:
        return ("ask", "Irreversible `git reset --hard` detected. Confirm before discarding work.")
    short_f = any(a.startswith("-") and not a.startswith("--") and "f" in a[1:] for a in args)
    if sub == "clean" and ("--force" in args or short_f):
        return ("ask", "Destructive `git clean -f` detected. Confirm target directory first.")
    return None


def _classify_rm(core: Sequence[str]) -> tuple[str, str] | None:
    flags = [a for a in core[1:] if a.startswith("-") and a != "--"]
    short = "".join(f[1:] for f in flags if not f.startswith("--"))
    is_rf = "--recursive" in flags or "--force" in flags or "r" in short.lower() or "f" in short
    if is_rf and any(not _is_safe_rm_target(t) for t in core[1:] if not t.startswith("-")):
        return ("ask", "Recursive/force delete outside /tmp detected. Confirm target path.")
    return None


def _path_variants(raw: str, cwd: str = "") -> tuple[str, ...]:
    exp = os.path.expanduser(raw)
    lex = posixpath.normpath(exp).replace("\\", "/")
    base = exp if os.path.isabs(exp) or not cwd else os.path.join(cwd, exp)
    real = os.path.realpath(base).replace("\\", "/")
    if not os.path.exists(base):
        parent = os.path.dirname(base)
        if parent and os.path.exists(parent):
            parent_real = os.path.realpath(parent).replace("\\", "/")
            real = posixpath.join(parent_real, os.path.basename(base))
    return (lex, real) if real != lex else (lex,)


def _classify_cred_path(raw: str, cwd: str = "") -> tuple[str, str] | None:
    if not raw:
        return None
    if "=" in raw and (rhs := raw.split("=", 1)[1]) and (hit := _classify_cred_path(rhs, cwd)):
        return hit
    if raw.startswith("-"):
        return None
    for norm in _path_variants(raw, cwd):
        base = posixpath.basename(norm)
        if base.startswith(".env") and base not in _SAFE_ENV_NAMES:
            return ("deny", f"Direct access to secret file `{base}` is forbidden; use template.")
        is_key = "/.ssh/" in norm and (base.startswith("id_") or base.endswith(".pem"))
        if (is_key and not base.endswith(".pub")) or any(s in norm for s in _CRED_SUBSTRINGS):
            return ("deny", "Direct access to host credential store is forbidden; use daemon.")
    return None


def _classify_self_mod(raw: str, cwd: str = "") -> tuple[str, str] | None:
    if not raw:
        return None
    for norm in _path_variants(raw, cwd):
        padded = norm if norm.startswith("/") else f"/{norm}"
        if any(padded.endswith(s) for s in _SELF_MOD_SUFFIXES) or "/.git/hooks/" in padded:
            name = posixpath.basename(norm)
            return ("ask", f"Editing hook/auto-exec config `{name}` needs approval.")
    return None


def _classify_cred_cmd(exe: str, core: Sequence[str], cwd: str = "") -> tuple[str, str] | None:
    args = core[1:]
    gh_bad = args[:2] in (["auth", "token"], ["repo", "delete"]) or "--show-token" in args
    if exe == "gh" and (gh_bad or args[:3] == ["config", "get", "oauth_token"]):
        return ("deny", "Exfiltrating raw GitHub tokens or deleting repositories is forbidden.")
    if exe == "gcloud" and any(a in ("print-access-token", "print-identity-token") for a in args):
        return ("deny", "Printing raw GCP bearer tokens is forbidden; pass flags directly.")
    if exe == "security" and (set(args) & _KEYCHAIN_OPS):
        return ("deny", "Dumping macOS Keychain secrets is forbidden.")
    if exe in _META_BINS:
        return None
    lits = [lit for t in args for lit in _QUOTED_STR_RE.findall(t)] if exe in _INTERPRETERS else []
    return next((h for c in [*args, *lits] if (h := _classify_cred_path(c, cwd))), None)


def _classify_segment(seg: Sequence[str], cwd: str = "") -> tuple[str, str] | None:
    env_vars, core = _unwrap_prefix(seg)
    if any(v.startswith("ALLOW_DIRECT_MAIN_PUSH=") for v in env_vars):
        return ("deny", "ALLOW_DIRECT_MAIN_PUSH is human-only; push a feature branch PR instead.")
    if not core:
        return None
    exe = pathlib.PurePosixPath(core[0]).name
    hook_bypass = any(
        v in ("HUSKY=0", "PRE_COMMIT_ALLOW_NO_CONFIG=1") or v.startswith("SKIP=") for v in env_vars
    )
    if hook_bypass and exe in ("git", "pre-commit"):
        return ("deny", "Bypassing hooks via HUSKY=0/PRE_COMMIT_ALLOW_NO_CONFIG/SKIP is forbidden.")
    if exe == "pre-commit" and len(core) >= 2 and core[1] == "uninstall":
        return ("deny", "pre-commit uninstall is forbidden; fix the failing hook instead.")
    if cred := _classify_cred_cmd(exe, core, cwd):
        return cred
    if exe == "gh" and core[1:3] in (["issue", "close"], ["pr", "merge"]):
        return ("ask", "Irreversible GitHub PR/issue action detected. Confirm intent and target.")
    if exe == "git":
        return _classify_git(core, cwd)
    return _classify_rm(core) if exe == "rm" else None


def classify_command(cmd: str, cwd: str = "") -> tuple[str, str] | None:
    ask_hit: tuple[str, str] | None = None
    for seg in _split_segments(cmd) if cmd.strip() else ():
        if (verdict := _classify_segment(seg, cwd)) and verdict[0] == "deny":
            return verdict
        ask_hit = ask_hit or verdict
    return ask_hit
