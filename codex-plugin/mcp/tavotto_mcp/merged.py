"""宿主工具合并（ADR 0248 §二、第 12 期）：「出方案 / 写入 / 撤销」这类同组工具对外只有一个，带必填 `mode`。

合并只发生在协议层：`tools/list` 给合并后的名字，调用进来先按 `mode` 换回**内部名**再走原来的处理函数。
按名字判断的规则（用量统计的工具名闭集、期刊事实不计遥测、镜像跳过名单、期刊名解析、错误的 `next`）因此一律只认内部名，
不随对外名变；`plan → apply` 的 `echo_digest`、`explicit_confirm` 两步确认也原样不动。

旧名字保留一个版本：不进 `tools/list`，按旧名调用照常执行，回包带 `deprecated_tool_name`。下一个次版本移除。

纯标准库，不 import `tavotto.engine`。
"""

from __future__ import annotations

#: 对外名 → (标题, 开头一句, {mode: 内部名})。mode 的顺序就是说明里的顺序。
GROUPS: dict[str, tuple[str, str, dict[str, str]]] = {
    "tavotto_layout_annotate": (
        "排版标注",
        "往排版上加箭头、文字等标注：plan → 对照复述 → apply；undo 撤销。",
        {
            "plan": "tavotto_layout_annotate_plan",
            "apply": "tavotto_layout_annotate_apply",
            "undo": "tavotto_layout_annotate_undo",
        },
    ),
    "tavotto_layout_edit": (
        "改排版上的矢量对象",
        "改排版上已有的矢量对象，或新增整幅示意图：plan → 对照复述 → apply。",
        {"plan": "tavotto_layout_edit_plan", "apply": "tavotto_layout_edit_apply"},
    ),
    "tavotto_layout_arrange": (
        "多图直接排",
        "高级版：几张图在当前页重排（如 2×2，不改页宽）。",
        {"plan": "tavotto_layout_arrange_plan", "apply": "tavotto_layout_arrange_apply"},
    ),
    "tavotto_layout_draw": (
        "画机理图（Pro）",
        "用户要**从零画一整张**机理图、流程图、装置或结构示意图时用（Pro 超前体验；没有授权会回 pro_required）。",
        {"plan": "tavotto_layout_draw_plan", "apply": "tavotto_layout_draw_apply"},
    ),
    "tavotto_suggest": (
        "建议待办",
        "用户要你看看图有什么能改进、或说「按你的建议改」时用。",
        {
            "plan": "tavotto_suggest_plan",
            "apply": "tavotto_suggest_apply",
            "status": "tavotto_suggest_status",
        },
    ),
    "tavotto_run_settings": (
        "运行设置",
        "把脚本的运行参数、环境变量、键盘输入存进项目设置：plan → 念对照 → apply。",
        {
            "plan": "tavotto_run_settings_plan",
            "apply": "tavotto_run_settings_apply",
            "undo": "tavotto_run_settings_undo",
        },
    ),
    "tavotto_reference": (
        "参考图复刻",
        "用户给参考图要照着画时用：attach → outline → 照常画 → finish。",
        {
            "attach": "tavotto_reference_attach",
            "outline": "tavotto_reference_outline",
            "finish": "tavotto_reference_finish",
        },
    ),
    "tavotto_review_link": (
        "外部审阅",
        "外部审阅链接：发图、读意见、回复、标记已处理。share 与 reply 是对外动作，**永远先问用户**。",
        {
            "share": "tavotto_share_review",
            "feedback": "tavotto_review_feedback",
            "reply": "tavotto_reply_review",
            "resolve": "tavotto_resolve_review",
        },
    ),
    "tavotto_journals": (
        "内置期刊库",
        "只读：查内置期刊库。",
        {"list": "tavotto_list_journals", "facts": "tavotto_get_journal_facts"},
    ),
}

#: 内部名（= 旧的对外名）→ (对外名, mode)
OLD_NAMES: dict[str, tuple[str, str]] = {
    inner: (wire, mode)
    for wire, (_title, _head, modes) in GROUPS.items()
    for mode, inner in modes.items()
}


class ModeError(Exception):
    """`mode` 缺失 / 不认识，或参数与 `mode` 对不上。`code` 稳定。"""

    def __init__(self, message: str, code: str, **extra) -> None:
        super().__init__(message)
        self.code = code
        self.extra = extra


def public_call(name: str, args: dict) -> tuple[str, dict]:
    """内部名 + 入参 → 对外的写法（`next` 里给 Agent 照抄的就是它）。不是合并工具的原样返回。"""
    if name not in OLD_NAMES:
        return name, args
    wire, mode = OLD_NAMES[name]
    return wire, {"mode": mode, **args}


def inner_name(name: str, args: object) -> str:
    """对外名 + `mode` → 内部名；认不出 `mode` 时原样返回对外名（出错由 `resolve` 报）。绝不抛。"""
    group = GROUPS.get(name)
    mode = args.get("mode") if group and isinstance(args, dict) else None
    return group[2].get(mode, name) if group and isinstance(mode, str) else name


def resolve(name: str, args: dict, schemas: dict[str, dict]) -> tuple[str, dict]:
    """合并工具的一次调用 → (内部名, 去掉 `mode` 的入参)；别的工具（含旧名）原样返回。

    `schemas` = 此刻可用的内部工具的 `inputSchema`。参数对照各 `mode` 自己的 schema 核：合并后的 schema 只能写各
    `mode` 的并集，宿主替我们挡不住「apply 少了 echo_digest」或「给 apply 传了改过的 env_set」——后者静默忽略的话，
    用户会以为改动已经生效。
    """
    group = GROUPS.get(name)
    if group is None:
        return name, args
    modes = group[2]
    mode = args.get("mode")
    if not isinstance(mode, str) or mode not in modes:
        raise ModeError(
            f"{name} 要带 mode，取值：{' / '.join(modes)}。", "tool_mode_invalid", modes=list(modes)
        )
    inner = modes[mode]
    rest = {k: v for k, v in args.items() if k != "mode"}
    schema = schemas.get(inner)
    if schema is None:  # 条件组关着：交给处理函数回它自己的「不可用」
        return inner, rest
    allowed = schema.get("properties") or {}
    missing = [k for k in schema.get("required") or () if k not in rest]
    unknown = [k for k in rest if k not in allowed]
    if missing or unknown:
        parts = []
        if missing:
            parts.append(f"少了 {'、'.join(missing)}")
        if unknown:
            parts.append(f"不收 {'、'.join(unknown)}")
        raise ModeError(
            f"{name} mode={mode} 的参数不对：{'；'.join(parts)}。没有执行。",
            "tool_mode_arguments",
            mode=mode,
            missing=missing,
            unknown=unknown,
        )
    return inner, rest


def merge_tools(tools: list[dict]) -> list[dict]:
    """把同组的内部定义合成一个对外定义，放在组里第一个出现的位置。没开的 `mode` 不出现。"""
    by_name = {t["name"]: t for t in tools}
    out: list[dict] = []
    done: set[str] = set()
    for t in tools:
        if t["name"] not in OLD_NAMES:
            out.append(t)
            continue
        wire = OLD_NAMES[t["name"]][0]
        if wire not in done:
            done.add(wire)
            out.append(_merge(wire, by_name))
    return out


def _merge(wire: str, by_name: dict[str, dict]) -> dict:
    title, head, modes = GROUPS[wire]
    live = {mode: by_name[inner] for mode, inner in modes.items() if inner in by_name}
    props: dict = {}
    notes: list[str] = []
    for mode, tool in live.items():
        schema = tool["inputSchema"]
        for key, value in schema["properties"].items():
            props.setdefault(key, value)
        notes.append(f"{mode}：{_needs(schema)}")
    required = [
        key
        for key in props
        if all(key in (tool["inputSchema"].get("required") or ()) for tool in live.values())
    ]
    text = "\n".join([head, *(f"mode={m}：{t['description']}" for m, t in live.items())])
    return {
        "name": wire,
        "title": title,
        "description": text,
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": list(live),
                    "description": "做哪一步。各步收的参数（* 必填）：" + "；".join(notes) + "。",
                },
                **props,
            },
            "required": ["mode", *required],
            "additionalProperties": False,
        },
    }


def _needs(schema: dict) -> str:
    required = schema.get("required") or ()
    return "、".join(k + ("*" if k in required else "") for k in schema["properties"])
