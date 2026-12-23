"""真模型试跑 runner（`scripts/eval/harness/hx_agent.py`）的产物绑定与 C 题边界（Codex #2555）：不叫模型、不起 opencode。

* 每次运行有不可变的 `run_id`，产物放 `EVAL_RESULTS/runs/<run_id>/`；结果行记 `run_id` 与 `artifacts`；
* `rescore` 只读**该行自己的**产物，找不到就报错、**不回退**到别的运行（同一题跑两次、或换过结果目录时不会把最新产物套到历史行上）；
* C 题（改参数）这一版明确不支持：`run` 直接拒绝，不再用答案当起点、也不拿原地改的对象去判。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "harness"
sys.path.insert(0, str(EVAL))

pytest.importorskip("numpy")
import hx_agent  # noqa: E402

TASK = "A-s01-single-receptor"


def _log(tokens_in: int) -> str:
    ev = {
        "type": "step_finish",
        "part": {
            "type": "step-finish",
            "tokens": {"input": tokens_in, "output": 7, "reasoning": 0},
        },
    }
    return json.dumps(ev) + "\n"


def _artifacts(results: Path, run_id: str, tokens_in: int) -> None:
    from tavotto.engine import atomicio

    run = results / "runs" / run_id
    store = run / "project" / "tavottofile"
    store.mkdir(parents=True)
    corpus = hx_agent.load_corpus()
    atomicio.write_json(
        store / f"{hx_agent.LAYOUT}.json",
        {
            "schema": 3,
            "project": {"id": "p_t", "name": "t"},
            "canvases": [{**corpus["canvas"], "guides": []}],
            "activeCanvasId": corpus["canvas"]["id"],
            "createdAt": 0,
            "updatedAt": 0,
        },
        indent=1,
    )
    (run / "agent.log").write_text(_log(tokens_in), encoding="utf-8")


def _row(run_id: str, **extra) -> dict:
    return {
        "simulated": False,
        "model": "m",
        "tavotto_commit": "c",
        "prompt_rev": 1,
        "id": TASK,
        "run_id": run_id,
        "artifacts": f"runs/{run_id}",
        **extra,
    }


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(hx_agent, "RESULTS", tmp_path)
    return tmp_path


def test_run_ids_are_unique_per_run_and_count_repetitions_of_the_same_task(results):
    first = hx_agent.new_run_id(TASK)
    (results / "runs" / first).mkdir(parents=True)
    second = hx_agent.new_run_id(TASK)
    assert first != second and first.endswith("-r1") and second.endswith("-r2") and TASK in first
    assert hx_agent.new_run_id("B-s01-single-receptor").endswith("-r1")  # 别的题各自从 1 数


def test_rescore_reads_each_rows_own_artifacts_not_the_latest_run_of_the_task(results):
    _artifacts(results, "20261203T100000-A-s01-single-receptor-r1", 111)
    _artifacts(results, "20261203T110000-A-s01-single-receptor-r2", 222)
    rows = [
        _row("20261203T100000-A-s01-single-receptor-r1"),
        _row("20261203T110000-A-s01-single-receptor-r2"),
    ]
    (results / "Agent.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    assert hx_agent.cmd_rescore(None) == 0
    out = [
        json.loads(x) for x in (results / "Agent.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["tokens_in"] for r in out] == [111, 222]  # 同一题两次运行，各用各的日志
    assert [r["run_id"] for r in out] == [r["run_id"] for r in rows]


def test_rescore_fails_loudly_when_a_rows_artifacts_are_missing_and_does_not_fall_back(results):
    _artifacts(results, "20261203T110000-A-s01-single-receptor-r2", 222)  # 只有「别的运行」的产物在
    rows = [_row("20261203T100000-A-s01-single-receptor-r1")]
    (results / "Agent.jsonl").write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
    before = (results / "Agent.jsonl").read_text(encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        hx_agent.cmd_rescore(None)
    assert "r1" in str(e.value)
    assert (results / "Agent.jsonl").read_text(encoding="utf-8") == before  # 结果文件原样，没被改写


def test_rescore_refuses_a_row_that_has_no_run_id(results):
    row = {k: v for k, v in _row("x").items() if k not in ("run_id", "artifacts")}
    (results / "Agent.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        hx_agent.cmd_rescore(None)


@pytest.mark.skipif(
    not os.environ.get("TAVOTTO_FONTS_DIR"),
    reason="要批准字体目录（TAVOTTO_FONTS_DIR）：文字量宽要",
)
def test_every_c_task_starts_from_the_unedited_drawing_not_from_the_answer(tmp_path):
    """C 题（改参数）的 agent 拿到的起始排版还没改：原样交回必须判没过，而且认得出什么都没写。"""
    corpus = hx_agent.load_corpus()
    tasks = [t for t in corpus["tasks"] if t["type"] == "C"]
    assert tasks
    for t in tasks:
        project, ids = hx_agent.make_project(corpus, t, tmp_path / t["id"])
        start = hx_agent.edit_start(corpus, t, project)
        objects = hx_agent.final_objects(project)
        assert [o["id"] for o in objects] == ids, t["id"]
        got = hx_agent.score_edit(corpus, t, start, objects, 0)
        assert not got["success"] and not got["gate"]["ok"], t["id"]


# ------------------------------------------------------------------ 项目目录隔离（r2 发现：项目在仓库工作树里，agent 顺着路径读了源码）


def _inside(child: Path, parent: Path) -> bool:
    return Path(child).resolve().is_relative_to(Path(parent).resolve())


def test_scratch_project_dir_is_outside_the_tested_tree(monkeypatch, tmp_path):
    p = hx_agent.scratch_project_dir("20261203T100000-A-s01-single-receptor-r1")
    assert not _inside(p, hx_agent.TREE) and not _inside(p, hx_agent.ROOT)
    monkeypatch.setattr(
        hx_agent, "SCRATCH", hx_agent.TREE / "scratch-inside"
    )  # 谁把暂存目录配进仓库，就拒绝
    with pytest.raises(SystemExit):
        hx_agent.scratch_project_dir("x")


def test_permission_denies_everything_outside_the_project_and_all_writes(tmp_path):
    perm = hx_agent.permission_for(tmp_path / "proj")
    for key in ("external_directory", "edit", "bash", "webfetch", "task"):
        assert perm[key] == "deny"
    assert "read" not in perm  # 项目内读写规则不另写：绝对路径放行规则会把项目内的读也拒了（实测）


def test_run_task_runs_in_a_project_outside_the_tree_and_copies_it_into_the_run_artifacts(
    results, monkeypatch
):
    seen = {}

    def fake_run(cwd, prompt, timeout, config, log):
        seen["cwd"], seen["config"] = Path(cwd), json.loads(config)
        (Path(cwd) / "marker.txt").write_text("m", encoding="utf-8")  # 跑的过程中项目里留下点东西
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("", encoding="utf-8")
        return {**hx_agent.parse_events(""), "wall_s": 1, "timed_out": False, "limit_hit": False}

    monkeypatch.setattr(hx_agent, "run_opencode", fake_run)
    corpus = hx_agent.load_corpus()
    task = next(t for t in corpus["tasks"] if t["id"] == TASK)
    rec = hx_agent.run_task(corpus, task, 5, "c")
    assert not _inside(seen["cwd"], hx_agent.TREE)  # agent 的项目 / 工作目录不在仓库里
    assert seen["config"]["permission"]["external_directory"] == "deny"
    art = results / rec["artifacts"]
    assert (art / "project" / "marker.txt").is_file()  # 跑完整个复制进 runs/<run_id>/
    assert (art / "project" / "tavottofile").is_dir() and (art / "agent.log").is_file()
    assert not seen["cwd"].exists()  # 暂存的那份清掉


def _call(tool, args, result=""):
    return {"tool": tool, "args": json.dumps(args), "result": result, "error": False}


def _repo_and_project(tmp_path):
    """仓库与项目目录都从 tmp_path 构造（各平台的绝对路径写法不同，不写死 `/tmp/…`）。"""
    repo = tmp_path / "repo"
    return repo, repo / "results" / "runs" / "r1" / "project"


def test_outside_project_reads_flags_repo_reads_only(tmp_path):
    repo, proj = _repo_and_project(tmp_path)
    traj = [
        _call("tavotto_tavotto_layout_scene", {"project_path": str(proj)}),
        _call("read", {"path": str(proj / "tavottofile" / "排版.json")}),  # 项目内：不算
        _call(
            "grep",
            {"path": "src", "pattern": "x"},
            f"Found 2 matches\n{repo / 'src' / 'tavotto' / 'engine' / 'a.py'}:\n  Line 1: x",
        ),
        _call("read", {"path": str(repo / "scripts" / "eval" / "harness" / "hx_palette.py")}),
        _call("glob", {"pattern": "*.py", "path": str(repo)}),
    ]
    got = hx_agent.outside_project_reads(traj)
    assert [g["tool"] for g in got] == ["grep", "read", "glob"]
    assert hx_agent.outside_project_reads(traj[:2]) == []


def test_denied_reads_do_not_count_as_contamination(tmp_path):
    repo, _ = _repo_and_project(tmp_path)
    proj = tmp_path / "scratch" / "r1" / "project"
    denied = {
        **_call("read", {"path": str(repo / "src" / "a.py")}),
        "error": True,
        "status": "error",
    }
    denied2 = {
        **_call("grep", {"path": str(repo / "src")}),
        "status": "error",
    }  # 只有 status 标了失败
    ok = {**_call("read", {"path": str(repo / "src" / "a.py")}), "status": "completed"}
    base = _call("tavotto_tavotto_layout_scene", {"project_path": str(proj)})
    assert (
        hx_agent.outside_project_reads([base, denied, denied2]) == []
    )  # 被 external_directory 拦下的不算
    assert [h["tool"] for h in hx_agent.outside_project_reads([base, denied, ok])] == ["read"]


@pytest.mark.parametrize(
    ("proj", "inside", "outside"),
    [
        # opencode 日志里的路径写法由运行它的平台决定，审计要在任何平台上都认得（不靠本机的 os.path）
        (
            "D:\\repo\\results\\runs\\r1\\project",
            "d:/REPO/results/runs/r1/project/a.txt",
            "D:\\repo\\src\\a.py",
        ),
        ("/repo/results/runs/r1/project", "/repo/results/runs/r1/project/a.txt", "/repo/src/a.py"),
    ],
)
def test_path_audit_understands_windows_and_posix_paths_on_any_platform(proj, inside, outside):
    base = _call("tavotto_tavotto_layout_scene", {"project_path": proj})
    assert hx_agent.outside_project_reads([base, _call("read", {"path": inside})]) == []
    assert [
        h["tool"] for h in hx_agent.outside_project_reads([base, _call("read", {"path": outside})])
    ] == ["read"]
    listed = _call("grep", {"path": "src"}, f"Found 1 matches\n{outside}:\n  Line 1: x")
    assert [h["tool"] for h in hx_agent.outside_project_reads([base, listed])] == ["grep"]
    cross = _call(
        "read", {"path": "C:\\Windows\\win.ini" if proj.startswith("/") else "/etc/hosts"}
    )
    assert [h["tool"] for h in hx_agent.outside_project_reads([base, cross])] == ["read"]


def test_audit_reads_marks_contaminated_rows_and_rescore_keeps_the_mark(results, tmp_path):
    _artifacts(results, "20261203T100000-A-s01-single-receptor-r1", 111)
    repo, proj = _repo_and_project(tmp_path)
    dirty = _row(
        "20261203T100000-A-s01-single-receptor-r1",
        trajectory=[
            _call("tavotto_tavotto_layout_scene", {"project_path": str(proj)}),
            _call("read", {"path": str(repo / "src" / "tavotto" / "engine" / "mechanism.py")}),
        ],
    )
    (results / "Agent.jsonl").write_text(json.dumps(dirty) + "\n", encoding="utf-8")
    assert hx_agent.cmd_audit_reads(None) == 0
    row = json.loads((results / "Agent.jsonl").read_text(encoding="utf-8"))
    assert (
        row["contaminated"] is True
        and "1" in row["contamination"]
        and "仓库" in row["contamination"]
    )
    assert hx_agent.cmd_rescore(None) == 0  # 重评分不丢标记
    row = json.loads((results / "Agent.jsonl").read_text(encoding="utf-8"))
    assert row["contaminated"] is True


# ------------------------------------------------------------------ 本机绝对路径换占位符（入库前）、读回时还原


def _home_like_paths(monkeypatch, tmp_path):
    tree, scratch = (
        tmp_path / "my work" / "Tavotto-wt-x",
        tmp_path / "scr\\atch",
    )  # 一个有空格、一个有反斜杠（JSON 里会被转义）
    tree.mkdir(parents=True)
    scratch.mkdir(parents=True)
    monkeypatch.setattr(hx_agent, "TREE", tree)
    monkeypatch.setattr(hx_agent, "SCRATCH", scratch)
    return tree, scratch


def test_scrub_replaces_tree_and_scratch_with_placeholders_and_unscrub_restores(
    monkeypatch, tmp_path
):
    tree, scratch = _home_like_paths(monkeypatch, tmp_path)
    row = {
        "args": {"project_path": str(scratch / "_projects" / "r1" / "project")},
        "x": str(tree / "src" / "a.py"),
    }
    raw = json.dumps(row, ensure_ascii=False)
    out = hx_agent.scrub(raw)
    assert str(tmp_path) not in out and "<SCRATCH>" in out and "<TREE>" in out  # 一条本机路径都不剩
    assert json.loads(out)["x"].startswith("<TREE>")
    assert (
        json.loads(hx_agent.unscrub(out)) == row
    )  # 往返：还原成当前机器上的路径（含 JSON 转义过的反斜杠）
    assert hx_agent.scrub(hx_agent.scrub(raw)) == out  # 幂等


def test_unscrub_follows_the_current_machine(monkeypatch, tmp_path):
    _home_like_paths(monkeypatch, tmp_path)
    scrubbed = '{"p": "<TREE>/src/a.py", "q": "<SCRATCH>/_mcp"}'
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(hx_agent, "TREE", other)  # 换一台机器 / 换一个 worktree
    assert json.loads(hx_agent.unscrub(scrubbed))["p"] == str(other) + "/src/a.py"


def test_run_stores_scrubbed_log_and_row_and_rescore_audit_read_them_back(
    results, monkeypatch, tmp_path
):
    tree, scratch = _home_like_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(hx_agent, "RUNS", tmp_path / "runs-tmp")
    proj_seen = {}

    def fake_run(cwd, prompt, timeout, config, log):
        proj_seen["cwd"] = Path(cwd)
        ev = {
            "type": "tool_use",
            "part": {
                "type": "tool",
                "tool": "read",
                "state": {
                    "status": "completed",
                    "input": {"path": str(tree / "src" / "a.py")},
                    "output": "x",
                },
            },
        }
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(ev) + "\n" + _log(5), encoding="utf-8")
        return {
            **hx_agent.parse_events(log.read_text(encoding="utf-8")),
            "wall_s": 1,
            "timed_out": False,
            "limit_hit": False,
        }

    monkeypatch.setattr(hx_agent, "run_opencode", fake_run)
    corpus = hx_agent.load_corpus()
    task = next(t for t in corpus["tasks"] if t["id"] == TASK)
    rec = hx_agent.run_task(corpus, task, 5, "c")
    hx_agent.append(rec)
    stored_log = (results / rec["artifacts"] / "agent.log").read_text(encoding="utf-8")
    stored_row = (results / "Agent.jsonl").read_text(encoding="utf-8")
    for text in (stored_log, stored_row):
        assert str(tmp_path) not in text and str(tmp_path).replace("\\", "\\\\") not in text
    assert "<TREE>" in stored_log
    assert hx_agent.cmd_rescore(None) == 0 and hx_agent.cmd_audit_reads(None) == 0
    again = (results / "Agent.jsonl").read_text(encoding="utf-8")
    assert str(tmp_path) not in again  # 重评分、审计写回时同样换成占位符
    assert json.loads(again)["run_id"] == rec["run_id"]


def _escapes(p: str) -> list[str]:
    once = json.dumps(p)[1:-1]
    return [
        p,
        once,
        json.dumps(once)[1:-1],
    ]  # 原样 / JSON 转义一层 / 转义两层（JSON 里套 JSON 字符串）


def test_backslash_paths_are_scrubbed_from_nested_json_strings_and_restored(
    results, monkeypatch, tmp_path
):
    """Codex #2576 P2：Windows 路径里的反斜杠，在 `trajectory[*].args`（已是 JSON 字符串）再被整行序列化时转义了两层，按文本匹配会漏。"""
    tree, scratch = _home_like_paths(monkeypatch, tmp_path)
    proj = str(scratch / "_projects" / "r1" / "project")
    event = {
        "type": "tool_use",
        "part": {
            "type": "tool",
            "tool": "tavotto_tavotto_layout_scene",
            "state": {
                "status": "completed",
                "input": {"project_path": proj},
                "output": json.dumps({"path": proj, "ok": True}),  # 结果也是 JSON 文本
            },
        },
    }
    traj = hx_agent.parse_events(json.dumps(event) + "\n")["trajectory"]
    assert any(
        e in traj[0]["args"] for e in _escapes(proj)[1:2]
    )  # 这条轨迹的参数里确有一层转义的本机路径
    hx_agent.append({"id": TASK, "run_id": "r", "trajectory": traj})
    stored = (results / "Agent.jsonl").read_text(encoding="utf-8")
    for form in _escapes(proj) + _escapes(str(scratch)):
        assert form not in stored, form  # 文件里找不到原路径，各种转义层数都没有
    assert "<SCRATCH>" in stored
    back = hx_agent.read_rows(results / "Agent.jsonl")[0]["trajectory"][0]
    assert json.loads(back["args"])["project_path"] == proj  # 读回后还原成当前机器的路径
    assert proj in back["result"].replace("\\\\", "\\") or json.dumps(proj)[1:-1] in back["result"]


def test_backslash_paths_are_scrubbed_from_the_event_log_too(monkeypatch, tmp_path):
    _tree, scratch = _home_like_paths(monkeypatch, tmp_path)
    proj = str(scratch / "p")
    inner = json.dumps({"path": proj})  # 事件里的字符串本身是 JSON
    line = json.dumps({"part": {"state": {"output": inner, "input": {"path": proj}}}})
    out = hx_agent.scrub_log(line + "\nnot json " + proj + "\n")
    for form in _escapes(proj):
        assert form not in out, form
    restored = hx_agent.unscrub_log(out)
    assert (
        json.loads(json.loads(restored.splitlines()[0])["part"]["state"]["output"])["path"] == proj
    )
    assert restored.splitlines()[1] == "not json " + proj
