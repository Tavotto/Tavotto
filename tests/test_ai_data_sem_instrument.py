# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""`SEM depth` 与 `depth` 并列：SEM 可能是扫描电镜，也可能是标准误（ADR 0178 修订 2026-12-28）。

判据的主语是真实 `propose` / `commit` 的响应与生成的脚本：没有说明之前，扫描电镜的读数不会变成误差线；说明了是标准误才画误差线。"""

from __future__ import annotations

import time

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401

DEPTH, SEM = "depth (nm)", "SEM depth (nm)"
BOTH = "plot SEM depth (nm) and depth (nm) versus Time (h)"


def table(figs, second=SEM, values=(22, 32, 42, 52, 62), first=DEPTH):
    rows = [["Time (h)", first, second]] + [[i, 20 + 10 * i, v] for i, v in enumerate(values)]
    put(figs, "data/table.csv", rows)


def ask(client, **kw):
    return propose(client, **{"table": "table.csv", "understand": False, **kw}).get_json()


def recipes(out):
    sess = next(s for s in P._SESSIONS.values() if s.id == out["session"])
    return [sess.items[i["id"]].recipe for i in out["items"]]


def script_of(figs):
    return next(
        p.read_text(encoding="utf-8")
        for p in (figs / "data" / "tavotto_figures").glob("*.py")
        if not p.name.startswith("tavotto_plot_")
    )


@pytest.mark.parametrize("small", [False, True])
def test_the_microscope_readings_are_drawn_not_attached_as_error(project, small):
    """数值大小不作依据：读数小也不自动当标准误。"""
    _, client, figs, _ = project
    table(figs, values=(1, 2, 1, 2, 1) if small else (22, 32, 42, 52, 62))
    out = ask(client, render="lazy")
    top, alt = recipes(out)[:2]
    assert top.y == (DEPTH, SEM) and top.err is None
    assert (alt.y, alt.err, alt.err_kind) == ((DEPTH,), SEM, "sem")
    assert out["items"][1]["reading"] == {"code": "sem_error", "answers": {"sem": "error"}}
    assert {"question_code": "pick_sem", "answer": {"sem": "unsure"}} in out["defaults"]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    text = script_of(figs)
    assert f"YS = [{DEPTH!r}, {SEM!r}]" in text and f"ERR = {SEM!r}" not in text


def test_both_columns_named_in_the_request_are_both_drawn(project):
    _, client, figs, _ = project
    table(figs)
    out = ask(client, render="lazy", hint=BOTH)
    assert out["kind"] == "candidates"
    assert all(set(r.y) == {DEPTH, SEM} and r.err is None for r in recipes(out))
    asked = ask(client, hint=BOTH)
    assert asked["kind"] == "candidates"  # 不是懒模式：已经说清楚，不再问


def test_choosing_only_the_first_column_never_borrows_the_microscope_readings(project):
    _, client, figs, _ = project
    table(figs)
    out = ask(client, render="lazy", answers={"y": DEPTH, "x": "Time (h)"})
    top = recipes(out)[0]
    assert top.y == (DEPTH,) and top.err is None


def test_the_question_is_asked_and_each_answer_is_honoured(project):
    _, client, figs, _ = project
    table(figs)
    out = ask(client)
    assert (out["kind"], out["question_code"]) == ("ask", "pick_sem")
    answers = {o["code"]: o["answer"] for o in out["options"]}
    measured = ask(client, answers=answers["sem_measure"])
    assert recipes(measured)[0].y == (DEPTH, SEM) and recipes(measured)[0].err is None
    stated = ask(client, render="lazy", answers=answers["sem_error"])
    top = recipes(stated)[0]
    assert (top.y, top.err, top.err_kind) == ((DEPTH,), SEM, "sem")
    back = [i for i in stated["items"] if i.get("reading", {}).get("code") == "columns"]
    assert len(back) == 1 and recipes(stated)[stated["items"].index(back[0])].y == (DEPTH, SEM)
    done = commit(client, stated["session"], stated["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    assert f"ERR = {SEM!r}" in script_of(figs)


def test_error_bars_asked_for_in_words(project):
    _, client, figs, _ = project
    table(figs, values=(1, 2, 1, 2, 1))
    out = ask(client, render="lazy", hint="depth over time with SEM error bars")
    assert recipes(out)[0].err == SEM
    out = ask(client, render="lazy", hint="depth over time, no error bars")
    assert recipes(out)[0].err is None


def test_the_clear_names_are_unchanged(project):
    _, client, figs, _ = project
    table(figs, second="depth SEM (nm)", values=(1, 2, 1, 2, 1))
    out = ask(client, render="lazy")
    assert recipes(out)[0].err == "depth SEM (nm)"
    assert not any(i.get("reading", {}).get("code") == "sem_error" for i in out["items"])
    table(figs, first="AFM depth (nm)")
    out = ask(client, render="lazy")
    assert recipes(out)[0].y == ("AFM depth (nm)", SEM) and recipes(out)[0].err is None
    assert not any(i.get("reading", {}).get("code") == "sem_error" for i in out["items"])


def test_a_category_table_keeps_the_choice_too(project):
    _, client, figs, _ = project
    rows = [["film", "thickness", "SEM thickness"]]
    rows += [[f, v, v + 2] for f, v in zip(("ZnO", "TiO2", "Al2O3", "SiO2"), (31, 58, 44, 90))]
    put(figs, "data/table.csv", rows)
    out = ask(client, render="lazy")
    assert recipes(out)[0].err is None
    alt = next(i for i in out["items"] if i.get("reading", {}).get("code") == "sem_error")
    assert recipes(out)[out["items"].index(alt)].err == "SEM thickness"


def timed(figs, header, *columns):
    rows = [["Time (h)", *header]] + [[i, *cells] for i, cells in enumerate(zip(*columns))]
    put(figs, "data/table.csv", rows)


MEANS, SEMS = (30, 41, 52, 66, 71), (1.5, 2.1, 2.4, 3.2, 3.9)
COUNTS, SDS = (6, 7, 8, 9, 6), (3.7, 5.6, 6.8, 9.6, 9.6)


def ambiguous(header, at=1):
    return adf.ambiguous_sem(header[at], [c for i, c in enumerate(header) if i != at])


@pytest.mark.parametrize(
    "extra",
    [
        "n",
        "n (mice)",
        "n (count)",
        "n=6",
        "N",
        "number of cells",
        "Sample size",
        "样本量",
        "例数（只）",
        "样本数",
        "动物数",
        "SD",
        "标准差",
        "95% CI",
        "SD depth",
        "Count",
    ],
)
def test_a_summary_table_is_not_ambiguous(extra):
    assert ambiguous(("depth", "SEM depth", extra)) is None


@pytest.mark.parametrize(
    "extra",
    [
        "N (%)",
        "N (wt%)",
        "N (at.%)",
        "Sample size (nm)",
        "Sample size (µm)",
        "Count (cells)",
        "Temperature SD",
        "refractive index",
    ],
)
def test_a_measurement_is_not_summary_evidence(extra):
    assert ambiguous(("depth", "SEM depth", extra)) == "depth"


def test_another_quantity_counts_only_with_its_own_readings():
    assert ambiguous(("depth", "SEM depth", "width SD", "width")) is None
    assert ambiguous(("膜厚", "SEM 膜厚", "宽度标准差", "宽度")) is None
    assert ambiguous(("depth", "SEM depth", "width SD", "SEM width")) == "depth"


@pytest.mark.parametrize(
    "header",
    [
        ("number of cells", "SD"),
        ("N (%)", "SD"),
        ("Sample size (µm)", "SD"),
        ("例数", "SD"),
    ],
)
def test_tables_without_a_sem_column_keep_their_error_bars(project, header):
    _, client, figs, _ = project
    rows = [["Group", *header]] + [[g, v, e] for g, v, e in zip("ABCDE", MEANS, SEMS)]
    put(figs, "data/table.csv", rows)
    top = recipes(ask(client, render="lazy"))[0]
    assert (top.x, top.y, top.err) == ("Group", (header[0],), "SD"), top


def test_chinese_sem_is_never_paired_with_another_quantity_by_unit(project):
    _, client, figs, _ = project
    timed(figs, ("宽度 (nm)", "SEM 膜厚 (nm)"), MEANS, SEMS)
    top = recipes(ask(client, render="lazy"))[0]
    assert top.err is None, top
    assert adf.error_match("SEM 膜厚 (nm)", ["宽度 (nm)"]) == (None, [])
    assert adf.error_match("SEM 膜厚 (nm)", ["膜厚 (nm)", "n"])[1] == ["膜厚 (nm)"]


def test_chinese_means_with_the_mean_word_on_both_sides_keep_their_error(project):
    _, client, figs, _ = project
    timed(figs, ("平均膜厚 (nm)", "SEM 平均膜厚 (nm)"), MEANS, SEMS)
    top = recipes(ask(client, render="lazy"))[0]
    assert (top.y, top.err) == (("平均膜厚 (nm)",), "SEM 平均膜厚 (nm)"), top


@pytest.mark.parametrize(
    "hint, want",
    [
        ("with error bars", True),
        ("误差线用标准误", True),
        ("不要误差线", False),
        ("SEM depth", False),
        ("看看测量误差", False),
        ("评估误差", False),
        ("不同时间的膜厚，带误差棒", True),
        ("不仅要曲线还要误差棒", True),
        ("分别给出误差棒", True),
        ("不要加误差棒", False),
        ("别画误差棒", False),
        ("误差线不要", False),
        ("无误差棒", False),
        ("not only lines but error bars", True),
        ("no error bars", False),
        ("don't add error bars", False),
        ("error bars not needed", False),
        ("分别画出并加误差棒", True),
        ("区别两组并画误差线", True),
        ("不要图例只要误差棒", True),
        ("误差棒不要图例", True),
        ("no legend just error bars", True),
        ("不要在图上画误差棒", False),
        ("把误差棒去掉", False),
        ("不要图例和误差棒", False),
        ("别加任何误差线", False),
        ("without any error bars", False),
        ("no legend or error bars", False),
        ("不是标准误", False),
        ("并非标准误", False),
        ("是测量值而不是标准误", False),
        ("它不是误差棒", False),
        ("not a standard error", False),
        ("it isn't an error bar", False),
        ("误差棒就不必了", False),
        ("不想要误差棒", False),
        ("不用画什么误差棒", False),
        ("误差棒去除", False),
        ("隐藏误差棒", False),
        ("关掉误差棒", False),
        ("turn off error bars", False),
        ("leave out error bars", False),
        ("exclude error bars", False),
        ("skip the error bars", False),
        ("disable error bars", False),
        ("error bars off", False),
        ("按组别加误差棒", True),
        ("不能没有误差棒", False),
        ("no need to remove error bars", False),
        ("do not omit error bars", False),
    ],
)
def test_said_sem_error(hint, want):
    assert R.said_sem_error(hint) is want


@pytest.mark.parametrize(
    "unit", ["加上", "画出", "给它", "在图上", "在上", "什么 ", "add ", "不要", "  ", "别", "no "]
)
def test_said_sem_error_stays_fast_on_long_input(unit):
    for lead in ("不要", "不是", "no ", "误差棒"):
        started = time.process_time()
        R.said_sem_error(lead + unit * 4000 + "x 误差棒")
        assert time.process_time() - started < 2, (lead, unit)


def test_error_bars_from_words_can_be_switched_back(project):
    _, client, figs, _ = project
    table(figs)
    hint = "depth over time with error bars"
    out = ask(client, render="lazy", hint=hint)
    assert recipes(out)[0].err == SEM
    back = next(i for i in out["items"] if i.get("reading", {}).get("code") == "columns")
    assert back["reading"]["answers"] == {"sem": "measure"}
    measured = ask(client, render="lazy", hint=hint, answers=back["reading"]["answers"])
    top = recipes(measured)[0]
    assert top.err is None and top.y == (DEPTH, SEM), top
    # 再点「SEM 为标准误」、再换回，不会卡在误差线上
    again = next(i for i in measured["items"] if i.get("reading", {}).get("code") == "sem_error")
    stated = ask(client, render="lazy", hint=hint, answers=again["reading"]["answers"])
    back = next(i for i in stated["items"] if i.get("reading", {}).get("code") == "columns")
    assert back["reading"]["answers"] == {"sem": "measure"}


def test_outside_lazy_mode_words_do_not_replace_the_question(project):
    """不是懒模式给不出换回那张：照旧问，两个答案都在问题里。"""
    _, client, figs, _ = project
    table(figs)
    out = ask(client, hint="depth over time with error bars")
    assert (out["kind"], out["question_code"]) == ("ask", "pick_sem")


@pytest.mark.parametrize("header", ["Time (h)", "Group"])
def test_the_switch_back_preview_uses_the_columns_it_draws_when_clicked(project, header):
    _, client, figs, _ = project
    x = ("ZnO", "TiO2", "Al2O3", "SiO2", "MgO") if header == "Group" else (0, 1, 2, 3, 4)
    rows = zip(x, (110, 125, 138, 152, 161), (2, 3, 2, 3, 2), strict=True)
    put(figs, "data/table.csv", [[header, DEPTH, SEM], *(list(r) for r in rows)])
    hint = "depth with SEM error bars"
    out = ask(client, render="lazy", hint=hint)
    at = next(
        i for i, it in enumerate(out["items"]) if it.get("reading", {}).get("code") == "columns"
    )
    preview = recipes(out)[at]
    clicked = ask(client, render="lazy", hint=hint, answers=out["items"][at]["reading"]["answers"])
    top = recipes(clicked)[0]
    assert (preview.x, preview.y, preview.err) == (top.x, top.y, top.err)
