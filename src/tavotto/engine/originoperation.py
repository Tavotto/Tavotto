"""Decode bounded, project-owned Origin worksheet operation records."""

import re
import struct
import xml.etree.ElementTree as ET

from . import opju

# Native XFOperation storage marker immediately followed by the counted XML.
_STORAGE = b"Originlab\\XFOperation.cpp\0\x0c\x80"


def worksheets(raw):
    """Yield validated OriginStorage trees for native worksheet operations."""
    budget = 1 << 20
    for match in re.finditer(re.escape(_STORAGE), raw):
        at = match.end()
        header = opju.sparse(raw, at, 16)
        if header[:12] != b"XFOperation\0":
            continue
        size = struct.unpack_from("<I", header, 12)[0]
        if not 0 < size <= budget:
            raise opju.OriginFormatError("Unresolved worksheet operation extent")
        budget -= size
        packet = opju.sparse(raw, at, size + 16)[16:]
        if (
            not packet.startswith(b"<OriginStorage ")
            or not packet.endswith(b"</OriginStorage>\0")
            or b"<!" in packet
        ):
            raise opju.OriginFormatError("Invalid worksheet operation")
        try:
            root = ET.fromstring(packet[:-1])
        except ET.ParseError as exc:
            raise opju.OriginFormatError("Invalid worksheet operation XML") from exc
        yield root


# A project history storage has two matching native descriptors followed
# by its counted XML and 16 reserved bytes. Worksheet operations use a different
# envelope and can contain a placeholder output such as "<new>".
_HISTORY = bytes.fromhex("010881041000000881011083")


def _binning_history(raw, output):
    matches = []
    budget = 4 << 20
    for packet in re.finditer(re.escape(_HISTORY), raw):
        start = packet.start()
        h = opju.sparse(raw, start, 55, minimum=0)
        if len(h) != 55 or h[24:40] != bytes(16) or h[40:] != b"<OriginStorage>":
            continue
        size = int.from_bytes(h[20:24], "little")
        if not 16 <= size <= min(budget, 1 << 20):
            return []
        budget -= size
        xml = opju.sparse(raw, start, 40 + size, minimum=40)[40:]
        if len(xml) != size or not xml.endswith(b"</OriginStorage>\0") or b"<!" in xml:
            continue
        try:
            tree = ET.fromstring(xml[:-1])
        except ET.ParseError:
            continue
        for node in tree.findall("./TWODBINNING/OriginStorage"):
            if (
                node.get("Creator") == "twoDBinning"
                and node.findtext("stats") == "5"
                and node.findtext("om") == output
            ):
                matches.append(node.findtext("iy"))
    return matches


def manual_bin_sources(raw, output, records, grid):
    """Join the concrete output in project history to the operation's full X/Y references."""
    owners = _binning_history(raw, output)
    if len(owners) != 1 or not owners[0]:
        return None
    candidates = [
        op
        for op in worksheets(raw)
        if op.findtext("xfName") == "twoDBinning"
        and op.find("xfGetN/iy") is not None
        and op.find("xfGetN/iy").get("Data") == owners[0]
    ]
    if len(candidates) != 1:
        return None
    op = candidates[0]
    params = op.find("xfGetN")
    if (
        op.findtext("Operation/AutoUpdate") != "2"
        or params.findtext("AutoUpdate") != "2"
        or params.findtext("stats") != "5"
        or params.findtext("subcount") != "0"
        or len(params.findall("iy/*")) != 1
    ):
        return None
    ranges = params.findall("iy/Range1")
    if len(ranges) != 1 or ranges[0].get("Data") != owners[0]:
        return None
    sources = {}
    for dim, count, low, high in zip(
        "xy", reversed(grid["shape"]), grid["extent"][::2], grid["extent"][1::2], strict=True
    ):
        axis = params.find(dim)
        if axis is None or [
            axis.findtext(tag) for tag in ("bin", "stepby", "order", "periodical")
        ] != ["1", "0", "0", "0"]:
            return None
        reference = params.findtext("iy/Range1/" + dim.upper())
        keys = [
            key
            for key, r in records.items()
            if (h := r.labels) and f"[{h.book}]{h.sheet}!{h.short}" == reference
        ]
        if len(keys) != 1:
            return None
        try:
            start, end, step = (float(axis.findtext(tag)) for tag in ("min", "max", "inc"))
        except (TypeError, ValueError):
            return None
        if not (
            step > 0
            and start + step * count == end
            and (low, high) == (start + step / 2, end + step / 2)
        ):
            return None
        sources[dim] = dict(column=keys[0], start=start, step=step)
    x, y = (records[sources[dim]["column"]].labels for dim in "xy")
    if (x.book, x.sheet) != (y.book, y.sheet) or owners[
        0
    ] != f"[{x.book}]{x.sheet}!({x.short},{y.short})":
        return None
    return sources
