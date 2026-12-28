"""关系清单看的是落地后线的两端。端点未知时保留清单，几何不能证明科学结论。"""

from __future__ import annotations

import pytest

from tavotto.engine import changeplan as cp, drawlinks, svgdraw, svgrevise, vectorplan
from tavotto.rendercore import svgimport

PAGE = {"w": 120, "h": 70}
NODES = (
    "<g id='Reduced'><circle cx='15' cy='30' r='6'/></g>"
    "<g id='Oxidized'><circle cx='105' cy='30' r='6'/></g>"
)
LABEL = "作者推测，暗态下未验证"


def svg(*parts, desc="1 | Reduced → Oxidized | " + LABEL, nodes=NODES):
    return f"<svg viewBox='0 0 120 70'><desc>{desc}</desc>{nodes}{''.join(parts)}</svg>"


def line(d, attrs=""):
    return f"<path d='{d}' stroke='#245' stroke-width='.5' fill='none' {attrs}/>"


def mark(*parts, n=1):
    return f"<g data-link='{n}'>{''.join(parts)}</g>"


def arrow(x1=23, x2=97, y=30, *, both=False):
    sign = 1 if x2 > x1 else -1
    base = x2 - 2 * sign
    end = f"<path d='M{base} {y - 0.85}L{x2} {y}L{base} {y + 0.85}Z' fill='#245'/>"
    start = ""
    if both:
        at = x1 + 2 * sign
        start = f"<path d='M{at} {y - 0.85}L{x1} {y}L{at} {y + 0.85}Z' fill='#245'/>"
        x1 = at
    return line(f"M{x1} {y}H{base}") + end + start


PLAIN = line("M23 30H97")
STOP = PLAIN + line("M97 28V32")
BACK_STOP = PLAIN + line("M23 28V32")
TWO = arrow(23, 97, 28) + arrow(97, 23, 32)


def sample(symbol, body=PLAIN):
    return svg(mark(body), desc=f"1 | Reduced {symbol} Oxidized | {LABEL}")


def inspect(text):
    (reported,) = svgdraw.links(text, PAGE)
    (shown,) = svgdraw.shown_links(text, PAGE)
    assert bool(reported["problem"]) == bool(shown["issue"])
    assert shown.get("symbol") == reported.get("symbol")
    return reported, shown


@pytest.mark.parametrize(
    ("symbol", "drawn", "expected"),
    [
        ("→", arrow(), None),
        ("⟶", arrow(), None),
        ("=>", arrow(), None),
        ("->", arrow(), None),
        ("⊣", STOP, None),
        ("⊣", BACK_STOP, "reversed"),
        ("⊣", arrow(), "terminal"),
        ("⊣", PLAIN, "terminal"),
        ("→", STOP, "terminal"),
        ("→", arrow(both=True), "terminal"),
        ("↔", TWO, None),
        ("⇌", TWO, None),
        ("→", TWO, "reversed"),
        ("→", arrow(97, 23, 28) + arrow(y=32), "reversed"),
        ("→", arrow(y=28) + arrow(y=32), None),
        ("→", arrow() + arrow(57, 42, 24), None),
        ("→", arrow() + arrow(97, 54, 24), None),
        ("↔", arrow(both=True), None),
        ("⇌", arrow(), "terminal"),
        ("↔", arrow(97, 23), "terminal"),
        ("⇌", PLAIN, "terminal"),
        ("↔", arrow(y=28) + arrow(y=32), "terminal"),
        ("↔", STOP, "terminal"),
        ("—", PLAIN, None),
        ("—", arrow(), "terminal"),
        ("—", arrow(both=True), "terminal"),
        ("—", STOP, "terminal"),
        ("—", line("M97 30H23", "stroke-dasharray='2 2'"), None),
        ("—", line("M23 30H78"), "far"),
        ("—", line("M80 30H97"), "far"),
        ("↔", arrow(23, 74, 28) + arrow(74, 23, 32), "far"),
        ("⊣", line("M23 30H70") + line("M70 28V32"), "far"),
    ],
)
def test_ends_match_the_written_symbol(symbol, drawn, expected):
    reported, shown = inspect(sample(symbol, drawn))
    assert shown["issue"] == expected
    assert shown["boxes"]
    rendered = symbol if symbol in ("⊣", "—", "↔", "⇌") else "→"
    assert shown.get("symbol", "→") == rendered
    assert f"Reduced {rendered} Oxidized" in drawlinks.said(reported)
    assert shown["what"] == LABEL
    if expected is None:
        assert not drawlinks.problems([reported])
    else:
        assert LABEL in drawlinks.problems([reported])[0]


@pytest.mark.parametrize("symbol", ["&lt;-&gt;", "&lt;=&gt;", "⇄", "⇆"])
def test_long_tokens_are_not_read_as_a_forward_arrow_from_a_name_ending_in_lt(symbol):
    link, shown = inspect(sample(symbol, TWO))
    assert (link["from"], link["to"], link["symbol"]) == ("Reduced", "Oxidized", "↔")
    assert shown["issue"] is None


@pytest.mark.parametrize(
    "desc",
    [
        "1 | Reduced → Oxidized → Reduced",
        "1 | Reduced ⇌ Oxidized → Reduced",
        "1 | x | Reduced ⊣ Oxidized",
        "1 | A-B",
        "1 | C–H",
        "1 | 2.5 eV",
        "9" * 4500 + " | Reduced — Oxidized",
    ],
)
def test_free_text_and_unbounded_numbers_do_not_create_edges(desc):
    for read in (svgdraw.links, svgdraw.shown_links):
        assert read(svg(mark(PLAIN), desc=desc), PAGE) == []


@pytest.mark.parametrize("symbol", ["→", "⊣", "↔", "—"])
def test_nonstandard_heads_are_not_mistaken_for_known_endings(symbol):
    for unknown in (
        line("M93 28L97 30L93 32"),
        line("M93 28L97 30M93 32L97 30"),
        line("M92 30H93"),
        line("M97 28V30"),
        line("M97 28L96 32"),
        "<circle cx='97' cy='30' r='1'/>",
    ):
        assert inspect(sample(symbol, PLAIN + unknown))[1]["issue"] is None


@pytest.mark.parametrize("symbol", ["⊣", "↔", "⇌", "—"])
def test_checks_are_advisory_and_never_modify_the_illustration(symbol):
    tagged = sample(symbol, STOP)
    untagged = svg(f"<g>{STOP}</g>", desc="")
    assert svgdraw.to_objects(tagged, PAGE) == svgdraw.to_objects(untagged, PAGE)
    assert inspect(sample(symbol, ""))[1]["issue"] == "missing"
    assert inspect(tagged.replace("id='Reduced'", "id='Dark'"))[1]["issue"] == "missing"


def test_unrecognised_decorations_do_not_hide_positive_information():
    # 自画的端点无法量出，仍要核对清单和图上名称。
    desc = "1 | Outside ⊣ Oxidized"
    assert inspect(svg(mark(line("M25 30H28")), desc=desc))[1]["issue"] == "missing"


def test_outside_dash_and_an_association_are_distinct():
    text = svg(
        mark(arrow(97, 23)),
        mark(line("M23 30H97"), n=2),
        desc="1 | — → Reduced | 来自外部；2｜- — Oxidized｜概念关系",
    )
    directed, plain = svgdraw.shown_links(text, PAGE)
    assert (directed["from"], plain["from"]) == ("", "")
    assert "symbol" not in directed and plain["symbol"] == "—"
    assert directed["issue"] is plain["issue"] is None


def test_group_name_cannot_choose_a_diagnostic_code():
    name = "方向反了"
    text = svg(mark(arrow(23, 62))).replace("Oxidized", name)
    reported, shown = inspect(text)
    assert "还有" in reported["problem"]
    assert shown["issue"] == "far"


def test_repeated_use_has_page_coordinates_and_one_highlight_per_instance():
    text = svg(
        "<defs><g id='Pair'><circle r='2'/><circle r='1' fill='#fff'/></g></defs>",
        "<use href='#Pair' x='23' y='20'/><use href='#Pair' x='23' y='50'/>",
        "<g transform='translate(0 -10)'>" + mark(arrow()) + "</g>",
        "<g transform='translate(0 20)'>" + mark(arrow(97, 23)) + "</g>",
        desc="1 | Pair ⇌ Pool | 储放",
        nodes="<g id='Pool'><rect x='98' y='18' width='10' height='35'/></g>",
    )
    reported, shown = inspect(text)
    assert reported["problem"] is None
    assert len(shown["boxes"]) == 2
    assert [b[1] for b in shown["boxes"]] == pytest.approx([20, 50], abs=0.02)


def test_angled_stop_in_a_transformed_group():
    text = sample("⊣", STOP)
    at = text.index("</desc>") + len("</desc>")
    text = (
        text[:at] + "<g transform='rotate(14 60 30)'>" + text[at:].replace("</svg>", "</g></svg>")
    )
    assert inspect(text)[1]["issue"] is None
    assert inspect(text.replace("M97 28", "M23 28"))[1]["issue"] == "reversed"


def test_off_center_line_or_a_curve_is_not_a_stop():
    for part in [line("M97 29V33"), line("M97 28Q92 30 97 32"), line("M97 26V28")]:
        assert inspect(sample("⊣", PLAIN + part))[1]["issue"] is None


def test_unreadable_or_ambiguous_geometry_is_not_a_missing_head():
    for part in ("<text x='12' y='3'>e</text>", line("M3 4H6"), "<circle r='1'/>"):
        assert inspect(sample("→", part))[1]["issue"] is None


def test_number_limit_is_shared_between_description_and_per_element_markers():
    bad = "4" * 4500
    text = svg(mark(arrow(), n=f"{bad}, 7"), desc=f"{bad} | A → B\n7 | Reduced → Oxidized")
    reported, shown = inspect(text)
    assert reported["n"] == 7 and shown["issue"] is None


@pytest.mark.parametrize("read", [svgdraw.shown_links, svgdraw.links])
def test_shared_endpoints_and_marks_land_once_per_drawing(monkeypatch, read):
    landed = svgimport.import_svg
    calls = []

    def measure(*args, **kwargs):
        calls.append(args[0])
        return landed(*args, **kwargs)

    monkeypatch.setattr(svgimport, "import_svg", measure)
    ids = range(1, drawlinks.MAX_LINKS + 1)
    text = svg(
        *[mark(arrow(), n=i) for i in ids],
        desc="\n".join([f"{i} | Reduced -> Oxidized | path" for i in ids]),
    )
    got = read(text, PAGE)
    assert len(got) == drawlinks.MAX_LINKS
    assert not any(k.get("problem") or k.get("issue") for k in got)
    assert len(calls) == 1
    calls.clear()
    read(text, {"w": 60, "h": 35})
    assert len(calls) == 1


def test_a_group_with_several_ids_is_neither_landed_nor_highlighted_twice(monkeypatch):
    text = svg(mark(PLAIN, n="2,2 3"), desc="2 | Reduced — Oxidized\n3 | Reduced — Oxidized")
    landed = svgimport.import_svg
    calls = []

    def measure(*args, **kwargs):
        calls.append(args[0])
        return landed(*args, **kwargs)

    monkeypatch.setattr(svgimport, "import_svg", measure)
    links = svgdraw.shown_links(text, PAGE)
    assert len(links) == 2 and len(calls) == 1
    assert links[0]["boxes"] == links[1]["boxes"] and len(links[0]["boxes"]) == 1


def test_nothing_is_landed_for_an_unlisted_drawing(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("无清单不应重新落图")

    monkeypatch.setattr(svgimport, "import_svg", unexpected)
    assert svgdraw.shown_links(svg(mark(PLAIN), desc=""), PAGE) == []


def test_names_are_not_interpreted_as_relation_types():
    text = svg(mark(arrow()), desc="1 | Reduced → Oxidized | reversible? ⊣? 不能确定")
    assert inspect(text)[1]["issue"] is None


def paired():
    return svg(
        mark(arrow(y=28)),
        mark(arrow(97, 23, 32), n=2),
        desc="1 | Reduced → Oxidized | photo\n2 | Oxidized → Reduced | dark",
    )


def worse(first, next_draft, page):
    return cp._links_worse(first, next_draft, page)


def test_a_revision_cannot_drop_part_of_the_evidence_or_trade_one_defect_for_another():
    before = paired()
    missing = before.replace("\n2 | Oxidized → Reduced | dark", "")
    assert worse(before, missing, PAGE)
    assert worse(before, before.replace("2 |", "3 |"), PAGE)
    assert not worse(missing, before, PAGE)
    first = before.replace("1 | Reduced → Oxidized", "1 | Oxidized → Reduced")
    second = before.replace("2 | Oxidized → Reduced", "2 | Reduced → Oxidized")
    assert worse(first, second, PAGE)
    assert not worse(first, before, PAGE)
    assert not worse(before, before.replace("dark", "dark (proposed)"), PAGE)
    assert not worse(svg(PLAIN, desc=""), first, PAGE)


def test_revision_does_not_replace_a_relation_with_a_renumbered_unrelated_one():
    before = paired()
    after = before.replace("2 |", "12 |").replace("data-link='2'", "data-link='12'")
    assert worse(before, after, PAGE)


def revise(monkeypatch, votes, edits):
    def answer(_system, prompt, validate, *_args, **_kw):
        assert "photo" in prompt and "dark" in prompt
        return validate({"links": votes, "edits": edits})

    monkeypatch.setattr(cp, "_structured", answer)
    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)
    text = paired()
    first = {"ops": [{"op": "draw_svg", "svg": text}], "unhandled": [], "drawing": {"svg": text}}
    after = cp.revise_drawing(
        first["drawing"], first, "画出两条路径", {"page": PAGE, "objects": []}
    )
    return first, after


PHOTO = {"n": 1, "ok": True, "why": "两个端点与指令一致"}
DARK = {"n": 2, "ok": False, "why": "暗态需注明是假设"}
QUALIFY = [{"old": "| dark", "new": "| dark (proposed)"}]


@pytest.mark.parametrize(
    "votes",
    [
        [],
        None,
        [PHOTO],
        [PHOTO, PHOTO],
        [PHOTO, {**DARK, "n": 3}],
        [PHOTO, "2"],
        [PHOTO, {**DARK, "why": ""}],
        [PHOTO, {**DARK, "ok": "false"}],
        [{**PHOTO, "n": True}, DARK],
        [PHOTO, {**DARK, "n": [2]}],
    ],
)
def test_do_not_accept_an_unreviewed_rewrite(monkeypatch, votes):
    first, after = revise(monkeypatch, votes, QUALIFY)
    assert after is first


def test_keep_a_complete_review_and_a_scientific_qualification(monkeypatch):
    first, after = revise(monkeypatch, [DARK, PHOTO], QUALIFY)
    assert after is not first
    assert "dark (proposed)" in after["drawing"]["svg"]


def test_the_review_cannot_hide_a_relation_by_deleting_its_list_entry(monkeypatch):
    edits = [{"old": "\n2 | Oxidized → Reduced | dark", "new": ""}]
    # 判为正确的不许删；判为不对但只删清单行、线还标着同一编号，也不收。
    for votes in ([PHOTO, {**DARK, "ok": True}], [PHOTO, DARK]):
        first, after = revise(monkeypatch, votes, edits)
        assert after is first


def test_reference_qualifications_are_present_in_both_passes():
    system = svgdraw.writing_rules(PAGE)
    assert all(x in system for x in ["⊣", "↔", "⇌", "—", "相关", "因果", "图例"])
    text = sample("⇌", TWO)
    prompt = svgdraw.revise_prompt(text, "还原反应", [], True, svgdraw.links(text, PAGE))
    assert "1. Reduced ⇌ Oxidized" in prompt
    assert LABEL in prompt and "证据" in prompt
    assert "⊣" in svgrevise.system(PAGE)


@pytest.mark.parametrize(
    ("token", "body", "issue"),
    [
        ("⊣", STOP, None),
        ("—", PLAIN, None),
        ("↔", TWO, None),
        ("→", TWO, "reversed"),
        ("—", arrow(), "terminal"),
    ],
)
def test_edit_drawing_uses_the_same_relations_as_first_draw(token, body, issue):
    # 实际原生稿的箭头头是 data-head-end，不是合并前的三角形。
    text = sample(token, body)
    for x, name in ((15, "Reduced"), (105, "Oxidized")):
        text = text.replace(
            f"cx='{x}' cy='30' r='6'/>",
            f"cx='{x}' cy='30' r='6'/><text x='{x}' y='44' font-size='3'>{name}</text>",
        )
    canvas = {"page": PAGE, "objects": []}
    objects = vectorplan.plan(canvas, [{"op": "draw_svg", "svg": text}])["objects"]
    tag = {o["id"]: "1" for o in objects if o["type"] in {"arrow", "path"}}
    draft = svgrevise.write(objects, PAGE, None, tag)
    listed = [f"1 | Reduced {token} Oxidized | {LABEL}"]
    (row,) = svgrevise.shown_links(draft, listed, PAGE)
    assert (row.get("symbol", "→"), row["issue"]) == (token, issue)
    assert row["boxes"]


@pytest.mark.parametrize(
    ("mark", "kind", "issue"),
    [
        ("data-head-start='bar'", "⊣", "reversed"),
        ("data-head-end='bar'", "⊣", None),
        ("data-head-end='bar'", "→", "terminal"),
        ("data-head-end='open'", "—", "terminal"),
        ("data-head-end='diamond'", "—", None),
        ("data-head-start='dot'", "→", None),
        ("data-head-start='open' data-head-end='triangle'", "↔", None),
    ],
)
def test_revised_native_markers_survive_in_the_checklist(mark, kind, issue):
    draft = svg(
        f"<line x1='23' y1='30' x2='97' y2='30' stroke='#345' stroke-width='.5' data-link='6' {mark}/>",
        desc="",
    )
    (link,) = svgrevise.shown_links(draft, [f"6 | Reduced {kind} Oxidized"], PAGE)
    assert link["issue"] == issue


def test_an_unusable_first_draft_can_be_repaired_without_a_review_vote(monkeypatch):
    # 这次在修格式，尚无可看的第一版。只有看图修正阶段才要求逐项审查。
    def answer(_system, _prompt, validate, *_args, **_kw):
        return validate({"edits": [{"old": "old_fault", "new": "fixed"}]})

    monkeypatch.setattr(cp, "_structured", answer)
    original = paired().replace("dark", "old_fault")
    result, approved = cp._edited_svg(original, "修正写法", {"page": PAGE}, ["写法有误"], None)
    assert not approved
    assert result == original.replace("old_fault", "fixed")


@pytest.mark.parametrize(
    "note",
    [
        "功能关联；没有直接靶向的证据",
        "Predicted association; not proof of causality",
        "Estimated from the configurations shown for the calculated energy surfaces, not observed experimentally",
        "ATP | ADP; pH = 7 only",
    ],
)
def test_evidence_and_limitations_are_not_split_at_a_semicolon_or_column_80(note):
    draft = sample("—").replace(LABEL, note)
    reported, shown = inspect(draft)
    assert reported["what"] == shown["what"] == note
    assert note in drawlinks.said(reported)


def test_a_numbered_row_after_a_qualification_still_begins_another_relation():
    draft = paired().replace("photo\n2 |", "photo; in the model only； 2｜")
    a, b = svgdraw.links(draft, PAGE)
    assert a["what"] == "photo; in the model only"
    assert b["n"] == 2 and b["what"] == "dark"


def test_distinct_chemical_labels_are_not_folded_into_the_same_object():
    # 元素 Co 和分子 CO 只差一个字母的大写，两端必须能独立定位。
    for body, expected in ((arrow(), None), (arrow(97, 23), "reversed")):
        text = sample("→", body).replace("Reduced", "Co").replace("Oxidized", "CO")
        assert inspect(text)[1]["issue"] == expected


def test_revision_lists_do_not_turn_subscripts_into_spaces():
    draft = (
        "<svg viewBox='0 0 120 70'>"
        + NODES.replace("Reduced", "Reduced form")
        + mark(PLAIN)
        + "</svg>"
    )
    (link,) = svgrevise.shown_links(
        draft, ["1 | Reduced_form — Oxidized | E_gap; at T_ref only"], PAGE
    )
    assert link["issue"] is None
    assert link["from"] == "Reduced form"
    assert link["what"] == "E_gap; at T_ref only"


@pytest.mark.parametrize(
    ("old", "replacement"),
    [
        ("| photo", "| proven under all conditions"),
        ("| photo", "|"),
        ("1 | Reduced → Oxidized | photo", "1 | Oxidized → Reduced | photo"),
        ("1 | Reduced → Oxidized | photo", "1 | Reduced → Reduced | photo"),
    ],
)
def test_an_automatic_rewrite_must_respect_what_it_just_approved(monkeypatch, old, replacement):
    first, after = revise(monkeypatch, [PHOTO, DARK], [*QUALIFY, {"old": old, "new": replacement}])
    assert after is first


def test_the_same_claim_in_an_equivalent_notation_is_allowed(monkeypatch):
    edit = {"old": "1 | Reduced → Oxidized", "new": "1|Reduced -> Oxidized"}
    first, after = revise(monkeypatch, [PHOTO, DARK], [*QUALIFY, edit])
    assert after is not first and "dark (proposed)" in after["drawing"]["svg"]


@pytest.mark.parametrize("direction", ["->", "—", "⊣", "⇌"])
def test_reading_parts_once_yields_the_same_boxes_as_individual_svg_fragments(direction):
    # 两处使用同一个定义。图中的另一层不是被测关系，不能参与求外框或端点。
    shape = {"->": arrow(), "—": PLAIN, "⊣": STOP, "⇌": TWO}[direction]
    nodes = (
        "<defs><g id='Site'><circle r='6'/><circle r='3' fill='white'/></g></defs>"
        "<g transform='translate(15,30)'><use id='Start' href='#Site'/></g>"
        "<g id='End'><use href='#Site' x='105' y='30'/></g>"
        "<g id='Scale'><path d='M1 5H111' stroke='#555'/></g>"
    )
    text = svg(mark(shape), nodes=nodes, desc=f"1 | Start {direction} End | route")
    original = drawlinks.check(*svgdraw.tidy(text, PAGE), svgdraw._land_part(PAGE), shown=True)
    shown = svgdraw.shown_links(text, PAGE)
    assert shown == original
    assert len(shown) == 1 and shown[0]["boxes"] and not shown[0]["issue"]


def test_hidden_and_nested_links_measure_only_the_original_controlled_leaves():
    nests = mark(PLAIN, n=2)
    text = svg(
        mark(nests),
        "<g display='none'>" + mark(arrow(), n=3) + "</g>",
        desc="\n".join(f"{n} | Reduced — Oxidized" for n in (1, 2, 3)),
    )
    a, b, c = svgdraw.shown_links(text, PAGE)
    assert a["boxes"] == b["boxes"] and len(a["boxes"]) == 1
    assert not c["boxes"] and c["issue"] is not None


def test_siblings_outside_the_review_do_not_land_and_nested_shapes_are_not_repeated(monkeypatch):
    counts = []
    importer = svgimport.import_svg

    def traced(*args, **kw):
        result = importer(*args, **kw)
        counts.append(len(result["objects"]))
        return result

    monkeypatch.setattr(svgimport, "import_svg", traced)
    text = svg(
        mark(mark(arrow(), n=2)),
        "<g id='Scale'>" + PLAIN * 200 + "</g>",
        desc="1 | Reduced -> Oxidized\n2 | Reduced -> Oxidized",
    )
    a, b = svgdraw.shown_links(text, PAGE)
    assert not a["issue"] and not b["issue"]
    assert counts == [4]  # 两个端点、一个箭杆和一个头。不计 200 条刻度。


ADDED = [
    {"old": "| dark</desc>", "new": "| dark\n3 | Reduced → Oxidized | missing one</desc>"},
    {"old": "</svg>", "new": mark(arrow(y=36), n=3) + "</svg>"},
]
RIGHT = {**DARK, "ok": True}
WRONG = {"n": 2, "ok": False, "why": "原文没有这条"}
DROP = [
    {"old": "\n2 | Oxidized → Reduced | dark", "new": ""},
    {"old": mark(arrow(97, 23, 32), n=2), "new": ""},
]


@pytest.mark.parametrize(
    "votes",
    [
        [PHOTO, RIGHT, {"n": 3, "ok": False, "why": "原来漏了"}],
        [PHOTO, RIGHT, {"n": 41, "ok": True, "why": "超出核对范围"}],
        [{**PHOTO, "n": "1"}, {**RIGHT, "n": " 2 "}],
        [{**PHOTO, "why": ""}, {"n": 2, "ok": True}],
    ],
)
def test_extra_numbers_string_numbers_and_a_bare_ok_still_count(monkeypatch, votes):
    first, after = revise(monkeypatch, votes, ADDED)
    assert after is not first and "missing one" in after["drawing"]["svg"]


def test_a_relation_explicitly_judged_wrong_may_be_removed(monkeypatch):
    first, after = revise(monkeypatch, [PHOTO, WRONG], DROP)
    assert after is not first and "dark" not in after["drawing"]["svg"]
    for votes in ([PHOTO, RIGHT], [PHOTO, {**WRONG, "why": " "}]):
        first, after = revise(monkeypatch, votes, DROP)
        assert after is first


def test_merging_two_arrows_needs_both_numbers_judged_wrong(monkeypatch):
    merged = [
        {"old": "1 | Reduced → Oxidized | photo", "new": "1 | Reduced ⇌ Oxidized | both"},
        {"old": "\n2 | Oxidized → Reduced | dark", "new": ""},
        {"old": "</g><g data-link='2'>", "new": ""},
    ]
    no = {**PHOTO, "ok": False, "why": "应是一对可逆步骤"}
    first, after = revise(monkeypatch, [no, WRONG], merged)
    assert after is not first
    (link,) = svgdraw.shown_links(after["drawing"]["svg"], PAGE)
    assert (link["symbol"], link["issue"]) == ("⇌", None)
    for votes in ([PHOTO, WRONG], [no, RIGHT]):
        first, after = revise(monkeypatch, votes, merged)
        assert after is first


def test_a_slightly_short_line_does_not_outweigh_two_repairs():
    desc = "1 | Reduced → Oxidized\n2 | Oxidized → Reduced\n3 | Reduced → Oxidized"

    def three(a, b, c):
        return svg(mark(a), mark(b, n=2), mark(c, n=3), desc=desc)

    before = three(arrow(97, 23, 28), arrow(y=32), arrow(y=36))
    short = three(arrow(y=28), arrow(97, 23, 32), arrow(23, 80, 36))
    assert [k["issue"] for k in svgdraw.shown_links(short, PAGE)] == [None, None, "far"]
    assert not worse(before, short, PAGE)
    assert worse(short, three(arrow(y=28), arrow(97, 23, 32), arrow(97, 23, 36)), PAGE)


@pytest.mark.parametrize("name", ["电子—空穴对", "Michaelis—Menten"])
def test_a_dash_inside_a_name_is_not_a_second_relation(name):
    text = svg(mark(arrow()), desc="1 | Reduced → Oxidized").replace("Reduced", name)
    (link,) = svgdraw.shown_links(text, PAGE)
    assert (link["from"], link["issue"]) == (name, None)


def test_case_only_differences_fall_back_when_there_is_one_candidate():
    text = svg(mark(arrow()), desc="1 | reduced → OXIDIZED")
    assert inspect(text)[1]["issue"] is None
    both = svg(
        mark(arrow()),
        desc="1 | co → Oxidized",
        nodes=NODES.replace("Reduced", "Co") + "<g id='CO'><circle cx='15' cy='50' r='3'/></g>",
    )
    assert inspect(both)[1]["issue"] == "missing"


def harpoons(upper="M23 28H97L93 26", lower="M97 32H23L27 34"):
    return line(upper) + line(lower)


@pytest.mark.parametrize(
    ("symbol", "body", "issue"),
    [
        ("⇌", harpoons(), None),
        ("↔", harpoons(), None),
        ("⇌", harpoons("M97 28H23L27 26"), "terminal"),
        ("→", line("M23 30H97L93 28"), None),
        ("→", line("M97 30H23L27 32"), "reversed"),
        # 几乎原路折回的一小笔、锯齿拿不准，不报缺头；直角拐弯是走线，照旧算没有头。
        ("⇌", harpoons("M23 28H97L97 25", "M97 32H23L21 29"), "terminal"),
        ("—", line("M23 30H97L94 27.2"), "terminal"),
        ("—", line("M23 30L60 30L57 28L70 30L67 28L97 30L94 28"), None),
        ("→", line("M23 30H97L91 29.8"), None),
        ("→", line("M23 30H94V33"), "headless"),
    ],
)
def test_half_arrows_drawn_into_the_line(symbol, body, issue):
    assert inspect(sample(symbol, body))[1]["issue"] == issue


# ---- 被否掉的线不能换个挂法留在图上
ROW_2 = {"old": "\n2 | Oxidized → Reduced | dark", "new": ""}
BACK = arrow(97, 23, 32)


@pytest.mark.parametrize(
    "moved",
    [
        [{"old": mark(BACK, n=2), "new": mark(BACK, n=1)}],
        [{"old": mark(BACK, n=2), "new": f"<g>{BACK}</g>"}],
        [{"old": mark(BACK, n=2), "new": mark(BACK, n="2 1")}],
        [{"old": mark(BACK, n=2), "new": mark(BACK, n=41)}],
        [{"old": mark(BACK, n=2), "new": f"<defs><g id='Old'>{BACK}</g></defs><use href='#Old'/>"}],
        [
            {
                "old": mark(BACK, n=2),
                "new": f"<defs><g id='Old'>{BACK}</g></defs>" + mark("<use href='#Old'/>", n=1),
            }
        ],
        # 挪一点点再并进去，还是那一根
        [{"old": mark(BACK, n=2), "new": mark(arrow(96.4, 23.5, 32.3), n=1)}],
    ],
)
def test_a_rejected_line_cannot_stay_under_another_disguise(monkeypatch, moved):
    first, after = revise(monkeypatch, [PHOTO, WRONG], [ROW_2, *moved])
    assert after is first


def test_position_is_compared_even_when_the_direction_agrees():
    """两支同向的箭头：否掉第二支、把它并进第一支，只有按位置认线才看得出来。"""
    two = svg(
        mark(arrow(y=28)),
        mark(arrow(y=36), n=2),
        desc="1 | Reduced → Oxidized | photo\n2 | Reduced → Oxidized | dark",
    )
    merged = two.replace("\n2 | Reduced → Oxidized | dark", "").replace(
        "data-link='2'", "data-link='1'"
    )
    votes = {1: True, 2: False}
    assert not svgdraw.shown_links(merged, PAGE)[0]["issue"]
    assert cp._links_worse(two, merged, PAGE, votes)
    assert not cp._links_worse(two, merged, PAGE, {1: False, 2: False})
    nudged = merged.replace(arrow(y=36), arrow(23.5, 96.4, 36.6))
    assert cp._links_worse(two, nudged, PAGE, votes)
    redrawn = merged.replace(arrow(y=36), arrow(y=44))
    assert not cp._links_worse(two, redrawn, PAGE, votes)


@pytest.mark.parametrize(
    "new_line",
    [mark(arrow(y=40), n=1), mark(arrow(23, 97, 32), n=1), ""],
)
def test_removing_the_old_line_and_drawing_a_new_one_is_a_normal_repair(monkeypatch, new_line):
    edits = [ROW_2, {"old": mark(BACK, n=2), "new": new_line}]
    first, after = revise(monkeypatch, [PHOTO, WRONG], edits)
    assert after is not first


@pytest.mark.parametrize(
    "extra",
    [
        arrow(97, 23, 32),
        line("M97 40H60") + arrow(60, 23, 40),
        line("M23 32L27 34", "") + line("M97 32H23L27 34"),
    ],
)
def test_one_backward_arrow_beside_a_forward_one_is_reported(extra):
    text = svg(mark(arrow(y=28), extra))
    assert inspect(text)[1]["issue"] == "reversed"


@pytest.mark.parametrize(
    "body",
    [
        # 分几段绕行的一支：最后一段是往回走的，整支仍从来源到目标
        line("M15 36V50H112") + line("M112 50V30") + arrow(112, 111, 30),
        line("M23 30H60") + line("M60 30V55H105") + arrow(105, 104, 37),
        # 一根主干分叉到几个目标，其中一支折回来源附近
        line("M23 30H60") + arrow(60, 97, 30) + line("M60 30V45") + arrow(60, 24, 45),
        line("M23 30H50") + arrow(50, 97, 30) + arrow(50, 30, 30),
        # 回程只画到一半（尖没顶到来源），不当成反着画的一支
        arrow(y=28) + arrow(99, 45, 40),
    ],
)
def test_a_routed_or_forked_arrow_is_not_called_backward(body):
    assert inspect(svg(mark(body)))[1]["issue"] in (None, "far")


@pytest.mark.parametrize("symbol", ["⊣", "—"])
@pytest.mark.parametrize("extra", ["", "<circle cx='60' cy='10' r='1'/>"])
def test_an_arrowhead_under_a_blunt_or_undirected_relation_is_reported(symbol, extra):
    body = (STOP if symbol == "⊣" else PLAIN) + arrow(97, 23, 40) + extra
    assert inspect(sample(symbol, body))[1]["issue"] == "terminal"


def test_a_second_return_path_on_a_one_way_step_needs_review_even_if_the_caption_stays():
    _, initial = inspect(sample("→", arrow()))
    changed, shown = inspect(sample("→", TWO))
    assert shown["issue"] == "reversed" and "画反" in changed["problem"]
    assert drawlinks.worse([initial], [shown])
    assert drawlinks.worse([initial], [shown], {1: True})
    _, fixed = inspect(sample("⇌", TWO))
    assert not drawlinks.worse([shown], [fixed])


@pytest.mark.parametrize("token", ["→", "⇌", "↔"])
def test_complete_opposing_paths_may_share_the_label_but_not_a_one_way_claim(token):
    # 上下两支箭头各有自己的 data-link，第二支放在带变换的组里。
    text = svg(
        mark(arrow(y=28)),
        "<g transform='translate(120 0) scale(-1 1)'>" + mark(arrow(y=32)) + "</g>",
        desc=f"1 | Reduced {token} Oxidized | {LABEL}",
    )
    _, shown = inspect(text)
    assert len(shown["boxes"]) == 2
    assert shown["issue"] == ("reversed" if token == "→" else None)


@pytest.mark.parametrize(
    "nodes,desc,extra,issue",
    [
        (NODES, "Reduced → Reduced", "", None),
        (NODES, "Reduced → -", "", "reversed"),
        (NODES, "- → Oxidized", "", "reversed"),
        (NODES, "Reduced → Oxidized", "<circle cx='60' cy='30' r='1.5'/>", "reversed"),
        (
            "<g id='Reduced'><rect x='0' y='10' width='120' height='40'/></g>"
            "<g id='Oxidized'><circle cx='105' cy='30' r='6'/></g>",
            "Reduced → Oxidized",
            "",
            None,
        ),
    ],
)
def test_loops_overlaps_and_a_single_known_end_around_two_opposite_arrows(
    nodes, desc, extra, issue
):
    _, shown = inspect(svg(mark(TWO + extra), nodes=nodes, desc="1 | " + desc + " | note"))
    assert shown["issue"] == issue


# 借线用例取自 #3652（合并提交 b4b67f3ebd）。
#: 原线原样留在一个普通组里（不在 `defs`），再用 `<use>` 把它引回原地、挂到判为正确的编号上。
ASIDE = f"<g id='Kept' transform='translate(0 40)'>{BACK}</g>"
BORROWED = ASIDE + mark("<use href='#Kept' y='-40'/>", n=1)


def test_a_line_borrowed_from_outside_defs_is_still_recognised():
    before = paired()
    hidden = before.replace(mark(BACK, n=2), BORROWED).replace(
        "\n2 | Oxidized → Reduced | dark", ""
    )
    _, by_number = svgdraw.link_traces(hidden, PAGE)
    assert len(by_number[1]) >= 2, "借来的那根线量不出来，就认不出它是被否掉的那根"
    assert cp._links_worse(before, hidden, PAGE, {1: True, 2: False})


def test_a_reversed_arrow_is_reported_when_names_differ_only_in_case():
    wrong = svg(mark(arrow(97, 23)), desc="1 | reduced → OXIDIZED | x")
    reported, shown = inspect(wrong)
    assert shown["issue"] == "reversed" and reported["problem"]


@pytest.mark.parametrize("decorated", [False, True])
def test_the_review_compares_both_versions_the_same_way(monkeypatch, decorated):
    """首版只有画风提示、没有几何毛病时，改后多出一处几何毛病就要退回首版。"""
    body = paired()
    if decorated:
        body = body.replace(
            "</desc>",
            "</desc><defs><radialGradient id='h'><stop stop-color='#ffee00' stop-opacity='.8'/>"
            "<stop offset='1' stop-color='#ffee00' stop-opacity='0'/></radialGradient></defs>"
            "<circle cx='20' cy='60' r='6' fill='url(#h)'/><circle cx='100' cy='60' r='6' fill='url(#h)'/>",
        )
    off_page = "<text x='118' y='68' font-size='5'>outside the page entirely</text></svg>"
    first = {"ops": [{"op": "draw_svg", "svg": body}], "unhandled": [], "drawing": {"svg": body}}
    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)
    for edit, kept in (
        ({"old": "</svg>", "new": off_page}, True),
        ({"old": "</svg>", "new": "<text x='50' y='60' font-size='3'>dark</text></svg>"}, False),
    ):
        monkeypatch.setattr(
            cp,
            "_structured",
            lambda _s, _p, validate, *a, **k: validate({"links": [PHOTO, RIGHT], "edits": [edit]}),
        )
        after = cp.revise_drawing(first["drawing"], first, "画", {"page": PAGE, "objects": []})
        assert (after is first) is kept


def test_a_defs_inside_the_linked_group_does_not_silence_the_check():
    """单拎一段落图时，组里自带的 `<defs>` 抄两份会因 id 重复整段读不进来，反着画也查不出。"""
    dot = "<defs><circle id='Dot' r='1'/></defs>"
    text = svg(mark(dot + arrow(97, 23)))
    reported, shown = inspect(text)
    assert shown["issue"] == "reversed" and reported["problem"] and shown["boxes"]
