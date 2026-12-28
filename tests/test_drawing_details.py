"""长机理图可以一次布置好全部图层，再补共享部件。只测实际的 draw_svg 通道。"""

from __future__ import annotations

import pytest

from tavotto.engine import changeplan as cp, drawdetail, svgdraw, vectorplan as vp

PAGE = {"w": 180, "h": 128}
CANVAS = {"page": PAGE, "objects": []}
GRAIN = "<g id='Grain' data-detail='8 mm wide, centre at local origin, keep the bright face on the left'/>"
WINDOW = """<g id="剖面" data-detail="碳壁接触右半边，空隙在左，不写定量比例"/>"""
SHEET = (
    "<svg viewBox='0 0 180 128' font-family='Arial'>"
    "<desc>1 | Inlet -> Outlet | proposed transfer only, subject to the stated condition</desc>"
    "<defs><linearGradient id='alloy'><stop stop-color='#eef'/>"
    "<stop offset='1' stop-color='#123'/></linearGradient>"
    f"{GRAIN}</defs>"
    "<g id='Inlet'><use href='#Grain' x='53' y='41'/></g>"
    "<g id='Flow' data-link='1'><line x1='58' x2='82' y1='41' y2='41' stroke='#222' stroke-width='.5'/>"
    "<polygon points='82,40.15 84,41 82,41.85' fill='#222'/></g>"
    "<g id='Outlet'><use href='#Grain' x='90' y='41'/></g>"
    f"<g id='Detail' transform='translate(130 72)'>{WINDOW}</g>"
    "<g id='Key'><text x='22' y='110' font-size='3'>Proposed mechanism</text></g>"
    "</svg>"
)
BEAD = "<circle r='4' fill='url(#alloy)'/><ellipse cx='-1.4' cy='-1.4' rx='1' ry='.5' fill='#fff'/>"
INSET = "<rect width='24' height='24' x='-3' y='-12' fill='#475'/><use href='#Grain' transform='scale(2)'/>"
ART = SHEET.replace(GRAIN, f"<g id='Grain'>{BEAD}</g>").replace(WINDOW, f'<g id="剖面">{INSET}</g>')
FILLS = {"parts": [{"id": "剖面", "svg": INSET}, {"id": "Grain", "svg": BEAD}]}


def op(svg):
    return {"op": "draw_svg", "svg": svg}


def answer(svg):
    return {"ops": [op(svg)]}


def run(monkeypatch, *answers, allowed=True):
    calls = []

    def server(system, user, validate, selection, **kw):
        n = len(calls)
        calls.append({"system": system, "user": user, "selection": selection, **kw})
        value = answers[n]
        if isinstance(value, Exception):
            raise value
        try:
            return validate(value)
        except ValueError as exc:
            raise cp.PlanFailure("change_plan_model_failed", "shape") from exc

    monkeypatch.setattr(cp.drawhost, "licensed", lambda: allowed)
    monkeypatch.setattr(cp, "_structured", server)
    return calls


@pytest.mark.parametrize("raw", [answer(SHEET), {"svg": SHEET}])
def test_one_request_finishes_all_the_detail_in_place(monkeypatch, raw):
    calls = run(monkeypatch, raw, FILLS)
    choice = {"connection": "selected", "model": "same-model"}
    brief = "按论文画电极总图、对照和孔道剖面，保留假说"
    out = cp.ask_vector_edits(brief, CANVAS, draw=True, selection=choice)
    assert len(calls) == 2
    assert calls[0]["selection"] == calls[1]["selection"] == choice
    assert all(brief in c["user"] for c in calls)
    assert SHEET in calls[1]["user"]
    assert calls[1]["max_output_tokens"] <= cp.VECTOR_MAX_OUTPUT_TOKENS
    assert out["ops"] == [op(ART)]
    assert not out["unhandled"]
    assert out["drawing"]["svg"] == ART
    actual = vp.plan(CANVAS, out["ops"])
    direct = vp.plan(CANVAS, [op(ART)])
    assert actual["ok"] and actual["objects"] == direct["objects"]
    assert actual["echo_digest"] == direct["echo_digest"]
    (claim,) = svgdraw.links(ART, PAGE)
    assert not claim["problem"]
    assert len([o for o in actual["objects"] if o.get("fillGradient")]) == 3


def test_one_pass_complex_art_has_no_extra_request(monkeypatch):
    calls = run(monkeypatch, answer(ART))
    out = cp.ask_vector_edits("画出完整的分区和剖面", CANVAS, draw=True)
    assert out["ops"] == [op(ART)] and len(calls) == 1
    assert "data-detail" in calls[0]["user"]
    assert "同一光向" in calls[0]["user"] and "证据" in calls[0]["user"]


def test_skeleton_cannot_be_planned_even_if_some_other_elements_are_visible():
    with pytest.raises(svgdraw.SvgDrawError, match="Grain"):
        svgdraw.to_objects(SHEET, PAGE)
    proposal = vp.plan(CANVAS, [op(SHEET)])
    assert not proposal["ok"] and "echo_digest" not in proposal


def test_do_not_allow_a_generated_name_to_resolve_a_broken_use():
    # 渲染前会把第一个 id 改名为 n1，不能让 #n1 恰好指到一个不相干的组。
    with pytest.raises(svgdraw.SvgDrawError):
        svgdraw.to_objects(ART.replace("href='#Grain'", "href='#n1'", 1), PAGE)


@pytest.mark.parametrize(
    "parts",
    [
        [],
        None,
        {"Grain": BEAD},
        [{"id": "Grain", "svg": BEAD}],
        [*FILLS["parts"], {"id": "Extra", "svg": BEAD}],
        [*FILLS["parts"], FILLS["parts"][0]],
        [FILLS["parts"][0], FILLS["parts"][0]],
        [{"id": "剖面", "svg": ""}, FILLS["parts"][1]],
        [{"id": "剖面", "svg": "<g/>"}, FILLS["parts"][1]],
        [{"id": "剖面", "svg": "<title>nothing</title>"}, FILLS["parts"][1]],
    ],
)
def test_missing_extra_and_empty_parts_have_no_plan(monkeypatch, parts):
    calls = run(monkeypatch, answer(SHEET), {"parts": parts})
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("复杂剖面", CANVAS, draw=True)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "<g id='Flow'><circle r='2'/></g>",
        "<g data-link='1'><circle r='2'/></g>",
        "<desc>1 | Outlet -> Inlet | confirmed</desc><circle r='2'/>",
        "<g id='again' data-detail='more'/>",
        "<circle r='2'/></g><g><circle r='4'/>",
        "<style>text{fill:red}</style><circle r='4'/>",
        "<image href='file.png'/><circle r='4'/>",
        "<text onclick='bad()'>no</text>",
        "<use href='#Grain'/>",
        "<use href='#Missing'/>",
        "<use href='#n1'/>",
        "<use href='https://example.invalid/x.svg#a'/>",
        "<circle r='4' display='none'/>",
        "<circle r='0'/>",
        "<path d='M1 2'/>",
        "<!--<path d='M1 2H4'/>-->",
        "<svg><circle r='1'/></svg>",
    ],
)
def test_completing_a_group_cannot_modify_the_rest_of_the_picture(monkeypatch, bad):
    calls = run(
        monkeypatch, answer(SHEET), {"parts": [FILLS["parts"][0], {"id": "Grain", "svg": bad}]}
    )
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("复杂剖面", CANVAS, draw=True)
    assert len(calls) == 2
    assert CANVAS["objects"] == []


def test_cancelled_between_calls_never_asks_for_detail(monkeypatch):
    calls = run(monkeypatch, answer(SHEET), FILLS)
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("复杂剖面", CANVAS, draw=True, stopped=lambda: bool(calls))
    assert len(calls) == 1


def test_retry_after_truncation_keeps_the_detail_route(monkeypatch):
    calls = run(
        monkeypatch, cp.PlanFailure("change_plan_too_large", "output"), answer(SHEET), FILLS
    )
    out = cp.ask_vector_edits("复杂剖面", CANVAS, draw=True)
    assert out["ops"] == [op(ART)] and len(calls) == 3
    assert "data-detail" in calls[1]["user"].split("<repair>")[-1]


def test_provider_failure_has_no_incomplete_fallback(monkeypatch):
    calls = run(monkeypatch, answer(SHEET), cp.PlanFailure("change_plan_model_timeout", "test"))
    with pytest.raises(cp.PlanFailure) as failure:
        cp.ask_vector_edits("复杂剖面", CANVAS, draw=True)
    assert failure.value.code == "change_plan_model_timeout" and len(calls) == 2


def test_shorter_does_not_erase_the_scientific_request():
    assert "data-detail" in svgdraw.SHORTER
    assert "保留" in svgdraw.SHORTER and "分支" in svgdraw.SHORTER


def test_edits_cannot_erase_a_completed_detail(monkeypatch):
    calls = run(
        monkeypatch,
        answer(SHEET),
        FILLS,
        {
            "links": [{"n": 1, "ok": True, "why": "proposed transfer only"}],
            "edits": [{"old": INSET, "new": ""}],
        },
    )
    out = cp.ask_vector_edits("复杂剖面", CANVAS, draw=True)
    revised = cp.revise_drawing(out["drawing"], out, "复杂剖面", CANVAS)
    assert revised is out and len(calls) == 3


def test_complexity_does_not_mean_gloss_on_everything():
    # 桌面和宿主的起稿、长稿、审图共用这段写法。保留模型和用户的风格选择权。
    rules = svgdraw.writing_rules(PAGE)
    assert "雅致" in rules and "题目简单就画简单" in rules
    assert "线宽" in rules and "拓扑" in rules
    assert "用户" in rules and "分支" in rules
    assert all(
        rules in text
        for text in (
            svgdraw.offer_block(PAGE),
            svgdraw.revise_system(PAGE),
            svgdraw.revise_parts_system(PAGE),
        )
    )


def test_placement_notes_have_the_sheet_budget_and_are_not_echoed_twice(monkeypatch):
    # 多个长英文任务曾在 320 个字符处拒绝整张图。局部说明已在 SVG 里，不需抄进第二份清单。
    note = "anatomical contour and labelled section, use adjacent fill values " * 9
    replacement = f"<g id='Grain' data-detail='{note}'/>"
    full = SHEET.replace(GRAIN, replacement)
    calls = run(monkeypatch, answer(full), FILLS)
    result = cp.ask_vector_edits("英文版分区", CANVAS, draw=True)
    assert result["ops"] == [op(ART)]
    assert calls[1]["user"].count(note.strip()) == 1
    assert full in calls[1]["user"]
    assert "<parts>" in calls[1]["user"]
    assert len(calls[1]["system"]) + len(calls[1]["user"]) < cp.MODEL_MAX_INPUT_CHARS


@pytest.mark.parametrize(
    "replacement",
    [
        "<g id='Grain' data-detail='   '/>",
        "<g data-detail='grain'/>",
        "<g id='Grain' data-detail='grain'><circle r='2'/></g>",
        "<circle id='Grain' data-detail='particle'/>",
        "<g id='Grain' data-detail='grain'/><g id='Grain'/>",
    ],
)
def test_invalid_detail_source_stops_before_any_followup(monkeypatch, replacement):
    # 续画清单读不出来就走原有的修补轮，不去要局部。
    calls = run(monkeypatch, answer(SHEET.replace(GRAIN, replacement)), {"edits": []})
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("复杂图", CANVAS, draw=True)
    assert len(calls) == 2 and "<parts>" not in calls[1]["user"]


def test_extra_ops_are_not_silently_lost(monkeypatch):
    calls = run(monkeypatch, {"ops": [op(SHEET), op(ART)]}, {"edits": []})
    out = cp.ask_vector_edits("只画一张图", CANVAS, draw=True)
    assert len(calls) == 2 and "<parts>" not in calls[1]["user"]
    assert out["ops"] == [op(ART)]
    assert [u["op"]["svg"] for u in out["unhandled"] if u.get("op")] == [SHEET]


def test_no_result_on_cancel_after_supplying_parts(monkeypatch):
    calls = run(monkeypatch, answer(SHEET), FILLS)
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("分区", CANVAS, draw=True, stopped=lambda: len(calls) == 2)
    assert len(calls) == 2
    assert CANVAS["objects"] == []


def test_supplement_cannot_insert_an_extra_operation(monkeypatch):
    calls = run(monkeypatch, answer(SHEET), {**FILLS, "ops": [op(ART)]})
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("分区", CANVAS, draw=True)
    assert len(calls) == 2


def test_detail_overview_cannot_put_an_arrow_at_the_mercy_of_the_next_turn(monkeypatch):
    # data-link 的箭杆、端点应在首轮清单中画完，续画不得送入一个空的语义箭头。
    opening = "<g id='Flow' data-link='1'>"
    raw = SHEET.replace(WINDOW, "").replace(opening, opening + WINDOW)
    calls = run(monkeypatch, answer(raw), {"edits": []})
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("画机制和放大图", CANVAS, draw=True)
    assert len(calls) == 2 and "<parts>" not in calls[1]["user"]


@pytest.mark.parametrize("label", ["url(#Grain)", "row id='Contact'", 'state href="#phase"'])
def test_local_reference_rewriting_preserves_visible_text_and_claims(label):
    raw = ART.replace("Proposed mechanism", label).replace("proposed transfer", label)
    objects = svgdraw.to_objects(raw, PAGE)
    assert next(o["text"] for o in objects if o["type"] == "text") == label
    assert svgdraw.links(raw, PAGE)[0]["what"].startswith(label)


def test_circle_invisible_in_every_copy_does_not_satisfy_the_assignment(monkeypatch):
    invisible = "<circle r='4' fill='#308070' fill-opacity='0'/>"
    calls = run(
        monkeypatch,
        answer(SHEET),
        {"parts": [FILLS["parts"][0], {"id": "Grain", "svg": invisible}]},
    )
    with pytest.raises(cp.PlanFailure):
        cp.ask_vector_edits("分区", CANVAS, draw=True)
    assert len(calls) == 2


PLAIN_SHEET = ART.replace(f'<g id="剖面">{INSET}</g>', WINDOW)


@pytest.mark.parametrize(
    "second",
    [cp.PlanFailure("change_plan_model_timeout", "t"), {"parts": []}, {"nonsense": 1}],
)
def test_a_usable_first_sheet_survives_a_failed_second_answer(monkeypatch, second):
    calls = run(monkeypatch, answer(PLAIN_SHEET), second)
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    assert len(calls) == 2
    assert "data-detail" not in out["drawing"]["svg"]
    assert out["ops"] == [op(out["drawing"]["svg"])]
    assert vp.plan(CANVAS, out["ops"])["ok"]
    (note,) = out["unhandled"]
    assert note == {"code": "detail_missing", "reason": "", "count": 1, "names": ["剖面"]}


@pytest.mark.parametrize(
    "empty", ["<g id='剖面' data-detail='face'></g>", "<g id='剖面' data-detail='face' >\n </g>"]
)
def test_an_empty_pair_of_tags_is_a_pending_group(monkeypatch, empty):
    calls = run(monkeypatch, answer(SHEET.replace(WINDOW, empty)), FILLS)
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    expected = ART.replace(f'<g id="剖面">{INSET}</g>', f"<g id='剖面'>{INSET}</g>")
    assert len(calls) == 2 and out["ops"] == [op(expected)]


def test_comments_in_the_sheet_and_the_parts_are_just_dropped(monkeypatch):
    noisy = SHEET.replace("<defs>", "<!-- left panel --><defs>")
    fill = {"parts": [{**p, "svg": "<!-- part -->" + p["svg"]} for p in FILLS["parts"]]}
    calls = run(monkeypatch, answer("<?xml version='1.0'?>" + noisy), fill)
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    assert len(calls) == 2 and out["ops"] == [op(ART)]


@pytest.mark.parametrize(
    "bad",
    [
        SHEET.replace("</svg>", " " * 28_000 + "</svg>"),
        SHEET.replace(
            "</svg>", "".join(f"<g id='x{i}' data-detail='d'/>" for i in range(12)) + "</svg>"
        ),
    ],
    # 参数是整段 SVG，不给短名的话用例 id 撑爆 Windows 环境变量上限
    ids=["too_many_chars", "too_many_parts"],
)
def test_a_sheet_over_the_limits_goes_to_the_existing_repair_round(monkeypatch, bad):
    repaired = [
        {"old": GRAIN, "new": f"<g id='Grain'>{BEAD}</g>"},
        {"old": WINDOW, "new": f'<g id="剖面">{INSET}</g>'},
    ]
    if "id='x0'" in bad:
        repaired += [{"old": f"<g id='x{i}' data-detail='d'/>", "new": ""} for i in range(12)]
    calls = run(monkeypatch, answer(bad), {"edits": repaired})
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    assert len(calls) == 2 and "<parts>" not in calls[1]["user"]
    assert "data-detail=" not in out["drawing"]["svg"]


def test_the_limits_are_told_to_the_model():
    offer = svgdraw.offer_block(PAGE)
    for number in (drawdetail.MAX_SHEET_CHARS, drawdetail.MAX_FILL_CHARS, drawdetail.MAX_PARTS):
        assert str(number) in offer


@pytest.mark.parametrize("filled", [True, False])
def test_the_review_drops_the_missing_note_only_for_parts_it_drew(monkeypatch, filled):
    edit = (
        {"old": '<g id="剖面"></g>', "new": f'<g id="剖面">{INSET}</g>'}
        if filled
        else {"old": ">Proposed mechanism<", "new": ">Mechanism<"}
    )
    calls = run(
        monkeypatch,
        answer(PLAIN_SHEET),
        cp.PlanFailure("change_plan_model_timeout", "t"),
        {"links": [{"n": 1, "ok": True, "why": "ok"}], "edits": [edit]},
    )
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    revised = cp.revise_drawing(out["drawing"], out, "分区", CANVAS)
    assert len(calls) == 3 and revised is not out
    assert [u["names"] for u in revised["unhandled"]] == ([] if filled else [["剖面"]])


@pytest.mark.parametrize(("painted", "pending"), [("A", "a"), ("Li_ion", "Li ion")])
@pytest.mark.parametrize("change", ["elsewhere", "filled", "renamed"])
def test_a_missing_part_is_matched_by_its_own_id_not_a_lookalike(
    monkeypatch, painted, pending, change
):
    """画好的组和待补的组只差大小写或下划线：复核改了别处，缺件提示不能跟着消失。"""
    sheet = PLAIN_SHEET.replace('id="剖面"', f'id="{pending}"').replace(
        "</svg>", f"<g id='{painted}'><circle cx='5' cy='5' r='2'/></g></svg>"
    )
    empty = f'<g id="{pending}"></g>'
    edit = {
        "elsewhere": {"old": ">Proposed mechanism<", "new": ">Mechanism<"},
        "filled": {"old": empty, "new": f'<g id="{pending}">{INSET}</g>'},
        # 换了个 id 重画的：对不上原来那个，继续提示，不猜
        "renamed": {"old": empty, "new": f'<g id="{painted}2">{INSET}</g>'},
    }[change]
    run(
        monkeypatch,
        answer(sheet),
        cp.PlanFailure("change_plan_model_timeout", "t"),
        {"links": [{"n": 1, "ok": True, "why": "ok"}], "edits": [edit]},
    )
    out = cp.ask_vector_edits("分区", CANVAS, draw=True)
    revised = cp.revise_drawing(out["drawing"], out, "分区", CANVAS)
    assert revised is not out
    shown = [pending.replace("_", " ")]
    assert [u["names"] for u in revised["unhandled"]] == ([] if change == "filled" else [shown])
    # 原始 id 只留在服务端那份图稿记录里，给界面的那一行不多带字段
    assert all(set(u) == {"code", "reason", "count", "names"} for u in revised["unhandled"])


@pytest.mark.parametrize(("painted", "empty"), [("A", "a"), ("Li_ion", "Li ion")])
def test_an_end_is_hollow_when_one_of_two_lookalike_groups_is_empty(painted, empty):
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 120'>"
        f"<g id='{painted}'><circle r='3'/></g><g id='{empty}'></g></svg>"
    )
    assert drawdetail.hollow(svg, {drawdetail.same_name(empty)}, svgdraw.detail_source)
