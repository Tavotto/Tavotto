"""Map cells of a worksheet-to-XYZ conversion back to the input matrix."""

import re

from . import opju, origincategories, originoperation, originstrings


def _address(header):
    return f"[{header.book}]{header.sheet}!{header.short}"


def _reference(node, dim):
    value = node.findtext(dim, "")
    match = re.fullmatch(r'([^"]+)(?:"[^"]*")?', value)
    return match[1] if match else ""


def _input_columns(raw, args, target, records):
    sheet = args.findtext("iw")
    if (
        not sheet
        or args.findtext("irng") != sheet
        or args.findtext("range") not in ("0", "1", "Entire Worksheet")
        or any(
            args.findtext(key) != value
            for key, value in (
                ("format", "1"),
                ("ylabel", "2"),
                ("param", "L"),
                ("xcol", "1"),
                ("trim", "0"),
            )
        )
    ):
        raise opju.OriginFormatError("Unresolved worksheet-to-XYZ input range or traversal")
    source = []
    output = {}
    for record in records:
        header = record.labels
        if header is None:
            continue
        if f"[{header.book}]{header.sheet}" == sheet:
            source.append(record)
        if (header.book, header.sheet) == (target.labels.book, target.labels.sheet):
            address = _address(header)
            if address in output:
                raise opju.OriginFormatError("Ambiguous XYZ worksheet column identity")
            output[address] = record
    bindings = args.findall("oz/Range1")
    if len(bindings) != 1 or any(len(bindings[0].findall(dim)) != 1 for dim in "XYZ"):
        raise opju.OriginFormatError("Ambiguous worksheet-to-XYZ output ranges")
    coords = [output.get(_reference(bindings[0], dim)) for dim in "XYZ"]
    if None in coords or len(set(coords)) != 3 or coords[2] != target or target in source:
        raise opju.OriginFormatError("Unresolved worksheet-to-XYZ output columns")
    if len(source) < 2 or any(record.labels.column_index is None for record in source):
        raise opju.OriginFormatError("Unresolved worksheet-to-XYZ matrix columns")
    source.sort(key=lambda rec: rec.labels.column_index)
    if [r.labels.column_index for r in source] != list(range(len(source))):
        raise opju.OriginFormatError("Incomplete worksheet-to-XYZ input matrix")
    return source, coords


def _mapped_cells(raw, source, coords, changes):
    rows = source[0].used
    x, y, z = coords
    if (
        not rows
        or any(r.used != rows for r in source)
        or any(r.used != rows * (len(source) - 1) for r in coords)
    ):
        raise opju.OriginFormatError("Worksheet-to-XYZ matrix and plotted extents differ")
    if sum(r.rows for r in (*source, *coords)) > opju.MAX_JSON_NODES:
        raise opju.OriginFormatError("Worksheet-to-XYZ mapping exceeds the worksheet cell budget")

    def numbers(rec):
        return opju._column(raw, rec, opju.MAX_JSON_NODES)

    first = source[0]
    labels = opju._column(
        raw,
        first,
        opju.MAX_JSON_NODES,
        strings=lambda: originstrings.read(raw, first, limit=opju.MAX_JSON_NODES).strings,
    )
    xvalues, yvalues = (origincategories.read(raw, rec, opju.MAX_JSON_NODES)[0] for rec in (x, y))
    weights = numbers(z)
    values = {}
    for index, new in changes.items():
        if not 0 <= index < z.used:
            raise opju.OriginFormatError("Edited XYZ cell exceeds its converted range")
        col, row = divmod(index, rows)
        record = source[col + 1]
        if col not in values:
            values[col] = opju.worksheet_labels(raw, record.labels)[1], numbers(record)
        name, data = values[col]
        if xvalues[index] != labels[row] or yvalues[index] != name:
            raise opju.OriginFormatError(
                "XYZ coordinates differ from the matrix row or column label"
            )
        if data[row] == new:
            continue
        if data[row] != weights[index]:
            raise opju.OriginFormatError("The XYZ weight differs from its original matrix cell")
        yield record, row, new


def source_edits(raw, edits):
    """Use the declared Z range, input sheet and conversion order to resolve changed weights."""
    targets = {_address(rec.labels): rec for rec in edits if rec.labels is not None}
    matched = {}
    for root in originoperation.worksheets(raw):
        for args in root.findall("xfGetN"):
            for output in args.findall("oz/Range1"):
                target = targets.get(_reference(output, "Z"))
                if target is None:
                    continue
                if (
                    target in matched
                    or root.tag != "OriginStorage"
                    or root.findtext("xfName") != "w2xyz"
                    or args.get("XFunctionName") != "w2xyz"
                ):
                    raise opju.OriginFormatError("Ambiguous source operation for the bubble weight")
                matched[target] = args
    if matched:
        records = opju.read_graphs(raw)[2].values()
        for target, args in matched.items():
            source, coords = _input_columns(raw, args, target, records)
            yield from _mapped_cells(raw, source, coords, edits[target])
