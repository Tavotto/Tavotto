"""修复 Agent 的 R 环境工具与 R 修复会话（ADR 0221 修订 §十二，第 13 期）。

判据的主语：工具返回给模型的结果（JSON 文本 / 稳定错误码）、R 会话里给模型的工具集合、`finish(fixed)` 的验证闸、
`POST /api/ai/fix/r` 交给会话的东西。R 一律用注入的假执行器，不起真 R；真 R 上跑一遍探测脚本的用例在本机有
Rscript 时才跑（CI 的 Native ggplot2 工作流里有 R）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import fixsession, fixtelemetry, nativeggplot_setup
from tavotto.engine.fixtools import (
    REGISTRY,
    STAGE_OF_TOOL,
    FixContext,
    run_tool,
    tools_for,
)
from tavotto.engine.fixtools.base import R_ONLY_TOOLS, R_SESSION_TOOLS
from tavotto.engine.fixtools.rtools import R_TOOLS, _probe_script

NATIVE = Path(__file__).resolve().parent.parent / "src" / "tavotto" / "resources" / "native"


def _rscript(tmp_path: Path) -> str:
    """`resolve_rscript` 只认绝对路径、名字是 Rscript、真存在的文件；假执行器根本不起它。"""
    path = tmp_path / "bin" / ("Rscript.exe" if os.name == "nt" else "Rscript")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return str(path)


class FakeR:
    def __init__(self, text: str | None):
        self.text, self.calls = text, []

    def __call__(self, command, timeout):
        self.calls.append((list(command), timeout))
        return self.text


def _out(mode: str, *, missing=(), cairo="AVAILABLE", target="/lib/R", locks=(), extra=""):
    lines = [
        "noise from Rprofile",
        "TAVOTTO_R_VERSION\t4.4.1",
        "TAVOTTO_PKG_TYPE\tsource",
        "TAVOTTO_PLATFORM\taarch64-apple-darwin20",
        "TAVOTTO_LIB_PATH\t/lib/R",
        f"TAVOTTO_TARGET\t{target}",
        "TAVOTTO_TARGET_EXISTS\tyes",
        "TAVOTTO_TARGET_WRITABLE\tyes",
        *(f"TAVOTTO_LOCK\t{lock}" for lock in locks),
    ]
    for name in nativeggplot_setup.REQUIRED_PACKAGES:
        if mode == "read":
            lines.append(f"TAVOTTO_PACKAGE\t{'MISSING' if name in missing else 'OK'}\t{name}")
        else:
            note = "there is no package called 'x'" if name in missing else ""
            lines.append(f"TAVOTTO_PACKAGE\t{'FAIL' if name in missing else 'OK'}\t{name}\t{note}")
    lines.append(f"TAVOTTO_CAIRO\t{cairo}")
    if extra:
        lines.append(extra)
    lines.append(f"TAVOTTO_DONE\t{mode}")
    return "\n".join(lines) + "\n"


def _ctx(tmp_path, runner=None, *, r=True, library=None, rscript=None) -> FixContext:
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    runtime = {"rscript": rscript or _rscript(tmp_path), "library": library} if r else None
    return FixContext.for_fix_session(
        "fx_r", root, home=tmp_path / "home", r_runtime=runtime, r_runner=runner
    )


def _json(result):
    assert not result.is_error, result.content
    return json.loads(result.content)


# --- 单一来源与登记 --------------------------------------------------------


def test_required_packages_match_the_bridge_default():
    bridge = (NATIVE / "ggplot_bridge.R").read_text(encoding="utf-8")
    found = re.search(r"ggplot_missing_packages <- function\(packages = c\(([^)]*)\)\)", bridge)
    assert found, "ggplot_bridge.R 的必需包默认值改了写法，这里要跟着改"
    assert tuple(re.findall(r'"([^"]+)"', found.group(1))) == nativeggplot_setup.REQUIRED_PACKAGES


def test_frontend_r_environment_failures_match_the_backend():
    source = (
        Path(__file__).resolve().parent.parent
        / "web"
        / "src"
        / "components"
        / "NativeSessionCards.tsx"
    ).read_text(encoding="utf-8")
    found = re.search(r"const R_ENV_FAILURES = new Set\(\[([^\]]*)\]\)", source)
    assert found, "读不出 R_ENV_FAILURES：写法改了，这里要跟着改"
    frontend = re.findall(r"'([a-z_]+)'", found.group(1))
    assert sorted(frontend) == sorted(nativeggplot_setup.R_ENVIRONMENT_FAILURES)
    assert len(frontend) == len(set(frontend))


def test_r_tool_names_are_registered_and_staged():
    assert {t.name for t in R_TOOLS} == R_ONLY_TOOLS
    assert R_SESSION_TOOLS <= set(REGISTRY)
    assert STAGE_OF_TOOL["read_r_environment"] == "diagnose"
    assert STAGE_OF_TOOL["run_r_selftest"] == "verify"
    assert {"read_r_environment", "run_r_selftest"} <= set(fixtelemetry.TOOLS)
    assert _probe_script().is_file()


def test_r_session_offers_only_the_r_tool_set(tmp_path):
    names = [t.name for t in tools_for(_ctx(tmp_path))]
    assert set(names) == R_SESSION_TOOLS
    for absent in ("try_run", "install_packages", "run_command", "change_python", "run_snippet"):
        assert absent not in names


def test_python_session_never_sees_the_r_tools(tmp_path):
    names = {t.name for t in tools_for(_ctx(tmp_path, r=False))}
    assert not names & R_ONLY_TOOLS
    assert "try_run" in names


def test_run_tool_refuses_tools_outside_the_session_kind(tmp_path):
    python_ctx = _ctx(tmp_path, FakeR(_out("read")), r=False)
    assert run_tool(REGISTRY["read_r_environment"], python_ctx, {}).code == "tier_not_allowed"
    runner = FakeR("")
    r_ctx = _ctx(tmp_path, runner)
    assert run_tool(REGISTRY["try_run"], r_ctx, {}).code == "tier_not_allowed"
    assert run_tool(REGISTRY["install_packages"], r_ctx, {}).code == "tier_not_allowed"
    assert runner.calls == []


# --- read_r_environment ----------------------------------------------------


def test_read_reports_missing_packages_and_passes_only_data_as_argv(tmp_path):
    runner = FakeR(_out("read", missing=("svglite",)))
    ctx = _ctx(tmp_path, runner, library=str(tmp_path / "lib"))
    body = _json(run_tool(REGISTRY["read_r_environment"], ctx, {}))
    assert body["missing_packages"] == ["svglite"]
    assert body["required_packages"] == list(nativeggplot_setup.REQUIRED_PACKAGES)
    assert body["pkg_type"] == "source" and body["r_version"] == "4.4.1"
    assert body["cairo_pdf"] == "available"
    assert body["target_writable"] is True and body["target_library_chosen_by_user"] is True
    ((command, timeout),) = runner.calls
    assert command[1:3] == ["--vanilla", str(_probe_script())]
    assert command[3] == "read"
    assert command[4] == ",".join(nativeggplot_setup.REQUIRED_PACKAGES)
    assert command[6] == str(tmp_path / "lib")
    assert not Path(command[5]).exists(), "临时目录用完即删"


def test_read_shows_home_paths_relative(tmp_path):
    home = tmp_path / "home"
    target = home / "Library" / "R" / "4.4" / "library"
    target.mkdir(parents=True)
    runner = FakeR(_out("read", target=str(target)))
    body = _json(run_tool(REGISTRY["read_r_environment"], _ctx(tmp_path, runner), {}))
    assert body["target_library"] == "~/Library/R/4.4/library"


def test_read_tells_whether_tavotto_left_the_install_locks(tmp_path, monkeypatch):
    target = tmp_path / "lib"
    target.mkdir()
    marker = tmp_path / "marker.json"
    monkeypatch.setattr(nativeggplot_setup, "_marker_path", lambda: marker)
    runner = FakeR(_out("read", target=str(target), locks=("00LOCK-ggplot2",)))
    body = _json(run_tool(REGISTRY["read_r_environment"], _ctx(tmp_path, runner), {}))
    assert body["install_locks"] == ["00LOCK-ggplot2"]
    assert body["install_locks_left_by_tavotto"] is False, "没有中断标记 = 锁可能是别人的"
    marker.write_text(json.dumps({"library": str(target)}), encoding="utf-8")
    body = _json(run_tool(REGISTRY["read_r_environment"], _ctx(tmp_path, runner), {}))
    assert body["install_locks_left_by_tavotto"] is True


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (None, "r_setup_timeout"),
        ("R crashed\n", "r_probe_failed"),
        (_out("selftest"), "r_probe_failed"),
    ],
)
def test_read_failures_have_stable_codes(tmp_path, text, code):
    result = run_tool(REGISTRY["read_r_environment"], _ctx(tmp_path, FakeR(text)), {})
    assert result.is_error and result.code == code


def test_unusable_rscript_is_reported_without_starting_anything(tmp_path):
    runner = FakeR(_out("read"))
    bogus = tmp_path / "not-r"
    bogus.write_text("", encoding="utf-8")
    ctx = _ctx(tmp_path, runner, rscript=str(bogus))
    result = run_tool(REGISTRY["read_r_environment"], ctx, {})
    assert result.code == "interpreter_not_executable"
    assert runner.calls == []


# --- run_r_selftest 与 finish ----------------------------------------------


def test_selftest_failure_carries_rs_own_error_and_blocks_finish_fixed(tmp_path):
    runner = FakeR(_out("selftest", missing=("ggplot2",), cairo="FAIL\tunable to start device"))
    ctx = _ctx(tmp_path, runner)
    body = _json(run_tool(REGISTRY["run_r_selftest"], ctx, {}))
    assert body["passed"] is False
    assert body["packages_failed"] == [
        {"package": "ggplot2", "error": "there is no package called 'x'"}
    ]
    assert body["cairo_pdf"] == "failed" and body["cairo_error"] == "unable to start device"
    assert runner.calls[0][0][3] == "selftest"
    result = run_tool(REGISTRY["finish"], ctx, {"outcome": "fixed", "summary": "Done."})
    assert result.code == "application_verification_required"


def test_only_a_passing_selftest_lets_an_r_session_finish_fixed(tmp_path):
    ctx = _ctx(tmp_path, FakeR(_out("selftest", cairo="OK")))
    assert run_tool(REGISTRY["finish"], ctx, {"outcome": "fixed", "summary": "Done."}).is_error
    body = _json(run_tool(REGISTRY["run_r_selftest"], ctx, {}))
    assert body["passed"] is True and body["packages_failed"] == []
    result = run_tool(REGISTRY["finish"], ctx, {"outcome": "fixed", "summary": "Done."})
    assert not result.is_error, result.content


def test_a_later_unsuccessful_selftest_revokes_the_earlier_pass(tmp_path):
    runner = FakeR(_out("selftest", cairo="OK"))
    ctx = _ctx(tmp_path, runner)
    assert _json(run_tool(REGISTRY["run_r_selftest"], ctx, {}))["passed"] is True
    runner.text = None  # 这次超时：没有输出
    assert run_tool(REGISTRY["run_r_selftest"], ctx, {}).code == "r_setup_timeout"
    result = run_tool(REGISTRY["finish"], ctx, {"outcome": "fixed", "summary": "Done."})
    assert result.code == "application_verification_required"


def test_not_fixed_needs_no_selftest(tmp_path):
    ctx = _ctx(tmp_path, FakeR(None))
    result = run_tool(REGISTRY["finish"], ctx, {"outcome": "not_fixed", "summary": "Install R."})
    assert not result.is_error


# --- 会话提示 ---------------------------------------------------------------


def test_r_session_prompt_names_only_offered_tools(tmp_path):
    ctx = _ctx(tmp_path)
    toolset = fixsession.FixToolset(ctx, "plot.R")
    prompt = toolset.system_prompt(None)
    assert prompt.startswith(fixsession.R_SYSTEM_PROMPT)
    mentioned = {name for name in REGISTRY if re.search(rf"\b{name}\b", prompt)}
    assert mentioned <= R_SESSION_TOOLS, mentioned - R_SESSION_TOOLS
    python = fixsession.FixToolset(_ctx(tmp_path, r=False), "plot.py")
    assert "read_r_environment" not in python.system_prompt(None)


def test_r_first_message_carries_the_failure(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.report = lambda: {
        "phase": "failed",
        "outcome": {"code": "r_packages_missing"},
        "error": {
            "code": "r_packages_missing",
            "message": "needs svglite",
            "params": {"packages": "svglite"},
        },
    }
    text = fixsession._first_message(ctx, "plot.R")
    assert "R script `plot.R`" in text and "r_packages_missing" in text and "svglite" in text


# --- 真 R（本机有 Rscript 才跑） -------------------------------------------

REAL_R = shutil.which("Rscript")


@pytest.mark.skipif(REAL_R is None, reason="本机没有 R")
@pytest.mark.parametrize("mode", ["read", "selftest"])
def test_probe_script_runs_on_real_r(tmp_path, mode):
    out = subprocess.run(
        [REAL_R, "--vanilla", str(_probe_script()), mode, "ggplot2,notapkgxyz", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    ).stdout
    assert f"TAVOTTO_DONE\t{mode}" in out
    assert re.search(r"^TAVOTTO_R_VERSION\t\d+\.\d+", out, re.M)
    assert re.search(r"^TAVOTTO_PACKAGE\t(MISSING|FAIL)\tnotapkgxyz", out, re.M)
    if mode == "selftest":
        # R 自己的加载错误要带回来，不能只剩包名
        assert re.search(r"^TAVOTTO_PACKAGE\tFAIL\tnotapkgxyz\t\S", out, re.M), out
    assert re.search(r"^TAVOTTO_CAIRO\t(AVAILABLE|UNAVAILABLE|OK|FAIL)", out, re.M)
    assert not list(tmp_path.iterdir()), "自检的 PDF 用完即删"


# --- POST /api/ai/fix/r ------------------------------------------------------


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    from tavotto import app as service, security

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    root = tmp_path / "项目"
    root.mkdir()
    (root / "plot.R").write_text("p <- ggplot2::ggplot()\n", encoding="utf-8")
    (root / "plot.py").write_text("print(1)\n", encoding="utf-8")
    nonce = "fix-r-test"
    auth = security.SessionState(nonce)
    monkeypatch.setitem(service.app.config, "TESTING", True)
    monkeypatch.setitem(service.app.config, "TAVOTTO_DESKTOP_MODE", True)
    monkeypatch.setitem(service.app.config, security.STATE_KEY, auth)
    client = service.app.test_client()
    client.set_cookie(security.COOKIE_NAME, auth.redeem(nonce))
    service.open_project(str(root))
    started: list[dict] = []

    class _Fx:
        id = "fx_test"

    def start(**kw):
        started.append(kw)
        return _Fx()

    conn = {"provider_id": "p", "model": "m", "base_url": "https://api.example.com", "api_key": "k"}
    monkeypatch.setattr(fixsession, "connection", lambda: conn)
    monkeypatch.setattr(fixsession, "build_model", lambda _c: (object(), fixsession.NO_REDACTION))
    monkeypatch.setattr(fixsession.SESSIONS, "start", start)
    return client, service, started, tmp_path


def test_fix_r_starts_an_r_session_with_the_checked_runtime_and_failure(desktop):
    client, _service, started, tmp_path = desktop
    rscript = _rscript(tmp_path)
    library = tmp_path / "rlib"
    library.mkdir()
    response = client.post(
        "/api/ai/fix/r",
        json={
            "script": "plot.R",
            "rscript": rscript,
            "library": str(library),
            "error": {
                "code": "r_packages_missing",
                "message": "The selected R needs these packages: svglite",
                "params": {"packages": "svglite", "smuggled": "x"},
            },
        },
    )
    assert response.get_json() == {"ok": True, "fix_id": "fx_test"}
    (kw,) = started
    assert kw["ctx_kwargs"] == {"r_runtime": {"rscript": rscript, "library": str(library)}}
    assert kw["script"] == "plot.R" and kw["prep_session_id"] == "r:plot.R"
    report = kw["report"]()
    assert report["outcome"] == {"code": "r_packages_missing"}
    assert report["error"]["params"] == {"packages": "svglite"}, "参数只留该码认的那几个"


def test_fix_r_does_not_pass_script_failures_as_codes(desktop):
    client, _service, started, _tmp = desktop
    body = {
        "script": "plot.R",
        "error": {"code": "r_object_absent", "message": "no p", "params": {"object": "p"}},
    }
    assert client.post("/api/ai/fix/r", json=body).get_json()["ok"] is True
    report = started[0]["report"]()
    assert "outcome" not in report and report["error"] == {"message": "no p"}


def test_fix_r_drops_unknown_codes_and_flags_an_unusable_library(desktop):
    client, _service, started, tmp_path = desktop
    response = client.post(
        "/api/ai/fix/r",
        json={
            "script": "plot.R",
            "rscript": str(tmp_path / "nowhere" / "Rscript"),
            "library": str(tmp_path / "gone"),
            "error": {"code": "made_up", "message": "boom", "params": {"x": "y"}},
        },
    )
    assert response.get_json()["ok"] is True
    (kw,) = started
    runtime = kw["ctx_kwargs"]["r_runtime"]
    assert runtime["library"] is None, "没了的包库不交给工具"
    assert runtime["rscript"] == str(tmp_path / "nowhere" / "Rscript"), (
        "照样起会话，工具如实报起不来"
    )
    report = kw["report"]()
    assert "outcome" not in report and report["error"] == {"message": "boom"}
    assert report["facts"] == {"chosen_library_unusable": True}


@pytest.mark.parametrize(
    "body",
    [
        {"script": "plot.py"},
        {"script": "../outside.R"},
        {"script": "plot.R", "extra": 1},
        {"script": "plot.R", "rscript": 3},
    ],
)
def test_fix_r_rejects_bad_requests(desktop, body):
    client, _service, started, _tmp = desktop
    assert client.post("/api/ai/fix/r", json=body).status_code == 400
    assert started == []


def test_fix_r_is_desktop_only(desktop, monkeypatch):
    client, service, started, _tmp = desktop
    monkeypatch.setitem(service.app.config, "TAVOTTO_DESKTOP_MODE", False)
    response = client.post("/api/ai/fix/r", json={"script": "plot.R"})
    assert response.status_code >= 400
    assert response.get_json()["code"] == "native_desktop_required"
    assert started == []


# --- 端到端：真端点 + 脚本化的假模型（R 修复会话的 _work / _watch / _settle / public 都走一遍） ---------


class Scripted:
    def __init__(self, *steps):
        self.steps, self.calls, self.tools_seen = list(steps), 0, []

    def complete(self, **kw):
        from tavotto.engine.agent_runner.wires import ToolCall, Turn

        self.calls += 1
        self.tools_seen.append(sorted(t.name for t in kw.get("tools") or []))
        if not self.steps:
            return Turn(text="done", stop="end")
        return Turn(
            tool_calls=[
                ToolCall(f"c{self.calls}_{i}", n, a) for i, (n, a) in enumerate(self.steps.pop(0))
            ],
            stop="tool_use",
        )


@pytest.fixture
def live(tmp_path, monkeypatch):
    """`desktop` 夹具去掉对 `SESSIONS.start` 的替换：真起修复会话，模型与 R 都是假的。"""
    from tavotto import app as service, security
    from tavotto.engine.fixtools import rtools

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "plot.R").write_text("p <- ggplot2::ggplot()\n", encoding="utf-8")
    nonce = "fix-r-live"
    auth = security.SessionState(nonce)
    monkeypatch.setitem(service.app.config, "TESTING", True)
    monkeypatch.setitem(service.app.config, "TAVOTTO_DESKTOP_MODE", True)
    monkeypatch.setitem(service.app.config, security.STATE_KEY, auth)
    client = service.app.test_client()
    client.set_cookie(security.COOKIE_NAME, auth.redeem(nonce))
    service.open_project(str(root))
    runner = FakeR(None)
    monkeypatch.setattr(rtools, "_default_runner", runner)
    conn = {"provider_id": "p", "model": "m", "base_url": "https://api.example.com", "api_key": "k"}
    monkeypatch.setattr(fixsession, "connection", lambda: conn)
    fixsession.SESSIONS.reset_for_tests()
    yield client, runner, tmp_path, monkeypatch
    fixsession.SESSIONS.reset_for_tests()


def _poll_finished(client, fix_id, timeout=15.0):
    import time

    end = time.monotonic() + timeout
    body = None
    while time.monotonic() < end:
        body = client.get(f"/api/ai/fix/{fix_id}").get_json()
        if body.get("state") == "finished":
            return body
        time.sleep(0.02)
    raise AssertionError(f"timed out; last={body}")


def test_r_session_end_to_end_ends_fixed_only_after_a_passing_selftest(live):
    client, runner, tmp_path, monkeypatch = live
    model = Scripted(
        [("read_run_report", {})],
        [("read_r_environment", {})],
        [("try_run", {})],
        [("finish", {"outcome": "fixed", "summary": "Fixed."})],
        [("run_r_selftest", {})],
        [("finish", {"outcome": "fixed", "summary": "R works now."})],
    )
    monkeypatch.setattr(fixsession, "build_model", lambda _c: (model, fixsession.NO_REDACTION))
    outputs = iter([_out("read", missing=("svglite",)), _out("selftest", cairo="OK")])

    def fake(command, timeout):
        runner.calls.append((list(command), timeout))
        return next(outputs)

    from tavotto.engine.fixtools import rtools

    monkeypatch.setattr(rtools, "_default_runner", fake)
    response = client.post(
        "/api/ai/fix/r",
        json={
            "script": "plot.R",
            "rscript": _rscript(tmp_path),
            "error": {
                "code": "r_packages_missing",
                "message": "needs svglite",
                "params": {"packages": "svglite"},
            },
        },
    )
    fix_id = response.get_json()["fix_id"]
    body = _poll_finished(client, fix_id)
    assert body["outcome"] == "fixed" and body["summary"] == "R works now."
    assert body["session_id"] == "r:plot.R"
    assert [c[0][3] for c in runner.calls] == ["read", "selftest"], "try_run 被拒、没起任何东西"
    assert all(set(seen) <= R_SESSION_TOOLS for seen in model.tools_seen)
    assert model.tools_seen[0] == sorted(R_SESSION_TOOLS)


def test_prepare_diagnostics_works_in_an_r_session(tmp_path):
    ctx = _ctx(tmp_path, FakeR(None))
    ctx.report = lambda: {
        "phase": "failed",
        "error": {"code": "r_library_unavailable", "message": "x"},
    }
    result = run_tool(
        REGISTRY["prepare_diagnostics"],
        ctx,
        {
            "title": "R library",
            "reproduction": "Run with R",
            "expected": "figure",
            "actual": "library unavailable",
            "evidence": "read_r_environment",
            "attempts": "none",
            "product_reason": "unknown",
        },
    )
    # 没有界面（ctx.ask 为空）：照「问与报」的口径按未获同意处理，而不是因为是 R 会话而崩
    assert result.code != "tool_crashed", result.content
    assert result.code != "tier_not_allowed"


def test_cli_prompt_for_an_r_session_names_only_r_tools(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.report = lambda: {
        "phase": "failed",
        "error": {"code": "r_packages_missing", "message": "x"},
    }
    prompt = fixsession.cli_prompt(ctx, "plot.R")
    mentioned = {name for name in REGISTRY if re.search(rf"\b{name}\b", prompt)}
    assert mentioned <= R_SESSION_TOOLS, mentioned - R_SESSION_TOOLS


@pytest.mark.skipif(REAL_R is None, reason="本机没有 R")
def test_tools_parse_real_r_output(tmp_path):
    ctx = _ctx(tmp_path, rscript=REAL_R)
    body = _json(run_tool(REGISTRY["read_r_environment"], ctx, {}))
    assert re.fullmatch(r"\d+\.\d+(\.\d+)?", body["r_version"])
    assert body["lib_paths"] and body["cairo_pdf"] in {"available", "unavailable"}
    selftest = _json(run_tool(REGISTRY["run_r_selftest"], ctx, {}))
    assert isinstance(selftest["passed"], bool)
    assert selftest["cairo_pdf"] in {"ok", "failed", "unavailable"}
