"""按项目的运行环境变量（ADR 0221 修订 §九-2，`set_run_environment`）。

项目运行设置里的 `run_environment`：Tavotto 替这个项目的脚本多设几个环境变量、多几个可执行文件目录、
（Windows）多几个 DLL 搜索目录——例如脚本要 `OMP_NUM_THREADS`、`MPLBACKEND`，或一个只在某个目录里的 `.dll`。

存放：`config.project_settings(<项目>)["run_environment"]`（与 `workdir` / `pathignore` 同一处，不写用户项目），
所以 `fixtools/snapshots.settings_keys()` 一加键，修复会话的快照与回滚就覆盖它。形状：

    {"set": {"KEY": "value"}, "path_prepend": ["/abs/dir"], "dll_dirs": ["C:\\\\abs\\\\dir"]}

三个字段都可缺；整个键缺 = 没设过。键名与 `projectenv.SETTINGS_KEY`（`environment` = 项目用哪个解释器环境）不同，别混。

**同源（两条入口一个出处）**：子进程 env 只在 `apply()` 一处叠——safe worker 的 Python 池 spawn（`pool.launch_env`）与桌面拥有的
native 会话（`desktopproc.start`）都调它，叠在 Conda 激活 / ROOT 叠加层**之后**。`dll_dirs` 经私有变量 `DLL_DIRS_ENV` 交给
子进程里的启动钩子（`bridgeboot.install_run_dll_directories`，worker 与 native bridge 同一个装配点）做 `os.add_dll_directory`。
不进 `ExecutionSpec.env`（spec 会进回执与调试载荷）；workerd 的 spawn 规格没有它的位置，有运行环境时 workerd 让位给 Python 池。
池键 / 缓存目录多一段 `key()`（空配置没有这一段，键逐字节不变）。terminal 档（`tavotto run`）是用户自己的 shell，不叠。

**校验只有一个出处**（`clean()` / `normalize()`）：写入时严格（拒绝就抛），读取时宽松（config.json 可能被手改——
不合格的条目直接丢掉，绝不原样交给子进程）。纯标准库；Flask 父进程侧。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from . import config

SETTINGS_KEY = "run_environment"

#: 传给子进程的私有变量：`dll_dirs`（`os.pathsep` 连接）。值由启动钩子读（`bridgeboot.RUN_DLL_DIRS_ENV` 镜像，
#: `tests/test_run_environment.py` 对拍）。只在 Windows 上设。
DLL_DIRS_ENV = "TAVOTTO_RUN_DLL_DIRS"

MAX_VARIABLES = 16
MAX_KEY_LEN = 64
MAX_VALUE_LEN = 512
MAX_DIRS = 8
MAX_DIR_LEN = 512

_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
#: 精确拒绝（折成大写比较：Windows 的环境变量名不分大小写）
_DENIED_EXACT = frozenset(
    {
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONINSPECT",
        "PYTHONIOENCODING",  # worker 协议按 UTF-8 读写，改了编码会读坏信封
        "PYTHONWARNINGS",  # `error` 会把 warning 变成异常；worker 一条 warning 即阻断（写回事务）
        "LD_PRELOAD",
        "LD_AUDIT",
    }
)
#: 前缀拒绝：`DYLD_*`（macOS 的动态库注入）与 Tavotto 自己的 `TAVOTTO_*`
_DENIED_PREFIX = ("DYLD_", "TAVOTTO_")
#: `PATH` 不走 `set`（会整条换掉）：用 `path_prepend`
_PATH_NAME = "PATH"
#: 允许，但卡片要单独提示一句（脚本会优先从这些目录 import）
PYTHONPATH_NAME = "PYTHONPATH"

CODE_BAD_KEY = "run_env_bad_key"
CODE_DENIED_KEY = "run_env_denied_key"
CODE_CREDENTIAL_KEY = "run_env_credential_key"
CODE_BAD_VALUE = "run_env_bad_value"
CODE_BAD_DIR = "run_env_bad_dir"
CODE_TOO_MANY = "run_env_too_many"


class RunEnvError(ValueError):
    """写入被拒。`code` 是稳定码，`str(exc)` 是不含值原文以外内容的英文短理由（给 AI 看，不是给用户的界面文案）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_nt(nt: bool | None) -> bool:
    return os.name == "nt" if nt is None else nt


def _fold(name: str) -> str:
    return name.upper()


def check_key(key: object) -> str:
    """一个变量名合格就原样回，否则抛 `RunEnvError`。名字永远折大写比对（Windows 不分大小写，也防 `pythonhome`）。"""
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LEN or not _KEY_RE.fullmatch(key):
        raise RunEnvError(
            CODE_BAD_KEY,
            f"Variable names must be 1-{MAX_KEY_LEN} characters: letters, digits and underscores, "
            "not starting with a digit.",
        )
    up = _fold(key)
    if up == _PATH_NAME:
        raise RunEnvError(
            CODE_DENIED_KEY, "Use `path_prepend` to add folders to PATH; PATH itself cannot be set."
        )
    if up in _DENIED_EXACT or up.startswith(_DENIED_PREFIX):
        raise RunEnvError(
            CODE_DENIED_KEY,
            f"{key} cannot be set: it changes how Python or the loader starts, or is reserved.",
        )
    from .fixtools import (
        readscope,  # 判据只有一个出处；函数内 import：只在写入 / 非空读取时才付这份代价
    )

    if readscope.is_credential_name(key):
        raise RunEnvError(
            CODE_CREDENTIAL_KEY,
            f"{key} looks like a credential name; secrets are never stored in project settings.",
        )
    return key


def check_value(key: str, value: object) -> str:
    if not isinstance(value, str) or "\x00" in value or "\n" in value or "\r" in value:
        raise RunEnvError(CODE_BAD_VALUE, f"The value of {key} must be a single-line string.")
    if len(value) > MAX_VALUE_LEN:
        raise RunEnvError(
            CODE_BAD_VALUE, f"The value of {key} is longer than {MAX_VALUE_LEN} characters."
        )
    return value


def check_dir(raw: object, what: str) -> str:
    """目录项：绝对路径、已存在、是目录。写入时才查存在（应用时目录没了就跳过）。"""
    if not isinstance(raw, str) or not raw or "\x00" in raw or len(raw) > MAX_DIR_LEN:
        raise RunEnvError(CODE_BAD_DIR, f"Each {what} entry must be a folder path string.")
    path = raw.strip()
    if not path or not os.path.isabs(path):
        raise RunEnvError(CODE_BAD_DIR, f"{what}: {raw!r} is not an absolute folder path.")
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        raise RunEnvError(CODE_BAD_DIR, f"{what}: {raw!r} does not exist or is not a folder.")
    return path


def clean(*, set_vars: object = None, path_prepend: object = None, dll_dirs: object = None) -> dict:
    """严格校验并规整（写入用）：只回给出的那些字段。拒绝就抛 `RunEnvError`。"""
    out: dict = {}
    if set_vars is not None:
        if not isinstance(set_vars, dict):
            raise RunEnvError(
                CODE_BAD_VALUE, "`set` must be an object of variable names and string values."
            )
        if len(set_vars) > MAX_VARIABLES:
            raise RunEnvError(CODE_TOO_MANY, f"At most {MAX_VARIABLES} variables can be set.")
        folded: set[str] = set()
        cleaned: dict[str, str] = {}
        for key, value in set_vars.items():
            check_key(key)
            if _fold(key) in folded:
                raise RunEnvError(
                    CODE_BAD_KEY,
                    f"{key} is listed twice (names are not case sensitive on Windows).",
                )
            folded.add(_fold(key))
            cleaned[key] = check_value(key, value)
        out["set"] = cleaned
    for field, raw in (("path_prepend", path_prepend), ("dll_dirs", dll_dirs)):
        if raw is None:
            continue
        if not isinstance(raw, list):
            raise RunEnvError(CODE_BAD_DIR, f"`{field}` must be a list of folder paths.")
        if len(raw) > MAX_DIRS:
            raise RunEnvError(CODE_TOO_MANY, f"At most {MAX_DIRS} folders in `{field}`.")
        dirs: list[str] = []
        for item in raw:
            path = check_dir(item, field)
            if path not in dirs:
                dirs.append(path)
        out[field] = dirs
    return out


def normalize(raw: object) -> dict:
    """读取用：把存的东西规整成 `{set, path_prepend, dll_dirs}`；不合格的条目**丢掉**（不抛、不交给子进程）。
    不查目录是否存在（`apply()` 才查：目录没了就跳过这一项）。"""
    out: dict = {"set": {}, "path_prepend": [], "dll_dirs": []}
    if not isinstance(raw, dict):
        return out
    stored_set = raw.get("set")
    if isinstance(stored_set, dict):
        seen: set[str] = set()
        for key, value in stored_set.items():
            try:
                check_key(key)
                check_value(key, value)
            except RunEnvError:
                continue
            if _fold(key) in seen or len(out["set"]) >= MAX_VARIABLES:
                continue
            seen.add(_fold(key))
            out["set"][key] = value
    for field in ("path_prepend", "dll_dirs"):
        items = raw.get(field)
        if not isinstance(items, list):
            continue
        for item in items:
            if (
                isinstance(item, str)
                and item
                and "\x00" not in item
                and len(item) <= MAX_DIR_LEN
                and os.path.isabs(item)
                and item not in out[field]
                and len(out[field]) < MAX_DIRS
            ):
                out[field].append(item)
    return out


def is_empty(cfg: dict) -> bool:
    return not (cfg.get("set") or cfg.get("path_prepend") or cfg.get("dll_dirs"))


def for_project(project_root: str | Path) -> dict:
    """这个项目此刻生效的运行环境（已规整；没设过 = 全空）。"""
    stored = (config.project_settings(str(Path(project_root))) or {}).get(SETTINGS_KEY)
    if stored is None:
        return normalize(None)
    return normalize(stored)


def write(project_root: str | Path, cfg: dict | None) -> None:
    """写入（`None` / 空 = 清掉这个键）。调用方已经 `clean()` 过。"""
    value = (
        None
        if cfg is None or is_empty(cfg)
        else {k: cfg[k] for k in ("set", "path_prepend", "dll_dirs") if cfg.get(k)}
    )
    config.set_project_settings(str(Path(project_root)), {SETTINGS_KEY: value})


def key(project_root: str | Path) -> str:
    """池键 / 缓存目录的区分段（`pool._worker_key` / `_worker_base`）：没设就是空串（键逐字节不变）。
    变量原文不进键：只取规整后内容的摘要。"""
    cfg = for_project(project_root)
    if is_empty(cfg):
        return ""
    payload = json.dumps(cfg, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return "re" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def apply(env: dict | None, cfg: dict, *, nt: bool | None = None) -> dict:
    """把运行环境叠到 `env`（None = 当前进程环境的拷贝）上，回**新字典**；`cfg` 为空就原样（拷贝）返回。

    **唯一叠加点**（safe 与桌面 native 两条入口同用）：`set` 逐个设（Windows 上覆盖同名异大小写键，不并存）；`path_prepend`
    前置到**这份 env 自己的** `PATH`（Conda 激活后的那份，不是 Tavotto 自己的）、目录此刻不在就跳过；Windows 上 `dll_dirs`
    经私有变量交给启动钩子。`cfg` 要已规整（`for_project` / `normalize` 的结果）。"""
    out = dict(os.environ if env is None else env)
    if is_empty(cfg):
        return out
    nt = _is_nt(nt)
    sep = ";" if nt else ":"
    for name, value in cfg["set"].items():
        if nt:
            for existing in [k for k in out if _fold(k) == _fold(name) and k != name]:
                del out[existing]
        out[name] = value
    dirs = [d for d in cfg["path_prepend"] if os.path.isdir(d)]
    if dirs:
        path_key = (
            next((k for k in out if _fold(k) == _PATH_NAME), _PATH_NAME) if nt else _PATH_NAME
        )
        old = out.get(path_key, "")
        out[path_key] = sep.join([*dirs, old] if old else dirs)
    dlls = [d for d in cfg["dll_dirs"] if os.path.isdir(d)]
    if nt and dlls:
        out[DLL_DIRS_ENV] = ";".join(dlls)
    return out
