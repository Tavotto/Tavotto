"""推荐配色的引擎侧（`engine/paletteplan` + `engine/palettecolor`，ADR 0248 第 5 期）：与前端的同源对。

* `tests/golden/palette_plan_vectors.json`：系列判定、槽、写入计划、排序——另一侧是 `web/src/lib/palette/plan.golden.test.ts`；
* `tests/golden/palette_cvd_vectors.json`：CAM02-UCS 与色觉模拟（基准 colorspacious）——另一侧是 `cvd.golden.test.ts`。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import palettecolor as pc, palettehost as ph, paletteplan as pp

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"
PLAN = json.loads((GOLDEN / "palette_plan_vectors.json").read_text(encoding="utf-8"))
CVD = json.loads((GOLDEN / "palette_cvd_vectors.json").read_text(encoding="utf-8"))


def test_the_plan_vectors_are_what_the_generator_writes_today():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/dev/gen_palette_plan_vectors.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, f"向量过期：重跑 gen_palette_plan_vectors.py\n{proc.stderr}"


def test_the_vectors_exercise_every_outcome():
    """向量本身不许退化成只有「全写上」一种：跳过、删除、色数不够、图例挡住、无系列都要有。"""
    cases = {c["name"]: c["expect"] for c in PLAN["cases"]}
    assert cases["hand_edit_skipped_owned_replaced"]["plan"]["skipped"]
    assert cases["broadcast_covers_edited_narrow"]["plan"]["skipped"]
    removed = cases["bar_groups_series_override_removed_and_one_bar_edited"]["plan"]["panels"]
    assert removed[0]["removals"]
    assert cases["too_few_colors"]["plan"]["uncolored"]
    assert cases["no_series"]["series"] == []
    assert any(s.get("followClass") for s in cases["violin_bodies_followers_legend"]["series"])
    assert not any("bodyClass" in s for s in cases["violin_legend_mismatch_blocked"]["series"])


@pytest.mark.parametrize("color", CVD["colors"], ids=lambda c: c["hex"])
def test_ucs_matches_colorspacious(color):
    rgb = pc.hex_to_rgb01(color["hex"])
    for vision in pc.VISIONS:
        assert pc.to_ucs(rgb, vision) == pytest.approx(color[vision], abs=1e-6)


@pytest.mark.parametrize("case", CVD["sets"], ids=lambda s: s["name"])
def test_min_delta_e_matches_colorspacious(case):
    colors = case["colors"]
    for vision in pc.VISIONS:
        got = min(pc.delta_e(a, b, vision) for i, a in enumerate(colors) for b in colors[i + 1 :])
        assert got == pytest.approx(case["min_delta_e"][vision], abs=1e-6)


def test_alias_clear_removes_the_narrow_override_the_write_would_hide_under():
    manifest = {
        "elements": [
            {"gid": "g", "alias_covers": {"color": {"color": ["n"]}}, "editable": []},
            {"gid": "n", "editable": []},
        ]
    }
    overrides = [{"gid": "n", "prop": "color", "value": "#000000"}]
    out = pp.apply_writes(
        overrides, manifest, [{"gid": "g", "prop": "color", "value": "#111111"}], []
    )
    assert out == [{"gid": "g", "prop": "color", "value": "#111111"}]


def test_owned_history_keeps_earlier_palette_values_so_an_undo_stays_replaceable():
    history = ph.extend_history([], [{"gid": "g", "prop": "color", "value": "#111111"}])
    history = ph.extend_history(history, [{"gid": "g", "prop": "color", "value": "#222222"}])
    state = ph._state(  # noqa: SLF001
        {"elements": []}, [{"gid": "g", "prop": "color", "value": "#111111"}], None, history, "p"
    )
    assert ("g", "color") in state["mine"]
    assert len(ph.extend_history(history, history)) == 2
