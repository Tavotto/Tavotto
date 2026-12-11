"""项目根目录的身份守卫：保存永远不替用户把「已经不在了的项目文件夹」重新建出来。

**症状（B4）**：`open_project(p)` → 保存 → 用户在访达 / 资源管理器里把 `p` 改名或挪走 → 再保存，
仍然 200，旧路径被重新建出来、里面只有一个 `tavottofile/`。根因是写盘一路上的
`mkdir(parents=True)`：它连**项目根自己**一起建。用户的下一次打开于是落在一个空壳上，
真正的项目在别处；而界面一直在说「已保存」。

**规则**：

1. 项目根永不由写盘动作创建；保存只许创建它**下面**的 `tavottofile/` 等子目录。
2. 打开项目时记根目录的身份（`st_dev` + `st_ino`）与开着时顶层有哪些名字；之后每一次往项目根**下面**写
   （`atomicio` 的全部写入口、`documentformat` 的目录创建、各处 `mkdirs()`）先核对：根仍在、且仍是同一个目录。
3. 核对不过抛 `ProjectFolderMissing`（HTTP 409 `project_folder_missing`），原件与旧路径零改动。

**合法情况不误伤**（判法见 `_verify`）：

* 改名后又改回来：同一个 inode，通过；
* 身份拿不到（`st_ino == 0`，部分网络盘 / FAT）：只判存在，不判身份；
* 同路径的目录被重建过（同步盘 / git checkout 把目录删了再建；外置盘 / 网络盘断开重连后 `st_dev` 常常换了）：
  inode 变了，但它**仍是同一个项目**——打开时记下的 Tavotto 锚点（注册表、`tavottofile/`）都还在，顶层名字
  至少一半还在——就认下并把身份记成新的；空目录、只剩一个 `tavottofile/` 的残桩、同名的另一个项目都证明不了
  这一点，照拒；
* 用户在界面里重新选了同一个路径（`open_project`）：显式意图，直接重记身份（`rebaseline`）。

本模块纯标准库、只在 Flask 父进程里生效（子进程 / MCP 进程没登记过根，守卫是空操作）。
"""

from __future__ import annotations

import os
import stat as stat_module
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

CODE = "project_folder_missing"
#: 门禁（`tests/test_error_codes.py`）读这个元组：`ProjectFolderMissing.code` 不是字面量响应，正则扫不到
ERROR_CODES = (CODE,)
MESSAGE = "项目文件夹已经不在原来的位置，这次没有保存"

#: 记顶层名字的上限（巨大的项目目录只记前这么多；重建判断按「记下的这些」里还在多少算）
_NAMES_CAP = 256
#: 身份变了时，打开时记下的顶层名字至少还在这个比例，才认作同一个项目
_MIN_OVERLAP = 0.5

#: 测试里替换它来模拟「inode 变了 / 卷换了」（真的在文件系统上造出来既慢又不可移植）
_stat = os.stat
_listdir = os.listdir


class ProjectFolderMissing(OSError):
    """项目文件夹不在原位（被改名 / 挪走 / 删除），或原位已是另一个目录。HTTP 层统一转成 409。"""

    code = CODE

    def __init__(self, root: str | Path) -> None:
        super().__init__(MESSAGE)
        self.message = MESSAGE
        self.root = Path(root)

    def as_payload(self) -> dict[str, str]:
        # 不含路径：路径是本机信息，不进给前端的错误体
        return {"error": self.message, "code": CODE}


@dataclass
class _Root:
    path: str
    identity: tuple[int, int] | None
    anchors: frozenset[str]
    names: frozenset[str]
    #: 本进程里这个根被认下过几次「重建」（给日志与测试看）
    rebuilt: int = field(default=0)


_LOCK = threading.Lock()
_ROOTS: dict[str, _Root] = {}


def _key(path: str | Path) -> str:
    text = os.path.abspath(os.fspath(path))
    # macOS（APFS 默认）与 Windows 的卷大小写不敏感：只用来比较前缀，不写回任何地方
    return text.lower() if sys.platform in ("darwin", "win32") else text


def _identity(info: os.stat_result) -> tuple[int, int] | None:
    """`(st_dev, st_ino)`；`st_ino == 0` 表示这个卷给不出身份（部分网络盘 / FAT），只判存在。"""
    return None if not info.st_ino else (info.st_dev, info.st_ino)


def _top_names(path: str) -> frozenset[str]:
    try:
        return frozenset(sorted(_listdir(path))[:_NAMES_CAP])
    except OSError:
        return frozenset()


def register(path: str | Path, anchors: tuple[str, ...] = ()) -> None:
    """项目打开时记根目录的身份。`anchors` = 属于 Tavotto 的顶层名字（注册表、`tavottofile`），只记当时存在的。"""
    root = os.path.abspath(os.fspath(path))
    try:
        identity = _identity(_stat(root))
    except OSError:
        identity = None
    names = _top_names(root)
    state = _Root(root, identity, frozenset(a for a in anchors if a in names), names)
    with _LOCK:
        _ROOTS[_key(root)] = state


def rebaseline(path: str | Path) -> None:
    """用户显式（重新）打开了这个路径：它现在就是项目，身份与顶层名字按眼前的记，不做任何判断。"""
    root = os.path.abspath(os.fspath(path))
    with _LOCK:
        state = _ROOTS.get(_key(root))
    if state is None:
        return
    try:
        identity = _identity(_stat(root))
    except OSError:
        identity = None
    names = _top_names(root)
    with _LOCK:
        state.identity = identity
        state.names = names
        state.anchors = frozenset(a for a in state.anchors if a in names)


def forget(path: str | Path) -> None:
    with _LOCK:
        _ROOTS.pop(_key(path), None)


def forget_all() -> None:
    with _LOCK:
        _ROOTS.clear()


def _same_project(state: _Root) -> bool:
    """身份变了的根是不是**同一个项目被重建**：打开时的锚点都还在，顶层名字至少一半还在。"""
    if not state.names:
        return False  # 打开时就是空的：没有任何东西能证明眼前这个目录就是它
    now = _top_names(state.path)
    if not state.anchors <= now:
        return False
    return len(state.names & now) / len(state.names) >= _MIN_OVERLAP


def _verify(state: _Root) -> None:
    try:
        info = _stat(state.path)
    except OSError as exc:
        # 不存在（改名 / 挪走 / 删除），或此刻够不着（网络盘 / 外置盘断开）：一样不能往下写
        raise ProjectFolderMissing(state.path) from exc
    if not stat_module.S_ISDIR(info.st_mode):
        raise ProjectFolderMissing(state.path)
    now = _identity(info)
    if state.identity is None or now is None or now == state.identity:
        return
    if not _same_project(state):
        raise ProjectFolderMissing(state.path)
    # 同一个项目被重建（同步盘 / git / 重新挂载）：认下，并把新身份记成基线
    with _LOCK:
        state.identity = now
        state.names = _top_names(state.path)
        state.rebuilt += 1


def _matching(path: str | Path) -> list[_Root]:
    if not _ROOTS:
        return []
    target = _key(path)
    with _LOCK:
        roots = list(_ROOTS.items())
    return [
        state
        for key, state in roots
        if target == key or target.startswith(key.rstrip("/\\") + os.sep)
    ]


def check(path: str | Path) -> None:
    """`path` 在某个已登记的项目根里（含根自己）时，核对那个根仍在、仍是同一个目录；不在任何项目里 = 空操作。"""
    for state in _matching(path):
        _verify(state)


def verify_root(path: str | Path) -> bool:
    """不抛的形态：这个项目根此刻可以写吗（未登记的根按「可以」）。"""
    try:
        check(path)
    except ProjectFolderMissing:
        return False
    return True


def mkdirs(path: str | Path) -> None:
    """`mkdir(parents=True, exist_ok=True)` 的项目感知版：项目根自己永远不由它创建。"""
    check(path)
    Path(path).mkdir(parents=True, exist_ok=True)
