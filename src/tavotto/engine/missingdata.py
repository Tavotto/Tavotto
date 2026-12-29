"""任何语言的脚本找不到数据时：认出缺的是哪一个，再把用户指认的那份放进这次运行的项目副本（ADR 0259）。

不包装任何语言的读文件函数，也不解析报错的句子。新语言只在 `sourcelang` 登记后缀与注释符，这里一行都不用改：

* **认**（`find`）：报错里引号括着的路径，磁盘上没有，脚本源码里又写着它（整串，或拼接出它的几段）——三样都对上才算。
  报错的语种、读取函数是哪个都不参与判断。对不上、或看着是要写出的文件，回 None，调用方照旧显示原报错。
* **放**（`needed` 定清单，`put` 放进副本）：开跑之前，按改指表（ADR 0106）把脚本要的、项目里没有的文件复制到副本里它要找的位置。
  脚本用什么方式读、先不先检查存在，看到的都是一份真实文件。不改脚本、不往用户的项目里写、不覆盖已有的文件。

纯标准库（Flask 父进程的 import 链）。
"""

from __future__ import annotations

import itertools
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import execspec, figcapture, inputremap, longpath, projectreplica, sourcelang

#: 报错只看这么长；路径总在开头几行
MAX_REPORT = 20_000
#: 一次运行至多放这么多份、一个文件夹里至多看这么多个。超出就一份都不放：少放几份脚本照样能跑完，图却是错的
MAX_PROVIDED = 5000
MAX_LISTED = 100_000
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
_PATH_CALL = re.compile(
    r"(?<![\w.])(?:[\w.]+::?)?(?:file\.path|fullfile|(?:os\.)?path\.join)\(([^()]*)\)"
)
_PATH_PIECE = re.compile(r"\s*(?:\"([^\"\\\n]*)\"|'([^'\\\n]*)'|([A-Za-z_.][\w.]*))\s*(?:,|$)")
_CALLEE = re.compile(r"([A-Za-z_.][\w.:]*)\s*$")
_ASSIGNED = re.compile(r"[ \t]*([A-Za-z_.][\w.]*)\s*(?:<<?-|=(?!=))")
#: 读写两用的打开函数，看后面跟的模式
_OPENER = re.compile(r"(?:^|[.:])(?:f?open|file|gzfile|bzfile|xzfile)$", re.IGNORECASE)
_WRITE_MODE = re.compile(r"""[^()\n]*["'][wa][bt+]*["']""")
#: 脚本自己换目录：之后的相对路径从哪儿算起，开跑前说不准
_CHDIR = re.compile(r"\b(?:setwd|chdir|cd)\b")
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
    #: 在（`_code` 整理过的）源码里的位置
    at: int


def _code(source: str, language: str) -> str:
    """去掉整行注释（注释里提到的文件不是脚本要的），再把拼路径的调用里都写明了的换成拼好的那一串。

    不拼的话，`file.path("other", "b.csv")` 里的 `b.csv` 会被当成别的文件夹里也要的文件。"""
    mark = sourcelang.LINE_COMMENT[language]
    code = "\n".join("" if ln.lstrip().startswith(mark) else ln for ln in source.splitlines())
    for _ in range(4):  # 一层套一层的，至多拼这么深
        names = _constants(code)
        code, before = _PATH_CALL.sub(lambda m: _joined(m, names), code), code
        if code == before:
            break
    return code


def _constants(code: str) -> dict[str, str]:
    """只赋过一次值、值就是一个字符串的变量。"""
    values: dict[str, set[str | None]] = {}
    for line in code.splitlines():
        name = _ASSIGNED.match(line)
        if name:
            whole = re.fullmatch(r"\s*(?:\"([^\"\\]*)\"|'([^'\\]*)')\s*;?\s*", line[name.end() :])
            value = None if whole is None else whole[1] if whole[1] is not None else whole[2]
            values.setdefault(name[1], set()).add(value)
    return {k: next(iter(v)) for k, v in values.items() if len(v) == 1 and None not in v}


def _joined(call: re.Match, names: dict[str, str]) -> str:
    pieces, at, args = [], 0, call[1]
    while at < len(args):
        piece = _PATH_PIECE.match(args, at)
        value = piece and next(
            (g for g in piece.groups()[:2] if g is not None), names.get(piece[3])
        )
        if not value or '"' in value:
            return call[0]
        pieces.append(value)
        at = piece.end()
    return '"' + "/".join(pieces) + '"' if pieces else call[0]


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
        if users[0] and _OPENER.search(users[0]) and _WRITE_MODE.match(code, match.end()):
            users = ["write"]
        if users == [None]:
            line = code.rfind("\n", 0, match.start()) + 1
            name = _ASSIGNED.match(code, line, match.start())
            if name:
                # 先存进变量再用：看这个变量后来交给了谁
                word = re.compile(rf"(?<![\w.]){re.escape(name[1])}(?![\w.])")
                users = [_callee(code, m.start()) for m in word.finditer(code, match.end())]
        users = [u for u in users if u is not None]
        written = bool(users) and all(_WRITER.search(u) for u in users)
        found.append(_Text(value, written, match.start()))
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
        # Windows 上「上级是个文件」也报这个错
        above = os.path.dirname(path)
        while not os.path.lexists(above) and above != os.path.dirname(above):
            above = os.path.dirname(above)
        return os.path.isdir(above)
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


@dataclass(frozen=True)
class Provided:
    """一份要放进运行目录的数据。日常运行和写回重放各有自己的副本，按同一份清单各放一次。"""

    #: 脚本要的那串，从它的运行目录算起
    requested: str
    #: 放到哪儿，从项目根算起
    rel: str
    #: 改指表给出的位置；它可能是链接，`source` 是定清单那一刻链接指向的文件
    chosen: str
    source: str
    #: 那一刻 `source` 的 `(大小, 修改时间, 编号)`
    seen: tuple[int, int, int]


def _seen(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def _intact(item: Provided) -> bool:
    return os.path.realpath(item.chosen) == item.source and _seen(item.source) == item.seen


def still_bound(project: str | os.PathLike, provided: Iterable[Provided]) -> bool:
    """用这批数据画出的图还作不作数：改指表没改到它们，文件也还是那一份。"""
    provided = tuple(provided)
    rules = inputremap.rules_for(project) if provided else []
    return all(
        figcapture.remap_target(rules, p.requested) == p.chosen and _intact(p) for p in provided
    )


def _join(folder: str, name: str) -> str | None:
    """`name` 从 `folder`（项目里的一处）算起，换成从项目根算的一条干净路径；走出项目了回 None。"""
    parts = _parts(name)
    rel = os.path.normpath(os.path.join(folder, *parts)) if parts else os.curdir
    outside = os.path.isabs(rel) or rel.split(os.sep)[0] == os.pardir
    return None if outside or rel == os.curdir else rel.replace(os.sep, "/")


def _may_leave(source: str, language: str, home: str) -> bool:
    """脚本会不会走到项目的上一级：那里的文件不在副本里，`file.exists` 之类会悄悄跳过它们。

    `up <- ".."` 之类拼起来才知道走多高，所以按最高的算；说不准的当作会。"""
    room = 0 if home == os.curdir else len(home.split(os.sep))
    alone = most = 0
    for match in _LITERAL.finditer(_code(source, language)):
        parts = _parts(match[1] if match[1] is not None else match[2]) or ()
        if parts and set(parts) == {".."}:
            alone += len(parts)  # 光是往上走的几段会再和别的拼起来：全加上
        else:
            most = max(most, parts.count(".."))
    nested = r"\b(?:dirname|fileparts)\s*\(\s*(?:dirname|fileparts|getwd|pwd)\b"
    return alone + most + len(re.findall(nested, source)) > room


def _together(name: str, target: str, texts: list[_Text]) -> Iterable[str]:
    """和 `name` 同一个文件夹、脚本也会去读的：一次放齐，不必缺一个跑一次。

    文件名写在别处再拼上文件夹的（`file.path("data", n)`），或文件名本身是拼出来的（`paste0("s_", i, ".csv")`）。"""
    parts = _parts(name)
    folder, ext = os.path.dirname(target), os.path.splitext(name)[1]
    with os.scandir(folder) as entries:
        names = sorted(e.name for e in itertools.islice(entries, MAX_LISTED + 1))
    if len(names) > MAX_LISTED:
        raise OverflowError("too many files next to the chosen one")
    for other in names:
        sibling = "/".join([*parts[:-1], other])
        if not ext or not other.endswith(ext) or _parts(other) != (other,):
            continue  # 名字别的系统上不合法的也不要：`~$input.xlsx` 是 Excel 的锁文件
        if _backed(sibling, texts):
            yield sibling


def needed(
    project: str | os.PathLike,
    cwd: str | os.PathLike,
    source: str,
    language: str,
    rules: list[dict],
    misses: Iterable[str] = (),
) -> tuple[Provided, ...]:
    """开跑之前：脚本要的、项目里没有的、改指表又接得上的，都是哪些。说不全就一个都不给，抛 `OverflowError`。

    `misses` 是以前失败时认出来的：路径是拼出来的、或脚本自己换过目录之后才要的，源码里查不到。"""
    if not rules:
        return ()
    texts, misses = _texts(source, language), list(misses)
    top = os.path.realpath(project)
    home = os.path.relpath(os.path.realpath(cwd), top)
    if _may_leave(source, language, home):
        return ()
    found: dict[str, Provided] = {}
    moved = _CHDIR.search(_code(source, language))
    from_home = [
        t.value for t in texts if not t.written and (moved is None or t.at < moved.start())
    ]
    queue = list(dict.fromkeys([*misses, *from_home]))
    for name in queue:  # 边走边添同一个文件夹里的
        rel = _join(home, name) if _relative(name) else None
        target = figcapture.remap_target(rules, name) if rel else None
        if target is None or rel in found or not _absent(os.path.join(top, rel)):
            continue
        real = os.path.realpath(target)
        seen = _seen(real)
        if seen is None:
            continue
        if len(found) >= MAX_PROVIDED:
            raise OverflowError("too many files to provide")
        found[rel] = Provided(name, rel, target, real, seen)
        if name in misses:
            # 换过目录之后写着的同一串，说的是另一个文件夹
            elsewhere = {t.value for t in texts} - set(from_home)
            queue.extend(n for n in _together(name, target, texts) if n not in elsewhere)
    return tuple(found.values())


def put(replica: projectreplica.Replica, provided: Iterable[Provided]) -> None:
    """都放进这次运行的副本；有一份放不成就抛 `ReplicaUnavailable`，这份副本不能用。"""
    try:
        for item in provided:
            replica.provide(item.source, item.rel)
            if not _intact(item):
                raise projectreplica.ReplicaUnavailable(projectreplica.REASON_CHANGED)
    except (OSError, ValueError) as exc:
        raise projectreplica.ReplicaUnavailable(projectreplica.REASON_FAILED) from exc


def put_for_replay(
    project: str | os.PathLike, workspace: str | os.PathLike, provided: Iterable[Provided]
) -> bool:
    """写回重放的独立工作区里照样放一份。数据和运行时用的不是同一份了（或放不了）就回 False：不能拿别的数据去验。"""
    provided = tuple(provided)
    top = os.path.realpath(workspace)
    if not still_bound(project, provided):
        return False
    for item in provided:
        target = os.path.join(top, item.rel)
        folder = os.path.realpath(os.path.dirname(target))
        try:
            if os.path.commonpath([top, folder]) != top or os.path.lexists(longpath.long(target)):
                return False
            os.makedirs(longpath.long(folder), exist_ok=True)
            projectreplica.copy_users_file(longpath.long(item.source), longpath.long(target))
            os.chmod(longpath.long(target), 0o600)
        except (OSError, ValueError):
            return False
        if not _intact(item):
            return False
    return True


def offer(
    spec: execspec.ExecutionSpec, report: str, cwd: str, provided: tuple[Provided, ...]
) -> dict | None:
    """这次失败该不该请用户指认数据：弹窗载荷（形状同 `inputremap.payload_for`），不该就回 None。

    `linked` 为真 = 已有的规则接得上，只是这一处开跑前还不知道：界面不必再问，直接重跑一次。
    接得上、也早就知道、还是没读到的，不再问也不再跑：照旧显示原报错。"""
    project, script = spec.project_root, spec.target
    language = sourcelang.by_suffix(script)
    if language is None:
        return None
    source = Path(project, script).read_text(encoding="utf-8", errors="replace")
    missing = find(source, report, cwd, language)
    if missing is None or not _relative(missing.requested):
        return None
    # 脚本自己换过目录的，从开跑的目录说起：两个文件夹里的同名文件不能算成同一个
    top, home = os.path.realpath(project), os.path.realpath(spec.cwd)
    requested = missing.requested
    if os.path.realpath(cwd) != home:
        there = os.path.relpath(os.path.realpath(cwd), home)
        requested = os.path.normpath(os.path.join(there, *_parts(requested))).replace(os.sep, "/")
    rel = _join(os.path.relpath(home, top), requested) if requested else None
    if rel is None or _may_leave(source, language, os.path.relpath(home, top)):
        return None  # 放不进副本的不问：问了也接不上
    if rel in {p.rel for p in provided}:
        return None  # 放进去了，读到了，但内容不对：不是找不到
    target = figcapture.remap_target(inputremap.rules_for(project), requested)
    linked = target is not None and os.path.isfile(target)
    fresh = inputremap.note_miss(project, script, requested)
    if linked and not fresh:
        return None
    return {
        "script": script,
        "requested": requested,
        "absolute": False,
        "via": inputremap.VIA_OPEN,
        "probe_kind": inputremap.PROBE_FILE,
        "others": [],
        "linked": linked,
    }
