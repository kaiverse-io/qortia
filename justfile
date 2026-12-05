# Qortia — task runner
# https://just.systems  |  run `just` to see all targets

set dotenv-load := true

default:
    @just --list

# ── CI gates (called by .github/workflows/ci.yaml) ───────────────────────────
ci: ci-lint ci-test ci-docs ci-arch

# Starts as exactly `just ci`; extend it with whatever "ran it like a user" means for this
# project (start the app and hit it, a smoke run, a browser check) — never with a second set of
# linters. OUTCOMES.md is the source of truth for what that means: check its KPIs and
# guardrail counter-metrics here (or under evals/). AGENTS.md names this command.
# Run before saying a task is done: `ci`, plus this project's own end-to-end checks
verify: ci

ci-lint:
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy src/
    @just _lint-imports
    gitleaks detect --source . --verbose
    opengrep scan --config .opengrep/rules/ . --error --severity ERROR
    @# shellcheck used to run only as a pre-commit hook, so CI (and any session without hooks
    @# installed) never saw it. Same pinned version as the old hook; uvx fetches it from PyPI.
    @files=$(find . -name '*.sh' -not -path './.venv/*' -not -path './.cache/*' -not -path './node_modules/*'); [ -z "$files" ] || uvx --from shellcheck-py==0.10.0.1 shellcheck $files
    @just _ci-file-size
    @just _ci-gate-integrity
    @just _ci-agents-size
    @just _ci-skills
    @just _ci-outcomes

ci-test:
    uv run pytest --cov=qortia --cov-report=term-missing --cov-fail-under=90 ${TEST_ARGS:-}

# Fast targeted test run (no whole-repo coverage gate)
test-fast *PATHS:
    uv run pytest {{PATHS}}

# Remove stale caches, coverage files, and build/scratch artifacts
clean:
    rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov build dist .coverage .coverage.*
    find . -maxdepth 3 -name '*.egg-info' -exec rm -rf {} +

# lychee --offline checks local files only — no network, so it cannot flake on someone else's
# site. Installed, pinned, by .devcontainer/post-create.sh and CI.
# Every relative link in the repo's Markdown resolves
ci-docs:
    @command -v lychee >/dev/null || { echo "lychee required — run .devcontainer/post-create.sh"; exit 1; }
    lychee --offline --no-progress --exclude-path .venv --exclude-path .cache --exclude-path node_modules --exclude-path graphify-out '**/*.md'
    @just _ci-feature-map

# Architecture coverage: every top-level src/qortia/ component must have a
# matching ARCHITECTURE.md section and a box in its Component Diagram (see AGENTS.md
# "Architecture documentation"). Mechanical presence check only — semantic accuracy (are the
# arrows right? does the section still match the code?) is the /arch-review skill's job.
ci-arch:
    #!/usr/bin/env python3
    import pathlib, re, sys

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

    headings = {
        normalize(m.group(1))
        for m in re.finditer(r"^#{2,3}\s+(.+)$", arch_doc.read_text(), re.MULTILINE)
    }

    missing = [c for c in components if normalize(c) not in headings]
    if missing:
        print("::error::ARCHITECTURE.md is missing a section for: " + ", ".join(missing), file=sys.stderr)
        print("::error::Add a '## <Name>' section (purpose, dependencies, ASCII diagram if non-trivial) — see AGENTS.md.", file=sys.stderr)
        sys.exit(1)

    # Component Diagram: every component must be named inside that section's fenced block(s),
    # so a new component cannot land without a box. Arrows are /arch-review's job, not this gate's.
    text = arch_doc.read_text()
    section = re.search(r"^## Component Diagram[ \t]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not section:
        print("::error::ARCHITECTURE.md has no '## Component Diagram' section — one box per top-level component, arrows for imports. See AGENTS.md.", file=sys.stderr)
        sys.exit(1)
    blocks = re.findall(r"^```[^\n]*\n(.*?)^```", section.group(1), re.MULTILINE | re.DOTALL)
    drawn = re.sub(r"<!--.*?-->", " ", "\n".join(blocks), flags=re.DOTALL)
    drawn = " " + re.sub(r"[^a-z0-9]+", " ", normalize(drawn)) + " "
    undrawn = [c for c in components if " " + re.sub(r"[^a-z0-9]+", " ", normalize(c)) + " " not in drawn]
    if undrawn:
        print("::error::ARCHITECTURE.md's Component Diagram has no box for: " + ", ".join(undrawn), file=sys.stderr)
        print("::error::Draw it in the '## Component Diagram' fenced block, with arrows for what it imports — see AGENTS.md.", file=sys.stderr)
        sys.exit(1)

    print(f"Architecture coverage: all {len(components)} component(s) documented in ARCHITECTURE.md and drawn in its Component Diagram.")

# import-linter >= 2.16 exits 1 on a config with no contracts; the template ships the slot empty
# ("No contracts = linter passes" — see .importlinter), so run it once one exists. Shared by
# ci-lint and the pre-commit hook, so the two cannot drift.
[private]
_lint-imports:
    @if grep -q '^\[importlinter:contract:' .importlinter; then uv run lint-imports; else echo "import-linter: no contracts in .importlinter yet — nothing to check"; fi

# Giant files invite more giant files. No hand-written Python file under src/ or tests/ may pass
# max_file_lines. Lower it as the code base allows; raising it is a reviewed change to this file
# (CODEOWNERS), never a quiet fix to a red build.
max_file_lines := "500"

[private]
_ci-file-size:
    #!/usr/bin/env python3
    import pathlib, sys
    limit = int("{{ max_file_lines }}")
    over = [
        (p, n)
        for root in ("src", "tests")
        for p in sorted(pathlib.Path(root).rglob("*.py"))
        if (n := len(p.read_text(errors="replace").splitlines())) > limit
    ]
    for p, n in over:
        print(f"::error file={p}::{p} has {n} lines (limit {limit}) — split it by responsibility", file=sys.stderr)
    sys.exit(1 if over else 0)

# Every session loads AGENTS.md before doing anything, so each line costs context on every task.
# Keep it an index that points at docs/, not the docs themselves. Raising the limit is a reviewed
# change (CODEOWNERS).
max_agents_lines := "200"

[private]
_ci-agents-size:
    #!/usr/bin/env python3
    import pathlib, sys
    limit = int("{{ max_agents_lines }}")
    n = len(pathlib.Path("AGENTS.md").read_text().splitlines())
    if n > limit:
        print(f"::error file=AGENTS.md::AGENTS.md has {n} lines (limit {limit}) — move detail into docs/ and link it", file=sys.stderr)
        sys.exit(1)

# Every skill under .agents/skills/ must be a valid SKILL.md for strict harnesses: a frontmatter
# block with `name` (the folder name; lowercase and hyphens, at most 64 characters) and
# `description` (a non-empty string, at most 1024 characters), a body of at most 500 lines (the
# description is always in context; the body loads when the skill runs), and no .mcp.json inside
# a skill (MCP servers are added in one reviewed place, the root .mcp.json). Claude Code tolerates
# a missing block; others refuse the skill.
# Self-contained: values are limited to a subset that is unambiguous YAML (double or single
# quoted on one line, a `>` or `|` block, or a plain value with no ": " or " #" that does not read
# as a bool, null or number); anything else is an error telling you to quote it. If PyYAML is
# importable the whole block is also parsed with it. Nested blocks under other keys are not
# validated by the subset parser.
[private]
_ci-skills:
    #!/usr/bin/env python3
    import json, os, pathlib, re, sys
    max_body, max_name, max_desc = 500, 64, 1024
    errors = []

    def fail(path, msg):
        errors.append(f"::error file={path}::{path}: {msg}")

    NON_STRING = re.compile(r"(?i)^(true|false|yes|no|on|off|y|n|null|~|[-+]?(\d[\d_:]*)?(\.\d*)?([eE][-+]?\d+)?|0x[0-9a-f]+|0b[01_]+|0o[0-7]+|\.inf|\.nan|\d{4}-\d{2}-\d{2}.*)$")

    def scalar(raw):
        """Return (value, problem). value is None when there is a problem."""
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
    try:
        import yaml
    except ImportError:
        yaml = None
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
        if "compatibility" in values and (not isinstance(values["compatibility"], str) or not 1 <= len(values["compatibility"]) <= 500):
            fail(f, "'compatibility' must be a string of 1-500 characters")
        if "allowed-tools" in values and (not isinstance(values["allowed-tools"], str) or not values["allowed-tools"].strip()):
            fail(f, "'allowed-tools' must be a space-separated string, not a list")
        if "license" in values and (not isinstance(values["license"], str) or not values["license"].strip()):
            fail(f, "'license' must be a non-empty string")
        meta = values.get("metadata")
        if "metadata" in values:
            if not isinstance(meta, dict):
                fail(f, "metadata must be a mapping of string keys to string values")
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

# Two-stage ratchet for OUTCOMES.md + docs/explanation/customers.md: day-0 `status: draft`
# warns/passes; once promoted to `status: active`, placeholders and invalid evidence tiers fail CI.
[private]
_ci-outcomes:
    #!/usr/bin/env python3
    import pathlib, re, sys
    valid_ev = {"observed", "inferred", "hypothesis", "unknown"}

    def parse_status(text: str) -> str:
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        if fm:
            m = re.search(r"^status:\s*(\S+)", fm.group(1), re.MULTILINE)
            if m:
                return m.group(1).strip().strip('"\'').lower()
        return "draft"

    def check_table_evidence(text: str, heading: str, header_prefix: str, col_idx: int, label: str, errors: list[str]) -> None:
        sec = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        if not sec:
            return
        for line in sec.group(1).splitlines():
            if not line.startswith("|") or line.startswith(header_prefix) or line.startswith("| ---"):
                continue
            cols = [c.strip().strip("`") for c in line.strip("|").split("|")]
            if len(cols) > col_idx and cols[col_idx] not in valid_ev:
                errors.append(f"::error file={label}::invalid evidence tag '{cols[col_idx]}' (expected one of {sorted(valid_ev)})")

    outcomes = pathlib.Path("OUTCOMES.md")
    if outcomes.is_file():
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
    if customers.is_file():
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

# Verify docs/feature-map.md exists, referenced repo paths resolve, and CLI leaf commands appear
[private]
_ci-feature-map:
    @py=python3; [ -x .venv/bin/python ] && py=.venv/bin/python; "$py" scripts/check_feature_map.py

# The checks an agent runs locally and the checks CI runs must be the same list. Fails when
# .github/workflows/ci.yaml runs a `just` step that `ci` does not list, or skips one it does.
[private]
_ci-gate-integrity:
    #!/usr/bin/env python3
    import pathlib, re, sys
    justfile = pathlib.Path("justfile").read_text()
    wanted = re.search(r"^ci:([^\n]*)$", justfile, re.MULTILINE).group(1).split()
    workflow = pathlib.Path(".github/workflows/ci.yaml").read_text()
    ran = re.findall(r"^\s*run:\s*just\s+(\S+)\s*$", workflow, re.MULTILINE)
    if ran != wanted:
        print(f"::error::ci.yaml runs {ran} but `just ci` is {wanted} — keep them identical", file=sys.stderr)
        sys.exit(1)

# ── Dev helpers ───────────────────────────────────────────────────────────────

fmt:
    uv run ruff format .
    uv run ruff check --fix .

sync:
    uv sync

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

# AI-usage cost/burn report — installed by .devcontainer/post-create.sh
metrics:
    @command -v codeburn >/dev/null || (echo "install codeburn first: npm install -g codeburn" && exit 1)
    codeburn

# Live session monitor (context %, tokens, rate limits) — install: cargo install abtop
monitor:
    @command -v abtop >/dev/null || (echo "install abtop first: cargo install abtop" && exit 1)
    abtop

# Dev-agent skill ablation gate: lift >= 0, no regressed case, within budget (bucket D; not in `ci`).
# A documented no-op until evals/dev/golden/ has a non-example fixture. See evals/README.md.
eval-gate:
    python3 evals/dev/ablate_skill.py --gate

# Run the dev-coach skill's analysis (also invokable as /dev-coach in Claude Code)
coach:
    @echo "Run '/dev-coach' in Claude Code, or see .agents/skills/dev-coach/SKILL.md"
