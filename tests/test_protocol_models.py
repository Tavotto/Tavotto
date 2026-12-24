"""Test the protocol verifier, independent of the Java tool and the network."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "scripts/dev/startup_models"


@pytest.fixture
def checker():
    spec = importlib.util.spec_from_file_location("protocol_check", MODELS / "check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_models_block_the_existing_invariants_job():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    (step,) = [
        s for s in workflow["jobs"]["invariants"]["steps"] if s.get("id") == "protocol-models"
    ]
    assert "if" not in step and not step.get("continue-on-error")
    assert step["shell"] == "bash"
    assert step["env"]["PROTOCOL_PR_HEAD"] == "${{ github.event.pull_request.head.sha }}"
    # The command must be the last one and propagate its exit code. Inspect the
    # expanded YAML body without executing shell provided by a pull request.
    lines = step["run"].replace("\\\n", " ").strip().splitlines()
    assert shlex.split(lines[0]) == ["set", "-euo", "pipefail"]
    env, *cmd = shlex.split(lines[-1])
    assert env == "PATH=$JAVA_HOME_21_X64/bin:$PATH"
    assert cmd == [
        "python",
        "-I",
        "-B",
        (MODELS / "check.py").relative_to(ROOT).as_posix(),
        "scripts/dev/startup_models/tla2tools-1.8.0.jar",
        "$RUNNER_TEMP/tavotto-models",
    ]


def test_every_model_checked_with_positive_and_negative_controls(checker):
    plans = list(checker.cases())
    checker.validate_plan(plans)
    # A plan for the remaining models is not evidence that all of them ran.
    first = plans[0][0]
    with pytest.raises(ValueError, match="inventory"):
        checker.validate_plan([c for c in plans if c[0] != first])
    for removed in ("candidate", "counterexamples"):
        subset = [
            c
            for c in plans
            if c[0] != first or (c[1] != "candidate" if removed == "candidate" else c[-1] == "pass")
        ]
        with pytest.raises(ValueError, match="control"):
            checker.validate_plan(subset)
    for result in (" ", "UnrelatedProperty"):
        negative = next(c for c in plans if c[-1] != "pass")
        with pytest.raises(ValueError, match="undeclared"):
            checker.validate_plan([(*c[:-1], result) if c == negative else c for c in plans])
    with pytest.raises(ValueError, match="duplicate"):
        checker.validate_plan([*plans, plans[0]])


def test_jar_is_pinned_before_launch(checker, tmp_path, monkeypatch):
    jar = tmp_path / "untrusted.jar"
    jar.write_bytes(b"unknown")
    monkeypatch.setattr(sys, "argv", ["check", str(jar), str(tmp_path / "out")])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected Java launch"))
    with pytest.raises(SystemExit, match="tla2tools"):
        checker.main()


def test_ci_runs_the_bundled_jar(checker):
    """上游会原地更换同名发行文件（2026-12-24）；CI 必须用仓库里核过指纹的那份。"""
    jar = "scripts/dev/startup_models/tla2tools-1.8.0.jar"
    assert hashlib.sha256((ROOT / jar).read_bytes()).hexdigest() == checker.JAR
    for name in ("ci.yml", "post-merge-suite.yml"):
        workflow = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
        assert jar in workflow, name
        assert "tlaplus/releases/download" not in workflow, name


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "missing",
        "duplicate",
        "wrong",
        "empty",
        "zero",
        "truncated",
        "progress",
        "queue",
        "timeout",
    ],
)
def test_model_run_requires_complete_evidence(checker, monkeypatch, tmp_path, defect):
    """Exercise main through a controlled subprocess, including diagnostic artifacts."""
    jar = tmp_path / "test.jar"
    jar.write_bytes(b"not executable")
    monkeypatch.setattr(checker, "JAR", hashlib.sha256(jar.read_bytes()).hexdigest())
    # pull_request builds use GitHub's synthetic merge, not the branch head.
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("PROTOCOL_PR_HEAD", "b" * 40 if defect is None else "")
    out = tmp_path / "run"
    monkeypatch.setattr(sys, "argv", ["check", str(jar), str(out)])
    cases = list(checker.cases())
    subject = next(c for c in cases if c[1] == "candidate")
    name = subject[0]
    original = checker.run

    def fake_tlc(cmd, **opts):
        if defect == "timeout":
            raise subprocess.TimeoutExpired(cmd, opts["timeout"], output=b"still running")
        log = "Model checking completed. No error has been found.\n"
        if defect != "truncated":
            log += "2 states generated, 2 distinct states found, 0 states left on queue.\n"
        if defect == "progress":
            log = log.replace("2 states generated", "Progress(3): 2 states generated")
        if defect == "queue":
            log = log.replace("0 states left", "1 states left")
        if defect == "empty":
            log = ""
        if defect == "zero":
            log = log.replace("2 distinct", "0 distinct")
        return subprocess.CompletedProcess(cmd, 1 if defect == "wrong" else 0, stdout=log)

    def run(case, jar, root):
        if case == subject:
            row = original(case, jar, root)
            if defect == "missing":
                row["model"] = "NotInPlan"
            elif defect == "duplicate":
                row["scenario"] = next(c[1] for c in cases if c[0] == name and c != subject)
            return row
        return dict(
            model=case[0],
            scenario=case[1],
            expected=case[-1],
            outcome=case[-1],
            generated=2,
            distinct=2,
        )

    monkeypatch.setattr(subprocess, "run", fake_tlc)
    monkeypatch.setattr(checker, "run", run)
    if defect is None:
        checker.main()
    else:
        with pytest.raises(SystemExit) as raised:
            checker.main()
        assert raised.value.code == 1
    report = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert report["passed"] is (defect is None)
    assert report["sha"] == "a" * 40
    assert report["pr_head"] == ("b" * 40 if defect is None else None)
    if defect == "timeout":
        assert "still running" in (out / name / "candidate/result.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("temporal", [False, True])
@pytest.mark.parametrize("defect", [None, "other", "no_start", "no_witness", "wrong_exit"])
def test_counterexample_must_name_the_property_and_include_a_trace(
    checker, monkeypatch, tmp_path, temporal, defect
):
    subject = next(
        c for c in checker.cases() if c[-1] != "pass" and (c[-1] in c[4].split()) == temporal
    )
    name = "Other" if defect == "other" else subject[-1]
    if temporal:
        code = 13
        violation = f"Error: Temporal property {name} was violated."
        witness = "State 2: Stuttering"
    else:
        code = 12
        violation = f"Error: Invariant {name} is violated."
        witness = "State 2: <Next>"
    lines = [violation]
    if defect != "no_start":
        lines.append("State 1: <Initial predicate>")
    if defect != "no_witness":
        lines.append(witness)
    lines.append("8 states generated, 5 distinct states found, 0 states left on queue.")

    def fake_tlc(cmd, **opts):
        return subprocess.CompletedProcess(
            cmd, 0 if defect == "wrong_exit" else code, stdout="\n".join(lines) + "\n"
        )

    monkeypatch.setattr(subprocess, "run", fake_tlc)
    row = checker.run(subject, tmp_path / "unused", tmp_path)
    assert checker.verified([subject], [row]) is (defect is None)
