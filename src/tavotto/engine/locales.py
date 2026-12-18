"""界面语言标签的规范化（后端侧），以及几处按界面语言选写给模型的语言名。

前端把 `currentLocale()`（十一门界面语言之一）随请求带过来；后端各处按界面语言分支时，**先经
`normalize_ui_locale` 归档再判**，不要各自 `startswith("zh")` / `split("-")[0]`——那样会把
繁体中文（zh-TW / zh-Hant / zh-HK）当成简体中文。

纯标准库：Flask 父进程 import 链上的模块（`process-boundaries.md`）。
"""

from __future__ import annotations

#: 一档：zh-CN / en-US；二档：其余九门（与 `web/src/i18n/locale.ts` 的 `PRIMARY_LOCALES` / `SECONDARY_LOCALES` 同一份名单）
UI_LOCALES = (
    "zh-CN",
    "en-US",
    "ja-JP",
    "ko-KR",
    "zh-TW",
    "es-ES",
    "fr-FR",
    "de-DE",
    "pt-BR",
    "ru-RU",
    "it-IT",
)

#: 主子标签 → 界面语言（中文另判，见 `normalize_ui_locale`）
_BY_PRIMARY = {
    "en": "en-US",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "es": "es-ES",
    "fr": "fr-FR",
    "de": "de-DE",
    "pt": "pt-BR",
    "ru": "ru-RU",
    "it": "it-IT",
}

#: 台湾 / 香港 / 澳门地区子标签：字形是繁体，归 zh-TW
_HANT_REGIONS = ("tw", "hk", "mo")


def normalize_ui_locale(tag: object) -> str | None:
    """BCP-47 标签 → 十一门界面语言之一；认不出（含非字符串、空串）回 None，由调用方决定退到哪儿。

    **严格同源**：必须与 `web/src/i18n/locale.ts` 的 `normalizeLocale`、`src-tauri/src/i18n.rs` 的
    `normalize` 逐分支保持一致，改一侧必须同步另外两侧。规则：去首尾空白、小写、`_` → `-`、按 `-` 切开；
    主子标签 `zh`：任一段是 `hans` → zh-CN；否则任一段是 `hant` 或 `tw` / `hk` / `mo` → zh-TW；其余 zh-CN。
    `en` → en-US，`ja` → ja-JP，`ko` → ko-KR，`es`（含 es-MX、es-419）→ es-ES，`fr` → fr-FR，`de` → de-DE，
    `pt`（含 pt-PT）→ pt-BR，`ru` → ru-RU，`it` → it-IT，其余 None。
    """
    if not isinstance(tag, str):
        return None
    lower = tag.strip().lower().replace("_", "-")
    if not lower:
        return None
    parts = lower.split("-")
    if parts[0] == "zh":
        if "hans" in parts:
            return "zh-CN"
        if "hant" in parts or any(p in _HANT_REGIONS for p in parts):
            return "zh-TW"
        return "zh-CN"
    return _BY_PRIMARY.get(parts[0])


def is_simplified_chinese(tag: object) -> bool:
    """界面是简体中文（`normalize_ui_locale == "zh-CN"`）。写进用户图里的词、只有中 / 英两份的文案用它判：
    繁体中文界面拿英文，不拿简体。"""
    return normalize_ui_locale(tag) == "zh-CN"


#: 界面语言 → 模型写给用户看的那句话（`unhandled.reason` 等）用的语言名，写在中文系统提示里（`vectorplan` / `layoutarrange`）。
#: 用该语言自己的叫法，模型更不容易写串
REASON_LANGUAGES = {
    "zh-CN": "简体中文",
    "en-US": "English",
    "ja-JP": "日本語",
    "ko-KR": "한국어",
    "zh-TW": "繁體中文（台灣）",
    "es-ES": "español",
    "fr-FR": "français",
    "de-DE": "Deutsch",
    "pt-BR": "português do Brasil",
    "ru-RU": "русский",
    "it-IT": "italiano",
}


def reason_language(locale: object) -> str:
    """请求里的 `locale` → 语言名。没带（None / 非字符串 / 空串）= 简体中文（沿用旧行为）；带了但认不出 = English
    （与前端「系统语言不在十一门里落 en-US」一致）。"""
    if not isinstance(locale, str) or not locale.strip():
        return REASON_LANGUAGES["zh-CN"]
    return REASON_LANGUAGES[normalize_ui_locale(locale) or "en-US"]
