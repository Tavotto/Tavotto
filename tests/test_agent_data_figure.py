"""内置执行器的 `data_to_figure` 工具集（ADR 0236 §三 / §四）：剧本模型（`loop.DemoModel`）+ 真引擎服务。

钉住三件事：确认题的答案只来自界面（模型给的 `answers` 一律无效）；出了备选 / 问题都结束这一轮；`create_figure` 只认用户点过的备选。"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_propose as P,
    ai_data_service as svc,
    ai_data_task,
    ai_figure_edit,
    ai_history,
    ai_tasks,
    config,
    pool as engine_pool,
)
from tavotto.engine.agent_runner import data_figure_tools as dft, loop, tools
from tests.test_ai_data_template import _csv

try:
    _HAS_WORKER = engine_pool.find_worker_python() is not None
except engine_pool.WorkerError:
    _HAS_WORKER = False
needs_worker = pytest.mark.skipif(not _HAS_WORKER, reason="没有带科学栈的解释器")


def simple_rows():
    rows = [["group", "value_mV"]]
    for gi, g in enumerate(("ctrl", "drugA", "drugB")):
        for k in range(6):
            rows.append([g, round(2 + gi * 1.5 + k * 0.3 + (k % 3) * 0.1, 3)])
    return rows


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(ai_figure_edit, "CANDIDATE_DIR", tmp_path / "cand")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"enabled": True}})
    yield
    P.reset_for_tests()
    ai_tasks.unregister(ai_data_task.V2_TASK_TYPE)


def _project(tmp_path: Path, names=("a.csv",)) -> Path:
    proj = tmp_path / "proj"
    for name in names:
        p = proj / "data" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_csv(simple_rows()), encoding="utf-8")
    return proj


def _commit_hooks(proj: Path) -> svc.CommitHooks:
    def render(script_rel):
        def after(sha):
            from tavotto.engine import registry

            stems = registry.open_registry(str(proj)).stems_of(script_rel)
            worker = engine_pool.one_shot(script_rel, str(proj), "main")
            try:
                return svc.build_manifests(worker, list(stems), sha)
            finally:
                engine_pool.discard(worker)

        return after

    return svc.CommitHooks(refresh=lambda script: {"status": "ok"}, render=render)


class Recorder:
    """把父进程回调包一层，记下模型实际传给出备选的参数。"""

    def __init__(self, hooks: dft.DataFigureHooks):
        self.inner, self.propose_args = hooks, []
        self.hooks = dft.DataFigureHooks(
            inspect=hooks.inspect, propose=self._propose, create=hooks.create
        )

    def _propose(self, args):
        self.propose_args.append(dict(args))
        return self.inner.propose(args)


def _run(proj: Path, state: svc.AgentState, turns: list[dict], instruction="画一下这些数据"):
    rec = Recorder(
        svc.agent_hooks(proj, project_id="p", commit_hooks=_commit_hooks(proj), state=state)
    )
    env = tools.RunEnvelope(
        task_type=dft.TASK_TYPE,
        cwd=proj,
        target="data",
        instruction=instruction,
        limits=dft.DATA_FIGURE_LIMITS,
        hooks=rec.hooks,
    )
    events: list[dict] = []
    res = loop.run(
        loop.DemoModel({"turns": turns}),
        tools.TOOLSETS[dft.TASK_TYPE],
        env,
        events.append,
        threading.Event(),
    )
    return res, rec, events


def test_toolset_registers_and_has_no_file_writing_tools(tmp_path):
    env = tools.RunEnvelope(
        task_type=dft.TASK_TYPE,
        cwd=tmp_path,
        target="",
        instruction="x",
        hooks=dft.DataFigureHooks(
            inspect=lambda f: None, propose=lambda a: None, create=lambda i: None
        ),
    )
    names = {t.name for t in tools.TOOLSETS[dft.TASK_TYPE].tools(env)}
    assert names == {"inspect_data", "propose_figures", "create_figure", "ask_user"}
    assert names <= set(tools.TOOL_NAMES)
    propose = next(
        t for t in tools.TOOLSETS[dft.TASK_TYPE].tools(env) if t.name == "propose_figures"
    )
    assert "answers" not in propose.schema["properties"], "模型给不了确认题的答案"


def test_missing_hooks_fail_closed(tmp_path):
    env = tools.RunEnvelope(task_type=dft.TASK_TYPE, cwd=tmp_path, target="", instruction="x")
    res = loop.run(
        loop.DemoModel({"turns": []}),
        tools.TOOLSETS[dft.TASK_TYPE],
        env,
        lambda e: None,
        threading.Event(),
    )
    assert not res.ok and res.detail == "no_hooks"


@needs_worker
def test_ask_round_then_user_answer_then_pick_then_create(tmp_path):
    proj = _project(tmp_path, ("a.csv", "b.csv"))
    state = svc.AgentState(folder="data")
    # 第 1 轮：模型看数据、出备选——两张表，Tavotto 要用户选表：这一轮结束在「问」
    res, rec, _ = _run(
        proj,
        state,
        [
            {"tool_calls": [{"name": "inspect_data", "args": {}}]},
            {
                "expect": [{"name": "inspect_data", "is_error": False}],
                # 模型试图替用户答：多塞的 answers 被丢掉
                "tool_calls": [
                    {"name": "propose_figures", "args": {"answers": {"table": "a.csv"}}}
                ],
            },
        ],
    )
    assert res.ok, res
    assert rec.hooks and "answers" not in rec.propose_args[0]
    assert state.last["kind"] == "ask" and state.last["question_code"] == "pick_table"
    assert state.answers == {}

    # 界面：用户点了 b.csv
    opt = next(o for o in state.last["options"] if o["answer"].get("table") == "b.csv")
    state.user_answered(opt["answer"])

    # 第 2 轮：重出备选——用的是用户的回答；出了备选就结束这一轮
    res, _, _ = _run(
        proj, state, [{"tool_calls": [{"name": "propose_figures", "args": {}}]}], "用户选好了表"
    )
    assert res.ok and state.last["kind"] == "candidates"
    assert {i["values"]["table"] for i in state.last["items"]} == {"b.csv"}
    first = state.last["items"][0]["id"]

    # 第 3 轮：用户还没点，模型抢先新建 → 被拒，什么都没写
    res, _, _ = _run(
        proj,
        state,
        [
            {"tool_calls": [{"name": "create_figure", "args": {"id": first}}]},
            {
                "expect": [{"name": "create_figure", "is_error": True}],
                "text": "请先在界面上选一个。",
            },
        ],
    )
    assert not (proj / "data" / "tavotto_figures").exists()

    # 界面：用户点了第一个；第 4 轮新建
    assert state.user_picked(first)
    res, _, _ = _run(
        proj, state, [{"tool_calls": [{"name": "create_figure", "args": {"id": first}}]}]
    )
    assert res.ok, res
    assert state.created and (proj / state.created["script"]).is_file()
    assert state.created["data_check"] in ("verified", "unverifiable")


def test_user_picked_only_accepts_ids_from_the_latest_batch():
    state = svc.AgentState()
    state.last = {"kind": "candidates", "items": [{"id": "c1"}]}
    assert not state.user_picked("c9")
    assert state.user_picked("c1") and state.picked == "c1"
