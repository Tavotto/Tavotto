"""文字说明的起笔位置，对照 Origin 2027（Arial）导出的 PDF：box-solid、box-faded、rich-notes。"""

from pathlib import Path

import pytest

from tavotto.engine import originchart
from test_chart_native_api import _element, project as _native_project
from test_origin_plot_visibility import _open, _save, _view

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


def test_a_moved_boxed_note_is_saved_where_it_was_put(project):
    client, _ = project
    path = FIXTURES / "textbox" / "box-faded.opju"
    panel = _open(client, path.read_bytes(), "faded")
    gid = "fig.texts_0"
    patches = [dict(gid=gid, prop="pos_frac", value=[0.3, 0.4])]
    edited = {**panel, "patches": [*panel["patches"], *patches]}
    view = _view(client, edited)
    cold = _view(client, _open(client, _save(client, edited, view), "copy"))
    assert _element(cold, gid)["anchor"] == pytest.approx(_element(view, gid)["anchor"], abs=2e-3)
