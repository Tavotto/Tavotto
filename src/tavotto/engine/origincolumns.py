"""Resolve Origin plot ranges, worksheet storage and per-column display precision."""

from bisect import bisect_left

from . import opju, origincategories, originstrings
from .opju import OriginFormatError


def _possible_value(text):
    if text.lstrip().startswith("="):
        return True
    try:
        float(text)
    except ValueError:
        return False
    return True


def _numeric_window(curve, columns, text_rows):
    # Instrument files can have units at the top and metadata at the bottom.
    # A single text-free window must account for every complete XY pair.
    r, x, y, first, last = curve
    end = min(len(columns[x]), len(columns[y]))
    if last:
        end = min(last, end)

    def paired(i):
        return not opju.is_missing(columns[x][i]) and not opju.is_missing(columns[y][i])

    # Empty curves may reserve numeric rows between a header and later plots.
    point = next((i for i in range(first, end) if paired(i)), end)
    start, stop = first, end
    for key in (x, y):
        rows, uncertain = text_rows.get(key, ((), ()))
        if bisect_left(uncertain, first) < bisect_left(uncertain, end):
            raise OriginFormatError("Unresolved numeric text or formula in a plotted range")
        at = bisect_left(rows, point)
        if at:
            start = max(start, rows[at - 1] + 1)
        if at < len(rows):
            stop = min(stop, rows[at])
    if start >= stop or any(paired(i) for i in range(stop, end)):
        raise OriginFormatError("Text within a plotted numeric range")
    return r, x, y, start, stop if stop < end else last


def read_curves(
    b,
    plots,
    ids,
    records,
    *,
    locations=None,
    category_key=None,
    row_label_key=None,
    y_category_key=None,
    implicit_floating_rows=False,
    grouped_bars=False,
    spatial_categories=(),
):
    curves = []
    columns = {}
    text_rows = {}
    # Limit allocated cells, including reserved rows past the last plotted cell.
    remaining = opju.MAX_JSON_NODES
    for r, at, stop in plots:
        curve = opju.plot_columns(r, ids)
        _, x, y, first, last = curve
        implicit_row = opju.uint16(r, 35) == 0 and (
            r[76] in (206, 219) or implicit_floating_rows and r[76] == 207
        )
        if (not implicit_row and x is None) or y is None:
            raise OriginFormatError("Unresolved plotted column")
        if y_category_key is not None and category_key is None:
            if r[76] not in ((203, 201) if grouped_bars else (215,)) or x != y_category_key:
                raise OriginFormatError("Unresolved horizontal category data")
        elif y_category_key is not None:
            if r[76] != 201 or (x, y) != (category_key, y_category_key):
                raise OriginFormatError("Unresolved two-axis categorical scatter")
        elif category_key is not None:
            column = r[76] in (203, 213) and x == category_key
            error = r[76] == 231 and ids.get(opju.uint16(r, 77)) == category_key
            if not (column or error) or x == y:
                raise OriginFormatError("Unsupported categorical plot placement")
        for key in (y,) if implicit_row else (x, y):
            if key not in columns:
                rec = records[key]
                if key == category_key or key == y_category_key or key in spatial_categories:
                    v = origincategories.read(
                        b,
                        rec,
                        remaining,
                        worksheet_order=y_category_key is not None or key in spatial_categories,
                    )[0][: rec.used]
                elif key == row_label_key or rec.mixed_cells:
                    v = opju._column(b, rec, remaining, strings=originstrings.resolver(b, rec))
                    if key != row_label_key:
                        for row, value in enumerate(v):
                            if isinstance(value, str):
                                rows, uncertain = text_rows.setdefault(key, ([], []))
                                rows.append(row)
                                if _possible_value(value):
                                    uncertain.append(row)
                                v[row] = float("nan")
                else:
                    v = opju._column(b, rec, remaining)
                remaining -= rec.rows
                columns[key] = v
        # A shortened B-spline record alone does not constrain the native
        # control polygon. Never publish a prefix while Viewer uses the rest.
        if (
            r[76] in (200, 202)
            and r[17] == 8
            and (first or 0 < last < min(len(columns[x]), len(columns[y])))
        ):
            raise OriginFormatError("Unresolved B-spline row range")
        if x in text_rows or y in text_rows:
            # Y errors pair the centre with the magnitude. Binding to the parent
            # still requires the same physical start and stop rows.
            if (
                r[76] not in (200, 201, 202, 231)
                or not x
                or x == y
                or category_key
                or y_category_key
                or row_label_key
                or spatial_categories
            ):
                raise OriginFormatError("Unsupported worksheet text in a numeric column")
            curve = _numeric_window(curve, columns, text_rows)
        if locations is not None:
            locations.append((at, stop))
        curves.append(curve)
    if not curves:
        raise OriginFormatError("No supported plots in graph")
    return curves, columns


def curve_row_ranges(curves, columns, band_groups):
    """Find physical worksheet ranges for ordinary numeric curves and their shared views."""
    abscissas = {}
    for _, xname, yname, _, _ in curves:
        abscissas.setdefault(yname, set()).add(xname)
    xy_ranges, max_range = {}, {}
    for index, (record, xname, yname, start_row, stop_row) in enumerate(curves, 1):
        if (
            record[76] not in (200, 201, 202)
            or record[17] not in (0, 1, 8)
            or opju.plot_y_offset(record)
            or record[18] >= len(opju.LINESTYLES if record[76] == 201 else opju.LINE_PENS)
            or (record[28] and (record[28] != 2 or band_groups))
            or record[32] & 32
            and opju.uint16(record, 33) > 1
            or not xname
            or not yname
            or record[363:366] == bytes.fromhex("004000")
        ):
            continue
        end = min(len(columns[xname]), len(columns[yname]))
        if stop_row:
            end = min(end, stop_row)
        # With a shared ordinate Origin plots each independent X vector
        # over its own measured prefix (the other curves still own Y).
        extent_columns = (xname,) if len(abscissas[yname]) > 1 else (xname, yname)
        last_cell = end
        while last_cell > start_row and all(
            opju.is_missing(columns[k][last_cell - 1]) for k in extent_columns
        ):
            last_cell -= 1
        row_end = last_cell if last_cell > start_row else end
        xy_ranges[index] = row_end
        for k in (xname, yname):
            key = (k, start_row, stop_row)
            max_range[key] = max(max_range.get(key, 0), row_end)
    return xy_ranges, max_range


def worksheet_number_format(raw, record):
    """Row labels use the display format of the referenced worksheet column."""
    if record.labels is None:
        raise opju.OriginFormatError("Missing worksheet number display settings")
    start = record.labels.header_start
    header = opju.sparse(raw[start : opju.record_end(raw, start)], 0, 32)
    kind, precision = header[30:32]
    if kind not in (0, 9):
        raise opju.OriginFormatError("Unsupported worksheet number display style")
    if precision == 0:
        return {"mode": "auto", "digits": 5}
    if 3 <= precision <= 18:
        return {"mode": "fixed", "digits": precision - 3}
    if 129 <= precision <= 143:
        return {"mode": "significant", "digits": precision - 128}
    raise opju.OriginFormatError("Unsupported worksheet number precision")
