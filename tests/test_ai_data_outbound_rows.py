"""读表时拼进列名、组名的正文内容不随名字发给 AI：外发换中性名，本机照用原名。

判据的主语是实际交给模型的全文：内置 AI 的首次请求、后续对话、工具回执与出错信息（「读懂数据」没开时只有这一路），
以及开了「读懂数据」时的那份摘要。
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_chat as chat,
    ai_data_figure as adf,
    ai_data_propose as prop,
    ai_data_roles as roles,
    ai_data_service as svc,
    config,
)
from tavotto.engine.agent_runner import loop
from tests.test_ai_data_bins import profiles
from tests.test_ai_data_xlsx_layers import book

#: 分箱表正文行首的格子：读法把它们转置成列名
ROW_NAMES = (
    "A before",
    "A after",
    "B before",
    "B after",
    "A % reduction",
    "B % reduction",
    "incremental",
)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(prop, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"enabled": True}})
    chat.SESSIONS.reset_for_tests()
    chat.SESSIONS.background = False
    prop.reset_for_tests()
    yield
    chat.SESSIONS.reset_for_tests()
    prop.reset_for_tests()


@pytest.fixture
def binned(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    path = book(root, profiles(), ["B1:D1", "B9:G9"])
    summary = adf.inspect_data_source(path, "Raw", v2=True)
    assert summary.sections == "intervals" and "Readings 1 · A before" in summary.columns
    return root, path, summary


class _Recorder(loop.DemoModel):
    """记下每一轮交给模型的全部内容：系统提示、对话与工具结果。"""

    def __init__(self, turns, sent):
        super().__init__({"turns": turns})
        self.sent = sent

    def complete(self, **kw):
        self.sent.append(repr({k: v for k, v in kw.items() if k != "cancel"}))
        return super().complete(**kw)


def _call(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


def _leaked(text) -> list[str]:
    return [word for word in ROW_NAMES if word in str(text)]


def test_the_builtin_ai_never_receives_a_body_row_name(binned):
    root, path, _summary = binned
    sent: list[str] = []
    start = [
        _call("inspect_data"),
        _call("ask_user", question="哪张表？", options=["t.xlsx", "其它"]),
    ]
    job = chat.SESSIONS.start(
        scope="s", project_root=root, text="画一下", folder=None, model=_Recorder(start, sent)
    )
    assert chat.SESSIONS.public(job)["state"] == "asking"
    errors = [
        _call("propose_figures", table="missing.xlsx"),
        _call("propose_figures", table=path.name, sheet="Nope"),
        _call("propose_figures", table=path.name, x="Nope", hint="compare"),
    ]
    chat.SESSIONS.reply(job.sid, "s", path.name, model=_Recorder(errors, sent))
    assert chat.SESSIONS.public(job)["state"] == "handoff", chat.SESSIONS.public(job)
    chat.SESSIONS.reply(job.sid, "s", "再看一次", model=_Recorder([_call("inspect_data")], sent))
    # 出备选是交接动作、回执不在当轮回传给模型：另直接取回执
    hooks = svc.agent_hooks(root, state=svc.AgentState())
    receipt = hooks.propose({"table": path.name}).text
    assert "shows these options" in receipt and "row 1" in receipt
    said = "".join(sent)
    assert "row 1" in said and "Earlier in this conversation" in said
    assert "could not read" in said  # 出错回执也在里面
    for text in (said, receipt, hooks.inspect(None).text):
        assert not _leaked(text), text[:900]


def test_the_understanding_request_and_other_agent_replies_use_neutral_names(binned):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    assert not _leaked(request) and "Readings 1 · row 1" in request
    for reply in (
        svc.inspect(root),
        svc.propose(root, folder=None, table=path.name, render="lazy", understand=False),
    ):
        text = json.dumps(reply, ensure_ascii=False)
        assert not _leaked(text) and "row 1" in text, text[:900]


def test_neutral_names_map_back_to_the_same_figure(binned, monkeypatch):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    real = [summary.columns[1], summary.columns[2], summary.columns[3]]
    neutral = [adf.option_aliases(summary).get(c, c) for c in real]
    assert neutral[1:] == ["Readings 1 · row 1", "Readings 1 · row 2"]

    answered = {"columns": [{"name": neutral[1], "role": "measure"}], "picks": {"y": neutral[1:]}}
    monkeypatch.setattr(roles, "_add_usage", lambda *_a: None)
    judged = roles._judge(
        entry,
        summary,
        None,
        call=lambda **_kw: SimpleNamespace(ok=True, value=answered, reason=None, requests=1),
    )[0].shape
    assert judged["picks"]["y"] == real[1:] and judged["columns"][0]["name"] == real[1]

    def drawn(names):
        out = svc._propose_local(
            root,
            folder=None,
            table=path.name,
            render="lazy",
            understand=False,
            answers={"x": names[0], "y": names[1:]},
        )
        assert out["kind"] == "candidates", out
        assert not re.search("· row ", json.dumps(out, ensure_ascii=False))  # 本机全是原名
        return [item["values"] for item in out["items"]]

    assert drawn(neutral) == drawn(real)
    assert drawn(real)[0]["y"] == real[1:]


def test_a_read_that_fails_after_proposing_still_sends_no_row_name(binned, monkeypatch):
    """换名只认出备选时读到的那份：之后再读全都失败，发出去的仍是中性名。"""
    root, path, _summary = binned
    real = svc.ai_data_propose.propose

    def fail(*_a, **_kw):
        raise OSError("gone")

    def once(*args, **kwargs):
        out = real(*args, **kwargs)
        monkeypatch.setattr(adf, "profile_folder", fail)
        monkeypatch.setattr(adf, "inspect_data_source", fail)
        return out

    monkeypatch.setattr(svc.ai_data_propose, "propose", once)
    reply = svc.propose(root, folder=None, table=path.name, render="lazy", understand=False)
    text = json.dumps(reply, ensure_ascii=False)
    assert not _leaked(text) and "row 1" in text, text[:900]
    monkeypatch.undo()
    monkeypatch.setattr(svc.ai_data_propose, "propose", once)
    receipt = svc.agent_hooks(root, state=svc.AgentState()).propose({"table": path.name}).text
    assert not _leaked(receipt) and "row 1" in receipt, receipt


def test_the_panel_shows_real_names_while_the_history_keeps_neutral_ones(binned):
    root, _path, _summary = binned
    real = ["Readings 1 · A before", "Readings 1 · A after"]
    neutral = ["Readings 1 · row 1", "Readings 1 · row 2"]
    sent: list[str] = []
    ask = _call("ask_user", question=f"用 {neutral[0]} 吗？", options=neutral)
    job = chat.SESSIONS.start(
        scope="s",
        project_root=root,
        text="画第 row 1 行",  # 用户自己的话：不改
        folder=None,
        model=_Recorder([_call("inspect_data"), ask], sent),
    )
    items = chat.SESSIONS.public(job)["items"]
    assert items[0]["text"] == "画第 row 1 行"
    assert items[-1]["text"] == f"用 {real[0]} 吗？" and items[-1]["options"] == real
    later: list[str] = []
    chat.SESSIONS.reply(job.sid, "s", real[1], model=_Recorder([ask], later))
    shown = chat.SESSIONS.public(job)["items"]
    assert shown[2] == {"kind": "user", "text": real[1]}
    said = "".join(later)
    assert neutral[1] in said and not _leaked(said), said[:900]


def test_a_neutral_name_that_is_part_of_the_original_is_not_mapped_back():
    names = {("cell", "A (n = 31)", "A"), ("column", "Readings 1 · x", "Readings 1 · row 1")}
    assert adf.shown_names(names) == {"Readings 1 · row 1": "Readings 1 · x"}
