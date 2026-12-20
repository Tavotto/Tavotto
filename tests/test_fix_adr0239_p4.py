"""ADR 0239 D4：许可的合并与记住（修复会话里同一件事只问一次）。

判据的主语：用户在修复会话里**真正看到的卡**有几张（`ask` 收到的次数与内容），以及后端在执行时
认的批准范围（`ctx.r_plan_grant` 之外的东西一律回到原来的单项卡）。
"""

# ruff: noqa: F811 — reuse isolated fixtures
from __future__ import annotations

import json
import sys

from tavotto.engine.fixtools import REGISTRY, run_tool
from test_fixtools import box, call, make_ctx, put  # noqa: F401


# ---- D4-1：同一次修复里，试跑校验批准一次后不再逐次问 ---------------------------------------
def _verification_ctx(box, monkeypatch, summaries):
    """`application_runner` 按给定的卡面依次向 `approve` 要一次同意（与 `run_preparation` 的调用形状一致）；
    `asked` 记用户真正看到的卡。"""
    from tavotto.engine import userenvs

    other = {"python": sys.executable, "source": "conda", "label": "base"}
    monkeypatch.setattr(userenvs, "discover", lambda *a, **k: [other])
    asked, queue = [], list(summaries)

    def runner(python, timeout, cancel, approve):
        allowed = approve(queue.pop(0), "{}")
        return {"code": "" if allowed else "needs_approval", "report": {}}

    ctx = make_ctx(
        box,
        script_path=put(box.proj / "fig.py", "print(1)\n"),
        current_environment={"python": sys.executable, "source": "conda", "label": "base"},
        application_runner=runner,
        ask=lambda card: asked.append(card) or {"answer": "yes"},
    )
    env = json.loads(call(ctx, "list_environments", {}).content.split("\n[")[0])[0]["id"]
    return ctx, asked, env


def test_the_same_verification_card_is_asked_once_per_repair(box, monkeypatch):
    ctx, asked, env = _verification_ctx(box, monkeypatch, ["Run safe?", "Run safe?"])
    for _ in range(2):
        call(ctx, "try_run", {"env": env, "mode": "script"})
    assert [c["tool"] for c in asked] == ["try_run"]


def test_a_changed_verification_card_is_asked_again(box, monkeypatch):
    ctx, asked, env = _verification_ctx(
        box, monkeypatch, ["Run safe in sandbox?", "Run safe in project folder?"]
    )
    for _ in range(2):
        call(ctx, "try_run", {"env": env, "mode": "script"})
    assert len(asked) == 2


def test_a_declined_verification_is_not_remembered(box, monkeypatch):
    ctx, asked, env = _verification_ctx(box, monkeypatch, ["Run safe?", "Run safe?"])
    answers = iter(["no", "yes"])
    ctx.ask = lambda card: asked.append(card) or {"answer": next(answers)}
    for _ in range(2):
        call(ctx, "try_run", {"env": env, "mode": "script"})
    assert len(asked) == 2


# ---- D4-2：Python 修复会话不认 R 修复计划 -------------------------------------------------------
def test_a_python_session_refuses_an_r_plan(box):
    asked = []
    ctx = make_ctx(box, ask=lambda card: asked.append(card) or {"answer": "yes"})
    result = run_tool(
        REGISTRY["propose_fix"], ctx, {"summary": "x", "r_plan": {"packages": ["svglite"]}}
    )
    assert result.code == "bad_arguments" and asked == []


def test_an_empty_r_plan_is_just_an_ordinary_proposal(box):
    """弱模型常给可选参数填空对象：和今天的 propose_fix 一模一样（包仍进批准名单），不报错。"""
    asked = []
    ctx = make_ctx(box, ask=lambda card: asked.append(card) or {"answer": "yes"})
    result = run_tool(
        REGISTRY["propose_fix"],
        ctx,
        {"summary": "Install colorcet.", "packages": ["colorcet"], "r_plan": {}},
    )
    assert not result.is_error and len(asked) == 1
    assert asked[0].get("template") is None and asked[0]["packages"] == ["colorcet"]
    assert ctx.approved_installs
