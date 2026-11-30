"""受管环境里「没有 wheel 的包」改走源码构建的判据与失败分类（ADR 0221 修订 §九-1，`install_packages(allow_source_build=…)`）。

只放三件纯函数 / 常量，**不起进程、不联网**：

* `no_wheel_verdict`：一次**默认 argv**（`--only-binary=:all:`）的 dry-run 结果 → 这个包是不是「确实没有适合当前环境的 wheel」。
  判据主语是**安装器自己的回答**（与 `check_package_availability` 同一次 dry-run、同一份 `deprepair.pip_install_argv`）：
  `ERROR_REQUIRES_BUILD`（索引上有版本、没有能装的 wheel——`no_wheel_for_python` / `no_wheel_for_platform` 在安装器口里就是这个形状）
  **且点名的是这个包本身**才算；是它的某个依赖没 wheel 就不算（放行的只有用户同意过的那个包，依赖永远只装 wheel）。
* `classify_build_failure`：源码构建失败的输出 → 闭集错误码 + 缺的系统组件（`needs_system_component`，第 12 期接 `install_system_component`；
  本期只留提示，不装任何系统组件）。
* 闭集常量：错误码、组件 id、一次最多放行几个包、编译阶段的超时在 `deprepair.SOURCE_BUILD_TIMEOUT_S`。
"""

from __future__ import annotations

import sys

from . import deprepair, depresolve

#: 一次调用最多放行几个包的源码构建：每个包独占一个 `deprepair.SOURCE_BUILD_TIMEOUT_S`（1200 s）上限，而修复会话总共才 1800 s，
#: 放两个包就可能把会话吃光——一次一个，要装第二个让模型再调一次（再问一次用户）
SOURCE_BUILD_MAX = 1

CODE_NOT_NEEDED = "source_build_not_needed"  # 有 wheel：不放行，按原样装就行
#: 查不清有没有 wheel / 索引上没有 / 没有源码包 / 是依赖没 wheel：不放行
CODE_UNAVAILABLE = "source_build_unavailable"
#: 本会话还没经用户同意查过包事实：先调 check_package_availability
CODE_CHECK_FIRST = "source_build_check_first"
CODE_ENV_NOT_ALLOWED = "source_build_env_not_allowed"  # 不是 Tavotto 受管环境
CODE_NO_COMPILER = "source_build_no_compiler"
#: 源码包装上了，但装完的 worker 自检没过（原地装，建议回滚）
CODE_SELFTEST_AFTER_BUILD = "source_build_selftest_failed"
CODE_FAILED = "source_build_failed"
CODE_TIMEOUT = "source_build_timeout"
CODES = (
    CODE_NOT_NEEDED,
    CODE_UNAVAILABLE,
    CODE_CHECK_FIRST,
    CODE_ENV_NOT_ALLOWED,
    CODE_NO_COMPILER,
    CODE_SELFTEST_AFTER_BUILD,
    CODE_FAILED,
    CODE_TIMEOUT,
)

#: `needs_system_component` 的闭集（第 12 期 `resources/system_components.json` 的 id 要从这里取）
COMPONENT_MSVC = "msvc_build_tools"
COMPONENT_XCODE_CLT = "xcode_clt"
COMPONENT_C_COMPILER = "c_compiler"  # Linux：gcc / build-essential
COMPONENT_PYTHON_HEADERS = "python_headers"  # Linux：python3-dev（Python.h）
COMPONENTS = (COMPONENT_MSVC, COMPONENT_XCODE_CLT, COMPONENT_C_COMPILER, COMPONENT_PYTHON_HEADERS)

NO_WHEEL = "no_wheel"
HAS_WHEEL = "has_wheel"
UNKNOWN = "unknown"

#: 判「没有编译器 / 缺头文件」的输出特征（小写后子串匹配）。顺序 = 判定顺序：先看哪个平台特有的、再看 Linux 的。
#: 构建系统自己报「找不到编译器」的写法（meson / CMake）：不带平台，归哪个组件按当前平台定（`_platform_component`）
_GENERIC_COMPILER_MARKERS = (
    "unknown compiler(s)",
    "no cmake_c_compiler could be found",
    "no cmake_cxx_compiler could be found",
)

_COMPONENT_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        COMPONENT_MSVC,
        (
            "microsoft visual c++ 14.0 or greater is required",
            "microsoft visual c++ build tools",
            "unable to find vcvarsall.bat",
            "failed to find a visual studio",
            "error: command 'cl.exe' failed",
            "cl.exe' failed: no such file",
            "no module named 'distutils._msvccompiler'",
        ),
    ),
    (
        COMPONENT_XCODE_CLT,
        (
            "xcode-select: error",
            "invalid active developer path",
            "no developer tools were found",
            "xcode-select --install",
        ),
    ),
    (
        COMPONENT_C_COMPILER,
        (
            "unable to execute 'gcc'",
            "unable to execute 'cc'",
            "error: command 'gcc' failed: no such file",
            "gcc: command not found",
            "cc: command not found",
            "no acceptable c compiler found",
            "unable to find a c compiler",
            "error: could not find a c compiler",
            "error: command 'x86_64-linux-gnu-gcc' failed: no such file",
        ),
    ),
    (
        COMPONENT_PYTHON_HEADERS,
        (
            "python.h: no such file or directory",
            "fatal error: python.h",
        ),
    ),
)


def failing_requirement(out: str) -> str:
    """pip 报「找不到可装版本」时点名的那个分发名（归一化）；认不出回空串。"""
    for rx in deprepair._NOT_FOUND_NAME_RES:
        m = rx.search(out or "")
        if m:
            return depresolve.normalize_distribution(m.group(1))
    return ""


def no_wheel_verdict(dry: object, canonical: str) -> str:
    """一次**默认 argv**（`--only-binary=:all:`）、**完整需求串**的 dry-run 结果（`packagecheck.default_dry_run` 的形状 `{"code","out",…}`）
    → `NO_WHEEL` / `HAS_WHEEL` / `UNKNOWN`。它回答的是「安装器能不能用 wheel 满足**这条需求**」，与「索引上最新版有没有 wheel」
    （`check_package_availability` 的判因）合起来才放行——后者单独不够（旧版有 wheel 时安装器会装旧版），前者单独也不够（`--only-binary`
    下纯 sdist 的包 pip 只说 `from versions: none`，与「根本没这个名字」一个形状，分不出，要靠索引事实分）。

    * `code == ""`：安装器拿得出能装的东西（有 wheel，或已装且满足）→ `HAS_WHEEL`；
    * `ERROR_REQUIRES_BUILD` / `ERROR_NOT_FOUND` 且点名的是这个包本身 → `NO_WHEEL`；
    * 其余（网络不通、依赖没 wheel、认不出名字、取消……）一律 `UNKNOWN`：**拿不准就不放行**。"""
    if not isinstance(dry, dict):
        return UNKNOWN
    code = str(dry.get("code") or "")
    if code == "":
        return HAS_WHEEL
    if code not in (deprepair.ERROR_REQUIRES_BUILD, deprepair.ERROR_NOT_FOUND):
        return UNKNOWN
    named = failing_requirement(str(dry.get("out") or ""))
    return NO_WHEEL if named and named == depresolve.normalize_distribution(canonical) else UNKNOWN


def _platform_component(platform: str | None = None) -> str:
    plat = platform if platform is not None else sys.platform
    if plat.startswith("win"):
        return COMPONENT_MSVC
    if plat == "darwin":
        return COMPONENT_XCODE_CLT
    return COMPONENT_C_COMPILER


def classify_build_failure(pip_code: str, out: str, platform: str | None = None) -> tuple[str, str]:
    """源码构建那次 pip 的失败 → `(闭集错误码, needs_system_component 或 "")`。

    * 超时 → `CODE_TIMEOUT`；取消 → `("", "")`（不是构建失败，调用方沿用 pip_code）；
    * 输出带编译器 / 头文件缺失的特征 → `CODE_NO_COMPILER` + 组件 id（先于其它判断：缺编译器的输出里也可能夹着网络 / 冲突字样）；
    * pip 的泛化失败（`ERROR_FAILED`，构建脚本以非零退出的归类）→ `CODE_FAILED`；
    * 其余（网络 / 冲突 / 找不到 / hash）原样沿用 pip_code：`("", "")`。"""
    if pip_code == deprepair.ERROR_TIMEOUT:
        return CODE_TIMEOUT, ""
    if pip_code == deprepair.ERROR_CANCELLED:
        return "", ""
    low = (out or "").lower()
    for component, markers in _COMPONENT_MARKERS:
        if any(m in low for m in markers):
            return CODE_NO_COMPILER, component
    if any(m in low for m in _GENERIC_COMPILER_MARKERS):
        return CODE_NO_COMPILER, _platform_component(platform)
    if pip_code == deprepair.ERROR_FAILED:
        return CODE_FAILED, ""
    return "", ""
