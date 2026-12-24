"""`tavotto hosts list|connect|disconnect|check`：「接入 AI 编辑器」的唯一安装器（用户 2026-10-27）。**纯标准库。**

## 为什么是一条命令

与 `tavotto codex install` 同一个思路（ADR 0012）：桌面设置里的「接入」按钮 spawn 这条命令、只解析它那一行
JSON；按钮背后不另写一套安装器，README / 命令行 / 按钮 / Windows Lab 的验收读的都是这里。

## 写进宿主的是什么

一条 stdio MCP 服务：`command` 是**这一份 Tavotto** 能起服务端的命令（桌面版 = 同目录的 `tavotto-cli mcp`，
见 `mcpserve`；源码树 = `python -m tavotto mcp`）。**点一下就接好，不选文件夹**（用户 2026-11-04，ADR 0009
修订）：授权范围交给 MCP 服务端的 `RootAuthority`，这里只按宿主写一个提示——

* 会自己报项目目录的宿主（`HOSTS_WITH_OWN_WORKSPACE`：Claude Code 的 `roots/list`、VS Code / WorkBuddy 的工作区
  cwd）：`env` 为空，用宿主报的目录；写死一个文件夹反而把它们锁在那一个项目里。
* 其余宿主：`env` 只有 `TAVOTTO_MCP_SCOPE=local`——宿主没报目录时，服务端的最后一档是「本机任意位置，只拦凭据类
  文件」（与改图助手同一份黑名单，ADR 0149 §三；维护者 2026-11-05：用户的数据可能在任何目录，不替用户加锁）；
  宿主报了目录仍以宿主为准。
* 命令行 `--project-root` 仍可显式指定一个文件夹（写 `TAVOTTO_MCP_ROOTS`，主目录 / 磁盘根不收）。

旧版按钮写过 `TAVOTTO_MCP_ROOTS=<选的文件夹>`（记在配置目录的 `hosts.json`）：`list` 时一次性迁移成上面的形状。

## 技能（`hostskills.py`，2026-11-06）

MCP 写成之后，`connect` 再把桌面版带的技能 `tavotto-figure` 复制进该宿主的用户级技能目录（Claude Code
`~/.claude/skills`、Cursor `~/.cursor/skills`、VS Code `~/.copilot/skills`、ZCode `~/.zcode/skills`、Antigravity
`~/.gemini/config/skills`、Trae `~/.trae-cn|~/.trae/skills`（只写已存在的）、WorkBuddy `~/.workbuddy/skills`），作为
一步 `skill` 出现在 `steps` 里；`disconnect` 只删校验记录相符的那份，用户改过的保留并如实说（步骤上 `skill` 字段 =
`modified`）。技能写失败**不回滚 MCP**：整次结果 `ok=false`、`error_code` 是 `skill_*`，同时带 `mcp_connected=true`
说明 MCP 已经接上。Claude 桌面版没有技能目录（`builtin`，AI 用 `tavotto_guide` 读全文）；Codex 的技能随插件；Claude
Code 已装 Tavotto 插件时不再复制。`hosts list` 每行多一个 `skill`：current / stale / modified / missing / builtin。

## 三条纪律

* **写之前先备份，只动 tavotto 那一条。** 文件读不懂（比如带注释的 JSONC）就不写、如实报
  `config_unreadable`——绝不为了写进去把用户的配置整份重写。「断开」只删 tavotto 那一条。
* **幂等。** 已经是这条配置就 `skipped`，重跑一次看得出「什么都没做」。
* **启动时自愈（`repair`，ADR 0237）**：条目里的命令是 Tavotto 的、而那个文件已经不在了（应用挪了
  位置 / 换了安装目录），`sync` 就把 `command` / `args` 换成这一份的，条目里**其余字段一个不动**。命令还在就不碰。
* **`--json` 时失败也是一行 JSON**，带稳定 `error_code`（界面翻译成一句话，英文 code 不进界面）。

各宿主的格式与位置：JSON 文件类在 `_FILE_HOSTS`；Claude Code 走它自己的 `claude mcp add`（配置文件归它管）；
Codex 委托 `codexinstall`（插件 + 技能，插件的启动器在只装桌面版时会交给 `tavotto-cli mcp`）。
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as _dt
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import brand, config, hostskills
from .brand import ERR_BETA_CHANNEL, PRODUCT_NAME
from .runtime import CREATE_NO_WINDOW

#: 九个宿主（顺序 = 界面上的顺序）
HOST_IDS = (
    "codex",
    "claude-code",
    "cursor",
    "vscode",
    "trae",
    "zcode",
    "workbuddy",
    "claude-desktop",
    "antigravity",
)
SERVER_NAME = "tavotto"
ROOTS_ENV = "TAVOTTO_MCP_ROOTS"
#: 与 MCP 服务端 `tavotto_mcp/roots.py` 的 `SCOPE_ENV` / `SCOPE_LOCAL` 同源（`tests/test_hosts_connect.py` 对拍）
SCOPE_ENV = "TAVOTTO_MCP_SCOPE"
SCOPE_LOCAL = "local"
#: 会自己把项目目录报给 MCP 服务端的宿主（`docs/implementation/multi-host-mcp/hosts.md` 逐家核过）：
#: Claude Code 回 `roots/list`（启动目录 + `/add-dir`）；VS Code 的 stdio 服务 cwd 默认是工作区；WorkBuddy 的服务
#: cwd 是会话工作目录（Windows Lab 实测根来源 `cwd`）。Codex 走插件，不经这里。
HOSTS_WITH_OWN_WORKSPACE = frozenset({"claude-code", "vscode", "workbuddy"})
HOSTS_FILE = "hosts.json"

ERR_UNKNOWN_HOST = "unknown_host"
ERR_NOT_INSTALLED = "host_not_installed"
ERR_NO_SERVER = "mcp_server_not_bundled"
ERR_BAD_ROOT = "project_root_rejected"
ERR_UNREADABLE = "config_unreadable"
ERR_WRITE = "config_write_failed"
ERR_CLI = "host_cli_failed"
ERR_HEALTH = "server_health_failed"
ERR_CODEX = "codex_install_failed"
#: macOS 从磁盘映像 / 系统隔离的临时位置运行：此时的路径退出后就不存在了，写进编辑器等于写一条死路
ERR_TEMP_LOCATION = "app_not_in_applications"
#: 每个配置文件旁边最多留几份备份：最早一份（用户最初的配置）+ 最近的几份
MAX_BACKUPS = 3
#: 技能那一步的稳定码（与 `hostskills.ERR_*` 同值）；MCP 已登记而技能没写成时，整次结果如实算失败
ERR_SKILL_SOURCE = hostskills.ERR_SOURCE
ERR_SKILL_WRITE = hostskills.ERR_WRITE
#: 已通过 Tavotto 的 Claude Code 插件接入时 register 一步的说明：插件自带技能，不再复制一份
PLUGIN_DETAIL = "已通过 Tavotto 插件接入"
#: 关闭更新的环境变量；与 `codex-plugin/.../update_check.py` 的 `DISABLE_ENV` 及真值集合同源（`tests/test_hosts_sync.py` 对拍）
DISABLE_UPDATE_ENV = "TAVOTTO_DISABLE_UPDATE_CHECK"
DISABLE_UPDATE_TRUTHY = ("1", "true", "yes", "on")
#: 后端更新检查的开关（`updater.py` 里任何非空值都算开）；同样让插件更新停手
NO_UPDATE_ENV = "TAVOTTO_NO_UPDATE_CHECK"
#: 同步的稳定码
ERR_PLUGIN_UPGRADE = "codex_upgrade_failed"
#: Codex 插件更新失败后多久不再试（写在配置目录的 hosts.json，不写包目录）
PLUGIN_RETRY_SECONDS = 24 * 3600
BACKOFF_KEY = "plugin_update_failed"


# ----------------------------------------------------------------------------- 起服务端的命令
def mcp_launch() -> dict | None:
    """这一份 Tavotto 起 MCP 服务端的命令：{"command", "args"}；起不了（冻结产物没带 tavotto-cli / 找不到 `tavotto_mcp`）就是 None。"""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        cli = exe.with_name("tavotto-cli" + exe.suffix)
        return {"command": str(cli), "args": ["mcp"]} if cli.is_file() else None
    from . import mcpserve  # noqa: PLC0415

    if mcpserve._source_tree_mcp_dir() is None and importlib.util.find_spec("tavotto_mcp") is None:
        # pip / pipx / uvx 装的 wheel 自带 `tavotto_mcp`（#1862）：同一条 `-m tavotto mcp`
        return None
    return {"command": sys.executable, "args": ["-m", "tavotto", "mcp"]}


def running_from_temp_location(command: str) -> bool:
    """macOS：这条命令是否落在退出后就消失的位置——App Translocation，或只读挂载的磁盘映像。
    只看 `/Volumes/` 前缀会误伤装在外置硬盘上的人，所以问的是那个卷能不能写。"""
    if sys.platform != "darwin":
        return False
    if "/AppTranslocation/" in command:
        return True
    if not command.startswith("/Volumes/"):
        return False
    try:
        return bool(os.statvfs(command).f_flag & os.ST_RDONLY)
    except OSError:
        return False


# ----------------------------------------------------------------------------- 项目文件夹
def _hosts_state_path() -> Path:
    return config.config_dir() / HOSTS_FILE


def load_state() -> dict:
    try:
        data = json.loads(_hosts_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    p = _hosts_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def check_project_root(path: str) -> tuple[str | None, str | None]:
    """命令行 `--project-root` 显式给的文件夹 → (规范化的绝对路径, None) 或 (None, 拒绝原因)。
    主目录、主目录的上级、文件系统根一律不收：授权给宿主的范围必须是一个具体的项目（与 RootAuthority 同一边界）。"""
    if not path:
        return None, "没有选文件夹"
    p = Path(path).expanduser()
    if not p.is_absolute():
        return None, "要绝对路径"
    try:
        p = p.resolve(strict=True)
    except OSError:
        return None, "文件夹不存在"
    if not p.is_dir():
        return None, "不是文件夹"
    if os.pathsep in str(p):
        # TAVOTTO_MCP_ROOTS 按 os.pathsep 切成多个根：`/tmp/a:b` 会被读成 `/tmp/a` 与 `b` 两个根，放行用户没选的目录
        # （Codex #1455 P1；与 configure.py 的 validate_project_root 同一条规则）
        return (
            None,
            f"文件夹路径里不能有「{os.pathsep}」（它在授权里是多个目录的分隔符），请换一个文件夹或改名",
        )
    home = Path.home().resolve()
    if p == Path(p.anchor) or p == home or p in home.parents:
        return None, "不能是整个主目录或磁盘根目录，请选一个具体的项目文件夹"
    return str(p), None


# ----------------------------------------------------------------------------- 结果
def _step(name: str, *, ok: bool, skipped: bool = False, detail: str = "", code: str = "") -> dict:
    s = {"step": name, "ok": ok, "skipped": skipped}
    if detail:
        s["detail"] = detail
    if code:
        s["error_code"] = code
    return s


def _beta_step() -> dict:
    """测试版不改任何外部编辑器的配置（ADR 0234）：那里的 Tavotto 只有一条，指到测试版会让日常工作悄悄换版。断开也一样——那条是正式版的。"""
    return _step(
        "channel",
        ok=False,
        code=ERR_BETA_CHANNEL,
        detail=f"{brand.display_name()} 不接入外部 AI 编辑器，请使用正式版。",
    )


def _result(host: str, action: str, steps: list[dict], **extra) -> dict:
    ok = all(s["ok"] for s in steps)
    code = next((s.get("error_code") for s in steps if not s["ok"]), None)
    out = {"ok": ok, "host": host, "action": action, "steps": steps, **extra}
    if not ok:
        out["state"] = out.get("state") or "failed"
        out["error_code"] = code or "failed"
    return out


# ----------------------------------------------------------------------------- JSON 配置文件
def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + f".tavotto-tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _prune_backups(path: Path) -> None:
    """同一文件的备份封顶 `MAX_BACKUPS`：最早一份永远留着（Tavotto 动它之前的样子），其余只留最近的。删不掉就算了。"""
    prefix = path.name + ".tavotto-backup-"
    # 名字里是时间戳，按名字排就是按时间排
    found = sorted(p for p in path.parent.iterdir() if p.name.startswith(prefix))
    for old in found[1 : -(MAX_BACKUPS - 1)]:
        try:
            old.unlink()
        except OSError:
            pass


def merge_json_file(path: Path, mutate: Callable[[dict], None], *, what: str) -> dict:
    """读 → 改一份副本 → 不同才备份并原子写回。读不懂就不写。返回一步结论（detail 里有备份文件名）。"""
    existed = path.is_file()
    if existed:
        try:
            raw = path.read_text(encoding="utf-8-sig")
            old = json.loads(raw) if raw.strip() else {}
        except (OSError, ValueError) as exc:
            return _step(
                what,
                ok=False,
                code=ERR_UNREADABLE,
                detail=f"{path}：读不懂（{exc.__class__.__name__}），没有改它",
            )
        if not isinstance(old, dict):
            return _step(
                what, ok=False, code=ERR_UNREADABLE, detail=f"{path}：顶层不是对象，没有改它"
            )
    else:
        old = {}
    new = copy.deepcopy(old)
    mutate(new)
    if new == old:
        return _step(what, ok=True, skipped=True, detail=str(path))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = ""
        if existed:
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            b = path.with_name(path.name + f".tavotto-backup-{stamp}")
            b.write_bytes(path.read_bytes())
            backup = str(b)
            _prune_backups(path)
        _atomic_write(path, json.dumps(new, ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        return _step(what, ok=False, code=ERR_WRITE, detail=f"{path}：{exc}")
    return _step(what, ok=True, detail=str(path) + (f"（备份：{backup}）" if backup else ""))


def _set_in(top_key: str, entry: dict) -> Callable[[dict], None]:
    def mutate(d: dict) -> None:
        box = d.get(top_key)
        if not isinstance(box, dict):
            box = d[top_key] = {}
        box[SERVER_NAME] = entry

    return mutate


def _drop_from(top_key: str) -> Callable[[dict], None]:
    def mutate(d: dict) -> None:
        box = d.get(top_key)
        if isinstance(box, dict):
            box.pop(SERVER_NAME, None)

    return mutate


# ----------------------------------------------------------------------------- 各宿主的位置
def _appdata() -> Path:
    """VS Code 系 / Claude 桌面版的「用户数据」根：Windows `%APPDATA%`、macOS Application Support、Linux ~/.config。"""
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


@dataclass(frozen=True)
class FileTarget:
    """一个要写的配置文件：位置、tavotto 那一条放在哪个顶层键下、条目长什么样。"""

    path: Path
    top_key: str
    entry: Callable[[dict, dict], dict]  # (launch, env) -> 条目
    #: 编辑器换了位置之后的**旧**位置：照写（老版本还读它），但判「已接入」时没有也行
    legacy: bool = False


@dataclass(frozen=True)
class FileHost:
    id: str
    label: str
    #: 装了没有：任一目录存在即算（宿主自己的用户数据 / 配置目录）
    detect: Callable[[], list[Path]]
    targets: Callable[[], list[FileTarget]]
    #: 写完之后的宿主特有一步（WorkBuddy 的信任）；断开时不撤（信任只对这一条配置的指纹有效）
    after_connect: Callable[[dict, dict], dict | None] | None = None
    #: 自愈改写条目**之前**的宿主特有一步：(旧条目, 新命令)
    before_repair: Callable[[dict, dict], dict | None] | None = None


def _plain(launch: dict, env: dict) -> dict:
    return {"command": launch["command"], "args": list(launch["args"]), "env": dict(env)}


def _stdio(launch: dict, env: dict) -> dict:
    return {"type": "stdio", **_plain(launch, env)}


def _zcode_entry(launch: dict, env: dict) -> dict:
    # ZCode 的运行配置是 `mcp.servers`（与 Windows Lab 验收 zcode-native 用的同一形状）；超时只认 timeoutMs
    return {**_stdio(launch, env), "enabled": True, "timeoutMs": 120000}


def _copilot_entry(launch: dict, env: dict) -> dict:
    # VS Code 1.148 自己写这个文件时的形状（`tools` 必带）。新的 Copilot 智能体在哪个目录起服务，官方没写：给本机兜底，
    # 否则落到主目录时一个文件夹都不给；宿主报了项目目录仍以宿主为准
    return {**_stdio(launch, env or {SCOPE_ENV: SCOPE_LOCAL}), "tools": ["*"]}


def _copilot_home() -> Path:
    return Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")


def _vscode_user_dirs(names: tuple[str, ...]) -> list[Path]:
    return [_appdata() / n / "User" for n in names]


def _existing(paths: list[Path]) -> list[Path]:
    return [p for p in paths if p.is_dir()]


def _cursor_dir() -> Path:
    return Path.home() / ".cursor"


def _zcode_dir() -> Path:
    return Path.home() / ".zcode"


def _workbuddy_dir() -> Path:
    return Path.home() / ".workbuddy"


def _antigravity_dirs() -> tuple[Path, Path]:
    """Google Antigravity 的两处用户配置目录：2.0 起共享的 `~/.gemini/config` 与旧版 `~/.gemini/antigravity`。
    Windows 的 `~` 是 `%USERPROFILE%`（`Path.home()`）。`~/.gemini` 本身不算：Gemini CLI 也用它。"""
    g = Path.home() / ".gemini"
    return g / "config", g / "antigravity"


def _claude_desktop_dir() -> Path:
    return _appdata() / "Claude"


def _claude_packaged_profiles(local: Path) -> list[Path]:
    """Windows 商店版（MSIX）Claude **正在用**的数据目录（按 18.57950.2 的程序代码核对，ADR 0237）。

    它先把数据放在包里（`Packages\\<包名>\\LocalCache\\Roaming\\Claude`），新版再搬到包外的 `Claude-Data\\<包名>`。
    搬走之后包里那份是空壳，而它靠里面文件的创建时间判断哪份更新——**往空壳里写文件会误导它**。所以有搬出来的就只认
    搬出来的，且只认真有资料的目录（`ant-did` 是它每份资料都有的安装 id）。"""
    moved = sorted((local / "Claude-Data").glob("*"))
    packaged = [
        p / "LocalCache" / "Roaming" / "Claude"
        for pattern in ("Claude_*", "AnthropicPBC.Claude_*")
        for p in sorted((local / "Packages").glob(pattern))
    ]
    for tier in (moved, packaged):
        live = [d for d in tier if (d / "ant-did").is_file()]
        if live:
            return live
    return []


def _claude_desktop_profiles() -> list[Path]:
    if os.name != "nt":
        return []
    return _claude_packaged_profiles(
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    )


def _claude_desktop_targets() -> list[FileTarget]:
    name = "claude_desktop_config.json"
    live = _claude_desktop_profiles()
    old = _claude_desktop_dir()
    out = [FileTarget(d / name, "mcpServers", _plain) for d in live]
    if not live or old.is_dir():
        out.append(FileTarget(old / name, "mcpServers", _plain, legacy=bool(live)))
    return out


VSCODE_APPS = ("Code", "Code - Insiders")
TRAE_APPS = ("Trae", "Trae CN")


def _zcode_mutate(entry: dict) -> Callable[[dict], None]:
    def mutate(d: dict) -> None:
        feats = d.get("features")
        if not isinstance(feats, dict):
            feats = d["features"] = {}
        feats["mcp"] = True
        mcp = d.get("mcp")
        if not isinstance(mcp, dict):
            mcp = d["mcp"] = {}
        _set_in("servers", entry)(mcp)

    return mutate


def _zcode_replace(entry: dict) -> Callable[[dict], None]:
    """只换那一条，不碰 `features.mcp`：那是管着全部服务的总开关，用户关掉的自愈不许替他打开。"""

    def mutate(d: dict) -> None:
        _set_in("servers", entry)(d["mcp"])

    return mutate


def _zcode_drop(d: dict) -> None:
    mcp = d.get("mcp")
    if isinstance(mcp, dict):
        _drop_from("servers")(mcp)


def workbuddy_trust_hash(launch: dict, env: dict) -> str:
    """WorkBuddy 5.8.3 `computeTrustConfigHash` 对 stdio 服务的算法（没有 cwd 时）：
    sha256(command | 排序后的 args 逗号连接 | 排序后的 env 键名逗号连接)。用例里的期望值由那段原样 JS 在 node 里算出。"""
    material = "|".join(
        [
            launch["command"],
            ",".join(sorted(str(a) for a in launch["args"])),
            ",".join(sorted(env)),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _workbuddy_trust(launch: dict, env: dict) -> dict:
    """用户点了「接入」= 同意：替他在 WorkBuddy 的 mcp-approvals.json 里只信任 tavotto 这一条（方案决策，2026-10-27）。
    不信任这一条，WorkBuddy 不加载用户自加的 MCP（Windows Lab run 20261027T071832Z-65d729）。"""
    key = f"{workbuddy_trust_hash(launch, env)}::{SERVER_NAME}"
    return merge_json_file(
        _workbuddy_dir() / "mcp-approvals.json",
        lambda d: d.setdefault(key, int(time.time() * 1000)),
        what="trust",
    )


def _workbuddy_carry_trust(old: dict, launch: dict) -> dict | None:
    """自愈换了命令，信任的指纹跟着变：**原来信任过**的才把信任带给新命令。用户没信任 / 撤掉了就不替他信任。"""
    env = old.get("env") if isinstance(old.get("env"), dict) else {}
    try:
        raw = (_workbuddy_dir() / "mcp-approvals.json").read_text(encoding="utf-8-sig")
        book = json.loads(raw)
    except (OSError, ValueError):
        return None
    had = f"{workbuddy_trust_hash(old, env)}::{SERVER_NAME}"
    return _workbuddy_trust(launch, env) if isinstance(book, dict) and had in book else None


_FILE_HOSTS: dict[str, FileHost] = {
    "cursor": FileHost(
        "cursor",
        "Cursor",
        detect=lambda: _existing([_cursor_dir()]),
        targets=lambda: [FileTarget(_cursor_dir() / "mcp.json", "mcpServers", _plain)],
    ),
    "vscode": FileHost(
        "vscode",
        "VS Code",
        detect=lambda: _existing(_vscode_user_dirs(VSCODE_APPS)),
        # Copilot 智能体读 `~/.copilot/mcp-config.json`（正式版与 Insiders 共用）。用户级 mcp.json（顶层是 servers）归已弃用的
        # Local harness，官方 2027-02 移除；在那之前照写，老版本还靠它
        targets=lambda: [
            FileTarget(_copilot_home() / "mcp-config.json", "mcpServers", _copilot_entry),
            *(
                FileTarget(d / "mcp.json", "servers", _stdio, legacy=True)
                for d in _existing(_vscode_user_dirs(VSCODE_APPS))
            ),
        ],
    ),
    "trae": FileHost(
        "trae",
        "TRAE",
        detect=lambda: _existing(_vscode_user_dirs(TRAE_APPS)),
        targets=lambda: [
            FileTarget(d / "mcp.json", "mcpServers", _plain)
            for d in _existing(_vscode_user_dirs(TRAE_APPS))
        ],
    ),
    "zcode": FileHost(
        "zcode",
        "ZCode",
        detect=lambda: _existing([_zcode_dir()]),
        # 用户级 cli/ 与「非项目对话」的默认工作目录两处：只写一处时桌面版读不到（Windows Lab 实测）
        targets=lambda: [
            FileTarget(_zcode_dir() / "cli" / "config.json", "mcp", _zcode_entry),
            FileTarget(
                _zcode_dir() / "workspace" / "default" / ".zcode" / "config.json",
                "mcp",
                _zcode_entry,
            ),
        ],
    ),
    "workbuddy": FileHost(
        "workbuddy",
        "WorkBuddy",
        detect=lambda: _existing([_workbuddy_dir()]),
        targets=lambda: [FileTarget(_workbuddy_dir() / "mcp.json", "mcpServers", _plain)],
        after_connect=_workbuddy_trust,
        before_repair=_workbuddy_carry_trust,
    ),
    "claude-desktop": FileHost(
        "claude-desktop",
        "Claude",
        detect=lambda: [*_claude_desktop_profiles(), *_existing([_claude_desktop_dir()])],
        targets=_claude_desktop_targets,
    ),
    "antigravity": FileHost(
        "antigravity",
        "Antigravity",
        detect=lambda: _existing(list(_antigravity_dirs())),
        # 新旧两处都写：只写一处时另一版本读不到（和 ZCode 同理）；格式与 Cursor / Claude 桌面版同为 mcpServers
        targets=lambda: [
            FileTarget(d / "mcp_config.json", "mcpServers", _plain) for d in _antigravity_dirs()
        ],
    ),
}

LABELS = {
    "codex": "Codex",
    "claude-code": "Claude Code",
    **{h.id: h.label for h in _FILE_HOSTS.values()},
}


def _target_mutate(t: FileTarget, entry: dict) -> Callable[[dict], None]:
    return _zcode_mutate(entry) if t.top_key == "mcp" else _set_in(t.top_key, entry)


def _target_replace(t: FileTarget, entry: dict) -> Callable[[dict], None]:
    """自愈用：那一条已经在，只替换它。"""
    return _zcode_replace(entry) if t.top_key == "mcp" else _set_in(t.top_key, entry)


def _target_drop(t: FileTarget) -> Callable[[dict], None]:
    return _zcode_drop if t.top_key == "mcp" else _drop_from(t.top_key)


def _target_entry_now(t: FileTarget) -> dict | None:
    try:
        d = json.loads(t.path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    box = (d.get("mcp") or {}).get("servers") if t.top_key == "mcp" else d.get(t.top_key)
    got = box.get(SERVER_NAME) if isinstance(box, dict) else None
    return got if isinstance(got, dict) else None


# ----------------------------------------------------------------------------- Claude Code / Codex
def _claude_argv() -> list[str] | None:
    from . import ai_agents  # noqa: PLC0415

    agent = ai_agents.get_agent("claude")
    res = ai_agents.resolve(agent, probe_readiness=False) if agent else None
    return list(res.argv) if res and res.argv else None


def _run(argv: list[str], timeout: float = 120) -> tuple[int, str]:
    from . import ai_agents  # noqa: PLC0415

    try:
        p = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=ai_agents.spawn_env(argv[0]),
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _claude_code_connect(launch: dict, env: dict) -> list[dict]:
    claude = _claude_argv()
    if not claude:
        return [_step("detect", ok=False, code=ERR_NOT_INSTALLED, detail="没找到 claude 命令")]
    steps = [_step("detect", ok=True, detail=" ".join(claude))]
    if _plugin_provides("claude-code"):
        # 已经装了 Tavotto 的 Claude Code 插件：再登记一条同名 user 服务会出现两个 Tavotto（配置生成器同一提醒）
        steps.append(_step("register", ok=True, skipped=True, detail=PLUGIN_DETAIL))
        return steps
    steps.append(_claude_register(claude, launch, env))
    return steps


def _claude_register(claude: list[str], launch: dict, env: dict, timeout: float = 120) -> dict:
    # 重跑幂等：先删掉旧的那一条（没有就当成功），再按现在的命令与文件夹登记
    _run([*claude, "mcp", "remove", "--scope", "user", SERVER_NAME], timeout=timeout)
    add = [*claude, "mcp", "add", "--scope", "user", SERVER_NAME]
    for k, v in env.items():
        add += ["-e", f"{k}={v}"]
    rc, out = _run([*add, "--", launch["command"], *launch["args"]], timeout=timeout)
    return _step("register", ok=rc == 0, detail=out.strip()[-300:], code="" if rc == 0 else ERR_CLI)


def _claude_config_file() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home()) / ".claude.json"


def _claude_code_entry() -> dict | None:
    """Claude Code 用户级登记里的 tavotto 那一条。**只读**它的 `.claude.json`（写一律走它的 CLI）：
    `claude mcp get` 会先把服务起一遍，输出也不是给机器读的。"""
    try:
        box = json.loads(_claude_config_file().read_text(encoding="utf-8-sig")).get("mcpServers")
    except (OSError, ValueError, AttributeError):
        return None
    got = box.get(SERVER_NAME) if isinstance(box, dict) else None
    return got if isinstance(got, dict) else None


#: hosts.json：自愈 Claude Code 时正在换的那一条。它的 CLI 没有「替换」，只能先删后加；加失败或被打断时原登记已经没了，
#: 授权范围只剩这里有——留着它，下次启动接着修。接成了、用户断开了就清掉。
#: 形状 {配置文件路径: 原登记}：`CLAUDE_CONFIG_DIR` 可以让一台机器有几份配置，一份的授权范围不许写进另一份。
PENDING_KEY = "claude_code_pending"


def _claude_pending() -> dict | None:
    box = load_state().get(PENDING_KEY)
    got = box.get(str(_claude_config_file())) if isinstance(box, dict) else None
    return got if isinstance(got, dict) else None


def _set_claude_pending(entry: dict | None) -> None:
    if entry == _claude_pending():
        return
    state, key = load_state(), str(_claude_config_file())
    old = state.pop(PENDING_KEY, None)
    box = {k: v for k, v in old.items() if k != key} if isinstance(old, dict) else {}
    if entry:
        box[key] = entry
    _save_state({**state, PENDING_KEY: box} if box else state)


def _repair_claude_code(launch: dict) -> list[dict]:
    claude, entry = _claude_argv(), _claude_code_entry() or _claude_pending()
    if not claude or not entry:
        return [_step("detect", ok=False, code=ERR_NOT_INSTALLED)]
    try:
        _set_claude_pending(entry)
    except OSError as exc:  # 记不下来就不动手：宁可留着失效的那条，也不冒丢掉授权范围的险
        return [_step("register", ok=False, code=ERR_WRITE, detail=str(exc)[-200:])]
    # 启动同步里跑，限时短一些；没做成下次启动再来
    step = _claude_register(claude, launch, entry.get("env") or {}, timeout=20)
    if step["ok"]:
        _forget_claude_pending()
    return [step]


def _forget_claude_pending() -> None:
    with contextlib.suppress(OSError):
        _set_claude_pending(None)


def _claude_code_disconnect() -> list[dict]:
    _forget_claude_pending()
    claude = _claude_argv()
    if not claude:
        return [_step("detect", ok=True, skipped=True, detail="没找到 claude 命令，无可断开")]
    rc, out = _run([*claude, "mcp", "remove", "--scope", "user", SERVER_NAME])
    return [_step("unregister", ok=True, skipped=rc != 0, detail=out.strip()[-300:])]


def _codex_connect() -> list[dict]:
    from . import codexinstall  # noqa: PLC0415

    ok, steps, _summary = codexinstall._run_pipeline(apply=True, upgrade=False)
    if not ok and not any(s.get("error_code") for s in steps if not s["ok"]):
        steps.append(_step("codex", ok=False, code=ERR_CODEX))
    return steps


def _codex_disconnect() -> list[dict]:
    from . import codexinstall  # noqa: PLC0415

    _ok, steps = codexinstall.uninstall_steps()
    return steps


# ----------------------------------------------------------------------------- 动作
def installed(host: str) -> bool:
    if host in _FILE_HOSTS:
        return bool(_FILE_HOSTS[host].detect())
    if host == "claude-code":
        return _claude_argv() is not None
    if host == "codex":
        from . import codexinstall  # noqa: PLC0415

        return codexinstall.find_codex()[0] is not None
    return False


def _codex_connected() -> bool:
    """Codex：插件装上了（`codexinstall.installed_plugin_dir()`，问的是 Codex 自己的安装记录）。"""
    from . import codexinstall  # noqa: PLC0415

    try:
        return codexinstall.installed_plugin_dir() is not None
    except Exception:  # noqa: BLE001 — 列表只是状态，问不到就当没接
        return False


def _claude_code_connected() -> bool:
    """Claude Code：用户级登记里有 tavotto，或装着并开着 Tavotto 插件。读它自己的记录，不跑 `claude mcp list`——
    那条命令会把用户登记的**每个**服务都起一遍，设置页因此要等好几秒。"""
    return _claude_code_entry() is not None or _plugin_provides("claude-code")


def connected(host: str, launch: dict | None) -> bool:
    """文件类宿主：每个目标文件里 tavotto 那一条与「现在会写的」相同（`env` 也可以是命令行显式文件夹）。
    Codex / Claude Code 问各自的 CLI（Codex #1455 P2：之前这两家永远报「未接入」）。"""
    if host == "codex":
        return _codex_connected()
    if host == "claude-code":
        return _claude_code_connected()
    if host not in _FILE_HOSTS or launch is None:
        return False
    if _plugin_provides(host):
        return True
    env = env_for(host)
    now = [(t, _target_entry_now(t)) for t in _FILE_HOSTS[host].targets()]
    return bool(now) and all(
        (got is None and t.legacy) or _same_launch(got, t.entry(launch, env)) for t, got in now
    )


def _plugin_provides(host: str) -> bool:
    """这个编辑器里已经装着并开着 Tavotto 插件：插件自带服务与技能，再写一条就是两个 Tavotto。
    安装记录在 `plugins/installed_plugins.json`，开关在 `settings.json` 的 `enabledPlugins`：WorkBuddy 5.6.2 与
    Claude Code 2.1.345 实测同一格式。ZCode 3.14.3（程序文件静态查看）同名，但记录是数组、开关在它自己的配置里。"""
    if host == "zcode":
        return _zcode_plugin_on(_zcode_dir() / "cli")
    if host == "workbuddy":
        root = _workbuddy_dir()
    elif host == "claude-code":
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    else:
        return False
    ref = brand.CLAUDE_PLUGIN_REF
    had = _read_key(root / "plugins" / "installed_plugins.json", "plugins")
    on = _read_key(root / "settings.json", "enabledPlugins")
    return (
        isinstance(had, dict)
        and bool(had.get(ref))
        and isinstance(on, dict)
        and on.get(ref) is True
    )


def _zcode_plugin_on(cli: Path) -> bool:
    ref = brand.CLAUDE_PLUGIN_REF
    had = _read_key(cli / "plugins" / "installed_plugins.json", "plugins")
    if isinstance(had, dict):  # 它也收 Claude 那种「名字 → 记录」的写法
        had = [{"id": k} for k, v in had.items() if v]
    cfg = _read_key(cli / "config.json", "plugins")
    on = cfg.get("enabledPlugins") if isinstance(cfg, dict) else None
    return (
        isinstance(had, list)
        and any(isinstance(x, dict) and x.get("id") == ref for x in had)
        and isinstance(on, dict)
        and on.get(ref) is True
    )


def _read_key(path: Path, key: str) -> object:
    """JSON 文件顶层的一个键；没有、读不懂都算没有。"""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")).get(key)
    except (OSError, ValueError, AttributeError):
        return None


def env_for(host: str, root: str | None = None) -> dict:
    """写进宿主那一条的 `env`：显式文件夹 → `TAVOTTO_MCP_ROOTS`；会自己报目录的宿主 → 空；其余 → 本机兜底。"""
    if root:
        return {ROOTS_ENV: root}
    if host in HOSTS_WITH_OWN_WORKSPACE:
        return {}
    return {SCOPE_ENV: SCOPE_LOCAL}


def _same_launch(got: dict | None, want: dict) -> bool:
    """除 `env` 外逐字相同，且 `env` 是现在会写的那份或命令行显式文件夹（只有 `TAVOTTO_MCP_ROOTS`）。"""
    if not isinstance(got, dict):
        return False
    env = got.get("env")
    if env != want.get("env") and not (isinstance(env, dict) and set(env) == {ROOTS_ENV}):
        return False
    strip = lambda e: {k: v for k, v in e.items() if k != "env"}  # noqa: E731
    return strip(got) == strip(want)


# ----------------------------------------------------------------------------- 自愈
def _is_tavotto_launch(entry: dict | None) -> bool:
    """这一条的命令是 Tavotto 自己写得出来的形状（不管是哪一份 Tavotto）。认不出的是用户自己写的。"""
    if not entry:
        return False
    cmd, args = entry.get("command"), entry.get("args")
    if not isinstance(cmd, str) or not cmd:
        return False
    if args == ["mcp"]:
        return Path(cmd).name.lower() in ("tavotto-cli", "tavotto-cli.exe")
    return args == ["-m", "tavotto", "mcp"]


def _points_nowhere(entry: dict | None) -> bool:
    """这一条是 Tavotto 的启动命令，而那个程序已经不在了。

    **命令还在就一律不算**，哪怕不是这一份：机器上可能并存两份 Tavotto（正式版与测试版、桌面版与 pip 装的），
    按「和我不一样」来修，两份会在每次启动时互相抢同一条。认不出的命令是用户自己写的，也不算。"""
    if not _is_tavotto_launch(entry):
        return False
    cmd = entry["command"]
    if not Path(cmd).is_absolute():
        return shutil.which(cmd) is None
    try:
        os.stat(cmd)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False  # 没权限看 / 盘没就绪：判不出就别动
    return False


def needs_repair(host: str) -> bool:
    if host == "claude-code":
        entry = _claude_code_entry()
        if entry is None:
            return _claude_pending() is not None
        if _points_nowhere(entry):
            return True
        _forget_claude_pending()  # 已经有一条好的了（用户自己接上的）：不留旧记录，免得他以后删掉时又被加回来
        return False
    fh = _FILE_HOSTS.get(host)
    return bool(fh) and any(_points_nowhere(_target_entry_now(t)) for t in fh.targets())


def repair(host: str, launch: dict) -> list[dict]:
    """把指向已不存在的程序的那一条换成这一份的命令。**只换 `command` / `args`**：`env` 是用户给过的授权范围，
    `enabled`、超时等是他在编辑器里设的，都原样留着——自愈不许放宽授权，也不许替他重新打开。"""

    def swap(entry: dict) -> dict:
        return {**entry, "command": launch["command"], "args": list(launch["args"])}

    if host == "claude-code":
        return _repair_claude_code(launch)
    fh = _FILE_HOSTS[host]
    steps: list[dict] = []
    for t in fh.targets():
        old = _target_entry_now(t)
        if not _points_nowhere(old):
            continue
        # 先办宿主特有的那一步再改条目：反过来的话，它失败之后条目已经不「指向不存在」了，下次启动不会再补
        extra = fh.before_repair(old, launch) if fh.before_repair else None
        if extra:
            steps.append(extra)
            if not extra["ok"]:
                continue
        steps.append(merge_json_file(t.path, _target_replace(t, swap(old)), what="config"))
    return steps


#: hosts.json：哪些宿主已经补写过新位置（补一次就不再补——之后没有，就是用户自己删的）
FILLED_KEY = "filled_new_locations"


def _mark_filled(host: str) -> None:
    state = load_state()
    done = state.get(FILLED_KEY) if isinstance(state.get(FILLED_KEY), list) else []
    if host not in done:
        _save_state({**state, FILLED_KEY: [*done, host]})


def fill_new_locations(host: str, launch: dict) -> list[dict]:
    """编辑器换了读配置的位置：用户在旧位置接过的，替他把新位置也写上，**每家只补一次**。授权范围照旧位置那一条。"""
    fh = _FILE_HOSTS.get(host)
    if not fh or host in (load_state().get(FILLED_KEY) or []):
        return []
    env = env_for(host)
    now = [(t, _target_entry_now(t)) for t in fh.targets()]
    old = next(
        (g for t, g in now if t.legacy and _same_launch(g, t.entry(launch, env))),
        None,
    )
    if old is None:
        return []
    steps = [
        merge_json_file(t.path, _target_mutate(t, t.entry(launch, old["env"])), what="config")
        for t, got in now
        if got is None and not t.legacy
    ]
    if all(s["ok"] for s in steps):
        _mark_filled(host)
    return steps


def health(launch: dict, env: dict) -> dict:
    """按要写进宿主的那条命令真起一次：握手 + 列工具。只证明「这条命令起得来、是完整的服务端」。"""
    msgs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "tavotto-hosts", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    try:
        p = subprocess.run(
            [launch["command"], *launch["args"]],
            input="".join(json.dumps(m) + "\n" for m in msgs),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **env},
            timeout=180,
            creationflags=CREATE_NO_WINDOW,
        )
        by_id = {
            m.get("id"): m for m in (json.loads(x) for x in p.stdout.splitlines() if x.strip())
        }
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return _step("health", ok=False, code=ERR_HEALTH, detail=str(exc)[:300])
    tools = ((by_id.get(2) or {}).get("result") or {}).get("tools") or []
    names = {t.get("name") for t in tools}
    if "tavotto_open_figure" not in names:
        return _step("health", ok=False, code=ERR_HEALTH, detail=(p.stderr or "")[-300:])
    return _step("health", ok=True, detail=f"{len(names)} 个工具")


def connect(host: str, project_root: str | None = None) -> dict:
    if brand.is_beta():
        return _result(host, "connect", [_beta_step()])
    if host not in HOST_IDS:
        return _result(host, "connect", [_step("host", ok=False, code=ERR_UNKNOWN_HOST)])
    if host == "codex":
        # Codex 走插件（自带启动器与技能），不用这一份的 MCP 命令、也不用文件夹：pip / pipx 装的同样能接（Codex #1455 P2）
        steps = _codex_connect()
        out = _result(host, "connect", steps)
        if out["ok"]:
            changed = any(s["ok"] and not s["skipped"] for s in steps)
            out["state"] = "needs_new_session" if changed else "connected"
        return out
    launch = mcp_launch()
    if launch is None:
        return _result(
            host,
            "connect",
            [
                _step(
                    "server", ok=False, code=ERR_NO_SERVER, detail="这份 Tavotto 里没有 MCP 服务端"
                )
            ],
        )
    if running_from_temp_location(launch["command"]):
        return _result(host, "connect", [_step("server", ok=False, code=ERR_TEMP_LOCATION)])
    steps: list[dict] = []
    root = None
    if project_root:
        root, why = check_project_root(project_root)
        if root is None:
            return _result(
                host,
                "connect",
                [_step("project_root", ok=False, code=ERR_BAD_ROOT, detail=why or "")],
            )
        steps.append(_step("project_root", ok=True, skipped=True, detail=root))
    env = env_for(host, root)
    if host in _FILE_HOSTS and not installed(host):
        steps.append(_step("detect", ok=False, code=ERR_NOT_INSTALLED))
        return _result(host, "connect", steps, state="not_installed")
    # 先确认服务起得来再写：起不来就一个字不写，不留一条「写好了但用不了」的接入
    alive = health(launch, env)
    if not alive["ok"]:
        return _result(host, "connect", [*steps, alive])
    # 没另指定文件夹、而这一家只是指向失效了：就地修，保留原来的授权范围（照默认重写会把它放宽）
    repairing = root is None and installed(host) and needs_repair(host)
    steps += repair(host, launch) if repairing else _write_host(host, launch, env)
    if repairing and all(s["ok"] for s in steps):
        # 就地修只动已有的那几条：编辑器新读的位置还空着的话接着补，补成了才记「补过」
        steps += fill_new_locations(host, launch)
    mcp_ok = all(s["ok"] for s in steps)
    if mcp_ok:
        # 技能：MCP 写成了才写；技能失败不回滚 MCP，整次结果如实算失败（`mcp_connected` 说明 MCP 已经接上）
        skill = _skill_connect_step(host, steps)
        if skill:
            steps.append(skill)
        if host in _FILE_HOSTS and not repairing:  # 照默认全写了一遍：新旧位置都有了
            _mark_filled(host)
    changed = any(s["ok"] and not s["skipped"] for s in steps)
    steps.append(alive)
    out = _result(host, "connect", steps, **({"project_root": root} if root else {}))
    if out["ok"]:
        out["state"] = "needs_new_session" if changed else "connected"
    elif mcp_ok and any(s["step"] == "skill" and not s["ok"] for s in steps):
        out["mcp_connected"] = True
    return out


def _skill_step(res: dict) -> dict:
    step = _step(
        "skill",
        ok=res["ok"],
        skipped=res["skipped"],
        detail=res.get("detail", ""),
        code=res.get("error_code", ""),
    )
    step["skill"] = res["state"]
    return step


def _skill_connect_step(host: str, steps: list[dict]) -> dict | None:
    """接入时的技能一步。Codex 不走这里；Claude Code 已装 Tavotto 插件时插件自带技能，不复制。"""
    if not hostskills.supports(host) and host not in hostskills.BUILTIN_HOSTS:
        return None
    if any(s["step"] == "register" and s.get("detail") == PLUGIN_DETAIL for s in steps):
        return None
    return _skill_step(hostskills.install_skill(host))


def overwrite_skill(host: str, project_root: str | None = None) -> dict:
    """界面「覆盖」：只把改过的技能换回自带版本。**绝不重写 MCP 配置**：走 `connect` 会用默认 env 重写那一条，
    把用户 `--project-root` 限定的文件夹冲成 `TAVOTTO_MCP_SCOPE=local`，等于悄悄放宽授权。"""
    if brand.is_beta():
        return _result(host, "connect", [_beta_step()])
    if host not in HOST_IDS or not hostskills.supports(host):
        return _result(host, "connect", [_step("host", ok=False, code=ERR_UNKNOWN_HOST)])
    if project_root:
        return _result(host, "connect", [_step("project_root", ok=False, code=ERR_BAD_ROOT)])
    out = _result(host, "connect", [_skill_step(hostskills.install_skill(host, force=True))])
    if out["ok"]:
        out["state"] = "needs_new_session"
    return out


def _write_host(host: str, launch: dict, env: dict) -> list[dict]:
    """把 tavotto 那一条按 `env` 写进宿主（Claude Code 走它的 CLI，其余写 JSON 文件）。"""
    if host == "claude-code":
        return _claude_code_connect(launch, env)
    fh = _FILE_HOSTS[host]
    if not fh.detect():
        return [_step("detect", ok=False, code=ERR_NOT_INSTALLED)]
    if _plugin_provides(host):
        return [_step("register", ok=True, skipped=True, detail=PLUGIN_DETAIL)]
    steps = [
        merge_json_file(t.path, _target_mutate(t, t.entry(launch, env)), what="config")
        for t in fh.targets()
    ]
    if fh.after_connect and all(s["ok"] for s in steps):
        extra = fh.after_connect(launch, env)
        if extra:
            steps.append(extra)
    return steps


def migrate_legacy_root(launch: dict | None) -> list[dict]:
    """旧版按钮写的 `TAVOTTO_MCP_ROOTS=<hosts.json 里那个文件夹>` → 现在的形状，只做一次（用户 2026-11-04）。

    只认**按钮自己写过的那一条**（`env` 恰好是 `{TAVOTTO_MCP_ROOTS: 记下的文件夹}`、命令相同）；用户手改过的、
    命令行显式写的别的文件夹都不碰。Claude Code 的配置归它的 CLI，`mcp list` 看得到 user 级 tavotto 就按新形状重登记。
    写文件照旧先备份；做完从 `hosts.json` 去掉 `project_root`，之后不再迁移。"""
    state = load_state()
    legacy = state.get("project_root")
    if not legacy or launch is None:
        return []
    old_env = {ROOTS_ENV: legacy}
    steps: list[dict] = []
    for host, fh in _FILE_HOSTS.items():
        if not fh.detect():
            continue
        if any(_target_entry_now(t) == t.entry(launch, old_env) for t in fh.targets()):
            steps += _write_host(host, launch, env_for(host))
    claude = _claude_argv()
    if claude:
        rc, out = _run([*claude, "mcp", "list"], timeout=60)
        if rc == 0 and any(line.strip().startswith(f"{SERVER_NAME}:") for line in out.splitlines()):
            steps += _claude_code_connect(launch, env_for("claude-code"))
    rest = {k: v for k, v in state.items() if k != "project_root"}
    _save_state({**rest, "migrated_project_root": legacy})
    return steps


def disconnect(host: str) -> dict:
    if brand.is_beta():
        return _result(host, "disconnect", [_beta_step()])
    if host not in HOST_IDS:
        return _result(host, "disconnect", [_step("host", ok=False, code=ERR_UNKNOWN_HOST)])
    if host == "codex":
        steps = _codex_disconnect()
    elif host == "claude-code":
        steps = _claude_code_disconnect()
    else:
        steps = [
            merge_json_file(t.path, _target_drop(t), what="config")
            for t in _FILE_HOSTS[host].targets()
            if t.path.is_file()
        ] or [_step("config", ok=True, skipped=True, detail="本来就没接入")]
    if host != "codex" and hostskills.supports(host):
        res = hostskills.remove_skill(host)
        if res["state"] != "none" or not res["ok"]:
            steps.append(_skill_step(res))
    out = _result(host, "disconnect", steps)
    if out["ok"]:
        out["state"] = "disconnected"
    return out


# ----------------------------------------------------------------------------- 卸载清理（ADR 0237）
def _same_path(a: str | None, b: str) -> bool:
    return bool(a) and os.path.normcase(os.path.normpath(a)) == os.path.normcase(
        os.path.normpath(b)
    )


def _goes_away_with(entry: dict | None, launch: dict) -> bool:
    """卸载**这一份**之后这一条就起不来了：命令就是这一份，或者早已指向不存在的程序。
    另一份还活着的 Tavotto 写的、用户自己写的都不算。"""
    return _is_tavotto_launch(entry) and (
        _same_path(entry["command"], launch["command"]) or _points_nowhere(entry)
    )


def _codex_plugin_goes_away(launch: dict) -> bool:
    """Codex 插件靠安装清单找 Tavotto：清单登记的就是这一份，卸载后插件才没了着落。"""
    from . import locate  # noqa: PLC0415

    return _same_path((locate.read_manifest() or {}).get("cli"), launch["command"])


def _disconnect_own(host: str, launch: dict) -> list[dict]:
    if host == "codex":
        if not (_codex_plugin_goes_away(launch) and _codex_connected()):
            return []
        return _codex_disconnect()
    if host == "claude-code":
        _forget_claude_pending()  # 没修完的那条也不留：重装之后不许自己接回来
        claude = _claude_argv()
        if not claude or not _goes_away_with(_claude_code_entry(), launch):
            return []
        rc, out = _run([*claude, "mcp", "remove", "--scope", "user", SERVER_NAME], timeout=20)
        return [
            _step(
                "unregister", ok=rc == 0, detail=out.strip()[-300:], code="" if rc == 0 else ERR_CLI
            )
        ]
    return [
        merge_json_file(t.path, _target_drop(t), what="config")
        for t in _FILE_HOSTS[host].targets()
        if _goes_away_with(_target_entry_now(t), launch)
    ]


def disconnect_all() -> dict:
    """卸载这一份 Tavotto 之前，把各编辑器里靠它起的那一条撤走（Windows 卸载器调）。一家出错不影响别家。

    写文件的在前、要起外部命令的在后：卸载器有总时限，被打断时快的那些已经做完了。"""
    if brand.is_beta():
        return {"ok": True, "action": "disconnect-all", "hosts": []}  # 测试版从没接入过，没有可撤的
    launch = mcp_launch()
    rows = []
    order = [*_FILE_HOSTS, "claude-code", "codex"]
    for h in order if launch else []:
        try:
            steps = _disconnect_own(h, launch)
            if not steps:
                continue
            # 同一家还留着一条（如 TRAE 与 TRAE CN 各连着一份 Tavotto）：技能按家删，删了那条就没有说明了
            kept = h in _FILE_HOSTS and any(map(_target_entry_now, _FILE_HOSTS[h].targets()))
            if all(s["ok"] for s in steps) and not kept and h != "codex" and hostskills.supports(h):
                steps.append(_skill_step(hostskills.remove_skill(h)))
            bad = next((s for s in steps if not s["ok"]), None)
            row = {"id": h, "ok": bad is None, "state": "failed" if bad else "disconnected"}
            if bad:
                row["error_code"] = bad.get("error_code", "failed")
        except Exception as exc:  # noqa: BLE001 — 卸载流程里绝不抛
            row = {"id": h, "ok": False, "state": "failed", "error_code": "disconnect_failed"}
            row["detail"] = str(exc)[-200:]
        rows.append(row)
    return {"ok": all(r["ok"] for r in rows), "action": "disconnect-all", "hosts": rows}


def _codex_plugin_version() -> str | None:
    """Codex 里已装插件的版本（缓存目录名，本机读，不起 codex 进程）；多份并存或读不出就是 None。"""
    from . import codexinstall, pluginmanifest  # noqa: PLC0415

    try:
        d = codexinstall.installed_plugin_dir()
    except Exception:  # noqa: BLE001
        return None
    return d.name if d is not None and pluginmanifest.semver(d.name) else None


def _plugin_lags(have: str | None) -> bool:
    """已装 Codex 插件版本低于这份 Tavotto；任一侧不是 x.y.z 就不判（比较复用 `pluginmanifest.semver`）。"""
    from . import pluginmanifest  # noqa: PLC0415

    h, w = pluginmanifest.semver(have), pluginmanifest.semver(hostskills._version())
    return h is not None and w is not None and h < w


def list_hosts() -> dict:
    launch = mcp_launch()
    if not brand.is_beta():  # 迁移会改编辑器配置；测试版的 list 严格只读
        migrate_legacy_root(launch)
    hosts = []
    for h in HOST_IDS:
        inst = installed(h)
        # 先问「指向还在不在」：Claude Code 的 `mcp list` 对一条起不来的登记照样列出名字
        broken = bool(inst and needs_repair(h))
        conn = bool(inst and not broken and connected(h, launch))
        row = {
            "id": h,
            "label": LABELS[h],
            "installed": inst,
            "connected": conn,
            "state": (
                "not_installed"
                if not inst
                else "needs_repair"
                if broken
                else "connected"
                if conn
                else "available"
            ),
            # 'builtin'：不需要单独复制（Codex 的插件自带；Claude 桌面版用 tavotto_guide）
            "skill": "builtin" if h == "codex" else hostskills.skill_state(h),
        }
        if conn and _plugin_provides(h):
            row["via_plugin"] = True  # 插件带来的，Tavotto 断不开；界面据此不给「断开」
        # 版本都是本机读（缓存目录名 / 技能校验记录），`list` 不联网、不多起进程
        if h == "codex":
            ver = _codex_plugin_version() if conn else None
            if ver:
                row["version"] = ver
                if _plugin_lags(ver):
                    row["update"] = {"latest": hostskills._version(), "how": "codex_plugin"}
        elif conn:
            ver = hostskills.installed_version(h)
            if ver:
                row["version"] = ver
        hosts.append(row)
    return {"ok": True, "action": "list", "server": launch is not None, "hosts": hosts}


# ----------------------------------------------------------------------------- 启动同步（ADR 0170 裁决 6）
def _now() -> float:
    return time.time()


def _update_disabled() -> bool:
    return bool(os.environ.get(NO_UPDATE_ENV)) or (
        (os.environ.get(DISABLE_UPDATE_ENV) or "").strip() in DISABLE_UPDATE_TRUTHY
    )


def _backoff_active() -> bool:
    rec = (load_state().get(BACKOFF_KEY) or {}).get("codex")
    at = rec.get("at") if isinstance(rec, dict) else None
    return isinstance(at, (int, float)) and 0 <= _now() - at < PLUGIN_RETRY_SECONDS


def _set_backoff(code: str | None) -> None:
    """失败记一笔（`code`），成功清掉（None）。写不了就算了：退避只是少打扰，不是状态机。"""
    try:
        state = load_state()
        book = dict(state.get(BACKOFF_KEY) or {})
        if code:
            book["codex"] = {"at": _now(), "error_code": code}
        else:
            book.pop("codex", None)
        state = {k: v for k, v in state.items() if k != BACKOFF_KEY}
        if book:
            state[BACKOFF_KEY] = book
        _save_state(state)
    except OSError:
        pass


def _sync_codex_plugin(upgrade_plugins: bool) -> dict:
    """Codex 插件：只有明确要求、没被关、落后了、没在退避期、没人在更新时才下载。失败只记不抛。"""
    from . import codexinstall  # noqa: PLC0415

    if not upgrade_plugins:
        return {"plugin": "not_requested"}
    if _update_disabled():
        return {"plugin": "disabled"}
    have = _codex_plugin_version()
    if not _plugin_lags(have):
        return {"plugin": "current", **({"version": have} if have else {})}
    if _backoff_active():
        return {"plugin": "backoff"}
    try:
        with codexinstall._marketplace_lock(codexinstall.archive_marketplace_dir().parent):
            pass  # 只探一下有没有别的 upgrade 在跑；真正的锁由流水线自己拿
    except codexinstall._MarketplaceBusy:
        return {"plugin": "busy"}
    except OSError:
        pass
    try:
        ok, steps, _summary = codexinstall._run_pipeline(apply=True, upgrade=True)
    except Exception as exc:  # noqa: BLE001 — 启动同步绝不抛
        ok, steps = (
            False,
            [_step("codex", ok=False, code=ERR_PLUGIN_UPGRADE, detail=str(exc)[-200:])],
        )
    if ok:
        _set_backoff(None)
        return {"plugin": "upgraded", "from": have, "to": _codex_plugin_version()}
    code = next((s.get("error_code") for s in steps if not s["ok"] and s.get("error_code")), None)
    code = code or ERR_PLUGIN_UPGRADE
    _set_backoff(code)
    return {"plugin": "failed", "error_code": code}


def sync(*, upgrade_plugins: bool = False) -> dict:
    """桌面版启动时调：只处理**已接入**的宿主。指向已不存在的程序的先就地修好（`repair`，不起服务、不弹任何东西），
    再同步技能与插件。技能 missing / stale 补上（本机复制，不联网）；`modified` 不动、如实报；
    Codex 插件只有 `upgrade_plugins` 且没被关时才联网更新。每个宿主一条，失败带稳定 `error_code`，整体不抛。"""
    if brand.is_beta():
        return {"ok": True, "action": "sync", "hosts": []}  # 启动时静默调用：不修、不补、不联网
    launch = mcp_launch()
    can_repair = launch is not None and not running_from_temp_location(launch["command"])
    rows = []
    for h in HOST_IDS:
        row: dict = {"id": h}
        done = "synced"
        try:
            inst = installed(h)
            if inst and can_repair and needs_repair(h):
                bad = next((s for s in repair(h, launch) if not s["ok"]), None)
                if bad:
                    row.update(ok=False, state="failed", error_code=bad.get("error_code", "failed"))
                    rows.append(row)
                    continue
                done = "repaired"
            if inst and can_repair:
                bad = next((s for s in fill_new_locations(h, launch) if not s["ok"]), None)
                if bad:
                    row.update(ok=False, state="failed", error_code=bad.get("error_code", "failed"))
                    rows.append(row)
                    continue
            if not (inst and connected(h, launch)):
                # 修好了但仍不算「已接入」：用户自己改过别的字段，修指向之外不再动它
                row.update(ok=True, state=done if done == "repaired" else "not_connected")
            elif h == "codex":
                row.update(
                    ok=True, state=done, skill="builtin", **_sync_codex_plugin(upgrade_plugins)
                )
                if row["plugin"] == "failed":
                    row.update(ok=False, state="failed")
            elif h in hostskills.BUILTIN_HOSTS:
                row.update(ok=True, state=done, skill="builtin")
            elif not hostskills.supports(h):
                row.update(ok=True, state=done, skill="none")
            elif _plugin_provides(h):
                row.update(ok=True, state=done, skill="plugin")
            else:
                res = hostskills.install_skill(h)
                row.update(ok=res["ok"], state=done if res["ok"] else "failed", skill=res["state"])
                if res.get("error_code"):
                    row["error_code"] = res["error_code"]
        except Exception as exc:  # noqa: BLE001 — 一家出错不影响别家，也不抛给启动流程
            row.update(ok=False, state="failed", error_code="sync_failed", detail=str(exc)[-200:])
        rows.append(row)
    return {"ok": all(r["ok"] for r in rows), "action": "sync", "hosts": rows}


# ----------------------------------------------------------------------------- CLI
def _emit(result: dict, as_json: bool) -> int:
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        for s in result.get("steps", []):
            mark = "skipped" if s.get("skipped") else ("ok" if s["ok"] else "failed")
            print(f"[{mark}] {s['step']}: {s.get('detail', '')}")
        for h in result.get("hosts", []):
            if result.get("action") in ("sync", "disconnect-all"):
                print(f"{h['id']}: {h['state']}")
                continue
            mark = (
                "connected"
                if h["connected"]
                else ("available" if h["installed"] else "not detected")
            )
            print(f"{h['label']}: {mark}")
    return 0 if result.get("ok") else 1


def cli(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="tavotto hosts",
        description=f"Connect {PRODUCT_NAME} to the AI editors on this computer (configuration is backed up first).",
    )
    ap.add_argument("action", choices=("list", "connect", "disconnect", "disconnect-all", "sync"))
    ap.add_argument("host", nargs="?", choices=HOST_IDS)
    ap.add_argument(
        "--project-root",
        help="authorize only this project folder (optional; when omitted, the project directory reported by the host takes precedence, and other hosts may use any location on this computer except credential files)",
    )
    ap.add_argument(
        "--force-skill",
        action="store_true",
        help="connect: overwrite the skill folder even if it was modified (default: leave modified folders alone)",
    )
    ap.add_argument(
        "--upgrade-plugins",
        action="store_true",
        help="sync: update the Codex plugin over the network when it is out of date",
    )
    ap.add_argument("--json", action="store_true", help="print the result as one line of JSON")
    args = ap.parse_args(argv)
    if args.action == "sync":
        return _emit(sync(upgrade_plugins=args.upgrade_plugins), args.json)
    if args.action == "disconnect-all":
        return _emit(disconnect_all(), args.json)
    if args.action == "list":
        return _emit(list_hosts(), args.json)
    if not args.host:
        ap.error("connect / disconnect 要指定宿主")
    if args.action == "connect":
        if args.force_skill:
            return _emit(overwrite_skill(args.host, args.project_root), args.json)
        return _emit(connect(args.host, args.project_root), args.json)
    return _emit(disconnect(args.host), args.json)
