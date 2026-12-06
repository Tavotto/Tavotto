"""中日韩回退候选表（ADR 0178 修订 2026-12-05）：新增的繁体 / 日 / 韩名字只**追加**在各平台组末尾。

判据的主语：`overrides.CJK_FALLBACK_CANDIDATES` 这张表本身（顺序、去重）与它在 worker 里按平台排出的 `cjk_fallback_candidates()`；
**不是**这台机器装了什么字体。顺序就是行为——前面的名字先进链，所以已有的名字及其相对顺序一个都不许变（只准往后加）。
"""

from __future__ import annotations

import pytest

from tests.test_cjk_bundled_fonts import WORKER_PY, run_in_worker

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

#: ADR 0045 §1 写下的、改动前的各平台名单（逐字）
BEFORE = {
    "darwin": [
        "PingFang SC",
        "Hiragino Sans GB",
        "STHeiti",
        "Heiti SC",
        "Songti SC",
        "Arial Unicode MS",
    ],
    "win32": ["Microsoft YaHei", "SimHei", "DengXian", "SimSun", "KaiTi"],
    "linux": [
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Source Han Sans CN",
        "WenQuanYi Zen Hei",
        "WenQuanYi Micro Hei",
        "Noto Serif CJK SC",
        "Source Han Serif SC",
        "Droid Sans Fallback",
        "AR PL UMing CN",
    ],
}
ADDED = {
    "darwin": ["PingFang TC", "PingFang HK", "Hiragino Sans", "Apple SD Gothic Neo"],
    "win32": ["Microsoft JhengHei", "Yu Gothic", "Malgun Gothic"],
    "linux": ["Noto Sans SC", "Noto Serif SC"],
}


def test_new_names_are_only_appended_and_the_old_order_is_untouched(tmp_path):
    got = run_in_worker(
        r"""
        import json
        print(json.dumps({k: list(v) for k, v in overrides.CJK_FALLBACK_CANDIDATES.items()}))
        """,
        tmp_path,
    )
    for plat, old in BEFORE.items():
        assert got[plat] == old + ADDED[plat], plat
        assert len(set(got[plat])) == len(got[plat])


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_this_platforms_group_stays_first_and_no_name_repeats(tmp_path, platform):
    got = run_in_worker(
        f"""
        import sys
        sys.platform = {platform!r}
        names = list(overrides.cjk_fallback_candidates())
        print(json.dumps(names))
        """,
        tmp_path,
    )
    here = BEFORE[platform] + ADDED[platform]
    assert got[: len(here)] == here
    assert len(set(got)) == len(got)


def test_the_font_dropdown_offers_the_same_names(tmp_path):
    """下拉里能钉住的中文字体与自动回退的候选是同一张表（ADR 0045 §2）：manifest 的具名候选不能漏掉新名字。"""
    got = run_in_worker(
        r"""
        print(json.dumps(list(manifest._CJK_NAMED_FAMILIES)))
        """,
        tmp_path,
    )
    for names in ADDED.values():
        assert set(names) <= set(got)
