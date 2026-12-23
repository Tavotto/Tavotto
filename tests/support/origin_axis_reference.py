"""Generate the Iris native-reopen specimen without Origin or an external writer.

This fixture changes the selected layer record in memory. It preserves record
lengths and rejects values the existing literal/repeat runs cannot represent.
"""

import struct

from tavotto.engine import opju


def iris_axis_copy(raw: bytes) -> bytes:
    (page,), _, _ = opju.read_graphs(raw)
    name, _, (start,), _ = page
    end = opju.record_end(raw, start)
    if name != "Graph1" or end is None:
        raise ValueError("Expected the Iris reference page")
    stored = raw[start:end]
    # The layer's X lower and upper limits are consecutive IEEE doubles.
    wanted = opju.sparse(stored, 0, 31)
    if struct.unpack_from("<dd", wanted, 15) != (4.2, 8.05):
        raise ValueError("Reference axis has changed")
    struct.pack_into("<dd", wanted, 15, 4, 9)
    result = bytearray(stored)
    pos = offset = 0
    while offset < len(wanted):
        tag = stored[pos]
        pos += 1
        count = tag if tag < 128 else tag % 64 + 3
        if not tag or offset + count > len(wanted):
            raise ValueError("Unexpected reference record boundary")
        run = wanted[offset : offset + count]
        if tag < 128:
            result[pos : pos + count] = run
            pos += count
        elif tag >= 192 and run.count(run[0]) == count:
            result[pos] = run[0]
            pos += 1
        elif tag >= 192 or any(run):
            raise ValueError("The reference run cannot encode the changed values")
        offset += count
    candidate = raw[:start] + result + raw[end:]
    if len(raw) != len(candidate) or opju.sparse(candidate, start, len(wanted)) != wanted:
        raise ValueError("Candidate did not replay the complete changed record prefix")
    return candidate
