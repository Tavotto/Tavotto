"""Intel 打包补跑（#3112）：只有失联 / 超时才补，真失败不补，补跑通过才替换那一格的结论。

注解与步骤的形状取自 2026-12-18 的真实 run：失联 50242515706，job 超时 50242351019。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

import test_merge_queue_workflows as MQT  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PR = _load("package_rescue")

LOST = (
    "The hosted runner lost communication with the server. Anything in your workflow that "
    "terminates the runner process, starves it for CPU/Memory, or blocks its network access "
    "can cause this error."
)
TIMEOUT = "The job has exceeded the maximum execution time of 25m0s"
CAPACITY = "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."
OTHERS = [
    "package (ubuntu-24.04, 3.13)",
    "package (ubuntu-24.04, 3.14)",
    "package (macos-latest, 3.13)",
    "package (windows-latest, 3.13)",
]
STUCK = [
    {"name": "Run actions/checkout@v5", "status": "completed", "conclusion": "success"},
    {"name": "构建前端进包", "status": "in_progress", "conclusion": None},
    {"name": "打 wheel", "status": "pending", "conclusion": None},
]


def _jobs(conclusion="failure", steps=STUCK, **others):
    legs = [
        {"id": i, "name": n, "conclusion": "success", "steps": []} for i, n in enumerate(OTHERS)
    ]
    for leg in legs:
        leg["conclusion"] = others.get(leg["name"].split("(")[1].split(",")[0], "success")
    return [
        *legs,
        {"id": 99, "name": PR.LEG, "conclusion": conclusion, "steps": steps},
        # 别的 job 的红不归这里判（Gate 自己会看见），也不许混进 package 的判断
        {"id": 7, "name": "package-rescue", "conclusion": None, "steps": []},
        {"id": 8, "name": "frontend", "conclusion": "failure", "steps": []},
    ]


@pytest.mark.parametrize(
    ("jobs", "notes", "want"),
    [
        (_jobs("failure"), [LOST], True),
        (_jobs("cancelled"), [CAPACITY, TIMEOUT], True),
        # 有失败步骤 = 真失败，哪怕机器随后也失联
        (
            _jobs(
                "failure", [{"name": "打 wheel", "status": "completed", "conclusion": "failure"}]
            ),
            [LOST],
            False,
        ),
        (_jobs("cancelled"), ["The operation was canceled."], False),
        (_jobs("failure"), [], False),
        # 别的平台也没过：补 Intel 救不回来
        (_jobs("failure", **{"windows-latest": "failure"}), [LOST], False),
        (_jobs("success", **{"macos-latest": "failure"}), [LOST], False),
        (_jobs("success"), [], False),
    ],
)
def test_only_a_lost_or_timed_out_intel_leg_is_rescued(jobs, notes, want):
    assert PR.verdict(jobs, lambda _id: notes)[0] is want


def test_the_leg_name_is_the_one_github_shows_for_the_matrix_row():
    legs = {
        f"package ({e['os']}, {e['python']})"
        for e in MQT._matrix_include(MQT._job(MQT.CI, "package"))
    }
    assert legs == {PR.LEG, *OTHERS}


def test_the_lost_runner_text_is_the_one_the_nightly_rerun_uses():
    assert PR.DEATHS[0] == _load("rerun_lost_runners").LOST


@pytest.mark.parametrize("broken", ["jobs", "annotations", "short", None])
def test_unreadable_github_means_no_rescue(broken, tmp_path, monkeypatch):
    """取不到任务、取不到注解、任务没列全，都要写出 false 并正常退出（下一步据此取消）。"""
    out = tmp_path / "out"
    for k, v in {
        "GITHUB_OUTPUT": str(out),
        "GITHUB_RUN_ID": "5",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_REPOSITORY": "o/r",
    }.items():
        monkeypatch.setenv(k, v)
    asked = []

    def get(path):
        asked.append(path)
        if "/annotations" in path:
            if broken == "annotations":
                raise OSError("502")
            assert "/check-runs/99/" in path
            return [{"message": LOST}]
        if broken == "jobs":
            raise OSError("502")
        jobs = _jobs() if path.endswith("page=1") else []
        return {"total_count": len(_jobs()) + (broken == "short"), "jobs": jobs}

    assert PR.main(get) == 0
    assert out.read_text(encoding="utf-8") == f"intel_only={'false' if broken else 'true'}\n"
    assert asked[0].startswith("/actions/runs/5/attempts/2/jobs?")


RESCUE_OK = {"result": "success", "outputs": {"intel_only": "true"}}


@pytest.mark.parametrize(
    ("package", "rescue", "retry", "other", "want"),
    [
        ("failure", RESCUE_OK, "success", "success", "success"),
        ("cancelled", RESCUE_OK, "success", "success", "success"),
        # 补跑没过 / 没跑 / 被取消：原来的红照样红
        ("failure", RESCUE_OK, "failure", "success", "failure"),
        ("failure", RESCUE_OK, "skipped", "success", "failure"),
        ("cancelled", RESCUE_OK, "cancelled", "success", "failure"),
        # 判定没说能补，补跑的绿也不算数
        (
            "failure",
            {"result": "success", "outputs": {"intel_only": "false"}},
            "success",
            "success",
            "failure",
        ),
        (
            "failure",
            {"result": "failure", "outputs": {"intel_only": "true"}},
            "success",
            "success",
            "failure",
        ),
        # 别的重型 job 红：补跑救不了
        ("failure", RESCUE_OK, "success", "failure", "failure"),
        ("success", {"result": "skipped", "outputs": {}}, "skipped", "success", "success"),
    ],
)
def test_the_gate_accepts_only_a_proven_retry(package, rescue, retry, other, want, tmp_path):
    """跑 ci.yml 里「聚合判定」那一步的原文 + 真实判定器。"""
    h = MQT.TestPullRequestEventTypes()
    results = {**h._heavy_results(True), "package": package, "macos-app-smoke": other}
    extra = {"package-rescue": rescue, "package-retry": {"result": retry, "outputs": {}}}
    verdict = h._gate_verdict(h._merge_group(), results, tmp_path, extra_needs=extra)
    assert verdict["status"] == want, verdict


def test_a_pull_request_never_uses_a_retry(tmp_path):
    h = MQT.TestPullRequestEventTypes()
    results = {**h._heavy_results(True), "package": "failure"}
    extra = {"package-rescue": RESCUE_OK, "package-retry": {"result": "success", "outputs": {}}}
    github = h._pr("synchronize", ("full-ci",))
    assert h._gate_verdict(github, results, tmp_path, extra_needs=extra)["status"] == "failure"
