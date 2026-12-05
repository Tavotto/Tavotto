"""已知问题表（ADR 0221 §二）：表的 schema、匹配器、挂进修复工具结果与反馈说明。

判据的主语：表文件本身的结构；匹配器只看结构化字段；工具结果里的 `known_issue` 与反馈说明里的 `known_issue_id`。
一切在 tmp_path 的假主目录里；平台与版本用 monkeypatch，不碰真实环境。
"""

from __future__ import annotations

import json
from importlib import resources

import pytest
from packaging.version import Version

import tavotto
from tavotto.engine import envdiag, knownissues
from tavotto.engine.fixtools import REGISTRY, runreport
from tests.test_fixasks import make_ctx as ask_ctx
from tests.test_fixtools import call, make_ctx
from tests.test_fixtools_change import (  # noqa: F401
    FakeEnv,
    box as box,  # noqa: F401
    change_ctx,
    fake_python,
)

SELFTEST = {"stage": "error_reply", "worker_code": "safe_file_operation_blocked", "exit_code": 1}
CODE = "dependency_worker_selftest_failed"


def _entries() -> list[dict]:
    raw = resources.files("tavotto").joinpath("resources", "known_issues.json").read_text("utf-8")
    return json.loads(raw)["issues"]


# =========================================================================== 表的 schema
def test_every_entry_is_well_formed_and_ids_are_unique():
    entries = _entries()
    assert entries
    assert len({e["id"] for e in entries}) == len(entries)
    for e in entries:
        assert set(e["match"]) <= knownissues.MATCH_KEYS
        m = e["match"]
        # 至少认一样东西：错误码，或 R 的闭集事实（缺 Cairo 没有失败码，ADR 0221 修订 §十二-10）
        assert (isinstance(m.get("error_code"), str) and m["error_code"]) or "r_fact" in m, e["id"]
        if "r_fact" in m:
            assert m["r_fact"] in knownissues.R_FACTS, e["id"]
        for key in ("summary_zh", "summary_en"):
            assert isinstance(e[key], str) and e[key].strip()
        work = e["workaround"]
        assert all(t in REGISTRY for t in work["tools"])
        assert work["user_steps_zh"].strip() and work["user_steps_en"].strip()


def test_fixed_in_is_never_earlier_than_the_upper_bound_of_the_affected_versions():
    for e in _entries():
        top = (e["match"].get("versions") or {}).get("max")
        if top is not None and e.get("fixed_in") is not None:
            assert Version(e["fixed_in"]) > Version(top), e["id"]


def test_first_entry_names_the_real_button_text():
    e = next(x for x in _entries() if x["id"] == "selftest-guard-blocks-own-output")
    assert "换用我的 Python" in e["workaround"]["user_steps_zh"]
    assert "Use my own Python" in e["workaround"]["user_steps_en"]


# =========================================================================== 匹配器
def test_matches_on_structured_fields():
    hits = knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="0.21.3")
    assert [h["id"] for h in hits] == ["selftest-guard-blocks-own-output"]
    assert knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="0.20.0")


def test_no_hit_outside_the_version_range_or_on_another_platform():
    assert not knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="1.0.0")
    assert not knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="0.21.4")
    assert not knownissues.match(CODE, selftest=SELFTEST, os_name="macos", version="0.21.3")
    assert not knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version=None)
    assert not knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="dev?")


def test_no_hit_on_other_codes_stages_or_without_the_selftest_shape():
    kw = {"os_name": "windows", "version": "0.21.3"}
    assert not knownissues.match("dependency_install_failed", selftest=SELFTEST, **kw)
    assert not knownissues.match(CODE, selftest={**SELFTEST, "stage": "timeout"}, **kw)
    assert not knownissues.match(CODE, selftest={**SELFTEST, "worker_code": None}, **kw)
    assert not knownissues.match(CODE, **kw)
    assert not knownissues.match("", selftest=SELFTEST, **kw)


def test_fact_follows_the_ui_language():
    e = knownissues.match(CODE, selftest=SELFTEST, os_name="windows", version="0.21.3")[0]
    zh, en = knownissues.fact(e, "zh"), knownissues.fact(e, "en")
    assert zh["id"] == en["id"] and zh["fixed_in"] == "1.0.0"
    assert "已知" in zh["summary"] and "Known issue" in en["summary"]
    assert zh["workaround"]["tools"] == ["change_python"]
    assert knownissues.language_of("zh-CN") == "zh" and knownissues.language_of("en-US") == "en"
    assert knownissues.language_of(None) == "en"


# =========================================================================== 工具结果
@pytest.fixture
def affected(monkeypatch):
    """装成「0.21.3 的 Windows、最近一代自检被守卫拦」。"""
    monkeypatch.setattr(tavotto, "__version__", "0.21.3")
    monkeypatch.setattr(knownissues, "os_name", lambda: "windows")
    monkeypatch.setattr(envdiag, "recent", lambda _p: [{"error_code": CODE, "selftest": SELFTEST}])


def _report(code: str) -> dict:
    return {"phase": "failed", "outcome": {"code": code}, "result": {"error": {"code": code}}}


def test_read_run_report_carries_the_known_issue_in_the_session_language(box, affected):
    ctx = make_ctx(box, report=lambda: _report(CODE), locale="zh-CN")
    r = call(ctx, "read_run_report", {})
    body = json.loads(r.content)
    assert body["known_issue"]["id"] == "selftest-guard-blocks-own-output"
    assert "已知" in body["known_issue"]["summary"]
    assert list(body)[0] == "known_issue"
    en = call(make_ctx(box, report=lambda: _report(CODE)), "read_run_report", {})
    assert "Known issue" in json.loads(en.content)["known_issue"]["summary"]


def test_read_run_report_has_no_known_issue_for_other_failures_or_fixed_versions(
    box, affected, monkeypatch
):
    other = call(make_ctx(box, report=lambda: _report("script_error")), "read_run_report", {})
    assert "known_issue" not in json.loads(other.content)
    monkeypatch.setattr(tavotto, "__version__", "1.0.0")
    fixed = call(make_ctx(box, report=lambda: _report(CODE)), "read_run_report", {})
    assert "known_issue" not in json.loads(fixed.content)


def test_failed_change_tools_carry_the_known_issue(box, affected):
    def fail(*_a):
        return {"ok": False, "code": CODE, "done": []}

    env = FakeEnv()
    env.installer = fail
    ctx = change_ctx(box, env, python_changer=fail, locale="en-US")
    r = call(ctx, "install_packages", {"env": "e", "packages": ["seaborn"]})
    assert r.is_error and r.code == CODE
    assert "known_issue:" in r.content and "selftest-guard-blocks-own-output" in r.content
    c = call(ctx, "change_python", {})
    assert c.is_error and "selftest-guard-blocks-own-output" in c.content


def test_failed_change_tool_with_an_unrelated_code_has_no_known_issue(box, affected):
    env = FakeEnv()
    env.installer = lambda *_a: {"ok": False, "code": "dependency_not_found", "done": []}
    ctx = change_ctx(box, env)
    r = call(ctx, "install_packages", {"env": "e", "packages": ["seaborn"]})
    assert "known_issue" not in r.content


def test_explicit_selftest_shape_from_the_executor_is_used(box, monkeypatch):
    monkeypatch.setattr(tavotto, "__version__", "0.21.3")
    monkeypatch.setattr(knownissues, "os_name", lambda: "windows")
    monkeypatch.setattr(envdiag, "recent", lambda _p: [])
    ctx = make_ctx(box)
    assert runreport.known_issue_text(ctx, CODE) == ""
    assert "selftest-guard" in runreport.known_issue_text(ctx, CODE, SELFTEST)


# =========================================================================== 反馈说明
def test_prepare_diagnostics_adds_the_known_issue_id_to_the_note(box, affected):
    ctx, cards = ask_ctx(box, {"answer": "no"}, report=lambda: _report(CODE))
    assert not call(ctx, "prepare_diagnostics", {"summary": "自检被拦"}).is_error
    assert cards[0]["summary"].startswith("known_issue_id: selftest-guard-blocks-own-output\n")


def test_prepare_diagnostics_adds_nothing_for_unknown_failures(box, affected):
    ctx, cards = ask_ctx(box, {"answer": "no"}, report=lambda: _report("script_error"))
    call(ctx, "prepare_diagnostics", {"summary": "s"})
    assert "known_issue_id" not in cards[0]["summary"]


def test_system_prompt_tells_the_model_what_to_do_with_a_known_issue():
    from tavotto.engine import fixsession

    assert "known_issue" in fixsession.SYSTEM_PROMPT and "fixed_in" in fixsession.SYSTEM_PROMPT


# =========================================================================== R 条目（ADR 0221 修订 §十二-4 / §十二-10）
R_IDS = {
    "r-install-lock-left",
    "r-windows-non-ascii-library",
    "r-library-not-writable",
    "r-source-build-slow",
    "r-cairo-needs-xquartz",
}


def test_the_five_r_situations_are_in_the_table():
    assert R_IDS <= {e["id"] for e in _entries()}


def test_r_entries_are_told_apart_by_the_r_fact_not_only_by_the_code():
    def ids(code, facts, os_name="linux"):
        return [
            h["id"]
            for h in knownissues.match(code, os_name=os_name, version="1.0.0", r_facts=facts)
        ]

    assert ids("r_install_failed", {"install_locks"}) == ["r-install-lock-left"]
    assert ids("r_install_failed", {"library_not_writable"}) == ["r-library-not-writable"]
    assert ids("r_install_failed", set()) == [], "只有码、没有事实：不猜是哪一种"
    assert ids("r_install_failed", None) == []
    assert ids("r_install_failed", {"library_path_non_ascii"}) == []
    assert ids("r_install_failed", {"library_path_non_ascii"}, "windows") == [
        "r-windows-non-ascii-library"
    ]
    assert ids("r_install_timeout", {"source_packages"}) == []
    assert ids("r_install_timeout", {"source_packages"}, "macos") == ["r-source-build-slow"]
    assert ids("r_install_failed", {"source_packages"}, "macos") == []


def test_cairo_entry_needs_no_failure_code_but_does_need_the_fact():
    hits = knownissues.match("", os_name="macos", version="1.0.0", r_facts={"cairo_unavailable"})
    assert [h["id"] for h in hits] == ["r-cairo-needs-xquartz"]
    assert [
        h["id"]
        for h in knownissues.match(
            "r_packages_missing", os_name="macos", version="1.0.0", r_facts={"cairo_unavailable"}
        )
    ] == ["r-cairo-needs-xquartz"]
    assert not knownissues.match(
        "", os_name="linux", version="1.0.0", r_facts={"cairo_unavailable"}
    )
    assert not knownissues.match("", os_name="macos", version="1.0.0", r_facts=set())
    # 没有码、也没有 R 事实：Python 那条老条目绝不因此命中
    assert not knownissues.match("", selftest=SELFTEST, os_name="windows", version="0.21.3")


def test_r_entries_name_tools_an_r_session_really_has():
    from tavotto.engine.fixtools.base import R_SESSION_TOOLS

    for e in _entries():
        if e["id"] in R_IDS:
            assert set(e["workaround"]["tools"]) <= set(R_SESSION_TOOLS), e["id"]
            assert e.get("fixed_in") is None, "R 这边的情形不是 Tavotto 的缺陷，没有修复版本"


def test_r_prompt_says_what_a_known_issue_without_fixed_in_means():
    from tavotto.engine import fixsession

    prompt = fixsession.R_SYSTEM_PROMPT
    assert "known_issue" in prompt and "fixed_in" in prompt and "not a new bug" in prompt


# --------------------------------------------------------------------------- 挂进 R 工具的结果
from tavotto.engine import nativeggplot_setup  # noqa: E402
from tavotto.engine.fixtools import run_tool  # noqa: E402
from tests.test_fix_rtools import (  # noqa: E402
    Asker,
    FakeInstall,
    FakeR,
    _ctx,
    _lock,
    _out,
    _r14_ctx,
)


def _on(monkeypatch, os_name):
    monkeypatch.setattr(knownissues, "os_name", lambda: os_name)


def _started_from(code):
    return lambda: {"error": {"code": code, "message": "R said no"}}


def test_read_r_environment_names_the_cairo_situation_first_on_a_mac(tmp_path, monkeypatch):
    _on(monkeypatch, "macos")
    ctx = _ctx(tmp_path, FakeR(_out("read", cairo="UNAVAILABLE")))
    body = json.loads(run_tool(REGISTRY["read_r_environment"], ctx, {}).content)
    assert next(iter(body)) == "known_issue", "已知问题放最前，输出被截断也不丢"
    assert body["known_issue"]["id"] == "r-cairo-needs-xquartz"
    assert "source_packages" in ctx.r_facts and "cairo_unavailable" in ctx.r_facts


def test_read_r_environment_without_a_matching_situation_adds_nothing(tmp_path, monkeypatch):
    _on(monkeypatch, "linux")
    ctx = _ctx(tmp_path, FakeR(_out("read", cairo="UNAVAILABLE")))
    body = json.loads(run_tool(REGISTRY["read_r_environment"], ctx, {}).content)
    assert "known_issue" not in body


def test_read_r_environment_uses_the_failure_the_session_started_from(tmp_path, monkeypatch):
    _on(monkeypatch, "linux")
    ctx = _ctx(tmp_path, FakeR(_out("read", locks=("00LOCK-ggplot2",))))
    ctx.report = _started_from("r_install_failed")
    body = json.loads(run_tool(REGISTRY["read_r_environment"], ctx, {}).content)
    assert body["known_issue"]["id"] == "r-install-lock-left"
    ctx.report = _started_from("r_packages_missing")
    body = json.loads(run_tool(REGISTRY["read_r_environment"], ctx, {}).content)
    assert "known_issue" not in body, "锁在、但这次不是装包失败：不硬套"


def test_a_passing_selftest_carries_no_known_issue(tmp_path, monkeypatch):
    _on(monkeypatch, "linux")
    ctx = _ctx(tmp_path, FakeR(_out("selftest", cairo="OK", locks=("00LOCK-x",))))
    ctx.report = _started_from("r_install_failed")
    body = json.loads(run_tool(REGISTRY["run_r_selftest"], ctx, {}).content)
    assert body["passed"] is True and "known_issue" not in body


def test_a_failing_selftest_on_a_mac_without_cairo_names_xquartz(tmp_path, monkeypatch):
    _on(monkeypatch, "macos")
    ctx = _ctx(tmp_path, FakeR(_out("selftest", cairo="UNAVAILABLE")))
    body = json.loads(run_tool(REGISTRY["run_r_selftest"], ctx, {}).content)
    assert body["passed"] is False and body["known_issue"]["id"] == "r-cairo-needs-xquartz"


def _failing_install(tmp_path, monkeypatch, lib, code):
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    error = nativeggplot_setup.SetupError(
        code,
        "These R packages could not be installed: svglite",
        {"packages": "svglite"},
        installed=[],
        failed=["svglite"],
    )
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, error=error))
    return ctx


def _known_in(result) -> str | None:
    text = result.content
    body = json.loads(text[text.index("{") :])
    return (body.get("known_issue") or {}).get("id")


def test_install_failure_with_a_lock_in_the_library_is_the_lock_situation(tmp_path, monkeypatch):
    _on(monkeypatch, "linux")
    lib = tmp_path / "rlib"
    lib.mkdir()
    _lock(lib)
    ctx = _failing_install(tmp_path, monkeypatch, lib, "r_install_failed")
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "r_install_failed" and _known_in(result) == "r-install-lock-left"


def test_install_failure_into_a_non_ascii_library_on_windows(tmp_path, monkeypatch):
    _on(monkeypatch, "windows")
    lib = tmp_path / "库"
    lib.mkdir()
    ctx = _failing_install(tmp_path, monkeypatch, lib, "r_install_failed")
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert _known_in(result) == "r-windows-non-ascii-library"


def test_install_timeout_on_a_source_only_mac_r_is_the_slow_build_situation(tmp_path, monkeypatch):
    _on(monkeypatch, "macos")
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _failing_install(tmp_path, monkeypatch, lib, "r_install_timeout")
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert _known_in(result) is None, "还没探测过这个 R：说不准是不是只能源码装"
    ctx.r_facts = frozenset({"source_packages"})
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "r_install_timeout" and _known_in(result) == "r-source-build-slow"


def test_install_failure_with_nothing_special_has_no_known_issue(tmp_path, monkeypatch):
    _on(monkeypatch, "linux")
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _failing_install(tmp_path, monkeypatch, lib, "r_install_failed")
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "r_install_failed" and _known_in(result) is None


def test_the_known_issue_id_lands_in_the_audit_line_and_nothing_else_does(tmp_path, monkeypatch):
    """评测按审计统计「给了已知问题」（Codex #2550）：审计行只多一个 id，不带说明原文。"""
    from tavotto.engine.fixtools.audit import AuditLog

    _on(monkeypatch, "macos")
    audit = AuditLog(tmp_path / "fix_audit.jsonl")
    ctx = _ctx(tmp_path, FakeR(_out("read", cairo="UNAVAILABLE")))
    run_tool(REGISTRY["read_r_environment"], ctx, {}, audit)
    _on(monkeypatch, "linux")
    run_tool(REGISTRY["read_r_environment"], ctx, {}, audit)
    first, second = (json.loads(line) for line in audit.path.read_text("utf-8").splitlines())
    assert first["result"]["known_issue"] == "r-cairo-needs-xquartz"
    assert "XQuartz" not in json.dumps(first, ensure_ascii=False)
    assert "known_issue" not in second["result"], "上一次调用的命中不串到下一次"
