"""绘图会话账本（`engine/drawingsession`，ADR 0223 §3.4）：每幅图最多多少轮方案 / 写入 / 截图——引擎侧可核对的状态。"""

from __future__ import annotations

import pytest

from tavotto.engine import drawingsession as ds

K = ds.key_of("/p", "组图", "c1")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    ds.reset()
    t = {"now": 1000.0}
    monkeypatch.setattr(ds, "_now", lambda: t["now"])
    yield t
    ds.reset()


def test_defaults_match_the_adr_and_are_defined_in_one_place():
    assert (ds.ROUNDS_MAX, ds.WRITES_MAX, ds.RENDERS_MAX) == (6, 2, 12)
    st = ds.status(K)
    assert (st["rounds_left"], st["writes_left"], st["renders_left"], st["written"]) == (
        6,
        2,
        12,
        False,
    )
    assert len(st["drawing_session_id"]) == 8


def test_each_kind_counts_down_and_is_refused_exactly_at_the_limit_without_charging():
    for n in range(ds.ROUNDS_MAX):
        ds.refuse(K, "rounds")  # 额度还有：不抛
        st = ds.charge(K, "rounds")
        assert st["rounds_left"] == ds.ROUNDS_MAX - n - 1
    with pytest.raises(ds.BudgetExhausted) as exc:
        ds.refuse(K, "rounds")
    assert exc.value.kind == "rounds" and exc.value.payload["code"] == "drawing_budget_exhausted"
    assert ds.status(K)["rounds_left"] == 0  # 拒绝不扣账、不变负
    # 别的两项互不影响
    assert ds.status(K)["writes_left"] == 2 and ds.status(K)["renders_left"] == 12
    for _ in range(ds.RENDERS_MAX):
        ds.charge(K, "renders")
    with pytest.raises(ds.BudgetExhausted) as e2:
        ds.refuse(K, "renders")
    assert e2.value.kind == "renders"
    for _ in range(ds.WRITES_MAX):
        ds.charge(K, "writes")
    with pytest.raises(ds.BudgetExhausted) as e3:
        ds.refuse(K, "writes")
    assert e3.value.kind == "writes"


def test_render_does_not_use_up_plan_rounds():
    for _ in range(5):
        ds.charge(K, "renders")
    assert ds.status(K)["rounds_left"] == 6 and ds.status(K)["renders_left"] == 7


def test_the_exhausted_payload_tells_the_agent_what_to_do_next_on_both_branches():
    for _ in range(ds.ROUNDS_MAX):
        ds.charge(K, "rounds")
    with pytest.raises(ds.BudgetExhausted) as exc:
        ds.refuse(K, "rounds")
    p = exc.value.payload
    assert p["kind"] == "rounds" and "6 轮" in p["reason"]
    assert (
        "没有写入过" in p["next_step"] and "示意图框" in p["next_step"] and "箭头" in p["next_step"]
    )  # 没写入过：免费退路
    ds.charge(K, "writes")
    with pytest.raises(ds.BudgetExhausted) as e2:
        ds.refuse(K, "rounds")
    nxt = e2.value.payload["next_step"]
    assert (
        "交付版" in nxt and "把 X 改成 Y" in nxt and "属性栏" in nxt
    )  # 写入过：已写入那版就是交付版
    assert e2.value.payload["drawing"]["written"] is True
    for _ in range(ds.RENDERS_MAX):
        ds.charge(K, "renders")
    with pytest.raises(ds.BudgetExhausted) as e3:
        ds.refuse(K, "renders")
    assert "别再截图" in e3.value.payload["next_step"]


def test_the_converge_hint_appears_only_when_something_is_nearly_used_up():
    assert ds.converge_hint(ds.status(K)) is None
    for _ in range(ds.ROUNDS_MAX - 1):
        ds.charge(K, "rounds")
    hint = ds.converge_hint(ds.status(K))
    assert hint and "方案轮数" in hint and "最关键的一处" in hint


def test_a_ledger_is_per_project_layout_and_canvas_and_expires_when_idle(_clean):
    other = ds.key_of("/p", "组图", "c2")
    ds.charge(K, "rounds")
    assert ds.status(other)["rounds_left"] == 6  # 另一块画布：另一份账
    sid = ds.status(K)["drawing_session_id"]
    _clean["now"] += ds.IDLE_TTL_S + 1
    fresh = ds.status(K)
    assert fresh["rounds_left"] == 6 and fresh["drawing_session_id"] != sid  # 闲置过期：新会话


def test_reading_the_status_keeps_the_session_alive():
    sid = ds.status(K)["drawing_session_id"]
    assert ds.status(K)["drawing_session_id"] == sid


def test_the_oldest_ledger_is_dropped_when_too_many_are_open(_clean):
    for i in range(ds.MAX_SESSIONS):
        _clean["now"] += 1
        ds.charge(ds.key_of("/p", f"l{i}", None), "rounds")
    _clean["now"] += 1
    ds.charge(ds.key_of("/p", "新", None), "rounds")
    assert len(ds._ledgers) == ds.MAX_SESSIONS  # noqa: SLF001
    assert ds.status(ds.key_of("/p", "l0", None))["rounds_left"] == 6  # 最老的那份被丢了，回到满额


def test_a_wrong_kind_is_a_programming_error_not_a_silent_pass():
    with pytest.raises(ValueError):
        ds.charge(K, "bogus")
    with pytest.raises(ValueError):
        ds.refuse(K, "bogus")


def test_fallback_rejects_names_everything_that_is_not_a_frame_text_or_arrow():
    ok = [{"kind": "frame"}, {"kind": "text"}, {"kind": "arrow"}, {"kind": "connector"}]
    assert ds.fallback_rejects("annotate", ok) == []
    assert ds.fallback_rejects(
        "annotate", ok + [{"kind": "shape"}, {"kind": "shape"}, {"kind": "glyph"}]
    ) == [
        "shape",
        "glyph",
    ]
    assert ds.fallback_rejects("edit", [{"op": "add", "items": ok}]) == []
    assert ds.fallback_rejects(
        "edit", [{"op": "set"}, {"op": "add", "items": [{"kind": "mechanism"}]}]
    ) == [
        "补丁 set",
        "mechanism",
    ]
    for empty in ([], None, "x"):
        assert ds.fallback_rejects("edit", empty) == ["（空的方案）"]


def test_take_fallback_only_after_rounds_run_out_unwritten_and_exactly_once():
    good = [{"op": "add", "items": [{"kind": "text"}]}]
    assert ds.take_fallback(K, "edit", good) is None  # 轮数还没用完：不是退路场景
    for _ in range(ds.ROUNDS_MAX):
        ds.charge(K, "rounds")
    assert ds.status(K)["fallback_left"] is True
    assert ds.take_fallback(K, "edit", [{"op": "set"}]) == ["补丁 set"]  # 不合格：点名，名额不扣
    assert ds.status(K)["fallback_left"] is True
    assert ds.take_fallback(K, "edit", good) == []  # 合格：放行并扣掉
    assert ds.status(K)["fallback_left"] is False
    assert ds.take_fallback(K, "edit", good) is None  # 用过：不再放行


def test_no_fallback_once_something_was_written():
    for _ in range(ds.ROUNDS_MAX):
        ds.charge(K, "rounds")
    ds.charge(K, "writes")
    assert ds.status(K)["fallback_left"] is False
    assert ds.take_fallback(K, "edit", [{"op": "add", "items": [{"kind": "text"}]}]) is None
