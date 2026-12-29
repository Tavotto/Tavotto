"""「用 R 运行」失败的原因 → 发送包 `detail-runs.json` 的 `r_failures`（#3753，维护者 2026-12-29 定：只进发送包）。

R 会话的报错只经 SSE 到界面，不写日志；没有这一段，反馈包里只剩「启动请求回了 202」。这里从会话注册表（内存）取最近几次
失败的事实。**导出包不调本模块。** 报错原文可能带路径：整条路径换成 `<path 短标识.扩展名>`（与 AI 修复审计同一写法），
看得出是哪一类文件、是不是同一个，看不到目录、用户名与文件名；其余脱敏仍由 `diagdetail.Scrubber` 做。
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
    "csv|tsv|txt|dat|xlsx?|rds|rda|rdata|sav|dta|sas7bdat|json|xml|ya?ml|parquet|feather|h5|hdf5|nc|mat|sqlite|db"
    "|zip|gz|bz2|xz|pdf|png|jpe?g|tiff?|svg|eps|r|rmd|qmd|py|shp|gpkg|fasta|vcf|bed"
)
_EXT = re.compile(rf"\.(?:{_KNOWN_EXTS})$", re.I)
_DOTTED = re.compile(r"\.[^\s.]{1,12}$")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]{0,31}://")
#: 引号里的一段。R 的报错给文件名加引号（按语言用直引号或弯引号）；收尾引号后面不能紧跟字母数字，
#: 否则 `John's data` 里的撇号会被当成收尾、后半截漏出去。没收尾的（报错被截断）算到行尾
_QUOTED = re.compile(
    r"'(?P<a>[^\n]*?)(?:'(?![A-Za-z0-9])|$)"
    r'|"(?P<b>[^\n]*?)(?:"(?![A-Za-z0-9])|$)'
    r"|‘(?P<c>[^\n]*?)(?:’(?![A-Za-z0-9])|$)"
    r"|“(?P<d>[^\n]*?)(?:”|$)",
    re.M,
)
#: 没加引号的绝对路径：目录名可以带空格，所以一直取到这一行最后一个分隔符，再带上文件名
_ABSOLUTE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\|//|~[\\/]|(?<![\w.>/\\])/(?=[^\s/]))"
    r"(?:[^\n'\"]*[\\/])?(?:[^\n'\":]*\.[A-Za-z][A-Za-z0-9]{0,7}\b|[^\s'\":,;)]*)"
)
#: 没加引号的相对路径与光秃秃的文件名
_RELATIVE = re.compile(r"[^\s'\"<>()=,;]*[^\s'\"<>()=,;:][\\/][^\s'\"<>(),;]+")
_BARE_FILE = re.compile(rf"[^\s'\"<>()=,;:]+\.(?:{_KNOWN_EXTS})\b", re.I)
#: 这一行在说打开 / 找文件：引号里的名字没有扩展名也当文件名
_FILE_WORDS = re.compile(r"\bfile|\bopen|director|打开|打不开|文件|檔案|目录", re.I)
#: 引号前是这些词 = 对象、函数、包、列的名字，R 里常带点（`my.data`），照原样留
_OBJECT_WORDS = re.compile(
    r"(?:object|function|package|namespace|argument|column|variable|对象|函数|程辑包|程序包|参数|变量|叫)(?:\s+(?:called|named))?\s*[:：]?\s*$",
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


def strip_paths(text: str) -> str:
    """报错里的路径、文件名、网址换成代号。宁可多换：分不清是不是路径的，含分隔符就换。"""
    held: list[str] = []

    def hold(raw: str) -> str:
        held.append(_token(raw))
        return f"\x00{len(held) - 1}\x00"

    def quoted(m: re.Match[str]) -> str:
        body = next(g for g in m.groups() if g is not None)
        line = m.string[m.string.rfind("\n", 0, m.start()) + 1 : m.start()]
        if not re.search(r"[\\/]", body) and not _EXT.search(body.strip()):
            if _OBJECT_WORDS.search(line) or not (
                _DOTTED.search(body.strip()) or _FILE_WORDS.search(line)
            ):
                return m.group(0)  # 对象名、列名、包名：定位要用
        whole = m.group(0)
        tail = whole[1 + len(body) :]
        return whole[0] + hold(body) + tail

    text = text.replace("\x00", "")
    text = _QUOTED.sub(quoted, text)
    text = re.sub(r"[A-Za-z][A-Za-z0-9+.\-]{0,31}://[^\s'\"<>]*", lambda m: hold(m.group(0)), text)
    for pattern in (_ABSOLUTE, _RELATIVE, _BARE_FILE):
        text = pattern.sub(lambda m: hold(m.group(0)), text)
    # 代号里不含占位（后一遍把前一遍的占位包进去时，只留外层代号），所以换一遍就够
    return re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], text)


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
