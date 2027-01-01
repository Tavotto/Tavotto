"""内置 runtime 的**构建侧**看护：锁文件、布局、清单、签名前的判据、打包卫生。

真去下载 25 MiB 的 CPython 再装 300 MiB 科学栈只能在 CI 上做（而且只有能
执行目标架构的机器才验得了），这里盯的是不需要网络也能出错的那些地方——
而它们恰好是最容易出错的：锁文件被人改成范围版本、`._pth` 漏了 site-packages、
Windows 的 runtime 被打进 .app、runtime 混进了 wheel。

schema 2（2026-08-18）起锁文件按**目标**分层（windows-amd64 / macos-arm64 /
macos-x86_64）。分层的意义只有一条：一个平台的 wheel 绝不能被另一个平台复用。
下面每条针对单个目标的用例都对**所有目标**跑一遍，免得新增目标时漏掉看护。
"""

import ast
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from textwrap import dedent

try:
    import tomllib
except ModuleNotFoundError:  # tomllib 是 3.11 才进标准库的；3.10 上只跳过用到它的那一条
    tomllib = None

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import build_worker_runtime as brt  # noqa: E402

LOCK_PATH = REPO / "packaging" / "runtime-lock.json"
#: README / 文档里承诺的科学栈。删一个都要先改文档。
PROMISED = ("numpy", "matplotlib", "pandas", "scipy", "seaborn", "pillow")


@pytest.fixture
def lock():
    return json.loads(LOCK_PATH.read_text(encoding="utf-8"))


def _targets():
    """参数化用：仓库里锁文件的全部目标名。"""
    data = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    return sorted(data["targets"])


ALL_TARGETS = _targets()


# ---------------- 锁文件（整体）-----------------------------------------------
def test_shipped_lock_file_is_valid(lock):
    """仓库里这份锁文件本身必须是合法的——它是所有用户拿到的渲染环境。"""
    brt.validate_lock(lock)


def test_lock_declares_the_targets_we_actually_ship(lock):
    """两个桌面平台都得有目标，而且都得是 shipped。

    macOS 的 arm64 是 v0.8.0 起的新增项；哪天它被误标成 shipped=false，
    发行链会安静地退回「用户自己的 Python」，而这条用例会先炸。
    """
    shipped = {n for n, t in lock["targets"].items() if t.get("shipped")}
    assert "windows-amd64" in shipped
    assert "macos-arm64" in shipped


def test_every_shipped_macos_target_has_a_native_desktop_leg(lock):
    """shipped=true 的 macOS 目标，发行链里必须有一条**该架构的**原生构建腿（ADR 0076）。

    判据的主语：desktop-tauri.yml build 矩阵里 `arch:` 的取值集合（macOS 腿），
    与锁文件里 shipped 的 macOS 目标的 arch 集合**相等**。
    shipped 而没有那条腿 = 锁文件说在发、实际没人构建也没人冒烟（从前的 Intel 就是
    反过来的那一半：锁着没发）；有腿而没 shipped = spec 的 REQUIRE_RUNTIME 闸会把
    那条腿当场拦下，发行链红在构建机上。
    """
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    legs = re.findall(
        r"\{ os: (macos-[\w-]+),\s+bundles: app,\s+artifact: [\w-]+,\s+arch: (\w+) \}", wf
    )
    assert legs, "desktop-tauri.yml 里一条 macOS 构建腿都没解析到——读取器失明了，别信下面的绿"
    leg_arches = {arch for _, arch in legs}
    shipped = {
        t["arch"] for t in lock["targets"].values() if t["os"] == "macos" and t.get("shipped")
    }
    assert leg_arches == shipped, (leg_arches, shipped)
    intel = [os for os, arch in legs if arch == "x86_64"]
    assert intel and all(os.endswith("-intel") for os in intel), (
        f"x86_64 的 macOS 腿必须跑在原生 Intel runner（*-intel）上：{intel}"
        "——Rosetta 或交叉构建都证明不了内置 runtime 能在 Intel 上 import + 画图"
    )


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_every_target_pins_the_promised_stack(lock, name):
    """README 承诺内置这几样，每个目标的闭包里就得真有。"""
    target = lock["targets"][name]
    for pkg in PROMISED:
        assert pkg in target["packages"], f"{name}: {pkg} 不在闭包里"
        assert pkg in lock["top_level"], f"{pkg} 不在 top_level 里"


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_every_version_is_exact(lock, name):
    """范围版本 = 两次构建可能装出不同的东西，用户报的 bug 就没法复现。"""
    for pkg, ver in lock["targets"][name]["packages"].items():
        assert brt.EXACT_VERSION.match(ver), f"{name}: {pkg}={ver} 不是精确版本"
        assert not re.search(r"[><=~*^]|latest", ver), f"{name}: {pkg}={ver} 含范围符号"


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_every_target_pins_cpython_313_with_a_real_digest(lock, name):
    py = lock["targets"][name]["python"]
    assert py["version"].startswith("3.13.")
    assert brt.EXACT_VERSION.match(py["version"])
    assert re.fullmatch(r"[0-9a-f]{64}", py["sha256"])
    assert py["version"] in py["url"], f"{name}: URL 与版本号对不上"


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_cpython_comes_only_from_the_one_allowed_source(lock, name):
    """每种 runtime 只认一个上游。写死前缀是供应链上的一道硬闸：
    锁文件被人改成从别处取一个「CPython」时当场拒绝，而不是照单下载。"""
    target = lock["targets"][name]
    assert target["python"]["url"].startswith(brt.KIND_SOURCE_PREFIX[target["kind"]])


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_closure_is_complete_not_just_top_level(lock, name):
    """只锁顶层的话，某个传递依赖发新版就会让两次构建装出不同的东西。
    matplotlib 的这几个依赖是最容易被漏掉的。"""
    for dep in (
        "contourpy",
        "cycler",
        "fonttools",
        "kiwisolver",
        "pyparsing",
        "packaging",
        "python-dateutil",
    ):
        assert dep in lock["targets"][name]["packages"], f"{name}: 闭包里少了 {dep}"


def test_all_targets_pin_the_same_versions(lock):
    """**同一个脚本在 Windows 与 macOS 上要画出同一张图。**

    这是排版工具的硬要求：matplotlib 3.11 与 3.12 的图例 bbox、默认字体
    度量都不一样，跨平台版本漂移会让同一份布局在两台机器上错位。
    解析结果哪天真的分叉了，不要硬凑——如实记下来并在发布说明里讲清楚，
    同时改掉这条用例。
    """
    closures = {n: lock["targets"][n]["packages"] for n in lock["targets"]}
    first = next(iter(closures))
    for name, pkgs in closures.items():
        assert pkgs == closures[first], (
            f"{name} 与 {first} 的闭包不一致：\n"
            f"  只在 {first}: {set(closures[first]) - set(pkgs)}\n"
            f"  只在 {name}: {set(pkgs) - set(closures[first])}\n"
            f"  版本不同: {{k: (closures[first][k], pkgs[k]) "
            f"for k in set(pkgs) & set(closures[first]) "
            f"if closures[first][k] != pkgs[k]}}"
        )


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_pip_platform_tags_are_declared(lock, name):
    """没有 `pip.platforms`，pip 会按**构建机**的平台挑 wheel——
    在 macOS 上构建 Windows 的 runtime 时，装进去的会是一堆 macOS 的 .so。"""
    pip = lock["targets"][name]["pip"]
    assert pip["platforms"], f"{name}: 缺 pip.platforms"
    arch_token = {"x86_64": ("amd64", "x86_64"), "arm64": ("arm64",)}
    tokens = arch_token[lock["targets"][name]["arch"]]
    for tag in pip["platforms"]:
        assert any(tok in tag for tok in tokens), (
            f"{name}: 平台标签 {tag} 与架构 {lock['targets'][name]['arch']} 对不上"
        )


def test_macos_urls_percent_encode_the_plus(lock):
    """python-build-standalone 的文件名里有 `+`。GitHub 的下载路径把裸 `+`
    当成空格，直接拼会 404——而 404 在构建日志里长得像「网络抖了一下」。"""
    for name, target in lock["targets"].items():
        if target["kind"] != brt.KIND_MACOS:
            continue
        assert "%2B" in target["python"]["url"], f"{name}: URL 里的 + 没转义"
        assert "+" not in target["python"]["url"].rsplit("/", 1)[-1]


# ---------------- 锁文件（拒绝的形状）-----------------------------------------
@pytest.mark.parametrize(
    "mutate, why",
    [
        (lambda t: t["packages"].update(numpy=">=2.0"), "范围版本"),
        (lambda t: t["packages"].update(numpy="latest"), "latest"),
        (lambda t: t["packages"].clear(), "空闭包"),
        (lambda t: t["python"].update(sha256="deadbeef"), "sha256 长度不对"),
        (lambda t: t["python"].update(version="3.13"), "不是补丁版本"),
        (lambda t: t["python"].update(version="3.12.9"), "不是 3.13"),
        (lambda t: t["python"].update(url="https://evil.example/py.zip"), "非官方下载源"),
        (lambda t: t.update(kind="something-else"), "不认识的 kind"),
        (lambda t: t.pop("arch"), "缺架构"),
        (lambda t: t.get("pip", {}).pop("platforms"), "缺 pip 平台标签"),
    ],
)
def test_validate_lock_rejects_broken_targets(lock, mutate, why):
    mutate(lock["targets"]["macos-arm64"])
    with pytest.raises(brt.BuildError):
        brt.validate_lock(lock)


@pytest.mark.parametrize(
    "mutate, why",
    [
        (lambda k: k.update(schema=1), "schema 1 是旧的平铺格式"),
        (lambda k: k["top_level"].append("rdkit"), "top_level 不在闭包里"),
        (lambda k: k.update(targets={}), "一个目标都没有"),
        (lambda k: [t.update(shipped=False) for t in k["targets"].values()], "一个 shipped 都没有"),
    ],
)
def test_validate_lock_rejects_broken_files(lock, mutate, why):
    mutate(lock)
    with pytest.raises(brt.BuildError):
        brt.validate_lock(lock)


def test_schema_1_lock_is_refused_outright(lock):
    """旧格式（Windows 单档平铺）必须报错，不能被当成「只有一个目标」。

    默默接受的话，macOS 构建会拿着一份没有 macOS 目标的锁文件跑，
    最后产出一个不带 runtime 的 .app。
    """
    legacy = {
        "schema": 1,
        "python": lock["targets"]["windows-amd64"]["python"],
        "packages": lock["targets"]["windows-amd64"]["packages"],
        "top_level": lock["top_level"],
    }
    with pytest.raises(brt.BuildError, match="schema"):
        brt.validate_lock(legacy)


def test_requirement_list_is_pinned_and_stable(lock):
    target = lock["targets"]["macos-arm64"]
    reqs = brt.requirement_list(target)
    assert all("==" in r for r in reqs)
    assert reqs == sorted(reqs), "顺序不稳定的话每次构建的 diff 都没法看"
    assert f"numpy=={target['packages']['numpy']}" in reqs


# ---------------- 目标选择 ----------------------------------------------------
def test_default_target_follows_the_build_host(lock, monkeypatch):
    """默认目标只按**本机**挑。交叉构建必须显式 --target——否则一次手滑
    就会把 Windows 的 runtime 打进 macOS 的包里，而两边构建日志一模一样。"""
    monkeypatch.setattr(brt.os, "name", "posix")
    monkeypatch.setattr(brt.sys, "platform", "darwin")
    monkeypatch.setattr(brt.platform, "machine", lambda: "arm64")
    assert brt.default_target_name(lock) == "macos-arm64"

    monkeypatch.setattr(brt.platform, "machine", lambda: "x86_64")
    assert brt.default_target_name(lock) == "macos-x86_64"

    monkeypatch.setattr(brt.os, "name", "nt")
    monkeypatch.setattr(brt.platform, "machine", lambda: "AMD64")
    assert brt.default_target_name(lock) == "windows-amd64"


def test_linux_has_no_desktop_runtime_target(lock, monkeypatch):
    """Linux 没有桌面发行形态；含糊地挑一个目标只会产出没人要的东西。"""
    monkeypatch.setattr(brt.os, "name", "posix")
    monkeypatch.setattr(brt.sys, "platform", "linux")
    with pytest.raises(brt.BuildError, match="没有内置 runtime 的发行形态"):
        brt.default_target_name(lock)


# ---------------- 布局（两种上游发行版形状不同）--------------------------------
def test_layout_paths_match_each_upstream_distribution(lock):
    """site-packages 的落点必须跟着 kind 走，不是跟着构建机走。"""
    win = lock["targets"]["windows-amd64"]
    mac = lock["targets"]["macos-arm64"]
    out = Path("/tmp/rt")

    assert brt.site_packages(out, win) == out / "Lib" / "site-packages"
    assert brt.interpreter(out, win) == out / "python.exe"
    assert brt.site_packages(out, mac) == out / "lib" / "python3.13" / "site-packages"


def _fake_pbs_bin(root: Path) -> Path:
    """摆一个 python-build-standalone 的 bin/ 布局：实体 + 两个别名符号链接。"""
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    real = bin_dir / "python3.13"
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    real.chmod(0o755)
    # `-config` 是 shell 脚本不是解释器，故意摆进来看它会不会被误选
    (bin_dir / "python3.13-config").write_text("#!/bin/sh\n", encoding="utf-8")
    for alias in ("python", "python3"):
        (bin_dir / alias).symlink_to("python3.13")
    return real


def test_alias_prune_only_removes_symlinks_and_keeps_the_real_interpreter(tmp_path, lock):
    """剪别名是为了省下 Tauri 拍平符号链接带来的 34 MiB。

    **只删符号链接**：万一上游哪天把 `bin/python3` 换成实体文件，这里必须
    原地不动——把唯一的解释器删掉，可比多 17 MiB 严重得多。
    """
    mac = lock["targets"]["macos-arm64"]
    real = _fake_pbs_bin(tmp_path)

    assert brt.interpreter(tmp_path, mac) == tmp_path / "bin" / "python3"
    removed, _ = brt.prune_aliases(tmp_path, mac)
    assert removed == 2
    assert not (tmp_path / "bin" / "python").exists()
    assert not (tmp_path / "bin" / "python3").exists()
    assert real.is_file(), "实体解释器绝不能被剪掉"
    assert brt.interpreter(tmp_path, mac) == real

    # 上游把 python3 换成实体文件的那一天：一个都不许删
    root2 = tmp_path / "upstream-changed"
    (root2 / "bin").mkdir(parents=True)
    solid = root2 / "bin" / "python3"
    solid.write_text("#!/bin/sh\n", encoding="utf-8")
    assert brt.prune_aliases(root2, mac) == (0, 0)
    assert solid.is_file()


def test_windows_target_never_gets_alias_pruning(tmp_path, lock):
    """embeddable 里根本没有这些别名，误动只会把 python.exe 弄没。"""
    win = lock["targets"]["windows-amd64"]
    (tmp_path / "bin").mkdir()
    assert brt.prune_aliases(tmp_path, win) == (0, 0)


def test_layout_matches_what_the_runtime_module_will_look_for(tmp_path, lock):
    """构建脚本放的解释器，engine/runtime.py 必须找得到——**剪别名前后都要**。

    两边各写各的查找顺序，是「构建期用一个、运行期用另一个，只有其中一个
    被冒烟验过」这类 bug 的源头。所以这里在真磁盘上比对两个实现。
    """
    from tavotto.engine import runtime

    mac = lock["targets"]["macos-arm64"]
    real = _fake_pbs_bin(tmp_path)

    # 剪之前：两边都该挑 bin/python3
    assert str(brt.interpreter(tmp_path, mac)) == runtime.resolve_python(str(tmp_path))

    # 剪之后：两边都该退到版本化实体名，且都不能选中 `-config` 脚本
    brt.prune_aliases(tmp_path, mac)
    got = runtime.resolve_python(str(tmp_path))
    assert got == str(real)
    assert str(brt.interpreter(tmp_path, mac)) == got
    assert not got.endswith("-config")


def test_interpreter_discovery_is_not_hardcoded_to_313(tmp_path):
    """升到 CPython 3.14 时，解释器不能突然找不到。

    写死 `python3.13` 的话，症状会是「安装文件不完整」——一个与真实原因
    （只是换了个小版本）毫不相干的提示。
    """
    from tavotto.engine import runtime

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    future = bin_dir / "python3.14"
    future.write_text("#!/bin/sh\n", encoding="utf-8")
    (bin_dir / "python3.14-config").write_text("#!/bin/sh\n", encoding="utf-8")
    assert runtime.resolve_python(str(tmp_path)) == str(future)


def test_windows_layout_is_still_found(tmp_path):
    """别为了 macOS 把 Windows 的 python.exe 弄丢。"""
    from tavotto.engine import runtime

    exe = tmp_path / "python.exe"
    exe.write_text("", encoding="utf-8")
    assert runtime.resolve_python(str(tmp_path)) == str(exe)


def test_pth_adds_site_packages_and_enables_site():
    """官方默认的 `._pth` 既没有 site-packages 也不跑 site.main()。
    照抄的话装进去的 numpy 一个都 import 不到——这是 embeddable 最经典的坑。"""
    lines = brt.pth_lines("python313.zip")
    assert lines[0] == "python313.zip"
    assert "Lib\\site-packages" in lines
    assert "import site" in lines
    assert not any(ln.strip() == "#import site" for ln in lines), (
        "import site 必须是放开的，不能还注释着"
    )


def test_pth_uses_windows_separator():
    """`._pth` 是 Windows 解释器读的，写成 `Lib/site-packages` 在某些版本上不生效。"""
    assert "/" not in [ln for ln in brt.pth_lines("python313.zip") if "site-packages" in ln][0]


# ---------------- 清单 --------------------------------------------------------
@pytest.mark.parametrize("name", ALL_TARGETS)
def test_manifest_records_everything_needed_to_diagnose(lock, name):
    target = lock["targets"][name]
    info = brt.manifest_dict(
        lock, name, target, "run-42", "2026-08-18T00:00:00Z", "a" * 64, "passed"
    )
    assert info["schema"] == brt.MANIFEST_SCHEMA
    assert info["target"] == name
    assert info["kind"] == target["kind"]
    assert info["python"]["version"] == target["python"]["version"]
    assert info["python"]["sha256"] == target["python"]["sha256"]
    assert info["platform"]["os"] == target["os"]
    assert info["platform"]["arch"] == target["arch"]
    assert info["packages"] == dict(sorted(target["packages"].items()))
    assert info["top_level"] == lock["top_level"]
    assert info["build"]["id"] == "run-42"
    assert info["build"]["built_at"].endswith("Z")
    assert info["build"]["lock_sha256"] == "a" * 64
    assert info["build"]["smoke"] == "passed"
    assert info["build"]["shipped"] == bool(target.get("shipped"))


def test_manifest_schema_matches_the_reader():
    """构建脚本写的 schema 与 engine/runtime.py 认的必须是同一个数字，
    否则打出来的包一装上就被自己判成「损坏」。"""
    from tavotto.engine import runtime

    assert brt.MANIFEST_SCHEMA == runtime.MANIFEST_SCHEMA
    assert brt.MANIFEST_NAME == runtime.MANIFEST_NAME


@pytest.mark.parametrize("name", ALL_TARGETS)
def test_manifest_is_readable_by_the_runtime_module(tmp_path, lock, name, monkeypatch):
    """端到端：构建脚本产出的清单，engine/runtime.py 必须能读懂，
    而且**架构核对要判它是给本机的**（打桩成该目标的平台再问一次）。"""
    from tavotto.engine import runtime

    target = lock["targets"][name]
    root = tmp_path / "rt"
    root.mkdir()
    info = brt.manifest_dict(lock, name, target, "x", "2026-08-18T00:00:00Z", "b" * 64, "passed")
    (root / brt.MANIFEST_NAME).write_text(json.dumps(info), encoding="utf-8")

    got = runtime.read_manifest(str(root))
    assert got is not None, f"{name}: engine/runtime.py 读不懂构建脚本写的清单"
    assert got["packages"]["scipy"] == target["packages"]["scipy"]

    monkeypatch.setattr(runtime, "host_os", lambda: target["os"])
    monkeypatch.setattr(runtime, "host_arch", lambda: target["arch"])
    assert runtime.platform_mismatch(got) == ""


# ---------------- 「这份 runtime 配不配得上这次构建」---------------------------
def _write_manifest(tmp_path, lock, name, smoke="passed"):
    target = lock["targets"][name]
    info = brt.manifest_dict(lock, name, target, "x", "2026-08-18T00:00:00Z", "c" * 64, smoke)
    path = tmp_path / brt.MANIFEST_NAME
    path.write_text(json.dumps(info), encoding="utf-8")
    return path


def test_check_runtime_dir_accepts_a_matching_runtime(tmp_path, lock):
    path = _write_manifest(tmp_path, lock, "macos-arm64")
    info = brt.check_runtime_dir(path, require_smoke=True, host=("macos", "arm64"))
    assert info["target"] == "macos-arm64"


def test_check_runtime_dir_rejects_a_foreign_platform(tmp_path, lock):
    """**这条挡的是最贵的一种错**：Windows 的 runtime 被打进 .app。
    用户那边的症状是「渲染环境不可用」，而构建全程绿灯。"""
    path = _write_manifest(tmp_path, lock, "windows-amd64")
    with pytest.raises(brt.BuildError, match="windows"):
        brt.check_runtime_dir(path, require_smoke=True, host=("macos", "arm64"))


def test_check_runtime_dir_rejects_an_unshipped_target_in_release_builds(tmp_path, lock):
    """`shipped=false` = 「锁着版本，但没构建过也没冒烟过，不许发」。

    构建脚本里那句只是 warning，构建照常继续；发行链上以前没有任何一道闸
    拦它。浮动 runner 哪天换了架构，我们就会把一个文档里明写着「不支持」的
    目标发出去，而且全程绿灯。

    Intel 自 ADR 0076 起 shipped=true，锁文件里眼下没有 shipped=false 的目标——
    这里把它**就地改回** false 来造样例，闸本身的判据不变。
    """
    lock["targets"]["macos-x86_64"]["shipped"] = False
    path = _write_manifest(tmp_path, lock, "macos-x86_64")
    with pytest.raises(brt.BuildError, match="shipped=false"):
        brt.check_runtime_dir(path, require_smoke=True, host=("macos", "x86_64"))
    # 非发行构建（--allow-skip-smoke 那一档）照旧放行：本地要能拿它调试
    info = brt.check_runtime_dir(path, require_smoke=False, host=("macos", "x86_64"))
    assert info["target"] == "macos-x86_64"


def test_check_runtime_dir_rejects_a_foreign_arch(tmp_path, lock):
    path = _write_manifest(tmp_path, lock, "macos-x86_64")
    with pytest.raises(brt.BuildError, match="x86_64"):
        brt.check_runtime_dir(path, require_smoke=True, host=("macos", "arm64"))


def test_release_build_refuses_a_runtime_that_never_ran_its_smoke(tmp_path, lock):
    """`--allow-skip-smoke` 产出的中间件一个 import 都没跑过。
    混进安装包等于把验证推给用户。"""
    path = _write_manifest(tmp_path, lock, "macos-arm64", smoke="skipped:foreign-host")
    with pytest.raises(brt.BuildError, match="冒烟"):
        brt.check_runtime_dir(path, require_smoke=True, host=("macos", "arm64"))
    # 开发态（不要求发行）仍然可用，只是不许发
    assert brt.check_runtime_dir(path, require_smoke=False, host=("macos", "arm64"))


def test_check_runtime_dir_rejects_an_unreadable_or_stale_manifest(tmp_path, lock):
    bad = tmp_path / brt.MANIFEST_NAME
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(brt.BuildError):
        brt.check_runtime_dir(bad, require_smoke=False)

    stale = tmp_path / "old" / brt.MANIFEST_NAME
    stale.parent.mkdir()
    stale.write_text(json.dumps({"schema": 1}), encoding="utf-8")
    with pytest.raises(brt.BuildError, match="schema"):
        brt.check_runtime_dir(stale, require_smoke=False)


def test_spec_and_build_script_share_one_judgement():
    """两处各写一遍的话，迟早一边放行另一边拦住——而放行的那一边才是发出去的。"""
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    desktop = (REPO / "scripts" / "build_desktop.py").read_text(encoding="utf-8")
    assert "check_runtime_dir" in spec
    assert "check_runtime_dir" in desktop


# ---------------- 打包后 runtime 原样（PyInstaller 改判 / 改写看护）------------------
def test_runtime_source_dir_honours_the_override(tmp_path, monkeypatch):
    """spec 收的与 build_desktop 核对的必须是同一份；覆盖了却核对了另一份，闸就空转。"""
    monkeypatch.delenv("TAVOTTO_RUNTIME_SRC", raising=False)
    assert brt.runtime_source_dir(tmp_path) == tmp_path / "runtime"
    monkeypatch.setenv("TAVOTTO_RUNTIME_SRC", str(tmp_path / "elsewhere"))
    assert brt.runtime_source_dir(tmp_path) == tmp_path / "elsewhere"
    # 相对覆盖锚定到仓库根，不随调用方的 cwd 漂移（build_desktop 从别处起时核对的仍是被打包的那份）
    monkeypatch.setenv("TAVOTTO_RUNTIME_SRC", os.path.join("build", "rt"))
    monkeypatch.chdir(tmp_path.parent)
    assert brt.runtime_source_dir(tmp_path) == tmp_path / "build" / "rt"
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    assert "RUNTIME = runtime_source_dir(ROOT)" in spec


def _fake_runtime(root: Path) -> None:
    so = root / "lib" / "site-packages" / "numpy" / "_core" / "_multiarray_umath.so"
    so.parent.mkdir(parents=True)
    so.write_bytes(b"\xcf\xfa\xed\xfe@loader_path/../.dylibs/libscipy_openblas64_.dylib")
    blas = root / "lib" / "site-packages" / "numpy" / ".dylibs" / "libscipy_openblas64_.dylib"
    blas.parent.mkdir(parents=True)
    blas.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 64)
    (root / "runtime-manifest.json").write_text("{}", encoding="utf-8")


def test_diff_collected_runtime_accepts_a_byte_identical_copy(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _fake_runtime(src)
    shutil.copytree(src, dst)
    assert brt.diff_collected_runtime(src, dst) == []


def test_diff_collected_runtime_reports_rewritten_and_missing_files(tmp_path):
    """v0.18.0 macOS 的形状：扩展模块被改写成 @rpath（等长，只比 size 会漏），另有文件没进包。"""
    src, dst = tmp_path / "src", tmp_path / "dst"
    _fake_runtime(src)
    shutil.copytree(src, dst)
    so = dst / "lib" / "site-packages" / "numpy" / "_core" / "_multiarray_umath.so"
    original = so.read_bytes()
    rewritten = b"\xcf\xfa\xed\xfe@rpath/libscipy_openblas64_.dylib".ljust(len(original), b"\0")
    assert len(rewritten) == len(original)
    so.write_bytes(rewritten)
    (dst / "runtime-manifest.json").unlink()
    assert brt.diff_collected_runtime(src, dst) == [
        os.path.join("lib", "site-packages", "numpy", "_core", "_multiarray_umath.so")
        + "（字节不同）",
        "runtime-manifest.json（缺）",
    ]


def test_diff_collected_runtime_reports_files_only_in_the_packed_tree(tmp_path):
    """成员也要相同：打包器往 runtime/ 里多塞的文件（原件一个没动）同样算不一致。"""
    src, dst = tmp_path / "src", tmp_path / "dst"
    _fake_runtime(src)
    shutil.copytree(src, dst)
    (dst / "lib" / "libgfortran.5.dylib").write_bytes(b"\xcf\xfa\xed\xfe")
    assert brt.diff_collected_runtime(src, dst) == [
        os.path.join("lib", "libgfortran.5.dylib") + "（多出）"
    ]


def test_is_under_treats_another_windows_drive_as_outside():
    """Windows runner：仓库（runtime）在 D:，打包 Python 的 DLL 在 C:——commonpath 会抛 ValueError。"""
    import ntpath

    root = r"D:\a\Tavotto\Tavotto\runtime"
    assert brt._is_under(r"C:\hostedtoolcache\Python\python313.dll", root, ntpath) is False
    assert brt._is_under(r"d:\A\Tavotto\Tavotto\RUNTIME\Lib\x.pyd", root, ntpath) is True
    assert brt._is_under(r"D:\a\Tavotto\Tavotto\runtime-other\x.dll", root, ntpath) is False


def test_runtime_toc_problems_survives_sources_it_cannot_relate(tmp_path, monkeypatch):
    """任一条目与 runtime 无公共前缀（跨盘符）时整张 TOC 照样判完，不抛。"""
    rt = tmp_path / "runtime-src"
    _fake_runtime(rt)

    def boom(paths):
        raise ValueError("Paths don't have the same drive")

    monkeypatch.setattr(brt.os.path, "commonpath", boom)
    toc = [("python313.dll", str(tmp_path / "host.dll"), "BINARY")]
    assert brt.runtime_toc_problems(toc, rt) == []


def test_runtime_toc_problems_flags_copies_outside_and_reclassified_entries(tmp_path):
    """v0.18.0 macOS 的 TOC 形状（PyInstaller 6.22.3 实测）：runtime 里 numpy/.dylibs 的库被依赖分析
    以 BINARY 复制到顶层；runtime 自己的扩展模块被改判成 BINARY。冻结层自己的同名库（来源不在
    runtime 下）不算。"""
    rt = tmp_path / "runtime-src"
    _fake_runtime(rt)
    dylibs = rt / "lib" / "site-packages" / "numpy" / ".dylibs"
    so = rt / "lib" / "site-packages" / "numpy" / "_core" / "_multiarray_umath.so"
    host_crypto = tmp_path / "host" / "libcrypto.3.dylib"
    host_crypto.parent.mkdir()
    host_crypto.write_bytes(b"x")
    ok = [
        (
            os.path.join("runtime", "runtime-manifest.json"),
            str(rt / "runtime-manifest.json"),
            "DATA",
        ),
        ("libcrypto.3.dylib", str(host_crypto), "BINARY"),
        (os.path.join("runtime", "bin", "python3"), "python3.13", "SYMLINK"),
    ]
    assert brt.runtime_toc_problems(ok, rt) == []

    copied = ("libscipy_openblas64_.dylib", str(dylibs / "libscipy_openblas64_.dylib"), "BINARY")
    rewritten = (
        os.path.join("runtime", "lib", "site-packages", "numpy", "_core", so.name),
        str(so),
        "EXTENSION",
    )
    bad = brt.runtime_toc_problems([*ok, copied, rewritten], rt)
    assert len(bad) == 2
    assert bad[0].startswith("libscipy_openblas64_.dylib ← ") and "外面" in bad[0]
    assert "typecode=EXTENSION" in bad[1]


def test_spec_runs_the_runtime_toc_gate_after_adding_the_runtime():
    """闸要在 Tree 加进去之后、COLLECT 之前跑，对象是 binaries + datas 全体，失败就拒绝打包。"""
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    tree_at = spec.index('Tree(str(_RUNTIME_AFTER_ANALYSIS), prefix="runtime")')
    gate_at = spec.index("runtime_toc_problems([*a.binaries, *a.datas], RUNTIME)")
    assert tree_at < gate_at < spec.index("coll = COLLECT(")
    assert "raise SystemExit" in spec[gate_at : gate_at + 300]


@pytest.mark.skipif(sys.platform == "win32", reason="建符号链接要特权")
def test_diff_collected_runtime_accepts_a_flattened_symlink(tmp_path):
    """Tree 与 Tauri 都会把符号链接拍平成真文件；那不是改写。"""
    src, dst = tmp_path / "src", tmp_path / "dst"
    _fake_runtime(src)
    (src / "bin").mkdir()
    (src / "bin" / "pydoc3.13").write_text("#!/bin/sh\n", encoding="utf-8")
    (src / "bin" / "pydoc3").symlink_to("pydoc3.13")
    shutil.copytree(src, dst, symlinks=False)
    assert not (dst / "bin" / "pydoc3").is_symlink()
    assert brt.diff_collected_runtime(src, dst) == []


def _linked_runtime(tmp_path: Path) -> tuple[Path, Path]:
    src = tmp_path / "src"
    _fake_runtime(src)
    (src / "bin").mkdir()
    (src / "bin" / "python3.13").write_bytes(b"\xcf\xfa\xed\xfe interpreter")
    (src / "bin" / "python3").symlink_to("python3.13")
    (src / "lib" / "real-dir").mkdir()
    (src / "lib" / "real-dir" / "data.txt").write_text("v1", encoding="utf-8")
    (src / "lib" / "dir-link").symlink_to("real-dir", target_is_directory=True)
    return src, tmp_path / "dst"


@pytest.mark.skipif(sys.platform == "win32", reason="建符号链接要特权")
def test_diff_collected_runtime_checks_flattened_link_contents(tmp_path):
    """拍平后的链接要与它解析到的源逐字节相同；拍平的目录链接下面的文件也逐个比、计入成员。"""
    src, dst = _linked_runtime(tmp_path)
    shutil.copytree(src, dst, symlinks=False)
    assert brt.diff_collected_runtime(src, dst) == []

    (dst / "bin" / "python3").write_bytes(b"\xcf\xfa\xed\xfe tampered!!")
    data = dst / "lib" / "dir-link" / "data.txt"
    before = data.stat()
    data.write_text("v2", encoding="utf-8")
    # 同长度、同修改时间的改写也要认出来（快机器上两次写入会落在同一个时间戳刻度里）
    assert data.stat().st_size == before.st_size
    os.utime(data, ns=(before.st_atime_ns, before.st_mtime_ns))
    (dst / "lib" / "dir-link" / "extra.dylib").write_bytes(b"x")
    assert brt.diff_collected_runtime(src, dst) == [
        os.path.join("bin", "python3") + "（字节不同）",
        os.path.join("lib", "dir-link", "data.txt") + "（字节不同）",
        os.path.join("lib", "dir-link", "extra.dylib") + "（多出）",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="建符号链接要特权")
def test_diff_collected_runtime_checks_preserved_link_targets(tmp_path):
    """保留为链接时比目标字符串：被改指到别处的链接（哪怕两边文件字节一样）也算不一致。"""
    src, dst = _linked_runtime(tmp_path)
    shutil.copytree(src, dst, symlinks=True)
    assert brt.diff_collected_runtime(src, dst) == []

    (dst / "bin" / "python3-copy").write_bytes((dst / "bin" / "python3.13").read_bytes())
    (dst / "bin" / "python3").unlink()
    (dst / "bin" / "python3").symlink_to("python3-copy")
    assert brt.diff_collected_runtime(src, dst) == [
        os.path.join("bin", "python3-copy") + "（多出）",
        os.path.join("bin", "python3") + "（链接目标不同）",
    ]


def test_build_desktop_checks_the_packed_runtime_after_pyinstaller():
    """闸要接在 PyInstaller 之后、Tauri 之前，且用与 spec 同一个来源目录。"""
    text = (REPO / "scripts" / "build_desktop.py").read_text(encoding="utf-8")
    main = next(
        n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    calls = {
        n.func.id: n.lineno
        for n in ast.walk(main)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert "runtime_source_dir" in calls and "diff_collected_runtime" in calls
    pyinstaller = next(
        n.lineno for n in ast.walk(main) if isinstance(n, ast.Constant) and n.value == "PyInstaller"
    )
    tauri = next(
        n.lineno
        for n in ast.walk(main)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "@tauri-apps/cli" in n.value
    )
    assert pyinstaller < calls["diff_collected_runtime"] < tauri


@pytest.mark.parametrize("job", ["windows-exe-smoke", "macos-app-smoke"])
def test_ci_smoke_legs_check_the_packed_runtime_after_pyinstaller(job):
    """CI 的两条冒烟腿直接调 pyinstaller、不经 build_desktop.py——同一道闸要在那里也接上。"""
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    starts = [(m.group(1), m.start()) for m in re.finditer(r"(?m)^  ([\w-]+):\s*$", text)]
    begin = next(i for i, (name, _) in enumerate(starts) if name == job)
    end = starts[begin + 1][1] if begin + 1 < len(starts) else len(text)
    block = text[starts[begin][1] : end]
    freeze = block.index("run: pyinstaller packaging/tavotto.spec")
    check = block.index(
        'diff_collected_runtime(runtime_source_dir("."), "dist/Tavotto/_internal/runtime")'
    )
    assert freeze < check
    assert "sys.exit(1)" in block[check : check + 400]


# ---------------- 精简规则 ----------------------------------------------------
def test_prune_never_touches_public_testing_apis():
    """`numpy.testing` / `pandas._testing` 是公开 API，用户脚本里
    `from numpy.testing import assert_allclose` 很常见。按前缀匹配会把它们
    一起删掉，所以只认精确目录名。"""
    assert brt.PRUNE_DIRS == {"tests", "test", "__pycache__"}
    for keep in ("testing", "_testing", "_test_utils", "testsuite"):
        assert keep not in brt.PRUNE_DIRS


@pytest.mark.parametrize(
    "kind,rel",
    [
        (brt.KIND_WINDOWS, ("Lib", "site-packages")),
        (brt.KIND_MACOS, ("lib", "python3.13", "site-packages")),
    ],
)
def test_prune_removes_test_dirs_only(tmp_path, kind, rel):
    target = {"kind": kind, "python": {"version": "3.13.15"}}
    site = tmp_path.joinpath(*rel)
    (site / "numpy" / "tests").mkdir(parents=True)
    (site / "numpy" / "tests" / "big.py").write_text("x" * 100)
    (site / "numpy" / "testing").mkdir(parents=True)
    (site / "numpy" / "testing" / "__init__.py").write_text("keep")
    (site / "pandas" / "_testing").mkdir(parents=True)
    (site / "pandas" / "_testing" / "__init__.py").write_text("keep")

    removed, freed = brt.prune(tmp_path, target)
    assert removed == 1 and freed >= 100
    assert not (site / "numpy" / "tests").exists()
    assert (site / "numpy" / "testing" / "__init__.py").is_file()
    assert (site / "pandas" / "_testing" / "__init__.py").is_file()


# ---------------- 预编译 ------------------------------------------------------
def test_startup_stdlib_probe_uses_target_and_ignores_host(tmp_path, monkeypatch):
    import venv

    root = tmp_path / "目标 环境"
    venv.EnvBuilder(with_pip=False).create(root)
    exe = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = Path(
        subprocess.check_output(
            [
                exe,
                "-I",
                "-B",
                "-c",
                "import sys, sysconfig; sys.stdout.buffer.write(sysconfig.get_path('purelib').encode())",
            ],
            text=True,
            encoding="utf-8",
        ).strip()
    )
    site.mkdir(parents=True, exist_ok=True)
    module = site / "matplotlib.py"
    module.write_text(
        """import html.parser, os, sys
assert sys.dont_write_bytecode and sys.flags.isolated
assert os.path.samefile(os.environ['MPLCONFIGDIR'], os.getcwd())
assert os.environ['MPLBACKEND'] == 'Agg'
assert 'MATPLOTLIBRC' not in os.environ
""",
        encoding="utf-8",
    )
    (tmp_path / "matplotlib.py").write_text("raise RuntimeError('host')\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path))
    monkeypatch.setenv("MATPLOTLIBRC", str(tmp_path))
    modules = brt._startup_stdlib_modules(exe)
    assert any(p.parts[-2:] == ("html", "parser.py") for p in modules)
    assert module not in modules
    assert not list(site.rglob("*.pyc"))


@pytest.mark.parametrize("target_name", ALL_TARGETS)
def test_precompile_reuses_only_observed_bundled_stdlib(tmp_path, target_name, lock, monkeypatch):
    import importlib.util
    import marshal

    target = lock["targets"][target_name]
    root = tmp_path / "运行 目录"
    site = brt.site_packages(root, target)
    site.mkdir(parents=True)
    library = site.parent
    used = library / "sample_module.py"
    cold = library / "unused.py"
    dependency = site / "external.py"
    outside = tmp_path / "outside.py"
    for parent in [used, cold, dependency, outside]:
        parent.write_text("value = 1\n", encoding="utf-8")

    def cache(src):
        return Path(importlib.util.cache_from_source(str(src)))

    calls = []

    def observe(exe):
        calls.append(exe)
        return [used, used, dependency, outside, library / "no.py", library / "data.txt"]

    exe = Path(sys.executable)
    monkeypatch.setattr(brt, "interpreter", lambda *_: exe)
    monkeypatch.setattr(brt, "_startup_stdlib_modules", observe)
    brt.precompile(root, target)
    assert not cache(outside).exists() and not cache(cold).exists()
    # Third-party packages keep their established build policy.
    assert int.from_bytes(cache(dependency).read_bytes()[4:8], "little") == 1
    if target["kind"] == brt.KIND_WINDOWS:
        assert calls == [] and not cache(used).exists()
        return

    header = cache(used).read_bytes()
    assert calls == [exe]
    assert header[:4] == importlib.util.MAGIC_NUMBER
    assert int.from_bytes(header[4:8], "little") == 3
    assert header[8:16] == importlib.util.source_hash(used.read_bytes())
    assert Path(marshal.loads(header[16:]).co_filename) == used.relative_to(root)
    # A copied runtime must read the cache across mtime changes, and still
    # reject a stale cache if the source is replaced with equal-sized text.
    moved = tmp_path / "moved"
    root.rename(moved)
    actual = moved / used.relative_to(root)
    timestamp = actual.stat().st_mtime + 1234
    os.utime(actual, (timestamp, timestamp))
    code = """
import importlib.machinery, sys
def reject(*args, **kwargs):
    raise RuntimeError('unexpected compile')
if sys.argv[2] == '1':
    importlib.machinery.SourceFileLoader.source_to_code = reject
sys.path.insert(0, sys.argv[1])
import sample_module
assert sample_module.value == int(sys.argv[2])
"""
    for value in (1, 2):
        if value == 2:
            actual.write_text("value = 2\n", encoding="utf-8")
            os.utime(actual, (timestamp, timestamp))
        subprocess.run(
            [exe, "-I", "-B", "-S", "-c", code, str(actual.parent), str(value)], check=True
        )
        assert cache(actual).read_bytes() == header


def test_precompile_uses_hash_invalidation_not_timestamps():
    """运行时带 `-B` 起（安装目录零写入），所以 .pyc 必须在构建期编好。

    默认的时间戳失效模式依赖源文件 mtime——安装程序解压、杀毒软件扫描、
    从 dmg 拷贝都可能改动它。一旦被判过期，`-B` 又不让重写，于是每次冷启动
    白编译一遍 numpy/matplotlib/pandas。哈希模式与 mtime 无关。
    """
    src = (REPO / "scripts" / "build_worker_runtime.py").read_text(encoding="utf-8")
    body = src.split("def precompile", 1)[1].split("\ndef ", 1)[0]
    assert "UNCHECKED_HASH" in body
    assert "force=True" in body, "重建时必须覆盖旧 .pyc"


def test_prune_runs_before_precompile():
    """反过来的话，刚编好的 __pycache__ 会被精简步骤当场删掉。"""
    src = (REPO / "scripts" / "build_worker_runtime.py").read_text(encoding="utf-8")
    build = src.split("\ndef build(", 1)[1]
    assert build.index("prune(out, target)") < build.index("precompile(out, target)")


def test_smoke_is_mandatory_unless_explicitly_waived():
    """冒烟跳过必须是**显式**的一个开关，不能因为「构建机跑不了」就自动放行。"""
    src = (REPO / "scripts" / "build_worker_runtime.py").read_text(encoding="utf-8")
    build = src.split("\ndef build(", 1)[1]
    assert "allow_skip_smoke" in build
    assert "不得直接发给用户" in build


# ---------------- 打包卫生 ----------------------------------------------------
def test_runtime_is_gitignored():
    """300 MiB 的平台二进制绝不进 Git。锁文件才是要提交的东西。"""
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    assert "/runtime/" in ignore
    assert LOCK_PATH.is_file(), "锁文件必须在仓库里"


@pytest.mark.skipif(tomllib is None, reason="需要 tomllib（Python ≥ 3.11）")
def test_wheel_and_sdist_never_pick_up_the_runtime():
    """pip 用户拿到的是轻量包，不该被塞进一堆平台二进制。"""
    cfg = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    build = cfg["tool"]["hatch"]["build"]
    assert any(p.startswith("runtime") for p in build.get("exclude", [])), (
        "pyproject 必须显式把 runtime 排除在构建之外"
    )
    assert not any("runtime" in a for a in build.get("artifacts", [])), (
        "artifacts 是「强行收回被 gitignore 的东西」，runtime 绝不能在里面"
    )
    sdist = cfg["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert not any(p.strip("/").startswith("runtime") for p in sdist)


def test_spec_ships_runtime_when_it_exists():
    """没跑过构建脚本的开发机上，spec 必须照常工作（只是产物不可发行）。"""
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    assert "runtime-manifest.json" in spec, "spec 要按清单判断 runtime 在不在"
    assert "TAVOTTO_REQUIRE_RUNTIME" in spec, "发行流水线要能把「必须带」打开"
    assert '"runtime"' in spec, "runtime 要作为 datas 进包"


def test_spec_ships_every_tracked_package_data_file():
    """`Analysis` 只把 .py 编进 PYZ：包内任何非 .py 的数据文件都要有一条 datas 才会进冻结产物，而源码树 /
    wheel 里它们自然在——漏一条的表现是桌面版第一次用到那份数据时 ENOENT（U10 的 `rendercore/fonts_allowlist.json`
    就是这么在冻结产物真导出时才露头的）。判据从 `git ls-files` 反推：src/tavotto 下每个跟踪的非 .py 文件，
    要么它的目录被 datas 整棵收了（`profiles/` / `resources/`），要么它被逐条点名。"""
    import subprocess

    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    tracked = subprocess.run(
        ["git", "ls-files", "src/tavotto"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.split()
    data_files = [
        p
        for p in tracked
        if not p.endswith(".py")
        and not p.startswith("src/tavotto/web/")
        and Path(p).name != "AGENTS.md"
    ]
    assert data_files, "src/tavotto 下没有跟踪的数据文件——判据量在空集合上"
    whole_dirs = [
        m.group(1) for m in re.finditer(r'\(str\(PKG / "([a-z_]+)"\), "tavotto/\1"\)', spec)
    ]
    assert "resources" in whole_dirs and "profiles" in whole_dirs
    missing = []
    for p in data_files:
        rel = Path(p).relative_to("src/tavotto")
        if rel.parts[0] in whole_dirs:
            continue
        needle = 'str(PKG / "' + '" / "'.join(rel.parts) + '")'
        if needle not in spec:
            missing.append(p)
    assert not missing, f"这些包内数据文件不在 tavotto.spec 的 datas 里（冻结产物会缺）：{missing}"


def test_spec_ships_the_rendercore_closure_and_refuses_to_freeze_without_the_fonts():
    """U10（ADR 0072）：RenderCore 是默认后端，冻结产物要带三样东西——PDFium 的共享库（住在 pypdfium2_raw
    的包目录里，依赖分析看不见）、pikepdf 的 qpdf 库、批准字体（`resources/` datas；字体不进 git）。
    缺前两样的表现是「装完的桌面版一导出就 render_child_died / ImportError」，缺字体是 fonts_dir_missing
    ——都只在用户机器上发作。所以 spec 自己：显式收前两样、缺字体拒绝打包、不再排除 PIL（Pillow 是
    rasterio 的直接依赖），并把退役的 pymupdf / fitz 列进 excludes（打包机上装着测试读取器也不进包）。"""
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    assert 'collect_dynamic_libs("pypdfium2_raw")' in spec
    assert 'collect_all("pikepdf")' in spec
    assert "from fetch_fonts import check as check_fonts" in spec and "check_fonts(" in spec
    excludes = re.search(r"excludes=\[(.*?)\]", spec, re.S)
    assert excludes, "spec 里读不出 excludes"
    names = set(re.findall(r'"([^"]+)"', excludes.group(1)))
    assert "PIL" not in names, "Pillow 是 RenderCore 的运行时依赖（rasterio），不能再排除"
    assert {"pymupdf", "fitz"} <= names, "退役的 PyMuPDF 要显式挡在冻结产物之外"
    # 冻结产物里 child 以同一个 exe 加 --render-child 自起（renderchild.child_argv）：入口要先分派它
    entry = (REPO / "packaging" / "entry.py").read_text(encoding="utf-8")
    assert 'RENDER_CHILD_FLAG = "--render-child"' in entry
    # 按 AST 判顺序（不靠相邻注释的文字）：main() 里判 RENDER_CHILD_FLAG 的那条 if 要在第一次
    # _redirect_streams() 之前（child 在 stdout 上说 JSON），分支里先 _reopen_child_pipes()（Windows
    # console=False 的 exe 里标准流是 None，Codex #539），CA 证书（#541）在改道之后
    import ast

    main_fn = next(
        n for n in ast.parse(entry).body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )

    def _calls(node):
        return [
            c.func.id
            for c in ast.walk(node)
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
        ]

    order = []
    for stmt in main_fn.body:
        if isinstance(stmt, ast.If) and "RENDER_CHILD_FLAG" in ast.dump(stmt.test):
            order.append("render_child_branch")
            branch_calls = _calls(stmt)
            assert branch_calls and branch_calls[0] == "_reopen_child_pipes", branch_calls
        else:
            order.extend(c for c in _calls(stmt) if c in ("_redirect_streams", "_ensure_ca_bundle"))
    assert order[:3] == ["render_child_branch", "_redirect_streams", "_ensure_ca_bundle"], (
        f"render child 的分派必须在 _redirect_streams 之前，CA 证书在改道之后：{order}"
    )
    from tavotto.rendercore import renderchild

    assert renderchild.child_argv() == [sys.executable, "-m", "tavotto.rendercore.renderchild"]
    frozen = renderchild.child_argv.__globals__["sys"]
    saved = getattr(frozen, "frozen", None)
    frozen.frozen = True
    try:
        assert renderchild.child_argv() == [sys.executable, "--render-child"]
    finally:
        if saved is None:
            del frozen.frozen
        else:
            frozen.frozen = saved


def _engine_source_datas(*, include_chart=False):
    """Evaluate the actual spec datas loop, never filenames in comments/other lists."""
    path = REPO / "packaging" / "tavotto.spec"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    loops = [
        node
        for node in tree.body
        if isinstance(node, ast.For)
        and isinstance(node.target, ast.Name)
        and node.target.id in ({"name", "chart_source"} if include_chart else {"name"})
    ]
    assert len(loops) == (2 if include_chart else 1), (
        "spec must enumerate the external interpreter sources"
    )
    namespace = {"PKG": REPO / "src" / "tavotto", "Path": Path, "datas": []}
    exec(compile(ast.Module(body=loops, type_ignores=[]), str(path), "exec"), namespace)
    datas = namespace["datas"]
    # 目的地跟着源路径走：包骨架落在 `tavotto/`，engine 的在 `tavotto/engine`，
    # 跨包合同（epscontainer / svgcheck）在 `tavotto/rendercore`。
    assert datas and all(
        destination in {"tavotto", "tavotto/engine", "tavotto/rendercore"}
        for _, destination in datas
    )
    assert all(Path(source).is_file() and Path(source).suffix == ".py" for source, _ in datas)
    return datas


def test_frozen_engine_bytecode_is_checked_and_read_only(tmp_path):
    """Use the actual spec addition, load without compiling, then replace equal-sized source."""
    from types import SimpleNamespace

    spec = REPO / "packaging" / "tavotto.spec"
    tree = ast.parse(spec.read_text(encoding="utf-8"))
    (block,) = [
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "_RUNTIME_AFTER_ANALYSIS"
    ]
    source = tmp_path / "设计 root" / "sample.py"
    source.parent.mkdir()
    source.write_bytes(b"value = 12\n")
    package = tmp_path / "dist" / "tavotto" / "engine"
    package.mkdir(parents=True)
    installed = package / source.name
    shutil.copyfile(source, installed)
    analysis = SimpleNamespace(
        datas=[
            (str(installed.relative_to(tmp_path / "dist")), str(source), "DATA"),
            ("tavotto/resources/sample.py", str(source), "DATA"),
        ]
    )
    namespace = {
        **vars(brt),
        "_RUNTIME_AFTER_ANALYSIS": tmp_path,
        "_info": {},
        "a": analysis,
        "Tree": lambda *args, **kwargs: [],
        "workpath": str(tmp_path / "build"),
        "interpreter": lambda *args: Path(sys.executable),
    }
    exec(compile(ast.Module(body=[block], type_ignores=[]), str(spec), "exec"), namespace)
    [(relative, cache_file, kind)] = [item for item in analysis.datas if item[0].endswith(".pyc")]
    assert kind == "DATA"
    cache = tmp_path / "dist" / relative
    assert cache.parent == package / "__pycache__"
    cache.parent.mkdir()
    shutil.copyfile(cache_file, cache)
    assert list(source.parent.iterdir()) == [source]
    original = cache.read_bytes()
    code = dedent("""
        import importlib.machinery, sys
        if sys.argv[2] == "12":
            def fail(*args, **kwargs):
                raise AssertionError("worker recompiled the packaged source")
            importlib.machinery.SourceFileLoader.source_to_code = fail
        sys.path.insert(0, sys.argv[1])
        import sample
        assert str(sample.value) == sys.argv[2]
    """)
    for value in (12, 34):
        if value == 34:
            stamp = installed.stat()
            installed.write_bytes(b"value = 34\n")
            os.utime(installed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", code, str(package), str(value)],
            check=True,
            timeout=30,
        )
        assert cache.read_bytes() == original


def _stage_engine_sources(internal, *, include_chart=False):
    """Copy the engine sources and the palette data from the spec into an isolated tree."""
    spec = REPO / "packaging" / "tavotto.spec"
    tree = ast.parse(spec.read_text(encoding="utf-8"))
    (assignment,) = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "datas" for target in node.targets)
    ]
    namespace = {"PKG": REPO / "src" / "tavotto"}
    exec(compile(ast.Module(body=[assignment], type_ignores=[]), str(spec), "exec"), namespace)
    (resource_tree,) = [
        source for source, destination in namespace["datas"] if destination == "tavotto/resources"
    ]
    datas = _engine_source_datas(include_chart=include_chart)
    datas.append((Path(resource_tree) / "color_palettes.json", "tavotto/resources"))
    for source, destination in datas:
        target = internal / destination / Path(source).name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def test_spec_ships_every_module_the_worker_imports():
    """worker 平铺 import 的**整条传递闭包**都必须作为真 .py 进包。

    worker 是**外部解释器**按路径起的子进程，只编进 PyInstaller 归档它读不到。
    漏一个的表现是「装完的桌面版一渲染就 ModuleNotFoundError」，而源码模式下
    一切正常——所以这条不能靠人记得改 spec，得从 worker.py 自己的 import 反推。

    **必须是传递闭包，不能只看 worker.py 一层。** 只看一层的时候，
    `manifest.py` 新引进来的 `pathgeom` 一路绿灯到了 macOS / Windows 的
    冒烟腿上（`workerd 会话建立失败…pathgeom 在当前渲染环境里没有` →
    回退的 Python 池也崩）。一个只查半条链的门禁比没有门禁更坏：它在报平安。
    """
    import ast

    engine = REPO / "src" / "tavotto" / "engine"

    def flat_imports(path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {
            a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names
        }
        names |= {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
        }
        # 绝对包 import 也是边，而且是最容易被漏掉的那种：`worker.py` 的 chart 任务写的是
        # `from tavotto.engine import chartwire, svgchart`，那两个模块内部又全是绝对 import
        # （它们不能走平铺私有命名空间）。`node.module` 是 `tavotto.engine`，上面那条规则
        # 把它当成「engine/ 下没有同名 .py」直接丢掉——chart 整条闭包于是从来没人看护：
        # 冻结产物里 chart 子进程一起来就 `cannot import name 'chartwire' from
        # 'tavotto.engine'`（命名空间包），源码模式却一切正常。
        # 只认**包内**的那条前缀，`matplotlib` / `json` 这类第三方与标准库不在此列。
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module == "tavotto.engine":
                    names |= {a.name for a in node.names}
                elif node.module.startswith("tavotto.engine."):
                    names.add(node.module.split(".")[-1])
        # 只要**同目录**的平铺模块：worker 把 engine/ 插进 sys.path 之后
        # `import manifest` 找的就是它们；`matplotlib` 这类第三方不在此列
        return {n for n in names if (engine / f"{n}.py").is_file()}

    def load_lists(path, names):
        """根入口经 `bridgeboot.load_engine_modules()` 装进私有包的清单（字面量元组）。

        两个根都不再裸 `import manifest`：worker 走 `_ENGINE_MODULES`（issue #447 /
        FO19，2026-09-20 起与 bridge 同一份装载器），bridge_runner 走 `_PHASE1` /
        `_PHASE2`。装载器按名字 `import_module`，AST 上看不到边——清单本身就是边。
        """
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out = set()
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in names for t in node.targets
            ):
                assert isinstance(node.value, ast.Tuple), f"{path.name}: {names} 必须是字面量元组"
                out |= {e.value for e in node.value.elts if isinstance(e, ast.Constant)}
        assert out, f"用例前提：{path.name} 里确实有 {names} 装载清单"
        return out

    # **三个根**：safe worker、native bridge runner 与公式排版子进程是各自独立起进程的
    # 入口（bridge 由用户自己的解释器按绝对路径执行，见 ADR 0020；公式排版由内置 runtime
    # 按绝对路径执行，ADR 0152 PR 4）。只查一个根就是这条用例 docstring 里说的「只查半条链」
    # 的同款缺陷，换了个位置。两个根都按文件路径装 `bridgeboot`（不经 import 语句），所以它也是根的一部分。
    closure, todo = set(), ["worker", "bridge_runner", "bridgeboot", "mathtext_child"]
    todo += list(load_lists(engine / "worker.py", ("_ENGINE_MODULES",)))
    todo += list(load_lists(engine / "bridge_runner.py", ("_PHASE1", "_PHASE2")))
    while todo:
        name = todo.pop()
        if name in closure:
            continue
        closure.add(name)
        todo += list(flat_imports(engine / f"{name}.py"))
    siblings = {f"{n}.py" for n in closure}
    assert "patchspec.py" in siblings, "用例前提：worker 的装载清单里确实有 patchspec"
    assert "pathgeom.py" in siblings, (
        "用例前提：manifest 确实平铺 import 了 pathgeom（传递闭包这一层的样本）"
    )
    assert "figsession.py" in siblings and "wireproto.py" in siblings, (
        "用例前提：worker 确实经 figsession / wireproto 复用编辑语义与信封"
    )
    assert "bridgeboot.py" in siblings, "用例前提：两个根都按文件路径装 bridgeboot"
    assert "mathtext_child.py" in siblings, "用例前提：公式排版子进程是第三个根"

    shipped = {Path(source).name for source, _ in _engine_source_datas()}
    missing = siblings - shipped
    assert not missing, f"packaging/tavotto.spec 漏了 worker 要用的模块: {missing}"


def test_fixed_chart_worker_ships_its_plot_specific_package_imports():
    # Each axis or series kind can import additional helpers only when actually drawn.
    sources = {Path(path) for path, _ in _engine_source_datas(include_chart=True)}
    engine = REPO / "src/tavotto/engine"
    required = set()
    for path in sources:
        if path.parent != engine or not (path.stem.startswith("chart") or path.stem == "svgchart"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module == "tavotto.engine" or (node.level == 1 and not node.module):
                required.update(engine / (alias.name + ".py") for alias in node.names)
            elif node.level == 1 or (node.module or "").startswith("tavotto.engine."):
                required.add(engine / (node.module.rsplit(".", 1)[-1] + ".py"))
    assert required <= sources, sorted(str(p.relative_to(REPO)) for p in required - sources)


@pytest.fixture(scope="module")
def _scientific_interpreter():
    from support.bridgekit import USER_PYTHON

    if USER_PYTHON is None:
        pytest.skip("cold source-datas execution requires a scientific interpreter")
    # Discover dependency directories only. The actual test uses -S so editable
    # install .pth files cannot silently restore this checkout to sys.path.
    result = subprocess.run(
        [
            USER_PYTHON,
            "-I",
            "-c",
            "import json,sys; print(json.dumps([p for p in sys.path "
            "if p.endswith(('site-packages', 'dist-packages'))]))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return USER_PYTHON, json.loads(result.stdout)


@pytest.mark.parametrize("entry", ["worker", "bridge_runner"])
@pytest.mark.parametrize("omit", [None, "executionfact.py", "figsession.py"])
def test_packaged_engine_sources_execute_without_checkout_fallback(
    tmp_path, _scientific_interpreter, entry, omit
):
    """Cold artifact-shaped execution, including phase-one and phase-two mutations.

    This is the spec's actual source datas, not a copy of the engine directory.
    It exercises the separate scientific process, not a PyInstaller bootloader
    or the target-platform native libraries (those remain the exe smoke jobs).
    """
    internal = tmp_path / "dist" / "_internal"
    _stage_engine_sources(internal)
    engine = internal / "tavotto" / "engine"
    if omit:
        assert (engine / omit).is_file(), "mutation must remove a genuinely shipped module"
        (engine / omit).unlink()
    project = tmp_path / "project"
    project.mkdir()
    script = project / "figure.py"
    script.write_text(
        "import matplotlib\nmatplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "fig, ax = plt.subplots(figsize=(2, 1))\n"
        "ax.plot([0, 1], [1, 0])\nfig.savefig('Packaged.pdf')\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir()
    python, dependencies = _scientific_interpreter
    # No site initialization, repository path, or installed Tavotto fallback.
    # The private namespace must resolve exclusively to the staged source datas.
    bootstrap = dedent(
        f"""\
        import importlib.abc, runpy, sys
        from pathlib import Path
        sys.path.extend({dependencies!r})
        class NoInstalledTavotto(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname == 'tavotto' or fullname.startswith('tavotto.'):
                    raise ModuleNotFoundError('installed Tavotto fallback forbidden')
        sys.meta_path.insert(0, NoInstalledTavotto())
        assert {str(REPO / "src")!r} not in sys.path
        sys.argv = sys.argv[1:]
        try:
            runpy.run_path(sys.argv[0], run_name='__main__')
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise
        loaded = {{name: mod for name, mod in sys.modules.items()
                  if name.startswith('tavotto_bridge_runtime.')}}
        assert 'tavotto_bridge_runtime.executionfact' in loaded
        assert 'tavotto_bridge_runtime.figsession' in loaded
        for mod in loaded.values():
            assert Path(mod.__file__).resolve().parent == Path({str(engine)!r})
        """
    )
    command = [python, "-I", "-S", "-B", "-c", bootstrap, str(engine / f"{entry}.py")]
    report = tmp_path / "report.json"
    if entry == "worker":
        command += [
            "--script",
            str(script),
            "--figures-dir",
            str(project),
            "--out-dir",
            str(out),
            "--sandbox",
            str(tmp_path / "sandbox"),
            "--entry",
            "__main__",
        ]
        requests = [
            {"cmd": "build", "payload": {"execution_watch": "1" * 32}},
            {
                "cmd": "export",
                "stem": "Packaged",
                "payload": {
                    "path": str(out / "pair.pdf"),
                    "format": "pdf",
                    "svg_path": str(out / "pair.svg"),
                    "require_built": True,
                },
            },
        ]
        wire = "".join(
            json.dumps({"protocol_version": 1, "request_id": str(i), **request}) + "\n"
            for i, request in enumerate(requests)
        )
    else:
        command += [
            "--target-kind",
            "script",
            "--target",
            str(script),
            "--out-dir",
            str(out),
            "--report",
            str(report),
            "--",
        ]
        wire = ""
    result = subprocess.run(
        command,
        input=wire,
        cwd=project,
        env={**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "MPLBACKEND": "Agg"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if omit:
        assert result.returncode != 0, result.stdout
        assert "ModuleNotFoundError" in result.stderr and omit[:-3] in result.stderr
        return
    assert result.returncode == 0, result.stderr
    if entry == "worker":
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(responses) == 2 and all(r["ok"] for r in responses), responses
        assert re.fullmatch(r"[0-9a-f]{48}", responses[0]["execution_id"])
        assert responses[1]["svg"]["path"] == str(out / "pair.svg")
        assert (out / "pair.pdf").read_bytes().startswith(b"%PDF-")
        assert b"<svg" in (out / "pair.svg").read_bytes()
    else:
        facts = json.loads(report.read_text(encoding="utf-8"))
        assert facts["stems"] == ["Packaged"] and facts["script_error"] is None
        assert facts["tavotto_importable"] is False
        assert facts["owner_thread"] == facts["main_thread"]


def test_packaged_chart_page_binds_from_spec_sources(tmp_path, _scientific_interpreter):
    """只导入 chartpage 看不到读取 SVG 物理尺寸时才会用到的模块。"""
    from test_chart_native import setup_chart

    internal = tmp_path / "_internal"
    _stage_engine_sources(internal, include_chart=True)
    source, model, binding, _ = setup_chart()
    python, dependencies = _scientific_interpreter
    bootstrap = dedent(
        f"""\
        import hashlib, json, sys
        from pathlib import Path
        from xml.etree import ElementTree as ET

        internal = Path({str(internal)!r}).resolve()
        sys.path.extend([str(internal), *{dependencies!r}])
        from tavotto.engine import chartpage

        assert Path(chartpage.__file__).resolve() == internal / "tavotto/engine/chartpage.py"
        source, model, entries = json.load(sys.stdin)
        svg, chart, _, _ = chartpage.bound_page(
            ET.fromstring(source), model["engine"], model["axes"], model["series"],
            model["dataset"], entries, [], [],
        )
        assert chart["binding"]["entries"] == entries
        assert chart["binding"]["scene_digest"] == hashlib.sha256(svg).hexdigest()
        """
    )
    subprocess.run(
        [python, "-I", "-S", "-B", "-c", bootstrap],
        cwd=tmp_path,
        input=json.dumps([source.decode("utf-8"), model, binding["entries"]]),
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    "case, omit_source",
    [
        ("computed", None),
        ("missing-wire", "engine/chartwire.py"),
        ("missing-fields", "engine/chartfields.py"),
        ("missing-package", "__init__.py"),
        ("origin-polar", None),
        ("origin-dual-x", None),
        ("origin-spatial", None),
        ("origin-spatial-volume", None),
        ("origin-surface", None),
    ],
)
def test_packaged_fixed_chart_renders_from_spec_sources(
    tmp_path, _scientific_interpreter, case, omit_source
):
    """chart 子进程是**另一个真解释器**按路径读 spec 的 datas，不是 PYZ。

    `windows-exe-smoke` 抓到过整条闭包没进包：`worker.py` 的 chart 任务写的是
    `from tavotto.engine import chartwire, svgchart`，那两个模块内部又全是绝对包
    import（`from tavotto import __version__`、`from tavotto.svgcoord import …`、
    `from tavotto.rendercore.epscontainer import …`）。漏任何一个的表现都只在冻结
    产物里出现：`cannot import name 'chartwire' from 'tavotto.engine'
    (unknown location)`——`(unknown location)` 就是命名空间包，说明连
    `tavotto/__init__.py` 都没进包。源码模式一切正常，所以只有真起一个外部解释器、
    真按 datas 铺树才抓得到。

    `omit_source` 是反证侧：删掉 chartwire / chartfields / 包骨架之后必须真红，且错误里点到它。
    """
    from tavotto.engine import chartprofile
    from test_chart_native import setup_chart

    internal = tmp_path / "_internal"
    _stage_engine_sources(internal, include_chart=True)
    engine = internal / "tavotto" / "engine"
    if omit_source:
        victim = internal / "tavotto" / omit_source
        assert victim.is_file(), "mutation must remove a genuinely shipped file"
        victim.unlink()

    _, model, _, frame = setup_chart()
    request = {
        "protocol_version": 1,
        "request_id": "chart",
        "cmd": "chart",
        "payload": {
            "model": model,
            "frame": frame,
            "render_profile": chartprofile.COMPLETE_PROFILE,
        },
    }
    if case.startswith("origin-"):
        from tavotto import app, svgscene
        from tavotto.engine import originchart

        fixture = {
            "origin-polar": "pColormapLine",
            "origin-dual-x": "YSharedDoubleX",
            "origin-spatial": "glStackedLineSymb",
            "origin-spatial-volume": "glStackedLineSymb",
            "origin-surface": "RaisedReliefMap",
        }[case]
        raw = (REPO / "tests/fixtures/origin/originlab" / (fixture + ".opju")).read_bytes()
        source, chart, patches, _ = originchart.import_page(raw, model["engine"])
        if case == "origin-spatial-volume":
            chart["model"]["axes"][0]["depth_projection"]["camera"]["clip_volume"] = [[0, 1]] * 3
        if case.startswith("origin-spatial"):
            view = {"elev": 8, "azim": 40, "roll": 15}
            patches = [*patches, *(dict(gid="axes_0", prop=k, value=v) for k, v in view.items())]
        if case == "origin-dual-x":
            # A scripted caption loads the native text parser inside the external worker.
            chart["model"]["texts"][0]["text"] = r"X\-(2)"
            patches = [*patches, dict(gid="fig.texts_0", prop="text", value=r"X$_{3}$")]
        request["payload"].update(
            model=chart["model"],
            frame=app._chart_source_frame(source, svgscene.scene_inventory(source)),
            render_profile=chartprofile.NATIVE_PROFILE,
            patches=patches,
            legend=chart["binding"].get("legend", []),
        )
    python, dependencies = _scientific_interpreter
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    # `runpy` 跑的是铺好的 worker.py，`sys.argv[0]` 因此与 co_filename 同源；
    # 断言 `tavotto` 解析到铺出来的那一份，而不是本机装的 / 仓库里的。
    bootstrap = dedent(
        f"""\
        import runpy, sys
        from pathlib import Path
        sys.path.extend({dependencies!r})
        sys.argv = sys.argv[1:]
        runpy.run_path(sys.argv[0], run_name='__main__')
        loaded = sys.modules['tavotto']
        assert Path(loaded.__file__).resolve() == Path({str(internal / "tavotto" / "__init__.py")!r}), loaded.__file__
        """
    )
    result = subprocess.run(
        [
            python,
            "-I",
            "-S",
            "-B",
            "-c",
            bootstrap,
            str(engine / "worker.py"),
            "--task",
            "chart",
            "--figures-dir",
            str(tmp_path),
            "--out-dir",
            str(tmp_path / "out"),
            "--sandbox",
            str(sandbox),
        ],
        input=json.dumps(request) + "\n",
        cwd=tmp_path,
        env={**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "MPLBACKEND": "Agg"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    if omit_source:
        # worker 把 import 失败折成一条协议响应（不是进程崩溃），所以判据落在
        # 「`ok` 为假、且消息点到被删的那个名字」上，与冒烟腿看到的形态一致。
        expected = {
            "engine/chartwire.py": "chartwire",
            "engine/chartfields.py": "chartfields",
            "__init__.py": "tavotto",
        }[omit_source]
        reply = json.loads(result.stdout)
        assert reply["ok"] is False, reply
        message = reply["error"]["message"]
        assert expected in message, message
        return
    assert result.returncode == 0, result.stderr
    reply = json.loads(result.stdout)
    assert reply["ok"], reply
    assert reply["fragment_b64"]
    if case.startswith("origin-"):
        gids = {e["gid"] for e in reply["manifest"]["elements"]}
        if case == "origin-polar":
            assert {"axes_0.collections_0", "axes_0.yticks", "axes_1.colorbar"} <= gids
        elif case == "origin-surface":
            assert {"axes_0.images_0", "axes_1.colorbar"} <= gids
        elif case == "origin-dual-x":
            assert {"axes_0.lines_0", "axes_0.xticks", "axes_1.xticks", "fig.texts_0"} <= gids
            svg = ET.fromstring(base64.b64decode(reply["fragment_b64"]))
            spans = svg.findall(".//*[@id='fig.texts_0']//{*}tspan")
            assert [t.text for t in spans] == ["X", "3"]
        elif case.startswith("origin-spatial"):
            assert {"axes_0.lines_1", "axes_0.errorbar_0"} <= gids
            owner = "axes_0.lines_1"
            assert owner + ".symbols_1" in reply["svg_members"][owner]
    else:
        assert reply["manifest"]["render_frame"]["edit_basis"] == "source-viewport-pt"


def test_spec_ships_every_backend_the_contract_layer_can_select():
    """契约层 `pdfbackend/__init__.py` 用 importlib **按名字**装载后端实现（U08，ADR 0067）——
    PyInstaller 的静态分析看不见这条边，冻结产物里就没有那个模块；源码模式下 `import_module`
    照样找得到，所以 PR 级 pytest 全绿、只有 macOS / Windows 的冒烟腿红：`probe_asset` 一调就
    `ModuleNotFoundError: No module named 'tavotto.pdfbackend.pymupdf_backend'`、「示例项目里一个
    面板都没扫到」（2026-09-22 #476 run 35678017969）。

    上一条只算 worker 的平铺闭包，看不见 Flask 侧的动态委托——这一条钉住：**契约层能选到的每个
    后端实现模块都得在 spec 的 hiddenimports 里**，而且清单取自契约层自己的 `_IMPL_MODULES`
    （spec 里不许抄第二份：U10 删旧后端时两边才不会分叉——今天闭集只剩 `rendercore/facade.py`，
    ADR 0072）。每个目标还得在干净解释器里真 import 得到（清单指着一个不存在的模块，PyInstaller
    只会警告一句然后照常出一个坏包）。反向：退役的 `pymupdf_backend` 既不在表里也不在 spec 里
    （模块已删，hidden import 残留 = 打包机上找不到模块）。产物级证据不在这里：ci.yml 的
    windows-exe-smoke / macos-app-smoke 用 `smoke_app.py --exe` 让冻结产物走 `/api/render` + 导出
    （都经 `_impl()`），再 `retirement_scan.py --dist` 扫它。
    """
    import subprocess

    from tavotto import pdfbackend

    impls = sorted(pdfbackend._IMPL_MODULES.values())
    assert impls == ["tavotto.rendercore.facade"], impls
    assert set(pdfbackend._IMPL_MODULES) == set(pdfbackend.BACKENDS)
    assert not (set(pdfbackend.BACKEND_RETIRED) & set(pdfbackend._IMPL_MODULES)), (
        "退役名不能再指向实现"
    )
    spec = (REPO / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    # spec 从契约层取清单并铺进 hiddenimports，不手写模块名
    assert "_pdfbackend._IMPL_MODULES.values()" in spec and "*BACKEND_IMPLS," in spec, (
        "packaging/tavotto.spec 的 hiddenimports 必须铺进契约层 _IMPL_MODULES 的全部实现模块"
    )
    for m in impls:
        assert f'"{m}"' not in spec, f"spec 里手写了 {m}——清单只许从契约层取"
    assert "pymupdf_backend" not in spec, "退役模块的 hidden import 要随模块一起删"
    # 目标模块在干净进程里 import 得到（-I：不带当前目录 / 用户站点 / PYTHONPATH，仓库 src 显式插进 sys.path）
    for m in impls:
        code = f"import sys; sys.path.insert(0, {str(REPO / 'src')!r}); import importlib; importlib.import_module({m!r})"
        proc = subprocess.run(
            [sys.executable, "-I", "-c", code],
            env={"PATH": os.environ.get("PATH", "")},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        assert proc.returncode == 0, f"{m} 在干净解释器里 import 不到：{proc.stderr[-600:]}"


def test_worker_side_modules_compile_without_escape_warnings():
    """执行侧源码在**完整** Python 上编译时不许有「无效转义」警告。

    内置 runtime 读的是预编译 .pyc，看不到它；用户自己的 Conda / venv 是从源码
    编译的，3.12+ 把 `"\\o"` 这类无效转义报成 SyntaxWarning——它打在 stderr 重配成
    UTF-8 **之前**，于是 worker.log 开头多出一行乱码（issue #435 用户截图第一行
    就是 `manifest.py:1523: SyntaxWarning: invalid escape sequence '\\o'`），而
    CPython 早晚会把它升成 SyntaxError。3.10 / 3.11 上同一件事是 DeprecationWarning，
    两类都记。
    """
    import warnings

    engine = REPO / "src" / "tavotto" / "engine"
    offenders = []
    for path in sorted(engine.glob("*.py")):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        for w in caught:
            if issubclass(w.category, (SyntaxWarning, DeprecationWarning)):
                offenders.append(f"{path.name}:{w.lineno}: {w.message}")
    assert not offenders, "\n".join(offenders)


def test_release_chain_refuses_to_ship_without_the_runtime():
    """漏了 runtime 照样能编出安装包，而那个包只有到了用户手里才暴露问题。

    **两个平台**都由发行工作流扛：构建 sidecar 时开 TAVOTTO_REQUIRE_RUNTIME
    （spec 当场失败），安装包经 tauri.conf.json 的 bundle.resources 把整个
    sidecar 目录（含 _internal/runtime）收走，打完还要过
    `--expect-source bundled --expect-runtime` 的真渲染冒烟。
    """
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    assert "TAVOTTO_REQUIRE_RUNTIME" in wf, "构建必须能把「必须带 runtime」打开"
    assert "--expect-source bundled" in wf, "打包后必须断言渲染真的走了内置 runtime"
    assert "--expect-runtime" in wf, "还要断言 runtime 本身 expected + valid"
    conf = (REPO / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    assert "../dist/Tavotto" in conf, "NSIS/.app 必须把整个 sidecar 目录作为资源收走"


def test_macos_ci_no_longer_fakes_a_worker_env():
    """macOS 这条腿曾经现建一个 worker-env 再设 TAVOTTO_WORKER_PYTHON。

    代价是整条门禁失去意义：借来的解释器让冒烟一路绿灯，而「内置 runtime
    根本没打进安装包」这件事没有任何一处会发现——那正是用户装完打不开图的原因。
    这条用例盯着它别被人「顺手加回来」。
    """
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    assert "TAVOTTO_WORKER_PYTHON=" not in wf, (
        "发行冒烟不许借用外部解释器——那会让「runtime 没打进去」全程绿灯"
    )
    assert "python -m venv worker-env" not in wf


def test_orphan_check_does_not_rely_on_a_dead_parent_pid():
    """孤儿 worker 的检测不许再用 `pgrep -P <sidecar pid>`。

    那条断言恒真：进程一终止，它还活着的子进程立刻被重新挂到 init/launchd
    （PID 1）名下——PPID 在父进程死亡的那一刻就变了，而这段检查恰恰跑在
    「已确认 sidecar 退出」之后。于是不管有没有真的泄漏，都查不到任何东西，
    `ok("无孤儿子进程")` 照打。**空转的门禁比没有门禁更坏**：它还在报平安。
    正确做法是按命令行内容做全局扫描（`smoke_app._leftover_workers`），
    两个冒烟脚本共用同一把尺。
    """
    src = (REPO / "scripts" / "smoke_desktop.py").read_text(encoding="utf-8")
    # 只盯**调用形态**（argv 列表里的 "pgrep"），别把解释这件事的注释也判红
    assert '"pgrep"' not in src, "父进程已退出时按 PPID 查孤儿必然一无所获——这条断言恒真"
    # 两条判据缺一不可：pid 快照精确（连没有命令行特征的 tavotto-workerd 也
    # 盖得住），命令行扫描兜住父子关系没记全的那些
    assert "_descendants(proc.pid)" in src, "退出前要把后代 pid 快照下来"
    assert "_leftover_workers" in src, "还要按命令行内容做一次全局扫描"


def test_macos_release_signs_and_verifies_every_nested_macho():
    """`--deep` 签不到 Resources 里的内置 runtime（500+ 个 .so）：它们不被
    识别为嵌套代码。漏签的表现是公证 Invalid，或者更坏——公证过了但
    Gatekeeper 在用户机器上拦下某个 .so。"""
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    assert "codesign_macos.py sign" in wf
    assert "codesign_macos.py verify" in wf
    assert "--expect-arch" in wf, "还要核对架构：混进另一个架构的 .so 签名照样能过"


def _release_signing_gate() -> str:
    """desktop-tauri.yml 里那一步「发行签名门禁」的正文。"""
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    assert "发行签名门禁" in wf, "签名门禁整个不见了"
    step = wf.split("发行签名门禁", 1)[1].split("\n      - name:", 1)[0]
    assert "IS_RELEASE_BUILD" in step, "门禁必须只对发行构建生效"
    return step


def test_release_signing_gate_requires_updater_and_macos_credentials():
    """Authenticode 改为独立 fail-closed 分支，不放松更新包与 macOS 的硬要求。"""
    step = _release_signing_gate()
    hard = [ln.strip() for ln in step.splitlines() if "missing+=" in ln]
    joined = "\n".join(hard)
    for cred in (
        "TAURI_SIGNING_PRIVATE_KEY",
        "MACOS_CERTIFICATE",
        "MACOS_SIGN_IDENTITY",
        "APPLE_ID",
    ):
        assert cred in joined, f"{cred} 不再让发行构建失败——门禁被掏空了"


@pytest.fixture
def run_release_signing_gate(tmp_path):
    """在隔离 Bash 进程里执行 workflow 原始门禁；只用假值，不签名、不联网。

    判据主语：该步在给定平台 / 发行标记 / 凭据状态下的退出码与实际摘要。
    只识别本 workflow 的 run: | + env: 缩进形状；形状变化时当场失败。
    """
    step = _release_signing_gate()
    match = re.search(r"(?ms)^        run: \|\n(.*?)^        env:", step)
    assert match, "签名门禁的 Bash 正文未找到"
    script = dedent(match.group(1))
    bash = shutil.which("bash")
    if os.name == "nt":
        git_exe = shutil.which("git")
        assert git_exe, "Windows 签名门禁合同需要 Git for Windows"
        candidates = [parent / "bin" / "bash.exe" for parent in Path(git_exe).parents]
        bash = next((str(path) for path in candidates if path.is_file()), bash)
    assert bash, "签名门禁行为合同需要 Bash（Windows 使用 Git for Windows）"

    def run(**overrides):
        # 不继承真实签名凭据、BASH_ENV 或 shell 启动配置；PATH 只用于定位系统命令。
        env = {
            "PATH": os.environ.get("PATH", ""),
            "IS_RELEASE_BUILD": "1",
            "RUNNER_OS": "Windows",
            "CERTUM_SIGNING_ENABLED_VAR": "true",
            "TAURI_SIGNING_PRIVATE_KEY": "fixture-updater-key",
            "MACOS_CERTIFICATE": "fixture-certificate",
            "MACOS_SIGN_IDENTITY": "fixture-identity",
            "APPLE_ID": "fixture@example.invalid",
            "GITHUB_STEP_SUMMARY": "summary.md",
        }
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        env.update(overrides)
        result = subprocess.run(
            [bash, "--noprofile", "--norc", "-c", script],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        summary = tmp_path / "summary.md"
        return result, summary.read_text(encoding="utf-8") if summary.exists() else ""

    return run


@pytest.mark.parametrize("enabled", ["", "false", "TRUE"])
def test_unsigned_windows_release_is_fail_closed(run_release_signing_gate, enabled):
    """更新器密钥齐全时也必须因 Certum 签名未使能独立失败，不能借 missing 块的 exit。"""
    result, summary = run_release_signing_gate(CERTUM_SIGNING_ENABLED_VAR=enabled)
    assert result.returncode != 0, result.stdout + result.stderr
    assert "::error" in result.stdout
    assert "::warning" not in result.stdout
    assert "已拦停" in summary and "Authenticode" in summary


@pytest.mark.parametrize(
    ("waiver", "tag"),
    [("", "v0.19.0"), ("v0.18.0", "v0.19.0"), ("v0.19.0", ""), ("", "")],
)
def test_unsigned_waiver_must_name_this_exact_tag(run_release_signing_gate, waiver, tag):
    """豁免只认点名的这一个 tag：空、旧版本号、读不到 RELEASE_TAG 都照样拦停。"""
    result, summary = run_release_signing_gate(
        CERTUM_SIGNING_ENABLED_VAR="", WINDOWS_UNSIGNED_WAIVER_TAG=waiver, RELEASE_TAG=tag
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert "已拦停" in summary


def test_unsigned_waiver_for_this_tag_passes_with_warning(run_release_signing_gate):
    result, summary = run_release_signing_gate(
        CERTUM_SIGNING_ENABLED_VAR="", WINDOWS_UNSIGNED_WAIVER_TAG="v0.19.0", RELEASE_TAG="v0.19.0"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "::warning" in result.stdout and "::error" not in result.stdout
    assert "维护者豁免" in summary and "v0.19.0" in summary


def test_unsigned_waiver_does_not_relax_updater_key(run_release_signing_gate):
    """豁免只管 Authenticode：缺 minisign 更新包密钥照样失败。"""
    result, _ = run_release_signing_gate(
        CERTUM_SIGNING_ENABLED_VAR="",
        WINDOWS_UNSIGNED_WAIVER_TAG="v0.19.0",
        RELEASE_TAG="v0.19.0",
        TAURI_SIGNING_PRIVATE_KEY="",
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert "TAURI_SIGNING_PRIVATE_KEY" in result.stdout


@pytest.mark.parametrize("platform", ["Windows", "macOS"])
def test_non_release_signing_gate_allows_unsigned_trials(run_release_signing_gate, platform):
    result, summary = run_release_signing_gate(
        IS_RELEASE_BUILD="0",
        RUNNER_OS=platform,
        CERTUM_SIGNING_ENABLED_VAR="",
        TAURI_SIGNING_PRIVATE_KEY="",
        MACOS_CERTIFICATE="",
        MACOS_SIGN_IDENTITY="",
        APPLE_ID="",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "非发行构建" in result.stdout
    assert not summary


@pytest.mark.parametrize("platform", ["Windows", "macOS"])
def test_release_signing_gate_accepts_complete_credentials(run_release_signing_gate, platform):
    # macOS 不依赖 Certum；Windows 的 true 只表示凭据门通过，最终签名仍另验。
    result, _ = run_release_signing_gate(
        RUNNER_OS=platform, CERTUM_SIGNING_ENABLED_VAR="true" if platform == "Windows" else ""
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("platform", "credential"),
    [
        ("Windows", "TAURI_SIGNING_PRIVATE_KEY"),
        ("macOS", "TAURI_SIGNING_PRIVATE_KEY"),
        ("macOS", "MACOS_CERTIFICATE"),
        ("macOS", "MACOS_SIGN_IDENTITY"),
        ("macOS", "APPLE_ID"),
    ],
)
def test_release_signing_gate_rejects_missing_credentials(
    run_release_signing_gate, platform, credential
):
    result, _ = run_release_signing_gate(RUNNER_OS=platform, **{credential: ""})
    assert result.returncode != 0, result.stdout + result.stderr
    assert credential in result.stdout and "::error" in result.stdout


def test_late_unsigned_windows_gate_only_blocks_releases():
    """晚期 PowerShell 防线不能把前面明确允许的手动试构建再拦掉。"""
    wf = (REPO / ".github" / "workflows" / "desktop-tauri.yml").read_text(encoding="utf-8")
    steps = wf.split("\n      - name:")
    matches = [step for step in steps if step.startswith(" 未签名即拦停（fail-closed）\n")]
    assert len(matches) == 1
    step = matches[0]
    condition = re.search(r"(?m)^        if: (.+)$", step)
    assert condition and condition.group(1) == (
        "runner.os == 'Windows' && vars.CERTUM_SIGNING_ENABLED != 'true' && env.IS_RELEASE_BUILD == '1'"
        " && vars.WINDOWS_UNSIGNED_WAIVER_TAG != env.RELEASE_TAG"
    )
    assert re.search(r"(?m)^        shell: pwsh$", step)
    assert re.search(r"(?m)^        run: throw ", step)


# ---------------- 真产物（构建过才跑）------------------------------------------
RUNTIME_DIR = REPO / "runtime"
_has_runtime = (RUNTIME_DIR / brt.MANIFEST_NAME).is_file()


@pytest.mark.skipif(
    not _has_runtime, reason="本机没构建过 runtime（跑 scripts/build_worker_runtime.py）"
)
def test_built_runtime_ships_licences_and_notices():
    """AGPL 的项目分发别人的二进制，许可证义务是硬的：BSD/MIT/HPND/Apache-2.0
    全都要求随分发附带版权声明。用户装到的是我们打的包，义务落在我们身上。"""
    lic = RUNTIME_DIR / "licenses"
    assert lic.is_dir(), "构建产物里必须有 licenses/"
    notices = lic / "THIRD-PARTY-NOTICES.md"
    assert notices.is_file(), "必须有一份索引（NOTICE）"
    text = notices.read_text(encoding="utf-8")
    assert "CPython" in text
    for pkg in PROMISED:
        assert pkg.lower() in text.lower(), f"NOTICE 里没有 {pkg}"
    assert (lic / "cpython").is_dir()


@pytest.mark.skipif(not _has_runtime, reason="本机没构建过 runtime")
def test_built_runtime_manifest_passes_its_own_gate():
    """构建脚本产出的东西，必须过构建脚本自己的验收（本机同平台同架构）。"""
    info = brt.check_runtime_dir(RUNTIME_DIR / brt.MANIFEST_NAME, require_smoke=False)
    assert info["packages"]["matplotlib"]
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    target = lock["targets"][info["target"]]
    assert info["packages"] == dict(sorted(target["packages"].items())), (
        "产物里的版本与锁文件对不上——锁文件改过但没重新构建？"
    )


@pytest.mark.skipif(not _has_runtime, reason="本机没构建过 runtime")
def test_built_runtime_is_usable_by_the_engine_and_really_renders():
    """**不是「文件存在」测试**：真去起那个解释器，import 整套科学栈，
    再画一张 PDF 出来。

    「装完了但用不了」是最难查的一档（缺 VC 运行库、某个 .so 没签名被
    Gatekeeper 拦下），只看清单说装了什么不算数。
    """
    import subprocess

    from tavotto.engine import runtime

    st = runtime.status()
    assert st["valid"] is True, f"engine 认为这份 runtime 不可用: {st}"
    py = st["python"]

    got = runtime.probe_packages(
        py, ["numpy", "matplotlib", "pandas", "scipy", "seaborn", "PIL"], bundled=True
    )
    missing = [n for n, v in got.items() if not v]
    assert not missing, f"这些包 import 不到: {missing}"

    code = (
        "import matplotlib; matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt, numpy as np, seaborn as sns\n"
        "fig, ax = plt.subplots()\n"
        "sns.lineplot(x=np.arange(5.0), y=np.arange(5.0) ** 2, ax=ax)\n"
        "import io; b = io.BytesIO(); fig.savefig(b, format='pdf')\n"
        "assert b.getbuffer().nbytes > 500\n"
        "print('render-ok')\n"
    )
    proc = subprocess.run(
        [py, *runtime.child_args(), "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        env=runtime.child_env(),
    )
    assert "render-ok" in proc.stdout, f"真实渲染失败：\n{proc.stderr[-2000:]}"


@pytest.mark.skipif(not _has_runtime, reason="本机没构建过 runtime")
def test_built_runtime_does_not_write_into_itself_while_rendering():
    """安装目录（Program Files / 签过名的 .app）一个字节都不许写。

    macOS 上后果更硬：往签过名的 .app 里写 `__pycache__` 当场破坏代码签名，
    用户下次启动看到的是「应用已损坏」。
    """
    import subprocess

    from tavotto.engine import runtime

    before = {p for p in RUNTIME_DIR.rglob("*") if p.is_file()}
    py = runtime.status()["python"]
    code = (
        "import matplotlib; matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt, pandas, scipy\n"
        "plt.subplots()\nprint('ok')\n"
    )
    subprocess.run(
        [py, *runtime.child_args(), "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        env=runtime.child_env(),
    )
    after = {p for p in RUNTIME_DIR.rglob("*") if p.is_file()}
    created = after - before
    assert not created, f"渲染往安装目录里写了东西: {sorted(created)[:10]}"


_CHILD_PIPE_PROBE = r"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("tavotto_entry", sys.argv[1])
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
# 模拟 Windows 上 console=False 的 Tavotto.exe：bootloader 把三个标准流都设成 None
sys.stdin = sys.stdout = sys.stderr = None
if sys.argv[2] == "reopen":
    entry._reopen_child_pipes()
# render child 的用法：按字节读 stdin 的一行、按字节写 stdout
line = sys.stdin.buffer.readline()
sys.stdout.buffer.write(b"echo:" + line)
sys.stdout.flush()
"""


@pytest.mark.parametrize("mode", ["reopen", "no-reopen"])
def test_render_child_gets_real_pipes_even_when_the_gui_exe_has_none(mode):
    """Codex #539：Windows 的 console=False 冻结 exe 里 sys.stdin / stdout 是 None，render child 以同一个 exe
    自起时，入口必须按 fd 把父进程给的管道重新包成流——否则 child 一碰 `sys.stdout.buffer` 就崩，桌面版的预览
    与导出全报 `render_child_died`。`no-reopen` 是活的尺子：不重新打开时这条路确实走不通。"""
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_PIPE_PROBE, str(REPO / "packaging" / "entry.py"), mode],
        input=b'{"op":"ping"}\n',
        capture_output=True,
        timeout=60,
    )
    if mode == "reopen":
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout == b'echo:{"op":"ping"}\n'
    else:
        assert proc.returncode != 0 and proc.stdout == b""


def test_reopen_child_pipes_leaves_existing_streams_alone(monkeypatch):
    """有真终端 / 流本来就在的（源码模式、console=True 的 tavotto-cli），一个都不换。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("tavotto_entry", REPO / "packaging" / "entry.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    before = (sys.stdin, sys.stdout, sys.stderr)
    entry._reopen_child_pipes()
    assert (sys.stdin, sys.stdout, sys.stderr) == before
    assert (
        "_reopen_child_pipes()"
        in (REPO / "packaging" / "entry.py")
        .read_text(encoding="utf-8")
        .split("if sys.argv[1:2] == [RENDER_CHILD_FLAG]:", 1)[1]
        .split("from tavotto.rendercore import renderchild", 1)[0]
    ), "render child 分支里必须先重新打开管道"
