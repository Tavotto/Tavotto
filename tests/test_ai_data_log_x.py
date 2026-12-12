# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""按倍数取值的横轴（剂量、稀释倍数）默认画成对数刻度（ADR 0178 修订 2026-12-11）。

判据的主语：**推荐那张图的配方刻度**与**写进文件的脚本**。含 0 的对照组一律线性——对数轴上画不出 0，不许悄悄丢点。
"""

from __future__ import annotations

import pytest

from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

DOSES = (0.001, 0.01, 0.1, 1, 10, 100)
TREND = {"line_points", "line_band", "line_units", "line_err"}


def table(xs, *, reps=3, name="dose_uM"):
    rows = [f"{x},{90 - 12 * i + r}" for i, x in enumerate(xs) for r in range(reps)]
    return f"{name},response\n" + "\n".join(rows) + "\n"


def out_of(project, text, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


def scales(out):
    return {i["title_code"]: i["values"].get("scale", "linear") for i in out["items"]}


def trend_scale(out):
    got = {s for code, s in scales(out).items() if code in TREND}
    assert len(got) == 1, scales(out)  # 同一张表的趋势备选刻度一致
    return got.pop()


@pytest.mark.parametrize("reps", [1, 3], ids=["points", "band"])
def test_doses_by_powers_of_ten_use_a_log_axis(project, reps):
    out = out_of(project, table(DOSES, reps=reps))
    assert out["items"][0]["title_code"] in TREND and trend_scale(out) == "log_x"
    assert out["roles"]["x_scale"] == "log"


def test_half_log_steps_count_too(project):
    assert trend_scale(out_of(project, table((0.1, 0.3, 1, 3, 10, 30, 100, 300)))) == "log_x"


@pytest.mark.parametrize(
    "xs",
    [
        (0, 0.1, 1, 10, 100, 1000),  # 剂量 0 的对照：对数轴画不出来
        (-1, 0.1, 1, 10, 100, 1000),
        (0.1, 1, 10, 50),  # 跨度不到 1000 倍
        (1, 10, 1000),  # 档太少
        (1, 2, 3, 4, 5, 6, 5000),  # 跨度大，但不是按倍数取的
        tuple(range(0, 60, 10)),
    ],
    ids=["zero", "negative", "narrow", "few", "outlier", "even"],
)
def test_everything_else_stays_linear(project, xs):
    out = out_of(project, table(xs))
    assert set(scales(out).values()) == {"linear"}
    assert "x_scale" not in out["roles"]
    assert all("scale" not in i["values"] for i in out["items"])


def test_the_zero_control_keeps_every_point(project):
    out = out_of(project, table((0, 0.1, 1, 10, 100, 1000)))
    assert out["items"][0]["title_code"] in TREND and out["items"][0]["unplotted"]["count"] == 0


def test_the_user_can_go_back_to_linear(project):
    out = out_of(project, table(DOSES), x_scale="linear")
    assert trend_scale(out) == "linear" and out["roles"]["x_scale"] == "linear"
    # 闭集外的值当没给
    assert trend_scale(out_of(project, table(DOSES), x_scale="log2")) == "log_x"


def test_the_answer_does_nothing_on_an_ordinary_table(project):
    out = out_of(project, table(range(0, 60, 10)), x_scale="linear")
    assert "x_scale" not in out["roles"]


def test_only_points_that_are_drawn_count(project):
    """撑出跨度的那一档没有测量值：画出来的横轴不到 1000 倍，不改刻度。"""
    text = "dose_uM,response\n0.1,90\n1,80\n10,60\n50,40\n100000,\n"
    assert set(scales(out_of(project, text)).values()) == {"linear"}


def test_the_written_script_uses_the_log_axis(project):
    _m, client, figs, _state = project
    out = out_of(project, table(DOSES))
    item = next(i for i in out["items"] if i["recommended"])
    assert client.get(item["thumbnail_url"]).status_code == 200
    done = commit(client, out["session"], item["id"])
    assert done.status_code == 200, done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert 'set_xscale("log")' in script.read_text(encoding="utf-8")
