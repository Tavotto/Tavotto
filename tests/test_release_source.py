"""`scripts/ci/release_source.py`：发布前核 `source_run_id` 的来历。

样例的字段与取值照 1.0.3 的真实返回（演练 50487091106、正式 50500556011）。
"""

import json
import re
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


def _uses_the_check(jobs: dict) -> bool:
    """trust2 里有一步无条件地跑这个检查，且用的是第一次读到的 lab 结论与重算出的 SHA / tag。"""
    steps = jobs["trust2"]["steps"]
    found = [i for i, s in enumerate(steps) if "scripts/ci/release_source.py" in s.get("run", "")]
    lab = [i for i, s in enumerate(steps) if s.get("id") == "lab"]
    if len(found) != 1 or len(lab) != 1 or found[0] < lab[0]:
        return False
    step = steps[found[0]]
    run = re.sub(r"\\\n\s*", "", step["run"])
    return (
        not step.get("if")
        and not step.get("continue-on-error")
        and run.startswith("set -euo pipefail\n")
        and "||" not in run
        and 'actions/runs/${SOURCE_RUN_ID}" > "$RUNNER_TEMP/source-run.json"' in run
        and '--run-json "$RUNNER_TEMP/source-run.json"' in run
        and '--lab-status-json "$RUNNER_TEMP/lab-status.json"' in run
        and '--sha "$SHA" --tag "$REL_TAG" --run-id "$SOURCE_RUN_ID"' in run
        and step["env"]["SHA"] == "${{ steps.resolve.outputs.sha }}"
        and step["env"]["REL_TAG"] == "${{ steps.resolve.outputs.tag }}"
        and step["env"]["SOURCE_RUN_ID"] == "${{ inputs.source_run_id }}"
        and jobs["trust2"]["permissions"].get("actions") == "read"
    )


def _jobs() -> dict:
    path = ROOT / ".github/workflows/release-publish.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]


def test_the_publish_chain_runs_the_check_unconditionally():
    assert _uses_the_check(_jobs())


@pytest.mark.parametrize(
    "break_it",
    [
        lambda step: step.update({"if": "needs.x.outputs.publish == 'true'"}),
        lambda step: step.update({"continue-on-error": True}),
        lambda step: step.update(run=step["run"].rstrip() + " || true\n"),
        lambda step: step.update(run="echo skipped\n"),
        lambda step: step["env"].update(SHA="${{ inputs.sha }}"),
    ],
)
def test_switching_the_check_off_is_noticed(break_it):
    jobs = _jobs()
    (step,) = [s for s in jobs["trust2"]["steps"] if "release_source.py" in s.get("run", "")]
    break_it(step)
    assert not _uses_the_check(jobs)
