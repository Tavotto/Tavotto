"""AI 修复开放给宿主（ADR 0248 第 2 期）：`tavotto_fix`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

判据的主语：

* **执行器看到的调用**（注入的假 installer）：没预览 / 参数变了 / 预览用过一次，就**一次都不许被调到**——两步确认真拦在执行之前，
  不是拦在回包文字上；
* **回包里的 `executed` / `status` / `next`**：第一步只有预览，不含执行结果；
* **工具清单**：宿主里不给 `pick_file` / `prepare_diagnostics` / `convert_script`；整个修复箱只占 **一个** MCP 工具；
* **读取范围**：授权工作区之外的文件、凭据形状的文件读不到；
* **会话**：取消后再调回 `fix_session_ended`，新会话取代没收尾的旧宿主会话；收尾的 `finish(fixed)` 不冒充「已验证」。

假环境 / 假 installer 经桥里的 `_fix_ctx_extras` 缝注入，绝不往真实环境装包；用例里不探 5089、不起真 worker。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import fixhost, fixsession, pool, rlocate, rruntime  # noqa: E402
from tavotto.engine.fixtools import rtools  # noqa: E402
from tavotto.engine.fixtools.base import R_HOST_SESSION_TOOLS  # noqa: E402
from tavotto_mcp import bridge, nextstep, server  # noqa: E402
from test_fix_rtools import FakeR, _out  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions, project  # noqa: E402, F401


class FakeEnv:
    def __init__(self) -> None:
        self.pkgs = {"pip": "24.0", "numpy": "1.26.4"}
        self.installs: list[list[str]] = []

    def freezer(self, python):
        return "\n".join(f"{k}=={v}" for k, v in sorted(self.pkgs.items())) + "\n"

    def installer(self, python, reqs):
        self.installs.append(list(reqs))
        for r in reqs:
            name, _, ver = r.partition("==")
            self.pkgs[name.lower()] = ver or "9.9"
        return {"ok": True, "code": "", "done": list(reqs)}

    def uninstaller(self, python, dists):
        return {"ok": True, "code": "", "done": list(dists)}


@pytest.fixture(autouse=True)
def fresh(project, tmp_path, tmp_path_factory, monkeypatch):
    # 假主目录与工作区是两棵互不包含的树（主目录若是工作区的子目录，授权会被判成「范围太宽」）
    home = tmp_path_factory.mktemp("fixhome")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    py = tmp_path / "venvs" / "lab" / ("Scripts" if os.name == "nt" else "bin") / "python"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    env = FakeEnv()
    monkeypatch.setattr(
        bridge,
        "_fix_ctx_extras",
        lambda _project: {
            "environments": {"e": str(py)},
            "installer": env.installer,
            "uninstaller": env.uninstaller,
            "freezer": env.freezer,
            "home": home,
        },
    )
    bridge._FIX_FAILURES.clear()
    fixhost.reset_for_tests()
    yield env
    fixhost.reset_for_tests()
    bridge._FIX_FAILURES.clear()


def _start(project, **kw):
    res = _call(
        "tavotto_fix", {"mode": "start", "project_path": str(project), "script": "fig1.py", **kw}
    )
    assert not res.get("isError"), res
    return _body(res)


def _tool(fix_id, tool, arguments=None, *, confirm=False):
    args = {"mode": "tool", "fix_id": fix_id, "tool": tool, "arguments": arguments or {}}
    if confirm:
        args["explicit_confirm"] = True
    return _call("tavotto_fix", args)


def _code(res):
    assert res.get("isError") is True, res
    return _body(res)["code"]


# ------------------------------- 工具表 -------------------------------------
def test_fix_toolbox_is_one_merged_mcp_tool_not_forty_four():
    tools = {t["name"]: t for t in server._tools()}
    fixes = [n for n in tools if n == "tavotto_fix" or "fix" in n.split("_")[1:2]]
    assert "tavotto_fix" in tools
    schema = tools["tavotto_fix"]["inputSchema"]
    assert schema["required"] == ["mode"]
    assert schema["properties"]["mode"]["enum"] == ["start", "tool", "status", "finish"]
    # 修复箱的 44 个工具名一个都不平铺成 MCP 工具
    from tavotto.engine.fixtools import REGISTRY

    assert not set(REGISTRY) & set(tools)
    assert fixes == ["tavotto_fix"] or "tavotto_fix_to_journal" in fixes  # 旧的期刊工具不算


def test_tool_is_absent_and_refuses_when_the_engine_has_no_fixhost(monkeypatch):
    real = bridge._optional_engine
    monkeypatch.setattr(bridge, "_optional_engine", lambda n: None if n == "fixhost" else real(n))
    assert "tavotto_fix" not in {t["name"] for t in server._tools()}
    res = _call("tavotto_fix", {"mode": "start"})
    assert _code(res) == "fix_unavailable"


PRIVACY = "修复时读到的日志和文件内容，会交给你在编辑器里使用的 AI。"


def test_privacy_sentence_is_in_the_tool_description_and_the_reference_verbatim():
    tools = {t["name"]: t for t in server._tools()}
    assert PRIVACY in tools["tavotto_fix"]["description"]
    ref = (
        Path(__file__).resolve().parent.parent
        / "codex-plugin/skills/tavotto-figure/references/first-run-and-recovery.md"
    )
    assert PRIVACY in ref.read_text(encoding="utf-8")


def test_degraded_server_knows_the_tool_name():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "tavotto_mcp_launcher_server", Path(server.__file__).parent.parent / "server.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "tavotto_fix" in mod.NORMAL_TOOLS


# ------------------------------- 起会话 / 越界 ---------------------------------
def test_start_returns_a_session_and_a_tool_index_without_host_withheld_tools(project):
    body = _start(project)
    names = {t["name"] for t in body["tools"]}
    assert {"read_run_report", "read_file", "install_packages", "propose_fix", "finish"} <= names
    assert not names & {"pick_file", "prepare_diagnostics", "convert_script"}
    assert body["state"] == "running" and body["fix_id"].startswith("fx_")
    assert str(project) not in json.dumps(body, ensure_ascii=False)  # 回包里没有绝对路径


def test_start_refuses_projects_outside_the_authorized_workspace(tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "fig1.py").write_text("x = 1\n", encoding="utf-8")
    res = _call(
        "tavotto_fix", {"mode": "start", "project_path": str(elsewhere), "script": "fig1.py"}
    )
    assert _code(res) == "path_out_of_scope"
    assert not fixhost._SCOPES  # 没有悄悄起出一个会话


@pytest.mark.parametrize("script", ["../outside.py", "/etc/passwd", "nope.py", ""])
def test_start_refuses_scripts_that_are_not_inside_the_project(project, script):
    res = _call("tavotto_fix", {"mode": "start", "project_path": str(project), "script": script})
    assert res.get("isError") is True
    assert not fixhost._SCOPES


@pytest.mark.parametrize("name", ["notes.Rmd", "page.Rnw"])
def test_start_refuses_r_documents(project, name):
    (project / name).write_text("x <- 1\n", encoding="utf-8")
    res = _call("tavotto_fix", {"mode": "start", "project_path": str(project), "script": name})
    assert _code(res) == "fix_r_unsupported"
    text = (
        f"AI 修复只支持 .R 脚本，这个文件是 {name[name.index('.') :]}。"
        "请将其中的绘图代码另存为 .R 文件，再重新修复。"
    )
    step = _body(res)["next"]
    assert step["action"] == "ask_user" and step["question"] == _body(res)["error"] == text
    assert res["content"][0]["text"] == text
    assert not fixhost._SCOPES and fixsession.SESSIONS.active() is None


def test_start_refuses_r_scripts_when_the_engine_cannot_repair_them(project, monkeypatch):
    """旧引擎没有 `R_REPAIR_SUFFIX`（更旧的会把 .R 开成 Python 修复会话）：桥自己拒。"""
    monkeypatch.delattr(fixhost, "R_REPAIR_SUFFIX")
    (project / "plot.R").write_text("x <- 1\n", encoding="utf-8")
    res = _call("tavotto_fix", {"mode": "start", "project_path": str(project), "script": "plot.R"})
    assert _code(res) == "fix_r_unsupported" and not fixhost._SCOPES
    text = "当前版本的 Tavotto 还不能在 AI 编辑器中修复 R 脚本。请更新 Tavotto，然后重试。"
    assert _body(res)["error"] == _body(res)["next"]["question"] == text
    assert "tavotto_fix" in {t["name"] for t in server._tools()}


# ------------------------------- R 修复会话（ADR 0248 第 8 期） ---------------------------------
@pytest.fixture
def r_repair(project, tmp_path, monkeypatch):
    """假 Rscript + 假执行器的 R 修复会话；不起真 R。"""
    exe = "Rscript.exe" if os.name == "nt" else "Rscript"
    paths = []
    for folder in ("r-one", "r-two"):
        path = tmp_path / folder / exe
        path.parent.mkdir()
        path.write_text("", encoding="utf-8")
        paths.append(str(path))
    monkeypatch.setattr(rlocate, "find_rscript", lambda: paths[0])
    runner = FakeR(_out("selftest", cairo="OK"))
    monkeypatch.setattr(bridge, "_fix_ctx_extras", lambda _project: {"r_runner": runner})
    (project / "plot.R").write_text("p <- ggplot2::ggplot()\n", encoding="utf-8")
    res = _call("tavotto_fix", {"mode": "start", "project_path": str(project), "script": "plot.R"})
    assert not res.get("isError"), res
    return _body(res), paths, runner, res


def test_r_session_offers_only_the_read_selftest_and_settings_tools(r_repair):
    body, _paths, _runner, res = r_repair
    assert body["r_repair"] is True and "插件不运行脚本" in body["how"]
    assert "R 修复会话已开" in res["content"][0]["text"]
    assert {t["name"] for t in body["tools"]} == set(R_HOST_SESSION_TOOLS)
    for name in (
        "install_r_packages",
        "clear_r_install_lock",
        "ask_user_to_install",
        "propose_fix",
    ):
        refused = _tool(body["fix_id"], name)
        assert _code(refused) == "tool_unavailable", name


def test_r_session_report_says_there_is_no_desktop_failure_record(r_repair):
    body, *_ = r_repair
    report = _body(_tool(body["fix_id"], "read_run_report"))["result"]
    assert "no_failure_report" in report and "has no record of a failed run" in report
    assert '"error"' not in report


def test_r_selftest_runs_without_confirmation(r_repair):
    body, paths, runner, _ = r_repair
    out = _body(_tool(body["fix_id"], "run_r_selftest"))
    assert out["ok"] and json.loads(out["result"])["passed"] is True
    ((command, timeout),) = runner.calls
    assert command[:2] == [paths[0], "--vanilla"] and timeout == rtools.SELFTEST_TIMEOUT_SECONDS
    done = _body(_tool(body["fix_id"], "finish", {"outcome": "fixed", "summary": "R works."}))
    assert done["verified"] is False
    assert done["result"] == (
        "R 环境检查通过，但 plot.R 还没有重新运行。请在 Tavotto 中点「用 R 运行」；"
        "成功后点「允许 MCP 编辑」，AI 编辑器就能继续修改这张图。"
    )
    assert done["after_user"] == {"tool": "tavotto_open_figure"} and "next_step" not in done


@pytest.mark.parametrize("selftest_first", [False, True])
def test_r_finish_says_passed_only_after_a_passing_selftest(r_repair, selftest_first):
    """没做自检、或自检没通过：`fixed` 收不了尾；放弃收尾也不带「检查通过」那句。"""
    body, _paths, runner, _ = r_repair
    if selftest_first:
        runner.text = _out("selftest", cairo="FAIL")
        assert (
            json.loads(_body(_tool(body["fix_id"], "run_r_selftest"))["result"])["passed"] is False
        )
    refused = _body(_tool(body["fix_id"], "finish", {"outcome": "fixed", "summary": "R works."}))
    assert refused["ok"] is False and "检查通过" not in json.dumps(refused, ensure_ascii=False)
    ended = _body(_tool(body["fix_id"], "finish", {"outcome": "not_fixed", "summary": "No."}))
    assert ended["ok"] and "检查通过" not in json.dumps(ended, ensure_ascii=False)
    assert "after_user" not in ended


def test_set_r_runtime_is_two_step_and_says_it_needs_a_rerun_in_desktop(r_repair, project):
    body, paths, _runner, _ = r_repair
    args = {"rscript": paths[1]}
    preview = _body(_tool(body["fix_id"], "set_r_runtime", args))
    assert preview["status"] == "needs_confirmation" and preview["executed"] is False
    lines = preview["next"]["question"].split("\n")
    assert lines[0] == "为了让 plot.R 正常运行，建议更换 Tavotto 使用的 R。"
    assert lines[1].startswith("换成：") and lines[1].endswith(os.path.basename(paths[1]))
    assert lines[2:] == [
        "R 包位置：R 的默认位置",
        "只更改 Tavotto 的设置，不影响您电脑上的 R。更换后，请在 Tavotto 中重新点「用 R 运行」。",
        "是否更换？",
    ]
    assert rruntime.remembered(project, "plot.R") is None
    done = _body(_tool(body["fix_id"], "set_r_runtime", args, confirm=True))
    assert done["ok"] and "takes effect only when they run the script again" in done["result"]
    assert rruntime.remembered(project, "plot.R") == {"rscript": paths[1]}
    assert (project / "plot.R").read_text(encoding="utf-8") == "p <- ggplot2::ggplot()\n"


def test_set_r_runtime_refuses_when_another_process_changed_it_meanwhile(r_repair, project):
    body, paths, _runner, _ = r_repair
    args = {"rscript": paths[1]}
    _tool(body["fix_id"], "set_r_runtime", args)
    rruntime.remember(project, "plot.R", "/elsewhere/Rscript", None)  # 预览之后别处改了
    res = _tool(body["fix_id"], "set_r_runtime", args, confirm=True)
    assert _body(res)["code"] == "settings_unwritable", res
    assert "changed the remembered R setting" in _body(res)["result"]
    assert rruntime.remembered(project, "plot.R") == {"rscript": "/elsewhere/Rscript"}


def test_bad_mode_and_missing_ids_are_refused(project):
    assert _code(_call("tavotto_fix", {"mode": "nope"})) == "bad_arguments"
    assert _code(_call("tavotto_fix", {"mode": "tool", "tool": "read_file"})) == "bad_arguments"
    assert (
        _code(_call("tavotto_fix", {"mode": "status", "fix_id": "fx_unknown"})) == "fix_not_found"
    )


# ------------------------------- 只读诊断 / 读取范围 ----------------------------
def test_run_report_carries_the_recorded_open_failure(project):
    bridge.note_fix_failure(
        str(project), "fig1.py", "missing_dependency", "No module named colorcet_x"
    )
    fix_id = _start(project)["fix_id"]
    res = _tool(fix_id, "read_run_report")
    body = _body(res)
    assert body["ok"] is True and "colorcet_x" in body["result"]
    assert "missing_dependency" in body["result"]


def test_read_scope_is_unrestricted_in_the_host_but_credentials_stay_denied(
    project, fresh, tmp_path_factory
):
    """维护者 Desk 卡 c-72ead3ca20（scope=none，只限宿主）：主目录外的路径可读；凭据文件仍被拒。"""
    (project / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (project / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "d.csv"  # 既不在项目、也不在（假）主目录里
    elsewhere.write_text("x\n", encoding="utf-8")
    fix_id = _start(project)["fix_id"]
    inside = _body(_tool(fix_id, "read_file", {"path": "data.csv"}))
    assert inside["ok"] is True and "a,b" in inside["result"]
    outside = _body(_tool(fix_id, "read_file", {"path": str(elsewhere)}))
    assert outside["ok"] is True and "x" in outside["result"]
    denied = _body(_tool(fix_id, "read_file", {"path": ".env"}))
    assert denied["ok"] is False and denied["code"] == "denied"


# ------------------------------- 两步确认 ---------------------------------------
INSTALL = {"env": "e", "packages": ["colorcet"]}


def test_listed_install_is_preview_only_until_the_user_confirmed_that_exact_call(project, fresh):
    fix_id = _start(project)["fix_id"]
    first = _body(_tool(fix_id, "install_packages", INSTALL))
    assert first["status"] == "needs_confirmation" and first["executed"] is False
    assert first["next"]["action"] == "ask_user" and first["code"] == "fix_confirmation_required"
    assert first["confirm_with"]["explicit_confirm"] is True
    assert fresh.installs == []  # 执行器一次都没被调到
    # 带 explicit_confirm 但参数与预览的不是同一份：照样只回预览
    other = _body(
        _tool(fix_id, "install_packages", {**INSTALL, "packages": ["seaborn"]}, confirm=True)
    )
    assert other["status"] == "needs_confirmation" and "没有找到对应的预览" in other["note"]
    assert fresh.installs == []
    done = _body(_tool(fix_id, "install_packages", INSTALL, confirm=True))
    assert done["ok"] is True and "status" not in done
    assert fresh.installs == [["colorcet"]]
    # 一次性：同一份预览不能反复当许可
    again = _body(_tool(fix_id, "install_packages", INSTALL, confirm=True))
    assert again["status"] == "needs_confirmation"
    assert fresh.installs == [["colorcet"]]


def test_confirm_without_any_preview_never_executes(project, fresh):
    fix_id = _start(project)["fix_id"]
    res = _body(_tool(fix_id, "install_packages", INSTALL, confirm=True))
    assert res["status"] == "needs_confirmation" and res["executed"] is False
    assert fresh.installs == []


def test_every_gated_tier_is_gated_in_the_host(project):
    from tavotto.engine.fixtools import REGISTRY

    started = _start(project)
    fix_id = started["fix_id"]
    offered = {t["name"] for t in started["tools"]}
    gated = {n for n in offered if REGISTRY[n].tier in fixhost.GATED_TIERS}
    # `user_env` / `listed` 两档里本会话给得到的工具都在（R 专用的 install_r_packages 不在 Python 宿主会话里）。
    # `outward`（联网只读）不在这里：按桌面同一套确认规则，由工具自己的批准卡把关（见下一条，Desk 卡 c-9a8370a467 `outward=same`）
    assert gated == {
        "install_packages",
        "run_command",
        "select_environment",
        "install_system_component",
    }
    for name in sorted(gated):
        res = _body(_tool(fix_id, name, {}))
        assert res["status"] == "needs_confirmation" and res["executed"] is False, name


def test_outward_read_tools_follow_the_desktop_rule_ask_once_per_session(project):
    """联网只读工具（outward）与桌面同一分级：工具自己的批准卡把关，同一会话同意过一次就不再问；不在宿主里多加一道每次都问。"""
    from tavotto.engine import packagecheck

    started = _start(project)
    fix_id = started["fix_id"]
    ctx = fixsession.SESSIONS.session(fix_id, fixhost._SCOPES[fix_id]).ctx
    ran = []

    def dry_run(python, canonical, cancel):
        ran.append(canonical)
        return {"code": "dependency_not_found", "out": "", "source": "default", "index_url": None}

    ctx.package_check = packagecheck.PackageCheckHooks(dry_run=dry_run)
    args = {"env": "e", "package": "colorcet"}
    first = _body(_tool(fix_id, "check_package_availability", args))
    assert (
        first["status"] == "needs_confirmation" and first["executed"] is False
    )  # 工具自己的批准卡 -> 预览
    assert ran == [] and ctx.package_check_approved is False
    _tool(fix_id, "check_package_availability", args, confirm=True)  # 用户同意：这一次执行
    assert ctx.package_check_approved is True and ran
    ran.clear()
    again = _body(_tool(fix_id, "check_package_availability", {**args, "package": "seaborn"}))
    assert again.get("status") != "needs_confirmation" and ran  # 同一会话不再问


def test_propose_fix_becomes_ask_user_and_confirmation_unlocks_approved_installs(project, fresh):
    fix_id = _start(project)["fix_id"]
    plan = {"summary": "装 colorcet", "packages": ["colorcet"]}
    first = _body(_tool(fix_id, "propose_fix", plan))
    assert first["status"] == "needs_confirmation" and first["next"]["action"] == "ask_user"
    assert first["preview"]["packages"] == ["colorcet"]
    approved = _body(_tool(fix_id, "propose_fix", plan, confirm=True))
    assert "approved" in approved["result"]


def test_ask_user_question_is_handed_to_the_host_not_answered(project):
    fix_id = _start(project)["fix_id"]
    res = _body(
        _tool(
            fix_id,
            "ask_user",
            {"question": "数据在哪个文件夹？", "options": [{"id": "a", "label": "data/"}]},
        )
    )
    assert res["status"] == "needs_user_answer" and res["executed"] is False
    assert res["next"] == {
        "action": "ask_user",
        "question": "数据在哪个文件夹？",
        "options": ["data/"],
    }


@pytest.mark.parametrize("name", ["pick_file", "prepare_diagnostics", "convert_script"])
def test_withheld_tools_are_not_callable_in_the_host(project, name):
    fix_id = _start(project)["fix_id"]
    res = _tool(fix_id, name, {"purpose": "x", "summary": "x"})
    body = _body(res)
    assert body["ok"] is False and body["code"] == "tool_unavailable"


def test_withheld_tools_point_at_a_route_that_works(project):
    fix_id = _start(project)["fix_id"]
    want = {
        "convert_script": "tavotto_convert",
        "prepare_diagnostics": "联系作者",
        "pick_file": "路径",
    }
    for name, words in want.items():
        body = _body(_tool(fix_id, name, {"purpose": "x", "summary": "x"}))
        assert body["code"] == "tool_unavailable" and body["executed"] is False, name
        assert body["next"]["action"] == "ask_user" and words in body["next"]["question"], name


# ------------------------------- 跨进程环境锁 -------------------------------------
HOLDER = (
    "import sys, time\n"
    "from tavotto.engine import envfilelock\n"
    "with envfilelock.hold('k', sys.argv[1]):\n"
    "    print('held', flush=True)\n"
    "    sys.stdin.readline()\n"
)


@pytest.fixture
def other_process(tmp_path):
    """另一个 Python 进程握着某个解释器环境的跨进程锁（共用同一份数据目录）；`release()` 让它放手。"""
    import subprocess

    procs = []

    def hold(python: str):
        p = subprocess.Popen(
            [sys.executable, "-c", HOLDER, python],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src")},
        )
        assert p.stdout.readline().strip() == "held"
        procs.append(p)
        return p

    yield hold
    for p in procs:
        if p.poll() is None:
            try:
                p.stdin.write("\n")
                p.stdin.flush()
            except OSError:
                pass
        p.wait(timeout=20)
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass


def test_install_is_refused_while_another_process_mutates_the_same_environment(
    project, monkeypatch, other_process, tmp_path_factory
):
    py = tmp_path_factory.mktemp("busyenv") / "python"
    py.write_bytes(b"")
    calls = []
    from tavotto.engine import deprepair

    monkeypatch.setattr(deprepair, "_pip_install", lambda *a, **k: calls.append(a) or (0, ""))
    monkeypatch.setattr(
        bridge,
        "_fix_ctx_extras",
        lambda _p: {"environments": {"e": str(py)}, "freezer": lambda python: "pip==24.0\n"},
    )
    holder = other_process(str(py))
    fix_id = _start(project)["fix_id"]
    # 缺省值只是第二道保险：这里改回「等」，证明宿主一次调用自己显式不等（挂十分钟的话这条会超时）
    from tavotto.engine import envfilelock

    monkeypatch.setattr(envfilelock, "DEFAULT_WAIT", True)
    _tool(fix_id, "install_packages", INSTALL)  # 预览
    busy = _body(_tool(fix_id, "install_packages", INSTALL, confirm=True))
    assert busy["code"] == "env_busy" and busy["executed"] is False and busy["ok"] is False
    assert busy["next"]["action"] == "ask_user"
    assert "Tavotto 里正在修这个环境" in busy["next"]["question"]
    assert calls == []  # pip 一次都没被调到
    # 相邻状态：对方放手之后，同一份（重新预览、确认的）调用就能走到安装
    holder.stdin.write("\n")
    holder.stdin.flush()
    holder.wait(timeout=20)
    holder.stdin.close()
    _tool(fix_id, "install_packages", INSTALL)
    _tool(fix_id, "install_packages", INSTALL, confirm=True)
    assert len(calls) == 1


# ------------------------------- 收尾 / 取消 -------------------------------------
def test_finish_fixed_is_not_passed_off_as_verified(project):
    fix_id = _start(project)["fix_id"]
    body = _body(_tool(fix_id, "finish", {"outcome": "fixed", "summary": "装好了 colorcet"}))
    assert body["state"]["outcome"] == "fixed" and body["state"]["state"] == "finished"
    assert body["verified"] is False and "tavotto_open_figure" in body["next_step"]


def test_cancel_ends_the_session_and_later_calls_are_refused(project):
    fix_id = _start(project)["fix_id"]
    ended = _body(_call("tavotto_fix", {"mode": "finish", "fix_id": fix_id}))
    assert ended["state"] == "finished" and ended["outcome"] == "cancelled"
    assert _code(_tool(fix_id, "read_run_report")) == "fix_session_ended"


def test_a_new_start_replaces_an_abandoned_host_session(project):
    first = _start(project)["fix_id"]
    second = _start(project)["fix_id"]
    assert first != second
    assert (
        _body(_call("tavotto_fix", {"mode": "status", "fix_id": first}))["outcome"] == "cancelled"
    )
    assert _body(_call("tavotto_fix", {"mode": "status", "fix_id": second}))["state"] == "running"


def test_status_can_describe_tools_with_their_schema(project):
    fix_id = _start(project)["fix_id"]
    body = _body(
        _call(
            "tavotto_fix",
            {"mode": "status", "fix_id": fix_id, "describe": ["install_packages", "pick_file"]},
        )
    )
    assert [t["name"] for t in body["tools"]] == ["install_packages"]  # 不给的工具不描述
    assert body["tools"][0]["input_schema"]["required"]


# ------------------------------- 失败里的 next ------------------------------------
def _missing_dependency_error(project):
    exc = pool.WorkerError(
        "No module named colorcet_x", code="missing_dependency", module="colorcet_x"
    )
    return bridge._bridge_error_from_worker(exc, project=str(project), script="fig1.py")


def test_missing_dependency_next_points_at_tavotto_fix(project):
    err = _missing_dependency_error(project)
    payload = nextstep.attach(err.payload(), "tavotto_open_figure", {"project_path": str(project)})
    assert payload["next"]["tool"] == "tavotto_fix"
    assert payload["next"]["args"] == {
        "mode": "start",
        "project_path": str(project),
        "script": "fig1.py",
    }
    # 失败那次的脱敏摘要被记下来，起会话后 read_run_report 读得到
    fix_id = _start(project)["fix_id"]
    assert "colorcet_x" in _body(_tool(fix_id, "read_run_report"))["result"]


def test_missing_dependency_keeps_the_old_next_when_the_engine_has_no_fixhost(project, monkeypatch):
    real = bridge._optional_engine
    monkeypatch.setattr(bridge, "_optional_engine", lambda n: None if n == "fixhost" else real(n))
    payload = nextstep.attach(
        _missing_dependency_error(project).payload(), "tavotto_open_figure", {}
    )
    assert "fix_target" not in payload
    assert payload["next"]["action"] == "ask_user"


def test_unrelated_failures_do_not_get_a_fix_target(project):
    exc = pool.WorkerError("boom", code="render_failed")
    err = bridge._bridge_error_from_worker(exc, project=str(project), script="fig1.py")
    assert "fix_target" not in err.payload()


# ------------------------------- 工作区根改了之后旧会话不能再动原项目 -------------------------------------
@pytest.mark.parametrize("mode", ["tool", "status", "finish"])
def test_a_started_session_is_refused_after_the_workspace_root_moved(
    project, fresh, monkeypatch, tmp_path_factory, mode
):
    fix_id = _start(project)["fix_id"]
    _tool(fix_id, "install_packages", INSTALL)  # 预览，让「确认后能执行」的前提都在
    other = tmp_path_factory.mktemp("newroot")
    monkeypatch.setenv(bridge.ROOTS_ENV, str(other))  # 宿主改了授权根，原项目不在里面了
    bridge.reset_root_authority()
    args = {"mode": mode, "fix_id": fix_id}
    if mode == "tool":
        args.update(tool="install_packages", arguments=INSTALL, explicit_confirm=True)
    res = _call("tavotto_fix", args)
    body = _body(res)
    assert res.get("isError") is True and body["code"] == "workspace_root_changed"
    assert body["next"]  # 与 get_session 同一条 `next`
    assert fresh.installs == []  # 一次都没执行
    after = _call("tavotto_fix", {"mode": "tool", "fix_id": fix_id, "tool": "read_run_report"})
    assert _code(after) == "fix_session_ended"  # 会话已被收掉，单槽放出来了


def test_a_session_whose_root_is_unchanged_keeps_working(project):
    fix_id = _start(project)["fix_id"]
    for _ in range(2):
        assert _body(_tool(fix_id, "read_run_report"))["ok"] is True


# ------------------------------- 打开失败的数据缺失载荷带进修复报告 -------------------------------------
def _missing_input_failure(project, requested):
    from tavotto.engine import inputremap

    payload = inputremap.payload_for(
        "fig1.py", str(project), {"requested": requested, "absolute": False, "via": "open"}
    )
    exc = pool.WorkerError("FileNotFoundError", code="missing_input")
    exc.missing_input = payload
    return bridge._bridge_error_from_worker(exc, project=str(project), script="fig1.py")


LINK_ARGS = {
    "requested": "run_7.csv",  # 脚本里是 open(f"{name}.csv")：静态扫描认不出，只有那次失败的载荷里有
    "chosen": "data/run_7.csv",
    "summary": "把 run_7.csv 接到 data 文件夹里的同名文件",
    "evidence": "data 文件夹里只有这一个同名文件",
}


def test_dynamic_missing_input_from_the_failed_open_lets_link_data_file_proceed(project):
    (project / "fig1.py").write_text(
        "def main():\n    name = 'run_7'\n    open(f'{name}.csv')\n", encoding="utf-8"
    )
    (project / "data").mkdir()
    (project / "data" / "run_7.csv").write_text("a\n1\n", encoding="utf-8")
    err = _missing_input_failure(project, "run_7.csv")
    assert (
        err.payload()["fix_target"]["script"] == "fig1.py"
    )  # 打开失败回包指向修复，并记下了那次的载荷
    fix_id = _start(project)["fix_id"]
    report = _body(_tool(fix_id, "read_run_report"))["result"]
    assert "run_7.csv" in report and "missing_input" in report
    first = _body(_tool(fix_id, "link_data_file", LINK_ARGS))
    assert first.get("code") != "requested_unknown"
    assert first["status"] == "needs_confirmation" and first["executed"] is False
    done = _body(_tool(fix_id, "link_data_file", LINK_ARGS, confirm=True))
    assert done["ok"] is True and done.get("code") != "requested_unknown"


def test_without_the_failed_open_payload_a_dynamic_path_stays_unknown(project):
    """对照：没有那次失败的载荷（没经过打开失败）时，同一个动态路径确实认不出——证明上一条靠的是载荷。"""
    (project / "fig1.py").write_text(
        "def main():\n    name = 'run_7'\n    open(f'{name}.csv')\n", encoding="utf-8"
    )
    (project / "data").mkdir()
    (project / "data" / "run_7.csv").write_text("a\n1\n", encoding="utf-8")
    fix_id = _start(project)["fix_id"]
    res = _body(_tool(fix_id, "link_data_file", LINK_ARGS))
    assert res["ok"] is False and res["code"] == "requested_unknown"


def test_r_finish_drops_the_passed_selftest_once_the_r_is_changed(r_repair):
    """自检通过之后又换了 R：旧结论作废，「检查通过」那句不许出现。"""
    body, paths, _runner, _ = r_repair
    assert _body(_tool(body["fix_id"], "run_r_selftest"))["ok"]
    args = {"rscript": paths[1]}
    _tool(body["fix_id"], "set_r_runtime", args)
    assert _body(_tool(body["fix_id"], "set_r_runtime", args, confirm=True))["ok"]
    refused = _body(_tool(body["fix_id"], "finish", {"outcome": "fixed", "summary": "R works."}))
    assert refused["ok"] is False and "检查通过" not in json.dumps(refused, ensure_ascii=False)
    assert "after_user" not in refused
