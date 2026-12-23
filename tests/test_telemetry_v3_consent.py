"""CONSENT_VERSION 2 -> 3（ADR 0134）：从**真实的 v2 已保存状态**升上来的四种人。

`test_telemetry.py` 里那组用例用的是 `CONSENT_VERSION + 1` 的猴子补丁，证明的是机制；这里钉的是这一次
升版本身：磁盘上写着 `consent_version: 2` 的配置，在当前代码下必须是什么样。

* 同意过 v2 的人：升级后一个字节都不发（**包括 `export_result`** 和所有老事件），直到重新同意；
* 重新同意保留原有 `install_id`，也不再补发 `telemetry_enabled`；
* 说过「不」的人：不被再问、保持静默；
* 从没问过的人：仍是 `unset`、没有 `install_id`；
* `TAVOTTO_NO_TELEMETRY=1`：压过一切，不弹框，也不生成 id。
"""

from __future__ import annotations

import pytest

from tavotto.engine import telemetry

EXPORT_RESULT = {
    "outcome": "done",
    "scope": "canvas",
    "pdf": True,
    "png": False,
    "eps": False,
    "tiff": False,
    "svg": False,
    "with_report": False,
    "delivered": 1,
}
V2_ID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def sent(monkeypatch, _isolated_user_config):
    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    yield box
    telemetry.reset_for_tests()


def _flush():
    assert telemetry.flush(5.0)


def _saved_v2(consent: str, *, with_id: bool = True) -> None:
    """把磁盘状态写成 v2 时代的样子（不经 `set_consent`，它会盖上当前版本号）。"""
    patch = {"consent": consent, "consent_version": 2, "ever_enabled": consent == "enabled"}
    if with_id:
        patch["install_id"] = V2_ID
    telemetry._save(patch)


def test_the_version_is_at_least_3():
    assert telemetry.CONSENT_VERSION >= 3


def test_v2_consent_authorizes_nothing_after_the_upgrade(sent):
    _saved_v2("enabled")
    assert telemetry.enabled() is False
    for name, props in (
        ("export_result", EXPORT_RESULT),
        ("export_completed", {"pdf": True}),
        ("app_started", {"app_mode": "browser"}),
    ):
        assert telemetry.capture(name, props) is False, name
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 2
    assert pub["enabled"] is False and pub["consent"] == "enabled"


def test_reconsent_keeps_the_install_id_and_enables_export_result(sent):
    _saved_v2("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    _flush()
    assert telemetry.install_id() == V2_ID, "重新同意不换 install_id"
    assert telemetry.settings()["consent_version"] == telemetry.CONSENT_VERSION
    assert telemetry.public_settings()["needs_reconsent"] is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is True
    _flush()
    assert [p["event"] for p in sent if p["event"] == "telemetry_enabled"] == [], "不是新用户"
    assert any(p["event"] == "export_result" for p in sent)
    assert {p["distinct_id"] for p in sent} == {V2_ID}


def test_a_user_who_declined_is_not_reprompted_and_stays_silent(sent):
    _saved_v2("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False, "说过不的人，升版不是再问一次的理由"
    assert pub["consent"] == "disabled" and pub["enabled"] is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    _flush()
    assert sent == []


def test_unset_stays_unset_with_no_install_id(sent):
    assert telemetry.settings()["consent"] == "unset"
    assert telemetry.public_settings()["needs_reconsent"] is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    _flush()
    assert sent == []
    assert telemetry.install_id() is None
    assert telemetry.settings()["consent"] == "unset"


def test_no_telemetry_env_wins_and_never_prompts(sent, monkeypatch):
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    # 同意过 v2 的人：不弹重新同意的框，也不发
    _saved_v2("enabled")
    pub = telemetry.public_settings()
    assert pub["hard_disabled"] is True and pub["needs_reconsent"] is False and not pub["enabled"]
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    # 即便已经是当前版本的同意，硬开关仍然压过
    telemetry._save({"consent_version": telemetry.CONSENT_VERSION})
    assert telemetry.enabled() is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    _flush()
    assert sent == []


@pytest.mark.parametrize("raw", ["v2", "3.0", 2.5, -1, True, None, [3], "²", "3" * 5000])
def test_malformed_saved_version_is_stale_consent_not_a_crash(sent, raw):
    """手改 / 旧版遗留的 `consent_version` 怪形状：不抛、不当成当前版本的同意（Codex #1103 P2）。"""
    telemetry._save({"consent": "enabled", "install_id": V2_ID, "ever_enabled": True})
    with telemetry.config.transaction() as cfg:
        cfg["telemetry"]["consent_version"] = raw
    assert telemetry.settings()["consent_version"] == 0
    assert telemetry.enabled() is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    assert telemetry.public_settings()["needs_reconsent"] is True


def test_numeric_string_version_is_read_as_that_version(sent):
    telemetry._save({"consent": "enabled", "install_id": V2_ID, "ever_enabled": True})
    with telemetry.config.transaction() as cfg:
        cfg["telemetry"]["consent_version"] = str(telemetry.CONSENT_VERSION)
    assert telemetry.settings()["consent_version"] == telemetry.CONSENT_VERSION
    assert telemetry.enabled() is True


# ---------------- CONSENT_VERSION 3 -> 4（ADR 0155 §11：mcp_tool_call 加 tavotto_list_journals）----------------
V3_ID = "66666666-7777-4888-8999-000000000000"
LIST_JOURNALS_CALL = {
    "tool": "tavotto_list_journals",
    "outcome": "ok",
    "error_class": "none",
    "duration_bucket": "lt_1s",
    "host": "claude",
    "elided": False,
}


def _saved_v3(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 3,
            "ever_enabled": consent == "enabled",
            "install_id": V3_ID,
        }
    )


def test_the_new_tool_name_is_in_the_closed_set():
    assert telemetry.CONSENT_VERSION >= 4
    assert "tavotto_list_journals" in telemetry.EVENTS["mcp_tool_call"]["tool"]["values"]


def test_v3_consent_authorizes_nothing_after_the_v4_upgrade(sent):
    _saved_v3("enabled")
    assert telemetry.enabled() is False
    assert telemetry.capture("mcp_tool_call", LIST_JOURNALS_CALL) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 3


def test_v4_reconsent_keeps_the_id_and_sends_the_list_journals_call(sent):
    _saved_v3("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V3_ID
    assert telemetry.capture("mcp_tool_call", LIST_JOURNALS_CALL) is True
    _flush()
    assert [p["event"] for p in sent if p["event"] == "telemetry_enabled"] == [], "不是新用户"
    assert {p["distinct_id"] for p in sent} == {V3_ID}


def test_a_user_who_declined_at_v3_is_not_reprompted_at_v4(sent):
    _saved_v3("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
    assert telemetry.capture("mcp_tool_call", LIST_JOURNALS_CALL) is False


# ---------------- CONSENT_VERSION 4 -> 5（ADR 0221 修订 §十三-7：ai_fix_session）----------------
V4_ID = "77777777-8888-4999-8aaa-000000000000"
FIX_SESSION = {
    "outcome": "fixed",
    "reason": "none",
    "steps": 3,
    "loop_nudged": False,
    "provider": "other",
}


def _saved_v4(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 4,
            "ever_enabled": consent == "enabled",
            "install_id": V4_ID,
        }
    )


def test_the_version_is_at_least_5():
    assert telemetry.CONSENT_VERSION >= 5


def test_v4_consent_authorizes_nothing_after_the_v5_upgrade(sent):
    _saved_v4("enabled")
    assert telemetry.enabled() is False
    assert telemetry.capture("ai_fix_session", FIX_SESSION) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 4


def test_v5_reconsent_keeps_the_id_and_sends_the_fix_session(sent):
    _saved_v4("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V4_ID
    assert telemetry.capture("ai_fix_session", FIX_SESSION) is True
    _flush()
    assert [p["event"] for p in sent if p["event"] == "telemetry_enabled"] == [], "不是新用户"
    assert {p["distinct_id"] for p in sent} == {V4_ID}


def test_a_user_who_declined_at_v4_is_not_reprompted_at_v5(sent):
    _saved_v4("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
    assert telemetry.capture("ai_fix_session", FIX_SESSION) is False
    _flush()
    assert sent == []


# ---------------- CONSENT_VERSION 5 -> 6（ADR 0231 三期：data_figure_result）----------------
V5_ID = "99999999-aaaa-4bbb-8ccc-111111111111"
DATA_FIGURE_RESULT = {"outcome": "drawn", "data_check": "verified", "source": "direct"}


def _saved_v5(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 5,
            "ever_enabled": consent == "enabled",
            "install_id": V5_ID,
        }
    )


def test_the_version_is_at_least_6():
    assert telemetry.CONSENT_VERSION >= 6


def test_v5_consent_authorizes_nothing_after_the_v6_upgrade(sent):
    """旧同意不再授权任何发送——包括 v5 时就在发的老事件，更不用说新事件。"""
    _saved_v5("enabled")
    assert telemetry.enabled() is False
    assert telemetry.capture("data_figure_result", DATA_FIGURE_RESULT) is False
    assert telemetry.capture("ai_fix_session", FIX_SESSION) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 5


def test_v6_reconsent_keeps_the_id_and_sends_the_data_figure_result(sent):
    _saved_v5("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V5_ID, "重新同意不换 install_id"
    assert telemetry.capture("data_figure_result", DATA_FIGURE_RESULT) is True
    _flush()
    assert [p for p in sent if p["event"] == "telemetry_enabled"] == [], "不是新用户"
    assert {p["distinct_id"] for p in sent} == {V5_ID}
    assert [p["event"] for p in sent] == ["data_figure_result"]


def test_a_user_who_declined_at_v5_is_not_reprompted_at_v6(sent):
    _saved_v5("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
    assert telemetry.capture("data_figure_result", DATA_FIGURE_RESULT) is False
    _flush()
    assert sent == []


# ---------------- CONSENT_VERSION 6 -> 7（pro_feature_result）----------------
V6_ID = "99999999-aaaa-4bbb-8ccc-222222222222"
PRO_FEATURE_RESULT = {"feature": "submission_check", "outcome": "done", "reason": "none"}


def _saved_v6(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 6,
            "ever_enabled": consent == "enabled",
            "install_id": V6_ID,
        }
    )


def test_the_version_is_at_least_7():
    assert telemetry.CONSENT_VERSION >= 7


def test_v6_consent_needs_reconsent_and_sends_nothing_after_the_v7_upgrade(sent):
    """beta 里同意过 6 的人不被静默涵盖：重新征求，之前一个字节都不发（包括 6 时就在发的老事件）。"""
    _saved_v6("enabled")
    assert telemetry.enabled() is False
    assert telemetry.capture("pro_feature_result", PRO_FEATURE_RESULT) is False
    assert telemetry.capture("data_figure_result", DATA_FIGURE_RESULT) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 6


def test_v7_reconsent_keeps_the_id_and_sends_the_pro_feature_result(sent):
    _saved_v6("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V6_ID, "重新同意不换 install_id"
    assert telemetry.capture("pro_feature_result", PRO_FEATURE_RESULT) is True
    _flush()
    assert [p["event"] for p in sent] == ["pro_feature_result"]
    assert {p["distinct_id"] for p in sent} == {V6_ID}


def test_a_user_who_declined_at_v6_is_not_reprompted_at_v7(sent):
    _saved_v6("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
    assert telemetry.capture("pro_feature_result", PRO_FEATURE_RESULT) is False
    _flush()
    assert sent == []


# --------------------------------------------------------------------------- 7 -> 8（`script_run_result`；v1.0.0 公开发行的是 7）
V7_ID = "77777777-aaaa-4bbb-8ccc-333333333333"
SCRIPT_RUN_RESULT = {
    "outcome": "succeeded",
    "executions": 2,
    "native_runs": 1,
    "fell_back": True,
    "asked_user": False,
    "code": "none",
    "declined": "none",
    "app_mode": "desktop",
    "elapsed_bucket": "1_5s",
    "blocked_savefig": True,
    "blocked_write": False,
    "blocked_delete": False,
    "blocked_rename": False,
    "blocked_probe": False,
    "blocked_listdir": False,
    "blocked_other": False,
}


def _saved_v7(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 7,
            "ever_enabled": consent == "enabled",
            "install_id": V7_ID,
        }
    )


def test_the_version_is_at_least_8():
    assert telemetry.CONSENT_VERSION >= 8


def test_v7_consent_needs_reconsent_and_sends_nothing_after_the_v8_upgrade(sent):
    """v1.0.0 公开发行的是 7：同意过 7 的人升级后被重新征求，之前一个字节都不发（包括 7 时就在发的老事件）。"""
    _saved_v7("enabled")
    assert telemetry.enabled() is False
    assert telemetry.capture("script_run_result", SCRIPT_RUN_RESULT) is False
    assert telemetry.capture("pro_feature_result", PRO_FEATURE_RESULT) is False
    assert telemetry.capture("export_result", EXPORT_RESULT) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 7


def test_v8_reconsent_keeps_the_id_and_sends_the_script_run_result(sent):
    _saved_v7("enabled")
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V7_ID, "重新同意不换 install_id"
    assert telemetry.capture("script_run_result", SCRIPT_RUN_RESULT) is True
    _flush()
    assert [p["event"] for p in sent] == ["script_run_result"]
    assert {p["distinct_id"] for p in sent} == {V7_ID}


def test_a_user_who_declined_at_v7_is_not_reprompted_at_v8(sent):
    _saved_v7("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
    assert telemetry.capture("script_run_result", SCRIPT_RUN_RESULT) is False
    _flush()
    assert sent == []


# --------------------------------------------------------------------------- 8 -> 9（`pro_feature_result` 多三项功能）
def _saved_v8(consent: str) -> None:
    telemetry._save(
        {
            "consent": consent,
            "consent_version": 8,
            "ever_enabled": consent == "enabled",
            "install_id": V7_ID,
        }
    )


def test_the_version_is_9():
    assert telemetry.CONSENT_VERSION == 9


def test_v8_consent_needs_reconsent_and_sends_nothing_until_then(sent):
    _saved_v8("enabled")
    revise = {"feature": "change_plan_revise", "outcome": "done", "reason": "none"}
    assert telemetry.enabled() is False
    assert telemetry.capture("pro_feature_result", revise) is False
    assert telemetry.capture("script_run_result", SCRIPT_RUN_RESULT) is False
    _flush()
    assert sent == []
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is True and pub["saved_consent_version"] == 8
    telemetry.set_consent(telemetry.CONSENT_ENABLED, source="first_run")
    assert telemetry.install_id() == V7_ID, "重新同意不换 install_id"
    assert telemetry.capture("pro_feature_result", revise) is True
    _flush()
    assert [p["event"] for p in sent] == ["pro_feature_result"]


def test_a_user_who_declined_at_v8_is_not_reprompted_at_v9(sent):
    _saved_v8("disabled")
    pub = telemetry.public_settings()
    assert pub["needs_reconsent"] is False and pub["consent"] == "disabled"
