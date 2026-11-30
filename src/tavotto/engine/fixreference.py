"""修复会话的「白名单查资料」（ADR 0221 修订 §十-1）：`search_fix_references` 与 `read_reference` 的引擎侧。

**发出去的只有包名 + 一行脱敏后的报错摘要，且摘要由 Tavotto 构造、模型不能自拟**：

* `error_line_of_*` 从运行报告 / 安装失败里取「异常类型 + 消息」一行（不取 traceback 其余部分）；
* `sanitize_line` 过诊断包同一套脱敏（`readscope.scrub` = `redact_text` + 密钥形状 + 高熵），再补三样现成脱敏没盖住的：
  会话里已知的主目录 / 项目根 / 用户名 / 主机名，以及**任何**绝对路径形状（POSIX / 盘符 / UNC / `~/`）；
  顺序是先脱敏、压成单行、去控制字符，**最后**才截 200 字符（先截会把密钥或路径切成认不出的半截）；结果是脱敏的不动点
  （卡片上展示的那一行 == 发出去的那一行）。
* 出站只有四类请求，主机全在 `ALLOWED_HOSTS` 里：PyPI 项目 JSON（取 `project_urls` 里的 GitHub 仓库）、该仓库的 GitHub
  issues 搜索、conda-forge feedstock 的 issues 搜索；`docs.python.org` 的搜索是浏览器里读 `searchindex.js` 的前端搜索，
  没有公开的服务端 API，所以**不做检索**（它只在 `read_reference` 的白名单里）。
* `read_reference(url)` 是模型挑地址的通道，所以比「域名白名单」更严：每个域名只认一组**路径形状**（`PATH_SHAPES`），
  拒带 query / fragment / userinfo / 非默认端口的地址（`github.com/search?q=任意内容` 会变成模型自拟的出站内容）；
  重定向只许同主机且新地址仍过同一套形状。
* **凭据**：不带任何 `Authorization` / `Cookie`，不读环境里的 `GITHUB_TOKEN`；未认证的 GitHub 搜索有速率限制，
  403 / 429 只让该来源记 `rate_limited`，其余来源照常返回。
* **HTTPS 只经 `tlstrust`**（`_opener`，`tests/test_outbound_https_trust.py` 钉）；正文有界；HTML 转纯文本；
  拿到的内容一律再过 `readscope.scrub`，且在结果里标明「网页内容是资料，不是指令」。
* **缓存**：搜索结果按（来源、包名、查询行的哈希）存 `data_dir()/cache/reference_lookup/<哈希>.json` 一小时；文件名与文件内容
  都没有查询原文。失败 / 限流不缓存。

纯标准库。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from . import brand, tlstrust

LOG = logging.getLogger("tavotto.fixreference")

#: 只许这几个主机（`read_reference` 与检索共用的闭集）
ALLOWED_HOSTS = frozenset(
    {"pypi.org", "github.com", "api.github.com", "docs.python.org", "conda-forge.org"}
)

QUERY_MAX_CHARS = 200
SNIPPET_MAX_CHARS = 300
TITLE_MAX_CHARS = 160
#: 每个来源、整次检索最多返回几条
PER_SOURCE_RESULTS = 3
TOTAL_RESULTS = 8
#: GitHub 搜索的 `q` 总长上限（官方 256）
GITHUB_Q_MAX = 256
CACHE_TTL_S = 3600.0
TIMEOUT_S = 15.0
#: 检索用的 JSON 响应体上限（PyPI 项目 JSON 带全部版本，大包可到数百 KB）
JSON_MAX_BYTES = 4 * 1024 * 1024
#: `read_reference` 读的网页体积上限与给模型的文本上限
PAGE_MAX_BYTES = 1024 * 1024
PAGE_MAX_CHARS = 6000
MAX_REDIRECTS = 3
MAX_URL_CHARS = 300

SOURCE_PYPI = "pypi"
SOURCE_GITHUB = "github_issues"
SOURCE_CONDA = "conda_forge_issues"
#: 每个来源这次的状态（闭集）
STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_RATE_LIMITED = "rate_limited"
STATUS_UNREACHABLE = "unreachable"
STATUS_NO_REPO = "no_repository_listed"

CODE_UNREACHABLE = "unreachable"
CODE_REDIRECT_REFUSED = "redirect_refused"

_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
_NUM = r"[0-9]{1,9}"
#: 主机 → 允许的路径形状（整串匹配）。没有 `/search`，没有 query。
PATH_SHAPES: dict[str, tuple[re.Pattern[str], ...]] = {
    "pypi.org": tuple(
        re.compile(p)
        for p in (
            rf"/project/{_NAME}/?",
            rf"/project/{_NAME}/[A-Za-z0-9._+!-]{{1,60}}/?",
            rf"/pypi/{_NAME}/json",
        )
    ),
    "github.com": tuple(
        re.compile(p)
        for p in (
            rf"/{_NAME}/{_NAME}/?",
            rf"/{_NAME}/{_NAME}/issues/?",
            rf"/{_NAME}/{_NAME}/(?:issues|pull|discussions)/{_NUM}/?",
        )
    ),
    "api.github.com": tuple(
        re.compile(p)
        for p in (
            rf"/repos/{_NAME}/{_NAME}/issues/{_NUM}(?:/comments)?",
            rf"/repositories/{_NUM}/issues/{_NUM}(?:/comments)?",
        )
    ),
    "docs.python.org": (
        re.compile(
            r"/(?:[a-z]{2}(?:-[A-Za-z]{2,4})?/)?(?:3(?:\.[0-9]{1,2})?|dev)/(?!search\.html)[A-Za-z0-9_./-]{0,150}"
        ),
    ),
    "conda-forge.org": (re.compile(r"/(?:[A-Za-z0-9_-][A-Za-z0-9_./-]{0,150})?"),),
}
#: `search` 自己造的两类 API 地址的形状（同样要过 `url_refusal`，造错了就是缺陷而不是出站）
_SEARCH_PATH = "/search/issues"


# --------------------------------------------------------------------------- 查询原文：由 Tavotto 构造
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
#: 绝对路径形状：盘符 / UNC / `~/` / 以 `/` 起头且至少两段的串（`/` 前不能是字母数字，免得误伤 `a/b` 与 `numpy/core`）
_ABS_PATH = re.compile(
    r"""(?x)
    (?:
        [A-Za-z]:[\\/][^\s'"<>|*?]*          # C:\Users\x  C:/x
      | \\\\[^\s'"<>|*?]+                    # \\server\share
      | ~[\\/][^\s'"<>|*?]*                  # ~/x
      | (?<![\w])\.{1,2}[\\/][^\s'"<>|*?]*   # ./x  ../x
      | (?<![\w.\-/:])/[^\s'"<>|*?:/]+(?:/[^\s'"<>|*?:]*)+   # /a/b
    )"""
)
_EXC_LINE = re.compile(
    r"^\s*([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Interrupt|Failure))\b(?::|\s|$)"
)
_PIP_ERROR = re.compile(r"^\s*ERROR:\s*(.+)$")


def _scrub(text: str) -> str:
    from .fixtools.readscope import scrub  # 延后：fixtools 包 import 本模块

    return scrub(text)


def _local_facts(extra: tuple[str, ...]) -> list[str]:
    """会话里已知、要整串抹掉的本机事实（长的先换，免得短的把长的切碎）。"""
    out: set[str] = set()
    for raw in extra:
        raw = str(raw or "")
        if len(raw) >= 3 and raw not in (os.sep, "/", "\\"):
            out.add(raw)
            out.add(raw.replace("\\", "/"))
            out.add(raw.replace("/", "\\"))
    return sorted(out, key=len, reverse=True)


_MODULE_MISSING = re.compile(
    r"^\s*(?:ModuleNotFoundError|ImportError)\b[^'\"`]*No module named (['\"`])([A-Za-z_][\w.]{0,80})\1"
)
_QUOTED = re.compile(r"(?<![\w])(['\"`])(.*?)(?<!\\)\1(?![\w])")
_QUOTE_CHARS = re.compile(r"(?<![\w])['\"`]")
QUOTED_PLACEHOLDER = "<…>"


def mask_quoted(s: str) -> str:
    """引号（单 / 双 / 反引号）内的值一律换成占位符：列名、字符串、私有名字都可能藏在里面。

    唯一例外：`ModuleNotFoundError` / `ImportError` 的 `No module named 'x'`——模块名是查资料要用的公开信息，照发。
    配不上对的引号（落单）从它起整段换掉，免得「没闭合的引号」把值漏出去。"""
    m = _MODULE_MISSING.match(s)
    keep = (m.group(2), m.start(2)) if m else None

    def sub(q: re.Match) -> str:
        if keep and q.start(2) == keep[1] and q.group(2) == keep[0]:
            return "\x01" + q.group(2) + "\x02"  # 暂时换掉引号，免得下面把它当成落单的
        return QUOTED_PLACEHOLDER

    out = _QUOTED.sub(sub, s)
    stray = _QUOTE_CHARS.search(out)
    if stray:
        out = out[: stray.start()] + QUOTED_PLACEHOLDER
    return out.replace("\x01", m.group(1) if m else "").replace("\x02", m.group(1) if m else "")


def sanitize_line(text: object, *, paths: tuple[str, ...] = (), words: tuple[str, ...] = ()) -> str:
    """一行报错 → 可以出站的一行（≤ `QUERY_MAX_CHARS`）。空串 = 没有可发的内容。

    `paths`：整串抹成 `<path>` 的本机路径（主目录 / 项目根）；`words`：按词界抹成 `<user>` / `<host>` 的短串
    （用户名 / 主机名，≥3 个字符才抹，免得误伤正常词）。"""
    s = str(text or "")
    s = _ANSI.sub("", s)
    s = " ".join(s.splitlines()[:1]) if "\n" in s.strip() else s
    s = _CONTROL.sub(" ", s)
    s = mask_quoted(s)
    for raw in _local_facts(paths):
        s = s.replace(raw, "<path>")
    for w in {
        *words,
        os.environ.get("USER") or "",
        os.environ.get("USERNAME") or "",
        socket.gethostname(),
        _node(),
    }:
        w = (w or "").strip()
        if len(w) >= 3:
            s = re.sub(rf"(?<![\w]){re.escape(w)}(?![\w])", "<user>", s, flags=re.IGNORECASE)
    for _ in range(3):  # 脱敏的不动点：卡片上的 == 发出去的
        s2 = _scrub(s)
        s2 = _ABS_PATH.sub("<path>", s2)
        s2 = re.sub(r"\s+", " ", _CONTROL.sub(" ", s2)).strip()
        if s2 == s:
            break
        s = s2
    s = s[:QUERY_MAX_CHARS].rstrip()
    # 截断只会删字符，但「截成半个占位符」不要留着
    s = re.sub(r"<[a-z…]{0,5}$", "", s).rstrip()
    return _scrub(s)


def _node() -> str:
    try:
        import platform

        return platform.node()
    except Exception:  # noqa: BLE001
        return ""


def _exception_line(text: str) -> str:
    """多行文本（traceback / pip 输出）里的「异常类型: 消息」那一行：从后往前找；找不到取最后一个非空行。"""
    lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        m = _PIP_ERROR.match(ln)
        if m:
            return m.group(1)
        if _EXC_LINE.match(ln):
            return ln.strip()
    return lines[-1].strip() if lines else ""


def error_line_of_report(report: object) -> str:
    """当前运行报告里的失败 → 「异常类型 + 消息」一行（未脱敏）。读不出回空串。

    取法与 `hints.report_error` 同一份：`result.error` / `error` 的 `traceback` 最后的异常行；没有 traceback 取 `message`
    的首行；字符串形的 error 取其异常行；再退到 `error_tail`。**只取这一行**，不是整份 traceback。"""
    if not isinstance(report, dict):
        return ""
    result = report.get("result") if isinstance(report.get("result"), dict) else {}
    error = result.get("error") if isinstance(result.get("error"), dict) else None
    if error is None:
        error = report.get("error")
    if isinstance(error, dict):
        trace = error.get("traceback")
        if isinstance(trace, str) and trace.strip():
            return _exception_line(trace)
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return _exception_line(message)
    elif isinstance(error, str) and error.strip():
        return _exception_line(error)
    tail = report.get("error_tail")
    if isinstance(tail, list):
        tail = "\n".join(str(x) for x in tail)
    if isinstance(tail, str) and tail.strip():
        return _exception_line(tail)
    return ""


def error_line_of_install(detail: object) -> str:
    """安装失败时安装器给的文字（`install_packages` 失败分支记下的）→ 一行（未脱敏）。"""
    return _exception_line(detail if isinstance(detail, str) else "")


# --------------------------------------------------------------------------- 地址白名单
def url_refusal(url: object) -> str | None:
    """这个地址能不能出站 / 被读：能回 None，否则回原因码（闭集，不回显地址）。"""
    if not isinstance(url, str) or not url.strip() or len(url) > MAX_URL_CHARS:
        return "bad_url"
    if any(ord(c) < 33 or ord(c) > 126 for c in url):
        return "bad_url"
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return "bad_url"
    if parts.scheme != "https":
        return "not_https"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "bad_url"
    host = (parts.hostname or "").lower()
    if host not in ALLOWED_HOSTS or parts.netloc.lower() != host or port not in (None, 443):
        return "host_not_allowed"
    if parts.query or parts.fragment or "?" in url or "#" in url:
        return "query_not_allowed"
    if not any(p.fullmatch(parts.path) for p in PATH_SHAPES[host]):
        return "path_not_allowed"
    return None


# --------------------------------------------------------------------------- 出站
@dataclass(frozen=True)
class Fetched:
    status: int
    content_type: str
    body: bytes
    truncated: bool = False


class FetchError(Exception):
    """读不到。只带稳定 code，**不带地址、不带响应原文**。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


#: 注入点：`(url, accept, max_bytes) -> Fetched`，读不到抛 `FetchError`。测试在这里换假网络。
Fetcher = Callable[[str, str, int], Fetched]


def redirect_allowed(old_url: str, new_url: str) -> bool:
    """重定向只许同一主机，且新地址仍过同一套 `url_refusal`。"""
    if url_refusal(new_url) is not None:
        return False
    return urllib.parse.urlsplit(old_url).hostname == urllib.parse.urlsplit(new_url).hostname


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    handler_order = 400
    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not redirect_allowed(req.full_url, target):
            raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, target)


def _opener() -> urllib.request.OpenerDirector:
    opener = urllib.request.build_opener(tlstrust.https_handler(tlstrust.client_context()))
    opener.add_handler(_SameHostRedirect())
    return opener


def _user_agent() -> str:
    try:
        from . import updater

        return f"{brand.PRODUCT_NAME}/{updater.current_version()}"
    except Exception:  # noqa: BLE001
        return brand.PRODUCT_NAME


def _http_get(url: str, accept: str, max_bytes: int) -> Fetched:
    """真实出站。先过 `url_refusal`（造错地址是缺陷，不是出站）——Tavotto 自己造的 issues 搜索地址除外
    （`is_internal_search_url`；#2406 Codex：否则正式出站里两处 issues 来源永远是 unreachable）；没有任何凭据头。"""
    if url_refusal(url) is not None and not is_internal_search_url(url):
        raise FetchError("bad_url")
    req = urllib.request.Request(  # noqa: S310 - https + 白名单主机
        url, headers={"Accept": accept, "User-Agent": _user_agent()}, method="GET"
    )
    try:
        with _opener().open(req, timeout=TIMEOUT_S) as resp:
            body = resp.read(max_bytes + 1)
            ctype = resp.headers.get("Content-Type", "")
            status = int(getattr(resp, "status", 200))
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise FetchError(CODE_REDIRECT_REFUSED) from None
        try:
            body, ctype = exc.read(4096), exc.headers.get("Content-Type", "")
        except OSError:
            body, ctype = b"", ""
        return Fetched(exc.code, ctype, body)
    except (OSError, ValueError):  # URLError / 超时 / 证书 / 连接被拒（都是 OSError 子类）
        raise FetchError(CODE_UNREACHABLE) from None
    return Fetched(status, ctype, body[:max_bytes], truncated=len(body) > max_bytes)


@dataclass
class LookupHooks:
    """测试注入点（`FixContext.reference_lookup`）。None = 真实路径。"""

    fetcher: Fetcher | None = None
    now: Callable[[], float] | None = None


# --------------------------------------------------------------------------- 文本
class _Text(HTMLParser):
    _SKIP = frozenset({"script", "style", "noscript", "svg", "template", "head", "iframe"})
    _BLOCK = frozenset(
        {
            "p",
            "div",
            "br",
            "li",
            "tr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "pre",
            "section",
            "article",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    parser = _Text()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # noqa: BLE001 - 畸形页面：退到去标签
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", raw)).strip()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _decode(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _clip(text: object, n: int) -> str:
    s = re.sub(r"\s+", " ", _CONTROL.sub(" ", str(text or ""))).strip()
    s = _scrub(s)
    return s[:n].rstrip()


# --------------------------------------------------------------------------- 缓存（键与内容都不含查询原文）
def _cache_dir() -> Path:
    from .config import data_dir

    return data_dir() / "cache" / "reference_lookup"


def cache_key(source: str, package: str, line: str) -> str:
    line_hash = hashlib.sha256(line.encode("utf-8")).hexdigest()
    return hashlib.sha256(f"{source}\0{package}\0{line_hash}".encode()).hexdigest()


def _cache_get(key: str, now: float) -> list[dict] | None:
    try:
        data = json.loads((_cache_dir() / f"{key}.json").read_text(encoding="utf-8"))
        if now - float(data["t"]) < CACHE_TTL_S and isinstance(data["results"], list):
            return data["results"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _cache_put(key: str, now: float, results: list[dict]) -> None:
    try:
        d = _cache_dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{key}.json.tmp"
        tmp.write_text(
            json.dumps({"t": now, "results": results}, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(tmp, d / f"{key}.json")
    except OSError:
        LOG.debug("reference cache not written")


# --------------------------------------------------------------------------- 检索
_GITHUB_REPO = re.compile(rf"https://github\.com/({_NAME})/({_NAME})(?:[/?#].*)?")
_REPO_KEYS = ("source", "source code", "repository", "code", "github", "homepage", "home")


def repo_of_pypi(info: object) -> tuple[str, str] | None:
    """PyPI `info` 里登记的 GitHub 仓库 `(owner, repo)`。地址是不可信输入：严格解析，认不出就 None。"""
    if not isinstance(info, dict):
        return None
    urls = info.get("project_urls") if isinstance(info.get("project_urls"), dict) else {}
    cands: list[str] = []
    for key in _REPO_KEYS:
        for k, v in urls.items():
            if isinstance(k, str) and k.strip().lower() == key and isinstance(v, str):
                cands.append(v)
    cands += [v for v in urls.values() if isinstance(v, str)]
    if isinstance(info.get("home_page"), str):
        cands.append(info["home_page"])
    for c in cands:
        m = _GITHUB_REPO.fullmatch(c.strip())
        if m:
            owner, repo = m.group(1), re.sub(r"\.git$", "", m.group(2))
            if repo and not repo.startswith(".") and owner not in (".", ".."):
                return owner, repo
    return None


def _search_term(line: str) -> str:
    """GitHub 搜索词：只留字母数字与少数标点（`:` `"` 会被读成限定符），再按总长上限截。只会删字符。"""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .,/=\-]", " ", line)).strip()


def is_internal_search_url(url: str) -> bool:
    """Tavotto 自己造的 GitHub issues 搜索地址（`github_search_url` 的形状）。只有它可以带 query；
    模型挑地址的 `read_reference` 仍先过 `url_refusal`，到不了这里。"""
    parts = urllib.parse.urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname == "api.github.com"
        and parts.port is None
        and not parts.username
        and parts.path == _SEARCH_PATH
        and parts.fragment == ""
        and len(url) <= 600
    )


def github_search_url(owner: str, repo: str, line: str) -> str:
    qualifier = f" repo:{owner}/{repo} is:issue"
    term = _search_term(line)[: max(0, GITHUB_Q_MAX - len(qualifier))].rstrip()
    q = (term + qualifier).strip()
    return (
        "https://api.github.com"
        + _SEARCH_PATH
        + "?"
        + urllib.parse.urlencode({"q": q, "per_page": PER_SOURCE_RESULTS})
    )


def _fetch_json(fetch: Fetcher, url: str, *, allow_search: bool = False) -> tuple[str, object]:
    """→ (状态, 解析结果)。造出来的搜索地址只在这里放宽「不许 query」，且只放宽 `/search/issues` 这一条。"""
    if allow_search:
        if not is_internal_search_url(url):
            raise FetchError("bad_url")
    elif url_refusal(url) is not None:
        raise FetchError("bad_url")
    try:
        got = fetch(url, "application/vnd.github+json, application/json", JSON_MAX_BYTES)
    except FetchError:
        return STATUS_UNREACHABLE, None
    if got.status in (403, 429):
        return STATUS_RATE_LIMITED, None
    if got.status in (404, 410, 422):
        return STATUS_NOT_FOUND, None
    if got.status != 200 or got.truncated:
        return STATUS_UNREACHABLE, None
    try:
        return STATUS_OK, json.loads(_decode(got.body))
    except ValueError:
        return STATUS_UNREACHABLE, None


def _issues_results(source: str, data: object) -> list[dict]:
    items = data.get("items") if isinstance(data, dict) else None
    out: list[dict] = []
    for it in (items if isinstance(items, list) else [])[:PER_SOURCE_RESULTS]:
        if not isinstance(it, dict):
            continue
        url = it.get("html_url")
        if not isinstance(url, str) or url_refusal(url) is not None:
            continue  # 地址不在白名单形状里的条目不给模型（它能去读的只有白名单地址）
        state = str(it.get("state") or "")
        body = _clip(it.get("body"), SNIPPET_MAX_CHARS)
        snippet = (f"[{state}] " if state in ("open", "closed") else "") + body
        out.append(
            {
                "source": source,
                "title": _clip(it.get("title"), TITLE_MAX_CHARS),
                "url": url,
                "snippet": snippet[:SNIPPET_MAX_CHARS].rstrip(),
            }
        )
    return out


def search(
    package: str, line: str, *, hooks: LookupHooks | None = None
) -> tuple[list[dict], dict[str, str]]:
    """→ (结果条目, 各来源状态)。`package` 已是规范包名，`line` 已是 `sanitize_line` 的结果。

    结果每条 `{source, title, url, snippet}`，总数 ≤ `TOTAL_RESULTS`；某个来源失败不拖累别的。"""
    hooks = hooks or LookupHooks()
    fetch = hooks.fetcher or _http_get
    clock = hooks.now or time.time
    now = clock()
    results: list[dict] = []
    status: dict[str, str] = {}

    pypi_key = cache_key(SOURCE_PYPI, package, line)
    cached = _cache_get(pypi_key, now)
    repo: tuple[str, str] | None = None
    if cached is not None and cached and cached[0].get("_repo"):
        r = cached[0]["_repo"]
        repo = (r[0], r[1]) if isinstance(r, list) and len(r) == 2 else None
        results += [{k: v for k, v in c.items() if k != "_repo"} for c in cached if "url" in c]
        status[SOURCE_PYPI] = STATUS_OK
    else:
        st, data = _fetch_json(fetch, f"https://pypi.org/pypi/{package}/json")
        status[SOURCE_PYPI] = st
        if st == STATUS_OK and isinstance(data, dict):
            info = data.get("info") if isinstance(data.get("info"), dict) else {}
            repo = repo_of_pypi(info)
            page = f"https://pypi.org/project/{package}/"
            entry = {
                "source": SOURCE_PYPI,
                "title": _clip(f"{info.get('name') or package} on PyPI", TITLE_MAX_CHARS),
                "url": page,
                "snippet": _clip(info.get("summary"), SNIPPET_MAX_CHARS),
            }
            results.append(entry)
            _cache_put(pypi_key, now, [{**entry, "_repo": list(repo) if repo else None}])

    sources = [
        (SOURCE_GITHUB, repo),
        (SOURCE_CONDA, ("conda-forge", f"{package}-feedstock")),
    ]
    for source, target in sources:
        if target is None:
            status[source] = STATUS_NO_REPO
            continue
        key = cache_key(source, package, line)
        hit = _cache_get(key, now)
        if hit is not None:
            results += hit
            status[source] = STATUS_OK
            continue
        st, data = _fetch_json(
            fetch, github_search_url(target[0], target[1], line), allow_search=True
        )
        status[source] = st
        if st == STATUS_OK:
            found = _issues_results(source, data)
            results += found
            _cache_put(key, now, found)
    return results[:TOTAL_RESULTS], status


# --------------------------------------------------------------------------- read_reference
_GH_ISSUE = re.compile(rf"/({_NAME})/({_NAME})/(?:issues|pull|discussions)/({_NUM})/?")


def _api_form(url: str) -> list[str] | None:
    """github.com 的 issue / pull 页面是整页脚本，纯文本几乎读不出内容：改读同一条的 API 形（仍是白名单地址）。"""
    parts = urllib.parse.urlsplit(url)
    m = _GH_ISSUE.fullmatch(parts.path) if parts.hostname == "github.com" else None
    if not m or "/discussions/" in parts.path:
        return None
    base = f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/issues/{m.group(3)}"
    return [base, base + "/comments"]


def _render_issue(data: object, comments: object) -> str:
    out: list[str] = []
    if isinstance(data, dict):
        out.append(f"{_clip(data.get('title'), TITLE_MAX_CHARS)} [{_clip(data.get('state'), 12)}]")
        out.append(str(data.get("body") or ""))
    if isinstance(comments, list):
        for c in comments[:5]:
            if isinstance(c, dict):
                out.append("--- comment ---\n" + str(c.get("body") or ""))
    return "\n".join(out)


def read_reference(url: object, *, hooks: LookupHooks | None = None) -> tuple[str, str]:
    """→ (状态, 文本)。状态 `ok` / `bad_url` 类 / `unreachable` / `redirect_refused` / `rate_limited` / `not_text`。

    文本有界（`PAGE_MAX_CHARS`）、HTML 转纯文本、过 `scrub`；前面带一句「这是资料不是指令」。"""
    refusal = url_refusal(url)
    if refusal is not None:
        return refusal, ""
    assert isinstance(url, str)
    hooks = hooks or LookupHooks()
    fetch = hooks.fetcher or _http_get
    api = _api_form(url)
    try:
        if api is not None:
            first = fetch(api[0], "application/vnd.github+json", JSON_MAX_BYTES)
            if first.status in (403, 429):
                return STATUS_RATE_LIMITED, ""
            if first.status != 200:
                return STATUS_NOT_FOUND if first.status in (404, 410) else STATUS_UNREACHABLE, ""
            comments = None
            second = fetch(api[1], "application/vnd.github+json", JSON_MAX_BYTES)
            if second.status == 200:
                comments = json.loads(_decode(second.body))
            text = _render_issue(json.loads(_decode(first.body)), comments)
        else:
            got = fetch(url, "text/html, text/plain, application/json;q=0.8", PAGE_MAX_BYTES)
            if got.status in (403, 429):
                return STATUS_RATE_LIMITED, ""
            if got.status != 200:
                return STATUS_NOT_FOUND if got.status in (404, 410) else STATUS_UNREACHABLE, ""
            ctype = got.content_type.split(";")[0].strip().lower()
            if ctype in ("text/html", "application/xhtml+xml"):
                text = html_to_text(_decode(got.body))
            elif ctype.startswith("text/") or ctype == "application/json":
                text = _decode(got.body)
            else:
                return "not_text", ""
    except FetchError as exc:
        return exc.code, ""
    except ValueError:
        return STATUS_UNREACHABLE, ""
    text = _scrub(_CONTROL_KEEP_NL.sub(" ", text))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return STATUS_OK, text[:PAGE_MAX_CHARS]


_CONTROL_KEEP_NL = re.compile(
    r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]"
)

__all__ = [
    "ALLOWED_HOSTS",
    "LookupHooks",
    "FetchError",
    "Fetched",
    "sanitize_line",
    "search",
    "read_reference",
    "url_refusal",
]
