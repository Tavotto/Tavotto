"""「连接」视图：在 `ai.providers[]` 与两家 CLI 的官方登录态之上，给界面一份「我连了哪些 AI」的统一说法。

界面不讲「执行器 / CLI / agent」，只讲「连接 AI」（用户裁决 2026-10-23）。所以这里把底下的三种来源摊平成两张表：

* `vendors()`：能连的**厂商**（设置页 / 连接弹窗的列表），每家一条，怎么接入放在 `methods`：订阅登录（`<厂商>:login`，对应 CLI 的官方登录）、
  账号登录（`<provider>:oauth`，client_id 配了才出现）、API Key（`<catalog_id>:key`，由 `ai_catalog.json` 的行生成）。同一家的 Claude 行与 Codex 行
  按 `brand` 合成一个 Key 方式；目录行上的 `vendor` 把几个方式并进同一厂商（OpenAI = ChatGPT 订阅 + 官方 API Key；Claude = Claude 订阅 + Anthropic 官方 API Key；
  Kimi = 开放平台 Key + Kimi Code 会员 Key；百炼 = 按量 Key + Coding Plan；MiniMax（国内）= 账号登录 + API Key）。不跨 region 合并；
* `connections()`：已连接 / 需要重新登录的连接（模型选择器的一级）。订阅类 = 每个 CLI 的官方登录态（`sub:codex` / `sub:claude`）；
  Key 类 = 每条 provider 记录（一条一个连接，多条可同时连着，不再要求「每家族只激活一个」）；账号登录类 = `auth: "oauth"` 的记录。

**不迁移存储**：沿用 `ai.providers[]` 与 `ai.active_provider`（后者只作旧字段兼容，这里的解析不看它）。

**路由**（`route_for`，接口约定「路由」一节）：订阅 → 对应 CLI；Key / 自带 OAuth 凭据的连接默认用内置执行器。
显式 `ai.builtin_default=false` 保留 CLI 偏好；内置无法接入时仍在派发前退回可用的 CLI，不在执行中切换。
运维开关 `TAVOTTO_AI_BUILTIN=0|1` 强制；默认切换由维护者在 2026-10-26 授权（ADR 0147）。

依赖方向 `ai_agents ← ai_providers ← ai_connections ← ai_bridge`；谁家 CLI 可用由调用方把 `agents[]` 的探测结论传进来
（`ai_bridge.resolve_connection` 是带探测结论的入口，这里**不** import `ai_bridge`，免得成环）。纯标准库。
"""

from __future__ import annotations

import os
import re

from . import (
    ai_agents,
    ai_attachments,
    ai_catalog,
    ai_oauth,
    ai_probe,
    ai_providers,
    config,
    hosted_ai,
    netpolicy,
    siwc_store,
)
from .agent_runner import siwc_wire
from .agent_runner.wires import check_base_url

#: 订阅类连接 id → (内部 agent, 厂商 id, 显示名（产品名，不翻译）, logo 键)
SUBSCRIPTIONS: dict[str, tuple[str, str, str, str]] = {
    "sub:codex": ("codex", "openai", "ChatGPT", "openai"),
    "sub:claude": ("claude", "anthropic", "Claude", "anthropic"),
}

#: 账号登录（OAuth）的 provider → 它并入的厂商 id（同一家的 API Key 厂商）；表外的 provider 自成一个厂商
_OAUTH_VENDOR = {"minimax": "minimax"}

ROUTE_BUILTIN = "builtin"
HOSTED_METHOD_ID = f"{hosted_ai.PROVIDER_ID}:hosted"
#: Sign in with ChatGPT（ADR 0209）：连接 id 与它在 OpenAI 一家里的接入方式 id
SIWC_ID = ai_providers.SIWC_CONNECTION_ID
SIWC_METHOD = "openai:siwc"
SIWC_VENDOR = "openai"
ENV_BUILTIN = "TAVOTTO_AI_BUILTIN"

#: 保存连接时对 Key 的形状要求：可打印 ASCII、无空白（Key 会进 HTTP 头与环境变量，换行 / 空格都是注入面）
_KEY_RE = re.compile(r"[\x21-\x7e]{1,4096}")
_MODEL_MAX = 200
#: `POST /api/ai/connections` 的 `models` 列表最多收几项
_MODELS_MAX = 50

#: 内置循环支持的线上协议 → 内部家族（自定义厂商用）。chat 记录的家族是 openai（= codex），但**只走内置**（`ai_providers.builtin_only`）
_WIRE_AGENT = {"anthropic": "claude", "openai-responses": "codex", "openai-chat": "codex"}
#: 保存请求里 `wire` 的取值：缺省 / `"auto"` = 探测；其余是协议名（也要探测，见 `add_connection`）
WIRE_AUTO = "auto"


class ConnectionRefused(Exception):
    """连接层的明确拒绝：稳定 `code` + `params` + HTTP 状态（app 层转成 JSON）。"""

    def __init__(self, code: str, params: dict | None = None, status: int = 400):
        super().__init__(code)
        self.code = code
        self.params = params or {}
        self.status = status


def _invalid(reason: str) -> ConnectionRefused:
    return ConnectionRefused("endpoint_invalid", {"reason": reason}, 400)


# --------------------------------------------------------------------------- 厂商目录
def _groups() -> dict[str, list[dict]]:
    """目录行按 `brand` 合并成「一家」：{厂商 id: [行…]}，Claude（Anthropic Messages）行在前。
    官方登录行（`base_url` 为空）不进来——那是订阅类；`custom` 区域的两行合成一家 `custom`。"""
    by_brand: dict[str, list[dict]] = {}
    for row in ai_catalog.load_vendors():
        if row["region"] == "custom":
            key = "\0custom"
        elif not row["base_url"]:
            continue
        else:
            key = row["brand"]
        by_brand.setdefault(key, []).append(row)
    out: dict[str, list[dict]] = {}
    for key, rows in by_brand.items():
        rows = sorted(
            rows, key=lambda r: r["agent"] != "claude"
        )  # 稳定排序：首选 wire = Anthropic Messages
        out["custom" if key == "\0custom" else rows[0]["id"]] = rows
    return out


def locale_region() -> str:
    """系统语言给的排序提示：中文系统 → `cn`（国内厂商在前），其余 `global`。前端取自己的界面语言为准。"""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = (os.environ.get(var) or "").lower()
        if val:
            return "cn" if val.startswith("zh") else "global"
    try:
        if os.name == "nt":
            import ctypes
            import locale

            lang = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())  # type: ignore[attr-defined]
        else:
            import locale

            lang = locale.getlocale()[0]
    except Exception:  # noqa: BLE001 - 取不到就当 global，前端自己有语言
        lang = None
    return "cn" if (lang or "").lower().startswith("zh") else "global"


def _method_vendor(mid: str, groups: dict[str, list[dict]] | None = None) -> str:
    """Key 接入方式（目录行分组的首选行 id）→ 它所属的厂商 id：行上声明了 `vendor` 就并入那一家，否则自成一家。"""
    if mid == "custom":
        return "custom"
    rows = (groups or _groups())[mid]
    return rows[0].get("vendor") or mid


def _match_method(agent: str, base_url: str) -> str | None:
    """已存记录 → Key 接入方式 id：地址（忽略末尾斜杠与大小写）和家族都对上目录某一行才算（与 `ai_catalog.icon_for` 同判据）。"""
    url = (base_url or "").strip().rstrip("/").lower()
    if not url:
        return None
    for mid, rows in _groups().items():
        for r in rows:
            if r["agent"] == agent and r["base_url"].strip().rstrip("/").lower() == url:
                return mid
    return None


def _oauth_vendor_id(provider: str) -> str:
    return _OAUTH_VENDOR.get(provider, provider)


def _oauth_connection_id(provider: str) -> str:
    """账号登录连接的 id（= `ai_oauth` 写下的那条 provider 记录的 id）。"""
    return f"{provider}-oauth"


def vendors(agents_info: dict[str, dict]) -> list[dict]:
    """能连的**厂商**，每家一条，接入方式放在 `methods`（订阅 / 账号登录在前，API Key 在后；见模块说明）。

    旧字段保留：`connect` = 首选方式（`methods[0].kind`）、`key_url` / `key_hint_key` / `needs_base_url` 取自第一个 Key 方式、
    `available` = 任一方式可用。`agents_info` = `capabilities()["agents"]` 按 id 索引（login 方式的 `available` 看对应 CLI 装没装）。"""
    groups = _groups()
    by_vendor: dict[str, dict] = {}
    keys: dict[str, list[dict]] = {}
    lead: dict[str, list[dict]] = {}
    for mid, rows in groups.items():
        vid = _method_vendor(mid, groups)
        first = rows[0]
        if vid not in by_vendor:
            # 厂商的显示名：行上的 `vendor_label`（合并后的厂商名，如 Claude / Kimi），否则品牌名；i18n 键同理
            named = bool(first.get("vendor_label"))
            by_vendor[vid] = {
                "id": vid,
                "label": first["vendor_label"]
                if named
                else ("Custom" if vid == "custom" else first["brand"]),
                "label_key": (first.get("vendor_label_key") if named else first["label_key"])
                if vid != "custom"
                else None,
                "logo": first["icon_key"],
                "region": first["region"],
            }
        method = {
            "id": f"{mid}:key",
            "kind": "key",
            "label_key": first.get("method_key") or "method.apiKey",
            "catalog_id": mid,
            "available": True,
        }
        if first["key_url"]:
            method["key_url"] = first["key_url"]
        if first.get("key_hint_key"):
            method["key_hint_key"] = first["key_hint_key"]
        if mid == "custom":
            method["needs_base_url"] = True
        keys.setdefault(vid, []).append(method)
    siwc_on = siwc_wire.enabled()
    if siwc_on:
        # 「Continue with ChatGPT」是 OpenAI 一家的首选方式；不依赖任何 CLI（ADR 0209 §五）
        lead.setdefault(SIWC_VENDOR, []).append(
            {
                "id": SIWC_METHOD,
                "kind": "siwc",
                "label_key": "method.chatgptPlan",
                "connection_id": SIWC_ID,
                "available": builtin_forced() is not False,
            }
        )
    for cid, (agent_id, vid, label, logo) in SUBSCRIPTIONS.items():
        by_vendor.setdefault(
            vid,
            {"id": vid, "label": label, "label_key": None, "logo": logo, "region": "global"},
        )
        installed = bool((agents_info.get(agent_id) or {}).get("installed"))
        if vid == SIWC_VENDOR and _hide_codex_login():
            continue  # 有了 SIWC：ChatGPT 订阅一律走「Continue with ChatGPT」，老用户也直接切换（用户 2026-11-25 裁决）；失败时选过 Codex 的除外
        lead.setdefault(vid, []).append(
            {
                "id": f"{vid}:login",
                "kind": "login",
                "label_key": "method.subscription",
                "agent": agent_id,
                "connection_id": cid,
                "available": installed,
            }
        )
    for provider, spec in ai_oauth.available().items():
        if not spec.get("oauth_available"):
            continue  # client_id 没配：入口不出现
        vid = _oauth_vendor_id(provider)
        by_vendor.setdefault(
            vid,
            {
                "id": vid,
                "label": spec["label"],
                "label_key": None,
                "logo": provider,
                "region": spec["default_region"]
                if spec["default_region"] in ("cn", "global")
                else "global",
            },
        )
        lead.setdefault(vid, []).append(
            {
                "id": f"{provider}:oauth",
                "kind": "oauth",
                "label_key": "method.account",
                "connection_id": _oauth_connection_id(provider),
                "available": True,
            }
        )
    out: list[dict] = []
    for vid, v in by_vendor.items():
        methods = [*lead.get(vid, []), *keys.get(vid, [])]
        first_key = next((m for m in methods if m["kind"] == "key"), None)
        v = {**v, "connect": methods[0]["kind"], "available": any(m["available"] for m in methods)}
        for k in ("key_url", "key_hint_key", "needs_base_url"):
            if first_key and k in first_key:
                v[k] = first_key[k]
        v["methods"] = methods
        out.append(v)
    cn = [v for v in out if v["region"] == "cn"]
    login_global = [
        v for v in out if v["region"] == "global" and v["methods"][0]["kind"] in ("login", "siwc")
    ]
    other_global = [v for v in out if v["region"] == "global" and v not in login_global]
    custom = [v for v in out if v["region"] == "custom"]
    hosted = _hosted_vendor()
    lead_hosted = [hosted] if hosted is not None else []
    if locale_region() == "cn":
        return [*lead_hosted, *cn, *login_global, *other_global, *custom]
    return [*lead_hosted, *login_global, *other_global, *cn, *custom]


# --------------------------------------------------------------------------- 路由
#: 用户在 ChatGPT 登录失败的选择题里点了「改用 Codex 登录」（维护者 2026-11-25「失败时给选择题」）：之后这台机器一直列出 Codex 登录
#: 与 `sub:codex` 连接——否则 SIWC 开着时它们被藏起来（老用户直接切换），登完了也看不到
CODEX_FALLBACK_KEY = "siwc_codex_fallback"


def codex_fallback() -> bool:
    return config.ai_settings().get(CODEX_FALLBACK_KEY) is True


def set_codex_fallback() -> None:
    config.set_ai_settings({CODEX_FALLBACK_KEY: True})


def _hide_codex_login() -> bool:
    """SIWC 开着、且用户没在失败选择题里选过 Codex：OpenAI 一家不列 Codex 登录、不出 `sub:codex` 行。"""
    return siwc_wire.enabled() and not codex_fallback()


def builtin_forced() -> bool | None:
    """`TAVOTTO_AI_BUILTIN=1` → True（强制内置），`=0` → False（强制不用），其余 None。"""
    val = (os.environ.get(ENV_BUILTIN) or "").strip()
    return {"1": True, "0": False}.get(val)


def builtin_default() -> bool:
    return config.ai_settings().get("builtin_default", True) is not False


def _cli_present(agents_info: dict[str, dict], agent: str) -> bool:
    """CLI 装了且启用（不看它自己有没有官方登录）：用于自带凭据的连接——凭据由我们注入，与官方登录态无关。"""
    info = agents_info.get(agent) or {}
    return bool(info.get("installed") and info.get("enabled"))


def _cli_usable(agents_info: dict[str, dict], agent: str) -> bool:
    return bool((agents_info.get(agent) or {}).get("usable"))


def route_for(rec: dict, agents_info: dict[str, dict]) -> tuple[str | None, str | None]:
    """一条 provider 记录这次走哪条路 → `(route, 原因码)`；走不通 → `(None, 原因码)`。

    route ∈ `cli:codex` / `cli:claude` / `builtin`。"""
    if hosted_ai.is_hosted(rec):
        # Tavotto Agent（内置 AI）：只有内置循环这一条路（密钥是网关的任务通行证，CLI 注入不了）；强制关内置就是走不通
        if builtin_forced() is False or ai_providers.builtin_conn(rec) is None:
            return None, "builtin_unavailable"
        return ROUTE_BUILTIN, None
    agent = str(rec.get("agent") or "")
    if ai_providers.builtin_only(rec):
        # Chat Completions 的记录 Codex 不认、注入不了：三个 CLI 出口（强制 CLI / 偏好 CLI / 内置走不通退回 CLI）一律关死，
        # 只有内置循环。`ai.builtin_default=false` 只是偏好，对它不适用（它没有别的路）；强制关内置（`=0`）就是走不通
        if builtin_forced() is False:
            return None, ai_providers.BUILTIN_ONLY
        if ai_providers.builtin_conn(rec) is not None:
            return ROUTE_BUILTIN, None
        why = _why_not_builtin(rec)
        return None, (ai_providers.BUILTIN_ONLY if why == "cli_unavailable" else why)
    # 自带凭据的账号登录（令牌由我们注入）不看 CLI 自己有没有官方登录；Key 类沿用 CLI「可派活」的判据
    cli = (
        _cli_present(agents_info, agent)
        if rec.get("auth") == "oauth"
        else _cli_usable(agents_info, agent)
    )
    cli_route = f"cli:{agent}"
    viable = ai_providers.builtin_conn(rec) is not None
    forced = builtin_forced()
    if forced is True:
        return (ROUTE_BUILTIN, None) if viable else (None, "builtin_unavailable")
    if forced is False:
        return (cli_route, None) if cli else (None, "cli_unavailable")
    if cli and not builtin_default():
        return cli_route, None
    if viable:
        return ROUTE_BUILTIN, None
    if cli:  # 内置走不通（例如明文 http 网关）但 CLI 可用：退回 CLI
        return cli_route, None
    return None, _why_not_builtin(rec)


def _why_not_builtin(rec: dict) -> str:
    """内置循环用不了这条记录、又没有 CLI 兜底时，给界面一个稳定原因码。"""
    if not (str(rec.get("default_model") or "").strip() or rec.get("models")):
        return "no_model"
    bad = check_base_url(str(rec.get("base_url") or ""))
    return bad or "cli_unavailable"


# --------------------------------------------------------------------------- 连接视图
def _vendor_for_record(rec: dict) -> tuple[str, str]:
    """provider 记录 → (厂商 id, 接入方式 id)。"""
    if rec.get("auth") == "oauth":
        provider = (rec.get("oauth") or {}).get("provider")
        if not provider:
            return "custom", "custom:key"
        return _oauth_vendor_id(str(provider)), f"{provider}:oauth"
    mid = _match_method(str(rec.get("agent") or ""), str(rec.get("base_url") or ""))
    if mid is None:
        return "custom", "custom:key"
    return _method_vendor(mid), f"{mid}:key"


def _row_icon(method_id: str) -> str | None:
    mid = method_id[: -len(":key")] if method_id.endswith(":key") else None
    rows = _groups().get(mid) if mid else None
    return rows[0]["icon_key"] if rows else None


def _details(models: list[str]) -> list[dict]:
    return [{"id": m} for m in models]


def _subscription_connections(agents_info: dict[str, dict]) -> list[dict]:
    out = []
    for cid, (agent_id, vid, label, logo) in SUBSCRIPTIONS.items():
        if vid == SIWC_VENDOR and _hide_codex_login():
            continue  # 同上：Codex 登录那一行不再列（`resolve_connection("sub:codex")` 仍认，已发出的旧请求不至于 404）
        info = agents_info.get(agent_id)
        if not info or not info.get("installed") or not info.get("enabled"):
            continue
        agent = ai_agents.get_agent(agent_id)
        caps = agent.model_capabilities() if agent else ai_agents.ModelCapabilities()
        state = (
            "needs_auth"
            if (info.get("diagnostics") or {}).get("readiness") == "needs_auth"
            else "ready"
        )
        models = list(caps.models)
        details = [
            {"id": d.id, **({"display_name": d.display_name} if d.display_name else {})}
            for d in caps.model_details
        ] or _details(models)
        out.append(
            {
                "id": cid,
                "vendor": vid,
                "label": label,
                "logo": logo,
                "state": state,
                "models": models,
                "model_details": details,
                **({"no_vision": nv} if (nv := ai_attachments.text_only_models(models)) else {}),
                "default_model": caps.default_model,
                "efforts": list(caps.efforts) if agent and agent.supports_effort_selection else [],
                "default_effort": caps.default_effort,
                "route": f"cli:{agent_id}",
                "method": f"{vid}:login",
                # 背后那份 CLI 比它的模型清单旧时怎么更新（`ai_bridge.cli_update_plan`，capabilities 里算好的同一份）
                "cli_update": info.get("cli_update"),
            }
        )
    return out


def _hosted_connection() -> dict | None:
    """「Tavotto Agent」（内置 AI，ADR 0200）：只在 `hosted_ai.available()` 且没被强制关内置时出现；不落盘、没有 Key、型号固定。"""
    rec = hosted_ai.virtual_record()
    if rec is None or builtin_forced() is False:
        return None
    return {
        "id": hosted_ai.PROVIDER_ID,
        "vendor": hosted_ai.PROVIDER_ID,
        "label": rec["label"],
        "logo": hosted_ai.PROVIDER_ID,
        "state": "ready",
        # 不列型号：界面只显示产品名，不出现内部型号 `tavotto-auto`（型号清单为空 = 选中即切换连接，没有第二级）
        "models": [],
        "model_details": [],
        "default_model": None,
        "efforts": [],
        "default_effort": None,
        "route": ROUTE_BUILTIN,
        "method": HOSTED_METHOD_ID,
        "protocol": "anthropic",
        "protocol_checked": False,
        "hosted": True,
    }


def _hosted_vendor() -> dict | None:
    """连接弹窗里的一行：没有 Key 表单、一句话说明，点它 = 选用这条连接。"""
    conn = _hosted_connection()
    if conn is None:
        if hosted_ai.upsell() and builtin_forced() is not False:
            return _hosted_upsell_vendor()
        return None
    return {
        "id": hosted_ai.PROVIDER_ID,
        "label": conn["label"],
        "label_key": None,
        "logo": hosted_ai.PROVIDER_ID,
        "region": "global",
        "connect": "hosted",
        "available": True,
        "methods": [
            {
                "id": HOSTED_METHOD_ID,
                "kind": "hosted",
                "label_key": "method.hosted",
                "connection_id": hosted_ai.PROVIDER_ID,
                "available": True,
            }
        ],
    }


def _hosted_upsell_vendor() -> dict:
    """没有授权时的「开通入口」（ADR 0200 §一 修订，2026-12-07）：只是一行展示——`locked`、`available: False`，**没有对应的连接**
    （`connections()` 里不会有它），所以执行器路由 / 数据出图 auto / 修复 auto 都碰不到；点它只是打开 Pro 页。"""
    return {
        "id": hosted_ai.PROVIDER_ID,
        "label": hosted_ai.label(),
        "label_key": None,
        "logo": hosted_ai.PROVIDER_ID,
        "region": "global",
        "connect": "hosted",
        "available": False,
        "locked": True,
        "methods": [
            {
                "id": HOSTED_METHOD_ID,
                "kind": "hosted",
                "label_key": "method.hosted",
                "connection_id": hosted_ai.PROVIDER_ID,
                "available": False,
                "locked": True,
            }
        ],
    }


def _siwc_connections() -> list[dict]:
    """SIWC 连接（开关开、且有当前账号才有一行）。只读本地存储，**不联网**（型号是登录时缓存的那份）。"""
    if not siwc_wire.enabled():
        return []
    st = siwc_store.public_status()
    if not st.get("has_account"):
        return []
    models = [m["id"] for m in st.get("models") or []]
    details = [
        {
            "id": m["id"],
            "efforts": list(m.get("efforts") or []),
            "default_effort": m.get("default_effort"),
            **({"display_name": m["display_name"]} if m.get("display_name") else {}),
        }
        for m in st.get("models") or []
    ]
    error = None
    if not st.get("signed_in"):
        state = "needs_auth"
    elif not st.get("plan_usage_enabled"):
        state, error = "error", "plan_usage_disabled"
    elif builtin_forced() is False:
        state, error = "error", "builtin_unavailable"
    elif not models:
        state, error = "error", "no_model"
    else:
        state = "ready"
    conn = {
        "id": SIWC_ID,
        "vendor": SIWC_VENDOR,
        "label": "ChatGPT",
        "logo": "openai",
        "state": state,
        "models": models,
        "model_details": details,
        **({"no_vision": nv} if (nv := ai_attachments.text_only_models(models)) else {}),
        "default_model": models[0] if models else None,
        "efforts": details[0]["efforts"]
        if details
        else [],  # 默认型号的档位（每个型号的在 model_details）
        "default_effort": details[0]["default_effort"] if details else None,
        "route": ROUTE_BUILTIN,
        "method": SIWC_METHOD,
        "account_email": st.get("email") or "",
    }
    if error:
        conn["error"] = error
    return [conn]


def _key_connection(
    rec: dict,
    agents_info: dict[str, dict],
    vindex: dict[str, dict],
    transient_error: str | None = None,
) -> dict:
    vid, method = _vendor_for_record(rec)
    vendor = vindex.get(vid) or {}
    vlabel = vendor.get("label") or "Custom"
    logo = _row_icon(method) or vendor.get("logo") or ai_catalog.GENERIC_ICON_KEY
    if rec.get("auth") != "oauth" and vid in {v for _a, v, _l, _g in SUBSCRIPTIONS.values()}:
        vlabel += (
            " API"  # 同一厂商还有订阅登录（OpenAI / Claude）：官方 Key 连接的名字要和订阅那条分得开
        )
    route, why = route_for(rec, agents_info)
    models = [str(m) for m in (rec.get("models") or [])]
    default_model = str(rec.get("default_model") or "").strip() or (models[0] if models else None)
    error = None
    if ai_providers.incompatibility(rec):
        error = ai_providers.incompatibility(rec)
    elif rec.get("auth") == "oauth":
        signed_in = bool((rec.get("oauth") or {}).get("access"))
        if not signed_in:
            error = "needs_auth"
        elif route is None:
            error = why
    elif not str(rec.get("api_key") or "").strip():
        error = "needs_auth"
    elif transient_error or rec.get("last_error"):
        error = transient_error or rec.get("last_error")
    elif route is None:
        error = why
    elif route == ROUTE_BUILTIN and not default_model:
        error = "no_model"
    state = "ready" if error is None else ("needs_auth" if error == "needs_auth" else "error")
    agent_id = str(rec.get("agent") or "")
    efforts = []
    default_effort = None
    details = _details(models)
    if route == "cli:codex":
        info = agents_info.get(agent_id) or {}
        efforts, default_effort = list(info.get("efforts") or []), info.get("default_effort")
    elif route == ROUTE_BUILTIN:
        # 内置执行器：只给目录确认支持的档位；第三方网关不确定就不给（宁可不显示，也不发对方不认的字段）
        base = str(rec.get("base_url") or "")
        resolver = ai_providers.EffortResolver(agent_id, base)
        support = resolver.support(default_model)
        efforts, default_effort = support["efforts"], support["default"]
        # 档位按型号定：每个型号自己带 `efforts` / `default_effort`（不支持的型号为空，前端就不显示）
        details = []
        for m in models:
            sup = resolver.support(m)
            details.append({"id": m, "efforts": sup["efforts"], "default_effort": sup["default"]})
    conn = {
        "id": rec["id"],
        "vendor": vid,
        "label": vlabel,
        "logo": logo,
        "state": state,
        "models": models,
        "model_details": details,
        **({"no_vision": nv} if (nv := ai_attachments.text_only_models(models)) else {}),
        "default_model": default_model,
        "efforts": efforts,
        "default_effort": default_effort,
        # 只走内置的记录（chat）绝不显示成 cli:codex
        "route": route or (ROUTE_BUILTIN if ai_providers.builtin_only(rec) else f"cli:{agent_id}"),
        "method": method,
        # 内置循环说的协议；`protocol_checked` = 保存 / 重新检查时真发过对话请求、地址与型号至今没变
        "protocol": ai_providers.protocol_of(rec),
        "protocol_checked": bool(rec.get("protocol_ok")),
    }
    if error and state == "error":
        conn["error"] = error
        if error == ai_providers.ENDPOINT_UNUSABLE and rec.get("probe_reason"):
            conn["error_reason"] = rec["probe_reason"]  # ai_probe.REASONS 里的失败原因（闭集）
    if netpolicy.is_insecure_lan(str(rec.get("base_url") or "")):
        conn["insecure_lan"] = True  # 明文 http 的局域网网关：前端据此提示「这个地址不加密」
    return conn


def connections(
    agents_info: dict[str, dict], *, transient: dict[str, str] | None = None
) -> list[dict]:
    """已连接 / 需要重新登录的连接，订阅类在前。`transient` = `{连接 id: 原因码}`：刚保存时试取型号清单失败的那一次（不落盘）。"""
    out = [*_siwc_connections(), *_subscription_connections(agents_info)]
    hosted = _hosted_connection()
    if hosted is not None:
        out.append(hosted)
    vindex = {v["id"]: v for v in vendors(agents_info)}
    keys = []
    for rec in ai_providers.list_providers():
        # 没有地址的旧记录（官方 Key 留给 CLI 自己的登录态）不是一个可独立连着的 AI：不进连接视图
        if rec.get("auth") != "oauth" and not str(rec.get("base_url") or "").strip():
            continue
        keys.append(_key_connection(rec, agents_info, vindex, (transient or {}).get(rec["id"])))
    # 同厂商多条：显示名带上区分（用户起的名字 / 密钥尾四位）
    by_vendor: dict[str, int] = {}
    for c in keys:
        by_vendor[c["vendor"]] = by_vendor.get(c["vendor"], 0) + 1
    recs = {r["id"]: r for r in ai_providers.list_providers()}
    for c in keys:
        if by_vendor[c["vendor"]] > 1:
            rec = recs[c["id"]]
            name = str(rec.get("label") or "").strip()
            tail = ai_providers.public(rec).get("key_hint") or ""
            extra = name if name and name != c["label"] else tail
            if extra:
                c["label"] = f"{c['label']} · {extra}"
    return out + keys


# --------------------------------------------------------------------------- 解析（改图 / 修复请求用）
def resolve_connection(cid: str, agents_info: dict[str, dict]) -> tuple[str, dict | None]:
    """连接 id → `(agent_id, endpoint 记录 | None)`。订阅类 → `(codex|claude, None)`（None = 官方登录态）；
    Key / 账号登录类 → 路由决定的 `(codex|claude|builtin, 那一条记录)`。

    **直接解析到那条 provider，不看 `ai.active_provider`**（那只作旧字段兼容）。找不到 → `ConnectionRefused("connection_not_found")`；
    走不通 → `ai_agent_not_usable`。"""
    if cid in SUBSCRIPTIONS:
        return SUBSCRIPTIONS[cid][0], None
    if cid == SIWC_ID:
        # 只走内置；永不 cli:codex（Codex 拿不到这个令牌）。没登录 / 没许可额度：照样解析，起跑前由 `ai_bridge.run` 给出确切的拒绝
        if not siwc_wire.enabled():
            raise ConnectionRefused("connection_not_found", {}, 404)
        if builtin_forced() is False:
            raise ConnectionRefused(
                "ai_agent_not_usable",
                {"agent": ai_agents.BUILTIN_ID, "reason": ai_providers.BUILTIN_ONLY},
                409,
            )
        rec = ai_providers.siwc_record()
        return ai_agents.BUILTIN_ID, rec or {"id": SIWC_ID}
    rec = ai_providers.lookup(cid) if isinstance(cid, str) else None
    if rec is None:
        raise ConnectionRefused("connection_not_found", {}, 404)
    route, _why = route_for(rec, agents_info)
    if route is None:
        params = {"agent": str(rec.get("agent") or "")}
        if _why == ai_providers.BUILTIN_ONLY:
            params["reason"] = _why  # 只走内置的连接被强制关内置：前端据此说「这条连接只能用内置」
        raise ConnectionRefused("ai_agent_not_usable", params, 409)
    return (ai_agents.BUILTIN_ID if route == ROUTE_BUILTIN else route.split(":", 1)[1]), rec


def key_connections(*, refresh: bool = False):
    """内置循环能直接用的连接（Key 或账号登录，最后是 SIWC）逐个给出 → `builtin_conn` 形状（带 `provider_id`），顺序与 `first_key_connection` 一致：旧版「选中」的接口排在前。
    `refresh` 的语义见 `first_key_connection`；`False` 绝不联网。"""
    recs = ai_providers.list_providers()
    active = {v for v in (config.ai_settings().get("active_provider") or {}).values() if v}
    for rec in sorted(recs, key=lambda r: r.get("id") not in active):
        if rec.get("last_error") == "unauthorized":
            continue  # 保存时就被服务商拒绝的密钥：不挑它去修复（会反复认证失败）；全被拒 = None，由 CLI 兜底 / 给「密钥无效」结论
        if rec.get("last_error") == ai_providers.ENDPOINT_UNUSABLE and rec.get(
            "probe_reason"
        ) not in (
            "quota",
            "network",
        ):
            continue  # 保存时每种协议都试过、对话都不通：同理不挑它（额度 / 网络是暂时性的，不挡）
        if ai_providers.builtin_conn(rec) is None:
            continue
        if refresh and rec.get("auth") == "oauth":
            try:
                rec = ai_oauth.ensure_fresh(rec) or rec
            except ai_oauth.NeedsLogin:
                continue
        elif refresh:
            # 真要开跑：地址少写了 `/v1` 的先改正（`ai_providers.ensure_api_root`，每个地址只联网一次）
            rec = ai_providers.ensure_api_root(rec) or rec
        conn = ai_providers.builtin_conn(rec)
        if conn is not None:
            yield conn
    # Sign in with ChatGPT：与 Key 连接体验相同（用户 2026-11-25「SIWC 与 API 的体验完全相同」「要能够被其他功能调到」）——排在已存的 Key / 账号登录之后
    # （老用户的结论不变）；只登录了 ChatGPT 的用户就用它。`refresh=False` 只问「有没有」、不取令牌（`api_key` 为空）；`refresh=True` 拿不到令牌就不给
    siwc = ai_providers.builtin_conn(ai_providers.siwc_record())
    if siwc is not None:
        conn = ai_providers.siwc_conn_with_token(siwc) if refresh else siwc
        if conn is not None:
            yield conn


def first_key_connection(*, refresh: bool = False) -> dict | None:
    """AI 修复用：第一个内置循环能直接用的连接（Key 或账号登录）→ `builtin_conn` 形状；没有 = None。旧版「选中」的接口排在前（老用户结论不变）。

    `refresh=True`（真要开跑时）：账号登录的记录先 `ai_oauth.ensure_fresh`（联网，可能很慢），刷不动的跳过；
    `False`（只问「有没有」，capabilities 用）绝不联网。已知被服务商拒绝（`last_error: unauthorized`）的记录一律跳过。"""
    return next(key_connections(refresh=refresh), None)


def structured_cli_connections(caps: dict | None) -> tuple[list[tuple[dict, dict]], bool]:
    """订阅登录连接里「可用且适配器支持无工具单轮」的（按能力缓存 `caps` 里的顺序）→ `([(能力里的连接, {"kind": "cli", "agent", "model", "conn_id"})], 有没有因不支持被跳过的)`。
    型号 = 连接里已解析出的 `default_model`，没有就取它型号清单的第一项（适配器自己的目录顺序）；都没有 = 不支持（不写死型号名）。`caps` 为空 = 没有。不联网。"""
    out: list[tuple[dict, dict]] = []
    saw_unsupported = False
    for c in (caps or {}).get("connections") or []:
        sub = SUBSCRIPTIONS.get(c.get("id"))
        if sub is None or c.get("state") != "ready":
            continue
        agent = ai_agents.get_agent(sub[0])
        if agent is None or not agent.supports_structured():
            saw_unsupported = True
            continue
        model = str(c.get("default_model") or "").strip() or next(
            (str(m) for m in (c.get("models") or []) if m), ""
        )
        if not model:
            saw_unsupported = True
            continue
        out.append((c, {"kind": "cli", "agent": agent.id, "model": model, "conn_id": c["id"]}))
    return out, saw_unsupported


def display_of(
    provider_id: str | None, cli_agent: str | None, connections_view: list[dict]
) -> dict | None:
    """一条连接在「连接 AI」列表里的显示名与种类 → `{"label", "kind"}`（`kind` = `key` / `subscription`）；找不到 = None。
    `provider_id`：自己的 Key / 账号登录连接的 id；`cli_agent`：订阅登录（Codex → ChatGPT、Claude Code → Claude）。显示名不另写一份，取自连接视图。"""
    if provider_id:
        cid, kind = provider_id, "key"
    else:
        sub = next((k for k, v in SUBSCRIPTIONS.items() if v[0] == cli_agent), None)
        if sub is None:
            return None
        cid, kind = sub, "subscription"
    found = next((c for c in connections_view if c.get("id") == cid), None)
    label = str(found.get("label") or "") if found else ""
    return {"label": label, "kind": kind} if label else None


def builtin_usable() -> bool:
    """`require_usable("builtin")` 的判据：没被运维开关强制关掉，且有可用的 Key 连接。"""
    return builtin_forced() is not False and (
        first_key_connection() is not None or hosted_ai.available()
    )


# --------------------------------------------------------------------------- 写入口
def _key_method_id(body: dict) -> str:
    """请求里的 `method`（`<catalog_id>:key`）/ `vendor` → Key 接入方式 id（目录行分组的首选行 id）。
    `vendor` 可以是接入方式的 catalog_id（如 `kimi-code`；合并前的旧厂商 id `deepseek` / `kimi-code` / `dashscope-coding` 等就是它们）
    或厂商 id（取它的第一个 Key 方式，如 `openai` → `openai-api`）。订阅 / 账号登录方式不是 Key，旧版的 `chatgpt` / `claude` /
    `minimax-oauth` 同样一律 `unknown_vendor`。"""
    groups = _groups()
    method = body.get("method")
    if method is not None:
        if not isinstance(method, str) or not method.endswith(":key") or method[:-4] not in groups:
            raise _invalid("unknown_vendor")
        return method[:-4]
    vid = body.get("vendor")
    if not isinstance(vid, str):
        raise _invalid("unknown_vendor")
    if vid in groups:
        return vid
    for mid in groups:
        if _method_vendor(mid, groups) == vid:
            return mid
    raise _invalid("unknown_vendor")


def add_connection(body: object) -> tuple[str, str | None, dict | None]:
    """`POST /api/ai/connections`：保存一条 Key 连接 → `(连接 id, 试取型号清单失败的原因码|None, 探测摘要|None)`。

    保存前用 `live_models` 试取一次型号清单；失败也保存（调用方据返回的原因码给 state="error"）。**保存后再探测一次对话协议**
    （`ai_probe.detect`：每种协议一条带工具定义的最小请求，通的记下来；见 `_probe_and_store`），摘要见 `_probe_summary`。
    body：`{vendor, api_key, base_url?, model?, label?, wire?, id?}`——`custom` 必须给 `base_url`；`wire` 可选：缺省或 `"auto"` = 探测，
    `anthropic` | `openai-responses` | `openai-chat` 也探测，通过就用、没通过换探测到能通的（摘要里 `switched`）；
    带已存在的 `id` = 换这条的 Key / 型号（其余字段缺省沿用，协议先试已存的那个）。"""
    if not isinstance(body, dict):
        raise _invalid("bad_body")
    existing = None
    if body.get("id") is not None:
        existing = ai_providers.get(body["id"]) if isinstance(body["id"], str) else None
        if existing is None or existing.get("auth") == "oauth":
            raise ConnectionRefused("connection_not_found", {}, 404)
    if existing is not None and body.get("vendor") is None and body.get("method") is None:
        vid = _vendor_for_record(existing)[1][
            : -len(":key")
        ]  # 更新时省略厂商 = 还是这一条自己的方式
    else:
        vid = _key_method_id(body)
    if existing is not None:
        # 已存记录的地址对得上目录里别家的方式：不是同一条，拒绝（地址被改成目录外的 = 用户自填，不算冲突）
        have = _vendor_for_record(existing)[1]
        if have != "custom:key" and have != f"{vid}:key":
            raise _invalid("vendor_mismatch")
    groups = _groups()
    rows = groups[vid]
    key = body.get("api_key")
    reused_key = key is None and existing is not None
    if reused_key:
        key = existing.get("api_key")
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key.strip()):
        raise _invalid("api_key_invalid")
    key = key.strip()
    base_url = body.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        raise _invalid("bad_base_url")
    base_url = (base_url or "").strip().rstrip("/")
    # 带 id 的更新以已存记录为底：请求里没给的字段（地址 / 协议 / 型号 / 名字）一律保留，只有显式给了才覆盖
    kept_url = str((existing or {}).get("base_url") or "").strip().rstrip("/")
    requested_wire: str | None = None  # 用户这次明确要的协议（None = 没表态 / auto）
    if vid == "custom":
        wire = body.get("wire")
        if wire is not None and wire != WIRE_AUTO and wire not in _WIRE_AGENT:
            raise _invalid("custom_needs_base_url_and_wire")
        requested_wire = wire if wire in _WIRE_AGENT else None
        base_url = base_url or kept_url
        if not base_url:
            raise _invalid("custom_needs_base_url_and_wire")
        # 记录先落在哪个家族：用户明确要的 > 已存的 > 按型号猜（探测通过后再按结论改正）
        guess = requested_wire or ai_providers.protocol_of(existing)
        row = next(r for r in rows if r["agent"] == _WIRE_AGENT[guess]) if guess else None
    else:
        # 保留已存记录的协议族（别把 Responses 连接换回目录第一行的 Anthropic 协议）
        row = next(
            (r for r in rows if existing is not None and r["agent"] == existing.get("agent")),
            rows[0],
        )
        base_url = base_url or kept_url or row["base_url"]
    refusal = ai_catalog.url_refusal(base_url)
    if refusal:
        raise _invalid(refusal)
    if reused_key and ai_catalog.origin_of(base_url) != ai_catalog.origin_of(
        str(existing.get("base_url") or "")
    ):
        # 已存密钥只发往已存地址的同源（与 `ai_providers.live_models` 同一条规则）：换了来源就必须重新输入密钥
        raise _invalid("key_origin_mismatch")
    model = body.get("model")
    if model is not None and not (isinstance(model, str) and len(model) <= _MODEL_MAX):
        raise _invalid("bad_model")
    model = (model or "").strip() or None
    extra = body.get("models")
    extra_models: list[str] = []
    if extra is not None:
        if not isinstance(extra, list) or len(extra) > _MODELS_MAX:
            raise _invalid("bad_models")
        for item in extra:
            if not (isinstance(item, str) and item.strip() and len(item) <= _MODEL_MAX):
                raise _invalid("bad_models")
            if item.strip() not in extra_models:
                extra_models.append(item.strip())
        model = model or (extra_models[0] if extra_models else None)
    if model is None and existing is not None:
        model = (
            str(existing.get("default_model") or "").strip() or None
        )  # 换 Key 不改用户选过的型号
    label = body.get("label")
    if label is not None and not isinstance(label, str):
        raise _invalid("bad_label")

    hints = [] if vid == "custom" else list(row["models_hint"])
    live = ai_providers.live_models(None, base_url, key)
    live_list = list(live.get("models") or []) if live.get("source") != "none" else []
    reason = live.get("reason") if live.get("source") == "none" else None
    models = live_list or hints or ([model] if model else [])
    if extra_models:  # 用户自己填的型号一并留下（没有 /models 的自填地址只能靠这个）
        models = [*models, *(m for m in extra_models if m not in models)]
    if live_list:
        default = model or next((h for h in hints if h in live_list), None) or live_list[0]
    else:
        default = model or (hints[0] if hints else None)
    if default and default not in models:
        models = [default, *models]
    guessed = None
    if (
        row is None
    ):  # custom 且没表态、也没有已存协议：按型号 / 地址的优先级先落一个协议，探测后改正
        guessed = ai_probe.order(base_url, default or "")[0]
        row = next(r for r in rows if r["agent"] == _WIRE_AGENT[guessed])
    label = (
        (label or "").strip()[:60]
        or (existing or {}).get("label")
        or ("Custom" if vid == "custom" else row["brand"])
    )
    rec = {
        "label": label,
        "agent": row["agent"],
        "base_url": base_url,
        "api_key": key,
        "models": models,
        "default_model": default,
        "wire_api": "responses",
        # 只有「被服务商拒绝」才落盘（断网这类暂时性失败只在这次返回里说，下次读取照常算可用）
        "last_error": "unauthorized" if reason == "unauthorized" else "",
        # 换 Key / 型号 / 地址：旧的探测结论与协议都按新值重来（协议由下面的探测定；先试已存的那个）
        "protocol": None,
        "probe_reason": "",
    }
    if vid == "custom" and requested_wire:
        rec["protocol"] = requested_wire
    elif vid == "custom" and existing is not None:
        rec["protocol"] = ai_providers.protocol_of(existing)
    elif guessed:
        rec["protocol"] = guessed
    if existing is not None:
        rec["id"] = existing["id"]
        ai_providers.save(_reset_protocol(rec, existing))
        cid = existing["id"]
    else:
        cid = ai_providers.create({**rec, "id": vid})["id"]
    # 对话协议探测（与型号清单不同，真发一条带工具定义的最小对话请求）；通了会同时改正地址（OpenAI 系补 `/v1`）
    summary = _probe_and_store(
        cid,
        preferred=requested_wire or ai_providers.protocol_of(existing),
        custom=vid == "custom",
        requested=requested_wire,
    )
    # 型号清单会自己补 `/v1`，拿得到不等于地址对：探测没拿到结论（断网）时仍核一次，少写了 `/v1` 直接存成改正后的（TVD-J5QG）
    ai_providers.ensure_api_root(ai_providers.get(cid))
    return cid, reason, summary


def overlay_fetch_error(conn: dict, fetch_error: str | None) -> dict:
    """把「试取型号清单失败」的原因码叠在 `ready` 的连接视图上变成 `error`。
    对话探测已通过（`protocol_checked`：地址与型号至今没变）时，清单取不到只说明中转站没有 `/models`，不算连接出错；Key 被拒（`unauthorized`）照旧算错。"""
    if not fetch_error or conn.get("state") != "ready":
        return conn
    if conn.get("protocol_checked") and fetch_error != "unauthorized":
        return conn
    return {**conn, "state": "error", "error": fetch_error}


def probe_after_endpoint_save(
    before: list[dict], after: list[dict], *, key_sent: bool
) -> dict | None:
    """旧的「其他兼容接口」表单（`PUT /api/ai/endpoints`）存完之后补一次协议探测（Codex #1965 P2）→ 摘要 | None。

    只对用户自填地址、且还没有探测结论（新建 / 改了地址或型号，`_clean` 已丢掉旧的 `protocol_ok`）的那一条做；
    只改了名称之类不重探。目录厂商与账号登录不动。会联网（≤ 30 s）。"""
    old = {str(p.get("id") or ""): p for p in before}
    changed = [
        p for p in after if old.get(str(p.get("id") or "")) != p and p.get("auth") != "oauth"
    ]
    if len(changed) != 1:
        return None
    rec = changed[0]
    if not ai_providers._is_custom(rec) or rec.get("protocol_ok") or not rec.get("api_key"):
        return None
    prev = old.get(str(rec.get("id") or ""))
    if (
        not key_sent
        and prev is not None
        and ai_catalog.origin_of(str(rec.get("base_url") or ""))
        != ai_catalog.origin_of(str(prev.get("base_url") or ""))
    ):
        # Key 留空 = 沿用已存的 Key；地址换了来源就不拿旧 Key 去探新主机（与 add_connection / live_models 同一条
        # key_origin_mismatch 规矩，Codex #1965 P1）。不探 = 记录不动，用户重填 Key 再存或点检查时才发
        return None
    return _probe_and_store(str(rec["id"]), preferred=ai_providers.protocol_of(rec), custom=True)


def _reset_protocol(rec: dict, existing: dict) -> dict:
    """`save()` 是合并写（`None` 值不覆盖）：要让「协议 / 探测结论」真被清掉，得显式给空串再由 `_clean` 丢弃。"""
    out = dict(rec)
    if out.get("protocol") is None:
        out["protocol"] = ""
    out["protocol_ok"] = ""
    return out


def _probe_summary(
    result: dict, *, requested: str | None, current: str | None, checked: bool
) -> dict:
    """给前端的一句话信息（闭集，没有响应体）：`{checked, protocol, requested, switched, reason, reasons}`。
    `checked` = 拿到了结论（False = 断网 / 缺型号，记录没动）；`protocol` = 现在记的协议；`switched` = 用户明确要了协议、
    但它没通过而换成了别的能通的；`reason` = 全不通时的主要原因（通了 / 没结论 = None）；`reasons` = 每种试过的协议的结论。"""
    passed = result.get("protocol") if checked else None
    return {
        "checked": checked,
        "protocol": passed or current,
        "requested": requested,
        "switched": bool(requested and passed and requested != passed),
        "reason": result.get("reason") if checked and not passed else None,
        "reasons": dict(result.get("reasons") or {}),
    }


#: 目录厂商落 `endpoint_unusable` 的失败原因（其余不落盘，见 `_probe_and_store`）
_FIRM_REASONS = ("unauthorized", "no_model", "web_page", "wrong_protocol")


def _probe_and_store(
    cid: str, *, preferred: str | None, custom: bool, requested: str | None = None
) -> dict | None:
    """对一条已存的 Key 连接做协议探测并把结论写回 → 摘要（`_probe_summary`）；记录没了 / 不是 Key 类 → None。会联网（≤ 30 s）。

    * 自定义连接：每种协议都试（`preferred` 先试）；目录里的已知厂商只核它自己那一种、不换协议、不换地址。
    * 通过：写 `protocol` / `protocol_ok` / 对应的 API 根，清掉 `last_error`（对话真通了，型号清单被拒之类的旧判断作废）；
      通过的协议与现在记的家族不同就一并改 `agent`（chat 记录的 agent 是 openai 家族，仍只走内置）。
    * 全不通（拿到了至少一条结论）：仍保存、不丢用户填的东西；`last_error` = `unauthorized`（Key 被拒，与型号清单同一出口）或
      `endpoint_unusable` + `probe_reason`（主要原因）。拿不到任何结论（缺型号 / 全是网络失败）：什么都不改。"""
    rec = ai_providers.get(cid)
    if rec is None or rec.get("auth") == "oauth":
        return None
    base = str(rec.get("base_url") or "")
    model = str(rec.get("default_model") or "").strip() or next(iter(rec.get("models") or []), "")
    own = ai_providers.protocol_of(rec)
    result = ai_probe.detect(
        base,
        str(rec.get("api_key") or ""),
        model,
        preferred=preferred,
        protocols=None if custom else ((own,) if own else None),
        root_fix=custom,
    )
    # 目录里的已知厂商只在「确凿」的失败上落盘：Key 被拒 / 型号不存在 / 回网页 / 没有这套协议；额度、坏回复这类可能是暂时的 → 不落盘
    firm = result["protocol"] is not None or result["reason"] in _FIRM_REASONS
    if not result["conclusive"] or (not custom and not firm):
        return _probe_summary(result, requested=requested, current=own, checked=False)
    ai_providers.apply_probe(cid, base_url=base, model=model, result=result)
    return _probe_summary(result, requested=requested, current=own, checked=True)


def check_connection(cid: str) -> dict:
    """`POST /api/ai/connections/<id>/check`：重新探测一条 Key 连接并更新记录 → 摘要（调用方再读连接视图）。
    订阅类 / 账号登录类 / 不存在的 → `connection_not_found`（它们没有「Key + 地址」可探）。"""
    rec = ai_providers.get(cid) if isinstance(cid, str) else None
    if rec is None or rec.get("auth") == "oauth" or cid in SUBSCRIPTIONS:
        raise ConnectionRefused("connection_not_found", {}, 404)
    if ai_providers.incompatibility(rec):
        raise ConnectionRefused("connection_not_found", {}, 404)  # 旧协议记录走迁移，不在这里探
    custom = _vendor_for_record(rec)[1] == "custom:key"
    summary = _probe_and_store(cid, preferred=ai_providers.protocol_of(rec), custom=custom)
    if summary is None:
        raise ConnectionRefused("connection_not_found", {}, 404)
    return summary


def delete_connection(cid: str) -> dict | None:
    """`DELETE /api/ai/connections/<id>`：删一条 Key / 账号登录连接。订阅类不可删（只能在 CLI 里退出）。"""
    if cid in SUBSCRIPTIONS:
        raise ConnectionRefused("connection_not_deletable", {}, 409)
    if cid == SIWC_ID:
        if not siwc_wire.enabled():
            raise ConnectionRefused("connection_not_found", {}, 404)
        from . import siwc_login  # 退出 = 撤销刷新令牌 + 清本机令牌（联网）；只在用户点「断开」时走

        return siwc_login.logout()  # {"revoked": bool}：远端撤销没确认时界面要如实说
    if ai_providers.get(cid) is None:
        raise ConnectionRefused("connection_not_found", {}, 404)
    ai_providers.delete(cid)


def login_target(cid: str) -> tuple[str, str]:
    """`POST /api/ai/connections/<id>/login` 该走哪条流程 → `("cli", agent_id)`、`("oauth", provider)` 或 `("siwc", "siwc:chatgpt")`。"""
    cid = {f"{v}:login": c for c, (_a, v, _l, _g) in SUBSCRIPTIONS.items()}.get(
        cid, cid
    )  # 方式 id 也认
    if cid in SUBSCRIPTIONS:
        return "cli", SUBSCRIPTIONS[cid][0]
    if cid in (SIWC_ID, SIWC_METHOD) and siwc_wire.enabled():
        return "siwc", SIWC_ID
    for provider, spec in ai_oauth.available().items():
        if cid in (_oauth_connection_id(provider), f"{provider}:oauth") and spec.get(
            "oauth_available"
        ):
            return "oauth", provider
    raise ConnectionRefused("connection_not_found", {}, 404)


__all__ = [
    "ROUTE_BUILTIN",
    "SIWC_ID",
    "SUBSCRIPTIONS",
    "ConnectionRefused",
    "add_connection",
    "builtin_usable",
    "connections",
    "delete_connection",
    "first_key_connection",
    "key_connections",
    "structured_cli_connections",
    "locale_region",
    "login_target",
    "resolve_connection",
    "route_for",
    "vendors",
]
