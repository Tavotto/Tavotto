"""A tick's stroke, caption, and grid line keep their independent visibility."""

import json
import math
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tavotto.rchart.svg import _edge, _text
from tests.test_chartdoc_r import (
    _ok,
    _previewed,
    _renderer as _renderer,
    _script,
    pytestmark as pytestmark,
)
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip


def _marks(folder, name):
    return _previewed(folder, folder / f"{name}.json")


@pytest.mark.parametrize(
    "extra,hidden",
    [
        ("theme_void()", "xy"),
        ("theme(axis.text=element_blank())", "xy"),
        ("theme(axis.text.x=element_blank())", "x"),
        ("theme(axis.text.y=element_blank())", "y"),
        ("scale_x_discrete(labels=NULL)", "x"),
        ("scale_y_continuous(breaks=NULL)", "y"),
        ("theme(axis.title=element_blank())", ""),
    ],
)
def test_hidden_words_do_not_remove_visible_ticks_or_grid(tmp_path, extra, hidden):
    source = _script(tmp_path, " + " + extra)
    opened, _ = _round_trip(source, [_paint()])
    for name in ("a", "b", "c"):
        texts = [m["text"] for m in _marks(tmp_path, name) if m["kind"] == "text"]
        assert ("A" in texts) == ("x" not in hidden)
        assert ("2" in texts) == ("y" not in hidden)
        for title in ("cat", "value"):
            assert (title in texts) == ("axis.title" not in extra and extra != "theme_void()")
        assert {"ctrl", "treat"}.issubset(texts)
    axis = opened["chart"]["model"]["axes"][0]
    if extra == "theme_void()":
        assert not axis["tick_marks"] and not axis["gridlines"]
    elif extra.startswith("theme"):
        assert axis["gridlines"] and axis["tick_marks"]


@pytest.mark.parametrize(
    "words",
    [
        ["A", "", "C"],
        ["", "", ""],
        ["", "\nB", "C\n\nThree"],
    ],
)
def test_empty_words_and_lines_leave_their_breaks_in_place(tmp_path, words):
    labels = ",".join(map(json.dumps, words))
    source = _script(tmp_path, f" + scale_x_discrete(labels=c({labels}))")
    opened, _ = _round_trip(source, [_paint()])
    axis = opened["chart"]["model"]["axes"][0]
    assert axis["named_ticks"]["x"] == [
        {"value": i, "label": word} for i, word in enumerate(words, 1)
    ]
    assert axis["tick_marks"]["x_major"] and axis["gridlines"]["x_major"]
    captions_hidden = dict(gid="axes_0.xticks", prop="visible", value=False)
    assert (captions_hidden in opened["source_overrides"]) == (not any(words))
    for name in ("a", "b", "c"):
        texts = [m["text"] for m in _marks(tmp_path, name) if m["kind"] == "text"]
        assert "cat" in texts
        assert [t for t in texts if t in ("A", "B", "C", "Three")] == [
            line for word in words for line in word.split("\n") if line
        ]


@pytest.mark.parametrize(
    "x,y",
    [
        ("mm\nmm", "Time\nUnit"),
        ("Duration\n\n(hours)", "\nThermal\n(mm)"),
    ],
)
def test_axis_title_rows_can_repeat_or_be_empty(tmp_path, x, y):
    source = _script(tmp_path, f" + labs(x={json.dumps(x)},y={json.dumps(y)})")
    opened, _ = _round_trip(source, [_paint()])
    axis = opened["chart"]["model"]["axes"][0]
    assert (axis["xlabel"], axis["ylabel"]) == (x, y)


@pytest.mark.parametrize("title", ["", ' + labs(title="Readings")'])
def test_a_void_panel_can_have_no_visible_text_at_all(tmp_path, title):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(t=1:4, v=c(1, 1.01, -3, 5))
p <- ggplot(d, aes(t,v)) + geom_point(size=2.5) + theme_void(){title}
""",
    )
    _round_trip(source, [_edit(0, "color", "#553399")])
    for name in ("a", "b", "c"):
        texts = [m["text"] for m in _marks(tmp_path, name) if m["kind"] == "text"]
        assert texts == (["Readings"] if title else [])


@pytest.mark.parametrize(
    "extra,xd,yd",
    [
        ('theme(axis.ticks.length=unit(-3,"mm"))', "in", "in"),
        ('theme(axis.ticks.length.x=unit(-3,"mm"),axis.ticks.length.y=unit(7,"pt"))', "in", "out"),
        ('theme_bw() + theme(axis.ticks.length.y=unit(-3,"mm"))', "out", "in"),
        ('theme_classic() + theme(axis.ticks.length=unit(0,"mm"))', "out", "out"),
    ],
)
def test_direction_is_per_axis_and_arm_lengths_are_unsigned(tmp_path, extra, xd, yd):
    _round_trip(_script(tmp_path, " + " + extra), [_paint()])
    for name in ("a", "b", "c"):
        doc = json.loads((tmp_path / f"{name}.json").read_bytes())
        ticks = doc["chart"]["model"]["axes"][0]["tick_marks"]
        assert ticks["x_major"]["direction"] == xd
        assert ticks["y_major"]["direction"] == yd
        lengths = {e["gid"]: e["value"] for e in doc["source_overrides"] if e["prop"] == "length"}
        assert set(lengths) == {"axes_0.xticks", "axes_0.yticks"}
        assert all(length >= 0 for length in lengths.values())


@pytest.mark.parametrize("cap", ["round", "square"])
def test_zero_length_with_a_visible_tip_cannot_lose_its_ink(tmp_path, cap):
    source = _script(
        tmp_path,
        f' + theme(axis.ticks.length=unit(0,"mm"),axis.ticks=element_line(lineend="{cap}"))',
    )
    original = source.read_bytes()
    document = tmp_path / "zero.json"
    result = chartdoc.open_source(source, document)
    assert not result["ok"] and result["code"] == "r_picture_mismatch"
    assert not document.exists() and source.read_bytes() == original


@pytest.mark.parametrize("side", ["top", "bottom"])
def test_only_the_drawn_guide_supplies_the_tick_face(tmp_path, side):
    source = _script(tmp_path, f' + theme(axis.text.x.{side}=element_text(face="bold"))')
    original = source.read_bytes()
    document = tmp_path / "chart.json"
    _ok(chartdoc.open_source(source, document))
    marks = _previewed(tmp_path, document)
    drawn = [m["face"] for m in marks if m.get("text") in ("A", "B", "C")]
    assert drawn == (["bold"] * 3 if side == "bottom" else [""] * 3)
    assert source.read_bytes() == original


@pytest.mark.parametrize("name", ["classic", "bw", "minimal", "linedraw", "light", "dark"])
def test_theme_ink_survives_a_round_trip(tmp_path, name):
    _round_trip(_script(tmp_path, f" + theme_{name}()"), [_paint()])


@pytest.mark.parametrize(
    "extra",
    [
        "theme(axis.text.y=element_text(angle=-33,hjust=1,vjust=.4),"
        "axis.text.x=element_text(angle=77,hjust=0))",
        'scale_y_continuous(breaks=c(0,2,4,6),labels=c("0","Day\\nTwo","4\\nFour","Stopped"))',
        'scale_x_discrete(labels=c("Long\\none","药片\\n剂量","two"))+'
        "theme(axis.text.x=element_text(angle=50,hjust=1))",
        'scale_y_continuous(breaks=c(0,3,6),labels=c("0","Middle","Above"))+'
        "theme(axis.text.y=element_text(angle=90,hjust=.5,vjust=1))",
        "theme(axis.text.x=element_text(angle=-14.5,hjust=.15,vjust=.72,margin=margin(t=11)))",
        'scale_x_discrete(labels=c("Alpha","B","Long word"))+'
        "theme(axis.text.x=element_text(hjust=.23,margin=margin(t=8)))",
        'scale_x_discrete(labels=c("Alpha","_Beta","Long word"))+'
        "theme(axis.text.x=element_text(hjust=1.2,angle=35))",
    ],
)
def test_each_caption_uses_its_own_tick_and_line_spacing(tmp_path, extra):
    opened, _ = _round_trip(_script(tmp_path, " + " + extra), [_paint()])
    axis = opened["chart"]["model"]["axes"][0]
    assert set(axis["tick_anchors"]) == {"left", "bottom"}
    assert "tick_label_shift" not in axis and "tick_label_baseline" not in axis


def _render_tick(document):
    result = document.with_suffix(".svg")
    _ok(chartdoc.render(document, result))
    root = ET.fromstring(result.read_bytes())
    return _text(root.find(".//*[@id='axes_0.xticklabels_0']//{*}text"))


@pytest.mark.parametrize(
    "prop,value",
    [("length", 9), ("direction", "in"), ("direction", "inout"), ("fontsize", 17.6)],
)
def test_tick_edits_reanchor_the_preview_and_do_not_claim_to_save(tmp_path, prop, value):
    source = _script(tmp_path, " + theme(axis.text.x=element_text(angle=54,hjust=1,vjust=.68))")
    original = source.read_bytes()
    start, changed, undo = (tmp_path / f"{name}.json" for name in ("orig", "new", "reset"))
    _ok(chartdoc.open_source(source, start))
    owner = "axes_0.xticks"
    before = _render_tick(start)
    result = _ok(chartdoc.edit(start, [dict(object=owner, prop=prop, value=value)], changed))
    (record,) = result["records"]
    assert not record["writable"] and record["reason"]
    status = chartdoc.copy_status(result["copy"]["seq"], wait=120)
    assert status["state"] == "refused" and status["code"] == record["reason"]
    after = _render_tick(changed)
    spec = json.loads(start.read_bytes())
    tick = spec["chart"]["model"]["axes"][0]["tick_anchors"]["bottom"]
    length = next(
        o["value"] for o in spec["source_overrides"] if o["gid"] == owner and o["prop"] == "length"
    )
    down = {"length": 9 - length, "direction": -length * (0.5 if value == "inout" else 1)}.get(
        prop, 0
    )
    size = (after["size"] - before["size"]) * tick["cap_em"] * tick["align"][1]
    angle = math.radians(54)
    assert after["x"] - before["x"] == pytest.approx(size * math.sin(angle), abs=0.02)
    assert after["y"] - before["y"] == pytest.approx(down + size * math.cos(angle), abs=0.02)
    out = tmp_path / "copy.R"
    assert not chartdoc.write_copy(changed, out)["ok"] and not out.exists()
    restored = _ok(chartdoc.reset(changed, owner, undo))
    assert chartdoc.copy_status(restored["copy"]["seq"], wait=120)["state"] == "ok"
    assert _render_tick(undo) == before
    assert undo.with_suffix(".svg").read_bytes() == start.with_suffix(".svg").read_bytes()
    assert source.read_bytes() == original


def _points(tmp_path, extra, date=False):
    return _plot(
        tmp_path,
        f"""
s <- data.frame(t=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA,1.4,2.5,10))
{'s$t <- as.Date("2025-03-10") + s$t' if date else ""}
p <- ggplot(s,aes(t,v)) + geom_point(na.rm=TRUE,size=2.7,colour="#345668") +
  labs(title="Observations",x="Time",y="Amount") + theme_bw() + {extra}
""",
    )


def test_secondary_title_without_breaks_cannot_borrow_the_primary_locator(tmp_path):
    source = _points(
        tmp_path, 'scale_y_continuous(sec.axis=sec_axis(~.*2,breaks=NULL,name="Twin"))'
    )
    original = source.read_bytes()
    document = tmp_path / "title.json"
    result = chartdoc.open_source(source, document)
    assert not result["ok"] and result["code"] == "r_secondary_axis"
    assert source.read_bytes() == original and not document.exists()


@pytest.mark.parametrize("dim,side", [("x", "top"), ("y", "right")])
@pytest.mark.parametrize("paired", [False, True])
def test_moving_a_scale_keeps_its_title_and_the_grid_on_the_primary_breaks(
    tmp_path, dim, side, paired
):
    other = ',sec.axis=sec_axis(~.*2+7,name="Local",breaks=c(10,14,20))' if paired else ""
    source = _points(tmp_path, f'scale_{dim}_continuous(position="{side}"{other})')
    opened, _ = _round_trip(source, [_edit(0, "color", "#657788")])
    axes = opened["chart"]["model"]["axes"][0]
    assert axes[dim + "_axis_side"] == side
    assert "title_gap_pt" in axes["tick_anchors"][side]
    assert ("opposite_ticks" in axes) == paired
    if paired:
        secondary = axes["opposite_ticks"][dim]["major"]
        assert [item["value"] for item in secondary] == pytest.approx([1.5, 3.5, 6.5])
        assert [item["label"] for item in secondary] == ["10", "14", "20"]
        assert not {item["value"] for item in secondary}.intersection(
            item["value"] for item in axes["fixed_ticks"][dim]["major"]
        )
    for name in ("a", "b", "c"):
        marks = [mark["text"] for mark in _marks(tmp_path, name) if mark["kind"] == "text"]
        assert ("Local" in marks) == paired
        assert {"Time", "Amount"}.issubset(marks)


@pytest.mark.parametrize(
    "dim,extra",
    [
        (
            "x",
            'scale_x_date(date_breaks="3 days",date_labels="%d",'
            'sec.axis=dup_axis(name="Day",labels=function(x) format(x,"%b %d")))',
        ),
        ("y", 'scale_y_log10(sec.axis=sec_axis(~.*10,name="Percent"))'),
        (
            "y",
            'scale_y_reverse(sec.axis=sec_axis(~.*2+7,name="Reverse")) + '
            "theme(axis.text.y.right=element_text(angle=-24,hjust=0))",
        ),
        (
            "y",
            'scale_y_continuous(sec.axis=sec_axis(~.*10,name="Rate\\nunit",'
            'breaks=c(10,40,80),labels=c("10\\n开始","40","80\\n终点"))) + '
            "theme(axis.text.y.right=element_text(angle=15,hjust=.16,vjust=.83,lineheight=.92))",
        ),
        (
            "x",
            'scale_x_continuous(sec.axis=dup_axis(name="Time\\nIndex")) + '
            'scale_y_continuous(sec.axis=dup_axis(name="Value\\nppm"))',
        ),
    ],
    ids=["date", "log", "reversed", "multiple-lines", "two-scales"],
)
def test_secondary_labels_are_trained_by_r_and_attached_to_host_data(tmp_path, dim, extra):
    source = _points(tmp_path, extra, date="_date" in extra)
    opened, _ = _round_trip(source, [_edit(0, "color", "#657788")])
    axes = opened["chart"]["model"]["axes"][0]
    assert axes["opposite_ticks"][dim]["major"]
    assert "title_gap_pt" in axes["tick_anchors"]["top" if dim == "x" else "right"]
    if "log10" in extra:
        assert axes["yscale"] == "log"
        assert all(item["value"] > 0 for item in axes["opposite_ticks"]["y"]["major"])
    if "reverse" in extra:
        assert axes["invert_y"]


@pytest.mark.parametrize("hide_mark", [False, True])
def test_the_secondary_title_can_follow_an_unlabelled_arm_or_the_spine(tmp_path, hide_mark):
    mark = ",axis.ticks.y.right=element_blank()" if hide_mark else ""
    extra = 'scale_y_continuous(sec.axis=dup_axis(name="Right")) + ' + (
        f"theme(axis.text.y.right=element_blank(){mark})"
    )
    opened, _ = _round_trip(_points(tmp_path, extra), [_edit(0, "color", "#657788")])
    axes = opened["chart"]["model"]["axes"][0]
    assert axes["secondary_ticks"]["y"]["major"] == (None if hide_mark else "out")
    assert "title_gap_pt" in axes["tick_anchors"]["right"]
    for name in ("a", "b", "c"):
        words = [mark["text"] for mark in _marks(tmp_path, name) if mark["kind"] == "text"]
        assert words.count("Right") == 1


@pytest.mark.parametrize(
    "extra,dim,side,length",
    [
        (
            'scale_y_continuous(sec.axis=dup_axis()) + theme(axis.ticks.length.y=unit(-2,"pt"))',
            "y",
            "right",
            2,
        ),
        (
            'scale_x_continuous(sec.axis=dup_axis()) + theme(axis.ticks.length.x.top=unit(-6,"pt"))',
            "x",
            "top",
            6,
        ),
        (
            'scale_y_continuous(position="right", sec.axis=dup_axis()) + '
            'theme(axis.ticks.length.y.left=unit(-2,"pt"))',
            "y",
            "left",
            2,
        ),
    ],
    ids=["three-points", "long-top", "swapped"],
)
def test_paired_edges_keep_inward_marks_above_the_grid(tmp_path, extra, dim, side, length):
    source = _plot(
        tmp_path,
        f"""
d <- data.frame(x=1:3, y=c(1,2,5))
p <- ggplot(d, aes(x,y)) + geom_point() + {extra}
""",
    )
    document = tmp_path / "chart.json"
    _ok(chartdoc.open_source(source, document))
    saved = json.loads(document.read_bytes())
    axis = saved["chart"]["model"]["axes"][0]
    assert side in axis["tick_anchors"]
    assert axis["secondary_ticks"][dim]["major"] == "in"
    arm = next(
        e["value"]
        for e in saved["source_overrides"]
        if e["gid"] == f"axes_1.{dim}ticks" and e["prop"] == "length"
    )
    assert arm == pytest.approx(length * 72 / 72.27, abs=0.01)
    _check_opposite_targets(saved, dim, side)


def _check_opposite_targets(saved, dim, side):
    svg, result = chartdoc._checked(saved)
    root = ET.fromstring(svg)
    manifest = result["manifest"]
    elements = {e["gid"]: e for e in manifest["elements"]}
    targets = manifest["svg_targets"]
    axis = elements["axes_1"]
    assert axis["role"] == "axes" and axis["spines"][side]["ticks"]
    group = f"axes_1.{dim}ticks"
    assert elements[group]["role"] == "ticks"
    labels = saved["chart"]["model"]["axes"][0]["opposite_ticks"][dim]["major"]
    ids = [f"axes_1.{dim}ticklabels_{i}" for i in range(len(labels))]
    assert targets[group] == {"style": ids, "transform": ids}
    for gid, label in zip(ids, labels, strict=True):
        assert elements[gid]["role"] == "ticklabel"
        assert targets[gid] == {"style": [gid], "transform": [gid]}
        (text,) = root.findall(f".//*[@id='{gid}']//{{*}}text")
        assert _text(text)["text"] == elements[gid]["text_block"]["text"] == label["label"]

    # Marker origins lie on the selected spine, inside its own narrow hit area.
    _, _, width, height = map(float, root.get("viewBox").split())
    x, y, w, h = axis["bbox"]
    origins = [
        (float(node.get("x")) / width, float(node.get("y")) / height)
        for node in root.findall(".//{*}use")
        if _edge(node, None) == "#333333"
    ]
    across = 1 if dim == "x" else 0
    picked = [p[across] for p in origins if x <= p[0] <= x + w and y <= p[1] <= y + h]
    at = axis["spines"][side]["from"][across]
    assert picked == pytest.approx([at] * len(labels), abs=1e-5)


def test_paired_edges_keep_rotated_words_over_the_panel(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(x=1:3, y=1:3)
p <- ggplot(d, aes(x,y)) + geom_point() +
  scale_y_continuous(sec.axis=dup_axis(breaks=1:3, labels=c("Series A", "Series B", "Series C"))) +
  theme(axis.text.y.right=element_text(angle=18, hjust=.8, margin=margin(l=-26)))
""",
    )
    document = tmp_path / "chart.json"
    _ok(chartdoc.open_source(source, document))
    marks = _previewed(tmp_path, document)
    words = [m for m in marks if m.get("text", "").startswith("Series ")]
    assert [word["text"] for word in words] == ["Series A", "Series B", "Series C"]
    assert [word["angle"] for word in words] == pytest.approx([18] * 3)
    grid = [m for m in marks if m["kind"] == "stroke" and m["paint"] == "#FFFFFF"]
    assert all(any(chartdoc_r._overlap(word, line) for line in grid) for word in words)


def _corner_points(tmp_path, *, clip="on", line=""):
    return _plot(
        tmp_path,
        f"""
d <- data.frame(x=1:3, y=1:3)
p <- ggplot(d, aes(x,y)) + geom_point(colour="#913572", size=2.5) +
  scale_x_continuous(sec.axis=dup_axis()) +
  scale_y_continuous(sec.axis=dup_axis()) +
  coord_cartesian(expand=FALSE, clip="{clip}") +
  theme(axis.ticks.length=unit(-6,"pt"),
        axis.ticks.x.bottom=element_line(colour="#d33128",linewidth=.65),
        axis.ticks.x.top=element_line(colour="#159856",linewidth=.65),
        axis.ticks.y.left=element_line(colour="#25369d",linewidth=.65),
        axis.ticks.y.right=element_line(colour="#e6820f",linewidth=.65),
        {line}panel.border=element_rect(colour="#0397a1",fill=NA,linewidth=.8))
""",
    )


def test_paired_edges_paint_once_above_corner_points_and_border(tmp_path):
    opened, _ = _round_trip(_corner_points(tmp_path), [_edit(0, "color", "#007790")])
    axis = opened["chart"]["model"]["axes"][0]
    labels = [item["label"] for item in axis["fixed_ticks"]["x"]["major"]]
    assert len(labels) == 5

    def words(prefix):
        return [(f"{prefix}ticklabels_{i}", word) for i, word in enumerate(labels)]

    colors = ["#159856", "#25369D", "#E6820F", "#D33128"]
    top, left, right, bottom = ([c] * len(labels) for c in colors)
    expected = (
        top
        + words("axes_1.x")
        + words("axes_0.y")
        + left
        + right
        + words("axes_2.y")
        + bottom
        + words("axes_0.x")
    )
    for page in ("a", "b", "c"):
        # Count raw occurrences before the picture check merges covered strokes.
        painted = []
        for node in ET.parse(tmp_path / f"{page}.svg").iter():
            if node.tag.endswith("}use") and (color := _edge(node, None)) in colors:
                painted.append(color)
            if "ticklabels_" in node.get("id", ""):
                (text,) = node.findall(".//{*}text")
                painted.append((node.get("id"), _text(text)["text"]))
        assert painted == expected


@pytest.mark.parametrize(
    "line", ["", 'axis.line.y.right=element_line(colour="#9815b1",linewidth=1.1),']
)
def test_unclipped_corner_with_an_overlapping_frame_is_still_refused(tmp_path, line):
    source = _corner_points(tmp_path, clip="off", line=line)
    original = source.read_bytes()
    document = tmp_path / "chart.json"
    result = chartdoc.open_source(source, document)
    assert not result["ok"] and result["code"] == "r_picture_mismatch"
    assert not document.exists() and source.read_bytes() == original
