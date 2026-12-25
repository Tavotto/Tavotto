"""Saved copies of Origin fixtures whose histogram bins were set by hand.

The originlab corner histogram and raincloud bin automatically, so Origin draws
other bins than they store. Origin 2027 draws the stored bins once the bin size
is set, even to the saved value, and then only one bit of the layer settings
differs. Tests that need those pages open use this variant.
"""

import struct
from pathlib import Path

from tavotto.engine import opju, originwrite

FIXTURES = Path(__file__).parents[1] / "fixtures/origin/originlab"


def manual_bins(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    found = []
    mark = raw.find(b"\0\x80")
    while mark >= 0:
        try:
            length, pos = opju.varint(raw, mark + 2)
            begin = pos + length
            config = opju.lz4_object(raw, begin, len(raw), limit=8192)
        except (opju.OriginFormatError, IndexError):
            config = b""
        # The layer settings of a graph with bins.
        # Other layers of the page store no bin size and range here.
        step, _, high, low = (
            struct.unpack_from("<4d", config, 16) if len(config) == 546 else (0, 0, 0, 0)
        )
        if config[:2] == b"\x07\x07" and step > 0 and high > low:
            _, pos = opju.varint(raw, begin + 1)
            packed, pos = opju.varint(raw, pos)
            found.append((begin, pos + packed, config))
        mark = raw.find(b"\0\x80", mark + 1)
    ((begin, end, config),) = found
    assert not config[66] & 1
    changed = config[:66] + bytes([config[66] | 1]) + config[67:]
    # The packet may grow, so let the project writer move the records after it.
    return originwrite._assemble(raw, {(begin, end): opju.encode_lz4_object(changed)})
