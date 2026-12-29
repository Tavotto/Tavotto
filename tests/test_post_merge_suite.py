"""合入后全套检查的 workflow：镜像与 ci.yml 不漂移、覆盖面、macOS 占用、权限与触发。

覆盖面那组**不用生成器自己的解析**：两份 workflow 各用 PyYAML 读一遍再对拍，生成器写错了这里照样红。
"""

from __future__ import annotations

import itertools
import json
import re
import sys
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"
if not (WF / "post-merge-suite.yml").is_file():  # sdist 不带 .github
    pytest.skip("没有 .github", allow_module_level=True)
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import post_merge_suite as G  # noqa: E402
import post_merge_verdict as V  # noqa: E402


def _load(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


CI = _load("ci.yml")["jobs"]
SUITE_DOC = _load("post-merge-suite.yml")
SUITE = SUITE_DOC["jobs"]
JUDGE = _load("post-merge-judge.yml")["jobs"]
MIRRORED = {k: v for k, v in SUITE.items() if k != "plan"}
MANIFEST = json.loads(
    (ROOT / ".github" / "post-merge-suite.expected.json").read_text(encoding="utf-8")
)


def _source_of(job_id: str) -> str:
    return "backend-platforms" if job_id == G.MACOS_BACKEND_ID else job_id


def _cells(job: dict, event: str = "merge_group") -> list[tuple]:
    """matrix 展开；exclude 里的事件表达式按 ``event`` 求值。"""
    matrix = (job.get("strategy") or {}).get("matrix")
    if not matrix:
        return [()]
    if "include" in matrix:
        return [tuple(sorted(row.items())) for row in matrix["include"]]
    axes = {k: v for k, v in matrix.items() if k != "exclude"}
    rules = []
    for rule in matrix.get("exclude", []):
        values = {
            k: (("macos-latest" if event == "pull_request" else "none") if "${{" in str(v) else v)
            for k, v in rule.items()
        }
        rules.append(values)
    out = []
    for combo in itertools.product(*axes.values()):
        cell = dict(zip(axes, combo, strict=True))
        if not any(all(cell.get(k) == v for k, v in r.items()) for r in rules):
            out.append(tuple(sorted(cell.items())))
    return out


def test_generated_files_are_current():
    assert G.main(["--check"]) == 0, "跑 python scripts/ci/post_merge_suite.py --write"


def test_every_ci_job_is_mirrored_or_excused():
    assert set(G.SELECTED) | set(G.EXCUSED) == set(CI)
    assert not set(G.SELECTED) & set(G.EXCUSED)


def test_every_job_the_gates_require_runs_after_merge():
    """合并组今天靠两个 Gate 拦下的东西，合入后一样不少（分类 / 补跑类除外）。"""
    required = set(CI["ci-fast-gate"]["needs"]) | set(CI["ci-integration-gate"]["needs"])
    assert required - set(G.EXCUSED) == set(G.SELECTED)
    assert set(G.SELECTED) == {_source_of(j) for j in MIRRORED}


@pytest.mark.parametrize("job_id", G.SELECTED)
def test_matrix_cells_equal_what_the_merge_group_runs(job_id):
    mine = [c for j, job in MIRRORED.items() if _source_of(j) == job_id for c in _cells(job)]
    theirs = _cells(CI[job_id])
    if job_id == "backend-platforms":
        # 合并组的 macOS 只跑一部分文件、片数更少；这里是全集，片数单独定。Windows 两边相同。
        mac = [c for c in mine if dict(c)["os"] == "macos-latest"]
        assert [dict(c)["shard"] for c in mac] == list(range(1, G.MACOS_FULL_SHARDS + 1))
        mine = [c for c in mine if c not in mac]
        theirs = [c for c in theirs if dict(c)["os"] != "macos-latest"]
    assert sorted(mine) == sorted(theirs)
    assert len(mine) == len(set(mine))


def _normal_step(step: dict) -> dict:
    step = dict(step)
    if "uses" in step:
        step["uses"] = step["uses"].split("@")[0]
    if step.get("uses") == "actions/upload-artifact":
        step["with"] = {k: v for k, v in step["with"].items() if k != "overwrite"}
    env = step.get("env")
    if env and "BASE_SHA" in env and "LABELS" in env:
        step["env"] = {**env, "BASE_SHA": "*", "LABELS": "*"}
    return step


def _full_macos(step: dict) -> dict:
    """合并组的 pytest 命令 → 全集该有的样子：去掉名单、macOS 片数换回全集的。"""
    run, deferred = re.subn(r" \$\{\{ [^}]*--defer-files=[^}]* \}\}", "", step["run"])
    run, counts = re.subn(
        r"(matrix\.os == 'macos-latest' && )\d+( \|\|)", rf"\g<1>{G.MACOS_FULL_SHARDS}\g<2>", run
    )
    assert (deferred, counts) == (1, 1)
    return {**step, "run": run}


@pytest.mark.parametrize("job_id", sorted(MIRRORED))
def test_steps_are_the_ci_steps(job_id):
    source = [s for s in CI[_source_of(job_id)]["steps"] if "快速失败" not in s.get("name", "")]
    if _source_of(job_id) == "backend-platforms":
        source = [_full_macos(s) if s.get("name") == "pytest" else s for s in source]
    mine = MIRRORED[job_id]
    assert [_normal_step(s) for s in mine["steps"]] == [_normal_step(s) for s in source]
    for key in ("runs-on", "timeout-minutes", "env", "defaults", "name"):
        assert mine.get(key) == CI[_source_of(job_id)].get(key), key


@pytest.mark.parametrize("job_id", sorted(MIRRORED))
def test_mirrored_job_runs_only_on_main_when_planned(job_id):
    job = MIRRORED[job_id]
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "needs.plan.outputs.run == 'true'" in job["if"]
    assert "plan" in job["needs"]
    assert "write" not in json.dumps(job.get("permissions", {}))
    for step in job["steps"]:
        if step.get("uses", "").startswith("actions/upload-artifact"):
            assert step["with"]["overwrite"] is True, "重跑失败 job 时同名产物会 409"


def _peak_macos(jobs: dict) -> int:
    """needs 图上能同时跑的 job 里，macOS 占用之和的最大值。"""

    def ancestors(j: str) -> set[str]:
        needs = jobs[j].get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        return set(needs).union(*(ancestors(n) for n in needs)) if needs else set()

    load = {}
    for name, job in jobs.items():
        cells = _cells(job)
        mac = sum(
            1
            for c in cells
            if "macos"
            in str(dict(c).get("os") if "matrix.os" in str(job["runs-on"]) else job["runs-on"])
        )
        if mac:
            load[name] = min(mac, (job.get("strategy") or {}).get("max-parallel", mac))
    peak = 0
    for size in range(1, len(load) + 1):
        for group in itertools.combinations(load, size):
            if all(a not in ancestors(b) for a, b in itertools.permutations(group, 2)):
                peak = max(peak, sum(load[g] for g in group))
    return peak


def test_the_suite_never_holds_more_than_the_macos_budget():
    assert _peak_macos(SUITE) <= G.MACOS_BUDGET == 5
    assert G.MACOS_OTHER_JOBS and set(G.MACOS_OTHER_JOBS) <= set(SUITE[G.MACOS_BACKEND_ID]["needs"])
    assert "!cancelled()" in SUITE[G.MACOS_BACKEND_ID]["if"], "前面的腿红了，macOS 后端也要跑"


def test_manifest_counts_match_the_workflow():
    for entry in MANIFEST["jobs"]:
        assert entry["cells"] == len(_cells(SUITE[entry["id"]]))
    assert {e["id"] for e in MANIFEST["jobs"]} == set(MIRRORED)


def test_triggers_and_concurrency():
    on = SUITE_DOC[True]  # YAML 1.1 把 `on` 读成 True
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert SUITE_DOC["concurrency"] == {"group": "post-merge-suite", "cancel-in-progress": False}
    assert SUITE_DOC["permissions"] == {"contents": "read"}
    assert set(_load("post-merge-judge.yml")[True]) == {"schedule", "workflow_dispatch"}


def test_plan_skip_marker_matches_the_judge():
    names = [s.get("name") for s in SUITE["plan"]["steps"]]
    assert V.SKIP_MARKER_STEP in names
    assert SUITE["plan"]["name"] == V.PLAN_JOB


def test_judge_permissions_are_split():
    assert JUDGE["judge"]["permissions"] == {
        "contents": "read",
        "actions": "write",
        "statuses": "write",
        "issues": "write",
    }
    bisect = [JUDGE[f"bisect-{name}"] for name in ("linux", "macos", "windows")]
    for job in bisect:  # 这些 job 执行历史提交的代码
        assert job["permissions"] == {"contents": "read"}
        assert "GH_TOKEN" not in json.dumps(job)
    assert JUDGE["report"]["permissions"] == {"contents": "read", "issues": "write"}
    for job in JUDGE.values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), "值一律经 env 进脚本，不内插"
    assert JUDGE["judge"]["if"] == "github.ref == 'refs/heads/main'"


@pytest.mark.parametrize("name", ["post-merge-suite.yml", "post-merge-judge.yml"])
def test_actions_are_pinned_to_shas_the_repo_already_uses(name):
    others = "\n".join(
        p.read_text(encoding="utf-8")
        for p in WF.glob("*.yml")
        if not p.name.startswith("post-merge-")
    )
    text = (WF / name).read_text(encoding="utf-8")
    uses = re.findall(r"(?m)^\s*(?:- )?uses: (\S+)", text)
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), ref
        # actions/cache 别处只写浮动标签，唯一出处是生成器的表（v5.1.0）
        cache = f"actions/cache@{G.ACTION_PINS['actions/cache@v5']}"
        assert ref in others or ref == cache, f"{ref}：仓库别处没用过这个 SHA"


def test_an_unknown_event_reference_is_not_silently_carried_over():
    mirrored = G.mirror(G.split_jobs((WF / "ci.yml").read_text(encoding="utf-8")))
    found = G.leftover_event_refs(mirrored)
    assert set(found) <= set(G.ALLOWED_EVENT_REFS), set(found) - set(G.ALLOWED_EVENT_REFS)
    for ref, jobs in found.items():
        assert jobs <= G.ALLOWED_EVENT_REFS[ref]


def test_comment_stripping_leaves_block_scalars_alone():
    block = [
        "  job:",
        "    # 去掉",
        "    steps:",
        "      - run: |",
        "          # 留着",
        "",
        "          echo",
        "      # 去掉",
        "      - run: >-",
        "          a",
    ]
    out = G._strip_comments("job", block)
    assert "          # 留着" in out
    assert not any("去掉" in line for line in out)
