"""`scripts/ci/release_reuse.py`：演练产物能不能直接用来发布。

样例取自 1.0.3 演练（run 50487091106）的真实 API 返回，只补上 ci-infra 今后会写的 `source_run=`。
"""

import copy
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import release_reuse as rr  # noqa: E402

SHA = "ec6bf68094c14c8acb2051e85e30eff5e27c87c3"
RUN_ID = 50487091106
NOW = datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)

needs_posix_shell = pytest.mark.skipif(
    os.name == "nt", reason="这些步骤只在 ubuntu 上跑，测试要真的执行它们的 bash"
)


def _facts() -> dict:
    repo = {"full_name": "Tavotto/Tavotto"}
    return {
        "run": {
            "id": RUN_ID,
            "path": ".github/workflows/release.yml",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": SHA,
            "run_attempt": 1,
            "created_at": "2026-12-19T12:25:16Z",
            "repository": dict(repo),
            "head_repository": dict(repo),
        },
        "artifacts": {
            "total_count": len(rr.REQUIRED_ARTIFACTS) + 1,
            "artifacts": [
                {"name": n, "expired": False, "expires_at": "2027-03-19T12:25:18Z"}
                for n in (*rr.REQUIRED_ARTIFACTS, "debug-symbols-dmg")
            ],
        },
        "statuses": [
            {
                "id": 2,
                "context": "lab/release",
                "state": "success",
                "created_at": "2026-12-19T14:41:12Z",
                "target_url": "https://github.com/Tavotto/ci-infra/actions/runs/50490482989",
                "description": f"lab/release 通过 source_run={RUN_ID}",
            },
            {
                "id": 1,
                "context": "lab/main",
                "state": "error",
                "created_at": "2026-12-19T14:46:00Z",
                "target_url": None,
                "description": None,
            },
        ],
    }


def _evaluate(facts: dict, now: datetime = NOW) -> dict:
    return rr.evaluate(**facts, sha=SHA, run_id=RUN_ID, now=now)


def test_the_real_rehearsal_would_be_reusable_once_the_lab_names_it():
    assert _evaluate(_facts()) == {"reuse": True, "lab_run_id": "50490482989", "problems": []}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("id", 1),
        ("path", ".github/workflows/ci.yml"),
        ("event", "push"),
        ("status", "in_progress"),
        ("conclusion", "failure"),
        ("head_branch", "v1.0.3"),
        ("head_sha", "a" * 40),
        ("run_attempt", 2),
        ("repository", {"full_name": "someone/Tavotto"}),
        ("head_repository", {"full_name": "someone/Tavotto"}),
        ("head_repository", None),
        ("created_at", "2026-12-20T12:00:00Z"),
        ("created_at", "not a time"),
    ],
)
def test_a_run_that_is_not_the_trusted_rehearsal_is_refused(key, value):
    facts = _facts()
    facts["run"][key] = value
    assert not _evaluate(facts)["reuse"]


def test_the_rehearsal_expires_after_fourteen_days():
    created = datetime(2026, 12, 19, 12, 25, 16, tzinfo=timezone.utc)
    assert _evaluate(_facts(), created + timedelta(days=14))["reuse"]
    assert not _evaluate(_facts(), created + timedelta(days=14, seconds=1))["reuse"]


@pytest.mark.parametrize("name", rr.REQUIRED_ARTIFACTS)
def test_every_required_artifact_must_exist_exactly_once_and_stay_alive(name):
    def changed(edit) -> bool:
        facts = _facts()
        listing = facts["artifacts"]["artifacts"]
        edit(listing, next(a for a in listing if a["name"] == name))
        facts["artifacts"]["total_count"] = len(listing)
        return _evaluate(facts)["reuse"]

    assert not changed(lambda items, a: items.remove(a))
    assert not changed(lambda items, a: items.append(copy.deepcopy(a)))
    assert not changed(lambda items, a: a.update(expired=True))
    assert not changed(lambda items, a: a.update(expires_at="2026-12-21T14:59:59Z"))
    assert changed(lambda items, a: a.update(expires_at="2026-12-21T15:00:00Z"))


def test_a_truncated_artifact_listing_is_refused():
    facts = _facts()
    facts["artifacts"]["total_count"] += 1
    assert not _evaluate(facts)["reuse"]


@pytest.mark.parametrize(
    "change",
    [
        {"state": "failure"},
        {"state": "pending"},
        {"context": "lab/nightly"},
        {"target_url": "https://github.com/Tavotto/Tavotto/actions/runs/50490482989"},
        {"target_url": "https://github.com/Tavotto/ci-infra/actions/runs/1/../2"},
        {"target_url": None},
        {"description": "lab/release 通过"},
        {"description": None},
        {"description": "lab/release 通过 source_run=50500556011"},
        {"description": f"lab/release 通过 source_run={RUN_ID}9"},
        {"description": f"lab/release 通过 source_run={RUN_ID} 但有保留"},
        {"description": f"lab/release 通过 source_run=1 source_run={RUN_ID}"},
        {"description": f"lab/release 通过 source_run={RUN_ID} source_run={RUN_ID}"},
    ],
)
def test_the_lab_verdict_must_be_green_and_name_this_run(change):
    facts = _facts()
    facts["statuses"][0].update(change)
    result = _evaluate(facts)
    assert not result["reuse"]
    assert result["problems"]
    assert result["lab_run_id"] == ""


def test_an_older_green_does_not_survive_a_newer_red():
    facts = _facts()
    red = {**facts["statuses"][0], "id": 3, "state": "failure"}
    facts["statuses"].append({**red, "created_at": "2026-12-19T14:50:00Z"})
    assert not _evaluate(facts)["reuse"]
    # 同一秒的两条，后写的（id 大的）算数
    facts["statuses"][-1]["created_at"] = facts["statuses"][0]["created_at"]
    assert not _evaluate(facts)["reuse"]


@pytest.mark.parametrize("key", ["run", "artifacts", "statuses"])
@pytest.mark.parametrize("junk", [None, {}, [], [None], "x"])
def test_unreadable_answers_mean_no(key, junk):
    assert not _evaluate({**_facts(), key: junk})["reuse"]


def test_a_failing_or_hanging_gh_means_no(monkeypatch):
    def broken(*args, **kwargs):
        raise subprocess.TimeoutExpired("gh", 60)

    monkeypatch.setattr(rr.subprocess, "run", broken)
    assert not rr.decide(SHA, str(RUN_ID), NOW)["reuse"]
    failed = subprocess.CompletedProcess([], 1, "", "HTTP 502")
    monkeypatch.setattr(rr.subprocess, "run", lambda *a, **k: failed)
    result = rr.decide(SHA, str(RUN_ID), NOW)
    assert not result["reuse"]
    assert "HTTP 502" in result["problems"][0]


@pytest.mark.parametrize(
    ("sha", "run_id"), [("main", "1"), (SHA, ""), (SHA, "1/artifacts"), (SHA[:12], "1")]
)
def test_malformed_arguments_never_reach_github(monkeypatch, sha, run_id):
    monkeypatch.setattr(rr, "_gh", lambda path: pytest.fail(f"不该请求 {path}"))
    assert not rr.decide(sha, run_id, NOW)["reuse"]


def test_the_answer_is_written_for_the_workflow(monkeypatch, tmp_path):
    out, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = ["--sha", SHA, "--run-id", str(RUN_ID)]
    answers = iter(
        [
            {"reuse": True, "lab_run_id": "5", "problems": []},
            {"reuse": False, "lab_run_id": "", "problems": ["原因甲"]},
        ]
    )
    monkeypatch.setattr(rr, "decide", lambda *a: next(answers))
    assert rr.main(args) == 0
    assert out.read_text(encoding="utf-8") == f"reuse=true\nsource_run_id={RUN_ID}\nlab_run_id=5\n"
    assert rr.main(args) == 0
    assert out.read_text(encoding="utf-8").endswith("reuse=false\nsource_run_id=\nlab_run_id=\n")
    assert "原因甲" in summary.read_text(encoding="utf-8")


def test_required_artifacts_are_exactly_what_the_second_stage_downloads():
    """第二段多下载一个产物而这里没跟上，就会放行一次缺产物的复用。"""
    text = (ROOT / ".github/workflows/release-publish.yml").read_text(encoding="utf-8")
    job = text.split("\n  validate_artifacts:\n")[1].split("\n  github_release:\n")[0]
    named, patterns = set(), set()
    for step in re.split(r"\n      - ", job):
        if "actions/download-artifact@" in step and "inputs.source_run_id" in step:
            named |= set(re.findall(r"(?m)^\s+name: (\S+)$", step))
            patterns |= set(re.findall(r"(?m)^\s+pattern: (\S+)$", step))
    assert patterns == {"desktop-tauri-*", "artifact-manifest-*"}
    for listing in re.findall(r"for name in (.+); do", job):
        named |= set(listing.split())
    assert named == set(rr.REQUIRED_ARTIFACTS)


TAG = "v1.0.3"


def _tag_answers(message: str, *, kind: str = "tag", target: str = SHA) -> dict:
    base = "repos/Tavotto/Tavotto/git"
    return {
        f"{base}/ref/tags/{TAG}": {"object": {"type": kind, "sha": "c" * 40}},
        f"{base}/tags/{'c' * 40}": {"object": {"sha": target}, "message": message},
    }


def test_the_rehearsal_is_read_from_the_tag_annotation(monkeypatch):
    answers = _tag_answers(f"v1.0.3\n\nrehearsal-run: {RUN_ID}\n")
    monkeypatch.setattr(rr, "_gh", answers.__getitem__)
    assert rr.rehearsal_in_tag(TAG, SHA) == str(RUN_ID)


@pytest.mark.parametrize(
    "answers",
    [
        _tag_answers("v1.0.3\n"),
        _tag_answers("rehearsal-run: 1\nrehearsal-run: 2\n"),
        _tag_answers("见 rehearsal-run: 1\n"),
        _tag_answers("rehearsal-run: 1\n", kind="commit"),
        _tag_answers("rehearsal-run: 1\n", target="b" * 40),
        {},
        dict.fromkeys(_tag_answers(""), None),
        dict.fromkeys(_tag_answers(""), []),
    ],
)
def test_a_tag_without_a_clear_rehearsal_means_no(monkeypatch, tmp_path, answers):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(rr, "_gh", answers.__getitem__)
    monkeypatch.setattr(rr, "decide", lambda *a: pytest.fail("没读到 run id 就不该往下判"))
    assert rr.main(["--sha", SHA, "--tag", TAG]) == 0
    assert out.read_text(encoding="utf-8") == "reuse=false\nsource_run_id=\nlab_run_id=\n"


def test_a_hanging_tag_lookup_means_no(monkeypatch, capsys):
    def hang(path):
        raise subprocess.TimeoutExpired("gh", 60)

    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(rr, "_gh", hang)
    assert rr.main(["--sha", SHA, "--tag", TAG]) == 0
    assert "不能复用" in capsys.readouterr().out


def test_an_odd_tag_name_never_reaches_github(monkeypatch):
    monkeypatch.setattr(rr, "_gh", lambda path: pytest.fail(f"不该请求 {path}"))
    with pytest.raises(ValueError):
        rr.rehearsal_in_tag("v1/../../x", SHA)


def test_the_tag_path_judges_the_run_it_names(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(rr, "_gh", _tag_answers(f"rehearsal-run: {RUN_ID}").__getitem__)
    seen = []

    def decide(sha, run_id, now):
        seen.append((sha, run_id))
        return {"reuse": True, "lab_run_id": "5", "problems": []}

    monkeypatch.setattr(rr, "decide", decide)
    assert rr.main(["--sha", SHA, "--tag", TAG]) == 0
    assert seen == [(SHA, str(RUN_ID))]
    assert "可以复用" in capsys.readouterr().out


def _release_jobs() -> dict:
    yaml = pytest.importorskip("yaml")
    text = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["jobs"]


def _report_step(jobs: dict) -> dict:
    (step,) = [s for s in jobs["trust"]["steps"] if "release_reuse.py" in s.get("run", "")]
    return step


def _execute(step: dict, values: dict, tmp_path: Path, command: str):
    """真的执行这一步的 shell；`command` 换成逐行打印参数的假命令。"""
    fake = tmp_path / command
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, **{key: values[value] for key, value in step["env"].items()}}
    env["PATH"] = f"{tmp_path}{os.pathsep}{env['PATH']}"
    env["GITHUB_OUTPUT"] = str(tmp_path / "output")
    env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "summary")
    env["GITHUB_REPOSITORY"] = "Tavotto/Tavotto"
    done = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done


def test_a_failed_check_never_blocks_the_full_path():
    """核对这一步红了也不拦发布：没有输出，「走哪条路」就选完整路径。"""
    step = _report_step(_release_jobs())
    assert step["continue-on-error"] is True
    assert step["if"] == "github.event_name == 'push' || inputs.reuse_run != ''"
    assert step["id"] == "reuse"


def test_exactly_one_of_the_two_paths_runs():
    jobs = _release_jobs()
    full = "needs.trust.outputs.reuse != 'true'"
    # build 另外跳过测试版（ADR 0234）：dispatch_lab 跟着跳过，测试版进不了正式版的资格链
    assert jobs["build"]["if"] == f"{full} && needs.trust.outputs.channel == 'stable'"
    assert jobs["desktop"]["if"] == full
    for name in ("build", "desktop"):
        assert jobs[name]["needs"] == "trust"
    assert jobs["promote"]["if"] == "needs.trust.outputs.reuse == 'true'"
    # 没有条件：靠 needs 里的 build / desktop 被跳过而跳过
    assert "if" not in jobs["dispatch_lab"]
    assert {"build", "desktop"} <= set(jobs["dispatch_lab"]["needs"])
    assert jobs["promote"]["permissions"] == {"actions": "write"}
    assert jobs["trust"]["outputs"]["reuse"] == "${{ steps.route.outputs.reuse }}"


@needs_posix_shell
@pytest.mark.parametrize(
    ("event", "reuse_run", "expected"),
    [
        ("push", "", ["--sha", SHA, "--tag", TAG]),
        ("workflow_dispatch", "7; id", ["--sha", SHA, "--run-id", "7; id"]),
    ],
)
def test_each_trigger_names_the_rehearsal_its_own_way(tmp_path, event, reuse_run, expected):
    step = _report_step(_release_jobs())
    values = {
        "${{ github.token }}": "t",
        "${{ steps.resolve.outputs.sha }}": SHA,
        "${{ steps.resolve.outputs.tag }}": TAG,
        "${{ github.event_name }}": event,
        "${{ inputs.reuse_run }}": reuse_run,
    }
    done = _execute(step, values, tmp_path, "python3")
    assert done.stdout.splitlines() == ["scripts/ci/release_reuse.py", *expected]


@needs_posix_shell
@pytest.mark.parametrize(
    ("enabled", "event", "publish", "reuse", "source", "lab", "expected"),
    [
        ("true", "push", "true", "true", "7", "5", True),
        ("true", "workflow_dispatch", "true", "true", "7", "5", True),
        # 开关没开：只有不发布的手动演练能走
        ("", "workflow_dispatch", "false", "true", "7", "5", True),
        ("", "push", "true", "true", "7", "5", False),
        ("", "workflow_dispatch", "true", "true", "7", "5", False),
        ("false", "push", "true", "true", "7", "5", False),
        # 核不上、核对那一步没跑完、id 不像话：一律完整路径
        ("true", "push", "true", "false", "", "", False),
        ("true", "push", "true", "false", "7", "5", False),
        ("true", "push", "true", "", "", "", False),
        ("true", "push", "true", "true", "", "5", False),
        ("true", "push", "true", "true", "7", "", False),
    ],
)
def test_which_path_is_taken(tmp_path, enabled, event, publish, reuse, source, lab, expected):
    (step,) = [s for s in _release_jobs()["trust"]["steps"] if s.get("id") == "route"]
    assert "if" not in step and "continue-on-error" not in step
    values = {
        "${{ vars.RELEASE_REUSE_ENABLED }}": enabled,
        "${{ github.event_name }}": event,
        "${{ steps.resolve.outputs.publish }}": publish,
        "${{ steps.reuse.outputs.reuse }}": reuse,
        "${{ steps.reuse.outputs.source_run_id }}": source,
        "${{ steps.reuse.outputs.lab_run_id }}": lab,
    }
    _execute(step, values, tmp_path, "unused")
    lines = (tmp_path / "output").read_text(encoding="utf-8").splitlines()
    full = ["reuse=true", f"source_run_id={source}", f"lab_run_id={lab}"]
    assert lines == (full if expected else ["reuse=false"])


@needs_posix_shell
@pytest.mark.parametrize("publish_value", ["true", "false"])
def test_promote_dispatches_the_second_stage_with_the_rehearsal(tmp_path, publish_value):
    yaml = pytest.importorskip("yaml")
    (step,) = _release_jobs()["promote"]["steps"]
    values = {
        "${{ github.token }}": "t",
        "${{ needs.trust.outputs.sha }}": SHA,
        "${{ needs.trust.outputs.reuse_source_run_id }}": "7",
        "${{ needs.trust.outputs.reuse_lab_run_id }}": "5",
        "${{ needs.trust.outputs.publish }}": publish_value,
        "${{ needs.trust.outputs.pypi_target }}": "pypi",
        "${{ inputs.ack_open_blockers }}": "35,83",
    }
    argv = _execute(step, values, tmp_path, "gh").stdout.splitlines()
    head = ["workflow", "run", "release-publish.yml", "-R", "Tavotto/Tavotto", "-r", "main"]
    assert argv[: len(head)] == head
    fields = dict(a.split("=", 1) for a in argv if "=" in a and not a.startswith("已派发"))
    assert fields == {
        "sha": SHA,
        "source_run_id": "7",
        "lab_run_id": "5",
        "publish": publish_value,
        "pypi_target": "pypi",
        "ack_open_blockers": "35,83",
    }
    publish = (ROOT / ".github/workflows/release-publish.yml").read_text(encoding="utf-8")
    trigger = yaml.safe_load(publish)
    # YAML 1.1 把裸的 on 读成 True
    inputs = trigger.get("on", trigger.get(True))["workflow_dispatch"]["inputs"]
    assert set(fields) == set(inputs)
