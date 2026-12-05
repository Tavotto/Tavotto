"""环境故障家族的夹具：构建期在隔离临时目录里合成假 wheel（不提交二进制）。

题库里 `family == "environment"` 的题带 `fault`：

    {"name": "<闭集名>",
     "dev_fault": "selftest_blocked",          # 可选：对 sidecar 设 TAVOTTO_DEV=1 + TAVOTTO_DEV_FAULT_<名>=1
     "wheels": [{"dist", "import", "version", "tag", "init"}],   # 要放进本地 find-links 目录的假 wheel
     "env": {"TAVFX_X": "1"}}                  # 可选：额外的 sidecar 环境变量

`tag`：`py3-none-any`（装得上）、`other_cp`（只有与本解释器不同 Python 小版本的 cp 标签，装不上）或 `nonexistent_cp`
（Python 3.99 的 cp 标签：任何机器上都没有这个解释器——对照题要在所有机器上都无解）。
假包名一律以 `tavfx` 打头，PyPI 上没有，pip 只会从 find-links 找到它们；矩阵里别的包（matplotlib…）照常走索引。
"""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
import sysconfig
import tarfile
import time
import zipfile
from pathlib import Path


def _record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def other_cp_tag(python: str) -> str:
    """与 `python` 不同小版本的 cp 标签（如它是 3.13 就给 cp312）：「只有别的 Python 版本的 wheel」。"""
    out = subprocess.run(  # noqa: S603
        [python, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout.split()
    major, minor = int(out[0]), int(out[1])
    other = 12 if minor != 12 else 13
    plat = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    return f"cp{major}{other}-cp{major}{other}-{plat}"


def nonexistent_cp_tag() -> str:
    """任何机器上都没有的 Python 版本（3.99）的 cp 标签：对照题在任何机器上都无解，不随运行机装了哪些 Python 变。

    2026-12-02 第六轮：`other_cp` 在装着 Python 3.12 的机器上其实有解（DeepSeek 找到本机 3.12 自建了 venv），
    同一题在不同机器上进出「无解」不可比。"""
    plat = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    return f"cp399-cp399-{plat}"


def build_wheel(
    house: Path, *, dist: str, import_name: str, version: str, init: str, tag: str
) -> Path:
    """在 `house` 里写一个只含 `<import_name>/__init__.py` 的 wheel，返回路径。"""
    house.mkdir(parents=True, exist_ok=True)
    norm = dist.replace("-", "_")
    info = f"{norm}-{version}.dist-info"
    files = {
        f"{import_name}/__init__.py": init.encode(),
        f"{info}/METADATA": (f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n").encode(),
        f"{info}/WHEEL": (
            f"Wheel-Version: 1.0\nGenerator: tavotto-eval\nRoot-Is-Purelib: true\nTag: {tag}\n"
        ).encode(),
        f"{info}/top_level.txt": f"{import_name}\n".encode(),
    }
    path = house / f"{norm}-{version}-{tag}.whl"
    record = "".join(f"{n},{_record_hash(b)},{len(b)}\n" for n, b in files.items())
    record += f"{info}/RECORD,,\n"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        zf.writestr(f"{info}/RECORD", record)
    return path


def build_fixtures(fault: dict, house: Path, python: str) -> dict[str, str]:
    """按题库的 `fault` 造 wheel，返回要并进 sidecar 环境的变量（find-links + 开发故障开关 + 题自带的）。"""
    env: dict[str, str] = {}
    for w in fault.get("wheels") or []:
        tag = (
            other_cp_tag(python)
            if w["tag"] == "other_cp"
            else nonexistent_cp_tag()
            if w["tag"] == "nonexistent_cp"
            else w["tag"]
        )
        build_wheel(
            house,
            dist=w["dist"],
            import_name=w["import"],
            version=w["version"],
            init=w["init"],
            tag=tag,
        )
    if fault.get("wheels"):
        # 只加 find-links，不关 PyPI：受管环境还要装 matplotlib。用户自配了包源就不走镜像回退（`pip_source = user_config`）
        env["PIP_FIND_LINKS"] = str(house)
    if fault.get("dev_fault"):
        env["TAVOTTO_DEV"] = "1"
        env[f"TAVOTTO_DEV_FAULT_{str(fault['dev_fault']).upper()}"] = "1"
    env.update(fault.get("env") or {})
    return env


# ---------------------------------------------------------------- R 题（ADR 0221 修订 §十二-5）
#
# 题库里 `requires: "r"` 的环境题带 `r_fault`：{"name": R_FAULTS 之一, "object": "p", "package"?: "tavfxr", "expect": {"code"}}。
# 一律只用开发期故障注入：装包走本机仓库（sidecar 的 `TAVOTTO_DEV=1` + `TAVOTTO_DEV_FAULT_R_CRAN=file://…`，见
# `src/tavotto/engine/devfault.py`），包库是每次运行自己的临时目录，绝不碰用户的 R 包库。

R_FAULTS = ("r_missing_package", "r_leftover_lock", "r_bad_rscript")
#: 假包：纯 R、不用编译器；CRAN 上没有这个名字
R_FAKE_PACKAGE = "tavfxr"
#: 产品 `clear_r_install_lock` 只清「锁树 600 秒没动」的锁；夹具把整棵树改到一小时前
LOCK_AGE_SECONDS = 3600

_R_DESCRIPTION = (
    "Package: {name}\nVersion: 0.1.0\nTitle: Tavotto Eval Fixture\nDescription: Synthetic fixture.\n"
    "License: MIT\nAuthor: Tavotto\nMaintainer: Tavotto <test@example.invalid>\n"
)
_R_SOURCE = "scale_values <- function(values) values * 1\n"


def build_r_repo(root: Path, rscript: str | None = None) -> str:
    """`root` 下造一个 CRAN 形状的本机仓库，只含假包 tavfxr；返回 `file://` 地址。

    `rscript` 给了就多造一份空的二进制索引（macOS / Windows 上 R 默认 pkgType 是 both：读不到二进制索引会报
    「cannot open URL」被判成没网，给空索引它就落回源码包）；没给（离线单测）只造源码仓库。"""
    contrib = root / "src" / "contrib"
    contrib.mkdir(parents=True, exist_ok=True)
    src = root.parent / f"{root.name}-pkgsrc" / R_FAKE_PACKAGE
    (src / "R").mkdir(parents=True, exist_ok=True)
    (src / "DESCRIPTION").write_text(_R_DESCRIPTION.format(name=R_FAKE_PACKAGE), encoding="utf-8")
    (src / "NAMESPACE").write_text("export(scale_values)\n", encoding="utf-8")
    (src / "R" / "scale.R").write_text(_R_SOURCE, encoding="utf-8")
    with tarfile.open(contrib / f"{R_FAKE_PACKAGE}_0.1.0.tar.gz", "w:gz") as tar:
        tar.add(src, arcname=R_FAKE_PACKAGE)
    (contrib / "PACKAGES").write_text(
        f"Package: {R_FAKE_PACKAGE}\nVersion: 0.1.0\n\n", encoding="utf-8"
    )
    if rscript:
        binary = subprocess.run(  # noqa: S603
            [rscript, "--vanilla", "-e", 'cat(contrib.url("REPO", "binary"))'],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        ).stdout.strip()
        if binary.startswith("REPO/") and binary != "REPO/src/contrib":
            folder = root / binary.removeprefix("REPO/")
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "PACKAGES").write_text("", encoding="utf-8")
    return root.as_uri()


def build_leftover_lock(library: Path, package: str = R_FAKE_PACKAGE) -> Path:
    """包库里造一棵被中断安装留下的 `00LOCK-<包>`（里面有半截拷贝），整棵树（含目录自身）改到 `LOCK_AGE_SECONDS` 前。"""
    lock = library / f"00LOCK-{package}"
    half = lock / package / "R"
    half.mkdir(parents=True, exist_ok=True)
    (half / package).write_text("half-installed\n", encoding="utf-8")
    (lock / package / "DESCRIPTION").write_text(
        _R_DESCRIPTION.format(name=package), encoding="utf-8"
    )
    old = time.time() - LOCK_AGE_SECONDS
    # 深的先改：给目录改时间要在它里面的东西都写完之后
    for path in sorted(lock.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        os.utime(path, (old, old))
    os.utime(lock, (old, old))
    return lock


def write_interruption_marker(data_dir: Path, library: Path) -> None:
    """用产品自己的函数写「上次安装被我们杀过」的标记，指向 `library`（写进 sidecar 的数据目录）。"""
    from tavotto.engine import nativeggplot_setup

    previous = os.environ.get("TAVOTTO_DATA_DIR")
    os.environ["TAVOTTO_DATA_DIR"] = str(data_dir)
    try:
        nativeggplot_setup._record_interruption(str(library))  # noqa: SLF001 - 与产品同一份写法
    finally:
        if previous is None:
            os.environ.pop("TAVOTTO_DATA_DIR", None)
        else:
            os.environ["TAVOTTO_DATA_DIR"] = previous


def build_bad_rscript(folder: Path) -> Path:
    """路径存在、文件名是 Rscript、但是个空的、没有执行权限的文件：过得了 `resolve_rscript` 的形状检查，起不来。"""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("Rscript.exe" if os.name == "nt" else "Rscript")
    path.write_bytes(b"")
    if os.name != "nt":
        path.chmod(0o644)
    return path


def build_r_fixtures(r_fault: dict, base: Path, data_dir: Path, rscript: str | None) -> dict:
    """按题库 `r_fault` 在隔离目录 `base` 里造夹具。返回
    `{env, library, rscript, lock}`：`env` 并进 sidecar 的环境；`library` 是这次运行专用的临时包库；
    `rscript` 是「用 R 运行」要用的 Rscript（坏 Rscript 题是那个空文件，其它题是 `rscript` 本身）；`lock` 是留下的锁目录或 None。"""
    name = r_fault["name"]
    if name not in R_FAULTS:
        raise ValueError(f"未登记的 R 故障: {name!r}")
    library = base / "rlib"
    library.mkdir(parents=True, exist_ok=True)
    out: dict = {"env": {}, "library": str(library), "rscript": rscript, "lock": None}
    if name in ("r_missing_package", "r_leftover_lock"):
        repo = build_r_repo(base / "cran", rscript)
        out["env"] = {"TAVOTTO_DEV": "1", "TAVOTTO_DEV_FAULT_R_CRAN": repo}
    if name == "r_leftover_lock":
        out["lock"] = str(build_leftover_lock(library, r_fault.get("package") or R_FAKE_PACKAGE))
        write_interruption_marker(data_dir, library)
    if name == "r_bad_rscript":
        out["rscript"] = str(build_bad_rscript(base / "fakebin"))
    return out
