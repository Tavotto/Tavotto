"""TAF 的 `data_prepare` 适配器（ADR 0215 第一期·后端内核）：模型写一个 Python **准备脚本**，把原始数据文件整理成一张整洁的表（CSV）；
Tavotto 在候选目录里试跑、核契约、报错喂回去改；用户**采用**之后才往数据文件夹的 `tavotto_figures/` 里新建「准备脚本 + 整理好的表」。
画图仍走现有配方（`ai_data_propose` / `ai_data_task`，本期**不接**）。纯标准库，Flask 父进程 import。

形态（与 `ai_convert` 同一套：候选 + 采用，**不改 `run_task` 的写入放行**）：

* 执行器 `PrepareExecutor`：`kind="agent"`、`writes_user_files=False`、契约 `allowed_writes=[]`。`execute` 驱动注入的 `agent` 回调（生产里是
  `ai_data_prepare_session` 里进程内跑同一个工具集的那个，带连接的密钥过滤器；测试可用 `inprocess_agent(model)`），`commit` = 把通过检查的候选留存成 `ready`
  （`meta.json`，不碰用户文件）。`resume`（「接着说」）= `PrepareHooks.resume`，见 `continue_candidate`。失败 / 取消 / 超限：候选目录与试跑目录都删，项目文件夹逐字节不变。
* 候选目录 `data_dir()/cache/ai_prepare/<sid>/`：`prepare.py`（模型写的）、`out.csv`（最近一次通过检查的输出，ready 之后只读且不再变）、`meta.json`。
  原始数据**不拷贝**（可能几个 GB）：脚本以绝对路径作 argv 直接读原文件。
* `candidate_table(sid)`：只在 ready 时回 `out.csv` 的路径，给之后接 `ai_data_propose` 在**采用之前**出备选图用；只读入口。
* `adopt(sid, project)`：把准备脚本（原字节）与整理好的表（开头 `#` 行是来源证明）**新建**进 `<数据文件夹>/tavotto_figures/`，只经
  `scriptlock.create_script`（已存在即失败，永不覆盖；重名换序号；失败回滚本次已建的）。画图脚本不在本期。

**准备脚本契约**（`run_check`；不满足不让采用）：`python prepare.py <输入> <输出.csv>`；恰好写出这一张 UTF-8 CSV；stdout 最后一行是
`{"rows_in","rows_out","dropped":[{"reason","count"}]}`；输出能被 `ai_data_figure.read_text_table` 读成至少 1 列数值、数据行数 == `rows_out`；
同一输入跑两次输出字节相同（两次用**不同的 PYTHONHASHSEED**，让依赖哈希顺序的不确定输出暴露）；运行里没有写出沙盒 / 起进程 / 联网 / 读白名单之外。
记账 `rows_in == rows_out + Σdropped` 只做**软检查**（聚合 / 汇总天然不满足），不符记 `accounting: not_reconciled`；`rows_in` 本身核不了，一律标「脚本自报」。
输入文件的 sha256 在第一次 `check` 时算一次，之后只比文件身份（size / mtime_ns / inode / ctime）；**局限**：保留 mtime 的原地改写测不出。
确定性复跑耗时：第一遍 ≤ `DETERMINISM_FULL_S` 才全量跑第二遍，否则在输入前 `SAMPLE_CHECK_BYTES` 上跑两次比对并记 `determinism: sample_only`。
`check` 的全量那一遍不受 300 s 单次试跑上限限制，用任务剩余的墙钟预算（`remaining()`）。**取消**：会话的取消 Event 一路传给 `trial.run_python(cancel=…)`，在跑的试跑以超时同一条路径被杀、返回 `status: cancelled`（`judge_basic` 判 `cancelled`，不当脚本失败）。

**读白名单**（`run_python(read_allow=…)`，进程内审计钩子，C 层 / ctypes 绕得过，Windows 只有这一层且未验证）：本次登记的 source 文件、试跑目录、解释器前缀
（含 venv 根）与系统只读位置（`system_read_roots`，按平台列）；白名单外的 open 记 `blocked_reads` 并判失败。OS 沙盒的凭据拒读与断网照旧叠着（`strict_deny`）。
**防篡改的收窄**（`trial.run_python(tamper=…)`，闭集 `full` / `stdlib`，没有「全关」）：`strict_deny` 的三条防篡改规则（禁看解释器对象 = gc 三个事件、禁改函数属性、禁把文件夹当文件开）
原样（`full`，实验模式 ADR 0197 的默认，一个字节不变）会让标准库 `collections.namedtuple(defaults=…)` 失败，于是 `import inspect / dataclasses / numpy` 与
`tempfile.NamedTemporaryFile / TemporaryDirectory` 起不来。数据准备用 `stdlib`：gc 三个事件照拦；函数的 `__code__` / `__globals__` / `__kwdefaults__` 照拦；`__defaults__`
只在「执行这次赋值的帧的代码对象就是 `collections.namedtuple` 的」时可赋（帧深度 1，实测）；文件夹只在位于本次试跑目录之内时可当文件开（`tempfile` 开的是试跑目录里的 tmp）。
这三处合起来仍挡得住「gc 找到钩子再换 `__code__`」「别的函数改 `__defaults__`」「开试跑目录之外的文件夹」（有用例，`full` / `stdlib` 两种都锁）。
断网、凭据位置、凭据形状文件名两种模式相同。仍是 ADR 0215「已知盲区」：C 层 / ctypes（导入不拦）绕得过；Windows 没有系统沙盒，进程内钩子是唯一一层且未验证。
"""

from __future__ import annotations

import ast
import codecs
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    ai_data_figure,
    ai_data_prepare_omission,
    ai_data_prepare_reading,
    ai_data_task,
    ai_data_template,
    ai_tasks,
    atomicio,
    config,
    datalink,
    inputremap,
    scriptlock,
)
from .agent_runner import loop, prepare_tools
from .agent_runner.prepare_tools import HookReply, PrepareHooks, Source, normalize_label
from .agent_runner.redact import NO_REDACTION
from .agent_runner.tools import RunEnvelope, _file_identity
from .ai_tasks import FAILED, VERIFIED, CheckResult, TaskError
from .fixtools import readscope, trial

LOG = logging.getLogger(__name__)

TASK_TYPE = "data_prepare"
PREPARE_DIR = config.data_dir() / "cache" / "ai_prepare"
#: 待采用候选的保留时间（同 convert）
RETAIN_S = 24 * 3600
META_NAME = "meta.json"
SCRIPT_NAME = prepare_tools.SCRIPT_NAME
OUT_NAME = "out.csv"


def runtime_module() -> tuple[str, bytes]:
    """（ADR 0249 第 2 期）整理脚本可以 import 的 Tavotto 读表模块：就是生成的画图脚本用的那份公共运行时模块（`tavotto_plot_<8 位>.py`，
    `ai_data_template.runtime_module`，只用标准库、不含数据）。试跑时放在 `prepare.py` 旁边，采用时与脚本一起落进 `tavotto_figures/`（不存在就建、字节相同就复用）。"""
    return ai_data_template.runtime_module()


def runtime_imports(script: bytes) -> set[str]:
    """脚本里 import 的 `tavotto_plot_*` 模块名（顶层名，按 AST 找，含函数里的 import）。解析不了 = 空集（这样的脚本本来就过不了检查）。"""
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            mods = [node.module]
        else:
            continue
        names.update(
            top
            for m in mods
            if (top := m.split(".")[0]).startswith(ai_data_template.RUNTIME_PREFIX)
        )
    return names


_SID = re.compile(r"[0-9a-f]{12}")

#: 准备脚本输出表的上限（整理好的表应当小；要整份读进内存采用，所以不放大）
OUT_MAX_BYTES = 64 * 1024 * 1024
#: 单个原始文件的上限（只读、不拷贝，主要防误选）
SOURCE_MAX_BYTES = 64 * 1024**3
#: 确定性复跑
DETERMINISM_FULL_S = 60.0
SAMPLE_CHECK_BYTES = 64 * 1024 * 1024
#: 全量那一遍的最短 / 最长超时（秒）；上限同 Budget 的墙钟上限
FULL_RUN_MIN_S = 30.0
#: 任务墙钟预算（ADR 0215 第五节初值）；Budget 的上限是 3600
WALL_S = 900.0
MAX_CHECKS = prepare_tools.MAX_CHECKS
#: 报告里 `reason` 的长度、`dropped` 的条数上限
REASON_MAX = 80
DROPPED_MAX = 50
#: 疑似漏数时，剩下的墙钟至少这么多（另加三遍运行）才退回让模型改
MISSING_RETRY_S = 120.0
#: 给模型看的脚本输出（单次）
OUTPUT_CLIP_CHARS = 6000
#: 模型建议的默认纵轴最多几列（与「读懂数据」对 `picks.y` 的上限同一个量级）
SUGGEST_MAX_Y = 8
#: `finish(plot.x_kind)` 的闭集（ADR 0215 修订 2026-12-03）：`ordered` = 横轴是有先后的自变量（点之间连线有意义）；`measure` = 横轴是每个个体量到的值（该画散点）。闭集外的值丢掉
X_KINDS = ("ordered", "measure")
PREVIEW_LINES = 6
PREVIEW_CHARS = 2000
FIGURES_DIR = ai_data_task.FIGURES_DIR
MAX_NUMBERED = 99
#: 采用时 `#` 行的上限（`ai_data_figure.LEAD_MAX_LINES` 是读表时显示的说明行数）
PROVENANCE_MAX_LINES = ai_data_figure.LEAD_MAX_LINES

_STEM_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_META_STATES = ("ready", "adopted")


class PrepareError(Exception):
    """对外的稳定错误码（同 `ai_convert.ConvertError`）。"""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


# --------------------------------------------------------------------------- 小工具
def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: str | os.PathLike, cancel: threading.Event | None = None) -> str | None:
    """整份文件的 sha256（1 MiB 分块、可取消；取消回 None，读不了抛 OSError）。现有的 `data_digest` 只认项目相对路径且封顶 512 MiB，
    `_stream_check` 只给文本表且同时判编码，都不合用。"""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            if cancel is not None and cancel.is_set():
                return None
            h.update(chunk)
    return h.hexdigest()


def identity_of(path: str | os.PathLike) -> tuple:
    return tuple(_file_identity(os.stat(path), change_time=os.name != "nt"))


def _remove_dir(path: Path) -> None:
    """删候选目录（含只读的 out.csv：先放开权限再删，Windows 上只读文件删不掉）。"""

    def onerror(func, p, _exc):
        with contextlib.suppress(OSError):
            os.chmod(p, 0o700)
            func(p)

    if path.is_symlink():
        with contextlib.suppress(OSError):
            path.unlink()
        return
    shutil.rmtree(path, onerror=onerror)


def _under_prepare_dir(path: Path) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(PREPARE_DIR)]) == (
            os.path.realpath(PREPARE_DIR)
        )
    except ValueError:
        return False


def remove_dir(cdir: Path) -> None:
    if _under_prepare_dir(cdir) and os.path.realpath(cdir) != os.path.realpath(PREPARE_DIR):
        with contextlib.suppress(OSError):
            _remove_dir(cdir)


def prune_expired(now: float | None = None) -> int:
    """删超龄的候选（建新候选时顺手做）。"""
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(PREPARE_DIR.iterdir())
    except OSError:
        return 0
    for d in entries:
        try:
            if _SID.fullmatch(d.name) and d.is_dir() and now - d.stat().st_mtime > RETAIN_S:
                remove_dir(d)
                removed += 1
        except OSError:
            continue
    return removed


# --------------------------------------------------------------------------- 读白名单
def system_read_roots(platform: str | None = None, environ: dict | None = None) -> list[str]:
    """脚本进程除「解释器前缀 / 试跑目录 / 登记文件」外还可读的系统只读位置（按平台，能少则少）。纯逻辑。
    这些是标准库 / 时区 / 设备文件所需；用户目录、项目目录一律不在其中。"""
    plat = platform or sys.platform
    env = os.environ if environ is None else environ
    if plat == "darwin":
        return [
            "/System",
            "/usr/lib",
            "/usr/share",
            "/private/var/db/timezone",
            "/private/etc/localtime",
            "/sys/fs/cgroup",  # macOS 上不存在，加了无害；见下 Linux 一条的理由
            "/dev/null",
            "/dev/zero",
            "/dev/urandom",
            "/dev/random",
            "/dev/tty",
        ]
    if plat.startswith("linux"):
        return [
            "/usr",
            "/lib",
            "/lib64",
            "/etc/localtime",
            "/etc/timezone",
            "/proc/self",
            "/proc/cpuinfo",
            "/proc/meminfo",
            "/sys/devices/system/cpu",
            # 内核的 CPU 配额信息（不含用户数据）：pandas 3.x 的 `pandas/compat/_cpu.py` 首次读表时会读 cgroup 的 cpu.max /
            # cpu.cfs_quota_us / cpu.cfs_period_us；被拦时它自己吞掉 PermissionError，但 `blocked_reads>0` 会判败，所以放行这一棵。Windows 不加
            "/sys/fs/cgroup",
            "/dev/null",
            "/dev/zero",
            "/dev/urandom",
            "/dev/random",
            "/dev/tty",
        ]
    root = env.get("SystemRoot") or env.get("SYSTEMROOT")
    return [root] if root else []


def interpreter_roots(python: str) -> list[str]:
    """脚本解释器自己的根：venv 根（`pyvenv.cfg` 所在）或 `bin` / `Scripts` 的上一级、conda 环境根，以及它的真实路径所在的安装前缀。
    守卫在目标解释器里还会加 `sys.prefix / base_prefix / exec_prefix / base_exec_prefix`；这里补的是守卫在 `site` 之前看不到的 venv 根。"""
    p = Path(python)
    roots: list[str] = []
    for cand in (p.parent, p.parent.parent):
        if (cand / "pyvenv.cfg").is_file():
            roots.append(str(cand))
            break
    else:
        roots.append(
            str(p.parent.parent if p.parent.name.lower() in ("bin", "scripts") else p.parent)
        )
    real = Path(os.path.realpath(python))
    roots.append(
        str(real.parent.parent if real.parent.name.lower() in ("bin", "scripts") else real.parent)
    )
    return list(dict.fromkeys(roots))


def read_allow_for(python: str, source_paths) -> dict:
    return {
        "roots": [*interpreter_roots(python), *system_read_roots()],
        "files": [os.path.realpath(p) for p in source_paths],
    }


def strict_roots(project_root: Path) -> list[str]:
    return readscope.ReadScope(home=os.path.expanduser("~"), project_root=project_root).deny_roots()


# --------------------------------------------------------------------------- 候选
@dataclass
class PrepareCandidate:
    sid: str
    dir: Path
    project_root: Path
    source: Source
    source_rel: str
    python: str
    #: 最近一次**通过**检查的事实（`run_check` 填；`verify` / `stage` / `adopt` 只信它）
    checked: dict | None = None
    ready: bool = False
    #: 对桥 / Task Core 而言「没写用户文件」：恒 False
    committed: bool = False
    extras: dict = field(default_factory=dict)

    @property
    def script(self) -> Path:
        return self.dir / SCRIPT_NAME

    @property
    def out(self) -> Path:
        return self.dir / OUT_NAME


def _check_sid(sid: object) -> str:
    if not isinstance(sid, str) or not _SID.fullmatch(sid):
        raise PrepareError("prepare_not_found", 404)
    return sid


def create_candidate(
    project_root: str | Path, source_rel: str, python: str, *, sid: str | None = None
) -> PrepareCandidate:
    """建候选目录并登记**一份**原始数据文件（项目内、或关联的外部数据文件夹 `@data/…` 里；普通文件、非符号链接出界；不拷贝）。
    外部文件夹只读：登记的只是这一个文件的真实路径（读白名单只放它自己，不放它所在的文件夹），整理脚本与整理后的表采用时都写进**项目**。失败不留目录。"""
    root = Path(project_root)
    label = normalize_label(source_rel)
    real = datalink.resolve(root, label) if label else None
    if real is None:
        raise PrepareError("prepare_source_invalid", 400)
    try:
        st = os.stat(real)
    except OSError:
        raise PrepareError("prepare_source_invalid", 400) from None
    if not stat.S_ISREG(st.st_mode) or st.st_size > SOURCE_MAX_BYTES:
        raise PrepareError("prepare_source_invalid", 400)
    # 凭据硬拦（与 AI 读取范围同一套 `ReadScope`：凭据目录、`.env*` / `*.pem` / `id_*` / `password*` 这类文件名）：项目里的这种文件
    # 也不能登记成数据源——登记了 `read_file` / `sample_file` 就会把原文发给模型，而 `scrub_secret_shapes` 认不出没有固定形状的口令（Codex #2356 P1）。
    # 要的名字与链接指到的名字都看（`check` 词法与解析后各判一次）；「在主目录 / 项目之外」不是这里的事（项目可以在别的盘上）
    scope = readscope.ReadScope(home=os.path.expanduser("~"), project_root=root)
    lexical_base, lexical_rel = datalink.split(root, label) or (root, label)
    if scope.check(
        os.path.join(str(lexical_base), *lexical_rel.split("/"))
    ).reason == readscope.REASON_DENIED or scope.is_denied(str(real)):
        raise PrepareError("prepare_source_invalid", 400)
    prune_expired()
    sid = sid or uuid.uuid4().hex[:12]
    cdir = PREPARE_DIR / _check_sid(sid)
    cdir.parent.mkdir(parents=True, exist_ok=True)
    try:
        cdir.mkdir(exist_ok=False)
    except FileExistsError:
        raise PrepareError("prepare_exists", 409) from None
    src = Source(label, real, st.st_size, identity_of(real))
    return PrepareCandidate(sid, cdir, root, src, label, python)


def continue_candidate(prev: PrepareCandidate) -> PrepareCandidate:
    """「接着说」的新候选（ADR 0215 修订 2026-11-28 第 3 条）：新目录里放一份上一个 `ready` 候选 `prepare.py` 的**原字节**
    （可写；上一个候选原样不动、仍是 `ready`），登记同一份数据（同一个 `Source`、同一个输入 sha256）。这一轮失败 / 取消只删新目录，
    上一轮的可用结果完好；成功后由调用方换过去并删旧目录。`prev` 必须是通过检查并已 `stage` 的候选（`prev.ready` 且事实在）。"""
    facts = prev.checked
    if not prev.ready or facts is None:
        raise PrepareError("prepare_not_found", 404)
    try:
        script = prev.script.read_bytes() if not prev.script.is_symlink() else None
    except OSError:
        script = None
    if script is None or _sha256_bytes(script) != facts["script_sha256"]:
        raise PrepareError("prepare_candidate_changed", 409)
    cdir = PREPARE_DIR / _check_sid(uuid.uuid4().hex[:12])
    try:
        cdir.mkdir(exist_ok=False)
    except OSError:
        raise PrepareError("prepare_exists", 409) from None
    # 候选目录（Tavotto 自己的缓存）里的那份副本，不是用户项目里的脚本：用户脚本只经 `scriptlock.write_script`（采用时的 `create_script`）；
    # 与 `_run_in` 往试跑目录放副本（`copy_to`）同一类写法
    seed = cdir / SCRIPT_NAME
    try:
        seed.write_bytes(script)
    except OSError:
        remove_dir(cdir)
        raise PrepareError("prepare_candidate_changed", 409) from None
    cand = PrepareCandidate(
        cdir.name, cdir, prev.project_root, prev.source, prev.source_rel, prev.python
    )
    if "source_sha256" in prev.extras:
        cand.extras["source_sha256"] = prev.extras["source_sha256"]
    return cand


# --------------------------------------------------------------------------- 解释器与可用包
_PROBE_CODE = """
import sys, json, importlib.util as u, importlib.metadata as m
out = {"python": "%d.%d.%d" % sys.version_info[:3]}
for n in ("numpy", "pandas"):
    if u.find_spec(n) is None:
        out[n] = None
    else:
        try:
            out[n] = m.version(n)
        except Exception:
            out[n] = "?"
print(json.dumps(out))
"""
_PROBE_CACHE: dict[str, str] = {}
NOTE_FALLBACK = (
    "Python version unknown; use only the Python standard library. Do not import tavotto."
)


def probe_environment(python: str, project_root: Path) -> str:
    """首条消息里那一行：Python 版本、numpy / pandas 是否可导入（只有有 / 无与版本号）。同一个解释器只探一次；探测在同一个受保护的
    子进程里跑（断网、读白名单、不装包、`find_spec` 不导入包）；失败回保守的「只用标准库」。"""
    if python in _PROBE_CACHE:
        return _PROBE_CACHE[python]
    note = NOTE_FALLBACK
    try:
        with trial.scratch_dir("prepare-probe") as d:
            res = trial.run_python(
                python,
                code=_PROBE_CODE,
                timeout=trial.INSPECT_TIMEOUT_S,
                trial_dir=d,
                strict_deny=strict_roots(project_root),
                tamper="stdlib",
                read_allow=read_allow_for(python, ()),
            )
        if res.get("status") == "ok" and res.get("returncode") == 0:
            info = json.loads((res.get("stdout") or "").strip().splitlines()[-1])
            parts = [f"Python {info['python']}"]
            for name in ("numpy", "pandas"):
                v = info.get(name)
                parts.append(f"{name} {v} is available" if v else f"{name} is not available")
            note = (
                "; ".join(parts)
                + ". Use only the Python standard library and the packages listed as available here. "
                "Do not import tavotto."
            )
    except Exception:  # noqa: BLE001 - 探测失败只是保守
        note = NOTE_FALLBACK
    _PROBE_CACHE[python] = note
    return note


# --------------------------------------------------------------------------- 输出整理（给模型看的）
def _path_forms(p: str | os.PathLike) -> list[str]:
    raw = os.fspath(p)
    forms = {raw, os.path.realpath(raw), os.path.abspath(raw)}
    forms |= {f.replace("\\", "/") for f in forms} | {f.replace("/", "\\") for f in forms}
    return sorted((f for f in forms if f), key=len, reverse=True)


def sanitize_output(text: str, mapping: list[tuple[str, str]]) -> str:
    """把绝对路径换成标签（试跑目录 → `work`、原始文件 → `source/<标签>`、主目录 → `~`），再过全套 `readscope.scrub`。
    mac / Windows 的文件系统不分大小写，所以不区分大小写地换。`mapping` 里长的在前。"""
    flags = re.IGNORECASE if (os.name == "nt" or sys.platform == "darwin") else 0
    for old, new in mapping:
        for form in _path_forms(old):
            text = re.sub(re.escape(form), lambda _m, n=new: n, text, flags=flags)
    return readscope.scrub(text)


def _tail_chars(text: str, limit: int = OUTPUT_CLIP_CHARS) -> str:
    if len(text) <= limit:
        return text
    return "[... earlier output omitted ...]\n" + text[-limit:]


# --------------------------------------------------------------------------- 报告行
def parse_report(stdout: str) -> tuple[dict | None, str]:
    """stdout 最后一个非空行必须是 `{"rows_in","rows_out","dropped"}`（恰好这三个键）。回 `(报告, "")` 或 `(None, 原因短码)`。"""
    lines = [ln for ln in (stdout or "").splitlines() if ln.strip()]
    if not lines:
        return None, "report_missing"
    try:
        obj = json.loads(lines[-1])
    except ValueError:
        return None, "report_missing"
    if not isinstance(obj, dict) or set(obj) != {"rows_in", "rows_out", "dropped"}:
        return None, "report_invalid"

    def nonneg(v) -> bool:
        return type(v) is int and v >= 0

    if not nonneg(obj["rows_in"]) or not nonneg(obj["rows_out"]):
        return None, "report_invalid"
    dropped = obj["dropped"]
    if not isinstance(dropped, list) or len(dropped) > DROPPED_MAX:
        return None, "report_invalid"
    for d in dropped:
        if (
            not isinstance(d, dict)
            or set(d) != {"reason", "count"}
            or not isinstance(d["reason"], str)
            or not 1 <= len(d["reason"]) <= REASON_MAX
            or any(ord(c) < 32 for c in d["reason"])
            or type(d["count"]) is not int
            or d["count"] <= 0
        ):
            return None, "report_invalid"
    return obj, ""


def reconciled(report: dict) -> bool:
    return report["rows_in"] == report["rows_out"] + sum(d["count"] for d in report["dropped"])


# --------------------------------------------------------------------------- 一次试跑
@dataclass
class TrialRun:
    status: str  # ok | timeout | spawn_failed | env_unavailable | trial_unguarded | scratch_failed | input_changed | cancelled | no_time
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    seconds: float = 0.0
    out_size: int | None = None
    out_sha256: str | None = None
    extra_outputs: list[str] = field(default_factory=list)
    blocked: dict = field(default_factory=dict)
    output_truncated: bool = False
    out_copy: Path | None = None
    preview: str = ""
    sample: bool = False


def _make_sample(src: Source, dest_dir: Path, nbytes: int) -> Path:
    """输入的前 `nbytes` 字节（截到最后一个换行；没有换行就原样）。放进试跑目录的 `in/`，保留原文件名（脚本可能按扩展名分流）。"""
    with open(src.path, "rb") as fh:
        raw = fh.read(nbytes)
    if len(raw) == nbytes:
        cut = raw.rfind(b"\n")
        if cut > 0:
            raw = raw[: cut + 1]
    dest_dir.mkdir(exist_ok=True)
    out = dest_dir / Path(src.path).name
    out.write_bytes(raw)
    return out


def _stray_files(trial_dir: Path, sample_name: str | None) -> list[str]:
    """试跑目录里「不该有」的产物：`work/`、`in/`、`out/` 里除脚本、读表模块、指定输出、输入样本、守卫握手文件外的一切（含子目录与链接），
    以及试跑目录顶层的陌生名字。`tmp/`、`mpl/` 是草稿区，不计。"""
    allowed = {
        ("work", SCRIPT_NAME),
        ("work", runtime_module()[0]),
        ("work", OUT_NAME),
        ("out", "result.json"),
        *([("in", sample_name)] if sample_name else []),
    }
    stray: list[str] = []
    try:
        for top in os.scandir(trial_dir):
            if (
                top.name not in ("work", "tmp", "mpl", "out", "in")
                and top.name != trial.PENDING_MARKER
            ):
                stray.append(top.name)
    except OSError:
        pass
    for sub in ("work", "in", "out"):
        try:
            entries = list(os.scandir(trial_dir / sub))
        except OSError:
            continue
        for e in entries:
            if e.name == "__pycache__":
                continue
            if e.is_symlink() or e.is_dir(follow_symlinks=False) or (sub, e.name) not in allowed:
                stray.append(f"{sub}/{e.name}")
    return stray


def run_trial(
    cand: PrepareCandidate,
    *,
    timeout: float,
    hash_seed: int,
    sample_bytes: int | None = None,
    keep_output: bool = False,
    cancel: threading.Event | None = None,
) -> TrialRun:
    """在一个专用试跑目录里跑一次 `prepare.py`（`trial.run_python`：写入绊线 + 禁起进程 + 系统沙盒 + 断网 + 读白名单），
    返回事实。输出 CSV 只留 `size` / `sha256`（`keep_output` 才复制回候选目录的 `out.csv`）。试跑目录无论成败都清理。"""
    if cancel is not None and cancel.is_set():
        return TrialRun("cancelled")
    try:
        before = identity_of(cand.source.path)
    except OSError:
        return TrialRun("input_changed")
    if tuple(cand.source.identity) != before:
        return TrialRun("input_changed")
    try:
        script_bytes = cand.script.read_bytes() if not cand.script.is_symlink() else b""
    except OSError:
        script_bytes = b""
    if not script_bytes.strip():
        return TrialRun("script_missing")
    t0 = time.monotonic()
    try:
        with trial.scratch_dir(f"prepare-{cand.sid}") as trial_dir:
            return _run_in(
                cand,
                trial_dir,
                script_bytes,
                before,
                t0,
                timeout,
                hash_seed,
                sample_bytes,
                keep_output,
                cancel,
            )
    except OSError:
        return TrialRun("scratch_failed")


def _run_in(
    cand, trial_dir, script_bytes, before, t0, timeout, hash_seed, sample_bytes, keep_output, cancel
):
    work = trial_dir / "work"
    copy_to = work / "prepare.py"  # 试跑目录里的副本（Tavotto 自己的缓存，不是用户脚本）
    copy_to.write_bytes(script_bytes)
    module_name, module_bytes = (
        runtime_module()
    )  # 读表模块放在脚本旁边：`import tavotto_plot_xxxxxxxx` 与采用后在 `tavotto_figures/` 里一样
    (work / module_name).write_bytes(module_bytes)
    input_path, sample_name = cand.source.path, None
    if sample_bytes is not None and sample_bytes < cand.source.size:
        made = _make_sample(cand.source, trial_dir / "in", sample_bytes)
        input_path, sample_name = str(made), made.name
    out_path = work / OUT_NAME
    res = trial.run_python(
        cand.python,
        script=str(copy_to),
        argv=(input_path, str(out_path)),
        timeout=timeout,
        trial_dir=trial_dir,
        extra_env={"PYTHONHASHSEED": str(hash_seed)},
        strict_deny=strict_roots(cand.project_root),
        tamper="stdlib",
        read_allow=read_allow_for(cand.python, [cand.source.path]),
        cancel=cancel,
    )
    run = TrialRun(
        res.get("status", "spawn_failed"),
        res.get("returncode"),
        res.get("stdout") or "",
        res.get("stderr") or "",
        time.monotonic() - t0,
        output_truncated=bool(res.get("output_truncated")),
        sample=sample_name is not None,
    )
    run.blocked = {
        "writes": list(res.get("blocked_writes") or []),
        "spawns": list(res.get("blocked_spawns") or []),
        "network": int(res.get("blocked_network") or 0),
        "reads": int(res.get("blocked_reads") or 0),
        "read_paths": list(res.get("blocked_read_paths") or []),
    }
    if run.status != "ok":
        return run
    run.extra_outputs = _stray_files(trial_dir, sample_name)
    try:
        if identity_of(cand.source.path) != before:
            run.status = "input_changed"
            return run
    except OSError:
        run.status = "input_changed"
        return run
    if out_path.is_symlink():
        run.extra_outputs.append(f"work/{OUT_NAME} (link)")
    elif out_path.is_file():
        run.out_size = out_path.stat().st_size
        if run.out_size <= OUT_MAX_BYTES:
            run.out_sha256 = file_sha256(out_path, cancel)
            run.preview = _preview(out_path)
            if keep_output and run.out_sha256 is not None:
                tmp = cand.dir / (OUT_NAME + ".tmp")
                shutil.copyfile(out_path, tmp)
                os.replace(tmp, cand.out)
                run.out_copy = cand.out
    return run


def _preview(path: Path) -> str:
    """输出表的前几行原文（≤ `PREVIEW_CHARS` 字符）。只套密钥形状规则（这是数据）。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(PREVIEW_CHARS * 4)
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()[:PREVIEW_LINES]
    return readscope.scrub_secret_shapes("\n".join(lines))[:PREVIEW_CHARS]


# --------------------------------------------------------------------------- 契约核对
def _strict_utf8(path: str | os.PathLike) -> bool:
    dec = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                dec.decode(chunk)
            dec.decode(b"", final=True)
    except (UnicodeDecodeError, OSError):
        return False
    return True


def table_facts(path: str | os.PathLike) -> tuple[dict | None, str]:
    """用现有读表读输出：`({"columns", "numeric_columns", "rows"}, "")` 或 `(None, 原因)`。"""
    info = ai_data_figure.read_text_table(path)
    if info.summary is None:
        return None, "table_unreadable"
    s = info.summary
    rows = s.row_count if s.row_count is not None else len(s.rows)
    numeric = [c for c in s.columns if s.per_column.get(c) and s.per_column[c].numeric > 0]
    return {"columns": list(s.columns), "numeric_columns": numeric, "rows": rows}, ""


def judge_basic(run: TrialRun) -> tuple[str, str, dict | None]:
    """一次试跑的**运行级**硬性判据（写出面、退出码、额外产物、报告行、输出文件在不在 / 大小）。通过回 `("", "", {"report"})`。"""
    if run.status == "cancelled":
        return "cancelled", "Cancelled.", None
    if run.status == "timeout":
        return "run_timeout", "The script did not finish within its time limit.", None
    if run.status == "input_changed":
        return "input_changed", "The data file changed after the task started.", None
    if run.status == "script_missing":
        return "script_missing", "Create prepare.py with content first.", None
    if run.status != "ok":
        return "run_unavailable", f"The script could not be run ({run.status}).", None
    b = run.blocked
    if b.get("writes"):
        return (
            "blocked_writes",
            "The script tried to write outside its output file; only the output path may be written.",
            None,
        )
    if b.get("network"):
        return "blocked_network", "The script tried to use the network; there is none.", None
    if b.get("spawns"):
        return (
            "blocked_spawns",
            "The script tried to start another process; that is not allowed.",
            None,
        )
    if b.get("reads"):
        return (
            "blocked_reads",
            "The script tried to read a file other than its input; only the input file can be read.",
            None,
        )
    if run.output_truncated:
        return "output_flood", "The script printed far too much; print only a short summary.", None
    if run.returncode != 0:
        return "run_failed", f"The script exited with code {run.returncode}.", None
    if run.extra_outputs:
        return (
            "extra_output",
            "The script must write exactly one file, the output CSV; other files were written: "
            + ", ".join(sorted(readscope.scrub_secret_shapes(x) for x in run.extra_outputs)[:5]),
            None,
        )
    report, problem = parse_report(run.stdout)
    if report is None:
        return (
            problem,
            "The last line of stdout must be one JSON object with exactly rows_in, rows_out and dropped "
            "(a list of {reason, count}).",
            None,
        )
    if run.out_size is None:
        return "no_output", "The script did not write the output CSV given as sys.argv[2].", None
    if run.out_size > OUT_MAX_BYTES:
        return (
            "output_too_large",
            f"The output table is larger than {OUT_MAX_BYTES // 2**20} MiB.",
            None,
        )
    return "", "", {"report": report}


def judge_run(run: TrialRun, out_path: str | os.PathLike | None) -> tuple[str, str, dict | None]:
    """运行级判据 + 输出表判据（UTF-8、现有读表读得出、≥1 列数值、数据行数 == `rows_out`）。`out_path` 是取回的输出文件。
    通过回 `("", "", {"report", "table"})`。只看事实、不改任何东西。"""
    code, detail, facts = judge_basic(run)
    if code:
        return code, detail, None
    report = facts["report"]
    if out_path is None or not _strict_utf8(out_path):
        return "output_not_utf8", "The output CSV must be valid UTF-8.", None
    table, problem = table_facts(out_path)
    if table is None:
        return (
            problem,
            "The output could not be read as a table (one header row, comma separated).",
            None,
        )
    if not table["numeric_columns"]:
        return "no_numeric_column", "The output table needs at least one numeric column.", None
    if table["rows"] != report["rows_out"]:
        return (
            "rows_mismatch",
            f"The report says rows_out={report['rows_out']} but the table has {table['rows']} data rows.",
            None,
        )
    return "", "", {"report": report, "table": table}


def _missing_text(m: ai_data_prepare_omission.Missing) -> str:
    """漏数退回给模型的话：只有坐标与个数，不回显数据。"""
    return (
        f"The output was taken from {m.region} of sheet {readscope.scrub_secret_shapes(m.sheet)!r}, but {m.count} number(s) of that block are not in it: "
        f"{', '.join(m.places)}. They are filled cells, not blanks; usually a column was miscounted. Take columns by name "
        "from the `read_with` call of look_table and run check again. If they are left out on purpose, say so in the "
        "summary and call finish again. This check did not count."
    )


# --------------------------------------------------------------------------- 检查与试跑回调
class Checker:
    """一次任务里父进程这一侧的 `run_script` / `check` 回调（`PrepareHooks` 的实现）。"""

    def __init__(
        self,
        cand: PrepareCandidate,
        *,
        remaining: Callable[[], float],
        cancel: threading.Event | None = None,
    ):
        self.cand = cand
        self.remaining = remaining
        self.cancel = cancel or threading.Event()
        self._map: list[tuple[str, str]] | None = None
        #: 按 `reading` 写的脚本 → 它的 sha256 与应读出的表（`script_from_reading`）；模型之后改过脚本就不再适用
        self._reading: tuple[str, ai_data_prepare_reading.ReadingScript] | None = None
        #: 漏数检查（ADR 0249 修订 2026-12-23）：一次任务只退回一次
        self._omission = ai_data_prepare_omission.Watch(cand.source.path)
        self._told_missing = False
        #: 建议的画法画不全（`review_plot`）：一次任务同样只退回一次
        self._told_plot = False
        #: 最近一次检查里全量那一遍的实测秒数：退回改画法前按它留出再核一遍的时间
        self._run_s = 0.0
        #: 与 `PrepareHooks.extras` 同一个（`make_hooks`）：告诉工具这一次检查不占次数
        self.extras: dict = {}

    # ---- 文本整理 ----
    def _mapping(self) -> list[tuple[str, str]]:
        m: list[tuple[str, str]] = [
            (self.cand.source.path, f"source/{self.cand.source.label}"),
            *(
                [(str(linked), "<linked-data>")]
                if (linked := datalink.linked_root(self.cand.project_root)) is not None
                else []
            ),
            (str(self.cand.project_root), "<project>"),
            (str(self.cand.dir), "<candidate>"),
            (str(trial.trial_root()), "<trial>"),
            (str(config.data_dir()), "<tavotto-data>"),
            (os.path.expanduser("~"), "~"),
        ]
        return sorted(m, key=lambda kv: len(kv[0]), reverse=True)

    def _clean(self, text: str, limit: int = OUTPUT_CLIP_CHARS) -> str:
        text = sanitize_output(text, self._mapping())
        # 每次试跑目录的名字（会话名 + 随机后缀）也不给模型看：`<trial>/<目录名>/work/…` → `<trial>/work/…`
        text = re.sub(r"<trial>[/\\][^/\\\s\"']+", "<trial>", text)
        # Windows：占位符后面的路径用正斜杠、行尾统一成 LF，三个平台喂给模型的报错长得一样
        text = re.sub(
            r"(<trial>|<project>|<candidate>|<tavotto-data>)((?:\\[^\\\s\"']+)+)",
            lambda m: m.group(1) + m.group(2).replace("\\", "/"),
            text.replace("\r\n", "\n"),
        )
        return _tail_chars(text, limit)

    # ---- run_script ----
    def run_script(self, args: dict) -> HookReply:
        if self.cancel.is_set():
            return HookReply(False, "Cancelled.", "cancelled")
        room = self.remaining() - 15
        if room < 5:
            return HookReply(False, "No time is left for another run.", "no_time")
        timeout = min(float(args.get("timeout_s") or 120.0), prepare_tools.RUN_TIMEOUT_MAX_S, room)
        run = run_trial(
            self.cand,
            timeout=timeout,
            hash_seed=1,
            sample_bytes=args.get("sample_bytes"),
            cancel=self.cancel,
        )
        return self._reply(run)

    def _reply(self, run: TrialRun) -> HookReply:
        parts = [f"exit {run.returncode}" if run.returncode is not None else f"status {run.status}"]
        if run.sample:
            parts[0] += " (run on the first part of the file only)"
        if run.stdout.strip():
            parts.append("--- stdout ---\n" + self._clean(run.stdout))
        if run.stderr.strip():
            parts.append("--- stderr ---\n" + self._clean(run.stderr))
        b = run.blocked
        notes = [
            f"{k}: {v}"
            for k, v in (
                ("blocked_writes", len(b.get("writes") or [])),
                ("blocked_spawns", len(b.get("spawns") or [])),
                ("blocked_network", b.get("network", 0)),
                ("blocked_reads", b.get("reads", 0)),
            )
            if v
        ]
        if notes:
            parts.append("\n".join(notes))
        if run.extra_outputs:
            parts.append("extra files written (not allowed): " + ", ".join(run.extra_outputs[:5]))
        if run.out_size is not None:
            parts.append(f"--- output table: {run.out_size} bytes ---\n{run.preview}")
        ok = run.status == "ok" and run.returncode == 0
        code = "" if ok else (run.status if run.status != "ok" else "run_failed")
        return HookReply(
            ok,
            "\n".join(parts),
            code,
            "run ok" if ok else f"run failed ({code})",
        )

    # ---- 只交读法（ADR 0249 第 3 期）----
    def script_from_reading(self, reading: dict) -> HookReply:
        """`finish(reading=…)` → Tavotto 写的 `prepare.py` 全文（`HookReply.text`）；读不成 = `ok=False` + 稳定码。不写任何文件。"""
        try:
            made = ai_data_prepare_reading.build(
                self.cand.source.path, reading, runtime_module()[0].removesuffix(".py")
            )
        except ai_data_prepare_reading.ReadingError as exc:
            return HookReply(False, "", exc.code)
        self._reading = (_sha256_bytes(made.script.encode("utf-8")), made)
        return HookReply(True, made.script)

    # ---- check ----
    def check(self) -> tuple[bool, str]:
        cand = self.cand
        try:
            source = cand.script.read_bytes() if not cand.script.is_symlink() else b""
        except OSError:
            source = b""
        if not source.strip():
            return False, "script_missing: create prepare.py first"
        try:
            ast.parse(source.decode("utf-8", errors="replace"))
        except SyntaxError as exc:
            return False, f"syntax_error: line {exc.lineno}: {exc.msg}"
        if cand.source.identity and identity_of(cand.source.path) != tuple(cand.source.identity):
            return (
                False,
                "check failed (input_changed): The data file changed after the task started.",
            )
        # 输入的 sha256：整任务只算一次
        if "source_sha256" not in cand.extras:
            try:
                digest = file_sha256(cand.source.path, self.cancel)
            except OSError:
                return False, "check failed (input_unreadable): The data file could not be read."
            if digest is None:
                return False, "check failed (cancelled): cancelled"
            cand.extras["source_sha256"] = digest
        # 第一遍：全量，用剩余墙钟
        room = self.remaining() - 20
        if room < FULL_RUN_MIN_S:
            return False, "check failed (no_time): No time is left for a full run."
        cand.checked = None  # 重新核：之前通过的那一份事实作废（out.csv 会被这次的输出替换）
        first = run_trial(cand, timeout=room, hash_seed=1, keep_output=True, cancel=self.cancel)
        self._run_s = first.seconds
        code, detail, facts = judge_run(first, first.out_copy)
        if code:
            return False, self._fail(code, detail, first)
        report, table = facts["report"], facts["table"]
        if self._reading is not None and self._reading[0] == _sha256_bytes(source):
            want = self._reading[1]
            if (tuple(table["columns"]), table["rows"]) != (want.columns, want.rows):
                return False, self._fail(
                    "reading_changed",
                    "The table written from this reading does not read back the same; write the script yourself.",
                    first,
                )
            missing = None  # Tavotto 照读法写的脚本逐格照抄，上面已核
        else:
            missing = self._omission.look(first.out_copy, report)
        # 剩下的时间不够改完再核一遍就不退回：宁可带着提醒交出，也不让整理因此失败
        if (
            missing is not None
            and not self._told_missing
            and self.remaining() > MISSING_RETRY_S + 3 * first.seconds
        ):
            self._told_missing = True  # 只退回一次：可能是有意不要，再交就放行
            self.extras["check_free"] = True
            return False, self._fail("values_missing", _missing_text(missing), first)
        # 第二遍：确定性（不同的 PYTHONHASHSEED）。第一遍太慢（或文件很大）就在前缀样本上比两次
        if first.seconds > DETERMINISM_FULL_S and cand.source.size > SAMPLE_CHECK_BYTES:
            determinism = "sample_only"
            # 每跑一遍之前都按**此刻**剩下的墙钟重算（第一遍可能已经把预算用得差不多了）：不够就收场，不超支（Codex #2356 P2）
            runs = []
            for seed in (3, 4):
                room_s = self.remaining() - 15
                if room_s < 5:
                    return (
                        False,
                        "check failed (no_time): No time is left for the determinism runs.",
                    )
                runs.append(
                    run_trial(
                        cand, timeout=min(room_s, 120.0), hash_seed=seed,
                        sample_bytes=SAMPLE_CHECK_BYTES, cancel=self.cancel,
                    )
                )  # fmt: skip
            pair = tuple(runs)
        else:
            determinism = "full"
            room2 = self.remaining() - 15
            if room2 < 5:
                return False, "check failed (no_time): No time is left for the second run."
            second = run_trial(
                cand, timeout=max(5.0, min(room2, max(FULL_RUN_MIN_S, first.seconds * 3))),
                hash_seed=2, cancel=self.cancel,
            )  # fmt: skip
            pair = (first, second)
        reports = []
        for r in pair[1:] if determinism == "full" else pair:
            code, detail, f2 = judge_basic(r)
            if code:
                return False, self._fail(code, detail, r)
            reports.append(f2["report"])
        if determinism == "full":
            reports.insert(0, report)
        if pair[0].out_sha256 != pair[1].out_sha256 or reports[0] != reports[1]:
            return False, self._fail(
                "nondeterministic",
                "Two runs on the same input gave different output; remove timestamps, random numbers "
                "and any dependence on set or hash ordering (sort before writing).",
                pair[1],
            )
        # 通过：记事实（`verify` / `stage` / `adopt` 只信它）。数值列的列名另放（不进 `checked`：它会进任务历史，列名不进历史）
        cand.extras["numeric_names"] = list(table["numeric_columns"])
        cand.extras.pop("suggested", None)  # 重新核过的表：上一份建议作废
        cand.checked = {
            "script_sha256": _sha256_bytes(source),
            "out_sha256": first.out_sha256,
            "out_size": first.out_size,
            "report": report,
            "columns": table["columns"],
            "numeric_columns": len(table["numeric_columns"]),
            "rows_out": table["rows"],
            "determinism": determinism,
            "accounting": "reconciled" if reconciled(report) else "not_reconciled",
            "source_sha256": cand.extras["source_sha256"],
        }
        cand.extras["missing"] = self.extras["missing"] = missing
        msg = (
            f"check passed: wrote {table['rows']} rows, {len(table['columns'])} columns "
            f"({len(table['numeric_columns'])} numeric); the script reported rows_in={report['rows_in']}, "
            f"rows_out={report['rows_out']}, dropped={json.dumps(report['dropped'], ensure_ascii=True)}; "
            f"two runs gave identical output ({determinism.replace('_', ' ')}); "
            + (
                "rows_in = rows_out + dropped."
                if cand.checked["accounting"] == "reconciled"
                else "rows_in is not rows_out + dropped (fine for a summary; say in your final answer how the rows relate)."
            )
        )
        return True, msg

    def review_plot(self, plot: dict) -> str | None:
        """表已通过检查、正要交卷：建议的画法画不全就回一段话让模型改一次表或改建议（ADR 0215 修订 2026-12-25），否则 None。
        只退回一次；剩下的时间不够改完再核一遍就不退回——宁可照旧交出。"""
        facts = self.cand.checked
        if self._told_plot or facts is None:
            return None
        if self.remaining() <= MISSING_RETRY_S + 3 * self._run_s:
            return None  # 再核一遍要重跑两三遍：不够就别让一次可选的改进丢掉已经通过的结果
        numeric = set(self.cand.extras.get("numeric_names") or ())
        raw = plot.get("y")
        asked = [raw] if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
        asked = [c for c in asked if isinstance(c, str)]
        absent = [c for c in asked if c not in facts["columns"]]
        texts = [c for c in asked if c in facts["columns"] and c not in numeric]
        said = None
        if absent:
            said = f"`plot.y` names {', '.join(map(repr, absent))}, which is not a column of the output table."
        elif texts:
            said = (
                f"Column(s) {', '.join(map(repr, texts))} are not numeric, so they cannot be drawn. Write plain numbers with a dot "
                "as decimal separator; split a cell that holds two numbers (a value and its error or share) into two columns."
            )
        else:
            self.suggest(plot)
            roles = self.cand.extras.pop("suggested", None) or {}
            try:
                from . import ai_data_prepare_plot  # 延后 import：出图规则只有交卷时才用得到

                said = ai_data_prepare_plot.review(self.cand.out, roles)
            except Exception:  # noqa: BLE001 - 试画只是提醒，自己出错不挡交卷
                said = None
        if said is None:
            return None
        self._told_plot = True
        return (
            f"{said} The table itself passed the check. Change prepare.py or `plot` and call finish again; if this is what the "
            "request needs, call finish again as it is. This check did not count."
        )

    def suggest(self, plot: dict) -> None:
        """模型在 `finish` 里给的默认画法 → 按**这次通过检查的输出表**核一遍，留下合法的（`cand.extras["suggested"]`）。
        `y`：数值列，去重、至多 `SUGGEST_MAX_Y` 个；`x` / `group`：表里的列、不与 `y` 相同、彼此不同；`color`（平面分布图的数值量）：数值列、与 `x`（也得是数值列）/ `y`（只有一列）都不同。`y` 一个都不合法 = 整份不收
        （没有纵轴的建议没法用）。只是之后出图的默认值，用户能改；不改变检查结论，也不进任务历史。"""
        cand = self.cand
        cand.extras.pop("suggested", None)
        facts = cand.checked
        if facts is None or not isinstance(plot, dict):
            return
        columns = list(facts["columns"])
        numeric = set(cand.extras.get("numeric_names") or ())
        raw_y = plot.get("y")
        raw_y = [raw_y] if isinstance(raw_y, str) else (raw_y if isinstance(raw_y, list) else [])
        ys: list[str] = []
        for c in raw_y:
            if isinstance(c, str) and c in numeric and c not in ys:
                ys.append(c)
        ys = ys[:SUGGEST_MAX_Y]
        if not ys:
            return
        out: dict = {"y": ys}
        x = plot.get("x")
        if isinstance(x, str) and x in columns and x not in ys:
            out["x"] = x
            kind = plot.get("x_kind")
            if (
                isinstance(kind, str) and kind in X_KINDS
            ):  # 没有合法的 x 就没有 x_kind；闭集外的值丢掉（不影响其余建议）
                out["x_kind"] = kind
        g = plot.get("group")
        if isinstance(g, str) and g in columns and g not in ys and g != out.get("x"):
            out["group"] = g
        # 平面分布图（`finish(plot.color)`）：`x` / `y` 是两个位置坐标、`color` 是每个位置的量。三列都得是输出表里不同的数值列、`y` 只有一列；
        # 缺一个、同列或不是数值列就整项丢掉（`x` / `y` 的建议照旧；没有 `color` 的建议不受影响）
        c = plot.get("color")
        x_col = out.get("x")
        if (
            isinstance(c, str)
            and c in numeric
            and c != x_col
            and c not in ys
            and len(ys) == 1
            and isinstance(x_col, str)
            and x_col in numeric
        ):
            out["color"] = c
            out.pop("x_kind", None)  # 场图的横坐标是位置，不是有序序列或「每个个体量到的值」
        # 误差列（`finish(plot.error)`）：与 `y` 逐项对应，得是输出表里别处没用到的数值列；数目对不上或有一项不合法就整项丢掉，不错配
        e = plot.get("error")
        errs = [e] if isinstance(e, str) else (e if isinstance(e, list) else [])
        used = {*ys, out.get("x"), out.get("group"), out.get("color")}
        if (
            len(errs) == len(raw_y) == len(ys)
            and all(isinstance(c, str) and c in numeric and c not in used for c in errs)
            and len(set(errs)) == len(errs)
        ):
            out["error"] = errs
        if (
            plot.get("y_scale") == "log"
        ):  # 闭集 `log`（缺省线性不用说）；真不真画由配方层按取值判（`ai_data_recipe._ys_positive`）
            out["y_scale"] = "log"
        cand.extras["suggested"] = out

    def _fail(self, code: str, detail: str, run: TrialRun) -> str:
        text = f"check failed ({code}): {detail}"
        if code in ("run_failed", "report_missing", "report_invalid"):
            if run.stderr.strip():
                text += "\n--- stderr ---\n" + self._clean(run.stderr, 3000)
            if run.stdout.strip():
                text += "\n--- stdout (tail) ---\n" + self._clean(run.stdout, 1500)
        if run.sample:
            text += "\n(this run used the first part of the file only)"
        return text[:6000]


def make_hooks(
    cand: PrepareCandidate,
    *,
    remaining: Callable[[], float],
    cancel: threading.Event | None = None,
    resume: dict | None = None,
) -> PrepareHooks:
    """`resume`：「接着说」的第二轮及以后（`PrepareHooks.resume`）；没有 = 第一轮。"""
    checker = Checker(cand, remaining=remaining, cancel=cancel)
    checker.extras["checker"] = checker
    return PrepareHooks(
        sources={cand.source.label: cand.source},
        run_script=checker.run_script,
        check=checker.check,
        suggest=checker.suggest,
        review_plot=checker.review_plot,
        script_from_reading=checker.script_from_reading,
        environment_note=probe_environment(cand.python, cand.project_root),
        runtime_module=runtime_module()[0].removesuffix(".py"),
        extras=checker.extras,
        resume=resume,
    )


# --------------------------------------------------------------------------- 适配器
def _check(cid: str, stage: str, role: str, verdict: str, reason: str | None = None, **observed):
    return CheckResult(
        id=cid,
        layer="L1",
        stage=stage,
        role=role,
        verdict=verdict,
        reason_code=reason,
        observed=observed,
        kind="persistence" if cid.startswith("project.") else "figure",
    )


#: 宿主整理（`preparehost`）放在自己候选目录里的空标记：`PREPARE_DIR` 桌面与宿主共用，宿主只清带它的目录
HOST_MARK = ".tavotto-host"
_CAND_FILES = frozenset({SCRIPT_NAME, OUT_NAME, META_NAME, OUT_NAME + ".tmp", HOST_MARK})


class PrepareAdapter:
    """`data_prepare`：读一份原始数据，在候选里写准备脚本并核契约。**不写任何用户文件**。"""

    task_type = TASK_TYPE

    def validate(self, envelope) -> list[str]:
        problems = []
        if envelope.executor == ai_tasks.DETERMINISTIC:
            problems.append("executor_must_be_agent")
        if envelope.allowed_writes or envelope.new_figures:
            problems.append("no_user_writes")
        refs = envelope.input_refs
        if len(refs) != 1 or refs[0].get("kind") != "data_file":
            problems.append("exactly_one_data_file")
        return problems

    def plan(self, envelope):
        return ai_tasks.Plan(steps=("execute",))

    def verify(self, stage: str, run, cand: PrepareCandidate) -> list[CheckResult]:
        if stage == "precommit":
            return self._precommit(cand)
        if not cand.ready:
            return [_check("commit.staged", stage, "integrity", FAILED, "not_staged")]
        return [_check("commit.staged", stage, "integrity", VERIFIED)]

    def _precommit(self, cand: PrepareCandidate) -> list[CheckResult]:
        st = "precommit"
        facts = cand.checked
        if facts is None:
            return [_check("prepare.contract", st, "goal", FAILED, "prepare_not_checked")]
        out: list[CheckResult] = []
        try:
            script = cand.script.read_bytes() if not cand.script.is_symlink() else None
        except OSError:
            script = None
        if script is None:
            out.append(_check("candidate.target", st, "integrity", FAILED, "target_missing"))
        elif _sha256_bytes(script) != facts["script_sha256"]:
            out.append(
                _check(
                    "candidate.target",
                    st,
                    "integrity",
                    FAILED,
                    "candidate_changed_since_validation",
                )
            )
        else:
            out.append(_check("candidate.target", st, "integrity", VERIFIED))
        try:
            same_out = (
                not cand.out.is_symlink()
                and cand.out.stat().st_size == facts["out_size"]
                and file_sha256(cand.out) == facts["out_sha256"]
            )
        except OSError:
            same_out = False
        out.append(
            _check("prepare.contract", st, "goal", VERIFIED)
            if same_out
            else _check("prepare.contract", st, "goal", FAILED, "prepare_output_changed")
        )
        try:
            names = {p.name for p in cand.dir.iterdir()}
        except OSError:
            names = set()
        extra = sorted(names - _CAND_FILES)
        out.append(
            _check("candidate.tree", st, "integrity", FAILED, "other_file_changed", files=extra[:5])
            if extra
            else _check("candidate.tree", st, "integrity", VERIFIED)
        )
        try:
            unchanged = identity_of(cand.source.path) == tuple(cand.source.identity)
        except OSError:
            unchanged = False
        out.append(
            _check("project.data", st, "integrity", VERIFIED)
            if unchanged
            else _check("project.data", st, "integrity", FAILED, "data_changed")
        )
        return out

    def explain(self, outcome: str, unmet: list[dict]) -> dict:
        return {
            "message_key": f"task.{TASK_TYPE}.{outcome}",
            "params": {"unmet": [u["constraint_id"] for u in unmet]},
        }


ADAPTER = PrepareAdapter()


def ensure_registered() -> None:
    if ai_tasks.ADAPTERS.get(TASK_TYPE) is not ADAPTER:
        ai_tasks.register(ADAPTER)


def envelope_for(
    cand: PrepareCandidate,
    instruction: str,
    *,
    rid: str | None = None,
    executor: str = "builtin",
    wall_s: float = WALL_S,
) -> ai_tasks.TaskEnvelope:
    """任务契约：一份 `data_file` 输入、**不允许写用户文件**。预算：1 次 Agent、不外层修正（循环里 check→改就是修正）、
    `max_renders` 记 check 次数上限。"""
    return ai_tasks.TaskEnvelope.from_dict(
        {
            "schema_version": ai_tasks.SCHEMA_VERSION,
            "task_type": TASK_TYPE,
            "project_ref": {"project_key": str(cand.project_root)},
            "client_request_id": rid,
            "user_intent": instruction,
            "input_refs": [
                {"kind": "data_file", "path_rel": cand.source_rel, "size": cand.source.size}
            ],
            "output_contract": {"allowed_writes": [], "new_figures": False},
            "execution_policy": {"executor": executor},
            "budget": {
                "max_agent_runs": 1,
                "max_corrections": 0,
                "max_renders": MAX_CHECKS,
                "max_wall_s": wall_s,
            },
        }
    )


# --------------------------------------------------------------------------- 执行器
AgentFn = Callable[[PrepareCandidate, PrepareHooks, str, threading.Event], dict]


def inprocess_agent(model, *, limits=None) -> AgentFn:
    """进程内驱动 `data_prepare` 工具集的 `agent` 回调（测试用；`NO_REDACTION`）：回最后那条 `done` 事件。
    生产里的回调在 `ai_data_prepare_session`（同样进程内、同一个工具集，但带连接的密钥过滤器与进度事件）。"""

    def run(cand: PrepareCandidate, hooks: PrepareHooks, instruction: str, cancel) -> dict:
        events: list[dict] = []
        envelope = RunEnvelope(
            task_type=TASK_TYPE,
            cwd=cand.dir,
            target="",
            instruction=instruction,
            limits=limits or prepare_tools.PREPARE_LIMITS,
            redactor=NO_REDACTION,
            hooks=hooks,
        )
        loop.run(model, prepare_tools.DataPrepareToolset(), envelope, events.append, cancel)
        return events[-1] if events else {"type": "done", "ok": False, "reason": "internal"}

    return run


class PrepareExecutor:
    """`execute` = 驱动 `agent`；`commit` = 把通过检查的候选留存成 ready（候选目录 + meta.json），**不写任何用户文件**。"""

    executor_id = "builtin"
    kind = "agent"
    writes_user_files = False

    def __init__(
        self,
        cand: PrepareCandidate,
        agent: AgentFn,
        instruction: str,
        *,
        resume: dict | None = None,
    ):
        self.cand = cand
        self._agent = agent
        self._instruction = instruction
        self._resume = resume

    def execute(self, run) -> PrepareCandidate:
        cand = self.cand
        try:
            hooks = make_hooks(
                cand, remaining=run.remaining, cancel=run.cancel_event, resume=self._resume
            )
            done = self._agent(cand, hooks, self._instruction, run.cancel_event)
        except BaseException:
            remove_dir(cand.dir)
            raise
        if run.cancelled():
            return cand  # 编排器随后按 cancelled 收场并 discard
        if done.get("ok") is not True:
            remove_dir(cand.dir)
            raise TaskError(f"agent_{done.get('reason') or 'internal'}")
        if cand.checked is None:
            remove_dir(cand.dir)
            raise TaskError("prepare_not_checked")
        return cand

    def commit(self, run, cand: PrepareCandidate) -> None:
        stage(cand)

    def discard(self, run, cand: PrepareCandidate) -> None:
        remove_dir(cand.dir)


# --------------------------------------------------------------------------- 留存 / 只读入口 / 采用
def stage(cand: PrepareCandidate) -> None:
    """通过检查的候选 → `ready`：写 `meta.json`，把 `out.csv` 与 `prepare.py` 置只读（ready 之后不再变）。"""
    facts = cand.checked
    if facts is None:
        raise TaskError("prepare_not_checked")
    st = cand.out.stat()
    meta = {
        "sid": cand.sid,
        "state": "ready",
        "project": os.path.realpath(cand.project_root),
        "source": {
            "label": cand.source.label,
            "size": cand.source.size,
            "identity": list(cand.source.identity),
            "sha256": facts["source_sha256"],
        },
        "script_sha256": facts["script_sha256"],
        "out": {
            "sha256": facts["out_sha256"],
            "size": facts["out_size"],
            "mtime_ns": st.st_mtime_ns,
        },
        "report": facts["report"],
        "columns": facts["columns"],
        "numeric_columns": facts["numeric_columns"],
        "rows_out": facts["rows_out"],
        "determinism": facts["determinism"],
        "accounting": facts["accounting"],
        #: 模型建议的默认画法（已按输出表核过，见 `Checker.suggest`）；没有 = 空
        "suggested": dict(cand.extras.get("suggested") or {}),
        "created": time.time(),
    }
    atomicio.write_bytes(cand.dir / META_NAME, atomicio.dumps_json(meta))
    for p in (cand.out, cand.script):
        with contextlib.suppress(OSError):
            os.chmod(p, 0o444)
    cand.ready = True


def _load_meta(sid: str) -> tuple[Path, dict]:
    cdir = PREPARE_DIR / _check_sid(sid)
    try:
        meta = json.loads((cdir / META_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PrepareError("prepare_not_found", 404) from None
    if not isinstance(meta, dict) or meta.get("state") != "ready" or meta.get("sid") != sid:
        raise PrepareError("prepare_not_found", 404)
    return cdir, meta


def candidate_table(sid: str) -> Path | None:
    """**只读入口**：候选整理好的表（`out.csv`）的路径，只在状态 `ready` 且文件未变（大小与 mtime 同 `meta`）时回；否则 None。
    给之后接 `ai_data_propose` 在**采用之前**出备选图用；ready 之后 `out.csv` 只读、不再变。调用方不得写它。"""
    try:
        cdir, meta = _load_meta(sid)
        p = cdir / OUT_NAME
        st = p.stat()
        if (
            p.is_symlink()
            or st.st_size != meta["out"]["size"]
            or st.st_mtime_ns != meta["out"]["mtime_ns"]
        ):
            return None
        return p
    except (PrepareError, OSError, KeyError, TypeError):
        return None


def candidate_script_dir(sid: str, project: str | Path, expected_sha: str) -> Path:
    """**只读入口**：这份 `ready` 候选的目录，给界面「采用前先看脚本」用；只回目录、不读文件（读的人自己绑定目录句柄、不跟随链接地读，并核字节与会话核过的哈希一致）。
    `expected_sha` 必须来自**会话内存里已核的候选**（`PrepareSessions.ready_script`），磁盘上的 `meta.json` 只用来对照：两者不一致（脚本与 `meta.json` 被一起改过）
    `prepare_candidate_changed`。候选不在 / 不是 ready / 别的项目 `prepare_not_found`；候选目录本身是链接 `prepare_candidate_changed`。"""
    cdir, meta = _load_meta(sid)
    if os.path.realpath(Path(project)) != meta.get("project"):
        raise PrepareError("prepare_not_found", 404)
    if os.path.islink(cdir) or not _under_prepare_dir(cdir):
        raise PrepareError("prepare_candidate_changed", 409)
    if not isinstance(expected_sha, str) or meta.get("script_sha256") != expected_sha:
        raise PrepareError("prepare_candidate_changed", 409)
    return cdir


def candidate_roles(sid: str) -> dict:
    """**只读入口**：这份候选的模型建议画法 `{"y": [列], "x"?: 列, "x_kind"?: "ordered" | "measure", "y_scale"?: "log", "group"?: 列, "color"?: 列}`（列名都在 `out.csv` 的表头里，已核过；`color` 只在
    平面分布图——`x` / `y` 是两个位置坐标、`color` 是每个位置的量——时有）；没有建议 / 候选不在 / 不是 ready = `{}`。只是出图时的默认值——用户选了别的就以用户的为准。"""
    try:
        _cdir, meta = _load_meta(sid)
    except PrepareError:
        return {}
    got = meta.get("suggested")
    return dict(got) if isinstance(got, dict) else {}


def discard(sid: str) -> dict:
    cdir = PREPARE_DIR / _check_sid(sid)
    if not cdir.is_dir():
        raise PrepareError("prepare_not_found", 404)
    remove_dir(cdir)
    return {"discarded": True}


def clean_text(value: object, limit: int = 80) -> str:
    """进 `#` 行 / 文件名位置的文字：不留逗号、引号、控制字符、反斜杠与井号以外的杂质，限长。"""
    text = re.sub(r"[^\w .+()\-/×:=]", "_", str(value), flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text.replace(",", "_")).strip()
    return text[:limit]


def provenance_lines(meta: dict, script_name: str, table_name: str, source_name: str) -> list[str]:
    """采用时写在 CSV 开头的 `#` 行（来源证明）。每行不含逗号 / 引号 / 换行（逗号会被读表当分隔符，让说明行变成数据）。"""
    r = meta["report"]
    dropped = "; ".join(
        f"{clean_text(d['reason'], REASON_MAX)} x {d['count']}" for d in r["dropped"][:10]
    )
    clean_source = clean_text(source_name)
    rerun_input = source_name if clean_source == source_name else "<input file>"
    return [
        "# tavotto-prepared table (made by an AI-written script; the script is not checked for correctness)",
        f"# source: {clean_source}",
        f"# source_bytes: {meta['source']['size']}",
        f"# source_sha256: {meta['source']['sha256']}",
        f"# script: {clean_text(script_name)}",
        f"# script_sha256: {meta['script_sha256']}",
        f"# rows_in: {r['rows_in']} (reported by the script)",
        f"# rows_out: {r['rows_out']}",
        f"# dropped: {dropped or 'none'}",
        f"# accounting: {meta['accounting']}",
        f"# determinism: {meta['determinism']}",
        f"# raw_output_sha256: {meta['out']['sha256']}",
        f"# rerun: python {clean_text(script_name)} {rerun_input} {clean_text(table_name)}",
    ]


def _free_names(figures_dir: Path, stem: str) -> tuple[str, str, str] | None:
    try:
        existing = {p.name.casefold() for p in figures_dir.iterdir()}
    except FileNotFoundError:
        existing = set()
    except OSError:
        return None
    for n in range(1, MAX_NUMBERED + 1):
        suffix = "" if n == 1 else f"_{n}"
        script, table = f"{stem}_prepare{suffix}.py", f"{stem}_prepared{suffix}.csv"
        if script.casefold() not in existing and table.casefold() not in existing:
            return stem, script, table
    return None


@dataclass
class AdoptPlan:
    """采用的「准备」一半（纯读，不写任何东西）：候选没变、数据没变、名字选好、要新建的两件的字节算好。"""

    cdir: Path
    meta: dict
    root: Path
    figures_dir: Path
    script_name: str
    table_name: str
    script_bytes: bytes
    table_bytes: bytes  # 已带来源 `#` 行（≥ 2 列时）
    src_path: Path
    #: 脚本 import 了读表模块时 = `(文件名, 字节)`：与脚本一起落进 `figures_dir`（不存在就建、字节相同就复用）；没 import = None
    runtime: tuple[str, bytes] | None = None

    @property
    def script_path(self) -> Path:
        return self.figures_dir / self.script_name

    @property
    def table_path(self) -> Path:
        return self.figures_dir / self.table_name


#: `expected_of` 从会话内存里核过的事实取出、拿来对照磁盘 `meta.json` 的那几项（除两个哈希外，都是来源证明要写进表头 / 回给界面的）
_EXPECTED_FACTS = ("report", "columns", "numeric_columns", "rows_out", "determinism", "accounting")


def expected_of(checked: dict | None) -> dict | None:
    """会话内存里已核的候选事实（`PrepareCandidate.checked`）→ `plan_adopt(expected=…)` 的期望值。没有事实 = None。
    过一遍 JSON（元组 → 列表）好与磁盘上的 `meta.json` 逐项相等地比。"""
    if not isinstance(checked, dict):
        return None
    out = {
        "script_sha256": checked["script_sha256"],
        "out_sha256": checked["out_sha256"],
        "source_sha256": checked["source_sha256"],
    }
    for key in _EXPECTED_FACTS:
        out[key] = json.loads(json.dumps(checked[key]))
    return out


def _meta_matches(meta: dict, expected: dict) -> bool:
    try:
        if (
            meta["script_sha256"] != expected["script_sha256"]
            or meta["out"]["sha256"] != expected["out_sha256"]
        ):
            return False
        if "source_sha256" in expected and meta["source"]["sha256"] != expected["source_sha256"]:
            return False
        return all(meta[k] == expected[k] for k in _EXPECTED_FACTS if k in expected)
    except (KeyError, TypeError):
        return False


def plan_adopt(sid: str, project: str | Path, *, expected: dict | None = None) -> AdoptPlan:
    """采用的「准备」一半：核候选字节（`prepare_candidate_changed`）、核原始数据没变（`data_changed`）、选空闲的名字、算出要写的字节。
    只读；与出图提交合并时由 `ai_data_prepare_figure` 调用，名字每次提交尝试时重新选（赛跑失败后再试不会撞同一个名字）。

    `expected`（issue #2452）：调用方**在内存里**持有的已核事实（会话的 `expected_of(cand.checked)`，或出备选时已按它核过、留在候选会话里的两个哈希）。
    给了就以它为准：磁盘上的 `meta.json` 与它不一致 = `prepare_candidate_changed`，候选字节也按它比——表 / 脚本与 `meta.json` 被**一起**改成彼此一致不放行。
    会话路径一律要给；不给只剩「候选字节与磁盘 meta 自洽」（没有会话的直接调用 / 测试）。
    读法：两份文件各**只读一次**，核的与之后写出去的是同一份字节；文件或候选目录是链接一律拒绝。"""
    cdir, meta = _load_meta(sid)
    root = Path(project)
    if os.path.realpath(root) != meta.get("project"):
        raise PrepareError("prepare_not_found", 404)
    if expected is not None and not _meta_matches(meta, expected):
        raise PrepareError("prepare_candidate_changed", 409)
    script_p, out_p = cdir / SCRIPT_NAME, cdir / OUT_NAME
    try:
        if cdir.is_symlink() or script_p.is_symlink() or out_p.is_symlink():
            raise PrepareError("prepare_candidate_changed", 409)
        script_bytes = script_p.read_bytes()
        table_bytes = out_p.read_bytes()
        if (
            _sha256_bytes(script_bytes) != meta["script_sha256"]
            or len(table_bytes) != meta["out"]["size"]
            or _sha256_bytes(table_bytes) != meta["out"]["sha256"]
        ):
            raise PrepareError("prepare_candidate_changed", 409)
    except OSError:
        raise PrepareError("prepare_candidate_changed", 409) from None
    runtime = None
    if imported := runtime_imports(script_bytes):
        # 试跑放的是当前这一版读表模块；脚本 import 的是别的版本（检查之后 Tavotto 升级过）就采用不了，重新整理即可
        module_name, module_bytes = runtime_module()
        if imported != {module_name.removesuffix(".py")}:
            raise PrepareError("prepare_candidate_changed", 409)
        runtime = (module_name, module_bytes)
    src = meta["source"]
    real_src = datalink.resolve(root, src["label"])
    try:
        if real_src is None or identity_of(real_src) != tuple(src["identity"]):
            raise PrepareError("data_changed", 409)
    except OSError:
        raise PrepareError("data_changed", 409) from None
    src_path = Path(real_src)
    # 关联的外部数据文件夹只读：整理脚本与整理后的表落在项目自己的 `tavotto_figures/`，不落数据旁
    figures_dir = (
        Path(os.path.realpath(root)) if datalink.is_mounted(src["label"]) else src_path.parent
    ) / FIGURES_DIR
    stem = _STEM_SAFE.sub("_", src_path.stem).strip("_") or "data"
    if figures_dir.is_symlink() or (os.path.lexists(figures_dir) and not figures_dir.is_dir()):
        raise PrepareError("figures_dir_unusable", 409)
    names = _free_names(figures_dir, stem)
    if names is None:
        raise PrepareError("prepare_names_exhausted", 409)
    _stem, script_name, table_name = names
    if len(meta["columns"]) >= 2:  # 单列表的 `#` 行会被读表当数据（列数相同），所以只在 ≥2 列时写
        head = "\n".join(provenance_lines(meta, script_name, table_name, src_path.name)) + "\n"
        table_bytes = head.encode("utf-8") + table_bytes
    return AdoptPlan(
        cdir,
        meta,
        root,
        figures_dir,
        script_name,
        table_name,
        script_bytes,
        table_bytes,
        src_path,
        runtime,
    )


def _place_runtime(path: Path, data: bytes, created: list[tuple[Path, bytes]]) -> None:
    """读表模块落进 `tavotto_figures/`：不存在就新建（记进 `created`，失败时一起撤回）、字节相同就复用；被改过 / 是链接 = 不覆盖，采用失败。"""
    with scriptlock.script_guard(path):
        state = ai_data_task.common_module_state(path, data)
        if state == "conflict":
            raise PrepareError("prepare_target_exists", 409)
        if state == "absent":
            try:
                scriptlock.create_script(path, data)
            except FileExistsError:
                raise PrepareError("prepare_target_exists", 409) from None
            created.append((path, data))


def adopt(
    sid: str,
    project: str | Path,
    *,
    info: dict | None = None,
    expected: dict | None = None,
    names: tuple[str, str] | None = None,
) -> dict:
    """用户采用：把准备脚本（候选字节原样）与整理好的表新建进 `<数据文件夹>/tavotto_figures/`（脚本 import 了读表模块时连同模块，见 `_place_runtime`）。只新建、永不覆盖；
    任一件已存在 / 写失败就回滚本次已建的（字节仍是自己的才删）。回项目相对 POSIX 路径。画图脚本不在这里（与出图合并的采用见 `ai_data_prepare_figure`）。
    `names`（可选）：用户确认过的（脚本名, 表名）。写入前重新选出来的名字与它不同（别的进程占了）= `prepare_target_exists`，不改名写。
    `info`（可选）：给了就往里填 `{table_sha256, table_size, facts}`（落盘的那张表的字节身份与来源证明事实），供会话记下「已采用的表」。"""
    plan = plan_adopt(sid, project, expected=expected)
    if names is not None and (plan.script_name, plan.table_name) != names:
        raise PrepareError("prepare_target_exists", 409)
    if info is not None:
        info.update(
            table_sha256=_sha256_bytes(plan.table_bytes),
            table_size=len(plan.table_bytes),
            meta=plan.meta,
        )
    cdir, root, figures_dir = plan.cdir, plan.root, plan.figures_dir
    script_name, table_name = plan.script_name, plan.table_name
    script_bytes, table_bytes = plan.script_bytes, plan.table_bytes
    script_path, table_path = figures_dir / script_name, figures_dir / table_name
    created: list[tuple[Path, bytes]] = []
    with inputremap.project_mutex(root):
        made_dir = not os.path.lexists(figures_dir)
        try:
            if made_dir:
                try:
                    figures_dir.mkdir()
                except OSError as exc:
                    mapped = ai_data_task.write_failure(exc)
                    if mapped is None:
                        raise
                    raise PrepareError(mapped.code, 409) from None
            try:
                with scriptlock.script_guard(script_path):
                    with scriptlock.script_guard(table_path):
                        for path, data in ((script_path, script_bytes), (table_path, table_bytes)):
                            try:
                                scriptlock.create_script(path, data)
                            except FileExistsError:
                                raise PrepareError("prepare_target_exists", 409) from None
                            created.append((path, data))
                        if plan.runtime is not None:
                            _place_runtime(figures_dir / plan.runtime[0], plan.runtime[1], created)
            except BaseException as exc:
                for path, data in reversed(created):
                    with contextlib.suppress(OSError):
                        if path.read_bytes() == data:
                            path.unlink()
                if made_dir:
                    with contextlib.suppress(OSError):
                        figures_dir.rmdir()
                if isinstance(exc, OSError):
                    mapped = ai_data_task.write_failure(exc)
                    if mapped is not None:
                        raise PrepareError(mapped.code, 409) from None
                raise
        finally:
            pass
    remove_dir(cdir)
    rel_dir = Path(os.path.relpath(figures_dir, os.path.realpath(root))).as_posix()
    return {"script": f"{rel_dir}/{script_name}", "table": f"{rel_dir}/{table_name}"}
