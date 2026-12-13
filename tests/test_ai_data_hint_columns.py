"""一句话点名多列（ADR 0178 修订 2026-12-11）：点名的列一起当纵轴，「随 X 变化 / over X / vs X」里的 X 当横轴。

判据的主语：**推荐的那张图画了哪几列**（`propose` 响应里推荐项的 `values`），不是中间的列角色。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P

TIME = "time_h,ctrl,drugA,drugB,drugC\n" + "".join(
    f"{k},{1 + k * 0.1:.2f},{1 + k * 0.2:.2f},{1 + k * 0.4:.2f},{2 + k * 0.3:.2f}\n"
    for k in range(0, 24, 2)
)
REPS = "Time (min),Control_1,Control_2,Inhibitor_1,Inhibitor_2\n" + "".join(
    f"{k},{k + 1.5},{k + 1.1},{k * 2 + 1.3},{k * 2 + 1.7}\n" for k in range(0, 60, 5)
)
CJK = "时间(min),对照组,实验组1,实验组2\n" + "".join(
    f"{k},{k + 1.5},{k * 2 + 1.1},{k * 3 + 1.3}\n" for k in range(0, 60, 5)
)
DOSE = "conc_uM,rep1,rep2,rep3\n" + "".join(
    f"{10.0**k},{50 + k},{51 + k * 1.5},{49 + k * 2}\n" for k in range(-3, 3)
)
UNITS = "time_h,mass_g,length_cm\n" + "".join(
    f"{k},{k * 1.5 + 2},{30 - k * 1.1}\n" for k in range(12)
)
BODY = "height_cm,weight_kg\n" + "".join(
    f"{h},{w}\n"
    for h, w in zip(
        [171.2, 160.5, 182.3, 175.0, 168.8, 190.1, 158.2, 177.7],
        [68.1, 55.3, 80.2, 71.9, 60.0, 92.4, 50.3, 74.6],
    )
)
SUMMARY = "dose,response,sd\n" + "".join(f"{d},{10 + d * 1.7},{0.5 + d * 0.1}\n" for d in range(8))

ALL4 = ["ctrl", "drugA", "drugB", "drugC"]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    yield
    P.reset_for_tests()  # 候选会话是进程内的：不留给后面的用例


def drawn(tmp_path, csv, hint, answers=None):
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "t.csv").write_text(csv, encoding="utf-8", newline="")
    kw = {"answers": answers} if answers else {}
    resp = P.propose(
        root, project="p", folder="data", render="lazy", understand=False, hint=hint, **kw
    )
    assert resp["kind"] == "candidates" and resp["items"], resp
    values = next(i for i in resp["items"] if i.get("recommended"))["values"]
    y = values["y"]
    return values["x"], list(y) if isinstance(y, (list, tuple)) else [y]


@pytest.mark.parametrize(
    ("csv", "hint", "x", "y"),
    [
        (TIME, "plot ctrl, drugA, drugB and drugC against time_h", "time_h", ALL4),
        (TIME, "比较 ctrl、drugA、drugB、drugC 随 time_h 的变化", "time_h", ALL4),
        (TIME, "以 time_h 为横轴画 ctrl 和 drugC", "time_h", ["ctrl", "drugC"]),
        (TIME, "drugA vs ctrl over time_h", "time_h", ["drugA", "ctrl"]),
        # 没说横轴：结构上的横轴（等距网格）不算纵轴，被没被点名都一样
        (TIME, "plot time_h, ctrl and drugA", "time_h", ["ctrl", "drugA"]),
        (TIME, "compare ctrl and drugC", "time_h", ["ctrl", "drugC"]),
        (
            CJK,
            "画出对照组、实验组1、实验组2随时间(min)的变化",
            "时间(min)",
            ["对照组", "实验组1", "实验组2"],
        ),
        (
            DOSE,
            "dose response curve: rep1, rep2, rep3 vs conc_uM",
            "conc_uM",
            ["rep1", "rep2", "rep3"],
        ),
        # 单位不同不能同轴：横轴照认，点名的两列上下分格都画（ADR 0178 修订 2026-12-12），不拿第二列当横轴
        (UNITS, "plot mass_g and length_cm over time_h", "time_h", ["mass_g", "length_cm"]),
    ],
)
def test_every_named_column_is_drawn_against_the_named_axis(tmp_path, csv, hint, x, y):
    assert drawn(tmp_path, csv, hint) == (x, y)


def test_a_named_axis_is_never_drawn_as_the_value(tmp_path):
    x, y = drawn(tmp_path, REPS, "compare Control and Inhibitor over Time (min), mean with SD")
    assert x == "Time (min)" and "Time (min)" not in y


@pytest.mark.parametrize(
    ("csv", "hint", "x", "y"),
    [
        (TIME, "plot drugC", "time_h", ["drugC"]),  # 只点名一列
        (TIME, "correlation between ctrl and drugA", "drugA", ["ctrl"]),  # 两列之间的关系
        (BODY, "plot weight_kg and height_cm", "height_cm", ["weight_kg"]),  # 结构上没有横轴
        (BODY, "weight_kg vs height_cm", "height_cm", ["weight_kg"]),
        (SUMMARY, "plot response and sd over dose", "dose", ["response"]),  # sd 是误差线
    ],
)
def test_single_pair_and_error_columns_keep_their_meaning(tmp_path, csv, hint, x, y):
    assert drawn(tmp_path, csv, hint) == (x, y)


def test_picks_from_the_panel_win_over_the_sentence(tmp_path):
    hint = "plot ctrl, drugA, drugB and drugC against time_h"
    assert drawn(tmp_path, TIME, hint, {"y": "drugB"}) == ("time_h", ["drugB"])
    x, y = drawn(tmp_path, TIME, hint, {"x": "drugA"})
    assert x == "drugA" and "drugA" not in y


@pytest.mark.parametrize(
    ("text", "x"),
    [
        ("signal over Time (min), mean with SD", "Time (min)"),
        ("signal as a function of Time (min)", "Time (min)"),
        ("横轴是 Time (min)", "Time (min)"),
        ("signal 随着 Time (min) 上升", "Time (min)"),
        ("signal averaged over rep1", None),  # 对谁求平均，不是横轴
        ("compare across rep1, rep2 and signal", None),  # 在列举几列
        ("signal colored by rep1", None),
        ("signal overlaid on rep1", None),
    ],
)
def test_the_axis_is_read_only_from_explicit_wording(text, x):
    assert adf._x_from_phrase(text, ["Time (min)", "signal", "rep1", "rep2"]) == x


def test_long_runs_of_blanks_do_not_slow_the_phrase_down(monkeypatch):
    """空白先折成一格再匹配（数匹配部分收到多长的话，不掐表）；列名里的连续空格照样对得上。"""
    seen: list[int] = []
    hit = adf._x_phrase_hit
    monkeypatch.setattr(
        adf, "_x_phrase_hit", lambda text, cols: (seen.append(len(text)), hit(text, cols))[1]
    )
    for text in (
        "随" + "\t" * 50_000,
        "over" + " \t" * 25_000 + "q",
        "mean" + " " * 50_000 + "over",
    ):
        assert adf._x_from_phrase(text, ["time", "signal"]) is None
    assert len(seen) == 3 and max(seen) < 20
    assert adf._x_from_phrase("signal over  dose (uM)", ["signal", "dose  (uM)"]) == "dose  (uM)"


@pytest.mark.parametrize(
    "hint",
    ["plot ctrl and drugA against time_h", "ctrl and drugA", "画出 ctrl、drugA 随 time_h 的变化"],
)
def test_a_named_constant_series_is_still_drawn(tmp_path, hint):
    """恒为 1 的对照：当不了横轴，但点名要画就得在图上。"""
    csv = "time_h,ctrl,drugA\n" + "".join(f"{k},1,{k * 2 + 1.1}\n" for k in range(0, 60, 5))
    assert drawn(tmp_path, csv, hint) == ("time_h", ["ctrl", "drugA"])


def test_a_constant_column_is_never_taken_as_the_axis(tmp_path):
    csv = "ctrl,time_h,drugA\n" + "".join(f"1,{k},{k * 2 + 1.1}\n" for k in range(0, 60, 5))
    assert drawn(tmp_path, csv, "plot drugA over ctrl")[0] != "ctrl"
