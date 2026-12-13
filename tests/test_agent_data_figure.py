"""内置执行器的 `data_figure_chat` 工具集（ADR 0236 §三 / §四）的结构性保证。会话层（交接、问答、订阅、HTTP）在 `test_ai_data_chat.py`。

钉住：工具集里没有写文件 / 新建 / 执行的工具；`propose_figures` 没有 `answers`（模型给不出确认题的答案），模型硬塞的也传不到父进程；
没有 hooks = 零次模型请求；名字不与 v1 的任务名 `data_to_figure` 相撞。"""

from __future__ import annotations

import threading

import pytest

from tavotto.engine import ai_data_task
from tavotto.engine.agent_runner import data_figure_tools as dft, loop, tools


def _hooks(seen: list) -> dft.DataFigureHooks:
    def propose(args):
        seen.append(dict(args))
        return dft.ProposeReply(True, "handoff", "The app now shows the options.")

    return dft.DataFigureHooks(inspect=lambda f: dft.HookReply(True, "{}"), propose=propose)


def _env(tmp_path, hooks=None) -> tools.RunEnvelope:
    return tools.RunEnvelope(
        task_type=dft.TASK_TYPE,
        cwd=tmp_path,
        target="",
        instruction="The user says: compare groups",
        limits=dft.DATA_FIGURE_LIMITS,
        hooks=hooks,
    )


def test_toolset_has_no_writing_creating_or_running_tools(tmp_path):
    ts = tools.TOOLSETS[dft.TASK_TYPE]
    by_name = {t.name: t for t in ts.tools(_env(tmp_path, _hooks([])))}
    assert set(by_name) == {"inspect_data", "propose_figures", "ask_user"}
    assert set(by_name) <= set(tools.TOOL_NAMES)
    assert "answers" not in by_name["propose_figures"].schema["properties"], (
        "模型给不了确认题的答案"
    )
    assert dft.TASK_TYPE != ai_data_task.TASK_TYPE, "不与 v1 的任务名相撞"


def test_answers_the_model_slips_in_never_reach_the_parent(tmp_path):
    seen: list = []
    res = loop.run(
        loop.DemoModel(
            {
                "turns": [
                    {
                        "tool_calls": [
                            {
                                "name": "propose_figures",
                                "args": {"table": "data/a.csv", "answers": {"design": "paired"}},
                            }
                        ]
                    }
                ]
            }
        ),
        tools.TOOLSETS[dft.TASK_TYPE],
        _env(tmp_path, _hooks(seen)),
        lambda e: None,
        threading.Event(),
    )
    assert res.ok, res
    assert seen == [{"table": "data/a.csv"}]


def test_missing_hooks_fail_closed(tmp_path):
    res = loop.run(
        loop.DemoModel({"turns": []}),
        tools.TOOLSETS[dft.TASK_TYPE],
        _env(tmp_path, None),
        lambda e: None,
        threading.Event(),
    )
    assert not res.ok and res.detail == "no_hooks"


def _call(tmp_path, args: dict) -> tuple[list, object]:
    seen: list = []
    res = loop.run(
        loop.DemoModel({"turns": [{"tool_calls": [{"name": "propose_figures", "args": args}]}]}),
        tools.TOOLSETS[dft.TASK_TYPE],
        _env(tmp_path, _hooks(seen)),
        lambda e: None,
        threading.Event(),
    )
    return seen, res


def test_column_roles_reach_the_parent_but_confirmation_answers_do_not(tmp_path):
    """P1 改法 6（ADR 0236 修订 2026-12-13）：模型可以给列角色 `x` / `y` / `group`（逐字列名），确认题的答案仍然一个都传不过去。"""
    schema = {t.name: t for t in tools.TOOLSETS[dft.TASK_TYPE].tools(_env(tmp_path, _hooks([])))}[
        "propose_figures"
    ].schema["properties"]
    assert {"x", "y", "group"} <= set(schema)
    assert not {"design", "unit", "error", "purpose", "answers"} & set(schema)
    seen, res = _call(
        tmp_path,
        {
            "table": "data/a.csv",
            "x": "time_h",
            "y": ["ctrl", "drugA"],
            "group": "batch",
            "design": "paired",
            "unit": "mouse",
        },
    )
    assert res.ok, res
    assert seen == [
        {"table": "data/a.csv", "x": "time_h", "y": ["ctrl", "drugA"], "group": "batch"}
    ]
    seen, _res = _call(tmp_path, {"table": "data/a.csv", "y": "ctrl"})
    assert seen == [{"table": "data/a.csv", "y": ["ctrl"]}]  # 一列也写成列表


@pytest.mark.parametrize(
    "bad",
    [
        {"x": 3},
        {"x": "  "},
        {"group": ["a"]},
        {"y": []},
        {"y": ["a", "a"]},
        {"y": [f"c{i}" for i in range(dft.PROPOSE_Y_MAX + 1)]},
        {"y": [1, 2]},
    ],
)
def test_misshapen_column_roles_are_an_argument_error(tmp_path, bad):
    seen, _res = _call(tmp_path, {"table": "data/a.csv", **bad})
    assert seen == [], "形状不对不调父进程，让模型改"
