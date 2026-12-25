"""在项目副本里跑时，把存图推迟到真有人要看那个文件（ADR 0255 第二期）。

存一张 600 dpi 的多面板图要一秒多，而绝大多数脚本存完就结束，副本里的图又不放回项目——没人看就不必画。
这里只管「什么时候必须画」：调用方交来一个补画的闭包（用保存那一刻的快照，不是此刻的图），下面任何一件事发生**之前**按原顺序补齐：

* Python 层碰了副本里的路径：打开、列目录、改名、删除（审计事件），查存在 / 大小 / 时间（`os.stat` 一族不发审计事件，另包一层）；
* 起了别的程序，或用 `ctypes` 载入动态库——之后它读什么看不见；
* 载入了**不认识的编译扩展**：它可能绕过 Python 直接读文件（`cv2.imread`）。

脚本先前打开过的文件不推迟：它可能还拿着句柄，从句柄里读不经过任何路径操作，看不见。

认不准的一律补画：多画只是慢，漏画脚本就读不到自己刚存的图。纯标准库。
"""

from __future__ import annotations

import os
import sys
import threading
from contextlib import contextmanager

#: 自带编译扩展、但自己不会按路径去读图片文件的包（经 Python 的 `open` 读的不算，审计事件看得见）。
#: 刻意不列：`cv2`、`fitz`、`rasterio`、`pyvips`……不在这里 = 当场存
_KNOWN = frozenset(
    """
    PIL contourpy kiwisolver matplotlib uharfbuzz fontTools
    numpy pandas pyarrow scipy sklearn statsmodels skimage bottleneck numexpr numba llvmlite
    h5py netCDF4 cftime shapely pyproj
    charset_normalizer markupsafe yaml psutil
    """.split()
)
#: `lxml` 能按路径解析 SVG，可字体库 `fontTools` 会顺带载入它：只被下面这些包引用时不算脚本要用
_LXML_CARRIERS = frozenset({"lxml", "fontTools", "openpyxl"})
_SPAWN = (
    "subprocess.Popen",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.startfile",
    "os.fork",
    "os.forkpty",
    "ctypes.dlopen",
    "ctypes.dlsym",
)
#: 事件 → 路径参数的下标
_PATHS = {
    "open": (0,),
    "os.listdir": (0,),
    "os.scandir": (0,),
    "os.walk": (0,),
    "os.fwalk": (0,),
    "os.chdir": (),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.link": (0, 1),
    "os.mkdir": (0,),
    "os.remove": (0,),
    "os.rename": (0, 1),
    "os.rmdir": (0,),
    "os.symlink": (0, 1),
    "os.truncate": (0,),
    "os.utime": (0,),
    "glob.glob": (0,),
    "glob.glob/2": (0,),
    "shutil.copyfile": (0, 1),
    "shutil.move": (0, 1),
    "shutil.rmtree": (0,),
    "shutil.make_archive": (0, 2),
    "sqlite3.connect": (0,),
}
_STAT_OS = ("stat", "lstat", "access", "readlink")
_STAT_PATH = ("exists", "lexists", "isfile", "isdir", "islink", "getsize", "getmtime")

_root: str | None = None
_pending: list = []
_lock = threading.RLock()
_busy = threading.local()
_installed = False
#: 已看过的模块名：每次存图只看新增的
_seen: set[str] = set()
_trusted = True
#: 本次运行里打开过的：规范路径，和打开时已存在的文件的 (设备, inode)（经硬链接、别名打开的也认得出）
_opened: set = set()
#: 待补画的快照（按身份去重）最多留这么多字节，超出就先补齐
MAX_HELD_BYTES = 128 * 1024 * 1024
_held: dict[int, int] = {}
_real_stat = os.stat


def _is_extension(module) -> bool:
    file = getattr(module, "__dict__", {}).get("__file__")
    return isinstance(file, str) and file.lower().endswith((".so", ".pyd", ".dylib"))


def _stdlib_or_known(name: str) -> bool:
    top = name.partition(".")[0]
    return top in _KNOWN or top in sys.stdlib_module_names or top.startswith("_tavotto")


def _lxml_in_use() -> bool:
    """除顺带载入它的包之外，还有没有模块引用着 `lxml`。"""
    parts = {id(m) for n, m in list(sys.modules.items()) if n.partition(".")[0] == "lxml"}
    if not parts:
        return False
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] in _LXML_CARRIERS:
            continue
        space = getattr(module, "__dict__", None)
        if type(space) is dict and any(
            id(v) in parts or str(getattr(type(v), "__module__", "")).startswith("lxml")
            for v in list(space.values())
        ):
            return True
    return False


def _modules_trusted() -> bool:
    global _trusted
    if _trusted:
        for name in [n for n in list(sys.modules) if n not in _seen]:
            _seen.add(name)
            if name.partition(".")[0] == "lxml":
                continue
            if not _stdlib_or_known(name) and _is_extension(sys.modules.get(name)):
                _trusted = False
                break
    return _trusted


def _inside(path) -> bool:
    """`path` 是不是落在副本里；认不出来的（文件描述符、怪类型）当成是。"""
    if isinstance(path, int):
        return False  # 描述符：它是经 `open` 来的，那时已经看过
    try:
        full = os.path.normcase(os.path.abspath(os.fsdecode(path or ".")))
    except (TypeError, ValueError, OSError):
        return True
    return full == _root or full.startswith(_root + os.sep) or _root.startswith(full + os.sep)


def begin(root) -> None:
    """一次脚本执行开始。`root` 为空 = 不在副本里跑，整个关掉。"""
    global _root, _trusted
    with _lock:
        _pending.clear()
        _held.clear()
        _opened.clear()
        _trusted = True
        _root = os.path.normcase(os.path.abspath(root)) if root else None
    if root:
        _install()


def finish() -> int:
    """脚本跑完：没人看的不画了。回省下几次。"""
    global _root
    with _lock:
        dropped = len(_pending)
        _pending.clear()
        _held.clear()
        _opened.clear()
        _root = None
    return dropped


def _keys(path) -> list:
    """一个文件的几种认法：规范路径，存在的话再加 (设备, inode)。"""
    out: list = [os.path.normcase(os.path.realpath(os.fsdecode(path)))]
    try:
        st = _real_stat(path)
    except (OSError, ValueError):
        return out
    return [*out, (st.st_dev, st.st_ino)] if st.st_ino else out


def allows(target, size: int) -> bool:
    """存到 `target` 的这张图推迟得了吗，`size` 是它快照的字节数。只看不动：调用方据此决定要不要试画。"""
    if _root is None or size > MAX_HELD_BYTES or not _modules_trusted() or _lxml_in_use():
        return False
    with _lock, quiet():
        return _opened.isdisjoint(_keys(target))


def defer(render, target, mark: int, size: int) -> bool:
    """记下一次存到 `target` 的图。快照由 `render` 握着，这里只知道它的标识与大小：同一份存成几种格式只算一次。
    回 False = 这次推迟不得，调用方当场画。"""
    if not allows(target, size):
        return False
    with _lock:
        if mark not in _held and sum(_held.values()) + size > MAX_HELD_BYTES:
            flush(force=True)
        _held[mark] = size
        _pending.append(render)
    return True


@contextmanager
def quiet():
    """引擎自己在 savefig 里核对路径，不算有人要看图。"""
    outer = getattr(_busy, "on", False)
    _busy.on = True
    try:
        yield
    finally:
        _busy.on = outer


@contextmanager
def saving():
    """引擎正在替脚本当场存图：它打开的文件存完就关，不算脚本手里的句柄。"""
    outer = getattr(_busy, "saving", False)
    _busy.saving = True
    try:
        yield
    finally:
        _busy.saving = outer


def flush(*, force: bool = False) -> None:
    """按原顺序补齐。补画自己碰文件不再触发；某一张画不出来只记一行，不替脚本抛一个它没做过的操作的错。"""
    if not _pending or (getattr(_busy, "on", False) and not force):
        return
    with _lock, quiet():
        while _pending:
            try:
                _pending.pop(0)()
            except Exception as exc:  # noqa: BLE001
                print(f"[deferredsave] 补存没有写成: {type(exc).__name__}", file=sys.stderr)
        _held.clear()


def _hook(event, args) -> None:
    if _root is None or getattr(_busy, "on", False):
        return
    if event == "open" and not getattr(_busy, "saving", False) and not isinstance(args[0], int):
        try:
            _opened.update(_keys(args[0]))
        except (TypeError, ValueError, OSError):
            pass
    if not _pending:
        return
    if event in _SPAWN:
        flush()
    elif event == "import":
        # 第二个参数是扩展模块的文件名；纯 Python 模块为空
        name = str(args[0]) if args else ""
        # `lxml` 由下一次存图时看谁在引用；已经推迟的这里先补上，不去猜是谁载入的
        if len(args) > 1 and args[1] and not _stdlib_or_known(name):
            flush()
    elif event in _PATHS and _root is not None:
        if any(i < len(args) and _inside(args[i]) for i in _PATHS[event]):
            flush()


def _watch(func):
    def call(*args, **kwargs):
        if _pending and not getattr(_busy, "on", False) and _root is not None:
            path = args[0] if args else kwargs.get("path", kwargs.get("filename"))
            if _inside(path):
                flush()
        return func(*args, **kwargs)

    call.__name__ = getattr(func, "__name__", "call")
    call.__doc__ = func.__doc__
    call.__wrapped__ = func
    return call


def _install() -> None:
    global _installed
    if _installed:
        return
    _installed = True
    sys.addaudithook(_hook)
    follow = os.supports_follow_symlinks
    fd = os.supports_fd
    for module, names in ((os, _STAT_OS), (os.path, _STAT_PATH)):
        for name in names:
            real = getattr(module, name, None)
            if real is None:
                continue
            wrapped = _watch(real)
            setattr(module, name, wrapped)
            # 标准库拿函数对象查能力（`shutil`、`os.fwalk`）
            for table in (follow, fd, os.supports_dir_fd, os.supports_effective_ids):
                if real in table:
                    table.add(wrapped)
    # Python 3.10 的 `pathlib` 载入时就把 `os.stat` 存成了自己的一份，上面包的那层它看不见
    accessor = getattr(sys.modules.get("pathlib"), "_NormalAccessor", None)
    for name in _STAT_OS:
        real = getattr(accessor, name, None)
        if real is not None:
            setattr(accessor, name, staticmethod(_watch(real)))
