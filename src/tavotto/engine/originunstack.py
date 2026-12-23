"""Resolve an edited unstacked worksheet cell to its original observation."""

import re

from . import opju, origincategories, originoperation


def _operation(raw, book, sheet):
    roots = []
    for root in originoperation.worksheets(raw):
        for args in root.findall("xfGetN"):
            if args.findtext("ow") != sheet + ">":
                continue
            binding = re.fullmatch(
                r"\[([^\[\]]+)\]([^!]+)!(\d+):(\d+)", args.findtext("irng1") or ""
            )
            group = re.fullmatch(
                r'\[([^\[\]]+)\]([^!]+)!([A-Za-z]+)(?:"[^"]*")?', args.findtext("irng2") or ""
            )
            if (
                not binding
                or not group
                or binding[1] != book
                or binding.groups()[:2] != group.groups()[:2]
            ):
                raise opju.OriginFormatError("Ambiguous input to the unstacked worksheet")
            if (
                root.tag != "OriginStorage"
                or root.findtext("xfName") != "wunstackcol"
                or args.get("XFunctionName") != "wunstackcol"
                or any(
                    args.findtext(k) != v
                    for k, v in (("nonstack", "0"), ("sort", "1"), ("missing", "0"), ("pos", "1"))
                )
            ):
                raise opju.OriginFormatError("Unsupported worksheet unstack operation")
            roots.append((binding[2], int(binding[3]), int(binding[4]), group[3]))
    if len(roots) != 1:
        raise opju.OriginFormatError("Unresolved source of the split violin worksheet")
    return roots[0]


def source_rows(raw, samples, views):
    """Use the operation ranges, physical column indices and group membership, then verify every cell."""
    headers = [views[key][0].labels for key in samples if key in views]
    if len(headers) != len(samples) or any(h is None or h.column_index is None for h in headers):
        raise opju.OriginFormatError("Missing worksheet identity for a split violin")
    target_sheets = {(h.book, h.sheet) for h in headers}
    records = opju.read_graphs(raw)[2].values()
    result = {}
    remaining = opju.MAX_JSON_NODES
    for book, sheet in target_sheets:
        source, first, last, group = _operation(raw, book, sheet)
        inputs = {
            r.labels.short: r
            for r in records
            if r.labels and (r.labels.book, r.labels.sheet) == (book, source)
        }
        group_record = inputs.get(group)
        if group_record is None:
            raise opju.OriginFormatError("Missing violin grouping column")
        group_data, order = origincategories._read(raw, group_record, remaining)
        remaining -= group_record.rows
        groups = group_data[0][: group_record.used]
        rows = {}
        for i, name in enumerate(groups):
            rows.setdefault(name, []).append(i)
        by_index = {
            r.labels.column_index + 1: r
            for r in inputs.values()
            if r.labels.column_index is not None
        }
        if not 1 <= first <= last <= max(by_index, default=0) or set(rows) != set(order):
            raise opju.OriginFormatError("Invalid unstacked worksheet subrange")
        values = {}
        for key in samples:
            target, _ = views[key]
            header = target.labels
            if (header.book, header.sheet) != (book, sheet):
                continue
            offset, group_index = divmod(header.column_index, len(order))
            original = by_index.get(first + offset)
            category = opju.worksheet_labels(raw, header)[3]
            selected = rows.get(category)
            if (
                first + offset > last
                or original is None
                or not selected
                or category != order[group_index]
                or original.used != len(groups)
                or opju.worksheet_labels(raw, original.labels)[1]
                != opju.worksheet_labels(raw, header)[1]
            ):
                raise opju.OriginFormatError("Unresolved unstacked column or category")
            if original not in values:
                values[original] = opju._column(raw, original, remaining)
                remaining -= original.rows
            measured = opju._column(raw, target, opju.MAX_JSON_NODES)
            if measured != [values[original][i] for i in selected]:
                raise opju.OriginFormatError(
                    "Unstacked cells differ from their original observations"
                )
            result[key] = original, selected
    return result
