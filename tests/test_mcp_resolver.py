"""MCP 启动器（codex-plugin/mcp/server.py）的运行时解析与降级模式。

盯的是 2026-08-20 撞到的那组事：

* Codex 配置里的 `python3` 是 Homebrew 的、import 不到 tavotto，而机器上明明
  有能用的引擎（worker 解释器 / 设置里指定的 / 插件自管 venv）——resolver
  必须把这几条都走到，且**每一条都要真的验证过 `import tavotto.engine`**；
* frozen 的 `tavotto-cli` 永远不能被当成解释器；
* 找不到引擎时的降级 server **不许把六个工具伪装成可用**（tools/list 只列
  真的能用的 `tavotto_health`），更不许返回「画布已打开」；
* `--health` / `--provision` 是可执行的诊断与自建入口，输出结构化 JSON。
"""

import importlib
import io
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "codex-plugin"
sys.path.insert(0, str(PLUGIN / "mcp"))

launcher = importlib.import_module("server")


def _touch_exe(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


@pytest.fixture()
def no_path_pythons(tmp_path, monkeypatch):
    """PATH 里没有任何 python：候选链的 PATH 兜底被清空，测试才可控。"""
    empty = tmp_path / "empty-bin"
    empty.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))
    for name in ("TAVOTTO_MCP_PYTHON", "TAVOTTO_WORKER_PYTHON", "MM_WORKER_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    return empty


# ------------------------------ 候选链次序 ---------------------------------
def test_candidate_priority_order(tmp_path, monkeypatch, no_path_pythons):
    """显式 > worker env > 设置 > 自管 venv > 从 CLI 反推。"""
    mcp_py = _touch_exe(tmp_path / "a" / "python3")
    worker_py = _touch_exe(tmp_path / "b" / "python3")
    cfg_py = _touch_exe(tmp_path / "c" / "python3")
    monkeypatch.setenv("TAVOTTO_MCP_PYTHON", mcp_py)
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", worker_py)
    cfg_dir = Path(os.environ["TAVOTTO_CONFIG_DIR"])
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"worker": {"python": cfg_py}}), encoding="utf-8"
    )

    shim = tmp_path / "bin" / "tavotto"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text(f"#!{sys.executable}\nprint(1)\n", encoding="utf-8")
    shim.chmod(0o755)

    cands = launcher.resolver_candidates({"cmd": [str(shim)]})
    sources = [s for _, s in cands]
    assert sources[:4] == ["mcp_env", "worker_env", "configured", "managed"]
    assert "discovered" in sources[4:]
    by_source = dict((s, p) for p, s in cands)
    assert by_source["mcp_env"] == mcp_py
    assert by_source["worker_env"] == worker_py
    assert by_source["configured"] == cfg_py
    assert by_source["managed"] == launcher.managed_python()


def test_resolve_takes_the_first_candidate_that_actually_imports(
    tmp_path, monkeypatch, no_path_pythons
):
    """存在但 import 不了的候选要被**验证淘汰**，不是「找到文件就算数」。"""
    bad = _touch_exe(tmp_path / "bad" / "python3")
    good = _touch_exe(tmp_path / "good" / "python3")
    monkeypatch.setenv("TAVOTTO_MCP_PYTHON", bad)
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", good)
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: p == good)

    out = launcher.resolve({"cmd": None})
    assert out["python"] == good and out["source"] == "worker_env"
    tried = {t["source"]: t for t in out["tried"]}
    assert tried["mcp_env"]["importable"] is False
    assert tried["worker_env"]["importable"] is True


def test_frozen_cli_is_never_offered_as_an_interpreter(tmp_path, monkeypatch, no_path_pythons):
    """桌面版的 frozen CLI（ELF/PE 头、无 shebang、旁边无 python）出不了候选。"""
    frozen = tmp_path / "sidecar" / "tavotto-cli"
    frozen.parent.mkdir(parents=True)
    frozen.write_bytes(b"\x7fELF\x02\x01\x01\x00")
    frozen.chmod(0o755)

    cands = launcher.resolver_candidates({"cmd": [str(frozen)]})
    assert str(frozen) not in [p for p, _ in cands]
    monkeypatch.setattr(
        launcher,
        "_importable",
        lambda p, **kw: pytest.fail("不存在的候选不该被探测") if not os.path.isfile(p) else False,
    )
    out = launcher.resolve({"cmd": [str(frozen)]})
    assert out["python"] is None


def test_managed_runtime_wins_over_discovered(tmp_path, monkeypatch, no_path_pythons):
    """`--provision` 建出来的自管 venv 排在「从 CLI 反推 / PATH」之前。"""
    managed = Path(launcher.managed_python())
    _touch_exe(managed)
    path_py = _touch_exe(tmp_path / "pathbin" / "python3")
    monkeypatch.setenv("PATH", str(Path(path_py).parent))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)

    out = launcher.resolve({"cmd": None})
    assert out["source"] == "managed"
    assert os.path.realpath(out["python"]) == os.path.realpath(str(managed))


def test_a_venv_symlink_to_the_current_interpreter_is_still_probed(
    tmp_path, monkeypatch, no_path_pythons
):
    """**2026-08-20 实测回归**：venv 的 `bin/python3` 是指向基础解释器的符号
    链接。按 realpath 判「就是当前解释器」会把刚 provision 好的自管环境
    跳过不探测——provision 刚报成功，server 转头就降级。身份必须按调用
    路径算：链接到同一个二进制的 venv 是另一个解释器。"""
    managed = Path(launcher.managed_python())
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.symlink_to(sys.executable)  # 与真实 venv 一模一样的形状
    probed = []

    def fake_importable(p, **kw):
        probed.append(p)
        return True

    monkeypatch.setattr(launcher, "_importable", fake_importable)
    out = launcher.resolve({"cmd": None})
    assert str(managed) in probed, "realpath 又把 venv 符号链接当成了当前解释器"
    assert out["source"] == "managed" and out["python"] == str(managed)


def test_explicit_override_that_fails_is_engine_unavailable(tmp_path):
    """用户显式指的解释器用不了 → `engine_unavailable`，指名道姓，
    绝不静默落回「桌面版 / 没装」那两格。"""
    bad = _touch_exe(tmp_path / "bad" / "python3")
    resolution = {
        "python": None,
        "source": None,
        "tried": [
            {"python": bad, "source": "mcp_env", "exists": True, "importable": False, "ms": 1}
        ],
    }
    code, hint = launcher.diagnose_resolved({"cmd": None, "desktop": None}, resolution)
    assert code == "engine_unavailable"
    assert "TAVOTTO_MCP_PYTHON" in hint and bad in hint


def test_diagnose_without_override_keeps_the_three_states():
    resolution = {"python": None, "source": None, "tried": []}
    code, _ = launcher.diagnose_resolved(
        {"cmd": ["/x/tavotto-cli"], "desktop": "/x/Tavotto"}, resolution
    )
    assert code == "desktop_only"
    code, _ = launcher.diagnose_resolved({"cmd": None, "desktop": "/x"}, resolution)
    assert code == "desktop_found_cli_missing"
    code, _ = launcher.diagnose_resolved({"cmd": None, "desktop": None}, resolution)
    assert code == "tavotto_missing"


def test_bridge_import_probe_matches_the_bridge():
    """**2026-08-20 实测回归**：PyPI 的 0.8.0 wheel 发在 telemetry 合并之前，
    `import tavotto.engine` 过了、bridge 一 import 就炸——resolver 交棒过去
    server 当场崩死。探测语句必须覆盖 bridge 真正 import 的整组模块，
    两侧对拍，改 bridge 的 import 必须同步 `_BRIDGE_IMPORT`。"""
    import ast

    src = (PLUGIN / "mcp" / "tavotto_mcp" / "bridge.py").read_text(encoding="utf-8")
    bridge_imports = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom) and node.module == "tavotto.engine":
            bridge_imports |= {a.name for a in node.names}
    probe = launcher._BRIDGE_IMPORT
    assert probe.startswith("from tavotto.engine import ")
    probed = {n.strip() for n in probe.removeprefix("from tavotto.engine import ").split(",")}
    assert bridge_imports, "bridge.py 里没找到 tavotto.engine 的 import？"
    assert bridge_imports <= probed, (
        f"bridge 需要但探测没验的模块: {sorted(bridge_imports - probed)}"
        "——放过它们的下场是交棒后崩死"
    )


# ------------------------------ 降级 server --------------------------------
def _degraded_roundtrip(*requests, code="desktop_only"):
    lines = "".join(json.dumps(r) + "\n" for r in requests)
    out = io.StringIO()
    launcher._degraded_server(
        code,
        launcher.DESKTOP_ONLY_HINT,
        {"python": None, "source": None, "tried": []},
        stdin=io.StringIO(lines),
        stdout=out,
    )
    return [json.loads(ln) for ln in out.getvalue().strip().splitlines()]


def test_degraded_initialize_is_version_zero():
    (res,) = _degraded_roundtrip(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        }
    )
    info = res["result"]["serverInfo"]
    assert info["version"] == "0"  # 健康的 server 报 tavotto 版本号
    assert "desktop_only" in res["result"]["instructions"]


def test_degraded_tools_list_only_offers_the_health_tool():
    """**不把不可用的工具伪装成可用**：六个正常工具不进 tools/list。"""
    (res,) = _degraded_roundtrip({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [t["name"] for t in res["result"]["tools"]]
    assert names == ["tavotto_health"]


def test_degraded_normal_tool_calls_are_structured_errors():
    (res,) = _degraded_roundtrip(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "tavotto_open_figure", "arguments": {"script_path": "/x/fig.py"}},
        }
    )
    result = res["result"]
    assert result["isError"] is True
    body = result["structuredContent"]
    assert body["ok"] is False and body["code"] == "desktop_only"
    assert body["canvas"]["available"] is False
    assert body["recovery"], "错误必须带恢复步骤"
    text = result["content"][0]["text"]
    assert "已打开" not in text and "已就绪" not in text
    # 降级 server 是同一形状的第二个消费点：code 只进 structuredContent
    assert body["code"] not in text
    assert all(step in text for step in body["recovery"])


def test_degraded_refresh_tool_is_a_structured_error_too():
    """(14) 旧会话里模型记住的 `tavotto_refresh_project`：降级 server 回结构化
    错误 + 恢复步骤，不是 method_not_found，也不伪装成刷新成功。"""
    assert "tavotto_refresh_project" in launcher.NORMAL_TOOLS
    (res,) = _degraded_roundtrip(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "tavotto_refresh_project", "arguments": {}},
        }
    )
    result = res["result"]
    assert result["isError"] is True
    body = result["structuredContent"]
    assert body["ok"] is False and body["code"] == "desktop_only" and body["recovery"]
    assert "已刷新" not in result["content"][0]["text"]


def test_degraded_normal_tool_names_mirror_the_real_server():
    """降级 server 那份名单是真 server 工具表的镜像：少一个，旧会话里模型对着那个
    名字调用就是 method_not_found 而不是「缺什么、怎么修」（#457 加第九个时补的门禁）。"""
    from tavotto_mcp import merged, server as real

    callable_names = set(real.HANDLERS) | set(merged.GROUPS)  # 合并后的名字 + 保留一个版本的旧名字
    assert set(launcher.NORMAL_TOOLS) == callable_names - {"tavotto_health"}


def test_degraded_health_tool_reports_the_gap_without_pretending():
    (res,) = _degraded_roundtrip(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "tavotto_health", "arguments": {}},
        }
    )
    result = res["result"]
    assert not result.get("isError")  # 体检本身成功，体检结论是不健康
    body = result["structuredContent"]
    assert body["engine"]["available"] is False
    assert body["canvas"]["available"] is False
    assert any("新开" in step for step in body["recovery"])


def test_degraded_server_declares_no_resources():
    """没有引擎就没有画布：声明资源 = 给 host 一个白框。"""
    (res,) = _degraded_roundtrip({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})
    assert res["result"]["resources"] == []


# ----------------------------- health / provision ---------------------------
def test_health_in_an_engine_environment(capsys):
    """本测试进程（.venv）import 得到 tavotto：health 报 engine 模式。"""
    report, rc = launcher.health()
    assert rc == 0 and report["ok"] is True and report["mode"] == "engine"
    assert report["engine_version"] not in (None, "0")
    assert any("新开一次会话" in n or "新开" in n for n in report["notes"])
    assert report["timings"]["health_ms"] < 5000, "体检要快，它是出图前的门槛"
    # 画布不再随仓库提交（ADR 0043）：体检报的 available 必须如实反映磁盘上有没有那份产物
    canvas = PLUGIN / "mcp" / "widget" / "canvas.html"
    assert report["widget"]["available"] is (canvas.is_file() and canvas.stat().st_size > 0)


def test_plugin_version_is_read_from_the_manifest():
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert launcher._plugin_version() == manifest["version"]


def _fake_probe(versions: dict, default=None):
    """`_probe_python` 的替身：按 argv[0]（或整条 argv 拼成的字符串）查版本。

    provision 的用例把 `subprocess.run` 整个换掉了，真探测拿到的是空 stdout——
    所以基础解释器的版本要在这里单独给；没列出来的候选按 `default`。
    """

    by_key = {launcher._interp_key(k.split(" ", 1)[0]): v for k, v in versions.items()}

    def probe(argv, **kw):
        # 路径按 `_interp_key` 比：Windows 上 `shutil.which("python3.13")` 回的是
        # `…\python3.13.EXE`（扩展名按 PATHEXT 里的拼法），与用例里写的 `.exe` 只差大小写
        version = by_key.get(launcher._interp_key(argv[0]), default)
        return {"python": argv[0], "version": version} if version else None

    return probe


def _exe_name(stem: str) -> str:
    """PATH 上能被 `shutil.which` 找到的文件名：Windows 只认 PATHEXT 里的扩展名。"""
    return f"{stem}.exe" if os.name == "nt" else stem


def _same_interp(a: str, b: str) -> bool:
    return launcher._interp_key(a) == launcher._interp_key(b)


@pytest.fixture()
def launcher_is_supported(monkeypatch):
    """当前解释器（也是 provision 的第一个候选）在支持区间内：老用例的默认前提。"""
    monkeypatch.setattr(launcher, "_probe_python", _fake_probe({}, default=(3, 13)))


def _ok_run(ran, create_managed=True):
    """`subprocess.run` 的替身：一律成功；venv 那一步顺手把自管解释器文件摆出来。"""

    def fake_run(argv, **kw):
        ran.append(list(argv))
        if argv[1:3] == ["-m", "venv"] and create_managed:
            Path(launcher.managed_python()).parent.mkdir(parents=True, exist_ok=True)
            Path(launcher.managed_python()).write_text("", encoding="utf-8")

        class R:
            returncode = 0
            stdout = stderr = ""

        return R()

    return fake_run


def test_provision_pins_the_plugin_version_and_verifies(
    tmp_path, monkeypatch, launcher_is_supported
):
    """默认装 `tavotto[worker]==<插件版本>`（钉版本可复现；`[worker]` 自带
    渲染栈——pip 形态发现不了桌面 App 的内置 runtime），装完必须验证过 import。"""
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision()
    assert rc == 0 and report["ok"] is True
    assert report["spec"] == f"tavotto[worker]=={launcher._plugin_version()}"
    pip_call = next(c for c in ran if "pip" in c)
    assert report["spec"] in pip_call
    # 只写自管目录，不碰任何全局环境
    assert report["python"].startswith(launcher.managed_runtime_dir())
    # 第一次建：目录还不在，不该带 --clear
    venv_call = next(c for c in ran if c[1:3] == ["-m", "venv"])
    assert venv_call[0] == sys.executable and "--clear" not in venv_call


def test_provision_keeps_the_pip_cache_beside_the_managed_runtime(
    tmp_path, monkeypatch, launcher_is_supported
):
    """#733：`--provision` 起的每个子进程（建 venv、pip install）都带 `PIP_CACHE_DIR` →
    `mcp-runtime/cache/pip`——不落到用户 pip 的默认位置（Windows 上是 `%LOCALAPPDATA%\\pip`）；
    其余环境原样继承（用户的 index-url / 代理由他的 pip 配置与环境变量决定）。判据的主语是真正交给
    子进程的 env。"""
    seen: list = []
    ok = _ok_run([])

    def fake_run(argv, **kw):
        seen.append((list(argv), kw.get("env")))
        return ok(argv, **kw)

    monkeypatch.setenv("PIP_INDEX_URL", "https://pypi.example.invalid/simple")
    monkeypatch.delenv("PIP_CACHE_DIR", raising=False)
    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision()
    assert rc == 0 and report["ok"] is True
    expected = os.path.join(launcher.managed_runtime_dir(), "cache", "pip")
    steps = {"venv" if argv[1:3] == ["-m", "venv"] else "pip": env for argv, env in seen}
    assert set(steps) == {"venv", "pip"}, seen
    for what, env in steps.items():
        assert env is not None and env["PIP_CACHE_DIR"] == expected, what
        assert env["PIP_INDEX_URL"] == "https://pypi.example.invalid/simple", what
    assert launcher.managed_cache_dir() == os.path.dirname(expected)


def test_provision_failure_is_structured(tmp_path, monkeypatch, launcher_is_supported):
    def fake_run(argv, **kw):
        class R:
            returncode = 1
            stdout = ""
            stderr = "no network"

        return R()

    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    report, rc = launcher.provision()
    assert rc == 1 and report["ok"] is False
    assert report["code"] == "provision_failed"


def test_provision_half_built_env_is_not_reported_as_success(monkeypatch, launcher_is_supported):
    """pip 说成了、import 却失败（半成品环境）——不许报 ok。"""
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: False)
    report, rc = launcher.provision()
    assert rc == 1 and report["ok"] is False


# ------------------------- provision 的基础解释器 ---------------------------
# 2026-09-20：macOS 用户在 Codex 里跑 `python3 …/server.py --provision`，`python3`
# 是 Xcode CLT 的 3.9.6；venv 继承了它，pip 对 `tavotto[worker]==0.15.0` 只说了一句
# "No matching distribution found"（3.9 自带的 pip 21 不打印被 Requires-Python 忽略
# 的版本），Codex 把它读成「0.15.0 还没发」。启动器允许在老 Python 上跑，但 venv
# 不能建在老 Python 上。
def test_provision_python_range_mirrors_the_engine():
    """插件 import 不到 tavotto，区间是 `engine/projectenv` 那两个常量的镜像——改一侧必须改另一侧。"""
    from tavotto.engine import projectenv

    assert launcher.PYTHON_MIN == projectenv.PYTHON_MIN
    assert launcher.PYTHON_MAX_EXCLUSIVE == projectenv.PYTHON_MAX_EXCLUSIVE


def test_provision_builds_the_venv_on_a_supported_python_not_the_launcher(
    tmp_path, monkeypatch, no_path_pythons
):
    """启动器是 3.9、PATH 上有 python3.13：venv 建在 3.13 上，pip 照常跑。

    夹具名按平台给（Windows 上 `shutil.which` 模拟 cmd.exe：没有 PATHEXT 扩展名的文件
    根本找不到——2026-09-20 Windows 腿就是这么红的，产品代码没错，错的是用例的夹具形状）。
    """
    newer = _touch_exe(no_path_pythons / _exe_name("python3.13"))
    monkeypatch.setattr(
        launcher, "_probe_python", _fake_probe({sys.executable: (3, 9), newer: (3, 13)})
    )
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision()
    assert rc == 0 and report["ok"] is True, report
    venv_call = next(c for c in ran if c[1:3] == ["-m", "venv"])
    assert _same_interp(venv_call[0], newer), "venv 必须建在区间内的那个解释器上"
    assert sys.executable not in {c[0] for c in ran}, "区间外的启动器不该被用来建 venv"
    base = next(s for s in report["steps"] if s["step"] == "base")
    assert _same_interp(base["python"], newer)
    assert [t["version"] for t in base["tried"]] == ["3.9", "3.13"], "试过的每一个都要带版本"
    assert report["python_version"] == "3.13"


def test_provision_names_every_unsupported_python_and_never_reaches_pip(
    tmp_path, monkeypatch, no_path_pythons
):
    """一个候选都不在区间内：`no_supported_python`，逐个说出版本，**不起 pip**。

    在区间外的解释器上跑 pip 得到的只有 "No matching distribution found"——那句话
    把用户（和替他读输出的模型）引向「包没发」，正是这次事故的形状。
    """
    monkeypatch.setattr(launcher, "_probe_python", _fake_probe({}, default=(3, 9)))
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    report, rc = launcher.provision()
    assert rc == 1 and report["ok"] is False
    assert report["code"] == "no_supported_python"
    assert not any("pip" in c for c in ran), "区间外的解释器上不许起 pip"
    assert not any(c[1:3] == ["-m", "venv"] for c in ran), "更不许先把 venv 建出来"
    assert report["tried"] and all(t["version"] == "3.9" for t in report["tried"])
    assert sys.executable in report["error"] and "3.9" in report["error"]
    assert launcher.python_range_text() in report["error"]
    assert any("--python" in step for step in report["recovery"])
    assert any("pipx" in step for step in report["recovery"])


def test_provision_rebuilds_a_venv_left_by_an_unsupported_python(
    tmp_path, monkeypatch, no_path_pythons
):
    """上一次在 3.9 上建出来的 venv 还在：重建（`--clear`），不在旧壳上重复撞墙。"""
    managed = Path(launcher.managed_python())
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        launcher,
        "_probe_python",
        _fake_probe({str(managed): (3, 9), sys.executable: (3, 13)}),
    )
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision()
    assert rc == 0 and report["ok"] is True, report
    venv_call = next(c for c in ran if c[1:3] == ["-m", "venv"])
    assert venv_call[0] == sys.executable and "--clear" in venv_call


def test_provision_keeps_a_venv_that_is_already_supported(tmp_path, monkeypatch, no_path_pythons):
    """已有的 venv 在区间内：不重建、不换解释器，直接 pip（幂等重跑 = 只升级）。"""
    managed = Path(launcher.managed_python())
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text("", encoding="utf-8")
    monkeypatch.setattr(launcher, "_probe_python", _fake_probe({str(managed): (3, 12)}))
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision()
    assert rc == 0 and report["ok"] is True, report
    assert not any(c[1:3] == ["-m", "venv"] for c in ran)
    assert not any(s["step"] == "base" for s in report["steps"])
    assert report["python_version"] == "3.12"


def test_provision_explicit_python_is_the_only_candidate(
    tmp_path, monkeypatch, no_path_pythons, capsys
):
    """`--python` 指错了要指名道姓地失败，不许悄悄换成别的（同 TAVOTTO_MCP_PYTHON 的纪律）。"""
    wrong = _touch_exe(no_path_pythons / "old-python3")
    monkeypatch.setattr(
        launcher, "_probe_python", _fake_probe({wrong: (3, 8), sys.executable: (3, 13)})
    )
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(sys, "argv", ["server.py", "--provision", "--python", wrong])
    rc = launcher.main()
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 1 and report["code"] == "no_supported_python"
    assert [t["python"] for t in report["tried"]] == [wrong], "显式指定时只认那一个"
    assert not ran


def test_provision_explicit_python_is_validated_even_when_a_good_venv_exists(
    tmp_path, monkeypatch, no_path_pythons
):
    """已有的 venv 在区间内 + `--python` 指错：仍然要失败，不许静默沿用旧环境报成功（#453 P2）。"""
    managed = Path(launcher.managed_python())
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text("", encoding="utf-8")
    monkeypatch.setattr(launcher, "_probe_python", _fake_probe({str(managed): (3, 12)}))
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    report, rc = launcher.provision(python_base=str(no_path_pythons / "missing-python"))
    assert rc == 1 and report["code"] == "no_supported_python"
    assert not ran, "指错了就什么都不该跑——尤其不该在旧 venv 上 pip"


def test_provision_explicit_python_rebuilds_an_existing_venv_on_it(
    tmp_path, monkeypatch, no_path_pythons
):
    """已有的 venv 在区间内 + `--python` 指了另一个合规解释器：换到它上面（`--clear`），不是沿用。"""
    managed = Path(launcher.managed_python())
    managed.parent.mkdir(parents=True, exist_ok=True)
    managed.write_text("", encoding="utf-8")
    chosen = _touch_exe(no_path_pythons / _exe_name("python3.13"))
    monkeypatch.setattr(
        launcher, "_probe_python", _fake_probe({str(managed): (3, 12), chosen: (3, 13)})
    )
    ran: list = []
    monkeypatch.setattr(launcher.subprocess, "run", _ok_run(ran))
    monkeypatch.setattr(launcher, "_importable", lambda p, **kw: True)
    report, rc = launcher.provision(python_base=chosen)
    assert rc == 0 and report["ok"] is True, report
    venv_call = next(c for c in ran if c[1:3] == ["-m", "venv"])
    assert venv_call[0] == chosen and "--clear" in venv_call
    assert report["python_version"] == "3.13"


def test_provision_pip_failure_on_a_supported_python_points_at_the_index(
    tmp_path, monkeypatch, launcher_is_supported
):
    """基础解释器验过在区间内、pip 仍失败：话术指向索引 / 镜像 / 离线，而不是让人怀疑版本。"""

    def fake_run(argv, **kw):
        if argv[1:3] == ["-m", "venv"]:
            Path(launcher.managed_python()).parent.mkdir(parents=True, exist_ok=True)
            Path(launcher.managed_python()).write_text("", encoding="utf-8")

        class R:
            returncode = 0 if argv[1:3] == ["-m", "venv"] else 1
            stdout = ""
            stderr = "ERROR: No matching distribution found for tavotto[worker]==0.15.0"

        return R()

    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    report, rc = launcher.provision()
    assert rc == 1 and report["code"] == "provision_failed"
    assert "3.13" in report["error"] and "镜像" in report["error"]
    assert "PIP_INDEX_URL" in report["error"]


def test_degraded_health_reports_what_provision_would_build_on(tmp_path, monkeypatch):
    """降级体检里要有一行「启动器是 3.9、机器上有没有 3.10+」：读体检的人不必等 pip 报错再猜。"""
    monkeypatch.setattr(launcher, "_current_engine_ok", lambda: False)
    monkeypatch.setattr(
        launcher, "resolve", lambda found: {"python": None, "source": None, "tried": []}
    )
    tried = [{"python": sys.executable, "version": "3.9", "supported": False}]
    monkeypatch.setattr(launcher, "find_venv_base", lambda explicit=None: (None, tried))
    report, rc = launcher.health()
    assert rc == 3 and report["mode"] == "degraded"
    assert report["provision"]["launcher_python"] == sys.executable
    assert report["provision"]["launcher_version"] == f"{sys.version_info[0]}.{sys.version_info[1]}"
    assert report["provision"]["base"] is None
    assert report["provision"]["tried"] == tried
    assert any("no_supported_python" in n for n in report["notes"])


# ------------------------- 自管环境落后于插件（#487） -------------------------
def _stale_resolution(tmp_path) -> dict:
    """自管 venv 的解释器在、却 import 不过——插件升级后环境还是上一版引擎的形状。"""
    managed = _touch_exe(Path(launcher.managed_python()))
    return {
        "python": None,
        "source": None,
        "tried": [
            {"python": managed, "source": "managed", "exists": True, "importable": False, "ms": 1}
        ],
    }


class _FakePopen:
    calls: "list[dict]" = []

    def __init__(self, argv, **kwargs):
        _FakePopen.calls.append({"argv": argv, **kwargs})


@pytest.fixture()
def fake_popen(monkeypatch):
    _FakePopen.calls = []
    monkeypatch.setattr(launcher.subprocess, "Popen", _FakePopen)
    monkeypatch.delenv(launcher.NO_AUTO_PROVISION_ENV, raising=False)
    return _FakePopen.calls


def test_a_managed_env_that_exists_but_does_not_import_is_its_own_code(tmp_path):
    """#487：它不是「没装」也不是「桌面版」——那两格的恢复步骤会让用户去装 pipx 或桌面版，
    而他缺的只是把**已有的**自管环境重装到插件的版本。"""
    code, hint = launcher.diagnose_resolved(
        {"cmd": None, "desktop": None}, _stale_resolution(tmp_path)
    )
    assert code == "managed_runtime_stale"
    assert "--provision" in hint
    steps = launcher._recovery_steps(code)
    assert any("--provision" in s for s in steps) and any("新开" in s for s in steps)
    assert not any("pipx install" in s for s in steps), "旧了不是没装：不许把人支去另装一份"


def test_a_missing_managed_env_is_not_called_stale(tmp_path):
    """自管环境根本不存在时不是「旧了」：仍走原来的三/四态。"""
    resolution = {
        "python": None,
        "source": None,
        "tried": [
            {
                "python": launcher.managed_python(),
                "source": "managed",
                "exists": False,
                "importable": False,
                "ms": 0,
            }
        ],
    }
    code, _ = launcher.diagnose_resolved({"cmd": None, "desktop": None}, resolution)
    assert code == "tavotto_missing"


def test_an_explicit_override_still_wins_over_a_stale_managed_env(tmp_path):
    """用户显式指的解释器坏了，要先指名道姓报它——不能被「自管环境旧了」盖住。"""
    resolution = _stale_resolution(tmp_path)
    bad = _touch_exe(tmp_path / "bad" / "python3")
    resolution["tried"].insert(
        0, {"python": bad, "source": "mcp_env", "exists": True, "importable": False, "ms": 1}
    )
    code, _ = launcher.diagnose_resolved({"cmd": None, "desktop": None}, resolution)
    assert code == "engine_unavailable"


def test_background_provision_can_be_switched_off(tmp_path, fake_popen, monkeypatch):
    monkeypatch.setenv(launcher.NO_AUTO_PROVISION_ENV, "1")
    out = launcher.kick_background_provision()
    assert out["started"] is False and out["reason"] == "disabled"
    assert fake_popen == []


def _run_main_degraded(monkeypatch, resolution, stdin_lines) -> "list[dict]":
    monkeypatch.setattr(launcher, "_current_engine_ok", lambda: False)
    monkeypatch.setattr(launcher, "resolve", lambda found: resolution)
    monkeypatch.setattr(
        launcher._plugin_locator(), "find_tavotto", lambda: {"cmd": None, "desktop": None}
    )
    monkeypatch.delenv(launcher._EXECED_ENV, raising=False)
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in stdin_lines))
    )
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    launcher.main()
    return [json.loads(ln) for ln in out.getvalue().strip().splitlines()]


def test_startup_with_a_stale_managed_env_kicks_the_upgrade_and_says_so(
    tmp_path, fake_popen, monkeypatch
):
    """端到端（启动器 main）：自管环境旧了 → 本次会话降级、**后台已起重装**、并对用户
    说「新开会话」——而不是 #487 里 Codex 那句「当前会话未提供 tavotto_open_figure」。"""
    resolution = _stale_resolution(tmp_path)
    (res,) = _run_main_degraded(
        monkeypatch,
        resolution,
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "tavotto_open_figure", "arguments": {}},
            }
        ],
    )
    body = res["result"]["structuredContent"]
    assert body["code"] == "managed_runtime_stale"
    assert body["auto_provision"]["started"] is True
    assert "已在后台" in body["error"] and "新开" in body["error"]
    assert len(fake_popen) == 1


def test_background_provision_spawns_detached_and_skips_while_a_provision_holds_the_lock(
    tmp_path, fake_popen
):
    """主语是**起了几个 pip**：一次 `--provision` 正持有重装锁时不再起第二个；进程要脱离
    本 server（host 关掉 server 不连带杀掉装了一半的 pip），命令就是本文件的 `--provision`。"""
    held = launcher._acquire_provision_lock()
    assert held is not None
    try:
        busy = launcher.kick_background_provision()
        assert busy["started"] is False and busy["reason"] == "already_running"
        assert fake_popen == []
    finally:
        launcher._release_provision_lock(held)

    first = launcher.kick_background_provision()
    assert first["started"] is True
    assert len(fake_popen) == 1
    call = fake_popen[0]
    assert call["argv"][1:] == [os.path.abspath(launcher.__file__), "--provision"]
    if os.name == "nt":
        assert call["creationflags"] & launcher.CREATE_NO_WINDOW
    else:
        assert call["start_new_session"] is True
    assert launcher._EXECED_ENV not in call["env"], "交棒标记传下去会让 --provision 以外的路径走偏"
    fd = launcher._acquire_provision_lock()
    assert fd is not None, "探锁之后锁没放"
    launcher._release_provision_lock(fd)


def test_only_one_of_several_concurrent_provisions_may_hold_the_lock(tmp_path):
    """真正的互斥在改环境的那一方：几个会话同时起、各起一个 `--provision` 时，
    同一时刻只有一个拿得到锁（#548 评审 P2）。"""
    import threading

    gate = threading.Barrier(8)
    got = []

    def worker():
        gate.wait()
        got.append(launcher._acquire_provision_lock())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    holders = [fd for fd in got if fd is not None]
    try:
        assert len(holders) == 1, got
    finally:
        for fd in holders:
            launcher._release_provision_lock(fd)


def test_a_dead_holder_never_leaves_a_stale_lock(tmp_path):
    """持锁的进程被杀（崩溃、断电前的强退）：内核随进程释放锁，下一次立刻拿得到——
    不存在要等过期、要接管的「死锁文件」。这里用真子进程持锁，然后 kill 掉它。"""
    import subprocess as sp

    code = (
        "import importlib.util, sys, time\n"
        f"spec = importlib.util.spec_from_file_location('launcher', {launcher.__file__!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "fd = m._acquire_provision_lock()\n"
        "print('held' if fd is not None else 'busy', flush=True)\n"
        "time.sleep(60)\n"
    )
    child = sp.Popen(
        [sys.executable, "-c", code], stdout=sp.PIPE, encoding="utf-8", env=dict(os.environ)
    )
    try:
        assert child.stdout.readline().strip() == "held"
        assert launcher._acquire_provision_lock() is None, "子进程持锁时本进程也拿到了锁"
    finally:
        child.kill()
        child.wait()
    # Windows 文档：进程终止后由系统解锁，「时间取决于可用资源」——给几秒，不是等过期
    import time

    deadline = time.monotonic() + 5
    fd = launcher._acquire_provision_lock()
    while fd is None and time.monotonic() < deadline:
        time.sleep(0.1)
        fd = launcher._acquire_provision_lock()
    assert fd is not None, "持锁进程死后锁没有随之释放"
    launcher._release_provision_lock(fd)


def _run_provision_main(monkeypatch, provision):
    monkeypatch.setattr(launcher, "provision", provision)
    monkeypatch.setattr(sys, "argv", ["server.py", "--provision"])
    return launcher.main()


def test_a_manual_provision_waits_its_turn_instead_of_mutating_alongside(
    tmp_path, monkeypatch, capsys
):
    """#548 评审 P2：手动 `--provision` / `tavotto codex install` 与后台那次同时跑会各自
    `venv --clear` + pip 同一个环境。拿不到锁就**不动环境**，并明确说在等谁。"""
    ran = []
    held = launcher._acquire_provision_lock()
    try:
        rc = _run_provision_main(monkeypatch, lambda spec, python_base=None: ran.append(1))
    finally:
        launcher._release_provision_lock(held)
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc != 0 and report["code"] == "provision_in_progress"
    assert ran == [], "别人持锁时仍改了环境"


def test_a_provision_releases_the_lock_whatever_happens(tmp_path, monkeypatch, capsys):
    """成功、失败、抛异常都放锁——否则下一次修复被自己挡住。"""

    def boom(spec, python_base=None):
        raise RuntimeError("pip exploded")

    with pytest.raises(RuntimeError):
        _run_provision_main(monkeypatch, boom)
    fd = launcher._acquire_provision_lock()
    assert fd is not None, "抛异常后锁没放"
    launcher._release_provision_lock(fd)

    assert _run_provision_main(monkeypatch, lambda spec, python_base=None: ({"ok": True}, 0)) == 0
    fd = launcher._acquire_provision_lock()
    assert fd is not None, "成功后锁没放"
    launcher._release_provision_lock(fd)


def test_the_lock_is_not_left_behind_when_no_descriptor_can_be_opened(
    tmp_path, fake_popen, monkeypatch
):
    """#548 评审 P2：日志打不开往往是进程级 EMFILE——此刻什么都 open 不了。探锁已经
    放掉，没起子进程也不会留下任何挡路的东西：下一次照常起。"""
    import errno

    def no_fds(*_a, **_kw):
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(launcher, "open", no_fds, raising=False)
    out = launcher.kick_background_provision()
    assert out["started"] is False and out["reason"].startswith("cannot_write")
    monkeypatch.delattr(launcher, "open")
    assert launcher.kick_background_provision()["started"] is True


@pytest.mark.skipif(os.name == "nt", reason="模拟的是 POSIX flock 的错误码")
def test_a_broken_lock_subsystem_is_not_mistaken_for_a_running_provision(
    tmp_path, fake_popen, monkeypatch, capsys
):
    """#548 评审 P2：ENOLCK / EIO / 文件系统不支持锁，不是「别人在装」——报成
    provision_in_progress 会让人永远等一个不存在的持有者。只有 EWOULDBLOCK 才算被占用。"""
    import errno
    import fcntl

    def broken(fd, op):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(fcntl, "flock", broken)
    with pytest.raises(OSError):
        launcher._acquire_provision_lock()
    out = launcher.kick_background_provision()
    assert out["started"] is False and out["reason"].startswith("lock_failed"), out

    ran = []
    rc = _run_provision_main(monkeypatch, lambda spec, python_base=None: ran.append(1))
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc != 0 and report["code"] == "provision_lock_failed", report
    assert ran == []


def test_no_rebuild_is_started_from_inside_the_venv_it_must_clear(
    tmp_path, fake_popen, monkeypatch
):
    """#548 评审 P2：本 server 跑在自管 venv 的 python.exe 上、且它的版本在区间外时，
    --provision 要 `venv --clear` 重建——Windows 删不掉正在跑的 python.exe，每次启动都
    白失败一遍。不起，说清楚；区间内（只需 pip 升级、不重建）照常起。"""
    monkeypatch.setattr(launcher, "_running_executable_is_locked", lambda: True)
    monkeypatch.setattr(launcher.sys, "executable", launcher.managed_python())
    in_range = (launcher.PYTHON_MIN, launcher.PYTHON_MAX_EXCLUSIVE)
    monkeypatch.setattr(launcher, "PYTHON_MIN", (3, 99))
    monkeypatch.setattr(launcher, "PYTHON_MAX_EXCLUSIVE", (3, 100))
    out = launcher.kick_background_provision()
    assert out["started"] is False and out["reason"] == "venv_in_use", out
    assert fake_popen == []

    monkeypatch.setattr(launcher, "PYTHON_MIN", in_range[0])
    monkeypatch.setattr(launcher, "PYTHON_MAX_EXCLUSIVE", in_range[1])
    assert launcher.kick_background_provision()["started"] is True


@pytest.mark.skipif(os.name == "nt", reason="模拟的是 POSIX flock 的错误码")
@pytest.mark.parametrize("name", ["EAGAIN", "EWOULDBLOCK", "EACCES"])
def test_every_documented_contention_errno_means_someone_holds_the_lock(
    tmp_path, monkeypatch, name
):
    """#548 评审 P2：flock 报「被占用」可以是 EAGAIN / EWOULDBLOCK，也可以是 EACCES
    （PermissionError 而不是 BlockingIOError）——都要判成「有人在装」，不是锁坏了。"""
    import errno
    import fcntl

    code = getattr(errno, name)

    def busy(fd, op):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(fcntl, "flock", busy)
    assert launcher._acquire_provision_lock() is None


#: Win32 的 DETACHED_PROCESS（非 Windows 的 subprocess 里没有这个名字）
_DETACHED_PROCESS = 0x00000008


def test_background_provision_on_windows_uses_no_window_flag(tmp_path, fake_popen, monkeypatch):
    """主语是传给 Popen 的 creationflags：用 CREATE_NO_WINDOW，不与 DETACHED_PROCESS 混用。
    这里只判 kwargs；Win11 + Codex 的弹窗与 0x800700e8 是否消失仍需真机验证。"""
    monkeypatch.setattr(launcher, "_IS_WINDOWS", True)
    monkeypatch.setattr(launcher, "CREATE_NO_WINDOW", 0x08000000)
    assert launcher.kick_background_provision()["started"] is True
    (call,) = fake_popen
    flags = call["creationflags"]
    assert flags & 0x08000000, f"后台重装没带 CREATE_NO_WINDOW：{flags:#x}"
    assert not flags & _DETACHED_PROCESS, f"后台重装仍是 DETACHED_PROCESS：{flags:#x}"
    assert "start_new_session" not in call


def test_background_provision_backs_off_after_a_kick(tmp_path, fake_popen, monkeypatch):
    """Popen 返回后记下这次启动，退避期内不再起；不覆盖 Popen 自己抛 OSError 的情况。
    过了退避期照常再试；手动 `--provision` 成功清掉记号，下一次不必等。"""
    assert launcher.kick_background_provision()["started"] is True
    again = launcher.kick_background_provision()
    assert again["started"] is False and again["reason"] == "backoff", again
    assert len(fake_popen) == 1

    marker = launcher._provision_kicked_path()
    old = os.path.getmtime(marker) - launcher.AUTO_PROVISION_BACKOFF_SEC - 1
    os.utime(marker, (old, old))
    assert launcher.kick_background_provision()["started"] is True
    assert len(fake_popen) == 2

    rc = _run_provision_main(monkeypatch, lambda spec, python_base=None: ({"ok": True}, 0))
    assert rc == 0
    assert not os.path.exists(marker), "手动重装成功后退避记号还在"
    assert launcher.kick_background_provision()["started"] is True


def test_startup_inside_the_backoff_says_where_the_log_is(tmp_path, fake_popen, monkeypatch):
    """退避期内的降级话术：不说「已在后台」（没起），指出日志与手动那条。"""
    assert launcher.kick_background_provision()["started"] is True
    (res,) = _run_main_degraded(
        monkeypatch,
        _stale_resolution(tmp_path),
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "tavotto_open_figure", "arguments": {}},
            }
        ],
    )
    body = res["result"]["structuredContent"]
    assert body["auto_provision"]["reason"] == "backoff"
    assert "provision.log" in body["error"] and "--provision" in body["error"]
    assert "已在后台" not in body["error"]
    assert len(fake_popen) == 1


def _plugin_spawn_calls() -> "list[tuple[int, str, dict]]":
    """`codex-plugin/mcp/server.py` 里每个 subprocess 调用：(行号, 函数名, 关键字值的 AST)。"""
    import ast

    tree = ast.parse((PLUGIN / "mcp" / "server.py").read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
            and node.func.attr in ("run", "Popen", "call", "check_output", "check_call")
        ):
            out.append(
                (node.lineno, node.func.attr, {kw.arg: ast.dump(kw.value) for kw in node.keywords})
            )
    return out


def test_every_plugin_probe_spawn_is_windowless():
    """主语是直接 spawn 的参数绑定：flags 用插件常量，stdin 用 DEVNULL；只出现关键字不够。
    这不是 Windows 窗口实测。Windows 交棒的 call 保留 stdio 继承；后台 Popen 的 kwargs
    由上面的行为用例判。新增其他间接传参要补行为用例，不能靠 **kwargs 自动豁免。"""
    import ast

    calls = _plugin_spawn_calls()
    assert len(calls) >= 8, f"只扫到 {calls}，AST 匹配可能失效"
    expected = {
        "creationflags": ast.dump(ast.parse("CREATE_NO_WINDOW", mode="eval").body),
        "stdin": ast.dump(ast.parse("subprocess.DEVNULL", mode="eval").body),
    }
    for line, fn, kws in calls:
        if fn in ("call", "Popen"):
            continue
        assert None not in kws, f"新增的间接 spawn 参数需要行为看护：{line} {fn}"
        for name, value in expected.items():
            assert kws.get(name) == value, f"spawn 参数绑定不符：{line} {fn} {name}={kws.get(name)}"
    assert [fn for _l, fn, _k in calls if fn == "Popen"] == ["Popen"], "后台之外又多了 Popen"
    assert [fn for _l, fn, _k in calls if fn == "call"] == ["call"], "交棒之外又多了 call"


def test_the_auto_provision_switch_reaches_the_server_under_codex():
    """Codex 起 MCP server 前清空环境，只放默认那几个和 `env_vars` 点了名的。开关不在里面，
    用户设了 `TAVOTTO_MCP_NO_AUTO_PROVISION=1` 也到不了 server——文档里那个开关就是死的。"""
    entry = json.loads((PLUGIN / "codex.mcp.json").read_text(encoding="utf-8"))["mcpServers"][
        "tavotto"
    ]
    assert launcher.NO_AUTO_PROVISION_ENV in entry["env_vars"]


def _fake_cli(tmp_path: Path, *, supports_mcp: bool) -> list[str]:
    """一个「桌面版 tavotto-cli」：新版认 `mcp --help`（stderr 报用法、退出 0），老版不认（落进主入口、退出 2）。"""
    script = tmp_path / ("new_cli.py" if supports_mcp else "old_cli.py")
    body = (
        "import sys\n"
        "if sys.argv[1:] == ['mcp', '--help']:\n"
        "    sys.stderr.write('用法：tavotto mcp   （stdio MCP 服务）\\n'); sys.exit(0)\n"
        if supports_mcp
        else "import sys\nsys.stderr.write('usage: Tavotto [-h]\\nunrecognized arguments: mcp\\n'); sys.exit(2)\n"
    )
    script.write_text(body, encoding="utf-8")
    return [sys.executable, str(script)]


def test_desktop_only_hands_off_to_a_desktop_cli_that_serves_mcp(tmp_path):
    """只装桌面版（「接入 AI 编辑器」）：新版桌面 CLI 自带 `mcp` 就交给它，不再降级成只有 health 的 server。"""
    cmd = _fake_cli(tmp_path, supports_mcp=True)
    assert launcher.desktop_mcp_command({"cmd": cmd}) == [*cmd, "mcp"]


def test_an_older_desktop_cli_without_mcp_still_degrades(tmp_path):
    assert launcher.desktop_mcp_command({"cmd": _fake_cli(tmp_path, supports_mcp=False)}) is None
    assert launcher.desktop_mcp_command({"cmd": None}) is None


def test_health_is_ok_when_only_the_desktop_app_is_there_and_it_serves_mcp(tmp_path, monkeypatch):
    """`tavotto codex install` 读的就是这份体检：桌面版自带 `mcp` 时必须说健康，否则它会去 --provision、联网装引擎。"""
    cmd = _fake_cli(tmp_path, supports_mcp=True)
    monkeypatch.setattr(launcher, "_current_engine_ok", lambda: False)
    monkeypatch.setattr(
        launcher, "resolve", lambda found: {"python": None, "source": None, "tried": []}
    )
    monkeypatch.setattr(
        launcher,
        "diagnosis_resolved",
        lambda found, res: {"code": "desktop_only", "hint": "h", "engine": None},
    )
    loc = launcher._plugin_locator()
    monkeypatch.setattr(
        loc, "find_tavotto", lambda *a, **k: {"cmd": cmd, "desktop": "x", "source": "desktop"}
    )
    report, rc = launcher.health()
    assert rc == 0 and report["ok"] is True and report["mode"] == "desktop_cli"
    assert report["cli"] == cmd[0]


def test_hand_off_to_the_desktop_cli_points_it_at_the_plugins_canvas(tmp_path, monkeypatch):
    """桌面版的冻结 CLI 不带 `widget/canvas.html`（发版时随插件构建）：交棒时把插件里那一份指给它，画布不丢。"""
    from tavotto_mcp import widget

    assert launcher.WIDGET_ENV == widget.WIDGET_ENV
    assert Path(launcher.PLUGIN_WIDGET).parent.parent == Path(launcher.HERE)
    page = tmp_path / "canvas.html"
    page.write_text("<html></html>", encoding="utf-8")
    seen: list = []
    monkeypatch.setattr(launcher, "PLUGIN_WIDGET", str(page))
    monkeypatch.setattr(
        launcher, "_exec_or_call", lambda args: seen.append(os.environ.get(widget.WIDGET_ENV)) or 0
    )
    # 先 setenv 再 delenv：变量原本不存在时 `delenv(raising=False)` 什么都不记，
    # `_hand_off_cmd` 直接写进 os.environ 的值会在收尾时被「还原」回来、漏给后面的用例
    # （release 档 lab 装的真 wheel 带画布，test_mcp_stdio 读到的就成了这里的占位页）
    monkeypatch.setenv(widget.WIDGET_ENV, "")
    monkeypatch.delenv(widget.WIDGET_ENV)
    assert launcher._hand_off_cmd(["tavotto-cli", "mcp"]) == 0
    assert seen == [str(page)]
    # 用户自己指了别处：不覆盖
    monkeypatch.setenv(widget.WIDGET_ENV, "mine.html")
    launcher._hand_off_cmd(["tavotto-cli", "mcp"])
    assert seen[-1] == "mine.html"
    # 插件里没有这个文件（源码态没构建）：什么都不设，服务端照常报缺
    monkeypatch.delenv(widget.WIDGET_ENV)
    monkeypatch.setattr(launcher, "PLUGIN_WIDGET", str(tmp_path / "absent.html"))
    launcher._hand_off_cmd(["tavotto-cli", "mcp"])
    assert seen[-1] is None


# ---- #2883：PATH 上遗留的旧引擎不许压过同机更新的桌面版 ----


def _stale_engine_main(monkeypatch, *, source, desktop_cmd, handed: list, argv=None):
    """让 `main()` 走到「resolve 选中了一个引擎」那一步，记录它交棒给了谁。"""
    monkeypatch.setattr(launcher.sys, "argv", ["server.py", *(argv or [])])
    monkeypatch.setattr(launcher, "_current_engine_ok", lambda: False)
    # 先 setenv 再 delenv：交棒前 `main()` 会写 _EXECED_ENV，不先登记就漏给后面起子进程的用例
    monkeypatch.setenv(launcher._EXECED_ENV, "")
    monkeypatch.delenv(launcher._EXECED_ENV)
    monkeypatch.setattr(launcher._plugin_locator(), "find_tavotto", lambda *a, **k: {"cmd": None})
    monkeypatch.setattr(
        launcher,
        "resolve",
        lambda found: {"python": "/old/pipx/python", "source": source, "tried": []},
    )
    monkeypatch.setattr(launcher, "_plugin_version", lambda: "1.0.0")
    monkeypatch.setattr(launcher, "_dist_version", lambda python: "0.18.0")
    monkeypatch.setattr(launcher, "newer_desktop_mcp_command", lambda have: desktop_cmd)
    monkeypatch.setattr(launcher, "_hand_off", lambda py, argv: handed.append(("engine", py)) or 0)
    monkeypatch.setattr(launcher, "_hand_off_cmd", lambda cmd: handed.append(("desktop", cmd)) or 0)


def test_handing_off_to_the_desktop_cli_forwards_launcher_arguments(monkeypatch):
    """`server.py --self-check` 交棒给桌面版时参数不能丢，否则冒烟检查会卡在等 MCP 输入。"""
    handed: list = []
    _stale_engine_main(
        monkeypatch,
        source="discovered",
        desktop_cmd=["/App/tavotto-cli", "mcp"],
        handed=handed,
        argv=["--self-check"],
    )
    assert launcher.main() == 0
    assert handed == [("desktop", ["/App/tavotto-cli", "mcp", "--self-check"])]


def test_a_stale_discovered_engine_yields_to_the_newer_desktop_cli(monkeypatch):
    """复现 #2883：PATH 上的 pipx 0.18.0 被选中，插件 1.0.0 的 `tavotto_share_review` 等工具被悄悄丢掉。"""
    handed: list = []
    _stale_engine_main(
        monkeypatch, source="discovered", desktop_cmd=["/App/tavotto-cli", "mcp"], handed=handed
    )
    assert launcher.main() == 0
    assert handed == [("desktop", ["/App/tavotto-cli", "mcp"])]


def test_a_stale_engine_stays_when_no_newer_desktop_is_there(monkeypatch):
    handed: list = []
    _stale_engine_main(monkeypatch, source="discovered", desktop_cmd=None, handed=handed)
    launcher.main()
    assert handed == [("engine", "/old/pipx/python")]


@pytest.mark.parametrize("source", ["mcp_env", "worker_env", "configured", "managed"])
def test_an_engine_the_user_pointed_at_is_never_swapped(monkeypatch, source):
    handed: list = []
    _stale_engine_main(
        monkeypatch, source=source, desktop_cmd=["/App/tavotto-cli", "mcp"], handed=handed
    )
    launcher.main()
    assert handed == [("engine", "/old/pipx/python")]


def test_engine_behind_plugin_needs_both_versions(monkeypatch):
    monkeypatch.setattr(launcher, "_plugin_version", lambda: "1.0.0")
    monkeypatch.setattr(launcher, "_dist_version", lambda python: "0.18.0")
    assert launcher.engine_behind_plugin("p") == ("0.18.0", "1.0.0")
    monkeypatch.setattr(launcher, "_dist_version", lambda python: "1.0.0")
    assert launcher.engine_behind_plugin("p") is None
    monkeypatch.setattr(launcher, "_dist_version", lambda python: "10.0.0")  # 不按字符串比
    assert launcher.engine_behind_plugin("p") is None
    monkeypatch.setattr(launcher, "_dist_version", lambda python: None)
    assert launcher.engine_behind_plugin("p") is None


def test_newer_desktop_cli_must_be_newer_and_serve_mcp(tmp_path, monkeypatch):
    new = _fake_cli(tmp_path, supports_mcp=True)
    old = _fake_cli(tmp_path, supports_mcp=False)
    monkeypatch.setattr(launcher, "desktop_cli_candidates", lambda: [old[1], new[1]])
    # 假 CLI 是 `python script`：按路径取版本、按整条命令判 mcp，这里只验选择逻辑
    monkeypatch.setattr(launcher, "_tavotto_cli_version", lambda cmd: "1.0.0")
    monkeypatch.setattr(
        launcher,
        "desktop_mcp_command",
        lambda found: [*found["cmd"], "mcp"] if found["cmd"] == [new[1]] else None,
    )
    assert launcher.newer_desktop_mcp_command("0.18.0") == [new[1], "mcp"]
    assert launcher.newer_desktop_mcp_command("1.0.0") is None  # 同版不换
