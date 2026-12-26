# ruff: noqa: F811, F401 - `proj` / `api` 是从别的测试文件导入的 fixture
"""整理完交卷时先试画一次、误差列由模型说明（ADR 0215 修订 2026-12-25）。

来源：开发用的公开考卷里，AI 把表整理对了，首选图仍然错：几列只画最后一列、误差列没画上、整张画不出来，而模型交卷时并不知道。
判据的主语是**首选图真正画了哪些列**与**那次退回的内容**；全程假模型，不发请求。
"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_prepare as dp,
    ai_data_prepare_plot as plot_mod,
    ai_tasks,
)
from test_ai_data_prepare import GOOD, call, drive, finished, proj, turn
from test_ai_data_prepare_api import _adapter_registration_is_cleaned, api, post, use_model
from test_ai_data_prepare_figure import _dirs, commit, needs_worker, propose, ready


@pytest.fixture(autouse=True)
def _registered_adapter_is_cleaned():
    yield
    ai_tasks.unregister(dp.TASK_TYPE)


def _table(tmp_path, text: str):
    p = tmp_path / "out.csv"
    p.write_text(text, encoding="utf-8", newline="")
    return p


def _wide_groups() -> str:
    rows = [
        f"{g},s{i},{i + 0.3 * k},{i + 1.5},{i * 0.7 + k}"
        for k, g in enumerate(("a", "b", "c"))
        for i in range(6)
    ]
    return "\n".join(["grp,sub,left,medial,right", *rows]) + "\n"


SUMMED = "grp,Mean,Std. Deviation,Std. Error of Mean\nCrtx,57.75,6.6,3.3\nCb,50.5,5.4,2.7\nBS,61.1,5.0,2.5\n"


@pytest.mark.parametrize(
    ("text", "roles", "said"),
    [
        (_wide_groups(), {"y": ["left", "medial", "right"], "group": "grp"}, "leave out 'left', 'medial'"),
        (SUMMED, {"y": ["Mean"], "x": "grp"}, "'Std. Deviation', 'Std. Error of Mean'"),
        ("solvent,t1\nMeOH,\"20,96 (1,00)\"\nEtOH,\"19,10 (1,00)\"\n", {}, "cannot draw any figure"),
    ],
)  # fmt: skip
def test_what_the_first_figure_would_lose_is_said(tmp_path, text, roles, said):
    assert said in plot_mod.review(_table(tmp_path, text), roles)


def test_a_stray_repeated_x_is_named(tmp_path):
    rows = [f"{x},{x * 0.5},{x * 0.7},{x * 0.9}" for x in range(200, 260)] + ["230,1,2,3"]
    said = plot_mod.review(
        _table(tmp_path, "\n".join(["x1,s1,s2,s3", *rows]) + "\n"),
        {"y": ["s1", "s2", "s3"], "x": "x1", "x_kind": "ordered"},
    )
    assert "leave out 's2', 's3'" in said and "'x1' holds 230.0 more than once" in said


def test_a_stated_error_that_cannot_be_drawn_is_said(tmp_path):
    # 同一组、同一面板下还有两种条件：每个位置不止一行，误差线画不成
    text = "panel,cond,grp,m,u\n" + "".join(
        f"{p},{c},{g},{1.1 * i + 0.37 * j + 0.9 * k},0.1\n"
        for i, p in enumerate("ABC")
        for j, c in enumerate(("one", "two"))
        for k, g in enumerate(("h", "p"))
    )
    said = plot_mod.review(
        _table(tmp_path, text), {"y": ["m"], "x": "grp", "group": "panel", "error": ["u"]}
    )
    assert "The spread in 'u' would not be drawn" in said


@pytest.mark.parametrize(
    ("text", "roles"),
    [
        (SUMMED, {"y": ["Mean"], "x": "grp", "error": ["Std. Deviation"]}),
        # 画的是每个重复值本身：旁边抄来的标准差不用画
        (
            "grp,v,grp_sd\n" + "".join(f"{g},{i + k},{1.87}\n" for k, g in enumerate("ab") for i in range(6)),
            {"y": ["v"], "x": "grp"},
        ),
        ("t,a,b\n" + "".join(f"{i},{i * 2},{i * 3}\n" for i in range(12)), {"y": ["a", "b"], "x": "t"}),
    ],
)  # fmt: skip
def test_a_complete_plot_passes(tmp_path, text, roles):
    assert plot_mod.review(_table(tmp_path, text), roles) is None


@pytest.mark.parametrize(
    "name", ["Standard deviation", "Std. Deviation", "Std_Dev", "std deviation"]
)
def test_spelled_out_sd_is_an_error_column(name):
    assert adf.error_match(name, ["Mean", "Group"]) == ("sd", ["Mean"])


@pytest.mark.parametrize(
    "name", ["Std. Error of Mean", "Standard error of the mean", "Standard Error", "std_error"]
)
def test_spelled_out_sem_is_an_error_column(name):
    assert adf.error_match(name, ["Mean", "Group"]) == ("sem", ["Mean"])


@pytest.mark.parametrize(
    "name", ["Standard", "Deviation", "Time deviation", "Standardized score", "Standard error rate"]
)
def test_other_names_stay_measurements(name):
    assert adf.error_match(name, ["Mean", "Group"]) == (None, [])


# ---- 交卷那一步
#: `g` 两组 × `a`、`b` 两列：建议两列一起比较时只会画一列
TWO = """\
import csv, json, sys
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["g", "a", "b"])
    for i in range(12):
        w.writerow(["u" if i < 6 else "v", 1 + i * 0.37, 2 + (i * 7 % 5) * 0.21])
print(json.dumps({"rows_in": 12, "rows_out": 12, "dropped": []}))
"""
LOSING = {"y": ["a", "b"], "group": "g"}


def _results(events) -> list[str]:
    return [e.get("text") or "" for e in events]


def test_finish_is_sent_back_once_then_accepted_as_it_is(proj):
    turns = [
        turn(call("create_file", content=TWO)),
        turn(call("finish", summary="done", plot=LOSING)),
        turn(call("finish", summary="done", plot=LOSING)),
    ]
    res, events, model, *_ = drive(proj, turns)
    assert finished(res, events), events[-1]
    assert proj.cand.extras["suggested"] == {"y": ["a", "b"], "group": "g"}


def test_the_send_back_costs_no_check_and_comes_only_once(proj):
    hooks = dp.make_hooks(proj.cand, remaining=lambda: 600.0)
    proj.cand.script.write_text(TWO, encoding="utf-8", newline="")
    assert hooks.check()[0]
    assert "leave out 'a'" in hooks.review_plot(LOSING)
    assert hooks.review_plot(LOSING) is None


def test_no_time_left_means_no_send_back(proj):
    left = [600.0]
    hooks = dp.make_hooks(proj.cand, remaining=lambda: left[0])
    proj.cand.script.write_text(TWO, encoding="utf-8", newline="")
    assert hooks.check()[0]
    left[0] = 5.0
    assert hooks.review_plot(LOSING) is None


@pytest.mark.parametrize(("left", "sent_back"), [(130.0, False), (400.0, True)])
def test_the_send_back_leaves_time_to_check_again_at_the_measured_speed(
    proj, monkeypatch, left, sent_back
):
    real = dp.run_trial

    def slow(*a, **kw):
        run = real(*a, **kw)
        run.seconds = 80.0  # 整理很慢：再核一遍要好几个 80 秒
        return run

    monkeypatch.setattr(dp, "run_trial", slow)
    hooks = dp.make_hooks(proj.cand, remaining=lambda: left)
    proj.cand.script.write_text(TWO, encoding="utf-8", newline="")
    assert hooks.check()[0]
    assert (hooks.review_plot(LOSING) is not None) is sent_back


def test_a_y_that_is_not_in_the_table_or_not_numeric_is_said(proj):
    hooks = dp.make_hooks(proj.cand, remaining=lambda: 600.0)
    proj.cand.script.write_text(TWO, encoding="utf-8", newline="")
    assert hooks.check()[0]
    assert "'ghost'" in hooks.review_plot({"y": ["ghost"]})
    again = dp.make_hooks(proj.cand, remaining=lambda: 600.0)
    assert "'g' are not numeric" in again.review_plot({"y": ["g"]})


def test_a_review_that_blows_up_never_blocks_the_finish(proj, monkeypatch):
    monkeypatch.setattr(plot_mod, "review", lambda *a: 1 / 0)
    turns = [
        turn(call("create_file", content=TWO)),
        turn(call("finish", summary="ok", plot=LOSING)),
    ]
    res, events, *_ = drive(proj, turns)
    assert finished(res, events), events[-1]


@pytest.mark.parametrize(
    ("error", "want"),
    [(["b"], ["b"]), ("b", ["b"]), (["a"], None), (["g"], None), (["ghost"], None), (["b", "b"], None), (3, None)],
)  # fmt: skip
def test_the_error_role_is_kept_only_when_it_matches_y(proj, error, want):
    hooks = dp.make_hooks(proj.cand, remaining=lambda: 600.0)
    proj.cand.script.write_text(TWO, encoding="utf-8", newline="")
    assert hooks.check()[0]
    hooks.suggest({"y": ["a"], "x": "g", "error": error})
    assert proj.cand.extras["suggested"].get("error") == want


# ---- 出备选与落盘：名字看不出是误差的列，说明了就画成误差线
CURVE = """\
import csv, json, sys
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["t (ns)", "g2(t)", "dg2(t)"])
    for i in range(12):
        w.writerow([i, round(1 + 1 / (i + 2), 4), 0.02])
print(json.dumps({"rows_in": 12, "rows_out": 12, "dropped": []}))
"""


@needs_worker
def test_a_stated_error_is_drawn_and_survives_the_commit(api, monkeypatch):
    _app, client, figs, _state = api
    plot = {"y": ["g2(t)"], "x": "t (ns)", "x_kind": "ordered", "error": ["dg2(t)"]}
    sid = ready(client, monkeypatch, CURVE, plot)
    got = propose(client, sid).get_json()
    top = got["items"][0]
    assert top["title_code"] == "line_err", top
    done = commit(client, got["session"], top["id"]).get_json()
    assert done["task"]["outcome"] == "completed" and done["data_check"] == "verified", done
    assert "dg2(t)" in (figs / done["script"]).read_text(encoding="utf-8")
