"""关掉规范修正时不改内容：普通标注不试移，图例不为让开标注而挪。"""

from __future__ import annotations

from tavotto.engine import layoutink, quicklayout as q
from test_quicklayout_readability import scene


def _panel(manifest):
    def render(patches):
        raise AssertionError(f"关掉规范修正后不该重画：{patches}")

    p = q.Panel(key="k", rel_id="k", base=[], box=[0, 0, 100, 100], render=render)
    p.keep_content = True
    p.manifest = manifest
    p.patches = []
    return p


def test_notes_are_reported_but_not_moved_when_spec_fixing_is_off():
    m = scene()
    assert layoutink.inspect(m, plan=True)[1]  # 开着时这条标注是会挪的
    p = _panel(m)
    assert q._clear_notes(p) == layoutink.inspect(m)[0]
    assert p.patches == []


def test_legend_is_not_moved_to_clear_a_note_when_spec_fixing_is_off(monkeypatch):
    asked = []

    def issues(manifest, *, avoid_notes=False):
        asked.append(avoid_notes)
        return []

    monkeypatch.setattr(q, "legend_issues", issues)
    p = _panel(scene())
    q._fix_legends(p)
    assert asked == [False]
