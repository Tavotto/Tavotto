"""现场核对 `macos_post_merge_only.txt` 里的文件：跑的时候只许起渲染进程。

名单里的文件不在合并组的 macOS 上跑，前提是它们对系统的使用只有「起渲染 worker」这一种，而那条路
留在合并组的文件照样在走。这个前提读源码看不出来（夹具、辅助模块、产品代码都可能起进程或开端口，#3748 的 P1），
记一次又会过时。所以每次跑都记：越过前提的那条用例当场红，消息写明该把哪个文件移出名单。
PR 的 Linux 分片、合入后全套检查的 macOS 分片都这么跑，后者看得到只在 macOS 上走的分支。

判据的主语：本用例所在线程，加上本文件开跑之后才起的线程。之前别的文件留下的线程不算。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "tests" / "support" / "macos_post_merge_only.txt"

#: 只有从这些产品模块里起的进程算「渲染进程」（worker 本身与启动前的解释器检查）
RENDER_LAUNCHERS = ("src/tavotto/engine/pool.py", "src/tavotto/rendercore/renderhost.py")
#: 读可用内存：渲染池等着关闲置 worker 时每秒读一次，macOS 上要起 `vm_stat`，碰不碰得到看时机。算在叫它的那一层头上
_MEMORY_PROBE = "src/tavotto/engine/sysmem.py"
_SPAWN = frozenset(
    {"subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.system"}
)
_DENIED = frozenset({"socket.bind", "socket.connect", "socket.sendto", "os.symlink", "pty.spawn"})


def _origin() -> str:
    """离系统调用最近的仓库内代码（`src/tavotto` 或 `tests`，读内存那一层除外）；都没有就是 `?`。"""
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_filename.replace("\\", "/")
        for part in ("/src/tavotto/", "/tests/"):
            at = name.rfind(part)
            if at >= 0 and name[at + 1 :] != _MEMORY_PROBE:
                return name[at + 1 :]
        frame = frame.f_back
    return "?"


class Recorder:
    def __init__(self) -> None:
        self._file: str | None = None
        self._older: frozenset[threading.Thread] = frozenset()
        self._armed = False
        self._found: list[str] = []

    def begin(self, file: str) -> None:
        """一条名单内的用例开始。同一文件的后续用例沿用开跑时的线程快照。"""
        if file != self._file:
            # 记线程对象，不记线程号：旧线程结束后号会被新线程复用
            self._older = frozenset(threading.enumerate()) - {threading.current_thread()}
            self._file = file
            self._found.clear()
        if not self._armed:  # 审计钩子装上就摘不掉，用到才装
            sys.addaudithook(self._hook)
            self._armed = True

    def end(self) -> None:
        self._file = None

    def take(self) -> list[str]:
        found, self._found = sorted(set(self._found)), []
        return found

    def _hook(self, event: str, args: tuple) -> None:
        if self._file is None or (event not in _SPAWN and event not in _DENIED):
            return
        if threading.current_thread() in self._older:
            return
        origin = _origin()
        if event in _SPAWN and origin in RENDER_LAUNCHERS:
            return
        if self._is_pytest_tmp_link(event, args):
            return
        self._found.append(f"{event}（{origin}）")

    @staticmethod
    def _is_pytest_tmp_link(event: str, args: tuple) -> bool:
        """pytest 自己给临时目录维护的 `…current` 链接。"""
        return (
            event == "os.symlink"
            and str(args[1]).endswith("current")
            and "pytest-of-" in str(args[1])
        )


RECORDER = Recorder()


def relative(path: Path | None) -> str:
    """仓库内的相对 POSIX 路径；仓库外（用例临时造的 pytest 项目）是空串。"""
    try:
        return path.relative_to(ROOT).as_posix() if path is not None else ""
    except ValueError:
        return ""


def message(file: str, found: list[str]) -> str:
    return (
        f"{file} 在 tests/support/macos_post_merge_only.txt 里，只许起渲染进程，这次却用了：\n  "
        + "\n  ".join(found)
        + "\n把这一行从名单里删掉，让它回到合并组的 macOS 上跑；不要放宽这里的规则。"
    )
