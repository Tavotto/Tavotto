"""照着论文图来画（ADR 0178 修订 2026-12-25 六）：参考图只给画法与配色，数据、误差与能不能画仍由用户的表定。"""

from __future__ import annotations

import base64
import io
import json
from dataclasses import replace

import pytest

from tavotto import app as app_mod
from tavotto.engine import (
    ai_data_look as look_mod,
    ai_data_propose as propose_mod,
    ai_data_recipe as recipe_mod,
    ai_data_template as tpl,
    ai_structured,
    palettecolor,
)

GROUPS = "treatment,viability\n" + "".join(
    f"{g},{m + d}\n"
    for g, m in (("Control", 98), ("Low", 84), ("High", 37))
    for d in range(-4, 5, 2)
)
TWO = "dose,genotype,response\n" + "".join(
    f"{d},{g},{m + e}\n"
    for d, m in (("0 nM", 20), ("10 nM", 40))
    for g, m2 in (("WT", 0), ("KO", 9))
    for e in (m2, m2 + 1, m2 + 3, m2 + 4)
)
SUMMARY = "group,mean,sd\nA,3.1,0.4\nB,4.6,0.5\nC,2.2,0.3\n"


def _propose(root, text, **look):
    (root / "t.csv").write_text(text, encoding="utf-8")
    answers = {"look": look} if look else {}
    res = propose_mod.propose(
        root,
        project=str(root),
        folder="",
        table="t.csv",
        answers=answers,
        render="lazy",
        understand=False,
    )
    assert res["kind"] == "candidates"
    items = [propose_mod.get_item(str(root), res["session"], i["id"])[1] for i in res["items"]]
    return res, [i.recipe for i in items]


def _png(*colors, size=60) -> bytes:
    from PIL import Image

    im = Image.new("RGB", (size * max(len(colors), 1), size), "white")
    for i, c in enumerate(colors):
        im.paste(c, (i * size + 5, 5, (i + 1) * size - 5, size - 5))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ---- 模型的回复是闭集
def test_every_chart_code_is_a_real_candidate():
    assert {c for codes in look_mod.CHARTS.values() for c in codes} <= set(
        recipe_mod.CANDIDATE_CODES
    )


def test_parse_drops_what_is_not_in_the_closed_set():
    got = look_mod.parse(
        {
            "chart": "bar",
            "error": "p<0.05",
            "raw_points": "yes",
            "log_y": True,
            "panels": True,
            "colors": ["#0072B2", "#0072b2", "red", 3, "#zzzzzz"],
            "values": [1, 2],
            "note": "x",
        }
    )
    assert got.to_dict() == {"chart": "bar", "panels": 1, "colors": ["#0072b2"], "log_y": True}


@pytest.mark.parametrize("bad", [None, [], {}, {"chart": "bars"}, {"chart": ["bar"]}])
def test_parse_refuses_an_unknown_chart(bad):
    with pytest.raises(ValueError):
        look_mod.parse(bad)


def test_a_bad_look_in_answers_counts_as_none():
    assert "look" not in propose_mod.parse_answers({"look": {"chart": "nope"}})
    assert "look" not in propose_mod.parse_answers({"look": "bar"})


# ---- 画法用在表上
def test_same_chart_goes_first_with_its_colours_and_points(tmp_path):
    res, recs = _propose(
        tmp_path, GROUPS, chart="bar", raw_points=True, colors=["#c03050", "#2060a0", "#e0b030"]
    )
    assert res["items"][0]["title_code"] == "bar_error" and res["items"][0]["bar_points"] is True
    assert res["look"] == {"matched": True, "unmet": [], "known": True, "colors": True}
    assert recs[0].palette[:3] == ("#c03050", "#2060a0", "#e0b030") and recs[0].color_by_x
    assert all(r.palette == recs[0].palette for r in recs)


def test_a_chart_outside_the_usual_four_is_drawn_from_the_same_columns(tmp_path):
    _res, plain = _propose(tmp_path, GROUPS)
    res, recs = _propose(tmp_path, GROUPS, chart="violin")
    assert "violin_points" not in [r.why for r in plain]
    assert res["items"][0]["title_code"] == "violin_points"
    assert (recs[0].x, recs[0].y) == (plain[0].x, plain[0].y)
    assert len(recs) <= recipe_mod.MAX_CANDIDATES


def test_grouped_bars_keep_both_category_columns(tmp_path):
    _res, recs = _propose(tmp_path, TWO, chart="grouped_bar", colors=["#000000", "#e0a030"])
    assert (recs[0].x, recs[0].group) == ("dose", "genotype") and not recs[0].color_by_x


@pytest.mark.parametrize("error", ["sem", "ci95"])
def test_a_redrawn_chart_keeps_the_error_the_user_picked(tmp_path, error):
    (tmp_path / "t.csv").write_text(TWO, encoding="utf-8")
    res = propose_mod.propose(
        tmp_path,
        project=str(tmp_path),
        folder="",
        table="t.csv",
        answers={"look": {"chart": "grouped_bar"}, "error": error},
        render="lazy",
        understand=False,
    )
    rec = propose_mod.get_item(str(tmp_path), res["session"], res["items"][0]["id"])[1].recipe
    assert (rec.x, rec.group) == ("dose", "genotype")
    assert propose_mod.error_of(rec) == error and res["error_confirmed"] is True


def test_what_the_table_cannot_give_is_never_faked(tmp_path):
    res, recs = _propose(tmp_path, SUMMARY, chart="violin", error="sem", raw_points=True)
    _p, plain = _propose(tmp_path, SUMMARY)
    assert res["look"]["matched"] is False and res["look"]["unmet"] == ["chart"]
    assert recs[0] == plain[0]
    res, recs = _propose(tmp_path, SUMMARY, chart="bar", error="sem", raw_points=True)
    # 表里写明是 SD：参考图画的是 SEM 也不改名；没有原始值就不画点
    assert recs[0].err_kind == "sd" and "raw_points" in res["look"]["unmet"]


def test_unrecognised_reference_changes_nothing(tmp_path):
    res, recs = _propose(tmp_path, GROUPS, chart="other", colors=["#ff00ff"])
    _p, plain = _propose(tmp_path, GROUPS)
    assert recs == plain
    assert res["look"] == {"matched": False, "unmet": ["chart"], "known": False, "colors": False}


def test_error_style_follows_the_reference_until_the_user_picks(tmp_path):
    _res, recs = _propose(tmp_path, GROUPS, chart="bar", error="sem")
    assert propose_mod.error_of(recs[0]) == "sem"
    ans = {"look": {"chart": "bar", "error": "sem"}, "error": "ci95"}
    res = propose_mod.propose(
        tmp_path,
        project=str(tmp_path),
        folder="",
        table="t.csv",
        answers=ans,
        render="lazy",
        understand=False,
    )
    assert res["items"][0]["error"] == "ci95"


def test_a_purpose_picked_later_wins_over_the_reference(tmp_path):
    (tmp_path / "t.csv").write_text(GROUPS, encoding="utf-8")
    res = propose_mod.propose(
        tmp_path,
        project=str(tmp_path),
        folder="",
        table="t.csv",
        render="lazy",
        understand=False,
        answers={"look": {"chart": "bar"}, "purpose": "distribution"},
    )
    assert res["items"][0]["title_code"] != "bar_error" and res["look"]["matched"] is False


@pytest.mark.parametrize("chart", ["bar", "box", "violin", "points"])
def test_every_category_coloured_chart_renders(tmp_path, chart):
    """真渲染并过落盘前同一道指纹核对：换颜色不改画了什么。"""
    res, _recs = _propose(
        tmp_path, GROUPS, chart=chart, raw_points=True, colors=["#111111", "#d08020"]
    )
    assert propose_mod.ensure_thumbnail(
        str(tmp_path), res["session"], res["items"][0]["id"]
    ).is_file()


def test_without_a_reference_the_script_is_unchanged(tmp_path):
    _res, recs = _propose(tmp_path, GROUPS)
    assert not any(r.palette or r.color_by_x for r in recs)
    assert tpl.palette_of(recs[0]) == list(tpl.PALETTE)
    assert not {"palette", "color_by_x"} & set(recs[0].to_dict())


def test_the_model_cannot_write_a_palette():
    assert not {"palette", "color_by_x"} & set(recipe_mod._RECIPE_KEYS)


# ---- 配色
def test_colours_snap_to_the_pixels_of_the_image():
    assert look_mod.snap_colors(_png("#0072b2", "#d55e00"), ("#0878b1", "#d05a08")) == (
        "#0072b2",
        "#d55e00",
    )
    assert look_mod.snap_colors(b"not an image", ("#0878b1",)) == ("#0878b1",)


def test_thin_lines_do_not_take_their_washed_out_edge():
    """细线：发白的边缘像素比线本身多，仍取线的颜色。"""
    from PIL import Image

    im = Image.new("RGB", (90, 60), "white")
    im.paste("#a5cddb", (10, 10, 80, 16))
    im.paste("#8dceec", (10, 16, 80, 20))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    assert look_mod.snap_colors(buf.getvalue(), ("#8ccfdf",)) == ("#8dceec",)


def test_close_colours_are_told_apart_and_the_palette_never_shrinks():
    got = look_mod.usable_palette(("#3060a0", "#3464a4", "#fffde0"), tpl.PALETTE)
    assert len(got) == len(tpl.PALETTE) == len(set(got)) and got[0] == "#3060a0"
    assert palettecolor.delta_e(got[0], got[1]) >= palettecolor.MIN_DELTA_E
    assert palettecolor.contrast_ratio(got[2]) >= look_mod.MIN_CONTRAST
    assert look_mod.usable_palette((), tpl.PALETTE) == ()


# ---- 外发与接口
CONN = {"model": "gpt-6-luna", "provider_id": "p"}


def _answering(monkeypatch, value=None, reason=""):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        ok = value is not None
        return ai_structured.StructuredResult(ok, value=value, reason=reason)

    monkeypatch.setattr(ai_structured, "call_structured", fake)
    return seen


def test_only_the_cleaned_image_is_sent(monkeypatch):
    from PIL import Image, PngImagePlugin

    seen = _answering(monkeypatch, {"chart": "bar", "colors": []})
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "SECRET-NAME")
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "red").save(buf, "PNG", pnginfo=info)
    assert look_mod.read(buf.getvalue(), conn=CONN)["chart"] == "bar"
    assert len(seen["images"]) == 1 and seen["user"] == "这是参考图。"
    assert seen["system"] == look_mod.SYSTEM and seen["pinned"] is True
    assert b"SECRET-NAME" not in base64.b64decode(seen["images"][0].data)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod.engine_ai_data_gate, "enabled", lambda: True)
    monkeypatch.setattr(app_mod, "current_ctx", lambda: None)
    return app_mod.app.test_client()


def _post(client, data: bytes):
    body = json.dumps({"data_base64": base64.b64encode(data).decode()})
    return client.post("/api/ai/data-figure/look", data=body)


def test_endpoint_returns_the_look(client, monkeypatch):
    monkeypatch.setattr(look_mod, "_connection", lambda: (CONN, False))
    _answering(monkeypatch, {"chart": "box", "colors": []})
    r = _post(client, _png("#0072b2"))
    assert r.status_code == 200 and r.json["look"]["chart"] == "box"
    assert r.headers["Cache-Control"] == "no-store"


def test_endpoint_failures_have_stable_codes(client, monkeypatch):
    monkeypatch.setattr(look_mod, "_connection", lambda: (None, True))
    seen = _answering(monkeypatch, None, "timeout")
    assert _post(client, _png("red")).json["code"] == "no_connection"
    monkeypatch.setattr(look_mod, "_connection", lambda: (CONN, False))
    r = _post(client, b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    assert (r.status_code, r.json["code"]) == (400, "reference_unsupported")
    assert _post(client, b"junk").status_code == 400
    monkeypatch.setattr(look_mod, "_sees", lambda conn: False)
    assert _post(client, _png("red")).json["code"] == "no_vision"
    assert not seen  # 到这里为止一次都没有发出去
    monkeypatch.setattr(look_mod, "_sees", lambda conn: True)
    r = _post(client, _png("red"))
    assert (r.status_code, r.json["code"]) == (502, "failed")


def test_ai_turned_off_means_nothing_is_sent(monkeypatch):
    monkeypatch.setattr(look_mod.choice_mod, "pinned", lambda: ("off", None))
    seen = _answering(monkeypatch, {"chart": "bar"})
    with pytest.raises(look_mod.LookError) as e:
        look_mod.read(_png("red"))
    assert e.value.code == "no_connection" and not seen


# ---- 照参考图画时不改变表的意思（合并前审查的反例）
def _table(head, rows) -> str:
    return head + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)


CELLS = _table(
    "treatment,sex,response",
    [
        (t, s, m + k + e)
        for t, m in (("Veh", 10), ("Drug", 20))
        for s, k in (("F", 0), ("M", 6))
        for e in (0, 1, 2.5, 3)
    ],
)
DOSE = _table("dose,signal", [(0.001, 2), (0.01, 5), (0.1, 30), (1, 200), (10, 900), (100, 1500)])


def _levels(names, head="arm") -> str:
    means = (20, 60, 40, 30)
    return _table(f"{head},response", [(n, m + e) for n, m in zip(names, means) for e in range(6)])


@pytest.mark.parametrize("chart", ["box", "violin", "ecdf"])
def test_a_second_grouping_is_never_dropped(tmp_path, chart):
    """每格只有 4 个值，分组箱线图画不了：不能退成把 F 和 M 混在一个箱里还说画好了。"""
    res, recs = _propose(tmp_path, CELLS, chart=chart)
    _p, plain = _propose(tmp_path, CELLS)
    assert res["look"]["matched"] is False and res["look"]["unmet"] == ["chart"]
    assert recs[0] == plain[0] and recs[0].group == "sex"


def test_a_second_grouping_is_kept_when_it_can_be(tmp_path):
    rows = CELLS + CELLS.split("\n", 1)[1]
    res, recs = _propose(tmp_path, rows, chart="box")
    assert res["look"]["matched"] is True
    assert (recs[0].why, recs[0].x, recs[0].group) == ("box_points", "treatment", "sex")


def _with_answers(root, text, **answers):
    (root / "t.csv").write_text(text, encoding="utf-8")
    res = propose_mod.propose(
        root,
        project=str(root),
        folder="",
        table="t.csv",
        answers=answers,
        render="lazy",
        understand=False,
    )
    return res, propose_mod.get_item(str(root), res["session"], res["items"][0]["id"])[1].recipe


def test_the_rules_log_axis_survives_the_reference(tmp_path):
    for look, scale in (({}, "log_x"), ({"log_y": True}, "log_xy"), ({"log_x": False}, "log_x")):
        _res, rec = _with_answers(tmp_path, DOSE, look={"chart": "line", **look})
        assert rec.scale == scale


def test_a_linear_axis_the_user_picked_survives_the_reference(tmp_path):
    look = {"chart": "line", "log_x": True, "log_y": True}
    _res, rec = _with_answers(tmp_path, DOSE, look=look, x_scale="linear")
    assert rec.scale == "log_y"
    _res, rec = _with_answers(tmp_path, DOSE, look=look, y_scale="linear")
    assert rec.scale == "log_x"


def test_one_axis_that_cannot_be_logged_does_not_cost_the_other(tmp_path):
    text = DOSE.replace("0.001,2", "0.001,-2")
    res, rec = _with_answers(tmp_path, text, look={"chart": "line", "log_x": True, "log_y": True})
    assert rec.scale == "log_x" and res["look"]["unmet"] == ["log_y"]


@pytest.mark.parametrize(
    "names,head",
    [
        (("Day 0", "Day 3", "Day 7", "Day 14"), "arm"),
        (("Vehicle", "1 nM", "10 nM", "100 nM"), "arm"),
        (("Control", "Low", "Medium", "High"), "arm"),
        (("P7", "P14", "P21", "P28"), "arm"),
        (("Stage I", "Stage II", "Stage III", "Stage IV"), "arm"),
        (("对照", "低剂量", "中剂量", "高剂量"), "组别"),
        (("a", "b", "c", "d"), "time"),
    ],
)
def test_an_ordered_axis_is_never_resorted(tmp_path, names, head):
    res, recs = _propose(tmp_path, _levels(names, head), chart="bar", sorted=True)
    assert recs[0].why == "bar_error" and recs[0].order == "as_given"
    assert res["look"]["unmet"] == ["sorted"]


@pytest.mark.parametrize(
    "names",
    [("WT", "KO1", "KO2", "KO3"), ("Drug 1", "Drug 2", "Drug 3", "Drug 4"), tuple("ABCD")],
)
def test_plain_names_are_sorted_like_the_reference(tmp_path, names):
    res, recs = _propose(tmp_path, _levels(names), chart="bar", sorted=True)
    assert recs[0].order == "value_desc" and res["look"]["unmet"] == []


def _read(root, text):
    from tavotto.engine import ai_data_figure as adf

    (root / "t.csv").write_text(text, encoding="utf-8")
    return adf.profile_folder(root), adf.inspect_data_source(root / "t.csv")


def test_the_other_quantity_keeps_its_chart(tmp_path):
    """两个指标各有一张同样的画法：把一张提到前面，不能把另一个指标的那张当重复删掉。"""
    from dataclasses import replace

    text = _table(
        "arm,Length,Mass",
        [(a, m + e, m * 30 + e * 9) for a, m in (("A", 10), ("B", 14)) for e in range(6)],
    )
    one = _read(tmp_path, "\n".join(r.rsplit(",", 1)[0] for r in text.split("\n")))
    got = recipe_mod.default_candidates(
        one[0], table="t.csv", confirmed=recipe_mod.Confirmed(), values=one[1]
    )
    prof, values = _read(tmp_path, text)
    base = next(c for c in got.items if c.code == "points_mean")
    pair = [
        replace(base, quantity=q, recipe=replace(base.recipe, y=(q,))) for q in ("Length", "Mass")
    ]
    spare = [replace(p, code="bar_error", recipe=replace(p.recipe, why="bar_error")) for p in pair]
    for chart, n in (("points", 4), ("violin", 4)):
        out, said = look_mod.apply(
            prof,
            replace(got, items=(*pair, *spare)),
            look_mod.Look(chart=chart),
            values=values,
            base_palette=tpl.PALETTE,
        )
        assert said["matched"] and len(out.items) == n
        assert ("points_mean", "Mass") in [(c.code, c.quantity) for c in out.items]


def test_a_fit_line_that_cannot_be_drawn_is_said(tmp_path):
    few = _table("x,y", [(1.2, 3.1), (4.4, 1.0), (2.7, 4.2), (6.1, 2.2), (0.4, 0.9)])
    res, recs = _propose(tmp_path, few, chart="scatter", fit_line=True)
    assert recs[0].why == "scatter" and res["look"]["unmet"] == ["fit_line"]


def test_band_or_error_bars_follow_the_reference(tmp_path):
    text = _table("time,signal", [(t, t * 2 + e) for t in range(1, 7) for e in (0, 0.5, 1.1)])
    for band, mark in ((True, "band"), (False, "errorbar")):
        res, recs = _propose(tmp_path, text, chart="line", error="sem", band=band)
        assert mark in {ly.mark for ly in recs[0].layers} and res["look"]["unmet"] == []
        assert propose_mod.error_of(recs[0]) == "sem"
        assert propose_mod.ensure_thumbnail(
            str(tmp_path), res["session"], res["items"][0]["id"]
        ).is_file()


def test_the_users_significance_marks_survive_the_reference(tmp_path):
    """横向图与按数值排的图画不了标注：参考图是那样也不改，保住标注并说明。"""
    signif = {"as": "p", "pairs": [{"a": ["A", ""], "b": ["C", ""], "p": "0.012"}]}
    look = {"chart": "bar", "sorted": True, "horizontal": True, "colors": ["#c03050", "#2060a0"]}
    res, rec = _with_answers(tmp_path, _levels("ABC"), look=look, signif=signif)
    assert rec.order == "as_given" and rec.orient == "v" and rec.color_by_x
    assert rec.signif == (("A", "", "C", "", "0.012"),)
    assert res["look"]["unmet"] == ["sorted", "horizontal"]
    assert propose_mod.ensure_thumbnail(
        str(tmp_path), res["session"], res["items"][0]["id"]
    ).is_file()
    _res, rec = _with_answers(tmp_path, _levels("ABC"), look=look)  # 没填标注：照参考图排
    assert rec.order == "value_desc"


MARKS = {
    "as": "p",
    "pairs": [
        {"a": ["A", ""], "b": ["C", ""], "p": "0.012"},
        {"a": ["A", ""], "b": ["B", ""], "p": "0.2"},
    ],
}


@pytest.mark.parametrize("chart", sorted(look_mod.CHARTS))
def test_no_reference_chart_costs_a_significance_mark(tmp_path, chart):
    """参考图是哪一种都一样：填过的标注一处不少；画不了标注的画法（如累积分布）就不用，并说明没采用。"""
    text = _levels("ABC")
    _res, plain = _with_answers(tmp_path, text, signif=MARKS)
    assert len(plain.signif) == 2
    look = {"chart": chart, "sorted": True, "horizontal": True, "colors": ["#c03050", "#2060a0"]}
    res, rec = _with_answers(tmp_path, text, look=look, signif=MARKS)
    assert rec.signif == plain.signif and rec.signif_as == "p"
    assert res["look"]["matched"] == (chart in ("points", "bar", "grouped_bar", "box", "violin"))
    if not res["look"]["matched"]:
        assert rec.layers == plain.layers and rec.order == plain.order


def test_marks_filled_in_after_the_reference_all_land(tmp_path):
    """先放参考图、再在那张图上填标注：图不变，标注全在。"""
    look = {"chart": "box"}
    res, before = _with_answers(tmp_path, _levels("ABC"), look=look)
    assert res["items"][0]["signif"]["at"] == [["A", ""], ["B", ""], ["C", ""]]
    _res, after = _with_answers(tmp_path, _levels("ABC"), look=look, signif=MARKS)
    assert after.layers == before.layers and len(after.signif) == 2


def test_a_later_step_that_drops_a_mark_undoes_the_reference(tmp_path, monkeypatch):
    """总核对：以后新加的改动绕过了逐步校验，也不许丢标注。"""
    real = look_mod._as_looked

    def careless(*a, **kw):
        rec, unmet = real(*a, **kw)
        return replace(rec, order="value_desc"), unmet

    monkeypatch.setattr(look_mod, "_as_looked", careless)
    res, rec = _with_answers(tmp_path, _levels("ABC"), look={"chart": "box"}, signif=MARKS)
    assert len(rec.signif) == 2 and rec.order == "as_given"
    assert res["look"]["matched"] is False and res["look"]["unmet"] == ["chart"]


@pytest.mark.parametrize("chart", sorted(look_mod.CHARTS))
def test_columns_the_user_picked_stay_on_the_figure(tmp_path, chart):
    text = _table("x,y,g", [(t * 1.3, t * 2.1 + t % 3, "uv"[t % 2]) for t in range(1, 31)])
    picks = {"axes": "user", "x": "x", "y": "y", "group": "g"}
    _res, rec = _with_answers(tmp_path, text, look={"chart": chart}, **picks)
    assert {"x", "y", "g"} <= {rec.x, rec.group, rec.facet, *rec.y}


def test_a_log_axis_is_kept_or_said_when_the_chart_changes(tmp_path):
    """折线换成散点：原来的对数轴要么留着，要么说明没做到，不会悄悄变回线性。"""
    _res, plain = _with_answers(tmp_path, DOSE)
    res, rec = _with_answers(tmp_path, DOSE, look={"chart": "scatter"})
    assert plain.scale == "log_x" and rec.family == "relationship"
    assert rec.scale == "log_x" or "log_x" in res["look"]["unmet"]
    res, rec = _with_answers(tmp_path, DOSE, look={"chart": "scatter"}, x_scale="linear")
    assert rec.scale == "linear" and "log_x" not in res["look"]["unmet"]
