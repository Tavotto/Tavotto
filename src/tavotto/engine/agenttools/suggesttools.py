"""内置 Agent 按需取的建议组（ADR 0248 §三 / §四，第 13 期 C）：做完指令之后顺带发现的**可选**改动。

用户问「有什么能改进 / 按建议改」由应用自己的建议待办卡回答（ADR 0214），不归这里；两张卡不许给出同一条建议。
流水线与宿主 `tavotto_suggest_plan` 同一套（`changeplan.host_proposal` → `candidate_patches` → `realize` → `build_plan`）。
任务进行中只记下，**脚本改动落定之后**才渲染、存方案（不然卡上的图是改前的）。应用由用户在卡上点，没有 `suggest_apply`。
"""

from __future__ import annotations

import json
import logging
import time

from . import ondemand as od

LOG = logging.getLogger(__name__)
HOST = "builtin"


def _dumps(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _change_keys(rows: list) -> set:
    """方案里「实际改了什么」的行（`changeplan.effective_changes` 的形状）→ 可比较的键。"""
    return {
        (
            r.get("target_gid"),
            r.get("prop"),
            json.dumps(r.get("after"), sort_keys=True, default=str),
        )
        for r in rows
    }


def _offered(project_id: str, file_id: str) -> set:
    """这张图的待办卡上已经出过的改动（不论谁出的、勾没勾）。"""
    from .. import changeplan as cp

    seen: set = set()
    for plan in cp.recent_plans(project_id):
        if (plan.get("base") or {}).get("target") != file_id or not plan.get("todos"):
            continue
        for group in plan.get("groups") or []:
            seen |= _change_keys(group.get("changes") or [])
    return seen


def _suggest(args: dict, ctx: od.Context):
    from .. import changeplan as cp

    todos = args["todos"]
    if not todos or len(todos) > cp.MAX_TODOS or not all(isinstance(t, dict) for t in todos):
        return (
            False,
            _dumps({"code": "bad_todos", "error": "1..%d items." % cp.MAX_TODOS}),
            "bad_todos",
        )
    if any(t.get("kind", "figure") != "figure" for t in todos):
        message = "Only figure changes: edit the script yourself if the user asks for it."
        return False, _dumps({"code": "bad_todos", "error": message}), "bad_todos"
    if not ctx.suggestions:
        ctx.on_finish.append(lambda: _publish(ctx))
    ctx.suggestions[:] = [{**t, "kind": "figure"} for t in todos]
    note = (
        "Recorded. The card appears after this task; nothing is changed until the user ticks it. "
        "Mention in one sentence that there are optional suggestions; do not present them as done."
    )
    return True, _dumps({"queued": len(todos), "note": note}), ""


def _status(args: dict, ctx: od.Context):
    from .. import changeplan as cp

    cards = [
        {
            "todos": [t.get("label") for t in plan.get("todos") or []],
            "state": "applied" if cp.agent_plan_settled(plan) else "open",
        }
        for plan in cp.recent_plans(ctx.project_id)
        if (plan.get("agent") or {}).get("host") == HOST
        and (plan.get("base") or {}).get("target") == ctx.figure.get("fileId")
    ]
    queued = [t.get("label") for t in ctx.suggestions]
    return True, _dumps({"queued": queued, "cards": cards}), ""


def _publish(ctx: od.Context) -> None:
    """任务收尾：按此刻的脚本把记下的建议渲染成一张卡。用一个新的一次性 worker，不碰画布在用的热会话。"""
    from .. import changeplan as cp

    host = ctx.open_layout_host()
    ctx.on_abandon.append(host.close)
    try:
        fig = host.figure(ctx.figure)
        base = list(ctx.figure.get("overrides") or [])
        width = cp.SNAPSHOT_WIDTH

        def snapshot(patches: list):
            return cp.snapshot_of(fig.worker.preview_png_snapshot(fig.stem, patches, width))

        def override(patches: list) -> dict:
            return fig.worker.override(fig.stem, patches, None)

        script = getattr(fig.worker, "script_name", None) or ctx.script
        rev = cp.script_revision(fig.root, script)
        before_png, before_man = snapshot(base)

        def build(todos: list):
            proposal, comments = cp.host_proposal(todos, before_man)
            reply, raw = proposal.get("reply"), proposal.get("todos")
            proposal = cp.require_log_lower_limits(proposal, before_man)
            proposal = cp.link_changes(proposal, before_man)
            cand, proposal = cp.candidate_patches(base, proposal, before_man)
            groups, unhandled, after_png = cp.realize(
                proposal,
                cand,
                base=base,
                start=base,
                before_png=before_png,
                start_png=before_png,
                before_man=before_man,
                start_man=before_man,
                override=override,
                snapshot=snapshot,
            )
            return comments, reply, raw, groups, unhandled, after_png

        todos = list(ctx.suggestions)
        comments, reply, raw, groups, unhandled, after_png = build(todos)
        seen = _offered(fig.project_id, ctx.figure["fileId"])
        repeated = {
            g["comment_id"]
            for g in groups
            if g.get("changes") and _change_keys(g["changes"]) <= seen
        }
        if repeated:
            # 已经出过的那几条拿掉后整份重算：「修改后」的图里也不能带着它们
            todos = [t for i, t in enumerate(todos, 1) if f"a{i}" not in repeated]
            if not todos:
                return
            comments, reply, raw, groups, unhandled, after_png = build(todos)
        if not groups or cp.script_revision(fig.root, script) != rev:
            return
        plan = cp.build_plan(
            plan_id=cp.new_plan_id(),
            target=ctx.figure["fileId"],
            base_fingerprint=cp.fingerprint(rev, base),
            comments=comments,
            groups=groups,
            unhandled=unhandled,
            base_patches=base,
            source="assistant",
            reply=reply,
            todos=raw,
        )
        plan["agent"] = {"host": HOST, "panel": ctx.figure["id"], "at": time.time()}
        with ctx.commit_lock:
            if not ctx.abandoned:
                cp.save(fig.project_id, plan, before_png, after_png)
    finally:
        host.close()


def _can(context: object) -> bool:
    from .. import changeplan as cp

    return (
        isinstance(context, od.Context)
        and context.writable
        and context.open_layout_host is not None
        and bool(context.figure.get("id") and context.figure.get("fileId"))
        and cp.enabled()
    )


def _register(name: str, description: str, schema: dict, fn) -> None:
    od.register(
        od.OnDemandTool(
            key=f"builtin:figure_edit:{name}",
            description=description,
            schema=schema,
            run=fn,
            available=_can,
            needs_context=True,
        )
    )


def register_all() -> None:
    _register(
        "suggest_plan",
        "Offer OPTIONAL extra changes noticed while doing the user's instruction, as a checklist card shown after this "
        "task. Never for what was asked. Item: {label, why?, changes:[{gid,prop,value}]}; label/why in the user's language.",
        {
            "type": "object",
            "properties": {"todos": {"type": "array", "items": {"type": "object"}}},
            "required": ["todos"],
        },
        _suggest,
    )
    _register(
        "suggest_status",
        "Suggestions already queued or on this figure's cards, and whether the user applied them.",
        {"type": "object", "properties": {}, "required": []},
        _status,
    )


register_all()
