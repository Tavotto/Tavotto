"""Native report lookup and per-column string ownership, exercised without Origin."""

from __future__ import annotations

import struct
from dataclasses import replace

import pytest

from tavotto.engine import opju, originreports, originstrings, originwrite

_uvar = originwrite._varbytes
_sparse = originwrite._literal_runs


def _compressed(payload):
    # A literal-only LZ4 block; use the same extent fields as an OPJU property.
    n = len(payload) - 15
    return b"\xf0" + bytes([255]) * (n // 255) + bytes([n % 255]) + payload


def _report(owner, *, sheet=None, value=None, version=5, calculation=None, kind=-75, layout=None):
    header = bytearray(40)
    header[:16] = struct.pack("<4I", 32, 32, owner, 0x20BE if version == 5 else 0xBE)
    header[16:20] = struct.pack("<i", kind)
    if sheet is not None:
        header.extend(bytes(124))
        offset, revision = layout or ((73, 4) if version == 4 else (77, 5))
        header[offset : offset + 8] = bytes.fromhex("2711111100000100")
        struct.pack_into("<II", header, offset + 12, 4, sheet)
        struct.pack_into(
            "<IHHI19s", header, offset + 44, 0x11111133, revision, 1, 19, b"COKOGrid_MainRange\0"
        )
    else:
        if calculation is None:
            calculation = f'<Stats><C1><Score Label="Score" DataID="1">{value}</Score></C1></Stats>'
        xml = f"<OriginStorage><Calculation>{calculation}</Calculation></OriginStorage>\0".encode()
        struct.pack_into("<I", header, 36, len(xml))
        header += xml
    if version == 4:
        return bytes.fromhex("01208001208005") + header[8:13] + _sparse(header[13:]) + b"\0"
    return bytes.fromhex("01208001208009") + header[8:17] + _sparse(header[17:]) + b"\0"


def _graph_table(name):
    h = bytearray(105)
    h[2] = 35
    struct.pack_into("<4h", h, 3, 10, 20, 90, 60)
    struct.pack_into("<dd", h, 19, 0.4, 0.1)
    h[70 : 70 + len(name)] = name.encode()
    style = (
        bytes.fromhex("b23cef9037111111030001000604061000")
        + _uvar(0xCCAA55)
        + bytes.fromhex("007effffff07000000")
    )
    packet = _compressed(style)
    return (
        b"\x0a\x80"
        + _uvar(len(_sparse(h)))
        + _sparse(h)
        + b"\0\x80\1\0\x81"
        + _uvar(len(style))
        + _uvar(len(packet))
        + packet
    )


def _column(buf, book, sheet, column, index, refs):
    header = _sparse(bytes(74) + struct.pack("<H", 30 + index))
    start = len(buf)
    buf += header
    label = opju.WorksheetHeader(book, sheet, column, len(buf), len(buf), 99, index, start)
    strings = bytearray()
    body = bytearray([4, len(refs)])
    for ref in refs:
        body += b"\1\0" + _uvar(len(strings) + 1)
        strings += ref.encode() + b"\0"
    body += b"\xce\xfa"
    a = b = 0
    for i in range(0, len(body), 4):
        a = (a + int.from_bytes(body[i : i + 4], "little")) & 0xFFFFFFFF
        b = (b + a) & 0xFFFFFFFF
    rec = opju.ColumnRecord(
        len(buf), len(buf) + len(body), len(refs), len(refs), 10, 1, False, (a, b), label
    )
    buf += body
    pool = (
        struct.pack("<6I", 0x11111177, 0x10002, 4, len(refs) - 1, len(strings), len(refs))
        + strings
        + bytes(4)
    )
    payload = _compressed(pool)
    name = b"_MSER_STRINGS_PSET"
    props = (
        bytes([1, len(name) * 2 - 1])
        + name
        + b"\5\1"
        + _uvar(4 + len(payload))
        + b"\0"
        + struct.pack("<I", len(pool))
        + payload
        + b"\0"
    )
    buf += _uvar(len(props)) + props + b"\n"
    return rec


def test_mixed_column_private_system_members_and_row_metadata():
    buf = bytearray()
    labels = [f"Region {row}" for row in range(15)]
    rec = _column(buf, "Book1", "Sheet1", "A", 0, labels)
    length, p = opju.varint(buf, rec.end)
    # SYSTEM from OriginLab's HeatmapGroup. The zero in the byte array is data.
    system = bytes.fromhex("0b 53595354454d 0300 8e0201 b20206 01 00 000000")
    for prefix in (system, system.replace(b"\x06\x01\0", b"\x06\x03\0\0\0")):
        packet = buf[p : p + 1] + prefix + buf[p + 1 : p + length]
        raw = buf[: rec.end] + _uvar(len(packet)) + packet + b"\n"
        pool = originstrings.read(raw, rec, limit=15)
        assert opju._column(raw, rec, 15, strings=pool.strings) == labels
        with pytest.raises(opju.OriginFormatError, match="string pool extent"):
            originstrings.read(raw, rec, limit=14)
    # A bad array extent cannot be recovered by searching for a later pool name.
    damaged = bytes(raw).replace(b"\xb2\x02\x06\x03", b"\xb2\x02\x06\x7f")
    with pytest.raises(opju.OriginFormatError):
        originstrings.read(damaged, rec, limit=15)


def test_linked_table_joins_storage_by_sheet_uid_and_each_column_owns_its_text_pool():
    # Storage, reports and columns are deliberately in different orders.
    graph = _graph_table("Results")
    buf = bytearray(graph)
    columns = {}
    for i, (col, suffix) in enumerate((("values", "C1.Score"), ("labels", "Score.row_label"))):
        columns[col] = _column(
            buf,
            "Results",
            "Sheet1",
            col,
            1 - i,
            ["cell://[Stats]" + sheet + "!Stats." + suffix for sheet in ("RunB", "RunA")],
        )
    for sheet, uid in (("RunA", 501), ("RunB", 509)):
        template = columns["values"]
        columns[sheet] = replace(
            template, labels=replace(template.labels, book="Stats", sheet=sheet, sheet_uid=uid)
        )
    buf += (
        _report(81, value=".125")
        + _report(76, sheet=509)
        + _report(76, value=".875")
        + _report(81, sheet=501)
    )
    tables, incomplete = originreports.read_tables(bytes(buf), 0, len(graph), columns)
    assert not incomplete
    (table,) = tables
    assert list(table.columns) == ["labels", "values"]
    assert table.columns == {"labels": ["Score", "Score"], "values": [0.875, 0.125]}
    assert (table.anchor, table.size, table.widths, table.facecolor) == (
        (0.4, 0.1),
        (80, 40),
        [30, 31],
        "#55AACC",
    )

    gid = "axes_0.tables_0"
    owner = "table:results"
    rect = [20, 10, 100, 80]
    fields = {
        (owner, "visible"): (table.header, 40, "object_visible"),
        (owner, "pos_frac"): (table.header, (200, 160, rect, 40), "table_anchor"),
    }
    scaffold = {"gid_roles": {gid: owner}, "roles": {owner: {"primary_gid": gid}}}
    moved = originwrite.prepare(
        bytes(buf),
        fields,
        scaffold,
        [],
        [
            {"gid": gid, "prop": "visible", "value": False},
            {"gid": gid, "prop": "pos_frac", "value": [0.4, 0.6]},
        ],
    )
    (edited,), incomplete = originreports.read_tables(moved, 0, len(graph), columns)
    assert not incomplete and not edited.visible and edited.columns == table.columns
    assert edited.anchor == pytest.approx(((80 - 20) / 100, (96 - 40 - 10) / 80))
    assert bytes(buf)[len(graph) :] == moved[len(graph) :]

    ambiguous = bytes(buf) + _report(76, value=".375")
    assert originreports.read_tables(ambiguous, 0, len(graph), columns) == ([], True)
    # A conflicting unrelated sheet cannot shadow the two displayed results.
    unrelated = bytes(buf) + _report(15, sheet=777) + _report(15, value="nan") * 2
    assert originreports.read_tables(unrelated, 0, len(graph), columns) == (tables, False)
    corrupt = bytearray(buf)
    corrupt[columns["values"].start + 4] += 1
    assert originreports.read_tables(bytes(corrupt), 0, len(graph), columns) == ([], True)


@pytest.mark.parametrize("version,layout", [(4, None), (5, None), (5, (73, 4)), (5, (73, 5))])
def test_saved_fit_parameter_uses_its_own_error_and_caption(version, layout):
    graph = _graph_table("Fit")
    buf = bytearray(graph)
    path = "cell://[Book]Run!Parameters."
    labels = _column(buf, "Fit", "Sheet1", "A", 0, ["Plot", "Slope", "Intercept"])
    values = _column(
        buf,
        "Fit",
        "Sheet1",
        "B",
        1,
        [path + "Slope.row_label", path + "Slope.Value+Error", "unused"],
    )
    columns = {
        "A": labels,
        "B": replace(values, used=2),
        "ref": replace(
            labels, labels=replace(labels.labels, book="Book", sheet="Run", sheet_uid=301)
        ),
    }
    buf += _report(17, sheet=301, version=version, layout=layout)
    xml = (
        '<Parameters><Slope Label="?$OP:F=1" EscTransl="Sample B">'
        '<Value DataID="5">-0.175</Value><Error DataID="6">0.012</Error>'
        "</Slope></Parameters>"
    )

    def read(text=xml, storage=version, **options):
        raw = bytes(buf) + _report(17, calculation=text, version=storage)
        return originreports.read_tables(raw, 0, len(graph), columns, **options)

    (table,), incomplete = read()
    assert not incomplete
    assert table.columns == {
        "A": ["Plot", "Slope", "Intercept"],
        "B": ["Sample B", "-0.175 ± 0.012", ""],
    }
    (precise,), incomplete = read(xml.replace("-0.175", "-117.3651286").replace("0.012", "1e-10"))
    assert not incomplete and precise.columns["B"][1] == "-117.36513 ± 1E-10"
    (fine,), incomplete = read(
        xml.replace("-0.175", "-0.018677807497131205").replace("0.012", "8.0102561543018546E-4")
    )
    assert not incomplete and fine.columns["B"][1] == "-0.01868 ± 8.01026E-4"
    (old,), incomplete = read(xml.replace("0.012", "8.0102561543018546E-4"), archived_labels=True)
    assert not incomplete and old.columns["B"][1] == "-0.175 ± 0.0008"
    # A fixed fit parameter has a value but no estimated standard error.
    fixed = xml.replace("0.012", str(opju.MISSING_DOUBLE))
    (missing,), incomplete = read(fixed)
    assert not incomplete and missing.columns["B"][1] == "-0.175 ± --"
    assert read(xml.replace("-0.175", str(opju.MISSING_DOUBLE))) == ([], True)
    assert read(storage=9 - version) == ([], True)
    for invalid in ((74, 5), (73, 6), (77, 4)):
        raw = _report(17, sheet=301, version=version, layout=invalid) + _report(
            17, calculation=xml, version=version
        )
        assert not originreports._report_trees(raw, {301})
    for bad in (
        xml.replace("EscTransl", "Unknown"),
        xml.replace("0.012", "-1"),
        xml.replace("0.012", "1e800"),
        xml.replace("Error", "Wrong"),
    ):
        assert read(bad) == ([], True)


def test_fit_table_pairs_the_parameter_subheader_and_shared_column_caption():
    graph = _graph_table("Fit")
    buf = bytearray(graph)
    path = "cell://[Book]Run!Parameters."
    a = _column(buf, "Fit", "Sheet1", "A", 0, ["", path + "a.row_label", path + "b.row_label"])
    b = _column(buf, "Fit", "Sheet1", "B", 1, ["", path + "a.row_label2", path + "b.row_label2"])
    c = _column(
        buf, "Fit", "Sheet1", "C", 2, [path + "Error.col_label", path + "a.Error", path + "b.Error"]
    )
    columns = {
        "A": a,
        "B": b,
        "C": c,
        "ref": replace(a, labels=replace(a.labels, book="Book", sheet="Run", sheet_uid=301)),
    }
    buf += _report(17, sheet=301, kind=-11)
    xml = (
        '<Parameters><a Label="?$OP:F=1" EscTransl="Fit" SubHeader0="A">'
        '<Error Label="Standard Error" DataID="7">0.41</Error></a>'
        '<b Label="Fit" SubHeader0="B"><Error Label="Standard Error" DataID="8">0.06</Error></b></Parameters>'
    )

    def read(text=xml, kind=-11):
        raw = bytes(buf) + _report(17, calculation=text, kind=kind)
        return originreports.read_tables(raw, 0, len(graph), columns)

    (table,), incomplete = read()
    assert not incomplete
    assert table.columns == {
        "A": ["", "Fit", "Fit"],
        "B": ["", "A", "B"],
        "C": ["Standard Error", 0.41, 0.06],
    }
    (missing,), incomplete = read(xml.replace("0.41", str(opju.MISSING_DOUBLE)))
    assert not incomplete and missing.columns["C"][1] == "--"
    assert read(kind=-75) == ([], True)
    assert read(xml.replace("SubHeader0", "Unknown", 1)) == ([], True)
    assert read(xml.replace("Standard Error", "Different", 1)) == ([], True)


def test_numeric_statistics_keep_five_decimal_places_in_the_displayed_table():
    from matplotlib.figure import Figure

    from tavotto.engine.svgchart import _page_table

    data = {"score": [1.53160881, 0.00476001, 0.0, 1e-10, 0.000999999, 0.001, 99999.999, 1e6, 1e7]}

    def labels(**options):
        table = _page_table(
            Figure().subplots(),
            dict(
                rect=[0, 0, 1, 1],
                widths=[1],
                columns=["score"],
                facecolor="white",
                id="fit",
                **options,
            ),
            data,
            (0, 0, 1, 1),
            400,
            120,
        )
        return [table[r, 0].get_text().get_text() for r in range(len(data["score"]))]

    # Existing SVG bundles must reproduce their original artwork on reopen.
    assert labels()[3:] == ["1e-10", "0.001", "0.001", "1e+05", "1e+06", "1e+07"]
    assert labels(number_format="decimal5") == [
        "1.53161",
        "0.00476",
        "0",
        "1E-10",
        "9.99999E-4",
        "0.001",
        "99999.999",
        "1000000",
        "1E7",
    ]


def test_display_widths_and_merged_results_follow_the_embedded_layout():
    # Nonuniform worksheet column sizes are independent of the graph's
    # saved sizes. One equation spans two columns, the peak values do not.
    columns = {"A": ["Equation", "A"], "B": ["x+y", "2"], "C": ["", "3"]}

    def packet(
        corners=(1, 2, 1, 3, 0, 1), sizes=(3, 7500, 2, 9000, 1, 6400), header=(0, 0), rows=(1, 2000)
    ):
        fields = [2, *corners, 1 + len(rows) // 2, 0, header[0], *rows, 4, 0, header[1], *sizes]
        return bytes.fromhex("010bffffffff0f0104ffffffff0f0000010001") + b"".join(
            _uvar(v) for v in fields
        )

    def read(style, cells=columns):
        return originreports._report_layout(style, cells, [67, 0, 0])

    assert read(packet()) == ([6400, 9000, 7500], [0])
    assert read(packet(header=(2800, 6000))) == read(packet())
    assert read(packet(rows=(2, 1800))) == read(packet())
    for bad in (
        b"",
        packet()[:-1],
        packet(rows=(3, 1000)),
        packet(rows=(2, 0)),
        packet(rows=(2, 2000, 2, 1000)),
        packet(rows=(2, 2000, 1, 1000)),
        packet() + packet(),
        packet(corners=(1, 2, 2, 3, 0, 1)),
        packet(sizes=(3, 7500, 3, 9000, 1, 6400)),
        packet(sizes=(3, 7500, 2, 9000, 1, 0)),
    ):
        with pytest.raises(opju.OriginFormatError):
            read(bad)
    with pytest.raises(opju.OriginFormatError, match="span"):
        read(packet(), {**columns, "C": ["also linked", "3"]})


def test_merged_table_rectangles_cover_only_their_blank_neighbours():
    from matplotlib.figure import Figure

    from tavotto.engine.svgchart import _page_table

    fig = Figure()
    axes = fig.subplots()
    data = {"name": ["Model", "Plot"], "a": ["Sample model", "First"], "b": ["", "Second"]}
    table = _page_table(
        axes,
        dict(
            rect=[0.1, 0.1, 0.8, 0.45],
            widths=[2, 3, 4],
            columns=list(data),
            facecolor="white",
            id="fit",
            merged_rows=[0],
        ),
        data,
        (0, 0, 1, 1),
        400,
        120,
    )
    for dpi in (72, 144):
        fig.set_dpi(dpi)
        fig.draw_without_rendering()
        joined = table[0, 1].get_window_extent()
        a, b = [table[1, i].get_window_extent() for i in (1, 2)]
        assert (joined.x0, joined.x1) == pytest.approx((a.x0, b.x1))
        assert not table[0, 2].get_visible() and table[1, 2].get_visible()
        assert table[0, 1].get_text().get_position()[0] == pytest.approx((a.x0 + b.x1) / 2)


def test_rebinding_a_curve_keeps_report_text_numbers_and_merged_blanks():
    from support.origin_http import worksheet_tsv
    from tavotto.engine import chartbind

    columns = {
        "x": [1, 2, 3, 4],
        "y": [3, 2, 1, 0],
        "label": ["Peak", "Center", "R2"],
        "p1": ["01", "0.59 ± 0.03", 0.998],
        "p2": ["02", "0.88 ± 0.012", ""],
    }
    model = dict(
        axes=[{}],
        series=[dict(id="s", kind="line", x="x", y="y")],
        tables=[dict(columns=["label", "p1", "p2"], merged_rows=[2])],
        dataset=dict(columns=columns),
    )
    updated = {**columns, "y": [3, 2, 5, 0]}
    assert chartbind._edited_columns(model, worksheet_tsv(updated, pad=True)) == updated
