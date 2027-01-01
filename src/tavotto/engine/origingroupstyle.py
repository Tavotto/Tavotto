"""Read the project style list referenced by the first DataPlot of a sequential group."""

import struct
from dataclasses import dataclass
from itertools import groupby

from . import opju, origintext
from .opju import OriginFormatError
from .originrowgroups import column_markers

FILL_ABOVE_CURVE = 194
FILL_BELOW_CURVE = 222
LINE_TRANSPARENCY = 156
FILL_FLAGS = 157
SEPARATE_FILL_TRANSPARENCY = 2
FILL_TRANSPARENCY = 286
SYMBOL_TRANSPARENCY = 313
OPACITY_STEPS = 255


def error_band(record):
    return record[76] == 231 and record[17] == 1


def band_transparency(record):
    if record[FILL_FLAGS] & SEPARATE_FILL_TRANSPARENCY:
        return record[FILL_TRANSPARENCY]
    return record[LINE_TRANSPARENCY]


# Pitch is measured horizontally/vertically between like strokes in page points.
# Each family has three native densities, in decreasing order of density.
_DIAGONAL_PITCHES = (5.52, 7.92, 11.76)
_STRAIGHT_PITCHES = (3.96, 5.64, 8.4)
_COLUMN_HATCH_SPACINGS = {
    symbol * density: pitch
    for symbols, pitches in (
        (("/", "\\", "x"), _DIAGONAL_PITCHES),
        (("-", "|", "+"), _STRAIGHT_PITCHES),
    )
    for symbol in symbols
    for density, pitch in zip((3, 2, 1), pitches, strict=True)
}
COLUMN_HATCHES = {0: "", **dict(enumerate(_COLUMN_HATCH_SPACINGS, start=1))}
# The grouped DataPlot palette has its own symbol order. Its index 6,
# for example, selects a left triangle. The shape stays centred on its
# native data anchor even when its bounding box is asymmetric.
GROUP_SYMBOLS = {
    1: "s",
    2: "o",
    3: "^",
    4: "v",
    5: "D",
    6: "<",
    7: ">",
    8: "h",
    9: "*",
    10: "p",
    12: "+",
    13: "x",
    14: "asterisk",
}


def group_symbol(shape, original=None):
    if shape == "*" and original and GROUP_SYMBOLS.get(_word(original, 0)) == "asterisk":
        return original
    for code, marker in GROUP_SYMBOLS.items():
        if marker == shape:
            return struct.pack("<I", code)
    raise OriginFormatError("Unsupported Origin group marker")


# The native diagonal two-colour brush uses 17 equally spaced blend factors.
# These are the brush's float32 factors in Origin Viewer's EMF+ output.
_DIAGONAL_BLEND = (
    0.0,
    0.01813412,
    0.04615724,
    0.08685140,
    0.14238362,
    0.21359591,
    0.29941067,
    0.39658847,
    0.5,
    0.60341156,
    0.70058936,
    0.78640413,
    0.85761642,
    0.91314864,
    0.95384282,
    0.98186594,
    1.0,
)


def band_gradient(record):
    if record[201] or record[206]:
        raise OriginFormatError("Unsupported native group fill brush")
    if not record[200]:
        return {}
    if record[200] != 64:
        raise OriginFormatError("Unsupported native group gradient mode")
    return {
        "band_gradient": dict(
            vector=[0, 0, 1, 1], end_color=opju.color(record, 218), blend=list(_DIAGONAL_BLEND)
        )
    }


@dataclass(frozen=True)
class IncrementActivation:
    index: int
    section_size: int
    style_size: int
    selected: int
    increments: int
    palette: int
    initial: bytes


@dataclass(frozen=True)
class StyleSlot:
    # The whole settings frame has a varint length followed by one sparse packet.
    frame: tuple[int, int, int]
    offset: int
    activate: IncrementActivation | None = None
    short: bool = False  # from a 10.4 group with a two or three word increment table

    def original(self, raw):
        if self.activate:
            at = self.offset - self.activate.palette
            return self.activate.initial[at : at + 4]
        _, start, end = self.frame
        return opju.sparse(memoryview(raw)[start:end], 0, self.offset + 4)[self.offset :]


def _word(data, at):
    if at < 0 or at + 4 > len(data):
        raise OriginFormatError("Truncated Origin group style")
    return struct.unpack_from("<I", data, at)[0]


def _block(data, at):
    size = _word(data, at)
    start = at + 4
    if size > len(data) - start:
        raise OriginFormatError("Invalid Origin group style length")
    return data[start : start + size], start + size


def _settings(raw):
    frame, start, end = opju.project_style_frame(raw)
    styles = opju.sparse_packet(
        memoryview(raw)[start:end],
        opju.MAX_PROJECT_STYLES,
        oversized="Oversized Origin project styles",
        invalid="Incomplete Origin project styles",
    )
    return (frame, start, end), styles


def _style_lists(raw, owners, *, streaming=False):
    """Read the requested live bindings in a single pass over the project packet."""
    frame = opju.project_style_frame(raw, streaming=streaming)
    packet = memoryview(raw)[frame[1] : frame[2]]
    tokens = opju.sparse_tokens(packet)
    pos = end = first = last = 0
    remaining = opju.MAX_PROJECT_STYLES

    def read(at, size):
        # Skip unrelated settings by their declared extents. Only inflate the
        # directory entries and requested palettes, within one shared budget.
        nonlocal pos, end, first, last, remaining
        remaining -= size
        if remaining < 0:
            raise OriginFormatError("Oversized Origin project styles")
        while last <= at:
            try:
                pos, end, first, last = next(tokens)
            except StopIteration:
                raise OriginFormatError("Incomplete Origin project styles") from None
        return memoryview(opju.sparse(packet, pos, at - first + size))[at - first :]

    if read(0, 12) != struct.pack("<3I", 8, 4096, 8):
        raise OriginFormatError("Unknown Origin project style version")
    at = 12
    for index in range(4):
        head = read(at, 12)
        if head[:8] != struct.pack("<2I", 4096, index):
            raise OriginFormatError("Invalid Origin project settings directory")
        start = at + 28
        at = start + _word(head, 8)
    stop = at
    head = read(start, 16)
    if start + 16 > stop or head[:8] != struct.pack("<2I", 0x11111128, 0x10000):
        raise OriginFormatError("Missing Origin group style list")
    at = start + 16
    found = {}
    for _ in range(_word(head, 8)):
        entry = read(at, 56)
        if entry[:24] != struct.pack(
            "<6I", 0x1111112C, 0x11111126, 0x10000, 32, 0x11111127, 0x10000
        ):
            raise OriginFormatError("Unsupported Origin group style binding")
        owner = _word(entry, 24)
        size = _word(entry, 52)
        at += 56
        if at + size + 8 > stop:
            raise OriginFormatError("Truncated Origin group style binding")
        if owner in owners and owner not in found and not any(entry[28:52]):
            # Later bindings of the same UID can be obsolete defaults.
            found[owner] = frame, read(at, size), at, start - 20
            if len(found) == len(owners):
                break
        at += size + 8
    if len(found) != len(owners):
        raise OriginFormatError("Unresolved Origin group style identity")
    # Check the full encoded extent, including the suffix after the last match.
    for _, end, _, last in tokens:
        pass
    if end != len(packet) or last < stop:
        raise OriginFormatError("Incomplete Origin project styles")
    if not streaming and last > opju.MAX_PROJECT_STYLES:
        raise OriginFormatError("Oversized Origin project styles")
    return found


def sequential_group(curves):
    """A single head followed only by members of the same group."""
    for i, curve in enumerate(curves):
        if curve[0][6] & 48 != (16 if i else 32):
            return False
    return bool(curves)


def _solid_scatter(curves):
    return all(
        r[76] == 201
        and not r[24]
        and not r[28]
        and r[302:306] == opju.AUTO_COLOR
        and r[306:310] != opju.AUTO_COLOR
        for r, *_ in curves
    )


_SCATTER_SELECTORS = ((3, 4), (4, 3))


def _flat_slots(raw, curves, lists):
    # Flat lines use the stroke palette. A hollow scatter uses only the edge
    # palette, a filled one also owns a shape selector. All three have one ink.
    head = curves[0][0]
    selectors = ((0,),) if head[76] == 200 else ((4,),) if head[24] else _SCATTER_SELECTORS
    slots = _sequential_slots(raw, curves, selectors, line_styles=lists)
    return {
        (i, "color" if prop == "markeredgecolor" else prop): value
        for (i, prop), value in slots.items()
    }


def independent_pens(curves, locations):
    """Return the physical member records selected by the group leader."""
    return {
        locations[i]
        for head, end in _groups(curves)
        if curves[head][0][27] & 16
        for i in range(head, end)
    }


def independent_scatter_group(curves):
    """The leader selects independent pens, including when the group fills the layer."""
    return (
        len(curves) > 1
        and curves[0][0][27] & 16
        and sequential_group(curves)
        and _solid_scatter(curves)
    )


def _short_table(style):
    """Whether the group has 10.4's own two or three word increment table.

    A re-saved 23-list group also carries 31 lists, but keeps its long table.
    """
    at = 16
    for _ in range(31):
        _, at = _block(style, at)
    _, at = _block(style, at)  # selectors
    increments, _ = _block(style, at + 4)  # skip the native group flags
    return len(increments) in (8, 12)


def _short_scatter_group(raw, curves):
    """A 10.4 scatter group: every point set draws its head's symbol (black if automatic).

    The group advances the line colour, which a scatter does not paint, and ignores
    the members' own colour and shape.
    """
    head = curves[0][0]
    uid = _word(head, 386)
    if (
        not uid
        or head[24]
        or head[302:306] != opju.AUTO_COLOR
        or any(r[76] != 201 for r, *_ in curves)
    ):
        return {}
    lists = _style_lists(raw, {uid}, streaming=True)
    style = lists[uid][1]
    if (_word(style, 4), _word(style, 12)) != (0x10004, 31):
        return {}
    if not _short_table(style):
        opju.note_resaved_layout("long group table")
        return {}
    _sequential_slots(raw, curves, ((0,),), line_styles=lists)
    shape = opju.MARKERS.get(head[23])
    if shape is None:
        raise OriginFormatError("Unsupported Origin marker")
    ink = "#000000" if head[306:310] == opju.AUTO_COLOR else opju.color(head, 306)
    return {
        (i + 1, prop): (value, None)
        for i in range(len(curves))
        for prop, value in (("color", ink), ("marker", shape))
    }


def linked_symbols(raw, curves, *, scatter_groups=False, layout=None, detailed=True):
    """Resolve the project-owned inks and marker shapes for a sequential plot group."""
    sequential = sequential_group(curves)
    if sequential and len(curves) > 1 and (shared := _short_scatter_group(raw, curves)):
        return shared
    if (
        detailed
        and sequential
        and len(curves) > 1
        and not curves[0][0][27] & 16
        and curves[0][0][24] in (2, 5)
        and all(r[76] == 202 for r, *_ in curves)
    ):
        # A cross or dot belongs to the head. Only the selected line or
        # outline and shape lists can override its pens.
        return _sequential_slots(raw, curves, ((0,), (0, 3), *_SCATTER_SELECTORS), detailed=True)
    if scatter_groups and sequential and len(curves) > 1 and _solid_scatter(curves):
        uid = _word(curves[0][0], 386)
        return _flat_slots(raw, curves, _style_lists(raw, {uid}, streaming=True))
    # Solid symbols can advance a separate ink list alongside the line
    # palette. Only the leader switches to outlined symbols on a split.
    if (
        sequential
        and len(curves) > 1
        and not (head := curves[0][0])[27] & 16
        and head[24] in (0, 1)
        and all(r[76] == 202 and r[306:310] != opju.AUTO_COLOR for r, *_ in curves)
        and not any(r[24] for r, *_ in curves[1:])
    ):
        if not scatter_groups:
            if layout is not None:
                layout["archived_scatter_groups"] = True
            return {}
        return _sequential_slots(
            raw,
            curves,
            ((0, 4, 3, 5),) if head[24] else ((0, 4, 3),),
            solid_symbols=True,
            line_styles=_style_lists(raw, {_word(head, 386)}, streaming=True),
        )
    if sequential and all(r[76] == 202 and r[24] == 1 for r, *_ in curves):
        return _sequential_slots(raw, curves, (), group_flags=3, outlined=True)
    # Independent symbols can inherit the connecting line's ink without a
    # project increment list. Keep plot-group and standalone owners distinct.
    if not any(
        r[76] == 202
        and r[18] != 0x65
        and r[306:310] == opju.AUTO_COLOR
        and not opju.independent_symbol(r)
        for r, *_ in curves
    ):
        return {}
    if not sequential or any(
        r[76] != 202 or r[24] or r[302:310] != opju.AUTO_COLOR * 2 for r, *_ in curves
    ):
        raise OriginFormatError(
            "Unsupported Origin line and symbol colour binding: symbol colours set apart "
            "from the line colours cannot be restored yet",
            code="origin_symbol_colour_binding",
        )
    return _sequential_slots(raw, curves, ((0,), (0, 3)), solid_symbols=True)


def _groups(curves):
    """Each head owns only its immediately following member records."""
    for head, (record, *_) in enumerate(curves):
        if record[6] & 48 == 32:
            end = head + 1
            while end < len(curves) and curves[end][0][6] & 48 == 16:
                end += 1
            yield head, end


def flat_pens(raw, curves, styles, *, symbols, layout=None):
    """Resolve each flat group's live pen, even beside a different type of plot."""
    if styles:
        return {}
    # Only line/hollow-symbol layers use the flat stroke table. Filled
    # scatter groups can sit beside error bars or independent DataPlots.
    # An attached band has its own brush outside the parent pen group.
    flat = all(
        not r[28]
        and (
            r[76] == 200
            or (
                symbols
                and r[76] == 201
                and r[24] == 1
                and r[302:306] == opju.AUTO_COLOR
                and r[306:310] != opju.AUTO_COLOR
            )
        )
        for r, *_ in curves
        if not (symbols and error_band(r) and not r[6] & 48)
    )
    groups = [
        (a, b)
        for a, b in _groups(curves)
        if b > a + 1 and not curves[a][0][27] & 16 and (flat or _solid_scatter(curves[a:b]))
    ]
    if not groups:
        return {}
    if not symbols and not flat:
        # Preserve the binding of an older panel until the whole group can
        # be previewed with its shared pen and native plot order.
        if layout is not None:
            layout["archived_scatter_groups"] = True
        return {}
    uids = {_word(curves[a][0], 386) for a, b in groups}
    if not all(uids) or len(uids) != len(groups):
        raise OriginFormatError("Ambiguous Origin pen group identity")
    lists = _style_lists(raw, uids, streaming=True)
    heads = {}
    for head, end in groups:
        members = curves[head:end]
        kind = members[0][0][76]
        if any(r[76] != kind for r, *_ in members):
            raise OriginFormatError("Different plot types in one native pen group")
        heads.update(dict.fromkeys(range(head + 1, end + 1), head))
        for (i, prop), value in _flat_slots(raw, members, lists).items():
            styles[head + i, prop] = value
    return heads


def spectrum_colors(raw, curves, grouped):
    """Return live palette slots and group edit mode. A subgroup restarts its palette."""
    if not sequential_group(curves) or any(r[76] != 200 or r[28] == 2 for r, *_ in curves):
        return {}, None
    indices = range(len(curves))
    if grouped:
        offsets = (opju.plot_y_offset(r) for r, *_ in curves)
        indices = [rank for _, group in groupby(offsets) for rank, _ in enumerate(group)]
    return _group_slots_with_mode(
        raw, curves, ((0,),), spectrum_indices=indices, spectrum_subgroups=grouped
    )


def reference_stems(raw, curves):
    """Resolve the independent marker palette of a stacked drop-line group."""
    if not curves or not all(r[76] == 201 for r, *_ in curves) or not curves[0][0][28]:
        return {}
    head = curves[0][0]
    if (
        not sequential_group(curves)
        or head[28] != 1
        or any(head[160:164])
        or any(r[24] or r[302:306] != opju.AUTO_COLOR for r, *_ in curves)
    ):
        raise OriginFormatError("Unsupported stacked drop-line group or pen")
    return _sequential_slots(raw, curves, ((4, 3),), group_flags=5)


def _sequential_slots(raw, curves, supported, **options):
    slots, _ = _group_slots_with_mode(raw, curves, supported, **options)
    return slots


def _selector_tail(size):
    """Version 4 selectors append a counted block with a zero-filled payload."""
    return struct.pack("<5I", 0, 12 + size, 1, 2, size) + bytes(size)


# What a re-save appends after a group block that had no trailer (version 0x10001).
_RESAVE_TRAILER = struct.pack("<3I", 0, 4, 0)


def _resaved_trailer(style, at):
    """Whether the block after the increment tables ends with a version 4 trailer."""
    _, at = _block(style, at + 4)  # increments
    _, at = _block(style, at)  # subgroups
    name, tail = _block(style, at)
    # The name is the group's own subgrouping text, such as "<auto>" or a size.
    return bytes(name[-1:]) == b"\0" and style[tail:] in (
        _RESAVE_TRAILER,
        _selector_tail(0),
        _selector_tail(5),
        _selector_tail(8),
    )


def _line_indices(mode, colors, count):
    """Assign each curve to a physical palette slot, including shared slots."""
    if colors and count >= 2:
        if mode == 1:
            return [i % colors for i in range(count)]
        if mode == 2:
            # Include both endpoints and round half-slots towards the next ink.
            span = count - 1
            return [(i * (colors - 1) + span // 2) // span for i in range(count)]
        if mode == 3 and colors >= count:
            # Native bins round in two steps. For 12 lines in 256 colours,
            # curve 8 uses slot 159 instead of the exact midpoint 160.
            step = colors / count
            return [int(i * step + step / 2) for i in range(count)]
    raise OriginFormatError("Unsupported Origin line palette increment")


def _group_slots_with_mode(
    raw,
    curves,
    supported,
    *,
    group_flags=None,
    column_group=False,
    stack_groups=(),
    outlined=False,
    solid_symbols=False,
    detailed=False,
    binned_fill=False,
    waterfall=False,
    group_fill=False,
    spectrum_indices=None,
    line_styles=None,
    spectrum_subgroups=False,
    depth_palette=None,
):
    uid = _word(curves[0][0], 386)
    if not uid or any(_word(r, 386) for r, *_ in curves[1:]):
        raise OriginFormatError("Ambiguous Origin group style identity")
    bindings = _style_lists(raw, {uid}) if line_styles is None else line_styles
    frame, style, start, section_size = bindings[uid]
    version, count = _word(style, 4), _word(style, 12)
    early_flat = (
        (version, count) == (0x10001, 17)
        and opju.early_layout(raw)
        and (
            solid_symbols
            or (line_styles is not None and supported in (((0,),), _SCATTER_SELECTORS))
        )
    )
    if (
        style[:4] != struct.pack("<I", 0x1111112C)
        or version not in (0x10001, 0x10004)
        or _word(style, 8)
        or (
            count != 23
            and (version, count) != (0x10004, 31)
            and not early_flat
            and (line_styles is None or (version, count) != (0x10001, 19))
        )
    ):
        raise OriginFormatError("Unknown Origin increment list")
    at = 16
    lists = []
    for _ in range(count):
        values, end = _block(style, at)
        lists.append((at + 4, values))
        at = end
    selected_at = at
    selected, at = _block(style, at)
    if len(selected) % 4:
        raise OriginFormatError("Unsupported Origin group increments")
    active = tuple(v[0] for v in struct.iter_unpack("<I", selected))
    if outlined:
        if not active or active[0] != 0 or active != tuple(i for i in (0, 3, 4, 5) if i in active):
            raise OriginFormatError("Unsupported outlined symbol group increments")
    elif active not in supported and not (early_flat and supported == ((0,),) and not active):
        raise OriginFormatError("Unsupported Origin group increments")
    patterned = column_group and active == (1, 6)
    symbol_tops = column_group and active == (4, 1, 3)
    column_tops = column_group and (12 in active or symbol_tops)
    flags = _word(style, at)
    # Origin 2027 (10.4) group block, against the 23-list form:
    #   +4   version 0x10004 (both exist; only this one carries 31 lists)
    #   +12  list count 31: lists 23..30 are appended. A default group selects
    #        list 0 or 1 only, so none of the appended lists is ever read.
    #   end  increment table of 8 or 12 bytes (was one word per list): word i is 1
    #        when list i advances. Subgroup table is all zero, flags are 5.
    # Anything else in the block still refuses.
    # The closing selector block tells it apart from an older 31-list group that
    # happens to pad its increment table to the same size.
    short = (
        (version, count) == (0x10004, 31)
        and _word(style, at + 4) in (8, 12)
        and style[-len(_selector_tail(8)) :] == _selector_tail(8)
        and active in ((0,), (0, 1))
    )
    # Origin 2027 re-saving an older project, against the 23-list form:
    #   +4   version 0x10004, +12 list count 31: lists 23..30 are appended
    #   end  the increment table keeps the old layout; after the group name
    #        comes a version 4 trailer. Flags become 5.
    # Active selectors all point below 23, so the appended lists are never read.
    upgraded = (
        (version, count) == (0x10004, 31)
        and not short
        and line_styles is None
        and _resaved_trailer(style, at)
        and all(i < 23 for i in active)
    )
    # A block that ended with no trailer may now end with the appended one.
    resaved_end = (b"", _RESAVE_TRAILER) if upgraded else (b"",)

    def ends_with(at, expected):
        tail = bytes(style[at:])
        if upgraded and tail == expected + _RESAVE_TRAILER:
            opju.note_resaved_layout("group block trailer")
        return tail in [expected + extra for extra in resaved_end]

    if short:
        group_flags = 5
    elif upgraded:
        if flags != 5:
            raise OriginFormatError("Unsupported native group editing mode")
        opju.note_resaved_layout("group increment block")
        group_flags = 5
    elif count == 31 and line_styles is None:
        raise OriginFormatError("Unknown Origin increment list")
    elif column_group:
        group_flags = 5 if active == (1,) or patterned or column_tops else 3
    elif spectrum_indices is not None or line_styles is not None:
        group_flags = (3, 5)
    if group_flags is not None and flags not in (
        group_flags if isinstance(group_flags, tuple) else (group_flags,)
    ):
        raise OriginFormatError("Unsupported native group editing mode")
    increments_at = at + 8
    increments, at = _block(style, at + 4)  # skip the native group flags
    subgroups, at = _block(style, at)
    slots_by_field = {}
    if short:
        # Only what the 10.4 controls show: colour (and column fill) advance by
        # one, every other field follows the group's head. The eight appended
        # lists are never selected here, so their contents are not read.
        name, tail = _block(style, at)
        if (
            outlined
            or waterfall
            or binned_fill
            or group_fill
            or spectrum_indices is not None
            or depth_palette is not None
            or name not in (b"\0", b"<auto>\0")
            or style[tail:] != _selector_tail(8)
            or subgroups != bytes(len(increments))
            or [v[0] for v in struct.iter_unpack("<I", increments)]
            != [int(i in active) for i in range(len(increments) // 4)]
        ):
            raise OriginFormatError("Unsupported Origin 10.4 group increments")
    elif early_flat and solid_symbols:
        # Early line + symbol groups share the stroke palette. With no
        # subgroups the two active selectors advance together.
        name, tail = _block(style, at)
        if (
            active != (0, 3)
            or flags != 3
            or increments != struct.pack("<4I", 1, 0, 0, 1)
            or subgroups
            or name != b"<auto>\0"
            or tail != len(style)
        ):
            raise OriginFormatError("Unsupported Origin line and symbol grouping")
        subgroups = bytes(len(increments))
    elif solid_symbols and 4 in active:
        name, tail = _block(style, at)
        suffixes = (
            (b"",) if version == 0x10001 else (struct.pack("<3I", 0, 4, 0), _selector_tail(0))
        )
        if name != b"<auto>\0" or style[tail:] not in suffixes:
            raise OriginFormatError("Unsupported Origin line and symbol grouping")
    elif line_styles is not None and len(active) <= 1:
        name, tail = _block(style, at)
        # A single colour selector can be followed by unused increment
        # slots. Only whole, empty slots within the declared list are padding.
        if active == (0,) and subgroups == bytes(4) and 4 < len(increments) <= count * 4:
            if len(increments) % 4 == 0 and not any(increments[4:]):
                increments = increments[:4]
        # The selector trailer belongs to the file version. A flat group
        # can carry an explicit all-zero subgroup table in either version.
        suffixes = (
            (b"",)
            if version == 0x10001
            else (
                struct.pack("<3I", 0, 4, 0),
                _selector_tail(0),
                _selector_tail(5),
                _selector_tail(8),
                struct.pack("<5I2x2I2x", 0, 24, 2, 2, 2, 13, 2),
            )
        )
        if (
            name not in (b"\0", b"<auto>\0")
            or (not subgroups and name != b"<auto>\0")
            or len(increments) not in (4, 68, 72)
            or style[tail:] not in suffixes
        ):
            raise OriginFormatError("Unsupported Origin line grouping")
        subgroups = subgroups or bytes(4)
        if not active:
            # Without a selected property the old increment array is dormant.
            if flags != 3 or len(subgroups) != len(increments) or any(subgroups):
                raise OriginFormatError("Unresolved shared Origin group settings")
            return {}, flags
        (index,) = active
        slots_by_field[index] = _line_indices(
            _word(increments, 4 * index), len(lists[index][1]) // 4, len(curves)
        )
    elif spectrum_indices is not None:
        expected = struct.pack("<I", int(spectrum_subgroups)) + bytes(max(0, len(subgroups) - 4))
        if subgroups != expected:
            raise OriginFormatError("Unsupported spectrum palette subgroup increment")
    if depth_palette is not None:
        name, tail = _block(style, at)
        if name != b"<auto>\0" or style[tail:] != _selector_tail(8) or active != (0,) or flags != 5:
            raise OriginFormatError("Unresolved worksheet subgroup palette")
        _, colors = lists[0]
        if not 0 < len(colors) <= 4096 or len(colors) % 4:
            raise OriginFormatError("Invalid worksheet subgroup palette")
        depth_palette.extend(opju.color(colors, i) for i in range(0, len(colors), 4))
    if patterned:
        name, at = _block(style, at)
        if (
            name != b"<auto>\0"
            or style[at:] != _selector_tail(0)
            or subgroups != struct.pack("<7I", 0, 1, 0, 0, 0, 0, 2)
            or len(stack_groups) != len(curves)
        ):
            raise OriginFormatError("Unsupported native patterned stack grouping")
    elif column_tops:
        selector, at = _block(style, at)
        size = bytes(selector[:-1])
        if (
            selector[-1:] != b"\0"
            or not 0 < len(size) <= 8
            or not size.isdigit()
            or int(size) < len(curves)
            or style[at:] != _selector_tail(8 if symbol_tops else 0)
        ):
            raise OriginFormatError("Unsupported native column-top subgroup selector")
    elif (
        not short
        and (outlined or (column_group and active != (1,)))
        and not ends_with(at, b"\x01\0\0\0\0")
    ):
        raise OriginFormatError("Unsupported indexed column subgroup settings")
    if column_group and active == (1,) and not short:
        name, at = _block(style, at)
        single_stack = name == b"<auto>\0" and style[at:] == _selector_tail(8)
        if single_stack:
            if subgroups or increments != struct.pack("<2I", 0, 1):
                raise OriginFormatError("Unsupported automatic column stack increments")
        else:
            selector, trailer = (
                (b"\0", _selector_tail(0))
                if curves[0][0][76] == 213
                else (b"<auto>\0", struct.pack("<3I", 0, 4, 0))
            )
            if name != selector or style[at:] != trailer:
                raise OriginFormatError("Unsupported native worksheet subgroup selector")
    else:
        single_stack = False
    if active == (18,) and len(subgroups) == 14 * 4 and len(increments) == 19 * 4:
        # Histogram palettes append fill properties to an older subgroup table.
        if any(subgroups) or not ends_with(at, bytes.fromhex("01000000 00")):
            raise OriginFormatError("Unsupported histogram palette grouping")
        subgroups = bytes(len(increments))
    if waterfall:
        name, tail = _block(style, at)
        suffix = _selector_tail(8 if active == (1,) else 0)
        if name != b"<auto>\0" or style[tail:] != suffix or any(subgroups):
            raise OriginFormatError("Unsupported spatial waterfall group settings")
    if not active and len(subgroups) != len(increments):
        # Shared styles can omit the subgroup table when every increment is inert.
        name, tail = _block(style, at)
        if (
            any(increments)
            or subgroups
            or name != b"<auto>\0"
            or (not waterfall and not ends_with(tail, b""))
        ):
            raise OriginFormatError("Unresolved shared Origin group settings")
        return {}, flags
    if (
        (not single_stack and len(subgroups) != len(increments))
        or (spectrum_indices is None and not patterned and any(subgroups))
        or any(
            _word(increments, index * 4) != (3 if binned_fill or (waterfall and index == 0) else 1)
            for index in active
            if index not in slots_by_field
        )
    ):
        raise OriginFormatError("Origin group requires non-sequential style increments")
    if binned_fill and not ends_with(at, b"\x07\0\0\0<auto>\0"):
        raise OriginFormatError("Unsupported binned fill palette")
    fields = {}
    head = curves[0][0]
    defaults = {}
    if (column_group or group_fill) and 0 in active:
        defaults[1] = bytes(head[194:198])
    if group_fill and 1 in active and 0 not in active:
        defaults[0] = bytes(head[210:214])
    if (solid_symbols or outlined or detailed) and 3 not in active:
        # Activating a dormant list must preserve the leader's shape on
        # every unedited sibling, even when its plot code differs.
        shape = "asterisk" if head[23] == 8 else opju.MARKERS.get(head[23])
        defaults[3] = group_symbol(shape)
    if outlined:
        defaults.update({4: bytes(head[306:310]), 5: bytes(head[302:306])})
    properties = {
        0: "color",
        1: "facecolor",
        3: "marker",
        4: "markeredgecolor",
        5: "markerfacecolor",
        6: "hatch",
        12: "linecolor",
        18: "facecolor",
    }
    if patterned:
        # Fill advances within each worksheet subgroup. Hatch advances between
        # subgroups. Several DataPlots address the same physical palette slot.
        group_order = {}
        members = []
        for name in stack_groups:
            members.append(group_order.get(name, 0))
            group_order[name] = members[-1] + 1
        ranks = {name: rank for rank, name in enumerate(group_order)}
        slots_by_field = {1: members, 6: [ranks[name] for name in stack_groups]}
    for index, prop in properties.items():
        activate = None
        # A solid symbol initially paints both surfaces with the outline
        # colour from its own slot, including differently coloured siblings.
        solid_fill = solid_symbols and index == 5 and 4 in active
        if index not in active and index not in defaults and not solid_fill:
            continue
        offset, values = lists[index]
        indices = slots_by_field.get(index, spectrum_indices)
        required = max(indices) + 1 if indices is not None else len(curves)
        if len(values) % 4 or (index in active and len(values) < 4 * required):
            raise OriginFormatError("Origin group increments reuse a style slot")
        if index not in active and short:
            # The table is too short to switch this list on, and Origin ignores a
            # member's own setting: every plot shows the head's, with no slot.
            if index == 3:
                fields.update(
                    {
                        (i + 1, prop): (GROUP_SYMBOLS[_word(defaults[3], 0)], None)
                        for i in range(len(curves))
                    }
                )
                continue
            raise OriginFormatError("Missing native group increment field")
        if index not in active:
            if len(increments) < (index + 1) * 4:
                raise OriginFormatError("Missing native group increment field")
            initial = (
                bytes(lists[4][1][: 4 * len(curves)])
                if solid_fill
                else defaults[index] * len(curves)
            )
            activate = IncrementActivation(
                index,
                section_size,
                start - 4,
                start + selected_at,
                start + increments_at,
                start + offset,
                initial,
            )
            values = initial
        for i in range(len(curves)):
            if binned_fill or (waterfall and index == 0):
                # Binned increment samples the midpoint of each equal palette interval.
                at = 4 * ((2 * i + 1) * (len(values) // 4) // (2 * len(curves)))
            else:
                at = (indices[i] if indices is not None else i) * 4
            if index in (1, 4, 5) and index in defaults and values[at : at + 4] == opju.AUTO_COLOR:
                # Automatic column fills and symbol outlines track their series.
                # The open symbol's automatic interior is white.
                value = "#FFFFFF" if index == 5 else None
            elif prop == "hatch":
                code = _word(values, at)
                if code not in COLUMN_HATCHES:
                    raise OriginFormatError("Unsupported native column hatch")
                value = COLUMN_HATCHES[code]
            elif prop != "marker":
                value = opju.color(values, at)
            else:
                code = _word(values, at)
                if code not in GROUP_SYMBOLS or (code == 14 and not (solid_symbols or outlined)):
                    raise OriginFormatError("Unsupported Origin group marker")
                value = GROUP_SYMBOLS[code]
            fields[i + 1, prop] = value, StyleSlot(frame, start + offset + at, activate, short)
    return fields, flags


def _note_group_fill(body, child):
    if child is not None and opju.plot_style_version(body, child[0]) == 0x7C:
        opju.note_resaved_layout("group fill settings")


def linked_bands(raw, curves, locations, stop, *, stacked=False):
    """Resolve the fill target and increment lists owned by each filled-line group."""
    targets = {}
    styles = {}
    stack_leader = None
    independent = set()
    for head, end in _groups(curves):
        if curves[head][0][28] != 2:
            continue
        members = curves[head:end]
        if not stacked and members[0][0][27] & 16 and not members[-1][0][28]:
            # Like independent lines, each plot owns its pen. A single brush
            # fills to the next plot even where the two boundaries cross.
            for j in range(head, end - 1):
                r = curves[j][0]
                if not r[28]:
                    continue
                _, body = opju.plot_settings(raw, locations[j][1], locations[j + 1][0])
                child = opju.plot_settings_child(body, len(body), 0x68)
                _note_group_fill(body, child)
                if (
                    r[76] != 200
                    or r[28] != 2
                    or r[30] != 80
                    or r[FILL_FLAGS] != 14
                    or not child
                    or _word(body, child[0] + 231) not in (0, 64)
                    or _word(body, child[0] + 235)
                ):
                    raise OriginFormatError("Unresolved independent fill destination")
                independent.add(j + 1)
            continue
        if (
            stacked
            and head == 0
            and end == len(curves)
            and len(members) > 1
            and members[-1][0][28] == 0
        ):
            if any(p[76] != 200 or p[30] != 80 for p, *_ in members) or any(
                p[28] != 2 for p, *_ in members[:-1]
            ):
                raise OriginFormatError("Unsupported stacked fill group")
            stack_leader = opju.plot_settings(raw, locations[head][1], locations[head + 1][0])
            _, packet = stack_leader
            child = opju.plot_settings_child(packet, len(packet), 0x54)
            _note_group_fill(packet, child)
            if child is None or _word(packet, child[0] + 235):
                raise OriginFormatError("Unsupported stacked fill destination")
            for i in range(len(members) - 1):
                targets[i + 1] = (head, i + 1)
            styles.update(
                _sequential_slots(raw, members, ((1, 0),), group_flags=3, binned_fill=True)
            )
            continue
        if any(p[76] != 200 or p[28] != 2 or p[30] != 80 for p, *_ in members):
            raise OriginFormatError("Unsupported native fill group")
        limit = locations[head + 1][0] if head + 1 < len(curves) else stop
        _, body = opju.plot_settings(raw, locations[head][1], limit)
        child = opju.plot_settings_child(body, len(body), 0x74)
        _note_group_fill(body, child)
        if child is None:
            raise OriginFormatError("Unknown native group fill target settings")
        distance = _word(body, child[0] + 235)
        if distance and head + distance >= len(curves):
            raise OriginFormatError("Origin group fill target lies outside its layer")
        # An explicit destination is common to the entire group. Zero fills each
        # member to the next member, ending at the last member of this group.
        for idx in range(head, end):
            target = head + distance if distance else min(idx + 1, end - 1)
            targets[idx + 1] = (head, target)
        for (i, prop), slot in _sequential_slots(raw, members, ((1, 0),), group_flags=5).items():
            styles[head + i, prop] = slot
    if any(
        r[6] & 48 and r[28] == 2 and i not in targets and i not in independent
        for i, (r, *_) in enumerate(curves, 1)
    ):
        raise OriginFormatError("Unresolved native fill group controller")
    return targets, styles, stack_leader, independent


def column_scale_owners(raw, locations, stop, *, secondary="right"):
    """The per-plot settings own the ordinate; its header keeps a drawing cache."""
    owners, _ = opju.plot_ordinates(
        raw, locations, stop, {0: None, 8: "axis", 24: secondary}, "Unknown column ordinate binding"
    )
    if set(owners) == {None}:
        return []
    if set(owners) != {"axis", secondary}:
        raise OriginFormatError("Unresolved dual-axis column grouping")
    return owners


def archived_column_brush(series, archived, requested):
    """Recover the original width and pitch contract of an archived column chart."""
    stack = series.get("indexed_stack", {})
    if (
        "span_steps" in stack
        and "span_steps" not in archived.get("indexed_stack", {})
        and "span_steps" not in requested.get("indexed_stack", {})
    ):
        series = {**series, "indexed_stack": {k: v for k, v in stack.items() if k != "span_steps"}}
    style = series.get("style", {})
    pitches = style.get("hatch_spacing_pt")
    original = archived.get("style", {}).get("hatch_spacing_pt")
    if (
        isinstance(pitches, dict)
        and type(original) in (float, int)
        and original == pitches.get("/") == pitches.get("\\")
        and requested.get("style", {}).get("hatch_spacing_pt") == original
    ):
        return {**series, "style": {**style, "hatch_spacing_pt": original}}
    return series


def archived_row_label_axis(axis, archived, series):
    """Older indexed stacks formatted their own X column at integer row positions."""
    binding = axis.get("row_tick_labels", {})
    if "row_tick_labels" in archived or set(binding) != {"x"}:
        return axis
    source = binding["x"]
    column = source.get("column") if isinstance(source, dict) else source
    indexed = [s["x"] for s in series if s["axes"] == axis["id"] and "indexed_stack" in s]
    if not indexed or any(name != column for name in indexed):
        return axis
    return {k: v for k, v in axis.items() if k != "row_tick_labels"}


def column_groups_from_comments(layer, scale_owners):
    return not scale_owners and bool(layer[104] & 32 and layer[254] & 64)


def uses_row_positions(record, x_source, tick_column):
    # A plot can use row positions independently of its labels. A matching
    # worksheet tick source also selects rows, even with the plot bit clear.
    if x_source is not None and x_source == tick_column:
        return True
    if len(record) <= opju.COLUMN_ROW_X_OFFSET:
        raise OriginFormatError("Missing native column position source")
    return bool(record[opju.COLUMN_ROW_X_OFFSET] & opju.COLUMN_ROW_X_FLAG)


def indexed_columns(raw, curves, labels, tick_column, layer, *, scale_owners=None):
    """Resolve row-indexed columns and their native grouping and ink owners."""
    if len(layer) <= 254:
        raise OriginFormatError("Incomplete indexed column layer settings")
    if not sequential_group(curves):
        raise OriginFormatError("Unresolved Origin column style group")
    groups = []
    x_source = curves[0][1]
    data_positions = [not uses_row_positions(r, x_source, tick_column) for r, *_ in curves]
    for index, (r, xcol, ycol, first, last) in enumerate(curves):
        if (
            r[76] not in (203, 213)
            or r[76] != curves[0][0][76]
            or not xcol
            or xcol != x_source
            or (first, last) != curves[0][3:]
            or first != 0
            or r[200:202] != bytes(2)
        ):
            raise OriginFormatError("Unsupported indexed Origin column geometry")
        if layer[104] & 32 and layer[254] & 64:
            group = (
                labels(ycol)[1][3]
                if column_groups_from_comments(layer, scale_owners)
                else scale_owners[index]
            )
            if not group:
                raise OriginFormatError("Missing native column subgroup label")
            groups.append(group)
    # The leading DataPlot owns the full cluster span in 1/5000 of a row.
    # Its float width at 47 is a drawing cache: changing it alone leaves the
    # native geometry unchanged, as does changing only a follower's width.
    span = opju.uint16(curves[0][0], opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS
    if not layer[104] & 32:
        groups = [str(i) for i in range(len(curves))]
    elif not layer[254] & 64:
        groups = ["1"] * len(curves)
    paints = _sequential_slots(
        raw,
        curves,
        ((1,), (0,), (0, 1), (1, 6), (0, 12, 3), (0, 1, 12, 3), (12, 1, 3), (4, 1, 3)),
        column_group=True,
        stack_groups=groups,
    )
    if (1, "color") in paints and layer[104] & 32:
        raise OriginFormatError("Unsupported stacked column outline group")
    if not 0 < span <= 1:
        raise OriginFormatError("Invalid saved column cluster width")
    stacks = [dict(group=group, span=span, span_steps=opju.COLUMN_SPAN_STEPS) for group in groups]
    rows_overpaint = curves[0][0][76] == 203 and any(data_positions)
    for stack, actual in zip(stacks, data_positions, strict=True):
        if actual:
            stack["x_mode"] = "data"
        if rows_overpaint:
            stack["paint_order"] = "row"
    return stacks, paints


def bind_column_opacity(item, pen, remember):
    """Expose the native brush once, including its error strokes and connectors."""
    if pen is None:
        return
    source, header, span, offset = pen
    style = item["style"]
    style["alpha_steps"] = OPACITY_STEPS
    if item["id"] == source:
        style["alpha"] = (OPACITY_STEPS - header[offset]) / OPACITY_STEPS
    else:
        style.pop("alpha", None)
        item.setdefault("style_sources", {})["alpha"] = source
    remember("series:" + item["id"], "alpha", span, offset, "shared_bar_opacity")


def column_body(
    i,
    sid,
    head,
    record,
    controller,
    paints,
    owners,
    remember,
    *,
    shared_outline,
    controls_visibility,
    edge_scale,
):
    """Read indexed fills per member and link pens controlled by the first plot."""
    owner = "series:" + sid
    # 柱框线与坐标轴线一样随图层缩放；Origin 2027 导出声明的线宽即缩放后的值。
    style = {"linewidth": origintext.page_points(opju.uint16(head, 208) / 500, edge_scale)}
    pigment, slot = paints[i, "facecolor"]
    remember(owner, "facecolor", record, (194, slot), "group_color")
    if (i, "color") in paints:
        style["edgecolor"], outline = paints[i, "color"]
        remember(owner, "edgecolor", record, (210, outline), "group_color")
        # 10.4 leaves the flag byte clear on a default column. Both transparencies
        # are then zero, so there is no opacity whose meaning would be open.
        plain = outline.short and not any(
            head[at] for at in (FILL_FLAGS, FILL_TRANSPARENCY, LINE_TRANSPARENCY)
        )
        if not plain and head[FILL_FLAGS] != 12:
            raise OriginFormatError("Unsupported indexed column brush settings")
        style["fill_opacity"] = (OPACITY_STEPS - head[FILL_TRANSPARENCY]) / OPACITY_STEPS
        if pigment is None:
            style["face_tint"] = 65
        else:
            style["facecolor"] = pigment
    else:
        style.update(
            alpha=1 - head[FILL_TRANSPARENCY] / OPACITY_STEPS,
            edgecolor=opju.color(head, 210),
            facecolor=pigment,
        )
    links = {}
    if (i, "hatch") in paints:
        style["alpha_steps"] = OPACITY_STEPS
        remember(owner, "alpha", controller, FILL_TRANSPARENCY, "shared_bar_opacity")
        links = column_brush(
            sid, owner, head, record, controller, slot, paints[i, "hatch"], style, owners, remember
        )
    shared = {}
    symbols = (i, "markeredgecolor") in paints
    if symbols or (shared_outline and (i, "hatch") not in paints):
        if edge_scale == 1:
            remember(owner, "linewidth", controller, 208, "shared_points")
        else:
            remember(owner, "linewidth", controller, (208, edge_scale), "shared_scaled_points")
        shared["linewidth"] = None
    if symbols:
        remember(owner, "edgecolor", controller, 210, "shared_color")
        shared["edgecolor"] = None
    if controls_visibility:
        # Hiding the rectangles leaves their connecting lines and symbols in place.
        style["visible"] = not bool(head[425] & 16)
        remember(owner, "visible", controller, 425, "shared_object_visible")
        shared["visible"] = None
    links.update(_column_links(sid, style, owners, shared))
    return style, links


def plain_hatch(owner, head, record, style, remember):
    """One column plot's own line pattern, stored where grouped members keep theirs."""
    style["hatch"] = COLUMN_HATCHES[head[206]]
    style["hatchcolor"] = "edge" if head[202:206] == opju.AUTO_COLOR else opju.color(head, 202)
    style["hatch_linewidth"] = opju.uint16(head, 198) / 500
    style["hatch_spacing_pt"] = dict(_COLUMN_HATCH_SPACINGS)
    for prop, offset, encoding in (
        ("hatch", 206, "hatch"),
        ("hatchcolor", 202, "hatchcolor"),
        ("hatch_linewidth", 198, "points"),
    ):
        remember(owner, prop, record, offset, encoding)


def column_brush(sid, owner, head, record, controller, face_slot, pattern, style, owners, remember):
    hatch, hatch_slot = pattern
    style["hatch"] = hatch
    style["hatchcolor"] = "edge" if head[202:206] == opju.AUTO_COLOR else opju.color(head, 202)
    style["hatch_linewidth"] = opju.uint16(head, 198) / 500
    # Each line brush starts at the rectangle corner, with fixed physical
    # spacing. Neither the hatch width nor the column width changes its pitch.
    style["hatch_spacing_pt"] = dict(_COLUMN_HATCH_SPACINGS)
    remember(owner, "hatch", record, (206, hatch_slot), "group_hatch")
    for prop, offset, encoding in (
        ("hatchcolor", 202, "hatchcolor"),
        ("hatch_linewidth", 198, "points"),
        ("edgecolor", 210, "color"),
        ("linewidth", 208, "points"),
    ):
        remember(owner, prop, controller, offset, "shared_" + encoding)
    shared = {
        "facecolor": face_slot,
        "hatch": hatch_slot,
        "hatch_linewidth": None,
        "hatchcolor": None,
        "alpha": None,
        "edgecolor": None,
        "linewidth": None,
    }
    return _column_links(sid, style, owners, shared)


def _column_links(sid, style, owners, shared):
    """One owner per property and palette slot, including controller-wide pens."""
    links = {}
    for prop, slot in shared.items():
        source = owners.setdefault((prop, slot), sid)
        if source != sid:
            del style[prop]
            links[prop] = source
    return links


def column_top(i, r, head, record, controller, column_paints, line_owner, remember, linestyles):
    """The group owns pen/marker sizes and inks. Palette and shape slots belong to members."""
    symbol_palette = (i, "markeredgecolor") in column_paints
    if symbol_palette and (
        head[24] != 0 or head[302:306] != opju.AUTO_COLOR or r[425] & 0x60 != 0x20
    ):
        raise OriginFormatError("Unsupported independent column-top symbol brush")
    automatic_marker = head[24] == 0 and (head[302:310] == opju.AUTO_COLOR * 2 or symbol_palette)
    if (head[24] != 1 and not automatic_marker) or head[18] >= len(linestyles):
        raise OriginFormatError("Unsupported native column-top pen or symbol")
    ink_prop, ink_offset = ("markeredgecolor", 306) if symbol_palette else ("linecolor", 362)
    line_ink, line_slot = column_paints[i, ink_prop]
    marker, marker_slot = column_paints[i, "marker"]
    top_style = dict(
        color=line_ink,
        linewidth=opju.uint16(head, 21) / 500,
        linestyle=linestyles[head[18]] if r[425] & 64 else "none",
    )
    remember(line_owner, "color", record, (ink_offset, line_slot), "group_color")
    remember(line_owner, "linewidth", controller, 21, "shared_points")
    if r[425] & 64:
        remember(line_owner, "linestyle", controller, 18, "shared_linestyle")
    if r[425] & 32:
        top_style.update(
            marker=marker,
            markersize=opju.uint16(head, 25) / 500,
            **(
                {}
                if automatic_marker
                else dict(
                    markerfacecolor=opju.color(head, 302), markeredgecolor=opju.color(head, 306)
                )
            ),
        )
        remember(line_owner, "marker", record, (23, marker_slot), "group_marker")
        for prop, offset, encoding in (
            ("markersize", 25, "points"),
            ("markerfacecolor", 302, "color"),
            ("markeredgecolor", 306, "color"),
        ):
            if prop in top_style:
                remember(line_owner, prop, controller, offset, "shared_" + encoding)
    return top_style


def add_column_tops(top_series, add, *, marker_profiles=False):
    """Register connectors before their error strokes and bind the group controller once."""
    shared_pens = {}
    for parent, (line_id, x, y, style) in top_series.items():
        # 实心符号没有单独的填充色与描边色
        solid = not {"markerfacecolor", "markeredgecolor"} & style.keys()
        sources = {}
        for prop in (
            "linestyle",
            "linewidth",
            "markersize",
            "markerfacecolor",
            "markeredgecolor",
        ):
            if prop in style and not (prop == "linestyle" and style[prop] == "none"):
                source = shared_pens.setdefault(prop, line_id)
                if source != line_id:
                    sources[prop] = source
                    del style[prop]
        anchor = {"series": parent, "order": "x"}
        # 实心符号的墨迹按形状放大，与配色取自线色还是符号色无关
        if marker_profiles or solid and "marker" in style:
            anchor["markers"] = column_markers()
        elif "marker" in style:
            # The connected marker has independent face and outline inks.
            # Its gap uses the same symbol table as offset scatter plots.
            anchor["stem_profiles"] = column_markers()
        add(
            line_id,
            "line",
            x,
            y,
            style,
            bar_anchor=anchor,
            **({"style_sources": sources} if sources else {}),
        )
