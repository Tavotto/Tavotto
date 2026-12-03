"""新手引导舞台的示例副本：随包模板、数据目录里的固定位置副本、属主与清扫、助手站的示例建议。

新手引导右侧的「舞台」在精修、助手、导出三站对一份**示例项目的副本**跑真引擎（用户在精修站亲手改，
助手站演示一条示例建议，导出站真导出）。本模块只管这份副本从哪来、放在哪、什么时候删；打开 / 关闭项目、
出方案、渲染都走 `app.py` 的既有路径（`open_project` / `close_project` / 修改方案流水线）。

### 三个位置

* **包内模板** `tavotto/resources/onboarding_stage/<模板>/`：只读、随 wheel / 桌面包分发，经
  `importlib.resources` 访问（同 `engine/tutorial.resource_root()` 的纪律）。**绝不在这里写任何东西**。
  模板名是闭集 `TEMPLATES`（数据路四种画法 + 脚本路），请求里的名字只在这张表里查。
* **副本** `<data_dir>/onboarding_stage/<模板>/kinetics/`：位置固定（不带随机段），于是项目 id（路径的
  稳定哈希）也固定——按项目 id 存在数据目录里的派生物（修改方案、脚本备份、写回基线）每次被同一个
  id 覆盖或清掉，不会一遍一遍地累积。重开 = 丢弃旧副本、从模板重建。
* **用户自己的项目**：本模块碰都不碰。`is_stage_path()` 只认数据目录下 `onboarding_stage/` 这一棵树。

### 属主

两个 Tavotto 进程可能共用一个数据目录。每份副本在模板目录旁记一份属主（进程号 + 建立时刻）：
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
#: 复制中的临时目录（`.<模板>-<随机>.tmp`）在「建目录」与「写属主」之间有一瞬没有属主：这么新的无主临时目录按
#: 「别人正在建」对待，不删、算忙；超过这个年龄还无主的是崩溃留下的，照旧清掉
TMP_GRACE_S = 60.0
_TMP_NAME = re.compile(r"^\.[a-z_]+-[0-9a-f]{8}\.tmp$")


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


def stage_root() -> Path:
    return config.data_dir() / "onboarding_stage"


def copy_path(name: str) -> Path:
    """模板 `name` 的副本项目目录（固定位置）。"""
    return stage_root() / canonical(name) / PROJECT_DIRNAME


def is_stage_path(path: str | os.PathLike) -> bool:
    """这个路径是不是引导副本（或在副本里面）：按真实路径比，只认数据目录下 `onboarding_stage/` 这一棵树。"""
    try:
        target = Path(path).resolve()
        root = stage_root().resolve()
    except OSError:
        return False
    return target != root and target.is_relative_to(root)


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
    root = stage_root()
    if not root.is_dir():
        return []
    return [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]


def busy() -> bool:
    """别的活着的进程正在用引导副本。"""
    return any(_owned_by_other_live_process(p) for p in _slots())


def remove_copies() -> list[Path]:
    """删掉不属于别的活着的进程的全部副本目录（含上次没删干净的临时目录）。回删掉的 `<模板>/` 目录。

    只动 `onboarding_stage/` 下面的东西；删不掉的（Windows 上文件被占着）留到下一次。调用方负责先关掉
    指向这些目录的项目（`app.close_project`），本模块不认识项目。"""
    removed: list[Path] = []
    for slot in _slots():
        if _owned_by_other_live_process(slot):
            continue
        shutil.rmtree(slot, ignore_errors=True)
        if not slot.exists():
            removed.append(slot)
    return removed


def prepare_copy(name: object) -> Path:
    """丢弃旧副本、从模板 `name` 重建一份，回副本项目目录。

    别的活着的进程正用着引导副本 → `stage_busy`（什么都不删）；模板名不在闭集 → `stage_template_unknown`；
    复制失败 → `stage_copy_failed`（临时目录删掉，不留半个副本）。"""
    name = canonical(name)
    src = template_dir(name)
    if busy():
        raise StageError("stage_busy")
    remove_copies()
    root = stage_root()
    slot = root / name
    tmp = root / f".{name}-{secrets.token_hex(4)}.tmp"
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp.mkdir()
        # 属主在复制**之前**写进临时目录：复制要一阵子，共用数据目录的另一个进程这时清扫 / 打开 / 关闭，
        # 看到的是「别人正在建」，不会把它当无主目录删掉（改名成 `<模板>/` 时属主记录随目录一起过去）
        (tmp / OWNER_FILE).write_text(
            json.dumps({"pid": os.getpid(), "at": time.time()}), encoding="utf-8"
        )
        shutil.copytree(src, tmp / PROJECT_DIRNAME)
        if slot.exists():
            # remove_copies 没删掉（被占着）：这一次不建，前端退回离线快照
            raise StageError("stage_copy_failed")
        os.replace(tmp, slot)
    except StageError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise StageError("stage_copy_failed", str(exc)) from None
    return slot / PROJECT_DIRNAME


# ---------------------------------------------------------------- 助手站的示例建议
#: 助手站演示用的几条**示例**建议（都标「示例」、都不经模型）。按副本此刻的图挑第一条**仍然成立**的
#: （用户在精修站已经自己改掉的那一项不再出）。改动写成紧凑的 `(gid, 属性, 值)`，取用时由 `_changes()` 转成
#: `changeplan.host_proposal` 收的补丁记录——它们是演示用的补丁，不是 manifest 字段，所以不写成字段字面量。
#: 每条有稳定的 `id`（发布后不改名）：左栏、站名下结果与收尾回顾里显示的示例名由前端按 id 查 i18n 词条出字
#: （`onboarding.story.assistant.example.<id>.*`），后端不给界面文字。
#: `text[<语言>]` 里的 `label` / `why` 是写进方案里的**内容数据**（方案卡的标题与理由，与改图助手方案里模型写的
#: 标题、理由同一类），不是界面外壳文字，所以按请求带来的舞台语言写入（只认 `LOCALES`，其他一律按 zh-CN）；
#: 见 docs/rules/frontend/i18n.md「Python 不决定界面语言」下的例外说明。
LOCALES: tuple[str, ...] = ("zh-CN", "en-US")
DEFAULT_LOCALE = "zh-CN"

EXAMPLES: tuple[dict, ...] = (
    {
        "id": "weight",
        "text": {
            "zh-CN": {
                "label": "示例：坐标轴标题改为常规字重",
                "why": "多数期刊的坐标轴标题不加粗，与正文字重一致。",
            },
            "en-US": {
                "label": "Example: set axis titles to regular weight",
                "why": "Most journals set axis titles in the same weight as body text, not bold.",
            },
        },
        "kind": "figure",
        "edits": (
            ("axes_0.xlabel", "weight", "normal"),
            ("axes_0.ylabel", "weight", "normal"),
        ),
    },
    {
        "id": "ticks",
        "text": {
            "zh-CN": {
                "label": "示例：刻度线改为朝外",
                "why": "刻度线朝外不压数据点，靠近坐标轴的点更容易看清。",
            },
            "en-US": {
                "label": "Example: point tick marks outward",
                "why": "Outward ticks stay clear of the data, so points near the axes are easier to see.",
            },
        },
        "kind": "figure",
        "edits": (
            ("axes_0.xticks", "direction", "out"),
            ("axes_0.yticks", "direction", "out"),
        ),
    },
    {
        "id": "legend",
        "text": {
            "zh-CN": {
                "label": "示例：图例字号与刻度数字一致",
                "why": "图中文字字号统一，排版更整齐。",
            },
            "en-US": {
                "label": "Example: match legend text size to tick labels",
                "why": "Consistent text sizes keep the figure tidy.",
            },
        },
        "kind": "figure",
        "edits": (("axes_0.legend", "fontsize", 9.0),),
    },
)


def locale_of(value: object) -> str:
    """请求里的 `locale`：只认 `LOCALES` 里的值，缺省 / 不认识的一律按 zh-CN。"""
    return value if isinstance(value, str) and value in LOCALES else DEFAULT_LOCALE


def example_ids(locale: object = DEFAULT_LOCALE) -> list[dict]:
    """各条示例的 `{id, label}`（按 EXAMPLES 顺序；`label` 按 `locale` 取，与写进方案的标题同一份原文）：前端只用它把方案的
    标题对回示例 id，再按 id 出界面文字。"""
    lang = locale_of(locale)
    return [{"id": ex["id"], "label": ex["text"][lang]["label"]} for ex in EXAMPLES]


def _changes(edits) -> list[dict]:
    """紧凑的 `(gid, 属性, 值)` → `host_proposal` 收的补丁记录。"""
    return [dict(zip(("gid", "prop", "value"), e, strict=True)) for e in edits]


def _todo(ex: dict, edits, lang: str) -> dict:
    return {**ex["text"][lang], "kind": ex["kind"], "changes": _changes(edits)}


def pick_example(manifest: object, locale: object = DEFAULT_LOCALE) -> dict:
    """按这张图此刻的 manifest 挑一条示例：第一条至少有一处改动在图上**可编辑且值确实不同**的。

    回 `{label, why, kind, changes}`（文字按 `locale` 取那一套；`changes` 只留真会改的那几处）；
    一条都不成立时回第一条原样（`host_proposal` 的校验会把不成立的改动落进「未处理」，卡片照样能说清）。"""
    lang = locale_of(locale)
    current: dict[tuple[object, object], object] = {}
    elements = manifest.get("elements") if isinstance(manifest, dict) else None
    for e in elements if isinstance(elements, list) else []:
        if not isinstance(e, dict):
            continue
        for f in e.get("editable") or []:
            if isinstance(f, dict):
                current[(e.get("gid"), f.get("prop"))] = f.get("value")
    for ex in EXAMPLES:
        live = [e for e in ex["edits"] if (e[0], e[1]) in current and current[(e[0], e[1])] != e[2]]
        if live:
            return _todo(ex, live, lang)
    return _todo(EXAMPLES[0], EXAMPLES[0]["edits"], lang)
