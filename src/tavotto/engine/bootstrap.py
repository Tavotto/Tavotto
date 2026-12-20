"""没有可用渲染环境时，替用户建一个（纯标准库，Flask 父进程 import）。

**绝不碰用户已有的环境。** 往用户的 conda / 系统 Python 里 `pip install` 是能
省事，但那是他做研究用的环境，被我们改坏了后果由他承担。这里的做法是在 Tavotto
自己的数据目录下建一个隔离 venv，只往里面装 matplotlib：

    <data_dir>/worker-env/

用得上它的是「机器上有 Python 但没装科学栈」的用户。已经有科学栈的用户走不到
这条路（`find_worker_python()` 先找到他们自己的环境就返回了），而这才是更好的
情况——用户的论文脚本往往还要 import scipy/pandas，那些只有他自己的环境才有。

机器上一个 Python 都没有时我们无能为力：venv 得由某个真解释器创建。那种情况
如实告诉用户去装 Python，不假装能修。

**Windows 桌面版走不到这里**：安装包自带 `runtime/`（见 `engine/runtime.py`），
`find_worker_python()` 直接就选中它——不弹「请先安装 Python」、不联网装包。
这条自建 venv 的路留给源码 / pip 安装模式，那是它本来的用途。
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from . import config, diagnostictext, runtime

if TYPE_CHECKING:
    from . import pool

VENV_DIR_NAME = "worker-env"
INSTALL_TIMEOUT_S = 900  # 首次装 matplotlib 要下几十 MB，网络慢时给足
PROBE_TIMEOUT_S = 30
#: 超时没有进程退出状态。POSIX 退出码是 0–255，负值是信号号；-256 两边都不是。
#: `_run` 把它交回 `install()`，记成 `class=timeout`，而不是把命令行写进日志。
_RC_TIMEOUT = -256
#: 失败摘录的单路上限。分类行写在摘录后面，整段日志再由 `_append` 截到末尾 8000 字。
_EXCERPT_CHARS = 4000
#: pip 日志里的地址可能带 userinfo 与查询串。主机与路径留下，凭据与 fragment 去掉。
_URL_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*://)"
    r"(?:[^\s/?#]*@)?"
    r"([^\s/?#]+)"
    r"([^\s?#]*)"
    r"(?:\?[^\s#]*)?"
    r"(?:#[^\s]*)?"
)
#: 没有 scheme 的请求目标也会带签名查询串——pip 重试时打的是
#: `Retrying (...) after connection broken by ...: /packages/x.whl?signature=TOKEN`。
#: 两种形状都去掉查询串：含 `/` 的路径后面的 `?…`，以及任何紧贴在词后、带 `=` 的 `?k=v`。
_PATH_QUERY_RE = re.compile(r"((?<!\S)[^\s?#]*/[^\s?#]*)\?[^\s#]+")
_ATTACHED_QUERY_RE = re.compile(r"(?<=[^\s?])\?[^\s#=]*=[^\s#]*")

LOG = logging.getLogger(__name__)


#: `attempt`：尝试身份，单调递增、进程内从 1 起（0 = 从没装过）。每开始一次**新**安装加一；`engine.bootstrap` 事件、
#: 环境状态 GET、install POST 响应都带它——前端凭它判「这条快照说的是哪一次」，不靠推断。
_progress: dict = {"state": "idle", "log": "", "error": None, "attempt": 0}
#: running 就是本次安装的占用标记。领用、日志和终态快照共用这把锁，耗时工作和通知都在锁外。
_attempt_lock = threading.Lock()
#: 进程级身份（启动时随机生成）：`attempt` 是进程内计数，后端重启会从 0 重来；前端凭 `(boot, attempt)` 判身份，
#: boot 变了就是另一个进程——它的 attempt 与上一个进程的不可比，直接采用而不是当成「更旧的」丢掉
_BOOT_ID = secrets.token_hex(8)
#: 这一次探测失败时的 stdout+stderr（按线程）。`matplotlib_version` 仍只回版本；
#: `install()` 只在那次调用失败后读它，不再探第二次。
_probe_failure = threading.local()


# ---------------------------------------------------------------------------
# 探测
# ---------------------------------------------------------------------------
def venv_python(root: Path | None = None) -> Path:
    """Tavotto 自管 venv 里的解释器路径（不保证存在）。"""
    base = (root or config.data_dir()) / VENV_DIR_NAME
    return base / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")


def _probe(python: str, expr: str, *, bundled: bool = False) -> str | None:
    """在指定解释器里求值，失败回 None。

    候选多半是**用户的**系统 Python（`find_base_python` 逐个问 `import venv`）：`-B`
    （`runtime.probe_args`）不许把 .pyc 写回它的安装目录；Tavotto 自己的环境按
    `runtime.owned_env` 把 matplotlib 缓存放回数据目录；`bundled=True`（问的是内置 runtime）按
    worker 同一套启动条件（`child_args` / `child_env`：摘掉外来的 PYTHONHOME / PYTHONPATH、缓存进数据目录）。

    失败时把这次的 stdout+stderr 留在 `_probe_failure`（先脱敏再截断）。调用方要摘录就读它，
    不要为了日志再跑一次 import。
    """
    _probe_failure.text = ""
    try:
        out = subprocess.run(
            [python, *runtime.probe_args(bundled=bundled), "-c", expr],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            env=runtime.probe_env(python, bundled=bundled),
            creationflags=runtime.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode == 0:
        return out.stdout.strip()
    _probe_failure.text = _excerpt(out.stdout) + _excerpt(out.stderr)
    return None


def matplotlib_version(python: str, *, bundled: bool = False) -> str | None:
    """`bundled`：`python` 是内置 runtime（调用方按 `pool.source_of` 判）——状态页与诊断包问的常常正是它。"""
    return _probe(python, "import matplotlib;print(matplotlib.__version__)", bundled=bundled)


def find_base_python(accept=None) -> str | None:
    """找一个能用来建 venv 的解释器——**不要求**它有 matplotlib。

    复用 pool 的候选清单（已含 conda / python.org / PATH 的常见落点），
    只是把判据从「有没有 matplotlib」换成「是不是个能建 venv 的 Python」。

    内置 runtime 明确排除：官方 embeddable 发行版不带 `ensurepip`，
    `python -m venv` 建到一半就失败，白白给用户一段看不懂的报错。

    `accept(路径, 版本串)` 的版本串是完整的「主.次.微」（同一次探测，不多起进程；补丁位约束要按它判，
    调用方要小版本自己取前两段）。是**额外**判据（受管环境要求版本在支持区间内，
    见 `managedenv.base_python`）。做成回调而不是让调用方自己再遍历一遍：
    候选清单与「跳过 bundled」这两条只该有一份实现。不给就是老行为。
    """
    from . import pool

    seen: set[str] = set()
    for cand, source in pool._prioritized_candidates():
        if source == pool.SOURCE_BUNDLED:
            continue
        if cand in seen or not Path(cand).exists():
            continue
        seen.add(cand)
        version = _probe(cand, "import venv,sys;print('%d.%d.%d' % sys.version_info[:3])")
        if not version:
            continue
        if accept is not None and not accept(cand, version):
            continue
        return cand
    return None


def _runtime_block() -> dict:
    """内置 runtime 的对外视图：装了什么版本、完不完整。"""
    st = runtime.status()
    info = st.get("manifest") or {}
    return {
        "present": st["present"],
        "valid": st["valid"],
        "expected": runtime.ships_bundled_runtime(),
        "python": (info.get("python") or {}).get("version"),
        "packages": info.get("packages") or {},
        "build": info.get("build") or {},
        "code": st["code"],
        "error": st["error"],
    }


#: 失败出在**用户自己选的环境**上（显式指定的解释器用不了、Conda 环境激活失败），与 Tavotto 的安装包无关：
#: （字面量与 `pool.EXPLICIT_UNUSABLE_CODE` 等同值：pool 依赖本模块，这里不能顶层 import 它。）桌面版（该带内置 runtime）也不许把它说成「安装文件不完整」——那会让用户去重装一个完好无损的 Tavotto。
USER_ENV_FAILURE_CODES = frozenset(
    {
        "explicit_python_unusable",
        "project_python_unusable",
        "conda_launcher_unavailable",
    }
)


def _error_text(rt: dict, failure, snap: dict) -> str | None:
    """`status()` 失败时给人看的一句话：用户自选环境的失败说它真实的原因；其余该带 runtime 却没有的才说「安装文件不完整」。"""
    if failure.code in USER_ENV_FAILURE_CODES:
        return str(failure)
    return runtime.repair_hint() if rt["expected"] else snap["error"]


def status() -> dict:
    """渲染环境现状——前端据此决定显示什么，以及要不要给「自动安装」。

    `source` 是关键字段：`bundled` 表示用的是随包附带的 Tavotto 内置环境，
    界面显示「Tavotto 内置环境」并且**不出现任何安装引导**——那时什么都不缺。
    """
    return status_with_resolution()[0]


def status_with_resolution() -> tuple[dict, tuple[str, str] | pool.WorkerError]:
    """公开状态和本次全局选择（或失败）。后者只供同一报告的项目部分使用，不进 JSON 或跨请求缓存。"""
    before = _snapshot()
    report, selected = _status_once()
    # 安装恰在慢探测期间成功时，旧 Python / 缺环境的答案不能配着新一轮 done 交出去。
    # 仅在跨过成功提交时补读一次。持续变化由下一次事件或刷新接手。
    if report["state"] == "done" and (
        before["state"] != "done" or before["attempt"] != report["attempt"]
    ):
        return _status_once()
    return report, selected


def _status_once() -> tuple[dict, tuple[str, str] | pool.WorkerError]:
    from . import pool

    rt = _runtime_block()
    try:
        with pool.collect_status_versions() as versions:
            python, source = pool.select_worker_python()
        bundled = source == pool.SOURCE_BUNDLED
        mpl = versions.get((python, bundled)) or matplotlib_version(python, bundled=bundled)
        # {attempt, state, error} 一次取成一致的快照，且放在探测之后、组装响应之前：
        # 探测期间安装若已走到终态，GET 要报这个终态——丢了终态 SSE 的重连对账全靠它
        snap = _snapshot()
        result = {
            "ok": True,
            "python": python,
            "source": source,
            "matplotlib": mpl,
            "managed": Path(python) == venv_python(),
            "bundled": source == pool.SOURCE_BUNDLED,
            "runtime": rt,
            # 谁在管 worker 的生命周期（Rust supervisor / Python 池）。
            # 冒烟脚本靠它断言「产物里真带了 workerd 且渲染真走了它」——
            # 回退是静默的，不报出来就只能靠「怎么有点慢」去猜。
            "control_plane": pool.control_plane(),
            "state": snap["state"],
            "attempt": snap["attempt"],
            "boot": _BOOT_ID,
        }
        return result, (python, source)
    except pool.WorkerError as exc:
        code = exc.code
        failure = exc
    # 桌面包不提供自动安装。找能建 venv 的 Python 会逐个执行候选，对这个响应没有用途。
    base = None if rt["expected"] else find_base_python()
    snap = _snapshot()  # 同上：在可能很慢的 find_base_python 之后再取
    result = {
        "ok": False,
        "python": None,
        "source": "",
        "matplotlib": None,
        "managed": False,
        "bundled": False,
        "runtime": rt,
        "control_plane": pool.control_plane(),
        # 该带 runtime 却带坏了：这不是「缺 Python」，是安装文件不完整。
        # 自动安装在这种情况下毫无意义（且 embeddable 里没有 pip），必须关掉。
        "code": code,
        "can_install": base is not None,
        "base_python": base,
        "state": snap["state"],
        "attempt": snap["attempt"],
        "boot": _BOOT_ID,
        "error": _error_text(rt, failure, snap),
    }
    return result, failure


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------
def _snapshot() -> dict:
    """`_progress` 的一致快照：与「置 running + attempt 加一」同一把锁，读不到半新半旧的组合。"""
    with _attempt_lock:
        return dict(_progress)


def progress() -> dict:
    return {**_snapshot(), "boot": _BOOT_ID}


def _data_dir_prefixes() -> list[str]:
    """日志里数据目录可能的写法：原样、realpath、另一种分隔符。长的先换。"""
    raw = os.fspath(config.data_dir()).rstrip("/\\")
    if not raw:
        return []
    variants = [raw]
    try:
        resolved = os.path.realpath(raw).rstrip("/\\")
    except OSError:
        resolved = ""
    if resolved:
        variants.append(resolved)
    out: list[str] = []
    for cand in variants:
        if not cand:
            continue
        out.append(cand)
        flipped = cand.replace("\\", "/") if "\\" in cand else cand.replace("/", "\\")
        if flipped != cand:
            out.append(flipped)
    return sorted(set(out), key=len, reverse=True)


def _sanitize(text: str) -> str:
    """进进度日志之前：数据目录前缀换成 `<data>`，去掉 URL 的 userinfo / 查询串，再走诊断包同一份规则。

    与诊断包共用无探测依赖的 `diagnostictext`，不反向 import `diagnostics` 扩大解释器依赖环。
    """
    try:
        for prefix in _data_dir_prefixes():
            text = text.replace(prefix, "<data>")
        text = _URL_RE.sub(r"\1\2\3", text)
        text = _PATH_QUERY_RE.sub(r"\1", text)
        text = _ATTACHED_QUERY_RE.sub("", text)
        return diagnostictext.redact_text(text)
    except Exception:  # noqa: BLE001 — 安装继续，但未脱敏正文与异常消息都不能出门
        return "[bootstrap] output omitted: redaction failed\n"


def _excerpt(chunk: object) -> str:
    """先脱敏再截尾，免得切掉 URL / 路径前缀后剩下的凭据认不出来。"""
    if chunk is None:
        return ""
    if isinstance(chunk, bytes):
        text = chunk.decode("utf-8", "replace")
    else:
        text = str(chunk)
    text = _sanitize(text)
    if len(text) <= _EXCERPT_CHARS:
        return text
    return text[-_EXCERPT_CHARS:]


def _rc_kind(rc: int) -> str:
    return "timeout" if rc == _RC_TIMEOUT else f"exit:{rc}"


def _mark(stage: str, kind: str) -> None:
    """分类行放在日志尾巴上：前面的摘录被 8000 字上限截掉时，这一行还在。"""
    line = f"[bootstrap] stage={stage} class={kind}\n"
    if _progress["log"] and not _progress["log"].endswith("\n"):
        line = "\n" + line
    # stage / kind 只来自本模块的分类常量与退出码；脱敏器失效也不能吞掉这条事实。
    _append_safe(line)


def _append(line: str) -> None:
    _append_safe(_sanitize(line))


def _append_safe(line: str) -> None:
    """只收已经脱敏的正文，或本模块生成、不含子进程文字的分类行。"""
    with _attempt_lock:
        _progress["log"] = (_progress["log"] + line)[-8000:]


def _claim_install() -> bool:
    """同步安装、异步排队都先领用。已在运行时连线程都不排，避免它晚到又开一轮。"""
    with _attempt_lock:
        if _progress["state"] == "running":
            return False
        _progress.update(attempt=_progress["attempt"] + 1, state="running", log="", error=None)
        return True


def install(on_event=None) -> dict:
    """建 venv 并装 matplotlib。同一时刻只允许一个安装在跑。

    on_event(dict) 会在状态变化时被调用（app.py 拿它转成 SSE）。
    """
    if not _claim_install():
        return {"ok": False, "error": "安装已在进行中"}
    return _run_install(on_event)


def _run_install(on_event) -> dict:
    try:
        _probe_failure.text = ""
        _emit(on_event)

        # 桌面版该有内置 runtime。走到这里说明它缺了或坏了——那时该做的是重装，
        # 不是现场联网建一个 venv：用户装的是「开箱即用」的安装包，我们不能
        # 因为自己的产物残缺就把下载几十 MB 的活推给他。
        if runtime.ships_bundled_runtime():
            return _fail(runtime.repair_hint(), on_event)

        base = find_base_python()
        if base is None:
            return _fail(
                "这台机器上没找到可用的 Python。请先安装 Python 3.10 以上"
                "（python.org 或 Anaconda），再回来重试。",
                on_event,
            )

        target = venv_python()
        root = target.parent.parent
        _append(f"基础解释器: {base}\n目标环境: {root}\n")
        _emit(on_event)

        if not target.exists():
            # 残留的半个 venv 会让后续 pip 行为诡异，重建前先清干净
            if root.exists():
                shutil.rmtree(root, ignore_errors=True)
            rc, out = _run([base, "-m", "venv", str(root)])
            _append(out)
            if rc != 0 or not target.exists():
                if rc != 0:
                    _mark("venv", _rc_kind(rc))
                return _fail(f"创建虚拟环境失败（{base}）", on_event)
            _emit(on_event)

        _append("\n正在安装 matplotlib（首次需要下载几十 MB）…\n")
        _emit(on_event)
        rc, out = _run(
            [
                str(target),
                "-m",
                "pip",
                "install",
                "--upgrade",
                "--disable-pip-version-check",
                "matplotlib",
            ]
        )
        _append(out)
        if rc != 0:
            _mark("pip", _rc_kind(rc))
            return _fail("安装 matplotlib 失败，日志见下方。", on_event)

        ver = matplotlib_version(str(target))
        if not ver:
            failed = getattr(_probe_failure, "text", "")
            if failed:
                _append(failed)
            _mark("import", "import_failed")
            return _fail("装完仍然 import 不到 matplotlib。", on_event)

        # 安装耗时可能很长。自动选择只能填空，不能改掉用户刚选的解释器（ADR 0018）。
        try:
            recorded = config.set_worker_python(str(target), only_if_unset=True)
        except OSError:
            _mark("settings", "save_failed")
            return _fail(
                "已装好渲染环境，但无法保存选择。请检查配置目录的写入权限和可用空间。", on_event
            )
        from . import pool

        pool.reset_worker_python()

        _append(f"\n✓ 完成，matplotlib {ver}\n")
        if not recorded:
            _append("保留已指定的解释器。\n")
        _finish("done", None, on_event)
        return {"ok": True, "python": str(target), "matplotlib": ver}
    except Exception:
        # 线程里的异常不会回到请求方。保证 GET 和事件都能拿到终态，异常原文可能含路径或凭据。
        _mark("install", "unexpected_error")
        return _fail("安装渲染环境时发生错误，请查看安装日志后重试。", on_event)


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=INSTALL_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            # 往自建的 worker-env 里 pip install 时，pip 缓存放进数据目录（`runtime.owned_env`）；
            # 用基础解释器 `-m venv` 那一步不是我们的环境，原样继承。
            env=runtime.owned_env(cmd[0]) if cmd else None,
            creationflags=runtime.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        # 不记 argv，也不记子进程 env：命令行和继承的环境里都可能有 index 凭据。
        return _RC_TIMEOUT, _excerpt(exc.stdout) + _excerpt(exc.stderr)
    except OSError as exc:
        return 1, f"\n无法执行: {exc}\n"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _fail(msg: str, on_event) -> dict:
    _finish("failed", msg, on_event)
    return {"ok": False, "error": msg}


def _finish(state: str, error: str | None, on_event) -> None:
    with _attempt_lock:
        _progress.update(state=state, error=error)
        # 释放锁后新一轮可以立刻开始。终态通知只能发这一次的快照。
        snapshot = {**_progress, "boot": _BOOT_ID}
    _emit(on_event, snapshot)


def _emit(on_event, snapshot=None) -> None:
    if on_event is not None:
        try:
            on_event(snapshot if snapshot is not None else progress())
        except Exception:
            # 通知通道断了，重连还能用 GET 对账。已经提交的安装不能被通知失败改成失败。
            LOG.warning("渲染环境安装进度通知失败，可重新读取状态")


def install_async(on_event=None) -> bool:
    if not _claim_install():
        return False
    try:
        threading.Thread(
            target=lambda: _run_install(on_event), daemon=True, name="mm-bootstrap"
        ).start()
    except (OSError, RuntimeError):
        _mark("thread", "start_failed")
        _fail("无法启动渲染环境安装任务，请稍后重试。", on_event)
        return False
    return True
