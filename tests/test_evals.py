"""Behaviour contract for the shared eval metrics and the dev ablation gate."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


metrics = _load("evals_metrics", "evals/metrics.py")
ablate = _load("ablate_skill", "evals/dev/ablate_skill.py")


def test_pass_at_k_and_pass_hat_k_diverge_on_flaky_case() -> None:
    assert metrics.pass_at_k(3, 2, 2) == 1.0
    assert metrics.pass_hat_k(3, 2, 2) == pytest.approx(1 / 3)
    assert metrics.pass_hat_k(3, 3, 3) == 1.0
    assert metrics.pass_hat_k(3, 0, 1) == 0.0


def test_k_larger_than_trials_and_non_strict_ints_are_rejected() -> None:
    with pytest.raises(ValueError):
        metrics.pass_hat_k(2, 2, 3)
    for bad in (True, False, 1.5):
        with pytest.raises(ValueError):
            metrics.pass_at_k(bad, 1, 1)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            metrics.pass_at_k(2, bad, 1)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            metrics.pass_at_k(2, 1, bad)  # type: ignore[arg-type]


def test_per_passing_counts_failed_trials_and_handles_zero() -> None:
    assert metrics.per_passing(300, 3) == 100
    assert metrics.per_passing(300, 0) is None
    with pytest.raises(ValueError):
        metrics.per_passing(300, True)  # type: ignore[arg-type]


def _write(tmp_path: pathlib.Path, with_trials: list[bool], tokens: list[int]) -> pathlib.Path:
    fixture = {
        "skill": "demo",
        "k": 2,
        "budget": {"max_tokens_per_pass": 1000},
        "cases": [
            {
                "id": "c1",
                "baseline": {"trials": [True, False, True], "tokens": [100, 100, 100]},
                "with_skill": {"trials": with_trials, "tokens": tokens},
            }
        ],
    }
    (tmp_path / "demo.json").write_text(json.dumps(fixture), encoding="utf-8")
    return tmp_path


def test_gate_passes_on_lift(tmp_path: pathlib.Path) -> None:
    d = _write(tmp_path, [True, True, True], [100, 100, 100])
    assert ablate.main(["--gate", "--dir", str(d)]) == 0


def test_gate_fails_on_regression(tmp_path: pathlib.Path) -> None:
    d = _write(tmp_path, [True, False, False], [100, 100, 100])
    assert ablate.main(["--gate", "--dir", str(d)]) == 1
    assert ablate.main(["--dir", str(d)]) == 0


def test_gate_fails_over_budget(tmp_path: pathlib.Path) -> None:
    d = _write(tmp_path, [True, True, True], [5000, 5000, 5000])
    assert ablate.main(["--gate", "--dir", str(d)]) == 1


def test_example_fixtures_are_a_noop(tmp_path: pathlib.Path) -> None:
    (tmp_path / "x.example.json").write_text("{}", encoding="utf-8")
    assert ablate.main(["--gate", "--dir", str(tmp_path)]) == 0


def _fixture(tmp_path: pathlib.Path, cases: list, **extra: object) -> pathlib.Path:
    (tmp_path / "s.json").write_text(
        json.dumps({"skill": "s", "k": 1, "cases": cases, **extra}),
        encoding="utf-8",
    )
    return tmp_path


def _case(base: dict, skill: dict) -> dict:
    return {"id": "c", "baseline": base, "with_skill": skill}


def test_empty_cases_are_an_error_not_a_pass(tmp_path: pathlib.Path) -> None:
    with pytest.raises(ValueError):
        ablate.main(["--gate", "--dir", str(_fixture(tmp_path, []))])


def test_string_booleans_and_non_int_k_are_rejected(tmp_path: pathlib.Path) -> None:
    case = _case({"trials": [True]}, {"trials": ["false"]})
    with pytest.raises(ValueError):
        ablate.main(["--gate", "--dir", str(_fixture(tmp_path, [case]))])

    valid_case = _case({"trials": [True, True]}, {"trials": [True, True]})
    for bad_k in (True, 1.9, 0):
        (tmp_path / "s.json").write_text(
            json.dumps({"skill": "s", "k": bad_k, "cases": [valid_case]}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            ablate.main(["--gate", "--dir", str(tmp_path)])


def test_unknown_budget_keys_and_short_token_list_are_rejected(tmp_path: pathlib.Path) -> None:
    case = _case({"trials": [True, True]}, {"trials": [True, True], "tokens": [1]})
    d = _fixture(tmp_path, [case], budget={"max_tokens_per_pass": 10})
    with pytest.raises(ValueError):
        ablate.main(["--gate", "--dir", str(d)])

    typo_budget = _fixture(
        tmp_path,
        [_case({"trials": [True]}, {"trials": [True], "tokens": [99999]})],
        budget={"max_tokens": 10},
    )
    with pytest.raises(ValueError, match="unknown budget"):
        ablate.main(["--gate", "--dir", str(typo_budget)])


def test_budget_requires_measurements_but_accepts_zero_spend(tmp_path: pathlib.Path) -> None:
    free = _case({"trials": [True]}, {"trials": [True], "cost_usd": [0.0]})
    ok = _fixture(tmp_path, [free], budget={"max_cost_usd_per_pass": 1.0})
    assert ablate.main(["--gate", "--dir", str(ok)]) == 0
    unmeasured = _case({"trials": [True]}, {"trials": [True]})
    with pytest.raises(ValueError):
        ablate.main(
            [
                "--gate",
                "--dir",
                str(_fixture(tmp_path, [unmeasured], budget={"max_cost_usd_per_pass": 1.0})),
            ]
        )


def test_legacy_golden_fixtures_fail_loudly_from_any_cwd(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = tmp_path / "evals" / "golden"
    legacy.mkdir(parents=True)
    (legacy / "old.json").write_text("{}", encoding="utf-8")
    outside_cwd = tmp_path / "other_cwd"
    outside_cwd.mkdir()
    monkeypatch.chdir(outside_cwd)
    assert ablate.main(["--gate", "--dir", str(tmp_path / "evals" / "dev" / "golden")]) == 1


def test_provenance_dirty_stale_hash_and_require_provenance_gates(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case({"trials": [True]}, {"trials": [True]})
    dirty = _fixture(tmp_path, [case], provenance={"vcs.revision": "abc", "vcs.dirty": True})
    assert ablate.main(["--gate", "--dir", str(dirty)]) == 1

    bad_dirty = _fixture(tmp_path, [case], provenance={"vcs.dirty": "no"})
    with pytest.raises(ValueError):
        ablate.main(["--gate", "--dir", str(bad_dirty)])

    skill_dir = tmp_path / ".agents" / "skills" / "s"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("v1", encoding="utf-8")

    missing_hash = _fixture(
        tmp_path,
        [case],
        provenance={"vcs.revision": "abc", "vcs.dirty": False},
    )
    outside = tmp_path.parent
    assert os.path.isdir(outside)
    monkeypatch.chdir(outside)
    assert ablate.main(["--gate", "--require-provenance", "--dir", str(missing_hash)]) == 1

    stale = _fixture(
        tmp_path,
        [case],
        provenance={"vcs.revision": "abc", "vcs.dirty": False, "skill_sha256": "0" * 64},
    )
    assert ablate.main(["--gate", "--dir", str(stale)]) == 1
    assert ablate.main(["--gate", "--allow-stale", "--dir", str(stale)]) == 0

    digest = metrics.sha256_file(skill_dir / "SKILL.md")
    fresh = _fixture(
        tmp_path,
        [case],
        provenance={"vcs.revision": "abc", "vcs.dirty": False, "skill_sha256": digest},
    )
    assert ablate.main(["--gate", "--require-provenance", "--dir", str(fresh)]) == 0


def test_runtime_passk_gate_precision_and_require_provenance_if_present(
    tmp_path: pathlib.Path,
) -> None:
    gate_file = ROOT / "evals" / "runtime" / "passk_gate.py"
    if not gate_file.is_file():
        return
    gate = _load("passk_gate_test", "evals/runtime/passk_gate.py")
    gdir = tmp_path / "rgolden"
    gdir.mkdir()
    manifest = tmp_path / "MANIFEST.sha256"
    manifest.write_text("0" * 64 + "  prompts/sys.md\n", encoding="utf-8")

    (gdir / "precision.json").write_text(
        json.dumps(
            {
                "k": 1,
                "min_pass_hat_k": 0.667,
                "cases": [
                    {"id": "1", "trials": [True]},
                    {"id": "2", "trials": [True]},
                    {"id": "3", "trials": [False]},
                ],
            }
        ),
        encoding="utf-8",
    )
    ev = gate.evaluate(gdir / "precision.json", manifest=manifest)
    assert ev["ok"] is False
    assert "0.666667 below 0.667" in ev["problems"][0]

    (gdir / "precision.json").write_text(
        json.dumps(
            {
                "k": 1,
                "min_pass_hat_k": 0.5,
                "provenance": {"vcs.dirty": False},
                "cases": [{"id": "1", "trials": [True]}],
            }
        ),
        encoding="utf-8",
    )
    assert (
        gate.main(
            [
                "--dir",
                str(gdir),
                "--manifest",
                str(manifest),
                "--require-provenance",
            ]
        )
        == 1
    )
    (gdir / "precision.json").write_text(
        json.dumps(
            {
                "k": 1,
                "min_pass_hat_k": 0.5,
                "provenance": {
                    "vcs.dirty": False,
                    "definition_sha256": metrics.sha256_file(manifest),
                },
                "cases": [{"id": "1", "trials": [True]}],
            }
        ),
        encoding="utf-8",
    )
    assert (
        gate.main(
            [
                "--dir",
                str(gdir),
                "--manifest",
                str(manifest),
                "--require-provenance",
            ]
        )
        == 0
    )
