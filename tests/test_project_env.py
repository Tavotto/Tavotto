"""Compatibility Bridge Session 7：项目 Python 环境自动发现与无感切换。

四层看护：

* **发现**：只认带 `pyvenv.cfg` 的真 venv；范围锁在项目根内（不上溯、不顺
  软链接跳出去）；同时存在多个时的优先级是确定的，不是随机的。
* **体检**：真的在候选解释器里跑一次——`sys.executable` / `sys.prefix` 必须
  是那个 venv 的（只断言「字符串选中了 /tmp/.venv/bin/python」证明不了任何
  事）；matplotlib 与缺的那个模块分别确认；**project venv 不需要安装 Tavotto
  本体也能起 worker**。
* **切换**：整个解释器为单位，绝不混装 site-packages；worker 身份包含解释器；
  热态 / 干净重放 / 导出用同一个；项目之间互不串环境；用户显式选择压过自动。
* **边界**：只有 `missing_dependency` 触发；一次最多自动切一次；不装任何东西。

真 venv 用例**不联网**：从当前 worker 解释器建一个 venv，matplotlib 就用宿主
那份（`support.venvfixture` 负责——夹具不用 `--system-site-packages`（它继承的是
**base 解释器**，还会执行宿主的 `.pth` 启动钩子，#1935），而是显式把宿主自己的
site-packages 接进来，见 #225）；要「这个环境里有而别处没有」的包时，往它自己的 site-packages 里写
一个纯 Python 的 fixture 模块。
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from support import venvfixture
from tavotto.engine import (
    config as engine_config,
    envlease,
    execspec,
    pool as engine_pool,
    projectenv,
)

try:
    WORKER_PY = engine_pool.find_worker_python()
except engine_pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

#: 只在测试建出来的 venv 里存在的纯 Python 包。名字刻意不像任何真包——
#: 它必须在宿主解释器里 import 不到，否则整组 fallback 用例会假绿。
FIXTURE_MODULE = "tavotto_probe_fixture"

SCRIPT = f"""\
import {FIXTURE_MODULE}          # 只有项目 .venv 里有
import matplotlib.pyplot as plt

fig, ax = plt.subplots()
ax.plot([1, 2, 3], [4, 5, 6])
fig.savefig("Fig1.pdf")
"""


# --------------------------------------------------------------- 工具
def fake_venv(path: Path, *, cfg: bool = True, exe: bool = True) -> Path:
    """一个**形状**上的 venv（不能执行）——发现规则的用例只关心形状。"""
    path.mkdir(parents=True, exist_ok=True)
    if cfg:
        (path / "pyvenv.cfg").write_text("home = /nowhere\n", encoding="utf-8")
    if exe:
        rel = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        exe_path = path / rel
        exe_path.parent.mkdir(parents=True, exist_ok=True)
        exe_path.write_text("", encoding="utf-8")
    return path


def real_venv(root: Path, *, name: str = ".venv", with_fixture: bool = True) -> Path:
    """在 `root` 下建一个**能执行**的 venv（创建细节见 `support.venvfixture`）。

    `with_fixture` 往它自己的 site-packages 写一个纯 Python 模块——「这个环境
    有而别处没有」这件事就是靠它成立的。
    """
    venv = venvfixture.make_project_venv(root, name, python=WORKER_PY)
    if with_fixture:
        add_fixture_module(venv)
    return venv


def add_fixture_module(venv: Path) -> Path:
    mod = venvfixture.site_packages(venv) / f"{FIXTURE_MODULE}.py"
    mod.write_text("VALUE = 42\n", encoding="utf-8")
    return mod


@pytest.fixture(autouse=True)
def _legacy_silent_adoption(monkeypatch):
    """本文件的主体是 Session 7 / ADR 0107 的**自动接手**机制——ADR 0114 把静默采用收进兼容开关保留一版
    （`TAVOTTO_ENV_ADOPTION=auto`）。默认的确认模式（只给建议、用户点一次才采用）见
    `test_environment_adoption.py`。"""
    monkeypatch.setenv("TAVOTTO_ENV_ADOPTION", "auto")


@pytest.fixture(autouse=True)
def _clean_env_state():
    """每个用例前后都把项目环境的进程缓存清干净。

    `_resolved` / `_attempted` 是模块级的：留着上一个用例的结论，下一个用例
    会在「已经切过了」的状态下开始，重试上限那条用例首当其冲变成假绿。
    """
    projectenv.reset_cache()
    engine_pool.reset_worker_python()
    yield
    projectenv.reset_cache()
    engine_pool.reset_worker_python()


# ----------------------------------------------------------- 夹具自身
# 下面三条测的是**夹具**而不是产品。它们在这里，是因为夹具的前提失效时，红的
# 是本文件里十几条看起来在测别的东西的用例（#225：14 条全红，第一条报
# `assert 'project_env_no_matplotlib' == 'project_env_module_missing'`，
# 读的人第一反应是产品坏了）。


@needs_worker
def test_the_fixture_venv_inherits_from_the_host_not_from_its_base(tmp_path):
    """宿主解释器**自己是个 venv** 时，它自己的包也要进得来。

    这就是实验室 runner 的形状：`_lab-qualification.yml` 把 Tavotto 与按
    `packaging/runtime-lock.json` 钉版的科学栈装进一个一次性 venv，pytest 与
    `WORKER_PY` 都是它，而 base（`/usr/bin/python3`）按设计不带 matplotlib。
    `--system-site-packages` 继承的是 **base** 而不是那个 venv，于是项目 venv
    里 `import matplotlib` 失败（#225）。

    marker 是 matplotlib 的**替身**：实验室 runner 上 matplotlib 正是「只在
    宿主自己的 site-packages 里、base 里没有」的那种包。这里不直接拿
    matplotlib 当尺子，是因为开发机与 GitHub runner 上 base 恰好也带着它——
    那把尺子量不到这一维，用例会恒真。
    """
    host_root = tmp_path / "host"
    host_root.mkdir()
    host = venvfixture.make_project_venv(host_root, "hostenv", python=WORKER_PY)
    host_python = venvfixture.interpreter_of(host)
    assert host_python, host
    # **只写进宿主自己的 site-packages**——base 里没有这个名字。
    (venvfixture.site_packages(host) / "tavotto_host_only_marker.py").write_text(
        "VALUE = 7\n", encoding="utf-8"
    )

    project = tmp_path / "figs"
    project.mkdir()
    venv = venvfixture.make_project_venv(project, ".venv", python=host_python)
    got = subprocess.run(
        [
            venvfixture.interpreter_of(venv),
            "-I",
            "-c",
            "import tavotto_host_only_marker as m; print(m.VALUE)",
        ],
        capture_output=True,
        text=True,
        # 失败时读的是子解释器的 traceback（Windows 上按代码页写）——不钉编码的话
        # `got.stderr` 会在这条断言真的红掉的那一刻变成空的。
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "7"


@needs_worker
def test_fixture_does_not_execute_user_site_startup_hooks(tmp_path, monkeypatch):
    """宿主用户目录的启动钩子不能泄漏进代表用户项目的夹具（#1935）。"""
    monkeypatch.setenv("PYTHONUSERBASE", str(tmp_path / "user-base"))
    monkeypatch.delenv("PYTHONNOUSERSITE", raising=False)
    probe = subprocess.run(
        [WORKER_PY, "-c", "import site; print(site.getusersitepackages())"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    user_site = Path(probe.stdout.strip())
    user_site.mkdir(parents=True)
    marker = tmp_path / "startup-hook.txt"
    (user_site / "fixture_startup_hook.pth").write_text(
        "import pathlib; pathlib.Path(" + ascii(str(marker)) + ").write_text('ran')\n",
        encoding="ascii",
    )
    project = tmp_path / "project"
    project.mkdir()
    venv = venvfixture.make_project_venv(project, python=WORKER_PY)
    control = tmp_path / "control"
    subprocess.run(
        [WORKER_PY, "-m", "venv", "--without-pip", "--system-site-packages", str(control)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    subprocess.run(
        [venvfixture.interpreter_of(control), "-c", "pass"],
        check=True,
        capture_output=True,
        timeout=120,
    )
    assert marker.is_file(), "启用系统包的对照环境必须确实执行用户目录钩子"
    marker.unlink()
    child = subprocess.run(
        [venvfixture.interpreter_of(venv), "-c", "import matplotlib; print('ready')"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert child.returncode == 0, child.stderr
    assert child.stdout.strip() == "ready"
    assert not marker.exists(), "夹具子解释器重新执行了宿主用户目录的 .pth"


def test_the_pth_is_pure_ascii_and_the_paths_live_in_utf8_source():
    """接目录这件事**拆成两个文件**，各自解决一件谁来解码的事。

    `.pth` 怎么读由目标解释器的 `site` 决定：实测 3.11 的 `site.addpackage` 用
    `encoding="locale"`，3.13 才先试 UTF-8、失败再退回 locale。路径里有非 ASCII
    （`C:\\Users\\张三`）时，写 UTF-8 和写 locale **各对一头、各错一头**，错的
    那头解出另一串字符、目录「不存在」、`site` 静默跳过。

    所以路径根本不进 `.pth`：`.pth` 只留一行纯 ASCII 的 import（ASCII 是两种
    读法的交集——Windows 的每个 ANSI 代码页与 UTF-8 都是它的超集），路径写在
    `.py` 里，而**Python 源文件的默认编码由语言规定就是 UTF-8**（PEP 3120），
    与 locale 无关。

    **判据量的是字节，不是「能不能 import」**：本机 locale 是 UTF-8，两种读法
    在这里恰好一致，import 那把尺子量不到这一维，会恒真。
    """
    dirs = ["/tmp/plain/site-packages", "/Users/张三/env/site-packages"]

    line = venvfixture._pth_line()
    assert line.encode("utf-8").isascii(), line
    assert line.startswith("import "), "不以 `import ` 开头的话 site 会把它当路径，不执行"

    # ASCII 不能是「把路径丢了」换来的：跑一遍加载器，看路径逐字还原回来。
    source = venvfixture._loader_source(dirs)
    before = list(sys.path)
    try:
        exec(compile(source, "<loader>", "exec"), {})  # noqa: S102 —— import 本模块时跑的就是它
        added = sys.path[len(before) :]
    finally:
        sys.path[:] = before
    assert added == dirs
    # 路径要**看得见**：出错时 traceback 指到的是这一行，不是一串 base64。
    assert "/Users/张三/env/site-packages" in source


@needs_worker
def test_the_fixture_grades_a_broken_premise_instead_of_blaming_the_product(tmp_path):
    """前提不成立时给**分档**结论：这些成因是不同的答案，不许合并。

    「宿主自己就没有 matplotlib」是机器/环境侧的事（夹具不装任何东西，帮不上
    忙）；「宿主有、没接进来」和「遮蔽失效」都是夹具侧的缺陷，但要改的地方
    不同；「根本没问出宿主的情况」是**「不知道」这一档**，把它并进「宿主没装」
    就是拿一次失败的观测当证据。合并成一句「环境有问题」等于把该找的人也合并了。
    """
    bare = tmp_path / "bare"
    subprocess.run(
        [WORKER_PY, "-m", "venv", "--without-pip", str(bare)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    bare_python = venvfixture.interpreter_of(bare)
    assert bare_python, bare

    # 1) 宿主自己就没有 matplotlib → 机器/环境侧
    with pytest.raises(venvfixture.VenvFixtureError) as err:
        venvfixture.verify(bare, bare_python)
    assert err.value.code == venvfixture.PREMISE_HOST_NO_MATPLOTLIB

    # 2) **同一个 venv、同一次体检**，只换一个带 matplotlib 的宿主 → 夹具侧。
    #    换的是宿主这一个变量，结论就该换一档——两档没有被合并成一句话。
    with pytest.raises(venvfixture.VenvFixtureError) as err:
        venvfixture.verify(bare, WORKER_PY)
    assert err.value.code == venvfixture.PREMISE_NOT_INHERITED

    # 3) 宿主那次探测自己就失败了 → 「不知道」是独立一档。并进 1) 的话，
    #    一次坏掉的观测会被当成「宿主没装 matplotlib」的证据。
    with pytest.raises(venvfixture.VenvFixtureError) as err:
        venvfixture.verify(bare, WORKER_PY, {"_error": "宿主探测起不来"})
    assert err.value.code == venvfixture.PREMISE_HOST_UNREADABLE

    # 4) 遮蔽失效 → 夹具侧的另一档（把替身换成一个 import 得动的模块）
    ok_root = tmp_path / "ok"
    ok_root.mkdir()
    good = venvfixture.make_project_venv(ok_root, ".venv", python=WORKER_PY)
    (venvfixture.site_packages(good) / "tavotto.py").write_text(
        "__version__ = 'not really'\n", encoding="utf-8"
    )
    with pytest.raises(venvfixture.VenvFixtureError) as err:
        venvfixture.verify(good, WORKER_PY)
    assert err.value.code == venvfixture.PREMISE_MASK_INEFFECTIVE


@needs_worker
def test_make_project_venv_never_returns_a_venv_it_has_not_verified(tmp_path, monkeypatch):
    """体检的结论要**进控制流**。

    「跑了体检」和「结论挡住了下一步」是两件事：把结论记进日志然后照样把 venv
    还回去的话，前提失效时红的仍然是十几条断言产品错误码的用例，分档白分。
    """
    boom = venvfixture.VenvFixtureError(venvfixture.PREMISE_NOT_INHERITED, "变异")
    seen: list[str] = []

    def _spy(venv, python, facts=None):
        seen.append(str(venv))
        raise boom

    monkeypatch.setattr(venvfixture, "verify", _spy)
    root = tmp_path / "p"
    root.mkdir()
    with pytest.raises(venvfixture.VenvFixtureError) as err:
        venvfixture.make_project_venv(root, ".venv", python=WORKER_PY)
    assert err.value is boom
    assert seen, "`make_project_venv` 根本没体检"


# --------------------------------------------------------------- 发现
def test_only_a_real_venv_counts(tmp_path):
    """光有目录名不算数——项目里叫 `env/` 的经常是别的东西。"""
    assert projectenv.interpreter_of(fake_venv(tmp_path / "a" / ".venv")) is not None
    # 有 pyvenv.cfg 没解释器、有解释器没 pyvenv.cfg，两种都不是可用环境
    assert projectenv.interpreter_of(fake_venv(tmp_path / "b" / ".venv", exe=False)) is None
    assert projectenv.interpreter_of(fake_venv(tmp_path / "c" / ".venv", cfg=False)) is None
    assert projectenv.interpreter_of(tmp_path / "d" / "nope") is None


def test_discovery_prefers_the_nearest_then_dotvenv(tmp_path):
    """离脚本最近的一层优先；同一层里 `.venv` > `venv` > `env`。"""
    root = tmp_path / "paper"
    (root / "src" / "plots").mkdir(parents=True)
    fake_venv(root / "env")
    fake_venv(root / "venv")
    fake_venv(root / ".venv")
    fake_venv(root / "src" / "venv")
    found = projectenv.discover(root, "src/plots/figure.py")
    assert [Path(p).relative_to(root).as_posix() for p in found] == [
        "src/venv",
        ".venv",
        "venv",
        "env",
    ]


def test_discovery_is_deterministic(tmp_path):
    """同一棵目录树问十次给同一个答案——「随机选一个」是不可诊断的。"""
    root = tmp_path / "paper"
    root.mkdir()
    for name in (".venv", "venv", "env"):
        fake_venv(root / name)
    answers = {tuple(projectenv.discover(root, "figure.py")) for _ in range(10)}
    assert len(answers) == 1


def test_discovery_never_leaves_the_project_root(tmp_path):
    """项目外的 venv 一个都不认——那是**别人的**项目。"""
    fake_venv(tmp_path / ".venv")  # 项目根的上一层
    root = tmp_path / "paper"
    root.mkdir()
    assert projectenv.discover(root, "figure.py") == []


@pytest.mark.skipif(os.name == "nt", reason="需要 POSIX 软链接语义")
def test_discovery_does_not_follow_a_symlink_out_of_the_project(tmp_path):
    """`.venv -> ~/envs/paper`：字符串看着在项目内，实体在项目外。

    按字符串前缀判就会把项目外的环境当成项目自带的——发现范围必须按
    realpath 收敛，否则「只在项目内找」这条边界形同虚设。
    """
    outside = fake_venv(tmp_path / "elsewhere" / "env")
    root = tmp_path / "paper"
    root.mkdir()
    (root / ".venv").symlink_to(outside, target_is_directory=True)
    assert projectenv.discover(root, "figure.py") == []


def test_module_name_must_be_a_bare_identifier():
    """体检要在目标解释器里 import 这个名字，它终究来自用户脚本的 traceback。"""
    assert projectenv.valid_module_name("lmfit")
    assert projectenv.valid_module_name("ovito")
    for bad in ("", "os; import shutil", "a.b", "../x", "-c", "os,sys", "1abc"):
        assert not projectenv.valid_module_name(bad), bad


def test_support_status_is_asymmetric_between_python_and_matplotlib():
    """Python 版本是硬边界，matplotlib 是软边界——**刻意不对称**。

    区间外的两档从常量现算（下界减一、上界那一档），不写死字面量：这条用例
    最初把 3.14 写死成「区间外」，issue #33 放开 3.14 的那天它就红了——夹具里的
    「下一个版本」得跟着支持区间走。区间内则把两端都过一遍。
    """
    lo, hi = projectenv.PYTHON_TESTED[0], projectenv.PYTHON_TESTED[-1]
    assert projectenv.support_status(lo, "3.10.8") == projectenv.SUPPORT_VERIFIED
    assert projectenv.support_status(hi, "3.10.8") == projectenv.SUPPORT_VERIFIED
    # 支持区间外的 Python 不自动使用
    below = (projectenv.PYTHON_MIN[0], projectenv.PYTHON_MIN[1] - 1)
    assert projectenv.support_status(below, "3.10.8") == projectenv.SUPPORT_UNSUPPORTED
    beyond = projectenv.PYTHON_MAX_EXCLUSIVE
    assert projectenv.support_status(beyond, "3.10.8") == projectenv.SUPPORT_UNSUPPORTED
    # 钉版之外但能 import 的 matplotlib 照用，只是如实标注
    assert projectenv.support_status(hi, "3.12.0") == projectenv.SUPPORT_UNVERIFIED


# --------------------------------------------------------------- 体检
@needs_worker
def test_health_probe_really_runs_inside_the_venv(tmp_path):
    """**证明跑的是 venv 的 Python**，不只是「字符串选中了它」。"""
    venv = real_venv(tmp_path)
    info = projectenv.probe_environment(projectenv.interpreter_of(venv))
    assert info["ok"], info
    assert Path(info["executable"]).is_relative_to(venv), info["executable"]
    assert Path(info["prefix"]) == venv.resolve() or Path(info["prefix"]) == venv
    assert info["matplotlib_version"]
    assert info["arch"]


@needs_worker
def test_project_venv_starts_the_worker_without_installing_tavotto(tmp_path):
    """项目 venv 里**没有** Tavotto，照样能起 worker。

    这是整套方案成立的前提：Tavotto 把 worker 代码交给用户的解释器执行
    （`worker.py` 是 `sys.path.insert(0, HERE)` 的平铺 import），而不是要求
    用户往自己的环境里 `pip install tavotto`。这条断言红了，就意味着我们开始
    要求修改用户环境——那是本轮明确禁止的事。
    """
    venv = real_venv(tmp_path)
    python = projectenv.interpreter_of(venv)
    # **前提是被夹具「造出来」的，不是碰运气碰上的**：显式接入宿主包目录
    # 也会让宿主安装的 Tavotto 可见，因此仍需遮蔽它。CI 的 backend-fast
    # 会安装 Tavotto；少了替身，「用户环境不含 Tavotto」的前提就会失效。
    # 先断言替身在：把遮蔽拆掉的人**在本地**就会看到红，不必等 CI。
    assert (venvfixture.site_packages(venv) / "tavotto.py").is_file(), (
        "夹具 venv 少了遮蔽宿主 Tavotto 的替身，下面那条断言就只是碰运气"
    )
    # `-I`：跑测试时父进程带着 `PYTHONPATH=src`，不隔离的话这条断言会看到
    # 仓库源码目录里的 tavotto 而不是 venv 里装了什么，用例当场假绿。
    installed = subprocess.run(
        [python, "-I", "-c", "import tavotto"], capture_output=True, timeout=120
    )
    assert installed.returncode != 0, "fixture venv 不该装着 Tavotto，用例前提失效"
    info = projectenv.probe_environment(python)
    assert info["tavotto_worker_ok"], info


@needs_worker
def test_health_probe_separates_missing_module_from_broken_env(tmp_path):
    """「找到了 .venv」≠「它解决问题」——缺的那个包必须单独确认。"""
    venv = real_venv(tmp_path, with_fixture=False)
    python = projectenv.interpreter_of(venv)
    miss = projectenv.probe_environment(python, FIXTURE_MODULE)
    assert not miss["ok"]
    assert miss["code"] == projectenv.ERROR_MODULE_MISSING
    assert miss["requested_module_ok"] is False
    add_fixture_module(venv)
    hit = projectenv.probe_environment(python, FIXTURE_MODULE)
    assert hit["ok"], hit
    assert hit["requested_module_ok"] is True


def test_health_probe_reports_an_unusable_interpreter(tmp_path):
    """起不来的解释器归 `project_env_unusable`，不是「缺包」。"""
    info = projectenv.probe_environment(str(tmp_path / "not-a-python"))
    assert not info["ok"]
    assert info["code"] == projectenv.ERROR_UNUSABLE


# --------------------------------------------- 自动切换（真 worker，端到端）
@pytest.fixture
def project(tmp_path):
    """一个图库目录 + 一个 import 了 fixture 模块的脚本。

    **退出前必须把项目关掉**：走 `client` 的用例会 `open_project()`，那会给
    这个目录起一个 watcher；本文件的项目目录里还建着一个真 venv（几千个
    文件），watcher 留着不收，整个 pytest 进程剩下的时间都在监视一堆已经被
    删掉的临时目录。
    """
    from tavotto import app as m

    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "figure.py").write_text(SCRIPT, encoding="utf-8")
    yield figs
    for pid in [p for p, ctx in list(m.PROJECTS.items()) if str(ctx.path) == str(figs)]:
        m.close_project(pid, wait=True)
    engine_pool.shutdown_all(str(figs), wait=True)


@needs_worker
def test_missing_dependency_falls_back_to_the_project_venv(project):
    """内置/默认环境缺包 → 自动发现 `.venv` → 整体换解释器 → 图正常打开。

    本轮的产品结果就是这一条：用户不需要知道这一切是怎么完成的。
    """
    real_venv(project)
    worker, resp = engine_pool.build("figure.py", str(project), "__main__")
    assert sorted(resp.get("stems") or {}) == ["Fig1"]
    assert worker.python_source == engine_pool.SOURCE_PROJECT_VENV
    assert Path(worker.python).is_relative_to(project)


@needs_worker
def test_the_switch_is_remembered_project_scoped_not_globally(project, tmp_path):
    """A 项目找到的 `.venv` 绝不能变成 B 项目的渲染环境。"""
    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    other = tmp_path / "other"
    other.mkdir()
    assert projectenv.remembered(project)
    assert projectenv.remembered(other) is None
    # 全局设置一个字节都没被动过——那才是会污染其它项目的地方
    assert engine_config.worker_python() is None
    assert engine_pool.resolve_worker_python(other)[1] != engine_pool.SOURCE_PROJECT_VENV


@needs_worker
def test_worker_identity_includes_the_interpreter(project):
    """环境换了还复用旧会话 = 「明明切了环境，还是报缺包」。

    U03 起首开就会发现并采用项目 venv，所以「旧会话」要在 venv **出现之前**起：
    先用默认链条起一条，再建 venv、清缓存，让接手把它换掉。
    """
    stale = engine_pool.get("figure.py", str(project), "__main__")
    assert stale.python_source != engine_pool.SOURCE_PROJECT_VENV
    real_venv(project)
    projectenv.reset_cache(project)  # 首开发现按项目缓存了「没有 venv」
    outcome = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert outcome["ok"], outcome
    fresh = engine_pool.get("figure.py", str(project), "__main__")
    assert fresh is not stale
    assert fresh.python_source == engine_pool.SOURCE_PROJECT_VENV
    # 反向也要成立，而且这一半才真正看护 `get()` 里那条守卫：用户把项目切回
    # 内置环境走的是 `remember_default()`（U03：明确选默认链条，首开发现不再盖回去），
    # 它**不作废任何 worker**（自动 fallback 那条路顺手 invalidate 过，所以只测那一半
    # 是空门禁——抽掉守卫照样绿）。
    projectenv.remember_default(project)
    engine_pool.reset_worker_python()
    back = engine_pool.get("figure.py", str(project), "__main__")
    assert back is not fresh
    assert back.python_source != engine_pool.SOURCE_PROJECT_VENV


@needs_worker
def test_replay_and_export_use_the_same_interpreter(project):
    """热态 / 干净重放 / 导出必须是同一个解释器。

    写回自检要保证的是「热态所见 == 全量重放出来的」。热态跑在项目 `.venv`、
    重放跑回内置 runtime 的话，两边的 matplotlib 可能根本不是同一个版本——
    比对必然发散，而原因深埋在两个进程之间。
    """
    real_venv(project)
    hot, _ = engine_pool.build("figure.py", str(project), "__main__")
    assert hot.python_source == engine_pool.SOURCE_PROJECT_VENV
    replay = engine_pool.one_shot("figure.py", str(project), "__main__")
    try:
        assert engine_pool.same_python(replay.python, hot.python)
        assert replay.python_source == engine_pool.SOURCE_PROJECT_VENV
        # 重放是**从零跑一遍脚本**：它真的在项目环境里跑通了，才说明
        # 「热态所见 == 全量重放出来的」这条写回不变式没有跨环境断掉。
        assert sorted(replay.ensure_built().get("stems") or {}) == ["Fig1"]
    finally:
        engine_pool.discard(replay)
    # 导出走同一条构造路径——它也必须落在项目解释器上，否则「所见 != 所出」。
    out = hot.export_dir / "Fig1.pdf"
    hot.export("Fig1", [], str(out), "pdf", 200)
    assert out.exists() and out.stat().st_size > 0


@needs_worker
def test_never_mixes_site_packages(project):
    """**整个解释器为单位**切换，绝不把用户 venv 的 site-packages 塞给别人。

    混装是 ABI 灾难（venv 里的 cp311 扩展 / 对 numpy 1.x 编译的 scipy 进到
    内置 Python 3.13 + numpy 2.x）。这条守卫盯的是那个「省事」的实现：给
    bundled worker 注一条 `PYTHONPATH=<venv>/site-packages` 就好像也能跑。
    """
    real_venv(project)
    worker, _ = engine_pool.build("figure.py", str(project), "__main__")
    # 1) 真正被执行的就是 venv 自己的解释器
    argv = execspec.worker_argv(
        worker.spec, worker_py=engine_pool.WORKER_PY, out_dir=worker.out_dir, runtime_args=[]
    )
    assert engine_pool.same_python(argv[0], worker.python)
    assert Path(worker.python).is_relative_to(project)
    # 2) 注入环境里没有任何 PYTHONPATH——有它就说明有人在拼 sys.path
    assert "PYTHONPATH" not in (worker.spec.env or {})
    # 3) 我们自己这个进程也没被污染
    assert not any("site-packages" in p and str(project) in p for p in sys.path)


@needs_worker
def test_explicit_configuration_wins_over_automatic_discovery(project, monkeypatch):
    """用户显式挑过的环境，任何时候都不该被自动决策盖掉。"""
    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    assert engine_pool.resolve_worker_python(project)[1] == engine_pool.SOURCE_PROJECT_VENV
    # 用户现在去设置里明确指了一条
    monkeypatch.setattr(engine_config, "worker_python", lambda: WORKER_PY)
    engine_pool.reset_worker_python()
    python, source = engine_pool.resolve_worker_python(project)
    assert source != engine_pool.SOURCE_PROJECT_VENV
    assert engine_pool.same_python(python, WORKER_PY)
    # 环境变量同理（优先级最高的那一条）
    monkeypatch.setattr(engine_config, "worker_python", lambda: None)
    monkeypatch.setenv(engine_pool.WORKER_PYTHON_ENV, WORKER_PY)
    engine_pool.reset_worker_python()
    assert engine_pool.resolve_worker_python(project)[1] != engine_pool.SOURCE_PROJECT_VENV


@needs_worker
def test_the_bootstrap_venv_is_a_fallback_not_a_pin(project, monkeypatch):
    """`bootstrap.install()` 写进 config 的那条是自动决策，不是用户的显式选择
    （Codex 评审 #469 P1）：它不压过项目级环境，也不算「全局固定」——否则源码
    模式下依赖修复永远空转，而缺包卡片让用户清掉它之后，这台本来就没有别的
    科学栈的机器再也找不到渲染器。"""
    from pathlib import Path as _P

    from tavotto.engine import bootstrap as engine_bootstrap, deprepair

    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    assert engine_pool.resolve_worker_python(project)[1] == engine_pool.SOURCE_PROJECT_VENV
    # 让 WORKER_PY 扮演自建 venv：bootstrap 认它、config 也指着它
    monkeypatch.setattr(engine_bootstrap, "venv_python", lambda root=None: _P(WORKER_PY))
    monkeypatch.setattr(engine_config, "worker_python", lambda: WORKER_PY)
    engine_pool.reset_worker_python()
    assert engine_pool.explicit_worker_python() is None
    assert engine_pool.resolve_worker_python(project)[1] == engine_pool.SOURCE_PROJECT_VENV
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_MODULE, None)
    assert offer.get("code") != deprepair.ERROR_INTERPRETER_PINNED
    # 同一条路径若**不是**自建 venv（用户自己指定的），仍然是固定——判据没被放宽
    monkeypatch.setattr(engine_bootstrap, "venv_python", lambda root=None: _P("/nowhere/python"))
    engine_pool.reset_worker_python()
    assert engine_pool.explicit_worker_python() == (WORKER_PY, engine_pool.SOURCE_CONFIGURED)


def test_the_bootstrap_venv_stays_discoverable_without_the_config_entry(monkeypatch):
    """config 里那条被清掉（「恢复自动检测」/ 设置里留空并应用）之后，自建 venv
    仍然在候选链里；不然就是 `no_worker_python` → 再装一遍 → 写回同一条 → 循环。"""
    from pathlib import Path as _P

    from tavotto.engine import bootstrap as engine_bootstrap

    monkeypatch.delenv(engine_pool.WORKER_PYTHON_ENV, raising=False)
    monkeypatch.setattr(engine_config, "worker_python", lambda: None)
    monkeypatch.setattr(engine_pool, "is_frozen", lambda: False)  # 源码模式才有自建 venv
    fake = _P("/fake/worker-env/bin/python3")
    monkeypatch.setattr(engine_bootstrap, "venv_python", lambda root=None: fake)
    cands = engine_pool._prioritized_candidates()
    # 产品侧回的是 `str(Path)`：Windows 上是反斜杠，期望值同样经 Path 拼，不按平台分支
    expected = str(fake)
    assert (expected, engine_pool.SOURCE_MANAGED) in cands
    # 排在系统 Python 之前：它就是「自身与系统链都没有科学栈」时建的那套
    order = [p for p, _ in cands]
    later = order[order.index(expected) + 1 :]
    assert later, "它后面必须还有系统链，否则这条断言量在空集合上"
    assert all(s == engine_pool.SOURCE_SYSTEM for p, s in cands if p in later)


def test_a_configured_bootstrap_venv_still_yields_to_the_current_process(tmp_path, monkeypatch):
    """config 里指着自建 venv 时它也不占「用户指定」那个靠前的槽位（Codex 评审 P2）：
    去重留的是第一次出现的位置，那样「自身之后」就成了空话——源码安装自己装了
    matplotlib 之后仍会被一个陈旧的 worker-env 抢先。"""
    from pathlib import Path as _P

    from tavotto.engine import bootstrap as engine_bootstrap

    stub = tmp_path / "worker-env" / "bin" / "python3"
    stub.parent.mkdir(parents=True)
    stub.write_text("#!/bin/sh\n")
    monkeypatch.delenv(engine_pool.WORKER_PYTHON_ENV, raising=False)
    monkeypatch.setattr(engine_pool, "is_frozen", lambda: False)
    monkeypatch.setattr(engine_bootstrap, "venv_python", lambda root=None: _P(str(stub)))
    monkeypatch.setattr(engine_config, "worker_python", lambda: str(stub))
    monkeypatch.setattr(engine_pool, "_has_matplotlib", lambda p, **kw: True)
    engine_pool.reset_worker_python()
    assert engine_pool.select_worker_python() == (sys.executable, engine_pool.SOURCE_CURRENT)
    order = [p for p, _ in engine_pool._prioritized_candidates()]
    assert order.index(str(stub)) > order.index(sys.executable)


@needs_worker
def test_a_stale_env_var_does_not_hide_an_explicit_setting(project, monkeypatch):
    """环境变量指着一条已经不存在的路径时，设置里那条**仍然**压过自动决策。

    `env or configured` 那种短路写法会在这里当场失效：环境变量非空但没用，
    设置里那条根本没被看一眼，自动发现的 `.venv` 于是盖过了用户的显式选择。
    这个形状不是假想的——全量套件里就有别的用例漏出一个不存在的
    `TAVOTTO_WORKER_PYTHON`，这条断言最早就是那样红的。
    """
    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    monkeypatch.setenv(engine_pool.WORKER_PYTHON_ENV, "/tmp/gone/python")
    monkeypatch.setattr(engine_config, "worker_python", lambda: WORKER_PY)
    engine_pool.reset_worker_python()
    python, source = engine_pool.resolve_worker_python(project)
    assert source != engine_pool.SOURCE_PROJECT_VENV
    assert engine_pool.same_python(python, WORKER_PY)


@needs_worker
def test_fallback_is_attempted_at_most_once(project):
    """venv 里也没有那个包 → 停下来报错，**不来回打转**。

    没有这条上限，「内置缺包 → 切 venv → venv 也缺 → 切回内置」会一直循环，
    用户看到的是界面卡在「正在运行」而后台在反复起 Python。
    """
    real_venv(project, with_fixture=False)
    first = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert not first["ok"]
    assert first["code"] == projectenv.ERROR_MODULE_MISSING
    second = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert second["code"] == engine_pool.PROJECT_ENV_ALREADY_ATTEMPTED
    # 用户手动重试才重新开一轮
    projectenv.reset_cache(project)
    third = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert third["code"] == projectenv.ERROR_MODULE_MISSING


@needs_worker
def test_only_missing_dependency_triggers_a_switch(project):
    """脚本自己的 bug 换个解释器一样错——为它切环境是把代码错误伪装成环境问题。"""
    real_venv(project)
    (project / "boom.py").write_text(
        "import matplotlib.pyplot as plt\nraise ValueError('script bug')\n", encoding="utf-8"
    )
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("boom.py", str(project), "__main__")
    assert err.value.code != "missing_dependency"
    # 一次**接手式**自动切换都没发生：没有为这一对 (项目, 脚本) 记过尝试、错误上也没挂
    # 接手结果。（首开在执行之前就选了项目 venv——那是 U03 的前移，trigger 是 first_open，
    # 不是因为这个错误换的环境。）
    assert projectenv.mark_attempted(project, "boom.py") is True
    assert not hasattr(err.value, "project_env")
    assert projectenv.state(project)["trigger"] == projectenv.TRIGGER_FIRST_OPEN
    # 判据本身也钉住——两个消费者（pool.build 与 app 的端点重试）共用这一份
    assert not engine_pool.should_try_project_env(err.value)
    assert engine_pool.should_try_project_env(
        engine_pool.WorkerError("x", code="missing_dependency", module="lmfit")
    )


def test_the_app_endpoint_retry_shares_the_same_predicate():
    """端点侧的自动重试不许自己再写一遍「什么错该换环境」。

    两处各写一份 `exc.code == …` 的话，其中一处迟早会放宽，而只有另一处有
    用例看着——这正是「抽掉门禁却不红」的典型来源。
    """
    from tavotto import app as m

    class _FakeWorker:
        script_name = "figure.py"

    for code in ("script_error", "worker_timeout", "", "protocol_mismatch"):
        exc = engine_pool.WorkerError("boom", code=code)
        assert m._switched_to_project_env(_FakeWorker(), exc) is False
        assert not hasattr(exc, "project_env")


def test_no_automatic_switch_without_a_module_name(tmp_path):
    """认不出缺的是哪个包就没有可验证的目标——不切。"""
    root = tmp_path / "figs"
    root.mkdir()
    fake_venv(root / ".venv")
    for bad in ("", "os; import shutil"):
        outcome = engine_pool.try_project_env(str(root), "figure.py", bad)
        assert not outcome["ok"]
        assert outcome["code"] == projectenv.ERROR_NOT_FOUND


def test_nothing_is_ever_installed(monkeypatch, tmp_path):
    """本轮不装任何东西：发现 + 体检的全过程都不许出现 pip。"""
    root = tmp_path / "figs"
    root.mkdir()
    fake_venv(root / ".venv")
    seen: list[list] = []
    real_run = subprocess.run

    def spy(argv, *a, **kw):
        seen.append(list(argv) if isinstance(argv, (list, tuple)) else [argv])
        return real_run(argv, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    engine_pool.try_project_env(str(root), "figure.py", FIXTURE_MODULE)
    assert seen, "一个子进程都没起，用例没有观测到任何东西"
    for argv in seen:
        # 按 **token** 判而不是按整行 substring：临时目录名里就带着 install
        # （`test_nothing_is_ever_installed0`），按子串判会永远红。
        tokens = [str(x) for x in argv]
        assert "pip" not in tokens, tokens
        assert "install" not in tokens, tokens
        assert not any(t.endswith("pip") or t.endswith("pip.exe") for t in tokens), tokens


@needs_worker
def test_remembered_environment_survives_a_project_move(project, tmp_path):
    """持久化的是**项目相对**路径：项目挪了地方，决策仍然成立。

    存绝对路径的话，用户把 `~/paper` 挪到 `/Volumes/T7/paper`（或换台机器
    同步过去）之后，记住的解释器当场失效，又回到「每次打开先失败一下」。
    """
    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    state = projectenv.state(project)
    assert state["automatic"] is True
    # U03：首开就发现并采用，脚本一次都没在默认环境里跑错（FO11）
    assert state["trigger"] == projectenv.TRIGGER_FIRST_OPEN
    assert state["module"] == ""
    assert state["python_relative"].startswith(".venv")
    stored = engine_config.project_settings(str(project))[projectenv.SETTINGS_KEY]
    assert "python" not in stored, "项目内的解释器不该存绝对路径"
    assert stored["python_relative"]


@needs_worker
def test_forget_returns_the_project_to_the_default_chain(project):
    """用户选回内置环境时，自动决策要能干净地撤掉——而且**不被下一次首开发现盖回去**。

    U03 起 `forget()` = 回到「没决定过」，下一次解析又会把 venv 发现出来；用户明确
    选回默认链条走 `remember_default()`（应用端点清掉项目环境时用的就是它）。
    """
    real_venv(project)
    engine_pool.build("figure.py", str(project), "__main__")
    assert engine_pool.resolve_worker_python(project)[1] == engine_pool.SOURCE_PROJECT_VENV
    projectenv.remember_default(project)
    engine_pool.reset_worker_python()
    assert projectenv.remembered(project) is None
    assert projectenv.uses_default_chain(project)
    assert engine_pool.resolve_worker_python(project)[1] != engine_pool.SOURCE_PROJECT_VENV
    # 忘掉决定 = 没决定过：首开发现重新采用 venv（这是自动决策，不是覆盖用户的选择）
    projectenv.forget(project)
    engine_pool.reset_worker_python()
    assert engine_pool.resolve_worker_python(project)[1] == engine_pool.SOURCE_PROJECT_VENV


# ----------------------------------------------------------------- 产品 API
@pytest.fixture
def client():
    from tavotto import app as m

    m.app.config["TESTING"] = True
    return m.app.test_client()


@needs_worker
def test_environment_endpoint_reports_the_project_environment(client, project):
    """界面要能显示「项目 .venv · Python 3.12」，而不是含糊的一句「Python」。"""
    from tavotto import app as m

    real_venv(project)
    m.open_project(str(project))
    before = client.get("/api/engine/environment").get_json()["project"]
    assert before["open"] is True
    assert before["source"] != engine_pool.SOURCE_PROJECT_VENV
    # 发现到的候选也要交出来——「找到了但没在用」是用户该看得见的状态
    assert before["can_use_project_venv"] == [".venv"]

    engine_pool.build("figure.py", str(project), "__main__")
    after = client.get("/api/engine/environment").get_json()["project"]
    assert after["source"] == engine_pool.SOURCE_PROJECT_VENV
    assert after["automatic"] is True
    assert after["trigger"] == projectenv.TRIGGER_FIRST_OPEN  # U03：首开就选对，不先跑错一次
    assert after["module"] == ""
    assert after["python"].startswith(".venv")


def test_environment_endpoint_still_works_without_a_project(client, monkeypatch):
    """没打开项目时环境状态端点**必须照常返回**，不能变成 409。

    首次运行的「渲染环境」界面就在没有项目的状态下打开——那一屏 409 掉，
    用户连「自动安装渲染环境」的按钮都看不到。加项目环境这一段时正是这么
    把整个端点带崩过一次：`require_project()` 抛的是 `NoProjectError`，
    不是 `HTTPException`。
    """
    from tavotto import app as m

    # **经 monkeypatch 改**：直接 `PROJECTS.clear()` 会把同一进程里别的用例
    # 打开的项目一起清掉，后面那些用例于是在「没有项目」的状态下继续跑。
    monkeypatch.setattr(m, "DEFAULT_PROJECT", None)
    monkeypatch.setattr(m, "PROJECTS", {})
    body = client.get("/api/engine/environment").get_json()
    assert "ok" in body, body
    assert body["project"] == {"open": False}


@needs_worker
def test_project_scope_patch_never_touches_the_global_setting(client, project):
    """为**这个项目**选环境不许写全局设置——那是 A 污染 B 的唯一途径。"""
    from tavotto import app as m

    venv = real_venv(project)
    m.open_project(str(project))
    rel = str(Path(projectenv.interpreter_of(venv)).relative_to(project))
    resp = client.patch("/api/engine/environment", json={"scope": "project", "python": rel})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["project"]["source"] == engine_pool.SOURCE_PROJECT_VENV
    assert engine_config.worker_python() is None
    # 清掉 = 回到默认链条
    resp = client.patch("/api/engine/environment", json={"scope": "project", "python": ""})
    assert resp.status_code == 200
    assert resp.get_json()["project"]["source"] != engine_pool.SOURCE_PROJECT_VENV


@needs_worker
def test_project_scope_patch_refuses_an_unusable_environment(client, project, tmp_path):
    """「选了但用不了」比「没选」更难查——存下来之前先真体检一遍。"""
    from tavotto import app as m

    real_venv(project)
    m.open_project(str(project))
    resp = client.patch(
        "/api/engine/environment", json={"scope": "project", "python": "nope/bin/python"}
    )
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "interpreter_not_found"
    assert projectenv.remembered(project) is None


@needs_worker
def test_diagnostics_explains_why_this_python_was_chosen(client, project):
    """诊断包要能回答「为什么用了这个 Python」，且**不在生成时重新体检**。"""
    import io
    import json
    import zipfile

    from tavotto import app as m

    real_venv(project)
    m.open_project(str(project))
    engine_pool.build("figure.py", str(project), "__main__")
    blob = client.get("/api/diagnostics/bundle").data
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        name = next(n for n in z.namelist() if n.endswith(".json"))
        report = json.loads(z.read(name).decode("utf-8"))
    res = report["project"]["environment_resolution"]
    assert res["source"] == engine_pool.SOURCE_PROJECT_VENV
    assert res["automatic"] is True
    assert res["trigger"] == projectenv.TRIGGER_FIRST_OPEN
    assert res["python_version"]
    assert res["matplotlib_version"]
    # 项目内的解释器只出项目相对路径：用户主目录名不该无谓地进诊断包
    assert res["executable"].startswith(".venv")
    assert not Path(res["executable"]).is_absolute()


# ------------------------------------------- 第二层：这台机器上已有的解释器（ADR 0044）
def _fake_health(python: str, *, ok: bool, code: str = "", module_ok, version="3.12.4") -> dict:
    return {
        "ok": ok,
        "code": code,
        "python": python,
        "support": projectenv.SUPPORT_VERIFIED if ok else projectenv.SUPPORT_UNSUPPORTED,
        "python_version": version,
        "matplotlib_version": "3.9.2",
        "requested_module_ok": module_ok,
    }


def _touch(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return str(path)


@needs_worker
def test_system_interpreters_are_probed_when_no_venv_is_found(project, tmp_path, monkeypatch):
    """项目里没有 venv → 把这台机器上已有的解释器体检一遍 → **列成候选，不自动切**。

    这是 2026-09-06 那个真实目录的形状：`2d 处理/` 里一个 venv 都没有，能跑
    脚本的是系统 Python。以前这一步直接 `project_env_not_found` 收场，用户手边
    那套环境从没被看过一眼。
    """
    elsewhere = real_venv(tmp_path / "elsewhere")  # 项目**之外**，扮演系统解释器
    python = projectenv.interpreter_of(elsewhere)
    monkeypatch.setattr(
        engine_pool, "system_python_candidates", lambda **_: [(python, engine_pool.SOURCE_SYSTEM)]
    )
    outcome = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert outcome["ok"] is False
    assert outcome["code"] == projectenv.ERROR_NOT_FOUND
    found = projectenv.healthy_system_candidate(outcome["system"])
    assert found and engine_pool.same_python(found["python"], python)
    assert found["source"] == engine_pool.SOURCE_SYSTEM
    assert found["requested_module_ok"] is True
    # 自动采用的开关关着（测试进程默认，`tests/conftest.py`）：只列候选、采用要他点一次。开关开着时
    # 同一个形状无提示直接采用（ADR 0107），见文末「无提示自动采用」一组
    assert projectenv.remembered(project) is None

    # build 那条主路上同一份结论挂在异常上，前端的修复面板据此列出「采用」
    projectenv.reset_cache(project)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("figure.py", str(project), "__main__")
    assert err.value.code == "missing_dependency"
    assert projectenv.healthy_system_candidate(err.value.project_env["system"])


@needs_worker
def test_the_interpreter_that_reported_the_missing_module_is_not_probed_again(project, monkeypatch):
    """报缺包的那个解释器就是失败的起点，再体检一遍只会得出同一个答案。"""
    failing = engine_pool.resolve_worker_python(str(project))[0]
    monkeypatch.setattr(
        engine_pool, "system_python_candidates", lambda **_: [(failing, engine_pool.SOURCE_SYSTEM)]
    )
    probed: list[str] = []
    real_probe = projectenv.probe_environment
    monkeypatch.setattr(
        projectenv,
        "probe_environment",
        lambda python, module=None: probed.append(python) or real_probe(python, module),
    )
    outcome = engine_pool.try_project_env(str(project), "figure.py", FIXTURE_MODULE)
    assert outcome["system"] == []
    assert not any(engine_pool.same_python(p, failing) for p in probed)


def test_system_probing_stops_at_the_first_healthy_one_and_keeps_the_rejected(
    tmp_path, monkeypatch
):
    """候选按优先级排好：第一个健康的就停；探过的不合格者留在表里说明原因。

    体检每个最长 60s，全探一遍是分钟级；而「找到了但 Python 版本不支持」
    这种正是界面要单独说出来的那一类，不能因为后面找到了健康的就丢掉。
    """
    a, b, c, d = (_touch(tmp_path / n / "python") for n in ("a", "b", "c", "d"))
    table = {
        a: _fake_health(a, ok=False, code=projectenv.ERROR_NO_MATPLOTLIB, module_ok=False),
        b: _fake_health(
            b, ok=False, code=projectenv.ERROR_UNSUPPORTED_PYTHON, module_ok=True, version="3.9.6"
        ),
        c: _fake_health(c, ok=True, module_ok=True),
        d: _fake_health(d, ok=True, module_ok=True),
    }
    probed: list[str] = []

    def fake_probe(python, module=None):
        probed.append(python)
        return dict(table[python])

    monkeypatch.setattr(projectenv, "probe_environment", fake_probe)
    cands = [(p, engine_pool.SOURCE_SYSTEM) for p in (a, b, c, d)]
    system = projectenv.probe_system_candidates(cands, "lmfit")
    assert probed == [a, b, c], "第一个健康的（c）之后不该再探 d"
    assert [e["python"] for e in system] == [a, b, c]
    assert projectenv.healthy_system_candidate(system)["python"] == c
    # 「包有、环境不合格」才算 rejected；a 只是也没有那个包，不值得单列
    assert [e["python"] for e in projectenv.rejected_system_candidates(system)] == [b]
    assert projectenv.rejected_system_candidates(system)[0]["python_version"] == "3.9.6"
    # 表里只有结论字段，没有体检脚本的原始输出
    assert "executable" not in system[0] and "prefix" not in system[0]

    # 同一台机器同一个解释器同一个包：第二次不再起子进程
    probed.clear()
    projectenv.probe_system_candidates(cands, "lmfit")
    assert probed == []
    # 用户点「重试」（reset_cache）= 推翻旧结论，重新体检
    projectenv.reset_cache()
    projectenv.probe_system_candidates(cands, "lmfit")
    assert probed == [a, b, c]


def test_system_probing_never_runs_without_a_verifiable_module(tmp_path, monkeypatch):
    """认不出缺的是哪个包（或名字不合形状）就没有可验证的目标——一个解释器都不起。"""
    a = _touch(tmp_path / "a" / "python")
    monkeypatch.setattr(projectenv, "probe_environment", lambda *_a, **_k: pytest.fail("不该体检"))
    for bad in ("", "os; import shutil", "not-a-module"):
        assert projectenv.probe_system_candidates([(a, "system")], bad) == []


@pytest.mark.skipif(os.name == "nt", reason="软链接语义是 POSIX 的")
def test_dedupe_is_by_path_not_by_realpath(tmp_path, monkeypatch):
    """`.venv/bin/python` 是指向基础解释器的软链接——按 realpath 去重会把一个
    venv 和它的基础 Homebrew Python 判成同一个，后者整个从候选表里消失（实测）。
    两条路径是两个环境，site-packages 完全不同。"""
    base = _touch(tmp_path / "base" / "bin" / "python3")
    link = tmp_path / "proj" / ".venv" / "bin" / "python"
    link.parent.mkdir(parents=True)
    link.symlink_to(base)
    probed: list[str] = []
    monkeypatch.setattr(
        projectenv,
        "probe_environment",
        lambda python, module=None: (
            probed.append(python)
            or _fake_health(python, ok=False, code=projectenv.ERROR_MODULE_MISSING, module_ok=False)
        ),
    )
    projectenv.probe_system_candidates([(str(link), "x"), (base, "y")], "lmfit")
    assert probed == [str(link), base]
    # 同一条路径写两遍才算重复（老链条里 `shutil.which` 常与显式路径撞车）
    probed.clear()
    projectenv.reset_cache()
    projectenv.probe_system_candidates([(base, "x"), (base, "y")], "lmfit")
    assert probed == [base]


@needs_worker
def test_the_health_probe_sees_what_the_worker_would_see(tmp_path, monkeypatch):
    """体检的启动条件必须与真正起 worker 的一样（`execspec.worker_argv` 不带 `-I`）。

    以前体检加了 `-I`：它顺手关掉用户 site 目录与 `PYTHONPATH`，于是
    `pip install --user` 装的科学栈在体检里「不存在」，而同一个解释器起 worker
    时明明 import 得到——量的是另一个对象。这里用 `PYTHONPATH` 造「worker 看
    得见」的那份包：体检若还隔离着，`requested_module_ok` 就是 False。
    """
    extra = tmp_path / "usersite"
    extra.mkdir()
    (extra / f"{FIXTURE_MODULE}.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(extra))
    health = projectenv.probe_environment(WORKER_PY, FIXTURE_MODULE)
    assert health["ok"], health
    assert health["requested_module_ok"] is True


def test_the_probe_does_not_pick_up_modules_from_the_parent_cwd(tmp_path, monkeypatch):
    """去掉 `-I` 之后，挡住 cwd 进 `sys.path[0]` 的是「cwd 换成空临时目录」。

    Flask 进程的 cwd 是任意的：里面放一个 `matplotlib.py` 就能把体检骗过去。
    """
    if WORKER_PY is None:
        pytest.skip("需要一个能起的解释器")
    trap = tmp_path / "trap"
    trap.mkdir()
    (trap / f"{FIXTURE_MODULE}.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.chdir(trap)
    health = projectenv.probe_environment(WORKER_PY, FIXTURE_MODULE)
    assert health.get("requested_module_ok") is False, health


def test_a_missing_scratch_dir_is_a_structured_failure_not_a_500(monkeypatch):
    """体检承诺的是结构化失败：临时目录分配也在守卫之内（Codex 评审 P1）。"""

    def boom(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(projectenv.tempfile, "mkdtemp", boom)
    health = projectenv.probe_environment(sys.executable, "lmfit")
    assert health["ok"] is False
    assert health["code"] == projectenv.ERROR_UNUSABLE
    assert "No space left" in health["detail"]


def test_the_probe_scratch_dir_lives_under_the_data_dir(tmp_path, monkeypatch):
    """运行时可写数据一律走 `config.data_dir()`；空目录用完即删。"""
    if WORKER_PY is None:
        pytest.skip("需要一个能起的解释器")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    seen: list[str] = []
    real_run = subprocess.run

    def spy(argv, *a, **kw):
        seen.append(kw.get("cwd") or "")
        return real_run(argv, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    projectenv.probe_environment(WORKER_PY)
    assert seen and seen[0].startswith(str(tmp_path / "data"))
    assert not Path(seen[0]).exists(), "体检完的空目录要删掉"


def test_remembered_source_tells_outside_interpreters_from_the_project_venv(tmp_path):
    """项目之外的解释器标成「系统 Python / Conda」，不能显示成 `.venv`。"""
    root = tmp_path / "figs"
    root.mkdir()
    inside = str(root / ".venv" / "bin" / "python")
    outside = str(tmp_path / "usr" / "bin" / "python3")
    assert engine_pool.remembered_source(root, inside) == engine_pool.SOURCE_PROJECT_VENV
    assert engine_pool.remembered_source(root, outside) == engine_pool.SOURCE_SYSTEM


@needs_worker
def test_adopting_a_system_interpreter_from_the_panel_verifies_the_module(
    client, project, tmp_path
):
    """面板列出候选与用户点下去之间那个环境可能变了：采用时连缺的那个包一起验。

    验过了才记，记的是绝对路径 + 「因为缺 X」——诊断包要答得出「为什么这个
    项目用了系统 Python」。
    """
    from tavotto import app as m

    m.open_project(str(project))
    without = projectenv.interpreter_of(real_venv(tmp_path / "bare", with_fixture=False))
    resp = client.patch(
        "/api/engine/environment",
        json={"scope": "project", "python": without, "module": FIXTURE_MODULE},
    )
    assert resp.status_code == 400, resp.get_json()
    assert resp.get_json()["code"] == projectenv.ERROR_MODULE_MISSING
    assert projectenv.remembered(project) is None

    with_it = projectenv.interpreter_of(real_venv(tmp_path / "full"))
    resp = client.patch(
        "/api/engine/environment",
        json={"scope": "project", "python": with_it, "module": FIXTURE_MODULE},
    )
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()["project"]
    assert body["source"] == engine_pool.SOURCE_SYSTEM
    assert body["automatic"] is False
    assert body["trigger"] == "missing_dependency"
    assert body["module"] == FIXTURE_MODULE
    assert engine_pool.same_python(body["python"], with_it)
    # 全局设置一个字节都没动——那才是 A 污染 B 的地方
    assert engine_config.worker_python() is None
    # 从此这个脚本就用它跑
    worker, resp = engine_pool.build("figure.py", str(project), "__main__")
    assert sorted(resp.get("stems") or {}) == ["Fig1"]
    assert worker.python_source == engine_pool.SOURCE_SYSTEM


def test_a_hostile_module_name_is_dropped_by_the_adopt_endpoint(client, project, monkeypatch):
    """`module` 来自请求体：不合形状的名字不进体检命令行，也不进记录。"""
    from tavotto import app as m

    m.open_project(str(project))
    seen: list = []
    monkeypatch.setattr(
        m.engine_projectenv,
        "probe_environment",
        lambda python, module=None: seen.append(module) or {"ok": False, "code": "x"},
    )
    (project / "py").write_text("", encoding="utf-8")
    client.patch(
        "/api/engine/environment",
        json={"scope": "project", "python": "py", "module": "os; import shutil"},
    )
    assert seen == [None]


@pytest.mark.parametrize("inside", [True, False])
@pytest.mark.parametrize("entry", ["resolve", "first_open"])
def test_a_discovered_venv_outside_the_project_never_reaches_the_probe(
    tmp_path, monkeypatch, entry, inside
):
    """发现结果之后的两个入口（缺包接手 / 首开）自己也把候选钉在项目根之内再体检。

    `discover()` 已经只回项目内的 venv；这里把它换成回项目外的一个，验证下游不是
    靠「发现一定对」才安全（纵深防御，CodeQL #178 的处置）。正向对照：同一个形状放在
    项目里，体检照常发生。
    """
    project = tmp_path / "proj"
    project.mkdir()
    venv = fake_venv((project if inside else tmp_path / "elsewhere") / ".venv")
    monkeypatch.setattr(projectenv, "discover", lambda *a, **k: [str(venv)])
    probed: list[str] = []

    def probe(python, *a, **k):
        probed.append(python)
        return {"ok": False, "code": projectenv.ERROR_UNSUPPORTED_PYTHON, "python": python}

    monkeypatch.setattr(projectenv, "probe_environment", probe)
    if entry == "resolve":
        projectenv._resolve_project_venv(project, "fig.py", "somepkg")
    else:
        projectenv.first_open_candidate(project, "fig.py")
    assert bool(probed) is inside, probed


# ------------------------- 第二层的无提示自动采用（ADR 0107，用户 2026-09-28 拍板）
# 内置环境缺包、项目里没有 venv、这台机器上第一个健康的解释器受支持且 import 得到那个包、此刻的解释器
# 又是机器替用户挑的 → 直接采用并重跑，不弹卡片。任何一条不满足 → 回到 ADR 0044 的候选（修复卡片）。
def _auto_on(monkeypatch):
    """打开自动采用（测试进程默认关，`tests/conftest.py`），并把「全局显式选择」钉成没有——
    开发机 / CI 上外面带进来的 `TAVOTTO_WORKER_PYTHON` 或设置不许让用例结果随机器变。"""
    monkeypatch.setenv("TAVOTTO_USER_ENV_DISCOVERY", "1")
    monkeypatch.setattr(engine_pool, "explicit_worker_python", lambda: None)
    monkeypatch.setattr(engine_pool.config, "worker_python", lambda: None)


_PROBED: list[str] = []


def _fake_system(tmp_path, monkeypatch, table: dict[str, dict]) -> list[str]:
    """`table` 的键是名字、值是体检结果模板；回按优先级排好的解释器路径（都真实存在、项目之外）。"""
    paths = [_touch(tmp_path / "machine" / name / "python") for name in table]
    by_path = {p: dict(table[n], python=p) for p, n in zip(paths, table)}
    _PROBED.clear()

    def fake_probe(python, module=None, **kw):
        _PROBED.append(python)
        return dict(by_path[python])

    monkeypatch.setattr(projectenv, "probe_environment", fake_probe)
    monkeypatch.setattr(
        engine_pool,
        "system_python_candidates",
        lambda **_: [(p, engine_pool.SOURCE_SYSTEM) for p in paths],
    )
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/builtin/py", "bundled")
    )
    return paths


def _health(
    *, ok=True, code="", support=projectenv.SUPPORT_VERIFIED, module_ok=True, version="3.12.10"
):
    return {
        "ok": ok,
        "code": code,
        "support": support,
        "python_version": version,
        "matplotlib_version": "3.11.2",
        "requested_module_ok": module_ok,
    }


_UNSUPPORTED_37 = _health(
    ok=False,
    code=projectenv.ERROR_UNSUPPORTED_PYTHON,
    support=projectenv.SUPPORT_UNSUPPORTED,
    version="3.7.6",
)


@needs_worker
def test_a_supported_system_interpreter_with_the_module_is_adopted_silently_and_renders(
    project, tmp_path, monkeypatch
):
    """Windows 实测（2026-09-28）的形状：项目里没有 venv，机器上有一个装着那个包的受支持 Python。

    以前：修复卡片第一项「改用这台机器上已有的环境」，要用户点。现在：`build()` 直接出图，项目记成
    自动决策（`automatic=True, trigger=missing_dependency`，诊断包据此答得出为什么），而且脚本像在
    终端里那样在自己的目录里跑——相对路径写的文件落进项目目录（ADR 0107 §二）。
    """
    from tavotto.engine import workdir

    _auto_on(monkeypatch)
    (project / "figure.py").write_text(
        SCRIPT.replace(
            "fig, ax = plt.subplots()",
            'open("written_by_script.txt", "w").write("x")\nfig, ax = plt.subplots()',
        ),
        encoding="utf-8",
    )
    elsewhere = real_venv(tmp_path / "elsewhere")  # 项目**之外**，扮演系统解释器
    python = projectenv.interpreter_of(elsewhere)
    monkeypatch.setattr(
        engine_pool, "system_python_candidates", lambda **_: [(python, engine_pool.SOURCE_SYSTEM)]
    )
    # 跑前的门（ADR 0079）不在场：用户在门上选过「直接跑」——量的是运行后缺包那一层。门开着时同一个
    # 候选会在跑前就被改用（trigger=user_environment），那条归 tests/test_user_environments.py
    from tavotto.engine import deprepair

    deprepair.skip_preparation(project, "figure.py")
    worker, resp = engine_pool.build("figure.py", str(project), "__main__")
    assert sorted(resp.get("stems") or {}) == ["Fig1"], "用户看到的就是图出来了"
    assert engine_pool.same_python(worker.python, python)
    assert worker.python_source == engine_pool.SOURCE_SYSTEM
    record = projectenv.remembered_record(project)
    assert record["automatic"] is True
    assert record["trigger"] == projectenv.TRIGGER_MISSING_DEPENDENCY
    assert record["module"] == FIXTURE_MODULE
    # 运行目录：没决定过 + 用户自己的 Python → 脚本目录（与 `cd 脚本目录 && python fig.py` 一致）
    assert workdir.decided(project) is False
    assert workdir.mode_for(project) == workdir.MODE_PROJECT
    assert (project / "written_by_script.txt").is_file(), "相对路径写的文件落进项目目录"


def test_the_adopted_record_is_what_the_diagnostics_read(tmp_path, monkeypatch):
    """自动采用的那条：`projectenv.state()`（诊断包 `environment_resolution` 与环境状态 API 读它）
    答得出 automatic / trigger / module 与体检当时的版本——无提示不等于无痕。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    [py] = _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is True and outcome["adopted"] == engine_pool.SOURCE_SYSTEM
    assert outcome["python"] == py
    st = projectenv.state(project)
    assert st["python"] == py
    assert (st["automatic"], st["trigger"], st["module"]) == (
        True,
        "missing_dependency",
        "adjustText",
    )
    assert (st["python_version"], st["support"]) == ("3.12.10", projectenv.SUPPORT_VERIFIED)
    assert engine_pool.remembered_source(project, py) == engine_pool.SOURCE_SYSTEM


def test_the_silent_adoption_puts_no_switch_toast_on_the_render_response(tmp_path, monkeypatch):
    """Codex #713 P2：渲染端点的重试路径（`app._switched_to_project_env`）上，无提示采用的系统解释器
    （`adopted=system`）不挂 `environment_switched`——那是前端「已改用项目的 Python 环境」toast 的来源，
    既违背 ADR 0107 §三的「不弹通知」，又把项目外的解释器说成项目 venv。项目 venv 接手的照旧挂。"""
    import types

    from flask import g

    from tavotto import app as m

    exc = engine_pool.WorkerError("缺 adjustText", code="missing_dependency", module="adjustText")
    worker = types.SimpleNamespace(script_name="fig.py")
    monkeypatch.setattr(m, "require_project", lambda: tmp_path)
    for adopted, toast in ((engine_pool.SOURCE_SYSTEM, False), (None, True)):
        outcome = {"ok": True, "python": str(tmp_path / "py"), "module": "adjustText"}
        if adopted:
            outcome["adopted"] = adopted
        monkeypatch.setattr(engine_pool, "try_project_env", lambda *a, _o=outcome: _o)
        with m.app.test_request_context():
            assert m._switched_to_project_env(worker, exc) is True
            assert ("environment_switched" in g) is toast, adopted


def test_an_adoption_that_cannot_be_persisted_is_not_reported_as_adopted(tmp_path, monkeypatch):
    """Codex #713 P2：数据目录只读 / 满时项目设置写不进去，而 `resolve_worker_python()` 读的是持久化的
    记录——那条决策不生效。不当它成功：不作废会话、不在原来的解释器里把用户脚本白跑一遍，照旧交给修复卡片。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    _fake_system(tmp_path, monkeypatch, {"py312": _health()})

    def full(*_a, **_kw):
        raise OSError("磁盘满")

    monkeypatch.setattr(projectenv.config, "set_project_settings", full)
    invalidated: list = []
    monkeypatch.setattr(engine_pool, "invalidate", lambda *a, **k: invalidated.append(a))
    try:
        outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
        assert outcome.get("ok") is not True and "adopted" not in outcome, outcome
        assert invalidated == []
        # 进程缓存也不许先于持久化更新：环境状态 API（`state()` → `remembered()`）与解释器权威说同一件事
        assert projectenv.remembered(project) is None
    finally:
        projectenv.forget(project)


def test_a_stale_cached_probe_is_rechecked_before_silent_adoption(tmp_path, monkeypatch):
    """Codex #713 P2：体检表可能来自进程内缓存（按 (解释器, 包)、不带环境指纹）。早先体检时装着那个包、之后被
    卸掉——无提示采用之前现场再体检一次，不合格就不采用（不然会作废会话、换个解释器把脚本白跑一遍）。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    [py] = _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    before = projectenv.probe_system_candidates([(py, engine_pool.SOURCE_SYSTEM)], "adjustText")
    assert before[0]["requested_module_ok"] is True  # 缓存里是「装着」
    monkeypatch.setattr(
        projectenv,
        "probe_environment",
        lambda python, module=None, **kw: dict(_health(module_ok=False), python=python),
    )  # 之后用户把包卸了
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome.get("ok") is not True and "adopted" not in outcome, outcome
    assert projectenv.remembered_record(project) is None


def test_only_an_unsupported_interpreter_with_the_module_is_not_adopted(tmp_path, monkeypatch):
    """Windows 实测里的 Python 3.7.6 装着 adjustText：不采用，照旧列在 `system_rejected` 里走修复卡片。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    _fake_system(tmp_path, monkeypatch, {"py37": _UNSUPPORTED_37})
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False and "adopted" not in outcome
    assert projectenv.remembered_record(project) is None
    rejected = projectenv.rejected_system_candidates(outcome["system"])
    assert [e["python_version"] for e in rejected] == ["3.7.6"]


def test_a_healthy_interpreter_without_the_module_is_not_adopted(tmp_path, monkeypatch):
    """环境健康但没有那个包：体检本来就判 `project_env_module_missing`（ok=False）——换过去只是换一个报错。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    _fake_system(
        tmp_path,
        monkeypatch,
        {"py312": _health(ok=False, code=projectenv.ERROR_MODULE_MISSING, module_ok=False)},
    )
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False
    assert projectenv.remembered_record(project) is None


@pytest.mark.parametrize(
    "entry, adoptable",
    [
        (_health(), True),
        (_health(support=projectenv.SUPPORT_UNVERIFIED), True),
        (_health(support=projectenv.SUPPORT_UNSUPPORTED), False),
        (_health(support=""), False),
        (_health(module_ok=None), False),  # 没量到 ≠ 有
        (_health(module_ok=False), False),
        (_health(ok=False, code=projectenv.ERROR_UNUSABLE), False),
    ],
)
def test_the_auto_adopt_predicate_names_its_tiers(entry, adoptable):
    """判据明写：支持档在 `AUTO_ADOPT_SUPPORT`（verified / unverified_but_compatible）里、包**确实** import
    得到。不靠「ok 恰好蕴含」——体检的 `ok` 语义哪天放宽，这里不跟着放宽。"""
    got = projectenv.auto_adoptable_system_candidate([dict(entry, python="/x/python")])
    assert (got is not None) is adoptable


def test_with_several_healthy_candidates_the_first_by_priority_wins(tmp_path, monkeypatch):
    """多个候选：按 `system_python_candidates()` 的优先级，第一个健康的就是被采用的那个；它之后的不再体检。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    paths = _fake_system(
        tmp_path,
        monkeypatch,
        {
            "a37": _UNSUPPORTED_37,
            "b312": _health(version="3.12.10"),
            "c313": _health(version="3.13.1"),
        },
    )
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is True and outcome["python"] == paths[1]
    # 第一个健康的（b）之后不该再探 c；b 多出的那一次是采用之前的现场复核（`reprobe_system_candidate`）
    assert _PROBED == [paths[0], paths[1], paths[1]], "第一个健康的（b）之后不该再探 c"
    assert projectenv.remembered_record(project)["path"] == paths[1]


@pytest.mark.parametrize(
    "case",
    ["switch_off", "explicit", "configured", "user_picked", "default_chain", "venv", "mutating"],
)
def test_auto_adoption_never_overrides_a_user_decision(tmp_path, monkeypatch, case):
    """同一个健康候选，下面每一种情形都**不**自动采用，结果回到 ADR 0044 的候选（修复卡片列出它）：

    开关关着 / 全局显式选择 / 设置里指定的 / 用户为本项目挑过的 / 明确选回默认链条 / 项目自己有 venv
    （缺包该装进它）/ 那个环境正在被改动。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    [py] = _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    picked = _touch(tmp_path / "picked" / "python")
    if case == "switch_off":
        monkeypatch.setenv("TAVOTTO_USER_ENV_DISCOVERY", "0")
    elif case == "explicit":
        monkeypatch.setattr(
            engine_pool, "explicit_worker_python", lambda: (picked, engine_pool.SOURCE_ENV)
        )
    elif case == "configured":
        monkeypatch.setattr(engine_pool.config, "worker_python", lambda: picked)
    elif case == "user_picked":
        projectenv.remember(project, picked, automatic=False, trigger="user_selected")
    elif case == "default_chain":
        projectenv.remember_default(project)
    elif case == "venv":
        monkeypatch.setattr(
            projectenv,
            "_resolve_project_venv",
            lambda *a: {"ok": False, "code": projectenv.ERROR_MODULE_MISSING, "venv": ".venv"},
        )
    else:
        monkeypatch.setattr(engine_pool, "is_mutating", lambda p: p == py)
    before = projectenv.remembered_record(project)
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False, case
    assert projectenv.remembered_record(project) == before, case
    # 候选照样在：修复卡片上「改用这台机器上已有的环境」仍是兜底
    assert projectenv.healthy_system_candidate(outcome["system"])["python"] == py, case


def test_system_adoption_holds_the_environment_through_probe_and_commit(tmp_path, monkeypatch):
    """第二层自动采用的现场再体检 + 提交整段占住目标环境（`envlease.inspecting`）：写入决定的那一刻，另一个项目
    要往这个环境装包会被拒；持租约期间 `remember` 不回头要安装租约（要的话采用会被拒、下面断言不成立）。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    [py] = _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    real = projectenv.remember
    install: list = []

    def remember_while_another_project_installs(*a, **k):
        try:
            with envlease.mutating("other-project-install", py):
                install.append("started")
        except envlease.EnvironmentBusy as busy:
            install.append(busy.code)
        return real(*a, **k)

    monkeypatch.setattr(projectenv, "remember", remember_while_another_project_installs)
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert install == [envlease.ENVIRONMENT_MUTATING]
    assert outcome["ok"] is True and projectenv.remembered_record(project)["path"] == py
    with envlease.mutating("later-install", py):  # 采用结束，租约放掉
        pass


def test_system_adoption_refuses_an_environment_an_install_took_after_the_filter(
    tmp_path, monkeypatch
):
    """`is_mutating` 过滤放行之后装包才开始：决定不能落在装包中的环境上，结果回到修复卡片的候选。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    [py] = _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    monkeypatch.setattr(engine_pool, "is_mutating", lambda p: False)  # 过滤时还没人在装
    with envlease.mutating("other-project-install", py):
        outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False
    assert projectenv.remembered_record(project) is None


def _fake_project_venv(tmp_path, monkeypatch, health):
    """项目里有一个 `.venv`（假的，体检由替身给结论）；回它的解释器路径。"""
    project = tmp_path / "p"
    project.mkdir()
    py = _touch(tmp_path / "p" / ".venv" / "bin" / "python")
    venv = str(tmp_path / "p" / ".venv")
    monkeypatch.setattr(projectenv, "discover", lambda *a, **k: [venv])
    monkeypatch.setattr(projectenv, "interpreter_of", lambda *a, **k: py)
    monkeypatch.setattr(
        projectenv,
        "probe_environment",
        lambda python, module=None, **kw: dict(health, python=python),
    )
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/builtin/py", "bundled")
    )
    monkeypatch.setattr(engine_pool, "system_python_candidates", lambda **_: [])
    return project, py


def test_project_venv_adoption_holds_the_environment_through_probe_and_commit(
    tmp_path, monkeypatch
):
    """项目 `.venv` 接手的现场再体检 + 提交整段占住这个 venv（`envlease.inspecting`，#979，与系统解释器那一支
    同一条）：写入决定的那一刻，另一个项目要往这个 venv 装包会被拒；持租约期间 `remember` 不回头要安装租约。"""
    _auto_on(monkeypatch)
    project, py = _fake_project_venv(tmp_path, monkeypatch, _health())
    real = projectenv.remember
    install: list = []

    def remember_while_another_project_installs(*a, **k):
        try:
            with envlease.mutating("other-project-install", py):
                install.append("started")
        except envlease.EnvironmentBusy as busy:
            install.append(busy.code)
        return real(*a, **k)

    monkeypatch.setattr(projectenv, "remember", remember_while_another_project_installs)
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert install == [envlease.ENVIRONMENT_MUTATING]
    assert outcome["ok"] is True and projectenv.remembered_record(project)["path"] == py
    with envlease.mutating("later-install", py):  # 接手结束，租约放掉
        pass


def test_project_venv_adoption_refuses_a_venv_an_install_took_after_the_filter(
    tmp_path, monkeypatch
):
    """`is_mutating` 过滤放行之后装包才开始：决定不能落在装包中的 venv 上（#979）。"""
    _auto_on(monkeypatch)
    project, py = _fake_project_venv(tmp_path, monkeypatch, _health())
    monkeypatch.setattr(engine_pool, "is_mutating", lambda p: False)  # 过滤时还没人在装
    with envlease.mutating("other-project-install", py):
        outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False
    assert outcome["code"] == envlease.ENVIRONMENT_MUTATING
    assert projectenv.remembered_record(project) is None


def test_project_venv_adoption_refuses_a_venv_being_installed_into_at_the_filter(
    tmp_path, monkeypatch
):
    """对照：过滤时装包已在跑，同样不接手、也不体检。"""
    _auto_on(monkeypatch)
    project, py = _fake_project_venv(tmp_path, monkeypatch, _health())
    with envlease.mutating("other-project-install", py):
        outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False
    assert projectenv.remembered_record(project) is None


def test_project_venv_adoption_reprobes_inside_the_lease(tmp_path, monkeypatch):
    """租约外的体检只用来挑 venv：之后、拿租约之前包被卸掉，租约内的现量不过 → 不接手（#979）。"""
    _auto_on(monkeypatch)
    project, py = _fake_project_venv(tmp_path, monkeypatch, _health())
    verdicts = iter([_health(), _health(ok=False, code=projectenv.ERROR_UNUSABLE)])
    monkeypatch.setattr(
        projectenv,
        "probe_environment",
        lambda python, module=None, **kw: dict(next(verdicts), python=python),
    )
    outcome = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert outcome["ok"] is False
    assert projectenv.remembered_record(project) is None


def test_auto_adoption_happens_once_per_build(tmp_path, monkeypatch):
    """防循环沿用 venv 那一层的 `mark_attempted`：同一 (项目, 脚本) 一次 build 最多自动切一次。"""
    _auto_on(monkeypatch)
    project = tmp_path / "p"
    project.mkdir()
    _fake_system(tmp_path, monkeypatch, {"py312": _health()})
    assert engine_pool.try_project_env(str(project), "fig.py", "adjustText")["ok"] is True
    again = engine_pool.try_project_env(str(project), "fig.py", "adjustText")
    assert again["code"] == engine_pool.PROJECT_ENV_ALREADY_ATTEMPTED
