"""文字说明的起笔位置，对照 Origin 2027（Arial）导出的 PDF：box-solid、box-faded、rich-notes。"""

import hashlib
import re
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from tavotto.engine import originchart, origintextbox
from test_chart_native_api import _element, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _notes(name, page, **options):
    raw = (FIXTURES / name).read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page=page, **options)
    return {t["text"]: (t["id"], t["x"], t["y"]) for t in chart["model"]["texts"]}


@pytest.mark.parametrize(
    ("name", "drawn"),
    [("box-solid", (403.44, 79.04)), ("box-faded", (407.28, 78.56))],
)
def test_the_text_of_a_boxed_note_starts_inside_its_margins(name, drawn):
    _, x, y = _notes(f"textbox/{name}.opju", "Sample")["Sample note"]
    assert (x, y) == pytest.approx(drawn, abs=0.8)


@pytest.mark.parametrize(
    ("page", "text", "baseline"),
    [
        ("Words", "\\b(Sample) \\i(n) = 5", 176.5),
        ("Words", "an \\u(under) word", 175.5),
        ("Inks", "\\p150(Big) small", 191.6),
    ],
)
def test_one_line_saved_by_a_simsun_install_sits_on_the_arial_baseline(page, text, baseline):
    notes = _notes("markup/rich-notes.opju", page)
    found = next(value for key, value in notes.items() if key.endswith(text.split()[-1]))
    assert found[2] == pytest.approx(baseline, abs=1.6)


def test_a_panel_read_before_keeps_where_its_note_was_drawn():
    sid, x, y = _notes("textbox/box-solid.opju", "Sample")["Sample note"]
    old = {sid: (401.28, 74.78399999999999)}
    kept = _notes("textbox/box-solid.opju", "Sample", saved_note_positions=old)["Sample note"]
    assert kept[1:] == pytest.approx(old[sid])
    assert (x, y) != pytest.approx(old[sid], abs=1)


def _import(client, data, page, name="a"):
    response = client.post(f"/api/assets/import?name={name}.opju&page={page}", data=data)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


def _round_trip(client, file, opened, patches, page):
    """Preview the edits, save them, and read the copy back under a new name."""
    hot = _render(client, opened["chart"], patches, file=file)
    saved = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    data = read_origin_copy(saved.get_json())
    name = f"copy{hashlib.sha256(data).hexdigest()[:8]}"
    again_file, again = _import(client, data, page, name)
    cold = _render(client, again["chart"], again["overrides"], file=again_file)
    return hot, cold, data, again_file, again


def _edit(opened, gid, **props):
    kept = [p for p in opened["overrides"] if p["gid"] != gid or p["prop"] not in props]
    return kept + [dict(gid=gid, prop=prop, value=value) for prop, value in props.items()]


def _note(opened, ending):
    return (
        next(
            p["gid"]
            for p in opened["overrides"]
            if p["prop"] == "fontfamily" and p["gid"].startswith("fig.texts_")
        )
        if ending is None
        else "fig.texts_"
        + str(
            next(
                i
                for i, t in enumerate(opened["chart"]["model"]["texts"])
                if t["text"].endswith(ending)
            )
        )
    )


def _drawn(result):
    return re.sub(r"tvsrc_\w+", "", result["svg"])


BOXED = ("textbox/box-faded.opju", "Sample", "note")
SOLID = ("textbox/box-solid.opju", "Sample", "note")
PLAIN = ("markup/rich-notes.opju", "Words", "word")
TWO_LINES = ("markup/multiline-markup.opju", "Italic", "beta)")


@pytest.mark.parametrize(
    ("sample", "edit"),
    [
        (BOXED, dict(pos_frac=[0.3, 0.4])),
        (BOXED, dict(fontsize=22.0)),
        (BOXED, dict(bbox_pad=0.6)),
        (SOLID, dict(fontsize=10.0)),
        (PLAIN, dict(fontsize=24.0)),
        (PLAIN, dict(bbox_visible=True, bbox_facecolor="#ffff00")),
        (PLAIN, dict(text="one\ntwo")),
        (PLAIN, dict(pos_frac=[0.3, 0.4], fontsize=48.0)),
        (TWO_LINES, dict(text="plain words")),
        (TWO_LINES, dict(bbox_visible=True, bbox_facecolor="#ffff00")),
    ],
    ids=lambda v: v[1] if isinstance(v, tuple) else "+".join(v),
)
def test_the_saved_copy_reads_back_as_previewed(project, sample, edit):
    client = project[0]
    name, page, ending = sample
    file, opened = _import(client, (FIXTURES / name).read_bytes(), page)
    gid = _note(opened, ending)
    hot, cold, *_ = _round_trip(client, file, opened, _edit(opened, gid, **edit), page)
    assert _drawn(cold) == _drawn(hot)


@pytest.mark.parametrize(
    ("sample", "there", "back"),
    [
        (BOXED, dict(pos_frac=[0.3, 0.4]), None),
        (SOLID, dict(fontsize=28.0), dict(fontsize=14.0)),
        (PLAIN, dict(fontsize=18.0), dict(fontsize=36.0)),
    ],
)
def test_an_edit_taken_back_returns_the_note_to_its_place(project, sample, there, back):
    client = project[0]
    name, page, ending = sample
    file, opened = _import(client, (FIXTURES / name).read_bytes(), page)
    gid = _note(opened, ending)
    start = _element(_render(client, opened["chart"], opened["overrides"], file=file), gid)
    *_, again_file, again = _round_trip(client, file, opened, _edit(opened, gid, **there), page)
    # None drags the note back to the place it was opened at.
    if back is None:
        width, height = 771.84, 547.2
        was = next(t for t in opened["chart"]["model"]["texts"] if t["text"] == "Sample note")
        back = dict(pos_frac=[was["x"] / width, was["y"] / height])
    _, cold, *_ = _round_trip(client, again_file, again, _edit(again, gid, **back), page)
    end = _element(cold, gid)
    assert end["anchor"] == pytest.approx(start["anchor"], abs=2e-3)
    assert end["bbox"] == pytest.approx(start["bbox"], abs=2e-3)


def test_a_box_between_the_two_line_heights_keeps_the_older_baseline():
    style = bytes(103)
    for height, drop in ((14.2, 13.23), (15.1, 15.1 * 0.8), (16.0, 16.0 * 0.8)):
        found = origintextbox.note_offsets(
            style, em=14, height=height, rows=1, drop=height * 0.8, text="a", rotated=False
        )
        assert found == (0.0, 0.0, pytest.approx(drop))


@pytest.mark.parametrize("page", ["Graph4"])
def test_a_note_saved_with_arial_line_heights_does_not_move(page):
    raw = (FIXTURES / "originlab/Climate.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page=page)
    _, before, _, _ = originchart.import_page(
        raw,
        ENGINE,
        page=page,
        saved_note_positions={t["id"]: (t["x"], t["y"]) for t in chart["model"]["texts"]},
    )
    assert chart["model"]["texts"] == before["model"]["texts"]
    notes = [t for t in chart["model"]["texts"] if t["fontsize"] == 14 and "\n" not in t["text"]]
    assert notes


@pytest.mark.parametrize("sample", [BOXED, SOLID], ids=["faded", "solid"])
def test_hiding_a_box_is_listed_as_not_saved(project, sample):
    # Writing a box off is not supported for these notes, with or without margins.
    client = project[0]
    name, page, ending = sample
    file, opened = _import(client, (FIXTURES / name).read_bytes(), page)
    gid = _note(opened, ending)
    patches = _edit(opened, gid, bbox_visible=False)
    hot = _render(client, opened["chart"], patches, file=file)
    body = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    ).get_json()
    assert [n["prop"] for n in body["not_saved"]] == ["bbox_visible"]


@pytest.mark.parametrize(
    ("sample", "text", "lines"),
    [(PLAIN, "one\ntwo", 2), (TWO_LINES, "plain words", 1)],
    ids=["one-to-two", "two-to-one"],
)
def test_new_lines_are_saved_where_origin_draws_them(project, monkeypatch, sample, text, lines):
    """Origin 2027 sets Arial: first baseline 0.945 em under the box, then 1.233 em."""
    client = project[0]
    name, page, ending = sample
    file, opened = _import(client, (FIXTURES / name).read_bytes(), page)
    gid = _note(opened, ending)
    patches = _edit(opened, gid, text=text)
    hot, _, data, *_ = _round_trip(client, file, opened, patches, page)
    last = _element(hot, gid)["anchor"]
    boxes, read = [], originchart._texts

    def spy(*args, **kwargs):
        found = read(*args, **kwargs)
        boxes.extend(v[1] for v in found.values() if v[0].replace("\r", "") == text)
        return found

    monkeypatch.setattr(originchart, "_texts", spy)
    originchart.import_page(data, ENGINE, page=page)
    top, baseline = boxes[0][1] * 0.12, last[1] * 547.2
    first = baseline - (lines - 1) * 1.233 * 36
    assert top == pytest.approx(first - 0.945 * 36, abs=1)


def test_a_padding_edit_taken_back_restores_the_four_margins(project):
    client = project[0]
    name, page, ending = BOXED
    file, opened = _import(client, (FIXTURES / name).read_bytes(), page)
    gid = _note(opened, ending)

    def draw(patches):
        return _drawn(_render(client, opened["chart"], patches, file=file))

    start = draw(opened["overrides"])
    assert draw(_edit(opened, gid, bbox_pad=0.6)) != start
    assert draw(opened["overrides"]) == start
