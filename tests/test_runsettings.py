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
