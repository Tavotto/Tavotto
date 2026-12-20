"""桌面 sidecar 的启动阶段标记（TVD-DT76）。闭集与标记格式同 `tests/golden/desktop_startup_phase.json`（壳那侧另读同一份）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tavotto.engine import startupphase

GOLDEN = json.loads(
    (Path(__file__).parent / "golden" / "desktop_startup_phase.json").read_text("utf-8")
)


def test_phases_and_marker_are_the_golden_pair():
    assert startupphase.MARKER_PREFIX == GOLDEN["marker_prefix"]
    assert list(startupphase.PHASES) == GOLDEN["phases"]
    assert GOLDEN["none_value"] not in startupphase.PHASES, (
        "none 是壳的『没有标记』，sidecar 不写它"
    )


def test_mark_writes_one_line_of_its_own_to_the_fd(tmp_path):
    log = tmp_path / "sidecar.log"
    with open(log, "ab", buffering=0) as f:
        f.write(b"half a line without newline")
        for phase in startupphase.PHASES:
            startupphase.mark(phase, fd=f.fileno())
    lines = log.read_text("ascii").splitlines()
    assert lines[0] == "half a line without newline", "前一条日志不粘连标记"
    marks = [ln for ln in lines if ln.startswith(GOLDEN["marker_prefix"])]
    assert marks == [GOLDEN["marker_prefix"] + p for p in GOLDEN["phases"]]


def test_mark_ignores_unknown_phases_and_write_failures(tmp_path):
    log = tmp_path / "x.log"
    with open(log, "ab", buffering=0) as f:
        startupphase.mark("not_a_phase", fd=f.fileno())
    assert log.read_bytes() == b""
    r, w = os.pipe()
    os.close(w)
    os.close(r)
    startupphase.mark("serving", fd=r)  # 已关闭的 fd：吞掉 OSError，不影响启动


def test_enabled_only_for_the_desktop_sidecar():
    assert startupphase.enabled(["--desktop-sidecar"])
    assert startupphase.enabled(["--figures", "/x", "--desktop-sidecar"])
    assert not startupphase.enabled(["--figures", "/x"])
    assert not startupphase.enabled([])


def test_the_frozen_entry_marks_interpreter_before_any_heavy_import():
    """打包入口在 import 重模块之前写 `interpreter`：判『解释器有没有跑起来』的唯一依据。"""
    import ast

    entry = Path(__file__).parent.parent / "packaging" / "entry.py"
    tree = ast.parse(entry.read_text("utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    mark_line = next(
        n.lineno
        for n in ast.walk(main)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "mark"
        and n.args
        and isinstance(n.args[0], ast.Constant)
        and n.args[0].value == "interpreter"
    )
    heavy = [
        n.lineno
        for n in ast.walk(main)
        if isinstance(n, ast.ImportFrom)
        and n.module
        and n.module.startswith("tavotto")
        and n.module != "tavotto.engine"
        or isinstance(n, ast.ImportFrom)
        and n.module == "tavotto.engine"
        and any(a.name != "startupphase" for a in n.names)
    ]
    assert heavy and mark_line < min(heavy)


# ---- 启动出错类别（TVD-3HE6）----

ERROR_GOLDEN = json.loads(
    (Path(__file__).parent / "golden" / "desktop_startup_error.json").read_text("utf-8")
)


def test_error_kinds_and_marker_are_the_golden_pair():
    assert startupphase.ERROR_MARKER_PREFIX == ERROR_GOLDEN["marker_prefix"]
    assert list(startupphase.ERROR_KINDS) == ERROR_GOLDEN["kinds"]
    assert ERROR_GOLDEN["none_value"] not in startupphase.ERROR_KINDS, (
        "none 是壳的『没有标记』，sidecar 不写它"
    )


def _raised(make):
    try:
        make()
    except BaseException as e:  # noqa: BLE001
        return e
    raise AssertionError("没抛")


def test_classify_by_shape(monkeypatch):
    from tavotto.engine import bridgeboot

    monkeypatch.setattr(bridgeboot, "os_policy_block_facts", lambda exc: {})

    def missing():
        raise ModuleNotFoundError("No module named '_socket'")

    def dll():
        raise ImportError("DLL load failed while importing _ssl: 找不到指定的模块。")

    def denied():
        raise PermissionError(13, "denied")

    def wrapped_dll():
        try:
            dll()
        except ImportError as e:
            raise RuntimeError("init failed") from e

    def plain_import():
        raise ImportError("cannot import name 'x' from 'y'")

    assert startupphase.classify(_raised(missing)) == "module_missing"
    assert startupphase.classify(_raised(dll)) == "dll_load"
    assert startupphase.classify(_raised(wrapped_dll)) == "dll_load", "沿 cause 认"
    assert startupphase.classify(_raised(denied)) == "permission"
    assert startupphase.classify(_raised(plain_import)) == "other"
    assert startupphase.classify(ValueError("x")) == "other"


def test_classify_os_policy_uses_the_4h2m_recognizer_first(monkeypatch):
    from tavotto.engine import bridgeboot

    seen = []

    def facts(exc):
        seen.append(exc)
        return {"winerror": 4551, "policy": "app_control"}

    monkeypatch.setattr(bridgeboot, "os_policy_block_facts", facts)
    e = ImportError("DLL load failed while importing x: 应用程序控制策略已阻止此文件。")
    assert startupphase.classify(e) == "os_policy"
    assert seen == [e]


def test_classify_never_raises(monkeypatch):
    from tavotto.engine import bridgeboot

    def boom(exc):
        raise OSError("ctypes blocked")

    monkeypatch.setattr(bridgeboot, "os_policy_block_facts", boom)
    assert startupphase.classify(ModuleNotFoundError("x")) == "module_missing"
    assert all(k in startupphase.ERROR_KINDS for k in ("other",))


def test_mark_error_writes_one_line_only_for_the_desktop_sidecar(tmp_path, monkeypatch):
    import sys

    log = tmp_path / "sidecar.log"
    exc = ModuleNotFoundError("No module named 'flask'")
    monkeypatch.setattr(sys, "argv", ["Tavotto.exe", "--figures", "x"])
    with open(log, "ab", buffering=0) as f:
        startupphase.mark_error(exc, fd=f.fileno())
    assert log.read_bytes() == b"", "render child / 命令行入口不写"
    monkeypatch.setattr(sys, "argv", ["Tavotto.exe", "--desktop-sidecar"])
    with open(log, "ab", buffering=0) as f:
        f.write(b"half a line")
        startupphase.mark_error(exc, fd=f.fileno())
    lines = [x for x in log.read_text("ascii").splitlines() if x]
    assert lines == [
        "half a line",
        ERROR_GOLDEN["marker_prefix"] + "module_missing",
        ERROR_GOLDEN["detail_prefix"] + "ModuleNotFoundError,-,-,-",
    ]
    r, w = os.pipe()
    os.close(w)
    os.close(r)
    startupphase.mark_error(exc, fd=r)  # 已关闭的 fd：吞掉 OSError


def test_detail_constants_are_the_golden_pair():
    assert startupphase.DETAIL_PREFIX == ERROR_GOLDEN["detail_prefix"]
    assert startupphase.DETAIL_EMPTY == ERROR_GOLDEN["detail_empty"]
    assert startupphase.OS_ERROR_MAX == ERROR_GOLDEN["os_error_max"]
    assert startupphase.MODULE_PATTERN == ERROR_GOLDEN["module_pattern"]
    assert list(startupphase.EXCEPTION_NAMES) == ERROR_GOLDEN["exceptions"]
    import builtins

    assert all(issubclass(getattr(builtins, n), Exception) for n in ERROR_GOLDEN["exceptions"])


def _in_module(name: str, source: str) -> BaseException:
    """在名为 `name` 的模块里跑一段源码，拿到它抛的异常（回溯里的帧带那个模块名）。"""
    return _raised(
        lambda: exec(compile(source, "C:/Users/someone/x.py", "exec"), {"__name__": name})
    )


def test_detail_names_the_builtin_type_the_error_number_and_our_module_only():
    e = _in_module("tavotto.engine.fake", "import json\njson.loads('secret')")
    assert startupphase.error_detail(e) == "ValueError,-,-,tavotto.engine.fake", (
        "json 的异常取最近的内置基类；最深的帧在 json 里，取最近的 Tavotto 模块"
    )
    assert startupphase.error_detail(_in_module("numpy.core", "raise MemoryError")) == (
        "MemoryError,-,-,-"
    ), "别人的模块名不写"
    e = OSError(28, "No space left", "C:/Users/someone/secret.txt")
    assert startupphase.error_detail(e) == "OSError,-,28,-"
    e.winerror = 1455
    assert startupphase.error_detail(e) == "OSError,1455,28,-"
    for bad in (-2147024891, 100000, True, "5"):
        e.winerror = bad
        assert startupphase.error_detail(e) == "OSError,-,28,-", bad


def test_detail_follows_an_explicit_cause_but_not_a_handled_context():
    wrapped = _in_module(
        "tavotto.engine.catalog",
        "class CatalogError(Exception): pass\n"
        "try:\n    int('x')\nexcept ValueError as e:\n    raise CatalogError('bad') from e",
    )
    assert startupphase.error_detail(wrapped) == "ValueError,-,-,tavotto.engine.catalog"
    fallback = _in_module(
        "tavotto.engine.catalog", "try:\n    {}['a']\nexcept KeyError:\n    raise RuntimeError('b')"
    )
    assert startupphase.error_detail(fallback) == "RuntimeError,-,-,tavotto.engine.catalog"


def test_detail_never_raises_and_every_line_it_writes_fits_the_shell_shape():
    class Nasty(OSError):
        @property
        def winerror(self):
            raise RuntimeError("no")

    import re

    for exc in (Nasty("x"), KeyboardInterrupt(), _in_module("tavotto.Evil,x", "raise TypeError")):
        line = startupphase.error_detail(exc)
        name, win, err, mod = line.split(",")
        assert name in ERROR_GOLDEN["exceptions"]
        assert mod == "-" or re.match(ERROR_GOLDEN["module_pattern"], mod)
