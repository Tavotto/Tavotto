"""内置改图助手的 `report_journal_issue`（ADR 0248 §三）：只请界面开一个带草稿的反馈窗。

判据的主语：「没发」= `contactsend.start` 与出站唯一入口 `diagsend._send` 的调用次数；
「开了什么」= 发给界面的事件与它带的数据——只有期刊头与正文，没有任何诊断信息 / 附件的位置。
界面收到后默认不勾诊断信息，由 `web/src/lib/assistantJournalTip.test.ts` 看护。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import contactsend, diagsend, journalremote, journals
from tavotto.engine.agenttools import builtin_groups, ondemand as od  # noqa: F401

VECTORS = json.loads((Path(__file__).parent / "golden" / "journal_vectors.json").read_text("utf-8"))
URL = "https://example.invalid/author-guide"


class _Cached:
    def __init__(self, catalog):
        self.catalog = catalog
        self.rev = catalog["catalog_rev"]


@pytest.fixture
def outbound(monkeypatch):
    monkeypatch.delenv(contactsend.ENV_HARD_OFF, raising=False)
    # `TAVOTTO_NO_JOURNAL_SYNC` 保持 conftest 设的值：只让「工具列不列」的判据当作开着
    monkeypatch.setattr(journalremote, "disabled", lambda: False)
    catalog = copy.deepcopy(VECTORS["catalog"])
    # 开关开着时列期刊会先同步索引：这里不许联网（同步与出站唯一入口都换掉）
    monkeypatch.setattr(journalremote, "sync", lambda **_: {})
    monkeypatch.setattr(journalremote, "_request", lambda *a, **k: pytest.fail("联网了"))
    monkeypatch.setattr(journals, "JOURNAL_CATALOG_AGENTS", True)
    monkeypatch.setattr(journalremote, "load_cached", lambda: _Cached(catalog))
    calls: list = []
    monkeypatch.setattr(contactsend, "start", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(diagsend, "_send", lambda *a, **k: calls.append(a))
    return calls


class Agent:
    def __init__(self, *, cancelled=False):
        self.opened: list = []
        ctx = od.Context(cancelled=lambda: cancelled)
        ctx.ui = lambda event, data: self.opened.append((event, data))
        self.session = od.Session("figure_edit", context=ctx)
        assert self.send("more_tools", "load", {"group": "journal"})["ok"]

    def send(self, name, mode, args):
        msg = {"type": "tool_request", "id": "r1", "name": name, "mode": mode, "args": args}
        return od.handle(self.session, msg)[0]

    def report(self, **args):
        return self.send("report_journal_issue", "call", args)


@pytest.mark.parametrize(
    "args",
    [
        {
            "type": "wrong",
            "journal_id": "fx-alpha",
            "rule_key": "min_raster_dpi",
            "issue": "wrong_value",
            "url": URL,
            "body": "300 dpi is enough",
        },
        {"type": "missing", "query": "Journal of Examples"},
        {"type": "editor", "journal_id": "fx-alpha", "body": "Use 8 pt."},
    ],
)
def test_reporting_only_opens_the_window_with_a_draft(outbound, args):
    agent = Agent()
    reply = agent.report(**args)
    assert reply["ok"], reply
    assert json.loads(reply["content"])["status"] == "draft_opened"
    ((event, data),) = agent.opened
    assert event == "ai.journal_tip" and set(data) == {"journal", "body"}
    assert data["journal"]["type"] == args["type"] and data["body"] == args.get("body", "")
    assert outbound == []


@pytest.mark.parametrize(
    ("args", "cancelled", "code"),
    [
        ({"type": "missing", "query": "q"}, True, "cancelled"),
        ({"type": "editor", "journal_id": "fx-alpha"}, False, "bad_arguments"),
        ({"type": "editor", "journal_id": "nope", "body": "x"}, False, "journal_unknown"),
        (
            {"type": "wrong", "journal_id": "fx-alpha", "rule_key": "nope"},
            False,
            "journal_rule_unknown",
        ),
        ({"type": "missing", "url": "http://example.invalid/"}, False, "bad_arguments"),
    ],
)
def test_a_refused_report_opens_and_sends_nothing(outbound, args, cancelled, code):
    agent = Agent(cancelled=cancelled)
    reply = agent.report(**args)
    assert not reply["ok"] and reply["code"] == code, reply
    assert agent.opened == [] and outbound == []
