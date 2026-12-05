"""新手引导舞台的示例副本：随包模板、数据目录里的固定位置副本、属主与清扫。

新手引导右侧的「舞台」在精修、助手、导出三站对一份**示例项目的副本**跑真引擎（用户在精修站亲手改，
导出站真导出）。本模块只管这份副本从哪来、放在哪、什么时候删；打开 / 关闭项目、
出方案、渲染都走 `app.py` 的既有路径（`open_project` / `close_project` / 修改方案流水线）。

### 三个位置

* **包内模板** `tavotto/resources/onboarding_stage/<模板>/`：只读、随 wheel / 桌面包分发，经
  `importlib.resources` 访问（同 `engine/tutorial.resource_root()` 的纪律）。**绝不在这里写任何东西**。
  模板名是闭集 `TEMPLATES`（数据路四种画法 + 脚本路），请求里的名字只在这张表里查。
* **副本** `<data_dir>/onb/<短 id>/kinetics/`（每一段都尽量短：Windows 没开长路径时一条路径最多 259 字符，副本里最深的
  图快照本身就一百一十多字符，见 `MAX_PATH_CHARS`；第 5 层之前是 `onboarding_stage/<模板>-<短 id>/`，清扫照样认）：每个舞台实例一份（同时开着几个引导窗口 / 标签页时各用各的，
  互不关掉对方的）。短 id 由后端在打开时生成（`new_token()`，8 位十六进制），**不由请求数据构成**；前端只把它原样带回来关自己那一份，
  后端在已开副本登记表里查，查不到就当已关。项目 id 是路径的稳定哈希，随短 id 各不相同；关副本时按这个 id 清掉派生物
  （修改方案、脚本备份、写回基线），不会累积。
* **用户自己的项目**：本模块碰都不碰。`is_stage_path()` 只认数据目录下副本根目录（`onb/`，以及旧名 `onboarding_stage/`）这两棵树。

### 属主

两个 Tavotto 进程可能共用一个数据目录。每份副本在 `<短 id>/` 这一层记一份属主（进程号 + 建立时刻）：
别的**活着的**进程正在用的副本，本进程不删、也不在它上面重建（`StageError("stage_busy")`，前端据此退回
离线快照）；属主已不在的（进程被杀、崩溃）在下一次打开或启动清扫时删掉。进程号会被复用，所以属主记录
另有年龄上限 `OWNER_MAX_AGE_S`，超龄即按无主处理。

### 复制的原子性

副本先在同一父目录下的临时目录里建完整，再 rename 到位；失败时临时目录整个删掉。用户看到的
要么是完整的副本，要么没有副本，绝不是半个。

纯标准库，Flask 父进程可安全 import。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

from . import config
from .procalive import pid_alive

#: 模板名闭集：数据路四种画法刚建好可编辑图的那一刻 + 脚本路脚本刚跑完的那一刻
TEMPLATES: tuple[str, ...] = ("line_band", "scatter_fit", "points_mean", "box_points", "script")
RESOURCE_PARTS = ("resources", "onboarding_stage")
#: 副本里项目目录的名字（与模板里的项目同名，界面上项目名就是它）
PROJECT_DIRNAME = "kinetics"
#: 每个模板里那张图的面板 id（与前端 `pickPrewarmTarget` 选中的是同一张）：开副本时服务端就为它预热渲染会话
PREWARM_FIGURE: dict[str, str] = {
    **{
        name: "runtime:tavotto_figures/kinetics_figure.py#kinetics_figure"
        for name in ("line_band", "scatter_fit", "points_mean", "box_points")
    },
    "script": "runtime:fig1_kinetics.py#Fig1_kinetics",
}
#: 副本自己的环境决定记进项目设置时的 trigger（只出现在副本路径名下；关副本时连同整条项目设置一起删）
ENV_TRIGGER = "onboarding_stage"
#: 属主记录（放在 `<模板>/` 这一层，不在项目目录里，项目刷新不会把它当素材）
OWNER_FILE = ".owner.json"
#: 属主记录的年龄上限：超过就当无主（进程号会被复用；一次引导走不了这么久）
OWNER_MAX_AGE_S = 12 * 3600.0
#: 复制中的临时目录（`.<随机>.tmp`）在「建目录」与「写属主」之间有一瞬没有属主：这么新的无主临时目录按
#: 「别人正在建」对待，不删、算忙；超过这个年龄还无主的是崩溃留下的，照旧清掉
TMP_GRACE_S = 60.0
#: 临时目录名：`.<随机 8 位十六进制>`——只比最终的 `<短 id>/` 多一个点（Windows 260 字符上限，见 `MAX_PATH_CHARS`）。
#: 旧版的 `.<模板>-<随机>.tmp` 也认，崩溃留下的照样清
_TMP_NAME = re.compile(r"^\.(?:[0-9a-f]{8}|[a-z_]+-[0-9a-f]{8}\.tmp)$")
#: Windows 没开长路径（注册表 `LongPathsEnabled`）时一条路径最多这么多字符（MAX_PATH 260 含结尾的 NUL）。
#: 副本里最深的是图快照（`tavottofile/figure_snapshots/snapshots/<64 位十六进制>.json`）：数据目录很深时整条超限，
#: 复制会半途失败，打开之后读快照也会失败——复制前先量，超了就不建（前端退回离线快照），日志里写明
MAX_PATH_CHARS = 259
#: 副本开出来之后引擎在最深那一层还会写的东西比模板里的文件名长多少：图快照的原子写临时名
#: `<64 位十六进制>.json.<pid>.<序号>.tmp`（`engine/atomicio._next_tmp`；pid 按 10 位、序号按 4 位算）
WRITE_SUFFIX_CHARS = len(".4294967295.9999.tmp")


#: 逃生口（ADR 0229）：设成 "1" 时引导不碰引擎——open / suggest 一律回「不可用」，前端整程走离线快照版；
#: close 照常可用（关掉、清掉已有的副本永远是安全的）
DISABLE_ENV = "TAVOTTO_NO_ONBOARDING_STAGE"


def disabled() -> bool:
    return os.environ.get(DISABLE_ENV) == "1"


class StageError(Exception):
    """稳定 code + 一句话；端点据 code 回状态码，前端据 code 退回离线快照。"""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def resource_root() -> Path:
    """包内模板目录：`importlib.resources` → 开发态源码树兜底（同 `engine/tutorial.resource_root()`）。"""
    try:
        from importlib.resources import files

        cand = Path(str(files("tavotto").joinpath(*RESOURCE_PARTS)))
        if cand.is_dir():
            return cand
    except (ImportError, ModuleNotFoundError, TypeError, OSError):
        pass
    return Path(__file__).resolve().parent.parent.joinpath(*RESOURCE_PARTS)


def canonical(name: object) -> str:
    """请求里的模板名 → 闭集里的那个**常量**。不在闭集里一律 `stage_template_unknown`。

    回的是 `TEMPLATES` 里的元素本身，不是传进来的值：之后拼路径用的字符串都出自本模块的常量，
    请求里的内容到这里为止（路径不由请求数据构成）。"""
    for known in TEMPLATES:
        if isinstance(name, str) and name == known:
            return known
    raise StageError("stage_template_unknown")


def template_dir(name: object) -> Path:
    """模板名 → 包内模板目录。不在闭集里的名字一律 `stage_template_unknown`，不碰文件系统。"""
    src = resource_root() / canonical(name)
    if not src.is_dir():
        raise StageError("stage_template_missing")
    return src


#: 副本根目录名（数据目录下）：短，给 Windows 260 字符上限留余量（见 `MAX_PATH_CHARS`）
STAGE_DIRNAME = "onb"
#: 第 5 层之前的根目录名：已有数据目录里可能留着它下面的副本（`<模板>-<短 id>/`）——清扫照样认、照样删，不再往里建
LEGACY_STAGE_DIRNAME = "onboarding_stage"


def stage_root() -> Path:
    return config.data_dir() / STAGE_DIRNAME


def _roots() -> list[Path]:
    """副本可能在的根目录：现行的在前，旧名的在后（只清不建）。"""
    return [stage_root(), config.data_dir() / LEGACY_STAGE_DIRNAME]


#: 副本短 id 的形状（`new_token()` 生成的那种）：登记表之外，只有启动清扫按目录名认它
_TOKEN = re.compile(r"^[0-9a-f]{8}$")


def new_token() -> str:
    """一份副本的短 id（后端生成，不来自请求）。"""
    return secrets.token_hex(4)


def copy_path(name: str, token: str) -> Path:
    """模板 `name`、短 id `token` 那一份副本的项目目录。`token` 只能是 `new_token()` 生成的形状（否则 ValueError）：
    路径只由模板名常量与后端生成的短 id 拼成。"""
    if not _TOKEN.match(token):
        raise ValueError("bad stage token")
    canonical(name)  # 模板名照旧只认闭集；目录名只用短 id（短，见 `STAGE_DIRNAME`）
    return stage_root() / token / PROJECT_DIRNAME


def copy_paths_on_disk() -> list[Path]:
    """数据目录里此刻有的副本项目目录（`<短 id>/kinetics`，旧名根目录下是 `<模板>-<短 id>/kinetics`；不含复制中的临时目录）：
    启动清扫按它们算项目 id 清派生物。"""
    out: list[Path] = []
    current = stage_root()
    for slot in _slots():
        if slot.parent == current:
            if _TOKEN.match(slot.name):
                out.append(slot / PROJECT_DIRNAME)
            continue
        name, _, token = slot.name.rpartition("-")
        if name in TEMPLATES and _TOKEN.match(token):
            out.append(slot / PROJECT_DIRNAME)
    return out


def is_stage_path(path: str | os.PathLike) -> bool:
    """这个路径是不是引导副本（或在副本里面）：按真实路径比，只认数据目录下副本根目录（现行的 `onb/` 与旧名的
    `onboarding_stage/`）这两棵树。"""
    try:
        target = Path(path).resolve()
        roots = [r.resolve() for r in _roots()]
    except OSError:
        return False
    return any(target != root and target.is_relative_to(root) for root in roots)


def _read_owner(slot: Path) -> dict | None:
    try:
        data = json.loads((slot / OWNER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _young_ownerless_tmp(slot: Path) -> bool:
    """刚建、还没来得及写属主的复制临时目录（别的进程正在建它的那一瞬）。"""
    if not _TMP_NAME.match(slot.name):
        return False
    try:
        return time.time() - slot.stat().st_mtime < TMP_GRACE_S
    except OSError:
        return False


def _owned_by_other_live_process(slot: Path) -> bool:
    """`slot`（`<模板>/` 这一层，或复制中的临时目录）是不是被**别的、还活着的**进程占着。
    读不出属主 / 超龄 / 是自己 → 否；例外是刚建、还没写属主的临时目录（见 `TMP_GRACE_S`）→ 是。"""
    owner = _read_owner(slot)
    if owner is None:
        return _young_ownerless_tmp(slot)
    pid, at = owner.get("pid"), owner.get("at")
    if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(at, (int, float)):
        return False
    if pid == os.getpid() or time.time() - at > OWNER_MAX_AGE_S:
        return False
    # 量不了（None）按活着算：宁可这一次退回离线快照，也不删别人的副本
    return pid_alive(pid) is not False


def _slots() -> list[Path]:
    out: list[Path] = []
    for root in _roots():
        if root.is_dir():
            out += [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
    return out


def busy() -> bool:
    """别的活着的进程正在用引导副本。"""
    return any(_owned_by_other_live_process(p) for p in _slots())


def remove_copy(project_dir: Path) -> bool:
    """删掉一份副本（`project_dir` = 这份副本的项目目录，`<短 id>/kinetics`）。只认副本根目录（现行与旧名）下面、
    不属于别的活着的进程的；回删掉没有。调用方负责先关掉指向它的项目。"""
    slot = Path(project_dir).parent
    try:
        if slot.resolve().parent not in {r.resolve() for r in _roots()} or slot.is_symlink():
            return False
    except OSError:
        return False
    if _owned_by_other_live_process(slot):
        return False
    shutil.rmtree(slot, ignore_errors=True)
    return not slot.exists()


def remove_stale(keep: set[Path]) -> list[Path]:
    """删掉不在 `keep`（本进程登记着、正开着的副本的 `<短 id>/` 目录）里、也不属于别的活着的进程的副本目录：
    上次没删干净的、属主已死的、超龄的、崩溃留下的临时目录。回删掉的目录。开新副本时顺手调。"""
    keep = {p.resolve() for p in keep}
    removed: list[Path] = []
    for slot in _slots():
        if slot.resolve() in keep or _owned_by_other_live_process(slot):
            continue
        shutil.rmtree(slot, ignore_errors=True)
        if not slot.exists():
            removed.append(slot)
    return removed


def remove_copies() -> list[Path]:
    """删掉不属于别的活着的进程的全部副本目录（含上次没删干净的临时目录）。回删掉的 `<模板>/` 目录。

    只动副本根目录（现行与旧名）下面的东西；删不掉的（Windows 上文件被占着）留到下一次。调用方负责先关掉
    指向这些目录的项目（`app.close_project`），本模块不认识项目。"""
    removed: list[Path] = []
    for slot in _slots():
        if _owned_by_other_live_process(slot):
            continue
        shutil.rmtree(slot, ignore_errors=True)
        if not slot.exists():
            removed.append(slot)
    return removed


def prepare_copy(name: object) -> tuple[str, Path]:
    """从模板 `name` 新建一份副本（不动别的副本），回 `(短 id, 副本项目目录)`。

    别的活着的进程正用着引导副本 → `stage_busy`（什么都不建）；模板名不在闭集 → `stage_template_unknown`；
    复制失败 → `stage_copy_failed`（临时目录删掉，不留半个副本）。"""
    name = canonical(name)
    src = template_dir(name)
    if busy():
        raise StageError("stage_busy")
    token = new_token()
    project_dir = copy_path(name, token)
    slot = project_dir.parent
    root = stage_root()
    tmp = root / f".{secrets.token_hex(4)}"
    limit = _path_limit()
    if limit is not None:
        # 按真实的副本根目录量：模板里最深那条，加上引擎之后在同一深度写的临时文件后缀（`WRITE_SUFFIX_CHARS`）
        longest = max(_longest_target(src, tmp), _longest_target(src, slot)) + WRITE_SUFFIX_CHARS
        if longest > limit:
            raise StageError(
                "stage_path_too_long",
                f"longest_target={longest} > {limit}（Windows 未开长路径）",
            )
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp.mkdir()
        # 属主在复制**之前**写进临时目录：复制要一阵子，共用数据目录的另一个进程这时清扫 / 打开 / 关闭，
        # 看到的是「别人正在建」，不会把它当无主目录删掉（改名成 `<短 id>/` 时属主记录随目录一起过去）
        (tmp / OWNER_FILE).write_text(
            json.dumps({"pid": os.getpid(), "at": time.time()}), encoding="utf-8"
        )
        shutil.copytree(src, tmp / PROJECT_DIRNAME)
        if slot.exists():
            # 短 id 撞上了已有的目录（几乎不可能）：这一次不建，前端退回离线快照
            raise StageError("stage_copy_failed")
        os.replace(tmp, slot)
    except StageError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        # 异常类型 + Windows 错误码 + 最长目标路径的长度：只进服务端日志（`app.api_onboarding_stage_open`），不进回包
        detail = f"{type(exc).__name__} winerror={getattr(exc, 'winerror', None)} errno={exc.errno}: {exc}"
        raise StageError(
            "stage_copy_failed", f"{detail}; longest_target={_longest_target(src, tmp)}"
        ) from None
    return token, project_dir


def _path_limit() -> int | None:
    """这台机器上一条路径最多多少字符：Windows 且没开长路径 → `MAX_PATH_CHARS`；别的（含开了长路径）→ None（不量）。"""
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem"
        ) as k:
            enabled, _ = winreg.QueryValueEx(k, "LongPathsEnabled")
    except OSError:
        enabled = 0
    return None if enabled == 1 else MAX_PATH_CHARS


def _longest_target(src: Path, tmp: Path) -> int:
    """把模板复制进 `tmp`（临时目录或最终的 `<短 id>/`）时最长的那条目标路径有多少字符。量不了回 -1。"""
    try:
        rel = max((len(str(p.relative_to(src))) for p in src.rglob("*")), default=0)
    except OSError:
        return -1
    return len(str(tmp / PROJECT_DIRNAME)) + 1 + rel
