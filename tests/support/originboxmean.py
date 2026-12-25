"""A saved copy of an Origin fixture whose box mean markers are switched off.

The originlab Schoeller graph shows a mean for every category, which is not drawn
yet, so the original is refused. Only the toggle bit of its layer settings differs
here. Tests that need the page open use this variant.
"""

from pathlib import Path

from tavotto.engine import opju, originwrite

FIXTURES = Path(__file__).parents[1] / "fixtures/origin/originlab"


def mean_hidden(name):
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
        if len(config) == 546 and config[353:356] == b"\x12\x03\x00" and config[352] & 4:
            _, pos = opju.varint(raw, begin + 1)
            packed, pos = opju.varint(raw, pos)
            found.append((begin, pos + packed, config))
        mark = raw.find(b"\0\x80", mark + 1)
    ((begin, end, config),) = found
    changed = config[:352] + bytes([config[352] & ~4]) + config[353:]
    # The packet may change size, so let the project writer move the records after it.
    return originwrite._assemble(raw, {(begin, end): opju.encode_lz4_object(changed)})
