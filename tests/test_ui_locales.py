"""后端的界面语言归档（`engine/locales.py`）与按界面语言分支的几处（二档九门语言，2026-12-18）。

判据的主语：
* `normalize_ui_locale` —— 与前端 `web/src/i18n/locale.ts` 的 `normalizeLocale` 逐分支一致（严格同源）：
  表驱动核结果，另从 locale.ts 源码里读出「主子标签 → 界面语言」那张表核同一份；
* 写给模型的语言名（`vectorplan` / `layoutarrange` 的 reason 语言、`fixsession.language_rule`）——没带 = 旧行为，
  带了认不出 = English；
* 写进用户图里的词（`mechgroup.locale_of`）与只有中 / 英两份的文案（`referenceimage.edition`）——只有简体中文界面给中文，
  繁体中文界面给英文。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tavotto.engine import fixsession, layoutarrange, locales, mechgroup, referenceimage, vectorplan

ROOT = Path(__file__).resolve().parent.parent
LOCALE_TS = ROOT / "web" / "src" / "i18n" / "locale.ts"


@pytest.mark.parametrize(
    ("tag", "want"),
    [
        ("zh-CN", "zh-CN"),
        ("zh", "zh-CN"),
        ("ZH_cn", "zh-CN"),
        ("zh-SG", "zh-CN"),
        ("zh-Hans", "zh-CN"),
        ("zh-Hans-HK", "zh-CN"),  # 显式简体先于地区
        ("zh-Hans-TW", "zh-CN"),
        ("zh-TW", "zh-TW"),
        ("zh_HK", "zh-TW"),
        ("zh-MO", "zh-TW"),
        ("zh-Hant", "zh-TW"),
        ("zh-Hant-HK", "zh-TW"),
        ("  zh-tw  ", "zh-TW"),
        ("en", "en-US"),
        ("en-GB", "en-US"),
        ("ja", "ja-JP"),
        ("ja-JP", "ja-JP"),
        ("ko-KR", "ko-KR"),
        ("es-ES", "es-ES"),
        ("es-MX", "es-ES"),
        ("es-419", "es-ES"),
        ("fr-CA", "fr-FR"),
        ("de-AT", "de-DE"),
        ("pt-PT", "pt-BR"),
        ("pt-BR", "pt-BR"),
        ("ru", "ru-RU"),
        ("it-CH", "it-IT"),
        ("nl", None),
        ("nl-NL", None),
        ("sv-SE", None),
        ("", None),
        ("   ", None),
        (None, None),
        (5, None),
        (["zh"], None),
    ],
)
def test_normalize_ui_locale_table(tag, want):
    assert locales.normalize_ui_locale(tag) == want


def test_every_result_is_one_of_the_eleven_ui_locales():
    assert len(locales.UI_LOCALES) == 11 == len(set(locales.UI_LOCALES))
    for tag in locales.UI_LOCALES:
        assert locales.normalize_ui_locale(tag) == tag  # 不动点
    assert set(locales.REASON_LANGUAGES) == set(locales.UI_LOCALES)


def test_primary_subtag_table_is_the_same_as_the_frontend():
    """同源：locale.ts `normalizeLocale` 的 `case '<主子标签>': return '<界面语言>'` 与后端那张表逐条相同。"""
    src = LOCALE_TS.read_text(encoding="utf-8")
    body = src[src.index("export function normalizeLocale") :]
    body = body[: body.index("\n}\n")]
    ts = dict(re.findall(r"case '([a-z]+)':\s*return '([A-Za-z-]+)'", body))
    assert ts, "locale.ts 里没读出任何 `case … return …`：判据落空，先改这条用例"
    assert ts == locales._BY_PRIMARY  # noqa: SLF001
    # 中文那一支：三个地区子标签与 Hans / Hant 同前端
    assert "case 'zh':" in body and "'hans'" in body and "'hant'" in body
    for region in locales._HANT_REGIONS:  # noqa: SLF001
        assert f"p === '{region}'" in body


@pytest.mark.parametrize(
    ("locale", "want"),
    [
        ("ja-JP", "日本語"),
        ("ja", "日本語"),
        ("zh-TW", "繁體中文（台灣）"),
        ("zh-Hant-HK", "繁體中文（台灣）"),
        ("zh-Hans-HK", "简体中文"),
        ("es-MX", "español"),
        ("pt-PT", "português do Brasil"),
        ("en-US", "English"),
        ("nl-NL", "English"),  # 带了但认不出：English
        ("xx", "English"),
        (None, "简体中文"),  # 没带：沿用旧行为
        ("", "简体中文"),
        (7, "简体中文"),
    ],
)
def test_reason_language(locale, want):
    assert vectorplan.reason_language(locale) == want
    assert locales.reason_language(locale) == want


def test_layout_arrange_prompt_names_the_ui_language():
    assert "用日本語写" in layoutarrange.system_prompt("ja-JP")
    assert "用English写" in layoutarrange.system_prompt("nl")
    assert "用简体中文写" in layoutarrange.system_prompt(None)
    assert layoutarrange.REASON_LANGUAGES is vectorplan.REASON_LANGUAGES is locales.REASON_LANGUAGES


@pytest.mark.parametrize(
    ("locale", "name"),
    [
        ("zh-TW", "Traditional Chinese (Taiwan)"),
        ("zh-Hant-HK", "Traditional Chinese (Taiwan)"),
        ("zh-CN", "Simplified Chinese"),
        ("zh-Hans-HK", "Simplified Chinese"),
        ("ja-JP", "Japanese"),
        ("ko-KR", "Korean"),
        ("es-MX", "Spanish (Spain)"),
        ("fr-FR", "French"),
        ("de-DE", "German"),
        ("pt-PT", "Brazilian Portuguese"),
        ("ru-RU", "Russian"),
        ("it-IT", "Italian"),
    ],
)
def test_fix_session_language_rule(locale, name):
    rule = fixsession.language_rule(locale)
    assert f"The user's interface is in {name}." in rule
    if "Traditional" in name:
        assert "Simplified" not in rule


@pytest.mark.parametrize("locale", ["en-US", "en", "nl-NL", "", None])
def test_fix_session_language_rule_adds_nothing_for_english_or_unknown(locale):
    assert fixsession.language_rule(locale) == ""


@pytest.mark.parametrize(
    ("locale", "want"),
    [
        ("zh-CN", "zh"),
        ("zh", "zh"),
        ("zh-SG", "zh"),
        ("zh-Hans-HK", "zh"),
        ("zh-TW", "en"),  # 写进图里的词：繁体界面不拿简体字
        ("zh-Hant", "en"),
        ("zh-HK", "en"),
        ("ja-JP", "en"),
        ("en", "en"),
        ("fr", "en"),
        (None, "en"),
    ],
)
def test_mechanism_words_are_chinese_only_for_simplified_chinese(locale, want):
    assert mechgroup.locale_of(locale) == want


def test_mechanism_names_for_traditional_chinese_are_english():
    assert mechgroup.name_for("glyph:receptor_rtk", "EGFR", "zh-TW") == mechgroup.name_for(
        "glyph:receptor_rtk", "EGFR", "en"
    )
    assert mechgroup.name_for("glyph:receptor_rtk", "EGFR", "zh-CN") != mechgroup.name_for(
        "glyph:receptor_rtk", "EGFR", "zh-TW"
    )


@pytest.mark.parametrize(
    ("locale", "chinese"),
    [
        ("zh", True),
        ("zh-CN", True),
        ("zh-Hans-HK", True),
        ("zh-TW", False),
        ("zh-Hant-HK", False),
        ("en", False),
        (None, False),
    ],
)
def test_reference_edition_wording_is_chinese_only_for_simplified_chinese(locale, chinese):
    scope = referenceimage.edition(licensed=False, used_pro=False, locale=locale)["scope"]
    assert bool(re.search(r"[\u4e00-\u9fff]", scope)) is chinese, scope
