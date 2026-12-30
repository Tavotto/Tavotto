"""说明的文字框按行高画（`texts[].box_fit = "line"`），与 Origin 一样不随字形高矮变。"""

import json
import subprocess
from pathlib import Path

import pytest

from support.dependency_repair import WORKER_PY, needs_worker
from tavotto.engine import originchart, originreplay, origintextbox

FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")
SRC = Path(originchart.__file__).parents[2]

# 每个框相对首行基线量：[下沿, 上沿]（字号 100、72 dpi，即百分之几个字号）。
_PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
from tavotto.engine import chartlinebox, chartmanifest, mixedtext
from tavotto.engine.bridgeboot import load_render_modules

overrides = load_render_modules().overrides
fig = plt.figure(dpi=72)


def box(text, fit=True, families=("DejaVu Sans",), rotation=0, runs=False):
    t = fig.text(0.5, 0.5, text, fontsize=100, family=list(families), rotation=rotation)
    if fit:
        chartlinebox.fit(t)
    if runs:
        line = [{"text": text, "underline": True}]
        mixedtext.set_runs(t, [line], plain=text, color="black", follow=False)
    patch = overrides._bbox_ensure(t)
    patch.set_boxstyle("square", pad=0) if not fit else overrides._boxstyle_set(
        patch, 0, False, "layout"
    )
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    e, g = patch.get_window_extent(r), t.get_window_extent(r)
    base = t.get_transform().transform(t.get_position())[1]
    kinds = []
    for rounded, centering in ((True, "layout"), (False, "glyph"), (False, "layout")):
        overrides._boxstyle_set(patch, 0.3, rounded, centering)
        kinds.append(type(patch.get_boxstyle()).__name__)
    lines = t._get_layout(r)[1]
    first = lines[0][2][1] if len(lines[0]) == 3 else lines[0][3]
    t.remove()
    return dict(baselines=first, box=[e.y0 - base, e.y1 - base], layout=[g.y0 - base, g.y1 - base], kinds=kinds)


def margins():
    # 四边内距不同的框：原值时、内距改过、撤销回平均值，相对同一段字的四条边。
    t = fig.text(0.5, 0.5, "one", fontsize=100, family=["DejaVu Sans"])
    chartlinebox.fit(t, [0.4, 0.1, 0.2, 0.3])
    patch = overrides._bbox_ensure(t)
    got = []
    for pad in (0.25, 0.5, 0.25):
        overrides._boxstyle_set(patch, pad, False, "layout")
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        e, g = patch.get_window_extent(r), t.get_window_extent(r)
        base = t.get_transform().transform(t.get_position())[1]
        got.append([e.x0 - g.x0, e.y0 - base, e.x1 - g.x1, e.y1 - base])
    t.remove()
    return got


def ratios(family):
    path = font_manager.findfont(family)
    return chartmanifest.line_metrics(overrides.font_file_key(path))[:2]


print(json.dumps(dict(
    low=box("one"), high=box("One"), run=box("one", runs=True), two=box("one\ntwo"), script=box("x$^{2^{2}}$$_{i}$"),
    mixed=box("a\u03b1", families=("cmr10", "DejaVu Sans")), single=box("a", families=("cmr10",)),
    turned=box("one", rotation=30), plain=box("one", fit=False, rotation=30),
    dejavu=ratios("DejaVu Sans"), cmr=ratios("cmr10"), margins=margins(),
)))
"""


@pytest.fixture(scope="module")
def boxes():
    done = subprocess.run(
        [WORKER_PY, "-c", _PROBE, str(SRC)], capture_output=True, encoding="utf-8", check=False
    )
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_worker
def test_the_box_follows_the_font_line_and_not_the_letters(boxes):
    ascent, descent = boxes["dejavu"]
    assert boxes["low"]["box"] == pytest.approx([-100 * descent, 100 * ascent], abs=1)
    assert boxes["high"]["box"] == pytest.approx(boxes["low"]["box"], abs=0.1)


@needs_worker
def test_a_line_drawn_run_by_run_gets_the_same_box(boxes):
    assert boxes["run"]["box"] == pytest.approx(boxes["low"]["box"], abs=0.5)


@needs_worker
def test_a_second_line_adds_one_line_step_below(boxes):
    one, two = boxes["low"]["box"], boxes["two"]["box"]
    assert two[0] == pytest.approx(one[0], abs=0.5)
    step = boxes["two"]["baselines"]
    assert two[1] == pytest.approx(one[1] + step, abs=1)


@needs_worker
def test_superscripts_and_subscripts_stay_inside(boxes):
    low, high = boxes["script"]["box"]
    bottom, top = boxes["script"]["layout"]
    assert low <= bottom + 0.1 and high >= top - 0.1


@needs_worker
def test_a_fallback_font_in_the_line_takes_the_larger_ascent_and_descent(boxes):
    ascent, descent = map(max, boxes["dejavu"], boxes["cmr"])
    assert boxes["mixed"]["box"] == pytest.approx([-100 * descent, 100 * ascent], abs=1)
    assert boxes["mixed"]["box"] != pytest.approx(boxes["single"]["box"], abs=1)


@needs_worker
def test_turned_text_keeps_the_ordinary_box(boxes):
    assert boxes["turned"]["box"] == pytest.approx(boxes["plain"]["box"], abs=0.1)


@needs_worker
def test_the_centering_choice_still_replaces_the_line_box(boxes):
    assert boxes["low"]["kinds"] == ["LineRound", "GlyphSquare", "LineSquare"]
    assert boxes["plain"]["kinds"] == ["Round", "GlyphSquare", "Square"]


@needs_worker
def test_unequal_margins_hold_until_the_padding_is_changed(boxes):
    ascent, descent = (100 * v for v in boxes["dejavu"])
    four, changed, back = boxes["margins"]
    assert four == pytest.approx([-40, -descent - 30, 20, ascent + 10], abs=1)
    assert changed == pytest.approx([-50, -descent - 50, 50, ascent + 50], abs=1)
    assert back == pytest.approx(four, abs=0.1)


@pytest.mark.parametrize(
    ("name", "expected"), [("box-faded", [0.4, 0.1, 0.2, 0.3]), ("box-solid", None)]
)
def test_only_unequal_margins_are_kept(name, expected):
    raw = (FIXTURES / "textbox" / f"{name}.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page="Sample")
    (note,) = (t for t in chart["model"]["texts"] if t["text"] == "Sample note")
    assert note.get("box_margins") == expected


@pytest.mark.parametrize(
    ("name", "page"),
    [("textbox/box-solid", "Sample"), ("markup/rich-notes", "Words")],
)
def test_imported_notes_are_boxed_by_the_line(name, page):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page=page)
    assert {t.get("box_fit") for t in chart["model"]["texts"] if "line_step" in t} == {"line"}


def test_a_panel_read_before_does_not_gain_the_line_box():
    raw = (FIXTURES / "textbox" / "box-solid.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page="Sample", native_line_box=False)
    assert not any("box_fit" in t for t in chart["model"]["texts"])
    _, current, _, _ = originchart.import_page(raw, ENGINE, page="Sample")
    for model, expected in ((chart, False), (current, True)):
        options = originreplay.archive_options(model, model["model"])
        assert options["native_line_box"] is expected


def test_a_composite_page_read_before_keeps_its_notes(monkeypatch):
    raw = (FIXTURES / "originlab" / "TimeSeriesExplorer.opju").read_bytes()

    def read(offset, **options):
        monkeypatch.setattr(
            origintextbox, "note_offsets", lambda style, **k: (offset, offset, k["drop"] + offset)
        )
        _, chart, _, _ = originchart.import_page(raw, ENGINE, **options)
        return chart

    # An older reading of the page, without margins or the line box.
    old = read(0.0, native_line_box=False)
    assert old["model"]["texts"] and old["model"]["texts"][0]["id"].startswith("layer1_")
    again = read(5.0, **originreplay.archive_options(old, old["model"]))
    assert again["model"]["texts"] == old["model"]["texts"]
