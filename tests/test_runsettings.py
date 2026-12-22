"""`engine/runsettings` 与插件里冻结的旧实现对拍（ADR 0248 第 13 期 C）：同一串动作，回包与拒绝码一致。"""

# ruff: noqa: F811
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import runconfig, runenv, runsettings  # noqa: E402
from tavotto_mcp import bridge  # noqa: E402
from test_mcp_run_settings import _apply, _body, _isolate, _plan, _root  # noqa: E402, F401
from test_mcp_server import _call, _clean_sessions, project  # noqa: E402, F401


def _trace(project) -> list:
    """出方案 → 写 → 撤 → 改过就拒 → 敏感拒，逐步记下回包（随机的 token 换成占位）。"""
    seen: list = []

    def note(res):
        body = dict(_body(res))
        body.pop("undo_token", None)
        seen.append(body)
        return _body(res)

    plan = note(_plan(project, argv=["--n", "2"], env_set={"A": "1"}, stdin_text="y\n"))
    done = _apply(project, plan["echo_digest"])
    note(done)
    note(_call("tavotto_run_settings_undo", {"undo_token": _body(done)["undo_token"]}))
    stale = note(_plan(project, env_set={"B": "2"}))
    runenv.write(_root(project), {"set": {"C": "3"}, "path_prepend": [], "dll_dirs": []})
    note(_apply(project, stale["echo_digest"]))
    for bad in ({"env_set": {"PYTHONHOME": "x"}}, {"stdin_text": "\x00"}, {}):
        note(_plan(project, **bad))
    cfg = runconfig.put(_root(project), "fig1.py", ["--x", "1"], source="test", sensitive=True)
    runconfig.set_default(_root(project), "fig1.py", cfg.id)
    note(_plan(project, argv=["--x", "2"]))
    note(_apply(project, "nope"))
    return seen


def test_the_frozen_fallback_answers_like_the_engine(project, monkeypatch):
    monkeypatch.setattr(runsettings, "mask_changes", lambda c: c)
    monkeypatch.setattr(bridge, "_hidden", lambda v: v)
    new = _trace(project)
    runenv.write(_root(project), None)
    runconfig.set_default(_root(project), "fig1.py", None)
    bridge._RUN_PLANS.clear()  # noqa: SLF001
    bridge._RUN_UNDO.clear()  # noqa: SLF001
    monkeypatch.setattr(bridge, "_runsettings", lambda: None)
    old = _trace(project)
    assert new == old
    assert [s.get("code") for s in new].count(None) == 4


@pytest.mark.parametrize("text", ["y\n", 'a"b\\c\n第二行'])
def test_stdin_launcher_text_is_identical(text):
    assert runsettings.launcher_code(text, "# glue\n") == bridge._stdin_launcher_code(  # noqa: SLF001
        text, "# glue\n"
    )
    assert (runsettings.STDIN_MARK, runsettings.STDIN_MAX_BYTES) == (
        bridge.STDIN_MARK,
        bridge.STDIN_MAX_BYTES,
    )


SECRETS = (
    "FakePass123",
    "FakeDbPw9",
    "sk-FAKEFAKEFAKEFAKE1234",
    "FakeArgvPw1",
    "ghp_FAKEFAKEFAKE1234567",
)
ENV = {
    "HTTPS_PROXY": "http://alice:FakePass123@proxy.example:8080",
    "DATABASE_URL": "postgres://u:FakeDbPw9@db.example/x",
    "MY_SETTING": "sk-FAKEFAKEFAKEFAKE1234",
    "PLAIN": "hello",
}


@pytest.mark.parametrize("old_engine", [False, True])
def test_plan_reply_never_carries_credentials_and_apply_writes_the_real_values(
    project, monkeypatch, old_engine
):
    if old_engine:
        monkeypatch.setattr(bridge, "_runsettings", lambda: None)
    runenv.write(_root(project), {"set": ENV, "path_prepend": [], "dll_dirs": []})
    argv = ["--old", "--password", "FakeArgvPw1", "--token=ghp_FAKEFAKEFAKE1234567"]
    cfg = runconfig.put(_root(project), "fig1.py", argv, source="test")
    runconfig.set_default(_root(project), "fig1.py", cfg.id)

    res = _plan(project, argv=["--n", "2"], env_set={"NEW": "1"})
    text = str(res)
    for secret in SECRETS:
        assert secret not in text
    shown = _body(res)["changes"]["env_set"]["current"]
    assert set(shown) == set(ENV)
    if not old_engine:
        assert shown["PLAIN"] == "hello"
        assert shown["HTTPS_PROXY"] == "http://alice:***@proxy.example:8080"

    done = _apply(project, _body(res)["echo_digest"])
    assert runenv.for_project(_root(project))["set"] == {**ENV, "NEW": "1"}
    _call("tavotto_run_settings_undo", {"undo_token": _body(done)["undo_token"]})
    assert list(runconfig.default_config(_root(project), "fig1.py").argv) == argv


def test_echoing_a_masked_value_keeps_the_original_and_a_placeholder_is_never_written(project):
    runenv.write(_root(project), {"set": ENV, "path_prepend": [], "dll_dirs": []})
    argv = ["--old", "--password", "FakeArgvPw1", "--token=ghp_FAKEFAKEFAKE1234567"]
    cfg = runconfig.put(_root(project), "fig1.py", argv, source="test")
    runconfig.set_default(_root(project), "fig1.py", cfg.id)
    shown = _body(_plan(project, argv=["--n", "2"], env_set={"NEW": "1"}))["changes"]

    echoed = shown["argv"]["current"] + ["--n", "3"]
    keep = {"HTTPS_PROXY": shown["env_set"]["current"]["HTTPS_PROXY"]}
    plan = _body(_plan(project, argv=echoed, env_set=keep))
    assert "env_set" not in plan["changes"]
    _apply(project, plan["echo_digest"])
    assert list(runconfig.default_config(_root(project), "fig1.py").argv) == argv + ["--n", "3"]
    assert runenv.for_project(_root(project))["set"] == ENV

    for bad in (
        {"env_set": {"HTTPS_PROXY": "http://alice:***@other.example:1"}},
        {"env_set": {"COPY": shown["env_set"]["current"]["MY_SETTING"]}},
        {"argv": ["--x", "***"]},
    ):
        assert _body(_plan(project, **bad))["code"] == "bad_arguments"


@pytest.mark.parametrize("flag", [["--token={}"], ["--password", "{}"]])
def test_repeated_masked_arguments_go_back_to_their_own_values(flag):
    def args(*values):
        return [part.format(v) for v in values for part in flag]

    current = args("aaaaFirst", "bbbbSecond")
    shown = runsettings.mask_argv(current)
    assert "aaaaFirst" not in str(shown) and "bbbbSecond" not in str(shown)
    assert runsettings.unmask_argv([*shown, "--n", "1"], current) == [*current, "--n", "1"]
    with pytest.raises(runsettings.RunSettingsError):  # 只传回一个：分不清是哪一个
        runsettings.unmask_argv(shown[: len(flag)], current)


@pytest.mark.parametrize(
    "bad",
    [
        {"argv": ["--password", "***"]},
        {"argv": ["--token=***"]},
        {"argv": ["***"]},
        {"argv": ["--proxy", "http://alice:***@proxy.example:8080"]},
        {"argv": ["--header", "Authorization: Bearer ***"]},
        {"env_set": {"MY_SETTING": "***"}},
        {"env_set": {"HTTPS_PROXY": "http://alice:***@proxy.example:8080"}},
        {"stdin_text": "y\n***\n"},
        {"stdin_text": "password=***\n"},
    ],
)
def test_a_placeholder_with_nothing_to_restore_is_refused(project, bad):
    """改一份还没写入的方案时把遮过的 `proposed` 传回来：现配置里没有原值，不许把占位当口令存下。"""
    assert _body(_plan(project, **bad))["code"] == "bad_arguments"


def test_stars_that_are_not_a_credential_placeholder_are_ordinary_values(project):
    plan = _body(
        _plan(
            project,
            argv=["--label", "p<0.001 ***"],
            env_set={"NOTE": "*** draft"},
            stdin_text="a ***\n",
        )
    )
    assert plan["changes"]["argv"]["proposed"] == ["--label", "p<0.001 ***"]
    assert set(plan["changes"]) == {"argv", "env_set", "stdin_text"}


def _launched_with(root: str, *argv: str) -> dict:
    """像一次成功运行那样登记默认配置与启动记录。"""
    cfg = runconfig.put(root, "fig1.py", list(argv), source="test")
    record = {
        "interpreter": {"path": "/py", "source": "user", "generation": "g"},
        "launcher": {"kind": "direct"},
        "env_state": "e",
        "cwd_mode": "script",
        "run_config": cfg.id,
        "source": {"script_sha1": "s", "basis": {}},
    }
    runconfig.commit_success(root, "fig1.py", record, default_config_id=cfg.id, update_default=True)
    assert runconfig.launch_record(root, "fig1.py") == record
    return record


def _write_argv(root: str, **changes) -> dict:
    view, proposed = runsettings.plan(root, "fig1.py", **changes)
    return runsettings.apply(root, "fig1.py", proposed, view["echo_digest"], source="test")


def test_new_arguments_drop_the_launch_record_of_the_old_ones(project):
    """旧记录留着，重新打开会沿用旧参数（`launchctx.reusable_run_config`）。"""
    root = _root(project)
    _launched_with(root, "--n", "1")
    done = _write_argv(root, argv=["--n", "2"])
    assert list(runconfig.default_config(root, "fig1.py").argv) == ["--n", "2"]
    assert runconfig.launch_record(root, "fig1.py") is None
    runsettings.undo(done)
    assert list(runconfig.default_config(root, "fig1.py").argv) == ["--n", "1"]


def test_a_failed_write_keeps_the_arguments_and_their_launch_record(project, monkeypatch):
    root = _root(project)
    record = _launched_with(root, "--n", "1")
    real, calls = runenv.write, []

    def fail_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(runenv, "write", fail_once)
    with pytest.raises(runsettings.RunSettingsError):
        _write_argv(root, argv=["--n", "2"], env_set={"A": "1"})
    assert calls
    assert list(runconfig.default_config(root, "fig1.py").argv) == ["--n", "1"]
    assert runconfig.launch_record(root, "fig1.py") == record
