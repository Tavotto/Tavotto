"""项目本地 Python 环境：发现、体检、记住（Compatibility Bridge Session 7）。

内置 runtime 缺第三方依赖时（`import lmfit` / `import ovito` 而内置环境里
没有），用户原本的出路是「去设置里手填一条解释器路径」——门槛太高。绝大多数
科研项目自己就带着一个能跑通的环境（`.venv/`），本模块负责把它找出来、验证
它真的能跑 Tavotto 的 worker，然后交给 `pool` 作为**该项目**的渲染解释器。

**本模块只做发现与体检，不做决策**：谁压过谁是 `pool.resolve_worker_python`
那条唯一优先级链的事，本模块不碰它。完整设计见
`docs/adr/0018-project-python-environment-resolution.md`。

**纯标准库**：被 `engine/pool.py` import，而 pool 被 Flask import
（进程与依赖边界见 `src/tavotto/AGENTS.md`）。

## 硬约束：以完整解释器为单位切换，绝不混装 site-packages

绝不允许把 `<项目>/.venv/lib/**/site-packages` 塞进内置 runtime 的 `sys.path`
或 `PYTHONPATH`。用户 venv 里的 numpy / scipy / h5py / rdkit / opencv / torch
是编译扩展，绑死 CPython ABI、Python minor 版本、NumPy ABI 与系统动态库：

    内置 Python 3.13 + venv 里的 cp311 扩展   → import 即崩
    内置 numpy 2.x  + venv 里对 numpy 1.x 编译的 scipy → 不可预测状态

后者尤其危险——它不一定当场崩，可能只是算出错的数。所以环境切换的单位只能是
**整个解释器**：

    <项目>/.venv/bin/python → engine/worker.py → 用户脚本

而不是「内置解释器 import 用户 venv 里的包」。这条由
`tests/test_project_env.py::test_never_mixes_site_packages` 结构性看护。

## 为什么第一版只认本地 venv

`.venv` / `venv` / `env` 三种目录名覆盖 stdlib venv、virtualenv 与 uv venv，
它们的共同点是**目录里就有一个真正的解释器**，不需要 shell activation、不需要
解析任何工具自己的元数据。Poetry / Conda / pyenv / pixi / hatch 都要先问它们
自己的 CLI 才知道环境在哪（`conda env list` 可能几秒），而且环境往往在项目
之外——那是另一个安全模型。等真实用户数据表明有需要再加。

## 第二层：这台机器上已有的解释器（ADR 0044）

真实用户数据来了：一个目录里没有任何 venv，能跑那些脚本的是系统
`/usr/bin/python3` 加用户 site 里的 ovito——`pool` 的老链条第五级本来就枚举
了这些位置，但它只问「谁有 matplotlib」，内置 runtime 永远有，于是第五级在
桌面版里事实上从没起过作用；本模块只找项目内 venv，两头都把它漏掉了。

所以 venv 那一层没接手成之后，**再把老链条枚举出来的系统解释器逐个体检一遍**
（`probe_system_candidates`）。与 venv 那一层的两点不同，都来自「它在用户交给
我们的边界之外」：

* ~~不无感切换~~（2026-09-28 起由 ADR 0107 修订：用户拍板「全自动、无提示」）。项目里没有 venv、
  第一个健康的系统解释器支持档在 `AUTO_ADOPT_SUPPORT` 里、缺的那个包确实 import 得到、此刻的解释器
  又是机器替用户挑的，`pool.try_project_env` 就直接采用它（`automatic=True, trigger=missing_dependency`）
  并重跑。不满足时体检结果仍只是**候选**，挂在接手失败的结构上交给依赖修复面板，用户点一次才记进
  项目设置（`app._set_project_environment`，绝对路径——它本来就不跟项目走）。
* **探到了但不合格的也要说出来**。「找到 /usr/bin/python3 装了 ovito，但
  Python 3.9 低于支持下限」比一句「缺 ovito」有解释力得多——用户明明有一套
  能跑的环境，界面却只提议建受管环境，那才是困惑的来源。

候选来自 `pool.system_python_candidates()`（本模块不 import pool：pool
import 本模块），本模块只负责体检、去重、缓存与排序。
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import config, launcher, rootenv, runtime, scanbudget

LOG = logging.getLogger("tavotto.projectenv")

# ---------------------------------------------------------------------------
# 稳定错误码（协议契约：code 不许改，文案随便改）。
# 前端文案在 web/src/i18n/locales/*/errors.json 的 backend.* 下（中英各一份）。
# ---------------------------------------------------------------------------
ERROR_NOT_FOUND = "project_env_not_found"
ERROR_MODULE_MISSING = "project_env_module_missing"
ERROR_NO_MATPLOTLIB = "project_env_no_matplotlib"
ERROR_UNSUPPORTED_PYTHON = "project_env_unsupported_python"
ERROR_MULTIPLE = "multiple_project_environments"
ERROR_UNUSABLE = "project_env_unusable"
#: 项目设置只读或数据卷已满，用户的选择未能落盘。
ERROR_SAVE_FAILED = "environment_save_failed"
#: matplotlib 导入得到，但 worker 自己的启动导入链（`worker.py` 平铺 import 的
#: 那一整条闭包：matplotlib.figure → PIL、figsession → manifest / overrides…）在这个
#: 解释器里断了。与「没有 matplotlib」是两件事、两条出路：前者装包，这条多半是
#: Conda / pip 混装后某个 DLL 或 numpy ABI 对不上，`error` 字段带着那句异常。
ERROR_WORKER_IMPORT = "project_env_worker_import_failed"
#: 找到了一个能用的候选环境，但采用它是用户的决定（ADR 0114）：接手的结构上带 `recommended`，
#: 由用户点一次采用（`PATCH /api/engine/environment`），之后才进项目设置。
ERROR_CONFIRMATION_REQUIRED = "environment_confirmation_required"
#: 这个解释器起出来的进程在 Tavotto 的数据目录里**建不了目录**（体检在自己的空 cwd——`<data_dir>/cache/probe/` 下——里建一个
#: 再删掉，被系统拒绝）。worker 每次 build 都要在会话缓存里建目录，接受它 = 之后每次运行都在用户代码之前失败（TVD-B6MR，
#: #1594；真机上低完整性标签的 python.exe 就是这样：能读、能复用已有目录、不能新建）。与 worker 侧失败码同值
#: （`pool.INTERPRETER_CACHE_DENIED_CODE`），文案同一份。内置 runtime 不做这条判定（见 `_probe_environment`）。
ERROR_CACHE_DENIED = "interpreter_cache_denied"

#: 找哪些目录名。顺序即优先级（同一层同时存在时按这个顺序裁决）。
VENV_DIRNAMES = (".venv", "venv", "env")

#: 体检子进程的超时。冷启动一个解释器 + import matplotlib 在机械硬盘上可以
#: 十几秒；体检还走一遍 worker 的启动导入链，其中 `matplotlib.figure` 会在这个
#: 环境**第一次**用 matplotlib 时建字体缓存（Windows 上扫完系统字体要几十秒）。
#: 给足，超时按「环境不可用」处理而不是当作缺包。
PROBE_TIMEOUT_S = 120.0

#: 支持口径。**唯一权威是 `docs/support-matrix.json` 与 `pyproject.toml`**，
#: 这里是运行时镜像（那两份文件不随 wheel 发布，运行时读不到）。
#: `tests/test_support_matrix.py::test_project_env_mirrors_the_matrix` 逐条对拍，
#: 改了矩阵不改这里当场变红。
PYTHON_MIN = (3, 10)
PYTHON_MAX_EXCLUSIVE = (3, 15)
PYTHON_TESTED = ((3, 10), (3, 11), (3, 12), (3, 13), (3, 14))
MPL_MIN = (3, 8)
MPL_MAX_EXCLUSIVE = (3, 12)

#: 支持等级。`unsupported` 拒绝自动使用；`unverified_but_compatible` 允许用，
#: 但环境状态里如实标出来（不声称验证过）。
SUPPORT_VERIFIED = "verified"
SUPPORT_UNVERIFIED = "unverified_but_compatible"
SUPPORT_UNSUPPORTED = "unsupported"

#: 体检要在目标解释器里 import 的 worker 源码目录（`worker.py` 与它平铺 import
#: 的闭包所在）。模块级常量而不是函数里现算，是为了让用例能把它指到一个
#: 「matplotlib 完好、worker 起不来」的假引擎目录上——真环境里造不出这种
#: 断法，而它正是体检要抓的那一种。
ENGINE_DIR = Path(__file__).resolve().parent

#: 顶级模块名的合法形状。**体检要在目标解释器里 import 这个名字**，所以它
#: 绝不能是任意字符串——`missing_module()` 从 traceback 里抠出来的东西终究
#: 来自用户脚本，直接拼进 `-c` 就是一条注入路径。
_MODULE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def valid_module_name(name: str) -> bool:
    """能不能安全地拿去 import。只认**顶级**模块名（不含点）。

    `missing_module()` 产出的本来就是顶级名（`No module named 'lmfit'` 里
    带点的那种也只取第一段），这里是第二道门：不合形状一律不体检，
    宁可少一次自动切换，也不把用户脚本里的字符串送进子进程命令行。
    """
    return bool(name) and bool(_MODULE_RE.match(name))


# --------------------------------------------------------------- 发现
def _interpreter_names() -> tuple[str, ...]:
    """venv 里解释器的相对路径候选（按平台）。

    **不走 `activate`**：那是给交互 shell 用的脚本，解析它等于重建一套 shell
    语义；解释器实体一直就在固定位置。
    """
    if os.name == "nt":
        return ("Scripts\\python.exe", "Scripts\\pythonw.exe")
    return ("bin/python", "bin/python3")


def interpreter_of(venv_dir: str | Path, *, root: str | Path | None = None) -> str | None:
    """venv 目录 → 里面的解释器路径；不是有效 venv 回 None。

    **不能只看目录名**：项目里叫 `env/` 的目录经常是「环境配置」「环境变量
    样例」这类东西。判据是 `pyvenv.cfg` 存在（stdlib venv / virtualenv / uv
    三家都写它）**且**解释器文件真的在。

    给了 `root` 就把候选**钉死在它之内**（`contained_path`）。生产上的每个
    调用点都该传——回来的这条路径下游是要拿去 spawn 的。
    """
    base_str = str(venv_dir) if root is None else contained_path(root, venv_dir)
    if base_str is None:
        # 给了 root 却逃出去了：这个候选一开始就不该被看见
        return None
    base = Path(base_str)
    if not (base / "pyvenv.cfg").is_file():
        return None
    for rel in _interpreter_names():
        # `contained_file` 判的是**父目录**——解释器本身是软链接，不能 realpath。
        cand = contained_file(base, rel)
        if cand is None:
            continue
        try:
            if Path(cand).is_file():
                return cand
        except OSError:
            continue
    return None


def contained_path(root: str | Path, candidate: str | Path) -> str | None:
    """把 `candidate` **钉死在** `root` 之内，回已 realpath 的绝对路径；逃出去回 None。

    这是本模块（以及 app 的项目环境端点）**唯一**允许把用户派生路径交给
    文件系统或子进程的入口。两步缺一不可，顺序也不能反：

    1. **先 realpath**——软链接、`..`、`.` 全部在这一步落地。只做字符串
       归一（`normpath`）的话，`<项目>/.venv -> /etc` 这种软链接看着在项目
       内、实体在项目外。
    2. **再按路径前缀判**——比较的是 realpath 之后的两条绝对路径，
       `real == real_root` 或以 `real_root + os.sep` 开头才算数。
       用 `+ os.sep` 而不是裸 `startswith`：否则 `/a/project-evil` 会被
       `/a/project` 判成「在里面」。

    `within()` 回的是布尔、给发现流程做过滤；这一个回**净化后的路径本身**，
    调用方拿它去 open/spawn——「判过了」与「用的是判过的那一个」是两件事，
    分开写就还有把前者的结论用在后者之外的机会。
    """
    try:
        real_root = os.path.realpath(os.fspath(root))
        real = os.path.realpath(os.path.join(real_root, os.fspath(candidate)))
    except (OSError, ValueError):
        return None
    # 守卫写成静态分析认得的 barrier 形状（CodeQL py/path-injection：归一化 + `startswith`
    # **单独**控制通往返回值的那条分支）。两点缺一不可（#143–#146 各踩过一次）：
    # * `== real_root` 与 `not startswith` 合在一个条件里，fall-through 推不出 startswith 为真；
    # * 相等那一支回的必须是 `real_root` 本身而不是 `real`——两者字符串相等，但 `real` 是从
    #   候选算出来的，`==` 不是净化器，回它就仍带着候选的污点。
    real = os.path.normpath(real)
    if real == real_root:
        return real_root
    if not real.startswith(real_root.rstrip(os.sep) + os.sep):
        return None
    return real


def contained_file(root: str | Path, candidate: str | Path) -> str | None:
    """把一个**文件**候选钉在 `root` 之内：判它的**父目录**，回拼好的路径。

    与 `contained_path` 的差别只有一条，但这条不认就会把功能判死：
    **绝不 realpath 文件本身**。`venv/bin/python` 在 POSIX 上就是一条指向
    基础解释器的软链接（`/opt/homebrew/.../python3.13`），跟着它走的话
    **每一个** venv 都会被判成「在项目外」。

    目录不是软链接，判目录既挡得住 `..` 逃逸与「软链接目录指到根外」，
    又不会把合法的解释器误伤掉。这个坑本模块踩过两次（`project_relative`
    的注释记过第一次），所以收成一个函数——第三个调用点直接用它。
    """
    rel = Path(candidate)
    holder = contained_path(root, rel.parent if rel.name else rel)
    if holder is None:
        return None
    return str(Path(holder) / rel.name) if rel.name else holder


def within(root: Path, path: Path) -> bool:
    """`path` 是否在 `root` 之内（**按 realpath 判**）。

    按 realpath 而不是按字符串前缀：项目里放一条指向别处的软链接
    （`.venv -> ~/envs/paper`）时，字符串看着在项目内，实体在项目外。
    发现的范围必须是用户交给 Tavotto 的那棵目录树，不能顺着软链接跳出去。
    **判「在不在项目里」只有这一处**：venv 发现、`databinding` 的数据字面量查找（准备阶段
    不许碰项目外的文件）都用它。
    """
    try:
        real_root = root.resolve(strict=False)
        real_path = path.resolve(strict=False)
    except OSError:
        return False
    return real_path == real_root or real_root in real_path.parents


def _venv_redirect(root: Path, cand: Path) -> str | None:
    """no_follow：venv 目录自身、`pyvenv.cfg`、两个解释器名，任何一级是重定向就回那一级的项目相对路径。
    在 `within`（resolve）/ `interpreter_of`（realpath + is_file）之前问——它们会跟随链接。"""
    for rel in ("", "pyvenv.cfg", *_interpreter_names()):
        target = cand / rel if rel else cand
        bad = scanbudget.redirected_component(root, target, allow_final_link=bool(rel))
        if bad is not None:
            return bad
    return None


def discover(
    figures_dir: str | Path,
    script: str | None = None,
    *,
    no_follow: bool = False,
    budget: scanbudget.Budget | None = None,
) -> list[str]:
    """从脚本所在目录逐级向上找到项目根，收集本地 venv 目录。

    返回**按优先级排好序**的 venv 目录路径（可能为空）。规则（写进 ADR 与
    用例，不许随实现漂移）：

    1. 离脚本最近的那一层优先（`paper/src/plots/.venv` 压过 `paper/.venv`）；
    2. 同一层里按 `.venv` → `venv` → `env`；
    3. 仍然并列时按规范化路径字典序——只是为了「同一台机器上每次都给同一个
       答案」，不是什么语义。

    **搜索范围严格限制在项目根内**：不上溯到项目之外（那是别人的项目），
    不顺软链接跳出去（`within`）。项目根就是 Tavotto 打开的图库目录
    `figures_dir`——用户交给我们的边界只有这一条。
    """
    # 项目派生的 venv 线索永远不跟随重定向（Codex 安全 #820 r4234904358）：见 `userenvs.discover`
    no_follow = True
    root = Path(figures_dir)
    start = (root / script).parent if script else root
    if no_follow and scanbudget.redirected_component(root, start) is not None:
        start = root  # 导入即扫描：脚本目录链上有重定向就不从那里起（resolve 会跟随）
    elif not no_follow and not within(root, start):
        # 脚本在项目外（理论上更早就该被 `script_path_outside_project` 拦下）
        start = root
    found: list[str] = []
    seen: set[str] = set()
    cur = start
    while True:
        layer: list[str] = []
        for name in VENV_DIRNAMES:
            cand = cur / name
            if no_follow:
                # 导入即扫描：项目里叫 `env` 的 junction / 符号链接可以指到攻击者的 UNC 共享；
                # `within`（resolve）与 `interpreter_of`（realpath / is_file）都会跟随，先逐级 lstat
                bad = _venv_redirect(root, cand)
                if bad is not None:
                    if budget is not None:
                        budget.note(scanbudget.ISSUE_SYMLINK_DIR, scope="file", path=bad)
                    continue
            elif not within(root, cand):
                continue
            if interpreter_of(cand, root=root):
                layer.append(str(cand))
        for p in sorted(
            layer, key=lambda s: (VENV_DIRNAMES.index(Path(s).name), os.path.normcase(s))
        ):
            if p not in seen:
                seen.add(p)
                found.append(p)
        if no_follow:
            if cur == root or os.path.normcase(str(cur)) == os.path.normcase(str(root)):
                break
            if scanbudget.redirected_component(root, cur.parent) is not None or cur.parent == cur:
                break
        elif _same_dir(cur, root) or not within(root, cur.parent) or _same_dir(cur.parent, cur):
            break
        cur = cur.parent
    return found


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return a.resolve(strict=False) == b.resolve(strict=False)
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


# --------------------------------------------------------------- 体检
#: 体检脚本。**在目标解释器里跑**，只用标准库 + matplotlib，输出单行 JSON。
#:
#: `import figcapture, manifest, overrides` 那一段是本轮最关键的一条检查：
#: 它证明这个环境**不需要安装 Tavotto 本体**也能起 worker——`engine/worker.py`
#: 是 `sys.path.insert(0, HERE)` 的平铺 import，Tavotto 自己把 worker 代码
#: 交给用户的解释器执行，绝不往用户 venv 里 pip install 任何东西。
_PROBE_SRC = r"""
import ast, json, os, platform, re, sys
# 结果通道与被 import 的包隔开：包在 import 时往 stdout 打的横幅 / 诊断（Python 层 print 与 C 层写 fd 1 都算）一律改道到
# stderr，结果 JSON 只从原 stdout 的副本写出——否则一个打横幅的包会让整份结果解析失败、被误判成环境不可用（Codex #906 r4236594926）
_result_fd = os.dup(1)
os.dup2(2, 1)
sys.stdout = sys.stderr
def _emit(obj):
    os.write(_result_fd, json.dumps(obj).encode("ascii"))
out = {"executable": sys.executable, "prefix": sys.prefix,
       "python_version": platform.python_version(),
       "version_info": list(sys.version_info[:3]),
       "arch": platform.machine(), "matplotlib_version": None,
       "tavotto_worker_ok": False, "requested_module": None,
       "requested_module_ok": None, "modules_ok": {}, "modules_detail": {}, "error": None}
engine_dir = sys.argv[1]
module = sys.argv[2] if len(sys.argv) > 2 else ""
extra = [m for m in (sys.argv[3] if len(sys.argv) > 3 else "").split(",") if m]
_modules_before = set(sys.modules)
mode = sys.argv[4] if len(sys.argv) > 4 else ""
project_root = sys.argv[5] if len(sys.argv) > 5 else ""
isolated = (sys.argv[6] if len(sys.argv) > 6 else "") == "isolated"
out["pythonpath_entries"] = (os.environ.get("PYTHONPATH") or "").split(os.pathsep) if os.environ.get("PYTHONPATH") else []
# 能不能在 Tavotto 的数据目录里新建目录（cwd 是父进程在 `<data_dir>/cache/probe/` 下建的空目录，与 worker 会话缓存同一棵树）：
# worker 每次 build 都要建 `out` / `sandbox` / `out/script-input`。只认 PermissionError 为「被拒」，别的 OSError 不下结论
try:
    _wc = os.path.join(os.getcwd(), "tavotto-write-check")
    os.mkdir(_wc)
    os.rmdir(_wc)
    out["cache_write"] = "ok"
except PermissionError:
    out["cache_write"] = "denied"
except OSError:
    out["cache_write"] = "unknown"
# 两种体检都记住尚未创建的绝对根；相对 / 空条目仍待统一 worker 启动 cwd 后处理。
out["pythonpath_dirs"] = [p for p in out["pythonpath_entries"] if os.path.isabs(p)]


# 叠加的 ROOT（Windows）：与 worker 启动钩子（`worker._startup_dll_directory`）同一件事——登记 DLL 目录（Python >= 3.8 不按 PATH
# 找 .pyd 依赖的 DLL），并往 sys.meta_path 末尾装只认顶层名 `libcppyy` 的 finder（`bin\\cppyy` 里有 `types.py` 等同名标准库文件，
# 不能进 sys.path）。否则体检里 `import ROOT` 失败、被误判成「Python 版本对不上」。变量名 = `rootenv.DLL_DIR_ENV` / `CPPYY_DIR_ENV`
_root_dll = os.environ.get("TAVOTTO_ROOT_DLL_DIR")
if _root_dll and os.name == "nt" and hasattr(os, "add_dll_directory") and os.path.isdir(_root_dll):
    try:
        # 句柄存进模块级变量：体检进程存活期间一直持有（与 worker 的 `_dll_dir_handles` 同一件事）
        _dll_handle = os.add_dll_directory(_root_dll)
    except (OSError, ValueError):
        pass
    _cppyy = os.environ.get("TAVOTTO_ROOT_CPPYY_DIR")
    try:
        _pyds = sorted(n for n in os.listdir(_cppyy) if n.startswith("libcppyy") and n.endswith(".pyd")) if _cppyy else []
    except OSError:
        _pyds = []
    if _pyds:
        _pyd = os.path.join(_cppyy, "libcppyy.pyd" if "libcppyy.pyd" in _pyds else _pyds[0])

        class _LibcppyyFinder:
            @staticmethod
            def find_spec(name, path=None, target=None):
                if name != "libcppyy":
                    return None
                from importlib.machinery import ExtensionFileLoader
                from importlib.util import spec_from_file_location

                return spec_from_file_location(name, _pyd, loader=ExtensionFileLoader(name, _pyd))

        sys.meta_path.append(_LibcppyyFinder)


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def _inside(path, root):
    # 先做纯字符串的判断（规范化 + commonpath）：词法上已在项目里就不 realpath——项目里的路径可能是指向 UNC 的 junction，
    # realpath 会去探它（Codex 安全 #820 r4234904358）。词法上在项目外的才 realpath（它在项目外，探它不碰项目派生路径）
    try:
        la = os.path.normcase(os.path.abspath(path))
        lb = os.path.normcase(os.path.abspath(root))
        if os.path.commonpath([la, lb]) == lb:
            return True
    except (ValueError, OSError):
        pass
    try:
        a = _norm(path)
        b = _norm(root)
        return os.path.commonpath([a, b]) == b
    except (ValueError, OSError):
        return False


def _touches(path, root):
    # 进 sys.path 的目录是项目、项目里的、或项目的**祖先**（`/work` 对 `/work/matplotlib`：祖先能把顶层包名解析成项目）都算
    return _inside(path, root) or _inside(root, path)


def _finder_defers(text, root):
    # 可编辑安装的 finder（PEP 660 `__editable___*_finder.py`）把 MAPPING 写成 Python 字符串字面量（Windows 上反斜杠成双、
    # 大小写不定）：用 ast 解析（**从不执行**），取所有字符串常量，路径形的逐个规范化后判是否落在项目里。解析不了 / 有无法解析
    # 成绝对路径的路径形常量 = 证明不了在项目外 -> 延后（Run 再真量），而不是报"没装"（Codex #820 r4234882840）
    try:
        tree = ast.parse(text)
    except Exception:
        return True
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        v = node.value
        if len(v) < 2 or not ("/" in v or "\\" in v):
            continue
        if not os.path.isabs(v):
            return True
        if _inside(v, root):
            return True
    return False


_skipped_import_pth = []  # 真正不透明的可执行 .pth 行（可能提供模块、又不能执行去看）
_editable_provided = set()  # 标准可编辑安装 finder 的 MAPPING 里列出的顶层模块名（项目外的）


def _mapping_names(text):
    # PEP 660 finder 的 `MAPPING = {"pkg": "/path", ...}`：ast 取键（从不执行）
    names = set()
    try:
        tree = ast.parse(text)
    except Exception:
        return names
    for node in ast.walk(tree):
        value = None
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "MAPPING" for t in node.targets
        ):
            value = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "MAPPING"
        ):
            value = node.value
        if isinstance(value, ast.Dict):
            for k in value.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    names.add(k.value.split(".")[0])
    return names


def _prepare_isolated_path():
    # 运行之前的体检以 `-I -S` 启动（Codex 安全 #820 r4234643135）：没有 `site`，所以没有 .pth 处理、没有 sitecustomize /
    # usercustomize、没有 PYTHONPATH、没有 cwd。可编辑安装的 .pth 可以把项目里的代码拽进启动期，这里把 site-packages
    # 手工补回 sys.path，**.pth 只当文本读、一行都不执行**：路径行指进项目 = 这个环境带着项目里的代码 -> 整个候选延后到运行；
    # `import` 行（可编辑安装的 finder）不执行，只在它旁边的 `__editable__*` 文件里找项目根，找到 / 找不到文件都延后。
    import sysconfig
    dirs = []

    def add(d):
        if d and d not in dirs and os.path.isdir(d):
            dirs.append(d)

    # `-S` 下 `sys.prefix` 不一定指到 venv（site 才做这件事的构建上，它回基础解释器）：从可执行文件的位置自己认 venv
    import glob
    exe_root = os.path.dirname(os.path.dirname(sys.executable or ""))
    cfg = os.path.join(exe_root, "pyvenv.cfg")
    include_system = False
    is_venv = os.path.isfile(cfg)
    if is_venv:
        # venv 自己的 site-packages 不靠 sysconfig（`vars` 在某些发行版的 scheme 里不生效）：按布局找
        for pattern in ("lib/python*/site-packages", "lib64/python*/site-packages", "Lib/site-packages"):
            for d in sorted(glob.glob(os.path.join(exe_root, pattern))):
                add(d)
        try:
            with open(cfg, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    k, _, v = line.partition("=")
                    if k.strip().lower() == "include-system-site-packages":
                        include_system = v.strip().lower() == "true"
        except OSError:
            pass
    if not is_venv or include_system:
        paths = sysconfig.get_paths()
        for key in ("purelib", "platlib"):
            add(paths.get(key))
    # 用户 site 只在这个解释器**正常启动时会启用**才加（镜像 `site.check_enableusersite` / `site.venv`）：venv 默认关（除非
    # include-system-site-packages = true）、`PYTHONNOUSERSITE`、uid != euid / gid != egid 都关。否则 `pip install --user`
    # 装的包会让一个 venv 显得"装齐"，而 worker 起来根本看不见它（Codex #820 r4234766732）。`-s` 不在此列：worker 不带 `-s`
    user_site_on = not (is_venv and not include_system) and not os.environ.get("PYTHONNOUSERSITE")
    try:
        if hasattr(os, "getuid") and (os.getuid() != os.geteuid() or os.getgid() != os.getegid()):
            user_site_on = False
    except OSError:
        pass
    pending_user_site = []
    if user_site_on:
        try:
            import site
            usp = site.getusersitepackages()
            pending_user_site.append(usp)
            add(usp)
        except Exception:
            pass
    extra_paths = []
    deferred = False
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fname in names:
            if not fname.endswith(".pth"):
                continue
            try:
                with open(os.path.join(d, fname), encoding="utf-8", errors="replace") as fh:
                    lines = fh.read().splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith(("import ", "import\t")):
                    if "__editable__" not in line:
                        # 已知不提供模块的标准行（setuptools 的 distutils shim、virtualenv 的钩子）不算不透明
                        if not re.match(r"import\s+(_distutils_hack|_virtualenv)\b", line) and "_distutils_hack" not in line:
                            _skipped_import_pth.append(fname)
                        continue  # 不执行
                    finders = [n for n in names if n.startswith("__editable__") and n.endswith(".py")]
                    if not finders:
                        deferred = True
                        continue
                    for n in finders:
                        try:
                            with open(os.path.join(d, n), encoding="utf-8", errors="replace") as fh:
                                text = fh.read()
                        except OSError:
                            deferred = True
                            continue
                        if project_root and _finder_defers(text, project_root):
                            deferred = True
                        else:
                            _editable_provided.update(_mapping_names(text))
                    continue
                target = os.path.normpath(os.path.join(d, line))
                if project_root and _touches(target, project_root):
                    deferred = True
                elif os.path.isdir(target):
                    extra_paths.append(target)
    if project_root and any(_touches(d, project_root) for d in dirs + extra_paths):
        deferred = True  # site 目录本身是项目 / 项目里的 / 项目的祖先
    for d in dirs + extra_paths:
        if d not in sys.path:
            sys.path.append(d)
    # 体检实际用到的目录（含"用户 site 会启用但目录还不存在"的那个）——宿主据此给缓存结论打指纹，装 / 卸包之后旧结论失效
    out["site_dirs"] = list(dirs) + list(extra_paths) + [d for d in pending_user_site if d not in dirs]
    if not deferred:
        # sitecustomize / usercustomize 本该由 site 在启动期执行：不执行，只问它们会解析到哪（find_spec 不 import）
        import importlib.util
        for name in ("sitecustomize", "usercustomize"):
            try:
                spec = importlib.util.find_spec(name)
            except Exception:
                spec = None
            if spec is not None and spec.origin and project_root and _inside(spec.origin, project_root):
                deferred = True
    return deferred


def _startup_site_dirs():
    # 正常启动之后这个解释器真正用的 site 目录们（缓存指纹的唯一目录表；`site` 已经处理完 .pth）：getsitepackages +
    # 启用时的用户 site（目录还不存在也算）+ sys.path 里其余落在环境前缀 / 用户 base 下的目录（.pth 加的）
    import site, sysconfig
    found = []

    def add(d):
        if d and d not in found:
            found.append(d)

    try:
        for d in site.getsitepackages():
            add(d)
    except Exception:
        pass
    try:
        if site.ENABLE_USER_SITE:
            add(site.getusersitepackages())
    except Exception:
        pass
    try:
        stdlib = {os.path.normcase(os.path.realpath(p)) for p in (sysconfig.get_paths().get("stdlib"), sysconfig.get_paths().get("platstdlib")) if p}
        # **有效 sys.path 上每一个非标准库目录**（Codex #820 r4235263580）：`.pth` 可以加 `/opt/shared` 这样前缀之外的目录，
        # 往里装包也要让旧结论失效。排除标准库 / lib-dynload / zip 与空串（= 探测自己的临时 cwd）
        for entry in list(sys.path):
            if not entry or not os.path.isdir(entry):
                continue
            real = os.path.normcase(os.path.realpath(entry))
            if real in stdlib or real.endswith(("lib-dynload", ".zip")):
                continue
            add(entry)
    except Exception:
        pass
    return found


if not isolated:
    out["site_dirs"] = _startup_site_dirs()
if isolated:
    if _prepare_isolated_path():
        out["deferred_env"] = True
        out["new_imports"] = []
        _emit(out)
        sys.exit(0)
    # 运行之前（Codex 安全 #820 r4235163764）：**什么都不 import**——包括 Tavotto 自己要的 matplotlib / worker 启动链。
    # 版本从 dist-info 的 METADATA 读（不执行代码）；"能不能真的 import"（坏的二进制 wheel 等）要等运行再量
    out["health_deferred"] = True
    try:
        import importlib.metadata as _md
        out["matplotlib_version"] = _md.version("matplotlib")
    except Exception as exc:
        out["error"] = "matplotlib: %s" % exc
    out["tavotto_worker_ok"] = True
else:
  try:
    import matplotlib
    matplotlib.use("Agg")
    out["matplotlib_version"] = matplotlib.__version__
  except Exception as exc:
    out["error"] = "matplotlib: %s" % exc
if out["matplotlib_version"] and not isolated:
    import importlib.util, os
    sys.path.insert(0, engine_dir)
    dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        # **就是 worker 自己的启动导入链**，不是它的一个子集：以前这里只 import
        # figcapture / manifest / overrides，而 worker.py 还要 matplotlib.figure
        # （→ PIL）、figsession、wireproto——体检绿、worker 一起就死在 import 上，
        # 用户看到的是「渲染进程崩溃」。执行 worker.py 本身，它多一条 import
        # 这里就多查一条，不靠人记得回来同步清单。
        # **按文件加载，不走 `import worker`**（评审 #443 第十轮）：这个解释器的
        # sitecustomize / .pth 若已经 import 过一个不相干的顶层 `worker`，import 语句
        # 拿到的是缓存里那一个、体检就绿了；真 worker 是 `python worker.py` 起的，
        # 与这里一样执行的是文件。
        # 按文件执行 worker.py 时 SourceFileLoader 会把 `worker.cpython-3xx.pyc` 写进
        # engine 目录（= 安装目录，macOS 上在签过名的 .app 里，QA REL-01-B1）：只在这一段
        # 关掉字节码写入（上面那两行）。worker 自己装引擎模块那一段由 bridgeboot 同样关着。
        spec = importlib.util.spec_from_file_location(
            "tavotto_probe_worker", os.path.join(engine_dir, "worker.py")
        )
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
        out["tavotto_worker_ok"] = True
    except BaseException as exc:  # SystemExit 也算：起不来就是起不来
        out["error"] = "worker: %s: %s" % (type(exc).__name__, exc)
    finally:
        sys.dont_write_bytecode = dont_write
def _pythonpath_might_provide(top):
    # -I 不采用 PYTHONPATH，但真正的用户 worker 会继承它。只找顶层 spec，不把这些目录塞进 sys.path、
    # 不 import 包 / 启动钩子。找到也只是"可能可用"，留到 Run 的真实 import 确认。
    import importlib.machinery
    for path in out["pythonpath_dirs"]:
        if project_root and _touches(path, project_root):
            return True
        try:
            for name in (top, "sitecustomize", "usercustomize"):
                if importlib.machinery.PathFinder.find_spec(name, [path]) is not None:
                    return True
        except Exception:
            return True  # 没读全不当成缺失
    return False


def _spec_state(name):
    # 用户点「运行」之前（Codex 安全 #820 r4234465621）：**绝不 import 脚本要的模块**——可编辑安装的 .pth 可以把项目里的
    # 包解析成它们，import 就是执行项目代码。只问顶层名的 find_spec（点号名的 find_spec 会 import 父包）：True = 找得到且
    # 不在项目里；False = 找不到；None = 落在项目里（延后到运行再量，不冒充"装了"也不冒充"没装"）。
    import importlib.util
    top = name.split(".")[0]
    try:
        spec = importlib.util.find_spec(top)
    except Exception:
        return False
    if spec is not None and spec.origin in ("built-in", "frozen"):
        return True  # 这两种提供者先于 PYTHONPATH；同名文件不会遮蔽它们
    if isolated and _pythonpath_might_provide(top):
        return None
    if top in _editable_provided:
        return True  # 项目外的可编辑安装 finder 的 MAPPING 提供它（finder 不执行，所以 find_spec 看不到）
    if spec is None:
        return False
    places = list(spec.submodule_search_locations or [])
    if spec.origin and spec.origin not in ("built-in", "frozen"):
        places.append(spec.origin)
    if project_root and any(_inside(p, project_root) for p in places):
        return None
    return True


def _import_state(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _import_detail(name):
    # 失败原因细分（Import Origin PR3）：`not_found` = 被要求的这个名字（或它的某一级父包）找不到；`import_error` = 它在、
    # 但导入时抛了别的（它自己的依赖缺——ModuleNotFoundError 的 name 是另一个名字——、ABI、DLL、SyntaxError、
    # ImportError……）。两者的出路不同（装包 / 修环境），不再都叫 False
    try:
        __import__(name)
        return "found"
    except ModuleNotFoundError as exc:
        missing = getattr(exc, "name", None) or ""
        if missing and (name == missing or name.startswith(missing + ".")):
            return "not_found"
        return "import_error"
    except Exception:
        return "import_error"


def _spec_detail(name):
    state = _spec_state(name)
    return "found" if state is True else ("deferred" if state is None else "not_found")


_state = _spec_state if mode == "spec" else _import_state
_detail = _spec_detail if mode == "spec" else _import_detail
_STATE_OF_DETAIL = {"found": True, "deferred": None}
if module:
    out["requested_module"] = module
    out["requested_module_ok"] = _state(module)
for name in extra:
    detail = _detail(name)
    out["modules_detail"][name] = detail
    out["modules_ok"][name] = _STATE_OF_DETAIL.get(detail, False)
if isolated:
    if _spec_state("matplotlib") is None:
        out["deferred_env"] = True  # matplotlib 本身或启动路径不透明；脚本依赖的不确定不掩盖健康错误
    if _skipped_import_pth and (
        not out["matplotlib_version"]
        or out.get("requested_module_ok") is False
        or any(v is False for v in out["modules_ok"].values())
    ):
        # 有没执行的可执行 .pth（`import` 行）——它们本来可能把缺的包接进来。没找到只能说"这里看不到"，不能当"没装"：
        # 整个环境延后到运行再量（宁可多问一次，不拿看不全的证据拒绝一个可能能跑的环境）
        out["deferred_env"] = True
        out["skipped_import_pth"] = sorted(set(_skipped_import_pth))
    _stdlib = getattr(sys, "stdlib_module_names", None)
    out["new_imports"] = (
        sorted(
            {n.split(".")[0] for n in set(sys.modules) - _modules_before if not n.startswith("_sysconfigdata")}
            - set(_stdlib)
        )
        if _stdlib is not None
        else []
    )
_emit(out)
"""


def _probe_scratch_dir() -> str:
    """体检子进程的 cwd：一个**空的**目录，挡住父进程 cwd 进 `sys.path[0]`。

    先放数据目录（`<data_dir>/cache/probe/`），它不可用时退回系统临时目录；
    两处都不行就抛 `OSError`，由调用方收成结构化失败。
    """
    try:
        base = config.data_path("cache", "probe")
        base.mkdir(parents=True, exist_ok=True)
        return tempfile.mkdtemp(prefix="p-", dir=str(base))
    except OSError:
        return tempfile.mkdtemp(prefix="tavotto-probe-")


def execution_note(
    *,
    isolated: bool,
    spec_mode: bool,
    module: str | None,
    modules: tuple[str, ...],
    started: bool = True,
    info: dict | None = None,
    activation: bool = False,
) -> dict:
    """这次体检**实际执行了什么**的如实声明（Import Origin PR3：授权的环境检查不得宣称无副作用）。

    按**实际完成情况**填，不按「打算做什么」填：

    * `started=False`（子进程根本没起来：解释器消失 / 不能执行 / spawn 失败 / 起进程之前就异常）→ 什么都没跑：
      `ran_environment_code=False`、`imported_modules=[]`、`may_run_package_init=False`；
    * `started=True` 而 `info is None`（起来了却没拿到完整结果：超时 / 崩溃 / 输出读不出）→ **保守地**当作跑过：
      `ran_environment_code = not isolated`、非运行前方式 `may_run_package_init=True`，`imported_modules=[]`（不知道哪些
      名字确实走完了）并带 `incomplete=True`——「可能跑过」不许报成「没跑」；
    * 正常完成 → `imported_modules` 是**宿主请求的名字**与子进程回报的已处理名字的交集（`modules_detail` 的键 +
      `requested_module`），不信子进程多报；
    * `ran_environment_code`：非隔离启动 = 解释器按正常方式启动，用户环境的 `.pth` / `sitecustomize` 会跑，之后 import
      matplotlib 与 worker 启动链——全是用户环境里的代码；`-I -S` 的运行前体检不跑 site、不 import；
    * `imported_modules`：真 `__import__` 过哪些名字（运行前的 `find_spec` 方式一个都不 import）——导入一个包就是执行它的
      `__init__`，可能写文件、联网、改全局状态，我们看不见也拦不住；
    * `activation=True`（Conda 环境：体检前经 `conda run` 取激活环境，跑过 activate.d 钩子）→ 不管体检本身是否隔离，
      `ran_environment_code=True`——钩子就是环境里的代码；
    * 没有 `side_effect_free`：我们从不宣称「无副作用」。"""
    if not started:
        return {
            "ran_environment_code": activation,  # 体检进程没起来，但激活钩子可能已经跑过
            "imported_modules": [],
            "may_run_package_init": False,
            "incomplete": False,
        }
    if info is None:
        return {
            "ran_environment_code": activation or not isolated,
            "imported_modules": [],
            "may_run_package_init": not spec_mode,
            "incomplete": True,
        }
    requested = [*([module] if module else []), *modules]
    reported = info.get("modules_detail")
    done = set(reported) if isinstance(reported, dict) else set()
    if (
        module
        and info.get("requested_module") == module
        and info.get("requested_module_ok") is not None
    ):
        done.add(module)
    imported = [] if spec_mode else [m for m in dict.fromkeys(requested) if m in done]
    return {
        "ran_environment_code": activation or not isolated,
        "imported_modules": imported,
        "may_run_package_init": bool(imported),
        "incomplete": False,
    }


def _probe_environment(
    python: str,
    module: str | None = None,
    *,
    modules: tuple[str, ...] = (),
    bundled: bool = False,
    timeout: float | None = None,
    import_mode: str = "import",
    project_root: str = "",
    env_overlay: dict | None = None,
) -> dict:
    """在候选解释器里跑一次体检，回机器可读结构。

    `env_overlay`（ADR 0079 修订 2026-10-21 b）：把 ROOT 之类的「叠加环境」（`rootenv`）叠到体检进程的环境上——
    在内置 runtime 摘掉 `PYTHONPATH`、Conda 激活取环境**之后**叠，与 worker 起进程（`pool.worker_env`）同一个顺序。
    只用于 `import` 方式：`spec` 方式的体检以 `-I` 启动，忽略 `PYTHON*` 环境变量，叠加层在那里不起作用。

    `import_mode="spec"`（用户点「运行」之前）：脚本要的模块**不 import**，只问顶层名的 `find_spec`，路径落在
    `project_root` 里的回 `None`（延后到运行）。体检进程本身：cwd 是空的临时目录、`-c` 的 `sys.path[0]` 就是它——项目目录
    不会隐式进 `sys.path`。第三方环境 `.pth` 里的可执行 `import` 行属于用户自己的环境（除非那个 `.pth` 本身在项目里，
    那样它在 `site` 启动时就是项目代码，由 `userenvs.is_project_controlled` 的路径判据先拦下这个解释器）。

    只 import、不执行用户脚本、不装任何东西。`module` 给了就顺带确认那个包
    在这个环境里真的 import 得到——**「找到了 .venv」不等于「它能解决问题」**，
    没这一步就会把用户从一个报错切到另一个报错。

    失败一律返回 `ok=False` + `code`，绝不抛异常：调用方在渲染主路径上，
    体检失败只该退回原来的错误，不该让整个请求 500。

    `modules`（ADR 0079）：再顺带 import 这一组，结果进 `modules_ok`（{名字: bool}），**不影响**
    `ok` / `code`——「环境健康」与「装没装齐这个脚本要的包」是两件事，调用方分开判。

    `bundled`：这是 Tavotto 的内置 runtime——按 worker 起它的同一套来量（`runtime.child_args()` 的 `-B`、
    `runtime.child_env()` 摘掉 `PYTHONPATH` 等），与 `pool._has_matplotlib(bundled=True)` 同一条纪律：
    从终端启动时 shell 里的 `PYTHONPATH` 会让体检看见 worker 看不见的包（Codex #609 P2）。

    `timeout`：调用方的剩余预算（`envadvice.check` 的总时限）；只会收紧、不会放宽 `PROBE_TIMEOUT_S`。
    """
    modules = tuple(m for m in modules if valid_module_name(m))
    if module and not valid_module_name(module):
        # 不合形状的名字连体检都不做（注入面），当作「没法确认」。
        module = None
    engine_dir = str(ENGINE_DIR)
    # **体检的启动条件必须与真正起 worker 的一样**（`execspec.worker_argv`：
    # 用户解释器不带 `-I` / `-s` / `-E`，env 原样继承）。以前这里加了 `-I`，
    # 它顺手关掉了用户 site 目录——`pip install --user` 装的科学栈（系统 Python
    # 上很常见）于是在体检里「不存在」，而同一个解释器起 worker 时明明
    # import 得到：体检量的是另一个对象。`-I` 真正想挡的只是 cwd 被塞进
    # `sys.path[0]`（Flask 进程的 cwd 是任意的，里面一个 `matplotlib.py`
    # 就能把体检骗过去），这件事改由把 cwd 换成一个**空的临时目录**来做。
    # `-B`（`runtime.probe_args`）：体检是我们单方面去看一眼，不许把缺的 .pyc 写回用户解释器的
    # 安装目录（2026-09-28 Windows 实测：体检一次 Python 3.7.6，它的 `Lib\__pycache__` 多了两个）。
    # `-B` 不碰 sys.path / site / env，上面说的「与 worker 对齐」的几个维度一个都不变。
    spec_mode = import_mode == "spec"
    # 运行之前（spec）：用户的环境以 `-I -S` 启动（见 `_prepare_isolated_path`）；内置 runtime 是 Tavotto 自己的、
    # 靠 `child_args()` 的启动条件，不加（项目的 .pth 不会在里面）
    isolate = spec_mode and not bundled
    argv = [
        python,
        *runtime.probe_args(bundled=bundled),
        *(["-I", "-S"] if isolate else []),
        "-c",
        _PROBE_SRC,
        engine_dir,
    ]
    argv.append(module or "")
    argv.append(",".join(modules))
    argv.append("spec" if spec_mode else "")
    argv.append(project_root if spec_mode else "")
    argv.append("isolated" if isolate else "")
    shape = {"isolated": isolate, "spec_mode": spec_mode, "module": module, "modules": modules}
    scratch = ""
    spawned = False
    activating = False
    try:
        # 空目录放在数据目录下（运行时可写数据一律走 `config.data_dir()`），
        # 分配也在守卫之内：系统临时目录不可用 / 只读 / 满的时候，这里抛出去
        # 就是一个 500，而 `probe_environment` 承诺的是结构化失败。
        scratch = _probe_scratch_dir()
        probe_timeout = PROBE_TIMEOUT_S if timeout is None else min(PROBE_TIMEOUT_S, timeout)
        deadline = time.monotonic() + probe_timeout  # 激活捕获与体检子进程共用一个预算
        # Conda 环境：体检也用激活后的环境（解释器路径的纯函数决策，与 worker 一致）。取环境失败 = 返回
        # “不可用：conda_launcher_unavailable”——瞬时结论，调用方不得缓存
        activating = launcher.launcher_for_interpreter(python) is not None
        shape["activation"] = activating
        probe_env = launcher.activate_env(
            python, runtime.probe_env(python, bundled=bundled), timeout=probe_timeout
        )
        if env_overlay and not isolate:
            probe_env = rootenv.apply_overlay(probe_env, env_overlay, replace_pythonpath=bundled)
        spawned = activating  # 激活跑过 conda 与 activate.d：之后的任何失败都不许报成「什么都没跑」
        probe_timeout = deadline - time.monotonic()
        if probe_timeout <= 0:
            # 预算被激活捕获用完：不是对这个环境的结论（瞬时、不缓存），与捕获失败同一个码
            raise launcher.LauncherUnavailable(
                "经 Conda 激活取环境用完了体检的时间预算；请稍后再试"
            )
        spawned = (
            True  # 从这里起算「可能已经起了子进程」：spawn 本身失败的 OSError 在下面单独改回 False
        )
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=probe_timeout,
            stdin=subprocess.DEVNULL,
            cwd=scratch,
            env=probe_env,
            creationflags=runtime.CREATE_NO_WINDOW,
        )
    except launcher.LauncherUnavailable as exc:
        return {
            "ok": False,
            "code": launcher.UNAVAILABLE_CODE,
            "python": python,
            "detail": str(exc)[:400],
            # 取激活环境要跑 conda 与 activate.d 钩子：失败 / 超时也可能已经执行过环境里的代码，不许报成「没跑」
            "execution": execution_note(**shape, started=activating),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        # 起不来：bad executable format（venv 建在另一个架构上）、被杀毒
        # 隔离、动态库缺失、venv 的 home 指向一个已经删掉的解释器……
        # 子进程**根本没起来**（OSError，含分配临时目录失败）= 什么都没跑；起来了又超时 / 出错（SubprocessError）
        # = 可能跑过，不许报成「没跑」
        started = spawned and isinstance(exc, subprocess.SubprocessError)
        return {
            "ok": False,
            "code": ERROR_UNUSABLE,
            "python": python,
            "detail": str(exc)[:400],
            "execution": execution_note(**shape, started=started),
            # 超时单独标出（落选原因 `probe_timeout`，ADR 0079 修订）；只在超时时才有这个键
            **({"timed_out": True} if isinstance(exc, subprocess.TimeoutExpired) else {}),
        }
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    if proc.returncode != 0:
        return {
            "ok": False,
            "code": ERROR_UNUSABLE,
            "python": python,
            "detail": (proc.stderr or "").strip()[:400],
            "execution": execution_note(**shape),
        }
    try:
        info = json.loads(proc.stdout.strip() or "{}")
    except ValueError:
        return {
            "ok": False,
            "code": ERROR_UNUSABLE,
            "python": python,
            "detail": (proc.stdout or "").strip()[:400],
            "execution": execution_note(**shape),
        }

    info["python"] = python
    info["execution"] = execution_note(**shape, info=info if isinstance(info, dict) else None)
    version = tuple(info.get("version_info") or ())[:2]
    if not version or not (PYTHON_MIN <= version < PYTHON_MAX_EXCLUSIVE):
        info.update(ok=False, code=ERROR_UNSUPPORTED_PYTHON, support=SUPPORT_UNSUPPORTED)
        # 版本硬边界不依赖包 / 启动路径，消费者不能把确定不支持当成待确认。
        info.pop("deferred_env", None)
        return info
    if not bundled and info.get("cache_write") == "denied":
        # 内置 runtime 是 Tavotto 自己的：它也被拒（杀软拦了安装目录里的解释器）时不在这里判「不可用」——那会被当成
        # 「安装包不完整」去劝重装；运行时由 worker 的 `interpreter_cache_denied` 如实报
        info.update(ok=False, code=ERROR_CACHE_DENIED)
        info.pop("deferred_env", None)
        return info
    if info.get("deferred_env"):
        # 环境的 site-packages 里有指向项目的 .pth / finder（可编辑安装）：运行之前什么都不 import，整个候选延后
        info.update(ok=True, code="", deferred_env=True)
        return info
    if not info.get("matplotlib_version"):
        # matplotlib 起不来 = 它不是一个绘图环境
        info.update(ok=False, code=ERROR_NO_MATPLOTLIB)
        return info
    if not info.get("tavotto_worker_ok"):
        # worker 的启动导入链断了 = 它跑不了 Tavotto（DLL 冲突、numpy ABI、
        # Pillow 坏了……）。与上一条分开报——用户的动作完全不同：那条是装包，
        # 这条是修环境，`error` 里带着断在哪一句。
        info.update(ok=False, code=ERROR_WORKER_IMPORT)
        return info
    if module and info.get("requested_module_ok") is False:
        info.update(ok=False, code=ERROR_MODULE_MISSING)
        return info
    info.update(ok=True, code="", support=support_status(version, info.get("matplotlib_version")))
    return info


#: 直接启动失败时，可能只是“没激活”造成的结论（Conda 环境里 import 不到 / worker 起不来）；`UNSUPPORTED_PYTHON` 不在内（版本与激活无关）
_ACTIVATION_DEPENDENT_CODES = frozenset(
    {ERROR_UNUSABLE, ERROR_NO_MATPLOTLIB, ERROR_WORKER_IMPORT, ERROR_MODULE_MISSING}
)


@functools.wraps(_probe_environment)
def probe_environment(python: str, *args, **kwargs) -> dict:
    health = _probe_environment(python, *args, **kwargs)
    if (
        not health.get("ok")
        and health.get("code") in _ACTIVATION_DEPENDENT_CODES
        and launcher.unlocated_conda_prefix(python) is not None
    ):
        # Conda 环境但找不到 conda，直接启动又失败了：这不是对环境的结论（装了东西但要激活才看得见的环境会在这里被误判），
        # 报稳定码，调用方当瞬时结论处理（不缓存、不作废记住的解释器）
        return {
            "ok": False,
            "code": launcher.UNAVAILABLE_CODE,
            "python": python,
            "detail": "这是一个 Conda 环境，但找不到 conda 可执行文件，没法确认它能不能运行；请检查 Conda 安装",
            "execution": health.get("execution"),
        }
    return health


#: 系统解释器的体检缓存：(解释器 realpath, 模块) → 体检结果。一次接手失败
#: 最多探六七个解释器、每个最长 60s；同一个项目里第二个脚本也缺同一个包时
#: 不该再付一遍。`reset_cache()` 一并清掉（用户手动重试 = 重新体检）。
_system_probe_cache: dict[tuple[str, str, str], dict] = {}

#: 一次最多体检多少个系统解释器。Windows 上 `C:\Python*` 的 glob 可能翻出
#: 一堆，全探一遍是分钟级；候选已经按优先级排好，靠前的几个覆盖了绝大多数
#: 真实安装。
SYSTEM_PROBE_LIMIT = 8


def _executable_key(python: str) -> str:
    """去重与缓存用的键：**规范化的路径字符串，绝不 realpath**。

    `.venv/bin/python` 在 POSIX 上是指向基础解释器的软链接——按 realpath 去重
    会把一个项目 venv 和它的基础 Homebrew Python 判成同一个解释器，于是后者
    被跳过（实测：候选表里 Homebrew 的 3.13 整个消失）。两条路径是两个环境，
    site-packages 完全不同，键必须按路径本身。
    """
    try:
        return os.path.normcase(os.path.abspath(python))
    except (OSError, ValueError):
        return os.path.normcase(python)


def _same_executable(a: str, b: str) -> bool:
    return _executable_key(a) == _executable_key(b)


def interpreter_fingerprint(python: str) -> tuple:
    """「同一条路径上还是不是体检时的那个解释器」的指纹：进程内体检结论的有效期。

    按路径缓存的体检结论看不见**同一路径被替换**——用户在终端里把 `.venv` 删了重建（没装
    matplotlib）、换了基础 Python，路径一个字都没变（QA ENV-04-B1：旧的「健康」被沿用，重建会话
    直接起在坏环境上、反复 `session_dead`）。指纹取三样的 (inode, mtime_ns, ctime_ns, size, mode)——
    权限位与 ctime 管「内容没动、执行权限被拿掉了」（`chmod -x`：否则起 worker 时 `PermissionError`
    外露成 internal_error，Codex #598 P2）：

    * 解释器路径**本身**（`lstat`：venv 的 `bin/python` 是软链接，重建时换的是这条链接）；
    * 它指向的真实文件（`stat`：基础 Python 被升级 / 重装）；
    * venv 根上的 `pyvenv.cfg`（`python -m venv` / `uv venv` 每次重建都重写它；不是 venv 就记 None）。

    **看不见的**：在原环境里 `pip uninstall` 掉某个包（三样都不动）——那条由 `session_dead`
    之后丢掉结论兜住（`pool.forget_python_verdict`）。纯 `os.stat`，不起子进程。
    """
    p = Path(python)
    parts: list = []
    for path, follow in ((p, False), (p, True), (p.parent.parent / "pyvenv.cfg", True)):
        try:
            st = os.stat(path, follow_symlinks=follow)
        except (OSError, ValueError):
            parts.append(None)
            continue
        parts.append((st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_mode))
    return tuple(parts)


def probe_system_candidates(
    candidates: list[tuple[str, str]], module: str, *, exclude: str = ""
) -> list[dict]:
    """把这台机器上已有的解释器逐个体检一遍，回**按候选顺序**的结果表。

    `candidates` 是 `(解释器路径, 来源)`，来源只是回显给界面 / 诊断用
    （`pool.SOURCE_*` 那套字符串）。`exclude` 是刚刚报缺包的那个解释器——
    它就是失败的起点，再体检一遍只会得出同一个答案。

    * **第一个健康的就停**（与 venv 那一层同一条纪律）：候选已经按优先级
      排好，继续体检剩下的只是白白多起几个解释器。
    * 不健康的**也留在表里**：`code` 说明为什么没采用。其中「缺的那个包
      其实 import 得到、只是环境本身不合格」（Python 版本不支持 / 没有
      matplotlib / 起不来）是界面要单独说出来的那一类。
    * 每个条目都带 `ok` / `code` / `support` / `python_version` /
      `matplotlib_version` / `requested_module_ok`，**不带** `executable` /
      `prefix`（那是体检脚本的原始输出，界面用不上，诊断也不该多带路径）。

    这里**只体检不决策**：采不采用由 `pool.try_project_env`（自动，ADR 0107）或用户在界面上点，
    记录由 `remember()` 完成——与 venv 那一层「本模块只做发现与体检」的分工一致。
    """
    if not module or not valid_module_name(module):
        return []
    out: list[dict] = []
    seen: list[str] = []
    for python, source in candidates:
        if not python or len(out) >= SYSTEM_PROBE_LIMIT:
            continue
        if exclude and _same_executable(python, exclude):
            continue
        if any(_same_executable(python, s) for s in seen):
            continue
        try:
            if not Path(python).is_file():
                continue
        except OSError:
            continue
        seen.append(python)
        key = (_executable_key(python), module, launcher.context_key(python))  # 按启动上下文分区
        with _lock:
            health = _system_probe_cache.get(key)
        if health is None:
            health = probe_environment(python, module)
            if not launcher.is_unavailable(health):  # 瞬时结论不缓存
                with _lock:
                    _system_probe_cache[key] = health
        entry = _system_entry(python, source, health)
        out.append(entry)
        if entry["ok"]:
            break
    return out


def _system_entry(python: str, source: str, health: dict) -> dict:
    """体检结果 → 体检表里的一条（`probe_system_candidates` 与 `reprobe_system_candidate` 同一个形状）。"""
    return {
        "python": python,
        "source": source,
        "ok": bool(health.get("ok")),
        "code": health.get("code", ""),
        "support": health.get("support", ""),
        "python_version": health.get("python_version", ""),
        "matplotlib_version": health.get("matplotlib_version") or "",
        "requested_module_ok": health.get("requested_module_ok"),
    }


def reprobe_system_candidate(entry: dict, module: str) -> dict:
    """对体检表里的一条**现场再体检一次**（绕过并刷新进程内缓存）。

    `_system_probe_cache` 按 (解释器, 包) 缓存、不带环境指纹：同一进程里早先体检过、之后那个环境的包被卸掉 /
    换掉，表里就是一条过期的「健康」。无提示采用之前用它复核（Codex #713）——采用之后要把用户脚本再跑一遍，
    拿旧观测替用户换环境，结果多半是同一个缺包再报一次，还白跑了一遍脚本。"""
    python = str(entry.get("python") or "")
    health = probe_environment(python, module)
    if not launcher.is_unavailable(health):  # 瞬时结论不缓存
        with _lock:
            _system_probe_cache[(_executable_key(python), module, launcher.context_key(python))] = (
                health
            )
    return _system_entry(python, str(entry.get("source") or ""), health)


def healthy_system_candidate(system: list[dict] | None) -> dict | None:
    """体检表里第一个健康的条目（没有回 None）。表是按候选顺序的，所以
    「第一个」就是优先级最高的那个。"""
    for entry in system or []:
        if entry.get("ok"):
            return entry
    return None


#: 缺包之后可以**无提示自动采用**的系统解释器支持档（ADR 0107 §一）。`unsupported`（Python 在支持区间外）
#: 永远不在其中——体检本来就把它判成 `ok=False`，这里再按档位明写一遍，判据不靠「ok 恰好蕴含」。
#: `unverified_but_compatible`（Python 在区间内、matplotlib 在钉版区间外但 import 得到）在其中：与跑前的门
#: （ADR 0079 §三：同档 verified 优先，未验证的照样可以被自动挑中）同一个口径——拒绝它等于把一个能出图的
#: 环境判死，而 `support_status` 的文档本来就说它「照用，但如实标注」（标注进项目记录与诊断包）。
AUTO_ADOPT_SUPPORT = (SUPPORT_VERIFIED, SUPPORT_UNVERIFIED)


def auto_adoptable_system_candidate(system: list[dict] | None) -> dict | None:
    """体检表里可以无提示直接采用的那一条（ADR 0107 §一）；没有回 None。

    就是 `healthy_system_candidate()` 那一条（按候选优先级的第一个健康者——体检本来就在它那里停），
    再加两道明写的判据：支持档在 `AUTO_ADOPT_SUPPORT` 里、缺的那个包**确实** import 得到
    （`requested_module_ok is True`：None = 没量到，不算）。第一个健康者不合格时**不往后找**——后面的根本
    没体检过（第一个健康的就停），拿没体检过的去换环境就是替用户做了一个没根据的决定。
    """
    found = healthy_system_candidate(system)
    if found is None:
        return None
    if found.get("support") not in AUTO_ADOPT_SUPPORT:
        return None
    if found.get("requested_module_ok") is not True:
        return None
    return found


def auto_adoption_off() -> bool:
    """「找用户自己的 Python 并自动改用」整个关掉（`TAVOTTO_USER_ENV_DISCOVERY=0`，ADR 0079 §六）——
    跑前的门（`deprepair`）与运行后缺包的接手（`pool.try_project_env`，ADR 0107）同一个开关、同一个判据。
    关着时运行后那一层照旧体检、列成修复卡片上的候选（ADR 0044 的行为），只是不自动采用。
    **测试进程默认关**（`tests/conftest.py`）：否则用例结果随 CI 机器上碰巧装了什么而变。"""
    return os.environ.get("TAVOTTO_USER_ENV_DISCOVERY", "").strip() == "0"


#: 环境采用的模式（ADR 0114 §五 → 用户 2026-10-06 裁决的修订节 §六）。判据的唯一出处——各采用点都读这里。
#:
#: * `detect`（**默认**）：用户点了准备 / 运行之后，自动检测候选环境，能跑这个脚本（解释器健康 + 脚本要的 import
#:   全都 import 得到）的就直接用，多个能跑时按既有排序挑最好的；一个都不能跑才出「安装缺少的组件」。用户不选环境。
#:   检测的唯一实现是 `deprepair.decide_environment`（经 `pool.acquire` 的 `ENVIRONMENT_DECIDERS` 与 `preparation.plan_for`）；
#: * `confirm`：T05 的确认模式——候选只作为建议出现，采用是用户的明确动作（给想自己挑的人，设置或环境变量里打开）；
#: * `legacy`（旧名 `auto`，ADR 0114 §五的兼容开关）：ADR 0057 / 0079 / 0107 原来的三处静默采用，含「首开只看健康就采用
#:   项目 venv」的第 4 档。退出条件不变（§五）。
ADOPTION_ENV = "TAVOTTO_ENV_ADOPTION"
ADOPTION_DETECT = "detect"
ADOPTION_CONFIRM = "confirm"
ADOPTION_LEGACY = "legacy"
ADOPTION_MODES = (ADOPTION_DETECT, ADOPTION_CONFIRM, ADOPTION_LEGACY)
#: 环境变量里认得的写法 → 模式；`auto` 是 ADR 0114 §五写下的旧名（= 旧三处静默采用），保留同义
_ADOPTION_ALIASES = {
    ADOPTION_DETECT: ADOPTION_DETECT,
    ADOPTION_CONFIRM: ADOPTION_CONFIRM,
    ADOPTION_LEGACY: ADOPTION_LEGACY,
    "auto": ADOPTION_LEGACY,
}


def adoption_mode() -> str:
    """此刻的环境采用模式：环境变量 `TAVOTTO_ENV_ADOPTION` 优先，其次全局设置 `worker.environment_adoption`，
    都没有（或写的认不出）→ `detect`。"""
    raw = os.environ.get(ADOPTION_ENV, "").strip().lower()
    if raw in _ADOPTION_ALIASES:
        return _ADOPTION_ALIASES[raw]
    return _ADOPTION_ALIASES.get(config.environment_adoption().strip().lower(), ADOPTION_DETECT)


def silent_adoption_enabled() -> bool:
    """机器是否可以**替用户**把一个候选环境记成本项目的决定：`detect`（默认）与 `legacy` 可以，`confirm` 不可以。

    注意这与 `auto_adoption_off()`（`TAVOTTO_USER_ENV_DISCOVERY=0`，连发现 / 体检都关掉）是两件事。"""
    return adoption_mode() != ADOPTION_CONFIRM


def legacy_adoption_enabled() -> bool:
    """旧三处静默采用的那几条**旧路径**是否生效（`legacy` / 旧名 `auto`）：首开第 4 档只看健康就采用项目 venv、
    跑前的门只在用户环境里挑（不含项目 venv）。`detect` 用的是 `deprepair.decide_environment` 的检测分支。"""
    return adoption_mode() == ADOPTION_LEGACY


def env_key(python: str) -> tuple[str, str]:
    """去重键 = (所在目录, 真实文件)：同一目录下 `python3` / `python` 两个别名是同一个环境；
    **目录不 realpath**——`.venv/bin/python` 指向基础解释器，但它与基础解释器是两个环境
    （site-packages 不同），目录不同就分得开（ADR 0044 §四）。"""
    path = os.path.abspath(python)
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        real = path
    return os.path.normcase(os.path.dirname(path)), os.path.normcase(real)


def env_id(python: str, overlay: dict | None = None) -> str:
    """对外的不透明身份：HTTP 投影不带机器路径（ADR 0053 §二），界面采用时交回这个 id，后端用自己的
    发现结果换回路径——路径只来自 `userenvs` 的枚举，不接受调用方给（ADR 0044 的安全口径）。

    `overlay`（ROOT 叠加层）给了，同一个解释器 + 不同叠加层是不同的候选：叠加层的键并进摘要；
    没有叠加层时与以前逐字相同。"""
    import hashlib

    d, real = env_key(python)
    extra = rootenv.key_of(overlay)
    return hashlib.sha1((f"{d}|{real}" + (f"|{extra}" if extra else "")).encode()).hexdigest()[:16]


def environment_generation(python: str) -> str:
    """这条路径上的环境此刻是**哪一代**：重建（删了再建）换代，装包 / 升级内部文件 / 改权限位 / 贴扩展属性不换。

    取能区分「重建」的两样——解释器路径本身（`lstat`：venv 的 `bin/python` 是软链接，重建时换的是这条链接）与
    venv 根上的 `pyvenv.cfg`（每次 `python -m venv` / `uv venv` 都重写）——各自的 (inode, mtime_ns, size)。
    **刻意不含 ctime / 权限位**：它们会被 `chmod`、扩展属性（macOS 的 quarantine / provenance）、备份工具悄悄改动，
    拿它们判「换代」会把用户确认过的环境误判成被重建（这与 `interpreter_fingerprint` 不同——那个管的是「还能不能
    起」，要看 ctime 与权限位）。**不含**软链接指向的真实文件：基础 Python 被小版本升级不是「另一个环境」，
    那条由 worker 体检兜住。纯 `os.stat`，不起子进程；对外是不透明的短摘要，不带路径 / inode。路径不存在回空串。
    """
    p = Path(python)
    try:
        link = os.stat(p, follow_symlinks=False)
    except (OSError, ValueError):
        return ""
    cfg = None
    try:
        st = os.stat(p.parent.parent / "pyvenv.cfg")
        cfg = (st.st_ino, st.st_mtime_ns, st.st_size)
    except (OSError, ValueError):
        pass
    import hashlib

    parts = ((link.st_ino, link.st_mtime_ns, link.st_size), cfg)
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


CONSENT_CONFIRMED = "confirmed"  # 用户明确采用 / 选回默认链条（`automatic=False`）
CONSENT_LEGACY_AUTO = "legacy_auto"  # ADR 0114 之前机器替用户记下的：仍照用，但证明不了用户确认过
#: 自动检测（`detect` 模式）替用户采用的：机器的决定，能跑就一直用；失效 / 不再能跑时由检测重新决定
CONSENT_AUTO_DETECTED = "auto_detected"
CONSENT_NONE = "none"  # 没有项目级决定


def consent_of(record: dict | None) -> str:
    """项目记录的授权来源（给环境状态 / 建议 / 迁移用）：显式的就是确认过；`automatic=True` 的历史记录证明不了
    授权——继续使用（迁移不重新询问），但不当作用户的显式确认。"""
    if record is None:
        return CONSENT_NONE
    if not record.get("automatic", False):
        return CONSENT_CONFIRMED
    if record.get("trigger") == TRIGGER_AUTO_DETECTED:
        return CONSENT_AUTO_DETECTED
    return CONSENT_LEGACY_AUTO


def generation_changed(record: dict | None) -> bool:
    """记录里存着环境代、而路径上现在的环境已是另一代（重建）。没存环境代的老记录回 False（不追溯）。"""
    if not record or not record.get("exists") or not record.get("generation"):
        return False
    return environment_generation(record["path"]) != record["generation"]


def rejected_system_candidates(system: list[dict] | None) -> list[dict]:
    """体检表里「缺的那个包其实有、但环境本身不合格」的条目。

    这是界面要单独说出来的那一类：用户明明有一套装了那个包的 Python，
    Tavotto 没采用它是有具体原因的（版本不支持 / 没有 matplotlib / 起不来），
    不说出来的话用户只看到「缺包，要不要建一个新环境」，而他手边那套环境
    像是被无视了。**包本来就没有的不算**——那只是「这台机器上别的 Python
    也没有它」，不值得一条一条列。
    """
    return [
        entry
        for entry in system or []
        if not entry.get("ok") and entry.get("requested_module_ok") is True
    ]


def _mpl_tuple(text: str | None) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(text or "").split(".")[:2]:
        digits = "".join(c for c in chunk if c.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def support_status(version: tuple, mpl_version: str | None) -> str:
    """这个环境属于哪一档支持等级。

    Python 与 matplotlib 的边界性质不同，**刻意不对称**：

    * Python 在支持区间外 → `unsupported`，不自动使用。语言版本是硬边界
      （语法、ABI、我们从没跑过的 CI 组合）。
    * matplotlib 在钉版区间外但能 import → `unverified_but_compatible`，
      照用，但如实标注。用户装的 3.12 多半是好的，拒绝它等于把一个能出图的
      环境判死；而 Tavotto 的视觉基线只在钉版上重生成过，所以也不能声称验证过。
    """
    if not (PYTHON_MIN <= tuple(version)[:2] < PYTHON_MAX_EXCLUSIVE):
        return SUPPORT_UNSUPPORTED
    mpl = _mpl_tuple(mpl_version)
    if tuple(version)[:2] not in PYTHON_TESTED:
        return SUPPORT_UNVERIFIED
    if not mpl or not (MPL_MIN <= mpl < MPL_MAX_EXCLUSIVE):
        return SUPPORT_UNVERIFIED
    return SUPPORT_VERIFIED


# --------------------------------------------------- 项目级状态（记住选择）
#: 项目设置里存环境决策的键（`config.project_settings(<项目路径>)` 下）。
SETTINGS_KEY = "environment"

_lock = threading.Lock()
#: 本次进程里已经为哪些 (项目, 脚本) 自动切换过。**一次 build 最多自动切一次**
#: ——没有这条，「内置缺包 → 切 venv → venv 也缺 → 切回内置」会来回打转。
_attempted: set[tuple[str, str]] = set()


def _key(figures_dir: str | Path) -> str:
    return os.path.normcase(str(Path(figures_dir).resolve(strict=False)))


def _stored_decision(figures_dir: str | Path):
    return (config.project_settings(str(Path(figures_dir))) or {}).get(SETTINGS_KEY)


class DecisionSnapshot:
    """同一份只读报告里的项目选择，含「尚未选择」。不传给执行、写入或失效判定。

    保留配置中的原始值。项目扫描必须按自己的 no_follow 规则判路径，即使状态页已读过普通视图。
    """

    def __init__(self, figures_dir: str | Path):
        self.root = Path(figures_dir)
        self._stored = _stored_decision(self.root)

    @functools.cached_property
    def _record(self) -> dict | None:
        return _as_record(self.root, self._stored)

    def read(self, figures_dir: str | Path, *, no_follow: bool = False) -> dict | None:
        if str(Path(figures_dir)) != str(self.root):
            raise ValueError("environment decision belongs to another project")
        if no_follow:
            return _as_record(self.root, self._stored, no_follow=True)
        return self._record


def remembered_record(
    figures_dir: str | Path, *, no_follow: bool = False, snapshot: DecisionSnapshot | None = None
) -> dict | None:
    """项目设置里记着的那条环境决策**原样**（含 `automatic` / `trigger` / 路径），文件在不在
    都回——「记住过但已经不在了」与「没记住过」是两个答案（U03：显式选的失效要说出原因，
    自动选的失效要作废并重新发现），`remembered()` 把前者压成 None 是给渲染主路径的便利，
    不是事实层。回的结构多一个 `path`（按记录算出的绝对路径）与 `exists`。
    """
    if snapshot is None:
        return _as_record(figures_dir, _stored_decision(figures_dir), no_follow=no_follow)
    return snapshot.read(figures_dir, no_follow=no_follow)


def _as_record(figures_dir: str | Path, stored, *, no_follow: bool = False) -> dict | None:
    if not isinstance(stored, dict):
        return None
    if stored.get("mode") == MODE_DEFAULT_CHAIN:
        return {**stored, "path": "", "exists": False}
    rel = stored.get("python_relative")
    absolute = stored.get("python")
    path = str(Path(figures_dir) / rel) if rel else (absolute or "")
    if not path:
        return None
    if no_follow:
        # 导入即扫描：项目相对的记录路径不得经重定向探到目标（`is_file` 会跟随）。被重定向 = 当作不在，
        # 并带 `redirected` 让调用方记账；项目外的绝对路径（用户显式挑的 conda 环境）保持老行为
        bad = scanbudget.redirected_component(figures_dir, path, allow_final_link=True)
        if bad is not None:
            return {**stored, "path": path, "exists": False, "redirected": bad}
    try:
        exists = Path(path).is_file()
    except OSError:
        exists = False
    return {**stored, "path": path, "exists": exists}


def remembered(figures_dir: str | Path) -> str | None:
    """已保存且解释器仍在的项目选择。与解析器同读一份记录，不回填可能已经过期的路径。"""
    record = remembered_record(figures_dir)
    return record["path"] if record and record["exists"] else None


def remembered_overlay(figures_dir: str | Path, python: str | None = None) -> dict | None:
    """项目记录里随解释器一起记着的叠加环境（`rootenv.valid_spec` 规整过的），没有回 None。

    `python` 给了就要求它与记录里的解释器是同一个（记录换了解释器、旧叠加层就不适用）。纯读设置，不 stat 叠加层的安装根
    （起进程时 `rootenv.apply_overlay` 会核对）。"""
    stored = (config.project_settings(str(Path(figures_dir))) or {}).get(SETTINGS_KEY)
    if not isinstance(stored, dict) or stored.get("mode") == MODE_DEFAULT_CHAIN:
        return None
    spec = rootenv.valid_spec(stored.get("env_overlay"))
    if spec is None:
        return None
    if python is not None:
        rel = stored.get("python_relative")
        path = str(Path(figures_dir) / rel) if rel else (stored.get("python") or "")
        if not path or env_key(path) != env_key(python):
            return None
    return spec


def project_relative(figures_dir: str | Path, python: str) -> str:
    """解释器在项目内时的相对路径（**POSIX 形态**，`.venv/Scripts/python.exe` 在 Windows 上也是
    正斜杠）；在项目外（或算不出来）回空串。

    **绝不 `resolve()` 解释器本身**：`.venv/bin/python` 在 POSIX 上就是一条
    指向基础解释器的软链接（`/opt/homebrew/.../python3.13`），跟着它走的话
    每一个项目 venv 都会被判成「在项目外」，于是持久化的永远是绝对路径——
    项目一挪地方，记住的决策当场失效。这里要的是**布局意义上**的相对位置。

    统一 POSIX：它进公开投影（准备计划 / 依赖门 / offer 的目标）与项目设置，跨平台要长一个样、
    计划的身份不随 OS 变（U01 / U03 的公开投影同一纪律）；读回来时 `Path(root) / rel` 在 Windows
    上照样认正斜杠。
    """
    try:
        rel = os.path.relpath(os.path.abspath(str(python)), os.path.abspath(str(figures_dir)))
    except (OSError, ValueError):
        return ""
    if os.path.isabs(rel) or rel.split(os.sep)[0] == os.pardir:
        return ""
    return Path(rel).as_posix()


#: 项目环境决策的写入互斥（`remember` / `remember_default` 全程持有，可重入）。`only_if` 的判断与写入
#: 在同一把锁里：「先看记录允不允许、再写」分两步的话，两步之间用户的显式选择可以落地，随后被一条
#: 自动决策盖掉（Codex #562 同形清扫）。
_decision_lock = threading.RLock()


def record_allows_auto_adopt(record: dict | None) -> bool:
    """项目记录这一半的「可以替用户自动换解释器」：没记过，或记着的是机器替用户挑的（`automatic=True`）。
    用户为本项目挑过（`automatic=False`）/ 明确选回默认链条（`mode=default`）就不碰（ADR 0079 §四）。

    跑前的门（`deprepair._auto_adopt`）与运行后缺包的接手（`pool.try_project_env`）共用这一份，并都当
    `remember(only_if=…)` 在写入锁里再判一次。"""
    return record is None or (
        record.get("mode") != MODE_DEFAULT_CHAIN and bool(record.get("automatic", False))
    )


def remember(
    figures_dir: str | Path,
    python: str,
    *,
    automatic: bool,
    trigger: str = "",
    module: str = "",
    health: dict | None = None,
    only_if=None,
    env_overlay: dict | None = None,
    checked_generation: str | None = None,
) -> bool:
    """把这个项目的解释器选择写入项目设置，返回是否保存成功。

    `env_overlay`（`rootenv.overlay_spec`）：解释器要带着叠加环境才跑得了这个脚本（ROOT）——一并持久化，
    `pool.worker_env` 起 worker 时叠上；不给 = 清掉先前记着的叠加层（换了解释器就不该再带旧的）。

    `checked_generation`：明确采用时写入实际通过体检的环境代。不能在体检后重新认领路径上的新环境。

    `only_if(record)`：给了就在写入锁里拿此刻的 `remembered_record()` 问一次，False 就不写（回 False）。
    项目设置写不进去（数据目录只读 / 满）同样回 False：`resolve_worker_python()` 读的是持久化的记录，
    没写进去的决策**不生效**——自动采用的调用方据此不当它成功（不然会作废会话、在原来的解释器里把
    用户脚本白跑一遍，Codex #713）。

    **绝不写全局 `worker.python` 设置**：那会让 A 项目找到的 `.venv` 变成
    B 项目的渲染环境——两个项目各有各的环境正是本轮要解决的事。
    """
    with _decision_lock:
        if only_if is not None and not only_if(remembered_record(figures_dir)):
            return False
        return _remember(
            figures_dir, python, automatic, trigger, module, health, env_overlay, checked_generation
        )


def _remember(
    figures_dir,
    python,
    automatic,
    trigger,
    module,
    health,
    env_overlay=None,
    checked_generation=None,
) -> bool:
    root = Path(figures_dir)
    payload = {"automatic": bool(automatic), "trigger": trigger or "", "module": module or ""}
    # 把体检当时的事实一并存下来：诊断包要回答「为什么用了这个 Python」，
    # 而生成诊断包时**不该**再去起一个解释器问一遍（那要几十秒，用户点的是
    # 「导出诊断包」不是「重新体检」）。
    for key in ("python_version", "matplotlib_version", "support"):
        if (health or {}).get(key):
            payload[key] = str(health[key])
    spec = rootenv.valid_spec(env_overlay)
    if spec is not None:
        payload["env_overlay"] = spec
    generation = (
        checked_generation if checked_generation is not None else environment_generation(python)
    )
    if generation:
        # 采用时的环境代：解析解释器时对一遍，同一路径被重建就要重新确认（ADR 0114 §四）
        payload["generation"] = generation
    rel = project_relative(root, python)
    if rel:
        payload["python_relative"] = rel
    else:
        # 用户显式挑的项目外解释器（conda 环境）——它本来就不跟着项目走。
        payload["python"] = str(python)
    try:
        config.set_project_settings(str(root), {SETTINGS_KEY: payload})
    except OSError as exc:  # 配置目录只读/满：记不住不该让渲染失败
        LOG.warning("项目环境决策未能持久化: %s", exc)
        return False
    return True


#: 「这个项目明确用默认链条（内置 / 自身 / 系统）」的记录形状：`mode == "default"`。
#: 与「没记住过」分开（U03，FO-013）：没记住过 → 首开会发现并采用项目 venv；用户明确
#: 选回默认链条之后不许再被自动发现盖掉。
MODE_DEFAULT_CHAIN = "default"


def remember_default(figures_dir: str | Path) -> bool:
    """记住「这个项目明确用默认链条」（用户在设置里清掉项目环境时）——不是 `forget()`：
    忘了等于没决定过，下一次首开又会把 venv 找出来。"""
    key = _key(figures_dir)
    with _decision_lock:
        try:
            config.set_project_settings(
                str(Path(figures_dir)),
                {
                    SETTINGS_KEY: {
                        "mode": MODE_DEFAULT_CHAIN,
                        "automatic": False,
                        "trigger": "user_selected",
                    }
                },
            )
        except OSError as exc:
            LOG.warning("项目环境决策未能持久化: %s", exc)
            return False
        with _lock:
            _first_open.pop(key, None)
        return True


def uses_default_chain(figures_dir: str | Path) -> bool:
    """用户明确为这个项目选了默认链条（`remember_default()`）。"""
    stored = (config.project_settings(str(Path(figures_dir))) or {}).get(SETTINGS_KEY)
    return isinstance(stored, dict) and stored.get("mode") == MODE_DEFAULT_CHAIN


class _DecisionChanged(Exception):
    """体检期间有新的项目选择。中止这次设置事务，连原样写回也不做。"""


def forget(figures_dir: str | Path, *, expected: dict | None = None) -> bool:
    """清掉项目环境决策。作废只认当初检查的记录，用户选回默认走 remember_default。"""
    key = _key(figures_dir)
    root = str(Path(figures_dir))

    def clear(settings: dict) -> dict:
        if expected is not None and _as_record(figures_dir, settings.get(SETTINGS_KEY)) != expected:
            raise _DecisionChanged
        return {SETTINGS_KEY: None}

    with _decision_lock:
        try:
            config.update_project_settings(root, clear)
        except _DecisionChanged:
            return False
        except OSError as exc:
            LOG.warning("项目环境决策未能清除: %s", exc)
            return False
        with _lock:
            _first_open.pop(key, None)
            for k in [k for k in _attempted if k[0] == key]:
                _attempted.discard(k)
        return True


#: `reset_cache()` 顺带调用的清理函数（别的模块的、与「重新判断环境」同生共死的缓存）
RESET_HOOKS: list = []


def reset_cache(figures_dir: str | Path | None = None) -> None:
    """丢弃进程内解析缓存（改了设置、装完环境、测试之间）。"""
    key = _key(figures_dir) if figures_dir is not None else None
    with _lock:
        # 系统解释器的体检结果不分项目（同一台机器同一个解释器），任何一次
        # 重置都清：用户点「重试」多半是刚装了什么，旧结论正是他要推翻的。
        _system_probe_cache.clear()
    # 用户环境的发现与体检（ADR 0079）同理：终端配置、装过的包都可能刚变。`userenvs` 在 import 时
    # 把自己登记进来（本模块不 import 它：它要 import 本模块的体检）
    for hook in list(RESET_HOOKS):
        hook()
    with _lock:
        if key is None:
            _attempted.clear()
            _first_open.clear()
        else:
            _first_open.pop(key, None)
            for k in [k for k in _attempted if k[0] == key]:
                _attempted.discard(k)


def mark_attempted(figures_dir: str | Path, script: str) -> bool:
    """登记「这一对已经自动切换过一次」；已经登记过回 False。

    重试上限的实现面。用户手动点重试会调 `reset_cache()`，于是可以重新来一轮。
    """
    key = (_key(figures_dir), script)
    with _lock:
        if key in _attempted:
            return False
        _attempted.add(key)
        return True


def resolve_for_missing_dependency(
    figures_dir: str | Path,
    script: str,
    module: str,
    *,
    system_candidates: list[tuple[str, str]] | None = None,
    exclude_python: str = "",
) -> dict:
    """内置环境缺 `module` 时，看看这个项目自己的 venv 能不能顶上。

    回 `{"ok": True, "python": …, "venv": …, "health": {…}}`，或
    `{"ok": False, "code": …, …}`（code 见模块头）。**只做判断不改状态**：
    记住决策与作废 worker 由 `pool` 完成——那边才是解释器决策的权威。

    venv 那一层没成（找不到 / 也缺包 / 不合格）时，`system_candidates` 给了
    就再把这台机器上已有的解释器体检一遍，结果挂在失败结构的 `system` 键上
    （ADR 0044）。**`ok` 仍是 False**：本函数只判断；自动采用其中一条是 `pool.try_project_env` 的决定
    （ADR 0107，判据 `auto_adoptable_system_candidate`），否则它只是修复面板上的候选。
    `exclude_python` 是刚报缺包的那个解释器，不再体检。
    """
    outcome = _resolve_project_venv(figures_dir, script, module)
    if outcome.get("ok"):
        return outcome
    if system_candidates:
        outcome["system"] = probe_system_candidates(
            system_candidates, module, exclude=exclude_python
        )
    return outcome


def _resolve_project_venv(figures_dir: str | Path, script: str, module: str) -> dict:
    """venv 那一层：发现 → 体检 → 第一个健康的就采用。"""
    candidates = discover(figures_dir, script)
    if not candidates:
        return {"ok": False, "code": ERROR_NOT_FOUND, "module": module}
    healthy: list[dict] = []
    failures: list[dict] = []
    for venv in candidates:
        python = interpreter_of(venv, root=figures_dir)
        if not python:
            continue
        health = probe_environment(python, module)
        health["venv"] = venv
        if health.get("ok"):
            healthy.append(health)
            # 第一个健康的就够了：候选已经按「离脚本最近」排好，继续体检
            # 剩下的只是白白多起几个解释器（每个最多 60s）。
            break
        failures.append(health)
    if not healthy:
        # 全都不健康：把**最靠前那个**的失败原因交出去（它是我们本来会选的
        # 那个，对用户最有解释力），而不是笼统一句「没有可用环境」。
        first = failures[0] if failures else {"code": ERROR_NOT_FOUND}
        return {
            "ok": False,
            "code": first.get("code", ERROR_UNUSABLE),
            "module": module,
            "health": first,
            "venv": first.get("venv", ""),
            "candidates": candidates,
        }
    best = healthy[0]
    return {
        "ok": True,
        "python": best["python"],
        "venv": best["venv"],
        "health": best,
        "module": module,
        "candidates": candidates,
    }


#: 首开发现的结果缓存：项目键 → (结果结构, 体检过的每条解释器的指纹)（`first_open_candidate()`）。
#: 同一进程里同一个项目只做一次发现 + 体检；`reset_cache()` 一并清掉。指纹对不上（同一路径上的
#: venv 被重建 / 换了 Python）就当没做过——结论与它成立的前提放在同一个值里，不分两张表。
_first_open: dict[str, tuple[dict, tuple]] = {}


def _outcome_fingerprint(outcome: dict) -> tuple:
    pythons = [e.get("python", "") for e in outcome.get("rejected") or []]
    if outcome.get("ok"):
        pythons.append(outcome.get("python", ""))
    # 带启动上下文（`launcher.context_key`）：conda install / 改 activate.d 不动解释器文件，但激活后的结论变了（P09）
    return tuple((p, interpreter_fingerprint(p), launcher.context_key(p)) for p in pythons if p)


def cached_first_open(figures_dir: str | Path) -> dict | None:
    """这个项目首开发现的结果（只读缓存；没做过、或体检过的解释器已在原路径上被替换，回 None）。"""
    key = _key(figures_dir)
    with _lock:
        cached = _first_open.get(key)
    if cached is None:
        return None
    outcome, fingerprint = cached
    if _outcome_fingerprint(outcome) != fingerprint:
        return None
    return outcome


#: 运行后缺包、自动接手时记进项目设置的 trigger（项目 venv 那一层与 ADR 0107 的系统解释器那一层同一个：
#: 触发的事件是同一件——「此刻的解释器跑脚本时报了缺包」；接手的是哪一种由 `pool.remembered_source` 分）
TRIGGER_MISSING_DEPENDENCY = "missing_dependency"

#: 首开自动采用项目 venv 时记进项目设置的 trigger（与 `missing_dependency` 分开：那条是
#: 「内置跑错一次之后接手」，这条是「一次都没跑错、开门就选对」）。
TRIGGER_FIRST_OPEN = "first_open"

#: 用户在环境建议上点「使用」时记进项目设置的 trigger（ADR 0114）：采用的是 `envadvice.recommend()` 列出的候选
TRIGGER_RECOMMENDED = "recommended"

#: 自动检测替用户采用时记进项目设置的 trigger（`detect` 模式，ADR 0114 §六）：检测过「能跑这个脚本」才记
TRIGGER_AUTO_DETECTED = "auto_detected"


def first_open_candidate(figures_dir: str | Path, script: str | None = None) -> dict:
    """首次科学执行**之前**：这个项目自己带的 venv 里有没有一条健康的解释器（U03，ADR 0057）。

    与 `_resolve_project_venv()`（缺包之后的接手）同一条发现 + 体检链，差别只有两点：
    这里**不带 `module`**（还没跑过，不知道缺什么；体检的是「能不能起 Tavotto 的 worker」），
    以及结果按项目缓存（每个进程每个项目一次）。回：

        {"ok": True,  "python": …, "venv": …, "health": {…}, "rejected": [...]}
        {"ok": False, "code": ERROR_NOT_FOUND | 第一个候选的失败码, "rejected": [...], "candidates": [...]}

    `rejected` 是体检过而没采用的（各带 `code` / `python_version` / `support`），准备计划
    把它们如实写出来——「项目里有个 .venv 但 Python 3.9 不在支持范围」比一句「用了系统
    Python」有解释力。**只做发现与体检，不做决策**：谁压过谁仍归 `pool.resolve_worker_python`。
    """
    key = _key(figures_dir)
    cached = cached_first_open(figures_dir)
    if cached is not None:
        return cached
    candidates = discover(figures_dir, script)
    rejected: list[dict] = []
    chosen: dict | None = None
    # 指纹在体检**之前**量：体检途中被替换的话，下一次比对就对不上、重新体检
    probed: list[tuple[str, tuple, str]] = []
    for venv in candidates:
        python = interpreter_of(venv, root=figures_dir)
        if not python:
            continue
        probed.append((python, interpreter_fingerprint(python), launcher.context_key(python)))
        health = probe_environment(python)
        entry = {
            "venv": venv,
            "python": python,
            "ok": bool(health.get("ok")),
            "code": health.get("code", ""),
            "support": health.get("support", ""),
            "python_version": health.get("python_version", ""),
            "matplotlib_version": health.get("matplotlib_version") or "",
        }
        if health.get("ok"):
            chosen = {"python": python, "venv": venv, "health": health}
            break  # 第一个健康的就够（候选按「离脚本最近」排好）
        rejected.append(entry)
    if chosen is not None:
        outcome = {"ok": True, **chosen, "rejected": rejected, "candidates": candidates}
    else:
        code = rejected[0]["code"] if rejected else ERROR_NOT_FOUND
        outcome = {"ok": False, "code": code, "rejected": rejected, "candidates": candidates}
    if not any(launcher.is_unavailable(e) for e in rejected):  # 激活取环境失败是瞬时的：不缓存
        with _lock:
            _first_open[key] = (outcome, tuple(probed))
    return outcome


def state(figures_dir: str | Path, *, snapshot: DecisionSnapshot | None = None) -> dict:
    """这个项目当前的环境决策（给环境状态 API 与诊断包）。

    只读已记住的东西，**不做任何体检**（那要起子进程）：界面刷新不该为了
    贴个版本号卡住。
    """
    record = remembered_record(figures_dir, snapshot=snapshot)
    stored = record or {}
    python = stored.get("path") if stored.get("exists") else None
    out = {
        "python": python or "",
        "automatic": bool(stored.get("automatic")),
        "trigger": stored.get("trigger") or "",
        "module": stored.get("module") or "",
        "python_version": stored.get("python_version") or "",
        "matplotlib_version": stored.get("matplotlib_version") or "",
        "support": stored.get("support") or "",
        "consent": consent_of(record),
    }
    if python:
        out["python_relative"] = project_relative(figures_dir, python)
        # 解释器带着的叠加环境（ROOT，ADR 0079 修订）：只读事实，**只给种类 / 版本 / 标签，不带安装路径**（ADR 0053 §二：
        # 公开投影不带机器路径）。没有叠加 = 不出现这个键
        overlay = rootenv.valid_spec(stored.get("env_overlay"))
        if overlay is not None:
            out["env_overlay"] = {
                "kind": overlay.get("kind", ""),
                "version": overlay.get("version", ""),
                "label": rootenv.label_of(overlay),
            }
    return out
