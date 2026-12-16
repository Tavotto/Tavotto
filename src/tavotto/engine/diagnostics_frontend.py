"""前端诊断载荷的**服务端第二道校验**（ADR 0016 §8 / §10）。

前端已经脱敏过一遍（`web/src/diagnostics/sanitize.ts` 的字段 allowlist）。
这里再来一遍**不是**因为不信任自己的前端，而是因为这个端点接受的是**请求体**
——「结构性防线」的意思就是「就算调用方把整条路径塞进来也走不出这一步」，
与 `/api/telemetry/event` 同一套理由。

两侧的判据**刻意不一样**，这样它们才是两道防线而不是一道的复读：

    前端：这种事件**允许哪些字段**（按事件类型逐字段的表）
    后端：任何字段的**值只能是什么形状**（无自由文本、无未知容器）

后端这一侧的核心规则只有一条：**字符串必须是短技术标识**
（`^[A-Za-z0-9_.:-]{1,64}$`，且过一遍既有的密钥/路径脱敏器且不被改动）。
「Experimental results for Fig. 3」有空格，出局；`/Users/alice/paper.py` 有
斜杠，出局；`sk-live-…` 字符集过得了，但 `_redact_text` 会把它改写掉，
一旦被改写整条字段丢弃。

纯标准库，Flask 父进程 import（边界同 diagnostics.py）。
"""

from __future__ import annotations

import json
import re

# 表示法枚举的**唯一出处**。这里按包名 import（Flask 侧的写法）；worker 侧
# 那几个模块是平铺 import 它——同一个文件，两条 sys.path 纪律，见
# `previewbudget` 模块头。它是纯标准库，不会把科学栈拖进 Flask 进程。
from tavotto.engine import previewbudget

#: **逐事件的字段名 allowlist**：每种事件只允许自己的那些字段。
#:
#: 一开始这里是一张**扁平**的名字集合（不管哪个事件，只问「这个名字在不在册」），
#: 理由是「不复制前端那种逐事件的表，免得两边分叉」。评审指出那样不够：
#: `code` 是 render.error 的合法字段，扁平表于是允许
#: `{"type": "diagnostics.export", "code": "SUPER_SECRET_PAPER_TITLE_12345"}`
#: ——字段名在册、值是 token 形状，两道判据都过得了。而 AGENTS.md 里写着
#: 「后端是独立的结构性隐私边界」，那句话就必须有代码兑现它。
#:
#: 分叉风险不是靠「不写这张表」解决的，是靠
#: `test_event_fields_match_frontend_schema` 逐事件比对解决的：它用大括号配对
#: 直接读 sanitize.ts，两边少一个字段就红。
EVENT_FIELDS: dict[str, frozenset[str]] = {
    "align.blocked": frozenset(
        {"authority_variant", "display_variant", "document_variant", "mode", "panel", "reason"}
    ),
    "align.commit": frozenset(
        {
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact_authority",
            "input_geometry",
            "mode",
            "move_count",
            "output_geometry",
            "panel",
            "patch_count",
            "selected_count",
        }
    ),
    "align.noop": frozenset({"mode", "panel", "reason"}),
    "align.request": frozenset(
        {
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact_authority",
            "input_geometry",
            "mode",
            "panel",
            "selected_count",
        }
    ),
    "authority.ready": frozenset({"authority_variant", "document_variant", "panel"}),
    "authority.unavailable": frozenset({"authority_variant", "document_variant", "panel"}),
    "axes.drag.begin": frozenset(
        {
            "anchor_from_document",
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "prop",
        }
    ),
    "axes.drag.commit": frozenset(
        {
            "authority_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "patch_count",
            "prop",
        }
    ),
    "diagnostics.export": frozenset({"panel_count", "trace_count"}),
    "display.source_changed": frozenset(
        {
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact",
            "file",
            "panel",
            "render_status",
            "stale",
        }
    ),
    "document.commit": frozenset(
        {
            "document_hash_after",
            "document_hash_before",
            "future_count",
            "label_key",
            "past_count",
            "patch_count",
            "patches",
            "txn_open",
        }
    ),
    "element.drag.begin": frozenset(
        {
            "anchor_from_document",
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "prop",
        }
    ),
    "element.drag.cancel": frozenset({"cancelled", "gid", "panel"}),
    "element.drag.commit": frozenset(
        {
            "authority_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "patch_count",
            "prop",
        }
    ),
    "invariant.violation": frozenset(
        {"authority_variant", "display_variant", "document_variant", "kind", "operation", "panel"}
    ),
    "layout_version.restore.complete": frozenset(
        {
            "auto_backup_created",
            "document_hash_after",
            "document_hash_before",
            "future_count",
            "past_count",
            "version",
        }
    ),
    "layout_version.restore.request": frozenset(
        {"document_hash", "future_count", "past_count", "version"}
    ),
    "layout_version.save": frozenset({"auto", "document_hash", "version"}),
    "preview.begin": frozenset({"history_mode", "panel", "render_variant", "session"}),
    "preview.cancel": frozenset({"duration_ms", "panel", "reason", "session"}),
    "preview.commit": frozenset(
        {"await_variant", "panel", "patch_count", "render_variant", "session"}
    ),
    "preview.retire": frozenset({"duration_ms", "panel", "reason", "session"}),
    "redo.complete": frozenset(
        {
            "document_hash_after",
            "document_hash_before",
            "future_count",
            "label_key",
            "ok",
            "past_count",
        }
    ),
    "redo.request": frozenset({"future_count", "past_count", "txn_open"}),
    "render.error": frozenset({"code", "duration_ms", "file", "variant"}),
    "render.request": frozenset({"file", "policy", "preview_dpi", "variant"}),
    "render.stale": frozenset({"file", "variant_count"}),
    "render.success": frozenset(
        {"duration_ms", "element_count", "file", "rev", "size_mm", "variant", "warning_count"}
    ),
    "render.svg_evicted": frozenset({"bytes", "file", "scope", "variant"}),
    "resize.begin": frozenset(
        {
            "anchor_from_document",
            "authority_variant",
            "display_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "prop",
        }
    ),
    "resize.commit": frozenset(
        {
            "authority_variant",
            "document_variant",
            "exact_authority",
            "gid",
            "panel",
            "patch_count",
            "prop",
        }
    ),
    "selection.changed": frozenset(
        {"object_count", "panel", "selected_count", "selected_gids", "selection_kind"}
    ),
    "transaction.begin": frozenset({"label_key", "replaced_open_txn"}),
    "transaction.cancel": frozenset({"label_key", "patch_count"}),
    "transaction.end": frozenset({"document_hash_after", "label_key", "past_count", "patch_count"}),
    "undo.complete": frozenset(
        {
            "document_hash_after",
            "document_hash_before",
            "future_count",
            "label_key",
            "ok",
            "past_count",
        }
    ),
    "ui.unexpected_error": frozenset({"error_name", "message_hash", "source"}),
    # 系统菜单命令在还没打开项目时被忽略（来信 TVM-3W7D）：operation 是菜单 action id（小写操作键）
    "menu.ignored": frozenset({"operation", "project_phase"}),
    "undo.request": frozenset({"future_count", "past_count", "txn_open"}),
}

#: 事件类型集合就是上表的键——**不再单独维护第二份**
EVENT_TYPES: frozenset[str] = frozenset(EVENT_FIELDS)

#: 取值是闭集的字段。开集的标识（label_key / prop / code / operation / mode）
#: 靠形状规则 + 上面那张逐事件表约束「哪个事件允许放什么」。
_ENUM_FIELDS: dict[str, frozenset[str]] = {
    # **值取自 `previewbudget`，不手写第二份**：这里手写一遍的话，哪天加一档
    # 表示法，诊断会把它整条 reject 成 None，而没有任何地方会报错——读包的人
    # 看到的是「这个面板没有 preview_mode」，一个指向完全错误方向的线索。
    "preview_mode": frozenset(previewbudget.MODES),
    "preview_reason": frozenset(previewbudget.REASONS),
    "policy": frozenset({"immediate", "defer", "none", "sync"}),
    "render_status": frozenset({"idle", "rendering", "ready", "error"}),
    "selection_kind": frozenset({"none", "element", "object", "mixed"}),
    "history_mode": frozenset({"gesture", "granular"}),
    # 新手教程状态（`tavotto.onboarding`）：与前端 `OnboardingStatus` 严格同源
    "status": frozenset({"not_started", "active", "paused", "completed", "skipped"}),
    # `ui.unexpected_error`（ADR 0118 补充 2026-10-14）：来源与内建错误名都是闭集，
    # 与前端 `UNEXPECTED_ERROR_SOURCES` / `UNEXPECTED_ERROR_NAMES` 严格同源（test_unexpected_error_enums_match_frontend）
    "source": frozenset({"boundary", "window_error", "unhandled_rejection", "engine_500"}),
    # `menu.ignored` 的项目阶段：与前端 `MENU_IGNORED_PHASES` 严格同源（test_menu_ignored_phases_match_frontend）
    "project_phase": frozenset({"none", "loading"}),
    "error_name": frozenset(
        {
            "TypeError",
            "RangeError",
            "ReferenceError",
            "SyntaxError",
            "EvalError",
            "URIError",
            "Error",
            "DOMException",
            "AbortError",
            "other",
        }
    ),
    # `kind` 在事件里是不变式种类，在快照里是面板载体类型
    "kind": frozenset(
        {
            "geometry_authority_mismatch",
            "selected_gid_missing_from_exact_manifest",
            "standalone_action_inside_unrelated_transaction",
            "document_display_variant_diverged",
            "undo_complete_but_authority_stale",
            "preview_session_survived_commit",
            "matplotlib",
            "image",
            "runtime",
            "unknown",
        }
    ),
    # 对齐被拒 / 对齐空操作 / preview 收尾，三处的原因合起来
    "reason": frozenset(
        {
            "authority_unavailable",
            "authority_stale",
            "no_manifest",
            "panel_missing",
            "empty_selection",
            "no_geometry_change",
            "nothing_to_write",
            "pointer_cancel",
            "committed",
            "authority_swapped",
            "authority_failed",
            "reset",
        }
    ),
}

#: 硬上限。超出一律**截断而不是失败**——用户点导出是为了拿到一个包，
#: 因为 trace 太长而两手空空是最糟的结果。截断的事实记进 manifest。
MAX_EVENTS = 300
MAX_REQUEST_BYTES = 512 * 1024
MAX_STRING = 64
MAX_LIST = 64
MAX_DEPTH = 6
MAX_FIELDS = 32
MAX_PANELS = 64
MAX_INT = 1_000_000_000
#: 时间戳单独给上界。epoch 毫秒现在就是 1.7e12，用 MAX_INT 卡它等于把
#: **每一条**事件都判为非法。4e12 ≈ 公元 2096 年。
MAX_TIMESTAMP = 4_000_000_000_000

#: 字段名：我们自己定的 snake_case，不接受别的形状
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
#: 值：短技术标识。**没有任何一条路径能让自由文本通过**
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

#: **身份字段必须是 hash**。
#:
#: 光有 `_TOKEN_RE` 不够：`SUPER_SECRET_PAPER_TITLE_12345` 也是全大写加下划线
#: 加数字，字符集完全合法——后端没法从形状上判断它是个标识还是用户的论文标题。
#: 但**身份字段**我们知道它该长什么样：`doc:81af27cc9d10`。按字段名把这条更强
#: 的判据加上去，就把「标识位上出现内容」这一类整个堵死，而且不需要在后端复制
#: 一份前端的逐事件字段表（那份表迟早与前端分叉）。
_HASH_VALUE_RE = re.compile(r"^[a-z_]+:[0-9a-f]{8,16}$")
#: 内部操作键 / 历史标签 key：没有冒号，比 token 更紧
_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,48}$")
#: 技术 gid：**小写字母开头、不含大写**。理由与前端 sanitize.ts 的同名判据一致
#: ——gid 是少数几个原样进包的字符串，只按字符集判断挡不住全大写的内容串。
_GID_RE = re.compile(r"^[a-z][a-z0-9_.:-]{0,63}$")
#: 必须全小写的字段（操作键）。形状规则，不是名单
_LOWER_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,47}$")
_LOWER_FIELDS = frozenset({"mode", "operation"})
_HASH_FIELD_EXACT = frozenset(
    {
        "panel",
        "file",
        "session",
        "version",
        "active_panel",
        "document_hash",
        "variant",
    }
)


def _is_hash_field(name: str) -> bool:
    return name in _HASH_FIELD_EXACT or name.endswith("_hash") or name.endswith("_variant")


def _hash_or_none(value):
    """身份字段：要么是合法 hash，要么什么都不是。**不做「顺手替它 hash」**
    ——那会让「调用点忘了 hash」永远不被发现。"""
    if value is None:
        return None
    if isinstance(value, str) and _HASH_VALUE_RE.match(value):
        return value
    raise _Reject("hash shape")


#: 复合值（patch 身份 / 几何目标）允许的键
_PATCH_KEYS = frozenset({"gid", "prop", "domain"})
_GEOM_KEYS = frozenset({"gid", "bbox", "anchor"})


class _Reject(Exception):
    """这个值过不了判据。只在模块内部用，绝不把收到了什么回声给调用方。"""


def _scalar(value, redact):
    """标量：bool / int / float / None / 短技术标识串。其余一律拒绝。"""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if not -MAX_INT <= value <= MAX_INT:
            raise _Reject("int range")
        return value
    if isinstance(value, float):
        # NaN / inf 进 JSON 是非法的，而且它们只可能来自算错的几何
        if value != value or value in (float("inf"), float("-inf")):
            raise _Reject("float")
        return round(value, 6)
    if isinstance(value, str):
        if len(value) > MAX_STRING or not _TOKEN_RE.match(value):
            raise _Reject("string shape")
        # 既有的密钥 / 主目录 / 用户名脱敏器。**被改动过就整条丢弃**——
        # 一个本该是技术标识的字段里出现了需要脱敏的东西，那它就不是
        # 技术标识，写个 *** 进去只会让人以为这里本来有个有效的 id
        if redact(value) != value:
            raise _Reject("sensitive")
        return value
    raise _Reject("type")


def _compound(value, allowed_keys, redact, depth):
    if not isinstance(value, dict):
        raise _Reject("compound")
    out = {}
    for key, item in value.items():
        if key not in allowed_keys:
            raise _Reject("compound key")
        # 复合值里的 gid 走的是与顶层同一条 gid 判据——只在顶层把关，
        # 几何目标里的 gid 就成了绕过去的近路
        if key == "gid":
            if not isinstance(item, str) or not _GID_RE.match(item):
                raise _Reject("gid shape")
            out[key] = item
            continue
        out[key] = _value(item, redact, depth + 1)
    if not out:
        raise _Reject("compound empty")
    return out


def _value(value, redact, depth=0):
    if depth > MAX_DEPTH:
        raise _Reject("depth")
    if isinstance(value, list):
        if len(value) > MAX_LIST:
            value = value[:MAX_LIST]
        return [_value(v, redact, depth + 1) for v in value]
    if isinstance(value, dict):
        keys = set(value)
        # 只认两种复合形状：patch 身份与几何目标。别的字典一律不认识
        if keys <= _PATCH_KEYS:
            return _compound(value, _PATCH_KEYS, redact, depth)
        if keys <= _GEOM_KEYS:
            return _compound(value, _GEOM_KEYS, redact, depth)
        raise _Reject("dict shape")
    return _scalar(value, redact)


def sanitize_event(raw, redact) -> dict | None:
    """一条 trace 事件。任何一处过不了判据就**整条丢弃**，不做部分保留。

    部分保留在这里是错的：一条缺了关键字段的事件读起来像「当时确实没有这个
    值」，而真相是「那个值被我们扔了」——那会把读包的人引到错误的结论上。
    """
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    allowed = EVENT_FIELDS.get(kind) if isinstance(kind, str) else None
    if allowed is None:
        return None
    try:
        seq = raw.get("seq")
        ts = raw.get("ts")
        t_ms = raw.get("t_ms")
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (seq, ts, t_ms)):
            return None
        if not (0 <= seq <= MAX_INT and 0 <= ts <= MAX_TIMESTAMP and 0 <= t_ms <= MAX_INT):
            return None
        out = {"seq": seq, "ts": ts, "t_ms": t_ms, "type": kind}
        fields = 0
        for key, value in raw.items():
            if key in ("seq", "ts", "t_ms", "type"):
                continue
            fields += 1
            if fields > MAX_FIELDS or not _FIELD_RE.match(str(key)):
                return None
            if str(key) not in allowed:
                # 这个事件不认识这个字段名：**整条事件丢弃**。留下「除了这个
                # 字段之外」的半条会让读包的人以为那就是全部
                return None
            name = str(key)
            if _is_hash_field(name):
                out[key] = _hash_or_none(value)
            elif name in _ENUM_FIELDS:
                # 闭集字段：不在表里就整条丢。这是 `selection_kind:
                # "SUPER_SECRET_…"` 那一类唯一挡得住的地方
                if value not in _ENUM_FIELDS[name]:
                    raise _Reject("enum")
                out[key] = value
            elif name in _LOWER_FIELDS:
                # `mode` / `operation` 是我们自己写死的操作键，实际取值全是小写
                # （left / centerh / align.left / scale.group）。要求小写就足以
                # 把 `SUPER_SECRET_…` 这类全大写内容串挡在外面，而且是**形状规则
                # 不是名单**——加一个新的对齐模式不需要回来改这里。
                # `label_key` / `prop` / `code` 不在此列：它们是驼峰的开集标识
                # （setProp / moveElement / fontsize），只能靠前端那张逐事件的
                # 字段表约束「哪个字段允许放什么」。
                if (
                    not isinstance(value, str)
                    or not _LOWER_RE.match(value)
                    or redact(value) != value
                ):
                    raise _Reject("lower field")
                out[key] = value
            else:
                out[key] = _value(value, redact)
        return out
    except _Reject:
        return None


def sanitize_trace(raw, redact) -> tuple[list[dict], bool]:
    """整条 trace。返回 (事件列表, 有没有被截断)。

    截断保留**最近的** MAX_EVENTS 条：事故就在末尾，开头那些离得最远。
    """
    if not isinstance(raw, list):
        return [], False
    truncated = len(raw) > MAX_EVENTS
    tail = raw[-MAX_EVENTS:] if truncated else raw
    out = []
    for item in tail:
        clean = sanitize_event(item, redact)
        if clean is not None:
            out.append(clean)
    # 有条目在校验里被丢掉，同样算「这份 trace 不完整」——读包的人有权知道
    if len(out) != len(tail):
        truncated = True
    return out, truncated


#: frontend-state.json 的骨架。**按 schema 拉取，不遍历输入的键**
#: （与前端 serializeEvent 同一条纪律：多出来的字段是根本没被读过，
#: 而不是读了再丢掉）。
_SNAPSHOT_SHAPE = {
    "schema_version": "int",
    "session_ms": "int",
    "document": {
        "document_hash": "hash",
        "object_count": "int",
        "panel_count": "int",
        "canvas_count": "int",
        "history": {
            "past": "int",
            "future": "int",
            "txn_open": "scalar",
            "txn_label_key": "key",
        },
    },
    "selection": {
        "active_panel": "hash",
        "selection_kind": "enum",
        "element_count": "int",
        "element_gids": "gids",
        "object_count": "int",
    },
    "preview": {
        "active_sessions": "int",
        "settled": "scalar",
        "history_mode": "enum",
    },
    # issue #181 Session 05：JS 侧驻留的 SVG payload 与三档表示法的分布。
    # 全是计数与常量，没有一个字段带用户内容。
    # 新手教程状态的**结构摘要**（排查「为什么没弹新手教程」）：状态机取值、步骤内容版本、走过的步骤 id、欢迎页出现过没有、
    # 看过哪几类提示的**键名**（闭集 id，不带时间戳）。没有任何用户内容。
    "onboarding": {
        "status": "enum",
        "flow_version": "int",
        "completed_steps": "closed_list",
        "welcome_seen": "scalar",
        "hint_seen_keys": "closed_list",
    },
    "preview_memory": {
        "resident_svg_bytes": "int",
        "resident_svg_count": "int",
        "vector_panel_count": "int",
        "hybrid_panel_count": "int",
        "raster_panel_count": "int",
        "evicted_panel_count": "int",
        "budget_per_file": "int",
        "budget_global": "int",
    },
}

#: `closed_list` 字段的元素闭集（按字段名）：与前端 `STEP_IDS`（lib/onboarding/stepIds.ts）/ `HINT_KINDS`
#: （store/onboardingStore.ts）严格同源（test_onboarding_closed_sets_match_frontend）。不在闭集里的元素**逐个丢掉**：
#: 通用 `list` 只挡「像内容的串」，挡不住 `patient_123` 这种长得像技术标识的内容——第二道隐私边界要自己认得全集。
_CLOSED_LISTS: dict[str, frozenset[str]] = {
    "completed_steps": frozenset(
        {"data", "script", "figure", "open", "refine", "assistant", "export", "done"}
    ),
    "hint_seen_keys": frozenset(
        {
            "panel_editable",
            "panel_layout_only",
            "fast_edit_entered",
            "multi_select",
            "problem_found",
            "layout_page_bounds",
            # 动画卡提示（ADR 0177）：出过至少一次的也算「看过」
            "fit_canvas",
            "edge_crop",
            "ruler_guides",
            "shift_axis",
            "no_snap",
            "arrow_nudge",
            "shift_rotate",
            "dblclick_text",
            "shift_draw",
            "space_pan",
            "shift_multi",
            "shortcut_help",
            # 一键排版后拖分隔线（ADR 0199）
            "quick_layout",
        }
    ),
}

_PANEL_SHAPE = {
    "panel": "hash",
    "file": "hash",
    "kind": "enum",
    "override_count": "int",
    "document_variant": "hash",
    "display_variant": "hash",
    "authority_variant": "hash",
    "display_exact": "scalar",
    "exact_manifest_available": "scalar",
    "render_status": "enum",
    "stale": "scalar",
    "element_count": "int",
    "preview_mode": "enum",
    "preview_reason": "enum",
    "preview_svg_bytes": "int",
    "estimated_primitives": "int_or_none",
    "estimated_nodes": "int_or_none",
    "rasterized_artist_count": "int",
    "svg_resident": "scalar",
    "svg_evicted": "scalar",
}


def _pull(src, shape, redact):
    """按 shape **拉取**。src 不是 dict、字段缺失或过不了判据都退化成 None。"""
    out = {}
    for key, spec in shape.items():
        raw = src.get(key) if isinstance(src, dict) else None
        if isinstance(spec, dict):
            out[key] = _pull(raw if isinstance(raw, dict) else {}, spec, redact)
            continue
        try:
            if spec == "int":
                value = _scalar(raw, redact)
                out[key] = value if isinstance(value, int) and not isinstance(value, bool) else 0
            elif spec == "int_or_none":
                # **`None` 与 `0` 在这里不是一回事**：老后端没估过是 None，
                # 估出来是零个才是 0。`int` 那条会把 None 压成 0，于是「没估过」
                # 被读成「估出来是零」——正好是最误导人的那个方向。
                value = _scalar(raw, redact)
                out[key] = value if isinstance(value, int) and not isinstance(value, bool) else None
            elif spec == "hash":
                out[key] = _hash_or_none(raw)
            elif spec == "enum":
                if raw not in _ENUM_FIELDS.get(key, frozenset()):
                    raise _Reject("enum")
                out[key] = raw
            elif spec == "key":
                if raw is None:
                    out[key] = None
                elif isinstance(raw, str) and _KEY_RE.match(raw):
                    out[key] = raw
                else:
                    raise _Reject("key shape")
            elif spec == "gids":
                rows = raw[:MAX_LIST] if isinstance(raw, list) else []
                out[key] = [
                    g for g in rows if isinstance(g, str) and _GID_RE.match(g) and redact(g) == g
                ]
            elif spec == "list":
                out[key] = _value(raw, redact) if isinstance(raw, list) else []
            elif spec == "closed_list":
                allowed = _CLOSED_LISTS[key]
                rows = raw[:MAX_LIST] if isinstance(raw, list) else []
                out[key] = [v for v in rows if isinstance(v, str) and v in allowed]
            else:
                out[key] = _scalar(raw, redact)
        except _Reject:
            out[key] = (
                0 if spec == "int" else ([] if spec in ("list", "gids", "closed_list") else None)
            )
    return out


def sanitize_snapshot(raw, redact) -> dict | None:
    """frontend-state.json。整体形状不对就返回 None（包里干脆不放这个文件）。"""
    if not isinstance(raw, dict):
        return None
    out = _pull(raw, _SNAPSHOT_SHAPE, redact)
    panels = raw.get("panels")
    rows = panels[:MAX_PANELS] if isinstance(panels, list) else []
    out["panels"] = [_pull(p if isinstance(p, dict) else {}, _PANEL_SHAPE, redact) for p in rows]
    return out


def payload_too_large(raw_bytes: int) -> bool:
    return raw_bytes > MAX_REQUEST_BYTES


def trace_to_jsonl(events: list[dict]) -> str:
    """一行一个 event。

    **不存成一个巨大的 JSON 数组**：jsonl 人能直接读、grep 得动、坏了一行
    其余照样能解析，贴进 issue 之后搜一个 gid 就能定位。每一行都是独立合法
    的 JSON。
    """
    return "".join(
        json.dumps(e, ensure_ascii=False, sort_keys=False, separators=(",", ":")) + "\n"
        for e in events
    )


# ---------------------------------------------------------------------------
# 发送包专用的 `detail` 子对象（bundle schema 8，ADR 0118 修订 2026-10-13）
# ---------------------------------------------------------------------------
# 与上面老字段的判据**刻意不同**：老字段是「无自由文本」的结构性防线（导出包可能贴进公开 issue）；
# 这个子对象是发送包专用的、维护者要看原文的内容（console 报错原文 + 调用栈、壳版本、显示环境、
# 正在编辑的面板的样式改动），所以**只按类型 / 长度 / 条数限界**，不按形状拒绝文字。
# 它只在「发送」路径被读；导出路径（`GET/POST /api/diagnostics/bundle`）根本不会碰这个键。
# 脱敏（家目录 / 用户名 / 秘密）不在这里做，在 `diagdetail.Scrubber`，对进包的每个文件统一过一遍。
MAX_SEND_REQUEST_BYTES = 1024 * 1024
DETAIL_MAX_CONSOLE = 40
DETAIL_MAX_ERRORS = 30
DETAIL_MAX_MESSAGE = 4000
DETAIL_MAX_STACK = 8000
DETAIL_MAX_SHORT = 300
DETAIL_MAX_OVERRIDE_PANELS = 3
DETAIL_MAX_OVERRIDES = 400
DETAIL_MAX_DEPTH = 6
DETAIL_MAX_JSON_NODES = 20_000


def _d_str(value, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _d_num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    return value


def _d_json(value, budget: list[int], depth: int = 0):
    """任意 JSON 值的有界拷贝（样式改动的 value 可以是数、串、列表、字典）。超限的部分直接略去。"""
    budget[0] -= 1
    if budget[0] < 0 or depth > DETAIL_MAX_DEPTH:
        return None
    if value is None or isinstance(value, (bool, str)):
        return value[:DETAIL_MAX_MESSAGE] if isinstance(value, str) else value
    if isinstance(value, (int, float)):
        return _d_num(value)
    if isinstance(value, list):
        return [_d_json(v, budget, depth + 1) for v in value[:200]]
    if isinstance(value, dict):
        return {str(k)[:64]: _d_json(v, budget, depth + 1) for k, v in list(value.items())[:64]}
    return None


def _d_records(raw, limit: int, kinds: tuple[str, ...]) -> list[dict]:
    out = []
    for r in (raw if isinstance(raw, list) else [])[-limit:]:
        if not isinstance(r, dict):
            continue
        kind = r.get("level") or r.get("kind")
        out.append(
            {
                "t": _d_num(r.get("t")),
                "level": kind if kind in kinds else "error",
                "message": _d_str(r.get("message"), DETAIL_MAX_MESSAGE) or "",
                "stack": _d_str(r.get("stack"), DETAIL_MAX_STACK),
            }
        )
    return out


def _d_flat(
    raw, str_keys: tuple[str, ...], num_keys: tuple[str, ...] = (), bool_keys: tuple[str, ...] = ()
):
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for k in str_keys:
        v = _d_str(raw.get(k), DETAIL_MAX_SHORT)
        if v is not None:
            out[k] = v
    for k in num_keys:
        v = _d_num(raw.get(k))
        if v is not None:
            out[k] = v
    for k in bool_keys:
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    return out


def sanitize_detail(raw) -> dict:
    """发送载荷里的 `detail` 子对象 → 有界的 dict（形状不对的部分略去，**不抛**）。

    键：`console`（console.error / warn 环）、`errors`（未捕获错误 / unhandledrejection）、`display`、
    `shell`、`overrides`（正在编辑的面板的样式改动，至多 3 张）。"""
    if not isinstance(raw, dict):
        return {}
    out: dict = {
        "console": _d_records(raw.get("console"), DETAIL_MAX_CONSOLE, ("error", "warn")),
        "errors": _d_records(raw.get("errors"), DETAIL_MAX_ERRORS, ("error", "unhandledrejection")),
    }
    display = _d_flat(
        raw.get("display"),
        ("language", "theme", "resolved_theme"),
        (
            "device_pixel_ratio",
            "window_width",
            "window_height",
            "screen_width",
            "screen_height",
            "screen_avail_width",
            "screen_avail_height",
            "color_depth",
            "visual_viewport_scale",
        ),
    )
    if display is not None:
        langs = raw["display"].get("languages")
        if isinstance(langs, list):
            display["languages"] = [s[:32] for s in langs[:8] if isinstance(s, str)]
        out["display"] = display
    shell = _d_flat(
        raw.get("shell"),
        ("app_version", "tauri_version", "webview_version", "user_agent", "platform"),
        (),
        ("desktop",),
    )
    if shell is not None:
        upd = raw["shell"].get("update")
        if isinstance(upd, dict):
            shell["update"] = _d_json(upd, [200])
        out["shell"] = shell
    panels = []
    for p in (raw.get("overrides") if isinstance(raw.get("overrides"), list) else [])[
        :DETAIL_MAX_OVERRIDE_PANELS
    ]:
        if not isinstance(p, dict):
            continue
        ovs = p.get("overrides")
        panels.append(
            {
                "panel": _d_str(p.get("panel"), 200),
                "kind": _d_str(p.get("kind"), 32),
                "script": _d_str(p.get("script"), 300),
                "overrides": [
                    _d_json(o, [DETAIL_MAX_JSON_NODES // DETAIL_MAX_OVERRIDES + 20])
                    for o in (ovs if isinstance(ovs, list) else [])[:DETAIL_MAX_OVERRIDES]
                ],
            }
        )
    out["overrides"] = panels
    # 面板数量上限之外被前端 / 这里砍掉的张数（记进 overrides 的 index.json）
    sent = raw.get("overrides") if isinstance(raw.get("overrides"), list) else []
    client_omitted = raw.get("overrides_omitted")
    out["overrides_omitted"] = max(0, len(sent) - DETAIL_MAX_OVERRIDE_PANELS) + (
        min(client_omitted, 1000) if isinstance(client_omitted, int) and client_omitted > 0 else 0
    )
    # 前端为了塞进请求体上限而自己截短过哪些环（短标识，最多 8 个）：原样带进包里，读包的人知道缺了什么
    cut = raw.get("client_truncated")
    out["client_truncated"] = (
        [c[:40] for c in cut[:8] if isinstance(c, str)] if isinstance(cut, list) else []
    )
    return out
