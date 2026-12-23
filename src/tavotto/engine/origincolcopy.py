"""Map edits of explicitly ranged Origin column copies to their input worksheet."""

import math
import re
from collections import Counter

from . import opju, origincategories, originoperation, originstrings

_COLUMN = r'([A-Za-z][A-Za-z0-9_]*)(?:"([^"]*)")?'
_RANGE = re.compile(r"\[([^\[\]]+)\]([^!]+)!" + _COLUMN + "(?::" + _COLUMN + ")?")


def _columns(raw, records, match):
    book, sheet, first, first_label, last, last_label = match.groups()
    columns = [r for r in records if r.labels and (r.labels.book, r.labels.sheet) == (book, sheet)]
    if (
        not columns
        or len({r.labels.sheet_uid for r in columns}) != 1
        or any(
            r.labels.column_index is None
            or r.labels.sheet_uid is None
            or r.labels.header_start is None
            or r.labels.sheet_header_end is None
            for r in columns
        )
    ):
        raise opju.OriginFormatError("Unresolved copied worksheet")
    columns.sort(key=lambda r: r.labels.column_index)
    by_name = {r.labels.short: r for r in columns}
    if len(by_name) != len(columns) or first not in by_name or (last or first) not in by_name:
        raise opju.OriginFormatError("Unresolved copied worksheet columns")
    for name, label in ((first, first_label), (last, last_label)):
        if label is not None and opju.worksheet_labels(raw, by_name[name].labels)[1] != label:
            raise opju.OriginFormatError("Column copy range refers to a different worksheet label")
    lo, hi = (by_name[name].labels.column_index for name in (first, last or first))
    selected = [r for r in columns if lo <= r.labels.column_index <= hi]
    if not selected or [r.labels.column_index for r in selected] != list(range(lo, hi + 1)):
        raise opju.OriginFormatError("Incomplete copied worksheet range")
    return selected


def _cells(raw, record):
    if record.text_table:
        native, levels = origincategories._read(raw, record, opju.MAX_JSON_NODES)
        return native[0][: record.used], levels
    values = opju._column(
        raw,
        record,
        opju.MAX_JSON_NODES,
        strings=lambda: originstrings.read(raw, record, limit=opju.MAX_JSON_NODES).strings,
    )
    return values, None


def _source_rows(raw, records, args, inputs, outputs, updates):
    if (
        len(inputs) != len(outputs)
        or set(inputs).intersection(outputs)
        or len({r.used for r in inputs + outputs}) != 1
        or sum(r.rows for r in inputs + outputs) > opju.MAX_JSON_NODES
        or any(a.text_table != b.text_table for a, b in zip(inputs, outputs, strict=True))
    ):
        raise opju.OriginFormatError("Column copy input and output ranges differ")
    source = [_cells(raw, r) for r in inputs]
    target = [_cells(raw, r)[0] for r in outputs]
    rows = list(range(inputs[0].used))
    mode = args.findtext("sort")
    if mode in ("1", "2"):
        ref = _RANGE.fullmatch(args.findtext("ref") or "")
        keys = _columns(raw, records, ref) if ref else []
        if len(keys) != 1 or keys[0] not in inputs:
            raise opju.OriginFormatError("Unresolved column copy sort key")
        index = inputs.index(keys[0])
        values, levels = source[index]
        if levels is None:
            if any(type(v) not in (int, float) or opju.is_missing(v) for v in values):
                raise opju.OriginFormatError("Unresolved worksheet sort order")
            ranks = values
        else:
            order = {name: i for i, name in enumerate(levels)}
            if not all(v in order for v in values):
                raise opju.OriginFormatError("Unresolved category sort order")
            ranks = [order[v] for v in values]
        rows.sort(key=ranks.__getitem__, reverse=mode == "2")
        if edits := updates.get(outputs[index]):
            changed = values[:]
            for row, value in edits.items():
                changed[rows[row]] = value
            if levels is not None:
                order = {
                    v: i
                    for i, v in enumerate(origincategories.edited_order(levels, values, changed))
                }
                new_ranks = [order[v] for v in changed]
            elif all(type(v) in (int, float) and math.isfinite(v) for v in changed):
                new_ranks = changed
            else:
                raise opju.OriginFormatError("Unknown edited sort key")
            if sorted(range(len(rows)), key=new_ranks.__getitem__, reverse=mode == "2") != rows:
                raise opju.OriginFormatError("The edited sort key would reorder its copied rows")
        # Replaying equal sort keys identifies their input rows only if the other
        # copied columns distinguish the observations being changed.
        identities = list(zip(*(values for values, _ in source), strict=True))
        repeated = {row for row, count in Counter(identities).items() if count > 1}
        if repeated and any(
            identities[rows[row]] in repeated for dst in outputs for row in updates.get(dst, {})
        ):
            raise opju.OriginFormatError("Ambiguous duplicate observation in sorted column copy")
    elif mode != "0":
        raise opju.OriginFormatError("Unresolved column copy sort mode")
    if any(
        out != [data[row] for row in rows] for (data, _), out in zip(source, target, strict=True)
    ):
        raise opju.OriginFormatError(
            "Copied worksheet rows differ from their original observations"
        )
    return rows


def source_edits(raw, updates):
    """Synchronize fully named copies only after reproducing their complete native row order."""
    targets = {(r.labels.book, r.labels.sheet) for r in updates if r.labels}
    if not targets:
        return
    operations = [
        (root, args, _RANGE.fullmatch(args.findtext("orng") or ""))
        for root in originoperation.worksheets(raw)
        for args in root.findall("xfGetN")
        if (root.findtext("xfName") == "colcopy" or args.get("XFunctionName") == "colcopy")
        and (root.findtext("Operation/AutoUpdate"), args.findtext("AutoUpdate")) != ("0", "0")
    ]
    if any(dest is None for _, _, dest in operations):
        raise opju.OriginFormatError("Unresolved output range of the linked column copy")
    matches = [
        (root, args, dest)
        for root, args, dest in operations
        if dest and dest.groups()[:2] in targets
    ]
    if not matches:
        return
    records = opju.read_graphs(raw)[2].values()
    for root, args, dest in matches:
        outputs = _columns(raw, records, dest)
        linked = set(outputs).intersection(updates)
        if not linked:
            continue
        if any(updates[r] is None for r in linked):
            raise opju.OriginFormatError("Resizing a linked column copy requires its input range")
        source = _RANGE.fullmatch(args.findtext("irng") or "")
        mode = root.findtext("Operation/AutoUpdate")
        if (
            not source
            or mode not in ("1", "2")
            or args.findtext("AutoUpdate") != mode
            or args.get("XFunctionName") != "colcopy"
            or root.findtext("xfName") != "colcopy"
            or args.findtext("data") != "1"
            or args.findtext("interval") != "0"
            or args.findtext("mask") != "0"
            or len(operations) != 1
        ):
            raise opju.OriginFormatError("Unresolved linked column copy")
        inputs = _columns(raw, records, source)
        rows = _source_rows(raw, records, args, inputs, outputs, updates)
        sheet = [
            r.labels
            for r in records
            if r.labels
            and r.labels.sheet_uid == inputs[0].labels.sheet_uid
            and r.labels.book == inputs[0].labels.book
        ]
        formulas = {
            name
            for name, _ in opju.worksheet_annotations(
                raw, inputs[0].labels.sheet_header_end, min(h.header_start for h in sheet)
            )
        }
        for src, dst in zip(inputs, outputs, strict=True):
            if dst not in updates:
                continue
            if src.labels.short.encode() in formulas:
                raise opju.OriginFormatError("Copied data depends on a worksheet formula")
            for row, value in updates[dst].items():
                yield src, rows[row], value
