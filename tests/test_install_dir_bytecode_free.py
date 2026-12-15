"""安装目录里一个 `.pyc` 都不许出现：从安装目录执行引擎代码的每一个子进程入口（QA REL-01-B1）。

根 AGENTS.md 的不变量：运行时可写数据一律走 `config.data_dir()`，**不往包目录 / 安装目录写任何
东西**——macOS 上往签过名的 `.app` 里写一个 `__pycache__`，`codesign --verify` 当场失败，下次
启动 Gatekeeper 报「应用已损坏」。内置 runtime 那条路由 `runtime.child_args()` 的 `-B` 看着；
而**非内置解释器**（项目 .venv / 系统 / 用户配置 / `TAVOTTO_WORKER_PYTHON`）起的子进程照样执行
安装目录里的引擎源码，QA 在 0.16.0 的 `/Applications/Tavotto.app` 里数出 17 个多出来的
`engine/__pycache__/*.pyc`。

为什么不给非内置解释器一路 `-B`：那是用户环境的地盘。`-B` 关的是**整个进程**的字节码写入——
uv 建的 venv 默认不预编译，一路开着，numpy / matplotlib 每次冷启动都要从源码重编
（`test_bundled_runtime.test_only_the_bundled_runtime_gets_b_flag` 钉着这条）。safe worker 只在
**解释器启动期** `-B`（#736：挡住 site 初始化时 import 的项目代码），worker.py 第一段装好项目守卫
就放开（`runtime.worker_args` / `worker._startup_bytecode_guard`）；native bridge 明令解释器不加任何
标志（`execspec.bridge_argv`）。所以挡的位置在**装载引擎代码的那一段**：
`sys.dont_write_bytecode` 只在 Tavotto 自己的模块装载窗口里打开，装完还原——
项目外的用户模块照常缓存（下面每条都带这一侧的对照断言，两条边一起钉）。safe worker 另外
不往**用户项目目录**里写字节码（2026-09-28 Windows 实测，`worker._suppress_project_bytecode`），
项目里的 `.venv` 不算项目源码；native bridge 与 `python fig.py` 逐字相同，项目内模块照常缓存。

入口清单（每条一个用例；新增一个「用户解释器执行安装目录里的引擎代码」的入口就要在这里加一条）：

* safe worker（`worker.py`，Python 池 / workerd / `deprepair.worker_self_test` 共用 `worker_argv`）
* 环境体检（`projectenv.probe_environment`：按文件执行 `worker.py`——QA 复核里那个来历不明的
  `worker.cpython-313.pyc` 就是它写的）
* 目标解释器静态分析（`discover.analyze_in_interpreter`：`from tavotto.engine import discover`）
* native bridge runner（`bridge_runner.py`：两阶段装载引擎模块）

做法：把 `src/tavotto` 拷进一个模拟的安装目录（不带任何 `__pycache__`），用有 matplotlib 的
**非内置**解释器、以产品自己的 argv 形状真跑一次，然后数安装目录里的 `.pyc`。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from support import bridgekit, windows_temp
from tavotto.engine import discover, execspec, pool, projectenv, runtime

SRC_PKG = Path(projectenv.__file__).resolve().parents[1]  # …/src/tavotto

try:
    USER_PYTHON = pool.find_worker_python()
except pool.WorkerError:  # pragma: no cover - 取决于开发机
    USER_PYTHON = None

pytestmark = pytest.mark.skipif(
    USER_PYTHON is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

#: 会把「写不写字节码」从外面决定掉的变量：用例要量的是产品自己的行为，一律摘掉。
_BYTECODE_ENV = ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PYTHONPATH")


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _BYTECODE_ENV}
    env["MPLBACKEND"] = "Agg"
    return env


def _pycs(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*.pyc"))


def _copy_install(folder: Path) -> Path:
    root = folder / "_internal"
    root.mkdir(parents=True)
    shutil.copytree(
        SRC_PKG,
        root / "tavotto",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "web"),
    )
    return root


@pytest.fixture(scope="module")
def _windows_install() -> Iterator[Path | None]:
    # WinLab 刚拷完的资源还可能被 Windows 占用。像真实安装一样只铺一次包，
    # 各个入口用独立进程和项目，逐个检查安装目录，最后统一回收。
    if os.name != "nt":
        yield None
        return
    with windows_temp.python_tree("ti") as folder:
        yield _copy_install(folder)


@pytest.fixture
def install(_windows_install, tmp_path) -> Path:
    """每个用例都先检查模拟安装目录干净，子进程退出后仍然逐例验证。"""
    root = _windows_install or _copy_install(tmp_path / "Fake.app" / "Contents" / "Resources")
    assert _pycs(root) == [], "前提：启动子进程前安装目录是干净的"
    return root


def test_python_tree_cleanup_waits_only_for_transient_windows_sharing_locks(monkeypatch, tmp_path):
    original = shutil.rmtree
    calls = []
    delays = []
    failures = [32, 33]

    def blocked(path):
        calls.append(path)
        if failures:
            error = PermissionError("busy")
            error.winerror = failures.pop(0)
            raise error
        original(path)

    with monkeypatch.context() as patch:
        patch.setattr(windows_temp.tempfile, "tempdir", str(tmp_path))
        patch.setattr(windows_temp.shutil, "rmtree", blocked)
        patch.setattr(windows_temp.time, "sleep", delays.append)
        with windows_temp.python_tree("ok") as first:
            (first / "probe").touch()
        assert not first.exists() and calls == [first] * 3
        failures[:] = [5]
        with pytest.raises(PermissionError), windows_temp.python_tree("denied") as denied:
            pass
        assert calls.count(denied) == 1
        failures[:] = [32] * 20
        with pytest.raises(PermissionError), windows_temp.python_tree("busy") as busy:
            pass
        assert calls.count(busy) == 11 and sum(delays[2:]) == pytest.approx(2.75)
    original(denied)
    original(busy)


@pytest.fixture
def project(tmp_path) -> Path:
    """用户项目：脚本 import 同目录的一个本地模块——对照侧看的就是它的缓存还在不在。"""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "helper.py").write_text("VALUE = 3\n", encoding="utf-8")
    (proj / "fig.py").write_text(
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "import helper\n"
        "fig, ax = plt.subplots()\n"
        "ax.plot([0, 1], [0, helper.VALUE])\n"
        "fig.savefig('fig.pdf')\n",
        encoding="utf-8",
    )
    return proj


def _assert_user_side_still_cached(proj: Path) -> None:
    """另一条边：用户自己的模块照常写字节码——挡的只是 Tavotto 的装载窗口，不是整个进程。"""
    cached = [p.name for p in (proj / "__pycache__").glob("helper.*.pyc")]
    assert cached, "用户模块的字节码缓存被一起关掉了（等于给用户解释器偷偷加了 -B）"


def _run_safe_worker(python, install: Path, proj: Path, entry: str, tmp_path, env) -> None:
    """以产品自己的 argv 形状（`worker_argv` + `runtime.worker_args`：非内置解释器只在启动期 `-B`，
    带 `-X` 标记让 worker 装好项目守卫后放开，#736）真 build 一次 `fig_data.py`。"""
    out_dir, sandbox = tmp_path / f"out-{entry}", tmp_path / f"sandbox-{entry}"
    out_dir.mkdir()
    sandbox.mkdir()
    spec = execspec.safe_spec(
        "fig_data.py", str(proj), entry, interpreter=python, sandbox=str(sandbox)
    )
    argv = execspec.worker_argv(
        spec,
        worker_py=install / "tavotto" / "engine" / "worker.py",
        out_dir=out_dir,
        runtime_args=runtime.worker_args(bundled=False),
    )
    proc = subprocess.run(
        argv,
        input='{"cmd": "build"}\n{"cmd": "shutdown"}\n',
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
        check=False,
    )
    resps = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    assert any(r.get("ok") and r.get("stems") for r in resps), (proc.stdout, proc.stderr[-2000:])


def _data_project(root: Path, *, extra_import: str) -> Path:
    """`fig_data.py` 两种 entry 都能跑：`main()` 画图，按 `__main__` 跑时模块末尾自己调它。
    它 import 项目里的 `helper`，外加 `extra_import` 那一个项目外（或 venv 里）的模块。"""
    root.mkdir()
    (root / "helper.py").write_text("VALUE = 3\n", encoding="utf-8")
    (root / "fig_data.py").write_text(
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "import helper\n"
        f"import {extra_import}\n"
        "def main():\n"
        "    fig, ax = plt.subplots()\n"
        "    ax.plot([0, 1], [0, helper.VALUE])\n"
        "    fig.savefig('fig_data.pdf')\n"
        "if __name__ == '__main__':\n"
        "    main()\n",
        encoding="utf-8",
    )
    return root


@pytest.mark.parametrize("entry", ["main", "__main__"])
def test_safe_worker_writes_no_bytecode_into_the_install_dir_or_the_project(
    install, tmp_path, entry
):
    """非内置解释器起 safe worker（系统 / 受管 / 项目 venv 跑的都是这一份 `worker.py`；内置 runtime
    另有 `-B`）：安装目录一个 .pyc 都没有，**用户项目目录也没有**——2026-09-28 Windows 实测，
    entry=main 时脚本按模块 import，项目里多出 `__pycache__/fig_data.cpython-312.pyc`，而
    `python fig_data.py` 从不写它；它 import 的项目内模块同样不写。

    对照（另一条边）：项目**外**的模块照常写字节码——挡的是项目目录，不是整个进程（等于偷偷加
    `-B` 的话，没预编译的用户环境每次冷启动都要重编科学栈）。"""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitehelper.py").write_text("OFFSET = 1\n", encoding="utf-8")
    proj = _data_project(tmp_path / "proj", extra_import="sitehelper")
    env = {**_env(), "PYTHONPATH": str(site)}
    _run_safe_worker(USER_PYTHON, install, proj, entry, tmp_path, env)
    assert _pycs(install) == []
    assert _pycs(proj) == [], "worker 往用户项目目录里写了字节码"
    assert list((site / "__pycache__").glob("sitehelper.*.pyc")), (
        "项目外的模块也不缓存了（整个进程的字节码写入被关掉）"
    )


def test_project_code_imported_at_interpreter_startup_writes_no_bytecode(install, tmp_path):
    """#736：项目目录本来就在 PYTHONPATH 上、项目里有 `sitecustomize.py`（它再 import 一个项目模块）——
    这些代码在解释器启动、site 初始化阶段就被 import，早于 worker 的任何一行。项目里照样一个 .pyc
    都没有；项目外的模块照常缓存（放开字节码写入的那一步没有漏）。

    sitecustomize 还挂一个 import 钩子：worker import matplotlib 时（worker.py 放开字节码之后、`build()`
    之前）再 import 项目里的 `lateproj`——量的是守卫在放开的那一刻就已经装好，不是等到 `build()`。

    对照先证明传感器是活的：同一个解释器、同样的环境、不带 `-B` 跑一句 `import matplotlib`，项目里
    就会出现三个模块的 .pyc——量「没有」之前先证明「会有」。"""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitehelper.py").write_text("OFFSET = 1\n", encoding="utf-8")
    proj = _data_project(tmp_path / "proj", extra_import="sitehelper")
    (proj / "startuphelper.py").write_text("READY = True\n", encoding="utf-8")
    (proj / "lateproj.py").write_text("LATE = True\n", encoding="utf-8")
    (proj / "sitecustomize.py").write_text(
        "import sys\n"
        "import startuphelper\n"
        "class _Late:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'matplotlib' and 'lateproj' not in sys.modules:\n"
        "            import lateproj\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Late())\n",
        encoding="utf-8",
    )
    env = {**_env(), "PYTHONPATH": os.pathsep.join([str(proj), str(site)])}

    subprocess.run([USER_PYTHON, "-c", "import matplotlib"], env=env, check=True, timeout=120)
    control = _pycs(proj)
    for name in ("sitecustomize", "startuphelper", "lateproj"):
        assert [p for p in control if name in p], f"传感器 {name} 没生效：{control}"
    shutil.rmtree(proj / "__pycache__")

    _run_safe_worker(USER_PYTHON, install, proj, "main", tmp_path, env)
    assert _pycs(proj) == [], "解释器启动期 import 的项目代码在项目里写了字节码"
    assert _pycs(install) == []
    assert list((site / "__pycache__").glob("sitehelper.*.pyc")), (
        "项目外的模块也不缓存了（启动期的 -B 没有放开）"
    )


def test_the_startup_marker_is_one_name_on_both_sides():
    """`runtime.WORKER_BYTECODE_XOPTION`（spawn 侧加的 `-X` 标记）与 worker.py 认的那个名字相同——worker 只在
    子进程里跑、不 import runtime，名字是抄过去的。读 AST 里的赋值，不数子串。"""
    import ast

    tree = ast.parse((SRC_PKG / "engine" / "worker.py").read_text(encoding="utf-8"))
    for name, expected in (
        ("_STARTUP_BYTECODE_XOPTION", runtime.WORKER_BYTECODE_XOPTION),
        ("_CORETEXT_XOPTION", runtime.WORKER_CORETEXT_XOPTION),
    ):
        values = [
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == name for t in node.targets)
            and isinstance(node.value, ast.Constant)
        ]
        assert values == [expected]
    assert runtime.worker_args(bundled=False) == ["-B", "-X", runtime.WORKER_BYTECODE_XOPTION]
    extra = ["-X", runtime.WORKER_CORETEXT_XOPTION] if sys.platform == "darwin" else []
    assert runtime.worker_args(bundled=True) == runtime.child_args() + extra
    assert runtime.WORKER_CORETEXT_XOPTION not in runtime.child_args()
    assert runtime.WORKER_BYTECODE_XOPTION not in runtime.child_args()


def _capture(argv: list[str]) -> str:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        env=_env(),
        timeout=120,
    ).stdout.strip()


def test_a_venv_inside_the_project_still_caches_its_own_packages(install, tmp_path):
    """「项目目录」的判据不吞掉项目根里的 `.venv`（常态）：那是用户的环境，里面的包照常缓存；
    项目源码照样不写。"""
    proj = _data_project(tmp_path / "proj", extra_import="venvmod")
    venv = proj / ".venv"
    subprocess.run(
        [USER_PYTHON, "-m", "venv", "--without-pip", str(venv)],
        check=True,
        env=_env(),
        timeout=120,
    )
    py = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    site = Path(_capture([py, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"]))
    host_site = _capture(
        [
            USER_PYTHON,
            "-c",
            "import matplotlib, os; print(os.path.dirname(os.path.dirname(matplotlib.__file__)))",
        ]
    )
    # 科学栈借宿主的（.pth），venv 自己的 site-packages 里另放一个模块
    (site / "host.pth").write_text(host_site + "\n", encoding="utf-8")
    (site / "venvmod.py").write_text("X = 1\n", encoding="utf-8")
    _run_safe_worker(py, install, proj, "main", tmp_path, _env())
    pycs = _pycs(proj)
    assert [p for p in pycs if "venvmod" in p], pycs
    assert [p for p in pycs if not p.startswith(".venv")] == [], pycs


def test_a_project_inside_the_interpreter_prefix_is_still_project_source(install, tmp_path):
    """反过来的包含（Codex #717）：项目放在解释器前缀**之下**（Conda 环境目录里、`/usr/local` 下）。豁免只给
    项目里面的解释器前缀，包住项目的前缀不算——项目源码照样不写字节码。"""
    env_dir = tmp_path / "env"
    subprocess.run(
        [USER_PYTHON, "-m", "venv", "--without-pip", str(env_dir)],
        check=True,
        env=_env(),
        timeout=120,
    )
    py = str(env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    site = Path(_capture([py, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"]))
    host_site = _capture(
        [
            USER_PYTHON,
            "-c",
            "import matplotlib, os; print(os.path.dirname(os.path.dirname(matplotlib.__file__)))",
        ]
    )
    (site / "host.pth").write_text(host_site + "\n", encoding="utf-8")
    proj = _data_project(env_dir / "proj", extra_import="json")
    _run_safe_worker(py, install, proj, "main", tmp_path, _env())
    assert _pycs(proj) == [], "项目放在解释器前缀之下时，项目源码被当成环境写了字节码"


def test_a_venv_created_at_the_project_root_does_not_exempt_the_project(install, tmp_path):
    """`python -m venv .`：解释器前缀**就是**项目根（Codex #717）。豁免只认包目录——venv 自己 site-packages 里的
    模块照常缓存，项目源码照样不写。"""
    proj = _data_project(tmp_path / "proj", extra_import="venvmod")
    subprocess.run(
        [USER_PYTHON, "-m", "venv", "--without-pip", str(proj)],
        check=True,
        env=_env(),
        timeout=120,
    )
    py = str(proj / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    site = Path(_capture([py, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"]))
    host_site = _capture(
        [
            USER_PYTHON,
            "-c",
            "import matplotlib, os; print(os.path.dirname(os.path.dirname(matplotlib.__file__)))",
        ]
    )
    (site / "host.pth").write_text(host_site + "\n", encoding="utf-8")
    (site / "venvmod.py").write_text("X = 1\n", encoding="utf-8")
    _run_safe_worker(py, install, proj, "main", tmp_path, _env())
    pycs = _pycs(proj)
    assert [p for p in pycs if "venvmod" in p], pycs
    assert [p for p in pycs if "fig_data" in p or "helper" in p] == [], pycs


def test_a_project_sysconfig_module_does_not_shadow_the_workers(tmp_path, monkeypatch):
    """项目里有自己的 `sysconfig.py`（Codex #717）：`_suppress_project_bytecode` 装在项目目录进 `sys.path`
    之后，此时再 `import sysconfig` 会拿到用户的模块（标准库那份没被缓存时），build 当场失败、还会在守卫装好
    之前执行用户代码。worker 用的必须是模块层先拿住的标准库那一份。"""
    from importlib.machinery import SourceFileLoader

    from tavotto.engine import worker

    (tmp_path / "sysconfig.py").write_text(
        "raise RuntimeError('用户的 sysconfig')\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "sysconfig")  # 标准库那份没被缓存的情形
    monkeypatch.setattr(SourceFileLoader, "set_data", SourceFileLoader.set_data)  # 用完还原
    # `sysconfig.get_paths()` 首次调用会惰性 import `_sysconfigdata_*`：装守卫时一律不许再问它（包目录在
    # worker 模块加载时、项目目录进 sys.path 之前就算好了）
    monkeypatch.setattr(worker.sysconfig, "get_paths", lambda *a, **k: 1 / 0)
    worker._suppress_project_bytecode((str(tmp_path),))
    assert worker._INTERPRETER_PACKAGE_DIRS


def test_the_environment_probe_writes_no_bytecode_into_the_install_dir(install, monkeypatch):
    """体检按文件执行 `worker.py`（`spec_from_file_location`）——SourceFileLoader 会把
    `engine/__pycache__/worker.cpython-3xx.pyc` 写在源码旁边，这正是 QA 复核里那一个。"""
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setattr(projectenv, "ENGINE_DIR", install / "tavotto" / "engine")
    info = projectenv.probe_environment(USER_PYTHON)
    assert info["ok"] is True and info["tavotto_worker_ok"] is True, info
    assert _pycs(install) == []


def test_target_interpreter_analysis_writes_no_bytecode_into_the_install_dir(install, project):
    """`analyze_in_interpreter` 在目标解释器里 `from tavotto.engine import discover`。
    引擎目录由 `Path(__file__)` 定死，这里用同一份 `_TARGET_SRC`、同一组解释器参数跑拷贝。"""
    proc = subprocess.run(
        [
            USER_PYTHON,
            *discover.TARGET_PARSE_ARGS,
            "-c",
            discover._TARGET_SRC,
            str(install / "tavotto" / "engine"),
            str(project / "fig.py"),
            str(project),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_env(),
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "info" in json.loads(proc.stdout)
    assert _pycs(install) == []


def test_native_bridge_runner_writes_no_bytecode_into_the_install_dir(install, project, tmp_path):
    """native 档：解释器**不加任何标志**（`bridge_argv`），跑到屏障 = 两阶段引擎模块全部装完。"""
    report = tmp_path / "report.json"
    r = bridgekit.run_runner(
        USER_PYTHON,
        install / "tavotto" / "engine" / "bridge_runner.py",
        target=project / "fig.py",
        cwd=str(project),
        report=report,
        out_dir=tmp_path / "bridge-out",
        env=_env(),
    )
    assert r.returncode == 0, r.stderr[-2000:]
    assert [f["stem"] for f in json.loads(report.read_text(encoding="utf-8"))["figures"]] == ["fig"]
    assert _pycs(install) == []
    _assert_user_side_still_cached(project)
