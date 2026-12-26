"""「画完后一句话继续改」（`engine/svgrevise.py`，ADR 0223 修订 2026-12-24）。模型一律是假的。"""

from __future__ import annotations

import copy
import re

import pytest

from tavotto.engine import (
    changeplan as cp,
    svgdraw,
    svgrevise as sr,
    vectoredit as ve,
    vectorplan as vp,
)

PAGE = {"w": 180, "h": 120}
DRAWN = (
    "<svg viewBox='0 0 180 120'>"
    "<defs><linearGradient id='g'><stop offset='0' stop-color='#ffeecc'/><stop offset='1' stop-color='#cc8844'/></linearGradient></defs>"
    "<g id='泵'><rect x='10' y='40' width='30' height='20' rx='2' fill='url(#g)' stroke='#333333' stroke-width='0.5'/>"
    "<text x='25' y='70' font-size='3' text-anchor='middle'>H<tspan baseline-shift='sub' font-size='2'>2</tspan>O pump</text></g>"
    "<g id='储罐'><circle cx='120' cy='50' r='12' fill='#ddeeff' stroke='#224466' stroke-width='0.5'/>"
    "<path d='M112 50C116 46 124 54 128 50' fill='none' stroke='#224466' stroke-width='0.4'/>"
    "<text x='120' y='72' font-size='3' text-anchor='middle'>Tank</text></g>"
    "<g id='管线'><path d='M42 50H100' stroke='#cc0000' stroke-width='1' fill='none'/><path d='M100 48.3L104 50L100 51.7Z' fill='#cc0000'/></g>"
    "</svg>"
)


@pytest.fixture
def canvas():
    c = {"page": PAGE, "objects": []}
    c["objects"] = vp.plan(c, [{"op": "draw_svg", "svg": DRAWN}])["objects"]
    return c


def _by(objs, **kw):
    return next(o for o in objs if all(o.get(k) == v for k, v in kw.items()))


def _tag(draft, has):
    return next(m for m in re.findall(r"<[a-z]+ [^\n]*", draft) if has in m)


def _run(canvas, edits, **more):
    op = {"op": "edit_drawing", "passes": [edits], **more}
    return ve.apply_ops(canvas["objects"], [op], None, PAGE, memory=True)


def test_an_untouched_draft_gives_back_the_very_same_objects(canvas):
    # 稿子写不出来的字段（锁定、备注名、样式引用……）也一项不少
    canvas["objects"][0].update(locked=True, styleRefs={"fill": {"ref": "x", "v": 1}}, flipH=True)
    canvas["objects"][2]["hidden"] = True
    draft = sr.write(canvas["objects"], PAGE)
    got = sr.read(draft, draft, canvas["objects"], PAGE)
    assert got["rows"] == canvas["objects"]
    assert not got["changed"] and not got["removed"] and not got["added"]


def test_every_object_lands_where_the_draft_says(canvas):
    root, leaves, defs = sr._parse(sr.write(canvas["objects"], PAGE))
    for leaf in leaves:
        o, back = canvas["objects"][int(leaf.n) - 1], sr._one(leaf, root, defs, PAGE)
        assert back["type"] == o["type"]
        assert all(back[k] == pytest.approx(o[k], abs=0.03) for k in ("x", "y", "w", "h"))
        assert (back.get("text"), back.get("headEnd") or "none") == (
            o.get("text"),
            o.get("headEnd") or "none",
        )


def test_only_what_changed_is_written_back(canvas):
    before = copy.deepcopy(canvas["objects"])
    tank = _by(before, name="Tank")
    tag = _tag(sr.write(before, PAGE), ">Tank<")
    out = _run(canvas, [{"old": tag, "new": tag.replace(">Tank<", ">Vessel<")}])
    assert [o["id"] for o in out["changed"]] == [tank["id"]]
    now = _by(out["objects"], id=tank["id"])
    assert now["text"] == "Vessel" and now["y"] == tank["y"] and now["sizePt"] == tank["sizePt"]
    assert [o for o in out["objects"] if o["id"] != tank["id"]] == [
        o for o in before if o["id"] != tank["id"]
    ]


def test_moving_a_group_moves_all_its_members_and_keeps_scripts(canvas):
    before = copy.deepcopy(canvas["objects"])
    head = re.search(r"<g id=\"泵\"[^>]*>", sr.write(before, PAGE)).group(0)
    out = _run(canvas, [{"old": head, "new": head[:-1] + " transform='translate(5 -3)'>"}])
    moved = {o["id"]: o for o in out["changed"]}
    assert len(moved) == 2
    for o in before:
        if o["id"] in moved:
            assert moved[o["id"]] == {
                **o,
                "x": pytest.approx(o["x"] + 5, abs=0.02),
                "y": pytest.approx(o["y"] - 3, abs=0.02),
            }


@pytest.mark.parametrize("deg", [0, 30])
def test_a_multiline_label_stays_one_object_and_keeps_its_other_fields(deg):
    o = {"id": "t1", "type": "text", "x": 20, "y": 30, "w": 30, "h": 12, "sizePt": 9, "bold": False,
         "color": "#000000", "align": "center", "underline": True, "rotationDeg": deg,
         "text": "Pump\n\nH_{2}O out_let"}  # fmt: skip
    draft = sr.write([o], PAGE)
    out = sr.read(draft, draft.replace("#000000", "#ff0000"), [o], PAGE)
    assert out["rows"] == [{**o, "color": "#ff0000"}] and not out["added"] and not out["removed"]
    out = sr.read(draft, draft.replace("Pump", "Pimp"), [o], PAGE)
    (now,) = out["rows"]
    assert out["changed"] == ["t1"] and not out["added"] and not out["removed"]
    # 旧标记写的下标改走 LaTeX 子集：写法字段要跟着文字一起换
    assert now["textFormat"] == "latex"
    assert now["text"] == "Pimp\n\nH\\textsubscript{2}O out\\_let"
    assert now["underline"] and now["y"] == pytest.approx(30, abs=0.02) and now["h"] == 12


def test_a_legacy_arrowhead_is_in_the_draft_and_can_be_changed():
    o = {"id": "a1", "type": "arrow", "x": 10, "y": 80, "w": 30, "h": 0.01, "head": "end",
         "start": {"rx": 0, "ry": 0}, "end": {"rx": 1, "ry": 0}, "color": "#000000", "strokePt": 1}  # fmt: skip
    draft = sr.write([o], PAGE)
    assert "data-head-end='triangle'" in draft and "data-head-start" not in draft
    (now,) = sr.read(draft, draft.replace("#000000", "#ff0000"), [o], PAGE)["rows"]
    assert now == {**o, "color": "#ff0000"}
    (now,) = sr.read(draft, draft.replace(" data-head-end='triangle'", ""), [o], PAGE)["rows"]
    assert "head" not in now and (now["headStart"], now["headEnd"]) == ("none", "none")


def test_new_things_join_the_group_and_new_arrows_have_heads(canvas):
    old = _tag(sr.write(canvas["objects"], PAGE), ">Tank<")
    new = (
        old + "<rect x='140' y='40' width='8' height='8' fill='#00aa00'/>"
        "<g id='阀门'><rect x='150' y='40' width='8' height='8' fill='#aa0000'/>"
        "<line x1='150' y1='60' x2='170' y2='60' stroke='#aa0000' stroke-width='1' data-head-end='triangle'/></g>"
    )
    out = _run(canvas, [{"old": old, "new": new}])
    fresh = [o for o in out["objects"] if o["id"] not in {x["id"] for x in canvas["objects"]}]
    tank = _by(canvas["objects"], name="Tank")
    assert len(fresh) == 3
    assert fresh[0]["groupId"] == tank["groupId"]
    assert fresh[1]["groupId"] == fresh[2]["groupId"] != tank["groupId"]
    assert fresh[1]["groupNames"][fresh[1]["groupId"]] == "阀门"
    assert fresh[1]["groupPath"][0] == tank["groupId"]
    assert fresh[2]["headEnd"] == "triangle"
    at = [o["id"] for o in out["objects"]]
    assert at.index(fresh[0]["id"]) == at.index(tank["id"]) + 1  # 前后顺序照写的位置


def test_a_gradient_change_reaches_its_users(canvas):
    original = next(o["fillGradient"] for o in canvas["objects"] if o.get("fillGradient"))
    stop = original["stops"][-1]["color"]
    assert stop != "#111111" and stop in sr.write(canvas["objects"], PAGE)
    out = _run(canvas, [{"old": stop, "new": "#111111", "all": True}])
    (o,) = out["changed"]
    assert o["fillGradient"]["stops"][-1]["color"] == "#111111"


def test_deleting_and_changing_kind(canvas):
    draft = sr.write(canvas["objects"], PAGE)
    circle, tank = _tag(draft, "<circle"), _tag(draft, ">Tank<")
    n = re.search(r"data-o='\d+'", circle).group(0)
    out = _run(
        canvas,
        [
            {"old": tank, "new": ""},
            {"old": circle, "new": f"<path {n} d='M110 40L130 40L120 60Z' fill='#ddeeff'/>"},
        ],
    )
    assert _by(canvas["objects"], name="Tank")["id"] in out["deleted"]
    assert len(out["objects"]) == len(canvas["objects"]) - 1
    assert not [o for o in out["objects"] if o.get("shape") == "ellipse"]


def test_picked_and_locked_objects_fence_the_rest(canvas):
    draft = sr.write(canvas["objects"], PAGE)
    tank = _by(canvas["objects"], name="Tank")
    color = _by(canvas["objects"], shape="ellipse")["color"]
    assert color != "#000000" and color in draft
    out = _run(canvas, [{"old": color, "new": "#000000", "all": True}], ids=[tank["id"]])
    assert not out["changed"]
    assert "data-pick" not in draft
    for o in canvas["objects"]:
        o["locked"] = True
    assert not _run(canvas, [{"old": color, "new": "#000000", "all": True}])["changed"]


def test_a_passage_that_is_not_there_is_refused_not_guessed(canvas):
    for edits in (
        [{"old": "<nothing/>", "new": "x"}],
        [{"old": "stroke", "new": "x"}],
        [{"old": "</svg>", "new": ""}],
    ):
        with pytest.raises(ve.EditError):
            _run(canvas, edits)
    assert vp.plan(canvas, [{"op": "edit_drawing", "passes": []}])["ok"] is False


def test_plugins_cannot_send_it_as_an_ordinary_patch(canvas):
    op = {"op": "edit_drawing", "passes": [[{"old": "#224466", "new": "#000000", "all": True}]]}
    assert ve._plan(canvas, [op], ve.unmeasured_panel, None)["ok"] is False


def test_a_second_pass_works_on_the_first_result_and_replays_identically(canvas):
    passes = [[{"old": ">Tank<", "new": ">Vessel<"}], [{"old": ">Vessel<", "new": ">Big vessel<"}]]
    a, b = (vp.plan(canvas, [{"op": "edit_drawing", "passes": passes}]) for _ in range(2))
    assert a["ok"] and a == b
    assert a["objects"][0]["text"] == "Big vessel"


# ---------------------------------------------------------------- 问模型
@pytest.fixture
def model(monkeypatch):
    said, answers = [], []

    def fake(system, user, validate, selection, **kw):
        said.append((system, user, kw))
        return validate(answers.pop(0))

    monkeypatch.setattr(cp, "_structured", fake)
    monkeypatch.setattr(cp, "whole_figure_allowed", lambda _s: True)
    monkeypatch.setattr(cp, "REVISE_FROM", 3)
    return said, answers


def test_a_sentence_on_a_drawn_figure_edits_the_draft(canvas, model):
    said, answers = model
    answers.append(
        {
            "edits": [{"old": ">Tank<", "new": ">Vessel<"}],
            "unhandled": [{"reason": "说一句"}],
            "links": [],
        }
    )
    out = cp.ask_vector_edits("把 Tank 改成 Vessel", canvas)
    assert [op["op"] for op in out["ops"]] == ["edit_drawing"] and "revision" in out
    assert out["unhandled"] == [{"reason": "说一句"}]
    assert "<svg_now>" in said[0][1] and "fresh" not in said[0][1]
    # 免费用户 / 内置 AI：照旧逐个改
    assert not cp.revisable(canvas, [canvas["objects"][0]["id"]])


def test_an_unusable_answer_is_explained_and_asked_once_more(canvas, model):
    said, answers = model
    answers += [
        {"edits": [{"old": "<gone/>", "new": ""}]},
        {"edits": [{"old": ">Tank<", "new": ">Vessel<"}]},
    ]
    assert cp.ask_vector_edits("改名", canvas)["ops"]
    assert len(said) == 2 and "<gone/>" in said[1][1]
    answers += [{"edits": [{"old": "<gone/>", "new": ""}]}] * 2
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("改名", canvas)


def test_the_draw_button_can_still_start_a_new_figure(canvas, model):
    said, answers = model
    answers += [{"fresh": True}, {"ops": [{"op": "draw_svg", "svg": DRAWN}], "unhandled": []}]
    out = cp.ask_vector_edits("另画一张电池", canvas, draw=True)
    assert out["ops"][0]["op"] == "draw_svg" and svgdraw.SURE in said[1][1]


def test_the_second_look_is_kept_only_when_it_does_not_hurt(canvas, model):
    said, answers = model
    answers.append({"edits": [{"old": ">Tank<", "new": ">Vessel<"}]})
    first = cp.ask_vector_edits("改名", canvas)
    answers.append({"edits": []})
    assert cp.look_again(first, "改名", canvas) is first
    assert ">Vessel<" in said[-1][1]  # 看的是改完的样子
    answers.append({"edits": [{"old": ">Vessel<", "new": ">Big vessel<"}]})
    better = cp.look_again(first, "改名", canvas)
    assert len(better["ops"][0]["passes"]) == 2
    old = _tag(sr.write(cp.revised_canvas(canvas, first["ops"]), PAGE), ">Vessel<")
    answers.append(
        {"edits": [{"old": old, "new": old + re.sub(r" data-o='\d+'", "", old)}]}
    )  # 字压字
    assert cp.look_again(first, "改名", canvas) is first


def test_new_relations_are_listed_for_the_user(canvas):
    old = _tag(sr.write(canvas["objects"], PAGE), "<line")
    new = old.replace("<line ", "<line data-link='1' ")
    n = "<line data-link='2' x1='106' y1='58' x2='60' y2='58' stroke='#0000cc' stroke-width='1' data-head-end='triangle'/>"
    ops = [{"op": "edit_drawing", "passes": [[{"old": old, "new": new + n}]]}]
    got = cp.revision_links(ops, ["1 | 泵 -> 储罐 | 送水", "2 | 储罐 -> - | 回水"], canvas)
    assert [(k["from"], k["to"], k["issue"]) for k in got] == [
        ("泵", "储罐", None),
        ("储罐", "", None),
    ]
    assert all(k["boxes"] for k in got)
    assert cp.revision_links(ops, [], canvas) == []


def test_relations_survive_the_second_look(canvas, model):
    # 序号写在第一轮的稿子里；第二轮改了别处，箭头仍要认得出来（真模型 2026-12-24：六条全误报「没找到」）
    said, answers = model
    old = _tag(sr.write(canvas["objects"], PAGE), "<line")
    listed = ["1 | 泵 -> 储罐 | 送水"]
    answers.append(
        {
            "edits": [{"old": old, "new": old.replace("<line ", "<line data-link='1' ")}],
            "links": listed,
        }
    )
    first = cp.ask_vector_edits("标出流向", canvas)
    answers.append({"edits": [{"old": ">Tank<", "new": ">Vessel<"}]})
    better = cp.look_again(first, "标出流向", canvas)
    assert listed[0] in said[-1][1] and "data-link='1'" in said[-1][1]
    assert better["revision"]["links"] == listed
    (link,) = cp.revision_links(better["ops"], listed, canvas)
    assert link["issue"] is None and link["boxes"]


def test_a_reminder_is_not_counted_as_undone(canvas, model):
    said, answers = model
    answers.append(
        {"edits": [{"old": ">Tank<", "new": ">Vessel<"}], "notes": ["位置与常见结构不同", " ", 3]}
    )
    got = cp.ask_vector_edits("改名", canvas)
    assert got["unhandled"] == [{"reason": "位置与常见结构不同", "done": True}]


@pytest.mark.parametrize(
    "dtd",
    [
        '<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>',
        "<!doctype svg SYSTEM 'file:///etc/hosts'>",
        "<! DOCTYPE svg>",
        # HTML 实体拼出来的声明：`_entities` 换完字才成形
        '<&excl;DOCTYPE svg [<&excl;ENTITY a "aaaa">]>',
        "&LT;&excl;DOCTYPE svg>",
    ],
)
def test_a_draft_with_a_dtd_is_refused_before_parsing(canvas, monkeypatch, dtd):
    """改过的稿子是模型写的：声明了 DTD / 实体就不解析（CodeQL py/xml-bomb）。"""
    draft = sr.write(canvas["objects"], PAGE, None)
    sr.read(draft, draft, canvas["objects"], PAGE)  # 没有 DTD 的同一份照常读
    parsed = []
    real = sr.ET.fromstring
    monkeypatch.setattr(sr.ET, "fromstring", lambda text, *a: parsed.append(text) or real(text, *a))
    with pytest.raises(svgdraw.SvgDrawError, match="DOCTYPE"):
        sr.read(draft, dtd + draft, canvas["objects"], PAGE)
    assert not any("<!" in text for text in parsed)


@pytest.mark.parametrize("what", ["drop_row", "drop_mark", "change_terminal", "change_label"])
def test_second_look_checks_each_relation_on_the_replayed_objects(canvas, model, what):
    """看图后改一处，第一版清单和真实对象上的标记都不能各丢一条。"""
    _, answers = model
    original = _tag(sr.write(canvas["objects"], PAGE), "<line")
    sent = original.replace("<line ", "<line data-link='1' ")
    paired = (
        "<line data-link='2' x1='106' y1='62' x2='42' y2='62' stroke='#255788' stroke-width='.4'/>"
    )
    listed = ["1 | 泵 -> 储罐 | 送水", "2 | 储罐 — 泵 | 关联"]
    answers.append({"edits": [{"old": original, "new": sent + paired}], "links": listed})
    first = cp.ask_vector_edits("补两条连接", canvas)
    before = cp.revision_links(first["ops"], listed, canvas)
    assert len(before) == 2 and all(not k["issue"] and k["boxes"] for k in before)
    reply = {"edits": [{"old": ">Tank<", "new": ">Reservoir<"}]}
    if what == "drop_row":
        reply["links"] = listed[:1]
    elif what == "drop_mark":
        reply["edits"].append({"old": " data-link='2'", "new": ""})
    elif what == "change_terminal":
        reply["edits"].append(
            {"old": " data-link='2'", "new": " data-link='2' data-head-end='triangle'"}
        )
    answers.append(reply)
    after = cp.look_again(first, "补两条连接", canvas)
    if what == "change_label":
        assert after is not first
        assert any(o.get("text") == "Reservoir" for o in cp.revised_canvas(canvas, after["ops"]))
        assert cp.revision_links(after["ops"], listed, canvas) == before
    else:
        assert after is first
