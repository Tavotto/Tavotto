# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""`SEM depth` 与 `depth` 并列：SEM 可能是扫描电镜，也可能是标准误（ADR 0178 修订 2026-12-28）。

判据的主语是真实 `propose` / `commit` 的响应与生成的脚本：没有说明之前，扫描电镜的读数不会变成误差线；说明了是标准误才画误差线。"""

from __future__ import annotations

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


@pytest.mark.parametrize(
    "hint, want",
    [
        ("with error bars", True),
        ("误差线用标准误", True),
        ("不要误差线", False),
        ("SEM depth", False),
    ],
)
def test_said_sem_error(hint, want):
    assert R.said_sem_error(hint) is want


def timed(figs, header, *columns):
    rows = [["Time (h)", *header]] + [[i, *cells] for i, cells in enumerate(zip(*columns))]
    put(figs, "data/table.csv", rows)


MEANS, SEMS = (30, 41, 52, 66, 71), (1.5, 2.1, 2.4, 3.2, 3.9)
COUNTS, SDS = (6, 7, 8, 9, 6), (3.7, 5.6, 6.8, 9.6, 9.6)


def summary(figs):
    return adf.inspect_data_source(figs / "data" / "table.csv", v2=True)


@pytest.mark.parametrize(
    "header, extra",
    [
        # 两侧都带均值词
        (("平均膜厚 (nm)", "SEM 平均膜厚 (nm)"), ()),
        (("膜厚均值", "SEM 膜厚均值"), ()),
        (("mean_depth", "SEM_mean_depth"), ()),
        # 样本量列说明这是汇总表
        (("depth", "SEM depth", "n (count)"), (COUNTS,)),
        (("depth", "SEM depth", "n=6"), (COUNTS,)),
        (("depth", "SEM depth", "N"), (COUNTS,)),
        (("depth", "SEM depth", "Sample size"), (COUNTS,)),
        (("膜厚 (nm)", "SEM 膜厚 (nm)", "样本量"), (COUNTS,)),
        (("膜厚 (nm)", "SEM 膜厚 (nm)", "例数"), (COUNTS,)),
        # 没写是谁的置信区间
        (("膜厚", "SEM 膜厚", "95%置信区间"), (SDS,)),
    ],
)
def test_summary_tables_keep_their_error_bars(project, header, extra):
    _, client, figs, _ = project
    timed(figs, header, MEANS, SEMS, *extra)
    out = ask(client, render="lazy")
    mean, sem = header[:2]
    top = recipes(out)[0]
    assert (top.y, top.err, top.err_kind) == ((mean,), sem, "sem"), top
    assert not any(i.get("reading", {}).get("code") == "sem_error" for i in out["items"])
    assert not any(d["question_code"] == "pick_sem" for d in out.get("defaults", []))
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


@pytest.mark.parametrize(
    "header",
    [
        # 表里还有另一个误差列：没写是谁的，或写的是同一个量
        ("膜厚 (nm)", "SEM 膜厚 (nm)", "标准差"),
        ("膜厚 (nm)", "SEM 膜厚 (nm)", "膜厚标准差 (nm)"),
        ("膜厚", "SEM 膜厚", "标准误"),
        ("depth", "SEM depth", "95% CI"),
        ("depth", "SEM depth", "STD"),
        ("depth", "SEM depth", "SD depth"),
        ("depth", "SEM depth", "SD"),
    ],
)
def test_another_error_column_means_sem_is_not_a_curve(project, header):
    _, client, figs, _ = project
    timed(figs, header, MEANS, SEMS, SDS)
    out = ask(client, render="lazy")
    mean, sem = header[:2]
    assert all(sem not in r.y for r in recipes(out))
    assert R.error_columns(summary(figs))[sem] == "sem"
    assert not R.ambiguous_sem_columns(summary(figs))
    assert not any(d["question_code"] == "pick_sem" for d in out.get("defaults", []))


@pytest.mark.parametrize(
    "header",
    [
        ("膜厚 (nm)", "SEM 膜厚 (nm)", "标准差 (nm)"),
        ("膜厚 (nm)", "SEM 膜厚 (nm)", "膜厚标准差 (nm)"),
    ],
)
def test_a_standard_deviation_column_keeps_its_error_bars(project, header):
    _, client, figs, _ = project
    timed(figs, header, MEANS, SEMS, SDS)
    out = ask(client, render="lazy")
    mean, _sem, sd = header
    top = recipes(out)[0]
    assert (top.y, top.err, top.err_kind) == ((mean,), sd, "sd"), top
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


@pytest.mark.parametrize(
    "header",
    [
        ("thickness (nm)", "SEM thickness (nm)"),
        ("膜厚 (nm)", "SEM 膜厚 (nm)"),
        ("size (nm)", "SEM size (nm)"),
    ],
)
def test_microscope_pairs_switch_both_ways(project, header):
    _, client, figs, _ = project
    timed(figs, header, MEANS, SEMS)
    plain, sem = header
    first = ask(client, render="lazy")
    top = recipes(first)[0]
    assert (top.y, top.err) == ((plain, sem), None), top
    offered = next(i for i in first["items"] if i.get("reading", {}).get("code") == "sem_error")
    stated = ask(client, render="lazy", answers=offered["reading"]["answers"])
    got = recipes(stated)[0]
    assert (got.y, got.err) == ((plain,), sem), got
    done = commit(client, stated["session"], stated["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    assert any(i.get("reading", {}).get("code") == "columns" for i in stated["items"])
    back = ask(client, render="lazy", answers={})
    assert (recipes(back)[0].y, recipes(back)[0].err) == (top.y, None)


@pytest.mark.parametrize(
    "header",
    [
        # 别的量的误差列、别的量的 SEM 列、测到的计数说明不了这一对
        ("depth", "SEM depth", "Temperature SD"),
        ("膜厚", "SEM 膜厚", "温度标准差"),
        ("depth", "SEM depth", "SEM width"),
        ("depth", "SEM depth", "Count (cells)"),
    ],
)
def test_statistics_of_another_quantity_are_not_evidence(project, header):
    _, client, figs, _ = project
    timed(figs, header, MEANS, SEMS, SDS)
    out = ask(client, render="lazy")
    top = recipes(out)[0]
    assert header[1] in top.y and top.err is None, top
    assert R.ambiguous_sem_columns(summary(figs)) == ((header[1], header[0]),)
