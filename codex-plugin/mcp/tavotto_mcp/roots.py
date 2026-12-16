"""可信工作区根的选择与 MCP ``roots/list`` 兼容层。

工具参数里的路径来自模型，不能反过来成为授权边界。这里把「宿主允许 Tavotto
看哪里」收成一个进程内权威：显式配置优先，其次是宿主在旧版 MCP 握手里声明并
通过 ``roots/list`` 返回的目录；没有 Roots 但支持 elicitation 的 host 可以把一个
规范路径展示给用户、得到连接内确认，再往后才是兼容环境变量与安全的 cwd。

MCP Roots 从协议版本 2026-07-28 起已弃用；Tavotto 仍在 2025-era stdio 连接上
支持它，目的是兼容会提供 workspace roots 的 Codex host，而不是把它当长期唯一
配置面。新 host 可用用户确认、环境变量或服务器配置传根。

纯标准库。
"""

from __future__ import annotations

import ntpath
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

ROOTS_ENV = "TAVOTTO_MCP_ROOTS"
#: 「接入 AI 编辑器」按钮给不报项目目录的宿主写的兜底（维护者 2026-11-05，ADR 0009 §1b）：``local`` = 宿主什么目录
#: 都没给时，范围是**本机任意位置**——用户的数据可能在任何盘、任何目录，不替用户加锁；只拦凭据类文件（硬拦在
#: ``bridge`` 里，用引擎 ``readscope`` 那一份黑名单：``.env*``、私钥形状、凭据目录、浏览器登录数据、Tavotto 的密钥
#: 文件）。它排在宿主自己给的来源之后、cwd 之前，不扩宽 ``TAVOTTO_MCP_ROOTS``。
#: 与 ``tavotto.engine.hostconnect`` 的同名常量同源。
SCOPE_ENV = "TAVOTTO_MCP_SCOPE"
SCOPE_LOCAL = "local"
SOURCE_LOCAL_SCOPE = "local_scope"


def local_scope_requested() -> bool:
    return (os.environ.get(SCOPE_ENV) or "").strip().lower() == SCOPE_LOCAL


def local_roots() -> tuple[str, ...]:
    """本机的文件系统根：POSIX 是 ``/``；Windows 是现有的每个盘符根（诊断里列出来；判范围不靠它，见 ``bridge._in_scope``）。"""
    if os.name != "nt":
        return (os.path.abspath(os.sep),)
    lister = getattr(os, "listdrives", None)
    if callable(lister):
        try:
            return tuple(lister())
        except OSError:
            pass
    return tuple(f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.isdir(f"{c}:\\"))


WORKSPACE_ENVS = (
    "TAVOTTO_MCP_WORKSPACE",
    "CODEX_WORKSPACE_ROOT",
    "CODEX_PROJECT_ROOT",
    "CODEX_WORKSPACE_DIR",
)

#: 宿主给了空文件夹时并入桌面当前项目（ADR 0009 §1c）。来源后缀、桌面状态闭集、查询缓存时长。
SOURCE_DESKTOP_SUFFIX = "+desktop_project"
DESKTOP_APPLIED = "applied"
DESKTOP_OFF = (
    "desktop_off"  # 桌面没运行 / 不可用（没凭据、pid 已死、拒连、超时、401 / 404、坏 JSON）
)
DESKTOP_NO_PROJECT = "no_project"  # 桌面开着但没有可并入的项目
DESKTOP_NOT_EMPTY = "not_empty"
DESKTOP_NOT_APPLICABLE = "not_applicable"
DESKTOP_QUERY_TTL_S = 2.0
#: 判「空」时忽略的名字：点开头的条目另算；这些只用于判空，不影响它作为根的资格。
_EMPTY_IGNORED_NAMES = frozenset({"thumbs.db", "desktop.ini"})


def desktop_union_source(source: str) -> bool:
    """并入桌面项目只对这几档宿主来源生效；显式配置、用户确认的目录、本机兜底都不适用（ADR 0009 §1c）。"""
    return source in {"mcp_roots", "cwd"} or source.startswith("workspace_env:")


def is_effectively_empty(path: str) -> bool:
    """目录里没有任何有意义的条目（只看一层）。

    忽略点开头的条目（`.DS_Store`、`.git`、宿主元数据）、`Thumbs.db`、`desktop.ini`、`~$*`；
    只含空子目录按「不空」；读目录失败按「不空」（失败封闭，不扩范围）。"""
    try:
        with os.scandir(path) as it:
            for entry in it:
                name = entry.name
                if name.startswith(".") or name.startswith("~$"):
                    continue
                if name.lower() in _EMPTY_IGNORED_NAMES:
                    continue
                return False
    except OSError:
        return False
    return True


# --------------------------- 工作区授权失败的分档 ---------------------------
#: 授权失败**不是一件事**（issue #173）。真实现场：宿主在 initialize 里声明了
#: ``elicitation``，却从没把确认框送到用户面前；server 把这次「没回应」报成了
#: 「用户拒绝」，于是用户被要求「再点一次」——而根本没有框可以点。
#:
#: **「宿主没回应」是独立一档**，不许并进相邻取值：它和「用户拒绝」的下一步
#: 正好相反（一个要去查宿主接线，一个只要再问一次）。下面这张表是「授权失败
#: 长什么样」的唯一出处：一个稳定 code ↔ 一个处置 ↔ 一句说得出「下一步做
#: 什么」的措辞。调用方只准从表里取，不许现编字符串，也不许把 code 当文案
#: 直接念给用户。

#: 处置（谁该动手）是闭集。
ASK_USER_AGAIN = "ask_user_again"
FIX_HOST_WIRING = "fix_host_wiring"
NARROW_THE_PATH = "narrow_the_path"
CONFIGURE_ROOTS = "configure_roots"
SEND_ABSOLUTE_PATH = "send_absolute_path"
DISPOSITIONS = (
    ASK_USER_AGAIN,
    FIX_HOST_WIRING,
    NARROW_THE_PATH,
    CONFIGURE_ROOTS,
    SEND_ABSOLUTE_PATH,
)

#: 「改完环境变量之后」要重启的对象。不只 Codex：Cursor / Claude / VS Code / Trae … 用的是
#: 同一个 server，变量写在各自的 MCP 配置里（`integrations/configure.py` 生成）。
RESTART_HOST = "重启 MCP 宿主（Codex，或你配置 Tavotto 的那个编辑器 / 客户端里的 tavotto 服务）"

CODE_CONFIRMATION_DECLINED = "workspace_confirmation_declined"
CODE_CONFIRMATION_CANCELLED = "workspace_confirmation_cancelled"
CODE_CONFIRMATION_UNCHECKED = "workspace_confirmation_unchecked"
CODE_CONFIRMATION_NO_RESPONSE = "workspace_confirmation_no_response"
CODE_CONFIRMATION_AUTO_DECLINED = "workspace_confirmation_auto_declined"
CODE_CONFIRMATION_ERROR = "workspace_confirmation_error"
CODE_CONFIRMATION_STALE = "workspace_confirmation_stale"
CODE_CONFIRMATION_REQUIRED = "workspace_confirmation_required"
CODE_ROOTS_NO_RESPONSE = "workspace_roots_no_response"
CODE_ROOTS_ERROR = "workspace_roots_error"
CODE_NO_WORKSPACE_ROOT = "no_workspace_root"
CODE_PATH_OUT_OF_SCOPE = "path_out_of_scope"
CODE_AMBIGUOUS_ROOT = "ambiguous_workspace_root"
CODE_ROOT_TOO_BROAD = "workspace_root_too_broad"
CODE_PATH_DENIED = "path_denied"
CODE_EMPTY_DESKTOP_OFF = "workspace_empty_desktop_off"
CODE_EMPTY_DESKTOP_OTHER = "workspace_empty_desktop_other"


@dataclass(frozen=True)
class WorkspaceFailure:
    """一档授权失败：稳定 code + 处置 + 人话的下一步。"""

    code: str
    disposition: str
    summary: str
    next_step: str

    def payload(self) -> dict:
        return {
            "code": self.code,
            "disposition": self.disposition,
            "next_step": self.next_step,
        }


def _failure(code: str, disposition: str, summary: str, next_step: str) -> WorkspaceFailure:
    assert disposition in DISPOSITIONS, disposition
    return WorkspaceFailure(code, disposition, summary, next_step)


#: 两条「空文件夹 + 桌面」失败话术的英文对照（给英文宿主 / 日志；`bridge.check_scope` 以 `message_en` / `recovery_en` 带出）。
EMPTY_DESKTOP_EN: dict[str, tuple[str, str]] = {
    CODE_EMPTY_DESKTOP_OFF: (
        "This workspace is a new empty folder, and the Tavotto desktop app is not running or has no project open, "
        "so the project to work on cannot be determined.",
        "Ask the user to open the project in the Tavotto desktop app and retry, or to choose the project folder "
        "as the workspace in the host. Do not retry the same path with a different spelling.",
    ),
    CODE_EMPTY_DESKTOP_OTHER: (
        "This workspace is a new empty folder, so Tavotto allows the projects open in the desktop app instead; "
        "this path is not inside any of them.",
        "Ask the user to open this project in the Tavotto desktop app and retry, or use a path inside an open "
        "project (see roots).",
    ),
}


WORKSPACE_FAILURES: dict[str, WorkspaceFailure] = {
    entry.code: entry
    for entry in (
        _failure(
            CODE_CONFIRMATION_DECLINED,
            ASK_USER_AGAIN,
            "用户在工作区确认框里拒绝了这个目录。",
            "换一个目录再问一次，或请用户把 "
            f"{ROOTS_ENV} 设成工作目录后{RESTART_HOST}；不要自动循环重试。",
        ),
        _failure(
            CODE_CONFIRMATION_UNCHECKED,
            ASK_USER_AGAIN,
            "用户点了确认，但没有勾选「允许 Tavotto 访问这个目录」，所以没有授权。",
            "请用户确认是否要批准这个目录：若是，请重新打开并先勾选「允许 Tavotto 访问这个目录」"
            f"再确认；若否，换一个目录，或把 {ROOTS_ENV} 设成工作目录后{RESTART_HOST}；"
            "不要自动重试。",
        ),
        _failure(
            CODE_CONFIRMATION_CANCELLED,
            ASK_USER_AGAIN,
            "工作区确认框被关掉了，没有作出选择。",
            "在可交互会话里请用户重新发起这次打开并批准；非交互会话"
            f"（codex exec）拿不到确认，请改用 {ROOTS_ENV}。不要自动循环重试。",
        ),
        _failure(
            CODE_CONFIRMATION_NO_RESPONSE,
            FIX_HOST_WIRING,
            "宿主声明支持工作区确认，却没有把确认框送到用户面前（超时或连接中断）。",
            "这不是用户拒绝——再让用户点一次也不会出现提示。请检查宿主的 "
            "elicitation 接线（版本、权限、是不是非交互模式），或直接把 "
            f"{ROOTS_ENV} 设成工作目录后{RESTART_HOST}。",
        ),
        _failure(
            CODE_CONFIRMATION_AUTO_DECLINED,
            FIX_HOST_WIRING,
            "宿主没有把确认框送到用户面前，而是按自己的审批设置直接替用户回了拒绝。",
            "这不是用户拒绝——再让用户点一次也不会出现提示。Codex 的「完全访问」权限"
            "（approval_policy = never）、没开 mcp_elicitations 的 granular 审批、非交互的 "
            "codex exec 都会这样：请用户在可交互会话里把权限切到「请求批准」后重新打开，"
            f"或把 {ROOTS_ENV} 设成项目目录后{RESTART_HOST}。不要自动循环重试。",
        ),
        _failure(
            CODE_CONFIRMATION_ERROR,
            FIX_HOST_WIRING,
            "宿主收下了工作区确认请求，却回了一个错误。",
            "这是宿主侧的问题，不是用户拒绝。看宿主日志确认 elicitation 是否可用，"
            f"或改用 {ROOTS_ENV} 显式配置根目录。",
        ),
        _failure(
            CODE_CONFIRMATION_STALE,
            ASK_USER_AGAIN,
            "用户批准的目录在授权落地前变了（被删除、被换成别的 symlink 目标，或已不是目录）。",
            "重新核对项目路径后再打开一次，让用户对新的规范路径重新批准。",
        ),
        _failure(
            CODE_CONFIRMATION_REQUIRED,
            SEND_ABSOLUTE_PATH,
            "宿主支持工作区确认，但还没有可以展示给用户的目录。",
            "用一个绝对、已存在的项目路径重新调用 tavotto_open_figure，"
            "Tavotto 会把这条完整路径显示出来请用户批准；不要猜测授权结果。",
        ),
        _failure(
            CODE_ROOTS_NO_RESPONSE,
            FIX_HOST_WIRING,
            "宿主声明支持 MCP roots，却没有回应工作区目录查询（超时或连接中断）。",
            "这不是用户拒绝，也不是没配置——请检查宿主的 roots 接线，或直接把 "
            f"{ROOTS_ENV} 设成工作目录后{RESTART_HOST}。",
        ),
        _failure(
            CODE_ROOTS_ERROR,
            FIX_HOST_WIRING,
            "宿主声明支持 MCP roots，但查询工作区目录时回了一个错误。",
            f"这是宿主侧的问题。看宿主日志，或改用 {ROOTS_ENV} 显式配置根目录。",
        ),
        _failure(
            CODE_NO_WORKSPACE_ROOT,
            CONFIGURE_ROOTS,
            "宿主既没有给出工作区目录，也不支持工作区确认。",
            f"把 {ROOTS_ENV} 设成你的项目目录（多个用 {os.pathsep} 分隔）后{RESTART_HOST}再试。",
        ),
        _failure(
            CODE_PATH_OUT_OF_SCOPE,
            NARROW_THE_PATH,
            "这条路径不在当前允许的工作区范围内。",
            "改用允许的根之内的路径；确实要放开别的目录，就把 "
            f"{ROOTS_ENV} 设成它们（{os.pathsep} 分隔）后{RESTART_HOST}。",
        ),
        _failure(
            CODE_PATH_DENIED,
            NARROW_THE_PATH,
            "这条路径是凭据类文件或在凭据目录里（.env、私钥、SSH / 云服务凭据、浏览器登录数据等），Tavotto 不碰它。",
            "改用别的路径；不要换着写法重试同一个位置。",
        ),
        _failure(
            CODE_ROOT_TOO_BROAD,
            CONFIGURE_ROOTS,
            "给出的工作区是整个用户主目录（或它的上级目录），Tavotto 不接受这么宽的授权范围。",
            "在具体的项目目录里启动宿主（或在宿主里打开项目目录），或把 "
            f"{ROOTS_ENV} 设成项目目录后{RESTART_HOST}。",
        ),
        _failure(
            CODE_EMPTY_DESKTOP_OFF,
            CONFIGURE_ROOTS,
            "此工作区是新建的空文件夹，且 Tavotto 桌面版未运行或尚未打开项目，无法确定要处理的项目。",
            "请用户先在 Tavotto 桌面版中打开该项目后重试，或在宿主中将项目所在文件夹选为工作区；"
            "不要换写法重试同一路径。",
        ),
        _failure(
            CODE_EMPTY_DESKTOP_OTHER,
            NARROW_THE_PATH,
            "此工作区是新建的空文件夹，Tavotto 因此改用桌面版中已打开的项目；该路径不在其中。",
            "请用户先在 Tavotto 桌面版中打开该项目后重试；若路径本应属于已打开的项目，请改用其中的路径（见 roots）。",
        ),
        _failure(
            CODE_AMBIGUOUS_ROOT,
            SEND_ABSOLUTE_PATH,
            "同时有多个可信工作区根，相对路径没有唯一解释。",
            "改传绝对路径。",
        ),
    )
}

#: 连接内确认状态 → 失败档。``accepted`` / ``unsupported`` / ``unavailable``
#: 不在表里：前者没失败，后两者归 ``no_workspace_root``（宿主根本没这条路）。
_CONFIRMATION_FAILURE_CODES = {
    "available": CODE_CONFIRMATION_REQUIRED,
    "declined": CODE_CONFIRMATION_DECLINED,
    "cancelled": CODE_CONFIRMATION_CANCELLED,
    "unchecked": CODE_CONFIRMATION_UNCHECKED,
    "no_response": CODE_CONFIRMATION_NO_RESPONSE,
    "auto_declined": CODE_CONFIRMATION_AUTO_DECLINED,
    # 调用方明确给了绝对路径，只是它是主目录（或上级）：不是「还没确认」，重试同一个路径没用
    "too_broad": CODE_ROOT_TOO_BROAD,
    "error": CODE_CONFIRMATION_ERROR,
    "stale": CODE_CONFIRMATION_STALE,
}


def _within(path: str, root: str) -> bool:
    try:
        common = os.path.commonpath([path, root])
        return os.path.normcase(common) == os.path.normcase(root)
    except ValueError:  # Windows 上跨盘符 commonpath 会抛
        return False


def _windows_absolute_realpath(path: str, resolver) -> str:
    """不用进程 cwd 解析一个 Windows 绝对路径。

    CPython 的 ``ntpath.realpath`` 会在判断路径是否绝对之前无条件读取 cwd；
    插件更新替换掉旧 cwd 后，这会让一个完全合法的绝对 workspace path 也抛
    ``FileNotFoundError``。Windows 自己的 ``_getfinalpathname`` 不需要 cwd，
    所以这里直接解析最长的现存祖先，再接回尚未创建的尾部。权限等非
    ``not found`` 错误仍然原样抛出，不能用词法路径降级绕过 symlink/junction。
    """
    normalized = ntpath.normpath(path)
    prefix = "\\\\?\\"
    unc_prefix = "\\\\?\\UNC\\"
    had_prefix = ntpath.normcase(normalized).startswith(ntpath.normcase(prefix))
    probe = normalized
    tail: list[str] = []
    while True:
        try:
            resolved = resolver(probe)
            break
        except OSError as exc:
            if not isinstance(exc, FileNotFoundError) and getattr(exc, "winerror", None) not in {
                2,
                3,
            }:
                raise
            parent, name = ntpath.split(probe)
            if not name or parent == probe:
                raise
            tail.append(name)
            probe = parent
    for name in reversed(tail):
        resolved = ntpath.join(resolved, name)
    resolved = ntpath.normpath(resolved)
    if not had_prefix:
        folded = ntpath.normcase(resolved)
        if folded.startswith(ntpath.normcase(unc_prefix)):
            resolved = "\\\\" + resolved[len(unc_prefix) :]
        elif folded.startswith(ntpath.normcase(prefix)):
            resolved = resolved[len(prefix) :]
    return resolved


def canonical_path(path: str) -> str:
    """等价于 ``realpath``，但 Windows 绝对路径不依赖一个仍存在的 cwd。"""
    raw = os.path.expanduser(str(path))
    try:
        return os.path.realpath(raw)
    except FileNotFoundError:
        if os.name != "nt" or not ntpath.isabs(raw):
            raise
        resolver = getattr(os.path, "_getfinalpathname", None)
        if not callable(resolver):
            raise
        return _windows_absolute_realpath(raw, resolver)


#: 授权根里拒绝主目录时的说明。`failure()` 靠它认出「被拒是因为太宽」这一档。
HOME_REJECTED = "是用户主目录或它的上级目录，范围太宽"


def home_dirs() -> tuple[str, ...]:
    """当前账户的主目录（规范路径）。

    与 `integrations/configure.py` 的 `_home_dirs` 同一判据（`tests/test_mcp_roots.py` 对拍）：
    不只信环境变量——`env -i` 或服务启动器下 HOME / USERPROFILE 可能不在，所以再问 POSIX 的
    账户数据库与 `expanduser`，几处都收。
    """
    found: list[str] = []
    cands = [os.environ.get("HOME"), os.environ.get("USERPROFILE")]
    drive, path = os.environ.get("HOMEDRIVE"), os.environ.get("HOMEPATH")
    if drive and path:
        cands.append(drive + path)
    try:
        import pwd  # noqa: PLC0415 — Windows 上没有

        cands.append(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, AttributeError):
        pass
    expanded = os.path.expanduser("~")
    if expanded != "~":
        cands.append(expanded)
    for cand in cands:
        if cand and os.path.isdir(cand):
            try:
                real = canonical_path(cand)
            except OSError:
                continue
            if real not in found:
                found.append(real)
    return tuple(found)


def contains_home(path: str) -> bool:
    """``path`` 是主目录本身或它的上级（主目录的子目录不算）。

    主语是**授权根**：任何一个入口（``TAVOTTO_MCP_ROOTS``、``roots/list``、用户确认、
    宿主工作区变量、cwd 兜底）交来的目录。MiniMax Code 走插件时 ``roots/list`` 回的就是
    home，WorkBuddy / MiniMax 的插件进程 cwd 也可能是 home——「用户级配置」≠「允许读整个
    用户目录」（ADR 0109，与配置生成器 ``validate_project_root`` 同一条线）。
    """
    return any(_within(home, path) for home in home_dirs())


def is_filesystem_root(path: str) -> bool:
    """判断 POSIX 根、盘符根或 UNC share 根，不读取当前工作目录。"""
    normalized = os.path.normpath(path)
    if not os.path.isabs(normalized):
        return False
    return os.path.normcase(os.path.dirname(normalized)) == os.path.normcase(normalized)


@dataclass(frozen=True)
class RootSnapshot:
    """一次不可变的授权根选择结果。"""

    roots: tuple[str, ...]
    source: str
    generation: int
    warnings: tuple[str, ...] = ()

    def payload(self) -> dict:
        return {
            "roots": list(self.roots),
            "source": self.source,
            "generation": self.generation,
            "warnings": list(self.warnings),
        }


class RootAuthority:
    """选择可信根，并记录宿主 workspace capabilities 的真实运行时状态。"""

    def __init__(self, plugin_dir: str) -> None:
        self.plugin_dir = canonical_path(plugin_dir)
        self._lock = threading.RLock()
        #: 问桌面「此刻打开着哪些项目」的回调（桥注入；`None` = 不启用）。返回路径列表，桌面不可用返回 `None`；
        #: 不随 `reset()` 清掉——它是接线，不是连接状态。
        self._desktop_provider: Callable[[], list[str] | None] | None = None
        self.reset()

    def set_desktop_provider(self, provider: Callable[[], list[str] | None] | None) -> None:
        with self._lock:
            self._desktop_provider = provider

    def reset(self) -> None:
        """清掉当前 MCP 连接的状态（公开给测试，也用于重复 initialize）。"""
        with self._lock:
            self._client_protocol: str | None = None
            self._client_name: str | None = None
            self._client_version: str | None = None
            self._client_capability_keys: tuple[str, ...] = ()
            self._client_elicitation = False
            self._client_sampling = False
            self._user_binding_state = "unavailable"
            self._user_root: str | None = None
            self._user_binding_error: str | None = None
            self._protocol_supported = False
            self._protocol_list_changed = False
            self._protocol_state = "uninitialized"
            self._protocol_roots: tuple[str, ...] = ()
            self._protocol_error: str | None = None
            self._protocol_warnings: tuple[str, ...] = ()
            self._generation = 0
            self._last_identity: tuple[str, tuple[str, ...], tuple[str, ...]] | None = None
            self._clear_desktop_unlocked()

    def _clear_desktop_unlocked(self) -> None:
        #: 宿主根 → 第一次看到它时是不是空的；之后冻结（ADR 0009 §1c），重新 initialize 才清零
        self._empty_frozen: dict[str, bool] = {}
        #: 本连接内放行过的桌面项目（单调只增、已验证）与查询结果
        self._desktop_projects: tuple[str, ...] = ()
        self._desktop_warnings: tuple[str, ...] = ()
        self._desktop_query: str = DESKTOP_OFF
        self._desktop_checked_at: float | None = None

    def observe_client(
        self, protocol_version: str | None, capabilities: Any, client_info: Any
    ) -> None:
        """记录 initialize 中由宿主自己声明的 capability；不猜。"""
        caps = capabilities if isinstance(capabilities, dict) else {}
        roots_cap = caps.get("roots")
        supported = isinstance(roots_cap, dict)
        info = client_info if isinstance(client_info, dict) else {}
        with self._lock:
            self._client_protocol = str(protocol_version or "") or None
            self._client_name = str(info.get("name") or "") or None
            self._client_version = str(info.get("version") or "") or None
            self._client_capability_keys = tuple(sorted(str(key) for key in caps))
            self._client_elicitation = isinstance(caps.get("elicitation"), dict)
            self._client_sampling = isinstance(caps.get("sampling"), dict)
            self._user_binding_state = "available" if self._client_elicitation else "unsupported"
            self._user_root = None
            self._user_binding_error = None
            self._protocol_supported = supported
            self._protocol_list_changed = bool(supported and roots_cap.get("listChanged"))
            self._protocol_state = "pending" if supported else "unsupported"
            self._protocol_roots = ()
            self._protocol_error = None
            self._protocol_warnings = ()
            self._clear_desktop_unlocked()
        # 初始化时立刻取一次根快照并冻结「是不是空的」：Agent 往往在第一次调用 Tavotto 之前就已往文件夹里写了东西
        # （roots/list 给的根要到第一次调用才知道，届时才冻结）。
        with self._lock:
            host, source, _ = self._select_host_unlocked()
            self._applicable_unlocked(host, source)

    def mark_protocol_stale(self) -> None:
        with self._lock:
            if self._protocol_supported:
                self._protocol_state = "stale"
                self._protocol_error = None

    def protocol_request_needed(self) -> bool:
        """是否应在当前 client request 内嵌套发一次 ``roots/list``。"""
        # 明确配置是最高权威；哪怕值写坏，也应 fail-closed 而不是悄悄换来源。
        if (os.environ.get(ROOTS_ENV) or "").strip():
            return False
        with self._lock:
            return self._protocol_supported and self._protocol_state in {
                "pending",
                "stale",
                "error",
                "no_response",
            }

    def client_elicitation(self) -> bool:
        """宿主在 initialize 里声明了 ``elicitation`` 能力（数据出图的选择题据此决定弹框还是交给 Agent 转问，ADR 0236 §四）。"""
        with self._lock:
            return self._client_elicitation

    def user_binding_candidate(self, target: Any) -> str | None:
        """返回可展示给用户确认的精确目录；不能安全确认就返回 ``None``。

        ``target`` 来自模型，所以这里只把它变成候选值，绝不在这个方法里授予
        权限。相对路径在没有可信根时也没有稳定语义（进程 cwd 是插件目录），
        因而必须让调用方改传绝对路径。
        """
        if not isinstance(target, str) or not target.strip():
            return None
        raw = os.path.expanduser(target.strip())
        if not os.path.isabs(raw):
            return None
        with self._lock:
            if not self._client_elicitation or self._protocol_supported:
                return None
            if self._user_binding_state == "too_broad":
                # 上一次给的是主目录；这一次换了路径，就按新路径重新判
                self._user_binding_state = "available"
                self._user_binding_error = None
        # 显式服务器配置是管理员边界，不允许一次交互把它扩宽。
        if (os.environ.get(ROOTS_ENV) or "").strip():
            return None
        try:
            real = canonical_path(raw)
            if not os.path.exists(real):
                return None
            candidate = real if os.path.isdir(real) else os.path.dirname(real)
            candidate = self._normalise_dir(candidate)
            if contains_home(candidate):
                # 记下原因：否则下游只看到「还没确认」，让调用方「改传绝对路径重试」，而它给的
                # 本来就是绝对路径（ADR 0109）。已绑定的目录不受影响。
                with self._lock:
                    if self._user_root is None:
                        self._user_binding_state = "too_broad"
                        self._user_binding_error = f"{candidate} {HOME_REJECTED}"
                return None
            if is_filesystem_root(candidate) or _within(candidate, self.plugin_dir):
                return None
        except (OSError, ValueError):
            return None
        snap = self.snapshot()
        if any(_within(real, root) for root in snap.roots):
            return None
        return candidate

    def accept_user_binding(self, candidate: str) -> bool:
        """在 host 回报用户明确同意后，绑定本连接内的一个精确目录。"""
        try:
            real = self._normalise_dir(candidate)
            if is_filesystem_root(real):
                raise ValueError("不接受文件系统根目录")
            if contains_home(real):
                raise ValueError(f"{real} {HOME_REJECTED}")
            if _within(real, self.plugin_dir):
                raise ValueError("指向插件缓存目录，不是用户工作区")
        except (OSError, ValueError) as exc:
            self.fail_user_binding(f"确认后的目录已失效：{exc}", state="stale")
            return False
        # 防止确认框显示后目录被换成另一个 symlink 目标。
        if real != candidate:
            self.fail_user_binding("确认期间目录的规范路径发生变化", state="stale")
            return False
        with self._lock:
            if not self._client_elicitation:
                return False
            self._user_root = real
            self._user_binding_state = "accepted"
            self._user_binding_error = None
        return True

    def fail_user_binding(self, message: str, *, state: str = "error") -> None:
        with self._lock:
            self._user_root = None
            self._user_binding_state = state
            self._user_binding_error = str(message)

    def accept_protocol_result(self, result: Any) -> None:
        """校验 ``roots/list`` 结果并原子替换，不接受非本地 URI/文件。"""
        if not isinstance(result, dict) or not isinstance(result.get("roots"), list):
            self.fail_protocol("roots/list 响应缺少 roots 数组")
            return
        accepted: list[str] = []
        warnings: list[str] = []
        for index, item in enumerate(result["roots"]):
            if not isinstance(item, dict) or not isinstance(item.get("uri"), str):
                warnings.append(f"root[{index}] 缺少 file:// uri，已忽略")
                continue
            try:
                path = self._path_from_file_uri(item["uri"])
                real = self._normalise_dir(path)
                if is_filesystem_root(real):
                    raise ValueError("不接受文件系统根目录")
                if contains_home(real):
                    raise ValueError(f"{real} {HOME_REJECTED}")
                if _within(real, self.plugin_dir):
                    raise ValueError("指向插件缓存目录，不是用户工作区")
            except (OSError, ValueError) as exc:
                warnings.append(f"root[{index}] 无效：{exc}")
                continue
            if real not in accepted:
                accepted.append(real)
        with self._lock:
            self._protocol_roots = tuple(accepted)
            self._protocol_state = "ready"
            self._protocol_error = None
            self._protocol_warnings = tuple(warnings)

    def fail_protocol(self, message: str, *, state: str = "error") -> None:
        """``roots/list`` 失败。

        ``state`` 区分「宿主根本没回应」（``no_response``：超时、EOF、没有可等待
        的传输）与「宿主回了一个错误」（``error``）。合并这两者会让「声明了
        capability 却没接线」的宿主看起来像「用户没批准」，处置就反了。
        """
        with self._lock:
            if not self._protocol_supported:
                return
            self._protocol_roots = ()
            self._protocol_state = state
            self._protocol_error = str(message)

    def snapshot(self) -> RootSnapshot:
        self._refresh_desktop()
        with self._lock:
            roots, source, warnings = self._select_unlocked()
            identity = (source, roots, warnings)
            if identity != self._last_identity:
                self._generation += 1
                self._last_identity = identity
            return RootSnapshot(roots, source, self._generation, warnings)

    def failure(self) -> WorkspaceFailure:
        """一个可信根都没有时，这次失败属于哪一档（issue #173）。

        **各档的处置互相相反**，所以这里按「谁该动手」分类，绝不合并：宿主没
        回应时再让用户点一次是白点，用户拒绝时去查宿主接线是白查。判据的主语
        是**这条连接此刻的授权来源**，不是模型传了什么路径。
        """
        snap = self.snapshot()
        source = snap.source
        if any(HOME_REJECTED in w for w in snap.warnings):
            # 有目录、只是太宽：与「宿主什么都没给」处置不同（换个目录启动，而不是去配置）。
            # 支持确认框的宿主在 cwd 兜底上被拒时，下一步仍是走确认框，不在这里截走。
            with self._lock:
                state = self._user_binding_state
            if source != "none" or state in {"unsupported", "unavailable"}:
                return WORKSPACE_FAILURES[CODE_ROOT_TOO_BROAD]
        if source == "mcp_roots_no_response":
            return WORKSPACE_FAILURES[CODE_ROOTS_NO_RESPONSE]
        if source == "mcp_roots_error":
            return WORKSPACE_FAILURES[CODE_ROOTS_ERROR]
        if source in {"explicit_env", "mcp_roots", "mcp_roots_pending"}:
            # 显式配置与宿主明确给出的（空）清单都是「已经回答过了，只是没有
            # 可用目录」——那是配置问题，不是没弹框。
            return WORKSPACE_FAILURES[CODE_NO_WORKSPACE_ROOT]
        with self._lock:
            state = self._user_binding_state
        return WORKSPACE_FAILURES[_CONFIRMATION_FAILURE_CODES.get(state) or CODE_NO_WORKSPACE_ROOT]

    def diagnostics(self) -> dict:
        snap = self.snapshot()
        with self._lock:
            out = snap.payload()
            out["client"] = {
                "name": self._client_name,
                "version": self._client_version,
                "protocol_version": self._client_protocol,
                "capabilities": {
                    "advertised": list(self._client_capability_keys),
                    "roots": self._protocol_supported,
                    "elicitation": self._client_elicitation,
                    "sampling": self._client_sampling,
                },
            }
            out["mcp_roots"] = {
                "advertised": self._protocol_supported,
                "list_changed": self._protocol_list_changed,
                "state": self._protocol_state,
                "error": self._protocol_error,
                "compatibility_only": True,
                "deprecated_since": "2026-07-28",
            }
            out["workspace_confirmation"] = {
                "advertised": self._client_elicitation,
                "state": self._user_binding_state,
                "root": self._user_root,
                "error": self._user_binding_error,
                "lifetime": "mcp_connection",
            }
        state = self.desktop_state()
        out["desktop_project"] = {"state": state, "count": len(self.desktop_roots())}
        # 锁外调用：failure() 自己要拿锁。有根时不是失败，如实报 None。
        out["authorization"] = None if snap.roots else self.failure().payload()
        return out

    # ------------------- 宿主给了空文件夹：并入桌面当前项目（ADR 0009 §1c） -------------------
    def _applicable_unlocked(self, host: tuple[str, ...], source: str) -> bool:
        """这一刻要不要考虑并入桌面项目：宿主根来自可并入的来源、且**每一个**宿主根在第一次看到时都是空的。

        「空」按根冻结：第一次观察时记下，之后文件夹里写了东西也不变（对话中途授权不会消失）。"""
        if not host or not desktop_union_source(source):
            return False
        for root in host:
            if root not in self._empty_frozen:
                self._empty_frozen[root] = is_effectively_empty(root)
        return all(self._empty_frozen[root] for root in host)

    def _desktop_view_unlocked(
        self, host: tuple[str, ...], source: str
    ) -> tuple[str, tuple[str, ...]]:
        """(桌面项目状态, 要并入的桌面根)。已在某个宿主根之内的桌面项目不重复并入。"""
        if not host or not desktop_union_source(source):
            return DESKTOP_NOT_APPLICABLE, ()
        if not self._applicable_unlocked(host, source):
            return DESKTOP_NOT_EMPTY, ()
        extra = tuple(p for p in self._desktop_projects if not any(_within(p, r) for r in host))
        if extra or self._desktop_projects:  # 桌面项目都已在宿主根之内：仍算已并入（count = 0）
            return DESKTOP_APPLIED, extra
        return (
            DESKTOP_NO_PROJECT if self._desktop_query == DESKTOP_NO_PROJECT else DESKTOP_OFF
        ), ()

    def desktop_roots(self) -> tuple[str, ...]:
        """此刻并入的桌面项目根（不含宿主根；没并入就是空）。"""
        with self._lock:
            host, source, _ = self._select_host_unlocked()
            return self._desktop_view_unlocked(host, source)[1]

    def desktop_state(self) -> str:
        with self._lock:
            host, source, _ = self._select_host_unlocked()
            return self._desktop_view_unlocked(host, source)[0]

    def out_of_scope_code(self) -> str:
        """路径越界时的失败档：宿主给的是空文件夹 → 说清桌面这一头怎么了；否则照旧 `path_out_of_scope`。"""
        state = self.desktop_state()
        if state == DESKTOP_APPLIED:
            return CODE_EMPTY_DESKTOP_OTHER
        if state in {DESKTOP_OFF, DESKTOP_NO_PROJECT}:
            return CODE_EMPTY_DESKTOP_OFF
        return CODE_PATH_OUT_OF_SCOPE

    def _refresh_desktop(self) -> None:
        """需要时（宿主根是冻结为空的）问一次桌面；查询在锁外，结果缓存 `DESKTOP_QUERY_TTL_S` 秒。

        任何失败静默：等同「桌面不可用」，不扩范围、不抛。已放行的项目只增不减。"""
        with self._lock:
            provider = self._desktop_provider
            if provider is None:
                return
            host, source, _ = self._select_host_unlocked()
            if not self._applicable_unlocked(host, source):
                return
            now = time.monotonic()
            if (
                self._desktop_checked_at is not None
                and now - self._desktop_checked_at < DESKTOP_QUERY_TTL_S
            ):
                return
            self._desktop_checked_at = now  # 先占位：并发的第二次调用不再重复问
        try:
            raw = provider()
        except Exception:  # noqa: BLE001 —— 桌面这一头任何故障都等于「不可用」
            raw = None
        accepted, warnings = self._accept_desktop(raw) if isinstance(raw, list) else (None, ())
        with self._lock:
            self._desktop_checked_at = time.monotonic()
            if accepted is None:
                self._desktop_query = DESKTOP_OFF
                return
            merged = list(self._desktop_projects)
            merged.extend(p for p in accepted if p not in merged)
            self._desktop_projects = tuple(merged)
            self._desktop_warnings = tuple(dict.fromkeys([*self._desktop_warnings, *warnings]))
            self._desktop_query = DESKTOP_APPLIED if merged else DESKTOP_NO_PROJECT

    def _accept_desktop(self, items: list) -> tuple[list[str], tuple[str, ...]]:
        """桌面报来的项目路径逐个过：必须是绝对的、存在的目录；丢文件系统根、插件目录、主目录及其上级（ADR 0109）。"""
        accepted: list[str] = []
        warnings: list[str] = []
        for item in items:
            if not isinstance(item, str) or not os.path.isabs(item):
                continue
            try:
                real = self._normalise_dir(item)
            except (OSError, ValueError):
                continue
            if is_filesystem_root(real) or _within(real, self.plugin_dir):
                continue
            if contains_home(real):
                warnings.append(f"桌面项目 {real} 是用户主目录或它的上级，已忽略")
                continue
            if real not in accepted:
                accepted.append(real)
        return accepted, tuple(warnings)

    def _select_unlocked(self) -> tuple[tuple[str, ...], str, tuple[str, ...]]:
        host, source, warnings = self._select_host_unlocked()
        state, extra = self._desktop_view_unlocked(host, source)
        if state == DESKTOP_APPLIED and extra:
            return (
                (*host, *extra),
                source + SOURCE_DESKTOP_SUFFIX,
                (*warnings, *self._desktop_warnings),
            )
        return host, source, warnings

    def _select_host_unlocked(self) -> tuple[tuple[str, ...], str, tuple[str, ...]]:
        raw = (os.environ.get(ROOTS_ENV) or "").strip()
        if raw:
            roots, warnings = self._paths_from_config(raw, reject_plugin=True, reject_fs_root=True)
            return roots, "explicit_env", warnings

        local_scope = local_scope_requested()
        if self._protocol_supported:
            # 本机兜底：宿主给了可用目录就用宿主的；清单为空 / 全被拒 / 查询失败才往下落（ADR 0009 §1b）
            if self._protocol_state == "ready" and (self._protocol_roots or not local_scope):
                return self._protocol_roots, "mcp_roots", self._protocol_warnings
            if self._protocol_state in {"pending", "stale"}:
                return (), "mcp_roots_pending", ()
            if not local_scope:
                warnings = tuple(x for x in (self._protocol_error,) if x)
                if self._protocol_state == "no_response":
                    return (), "mcp_roots_no_response", warnings
                return (), "mcp_roots_error", warnings

        if self._user_root is not None:
            return (self._user_root,), "user_elicitation", ()

        for name in WORKSPACE_ENVS:
            hint = (os.environ.get(name) or "").strip()
            if hint:
                roots, warnings = self._paths_from_config(
                    hint, reject_plugin=True, reject_fs_root=True
                )
                if roots or not local_scope:
                    return roots, f"workspace_env:{name}", warnings
                # 本机兜底：宿主的工作区变量指到主目录 / 已删除目录等不可用的位置，与不可用的 roots/list 同样往下落

        if local_scope:
            return local_roots(), SOURCE_LOCAL_SCOPE, ()
        cwd, why = self._safe_cwd()
        if cwd is None:
            return (), "none", (why,)
        return (cwd,), "cwd", ()

    def _safe_cwd(self) -> tuple[str | None, str]:
        """进程 cwd 能不能当工作区：(规范路径, "") 或 (None, 为什么不能)。"""
        try:
            cwd = self._normalise_dir(os.getcwd())
        except (OSError, ValueError) as exc:
            return None, f"cwd 不可用：{exc}"
        if _within(cwd, self.plugin_dir):
            return None, "进程 cwd 是插件目录，不作为用户工作区"
        if is_filesystem_root(cwd):
            return None, "进程 cwd 是文件系统根目录，不作为工作区"
        if contains_home(cwd):
            return None, f"进程 cwd {cwd} {HOME_REJECTED}，不作为工作区"
        return cwd, ""

    def _paths_from_config(
        self, raw: str, *, reject_plugin: bool, reject_fs_root: bool
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        accepted: list[str] = []
        warnings: list[str] = []
        for item in (part.strip() for part in raw.split(os.pathsep)):
            if not item:
                continue
            try:
                real = self._normalise_dir(item)
                if reject_fs_root and is_filesystem_root(real):
                    raise ValueError("不接受文件系统根目录")
                if contains_home(real):
                    raise ValueError(HOME_REJECTED)
                if reject_plugin and _within(real, self.plugin_dir):
                    raise ValueError("指向插件目录")
            except (OSError, ValueError) as exc:
                warnings.append(f"{item}: {exc}")
                continue
            if real not in accepted:
                accepted.append(real)
        return tuple(accepted), tuple(warnings)

    @staticmethod
    def _normalise_dir(path: str) -> str:
        real = canonical_path(path)
        if not os.path.isdir(real):
            raise ValueError("目录不存在或不是目录")
        return real

    @staticmethod
    def _path_from_file_uri(uri: str) -> str:
        parsed = urlsplit(uri)
        if parsed.scheme.lower() != "file":
            raise ValueError("只接受 file:// URI")
        if parsed.query or parsed.fragment:
            raise ValueError("file URI 不能带 query/fragment")
        if parsed.netloc not in ("", "localhost"):
            raise ValueError("不接受远程 file URI")
        return url2pathname(parsed.path)
