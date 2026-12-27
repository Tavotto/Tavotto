"""暗底上的箭头在自动审稿前后要能看清。核对对象按可读组名归属，不能抵消其他地方的错误。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import changeplan as cp, svgdraw, svgrevise, vectorplan

PAGE = {"w": 120, "h": 80}
DARK, PALE = "#344e57", "#dfeee7"
PLATE = f"<rect x='10' y='6' width='100' height='68' fill='{DARK}'/>"
WORD = "<text x='15' y='16' font-size='1' fill='#edf0ea'>Cathode</text>"


def sheet(*body):
    return "<svg viewBox='0 0 120 80'>" + "".join(body) + "</svg>"


def step(group="Entry", color=PALE, y=30):
    return (
        f"<g id='{group}' transform='translate(0 {y})'>"
        f"<path d='M20 0H91' fill='none' stroke='{color}' stroke-width='.5'/>"
        f"<path d='M91 -.85L93 0L91 .85Z' fill='{color}'/></g>"
    )


def canvas(*parts):
    blank = {"page": PAGE, "objects": []}
    if parts:
        blank["objects"] = vectorplan.plan(blank, [{"op": "draw_svg", "svg": sheet(*parts)}])[
            "objects"
        ]
    return blank


def review(monkeypatch, text, edits, existing=None):
    existing = canvas() if existing is None else existing
    first = {"ops": [{"op": "draw_svg", "svg": text}], "unhandled": [], "drawing": {"svg": text}}
    prompts = []
    original = deepcopy(existing)

    def answer(_system, prompt, validate, *_args, **_kw):
        prompts.append(prompt)
        return validate({"edits": [{"old": a, "new": b} for a, b in edits]})

    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)
    monkeypatch.setattr(cp, "_structured", answer)
    result = cp.revise_drawing(first["drawing"], first, "画电极及反离子的去向", existing)
    assert original == existing
    assert len(prompts) == 1
    return prompts[0], result["drawing"]["svg"]


def test_covering_a_previously_readable_head_is_not_payment_for_fixing_a_label(monkeypatch):
    text = sheet(PLATE, WORD, step())
    cover = "<circle cx='92' cy='30' r='4' fill='#b0c1ca'/>"
    changes = [("font-size='1'", "font-size='3'"), ("</svg>", cover + "</svg>")]
    prompt, final = review(monkeypatch, text, changes)
    assert "Cathode" in prompt
    assert final == text
    _, improved = review(monkeypatch, text, changes[:1])
    assert improved != text and "font-size='3'" in improved


def test_a_readable_exit_is_not_a_substitute_for_a_readable_entry(monkeypatch):
    going_in, coming_out = step(), step("Exit", DARK, y=50)
    before = sheet(PLATE, going_in, coming_out)
    prompt, final = review(
        monkeypatch,
        before,
        [(going_in, step(color=DARK)), (coming_out, step("Exit", PALE, 50))],
    )
    assert "「Exit」" in prompt and "对比" in prompt
    assert final == before


def test_the_new_sheet_is_proofed_on_the_existing_dark_backing(monkeypatch):
    before = sheet(step(color=DARK))
    prompt, result = review(monkeypatch, before, [(step(color=DARK), step())], canvas(PLATE))
    assert "「Entry」" in prompt and "对比" in prompt
    assert result == sheet(step())
    prompt, result = review(monkeypatch, result, [(step(), step(color=DARK))], canvas(PLATE))
    assert "「Entry」" not in prompt
    assert result == sheet(step())


def test_the_preexisting_diagram_is_a_backdrop_only_not_an_invitation_to_relabel_it():
    existing = canvas(PLATE, WORD, step("Other", DARK, 50))
    original = deepcopy(existing)
    clean = svgdraw.assess(
        svgdraw.to_objects(sheet(step()), PAGE), PAGE, behind=existing["objects"]
    )
    assert not clean.notes
    assert original == existing


@pytest.mark.parametrize("shift", [1, 2.5, -3])
def test_repositioning_the_same_dim_arrow_does_not_invent_a_new_regression(shift):
    def report(position):
        return svgdraw.assess(
            svgdraw.to_objects(sheet(PLATE, step(color=DARK, y=position)), PAGE), PAGE
        )

    a, b = report(30), report(30 + shift)
    assert a.notes and b.notes and a.notes != b.notes
    assert not b.worse(a)


def test_geometry_has_a_budget_but_too_many_small_labels_cannot_bury_a_signal():
    labels = [WORD.replace("y='16'", f"y='{9 + 3 * n}'") for n in range(17)]
    objects = svgdraw.to_objects(sheet(PLATE, *labels, step(color=DARK, y=67)), PAGE)
    result = svgdraw.assess(objects, PAGE, most=3)
    assert len(result.notes) == 3
    assert "17" in result.notes[0]
    assert any("「Entry」" in warning for warning in result.notes)


def test_revision_cannot_exchange_an_unreadable_head_for_an_unrelated_text_problem(monkeypatch):
    initial = canvas(PLATE, WORD, step())
    raw = svgrevise.write(initial["objects"], PAGE, None)
    assert "Cathode" in raw
    first = {
        "ops": [{"op": "edit_drawing", "passes": [[{"old": ">Cathode<", "new": ">Plate<"}]]}],
        "unhandled": [],
        "revision": {"links": []},
    }
    proposal = cp.revised_canvas(initial, first["ops"])
    draft = svgrevise.write(proposal, PAGE, None)
    assert "Plate" in draft and PALE in draft
    tagged = next(s for s in draft.split("<text ") if ">Plate<" in s)
    size = tagged.split("font-size='", 1)[1].split("'")[0]
    edits = [
        {"old": f"font-size='{size}'", "new": "font-size='3'"},
        {"old": PALE, "new": DARK, "all": True},
    ]
    desired = {"edits": edits, "unhandled": [], "notes": [], "links": []}
    # 先证明自动修订本身可以落图并且问题发生了交换，避免把语法失败误当作回退。
    revised = cp._revision(desired, initial, "改名", None, None, first["ops"][0]["passes"])
    assert revised["ops"]
    errors = svgdraw.findings(cp.revised_canvas(initial, revised["ops"]), PAGE)
    assert len(errors) == 1 and "箭头" in errors[0]
    monkeypatch.setattr(cp, "_ask_edits", lambda *_args, **_kwargs: desired)
    assert cp.look_again(first, "改名", initial) is first


def test_id_regeneration_keeps_the_readable_name_chain_and_never_leaks_internal_keys():
    a = canvas(PLATE, step(color=DARK))["objects"]
    b = deepcopy(a)
    item = b[-1]
    gid = item["groupId"]
    item["groupId"] = "private_group_id"
    item["groupPath"] = ["private_group_id"]
    item["groupNames"] = {"private_group_id": item["groupNames"][gid]}
    x, y = (svgdraw.assess(items, PAGE) for items in (a, b))
    assert x.notes == y.notes and "「Entry」" in y.notes[0] and "private" not in y.notes[0]
    assert not y.worse(x)


def test_text_budget_does_not_mask_a_second_covered_arrow():
    lines = [step("Entry", DARK), step("Return", DARK, 52)]
    before = svgdraw.assess(svgdraw.to_objects(sheet(PLATE, *lines), PAGE), PAGE, most=1)
    mask = "<circle cx='92' cy='52' r='6' fill='#eff1e9'/>"
    after = svgdraw.assess(svgdraw.to_objects(sheet(PLATE, *lines, mask), PAGE), PAGE, most=1)
    assert before.notes == after.notes and len(after.notes) == 1
    assert after.worse(before)
    assert not before.worse(after)


def test_warning_uses_existing_group_chain_before_the_canvas_assigns_ids():
    layer = sheet(PLATE, "<g id='Slit_pore'>", step("Ion_transfer", DARK), "</g>")
    report = svgdraw.assess(svgdraw.to_objects(layer, PAGE), PAGE)
    assert report.signals[0].source == ("Slit pore", "Ion transfer")
    assert report.signals[0].hidden is False


def test_both_tips_are_reviewed_even_when_the_first_already_triggered_a_warning():
    (arrow,) = svgdraw.to_objects(sheet(step(color=DARK)), PAGE)
    arrow.update(headStart="triangle")
    end = "<rect x='88' y='27' width='8' height='6' fill='#344e57'/>"
    start = "<rect x='17' y='27' width='9' height='6' fill='#344e57'/>"
    a = svgdraw.assess([*svgdraw.to_objects(sheet(end), PAGE), arrow], PAGE)
    b = svgdraw.assess([*svgdraw.to_objects(sheet(end, start), PAGE), arrow], PAGE)
    assert len(a.notes) == len(b.notes) == 1
    assert b.worse(a) and not a.worse(b)


def test_a_hidden_start_has_priority_over_a_faint_end_on_the_same_line():
    (arrow,) = svgdraw.to_objects(sheet(step(color=DARK)), PAGE)
    arrow.update(headStart="bar")
    start = "<rect x='17' y='27' width='9' height='6' fill='#344e57'/>"
    before = svgdraw.to_objects(sheet(PLATE), PAGE)
    after = svgdraw.to_objects(sheet(start), PAGE)
    report = svgdraw.assess([*before, arrow, *after], PAGE)
    assert len(report.notes) == 1
    assert "起点端横线" in report.notes[0] and "遮住" in report.notes[0]
