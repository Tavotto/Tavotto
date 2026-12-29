"""旧面板的图例读法：后来才记的值，重读时不能凭空多出来，否则没改过也对不上。"""

from pathlib import Path

from tavotto.engine import originchart, originreplay

FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _read(name, page, **options):
    raw = (FIXTURES / name).read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page=page, **options)
    return chart


def test_a_panel_saved_before_the_key_edge_is_redrawn_without_it():
    chart = _read("originlab/3DConLine.opju", "Graph2")
    assert any("key_edge" in s.get("bar_plane", {}) for s in chart["model"]["series"])
    stored = {**chart["model"]}
    stored["series"] = [
        {**s, "bar_plane": {k: v for k, v in s["bar_plane"].items() if k != "key_edge"}}
        if "bar_plane" in s
        else s
        for s in chart["model"]["series"]
    ]
    assert originreplay.drawn_like(chart, stored)["model"]["series"] == stored["series"]
    assert originreplay.drawn_like(chart, chart["model"])["model"] == chart["model"]
