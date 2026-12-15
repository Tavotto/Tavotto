"""找这台电脑上的 Rscript（ADR 0224「用 R 运行」的默认 R；ADR 0221 修订 §十二-3 的 `rscript` 复验种类，第 15 期）。

只有一份：`nativeggplot.resolve_rscript(None)`（用户没填 Rscript 时用哪个）与系统组件清单的 `verify.kind = "rscript"`
（「请你来装」R 之后核对装好没有）都调 `find_rscript`，两边永远一致——否则「装好了」复验通过，运行时却仍报找不到 R。

先 PATH（用户自己配过的优先），再按平台查常见安装位置：
* Windows：CRAN 安装器写的注册表 `SOFTWARE\\R-core\\R`（与 `R64`）的 `InstallPath`（HKCU / HKLM、64 / 32 位视图），
  再看 `%ProgramFiles%\\R\\R-*`、`%LOCALAPPDATA%\\Programs\\R\\R-*`（不勾「写注册表」或只为当前用户装时），版本高的优先。
  装 R 默认不进 PATH，这是新手最常见的「明明装了却找不到」。
* macOS：CRAN 的 `R.framework`，以及 Homebrew 的 `/opt/homebrew/bin`、`/usr/local/bin`（从访达启动的应用拿不到 shell 的 PATH）。
* Linux：`/usr/bin`、`/usr/local/bin`。

叶子模块：纯标准库，不起子进程（只看文件在不在、能不能执行）；`winreg` 延后 import，只在 Windows 上。
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

_R_CORE_KEYS = ("SOFTWARE\\R-core\\R", "SOFTWARE\\R-core\\R64")
_VERSION = re.compile(r"^R-(\d+)\.(\d+)(?:\.(\d+))?")
#: 默认安装目录里最多看几个 R-* 版本目录（防一个被塞满的目录拖慢）
MAX_VERSION_DIRS = 32


def _usable(path: Path) -> bool:
    try:
        return path.is_file() and (os.name == "nt" or os.access(path, os.X_OK))
    except OSError:
        return False


def _registry_install_paths() -> list[str]:
    """CRAN 的 Windows 安装器登记的 R 安装目录（当前用户优先，再本机）。读不到就是空表。"""
    if os.name != "nt":
        return []
    import winreg

    found: list[str] = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for key in _R_CORE_KEYS:
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as k:
                        value, _kind = winreg.QueryValueEx(k, "InstallPath")
                except OSError:
                    continue
                if isinstance(value, str) and value and value not in found:
                    found.append(value)
    return found


def _version_key(name: str) -> tuple[int, int, int]:
    m = _VERSION.match(name)
    if not m:
        return (-1, -1, -1)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _versioned_homes(base: Path) -> list[Path]:
    """`base` 下的 `R-x.y.z` 目录，版本高的在前。"""
    try:
        names = [
            entry.name
            for _, entry in zip(range(MAX_VERSION_DIRS), base.iterdir(), strict=False)
            if entry.is_dir() and _VERSION.match(entry.name)
        ]
    except OSError:
        return []
    return [base / name for name in sorted(names, key=_version_key, reverse=True)]


def _windows_candidates(env: dict[str, str]) -> list[Path]:
    homes = [Path(p) for p in _registry_install_paths()]
    for var, tail in (
        ("ProgramFiles", ("R",)),
        ("ProgramW6432", ("R",)),
        ("LOCALAPPDATA", ("Programs", "R")),
    ):
        base = env.get(var)
        if base:
            homes.extend(_versioned_homes(Path(base, *tail)))
    return [home / "bin" / "Rscript.exe" for home in homes]


def candidates(platform: str | None = None, env: dict[str, str] | None = None) -> list[Path]:
    """PATH 之外按平台要看的位置（有序、不去重、不核对存在）。"""
    plat = platform or sys.platform
    if plat == "win32":
        return _windows_candidates(dict(os.environ) if env is None else env)
    if plat == "darwin":
        return [
            Path("/Library/Frameworks/R.framework/Resources/bin/Rscript"),
            Path("/opt/homebrew/bin/Rscript"),
            Path("/usr/local/bin/Rscript"),
        ]
    return [Path("/usr/bin/Rscript"), Path("/usr/local/bin/Rscript")]


def find_rscript() -> str | None:
    """这台电脑上能用的 Rscript 的绝对路径；一个都没有回 None。"""
    on_path = shutil.which("Rscript")
    if on_path and os.path.isabs(on_path) and _usable(Path(on_path)):
        return on_path
    for path in candidates():
        if _usable(path):
            return str(path)
    return None


_CELLAR = re.compile(r"^(?P<prefix>.+?)[/\\]Cellar[/\\][^/\\]+[/\\][^/\\]+[/\\]bin[/\\]Rscript$")


def stable_rscript(path: str) -> str:
    """Homebrew 带版本号的真实路径（`…/Cellar/r/4.6.2/bin/Rscript`）换成同一个 R 的稳定符号链接（`<前缀>/bin/Rscript`）。

    `brew upgrade r` 之后 Cellar 里的版本目录会被删掉，记下去的路径就失效了；`<前缀>/bin/Rscript` 一直指向当前版本。
    只在那个链接存在、能执行、且**解析后正是同一个文件**时才换（不同的 R 不替用户换）；不是 Cellar 路径原样返回。"""
    m = _CELLAR.match(path)
    if not m:
        return path
    link = Path(m.group("prefix")) / "bin" / "Rscript"
    try:
        if _usable(link) and link.resolve() == Path(path).resolve():
            return str(link)
    except OSError:
        pass
    return path
