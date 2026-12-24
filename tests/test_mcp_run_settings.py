"""运行设置三件套（ADR 0221 修订 §十三-6）：`tavotto_run_settings_plan / apply / undo`。

盯的是：plan 只读；apply 写进与界面 / 修复工具同一份设置（`runconfig` 默认配置 + `runenv`），
引擎自己的读取函数读得到；出方案之后设置变了就拒绝；危险变量名在 plan 就拒；敏感运行参数不碰；undo 恢复写入前的值。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import runconfig, runenv  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions, project  # noqa: E402, F401


@pytest.fixture(autouse=True)
def _isolate(project, monkeypatch):
    # argv 路径范围检查要能静态确认响应文件前缀：脚本里有一个普通的 argparse
    (project / "fig1.py").write_text(
        "import argparse\n\n\ndef main():\n    ap = argparse.ArgumentParser()\n"
        '    ap.add_argument("--n", type=int, default=1)\n'
        '    ap.add_argument("--old")\n'
        '    ap.add_argument("--new")\n'
        '    ap.add_argument("--x")\n'
        '    ap.add_argument("--token")\n'
        '    ap.add_argument("--t")\n'
        "    ap.parse_args()\n",
        encoding="utf-8",
    )
    bridge._RUN_PLANS.clear()
    bridge._RUN_UNDO.clear()
    runenv.write(str(project), None)
    root = str(project.resolve())
    runconfig.set_default(root, "fig1.py", None)
    yield
    runenv.write(root, None)
    runconfig.set_default(root, "fig1.py", None)


def _plan(project, **kw):
    args = {"project_path": str(project), "script": "fig1.py", **kw}
    return _call("tavotto_run_settings_plan", args)


def _apply(project, digest):
    return _call(
        "tavotto_run_settings_apply", {"project_path": str(project), "echo_digest": digest}
    )


def _code(res):
    assert res.get("isError") is True
    return _body(res)["code"]


def _root(project):
    return str(project.resolve())


def test_tools_listed_with_schemas():
    tools = {t["name"]: t for t in server._inner_tools()}
    for name in (
        "tavotto_run_settings_plan",
        "tavotto_run_settings_apply",
        "tavotto_run_settings_undo",
    ):
        assert tools[name]["inputSchema"]["type"] == "object"
        assert len(tools[name]["description"]) < 400
    assert tools["tavotto_run_settings_plan"]["inputSchema"]["required"] == [
        "project_path",
        "script",
    ]
    assert (
        "tavotto_run_settings"
        in tools["tavotto_open_figure"]["inputSchema"]["properties"]["argv"]["description"]
    )


def test_plan_compares_and_writes_nothing(project):
    res = _plan(project, argv=["--n", "3"], env_set={"MY_FLAG": "1"})
    body = _body(res)
    assert body["changed"] is True and body["echo_digest"]
    assert body["changes"]["argv"] == {"current": [], "proposed": ["--n", "3"]}
    assert body["changes"]["env_set"]["proposed"] == {"MY_FLAG": "1"}
    assert runconfig.default_config(_root(project), "fig1.py") is None
    assert runenv.for_project(_root(project))["set"] == {}


def test_apply_is_visible_to_the_readers_the_worker_uses(project):
    digest = _body(_plan(project, argv=["--n", "3"], env_set={"MY_FLAG": "1"}))["echo_digest"]
    out = _body(_apply(project, digest))
    assert out["ok"] and out["undo_token"] and set(out["applied"]) == {"argv", "env"}
    sel = runconfig.default_selection(_root(project), "fig1.py")
    assert sel is not None and tuple(sel.argv) == ("--n", "3")
    assert runenv.for_project(_root(project))["set"] == {"MY_FLAG": "1"}
    again = _plan(project, argv=["--n", "3"], env_set={"MY_FLAG": "1"})
    assert _body(again)["changed"] is False


def test_apply_refused_when_settings_changed_after_plan(project):
    digest = _body(_plan(project, argv=["--n", "3"]))["echo_digest"]
    runenv.write(_root(project), {"set": {"OTHER": "x"}, "path_prepend": [], "dll_dirs": []})
    res = _apply(project, digest)
    assert _code(res) == "run_settings_changed"
    assert runconfig.default_config(_root(project), "fig1.py") is None


def test_apply_with_unknown_digest(project):
    assert _code(_apply(project, "0" * 32)) == "run_settings_plan_unknown"


@pytest.mark.parametrize("name", ["PYTHONHOME", "LD_PRELOAD", "PATH", "OPENAI_API_KEY"])
def test_dangerous_env_names_refused_at_plan(project, name):
    res = _plan(project, env_set={name: "x"})
    assert _code(res).startswith("run_env_")
    assert not bridge._RUN_PLANS


def test_sensitive_run_arguments_refused(project):
    cfg = runconfig.put(_root(project), "fig1.py", ["--token", "s3cret"], sensitive=True)
    runconfig.set_default(_root(project), "fig1.py", cfg.id)
    res = _plan(project, argv=["--n", "1"])
    assert _code(res) == "run_arguments_sensitive"
    # 同一脚本只改环境变量不受影响
    assert _body(_plan(project, env_set={"A": "1"}))["changed"] is True


def test_sensitive_set_after_plan_is_refused_at_apply(project):
    digest = _body(_plan(project, argv=["--n", "1"]))["echo_digest"]
    # 出方案之后用户把它换成了敏感配置：摘要变 → 拒绝（不论是哪一道先拦）
    cfg = runconfig.put(_root(project), "fig1.py", ["--t", "x"], sensitive=True)
    runconfig.set_default(_root(project), "fig1.py", cfg.id)
    assert _code(_apply(project, digest)) in ("run_settings_changed", "run_arguments_sensitive")


def test_undo_restores_previous_values(project):
    root = _root(project)
    runenv.write(root, {"set": {"KEEP": "1"}, "path_prepend": [], "dll_dirs": []})
    first = runconfig.put(root, "fig1.py", ["--old"])
    runconfig.set_default(root, "fig1.py", first.id)
    digest = _body(_plan(project, argv=["--new"], env_set={"NEW": "2"}, env_clear=["KEEP"]))[
        "echo_digest"
    ]
    token = _body(_apply(project, digest))["undo_token"]
    assert runenv.for_project(root)["set"] == {"NEW": "2"}
    assert tuple(runconfig.default_selection(root, "fig1.py").argv) == ("--new",)
    back = _call("tavotto_run_settings_undo", {"undo_token": token})
    assert _body(back)["ok"] is True
    assert runenv.for_project(root)["set"] == {"KEEP": "1"}
    assert tuple(runconfig.default_selection(root, "fig1.py").argv) == ("--old",)
    assert _code(_call("tavotto_run_settings_undo", {"undo_token": token})) == (
        "run_settings_undo_unknown"
    )


def test_undo_refused_after_later_change(project):
    digest = _body(_plan(project, env_set={"A": "1"}))["echo_digest"]
    token = _body(_apply(project, digest))["undo_token"]
    runenv.write(_root(project), {"set": {"A": "9"}, "path_prepend": [], "dll_dirs": []})
    assert _code(_call("tavotto_run_settings_undo", {"undo_token": token})) == (
        "run_settings_changed"
    )
    assert runenv.for_project(_root(project))["set"] == {"A": "9"}


def test_empty_argv_clears_default(project):
    root = _root(project)
    cfg = runconfig.put(root, "fig1.py", ["--x"])
    runconfig.set_default(root, "fig1.py", cfg.id)
    digest = _body(_plan(project, argv=[]))["echo_digest"]
    _apply(project, digest)
    assert runconfig.default_selection(root, "fig1.py") is None


def test_bad_inputs(project, tmp_path):
    assert _code(_plan(project)) == "bad_arguments"
    assert (
        _code(
            _call(
                "tavotto_run_settings_plan",
                {"project_path": str(project), "script": "nope.py", "argv": ["a"]},
            )
        )
        == "script_not_found"
    )
    assert _code(
        _call(
            "tavotto_run_settings_plan",
            {"project_path": str(project), "script": "../x.py", "argv": ["a"]},
        )
    ) in ("script_not_found", "bad_arguments")
    assert _code(
        _call(
            "tavotto_run_settings_plan", {"project_path": "/", "script": "fig1.py", "argv": ["a"]}
        )
    ) in ("path_out_of_scope", "path_denied", "ambiguous_workspace_root")


def test_undo_rechecks_scope_with_current_roots(project, monkeypatch):
    """宿主在 apply 之后收回了这个项目：旧 undo token 不能绕过（#2484 Codex P1）。"""
    root = _root(project)
    digest = _body(_plan(project, env_set={"A": "1"}))["echo_digest"]
    token = _body(_apply(project, digest))["undo_token"]

    def revoked(target):
        raise bridge.BridgeError("不在授权根内。", code="path_out_of_scope")

    monkeypatch.setattr(bridge, "check_scope", revoked)
    assert _code(_call("tavotto_run_settings_undo", {"undo_token": token})) == "path_out_of_scope"
    assert runenv.for_project(root)["set"] == {"A": "1"}  # 没动


def test_undo_is_all_or_nothing_when_env_write_fails(project, monkeypatch):
    """环境变量写失败时参数也留在 apply 之后，同一个 token 修好后还能重试（#2484 Codex P2）。"""
    root = _root(project)
    digest = _body(_plan(project, argv=["--new"], env_set={"NEW": "2"}))["echo_digest"]
    token = _body(_apply(project, digest))["undo_token"]
    real_write = runenv.write

    def broken(project_root, cfg):
        raise OSError("disk full")

    monkeypatch.setattr(runenv, "write", broken)
    assert _code(_call("tavotto_run_settings_undo", {"undo_token": token})) == (
        "run_settings_not_saved"
    )
    assert tuple(runconfig.default_selection(root, "fig1.py").argv) == ("--new",)
    assert runenv.for_project(root)["set"] == {"NEW": "2"}
    monkeypatch.setattr(runenv, "write", real_write)
    assert _body(_call("tavotto_run_settings_undo", {"undo_token": token}))["ok"] is True
    assert runconfig.default_selection(root, "fig1.py") is None or not tuple(
        runconfig.default_selection(root, "fig1.py").argv
    )
    assert runenv.for_project(root)["set"] == {}


# ----------------------------- 标准输入（第六轮评测：Codex 写替身脚本） -----------------------------
def _run_launcher(path, monkeypatch, prompts):
    """像 worker 那样执行启动脚本：`run_original()` 由调用方注入，这里用它依次调 `input()` 并记下结果。"""
    import builtins
    import io

    got: list = []

    def run_original():
        for p in prompts:
            try:
                got.append(input(p))
            except EOFError:
                got.append("<EOF>")

    monkeypatch.setattr(sys, "stdin", sys.stdin)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(builtins, "input", builtins.input)
    exec(
        compile(Path(path).read_text(encoding="utf-8"), str(path), "exec"),
        {"run_original": run_original},
    )
    return got


def test_stdin_plan_apply_is_read_by_launchscript_and_feeds_input(project, monkeypatch):
    from tavotto.engine import launchscript

    root = _root(project)
    text = "3\n你好 é\n"
    body = _body(_plan(project, stdin_text=text))
    assert body["changes"]["stdin_text"] == {"current": "", "proposed": text}
    assert launchscript.source_for(root, "fig1.py") is None  # plan 不写
    out = _body(_apply(project, body["echo_digest"]))
    assert out["applied"] == ["stdin"]
    src = launchscript.source_for(root, "fig1.py")
    assert src is not None  # worker / 修复工具用的同一个读取函数认得到
    assert _body(_plan(project, stdin_text=text))["changed"] is False
    assert _run_launcher(src, monkeypatch, ["a: ", "b: ", "c: "]) == ["3", "你好 é", "<EOF>"]


def test_stdin_undo_removes_or_restores_launcher(project):
    from tavotto.engine import launchscript

    root = _root(project)
    token = _body(_apply(project, _body(_plan(project, stdin_text="1\n"))["echo_digest"]))[
        "undo_token"
    ]
    first = launchscript.read(root, "fig1.py")
    token2 = _body(_apply(project, _body(_plan(project, stdin_text="2\n"))["echo_digest"]))[
        "undo_token"
    ]
    assert launchscript.read(root, "fig1.py") != first
    assert _body(_call("tavotto_run_settings_undo", {"undo_token": token2}))["restored"] == [
        "stdin"
    ]
    assert launchscript.read(root, "fig1.py") == first
    assert _body(_call("tavotto_run_settings_undo", {"undo_token": token}))["ok"] is True
    assert launchscript.source_for(root, "fig1.py") is None


def test_stdin_empty_string_clears_and_noop_when_nothing(project):
    from tavotto.engine import launchscript

    assert _body(_plan(project, stdin_text=""))["changed"] is False
    _apply(project, _body(_plan(project, stdin_text="x\n"))["echo_digest"])
    _apply(project, _body(_plan(project, stdin_text=""))["echo_digest"])
    assert launchscript.source_for(_root(project), "fig1.py") is None


def test_stdin_with_argv_and_env_in_one_apply(project):
    digest = _body(_plan(project, argv=["--n", "2"], env_set={"A": "1"}, stdin_text="y\n"))[
        "echo_digest"
    ]
    assert set(_body(_apply(project, digest))["applied"]) == {"argv", "env", "stdin"}


@pytest.mark.parametrize(
    "bad", ["x" * 4097, "a\x00b", "é" * 2049], ids=["ascii-overflow", "nul", "utf8-overflow"]
)
def test_stdin_limits(project, bad):
    assert _code(_plan(project, stdin_text=bad)) == "bad_arguments"
    assert not bridge._RUN_PLANS


def test_stdin_at_limit_accepted(project):
    assert _body(_plan(project, stdin_text="x" * 4096))["changed"] is True


def test_stdin_does_not_overwrite_foreign_launcher(project):
    """反证：修复工具 / 用户写的启动脚本不是我们的，不能被盖掉。"""
    from tavotto.engine import launchscript

    root = _root(project)
    launchscript.write(root, "fig1.py", "import os\nos.environ['A'] = '1'\nrun_original()\n")
    before = launchscript.read(root, "fig1.py")
    assert _code(_plan(project, stdin_text="1\n")) == "launcher_foreign"
    assert launchscript.read(root, "fig1.py") == before
    # 只存别的项不受影响
    assert _body(_plan(project, argv=["--n", "1"]))["changed"] is True


def test_stdin_refused_for_sensitive_scripts(project):
    cfg = runconfig.put(_root(project), "fig1.py", ["--token", "s3cret"], sensitive=True)
    runconfig.set_default(_root(project), "fig1.py", cfg.id)
    assert _code(_plan(project, stdin_text="1\n")) == "run_arguments_sensitive"


def test_stdin_apply_refused_when_launcher_changed_after_plan(project):
    from tavotto.engine import launchscript

    digest = _body(_plan(project, stdin_text="1\n"))["echo_digest"]
    launchscript.write(_root(project), "fig1.py", "run_original()\n")
    assert _code(_apply(project, digest)) == "run_settings_changed"
    assert launchscript.read(_root(project), "fig1.py") == "run_original()\n"


def test_stdin_undo_refused_after_launcher_changed(project):
    from tavotto.engine import launchscript

    token = _body(_apply(project, _body(_plan(project, stdin_text="1\n"))["echo_digest"]))[
        "undo_token"
    ]
    launchscript.write(_root(project), "fig1.py", "run_original()\n")
    assert _code(_call("tavotto_run_settings_undo", {"undo_token": token})) == (
        "run_settings_changed"
    )
    assert launchscript.read(_root(project), "fig1.py") == "run_original()\n"


def test_stdin_write_failure_rolls_back_argv_and_env(project, monkeypatch):
    from tavotto.engine import launchscript

    def broken(*a, **k):
        raise launchscript.LauncherError("unsafe_dir", "no")

    digest = _body(_plan(project, argv=["--n", "2"], env_set={"A": "1"}, stdin_text="y\n"))[
        "echo_digest"
    ]
    monkeypatch.setattr(launchscript, "write", broken)
    assert _code(_apply(project, digest)) == "run_settings_not_saved"
    assert runconfig.default_selection(_root(project), "fig1.py") is None
    assert runenv.for_project(_root(project))["set"] == {}


def test_plan_text_shows_stdin_and_tool_schema_has_it(project):
    tools = {t["name"]: t for t in server._inner_tools()}
    prop = tools["tavotto_run_settings_plan"]["inputSchema"]["properties"]["stdin_text"]
    assert prop["maxLength"] == 4096
    res = _plan(project, stdin_text="1\n")
    assert "标准输入" in res["content"][0]["text"]
