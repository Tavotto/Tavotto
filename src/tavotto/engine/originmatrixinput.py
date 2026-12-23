"""Resolve direct worksheet-to-matrix conversions when saving edited cells."""

from . import opju, originmatrix, originoperation, originstrings


def _worksheet(raw, records, args):
    sheet = args.findtext("iw")
    columns = [
        rec
        for rec in records.values()
        if rec.labels and f"[{rec.labels.book}]{rec.labels.sheet}" == sheet
    ]
    if (
        not columns
        or any(
            rec.labels.column_index is None
            or rec.labels.header_start is None
            or rec.labels.sheet_header_end is None
            for rec in columns
        )
        or len({rec.labels.sheet_header_start for rec in columns}) != 1
        or sum(rec.rows for rec in columns) > opju.MAX_JSON_NODES
    ):
        raise opju.OriginFormatError("Unresolved source worksheet of the converted matrix")
    columns.sort(key=lambda rec: rec.labels.column_index)
    if [rec.labels.column_index for rec in columns] != list(range(len(columns))):
        raise opju.OriginFormatError("Incomplete worksheet-to-matrix source range")
    trim = args.findtext("trim") == "1"
    numeric = []
    for rec in columns:
        cells = opju._column(
            raw,
            rec,
            opju.MAX_JSON_NODES,
            strings=lambda rec=rec: originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES).strings,
        )
        numbers = [None if isinstance(v, str) else originmatrix.matrix_value(v) for v in cells]
        if trim and all(v is None for v in numbers):
            continue
        if any(isinstance(v, str) for v in cells):
            raise opju.OriginFormatError("Mixed text and numeric matrix input column")
        numeric.append((rec, numbers))
    start = columns[0].labels.sheet_header_end
    stop = min(rec.labels.header_start for rec in columns)
    formulas = {name for name, _ in opju.worksheet_annotations(raw, start, stop)}
    return numeric, formulas


def source_edits(raw, target, original, edited):
    """Yield changed input cells only after replaying the stored conversion against the grid."""
    operations = [
        (root, args)
        for root in originoperation.worksheets(raw)
        for args in root.findall("xfGetN")
        if (root.findtext("xfName") == "w2m" or args.get("XFunctionName") == "w2m")
        and (root.findtext("Operation/AutoUpdate"), args.findtext("AutoUpdate")) != ("0", "0")
    ]
    if not operations:
        return
    records = opju.read_graphs(raw)[2]
    book = next((name for name, rec in records.items() if rec == target), None)
    if book is None:
        raise opju.OriginFormatError("Unresolved converted matrix identity")
    # A bare output book refers to its sole matrix object. Explicit sheet
    # ranges or auto-generated names need an object link to identify that target.
    base = book.split("@", 1)[0].casefold()
    matches = []
    for root, args in operations:
        output = (args.findtext("om") or "").casefold()
        if output == base + ">":
            matches.append((root, args))
        elif not output or output.startswith(("<", "[" + base + "]", base + ">")):
            raise opju.OriginFormatError("Unresolved worksheet-to-matrix output range")
    if not matches:
        return
    if len(matches) != 1 or "@" in book or any(name.startswith(book + "@") for name in records):
        raise opju.OriginFormatError("Ambiguous worksheet-to-matrix output")
    root, args = matches[0]
    mode = root.findtext("Operation/AutoUpdate")
    if (
        root.findtext("xfName") != args.get("XFunctionName")
        or mode not in ("1", "2")
        or args.findtext("AutoUpdate") != mode
    ):
        raise opju.OriginFormatError("Unresolved worksheet-to-matrix recalculation mode")
    if args.findtext("xy") != "2" or args.findtext("trim") not in ("0", "1"):
        raise opju.OriginFormatError("Unresolved worksheet-to-matrix coordinate mapping")
    if sum(other.findtext("iw") == args.findtext("iw") for _, other in operations) != 1:
        raise opju.OriginFormatError("Multiple matrix outputs depend on the edited worksheet")
    columns, formulas = _worksheet(raw, records, args)
    if len(columns) != len(original[0]) or len({len(data) for _, data in columns}) != 1:
        raise opju.OriginFormatError("Worksheet-to-matrix input dimensions differ")
    trim = args.findtext("trim") == "1"
    rows = [
        i
        for i, row in enumerate(zip(*(data for _, data in columns), strict=True))
        if not trim or any(v is not None for v in row)
    ]
    if len(rows) != len(original):
        raise opju.OriginFormatError("Worksheet-to-matrix row count differs")
    if trim and (
        any(all(v is None for v in row) for row in edited)
        or any(all(v is None for v in col) for col in zip(*edited, strict=True))
    ):
        raise opju.OriginFormatError("The conversion would trim an edited row or column")
    for col, (rec, data) in enumerate(columns):
        for r, source_row in enumerate(rows):
            if data[source_row] != original[r][col]:
                raise opju.OriginFormatError(
                    "The converted matrix differs from its source worksheet"
                )
            if original[r][col] != edited[r][col]:
                if rec.labels.short.encode() in formulas:
                    raise opju.OriginFormatError(
                        "Converted matrix input depends on a worksheet formula"
                    )
                yield rec, source_row, edited[r][col]
