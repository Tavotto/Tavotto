"""修复会话结束的匿名统计 `ai_fix_session`（ADR 0221 修订 §十三-7）。

判据的主语：**出站 payload**（`telemetry._post` 收到的东西）与**白名单校验器**（`telemetry.validate`）。
词表对拍：工具名 / 结果码 / 提供方 / 公开包名单各自对着真出处（注册表、`fixtools/` 源码里的错误码字面量、`ai_catalog.json`、`depresolve`）。
"""

from __future__ import annotations

import ast
import dataclasses
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import ai_catalog, depresolve, fixtelemetry, fixtools, telemetry
from tavotto.engine.agent_runner import loop
from tavotto.engine.fixtools import REGISTRY, FixContext
from tavotto.engine.fixtools.base import err

SECRET = "sk-LIVE-SECRET-9f8e7d"
PATHISH = "/Users/alice/private-thesis/data_2024.csv"
FIXTOOLS = Path(fixtools.__file__).parent


# ----------------------------------------------------------------- 词表对拍
def test_tools_equal_the_registry():
    assert list(fixtelemetry.TOOLS) == list(REGISTRY)


def _literal_codes() -> set[str]:
    out: set[str] = set()
    for f in [*FIXTOOLS.glob("*.py")]:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "id", getattr(n.func, "attr", None))
            if name == "err" and n.args and isinstance(n.args[0], ast.Constant):
                out.add(n.args[0].value)
            if name == "_failed" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                out.add(n.args[1].value)
    return out


def test_every_literal_tool_error_code_is_in_the_closed_set():
    missing = _literal_codes() - set(fixtelemetry.CODES)
    assert not missing, f"新的稳定错误码要补进 fixtelemetry.CODES 与代理契约：{sorted(missing)}"


def test_known_dynamic_code_families_are_in_the_closed_set():
    from tavotto.engine import sourcebuild
    from tavotto.engine.fixtools import syscomponents  # noqa: F401

    assert set(fixtools.REFUSED_BEFORE_ACTING) <= set(fixtelemetry.CODES)
    consts = {getattr(sourcebuild, n) for n in dir(sourcebuild) if n.startswith("CODE_")}
    assert consts <= set(fixtelemetry.CODES)


def test_providers_equal_the_catalog_vendor_ids():
    ids = [v["id"] for v in ai_catalog.load_vendors()]
    assert list(fixtelemetry.CATALOG_PROVIDERS) == ids
    assert all(re.fullmatch(r"[a-z0-9_]+", p) for p in fixtelemetry.PROVIDERS)


def test_reasons_cover_the_loop_done_reasons():
    assert set(loop.DONE_REASONS) <= set(fixtelemetry.REASONS)


def test_shapes_cover_the_hint_table_and_fix_kinds_are_registry_tools():
    assert set(fixtools.hints.HINTS) <= set(fixtelemetry.SHAPES)
    assert {s for s, _ in fixtools.hints.TRACE_SHAPES} <= set(fixtelemetry.SHAPES)
    assert set(fixtelemetry.FIX_KINDS) - {"none", "other"} <= set(REGISTRY)


def test_public_packages_equal_the_shipped_curated_lists():
    expect = {depresolve.normalize_distribution(v) for v in depresolve.CURATED.values()} | {
        depresolve.normalize_distribution(n) for n in depresolve.SAME_NAME
    }
    assert set(fixtelemetry.PUBLIC_PACKAGES) == expect


# ----------------------------------------------------------------- 属性
def _ctx(tmp_path) -> FixContext:
    return FixContext("fx_t", tmp_path, home=tmp_path)


def _session(ctx, **kw):
    base = dict(
        outcome="fixed",
        reason="",
        steps=4,
        endpoint=None,
        cli=False,
        cli_agent="",
        ctx=ctx,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_properties_pass_the_validator_and_carry_no_free_text(tmp_path):
    ctx = _ctx(tmp_path)
    # 一个读文件失败（结果文字里带路径与密钥）+ 一次成功
    fixtelemetry.note_result(ctx, "read_file", "not_found")
    fixtelemetry.note_result(ctx, "read_file", "")
    fixtelemetry.note_result(ctx, "try_run", f"weird code {SECRET} {PATHISH}")
    fixtelemetry.note_result(ctx, "not_a_real_tool", "bad_arguments")
    ctx.first_shape = f"shape {PATHISH}"
    ctx.fix_package = ("acme-internal-utils", "==1.2.3")
    ctx.fix_tools.append("install_packages")
    props = fixtelemetry.properties(
        _session(ctx, endpoint=("p", SECRET, f"https://{SECRET}.example/v1"))
    )
    clean = telemetry.validate("ai_fix_session", props)
    assert clean == props
    blob = json.dumps(props)
    assert (
        SECRET not in blob and "alice" not in blob and "thesis" not in blob and "acme" not in blob
    )
    assert props["calls_read_file"] == 2 and props["fails_read_file"] == 1
    assert props["code_not_found"] == 1 and props["code_ok"] == 1
    assert props["code_other"] == 1, "表外的码折成 other"
    assert "calls_not_a_real_tool" not in props, "表外工具名直接不记"
    assert props["last_error_tool"] == "try_run" and props["last_error_code"] == "other"
    assert props["problem_shape"] == "other"
    assert props["provider"] == "custom"
    assert props["package"] == "other" and "package_version" not in props


def test_allowlisted_package_sends_name_and_version(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.fix_package = ("scikit-learn", "==1.5.2")
    ctx.fix_tools.append("install_packages")
    ctx.first_shape = "missing_dependency"
    props = fixtelemetry.properties(_session(ctx))
    telemetry.validate("ai_fix_session", props)
    assert props["package"] == "scikit_learn" and props["package_version"] == "1.5.2"
    assert props["problem_shape"] == "missing_dependency"
    assert props["fix_kind"] == "install_packages"


@pytest.mark.parametrize(
    "spec", ["==1.0; rm -rf /", "==not a version", ">=1.2", "", "==1.2.3.4.5.6", "==" + "9" * 40]
)
def test_malformed_or_non_pin_versions_are_dropped(tmp_path, spec):
    ctx = _ctx(tmp_path)
    ctx.fix_package = ("numpy", spec)
    props = fixtelemetry.properties(_session(ctx))
    telemetry.validate("ai_fix_session", props)
    assert props["package"] == "numpy" and "package_version" not in props


def test_unknown_shape_kind_and_reason_become_other(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.first_shape = "brand_new_shape"
    ctx.fix_tools.append("some_future_tool")
    props = fixtelemetry.properties(_session(ctx, reason="surprise_reason"))
    assert props["problem_shape"] == "other" and props["fix_kind"] == "other"
    props = fixtelemetry.properties(_session(ctx, outcome="not_fixed", reason="surprise_reason"))
    assert props["reason"] == "other" and props["fix_kind"] == "none"
    props = fixtelemetry.properties(_session(_ctx(tmp_path), outcome="weird"))
    assert props["outcome"] == "failed" and props["problem_shape"] == "none"
    assert props["package"] == "none"


def test_attempts_rollbacks_and_cli_provider(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.attempts.extend([{}, {}, {}])
    fixtelemetry.note_result(ctx, "rollback", "")
    props = fixtelemetry.properties(_session(ctx, cli=True, cli_agent="codex"))
    assert props["attempts"] == 3 and props["rollbacks"] == 1 and props["provider"] == "cli_codex"
    assert props["loop_nudged"] is False
    ctx.loop_nudged = True
    assert fixtelemetry.properties(_session(ctx))["loop_nudged"] is True


def test_catalog_url_maps_to_the_vendor_and_typed_url_is_custom(tmp_path):
    ctx = _ctx(tmp_path)
    s = _session(ctx, endpoint=("x", "m", "https://api.deepseek.com/anthropic/"))
    assert fixtelemetry.properties(s)["provider"] == "deepseek"
    s = _session(ctx, endpoint=("x", "m", "https://my-relay.example/v1"))
    assert fixtelemetry.properties(s)["provider"] == "custom"


def test_run_tool_counts_codes_without_the_result_text(tmp_path):
    """真走 `run_tool`：结果文字里的路径 / 密钥不进计数。"""
    ctx = _ctx(tmp_path)

    def handler(c, a):
        return err("not_found", f"cannot open {PATHISH} using {SECRET}")

    patched = dataclasses.replace(REGISTRY["read_file"], handler=handler)
    fixtools.run_tool(patched, ctx, {"path": "x"}, None)
    fixtools.run_tool(REGISTRY["read_file"], ctx, "not-an-object", None)
    props = fixtelemetry.properties(_session(ctx))
    assert props["calls_read_file"] == 2 and props["code_not_found"] == 1
    assert props["code_bad_arguments"] == 1
    assert SECRET not in json.dumps(props) and "alice" not in json.dumps(props)


def test_worst_case_payload_fits_the_proxy_body_limit():
    spec = telemetry.EVENTS["ai_fix_session"]
    props = {
        k: (
            fixtelemetry.COUNT_MAX
            if v["kind"] == "int"
            else True
            if v["kind"] == "bool"
            else "1.2.3"
            if v["kind"] == "version"
            else max(v["values"], key=len)
        )
        for k, v in spec.items()
    }
    payload = {
        "schema_version": 1,
        "distinct_id": "x" * 36,
        "event": "ai_fix_session",
        "properties": {**telemetry._auto_props(), **props},
    }
    assert len(json.dumps(payload)) < 8 * 1024 - 1024


# ----------------------------------------------------------------- 反证：白名单拦自由文本
def test_validator_rejects_free_text_properties():
    for prop, value in (("path", PATHISH), ("error_text", "boom"), ("package_name", "numpy")):
        with pytest.raises(telemetry._Invalid):
            telemetry.validate("ai_fix_session", {"outcome": "fixed", prop: value})
    with pytest.raises(telemetry._Invalid):
        telemetry.validate("ai_fix_session", {"outcome": SECRET})
    with pytest.raises(telemetry._Invalid):
        telemetry.validate("ai_fix_session", {"package": "acme-internal-utils"})
    with pytest.raises(telemetry._Invalid):
        telemetry.validate("ai_fix_session", {"package_version": "1.0/../etc"})


# ----------------------------------------------------------------- 端到端：收尾 → 出站
@pytest.fixture
def sent(monkeypatch, _isolated_user_config):
    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    yield box
    telemetry.reset_for_tests()


def _settled(tmp_path, monkeypatch):
    """跑一个会话到 `_settle`：假 CLI 立刻退出 = `failed / cli_no_tools`。"""
    from tavotto.engine import fixsession
    from test_fixmcp import start_session, wait_finished  # noqa: PLC0415

    fixsession.SESSIONS.reset_for_tests()
    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    box = SimpleNamespace(home=home, proj=proj, tmp=tmp_path, data=tmp_path / "data")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(box.data))
    s, _ = start_session(box, [sys.executable, "-c", "pass"], cli_agent="claude")
    wait_finished(s)
    fixsession.SESSIONS.reset_for_tests()
    return s


def test_settle_sends_one_event_when_consented(sent, tmp_path, monkeypatch):
    telemetry.set_consent(telemetry.CONSENT_ENABLED)
    assert telemetry.flush(5.0)
    sent.clear()
    s = _settled(tmp_path, monkeypatch)
    assert telemetry.flush(5.0)
    events = [p for p in sent if p["event"] == "ai_fix_session"]
    assert len(events) == 1
    props = events[0]["properties"]
    assert props["outcome"] == "failed" and props["provider"] == "cli_claude"
    assert s.id not in json.dumps(events[0]) and str(tmp_path) not in json.dumps(events[0])


def test_settle_sends_nothing_without_consent_or_when_disabled(sent, tmp_path, monkeypatch):
    _settled(tmp_path, monkeypatch)  # unset
    telemetry.set_consent(telemetry.CONSENT_DISABLED)
    _settled(tmp_path, monkeypatch)
    assert telemetry.flush(5.0)
    assert [p for p in sent if p["event"] == "ai_fix_session"] == []


def test_settle_never_raises_when_capture_explodes(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("telemetry down")

    monkeypatch.setattr(telemetry, "capture", boom)
    s = _settled(tmp_path, monkeypatch)
    assert s.state == "finished"


def test_reference_lookup_tools_use_neutral_names_in_the_event():
    """查资料两个工具在事件里换成别名：匿名统计的事件定义不许出现 reference / attachment 字样（参考图附件看护）。"""
    assert "search_fix_references" in fixtelemetry.TOOLS and "read_reference" in fixtelemetry.TOOLS
    assert (
        "lookup_fix_docs" in fixtelemetry.EVENT_TOOLS
        and "read_lookup_page" in fixtelemetry.EVENT_TOOLS
    )
    text = " ".join(fixtelemetry.EVENT_TOOLS).lower()
    assert "reference" not in text and "attachment" not in text
