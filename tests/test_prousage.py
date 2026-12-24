# ruff: noqa: F811 - `env` / `licensed` / `on` 等是从别的用例导入的 fixture，用例参数同名
"""三项没有同步路由的 Pro 功能的 `pro_feature_result`（CONSENT_VERSION 9，`engine/prousage.py`）。

判据的主语：**真的走到终点的那一次运行**发且只发一条；免费额度、放弃、被替代、没授权都不是一次运行。
发送口截在 `telemetry.capture`，因此闭集校验（`telemetry.validate`）在每条上都真跑一遍。
"""

from __future__ import annotations

import json
import time

import pytest

from tavotto.engine import (
    changeplan as cp,
    mechanism,
    onboardingstage,
    prousage,
    reviewshare,
    telemetry,
    vectoredit as ve,
)
from tests.test_changeplan import ch
from tests.test_changeplan_endpoints import env  # noqa: F401
from tests.test_changeplan_revise import first_plan, licensed, revise, run_revise  # noqa: F401
from tests.test_review_share import (  # noqa: F401
    _isolated as _review_isolated,
    body,
    on,
    pki_files,
    renders,
    share_ok,
    srv,
    trust,
    update_ok,
    wait_for,
)
from tests.test_vectoredit import _base, measure, project  # noqa: F401


@pytest.fixture
def got(monkeypatch):
    box: list[dict] = []

    def capture(event, properties=None):
        props = telemetry.validate(event, properties or {})
        assert props == properties, "出去的每个属性都要过得了闭集校验"
        box.append(props)
        return True

    monkeypatch.setattr(telemetry, "enabled", lambda: True)
    monkeypatch.setattr(telemetry, "capture", capture)
    return box


def _features(box: list[dict], want: int) -> list[tuple[str, str, str]]:
    """终态先可见、统计随后才记：等到 `want` 条（或超时），再多等一小会儿看有没有重复。"""
    end = time.monotonic() + 5
    while len(box) < want and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.05)
    return [
        (p["feature"], p["outcome"], p["reason"])
        for p in box
        if p["feature"] in ("change_plan_revise", "mechanism_diagram", "review_share")
    ]


# --------------------------------------------------------------------------- 出口本身
def test_nothing_is_computed_without_consent_or_on_the_stage_copy(got, monkeypatch):
    monkeypatch.setattr(onboardingstage, "is_stage_path", lambda p: p == "/stage")
    prousage.note("review_share", ok=True, project="/stage")
    assert got == []
    monkeypatch.setattr(telemetry, "enabled", lambda: False)
    monkeypatch.setattr(prousage.protelemetry, "properties", lambda **_: pytest.fail("不该算"))
    prousage.note("review_share", ok=True, project="/p")
    assert got == []


def test_a_recording_error_never_escapes(got, monkeypatch):
    monkeypatch.setattr(telemetry, "capture", lambda *a, **k: 1 / 0)
    prousage.note("review_share", ok=True)


def test_paid_mechanism_items_are_told_apart_from_free_ones():
    paid = mechanism.RETIRED_KINDS
    for kind in paid:
        assert prousage.has_paid_mechanism([{"op": "add", "items": [{"kind": kind}]}], paid)
    for ops in (
        None,
        [],
        "add",
        [{"op": "add", "items": [{"kind": "frame"}, {"kind": "arrow"}, 3]}],
        [{"op": "set", "id": "x", "items": [{"kind": "glyph"}]}],
        [{"op": "add", "items": "glyph"}],
    ):
        assert not prousage.has_paid_mechanism(ops, paid)


# --------------------------------------------------------------------------- 批注重改
def test_a_revision_is_recorded_once_and_the_first_plan_is_not(env, licensed, got):
    _m, client, _figs, _worker, model, _retired = env
    v1 = first_plan(client)
    assert _features(got, 0) == []
    model.result = {
        "groups": [{"comment_id": "n1", "changes": [ch("ax0.title", "fontsize", 14)]}],
        "unhandled": [],
    }
    assert run_revise(client, v1["id"])["state"] == "ready"
    assert _features(got, 1) == [("change_plan_revise", "done", "none")]
    assert "标题再大一点" not in json.dumps(got, ensure_ascii=False)


def test_a_failed_revision_is_failed_other_and_unlicensed_is_not_a_run(
    env, licensed, got, monkeypatch
):
    _m, client, figs, _worker, _model, _retired = env
    v1 = first_plan(client)
    (figs / "fig.py").write_text("print('v2')\n", encoding="utf-8")
    assert run_revise(client, v1["id"])["state"] == "failed"
    assert _features(got, 1) == [("change_plan_revise", "failed", "other")]
    monkeypatch.setattr(cp.engine_license, "has", lambda f: False)
    assert revise(client, v1["id"]).get_json()["code"] == "not_licensed"
    assert len(_features(got, 1)) == 1


def test_an_abandoned_task_is_not_recorded_and_a_superseded_one_hands_over():
    seen: list[str] = []
    old, _ = cp.begin("prj-usage", "a.pdf", None, kind="script")
    old.on_finish = lambda t: seen.append(t.id)
    new, _ = cp.begin("prj-usage", "a.pdf", None, supersede=old, kind="script")
    cp.finish(old, code="change_plan_superseded")
    assert seen == []
    cp.finish(new)
    cp.finish(new)
    assert seen == [new.id], "接手的一代记，且只记一次"
    gone, _ = cp.begin("prj-usage", "b.pdf", None)
    gone.on_finish = lambda t: seen.append(t.id)
    gone.cancelled = True
    cp.finish(gone)
    assert seen == [new.id]


# --------------------------------------------------------------------------- 外部审阅
def test_only_new_links_sent_with_the_pro_pass_are_recorded(on, renders, got, monkeypatch):
    monkeypatch.setattr(reviewshare, "_review_pass", lambda pub: None)
    assert share_ok(target={"kind": "figure", "id": "free.pdf"})["stage"] == "done"
    assert _features(got, 0) == [], "免费额度不记"


def test_a_pro_link_is_recorded_once_and_its_update_is_not(on, renders, got, monkeypatch):
    monkeypatch.setattr(reviewshare, "_review_pass", lambda pub: "pass")
    st = share_ok()
    assert st["stage"] == "done"
    assert _features(got, 1) == [("review_share", "done", "none")]
    assert update_ok(st["share"]["share_id"])["stage"] == "done"
    assert len(_features(got, 1)) == 1


def test_a_share_that_fails_before_any_request_is_not_a_pro_run(on, got, monkeypatch):
    monkeypatch.setattr(reviewshare, "_review_pass", lambda pub: "pass")
    assert share_ok()["stage"] == "failed"  # 没注册渲染回调：一次请求都没发
    assert _features(got, 0) == []


# --------------------------------------------------------------------------- 机理图（MCP 写盘）
@pytest.mark.parametrize("paid", [True, False])
def test_commit_records_only_batches_with_paid_items(project, got, monkeypatch, paid):
    seen: list = []
    monkeypatch.setattr(prousage, "has_paid_mechanism", lambda ops, k: seen.append(k) or paid)
    ops = [{"op": "set", "id": "a_user0001", "set": {"strokePt": 0.75}}]
    plan = ve.propose(project, "组图", ops, measure, base_revision=_base(project))
    assert _features(got, 0) == [], "只算方案不算用过"
    out = ve.commit(
        project,
        "组图",
        ops,
        measure,
        base_revision=plan["base_revision"],
        echo_digest_seen=plan["echo_digest"],
    )
    assert out["written"] and seen == [mechanism.RETIRED_KINDS]
    assert _features(got, int(paid)) == ([("mechanism_diagram", "done", "none")] if paid else [])


@pytest.mark.parametrize("kind", mechanism.RETIRED_KINDS)
def test_retired_mechanism_items_are_refused_so_nothing_is_recorded(project, got, kind):
    """撤掉的图元条目必须真的拒收、不记；机理图这一项现在只由「从零画整张图」记（隐私说明写三项）。"""
    path = project / "tavottofile" / "组图.json"
    before = path.read_bytes()
    ops = [{"op": "add", "items": [{"kind": kind, "name": "m"}]}]
    base = _base(project)
    out = ve.commit(project, "组图", ops, measure, base_revision=base, echo_digest_seen="x")
    assert not out.get("written") and mechanism.RETIRED_HINT in str(out)
    assert path.read_bytes() == before
    assert _features(got, 0) == []
