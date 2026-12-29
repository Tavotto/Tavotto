"""修复 Agent 的 R 环境工具与 R 修复会话（ADR 0221 修订 §十二，第 13、14 期）。

判据的主语：工具返回给模型的结果（JSON 文本 / 稳定错误码）、R 会话里给模型的工具集合、`finish(fixed)` 的验证闸、
`POST /api/ai/fix/r` 交给会话的东西。R 一律用注入的假执行器，不起真 R；真 R 上跑一遍探测脚本的用例在本机有
Rscript 时才跑（CI 的 Native ggplot2 工作流里有 R）；真 R 装包只从临时目录里的本地仓库装，绝不连真 CRAN。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tavotto.engine import fixsession, fixtelemetry, nativeggplot_setup
from tavotto.engine.fixtools import (
    REGISTRY,
    STAGE_OF_TOOL,
    FixContext,
    rtools,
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
        Path(__file__).resolve().parent.parent / "web" / "src" / "components" / "RFix.tsx"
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
    # 失败点名的包进自检名单（第 14 期）：装了却不验，`finish(fixed)` 的判据就是空的
    assert kw["ctx_kwargs"] == {
        "r_runtime": {"rscript": rscript, "library": str(library), "packages": ["svglite"]},
        # 读取范围不限、只留凭据硬拦（Desk 卡 c-f13704c3c3），与 /api/ai/fix 一致
        "read_unrestricted": True,
    }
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


def test_r_session_end_to_end_cards_reach_the_page_and_the_runtime_is_handed_back(live):
    import time

    client, runner, tmp_path, monkeypatch = live
    lib = tmp_path / "newlib"
    lib.mkdir()
    other = _other_rscript(tmp_path)
    model = Scripted(
        [("install_r_packages", {"packages": ["svglite"]})],
        [("set_r_runtime", {"rscript": other, "library": str(lib)})],
        [("run_r_selftest", {})],
        [("finish", {"outcome": "fixed", "summary": "R works now."})],
    )
    monkeypatch.setattr(fixsession, "build_model", lambda _c: (model, fixsession.NO_REDACTION))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, deps=()))
    from tavotto.engine.fixtools import rtools

    monkeypatch.setattr(
        rtools, "_default_runner", lambda command, timeout: _out("selftest", cairo="OK")
    )
    monkeypatch.setattr(nativeggplot_setup, "_check", lambda *a: (str(lib), [], []))
    fix_id = client.post(
        "/api/ai/fix/r", json={"script": "plot.R", "rscript": _rscript(tmp_path)}
    ).get_json()["fix_id"]
    cards = []
    end = time.monotonic() + 15
    while time.monotonic() < end:
        body = client.get(f"/api/ai/fix/{fix_id}").get_json()
        if body["state"] == "finished":
            break
        card = body.get("card")
        if body["state"] == "waiting" and card and card["id"] not in {c["id"] for c in cards}:
            cards.append(card)
            client.post(
                f"/api/ai/fix/{fix_id}/answer", json={"card_id": card["id"], "answer": "yes"}
            )
        time.sleep(0.02)
    install, runtime = cards
    # 卡片的模板字段原样到了页面（否则界面只能显示后端那句英文兜底，而不是维护者确认的原文）
    assert install["template"] == "r_install" and install["packages"] == ["svglite"]
    assert install["library"].endswith("newlib") and install["mirror"] in {"cn", "global"}
    assert runtime["template"] == "r_runtime" and runtime["rscript"].endswith(Path(other).name)
    assert runtime["library"].endswith("newlib")
    assert body["outcome"] == "fixed"
    assert body["r_runtime"] == {"rscript": other, "library": os.path.realpath(lib)}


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


# --- 第 14 期：install_r_packages / set_r_runtime / 回滚 ---------------------


class Asker:
    """修复卡的假界面：记下每张卡，按给定答案回。"""

    def __init__(self, answer: str = "yes"):
        self.answer, self.cards = answer, []

    def __call__(self, card):
        self.cards.append(card)
        return {"answer": self.answer}


def _r14_ctx(tmp_path, monkeypatch, *, ask=None, library=None) -> FixContext:
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    script = root / "plot.R"
    script.write_text("p <- ggplot2::ggplot()\n", encoding="utf-8")
    runtime = {"rscript": _rscript(tmp_path), "library": library, "packages": []}
    return FixContext.for_fix_session(
        "fx_r14",
        root,
        home=tmp_path,
        r_runtime=runtime,
        r_runner=FakeR(None),
        ask=ask,
        script_path=script,
    )


def _put_package(library: Path, name: str, version: str = "1.0") -> None:
    (library / name).mkdir(parents=True, exist_ok=True)
    (library / name / "DESCRIPTION").write_text(
        f"Package: {name}\nVersion: {version}\n", encoding="utf-8"
    )


class FakeInstall:
    """替 `nativeggplot_setup.install_packages`：往库里放包目录（含一个依赖），或抛给定的 SetupError。"""

    def __init__(self, library: Path, *, deps=("rlang",), error=None, upgrade=None, meanwhile=()):
        self.library, self.deps, self.error, self.upgrade = library, deps, error, upgrade or {}
        self.meanwhile = meanwhile
        self.calls = []

    def __call__(self, rscript, packages, library, cancel=None):
        self.calls.append((rscript, list(packages), library))
        self.cancel = cancel
        if self.error is not None:
            raise self.error
        for name in packages:
            _put_package(self.library, name, self.upgrade.get(name, "1.0"))
            if self.deps:
                # 依赖写进 DESCRIPTION：回滚只认沿依赖能走到的新包
                path = self.library / name / "DESCRIPTION"
                path.write_text(
                    path.read_text(encoding="utf-8")
                    + "Imports: "
                    + ",\n    ".join(f"{d} (>= 1.0)" for d in self.deps)
                    + "\n",
                    encoding="utf-8",
                )
        for name in self.deps:
            _put_package(self.library, name)
        for name in self.meanwhile:
            _put_package(self.library, name)  # 装的同时用户在 RStudio 里装进同一个库的
        return {"installed": list(packages), "failed": []}


def test_install_asks_once_per_session_with_the_approved_card(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ask = Asker()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask, library=str(lib))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib))
    body = _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]}))
    assert body["installed"] == ["svglite"]
    (card,) = ask.cards
    assert card["kind"] == "approve" and card["tool"] == "install_r_packages"
    assert card["template"] == "r_install" and card["packages"] == ["svglite"]
    assert card["library"] == "~/rlib", "卡上的路径是主目录写法，不带本机用户名"
    assert card["mirror"] in {"cn", "global"}
    _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["patchwork"]}))
    assert len(ask.cards) == 1, "同一次修复里第二次装包不再弹卡"


@pytest.mark.parametrize("ask", [None, Asker("no")])
def test_install_without_consent_installs_nothing(tmp_path, monkeypatch, ask):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask, library=str(lib))
    fake = FakeInstall(lib)
    monkeypatch.setattr(nativeggplot_setup, "install_packages", fake)
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "needs_approval" and fake.calls == [] and not ctx.r_install_approved


@pytest.mark.parametrize(
    "packages", [[], ["ggplot2; system('x')"], ["../evil"], ["a"] * 11, "ggplot2"]
)
def test_install_rejects_anything_but_cran_names(tmp_path, monkeypatch, packages):
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker())
    assert run_tool(REGISTRY["install_r_packages"], ctx, {"packages": packages}).is_error


def test_install_reports_new_and_upgraded_packages_and_rollback_removes_only_new_ones(
    tmp_path, monkeypatch
):
    lib = tmp_path / "rlib"
    _put_package(lib, "ggplot2", "3.4.0")
    _put_package(lib, "keepme")
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    monkeypatch.setattr(
        nativeggplot_setup, "install_packages", FakeInstall(lib, upgrade={"ggplot2": "3.5.1"})
    )
    body = _json(
        run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["ggplot2", "svglite"]})
    )
    assert body["newly_added_to_library"] == ["rlang", "svglite"], "依赖也算本次新装"
    assert body["upgraded"] == [{"package": "ggplot2", "from": "3.4.0", "to": "3.5.1"}]
    assert ctx.verification is None
    # 自检名单带上本次装过的包
    runner = FakeR(_out("selftest", cairo="OK"))
    ctx.r_runner = runner
    run_tool(REGISTRY["run_r_selftest"], ctx, {})
    assert "svglite" in runner.calls[0][0][4].split(",")
    (lib / "notapackage").mkdir()  # 不是 R 包的新目录：回滚不碰
    result = run_tool(REGISTRY["rollback"], ctx, {"snapshot": body["snapshot"]})
    assert not result.is_error, result.content
    assert sorted(p.name for p in lib.iterdir()) == ["ggplot2", "keepme", "notapackage"]
    assert "upgraded keep their new version" in result.content


def test_packages_installed_elsewhere_during_the_install_are_not_claimed(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    fake = FakeInstall(lib, meanwhile=("fromrstudio",))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", fake)
    body = _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]}))
    assert body["newly_added_to_library"] == ["rlang", "svglite"]
    run_tool(REGISTRY["rollback"], ctx, {"snapshot": body["snapshot"]})
    assert sorted(p.name for p in lib.iterdir()) == ["fromrstudio"]
    assert fake.cancel is ctx.cancel, "停止修复的信号交到装包子进程"


@pytest.mark.parametrize(
    "code", ["r_install_offline", "r_package_unavailable", "r_install_timeout", "r_install_failed"]
)
def test_install_failures_keep_their_stable_codes(tmp_path, monkeypatch, code):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    error = nativeggplot_setup.SetupError(code, "x", {}, installed=[], failed=["svglite"])
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, error=error))
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == code
    assert not result.mutated, "什么都没装上：不算改过"


def test_install_refuses_when_r_cannot_name_its_library(tmp_path, monkeypatch):
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker())
    monkeypatch.setattr(nativeggplot_setup, "_check", lambda *a: (None, [], []))
    ask = ctx.ask
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "r_library_unknown" and ask.cards == [], "装到哪都说不清就不弹卡"


def _other_rscript(tmp_path) -> str:
    path = tmp_path / "other" / ("Rscript.exe" if os.name == "nt" else "Rscript")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return str(path)


def test_set_r_runtime_asks_every_time_remembers_and_rolls_back(tmp_path, monkeypatch):
    from tavotto.engine import rruntime

    lib = tmp_path / "otherlib"
    lib.mkdir()
    ask = Asker()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask)
    first = ctx.r_runtime["rscript"]
    other = _other_rscript(tmp_path)
    result = run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": other, "library": str(lib)})
    assert not result.is_error, result.content
    (card,) = ask.cards
    assert card["template"] == "r_runtime" and card["tool"] == "set_r_runtime"
    assert card["rscript"].startswith("~/") and card["library"] == "~/otherlib"
    real_lib = os.path.realpath(lib)
    assert rruntime.remembered(ctx.project_root, "plot.R") == {
        "rscript": other,
        "library": real_lib,
    }
    assert ctx.r_runtime["rscript"] == other and ctx.r_runtime["library"] == real_lib
    assert ctx.r_runtime["changed"] is True
    snap = re.search(r"snap_\w+", result.content).group(0)
    run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": first})
    assert len(ask.cards) == 2, "每次都问"
    back = run_tool(REGISTRY["rollback"], ctx, {"snapshot": snap})
    assert not back.is_error, back.content
    assert rruntime.remembered(ctx.project_root, "plot.R") is None
    assert ctx.r_runtime["rscript"] == first and "changed" not in ctx.r_runtime


def test_set_r_runtime_without_file_locks_works_on_desktop_and_refuses_in_the_plugin(
    tmp_path, monkeypatch
):
    from tavotto.engine import filelock, rruntime

    def unavailable(path, deadline):
        raise filelock.SessionStateUnavailable("no file locks here")

    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker())
    monkeypatch.setattr(filelock, "acquire_file_lock", unavailable)
    other = _other_rscript(tmp_path)
    ctx.host = True
    refused = run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": other})
    assert refused.code == "settings_unwritable"
    assert rruntime.remembered(ctx.project_root, "plot.R") is None
    ctx.host = False
    result = run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": other})
    assert not result.is_error, result.content
    assert rruntime.remembered(ctx.project_root, "plot.R") == {"rscript": other}


def test_set_r_runtime_remembers_the_stable_link_not_the_cellar_path(tmp_path, monkeypatch):
    from tavotto.engine import rruntime

    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker())
    real = tmp_path / "brew" / "Cellar" / "r" / "4.6.2" / "bin" / "Rscript"
    real.parent.mkdir(parents=True)
    real.write_text("", encoding="utf-8")
    real.chmod(0o755)
    link = tmp_path / "brew" / "bin" / "Rscript"
    link.parent.mkdir()
    os.link(real, link)  # 硬链接：同一个文件、不要符号链接权限（Windows 上也能建）
    result = run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": str(real)})
    assert not result.is_error, result.content
    assert rruntime.remembered(ctx.project_root, "plot.R")["rscript"] == str(link)


@pytest.mark.parametrize(
    "args,code",
    [
        ({"rscript": "/nope/Rscript"}, "interpreter_not_executable"),
        ({"rscript": "relative/Rscript"}, "interpreter_not_executable"),
        ({}, "bad_arguments"),
    ],
)
def test_set_r_runtime_refuses_bad_paths_before_asking(tmp_path, monkeypatch, args, code):
    ask = Asker()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask)
    assert run_tool(REGISTRY["set_r_runtime"], ctx, args).code == code
    assert ask.cards == []


def test_set_r_runtime_refuses_a_missing_library(tmp_path, monkeypatch):
    ask = Asker()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask)
    result = run_tool(
        REGISTRY["set_r_runtime"],
        ctx,
        {"rscript": _other_rscript(tmp_path), "library": str(tmp_path / "gone")},
    )
    assert result.code == "r_library_unavailable" and ask.cards == []


def test_r_sessions_offer_install_runtime_and_rollback_but_python_sessions_do_not(tmp_path):
    r_names = {t.name for t in tools_for(_ctx(tmp_path))}
    assert {"install_r_packages", "set_r_runtime", "rollback"} <= r_names
    assert "install_packages" not in r_names
    py_names = {t.name for t in tools_for(_ctx(tmp_path, r=False))}
    assert not {"install_r_packages", "set_r_runtime"} & py_names


def test_remembered_runtime_only_prefills_the_dialog_and_drops_stale_paths(desktop, monkeypatch):
    from tavotto.engine import nativeggplot, rruntime

    client, service, _started, tmp_path = desktop
    root = Path(service.require_project())
    lib = tmp_path / "rlib"
    lib.mkdir()
    rscript = _rscript(tmp_path)
    rruntime.remember(root, "plot.R", rscript, str(lib))
    got = client.get("/api/native/ggplot2/runtime?script=plot.R").get_json()
    assert got.pop("sizes") == {"size_mm": None, "objects": {}}
    assert got == {"ok": True, "rscript": rscript, "library": str(lib)}
    # 记住的路径失效了（R 升级换目录、包库被删）：不预填，免得把起不来的 R 填回去
    Path(rscript).unlink()
    shutil.rmtree(lib)
    got = client.get("/api/native/ggplot2/runtime?script=plot.R").get_json()
    assert got.pop("sizes") == {"size_mm": None, "objects": {}}
    assert got == {"ok": True, "rscript": None, "library": None}
    # 启动 / 找图端点不替请求补值：用户清空了就是 R 默认
    seen = []
    monkeypatch.setattr(nativeggplot, "resolve_rscript", lambda value: seen.append(value) or "R")
    monkeypatch.setattr(
        nativeggplot_setup, "find_objects", lambda *a: seen.append(a[2]) or {"objects": []}
    )
    client.post("/api/native/ggplot2/objects", json={"script": "plot.R"})
    assert seen == [None, None]


def test_failed_package_names_do_not_poison_the_selftest(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    error = nativeggplot_setup.SetupError(
        "r_package_unavailable", "x", {}, installed=[], failed=["ggplto2"]
    )
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, error=error))
    run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["ggplto2"]})
    runner = FakeR(_out("selftest", cairo="OK"))
    ctx.r_runner = runner
    assert _json(run_tool(REGISTRY["run_r_selftest"], ctx, {}))["passed"] is True
    assert "ggplto2" not in runner.calls[0][0][4]


def test_rollback_leaves_packages_installed_elsewhere_meanwhile(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, deps=()))
    first = _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]}))
    _put_package(lib, "fromrstudio")  # 用户其间在 RStudio 里往同一个库装的
    _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["patchwork"]}))
    result = run_tool(REGISTRY["rollback"], ctx, {"snapshot": first["snapshot"]})
    assert not result.is_error, result.content
    assert sorted(p.name for p in lib.iterdir()) == ["fromrstudio"], (
        "回到第一份快照：两次装的都撤，别人装的留着"
    )


REAL_R_INSTALL_DESCRIPTION = (
    "Package: {name}\nVersion: 0.1.0\nTitle: Tavotto Test\nDescription: Test package.\n"
    "License: MIT\nAuthor: Tavotto\nMaintainer: Tavotto <test@example.invalid>\n{imports}"
)


def _local_cran(tmp_path: Path) -> str:
    """一个只在本机磁盘上的 CRAN 形状仓库：tavottoprobe 依赖 tavottodep（纯 R，不用编译器）。CI 绝不连真 CRAN。"""
    import tarfile

    contrib = tmp_path / "repo" / "src" / "contrib"
    contrib.mkdir(parents=True)
    index = []
    for name, imports in (("tavottodep", ""), ("tavottoprobe", "Imports: tavottodep\n")):
        src = tmp_path / "pkgsrc" / name
        (src / "R").mkdir(parents=True)
        (src / "DESCRIPTION").write_text(
            REAL_R_INSTALL_DESCRIPTION.format(name=name, imports=imports), encoding="utf-8"
        )
        (src / "NAMESPACE").write_text("export(hello)\n", encoding="utf-8")
        (src / "R" / "hello.R").write_text("hello <- function() 1\n", encoding="utf-8")
        with tarfile.open(contrib / f"{name}_0.1.0.tar.gz", "w:gz") as tar:
            tar.add(src, arcname=name)
        index.append(f"Package: {name}\nVersion: 0.1.0\n{imports}")
    (contrib / "PACKAGES").write_text("\n".join(index), encoding="utf-8")
    # CRAN 版的 macOS / Windows R 默认 pkgType 是 both：先读二进制索引，读不到就报「cannot open URL」
    # （产品按它判成没网）。给一份空的二进制索引，让它照常落回源码包——真 CRAN 上两种索引都有
    binary = subprocess.run(
        [REAL_R, "--vanilla", "-e", 'cat(contrib.url("REPO", "binary"))'],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    ).stdout.strip()
    if binary.startswith("REPO/") and binary != "REPO/src/contrib":
        folder = tmp_path / "repo" / binary.removeprefix("REPO/")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "PACKAGES").write_text("", encoding="utf-8")
    return (tmp_path / "repo").as_uri()


@pytest.mark.skipif(REAL_R is None, reason="本机没有 R")
def test_install_and_rollback_on_real_r_from_a_local_repository(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    ctx.r_runtime["rscript"] = REAL_R
    repo = _local_cran(tmp_path)
    monkeypatch.setattr(nativeggplot_setup, "cran_mirror", lambda: repo)
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["tavottoprobe"]})
    body = _json(result)
    assert body["installed"] == ["tavottoprobe"]
    assert body["newly_added_to_library"] == ["tavottodep", "tavottoprobe"]
    back = run_tool(REGISTRY["rollback"], ctx, {"snapshot": body["snapshot"]})
    assert not back.is_error, back.content
    assert list(lib.iterdir()) == []


def test_fixed_state_hands_the_remembered_runtime_to_the_rerun(tmp_path):
    from types import SimpleNamespace

    ctx = _ctx(tmp_path)
    base = dict(
        activity=None, card=None, id="fx", next_stage=None, prep_session_id="r:plot.R", reason="",
        repair_token=None, scope="p", script="plot.R", seq=1, stage=None, stage_round=0,
        stalled=None, state="finished", steps=3, summary="ok", outcome="fixed", ctx=ctx,
    )  # fmt: skip
    assert "r_runtime" not in fixsession.FixSessions.public(SimpleNamespace(**base))
    ctx.r_runtime.update({"rscript": "/new/Rscript", "library": None, "changed": True})
    state = fixsession.FixSessions.public(SimpleNamespace(**base))
    assert state["r_runtime"] == {"rscript": "/new/Rscript", "library": None}
    base["outcome"] = "not_fixed"
    assert "r_runtime" in fixsession.FixSessions.public(SimpleNamespace(**base)), "没修好也已记住"
    base["state"] = "running"
    assert "r_runtime" not in fixsession.FixSessions.public(SimpleNamespace(**base))


def test_stopping_the_repair_ends_a_running_r_command_quickly():
    import sys
    import threading
    import time

    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    out = nativeggplot_setup._run(
        [sys.executable, "-c", "import time; time.sleep(60)"], None, 120, cancel
    )
    assert out is None and time.monotonic() - started < 15


def test_upgrading_an_existing_package_claims_its_new_dependency(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    _put_package(lib, "ggplot2", "3.4.0")
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    fake = FakeInstall(lib, deps=("newdep",), upgrade={"ggplot2": "3.5.1"})
    monkeypatch.setattr(nativeggplot_setup, "install_packages", fake)
    body = _json(run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["ggplot2"]}))
    assert body["newly_added_to_library"] == ["newdep"], "升级的包本身不算新增，它带进的新依赖算"
    run_tool(REGISTRY["rollback"], ctx, {"snapshot": body["snapshot"]})
    assert sorted(p.name for p in lib.iterdir()) == ["ggplot2"]


def _interrupt(lib, *, named=()):
    def install(rscript, packages, library, cancel=None):
        _put_package(lib, "systemfonts")  # 依赖装上了，主包还没装完就被打断
        error = nativeggplot_setup.SetupError(
            "r_install_timeout", "x", {}, installed=[], failed=list(packages)
        )
        error.interrupted = True
        error.dependencies = list(named)
        raise error

    return install


def test_an_interrupted_install_claims_dependencies_r_announced(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    monkeypatch.setattr(
        nativeggplot_setup, "install_packages", _interrupt(lib, named=["systemfonts"])
    )
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert result.code == "r_install_timeout" and result.mutated
    snap = re.search(r"snap_\w+", result.content).group(0)
    run_tool(REGISTRY["rollback"], ctx, {"snapshot": snap})
    assert list(lib.iterdir()) == []


def test_an_interrupted_install_says_what_it_cannot_attribute(tmp_path, monkeypatch):
    lib = tmp_path / "rlib"
    lib.mkdir()
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=Asker(), library=str(lib))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", _interrupt(lib))
    result = run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert '"not_tracked_for_rollback": [\n  "systemfonts"' in result.content
    snap = re.search(r"snap_\w+", result.content).group(0)
    back = run_tool(REGISTRY["rollback"], ctx, {"snapshot": snap})
    assert "left in place: systemfonts" in back.content
    assert [p.name for p in lib.iterdir()] == ["systemfonts"], "说不清来历的不删"


def test_r_announced_dependencies_are_read_from_its_own_message():
    notes = [
        "also installing the dependencies ‘systemfonts’, ‘textshaping’",
        "also installing the dependency 'rlang'",
        "trying URL 'https://cloud.r-project.org/x.tgz'",
    ]
    assert nativeggplot_setup._dependencies_named(notes) == ["systemfonts", "textshaping", "rlang"]


# =========================================================================== 第 15 期：清安装锁、请用户装 R
def _lock(library: Path, name: str = "00LOCK-ggplot2", *, age: float = 3600.0) -> Path:
    """库里一把锁（带一层深处的文件），整棵树的修改时间都拨到 `age` 秒前。"""
    import time

    lock = library / name
    (lock / "ggplot2" / "R").mkdir(parents=True, exist_ok=True)
    (lock / "ggplot2" / "R" / "ggplot2.rdb").write_bytes(b"x")
    then = time.time() - age
    for path in (
        lock,
        lock / "ggplot2",
        lock / "ggplot2" / "R",
        lock / "ggplot2" / "R" / "ggplot2.rdb",
    ):
        os.utime(path, (then, then))
    return lock


def _r15(tmp_path, monkeypatch, *, answer="yes", marked=True, target=None):
    lib = tmp_path / "Rlib"
    lib.mkdir(exist_ok=True)
    ask = Asker(answer)
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask)
    monkeypatch.setattr(nativeggplot_setup, "_check", lambda *a: (str(target or lib), [], []))
    if marked:
        nativeggplot_setup._record_interruption(str(lib))
    return ctx, ask, lib


def test_clear_lock_removes_only_quiet_locks_tavotto_left_after_asking(tmp_path, monkeypatch):
    ctx, ask, lib = _r15(tmp_path, monkeypatch)
    lock = _lock(lib)
    _put_package(lib, "ggplot2")
    ctx.verification = {"r_selftest": ["x", None]}
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert not result.is_error, result.content
    assert not lock.exists() and (lib / "ggplot2").is_dir(), "只删锁，不碰库里的包"
    assert nativeggplot_setup.interrupted_library() is None, "清完就忘掉中断标记"
    [card] = ask.cards
    assert card["tool"] == "clear_r_install_lock" and card["template"] == "r_lock"
    assert card["locks"] == ["00LOCK-ggplot2"] and card["library"] == "~/Rlib"
    assert ctx.verification is None, "清锁之后旧的自检通过不再算数"
    assert "rollback" not in result.content.replace("rolled back", ""), "删了回不去，不提回滚"


def test_clear_lock_refuses_without_tavottos_own_marker(tmp_path, monkeypatch):
    ctx, ask, lib = _r15(tmp_path, monkeypatch, marked=False)
    lock = _lock(lib)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert result.code == "r_lock_not_ours" and ask.cards == [] and lock.exists()


def test_clear_lock_refuses_a_library_other_than_the_marked_or_the_scripts_own(
    tmp_path, monkeypatch
):
    ctx, ask, lib = _r15(tmp_path, monkeypatch)
    other = tmp_path / "other"
    other.mkdir()
    lock = _lock(other)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(other)})
    assert result.code == "r_lock_not_ours" and lock.exists()
    # 标记的是这个库，但脚本用的是另一个库：也不删
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    ctx2, ask2, lib2 = _r15(tmp_path, monkeypatch, target=elsewhere)
    lock2 = _lock(lib2)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx2, {"library": str(lib2)})
    assert result.code == "r_lock_not_ours" and lock2.exists()
    assert ask.cards == ask2.cards == []


def test_clear_lock_refuses_a_lock_written_to_in_the_last_ten_minutes(tmp_path, monkeypatch):
    ctx, ask, lib = _r15(tmp_path, monkeypatch)
    lock = _lock(lib)
    # 顶层目录很旧，但深处刚写过一个文件：安装可能还在进行
    deep = lock / "ggplot2" / "R" / "ggplot2.rdb"
    os.utime(deep, None)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert result.code == "r_lock_recent" and ask.cards == [] and lock.exists()


def test_clear_lock_rechecks_after_the_card_and_keeps_a_lock_that_came_alive(tmp_path, monkeypatch):
    ctx, _ask, lib = _r15(tmp_path, monkeypatch)
    lock = _lock(lib)

    def ask(card):
        os.utime(lock / "ggplot2", None)  # 用户看卡时另一个安装开始写这把锁
        return {"answer": "yes"}

    ctx.ask = ask
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert result.code == "r_lock_recent" and lock.exists()


@pytest.mark.parametrize("answer", ["no", None])
def test_clear_lock_without_consent_removes_nothing(tmp_path, monkeypatch, answer):
    ctx, ask, lib = _r15(tmp_path, monkeypatch, answer=answer)
    lock = _lock(lib)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert result.is_error and lock.exists() and len(ask.cards) == 1
    assert nativeggplot_setup.interrupted_library() is not None


def _dir_link(target: Path, link: Path) -> None:
    """指向目录的链接：Windows 用目录联接（junction，不要特权），别处用符号链接。"""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_clear_lock_never_follows_a_linked_lock(tmp_path, monkeypatch):
    """名叫 00LOCK-* 的符号链接 / 目录联接不算锁：不列、不删、不走进它指向的目录。"""
    ctx, _ask, lib = _r15(tmp_path, monkeypatch)
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "keep.txt").write_text("keep", encoding="utf-8")
    _dir_link(precious, lib / "00LOCK-evil")
    assert nativeggplot_setup.is_link_like(lib / "00LOCK-evil")
    assert nativeggplot_setup.install_locks(lib) == []
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert not result.is_error and "nothing to remove" in result.content
    assert (precious / "keep.txt").exists() and os.path.lexists(lib / "00LOCK-evil")


def test_lock_quiet_check_does_not_walk_into_a_linked_folder(tmp_path):
    """锁里有指向别处的链接：算安静与否只看锁自己的树，不被链接那头刚改过的文件拖住。"""
    lock = tmp_path / "00LOCK-pkg"
    (lock / "pkg").mkdir(parents=True)
    old = time.time() - 3600
    os.utime(lock / "pkg", (old, old))
    os.utime(lock, (old, old))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "fresh.txt").write_text("now", encoding="utf-8")
    _dir_link(elsewhere, lock / "pkg" / "link")
    os.utime(lock / "pkg", (old, old))
    newest = rtools._newest_change(lock)
    assert newest is not None and newest < time.time() - 1800


def test_clear_lock_with_no_locks_left_just_forgets_the_marker(tmp_path, monkeypatch):
    ctx, ask, lib = _r15(tmp_path, monkeypatch)
    result = run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert not result.is_error and ask.cards == []
    assert nativeggplot_setup.interrupted_library() is None


def test_install_path_still_clears_its_own_locks_through_the_shared_helpers(tmp_path, monkeypatch):
    """`install_packages` 装前清锁与 `clear_r_install_lock` 用同一组函数：标记的库 = 目标库才删，删完忘掉标记。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    lib = tmp_path / "Rlib"
    lib.mkdir()
    lock = _lock(lib, "00LOCK", age=0)
    nativeggplot_setup._record_interruption(str(tmp_path / "another"))
    nativeggplot_setup._clear_stale_locks("Rscript", str(lib))
    assert lock.exists(), "标记的不是这个库：不删"
    nativeggplot_setup._record_interruption(str(lib))
    nativeggplot_setup._clear_stale_locks("Rscript", str(lib))
    assert not lock.exists() and nativeggplot_setup.interrupted_library() is None


def test_r_session_offers_lock_clearing_and_asking_for_r_but_not_installing_components(tmp_path):
    r_names = {t.name for t in tools_for(_ctx(tmp_path))}
    assert {"clear_r_install_lock", "ask_user_to_install"} <= r_names
    assert "install_system_component" not in r_names
    py_names = {t.name for t in tools_for(_ctx(tmp_path, r=False))}
    assert "clear_r_install_lock" not in py_names and "ask_user_to_install" in py_names


def test_r_prompt_tells_the_model_how_to_clear_locks_and_ask_for_r():
    prompt = fixsession.R_SYSTEM_PROMPT
    assert "clear_r_install_lock" in prompt and "you cannot remove them" not in prompt
    assert "ask_user_to_install with id `r_runtime`" in prompt


def _ask_r(tmp_path, monkeypatch, *, r=True, found="/opt/R/bin/Rscript", answer="yes"):
    from tavotto.engine import rlocate

    ask = Asker(answer)
    state = {"found": None}
    monkeypatch.setattr(rlocate, "find_rscript", lambda: state["found"])
    ctx = _ctx(tmp_path, r=r)
    ctx.ask = ask

    def answered(card):
        ask.cards.append(card)
        state["found"] = found  # 用户点「装好了」时 R 已经装上（或还没有，found=None）
        return {"answer": answer}

    ctx.ask = answered
    return ctx, ask


def test_asking_for_r_verifies_with_the_shared_finder_and_names_the_rscript(tmp_path, monkeypatch):
    ctx, ask = _ask_r(tmp_path, monkeypatch)
    result = run_tool(REGISTRY["ask_user_to_install"], ctx, {"id": "r_runtime"})
    assert not result.is_error, result.content
    assert (
        "status: installed" in result.content
        and "rscript_found: /opt/R/bin/Rscript" in result.content
    )
    assert "read_r_environment" in result.content and "try_run" not in result.content
    [card] = ask.cards
    assert card["component"] == "r_runtime" and card["link"] == "https://cran.r-project.org/"
    assert card["manual"] is True


def test_asking_for_r_does_not_take_the_users_word_for_it(tmp_path, monkeypatch):
    ctx, _ask = _ask_r(tmp_path, monkeypatch, found=None)
    result = run_tool(REGISTRY["ask_user_to_install"], ctx, {"id": "r_runtime"})
    assert result.code == "not_verified"


def test_each_session_kind_asks_only_for_its_own_components(tmp_path, monkeypatch):
    ctx, ask = _ask_r(tmp_path, monkeypatch)
    result = run_tool(REGISTRY["ask_user_to_install"], ctx, {"id": "c_compiler"})
    assert result.code == "unknown_component" and ask.cards == []
    py, ask_py = _ask_r(tmp_path, monkeypatch, r=False)
    result = run_tool(REGISTRY["ask_user_to_install"], py, {"id": "r_runtime"})
    assert result.code == "unknown_component" and ask_py.cards == []


def test_without_any_rscript_the_tools_point_to_asking_for_r(tmp_path, monkeypatch):
    from tavotto.engine import rlocate

    monkeypatch.setattr(rlocate, "find_rscript", lambda: None)
    ctx = _ctx(tmp_path, FakeR(_out("read")))
    ctx.r_runtime["rscript"] = None
    result = run_tool(REGISTRY["read_r_environment"], ctx, {})
    assert result.code == "interpreter_not_executable"
    assert "ask_user_to_install with id `r_runtime`" in result.content


def test_r_platform_note_gives_examples_for_the_users_system_only():
    mac = fixsession.r_platform_note("darwin")
    assert "/opt/homebrew/bin/Rscript" in mac and "Cellar" in mac and "Program Files" not in mac
    win = fixsession.r_platform_note("win32")
    assert r"C:\Program Files\R\R-4.4.1\bin\Rscript.exe" in win and "homebrew" not in win
    assert "/usr/bin/Rscript" in fixsession.r_platform_note("linux")


def test_stable_rscript_prefers_the_path_link_over_the_versioned_cellar_path(tmp_path):
    from tavotto.engine import rlocate

    real = tmp_path / "opt" / "Cellar" / "r" / "4.6.2" / "bin" / "Rscript"
    real.parent.mkdir(parents=True)
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    link = tmp_path / "opt" / "bin" / "Rscript"
    link.parent.mkdir()
    os.link(real, link)  # 硬链接：同一个文件、不要符号链接权限（Windows 上也能建）
    assert rlocate.stable_rscript(str(real)) == str(link)
    # 链接指向别的 R：不替用户换
    other = tmp_path / "opt" / "Cellar" / "r" / "4.5.0" / "bin" / "Rscript"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\n")
    other.chmod(0o755)
    assert rlocate.stable_rscript(str(other)) == str(other)
    # 不是 Cellar 路径：原样
    assert rlocate.stable_rscript(str(link)) == str(link)


# =========================================================================== ADR 0239 D4-2：一张「修复计划」卡
def _plan_world(tmp_path, monkeypatch, answer="yes"):
    """R 修复会话：旧 Rscript、一个带陈旧锁（Tavotto 自己中断留下的）的包库；`other` 是计划里要改用的 Rscript。"""
    lib = tmp_path / "Rlib"
    lib.mkdir()
    ask = Asker(answer)
    ctx = _r14_ctx(tmp_path, monkeypatch, ask=ask)
    monkeypatch.setattr(nativeggplot_setup, "_check", lambda *a: (str(lib), [], []))
    nativeggplot_setup._record_interruption(str(lib))
    lock = _lock(lib)
    installer = FakeInstall(lib)
    monkeypatch.setattr(nativeggplot_setup, "install_packages", installer)
    plan = {
        "packages": ["svglite"],
        "runtime": {"rscript": _other_rscript(tmp_path), "library": str(lib)},
        "clear_locks": {"library": str(lib)},
    }
    return ctx, ask, lib, lock, plan


def _propose(ctx, plan):
    return run_tool(REGISTRY["propose_fix"], ctx, {"summary": "Fix R.", "r_plan": plan})


def test_one_plan_card_covers_install_runtime_and_lock(tmp_path, monkeypatch):
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch)
    result = _propose(ctx, plan)
    assert not result.is_error, result.content
    [card] = ask.cards
    assert card["tool"] == "propose_fix" and card["template"] == "r_plan"
    assert set(card["plan"]) == {"install", "runtime", "lock"}
    assert card["plan"]["install"]["packages"] == ["svglite"]
    assert card["plan"]["install"]["library"] == "~/Rlib"
    assert card["plan"]["install"]["mirror"] in {"cn", "global"}
    assert card["plan"]["lock"] == {"library": "~/Rlib", "locks": ["00LOCK-ggplot2"]}
    assert card["plan"]["runtime"]["rscript"].startswith("~/")
    # 三个工具各自执行，一张卡都不再弹
    for name, args in (
        ("set_r_runtime", plan["runtime"]),
        ("clear_r_install_lock", {"library": str(lib)}),
        ("install_r_packages", {"packages": ["svglite"]}),
    ):
        done = run_tool(REGISTRY[name], ctx, args)
        assert not done.is_error, (name, done.content)
    assert len(ask.cards) == 1
    assert not lock.exists() and (lib / "svglite").is_dir()
    assert ctx.r_runtime["rscript"] == plan["runtime"]["rscript"]
    assert ctx.r_install_approved is False, "计划批准不顺手放开卡上没列的包"


def test_plan_approval_covers_only_what_the_card_listed(tmp_path, monkeypatch):
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch)
    _propose(ctx, plan)
    # 卡上是 svglite：另一个包要走自己的单项卡
    run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["patchwork"]})
    assert [c["tool"] for c in ask.cards] == ["propose_fix", "install_r_packages"]
    # 卡上是 other：换成第三个 Rscript 要走自己的单项卡
    third = tmp_path / "third" / ("Rscript.exe" if os.name == "nt" else "Rscript")
    third.parent.mkdir()
    third.write_text("", encoding="utf-8")
    run_tool(REGISTRY["set_r_runtime"], ctx, {"rscript": str(third), "library": str(lib)})
    assert [c["tool"] for c in ask.cards][-1] == "set_r_runtime"
    # 卡上是 00LOCK-ggplot2：又多出一把锁，要走自己的单项卡
    _lock(lib, "00LOCK-rlang")
    run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert [c["tool"] for c in ask.cards][-1] == "clear_r_install_lock"
    assert lock.exists() is False


def test_plan_grants_are_single_use(tmp_path, monkeypatch):
    ctx, ask, lib, _lock_path, plan = _plan_world(tmp_path, monkeypatch)
    _propose(ctx, plan)
    run_tool(REGISTRY["set_r_runtime"], ctx, plan["runtime"])
    run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert len(ask.cards) == 1
    run_tool(REGISTRY["install_r_packages"], ctx, {"packages": ["svglite"]})
    assert len(ask.cards) == 2, "同一项第二次不再有计划卡的批准"


def test_a_declined_plan_grants_nothing(tmp_path, monkeypatch):
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch, answer="no")
    result = _propose(ctx, plan)
    assert "declined" in result.content and ctx.r_plan_grant == {}
    run_tool(REGISTRY["clear_r_install_lock"], ctx, {"library": str(lib)})
    assert len(ask.cards) == 2 and lock.exists(), "没批准就走单项卡，这里也被拒绝，锁还在"


def test_plan_items_that_fail_their_own_gates_never_reach_the_card(tmp_path, monkeypatch):
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch)
    bad = {**plan, "packages": ["../evil"]}
    assert _propose(ctx, bad).code == "bad_arguments"
    nativeggplot_setup.forget_interruption()
    assert _propose(ctx, {"clear_locks": {"library": str(lib)}}).code == "r_lock_not_ours"
    assert _propose(ctx, {"runtime": {"rscript": "/nope/Rscript"}}).code == (
        "interpreter_not_executable"
    )
    assert _propose(ctx, {"bogus": 1}).code == "bad_arguments"
    assert ask.cards == [] and lock.exists()


def test_plan_never_starts_an_rscript_the_user_has_not_approved(tmp_path, monkeypatch):
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch)
    probed = []
    monkeypatch.setattr(
        nativeggplot_setup,
        "_check",
        lambda rscript, *a: probed.append(rscript) or (str(lib), [], []),
    )
    new = plan["runtime"]["rscript"]
    # 没给包库：要启动新 Rscript 才知道目标库——不为出卡去跑它
    no_library = {"packages": ["svglite"], "runtime": {"rscript": new}}
    assert _propose(ctx, no_library).code == "bad_arguments"
    # 给了包库：目标库直接就是它，不需要问任何 Rscript
    assert not _propose(ctx, plan).is_error
    assert new not in probed and ask.cards[-1]["template"] == "r_plan"


def test_the_plan_card_reaches_the_page_with_its_items_and_one_card_does_the_whole_repair(live):
    client, runner, tmp_path, monkeypatch = live
    lib = tmp_path / "newlib"
    lib.mkdir()
    other = _other_rscript(tmp_path)
    nativeggplot_setup._record_interruption(str(lib))
    _lock(lib)
    plan = {
        "packages": ["svglite"],
        "runtime": {"rscript": other, "library": str(lib)},
        "clear_locks": {"library": str(lib)},
    }
    model = Scripted(
        [("propose_fix", {"summary": "Model's own sentence.", "r_plan": plan})],
        [("set_r_runtime", plan["runtime"])],
        [("clear_r_install_lock", {"library": str(lib)})],
        [("install_r_packages", {"packages": ["svglite"]})],
        [("finish", {"outcome": "not_fixed", "summary": "Stopped."})],
    )
    monkeypatch.setattr(fixsession, "build_model", lambda _c: (model, fixsession.NO_REDACTION))
    monkeypatch.setattr(nativeggplot_setup, "install_packages", FakeInstall(lib, deps=()))
    monkeypatch.setattr(nativeggplot_setup, "_check", lambda *a: (str(lib), [], []))
    fix_id = client.post(
        "/api/ai/fix/r", json={"script": "plot.R", "rscript": _rscript(tmp_path)}
    ).get_json()["fix_id"]
    import time

    cards = []
    end = time.monotonic() + 15
    while time.monotonic() < end:
        body = client.get(f"/api/ai/fix/{fix_id}").get_json()
        if body["state"] == "finished":
            break
        card = body.get("card")
        if body["state"] == "waiting" and card and card["id"] not in {c["id"] for c in cards}:
            cards.append(card)
            client.post(
                f"/api/ai/fix/{fix_id}/answer", json={"card_id": card["id"], "answer": "yes"}
            )
        time.sleep(0.02)
    [card] = cards
    assert card["template"] == "r_plan" and card["tool"] == "propose_fix"
    assert card["plan"]["install"]["packages"] == ["svglite"]
    assert card["plan"]["runtime"]["rscript"].endswith(Path(other).name)
    assert card["plan"]["lock"]["locks"] == ["00LOCK-ggplot2"]
    assert "Model's own sentence" not in card["summary"], "卡上不显示模型自己写的那句"
    assert (lib / "svglite").is_dir() and not (lib / "00LOCK-ggplot2").exists()


@pytest.mark.parametrize("take", ["install", "runtime", "lock"])
def test_the_grant_is_what_lets_each_tool_skip_its_own_card(tmp_path, monkeypatch, take):
    """反证：没有计划批准时三项都各自问；有了就都不问，并记下是用户批准的、是哪一步。"""
    ctx, ask, lib, lock, plan = _plan_world(tmp_path, monkeypatch)
    calls = {
        "install": ("install_r_packages", {"packages": ["svglite"]}),
        "runtime": ("set_r_runtime", plan["runtime"]),
        "lock": ("clear_r_install_lock", {"library": str(lib)}),
    }
    name, args = calls[take]
    if take != "runtime":
        ctx.r_runtime.update(rscript=plan["runtime"]["rscript"], library=str(lib))
    run_tool(REGISTRY[name], ctx, args)
    assert len(ask.cards) == 1, "没有计划批准：自己问"
    _propose(ctx, plan)
    ask.cards.clear()
    if take != "runtime":
        ctx.r_runtime.update(rscript=_rscript(tmp_path), library=str(lib))
    ctx.step = 7
    run_tool(REGISTRY[name], ctx, args)
    assert ask.cards == [], "计划批准过的这一项不再弹自己的卡"
