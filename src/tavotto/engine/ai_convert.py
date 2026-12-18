"""TAF 的 `convert_to_editable` 适配器（ADR 0143）：脚本出的图不是 Matplotlib（Pillow / OpenCV / plotly / ROOT 画布）时，
改图助手在**候选工作区**里另写一份 Matplotlib 版**新**脚本；原脚本一个字节不动，用户对照后才采用。

权限边界（逐条有看护用例，`tests/test_ai_convert.py`）：

* 候选工作区 `data_dir()/cache/ai_convert/<sid>/`：复制原脚本、原图参考与有界依赖快照，不建链接；Agent 的 cwd 在这里，
  它能写的只有候选目录里的**一个新文件** `<原名>_matplotlib.py`。提交前检查：除这一个新文件外候选树逐字节不变（含原脚本副本）、
  原项目指纹不变、原脚本字节不变；
* Agent **从不**写项目目录：任务的 `commit` 只是把通过检查的候选“留存待采用”（候选目录 + `meta.json`，不碰用户文件）；
  用户在对照视图里点「采用」才由后端 `adopt()` 把候选文件**新建**进项目（`scriptlock.create_script`，
  O_EXCL 语义：已存在即失败，重名自动加序号 `_matplotlib_2.py`……，永远不覆盖）；
* 来源语言（ADR 0143 修订，2026-10-23）：原脚本可以是 `.py`（Python，位图库出的图）或 `.R` / `.r`（R）、`.m`（MATLAB）纯文本脚本。
  R / MATLAB **从不被运行**：对照只用脚本旁已有的原图，没有原图就如实标“未对照验证”（`verification: "unknown"`）；
  Python 里没有逐一对应的统计方法时 Agent 停下说明（结局 `needs_input`，不生成新脚本）；新脚本要的包缺失时按
  `convertdeps` 的规则自动装 / 停住等用户在依赖卡片上决定（候选不删，点主按钮后 `run_resume` 接着走同一个候选，装依赖不重跑 Agent；装好后才暴露的可修正失败修正一次，见 `run_resume`）；
* 校验：在用户同一解释器 / 同一路由下真的跑一遍候选脚本（`run_validation`，由 app 注入的 `runner` 走现有 probe 路径），
  必须捕获到 Matplotlib 图，否则判失败并给一句原因。跑的是紧挨着原脚本的一个**临时文件**（相对路径的数据与 cwd 判据
  与原脚本一致），由后端用 O_EXCL 建、跑完即删（几秒内的存在期里文件监视器可能看见它，删除后登记不变）——Agent 没有写它的路径。

纯标准库，Flask 父进程 import。
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import threading
import time
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    ai_figure_edit,
    ai_history,
    ai_prompt_pack,
    ai_tasks,
    atomicio,
    config,
    convertcompare,
    convertcontext,
    convertfidelity,
    convertoutputs,
    convertsrcwrites,
    discover,
    execspec,
    longpath,
    projectenv,
    rasterhint,
    registry,
    scriptlock,
    shadowscript,
    sourcelang,
    syncnoise,
    taskdiag,
    workdir,
    writetripwire,
)
from .ai_tasks import FAILED, UNKNOWN, VERIFIED, CheckResult, NeedsInput, TaskError
from .imageheader import image_dimensions

LOG = logging.getLogger(__name__)

TASK_TYPE = "convert_to_editable"
CONVERT_DIR = config.data_dir() / "cache" / "ai_convert"
#: 候选里原输出图参考副本的子目录与大小上限（更大的不复制，提示词里也不提）
REFERENCE_DIR = "reference"
REFERENCE_MAX_BYTES = 8 * 1024 * 1024
_REFERENCE_EXT = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"})
#: 新版预览（SVG）的大小上限
PREVIEW_MAX_BYTES = 6 * 1024 * 1024
#: 待采用候选的保留时间；超龄的在下一次新建候选时顺手清掉
RETAIN_S = 24 * 3600
NAME_SUFFIX = "_matplotlib"
#: （已退役：校验改用影子脚本，项目里不再写临时文件；常量留给 `ai_figure_edit.STAGE_PREFIX` 的镜像一致性用例与旧名识别）。原：校验运行用的临时文件名前缀。worker 按 `importlib.import_module(stem)` 加载脚本，stem 必须是合法模块名（不能以点开头）
STAGE_PREFIX = "_tavotto_convert_probe_"
MAX_NUMBERED = 99
META_NAME = "meta.json"
PREVIEW_NAME = "preview.svg"

#: Agent 判定缺少保真所需证据或可靠对应时：首行 `TAVOTTO_NEEDS_INPUT: <原因>`；已写出的草稿也不能采用
NEEDS_INPUT_MARKER = "TAVOTTO_NEEDS_INPUT:"
#: A complete export guide includes prerequisites, commands and output names.
#: Keep the whole guide within a bounded card; never truncate executable blocks.
NEEDS_INPUT_REASON_MAX = 8192
_NEEDS_INPUT_RE = re.compile(r"^[ \t>*`_-]*TAVOTTO_NEEDS_INPUT:[ \t]*(.*)$", re.M)
#: 对照数据里 `verification` 的取值：没有原图 = `unknown`（Tavotto 没运行 R / MATLAB，也没有原图可比）；有原图 = 并排给人看
VERIFICATION_UNKNOWN = "unknown"
VERIFICATION_SIDE_BY_SIDE = "side_by_side"

#: 校验运行因缺 Python 包失败的错误码（`probe.ERROR_MISSING_DEPENDENCY`）：不可修正（让 Agent 改代码解决不了缺包），走缺依赖卡
MISSING_DEPENDENCY_CODE = "missing_dependency"
#: 自动安装失败的稳定码（结果里 `render.capture` 的 `code`；`errors` 文案按它换语言）
DEPENDENCY_INSTALL_FAILED = "convert_dependency_install_failed"
#: 依赖钩子结果的 `status`（与 `convertdeps.STATUS_*` 同值；这里不 import 它：convertdeps 经 deprepair 通向既有 import 环，引擎侧只认 app 注入的钩子）
DEPS_INSTALLED = "installed"
DEPS_CANCELLED = "cancelled"
DEPS_INSTALLED_STOPPED = (
    "installed_stopped"  # 内部：装好后发现取消已置位（晚到的停止；首跑与续跑同一语义）
)
DEPS_HOLD = "hold"
DEPS_FAILED = "failed"
#: 校验运行前发现要用户先决定一件事（装不装缺的包 / 换环境）的内部码：任务以 `needs_input` 终局、候选不删（`ConvertAdapter.hold`）
DEPENDENCY_DECISION = "convert_dependency_decision"
#: 任务结局 `unmet[].reason_code`：界面据此出依赖卡片；卡片事实在同一条 `unmet[].data`
DEPENDENCY_DECISION_REASON = "dependency_decision"
#: 首跑里停止晚于安装提交点：依赖已装好、候选保留，任务结局 needs_input 的原因码（界面出「依赖已经装好了…」+「继续 / 放弃」）
DEPENDENCY_INSTALLED_LATE_REASON = "dependency_installed_late"
#: 候选的待决状态：`awaiting_dependencies`（等用户点卡片）→ `resuming`（装 + 继续校验中）→ `ready` / 回 `awaiting_dependencies` / `failed`
STATE_AWAITING = "awaiting_dependencies"
STATE_RESUMING = "resuming"
STATE_FAILED = "failed"
#: 续跑里依赖已装好、但用户的停止来得太晚（过了 deprepair 提交点，环境已换代，修复层拒绝了取消）：候选保留，停在这里等用户点「继续」
STATE_INSTALLED = "deps_installed"
#: 失败 / 超时收尾后**只为诊断包「附带源码」**留着的候选（不可采用、不可续跑：`_load_meta` 对它一律 404）；
#: 保留 `FAILED_KEEP_S` 后由 `prune_expired` 删（用户取消的照旧立即删）
STATE_FAILED_KEPT = "failed_kept"
FAILED_KEEP_S = taskdiag.RETENTION_S
#: 跑通了但没捕获到 Matplotlib 图的错误码（`probe.ERROR_NO_FIGURE` 与准备路径的两个同义码）
NO_FIGURE_CODES = frozenset(
    {"script_no_figure", "no_figures_captured", "no_figures_captured_silent"}
)
#: 候选目录里的改道区目录名（校验运行里写进项目的文件落在这里）；候选目录指纹（`ai_figure_edit._tree`）不看它
REDIRECT_DIRNAME = ai_figure_edit.REDIRECT_DIRNAME
#: 绊线拦下候选写项目文件的稳定码（`writetripwire.CODE` 的镜像）与写给 Agent 的一句
WRITE_OUTSIDE_ROOTS_CODE = "write_outside_roots"
WRITE_OUTSIDE_HINT = (
    "转换校验只允许写候选目录和运行时临时目录；写进原项目的文件会被自动改道到候选的暂存区（原项目不动），"
    "所以保留原脚本的数据 / CSV / 图片输出写入，不要删除或改成只放内存。"
    "这次被拒的写入落在项目之外的位置：根据下面的实际错误定位它；"
    "删除仅为输出准备的项目外 mkdir / makedirs，项目外的额外文件写入和中间数据改用 tempfile。"
    "保留 Matplotlib savefig 调用，Tavotto 会捕获图像，不需要预建输出目录；"
    "不要把写入改到项目的其他位置。"
)
#: 项目指纹复核失败的原因码（界面按 `prep.convert.fail.<reason>` 换语言）。项目在同步盘里用 `_sync` 那条，
#: 文案多一句“可能是同步盘在同步”；变化的相对路径（最多 `MAX_CHANGED_FILES` 个）在检查的 `observed.files`。
PROJECT_CHANGED_REASON = "project_files_changed"
PROJECT_CHANGED_SYNC_REASON = "project_files_changed_sync"
MAX_CHANGED_FILES = 50
_SID = re.compile(r"[0-9a-f]{12}")
_STATES = (
    "ready",
    "adopted",
    "discarded",
    STATE_AWAITING,
    STATE_RESUMING,
    STATE_FAILED,
    STATE_INSTALLED,
    STATE_FAILED_KEPT,
)


def enabled() -> bool:
    """总开关（逃生口）：**默认开**。只有显式 `ai.convert.enabled == false` 或环境变量 `TAVOTTO_NO_CONVERT_TO_EDITABLE=1` 才关。"""
    if os.environ.get("TAVOTTO_NO_CONVERT_TO_EDITABLE") == "1":
        return False
    conv = config.ai_settings().get("convert")
    return not (isinstance(conv, dict) and conv.get("enabled") is False)


class ConvertError(Exception):
    """采用 / 丢弃 / 查询的稳定码失败。`code` 一经发布不能改名（前端按它换语言）。"""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def target_name_for(script_rel: str) -> str:
    """原脚本 → 新脚本名。只取主干，所以 `fig.R` / `fig.m` / `fig.py` 都是 `fig_matplotlib.py`。"""
    return f"{Path(script_rel).stem}{NAME_SUFFIX}.py"


#: R / MATLAB 脚本旁“同名原图”的后缀优先级。**只收浏览器（Chromium / WebView2）能直接显示的格式**：对照视图经 `/api/file`
#: 原样取字节显示，TIFF / BMP 之类显示不了，选它当参照会得到一张破图还标成并排对照。仓库里没有现成的“可直接显示”名单
#: （`project_refresh.IMG_EXT` 是素材盘点集，含 TIFF），所以这是唯一的一份；TIFF 旁图 → 不当参照，如实标“未对照验证”。
_SIBLING_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")


def sibling_original(script_path: Path) -> Path | None:
    """脚本同目录下与它**同主干名**的位图（`fig.R` → `fig.png`）。R / MATLAB 从不被运行，没有“脚本跑出来的图”可指认，
    请求没给 `path` 时就用脚本旁已有的同名原图当对照；没有就 None（结果里如实标“未对照验证”）。不看符号链接。"""
    try:
        names = {p.name.lower(): p for p in script_path.parent.iterdir()}
    except OSError:
        return None
    for ext in _SIBLING_EXTS:
        hit = names.get(f"{script_path.stem}{ext}".lower())
        if hit is not None and hit.is_file() and not hit.is_symlink():
            return hit
    return None


# --------------------------------------------------------------------------- 候选工作区
@dataclass
class ConvertCandidate:
    """一次“生成可编辑版本”的候选。属性名与 `ai_figure_edit.Candidate` 里桥会读的那几项（`dir` / `committed` /
    `refresh` / `target_name` / `extras`）一致。"""

    sid: str
    dir: Path
    project_root: Path
    script_rel: str
    script_path: Path
    base_bytes: bytes
    base_sha256: str
    base_mode: int
    #: 位图库名（`rasterhint.LIBRARIES`）；R / MATLAB 来源没有（None）
    library: str | None
    original_rel: str | None
    reference_name: str | None
    tree_before: dict[str, str]
    project_before: dict
    #: 来源语言（`sourcelang.LANGUAGES`）
    source_language: str = sourcelang.PYTHON
    context: dict = field(default_factory=dict)
    #: 校验运行前自动装上的发行包（`convertdeps.ensure`）
    installed: list = field(default_factory=list)
    #: 校验运行前停住等用户决定时的卡片事实（`convertdeps` 的 `card`）；非 None = 候选要留着等 `resume`
    hold: dict | None = None
    #: 校验运行前依赖步骤返回了 installed 而取消已置位（停止晚于安装提交点）：候选要留着，停在 `deps_installed` 等用户点「继续」
    late_installed: bool = False
    #: 失败 / 超时后候选目录留给诊断包（`keep_failed`）：`release` 不删
    kept_failed: bool = False
    new_bytes: bytes | None = None
    #: 对桥而言“没写用户文件”：恒 False（`_settle_task` / 刷新据此不当成脚本被改）
    committed: bool = False
    refresh: dict | None = None
    #: 通过检查、已留存待采用
    ready: bool = False
    comparison: dict | None = None
    preview_svg: str | None = None
    extras: dict = field(default_factory=dict)

    @property
    def target_name(self) -> str:
        return target_name_for(self.script_rel)

    @property
    def target(self) -> Path:
        return self.dir / self.target_name


def _check_sid(sid: str) -> str:
    if not isinstance(sid, str) or not _SID.fullmatch(sid):
        raise ConvertError("convert_not_found", 404)
    return sid


def _under_convert_dir(path: Path) -> bool:
    try:
        return Path(os.path.realpath(path)).parent == Path(os.path.realpath(CONVERT_DIR))
    except OSError:
        return False


def remove_dir(cdir: Path) -> None:
    """删候选目录；只删 `CONVERT_DIR` 直接子目录（防一个算错的路径把别处删掉）。"""
    try:
        if _under_convert_dir(cdir):
            shutil.rmtree(longpath.long(os.path.realpath(cdir)), ignore_errors=True)
    except OSError:
        pass


def _failed_kept_expired(d: Path, now: float) -> bool:
    meta = _read_meta_file(d / META_NAME)
    if not isinstance(meta, dict) or meta.get("state") != STATE_FAILED_KEPT:
        return False
    at = meta.get("failed_kept_at")
    return isinstance(at, (int, float)) and now - at > FAILED_KEEP_S


def prune_expired(now: float | None = None) -> int:
    """清掉超龄的候选目录（按目录 mtime）。采用后的目录不再需要，也一并清。失败后留给诊断包的候选
    （`failed_kept`）只留 `FAILED_KEEP_S`，按 meta 里的 `failed_kept_at` 判（读不到退回目录 mtime）。"""
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(CONVERT_DIR.iterdir())
    except OSError:
        return 0
    for d in entries:
        try:
            if not d.is_dir() or d.is_symlink():
                continue
            age = now - d.stat().st_mtime
            if age > RETAIN_S or (age > FAILED_KEEP_S and _failed_kept_expired(d, now)):
                remove_dir(d)
                removed += 1
        except OSError:
            continue
    return removed


def create_candidate(
    sid: str,
    script_path: Path,
    project_root: Path,
    script_rel: str,
    *,
    library: str | None,
    source_language: str = sourcelang.PYTHON,
    original_path: Path | None = None,
    original_rel: str | None = None,
    reference_files: tuple[str, ...] = (),
) -> ConvertCandidate:
    """建候选目录并**复制**原脚本（与大小合适的原输出图，当参考）；拍原项目指纹基线。失败时不留半个目录。"""
    project_root = Path(project_root)
    prune_expired()
    cdir = CONVERT_DIR / _check_sid(sid)
    reference_name = None
    try:
        # Windows 上候选目录 + 项目相对路径可能超 260 字符：Tavotto 自己的文件操作走长路径形式，
        # 交给 Codex 的 `-C` / 提示词里的 `cand.dir` 仍是普通形式
        ldir = longpath.long(cdir)
        ldir.mkdir(parents=True, exist_ok=False)
        base = script_path.read_bytes()
        # 候选目录在 Tavotto 数据目录里（不是项目）：这份是给 Agent 看的原脚本副本，不是用户脚本
        reference_copy = ldir / Path(script_rel).name
        reference_copy.write_bytes(base)
        if (
            original_path is not None
            and original_path.is_file()
            and not original_path.is_symlink()
            and original_path.suffix.lower() in _REFERENCE_EXT
            and original_path.stat().st_size <= REFERENCE_MAX_BYTES
        ):
            (ldir / REFERENCE_DIR).mkdir()
            reference_name = original_path.name
            (ldir / REFERENCE_DIR / reference_name).write_bytes(original_path.read_bytes())
        context = convertcontext.snapshot(
            project_root, script_rel, base, cdir, reference_files=reference_files
        )
        cand = ConvertCandidate(
            sid=sid,
            dir=cdir,
            project_root=project_root,
            script_rel=script_rel,
            script_path=script_path,
            base_bytes=base,
            base_sha256=_sha256(base),
            base_mode=script_path.stat().st_mode & 0o7777,
            library=library or None,
            source_language=source_language,
            context=context,
            original_rel=original_rel,
            reference_name=reference_name,
            tree_before=ai_figure_edit._tree(cdir) or {},
            project_before=ai_figure_edit.project_fingerprint(
                project_root, exclude=_own_files(script_rel)
            ),
        )
    except BaseException as exc:
        remove_dir(cdir)
        if longpath.is_too_long(exc):
            # 长路径形式仍放不下（单段超长、超 32767 等）：给闭集失败码，不当 internal_error
            raise ConvertError("workspace_path_too_long", 400) from exc
        raise
    return cand


def _own_files(script_rel: str) -> frozenset[str]:
    return frozenset(
        {Path(script_rel).as_posix(), registry.REGISTRY_NAME, registry.LEGACY_REGISTRY_NAME}
    )


def release(cand: ConvertCandidate) -> None:
    """会话收尾：通过检查、留存待采用的候选（含停住等用户决定 / 已装好等继续的）保留；其余（失败 / 取消 / 超时）删掉。"""
    if cand.extras.get("resume"):
        return  # 续跑里的候选：去留归 `run_resume`（它按结局落 ready / failed / 删除）
    if not cand.ready and cand.hold is None and not cand.late_installed and not cand.kept_failed:
        remove_dir(cand.dir)


def clear_redirect_area(cand) -> bool:
    """清空候选的改道区（含只读文件：chmod u+w 后重试一次）。回 True = 已不存在。删不掉回 False，由调用方决定怎么办。"""
    area = longpath.long(Path(cand.dir) / REDIRECT_DIRNAME)
    if not os.path.lexists(area):
        return True
    for attempt in range(2):
        try:
            if area.is_symlink() or not area.is_dir():
                area.unlink()
            else:
                shutil.rmtree(area)
        except OSError:
            if attempt:
                break
            for dp, dns, fns in os.walk(area):
                for name in (*dns, *fns):
                    full = os.path.join(dp, name)
                    try:
                        if not os.path.islink(full):
                            os.chmod(full, 0o700)
                    except OSError:
                        pass
            try:
                os.chmod(area, 0o700)
            except OSError:
                pass
        if not os.path.lexists(area):
            return True
    return not os.path.lexists(area)


def keep_failed(cand: ConvertCandidate) -> bool:
    """失败 / 超时（**不含用户取消**）而没有可采用的结果时，把候选目录留 `FAILED_KEEP_S`，只为诊断包「附带源码」
    能带上 AI 写出来却没通过的那份脚本。meta 标 `failed_kept`：`_load_meta` 对它一律 404，所以采用 / 续跑 / 丢弃 / 预览
    都够不到。没有候选文件（Agent 什么都没写出来）或写 meta 失败就不留（回 False，由调用方照旧删）。"""
    if cand.target.is_symlink() or not cand.target.is_file():
        return False
    if cand.new_bytes is None:
        # Agent 非零退出 / 超时 / 报告需要补充输入时提前退出，没走到提交前检查（那里才填 new_bytes）：
        # 直接认磁盘上写出来的那份
        try:
            cand.new_bytes = cand.target.read_bytes()
        except OSError:
            return False
    # 改道区里可能有用户数据的衍生文件（CSV…）：诊断只要脚本，这里不留；删不干净就整个不留（回 False，
    # 调用方照旧走 `release` 删整个候选目录），绝不在还有改道数据时标 failed_kept
    if not clear_redirect_area(cand):
        return False
    meta = {**_hold_meta(cand, STATE_FAILED_KEPT), "failed_kept_at": time.time()}
    meta.pop("context", None)
    meta.pop("project_before", None)
    try:
        _write_meta(cand.dir, meta)
    except OSError:
        return False
    cand.kept_failed = True
    return True


def prompt_for(cand: ConvertCandidate) -> str:
    prompt = ai_prompt_pack.convert_prompt(
        script=Path(cand.script_rel).name,
        target=cand.target_name,
        library=cand.library,
        source_language=cand.source_language,
        reference=f"{REFERENCE_DIR}/{cand.reference_name}" if cand.reference_name else None,
        project_root=cand.project_root,
        write_tool=bool(cand.extras.get("write_tool")),
    )
    hint = getattr(cand.extras.get("runner"), "runtime_hint", None)
    runtime = hint() if callable(hint) else {"status": "unknown", "verified": False}
    prompt += (
        "\n\n候选校验环境的只读规划线索（未启动解释器，未验证能力）："
        + json.dumps(runtime, ensure_ascii=False)
        + "\nCLI 的 PATH/python、Agent 自身解释器与候选校验 worker 可能不同。"
        "不能根据裸 python 的版本就认定用户的校验环境不支持；若检查能力，只针对这里指明的解释器。"
        "没有选定解释器时能力仍未知，不要猜版本或要求用户修复 CLI 自己的环境。"
        "新候选的实际 check/后端校验才是执行证据，环境也可能在用户确认准备后变化；"
        "保留必要能力检查，不能静默降级排版。"
    )
    return prompt + (
        f"\n\n只读项目上下文：先读 {convertcontext.MANIFEST}，其中 source 是原脚本的项目相对路径，"
        f"files 的逐项路径映射到 {convertcontext.DIRECTORY}/。这些是有界静态依赖快照，"
        "user_selected 是用户明确补充的参考文件；先读取其中的原始色表、数据或运行时信息，不能忽略后继续猜测。"
        "不是完整项目；omitted / limitations 表示未提供的证据，不能据此认定依赖不存在。"
        "input_read_policy 说明真实应用的读取语义：项目可能有用户已确认的数据映射，"
        "所以快照里没有的文件仍可能在应用内可读。映射只接管只读打开失败，"
        "不会改变 exists/is_file/glob 等文件系统探测。保留原脚本的输入路径串和读取方式，"
        "尤其不能把相对输入擅自改成绝对路径，或新增 exists 判断、捕获后跳过绘图来掩盖缺失输入；"
        "沿用原有可选分支，必需输入则实际读取，让失败交给 check 的修复循环。"
        "不凭快照缺项删除输出、替换数据或降级为部分图；不把项目缓存路径写入生成代码。"
        "redacted=true 表示只读快照已脱敏，sha256 是原资源摘要，snapshot_sha256 是所见副本摘要；"
        "脱敏占位符不是原始数据，不能把占位符当作常量搬进新代码。"
        "可用 list_dir(path=...) 浏览快照子目录并 read_file 读 helper / 数据。二进制字体可见其路径与摘要，"
        "校验时仍从原项目加载；沿用原项目字体，不因工具不能读取二进制而改用近似字体。"
        "候选采用后位于原脚本同目录。新代码必须保持原项目的相对路径语义：manifest 的 source"
        " 与 files[].path 都相对项目根，先计算资源相对 source 所在目录的路径，再以"
        " Path(__file__).resolve().parent 定位脚本相对资源；"
        "不能引用本次快照映射路径或候选缓存绝对路径。原项目本就存在的同名目录仍可使用。"
        "只能写指定的新 .py；快照、来源和清单都只读。"
    )


# --------------------------------------------------------------------------- 校验
def adopt_names(project_root: Path | str, script_rel: str, target_name: str) -> list[str]:
    """采用此刻会新建的文件（项目相对 posix 路径列表，现在恒为一个）：原脚本同目录、`<stem>.py`，重名自动加序号
    `_2` … `_99`（与 `_adopt_locked` 同一个选名规则，**只看不写**）。全占满回空表。原脚本不在其中。"""
    root = Path(project_root)
    parent_rel = Path(script_rel).parent
    stem = Path(target_name).stem
    for n in range(1, MAX_NUMBERED + 1):
        name = f"{stem}.py" if n == 1 else f"{stem}_{n}.py"
        rel = (parent_rel / name).as_posix()
        dest = projectenv.contained_path(root, rel)
        if dest is None:
            return []
        if not os.path.lexists(dest):
            return [rel]
    return []


def _prepare_shadow(cand: ConvertCandidate | ai_figure_edit.Candidate) -> str:
    """校验运行的影子脚本：保证候选目录里的 `cand.target` 就是 `cand.new_bytes`，回它在项目里将会在的位置
    （项目相对 posix）。转换：采用会选的名字；改图：原脚本自己的路径。选名只看不写；项目里什么都不建。"""
    data = cand.new_bytes or b""
    try:
        same = not cand.target.is_symlink() and cand.target.read_bytes() == data
    except OSError:
        same = False
    if not same:
        if cand.target.is_symlink():
            raise OSError("candidate_symlink")
        atomicio.write_bytes(cand.target, data)
    if not isinstance(cand, ConvertCandidate):
        return cand.script_rel
    names = adopt_names(cand.project_root, cand.script_rel, cand.target_name)
    # 名字全占满（采用也会失败）：用基础名；校验仍然只读不写项目
    return names[0] if names else (Path(cand.script_rel).parent / cand.target_name).as_posix()


def _static_uses_matplotlib(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name.split(".")[0] in rasterhint.MATPLOTLIB_FAMILY for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.split(".")[0] in rasterhint.MATPLOTLIB_FAMILY:
                return True
    return False


def normalize_outputs(cand: ConvertCandidate) -> dict | None:
    """Give this reviewable candidate its own output identity before any execution."""
    try:
        data = convertoutputs.normalize(cand.new_bytes or b"", cand.sid)
        if data != cand.new_bytes:
            if cand.target.is_symlink():
                raise ValueError("candidate_symlink")
            atomicio.write_bytes(cand.target, data)
            cand.new_bytes = data
    except (
        OSError,
        UnicodeError,
        SyntaxError,
        ValueError,
        StopIteration,
        tokenize.TokenError,
    ) as exc:
        return {"status": "error", "code": "convert_output_identity", "message": str(exc)}
    return None


def validation_roots(cand) -> tuple[str, ...]:
    """校验运行的 `write_roots`（唯一出处：登记键、探测、硬杀三处必须同一份）。

    授权根只有候选目录；另带**改道条目**（`writetripwire.redirect_entries`）：候选写进**项目**的文件（`data.csv` 写在数据旁，
    绝对路径或 chdir 后的相对路径）被 worker 换到 `<候选目录>/redirected/<项目相对路径>`——校验照样通过、用户项目零改动、
    Agent 没有理由为了过校验而删掉原脚本的输出写入。项目外且不在白名单的写仍是 `write_outside_roots`。"""
    return (
        str(cand.dir),
        *writetripwire.redirect_entries(str(cand.project_root), str(cand.dir / REDIRECT_DIRNAME)),
    )


MISSING_OUTPUTS_STATUS = "missing_outputs"
#: 校验结果里“校验跑通、出了图”的状态：缺输出的候选仍是可采用的（一轮修正之后），所以与 ok 同属成功类
VALIDATED_STATUSES = ("ok", MISSING_OUTPUTS_STATUS)
MISSING_OUTPUT_CHECK = "output.source"
MISSING_OUTPUT_REASON = "source_outputs_missing"


def _public(write: dict) -> dict:
    """Only the file name and the source line leave the module; the literal's directories stay local."""
    return {"name": write["name"], "line": write["line"]}


def _file_rows(writes: list[dict], judged: list | None, contents: dict) -> list[dict]:
    """One row per certain source write for the UI: `state` is `missing` or the content verdict
    (`match` | `differs` | `incomparable` + `reason`); `diffs` are coordinates only, never values. `[]` = not judged."""
    if judged is None:
        return []
    gone = {w["name"] for w in judged}
    rows = []
    for w in writes[: convertcontext.MAX_OUTPUT_EVIDENCE]:
        row = _public(w)
        if w["name"] in gone:
            row["state"] = "missing"
        else:
            got = contents.get(w["name"]) or {
                "status": convertcompare.INCOMPARABLE,
                "reason": "compare_failed",
            }
            row["state"] = got["status"]
            for key in ("reason", "diff_count", "diffs"):
                if key in got and (key == "reason" or got["status"] == convertcompare.DIFFERS):
                    row[key] = got[key]
        rows.append(row)
    return rows


def _output_evidence(cand: ConvertCandidate, out: dict) -> dict:
    """转换结果的非图形输出证据（#1810 线索 + #1809 校验判定）。**完整性永远 unknown**：名字有没有写出不证明内容 / 计算一致。

    `missing_outputs`：`None` = 没法判定（来源不是 R / MATLAB、没有能确定的写出、校验没有改道记录——沙盒 cwd 里的相对写入
    看不到、改道区没清干净）；`[]` = 能确定的写出都在这次校验里真的写出了；非空 = `[{"name", "line"}]`，这次运行没有写出它们
    （写了又删 / 写失败 / 根本没写，都以改道区里最后还在不在为准）。`output_check` 是同一结论的闭集：`written` | `missing` | `unknown`。
    `corrected`：先前某轮缺过、这一轮补齐了。"""
    references, source_truncated = convertcontext.file_reference_hints(
        cand.base_bytes, cand.script_path.suffix
    )
    raw_attempts = out.get("redirected_write_attempts")
    attempts = None
    if isinstance(raw_attempts, list):
        attempts = sorted(
            {
                name
                for item in raw_attempts
                if isinstance(item, str) and item and len(item) <= 1024
                if (name := convertcontext.evidence_basename(item)) is not None
            }
        )
    writes = convertsrcwrites.certain_writes(cand.base_bytes, cand.source_language)
    judged: list | None = None
    written = None
    # 只有改道记录真的在场才有资格判。项目目录 cwd：写入都落改道区；沙盒 cwd：相对写入落会话沙盒（校验后即销毁），
    # 由 worker 在结束时回报沙盒里最后还在的文件名（`sandbox_files`）。两处任一有就算写出；回报缺失或被截断时沙盒档不判。
    if writes and isinstance(raw_attempts, list) and cand.extras.get("redirect_cleared") is True:
        written = convertsrcwrites.written_names(longpath.long(cand.dir / REDIRECT_DIRNAME))
        if written is not None and workdir.mode_for(cand.project_root) == workdir.MODE_SANDBOX:
            sandbox = out.get("sandbox_files")
            listed = sandbox.get("names") if isinstance(sandbox, dict) else None
            if (
                not isinstance(listed, list)
                or sandbox.get("truncated")
                or not all(isinstance(n, str) for n in listed)
            ):
                written = None
            else:
                written |= {n.replace("\\", "/").rsplit("/", 1)[-1].casefold() for n in listed}
    contents: dict = {}
    if written is not None:
        judged = convertsrcwrites.missing(writes, written)
        # 内容核对必须趁候选文件还在改道区（沙盒文件已被 worker 拷进改道区）时做，之后候选目录里的这些文件随时会清掉
        contents = convertcompare.check_outputs(
            writes,
            project_root=cand.project_root,
            script_rel=cand.script_rel,
            area=Path(longpath.long(cand.dir / REDIRECT_DIRNAME)),
            written=written,
            inputs_read=out.get("inputs_read"),
        )
    seen = cand.extras.setdefault("missing_outputs_seen", set())
    corrected = judged is not None and not judged and bool(seen)
    if judged:
        seen.update(w["name"] for w in judged)
    return {
        "source_references": references,
        "source_truncated": source_truncated,
        "write_attempts": attempts[: convertcontext.MAX_OUTPUT_EVIDENCE]
        if attempts is not None
        else None,
        # The ledger is capped at 64. Equality is conservatively treated
        # as possibly truncated even when there happened to be exactly 64.
        "attempts_truncated": isinstance(raw_attempts, list)
        and (len(raw_attempts) >= 64 or len(attempts or ()) > convertcontext.MAX_OUTPUT_EVIDENCE),
        "completeness": "unknown",
        "source_writes": [_public(w) for w in writes[: convertcontext.MAX_OUTPUT_EVIDENCE]],
        "missing_outputs": [_public(w) for w in judged[: convertcontext.MAX_OUTPUT_EVIDENCE]]
        if judged is not None
        else None,
        "files": _file_rows(writes, judged, contents),
        "missing_truncated": judged is not None
        and len(judged) > convertcontext.MAX_OUTPUT_EVIDENCE,
        "output_check": "unknown" if judged is None else ("missing" if judged else "written"),
        "corrected": corrected,
    }


def run_validation(
    cand: ConvertCandidate | ai_figure_edit.Candidate, runner, *, evidence: list | None = None
) -> dict:
    """在用户同一解释器 / 同一路由下跑候选脚本一遍。

    `runner(figures_dir: str, script_rel: str, write_roots: tuple[str, ...]) -> {"stems": [...], "size_mm": [w, h] | None, "svg": str | None,
    "error": None | {"code": str, "message": str, "cause": str | None}}`（app 注入，走现有 probe 路径并在返回前退役它起的 worker）。
    **隔离写入（Codex #1277 P1）**：运行带写入根绊线（ADR 0141 的 `write_roots`，现有机制）——根只有候选目录（加 worker 自己的
    基础设施目录），所以候选脚本把相对路径输出（`out.png` / `data.csv`）写进项目目录时，在**写发生的那一刻**失败
    （`write_outside_roots`），用户文件根本没被打开写过；跑完的指纹复核只是兜底（绊线挡不住 C 层写）。
    候选是**影子脚本**（见下）：项目里不写任何文件；相对路径的数据读取与 cwd 判据同原脚本。
    回 `{"status": "ok" | "no_figure" | "error", ...}`。"""
    # Editing preserves source-owned output names; only conversion creates a new identity.
    if isinstance(cand, ConvertCandidate):
        issue = normalize_outputs(cand)
        if issue is not None:
            return issue
    cancel = cand.extras.get("cancel")
    checked_runner = getattr(runner, "with_images", runner) if evidence is not None else runner
    # 影子脚本（ADR 0143 修订）：候选字节留在候选目录，**项目里不写任何文件**——同步盘不会把它同步出去，
    # 也没有“项目里冒出文件 / 指纹被同步客户端搅动”这两类误伤。worker 读候选目录里的字节、以它在项目里的位置
    # 为 `__file__`（转换：采用会选的新名字；改图：原脚本自己的路径），cwd 仍是原脚本所在目录，
    # 写入根绊线只放行候选目录。登记键含写入根，所以改图的校验不会碰用户正在看的原脚本热会话。
    try:
        rel = _prepare_shadow(cand)
    except OSError as exc:
        code = "exists" if isinstance(exc, FileExistsError) else "write_failed"
        return {"status": "error", "code": f"stage_{code}", "message": str(exc)}
    roots_key = execspec.write_roots_key(validation_roots(cand))
    with shadowscript.shadow(cand.project_root, rel, cand.target, roots_key):
        deps = _ensure_dependencies(cand, rel)
        if deps is not None:
            return deps
        if cancel is not None and cancel.is_set():
            # 依赖旁路没报取消（调研 none / skipped / 不缺包）而取消已置位：不启动校验运行
            return {"status": "cancelled"}
        out, killed = _run_with_cancel(checked_runner, cand, rel, cancel)
        if killed:
            return {"status": "cancelled"}
        retry = _runtime_dependency_retry(cand, rel, out)
        if retry is not None:
            if "status" in retry:
                return retry
            out, killed = _run_with_cancel(checked_runner, cand, rel, cancel)
            if killed:
                return {"status": "cancelled"}
    if evidence is not None:
        from .agent_runner.media import from_wire

        evidence.extend(from_wire(out.get("images")))
    err = out.get("error")
    if err:
        code = str(err.get("code") or "run_failed")
        if code in NO_FIGURE_CODES:
            return {"status": "no_figure", "code": code}
        if ai_figure_edit.tripped_write_roots(code, err.get("cause")):
            # Keep the concrete failure as well as the scope guidance: the
            # rejected operation can be a file write, not just mkdir.
            violation = err.get("write_violation")
            detail = (
                "\nRejected write: " + json.dumps(violation, ensure_ascii=False)
                if isinstance(violation, dict) and violation
                else ""
            )
            return {
                "status": "error",
                "code": WRITE_OUTSIDE_ROOTS_CODE,
                "message": WRITE_OUTSIDE_HINT + detail,
            }
        return {
            "status": "error",
            "code": code,
            "message": str(err.get("message") or "")[:400],
            **({"cause": str(err["cause"])} if err.get("cause") else {}),
            **(
                {"module": err["module"]}
                if code == MISSING_DEPENDENCY_CODE and isinstance(err.get("module"), str)
                else {}
            ),
        }
    # Probe isolates per-figure failures so other pages remain usable. A
    # conversion, however, must not certify a candidate which lost some pages.
    if out.get("partial") or out.get("failed_figures") or out.get("dropped_figures"):
        failures = out.get("failed_figures") or []
        detail = "; ".join(
            f"{f.get('stem', 'figure')}: {f.get('code', 'capture_failed')}"
            for f in failures
            if isinstance(f, dict)
        )
        return {
            "status": "error",
            "code": "capture_incomplete",
            "message": (
                "Not all figures could be captured. "
                + detail
                + (
                    f" Dropped figures: {out['dropped_figures']}."
                    if out.get("dropped_figures")
                    else ""
                )
            )[:400],
        }
    if not out.get("stems"):
        return {"status": "no_figure", "code": "no_figures_captured"}
    output_evidence = None
    missing_outputs: list = []
    if isinstance(cand, ConvertCandidate):
        output_evidence = _output_evidence(cand, out)
        missing_outputs = output_evidence["missing_outputs"] or []
    return {
        "status": MISSING_OUTPUTS_STATUS if missing_outputs else "ok",
        "stems": list(out["stems"]),
        "size_mm": out.get("size_mm"),
        "svg": out.get("svg"),
        # 改图任务的 `check` 要数据指纹：runner 愿意给 manifest 就原样带上（转换任务不读）
        "manifests": out.get("manifests"),
        **({"snapshot": out["snapshot"]} if "snapshot" in out else {}),
        **({"output_evidence": output_evidence} if output_evidence is not None else {}),
        **({"source_sha256": out["source_sha256"]} if "source_sha256" in out else {}),
    }


def agent_check(cand: ConvertCandidate, *, evidence: list | None = None) -> tuple[bool, str]:
    """内置执行器 `check` 工具的回调（Agent 在候选里写完新脚本后自己要一次校验）→ `(是否通过, 给 Agent 看的一段报告)`。

    与流水线的提交前检查同一套规则（ADR 0143）：新文件在不在 → 语法 → 静态上用了 Matplotlib → 在用户同一路由下真跑一遍
    （`run_validation`，写入根绊线只开候选目录）。**不写任何用户文件**；报告只有稳定短码 + 校验运行的短消息。
    runner 由 app 经 `task_hooks["runner"]` 注入（`cand.extras["runner"]`），没有 = 不通过。"""
    try:
        data = cand.target.read_bytes() if not cand.target.is_symlink() else None
    except OSError:
        data = None
    if not data or not data.strip():
        return False, f"target_missing: create {cand.target_name} first"
    cand.new_bytes = data
    tree, problem = discover.parse_source(data.decode("utf-8", errors="replace"))
    if problem is not None:
        return False, f"syntax_error: line {problem.get('lineno')}: {problem.get('detail')}"
    if not _static_uses_matplotlib(tree):
        return False, "no_matplotlib_import: the new script must draw with Matplotlib"
    if convertfidelity.raster_drawing(tree):
        return False, (
            "raster_drawing: the candidate still paints text or shapes with Pillow. "
            "Use editable Matplotlib Text/Line/Patch objects, including mask geometry; "
            "reading photographs and measuring fonts are allowed. If exact conversion "
            "is unavailable, report TAVOTTO_NEEDS_INPUT instead of embedding the bitmap."
        )
    if convertcontext.transient_reference(tree, cand.dir):
        return False, "transient_resource_path: use the original project resource location"
    if not convertcontext.unchanged(cand.project_root, cand.context, snapshot_dir=cand.dir):
        return False, "convert_context_changed"
    runner = cand.extras.get("runner")
    if runner is None:
        return False, "check_unavailable"
    res = run_validation(cand, runner, evidence=evidence)
    if not convertcontext.unchanged(cand.project_root, cand.context, snapshot_dir=cand.dir):
        return False, "convert_context_changed"
    status = res.get("status")
    output = res.get("output_evidence")
    if status == MISSING_OUTPUTS_STATUS and isinstance(output, dict):
        names = [w["name"] for w in output["missing_outputs"]]
        told = cand.extras.setdefault("missing_outputs_told", set())
        if frozenset(names) not in told:
            # One report per distinct set: the Agent writes them, or stops insisting (the task's own correction is the other bound).
            told.add(frozenset(names))
            return False, (
                "missing_outputs: the source writes these files, but this candidate did not write them "
                "in the isolated validation run: "
                + json.dumps(names, ensure_ascii=False)
                + ". Add the writes with the original paths, data and calculations; if they cannot be "
                "retained, say so with TAVOTTO_NEEDS_INPUT."
            )
    if status in VALIDATED_STATUSES:
        count = len(res.get("stems") or [])
        message = f"check passed: {count} figure(s) captured"
        if status == MISSING_OUTPUTS_STATUS:
            message += "; still not written in validation (reported to the user): " + json.dumps(
                [w["name"] for w in output["missing_outputs"]], ensure_ascii=False
            )
        if isinstance(output, dict):
            message += (
                "; source filename references (may be inputs): "
                + json.dumps(output["source_references"], ensure_ascii=False)
                + "; redirected write attempts (not necessarily completed): "
                + json.dumps(output["write_attempts"], ensure_ascii=False)
                + ". This is partial evidence, not proof that source outputs are preserved."
                + " Compare the source and candidate, preserve required non-figure outputs,"
                + " and report TAVOTTO_NEEDS_INPUT if their semantics cannot be retained."
            )
            if output["source_truncated"] or output["attempts_truncated"]:
                message += " At least one filename list was truncated."
        if evidence is not None:
            message += f"; {len(evidence)} rendered preview(s) attached in capture order."
            if len(evidence) != count:
                message += " Visual evidence is incomplete (preview unavailable or image budget reached). Do not claim full visual verification."
            message += (
                " This runtime result does not certify fidelity. If the whole script is complete and there are no known "
                "data, semantic or missing-output problems, deliver it now and report visual differences for later review; "
                "do not start another edit/check cycle to polish pixels."
            )
        return True, message
    detail = " ".join(str(res.get(k) or "") for k in ("code", "message")).strip()
    return False, f"check failed ({status}): {detail}"[:1500]


def _run_with_cancel(runner, cand: ConvertCandidate, rel: str, cancel) -> tuple[dict, bool]:
    """跑校验运行；运行中取消到来时，若 runner 带 `force_cancel(figures_dir, rel, write_roots)`（app 注入，= `pool.force_cancel`
    的同键硬杀）就当场结束在跑的探测。回 `(输出, 是否因取消被硬杀)`。runner 没有该入口（纯引擎单测）则等同直接调用。"""
    figures_dir, roots = str(cand.project_root), validation_roots(cand)
    if isinstance(cand, ConvertCandidate):
        # Only what THIS run wrote may count as a produced output: an earlier round's file must not vouch for it.
        cand.extras["redirect_cleared"] = clear_redirect_area(cand)
    # 每次校验执行都从空的改道区开始（agent_check / 提交前 / 依赖重试 / 续跑共用同一候选目录），
    # 否则 `open(p, 'x')` 第二次失败、追加再读的脚本累积数据；删不掉就明确失败，不拿旧数据继续
    if not clear_redirect_area(cand):
        return {
            "error": {
                "code": "redirect_area_not_clearable",
                "message": "The candidate's redirect area from a previous run could not be cleared.",
            }
        }, False
    killer = getattr(runner, "force_cancel", None)
    if cancel is None or killer is None:
        return runner(figures_dir, rel, roots) or {}, False
    done = threading.Event()
    fired = threading.Event()

    def watch() -> None:
        while not done.wait(0.05):
            if cancel.is_set():
                fired.set()
                try:
                    killer(figures_dir, rel, roots)
                except Exception:  # noqa: BLE001 —— 硬杀失败不改变结论：探测自己会跑完 / 超时
                    pass
                return

    t = threading.Thread(target=watch, name="convert-cancel-watch", daemon=True)
    t.start()
    try:
        out = runner(figures_dir, rel, roots) or {}
    finally:
        done.set()
        t.join(5)
    return out, fired.is_set()


def _ensure_dependencies(cand: ConvertCandidate, rel: str) -> dict | None:
    """校验运行前：新脚本要的包缺了就按 `convertdeps` 的规则处理（自动装 / 停住等用户决定 / 什么都不做）。回 None = 继续跑校验；
    回 dict = 这就是校验结论：安装失败（不可修正：让 Agent 改代码解决不了装包失败）、被取消、或停住等用户决定。
    钩子由 app 注入（`cand.extras["deps"]`）；没接钩子（纯引擎调用方 / 多数单测）不做任何依赖动作。
    `cand.extras["cancel"]`（任务的取消标记 / 续跑作业的取消标记）原样传给钩子，装依赖的动作据此停手。"""
    hook = cand.extras.get("deps")
    if hook is None:
        return None
    # 校验运行报 missing_dependency 点名的模块（静态扫描看不见的惰性依赖）：并入同一棵决定树；没有就按 3 参调用（兼容既有钩子）
    runtime = tuple(cand.extras.get("runtime_modules") or ())
    extra = {"runtime_modules": runtime} if runtime else {}
    try:
        got = hook(str(cand.project_root), rel, cand.extras.get("cancel"), **extra) or {}
    except Exception:  # noqa: BLE001 —— 依赖旁路的任何异常都不该让校验崩：当作没装，让运行自己如实失败
        return None
    status = got.get("status")
    if status == DEPS_INSTALLED:
        # 并入（不覆盖）：「继续」从 `deps_installed` 重建的候选已带着先前装的包，这一轮没装新的也不能把记录抹掉
        cand.installed = list(dict.fromkeys([*cand.installed, *(got.get("installed") or [])]))
        cancel = cand.extras.get("cancel")
        if cancel is not None and cancel.is_set():
            # 装好了、而取消已置位（首跑与续跑同一语义）：修复层拒绝了晚到的取消（环境已换代）。不再往下跑校验（违背用户的停止意图），
            # 也不删候选——续跑由 `run_resume`、首跑由适配器的 `hold` 停在「已装好、等你继续」
            return {"status": DEPS_INSTALLED_STOPPED}
        return None
    if status == DEPS_CANCELLED:
        return {"status": "cancelled"}
    if status == DEPS_HOLD and isinstance(got.get("card"), dict):
        cand.hold = {**got["card"], **({"notice": got["code"]} if got.get("code") else {})}
        return {"status": "error", "code": DEPENDENCY_DECISION, "message": ""}
    if status == DEPS_FAILED:
        return {
            "status": "error",
            "code": DEPENDENCY_INSTALL_FAILED,
            "message": "",
            "installer_code": str(got.get("code") or ""),
            "packages": list(got.get("missing") or []),
        }
    return None


def _runtime_dependency_retry(cand: ConvertCandidate, rel: str, out: dict) -> dict | None:
    """校验运行报 `missing_dependency` 且点名了模块（静态扫描看不见的惰性依赖，如 `pandas.read_excel` → openpyxl）：把它并入依赖决定，
    走与静态缺包同一棵决定树（`_ensure_dependencies` → `convertdeps`）。回 None = 照旧（没点名 / 没接钩子 / 已重跑过 / 没装上任何东西，
    由调用方把原来的 `missing_dependency` 如实报出）；回 `{}` = 装好了，调用方重跑校验**一次**；回带 `status` 的 dict = 这就是校验结论
    （停住等用户决定 / 安装失败 / 取消）。每个候选每个进程内最多重跑一次，装了又报缺包不会循环。"""
    err = out.get("error") or {}
    module = str(err.get("module") or "")
    if (
        err.get("code") != MISSING_DEPENDENCY_CODE
        or not module
        or cand.extras.get("deps") is None
        or cand.extras.get("runtime_retried")
    ):
        return None
    cand.extras["runtime_retried"] = True
    modules = list(cand.extras.get("runtime_modules") or ())
    if module not in modules:
        modules.append(module)
    cand.extras["runtime_modules"] = modules
    before = list(cand.installed)
    deps = _ensure_dependencies(cand, rel)
    if deps is not None:
        return deps
    return {} if cand.installed != before else None


def comparison_of(cand: ConvertCandidate, validation: dict) -> dict:
    """给对照视图的版式数据：原图（尺寸、字节、摘要）与新版（图幅 mm、图个数）；两边的宽高比与差。
    **不做像素差**：原件是位图而新版是矢量重画，逐像素差没有可辩护的含义，给人并排看。"""
    original: dict | None = None
    if cand.original_rel:
        p = cand.project_root / cand.original_rel
        try:
            data = p.read_bytes()
            dims = image_dimensions(data)
            original = {
                "path": cand.original_rel,
                "bytes": len(data),
                "sha256": _sha256(data),
                "width_px": dims[0] if dims else None,
                "height_px": dims[1] if dims else None,
            }
        except OSError:
            original = None
    size_mm = validation.get("size_mm")
    new = {
        "figures": len(validation.get("stems") or []),
        "width_mm": float(size_mm[0]) if size_mm else None,
        "height_mm": float(size_mm[1]) if size_mm else None,
    }
    aspect_delta = None
    if original and original.get("width_px") and new["width_mm"] and new["height_mm"]:
        a = original["width_px"] / original["height_px"]
        b = new["width_mm"] / new["height_mm"]
        aspect_delta = round(abs(a - b) / a, 4)
    return {
        "original": original,
        "candidate": new,
        "aspect_delta": aspect_delta,
        "pixel_diff": None,
        # 没有原图可比 = 未对照验证（四态 unknown）：R / MATLAB 从不被运行，界面据此说一句“请并排看一眼再采用”
        "reference": original["path"] if original else None,
        "verification": VERIFICATION_SIDE_BY_SIDE if original else VERIFICATION_UNKNOWN,
        **(
            {"output_evidence": validation["output_evidence"]}
            if isinstance(validation.get("output_evidence"), dict)
            else {}
        ),
    }


# --------------------------------------------------------------------------- 适配器
def _check(cid: str, stage: str, role: str, verdict: str, reason: str | None = None, **observed):
    return CheckResult(
        id=cid,
        layer="L2" if cid.startswith("render.") else "L1",
        stage=stage,
        role=role,
        verdict=verdict,
        reason_code=reason,
        observed=observed,
        kind="persistence" if cid.startswith("project.") else "figure",
    )


def write_denied(cand: ConvertCandidate) -> bool:
    """本次 Codex 运行事实是否显示“写入被拒”，三种形状：
    1. 有文件改动失败（`file_changes_failed`）或命令被拒绝（`commands_declined`）；
    2. 沙盒起不来、命令在启动前就被策略拒绝（TVD-BCZ0，Windows）：收到过事件、回合正常结束（`last_event == turn.completed`），
       却 0 条命令、0 个文件改动——事件流里没有任何 command_execution，第 1 条抓不到。
    3. Tavotto 代写工具（`convertwrite`，`cand.extras["target_tool"]`）被调用过却没有一次成功（返回了闭集失败码）。
    事实由桥在每次 CLI 进程结束时合并（`ai_agents.merge_run_facts`）放进 `cand.extras["run_facts"]`；没有事实（内置执行器等）= False。
    只在“目标文件缺失”时才拿来改失败码，不影响其它路径。"""
    tool = cand.extras.get("target_tool")
    if isinstance(tool, dict) and int(tool.get("calls") or 0) > 0 and not tool.get("ok"):
        return True
    facts = cand.extras.get("run_facts")
    if not isinstance(facts, dict):
        return False
    if (
        int(facts.get("file_changes_failed") or 0) > 0
        or int(facts.get("commands_declined") or 0) > 0
    ):
        return True
    return (
        int(facts.get("events") or 0) > 0
        and facts.get("last_event") == "turn.completed"
        and int(facts.get("commands") or 0) == 0
        and int(facts.get("file_changes") or 0) == 0
    )


def _correction_pending(run) -> bool:
    """任务编排器此刻还会不会为一次失败再开一轮有界修正（与 `ai_tasks._admit_correction` 的预算判据同一处读数）。
    缺输出这种“修一次、修不好也不挡采用”的失败，只在它为真时才记成失败。"""
    budget = run.envelope.budget
    if budget.max_corrections <= 0:
        return False
    return all(run.used[k] < budget.limit(k) for k in ("corrections", "agent_runs"))


def _failure_check(result: dict, st: str) -> CheckResult:
    """校验运行没通过 → 一条 `render.capture` 检查（任务的提交前验证与续跑共用，原因码闭集只写这一处）。"""
    if result["status"] == "cancelled":
        return _check("render.capture", st, "goal", UNKNOWN, "cancelled")
    if result["status"] == "no_figure":
        return _check("render.capture", st, "goal", FAILED, "no_matplotlib_figure")
    code = result.get("code")
    if code == DEPENDENCY_DECISION:
        return _check("render.capture", st, "goal", FAILED, "dependency_decision")
    if code == MISSING_DEPENDENCY_CODE:
        return _check("render.capture", st, "goal", FAILED, "missing_dependency")
    if code == DEPENDENCY_INSTALL_FAILED:
        return _check(
            "render.capture",
            st,
            "goal",
            FAILED,
            "dependency_install_failed",
            installer_code=result.get("installer_code"),
            packages=result.get("packages"),
        )
    return _check(
        "render.capture",
        st,
        "goal",
        FAILED,
        "run_failed",
        code=code,
        detail=result.get("message") or "",
    )


class ConvertAdapter:
    """`convert_to_editable`：读原脚本，另写一份 Matplotlib 版新脚本（只在候选工作区里）。"""

    task_type = TASK_TYPE

    def validate(self, envelope) -> list[str]:
        problems = []
        if envelope.executor == ai_tasks.DETERMINISTIC:
            problems.append("executor_must_be_agent")
        if len(envelope.allowed_writes) != 1 or "/" in envelope.allowed_writes[0]:
            problems.append("exactly_one_new_file")
        return problems

    def plan(self, envelope):
        return ai_tasks.Plan(steps=("execute",))

    def verify(self, stage: str, run, cand: ConvertCandidate) -> list[CheckResult]:
        if stage == "precommit":
            return self._precommit(run, cand)
        if not cand.ready:
            return [_check("commit.staged", stage, "integrity", FAILED, "not_staged")]
        return [_check("commit.staged", stage, "integrity", VERIFIED)]

    def _precommit(self, run, cand: ConvertCandidate) -> list[CheckResult]:
        st = "precommit"
        out: list[CheckResult] = []
        tree = ai_figure_edit._tree(cand.dir)
        if tree is None:
            out.append(_check("candidate.tree", st, "integrity", UNKNOWN, "candidate_over_budget"))
        else:
            changed = sorted(
                k
                for k in cand.tree_before.keys() | tree.keys()
                if k != cand.target_name and cand.tree_before.get(k) != tree.get(k)
            )
            out.append(
                _check(
                    "candidate.tree", st, "integrity", FAILED, "other_file_changed", files=changed
                )
                if changed
                else _check("candidate.tree", st, "integrity", VERIFIED)
            )
        try:
            cand.new_bytes = cand.target.read_bytes() if not cand.target.is_symlink() else None
        except OSError:
            cand.new_bytes = None
        if not cand.new_bytes or not cand.new_bytes.strip():
            reason = "agent_write_denied" if write_denied(cand) else "target_missing"
            out.append(_check("candidate.target", st, "integrity", FAILED, reason))
            out += self._project_untouched(cand, st)
            return out
        out.append(_check("candidate.target", st, "integrity", VERIFIED))
        text = cand.new_bytes.decode("utf-8", errors="replace")
        tree_, problem = discover.parse_source(text)
        if problem is not None:
            out.append(
                _check(
                    "candidate.syntax",
                    st,
                    "integrity",
                    FAILED,
                    "syntax_error",
                    lineno=problem.get("lineno"),
                    detail=problem.get("detail"),
                )
            )
        else:
            out.append(_check("candidate.syntax", st, "integrity", VERIFIED))
            out.append(
                _check("candidate.matplotlib", st, "goal", VERIFIED)
                if _static_uses_matplotlib(tree_)
                else _check("candidate.matplotlib", st, "goal", FAILED, "no_matplotlib_import")
            )
        if tree_ is not None and convertcontext.transient_reference(tree_, cand.dir):
            out.append(
                _check("candidate.resources", st, "integrity", FAILED, "transient_resource_path")
            )
        if tree_ is not None and convertfidelity.raster_drawing(tree_):
            out.append(_check("candidate.editable", st, "goal", FAILED, "raster_drawing"))
        out += self._project_untouched(cand, st)
        if any(c.verdict != VERIFIED for c in out):
            return out  # 静态检查都没过就不浪费一次真运行
        rendered = self._render(run, cand, st)
        # 校验运行会在原脚本旁真跑候选：它写相对路径输出（out.png 之类）就会改到项目文件，所以跑完要再核一遍
        after = [c for c in self._project_untouched(cand, st) if c.verdict != VERIFIED]
        if (cand.hold is not None or cand.late_installed) and after:
            # 依赖调查期间项目被动了：完整性闸门先于“停住等用户决定”。不进依赖等待、不留存候选，
            # 结局同不缺依赖时的完整性失败（“停住”那条伪失败不算证据，丢掉）
            cand.hold = None
            cand.late_installed = False
            return out + after
        return out + rendered + after

    def _project_untouched(self, cand: ConvertCandidate, st: str) -> list[CheckResult]:
        out = []
        if not convertcontext.unchanged(cand.project_root, cand.context, snapshot_dir=cand.dir):
            out.append(
                _check("project.context", st, "integrity", FAILED, "convert_context_changed")
            )
        try:
            now = cand.script_path.read_bytes()
        except OSError:
            now = None
        out.append(
            _check("project.target", st, "integrity", VERIFIED)
            if now == cand.base_bytes
            else _check("project.target", st, "integrity", FAILED, "target_changed_in_project")
        )
        changed = ai_figure_edit.fingerprint_changes(
            cand.project_before,
            ai_figure_edit.project_fingerprint(
                cand.project_root, exclude=_own_files(cand.script_rel)
            ),
        )
        if changed is None:
            out.append(_check("project.untouched", st, "integrity", UNKNOWN, "project_over_budget"))
        elif changed:
            # 同步盘（坚果云 / Dropbox / OneDrive / iCloud …）里的项目：变化更可能来自同步客户端而不是校验运行。
            # 指纹已排除客户端自己的临时 / 冲突文件（`syncnoise`），剩下的仍判失败（用户文件真的变了），
            # 但换一句能说“可能是同步盘在同步”的原因码；`sync_folder` 同时写进 observed。
            sync = syncnoise.in_sync_folder(cand.project_root)
            out.append(
                _check(
                    "project.untouched",
                    st,
                    "integrity",
                    FAILED,
                    PROJECT_CHANGED_SYNC_REASON if sync else PROJECT_CHANGED_REASON,
                    files=changed[:MAX_CHANGED_FILES],
                    total=len(changed),
                    sync_folder=sync,
                )
            )
        else:
            out.append(_check("project.untouched", st, "integrity", VERIFIED))
        return out

    def _render(self, run, cand: ConvertCandidate, st: str) -> list[CheckResult]:
        runner = cand.extras.get("runner")
        if runner is None:
            return [_check("render.capture", st, "goal", UNKNOWN, "render_not_wired")]
        try:
            run.charge("renders")
        except ai_tasks.BudgetExceeded:
            return [_check("render.capture", st, "goal", UNKNOWN, "render_budget")]
        cancel = getattr(run, "cancel_event", None)
        if cancel is not None:
            cand.extras["cancel"] = cancel
        result = run_validation(cand, runner)
        cand.extras["validation"] = result
        if result["status"] == DEPS_INSTALLED_STOPPED:
            cand.late_installed = True  # 候选要留（`hold` / `discard` 据此）；这条检查只是占位，`hold` 紧接着以 needs_input 终局
            return [_check("render.capture", st, "goal", UNKNOWN, DEPENDENCY_INSTALLED_LATE_REASON)]
        if result["status"] in VALIDATED_STATUSES:
            cand.comparison = comparison_of(cand, result)
            svg = result.get("svg")
            cand.preview_svg = (
                svg if isinstance(svg, str) and len(svg) <= PREVIEW_MAX_BYTES else None
            )
            checks = [
                _check("render.capture", st, "goal", VERIFIED, stems=result["stems"]),
            ]
            if result["status"] == MISSING_OUTPUTS_STATUS and _correction_pending(run):
                # 只有“接着真会修正”才判失败：否则（修正已用过 / 没预算）结果照常交给用户，缺项随 comparison 带出
                missing = result["output_evidence"]["missing_outputs"]
                checks.append(
                    _check(
                        MISSING_OUTPUT_CHECK,
                        st,
                        "goal",
                        FAILED,
                        MISSING_OUTPUT_REASON,
                        files=[w["name"] for w in missing],
                    )
                )
            return checks
        return [_failure_check(result, st)]

    def hold(self, cand: ConvertCandidate):
        """提交前验证之后的“停住”口（`ai_tasks._verify_precommit`）：校验运行前发现要用户先决定装包 / 换环境时，
        把候选留存成 `awaiting_dependencies`（候选目录 + meta.json，不碰用户文件），任务以 `needs_input` 终局，
        卡片事实随结局的 `unmet[].data` 交给界面；用户点了主按钮由 `resume` 接着走**同一个候选**（不重跑 Agent）。"""
        if cand.late_installed:
            # 首跑里停止来得太晚（依赖步骤已过安装提交点）：环境已换代，候选留存成 `deps_installed`，任务以 needs_input 终局；
            # 取消路径（`halted`）不会再看到它——NeedsInput 在循环前抛出。不自动校验，等用户点「继续」或「放弃」
            stage_installed(cand)
            return ai_tasks.NeedsInput(
                "",
                reason_code=DEPENDENCY_INSTALLED_LATE_REASON,
                data={"installed": list(cand.installed)},
            )
        if cand.hold is None:
            return None
        stage_hold(cand)
        return ai_tasks.NeedsInput("", reason_code=DEPENDENCY_DECISION_REASON, data=dict(cand.hold))

    def settle_hold_on_cancel(self, cand: ConvertCandidate) -> bool:
        """取消已置位时问适配器：这次停住还要不要保留？环境已被改（`late_installed`，依赖装好后才收到停止）必须留成
        `deps_installed`；普通等待（system / uncommon / ask_once 卡）环境没动，取消赢：放掉停住态，执行器 `discard` 会删候选。"""
        if cand.late_installed:
            return True
        cand.hold = None
        return False

    def correction(self, run, failed: list[CheckResult]) -> dict | None:
        target = run.envelope.allowed_writes[0] if run.envelope.allowed_writes else "新文件"
        prompt = correction_prompt(target, failed)
        return None if prompt is None else {"prompt": prompt}

    def explain(self, outcome: str, unmet: list[dict]) -> dict:
        params: dict = {"unmet": [u["constraint_id"] for u in unmet]}
        if outcome == "needs_input":
            # Agent 说“哪一步换不了”的那一句（已清洗、有长度上限）；只随任务结局给界面，不进日志 / 遥测
            reasons = [str(u.get("detail") or "") for u in unmet if u.get("detail")]
            params["reason"] = reasons[0] if reasons else ""
        return {"message_key": f"task.{TASK_TYPE}.{outcome}", "params": params}


def correction_prompt(target: str, failed: list[CheckResult]) -> str | None:
    """可修正失败 → 写给 Agent 的修正指令；有任何一条不在闭集里（或没有失败）回 None（= 不可修）。
    任务内的修正（`ConvertAdapter.correction`）与装依赖后的续跑修正（`run_resume`）共用这一处，文字不会分叉。"""
    lines = []
    for c in failed:
        text = convert_fix_text((c.id, c.reason_code), {**c.observed, "target": target})
        if text is None:
            return None
        lines.append(text)
    if not lines:
        return None
    return ai_prompt_pack.correction_prompt(ai_prompt_pack.DEFAULT, lines)


def convert_fix_text(key: tuple[str, str | None], observed: dict) -> str | None:
    """可修正失败 → 写给 Agent 的一句。语法 / 目标缺失 / 副本被动与 `figure_edit` 同一套文字；本任务特有的在 Prompt Pack 的
    convert 一节。不在闭集里回 None（= 不可修）。"""
    own = ai_prompt_pack.convert_fix_text(key, observed)
    if own is not None:
        return own
    if key == ("candidate.syntax", "syntax_error"):
        return ai_prompt_pack.fix_text(ai_prompt_pack.DEFAULT, key, observed)  # type: ignore[arg-type]
    return None


# --------------------------------------------------------------------------- 执行器（AI 桥的那一次 CLI 运行）
def clean_needs_input_reason(text: str) -> str:
    """清洗补充输入原因；有代码围栏时保留换行，超长命令不截断后交给用户。"""
    if re.search(r"(?m)^\s*(?:```|~~~)", text):
        # Newlines are executable syntax in R/Python/MATLAB examples. Never
        # flatten a fenced command into a different command or truncate it.
        clean = re.sub(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text.replace("\r\n", "\n").replace("\r", "\n")
        )
        if len(clean.strip()) <= NEEDS_INPUT_REASON_MAX:
            return clean.strip()
        return "Additional input is required. The agent's explanation exceeds the display limit; request a shorter explanation with complete commands."
    one = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or ""))
    one = re.sub(r"\s+", " ", one).strip()
    # Strip only a balanced wrapper; stripping individual backticks corrupts a
    # leading function/command followed by explanatory text.
    for wrapper in ("**", "__", "`", "*", "_"):
        if one.startswith(wrapper) and one.endswith(wrapper) and len(one) > 2 * len(wrapper):
            one = one[len(wrapper) : -len(wrapper)].strip()
    if len(one) > NEEDS_INPUT_REASON_MAX:
        # Never offer a silently chopped command as executable guidance. Keep
        # complete sentences only, or a plain bounded explanation if none fit.
        prefix = one[:NEEDS_INPUT_REASON_MAX]
        boundary = max(prefix.rfind("。"), prefix.rfind(". "), prefix.rfind("; "))
        if boundary >= 0 and prefix[: boundary + 1].count("`") % 2 == 0:
            return prefix[: boundary + 1].rstrip()
        return "Additional input is required. The agent's explanation exceeds the display limit; request a shorter explanation with complete commands."
    return one


def needs_input_reason(transcript) -> str | None:
    """Agent 的回答里有没有 `TAVOTTO_NEEDS_INPUT: <原因>`（行首；只看完整回答 `message`，不看工具输出 / 思考）。
    有 → 清洗后的原因（可能为空串，表示只给了标记）；没有 → None。多条取最后一条（最终说法）。"""
    found: str | None = None
    for item in transcript or []:
        if not isinstance(item, dict) or item.get("kind") != "message":
            continue
        text = str(item.get("text") or "")
        for m in _NEEDS_INPUT_RE.finditer(text):
            found = clean_needs_input_reason(text[m.start(1) :])
    return found


class ConvertExecutor(ai_figure_edit.BridgeExecutor):
    """`commit` = 把通过检查的候选留存待采用（候选目录 + meta.json）；**不写任何用户文件**。

    Agent 运行结束后的回答带着 `TAVOTTO_NEEDS_INPUT:` 标记 → `NeedsInput`，即使已写出草稿。
    运行成功不能覆盖 Agent 明确报告的保真缺口；没有标记照旧交给提交前检查。"""

    writes_user_files = False

    def __init__(self, *args, transcript=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._transcript = transcript

    def _stop_if_needs_input(self, cand: ConvertCandidate) -> None:
        if self._transcript is None:
            return
        try:
            reason = needs_input_reason(self._transcript())
        except Exception:  # noqa: BLE001 —— 读转录失败当作没有标记
            return
        if reason is not None:
            raise NeedsInput(reason)

    def execute(self, run) -> ConvertCandidate:
        try:
            cand = super().execute(run)
            self._stop_if_needs_input(cand)
        except Exception:
            # 非零退出 / 超时 / TAVOTTO_NEEDS_INPUT：`execute` 抛出时任务核心还没拿到候选，不会调 `discard`，
            # 桥收尾的 `release` 会把已写出的草稿删掉。这里先留（用户取消与没写出文件的不留）
            if not run.cancelled() and not self.cand.extras.get("resume"):
                keep_failed(self.cand)
            raise
        return cand

    def correct(self, run, cand: ConvertCandidate, feedback: dict) -> ConvertCandidate:
        cand = super().correct(run, cand, feedback)
        self._stop_if_needs_input(cand)
        return cand

    def commit(self, run, cand: ConvertCandidate) -> None:
        stage(cand)

    def discard(self, run, cand: ConvertCandidate) -> None:
        if cand.hold is not None or cand.late_installed:
            return  # 停住等用户决定的候选要留着（`resume` 接着走它）；取消 / 超时等其余结局不会设 hold
        if cand.extras.get("resume") and not run.cancelled():
            return  # 续跑里的修正没过：候选留给 `run_resume` 落成 failed（状态可读、不是 failed_kept）
        if not run.cancelled() and keep_failed(cand):
            return  # 失败 / 超时：留给诊断包（不可采用 / 续跑）；用户取消照旧立即删
        remove_dir(cand.dir)


def stage(cand: ConvertCandidate) -> None:
    if cand.new_bytes is None:
        raise TaskError("candidate_missing", cand.target_name)
    meta = {
        "sid": cand.sid,
        "state": "ready",
        "project": str(cand.project_root.resolve()),
        "script_rel": cand.script_rel,
        "base_sha256": cand.base_sha256,
        "base_mode": cand.base_mode,
        "candidate_sha256": _sha256(cand.new_bytes),
        "target_name": cand.target_name,
        "library": cand.library,
        "source_language": cand.source_language,
        "context": cand.context,
        "installed": list(cand.installed),
        "original_rel": cand.original_rel,
        "comparison": cand.comparison,
        "has_preview": bool(cand.preview_svg),
        # 「让 AI 再对一次」要从 ready 候选还原出能再校验的候选，基线只能是起跑时那份
        "project_before": cand.project_before,
        **({"ai": cand.extras["ai"]} if isinstance(cand.extras.get("ai"), dict) else {}),
        "created": time.time(),
    }
    try:
        if cand.preview_svg:
            longpath.long(cand.dir / PREVIEW_NAME).write_text(cand.preview_svg, encoding="utf-8")
        _write_meta(cand.dir, meta)
    except OSError as exc:
        raise TaskError("stage_failed", type(exc).__name__) from exc
    cand.ready = True


def _hold_meta(cand: ConvertCandidate, state: str) -> dict:
    """停住类留存（等依赖决定 / 已装好等继续）共用的 meta：候选脚本字节的摘要一并记下，`resume` 接着走的必须就是停住时的那份。"""
    return {
        "sid": cand.sid,
        "state": state,
        "project": str(cand.project_root.resolve()),
        "script_rel": cand.script_rel,
        "base_sha256": cand.base_sha256,
        "base_mode": cand.base_mode,
        "candidate_sha256": _sha256(cand.new_bytes or b""),
        "target_name": cand.target_name,
        "library": cand.library,
        "source_language": cand.source_language,
        "context": cand.context,
        "installed": list(cand.installed),
        "original_rel": cand.original_rel,
        "reference_name": cand.reference_name,
        # 原会话的连接（Agent / 模型 / 强度 / 接口）：续跑里若要让同一个 Agent 修正一次，用的就是它
        **({"ai": cand.extras["ai"]} if isinstance(cand.extras.get("ai"), dict) else {}),
        # 起跑时拍下的项目指纹：续跑的复核基线只能是它（不能用“此刻”的项目重建，否则停住期间的改动被洗白）
        "project_before": cand.project_before,
        "created": time.time(),
    }


def _write_hold_meta(cand: ConvertCandidate, meta: dict) -> None:
    try:
        _write_meta(cand.dir, meta)
    except OSError as exc:
        raise TaskError("stage_failed", type(exc).__name__) from exc


def stage_hold(cand: ConvertCandidate) -> None:
    """校验运行前停住：把候选留存成 `awaiting_dependencies`（meta.json 里带卡片事实）。**不碰用户文件。**"""
    if cand.new_bytes is None or cand.hold is None:
        raise TaskError("candidate_missing", cand.target_name)
    _write_hold_meta(cand, {**_hold_meta(cand, STATE_AWAITING), "dependency_card": cand.hold})


def stage_installed(cand: ConvertCandidate) -> None:
    """首跑里依赖已装好而停止来得太晚：候选留存成 `deps_installed`（与续跑里同一情形同一状态）。**不碰用户文件。**"""
    if cand.new_bytes is None:
        raise TaskError("candidate_missing", cand.target_name)
    _write_hold_meta(cand, _hold_meta(cand, STATE_INSTALLED))


#: 转换任务的总时限（秒）：基线与 `ai_bridge.TIMEOUT_S` / `ai_tasks.Budget.max_wall_s` 默认同值；
#: 耗时随源脚本规模上升（真模型实测 97 行约 250 s、391 行约 360 s，慢中转还要乘几倍），
#: 所以按行数线性放宽、封顶。只影响转换，改图等其它 AI 任务仍是基线。
CONVERT_TIMEOUT_BASE_S = 900
CONVERT_TIMEOUT_PER_LINE_S = 2
CONVERT_TIMEOUT_MAX_S = 1800


def convert_timeout_s(lines: int) -> int:
    """转换任务总时限 = 基线 900 s + 每行 2 s，封顶 1800 s（约 450 行起到顶）。纯函数；负数 / 非数当 0 行。"""
    try:
        n = max(0, int(lines))
    except (TypeError, ValueError):
        n = 0
    return min(CONVERT_TIMEOUT_MAX_S, CONVERT_TIMEOUT_BASE_S + CONVERT_TIMEOUT_PER_LINE_S * n)


def source_line_count(data: bytes) -> int:
    """源脚本行数（按 `\n` 计；末行无换行也算一行；空文件 0）。"""
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def envelope_for(
    *,
    agent: str,
    project_key: str,
    cand: ConvertCandidate,
    prompt: str,
    rid: str | None,
    correction_round: bool = False,
) -> ai_tasks.TaskEnvelope:
    refs = [{"kind": "script", "path_rel": cand.script_rel, "sha256": cand.base_sha256}]
    wall = convert_timeout_s(source_line_count(getattr(cand, "base_bytes", b"")))
    # 桥的进程看门狗读这一项（基线 + 额外），任务核心的墙钟预算读下面的 max_wall_s：两处同一个数
    if isinstance(getattr(cand, "extras", None), dict):
        cand.extras["timeout_extra_s"] = wall - CONVERT_TIMEOUT_BASE_S
    if cand.original_rel:
        refs.append({"kind": "figure", "path_rel": cand.original_rel})
    return ai_tasks.TaskEnvelope.from_dict(
        {
            "schema_version": ai_tasks.SCHEMA_VERSION,
            "task_type": TASK_TYPE,
            "project_ref": {"project_key": project_key},
            "client_request_id": rid,
            # 续跑后的修正是原转换任务的后续：账本里指回它
            **({"parent_task_id": cand.sid} if correction_round else {}),
            "user_intent": prompt,
            "input_refs": refs,
            "output_contract": {"allowed_writes": [cand.target_name], "new_figures": True},
            "execution_policy": {"executor": agent},
            # Agent ≤ 1 + 修正 ≤ 1；每轮提交前各跑一次校验。
            # 装依赖后续跑的那一次修正（`correction_round`）本身就是那“一次修正”：只有这一轮 Agent、这一次校验，不再修正
            "budget": (
                {
                    "max_agent_runs": 1,
                    "max_corrections": 0,
                    "max_renders": 1,
                    "max_wall_s": wall,
                }
                if correction_round
                else {
                    "max_agent_runs": 2,
                    "max_corrections": 1,
                    "max_renders": 3,
                    "max_wall_s": wall,
                }
            ),
        }
    )


ADAPTER = ConvertAdapter()


def ensure_registered() -> None:
    if ai_tasks.ADAPTERS.get(TASK_TYPE) is not ADAPTER:
        ai_tasks.register(ADAPTER)


# --------------------------------------------------------------------------- 状态 / 采用 / 丢弃
#: Windows 上续跑线程 `os.replace` 换 meta 的那一瞬，同时打开它的读者拿到 PermissionError（WinError 5 / 32），
#: 不是「还没就绪」。短暂重试几次再下结论；POSIX 上 replace 对读者原子，第一次就成。
META_READ_RETRIES = 5
META_READ_RETRY_S = 0.02


def _read_meta_file(path: Path) -> object | None:
    """读 meta JSON；读不到 / 不是 JSON → None。只对「被占用」的那种 OSError 重试。"""
    for attempt in range(META_READ_RETRIES):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            locked = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)
            if not locked or attempt == META_READ_RETRIES - 1:
                return None
            time.sleep(META_READ_RETRY_S)
        except ValueError:
            return None
    return None


def _load_meta(sid: str, project: str) -> tuple[Path, dict]:
    cdir = CONVERT_DIR / _check_sid(sid)
    if not cdir.is_dir() or cdir.is_symlink() or not _under_convert_dir(cdir):
        raise ConvertError("convert_not_found", 404)
    meta = _read_meta_file(cdir / META_NAME)
    if meta is None:
        raise ConvertError("convert_not_ready", 409)
    if not isinstance(meta, dict) or meta.get("sid") != sid or meta.get("project") != project:
        raise ConvertError("convert_not_found", 404)
    if meta.get("state") == STATE_FAILED_KEPT:
        raise ConvertError("convert_not_found", 404)  # 只留给诊断包，不是可操作的候选
    return cdir, meta


def _reconcile_orphan_resume(sid: str, cdir: Path, meta: dict) -> dict:
    """孤儿续跑的唯一判据与唯一处理：meta 说 `resuming`，本进程 `_RESUMES` 里却没有这个 sid（后端重启 / 续跑线程意外死掉）。
    **持久化回滚**（原子写 meta，卡片等结构化字段原样保留），之后 `prepare_resume` 才能接受 install / replan：
    有 installed 记录（已过安装提交点）→ `deps_installed`（等「继续」）；否则回 `awaiting_dependencies`（环境若已被装到一半改动，
    下一次 install 的摘要校验 `dependency_impact_changed` / `repair_plan_stale` 兜住）；两样都没有（没卡可回）→ `failed`。
    判断与回滚全程持 `_RESUMES_LOCK` 并**重读** meta：`prepare_resume` 登记与 `run_resume` 的摘牌都在这把锁里，
    所以刚登记的续跑不会被回滚，也不会拿旧快照盖掉续跑刚写的终态。返回当前（可能已回滚的）meta。"""
    if meta.get("state") != STATE_RESUMING:
        return meta
    with _RESUMES_LOCK:
        if sid in _RESUMES:
            return meta
        try:
            fresh = json.loads((cdir / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return meta
        if not isinstance(fresh, dict) or fresh.get("state") != STATE_RESUMING:
            return fresh if isinstance(fresh, dict) else meta
        if fresh.get("installed"):
            _set_state(cdir, fresh, STATE_INSTALLED)
        elif isinstance(fresh.get("dependency_card"), dict):
            _set_state(cdir, fresh, STATE_AWAITING)
        else:
            _set_state(cdir, fresh, STATE_FAILED, failure={"reason": "resume_interrupted"})
        try:
            return json.loads((cdir / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return fresh


#: 诊断包「附带源码」最多看几个最近的转换任务
RECENT_ATTEMPTS = 24


def _candidate_file(sid: str, project: str) -> Path | None:
    """这个任务**自己**的候选目录里还留着的候选脚本（给诊断包用），否则 None。只认：`CONVERT_DIR` 的直接子目录
    （非符号链接）、`meta.json` 的 sid / 项目都对得上、还没被采用、`target_name` 是不带分隔符的 `.py` 名，且该文件是
    目录里的常规文件（不是符号链接）。其余文件（原脚本副本、参考图、上下文快照、预览）一律不碰。"""
    import stat as _stat

    cdir = CONVERT_DIR / sid
    try:
        if not cdir.is_dir() or cdir.is_symlink() or not _under_convert_dir(cdir):
            return None
        meta = _read_meta_file(cdir / META_NAME)
        if not isinstance(meta, dict) or meta.get("sid") != sid or meta.get("project") != project:
            return None
        if meta.get("adopted_script"):
            return None  # 采用了的那份已经在项目里，走项目路径
        if meta.get("state") == STATE_FAILED_KEPT and _failed_kept_expired(cdir, time.time()):
            return None  # 过了保留期、等着下次清扫的：不再收
        name = meta.get("target_name")
        if (
            not isinstance(name, str)
            or not name.lower().endswith(".py")
            or name in (".", "..")
            or name != Path(name).name
            or "\\" in name
        ):
            return None
        path = cdir / name
        return path if _stat.S_ISREG(path.lstat().st_mode) else None
    except OSError:
        return None


def recent_attempts(project: str, window_s: float, limit: int = RECENT_ATTEMPTS) -> list[dict]:
    """本项目最近 `window_s` 秒内的转换任务：`[{sid, script, failed, candidate}]`，新的在前。读 `ai_history`（只读）
    与各任务自己的候选目录；`failed` = 结局不是 completed 也不是用户取消。候选只在目录还在时有（失败 / 取消的候选
    在会话收尾时就删了，见 `release`）。"""
    since_ms = int((time.time() - window_s) * 1000)
    rows = ai_history.recent_task_rows(project, TASK_TYPE, since_ms, limit)
    out: list[dict] = []
    for r in rows:
        sid, script = r.get("id"), r.get("script")
        if not isinstance(script, str) or not script or not isinstance(sid, str):
            continue
        if not _SID.fullmatch(sid):
            continue
        outcome = r.get("outcome")
        failed = outcome not in ("completed", "cancelled") and r.get("status") != "cancelled"
        out.append(
            {
                "sid": sid,
                "script": script,
                "failed": failed,
                "candidate": _candidate_file(sid, project),
            }
        )
    return out


def status(sid: str, project: str) -> dict:
    """待采用候选的对照数据（不含脚本全文）。"""
    cdir, meta = _load_meta(sid, project)
    meta = _reconcile_orphan_resume(sid, cdir, meta)
    state = meta.get("state")
    return {
        "session": sid,
        "state": state,
        "script": meta.get("script_rel"),
        "target_name": meta.get("target_name"),
        "library": meta.get("library"),
        "source_language": meta.get("source_language") or sourcelang.PYTHON,
        "installed": list(meta.get("installed") or []),
        "comparison": meta.get("comparison"),
        "has_preview": bool(meta.get("has_preview")) and (cdir / PREVIEW_NAME).is_file(),
        "adopted_script": meta.get("adopted_script"),
        # 「让 AI 再对一次」正在跑：候选在变，界面据此禁用采用
        "realigning": resuming(sid) and state == "ready",
        # 采用会在项目里新增的文件（项目相对路径；原脚本不动）。ready 时按**此刻**的项目重算（重名会自动加序号）
        "adopt_adds": adopt_names(
            project, str(meta.get("script_rel") or ""), str(meta.get("target_name") or "")
        )
        if state == "ready" and meta.get("script_rel") and meta.get("target_name")
        else [],
        # 等用户决定装包 / 换环境时的卡片事实（`convertdeps` 的 card）；续跑失败时的原因（`failure`）
        "dependency_card": meta.get("dependency_card") if state in (STATE_AWAITING,) else None,
        "failure": meta.get("failure") if state == STATE_FAILED else None,
    }


def preview_svg(sid: str, project: str) -> bytes:
    cdir, meta = _load_meta(sid, project)
    p = cdir / PREVIEW_NAME
    if not meta.get("has_preview") or not p.is_file() or p.is_symlink():
        raise ConvertError("convert_no_preview", 404)
    return p.read_bytes()


def _write_meta(cdir: Path, meta: dict) -> None:
    """meta.json 的唯一写入处。它只有 Tavotto 自己写，轮询 `status()` 却不持锁地读：Windows 上读者正开着它时替换会被拒
    （WinError 5 / 32），短暂重试（ADR 0140 §九的例外）——否则一次轮询就能把已经成功的转换落成 `failed`。"""
    path, data = longpath.long(cdir / META_NAME), atomicio.dumps_json(meta)
    atomicio.retry_windows_replace(lambda: atomicio.write_bytes(path, data))


def adopt(sid: str, project: str, specified: object = None) -> dict:
    """把待采用候选**新建**进项目（原脚本同目录；O_EXCL，不覆盖，重名加序号）。回 `{script, name}`。

    重入：已采用过的直接回上次的结果（不再写第二个文件）。原脚本此刻的字节必须仍是起跑基线、候选字节必须仍是留存时的
    摘要——对照时看到的就是写进去的。"""
    cdir, meta = _load_meta(sid, project)
    if meta.get("state") == "adopted" and meta.get("adopted_script"):
        return {"script": meta["adopted_script"], "name": Path(meta["adopted_script"]).name}
    if meta.get("state") != "ready":
        raise ConvertError("convert_not_ready", 409)
    if resuming(sid):
        raise ConvertError(
            "convert_realigning", 409
        )  # ready 的候选上有作业 = 「让 AI 再对一次」正在跑
    root = Path(project)
    script_rel = str(meta["script_rel"])
    script_path = root / script_rel
    # 锁序固定：先原脚本、再目标兄弟脚本（只有本函数同时持有这两把）。「核原脚本字节仍是起跑基线 → 新建兄弟」必须在
    # 原脚本的锁里做完：否则别处 Tavotto 编辑在两步之间改了原脚本，基于旧源生成的候选照样被采用。
    chosen = _specified_outputs(meta, specified)
    if chosen:
        # 用户在清单里为缺的文件指定了本机文件：只登记「哪个输出 → 哪个文件名」进这次采用的回执，指定的文件一个字节都不动
        meta["specified_outputs"] = chosen
    with scriptlock.script_guard(script_path):
        made = _adopt_locked(cdir, meta, root, script_rel, script_path)
    return {**made, "specified_outputs": chosen} if chosen else made


def _specified_outputs(meta: dict, value: object) -> list[dict]:
    """`[{"name", "file"}]`：只认清单里确实「没写出」的文件名；`file` 只留 basename（目录是用户本机的，不进回执）。"""
    if not isinstance(value, list):
        return []
    files = ((meta.get("comparison") or {}).get("output_evidence") or {}).get("files") or []
    missing = {f.get("name") for f in files if isinstance(f, dict) and f.get("state") == "missing"}
    out: list[dict] = []
    for item in value[: convertcontext.MAX_OUTPUT_EVIDENCE]:
        if not isinstance(item, dict) or item.get("name") not in missing:
            continue
        file = item.get("file")
        base = file.replace("\\", "/").rsplit("/", 1)[-1][:128] if isinstance(file, str) else ""
        if (
            base
            and all(ord(ch) >= 32 for ch in base)
            and item["name"] not in {o["name"] for o in out}
        ):
            out.append({"name": item["name"], "file": base})
    return out


def _adopt_locked(cdir: Path, meta: dict, root: Path, script_rel: str, script_path: Path) -> dict:
    """`adopt` 的锁内部分：调用方已持有原脚本的 `script_guard`。"""
    try:
        if _sha256(script_path.read_bytes()) != meta["base_sha256"]:
            raise ConvertError("convert_source_changed", 409)
        data = (cdir / meta["target_name"]).read_bytes()
    except OSError:
        raise ConvertError("convert_source_changed", 409) from None
    if _sha256(data) != meta["candidate_sha256"]:
        raise ConvertError("convert_candidate_changed", 409)
    if meta.get("context") is not None and not convertcontext.unchanged(
        root, meta["context"], snapshot_dir=cdir
    ):
        raise ConvertError("convert_context_changed", 409)
    parent_rel = Path(script_rel).parent
    stem = Path(meta["target_name"]).stem
    for n in range(1, MAX_NUMBERED + 1):
        name = f"{stem}.py" if n == 1 else f"{stem}_{n}.py"
        rel = (parent_rel / name).as_posix()
        dest = projectenv.contained_path(root, rel)
        if dest is None:
            raise ConvertError("convert_outside_project", 409)
        try:
            with scriptlock.script_guard(dest):
                scriptlock.create_script(Path(dest), data)
        except FileExistsError:
            continue
        except OSError as exc:
            raise ConvertError("convert_write_failed", 500) from exc
        _inherit_mode(Path(dest), meta.get("base_mode"))
        meta["state"] = "adopted"
        meta["adopted_script"] = rel
        try:
            _write_meta(cdir, meta)
        except OSError:
            pass  # 文件已建成；记不下来只影响重入判断
        return {"script": rel, "name": name}
    raise ConvertError("convert_name_exhausted", 409)


def _inherit_mode(dest: Path, base_mode) -> None:
    """尽力而为：新脚本沿用原脚本的权限位（仅 POSIX、`base_mode` 有效时）；失败吞掉，不影响采用。"""
    if (
        os.name != "posix"
        or not isinstance(base_mode, int)
        or isinstance(base_mode, bool)
        or base_mode <= 0
    ):
        return
    try:
        os.chmod(dest, base_mode & 0o777)
    except OSError:
        pass


def discard(sid: str, project: str) -> dict:
    """放弃待采用候选：删候选目录（项目里什么都没写过）。已不存在也算成功。"""
    try:
        cdir, _meta = _load_meta(sid, project)
    except ConvertError as exc:
        if exc.code == "convert_not_found":
            return {"ok": True}
        raise
    if _cancel_resume(sid):
        return {
            "ok": True
        }  # 续跑作业在跑：它收到取消后自己停手并删候选目录（装依赖的动作也被取消）
    remove_dir(cdir)
    return {"ok": True}


# --------------------------------------------------------------------------- 续跑（用户在依赖卡片上点了主按钮之后）
#: 正在跑的续跑作业：sid → 取消标记。`discard` / 关闭卡片据此把取消传到正在进行的安装
_RESUMES: dict[str, threading.Event] = {}
_RESUMES_LOCK = threading.Lock()


def resuming(sid: str) -> bool:
    with _RESUMES_LOCK:
        return sid in _RESUMES


def _cancel_resume(sid: str) -> bool:
    """有续跑作业就置位它的取消标记（回 True）；没有回 False。"""
    # 置位必须在锁内：续跑线程「查取消 → 落 ready → 摘登记」也在这把锁里，二者只能一先一后——
    # 要么续跑看见标记（取消赢、删候选），要么登记已摘（回 False，discard 按已 ready 的候选照常删）
    with _RESUMES_LOCK:
        ev = _RESUMES.get(sid)
        if ev is None:
            return False
        ev.set()
    return True


def _before_ready_stage(sid: str) -> None:
    """续跑落 ready 之前的空钩子（测试用它把续跑停在“校验通过、落 ready 之前”）。"""


def _rebuild(cdir: Path, meta: dict, project: Path) -> ConvertCandidate:
    """从留存的候选目录 + meta.json 还原一个能再跑校验的候选。原脚本字节必须仍是起跑基线、候选脚本字节必须仍是停住时的摘要
    ——续跑校验的就是对照时看到的那份。项目指纹基线是**起跑时**存进 meta 的那份（Codex #1330 P1：不许用此刻的项目重建，
    否则停住期间别的进程改了项目文件会被洗白）；此刻的项目与它对不上、或 meta 里没有基线（旧留存）→ 一律失败。"""
    script_rel = str(meta["script_rel"])
    script_path = project / script_rel
    try:
        base = script_path.read_bytes()
        new = (cdir / meta["target_name"]).read_bytes()
    except OSError:
        raise ConvertError("convert_source_changed", 409) from None
    if _sha256(base) != meta["base_sha256"]:
        raise ConvertError("convert_source_changed", 409)
    if _sha256(new) != meta["candidate_sha256"]:
        raise ConvertError("convert_candidate_changed", 409)
    context = meta.get("context")
    if context is not None and not convertcontext.unchanged(project, context, snapshot_dir=cdir):
        raise ConvertError("convert_context_changed", 409)
    baseline = meta.get("project_before")
    if not isinstance(baseline, dict):
        raise ConvertError("convert_project_changed", 409)
    changed = ai_figure_edit.fingerprint_changes(
        baseline, ai_figure_edit.project_fingerprint(project, exclude=_own_files(script_rel))
    )
    # None = 测不出（任一侧超限 / 读不了，例如停住后项目长过文件数上限）：fail-closed，按「已变化」拒，不当成没变
    if changed is None or changed:
        raise ConvertError("convert_project_changed", 409)
    return ConvertCandidate(
        sid=str(meta["sid"]),
        dir=cdir,
        project_root=project,
        script_rel=script_rel,
        script_path=script_path,
        base_bytes=base,
        base_sha256=str(meta["base_sha256"]),
        base_mode=int(meta.get("base_mode") or 0),
        library=meta.get("library"),
        original_rel=meta.get("original_rel"),
        reference_name=meta.get("reference_name"),
        tree_before=ai_figure_edit._tree(cdir) or {},
        project_before=baseline,
        context=context or {"version": 1, "files": []},
        source_language=str(meta.get("source_language") or sourcelang.PYTHON),
        installed=list(meta.get("installed") or []),
        new_bytes=new,
    )


def prepare_resume(sid: str, project: str) -> tuple[Path, dict, threading.Event]:
    """点卡片主按钮的同步部分：核对状态、登记取消标记（同一个候选同时只有一个续跑作业）。"""
    cdir, meta = _load_meta(sid, project)
    meta = _reconcile_orphan_resume(sid, cdir, meta)
    awaiting = meta.get("state") == STATE_AWAITING and isinstance(meta.get("dependency_card"), dict)
    if not awaiting and meta.get("state") != STATE_INSTALLED:
        raise ConvertError("convert_not_awaiting_dependencies", 409)
    with _RESUMES_LOCK:
        if sid in _RESUMES:
            raise ConvertError("convert_resume_busy", 409)
        ev = threading.Event()
        _RESUMES[sid] = ev
    return cdir, meta, ev


def _describe_diffs(diffs: list, count: int) -> str:
    """Coordinates only (never values) as one phrase for the Agent."""
    parts = []
    for d in diffs:
        if "sheet" in d:
            parts.append(f"sheet {d['sheet']} cell {d['cell']}")
        elif "row" in d:
            parts.append(f"row {d['row']} column {d['col']}")
        elif "line" in d:
            parts.append(f"line {d['line']}")
        elif d.get("kind") == "shape":
            parts.append("different number of rows or columns")
        elif d.get("kind") == "sheets":
            parts.append("different sheet names or order")
    more = f", {count} in total" if count > len(parts) else ""
    return "; ".join(parts) + more


def realign_note(target: str, files: object) -> str | None:
    """The one correction a user may ask for when outputs differ from the old results: file names, counts and
    coordinates only, never data values. None when nothing differs."""
    lines = []
    for f in files if isinstance(files, list) else []:
        if not isinstance(f, dict) or f.get("state") != convertcompare.DIFFERS:
            continue
        text = ai_prompt_pack.convert_fix_text(
            ("output.content", "source_outputs_differ"),
            {
                "target": target,
                "files": f.get("name"),
                "details": _describe_diffs(f.get("diffs") or [], int(f.get("diff_count") or 0)),
            },
        )
        if text:
            lines.append(text)
    return ai_prompt_pack.correction_prompt(ai_prompt_pack.DEFAULT, lines) if lines else None


def prepare_realign(sid: str, project: str) -> tuple[Path, dict, threading.Event, str]:
    """「让 AI 再对一次」的同步部分：只有 ready 且清单里确有「不同」才接受；登记取消标记（与续跑共用一把锁，同一候选同时只有一个作业）。"""
    cdir, meta = _load_meta(sid, project)
    if meta.get("state") != "ready":
        raise ConvertError("convert_not_ready", 409)
    evidence = (meta.get("comparison") or {}).get("output_evidence") or {}
    note = realign_note(str(meta.get("target_name") or ""), evidence.get("files"))
    if note is None:
        raise ConvertError("convert_nothing_to_realign", 409)
    with _RESUMES_LOCK:
        if sid in _RESUMES:
            raise ConvertError("convert_realigning", 409)
        ev = threading.Event()
        _RESUMES[sid] = ev
    return cdir, meta, ev, note


def _is_redirect(p: Path) -> bool:
    """符号链接 / Windows junction（重解析点）：跟着走会写到候选目录之外。"""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _drop_redirect(p: Path) -> None:
    """只摘掉链接本身（不碰指向的内容）。"""
    try:
        os.unlink(p)
    except OSError:
        try:
            os.rmdir(p)  # Windows 的目录链接 / junction
        except OSError:
            pass


def _real_dir(d: Path) -> None:
    """让 `d` 成为真目录：`d` 本身是链接就先摘掉，再建；不跟链接。"""
    if _is_redirect(d):
        _drop_redirect(d)
    elif d.exists() and not d.is_dir():
        d.unlink()
    d.mkdir(exist_ok=True)


def _scrub_redirects(d: Path) -> None:
    """先把目标树里所有链接 / junction 摘掉（只摘链接本身），之后的遍历与写入才不会越出候选目录。自己递归，不用 `os.walk`
    （它不识别 Windows junction，会走进去）。"""
    try:
        entries = list(os.scandir(d))
    except OSError:
        return
    for e in entries:
        child = Path(e.path)
        if _is_redirect(child):
            _drop_redirect(child)
        elif e.is_dir(follow_symlinks=False):
            _scrub_redirects(child)


def _put_back(target: Path, source: Path) -> None:
    """放回一个文件。轮询 `status()` 不持锁地读候选：Windows 上它正开着目标时替换会被拒（WinError 5 / 32），短暂重试。"""
    data = source.read_bytes()
    atomicio.retry_windows_replace(lambda: atomicio.write_bytes(target, data))


def _restore_candidate(src: Path, cdir: Path) -> None:
    """把备份的候选放回 `cdir`，**还原期间目录与 meta 始终存在、始终可读**（轮询 `status()` 不持锁，不许看到 404 / 409）：
    不删整个目录，备份里的文件逐个原子覆盖（先写临时文件再 `os.replace`），备份里没有的多余文件最后才删；meta 最后换。
    修正期间目标树里若被换成了链接 / junction（候选树校验正是因此拒收的），逐层只摘链接本身再建真目录，
    绝不跟着写到 `CONVERT_DIR` 之外。"""
    src_l, dst_l = Path(longpath.long(src)), Path(longpath.long(cdir))
    _real_dir(dst_l)
    _scrub_redirects(dst_l)
    keep: set[str] = set()
    for dirpath, _dirs, files in os.walk(src_l):
        rel_dir = Path(dirpath).relative_to(src_l)
        cur = dst_l
        for part in rel_dir.parts:
            cur = cur / part
            _real_dir(cur)
        for name in files:
            rel = rel_dir / name
            keep.add(rel.as_posix())
            if rel.as_posix() == META_NAME:
                continue
            target = dst_l / rel
            if target.is_dir():  # 修正期间同名位置被换成了目录：先让位，否则原子替换会失败
                shutil.rmtree(target, ignore_errors=True)
            _put_back(target, Path(dirpath) / name)
    if (src_l / META_NAME).is_file():
        if (dst_l / META_NAME).is_dir():
            shutil.rmtree(dst_l / META_NAME, ignore_errors=True)
        _put_back(dst_l / META_NAME, src_l / META_NAME)
    for dirpath, dirs, files in os.walk(dst_l, topdown=False):
        rel_dir = Path(dirpath).relative_to(dst_l)
        for name in files:
            if (rel_dir / name).as_posix() not in keep:
                try:
                    (Path(dirpath) / name).unlink()
                except OSError:
                    pass
        for d in dirs:
            child = Path(dirpath) / d
            if _is_redirect(child):
                _drop_redirect(child)
            else:
                try:
                    child.rmdir()  # 只删空目录
                except OSError:
                    pass


def run_realign(
    sid: str,
    project: str,
    cdir: Path,
    meta: dict,
    cancel: threading.Event,
    note: str,
    *,
    runner,
    correct,
) -> dict:
    """一次有界修正：原会话的 Agent 在**同一个候选**上只对「不同」的文件再核一次，修完重新比（`correct` 起的 Task Core 会话
    走同一套提交前校验与内容核对）。候选先整份备份：修正没起来 / 没过 / 失败，一律还原成修正前的那份，仍是 `ready`、仍可采用
    （清单照旧）；只有用户中途放弃（`cancel`）才删。回 `{"state": "ready" | "cancelled"}`；登记一定摘掉。"""
    import tempfile

    root = Path(project)
    backup = Path(tempfile.mkdtemp(prefix="tavotto-realign-"))
    try:
        shutil.copytree(longpath.long(cdir), backup / "cand", dirs_exist_ok=True)
        cand = None
        try:
            cand = _rebuild(cdir, meta, root)
            cand.extras["runner"] = runner
            cand.extras["cancel"] = cancel
            cand.extras["resume"] = True
            if isinstance(meta.get("ai"), dict):
                cand.extras["ai"] = meta["ai"]
            outcome = correct(cand, note, project, cancel)
            if not cand.ready:
                LOG.warning("realign %s produced no adoptable candidate: %r", sid, outcome)
        except Exception:  # noqa: BLE001 —— 起不来 / 修正出错：还原，不把候选弄丢
            LOG.warning("realign %s could not run; restoring the candidate", sid, exc_info=True)
        with _RESUMES_LOCK:
            cancelled = cancel.is_set()
            if cancelled:
                remove_dir(cdir)
            elif cand is None or not cand.ready:
                # 修正没有产生新的可采用候选：把备份原样放回
                try:
                    _restore_candidate(backup / "cand", cdir)
                except OSError:
                    # 重试后仍放不回（目标一直被占用 / 磁盘满）：候选可能只还原了一部分。采用时逐字节核摘要，对不上就拒绝，
                    # 所以不会把半份写进项目；这里只收尾，不让线程带着未处理异常结束
                    LOG.warning("realign %s could not restore the candidate", sid, exc_info=True)
            _RESUMES.pop(sid, None)
        return {"state": "cancelled" if cancelled else "ready"}
    finally:
        shutil.rmtree(backup, ignore_errors=True)
        with _RESUMES_LOCK:
            _RESUMES.pop(sid, None)


def _drop_candidate_files(cdir: Path, meta: dict) -> None:
    """续跑的完整性失败：删掉候选脚本与预览（meta 留着，只为让轮询读到失败原因；`failed` 本就不可采用）。"""
    for name in (str(meta.get("target_name") or ""), PREVIEW_NAME):
        if name and "/" not in name:
            try:
                (cdir / name).unlink()
            except OSError:
                pass


def _set_state(cdir: Path, meta: dict, state: str, **extra) -> None:
    meta = {k: v for k, v in meta.items() if k not in ("failure",)}
    meta.update({"state": state, **extra})
    try:
        _write_meta(cdir, meta)
    except OSError:
        pass


def run_resume(
    sid: str,
    project: str,
    cdir: Path,
    meta: dict,
    cancel: threading.Event,
    *,
    runner,
    resolve=None,
    confirmed_impact: str = "",
    ensure=None,
    correct=None,
) -> dict:
    """接着走**同一个候选**（装依赖这一步不重跑 Agent）：装依赖（注入的 `resolve` = `convertdeps.resolve`，用户点击回显的摘要）→ 校验运行 → 对照 → 留存待采用。
    `ensure`（= `convertdeps.ensure`）给「按当前环境重新判定」：不带点击摘要，按**此刻**的项目解释器走自动路径的同一棵决定树
    （能直接装的装 / 要问一次或名单外或仍是系统 Python 的回新卡 / 已不缺的直接续跑）。二者给一个。
    结局 `{"state": ready | awaiting_dependencies | failed | cancelled | deps_installed}`；`cancelled` 时候选目录已删。
    `deps_installed`：取消来得太晚（依赖步骤已过提交点、返回 installed）——候选保留，不再自动校验，等用户点「继续」。
    `correct`（app 注入 = `ai_bridge.correct_convert`，签名 `(cand, note, project, cancel) -> dict`）：装好依赖后这一遍校验才暴露出
    **可修正**的失败（脚本跑到了此前被缺包挡住的代码，如写项目目录被绊线拦下）时，与首跑一样让原会话的 Agent 修正**一次**——
    修正指令与预算语义同任务内修正（`correction_prompt`、至多一轮、不循环），修正后的候选由那次会话的 Task Core 提交前检查校验并
    提交（`ready` 的暂存 / 对照 / 预览与首跑同一份代码）。不可修正的失败、取消、仍缺依赖 / 新卡、Agent 起不来：行为不变。
    只在 `prepare_resume` 之后调用（它登记了 `cancel`），返回前一定摘掉登记。"""
    root = Path(project)
    try:
        _set_state(cdir, meta, STATE_RESUMING)
        try:
            cand = _rebuild(cdir, meta, root)
        except ConvertError as exc:
            if exc.code in (
                "convert_project_changed",
                "convert_source_changed",
                "convert_context_changed",
            ):
                _drop_candidate_files(cdir, meta)  # 完整性失败：候选不可再被采用
            _set_state(cdir, meta, STATE_FAILED, failure={"reason": exc.code})
            return {"state": STATE_FAILED, "reason": exc.code}
        cand.extras["runner"] = runner
        cand.extras["cancel"] = cancel
        cand.extras["resume"] = True
        if isinstance(meta.get("ai"), dict):
            cand.extras["ai"] = meta["ai"]
        # 上一轮因运行时缺包而停住时，卡片带着那些模块名：续跑的依赖决定要带上它们重算计划（摘要才对得上）
        card = meta.get("dependency_card")
        held = card.get("runtime_modules") if isinstance(card, dict) else None
        if isinstance(held, list) and all(isinstance(m, str) for m in held) and held:
            cand.extras["runtime_modules"] = list(held)
        if ensure is not None:
            cand.extras["deps"] = lambda proj, rel, cancel_ev, **kw: ensure(
                proj, rel, cancel_ev, **kw
            )
        else:
            cand.extras["deps"] = lambda proj, rel, cancel_ev, **kw: resolve(
                proj, rel, confirmed_impact=confirmed_impact, cancel=cancel_ev, **kw
            )
        installed_before = list(
            cand.installed
        )  # 先前（首跑 / 上一轮）装的；「这一轮装了东西」只看新增
        result = run_validation(cand, runner)
        if result["status"] == "cancelled" or (
            cancel.is_set() and cand.installed == installed_before
        ):
            # 依赖步骤真的被取消（没过提交点），或根本没装过东西：用户的停止照旧生效，候选删掉
            remove_dir(cdir)
            return {"state": "cancelled"}
        if cancel.is_set():
            # 依赖步骤返回了 installed（修复层拒绝了晚到的取消，环境已换代）：以安装结果为准，不删候选，
            # 也不再自动跑校验——停在「已装好、等你继续」，由用户点继续（走 replan 入口，已不缺包，直接校验）
            _set_state(cdir, meta, STATE_INSTALLED, installed=list(cand.installed))
            return {"state": STATE_INSTALLED, "installed": list(cand.installed)}
        if cand.hold is not None:
            # 摘要对不上 / 又遇到系统 Python：回到等用户，卡片换成新的（带 notice）
            _set_state(cdir, meta, STATE_AWAITING, dependency_card=cand.hold)
            return {"state": STATE_AWAITING}
        if result["status"] in VALIDATED_STATUSES:
            untouched = [
                c for c in ADAPTER._project_untouched(cand, "precommit") if c.verdict != VERIFIED
            ]
            if not untouched:
                cand.comparison = comparison_of(cand, result)
                svg = result.get("svg")
                cand.preview_svg = (
                    svg if isinstance(svg, str) and len(svg) <= PREVIEW_MAX_BYTES else None
                )
                _before_ready_stage(sid)  # 测试钩子：停在「校验通过、落 ready 之前」
                # 「查取消标记 → 落 ready → 摘登记」在 _RESUMES_LOCK 里一气做完，与 `_cancel_resume` 同一把锁：
                # 其后到达的 discard 看到的是已 ready 的候选（照常删），之前到达的取消在这里被看见（删候选、不 ready）
                with _RESUMES_LOCK:
                    if cancel.is_set():
                        cancelled = True
                    else:
                        cancelled = False
                        stage(cand)
                        _RESUMES.pop(sid, None)
                if cancelled:
                    remove_dir(cdir)
                    return {"state": "cancelled"}
                return {"state": "ready"}
            first = untouched[0]
            failure = {
                "reason": first.reason_code
                if first.reason_code in (PROJECT_CHANGED_REASON, PROJECT_CHANGED_SYNC_REASON)
                else PROJECT_CHANGED_REASON,
                **{
                    k: v
                    for k, v in (first.observed or {}).items()
                    if k in ("files", "total", "sync_folder")
                },
            }
            _drop_candidate_files(cdir, meta)
        else:
            check = _failure_check(result, "precommit")
            failure = _failure_of(check)
            if correct is not None:
                corrected = _correct_once(
                    sid, project, cdir, meta, cand, check, cancel, correct, failure
                )
                if corrected is not None:
                    return corrected
        _set_state(cdir, meta, STATE_FAILED, failure=failure)
        return {"state": STATE_FAILED, **failure}
    except Exception:  # noqa: BLE001 —— 续跑作业的未预期异常：落成 failed，不让轮询永远等
        _set_state(cdir, meta, STATE_FAILED, failure={"reason": "resume_error"})
        return {"state": STATE_FAILED, "reason": "resume_error"}
    finally:
        with _RESUMES_LOCK:
            _RESUMES.pop(sid, None)


def _failure_of(check: CheckResult) -> dict:
    return {
        "reason": check.reason_code,
        **{
            k: v
            for k, v in (check.observed or {}).items()
            if k in ("installer_code", "packages", "code")
        },
    }


def _correct_once(
    sid: str,
    project: str,
    cdir: Path,
    meta: dict,
    cand: ConvertCandidate,
    check: CheckResult,
    cancel: threading.Event,
    correct,
    original_failure: dict,
) -> dict | None:
    """续跑校验没过且失败可修正：让 Agent 修正**一次**（`correct` 起一个 Task Core 会话，同一候选），按结局落状态。
    回 None = 没有修正（失败不在可修正闭集 / 项目已被动 / Agent 起不来）——调用方照旧落 `failed`。
    回 dict = 已经修正过，这就是续跑的结局（`ready` / `failed` / `awaiting_dependencies` / `deps_installed` / `cancelled`），登记由调用方的 finally 摘。"""
    if check.verdict != FAILED or cancel.is_set():
        return None
    if any(c.verdict != VERIFIED for c in ADAPTER._project_untouched(cand, "precommit")):
        return None  # 用户文件被动了：这不是让 Agent 改脚本能修的失败，也不该再让它动手
    note = correction_prompt(cand.target_name, [check])
    if note is None:
        return None
    try:
        correct(cand, note, project, cancel)
    except Exception:  # noqa: BLE001 —— 修正没起来（Agent 不可用 / 脚本忙 / 登记失败）：保留原失败，不把它变成新的错误
        return None
    if cand.ready:
        # 与首跑的“落 ready”同一把锁：其后到达的取消看到已 ready 的候选（照常删），之前到达的在这里被看见（删候选、不 ready）
        with _RESUMES_LOCK:
            if cancel.is_set():
                cancelled = True
            else:
                cancelled = False
                _RESUMES.pop(sid, None)
        if cancelled:
            remove_dir(cdir)
            return {"state": "cancelled"}
        return {"state": "ready"}
    # 修正改了候选字节：停住态的 meta 要按**修正后**的候选重写（哈希 / 卡片），不能拿续跑开始时那份旧 meta 覆盖回去——
    # 否则下一次续跑的 `_rebuild` 判 `convert_candidate_changed`
    if cand.late_installed:
        try:
            stage_installed(cand)
        except TaskError:
            _set_state(cdir, meta, STATE_FAILED, failure={"reason": "stage_failed"})
            return {"state": STATE_FAILED, "reason": "stage_failed"}
        return {"state": STATE_INSTALLED, "installed": list(cand.installed)}
    if cand.hold is not None:
        try:
            stage_hold(cand)
        except TaskError:
            _set_state(cdir, meta, STATE_FAILED, failure={"reason": "stage_failed"})
            return {"state": STATE_FAILED, "reason": "stage_failed"}
        return {"state": STATE_AWAITING}
    if cancel.is_set():
        remove_dir(cdir)
        return {"state": "cancelled"}
    untouched = [c for c in ADAPTER._project_untouched(cand, "precommit") if c.verdict != VERIFIED]
    validation = cand.extras.get("validation")
    if untouched:
        failure = {"reason": PROJECT_CHANGED_REASON}
        _drop_candidate_files(cdir, meta)
    elif isinstance(validation, dict) and validation.get("status") not in VALIDATED_STATUSES:
        failure = _failure_of(_failure_check(validation, "precommit"))
    else:
        failure = original_failure  # 修正后没走到校验运行（语法 / 目标缺失 / Agent 异常退出）：原因沿用修正前那条
    _set_state(cdir, meta, STATE_FAILED, failure=failure)
    return {"state": STATE_FAILED, **failure}


def cancel_registration(sid: str) -> None:
    """起续跑线程失败时摘掉 `prepare_resume` 的登记（否则这个候选永远判成“有作业在跑”）。"""
    with _RESUMES_LOCK:
        _RESUMES.pop(sid, None)
