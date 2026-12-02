"""ggplot2 适配器的已知失败码：R 侧真的发出、Python 闭集只透已知码、两种语言都有文案。

不需要真 R：判的是三处出处（R 源码、`nativesession` 闭集、errors.json）彼此对得上，
以及闭集过滤的行为。真 R 下的端到端由 native-ggplot.yml 覆盖。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tavotto.engine import nativesession

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "src" / "tavotto" / "resources" / "native" / "ggplot_bridge.R"
LOCALES = ROOT / "web" / "src" / "i18n" / "locales"


def _emitted_codes() -> set[str]:
    """R 源码里作为错误码字面量出现的 `r_*`（ggplot_user_error / fail_before_json / 处理器赋值）。"""
    text = BRIDGE.read_text(encoding="utf-8")
    return set(re.findall(r'"(r_[a-z_]+)"', text))


def test_every_declared_code_is_emitted_by_the_r_adapter_and_back():
    emitted = _emitted_codes()
    assert emitted, "没从 ggplot_bridge.R 解析到任何 r_* 码——判据本身坏了"
    assert emitted == set(nativesession.R_SCRIPT_ERROR_PARAMS)


@pytest.mark.skipif(not (LOCALES / "zh-CN" / "errors.json").is_file(), reason="没有 web/")
@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_every_code_has_text_with_matching_placeholders(locale):
    table = json.loads((LOCALES / locale / "errors.json").read_text(encoding="utf-8"))["backend"]
    for code, params in nativesession.R_SCRIPT_ERROR_PARAMS.items():
        assert table.get(code, "").strip(), f"{locale} 缺 {code}"
        used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", table[code]))
        assert used == set(params), f"{locale} {code}：文案用了 {used}，后端给的是 {set(params)}"


def test_known_code_keeps_only_declared_string_params():
    out = nativesession.ggplot_script_error(
        {
            "message": "The named ggplot object is absent.",
            "code": "r_object_absent",
            "params": {"object": "p", "path": "/secret", "n": 3},
        }
    )
    assert out == {
        "message": "The named ggplot object is absent.",
        "code": "r_object_absent",
        "params": {"object": "p"},
    }


def test_unknown_code_falls_back_to_the_original_message():
    out = nativesession.ggplot_script_error(
        {"message": "boom", "code": "anything_else", "params": {"x": "y"}}
    )
    assert out == {"message": "boom"}
    assert nativesession.ggplot_script_error("not a dict") is None
