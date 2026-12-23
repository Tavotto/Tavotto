"""Translate the project's saved date system and Cartesian date axis into chart units."""

import math
import re
import struct
from datetime import date, timedelta

from . import opju
from .chartmodel import MAX_CALENDAR_MONTHS
from .originaxisstyle import Edge, empty_break_table

# Property memberships of the simple scale and the scale with labelled divisions.
_SIMPLE_SCALE = (201, 212)
_DAILY_SCALE = (123, 135, 136, 165, 183, 201, 212, 268, 269)
_DIVISION_SCALE = (
    123,
    135,
    136,
    143,
    159,
    160,
    161,
    165,
    183,
    192,
    193,
    196,
    197,
    201,
    212,
    267,
    268,
    269,
    278,
)


def project_epoch(raw):
    """Find @DSP in the delimited numeric parameters following the last indexed window."""
    _, directory, previews = opju.preview_directory(raw)
    if not previews:
        return None
    pos = max(end for _, end in previews)
    if raw[pos : pos + 8] != b"\n\0\0\0\0\0\n\0":
        return None
    pos += 8
    mode = None
    for _ in range(4096):
        if raw[pos : pos + 7] == b"\0\n\0\0\0\0\n" and pos + 7 <= directory:
            # No project override is Origin's adjusted Julian calendar.
            # Other project date systems need their own native placement controls.
            return 2440587 if mode in (None, 0) else None
        end = raw.find(b"\n", pos, min(directory, pos + 257))
        if end < 0 or end + 10 > directory or raw[end + 9] != 10:
            return None
        name = raw[pos:end]
        if not re.fullmatch(rb"@?[A-Za-z_][A-Za-z0-9_]*", name):
            return None
        if name.lower() == b"@dsp":
            if mode is not None:
                return None
            mode = struct.unpack_from("<d", raw, end + 1)[0]
        pos = end + 10
    return None


def _scale_flags(packet):
    if len(packet) < 3 or packet[:2] != b"\x0d\x04":
        return None
    pos = 3 + packet[2]
    mask = opju.property_mask(packet)
    if mask is None:
        return None
    bits = opju.property_bits(mask)
    trailing = 0
    if bits == _DAILY_SCALE:
        # This date scale stores six division options before its flags and
        # a four-byte scale parameter after them. Other anchor modes need
        # their own tick-placement evidence.
        for expected in (128, 1, 1, 0, 1, 48):
            value, pos = opju.varint(packet, pos)
            if value != expected:
                return None
        trailing = 4
    elif bits == _DIVISION_SCALE:
        trailing = 6
        # Eleven scalar values precede the scale flags in this extended record.
        for _ in range(11):
            _, pos = opju.varint(packet, pos)
    elif bits not in (_SIMPLE_SCALE, (212,)):
        return None
    flags, pos = opju.varint(packet, pos)
    if len(packet) - pos != trailing:
        return None
    return flags


def policy(raw, cartesian, dim, step, minor_count, limits, label_record):
    if cartesian is None or minor_count > 1:
        return None
    row = opju.sparse(memoryview(raw)[slice(*label_record)], 0, 39)
    if row[37] != 3 or row[38] & 63 not in (0, 3, 9, 21):
        return None
    edge = cartesian.edges.get((dim, "near"))
    scale = cartesian.scale_record(dim)
    try:
        flags = _scale_flags(scale)
        # The compact month/day layout carries its format on the label
        # record. Viewer also prints the exact high limit after weekly ticks.
        if (
            row[38] == 0x43
            and edge is None
            and (not scale or empty_break_table(scale))
            and not minor_count
            and step.is_integer()
            and 1 <= step <= 60
        ):
            interval, label = "days", "md"
        elif not isinstance(edge, Edge):
            return None
        elif row[38] & 63 == 0 and flags == 0x20000 and step == 31:
            interval, label = "month", "mdy"
        elif row[38] & 63 in (0, 9) and flags == 0x20000 and step.is_integer() and 1 <= step <= 60:
            interval = "days"
            label = "mdy_minute" if row[38] & 63 == 9 else "mdy"
        else:
            if row[38] & 63 != 21:
                return None
            if flags == 0x20040 and not minor_count:
                interval = "endpoints"
            elif flags == 0x20000 and step == 31:
                interval = "month"
            else:
                return None
            packet = edge.data_from(114)
            if packet is not None:
                pos = 0
            elif (
                (packet := edge.data_from(91)) is not None
                and not any(edge.membership[i // 8] & (1 << (i % 8)) for i in range(92, 114))
                and edge.membership[14] & 4
            ):
                # Edge property 91 is a two-scalar value before custom format 114.
                _, pos = opju.varint(packet, 0)
                _, pos = opju.varint(packet, pos)
            else:
                return None
            size, pos = opju.varint(packet, pos)
            label = {
                b"yyyy-MM-dd": "iso_date",
                b"yyyy-MM-dd HH:mm": "iso_minute",
                b"MMM\\nyyyy": "month_year",
            }.get(packet[pos : pos + size])
            # Endpoint labels can have their own time display. Viewer suppresses
            # HH:mm on the endpoint control even with that normal tick format.
            if (
                label is None
                or (interval == "endpoints" and label == "iso_minute")
                or packet[pos + size : pos + size + 1] != b"\0"
            ):
                return None
        epoch = project_epoch(raw)
    except opju.OriginFormatError:
        return None
    # Origin's historic calendar precedes the Gregorian reform. Accept dates
    # only inside the range covered by the common Gregorian renderer.
    unix = date(1970, 1, 1)
    if (
        epoch is None
        or min(limits) < epoch + (date(1582, 10, 15) - unix).days
        or max(limits) >= epoch + (date.max - unix).days + 1
    ):
        return None
    if interval == "month":
        first, last = (unix + timedelta(days=math.floor(v - epoch)) for v in sorted(limits))
        if (last.year - first.year) * 12 + last.month - first.month >= MAX_CALENDAR_MONTHS:
            return None
    return dict(
        unix_day=epoch,
        interval=interval,
        label=label,
        midpoint=bool(minor_count),
        **({"include_end": True} if label == "md" else {}),
        **({"step_days": int(step), "week_start": 0} if interval == "days" else {}),
    )
