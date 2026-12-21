"""`scripts/ci/release_source.py`：发布前核 `source_run_id` 的来历。

样例的字段与取值照 1.0.3 的真实返回（演练 50487091106、正式 50500556011）。
"""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import release_source as rs  # noqa: E402

yaml = pytest.importorskip("yaml")

SHA = "ec6bf68094c14c8acb2051e85e30eff5e27c87c3"
TAG = "v1.0.3"
RUN_ID = 50500556011
STEP = "核对产物来源"

needs_posix_shell = pytest.mark.skipif(
    os.name == "nt", reason="这一步只在 ubuntu 上跑，测试要真的执行它的 bash"
)


def _run(**changes) -> dict:
    repo = {"full_name": "Tavotto/Tavotto"}
    run = {
        "id": RUN_ID,
        "path": ".github/workflows/release.yml",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "head_branch": TAG,
        "head_sha": SHA,
        "repository": repo,
        "head_repository": repo,
    }
    return {**run, **changes}


def _lab(description: object = f"lab/release 通过 source_run={RUN_ID}") -> dict:
    other = {"context": "lab/main", "state": "error", "description": "x source_run=1"}
    return {"statuses": [other, {"context": "lab/release", "description": description}]}


def _evaluate(run: dict, lab: dict) -> tuple[list[str], list[str]]:
    return rs.evaluate(run, lab, sha=SHA, tag=TAG, run_id=RUN_ID)


def test_a_tag_run_and_a_rehearsal_both_pass():
    assert _evaluate(_run(), _lab()) == ([], [])
    rehearsal = _run(event="workflow_dispatch", head_branch="main", head_sha="b" * 40)
    assert _evaluate(rehearsal, _lab()) == ([], [])


@pytest.mark.parametrize(
    "changes",
    [
        {"id": 1},
        {"path": ".github/workflows/ci.yml"},
        {"status": "in_progress"},
        {"conclusion": "failure"},
        {"conclusion": None},
        {"event": "pull_request"},
        {"head_branch": "v1.0.2"},
        {"head_sha": "b" * 40},
        {"event": "workflow_dispatch", "head_branch": "diag/some-branch"},
        {"repository": {"full_name": "someone/Tavotto"}},
        {"head_repository": {"full_name": "someone/Tavotto"}},
        {"head_repository": None},
        {"repository": "Tavotto/Tavotto"},
    ],
)
def test_a_run_of_another_origin_is_refused(changes):
    problems, _ = _evaluate(_run(**changes), _lab())
    assert problems


@pytest.mark.parametrize(
    "description",
    [
        "lab/release 通过 source_run=50487091106",
        f"lab/release 通过 source_run={RUN_ID}9",
        f"lab/release 通过 source_run={RUN_ID} 但有保留",
        f"lab/release 通过 source_run=1 source_run={RUN_ID}",
        "lab/release 通过 source_run=",
        f"lab/release 通过 xsource_run={RUN_ID}",
    ],
)
def test_a_lab_verdict_about_other_artifacts_is_refused(description):
    problems, warnings = _evaluate(_run(), _lab(description))
    assert problems and not warnings


@pytest.mark.parametrize("description", ["lab/release 通过", "", None])
def test_an_unbound_verdict_only_warns_for_now(description):
    problems, warnings = _evaluate(_run(), _lab(description))
    assert not problems and len(warnings) == 1


@pytest.mark.parametrize(
    "lab", [None, {}, [], {"statuses": None}, {"statuses": []}, {"statuses": [{}]}]
)
def test_unreadable_lab_data_is_refused(lab):
    assert _evaluate(_run(), lab)[0]


@pytest.mark.parametrize("run", [None, [], {}, {"status": "404", "message": "Not Found"}])
def test_unreadable_run_data_is_refused(run):
    assert _evaluate(run, _lab())[0]


def test_two_release_verdicts_are_not_guessed_between():
    lab = _lab()
    lab["statuses"].append(lab["statuses"][1])
    assert _evaluate(_run(), lab)[0]


def test_exit_code_and_annotations(tmp_path, capsys):
    run, lab = tmp_path / "run.json", tmp_path / "lab.json"
    args = ["--run-json", str(run), "--lab-status-json", str(lab)]
    args += ["--sha", SHA, "--tag", TAG, "--run-id", str(RUN_ID)]

    def result(run_data: dict, lab_data: dict) -> tuple[int, str]:
        run.write_text(json.dumps(run_data), encoding="utf-8")
        lab.write_text(json.dumps(lab_data), encoding="utf-8")
        return rs.main(args), capsys.readouterr().out

    code, out = result(_run(), _lab())
    assert code == 0 and "::" not in out
    code, out = result(_run(), _lab("lab/release 通过"))
    assert code == 0 and "::warning::" in out
    code, out = result(_run(conclusion="failure"), _lab())
    assert code == 1 and "::error::" in out


#: workflow 表达式在本测试里的取值；载荷里的 sha 故意与重算出的不同，用错来源就核不上
_VALUES = {
    "${{ github.token }}": "t",
    "${{ steps.resolve.outputs.sha }}": SHA,
    "${{ steps.resolve.outputs.tag }}": TAG,
    "${{ inputs.source_run_id }}": str(RUN_ID),
    "${{ inputs.sha }}": "c" * 40,
}


def _lets_through(step: dict, tmp: Path, run: dict, lab: dict) -> bool:
    """真的执行这一步的 shell（`gh` 换成只认那一个 API 路径的假货），看它放不放行。"""
    bin_dir, temp = tmp / "bin", tmp / "runner"
    bin_dir.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    (tmp / "run.json").write_text(json.dumps(run), encoding="utf-8")
    (temp / "source-run.json").unlink(missing_ok=True)
    (temp / "lab-status.json").write_text(json.dumps(lab), encoding="utf-8")
    api = f"api repos/Tavotto/Tavotto/actions/runs/{RUN_ID}"
    fakes = {
        "gh": f'[ "$*" = "{api}" ] || exit 4\ncat {shlex.quote(str(tmp / "run.json"))}',
        "python3": f'exec {shlex.quote(sys.executable)} "$@"',
    }
    for name, body in fakes.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {
        **os.environ,
        **{key: _VALUES[value] for key, value in step.get("env", {}).items()},
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "RUNNER_TEMP": str(temp),
        "GITHUB_REPOSITORY": "Tavotto/Tavotto",
    }
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=ROOT, env=env, capture_output=True, timeout=60
    )
    return done.returncode == 0


def _uses_the_check(jobs: dict, tmp: Path) -> bool:
    """trust2 里读完 lab 结论之后，有恰好一步无条件地核来源：对的放行，错的拦下。"""
    steps = jobs["trust2"]["steps"]
    found = [i for i, s in enumerate(steps) if s.get("name", "").startswith(STEP)]
    lab = [i for i, s in enumerate(steps) if s.get("id") == "lab"]
    if len(found) != 1 or len(lab) != 1 or found[0] < lab[0]:
        return False
    step = steps[found[0]]
    wrong = [
        (_run(conclusion="failure"), _lab()),
        (_run(head_sha="b" * 40), _lab()),
        (_run(head_branch="v1.0.2"), _lab()),
        (_run(), _lab("lab/release 通过 source_run=1")),
    ]
    return (
        "if" not in step
        and "continue-on-error" not in step
        and jobs["trust2"]["permissions"].get("actions") == "read"
        and _lets_through(step, tmp, _run(), _lab())
        and not any(_lets_through(step, tmp, run, lab_status) for run, lab_status in wrong)
    )


def _jobs() -> dict:
    path = ROOT / ".github/workflows/release-publish.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


def _comment_out(step: dict) -> None:
    head, *rest = step["run"].splitlines()
    step["run"] = "\n".join([head, *(f"# {line}" for line in rest)]) + "\n"


@needs_posix_shell
def test_the_publish_chain_runs_the_check_unconditionally(tmp_path):
    assert _uses_the_check(_jobs(), tmp_path)


@needs_posix_shell
@pytest.mark.parametrize(
    "break_it",
    [
        _comment_out,
        lambda step: step.update({"if": "needs.x.outputs.publish == 'true'"}),
        lambda step: step.update({"continue-on-error": True}),
        lambda step: step.update(run=step["run"].rstrip() + " || true\n"),
        lambda step: step.update(run="exit 0\n" + step["run"]),
        lambda step: step.update(run="echo skipped\n"),
        lambda step: step["env"].update(SHA="${{ inputs.sha }}"),
        lambda step: step.update(run=step["run"].replace("${SOURCE_RUN_ID}", "1")),
    ],
)
def test_switching_the_check_off_is_noticed(break_it, tmp_path):
    jobs = _jobs()
    (step,) = [s for s in jobs["trust2"]["steps"] if s.get("name", "").startswith(STEP)]
    before = json.dumps(step)
    break_it(step)
    assert json.dumps(step) != before
    assert not _uses_the_check(jobs, tmp_path)
