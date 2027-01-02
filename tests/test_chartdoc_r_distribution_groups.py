"""The fitted summaries, live key, standalone R copy and reopened key agree."""

import json
from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc
from tavotto.rchart import svg
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_distributions import _brush, _continue
from tests.test_chartdoc_r_lines import _edit, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_GROUPS = """
d <- data.frame(level=rep(c("cold","warm","cool"),c(15,14,6)),
  arm=c(rep(c("A","B"),7),"B",rep(c("B","A"),7),rep("A",6)),
  v=c(-3,-3,1:5,1,1,1,2,2,2,2,NA,-3,-3,-2,-2,-2,-1,0,1,1:5,9,0,1,2,3,4,5))
"""
_BOX = 'geom_boxplot(width=.71,alpha=.5,staplewidth=.6,colour="#1D3256")'
_VIOLIN = "geom_violin(alpha=.4)"
_JITTER = (
    "geom_point(aes(colour=arm),position=position_jitterdodge(seed=125,jitter.width=.45),size=2.3)"
)
_TEAL = "#229966"


def _groups(tmp_path, geom, *, points=False, horizontal=False, flip=False):
    xy = "v,level" if horizontal else "level,v"
    layers = [geom, "theme_bw()", 'theme(legend.position="bottom")']
    if points:
        layers.append(_JITTER)
    if flip:
        layers.append("coord_flip()")
    return _plot(tmp_path, _GROUPS + f"p <- ggplot(d, aes({xy},fill=arm)) + " + " + ".join(layers))


def _entry(document):
    return document["chart"]["binding"]["legend"][0]["entries"][0]


def _sample(svg_bytes, index=0):
    page = ET.fromstring(svg_bytes)
    paths = page.iterfind(f".//*[@id='grid_legend_0.sample_{index}']//{svg._SVG}path")
    (box,) = [p for p in paths if svg._box(p)]
    return svg._fill(box, "NONE"), float(svg._style(box, "stroke-width") or 1)


def _assert_selection(path):
    document = json.loads(path.read_bytes())
    ids = {entry["series_id"]: set(entry["legend_svg_ids"]) for entry in chartdoc.objects(path)}
    slots = []
    for sample in document["chart"]["binding"]["legend"][0]["entries"]:
        first = ids[sample["series"]]
        assert first and all(ids[sid] == first for sid in sample["members"])
        assert all(first.isdisjoint(others) for others in slots)
        slots.append(first)
    assert len(slots) == 2


def test_boxplot_significance_bracket_keeps_the_box_line_and_text_separate(tmp_path):
    source = _plot(
        tmp_path,
        """
d <- data.frame(site=rep(c("N","S"), each=12),
    v=c(-5,-.3,-.2,0,.2,.2,.3,.4,.5,.5,.6,2,-3,-.1,.3,.3,.4,.4,.4,.5,.7,.9,1.2,NA))
p <- ggplot(d,aes(site,v,fill=site)) +
    geom_boxplot(outlier.shape=17,na.rm=TRUE) +
    annotate("segment",x=c(1,1,2),xend=c(1,2,2),
             y=c(2.4,2.65,2.65),yend=c(2.65,2.65,2.4),colour="#404175",linewidth=.6) +
    annotate("text",x=1.5,y=2.95,label="p < .01",colour="#404175",size=4) +
    theme_bw()
""",
    )
    changes = [
        _brush(0, "edgecolor", "#B25836"),
        _edit(0, "color", "#38631B"),
        dict(object="fig.texts_0", prop="text", value="p < .05"),
    ]
    _round_trip(source, changes, measure_labels=True)
    for name in ("a", "b", "c"):
        path = tmp_path / f"{name}.json"
        _assert_selection(path)
        if name != "a":
            values = chartdoc.values(json.loads(path.read_bytes()))
            for change in changes:
                value = values[change["object"]][change["prop"]]
                if change["prop"] in {"edgecolor", "color"}:
                    value = value.upper()
                assert value == change["value"]


def test_region_sample_follows_each_shared_property_and_reverts_to_the_original(tmp_path):
    source = _groups(tmp_path, _BOX)
    # Change every fill but only one width. The two properties are independent.
    edits = [_brush(i, "facecolor", _TEAL) for i in (0, 2, 3)]
    edits.append(_brush(2, "linewidth", 2.6))
    opened, _ = _round_trip(source, edits)
    entry = _entry(opened)
    assert entry["members"] == ["g1", "g3", "g4"]
    fallback = entry["sample_style"]
    assert fallback["facecolor"] != _TEAL
    for path in ("b.svg", "c.svg"):
        color, width = _sample((tmp_path / path).read_bytes())
        assert color == _TEAL and width == pytest.approx(fallback["linewidth"], abs=0.01)
    # The last common colour is never the fallback.
    edited, reopened = _continue(
        tmp_path / "b.json", "partial", [_brush(0, "facecolor", "#DD6038")]
    )
    for path in edited, reopened:
        assert _sample(path.with_suffix(".svg").read_bytes())[0] == fallback["facecolor"]
    _assert_selection(reopened)


def test_one_violin_then_the_rest_after_reopening_the_copy(tmp_path):
    source = _groups(tmp_path, _VIOLIN)
    opened, _ = _round_trip(source, [_brush(0, "facecolor", _TEAL)])
    entry = _entry(opened)
    assert _sample((tmp_path / "c.svg").read_bytes())[0] == entry["sample_style"]["facecolor"]
    assert _entry(json.loads((tmp_path / "c.json").read_bytes())) == entry
    edits = [_brush(i, "facecolor", _TEAL) for i in (2, 3)]
    for path in _continue(tmp_path / "c.json", "shared", edits):
        assert _sample(path.with_suffix(".svg").read_bytes())[0] == _TEAL
    _assert_selection(tmp_path / "c.json")


def test_hiding_the_last_member_keeps_the_key_empty_and_restorable(tmp_path):
    source = _groups(tmp_path, _BOX)
    opened, _ = _round_trip(source, [_brush(i, "visible", False) for i in (0, 2, 3)])
    first = _entry(opened)
    assert first["members"] == ["g1", "g3", "g4"]
    for stem in ("b", "c"):
        page = (tmp_path / f"{stem}.svg").read_bytes()
        assert _sample(page)[0] == "NONE"
        assert _sample(page, 1)[0] != "NONE"
        _assert_selection(tmp_path / f"{stem}.json")
    _, restored = _continue(tmp_path / "c.json", "visible", [_brush(2, "visible", True)])
    page = restored.with_suffix(".svg").read_bytes()
    assert _sample(page)[0] == first["sample_style"]["facecolor"]
    _assert_selection(restored)


@pytest.mark.parametrize("flip", [False, True])
def test_horizontal_boxes_and_interleaved_dodged_points_share_complete_keys(tmp_path, flip):
    source = _groups(tmp_path, _BOX, points=True, horizontal=not flip, flip=flip)
    opened, _ = _round_trip(
        source, [_brush(1, "edgecolor", "#335988"), _edit(1, "color", "#825B2A")]
    )
    key = _entry(opened)
    assert key["overlay"] == ["l2_g1"]
    assert key.get("box_orientation") == ("vertical" if flip else None)
    items = opened["chart"]["model"]["series"]
    assert all(s["quartile_box"]["orientation"] == "horizontal" for s in items[:5])
    assert all("point_offsets" in s and "row_order" in s for s in items[5:])
    _assert_selection(tmp_path / "a.json")
    _assert_selection(tmp_path / "b.json")


@pytest.mark.parametrize(
    "mapping, layers, edit",
    [
        ("fill=level", "geom_boxplot()", "facecolor"),
        ("fill=level", "geom_violin()", "facecolor"),
        ("colour=level", "geom_boxplot()", "edgecolor"),
        ("fill=arm", 'geom_boxplot(position=position_dodge2(preserve="single"))', "facecolor"),
        ("fill=level", 'geom_boxplot()+theme(legend.position="bottom")', "facecolor"),
        ("fill=level", 'geom_boxplot()+theme(legend.position="none")', "facecolor"),
        ("fill=level", 'geom_boxplot()+scale_fill_discrete(guide="none")', "facecolor"),
        ("fill=level", "geom_boxplot()+geom_jitter(shape=21,na.rm=TRUE)", "facecolor"),
        ("colour=level", "geom_boxplot()+geom_jitter(shape=21,na.rm=TRUE)", "edgecolor"),
    ],
)
def test_solid_distributions_keep_source_keys_across_repainting(tmp_path, mapping, layers, edit):
    source = _plot(
        tmp_path,
        "set.seed(1223)\n" + _GROUPS + f"p <- ggplot(d,aes(level,v,{mapping})) + " + layers,
    )
    edits = [_brush(1, edit, _TEAL)]
    jitter = "geom_jitter" in layers
    if jitter:
        edits.append(_edit(0, "color", "#843317"))
    _round_trip(source, edits)
    for name in ("a.json", "b.json", "c.json"):
        path = tmp_path / name
        document = json.loads(path.read_bytes())
        keys = document["chart"]["binding"].get("legend", [])
        objects = chartdoc.objects(path)
        boxes = {
            o["series_id"]: set(o.get("legend_svg_ids", ()))
            for o in objects
            if o["id"].startswith("axes_0.fill_")
        }
        if '"none"' in layers:
            assert not keys and not any(boxes.values())
            continue
        assert len(keys) == 1
        claimed = set()
        for entry in keys[0]["entries"]:
            linked = entry["members"]
            assert entry["series"] == linked[0]
            sample = boxes[linked[0]]
            assert sample and all(boxes[sid] == sample for sid in linked)
            assert claimed.isdisjoint(sample)
            claimed.update(sample)
            if jitter:
                assert entry["overlay"] == [f"l2_g{int(linked[0][1:])}"]
        assert {sid for entry in keys[0]["entries"] for sid in entry["members"]} == set(boxes)


@pytest.mark.parametrize("flip", [False, True])
def test_dashed_boxes_and_interleaved_dodged_points_share_complete_keys(tmp_path, flip):
    source = _groups(tmp_path, _BOX, points=True, horizontal=not flip, flip=flip)
    opened, _ = _round_trip(source, [_brush(1, "linestyle", ":"), _edit(1, "color", "#825B2A")])
    key = _entry(opened)
    assert key["overlay"] == ["l2_g1"]
    assert key.get("box_orientation") == ("vertical" if flip else None)
    items = opened["chart"]["model"]["series"]
    assert all(s["quartile_box"]["orientation"] == "horizontal" for s in items[:5])
    assert all("point_offsets" in s and "row_order" in s for s in items[5:])
    _assert_selection(tmp_path / "a.json")
    _assert_selection(tmp_path / "b.json")


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_whiskers_keep_their_staples_and_asymmetric_outliers(tmp_path, horizontal, reverse):
    axes, dim = ("score,k", "x") if horizontal else ("k,score", "y")
    extra = f" + scale_{dim}_reverse()" if reverse else ""
    source = _plot(
        tmp_path,
        """
d <- data.frame(k="A",score=c(-20,-5,-2,-1,0,1,2,3,4,5,6,9,32))
"""
        + f"p <- ggplot(d,aes({axes})) + "
        + 'geom_boxplot(staplewidth=.6,linetype="dashed",outlier.colour="#C67D00")'
        + extra,
    )
    opened, _ = _round_trip(source, [_brush(0, "linewidth", 2), _brush(0, "edgecolor", "#234A85")])
    model = opened["chart"]["model"]
    box = model["series"][0]
    values = model["dataset"]["columns"]
    assert values[box["y"]] == [-5, -1, 2, 5, 9]
    outliers = box["quartile_box"]["outliers"]
    assert outliers["color"] == "#C67D00"
    assert sorted(values[outliers["column"]]) == [-20, 32]
    assert model["axes"][0]["invert_" + dim] is reverse
