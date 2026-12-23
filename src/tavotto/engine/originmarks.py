"""Map the two tick levels on each native axis edge to shared tick groups."""

from . import opju
from .opju import OriginFormatError

# A nominal arm unit spans 1/70 inch on the page. Stroke widths use points.
LENGTH_SCALE = 72 / 70
ARM_STEP = 0.1
AUTO_MINOR_RATIO = 0.5

# In the file the two upper bit pairs describe major and minor marks. The
# lower nibble independently places the axis and must survive a style edit.
DIRECTIONS = (None, "in", "out", "inout")
_LEVELS = (("major", 4), ("minor", 6))


def opposite_edge(prop, dimension):
    near, far = ("bottom", "top") if dimension == "x" else ("left", "right")
    for side, opposite in ((near, far), (far, near)):
        for prefix in ("spine_", "ticks_"):
            stem = prefix + side
            if prop == stem or prop.startswith(stem + "_"):
                return prefix + opposite + prop[len(stem) :]
    return prop


def directions(record):
    """Return the saved directions even when the owning axis is hidden."""
    return {level: DIRECTIONS[(record[37] >> shift) & 3] for level, shift in _LEVELS}


def with_direction(flags, direction):
    """Change both enabled levels, retaining absent marks and native positioning bits."""
    if direction not in DIRECTIONS[1:]:
        raise OriginFormatError("Invalid native tick direction")
    code = DIRECTIONS.index(direction)
    for _, shift in _LEVELS:
        if (flags >> shift) & 3:
            flags = (flags & ~(3 << shift)) | (code << shift)
    return flags


def read(near, far):
    # Each edge has its own per-arm length, shared by its two tick levels.
    active = [record for record in (near, far) if record[38] and record[37] >> 4]
    if len(active) == 2 and active[0][74:76] != active[1][74:76]:
        return None
    length = opju.uint16(active[0] if active else near, 74) / 10
    groups = {}
    for level, shift in _LEVELS:
        here, there = ((record[37] >> shift) & 3 if record[38] else 0 for record in (near, far))
        if here and there and here != there:
            # The common tick group has one direction per level.
            return None
        groups[level] = dict(
            direction=DIRECTIONS[here or there or 2], near=bool(here), far=bool(there)
        )
    return groups, length


def length_sides(groups):
    """With no visible marks the model retains the near edge's dormant length."""
    return {side for side in ("near", "far") if any(group[side] for group in groups.values())} or {
        "near"
    }


def native_flags(record, groups, side, *, axis_visible=None):
    if axis_visible is None:
        axis_visible = bool(record[38])
    flags = record[37]
    for level, shift in _LEVELS:
        marks = groups[level]
        if not axis_visible:
            if marks[side]:
                raise OriginFormatError("Native tick marks require a visible owning axis")
            continue  # Retain this hidden edge's original directions.
        code = DIRECTIONS.index(marks["direction"]) if marks[side] else 0
        flags = (flags & ~(3 << shift)) | (code << shift)
    return flags


def read_frame(raw, frame):
    _, start, end = frame
    return opju.sparse(memoryview(raw)[start:end], 0, 76)
