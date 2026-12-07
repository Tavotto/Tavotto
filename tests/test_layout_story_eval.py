"""多图排版助手离线评测进 CI（ADR 0235 §十一）：意图合法性、摘要体积、隐私哨兵。真模型不在这里。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "eval" / "layout_story"))

import evalset  # noqa: E402


def test_layout_story_offline_eval_is_clean():
    out = evalset.run()
    assert out["problems"] == [], out["problems"]
    assert set(out["sizes"]) == {2, 3, 4, 6, 8, 14}
    assert out["sizes"][14]["elided"] >= 1
