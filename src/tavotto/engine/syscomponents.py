"""系统组件清单与提权安装（ADR 0221 §九-3，修订分期第 12 期）。

修复 Agent 遇到「缺编译器 / 缺运行库」时，能请用户装的系统组件**只有 `resources/system_components.json` 这一份随版本内置的闭集**。
本模块不放开「管理员身份跑任意命令」：没有任何一处把模型给的字符串交给提权；工具的唯一参数是清单 id，卡片文字全部来自清单。

三条不变式（`tests/test_system_components.py` 逐条钉，核心两条另有手工反证）：

1. **只认清单**：id 不在清单 / 平台不适用 / 不是 auto 项，一律不下载、不启动。
2. **未经校验绝不提权启动**：下载 → 持住只读共享锁 → Authenticode 签名校验（签名有效 + 叶证书 O/CN 精确相等 + 链根在清单闭集内）→
   再比对文件摘要未变 → 才以 OS 提权方式启动**同一个路径**，参数只有清单里写死的那几个。校验不过 = 删文件、回闭集错误码。
3. **授权由操作系统完成**：Windows 经 `ShellExecuteExW` 动词 `runas`（UAC 弹窗）只提权那个安装器进程；macOS 经 `xcode-select --install`
   （系统自己弹窗）。Tavotto 进程本身不提权、不接触密码、不存任何凭据。

Windows 签名校验为什么用 PowerShell `Get-AuthenticodeSignature` 而不是 ctypes 调 `WinVerifyTrust`：要的不只是「签名有效」，
还要取叶证书主题与链根来精确比对；`WinVerifyTrust` 要再手写 `CryptQueryObject` / `CertGetNameStringW` 一整串 ABI，
在没有 Windows 机器的开发环境里无法验证，写错就是一个静默的校验漏洞。PowerShell 5.1 是每台受支持的 Windows 自带的，不依赖第三方包；
用绝对路径（`%SystemRoot%`）启动、`-NoProfile -NonInteractive`、被校验文件的路径经**环境变量**交给固定脚本（不拼进命令串）。
PowerShell 起不来 / 超时 / 输出读不懂 = `signature_check_failed`，一律按「没通过」处理（失败即关）。

TOCTOU：缓存目录用户可写，校验与启动之间文件可能被换。所以校验前以 `CreateFileW`（共享模式只给 `FILE_SHARE_READ`，拒写拒删）
持句柄直到进程退出，并在启动前再比一次 SHA-256；下载落在每次新建的随机子目录。

出站：只有 `_opener` 一处（`tlstrust`、大小上限、重定向只许清单 `redirect_hosts` 里的 https 主机、跳数有上限）。

纯标准库；ctypes / winreg 延后 import，只在 Windows 的真实路径上。**所有 Windows 真实路径（ctypes、注册表、PowerShell 签名）本机无法执行，
由 Windows Lab 真机验**；测试里全部经 `SystemComponentHooks` 注入桩。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import brand, config, rlocate, runtime, tlstrust

LOG = logging.getLogger("tavotto.syscomponents")

SCHEMA = 1
PLATFORMS = ("windows", "macos", "linux")
MODE_AUTO = "auto"
MODE_MANUAL = "manual"

#: 清单里各块允许的键（schema 测试钉住；多一个没见过的键 = 清单被改坏，整份拒收）
_COMPONENT_KEYS = frozenset(
    {
        "id",
        "platforms",
        "mode",
        "title_zh",
        "title_en",
        "why_zh",
        "why_en",
        "source",
        "elevation",
        "verify",
        "manual",
    }
)
_SOURCE_KEYS = frozenset(
    {
        "url",
        "filename",
        "redirect_hosts",
        "min_bytes",
        "max_bytes",
        "signer",
        "label_zh",
        "label_en",
    }
)
_SIGNER_KEYS = frozenset({"subject_cn", "subject_o", "root_cn", "root_sha1"})
ELEVATION_SHELL_RUNAS = "shell_runas"
ELEVATION_SYSTEM_PROMPT = "system_prompt"
_ELEVATION_KEYS = {
    ELEVATION_SHELL_RUNAS: frozenset({"kind", "args", "wait_s"}),
    ELEVATION_SYSTEM_PROMPT: frozenset({"kind", "argv", "wait_s", "poll_s"}),
}
VERIFY_KINDS = {
    "registry_dword": frozenset({"kind", "key", "value", "equals"}),
    "command": frozenset({"kind", "argv"}),
    "vswhere": frozenset({"kind"}),
    "which_any": frozenset({"kind", "names"}),
    "python_h": frozenset({"kind"}),
    # 「请你来装」R 之后的复验（ADR 0221 修订 §十二-3）：与「用 R 运行」找默认 Rscript 同一个 `rlocate.find_rscript`
    "rscript": frozenset({"kind"}),
}
_MANUAL_KEYS = frozenset({"url", "commands", "generic_zh", "generic_en"})
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_ARG_RE = re.compile(r"^[/A-Za-z0-9_-]{1,32}$")
_HOST_RE = re.compile(r"^[a-z0-9.-]{1,100}$")
_SHA1_RE = re.compile(r"^[0-9A-F]{40}$")

#: 一次下载的网络超时（秒）与读块大小
DOWNLOAD_TIMEOUT_S = 30.0
READ_BYTES = 64 * 1024
MAX_REDIRECTS = 4
#: 进程退出码：安装成功但需要重启 / 已有更新的版本（交给 verify 判）
EXIT_REBOOT_REQUIRED = (3010, 1641)
EXIT_NEWER_PRESENT = 1638
#: `ShellExecuteExW` 在用户拒绝 UAC 时的 `GetLastError`
ERROR_CANCELLED = 1223
#: 缓存里超过这么久的下载目录当作上次遗留，清掉
STALE_AFTER_S = 24 * 3600.0
#: PowerShell 签名校验的超时（秒）
SIGNATURE_TIMEOUT_S = 60.0

# 闭集结果码（给模型看的；不含路径与自由文本）
CODE_UNKNOWN = "unknown_component"
CODE_WRONG_PLATFORM = "not_for_this_platform"
CODE_NOT_AUTO = "manual_only"
CODE_NOT_MANUAL = "no_manual_steps"
CODE_DOWNLOAD_FAILED = "download_failed"
CODE_DOWNLOAD_TLS = "download_tls"
CODE_DOWNLOAD_TOO_BIG = "download_too_large"
CODE_DOWNLOAD_INCOMPLETE = "download_incomplete"
CODE_DOWNLOAD_REDIRECT = "download_redirect_refused"
CODE_SIGNATURE_CHECK_FAILED = "signature_check_failed"
CODE_SIGNATURE_INVALID = "signature_invalid"
CODE_SIGNER_MISMATCH = "signer_mismatch"
CODE_FILE_CHANGED = "file_changed_after_check"
CODE_WORKDIR_CHANGED = "workdir_changed_after_check"
CODE_LOCK_FAILED = "file_lock_failed"
CODE_DECLINED_BY_OS = "authorization_declined"
CODE_LAUNCH_FAILED = "launch_failed"
CODE_STILL_RUNNING = "install_still_running"
CODE_INSTALLER_FAILED = "installer_failed"
CODE_NOT_VERIFIED = "not_verified_after_install"
CODE_NOT_FINISHED = "install_not_finished"
CODE_CANCELLED = "cancelled"


# =========================================================================== 清单
@dataclass(frozen=True)
class Component:
    id: str
    platforms: tuple[str, ...]
    mode: str
    title_zh: str
    title_en: str
    why_zh: str
    why_en: str
    source: dict
    elevation: dict | None
    verify: dict
    manual: dict | None

    def title(self, zh: bool) -> str:
        return self.title_zh if zh else self.title_en

    def why(self, zh: bool) -> str:
        return self.why_zh if zh else self.why_en

    def source_label(self, zh: bool) -> str:
        """卡上「来源」一行：有地址就写地址（逐字来自清单），没有（系统自带命令 / 发行版软件源）写清单里的说明。"""
        url = self.source.get("url")
        if isinstance(url, str) and url:
            return url
        return str(self.source.get("label_zh" if zh else "label_en") or "")


def manifest_path() -> Path:
    """`resources/system_components.json`：`importlib.resources` → 源码树兜底（与私有 Python 锁同一条纪律）。"""
    parts = ("resources", "system_components.json")
    try:
        from importlib.resources import files

        cand = Path(str(files("tavotto").joinpath(*parts)))
        if cand.is_file():
            return cand
    except (ImportError, ModuleNotFoundError, TypeError, OSError):
        pass
    return Path(__file__).resolve().parent.parent.joinpath(*parts)


def _need(cond: bool, what: str) -> None:
    if not cond:
        raise ValueError(f"系统组件清单：{what}")


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_source(cid: str, mode: str, src: object) -> None:
    _need(isinstance(src, dict), f"{cid}.source 必须是对象")
    assert isinstance(src, dict)
    _need(set(src) <= _SOURCE_KEYS, f"{cid}.source 有未知键 {sorted(set(src) - _SOURCE_KEYS)}")
    if mode == MODE_AUTO and "url" in src:
        url = src["url"]
        parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        _need(
            parts is not None
            and parts.scheme == "https"
            and bool(parts.hostname)
            and not parts.username
            and not parts.password,
            f"{cid}.source.url 必须是 https 地址（无凭据）",
        )
        assert parts is not None
        hosts = src.get("redirect_hosts")
        _need(
            isinstance(hosts, list)
            and hosts
            and all(isinstance(h, str) and _HOST_RE.match(h) for h in hosts),
            f"{cid}.source.redirect_hosts 必须是主机名列表",
        )
        _need(parts.hostname in hosts, f"{cid}.source.url 的主机必须在 redirect_hosts 里")
        _need(
            isinstance(src.get("filename"), str)
            and re.fullmatch(r"[A-Za-z0-9._-]{1,64}\.exe", src["filename"]) is not None,
            f"{cid}.source.filename 必须是简单的 .exe 文件名",
        )
        lo, hi = src.get("min_bytes"), src.get("max_bytes")
        _need(
            isinstance(lo, int) and isinstance(hi, int) and 0 < lo < hi <= 512 * 1024 * 1024,
            f"{cid}.source 的 min_bytes / max_bytes 不合法",
        )
        sg = src.get("signer")
        _need(isinstance(sg, dict), f"{cid}.source.signer 必须是对象")
        assert isinstance(sg, dict)
        _need(set(sg) <= _SIGNER_KEYS, f"{cid}.source.signer 有未知键")
        _need(_text(sg.get("subject_cn")) and _text(sg.get("subject_o")), f"{cid}.signer 缺主题")
        roots = sg.get("root_cn")
        _need(
            isinstance(roots, list) and roots and all(_text(r) for r in roots),
            f"{cid}.signer.root_cn 必须是非空列表",
        )
        pins = sg.get("root_sha1", [])
        _need(
            isinstance(pins, list) and all(isinstance(p, str) and _SHA1_RE.match(p) for p in pins),
            f"{cid}.signer.root_sha1 必须是大写 40 位十六进制列表",
        )
    else:
        _need(_text(src.get("label_zh")) and _text(src.get("label_en")), f"{cid}.source 缺说明")


def _validate_elevation(cid: str, plats: list, src: dict, el: object) -> None:
    _need(isinstance(el, dict), f"{cid}.elevation 必须是对象")
    assert isinstance(el, dict)
    kind = el.get("kind")
    _need(kind in _ELEVATION_KEYS, f"{cid}.elevation.kind 不认识")
    _need(set(el) <= _ELEVATION_KEYS[kind], f"{cid}.elevation 有未知键")
    wait = el.get("wait_s")
    _need(isinstance(wait, int) and 10 <= wait <= 600, f"{cid}.elevation.wait_s 不合法")
    if kind == ELEVATION_SHELL_RUNAS:
        _need(plats == ["windows"], f"{cid}：shell_runas 只给 Windows")
        _need("url" in src, f"{cid}：shell_runas 要有下载地址")
        args = el.get("args")
        _need(
            isinstance(args, list) and all(isinstance(a, str) and _ARG_RE.match(a) for a in args),
            f"{cid}.elevation.args 只许简单开关",
        )
    else:
        _need(plats == ["macos"], f"{cid}：system_prompt 只给 macOS")
        argv = el.get("argv")
        _need(
            isinstance(argv, list)
            and argv
            and all(isinstance(a, str) and a for a in argv)
            and argv[0].startswith("/"),
            f"{cid}.elevation.argv 要用绝对路径",
        )
        poll = el.get("poll_s")
        _need(isinstance(poll, int) and 1 <= poll <= 30, f"{cid}.elevation.poll_s 不合法")


def _validate_verify(cid: str, v: object) -> None:
    _need(isinstance(v, dict), f"{cid}.verify 必须是对象")
    assert isinstance(v, dict)
    kind = v.get("kind")
    _need(kind in VERIFY_KINDS, f"{cid}.verify.kind 不认识")
    _need(set(v) <= VERIFY_KINDS[kind], f"{cid}.verify 有未知键")
    if kind == "registry_dword":
        _need(
            _text(v.get("key")) and _text(v.get("value")) and isinstance(v.get("equals"), int),
            f"{cid}.verify 注册表参数不合法",
        )
    elif kind == "command":
        argv = v.get("argv")
        _need(
            isinstance(argv, list)
            and argv
            and all(isinstance(a, str) and a for a in argv)
            and argv[0].startswith("/"),
            f"{cid}.verify.argv 要用绝对路径",
        )
    elif kind == "which_any":
        names = v.get("names")
        _need(
            isinstance(names, list)
            and names
            and all(isinstance(n, str) and re.fullmatch(r"[a-z0-9+_-]{1,20}", n) for n in names),
            f"{cid}.verify.names 不合法",
        )


def _validate_manual(cid: str, m: object) -> None:
    _need(isinstance(m, dict), f"{cid}.manual 必须是对象")
    assert isinstance(m, dict)
    _need(set(m) <= _MANUAL_KEYS, f"{cid}.manual 有未知键")
    url = m.get("url")
    if url is not None:
        parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        _need(
            parts is not None and parts.scheme == "https" and bool(parts.hostname),
            f"{cid}.manual.url 必须是 https 地址",
        )
    cmds = m.get("commands")
    if cmds is not None:
        _need(
            isinstance(cmds, dict) and all(_text(k) and _text(v) for k, v in cmds.items()),
            f"{cid}.manual.commands 必须是 {{家族: 命令}}",
        )
    _need(url is not None or cmds is not None, f"{cid}.manual 要有链接或命令")
    if cmds is not None:
        _need(
            _text(m.get("generic_zh")) and _text(m.get("generic_en")),
            f"{cid}.manual 要有未知发行版的通用说明",
        )


def validate_manifest(doc: object) -> dict[str, Component]:
    """清单必须真的「闭」：键 / 取值都在已知集合里；任何一项不合格整份拒收（调用方当作「没有任何系统组件」）。"""
    _need(isinstance(doc, dict) and doc.get("schema") == SCHEMA, f"schema 只认 {SCHEMA}")
    assert isinstance(doc, dict)
    rows = doc.get("components")
    _need(isinstance(rows, list) and rows, "components 必须是非空列表")
    assert isinstance(rows, list)
    out: dict[str, Component] = {}
    for row in rows:
        _need(isinstance(row, dict), "每一项必须是对象")
        assert isinstance(row, dict)
        cid = row.get("id")
        _need(isinstance(cid, str) and _ID_RE.match(cid) is not None, f"id 不合法：{cid!r}")
        _need(cid not in out, f"id 重复：{cid}")
        _need(set(row) <= _COMPONENT_KEYS, f"{cid} 有未知键 {sorted(set(row) - _COMPONENT_KEYS)}")
        plats = row.get("platforms")
        _need(
            isinstance(plats, list) and plats and set(plats) <= set(PLATFORMS),
            f"{cid}.platforms 不合法",
        )
        mode = row.get("mode")
        _need(mode in (MODE_AUTO, MODE_MANUAL), f"{cid}.mode 只能是 auto / manual")
        for key in ("title_zh", "title_en", "why_zh", "why_en"):
            _need(_text(row.get(key)), f"{cid}.{key} 缺失")
        _validate_source(cid, mode, row.get("source"))
        _validate_verify(cid, row.get("verify"))
        if mode == MODE_AUTO:
            _validate_elevation(cid, plats, row["source"], row.get("elevation"))
        else:
            _need(row.get("elevation") is None, f"{cid}：manual 项不能带 elevation")
            _need(row.get("manual") is not None, f"{cid}：manual 项必须有 manual 块")
        if row.get("manual") is not None:
            _validate_manual(cid, row["manual"])
        out[cid] = Component(
            id=cid,
            platforms=tuple(plats),
            mode=mode,
            title_zh=row["title_zh"],
            title_en=row["title_en"],
            why_zh=row["why_zh"],
            why_en=row["why_en"],
            source=row["source"],
            elevation=row.get("elevation"),
            verify=row["verify"],
            manual=row.get("manual"),
        )
    return out


def load_manifest(path: Path | None = None) -> dict[str, Component]:
    """读清单并严格校验。读不到 / 不合格抛 `ValueError`（调用方：工具回 `unknown_component`，等于没有任何系统组件）。"""
    try:
        doc = json.loads((path or manifest_path()).read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("系统组件清单读不了") from exc
    return validate_manifest(doc)


def component_ids() -> tuple[str, ...]:
    try:
        return tuple(load_manifest())
    except ValueError:
        return ()


def current_platform() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


# =========================================================================== 注入点
@dataclass
class SystemComponentHooks:
    """全部可注入（测试一律用桩，绝不真的下载 / 提权 / 起安装器 / 读真实注册表）。None = 用真实实现。

    * `platform() -> str`：`windows|macos|linux`
    * `verify(component, python) -> bool`：装好了没有
    * `download(source, dest, cancel) -> None`：失败抛 `DownloadError(code)`
    * `lock_file(path) -> 上下文管理器`：持住文件只读共享锁；拿不到抛 `OSError`
    * `check_signature(path, signer_spec) -> dict`：Authenticode 原始信息 `{status, subject, root_subject, root_sha1}`
    * `launch_elevated(path, args, wait_s) -> dict`：`{state: done|declined|timeout|failed_to_start, exit_code}`
    * `run_command(argv, timeout_s) -> (退出码, 输出)`
    * `os_release() -> dict`：`/etc/os-release` 的键值
    * `sleep(seconds)` / `monotonic() -> float`
    * `work_root() -> Path`：下载缓存根
    """

    platform: Callable[[], str] | None = None
    verify: Callable[[Component, str | None], bool] | None = None
    download: Callable[[dict, Path, threading.Event | None], None] | None = None
    lock_file: Callable[[Path], contextlib.AbstractContextManager] | None = None
    check_signature: Callable[[Path, dict], dict] | None = None
    launch_elevated: Callable[[Path, list[str], float], dict] | None = None
    run_command: Callable[[list[str], float], tuple[int, str]] | None = None
    os_release: Callable[[], dict] | None = None
    sleep: Callable[[float], None] | None = None
    monotonic: Callable[[], float] | None = None
    work_root: Callable[[], Path] | None = None


class DownloadError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Outcome:
    ok: bool
    code: str
    #: 给模型的一句话（不含路径、不含安装器输出原文）
    message: str = ""
    exit_code: int | None = None
    reboot: bool = False


def _hooks(h: SystemComponentHooks | None) -> SystemComponentHooks:
    return h or SystemComponentHooks()


def platform_of(h: SystemComponentHooks | None) -> str:
    return (_hooks(h).platform or current_platform)()


# =========================================================================== 验证：装好了没有
def is_installed(
    comp: Component, h: SystemComponentHooks | None = None, python: str | None = None
) -> bool:
    """清单里写死的 verify 判据。读不到 / 抛错一律当「没装」。"""
    hooks = _hooks(h)
    try:
        if hooks.verify is not None:
            return bool(hooks.verify(comp, python))
        return _verify_real(comp, hooks, python)
    except Exception:  # noqa: BLE001 - 判不出来 = 没装；不拖垮会话
        return False


def _verify_real(comp: Component, hooks: SystemComponentHooks, python: str | None) -> bool:
    v = comp.verify
    kind = v["kind"]
    if kind == "registry_dword":
        return _registry_dword(v["key"], v["value"], v["equals"])
    if kind == "command":
        rc, _out = _run(hooks, list(v["argv"]), 20.0)
        return rc == 0
    if kind == "which_any":
        return any(shutil.which(n) for n in v["names"])
    if kind == "vswhere":
        return _vswhere(hooks)
    if kind == "python_h":
        return _python_h(hooks, python)
    if kind == "rscript":
        return rlocate.find_rscript() is not None
    return False


def _run(hooks: SystemComponentHooks, argv: list[str], timeout_s: float) -> tuple[int, str]:
    if hooks.run_command is not None:
        return hooks.run_command(argv, timeout_s)
    return _run_real(argv, timeout_s)


def _run_real(argv: list[str], timeout_s: float) -> tuple[int, str]:
    proc = subprocess.run(  # noqa: S603 - argv 来自内置清单 / 固定常量，不经 shell
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        stdin=subprocess.DEVNULL,
        creationflags=runtime.CREATE_NO_WINDOW,
        check=False,
    )
    return proc.returncode, (proc.stdout or "")[-4000:]


def _registry_dword(key: str, value: str, equals: int) -> bool:
    """HKLM 下的 DWORD；64 位与 32 位两个注册表视图都读，任一命中即过。仅 Windows。"""
    if os.name != "nt":
        return False
    import winreg

    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                got, _kind = winreg.QueryValueEx(k, value)
        except OSError:
            continue
        if got == equals:
            return True
    return False


def _vswhere(hooks: SystemComponentHooks) -> bool:
    base = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    if os.name != "nt" or not base:
        return False
    exe = Path(base) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not exe.is_file():
        return False
    rc, out = _run(
        hooks,
        [
            str(exe),
            "-products",
            "*",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-latest",
            "-property",
            "installationPath",
        ],
        30.0,
    )
    return rc == 0 and bool(out.strip())


_PYTHON_H_CODE = (
    "import os, sysconfig; "
    "print(int(os.path.exists(os.path.join(sysconfig.get_path('include'), 'Python.h'))))"
)


def _python_h(hooks: SystemComponentHooks, python: str | None) -> bool:
    exe = python or shutil.which("python3")
    if not exe:
        return False
    rc, out = _run(hooks, [exe, "-I", "-c", _PYTHON_H_CODE], 20.0)
    return rc == 0 and out.strip().endswith("1")


# =========================================================================== 「请你来装」的说明
def distro_family(release: dict) -> str:
    """`/etc/os-release` → 家族（`debian|fedora|arch|suse`，认不出回空串）。"""
    tokens = [
        str(release.get("ID") or "").lower(),
        *str(release.get("ID_LIKE") or "").lower().split(),
    ]
    families = {
        "debian": ("debian", "ubuntu", "linuxmint", "pop", "raspbian", "kali"),
        "fedora": ("fedora", "rhel", "centos", "rocky", "almalinux", "ol", "amzn"),
        "arch": ("arch", "manjaro", "endeavouros"),
        "suse": ("suse", "opensuse", "opensuse-leap", "opensuse-tumbleweed", "sles"),
    }
    for tok in tokens:
        for fam, names in families.items():
            if tok in names:
                return fam
    return ""


def read_os_release() -> dict:
    out: dict = {}
    try:
        text = Path("/etc/os-release").read_text("utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def manual_steps(comp: Component, h: SystemComponentHooks | None, zh: bool) -> dict:
    """卡上给用户的两样东西：官方链接（可无）与一条命令 / 一句通用说明（可无）。全部取自清单，模型写不进去。"""
    hooks = _hooks(h)
    m = comp.manual or {}
    steps: dict = {"link": m.get("url") or "", "how": ""}
    cmds = m.get("commands")
    if isinstance(cmds, dict):
        plat = platform_of(hooks)
        if plat == "linux":
            family = distro_family((hooks.os_release or read_os_release)())
            steps["how"] = str(cmds.get(family) or "")
        else:
            steps["how"] = str(cmds.get(plat) or "")
    if not steps["how"] and not steps["link"]:
        steps["how"] = str(m.get("generic_zh" if zh else "generic_en") or "")
    elif not steps["how"] and isinstance(cmds, dict):
        steps["how"] = str(m.get("generic_zh" if zh else "generic_en") or "")
    return steps


# =========================================================================== 签名判定（纯函数）
def parse_subject(subject: str) -> list[tuple[str, str]]:
    """X.509 主题串（`CN=Microsoft Corporation, O="A, B", C=US`）→ [(属性, 值)]；引号内的逗号不分。"""
    out: list[tuple[str, str]] = []
    key, val, in_key, quoted = "", "", True, False
    i, s = 0, subject or ""
    while i < len(s):
        ch = s[i]
        if in_key:
            if ch == "=":
                in_key = False
            else:
                key += ch
        elif quoted:
            if ch == '"':
                if s[i + 1 : i + 2] == '"':
                    val += '"'
                    i += 1
                else:
                    quoted = False
            else:
                val += ch
        elif ch == '"' and not val.strip():
            quoted = True
            val = ""
        elif ch == ",":
            out.append((key.strip().upper(), val.strip()))
            key, val, in_key = "", "", True
        else:
            val += ch
        i += 1
    if key.strip():
        out.append((key.strip().upper(), val.strip()))
    return out


def _only(attrs: list[tuple[str, str]], name: str) -> str | None:
    vals = [v for k, v in attrs if k == name]
    return vals[0] if len(vals) == 1 else None


def judge_signature(info: object, spec: dict) -> str | None:
    """Authenticode 原始信息 → 通过回 None，否则回闭集错误码。精确相等，不做子串匹配；失败即关。

    * `status` 必须是 `Valid`（链到系统信任的根、签名完好、证书未被吊销 / 过期按系统口径）；
    * 叶证书主题里 `CN` 与 `O` 各恰好一个、且与清单精确相等；
    * 链根主题的 `CN` 必须在清单 `root_cn` 闭集内；清单若给了 `root_sha1` 指纹，根的指纹也必须在其中。"""
    if not isinstance(info, dict):
        return CODE_SIGNATURE_CHECK_FAILED
    status = info.get("status")
    if status is None or not isinstance(status, str):
        return CODE_SIGNATURE_CHECK_FAILED
    if status != "Valid":
        return CODE_SIGNATURE_INVALID
    leaf = parse_subject(str(info.get("subject") or ""))
    if _only(leaf, "CN") != spec.get("subject_cn") or _only(leaf, "O") != spec.get("subject_o"):
        return CODE_SIGNER_MISMATCH
    root = parse_subject(str(info.get("root_subject") or ""))
    if _only(root, "CN") not in set(spec.get("root_cn") or ()):
        return CODE_SIGNER_MISMATCH
    pins = {str(p).upper() for p in spec.get("root_sha1") or ()}
    if pins and str(info.get("root_sha1") or "").upper() not in pins:
        return CODE_SIGNER_MISMATCH
    return None


# =========================================================================== 下载（唯一出站）
class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    """重定向只许去清单 `redirect_hosts` 里的 https 主机，且最多 `MAX_REDIRECTS` 跳；别的一律拒（`aka.ms` → 微软下载域是同一份官方链）。"""

    handler_order = 400

    def __init__(self, hosts: frozenset[str]):
        self.hosts = hosts
        self.hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.hops += 1
        parts = urllib.parse.urlsplit(newurl)
        if (
            self.hops > MAX_REDIRECTS
            or parts.scheme != "https"
            or (parts.hostname or "").lower() not in self.hosts
            or parts.username
            or parts.password
        ):
            raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(hosts: frozenset[str]) -> urllib.request.OpenerDirector:
    opener = urllib.request.build_opener(tlstrust.https_handler(tlstrust.client_context()))
    opener.add_handler(_RedirectGuard(hosts))
    return opener


def _user_agent() -> str:
    try:
        from .. import __version__
    except Exception:  # noqa: BLE001
        __version__ = ""
    return f"{brand.PRODUCT_NAME}/{__version__}"


def default_download(source: dict, dest: Path, cancel: threading.Event | None = None) -> None:
    """把清单里那个官方地址下到 `dest`：HTTPS 经 `tlstrust`、大小有上下限、重定向只许清单主机、取消即停。失败抛 `DownloadError(闭集码)`。"""
    hosts = frozenset(h.lower() for h in source["redirect_hosts"])
    lo, hi = int(source["min_bytes"]), int(source["max_bytes"])
    req = urllib.request.Request(source["url"], headers={"User-Agent": _user_agent()})
    done = 0
    try:
        with _opener(hosts).open(req, timeout=DOWNLOAD_TIMEOUT_S) as resp:
            final = urllib.parse.urlsplit(resp.geturl())
            if final.scheme != "https" or (final.hostname or "").lower() not in hosts:
                raise DownloadError(CODE_DOWNLOAD_REDIRECT)
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > hi:
                raise DownloadError(CODE_DOWNLOAD_TOO_BIG)
            with dest.open("xb") as fh:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise DownloadError(CODE_CANCELLED)
                    chunk = resp.read(READ_BYTES)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > hi:
                        raise DownloadError(CODE_DOWNLOAD_TOO_BIG)
                    fh.write(chunk)
    except DownloadError:
        raise
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise DownloadError(CODE_DOWNLOAD_REDIRECT) from None
        raise DownloadError(CODE_DOWNLOAD_FAILED) from None
    except Exception as exc:  # noqa: BLE001 - 网络 / TLS / 超时 / 写盘：只报闭集码，不带原因原文
        if tlstrust.cert_verification_error(exc) is not None:
            raise DownloadError(CODE_DOWNLOAD_TLS) from None
        raise DownloadError(CODE_DOWNLOAD_FAILED) from None
    if done < lo:
        raise DownloadError(CODE_DOWNLOAD_INCOMPLETE)
    with dest.open("rb") as fh:
        if fh.read(2) != b"MZ":  # PE 可执行文件的魔数；不是就不是安装器（防错页 / 代理注入的 HTML）
            raise DownloadError(CODE_DOWNLOAD_INCOMPLETE)


# =========================================================================== Windows 真实路径（本机无法执行，待 Windows Lab）
_PS_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "$s=Get-AuthenticodeSignature -LiteralPath $env:TAVOTTO_SC_FILE;"
    "$c=$s.SignerCertificate;$subj='';$rs='';$rt='';"
    "if($c){$subj=$c.Subject;"
    "$ch=New-Object System.Security.Cryptography.X509Certificates.X509Chain;"
    "[void]$ch.Build($c);"
    "if($ch.ChainElements.Count -gt 0){"
    "$r=$ch.ChainElements[$ch.ChainElements.Count-1].Certificate;$rs=$r.Subject;$rt=$r.Thumbprint}};"
    "@{status=[string]$s.Status;subject=$subj;root_subject=$rs;root_sha1=$rt}|ConvertTo-Json -Compress"
)


def _powershell_exe() -> str:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def default_check_signature(path: Path, _spec: dict, cancel: threading.Event | None = None) -> dict:
    """PowerShell `Get-AuthenticodeSignature` 的原始事实；判定在 `judge_signature`（纯函数、可测）。仅 Windows。

    `cancel` 置位就结束**自己起的**这个 PowerShell 子进程并抛 `OSError`（调用方在边界上再查一次取消）。"""
    if os.name != "nt":
        raise OSError("Authenticode 校验只在 Windows")
    env = dict(os.environ)
    env["TAVOTTO_SC_FILE"] = str(path)
    with subprocess.Popen(  # noqa: S603 - 绝对路径、固定脚本、文件路径走环境变量
        [
            _powershell_exe(),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _PS_SCRIPT,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        env=env,
        creationflags=runtime.CREATE_NO_WINDOW,
    ) as proc:
        deadline = time.monotonic() + SIGNATURE_TIMEOUT_S
        while True:
            try:
                stdout, _ = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if (cancel is not None and cancel.is_set()) or time.monotonic() >= deadline:
                    proc.kill()
                    proc.communicate()
                    raise OSError("signature check stopped") from None
    if proc.returncode != 0:
        raise OSError("powershell failed")
    data = json.loads(stdout.strip().splitlines()[-1])
    if not isinstance(data, dict):
        raise ValueError("unexpected output")
    return data


@contextlib.contextmanager
def default_lock_file(path: Path) -> Iterator[None]:
    """Windows：`CreateFileW(GENERIC_READ, FILE_SHARE_READ)` 持句柄，别的进程在我们放手前写不了、删不了这个文件。其它平台无操作。"""
    if os.name != "nt":
        yield
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, share_read, open_existing = 0x80000000, 0x1, 3
    handle = k32.CreateFileW(str(path), generic_read, share_read, None, open_existing, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value, -1):
        raise OSError("cannot lock the installer")
    try:
        yield
    finally:
        k32.CloseHandle(handle)


def default_launch_elevated(path: Path, args: list[str], wait_s: float) -> dict:
    """`ShellExecuteExW` 动词 `runas`（UAC 弹窗）启动**这个路径**，参数只有清单里的开关；等进程退出（有界）。仅 Windows。

    返回 `{state, exit_code}`：`done` / `declined`（用户拒绝 UAC，1223）/ `timeout`（超时，提权进程我们杀不掉）/ `failed_to_start`。"""
    if os.name != "nt":
        return {"state": "failed_to_start", "exit_code": None}
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    see_mask_nocloseprocess, see_mask_noasync, sw_shownormal = 0x40, 0x100, 1
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    info.fMask = see_mask_nocloseprocess | see_mask_noasync
    info.lpVerb = "runas"
    info.lpFile = str(path)
    info.lpParameters = " ".join(args)
    info.lpDirectory = str(path.parent)
    info.nShow = sw_shownormal
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        return {
            "state": "declined" if err == ERROR_CANCELLED else "failed_to_start",
            "exit_code": None,
        }
    if not info.hProcess:
        return {"state": "failed_to_start", "exit_code": None}
    try:
        wait_timeout = 0x102
        if k32.WaitForSingleObject(info.hProcess, int(wait_s * 1000)) == wait_timeout:
            return {"state": "timeout", "exit_code": None}
        code = wintypes.DWORD()
        if not k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            return {"state": "failed_to_start", "exit_code": None}
        return {"state": "done", "exit_code": int(code.value)}
    finally:
        k32.CloseHandle(info.hProcess)


# =========================================================================== 安装
def work_root(h: SystemComponentHooks | None = None) -> Path:
    hooks = _hooks(h)
    return (hooks.work_root or (lambda: config.data_dir() / "cache" / "system_components"))()


def _remove_tree(path: Path) -> bool:
    """删一个一次性目录；删不掉回 False（不吞异常成「已删」）。"""
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return True
    except OSError as exc:
        LOG.warning("system component workdir not removed: %s", type(exc).__name__)
        return False
    return True


def sweep_stale(root: Path, now: float | None = None) -> None:
    """清掉上次遗留的下载目录（超过一天）。只动 `root` 的直接子目录；任何失败都不影响本次。"""
    now = time.time() if now is None else now
    try:
        for child in root.iterdir():
            try:
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and now - child.stat().st_mtime > STALE_AFTER_S
                ):
                    _remove_tree(child)
            except OSError:
                continue
    except OSError:
        return


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def install(
    comp: Component,
    h: SystemComponentHooks | None = None,
    cancel: threading.Event | None = None,
    python: str | None = None,
) -> Outcome:
    """装一个 auto 项。调用方（工具壳）已确认：id 在清单、平台适用、mode=auto、没装、用户点过头。"""
    hooks = _hooks(h)
    if comp.mode != MODE_AUTO or comp.elevation is None:
        return Outcome(False, CODE_NOT_AUTO, "This component is not installed by Tavotto.")
    if platform_of(hooks) not in comp.platforms:
        return Outcome(False, CODE_WRONG_PLATFORM, "This component is not for this computer.")
    kind = comp.elevation["kind"]
    if kind == ELEVATION_SHELL_RUNAS:
        return _install_runas(comp, hooks, cancel, python)
    return _install_system_prompt(comp, hooks, cancel, python)


def _cancelled(cancel: threading.Event | None) -> bool:
    return cancel is not None and cancel.is_set()


def _cancel_outcome() -> Outcome:
    return Outcome(
        False, CODE_CANCELLED, "Cancelled before the installer was started; nothing was installed."
    )


def _install_runas(
    comp: Component, hooks: SystemComponentHooks, cancel: threading.Event | None, python: str | None
) -> Outcome:
    assert comp.elevation is not None
    src = comp.source
    root = work_root(hooks)
    sweep_stale(root)
    work = root / secrets.token_hex(8)
    keep = False  # 超时后安装器可能还在跑：文件留着，不删
    try:
        work.mkdir(parents=True)
        path = work / src["filename"]
        download = hooks.download or default_download
        try:
            download(src, path, cancel)
        except DownloadError as exc:
            return Outcome(False, exc.code, "The installer could not be downloaded.")
        except Exception:  # noqa: BLE001
            return Outcome(False, CODE_DOWNLOAD_FAILED, "The installer could not be downloaded.")
        if _cancelled(cancel):
            return _cancel_outcome()
        check = hooks.check_signature or (lambda p, spec: default_check_signature(p, spec, cancel))
        try:
            with (hooks.lock_file or default_lock_file)(path):
                if _cancelled(cancel):
                    return _cancel_outcome()
                digest = _sha256(path)
                try:
                    info = check(path, src["signer"])
                except Exception:  # noqa: BLE001 - 校验起不来 = 没通过
                    if _cancelled(cancel):
                        return _cancel_outcome()
                    return Outcome(
                        False,
                        CODE_SIGNATURE_CHECK_FAILED,
                        "The installer's signature could not be checked, so it was not run.",
                    )
                if _cancelled(cancel):
                    return _cancel_outcome()
                bad = judge_signature(info, src["signer"])
                if bad is not None:
                    return Outcome(
                        False,
                        bad,
                        "The downloaded installer did not pass the signature check and was deleted.",
                    )
                if _sha256(path) != digest:
                    return Outcome(
                        False, CODE_FILE_CHANGED, "The installer changed after it was checked."
                    )
                # 提权安装器会从自己所在目录加载 DLL：启动前目录里只许有这一个文件（文件锁管不到同目录里新放进来的 DLL）
                if sorted(p.name for p in work.iterdir()) != [src["filename"]]:
                    return Outcome(
                        False,
                        CODE_WORKDIR_CHANGED,
                        "Something else appeared next to the installer, so it was not run.",
                    )
                if _cancelled(cancel):  # 弹 UAC 前的最后一刻
                    return _cancel_outcome()
                res = (hooks.launch_elevated or default_launch_elevated)(
                    path, list(comp.elevation["args"]), float(comp.elevation["wait_s"])
                )
        except OSError:
            return Outcome(False, CODE_LOCK_FAILED, "The installer could not be held for checking.")
        state = res.get("state") if isinstance(res, dict) else None
        code = res.get("exit_code") if isinstance(res, dict) else None
        if state == "declined":
            return Outcome(
                False,
                CODE_DECLINED_BY_OS,
                "The system authorization dialog was declined; nothing was installed.",
            )
        if state == "timeout":
            keep = True
            return Outcome(
                False,
                CODE_STILL_RUNNING,
                "The installer is still running. Do not call install_system_component again for it (that opens "
                "another card); call ask_user_to_install with the same id to wait for the user to say it is "
                "done, or finish.",
            )
        if state != "done":
            return Outcome(False, CODE_LAUNCH_FAILED, "The installer could not be started.")
        reboot = code in EXIT_REBOOT_REQUIRED
        if is_installed(comp, hooks, python):
            return Outcome(
                True, "installed", "Installed and verified.", exit_code=code, reboot=reboot
            )
        if code in (0, *EXIT_REBOOT_REQUIRED, EXIT_NEWER_PRESENT):
            return Outcome(
                False,
                CODE_NOT_VERIFIED,
                "The installer finished but the component is not found yet"
                + (" (a restart may be needed)." if reboot else "."),
                exit_code=code,
                reboot=reboot,
            )
        return Outcome(
            False, CODE_INSTALLER_FAILED, "The installer reported a failure.", exit_code=code
        )
    except OSError:
        return Outcome(False, CODE_LAUNCH_FAILED, "The installer could not be prepared.")
    finally:
        if not keep:
            _remove_tree(work)


def _install_system_prompt(
    comp: Component, hooks: SystemComponentHooks, cancel: threading.Event | None, python: str | None
) -> Outcome:
    assert comp.elevation is not None
    el = comp.elevation
    sleep = hooks.sleep or time.sleep
    now = hooks.monotonic or time.monotonic
    try:
        _run(hooks, list(el["argv"]), 30.0)  # 退出码不重要：系统弹窗是异步的，成败以 verify 为准
    except (OSError, subprocess.SubprocessError):
        return Outcome(False, CODE_LAUNCH_FAILED, "The system installer could not be opened.")
    deadline = now() + float(el["wait_s"])
    while True:
        if is_installed(comp, hooks, python):
            return Outcome(True, "installed", "Installed and verified.")
        if cancel is not None and cancel.is_set():
            return Outcome(
                False, CODE_CANCELLED, "Cancelled while waiting for the system installer."
            )
        if now() >= deadline:
            return Outcome(
                False,
                CODE_NOT_FINISHED,
                "The system installer has not finished (the user may still be answering its dialog). Do not call "
                "install_system_component again for it (that opens another card); call ask_user_to_install with "
                "the same id to wait for the user to say it is done, or finish.",
            )
        sleep(float(el["poll_s"]))
