"""放大图例压住数据时只退回图例，同一张图的其余字号第一次点击就到位。"""

from __future__ import annotations

from types import SimpleNamespace

from tavotto.engine import quicklayout as q

TICKS = "axes_0.xticks"
LEGEND = "axes_0.legend"


def test_only_the_legend_is_put_back_when_its_new_size_covers_data(monkeypatch):
    panel = SimpleNamespace(patches=[], base=[], manifest={}, specfix_ok=None)

    def fixed(p, profile):
        p.specfix_ok = True
        p.manifest = {"sizes": {x["gid"]: x["value"] for x in p.patches}}

    def clashes(m):
        hit = LEGEND in (m or {}).get("sizes", {})
        return {("legend-over-data", (LEGEND, "axes_0.lines_0")): 1.0} if hit else {}

    monkeypatch.setattr(q, "_spec_fix", fixed)
    monkeypatch.setattr(q, "_clashes", clashes)
    monkeypatch.setattr(q, "legend_issues", lambda m: [])
    monkeypatch.setattr(q.layoutfonts, "applied", lambda m, t: True)
    targets = {TICKS: 7.0, LEGEND: 7.0, LEGEND + ".title": 8.0}
    q._spec_with_fonts(panel, {}, targets, {})
    assert panel.patches == [{"gid": TICKS, "prop": "fontsize", "value": 7.0}]
