"""`install_packages(allow_source_build=…)`（ADR 0221 修订 §九-1，第 9 期）：没有 wheel 的包，经一次卡片同意在受管环境里源码构建。

判据的主语：**pip 的 argv**（唯一出处 `deprepair.pip_install_argv`，逐字节钉）、**注入的假执行器看到的调用**与**卡片**。
一律不碰真实网络、不编 C 扩展：安装器 / dry-run 都是桩；唯一一处真装是本地假 sdist（纯 Python、自带构建后端、
`PIP_NO_INDEX` + `PIP_FIND_LINKS` 指到临时目录）证明链路通，并反证「只有点名的包能走源码」。
"""

from __future__ import annotations

import os
import subprocess
import tarfile
import textwrap
import threading
import venv
from contextlib import nullcontext

import pytest

from tavotto.engine import deprepair, managedenv, packagecheck as pc, pool, sourcebuild
from tavotto.engine.fixtools import AuditLog, executors
from tests import test_fixtools_change as _tc
from tests.test_fixtools import call

box = _tc.box  # 同一个假主目录 / 数据目录夹具
FakeEnv, audit_lines, change_ctx = _tc.FakeEnv, _tc.audit_lines, _tc.change_ctx

NO_WHEEL_OUT = (
    "ERROR: Could not find a version that satisfies the requirement foo==1.0 (from versions: 1.0)\n"
    "ERROR: No matching distribution found for foo==1.0\n"
)


def dry_no_wheel(python, req, cancel):
    return {
        "code": deprepair.ERROR_REQUIRES_BUILD,
        "out": NO_WHEEL_OUT,
        "source": "pypi",
        "index_url": None,
    }


class SrcEnv(FakeEnv):
    """记录 `source_build` 关键字的假安装器（默认路径的两参调用也能接）。"""

    def __init__(self, **pkgs):
        super().__init__(**pkgs)
        self.source_calls: list[list[str] | None] = []

    def installer(self, python, reqs, *, source_build=None):
        self.source_calls.append(source_build)
        return super().installer(python, reqs)


def managed_ctx(box, monkeypatch, *, dry=dry_no_wheel, ask="yes", env=None):
    env = env or SrcEnv()
    ctx = change_ctx(box, env, ask=ask)
    ctx.package_check = pc.PackageCheckHooks(dry_run=dry)
    py = ctx.environments["e"]
    monkeypatch.setattr(managedenv, "is_managed_python", lambda project, python: python == py)
    return ctx


ARGS = {"env": "e", "packages": ["foo==1.0"], "allow_source_build": ["foo"]}


# --------------------------------------------------------------------------- 放行条件
def test_no_wheel_asks_a_dedicated_card_and_then_builds_only_the_named_package(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch)
    r = call(ctx, "install_packages", {**ARGS, "packages": ["seaborn", "foo==1.0"]}, AuditLog())
    assert not r.is_error, r.content
    (card,) = ctx.asker.cards
    assert card["kind"] == "approve" and card["tool"] == "install_packages"
    assert card["source_build"] is True and card["packages"] == ["foo==1.0"]
    assert "built on your computer" in card["summary"] and "may fail" in card["summary"]
    assert ctx.fake_env.source_calls == [["foo"]]  # 只点名的那个
    assert ctx.fake_env.installs == [["seaborn", "foo==1.0"]]
    assert audit_lines(box)[-1]["approved_by"] == "user"


def test_a_package_with_a_wheel_is_refused_without_a_card(box, monkeypatch):
    ctx = managed_ctx(
        box, monkeypatch, dry=lambda p, r, c: {"code": "", "out": "{}", "source": "pypi"}
    )
    r = call(ctx, "install_packages", ARGS)
    assert r.is_error and r.code == sourcebuild.CODE_NOT_NEEDED
    assert ctx.asker.cards == [] and ctx.fake_env.installs == []


@pytest.mark.parametrize(
    "dry",
    [
        # 索引上没有这个名字
        {
            "code": deprepair.ERROR_NOT_FOUND,
            "out": "No matching distribution found for foo\n(from versions: none)",
        },
        # 网络不通
        {"code": deprepair.ERROR_NETWORK, "out": ""},
        # 是依赖没 wheel，不是点名的那个包
        {
            "code": deprepair.ERROR_REQUIRES_BUILD,
            "out": "ERROR: No matching distribution found for bar>=2\n",
        },
        # 认不出点名的是谁
        {"code": deprepair.ERROR_REQUIRES_BUILD, "out": "something odd"},
        None,
    ],
)
def test_when_it_cannot_be_confirmed_nothing_is_asked_or_built(box, monkeypatch, dry):
    ctx = managed_ctx(box, monkeypatch, dry=lambda p, r, c: dry)
    r = call(ctx, "install_packages", ARGS)
    assert r.is_error and r.code == sourcebuild.CODE_UNAVAILABLE
    assert ctx.asker.cards == [] and ctx.fake_env.installs == []


def test_a_raising_dry_run_does_not_unlock_a_source_build(box, monkeypatch):
    def boom(p, r, c):
        raise OSError("x")

    ctx = managed_ctx(box, monkeypatch, dry=boom)
    r = call(ctx, "install_packages", ARGS)
    assert r.code == sourcebuild.CODE_UNAVAILABLE and ctx.fake_env.installs == []


def test_declining_the_card_installs_nothing_and_takes_no_snapshot(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch, ask="no")
    r = call(ctx, "install_packages", ARGS)
    assert r.is_error and r.code == "needs_approval"
    assert ctx.fake_env.installs == [] and "snapshot" not in ctx.call_meta


def test_no_ui_means_no_consent(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch, ask=None)
    r = call(ctx, "install_packages", ARGS)
    assert r.code == "needs_approval" and ctx.fake_env.installs == []


def test_it_asks_every_time_and_session_consent_does_not_carry_over(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch)
    ctx.approved_installs[("foo", "==1.0")] = 1  # propose_fix 已确认过这个名字：不能顶替编译卡
    ctx.package_check_approved = True
    assert not call(ctx, "install_packages", ARGS).is_error
    assert not call(ctx, "install_packages", ARGS).is_error
    assert len(ctx.asker.cards) == 2 and all(c["source_build"] for c in ctx.asker.cards)


def test_a_named_package_outside_the_common_list_gets_only_the_build_card(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch)
    r = call(ctx, "install_packages", {**ARGS, "packages": ["zzz-rare-one", "foo==1.0"]})
    assert not r.is_error
    assert len(ctx.asker.cards) == 2
    plain, build = ctx.asker.cards
    assert plain["outside_list"] == ["zzz-rare-one"] and not plain.get("source_build")
    assert build["source_build"] is True and build["packages"] == ["foo==1.0"]


# --------------------------------------------------------------------------- 环境
def test_only_tavottos_managed_environment_may_build_from_source(box):
    # 不打桩：假 python 路径不是任何项目的受管环境（用户显式选过的 venv / Conda 同形）
    ctx = change_ctx(box, SrcEnv())
    ctx.package_check = pc.PackageCheckHooks(dry_run=dry_no_wheel)
    r = call(ctx, "install_packages", ARGS)
    assert r.is_error and r.code == sourcebuild.CODE_ENV_NOT_ALLOWED
    assert ctx.asker.cards == [] and ctx.fake_env.installs == []


def test_builtin_runtime_and_system_python_stay_refused_first(box, monkeypatch):
    from tavotto.engine import convertdeps

    ctx = managed_ctx(box, monkeypatch)
    py = ctx.environments["e"]
    monkeypatch.setattr(convertdeps, "_is_os_python", lambda python: python == py)
    r = call(ctx, "install_packages", ARGS)
    assert r.code == "env_not_installable" and ctx.fake_env.installs == []


# --------------------------------------------------------------------------- 参数形状
@pytest.mark.parametrize(
    "bad",
    [
        "foo",  # 不是列表
        [],
        ["foo", "bar", "baz", "qux"],  # 超过上限
        ["foo==1.0"],  # 带版本
        ["bar"],  # 不在 packages 里
        [3],
        ["-r evil.txt"],
    ],
)
def test_bad_allow_source_build_shapes_are_bad_arguments(box, monkeypatch, bad):
    ctx = managed_ctx(box, monkeypatch)
    r = call(ctx, "install_packages", {**ARGS, "allow_source_build": bad})
    assert r.is_error and r.code in ("bad_arguments",), r.content
    assert ctx.asker.cards == [] and ctx.fake_env.installs == []


def test_without_the_parameter_the_default_path_is_untouched(box):
    ctx = change_ctx(box, FakeEnv())
    r = call(ctx, "install_packages", {"env": "e", "packages": ["seaborn"]})
    assert not r.is_error and ctx.fake_env.installs == [["seaborn"]] and ctx.asker.cards == []


# --------------------------------------------------------------------------- argv
BASE = [
    "/py",
    "-m",
    "pip",
    "install",
    "--disable-pip-version-check",
    "--no-input",
    "--only-binary=:all:",
]


def test_default_argv_is_byte_for_byte_unchanged():
    assert deprepair.pip_install_argv("/py", "foo==1.0") == [*BASE, "foo==1.0"]
    assert deprepair.pip_install_argv("/py", "foo", source_build=None) == [*BASE, "foo"]
    assert deprepair.pip_install_argv("/py", "foo", source_build=()) == [*BASE, "foo"]
    assert deprepair.pip_install_argv("/py", "foo", upgrade=True, index_url="https://i/s") == [
        *BASE,
        "--index-url",
        "https://i/s",
        "--upgrade",
        "foo",
    ]


def test_source_build_argv_adds_no_binary_only_for_the_named_package_after_only_binary():
    argv = deprepair.pip_install_argv("/py", "Foo_Bar==1.0", source_build=["Foo_Bar", "baz"])
    assert argv == [*BASE, "--no-binary", "foo-bar", "--no-binary", "baz", "Foo_Bar==1.0"]
    assert argv.index("--only-binary=:all:") < argv.index("--no-binary")
    assert "--no-binary=:all:" not in argv and ":none:" not in argv


def test_source_build_names_are_rebuilt_from_the_constant_alphabet():
    with pytest.raises(deprepair.RepairError):
        deprepair.pip_install_argv("/py", "foo", source_build=["foo --index-url x"])


PARSE = """\
import json, sys
from pip._internal.commands import create_command
opts, _ = create_command("install").parse_args(sys.argv[1:])
fc = opts.format_control
print(json.dumps({n: sorted(fc.get_allowed_formats(n)) for n in ("foo", "bar", "setuptools")}))
"""


def _allowed(target_python, argv):
    """让**真 pip**（目标 venv 里的）自己解析这条 argv，回每个名字被允许的分发形式。"""
    import json

    r = subprocess.run(
        [target_python, "-c", PARSE, *argv[4:]], capture_output=True, text=True, check=True
    )
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_pips_own_option_parser_gives_sdist_only_to_the_named_package(target_python):
    got = _allowed(target_python, deprepair.pip_install_argv("/py", "foo", source_build=["foo"]))
    assert got == {
        "foo": ["source"],
        "bar": ["binary"],
        "setuptools": ["binary"],
    }  # 依赖与构建依赖仍只许 wheel
    default = _allowed(target_python, deprepair.pip_install_argv("/py", "foo"))
    assert default == {"foo": ["binary"], "bar": ["binary"], "setuptools": ["binary"]}


def test_the_order_matters_which_is_why_only_binary_comes_first(target_python):
    # 反序（`--no-binary foo` 在 `--only-binary=:all:` 之前）会被 pip 清空：钉住「为什么顺序不能改」
    argv = ["/py", "-m", "pip", "install", "--no-binary", "foo", "--only-binary=:all:", "foo"]
    assert _allowed(target_python, argv)["foo"] == ["binary"]


def test_pip_install_passes_source_build_and_the_longer_budget(monkeypatch):
    seen = {}

    def fake(build_argv, python, cancel, on_log, **kw):
        seen["argv"] = build_argv(None)
        seen.update(kw)
        return "", ""

    monkeypatch.setattr(deprepair, "_run_pip_install", fake)
    deprepair._pip_install("/py", "foo==1.0", threading.Event(), None, source_build=["foo"])
    assert "--no-binary" in seen["argv"] and seen["building"] is True
    assert seen["budget_s"] == deprepair.SOURCE_BUILD_TIMEOUT_S == 1200
    seen.clear()
    deprepair._pip_install("/py", "foo==1.0", threading.Event(), None)
    assert "--no-binary" not in seen["argv"] and seen["building"] is False
    assert seen["budget_s"] is None  # 默认预算（INSTALL_TIMEOUT_S）不变


# --------------------------------------------------------------------------- _PipWatch 编译阶段
def test_pipwatch_does_not_call_a_quiet_compile_stalled():
    w = deprepair._PipWatch(0.0, 1000.0, building=True)
    w.feed("Collecting foo==1.0\n", 0.0)
    w.feed("  Downloading foo-1.0.tar.gz (2.0 MB)\n", 1.0)
    w.feed("  Preparing metadata (pyproject.toml) ... done\n", 5.0)
    w.feed("Building wheels for collected packages: foo\n", 6.0)
    w.feed("  Building wheel for foo (pyproject.toml) ... \n", 7.0)
    assert w.verdict(7.0 + 1100.0) == ""  # 编译十几分钟没一行：不判卡住、也不判第一次预算
    plain = deprepair._PipWatch(0.0, 1e9)  # 对照：没放宽时同样的沉默 90 s 就判卡住
    for t, line in (
        (0.0, "Collecting foo\n"),
        (1.0, "  Building wheel for foo (pyproject.toml) ... \n"),
    ):
        plain.feed(line, t)
    assert plain.verdict(1.0 + 95.0) == deprepair.PIP_STALLED


def test_pipwatch_still_judges_the_download_before_the_build_starts():
    w = deprepair._PipWatch(0.0, 1e9, building=True)
    w.feed("Collecting foo\n", 0.0)
    assert w.verdict(95.0) == deprepair.PIP_STALLED  # 编译还没开始：联网阶段照旧判
    w2 = deprepair._PipWatch(0.0, 50.0, building=True)
    w2.feed("Collecting foo\n", 0.0)
    assert w2.verdict(51.0) == deprepair.PIP_FIRST_BUDGET


def test_pipwatch_resumes_judging_after_the_build_phase_ends():
    w = deprepair._PipWatch(0.0, 1e9, building=True)
    w.feed("  Building wheel for foo (pyproject.toml) ... \n", 1.0)
    w.feed("Collecting bar\n", 10.0)  # 又回到联网
    assert w.verdict(10.0 + 95.0) == deprepair.PIP_STALLED


# --------------------------------------------------------------------------- 失败分类
@pytest.mark.parametrize(
    "out,component",
    [
        (
            "error: Microsoft Visual C++ 14.0 or greater is required. Get it with ...",
            "msvc_build_tools",
        ),
        ("error: command 'cl.exe' failed: No such file or directory", "msvc_build_tools"),
        (
            "xcrun: error: invalid active developer path (/Library/Developer/CommandLineTools)",
            "xcode_clt",
        ),
        (
            "xcode-select: error: no developer tools were found at '/Applications/Xcode.app'",
            "xcode_clt",
        ),
        ("error: command 'gcc' failed: No such file or directory", "c_compiler"),
        ("unable to execute 'gcc': No such file or directory", "c_compiler"),
        ("fatal error: Python.h: No such file or directory", "python_headers"),
    ],
)
def test_missing_compiler_shapes_become_the_closed_no_compiler_code(out, component):
    pip_out = "ERROR: Failed building wheel for foo\n" + out
    assert sourcebuild.classify_build_failure(deprepair.ERROR_FAILED, pip_out) == (
        sourcebuild.CODE_NO_COMPILER,
        component,
    )
    assert component in sourcebuild.COMPONENTS


def test_other_build_outcomes_map_to_the_closed_codes():
    cf = sourcebuild.classify_build_failure
    assert cf(deprepair.ERROR_FAILED, "error: legacy-install-failure\nboom") == (
        sourcebuild.CODE_FAILED,
        "",
    )
    assert cf(deprepair.ERROR_TIMEOUT, "") == (sourcebuild.CODE_TIMEOUT, "")
    assert cf(deprepair.ERROR_CANCELLED, "") == ("", "")
    assert cf(deprepair.ERROR_NETWORK, "Retrying ...") == ("", "")  # 联网类沿用原码
    assert cf(deprepair.ERROR_TIMEOUT, "unable to execute 'gcc'")[0] == sourcebuild.CODE_TIMEOUT


def test_default_installer_reports_the_build_failure_with_a_component_hint(monkeypatch):
    calls = []

    def pip(python, req, cancel, on_log, **kw):
        calls.append((req, kw))
        if req == "foo==1.0":
            return (
                deprepair.ERROR_FAILED,
                "ERROR: Failed building wheel for foo\nerror: Microsoft Visual C++ 14.0 or greater is required.",
            )
        return "", ""

    monkeypatch.setattr(pool, "mutating_environment", lambda *a: nullcontext())
    monkeypatch.setattr(deprepair, "_pip_install", pip)
    out = executors._default_installer("/x/py", ["bar", "foo==1.0"], None, ["foo"])
    assert out["ok"] is False and out["code"] == "source_build_no_compiler"
    assert out["needs_system_component"] == "msvc_build_tools" and out["done"] == ["bar"]
    assert calls[0] == ("bar", {})  # 没点名的依赖：原来的调用形状，没有任何 source_build
    assert calls[1] == ("foo==1.0", {"source_build": ["foo"]})


def test_tool_result_names_the_component_and_the_closed_hint(box, monkeypatch):
    env = SrcEnv()
    ctx = managed_ctx(box, monkeypatch, env=env)
    ctx.installer = lambda python, reqs, *, source_build=None: {
        "ok": False,
        "code": "source_build_no_compiler",
        "done": [],
        "needs_system_component": "xcode_clt",
    }
    r = call(ctx, "install_packages", ARGS)
    assert r.is_error and r.code == "source_build_no_compiler"
    assert "needs_system_component: xcode_clt" in r.content
    assert (
        "cannot install system tools" in r.content
        or "Tavotto cannot install system tools" in r.content
    )


def test_an_unknown_component_value_is_never_echoed(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch)
    ctx.installer = lambda python, reqs, *, source_build=None: {
        "ok": False,
        "code": "source_build_no_compiler",
        "done": [],
        "needs_system_component": "rm -rf /",
    }
    r = call(ctx, "install_packages", ARGS)
    assert "needs_system_component:" not in r.content and "rm -rf" not in r.content


def test_a_timeout_during_the_build_has_its_own_code_and_hint(box, monkeypatch):
    ctx = managed_ctx(box, monkeypatch)
    ctx.installer = lambda python, reqs, *, source_build=None: {
        "ok": False,
        "code": "source_build_timeout",
        "done": [],
    }
    r = call(ctx, "install_packages", ARGS)
    assert r.code == "source_build_timeout" and "too long" in r.content


# --------------------------------------------------------------------------- 真装一次纯 Python 假 sdist
BACKEND = textwrap.dedent(
    """
    import base64, hashlib, os, zipfile

    def _meta(name, version, requires):
        lines = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
        lines += [f"Requires-Dist: {r}" for r in requires]
        return "\\n".join(lines) + "\\n"

    def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
        import tomllib
        with open("pyproject.toml", "rb") as f:
            proj = tomllib.load(f)["project"]
        name, version = proj["name"], proj["version"]
        mod = name.replace("-", "_")
        dist = f"{mod}-{version}"
        fn = f"{dist}-py3-none-any.whl"
        files = {
            f"{mod}.py": f"VALUE = {name!r}\\n".encode(),
            f"{dist}.dist-info/METADATA": _meta(name, version, proj.get("dependencies", [])).encode(),
            f"{dist}.dist-info/WHEEL": b"Wheel-Version: 1.0\\nGenerator: t\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n",
        }
        rec = []
        with zipfile.ZipFile(os.path.join(wheel_directory, fn), "w") as z:
            for p, data in files.items():
                z.writestr(p, data)
                h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                rec.append(f"{p},sha256={h},{len(data)}")
            rec.append(f"{dist}.dist-info/RECORD,,")
            z.writestr(f"{dist}.dist-info/RECORD", "\\n".join(rec) + "\\n")
        return fn
    """
)


def make_sdist(root, name, version="1.0", deps=()):
    src = root / "src" / f"{name}-{version}"
    src.mkdir(parents=True)
    (src / "_backend.py").write_text(BACKEND, "utf-8")
    dep_toml = ", ".join(f'"{d}"' for d in deps)
    (src / "pyproject.toml").write_text(
        textwrap.dedent(
            f"""
            [build-system]
            requires = []
            build-backend = "_backend"
            backend-path = ["."]

            [project]
            name = "{name}"
            version = "{version}"
            dependencies = [{dep_toml}]
            """
        ),
        "utf-8",
    )
    links = root / "links"
    links.mkdir(exist_ok=True)
    with tarfile.open(links / f"{name}-{version}.tar.gz", "w:gz") as t:
        t.add(src, arcname=f"{name}-{version}")


@pytest.fixture(scope="module")
def target_python(tmp_path_factory):
    d = tmp_path_factory.mktemp("srcvenv")
    venv.create(d, with_pip=True)
    return str(
        d
        / ("Scripts" if os.name == "nt" else "bin")
        / ("python.exe" if os.name == "nt" else "python")
    )


def _imports(python, mod):
    r = subprocess.run(
        [python, "-c", f"import {mod}; print({mod}.VALUE)"], capture_output=True, text=True
    )
    return r.returncode == 0


def test_a_local_pure_python_sdist_really_installs_only_for_named_packages(
    tmp_path, monkeypatch, box, target_python
):
    root = tmp_path / "idx"
    make_sdist(root, "tvsrcinner")
    make_sdist(root, "tvsrcouter", deps=("tvsrcinner",))
    monkeypatch.setenv("PIP_NO_INDEX", "1")  # 自配源 = 不换镜像、不测速；离线
    monkeypatch.setenv("PIP_FIND_LINKS", str(root / "links"))
    cancel = threading.Event()

    # 默认 argv（只装 wheel）：本地只有 sdist，装不上——反证「默认只装 wheel」
    code, _ = deprepair._pip_install(target_python, "tvsrcinner", cancel, None)
    assert code and not _imports(target_python, "tvsrcinner")

    # 点名放行：装得上，链路通
    code, out = deprepair._pip_install(
        target_python, "tvsrcinner", cancel, None, source_build=["tvsrcinner"]
    )
    assert code == "", out
    assert _imports(target_python, "tvsrcinner")

    # 反证「只有点名的包能走源码」：外层点名、它的依赖没点名（环境里换成没有 inner 的新环境不现实，
    # 这里用 --ignore-installed 不可得，所以先卸掉 inner 再装 outer）
    assert deprepair._pip_uninstall(target_python, "tvsrcinner", cancel, None)[0] == ""
    code, out = deprepair._pip_install(
        target_python, "tvsrcouter", cancel, None, source_build=["tvsrcouter"]
    )
    assert code != "" and not _imports(target_python, "tvsrcinner"), (
        out
    )  # 依赖没点名 → 仍不许走 sdist
    assert not _imports(target_python, "tvsrcouter")  # 事务整体失败，外层也没装
    code, out = deprepair._pip_install(
        target_python, "tvsrcouter", cancel, None, source_build=["tvsrcouter", "tvsrcinner"]
    )
    assert code == "", out
    assert _imports(target_python, "tvsrcouter") and _imports(target_python, "tvsrcinner")
