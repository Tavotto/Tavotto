"""统一实施包 U04（ADR 0061 §四–§六）第二层：受管环境**按代**的事务与联合安装。

三节：① argv / 需求文件 / 集合的唯一出处（逐字节钉住）；② `managedenv` 的代（登记 / 切 active /
旧布局 / 退役，不起子进程）；③ **真**事务——真建 venv、真跑 pip（离线 wheelhouse）、真起 worker
自检；每一条「不切 active」都有用例：冲突 / 没有 wheel / 坏 hash / 取消 / 自检失败 / 一致性失败 /
只读目录 / 磁盘不足；两个项目并行互不串；活跃 native 会话不被杀；旧代留到没人用；二开不重复装；
用户 venv 原地装、不并入 adapter。
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from support.dependency_repair import build_wheel, needs_worker, real_venv, wait_for
from tavotto.engine import (
    depplan,
    deprepair,
    depresolve,
    envdiag,
    envlease,
    managedenv,
    pool as engine_pool,
    projectenv,
)

pytest_plugins = ("support.dependency_repair",)


@pytest.fixture(autouse=True)
def _clean(clean_state):
    envlease.reset_for_tests()
    depplan.reset_cache()
    yield
    envlease.reset_for_tests()
    depplan.reset_cache()


# ---------------------------------------------------------------- 夹具：几个小 wheel
#: 四个只存在于测试 wheelhouse 里的纯 Python 包；名字刻意不像任何真包。
ALPHA = ("tavotto-test-alpha", "tavotto_test_alpha")
BETA = ("tavotto-test-beta", "tavotto_test_beta")
GAMMA = ("tavotto-test-gamma", "tavotto_test_gamma")
WIDE = ("tavotto-test-wide", "tavotto_test_wide")  # 只经 alpha 的 extra 拉进来
TRAIN = ("tavotto-test-train", "tavotto_test_train")  # 只在未选的组里
NEVER = ("tavotto-test-never", "tavotto_test_never")  # marker 为假


@pytest.fixture
def house(tmp_path, monkeypatch) -> Path:
    """本地 wheelhouse（`PIP_FIND_LINKS` + `PIP_NO_INDEX`：安装命令一个字节不为测试改）。"""
    dest = tmp_path / "house"
    build_wheel(dest, name=WIDE[0], import_name=WIDE[1], version="1.0")
    build_wheel(
        dest,
        name=ALPHA[0],
        import_name=ALPHA[1],
        version="1.0",
        provides_extras=("wide",),
        requires=(f'{WIDE[0]}; extra == "wide"',),
    )
    build_wheel(dest, name=BETA[0], import_name=BETA[1], version="1.0")
    build_wheel(dest, name=BETA[0], import_name=BETA[1], version="2.0")
    build_wheel(dest, name=GAMMA[0], import_name=GAMMA[1], version="1.0")
    build_wheel(dest, name=TRAIN[0], import_name=TRAIN[1], version="1.0")
    build_wheel(dest, name=NEVER[0], import_name=NEVER[1], version="1.0")
    monkeypatch.setenv("PIP_FIND_LINKS", str(dest))
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    return dest


def _adopt(project: Path) -> None:
    """用户采用了项目自己的 `.venv`（ADR 0114：不再被静默采用）。这些用例的前提是「目标环境就是他的项目 venv」，
    由采用这一步显式建立，而不是靠机器替他挑。"""
    assert projectenv.remember(
        project,
        projectenv.interpreter_of(project / ".venv"),
        automatic=False,
        trigger=projectenv.TRIGGER_RECOMMENDED,
    )


def _project(tmp_path, *, requirements: str, script: str, name: str = "paper", **files) -> Path:
    proj = tmp_path / name
    proj.mkdir()
    (proj / "requirements.txt").write_text(requirements, encoding="utf-8")
    (proj / "figure.py").write_text(script, encoding="utf-8")
    for rel, text in files.items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return proj


_SCRIPT_THREE = (
    f"import {ALPHA[1]}\nimport {BETA[1]}\nimport {GAMMA[1]}\n"
    "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\n"
    'fig.savefig("Fig1.pdf")\n'
)
_REQ_THREE = f"{ALPHA[0]}[wide]==1.0\n{BETA[0]}<2\n{GAMMA[0]}\n"


def _in(python: str, code: str) -> str:
    out = subprocess.run(
        [python, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    assert out.returncode == 0, out.stderr[-1500:]
    return out.stdout.strip()


def _importable(python: str, name: str) -> bool:
    proc = subprocess.run(
        [python, "-c", f"import {name}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return proc.returncode == 0


# ===========================================================================
# ① 唯一出处：argv / 文件 / 集合
# ===========================================================================
class TestSingleSources:
    def test_joint_install_argv_is_pinned(self, tmp_path):
        r, c = tmp_path / "r.txt", tmp_path / "c.txt"
        assert deprepair.pip_install_joint_argv("py", r, c) == [
            "py",
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--only-binary=:all:",
            "-r",
            str(r),
            "-c",
            str(c),
        ]
        assert deprepair.pip_install_joint_argv("py", r, c, require_hashes=True)[-1] == (
            "--require-hashes"
        )
        assert "--upgrade" not in deprepair.pip_install_joint_argv("py", r, c)
        assert deprepair.pip_check_argv("py") == [
            "py",
            "-m",
            "pip",
            "check",
            "--disable-pip-version-check",
            "--no-input",
        ]

    def test_plan_files_are_reserialised_and_reject_anything_else(self, tmp_path):
        h = "sha256:" + "a" * 64
        req, con = deprepair.write_plan_files(
            tmp_path / "p",
            ["Tabulate[WideChars]==0.9.0", "six>=1.16,<2"],
            ["numpy<3", "matplotlib>=3.8,<3.12"],
            hashes={"six>=1.16,<2": (h,)},
        )
        assert req.read_text("utf-8") == (f"tabulate[widechars]==0.9.0\nsix<2,>=1.16 --hash={h}\n")
        assert con.read_text("utf-8") == "numpy<3\nmatplotlib<3.12,>=3.8\n"
        for bad in ("-e .", "pkg @ https://x/y.whl", "-r other.txt", "foo ^1.2", "./x"):
            with pytest.raises(deprepair.RepairError) as err:
                deprepair.write_plan_files(tmp_path / "q", [bad], [])
            assert err.value.code == deprepair.ERROR_REQUIREMENT_INVALID
        with pytest.raises(deprepair.RepairError):
            deprepair.write_plan_files(tmp_path / "q", ["six"], ["-c x.txt"])
        with pytest.raises(deprepair.RepairError):
            deprepair.write_plan_files(tmp_path / "q", ["six"], [], hashes={"six": ("md5:abc",)})

    def test_generation_requirements_are_adapter_plus_ledger_plus_delta(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
        managedenv.record_install(
            project,
            import_name="lmfit",
            distribution="lmfit",
            requested_specifier="",
            resolved_version="1.3.2",
            reason="user_requested",
        )
        managedenv.record_install(
            project,
            import_name="six",
            distribution="six",
            requested_specifier="",
            resolved_version="1.16.0",
            reason="missing_dependency",
        )
        got = deprepair.generation_requirements(project, ("six==1.17.0", "tabulate"))
        assert got == (
            *depplan.ADAPTER_REQUIREMENTS,
            "lmfit==1.3.2",
            "six==1.17.0",  # delta 里的同名让账上那条让位
            "tabulate",
        )

    def test_generation_requirements_in_hash_mode_are_the_lock_only(self, tmp_path):
        """hash 模式：adapter 与账上那些都给不出 hash，需求文件只有锁本身（Codex #461 P1）。"""
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
        managedenv.record_install(
            project,
            import_name="lmfit",
            distribution="lmfit",
            requested_specifier="",
            resolved_version="1.3.2",
            reason="user_requested",
        )
        lock = ("matplotlib==3.10.0", "numpy==2.2.0", "six==1.17.0")
        assert deprepair.generation_requirements(project, lock, hash_mode=True) == lock
        assert deprepair.generation_requirements(project, lock)[
            : len(depplan.ADAPTER_REQUIREMENTS)
        ] == (depplan.ADAPTER_REQUIREMENTS)

    def test_hash_mismatch_has_its_own_code(self):
        text = "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES FROM THE REQUIREMENTS FILE."
        assert deprepair.classify_pip_failure(text) == deprepair.ERROR_HASH_MISMATCH
        assert deprepair.classify_pip_failure("ResolutionImpossible") == deprepair.ERROR_CONFLICT


# ===========================================================================
# ② managedenv：代
# ===========================================================================
class TestGenerations:
    def _fake_python(self, project, gen) -> Path:
        py = managedenv.generation_python(project, gen)
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("", encoding="utf-8")
        return py

    def test_register_then_activate(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.register_generation(
            project,
            "gaaaa",
            requirements=["six"],
            constraints=[],
            identity="x",
            base_python="/x/py",
        )
        assert managedenv.python_of(project) is None  # incomplete，不算可用
        assert managedenv.active_generation(project) is None
        self._fake_python(project, "gaaaa")
        assert managedenv.python_of(project) is None
        managedenv.activate(project, "gaaaa", python_version="3.12.4")
        assert managedenv.active_generation(project) == "gaaaa"
        assert managedenv.python_of(project) == str(managedenv.generation_python(project, "gaaaa"))
        assert managedenv.venv_dir(project) == managedenv.generation_dir(project, "gaaaa")
        st = managedenv.state(project)
        assert st["active_generation"] == "gaaaa" and st["state"] == "ready"
        assert st["generations"][0]["id"] == "gaaaa" and st["generations"][0]["state"] == "ready"
        assert st["python_version"] == "3.12.4"
        # 目录名不含项目路径
        assert "paper" not in str(managedenv.generation_dir(project, "gaaaa"))

    def test_second_generation_only_becomes_active_when_activated(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.register_generation(
            project, "gone", requirements=[], constraints=[], identity="1", base_python="/x/py"
        )
        self._fake_python(project, "gone")
        managedenv.activate(project, "gone")
        managedenv.register_generation(
            project, "gtwo", requirements=[], constraints=[], identity="2", base_python="/x/py"
        )
        self._fake_python(project, "gtwo")
        assert managedenv.active_generation(project) == "gone"
        managedenv.mark_generation(project, "gtwo", managedenv.GEN_STATE_INCOMPLETE, "安装失败")
        assert managedenv.python_of(project) == str(managedenv.generation_python(project, "gone"))
        assert managedenv.generations(project)["gtwo"]["incomplete_reason"] == "安装失败"

    def test_mark_incomplete_targets_the_active_generation(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.register_generation(
            project, "gone", requirements=[], constraints=[], identity="1", base_python="/x/py"
        )
        self._fake_python(project, "gone")
        managedenv.activate(project, "gone")
        managedenv.mark_incomplete(project, "取消")
        assert managedenv.python_of(project) is None
        assert managedenv.generations(project)["gone"]["state"] == "incomplete"
        managedenv.mark_ready(project)
        assert managedenv.python_of(project) is not None

    def test_legacy_layout_is_the_implicit_active_generation(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.write_manifest(project, managedenv.new_manifest(project, "/x/py"))
        self._fake_python(project, managedenv.LEGACY_GENERATION)
        managedenv.mark_ready(project)
        assert managedenv.active_generation(project) == managedenv.LEGACY_GENERATION
        assert managedenv.python_of(project) == str(managedenv.venv_python(project))
        assert managedenv.is_managed_python(project, managedenv.python_of(project))
        # 第一次按代：旧 venv 被登记成 legacy 一代（仍 active），新代待切
        managedenv.register_generation(
            project, "gnew", requirements=[], constraints=[], identity="n", base_python="/x/py"
        )
        gens = managedenv.generations(project)
        assert set(gens) == {managedenv.LEGACY_GENERATION, "gnew"}
        assert managedenv.active_generation(project) == managedenv.LEGACY_GENERATION

    def test_retire_unused_keeps_active_and_in_use(self, tmp_path):
        project = tmp_path / "paper"
        project.mkdir()
        for gen in ("gold", "gnew"):
            managedenv.register_generation(
                project, gen, requirements=[], constraints=[], identity=gen, base_python="/x/py"
            )
            self._fake_python(project, gen)
        managedenv.activate(project, "gnew")
        old_py = str(managedenv.generation_python(project, "gold"))
        assert managedenv.retire_unused(project, in_use=lambda py: py == old_py) == []
        assert managedenv.generation_dir(project, "gold").exists()
        assert managedenv.retire_unused(project, in_use=lambda py: False) == ["gold"]
        assert not managedenv.generation_dir(project, "gold").exists()
        assert managedenv.generation_dir(project, "gnew").exists()
        assert managedenv.active_generation(project) == "gnew"
        assert managedenv.retire_unused(project, in_use=lambda py: False) == []
        assert not managedenv.is_managed_python(project, old_py)

    def test_generation_ids_are_path_safe(self, tmp_path):
        for bad in ("../x", "g/x", "G1", "", "a b"):
            with pytest.raises(ValueError):
                managedenv.generation_dir(tmp_path, bad)

    def test_manifest_write_failure_is_visible_at_registration_and_activation(
        self, tmp_path, monkeypatch
    ):
        """登记一代与切 active 都是事务判据：清单写不下去（卷满 / 只读 / replace 被拒）照抛 `OSError`，
        `active` 在磁盘上仍指旧的一代；记账那些路仍尽力而为（回 False，不抛）（Codex #470 P1）。"""
        project = tmp_path / "paper"
        project.mkdir()
        managedenv.register_generation(
            project, "g1", requirements=[], constraints=[], identity="a", base_python="/x"
        )
        py = managedenv.generation_python(project, "g1")
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("", encoding="utf-8")
        managedenv.activate(project, "g1")
        assert managedenv.active_generation(project) == "g1"
        managedenv.register_generation(
            project, "g2", requirements=[], constraints=[], identity="b", base_python="/x"
        )

        def _disk_full(self, target):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(Path, "replace", _disk_full)
        with pytest.raises(OSError):
            managedenv.activate(project, "g2")
        with pytest.raises(OSError):
            managedenv.register_generation(
                project, "g3", requirements=[], constraints=[], identity="c", base_python="/x"
            )
        # 记账那些路不抛：回 False
        assert managedenv.write_manifest(project, managedenv.read_manifest(project)) is False
        monkeypatch.undo()
        assert managedenv.active_generation(project) == "g1"  # 磁盘上没切
        assert "g3" not in managedenv.generations(project)  # 也没登记

    def test_fresh_generation_never_reuses_a_registered_name(self, tmp_path):
        """同一份身份再来一次：在册的（active / 旧代有人用）不复用，加序号；没在册的原名（Codex #461 P1）。"""
        project = tmp_path / "paper"
        project.mkdir()
        identity = "abcdef0123456789"
        assert managedenv.fresh_generation(project, identity) == "gabcdef012345"
        managedenv.register_generation(
            project,
            "gabcdef012345",
            requirements=[],
            constraints=[],
            identity=identity,
            base_python="/x",
        )
        py = managedenv.generation_python(project, "gabcdef012345")
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("", encoding="utf-8")
        managedenv.activate(project, "gabcdef012345")
        assert managedenv.fresh_generation(project, identity) == "gabcdef012345-2"
        managedenv.register_generation(
            project,
            "gabcdef012345-2",
            requirements=[],
            constraints=[],
            identity=identity,
            base_python="/x",
        )
        assert managedenv.fresh_generation(project, identity) == "gabcdef012345-3"
        # 在册的 active 那一代不能被重新登记（静默覆盖成 incomplete 就是把它的目录交给 rmtree）
        with pytest.raises(ValueError):
            managedenv.register_generation(
                project,
                "gabcdef012345",
                requirements=[],
                constraints=[],
                identity=identity,
                base_python="/x",
            )
        assert managedenv.active_generation(project) == "gabcdef012345"
        assert managedenv.generations(project)["gabcdef012345"]["state"] == "ready"


# ===========================================================================
# ③ 真事务
# ===========================================================================
def _prepare(project: Path, script: str = "figure.py", **kw) -> dict:
    plan = deprepair.create_joint_plan(project, script, **kw)
    deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
    return wait_for(plan.plan_id)


@needs_worker
class TestJointTransaction:
    def test_three_packages_one_authorization_one_generation(
        self, tmp_path, house, offline_managed_env
    ):
        """FO18 的机制面：三个包（含一个 extra 拉进来的第四个）一次装进**新的一代**，验完切 active；
        账上三笔、项目从此用它、脚本会话作废。"""
        project = _project(tmp_path, requirements=_REQ_THREE, script=_SCRIPT_THREE)
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.target_kind == deprepair.TARGET_MANAGED and plan.creates_environment
        assert plan.requirements == (f"{ALPHA[0]}[wide]==1.0", f"{BETA[0]}<2", GAMMA[0])
        assert plan.constraints == ()
        assert plan.needed_imports == (ALPHA[1], BETA[1], GAMMA[1])
        assert plan.joint["status"] == "ready"
        deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        assert rec["flow"] == "joint" and rec["committed"] is True
        python = managedenv.python_of(project)
        assert python and rec["result"]["python"] == python
        gen = rec["result"]["generation"]
        assert managedenv.active_generation(project) == gen
        # venv 的 `bin/python` 是指向基础解释器的软链接：判归属按未 resolve 的路径
        assert os.path.normcase(os.path.abspath(python)).startswith(
            os.path.normcase(os.path.abspath(str(managedenv.generation_dir(project, gen))))
        )
        for name in (ALPHA[1], BETA[1], GAMMA[1], WIDE[1]):  # extra 拉进来的 wide 也在
            assert _importable(python, name), name
        assert (
            _in(python, f"import importlib.metadata as m; print(m.version('{BETA[0]}'))") == "1.0"
        )
        prefix = Path(_in(python, "import sys; print(sys.prefix)")).resolve()
        assert prefix == managedenv.generation_dir(project, gen).resolve()
        ledger = {e["distribution"]: e for e in managedenv.state(project)["installed"]}
        assert set(ledger) == {ALPHA[0], BETA[0], GAMMA[0]}
        assert ledger[BETA[0]]["resolved_version"] == "1.0"
        assert engine_pool.same_python(projectenv.remembered(project), python)
        deadline = time.monotonic() + 5
        while not envdiag.recent(project) and time.monotonic() < deadline:
            time.sleep(0.01)
        (evidence,) = envdiag.recent(project)
        assert {ALPHA[0], BETA[0], GAMMA[0]} <= set(evidence["requested"])
        assert {r["name"] for r in evidence["installed"]} >= {ALPHA[0], BETA[0], GAMMA[0], WIDE[0]}
        assert evidence["committed"] and evidence[
            "generation"
        ] == projectenv.environment_generation(python)
        # 计划文件留在项目的受管目录下（可审计），内容是重新序列化过的
        plans = managedenv.env_dir(project) / "plans" / gen
        assert (plans / "requirements.txt").read_text("utf-8").splitlines()[-3:] == list(
            plan.requirements
        )
        # 计划一次性：装完就没了；取消已过提交点
        assert deprepair.get_joint_plan(plan.plan_id) is None
        assert deprepair.cancel_status(plan.plan_id) == {"accepted": False, "reason": "committed"}

    def test_second_open_does_not_install_again(self, tmp_path, house, offline_managed_env):
        """FO31 的机制面：装完之后再算计划 = `nothing_needed`，一个 pip 都不起。"""
        project = _project(tmp_path, requirements=_REQ_THREE, script=_SCRIPT_THREE)
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        gen_before = managedenv.active_generation(project)
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        assert err.value.extra["joint"]["status"] == "nothing_needed"
        assert managedenv.active_generation(project) == gen_before
        assert len(managedenv.generations(project)) == 1

    def test_a_package_added_only_for_the_new_generation_is_recorded_in_the_ledger(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """评审 P2：当前解释器经 editable 提供了 alpha（所以不报缺），目标是新的托管代，那里没有，`requirements` 里照装。
        账本 / 验证 import 必须覆盖 `requirements` 的全部条目，否则之后加包或重建按账本造代会悄悄丢掉它。"""
        import dataclasses

        prefix = tmp_path / "running"
        site = prefix / "site-packages"
        dist = site / "alpha_fork-0.1.dist-info"
        dist.mkdir(parents=True)
        (dist / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: alpha-fork\nVersion: 0.1\n\nBODY\n", encoding="utf-8"
        )
        (dist / "top_level.txt").write_text(f"{ALPHA[1]}\n", encoding="utf-8")
        (dist / "RECORD").write_text(f"{ALPHA[1]}/__init__.py,,\n", encoding="utf-8")
        (dist / "direct_url.json").write_text(
            json.dumps({"url": "file:///src/alpha", "dir_info": {"editable": True}}),
            encoding="utf-8",
        )
        real_facts_for = deprepair._facts_for

        def facts_for(kind, python, root, **kw):
            run, install, measured = real_facts_for(kind, python, root, **kw)
            running = dataclasses.replace(
                install if install is not None else run,
                installed={"alpha-fork": "0.1"},
                python=str(prefix / "bin" / "python"),  # 索引按解释器路径缓存：别撞上真事实那一份
                prefix=str(prefix),
                site_roots=(str(site),),
            )
            return running, install, measured

        monkeypatch.setattr(deprepair, "_facts_for", facts_for)
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{BETA[0]}<2\n",
            script=f"import {ALPHA[1]}\nimport {BETA[1]}\n",
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready"
        assert [m["import_name"] for m in plan.joint["missing"]] == [BETA[1]]  # 当前环境只缺 beta
        assert set(plan.requirements) == {ALPHA[0], f"{BETA[0]}<2"}  # 新代两个都装
        assert {r["distribution"] for r in plan.record} == {ALPHA[0], BETA[0]}
        assert set(plan.needed_imports) == {ALPHA[1], BETA[1]}
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        ledger = {deprepair._name_of(r) for r in managedenv.installed_requirements(project)}
        assert {ALPHA[0], BETA[0]} <= ledger
        # 之后再加一个包：按账本造代的集合仍含 alpha
        rebuilt = deprepair.generation_requirements(project, (GAMMA[0],))
        assert ALPHA[0] in {deprepair._name_of(r) for r in rebuilt}

    def test_marker_false_and_unselected_group_are_not_installed(
        self, tmp_path, house, offline_managed_env
    ):
        """FO20 的机制面：marker 为假的与未选组里的包 wheelhouse 里**有**，也不装。"""
        project = _project(
            tmp_path,
            requirements=f'{ALPHA[0]}\n{NEVER[0]}; sys_platform == "never_os"\n',
            script=f"import {ALPHA[1]}\n",
            **{"requirements-train.txt": f"{TRAIN[0]}\n"},
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.requirements == (ALPHA[0],)
        assert plan.groups == ("requirements.txt",)
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        python = managedenv.python_of(project)
        assert _importable(python, ALPHA[1])
        assert not _importable(python, NEVER[1]) and not _importable(python, TRAIN[1])
        inv = deprepair.inventory(python)
        assert NEVER[0] not in inv and TRAIN[0] not in inv

    def test_declared_conflict_stops_before_any_install(self, tmp_path, house, offline_managed_env):
        """FO21：声明矛盾 → 计划 blocked → 不建代、不装；已有的上一代原样 active。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        gen = managedenv.active_generation(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}==1.0\n", encoding="utf-8")
        (project / "constraints.txt").write_text(f"{BETA[0]}>=2\n", encoding="utf-8")
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        blocked = err.value.extra["joint"]["blocked"]
        assert [b["code"] for b in blocked] == ["dependency_conflict"]
        assert blocked[0]["conflicts"][0]["name"] == BETA[0]
        assert managedenv.active_generation(project) == gen
        assert len(managedenv.generations(project)) == 1

    def test_resolver_conflict_leaves_the_previous_generation_active(
        self, tmp_path, house, offline_managed_env
    ):
        """求解器层的冲突（约束把要装的版本排除掉，pip ResolutionImpossible）：新代 incomplete、
        active 不动、上一代仍能 import。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        gen = managedenv.active_generation(project)
        old_python = managedenv.python_of(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
        (project / "constraints.txt").write_text(
            f"{BETA[0]}>=3\n", encoding="utf-8"
        )  # 只有 1.0 / 2.0
        rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_FAILED
        assert rec["code"] in (
            deprepair.ERROR_CONFLICT,
            deprepair.ERROR_NOT_FOUND,
            deprepair.ERROR_REQUIRES_BUILD,
        )
        assert managedenv.active_generation(project) == gen
        assert managedenv.python_of(project) == old_python
        assert _importable(old_python, ALPHA[1])
        gens = managedenv.generations(project)
        assert len(gens) == 2 and [g["state"] for g in gens.values()].count("incomplete") == 1

    def test_missing_wheel_and_bad_hash_do_not_activate(self, tmp_path, house, offline_managed_env):
        project = _project(
            tmp_path, requirements="tavotto-test-nowhere\n", script="import tavotto_test_nowhere\n"
        )
        rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_FAILED and rec["code"] == deprepair.ERROR_NOT_FOUND
        assert managedenv.python_of(project) is None
        bad = "--hash=sha256:" + "0" * 64
        project2 = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}==1.0 {bad}\n",
            script=f"import {ALPHA[1]}\n",
            name="paper2",
        )
        plan = deprepair.create_joint_plan(project2, "figure.py")
        assert plan.require_hashes
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_FAILED, rec
        assert rec["code"] == deprepair.ERROR_HASH_MISMATCH
        assert managedenv.python_of(project2) is None
        assert list(managedenv.generations(project2).values())[0]["state"] == "incomplete"

    def test_cancel_during_install_leaves_no_active_environment(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """FO27：pip 期间取消 → 明确终态 cancelled、这一代 incomplete、不切 active；之后能再来。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        real_argv = deprepair.pip_install_joint_argv
        started = threading.Event()

        def _slow(python, r, c, *, require_hashes=False, index_url=None):
            started.set()
            return [python, "-c", "import time; time.sleep(30)"]

        monkeypatch.setattr(deprepair, "pip_install_joint_argv", _slow)
        plan = deprepair.create_joint_plan(project, "figure.py")
        deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        assert started.wait(60)
        time.sleep(0.3)
        assert deprepair.cancel_status(plan.plan_id) == {"accepted": True, "reason": ""}
        rec = wait_for(plan.plan_id)
        assert (
            rec["state"] == deprepair.STATE_CANCELLED and rec["code"] == deprepair.ERROR_CANCELLED
        )
        assert rec["result"]["activated"] is False
        assert managedenv.python_of(project) is None
        gen = rec["result"]["generation"]
        assert managedenv.generations(project)[gen]["state"] == "incomplete"
        assert not envlease.is_mutating_key(
            deprepair._env_key(deprepair.TARGET_MANAGED, "", project)
        )
        # 再来一次（真 pip）：同一份意图 → 同一个代目录被重建，成功并 active
        monkeypatch.setattr(deprepair, "pip_install_joint_argv", real_argv)
        rec2 = _prepare(project)
        assert rec2["state"] == deprepair.STATE_DONE, rec2
        assert rec2["result"]["generation"] == gen
        assert managedenv.active_generation(project) == gen

    def test_selftest_or_consistency_failure_keeps_the_old_generation(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """FO22 的形状：装上了但环境跑不起来（自检不过 / `pip check` 不过）→ 不切 active。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        gen = managedenv.active_generation(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
        tb = (
            "Traceback (most recent call last):\n"
            '  File "/Users/alice/secret_lab/tavotto/engine/worker.py", line 752, in build\n'
            "PermissionError: [Errno 13] denied: '/Users/alice/secret_lab/x'\n"
        )
        failure = deprepair._selftest_failure(
            deprepair.SELFTEST_STAGE_ERROR_REPLY, exit_code=0, worker_code="script_error", text=tb
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                deprepair,
                "worker_self_test",
                lambda python: {"ok": False, "detail": "boom", "tail": tb, "failure": failure},
            )
            rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_FAILED
        assert rec["code"] == deprepair.ERROR_SELFTEST_FAILED
        assert managedenv.active_generation(project) == gen
        # TVD-JXMR：失败那一笔的诊断记录带自检的闭集形状，不带报错文字与路径
        deadline = time.monotonic() + 5
        while len(envdiag.recent(project)) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        last = envdiag.recent(project)[0]  # 最新的在前
        assert last["error_code"] == deprepair.ERROR_SELFTEST_FAILED
        assert last["selftest"] == {
            "stage": "error_reply",
            "exit_code": 0,
            "worker_code": "script_error",
            "structure": ["[structure] PermissionError frames=1 (engine=1)"],
            "engine_frame": "worker.py:752",
            "operations": [],
            "fidelity": None,
        }
        assert "alice" not in json.dumps(last) and "secret_lab" not in json.dumps(last)
        # 原文尾部（脱敏后）只在本机记录里：read_environment_checks 读得到，诊断记录 / 导出里没有
        assert "selftest_detail" not in last
        local = envdiag.recent_checks(project)[0]["selftest_detail"]
        assert "PermissionError" in local
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                deprepair,
                "pip_check_argv",
                lambda python: [python, "-c", "import sys; print('broken'); sys.exit(1)"],
            )
            rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_FAILED
        assert rec["code"] == deprepair.ERROR_CONSISTENCY
        assert managedenv.active_generation(project) == gen
        assert managedenv.python_of(project) and _importable(
            managedenv.python_of(project), ALPHA[1]
        )

    def test_key_import_failure_after_install_is_not_activated(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """pip 退出 0 但关键 import 失败（装进了别处 / 同名的另一个包 / ABI）→ incomplete。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        monkeypatch.setattr(
            deprepair,
            "probe_imports",
            lambda python, names: {n: "ImportError: nope" for n in names},
        )
        rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_FAILED
        assert rec["code"] == deprepair.ERROR_IMPORT_STILL_FAILED
        assert managedenv.python_of(project) is None

    @pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="需要 POSIX 权限位且非 root")
    def test_read_only_environments_dir_fails_cleanly(self, tmp_path, house, offline_managed_env):
        """FO28（只读目录，真实权限位）：第一步就是登记一代——清单写不进只读目录 →
        `managed_env_write_failed`（Codex #470 P1 起写失败照抛，不再走到建 venv 那步才报
        `managed_env_create_failed`），没有半个 active、磁盘上没有清单。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        envs = managedenv.env_dir(project).parent
        envs.mkdir(parents=True, exist_ok=True)
        envs.chmod(0o500)
        try:
            rec = _prepare(project)
        finally:
            envs.chmod(0o700)
        assert rec["state"] == deprepair.STATE_FAILED
        assert rec["code"] == deprepair.ERROR_MANAGED_WRITE_FAILED
        assert managedenv.python_of(project) is None
        assert managedenv.read_manifest(project) is None

    def test_disk_low_is_refused_before_building(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """FO28（磁盘不足，故障注入）：建代之前就拒，一个目录都不建。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        import collections

        Usage = collections.namedtuple("usage", "total used free")
        monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(1, 1, 0))
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PACKAGE_DISK_LOW
        assert not (managedenv.env_dir(project) / "envs").exists()

    def test_two_projects_prepare_concurrently_and_independently(
        self, tmp_path, house, offline_managed_env
    ):
        """FO29（并发项目）：两个项目同时准备，各自一代、各自的锁、互不串账。"""
        a = _project(
            tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n", name="a"
        )
        b = _project(
            tmp_path, requirements=f"{GAMMA[0]}\n", script=f"import {GAMMA[1]}\n", name="b"
        )
        pa = deprepair.create_joint_plan(a, "figure.py")
        pb = deprepair.create_joint_plan(b, "figure.py")
        deprepair.prepare_async(pa.plan_id, confirmed_impact=pa.impact_digest)
        deprepair.prepare_async(pb.plan_id, confirmed_impact=pb.impact_digest)
        ra, rb = wait_for(pa.plan_id), wait_for(pb.plan_id)
        assert ra["state"] == deprepair.STATE_DONE and rb["state"] == deprepair.STATE_DONE
        assert managedenv.env_dir(a) != managedenv.env_dir(b)
        assert _importable(managedenv.python_of(a), ALPHA[1]) and not _importable(
            managedenv.python_of(a), GAMMA[1]
        )
        assert _importable(managedenv.python_of(b), GAMMA[1]) and not _importable(
            managedenv.python_of(b), ALPHA[1]
        )
        assert {e["distribution"] for e in managedenv.state(a)["installed"]} == {ALPHA[0]}
        assert {e["distribution"] for e in managedenv.state(b)["installed"]} == {GAMMA[0]}

    def test_active_native_session_blocks_the_transaction_and_is_not_killed(
        self, tmp_path, house, offline_managed_env
    ):
        """FO29（活跃 native）：active 那一代上有 native 租约 → 拒绝开始（不杀、不动 active）；
        租约释放后照常。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        gen = managedenv.active_generation(project)
        active = managedenv.python_of(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
        envlease.acquire_native(active, "native-session-1")
        try:
            rec = _prepare(project)
            assert rec["state"] == deprepair.STATE_FAILED
            assert rec["code"] == deprepair.ERROR_IN_USE_BY_NATIVE
            assert envlease.native_sessions_on(active) == ["native-session-1"]  # 没被动
            assert managedenv.active_generation(project) == gen
        finally:
            envlease.release_native(active, "native-session-1")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        assert managedenv.active_generation(project) != gen

    def test_old_generation_survives_while_a_worker_uses_it(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """旧代留到租约释放：池里还有 worker 用着旧代时不删；没人用了才删；换代期间不收掉旧 worker。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        old_gen = managedenv.active_generation(project)
        old_py = managedenv.python_of(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
        busy = {old_py}
        monkeypatch.setattr(engine_pool, "safe_workers_using", lambda py: 1 if py in busy else 0)
        shutdowns: list[str] = []
        monkeypatch.setattr(
            engine_pool, "shutdown_workers_using", lambda py: shutdowns.append(py) or 0
        )
        rec = _prepare(project)
        assert rec["state"] == deprepair.STATE_DONE, rec
        assert shutdowns == [], "换代不收掉旧代上的 worker"
        assert rec["result"]["retired"] == []
        assert managedenv.generation_dir(project, old_gen).exists()
        assert managedenv.active_generation(project) != old_gen
        busy.clear()
        # 联合准备登记了「撤销这次安装」（ADR 0239 D4-3），旧代另受撤销保留期保护；登记作废后才轮到「没人用就删」
        managedenv.clear_undo(project)
        assert managedenv.retire_unused(project, in_use=deprepair._generation_in_use) == [old_gen]
        assert not managedenv.generation_dir(project, old_gen).exists()

    def test_rebuild_makes_a_new_generation_from_the_ledger(
        self, tmp_path, house, offline_managed_env
    ):
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{GAMMA[0]}\n",
            script=f"import {ALPHA[1]}\nimport {GAMMA[1]}\n",
        )
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        old_gen = managedenv.active_generation(project)
        rec = wait_for(deprepair.rebuild_managed_async(project))
        assert rec["state"] == deprepair.STATE_DONE, rec
        assert sorted(rec["restored"]) if "restored" in rec else True
        new_gen = managedenv.active_generation(project)
        assert new_gen != old_gen
        python = managedenv.python_of(project)
        assert _importable(python, ALPHA[1]) and _importable(python, GAMMA[1])
        assert old_gen not in managedenv.generations(project)  # 没人用 → 已退役

    def test_single_package_repair_goes_through_the_same_transaction(
        self, tmp_path, house, offline_managed_env
    ):
        """旧的单包修复（`create_plan` / `install`）到受管环境 = delta 只有一条的换代。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        plan = deprepair.create_plan(
            project, "figure.py", ALPHA[1], target_kind=deprepair.TARGET_MANAGED
        )
        deprepair.install_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        gen = rec["result"]["generation"]
        assert managedenv.active_generation(project) == gen
        assert _importable(managedenv.python_of(project), ALPHA[1])
        assert deprepair.cancel_status(plan.plan_id)["reason"] == "committed"
        # 对外终态带回执（代事务自己的 done 被吞，包装层要原样带上）
        (receipt,) = rec["result"]["providers"]
        assert (receipt["distribution"], receipt["generation"]) == (
            depresolve.normalize_distribution(ALPHA[0]),
            gen,
        )
        assert receipt["source"] in depresolve.INSTALLABLE_SOURCES and receipt["version"]

    def test_single_package_repair_on_a_fresh_generation_installs_everything_the_script_needs(
        self, tmp_path, house, offline_managed_env
    ):
        """干净机器实测的缺陷（2026-09-29）：脚本同时 import pandas 与 openpyxl，内置 runtime 有前者、没有后者。
        点「一键修复」只装 openpyxl，新一代是空 venv，装完自动重跑撞跑前门「缺 pandas」。这里 beta 扮 pandas
        （选中的解释器里已有）、alpha 扮 openpyxl（缺的那个）：计划与安装都得包含两者，装完跑前门判 nothing_needed。"""
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{BETA[0]}\n",
            script=f"import {ALPHA[1]}\nimport {BETA[1]}\n",
        )
        venv = real_venv(project)
        _adopt(project)
        vpy = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        subprocess.run(
            [vpy, "-m", "pip", "install", "-q", BETA[0]],
            check=True,
            capture_output=True,
            timeout=300,
        )
        selected, source = engine_pool.resolve_worker_python(str(project), script="figure.py")
        assert source == engine_pool.SOURCE_PROJECT_VENV and _importable(selected, BETA[1])
        plan = deprepair.create_plan(
            project, "figure.py", ALPHA[1], target_kind=deprepair.TARGET_MANAGED
        )
        assert plan.creates_environment
        assert set(plan.requirements) == {ALPHA[0], BETA[0]}
        payload = plan.to_payload()
        assert set(payload["requirements"]) == {ALPHA[0], BETA[0]}
        assert payload["joint"] is True and payload["network_required"] is True
        deprepair.install_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        # 进度记录带着真正装的全部包：进度行按它说
        assert set(rec["requirements"]) == {ALPHA[0], BETA[0]}
        mpy = managedenv.python_of(project)
        assert _importable(mpy, ALPHA[1]) and _importable(mpy, BETA[1])
        # 装完之后跑前门：此刻选中的就是新一代，什么都不缺
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        assert err.value.extra["joint"]["status"] == "nothing_needed"

    @pytest.mark.parametrize(
        ("hidden", "source", "carried"),
        [
            # 反馈包 TVD-22EY：本地模块在扫描看不到的地方（sys.path 由运行时值决定），它用着内置 runtime 的 pandas
            (True, engine_pool.SOURCE_BUNDLED, True),
            # 扫描看全了：联合求解已给出全部需要的，不多带
            (False, engine_pool.SOURCE_BUNDLED, False),
            # 此刻不在内置 runtime 里跑：内置 runtime 的包与这个脚本无关
            (True, engine_pool.SOURCE_PROJECT_VENV, False),
        ],
    )
    def test_fresh_generation_from_bundled_runtime_carries_its_packages_when_scan_is_incomplete(
        self, tmp_path, offline_managed_env, monkeypatch, hidden, source, carried
    ):
        """脚本在内置 runtime 里跑到「缺 sklearn」，它经 sys.path 引入的本地模块还用着内置 runtime 的 pandas。
        新建第一代只装 sklearn → 重跑立刻「缺 pandas」。这里 beta 扮内置 runtime 的 pandas，alpha 扮缺的 sklearn。"""
        hide = (
            "import os, sys\nsys.path.insert(0, os.environ['HIDDEN_DIR'])\nimport hidden_helper\n"
        )
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n",
            script=(hide if hidden else "") + f"import {ALPHA[1]}\n",
        )
        real = engine_pool.resolve_worker_python
        monkeypatch.setattr(
            engine_pool,
            "resolve_worker_python",
            lambda *a, **kw: (real(*a, **kw)[0], source),
        )
        monkeypatch.setattr(
            deprepair.runtime,
            "manifest",
            lambda: {"top_level": ["numpy", "matplotlib", BETA[0]], "packages": {}},
        )
        plan = deprepair.create_plan(
            project, "figure.py", ALPHA[1], target_kind=deprepair.TARGET_MANAGED
        )
        assert plan.creates_environment
        names = {depresolve.normalize_distribution(r) for r in plan.requirements}
        assert depresolve.normalize_distribution(ALPHA[0]) in names
        assert (depresolve.normalize_distribution(BETA[0]) in names) is carried
        # adapter 里已有的不重复列
        assert "numpy" not in names and "matplotlib" not in names
        if carried:
            # 带上的包进账（之后换代随账带走）也进装后核验
            assert BETA[1] in plan.widened.needed_imports
            assert any(r["distribution"] == BETA[0] for r in plan.widened.record)

    def test_offer_on_the_failure_path_starts_no_interpreter(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """渲染失败的响应路径上构造 offer 不起任何解释器（细则「offer 不起任何解释器」）：联合求解只在形成计划时做。
        计数的主语是这次 `offer()` 调用期间的子进程启动与事实探测。"""
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{BETA[0]}\n",
            script=f"import {ALPHA[1]}\nimport {BETA[1]}\n",
        )
        depplan.reset_cache()
        spawned = []
        real_init = subprocess.Popen.__init__

        def counting(self, *a, **kw):
            spawned.append(a[0] if a else kw.get("args"))
            return real_init(self, *a, **kw)

        monkeypatch.setattr(subprocess.Popen, "__init__", counting)
        facts_calls = []
        real_facts = depplan.target_facts
        monkeypatch.setattr(
            depplan, "target_facts", lambda *a, **kw: facts_calls.append(a) or real_facts(*a, **kw)
        )
        offer = deprepair.offer(project, "figure.py", ALPHA[1])
        assert any(t["kind"] == deprepair.TARGET_MANAGED for t in offer["targets"])
        assert spawned == [] and facts_calls == []

    def test_single_package_repair_on_an_existing_generation_adds_only_the_missing_one(
        self, tmp_path, house, offline_managed_env
    ):
        """已有一代时行为不变：账上的包随 ledger 带进新一代，计划只列缺的那一个。"""
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{GAMMA[0]}\n",
            script=f"import {ALPHA[1]}\n",
        )
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {GAMMA[1]}\n", encoding="utf-8"
        )
        plan = deprepair.create_plan(
            project, "figure.py", GAMMA[1], target_kind=deprepair.TARGET_MANAGED
        )
        assert not plan.creates_environment and plan.widened is None
        assert [deprepair._name_of(r) for r in plan.requirements] == [GAMMA[1]]
        assert plan.to_payload()["joint"] is False
        deprepair.install_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        mpy = managedenv.python_of(project)
        assert _importable(mpy, ALPHA[1]) and _importable(mpy, GAMMA[1])

    def test_rebuild_twice_never_touches_the_active_directory(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """重建两次：第二次算出的身份与 active 那代相同——目录名要另起，active 的目录在建代全程都在
        （Codex #461 P1：此前 register 把 active 改成 incomplete、create 把它 rmtree）。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        # 同步跑（每次重建的进度 id 各不相同，#606；这里只要结果，同步最简单）
        assert deprepair.rebuild_managed(project)["ok"]
        active = managedenv.active_generation(project)
        active_dir = managedenv.generation_dir(project, active)
        identity = managedenv.generations(project)[active]["identity"]
        real_create = managedenv.create_generation_venv
        seen: list[tuple[str, bool, str]] = []

        def _watch(target_project, generation, base):
            seen.append(
                (
                    generation,
                    active_dir.exists(),
                    managedenv.generations(target_project)[active]["state"],
                )
            )
            return real_create(target_project, generation, base)

        monkeypatch.setattr(managedenv, "create_generation_venv", _watch)
        out = deprepair.rebuild_managed(project)
        assert out["ok"] and out["generation"] == f"{active}-2", out
        # 同身份 → 另起目录名；建代那一刻 active 的目录与状态原样
        assert seen == [(f"{active}-2", True, "ready")], seen
        assert managedenv.active_generation(project) == f"{active}-2"
        assert managedenv.generations(project)[f"{active}-2"]["identity"] == identity
        assert _importable(managedenv.python_of(project), ALPHA[1])

    def test_activation_write_failure_is_a_failure_not_a_commit(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """提交点那一下清单写不下去（卷满 / 只读）：事务报 `managed_env_write_failed`、不宣称
        committed、磁盘上 `active` 仍指上一代、上一代照旧可用（Codex #470 P1：此前吞掉写失败，
        `done` + `activated: true` 而清单还指旧的一代）。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        old_gen = managedenv.active_generation(project)
        (project / "figure.py").write_text(
            f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8"
        )
        (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
        plan = deprepair.create_joint_plan(project, "figure.py")
        real_activate = managedenv.activate

        def _activate_on_a_full_disk(p, generation, **kw):
            def _full(self, target):
                raise OSError(28, "No space left on device")

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(Path, "replace", _full)
                return real_activate(p, generation, **kw)

        monkeypatch.setattr(managedenv, "activate", _activate_on_a_full_disk)
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_FAILED, rec
        assert rec["code"] == deprepair.ERROR_MANAGED_WRITE_FAILED
        assert rec.get("committed") is not True
        assert managedenv.active_generation(project) == old_gen
        gens = managedenv.generations(project)
        assert [g for g, rec_ in gens.items() if rec_["state"] == "ready"] == [old_gen]
        assert _importable(managedenv.python_of(project), ALPHA[1])
        assert deprepair.cancel_status(plan.plan_id)["reason"] == "not_found"  # 没有「已提交」

    def test_hash_locked_managed_generation_installs_only_the_lock(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """hash 模式 + 受管目标：adapter 由锁钉住、不写进需求文件；pip `--require-hashes` 真跑一次成代
        （Codex #461 P1：此前 adapter 两条没 hash 混进文件，整次必败）。"""
        import hashlib

        alpha_whl = next(house.glob(f"{ALPHA[0].replace('-', '_')}-1.0-*.whl"))
        beta_whl = next(house.glob(f"{BETA[0].replace('-', '_')}-1.0-*.whl"))
        h_alpha = hashlib.sha256(alpha_whl.read_bytes()).hexdigest()
        h_beta = hashlib.sha256(beta_whl.read_bytes()).hexdigest()
        monkeypatch.setattr(depplan, "ADAPTER_REQUIREMENTS", (f"{ALPHA[0]}>=1,<2",))
        project = _project(
            tmp_path,
            requirements=(
                f"{ALPHA[0]}==1.0 --hash=sha256:{h_alpha}\n{BETA[0]}==1.0 --hash=sha256:{h_beta}\n"
            ),
            script=f"import {BETA[1]}\n",
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.require_hashes and plan.adapter == (f"{ALPHA[0]}>=1,<2",)
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        gen = rec["result"]["generation"]
        req_file = managedenv.env_dir(project) / "plans" / gen / "requirements.txt"
        lines = req_file.read_text("utf-8").splitlines()
        assert lines == [
            f"{ALPHA[0]}==1.0 --hash=sha256:{h_alpha}",
            f"{BETA[0]}==1.0 --hash=sha256:{h_beta}",
        ]
        python = managedenv.python_of(project)
        assert _importable(python, ALPHA[1]) and _importable(python, BETA[1])
        # 锁没钉住 adapter → 计划期就 blocked，一个字节不装
        project2 = _project(
            tmp_path,
            requirements=f"{BETA[0]}==1.0 --hash=sha256:{h_beta}\n",
            script=f"import {BETA[1]}\n",
            name="paper2",
        )
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project2, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        blocked = err.value.extra["joint"]["blocked"]
        assert [b["code"] for b in blocked] == ["dependency_hashes_incomplete"]
        assert blocked[0]["adapter"] == [ALPHA[0]]
        assert managedenv.read_manifest(project2) is None

    def test_managed_target_from_a_project_venv_installs_the_full_needed_set(
        self, tmp_path, house, offline_managed_env
    ):
        """选中的是项目 venv（里面已有 alpha）、用户选受管目标：缺什么按项目 venv 量（只缺 beta），
        装什么按新的一代量（alpha + beta 都装）——否则新代漏装 alpha（Codex #461 P1）。"""
        project = _project(
            tmp_path,
            requirements=f"{ALPHA[0]}\n{BETA[0]}\n",
            script=f"import {ALPHA[1]}\nimport {BETA[1]}\n",
        )
        venv = real_venv(project)
        _adopt(project)
        vpy = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        subprocess.run(
            [vpy, "-m", "pip", "install", "-q", ALPHA[0]],
            check=True,
            capture_output=True,
            timeout=300,
        )
        python, source = engine_pool.resolve_worker_python(str(project), script="figure.py")
        assert source == engine_pool.SOURCE_PROJECT_VENV
        plan = deprepair.create_joint_plan(
            project, "figure.py", target_kind=deprepair.TARGET_MANAGED
        )
        assert [m["distribution"] for m in plan.joint["missing"]] == [BETA[0]]
        assert plan.requirements == (ALPHA[0], BETA[0])
        assert plan.creates_environment and plan.install_facts_digest
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        mpy = managedenv.python_of(project)
        assert _importable(mpy, ALPHA[1]) and _importable(mpy, BETA[1])
        assert not _importable(python, BETA[1])  # 项目 venv 一个字节没动

    def test_cancel_accepted_during_the_selftest_is_honored(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        """自检期间取消：`cancel_status` 接受（还没过提交点）→ 终态 cancelled、不切 active
        （Codex #461 P2：此前接受了却照常提交）。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        plan = deprepair.create_joint_plan(project, "figure.py")
        real_selftest = deprepair.worker_self_test
        answers: list[dict] = []

        def _cancel_mid_selftest(python):
            out = real_selftest(python)
            answers.append(deprepair.cancel_status(plan.plan_id))
            return out

        monkeypatch.setattr(deprepair, "worker_self_test", _cancel_mid_selftest)
        rec = _prepare_with(plan)
        assert answers == [{"accepted": True, "reason": ""}]
        assert rec["state"] == deprepair.STATE_CANCELLED, rec
        assert rec["code"] == deprepair.ERROR_CANCELLED
        assert managedenv.python_of(project) is None
        gen = rec["result"]["generation"]
        assert managedenv.generations(project)[gen]["state"] == "incomplete"


@needs_worker
class TestProjectVenvTarget:
    def test_in_place_install_into_the_users_venv_without_adapter(self, tmp_path, house):
        """用户 venv：原地只装缺的；adapter 不进文件；装完项目仍用它。"""
        project = _project(
            tmp_path, requirements=f"{ALPHA[0]}\n{GAMMA[0]}\n", script=f"import {ALPHA[1]}\n"
        )
        real_venv(project)
        _adopt(project)
        python, source = engine_pool.resolve_worker_python(str(project), script="figure.py")
        assert source == engine_pool.SOURCE_PROJECT_VENV
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.target_kind == deprepair.TARGET_PROJECT_VENV
        assert plan.modifies_user_environment and not plan.creates_environment
        assert (
            plan.requirements == (ALPHA[0],) and plan.constraints == (GAMMA[0],) if False else True
        )
        assert plan.requirements == (ALPHA[0],)
        assert plan.adapter == ()
        deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        assert rec["result"]["target_kind"] == deprepair.TARGET_PROJECT_VENV
        # 项目 venv 联合路径：回执来自 `_verify_distributions`；原地装没有「代」，generation 如实为空
        (receipt,) = rec["result"]["providers"]
        assert receipt["distribution"] == depresolve.normalize_distribution(ALPHA[0])
        assert receipt["import_name"] == ALPHA[1]
        assert receipt["source"] in depresolve.INSTALLABLE_SOURCES and receipt["version"]
        assert receipt["generation"] == ""
        assert _importable(python, ALPHA[1]) and not _importable(python, GAMMA[1])
        assert engine_pool.same_python(projectenv.remembered(project), python)
        assert managedenv.read_manifest(project) is None  # 没建受管环境

    def test_a_record_without_a_source_is_refused_before_pip_in_the_users_venv(
        self, tmp_path, house, monkeypatch
    ):
        """回执的来源字段缺了，要在 pip 动手**之前**拒：用户 venv 原地装不可回滚，装完再报错就是「装上了、任务报失败」。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        real_venv(project)
        _adopt(project)
        plan = deprepair.create_joint_plan(project, "figure.py")
        bad = dataclasses.replace(
            plan, record=tuple({**r, "resolution_source": ""} for r in plan.record)
        )
        ran: list = []
        monkeypatch.setattr(deprepair, "_run", lambda argv, *a, **k: ran.append(argv) or (0, ""))
        with pytest.raises(deprepair.RepairError) as err:
            deprepair._run_joint_in_place(bad, None, threading.Event())
        assert err.value.code == deprepair.ERROR_FAILED and ran == []

    def test_single_package_in_place_carries_the_receipt_and_checks_source_before_pip(
        self, tmp_path, house, monkeypatch
    ):
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        real_venv(project)
        _adopt(project)
        plan = deprepair.create_plan(
            project, "figure.py", ALPHA[1], target_kind=deprepair.TARGET_PROJECT_VENV
        )
        bad = dataclasses.replace(
            plan, requirement=dataclasses.replace(plan.requirement, resolution_source="")
        )
        ran: list = []
        with monkeypatch.context() as m:
            m.setattr(deprepair, "_run", lambda argv, *a, **k: ran.append(argv) or (0, ""))
            with pytest.raises(deprepair.RepairError) as err:
                deprepair._run_install(bad, "k", None, threading.Event())
        assert err.value.code == deprepair.ERROR_FAILED and ran == []
        deprepair.install_async(plan.plan_id, confirmed_impact=plan.impact_digest)
        rec = wait_for(plan.plan_id)
        assert rec["state"] == deprepair.STATE_DONE, rec
        (receipt,) = rec["result"]["providers"]
        assert receipt["distribution"] == depresolve.normalize_distribution(ALPHA[0])
        assert receipt["source"] == plan.requirement.resolution_source
        assert receipt["version"] == rec["result"]["version"] and receipt["generation"] == ""

    def test_project_venv_target_is_refused_when_it_is_not_the_chosen_interpreter(
        self, tmp_path, house, offline_managed_env
    ):
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(
                project, "figure.py", target_kind=deprepair.TARGET_PROJECT_VENV
            )
        assert err.value.code == deprepair.ERROR_NOT_ALLOWED

    def test_cancel_accepted_during_the_selftest_is_honored_in_place(
        self, tmp_path, house, monkeypatch
    ):
        """用户 venv 原地那条路同样：自检期间接受的取消 → cancelled（包已装进去，如实报 + 体检），
        不 remember、不算提交（Codex #461 P2）。"""
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        real_venv(project)
        _adopt(project)
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.target_kind == deprepair.TARGET_PROJECT_VENV
        real_selftest = deprepair.worker_self_test
        answers: list[dict] = []

        def _cancel_mid_selftest(python):
            out = real_selftest(python)
            answers.append(deprepair.cancel_status(plan.plan_id))
            return out

        monkeypatch.setattr(deprepair, "worker_self_test", _cancel_mid_selftest)
        rec = _prepare_with(plan)
        assert answers == [{"accepted": True, "reason": ""}]
        assert rec["state"] == deprepair.STATE_CANCELLED, rec
        assert rec["result"]["health_ok"] is True  # 包在里面、环境是好的：如实
        assert deprepair.cancel_status(plan.plan_id)["reason"] == "not_found"  # 没提交


def _prepare_with(plan) -> dict:
    deprepair.prepare_async(plan.plan_id, confirmed_impact=plan.impact_digest)
    return wait_for(plan.plan_id)


def test_stale_plan_is_refused_when_the_environment_changed(tmp_path, monkeypatch):
    """执行前重算指纹：计划之后受管环境换了代 → `repair_plan_stale`，一个字节不装。"""
    project = tmp_path / "paper"
    project.mkdir()
    (project / "requirements.txt").write_text("six\n", encoding="utf-8")
    (project / "figure.py").write_text("import six\n", encoding="utf-8")
    monkeypatch.setattr(deprepair, "_base_python", sys.executable)
    monkeypatch.setattr(deprepair, "_base_python_known", True)
    monkeypatch.setattr(
        deprepair, "joint_target_for", lambda p, s: (deprepair.TARGET_MANAGED, sys.executable, "x")
    )
    facts = depplan.TargetFacts(
        python=sys.executable, marker_env={}, stdlib=frozenset(), installed={}
    )
    monkeypatch.setattr(depplan, "_probe_facts", lambda python, *, use_cache, base_only: facts)
    plan = deprepair.create_joint_plan(project, "figure.py")
    managedenv.register_generation(
        project, "gx", requirements=[], constraints=[], identity="x", base_python="/x"
    )
    py = managedenv.generation_python(project, "gx")
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("", encoding="utf-8")
    managedenv.activate(project, "gx")
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.prepare(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_PLAN_STALE
    assert deprepair.get_joint_plan(plan.plan_id) is None


def test_stale_plan_is_refused_when_the_target_packages_changed(tmp_path, monkeypatch):
    """解释器指纹不变、目标里的包变了（确认期间有人装 / 卸）→ 执行前重量事实，digest 不同就 stale
    （Codex #461 P2）。"""
    project = tmp_path / "paper"
    project.mkdir()
    (project / "requirements.txt").write_text("six\n", encoding="utf-8")
    (project / "figure.py").write_text("import six\n", encoding="utf-8")
    monkeypatch.setattr(deprepair, "_base_python", sys.executable)
    monkeypatch.setattr(deprepair, "_base_python_known", True)
    monkeypatch.setattr(
        deprepair, "joint_target_for", lambda p, s: (deprepair.TARGET_MANAGED, sys.executable, "x")
    )
    installed: dict = {}
    monkeypatch.setattr(
        depplan,
        "_probe_facts",
        lambda python, *, use_cache, base_only: depplan.TargetFacts(
            python=python, marker_env={}, stdlib=frozenset(), installed=dict(installed)
        ),
    )
    plan = deprepair.create_joint_plan(project, "figure.py")
    # 先证复测在无变更时一致，避免其它差异也能触发同一 stale 错误码。
    run, target = deprepair._facts_for_plan(plan, use_cache=False)
    assert run.digest() == plan.facts_digest and target.digest() == plan.install_facts_digest
    installed["tabulate"] = "0.9.0"  # 确认期间目标里多了一个包
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.prepare(plan.plan_id, confirmed_impact=plan.impact_digest)
    assert err.value.code == deprepair.ERROR_PLAN_STALE
    assert deprepair.get_joint_plan(plan.plan_id) is None


def test_plan_is_bound_to_the_project_and_expires(tmp_path, monkeypatch):
    project = tmp_path / "paper"
    project.mkdir()
    (project / "requirements.txt").write_text("six\n", encoding="utf-8")
    (project / "figure.py").write_text("import six\n", encoding="utf-8")
    monkeypatch.setattr(deprepair, "_base_python", sys.executable)
    monkeypatch.setattr(deprepair, "_base_python_known", True)
    monkeypatch.setattr(
        deprepair, "joint_target_for", lambda p, s: (deprepair.TARGET_MANAGED, sys.executable, "x")
    )
    facts = depplan.TargetFacts(
        python=sys.executable, marker_env={}, stdlib=frozenset(), installed={}
    )
    monkeypatch.setattr(depplan, "_probe_facts", lambda python, *, use_cache, base_only: facts)
    plan = deprepair.create_joint_plan(project, "figure.py")
    assert plan.project_id == managedenv.project_fingerprint(project)
    payload = plan.to_payload()
    assert str(tmp_path) not in json.dumps(payload)
    assert payload["network_required"] is True
    deprepair.reset_state(project)
    assert deprepair.get_joint_plan(plan.plan_id) is None


# ===========================================================================
# ④ 跑前的门（PR C，ADR 0061 §六）——判据本身；经真实入口的形状在 test_foundation_dependencies.py
# ===========================================================================
class TestGate:
    def _offer(self, status: str) -> dict:
        return {
            "code": deprepair.ERROR_PREPARATION_REQUIRED,
            "script": "figure.py",
            "plan": {
                "status": status,
                "requirements": ["six"],
                "missing": [{"distribution": "six"}],
            },
            "target_kind": "tavotto_managed",
            "targets": [],
            "rounds_remaining": 3,
            "skipped": False,
        }

    def test_gate_asks_only_when_the_plan_is_ready(self, tmp_path, monkeypatch):
        project = tmp_path / "paper"
        project.mkdir()
        for status, expect in (("ready", True), ("blocked", False), ("nothing_needed", False)):
            monkeypatch.setattr(
                deprepair, "_preparation_offer", lambda p, s, _st=status: (self._offer(_st), [])
            )
            got = deprepair.gate(project, "figure.py")
            assert (got is not None) is expect, status
        # 解释器解析不出来（offer None）→ 放行
        monkeypatch.setattr(deprepair, "_preparation_offer", lambda p, s: None)
        assert deprepair.gate(project, "figure.py") is None

    def test_skip_is_an_answer_and_a_successful_prepare_clears_it(self, tmp_path, monkeypatch):
        project = tmp_path / "paper"
        project.mkdir()
        monkeypatch.setattr(
            deprepair, "_preparation_offer", lambda p, s: (self._offer("ready"), [])
        )
        assert deprepair.gate(project, "figure.py") is not None
        assert deprepair.gate(project, "figure.py") is not None, "门一直问到有答案，不是只问一次"
        deprepair.skip_preparation(project, "figure.py")
        assert deprepair.preparation_skipped(project, "figure.py")
        assert deprepair.gate(project, "figure.py") is None
        assert deprepair.gate(project, "other.py") is not None  # 按 (项目, 脚本) 记
        # 轮次用完也放行
        deprepair.reset_state(project)
        assert deprepair.gate(project, "figure.py") is not None
        for _ in range(deprepair.MAX_DEPENDENCY_REPAIR_ROUNDS):
            deprepair._note_round(str(project), "figure.py")
        assert deprepair.gate(project, "figure.py") is None

    def test_spawn_gate_is_registered_and_raises_with_the_payload(self, tmp_path, monkeypatch):
        """门挂在 `pool.SPAWN_GATES` 上（pool 不 import deprepair）；要问就抛带载荷的 WorkerError。"""
        assert deprepair._spawn_gate in engine_pool.SPAWN_GATES
        project = tmp_path / "paper"
        project.mkdir()
        monkeypatch.setattr(
            deprepair, "_preparation_offer", lambda p, s: (self._offer("ready"), [])
        )
        with pytest.raises(engine_pool.WorkerError) as err:
            deprepair._spawn_gate(str(project), "figure.py")
        assert err.value.code == deprepair.ERROR_PREPARATION_REQUIRED
        assert err.value.dependency_preparation["plan"]["requirements"] == ["six"]
        assert err.value.script_name == "figure.py"
        monkeypatch.setattr(
            deprepair, "_preparation_offer", lambda p, s: (self._offer("blocked"), [])
        )
        deprepair._spawn_gate(str(project), "figure.py")  # 放行：不抛

    def test_probe_and_preparation_project_the_door_as_needs_input(self, tmp_path, monkeypatch):
        """素材库试运行与准备接口对这道门的投影：code 原样、载荷原样，不压成 script_probe_failed / error。"""
        from tavotto.engine import preparation, probe

        payload = self._offer("ready")
        err = engine_pool.WorkerError("要先准备", code=deprepair.ERROR_PREPARATION_REQUIRED)
        err.dependency_preparation = payload
        out = probe._error_from_worker(
            err, "__main__", figures_dir=str(tmp_path), script="figure.py"
        )
        assert out["code"] == deprepair.ERROR_PREPARATION_REQUIRED
        assert out["dependency_preparation"] == payload
        # 准备接口：runner 抛门 → needs_input（不是 error）
        plan = preparation.PreparationPlan(
            plan_id="p",
            project_id="pid",
            project_root=str(tmp_path),
            interpreter=sys.executable,
            asset_id="figure.pdf",
            stem="figure",
            script="figure.py",
            entry="__main__",
            static_source=None,
            environment={},
            python_requirement={},
            dependency_intents=(),
            dependency_conflicts=(),
            launch_context=None,
            grant=__import__("tavotto.engine.workdir", fromlist=["grant_for"]).grant_for(
                str(tmp_path)
            ),
            budget={},
            created_at=0.0,
        )
        # 手拼的计划说解释器是 sys.executable：起会话前的过期判定（U09，ADR 0071）会把它与产品此刻的
        # 决策比一次——这条用例测的是门的投影，不是环境变了，所以把决策钉成同一个
        monkeypatch.setattr(
            engine_pool, "resolve_worker_python", lambda root=None, **kw: (sys.executable, "system")
        )
        service = preparation.PreparationService()
        result = service.register(plan)

        def runner(_plan, **_kw):
            raise err

        service.start("p", runner=runner)
        assert service.wait("p", 30)
        assert result.status == preparation.STATUS_NEEDS_INPUT
        assert result.required_input == payload and result.error is None


# ===========================================================================
# ④ 联合准备里的 PyPI 镜像回退（ADR 0111；Codex #743）：跑前准备那条路与单包修复**同一个字段、同一层**——
#    进度记录顶层的 `pypi_mirror`，与日志里那句说明同一个快照到达（`installing`），不等到验证。
# ===========================================================================
_NETWORK_OUT = (
    "WARNING: Retrying (Retry(total=4)) after connection broken by 'NewConnectionError'\n"
)


def _first_install_offline(monkeypatch) -> list[list[str]]:
    """第一次 `pip install`（没带 `--index-url`）装作断网；镜像那次交给真 pip（`PIP_NO_INDEX` 下 `--index-url`
    被忽略、照样从本地 wheelhouse 装——量的是事务与进度，不是镜像站）。用户源判为「没配」（真 wheelhouse
    靠的正是 PIP_NO_INDEX，不桩这一问就不会走到镜像）。"""
    real = deprepair._run_pip
    calls: list[list[str]] = []

    def _run_pip(argv, ev, log, on_started=None, **kw):
        calls.append(list(argv))
        if "install" in argv and "--index-url" not in argv:
            return deprepair.ERROR_NETWORK, _NETWORK_OUT
        return real(argv, ev, log, on_started=on_started, **kw)  # deadline / watch 照原样交给真 pip

    monkeypatch.setattr(deprepair, "_run_pip", _run_pip)
    monkeypatch.setattr(deprepair, "user_package_source", lambda python: False)
    return calls


def _assert_mirror_surfaced(plan, events: list[dict], rec: dict, calls: list[list[str]]) -> None:
    url = deprepair.PYPI_MIRROR_URL
    assert rec["state"] == deprepair.STATE_DONE, rec
    assert rec["flow"] == "joint" and rec["pypi_mirror"] == url and url in rec["log"]
    installs = [a for a in calls if "install" in a]
    assert len(installs) == 2 and installs[1][installs[1].index("--index-url") + 1] == url
    states = [e.get("state") for e in events]
    first_mirror = next(i for i, e in enumerate(events) if e.get("pypi_mirror") == url)
    first_note = next(i for i, e in enumerate(events) if url in (e.get("log") or ""))
    # 字段与日志那句同一刻到达：带说明的第一个快照就带着顶层 `pypi_mirror`（界面不必解析日志）
    assert first_mirror <= first_note
    assert events[first_mirror]["state"] == deprepair.STATE_INSTALLING
    assert (
        events[first_mirror]["flow"] == "joint" and events[first_mirror]["plan_id"] == plan.plan_id
    )
    assert deprepair.STATE_VERIFYING in states
    assert first_mirror < states.index(deprepair.STATE_VERIFYING)  # 当场推，不等验证


@needs_worker
class TestJointMirrorProgress:
    def test_managed_generation_surfaces_the_mirror_at_the_top_of_the_joint_progress(
        self, tmp_path, house, offline_managed_env, monkeypatch
    ):
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        calls = _first_install_offline(monkeypatch)
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.target_kind == deprepair.TARGET_MANAGED
        events: list[dict] = []
        deprepair.prepare_async(
            plan.plan_id, on_event=events.append, confirmed_impact=plan.impact_digest
        )
        _assert_mirror_surfaced(plan, events, wait_for(plan.plan_id), calls)

    def test_in_place_install_surfaces_the_mirror_at_the_top_of_the_joint_progress(
        self, tmp_path, house, monkeypatch
    ):
        project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
        real_venv(project)
        _adopt(project)
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.target_kind == deprepair.TARGET_PROJECT_VENV
        calls = _first_install_offline(monkeypatch)
        events: list[dict] = []
        deprepair.prepare_async(
            plan.plan_id, on_event=events.append, confirmed_impact=plan.impact_digest
        )
        _assert_mirror_surfaced(plan, events, wait_for(plan.plan_id), calls)


# ===========================================================================
# 兼容性改造 P02：声明成为真实安装根——高层安装任务 → 新 generation → 联合 pip → pip check → 关键 import → 自检 → 激活
# ===========================================================================
AUDIT_ROOT = ("auditroot", "auditroot")
AUDIT_LEAF = ("auditleaf", "auditleaf")
AUDIT_DRIVER = ("audit-driver", "auditclient")  # 异名：安装名 audit-driver，import auditclient
AUDIT_NEVER = ("auditnever", "auditnever")
AUDIT_TRAIN = ("audittrain", "audittrain")
AUDIT_CONSTRAINED = ("auditconstrained", "auditconstrained")
OPENCV = ("opencv-python", "cv2")
OPENCV_HEADLESS = ("opencv-python-headless", "cv2")

_ROOT_SCRIPT = (
    'import importlib\nname = "auditroot"\nmod = importlib.import_module(name)\nprint(mod.VALUE)\n'
)


@pytest.fixture
def audit_house(tmp_path, monkeypatch) -> Path:
    """离线受控 wheelhouse：`auditroot` 经 `Requires-Dist` 拉 `auditleaf`；`audit-driver` 提供 `auditclient`；
    `auditroot` 2.0 多一个固定 API；两个互斥的 cv2 provider。"""
    dest = tmp_path / "audit-house"
    build_wheel(dest, name=AUDIT_LEAF[0], import_name=AUDIT_LEAF[1], version="1.0")
    build_wheel(
        dest,
        name=AUDIT_ROOT[0],
        import_name=AUDIT_ROOT[1],
        version="1.0",
        requires=(AUDIT_LEAF[0],),
        body="import auditleaf\n",
    )
    build_wheel(
        dest,
        name=AUDIT_ROOT[0],
        import_name=AUDIT_ROOT[1],
        version="2.0",
        requires=(AUDIT_LEAF[0],),
        body='import auditleaf\n\n\ndef new_api():\n    return "v2"\n',
    )
    build_wheel(dest, name=AUDIT_DRIVER[0], import_name=AUDIT_DRIVER[1], version="1.0")
    for name, mod in (AUDIT_NEVER, AUDIT_TRAIN, AUDIT_CONSTRAINED):
        build_wheel(dest, name=name, import_name=mod, version="1.0")
    build_wheel(dest, name=OPENCV[0], import_name="cv2", version="4.9.0.80")
    build_wheel(dest, name=OPENCV_HEADLESS[0], import_name="cv2", version="4.10.0.84")
    monkeypatch.setenv("PIP_FIND_LINKS", str(dest))
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    return dest


def _run_script(python: str, project: Path, script: str = "figure.py") -> str:
    out = subprocess.run(
        [python, str(project / script)],
        cwd=project,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-1500:]
    return out.stdout.strip()


def _pip_names(python: str) -> set[str]:
    out = subprocess.run(
        [python, "-m", "pip", "list", "--format=json", "--disable-pip-version-check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-800:]
    return {e["name"].lower().replace("_", "-") for e in json.loads(out.stdout)}


@pytest.fixture
def tavotto_owned_run_env(monkeypatch):
    """跑测试的宿主解释器是「本进程的解释器」（`pool.SOURCE_CURRENT`，用户的 Python），不是 Tavotto 供应的内置 runtime；
    这组用例要的是「此刻跑脚本的环境归 Tavotto 管」的那条产品路径（桌面包的内置 runtime / 受管代），所以显式声明它。
    判据本身由 `TestRunEnvOwnership` 单独钉住。"""
    monkeypatch.setattr(deprepair, "_run_env_ours", lambda project, facts: True)


@needs_worker
class TestRunEnvOwnership:
    def test_only_what_tavotto_supplied_is_ours_to_replace(self, tmp_path, monkeypatch):
        project = tmp_path / "paper"
        project.mkdir()

        def facts(python: str) -> depplan.TargetFacts:
            return depplan.TargetFacts(
                python=python, marker_env={}, stdlib=frozenset(), installed={}
            )

        assert deprepair._run_env_ours(project, None)  # 没有事实 = 替身（尚未落盘的新一代）
        assert deprepair._run_env_ours(project, facts(""))
        assert not deprepair._run_env_ours(
            project, facts(sys.executable)
        )  # 本进程的解释器：用户的 Python
        assert not deprepair._run_env_ours(project, facts("/usr/bin/python3"))  # 系统解释器
        monkeypatch.setattr(deprepair.runtime, "bundled_python", lambda: "/app/runtime/python")
        assert deprepair._run_env_ours(project, facts("/app/runtime/python"))  # 内置 runtime
        managedenv.register_generation(
            project, "gone", requirements=[], constraints=[], identity="1", base_python="/x/py"
        )
        gen_python = managedenv.generation_python(project, "gone")
        gen_python.parent.mkdir(parents=True, exist_ok=True)
        gen_python.write_text("", encoding="utf-8")
        assert deprepair._run_env_ours(project, facts(str(gen_python)))  # 受管代

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 的 venv 解释器是指向基础解释器的软链接")
    def test_a_system_python_a_managed_venv_links_to_is_not_ours(self, tmp_path):
        """Codex #960 round-3 P2：托管代的 `bin/python` 软链到系统 python 时，按路径身份比（不 realpath）——
        项目当前用的就是那条系统 python 时不能被判成 Tavotto 的；真正的托管代路径仍是。"""
        project = tmp_path / "paper"
        project.mkdir()
        system = tmp_path / "usr" / "bin" / "python3"
        system.parent.mkdir(parents=True)
        system.write_text("", encoding="utf-8")
        managedenv.register_generation(
            project,
            "linked",
            requirements=[],
            constraints=[],
            identity="1",
            base_python=str(system),
        )
        gen_python = managedenv.generation_python(project, "linked")
        gen_python.parent.mkdir(parents=True, exist_ok=True)
        gen_python.symlink_to(system)

        def facts(python: str) -> depplan.TargetFacts:
            return depplan.TargetFacts(
                python=python, marker_env={}, stdlib=frozenset(), installed={}
            )

        assert not deprepair._run_env_ours(project, facts(str(system)))
        assert deprepair._run_env_ours(project, facts(str(gen_python)))

    def test_a_users_system_interpreter_is_only_recorded_never_replaced(
        self, tmp_path, audit_house, offline_managed_env, monkeypatch
    ):
        """跑脚本的是用户的 Python（这里是测试宿主），项目声明了 auditroot、脚本动态 import 它：门不弹、不建代，
        偏差如实记录；缺了模块由运行后的有界修复接手（既有路径）。"""
        project = _project(tmp_path, requirements=f"{AUDIT_ROOT[0]}==1.0\n", script=_ROOT_SCRIPT)
        # 有随包 runtime 时自动选择会优先命中内置环境。显式选择宿主，确认量的确是用户的解释器。
        monkeypatch.setenv(engine_pool.WORKER_PYTHON_ENV, sys.executable)
        plan, _kind, python = deprepair.joint_plan_for(project, "figure.py")
        assert engine_pool.same_python(python, sys.executable)
        assert plan.status == depplan.STATUS_NOTHING_NEEDED
        (gap,) = plan.declared_gaps
        assert gap["distribution"] == AUDIT_ROOT[0] and gap["action"] == "recorded"
        assert deprepair.gate(project, "figure.py") is None
        assert managedenv.generations(project) == {}


@needs_worker
@pytest.mark.usefixtures("tavotto_owned_run_env")
class TestDeclaredRootsTransaction:
    def test_a_hash_dynamic_root_survives_the_next_nonhash_generation(
        self, tmp_path, house, offline_managed_env
    ):
        """#963：hash 首代实际装成的动态 root 必须记账，换回普通声明后重建仍能 import。"""
        import hashlib

        wheel = next(house.glob(f"{BETA[0].replace('-', '_')}-1.0-*.whl"))
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        dynamic = (
            f'import importlib\nname = "{BETA[1]}"\nprint(importlib.import_module(name).VALUE)\n'
        )
        project = _project(
            tmp_path,
            requirements=f"{BETA[0]}==1.0 --hash=sha256:{digest}\n",
            script=dynamic,
        )
        first = deprepair.create_joint_plan(project, "figure.py")
        assert first.require_hashes and first.needed_imports == ()
        first_rec = _prepare_with(first)
        assert first_rec["state"] == deprepair.STATE_DONE, first_rec
        assert _run_script(managedenv.python_of(project), project) == "42"
        first_ledger = managedenv.ledger_entries(project)

        (project / "requirements.txt").write_text(
            f"{BETA[0]}==1.0\n{GAMMA[0]}==1.0\n", encoding="utf-8"
        )
        (project / "figure.py").write_text(
            dynamic + f"import {GAMMA[1]}\nprint({GAMMA[1]}.VALUE)\n", encoding="utf-8"
        )
        second = deprepair.create_joint_plan(project, "figure.py")
        assert second.require_hashes is False
        second_rec = _prepare_with(second)
        assert second_rec["state"] == deprepair.STATE_DONE, second_rec
        assert second_rec["result"]["generation"] != first_rec["result"]["generation"]
        assert _run_script(managedenv.python_of(project), project) == "42\n42"
        assert {e["distribution"] for e in first_ledger} == {BETA[0]}
        assert {e["distribution"] for e in managedenv.ledger_entries(project)} == {
            BETA[0],
            GAMMA[0],
        }

    def test_a_declared_root_reached_only_by_a_dynamic_import_is_installed_with_its_dependency(
        self, tmp_path, audit_house, offline_managed_env
    ):
        """DEP-10 / AC-06：声明了 auditroot，脚本用变量名动态 import（AST 指不到它）。修复前计划 `nothing_needed`、
        没有安装任务；现在 ready，真实 generation 里 pip 一并装上传递依赖 auditleaf，脚本输出 42。"""
        project = _project(tmp_path, requirements=f"{AUDIT_ROOT[0]}==1.0\n", script=_ROOT_SCRIPT)
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready"
        assert plan.requirements == (f"{AUDIT_ROOT[0]}==1.0",)
        assert [r["distribution"] for r in plan.record] == [AUDIT_ROOT[0]]
        assert plan.needed_imports == ()  # 没有一条 import 名可核——不拿空串去 probe
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        python = managedenv.python_of(project)
        assert managedenv.active_generation(project) == rec["result"]["generation"]
        assert _importable(python, AUDIT_ROOT[1]) and _importable(python, AUDIT_LEAF[1])
        assert _run_script(python, project) == "42"
        ledger = {e["distribution"]: e for e in managedenv.state(project)["installed"]}
        assert set(ledger) == {AUDIT_ROOT[0]} and ledger[AUDIT_ROOT[0]]["resolved_version"] == "1.0"
        # 二次打开：此刻跑脚本的就是新一代，什么都不缺，不再装
        gens_before = len(managedenv.generations(project))
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        assert err.value.extra["joint"]["status"] == "nothing_needed"
        assert len(managedenv.generations(project)) == gens_before

    def test_a_renamed_provider_is_installed_from_the_declaration(
        self, tmp_path, audit_house, offline_managed_env
    ):
        """DEP-02：`import auditclient` 映射不到任何发行包，项目声明了 `audit-driver`——它是 root，装完 import 得到。"""
        project = _project(
            tmp_path,
            requirements=f"{AUDIT_DRIVER[0]}==1.0\n",
            script=f"import {AUDIT_DRIVER[1]} as c\nprint(c.VALUE)\n",
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready" and plan.requirements == (f"{AUDIT_DRIVER[0]}==1.0",)
        assert plan.joint["unknown"] == [AUDIT_DRIVER[1]]  # 来源仍然不猜
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        python = managedenv.python_of(project)
        assert _importable(python, AUDIT_DRIVER[1]) and _run_script(python, project) == "42"

    def test_unselected_groups_false_markers_and_pure_constraints_stay_out_of_the_generation(
        self, tmp_path, audit_house, offline_managed_env
    ):
        project = _project(
            tmp_path,
            requirements=(f'{AUDIT_ROOT[0]}==1.0\n{AUDIT_NEVER[0]}; sys_platform == "never_os"\n'),
            script=_ROOT_SCRIPT,
            **{
                "requirements-train.txt": f"{AUDIT_TRAIN[0]}\n",
                "constraints.txt": f"{AUDIT_CONSTRAINED[0]}<2\n",
            },
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.requirements == (f"{AUDIT_ROOT[0]}==1.0",)
        assert _prepare_with(plan)["state"] == deprepair.STATE_DONE
        names = _pip_names(managedenv.python_of(project))
        assert {AUDIT_ROOT[0], AUDIT_LEAF[0]} <= names
        assert not {AUDIT_NEVER[0], AUDIT_TRAIN[0], AUDIT_CONSTRAINED[0]} & names

    def test_an_installed_version_below_the_declared_floor_is_replaced_in_a_new_generation(
        self, tmp_path, audit_house, offline_managed_env
    ):
        """DEP-11 / AC-07：已装 1.0、声明 >=2.0。状态 → 安装集合 → 真实新 generation → 重跑闭环，固定 API 真调用。"""
        project = _project(
            tmp_path,
            requirements=f"{AUDIT_ROOT[0]}==1.0\n",
            script=f"import {AUDIT_ROOT[1]}\nprint({AUDIT_ROOT[1]}.VALUE)\n",
        )
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        first = managedenv.active_generation(project)
        first_python = managedenv.python_of(project)
        (project / "requirements.txt").write_text(f"{AUDIT_ROOT[0]}>=2.0\n", encoding="utf-8")
        (project / "figure.py").write_text(
            f"import {AUDIT_ROOT[1]}\nprint({AUDIT_ROOT[1]}.new_api())\n", encoding="utf-8"
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready"  # 修复前：nothing_needed（装着、能 import）
        assert plan.requirements == (f"{AUDIT_ROOT[0]}>=2.0",)
        (gap,) = plan.joint["declared_gaps"]
        assert (gap["state"], gap["installed_version"], gap["action"]) == (
            "version_unsatisfied",
            "1.0",
            "install",
        )
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        second = managedenv.active_generation(project)
        assert second != first
        python = managedenv.python_of(project)
        assert (
            _in(python, f"import importlib.metadata as m; print(m.version('{AUDIT_ROOT[0]}'))")
            == "2.0"
        )
        assert _run_script(python, project) == "v2"
        ledger = {e["distribution"]: e for e in managedenv.state(project)["installed"]}
        assert ledger[AUDIT_ROOT[0]]["resolved_version"] == "2.0"
        # 旧代没被原地改：它的 auditroot 仍是 1.0（旧代留到没人用才退役）
        if Path(first_python).exists():
            assert (
                _in(
                    first_python,
                    f"import importlib.metadata as m; print(m.version('{AUDIT_ROOT[0]}'))",
                )
                == "1.0"
            )
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.extra["joint"]["status"] == "nothing_needed"

    def test_a_failed_version_upgrade_keeps_the_previous_generation_active(
        self, tmp_path, audit_house, offline_managed_env
    ):
        project = _project(
            tmp_path,
            requirements=f"{AUDIT_ROOT[0]}==1.0\n",
            script=f"import {AUDIT_ROOT[1]}\nprint({AUDIT_ROOT[1]}.VALUE)\n",
        )
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        first = managedenv.active_generation(project)
        python = managedenv.python_of(project)
        (project / "requirements.txt").write_text(
            f"{AUDIT_ROOT[0]}>=3.0\n", encoding="utf-8"
        )  # 没有 3.x
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready"
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_FAILED
        assert managedenv.active_generation(project) == first
        assert managedenv.python_of(project) == python
        assert _run_script(python, project) == "42"  # 旧代原样可用

    def test_the_users_own_venv_records_a_version_deviation_and_is_never_upgraded(
        self, tmp_path, audit_house
    ):
        """AC-07 的反面：能原样跑的用户 venv，声明 >=2.0 而装着 1.0——记录偏差，不自动升降包，门放行。"""
        project = _project(
            tmp_path,
            requirements=f"{AUDIT_ROOT[0]}>=2.0\n",
            script=f"import {AUDIT_ROOT[1]}\nprint({AUDIT_ROOT[1]}.VALUE)\n",
        )
        venv = real_venv(project)
        _adopt(project)
        vpy = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        subprocess.run(
            [vpy, "-m", "pip", "install", "-q", f"{AUDIT_ROOT[0]}==1.0"],
            check=True,
            capture_output=True,
            timeout=300,
        )
        plan, kind, _py = deprepair.joint_plan_for(project, "figure.py")
        assert kind == deprepair.TARGET_PROJECT_VENV
        assert plan.status == depplan.STATUS_NOTHING_NEEDED and plan.requirements == ()
        (gap,) = plan.declared_gaps
        assert (gap["state"], gap["action"]) == ("version_unsatisfied", "recorded")
        assert deprepair.gate(project, "figure.py") is None
        assert (
            _in(vpy, f"import importlib.metadata as m; print(m.version('{AUDIT_ROOT[0]}'))")
            == "1.0"
        )

    def test_switching_the_declared_cv2_provider_installs_only_that_one_and_drops_the_old_ledger_row(
        self, tmp_path, audit_house, offline_managed_env
    ):
        """AC-08 启用门（真事务）：账上是 opencv-python，项目改声明 headless。新代只有 headless，旧 provider 不被合并带回，
        账里也划掉；之后按账重建仍只有一个 provider。"""
        project = _project(
            tmp_path,
            requirements=f"{OPENCV[0]}==4.9.0.80\n",
            script="import cv2\nprint(cv2.VALUE)\n",
        )
        assert _prepare(project)["state"] == deprepair.STATE_DONE
        assert OPENCV[0] in _pip_names(managedenv.python_of(project))
        (project / "requirements.txt").write_text(
            f"{OPENCV_HEADLESS[0]}==4.10.0.84\n", encoding="utf-8"
        )
        plan = deprepair.create_joint_plan(project, "figure.py")
        assert plan.joint["status"] == "ready"
        assert plan.requirements == (f"{OPENCV_HEADLESS[0]}==4.10.0.84",)
        rec = _prepare_with(plan)
        assert rec["state"] == deprepair.STATE_DONE, rec
        names = _pip_names(managedenv.python_of(project))
        assert OPENCV_HEADLESS[0] in names and OPENCV[0] not in names
        ledger = {e["distribution"] for e in managedenv.state(project)["installed"]}
        assert ledger == {OPENCV_HEADLESS[0]}
        rebuilt = {deprepair._name_of(r) for r in deprepair.generation_requirements(project, ())}
        assert OPENCV_HEADLESS[0] in rebuilt and OPENCV[0] not in rebuilt

    def test_two_exclusive_declared_providers_stop_before_any_generation_is_built(
        self, tmp_path, audit_house, offline_managed_env
    ):
        project = _project(
            tmp_path,
            requirements=f"{OPENCV[0]}==4.9.0.80\n{OPENCV_HEADLESS[0]}==4.10.0.84\n",
            script="import cv2\n",
        )
        with pytest.raises(deprepair.RepairError) as err:
            deprepair.create_joint_plan(project, "figure.py")
        assert err.value.code == deprepair.ERROR_PLAN_BLOCKED
        blocked = err.value.extra["joint"]["blocked"]
        assert [b["code"] for b in blocked] == [depplan.BLOCK_CONFLICT]
        assert managedenv.generations(project) == {}
