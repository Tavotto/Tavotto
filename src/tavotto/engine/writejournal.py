"""在项目副本里跑时，记下脚本的每个文件是**怎么**写出来的（ADR 0255 第三期）。

放回项目时只放「不用副本也会落盘」的那些，只比较文件差异分不出来：`savefig` 的图、`Path.write_text`、会话沙盒里按相对路径写的，
今天都不进项目。所以在写发生时记一笔，父进程（`replicaputback`）据此决定。

边写边落盘成一行行 JSON：脚本被强杀时，已经写完的文件照样找得回来。C 库的写看不见，记不到；没记到的按「会落盘」算——它今天就直接写进项目。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading

#: 与 `replicaputback` 共用：都在这次运行的目录里（`figcapture.copy_holder`），不在副本里
RUN_FILE = "run.json"
JOURNAL_FILE = "writes.jsonl"
SETTLED_FILE = "settled"

_root: str | None = None
#: 最近一次运行的副本根；`stop()` 之后还在
_begun: str | None = None
_relative_lands = True
_out = None
_last: dict[str, tuple] = {}
#: 本次运行里脚本自己写过 / 挪过去的（相对路径）；停了还留着，回执要用
_touched: set[str] = set()
_lock = threading.RLock()
_local = threading.local()
_installed = False


def begin(root, holder) -> None:
    """一次脚本执行开始；`root` 为空 = 不在副本里跑。`holder` 是这次运行的目录（`figcapture.copy_holder`）。"""
    global _root, _begun, _relative_lands, _out, _installed
    stop()
    _begun = None
    if not root:
        return
    try:
        with open(os.path.join(holder, RUN_FILE), encoding="utf-8") as fh:
            _relative_lands = bool(json.load(fh).get("relative_lands", True))
        with contextlib.suppress(FileNotFoundError):
            os.unlink(os.path.join(holder, SETTLED_FILE))  # 同一个进程再跑一遍
        out = open(os.path.join(holder, JOURNAL_FILE), "a", encoding="utf-8")  # noqa: SIM115
    except (OSError, ValueError):
        return  # 没有说明 = 这次运行不放回
    _last.clear()
    _touched.clear()
    if not _installed:
        sys.addaudithook(_hook)
        _installed = True
    _out = out
    _root = _begun = os.path.normcase(os.path.realpath(root))


def stop() -> None:
    global _root, _out
    with _lock:
        _root = None
        out, _out = _out, None
    if out is not None:
        out.close()


def touched(path) -> bool:
    """这个文件在本次运行里被脚本自己写过没有：写过的，跑完再看到的内容就不是它读到的那份输入了。"""
    with _lock:
        if not _touched or _begun is None:
            return False
        real = os.path.normcase(os.path.realpath(path))
        if not real.startswith(_begun + os.sep):
            return False  # 原项目里的那份：记账只记副本里的
        rel = real[len(_begun) + 1 :]
        return any(rel == t or rel.startswith(t + os.sep) for t in _touched)


@contextlib.contextmanager
def not_landing():
    """这一段里写的文件今天不会进项目（存图、`Path.write_text`）。"""
    outer = getattr(_local, "off", False)
    _local.off = True
    try:
        yield
    finally:
        _local.off = outer


def _rel(path) -> str | None:
    if isinstance(path, int):
        return None
    try:
        text = os.path.abspath(os.fsdecode(path))
    except (TypeError, ValueError, OSError):
        return None
    # 目录可能经链接到达（macOS 的 /tmp）；文件本身是不是链接不去跟
    full = os.path.join(os.path.realpath(os.path.dirname(text)), os.path.basename(text))
    if not os.path.normcase(full).startswith(_root + os.sep):
        return None
    return full[len(_root) + 1 :]


def _emit(row: list) -> None:
    out = _out
    if out is not None:
        out.write(json.dumps(row) + "\n")
        out.flush()


def _writes(mode, flags) -> bool:
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    return isinstance(flags, int) and bool(
        flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
    )


def _hook(event, args) -> None:
    if _root is None or getattr(_local, "busy", False):
        return
    if event not in ("open", "os.rename", "os.remove", "shutil.rmtree"):
        return
    _local.busy = True
    try:
        with _lock:
            if _root is None:
                return
            if event == "open":
                if not _writes(args[1], args[2]):
                    return
                rel = _rel(args[0])
                if rel is None:
                    return
                caught = getattr(_local, "off", False)
                lands = not caught and (_relative_lands or os.path.isabs(os.fsdecode(args[0])))
                if _last.get(rel) != (lands, caught):
                    _last[rel] = (lands, caught)
                    _touched.add(os.path.normcase(rel))
                    _emit(["w", rel, lands, caught])
            elif event == "os.rename":
                if any(fd not in (-1, None) for fd in args[2:4]):
                    return
                src, dst = _rel(args[0]), _rel(args[1])
                _last.clear()  # 改过名：下一次写哪个都重新记
                if dst is not None:
                    _touched.add(os.path.normcase(dst))
                _emit(["r", src, dst])
            elif event == "shutil.rmtree" or args[1:2] in ((-1,), ()):
                rel = _rel(args[0])
                if rel is not None:
                    _last.clear()
                    _emit(["d", rel])
    except Exception:  # noqa: BLE001 — 审计钩子不许影响脚本
        return
    finally:
        _local.busy = False
