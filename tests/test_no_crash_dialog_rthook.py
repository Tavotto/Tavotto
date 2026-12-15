"""PyInstaller 运行时钩子：Windows 冻结产物里未处理的异常不弹报错框，写日志后以退出码 1 退出（TVD-MHQJ）。"""

from __future__ import annotations

import ast
import io
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "packaging" / "rthooks" / "pyi_rth_tavotto_no_crash_dialog.py"


class _Exited(Exception):
    pass


@pytest.fixture(autouse=True)
def _never_really_exit(monkeypatch):
    """钩子会跑退出清理并结束进程：在 pytest 进程里两样都必须是假的。

    真跑 `atexit._run_exitfuncs()` 会把整个测试进程登记的清理提前执行（关掉渲染子进程、删掉临时配置目录），
    同一分片里后面的用例随之崩溃——CI 上实际发生过。
    """
    import atexit
    import os

    calls: list[str] = []

    def fake_exit(code):
        calls.append(f"exit:{code}")
        raise _Exited

    monkeypatch.setattr(os, "_exit", fake_exit)
    monkeypatch.setattr(atexit, "_run_exitfuncs", lambda: calls.append("atexit"))
    return calls


def _run_hook(monkeypatch, *, platform: str, frozen: bool):
    monkeypatch.setattr(sys, "platform", platform)
    if frozen:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
    else:
        monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    runpy.run_path(str(HOOK))


def test_windows_frozen_unhandled_exception_logs_runs_exit_funcs_and_exits_1(
    monkeypatch, _never_really_exit
):
    _run_hook(monkeypatch, platform="win32", frozen=True)
    assert sys.excepthook is not sys.__excepthook__
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    try:
        raise ModuleNotFoundError("No module named '_socket'")
    except ModuleNotFoundError:
        exc_info = sys.exc_info()
    with pytest.raises(_Exited):
        sys.excepthook(*exc_info)
    assert _never_really_exit == ["atexit", "exit:1"], (
        "先跑已登记的退出清理（如 Conda 激活结果文件），再以 bootloader 原本的退出码 1 退出"
    )
    assert "ModuleNotFoundError: No module named '_socket'" in err.getvalue()


def test_with_no_stderr_stream_the_traceback_goes_to_fd_2(monkeypatch):
    import os

    _run_hook(monkeypatch, platform="win32", frozen=True)
    written: list[tuple[int, bytes]] = []
    monkeypatch.setattr(os, "write", lambda fd, b: written.append((fd, b)) or len(b))
    monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(_Exited):
        sys.excepthook(ValueError, ValueError("boom"), None)
    assert written and written[0][0] == 2 and b"ValueError: boom" in written[0][1]


@pytest.mark.parametrize(
    ("platform", "frozen"), [("darwin", True), ("win32", False), ("linux", True)]
)
def test_elsewhere_the_hook_leaves_excepthook_alone(monkeypatch, platform, frozen):
    _run_hook(monkeypatch, platform=platform, frozen=frozen)
    assert sys.excepthook is sys.__excepthook__


def test_the_spec_runs_this_hook_first():
    """自定义运行时钩子先于 PyInstaller 自带的执行；导入失败（被隔离的 .pyd）就发生在自带钩子里。"""
    tree = ast.parse((ROOT / "packaging" / "tavotto.spec").read_text("utf-8"))
    hooks = [
        kw.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Analysis"
        for kw in node.keywords
        if kw.arg == "runtime_hooks"
    ]
    assert len(hooks) == 1 and isinstance(hooks[0], ast.List) and hooks[0].elts
    assert HOOK.name in ast.unparse(hooks[0].elts[0])
    assert HOOK.is_file()


ERROR_GOLDEN = __import__("json").loads(
    (ROOT / "tests" / "golden" / "desktop_startup_error.json").read_text("utf-8")
)


def test_the_desktop_sidecar_writes_the_error_kind_to_fd_2_before_the_traceback(monkeypatch):
    """TVD-3HE6：堆栈进 app.log，壳只看得到 fd 2 上这行闭集标记；它要先于堆栈写出。"""
    import os

    _run_hook(monkeypatch, platform="win32", frozen=True)
    order: list[str] = []
    monkeypatch.setattr(sys, "argv", ["Tavotto.exe", "--desktop-sidecar"])
    monkeypatch.setattr(
        os, "write", lambda fd, b: order.append(f"fd{fd}:" + b.decode().strip()) or len(b)
    )

    class _Err(io.StringIO):
        def write(self, text):
            order.append("stderr")
            return len(text)

    monkeypatch.setattr(sys, "stderr", _Err())
    with pytest.raises(_Exited):
        sys.excepthook(ModuleNotFoundError, ModuleNotFoundError("No module named 'x'"), None)
    assert order[0] == "fd2:" + ERROR_GOLDEN["marker_prefix"] + "module_missing"
    assert "stderr" in order[1:]


def test_if_the_classifier_cannot_load_the_hook_still_writes_other(monkeypatch):
    import os

    _run_hook(monkeypatch, platform="win32", frozen=True)
    written: list[bytes] = []
    monkeypatch.setattr(sys, "argv", ["Tavotto.exe", "--desktop-sidecar"])
    import tavotto.engine

    monkeypatch.setitem(sys.modules, "tavotto.engine.startupphase", None)  # import 即 ImportError
    monkeypatch.delattr(tavotto.engine, "startupphase", raising=False)
    monkeypatch.setattr(os, "write", lambda fd, b: written.append(b) or len(b))
    monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(_Exited):
        sys.excepthook(ValueError, ValueError("boom"), None)
    assert written[0].strip() == (ERROR_GOLDEN["marker_prefix"] + "other").encode()
    assert "other" in ERROR_GOLDEN["kinds"]


def test_fallback_marker_is_in_the_golden_closed_set():
    ns = runpy.run_path(str(HOOK), run_name="not_main")
    prefix, _, kind = ns["FALLBACK_MARKER"].decode("ascii").partition("=")
    assert prefix + "=" == ERROR_GOLDEN["marker_prefix"] and kind in ERROR_GOLDEN["kinds"]
