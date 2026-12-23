"""改图助手的「厂商目录」：预设的唯一数据源 + 型号实时列表。

* **目录是数据，不是代码**：`ai_catalog.json` 一行一家厂商（接口地址、申请 Key 的页面、
  型号提示、出处）。界面名与 key 提示只存 i18n 键，不在 JSON 里写中文。加一家厂商 = 加一行 +
  两份 locale 文案，`tests/test_ai_catalog.py` 的结构用例会拦住漏项。
* **加载失败必须大声失败**：`load_vendors()` 对文件缺失 / 不是合法 JSON / 形状不对一律抛
  `CatalogError`，模块 import 时就会炸；绝不退成「空列表」让设置页静默没有任何预设。
* **型号实时取**：`live_models()` 对一条接口 `GET {base_url}/v1/models`，5 s 超时，成功的结果按
  （接口 id, base_url, 密钥指纹）缓存一天在 `config.data_dir()` 下；任何失败都只返回稳定的原因码，
  **不抛**——调用方（界面）退回目录里的 `models_hint` 或用户手填的列表。
* **密钥绝不外泄**：只放进请求头；缓存键里只有密钥的 sha256 前缀；日志只写接口 id 与原因码，
  不写 URL、头、响应体。

依赖方向 `ai_agents ← ai_providers ← ai_bridge`：本模块不 import 它们（只用 config / tlstrust），
由 `ai_providers` 在上面套一层「按已存接口取 Key」。纯标准库。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import brand, config, netpolicy, tlstrust

log = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).with_name("ai_catalog.json")

#: 目录里每一行都必须有的字段（`oauth` 是预留位：本期界面不渲染「登录」）。
REQUIRED_FIELDS = (
    "id",
    "label_key",
    "icon_key",
    "brand",
    "region",
    "agent",
    "base_url",
    "key_url",
    "models_hint",
    "oauth",
    "source",
)
#: `custom` = 官方登录态 / 自定义两类之外的「用户自填」行，界面单独成组。
REGIONS = ("cn", "global", "custom")


class CatalogError(RuntimeError):
    """目录文件缺失或形状不对。"""


def load_vendors(path: Path = CATALOG_PATH) -> list[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogError(f"厂商目录读不出来: {path.name}: {exc}") from exc
    rows = raw.get("vendors") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or not rows:
        raise CatalogError("厂商目录没有 vendors 列表")
    for row in rows:
        if not isinstance(row, dict):
            raise CatalogError("厂商目录里有非对象的行")
        missing = [k for k in REQUIRED_FIELDS if k not in row]
        if missing:
            raise CatalogError(f"厂商 {row.get('id')!r} 缺字段: {missing}")
    return rows


def _preset(row: dict) -> dict:
    """目录行 → 对外的预设形状（`/api/ai/capabilities` 的 presets 一项）。

    `label` 是品牌名（保存成接口时的默认名、迁移时用）；界面显示的名字走 `label_key`。
    `models` 沿用旧字段名，值取 `models_hint`。"""
    out = {
        "id": row["id"],
        "label": row["brand"],
        "label_key": row["label_key"],
        "icon_key": row["icon_key"],
        "agent": row["agent"],
        "region": row["region"],
        "base_url": row["base_url"],
        "key_url": row["key_url"],
        "models": list(row["models_hint"]),
        "oauth": row["oauth"],
        "source": row["source"],
    }
    if row.get("key_hint_key"):
        out["key_hint_key"] = row["key_hint_key"]
    if row.get("wire_api"):
        out["wire_api"] = row["wire_api"]
    return out


#: 「思考强度」档位的合法取值（内置执行器 `agent_runner.wires`：anthropic 的 `output_config.effort` 多一档 max，Responses 的 `reasoning.effort` 只有三档）
_EFFORT_VALUES = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high"),
}


def _checked_efforts(owner: str, agent: str, efforts: object) -> list[str]:
    if not isinstance(efforts, list) or any(
        e not in _EFFORT_VALUES.get(agent, ()) for e in efforts
    ):
        raise CatalogError(f"{owner} 的 efforts 不合法: {efforts!r}")
    return list(efforts)


def _support(owner: str, agent: str, efforts: object, default: object) -> dict:
    checked = _checked_efforts(owner, agent, efforts)
    if default is not None and default not in checked:
        raise CatalogError(f"{owner} 的默认档位不在 efforts 里: {default!r}")
    return {"efforts": checked, "default": default if checked else None}


def _model_key(model: str | None) -> str:
    """型号名归一后拿来做前缀匹配：小写，`.` 与 `-` 视为同一个（`claude-opus-4.6` = `claude-opus-4-6`）。"""
    return (model or "").strip().lower().replace(".", "-")


def is_effort_origin(agent: str, base_url: str) -> bool:
    """这个地址是不是目录登记过的官方 API 来源（`effort_origins`）——只有它们才可能有思考强度档位。"""
    want = origin_of(base_url)
    if want is None:
        return False
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(
        o.get("agent") == agent and origin_of(o.get("origin", "")) == want
        for o in (raw.get("effort_origins") if isinstance(raw, dict) else None) or []
    )


#: `hidden_efforts` / `structured_small` 里允许出现的、**界面不露出**的档位（目前只有 none：界面没有它的文案）
_HIDDEN_EFFORT_VALUES = ("none",)


def verified_efforts(agent: str, base_url: str, model: str | None = None) -> list[str]:
    """`effort_support` 的档位 + 该型号规则里 `hidden_efforts` 登记的、逐型号核过但界面不露出的档位（只有结构化调用路径用）。
    先中先得的前缀机制与 `effort_support` 相同；没有命中的规则 = `[]`。"""
    shown = effort_support(agent, base_url, model)["efforts"]
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return shown
    want = origin_of(base_url)
    key = _model_key(model)
    for o in (raw.get("effort_origins") if isinstance(raw, dict) else None) or []:
        if o.get("agent") != agent or want is None or origin_of(o.get("origin", "")) != want:
            continue
        for rule in o.get("models") or []:
            if key and key.startswith(_model_key(rule.get("prefix"))):
                hidden = rule.get("hidden_efforts") or []
                if not isinstance(hidden, list) or any(
                    e not in _HIDDEN_EFFORT_VALUES for e in hidden
                ):
                    raise CatalogError(
                        f"{o.get('origin')} {rule.get('prefix')} 的 hidden_efforts 不合法: {hidden!r}"
                    )
                return [*shown, *hidden]
        break
    return shown


def can_skip_thinking(base_url: str, wire: str, model: str) -> bool:
    """这个端点 + 协议 + 型号实测过认得「不要思考」（`thinking_off` 登记的行，地址要逐字对上）。没登记 = 不发。"""
    return _measured("thinking_off", base_url, wire, model)


def thinks_lightly(base_url: str, wire: str, model: str) -> bool:
    """这个型号缺省想得很久、而实测认得 `effort: low`（`long_effort` 登记的行）：写得长的回答用低档，不然时间全花在想上。"""
    return _measured("long_effort", base_url, wire, model)


def _measured(section: str, base_url: str, wire: str, model: str) -> bool:
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(
        row.get("wire") == wire
        and _norm_url(row.get("origin", "")) == _norm_url(base_url)
        and bool(row.get("prefix"))
        and str(model or "").lower().startswith(row["prefix"])
        for row in (raw.get(section) if isinstance(raw, dict) else None) or []
    )


def needs_stream(base_url: str, wire: str) -> bool:
    """这个端点上写得久的回答要边写边收，不然等着等着就断线（`long_stream` 登记的行）。没登记 = 照旧整份收。"""
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(
        row.get("wire") == wire and _norm_url(row.get("origin", "")) == _norm_url(base_url)
        for row in (raw.get("long_stream") if isinstance(raw, dict) else None) or []
    )


def structured_small(base_url: str, wire: str) -> dict | None:
    """一问一答的结构化调用（`ai_structured`）在这个官方端点 + 协议上用的「小型号 + 最低档」→ `{"model", "effort"}`；没登记 = None。

    只认 `structured_small` 里 origin（scheme + host + 端口）与协议都对上的行；档位必须是该型号核过的（`verified_efforts`），否则目录坏了 = `CatalogError`。"""
    want = origin_of(base_url)
    if want is None:
        return None
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for row in (raw.get("structured_small") if isinstance(raw, dict) else None) or []:
        if row.get("wire") != wire or origin_of(row.get("origin", "")) != want:
            continue
        model, effort = str(row.get("model") or ""), str(row.get("effort") or "")
        if not model or not effort or not str(row.get("source") or "").strip():
            raise CatalogError(
                f"structured_small 行缺 model / effort / source: {row.get('origin')!r}"
            )
        if effort not in verified_efforts(str(row.get("agent") or ""), str(row["origin"]), model):
            raise CatalogError(f"structured_small 的档位没有逐型号核过: {model} {effort}")
        return {"model": model, "effort": effort}
    return None


#: `server_tools` 行里允许出现的能力名（与 `agent_runner.wires.SERVER_TOOL_WEB_SEARCH` 同值；本模块不 import agent_runner，
#: 由 `tests/test_ai_catalog.py` 核对两边一致）
SERVER_TOOL_NAMES = ("web_search",)


def server_tools(base_url: str, wire: str) -> tuple[str, ...]:
    """这个官方端点 + 协议上，提供方**自己在服务端执行**的工具（目前只有联网搜索 `web_search`）；没登记 = `()`。

    这是「谁支持服务端工具」的唯一出处：只认 `server_tools` 里 origin（scheme + host + 端口）与协议都对上的行。中转站 / 自填接口
    无法确认是否转发服务端工具，一律不登记。**只返回 `verified: true` 的行**（真服务冒烟过才开放，`verified_note` 写结论与日期）。
    行里写了不认识的能力名 / 缺 `source` / 缺 `verified`（布尔）/ 缺 `verified_note` = 目录坏了 = `CatalogError`。"""
    want = origin_of(base_url)
    if want is None:
        return ()
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    for row in (raw.get("server_tools") if isinstance(raw, dict) else None) or []:
        if row.get("wire") != wire or origin_of(row.get("origin", "")) != want:
            continue
        names = row.get("tools")
        if (
            not isinstance(names, list)
            or not names
            or any(n not in SERVER_TOOL_NAMES for n in names)
            or not str(row.get("source") or "").strip()
            or not isinstance(row.get("verified"), bool)
            or not str(row.get("verified_note") or "").strip()
        ):
            raise CatalogError(f"server_tools 行不合法: {row.get('origin')!r}")
        # 真服务测过才开放：登记了但 `verified` 为 false 的行只是占位（写明依据与待办），不返回
        return tuple(names) if row["verified"] else ()
    return ()


def efforts_for(agent: str, base_url: str, model: str | None = None) -> list[str]:
    """内置执行器在这个地址、这个型号上**确认支持**的思考强度档位；不确定 = `[]`（宁可不显示，也不发对方不认的字段）。
    细节见 `effort_support`。"""
    return effort_support(agent, base_url, model)["efforts"]


def effort_support(agent: str, base_url: str, model: str | None = None) -> dict:
    """→ `{"efforts": [...], "default": 默认档位 | None}`。

    两处声明：目录行自带 `efforts`（地址和家族对上这一行，所有型号），或顶层 `effort_origins`（官方 API 的来源：scheme + host + 端口对上）。
    `effort_origins` 条目可带 `models: [{prefix, efforts}]`——**按型号前缀、先中先得**（`efforts: []` = 这个前缀明确不支持，写在更宽的前缀前面）；
    没有 `models` 的条目 = 该来源所有型号。带了 `models` 却没给型号（或没有前缀命中）= `[]`。
    出处（官方文档）写在条目的 `source` 里。"""
    none: dict = {"efforts": [], "default": None}
    url = _norm_url(base_url)
    if not url:
        return none
    for r in load_vendors(CATALOG_PATH):
        if r["agent"] == agent and _norm_url(r["base_url"]) == url and r.get("efforts"):
            return _support(r["id"], agent, r["efforts"], r.get("default_effort"))
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return none
    want = origin_of(base_url)
    for o in (raw.get("effort_origins") if isinstance(raw, dict) else None) or []:
        if o.get("agent") != agent or want is None or origin_of(o.get("origin", "")) != want:
            continue
        owner = str(o.get("origin"))
        if "models" not in o:
            return _support(owner, agent, o.get("efforts"), o.get("default"))
        key = _model_key(model)
        for rule in o["models"]:
            if key and key.startswith(_model_key(rule.get("prefix"))):
                return _support(
                    f"{owner} {rule.get('prefix')}", agent, rule.get("efforts"), rule.get("default")
                )
        return none
    return none


def presets() -> list[dict]:
    """旧版设置页的预设列表。`preset: false` 的行（官方 API Key：只作「连接」视图里某厂商的一种接入方式）不在其中。"""
    return [_preset(r) for r in load_vendors() if r.get("preset", True) is not False]


#: 不在目录里的接口（自定义）用的图标键；前端 `VendorIcon` 对表外 key 落到通用图标
GENERIC_ICON_KEY = "custom"


def _norm_url(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def icon_for(agent: str, base_url: str) -> str:
    """已保存接口 → 图标键：地址（忽略末尾斜杠与大小写）和执行器都对上目录某一行才用它的，否则通用。

    按地址而不是 id 对：接口 id 是用户起的名字的 slug（可能是任何东西），地址才是「这是哪家」的事实。"""
    url = _norm_url(base_url)
    if url:
        for r in load_vendors():
            if r["agent"] == agent and _norm_url(r["base_url"]) == url:
                return r["icon_key"]
    return GENERIC_ICON_KEY


# --------------------------------------------------------------------------
# 型号实时列表
# --------------------------------------------------------------------------

TIMEOUT_S = 5.0
CACHE_TTL_S = 24 * 3600
_MAX_MODELS = 300
_MAX_BODY = 2 * 1024 * 1024
_CACHE_LOCK = threading.Lock()

#: 稳定的原因码（界面按它查文案，`dialogs:settings.agents.endpoint.fetchReason.*`）
REASONS = (
    "no_key",
    "key_origin_mismatch",
    "insecure_url",
    "timeout",
    "unauthorized",
    "bad_response",
    "network",
)


def url_refusal(base_url: str) -> str | None:
    """带密钥的请求能不能发往这个地址 → None（可以）或原因码。

    只许 https；明文 http 只放本机回环与私网（实验室自建的模型服务器；判据只在 `netpolicy`：主机名要所有解析结果都在放行段），
    其余一律拒绝，免得密钥在网上裸奔。"""
    try:
        parts = urllib.parse.urlsplit((base_url or "").strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return "bad_response"
    scheme = parts.scheme.lower()
    if scheme == "https" and host:
        return None
    if scheme == "http" and host:
        return None if netpolicy.plain_http_allowed(host) else "insecure_url"
    return "bad_response"


def origin_of(url: str) -> tuple[str, str, int] | None:
    """(scheme, host, port)，默认端口归一、host 小写；解析不了 → None。"""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port or {"http": 80, "https": 443}.get(scheme, 0)
    except ValueError:
        return None
    if scheme not in ("http", "https") or not host:
        return None
    return scheme, host, port


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：密钥在请求头里，绝不替用户转交到另一个主机。"""

    handler_order = 400

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


def models_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    return base + ("/models" if base.endswith("/v1") else "/v1/models")


def _opener(*, direct: bool = False) -> urllib.request.OpenerDirector:
    """`direct=True`：不经任何代理（回环 http 用）。`build_opener` 默认装环境变量里的
    `ProxyHandler`——回环例外只核了 URL 的 host，真正的网络目的地却可能是 HTTP_PROXY，
    密钥会以明文交给代理。https 照旧可走代理（隧道里是 TLS）。"""
    if direct:
        opener = urllib.request.build_opener(
            tlstrust.https_handler(tlstrust.client_context()), urllib.request.ProxyHandler({})
        )
    else:
        opener = urllib.request.build_opener(tlstrust.https_handler(tlstrust.client_context()))
    opener.add_handler(_NoRedirect())
    return opener


def _parse_models(body: bytes) -> list[str]:
    data = json.loads(body.decode("utf-8"))
    items = data.get("data") if isinstance(data, dict) else None
    if items is None and isinstance(data, dict):
        items = data.get("models")
    if not isinstance(items, list):
        raise ValueError("no model list")
    out: list[str] = []
    for it in items:
        mid = it.get("id") if isinstance(it, dict) else it
        if isinstance(mid, str) and mid.strip() and mid.strip() not in out:
            out.append(mid.strip())
        if len(out) >= _MAX_MODELS:
            break
    return out


def _get_request(base_url: str, url: str, api_key: str) -> urllib.request.Request:
    """带密钥的 GET（型号清单 / 地址探测共用）。调用方已过 `url_refusal`；明文 http 钉 IP 失败抛 ValueError。"""
    extra: dict[str, str] = {}
    if urllib.parse.urlsplit(url).scheme.lower() == "http":
        # 明文 http（回环 / 私网）：把判定时解析出的 IP 钉进 URL 直连，`Host` 头保留原主机名（防 DNS 重绑定）
        url, host_header = netpolicy.pin_url(url)
        extra["Host"] = host_header
    from .. import __version__

    return urllib.request.Request(  # noqa: S310 - 调用方已限定 https / 回环或私网 http
        url,
        headers={
            **extra,
            # Anthropic 兼容网关认 x-api-key，OpenAI 系认 Bearer：两个都给，多给无副作用
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "Accept": "application/json",
            # 必须如实标出自己：urllib 默认的 `Python-urllib/3.x` 会被部分网关的 Cloudflare 当成爬虫直接 403
            # （OpenCode Go 回 `error code: 1010`），我们再把 403 读成「密钥不对」——用户填对了也连不上
            "User-Agent": f"{brand.PRODUCT_NAME}/{__version__}",
        },
    )


#: `api_root_fix` 的三种结论
ROOT_OK = "ok"  # 这个地址就是 API 根（或判不出要改）：不用改，记下核过
ROOT_UNKNOWN = "unknown"  # 联网失败 / 超时：这次判不了，下次再核


def _body_kind(body: bytes) -> str:
    """响应体是 `json` / `html`（网页）/ `other`。只看开头，不解析 HTML。"""
    head = body.lstrip()[:1]
    if head == b"<":
        return "html"
    try:
        json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "other"
    return "json"


def _probe_kind(base_url: str, url: str, api_key: str) -> str | None:
    """GET `url`（与型号清单同一套头 / opener / 超时 / 不跟随重定向）→ 响应体的 `_body_kind`；
    非 2xx 也看它的体（真 API 的 401 / 404 回的是 JSON 错误）。联网失败 → None。不抛。"""
    try:
        req = _get_request(base_url, url, api_key)
        direct = urllib.parse.urlsplit(base_url).scheme.lower() == "http"
        with _opener(direct=direct).open(req, timeout=TIMEOUT_S) as resp:
            body = resp.read(_MAX_BODY + 1)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(_MAX_BODY + 1)
        except OSError:
            return "other"
    except (OSError, ValueError):  # URLError / 超时 / 连接被拒 / 钉 IP 失败
        return None
    return _body_kind(body)


def api_root_fix(base_url: str, api_key: str) -> str:
    """OpenAI 系协议（Codex 注入、内置执行器的 openai-responses / openai-chat）在地址后**直接**拼 `/responses` /
    `/chat/completions`，所以地址必须是 API 根；型号清单（`models_url`）却会自动补 `/v1`——地址少写 `/v1` 时
    型号拿得到、一发请求就打到中转站的网站首页（TVD-J5QG：`/responses` 回 200 的 HTML）。

    → 改正后的地址（`{base}/v1`）| `ROOT_OK`（不用改）| `ROOT_UNKNOWN`（这次判不了）。**只在**
    `GET {base}/models` 回的是网页、而 `GET {base}/v1/models` 回的是 JSON（含 401 这类 JSON 错误）时才改：
    原地址是 JSON / 别的形状、`/v1` 那边也是网页，一律不动——不猜。密钥只发往同源（`/v1` 不换主机）。不抛。"""
    base = (base_url or "").strip().rstrip("/")
    key = (api_key or "").strip()
    if not base or not key or url_refusal(base) or base.lower().endswith("/v1"):
        return ROOT_OK
    here = _probe_kind(base, base + "/models", key)
    if here is None:
        return ROOT_UNKNOWN
    if here != "html":
        return ROOT_OK
    there = _probe_kind(base, base + "/v1/models", key)
    if there is None:
        return ROOT_UNKNOWN
    return base + "/v1" if there == "json" else ROOT_OK


_ANTHROPIC_SEGMENT = "anthropic"


def anthropic_entry_root(base_url: str) -> str | None:
    """地址的路径以 `/anthropic`（或 `/anthropic/v1`）结尾 = 服务商的 Anthropic 兼容入口（DeepSeek 的
    `https://api.deepseek.com/anthropic` 一类）→ 去掉这一段后的同主机根（`https://api.deepseek.com`）；不是 → None。
    协议顺序（`ai_probe.order`）与型号清单的换协议重试（`fetch_models`）共用这一个判据，不各写一份路径判断。"""
    try:
        parts = urllib.parse.urlsplit((base_url or "").strip())
    except ValueError:
        return None
    segments = [seg for seg in parts.path.split("/") if seg]
    if segments and segments[-1].lower() == "v1":
        segments = segments[:-1]
    if not segments or segments[-1].lower() != _ANTHROPIC_SEGMENT:
        return None
    rest = "/".join(segments[:-1])
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, ("/" + rest) if rest else "", "", "")
    )


def model_list_urls(base_url: str) -> list[str]:
    """取型号清单依次试的地址：原地址在前；Anthropic 兼容入口（见 `anthropic_entry_root`）自己常常没有清单，
    就再试它去掉 `/anthropic` 之后的同主机根（那里通常是 OpenAI 系的清单）。同源，密钥不换主机。"""
    urls = [models_url(base_url)]
    root = anthropic_entry_root(base_url)
    if root:
        urls.append(models_url(root))
    return urls


def _fetch_models_at(base_url: str, url: str, api_key: str) -> tuple[list[str] | None, str | None]:
    try:
        req = _get_request(base_url, url, api_key)
    except ValueError:
        return None, "insecure_url"
    try:
        direct = urllib.parse.urlsplit(base_url).scheme.lower() == "http"
        with _opener(direct=direct).open(req, timeout=TIMEOUT_S) as resp:
            body = resp.read(_MAX_BODY + 1)
        if len(body) > _MAX_BODY:
            return None, "bad_response"
        return _parse_models(body), None
    except urllib.error.HTTPError as exc:
        return None, "unauthorized" if exc.code in (401, 403) else "bad_response"
    except (TimeoutError, socket.timeout):
        return None, "timeout"
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return None, "timeout"
        return None, "network"
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None, "bad_response"
    except OSError:
        return None, "network"


def fetch_models(base_url: str, api_key: str) -> tuple[list[str] | None, str | None]:
    """→ (型号列表, None) 或 (None, 原因码)。不抛。

    原地址取不到时，Anthropic 兼容入口再换同主机的根试一次（`model_list_urls`）；都不行就报第一个**有信息量**的原因
    （「服务商返回的内容看不懂」排在 Key 被拒 / 超时 / 连不上之后：那几条说明地址是通的）。"""
    base_url = (base_url or "").strip()
    api_key = (api_key or "").strip()
    if not base_url or not api_key:
        return None, "no_key"
    refusal = url_refusal(base_url)
    if refusal:
        return None, refusal
    reasons: list[str] = []
    for url in model_list_urls(base_url):
        models, reason = _fetch_models_at(base_url, url, api_key)
        if models is not None:
            return models, None
        reasons.append(reason or "bad_response")
    return None, next((r for r in reasons if r != "bad_response"), "bad_response")


def _fingerprint(api_key: str) -> str:
    """缓存键里区分「换了 key」用的短指纹（落盘，所以不用裸哈希：PBKDF2 让拿到缓存文件的人没法廉价地离线验证猜测的 key）。"""
    return hashlib.pbkdf2_hmac(
        "sha256", api_key.encode("utf-8"), b"tavotto-ai-models-cache", 20_000
    ).hex()[:12]


def _cache_path() -> Path:
    return config.data_dir() / "ai_models_cache.json"


def _cache_key(pid: str, base_url: str, api_key: str) -> str:
    return f"{pid}|{base_url.strip().rstrip('/')}|{_fingerprint(api_key)}"


def _read_cache() -> dict:
    try:
        raw = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_cache(cache: dict) -> None:
    path = _cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ai_models_cache.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        log.warning("型号缓存写不进去，下次重新获取")


def live_models(pid: str, base_url: str, api_key: str, *, refresh: bool = False) -> dict:
    """→ `{"models": [...], "source": "live"|"cache"|"none", "reason": 原因码|None}`。永不抛。

    `source == "none"` 时 `models` 为空——由调用方退回 `models_hint` / 用户手填的列表。"""
    api_key = (api_key or "").strip()
    if not (base_url or "").strip() or not api_key:
        return {"models": [], "source": "none", "reason": "no_key"}
    refusal = url_refusal(base_url)
    if refusal:
        return {"models": [], "source": "none", "reason": refusal}
    key = _cache_key(pid, base_url, api_key)
    now = time.time()
    if not refresh:
        with _CACHE_LOCK:
            hit = _read_cache().get(key)
        if (
            isinstance(hit, dict)
            and isinstance(hit.get("models"), list)
            and isinstance(hit.get("ts"), (int, float))
            and 0 <= now - hit["ts"] < CACHE_TTL_S
        ):
            return {"models": list(hit["models"]), "source": "cache", "reason": None}
    models, reason = fetch_models(base_url, api_key)
    if models is None:
        log.info("型号列表获取失败: endpoint=%s reason=%s", pid, reason)
        return {"models": [], "source": "none", "reason": reason}
    with _CACHE_LOCK:
        cache = {
            k: v
            for k, v in _read_cache().items()
            if isinstance(v, dict)
            and isinstance(v.get("ts"), (int, float))
            and now - v["ts"] < CACHE_TTL_S
        }
        cache[key] = {"ts": now, "models": models}
        _write_cache(cache)
    return {"models": models, "source": "live", "reason": None}
