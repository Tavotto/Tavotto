"""用户级持久配置与可写数据目录（纯标准库，Flask 父进程 import）。

配置目录（最近项目、每项目设置、CLI 路径等用户级偏好）：
  macOS   ~/Library/Application Support/Tavotto/config.json
  Linux   $XDG_CONFIG_HOME/tavotto/config.json（缺省 ~/.config/tavotto/）
  Windows %APPDATA%/Tavotto/config.json

数据目录（渲染缓存、布局、AI 快照、原图备份等运行时产物）：
  macOS   ~/Library/Application Support/Tavotto/
  Linux   $XDG_DATA_HOME/tavotto/（缺省 ~/.local/share/tavotto/）
  Windows %LOCALAPPDATA%/Tavotto/

测试版（ADR 0234）目录名是 `Tavotto Beta`（Linux `tavotto-beta`），与正式版各用各的；唯一共用的是授权目录。

装成 pip 包后 site-packages 不可写，运行时产物一律落在数据目录；
测试可用 TAVOTTO_CONFIG_DIR / TAVOTTO_DATA_DIR 分别重定向。
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from . import atomicio, brand, filelock, projectroot

RECENT_KEEP = 20
#: 收藏的项目上限：收藏是用户手工挑的，远少于这个数；封顶只为挡住坏请求把配置撑大
PINNED_KEEP = 50


#: 跨进程锁文件名（`config_dir()` 下）；`.lock` 后缀：诊断包与数据搬迁据此跳过它
LOCK_FILENAME = "config.lock"
#: 等跨进程锁的上限（秒）
LOCK_TIMEOUT_S = 5.0


class ConfigBusy(OSError):
    """要求跨进程独占的写拿不到锁文件锁：什么都没写。"""


class ConfigChanged(OSError):
    """读与写之间 `config.json` 被别的进程改过：什么都没写。"""


class _ConfigLock:
    """`config.json` 读-改-写的锁：线程锁 + 跨进程文件锁（桌面与插件的 MCP 进程写的是同一份配置）。**不可重入**。

    文件锁拿不到（文件系统不支持、等待超时）时普通写照旧只有进程内互斥——设置整体存不了比偶发丢更新更坏；
    必须独占的写看 `shared`，为假就不写（`update_project_settings(exclusive=True)`）。"""

    def __init__(self) -> None:
        self._thread = threading.Lock()
        self._fd: int | None = None
        #: 此刻是否持着跨进程锁（只在持锁期间读）
        self.shared = False

    def __enter__(self) -> _ConfigLock:
        self._thread.acquire()
        try:
            path = config_dir().resolve() / LOCK_FILENAME
            deadline = time.monotonic() + LOCK_TIMEOUT_S
            self._fd = filelock.acquire_file_lock(path, deadline)
        except OSError:
            self._fd = None
        except BaseException:
            self._thread.release()
            raise
        self.shared = self._fd is not None
        return self

    def __exit__(self, *exc: object) -> None:
        fd, self._fd = self._fd, None
        self.shared = False
        try:
            if fd is not None:
                filelock.release_file_lock(fd)
        finally:
            self._thread.release()


_LOCK = _ConfigLock()

#: 「这个卷大小写敏感吗」的探测结果，按绝对路径缓存（探测要 stat，而问它的
#: 那两个地方在热路径上）。
_CASEFOLD_CACHE: dict[str, bool] = {}


def _casefold_default() -> bool:
    """探不动时的兜底：Windows 与 macOS 的默认文件系统都是大小写不敏感的。"""
    return os.name == "nt" or sys.platform == "darwin"


def path_is_case_insensitive(path: str | Path) -> bool:
    """`path` 所在的卷是不是**大小写不敏感**（用于把路径归一化成项目身份）。

    **不能按 `os.name` 判。** macOS 默认的 APFS/HFS+ 同样是大小写不敏感、
    大小写保留的，而那里 `os.name` 是 `"posix"`；Linux 上也可能挂着
    exFAT/NTFS。按平台硬编码的后果是：同一个图库用不同大小写的路径打开两次
    （从 Finder 拖进来一次、从「最近项目」里手输一次就够）会被当成**两个
    互不知情的项目**——各自的 worker 池、各自的 `baked_overrides/<项目id>.json`
    写回基线，用户在一边做的事另一边完全看不见。
    `Path.resolve()` 在 POSIX 上只解析符号链接与 `.`/`..`，不会向文件系统
    问「规范大小写是什么」，所以它救不了这件事。

    探测法：把路径最后一段的大小写整体翻转，看是否仍指向同一个 inode。
    路径不存在就向上找最近的存在的祖先；实在探不动（没有字母、权限不够）
    按平台惯例兜底。
    """
    key = os.path.abspath(os.fspath(path))
    cached = _CASEFOLD_CACHE.get(key)
    if cached is not None:
        return cached

    result = _casefold_default()
    probe = key
    while probe:
        parent = os.path.dirname(probe)
        head, tail = os.path.split(probe)
        flipped = tail.swapcase()
        # 只有「存在」且「最后一段里有字母可翻」的祖先才探得动。
        # 两个条件缺一就继续往上走，**不能就此认定平台默认值**：
        # `/Volumes/CaseSensitive/Foo/123` 的末段全是数字，翻不动，
        # 而在 macOS 上兜底会说「不敏感」，于是 `/Foo/123` 与 `/foo/123`
        # 共用一个项目 id、一个 worker 池、一份写回基线——它们是两个目录。
        if flipped != tail and os.path.exists(probe):
            try:
                st = os.stat(probe)
                other = os.path.join(head, flipped)
                result = os.path.exists(other) and os.path.samestat(st, os.stat(other))
                break
            except OSError:
                pass  # 权限/竞态：换上一层再试
        if parent == probe:  # 到根了，只能用兜底值
            break
        probe = parent
    _CASEFOLD_CACHE[key] = result
    return result


def normalize_path_identity(path: str | Path) -> str:
    """把路径变成**项目身份**用的规范串：大小写不敏感的卷上统一小写。

    `app._project_id()` 与 `pool._norm_dir()` 必须用同一份判断，否则一个
    认为是同一个项目、另一个认为是两个，池与写回基线当场对不上。
    """
    text = os.fspath(path)
    return text.lower() if path_is_case_insensitive(text) else text


class RealUserDirInTest(RuntimeError):
    """测试进程走到了真实用户的配置 / 数据目录（见 `_refuse_real_user_dir_under_test`）。"""


def _under_pytest() -> bool:
    """这个进程是 pytest 进程吗。主语是**本进程**：`sys.modules` 里有 pytest 才算（产品自己从不 import 它）；
    `PYTEST_CURRENT_TEST` 只在用例运行期间由 pytest 设置，两者取其一，覆盖「收集期」与「用例期」。"""
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ


def _temp_roots() -> list[Path]:
    roots: list[Path] = []
    for raw in (
        tempfile.gettempdir(),
        os.environ.get("TMPDIR"),
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
    ):
        if not raw:
            continue
        for cand in (Path(raw), Path(raw).resolve()):
            if cand not in roots:
                roots.append(cand)
    return roots


def _refuse_real_user_dir_under_test(path: Path, var: str) -> Path:
    """测试进程里，**没有**环境变量覆盖、落到平台默认位置的配置 / 数据目录必须在系统临时目录下，否则直接失败。

    为什么放在产品里：测试隔离原本全靠 `tests/conftest.py` 在 collection 前把 `TAVOTTO_CONFIG_DIR` /
    `TAVOTTO_DATA_DIR` 钉到临时目录；测试文件被拷到仓库外跑、`--noconftest`、换了 rootdir，conftest 就没加载，
    `touch_recent` 之类照样写进开发机上**真实**的 `~/Library/Application Support/Tavotto/config.json`
    （#2869：正式版「最近项目」里满是 pytest / tmp 目录）。守卫跟着进程走、不跟着 conftest 走。
    用例自己把 HOME / LOCALAPPDATA 等改到临时目录再走默认分支是合法的（路径落在临时根下就放行）。
    只对 pytest 进程生效；开发者自己 `./run.sh` / 脚本直跑不在此列（不改产品行为）。
    """
    if not _under_pytest():
        return path
    probe = Path(os.path.abspath(path))
    for root in _temp_roots():
        if probe == root or root in probe.parents:
            return path
    raise RealUserDirInTest(
        f"测试进程要使用真实的用户目录 {path}（{var} 没设）。测试必须把 TAVOTTO_CONFIG_DIR 与 TAVOTTO_DATA_DIR "
        "一并指到临时目录——只设一个不够：macOS 上配置目录不跟着 TAVOTTO_DATA_DIR 走。"
    )


def config_dir() -> Path:
    override = os.environ.get("TAVOTTO_CONFIG_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / brand.app_dir_name()
    elif os.name == "nt":
        path = Path(os.environ.get("APPDATA", str(Path.home()))) / brand.app_dir_name()
    else:
        base = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
        path = Path(base) / brand.app_dir_name(lower=True)
    return _refuse_real_user_dir_under_test(path, "TAVOTTO_CONFIG_DIR")


def config_path() -> Path:
    return config_dir() / "config.json"


def data_dir(*, channel: str | None = None) -> Path:
    """可写数据根目录（运行时产物）。macOS 上与配置目录同址，符合平台惯例。

    目录名按产品通道（ADR 0234）；`channel` 只给两版共用的授权目录用（`license._store_dir` 固定取正式版那份）。"""
    override = os.environ.get("TAVOTTO_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / brand.app_dir_name(channel)
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        path = Path(base or Path.home()) / brand.app_dir_name(channel)
    else:
        base = os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
        path = Path(base) / brand.app_dir_name(channel, lower=True)
    return _refuse_real_user_dir_under_test(path, "TAVOTTO_DATA_DIR")


def data_path(*parts: str) -> Path:
    """数据目录下的子路径（只拼路径，不建目录——写入方各自 mkdir）。"""
    return data_dir().joinpath(*parts)


def _defaults() -> dict:
    return {
        "recent_projects": [],
        "pinned_projects": [],
        "projects": {},
        "ai": {},
        "updates": {},
        "worker": {},
        "telemetry": {},
    }


def load() -> dict:
    """读配置；缺失/损坏一律回默认值（损坏文件不覆盖，等下次 save）。"""
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _defaults()
    if not isinstance(data, dict):
        return _defaults()
    out = _defaults()
    if isinstance(data.get("recent_projects"), list):
        out["recent_projects"] = [
            e
            for e in data["recent_projects"]
            if isinstance(e, dict) and isinstance(e.get("path"), str)
        ]
    # 收藏（左栏「工作区」抽屉）：与最近列表同形状、同一道过滤。**必须在这里显式
    # 收下**，理由同下面的 telemetry：漏掉它，任何一次 save() 都会把收藏抹掉。
    if isinstance(data.get("pinned_projects"), list):
        out["pinned_projects"] = [
            e
            for e in data["pinned_projects"]
            if isinstance(e, dict) and isinstance(e.get("path"), str)
        ]
    if isinstance(data.get("projects"), dict):
        out["projects"] = data["projects"]
    if isinstance(data.get("ai"), dict):
        out["ai"] = data["ai"]
    if isinstance(data.get("updates"), dict):
        out["updates"] = data["updates"]
    if isinstance(data.get("worker"), dict):
        out["worker"] = data["worker"]
    # 匿名遥测的同意态与随机 install_id（engine/telemetry.py 是唯一读写方）。
    # **必须在这里显式收下**：load() 是白名单式的，漏一个键就等于每次 save()
    # 都把它抹掉——表现是「同意了，但下次启动又来问一遍」。
    if isinstance(data.get("telemetry"), dict):
        out["telemetry"] = data["telemetry"]
    # 实验开关（默认全关）：只在文件里真有这一段时才出现，缺省的 load() 形状一字不变。
    # 同样要显式收下，否则任何一次 save() 都会把用户打开的开关抹掉。
    if isinstance(data.get("experiments"), dict):
        out["experiments"] = data["experiments"]
    return out


def experiment_enabled(name: str) -> bool:
    """实验开关：只认显式的 `True`（字符串 "true"、1 都不算），缺省 / 损坏一律关。"""
    experiments = load().get("experiments")
    return isinstance(experiments, dict) and experiments.get(name) is True


def origin_projects_enabled() -> bool:
    """能不能打开 Origin 工程：1.1.0 默认关（维护者 2026-12-26：下一版再发）。

    关着时 `.opju` / `.opj` 与 1.0.3 一样当作不认识的文件，界面上没有任何 Origin 入口。
    `TAVOTTO_ORIGIN_PROJECTS=1`（测试与内部构建）或 `config.experiments.origin_projects: true` 打开。"""
    return os.environ.get("TAVOTTO_ORIGIN_PROJECTS") == "1" or experiment_enabled("origin_projects")


def save(cfg: dict) -> None:
    """临时文件 + replace 原子落盘；目录不存在自动创建。

    **只在 `transaction()` 里调**（本模块内的函数已经持着 `_LOCK`）：别的模块直接
    load → 改 → save 的话，两个写入方交错就是丢更新（`tests/test_config_transaction.py`
    有结构门禁）。临时文件名每次唯一：万一有漏网的并发写入，也不会互相删掉对方的
    `.tmp`、把一次 replace 变成 FileNotFoundError。
    """
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = config_path()
    fd, tmp_name = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=d)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(cfg, ensure_ascii=False, indent=1))
        atomicio.retry_windows_replace(lambda: tmp.replace(p))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def transaction() -> Iterator[dict]:
    """读-改-写 `config.json` 的**唯一入口**：所有写配置的模块共用 `_LOCK`。

    以前 updater / telemetry 各持各的模块锁再 `load()` → `save()`，与本模块的收藏、
    最近列表写入互不排斥：交错时后写的一方用自己读到的旧快照整份覆盖，另一方的改动
    丢失、却已经对调用方报了成功（Codex #550）。块内拿到的 dict 就是要写回的那份；
    块里抛异常则什么都不写。
    """
    with _LOCK:
        cfg = load()
        yield cfg
        save(cfg)


def touch_recent(path: str, name: str | None = None) -> None:
    """把项目提到最近列表首位（读-改-写持锁）。"""
    with _LOCK:
        cfg = load()
        path = str(Path(path))
        entry = {
            "path": path,
            "name": name or Path(path).name,
            "last_opened": int(time.time() * 1000),
        }
        cfg["recent_projects"] = (
            [entry] + [e for e in cfg["recent_projects"] if e["path"] != path]
        )[:RECENT_KEEP]
        save(cfg)


def remove_recent(path: str) -> bool:
    """从最近列表移除（不动磁盘上的项目内容）。"""
    with _LOCK:
        cfg = load()
        kept = [e for e in cfg["recent_projects"] if e["path"] != str(Path(path))]
        removed = len(kept) != len(cfg["recent_projects"])
        if removed:
            cfg["recent_projects"] = kept
            save(cfg)
        return removed


def recent_projects() -> list[dict]:
    return load()["recent_projects"]


def pinned_projects() -> list[dict]:
    """收藏的项目，按用户排的顺序。与最近列表互相独立：从最近列表移除不取消收藏。"""
    return load()["pinned_projects"]


PINNED_OPS = ("add", "remove", "move")


class PinnedFullError(Exception):
    """收藏已满 `PINNED_KEEP` 条还要 add：说出来，而不是回 200 假装加上了。"""


def edit_pinned(
    op: str, path: str, *, delta: int | None = None, to_path: str | None = None
) -> list[dict]:
    """对收藏列表做**一个操作**，在锁里对照此刻存着的那份执行，回新列表。

    不收整张列表：整张替换的 payload 是客户端从它看到的那份算出来的，两个标签页
    （或一个标签页里排着队的两次操作）各自从旧列表出发，后到的就把先到的盖掉；
    排序按下标排队也会移错项（Codex #550）。这里一律按**路径**认对象、执行时才查
    当前位置，所以操作可以交错、可以重放：

    * `add`：不在就追加到末尾（已在 = 什么都不做；满 `PINNED_KEEP` 条抛 `PinnedFullError`）；
    * `remove`：在就删（不在 = 什么都不做）；
    * `move`：`delta` 相对挪（±N，夹在两端），或 `to_path` 挪到那一条此刻的位置；
      任一方不在列表里 = 什么都不做。

    名字沿用已有的记录（收藏里的 → 最近列表里的 → 目录名）。不动磁盘上的项目内容，
    也不检查目录在不在——失效的收藏照样留着，由界面标出来、让用户自己取消。
    """
    if op not in PINNED_OPS:
        raise ValueError(op)
    path = str(Path(path))
    with _LOCK:
        cfg = load()
        items = list(cfg["pinned_projects"])
        paths = [e["path"] for e in items]
        if op == "add":
            if path in paths:
                return items
            if len(items) >= PINNED_KEEP:
                raise PinnedFullError(PINNED_KEEP)
            known = {
                e["path"]: e.get("name")
                for e in cfg["recent_projects"] + items
                if isinstance(e.get("name"), str)
            }
            items.append({"path": path, "name": known.get(path) or Path(path).name})
        elif op == "remove":
            if path not in paths:
                return items
            items = [e for e in items if e["path"] != path]
        else:
            if path not in paths:
                return items
            src = paths.index(path)
            if to_path is not None:
                target = str(Path(to_path))
                if target not in paths:
                    return items
                dst = paths.index(target)
            else:
                dst = max(0, min(len(items) - 1, src + (delta or 0)))
            if dst == src:
                return items
            moved = items.pop(src)
            items.insert(dst, moved)
        cfg["pinned_projects"] = items
        save(cfg)
        return items


def last_project() -> str | None:
    recent = recent_projects()
    return recent[0]["path"] if recent else None


def project_settings(path: str) -> dict:
    """每项目设置（写回权限 / 备份目录等）；缺省全空 dict。"""
    return load()["projects"].get(str(Path(path)), {})


def set_project_settings(path: str, patch: dict) -> dict:
    with _LOCK:
        cfg = load()
        key = str(Path(path))
        merged = {**cfg["projects"].get(key, {}), **patch}
        # 置 None 的键视为清除
        merged = {k: v for k, v in merged.items() if v is not None}
        cfg["projects"][key] = merged
        save(cfg)
        return merged


def _raw_config() -> bytes | None:
    try:
        return config_path().read_bytes()
    except FileNotFoundError:
        return None


def update_project_settings(
    path: str, fn: Callable[[dict], dict], *, exclusive: bool = False
) -> dict:
    """某个项目设置的**事务式**读-改-写：在 `_LOCK` 里 load → `fn(该项目设置的拷贝)` 返回 patch → 合并 → 原子落盘。

    需要「先读再据此改」的写入（记住 / 撤销授权记录）必须走这里，不要 `project_settings()` 读一份再
    `set_project_settings()` 写回——两步之间的另一个写入（如 `set_mode` 清掉记录）会被盖回来。
    `fn` 持锁运行：不许调 config 里会取 `_LOCK` 的函数；patch 里值为 None 的键被删掉。

    `exclusive=True`：拿不到跨进程锁抛 `ConfigBusy`；落盘前配置与读到的不是同一份字节（有不认这把锁的旧版本在写）
    抛 `ConfigChanged`。两种都一个字节不写。"""
    with _LOCK:
        if exclusive and not _LOCK.shared:
            raise ConfigBusy("settings lock unavailable")
        before = _raw_config() if exclusive else None
        cfg = load()
        key = str(Path(path))
        current = dict(cfg["projects"].get(key, {}))
        patch = fn(copy.deepcopy(current))
        merged = {k: v for k, v in {**current, **patch}.items() if v is not None}
        cfg["projects"][key] = merged
        if exclusive and _raw_config() != before:
            raise ConfigChanged("settings changed while writing")
        save(cfg)
        return merged


def drop_project_settings(path: str) -> bool:
    """删掉一个项目路径名下的整条项目设置（新手引导副本关掉时用：副本用后即弃，它的设置不该留在配置里）；
    回删了没有。别的项目一概不碰。"""
    with _LOCK:
        cfg = load()
        if cfg["projects"].pop(str(Path(path)), None) is None:
            return False
        save(cfg)
        return True


#: 素材区的视图范围（ADR 0184 §三）：`folder` = 整个文件夹（缺省、今天的行为）；`scripts` = 只看这些脚本的图
VIEW_SCOPE_MODES = ("folder", "scripts")
#: 范围里最多记多少个脚本（超出丢最早加进来的）：一个文件夹里真用到的脚本不会这么多，上限只防配置无界增长
VIEW_SCOPE_MAX_SCRIPTS = 64


def _clean_view_scope(raw) -> dict:
    """配置里存的范围 → 规整形状；坏的 / 缺的一律 `folder`（宁可多显示，不凭空藏图）。"""
    if not isinstance(raw, dict) or raw.get("mode") != "scripts":
        return {"mode": "folder", "scripts": []}
    scripts = raw.get("scripts")
    if not isinstance(scripts, list):
        scripts = []
    clean = [s for s in scripts if isinstance(s, str) and s and s == s.strip()]
    return {"mode": "scripts", "scripts": clean[-VIEW_SCOPE_MAX_SCRIPTS:]}


def view_scope(path: str) -> dict:
    """项目的视图范围 `{mode, scripts}`。"""
    return _clean_view_scope(project_settings(path).get("view_scope"))


def set_view_scope(
    path: str, *, mode: str, add_script: str | None = None, only_if_scripts: bool = False
) -> dict:
    """改项目的视图范围（读-改-写持锁），回改后的范围。

    * `mode="folder"`：回到整个文件夹，脚本表清空；
    * `mode="scripts"`：只看脚本的图；`add_script` 给了就加进脚本表（已在表里则挪到末尾）；
    * `only_if_scripts=True`：此刻是 `folder` 就什么都不改、原样回（判断与改在同一把锁里）。
    """
    if mode not in VIEW_SCOPE_MODES:
        raise ValueError(f"view scope mode: {mode!r}")
    with _LOCK:
        cfg = load()
        key = str(Path(path))
        settings = dict(cfg["projects"].get(key, {}))
        if only_if_scripts and _clean_view_scope(settings.get("view_scope"))["mode"] != "scripts":
            return _clean_view_scope(settings.get("view_scope"))
        if mode == "folder":
            scope = {"mode": "folder", "scripts": []}
        else:
            scope = _clean_view_scope(settings.get("view_scope"))
            scope["mode"] = "scripts"
            if add_script and add_script == add_script.strip():
                scope["scripts"] = [s for s in scope["scripts"] if s != add_script] + [add_script]
                scope["scripts"] = scope["scripts"][-VIEW_SCOPE_MAX_SCRIPTS:]
        settings["view_scope"] = scope
        cfg["projects"][key] = settings
        save(cfg)
        return scope


def add_view_scope_script(path: str, script: str) -> dict:
    """运行了一个脚本：范围是 `scripts` 时把它加进脚本表；`folder` 时什么都不改（整个文件夹本来就都看得见）。"""
    return set_view_scope(path, mode="scripts", add_script=script, only_if_scripts=True)


#: 项目内的 Tavotto 收纳目录名（画布 / 导出 / 版本历史都在里面）
PROJECT_STORE_DIRNAME = "tavottofile"


def project_store_dir(project: str | Path) -> Path:
    """`<项目>/tavottofile/` —— 与该项目相关的 Tavotto 文件统一收纳处。"""
    return Path(project) / PROJECT_STORE_DIRNAME


def project_export_location(project: str | Path) -> Path:
    """项目导出目录**应该**在哪（项目设置优先）。只算路径、不建目录：给「先预览、什么都不写」的入口用。"""
    configured = project_settings(str(project)).get("export_dir")
    if configured:
        return Path(configured).expanduser()
    return project_store_dir(project) / "export"


def project_export_dir(project: str | Path | None, fallback: Path | None = None) -> Path:
    """项目的导出目录（项目设置可覆盖）。**规则的唯一出处**。

    缺省 `<项目>/tavottofile/export/`——成图要交给投稿/合作者，跟着项目走才
    找得到。项目目录建不出来（只读、网络盘）退回 `fallback`；没有项目
    （纯文字/形状导出）也用它。`fallback` 不给时是数据目录的 exports/。

    Flask 的 `app.project_export_dir()` 与 Codex 插件的 MCP server 都调这里：
    两条入口各写一份的话，用户会在两个地方找同一张图。**`fallback` 是参数而
    不是就地取常量**：app 侧的 `EXPORT_DIR` 是模块级常量，测试会 monkeypatch
    它，读死在这里会让那些用例静默写到真实数据目录。
    """
    fallback = fallback if fallback is not None else data_path("exports")
    if project is None:
        return fallback
    store = project_export_location(project)
    if project_settings(str(project)).get("export_dir"):
        return store
    try:
        # 项目文件夹被改名 / 挪走时不能把它（连同 `tavottofile/export`）重建出来：守卫抛的是 OSError，退回兜底目录
        projectroot.mkdirs(store)
        return store
    except OSError:
        return fallback


def worker_python() -> str | None:
    """用户指定或 Tavotto 自建的渲染解释器（绝对路径）。"""
    return (load().get("worker") or {}).get("python") or None


def environment_adoption() -> str:
    """全局设置里的环境采用模式（`worker.environment_adoption`，原样字符串；没设回空串）。判读归
    `projectenv.adoption_mode()`（环境变量优先，认不出的值按默认）。"""
    return str((load().get("worker") or {}).get("environment_adoption") or "")


def set_worker_python(path: str | None, *, only_if_unset: bool = False) -> bool:
    """保存选择。自动安装仅在同一写锁内确认没有其他选择时写入。"""
    with _LOCK:
        cfg = load()
        worker = dict(cfg.get("worker") or {})
        if only_if_unset and worker.get("python"):
            return worker["python"] == path
        if path:
            worker["python"] = str(path)
        else:
            worker.pop("python", None)
        cfg["worker"] = worker
        save(cfg)
        return True


def ai_settings() -> dict:
    """AI 的用户级设置整份（第三方接口记录、每 Agent 设置……）。

    **只有 `engine/ai_providers.py` 与本模块的 Agent 助手该直接用它**：
    这份里躺着密钥，任何面向前端的形状都得自己挑字段。
    """
    return load()["ai"]


#: 旧版按 CLI 名分开存的自定义路径键（`codex_path` / `claude_path`）。
#: 迁移规则写成正则而不是列举两个名字：新增第四个 Agent 时这里不用再改，
#: 而漏改的表现是「用户存好的路径在升级后凭空消失」。
_AI_LEGACY_PATH_RE = re.compile(r"^([a-z0-9][a-z0-9_-]*)_path$")


def _migrate_ai_agents() -> None:
    """一次性把 `ai.<agent>_path` 迁进 `ai.agents.<agent>.path_override`。

    迁完**立刻删掉旧键**：两份权威并存的话，一边改路径另一边不知道，
    下次探测用哪份全看读取顺序。写入走既有的原子落盘（临时文件 + replace）。
    """
    with _LOCK:
        cfg = load()
        ai = dict(cfg.get("ai") or {})
        legacy = [k for k in ai if _AI_LEGACY_PATH_RE.match(k)]
        if not legacy:
            return
        raw = ai.get("agents")
        agents = (
            {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}
            if isinstance(raw, dict)
            else {}
        )
        for key in legacy:
            agent_id = _AI_LEGACY_PATH_RE.match(key).group(1)
            value = ai.pop(key)
            # 新结构已经有这个 Agent 时，旧键只是残留——丢掉，不覆盖新的
            if agent_id in agents:
                continue
            rec: dict = {}
            if isinstance(value, str) and value.strip():
                rec["path_override"] = value.strip()
            agents[agent_id] = rec
        ai["agents"] = agents
        cfg["ai"] = ai
        save(cfg)


def ai_agent_settings() -> dict:
    """每个编码 Agent 的用户级设置：`{agent_id: {path_override?, enabled?}}`。

    `enabled` 缺席 = 用户从没表过态（语义见 `ai_bridge.capabilities`）；
    不认识的 agent_id 原样留着——插件化以后降级回旧版不该丢用户的设置。
    """
    raw = load().get("ai") or {}
    if any(_AI_LEGACY_PATH_RE.match(k) for k in raw):
        _migrate_ai_agents()
        raw = load().get("ai") or {}
    agents = raw.get("agents")
    if not isinstance(agents, dict):
        return {}
    return {str(k): dict(v) for k, v in agents.items() if isinstance(v, dict)}


def set_ai_agent_settings(agent_id: str, patch: dict) -> dict:
    """写一个 Agent 的设置；值为 None = 清除该键（回到默认语义）。"""
    ai_agent_settings()  # 先把旧键迁完，免得两份并存
    with _LOCK:
        cfg = load()
        ai = dict(cfg.get("ai") or {})
        raw = ai.get("agents")
        agents = (
            {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}
            if isinstance(raw, dict)
            else {}
        )
        rec = dict(agents.get(agent_id) or {})
        for key, value in patch.items():
            if value is None:
                rec.pop(key, None)
            else:
                rec[key] = value
        agents[agent_id] = rec
        ai["agents"] = agents
        cfg["ai"] = ai
        save(cfg)
        return rec


def update_ai_settings(fn: Callable[[dict], dict]) -> dict:
    """`ai` 段的**事务式**读-改-写：在 `_LOCK` 里 load → `fn(ai 的深拷贝)` 返回 patch → 合并 → 原子落盘。

    需要「先读再据此改」的写入方（接口记录的增删改、账号登录写令牌）必须走这里，而不是
    `ai_settings()` 读一份、再 `set_ai_settings()` 整份覆盖——两步之间的另一个写入会被盖掉（Codex #1326）。
    `fn` 在持锁时运行：**不许**调 config 里任何会取 `_LOCK` 的函数（锁不可重入，会死锁），
    也不许做网络请求；它只该用传进来的快照算出 patch。`fn` 抛异常 = 什么都不写。
    patch 的合并规则同 `set_ai_settings`（值为 None 的键被删掉）。**边界**：`_LOCK` 是进程内锁，
    Tavotto 只有一个后端进程；不提供跨进程文件锁。
    """
    with _LOCK:
        cfg = load()
        patch = fn(copy.deepcopy(cfg["ai"]))
        merged = {**cfg["ai"], **patch}
        merged = {k: v for k, v in merged.items() if v is not None}
        cfg["ai"] = merged
        save(cfg)
        return merged


def set_ai_settings(patch: dict) -> dict:
    with _LOCK:
        cfg = load()
        merged = {**cfg["ai"], **patch}
        merged = {k: v for k, v in merged.items() if v is not None}
        cfg["ai"] = merged
        save(cfg)
        return merged


def set_taf_understanding(value: dict | None) -> None:
    """「从数据到图」读懂数据用哪个 AI 的选择（`ai.taf.understanding`，应用级）：`None` = 清除（回到 auto）。在锁里读-改-写，保留 `ai.taf` 里的其它键
    （实验开关 `enabled` 等）。校验由 `ai_data_aichoice` 做，这里只落盘。"""
    with _LOCK:
        cfg = load()
        ai = dict(cfg.get("ai") or {})
        taf = dict(ai["taf"]) if isinstance(ai.get("taf"), dict) else {}
        if value is None:
            taf.pop("understanding", None)
        else:
            taf["understanding"] = dict(value)
        ai["taf"] = taf
        cfg["ai"] = ai
        save(cfg)


def set_data_figure_prepare(enabled: bool) -> None:
    """「让 AI 整理数据」的子开关 `ai.data_figure.prepare`（应用级）：显式写布尔值（开 = `true`、关 = `false`），**不删键**——
    之后缺省值再变也不会改掉用户在界面里选的结果。在锁里读-改-写，保留 `ai.data_figure` 里的其它键（总开关 `enabled`、`feedback` 等）；
    `data_figure` 不是对象（畸形配置）时按空对象重建。校验由调用方做，这里只落盘。"""
    with _LOCK:
        cfg = load()
        ai = dict(cfg.get("ai") or {})
        block = dict(ai["data_figure"]) if isinstance(ai.get("data_figure"), dict) else {}
        block["prepare"] = bool(enabled)
        ai["data_figure"] = block
        cfg["ai"] = ai
        save(cfg)


#: 「转换时允许 AI 不受沙盒限制」（Windows 设置里的一个开关，默认关；方案 B）。只在 Windows 的转换会话里让 Codex 以
#: `--sandbox danger-full-access` 运行，其它任务与平台完全不受影响（判定在 `ai_agents.codex_sandbox_policy`）
CONVERT_UNSANDBOXED_KEY = "convert_unsandboxed_windows"


def convert_unsandboxed_windows() -> bool:
    """只认明确的 True；缺省 / 畸形值 = 关。读到的是用户存的值，**不含**平台判断（非 Windows 上适配器自己忽略）。"""
    return ai_settings().get(CONVERT_UNSANDBOXED_KEY) is True


def set_convert_unsandboxed_windows(enabled: bool) -> bool:
    set_ai_settings({CONVERT_UNSANDBOXED_KEY: bool(enabled)})
    return bool(enabled)
