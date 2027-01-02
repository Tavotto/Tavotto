"""An axis drawn at a value inside the plot is refused until it can be drawn there."""

import pytest

from tavotto.engine import opju, originaxisstyle

# The decompressed Cartesian axis trees of two Origin 2027 area graphs. Origin
# draws the X axis of the first along the bottom, and of the second at Y = 0.
AT_BOTTOM = bytes.fromhex(
    "0000020e0d040697011086010682800800000002100d040a8001108801018101208d00000000100d040a8001108801018101208d0000000000100d0406970110860106b8b1fdeb0300000002100d040a8001108801018101208d00000000100d040a8001108801018101208d000000000000"
)
AT_ZERO = bytes.fromhex(
    "000002100d0406970110860106b8d4feeb0300000002180d040a8001108801018101208d000200000000000000000000100d040a8001108801018101208d00000000000e0d040697011086010681800800000002100d040a8001108801018101208d00000000100d040a8001108801018101208d000000000000"
)


def _read(monkeypatch, body):
    monkeypatch.setattr(opju, "layer_axis_object", lambda *_, **__: (0, 0, 0, 0, body))
    return originaxisstyle.read(b"", 0, 0)


def _swap_axes(body):
    """The same tree with the X and Y groups exchanged."""
    length, at = opju.varint(body, 0)
    at += length + 2
    head, groups = body[:at], []
    for _ in range(2):
        start = at
        length, inner = opju.varint(body, at)
        at = inner + length + 2
        for _ in ("near", "far"):
            length, inner = opju.varint(body, at)
            at = inner + length + 1
        at += 1
        groups.append(body[start:at])
    return head + groups[1] + groups[0] + body[at:]


def test_axes_along_the_frame_still_open(monkeypatch):
    _read(monkeypatch, AT_BOTTOM)


@pytest.mark.parametrize("body", [AT_ZERO, _swap_axes(AT_ZERO)], ids=["x", "y"])
def test_axis_at_a_value_is_refused(monkeypatch, body):
    with pytest.raises(opju.OriginFormatError, match="axis position"):
        _read(monkeypatch, body)
