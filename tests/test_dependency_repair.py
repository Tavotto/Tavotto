"""Compatibility Bridge Session 7B：受控依赖修复（ADR 0019）。

四层看护，与 ADR 的四条边界一一对应：

* **解析**：import 名 ≠ 包名（`PIL → Pillow`）；项目声明压过 curated；
  **未知 import 绝不因为同名被安装**；包名语法是安全边界（pip 自己会把
  `-r` / `--index-url` 解析成选项，argv 是 list 挡不住这个）。
* **授权**：没有计划就装不了东西；计划绑死 (项目, 环境, 需求)，执行端一个
  字节都不从请求体里读；环境在确认期间变过 → stale。
* **安全**：内置 runtime **永远**不是安装目标；`<python> -m pip`、
  `shell=False`、wheels-only、不 `--upgrade`。
* **生命周期**：安装期间那个环境上的 worker 全停、新会话被拒；装完旧会话
  作废、新会话用新解释器；**A 项目装包不影响 B 项目**。

真安装用例**不联网**：临时目录里手工造一个纯 Python wheel，用 pip 自己的
`PIP_FIND_LINKS` + `PIP_NO_INDEX` 指过去（那正是「用 pip 自己的 index 配置」
这条决策的可测形态）。断言必须证明**包真的进了那个 venv**，不是「字符串
选中了某条路径」。
"""

import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from support.dependency_repair import (
    FIXTURE_DIST,
    FIXTURE_IMPORT,
    WORKER_PY,
    build_wheel,
    needs_worker,
    real_venv,
    site_packages,
    wait_for,
)
from tavotto.engine import (
    deprepair,
    depresolve,
    envlease,
    managedenv,
    pool as engine_pool,
    projectenv,
)

#: fixture（clean_state / project / client / wheelhouse）以插件形式挂进来，
#: 不 import 名字——那样 fixture 名会与用例参数名互相遮蔽。
pytest_plugins = ("support.dependency_repair",)


@pytest.fixture(autouse=True)
def _clean(clean_state):
    """本文件每条用例前后都清一遍模块级状态（实现在 support 里，只有一份）。"""


def _publish_fixture_wheel(python: str) -> None:
    """假 pip 成功也要留下真实提供者证据；后续核验仍读目标 venv 的 metadata。"""
    venv = Path(python).parent.parent
    assert (venv / "pyvenv.cfg").is_file(), "只写测试创建的 venv，不能写宿主环境"
    wheel = build_wheel(venv / "fixture-wheelhouse")
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(site_packages(venv))


# ===========================================================================
# 一、解析：import 名不是包名
# ===========================================================================
@pytest.mark.parametrize(
    "import_name,distribution",
    [
        ("PIL", "Pillow"),
        ("cv2", "opencv-python"),
        ("sklearn", "scikit-learn"),
        ("skimage", "scikit-image"),
        ("yaml", "PyYAML"),
        ("bs4", "beautifulsoup4"),
        ("dateutil", "python-dateutil"),
        ("fitz", "PyMuPDF"),
        ("pymupdf", "PyMuPDF"),
    ],
)
def test_import_names_are_not_distribution_names(tmp_path, import_name, distribution):
    """`pip install PIL` 装到的是**另一个包**——这条表就是为它存在的。"""
    req = depresolve.resolve(tmp_path, import_name)
    assert req is not None, f"{import_name} 应该解析得出来"
    assert req.distribution == distribution
    assert req.resolution_source == depresolve.SOURCE_CURATED
    assert req.installable


def test_same_name_packages_still_need_explicit_registration(tmp_path):
    """同名也要显式登记：`同名 = 可信` 正是抢注攻击的入口。"""
    assert depresolve.resolve(tmp_path, "lmfit").distribution == "lmfit"
    assert depresolve.resolve(tmp_path, "astropy").distribution == "astropy"


@pytest.mark.parametrize(
    "import_name,distribution",
    [
        ("lxml", "lxml"),  # python-docx 的硬依赖；真实 Windows 用户报「找不到安装包」
        ("xlsxwriter", "xlsxwriter"),
        ("xlwt", "xlwt"),
        ("docxtpl", "docxtpl"),
        ("reportlab", "reportlab"),
        ("markdown", "markdown"),
        ("jinja2", "jinja2"),
        ("tifffile", "tifffile"),
        ("imageio", "imageio"),
        ("pyreadstat", "pyreadstat"),
        ("odf", "odfpy"),  # import 名 ≠ 包名，走 CURATED
        ("docx", "python-docx"),
    ],
)
def test_report_and_document_packages_resolve_as_installable(tmp_path, import_name, distribution):
    """生成报告 / 读写文档与表格的高频包：登记前落在「未知」，引导卡只报缺包、没有一键装。"""
    req = depresolve.resolve(tmp_path, import_name)
    assert req is not None, f"{import_name} 应该解析得出来"
    assert req.distribution == distribution
    assert req.resolution_source == depresolve.SOURCE_CURATED
    assert req.installable


@pytest.mark.parametrize("import_name", ["pypdf", "PyPDF2"])
def test_pdf_stitching_imports_resolve_as_installable(tmp_path, import_name):
    """拼图脚本 `import pypdf` / `import PyPDF2`：登记前落在「未知」，只能报缺包、没有一键装。"""
    req = depresolve.resolve(tmp_path, import_name)
    assert req is not None, f"{import_name} 应该解析得出来"
    assert req.distribution == import_name
    assert req.resolution_source == depresolve.SOURCE_CURATED
    assert req.installable


@pytest.mark.parametrize("import_name", ["pygal", "pygal_maps_world"])
def test_pygal_world_map_resolves_to_its_own_distribution(tmp_path, import_name):
    """`import pygal_maps_world`：登记前「不认识它」，用户手填成 `pygal` 装完仍 import 不到。"""
    req = depresolve.resolve(tmp_path, import_name)
    assert req is not None, f"{import_name} 应该解析得出来"
    assert req.distribution == import_name
    assert req.resolution_source == depresolve.SOURCE_CURATED
    assert req.installable


def test_an_unknown_import_is_never_installable(tmp_path):
    """**负向反证 #3**：未知 import 不许按同名装。

    把 `depresolve.resolve` 改成 `return DependencyRequirement(m, m, ...)`
    这条就红——那正是「pip install <traceback 里的字符串>」这条供应链路径。
    """
    for name in ("my_lab_tools", "internal_utils", "totally_made_up_xyz"):
        assert depresolve.resolve(tmp_path, name) is None
        assert depresolve.curated_distribution(name) is None


def test_project_declared_wins_and_carries_the_specifier(tmp_path):
    """项目自己声明过 → 用**它的**包名与版本约束（最可信的一档）。"""
    (tmp_path / "requirements.txt").write_text(
        "# 注释\nlmfit>=1.3\nPillow >= 10\n", encoding="utf-8"
    )
    lmfit = depresolve.resolve(tmp_path, "lmfit")
    assert lmfit.resolution_source == depresolve.SOURCE_PROJECT_DECLARED
    assert lmfit.requirement() == "lmfit>=1.3"
    # `import PIL` + `Pillow>=10`：要 curated 与项目声明两档合起来才成立
    pil = depresolve.resolve(tmp_path, "PIL")
    assert (pil.distribution, pil.specifier) == ("Pillow", ">=10")
    assert pil.resolution_source == depresolve.SOURCE_PROJECT_DECLARED


def test_a_private_package_becomes_installable_once_the_project_declares_it(tmp_path):
    """私有包 curated 里当然没有——但项目自己声明过就是可信证据。"""
    assert depresolve.resolve(tmp_path, "my_lab_tools") is None
    (tmp_path / "requirements.txt").write_text("my-lab-tools==2.1\n", encoding="utf-8")
    req = depresolve.resolve(tmp_path, "my_lab_tools")
    assert req.resolution_source == depresolve.SOURCE_PROJECT_DECLARED
    assert req.requirement() == "my_lab_tools==2.1"


def test_pyproject_dependencies_are_read(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "paper"\n'
        'dependencies = ["astropy>=6", "opencv-python"]\n'
        'classifiers = ["Programming Language :: Python"]\n',
        encoding="utf-8",
    )
    assert depresolve.resolve(tmp_path, "astropy").specifier == ">=6"
    cv2 = depresolve.resolve(tmp_path, "cv2")
    assert cv2.resolution_source == depresolve.SOURCE_PROJECT_DECLARED
    # classifiers 那种数组不是依赖声明，绝不能被当成「项目声明过」
    assert "programming-language-::-python" not in depresolve.project_declared(tmp_path)


def test_declaration_files_are_never_modified(tmp_path):
    """只读解析：解析完那两个文件必须一个字节都没变。"""
    req = tmp_path / "requirements.txt"
    req.write_text("lmfit>=1.3\n", encoding="utf-8")
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\ndependencies = ["astropy"]\n', encoding="utf-8")
    before = (req.read_bytes(), pyproject.read_bytes())
    depresolve.resolve(tmp_path, "lmfit")
    depresolve.resolve(tmp_path, "astropy")
    assert (req.read_bytes(), pyproject.read_bytes()) == before


def test_malformed_metadata_does_not_block_repair(tmp_path):
    """坏掉的 pyproject 只意味着「这一档解析源不可用」，不该连坐 curated。"""
    (tmp_path / "pyproject.toml").write_text(
        "[project\nthis is not toml at all ][[[\n", encoding="utf-8"
    )
    req = depresolve.resolve(tmp_path, "PIL")
    assert req is not None and req.distribution == "Pillow"


# ===========================================================================
# 二、包名语法是安全边界（不是输入校验）
# ===========================================================================
@pytest.mark.parametrize(
    "hostile",
    [
        "-r evil.txt",
        "-revil.txt",
        "--index-url=https://evil.example/simple",
        "--index-url https://evil.example/simple",
        "--target=/tmp/anywhere",
        "https://evil.example/pkg.whl",
        "git+https://github.com/evil/pkg.git",
        "file:///etc/passwd",
        "../local-package",
        "./local",
        "pkg @ https://evil.example/pkg.whl",
        "pkg[extra]",
        'pkg;os_name=="nt"',
        "lmfit==1.3 --index-url http://evil.example",
        "pkg==$(id)",
        "pkg|cat /etc/passwd",
        "pkg&&whoami",
        "pkg`id`",
        "",
        "  ",
    ],
)
def test_package_option_injection_is_rejected(hostile):
    """**负向反证 #4**：pip 自己会把这些解析成选项，`shell=False` 挡不住。

    放行任何一条这条用例就红——`--index-url` 能把安装源整个换掉，`-r` 能读
    任意需求文件，`--target` 能装到任意目录。
    """
    assert depresolve.parse_requirement(hostile) is None
    assert depresolve.from_user_input("x", hostile) is None


@pytest.mark.parametrize(
    "ok,name,spec",
    [
        ("lmfit", "lmfit", ""),
        ("lmfit>=1.3", "lmfit", ">=1.3"),
        ("scikit-learn==1.4.2", "scikit-learn", "==1.4.2"),
        ("pkg~=1.2", "pkg", "~=1.2"),
        ("pkg>=1.2,<2", "pkg", ">=1.2,<2"),
    ],
)
def test_the_allowed_grammar_is_exactly_these_shapes(ok, name, spec):
    assert depresolve.parse_requirement(ok) == (name, spec)


def test_a_hostile_requirement_never_reaches_pip(tmp_path):
    """第二道门：真正拼 argv 之前再验一次形状。"""
    code, out = deprepair._pip_install(sys.executable, "-r evil.txt", threading.Event(), None)
    assert code == deprepair.ERROR_REQUIREMENT_INVALID
    assert "evil" in out  # 如实回显被拒的那一串，不假装无事发生


# ===========================================================================
# 三、内置 runtime 永远不是安装目标
# ===========================================================================
def test_the_bundled_runtime_is_never_a_mutation_target(project, monkeypatch):
    """**负向反证 #1**：把内置解释器当安装目标，这条必须红。

    做法是把「哪条路径是内置 runtime」钉死，然后把 pip 执行层换成记录器——
    整条修复链上出现的每一条 argv 都不许以它开头。
    """
    fake_bundled = str(project / "fake-bundled" / "python")
    Path(fake_bundled).parent.mkdir(parents=True, exist_ok=True)
    Path(fake_bundled).write_text("", encoding="utf-8")
    monkeypatch.setattr(engine_pool.runtime, "bundled_python", lambda: fake_bundled)

    seen: list[list[str]] = []

    def _record(argv, *a, **kw):
        seen.append(list(argv))
        raise AssertionError("这条用例不该真的执行任何子进程")

    monkeypatch.setattr(deprepair.subprocess, "Popen", _record)
    monkeypatch.setattr(deprepair.subprocess, "run", _record)
    monkeypatch.setattr(managedenv.subprocess, "run", _record)

    # 目标环境的挑选**只从发现结果里取**，调用方给不了路径。
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", "lmfit", target_kind=deprepair.TARGET_PROJECT_VENV
        )
    assert err.value.code == projectenv.ERROR_NOT_FOUND
    assert not [argv for argv in seen if engine_pool.same_python(argv[0], fake_bundled)]


def test_pip_argv_is_a_list_wheels_only_and_never_upgrades():
    """安装命令逐字节钉住——它是这个子系统唯一会往磁盘写东西的地方。"""
    argv = deprepair.pip_install_argv("/env/bin/python", "lmfit>=1.3")
    assert argv == [
        "/env/bin/python",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--only-binary=:all:",
        "lmfit>=1.3",
    ]
    assert "--upgrade" not in argv, "默认升级会把用户的科学栈整体换掉"
    assert argv[0] != "pip", "绝不用 PATH 上的 pip：它属于哪个解释器全看 PATH"
    assert all(isinstance(a, str) for a in argv)


@pytest.mark.parametrize(
    "output,code",
    [
        (
            "ERROR: Could not find a version that satisfies the requirement zzz "
            "(from versions: none)",
            deprepair.ERROR_NOT_FOUND,
        ),
        (
            "ERROR: Could not find a version that satisfies the requirement zzz "
            "(from versions: 1.0, 2.0)",
            deprepair.ERROR_REQUIRES_BUILD,
        ),
        (
            "WARNING: Retrying (Retry(total=4)) after connection broken by "
            "NewConnectionError\nERROR: Could not find a version that satisfies "
            "the requirement zzz (from versions: none)",
            deprepair.ERROR_NETWORK,
        ),
        ("ERROR: ResolutionImpossible: for help visit …", deprepair.ERROR_CONFLICT),
        ("ERROR: something else entirely", deprepair.ERROR_FAILED),
    ],
)
def test_pip_failures_get_distinguishable_codes(output, code):
    """「没网」与「没这个包」在 pip 输出里只差一句，用户要做的事完全不同。

    网络判据**排在前面**：断网时 pip 两句都会打，只看后一句会把「没网」
    报成「这个包不存在」。
    """
    assert deprepair.classify_pip_failure(output) == code


# ===========================================================================
# 四、授权与 TOCTOU
# ===========================================================================
def test_install_endpoint_refuses_without_a_plan(client, project):
    """**负向反证 #2**：没有计划就装不了东西——后端**自己**是能力边界。

    「按钮理论上不会调这个接口」不是边界。计划 id 不可猜、绑定项目、有有效期。
    """
    from tavotto import app as m

    m.open_project(str(project))
    for body in (
        {},
        {"plan_id": ""},
        {"plan_id": "made-up"},
        {"plan_id": "x", "python": sys.executable, "distribution": "evil-package"},
    ):
        resp = client.post("/api/engine/dependency/install", json=body)
        assert resp.status_code == 409, body
        assert resp.get_json()["code"] == deprepair.ERROR_NOT_ALLOWED


def test_direct_install_call_refuses_an_unknown_plan():
    """API 之外也一样：`install()` 只认计划，不认参数。"""
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install("not-a-real-plan", confirmed_impact="x")
    assert err.value.code == deprepair.ERROR_NOT_ALLOWED


@needs_worker
def test_the_plan_binds_the_requirement_not_the_request(project, monkeypatch):
    """**负向反证 #10**：换掉请求里的包名，装的仍然是计划里那个。

    执行端如果按请求体里的 distribution 走，一个构造出来的请求就能把
    「装 lmfit 到项目环境」换成「装别的东西」。
    """
    venv = real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    assert plan.requirement.distribution.replace("_", "-") == FIXTURE_DIST
    assert plan.python == projectenv.interpreter_of(venv)

    installs: list[str] = []

    def _install_fixture(py, req, ev, log, **_):
        installs.append(req)
        _publish_fixture_wheel(py)
        return "", ""

    monkeypatch.setattr(deprepair, "_pip_install", _install_fixture)
    monkeypatch.setattr(deprepair, "_run", lambda argv, timeout: (0, "pip 24.0"))
    monkeypatch.setattr(
        deprepair.projectenv, "probe_environment", lambda py, mod=None: {"ok": True, "python": py}
    )
    monkeypatch.setattr(deprepair, "worker_self_test", lambda py: {"ok": True})
    monkeypatch.setattr(deprepair, "installed_version", lambda py, dist: "1.0")

    deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert installs == [plan.requirement.requirement()]


@needs_worker
def test_a_changed_environment_makes_the_plan_stale(project):
    """确认期间环境被换过 → `repair_plan_stale`，让用户重新看一遍再决定。"""
    venv = real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    # venv 被删掉重建 = 另一个环境了（哪怕路径一模一样）
    cfg = venv / "pyvenv.cfg"
    cfg.write_text(cfg.read_text(encoding="utf-8") + "# 变了\n", encoding="utf-8")
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_PLAN_STALE


@needs_worker
def test_repair_rounds_are_capped(project, monkeypatch):
    """**负向反证 #8**：修复轮次有上限，不会无限循环。

    把 `MAX_DEPENDENCY_REPAIR_ROUNDS` 去掉这条就红——「装完还缺、再装还缺」
    会把用户拖进一个永远转圈的界面。
    """
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    for _ in range(deprepair.MAX_DEPENDENCY_REPAIR_ROUNDS):
        deprepair._note_round(str(project), "figure.py")
    assert deprepair.rounds_remaining(str(project), "figure.py") == 0
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
        )
    assert err.value.code == deprepair.ERROR_ROUNDS_EXHAUSTED
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, None)
    assert offer["code"] == deprepair.ERROR_ROUNDS_EXHAUSTED
    assert offer["targets"] == []


def test_an_unresolvable_module_gets_no_install_target(project):
    """解析不出包名时**不提供**一键安装，只给手动出口。"""
    offer = deprepair.offer(str(project), "figure.py", "my_lab_tools", None)
    assert offer["requirement"] is None
    assert offer["code"] == deprepair.ERROR_UNRESOLVED
    assert offer["targets"] == []
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", "my_lab_tools", target_kind=deprepair.TARGET_MANAGED
        )
    assert err.value.code == deprepair.ERROR_UNRESOLVED


def test_user_specified_package_still_goes_through_the_grammar(project):
    """用户手填的包名可以救私有包，但语法关一视同仁。"""
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project),
            "figure.py",
            "my_lab_tools",
            target_kind=deprepair.TARGET_MANAGED,
            user_distribution="-r evil.txt",
        )
    assert err.value.code == deprepair.ERROR_REQUIREMENT_INVALID


# ===========================================================================
# 五、worker 生命周期
# ===========================================================================
class _FakeWorker:
    """只实现 `pool` 在这条路上会用到的那几个方法。"""

    def __init__(self, python: str, script: str = "figure.py"):
        self.python = python
        self.script_name = script
        self.entry = "__main__"
        self.last_used = time.time()
        self.closed = False

    def alive(self) -> bool:
        return not self.closed

    def shutdown(self) -> bool:
        self.closed = True
        return True


def test_workers_on_the_mutating_environment_are_stopped(monkeypatch):
    """**负向反证 #7**：安装期间旧 worker 还能渲染，这条必须红。

    磁盘上的 site-packages 正在变，而已经起来的解释器的 `sys.modules`、
    已加载的动态库、import 缓存都不会跟着变——让它继续接请求，用户看到的
    是「装完了还是老错误」，或者更糟：半新半旧的一次 import。
    """
    mine = _FakeWorker("/env/a/bin/python")
    other = _FakeWorker("/env/b/bin/python", "another.py")
    monkeypatch.setitem(engine_pool._workers, ("/p1", "figure.py"), mine)
    monkeypatch.setitem(engine_pool._workers, ("/p2", "another.py"), other)
    monkeypatch.setattr(engine_pool, "_pending_retirements", {})
    monkeypatch.setattr(
        engine_pool.threading,
        "Thread",
        lambda target, args=(), **kw: type("T", (), {"start": lambda s: target(*args)})(),
    )

    with engine_pool.mutating_environment(
        engine_pool.env_key_of("/env/a/bin/python"), "/env/a/bin/python"
    ):
        assert mine.closed, "这个环境上的会话必须停掉"
        assert not other.closed, "**别的**环境上的会话不该被牵连"
        assert engine_pool.is_mutating("/env/a/bin/python")
        assert not engine_pool.is_mutating("/env/b/bin/python")
    assert not engine_pool.is_mutating("/env/a/bin/python")


def test_a_new_session_is_refused_while_the_environment_is_mutating(project, monkeypatch):
    """安装期间不许起新会话——半装完的包 import 到一半是最难解释的失败。"""
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda d=None, **kw: ("/env/a/bin/python", "system")
    )
    with engine_pool.mutating_environment(engine_pool.env_key_of("/env/a/bin/python"), ""):
        with pytest.raises(engine_pool.WorkerError) as err:
            engine_pool.get("figure.py", str(project), "__main__")
        assert err.value.code == engine_pool.ENVIRONMENT_MUTATING


def test_rebuild_and_install_are_mutually_exclusive(tmp_path, monkeypatch):
    """**负向反证**：重建与安装拿的必须是**同一把**环境锁。

    Codex 评审 P1 指出的形状：重建当时拿 `tavotto_managed:<项目指纹>` 这个
    合成 key，而 install 拿的是**解释器路径** key——两把锁互不相干，于是
    「一个已形成的 plan 往正被删除的 venv 里 pip install」这条竞态是敞开的。
    把 `mutating_environment(key, existing)` 的第二个参数去掉，这条就红。
    """
    project = tmp_path / "paper"
    project.mkdir()
    managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
    python = managedenv.venv_python(project)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("", encoding="utf-8")
    managedenv.mark_ready(project)

    # 重建拿锁期间，install 那条路（按解释器路径判）必须被挡住。U04 起重建是「建新的一代」
    # （`_run_generation_locked`），锁 = 合成 key + active 那一代的解释器；探针放在建代之前
    # 一定会走到的那一步（`base_python`），不真的建环境。
    seen: list[bool] = []

    def _spy():
        seen.append(engine_pool.is_mutating(str(python)))
        raise deprepair.RepairError(deprepair.ERROR_MANAGED_CREATE_FAILED, "stop")

    monkeypatch.setattr(deprepair, "base_python", _spy)
    with pytest.raises(deprepair.RepairError):
        deprepair.rebuild_managed(project)
    assert seen == [True], "重建期间那条解释器路径必须处于「正在改动」状态"
    # 出来之后锁要干净地放掉（按归属清，不是按进入时那几个 key）
    assert not engine_pool.is_mutating(str(python))
    assert not envlease.is_mutating_key(deprepair._env_key(deprepair.TARGET_MANAGED, "", project))


def test_two_installs_on_one_environment_do_not_overlap():
    """同一个环境上不允许并发 pip；**不同**环境互不阻塞。"""
    key_a = engine_pool.env_key_of("/env/a/bin/python")
    key_b = engine_pool.env_key_of("/env/b/bin/python")
    with engine_pool.mutating_environment(key_a, ""):
        with pytest.raises(engine_pool.EnvironmentBusy):
            with engine_pool.mutating_environment(key_a, ""):
                pass
        with engine_pool.mutating_environment(key_b, ""):
            pass  # 另一个环境照常


# ===========================================================================
# 六、受管环境
# ===========================================================================
def test_managed_environments_are_project_scoped(tmp_path):
    """**负向反证 #9**：所有项目共用一个受管环境，这条必须红。

    共用会让它慢慢变成依赖垃圾桶：A 项目要 numpy 1.x、B 项目要 2.x，
    后装的把先装的顶掉，症状是「昨天还好好的图今天画不出来了」。
    """
    a, b = tmp_path / "paper-a", tmp_path / "paper-b"
    a.mkdir()
    b.mkdir()
    assert managedenv.env_dir(a) != managedenv.env_dir(b)
    assert managedenv.venv_python(a) != managedenv.venv_python(b)
    # 同一个项目、不同大小写/写法的路径必须是同一个环境
    assert managedenv.project_fingerprint(a) == managedenv.project_fingerprint(str(a) + os.sep)


def test_managed_environment_lives_in_the_data_dir_not_in_the_project(tmp_path):
    """绝不建在用户项目里：那会进他的 git、被同步、被 `rm -rf` 掉。"""
    from tavotto.engine import config as engine_config

    project = tmp_path / "paper"
    project.mkdir()
    env = managedenv.env_dir(project)
    assert env.is_relative_to(engine_config.data_dir())
    assert not env.is_relative_to(project)
    # 目录名是指纹而不是路径：数据目录里不该出现用户的课题名
    assert "paper" not in env.name


def test_a_half_built_managed_environment_is_not_reused(tmp_path):
    """建到一半（取消 / 失败）的环境下次不直接复用。"""
    project = tmp_path / "paper"
    project.mkdir()
    managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
    managedenv.venv_python(project).parent.mkdir(parents=True, exist_ok=True)
    managedenv.venv_python(project).write_text("", encoding="utf-8")
    assert managedenv.python_of(project) is None  # state=incomplete
    managedenv.mark_ready(project)
    assert managedenv.python_of(project) is not None
    managedenv.mark_incomplete(project, "安装被取消")
    assert managedenv.python_of(project) is None


def test_a_directory_we_did_not_create_is_never_adopted(tmp_path):
    """`created_by_tavotto` 不为真的一律不认——路径对不等于是我们建的。"""
    project = tmp_path / "paper"
    project.mkdir()
    path = managedenv.manifest_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": managedenv.SCHEMA, "state": "ready"}), encoding="utf-8")
    assert managedenv.read_manifest(project) is None
    assert managedenv.python_of(project) is None


def test_the_manifest_records_what_we_installed(tmp_path):
    """重建要照着这份装回去，所以它必须如实、且同一个包只留最后一笔。"""
    project = tmp_path / "paper"
    project.mkdir()
    managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
    managedenv.record_install(
        project,
        import_name="lmfit",
        distribution="lmfit",
        requested_specifier=">=1.3",
        resolved_version="1.3.2",
        reason="missing_dependency",
    )
    managedenv.record_install(
        project,
        import_name="lmfit",
        distribution="lmfit",
        requested_specifier="",
        resolved_version="1.3.3",
        reason="missing_dependency",
    )
    managedenv.record_install(
        project,
        import_name="PIL",
        distribution="Pillow",
        requested_specifier="",
        resolved_version="11.0.0",
        reason="missing_dependency",
    )
    assert managedenv.installed_requirements(project) == ["lmfit==1.3.3", "Pillow==11.0.0"]
    # 诊断视图只出包名、版本与来源枚举（缺包修复 / 用户装的），不出请求约束
    # （能少给就少给；`reason` 是两值枚举，不是用户内容——包管理页按它分来源）
    installed = managedenv.state(project)["installed"]
    assert installed == [
        {"distribution": "lmfit", "resolved_version": "1.3.3", "reason": "missing_dependency"},
        {"distribution": "Pillow", "resolved_version": "11.0.0", "reason": "missing_dependency"},
    ]


@needs_worker
def test_the_worker_self_test_really_runs_a_worker():
    """第三层验证不是形式主义：它真的起一个 worker 并跑通一次 build。

    断言「捕获到了图」而不是「函数返回了 True」——后者一个 `return {"ok":
    True}` 的桩也能满足。
    """
    ok = deprepair.worker_self_test(WORKER_PY)
    assert ok["ok"] is True, ok
    assert ok["figures"] >= 1, "跑通了却一张图都没捕获，那不算 worker 能用"


@needs_worker
def test_self_test_does_not_trip_the_safe_guards(monkeypatch):
    """TVD-FTH9：自检的布局要照真实运行——输出目录与会话沙盒不在守卫眼里的「真实图库」里。

    旧布局把自检脚本放在临时根，`out/` 与 `sandbox/` 都是它的子目录：worker **自己**写预览、改名
    `.part`、清旧代目录全被当成「删 / 改真实图库文件」拦下（stderr 一串 `[guard]`）。这些写入要是落在
    脚本运行期间、随后又被读到，整次自检就判 `safe_file_operation_blocked`（Windows 用户三次都是这个码）。
    判据问的是守卫有没有出手，不是自检过没过：旧布局在这里也「过」，只是引擎的输出被悄悄吞了。"""
    seen = {}
    real_popen = deprepair.subprocess.Popen

    class _Recording(real_popen):
        def communicate(self, *a, **kw):
            out, err = super().communicate(*a, **kw)
            seen["stderr"] = err or ""
            return out, err

    monkeypatch.setattr(deprepair.subprocess, "Popen", _Recording)
    out = deprepair.worker_self_test(WORKER_PY)
    assert out.get("ok") is True, out
    guard = [line for line in seen["stderr"].splitlines() if line.startswith("[guard]")]
    assert guard == []


@needs_worker
def test_imports_can_pass_while_the_worker_still_cannot_run(project, monkeypatch):
    """**负向反证 #14**：装完不做 worker 自检，这条必须红。

    前两层（import 那个包 / import matplotlib）在这里**刻意都放行**——真实
    世界里「import 得到但跑不起来」正是这个形状：字体缓存目录不可写、某个
    `.so` 只在子进程里崩、后端起不来。只有真跑一次 worker 才看得见。
    """
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    monkeypatch.setattr(deprepair, "_run", lambda argv, t: (0, "pip 24.0"))

    def _install_fixture(py, *args, **kwargs):
        _publish_fixture_wheel(py)
        return "", "ok"

    monkeypatch.setattr(deprepair, "_pip_install", _install_fixture)
    monkeypatch.setattr(deprepair, "installed_version", lambda py, dist: "1.0")
    # 第一、二层：都说没问题
    monkeypatch.setattr(
        deprepair.projectenv, "probe_environment", lambda py, mod=None: {"ok": True, "python": py}
    )
    # 第三层：worker 起不来（这里用「worker 脚本不在」构造，症状与上面那几种
    # 真实成因一致——子进程根本跑不起来）
    monkeypatch.setattr(engine_pool, "WORKER_PY", project / "no-such-worker.py")
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_SELFTEST_FAILED


def test_managed_venv_creation_is_isolated_and_minimal(tmp_path, monkeypatch):
    """新建的受管环境**不带 `--system-site-packages`**，且只装 matplotlib。

    这两条正是 E2E 的离线 fixture 放宽掉的东西（那边不联网，装不了
    matplotlib），所以必须在这里逐字节钉住——否则「离线 fixture 好使」会
    掩盖「生产上建出来的环境根本不隔离」。

    不隔离的后果：基础解释器上的一次升级会当场改变这个项目的渲染结果，
    而「隔离环境」四个字是它相对项目 `.venv` 的全部卖点。
    """
    project = tmp_path / "paper"
    project.mkdir()
    seen: list[list[str]] = []
    monkeypatch.setattr(
        managedenv, "_run", lambda argv, timeout: (seen.append(list(argv)), (1, "stub"))[1]
    )
    managedenv.create_venv(project, "/base/python")
    assert seen == [["/base/python", "-m", "venv", str(managedenv.venv_dir(project))]]
    assert "--system-site-packages" not in seen[0]
    # numpy 由 matplotlib 带进来；pandas / scipy / seaborn 不预装——脚本真要
    # 用时会走同一条 missing_dependency 修复路。
    assert managedenv.BASE_PACKAGES == ("matplotlib",)


def test_a_venv_whose_interpreter_does_not_start_is_not_built(tmp_path, monkeypatch):
    """建 venv 的判据量的是真依赖的那一步：`-m venv` 退出 0、目录齐全，但里面的 python 起不来（venvlauncher 找不到
    真解释器——Windows 上撞到过）= 没建成，detail 说清是哪一步；起得来才算建成。空输出的失败也要说得出来。"""
    project = tmp_path / "paper"
    project.mkdir()
    gen = "g-test"
    target = managedenv.generation_python(project, gen)

    def _fake_run(argv, timeout):
        if argv[1:3] == ["-m", "venv"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"MZ")  # 目录齐全、文件在
            return 0, ""
        assert argv[0] == str(target) and argv[1] == "-I"  # 建完必须起一次里面的解释器
        return 1, "No Python at '/gone/python.exe'"

    monkeypatch.setattr(managedenv, "_run", _fake_run)
    ok, detail = managedenv.create_generation_venv(project, gen, "/base/python")
    assert ok is False
    assert "起不来" in detail and "No Python at" in detail

    def _fake_run_ok(argv, timeout):
        if argv[1:3] == ["-m", "venv"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"MZ")
            return 0, ""
        return 0, str(target.parent.parent)

    monkeypatch.setattr(managedenv, "_run", _fake_run_ok)
    ok, _ = managedenv.create_generation_venv(project, gen, "/base/python")
    assert ok is True

    # 一个字不吐的失败：detail 至少带退出码，别交回空串
    monkeypatch.setattr(managedenv, "_run", lambda argv, timeout: (3, ""))
    ok, detail = managedenv.create_generation_venv(project, gen, "/base/python")
    assert ok is False and "退出码 3" in detail


def test_an_environment_without_pip_is_reported_not_silently_fixed(project, monkeypatch):
    """没有 pip 的环境**不静默 `ensurepip`**——用户确认的是「装这个包」。

    往用户的环境里再塞一样他没同意的东西，与「改用户环境必须明确确认」
    是同一条纪律的两面。
    """
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    seen: list[list[str]] = []

    def _no_pip(argv, timeout):
        seen.append(list(argv))
        return 1, "No module named pip"

    monkeypatch.setattr(deprepair, "_run", _no_pip)
    monkeypatch.setattr(
        deprepair, "_pip_install", lambda *a, **_: pytest.fail("没有 pip 就不该走到安装")
    )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_PIP_UNAVAILABLE
    assert seen == [[plan.python, "-m", "pip", "--version"]]
    assert not [a for a in seen if "ensurepip" in " ".join(a)]


@pytest.mark.parametrize(
    "escape",
    [
        "../../../../usr/bin/python3",
        ".venv/../../../../bin/sh",
        # 用 os.sep 拼：硬写 `..\..\x` 在 POSIX 上根本不是逃逸（反斜杠不是
        # 分隔符，那只是个带反斜杠的怪文件名），断言会红在 interpreter_not_found
        # 上而不是逃逸判据上——那样这条用例在一半平台上量的是另一件事。
        os.sep.join(["..", "..", "..", "somewhere", "python"]),
    ],
)
def test_a_relative_interpreter_path_cannot_escape_the_project(client, project, escape):
    """**相对不等于安全**：`../../../etc/x` 也是相对路径。

    `PATCH /api/engine/environment` 的 `scope="project"` 分支把相对路径拼到
    项目根上——不钉回去的话它能指到项目外任意可执行文件，**而这条路径下游
    是要被当解释器 spawn 的**。绝对路径仍然允许（ADR 0018 明确写了用户可以
    挑项目外的 conda 环境），被堵住的只有「假装是相对路径」这条。
    """
    from tavotto import app as m

    m.open_project(str(project))
    resp = client.patch("/api/engine/environment", json={"scope": "project", "python": escape})
    assert resp.status_code == 400, resp.get_json()
    assert resp.get_json()["code"] == "script_path_outside_project"
    assert projectenv.remembered(project) is None


def test_contained_path_pins_candidates_inside_the_root(tmp_path):
    """`contained_path` 的两条判据各自都不可省。"""
    root = tmp_path / "paper"
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    inside = projectenv.contained_path(root, ".venv/bin/python")
    assert inside and Path(inside).is_file()

    # `..` 逃逸
    assert projectenv.contained_path(root, "../outside") is None
    # 前缀相同但不是子目录：`/a/paper-evil` 不在 `/a/paper` 里
    sibling = tmp_path / "paper-evil"
    sibling.mkdir()
    assert projectenv.contained_path(root, str(sibling)) is None
    # 软链接指到根外：字符串看着在里面，实体在外面
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    link = root / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("这个平台建不了软链接")
    assert projectenv.contained_path(root, "linked") is None


def test_contained_path_accepts_descendants_of_a_filesystem_root(tmp_path):
    root = Path(tmp_path.anchor)
    assert projectenv.contained_path(root, tmp_path) == os.path.realpath(tmp_path)
    assert projectenv.contained_path(root, root) == os.path.realpath(root)


def test_reset_state_really_forgets_attempted_repairs(project, monkeypatch):
    """**负向反证（Codex 评审 P2）**：`reset_state(project)` 说「丢弃已试过」，
    就必须真的丢。

    只按环境 key 记的话它清不掉：受管环境重建之后解释器路径一模一样，
    `create_plan` 会一直以「这一轮已经试过了」拒绝那个依赖，直到整个应用
    重启——而重建正是用户为了摆脱失败才点的。
    """
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    # 手动登记一次「试过了」（`install()` 真跑时做的就是这件事）
    with deprepair._lock:
        deprepair._attempted.add(
            (
                plan.project_id,
                deprepair._env_key(plan.target_kind, plan.python, str(project)),
                plan.requirement.requirement(),
            )
        )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
        )
    # 自己的 code（#466）：以前折进 `dependency_install_not_allowed`，前端那句
    # 「安装未获确认，请重新开始」对这条是假话——用户确认过，重新开始也没用。
    assert err.value.code == deprepair.ERROR_ALREADY_ATTEMPTED

    deprepair.reset_state(project)  # 用户重建环境时走的就是这条
    again = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    assert again.plan_id, "重置之后必须能重新形成计划"


def test_managed_base_python_must_be_in_the_support_range(project, monkeypatch):
    """**负向反证（Codex 评审 P2）**：只有区间外 Python 的机器上不许提供受管修复。

    判据只问「`import venv` 行不行」的话，用户会走完「建 venv → 下载装
    matplotlib 与那个包」，**最后**才在体检那一步被告知版本不支持——白等
    一场下载。判据要提到选解释器那一刻。

    区间外的那一档**从 `projectenv.PYTHON_MAX_EXCLUSIVE` 现算**，不写死字面量：
    这条用例最初写死 3.14，issue #33 放开 3.14 的那天它就会集体失效——
    夹具里的「下一个版本」必须跟着支持区间走，否则它钉住的是日历不是判据。
    """
    from tavotto.engine import bootstrap, projectenv

    beyond = "%d.%d" % projectenv.PYTHON_MAX_EXCLUSIVE
    last_ok = "%d.%d" % projectenv.PYTHON_TESTED[-1]
    captured = {}

    def _fake(accept=None):
        captured["accept"] = accept
        # 模拟「机器上只有区间外的那一档」：候选唯一，版本超出支持区间
        path = f"/fake/python{beyond}"
        return path if accept is None or accept(path, beyond) else None

    monkeypatch.setattr(bootstrap, "find_base_python", _fake)
    deprepair.reset_state()
    assert managedenv.base_python() is None, f"{beyond} 不该被当成可用的基础解释器"
    assert captured["accept"] is not None, "版本判据没被传下去"
    # 区间内的照常接受——上界那一档（刚放开的）尤其要在这里过一次
    assert captured["accept"](f"/fake/python{last_ok}", last_ok) is True
    assert captured["accept"]("/fake/python3.12", "3.12") is True


def test_managed_environment_is_not_offered_without_a_base_python(project, monkeypatch):
    """没有基础 Python、私有 Python 也不提供，就没有受管环境这条路——如实说，不假装能修。

    锁文件里各目标的私有 Python 已开（ADR 0064），「不提供」用工程逃生门钉住，不靠锁里本机目标碰巧关着。"""
    monkeypatch.setenv("TAVOTTO_PRIVATE_PYTHON", "0")
    monkeypatch.setattr(deprepair, "_base_python", None)
    monkeypatch.setattr(deprepair, "_base_python_known", True)
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", "lmfit", target_kind=deprepair.TARGET_MANAGED
        )
    assert err.value.code == deprepair.ERROR_MANAGED_UNAVAILABLE


def test_a_probe_finished_after_a_reset_does_not_write_the_stale_answer_back(monkeypatch):
    """`managed_available()` 在后台探基础解释器；探到一半 `reset_state()`（用例之间 / 用户重来）之后
    才结束的那次探测不能把重置前的答案写回缓存——否则「没有基础解释器」的场景会莫名其妙看见一个。
    （用例之间的真实形状：上一个文件的后台探测在本文件的 `no_base` 之后才结束，计划里 `private_python` 是 None。）"""
    import threading

    entered = threading.Event()
    release = threading.Event()

    def _slow_base_python():
        entered.set()
        release.wait(30)
        return "/stale/python"

    monkeypatch.setattr(deprepair.managedenv, "base_python", _slow_base_python)
    deprepair.reset_state()
    assert deprepair.managed_available() is None  # 后台探测起步
    assert entered.wait(30)
    deprepair.reset_state()  # 探测进行中重置：从此「没有基础解释器」
    monkeypatch.setattr(deprepair.managedenv, "base_python", lambda: None)
    release.set()
    for _ in range(200):  # 等旧探测线程结束（它不该写回）
        if not any(t.name == "tavotto-base-python" and t.is_alive() for t in threading.enumerate()):
            break
        time.sleep(0.02)
    assert deprepair.base_python() is None
    assert deprepair.managed_available() is False


# ===========================================================================
# 六b、这台机器上已有的解释器：采用，不装（ADR 0044）
# ===========================================================================
def _system_entry(python: str, *, ok: bool, code: str = "", module_ok, version="3.12.4"):
    return {
        "python": python,
        "source": engine_pool.SOURCE_SYSTEM,
        "ok": ok,
        "code": code,
        "support": projectenv.SUPPORT_VERIFIED if ok else projectenv.SUPPORT_UNSUPPORTED,
        "python_version": version,
        "matplotlib_version": "3.9.2",
        "requested_module_ok": module_ok,
    }


def test_a_healthy_system_interpreter_is_offered_as_adoption_not_installation(project):
    """接手失败的结构里带着「/usr/local/bin/python3 已经装着它」→ 排在最前，
    一个字节都不装；它**不是安装目标**，拿它建计划一律拒绝。"""
    python = "/usr/local/bin/python3"
    detail = {
        "code": projectenv.ERROR_NOT_FOUND,
        "module": "lmfit",
        "system": [_system_entry(python, ok=True, module_ok=True)],
    }
    offer = deprepair.offer(str(project), "figure.py", "lmfit", detail)
    first = offer["targets"][0]
    assert first["kind"] == deprepair.TARGET_SYSTEM
    assert first["python"] == python  # 项目外的绝对路径，界面上要认得出
    assert first["modifies_user_environment"] is False
    assert first["creates_environment"] is False
    assert first["python_version"] == "3.12.4"
    assert offer["system_rejected"] == []
    # 受管环境那条路仍然并列在面板里
    assert deprepair.TARGET_MANAGED in {t["kind"] for t in offer["targets"]}
    assert deprepair.TARGET_SYSTEM not in deprepair.TARGETS
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", "lmfit", target_kind=deprepair.TARGET_SYSTEM
        )
    assert err.value.code == deprepair.ERROR_NOT_ALLOWED


def test_a_rejected_system_interpreter_is_explained_not_hidden(project):
    """「找到 /usr/bin/python3 装了 ovito，但 Python 3.9 不在支持范围内」要说出来；
    「别的 Python 也没有那个包」不值得一条一条列。"""
    detail = {
        "code": projectenv.ERROR_NOT_FOUND,
        "module": "lmfit",
        "system": [
            _system_entry(
                "/opt/homebrew/bin/python3",
                ok=False,
                code=projectenv.ERROR_MODULE_MISSING,
                module_ok=False,
            ),
            _system_entry(
                "/usr/bin/python3",
                ok=False,
                code=projectenv.ERROR_UNSUPPORTED_PYTHON,
                module_ok=True,
                version="3.9.6",
            ),
        ],
    }
    offer = deprepair.offer(str(project), "figure.py", "lmfit", detail)
    assert deprepair.TARGET_SYSTEM not in {t["kind"] for t in offer["targets"]}
    assert offer["system_rejected"] == [
        {
            "python": "/usr/bin/python3",
            "code": projectenv.ERROR_UNSUPPORTED_PYTHON,
            "python_version": "3.9.6",
        }
    ]


def test_system_adoption_needs_neither_a_package_name_nor_repair_rounds(project, monkeypatch):
    """采用什么都不装：解析不出包名（私有模块）/ 轮次用完时照样列出，且说明照样给。

    Codex 评审 P2：以前这一段排在两个提前返回之后，私有模块的用户明明有一个能
    import 它的解释器，界面却只剩「指定安装包」，得手填同一条路径。
    """
    system = [_system_entry("/usr/local/bin/python3", ok=True, module_ok=True)]
    rejected = [
        _system_entry(
            "/usr/bin/python3",
            ok=False,
            code=projectenv.ERROR_UNSUPPORTED_PYTHON,
            module_ok=True,
            version="3.9.6",
        )
    ]
    detail = {"code": projectenv.ERROR_NOT_FOUND, "system": system + rejected}
    offer = deprepair.offer(str(project), "figure.py", "my_lab_tools", detail)
    assert offer["requirement"] is None and offer["code"] == deprepair.ERROR_UNRESOLVED
    assert [t["kind"] for t in offer["targets"]] == [deprepair.TARGET_SYSTEM]
    assert offer["system_rejected"][0]["python"] == "/usr/bin/python3"

    monkeypatch.setattr(deprepair, "rounds_remaining", lambda *_a: 0)
    offer = deprepair.offer(str(project), "figure.py", "lmfit", detail)
    assert offer["code"] == deprepair.ERROR_ROUNDS_EXHAUSTED
    assert [t["kind"] for t in offer["targets"]] == [deprepair.TARGET_SYSTEM]


def test_the_offer_does_not_start_interpreters_for_system_candidates(project, monkeypatch):
    """offer 在渲染失败的响应路径上：结论必须来自接手那一步的体检表，不能在这里再探。"""
    monkeypatch.setattr(
        projectenv, "probe_environment", lambda *_a, **_k: pytest.fail("offer 不该起解释器")
    )
    monkeypatch.setattr(
        projectenv, "probe_system_candidates", lambda *_a, **_k: pytest.fail("offer 不该再探")
    )
    offer = deprepair.offer(str(project), "figure.py", "lmfit", {"code": "x", "system": None})
    assert offer["system_rejected"] == []


# ===========================================================================
# 七、诊断与隐私
# ===========================================================================
def test_install_logs_never_carry_the_package_index(tmp_path):
    """index 地址可能带凭据，也会泄漏用户所在机构——一个字节都不许出门。"""
    raw = (
        "Looking in indexes: https://alice:s3cr3t@pypi.corp.example/simple\n"
        "Collecting lmfit\n"
        "  Downloading https://alice:s3cr3t@pypi.corp.example/lmfit.whl\n"
    )
    clean = deprepair._sanitize(raw)
    assert "s3cr3t" not in clean
    assert "pypi.corp.example" not in clean or "<credentials>" in clean
    assert "alice:s3cr3t" not in clean
    assert "Collecting lmfit" in clean, "包名本身是有用的排障信息，不该被抹掉"


def test_diagnostics_state_carries_no_paths(tmp_path):
    project = tmp_path / "paper"
    project.mkdir()
    managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
    managedenv.mark_ready(project)
    state = deprepair.diagnostics_state(project)
    blob = json.dumps(state, ensure_ascii=False)
    assert str(project) not in blob
    assert "index" not in blob.lower()
    assert state["max_rounds"] == deprepair.MAX_DEPENDENCY_REPAIR_ROUNDS


def test_custom_index_is_reported_as_a_boolean_never_as_a_url(monkeypatch):
    monkeypatch.setenv("PIP_INDEX_URL", "https://alice:s3cr3t@pypi.corp/simple")
    assert deprepair.custom_package_index(sys.executable) is True


# ===========================================================================
# 十、全局显式解释器压住项目级决策（#465）
# ===========================================================================
#
# ADR 0018 §四：`TAVOTTO_WORKER_PYTHON` / 设置里指定的解释器只要**存在**就压过
# 「这个项目记住的」那一档——而依赖修复的两个安装目标、采用系统解释器、自动
# 接手，最后都写在那一档。那时提供安装目标等于让用户真的联网装一遍、装完渲染
# 照样缺（2026-09-21 实测：受管环境里 pandas 3.0.6 在，worker 跑在设置里那条
# venv 里）。offer 一个目标都不给、create_plan 拒绝，界面据 `pinned.source`
# 给「恢复自动检测」或「清掉环境变量后重启」。
def _pin_in_settings(monkeypatch, python: str) -> None:
    from tavotto.engine import config as engine_config

    monkeypatch.setattr(engine_config, "worker_python", lambda: python)
    engine_pool.reset_worker_python()


def test_offer_gives_no_target_while_a_global_interpreter_is_pinned(project, monkeypatch):
    """设置里指定了解释器：不提供任何目标，说出指定的是哪条、来自哪里。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    detail = {"code": projectenv.ERROR_MODULE_MISSING, "venv": ".venv", "module": FIXTURE_IMPORT}
    baseline = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, detail)
    assert baseline["targets"], "没有全局指定时两个安装目标都在——否则下面的断言是空的"

    _pin_in_settings(monkeypatch, sys.executable)
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, detail)
    assert offer["targets"] == []
    assert offer["code"] == deprepair.ERROR_INTERPRETER_PINNED
    assert offer["pinned"] == {
        "python": sys.executable,
        "source": engine_pool.SOURCE_CONFIGURED,
        "variable": "",
    }
    # 采用系统解释器那条同样写项目级决策，同样轮不到——也不列
    assert offer["system_rejected"] == []


def test_env_override_pins_too_and_reports_its_own_source(project, monkeypatch):
    """环境变量那一档：界面上不能给「恢复自动检测」（设置里没有东西可清），
    来源必须分得出来。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    monkeypatch.setenv(engine_pool.WORKER_PYTHON_ENV, sys.executable)
    engine_pool.reset_worker_python()
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, None)
    assert offer["code"] == deprepair.ERROR_INTERPRETER_PINNED
    assert offer["pinned"]["source"] == engine_pool.SOURCE_ENV
    assert offer["pinned"]["variable"] == engine_pool.WORKER_PYTHON_ENV


def test_the_legacy_variable_is_named_when_it_supplied_the_pin(project, monkeypatch):
    """旧名 `MM_WORKER_PYTHON` 供的值同样是 `env_override`：只让用户清新名的话，
    固定还在、重启后卡片照旧挡着（Codex 评审 P1）。载荷点名供值的那个变量。"""
    monkeypatch.delenv(engine_pool.WORKER_PYTHON_ENV, raising=False)
    monkeypatch.setenv(engine_pool.LEGACY_WORKER_PYTHON_ENV, sys.executable)
    engine_pool.reset_worker_python()
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, None)
    assert offer["code"] == deprepair.ERROR_INTERPRETER_PINNED
    assert offer["pinned"]["source"] == engine_pool.SOURCE_ENV
    assert offer["pinned"]["variable"] == engine_pool.LEGACY_WORKER_PYTHON_ENV


def test_a_stale_pin_does_not_block_repair(project, monkeypatch):
    """指向一条已经不存在的路径的设置不算生效——`resolve_worker_python` 也不认它，
    两边必须是同一个判据，否则这里拒绝了、渲染却真的会用项目环境。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    _pin_in_settings(monkeypatch, str(project / "gone" / "python"))
    assert engine_pool.explicit_worker_python() is None
    offer = deprepair.offer(str(project), "figure.py", FIXTURE_IMPORT, None)
    assert offer.get("code") != deprepair.ERROR_INTERPRETER_PINNED
    assert deprepair.TARGET_MANAGED in {t["kind"] for t in offer["targets"]}


def test_create_plan_refuses_while_pinned_even_if_the_button_asks(project, monkeypatch):
    """后端自己是边界：offer 不给目标只是界面的事，一个手工请求照样要被拒。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    _pin_in_settings(monkeypatch, sys.executable)
    for target in deprepair.TARGETS:
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_plan(str(project), "figure.py", FIXTURE_IMPORT, target_kind=target)
        assert err.value.code == deprepair.ERROR_INTERPRETER_PINNED
        assert err.value.extra["pinned"]["python"] == sys.executable


def test_the_plan_endpoint_carries_the_pin_to_the_interface(client, project, monkeypatch):
    """HTTP 投影：code + `pinned`，界面据此给出能解开它的那一步。"""
    from tavotto import app as m

    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    m.open_project(str(project))
    _pin_in_settings(monkeypatch, sys.executable)
    resp = client.post(
        "/api/engine/dependency/plan",
        json={"module": FIXTURE_IMPORT, "script": "figure.py", "target": deprepair.TARGET_MANAGED},
    )
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["code"] == deprepair.ERROR_INTERPRETER_PINNED
    assert body["pinned"] == {
        "python": sys.executable,
        "source": engine_pool.SOURCE_CONFIGURED,
        "variable": "",
    }


def test_a_pin_set_during_confirmation_stops_the_install(project, monkeypatch):
    """计划形成之后、用户确认之前，从别处把全局解释器钉上：环境指纹看不见这条，
    `install()` 必须自己复查——否则 pip 照跑、装完照样不被用（Codex 评审 P1）。
    计划一并作废。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    _pin_in_settings(monkeypatch, sys.executable)
    monkeypatch.setattr(
        deprepair, "_pip_install", lambda *a, **_: pytest.fail("固定生效时一个字节都不该装")
    )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_INTERPRETER_PINNED
    assert err.value.extra["pinned"]["python"] == sys.executable
    assert deprepair.get_plan(plan.plan_id) is None, "前提已不成立的计划不该留着"


def test_the_failed_event_carries_the_pin_for_the_interface(project, monkeypatch):
    """确认之后才钉上：安装线程的失败事件只有 code 的话，界面给不出「恢复自动检测」
    （Codex 评审 P2）。事件与 offer / plan 400 同一形状。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    _pin_in_settings(monkeypatch, sys.executable)
    events: list[dict] = []
    deprepair._install_guarded(plan.plan_id, events.append, confirmed_impact=plan.impact_digest)
    last = events[-1]
    assert last["state"] == deprepair.STATE_FAILED
    assert last["code"] == deprepair.ERROR_INTERPRETER_PINNED
    assert last["pinned"] == {
        "python": sys.executable,
        "source": engine_pool.SOURCE_CONFIGURED,
        "variable": "",
    }
    # 补拉那条路（SSE 断了之后）也要带着它
    assert deprepair.progress(plan.plan_id)["pinned"] == last["pinned"]


def test_a_pin_change_is_refused_while_an_install_holds_the_lease(project):
    """安装期间改全局解释器（另一个页签 / API 客户端）：与租约互斥（Codex 第二轮 P1）。

    复查在租约里做，所以只剩两种先后：先钉上 → 复查看得见；先拿到租约 → 这里
    被拒。没有这条互斥，「复查通过 → 钉上 → pip 开跑」这条缝照样存在。
    """
    from tavotto.engine import config as engine_config, envlease

    key = deprepair._env_key(deprepair.TARGET_PROJECT_VENV, WORKER_PY, str(project))
    calls: list[str] = []
    with engine_pool.mutating_environment(key, WORKER_PY):
        with pytest.raises(envlease.EnvironmentBusy) as err:
            envlease.unless_mutating(lambda: calls.append("set"))
        assert err.value.code == envlease.ENVIRONMENT_MUTATING
        assert calls == [], "租约期间那次改动一个字节都不该落盘"
    # 租约放掉之后照常
    assert envlease.unless_mutating(lambda: calls.append("set") or "done") == "done"
    assert calls == ["set"]
    assert engine_config.worker_python() is None  # 上面没有真的写 config


def test_the_environment_endpoint_refuses_a_global_change_during_an_install(client, project):
    """HTTP 投影：`PATCH /api/engine/environment`（全局）在安装期间 409
    `environment_mutating`，config 一字不动；安装结束后同一请求 200。"""
    from tavotto import app as m
    from tavotto.engine import config as engine_config

    m.open_project(str(project))
    engine_config.set_worker_python(WORKER_PY)  # 隔离的测试 config，不是用户的
    key = deprepair._env_key(deprepair.TARGET_PROJECT_VENV, WORKER_PY, str(project))
    with engine_pool.mutating_environment(key, WORKER_PY):
        resp = client.patch("/api/engine/environment", json={"python": ""})
        assert resp.status_code == 409
        assert resp.get_json()["code"] == "environment_mutating"
        assert engine_config.worker_python() == WORKER_PY, "被拒的改动不该落盘"
    resp = client.patch("/api/engine/environment", json={"python": ""})
    assert resp.status_code == 200
    assert engine_config.worker_python() is None
    # 与 GET 同形：带 project（前端整体替换 env，少了这半边会藏掉受管环境那几行）
    assert "project" in resp.get_json() and resp.get_json()["project"].get("open") is True


# ===========================================================================
# 十一、「已经试过」只记 pip 成功的那次（#466）
# ===========================================================================
def _stub_pip(monkeypatch, *, pip_code: str) -> None:
    """pip 按 `pip_code` 出结果，其余子进程放行。**不碰 `probe_environment`**：
    它同时是 create_plan 的「目标环境缺不缺」与安装后的「装进去了没」两处判据，
    用例各自按需要摆。"""
    monkeypatch.setattr(deprepair, "_run", lambda argv, timeout: (0, "pip 24.0"))
    monkeypatch.setattr(deprepair, "_pip_install", lambda *a, **_: (pip_code, "pip output"))
    monkeypatch.setattr(deprepair, "worker_self_test", lambda py: {"ok": True})
    monkeypatch.setattr(deprepair, "installed_version", lambda py, dist: "1.0")


def test_a_failed_pip_run_leaves_the_requirement_retryable(project, monkeypatch):
    """网络断了一次：失败文案说「检查网络后重试」，重试就必须能重新形成计划。

    以前 `_attempted.add` 写在 pip 之前，这里第二次 `create_plan` 会以
    「这一轮已经试过了」拒绝——而那条黑名单要挡的是「装完还缺、再装还缺」。
    """
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    _stub_pip(monkeypatch, pip_code=deprepair.ERROR_NETWORK)
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_NETWORK
    # 目标环境里仍然没有它（pip 没跑成）——第二次 create_plan 的体检要看到这一点
    again = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    assert again.plan_id, "pip 没跑成的那次不该进黑名单"


def test_a_failed_activation_after_install_is_the_launcher_code_not_import_still_failed(
    project, monkeypatch
):
    """pip 成功之后、装后体检时 Conda 激活取环境失败：报瞬时的 conda_launcher_unavailable，不说“装了还 import 不了”（P09，Codex #975）。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    _stub_pip(monkeypatch, pip_code="")
    monkeypatch.setattr(
        deprepair.projectenv,
        "probe_environment",
        lambda py, mod=None: {
            "ok": False,
            "code": "conda_launcher_unavailable",
            "python": py,
            "detail": "x",
        },
    )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == "conda_launcher_unavailable"


def test_a_successful_pip_run_is_not_repeated_even_when_verification_fails(project, monkeypatch):
    """pip 退出码 0 之后再装同一个改不了任何东西——验证没过也一样进黑名单。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    _stub_pip(monkeypatch, pip_code="")
    # 安装后的体检：还是缺——同一份 stub 也服务第二次 create_plan 的「目标缺不缺」
    monkeypatch.setattr(
        deprepair.projectenv,
        "probe_environment",
        lambda py, mod=None: {"ok": False, "code": projectenv.ERROR_MODULE_MISSING, "python": py},
    )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_IMPORT_STILL_FAILED
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
        )
    assert err.value.code == deprepair.ERROR_ALREADY_ATTEMPTED


def test_a_second_plan_formed_before_the_first_install_finished_does_not_repeat_pip(
    project, monkeypatch
):
    """两个页签各形成一个计划（那时都还没装过），A 装成功之后 B 再点：租约里要再查
    一次「装成功过没有」，否则 B 照样跑一遍无意义的 pip（Codex 评审 P2）。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    plan_a = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    plan_b = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
    )
    runs: list[str] = []
    monkeypatch.setattr(deprepair, "_run", lambda argv, timeout: (0, "pip 24.0"))

    def _install_fixture(py, req, ev, log, **_):
        runs.append(req)
        _publish_fixture_wheel(py)
        return "", ""

    monkeypatch.setattr(deprepair, "_pip_install", _install_fixture)
    monkeypatch.setattr(
        deprepair.projectenv, "probe_environment", lambda py, mod=None: {"ok": True, "python": py}
    )
    monkeypatch.setattr(deprepair, "worker_self_test", lambda py: {"ok": True})
    monkeypatch.setattr(deprepair, "installed_version", lambda py, dist: "1.0")
    deprepair.install(plan_a.plan_id, confirmed_impact=plan_a.impact_digest)
    assert len(runs) == 1
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan_b.plan_id, confirmed_impact=plan_b.impact_digest)
    assert err.value.code == deprepair.ERROR_ALREADY_ATTEMPTED
    assert len(runs) == 1, "第二个计划不该再跑 pip"


def _managed_plan(project, monkeypatch, tmp_path, *, private: bool) -> "deprepair.RepairPlan":
    """受管目标的单包计划。`private=True` = 干净机器（没有基础解释器、计划里明示要下载私有 Python，
    2026-09-28 Windows Server 2025 实测的形状）；否则 base 是一条假路径（建代各步由用例打桩）。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    if private:
        monkeypatch.setattr(deprepair, "base_python", lambda: None)
        monkeypatch.setattr(
            deprepair.privatepython,
            "offer_payload",
            lambda *a, **k: {"id": "pbs-test", "version": "3.12.0", "download_bytes": 1},
        )
        monkeypatch.setattr(deprepair.privatepython, "require_free_disk", lambda *a, **k: None)
    else:
        monkeypatch.setattr(deprepair, "base_python", lambda: "/fake/base/python3")
    plan = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_MANAGED
    )
    assert (plan.private_python is not None) is private
    return plan


def _stub_generation_until_pip(monkeypatch, *, pip_code: str) -> list[str]:
    """代事务里建 venv / pip 探测 / pip 打桩（不真建环境）；回 pip 被调用的记录。"""
    runs: list[str] = []
    monkeypatch.setattr(deprepair, "_private_runtime_of", lambda base: "")
    monkeypatch.setattr(
        deprepair.managedenv, "create_generation_venv", lambda project, gen, base: (True, "")
    )
    # 只读探测：`pip --version` 回版本；问包源（`PIP_OPTIONS_PROBE`）回「什么源都没配」（PyPI 默认）
    no_source = (
        '{"pip_version": "24.0", "index_url": "https://pypi.org/simple", "extra_index_urls": [],'
        ' "no_index": false, "find_links": []}'
    )
    monkeypatch.setattr(
        deprepair,
        "_run",
        lambda argv, timeout: (0, no_source if deprepair.PIP_OPTIONS_PROBE in argv else "pip 24.0"),
    )
    monkeypatch.setattr(
        deprepair,
        "_run_pip",
        # 桩代表「pip 进程起来了」：照真 `_run_pip` 的约定调 `on_started`
        lambda argv, ev, log, on_started=None, **_kw: (
            runs.append("pip"),
            on_started and on_started(),
            (pip_code, "out"),
        )[2],
    )
    return runs


@pytest.mark.parametrize(
    "outcome",
    [
        pytest.param("offline", id="private-python-offline"),
        pytest.param("cancelled", id="private-python-cancelled"),
    ],
)
def test_a_failed_private_python_download_leaves_the_managed_requirement_retryable(
    project, monkeypatch, tmp_path, outcome
):
    """实测（Windows Server 2025，#682 冻结包）：私有 Python 下载失败 / 取消后再点「将 X 安装到
    Tavotto 环境」，撞到的是「已经往这个环境装过它了」——受管那条路把 `_attempted` 登记在建代
    之前，什么都没装上也算「装过」。下载失败 / 取消都在 pip 之前，同一个需求必须还能再形成计划。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=True)

    def _provision(job, cancel_ev):
        if outcome == "cancelled":
            return {"cancelled": True}
        raise deprepair.RepairError(deprepair.privatepython.ERROR_OFFLINE, "offline")

    monkeypatch.setattr(deprepair, "_provision_private_base", _provision)
    if outcome == "cancelled":
        rec = deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
        assert rec["state"] == deprepair.STATE_CANCELLED
    else:
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
        assert err.value.code == deprepair.privatepython.ERROR_OFFLINE
    again = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_MANAGED
    )
    assert again.plan_id, "下载没成功 / 被取消的那次不该进「已经装过」的黑名单"


@pytest.mark.parametrize(
    "pip_code", [deprepair.ERROR_NETWORK, deprepair.ERROR_CANCELLED], ids=["offline", "cancelled"]
)
def test_a_failed_managed_pip_run_leaves_the_requirement_retryable(
    project, monkeypatch, tmp_path, pip_code
):
    """受管环境这条路上 pip 没跑成（断网 / 取消）：与项目 venv 那条路同一语义，可以重试。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    runs = _stub_generation_until_pip(monkeypatch, pip_code=pip_code)
    if pip_code == deprepair.ERROR_CANCELLED:
        assert (
            deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)["state"]
            == deprepair.STATE_CANCELLED
        )
    else:
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
        assert err.value.code == pip_code
    # 断网那条按 ADR 0111 再走一次镜像（桩里问包源回「什么源都没配」），仍断网就如实失败；取消不换源
    assert runs == (["pip", "pip"] if pip_code == deprepair.ERROR_NETWORK else ["pip"])
    again = deprepair.create_plan(
        str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_MANAGED
    )
    assert again.plan_id


def test_the_managed_generation_records_the_mirror_on_its_progress(project, monkeypatch, tmp_path):
    """ADR 0111：受管环境换代那条（联合 argv 出处）断网且没自配源时改用镜像重试一次；进度记录带 `pypi_mirror`，
    日志里写明——之后成败照常（这里验证那步打桩失败也无妨，看的是镜像有没有被说出口）。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    _stub_generation_until_pip(monkeypatch, pip_code="")
    seen: list[list[str]] = []

    def _fake_run_pip(argv, ev, log, on_started=None, **_kw):
        seen.append(argv)
        if on_started is not None:
            on_started()  # 桩代表 pip 进程已起来（真 `_run_pip` 在 Popen 之后调它）
        return (
            (deprepair.ERROR_NETWORK, "Retrying (Retry(total=4))") if len(seen) == 1 else ("", "")
        )

    monkeypatch.setattr(deprepair, "_run_pip", _fake_run_pip)
    try:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    except deprepair.RepairError:
        pass
    assert len(seen) == 2
    assert "--index-url" not in seen[0]
    assert seen[1][seen[1].index("--index-url") + 1] == deprepair.PYPI_MIRROR_URL
    rec = deprepair.progress(plan.plan_id)
    assert rec.get("pypi_mirror") == deprepair.PYPI_MIRROR_URL
    assert deprepair.PYPI_MIRROR_URL in rec.get("log", "")


@pytest.mark.parametrize("switch", [False, True], ids=["official", "switched"])
def test_the_managed_generation_names_its_pypi_source_on_the_progress(
    project, monkeypatch, tmp_path, switch
):
    """ADR 0112 §二：进度顶层 `pypi_source` 说出这次装包此刻用的是哪个源（闭集、不含地址）——没换就是官方
    `pypi`，换了就是 `tuna`。失败日志（`_log_repair_failure`）也按它说来源。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    _stub_generation_until_pip(monkeypatch, pip_code="")
    seen: list[list[str]] = []

    def _fake_run_pip(argv, ev, log, on_started=None, **_kw):
        seen.append(argv)
        if on_started is not None:
            on_started()  # 桩代表 pip 进程已起来（真 `_run_pip` 在 Popen 之后调它；换源只在这之后记）
        if switch and len(seen) == 1:
            return deprepair.ERROR_NETWORK, "Retrying (Retry(total=4))"
        return "", ""

    monkeypatch.setattr(deprepair, "_run_pip", _fake_run_pip)
    try:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    except deprepair.RepairError:
        pass
    assert len(seen) == (2 if switch else 1)
    expected = deprepair.PIP_SOURCE_MIRROR if switch else deprepair.PIP_SOURCE_PYPI
    assert deprepair.progress(plan.plan_id).get("pypi_source") == expected


@pytest.mark.parametrize(
    "pip_code, retryable",
    [("", False), (deprepair.ERROR_CANCELLED, True)],
    ids=["cancelled-after-pip", "cancelled-during-pip"],
)
def test_the_terminal_progress_says_whether_the_same_requirement_can_be_retried(
    project, monkeypatch, tmp_path, pip_code, retryable
):
    """Codex #709：受管单包修复取消在 pip 跑成**之后**（验证 / 自检期间）时 `_attempted` 已登记，再形成计划必然
    `dependency_already_attempted`——终态进度带 `retryable=False`，界面据此不给「重试」；pip 期间取消的仍是 True。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    _stub_generation_until_pip(monkeypatch, pip_code=pip_code)
    if not pip_code:
        # pip 跑成了，验证期间用户点了取消
        monkeypatch.setattr(
            deprepair, "_verify_imports", lambda python, modules: deprepair.cancel(plan.plan_id)
        )
    rec = deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert rec["state"] == deprepair.STATE_CANCELLED
    assert deprepair.progress(plan.plan_id)["retryable"] is retryable
    if not retryable:
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_plan(
                str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_MANAGED
            )
        assert err.value.code == deprepair.ERROR_ALREADY_ATTEMPTED


def test_an_async_failure_after_pip_ran_is_not_offered_as_retryable(project, monkeypatch, tmp_path):
    """Codex #709 第二轮：后台安装（`install_async` → `_install_guarded`）的失败终态也要带 `retryable`。计划在
    `install()` 的 finally 里就被摘掉了，失败出口要事先拿住它——pip 跑成之后再失败（验证没过 / 写激活失败）的，
    再形成计划必然 `dependency_already_attempted`，终态说 `retryable=False`。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    _stub_generation_until_pip(monkeypatch, pip_code="")

    def _write_failed(python, modules):
        raise deprepair.RepairError(deprepair.ERROR_MANAGED_WRITE_FAILED, "磁盘满")

    monkeypatch.setattr(deprepair, "_verify_imports", _write_failed)
    rec = deprepair._install_guarded(plan.plan_id, None, confirmed_impact=plan.impact_digest)
    assert rec["state"] == deprepair.STATE_FAILED
    assert rec["code"] == deprepair.ERROR_MANAGED_WRITE_FAILED
    assert rec["retryable"] is False


def test_a_successful_managed_pip_run_still_blocks_the_same_requirement(
    project, monkeypatch, tmp_path
):
    """防循环语义不变：受管那条路 pip 退出码 0、验证却没过（装完还缺）——再装同一个需求
    改变不了任何东西，第二次形成计划仍以 `dependency_already_attempted` 拒绝。"""
    plan = _managed_plan(project, monkeypatch, tmp_path, private=False)
    runs = _stub_generation_until_pip(monkeypatch, pip_code="")

    def _still_missing(python, modules):
        raise deprepair.RepairError(deprepair.ERROR_IMPORT_STILL_FAILED, "still missing")

    monkeypatch.setattr(deprepair, "_verify_imports", _still_missing)
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.install(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_IMPORT_STILL_FAILED
    assert runs == ["pip"]
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_MANAGED
        )
    assert err.value.code == deprepair.ERROR_ALREADY_ATTEMPTED


def test_an_environment_that_already_has_the_module_gets_its_own_code(project, monkeypatch):
    """渲染报缺、目标环境里却 import 得到：说明渲染用的不是这个环境。这句话与
    「安装未获确认」毫无关系，code 必须分开。"""
    real_venv(project)
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    monkeypatch.setattr(
        deprepair.projectenv, "probe_environment", lambda py, mod=None: {"ok": True, "python": py}
    )
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.create_plan(
            str(project), "figure.py", FIXTURE_IMPORT, target_kind=deprepair.TARGET_PROJECT_VENV
        )
    assert err.value.code == deprepair.ERROR_ALREADY_PRESENT


def _repair_error_codes() -> dict[str, str]:
    """`deprepair` 模块级的 `ERROR_*` 常量 → 值。

    **名字从 AST 取、值从模块取**：正则扫源码只认一种写法（注解 / 换行 /
    引号一换就漏，漏了门禁还是绿的），而 `ERROR_IN_USE_BY_NATIVE` 的值是
    `runcodes.…` 的引用，源码里根本没有那个字面量。
    """
    import ast

    tree = ast.parse(Path(deprepair.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for t in targets:
            # `ERROR_CODES` 是给 `test_error_codes.py` 读的登记表（元组），不是一个 code
            if isinstance(t, ast.Name) and t.id.startswith("ERROR_") and t.id != "ERROR_CODES":
                names.add(t.id)
    out = {n: getattr(deprepair, n) for n in names}
    assert all(isinstance(v, str) and v for v in out.values()), out
    return out


def test_every_repair_code_has_text_in_both_languages():
    """`test_error_codes.py` 不扫 `RepairError`，`repairError` 那张表只有反向的
    死键门禁：新加一个 code 忘了文案，用户看到的就是后端的中文原文。

    与卡片的查法同源（`repairCodeMessage`）：先 `engine.repairError.<code>`，再
    `backend.<code>`——`environment_in_use_by_native_session` 的文案本来就在
    后者那张表里，不重复抄一份。
    """
    codes = _repair_error_codes()
    assert "ERROR_INTERPRETER_PINNED" in codes and "ERROR_IN_USE_BY_NATIVE" in codes
    root = Path(__file__).resolve().parent.parent
    for locale in ("zh-CN", "en-US"):
        table = json.loads(
            (root / "web" / "src" / "i18n" / "locales" / locale / "errors.json").read_text(
                encoding="utf-8"
            )
        )
        repair, backend = table["engine"]["repairError"], table["backend"]
        missing = sorted(c for c in codes.values() if not (repair.get(c) or backend.get(c)))
        assert not missing, f"{locale} 缺文案: {missing}"


# U04（C）Codex #470：取消句柄的登记时刻、取消端点的项目归属、script 参数的钉回
# ===========================================================================
@needs_worker
def test_cancel_right_after_the_acknowledgement_is_honoured(tmp_path, wheelhouse, monkeypatch):
    """P1：`prepare_async` 一回来用户就取消——那时线程可能还在重算事实、还没拿锁。句柄必须在起线程
    **之前**登记，否则 `cancel_status` 只能回 not_found、安装照常改用户的 venv。"""
    project = tmp_path / "paper"
    project.mkdir()
    (project / "requirements.txt").write_text(f"{FIXTURE_DIST}\n", encoding="utf-8")
    (project / "figure.py").write_text(f"import {FIXTURE_IMPORT}\n", encoding="utf-8")
    venv = real_venv(project)
    python = projectenv.interpreter_of(venv)
    # ADR 0114：项目 venv 不再被静默采用——这条的前提是用户已经采用了它（目标 = 他的 venv）
    assert projectenv.remember(
        project, python, automatic=False, trigger=projectenv.TRIGGER_RECOMMENDED
    )
    plan = deprepair.create_joint_plan(project, "figure.py")
    assert plan.target_kind == deprepair.TARGET_PROJECT_VENV
    # 把执行线程按在**入口**（还没跑到 `prepare()` 的第一行）：登记若在线程里做——不管在哪一行——
    # 这一刻 `cancel_status` 都只能回 not_found
    gate = threading.Event()
    real_guarded = deprepair._prepare_guarded

    def _held_at_entry(plan_id, on_event, *, claimed=False):
        gate.wait(timeout=30)
        return real_guarded(plan_id, on_event, claimed=claimed)

    monkeypatch.setattr(deprepair, "_prepare_guarded", _held_at_entry)
    deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
    answer = deprepair.cancel_status(plan.plan_id)  # ack 之后立刻取消
    gate.set()
    assert answer == {"accepted": True, "reason": ""}, answer
    rec = wait_for(plan.plan_id)
    assert rec["state"] == deprepair.STATE_CANCELLED, rec
    assert rec["result"] == {"activated": False}
    probe = subprocess.run(
        [python, "-c", f"import {FIXTURE_IMPORT}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert probe.returncode != 0, "取消被接受了，venv 却被改了"
    assert deprepair.cancel_status(plan.plan_id)["reason"] == "not_found"  # 句柄随计划一起清掉


def test_cancel_endpoint_only_cancels_the_current_projects_plan(client, project, monkeypatch):
    """P2：`plan_id` 随 SSE 广播给每个订阅者——别的项目的标签页拿到 id 也不能取消这里的安装。"""
    from tavotto import app as m

    m.open_project(str(project))
    calls: list[str] = []
    monkeypatch.setattr(
        deprepair,
        "cancel_status",
        lambda pid: calls.append(pid) or {"accepted": True, "reason": ""},
    )

    class _Plan:
        def __init__(self, root):
            self.project = root

    monkeypatch.setattr(deprepair, "get_joint_plan", lambda pid: _Plan("/somewhere/else"))
    resp = client.post("/api/engine/dependencies/cancel", json={"plan_id": "theirs"})
    assert resp.status_code == 409 and resp.get_json()["code"] == deprepair.ERROR_NOT_ALLOWED
    assert calls == []
    monkeypatch.setattr(deprepair, "get_joint_plan", lambda pid: _Plan(str(project)))
    resp = client.post("/api/engine/dependencies/cancel", json={"plan_id": "mine"})
    assert resp.status_code == 200 and resp.get_json()["cancelling"] is True
    assert calls == ["mine"]
    # 计划已经不在（装完 / 过期）：交给 `cancel_status` 如实回 not_found / committed
    monkeypatch.setattr(deprepair, "get_joint_plan", lambda pid: None)
    resp = client.post("/api/engine/dependencies/cancel", json={"plan_id": "gone"})
    assert resp.status_code == 200 and calls == ["mine", "gone"]


def test_dependencies_endpoints_pin_the_script_inside_the_project(client, project):
    """`script` 参数只经 `projectenv.contained_path` 钉回项目内：`..` 回溯、软链接指到项目外、项目外
    绝对路径各是 400 outside；项目内绝对路径允许；非 .py / 目录 400；不存在 404（CodeQL #470 三条）。"""
    from tavotto import app as m

    m.open_project(str(project))
    (project / "sub").mkdir()
    (project / "sub" / "plot.py").write_text("import os\n", encoding="utf-8")
    (project / "notes.txt").write_text("", encoding="utf-8")
    outside = project.parent / "outside.py"
    outside.write_text("import os\n", encoding="utf-8")
    os.symlink(outside, project / "link.py")

    def code_of(script: str) -> tuple[int, str]:
        resp = client.get("/api/engine/dependencies", query_string={"script": script})
        body = resp.get_json()
        return resp.status_code, body.get("code", "") if resp.status_code != 200 else "ok"

    assert code_of("../outside.py") == (400, "script_path_outside_project")
    assert code_of(str(outside)) == (400, "script_path_outside_project")
    assert code_of("link.py") == (400, "script_path_outside_project")
    assert code_of("notes.txt") == (400, "unsupported_script_type")
    assert code_of("sub") == (400, "unsupported_script_type")
    assert code_of("missing.py") == (404, "script_not_found")
    assert code_of("") == (404, "script_not_found")
    assert code_of("sub/plot.py") == (200, "ok")
    assert code_of(str(project / "sub" / "plot.py")) == (200, "ok")
    assert code_of("sub/../sub/plot.py") == (200, "ok")


def test_run_pip_does_not_start_when_already_cancelled(tmp_path):
    """已取消的不起 pip（起了再杀，包可能已经写了一半）：`_run_pip` 起进程前先看一眼事件。"""
    marker = tmp_path / "started"
    argv = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
    ev = threading.Event()
    ev.set()
    assert deprepair._run_pip(argv, ev, lambda _t: None) == (deprepair.ERROR_CANCELLED, "")
    assert not marker.exists()
    code, _out = deprepair._run_pip(argv, threading.Event(), lambda _t: None)
    assert code == "" and marker.exists()  # 没取消照常跑


def test_a_joint_plan_is_claimed_before_the_worker_starts(client, project, monkeypatch):
    """P1：第一次完成前重复提交 `/dependencies/prepare` 不起第二个线程——认领在起线程之前、在锁内；
    第二次只把在途的进度交回去（`started: false`）。"""
    from tavotto import app as m

    m.open_project(str(project))

    root = str(project)

    class _Plan:
        project = root
        plan_id = "jp-claim"
        impact_digest = "d-claim"

    monkeypatch.setattr(
        deprepair, "get_joint_plan", lambda pid: _Plan if pid == "jp-claim" else None
    )
    started: list[str] = []
    gate = threading.Event()

    def _held(plan_id, on_event, *, claimed=False):
        started.append(plan_id)
        gate.wait(timeout=30)
        with deprepair._lock:  # 与真 prepare() 的 finally 同形：释放认领与句柄
            deprepair._running.discard(plan_id)
            deprepair._cancels.pop(plan_id, None)
        return {"state": "done"}

    monkeypatch.setattr(deprepair, "_prepare_guarded", _held)
    body = {"plan_id": "jp-claim", "impact_digest": "d-claim"}
    first = client.post("/api/engine/dependencies/prepare", json=body)
    second = client.post("/api/engine/dependencies/prepare", json=body)
    assert first.status_code == 200 and first.get_json()["started"] is True
    assert second.status_code == 200 and second.get_json()["started"] is False
    deadline = time.time() + 5
    while len(started) < 1 and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)  # 给「本不该起」的第二个线程一点时间露面
    assert started == ["jp-claim"], started  # 只起了一个
    assert deprepair.cancel_status("jp-claim")["accepted"] is True  # 在途的那份可以取消
    gate.set()
    deadline = time.time() + 5
    while "jp-claim" in deprepair._running and time.time() < deadline:
        time.sleep(0.02)
    assert "jp-claim" not in deprepair._running
    # 同步入口也认领：计划还在、但已被别人认领 → not_allowed（不是「没有这个计划」）
    assert deprepair._claim("jp-claim") is True
    try:
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.prepare("jp-claim", confirmed_impact="d-claim")
        assert err.value.code == deprepair.ERROR_NOT_ALLOWED
        assert "已经在执行" in str(err.value)
    finally:
        deprepair._running.discard("jp-claim")


def _shape_venv(path: Path) -> Path:
    """形状上的 venv（`pyvenv.cfg` + 解释器文件），不能执行——这里只看它会不会被当成目标。"""
    path.mkdir(parents=True, exist_ok=True)
    (path / "pyvenv.cfg").write_text("home = /nowhere\n", encoding="utf-8")
    exe = path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("", encoding="utf-8")
    return path


@pytest.mark.parametrize("inside", [True, False])
def test_the_project_venv_target_is_pinned_inside_the_project(project, tmp_path, inside):
    """体检结果里交来的 venv 在项目外时，不许成为「装进项目 venv」的目标。

    `offer()` 的 `detail` 是调用方交来的；`interpreter_of` 必须带 `root` 把它钉在项目根之内
    （与 `_pick_project_venv` 同一条纪律）。正向对照：同样的形状放在项目里就会被提供。
    """
    venv = _shape_venv((project if inside else tmp_path / "elsewhere") / ".venv")
    detail = {"code": projectenv.ERROR_MODULE_MISSING, "module": "lmfit", "venv": str(venv)}
    offer = deprepair.offer(str(project), "figure.py", "lmfit", detail)
    kinds = {t["kind"] for t in offer["targets"]}
    assert (deprepair.TARGET_PROJECT_VENV in kinds) is inside, offer["targets"]


@pytest.mark.parametrize(
    ("import_name", "distribution"),
    [("umap", "umap-learn"), ("skbio", "scikit-bio"), ("pywt", "PyWavelets")],
)
def test_import_name_differs_from_pypi_name_resolves_via_curated(
    tmp_path, import_name, distribution
):
    """`import umap` 不能落在「未知」或按同名装（PyPI 上的 `umap` 是无关的包）。"""
    req = depresolve.resolve(tmp_path, import_name)
    assert req is not None
    assert req.distribution == distribution
    assert req.resolution_source == depresolve.SOURCE_CURATED
    assert req.installable
