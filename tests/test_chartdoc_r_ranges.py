"""R interval layers keep their endpoints, line caps, order and independent pens."""

import pytest

from tavotto import chartdoc
from tavotto.engine import chartmodel
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_bars import _GROUP, _paint, _plot
from tests.test_chartdoc_r_multilayer import _round_trip

_LINE = "axes_0.lines_0"
_BOX = "axes_0.barseries_1"
_DATA = 'arm=c("p","q","r"),v=c(4,-2,3)'
_PLOT = "aes(arm,v)) + geom_col() + "
_ENDS = "aes(ymin=v-.35,ymax=v+.42)"


@pytest.mark.parametrize(
    "geom,segments",
    [
        (f'geom_linerange({_ENDS},lineend="square",alpha=.6)', 3),
        (f"geom_errorbar({_ENDS},width=.21)", 9),
        (f"geom_errorbar({_ENDS},width=.15) + coord_flip()", 9),
    ],
    ids=["linerange", "errorbar", "flipped"],
)
def test_intervals_and_their_caps_stay_separate_when_repainted(tmp_path, geom, segments):
    source = _plot(tmp_path, _DATA, _PLOT + geom)
    opened, records = _round_trip(
        source,
        [dict(object=_LINE, prop="color", value="#AD2874")],
        'stopifnot(all(ggplot_build(printed[[1]])$data[[2]]$colour=="#AD2874"))',
    )
    assert records[0]["layer"] == 2
    model = opened["chart"]["model"]
    bar, line = model["series"]
    assert bar["kind"] == "bar" and line["kind"] == "line"
    assert line["interval"]["center"].startswith("position_")
    columns = model["dataset"]["columns"]
    observed = {key: columns[name] for key, name in line["interval"].items()}
    assert observed["center"] == [1, 2, 3]
    assert observed["low"] == pytest.approx([3.65, -2.35, 2.65])
    assert observed["high"] == pytest.approx([4.42, -1.58, 3.42])
    assert ("cap" in observed) == (segments == 9)
    if "cap" in observed:
        assert observed["cap"] == pytest.approx([0.15 if "coord_flip" in geom else 0.21] * 3)
    assert all(model["column_metadata"][name]["result"] for name in line["interval"].values())
    assert len(chartmodel.series_coordinates(line, columns)[0]) == 3 * segments - 1


def test_dodged_errorbars_follow_the_computed_centres(tmp_path):
    source = _plot(
        tmp_path,
        'x=rep(letters[1:2],2),v=c(1,3,2,4),g=rep(c("A","B"),each=2)',
        'aes(x,v,fill=g)) + geom_col(position="dodge") + '
        f"geom_errorbar({_ENDS},position=position_dodge(.9),width=.2)",
    )
    opened, _ = _round_trip(
        source, [_paint(_GROUP + ".bar_0"), dict(object=_LINE, prop="linewidth", value=1.8)]
    )
    model = opened["chart"]["model"]
    first, second, line = model["series"]
    columns = model["dataset"]["columns"]
    assert columns[line["x"]] == pytest.approx(columns[first["x"]] + columns[second["x"]])


def test_interval_dash_changes_keep_ggplot_pen_lengths(tmp_path):
    source = _plot(
        tmp_path, _DATA, _PLOT + f'geom_linerange({_ENDS},linetype="dashed",linewidth=1)'
    )
    _round_trip(
        source,
        [dict(object=_LINE, prop="linestyle", value=":")],
        'stopifnot(all(ggplot_build(printed[[1]])$data[[2]]$linetype=="13"))',
    )


def test_crossbar_box_and_middle_pen_are_independent(tmp_path):
    source = _plot(
        tmp_path,
        _DATA,
        _PLOT + f'geom_crossbar({_ENDS},width=.35,fill="white",middle.linewidth=1.4)',
    )
    opened, records = _round_trip(
        source,
        [
            dict(object=_BOX, prop="edgecolor", value="#4183A1"),
            dict(object=_LINE, prop="color", value="#B0348F"),
        ],
        """gp <- ggplot_build(printed[[1]])$plot$layers[[2]]$computed_geom_params
stopifnot(gp$box_gp$colour=="#4183A1", gp$middle_gp$colour=="#B0348F")""",
    )
    assert [s["kind"] for s in opened["chart"]["model"]["series"]] == ["bar", "bar", "line"]
    middle = opened["chart"]["model"]["series"][-1]
    assert middle["orientation"] == "horizontal" and "cap" not in middle["interval"]
    box = opened["chart"]["model"]["series"][1]
    columns = opened["chart"]["model"]["dataset"]["columns"]
    assert columns[box["width_column"]] == pytest.approx([0.35] * 3)
    assert columns[middle["interval"]["center"]] == [4, -2, 3]
    assert [r["layer"] for r in records] == [2, 2]


@pytest.mark.parametrize(
    "geom,part",
    [
        (f"geom_linerange({_ENDS},linewidth=c(1,.4,.6))", "linewidth"),
        (f"geom_crossbar({_ENDS},width=0)", "width"),
        ("geom_linerange(aes(ymin=v+1,ymax=v-1))", "bounds"),
    ],
)
def test_interval_style_refusal_preserves_the_source(tmp_path, geom, part):
    folder = tmp_path / "original"
    folder.mkdir()
    source = _plot(folder, _DATA, _PLOT + geom)
    original = source.read_bytes()
    result = chartdoc.open_source(source, folder / "document.json")
    assert not result["ok"] and result["code"] == "r_interval_style"
    assert result["params"] == {"part": part}
    assert source.read_bytes() == original and list(folder.iterdir()) == [source]


def test_labels_must_follow_all_interval_layers(tmp_path):
    before = tmp_path / "under"
    before.mkdir()
    text = 'geom_text(aes(y=v/2,label=n),size=3,colour="white")'
    interval = f'geom_errorbar({_ENDS},width=.21,lineend="square")'
    data = _DATA + ",n=11:13"
    source = _plot(before, data, _PLOT + text + " + " + interval)
    original = source.read_bytes()
    result = chartdoc.open_source(source, before / "document.json")
    assert not result["ok"] and result["code"] == "r_layer_count" and not result["params"]
    assert source.read_bytes() == original and list(before.iterdir()) == [source]
    # The same geometries in paint order must survive a real edit and redraw.
    reordered = _plot(tmp_path, data, _PLOT + interval + " + " + text)
    _, records = _round_trip(reordered, [dict(object="fig.texts_0", prop="text", value="X")])
    assert records[0]["layer"] == 3


def test_unsupported_interval_edit_is_reported_before_saving(tmp_path):
    source = _plot(tmp_path, _DATA, _PLOT + f"geom_linerange({_ENDS})")
    original = source.read_bytes()
    opened, edited = tmp_path / "a.json", tmp_path / "b.json"
    _ok(chartdoc.open_source(source, opened))
    result = _ok(chartdoc.edit(opened, [dict(object=_LINE, prop="visible", value=False)], edited))
    (record,) = result["records"]
    assert not record["writable"] and record["reason"] == "r_write_interval_style"
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    copy = tmp_path / "bad.R"
    assert not chartdoc.write_copy(edited, copy)["ok"]
    assert not copy.exists() and source.read_bytes() == original
