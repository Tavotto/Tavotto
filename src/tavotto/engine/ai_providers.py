"""改图助手的第三方 API 接入（用户级配置 + 启动 CLI 时的注入方式）。

思路参考 cc-switch（github.com/farion1231/cc-switch）对两家 CLI 的观察：
  * Claude Code 认 `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` 环境变量，
    任何 Anthropic Messages 兼容的网关都能直接顶上去；
  * Codex 认 `config.toml` 里的 `model_provider` + `[model_providers.*]`，
    密钥从 `env_key` 指定的环境变量取。

**与 cc-switch 的关键区别：我们绝不改写用户的 `~/.claude/settings.json` 或
`~/.codex/config.toml`。** Tavotto 只是借用户已装好的 CLI 干一件小事（改图
脚本），没有资格接管他全局的 CLI 配置——用户在别的终端里跑 claude/codex
必须还是他自己那套。所以这里全部走「spawn 时注入」：环境变量 + codex 的
`-c` 临时覆盖，进程一退干干净净。

密钥存在用户配置目录的 config.json 里（明文，与两家 CLI 自己的做法一致）；
配置目录权限收到 0700，接口返回一律打码。

纯标准库，Flask 父进程 import。
"""

from __future__ import annotations

import json
import os
import re
from urllib.parse import urlparse

from . import ai_agents, ai_catalog, config, hosted_ai
from .agent_runner.wires import ANTHROPIC_EFFORTS, RESPONSES_EFFORTS, check_base_url

# codex 侧临时覆盖用的 provider id 与密钥环境变量名。用 tavotto 前缀是为了
# 不和用户自己 config.toml 里的 provider 撞名（`-c` 只在本次进程生效，但
# 同名会遮蔽用户的定义，日志里也会看不明白）。
CODEX_PROVIDER_ID = "tavotto"
CODEX_KEY_ENV = "TAVOTTO_CODEX_API_KEY"

#: Codex 新版已移除 `wire_api = "chat"`（读到就整个启动失败），所以只剩 Responses。
#: 这里**结构上**不再有 chat：预设、`_clean`、`spawn_overrides` 都不可能产出它。
WIRE_APIS = ("responses",)

#: 协议族 → 该族的注入方式。**不再自己列一份 agent 名单**：谁支持接第三方
#: 接口由 `ai_agents.AGENT_REGISTRY` 的 `endpoint_family` 说了算，这里只认族。
#: 分叉过一次的教训就在眼前——注册表加了 Agent、这份忘了加，界面上那家的
#: 接口区块永远是空的，而没有任何一条用例会红。
FAMILY_ANTHROPIC = "anthropic"
FAMILY_OPENAI = "openai"


def agents() -> tuple[str, ...]:
    """支持接第三方接口的 agent id（唯一权威在 ai_agents 的注册表）。"""
    return ai_agents.endpoint_agents()


def _family(agent: str) -> str | None:
    rec = ai_agents.get_agent(agent)
    return rec.endpoint_family if rec else None


#: 内置循环支持的三种线上协议（记录里的 `protocol` 字段，闭集）。**不复用 `wire_api`**：`wire_api` 说的是 Codex 的配置值
#: （只剩 responses，`"chat"` 是已被 Codex 移除的旧记录，由 `incompatibility()` 判）；`protocol` 说的是内置循环怎么和服务商说话。
PROTOCOL_ANTHROPIC = "anthropic"
PROTOCOL_RESPONSES = "openai-responses"
PROTOCOL_CHAT = "openai-chat"
PROTOCOLS = (PROTOCOL_ANTHROPIC, PROTOCOL_RESPONSES, PROTOCOL_CHAT)
#: 协议 → 它挂在哪个家族（记录的 `agent` 决定家族；chat 记录的 agent 是 openai 家族 = codex，但**只走内置**）
_PROTOCOL_FAMILY = {
    PROTOCOL_ANTHROPIC: "anthropic",
    PROTOCOL_RESPONSES: "openai",
    PROTOCOL_CHAT: "openai",
}
#: 路由 / 解析上「只能走内置循环」的原因码（`ai_connections.route_for` 的 `why`）
BUILTIN_ONLY = "builtin_only"
#: 记录上能落盘的 `last_error`：目录原因码 + 保存时探测协议全不通
ENDPOINT_UNUSABLE = "endpoint_unusable"
LAST_ERRORS = (*ai_catalog.REASONS, ENDPOINT_UNUSABLE)

DEEPSEEK_CODEX_ID = "deepseek-codex"

# 内置预设的**唯一权威是 `engine/ai_catalog.json`**（厂商目录；规则见 ai_bridge 细则「第三方 API 接入」）。
# 只提供「接口地址 + 申请 Key 的页面 + 常见模型名」，绝不含任何密钥。模型名会过时，所以界面上
# 可自由编辑，还能对已存接口「从服务商获取」实时列表（`live_models`）。
# 加载失败在 import 时就抛 `ai_catalog.CatalogError`——宁可大声失败，也不让设置页静默没有预设。
PRESETS: list[dict] = ai_catalog.presets()

# 旧版 codex 预设（wire_api=chat）的已知厂商 → 改由 Claude Code 接入时用的预设 id。
# 只认主机名精确相等：coding.dashscope.aliyuncs.com 等是另一套 Key，不在此列。
# 百炼不在 Codex 侧迁移：官方 Responses 地址带用户的 WorkspaceId，我们推不出来。
_LEGACY_CHAT_HOST_PRESET = {
    "dashscope.aliyuncs.com": "dashscope",
}

# 旧版 codex 预设里 DeepSeek 已退役的模型名 → 新 Responses 预设的型号。
_DEEPSEEK_RETIRED_MODELS = {
    "deepseek-chat": "deepseek-flash",
    "deepseek-reasoner": "deepseek-v4-pro",
}

MIGRATE_CODEX_RESPONSES = "codex_responses"
MIGRATE_CLAUDE = "claude"

INCOMPATIBLE_CODEX_CHAT = "codex_chat_removed"

_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _slug(text: str) -> str:
    return _ID_RE.sub("-", text.strip()).strip("-").lower()[:40] or "provider"


#: runner 自救时可能剥 / 换掉的非必需字段（= `agent_runner.fallback.DROPPABLE_FIELDS`，`done.dropped_fields` 只会是它的子集）
_DROPPABLE = ("include", "max_output_tokens", "max_tokens", "max_completion_tokens")
#: `ai_probe.REASONS` 里的失败原因（这里不 import ai_probe：它依赖本模块）
_PROBE_REASONS = (
    "unauthorized",
    "quota",
    "no_model",
    "wrong_protocol",
    "network",
    "web_page",
    "bad_reply",
)


def _default_protocol(agent: str) -> str | None:
    """家族默认的协议（没存 `protocol` 的老记录就是它）：claude → anthropic，codex → openai-responses。"""
    return _BUILTIN_WIRE.get(str(_family(agent)))


def protocol_of(rec: dict | None) -> str | None:
    """这条记录内置循环实际说哪种协议：存了合法的 `protocol` 就是它，否则家族默认。"""
    if not rec:
        return None
    p = rec.get("protocol")
    agent = str(rec.get("agent") or "")
    if p in PROTOCOLS and _PROTOCOL_FAMILY[p] == _family(agent):
        return p
    return _default_protocol(agent)


def builtin_only(rec: dict | None) -> bool:
    """这条记录**只能**走内置循环（Codex 不认 Chat Completions，注入不了）。**判据只在这一处**：
    `ai_connections.route_for`、`spawn_overrides`、`resolve`、`ai_bridge.run` 都问它。"""
    return bool(rec) and protocol_of(rec) == PROTOCOL_CHAT


def _clean(rec: dict, existing_ids: set[str] = frozenset()) -> dict:
    """规范化一条供应商配置；非法值就地纠正，绝不写进配置一个坏形状。"""
    known = agents()
    fallback = known[0] if known else ""
    agent = rec.get("agent") if rec.get("agent") in known else fallback
    pid = _slug(str(rec.get("id") or rec.get("label") or agent))
    # 「Tavotto Agent」虚拟连接的 id 是保留的（ADR 0200）：用户的连接不许占它，否则连接视图里两条同 id、解析到哪条不确定
    while pid in existing_ids or pid == hosted_ai.PROVIDER_ID:
        pid = f"{pid}-2"
    models = [str(m).strip() for m in (rec.get("models") or []) if str(m).strip()]
    default_model = str(rec.get("default_model") or "").strip() or None
    if default_model and default_model not in models:
        models.insert(0, default_model)
    wire = rec.get("wire_api")
    out_extra: dict = {}
    # 内置循环的线上协议（见 `PROTOCOLS`）：只认闭集，且必须与记录的家族对得上（claude ↔ anthropic，codex ↔ openai-*）；
    # 对不上就丢（回到家族默认），不写一个坏组合
    protocol = rec.get("protocol")
    if protocol in PROTOCOLS and _PROTOCOL_FAMILY[protocol] == _family(agent):
        out_extra["protocol"] = protocol
    # 账号登录（设备码 OAuth，engine/ai_oauth.py）的记录：令牌只存这里，且只能由 ai_oauth 的
    # `store_oauth` / `update_oauth` 写入（`save()` 会剥掉请求体里的这两个键）
    if rec.get("auth") == "oauth" and isinstance(rec.get("oauth"), dict):
        out_extra = {"auth": "oauth", "oauth": dict(rec["oauth"])}
    # 保存时试取型号清单被服务商拒绝（密钥不对）：记下稳定原因码，连接视图据此给 state="error"；
    # 只认目录里的原因码，且只有真被拒才留（断网这类暂时性失败不落盘，免得永远显示出错）
    if rec.get("last_error") in LAST_ERRORS:
        out_extra = {**out_extra, "last_error": rec["last_error"]}
        # 保存时探测全不通：主要原因（`ai_probe.REASONS` 闭集）跟着 `endpoint_unusable` 一起存
        if rec["last_error"] == ENDPOINT_UNUSABLE and rec.get("probe_reason") in _PROBE_REASONS:
            out_extra["probe_reason"] = rec["probe_reason"]
    base_url = str(rec.get("base_url") or "").strip().rstrip("/")
    # `ensure_api_root` 核过的地址：只在它仍等于当前地址时保留——改了地址就自然失效、下次用时重核
    if base_url and rec.get("api_root_ok") == base_url:
        out_extra = {**out_extra, "api_root_ok": base_url}
    # 探测结论（`ai_probe.fingerprint`）：只在地址、型号、协议都还对得上时保留——改了地址 / 换了默认型号就自然失效、下次再探
    ok = rec.get("protocol_ok")
    if (
        isinstance(ok, dict)
        and ok.get("protocol") == out_extra.get("protocol", _default_protocol(agent))
        and base_url
        and ok.get("base_url") == base_url
        and (default_model or (models[0] if models else ""))
        and ok.get("model") == (default_model or models[0])
    ):
        keep = {k: ok[k] for k in ("base_url", "model", "protocol") if k in ok}
        if ok.get("token_field") in ("max_tokens", "max_completion_tokens"):
            keep["token_field"] = ok["token_field"]
        drops = [f for f in (ok.get("dropped_fields") or []) if f in _DROPPABLE]
        if isinstance(ok.get("dropped_fields"), list) and drops:
            keep["dropped_fields"] = drops
        out_extra = {**out_extra, "protocol_ok": keep}
    return {
        **out_extra,
        "id": pid,
        "label": str(rec.get("label") or pid).strip()[:60],
        "agent": agent,
        "base_url": base_url,
        "api_key": str(rec.get("api_key") or "").strip(),
        "models": models,
        "default_model": default_model,
        "wire_api": wire if wire in WIRE_APIS else "responses",
    }


def _ai() -> dict:
    return config.ai_settings()


def _providers_in(ai: dict) -> list[dict]:
    raw = ai.get("providers")
    return [p for p in raw if isinstance(p, dict)] if isinstance(raw, list) else []


def list_providers() -> list[dict]:
    return _providers_in(_ai())


def _update(fn):
    """接口记录的读-改-写**唯一入口**：`fn(ai 快照) -> (patch, 返回值)` 在 `config.update_ai_settings`
    的同一把锁里运行，读到的列表就是写回时的基线（账号登录写令牌与接口增删改交错也不丢更新）。
    `fn` 里只许用传进来的快照，不许再调 `_ai()` / `list_providers()` / `get()`（会取同一把不可重入的锁）。
    `_harden()` 在事务之后。"""
    box: list = []

    def inner(ai: dict) -> dict:
        patch, result = fn(ai)
        box.append(result)
        return patch

    config.update_ai_settings(inner)
    _harden()
    return box[0]


def _find(providers: list[dict], pid: str | None) -> dict | None:
    return next((p for p in providers if p.get("id") == pid), None) if pid else None


def get(pid: str | None) -> dict | None:
    if not pid:
        return None
    for p in list_providers():
        if p.get("id") == pid:
            return p
    return None


def lookup(pid: str | None) -> dict | None:
    """**读取**一条连接：存下来的 provider 记录，或（`pid` 是保留 id 且此刻可用时）虚拟连接——「Tavotto Agent」（`hosted_ai`）与 ChatGPT 登录（SIWC），
    两者都从不落盘、没有 Key。**「这个连接 id 此刻指的是哪条连接」的读取路径唯一出处**（解析本次用哪条、同步预检、结构化调用挑连接都走它）；
    一切写入（保存 / 改 / 删 / 探测 / 检查）仍只认 `get`，所以虚拟连接碰不到存储。"""
    if pid == hosted_ai.PROVIDER_ID:
        return hosted_ai.virtual_record()
    if pid == SIWC_CONNECTION_ID:
        return siwc_record()
    return get(pid)


def public(rec: dict) -> dict:
    """给界面看的形状：密钥只留「有没有」和尾四位，绝不整串回传。"""
    key = str(rec.get("api_key") or "")
    oauth = rec.get("oauth") if rec.get("auth") == "oauth" else None
    signed_in = bool(isinstance(oauth, dict) and oauth.get("access"))
    out = {
        # 令牌（oauth 整个子对象）一个字节都不回传：只给 auth / signed_in / 过期时刻 / 厂商 / 区域
        **{k: v for k, v in rec.items() if k not in ("api_key", "oauth")},
        "has_key": bool(key) or signed_in,
        "key_hint": f"…{key[-4:]}" if len(key) >= 4 else "",
        "icon_key": ai_catalog.icon_for(
            str(rec.get("agent") or ""), str(rec.get("base_url") or "")
        ),
        "incompatible": incompatibility(rec),
        "migratable": migration_kind(rec),
        "protocol": protocol_of(rec),
    }
    if rec.get("auth") == "oauth":
        o = oauth if isinstance(oauth, dict) else {}
        out.update(
            auth="oauth",
            signed_in=signed_in,
            oauth_expires_ms=o.get("expires_ms") if signed_in else None,
            oauth_provider=o.get("provider"),
            oauth_region=o.get("region"),
        )
    return out


def incompatibility(rec: dict | None) -> str | None:
    """这条记录现在还能不能用；不能用就返回稳定的原因码，否则 None。

    **判据只在这一处**（前端只消费 `public()` 里的 `incompatible`，`ai_bridge.run`
    在 spawn 之前拒绝）。已存的旧记录是 `_clean` 之前写下的原始值：codex +
    `wire_api="chat"` 是 Codex 已不再支持的协议，一跑就整个启动失败。
    """
    if rec and rec.get("agent") == "codex" and rec.get("wire_api") == "chat":
        return INCOMPATIBLE_CODEX_CHAT
    return None


def _host(rec: dict | None) -> str:
    return (urlparse(str((rec or {}).get("base_url") or "")).hostname or "").lower()


def migration_kind(rec: dict | None) -> str | None:
    """不兼容的旧 codex 记录能怎么一步迁移：`"codex_responses"`（该厂商支持 Responses，原地改）、
    `"claude"`（只有 Anthropic 端点，改由 Claude Code 接入）、None（对不上已知厂商）。"""
    if incompatibility(rec) is None:
        return None
    host = _host(rec)
    if host == "api.deepseek.com":
        return MIGRATE_CODEX_RESPONSES
    if host in _LEGACY_CHAT_HOST_PRESET:
        return MIGRATE_CLAUDE
    return None


def migration_preset(rec: dict | None) -> dict | None:
    """迁移的目标预设（Codex Responses 预设或 Claude Code 预设）；无法迁移 → None。"""
    kind = migration_kind(rec)
    if kind == MIGRATE_CODEX_RESPONSES:
        pid = DEEPSEEK_CODEX_ID
    elif kind == MIGRATE_CLAUDE:
        pid = _LEGACY_CHAT_HOST_PRESET.get(_host(rec))
    else:
        return None
    return next((p for p in PRESETS if p["id"] == pid), None)


def migrate(pid: str) -> dict:
    """按厂商分派：支持 Responses 的 → 原地改 Codex Responses；只有 Anthropic 端点的 → 改由 Claude Code 接入。"""
    kind = migration_kind(get(pid))
    if kind == MIGRATE_CODEX_RESPONSES:
        return _migrate_in_place(pid)
    if kind == MIGRATE_CLAUDE:
        return migrate_to_claude(pid)
    raise ValueError(f"该接口无法自动迁移: {pid}")


def _migrate_in_place(pid: str) -> dict:
    """旧 chat 记录 → 原地改成 Codex Responses：保留 id / 密钥 / 作为 codex 当前接口的激活状态；
    已退役的模型名换成新预设的型号，其余模型保留。"""

    def fix(m: str) -> str:
        return _DEEPSEEK_RETIRED_MODELS.get(m, m)

    def tx(ai: dict):
        providers = _providers_in(ai)
        old = _find(providers, pid)
        preset = migration_preset(old)
        if old is None or preset is None or migration_kind(old) != MIGRATE_CODEX_RESPONSES:
            raise ValueError(f"该接口无法自动迁移: {pid}")
        models: list[str] = []
        for m in [*(old.get("models") or []), *preset["models"]]:
            m = fix(str(m))
            if m not in models:
                models.append(m)
        default = old.get("default_model")
        providers = _save_in(
            providers,
            {
                "id": pid,
                "agent": "codex",
                "base_url": preset["base_url"],
                "wire_api": "responses",
                "models": models,
                "default_model": fix(default) if default else None,
            },
        )
        return {"providers": providers}, next(p for p in providers if p.get("id") == pid)

    return _update(tx)


def migrate_to_claude(pid: str) -> dict:
    """不兼容的旧 codex 接口 → 新建一条 claude 接口（保留原密钥、模型换成预设的）并删掉旧的。

    旧记录若是 codex 的当前接口，`delete()` 会把 codex 清回官方登录；**不替用户激活**
    新建的 claude 接口（执行器是用户自己选的）。对不上「改由 Claude Code」的厂商 → ValueError。
    """

    def tx(ai: dict):
        providers = _providers_in(ai)
        old = _find(providers, pid)
        preset = migration_preset(old)
        if old is None or preset is None or migration_kind(old) != MIGRATE_CLAUDE:
            raise ValueError(f"该接口无法自动迁移: {pid}")
        taken = {p.get("id") for p in providers}
        new_id = preset["id"]
        while new_id in taken:  # 绝不覆盖用户已有的同名接口（save 对已有 id 是合并）
            new_id = f"{new_id}-2"
        created = _clean(
            {
                "id": new_id,
                "label": preset["label"],
                "agent": preset["agent"],
                "base_url": preset["base_url"],
                "api_key": old.get("api_key", ""),
                "models": list(preset["models"]),
            },
            taken,
        )
        # 一次事务、一次落盘（tmp + replace）：中途退出 / 写盘失败 = 配置原样，
        # 不会留下「新 claude + 旧 codex」并存的半截状态。
        remaining = [p for p in providers if p.get("id") != pid]
        active = _active_without(ai, pid)
        return {"providers": [*remaining, created], "active_provider": active}, created

    return _update(tx)


def _active_without(ai: dict, pid: str) -> dict:
    active = dict(ai.get("active_provider") or {})
    for agent, cur in list(active.items()):
        if cur == pid:
            active[agent] = None
    return active


def _save_in(providers: list[dict], rec: dict) -> list[dict]:
    """把 rec 并进 providers（新增或合并更新），返回新列表；纯函数，不碰配置。"""
    providers = list(providers)
    incoming_id = _slug(str(rec.get("id") or ""))
    idx = next((i for i, p in enumerate(providers) if p.get("id") == incoming_id), -1)
    if idx >= 0:
        merged = {**providers[idx], **{k: v for k, v in rec.items() if v is not None}}
        if not str(rec.get("api_key") or "").strip():
            merged["api_key"] = providers[idx].get("api_key", "")
        providers[idx] = _clean({**merged, "id": incoming_id})
    else:
        taken = {p.get("id") for p in providers}
        providers.append(_clean(rec, taken))
    return providers


def save(rec: dict) -> list[dict]:
    """新增或更新一条。api_key 缺省 = 保留原值（界面不回显密钥，也就不该要求重填）。"""
    # 令牌不接受来自请求体：登录态只由 ai_oauth 写（见 store_oauth）
    rec = {k: v for k, v in rec.items() if k not in ("auth", "oauth")}

    def tx(ai: dict):
        providers = _save_in(_providers_in(ai), rec)
        return {"providers": providers}, providers

    return _update(tx)


def delete(pid: str) -> list[dict]:
    def tx(ai: dict):
        providers = [p for p in _providers_in(ai) if p.get("id") != pid]
        return {"providers": providers, "active_provider": _active_without(ai, pid)}, providers

    return _update(tx)


def store_oauth(defaults: dict, oauth: dict) -> dict:
    """账号登录成功：把令牌写进一条接口记录（不存在就按 defaults 建）。**只给 ai_oauth 用。**

    已有同 id 记录时保留用户改过的名称 / 模型，只换登录态；api_key 清空（这条记录靠账号，不靠 Key）。
    """

    def tx(ai: dict):
        providers = _providers_in(ai)
        pid = _slug(str(defaults.get("id") or ""))
        idx = next((i for i, p in enumerate(providers) if p.get("id") == pid), -1)
        base = {**defaults, **providers[idx]} if idx >= 0 else dict(defaults)
        rec = _clean({**base, "id": pid, "api_key": "", "auth": "oauth", "oauth": oauth})
        if idx >= 0:
            providers[idx] = rec
        else:
            providers.append(rec)
        return {"providers": providers}, rec

    return _update(tx)


def update_oauth(pid: str, oauth: dict | None) -> dict | None:
    """换掉（刷新后）或清掉（oauth=None，退出登录）一条记录的令牌；记录本身保留。"""

    def tx(ai: dict):
        providers = _providers_in(ai)
        idx = next((i for i, p in enumerate(providers) if p.get("id") == pid), -1)
        if idx < 0 or providers[idx].get("auth") != "oauth":
            return {}, None
        rec = {k: v for k, v in providers[idx].items() if k != "oauth"}
        old = providers[idx].get("oauth") if isinstance(providers[idx].get("oauth"), dict) else {}
        # 退出登录：令牌清掉，厂商 / 区域留着（界面据此给「重新登录」）
        rec["oauth"] = (
            dict(oauth) if oauth else {k: old[k] for k in ("provider", "region") if k in old}
        )
        providers[idx] = _clean(rec)
        return {"providers": providers}, providers[idx]

    return _update(tx)


def ensure_api_root(rec: dict | None) -> dict | None:
    """OpenAI 系记录（Codex 注入 / 内置执行器）的地址少写了 `/v1`：用前核一次、确认了就改正并写回（`ai_catalog.api_root_fix`）。

    **每个地址只核一次**：结论（不用改 / 改成了什么）记进 `api_root_ok`，之后同一地址不再联网；联网失败这次照旧用原地址、
    不记，下次再核。账号登录记录、Anthropic 系（它们自己拼 `/v1/messages`）、没地址 / 没密钥的不碰。
    → 用得上的那条记录（改正后的或原样的）；`rec` 为 None 原样返回。会联网（最多两次、各 5 s），调用方放在锁外。"""
    if (
        not rec
        or rec.get("auth") == "oauth"
        or _family(str(rec.get("agent") or "")) != FAMILY_OPENAI
        or incompatibility(
            rec
        )  # 旧协议记录照旧由 spawn 前的 `ai_endpoint_incompatible` 拒绝，不碰它
    ):
        return rec
    base = str(rec.get("base_url") or "").strip().rstrip("/")
    key = str(rec.get("api_key") or "").strip()
    if not base or not key or rec.get("api_root_ok") == base:
        return rec
    verdict = ai_catalog.api_root_fix(base, key)
    if verdict == ai_catalog.ROOT_UNKNOWN:
        return rec
    fixed = base if verdict == ai_catalog.ROOT_OK else verdict
    pid = rec.get("id")

    def tx(ai: dict):
        providers = _providers_in(ai)
        idx = next((i for i, p in enumerate(providers) if p.get("id") == pid), -1)
        # 核的这段时间里用户改了地址 / 删了这条：不覆盖用户的新值
        if idx < 0 or str(providers[idx].get("base_url") or "").rstrip("/") != base:
            return {}, None
        # 只动这两个字段：整条过 `_clean` 会把别的字段（旧协议标记等）顺手「规范化」掉
        providers[idx] = {**providers[idx], "base_url": fixed, "api_root_ok": fixed}
        return {"providers": providers}, providers[idx]

    return _update(tx) or rec


#: 协议 → 记录的 `agent`（chat 与 responses 同属 openai 家族 = codex）
_PROTOCOL_AGENT = {
    PROTOCOL_ANTHROPIC: "claude",
    PROTOCOL_RESPONSES: "codex",
    PROTOCOL_CHAT: "codex",
}


def apply_probe(pid: str, *, base_url: str, model: str, result: dict) -> dict | None:
    """把一次协议探测（`ai_probe.detect` 的返回，**已有结论**）写回记录 → 新记录；记录没了 / 探测期间地址或型号被改了 → None（不覆盖用户的新值）。

    通过：写 `protocol` + `agent`（chat / responses 属 openai 家族，anthropic 属 claude）+ 对应的 API 根（`base_url`）+ `protocol_ok`
    （地址 / 型号 / 协议的指纹），OpenAI 系同时记 `api_root_ok`（探测已摸过 `/v1`，`ensure_api_root` 不必再核），清掉 `last_error` / `probe_reason`。
    全不通：`last_error` = `unauthorized`（Key 被拒）或 `endpoint_unusable`（+ `probe_reason` 主要原因）；协议 / 地址 / 型号一概不动。"""

    def tx(ai: dict):
        providers = _providers_in(ai)
        idx = next((i for i, p in enumerate(providers) if p.get("id") == pid), -1)
        if idx < 0:
            return {}, None
        cur = providers[idx]
        cur_model = str(cur.get("default_model") or "").strip() or next(
            iter(cur.get("models") or []), ""
        )
        if str(cur.get("base_url") or "").rstrip("/") != base_url.rstrip("/") or cur_model != model:
            return {}, None
        new = {k: v for k, v in cur.items() if k not in ("last_error", "probe_reason")}
        proto = result.get("protocol")
        if proto in PROTOCOLS:
            root = str(result.get("base_url") or base_url).rstrip("/")
            new.update(protocol=proto, agent=_PROTOCOL_AGENT[proto], base_url=root)
            ok = {"base_url": root, "model": model, "protocol": proto}
            if proto == PROTOCOL_CHAT and result.get("token_field") in (
                "max_tokens",
                "max_completion_tokens",
            ):
                ok["token_field"] = result["token_field"]
            new["protocol_ok"] = ok
            if _PROTOCOL_FAMILY[proto] == FAMILY_OPENAI:
                new["api_root_ok"] = root
        else:
            reason = result.get("reason")
            new.pop("protocol_ok", None)
            if reason == "unauthorized":
                new["last_error"] = "unauthorized"
            else:
                new["last_error"] = ENDPOINT_UNUSABLE
                new["probe_reason"] = reason
        providers[idx] = _clean(new)
        return {"providers": providers}, providers[idx]

    return _update(tx)


def _harden() -> None:
    """配置目录/文件收权限（存了密钥）。Windows 上 chmod 基本无效，静默跳过。"""
    if os.name == "nt":
        return
    for p in (config.config_dir(), config.config_path()):
        try:
            p.chmod(0o700 if p.is_dir() else 0o600)
        except OSError:
            pass


def active_id(agent: str) -> str | None:
    return (_ai().get("active_provider") or {}).get(agent)


def set_active(agent: str, pid: str | None) -> dict:
    if agent not in agents():
        raise ValueError(f"未知 agent: {agent}")

    def tx(ai: dict):
        if pid and _find(_providers_in(ai), pid) is None:
            raise ValueError(f"供应商不存在: {pid}")
        active = dict(ai.get("active_provider") or {})
        active[agent] = pid or None
        return {"active_provider": active}, active

    return _update(tx)


def resolve(agent: str, pid: str | None = None) -> dict | None:
    """本次任务实际使用的供应商：显式指定 > 该 agent 的当前选择 > 无（官方登录态）。

    `pid == ""` 是「明确要用官方登录态」，与「没指定」区分开——不然用户在
    界面上选回官方会被当成没选，继续走上一个第三方网关。
    """
    if pid == "":
        return None
    if agent == ai_agents.BUILTIN_ID:
        # 内置执行器没有「家族」：它能用任何一条 Key 连接，只认显式指定（没有「当前选中」这回事）
        if pid == SIWC_CONNECTION_ID:
            return siwc_record()
        return lookup(pid) if pid else None
    rec = get(pid) if pid else get(active_id(agent))
    if rec is None or rec.get("agent") != agent:
        return None
    if not pid and builtin_only(rec):
        return None  # 「当前选中」的只走内置的记录不是 CLI 的接口：CLI 不注入它（显式指到它由 `ai_bridge.run` 拒绝）
    return rec


def _toml(value: str) -> str:
    """codex `-c key=value` 的 value 按 TOML 解析，字符串必须带引号。
    JSON 字符串字面量与 TOML 基本字符串的转义规则在这里完全兼容。"""
    return json.dumps(value, ensure_ascii=False)


def spawn_overrides(
    agent: str, rec: dict | None, model: str | None = None, effort: str | None = None
) -> tuple[list[str], dict[str, str]]:
    """→ (追加到命令行的参数, 追加到环境的变量)。rec 为 None 时两者都空。`effort` 只有内置执行器用。"""
    if rec is None:
        return [], {}
    if agent == ai_agents.BUILTIN_ID:
        return _builtin_overrides(rec, model, effort)
    base_url = str(rec.get("base_url") or "").strip()
    api_key = str(rec.get("api_key") or "").strip()

    family = _family(agent)

    if family == FAMILY_ANTHROPIC:
        env: dict[str, str] = {}
        if base_url:
            env["ANTHROPIC_BASE_URL"] = base_url
        if rec.get("auth") == "oauth":
            # 账号登录：访问令牌走 Bearer（`ANTHROPIC_AUTH_TOKEN` → Authorization 头）。**不设**
            # `ANTHROPIC_API_KEY`——它会让 Claude Code 发 x-api-key（Kimi 社区报告会 401）；
            # 设成空串是为了盖掉用户 shell 里继承来的真 Anthropic 密钥，别把它发给第三方网关
            access = str((rec.get("oauth") or {}).get("access") or "").strip()
            if access:
                env["ANTHROPIC_AUTH_TOKEN"] = access
            env["ANTHROPIC_API_KEY"] = ""
        elif api_key:
            # 两个名字都给：不同网关认的字段不一样，多给一个不会有副作用
            env["ANTHROPIC_AUTH_TOKEN"] = api_key
            env["ANTHROPIC_API_KEY"] = api_key
        chosen = model or rec.get("default_model")
        if chosen:
            # 第三方网关基本不认 sonnet/opus 这些别名，把三档默认模型一起
            # 钉死，`--model` 之外的内部调用（小模型任务）才不会打到不存在的模型上
            for key in (
                "ANTHROPIC_MODEL",
                "ANTHROPIC_DEFAULT_SONNET_MODEL",
                "ANTHROPIC_DEFAULT_OPUS_MODEL",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL",
            ):
                env[key] = chosen
        return [], env

    if family == FAMILY_OPENAI:
        if not base_url or builtin_only(rec):
            # Codex 只认 Responses：Chat Completions 的记录绝不注入 Codex（空 = 不接管；调用方在 spawn 前另行拒绝）
            return [], {}
        pid = CODEX_PROVIDER_ID
        args = [
            "-c",
            f"model_provider={_toml(pid)}",
            "-c",
            f"model_providers.{pid}.name={_toml(rec.get('label') or pid)}",
            "-c",
            f"model_providers.{pid}.base_url={_toml(base_url)}",
            "-c",
            f"model_providers.{pid}.wire_api={_toml('responses')}",
            "-c",
            f"model_providers.{pid}.env_key={_toml(CODEX_KEY_ENV)}",
        ]
        env = {CODEX_KEY_ENV: api_key} if api_key else {}
        return args, env

    return [], {}


#: 家族 → 内置执行器的线上协议名（`agent_runner.wires.WIRES` 的键）
_BUILTIN_WIRE = {FAMILY_ANTHROPIC: "anthropic", FAMILY_OPENAI: "openai-responses"}


def builtin_conn(rec: dict | None, model: str | None = None) -> dict | None:
    """这条记录内置循环能不能直接用 → `{wire, base_url, api_key, model, auth}`（带密钥 / 令牌，只给 spawn 注入 /
    `fixsession.build_model` 用）或 None。`auth` = `"key"`（x-api-key + Bearer 都给）| `"bearer"`（账号登录的访问令牌，只发 Bearer）。

    **判据只在这一处**（改图的 `spawn_overrides("builtin")`、AI 修复的 `fixsession.connection()`、连接视图的路由都问它）：
    有 Key（账号登录的记录看访问令牌）、有型号、地址合规（`check_base_url`：https 或本机回环）、不是不兼容的旧记录、家族认得。
    账号登录记录的令牌可能快过期：spawn 之前由 `ai_oauth.ensure_fresh` 刷新（这里只看有没有令牌 + 刷新令牌）。"""
    if is_siwc(rec):
        return _siwc_conn(rec, model)
    if not rec or incompatibility(rec):
        return None
    if hosted_ai.is_hosted(rec):
        # 虚拟连接：型号固定、没有用户 Key；没开任务前是占位（`api_key` 空，`hosted_ai.needs_task`），开了任务带通行证与上限
        return hosted_ai.conn_of(rec)
    wire = protocol_of(rec)
    chosen = (
        str(model or "").strip()
        or str(rec.get("default_model") or "").strip()
        or next(iter(rec.get("models") or []), "")
    )
    if rec.get("auth") == "oauth":
        oauth = rec.get("oauth") if isinstance(rec.get("oauth"), dict) else {}
        key = str(oauth.get("access") or "") if oauth.get("refresh") else ""
        auth = "bearer"
    else:
        key, auth = str(rec.get("api_key") or ""), "key"
    base = str(rec.get("base_url") or "")
    if wire and chosen and key and check_base_url(base) is None:
        conn = {
            "wire": wire,
            "base_url": base,
            "api_key": key,
            "model": chosen,
            "auth": auth,
            "provider_id": str(rec.get("id") or ""),
        }
        fb = fallback_routes(rec, chosen)
        if fb:
            conn["fallbacks"] = fb
        field = chat_token_field(rec, chosen) if wire == PROTOCOL_CHAT else None
        if field:
            conn["token_field"] = field
        return conn
    return None


def _is_custom(rec: dict) -> bool:
    """用户自填的地址（不在厂商目录里）：目录厂商只说自己那一种协议，自填中转站才可能换协议。"""
    return (
        ai_catalog.icon_for(str(rec.get("agent") or ""), str(rec.get("base_url") or ""))
        == ai_catalog.GENERIC_ICON_KEY
    )


def fallback_routes(rec: dict, model: str | None = None) -> list[tuple[str, str]]:
    """第一轮「协议不对」时 runner 按序换的备选 `[(协议, 地址)]`（`--fallback`）：只给自填地址（目录厂商 / 账号登录不给）；
    其余两种协议，地址按协议换算（OpenAI 系带 `/v1`、Anthropic 系去 `/v1`），**同 scheme / 主机 / 端口**（runner 要求）；
    顺序同探测（`ai_probe.order`）。"""
    if rec.get("auth") == "oauth" or not _is_custom(rec):
        return []
    from . import ai_probe  # 函数内 import：ai_probe 依赖本模块

    own, base = protocol_of(rec), str(rec.get("base_url") or "")
    return [
        (p, ai_probe.candidates(p, base)[-1])
        for p in ai_probe.order(base, str(model or ""), None)
        if p != own
    ]


def apply_runtime_report(
    pid: str, *, model: str, report: dict, base_url: str | None = None
) -> dict | None:
    """一次真实运行结束后，把 runner `done` 事件的自救回报（`wire_used` / `wire_switched_from` / `dropped_fields` /
    `token_field`）落进记录 → 新记录；没有可落的 / 记录没了 / 运行期间地址或型号被改 → None。**在运行结束之后写，不在执行中途改。**

    * `wire_used` ≠ 记录的协议（换协议成功）：改 `protocol` / `agent` / `base_url`（换算后的）；
    * 协议没换但有 `token_field` / `dropped_fields`：并进 `protocol_ok`（chat 的长度字段下次起跑就用；被剥的字段记下，
      runner 暂不支持「起跑即不发」，所以只记录）；
    * 有成功回复 = 对话真通了：清掉 `last_error` / `probe_reason`。"""
    used = report.get("wire_used")
    if used not in PROTOCOLS:
        return None
    drops = [f for f in (report.get("dropped_fields") or []) if f in _DROPPABLE]
    field_ = (
        report.get("token_field")
        if report.get("token_field")
        in (
            "max_tokens",
            "max_completion_tokens",
        )
        else None
    )

    def tx(ai: dict):
        providers = _providers_in(ai)
        idx = next((i for i, p in enumerate(providers) if p.get("id") == pid), -1)
        if idx < 0:
            return {}, None
        cur = providers[idx]
        cur_model = str(cur.get("default_model") or "").strip() or next(
            iter(cur.get("models") or []), ""
        )
        if (model and cur_model != model) or cur.get("auth") == "oauth":
            return {}, None
        if base_url is not None and str(cur.get("base_url") or "").rstrip("/") != str(
            base_url
        ).rstrip("/"):
            return {}, None  # 运行期间用户改了地址：回报说的是旧地址，不写
        model_ = model or cur_model
        from . import ai_probe

        new = {k: v for k, v in cur.items() if k not in ("last_error", "probe_reason")}
        base = str(cur.get("base_url") or "").rstrip("/")
        if used != protocol_of(cur):
            if not _is_custom(cur) or _PROTOCOL_AGENT[used] is None:
                return {}, None  # 目录厂商不传备选，不该发生；不信就不写
            base = ai_probe.candidates(used, base)[-1]
            new.update(protocol=used, agent=_PROTOCOL_AGENT[used], base_url=base)
            old = {}
        else:
            old = cur.get("protocol_ok") if isinstance(cur.get("protocol_ok"), dict) else {}
        ok = {"base_url": base, "model": model_, "protocol": used}
        if used == PROTOCOL_CHAT and (field_ or old.get("token_field")):
            ok["token_field"] = field_ or old["token_field"]
        merged = list(dict.fromkeys([*(old.get("dropped_fields") or []), *drops]))
        if merged:
            ok["dropped_fields"] = merged
        new["protocol_ok"] = ok
        if _PROTOCOL_FAMILY[used] == FAMILY_OPENAI:
            new["api_root_ok"] = base
        providers[idx] = _clean(new)
        return {"providers": providers}, providers[idx]

    return _update(tx)


def chat_token_field(rec: dict, model: str) -> str | None:
    """openai-chat 的长度上限字段：探测时服务商明确要 `max_completion_tokens` 才记（`protocol_ok.token_field`，地址 / 型号对得上才有效）；
    官方 OpenAI（api.openai.com）的 o 系列只认它。其余 None = 默认 `max_tokens`（兼容网关通用）。"""
    ok = rec.get("protocol_ok")
    if isinstance(ok, dict) and ok.get("model") == model and ok.get("token_field"):
        return str(ok["token_field"])
    if _host(rec) == "api.openai.com" and re.match(r"o\d", model.strip(), re.IGNORECASE):
        return "max_completion_tokens"
    return None


class EffortResolver:
    """内置执行器在「这个地址 + 这个型号」上的思考强度：**连接视图（展示给用户的档位）与发送前的核对共用这一个**，不分两套。

    * 只有官方 API 来源（`ai_catalog` 的 `effort_origins`）才有；第三方网关一律没有（不确定就不给，宁可不显示也不发对方不认的字段）；
    * 官方来源先查 CLI 自己的型号目录缓存（`CodexAgent._catalog()` / `ClaudeAgent._catalog()`，现有代码已在只读这两份型号元数据，
      不涉及凭据）：型号命中就**原样**用它给的档位与默认档（含 minimal / xhigh 等，CLI 目录说支持就支持；目录明确给了空 = 没有档位）；
      目录读不到 / 型号不在目录里，才退回 `ai_catalog` 里按官方文档核对过的保守表；
    * 最后按线上协议能发的取值过滤（anthropic：low/medium/high/xhigh/max；Responses：minimal/low/medium/high/xhigh）。
    构造时只读一次 CLI 目录（连接视图要对每个型号各问一次）。"""

    def __init__(self, agent: str, base_url: str):
        self.agent, self.base_url = agent, base_url
        self.official = ai_catalog.is_effort_origin(agent, base_url)
        self._wire = _BUILTIN_WIRE.get(str(_family(agent)))
        self._cli: dict[str, ai_agents.ModelDetail] = {}
        if self.official:
            cat = ai_agents.get_agent(agent)
            try:
                if isinstance(cat, ai_agents.CodexAgent):
                    details = cat._catalog()
                elif isinstance(cat, ai_agents.ClaudeAgent):
                    details = cat._catalog()[0]
                else:
                    details = []
            except Exception:  # noqa: BLE001 - 读不到 = 退回文档表
                details = []
            self._cli = {d.id: d for d in details if d.efforts_known}

    def support(self, model: str | None) -> dict:
        """→ `{"efforts": [...], "default": 默认档位 | None}`。"""
        if not self.official:
            return {"efforts": [], "default": None}
        hit = self._cli.get(str(model or "").strip())
        if hit is not None:
            efforts, default = list(hit.efforts), hit.default_effort
        else:
            sup = ai_catalog.effort_support(self.agent, self.base_url, model)
            efforts, default = sup["efforts"], sup["default"]
        allowed = ANTHROPIC_EFFORTS if self._wire == "anthropic" else RESPONSES_EFFORTS
        efforts = [e for e in efforts if e in allowed]
        return {"efforts": efforts, "default": default if default in efforts else None}


def builtin_effort_args(rec: dict, effort: str | None, model: str | None = None) -> list[str]:
    """思考强度 → 内置执行器的参数。只有 `EffortResolver` 对「这个地址 + 这个型号」确认支持的档位才发，其余一律不发
    （不支持 adaptive thinking 的型号带上 `thinking` 会 400）：
    anthropic wire → `--effort X --thinking adaptive`（`output_config.effort` + `thinking:{type:adaptive}`，这些型号都是自适应思考；不发 `disabled`）；
    openai-responses → `--effort X`（`reasoning.effort`）。"""
    if not effort:
        return []
    agent, base = str(rec.get("agent") or ""), str(rec.get("base_url") or "")
    chosen = (
        str(model or "").strip()
        or str(rec.get("default_model") or "").strip()
        or next(iter(rec.get("models") or []), "")
    )
    resolver = EffortResolver(agent, base)
    if effort not in resolver.support(chosen)["efforts"]:
        return []
    if resolver._wire == "anthropic":
        return ["--effort", effort, "--thinking", "adaptive"]
    return ["--effort", effort]


def _builtin_overrides(
    rec: dict, model: str | None, effort: str | None = None
) -> tuple[list[str], dict[str, str]]:
    """内置执行器的注入：地址 / 型号 / 协议名进 argv，**密钥（或账号登录的令牌）只进环境变量**（不进 argv / 日志 / 事件）。不可用 → 两者皆空。"""
    if is_siwc(rec):
        return siwc_overrides(rec, model, effort)
    conn = builtin_conn(rec, model)
    if conn is None:
        return [], {}
    args = ["--wire", conn["wire"], "--base-url", conn["base_url"], "--model", conn["model"]]
    if conn.get("token_field"):
        args += ["--max-tokens-field", conn["token_field"]]
    for wire, base in conn.get("fallbacks") or ():
        args += ["--fallback", f"{wire}={base}"]  # 第一轮「协议不对」时换（自填地址才有；同主机）
    if conn["auth"] == "bearer":
        args += ["--auth", "bearer"]
    lim = conn.get("limits")
    if lim:  # Tavotto Agent：网关开任务时下发的单任务上限（ADR 0200 §六），比自带 Key 的默认紧
        args += [
            "--max-turns",
            str(lim["max_turns"]),
            "--max-total-tokens",
            str(lim["max_total_tokens"]),
            "--max-output-tokens",
            str(lim["max_output_tokens"]),
        ]
    args += builtin_effort_args(rec, effort, conn["model"])
    return args, {ai_agents.BUILTIN_KEY_ENV: conn["api_key"]}


# --------------------------------------------------------------------------- Sign in with ChatGPT（ADR 0209 §四）
#: SIWC 连接 id：不以 `sub:` 开头（与 Codex 登录态、「订阅类不可管理」判据都不混），也不是任何 provider 记录的 id
SIWC_CONNECTION_ID = "siwc:chatgpt"


def is_siwc(rec: dict | None) -> bool:
    return bool(rec) and rec.get("auth") == "siwc" and rec.get("id") == SIWC_CONNECTION_ID


def siwc_record() -> dict | None:
    """SIWC 的**虚拟**记录（不在 `ai.providers[]` 里，没有令牌字段）：开关开且有已登录、许可订阅额度的账号才有。
    它不在 `list_providers()` 里：保存时探测、Key 的增删改结构上碰不到它；「挑第一个能用的连接」（`ai_connections.first_key_connection`）在所有 Key 之后显式取它
    （ADR 0209 §七：SIWC 与 API 体验相同）。"""
    from . import siwc_store  # 函数内 import：不让 provider 记录模块在 import 时就碰 SIWC 存储
    from .agent_runner import siwc_wire

    if not siwc_wire.enabled():
        return None
    st = siwc_store.public_status()
    if not st.get("signed_in") or not st.get("plan_usage_enabled"):
        return None
    models = [m["id"] for m in st.get("models") or []]
    return {
        "id": SIWC_CONNECTION_ID,
        "auth": "siwc",
        # 不是任何 CLI 家族：按 `agent` 分流的路径（家族判断、Codex 注入、不兼容检查）一律碰不到它
        "agent": ai_agents.BUILTIN_ID,
        "label": "ChatGPT",
        "models": models,
        "default_model": models[0] if models else None,
    }


def _siwc_conn(rec: dict, model: str | None) -> dict | None:
    """SIWC 的 `builtin_conn` 形状：协议 / 地址写死（`siwc_wire`），**不带令牌**（spawn 前由 `siwc_overrides` 现取），无 fallback、无 effort。"""
    from .agent_runner import siwc_wire

    chosen = str(model or "").strip() or str(rec.get("default_model") or "").strip()
    if not chosen or not siwc_wire.enabled():
        return None
    return {
        "wire": siwc_wire.WIRE_NAME,
        "base_url": siwc_wire.BASE_URL,
        "api_key": "",
        "model": chosen,
        "auth": "bearer",
        "provider_id": SIWC_CONNECTION_ID,
    }


def is_siwc_conn(conn: dict | None) -> bool:
    """`builtin_conn` 形状的连接是不是 SIWC 的（AI 修复 / 结构化调用拿到的那种）。"""
    return bool(conn) and conn.get("provider_id") == SIWC_CONNECTION_ID


def siwc_conn_with_token(conn: dict, *, min_valid_s: int | None = None) -> dict | None:
    """给 SIWC 连接装上一个够新的访问令牌（不够新就刷新，可能联网）。拿不到（没登录 / 没许可额度 / 暂时失败）→ None。
    令牌只进返回的 dict（与 Key 连接的 `api_key` 同一出口：只给 `fixsession.build_model`），不落盘、不进日志。"""
    from . import siwc_auth, siwc_login

    try:
        token = siwc_login.provider().access_token(
            min_valid_s=siwc_auth.MIN_VALID_S if min_valid_s is None else min_valid_s
        )
    except (siwc_auth.NeedsLogin, siwc_auth.TokenUnavailable):
        return None
    return {**conn, "api_key": token}


def siwc_efforts(model: str | None) -> list[str]:
    """SIWC 某个型号能选的思考强度（登录 / 刷新型号时从 `/v1/models` 缓存的那份；没缓存 = 空 = 不发）。"""
    from . import siwc_store

    for m in siwc_store.public_status().get("models") or []:
        if m.get("id") == model:
            return list(m.get("efforts") or [])
    return []


def siwc_overrides(
    rec: dict, model: str | None, effort: str | None = None
) -> tuple[list[str], dict[str, str]]:
    """SIWC 的内置执行器注入：专用 argv（满足 `siwc_wire.runner_args_ok`：Bearer、官方地址、无 `--fallback` / `--thinking`，`--effort` 只给型号声明过的档位）；
    令牌（`siwc_login.provider().access_token`）与开关只进环境变量。拿不到令牌 → 两者皆空（调用方据此拒绝起跑）。"""
    from . import siwc_auth, siwc_login
    from .agent_runner import siwc_wire

    conn = _siwc_conn(rec, model)
    if conn is None:
        return [], {}
    try:
        token = siwc_login.provider().access_token(min_valid_s=siwc_auth.MIN_VALID_S)
    except (siwc_auth.NeedsLogin, siwc_auth.TokenUnavailable):
        return [], {}
    args = [
        "--wire",
        conn["wire"],
        "--base-url",
        conn["base_url"],
        "--model",
        conn["model"],
        "--auth",
        "bearer",
    ]
    if effort and effort in siwc_efforts(conn["model"]):
        args += [
            "--effort",
            effort,
        ]  # 只发这个型号声明过的档位（与 Key 连接的 builtin_effort_args 同一口径：不确定就不发）
    return args, {ai_agents.BUILTIN_KEY_ENV: token, siwc_wire.ENV_FLAG: "1"}


def create(rec: dict) -> dict:
    """**新增**一条（不合并进同 id 的旧记录）：id 已被占用就顺延成 `<id>-2`。→ 规范化后的记录（带密钥，内部用）。"""
    rec = {k: v for k, v in rec.items() if k not in ("auth", "oauth")}

    def tx(ai: dict):
        providers = _providers_in(ai)
        created = _clean(rec, {p.get("id") for p in providers})
        return {"providers": [*providers, created]}, created

    return _update(tx)


def models_for(agent: str, pid: str | None = None) -> list[str]:
    rec = resolve(agent, pid)
    return list(rec.get("models") or []) if rec else []


def live_models(
    pid: str | None, base_url: str | None, api_key: str | None, *, refresh: bool = False
) -> dict:
    """对一条接口取服务商实时型号列表（`GET {base_url}/v1/models`，见 `ai_catalog.live_models`）。

    `pid` 指向已存接口时，没给的 `base_url` / `api_key` 用已存值补（界面从不回显密钥）；
    都给了就用给的（新建接口还没保存时也能先试）。拿不到 → `source: "none"` + 原因码，
    调用方退回预设的 `models` / 用户已填的列表；永不抛。"""
    saved = get(pid) or {}
    url = str(base_url or "").strip() or str(saved.get("base_url") or "")
    key = str(api_key or "").strip()
    if not key:
        # 已存密钥只发往已存地址的同源（scheme + host + 端口）：改了地址就必须重新填密钥，
        # 否则「改 URL 后点获取」会把旧密钥送到另一个主机。后端判，不靠前端。
        saved_key = str(saved.get("api_key") or "")
        if saved_key:
            want = ai_catalog.origin_of(url)
            if want is None or want != ai_catalog.origin_of(str(saved.get("base_url") or "")):
                return {"models": [], "source": "none", "reason": "key_origin_mismatch"}
            key = saved_key
    return ai_catalog.live_models(str(pid or ""), url, key, refresh=refresh)
