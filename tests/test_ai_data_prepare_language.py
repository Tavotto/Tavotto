# ruff: noqa: F811, F401 - `root` / `_isolated` 是从 test_ai_data_prepare_session 导入的 fixture
"""数据整理里「界面语言」只以语言代码的形式进首条消息（ADR 0215 修订 2026-12-11）。

判据的主语是**发给模型的首条消息**（假模型记下它看到的 `history[0]`）：
* 请求带 `locale`（`zh-CN` / `en_US` / `zh`）→ 首条消息有一行语言名；用户没写请求（默认那一句）时再多一句「用写给用户看的话按界面语言写」；
* 没带 / 闭集外（`nl`、乱码、非字符串；十一门界面语言之外）→ 首条消息与没有这个功能时逐字相同（不猜、不报错）；
* 「接着说」沿用会话起头记下的语言，新请求带了新的就以新的为准；
* 语言代码之外的东西（`locale` 原文）不进首条消息。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_prepare_session as ps
from tavotto.engine.agent_runner import prepare_tools
from test_ai_data_prepare import GOOD
from test_ai_data_prepare_session import (  # noqa: F401 - fixture
    SCOPE,
    Counting,
    _isolated,
    finish_turns,
    root,
    start,
)

DEFAULT = ps.DEFAULT_INSTRUCTION


class Peek(Counting):
    """记下首条消息。"""

    def __init__(self, turns):
        super().__init__(turns)
        self.first: list[str] = []

    def complete(self, *, history, **kw):
        if self.requests == 0:
            self.first.append(history[0].text)
        return super().complete(history=history, **kw)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("zh-CN", "zh"),
        ("zh_CN", "zh"),
        ("ZH", "zh"),
        ("en-US", "en"),
        ("en_us", "en"),
        ("zh-TW", "zh-TW"),
        ("zh-Hant", "zh-TW"),
        ("zh_HK", "zh-TW"),
        ("zh-Hans-HK", "zh"),
        ("ja-JP", "ja"),
        ("ko", "ko"),
        ("es-MX", "es"),
        ("fr-FR", "fr"),
        ("de-DE", "de"),
        ("pt-PT", "pt"),
        ("ru-RU", "ru"),
        ("it-IT", "it"),
        ("nl-NL", None),
        ("", None),
        ("zh" * 20, None),
        (None, None),
        (7, None),
        ({"zh": 1}, None),
    ],
)
def test_only_a_closed_set_of_language_codes_is_accepted(raw, code):
    assert prepare_tools.normalize_language(raw) == code


def first_message(root, **kw) -> str:
    model = Peek(finish_turns())
    start(root, model, **kw)
    return model.first[0]


def test_the_first_message_names_the_interface_language_and_nothing_else_of_the_locale(root):
    text = first_message(root, locale="zh-CN", instruction="Plot something")
    assert "Interface language: Simplified Chinese (zh)." in text
    assert "zh-CN" not in text
    # 用户写了请求：不再多一句「默认」的说明，请求仍原样在
    assert "wrote no request" not in text and "Plot something" in text


def test_traditional_chinese_is_not_named_as_simplified(root):
    """繁体中文界面（zh-TW / zh-Hant-HK）的首条消息点名繁体，不能落成简体（与前端 `normalizeLocale` 同一归档）。"""
    for locale in ("zh-TW", "zh-Hant-HK"):
        text = first_message(root, locale=locale, instruction="Plot something")
        assert "Interface language: Traditional Chinese (Taiwan) (zh-TW)." in text, locale
        assert "Simplified Chinese" not in text, locale


def test_with_no_user_request_the_model_is_told_to_use_the_interface_language(root):
    text = first_message(root, locale="en-US", instruction=None)
    assert "Interface language: English (en)." in text
    assert "wrote no request" in text and DEFAULT in text


@pytest.mark.parametrize("locale", [None, "", "nl-NL", "x", 5])
def test_without_a_known_language_the_first_message_is_unchanged(root, locale):
    base = first_message(root, instruction="tidy it")
    assert "Interface language" not in base
    assert first_message(root, locale=locale, instruction="tidy it") == base


def test_continue_keeps_the_language_of_the_start_and_a_new_one_wins(root):
    job = start(root, Counting(finish_turns()), locale="zh-CN", instruction="first")
    assert job.language == "zh"
    again = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "second", model=again)
    assert "Interface language: Simplified Chinese (zh)." in again.first[0]
    third = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "third", model=third, locale="en")
    assert "Interface language: English (en)." in third.first[0]
    assert job.language == "en"


def test_the_system_prompt_asks_for_the_users_language_not_a_fixed_one():
    p = " ".join(prepare_tools.PREPARE_SYSTEM_PROMPT.split())
    assert "language of the user's own request" in p and "interface language" in p


def test_the_outgoing_list_in_the_module_docstring_names_the_language_code():
    doc = prepare_tools.__doc__
    assert "界面语言" in doc and "只有语言代码" in doc
