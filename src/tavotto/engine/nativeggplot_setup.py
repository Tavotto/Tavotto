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
import signal
import subprocess
from contextlib import suppress
from pathlib import Path

from . import nativeggplot, netregion
from .runtime import CREATE_NO_WINDOW

FIND_OBJECTS = nativeggplot._RESOURCES / "ggplot_find_objects.R"
INSTALL_PACKAGES = nativeggplot._RESOURCES / "ggplot_install_packages.R"

#: 国内用清华 CRAN 镜像，其余用 R 官方云镜像。判据只在 `netregion.region_is_cn`。
CRAN_MIRROR_CN = "https://mirrors.tuna.tsinghua.edu.cn/CRAN/"
CRAN_MIRROR_GLOBAL = "https://cloud.r-project.org"

FIND_TIMEOUT_SECONDS = 20
INSTALL_TIMEOUT_SECONDS = 600
MAX_PACKAGES = 10
#: CRAN 包名：字母开头、字母数字和点、不以点结尾、至少两个字符。
PACKAGE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9.]*[A-Za-z0-9]$")

ERROR_CODES = (
    "r_install_failed",
    "r_script_unparsable",
    "r_setup_timeout",
    "r_packages_missing",
    "r_library_unavailable",
)


class SetupError(Exception):
    """带稳定码的失败；`params` 给前端文案占位用。"""

    def __init__(self, code: str, message: str, params: dict | None = None, **extra):
        super().__init__(message)
        self.code = code
        self.params = params or {}
        self.extra = extra

    def payload(self) -> dict:
        return {"code": self.code, "error": str(self), "params": self.params, **self.extra}


def cran_mirror() -> str:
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


def _run(command: list[str], cwd: Path | None, timeout: int) -> str | None:
    """跑一条 R 命令，返回 stdout 文本；超时（连同它起的编译器等子进程）杀掉返回 None。"""
    process = subprocess.Popen(  # noqa: S603 - Rscript was validated by `resolve_rscript`
        command,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
        start_new_session=os.name != "nt",
    )
    try:
        out, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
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


def install_packages(rscript: str, packages: list[str], library: str | None) -> dict:
    """装进用户自己的库并逐个核实：`{installed, failed}`。有没装上的包就抛 `r_install_failed`（带这两张表）。"""
    command = [
        rscript,
        "--vanilla",
        str(INSTALL_PACKAGES),
        cran_mirror(),
        ",".join(packages),
    ]
    if library:
        command.append(library)
    text = _run(command, None, INSTALL_TIMEOUT_SECONDS)
    installed: list[str] = []
    failed: list[str] = []
    if text is not None:
        for _, status, name in (row for row in _lines(text, "TAVOTTO_INSTALL") if len(row) == 3):
            if name in packages:
                (installed if status == "OK" else failed).append(name)
    # 没有逐个回报的（超时 / R 没起来 / 库不可用）一律算没装上
    failed.extend(name for name in packages if name not in installed and name not in failed)
    if failed:
        raise SetupError(
            "r_install_failed",
            f"These R packages could not be installed: {', '.join(failed)}",
            {"packages": ", ".join(failed)},
            installed=installed,
            failed=failed,
        )
    return {"installed": installed, "failed": failed}
