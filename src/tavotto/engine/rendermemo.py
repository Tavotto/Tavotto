"""一键排版的渲染记忆：同一条没动过的热会话、同一份覆盖，跨任务不重画（ADR 0199）。

记忆挂在**会话对象**上：会话被淘汰、作废、项目关闭时随会话一起没了（`pool._detach_for_retirement` 当场丢）；
同一对象重新 build（执行代次变了）整份作废。除会话身份外还记一份**磁盘指纹**——这次运行读过 / 列过的文件
（脚本、模块、数据、样式模块）、`matplotlibrc` / 样式库、系统与项目里的字体。
任何一项对不上、或看不全（脚本起子进程、联网、用 C 层读文件、覆盖直接点了字体文件……），一律当作没有记忆。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from . import patchspec, projectreplica

#: 全进程所有记忆（回包 + SVG）合计上限；超了从最久没用的丢起
MAX_BYTES = 64 * 1024 * 1024
#: 单个文件超过它就不取内容摘要（只比大小与时间戳）
_HASH_LIMIT = 64 * 1024 * 1024
#: 项目目录里找字体文件最多走这么多项，超了就当看不全
_PROJECT_WALK_LIMIT = 20000
_FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".dfont", ".afm")

_LOCK = threading.RLock()
_ORDER: OrderedDict[tuple[int, str, str], tuple[weakref.ref, int]] = OrderedDict()


class _Memo:
    def __init__(self, identity: tuple, stamp: dict) -> None:
        self.identity = identity
        self.stamp = stamp
        self.entries: dict[tuple[str, str], tuple[dict, bytes | None]] = {}


def identity(worker) -> tuple | None:
    """这条会话这一次 build 的身份；没 build 完、已死、已退役回 None。"""
    execution = getattr(worker, "last_build_execution_id", None)
    if (
        execution is None
        or not getattr(worker, "built", False)
        or getattr(worker, "_retired", False)
        or not worker.alive()
    ):
        return None
    return (getattr(worker, "generation", None), execution)


def file_state(path: Path) -> tuple:
    """这条路径此刻的样子：文件带大小、时间戳与内容摘要，目录带清单，没有就是没有。"""
    try:
        st = path.stat()
        if path.is_dir():
            return ("d", tuple(sorted(os.listdir(path))))
        digest = None
        if st.st_size <= _HASH_LIMIT:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return ("f", st.st_size, st.st_mtime_ns, st.st_ctime_ns, digest)
    except (FileNotFoundError, NotADirectoryError):
        # `MATPLOTLIBRC` 直接指向文件时，`<文件>/matplotlibrc` 这条路径不存在
        return ("n",)


def _font_dirs() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        windir = Path(os.environ.get("WINDIR") or r"C:\Windows")
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return [windir / "Fonts", local / "Microsoft" / "Windows" / "Fonts"]
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library" / "Fonts"]
    return [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        home / ".local" / "share" / "fonts",
        home / ".fonts",
    ]


def _rc_paths(root: Path, script_rel: str) -> list[Path]:
    home = Path.home()
    configs = [home / ".matplotlib", home / ".config" / "matplotlib"]
    if os.environ.get("MPLCONFIGDIR"):
        configs.append(Path(os.environ["MPLCONFIGDIR"]))
    paths = [root / "matplotlibrc", (root / script_rel).parent / "matplotlibrc"]
    if os.environ.get("MATPLOTLIBRC"):
        given = Path(os.environ["MATPLOTLIBRC"])
        paths += [given, given / "matplotlibrc"]
    for base in configs:
        paths.append(base / "matplotlibrc")
        paths.append(base / "stylelib")
        if (base / "stylelib").is_dir():
            paths += sorted((base / "stylelib").glob("*.mplstyle"))
    return paths


def _walk_fonts(top: Path, limit: int | None) -> list[Path] | None:
    """`top` 下的字体文件；走过的项数超过 `limit` 回 None。"""
    found: list[Path] = []
    seen = 0
    for folder, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "node_modules")
        seen += len(dirs) + len(files)
        if limit is not None and seen > limit:
            return None
        found += [Path(folder) / f for f in files if f.lower().endswith(_FONT_SUFFIXES)]
    return found


def environment_stamp(root: str, script_rel: str) -> tuple[dict, int] | None:
    """审计看不到的那几样（rc 与样式库在开审计前就读了、字体文件不记账）：`(指纹, 最近改动 ns)`。

    读不全回 None：只是不记，不让排版请求跟着失败。
    """
    try:
        return _environment_stamp(root, script_rel)
    except (OSError, ValueError):
        return None


def _environment_stamp(root: str, script_rel: str) -> tuple[dict, int] | None:
    base = Path(root)
    project = _walk_fonts(base, _PROJECT_WALK_LIMIT)
    if project is None:
        return None
    fonts = sorted([*project, *(f for d in _font_dirs() for f in _walk_fonts(d, None) or [])])
    stamp: dict = {}
    latest = 0
    listing = hashlib.sha256()
    for font in fonts:
        try:
            st = font.stat()
        except OSError:
            continue
        listing.update(f"{font}\0{st.st_size}\0{st.st_mtime_ns}\n".encode("utf-8", "replace"))
        latest = max(latest, st.st_mtime_ns)
    stamp["fonts"] = listing.hexdigest()
    for path in _rc_paths(base, script_rel):
        stamp[str(path)] = state = file_state(path)
        if state[0] == "f":
            latest = max(latest, state[2])
    return stamp, latest


def _current(stamp: dict) -> bool:
    env = environment_stamp(*stamp["where"])
    if env is None or env[0] != stamp["env"]:
        return False
    return all(file_state(Path(name)) == state for name, state in stamp["files"].items())


def take_stamp(worker, root: str, script_rel: str, paths: list[str]) -> dict | None:
    """会话起来之后第一次记之前拍指纹。`paths` = 这次运行依赖的全部路径（绝对或相对项目根）。
    字体 / rc 在会话起来之后动过就回 None：会话里装着的是旧的那份。"""
    env = environment_stamp(root, script_rel)
    if env is None or env[1] >= getattr(worker, "spawned_ns", 0):
        return None
    try:
        # 放副本的那个总目录是引擎自己的：别的项目建个副本它就变，不是这张图的输入
        ours = os.path.realpath(projectreplica.base_dir())
        files = {
            str(path): file_state(path)
            for path in (Path(root) / name for name in paths)
            if os.path.realpath(path) != ours
        }
    except (OSError, ValueError):
        return None
    return {"where": (root, script_rel), "env": env[0], "files": files}


def stale(worker) -> bool:
    """这条会话记过指纹、而磁盘已经对不上：记忆作废（调用方还该换掉会话，它手里装着旧数据）。"""
    memo = getattr(worker, "render_memo", None)
    if memo is None:
        return False
    if memo.identity != identity(worker):
        drop(worker)
        return False
    try:
        ok = _current(memo.stamp)
    except (OSError, ValueError):
        ok = False
    if not ok:
        drop(worker)
    return not ok


def drop(worker) -> None:
    worker.__dict__.pop("render_memo", None)


def _key(stem: str, patches: list) -> tuple[str, str]:
    return (stem, patchspec.patch_hash(patches))


def _names_font_file(patches: list) -> bool:
    """覆盖里直接点了字体文件：不记。请求给的路径这一层不去读，也就认不出它换没换内容。"""
    return any(
        isinstance(p, dict)
        and isinstance(p.get("value"), str)
        and p["value"].lower().endswith(_FONT_SUFFIXES)
        for p in patches
    )


def get(worker, stem: str, patches: list) -> dict | None:
    """记过就回那份回包（带一份刚写出的 SVG 的 `svg_path`），否则 None。**不碰会话**。"""
    with _LOCK:
        memo = getattr(worker, "render_memo", None)
        if memo is None or memo.identity != identity(worker):
            return None
        key = _key(stem, patches)
        hit = memo.entries.get(key)
        if hit is None:
            return None
        resp, svg = hit
        if (id(memo), *key) in _ORDER:
            _ORDER.move_to_end((id(memo), *key))
    out = copy.deepcopy(resp)
    if svg is not None:
        path = Path(worker.base) / f"memo-{key[1].rsplit(':', 1)[-1][:20]}-{stem[:40]}.svg"
        # 先写临时名再换上：同一份记忆可能被两个请求同时命中，直接覆盖会让另一个读到半张图
        part = path.with_name(f"{path.name}.{threading.get_ident()}.part")
        try:
            part.write_bytes(svg)
            os.replace(part, path)
        except OSError:
            part.unlink(missing_ok=True)
            return None
        out["svg_path"] = str(path)
    return out


def put(worker, stem: str, patches: list, resp: dict, new_stamp: Callable[[], dict | None]) -> None:
    """记下一次**没有警告**的真渲染。这条会话第一次记时调 `new_stamp()`；拍不出指纹就不记。"""
    now = identity(worker)
    if now is None or resp.get("warnings") or _names_font_file(patches):
        return
    memo = getattr(worker, "render_memo", None)
    if memo is None or memo.identity != now:
        stamp = new_stamp()
        if stamp is None:
            return
        memo = _Memo(now, stamp)
        worker.render_memo = memo
    svg = None
    try:
        if resp.get("svg_path") is not None:
            svg = Path(resp["svg_path"]).read_bytes()
        stored = {k: copy.deepcopy(v) for k, v in resp.items() if k != "svg_path"}
        size = len(svg or b"") + len(json.dumps(stored, default=str))
    except (OSError, ValueError, TypeError):
        return
    if size > MAX_BYTES:
        return
    key = _key(stem, patches)
    with _LOCK:
        memo.entries[key] = (stored, svg)
        _ORDER[(id(memo), *key)] = (weakref.ref(memo), size)
        _ORDER.move_to_end((id(memo), *key))
        _trim()


def _trim() -> None:
    """（须持 `_LOCK`）丢掉已经随会话没了的账，再把总量压回上限。"""
    for slot, (ref, _size) in list(_ORDER.items()):
        if ref() is None:
            del _ORDER[slot]
    total = sum(size for _ref, size in _ORDER.values())
    while total > MAX_BYTES and _ORDER:
        slot, (ref, size) = _ORDER.popitem(last=False)
        total -= size
        if (memo := ref()) is not None:
            memo.entries.pop(slot[1:], None)


def held_bytes() -> int:
    with _LOCK:
        _trim()
        return sum(size for _ref, size in _ORDER.values())
