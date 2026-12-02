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
* **conda / mamba / micromamba**：白名单——只放行 `list info search repoquery help clean --version`、`config --show…`、`env list|export`，
  以及裸 `conda -c CODE`（TVD-V7R4，代码照 `python -c` 的规则查）；其余（`install create remove update build index pack`、插件子命令……）一律拒。
* **poetry / pdm / pipenv / hatch / rye / pyenv / pipx**：只放行各自的只读查询（`show` / `list` / `info` / `graph` / `versions` / `--version`…）；`add install remove update lock sync env use`、`pyenv install` 等拒。
* **会建 / 同步环境的跑器本身就是安装器，不看后面跟的命令**：`uv run`（含 `uv tool run` / `uvx`）、`poetry run|shell`、`pdm run|shell`、`hatch run|shell`、`rye run`、`pipenv run|shell`、`pixi run|shell`
  （uv 文档：`run` 会在执行前建 / 更新环境）。**`conda|mamba|micromamba run` 只在已有环境里执行、不建环境**，放行，但后面跟的命令每个起点都再查一遍（`conda run pip install x` 拒）。
* **包装器按各自的选项语法剥壳**（`env -u NAME -C DIR -S STR NAME=VAL…`、`timeout -s SIG -k DUR DURATION`、`nice -n N`、`xargs -I R -n N …`、`arch -arch NAME` 等，见 `_WRAP`）；
  包装器后面有**认不出的选项**就当「分析不了」整条拒（对带冷门选项的包装器会多拦，可接受）。
* `cmd /c` / `powershell -Command` / `sh -c` 后的命令串按 `; & |` 切段逐段再查（尽力而为；这些 shell 在硬拦表里本来就进不来）。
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

#: 包装器的选项语法：`flags` 不带值的短选项（整词匹配），`values` 带值的短选项（值在下一个词，或贴在后面写 `-n5` 当 `attach` 里有它），
#: `long_flags` / `long_values`（`--x=V` 或 `--x V`），`numeric`：`-10` 这种数字选项，`positional`：选项之后、程序之前固定的位置参数个数，
#: `assign`：之后可有任意个 `NAME=VALUE`；`long_optional`：值可有可无的长选项（GNU `--eof[=END]`），**只有写成 `--x=V` 才带值**，
#: 不带 `=` 时下一个词就是程序（#2496 Codex：`xargs --eof pip install numpy` 曾把 pip 当成 --eof 的值吞掉）。**认不出的选项一律按「分析不了」处理 → 整条拒**（宁可对带冷门选项的包装器多拦一次）。
_WRAP: dict[str, dict] = {
    "env": {
        "flags": {"-i", "-0", "-v", "-"},
        "values": {"-u", "-C", "-S"},
        "attach": {"-u", "-C", "-S"},
        "long_flags": {"--ignore-environment", "--null", "--debug"},
        "long_values": {"--unset", "--chdir", "--split-string"},
        "assign": True,
    },
    "timeout": {
        "flags": {"-v"},
        "values": {"-s", "-k"},
        "attach": {"-s", "-k"},
        "long_flags": {"--preserve-status", "--foreground", "--verbose"},
        "long_values": {"--signal", "--kill-after"},
        "positional": 1,
    },
    "nice": {"values": {"-n"}, "attach": {"-n"}, "long_values": {"--adjustment"}, "numeric": True},
    "nohup": {},
    "time": {
        "flags": {"-p", "-v", "-a", "-l", "-h"},
        "values": {"-f", "-o"},
        "attach": {"-f", "-o"},
        "long_flags": {"--portability", "--verbose", "--append", "--quiet"},
        "long_values": {"--format", "--output"},
    },
    "xargs": {
        # `-i` / `-e` / `-l` 是值可有可无的短选项（GNU `-i[R]` `-e[END]` `-l[N]`）：单写就是无值，值只能贴在后面
        "flags": {"-0", "-r", "-t", "-p", "-x", "-o", "-i", "-e", "-l"},
        "values": {"-I", "-n", "-L", "-P", "-d", "-E", "-s", "-a"},
        "attach": {"-I", "-i", "-n", "-L", "-P", "-d", "-E", "-e", "-l", "-s", "-a"},
        "long_flags": {
            "--null",
            "--no-run-if-empty",
            "--verbose",
            "--interactive",
            "--exit",
            "--open-tty",
        },
        "long_values": {
            "--max-args",
            "--max-procs",
            "--delimiter",
            "--max-chars",
            "--arg-file",
        },
        "long_optional": {"--replace", "--eof", "--max-lines"},
    },
    "arch": {
        "flags": {
            "-x86_64",
            "-x86_64h",
            "-arm64",
            "-arm64e",
            "-i386",
            "-ppc",
            "-ppc64",
            "-32",
            "-64",
        },
        "values": {"-arch", "-e", "-d"},
    },
    "command": {"flags": {"-p", "-v", "-V"}},
    "exec": {"flags": {"-c", "-l"}, "values": {"-a"}},
    "setsid": {
        "flags": {"-c", "-f", "-w"},
        "long_flags": {"--ctty", "--fork", "--wait"},
    },
    "stdbuf": {"values": {"-i", "-o", "-e"}, "attach": {"-i", "-o", "-e"}},
    "unbuffer": {"flags": {"-p"}},
    "ionice": {"values": {"-c", "-n"}, "attach": {"-c", "-n"}, "flags": {"-t"}},
    "chrt": {"flags": {"-f", "-r", "-b", "-i", "-o", "-R"}, "positional": 1},
    "taskset": {"flags": {"-c"}, "positional": 1},
    "caffeinate": {"flags": {"-d", "-i", "-m", "-s", "-u"}, "values": {"-t", "-w"}},
    "xcrun": {
        "flags": {"-v", "--verbose", "--no-cache", "--run", "-r"},
        "values": {"-sdk", "--sdk", "--toolchain", "-toolchain"},
    },
    "chronic": {},
    "start": {"flags": {"/b", "/wait", "/min"}},
    "sudo": {"flags": {"-E", "-H", "-n", "-S", "-k", "-b", "-i", "-s"}, "values": {"-u", "-g"}},
    "doas": {"flags": {"-n", "-s"}, "values": {"-u", "-C"}},
}
_WRAPPERS = frozenset(_WRAP)
_SHELL_PROGRAMS = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh"}
)
_SHELL_COMMAND_FLAGS = frozenset({"-c", "/c", "/k", "-command", "-commandwithargs", "-lc", "-ic"})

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


def _skip_wrapper(cur: list[str]) -> list[str] | None:
    """剥掉一层包装器：回「被包装的程序起的 argv」；包装器后面跟了认不出的选项 → None（分析不了）。"""
    prog = _name(cur[0])
    spec = _WRAP[prog]
    flags, values = spec.get("flags", set()), spec.get("values", set())
    attach, numeric = spec.get("attach", set()), spec.get("numeric", False)
    long_flags, long_values = spec.get("long_flags", set()), spec.get("long_values", set())
    long_optional = spec.get("long_optional", set())
    i = 1
    while i < len(cur):
        tok = cur[i]
        if tok == "--":
            i += 1
            break
        if tok.startswith("--"):
            name, eq, _ = tok.partition("=")
            if name in long_flags and not eq:
                i += 1
            elif name in long_optional:
                i += 1  # 值只能用 `=` 贴着写；没有 `=` 时下一个词就是程序
            elif name in long_values:
                if prog == "env" and name == "--split-string":
                    value = (
                        tok.partition("=")[2] if eq else (cur[i + 1] if i + 1 < len(cur) else "")
                    )
                    return _resplit(cur, i + (1 if eq else 2), value)
                i += 1 if eq else 2
            else:
                return None
            continue
        if tok.startswith("-") and len(tok) > 1 or (tok == "-" and "-" in flags):
            if tok in flags:
                i += 1
            elif tok in values:
                if prog == "env" and tok == "-S":
                    value = cur[i + 1] if i + 1 < len(cur) else ""
                    return _resplit(cur, i + 2, value)
                i += 2
            elif tok[:2] in attach and len(tok) > 2:
                if prog == "env" and tok[:2] == "-S":
                    return _resplit(cur, i + 1, tok[2:])
                i += 1
            elif numeric and re.fullmatch(r"-\d+", tok):
                i += 1
            elif (
                len(tok) > 2
                and not tok.startswith("-x86")
                and all(f"-{c}" in flags for c in tok[1:])
            ):
                i += 1  # `-iv` 这种合写的无值短选项
            else:
                return None
            continue
        break
    if spec.get("assign"):
        while i < len(cur) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", cur[i]):
            i += 1
    i += spec.get("positional", 0)
    return cur[i:]


def _resplit(cur: list[str], rest_from: int, value: str) -> list[str] | None:
    try:
        return ["env", *shlex.split(value), *cur[rest_from:]]
    except ValueError:
        return None


def _strip(argv: list[str]) -> list[str] | None:
    """按各包装器的选项语法剥壳（最多 8 层）；`env -S "pip install x"` 这种带空格的单个 token 也拆开。
    回 None = 包装器后面有认不出的选项或套得太深，分析不了（调用方当作拦）。"""
    cur = list(argv)
    for _ in range(8):
        if not cur:
            return cur
        if " " in cur[0].strip() and len(cur) == 1:
            try:
                cur = shlex.split(cur[0])
            except ValueError:
                return None
            continue
        if _name(cur[0]) not in _WRAPPERS:
            return cur
        nxt = _skip_wrapper(cur)
        if nxt is None:
            return None
        cur = nxt
    return None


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
    return True  # `run`（含 `tool run`）会先建 / 同步项目环境，本身就是安装器：不看后面跟的命令


#: conda / mamba / micromamba 的只读子命令（白名单；认不出的一律拒——`build` / `index` / `pack` / 插件子命令都不在这里）。
#: `clean` 只删缓存、不改任何环境
_CONDA_READONLY = frozenset({"list", "info", "search", "repoquery", "help", "clean"})


def _conda_blocked(args: list[str], depth: int) -> bool:
    if _only_help(args):
        return False
    if args and args[0] in ("-c", "--command"):
        # 裸 `conda -c CODE`（TVD-V7R4）：`run_command` 把裸 conda 解析到环境所属安装的可执行文件再执行一段代码，
        # 既不装包也不建环境（#2496 合并组 Windows 真红）。代码本身照 `python -c` 的规则查
        return _code_blocked(" ".join(args[1:]))
    sub, i = _first_sub(args)
    if sub is None:
        return False
    rest = args[i + 1 :]
    if sub in _CONDA_READONLY:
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
    if sub in ("run", "shell"):
        return True  # 这些跑器会先建 / 同步环境再执行：本身就是安装器，不看后面跟的命令
    readonly = {
        "poetry": {"show", "about", "check"},
        "pdm": {"list", "info", "show", "search"},
        "pipenv": {"graph", "check"},
        "hatch": set(),
        "rye": {"show", "list"},
        "pyenv": {"versions", "version", "which", "whence", "prefix", "root", "commands", "help"},
        "pipx": {"list", "environment"},
        "pixi": {"info", "list", "tree", "search"},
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
            # `-c` 之后的**所有**词一起查：Windows 的拆词不认单引号，`python -c 'import pip; …'` 会拆成好几个词，
            # 只看下一个词就漏了（#2496 Windows Lab）
            return _code_blocked(" ".join(args[i + 1 :]))
        if tok.startswith("-c") and len(tok) > 2:
            return _code_blocked(" ".join([tok[2:], *args[i + 1 :]]))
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
    if prog in ("poetry", "pdm", "pipenv", "hatch", "rye", "pyenv", "pipx", "pixi"):
        if prog == "pipx" and args[:1] == ["run"]:
            return True
        return _simple_tool_blocked(prog, args, depth)
    return False


def _blocked(argv: list[str], depth: int = 0) -> bool:
    if depth > 6:
        return True  # 嵌太深的跑器套跑器：当成绕行
    cur = _strip(argv)
    if cur is None:
        return True
    if not cur:
        return False
    prog, args = _name(cur[0]), cur[1:]
    if prog in _SHELL_PROGRAMS:
        return _shell_inner_blocked(args, depth)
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


def _shell_inner_blocked(args: list[str], depth: int) -> bool:
    """`cmd /c "pip install x"` / `powershell -Command …` / `sh -c …`：取命令串，按 `; & |` 切段后逐段再查（尽力而为；这些 shell 在硬拦表里本来就进不来）。"""
    for i, tok in enumerate(args):
        if tok.lower() in _SHELL_COMMAND_FLAGS:
            text = " ".join(args[i + 1 :])
            break
    else:
        return False
    for seg in re.split(r"[;&|\n]+", text):
        try:
            parts = shlex.split(seg, posix=False)
        except ValueError:
            return True
        parts = [t.strip("\"'") for t in parts]
        if parts and _blocked(parts, depth + 1):
            return True
    return False


def install_block_reason(argv: list[str]) -> str | None:
    """这条 argv 是不是装包 / 建环境 / 改 wheel 的形状：是 → 回给模型看的话（不含命令内容），否则 None。"""
    return MESSAGE if _blocked(list(argv)) else None
