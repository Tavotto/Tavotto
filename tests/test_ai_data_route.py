"""助手输入框「这句话去哪」的模型判断（ADR 0236 §三，`engine/ai_data_route.py`）。

判据的主语：
* **判成了**：回模型给的 `edit` / `data`，`via=model`；
* **判不成**（没有连接、调用失败、回复不合格、内部异常）：回调用方给的规则结果 `fallback`，`via=rule`，从不报错；
* **模型收到的字节**：这句话、点到的文件名、脚本文件名与它读的数据路径、等回答的那句问题——没有单元格的值、没有脚本正文；
* **HTTP**：真 app 的 `POST /api/ai/data-chat/route`。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import ai_data_route as route, ai_structured
from tests import test_ai_data_chat as _chat

# 与会话测试同一套隔离与项目（`_isolated` 自动生效）
_isolated = _chat._isolated
api = _chat.api
proj = _chat.proj
CELL_MARK = _chat.CELL_MARK

SCRIPT = """\
import pandas as pd
import matplotlib.pyplot as plt

SECRET_TOKEN = "never-sent"
df = pd.read_csv("data/a.csv")
plt.plot(df["value_mV"])
"""


def _args(**kw) -> dict:
    base = {
        "text": "改成读 data/b.csv",
        "files": ["data/b.csv"],
        "script": "fig.py",
        "question": None,
        "target": "figure",
        "fallback": "data",
    }
    base.update(kw)
    return base


class Recorder:
    def __init__(self, result: ai_structured.StructuredResult):
        self.result = result
        self.calls: list[dict] = []

    def __call__(self, **kw):
        self.calls.append(kw)
        return self.result


def _ok(route_: str) -> ai_structured.StructuredResult:
    return ai_structured.StructuredResult(True, value={"route": route_})


@pytest.fixture
def with_script(proj: Path) -> Path:
    (proj / "fig.py").write_text(SCRIPT, encoding="utf-8")
    return proj


@pytest.mark.parametrize("answer", ["edit", "data"])
def test_model_verdict_is_used(with_script, answer):
    call = Recorder(_ok(answer))
    v = route.judge(with_script, _args(), call=call, conn_resolver=lambda: {"kind": "key"})
    assert (v.route, v.via, v.reason) == (answer, "model", "")
    kw = call.calls[0]
    assert kw["kind"] == "data_roles" and kw["effort"] == "low"
    assert "schema" not in kw, "订阅 CLI 上严格 schema 未实测：闭集只靠 validate"
    assert kw["validate"] is route.validate
    assert kw["limits"] is route.LIMITS


def test_model_receives_names_only_never_cells_or_script_body(with_script):
    call = Recorder(_ok("edit"))
    route.judge(
        with_script,
        _args(question="你想比较哪个文件？"),
        call=call,
        conn_resolver=lambda: {"kind": "key"},
    )
    sent = call.calls[0]["system"] + call.calls[0]["user"]
    user = call.calls[0]["user"]
    assert "改成读 data/b.csv" in user
    assert "It reads: data/a.csv" in user, "当前图读的数据路径要给模型（「改成读」才判得准）"
    assert "Data files named in the message: data/b.csv" in user
    assert "你想比较哪个文件？" in user
    assert "fig.py" in user
    assert str(CELL_MARK) not in sent and "value_mV" not in sent, "没有单元格、没有列名"
    assert "never-sent" not in sent and "read_csv" not in sent, "没有脚本正文"


def test_cli_connection_gets_the_longer_budget(with_script):
    call = Recorder(_ok("data"))
    route.judge(
        with_script, _args(), call=call, conn_resolver=lambda: {"kind": "cli", "agent": "codex"}
    )
    assert call.calls[0]["limits"] is route.CLI_LIMITS


@pytest.mark.parametrize(
    ("resolver", "result", "reason"),
    [
        (lambda: None, None, "no_connection"),
        (
            lambda: {"kind": "key"},
            ai_structured.StructuredResult(False, reason="timeout"),
            "timeout",
        ),
        (
            lambda: {"kind": "key"},
            ai_structured.StructuredResult(False, reason="unsupported_connection"),
            "unsupported_connection",
        ),
        (lambda: (_ for _ in ()).throw(RuntimeError("boom")), None, "transport"),
    ],
)
@pytest.mark.parametrize("fallback", ["edit", "data"])
def test_failures_fall_back_to_the_rule_result(with_script, resolver, result, reason, fallback):
    call = Recorder(result) if result is not None else Recorder(_ok("edit"))
    v = route.judge(with_script, _args(fallback=fallback), call=call, conn_resolver=resolver)
    assert (v.route, v.via, v.reason) == (fallback, "rule", reason)


def test_validate_accepts_only_the_closed_set():
    assert route.validate({"route": "edit"}) == {"route": "edit"}
    for bad in ({"route": "both"}, {}, {"route": None}):
        with pytest.raises(ValueError):
            route.validate(bad)


def test_figure_reads_stays_inside_the_project(tmp_path, with_script):
    assert route.figure_reads(with_script, "fig.py") == ["data/a.csv"]
    outside = tmp_path / "outside.py"
    outside.write_text('open("data/z.csv")', encoding="utf-8")
    assert route.figure_reads(with_script, "../outside.py") == []
    assert route.figure_reads(with_script, str(outside)) == []
    assert route.figure_reads(with_script, "missing.py") == []
    # 项目里的符号链接指到项目外：也不读
    link = with_script / "escape.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pass
    else:
        assert route.figure_reads(with_script, "escape.py") == []
    assert route.figure_reads(with_script, None) == []


def test_selection_target_sends_no_script(with_script):
    call = Recorder(_ok("edit"))
    route.judge(
        with_script,
        _args(target="selection", script=None),
        call=call,
        conn_resolver=lambda: {"kind": "key"},
    )
    assert (
        "objects on the canvas" in call.calls[0]["user"] and "It reads" not in call.calls[0]["user"]
    )


@pytest.mark.parametrize(
    "body",
    [
        {"text": "", "fallback": "data"},
        {"text": "x" * 1001, "fallback": "data"},
        {"text": "a", "fallback": "maybe"},
        {"text": "a", "fallback": "data", "files": ["x"] * 9},
        {"text": "a", "fallback": "data", "target": "canvas"},
        {"text": "a", "fallback": "data", "files": "data/a.csv"},
    ],
)
def test_parse_body_rejects_bad_input(body):
    with pytest.raises(route.RouteError):
        route.parse_body(body)


def test_http_route(api, monkeypatch):
    seen: list = []

    def fake_judge(root, args):
        seen.append(args)
        return route.Verdict("edit", "model")

    monkeypatch.setattr(route, "judge", fake_judge)
    r = api.post(
        "/api/ai/data-chat/route",
        json={
            "text": "改成读 data/b.csv",
            "files": ["data/b.csv"],
            "script": "fig.py",
            "fallback": "data",
        },
    )
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"route": "edit", "via": "model", "reason": None}
    assert seen[0]["target"] == "figure" and seen[0]["question"] is None
    r = api.post("/api/ai/data-chat/route", json={"text": "a", "fallback": "nope"})
    assert r.status_code == 400 and r.get_json()["code"] == "data_route_input_invalid"


def test_http_route_without_connection_answers_with_the_rule(api, monkeypatch):
    from tavotto.engine import ai_data_prepare_session as prep

    monkeypatch.setattr(prep, "resolve_connection", lambda refresh: None)
    r = api.post(
        "/api/ai/data-chat/route",
        json={"text": "用 a.csv 画", "files": ["data/a.csv"], "fallback": "data"},
    )
    assert r.get_json() == {"route": "data", "via": "rule", "reason": "no_connection"}
