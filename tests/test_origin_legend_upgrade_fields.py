"""An older panel previews its legend with whatever the reader now adds; the web accepts all of it.

The cases are what ``_legend_layout`` returns. ``api.legendUpgrade.test.ts`` reads the same file.
"""

import json
from pathlib import Path
from types import SimpleNamespace

from tavotto.engine import chartfields, originreplay

CASES = Path(__file__).parent / "fixtures" / "origin_legend_layout_cases.json"
# Identity of the legend and its text; metrics travel as typographic_legends.
NEVER_ADDED = {"id", "axes", "node", "entries", "label_metrics", "follow_visibility"}
# Fields only ggplot legends set; the Origin reader never returns them.
GGPLOT_ONLY = {"title_align", "title_gap", "key_background", "plot_align"}


def test_the_reader_returns_the_layouts_the_web_is_checked_against():
    data = json.loads(CASES.read_text(encoding="utf-8"))
    # A new legend field has to be given a value here, then accepted by the web.
    assert set(data["leg"]) == set(chartfields.LEGEND_KEYS) - NEVER_ADDED - GGPLOT_ONLY | {"id"}
    leg = data["leg"]
    boxes = {leg["id"]: (None, SimpleNamespace(previous_rect=tuple(data["previous_rect"])))}
    offered = set()
    for case in data["cases"]:
        saved = case["saved"]
        layout = originreplay._legend_layout(leg, saved, saved, boxes)
        assert layout == case["layout"], case["name"]
        offered |= set(layout)
    assert offered == set(leg) - {"id"}
