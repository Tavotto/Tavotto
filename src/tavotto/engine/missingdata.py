"""任何语言的脚本找不到数据时：认出缺的是哪一个，再把用户指认的那份放进这次运行的项目副本。

不解析报错的句子，也不包装任何语言的读文件函数，所以新语言接入时这里一行都不用改：

* **认**（`find`）：报错里引号括着的路径，磁盘上没有，并且脚本源码的字符串常量里写着它的文件名——三样都对上才算。
  报错的语言（R 会译成中文）、读取函数是哪个，都不参与判断。对不上回 None，调用方照旧显示原报错。
* **放**（`place`）：按改指表（ADR 0106）把文件复制到副本里脚本要找的位置。脚本用什么方式读、先不先检查存在，
  看到的都是一份真实文件。只碰副本：不改脚本、不往用户的项目里写、不覆盖副本里已有的文件。

纯标准库（Flask 父进程的 import 链）。
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from . import figcapture, projectreplica

#: 报错只看这么长；路径总在开头几行
MAX_REPORT = 20_000
#: 成对的引号：各语言与各语种的报错用的不一样
_QUOTED = re.compile(r"'([^'\n]+)'|\"([^\"\n]+)\"|‘([^’\n]+)’|“([^”\n]+)”|`([^`\n]+)`|«([^»\n]+)»")
#: 源码里的字符串常量。只用来佐证，多认出几个不碍事
_LITERAL = re.compile(r"\"((?:\\.|[^\"\\\n])*)\"|'((?:\\.|[^'\\\n])*)'")


@dataclass(frozen=True)
class Missing:
    """`requested` 是脚本要的那一串（相对的从运行目录算起）。"""

    requested: str
    absolute: bool

    def payload(self) -> dict:
        """与 worker 报的 `missing_input` 同一个形状：`inputremap.payload_for` 直接收。"""
        return {"requested": self.requested, "absolute": self.absolute}


def _tail(text: str) -> str:
    return re.split(r"[\\/]+", text.rstrip("\\/"))[-1]


def _written_names(source: str) -> set[str]:
    names = set()
    for match in _LITERAL.finditer(source):
        name = _tail(match[1] if match[1] is not None else match[2])
        if name not in ("", ".", ".."):
            names.add(name)
    return names


def _exists(name: str, cwd: str) -> bool:
    try:
        return os.path.lexists(os.path.join(cwd, name))
    except (OSError, ValueError):
        return True  # 看不清就当在：不拿猜的去问用户


def find(source: str, report: str, cwd: str | os.PathLike) -> Missing | None:
    """这次失败缺的是哪个文件；三样证据没对齐就回 None。"""
    written = _written_names(source)
    for match in _QUOTED.finditer(report[:MAX_REPORT]):
        name = next(group for group in match.groups() if group is not None)
        parsed = figcapture.remap_parts(name)
        if parsed is None or not parsed[1] or _tail(name) not in written:
            continue
        # 光秃秃的一个词（对象名、列名）也会被引号括着：没有扩展名也没有分隔符的不算路径
        if len(parsed[1]) == 1 and not os.path.splitext(name)[1]:
            continue
        if not _exists(name, os.fspath(cwd)):
            return Missing(requested=name, absolute=parsed[0])
    return None


def place(
    root: str | os.PathLike, cwd: str | os.PathLike, requested: str, rules: list[dict]
) -> Path | None:
    """把用户指认的 `requested` 复制进副本 `root`，回放好的位置；放不了回 None。

    放不了的：没有规则管它、写死的绝对路径、位置在副本之外、目标已经有东西、指认的不是普通文件。
    复制而不是做链接：脚本若改写它，改的也只是副本里这一份。
    """
    parsed = figcapture.remap_parts(requested)
    source = figcapture.remap_target(rules, requested)
    if parsed is None or parsed[0] or source is None or not os.path.isfile(source):
        return None
    top = os.path.realpath(root)
    target = os.path.normpath(os.path.join(os.path.realpath(cwd), *parsed[1]))
    # 先解开链接再比：副本里若有指向外面的文件夹，不能顺着它写出去
    folder = os.path.realpath(os.path.dirname(target))
    if os.path.commonpath([top, folder]) != top or os.path.lexists(target):
        return None
    os.makedirs(folder, exist_ok=True)
    projectreplica.copy_users_file(source, target)
    os.chmod(target, os.stat(target).st_mode | stat.S_IWUSR)  # 只读的原件拷来，脚本仍能改自己这份
    return Path(target)
