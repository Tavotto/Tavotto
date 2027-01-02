"""Labels in the panel must follow the data through reflow and independent R replay."""

from xml.etree import ElementTree as ET

import pytest

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _redrawn_labels, _round_trip


def _plot(folder, extra):
    source = folder / "labels.R"
    source.write_text(
        """library(ggplot2)
d <- data.frame(visit=c("A","B","C","D"), n=c(3,5,2,4), note=c("A","A",NA,"A"))
p <- ggplot(d, aes(visit,n)) + geom_col(fill="#136D73", width=.7) +
    scale_y_continuous(limits=c(0,7)) + """
        + extra
        + "\nprint(p)\n",
        encoding="utf-8",
    )
    return source


def _clip(path, color):
    root = ET.fromstring(path.read_bytes())
    parents = {child: parent for parent in root.iter() for child in parent}
    (label,) = [t for t in root.findall(".//{*}text") if color in t.get("style", "").lower()]
    while label is not None:
        if ref := label.get("clip-path"):
            rect = root.find(f".//*[@id='{ref[5:-1]}']/{{*}}rect")
            assert rect is not None
            return tuple(float(rect.get(k)) for k in ("x", "y", "width", "height"))
        label = parents.get(label)
    return None


def test_duplicate_labels_use_the_built_row_even_after_missing_values(tmp_path):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=note),vjust=-.3,colour="#253446",na.rm=TRUE) + '
        'ggtitle("First") + theme(plot.title=element_text(size=10))',
    )
    opened, records = _round_trip(
        source,
        [
            dict(object="fig.texts_0", prop="text", value="First\nSecond"),
            dict(object="fig.texts_0", prop="fontsize", value=20),
            dict(object="fig.texts_3", prop="color", value="#84357C"),
            dict(object="fig.texts_2", prop="text", value='乙_"5"%'),
        ],
        r"""
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(identical(rows$label, c("A",'乙_"5"%',NA,"A")),
          identical(rows$colour, c(rep("#253446",3),"#84357C")))
""",
    )
    title, *labels = opened["chart"]["model"]["texts"]
    assert "band" in title
    assert [t["data_anchor"]["x"] for t in labels] == [1, 2, 4]
    assert [r["locators"][0]["row"] for r in records[-2:]] == [4, 2]


def test_same_text_on_two_layers_is_edited_in_only_one_of_them(tmp_path):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=n),vjust=-.5,size=10,size.unit="pt") + '
        'geom_text(aes(y=n/2,label=n),size=3.1,colour="white",hjust=1.3)',
    )
    _, records = _round_trip(
        source,
        [
            dict(object="fig.texts_5", prop="fontsize", value=14),
            dict(object="fig.texts_7", prop="text", value="4.00"),
            dict(object="fig.texts_0", prop="color", value="#3068BF"),
            dict(object="axes_0.barseries_0.bar_2", prop="facecolor", value="#3D4261"),
        ],
        """
data <- ggplot_build(printed[[1]])$data
stopifnot(grDevices::dev.cur()==1L, !file.exists("Rplots.pdf"))
stopifnot(all(data[[2]]$size == 10), abs(data[[3]]$size[2] * .pt - 14) < 1e-5,
          all(data[[3]]$size[-2] == 3.1), data[[2]]$colour[1] == "#3068BF",
          all(data[[3]]$colour == "white"), data[[3]]$label[4] == "4.00")
""",
    )
    assert [r["layer"] for r in records] == [3, 3, 2, 1]


def test_labels_follow_flipped_bars_after_title_reflow(tmp_path):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=visit),hjust=1.2,colour="white",size=3) + '
        'coord_flip() + labs(title="Counts")',
    )
    opened, _ = _round_trip(
        source,
        [
            dict(object="fig.texts_0", prop="text", value="Counts\nby visit"),
            dict(object="fig.texts_2", prop="text", value="B-02"),
        ],
    )
    labels = opened["chart"]["model"]["texts"][1:]
    assert [t["data_anchor"]["x"] for t in labels] == [3, 5, 2, 4]
    assert [t["data_anchor"]["y"] for t in labels] == [1, 2, 3, 4]


@pytest.mark.parametrize("clip", ["on", "off"])
def test_bar_label_in_title_cell(tmp_path, clip):
    # The top label and title say the same thing and occupy the same title band.
    source = _plot(
        tmp_path,
        'geom_text(aes(y=n+2,label=n),vjust=-2.3,colour="#243757") + '
        f'coord_cartesian(clip="{clip}") + ggtitle("5")',
    )
    opened, records = _round_trip(
        source,
        [
            dict(object="fig.texts_0", prop="text", value="Total"),
            dict(object="fig.texts_2", prop="color", value="#915B22"),
        ],
        """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(printed[[1]]$labels$title == "Total", rows$label[2] == 5,
          identical(rows$colour, c("#243757","#915B22","#243757","#243757")))
""",
    )
    title, _, top, *_ = opened["chart"]["model"]["texts"]
    assert title["text"] == top["text"] == "5" and "band" in title
    assert top["data_anchor"] == dict(axes="panel", x=2, y=7)
    assert "clip_to_axes" not in title
    if clip == "on":
        assert top["clip_to_axes"] is True
        _check_clips(tmp_path, "#915b22")
    else:
        assert "clip_to_axes" not in top
        assert _clip(tmp_path / "b.svg", "#915b22") is None
        assert _clip(tmp_path / "redrawn.svg", "#915b22") == (0, 0, 360, 288)
    assert records[0]["locators"] == [dict(title="title")]
    assert records[1]["layer"] == 2 and records[1]["locators"][0]["row"] == 2


def _check_clips(folder, color):
    expected = _clip(folder / "redrawn.svg", color)
    assert expected is not None and expected[0] > 0 and expected[1] > 0
    for filename in ("b.svg", "c.svg"):
        assert _clip(folder / filename, color) == pytest.approx(expected, abs=0.5)


@pytest.mark.parametrize(
    "extra",
    [
        "geom_text(aes(label=n),vjust=-9)",
        'geom_text(aes(y=0,label="gyp"),vjust=-.1) + coord_cartesian(expand=FALSE)',
        "geom_text(aes(y=n+2,label=n),vjust=-.6)",
    ],
    ids=["upper", "descenders", "slightly-cut"],
)
def test_clipped_labels_survive_enlargement(tmp_path, extra):
    source = _plot(tmp_path, extra)
    opened, _ = _round_trip(
        source,
        [
            dict(object="fig.texts_1", prop="fontsize", value=18),
            dict(object="fig.texts_1", prop="color", value="#BD4715"),
        ],
        """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(abs(rows$size[2] * .pt - 18) < 1e-5, rows$colour[2] == "#BD4715")
""",
    )
    assert all(t["clip_to_axes"] for t in opened["chart"]["model"]["texts"])
    _check_clips(tmp_path, "#bd4715")


@pytest.mark.parametrize("flip", [False, True])
def test_move_and_enlarge_a_label_after_reflow(tmp_path, flip):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=visit),vjust="inward",hjust="inward") + ggtitle("Week")'
        + (" + coord_flip()" if flip else ""),
    )
    point = [2.3, 7.2]
    opened, records = _round_trip(
        source,
        [
            dict(object="fig.texts_0", prop="text", value="By\nweek"),
            dict(object="fig.texts_1", prop="pos_data", value=point[::-1] if flip else point),
            dict(object="fig.texts_1", prop="fontsize", value=19),
            dict(object="fig.texts_1", prop="color", value="#BD4715"),
        ],
        """
data <- ggplot_build(printed[[1]])$data
stopifnot(all(data[[1]]$x == 1:4), all(data[[1]]$y == c(3,5,2,4)),
          all(data[[2]]$x == c(2.3,2,3,4)), all(data[[2]]$y == c(7.2,5,2,4)))
""",
    )
    assert records[1]["writable"] and records[1]["locators"][0]["row"] == 1
    original = opened["chart"]["model"]["axes"][0]["rect"]
    assert _clip(tmp_path / "b.svg", "#bd4715")[1] > original[1]
    _check_clips(tmp_path, "#bd4715")


def test_angled_label_at_the_lower_edge_stays_clipped_after_dragging(tmp_path):
    source = _plot(
        tmp_path,
        'geom_text(aes(y=0,label=paste0("Height ",visit)), angle=-35, vjust=.3) + '
        "coord_cartesian(expand=FALSE)",
    )
    opened, _ = _round_trip(
        source,
        [
            dict(object="fig.texts_1", prop="pos_data", value=[2.35, 0.08]),
            dict(object="fig.texts_1", prop="fontsize", value=16),
            dict(object="fig.texts_1", prop="rotation", value=90),
            dict(object="fig.texts_1", prop="color", value="#BD4715"),
        ],
        """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(all(rows$angle == c(-35,90,-35,-35)),
          abs(rows$size[2] * .pt - 16) < 1e-5, rows$x[2] == 2.35, rows$y[2] == .08)
""",
        measure_labels=True,
    )
    mark = opened["chart"]["model"]["texts"][1]
    assert mark["clip_to_axes"] and mark["rotation_mode"] == "anchor"
    _check_clips(tmp_path, "#bd4715")
    # The independent metrics must still expose a moved or unclipped label.
    reference = _redrawn_labels(tmp_path, (tmp_path / "redrawn.svg").read_text(encoding="utf-8"))
    for fault in (None, "shift", "clip"):
        root = ET.parse(tmp_path / "b.svg").getroot()
        parent = {child: p for p in root.iter() for child in p}
        (label,) = [t for t in root.findall(".//{*}text") if t.text == "Height B"]
        if fault == "shift":
            label.set("y", str(float(label.get("y")) + 1.25))
            label.set("transform", f"rotate(-90 {label.get('x')} {label.get('y')})")
        elif fault == "clip":
            del parent[label].attrib["clip-path"]
        assert chartdoc_r.picture_differs(reference, ET.tostring(root)) == (fault is not None)


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ("geom_text(aes(label=n),parse=TRUE)", "r_formula_text"),
        ("geom_text(aes(label=n),check_overlap=TRUE)", "r_label_layout"),
        ('geom_text(aes(label=n),position="jitter")', "r_label_layout"),
    ],
)
def test_unsupported_labels_leave_no_document(tmp_path, extra, code):
    source = _plot(tmp_path, extra)
    original = source.read_bytes()
    output = tmp_path / "labels.json"
    result = chartdoc.open_source(source, output)
    assert not result["ok"] and result["code"] == code
    assert source.read_bytes() == original and not output.exists()


def test_unsupported_label_edit_is_reported_separately_from_the_bar(tmp_path):
    source = _plot(tmp_path, "geom_text(aes(label=n))")
    raw = source.read_bytes()
    opened, edited, copy = (tmp_path / f for f in ("a.json", "b.json", "copy.R"))
    _ok(chartdoc.open_source(source, opened))
    result = _ok(
        chartdoc.edit(
            opened,
            [
                dict(object="fig.texts_1", prop="text", value="a\nb"),
                dict(object="axes_0.barseries_0.bar_1", prop="facecolor", value="#AC5830"),
            ],
            edited,
        )
    )
    text, bar = result["records"]
    assert not text["writable"] and text["reason"] == "r_label_write_unsupported"
    assert bar["writable"]
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "refused"
    assert not chartdoc.write_copy(edited, copy)["ok"]
    assert source.read_bytes() == raw and not copy.exists()


@pytest.mark.parametrize(
    ("bars", "labels", "before"),
    [
        ("position_dodge(.8)", "position_dodge(.8)", [2.2, 3]),
        ("position_stack()", "position_stack(vjust=.5)", [2, 1.5]),
    ],
    ids=["dodge", "stack"],
)
def test_drag_one_adjusted_label_without_repositioning_the_others(tmp_path, bars, labels, before):
    source = tmp_path / "adjusted.R"
    plot = f"""ggplot(d, aes(site,n,group=farm)) +
    geom_col(aes(fill=farm), position={bars}, width=.8) +
    geom_text(aes(label=tag), position={labels}) +
    scale_y_continuous(limits=c(0,10))"""
    source.write_text(
        f"""library(ggplot2)
d <- data.frame(site=rep(c("A","B","C"),each=2), farm=rep(c("I","II"),3),
                n=c(3,1,5,3,6,3), tag=rep("Count",6))
p <- {plot}
print(p)
""",
        encoding="utf-8",
    )
    target = [2.37, 7.45]
    _, (record,) = _round_trip(
        source,
        [dict(object="fig.texts_3", prop="pos_data", value=target)],
        f"""
d <- printed[[1]]$data
reference <- ggplot_build({plot})$data
actual <- ggplot_build(printed[[1]])$data
reference[[2]]$x[4] <- 2.37
reference[[2]]$y[4] <- 7.45
stopifnot(identical(actual[[1]],reference[[1]]), identical(actual[[2]],reference[[2]]))
""",
    )
    assert record["writable"] and record["locators"][0]["row"] == 4
    assert record["before"] == pytest.approx(before)
    assert record["after"] == target


def test_same_label_keeps_its_anchor_in_both_edit_orders(tmp_path):
    changes = [
        dict(object="fig.texts_1", prop="rotation", value=-41),
        dict(object="fig.texts_1", prop="fontsize", value=18),
        dict(object="fig.texts_1", prop="pos_data", value=[2.55, 4.25]),
        dict(object="fig.texts_1", prop="text", value="Longer"),
    ]
    for name, edits in [("forward", changes), ("reverse", changes[::-1])]:
        directory = tmp_path / name
        directory.mkdir()
        source = _plot(
            directory,
            "geom_text(aes(label=note), angle=33, hjust=1.2, vjust=-.45, "
            'size=11, size.unit="pt", na.rm=TRUE)',
        )
        _, records = _round_trip(
            source,
            edits,
            """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(identical(rows$label,c("A","Longer",NA,"A")),
          all(rows$angle == c(33,-41,33,33)), all(rows$size == c(11,18,11,11)),
          all(rows$x == c(1,2.55,3,4)), all(rows$y == c(3,4.25,2,4)))
""",
        )
        assert [r["prop"] for r in records] == [e["prop"] for e in edits]
        assert all(r["locators"][0]["row"] == 2 for r in records)
    for file in ("b.svg", "redrawn.svg", "c.svg"):
        assert (tmp_path / "forward" / file).read_bytes() == (
            tmp_path / "reverse" / file
        ).read_bytes()


def test_recolouring_a_rotated_label_preserves_the_exact_position(tmp_path):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=visit), angle=-32, hjust=1.25, vjust=.7, colour="#234165")',
    )
    opened, _ = _round_trip(
        source,
        [dict(object="fig.texts_1", prop="color", value="#AB4E21")],
        """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(all(rows$angle == -32), all(rows$hjust == 1.25), all(rows$vjust == .7),
          all(rows$x == 1:4), all(rows$y == c(3,5,2,4)),
          identical(rows$colour, c("#234165","#AB4E21","#234165","#234165")))
""",
    )
    reopened = chartdoc._read(tmp_path / "c.json")
    texts = list(opened["chart"]["model"]["texts"])
    texts[1] = dict(texts[1], color="#AB4E21")
    assert reopened["chart"]["model"]["texts"] == texts
    assert reopened["source_overrides"] == opened["source_overrides"]


@pytest.mark.parametrize(("initial", "angle", "flip"), [(33, -20, False), (-20, 90, True)])
def test_rotate_and_move_one_label_after_a_missing_row(tmp_path, initial, angle, flip):
    source = _plot(
        tmp_path,
        f"geom_text(aes(label=note), angle={initial}, vjust=-.35, na.rm=TRUE, "
        'size=10, size.unit="pt", ' + ('hjust="inward") + coord_flip()' if flip else "hjust=1.25)"),
    )
    target = [5.5, 1.25] if flip else [1.25, 5.5]
    edits = [
        dict(object="fig.texts_2", prop="rotation", value=angle),
        dict(object="fig.texts_2", prop="pos_data", value=target),
    ]
    opened, records = _round_trip(
        source,
        list(reversed(edits)) if flip else edits,
        f"""
data <- ggplot_build(printed[[1]])$data
stopifnot(all(data[[1]]$x == 1:4), all(data[[1]]$y == c(3,5,2,4)),
          all(data[[2]]$x == c(1,2,3,1.25)), all(data[[2]]$y == c(3,5,2,5.5)),
          all(data[[2]]$angle == c(rep({initial},3),{angle})),
          all(data[[2]]$size == 10), identical(data[[2]]$label, c("A","A",NA,"A")))
""",
    )
    assert all(r["writable"] and r["locators"][0]["row"] == 4 for r in records)
    rotation = next(r for r in records if r["prop"] == "rotation")
    assert (rotation["before"], rotation["after"]) == (initial, angle)
    original = opened["chart"]["model"]["texts"][2]
    assert original["rotation_mode"] == "anchor"
    assert abs(original["x"]) + abs(original["y"]) > 1


@pytest.mark.parametrize("flip", [False, True])
def test_moving_a_label_across_the_centre_preserves_inward_alignment(tmp_path, flip):
    source = _plot(
        tmp_path,
        'geom_text(aes(label=visit), hjust="inward", vjust="inward")'
        + (" + coord_flip()" if flip else ""),
    )
    target = [5.5, 3.25] if flip else [3.25, 5.5]
    _, (record,) = _round_trip(
        source,
        [dict(object="fig.texts_0", prop="pos_data", value=target)],
        """
data <- ggplot_build(printed[[1]])$data
stopifnot(all(data[[1]]$x == 1:4), all(data[[1]]$y == c(3,5,2,4)),
          all(data[[2]]$x == c(3.25,2,3,4)), all(data[[2]]$y == c(5.5,5,2,4)),
          data[[2]]$hjust[1] == 0, data[[2]]$vjust[1] == 0)
""",
    )
    assert record["writable"] and record["locators"][0]["row"] == 1
    assert record["before"] == ([3, 1] if flip else [1, 3])
    assert record["after"] == target


@pytest.mark.parametrize("fault", ["missing", "moved"])
def test_wrong_label_clip_never_reaches_the_copy(tmp_path, monkeypatch, fault):
    # No other mark touches the boundary. The bars stay clear of the edges.
    source = _plot(
        tmp_path,
        "geom_text(aes(label=visit)) + theme_minimal() + theme(panel.grid=element_blank())",
    )
    original = source.read_bytes()
    opened, edited, copy = (tmp_path / f for f in ("a.json", "b.json", "bad.R"))
    _ok(chartdoc.open_source(source, opened))
    change = dict(object="fig.texts_2", prop="color", value="#BD4715")
    result = _ok(chartdoc.edit(opened, [change], edited))
    assert chartdoc.copy_status(result["copy"]["seq"], wait=120)["state"] == "ok"
    if fault == "missing":
        check = chartdoc._check_copy

        def without_clip(document, adapter, copied, home):
            lines = copied.read_text(encoding="utf-8").splitlines()
            at = max(i for i, line in enumerate(lines) if line == "print(p)")
            lines.insert(at, 'p <- p + ggplot2::coord_cartesian(clip="off")')
            copied.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return check(document, adapter, copied, home)

        monkeypatch.setattr(chartdoc, "_check_copy", without_clip)
    else:
        run = chartdoc_r._run

        def shifted(script, work, home="", **options):
            facts = run(script, work, home, **options)
            if home:
                # Move the panel clip on the copy's real SVG, leaving the declared
                # layout and every anchor, character and colour untouched.
                path = work / "source.svg"
                xml = ET.parse(path)
                group = next(
                    g
                    for g in xml.findall(".//{*}g")
                    if any("#BD4715" in t.get("style", "") for t in g.findall("{*}text"))
                )
                ref = group.get("clip-path")
                rect = xml.find(f".//*[@id='{ref[5:-1]}']/{{*}}rect")
                rect.set("y", str(float(rect.get("y")) + 1.25))
                xml.write(path, encoding="utf-8")
            return facts

        monkeypatch.setattr(chartdoc_r, "_run", shifted)

    failure = chartdoc.write_copy(edited, copy)
    assert not failure["ok"] and not copy.exists()
    assert source.read_bytes() == original
    if fault == "missing":
        assert failure["code"] == "r_copy_differs" and failure["params"] == {"fields": []}
    else:
        assert failure["code"] == "r_copy_not_reopenable"
        assert failure["params"] == {"why": "r_picture_mismatch"}
