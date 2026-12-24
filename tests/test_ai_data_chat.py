"""助手面板的「从数据出图」会话（ADR 0236 第 3b 期，`engine/ai_data_chat.py`）。

判据的主语：
* **会话的结局与交接**（`state` / `handoff` 里的表与列）——按用户的话（`hint`）由引擎选列，模型只给话；
* **模型收到的字节**（第一条消息里有列名、没有单元格的值）；
* **磁盘**：项目目录一个字节都不多（会话不写文件，新建只在数据页）；
* **连接**：「不用 AI」/ 没有连接 = 不可用；订阅登录走真的 MCP 回调（假 CLI 进程打真 server），不退到内置循环；
* **HTTP**：真 app 的 `/api/ai/data-chat/*`。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_chat as chat,
    ai_data_prepare_cli as cli_mod,
    ai_data_prepare_session as prep,
    ai_data_propose as P,
    config,
)
from tavotto.engine.agent_runner import loop
from tests.test_ai_data_template import _csv

SCOPE = "proj-1"
SRC = str(Path(__file__).resolve().parents[1] / "src")
#: 只在单元格里出现的值：模型收到的字节里不许有它
CELL_MARK = 7.654321


def rows(name: str):
    out = [["group", "value_mV", "batch"]]
    for gi, g in enumerate(("ctrl", "drugA", "drugB")):
        for k in range(6):
            out.append([g, round(2 + gi * 1.5 + k * 0.3, 3) if k else CELL_MARK, f"{name}{k % 2}"])
    return out


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"enabled": True}})
    chat.SESSIONS.reset_for_tests()
    chat.SESSIONS.background = False
    P.reset_for_tests()  # 同一进程里先跑的用例可能留下候选会话
    yield
    chat.SESSIONS.reset_for_tests()
    P.reset_for_tests()


@pytest.fixture
def proj(tmp_path) -> Path:
    root = tmp_path / "proj"
    for name in ("a.csv", "b.csv"):
        p = root / "data" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_csv(rows(name[0])), encoding="utf-8")
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


class Recording(loop.DemoModel):
    """剧本模型，另外记下每轮收到的第一条消息。"""

    def __init__(self, turns):
        super().__init__({"turns": turns})
        self.first: list[str] = []

    def complete(self, *, history, cancel, **kw):
        if self.i == 0 or not any(m.role == "tool" for m in history):
            self.first.append(history[0].text or "")
        return super().complete(history=history, cancel=cancel, **kw)


PROPOSE_B = {
    "tool_calls": [
        {
            "name": "propose_figures",
            "args": {"table": "data/b.csv", "hint": "compare value_mV across group"},
        }
    ]
}


def start(proj, model, text="比较 b 表里三个药物组的电压", **kw):
    return chat.SESSIONS.start(
        scope=SCOPE, project_root=proj, text=text, folder="data", model=model, **kw
    )


def test_a_request_hands_the_table_and_columns_to_the_data_page(proj):
    before = tree(proj)
    model = Recording([PROPOSE_B])
    job = start(proj, model)
    view = chat.SESSIONS.public(job)
    assert view["state"] == "handoff", view
    h = view["handoff"]
    assert h["file"] == {"path": "data/b.csv", "sheet": None}
    assert h["picks"]["y"] == "value_mV" and h["picks"]["group"] == "group"
    assert h["candidates"] >= 1 and h["recommended"]
    # 交接里只有这三项：确认题（误差 / 设计 / 目的 / 样本编号）不在这里
    assert set(h["picks"]) <= {"x", "y", "group"}
    assert [i["kind"] for i in view["items"]] == ["user", "handoff"]
    # 不写文件；候选会话已放掉（数据页自己再出一次）
    assert tree(proj) == before
    assert not P._SESSIONS


def test_the_model_sees_column_names_but_no_cell_values(proj):
    model = Recording([PROPOSE_B])
    start(proj, model)
    first = model.first[0]
    assert "value_mV" in first and "data/b.csv" in first
    assert str(CELL_MARK) not in first and "drugA" not in first


def test_a_question_waits_for_the_user_and_the_answer_goes_into_the_next_round(proj):
    ask = {
        "tool_calls": [
            {
                "name": "ask_user",
                "args": {"question": "用哪个文件？", "options": ["a.csv", "b.csv"]},
            }
        ]
    }
    job = start(proj, Recording([ask]), text="画一下")
    view = chat.SESSIONS.public(job)
    assert view["state"] == "asking" and view["handoff"] is None
    assert view["items"][-1] == {
        "kind": "ai",
        "text": "用哪个文件？",
        "options": ["a.csv", "b.csv"],
    }

    model = Recording([PROPOSE_B])
    chat.SESSIONS.reply(job.sid, SCOPE, "b.csv", model=model)
    assert chat.SESSIONS.public(job)["state"] == "handoff"
    assert "用哪个文件？" in model.first[0] and "b.csv" in model.first[0]


def test_a_form_question_carries_its_fields(proj):
    """一次问几件事（ADR 0245 第三期）：表单项进对话记录；与 `options` 同给是工具错误，模型可改了再问。"""
    fields = [
        {"label": "文件", "options": ["a.csv", "b.csv"]},
        {"label": "误差", "options": ["SD", "SEM"], "initial": "SEM"},
    ]
    ask = {
        "tool_calls": [{"name": "ask_user", "args": {"question": "先定两件事", "fields": fields}}]
    }
    job = start(proj, Recording([ask]), text="画一下")
    view = chat.SESSIONS.public(job)
    assert view["state"] == "asking"
    assert view["items"][-1] == {
        "kind": "ai",
        "text": "先定两件事",
        "options": [],
        "fields": [
            {"label": "文件", "options": ["a.csv", "b.csv"], "initial": "a.csv"},
            {"label": "误差", "options": ["SD", "SEM"], "initial": "SEM"},
        ],
    }


def test_a_form_question_is_replayed_to_the_model_with_options_and_preselection(proj):
    """用户用普通输入框答表单（「按默认」「都选第二个」）：下一轮首条消息要带着当时的表单。"""
    fields = [
        {"label": "文件", "options": ["a.csv", "b.csv"]},
        {"label": "误差", "options": ["SD", "SEM"], "initial": "SEM"},
    ]
    ask = {
        "tool_calls": [{"name": "ask_user", "args": {"question": "先定两件事", "fields": fields}}]
    }
    job = start(proj, Recording([ask]), text="画一下")
    model = Recording([PROPOSE_B])
    chat.SESSIONS.reply(job.sid, SCOPE, "按默认", model=model)
    first = model.first[0]
    assert "文件: a.csv | b.csv" in first and "误差: SD | SEM [preselected: SEM]" in first
    assert "按默认" in first


def test_text_only_is_an_answer_the_user_can_reply_to(proj):
    job = start(proj, Recording([{"text": "这里没有时间列，没法画随时间的变化。"}]))
    view = chat.SESSIONS.public(job)
    assert view["state"] == "answered"
    assert view["items"][-1]["text"].startswith("这里没有时间列")


def test_a_table_that_cannot_be_drawn_lets_the_model_try_again(proj):
    bad = {"tool_calls": [{"name": "propose_figures", "args": {"table": "data/nope.csv"}}]}
    job = start(
        proj,
        Recording(
            [
                bad,
                {
                    "expect": [{"name": "propose_figures", "summary_contains": "no options"}],
                    **PROPOSE_B,
                },
            ]
        ),
    )
    assert chat.SESSIONS.public(job)["state"] == "handoff"


def test_no_connection_and_the_off_choice_mean_unavailable(proj, monkeypatch):
    monkeypatch.setattr(prep, "pick_connection", lambda: None)
    assert chat.availability() == {
        "available": False,
        "connection": None,
        "reason": "no_connection",
    }
    with pytest.raises(chat.ChatError) as err:
        chat.SESSIONS.start(scope=SCOPE, project_root=proj, text="画图")
    assert err.value.code == "data_chat_no_connection"
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"enabled": False}})
    assert chat.availability()["reason"] == "disabled"


def test_other_projects_cannot_see_a_session(proj):
    job = start(proj, Recording([PROPOSE_B]))
    with pytest.raises(chat.ChatError) as err:
        chat.SESSIONS.get(job.sid, "another-project")
    assert err.value.status == 404


def test_rounds_are_capped(proj, monkeypatch):
    monkeypatch.setattr(chat, "MAX_ROUNDS", 1)
    job = start(proj, Recording([{"text": "hi"}]))
    with pytest.raises(chat.ChatError) as err:
        chat.SESSIONS.reply(job.sid, SCOPE, "again", model=Recording([{"text": "x"}]))
    assert err.value.code == "data_chat_rounds_exhausted"


# --------------------------------------------------------------------------- 订阅登录：假 CLI 经真的 MCP 回调
FAKE_CLI = r"""
import json, os, sys
from tavotto.engine import fixmcp
plan = json.loads(os.environ["PLAN"])
cb = fixmcp.Callback(os.environ["CB_URL"], os.environ["SID"], os.environ[fixmcp.PREPARE_TOKEN_ENV], prepare=True)
results = [{"tools": [t["name"] for t in cb.tools()]}]
for step in plan:
    text, is_error = cb.call(step["name"], step.get("args", {}))
    results.append({"name": step["name"], "is_error": is_error})
open(os.environ["OUT"], "w", encoding="utf-8").write(json.dumps(results))
"""


@pytest.fixture
def served():
    from test_fixmcp import Served

    s = Served()
    yield s
    s.stop()


def test_a_subscription_round_runs_the_chat_tools_through_the_callback(
    proj, tmp_path, monkeypatch, served
):
    cli_mod.reset_for_tests()
    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    out = tmp_path / "cli_out.json"
    seen = SimpleNamespace(launches=[])

    def launcher(conn, *, sid, token, cwd, prompt, mcp_name):
        seen.launches.append({"mcp_name": mcp_name, "prompt": prompt, "cwd": cwd})
        env = {
            **os.environ,
            "PYTHONPATH": SRC,
            "PLAN": json.dumps([PROPOSE_B["tool_calls"][0]]),
            "OUT": str(out),
            "CB_URL": served.url,
            "SID": sid,
            cli_mod.ENV_TOKEN: token,
        }
        return cli_mod.Launch([sys.executable, str(script)], env, cwd, prompt)

    def never_a_model(*_a, **_k):
        raise AssertionError("订阅连接不许退到内置循环")

    conn = {"kind": "cli", "agent": "codex", "model": "gpt-test", "conn_id": "sub:codex"}
    monkeypatch.setattr(chat, "CLI_LAUNCHER", launcher)
    monkeypatch.setattr(prep, "pick_connection", lambda: dict(conn))
    monkeypatch.setattr(prep, "make_model", never_a_model)
    monkeypatch.setattr(cli_mod, "POLL_S", 0.02)
    monkeypatch.setattr(cli_mod, "FINISH_GRACE", 3.0)
    monkeypatch.setattr(cli_mod, "callback_url", lambda: served.url)
    try:
        job = chat.SESSIONS.start(scope=SCOPE, project_root=proj, text="比较各组", folder="data")
    finally:
        cli_mod.reset_for_tests()
    view = chat.SESSIONS.public(job)
    assert view["state"] == "handoff", view
    assert view["connection"] == "cli"
    assert view["handoff"]["file"]["path"] == "data/b.csv"
    got = json.loads(out.read_text(encoding="utf-8"))
    assert got[0]["tools"] == ["inspect_data", "propose_figures", "ask_user"]
    assert got[1] == {"name": "propose_figures", "is_error": False}
    (launch,) = seen.launches
    assert launch["mcp_name"] == chat.CLI_SERVER_NAME
    assert "value_mV" in launch["prompt"] and str(CELL_MARK) not in launch["prompt"]


# --------------------------------------------------------------------------- HTTP
@pytest.fixture
def api(tmp_path, monkeypatch, proj):
    from tavotto import app as m

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(prep, "pick_connection", lambda: {"kind": "key", "conn_id": "k"})
    built = Recording([PROPOSE_B])
    monkeypatch.setattr(prep, "make_model", lambda kind="data_prepare": (built, chat.NO_REDACTION))
    (proj / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    m.open_project(str(proj))
    try:
        yield m.app.test_client()
    finally:
        m.reset_projects()


def test_http_start_poll_and_errors(api):
    r = api.get("/api/ai/data-chat/availability")
    assert r.status_code == 200 and r.get_json()["available"] is True
    r = api.post("/api/ai/data-chat/start", json={"text": "比较各组", "folder": "data"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["state"] == "handoff" and body["connection"] == "key"
    r = api.get(f"/api/ai/data-chat/{body['id']}")
    assert r.get_json()["handoff"]["file"]["path"] == "data/b.csv"
    assert api.get("/api/ai/data-chat/000000000000").status_code == 404
    r = api.post("/api/ai/data-chat/start", json={"text": "  "})
    assert r.status_code == 400 and r.get_json()["code"] == "data_chat_input_invalid"
    # 上限与助手输入框同一个数（前端 MAX_ASSISTANT_INSTRUCTION = 2000）：输入框收得下的都收，多一个字才拒
    assert chat.TEXT_MAX_CHARS == 2000
    r = api.post("/api/ai/data-chat/start", json={"text": "x" * 2001})
    assert r.status_code == 400 and r.get_json()["code"] == "data_chat_input_invalid"


@pytest.mark.parametrize(
    "picks",
    [
        "from_handoff",
        {"y": "value_mV", "x": "none", "group": "batch"},
        {"y": "value_mV", "x": "none", "group": "none"},
    ],
)
def test_handoff_picks_are_answers_the_data_page_propose_accepts(proj, picks):
    """交接的 `picks` 原样当数据页出候选的 `answers`（项目相对表名、不给文件夹，与数据页同一种写法）：认得、出得了画法、列角色就是交过去的那几列。"""
    from tavotto.engine import ai_data_service as svc

    if picks == "from_handoff":
        picks = chat.SESSIONS.public(start(proj, Recording([PROPOSE_B])))["handoff"]["picks"]
    out = svc.propose(
        proj, folder=None, table="data/b.csv", answers=dict(picks), render="lazy", understand=False
    )
    assert out["kind"] == "candidates", out
    roles = out["roles"]
    # 数据页按这几列出画法；再从结果读回 picks 是同一份（多列纵轴的列表写法见下一条）
    assert svc._picks_of(roles) == picks


def test_picks_of_writes_several_y_columns_as_a_list():
    from tavotto.engine import ai_data_service as svc

    assert svc._picks_of({"x": None, "y": ["a", "b"], "group": None}) == {
        "y": ["a", "b"],
        "x": "none",
        "group": "none",
    }
    assert svc._picks_of({"x": "t", "y": ["a"], "group": "g"}) == {"y": "a", "x": "t", "group": "g"}
    assert svc._picks_of({"y": ["a"], "stack": True}) == {}


WIDE = "time_h,ctrl,drugA,drugB,batch\n" + "".join(
    f"{i},{i + 1},{2 * i + 1},{3 * i + 1},{'AB'[i % 2]}\n" for i in range(8)
)


def _propose_cb(proj, args):
    from tavotto.engine import ai_data_service as svc

    (proj / "data" / "w.csv").write_text(WIDE, encoding="utf-8")
    state = svc.AgentState(folder="data")
    reply = svc.agent_hooks(proj, state=state).propose({"table": "data/w.csv", **args})
    return reply, state


def test_the_model_can_name_the_column_roles(proj):
    """P1 改法 6：模型给的 `x` / `y` 与用户在右栏选列同一条路，交接的就是这几列。"""
    reply, state = _propose_cb(proj, {"x": "time_h", "y": ["drugA", "drugB"]})
    assert reply.ok and reply.kind == "handoff", reply
    picks = state.handoff.picks
    assert picks["x"] == "time_h" and picks["y"] == ["drugA", "drugB"], picks


@pytest.mark.parametrize(
    "args",
    [
        {"x": "no_such_column", "y": ["nope"]},  # 不是列名：当没给
        {"y": ["batch"]},  # 文字列当纵轴：列角色规则不收，当没给
    ],
)
def test_unusable_roles_fall_back_to_the_sentence_alone(proj, args):
    plain, plain_state = _propose_cb(proj, {"hint": "plot ctrl over time_h"})
    got, state = _propose_cb(proj, {"hint": "plot ctrl over time_h", **args})
    assert got.ok and got.kind == "handoff", got
    assert state.handoff.picks == plain_state.handoff.picks


@pytest.mark.parametrize("y", [["batch"], ["nope"]])
def test_an_unusable_y_does_not_drop_the_columns_the_sentence_names(proj, y):
    """Codex #2844 P1：那句话点名了两列纵轴，模型另给的 `y` 不能用时，交接的仍是那两列（与只给那句话相同）。"""
    hint = "plot drugA and drugB over time_h"
    plain, plain_state = _propose_cb(proj, {"hint": hint})
    got, state = _propose_cb(proj, {"hint": hint, "y": y})
    assert got.ok and got.kind == "handoff", got
    assert state.handoff.picks == plain_state.handoff.picks
    assert plain_state.handoff.picks["y"] == ["drugA", "drugB"]


def test_an_unusable_y_keeps_the_usable_x(proj):
    _r, state = _propose_cb(proj, {"x": "time_h", "y": ["nope"], "hint": "plot drugA and drugB"})
    assert state.handoff.picks["x"] == "time_h" and state.handoff.picks["y"] == ["drugA", "drugB"]
