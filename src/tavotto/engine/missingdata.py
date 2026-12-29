"""任何语言的脚本找不到数据时：认出缺的是哪一个，再把用户指认的那份放进这次运行的项目副本（ADR 0259）。

不包装任何语言的读文件函数，也不解析报错的句子。新语言只在 `sourcelang` 登记后缀与注释符，这里一行都不用改：

* **认**（`find`）：报错里引号括着的路径，磁盘上没有，脚本源码里又写着它（整串，或拼接出它的几段）——三样都对上才算。
  报错的语种、读取函数是哪个都不参与判断。对不上、或看着是要写出的文件，回 None，调用方照旧显示原报错。
* **放**（`stage`）：开跑之前，按改指表（ADR 0106）把脚本要的、项目里没有的文件复制到副本里它要找的位置。
  脚本用什么方式读、先不先检查存在，看到的都是一份真实文件。不改脚本、不往用户的项目里写、不覆盖已有的文件。

纯标准库（Flask 父进程的 import 链）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import figcapture, projectreplica, sourcelang

#: 报错只看这么长；路径总在开头几行
MAX_REPORT = 20_000
#: 一次运行至多放这么多份
MAX_STAGED = 64
#: 成对的引号：各语言与各语种的报错用的不一样
_QUOTED = re.compile(r"'([^'\n]+)'|\"([^\"\n]+)\"|‘([^’\n]+)’|“([^”\n]+)”|`([^`\n]+)`|«([^»\n]+)»")
_LITERAL = re.compile(r"\"((?:\\.|[^\"\\\n])*)\"|'((?:\\.|[^'\\\n])*)'")
#: 写出 / 建目录的调用，各语言的叫法大同小异。认错的代价只是不弹窗、照旧显示原报错
_WRITER = re.compile(
    r"write|save|export|sink|print|mkdir|dir\.create|dump"
    r"|(?:^|[.:_])(?:to_\w+|pdf|svg|png|jpe?g|tiff?|bmp|cairo_\w+|postscript)$",
    re.IGNORECASE,
)
#: 只用来认不带文件夹的文件名；带文件夹的不看扩展名
DATA_SUFFIXES = tuple(
    ".csv .tsv .tab .txt .dat .asc .prn .xls .xlsx .xlsm .ods .mat .rds .rda .rdata .fst .qs .feather .parquet .arrow"
    " .json .jsonl .xml .yaml .yml .h5 .hdf5 .h5ad .loom .nc .cdf .sav .dta .sas7bdat .por .db .sqlite .fits"
    " .npy .npz .pkl .gz .bz2 .xz .zip .png .jpg .jpeg .tif .tiff .bmp .svg .shp .geojson .gpkg .tif .asc .nii .dcm"
    " .fa .fasta .fastq .bed .gff .gtf .vcf .bam .nwk .tre .mtx .gmt .cel .fcs .pdb .cif .xyz .edf .abf .r .m .py".split()
)
_CALLEE = re.compile(r"([A-Za-z_.][\w.:]*)\s*$")
_ASSIGNED = re.compile(r"([A-Za-z_.][\w.]*)\s*(?:<<?-|=)\s*$")
_FORMAT = re.compile(r"%[-+ 0#]*\d*(?:\.\d+)?[a-zA-Z]|\{[^{}]*\}")


@dataclass(frozen=True)
class Missing:
    """`requested` 是脚本要的那一串（相对的从运行目录算起）。"""

    requested: str
    absolute: bool

    def payload(self) -> dict:
        """与 worker 报的 `missing_input` 同一个形状：`inputremap.payload_for` 直接收。"""
        return {"requested": self.requested, "absolute": self.absolute}


@dataclass(frozen=True)
class _Text:
    """源码里的一处字符串常量。`written` = 它只交给了写出的调用。"""

    value: str
    written: bool


def _code(source: str, language: str) -> str:
    """去掉整行注释：注释里提到的文件不是脚本要的。"""
    mark = sourcelang.LINE_COMMENT[language]
    return "\n".join("" if ln.lstrip().startswith(mark) else ln for ln in source.splitlines())


def _callee(code: str, at: int) -> str | None:
    """`at` 处最里层还没合上的括号是谁的调用；不在调用里回 None。拼路径的那层（`file.path(`）跳过，看外面是谁。"""
    depth = 0
    for i in range(at - 1, max(-1, at - 2000), -1):
        if code[i] == ")":
            depth += 1
        elif code[i] == "(":
            if depth:
                depth -= 1
                continue
            name = _CALLEE.search(code, max(0, i - 80), i)
            if name and not re.search(r"path|paste|join|fullfile|sprintf|here$", name[1], re.I):
                return name[1]
    return None


def _texts(source: str, language: str) -> list[_Text]:
    code = _code(source, language)
    found = []
    for match in _LITERAL.finditer(code):
        value = match[1] if match[1] is not None else match[2]
        users = [_callee(code, match.start())]
        if users == [None]:
            line = code.rfind("\n", 0, match.start()) + 1
            name = _ASSIGNED.search(code, line, match.start())
            if name:
                # 先存进变量再用：看这个变量后来交给了谁
                word = re.compile(rf"(?<![\w.]){re.escape(name[1])}(?![\w.])")
                users = [_callee(code, m.start()) for m in word.finditer(code, match.end())]
        users = [u for u in users if u is not None]
        found.append(_Text(value, bool(users) and all(_WRITER.search(u) for u in users)))
    return found


def _parts(name: str) -> tuple[str, ...] | None:
    parsed = figcapture.remap_parts(name)
    return parsed[1] if parsed is not None else None


def _backed(name: str, texts: list[_Text]) -> bool:
    """源码里写着 `name`（整串，或它末尾的一截），或写着拼出它文件名的几段；只用来写出的不算。"""
    wanted = _parts(name)
    whole = [
        t
        for t in texts
        if (parts := _parts(t.value)) and wanted[-len(parts) :] == parts and len(parts) > 0
    ]
    if whole:
        return not all(t.written for t in whole)
    last = wanted[-1]
    heads, tails = [], []
    for text in texts:
        if text.written:
            continue
        piece = re.split(r"[\\/]", text.value)[-1]
        cut = _FORMAT.split(piece)
        if len(cut) > 1 and any(cut):
            # `sprintf("sample_%02d.csv", i)`
            if re.fullmatch(".+".join(re.escape(c) for c in cut), last):
                return True
        elif "." in piece and last.endswith(piece):
            tails.append(piece)
        elif len(piece) >= 2 and last.startswith(piece):
            heads.append(piece)
    # `paste0("sample_", id, ".csv")`
    return any(len(h) + len(t) <= len(last) for h in heads for t in tails)


def _absent(path: str) -> bool:
    """确实没有。没权限看、上级是个文件、名字不合法都不算：不拿猜的去问用户。"""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    return False


def _relative(name: str) -> bool:
    """能放进副本的写法：相对路径，在这个系统上就是这么分段的。"""
    parsed = figcapture.remap_parts(name)
    if parsed is None or parsed[0] or not parsed[1]:
        return False
    return not re.match(r"[A-Za-z]:", name) and (os.name == "nt" or "\\" not in name)


def _path_shaped(name: str) -> bool:
    """光秃秃的一个词（`rate.mean` 这样的对象名、列名）也会被引号括着：没有分隔符时只认常见的数据扩展名。"""
    return bool(re.search(r"[\\/]", name)) or name.lower().endswith(DATA_SUFFIXES)


def find(source: str, report: str, cwd: str | os.PathLike, language: str) -> Missing | None:
    """这次失败缺的是哪个文件；证据没对齐就回 None。`report` 里越靠前的越可信：错误本身放在各条警告前面。"""
    texts = _texts(source, language)
    cwd = os.fspath(cwd)
    for match in _QUOTED.finditer(report[:MAX_REPORT]):
        name = next(group for group in match.groups() if group is not None)
        parsed = figcapture.remap_parts(name)
        if parsed is None or not parsed[1] or not _path_shaped(name):
            continue
        if parsed[0]:
            # 有的读取函数先换成绝对路径再报：在运行目录里的换回相对的写法
            with_cwd = _parts(cwd) or ()
            if with_cwd and parsed[1][: len(with_cwd)] == with_cwd:
                name = "/".join(parsed[1][len(with_cwd) :])
                parsed = figcapture.remap_parts(name)
                if parsed is None or not parsed[1]:
                    continue
        if _backed(name, texts) and _absent(os.path.join(cwd, name)):
            return Missing(requested=name, absolute=parsed[0])
    return None


def stage(
    replica: projectreplica.Replica,
    cwd: str | os.PathLike,
    source: str,
    language: str,
    rules: list[dict],
    known: Iterable[str] = (),
) -> list[str]:
    """开跑之前把接得上的数据都放进副本，回放好的那几串。`cwd` 是副本里的运行目录。

    `known` 是以前失败时认出来的：路径是拼出来的脚本，源码里没有整串可查。放不了的不出声，脚本照常自己报错。"""
    if not rules:
        return []
    texts = [t.value for t in _texts(source, language) if not t.written]
    top, base = os.path.realpath(replica.root), os.path.realpath(cwd)
    placed: list[str] = []
    for name in dict.fromkeys([*known, *texts]):
        if len(placed) >= MAX_STAGED:
            break
        if not _relative(name):
            continue
        target = figcapture.remap_target(rules, name)
        if target is None or not os.path.isfile(target):
            continue
        rel = os.path.relpath(Path(base, *_parts(name)), top)
        if replica.provide(target, rel) is not None:
            placed.append(name)
    return placed
