"""「用 R 运行」的两个准备步骤：识别脚本里的 ggplot 对象、安装缺的 R 包。

都经 `Rscript --vanilla` 跑**随应用发行的**脚本（`resources/native/`），用户的 R 脚本一行都不执行：

* 识别对象（`ggplot_find_objects.R`）：只 `parse()`，不 `eval()`；
* 安装包（`ggplot_install_packages.R`）：包名先过 CRAN 名正则，再当 argv 数据交给 R，不拼进 R 代码；
  装到用户自己的 R 包库（用户选了「R 包库目录」就装那里，否则 `R_LIBS_USER`，不存在就建），
  不碰系统库。联网只发生在用户点「安装这些包」那一刻；镜像按 `netregion.region_is_cn` 选。

纯标准库（Flask 父进程 import 链，见 `docs/rules/backend/process-boundaries.md`）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

from . import config, devfault, nativeggplot, netregion
from .runtime import CREATE_NO_WINDOW

FIND_OBJECTS = nativeggplot._RESOURCES / "ggplot_find_objects.R"
INSTALL_PACKAGES = nativeggplot._RESOURCES / "ggplot_install_packages.R"
CHECK_PACKAGES = nativeggplot._RESOURCES / "ggplot_check_packages.R"

#: 国内用清华 CRAN 镜像，其余用 R 官方云镜像。判据只在 `netregion.region_is_cn`。
CRAN_MIRROR_CN = "https://mirrors.tuna.tsinghua.edu.cn/CRAN/"
CRAN_MIRROR_GLOBAL = "https://cloud.r-project.org"

FIND_TIMEOUT_SECONDS = 20
#: Homebrew 的 R 默认从源码装（pkgType=source），要编译，ggplot2 全家桶动辄十几分钟。
INSTALL_TIMEOUT_SECONDS = 1800
CHECK_TIMEOUT_SECONDS = 60
#: 超时杀进程时记在 `config.data_dir()` 下的标记：哪个库、什么时候。
INTERRUPTED_MARKER = "r_install_interrupted.json"
MAX_PACKAGES = 10
#: 「用 R 运行」必需的 R 包：与 `ggplot_bridge.R` 的 `ggplot_missing_packages` 默认值同一份（`tests/test_fix_rtools.py` 对拍）
REQUIRED_PACKAGES = ("ggplot2", "svglite", "jsonlite")
#: CRAN 包名：字母开头、字母数字和点、不以点结尾、至少两个字符。
PACKAGE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9.]*[A-Za-z0-9]$")

ERROR_CODES = (
    "r_install_failed",
    "r_install_timeout",
    "r_install_offline",
    "r_package_unavailable",
    "r_script_unparsable",
    "r_setup_timeout",
    "r_packages_missing",
    "r_library_unavailable",
)

#: 「用 R 运行」里属于 **R 环境**（不是脚本本身）的失败码 → 允许随修复请求带的参数名（ADR 0221 修订 §十二-1）。
#: 界面上这些失败才给「让 AI 修复」（`web/src/components/NativeSessionCards.tsx` 的 `R_ENV_FAILURES`，严格同源，
#: `tests/test_fix_rtools.py` 对拍）；找不到对象、没画图、脚本解析不了是脚本的事，不在这里。
R_ENVIRONMENT_FAILURES: dict[str, tuple[str, ...]] = {
    "r_packages_missing": ("packages",),
    "r_package_missing": ("package",),
    "r_library_unavailable": (),
    "interpreter_not_executable": (),
    "r_install_failed": ("packages",),
    "r_install_timeout": ("packages",),
    "r_install_offline": (),
    "r_package_unavailable": ("packages",),
    "r_setup_timeout": (),
    #: 适配器打不开 Cairo PDF 设备（macOS 上多半缺 XQuartz）：`ggplot_bridge.R` 的设备检查发出
    "r_cairo_unavailable": (),
}


class SetupError(Exception):
    """带稳定码的失败；`params` 给前端文案占位用。"""

    def __init__(self, code: str, message: str, params: dict | None = None, **extra):
        super().__init__(message)
        self.code = code
        self.params = params or {}
        self.extra = extra
        self.notes: list[str] = []
        #: 装包：R 报的「顺带装的依赖」；`interrupted` = 被杀了、R 的输出没了
        self.dependencies: list[str] = []
        self.interrupted = False

    def payload(self) -> dict:
        return {"code": self.code, "error": str(self), "params": self.params, **self.extra}


def cran_mirror() -> str:
    # 仅开发：评测的 R 题把 CRAN 换成本机仓库（`TAVOTTO_DEV=1` 且点名变量才生效，见 devfault）
    dev = devfault.value(devfault.FAULT_R_CRAN)
    if dev:
        return dev
    return CRAN_MIRROR_CN if netregion.region_is_cn() else CRAN_MIRROR_GLOBAL


def validate_packages(value: object) -> list[str]:
    """1 到 10 个、逐个过 CRAN 名正则、去重保序；否则 `ValueError`（调用方回 400）。"""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_PACKAGES:
        raise ValueError(f"Give 1 to {MAX_PACKAGES} R package names.")
    out: list[str] = []
    for name in value:
        if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name):
            raise ValueError("Invalid R package name.")
        if name not in out:
            out.append(name)
    return out


def _kill_tree(process: subprocess.Popen) -> None:
    """连同它起的子进程（R CMD INSTALL、编译器）一起结束。"""
    if os.name == "nt":
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # noqa: S603, S607 - 固定命令，参数是我们自己的 pid
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=15,
                check=False,
            )
        with suppress(OSError):
            process.kill()
    else:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)


def _run(
    command: list[str],
    cwd: Path | None,
    timeout: int,
    cancel: threading.Event | None = None,
) -> str | None:
    """跑一条 R 命令，返回 stdout 文本；超时或 `cancel` 被置位（修复会话被停止）时连同子进程杀掉，返回 None。"""
    process = subprocess.Popen(  # noqa: S603 - Rscript was validated by `resolve_rscript`
        command,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
        start_new_session=os.name != "nt",
    )
    deadline = time.monotonic() + timeout
    try:
        while True:
            left = deadline - time.monotonic()
            try:
                out, _ = process.communicate(timeout=max(0.05, min(1.0, left)))
                break
            except subprocess.TimeoutExpired:
                if left <= 0 or (cancel is not None and cancel.is_set()):
                    _kill_tree(process)
                    process.communicate()
                    return None
    finally:
        if os.name != "nt":
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
    return out.decode("utf-8", errors="replace")


def _lines(text: str, tag: str) -> list[list[str]]:
    return [line.split("\t") for line in text.splitlines() if line.startswith(tag + "\t")]


def find_objects(rscript: str, script: Path, library: str | None) -> dict:
    """`{objects: [{name, line}], printed}`；只解析、不执行脚本。"""
    command = [rscript, "--vanilla", str(FIND_OBJECTS), str(script)]
    if library:
        command.append(library)
    text = _run(command, script.parent, FIND_TIMEOUT_SECONDS)
    if text is None:
        # 超时 ≠ 语法错误：R 冷启动慢、杀毒扫描都会拖过上限，别让人去改一份没毛病的脚本
        raise SetupError("r_setup_timeout", "R took too long to read the script.")
    for _, code, *detail in _lines(text, "TAVOTTO_ERROR"):
        packages = detail[0] if detail else ""
        if code == "r_packages_missing":
            raise SetupError(
                code, f"The selected R needs these packages: {packages}", {"packages": packages}
            )
        if code in ERROR_CODES:
            raise SetupError(code, "Could not read the R script.")
    for _, payload in _lines(text, "TAVOTTO_RESULT"):
        try:
            data = json.loads(payload)
        except ValueError:
            break
        objects = data.get("objects")
        if isinstance(objects, list) and isinstance(data.get("printed"), bool):
            return {
                "objects": [
                    {"name": o["name"], "line": o["line"]}
                    for o in objects
                    if isinstance(o, dict)
                    and isinstance(o.get("name"), str)
                    and isinstance(o.get("line"), int)
                ],
                "printed": data["printed"],
            }
    raise SetupError("r_script_unparsable", "Could not read the R script.")


#: R 说「连不上镜像」的几种写法（有的平台是 warning，有的是 error）
_OFFLINE = re.compile(
    r"cannot open URL|unable to access index|Could not resolve host|Timeout was reached"
    r"|cannot open the connection",
    re.IGNORECASE,
)
_UNAVAILABLE = re.compile(r"package\s+['\u2018\"]?([^'\u2019\"\s]+)['\u2019\"]?\s+is not available")


def _classify(notes: list[str], failed: list[str]) -> tuple[str, list[str]]:
    """按 R 自己的说法分失败原因：（码，涉及的包）。

    离线优先：断网时 R 会**同时**报「unable to access index」和每个包的「is not available」，
    把它说成「CRAN 上没有」会让人去改一个没写错的包名。
    """
    text = "\n".join(notes)
    if _OFFLINE.search(text):
        return "r_install_offline", failed
    named = [name for name in _UNAVAILABLE.findall(text) if name in failed]
    if named:
        return "r_package_unavailable", list(dict.fromkeys(named))
    return "r_install_failed", failed


_ALSO = re.compile(r"also installing the dependenc(?:y|ies)\s+(.+)", re.IGNORECASE)
_QUOTED = re.compile(r"['\u2018\"]([A-Za-z][A-Za-z0-9.]*[A-Za-z0-9])['\u2019\"]")


def _dependencies_named(notes: list[str]) -> list[str]:
    """`install.packages` 自己报的「also installing the dependencies ‘a’, ‘b’」：这次顺带要装的依赖。"""
    names: list[str] = []
    for note in notes:
        found = _ALSO.search(note)
        if found:
            names.extend(n for n in _QUOTED.findall(found.group(1)) if n not in names)
    return names


def _marker_path() -> Path:
    return config.data_dir() / INTERRUPTED_MARKER


def _same_dir(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _record_interruption(target: str | None) -> None:
    """超时被杀时记一笔：这个库里可能留着 00LOCK-*，下次装之前要清。"""
    if not target:
        return
    with suppress(OSError):
        path = _marker_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"library": target, "time": time.time()}), encoding="utf-8")


def _check(
    rscript: str, packages: list[str], library: str | None
) -> tuple[str | None, list[str], list[str]]:
    """再起一个短 R：目标库在哪、逐个看装上没有。R 起不来就都算没装上、库位置未知。"""
    command = [rscript, "--vanilla", str(CHECK_PACKAGES), ",".join(packages)]
    if library:
        command.append(library)
    text = _run(command, None, CHECK_TIMEOUT_SECONDS) or ""
    targets = _lines(text, "TAVOTTO_TARGET")
    target = targets[0][1] if targets and len(targets[0]) == 2 else (library or None)
    installed: list[str] = []
    for _, status, name in (row for row in _lines(text, "TAVOTTO_INSTALL") if len(row) == 3):
        if name in packages and status == "OK":
            installed.append(name)
    return target, installed, [name for name in packages if name not in installed]


def interrupted_library() -> str | None:
    """Tavotto 自己上次中断安装时记下的包库（`_record_interruption`）；没有标记 / 标记坏了回 None。"""
    try:
        marked = json.loads(_marker_path().read_text(encoding="utf-8"))["library"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return marked if isinstance(marked, str) and marked else None


def forget_interruption() -> None:
    with suppress(OSError):
        _marker_path().unlink()


#: Windows 的重解析点（符号链接、目录联接 junction 都是）；`is_symlink` 在 3.12 前认不出 junction
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_link_like(path: str | Path) -> bool:
    """符号链接，或 Windows 上任何重解析点（目录联接也算）。读不了就当是——宁可不碰。"""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def install_locks(library: str | Path) -> list[Path]:
    """包库里**直属**的 `00LOCK` / `00LOCK-*` 真目录（不跟符号链接 / 目录联接）。读不了库就是空表。"""
    found: list[Path] = []
    with suppress(OSError):
        for entry in Path(library).iterdir():
            if (
                (entry.name == "00LOCK" or entry.name.startswith("00LOCK-"))
                and entry.is_dir()
                and not is_link_like(entry)
            ):
                found.append(entry)
    return sorted(found)


def remove_install_locks(locks: list[Path]) -> list[str]:
    """删掉这些锁目录；回真的删掉了的名字。只删 `install_locks` 给出的那种条目（调用方负责来源）。"""
    removed: list[str] = []
    for entry in locks:
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            removed.append(entry.name)
    return removed


def _clear_stale_locks(rscript: str, library: str | None) -> None:
    """只在**我们自己**杀过上一次安装、且标记的库就是这次的目标库时，才删 00LOCK*。

    没有标记就绝不删：用户可能正在 RStudio 里往同一个库装包，那把锁是活的。
    """
    marked = interrupted_library()
    if marked is None:
        return
    target = library
    if not target:
        target, _, _ = _check(rscript, [], None)
    if not target or not _same_dir(marked, target):
        return
    remove_install_locks(install_locks(marked))
    forget_interruption()


def install_packages(
    rscript: str,
    packages: list[str],
    library: str | None,
    cancel: threading.Event | None = None,
) -> dict:
    """装进用户自己的库并逐个核实：`{installed, failed}`。

    有没装上的包就抛带这两张表的 `SetupError`：超时 `r_install_timeout`、没网 `r_install_offline`、
    CRAN 查无此包 `r_package_unavailable`，其余 `r_install_failed`。
    """
    _clear_stale_locks(rscript, library)
    command = [
        rscript,
        "--vanilla",
        str(INSTALL_PACKAGES),
        cran_mirror(),
        ",".join(packages),
    ]
    if library:
        command.append(library)
    text = _run(command, None, INSTALL_TIMEOUT_SECONDS, cancel)
    if text is None:
        # 被杀了：不把全部包算失败，再起短 R 如实分出装上的和没装上的；库里留下的锁下次装之前清
        target, installed, failed = _check(rscript, packages, library)
        _record_interruption(target)
        if not failed:
            # 被杀时 R 的输出没了：顺带装了哪些依赖说不清（`interrupted` 让调用方如实说）
            return {"installed": installed, "failed": [], "interrupted": True}
        error = SetupError(
            "r_install_timeout",
            f"Installing took too long; not installed yet: {', '.join(failed)}",
            {"packages": ", ".join(failed)},
            installed=installed,
            failed=failed,
        )
        error.interrupted = True
        raise error
    installed = []
    failed = []
    for _, status, name in (row for row in _lines(text, "TAVOTTO_INSTALL") if len(row) == 3):
        if name in packages:
            (installed if status == "OK" else failed).append(name)
    # 没有逐个回报的（R 没起来 / 库不可用）一律算没装上
    failed.extend(name for name in packages if name not in installed and name not in failed)
    notes = [row[1] for row in _lines(text, "TAVOTTO_NOTE") if len(row) >= 2]
    dependencies = _dependencies_named(notes)
    if failed:
        code, named = _classify(notes, failed)
        error = SetupError(
            code,
            f"These R packages could not be installed: {', '.join(named)}",
            {} if code == "r_install_offline" else {"packages": ", ".join(named)},
            installed=installed,
            failed=failed,
        )
        # R 自己的原话（修复 AI 要看；不进 HTTP 回包，`payload` 只带 extra）
        error.notes = notes[-6:]
        error.dependencies = dependencies
        raise error
    return {"installed": installed, "failed": failed, "dependencies": dependencies}
