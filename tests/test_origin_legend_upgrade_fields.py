"""An older panel previews its legend with whatever the reader now adds; the web accepts all of it.

The cases are what ``_legend_layout`` returns. ``api.legendUpgrade.test.ts`` reads the same file.
"""

import json
from pathlib import Path
from types import SimpleNamespace

from tavotto.engine import chartfields, originreplay

CASES = Path(__file__).parent / "fixtures" / "origin_legend_layout_cases.json"
VECTORS = Path(__file__).parent / "golden" / "chart_model_vectors.json"


def test_the_reader_returns_the_layouts_the_web_is_checked_against():
    data = json.loads(CASES.read_text(encoding="utf-8"))
    # Probe every field accepted by the common model, including layouts not
    # produced by Origin. An addition offered by the reader needs a web case.
    common = {
        key: value
        for vector in json.loads(VECTORS.read_text(encoding="utf-8"))["vectors"]
        if vector["expect"] == "ok"
        for item in vector["binding"].get("legend", [])
        for key, value in item.items()
    }
    assert set(common) == set(chartfields.LEGEND_KEYS)
    leg = data["leg"]
    assert set(leg) <= set(common)
    boxes = {leg["id"]: (None, SimpleNamespace(previous_rect=tuple(data["previous_rect"])))}
    offered = set()
    for case in data["cases"]:
        saved = case["saved"]
        layout = originreplay._legend_layout(leg, saved, saved, boxes)
        assert layout == case["layout"], case["name"]
        probe = originreplay._legend_layout(common | leg, saved, saved, boxes)
        assert probe == layout, case["name"]
        offered |= set(layout)
    assert offered == set(leg) - {"id"}
