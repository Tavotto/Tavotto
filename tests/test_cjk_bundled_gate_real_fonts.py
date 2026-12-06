"""随包 Noto 的覆盖闸门在**真实系统字体**上的结论（ADR 0045 §8，2026-12-06 修订）。

`tests/test_cjk_bundled_fonts.py` 用封闭的假字体验闸门的两个分支；这里不剥系统字体，问的是真机器：
装了常见的完整简体中文字体（Windows 的微软雅黑、macOS 的苹方）时，闸门应判「画得全」、**不注册**随包字体——
否则多数用户的机器上都会多注册两个族（manifest 的 `font_families`、保留文字 SVG 的字体名单随之变化）。

* **量的对象**：worker 解释器里 `overrides` 的闸门结论（`bundled_cjk_families()`，注册了哪些随包族）与本机装了的候选。
* **判据**：本机装了下面任一完整字体时，`bundled_cjk_families()` 为空。断言失败时把装了哪些候选一并报出。
* 本机一张都没有（CI 的 Linux runner）就跳过——那种机器上的行为由封闭用例看护。

只读本机字体，不写任何文件；不渲染。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool
from tavotto.rendercore import fonts as rc_fonts

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "src" / "tavotto" / "engine"

#: 完整覆盖 GBK 的常见系统简体中文字体（随系统安装）
COMPLETE_SYSTEM_CJK = ("Microsoft YaHei", "PingFang SC")

PROBE = r"""
import json, sys
sys.path.insert(0, ENGINE_DIR)
import matplotlib
matplotlib.use("Agg")
import overrides
system = [n for n in overrides.cjk_fallback_candidates() if overrides.font_installed(n)]
print(json.dumps({"system": system, "registered": list(overrides.bundled_cjk_families())}))
"""


@pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")
def test_a_machine_with_a_complete_chinese_font_does_not_register_the_bundled_noto(tmp_path):
    env = {
        **os.environ,
        "MPLCONFIGDIR": str(tmp_path / "mpl"),
        "PYTHONIOENCODING": "utf-8",
        "TAVOTTO_FONTS_DIR": str(rc_fonts.fonts_dir()),
    }
    env.pop("TAVOTTO_CJK_FALLBACK", None)
    run = subprocess.run(
        [WORKER_PY, "-c", f"ENGINE_DIR = {str(ENGINE_DIR)!r}\n" + PROBE],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    out = json.loads(run.stdout.strip().splitlines()[-1])
    if not set(COMPLETE_SYSTEM_CJK) & set(out["system"]):
        pytest.skip(f"本机没有完整的系统简体中文字体（装了的候选：{out['system']}）")
    assert out["registered"] == [], f"装了的候选：{out['system']}；注册了：{out['registered']}"
