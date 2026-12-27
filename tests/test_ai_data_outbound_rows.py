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
    assert "shows these options" in receipt and "处理 1" in receipt
    said = "".join(sent)
    assert "处理 1" in said and "Earlier in this conversation" in said
    assert "could not read" in said  # 出错回执也在里面
    for text in (said, receipt, hooks.inspect(None).text):
        assert not _leaked(text), text[:900]


def test_the_understanding_request_and_other_agent_replies_use_neutral_names(binned):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    assert not _leaked(request) and "Readings 1 · 处理 1" in request
    for reply in (
        svc.inspect(root),
        svc.propose(root, folder=None, table=path.name, render="lazy", understand=False),
    ):
        text = json.dumps(reply, ensure_ascii=False)
        assert not _leaked(text) and "处理 1" in text, text[:900]


def test_neutral_names_map_back_to_the_same_figure(binned, monkeypatch):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    real = [summary.columns[1], summary.columns[2], summary.columns[3]]
    neutral = [adf.option_aliases(summary).get(c, c) for c in real]
    assert neutral[1:] == ["Readings 1 · 处理 1", "Readings 1 · 处理 2"]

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
        assert not re.search("处理", json.dumps(out, ensure_ascii=False))  # 本机全是原名
        return [item["values"] for item in out["items"]]

    assert drawn(neutral) == drawn(real)
    assert drawn(real)[0]["y"] == real[1:]
