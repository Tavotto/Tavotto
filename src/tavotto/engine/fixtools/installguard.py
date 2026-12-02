"""`run_command` 的「装包 / 建环境 / 改 wheel」拦截（错误码 `use_install_tools`，第六轮评测）。

装包与建环境只能走 `install_packages` / `change_python`：它们有同意卡、快照、只装 wheel、源码编译闸门、受管环境纪律。
评测里内置修复 AI 曾用 `run_command` 把为别的 Python 小版本编译的 wheel **改标签后硬装**进项目环境（二进制 ABI 对不上：崩溃或静默算错），
还有一次用它在项目文件夹里自建 venv，绕开 `change_python` 的拒绝。所以在弹任何卡、起任何进程**之前**，按命令**形状**拒绝。

这是一张**形状拦截表**（看 argv，不看意图），尽力而为、不是安全边界（沙盒才是）：任意 Python 脚本里再调 pip 它看不见。
先剥掉包装器（`env` / `nice` / `timeout` / `xargs` / `arch -x86_64` / `env -S "…"` 等）与 `.exe` / `.cmd` / `.bat` 后缀、取程序名（绝对路径只看文件名），然后：

* **pip / pip3 / pip3.12 / `python -m pip` / `py -3.12 -m pip` / pip 的 zipapp**：只放行只读子命令
  `list show freeze check inspect hash debug help index search`、`config list|get|debug`、`cache dir|info|list`、`--version`；
  其余（install / uninstall / download / wheel / lock / cache purge|remove / config set|unset|edit / 认不出的）一律拒。
* **`python -m ensurepip|venv|virtualenv|wheel|installer|easy_install|piptools|pipx`**、`get-pip.py`、`virtualenv`、`easy_install`、`pip-sync`、
  `uvx` / `pipx run`、`wheel`（`wheel tags|pack|unpack|convert` 等，整个拒）。
* **`setup.py install|develop|easy_install|bdist_wheel|bdist_egg`**（`python setup.py …` 或直接执行）。
* **uv**：只放行 `--version` / `version` / `help` / `tree` / `pip list|show|freeze|check|tree` / `python list|find|dir` / `tool list|dir` / `cache dir`；
  `add` `sync` `venv` `lock` `remove` `pip install` `tool install` `python install` `run --with …` 等拒。
* **conda / mamba / micromamba**：只放行 `list info search repoquery help --version`、`config --show…`、`env list|export`；`install create remove update env create` 等拒。
* **poetry / pdm / pipenv / hatch / rye / pyenv / pipx**：只放行各自的只读查询（`show` / `list` / `info` / `graph` / `versions` / `--version`…）；`add install remove update lock sync env use`、`pyenv install` 等拒。
* `uv run` / `poetry run` / `conda run` / `pdm run` … 后面再跟的命令，**每个起点**都按上面再查一遍（`uv run pip install x` 同样拒）。
* **改 wheel 文件**：任何参数含 `.whl` 且程序是改动型（`mv cp rename ren move copy rm del zip unzip(非 -l/-Z/-t/-v/-p) 7z tar sed perl dd ln install ditto xcopy robocopy rsync touch truncate`、`python -m zipfile -e|-c`）→ 拒。
* **`python -c "…"`**：代码里出现 `ensurepip` / `venv` / `virtualenv` / `easy_install` / `installer` / `wheel` / `.whl`，或出现 `pip` 同时出现 `install|uninstall|download|_internal|main(|subprocess|system|Popen` → 拒（字符串匹配，只挡直白写法）。

**不拦（只读查询）**：`pip list|show|freeze|check|index versions|--version`、`python -m pip list`、`uv pip list`、`conda list|info|env list`、`ls x.whl`、`unzip -l x.whl`、`shasum x.whl`、`python -c "import pip; print(pip.__version__)"`。
认不出子命令的一律按「拒」（宁可多拦一次，模型会改用 `install_packages` / `change_python` / `check_package_availability`）。
"""

from __future__ import annotations

import os
import re
import shlex

ERROR_CODE = "use_install_tools"

MESSAGE = (
    "Installing, uninstalling or downloading packages, creating or changing environments, and editing wheel files "
    "are never done with run_command (or experiments). Use install_packages for packages (check_package_availability "
    "first to see what exists for this Python) and change_python for a new or different Python environment; "
    "they ask the user, take snapshots and install only matching wheels. If those tools refuse, tell the user why instead of working around them"
)

_PIP = re.compile(r"pip\d*(?:\.\d+)*")
_PYTHON = re.compile(r"(?:python|pypy)\d*(?:\.\d+)*w?|py|pythonw")
_PIP_SCRIPT = re.compile(r"(?:pip|__pip-runner__)[\w.-]*\.(?:pyz|py)", re.IGNORECASE)
_EASY_INSTALL = re.compile(r"easy_install[\d.-]*")
_HELP_ONLY = frozenset({"--version", "-V", "-h", "--help", "help", "version"})

#: 转手执行别的程序：`_unwrap` 之外再补的几个（`env` / `nice` / `timeout` / `xargs` 等在 `command._WRAPPERS`）
_EXTRA_WRAPPERS = frozenset({"arch", "caffeinate", "xcrun", "stdbuf", "chronic"})
_WRAPPERS = frozenset(
    {
        "env",
        "nice",
        "nohup",
        "time",
        "timeout",
        "command",
        "exec",
        "stdbuf",
        "setsid",
        "ionice",
        "chrt",
        "taskset",
        "xargs",
        "unbuffer",
        "start",
        "sudo",
        "doas",
    }
    | _EXTRA_WRAPPERS
)

_PIP_READONLY = frozenset(
    {"list", "show", "freeze", "check", "inspect", "hash", "debug", "help", "index", "search"}
)
#: pip 全局选项里带值的几个：跳过它们的值再找子命令
_PIP_VALUE_OPTS = frozenset(
    {
        "--python",
        "--log",
        "--proxy",
        "--retries",
        "--timeout",
        "--exists-action",
        "--trusted-host",
        "--cert",
        "--client-cert",
        "--cache-dir",
        "--use-feature",
        "--use-deprecated",
        "--keyring-provider",
        "--resume-retries",
    }
)
_PYTHON_VALUE_OPTS = frozenset({"-W", "-X", "--check-hash-based-pycs"})

_ALWAYS_BLOCKED_MODULES = frozenset(
    {"ensurepip", "venv", "virtualenv", "wheel", "installer", "piptools", "pipx", "easy_install"}
)
_ALWAYS_BLOCKED_PROGRAMS = frozenset({"virtualenv", "pip-sync", "uvx", "wheel", "pyvenv"})

_CONDA_LIKE = frozenset({"conda", "mamba", "micromamba"})

_WHEEL_MUTATORS = frozenset(
    {
        "mv",
        "cp",
        "rename",
        "ren",
        "move",
        "copy",
        "rm",
        "del",
        "erase",
        "zip",
        "unzip",
        "7z",
        "7za",
        "7zr",
        "tar",
        "sed",
        "perl",
        "dd",
        "ln",
        "install",
        "ditto",
        "xcopy",
        "robocopy",
        "rsync",
        "touch",
        "truncate",
        "wheel",
    }
)
_UNZIP_READ = frozenset({"-l", "-Z", "-t", "-v", "-p", "-lv", "-vl"})
_SETUP_COMMANDS = frozenset({"install", "develop", "easy_install", "bdist_wheel", "bdist_egg"})

_CODE_ALWAYS = re.compile(
    r"ensurepip|\bvenv\b|virtualenv|easy_install|\binstaller\b|\bwheel\b|\.whl", re.IGNORECASE
)
_CODE_PIP = re.compile(r"\bpip\b", re.IGNORECASE)
_CODE_PIP_ACTION = re.compile(
    r"install|uninstall|download|_internal|main\(|subprocess|system|popen", re.IGNORECASE
)


def _name(token: str) -> str:
    base = os.path.basename(token.replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


def _strip(argv: list[str]) -> list[str]:
    """剥掉包装器及其选项 / 赋值 / 数字参数（最多 6 层）；`env -S "pip install x"` 这种单个 token 带空格的也拆开。"""
    cur = list(argv)
    for _ in range(6):
        if not cur:
            break
        if " " in cur[0].strip() and len(cur) == 1:
            try:
                cur = shlex.split(cur[0])
            except ValueError:
                break
            continue
        prog = _name(cur[0])
        if prog not in _WRAPPERS:
            break
        i = 1
        while i < len(cur):
            tok = cur[i]
            if prog == "arch" and tok == "-arch" and i + 1 < len(cur):
                i += 2
                continue
            if tok.startswith("-") or "=" in tok or re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", tok):
                if prog == "env" and tok in ("-S", "--split-string") and i + 1 < len(cur):
                    try:
                        cur = shlex.split(cur[i + 1]) + cur[i + 2 :]
                    except ValueError:
                        cur = cur[i + 1 :]
                    break
                i += 1
                continue
            cur = cur[i:]
            break
        else:
            cur = []
    return cur


def _first_sub(args: list[str], value_opts: frozenset[str] = frozenset()) -> tuple[str | None, int]:
    """第一个不是选项的 token（及其下标）；认不出（选项值被当子命令）时调用方按「拒」处理。"""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok.startswith("-"):
            i += 2 if tok in value_opts and "=" not in tok else 1
            continue
        return tok, i
    return None, -1


def _only_help(args: list[str]) -> bool:
    return bool(args) and all(a in _HELP_ONLY for a in args)


def _pip_blocked(args: list[str]) -> bool:
    sub, i = _first_sub(args, _PIP_VALUE_OPTS)
    if sub is None:
        return False  # `pip`、`pip --version`
    rest = args[i + 1 :]
    if sub in _PIP_READONLY:
        return False
    if sub == "config":
        return not (rest and rest[0] in ("list", "get", "debug"))
    if sub == "cache":
        return not (rest and rest[0] in ("dir", "info", "list"))
    return True


def _uv_blocked(args: list[str], depth: int) -> bool:
    if _only_help(args):
        return False
    sub, i = _first_sub(args)
    if sub is None:
        return False
    rest = args[i + 1 :]
    nxt = rest[0] if rest else None
    if sub in ("version", "help", "tree"):
        return False
    if sub == "pip":
        return nxt not in ("list", "show", "freeze", "check", "tree")
    if sub == "python":
        return nxt not in ("list", "find", "dir")
    if sub == "tool":
        return nxt not in ("list", "dir")
    if sub == "cache":
        return nxt != "dir"
    if sub == "run":
        if any(t == "--with" or t.startswith(("--with=", "--with-requirements")) for t in rest):
            return True
        return _tails_blocked(rest, depth)
    return True


def _conda_blocked(args: list[str], depth: int) -> bool:
    if _only_help(args):
        return False
    sub, i = _first_sub(args)
    if sub is None:
        return False
    rest = args[i + 1 :]
    if sub in ("list", "info", "search", "repoquery", "help"):
        return False
    if sub == "config":
        return not any(t.startswith("--show") for t in rest)
    if sub == "env":
        return not (rest and rest[0] in ("list", "export"))
    if sub == "run":
        return _tails_blocked(rest, depth)
    return True


def _simple_tool_blocked(prog: str, args: list[str], depth: int) -> bool:
    """poetry / pdm / pipenv / hatch / rye / pyenv / pipx：只读查询放行，`run` 往后再查。"""
    if _only_help(args):
        return False
    sub, i = _first_sub(args)
    if sub is None:
        return prog == "pipenv" and any(a not in ("--venv", "--where", "--py") for a in args)
    rest = args[i + 1 :]
    if sub == "run":
        return _tails_blocked(rest, depth)
    readonly = {
        "poetry": {"show", "about", "check"},
        "pdm": {"list", "info", "show", "search"},
        "pipenv": {"graph", "check"},
        "hatch": set(),
        "rye": {"show", "list"},
        "pyenv": {"versions", "version", "which", "whence", "prefix", "root", "commands", "help"},
        "pipx": {"list", "environment"},
    }[prog]
    if sub in readonly:
        return False
    if prog == "poetry" and sub == "env":
        return not (rest and rest[0] in ("list", "info"))
    if prog == "hatch" and sub == "env":
        return not (rest and rest[0] in ("show", "find"))
    return True


def _tails_blocked(rest: list[str], depth: int) -> bool:
    return any(_blocked(rest[i:], depth + 1) for i in range(len(rest)))


def _has_whl(tokens: list[str]) -> bool:
    return any(".whl" in t.lower() for t in tokens)


def _python_blocked(args: list[str], depth: int) -> bool:
    i = 0
    while i < len(args):
        tok = args[i]
        if not tok.startswith("-") or tok == "-":
            break
        if tok in _PYTHON_VALUE_OPTS:
            i += 2
            continue
        if tok == "-m" or re.fullmatch(r"-[A-Za-z]*m", tok):
            if i + 1 >= len(args):
                return False
            return _module_blocked(args[i + 1], args[i + 2 :], depth)
        if tok.startswith("-m") and len(tok) > 2:
            return _module_blocked(tok[2:], args[i + 1 :], depth)
        if tok == "-c" or re.fullmatch(r"-[A-Za-z]*c", tok):
            code = args[i + 1] if i + 1 < len(args) else ""
            return _code_blocked(code)
        if tok.startswith("-c") and len(tok) > 2:
            return _code_blocked(tok[2:])
        i += 1
    if i >= len(args):
        return False
    script, rest = args[i], args[i + 1 :]
    base = _name(script)
    if base == "get-pip.py" or base.startswith("virtualenv"):
        return True
    if _PIP_SCRIPT.fullmatch(os.path.basename(script.replace("\\", "/"))):
        return _pip_blocked(rest)
    if base == "setup.py":
        return any(t in _SETUP_COMMANDS for t in rest)
    return False


def _module_blocked(module: str, rest: list[str], depth: int) -> bool:
    head = module.split(".")[0].lower()
    if head in _ALWAYS_BLOCKED_MODULES:
        return not _only_help(rest)
    if head == "zipfile":
        return _has_whl(rest) and any(t in ("-e", "-c") for t in rest)
    return _tool_blocked(head, rest, depth)


def _code_blocked(code: str) -> bool:
    if _CODE_ALWAYS.search(code):
        return True
    return bool(_CODE_PIP.search(code) and _CODE_PIP_ACTION.search(code))


def _tool_blocked(prog: str, args: list[str], depth: int) -> bool:
    if _PIP.fullmatch(prog):
        return _pip_blocked(args)
    if prog == "uv":
        return _uv_blocked(args, depth)
    if prog in _CONDA_LIKE:
        return _conda_blocked(args, depth)
    if prog in ("poetry", "pdm", "pipenv", "hatch", "rye", "pyenv", "pipx"):
        if prog == "pipx" and args[:1] == ["run"]:
            return True
        return _simple_tool_blocked(prog, args, depth)
    return False


def _blocked(argv: list[str], depth: int = 0) -> bool:
    if depth > 6:
        return True  # 嵌太深的跑器套跑器：当成绕行
    cur = _strip(argv)
    if not cur:
        return False
    prog, args = _name(cur[0]), cur[1:]
    if prog in _ALWAYS_BLOCKED_PROGRAMS or _EASY_INSTALL.fullmatch(prog):
        return not _only_help(args)
    if prog == "setup.py":
        return any(t in _SETUP_COMMANDS for t in args)
    if _PYTHON.fullmatch(prog):
        if _python_blocked(args, depth):
            return True
    elif _tool_blocked(prog, args, depth):
        return True
    if prog in _WHEEL_MUTATORS and _has_whl(args):
        if prog == "unzip" and any(t in _UNZIP_READ for t in args):
            return False
        return True
    return False


def install_block_reason(argv: list[str]) -> str | None:
    """这条 argv 是不是装包 / 建环境 / 改 wheel 的形状：是 → 回给模型看的话（不含命令内容），否则 None。"""
    return MESSAGE if _blocked(list(argv)) else None
