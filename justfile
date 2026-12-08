# Qortia — task runner
# https://just.systems  |  run `just` to see all targets

set dotenv-load := true

default:
    @just --list

# ── CI gates (called by .github/workflows/ci.yaml) ───────────────────────────
ci: ci-lint ci-test ci-docs ci-arch

# Starts as `just ci`; extend with real end-to-end checks aligned to OUTCOMES.md KPIs & guardrails.
verify: ci

# Fast (<1s, 0% sustained CPU) local deterministic preflight run automatically before ci-remote push.
preflight:
    @python3 scripts/check_anti_slop.py
    @if [ -f scripts/check_mcp_and_skills.py ]; then python3 scripts/check_mcp_and_skills.py; fi
    @if [ -f scripts/check_doc_truth.py ]; then python3 scripts/check_doc_truth.py; fi
    @just _ci-file-size
    @just _ci-gate-integrity
    @just _ci-agents-size
    @just _ci-skills
    @just _ci-outcomes
    @just _ci-commits
    @just _ci-memory
    @just _ci-rule-enforcers
    @just _ci-feature-map
    @python3 scripts/check_formal_models.py
    @just ci-arch

ci-lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src/
    @just _lint-imports
    @python3 scripts/check_anti_slop.py
    @if [ -f scripts/check_mcp_and_skills.py ]; then python3 scripts/check_mcp_and_skills.py; fi
    @if [ -f scripts/check_doc_truth.py ]; then python3 scripts/check_doc_truth.py; fi
    @if [ -f .opengrep/rules/vendor/SHA256SUMS ]; then (cd .opengrep/rules/vendor && (sha256sum -c SHA256SUMS >/dev/null 2>&1 || shasum -a 256 -c SHA256SUMS >/dev/null)); fi
    gitleaks detect --source . --redact --verbose
    opengrep scan --config .opengrep/rules/ . --error --severity ERROR
    @sh_files="$(find . \( -name '*.sh' -o -path './scripts/ci-remote' \) -not -path './.venv/*' -not -path './.cache/*' -not -path './node_modules/*')"; if [ -n "$sh_files" ]; then printf '%s\n' "$sh_files" | xargs uvx --from shellcheck-py==0.10.0.1 shellcheck; fi
    @just _ci-file-size
    @just _ci-gate-integrity
    @just _ci-agents-size
    @just _ci-skills
    @just _ci-outcomes
    @just _ci-commits
    @just _ci-memory
    @just _ci-rule-enforcers

ci-test:
    uv run pytest --cov=qortia --cov-report=term-missing --cov-fail-under=90 ${TEST_ARGS:-}

# Diff-scoped AST mutation check to catch assertion-weak coverage theatre on changed src/ lines.
ci-mutate-diff *ARGS="":
    uv run python scripts/mutate_diff.py {{ARGS}}

# Fast targeted test run (no whole-repo coverage gate)
test-fast *PATHS:
    uv run pytest {{PATHS}}

# Remove stale caches, coverage files, and build/scratch artifacts
clean:
    rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov build dist .coverage .coverage.*
    find . -maxdepth 3 -name '*.egg-info' -exec rm -rf {} +

# Every relative link in Markdown resolves, feature-map paths/proofs match, and formal specs stay synced.
ci-docs:
    @command -v lychee >/dev/null || { echo "lychee required — run .devcontainer/post-create.sh"; exit 1; }
    lychee --offline --include-fragments --no-progress --exclude-path .venv --exclude-path .cache --exclude-path node_modules --exclude-path graphify-out '**/*.md'
    @just _ci-feature-map
    @python3 scripts/check_formal_models.py

# Architecture coverage: every top-level src/qortia/ component must have a
# matching ARCHITECTURE.md section, a box in Component Diagram, and arrows for grimp import edges.
ci-arch:
    #!/usr/bin/env python3
    import os, pathlib, re, sys
    vpy = pathlib.Path(".venv/bin/python")
    if vpy.is_file() and pathlib.Path(sys.executable).resolve() != vpy.resolve():
        os.execv(vpy, [str(vpy), *sys.argv])

    pkg_dir = pathlib.Path("src/qortia")
    arch_doc = pathlib.Path("ARCHITECTURE.md")
    excluded = {"__init__.py", "__pycache__", "py.typed"}

    def normalize(name: str) -> str:
        return re.sub(r"[-_\s]+", " ", name).strip().lower()

    components = [
        item.stem if item.suffix == ".py" else item.name
        for item in sorted(pkg_dir.iterdir())
        if item.name not in excluded and not item.name.startswith(".")
        and (item.is_dir() or item.suffix == ".py")
    ]

    if not components:
        print("Architecture coverage: no top-level components under src/qortia/ yet — nothing to check.")
        sys.exit(0)

    if not arch_doc.exists():
        print(f"::error::ARCHITECTURE.md is missing but src/qortia/ has {len(components)} component(s): {', '.join(components)}", file=sys.stderr)
        sys.exit(1)

    text = arch_doc.read_text(encoding="utf-8", errors="replace")
    headings = {
        normalize(m.group(1))
        for m in re.finditer(r"^#{2,3}\s+(.+)$", text, re.MULTILINE)
    }

    missing = [c for c in components if normalize(c) not in headings]
    if missing:
        print("::error::ARCHITECTURE.md is missing a section for: " + ", ".join(missing), file=sys.stderr)
        print("::error::Add a '## <Name>' section (purpose, dependencies, ASCII diagram if non-trivial) — see AGENTS.md.", file=sys.stderr)
        sys.exit(1)

    section = re.search(r"^## Component Diagram[ \t]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not section:
        print("::error::ARCHITECTURE.md has no '## Component Diagram' section — one box per top-level component, arrows for imports. See AGENTS.md.", file=sys.stderr)
        sys.exit(1)
    blocks = re.findall(r"^```[^\n]*\n(.*?)^```", section.group(1), re.MULTILINE | re.DOTALL)
    raw_diagram = re.sub(r"<!--.*?-->", " ", "\n".join(blocks), flags=re.DOTALL)
    drawn = " " + re.sub(r"[^a-z0-9]+", " ", normalize(raw_diagram)) + " "
    undrawn = [c for c in components if " " + re.sub(r"[^a-z0-9]+", " ", normalize(c)) + " " not in drawn]
    if undrawn:
        print("::error::ARCHITECTURE.md's Component Diagram has no box for: " + ", ".join(undrawn), file=sys.stderr)
        print("::error::Draw it in the '## Component Diagram' fenced block, with arrows for what it imports — see AGENTS.md.", file=sys.stderr)
        sys.exit(1)

    edges: list[str] = []
    for sp in pathlib.Path(".venv").glob("lib/python*/site-packages"):
        if str(sp) not in sys.path:
            sys.path.insert(0, str(sp))
    if pathlib.Path("src").is_dir() and "src" not in sys.path:
        sys.path.insert(0, "src")
    try:
        import grimp
        g = grimp.build_graph("qortia")
        has_arrow_glyph = bool(re.search(r"(?:->|-->|==>|[▶◀▼▲])", raw_diagram))
        for a in components:
            for b in components:
                if a != b and g.direct_import_exists(
                    importer=f"qortia.{a}",
                    imported=f"qortia.{b}",
                    as_packages=True,
                ):
                    edges.append(f"{a} -> {b}")
                    if not has_arrow_glyph:
                        print(
                            f"::error::src/qortia/{a} imports {b}, but ARCHITECTURE.md "
                            f"Component Diagram draws zero dependency arrows (`{a} ──▶ {b}`).",
                            file=sys.stderr,
                        )
                        sys.exit(1)
    except ImportError:
        if pathlib.Path(".venv").is_dir():
            print("::error::grimp is missing from .venv — run `uv sync` so ci-arch can verify import edges.", file=sys.stderr)
            sys.exit(1)

    edge_note = f" | grimp edges: {', '.join(edges)}" if edges else ""
    print(f"Architecture coverage: all {len(components)} component(s) documented in ARCHITECTURE.md and drawn in its Component Diagram{edge_note}.")

[private]
_lint-imports:
    @if grep -q '^\[importlinter:contract:' .importlinter; then uv run lint-imports; else echo "import-linter: no contracts in .importlinter yet — nothing to check"; fi

max_file_lines := "500"

[private]
_ci-file-size:
    #!/usr/bin/env python3
    import pathlib, sys
    limit = int("{{ max_file_lines }}")
    over = [
        (p, n)
        for root in ("src", "tests", "scripts", "evals")
        if pathlib.Path(root).is_dir()
        for p in sorted(pathlib.Path(root).rglob("*.py"))
        if (n := len(p.read_text(errors="replace").splitlines())) > limit
    ]
    for p, n in over:
        print(f"::error file={p}::{p} has {n} lines (limit {limit}) — split it by responsibility", file=sys.stderr)
    sys.exit(1 if over else 0)

max_agents_lines := "120"

[private]
_ci-agents-size:
    #!/usr/bin/env python3
    import pathlib, sys
    limit = int("{{ max_agents_lines }}")
    n = len(pathlib.Path("AGENTS.md").read_text().splitlines())
    if n > limit:
        print(f"::error file=AGENTS.md::AGENTS.md has {n} lines (limit {limit}) — move detail into docs/ and link it", file=sys.stderr)
        sys.exit(1)

[private]
_ci-skills:
    #!/usr/bin/env python3
    import json, os, pathlib, re, shutil, sys
    try:
        import yaml
    except ImportError:
        cands = [pathlib.Path(".venv/bin/python")]
        cb = shutil.which("copier")
        if cb:
            cands.append(pathlib.Path(cb).resolve().parent / "python")
            fl = pathlib.Path(cb).read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
            if fl and fl[0].startswith("#!"):
                cands.append(pathlib.Path(fl[0][2:].strip().split()[0]))
        cur = pathlib.Path(sys.executable).resolve()
        for c in cands:
            if c.is_file() and c.resolve() != cur and os.environ.get("_CHASSIS_PY_REEXEC") != str(c):
                os.environ["_CHASSIS_PY_REEXEC"] = str(c)
                os.execv(c, [str(c), *sys.argv])
        uv_bin = shutil.which("uv")
        if uv_bin and os.environ.get("_CHASSIS_UV_YAML") != "1":
            os.environ["_CHASSIS_UV_YAML"] = "1"
            os.execv(uv_bin, [uv_bin, "run", "--no-project", "--with", "pyyaml", "python3", *sys.argv])
        print("::error::PyYAML is required for _ci-skills — run `uv sync`", file=sys.stderr)
        sys.exit(1)
    max_body, max_name, max_desc = 120, 64, 1024
    errors = []

    def fail(path, msg):
        errors.append(f"::error file={path}::{path}: {msg}")

    NON_STRING = re.compile(r"(?i)^(true|false|yes|no|on|off|y|n|null|~|[-+]?(\d[\d_:]*)?(\.\d*)?([eE][-+]?\d+)?|0x[0-9a-f]+|0b[01_]+|0o[0-7]+|\.inf|\.nan|\d{4}-\d{2}-\d{2}.*)$")

    def scalar(raw):
        m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"\s*(?:#.*)?', raw)
        if m:
            try:
                return json.loads('"' + m.group(1) + '"'), None
            except ValueError:
                return None, "uses an escape that is not valid JSON; use JSON-style escapes or single quotes"
        m = re.fullmatch(r"'((?:[^']|'')*)'\s*(?:#.*)?", raw)
        if m:
            return m.group(1).replace("''", "'"), None
        if raw[:1] in ('"', "'"):
            return None, "has an unterminated or multi-line quoted value; keep it on one line"
        raw = re.split(r"\s+#", raw, maxsplit=1)[0].rstrip()
        if raw[:1] in "[]{}&*!|>%@`#,?:-" or "\t" in raw or ": " in raw or raw.endswith(":"):
            return None, "is not a plain YAML value as written; quote it"
        if NON_STRING.match(raw):
            return None, "would parse as a bool, null or number, not a string; quote it"
        return raw, None

    root = pathlib.Path(".agents/skills")
    entries = [p for p in sorted(root.iterdir()) if p.is_dir() or p.is_symlink()] if root.is_dir() else []
    for skill in entries:
        if not skill.exists():
            fail(skill, "dangling symlink")
            continue
        f = skill / "SKILL.md"
        if not f.is_file():
            fail(skill, "no SKILL.md")
            continue
        for dirpath, _dirs, files in os.walk(skill, followlinks=True):
            if ".mcp.json" in files:
                fail(pathlib.Path(dirpath) / ".mcp.json", "a skill must not carry its own .mcp.json; add MCP servers in the root .mcp.json")
        lines = f.read_text(errors="replace").splitlines()
        if not lines or lines[0].strip() != "---":
            fail(f, "no frontmatter block (the file must open with ---, then name and description)")
            continue
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is None:
            fail(f, "frontmatter block is not closed with ---")
            continue
        if len(lines) - end - 1 > max_body:
            fail(f, f"body is {len(lines) - end - 1} lines (limit {max_body}); move detail into a sibling file and link it")
        before = len(errors)
        values, i = {}, 1
        while i < end:
            line = lines[i]
            if re.match(r"^\s*\t", line):
                fail(f, f"frontmatter line {i + 1} is indented with a tab")
            m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):(?: +(.*))?$", line)
            if not m:
                if line.strip() and not line.lstrip().startswith("#"):
                    fail(f, f"frontmatter line {i + 1} is not a top-level key: value pair (multi-line plain or quoted values are not supported; use a > block)")
                i += 1
                continue
            key, raw = m.group(1), (m.group(2) or "").strip()
            i += 1
            if key in values:
                fail(f, f"duplicate key '{key}'")
            if re.fullmatch(r"[>|][+-]?\d?\s*(#.*)?", raw):
                block = []
                while i < end and (not lines[i].strip() or lines[i][:1] == " "):
                    block.append(lines[i].strip())
                    i += 1
                values[key] = " ".join(x for x in block if x)
            elif raw == "" or raw.startswith("#"):
                nested, is_mapping = {}, True
                while i < end and (not lines[i].strip() or lines[i][:1] == " "):
                    sub = lines[i]
                    i += 1
                    if not sub.strip() or sub.lstrip().startswith("#"):
                        continue
                    sm = re.match(r"^  +([A-Za-z][A-Za-z0-9_-]*):(?: +(.*))?$", sub)
                    if not sm:
                        is_mapping = False
                        continue
                    skey, sraw = sm.group(1), (sm.group(2) or "").strip()
                    if key == "metadata":
                        if sraw == "" or sraw.startswith("#"):
                            fail(f, f"metadata.{skey} must be a non-empty string")
                        else:
                            sval, sprob = scalar(sraw)
                            if sprob:
                                fail(f, f"metadata.{skey} {sprob}")
                            else:
                                nested[skey] = sval
                values[key] = nested if (key == "metadata" and is_mapping) else (False if key == "metadata" else None)
            else:
                value, problem = scalar(raw)
                if problem:
                    fail(f, f"'{key}' {problem}")
                values[key] = value
        name, desc = values.get("name"), values.get("description")
        if not isinstance(name, str) or not name:
            fail(f, "frontmatter has no usable 'name'")
        elif name != skill.name:
            fail(f, f"name '{name}' must equal the folder name '{skill.name}'")
        elif not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > max_name:
            fail(f, f"name '{name}' must be lowercase letters, digits and hyphens, at most {max_name} characters")
        if not isinstance(desc, str) or not desc.strip():
            fail(f, "frontmatter has no usable 'description'")
        elif len(desc) > max_desc:
            fail(f, f"description is {len(desc)} characters (limit {max_desc})")
        if "audience" in values and values["audience"] not in {"developer", "operator"}:
            fail(f, "'audience' must be 'developer' or 'operator'")
        if "compatibility" in values and (not isinstance(values["compatibility"], str) or not 1 <= len(values["compatibility"]) <= 500):
            fail(f, "'compatibility' must be a string of 1-500 characters")
        if "allowed-tools" in values and (not isinstance(values["allowed-tools"], str) or not values["allowed-tools"].strip()):
            fail(f, "'allowed-tools' must be a space-separated string, not a list")
        if "license" in values and (not isinstance(values["license"], str) or not values["license"].strip()):
            fail(f, "'license' must be a non-empty string")
        meta = values.get("metadata")
        if "metadata" not in values:
            fail(f, "frontmatter requires a 'metadata' mapping (owner, last_reviewed, state)")
        elif not isinstance(meta, dict) or not meta:
            fail(f, "metadata must be a non-empty mapping of string keys to string values")
        else:
            for mk, mv in meta.items():
                if not isinstance(mv, str):
                    fail(f, f"metadata.{mk} must be a string")
            if "state" in meta and meta["state"] not in {"proposed", "probation", "established", "dormant", "retired"}:
                fail(f, f"metadata.state '{meta['state']}' must be one of proposed, probation, established, dormant, retired")
        upstream = skill / "UPSTREAM.md"
        if upstream.is_file():
            if not upstream.read_text(errors="replace").strip():
                fail(upstream, "UPSTREAM.md must record the upstream source and any adaptations")
            if not any((skill / cand).is_file() for cand in ("LICENSE", "LICENSE.md", "LICENSE.txt")):
                fail(skill, "adapted/vendored skill with UPSTREAM.md must also include a LICENSE file")
        if yaml is not None and len(errors) == before:
            try:
                data = yaml.safe_load("\n".join(lines[1:end]))
            except yaml.YAMLError as e:
                fail(f, f"frontmatter is not valid YAML: {str(e).splitlines()[0]}")
            else:
                if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(data.get("description"), str):
                    fail(f, "frontmatter must be a mapping whose name and description are strings")
                ymeta = data.get("metadata")
                if "metadata" in data and (not isinstance(ymeta, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in ymeta.items())):
                    fail(f, "metadata must be a mapping of string keys to string values")
    if errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print(f"{len(entries)} skills checked.")
    sys.exit(1 if errors else 0)

[private]
_ci-outcomes:
    #!/usr/bin/env python3
    import pathlib, re, sys
    valid_ev = {"observed", "inferred", "hypothesis", "unknown"}
    sep_re = re.compile(r"^\s*\|[\s:|-]+\|\s*$")

    def parse_status(text: str) -> str:
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        if fm:
            m = re.search(r"^status:\s*(\S+)", fm.group(1), re.MULTILINE)
            if m:
                return m.group(1).strip().strip('"\'').lower()
        return "draft"

    def is_sep(line: str) -> bool:
        return bool(sep_re.match(line)) and "-" in line

    def check_table_evidence(text: str, heading: str, header_prefix: str, col_idx: int, label: str, errors: list[str]) -> None:
        sec = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        if not sec:
            return
        for line in sec.group(1).splitlines():
            if not line.startswith("|") or line.startswith(header_prefix) or is_sep(line):
                continue
            cols = [c.strip().strip("`") for c in line.strip("|").split("|")]
            if len(cols) > col_idx and cols[col_idx] not in valid_ev:
                errors.append(f"::error file={label}::invalid evidence tag '{cols[col_idx]}' (expected one of {sorted(valid_ev)})")

    outcomes = pathlib.Path("OUTCOMES.md")
    if not outcomes.is_file():
        print("::error file=OUTCOMES.md::OUTCOMES.md is missing (protected outcome contract)", file=sys.stderr)
        sys.exit(1)
    text = outcomes.read_text(errors="replace")
    required = [
        "Working backwards",
        "ICP & personas",
        "North Star",
        "KPIs",
        "Guardrail counter-metrics",
        "Discovery & assumption log",
        "Sunset and prune triggers",
    ]
    missing = [h for h in required if not re.search(rf"^## {re.escape(h)}(?:\s|$)", text, re.MULTILINE)]
    if missing:
        print(f"::error file=OUTCOMES.md::missing section(s): {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)
    status = parse_status(text)
    if status != "active":
        print(f"OUTCOMES.md: status={status} (fill slots and set status: active to enforce)")
    else:
        errors: list[str] = []
        if "<!--" in re.sub(r"<!--\s*update when reviewing\s*-->", "", text):
            errors.append("::error file=OUTCOMES.md::status is active but template <!-- ... --> placeholders remain")
        check_table_evidence(text, "Discovery & assumption log", "| Assumption", 2, "OUTCOMES.md", errors)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            sys.exit(1)
        print("OUTCOMES.md: active contract verified.")

    customers = pathlib.Path("docs/explanation/customers.md")
    if not customers.is_file():
        print("::error file=docs/explanation/customers.md::docs/explanation/customers.md is missing", file=sys.stderr)
        sys.exit(1)
    ctext = customers.read_text(errors="replace")
    crequired = [
        "Ideal Customer Profile (ICP)",
        "Personas",
        "Discovery & Assumption Log",
        "Evolution Log",
    ]
    cmissing = [h for h in crequired if not re.search(rf"^## {re.escape(h)}(?:\s|$)", ctext, re.MULTILINE)]
    if cmissing:
        print(f"::error file=docs/explanation/customers.md::missing section(s): {', '.join(cmissing)}", file=sys.stderr)
        sys.exit(1)
    cstatus = parse_status(ctext)
    if cstatus != "active":
        print(f"docs/explanation/customers.md: status={cstatus} (fill slots and set status: active to enforce)")
    else:
        cerrors: list[str] = []
        if "<!--" in re.sub(r"<!--\s*update when reviewing\s*-->", "", ctext):
            cerrors.append("::error file=docs/explanation/customers.md::status is active but template <!-- ... --> placeholders remain")
        check_table_evidence(ctext, "Discovery & Assumption Log", "| ID", 3, "docs/explanation/customers.md", cerrors)
        if cerrors:
            print("\n".join(cerrors), file=sys.stderr)
            sys.exit(1)
        print("docs/explanation/customers.md: active contract verified.")

[private]
_ci-commits:
    #!/usr/bin/env python3
    import os, pathlib, re, shutil, subprocess, sys
    git_exe = shutil.which("git")
    if not git_exe or not pathlib.Path(".git").exists():
        sys.exit(0)
    rev_check = subprocess.run([git_exe, "rev-parse", "--verify", "HEAD"], capture_output=True, check=False)
    if rev_check.returncode != 0:
        sys.exit(0)
    base = os.environ.get("GITHUB_BASE_REF", "").strip()
    rev_spec = f"origin/{base}..HEAD" if base else "-n 1 HEAD"
    cmd = [git_exe, "log", "--format=%H%x1f%s%x1f%b%x1e", *rev_spec.split()]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        res = subprocess.run([git_exe, "log", "-n", "1", "--format=%H%x1f%s%x1f%b%x1e", "HEAD"], capture_output=True, text=True, check=False)
    conv_re = re.compile(r"^(?:Merge |Revert |(feat|fix|docs|chore|refactor|test|perf|build|ci|revert|style)(\([^)]+\))?!?: \S)")
    errors = []
    for rec in res.stdout.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        parts = rec.split("\x1f")
        if len(parts) < 2:
            continue
        sha, subj = parts[0][:8], parts[1].strip()
        body = parts[2] if len(parts) > 2 else ""
        if re.search(r"(?im)^Co-authored-by:", subj + "\n" + body):
            errors.append(f"::error::commit {sha} contains forbidden Co-authored-by trailer")
        if subj != "Initial commit" and not conv_re.match(subj):
            errors.append(f"::error::commit {sha} subject {subj!r} does not follow Conventional Commits")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)

[private]
_ci-memory:
    #!/usr/bin/env python3
    import os, pathlib, re, shutil, sys
    mem_dir = pathlib.Path(".agents/memory")
    if not mem_dir.is_dir():
        sys.exit(0)
    try:
        import yaml
    except ImportError:
        cands = [pathlib.Path(".venv/bin/python")]
        cb = shutil.which("copier")
        if cb:
            cands.append(pathlib.Path(cb).resolve().parent / "python")
            fl = pathlib.Path(cb).read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
            if fl and fl[0].startswith("#!"):
                cands.append(pathlib.Path(fl[0][2:].strip().split()[0]))
        cur = pathlib.Path(sys.executable).resolve()
        for c in cands:
            if c.is_file() and c.resolve() != cur and os.environ.get("_CHASSIS_PY_REEXEC") != str(c):
                os.environ["_CHASSIS_PY_REEXEC"] = str(c)
                os.execv(c, [str(c), *sys.argv])
        uv_bin = shutil.which("uv")
        if uv_bin and os.environ.get("_CHASSIS_UV_YAML") != "1":
            os.environ["_CHASSIS_UV_YAML"] = "1"
            os.execv(uv_bin, [uv_bin, "run", "--no-project", "--with", "pyyaml", "python3", *sys.argv])
        print("::error::PyYAML is required for _ci-memory — run `uv sync`", file=sys.stderr)
        sys.exit(1)
    index_file = mem_dir / "MEMORY.md"
    index_txt = index_file.read_text(encoding="utf-8", errors="replace") if index_file.is_file() else ""
    errors = []
    for md in sorted(mem_dir.glob("*.md")):
        if md.name == "MEMORY.md":
            continue
        if md.name not in index_txt:
            errors.append(f"::error file=.agents/memory/MEMORY.md::{md.name} is not indexed in .agents/memory/MEMORY.md")
        txt = md.read_text(encoding="utf-8", errors="replace")
        if "originSessionId" in txt or "/" + "Users/" in txt or "/" + "home/" in txt:
            errors.append(f"::error file={md}::{md} leaks private session ID or local home path")
        if txt.startswith("---\n"):
            end = txt.find("\n---\n", 4)
            if end == -1:
                errors.append(f"::error file={md}::unclosed YAML frontmatter")
            else:
                try:
                    yaml.safe_load(txt[4:end])
                except yaml.YAMLError as exc:
                    errors.append(f"::error file={md}::invalid YAML frontmatter: {str(exc).splitlines()[0]}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)

[private]
_ci-rule-enforcers:
    #!/usr/bin/env python3
    import pathlib, re, sys
    agents = pathlib.Path("AGENTS.md")
    if not agents.is_file():
        sys.exit(0)
    txt = agents.read_text(encoding="utf-8", errors="replace")
    sec = re.search(r"^## Rule-to-enforcer map\n(.*?)(?=^## |\Z)", txt, re.MULTILINE | re.DOTALL)
    if not sec:
        sys.exit(0)
    just_txt = pathlib.Path("justfile").read_text(encoding="utf-8", errors="replace")
    il_txt = pathlib.Path(".importlinter").read_text(encoding="utf-8", errors="replace") if pathlib.Path(".importlinter").is_file() else ""
    og_txt = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in pathlib.Path(".opengrep/rules").rglob("*.y*ml")) if pathlib.Path(".opengrep/rules").is_dir() else ""
    errors = []
    judgment_rows = 0
    row_idx = 0
    for line in sec.group(1).splitlines():
        s = line.strip()
        if not s.startswith("|") or set(s.replace("|", "").strip()) <= set("-: "):
            continue
        row_idx += 1
        if row_idx == 1:
            continue
        cols = [c.strip() for c in s.strip("|").split("|")]
        if len(cols) < 2 or not cols[1]:
            errors.append(f"::error file=AGENTS.md::rule row missing enforcer column: {s}")
            continue
        enforcer = cols[1]
        if "[judgment]" in enforcer:
            judgment_rows += 1
            continue
        refs = re.findall(r"`([^`]+)`", enforcer)
        if not refs:
            errors.append(f"::error file=AGENTS.md::enforcer must cite concrete check token in backticks or [judgment]: {s}")
            continue
        for ref in refs:
            if ref.startswith("just:"):
                rec = ref.split(":", 1)[1]
                if not re.search(rf"^{re.escape(rec)}\b", just_txt, re.MULTILINE):
                    errors.append(f"::error file=AGENTS.md::missing just recipe {rec!r} cited in AGENTS.md")
            elif ref.startswith("opengrep:"):
                rid = ref.split(":", 1)[1]
                if not re.search(rf"^\s*-\s*id:\s*{re.escape(rid)}\s*$", og_txt, re.MULTILINE):
                    errors.append(f"::error file=AGENTS.md::missing opengrep rule {rid!r} cited in AGENTS.md")
            elif ref.startswith("importlinter:"):
                cid = ref.split(":", 1)[1]
                if f"[importlinter:contract:{cid}]" not in il_txt:
                    errors.append(f"::error file=AGENTS.md::missing importlinter contract {cid!r} cited in AGENTS.md")
            elif ref.startswith("script:"):
                sp = ref.split(":", 1)[1]
                if not pathlib.Path(sp).is_file():
                    errors.append(f"::error file=AGENTS.md::missing script {sp!r} cited in AGENTS.md")
            else:
                errors.append(
                    f"::error file=AGENTS.md::unknown enforcer token {ref!r} "
                    "(expected just:, opengrep:, importlinter:, or script:)"
                )
    if judgment_rows > 5:
        errors.append(f"::error file=AGENTS.md::{judgment_rows} [judgment] rows in Rule-to-enforcer map (limit 5 — mechanize rules instead)")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)

[private]
_ci-feature-map:
    @py=python3; [ -x .venv/bin/python ] && py=.venv/bin/python; "$py" scripts/check_feature_map.py

[private]
_ci-gate-integrity:
    #!/usr/bin/env python3
    import json, os, pathlib, re, sys, tomllib
    vpy = pathlib.Path(".venv/bin/python")
    if vpy.is_file() and pathlib.Path(sys.executable).resolve() != vpy.resolve():
        os.execv(vpy, [str(vpy), *sys.argv])
    justfile = pathlib.Path("justfile").read_text(encoding="utf-8")
    m_ci = re.search(r"^ci:([^\n]*)$", justfile, re.MULTILINE)
    if not m_ci:
        print("::error::justfile has no `ci:` target", file=sys.stderr)
        sys.exit(1)
    wanted = m_ci.group(1).split()
    workflow = pathlib.Path(".github/workflows/ci.yaml").read_text(encoding="utf-8")
    ran = re.findall(r"^\s*(?:-\s*)?run:\s*just\s+(\S+)\s*$", workflow, re.MULTILINE)
    if ran != wanted:
        print(f"::error::ci.yaml runs {ran} but `just ci` is {wanted} — keep them identical", file=sys.stderr)
        sys.exit(1)
    m_jf = re.search(r"--cov-fail-under=(\d+)", justfile)
    if not m_jf:
        print("::error::justfile ci-test is missing --cov-fail-under=<floor>", file=sys.stderr)
        sys.exit(1)
    pyproject_path = pathlib.Path("pyproject.toml")
    if pyproject_path.is_file():
        pdata = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        py_floor = pdata.get("tool", {}).get("coverage", {}).get("report", {}).get("fail_under")
        if py_floor is not None and int(py_floor) != int(m_jf.group(1)):
            print(f"::error::coverage ratchet drift: pyproject.toml fail_under={py_floor} != justfile --cov-fail-under={m_jf.group(1)}", file=sys.stderr)
            sys.exit(1)
        rp_manifest = pathlib.Path(".release-please-manifest.json")
        if rp_manifest.is_file():
            rp_ver = json.loads(rp_manifest.read_text(encoding="utf-8")).get(".")
            py_ver = pdata.get("project", {}).get("version")
            if rp_ver and py_ver and rp_ver != py_ver:
                print(f"::error::version drift: pyproject.toml version={py_ver!r} != .release-please-manifest.json {rp_ver!r}", file=sys.stderr)
                sys.exit(1)

# ── Dev helpers ───────────────────────────────────────────────────────────────

fmt:
    uv run ruff format .
    uv run ruff check --fix .

sync:
    uv sync

# Run full repository CI on GitHub Actions cloud runners (0% local CPU)
ci-remote *args="":
    bash scripts/ci-remote {{args}}

lint:
    pre-commit run --all-files

# Background workers (embeddings, archival, idle-reflect, weekly-summary).
# Run alongside `uvicorn qortia.app:app` — see docs/how-to/embeddings.md.
worker *args:
    uv run qortia-worker {{ args }}

# Full stack: Postgres+pgvector + Ollama + the Qortia API + worker.
# Embeddings hit Ollama directly — layer on docker-compose.gateway.yml for
# LiteLLM (virtual keys / budgets / multi-tenant OTel, ADR-003).
stack-up:
    docker compose up -d --build
    # A single $ here, not $$: just doesn't collapse $$ to a literal $ in plain
    # recipe text (that's a Makefile convention, not just's) — it was passed
    # straight through to sh, where $$ is the shell's own PID variable,
    # immediately followed by a bare "(seq 1 60)" it can't parse. The recipe
    # silently never ran its health-check wait — it always fell straight
    # through to a syntax error, on every invocation, not just sometimes.
    @echo "Waiting for API…"; \
      for i in $(seq 1 60); do \
        curl -sf http://127.0.0.1:${QORTIA_APP_PORT:-8081}/docs >/dev/null 2>&1 && break; \
        sleep 1; \
      done; \
      echo "stack up — API :${QORTIA_APP_PORT:-8081}  DB :5434  Ollama :11434"

stack-down:
    docker compose down

stack-pull-model:
    docker compose exec ollama ollama pull bge-m3

# Live E2E (mock | ollama | litellm). See docs/how-to/embeddings.md.
e2e-embeddings backend="mock":
    EMBED_BACKEND={{ backend }} bash scripts/e2e_embeddings_live.sh

# ── On-demand (bucket C) ─────────────────────────────────────────────────────

metrics:
    @command -v codeburn >/dev/null || (echo "install codeburn first: run .devcontainer/post-create.sh (or scripts/bootstrap-global-harness.sh --with-cockpit / npm install -g codeburn@0.9.15)" && exit 1)
    codeburn

monitor:
    @command -v abtop >/dev/null || (echo "install abtop first: run .devcontainer/post-create.sh (or scripts/bootstrap-global-harness.sh --with-cockpit / https://github.com/graykode/abtop/releases)" && exit 1)
    abtop

eval-gate:
    uv run python evals/dev/ablate_skill.py --gate

coach:
    @echo "Run '/dev-coach' in your agent harness, or see .agents/skills/dev-coach/SKILL.md"
