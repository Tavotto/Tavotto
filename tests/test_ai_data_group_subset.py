# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""分组水平很多时按子集画，用户可选（ADR 0178 修订 2026-12-03）。

判据的主语：**这一张备选图实际画了分组列的哪几个水平**，与它说的（`group_levels.keep`、脚本里的 `KEEP`、`unplotted_rows`）是不是同一份。
合成表：长表 `step, species, molecule_count`，每个物种一个已知的峰值（缺省画「峰值最大的前 8 个」，期望的 8 个由测试自己按峰值排出来，不读被测函数）。

反证（每条新判据各做过一次，见各用例的文档串）：把被测的那一步换成恒真 / 恒假，对应用例必红。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_roles as ROLES,
    ai_data_template as tpl,
    pool,
    telemetry,
)
from tavotto.engine.agent_runner import wires
from tests.test_ai_data_propose import (  # noqa: F401
    checks_of,
    commit,
    needs_worker,
    project,
    propose,
    put,
)

STEPS = 30


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def names(n, prefix="sp"):
    return [f"{prefix}{i:02d}" for i in range(n)]


def peaks_of(n, prefix="sp"):
    """每个水平的峰值：互不相同、与名字的字典序无关（7 与 8 / 9 / 12 / 17 都互素，(i·7) mod n 是一个置换）。"""
    return {k: float(((i * 7) % n) * 10 + 5) for i, k in enumerate(names(n, prefix))}


def long_rows(n, *, peaks=None, prefix="sp"):
    """`step, species, molecule_count`：每个水平 `STEPS` 行，值随步数线性长到它的峰值（最后一步取到峰值）。行按「步数在外、水平在内、反着排」写，
    文件里水平第一次出现的顺序与峰值顺序无关。"""
    pk = peaks or peaks_of(n, prefix)
    ks = names(n, prefix)
    rows = [["step", "species", "molecule_count"]]
    for s in range(1, STEPS + 1):
        for k in reversed(ks):
            rows.append([s * 10, k, pk[k] * s / STEPS])
    return rows


def top_by_peak(pk, k=8):
    return [n for n, _ in sorted(pk.items(), key=lambda kv: (-kv[1], kv[0]))][:k]


ANS = {"y": "molecule_count", "x": "step", "group": "species"}


def session_of(resp):
    return P._SESSIONS[resp["session"]]


def trend_item(resp):
    return next(i for i in resp["items"] if i["values"]["family"] == "trend")


def recipe_of(resp, item):
    return session_of(resp).items[item["id"]].recipe


def run(client, figs, rows, *, answers=None, folder="data", **kw):
    put(figs, f"{folder}/long.csv", rows)
    body = {"render": "lazy", "understand": False, **kw}
    if answers is not None:
        body["answers"] = answers
    return propose(client, folder=folder, **body).get_json()


# --------------------------------------------------------------------------- 口径（纯函数）
def test_default_order_is_peak_then_rows_then_casefolded_name_and_empty_peaks_come_last():
    rows = [
        ["g", "y"],
        # peak：a=5（2 行）、B=5（3 行）、c=5（3 行）、D=9、e=-1、f=-3、h 只有文字 / 空
        *[["a", 5], ["a", 1]],
        *[["B", 5], ["B", 2], ["B", 1]],
        *[["c", 5], ["c", 2], ["c", 1]],
        ["D", 9],
        ["e", -1],
        ["f", -3],
        ["f", -5],
        ["h", "x"],
        ["h", ""],
        ["", 100],  # 空分组格不是水平
    ]
    s = adf.level_stats(rows[0], [[str(c) for c in r] for r in rows[1:]], "g", "y")
    assert [d["name"] for d in s] == [
        "D",
        "B",
        "c",
        "a",
        "e",
        "f",
        "h",
    ]  # D=9；B、c 并列 5 且 3 行 > a 的 2 行，B 的 casefold 在 c 前；e > f；h 无峰值
    by = {d["name"]: d for d in s}
    assert by["h"]["peak"] is None and by["h"]["rows"] == 2 and by["f"]["peak"] == -3.0
    assert "" not in by
    # 缺省选中跳过没有峰值的水平
    assert adf.default_group_keep(s, 3) == ["D", "B", "c"]
    assert "h" not in adf.default_group_keep(s, 99)


def test_names_that_cannot_enter_a_recipe_are_listed_but_never_default_selected():
    long_name, ctrl = "L" * (adf.MAX_KEEP_NAME + 1), "bad\x07name"
    rows = [[long_name, "9"], [long_name, "9"], [ctrl, "8"], ["ok", "1"]]
    s = adf.level_stats(["g", "y"], rows, "g", "y")
    assert {d["name"]: d["selectable"] for d in s} == {long_name: False, ctrl: False, "ok": True}
    assert adf.default_group_keep(s) == ["ok"]


def test_many_levels_needs_repeats_and_a_cap():
    def summ(n_levels, per):
        rows = [["g", "y"]] + [[f"L{i:03d}", 1] for i in range(n_levels) for _ in range(per)]
        put_rows = ["g,y"] + [f"{a},{b}" for a, b in rows[1:]]
        p = Path(os.environ["TAVOTTO_DATA_DIR"]) / f"t{n_levels}_{per}.csv"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(put_rows) + "\n", encoding="utf-8")
        return adf.inspect_data_source(p, v2=True)

    assert summ(17, 3).many == {"g": 17} and "g" not in summ(17, 3).groups
    assert summ(adf.MAX_MANY_LEVELS, 2).many == {"g": adf.MAX_MANY_LEVELS}
    assert summ(adf.MAX_MANY_LEVELS + 1, 2).many == {}  # 超过硬上限
    assert summ(40, 1).many == {}  # 每个水平一行：标签 / 编号
    s12 = summ(12, 3)
    assert s12.many == {} and s12.groups == {"g": 12}  # 12 个水平仍是普通分组列
    assert summ(17, 3).to_dict()["groups"] == {}  # 对外摘要里没有它（也就不会进给模型的内容）
    assert "many" not in summ(17, 3).to_dict()


def test_apply_group_keep_keeps_file_order_strips_and_drops_empty_cells():
    rows = [[" a ", "1"], ["b", "2"], ["", "3"], ["a", "4"], ["c", "5"]]
    assert adf.apply_group_keep(["g", "y"], rows, "g", ["a", "c"]) == [
        [" a ", "1"],
        ["a", "4"],
        ["c", "5"],
    ]


# --------------------------------------------------------------------------- 入参形状
@pytest.mark.parametrize(
    "bad",
    [[], ["a"] * 2, names(9), [1, 2], "sp00", [""], [" sp00"], ["x\x00"], ["L" * 41], {"a": 1}],
)
def test_answers_group_keep_shape_is_closed(project, bad):
    _, client, figs, _ = project
    put(figs, "data/long.csv", long_rows(17))
    r = propose(client, render="lazy", understand=False, answers={**ANS, "group_keep": bad})
    assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid"
    assert "sp00" not in r.get_data(as_text=True)  # 错误响应里不带水平名


def test_group_keep_naming_a_level_that_is_not_in_the_column_is_refused(project):
    _, client, figs, _ = project
    put(figs, "data/long.csv", long_rows(17))
    r = propose(
        client, render="lazy", understand=False, answers={**ANS, "group_keep": ["sp00", "nope"]}
    )
    assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid"


def test_group_keep_without_a_many_level_group_is_refused(project):
    _, client, figs, _ = project
    put(figs, "data/long.csv", long_rows(17))
    for answers in (
        {"y": "molecule_count", "x": "step", "group_keep": ["sp00"]},  # 没点名分组列
        {**ANS, "group": "none", "group_keep": ["sp00"]},
    ):
        r = propose(client, render="lazy", understand=False, answers=answers)
        assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid", answers
    put(figs, "data3/long.csv", long_rows(3))  # 3 个水平的普通分组列：不需要也不接受子集
    r = propose(
        client,
        folder="data3",
        render="lazy",
        understand=False,
        answers={**ANS, "group_keep": ["sp00"]},
    )
    assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid"


# --------------------------------------------------------------------------- 17 个水平：缺省画峰值前 8
def test_seventeen_levels_named_as_group_draw_the_top_eight_by_peak(project):
    _, client, figs, _ = project
    pk = peaks_of(17)
    want = top_by_peak(pk)
    out = run(client, figs, long_rows(17), answers=ANS)
    assert out["kind"] == "candidates"
    gl = out["group_levels"]
    assert gl["column"] == "species" and gl["status"] == "subset" and gl["mode"] == "default"
    assert (gl["total"], gl["shown"], gl["max_shown"], gl["truncated"]) == (17, 8, 8, False)
    assert gl["keep"] == want
    assert gl["basis"] == {"code": "group_subset_peak", "params": {"total": 17, "shown": 8}}
    # 全部 17 个水平的清单：按缺省顺序，行数与峰值是真数
    assert [d["name"] for d in gl["levels"]] == top_by_peak(pk, 17)
    assert all(d["rows"] == STEPS and d["selectable"] for d in gl["levels"])
    assert {d["name"]: d["peak"] for d in gl["levels"]} == pk
    # 趋势图是 8 条线（按水平分组），不是混成一条带；用到分组列的备选都带同一份 keep
    trend = trend_item(out)
    assert trend["values"]["group"] == "species" and trend["values"]["group_keep"] == want
    rec = recipe_of(out, trend)
    assert (rec.keep_column, rec.keep_levels) == ("species", tuple(want))
    # 没画的行：另外 9 个水平的行，逐行带原因
    values = adf.inspect_data_source(figs / "data/long.csv", v2=True)
    rows = P.unplotted_rows(values, rec)
    assert len(rows) == 9 * STEPS == trend["unplotted"]["count"]
    assert {(r["column"], r["reason"]) for r in rows} == {("species", "group_not_selected")}
    unsel = {n for n in pk} - set(want)
    at = values.columns.index("species")
    assert {
        values.rows[r["row"] - 2][at] for r in rows
    } == unsel  # 行号 = 文件行号（表头算第 1 行）
    # 「读懂数据」之外的响应里 roles 不重复放水平清单
    assert "group_levels" not in (out.get("roles") or {})
    # 依据里的数：没画的三类各自单数，选了的水平不算没画
    facts = trend["facts"]
    assert facts["skipped_unselected"] == 9 * STEPS and facts["drawn"] == 8 * STEPS
    assert facts["skipped_missing"] == 0 and facts["skipped_other"] == 0 and facts["groups"] == 8
    # 分组列做类别横轴的比较图也按这 8 个水平画
    cmp_items = [i for i in out["items"] if i["values"]["family"] == "comparison"]
    assert cmp_items and all(i["values"]["group_keep"] == want for i in cmp_items)


def test_unplotted_unmet_does_not_count_unselected_levels():
    rows = [
        {"row": 2, "column": "g", "reason": "group_not_selected"},
        {"row": 3, "column": "g", "reason": "group_empty"},
    ]
    assert P.unplotted_unmet(rows) == 1  # 选择不让任务变成「部分完成」；分组格空着仍算


@pytest.mark.parametrize("k", [3, 8])
def test_chosen_levels_are_drawn_in_default_order_not_in_click_order(project, k):
    _, client, figs, _ = project
    pk = peaks_of(17)
    pick = ["sp16", "sp03", "sp09", "sp11", "sp01", "sp13", "sp05", "sp15"][:k]
    out = run(client, figs, long_rows(17), answers={**ANS, "group_keep": pick})
    gl = out["group_levels"]
    ordered = [n for n in top_by_peak(pk, 17) if n in set(pick)]
    assert gl["mode"] == "chosen" and gl["keep"] == ordered and gl["shown"] == k
    assert gl["basis"] == {"code": "group_subset_chosen", "params": {"total": 17, "shown": k}}
    assert len(gl["levels"]) == 17  # 清单仍是全部
    trend = trend_item(out)
    assert trend["values"]["group_keep"] == ordered
    assert trend["unplotted"]["count"] == (17 - k) * STEPS


def test_nine_to_twelve_levels_use_the_same_mechanism_only_when_named_and_are_unchanged_otherwise(
    project,
):
    _, client, figs, _ = project
    for n in (9, 12):
        out = run(client, figs, long_rows(n), answers=ANS, folder=f"d{n}")
        assert out["group_levels"]["total"] == n and len(out["group_levels"]["keep"]) == 8
        assert "group_limit_exceeded" not in {d["reason_code"] for d in out["dropped"]}
        assert trend_item(out)["values"]["group_keep"] == out["group_levels"]["keep"]
        # 没点名：与改动前一致——规则自己不拿 > 8 个水平的列分组，趋势类仍因 group_limit_exceeded 被剔，响应里没有 group_levels
        plain = run(client, figs, long_rows(n), folder=f"p{n}")
        assert "group_levels" not in plain
        codes = [d["reason_code"] for d in plain["dropped"]]
        assert "group_limit_exceeded" in codes
        assert all(i["values"].get("group_keep") is None for i in plain["items"])
        # 第一步的说明：说明里指出是哪一列、几个水平、上限
        drop = next(d for d in plain["dropped"] if d["reason_code"] == "group_limit_exceeded")
        assert drop["params"] == {"column": "species", "levels": n, "max": 8}


def test_exactly_eight_levels_is_the_ordinary_path_with_no_subset(project):
    _, client, figs, _ = project
    out = run(client, figs, long_rows(8), answers=ANS)
    assert "group_levels" not in out
    assert all("group_keep" not in i["values"] for i in out["items"])
    assert trend_item(out)["unplotted"]["count"] == 0


# --------------------------------------------------------------------------- 拒绝并说明
def test_a_label_column_named_as_group_is_refused_with_a_reason(project):
    """每个「水平」只有一行（样品编号 / 文件名）：不拿它分组，响应如实说明——不是静默丢。"""
    _, client, figs, _ = project
    rows = [["step", "species", "molecule_count"]] + [
        [s, f"file_{s:03d}.csv", s * 2.0] for s in range(1, 41)
    ]
    out = run(client, figs, rows, answers=ANS)
    gl = out["group_levels"]
    assert gl["status"] == "rejected" and gl["reason"] == "one_row_per_level"
    assert (gl["column"], gl["levels"], gl["levels_exact"], gl["max"]) == ("species", 40, True, 200)
    assert gl["basis"]["code"] == "group_levels_one_row_per_level"
    assert out["kind"] == "candidates" and all(
        i["values"]["group"] != "species" for i in out["items"]
    )


def test_more_than_two_hundred_levels_is_refused_with_a_reason(project):
    _, client, figs, _ = project
    rows = [["step", "species", "molecule_count"]] + [
        [s, f"id{i:03d}", s + i * 0.5] for i in range(adf.MAX_MANY_LEVELS + 1) for s in (1, 2)
    ]
    out = run(client, figs, rows, answers=ANS)
    gl = out["group_levels"]
    assert (gl["status"], gl["reason"]) == ("rejected", "too_many_levels")
    assert gl["levels"] == adf.MAX_MANY_LEVELS + 1 and gl["max"] == adf.MAX_MANY_LEVELS


def test_a_large_table_refuses_the_subset_with_a_reason_and_does_not_fail(
    project, tmp_path, monkeypatch
):
    """大表（流式扫描）本次不支持子集：点名了分组列 → 如实说明（`large_table`），备选照常出，不是新的失败。"""
    monkeypatch.setattr(adf, "SMALL_BYTES", 0)
    monkeypatch.setattr(adf, "SMALL_ROWS", 50)
    _, client, figs, _ = project
    out = run(client, figs, long_rows(17), answers=ANS)
    assert out["kind"] in ("candidates", "nothing")
    gl = out["group_levels"]
    assert (gl["status"], gl["reason"], gl["levels_exact"]) == ("rejected", "large_table", False)
    assert gl["column"] == "species"
    assert all(i["values"].get("group_keep") is None for i in out.get("items", []))


def test_merged_tables_refuse_the_subset_with_a_reason(project):
    _, client, figs, _ = project
    put(figs, "m/a.csv", long_rows(17))
    put(figs, "m/b.csv", long_rows(17))
    out = propose(
        client,
        folder="m",
        render="lazy",
        understand=False,
        tables=[{"path": "a.csv"}, {"path": "b.csv"}],
        answers={"y": "molecule_count", "x": "step", "group": "species"},
    ).get_json()
    gl = out["group_levels"]
    assert (gl["status"], gl["reason"]) == ("rejected", "merged_tables")


def test_the_prepared_suggestion_keeps_a_many_level_group_and_reports_the_ones_it_cannot_use(
    tmp_path,
):
    rows = long_rows(17)
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in rows) + "\n", encoding="utf-8")
    s = adf.inspect_data_source(p, v2=True)
    got = P.suggested_answers(s, {"y": ["molecule_count"], "x": "step", "group": "species"})
    assert got == {"y": "molecule_count", "x": "step", "group": "species"}
    labels = [["step", "species", "molecule_count"]] + [
        [i, f"f{i}", float(i)] for i in range(1, 41)
    ]
    p2 = tmp_path / "t2.csv"
    p2.write_text("\n".join(",".join(map(str, r)) for r in labels) + "\n", encoding="utf-8")
    s2 = adf.inspect_data_source(p2, v2=True)
    assert "group" not in P.suggested_answers(
        s2, {"y": ["molecule_count"], "x": "step", "group": "species"}
    )
    rej = R.group_rejection(s2, s2, "species")
    assert rej["reason"] == "one_row_per_level" and rej["levels"] == 40


def test_an_id_like_column_name_is_still_a_valid_many_level_group(project):
    """`sample` 这类名字像编号的列（任务举的正例：样品名）被点名也能按子集画，不会被「编号列永不当分组」再次静默丢掉。"""
    _, client, figs, _ = project
    rows = long_rows(17, prefix="S")
    rows[0] = ["step", "sample", "molecule_count"]
    out = run(client, figs, rows, answers={"y": "molecule_count", "x": "step", "group": "sample"})
    assert out["group_levels"]["status"] == "subset" and out["group_levels"]["column"] == "sample"
    assert trend_item(out)["values"]["group"] == "sample"


def test_the_group_dropdown_lists_the_many_level_columns(project):
    _, client, figs, _ = project
    out = run(client, figs, long_rows(17))
    assert "species" in out["roles"]["options"]["group"]
    # 但规则自己不拿它分组
    assert out["roles"]["group"] is None


# --------------------------------------------------------------------------- 配方 / 校验
def _recipe(**kw):
    base = {
        "table": "long.csv",
        "family": "trend",
        "layers": [{"mark": "line", "summary": "none", "role": "main"}],
        "x": "step",
        "y": ["molecule_count"],
        "group": "species",
        "why": "x",
        "keep_column": "species",
        "keep_levels": ["sp00", "sp01"],
    }
    return base | kw


def test_recipe_round_trips_and_is_strict_about_the_pair():
    r = R.FigureRecipe.from_dict(_recipe())
    assert (
        r.to_dict()["keep_levels"] == ["sp00", "sp01"]
        and R.FigureRecipe.from_dict(r.to_dict()) == r
    )
    plain = R.FigureRecipe.from_dict(_recipe(keep_column=None, keep_levels=[]))
    assert "keep_column" not in plain.to_dict() and "keep_levels" not in plain.to_dict()
    for bad in (
        _recipe(keep_levels=[]),
        _recipe(keep_column=None),
        _recipe(keep_levels=names(9)),
        _recipe(keep_levels=[1]),
    ):
        with pytest.raises(R.RecipeError):
            R.FigureRecipe.from_dict(bad)


def _validate(tmp_path, recipe, rows=None):
    p = tmp_path / "long.csv"
    p.write_text(
        "\n".join(",".join(map(str, r)) for r in (rows or long_rows(17))) + "\n", encoding="utf-8"
    )
    prof = adf.profile_folder(tmp_path)
    vals = adf.inspect_data_source(p, v2=True)
    return [
        (x.code, x.detail)
        for x in R.validate_recipe(prof, recipe, confirmed=R.Confirmed(), values=vals)
    ]


def test_validate_recipe_accepts_a_subset_and_names_each_way_it_can_be_wrong(tmp_path):
    ok = R.FigureRecipe.from_dict(_recipe())
    assert _validate(tmp_path, ok) == []
    # 没有子集时同一份配方因为分组太多被拒（子集不是绕过上限，是真的把水平数降到上限内）
    no_keep = replace(ok, keep_column=None, keep_levels=())
    assert [c for c, _ in _validate(tmp_path, no_keep)] != []
    cases = {
        "unknown_level": replace(ok, keep_levels=("sp00", "nope")),
        "role": replace(ok, group=None, keep_column="species"),
        "not_a_group": replace(ok, keep_column="step", group="step"),
        "count": replace(ok, keep_levels=tuple(names(9))),
        "duplicate": replace(ok, keep_levels=("sp00", "sp00")),
        "name": replace(ok, keep_levels=("sp00", "x" * 41)),
        "exclusive": replace(ok, numcat=("species",)),
    }
    for detail, rec in cases.items():
        got = _validate(tmp_path, rec)
        assert ("group_keep_invalid", detail) in got, (detail, got)
    assert _validate(tmp_path, replace(ok, keep_column="nope"))[0][0] == "column_not_found"


def test_a_subset_that_leaves_too_few_points_is_judged_on_the_kept_rows_only(tmp_path):
    """取值规则只看保留的行：被丢掉的水平里的缺陷（这里是每个水平都只有 1 个点的比较类箱线）不连累被选的水平。"""
    rows = [["step", "species", "molecule_count"]]
    for k in names(17):
        n = 6 if k in ("sp00", "sp01") else 2
        rows += [[s, k, float(s)] for s in range(1, n + 1)]
    box = {
        "table": "long.csv",
        "family": "comparison",
        "layers": [{"mark": "box", "summary": "none", "role": "main"}],
        "x": "species",
        "y": ["molecule_count"],
        "why": "x",
        "keep_column": "species",
        "keep_levels": ["sp00", "sp01"],
    }
    assert _validate(tmp_path, R.FigureRecipe.from_dict(box), rows) == []


# --------------------------------------------------------------------------- 脚本 / 渲染 / 提交
@needs_worker
def test_the_generated_script_has_a_literal_keep_draws_eight_groups_and_runs_on_its_own(project):
    _, client, figs, _ = project
    want = top_by_peak(peaks_of(17))
    out = run(client, figs, long_rows(17), answers=ANS)
    trend = trend_item(out)
    sess = session_of(out)
    item = sess.items[trend["id"]]
    P.ensure_thumbnail(sess.project, sess.id, item.id)
    script = sess.dir / "tavotto_figures" / f"{item.stem}.py"
    text = script.read_text(encoding="utf-8")
    assert f"KEEP_COLUMN = 'species'\nKEEP = {want!r}\n" in text
    assert "apply_group_keep(header, rows, KEEP_COLUMN, KEEP)" in text
    code = f"""
import runpy
import matplotlib.pyplot as plt
runpy.run_path({str(script)!r}, run_name="__main__")
ax = plt.gcf().axes[0]
labels = [t.get_text() for t in ax.get_legend().get_texts()]
print(repr(sorted(labels)))
"""
    got = subprocess.run(
        [pool.find_worker_python(), "-c", code],
        cwd=script.parent,
        env={**os.environ, "MPLBACKEND": "Agg", "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    assert got.returncode == 0, got.stderr
    assert eval(got.stdout.strip().splitlines()[-1]) == sorted(want)  # noqa: S307 - 自己打印的列表


@needs_worker
def test_commit_rechecks_the_subset_and_the_drawn_data_matches_it(project, caplog, monkeypatch):
    _, client, figs, _ = project
    sent: list = []
    monkeypatch.setattr(telemetry, "capture", lambda *a, **k: sent.append((a, k)) or True)
    caplog.set_level(logging.DEBUG)
    marks = {k: f"ZZLEVEL{i:02d}Q" for i, k in enumerate(names(17))}
    rows = [[c if c not in marks else marks[c] for c in r] for r in long_rows(17)]
    want = top_by_peak({marks[k]: v for k, v in peaks_of(17).items()})
    out = run(client, figs, rows, answers=ANS)
    trend = trend_item(out)
    assert out["group_levels"]["keep"] == want
    done = commit(client, out["session"], trend["id"]).get_json()
    assert done["task"]["outcome"] == "completed", done
    checks = checks_of(done["task"]["task_id"])
    assert checks["goal.rows_plotted"][0] == "verified"  # 未选中的水平的行不让任务变成部分完成
    assert done["unplotted"]["count"] == 9 * STEPS
    assert {r["reason"] for r in done["unplotted"]["rows"]} == {"group_not_selected"}
    assert any(k.startswith("data") and v[0] == "verified" for k, v in checks.items()), checks
    scripts = list((figs / "data" / "tavotto_figures").glob("*.py"))
    body = "".join(
        p.read_text(encoding="utf-8") for p in scripts if not p.name.startswith("tavotto_plot_")
    )
    assert f"KEEP = {want!r}" in body
    # 隐私：水平名只在本机响应与用户自己的图脚本里；日志 / 遥测里没有。任务历史库里：没被选中的水平的名字一个都没有，也没有这条配方的 `keep_levels`
    # （画出来的 8 个水平的名字在核对记录的标签里——「画了什么」的指纹标签，没画子集的图里每个分组的名字本来就在那里，不是这次新增的去处）
    from tavotto.engine import ai_history

    db = Path(ai_history.DB_PATH)
    blob = (db.read_bytes() if db.exists() else b"").decode("utf-8", "ignore")
    log = caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    assert "keep_levels" not in blob and "KEEP" not in blob
    for name in marks.values():
        if name not in want:
            assert name not in blob, "没画的水平名进了任务历史库"
        assert name not in log, "水平名进了日志"
        assert name not in json.dumps(sent, default=str), "水平名进了遥测"
    assert "species" not in json.dumps(
        sent, default=str
    )  # 遥测里只有既有的事件名与白名单字段，没有列名


def test_a_long_cjk_level_name_still_gives_a_recognisable_source_comment(project):
    _, client, figs, _ = project
    long_cjk = [
        f"超长的物种名称第{i:02d}号" + "字" * 20 for i in range(17)
    ]  # 31 个字符 <= MAX_KEEP_NAME
    assert all(len(n) <= adf.MAX_KEEP_NAME for n in long_cjk)
    rows = long_rows(17)
    mapping = dict(zip(names(17), long_cjk, strict=True))
    rows = [[mapping.get(c, c) for c in r] for r in rows]
    out = run(client, figs, rows, answers=ANS)
    sess = session_of(out)
    item = sess.items[trend_item(out)["id"]]
    assert len(item.recipe.keep_levels) == 8
    rendered = tpl.render_recipe_script(
        next(t for t in adf.profile_folder(figs / "data").tables),
        item.recipe,
        data_rel="long.csv",
        stem="s",
    )
    head = rendered.script if hasattr(rendered, "script") else rendered[0]
    parsed = tpl.parse_source_comment(head)
    assert parsed == {"data": "long.csv", "sheet": None}


# --------------------------------------------------------------------------- 不变性与隐私
def _case():
    rows = long_rows(17)
    return {
        "id": "gs17",
        "tables": {"t.csv": "\n".join(",".join(map(str, r)) for r in rows) + "\n"},
        "roles": {"step": "ordered_x", "species": "group", "molecule_count": "measure"},
        "expect_default": {"x": "step", "y": ["molecule_count"], "group": None},
        "model_answer": {
            "columns": [
                {"name": "step", "role": "ordered_x"},
                {"name": "species", "role": "group"},
                {"name": "molecule_count", "role": "measure"},
            ],
            "picks": {"y": "unsure", "x": "unsure", "group": "unsure"},
        },
    }


def test_the_request_sent_to_the_model_does_not_depend_on_the_many_level_fact(
    tmp_path, monkeypatch
):
    """「读懂数据」外发的内容（真发出去的请求体，假传输记录）有 / 无这次的水平清单事实逐字相同：`many` 不进摘要、不进提示；
    反证：把 `many` 塞进 `_table_payload` 的 `groups`，下面两份请求体立刻不同。"""
    import data_figure_cases as D
    import data_figure_roles as DR

    case = _case()

    def body_of(root):
        t = DR.scripted(case, "anthropic")
        with DR.isolated_cache():  # 空缓存：第二次也真发一次（不被第一次的缓存挡住）
            DR.run_case(case, root, conn=D.fake_conn("anthropic"), post=t)
        assert t.calls, "没有发出请求"
        return [c["body"] for c in t.calls]

    with_many = body_of(tmp_path / "a")
    real = adf.many_levels
    monkeypatch.setattr(adf, "many_levels", lambda *a, **k: {})
    without_many = body_of(tmp_path / "b")
    monkeypatch.setattr(adf, "many_levels", real)
    assert with_many == without_many
    text = json.dumps(with_many, ensure_ascii=False)
    assert (
        "sp00" in text
    )  # 每列最多 20 条文字样本照旧（17 个水平都在这 20 条里，它们是同一个出处的老内容）
    entry = adf.profile_folder(tmp_path / "a" / "gs17").tables[0]
    values = adf.inspect_data_source(tmp_path / "a" / "gs17" / "t.csv", v2=True)
    assert values.many == {"species": 17}
    _sys, user = ROLES.build_request(entry, values, None)
    assert json.loads(user.split("<data>\n")[1].split("\n</data>")[0])["groups"] == {}


def test_ordinary_group_requests_are_unchanged_apart_from_the_module_name(project):
    """分组 ≤ 8 个水平：响应里没有任何新键（`group_levels` / `group_keep`），脚本里没有 `KEEP`。"""
    _, client, figs, _ = project
    for n in (3, 8):
        out = run(client, figs, long_rows(n), answers=ANS, folder=f"o{n}")
        assert "group_levels" not in out
        for it in out["items"]:
            assert "group_keep" not in it["values"]
            assert "group_keep" not in recipe_of(out, it).to_dict()


# --------------------------------------------------------------------------- 与 #2526 / #2531 / #2532 的交叉点
def test_few_points_gate_looks_at_the_whole_table_not_the_selected_levels(project):
    """#2526「少于 3 行不直接出图」的主语是选中那张表的行数：按子集过滤后只剩 2 个点也不触发它（现状，如实断言）。
    这时各图自己的取值规则照旧管：趋势类 `trend_too_few_x`、拟合线 `fit_line_n_small`、箱线 `box_violin_n_small` 剔掉，剩下散点 / 分组点 / ECDF / 柱——不是死路，也不是错图。"""
    _, client, figs, _ = project
    rows = long_rows(17)
    keep_rows = [r for r in rows[1:] if r[1] != "sp03" or r[0] <= 20]  # sp03 只剩 2 行
    out = run(client, figs, [rows[0], *keep_rows], answers={**ANS, "group_keep": ["sp03"]})
    assert out["kind"] == "candidates" and "too_few_points" not in (out.get("reasons") or [])
    fams = {i["values"]["family"] for i in out["items"]}
    assert "trend" not in fams and fams
    codes = {d["reason_code"] for d in out["dropped"]}
    assert {"trend_too_few_x", "fit_line_n_small"} <= codes
    assert out["group_levels"]["keep"] == ["sp03"]


def test_constant_x_is_judged_on_the_selected_levels_too(project):
    """#2526 的常数列判定（整表）与子集：整表横轴有变化、被选水平里只有一个取值时，关系图（点落在一条竖线上）被拒（`x_single_valued`）；
    同一张表默认选中别的水平时散点仍在。这是收紧：常数列按「过滤之后的行」判，与 `constant_with_cells` 先套规则再判同一思路。"""
    _, client, figs, _ = project
    rows = [["step", "species", "molecule_count"]] + [
        [5 if k == "sp02" else s * 10, k, float(i * s + 1)]
        for s in range(1, 31)
        for i, k in enumerate(names(17))
    ]
    bad = run(client, figs, rows, answers={**ANS, "group_keep": ["sp02"]})
    assert "relationship" not in {i["values"]["family"] for i in bad["items"]}
    assert "x_single_valued" in {d["reason_code"] for d in bad["dropped"]}
    good = run(client, figs, rows, answers=ANS, folder="d2")
    assert "relationship" in {i["values"]["family"] for i in good["items"]}


def test_x_not_usable_note_and_group_levels_coexist_without_repeats(project):
    """#2526 的 `x_not_usable`（点名的横轴没被采用）与本功能的 `group_levels` 同时出现：各自一次、不重复，两次相同请求的响应顺序一致（前端依据行按固定顺序接句）。"""
    _, client, figs, _ = project
    rows = [["batch", "step", "species", "molecule_count"]] + [[1, *r] for r in long_rows(17)[1:]]
    answers = {"y": "molecule_count", "x": "batch", "group": "species"}
    a = run(client, figs, rows, answers=answers)
    b = run(client, figs, rows, answers=answers, folder="d2")
    for out in (a, b):
        notes = [d for d in out["dropped"] if d["reason_code"] == "x_not_usable"]
        assert len(notes) == 1 and notes[0]["params"]["column"] == "batch"
        assert out["group_levels"]["status"] == "subset"
    assert [d["reason_code"] for d in a["dropped"]] == [d["reason_code"] for d in b["dropped"]]
    assert list(a) == list(b)


def test_x_measure_and_group_keep_take_effect_together(project):
    """#2532 的 `x_measure`（横轴是测量值：趋势类不出、散点排前）与 `group_keep`（只画 3 个水平）一起生效。"""
    _, client, figs, _ = project
    out = run(
        client,
        figs,
        long_rows(17),
        answers={**ANS, "x_measure": "step", "group_keep": ["sp01", "sp05", "sp09"]},
    )
    fams = [i["values"]["family"] for i in out["items"]]
    assert fams[0] == "relationship" and "trend" not in fams
    assert out["items"][0]["values"]["group_keep"] == out["group_levels"]["keep"]
    assert len(out["group_levels"]["keep"]) == 3 and out["group_levels"]["mode"] == "chosen"


@needs_worker
def test_eight_long_named_levels_keep_the_new_layout_guarantees(tmp_path):
    """#2531 的版面（类别刻度不相碰、纵轴标题不截断）对子集画出的 8 个水平仍然成立：真渲染每张带类别刻度的比较图并量刻度矩形。"""
    from tests.test_ai_data_layout_labels import _measure, _scripts

    long_names = {k: f"Saccharomyces strain {k.upper()} (clone)" for k in names(17)}
    rows = [long_rows(17)[0]] + [[r[0], long_names[r[1]], r[2]] for r in long_rows(17)[1:]]
    scripts = _scripts(tmp_path, rows[0], rows[1:], answers=ANS)
    seen = 0
    for code, script in scripts.items():
        text = script.read_text(encoding="utf-8")
        assert "KEEP = [" in text
        if "category_labels" in text:
            m = _measure(script, tmp_path)
            assert not m["clash"] and m["inside_ticks"], (code, m)
            assert len(m["ticks"]) == 8
            seen += 1
    assert seen >= 1
    trend = next(p for c, p in scripts.items() if c.startswith("line"))
    m = _measure(trend, tmp_path)
    x0, y0, x1, y1 = m["ylabel_box"]
    w, h = m["canvas"]
    assert (
        m["ylabel"] and x0 >= -1 and y0 >= -1 and x1 <= w + 1 and y1 <= h + 1
    )  # 纵轴标题在画布里（数值轴的刻度名量到的是视野外的刻度，不在此判）
