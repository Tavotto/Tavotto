"""Replace cells in their owning Origin worksheet records."""

import math
import struct
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from . import (
    assetimport,
    boxstats,
    chartmodel,
    opju,
    origincategories,
    originpack,
    originstrings,
    origintext,
)
from .opju import OriginFormatError


def native_dataset(before, after):
    """Recover binary64 cells printed as integer tokens by JSON.stringify.

    For instance 1.90866103416402e17 prints as 190866103416402000, while
    the stored double is exactly 190866103416401984. Only accept the
    shortest round-trip spelling. Other integers still face exact replay.
    """
    if before == after:
        return after
    if isinstance(after, dict):
        previous = before if isinstance(before, dict) else {}
        return {key: native_dataset(previous.get(key), value) for key, value in after.items()}
    if isinstance(after, list):
        return [native_dataset(None, cell) for cell in after]
    # At 1e21 JSON.stringify switches to exponents, parsed as floats already.
    if type(after) is int and 2**53 < abs(after) < 10**21:
        number = float(after)
        if number != after and Decimal(repr(number)) == after:
            return number
    return after


def _packed(rec, value):
    if not rec.flags & 8:
        try:
            data = struct.pack("<f", value)
        except OverflowError as exc:
            raise OriginFormatError("The edited value exceeds the worksheet float range") from exc
        if math.isnan(value) or struct.unpack("<f", data)[0] == value:
            return data
    elif int(value) == value:
        number = int(value)
        bits = 8 * rec.width
        lower = 0 if rec.unsigned else -(1 << (bits - 1))
        if not lower <= number < lower + (1 << bits):
            raise OriginFormatError("The edited value exceeds the worksheet integer range")
        if rec.width != 4:
            return number.to_bytes(rec.width, "little", signed=not rec.unsigned)
        code = number if rec.unsigned else (number << 1) ^ (number >> 31)
        return opju.encode_varint(code)
    raise OriginFormatError("The edited value cannot be represented by its worksheet column")


def _declare_matrix_missing(raw, record, cells, packets):
    # Viewer only paints a new blank reliably when the matrix has its own
    # missing-value marker. Choose a float32 bit pattern absent from every cell.
    if not record.float32_matrix or record.storage_header is None:
        raise OriginFormatError("Unresolved matrix missing-value storage")
    physical = opju._column(raw, record, opju.MAX_JSON_NODES)
    if any(not math.isfinite(value) for value in physical):
        raise OriginFormatError("Changing this matrix marker would reinterpret existing cells")
    used = set(physical)
    used.update(cells.values())
    bits = 0xFF7FFFFF
    while (marker := struct.unpack("<f", struct.pack("<I", bits))[0]) in used:
        bits -= 1
    start, end = record.storage_header
    _, pos = opju.varint(raw, start + 1)
    header = opju.sparse(raw[pos:end], 0, 136)
    originpack.replace_header_fields(
        raw,
        packets,
        record.storage_header,
        [(131, b"\0" + header[132:136], b"\x01" + struct.pack("<f", marker))],
    )
    return {row: marker if value is None else value for row, value in cells.items()}


def _mixed_cell(value, refs):
    if isinstance(value, str) and value:
        if refs is None or value not in refs:
            raise OriginFormatError("Unresolved worksheet string reference")
        return b"\x01\x00" + opju.encode_varint(refs[value])
    # A finite Origin missing marker is still a stored double. Keep its bits
    # when a change elsewhere forces the whole run to be encoded again.
    if value == "" or math.isnan(value):
        return b"\x01\x00\x00"
    return b"\x00\x00" + opju.encode_number(value)


def _rewrite_column(raw, rec, edits, *, strings=None, numeric_mixed=False, mixed_refs=None):
    body = memoryview(raw)[rec.start : rec.end]
    pieces = []
    copied = found = 0

    def visit(kind, begin, end, first, values):
        nonlocal copied, found
        changed = [
            (i, edits[row])
            for i, row in enumerate(range(first, first + len(values)))
            if row in edits
        ]
        if not changed:
            return
        pieces.append(body[copied:begin])
        copied = end
        found += len(changed)
        for index, value in changed:
            values[index] = value
        if kind == "mixed":
            pieces.extend(_mixed_cell(value, mixed_refs) for value in values)
        elif kind == "number":
            pieces.append(opju.encode_number(values[0]))
        elif kind == "reference":
            pieces.append(opju.encode_varint(values[0]))
        elif kind == "references":
            pieces.append(opju.encode_varint(2 * len(values) - 1))
            pieces.extend(opju.encode_varint(ref) for ref in values)
        elif kind == "packed":
            pieces.append(opju.encode_varint(2 * len(values) - 1))
            pieces.extend(_packed(rec, v) for v in values)
        else:
            # Literal segments do not rely on the original run's floating-point predictor.
            pieces.append(
                b"".join(
                    b"\x01" + (b"\x65" if v == "" or math.isnan(v) else opju.encode_number(v))
                    for v in values
                )
            )

    mixed_run = numeric_mixed and rec.mixed_cells
    opju._column(
        raw,
        rec,
        opju.MAX_JSON_NODES,
        strings=strings,
        visit=None if mixed_run else visit,
        visit_mixed_run=visit if mixed_run else None,
    )
    if found != len(edits):
        raise OriginFormatError("An edited row does not own a worksheet cell")
    if rec.checksum is None:
        # The unframed column ends with its own terminator and may have adjacent
        # records. Replace only the parsed prefix, preserving that complete suffix.
        return (rec.start, rec.start + copied), b"".join(pieces)
    pieces.append(body[copied:])
    updated = b"".join(pieces)
    header = struct.pack("<QII", len(updated), *opju.worksheet_checksum(updated))
    return (rec.start - 17, rec.end), header + raw[rec.start - 1 : rec.start] + updated


def _set_header_counts(raw, packets, frame, updates):
    originpack.replace_header_fields(
        raw,
        packets,
        frame,
        [(offset, struct.pack("<I", old), struct.pack("<I", new)) for offset, old, new in updates],
    )


@dataclass
class WorksheetEdits:
    packets: dict = field(default_factory=dict)
    plot_ends: dict = field(default_factory=dict)
    spoke_extents: list = field(default_factory=list)
    widened_columns: list[str] = field(default_factory=list)

    def apply_plot_ranges(self, raw, packets):
        for axis, rows in self.spoke_extents:
            axis.resize(raw, packets, rows)
        for (body, end), (previous, wanted) in self.plot_ends.items():
            frame = opju.record_frame(raw, body)
            if frame is None or frame[1] != end:
                raise OriginFormatError("Unresolved plot range header")
            _set_header_counts(raw, packets, frame, [(11, previous, wanted)])


def _resize_sample(raw, record, rows, before, values, result, sheet_sizes):
    # The data editor exposes the nonmissing observations. Preserve their physical
    # worksheet row positions and leave other columns and preallocated rows alone.
    if record.checksum is None or record.storage_header is None or record.labels is None:
        raise OriginFormatError("Unresolved native sample storage")
    if not (record.mixed_cells or record.double_cells) or len(values) < 2:
        raise OriginFormatError("Unsupported resized sample column")
    if any(
        type(v) not in (int, float) or not math.isfinite(v) or opju.is_missing(v) for v in values
    ):
        raise OriginFormatError("A box sample requires finite worksheet numbers")
    physical = opju._column(raw, record, opju.MAX_JSON_NODES, include_unused=True)
    observed = [i for i in range(record.used) if not opju.is_missing(physical[i])]
    if not observed or list(rows) != observed or before != [physical[i] for i in observed]:
        raise OriginFormatError("The resized view does not own the complete sample")
    kept = min(len(values), len(observed))
    for row, value in zip(observed[:kept], values[:kept], strict=True):
        physical[row] = value
    for row in observed[kept:]:
        physical[row] = math.nan
    end = observed[kept - 1] + 1
    extra = values[kept:]
    wanted = end + len(extra)
    if wanted > opju.MAX_JSON_NODES or any(not opju.is_missing(v) for v in physical[end:wanted]):
        raise OriginFormatError("The resized sample would overwrite another stored value")
    physical[end:wanted] = extra
    used = max(wanted, record.used) if observed[-1] + 1 < record.used else wanted
    _store_rows(raw, record, physical, used, result.packets, sheet_sizes)
    return used


def _set_column_extent(raw, record, allocated, used, packets, sheet_sizes):
    if record.storage_header is None or record.labels is None:
        raise OriginFormatError("Unresolved worksheet storage")
    _set_header_counts(
        raw, packets, record.storage_header, [(25, record.rows, allocated), (33, record.used, used)]
    )
    if record.labels.header_start is None or record.labels.sheet_header_start is None:
        raise OriginFormatError("Unresolved column or worksheet header")
    _set_header_counts(
        raw, packets, opju.record_frame(raw, record.labels.header_start), [(11, record.used, used)]
    )
    sheet = opju.record_frame(raw, record.labels.sheet_header_start)
    if sheet is None or sheet[1] != record.labels.sheet_header_end:
        raise OriginFormatError("Unresolved worksheet bounds")
    sheet_sizes[sheet] = max(used, sheet_sizes.get(sheet, 0))


def _store_rows(raw, record, physical, used, packets, sheet_sizes, *, end=None, refs=None):
    mixed = record.mixed_cells
    allocated = len(physical)
    _set_column_extent(raw, record, allocated, used, packets, sheet_sizes)
    # Literal cells keep the physical type and the column's own text references,
    # independently of the original run compression.
    body = bytearray(raw[record.start : record.start + 1] + opju.encode_varint(allocated))
    for value in physical:
        if mixed:
            body.extend(_mixed_cell(value, refs))
        else:
            body.extend(b"\x01" + (b"\x65" if math.isnan(value) else opju.encode_number(value)))
    if mixed:
        body.extend(b"\xce\xfa")
    packets[record.start - 17, end if end is not None else record.end] = (
        struct.pack("<QII", len(body), *opju.worksheet_checksum(body))
        + raw[record.start - 1 : record.start]
        + body
    )


def _resize_spoke_labels(raw, record, rows, before, values, result, sheet_sizes, pool):
    if (
        not record.mixed_cells
        or record.checksum is None
        or pool is None
        or rows != range(record.used)
        or record.used != len(before)
        or not 3 <= len(values) <= 360
        or any(not isinstance(s, str) or not s or any(ord(c) < 32 for c in s) for s in values)
    ):
        raise OriginFormatError("Unresolved worksheet spoke label range")
    physical = opju._column(
        raw, record, opju.MAX_JSON_NODES, strings=pool.strings, include_unused=True
    )
    if physical[: record.used] != before or any(
        isinstance(v, str) or not opju.is_missing(v) for v in physical[record.used : len(values)]
    ):
        raise OriginFormatError("The spoke edit would overwrite an unplotted worksheet value")
    _, added, properties = originstrings.intern(
        raw, record, dict(enumerate(values)), pool=pool, extend_rows=True
    )
    result.packets.update(properties)
    refs = {word: ref for ref, word in pool.strings.items()}
    refs.update((values[i], offset) for i, offset in added.items())
    extent = max(len(values), record.used)
    physical[:extent] = values + [math.nan] * (extent - len(values))
    _store_rows(raw, record, physical, len(values), result.packets, sheet_sizes, refs=refs)


def _needs_double(record, values):
    # Every value in a packed signed Long run denotes an integer, including zero.
    return (
        record.checksum is None
        and record.storage_type == 1
        and record.width == 4
        and record.flags & 8
        and not record.unsigned
        and any(v == "" or not float(v).is_integer() or not -(2**31) <= v < 2**31 for v in values)
    )


def _store_packed_xy(
    raw, record, physical, payload_end, before, values, packets, sheet_sizes, widen
):
    extent = max(len(before), len(values))
    used = max(record.used, len(values)) if len(values) >= len(before) else len(values)
    if used < record.used and any(not opju.is_missing(v) for v in physical[extent : record.used]):
        raise OriginFormatError("The XY edit would hide an unplotted worksheet value")
    end = record.start + payload_end
    if widen:
        physical[:extent] = [math.nan if v == "" else v for v in values] + [math.nan] * (
            extent - len(values)
        )
        # Only unused integer reserve zeroes become empty double cells. A used
        # zero (including time point zero) retains its exact value.
        for i in range(used, len(physical)):
            if physical[i] == 0:
                physical[i] = math.nan
        _store_rows(raw, record, physical, used, packets, sheet_sizes, end=end)
        # The dataset records its integer flag and byte width. The worksheet
        # column records the selected numeric type separately (Long=3, Double=0).
        originpack.replace_header_fields(
            raw,
            packets,
            record.storage_header,
            [(23, bytes([record.flags]), bytes([record.flags & ~8])), (61, b"\x04", b"\x08")],
        )
        originpack.replace_header_fields(
            raw,
            packets,
            opju.record_frame(raw, record.labels.header_start),
            [(33, b"\x03", b"\x00")],
        )
        return
    if any(v == "" for v in values):
        raise OriginFormatError("The packed worksheet column requires representable numbers")
    # The stored extent separates observed zeroes from unused row capacity.
    physical[:extent] = values + [0] * (extent - len(values))
    _set_column_extent(raw, record, len(physical), used, packets, sheet_sizes)
    body = bytearray(b"\x05" + opju.encode_varint(len(physical)))
    body.extend(opju.encode_varint(2 * len(physical) - 1))
    for v in physical:
        body.extend(_packed(record, v))
    packets[record.start, end] = body


def _edit_xy_range(
    raw, record, rows, before, values, result, sheet_sizes, set_cell, *, widen, full_column=False
):
    """Replace the visible prefix without taking ownership of hidden worksheet values."""
    if (
        rows != range(len(before))
        or len(before) > record.used
        or not 0 < len(values) <= opju.MAX_JSON_NODES
    ):
        raise OriginFormatError("Unresolved numeric XY worksheet range")
    grow = len(values) > record.used
    physical, payload_end = opju._column_payload(raw, record, opju.MAX_JSON_NODES)
    packed = record.checksum is None and record.width in (1, 2, 4)
    if any(type(v) not in (int, float) for v in physical):
        raise OriginFormatError("Unresolved numeric XY worksheet cells")
    displayed = ["" if opju.is_missing(v) else v for v in physical[: len(before)]]
    visible_end = min(record.used, len(values))
    if (
        displayed != before
        or any(not opju.is_missing(v) for v in physical[len(before) : visible_end])
        or any(
            not opju.is_missing(v) and not (packed and v == 0)
            for v in physical[record.used : len(values)]
        )
    ):
        raise OriginFormatError("The XY edit would overwrite an unplotted worksheet value")
    if any(
        v != "" and (type(v) not in (int, float) or not math.isfinite(v) or opju.is_missing(v))
        for v in values
    ):
        raise OriginFormatError("The edited XY worksheet contains an invalid number")
    extent = max(len(before), len(values))
    if packed:
        _store_packed_xy(
            raw, record, physical, payload_end, before, values, result.packets, sheet_sizes, widen
        )
        return
    requested = values + [""] * (extent - len(values))
    if not grow and not full_column:
        # Only touch changed cells when the native worksheet already covers them.
        for row, value in enumerate(requested):
            old = physical[row]
            if value != ("" if opju.is_missing(old) else old):
                set_cell(record, row, value)
        # When the last point is cleared, the graph can no longer derive the
        # observed prefix from the cells. Keep that extent in the column header.
        if (
            len(values) < record.used
            and all(value == "" for value in values)
            and all(opju.is_missing(v) for v in physical[extent : record.used])
        ):
            _set_column_extent(raw, record, record.rows, len(values), result.packets, sheet_sizes)
        return
    if (
        record.checksum is None
        or record.storage_header is None
        or record.labels is None
        or not (record.mixed_cells or record.double_cells)
    ):
        raise OriginFormatError("Unresolved numeric XY worksheet storage")
    if extent > len(physical):
        physical.extend([math.nan] * (extent - len(physical)))
    for row, value in enumerate(requested):
        if value != "" or not opju.is_missing(physical[row]):
            physical[row] = math.nan if value == "" else value
    _store_rows(raw, record, physical, len(values), result.packets, sheet_sizes)


def changes(raw, before, after, layout):
    result = plan(raw, before, after, layout)
    result.apply_plot_ranges(raw, result.packets)
    return result.packets


def refresh_caption_fields(fields, layout, metadata):
    """Compare explicit text to the caption after the worksheet edits."""
    for layer in layout.get("layers", ()):
        refresh_caption_fields(layer["fields"], layer["layout"], metadata)
    for gid, entry in layout.get("worksheet_captions", {}).items():
        key = (gid, "text")
        record, offset, encoding = fields[key]
        if encoding == "linked_text":
            fields[key] = record, (offset[0], chartmodel.legend_caption(entry, metadata)), encoding
    for owner, parts in layout.get("page_caption_parts", {}).items():
        key = (owner, "text")
        record, (span, _), encoding = fields[key]
        fields[key] = record, (span, chartmodel.page_caption(parts, metadata)), encoding


def depth_header_cells(model, edited, layout, binding=None):
    """Locate the real native label records and verify all other header fields."""
    before = model.get("column_metadata", {})
    if before == edited:
        return {}
    requested = {}
    cells = {}
    for (owner, key), aliases in chartmodel.depth_header_groups(model, binding).items():
        alias = aliases[0]
        value = edited.get(alias, {}).get(key, "")
        if value == before.get(alias, {}).get(key, ""):
            continue
        if origintext.is_math(value):
            # 表头单元格里只放得下字符，公式会原样印出来
            raise OriginFormatError("Formulas cannot be stored in a worksheet header")
        requested.setdefault(owner, {})[key] = value
        row = {"label": 0, "unit": 1, "comment": 2, "parameter": 0}[key]
        for name in aliases:
            view = layout.get("worksheet_views", {}).get(name)
            if not view or not view[0].labels:
                raise OriginFormatError("Missing worksheet header binding")
            header = cells.setdefault(view[0] if key == "parameter" else view[0].labels, {})
            if row in header and header[row] != value:
                raise OriginFormatError("Conflicting depth edits to the same worksheet column")
            header[row] = value
    if chartmodel.edited_depth_headers(model, requested, binding) != edited:
        raise OriginFormatError("The edited worksheet header differs from its binding")
    return cells


def plan(raw, before, after, layout, *, depth_cells=None):
    if before.keys() != after.keys():
        raise OriginFormatError("The edited dataset has different tables")
    result = WorksheetEdits()
    sheet_sizes = {}
    updates = {}
    header_cells = {header: dict(rows) for header, rows in (depth_cells or {}).items()}
    category_records = set()
    label_records = set()

    mixed_labels = layout.get("mixed_label_records", ())

    def set_cell(record, row, value, *, grid=False):
        if record in mixed_labels and isinstance(value, str):
            if any(ord(c) < 32 for c in value):
                raise OriginFormatError("Invalid worksheet label text")
        elif record in category_records:
            if (
                not isinstance(value, str)
                or (not value and record not in label_records)
                or any(ord(c) < 32 for c in value)
            ):
                raise OriginFormatError("Native category cells require printable text")
        elif (value is None and grid) or (
            value == "" and record in layout.get("nullable_columns", ())
        ):
            value = ""
            if grid and record.float32_matrix:
                value = record.missing_float
            elif not (record.mixed_cells or record.double_cells):
                raise OriginFormatError("Unresolved missing value for this worksheet storage class")
        elif type(value) not in (int, float) or not math.isfinite(value) or opju.is_missing(value):
            raise OriginFormatError("The edited value is not a finite native worksheet number")
        cells = updates.setdefault(record, {})
        if row in cells and cells[row] != value:
            raise OriginFormatError("Two plotted values conflict at the same worksheet cell")
        cells[row] = value

    old = before["columns"]
    new = after["columns"]
    if old.keys() != new.keys():
        raise OriginFormatError("Worksheet column membership has changed")
    views = layout.get("worksheet_views", {})
    uses = Counter(record for record, _ in views.values())
    upstream = {}
    violin_edits = {k for k in layout.get("violin_samples", ()) if old[k] != new[k]}
    if violin_edits:
        from . import originunstack

        if any(len(old[k]) != len(new[k]) for k in violin_edits):
            raise OriginFormatError(
                "Resizing an unstacked sample requires changing its grouping rows"
            )
        upstream = originunstack.source_rows(raw, violin_edits, views)
    summaries = layout.get("box_summaries", {})
    derived = {}
    for alias, spec in summaries.values():
        if spec is not None and new[alias] != old[alias]:
            derived.update(boxstats.derived(spec, new[alias]))
    pools = {}
    for alias, values in new.items():
        if (
            alias in views
            and old[alias]
            and isinstance(old[alias][0], str)
            and views[alias][0] not in mixed_labels
            and views[alias][0] not in layout.get("nullable_columns", ())
        ):
            record, _ = views[alias]
            category_records.add(record)
            if (record.checksum is not None or record.inline_pool(raw)) and record not in pools:
                pool = originstrings.read(raw, record, limit=opju.MAX_JSON_NODES)
                pools[record] = pool
                # Repair copies produced with the old uint16 length even when
                # the user is only changing a plot style or another column.
                if pool.legacy_length and not (
                    alias in layout.get("spoke_axes", {}) and len(values) != len(old[alias])
                ):
                    updates.setdefault(record, {})
        if alias in derived:
            if values != derived[alias]:
                raise OriginFormatError("Box summary does not match its worksheet observations")
            continue
        if values == old[alias] or alias in layout.get("drawing_columns", ()):
            continue
        if alias in layout.get("worksheet_headers", {}):
            headers, index = layout["worksheet_headers"][alias]
            if len(values) != len(headers):
                raise OriginFormatError("Native matrix labels require the original columns")
            for header, previous, value in zip(headers, old[alias], values, strict=True):
                if previous == value:
                    continue
                if not isinstance(value, str) or not value or any(ch in value for ch in "\r\n\0"):
                    raise OriginFormatError("Matrix worksheet labels must be nonempty single lines")
                cells = header_cells.setdefault(header, {})
                if index in cells and cells[index] != value:
                    raise OriginFormatError("Conflicting edits to a worksheet header")
                cells[index] = value
            continue
        if len(values) != len(old[alias]) and alias in layout.get("sample_ranges", {}):
            record, rows = views[alias]
            if uses[record] > 1:
                raise OriginFormatError(
                    "Resizing overlapping worksheet views requires a common row mapping"
                )
            used = _resize_sample(raw, record, rows, old[alias], values, result, sheet_sizes)
            for span, previous in layout["sample_ranges"][alias]:
                if previous and previous != used:
                    result.plot_ends[span] = previous, used
            continue
        radar_ranges = layout.get("radar_row_ranges", {}).get(alias)
        ranges = radar_ranges or layout.get("xy_row_ranges", {}).get(alias)
        if ranges and uses[views[alias][0]] == 1:
            record, rows = views[alias]
            widen = _needs_double(record, values)
            resize = len(values) != len(old[alias]) or (
                len(values) < record.used and all(v == "" for v in values)
            )
            if resize or widen:
                if alias in layout.get("spoke_axes", {}):
                    _resize_spoke_labels(
                        raw,
                        record,
                        rows,
                        old[alias],
                        values,
                        result,
                        sheet_sizes,
                        pools.get(record),
                    )
                    result.spoke_extents.extend(
                        (axis, len(values)) for axis in layout["spoke_axes"][alias]
                    )
                else:
                    # A complete radar column owns its used extent. A partial
                    # numeric XY view still leaves any unplotted tail in place.
                    _edit_xy_range(
                        raw,
                        record,
                        rows,
                        old[alias],
                        values,
                        result,
                        sheet_sizes,
                        set_cell,
                        widen=widen,
                        full_column=bool(radar_ranges and len(old[alias]) == record.used),
                    )
                if widen:
                    result.widened_columns.append(alias)
                for span, previous in ranges:
                    # Keep automatic (zero) and preallocated row ranges. A
                    # radar polygon ending at the old last spoke follows a shrink.
                    follows_shrink = radar_ranges and previous == len(old[alias]) > len(values)
                    if previous and (previous < len(values) or follows_shrink):
                        result.plot_ends[span] = previous, len(values)
                continue
        if alias not in views or len(values) != len(old[alias]):
            raise OriginFormatError("Native cell edits require the original plotted rows")
        record, rows = views[alias]
        for row, previous, value in zip(rows, old[alias], values, strict=True):
            if previous != value:
                set_cell(record, row, value)
                if alias in upstream:
                    source, source_rows = upstream[alias]
                    set_cell(source, source_rows[row], value)

    bubble_edits = {
        views[key][0]: updates[views[key][0]]
        for key in layout.get("bubble_weights", ())
        if old[key] != new[key]
    }
    if bubble_edits:
        from . import originxyz

        for record, row, value in originxyz.source_edits(raw, bubble_edits):
            set_cell(record, row, value)

    old_grids, new_grids = before.get("grids", {}), after.get("grids", {})
    if old_grids.keys() != new_grids.keys():
        raise OriginFormatError("Matrix membership has changed")
    numeric_records = set(layout.get("nullable_columns", ()))
    for name, grid in new_grids.items():
        old_labels = old_grids[name].get("labels")
        new_labels = grid.get("labels")
        if old_labels != new_labels:
            sources = layout.get("grid_label_sources", {}).get(name)
            if (
                not sources
                or old_labels is None
                or new_labels is None
                or len(old_labels) != len(new_labels)
            ):
                raise OriginFormatError("Unresolved native grid label worksheet")
            for row, (prev, new_row) in enumerate(zip(old_labels, new_labels, strict=True)):
                if len(prev) != len(sources) or len(new_row) != len(sources):
                    raise OriginFormatError("Heatmap labels require the original worksheet range")
                for rec, before_text, after_text in zip(sources, prev, new_row, strict=True):
                    if before_text != after_text:
                        label_records.add(rec)
                        category_records.add(rec)
                        set_cell(rec, row, after_text)
        if grid.get("encoding") != old_grids[name].get("encoding"):
            raise OriginFormatError("The matrix storage representation changed")
        original, edited = chartmodel.grid_values(old_grids[name]), chartmodel.grid_values(grid)
        if original == edited:
            continue
        if plane := layout.get("image_planes", {}).get(name):
            plane.update(raw, result.packets, rows=edited)
            continue
        sources = layout.get("grid_sources", {}).get(name)
        if not sources or len(original) != len(edited) or len(original[0]) != len(edited[0]):
            raise OriginFormatError("Native matrix edits require the original cell grid")
        width = len(original[0])
        if len(sources) == 1 and sources[0][0].labels is None:
            from . import originmatrixinput

            target, first, positions = sources[0]
            if first == 0 and positions == range(target.used):
                for record, row, value in originmatrixinput.source_edits(
                    raw, target, original, edited
                ):
                    numeric_records.add(record)
                    set_cell(record, row, value, grid=True)
        for record, first, positions in sources:
            numeric_records.add(record)
            for source_row, index in enumerate(positions, first):
                row, col = divmod(index, width)
                if original[row][col] != edited[row][col]:
                    set_cell(record, source_row, edited[row][col], grid=True)
    # A live column copy owns two physical ranges. Match its declared sheets
    # before resolving any input, then write both copies in this transaction.
    changed_records = {
        views[key][0] for key in layout.get("column_copy_outputs", ()) if old[key] != new[key]
    }
    if changed_records:
        from . import origincolcopy

        copy_edits = {rec: updates.get(rec, {}) for rec in changed_records}
        for key in layout["column_copy_outputs"]:
            if len(old[key]) != len(new[key]) or key in result.widened_columns:
                copy_edits[views[key][0]] = None
        for record, row, value in origincolcopy.source_edits(raw, copy_edits):
            if isinstance(value, str) and value:
                category_records.add(record)
                if not record.text_table and record not in pools:
                    pools[record] = originstrings.read(raw, record, limit=opju.MAX_JSON_NODES)
            set_cell(record, row, value)
    changes = result.packets
    for frame, wanted in sheet_sizes.items():
        _, pos = opju.varint(raw, frame[0] + 1)
        current = struct.unpack_from("<I", opju.sparse(raw[pos : frame[1]], 0, 86), 82)[0]
        if current < wanted:
            _set_header_counts(raw, changes, frame, [(82, current, wanted)])
    for header, cells in header_cells.items():
        if isinstance(header, opju.ColumnRecord):
            parameter = originstrings.depth_parameter(raw, header)
            changes[parameter.frame] = parameter.replace(raw, cells[0])
            continue
        frame, original = opju.worksheet_label_packet(raw, header)
        # worksheet_labels validated the UTF-8 rows. Keep the native terminator
        # and any additional empty packet attached to the same column.
        label, terminator, suffix = original.partition(b"\0")
        rows = label.split(b"\r\n", 2)
        for i, value in cells.items():
            if "\0" in value or (i < 2 and any(c in value for c in "\r\n")):
                raise OriginFormatError("Invalid worksheet label separator")
            rows.extend([b""] * (i + 1 - len(rows)))
            rows[i] = value.encode()
        payload = b"\r\n".join(rows) + (terminator or b"\0") + suffix
        encoded = originpack.literal_runs(payload)
        if len(payload) > 8192 or len(encoded) > 8192:
            raise OriginFormatError("Worksheet column labels exceed the text budget")
        changes[frame] = opju.encode_varint(len(encoded)) + encoded + b"\n"
    remaining_bytes = assetimport.MAX_BYTES - len(raw)

    def add_histogram(replacement):
        nonlocal remaining_bytes
        for (start, end), packet in replacement.items():
            remaining_bytes -= len(packet) - (end - start)
        if remaining_bytes < 0:
            raise OriginFormatError("Edited histograms exceed the project size limit")
        changes.update(replacement)

    for histogram in layout.get("group_histograms", ()):
        if any(
            before["columns"][key] != after["columns"][key]
            for key in (histogram.column, histogram.group_column)
        ):
            add_histogram(histogram.update(before["columns"], after["columns"]))
    for alias, histogram in layout.get("box_histograms", []):
        if old[alias] != new[alias]:
            replacement = histogram.update_bins(
                old[alias], new[alias], summary=histogram.frame in summaries
            )
            add_histogram(replacement)
    for rec, cells in updates.items():
        if None in cells.values():
            cells = _declare_matrix_missing(raw, rec, cells, changes)
        strings = None
        mixed_refs = None
        if rec in mixed_labels:
            pool = originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES)
            words = {row: v for row, v in cells.items() if isinstance(v, str) and v}
            strings, refs, properties = originstrings.intern(raw, rec, words, pool=pool)
            changes.update(properties)
            mixed_refs = {word: ref for ref, word in strings.items()}
            mixed_refs.update({words[row]: ref for row, ref in refs.items()})
        elif rec in category_records:
            if rec.checksum is None and not rec.inline_pool(raw):
                changes.update(origincategories.rewrite(raw, rec, cells))
                continue
            if rec in label_records:
                # A blank label is a zero reference in the native mixed column.
                # The allocated rows may extend past the last formerly used row.
                wanted = max((row + 1 for row, word in cells.items() if word), default=0)
                if wanted > rec.used:
                    if wanted > rec.rows or rec.storage_header is None:
                        raise OriginFormatError("Heatmap label exceeds allocated worksheet rows")
                    # Storage and the worksheet view each count used rows.
                    # The text pool also tracks its last referenced row.
                    view = opju.record_frame(raw, rec.labels.header_start)
                    if view is None:
                        raise OriginFormatError("Unresolved worksheet label column header")
                    for frame, offset in ((rec.storage_header, 33), (view, 11)):
                        _set_header_counts(raw, changes, frame, [(offset, rec.used, wanted)])
                pools[rec] = originstrings.read(raw, rec, limit=opju.MAX_JSON_NODES)
            blanks = {row: 0 for row, word in cells.items() if not word}
            strings, cells, properties = originstrings.intern(
                raw,
                rec,
                {row: word for row, word in cells.items() if word},
                pool=pools[rec],
                extend_rows=rec in label_records,
            )
            cells.update(blanks)
            changes.update(properties)
            if not cells:
                continue
        elif rec.mixed_cells:
            strings = originstrings.resolver(raw, rec)
        span, data = _rewrite_column(
            raw,
            rec,
            cells,
            strings=strings,
            numeric_mixed=rec in numeric_records or rec in mixed_labels,
            mixed_refs=mixed_refs,
        )
        changes[span] = data
    return result
