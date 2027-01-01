"""「试」组工具（tier=run）：生产 try_run 经用户单次批准后消费应用准备会话的 run 动作；不另造执行器。

显式 diagnostic（或独立工具上下文没有应用 runner）才复制脚本；它不能作为应用修好的证据。
以下保护描述只属于诊断子进程：在指定环境里起一次性子进程**以与 safe 运行同等的保护**试一下（ADR 0149 §四）。**不是「什么都不改」的承诺**：进程内绊线有盲区（C 层写 / ctypes），所以再叠操作系统沙盒（有就用）。

子进程封装与体检同一纪律（`projectenv._probe_environment`）：`runtime.probe_args`（`-B`，不往用户解释器目录写 .pyc）、
`runtime.probe_env` + `launcher.activate_env`（Conda 环境按激活后的环境起）、`stdin=DEVNULL`、`creationflags=CREATE_NO_WINDOW`、
`encoding="utf-8"`、超时。环境只能用会话给出的环境 id 指认，不接受任意解释器路径。

**fixtools 起的每一个子进程只有一条执行路径 `run_python`**，它都在 **safe 的写入根绊线**（`engine/writetripwire.py`，ADR 0141，worker 的
safe 执行同一个守卫）下跑目标代码：`try_run` 的脚本、`try_import` 的 import（模块的导入副作用）、`inspect_environment` 的探测代码一视同仁。
写入根只有本次专用的缓存子目录（`data_dir()/cache/fix_trials/<会话>-<随机>/`，里面是副本 `work/`、专用 TMPDIR、matplotlib 配置目录）；
读不限。**纵深**：macOS 有 `sandbox-exec`、Linux 有 `bwrap` 就再套一层只许写试跑目录的操作系统沙盒（`_os_sandbox_prefix`），结果带 `os_sandbox: macos-sandbox-exec|bwrap|none`；
沙盒命令找不到 / 探测起不来就退回绊线并标 `none`（Windows 暂无）。网络不动。守卫装不上（解释器 < 3.8 等）就拒绝执行（`trial_unguarded`），不退化成裸跑。临时目录一律建在缓存目录里（不用系统临时目录），
清理走 `_remove_tree` 重试 + `.cleanup_pending` 标记 + `sweep_stale_trials()`。子进程输出只留有上限的尾部，总量超限即结束子进程。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from ..agent_runner.wires import ToolResult
from .base import FixContext, FixTool, err, obj, ok, shadow_note
from .readscope import ReadScope, Resolved

INSPECT_TIMEOUT_S = 40.0
IMPORT_TIMEOUT_S = 40.0
RUN_TIMEOUT_DEFAULT_S = 90.0
RUN_TIMEOUT_MAX_S = 300.0
ERROR_TAIL_LINES = 40
#: try_run 复制项目目录的上限；超了只复制脚本一个文件
COPY_MAX_BYTES = 64 * 1024 * 1024
COPY_MAX_FILES = 5000
_COPY_SKIP = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".hg", ".svn"})

#: 子进程输出：每路只在内存里留尾部这么多字节；两路合计超过 OUTPUT_LIMIT_BYTES 就结束子进程（`output_truncated`）
OUTPUT_TAIL_BYTES = 64 * 1024
OUTPUT_LIMIT_BYTES = 8 * 1024 * 1024
#: 试跑副本的清理：重试次数 / 间隔（Windows 上子进程或扫描器还占着文件）；残留目录超过这个年龄被 `sweep_stale_trials` 清
CLEANUP_ATTEMPTS = 4
CLEANUP_DELAY_S = 0.5
STALE_TRIAL_AGE_S = 3600.0
PENDING_MARKER = ".cleanup_pending"

_MODULE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
RUN_MODES = ("script", "diagnostic")


def valid_dotted_module(name: object) -> bool:
    return isinstance(name, str) and len(name) <= 200 and _MODULE_RE.fullmatch(name) is not None


class _Capture:
    """一路子进程输出：只留尾部 `OUTPUT_TAIL_BYTES` 字节，另外数总字节；两路共用一个总量计数，超限就叫停。"""

    def __init__(self, stream, shared: dict, lock: threading.Lock, on_overflow) -> None:
        self.tail: deque[bytes] = deque()
        self.tail_len = 0
        self.total = 0
        self._stream, self._shared, self._lock, self._on_overflow = (
            stream,
            shared,
            lock,
            on_overflow,
        )
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def _pump(self) -> None:
        try:
            while True:
                chunk = self._stream.read1(65536) if hasattr(self._stream, "read1") else b""
                if not chunk:
                    return
                self.total += len(chunk)
                self.tail.append(chunk)
                self.tail_len += len(chunk)
                while self.tail_len - len(self.tail[0]) >= OUTPUT_TAIL_BYTES:
                    self.tail_len -= len(self.tail.popleft())
                with self._lock:
                    self._shared["bytes"] += len(chunk)
                    over = self._shared["bytes"] > OUTPUT_LIMIT_BYTES
                if over:
                    self._on_overflow()
                    return
        except (OSError, ValueError):
            return

    def text(self) -> str:
        data = b"".join(self.tail)[-OUTPUT_TAIL_BYTES:]
        return data.decode("utf-8", errors="replace")


def _kill_own(proc: subprocess.Popen) -> None:
    """只结束**自己起的**子进程（POSIX 连它的进程组，那是 `start_new_session` 给它单开的）；绝不按名字杀。"""
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


GUARD_EXIT_CODE = 97
_GUARDED_SRC = r"""
import sys
# 守卫装好之前只从解释器自己的标准库导入（Codex #2064 P1）：`-c` 让当前目录（''）排在最前、PYTHONPATH 也在标准库前面，
# 当前目录或 PYTHONPATH 里的 json.py / tempfile.py 会在任何守卫之前执行。先只留标准库位置，守卫与 site 装好后再还原（'' 不还原）
# 守卫装好之前只从解释器自己的默认位置导入（Codex #2064 P1 ×3）：父进程起子进程时把 PYTHONPATH 挪到私有变量里，解释器启动时
# 根本看不到它，所以这里的 sys.path 只有解释器自己算出的位置——不必猜哪些条目来自环境（猜不全：CPython 会把条目展开、规范化）。
# 再去掉 ''（`-c` 的当前目录）与启动目录（试跑目录）下的条目作纵深；PYTHONPATH 等守卫与 site 装好后才按解释器的方式放回
_osmod = __import__("nt" if sys.platform == "win32" else "posix")
_cwd = _osmod.getcwd().rstrip("/\\")
_sep = "\\" if sys.platform == "win32" else "/"
sys.path[:] = [p for p in sys.path if p and not (p.rstrip("/\\") == _cwd or p.startswith(_cwd + _sep))]
del _osmod, _cwd, _sep
import json, os
guard, root, out, target = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
# 先把后面要用的标准库导进来，再装守卫：守卫只管「写」，读不受限
import runpy, traceback, importlib.util, tempfile, re, threading, errno
try:
    spec = importlib.util.spec_from_file_location("_tavotto_trial_guard", guard)
    wt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wt)
    wt.install([root])
    wt.arm(True)
    # 写入绊线只管本解释器；子进程不在它的视野里（writetripwire 头注的盲区）。试跑不许再起进程——
    # subprocess / os.system / exec* / spawn* / posix_spawn / fork 一律拦，记进 blocked_spawns
    _spawns = wt.install_spawn_block()  # 钩子与字体探测豁免的唯一出处在 writetripwire
    # 实验（run_snippet，ADR 0197）多两道：不许联网、不许读凭据位置（与 AI 读取范围的硬拦表同一份清单，父进程给出）。
    # 有操作系统沙盒时它在外层同样拦；没有（Windows）时只有这一层，C 扩展可绕过——如实写在 ADR 里
    _blocked_net, _blocked_reads = [], []
    _strict = os.environ.pop("TAVOTTO_TRIAL_STRICT", None)
    if _strict:
        # 判据的数据与要用的函数全部在装 hook 时以默认参数捕获，hook 自己不读任何全局：被执行的代码改模块属性、改已结束帧的
        # 局部变量都动不到它（Codex #2064 P1）。装好后删掉所有名字；拿到函数对象只剩 gc 一条路，一并拦下
        def _make(deny, names, exempt, fold, realpath, basename, isdir, fsdecode, pathlike, sep, net_log, read_log, tamper, trial_root, getframe, nt_code):
            _NET = ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr")
            _INTROSPECT = ("gc.get_objects", "gc.get_referrers", "gc.get_referents")
            _FUNC_ATTRS = ("__code__", "__defaults__", "__kwdefaults__", "__globals__")
            def _hook(event, args, _deny=deny, _names=names, _exempt=exempt, _fold=fold, _realpath=realpath,
                      _base=basename, _isdir=isdir, _fsdecode=fsdecode,
                      _pathlike=pathlike, _sep=sep, _net=_NET, _intro=_INTROSPECT, _fattrs=_FUNC_ATTRS,
                      _nlog=net_log, _rlog=read_log, _tamper=tamper, _trial=trial_root, _getframe=getframe, _nt=nt_code, _str=str, _bytes=bytes, _isinst=isinstance, _any=any, _type=type):
                if event in _net:
                    _nlog.append(event)
                    raise PermissionError("Tavotto experiment: network access is not allowed")
                if event in _intro:
                    raise PermissionError("Tavotto experiment: inspecting the interpreter's objects is not allowed")
                if event == "object.__setattr__" and args and _type(args[0]).__name__ == "function" and len(args) > 1 and args[1] in _fattrs:
                    # "stdlib" 模式（数据准备）：标准库的 `collections.namedtuple(defaults=…)` 要给它刚造出来的 `__new__` 赋 `__defaults__`，
                    # 所以只放行「执行这次赋值的那一帧的代码对象就是 namedtuple 的」这一种（帧深度 1：0 是本钩子），`__code__` / `__globals__` / `__kwdefaults__` 一律拦（namedtuple 只赋 `__defaults__`）
                    if not (_tamper == "stdlib" and args[1] == "__defaults__" and _getframe(1).f_code is _nt):
                        raise PermissionError("Tavotto experiment: rewriting functions is not allowed")
                if event in ("open", "os.listdir", "os.scandir") and args and _isinst(args[0], (_str, _bytes, _pathlike)):
                    try:
                        raw = _fold(_fsdecode(args[0]))
                        rp = _fold(_realpath(_fsdecode(args[0])))
                    except Exception:
                        return
                    if _any(rp == d or rp.startswith(d.rstrip(_sep) + _sep) for d in _deny):
                        _rlog.append(event)
                        raise PermissionError("Tavotto experiment: this location holds credentials and cannot be read")
                    # 文件夹不许当成文件打开：拿不到目录描述符，也就没法 `dir_fd=` 相对它去读（审计事件里看不到 dir_fd，Codex #2064 P1）
                    # "stdlib" 模式：文件夹位于本次试跑目录之内（`tempfile` 开的是试跑目录里的 tmp）才放行
                    if event == "open" and _isdir(rp) and not (
                        _tamper == "stdlib" and _trial and (rp == _trial or rp.startswith(_trial.rstrip(_sep) + _sep))
                    ):
                        _rlog.append(event)
                        raise PermissionError("Tavotto experiment: opening a folder as a file is not allowed")
                    # 文件名形状（`.env*`、`*.pem`、`id_*`……）与 AI 读取范围同一套规则，只对文件：要的名字与链接指到的名字都看
                    if event == "open":
                        for n in (_base(raw), _base(rp)):
                            if not n.endswith(_exempt) and _any(m(n) for m in _names):
                                _rlog.append(event)
                                raise PermissionError("Tavotto experiment: this file looks like it holds credentials and cannot be read")
            return _hook
        # macOS / Windows 的默认文件系统不分大小写：`~/.SSH/id_rsa` 打开的就是 `~/.ssh/id_rsa`，比较前一律 casefold
        _fold = (lambda p, _n=os.path.normcase: _n(p).casefold()) if sys.platform in ("darwin", "win32") else os.path.normcase
        _spec = json.loads(_strict)
        # 名字模式装 hook 时就编成正则、只留匹配方法：不经 fnmatch 模块的全局缓存，被执行的代码改模块属性也动不到
        import fnmatch as _fnm, re as _re
        sys.addaudithook(_make(
            tuple(_fold(os.path.realpath(p)) for p in _spec["roots"]),
            tuple(_re.compile(_fnm.translate(_fold(p))).match for p in _spec["names"]),
            tuple(_fold(x) for x in _spec["exempt"]),
            _fold, os.path.realpath, os.path.basename, os.path.isdir,
            os.fsdecode, os.PathLike, os.sep, _blocked_net, _blocked_reads,
            _spec.get("tamper", "full"),
            _fold(os.path.realpath(_spec["trial"])) if _spec.get("trial") else "",
            sys._getframe,
            __import__("collections").namedtuple.__code__,
        ))
        del _make, _fold, _spec, _fnm, _re
    del _strict
    # 读白名单（数据准备，ADR 0215）：只放行父进程给的文件与目录根 + 本解释器的前缀 + 系统只读位置；其余 open 记账并拒绝。
    # 与上面实验模式同一纪律：判据数据在装 hook 时以默认参数捕获，hook 不读任何全局。只防 Python 层的 open（C 层 / ctypes 绕得过）
    _read_paths = []
    _ra = os.environ.pop("TAVOTTO_TRIAL_READALLOW", None)
    if _ra:
        def _make_ra(roots, files, nulls, fold, realpath, fsdecode, pathlike, sep, log, paths):
            def _hook(event, args, _roots=roots, _files=files, _nulls=nulls, _fold=fold, _realpath=realpath,
                      _fsdecode=fsdecode, _pathlike=pathlike, _sep=sep, _log=log, _paths=paths,
                      _str=str, _bytes=bytes, _isinst=isinstance, _any=any):
                if event != "open" or not args or not _isinst(args[0], (_str, _bytes, _pathlike)):
                    return
                raw = None
                try:
                    raw = _fsdecode(args[0])
                    if raw in _nulls:
                        return
                    rp = _fold(_realpath(raw))
                except Exception as _e:
                    rp = None
                    raw = "?" if raw is None else raw + " !" + _e.__class__.__name__ + str(getattr(_e, "winerror", ""))
                if rp is not None and (rp in _files or _any(rp == d or rp.startswith(d.rstrip(_sep) + _sep) for d in _roots)):
                    return
                _log.append(event)
                if len(_paths) < 10:
                    _paths.append(rp if rp is not None else raw)
                raise PermissionError("Tavotto data preparation: this location is not readable here")
            return _hook
        _fold2 = (lambda p, _n=os.path.normcase: _n(p).casefold()) if sys.platform in ("darwin", "win32") else os.path.normcase
        _spec2 = json.loads(_ra)
        _roots2 = [_spec2["roots"], [sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix]]
        _pcp = os.environ.get("TAVOTTO_TRIAL_PYCACHEPREFIX")
        _roots2.append([_pcp] if _pcp else [])
        sys.addaudithook(_make_ra(
            tuple(_fold2(os.path.realpath(p)) for lst in _roots2 for p in lst if p),
            frozenset(_fold2(os.path.realpath(p)) for p in _spec2["files"]),
            frozenset([os.devnull, "/dev/null"]),
            _fold2, os.path.realpath, os.fsdecode, os.PathLike, os.sep, _blocked_reads, _read_paths,
        ))
        del _make_ra, _fold2, _spec2, _roots2, _pcp
    del _ra
    _path0 = os.environ.pop("TAVOTTO_TRIAL_PATH0", None)
    # 两个守卫都装好之后才做 site 初始化：site-packages、.pth、sitecustomize / usercustomize 都在守卫之下执行
    import site
    site.main()
    # 用户环境里的 PYTHONPATH：守卫与 site 都装好之后才放回，位置与解释器原本一致（标准库之前），相对条目按启动目录展开
    _pp = os.environ.pop("TAVOTTO_TRIAL_PYTHONPATH", None)
    if _pp:
        _extra = [os.path.abspath(e) for e in _pp.split(os.pathsep) if e]
        sys.path[:] = [e for e in _extra if e not in sys.path] + sys.path
        os.environ["PYTHONPATH"] = _pp  # 被测代码看到的环境与原来一致
    _pc = os.environ.pop("TAVOTTO_TRIAL_PYCACHEPREFIX", None)
    if _pc:
        sys.pycache_prefix = os.path.abspath(_pc)  # 之后的 import 与原来一样从那里读缓存
        os.environ["PYTHONPYCACHEPREFIX"] = _pc
    del _pp, _pc
    # 数据改指（ADR 0106）：项目里记着的规则要在试跑里也生效，否则接上的数据在这里读不到、验证不了。
    # 与 worker 同一份实现（`figcapture.install_input_remap`，纯标准库，按文件加载）；加载不了如实标 unavailable，不静默当没有
    remap = "none"
    _rules, _eng = os.environ.pop("TAVOTTO_TRIAL_INPUT_REMAP", None), os.environ.pop("TAVOTTO_TRIAL_ENGINE_DIR", None)
    if _rules and _eng:
        # worker 装改指时 numpy 早已被 matplotlib 载入，`install_input_remap` 才包得到 `numpy.lib._datasource.DataSource.open`
        # （`np.loadtxt` / `np.genfromtxt` 先查存在性再开文件，只包 Python open 不够）；试跑里脚本才 import numpy，
        # 所以这里先载入它——与 worker 同一前提。没装 numpy 就没有这条通道，照常继续
        try:
            import numpy.lib._datasource
        except BaseException:
            pass
        sys.path.insert(0, _eng)  # figcapture 按 worker 的方式平铺 import 同目录的 axestraversal / patchspec
        try:
            _spec = importlib.util.spec_from_file_location("_tavotto_trial_figcapture", os.path.join(_eng, "figcapture.py"))
            _mod = importlib.util.module_from_spec(_spec)
            sys.modules["_tavotto_trial_figcapture"] = _mod
            _spec.loader.exec_module(_mod)
            try:
                _src = open(target, encoding="utf-8", errors="replace").read()
            except OSError:
                _src = ""
            _mod.install_input_remap(json.loads(_rules), _mod.InputMisses(), os.getcwd(), script_source=_src)
            remap = "applied"
        except BaseException:
            remap = "unavailable"
        finally:
            sys.path.remove(_eng)
            for _n in ("_tavotto_trial_figcapture", "axestraversal", "patchspec"):
                sys.modules.pop(_n, None)
    # 出图检查（候选环境验证，`run_python(render_check=True)`）：与用户代码**同一个进程、同一道守卫**里数「真出了图」——
    # `Figure.savefig`（`plt.savefig` / `PdfPages.savefig` 都经它）成功一次记一张；脚本跑完后对仍开着的图再强制渲染一次（见下）。
    # 守卫（写入绊线 + 不许起进程）从头到尾不撤，所以延迟到渲染时才执行的用户代码（draw_event 回调、自定义 Artist.draw）也在它之下
    _rc = os.environ.pop("TAVOTTO_TRIAL_RENDER_CHECK", None)
    _rend = {"ok": 0, "failed": 0}
    _saved = None
    if _rc:
        try:
            import weakref
            from matplotlib.figure import Figure as _Fig
            _saved, _depth, _orig_savefig = weakref.WeakSet(), [0], _Fig.savefig
            def _savefig(self, *a, **k):
                _depth[0] += 1
                try:
                    r = _orig_savefig(self, *a, **k)
                    if _depth[0] == 1:
                        _rend["ok"] += 1
                        _saved.add(self)
                    return r
                finally:
                    _depth[0] -= 1
            _savefig.__wrapped__ = _orig_savefig
            _Fig.savefig = _savefig
        except BaseException:
            _saved = None  # 没有 matplotlib：一张图也不可能出，rendered_ok 恒为 0
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"guarded": True, "remap": remap}, f)
except BaseException:
    sys.exit(97)
sys.modules.pop("_tavotto_trial_guard", None)
code = 0
sys.argv = [target] + sys.argv[5:]
# 与 `python script.py` 一致：脚本所在目录排最前（`run_path` 跑普通 .py 不会替我们加；'' 已经不在了，Codex #2064 复核 P2）
sys.path.insert(0, os.path.dirname(os.path.abspath(target)))
if _path0:
    # 项目根：守卫装好之后才进去——当前目录换成项目根（相对路径读数据），项目能 import（run_path 再把目标所在目录放到它前面）
    os.chdir(_path0)
    sys.path.insert(0, _path0)
try:
    runpy.run_path(target, run_name="__main__")
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
except BaseException:
    traceback.print_exc()
    code = 1
if _saved is not None and code == 0:
    # 脚本结束时仍开着的图，强制渲染一次（用户代码的 draw_event 回调 / 自定义 Artist.draw 在这里才会执行）。守卫仍开着：
    # 写到副本外 / 起进程照样被拦、记进 blocked_*；渲染抛错记 render_failed，不让进程崩
    try:
        import io
        _plt = sys.modules.get("matplotlib.pyplot")
        for _n in (_plt.get_fignums() if _plt is not None else []):
            try:
                _f = _plt.figure(_n)
                _orig_savefig(_f, io.BytesIO(), format="svg")  # 产品的预览是 SVG；不经包装，不重复计数
                if _f not in _saved:
                    _rend["ok"] += 1
            except BaseException as _exc:
                _rend["failed"] += 1
                print("Tavotto trial: rendering an open figure failed: %s: %s" % (type(_exc).__name__, str(_exc)[:300]), file=sys.stderr)
    except BaseException:
        _rend["failed"] += 1
figs = None
if "matplotlib.pyplot" in sys.modules:
    try:
        figs = len(sys.modules["matplotlib.pyplot"].get_fignums())
    except Exception:
        figs = None
try:
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"guarded": True, "remap": remap, "figures": figs, "blocked_writes": wt.violations(), "blocked_read_paths": _read_paths, "blocked_spawns": _spawns, "blocked_network": len(_blocked_net), "blocked_reads": len(_blocked_reads), "rendered_ok": _rend["ok"] if _saved is not None else 0, "render_failed": _rend["failed"]}, f)
except OSError:
    pass
sys.exit(code)
"""


def _guard_path() -> str:
    """worker 的 safe 执行用的写入根绊线（`engine/writetripwire.py`，纯标准库）的文件路径；子进程按文件加载它。"""
    from .. import writetripwire

    return str(Path(writetripwire.__file__).resolve())


def run_python(
    python: str,
    *,
    timeout: float,
    code: str | None = None,
    script: str | None = None,
    argv: tuple[str, ...] = (),
    session_id: str = "fixtool",
    trial_dir: Path | None = None,
    extra_env: dict | None = None,
    input_remap: list | None = None,
    strict_deny: list[str] | None = None,
    cwd: str | None = None,
    read_allow: dict | None = None,
    tamper: str = "full",
    render_check: bool = False,
    cancel: threading.Event | None = None,
) -> dict:
    """fixtools 唯一的起 Python 子进程的入口：目标（`code` 源码，或 `trial_dir/work` 里的 `script`）一律在写入根绊线下执行。

    写入根 = 本次专用目录 `trial_dir`（调用方给，如 `try_run` 把副本放在里面并自己清理；不给就在缓存目录里新建、结束时清理，
    清不掉如实回 `cleanup_pending`）。回 `{"status": ok|timeout|cancelled|spawn_failed|env_unavailable|trial_unguarded|scratch_failed,
    returncode, stdout, stderr, output_truncated, figures, blocked_writes, cleanup_pending}`，不抛。stdout / stderr 只是**尾部**
    （各 `OUTPUT_TAIL_BYTES`）；总输出超 `OUTPUT_LIMIT_BYTES` 即结束子进程。"""
    empty = {
        "os_sandbox": "none",
        "returncode": None,
        "stdout": "",
        "stderr": "",
        "output_truncated": False,
        "figures": None,
        "blocked_writes": [],
        "cleanup_pending": False,
    }
    own = trial_dir is None
    if own:
        try:
            sweep_stale_trials()
            trial_dir = _make_trial_dir(session_id)
        except OSError:
            return {"status": "scratch_failed", **empty}
    assert trial_dir is not None
    if input_remap:
        from .. import figcapture

        extra_env = {
            **(extra_env or {}),
            "TAVOTTO_TRIAL_INPUT_REMAP": json.dumps(input_remap),
            "TAVOTTO_TRIAL_ENGINE_DIR": str(Path(figcapture.__file__).resolve().parent),
        }
    if tamper not in ("full", "stdlib"):
        raise ValueError(f"tamper must be 'full' or 'stdlib', got {tamper!r}")
    if strict_deny is not None:
        # 实验模式（ADR 0197）：断网 + 凭据位置不可读（进程内守卫与操作系统沙盒两层同一份清单）+ 凭据形状的文件名不可读（只在进程内，与 read_file 同一套名字规则）
        from .readscope import _NAME_EXEMPT_SUFFIX, DENY_NAME_PATTERNS

        strict = {
            "roots": list(strict_deny),
            "names": list(DENY_NAME_PATTERNS),
            "exempt": list(_NAME_EXEMPT_SUFFIX),
            # 防篡改三条（禁看解释器对象、禁改函数属性、禁把文件夹当文件开）：`full` = 实验的现状；`stdlib`（数据准备）只收窄后两条——
            # 函数的 `__defaults__` / `__kwdefaults__` 只在 `collections.namedtuple` 的帧里可赋，文件夹只在本次试跑目录内可开；gc 照拦。没有「全关」。
            "tamper": tamper,
            "trial": str(trial_dir) if tamper == "stdlib" else "",
        }
        extra_env = {**(extra_env or {}), "TAVOTTO_TRIAL_STRICT": json.dumps(strict)}
    if cwd is not None:
        extra_env = {**(extra_env or {}), "TAVOTTO_TRIAL_PATH0": cwd}
    if render_check:
        # 出图检查（候选环境验证）：结果多 `rendered_ok` / `render_failed`；`figures` 的含义不变
        extra_env = {**(extra_env or {}), "TAVOTTO_TRIAL_RENDER_CHECK": "1"}
    if read_allow is not None:
        # 读白名单（见守卫前导）：`{"roots": [...], "files": [...]}`；试跑目录自己总在白名单里
        extra_env = {
            **(extra_env or {}),
            "TAVOTTO_TRIAL_READALLOW": json.dumps(
                {
                    "roots": [*map(str, read_allow.get("roots", ())), str(trial_dir)],
                    "files": [*map(str, read_allow.get("files", ()))],
                }
            ),
        }
    try:
        res = _run_guarded(
            python, trial_dir, timeout, code, script, argv, extra_env, empty,
            strict_deny=strict_deny, cwd=cwd, cancel=cancel,
        )  # fmt: skip
    finally:
        pending = not _remove_tree(trial_dir) if own else False
    if own:
        res["cleanup_pending"] = pending
    return res


# --------------------------------------------------------------------------- 操作系统沙盒（纵深）
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_PROBE_CACHE: dict[tuple, bool] = {}


def _find_tool(kind: str) -> str | None:
    """沙盒命令的路径；没有回 None（测试里 monkeypatch 它模拟「找不到」）。"""
    if kind == "macos-sandbox-exec":
        return SANDBOX_EXEC if sys.platform == "darwin" and os.path.exists(SANDBOX_EXEC) else None
    if kind == "bwrap":
        return shutil.which("bwrap") if sys.platform.startswith("linux") else None
    return None


def _sbpl_quote(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def macos_profile(trial_dir: str, deny: list[str] | None = None, writable=()) -> str:
    """只许写本次试跑目录（含专用 TMPDIR / mpl 配置 / 副本，均在其下）与 /dev/null、/dev/tty；其余写一律拒绝。
    `deny` 为 None（试跑 / 探 import）时读、网络不动；给了清单（实验，ADR 0197）再断网并拒读清单里的位置。
    `writable`：另外放行的目录，只给被起的软件自己的状态目录用，不给用户文件。"""
    real = os.path.realpath(trial_dir)  # /var → /private/var
    more = "".join(f" (subpath {_sbpl_quote(os.path.realpath(p))})" for p in writable)
    profile = (
        "(version 1)(allow default)(deny file-write*)"
        f"(allow file-write* (subpath {_sbpl_quote(real)}) "
        f'(literal "/dev/null") (literal "/dev/tty"){more})'
    )
    if deny is not None:
        profile += "(deny network*)"
        for p in deny:
            profile += f"(deny file-read* (subpath {_sbpl_quote(os.path.realpath(p))}))"
    return profile


def _sandbox_args(kind: str, tool: str, trial_dir: str, deny: list[str] | None = None) -> list[str]:
    real = os.path.realpath(trial_dir)
    if kind == "macos-sandbox-exec":
        return [tool, "-p", macos_profile(trial_dir, deny)]
    if deny is not None:
        # 实验（ADR 0197）：另开空网络命名空间；凭据目录盖一层空 tmpfs、凭据文件盖 /dev/null（看得见名字、读不到内容）
        hide: list[str] = []
        for p in deny:
            rp = os.path.realpath(p)
            if os.path.isdir(rp):
                hide += ["--tmpfs", rp]
            elif os.path.isfile(rp):
                hide += ["--ro-bind", "/dev/null", rp]
        return [
            tool,
            "--ro-bind", "/", "/",
            "--dev", "/dev",
            "--proc", "/proc",
            "--tmpfs", "/tmp",
            "--bind", real, real,
            *hide,
            "--unshare-net",
            "--die-with-parent",
        ]  # fmt: skip
    # bwrap：整盘只读，/tmp 换成空 tmpfs，仅试跑目录可写；不动网络命名空间
    return [
        tool,
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        "--bind", real, real,
        "--die-with-parent",
    ]  # fmt: skip


def probe_command() -> list[str]:
    """沙盒探测时放进沙盒里跑的那条命令（`cmdsandbox._probe` 与本模块 `_probe` 共用，探测只有这一份）。

    源码模式：`sys.executable -c pass`——沙盒里能跑 Python 才算起得来。
    冻结包（PyInstaller）里 `sys.executable` 是 Tavotto 本体而不是 Python，`-c pass` 会被它的参数解析
    拒掉（rc=2），探测在每台桌面版上必败，AI 修复的 `run_command` 永远 `sandbox_unavailable`、试跑退成无 OS 沙盒。
    所以冻结态改探「内置/受管 Python」（`runtime.bundled_python()`，仍证明沙盒里能跑 Python）；内置 runtime
    不在（尚未下载）时退到系统固定程序 `/usr/bin/true`——只证明沙盒本身起得来，这是取舍：比把整个沙盒判死强。
    """
    from .. import runtime

    if not runtime.is_frozen():
        return [sys.executable, "-c", "pass"]
    py = runtime.bundled_python()
    if py:
        return [py, *runtime.probe_args(bundled=True), "-c", "pass"]
    for fixed in ("/usr/bin/true", "/bin/true"):
        if os.path.exists(fixed):
            return [fixed]
    return [sys.executable, "-c", "pass"]  # 找不到任何固定程序：保持旧行为，探测失败即不可用


def _probe(kind: str, tool: str, strict: bool = False) -> bool:
    """这台机器上沙盒真能起（嵌套在别的沙盒里、用户命名空间被禁都会失败）。同一个工具、同一种口径只探一次——
    实验口径（断网，`--unshare-net` 在禁了网络命名空间的机器上会失败）单独探。"""
    key = (kind, tool, strict)
    if key not in _PROBE_CACHE:
        # 探测目录也放 Tavotto 缓存、走同一套有重试 + 标记 + 清扫的清理（不在系统临时目录里留 tavotto-sbx-probe-*）
        try:
            probe_dir = str(_make_trial_dir("sbx-probe"))
        except OSError:
            _PROBE_CACHE[key] = False
            return False
        try:
            args = _sandbox_args(kind, tool, probe_dir, *([[]] if strict else []))
            r = subprocess.run(  # noqa: S603 - 固定的系统沙盒命令
                [*args, *probe_command()],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=20,
                check=False,
            )
            _PROBE_CACHE[key] = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _PROBE_CACHE[key] = False
        finally:
            _remove_tree(Path(probe_dir))  # 失败会留 .cleanup_pending，由 sweep_stale_trials 收
    return _PROBE_CACHE[key]


def _os_sandbox_prefix(trial_dir: Path, deny: list[str] | None = None) -> tuple[str, list[str]]:
    """(名字, 命令前缀)。没有可用沙盒 → ("none", [])，调用方退回进程内绊线。"""
    for kind in ("macos-sandbox-exec", "bwrap"):
        tool = _find_tool(kind)
        if tool and _probe(kind, tool, strict=deny is not None):
            return kind, _sandbox_args(
                kind, tool, str(trial_dir), *([deny] if deny is not None else [])
            )
    return "none", []


def _run_guarded(
    python,
    trial_dir,
    timeout,
    code,
    script,
    argv,
    extra_env,
    empty,
    *,
    strict_deny=None,
    cwd=None,
    cancel=None,
) -> dict:
    from .. import launcher, runtime

    out_file = str(trial_dir / "out" / "result.json")
    target = script
    if code is not None:
        src = trial_dir / "out" / "target.py"
        try:
            src.write_text(code, encoding="utf-8")
        except OSError:
            return {"status": "scratch_failed", **empty}
        target = str(src)
    if target is None:
        return {"status": "spawn_failed", **empty}
    tmp = str(trial_dir / "tmp")
    work = str(trial_dir / "work")
    # 激活只许命中缓存：冷缓存的捕获会跑 `conda run` 与环境的 activate.d 脚本，那发生在沙盒 / 守卫之外。
    # 没缓存就不激活、照常跑，并在结果里如实说明（正常运行过一次的环境通常已有缓存）
    activation = "cached"
    try:
        with launcher.no_capture():
            env = launcher.activate_env(python, runtime.probe_env(python), timeout=timeout)
    except launcher.CaptureDeferred:
        env, activation = runtime.probe_env(python), "skipped"
    except launcher.LauncherUnavailable:
        return {"status": "env_unavailable", **empty}
    env = dict(os.environ if env is None else env)
    _seed_font_cache(trial_dir / "mpl", env.get("MPLCONFIGDIR"))
    env.update(MPLBACKEND="Agg", TMPDIR=tmp, TEMP=tmp, TMP=tmp, MPLCONFIGDIR=str(trial_dir / "mpl"))
    # PYTHONPATH 不让解释器在启动时看到：守卫前导装好守卫之后才把它放回（Codex #2064 P1：启动阶段的执行窗口）
    pythonpath = env.pop("PYTHONPATH", None)
    if pythonpath:
        env["TAVOTTO_TRIAL_PYTHONPATH"] = pythonpath
    # 字节码缓存前缀同理：启动时从那里读 .pyc 也是守卫之前执行的代码（Codex #2064 P1）；守卫装好后前导再放回
    pycache = env.pop("PYTHONPYCACHEPREFIX", None)
    if pycache:
        env["TAVOTTO_TRIAL_PYCACHEPREFIX"] = pycache
    if extra_env:
        env.update(extra_env)
    sandbox, sandbox_prefix = _os_sandbox_prefix(trial_dir, strict_deny)
    try:
        proc = subprocess.Popen(
            [
                *sandbox_prefix,
                python,
                *runtime.probe_args(),
                "-S",  # 先不做 site 初始化：sitecustomize / usercustomize / .pth 要等守卫装好后才跑（见 _GUARDED_SRC）
                "-c",
                _GUARDED_SRC,
                _guard_path(),
                str(trial_dir),
                out_file,
                target,
                *argv,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=work,  # 一律从试跑目录起；实验要的项目根由守卫前导在守卫装好后才切过去（Codex #2064 P1）
            env=env,
            creationflags=runtime.CREATE_NO_WINDOW,
            start_new_session=(os.name != "nt"),
        )
    except (OSError, subprocess.SubprocessError):
        return {"status": "spawn_failed", **empty}
    overflow = threading.Event()

    def stop() -> None:
        overflow.set()
        _kill_own(proc)

    shared = {"bytes": 0}
    lock = threading.Lock()
    out = _Capture(proc.stdout, shared, lock, stop)
    err_ = _Capture(proc.stderr, shared, lock, stop)
    timed_out = False
    cancelled = False
    try:
        if cancel is None:
            proc.wait(timeout=timeout)
        else:
            # 可取消的等待：每 ≤ 0.1 s 看一眼 Event（不是忙等：`wait` 自己阻塞）；取消与超时走**同一条**收场路径（下面的 except）
            deadline = time.monotonic() + timeout
            while True:
                if cancel.is_set():
                    cancelled = True
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                try:
                    proc.wait(timeout=min(0.1, left))
                    break
                except subprocess.TimeoutExpired:
                    continue
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_own(proc)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    for cap in (out, err_):
        cap.thread.join(timeout=5)
    for pipe in (proc.stdout, proc.stderr):
        try:
            pipe.close()
        except OSError:
            pass
    if timed_out and not overflow.is_set():
        return {"status": "cancelled" if cancelled else "timeout", **empty}
    info: dict = {}
    try:
        with open(out_file, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        pass
    # 握手文件（守卫装好后才写）是唯一判据：脚本自己 sys.exit(97) 不等于守卫没装上
    if not info.get("guarded"):
        return {"status": "trial_unguarded", **empty}  # 守卫没装上：不报成一次正常执行
    return {
        "status": "ok",
        "os_sandbox": sandbox,
        "activation": activation,
        "returncode": proc.returncode,
        "stdout": out.text(),
        "stderr": err_.text(),
        "output_truncated": overflow.is_set(),
        "output_bytes": out.total + err_.total,
        "figures": info.get("figures"),
        "input_remap": info.get("remap") or "none",
        "blocked_writes": info.get("blocked_writes") or [],
        "blocked_spawns": info.get("blocked_spawns") or [],
        "blocked_network": int(info.get("blocked_network") or 0),
        "blocked_reads": int(info.get("blocked_reads") or 0),
        "blocked_read_paths": list(info.get("blocked_read_paths") or []),
        "rendered_ok": int(info.get("rendered_ok") or 0),
        "render_failed": int(info.get("render_failed") or 0),
        "cleanup_pending": False,
    }


_SPAWN_NOTE = (
    "\nblocked_spawns: {n} attempt(s) to start another process were blocked ({events}); trial runs may not "
    "start processes because their writes could not be guarded"
)


def guard_note(res: dict, *, sandbox: bool = True) -> str:
    """给 `run_python` 结果的守卫相关附注：被拦的越界写、清不掉的残留。"""
    note = ""
    blocked = res.get("blocked_writes") or []
    if blocked:
        shown = ", ".join(f"{b.get('event')} {b.get('path')}" for b in blocked[:8])
        note += (
            f"\nblocked_writes: {len(blocked)} attempt(s) to write outside the scratch folder were "
            f"blocked and nothing was written there ({shown})"
        )
    spawns = res.get("blocked_spawns") or []
    if spawns:
        note += _SPAWN_NOTE.format(n=len(spawns), events=", ".join(sorted(set(spawns))))
    if res.get("cleanup_pending"):
        note += (
            "\ncleanup_pending: the scratch folder could not be fully deleted; it is kept in Tavotto's cache "
            "folder and will be removed later."
        )
    return note + (sandbox_note(res) if sandbox else "")


def sandbox_note(res: dict) -> str:
    """每次真正跑过用户代码的结果都带这一句，让模型知道有没有操作系统层的保护。"""
    if res.get("status") != "ok":
        return ""
    note = f"\nos_sandbox: {res.get('os_sandbox') or 'none'}"
    if res.get("activation") == "skipped":
        note += (
            "\nactivation: skipped — this Conda environment's activation was not cached yet, so its activate "
            "scripts were not run (they would run outside the guard); results may differ from a normal run"
        )
    return note


def _tail(text: str, n: int = ERROR_TAIL_LINES) -> str:
    return "\n".join(text.strip().splitlines()[-n:])


# --------------------------------------------------------------------------- try_import
_IMPORT_SRC = (
    "import importlib, sys\n"
    "m = importlib.import_module(sys.argv[1])\n"
    "print('version=' + str(getattr(m, '__version__', '')))\n"
)


_VERSION_SRC = "import sys\nfrom importlib import metadata\nprint('version=' + metadata.version(sys.argv[1]))\n"


def _installed_version(ctx: FixContext, python: str, dist: str) -> str:
    """环境里这个发行包现在的版本；查不到回空串（提示改用占位说法）。"""
    try:
        res = run_python(
            python,
            code=_VERSION_SRC,
            argv=(dist,),
            timeout=IMPORT_TIMEOUT_S,
            session_id=ctx.session_id,
        )
    except Exception:  # noqa: BLE001 — 查版本只是锦上添花
        return ""
    if res.get("status") != "ok" or res.get("returncode") != 0:
        return ""
    version = str(res.get("stdout") or "").strip().removeprefix("version=")
    return version if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+!_-]*", version) else ""


def pin_older_note(
    ctx: FixContext, args: dict, python: str, text: str, module: str | None = None
) -> tuple[str, str]:
    """本会话 install_packages 刚装 / 升过的包导入失败（不是缺包）：(提示 id, 附在结果后的提示)；不是这个形状回 ("", "")。"""
    from . import hints
    from .runreport import tool_available

    installed = ctx.installed_here.get(str(args.get("env")))
    if not installed:
        return "", ""
    dist = hints.failing_installed_package(text, installed, module)
    if dist is None:
        return "", ""
    got = hints.pin_older_hint(dist, _installed_version(ctx, python, dist), tool_available(ctx))
    return (got[0], "\n\nhint: " + got[1]) if got else ("", "")


def try_import(ctx: FixContext, args: dict) -> ToolResult:
    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    module = args.get("module")
    if not valid_dotted_module(module):
        return err(
            "bad_module", "`module` must be a dotted Python identifier such as `scipy.optimize`."
        )
    res = run_python(
        python,
        code=_IMPORT_SRC,
        argv=(module,),
        timeout=IMPORT_TIMEOUT_S,
        session_id=ctx.session_id,
    )
    note = guard_note(res)
    if res["status"] != "ok":
        return err(res["status"], f"The import test did not finish ({res['status']}).{note}")
    if res["returncode"] == 0:
        version = res["stdout"].strip().removeprefix("version=")
        return ok(
            f"import {module}: OK" + (f" (version {version})" if version else "") + note,
            "import ok",
        )
    return ok(
        f"import {module}: FAILED (exit {res['returncode']})\n{_tail(res['stderr'])}{note}"
        + shadow_note(ctx, res["stderr"], project_on_path=False)
        + pin_older_note(ctx, args, python, res["stderr"], module)[1],
        "import failed",
    )


# --------------------------------------------------------------------------- 试运行记录（ADR 0197 第 1 层）
ATTEMPTS_SHOWN = 8
#: 应用试运行根本没跑的结局（没批准 / 取消 / 环境没选中 / 起不来）：不算一次尝试
NOT_RUN_CODES = frozenset(
    {
        "needs_approval",
        "cancelled",
        "environment_not_selected",
        "application_not_runnable",
        "application_run_not_claimed",
        "preparation_plan_stale",  # 批准卡停留期间脚本 / 环境变了：认领时就拒了，脚本没跑（Codex #2079）
    }
)


def _never_ran(code: object, report: dict) -> bool:
    """这次应用试运行根本没执行脚本：没跑的结局码，或准备阶段明确写着 `executed: false`（如 Conda 起不来，Codex #2079）。"""
    if str(code or "") in NOT_RUN_CODES:
        return True
    result = report.get("result") if isinstance(report, dict) else None
    error = result.get("error") if isinstance(result, dict) else None
    return isinstance(error, dict) and error.get("executed") is False


def _current_shape(ctx: FixContext) -> str:
    """这次试运行之前的失败形状。改动会把报告重置成「还没跑」：那时读不到形状，就用上一次试运行之后的形状，
    还没试过就用会话开始时的（`ctx.first_shape`）。"""
    from . import hints

    try:
        shape = hints.shape_of_report(ctx.report() if ctx.report is not None else None)
    except Exception:  # noqa: BLE001 — 报告读不到就退到下面
        shape = ""
    if shape:
        return shape
    if ctx.attempts:
        last = str(ctx.attempts[-1].get("after") or "")
        return "" if last == "ok" else last
    return ctx.first_shape


def _after_shape(report: dict) -> str:
    from . import hints

    phase = report.get("phase") if isinstance(report, dict) else None
    return hints.shape_of_report(report) or ("ok" if phase == "completed" else str(phase or ""))


def _record_attempt(ctx: FixContext, before: str, after: str, report: dict) -> str:
    """记一条试运行（只有形状码、提示 id、这之前真做过的改动的工具名），审计同一条；返回给模型看的记录表。"""
    from .runreport import hint_of

    hint = hint_of(report, ctx) if after != "ok" else None
    entry = {
        "n": len(ctx.attempts) + 1,
        "before": before,
        "after": after,
        "hint": hint[1] if hint else "",
        "changes": list(ctx.changes_since_try),
    }
    ctx.attempts.append(entry)
    ctx.changes_since_try = []
    ctx.call_meta["attempt"] = entry
    lines = []
    for a in ctx.attempts[-ATTEMPTS_SHOWN:]:
        did = ", ".join(a["changes"]) or "no change"
        moved = (
            "same failure"
            if a["before"] == a["after"]
            else f"{a['before'] or '?'} -> {a['after'] or '?'}"
        )
        lines.append(f"{a['n']}. after {did}: {moved}")
    repeated = len(ctx.attempts) >= 2 and all(
        a["after"] == after and a["after"] != "ok" for a in ctx.attempts[-2:]
    )
    tail = (
        "\nThe same failure came back twice in a row: do not repeat that approach; take the hint or try another cause."
        if repeated
        else ""
    )
    return "\n\nattempts so far:\n" + "\n".join(lines) + tail


# --------------------------------------------------------------------------- run_snippet（ADR 0197）
SNIPPET_TIMEOUT_DEFAULT_S = 20.0
SNIPPET_TIMEOUT_MAX_S = 30.0
SNIPPET_MAX_CHARS = 20_000
SNIPPET_OUTPUT_CHARS = 6_000


def _clip(text: str, limit: int = SNIPPET_OUTPUT_CHARS) -> str:
    text = text or ""
    return text if len(text) <= limit else "…(earlier output cut)\n" + text[-limit:]


def run_snippet(ctx: FixContext, args: dict) -> ToolResult:
    """在一个环境里跑一小段模型写的 Python，几秒拿结果——AI 的「试错」（ADR 0197）。不改任何东西、不弹卡（维护者 11-19 裁决）：
    与试跑同一个受保护的子进程（写入绊线 + 禁起进程 + 有就套操作系统沙盒），另加断网、凭据位置与凭据形状的文件不可读、更短的时限；
    当前目录是项目根、项目根在 `sys.path` 上，所以能读项目里的数据、能 import 项目自己的模块，但一个文件都写不进项目。"""
    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    code = args.get("code")
    if not isinstance(code, str) or not code.strip() or "\x00" in code:
        return err("bad_arguments", "`code` must be non-empty Python source text.")
    if len(code) > SNIPPET_MAX_CHARS:
        return err(
            "snippet_too_large",
            f"Keep experiments short (at most {SNIPPET_MAX_CHARS} characters); write a launcher for real fixes.",
        )
    try:
        compile(code, "<experiment>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        return err("snippet_syntax_error", f"The experiment does not parse: {exc}")
    try:
        timeout = float(args.get("timeout_s") or SNIPPET_TIMEOUT_DEFAULT_S)
    except (TypeError, ValueError):
        timeout = SNIPPET_TIMEOUT_DEFAULT_S
    timeout = max(1.0, min(timeout, SNIPPET_TIMEOUT_MAX_S))
    root = os.fspath(ctx.project_root)
    res = run_python(
        python,
        code=code,
        timeout=timeout,
        session_id=ctx.session_id,
        strict_deny=ctx.scope.deny_roots(),
        cwd=root,
    )
    note = guard_note(res)
    if res.get("blocked_network"):
        note += "\nblocked_network: experiments cannot use the network"
    if res.get("blocked_reads"):
        note += "\nblocked_reads: credential locations and credential-like files cannot be read"
    if res["status"] == "timeout":
        return err("timeout", f"The experiment did not finish within {timeout:g} s.{note}")
    if res["status"] != "ok":
        return err(res["status"], f"The experiment did not run ({res['status']}).{note}")
    body = f"exit {res['returncode']}"
    if res.get("stdout"):
        body += "\n--- stdout ---\n" + _clip(res["stdout"])
    if res.get("stderr"):
        body += "\n--- stderr ---\n" + _clip(res["stderr"])
    return ok(body + note, "experiment ok" if res["returncode"] == 0 else "experiment failed")


# --------------------------------------------------------------------------- try_run
def _copy_project(
    src_dir: Path,
    script: Path,
    dest: Path,
    scope: ReadScope | None = None,
    skipped: dict[str, list[str]] | None = None,
    reads: list[Resolved] | None = None,
) -> tuple[str, bool]:
    """把脚本所在目录复制到 `dest`（有上限，超了只复制脚本）。回 (脚本在 dest 里的相对名, 是否整目录复制)。

    **文件符号链接**：目标经 `scope.check` 可读（不在拦截区、在允许范围内）就复制目标内容到副本里的同名位置（`copy2` 跟随链接），
    脚本读 `data.csv -> ../shared/data.csv` 照样读得到；目标不可读 / 在拦截区 / 悬空 / 没给 `scope` → 不复制。
    **目录符号链接**不跟随。两类没复制的都记进 `skipped["files"]` / `skipped["dirs"]`（相对名），由调用方写进结果的 `copy_incomplete`。
    **只复制普通文件**（#1361）：FIFO / socket / 设备文件（含指向它们的链接）一律跳过、记进 `skipped["special"]`——
    `shutil.copy2` 打开 FIFO 会一直阻塞，而复制发生在有超时的子进程之前，`try_run` 会无限挂起。
    `reads`：实际把内容复制进副本的**链接目标**（`ReadScope.check` 结果），调用方逐个 `ctx.note_read`（项目外的读取清单，#1361）。"""
    skipped = skipped if skipped is not None else {}
    skipped.setdefault("files", [])
    skipped.setdefault("dirs", [])
    skipped.setdefault("special", [])
    link_reads: dict[Path, Resolved] = {}
    total = files = seen = 0
    plan: list[tuple[Path, Path]] = []  # (读哪里, 副本里的相对位置)
    linked: set[Path] = set()
    stack = [src_dir]
    too_big = False
    # 惰性 scandir：边读边数（含目录条目），一过上限立刻停——不让 os.walk 先把超大目录整个读进内存
    while stack and not too_big:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    seen += 1
                    if seen > COPY_MAX_FILES * 4:
                        too_big = True
                        break
                    junction = False
                    if os.name == "nt":
                        try:
                            junction = (
                                e.stat(follow_symlinks=False).st_reparse_tag
                                == stat.IO_REPARSE_TAG_MOUNT_POINT
                            )
                        except OSError:
                            # 读不到重解析标记：记成没复制，不让副本悄悄缺文件还报完整
                            skipped["files"].append(str(Path(e.path).relative_to(src_dir)))
                            continue
                    if e.is_symlink() or junction:
                        rel = Path(e.path).relative_to(src_dir)
                        if os.path.isdir(e.path):
                            skipped["dirs"].append(str(rel))
                            continue
                        r = scope.check(e.path) if scope is not None else None
                        if r is None or not r.ok:
                            skipped["files"].append(str(rel))
                            continue
                        if not os.path.isfile(r.real):
                            # 目标存在却不是普通文件（FIFO / socket / 设备）：单独记，不打开它
                            bucket = "special" if os.path.lexists(r.real) else "files"
                            skipped[bucket].append(str(rel))
                            continue
                        try:
                            total += os.stat(r.real).st_size
                        except OSError:
                            skipped["files"].append(str(rel))
                            continue
                        files += 1
                        plan.append((Path(r.real), rel))
                        linked.add(rel)
                        link_reads[rel] = r
                        if total > COPY_MAX_BYTES or files > COPY_MAX_FILES:
                            too_big = True
                            break
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in _COPY_SKIP:
                            stack.append(Path(e.path))
                        continue
                    if not e.is_file(follow_symlinks=False):
                        skipped["special"].append(str(Path(e.path).relative_to(src_dir)))
                        continue
                    try:
                        total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    files += 1
                    plan.append((Path(e.path), Path(e.path).relative_to(src_dir)))
                    if total > COPY_MAX_BYTES or files > COPY_MAX_FILES:
                        too_big = True
                        break
        except OSError:
            continue
    if too_big:
        dest.mkdir(parents=True, exist_ok=True)
        # 目标是缓存里的试跑副本，不是用户脚本（用户脚本只经 scriptlock.write_script 写；test_script_lock 按目标名字判）
        copy_target = dest / script.name
        shutil.copy2(script, copy_target)
        return script.name, False
    for p, rel in plan:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            # 枚举到复制之间文件可能被换成 FIFO：打开前再核一次是普通文件（lstat 不会阻塞）
            if not stat.S_ISREG(os.stat(p).st_mode):
                skipped["special"].append(str(rel))
                continue
            shutil.copy2(p, target)
        except OSError:
            if rel not in linked:
                raise
            skipped["files"].append(str(rel))  # 链接目标读不了（刚被删 / 权限）：不让整次复制失败
            target.unlink(missing_ok=True)
        else:
            if reads is not None and rel in link_reads:
                reads.append(link_reads[rel])
    return str(script.relative_to(src_dir)), True


def _copy_incomplete_note(skipped: dict[str, list[str]]) -> str:
    """副本里缺了哪些符号链接（只写项目内的相对名，不写目标路径）；全复制了就是空串。"""
    note = ""
    files, dirs = skipped.get("files") or [], skipped.get("dirs") or []
    special = skipped.get("special") or []
    if files:
        note += (
            f"\ncopy_incomplete: {len(files)} linked file(s) were not copied ({', '.join(files[:8])}"
            f"{', ...' if len(files) > 8 else ''}); their targets are unreadable, blocked or missing, "
            "so a script that reads them may fail here for that reason"
        )
    if dirs:
        note += (
            f"\ncopy_incomplete: {len(dirs)} linked folder(s) were not copied ({', '.join(dirs[:8])}"
            f"{', ...' if len(dirs) > 8 else ''}); folder links are never followed"
        )
    if special:
        note += (
            f"\ncopy_incomplete: {len(special)} special file(s) (named pipe, socket or device) were not copied "
            f"({', '.join(special[:8])}{', ...' if len(special) > 8 else ''}); only regular files are copied, "
            "so a script that reads them may fail here for that reason"
        )
    return note


def trial_root() -> Path:
    """试跑副本的家：Tavotto 自己的缓存目录，不放系统临时目录（清不掉的残留要找得到、扫得到）。"""
    from ..config import data_dir

    return data_dir() / "cache" / "fix_trials"


def _rmtree_once(path: Path) -> None:
    """删一棵树，尽量多删；有任何一处删不掉就在最后抛 OSError。"""
    first: list[BaseException] = []

    def on_err(func, p, exc):  # noqa: ANN001
        e = exc if isinstance(exc, BaseException) else exc[1]
        try:  # Windows 只读文件：改成可写再试一次
            os.chmod(p, 0o700)
            func(p)
            return
        except OSError:
            pass
        first.append(e)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=on_err)
    else:
        shutil.rmtree(path, onerror=lambda f, p, ei: on_err(f, p, ei[1]))
    if first:
        raise OSError(f"could not remove {path}") from first[0]


def _remove_tree(path: Path, *, attempts: int | None = None) -> bool:
    """有限次重试地删；成功（含本来就不在）回 True。仍失败：在目录里留 `.cleanup_pending` 标记，回 False。"""
    n = CLEANUP_ATTEMPTS if attempts is None else attempts
    for i in range(max(1, n)):
        try:
            _rmtree_once(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if i + 1 < n:
                time.sleep(CLEANUP_DELAY_S)
    try:
        (path / PENDING_MARKER).write_text("cleanup pending\n", encoding="utf-8")
    except OSError:
        pass
    return not path.exists()


def sweep_stale_trials(
    *, max_age_s: float | None = None, now: float | None = None, root: Path | None = None
) -> int:
    """清残留的试跑副本：有 `.cleanup_pending` 标记的，或超过 `STALE_TRIAL_AGE_S` 没动过的。回清掉的个数。

    挂点：`try_run` 每次开头调一次（fixtools 首次使用时就扫）。在途的试跑目录既没标记又很新，不会被误删。"""
    age = STALE_TRIAL_AGE_S if max_age_s is None else max_age_s
    now = time.time() if now is None else now
    root = root if root is not None else trial_root()
    removed = 0
    try:
        entries = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return 0
    for d in entries:
        try:
            stale = (d / PENDING_MARKER).exists() or now - d.stat().st_mtime > age
        except OSError:
            continue
        if stale and _remove_tree(d, attempts=1):
            removed += 1
    return removed


#: 单个字体缓存文件的复制上限：正常的 `fontlist-v*.json` 几百 KiB，超出的不是它、不复制
_FONT_CACHE_MAX_BYTES = 16 * 1024 * 1024


def _font_cache_sources(env_mplconfigdir: str | None) -> list[str]:
    """试跑环境平时的 matplotlib 缓存目录可能在哪（先到先得）：环境自己的 `MPLCONFIGDIR`（Tavotto 自己的环境
    是数据目录里的 `cache/mpl`），再是用户默认的位置（`runtime._user_matplotlib_dirs`）。"""
    from .. import runtime

    out = [env_mplconfigdir] if env_mplconfigdir else []
    out.extend(runtime._user_matplotlib_dirs())
    return out


def _seed_font_cache(dest: Path, env_mplconfigdir: str | None) -> None:
    """把已有的 `fontlist-v*.json` 复制进试跑的 `mpl/`（#2815）。

    试跑的 `MPLCONFIGDIR` 是每次新建的空目录（写入根只有试跑目录，不能指回真实缓存）；空缓存让 matplotlib
    导入 `font_manager` 时重扫系统字体——macOS 上是 `system_profiler SPFontsDataType`，实测约 13 s 满核，
    每次试跑都付一遍。复制后命中缓存，字体表与这个环境平时实际用的那份相同；版本号对不上的文件
    matplotlib 自己不认、照常重建。只在父进程里读、只往试跑目录写；任何失败都静默跳过（退回冷建，行为同旧）。"""
    seen: set[str] = set()
    for src in _font_cache_sources(env_mplconfigdir):
        try:
            names = sorted(os.listdir(src))
        except OSError:
            continue
        for name in names:
            if name in seen or not (name.startswith("fontlist-v") and name.endswith(".json")):
                continue
            path = os.path.join(src, name)
            try:
                if not os.path.isfile(path) or os.path.getsize(path) > _FONT_CACHE_MAX_BYTES:
                    continue
                shutil.copyfile(path, dest / name)
            except OSError:
                continue
            seen.add(name)


def _make_trial_dir(session_id: str) -> Path:
    root = trial_root()
    root.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(session_id))[:40] or "s"
    d = Path(tempfile.mkdtemp(prefix=f"{safe}-", dir=root))  # 随机后缀，0700
    for sub in ("work", "tmp", "mpl", "out"):
        (d / sub).mkdir()
    return d


@contextlib.contextmanager
def scratch_dir(session_id: str):
    """一次专用的试跑目录（`work/ tmp/ mpl/ out/`，在缓存目录里），调用方自己把它交给 `run_python(trial_dir=…)` 并在退出前取走要的产物；
    退出时无论成败都清理（走 `_remove_tree` 重试 + 标记 + `sweep_stale_trials` 兜底）。建不出来抛 OSError。
    数据准备（ADR 0215）要在跑完后读输出，所以不能用 `run_python` 自管的那种「结束即清」的目录。"""
    sweep_stale_trials()
    d = _make_trial_dir(session_id)
    try:
        yield d
    finally:
        _remove_tree(d)


def _default_runner(
    python: str,
    work: str,
    script_name: str,
    mode: str,
    timeout: float,
    input_remap: list | None = None,
    argv: tuple[str, ...] = (),
    render_check: bool = False,
) -> dict:
    """在 safe 的写入根绊线下跑副本。`work` 是 `<试跑目录>/work`；写入根 = 整个试跑目录（副本 + 专用 TMPDIR + mpl 配置）。"""
    return run_python(
        python,
        script=str(Path(work) / script_name),
        timeout=timeout,
        trial_dir=Path(work).parent,
        input_remap=input_remap,
        argv=argv,
        render_check=render_check,
    )


def trial_remap_rules(rules: list[dict], src_dirs: list[Path], work: Path) -> list[dict]:
    """项目的改指规则 → 试跑副本里要用的规则。

    副本结构：复制的是**脚本所在目录** B（`_copy_project(src_dir, …)`），副本根 W 与 B 一一对应——B/rel 在副本里是 W/rel。
    规则的 `from` F 是**脚本写的那一串**：相对的（`data/x.csv`）与副本无关，原样用；绝对的按它与 B 的包含关系换算
    （脚本用 `__file__` 拼路径，副本里同一个读取写出来的是 W/rel，而规则按原项目路径记，不换算就永远找不到）：

    * F 在 B 之内或等于 B（F = B/s）→ 另加 `from = W/s`，`to` 不变；`file` 规则同理（`from` 是文件，必在 B 之内）。
    * F 是 B 的祖先（B = F/t，如脚本在 `<项目>/scripts/`、规则 `<项目>` → `<另一棵树>`）→ 另加 `prefix` 规则
      `from = W`、`to = <原 to>/t`：W/rel 对应原来的 F/t/rel，改指后落到 to/t/rel。
    * 与 B 没有包含关系 → 不动。原规则一律留着（写死的绝对路径照旧能命中）。"""
    from .. import figcapture

    out = list(rules)
    new_base = figcapture.remap_parts(str(work))
    bases = [b for b in (figcapture.remap_parts(str(d)) for d in src_dirs) if b is not None]
    if new_base is None:
        return out
    for r in rules:
        parsed = figcapture.remap_parts(r["from"]) if r["from"] else None
        if parsed is None or not parsed[0]:
            continue
        for base in bases:  # 脚本目录的真实路径与未解析的写法（macOS 的 /var → /private/var）都认
            if parsed[1][: len(base[1])] == base[1]:  # F 在 B 之内（含相等）
                moved = {
                    **r,
                    "from": figcapture._join_parts(new_base[1] + parsed[1][len(base[1]) :]),
                }
            elif r["kind"] == figcapture.REMAP_PREFIX and base[1][: len(parsed[1])] == parsed[1]:
                tail = base[1][len(parsed[1]) :]  # F 是 B 的祖先：B = F/tail
                moved = {
                    **r,
                    "from": figcapture._join_parts(new_base[1]),
                    "to": r["to"].replace("\\", "/").rstrip("/") + "/" + "/".join(tail),
                }
            else:
                continue
            if moved not in out:
                out.append(moved)
            break
    return out


@dataclass
class DiagnosticTrial:
    """一次受守卫的副本试跑（`try_run` 的诊断路径）的原始结局；`verify_candidate_environment` 与它共用同一条路。"""

    res: dict = field(default_factory=dict)
    whole: bool = True
    pending: bool = False
    copy_failed: bool = False
    scratch_failed: bool = False
    link_skipped: dict = field(default_factory=dict)
    src_dir: Path | None = None


def diagnostic_trial(
    ctx: FixContext,
    python: str,
    mode: str,
    timeout: float,
    *,
    argv: tuple[str, ...] = (),
    render_check: bool = False,
) -> DiagnosticTrial:
    """把被诊断的脚本（所在目录）复制进一次性试跑目录、在写入根绊线下用 `python` 跑一遍，随后清掉试跑目录。
    `ctx.script_path` 已由调用方核过存在。不抛（复制失败 / 清不掉都记在返回里）。

    `argv`：脚本的命令行参数（空 = 不带；给了才传给执行器，注入的旧五参执行器照旧收得到）。
    `render_check`：同一个进程、同一道守卫里再数「真出了图」（结果多 `rendered_ok` / `render_failed`，见守卫前导；
    候选环境验证用）。用户代码只跑这一遍。"""
    script = Path(ctx.script_path).resolve()
    src_dir = script.parent
    try:
        sweep_stale_trials()
        trial_dir = _make_trial_dir(ctx.session_id)
    except OSError:
        return DiagnosticTrial(scratch_failed=True)
    out = DiagnosticTrial(src_dir=src_dir)
    link_reads: list[Resolved] = []
    try:
        try:
            name, out.whole = _copy_project(
                src_dir, script, trial_dir / "work", ctx.scope, out.link_skipped, link_reads
            )
        except OSError:
            out.copy_failed = True
        else:
            from .. import inputremap

            rules = inputremap.rules_for(ctx.project_root)
            if rules:
                rules = trial_remap_rules(
                    rules, [src_dir, Path(ctx.script_path).parent], trial_dir / "work"
                )
            runner = ctx.runner or _default_runner
            # 注入的执行器沿用原来的五个参数；有规则时才多带 `input_remap`（缺省执行器永远收得到）
            extra = {"input_remap": rules} if rules or ctx.runner is None else {}
            if argv:
                extra["argv"] = tuple(argv)
            if render_check:
                extra["render_check"] = True
            out.res = runner(python, str(trial_dir / "work"), name, mode, timeout, **extra)
    finally:
        for target in link_reads:  # 副本跟随链接读了的项目外文件：记进读取清单（#1361）
            ctx.note_read(target, "try_run")
        # 副本里的一切（含脚本写出的文件）随它去；用户目录从未被写。删不掉（Windows 文件占用）就如实报 cleanup_pending
        out.pending = (not _remove_tree(trial_dir)) or out.pending
    return out


def try_run(ctx: FixContext, args: dict) -> ToolResult:
    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    mode = args.get("mode", "script")
    if mode == "native":
        return err(
            "native_trial_not_observe",
            "Trial runs in the user's own environment are not available at this level.",
        )
    if mode not in RUN_MODES:
        return err("bad_arguments", f"`mode` must be one of {list(RUN_MODES)}.")
    script = ctx.script_path
    if script is None or not Path(script).is_file():
        return err("no_script", "There is no script to run in this session.")
    timeout = args.get("timeout_s")
    timeout = (
        float(min(max(timeout, 5), RUN_TIMEOUT_MAX_S))
        if isinstance(timeout, int | float) and not isinstance(timeout, bool)
        else RUN_TIMEOUT_DEFAULT_S
    )
    if mode == "script" and ctx.application_runner is not None:
        from .change import approve
        from .runreport import project_run_report

        ctx.verification = None

        def approve_run(summary, details):
            # 同一次修复里批准过的这句话（运行方式 / 工作目录 / 写入模式都在句子里）不再问；句子变了就是另一件事，再问
            if summary in ctx.run_verification_approved:
                ctx.call_meta["approved_by"] = "user"
                return True
            allowed = approve(ctx, "try_run", summary, details=details) is None
            if allowed:
                ctx.run_verification_approved.add(summary)
            return allowed

        before = _current_shape(ctx)
        result = ctx.application_runner(python, timeout, ctx.cancel, approve_run)
        report = result.get("report") or {}
        rendered = project_run_report(report, ctx).content
        code = result.get("code")
        if not _never_ran(code, report):
            after = (
                _after_shape(report) if code in ("", None, "application_run_failed") else str(code)
            )
            rendered += _record_attempt(ctx, before, after or str(code or ""), report)
            if after != "ok":
                from .hints import report_error

                rendered += pin_older_note(ctx, args, python, " ".join(report_error(report)))[1]
        if code:
            guidance = (
                " Select that environment explicitly before verifying it, or use mode=diagnostic."
                if code == "environment_not_selected"
                else " Review the current application report before changing anything."
            )
            return err(
                str(code), "Application verification did not succeed." + guidance + "\n" + rendered
            )
        ctx.verification = result.get("verification")
        return ok(
            "Application verification (not a diagnostic copy):\n" + rendered,
            "application execution finished",
        )
    trial = diagnostic_trial(ctx, python, mode, timeout)
    if trial.scratch_failed:
        return err("copy_failed", "Could not make a scratch copy of the script.")
    res, whole, pending = trial.res, trial.whole, trial.pending
    copy_failed, link_skipped, src_dir = trial.copy_failed, trial.link_skipped, trial.src_dir
    if copy_failed:
        # 结果在清理之后才组装：复制到一半失败、又删不掉时也要报 cleanup_pending
        return err(
            "copy_failed",
            "Could not make a scratch copy of the script."
            + (
                " cleanup_pending: a partial copy could not be deleted; it is kept in Tavotto's cache folder "
                "and will be removed later."
                if pending
                else ""
            ),
        )
    note = (
        "\ncleanup_pending: the scratch copy could not be fully deleted; it is kept in Tavotto's cache "
        "folder and will be removed later."
        if pending
        else ""
    )
    if res.get("status") == "trial_unguarded":
        return err(
            "trial_unguarded",
            "The write guard could not be enabled for this environment, so the trial run was refused."
            + note,
        )
    if res.get("status") != "ok":
        return err(
            str(res.get("status") or "run_failed"),
            f"The trial run did not finish ({res.get('status')})." + note,
        )
    figures = res.get("figures")
    head = (
        f"diagnostic trial run (not application verification): exit code {res.get('returncode')}, figures: "
        f"{figures if figures is not None else 'unknown'}"
        + ("" if whole else " (only the script file was copied; the folder was too large)")
    )
    extra = _copy_incomplete_note(link_skipped) if whole else ""
    blocked = res.get("blocked_writes") or []
    if blocked:
        shown = ", ".join(f"{b.get('event')} {b.get('path')}" for b in blocked[:8])
        extra += (
            f"\nblocked_writes: {len(blocked)} attempt(s) to write outside the scratch copy were "
            f"blocked and nothing was written there ({shown})"
        )
    spawns = res.get("blocked_spawns") or []
    if spawns:
        extra += _SPAWN_NOTE.format(n=len(spawns), events=", ".join(sorted(set(spawns))))
    if res.get("output_truncated"):
        extra += (
            f"\noutput_truncated: the script printed more than {OUTPUT_LIMIT_BYTES // (1024 * 1024)} MiB, "
            "so it was stopped; only the last part of the output is kept"
        )
    extra += sandbox_note(res)
    remap_state = res.get("input_remap")
    if remap_state == "applied":
        extra += "\ninput_remap: this project's data links were applied to the trial run"
    elif remap_state == "unavailable":
        extra += (
            "\ninput_remap: this project has data links, but this Python could not load them for the trial run, "
            "so the linked files may still look missing here (the real run is not affected)"
        )
    tail = _tail(res.get("stderr") or "")
    summary = "trial run done" + (" (writes blocked)" if blocked else "")
    summary += " (cleanup_pending)" if pending else ""
    return ok(
        head
        + extra
        + note
        + (f"\n--- last lines of the error output ---\n{tail}" if tail else "")
        + (pin_older_note(ctx, args, python, res.get("stderr") or "")[1] if tail else "")
        + shadow_note(
            ctx,
            res.get("stderr"),
            # 试运行只复制脚本所在目录并从副本里跑：能被它导入的项目内容只有这个目录（没复制整个目录时一个都没有）；
            # 原项目根不在副本的导入路径上，根下的同名包不算「已加载」
            roots=[src_dir] if whole else [],
        ),
        summary,
    )


# --------------------------------------------------------------------------- 登记
_ENV = {"type": "string", "description": "Environment id from list_environments."}

TRIAL_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "try_import",
        "Check whether a module imports in one environment, in a throw-away process. Nothing is installed, but "
        "importing runs the module's own code, so it runs under the same protection as a trial run (see try_run). "
        "Returns OK with the version, or the last lines of the error.",
        obj(
            {
                "env": _ENV,
                "module": {
                    "type": "string",
                    "description": "Dotted module name, e.g. `scipy.optimize`.",
                },
            },
            ["env", "module"],
        ),
        try_import,
        tier="run",
    ),
    FixTool(
        "run_snippet",
        "Run a short Python experiment (a few lines) in one environment and see its output within seconds. "
        "Use it to test a guess before changing anything: does this import work, what does argparse require, "
        "what is in the first rows of the data file, does this function exist. The working directory is the "
        "project root and the project is importable, so relative data paths work. It cannot change anything: "
        "writes go nowhere, other processes, the network and credential locations are blocked; at most 30 s. "
        "An experiment never counts as a fix — verify real changes with try_run.",
        obj(
            {
                "env": _ENV,
                "code": {"type": "string", "description": "Python source to run."},
                "timeout_s": {
                    "type": "integer",
                    "description": "Seconds before giving up (default 20, max 30).",
                },
            },
            ["env", "code"],
        ),
        run_snippet,
        tier="run",
    ),
    FixTool(
        "try_run",
        "Verify the repaired script through Tavotto's current preparation session and execution settings. "
        "Always asks the user to approve the exact application run; this may write in the approved cwd and register figures. "
        "Only the project's selected environment can be verified; use select_environment to change it explicitly. "
        "mode=diagnostic instead runs a guarded throw-away copy in a candidate environment. A diagnostic copy "
        "cannot prove the application is fixed. Without an application session all runs are diagnostic. "
        "Diagnostic guards block writes outside the copy and spawning processes, with OS sandboxing when available; "
        "without it C-extension writes are not caught. Reads and network are not restricted.",
        obj(
            {
                "env": _ENV,
                "mode": {"type": "string", "enum": list(RUN_MODES)},
                "timeout_s": {
                    "type": "integer",
                    "description": "Seconds before giving up (default 90, max 300).",
                },
            },
            ["env"],
        ),
        try_run,
        tier="run",
        waits_for_user=True,
    ),
)
