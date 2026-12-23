"""Read the built-in overview selector as a declarative view of the same worksheet."""

import hashlib

from . import opju

# The stock OriginLab Time Series Explorer shape has move and resize branches
# which set Layer 2's X1/X2 from this.X +/- this.DX/2. Identify the complete
# bounded event body; matching a project name or a substring would silently
# reinterpret custom LabTalk. Never open the referenced .c file or run the event.
_SELECTOR_EVENT = "19e4e97880021b1606ff03ed8a38584544c0f6fe309a6b40f60f89bfa7d1d442"


def read(raw, layers, series, texts):
    overview, detail = layers
    obj = overview["fields"].get(("axes:axis", "x_span_0_pos_frac"))
    notes = overview["layout"].get("named_texts", {})
    if not obj or "ORSTextRange" not in notes or len(overview["axis"].get("x_spans", ())) != 1:
        return None
    (_, body_end), (header, *_), _ = obj
    shape = opju.sparse(memoryview(raw)[slice(*header)], 0, 103)
    if bytes(shape[70:103]).split(b"\0", 1)[0] != b"zoomrect":
        return None
    if raw[body_end : body_end + 5] != bytes(4) + b"\n":
        return None
    size, start = opju.varint(raw, body_end + 5)
    end = start + size
    if not 0 < size <= 8192 or end >= detail["start"] or raw[end] != 10:
        return None
    packet = memoryview(raw)[start:end]
    body = opju.sparse_packet(packet, 16384)
    if body is None:
        return None
    script = bytes(body).replace(b"\r\n", b"\n")
    if hashlib.sha256(script).hexdigest() != _SELECTOR_EVENT:
        return None
    master = overview["prefix"] + overview["axis"]["id"]
    child = detail["prefix"] + detail["axis"]["id"]
    # A native event can also import missing plots. Only bind views already
    # backed by the same plots, so worksheet edits and curve membership agree.
    plotted = [
        [(s["kind"], s.get("x"), s.get("y")) for s in series if s["axes"] == ax]
        for ax in (master, child)
    ]
    if not plotted[0] or plotted[0] != plotted[1]:
        return None
    calendar = overview["axis"].get("calendar_ticks", {}).get("x")
    other = detail["axis"].get("calendar_ticks", {}).get("x")
    if not calendar or not other or calendar["unix_day"] != other["unix_day"]:
        return None
    named = {key: overview["prefix"] + value for key, value in notes.items()}
    preset = next((t["text"] for t in texts if t["id"] == named.get("ORSRange")), "")
    # These stock date presets all use the same month/day/year caption. The
    # one-day and time-of-day forms have a different caption and scale contract.
    prefix, marker, suffix = preset.partition(r"\f:")
    if not marker or prefix not in {
        "Range: All",
        "Range: 1 Month",
        "Range: 1 Quarter",
        "Range: 6 Months",
        "Range: 1 Year",
        "Range: Custom",
    }:
        return None
    return dict(
        overview=master,
        span=0,
        detail=child,
        date_caption=named["ORSTextRange"],
        resize_label={"id": named["ORSRange"], "text": "Range: Custom" + marker + suffix},
    )
