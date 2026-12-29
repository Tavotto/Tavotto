"""「用 R 运行」失败的原因 → 发送包 `detail-runs.json` 的 `r_failures`（#3753，维护者 2026-12-29 定：只进发送包）。

R 会话的报错只经 SSE 到界面，不写日志；没有这一段，反馈包里只剩「启动请求回了 202」。这里从会话注册表（内存）取最近几次
失败的事实。**导出包不调本模块。** 报错原文可能带路径：整条路径换成 `<path 短标识.扩展名>`（与 AI 修复审计同一写法），
看得出是哪一类文件、是不是同一个，看不到目录、用户名与文件名；其余脱敏仍由 `diagdetail.Scrubber` 做。
认的是「哪些可以留」（`strip_paths`）：引号里只留对象名、函数名一类，其余一律换；语法与解析错误后面引的原文行整段丢掉。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable
from datetime import datetime, timezone

from . import nativesession

MAX_FAILURES = 10
MESSAGE_CHARS = 1000

#: 认得的文件类型；代号里只留这些扩展名（不认得的「扩展名」可能就是名字的一部分）
_KNOWN_EXTS = (
    "csv|tsv|txt|dat|xls[xmb]?|ods|docx?|pptx?|html?|rds|rda|rdata|rproj|sav|dta|sas7bdat|json|xml|ya?ml|parquet|feather|h5|hdf5|nc|mat|sqlite|db"
    "|zip|gz|bz2|xz|tar|tgz|7z|rar|pdf|png|jpe?g|gif|bmp|tiff?|svg|eps|r|rmd|qmd|py|shp|gpkg|fasta|vcf|bed"
)
_EXT = re.compile(rf"\.(?:{_KNOWN_EXTS})$", re.I)
#: 一段里面的已知扩展名（后面不再接字母数字；紧跟中文也算）
_EXT_IN = re.compile(rf"\.(?:{_KNOWN_EXTS})(?![A-Za-z0-9])", re.I)
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]{0,31}://")
#: R 给名字加引号（按语言用直引号或弯引号）。紧跟在字母数字后面的是名字里的一个字符，不当开头
_OPENER = re.compile(r"(?<![A-Za-z0-9])['\"‘“]")
_CLOSERS = {"'": "'", '"': '"', "‘": "’", "“": "”"}
#: 路径后面可能跟着的固定说法。只认写在这里的整句：标点本身不能说明名字到此为止
#: （`x.csv.张三`、`x.csv;patient=…` 都还是名字），别的词也可能是名字的后半截
_REASON = (
    r"No such file(?: or directory)?|Permission denied|Access is denied|Operation not permitted|denied|failed"
    r"|Is a directory|Not a directory|Invalid argument|Too many open files|unknown input format"
    r"|cannot change working directory|does not exist|doesn't exist|not found|is not a directory"
    r"|没有那个文件或目录|权限不够|拒绝访问|失败|不存在|不能改变工作目录|不明输入格式"
)
#: 名字之后直到行尾只剩标点和一句固定说法，才信它在这里结束；否则换到行尾
_SAFE_TAIL = re.compile(
    rf"[^\w/\\]*(?:(?:{_REASON})[^\w/\\]*)?$"
    r"|:\d+:\d+: unexpected (?:symbol|input|end of input|assignment|(?:string|numeric) constant|'[^\w\s]{1,3}')$",
    re.I,
)
#: 没加引号的绝对路径或网址从哪里开始（网址里也可能有空格、括号，与路径同样处理）。
#: 斜杠只在行首、空白、左括号、等号之后才算根目录：跟在别的字符后面的，前面那截也是名字
_ABSOLUTE = re.compile(
    r"(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]{0,31}://"
    r"|(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\|//|~[\\/])|(?:^|(?<=[\s(=]))/(?=[^\s/])"
)
#: 按词看有没有相对路径、光秃秃的文件名。逐词扫，长行也是线性的
_WORD = re.compile(r"[^\s'\"<>()=,;\x00]+")
#: 带着扩展名的函数名（`read.csv(`、`utils::write.csv(`）；别的名字后面有左括号也还是文件名
_READER = re.compile(r"(?:\w{1,30}::)?(?:read|write)\.\w{1,12}")
#: 行尾的系统错误说明：认不出名字在哪结束时换到它前面为止
_OS_ERROR = re.compile(rf"\s*[:：]\s*(?:{_REASON})[^\w/\\]*$", re.I)
#: 行尾单独引起来的系统错误说明（固定文字，不是名字）：先摘下来，免得被前面的引号一起换掉
_QUOTED_REASON = re.compile(
    rf"[,，]\s*(?:(?:probable reason|可能是因为|可能的原因是|原因是?)\s*)?['‘“](?:{_REASON})['’”]\s*$",
    re.I,
)
#: 带斜杠但不是路径的 R 固定说法
_NOT_PATHS = re.compile(
    r"(?<![A-Za-z0-9_/\\.\-])TRUE ?/ ?FALSE(?![A-Za-z0-9_/\\.\-])|(?<![\w/\\.\-])(?:n/a|and/or)(?![\w/\\.\-])",
    re.I,
)
#: 这一行在说打开 / 找文件：引号里的名字没有扩展名也当文件名（R 的报错跟着系统语言走）
_FILE_WORDS = re.compile(
    r"\bfile|\bopen|director|\bpath|folder|\bhost|打开|打不开|文件|檔案|目录|路径|datei|verzeichnis|ordner|fichier"
    r"|répertoire|dossier|archivo|carpeta|arquivo|ficheiro|diretório|cartella|файл|каталог|ファイル|フォルダ|ディレクトリ"
    r"|파일|디렉|폴더|\bplik|katalog|dosya|dizin",
    re.I,
)
#: 这些说法后面直到行尾就是名字，哪怕只是几个普通的词
_NAME_FOLLOWS = re.compile(
    r"(?:\b(?:file|path|folder|directory|host|hostname)\s*[:：]|(?:文件|目录|路径)\s*[:：]"
    r"|\b(?:save|saved|write|written|connect) to\b)\s*(?=\S)",
    re.I,
)
#: 名字中间的撇号（`don't` 一类缩写除外）
_INNER_QUOTE = re.compile(r"\w['’](?!t\b)\w")
#: 语法、解析出错时，后面几行引的是脚本或数据的原文
_QUOTES_DATA = re.compile(
    r"(?:lexical|parse|parsing|syntax) (?:error|failure|issue|problem)|(?:^|:)\d+:\d+:\s|unexpected (?:symbol|end|input|string|numeric)",
    re.I,
)
#: ggplot2 会把数据值不加引号地写在这些说法后面
_BARE_VALUE = re.compile(r"(unknown colou?r name:|example values?:|fontface)\s+\S.*$", re.I | re.S)
#: 扩展名后面的行列号；其余的话认不出来时，位置仍然留下
_POSITION = re.compile(r":\d+:\d+:")
#: `<<…>>`：data.table 引的数据行
_EXCERPT = re.compile(r"<<(.*?)(?:>>|$)")
#: 引号里可以留的名字：对象、函数、包的写法，没有空格与其他符号
_NAME = re.compile(r"[\w.:$@]{1,60}")
#: R 自己的类型说法
_TYPE_WORDS = re.compile(
    r"an? (?:real|integer|logical|complex|string|character)|closure|builtin|special|environment|S4|language"
)
#: 这样结尾的行后面另起一句，不是折行
_NEW_SENTENCE = re.compile(
    r"\s[:：]$|(?:messages?|Backtrace|警告信息|此外)\s*[:：]$|^Caused by .*:$", re.I
)
#: 引号前是这些词 = 对象、函数、包、列的名字，R 里常带点（`my.data`），照原样留
_OBJECT_WORDS = re.compile(
    r"(?:object|function|fonction|funktion|función|função|関数|함수|class|method for|package|namespace|argument|column|variable|对象|函数|程辑包|程序包|参数|变量|叫|物件|函式|套件|obiektu|funkcji|objekt|objet|objeto|oggetto|obiekt|объект|オブジェクト|객체|paket|paquet|paquete|pacote|pakiet|пакет|パッケージ|패키지)(?:\s+(?:called|named|namens|nommé|llamado|chamado|chiamato))?\s*[:：]?\s*$",
    re.I,
)


def _token(raw: str) -> str:
    raw = raw.strip()
    if _URL.match(raw):
        return f"<url {_id(raw)}>"  # 主机名、查询串都可能认得出人或带口令，一概不留
    ext = _EXT.search(raw)
    return f"<path {_id(raw)}{ext.group(0).lower() if ext else ''}>"


def _id(raw: str) -> str:
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:10]


def _pathlike(text: str) -> bool:
    return "/" in text or "\\" in text or _EXT_IN.search(text) is not None


def _closes(line: str, quote: str, start: int, *, last: bool) -> int:
    """`start` 之后第一个（或最后一个）能当收尾的同类引号；后面紧跟字母数字的是撇号。没有回 -1。"""
    found = -1
    at = line.find(quote, start)
    while at >= 0:
        following = line[at + 1 : at + 2]
        if not (following.isascii() and following.isalnum()):
            found = at
            if not last:
                break
        at = line.find(quote, at + 1)
    return found


def _quoted(line: str, hold: Callable[[str], str]) -> tuple[str, bool]:
    """引号里的内容换代号，只留对象名、函数名一类（文件名与数据值都可能出现在引号里）。
    从第一个引号一直换到最后一个同类引号；路径行里信不过那个收尾就换到行尾，并回 True：名字可能折到下一行。"""
    risky = _pathlike(line) or _FILE_WORDS.search(line) is not None
    out: list[str] = []
    done = 0
    pos = 0
    while m := _OPENER.search(line, pos):
        body_at = m.end()
        quote = _CLOSERS[m.group(0)]
        end = _closes(line, quote, body_at, last=False)
        body = line[body_at:end] if end >= 0 else ""
        named = _OBJECT_WORDS.search(line[max(0, m.start() - 40) : m.start()]) is not None
        if _TYPE_WORDS.fullmatch(body) or (
            named and _NAME.fullmatch(body) and (not _pathlike(body) or _READER.fullmatch(body))
        ):
            pos = end + 1
            continue
        end = _closes(line, quote, body_at, last=True)
        if risky and end >= 0 and not _SAFE_TAIL.match(line, end + 1):
            end = -1
            # 成对的引号后面还是路径、引号里又不是从根开始：它们可能只是某个没加引号的
            # 名字中间的一截，前面那半截也是名字 —— 整行换掉
            if not _ABSOLUTE.match(line, body_at):
                return hold(line), True
        stop = end if end >= 0 else len(line)
        if stop > body_at:
            raw = line[body_at:stop]
            # 不像文件名的可能是数据值：不留短标识，短的值能从标识反推出来
            out += [line[done:body_at], hold(raw) if risky or _pathlike(raw) else "<text>"]
            done = stop
        if end < 0:
            return "".join(out), True
        pos = stop + 1
    out.append(line[done:])
    return "".join(out), False


def _unquoted(line: str, hold: Callable[[str], str]) -> tuple[str, bool]:
    """没加引号的路径。名字里可以有空格、撇号、逗号，认不出在哪里结束就多换：换到行内最后一个
    已知扩展名；它后面只要还有固定说法之外的字，就换到行尾（或行尾的系统错误说明之前）。换到行尾时回 True。"""
    absolute = _ABSOLUTE.search(line)
    start = absolute.start() if absolute else None
    for word in _WORD.finditer(line, 0, start if start is not None else len(line)):
        text = word.group(0)
        call = line[word.end() : word.end() + 1] in ("(", '"', "'", "’", "”") and _READER.fullmatch(
            text
        )
        if _pathlike(text) and not call:
            # 相对路径与文件名从哪里开始认不出来（目录名带空格、引号）：整行从头换
            start = 0
            break
    if start is None:
        if _FILE_WORDS.search(line) and _INNER_QUOTE.search(line):
            return hold(line), True
        return line, False
    end = None
    for ext in _EXT_IN.finditer(line, start):
        end = ext.end()
    ext_end = end
    if end is not None and not _SAFE_TAIL.match(line, end) and (at := _POSITION.match(line, end)):
        return line[:start] + hold(line[start:end]) + at.group(0), True
    if end is None or not _SAFE_TAIL.match(line, end):
        # `x.csv_备份 姓名`、`x.csv.姓名`、`x.csv?token=…`：扩展名后面还是名字或查询串
        reason = _OS_ERROR.search(line, start)
        end = reason.start() if reason else len(line)
    return line[:start] + hold(line[start:end]) + line[end:], end == len(line) and ext_end != end


def strip_paths(text: str) -> str:
    """报错里的路径、文件名、网址换成代号。宁可多换：认不清从哪到哪的，整段换。"""
    held: list[str] = []

    def hold(raw: str) -> str:
        held.append(_token(raw))
        return f"\x00{len(held) - 1}\x00"

    text = re.sub("[\x00\x01\v]", "", text).replace("\r\n", "\n")
    spared: list[str] = []

    def spare(m: re.Match) -> str:
        spared.append(m.group(0))
        return f"\x01{len(spared) - 1}\x01"

    text = _NOT_PATHS.sub(spare, text)
    lines = []
    for line in _unwrap(text.split("\n")):
        quotes_data = _QUOTES_DATA.search(line)
        if quotes_data:
            line = line.split("\v")[0]
        line = _BARE_VALUE.sub(r"\1 <text>", _EXCERPT.sub("<<text>>", line))
        found = _QUOTED_REASON.search(line)
        reason = found.group(0) if found else ""
        line = line[: len(line) - len(reason)]
        follows = _NAME_FOLLOWS.search(line)
        if follows and not _SAFE_TAIL.match(line, follows.end()):
            line, cut = line[: follows.end()] + hold(line[follows.end() :]), True
            line = _quoted(line[: follows.end()], hold)[0] + line[follows.end() :]
        else:
            line, cut = _quoted(line, hold)
        line, cut_too = _unquoted(line, hold)
        lines.append(line + reason)
        if quotes_data or cut or cut_too:
            break  # 后面的行可能是原文，也可能是折下来的半截名字
    # 代号里不含占位（后一遍把前一遍的占位包进去时，只留外层代号），所以换一遍就够
    out = re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], "\n".join(lines))
    out = re.sub(r"\x01(\d+)\x01", lambda m: spared[int(m.group(1))], out)
    return out.replace("\v", "\n")


def _unwrap(lines: list[str]) -> list[str]:
    """长报错会按 80 列折行、续行缩进，路径可能从空格处断开：接回一行再认，断处记成 `\\v`（也算空白）。"""
    out: list[list[str]] = []
    for line in lines:
        if out and line[:1] in (" ", "\t") and not _NEW_SENTENCE.search(out[-1][-1][-60:]):
            out[-1].append(line)
        else:
            out.append([line])
    return ["\v".join(parts) for parts in out]


def _message(raw: object, scrub_text: Callable[[str], str]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    # 先换路径、再去秘密、最后截断：先截断会把引号 / 口令从中间切开，后面就认不出来了
    text = scrub_text(strip_paths(raw))
    return text if len(text) <= MESSAGE_CHARS else text[:MESSAGE_CHARS] + "…"


def _failed(session: nativesession.NativeSession) -> bool:
    if session.ggplot_target is None or session.cancelled:
        return False
    if session.state == nativesession.FAILED:
        return True
    return session.state == nativesession.ENDED and bool(
        session.script_error or session.terminal_error or session.exit_code
    )


def failures(sessions: Iterable[nativesession.NativeSession]) -> list[dict]:
    """最近几次失败的 R 会话 → 事实（报错仍是原文，`rows` 才脱敏）。"""
    out = []
    for s in [s for s in sessions if _failed(s)][-MAX_FAILURES:]:
        error = s.script_error or {}
        out.append(
            {
                "ended": datetime.fromtimestamp(s.last_event_at, timezone.utc).isoformat(
                    timespec="seconds"
                ),
                "state": s.state,
                "script_started": bool(s.execution_id),
                "exit_code": s.exit_code,
                "r_version": s.language_version or None,
                # 没有已知码 = R 自己的报错，看 message
                "code": error.get("code") or (s.terminal_error or {}).get("code"),
                "message": error.get("message"),
            }
        )
    return out


def rows(facts: Iterable[dict] | None, scrub_text: Callable[[str], str]) -> list[dict]:
    return [{**f, "message": _message(f.get("message"), scrub_text)} for f in facts or ()]
