"""内置 Agent 按需取的运行设置组（ADR 0248 §三 / §四，第 13 期 C）：出方案 → 写入 → 撤销。

服务是 `engine/runsettings`（宿主 `tavotto_run_settings_*` 同一份）。与宿主不同的三处：只管本任务的脚本；写环境变量**要用户在确认卡上点头**
（卡上列名与值，回给模型的一律不带值；不支持删除变量）；变量值一律只说「已设置」。
写入记的撤销记录按进程留着：下一条指令也能撤。
"""

from __future__ import annotations

import json
import os
import re
import uuid

from . import ondemand as od

_KEPT = 32
_PLANS: dict[str, dict] = {}
_UNDO: dict[str, dict] = {}
_SET = "已设置"

_NO_ENV_CLEAR = (
    "This assistant can set environment variables (the user confirms) but cannot remove them, so nothing was "
    "written. The Tavotto plugin in Codex or Claude Code can (tavotto_run_settings_plan / apply)."
)


def _dumps(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _keep(store: dict, key: str, value: dict) -> None:
    store.pop(key, None)
    store[key] = value
    while len(store) > _KEPT:
        store.pop(next(iter(store)))


def _fail(code: str, message: str):
    return False, _dumps({"code": code, "error": message}), code


def _wrap(fn):
    def run(args: dict, ctx: od.Context):
        from .. import runconfig, runsettings

        try:
            return True, _dumps(fn(args, ctx)), ""
        except runsettings.RunSettingsError as exc:
            return _fail(exc.code, exc.message)
        except runconfig.RunConfigError as exc:
            return _fail("bad_arguments", str(exc))

    return run


def _outside_project(tokens: list, project: str) -> bool:
    """模型给的参数会原样进脚本的 `sys.argv`：指到项目外、或要靠脚本自己展开才知道指到哪的，不收（宿主同样按根收口）。"""
    root = os.path.realpath(project)
    for token in tokens:
        value = token.partition("=")[2] if token.startswith("-") else token
        if value.startswith(("~", "@")) or re.search(r"\$\w|\$\{|%\w+%", value):
            return True
        if ".." in re.split(r"[\\/]+", value):
            return True
        # `/` 单列：Windows 上 Python 3.13 起 isabs("/x") 是 False，它却指到当前盘的根
        if os.path.isabs(value) or re.match(r"[A-Za-z]:|[\\/]", value):
            real = os.path.realpath(value)
            if real != root and not real.startswith(root + os.sep):
                return True
    return False


def _refuse_placeholders(env_set: object) -> None:
    """模型看到的已有变量只有「已设置」：把它（或 `***`）当值写回去会毁掉原值。没改的变量不用传，引擎照原样保留。"""
    from .. import runsettings

    values = env_set.values() if isinstance(env_set, dict) else ()
    if any(isinstance(v, str) and (v.strip() == _SET or runsettings.MASK in v) for v in values):
        raise runsettings.RunSettingsError(
            "env_placeholder",
            "That is a placeholder for a hidden value, not a value. Pass only the variables you want to add or "
            "change; every other variable is kept as it is.",
        )


def _shown(changes: dict) -> dict:
    from .. import runsettings

    out = runsettings.mask_changes(changes)
    if "env_set" in changes:
        out["env_set"] = {
            side: dict.fromkeys(values, _SET) for side, values in changes["env_set"].items()
        }
    return out


def _plan(args: dict, ctx: od.Context):
    from .. import runsettings

    def check(tokens: list) -> None:
        if _outside_project(tokens, ctx.project):
            raise runsettings.RunSettingsError(
                "argv_outside_project",
                "Arguments that point outside the project (or need expansion) cannot be set here. "
                "Ask the user to type them in the app's run-arguments box.",
            )

    _refuse_placeholders(args.get("env_set"))
    view, proposed = runsettings.plan(
        ctx.project, ctx.script, check_argv=check, **{k: v for k, v in args.items()}
    )
    view["changes"] = _shown(view["changes"])
    if view["echo_digest"]:
        _keep(
            _PLANS,
            view["echo_digest"],
            {"project": ctx.project, "script": ctx.script, "proposed": proposed},
        )
    if "env_set" in view["changes"]:
        view["env_note"] = "Applying this shows the user the values and asks them to confirm."
    return view


def _planned(args: dict, ctx: od.Context) -> dict:
    from .. import runsettings

    plan = _PLANS.get(args["echo_digest"])
    if plan is None or (plan["project"], plan["script"]) != (ctx.project, ctx.script):
        raise runsettings.RunSettingsError(
            "run_settings_plan_unknown", "No such plan; call run_settings_plan again."
        )
    return plan


def _write(echo: str, plan: dict, ctx: od.Context) -> dict:
    from .. import runsettings

    _writable(ctx)
    record = runsettings.apply(
        ctx.project, ctx.script, plan["proposed"], echo, source="tavotto_agent"
    )
    _PLANS.pop(echo, None)
    token = "rs_" + uuid.uuid4().hex[:16]
    _keep(_UNDO, token, record)
    ctx.run_settings_written(token)
    return {
        "applied": [k for k in ("argv", "env", "stdin") if k in record],
        "undo_token": token,
        "note": "Takes effect the next time the script runs. Tell the user what changed and that you can undo it.",
    }


def _apply(args: dict, ctx: od.Context):
    """不带环境变量的写入（带环境变量的走下面的确认卡）。"""
    from .. import runsettings

    plan = _planned(args, ctx)
    if "env_set" in plan["proposed"]:
        raise runsettings.RunSettingsError(
            "confirmation_required", "Environment variables need the user's confirmation."
        )
    return _write(args["echo_digest"], plan, ctx)


def _env_card(args: dict, ctx: od.Context) -> od.Confirm | None:
    """要写环境变量时给一张卡：变量名与值只上卡（值只给发起任务的页面），模型的回包里没有值。"""
    from .. import agentconfirm, runsettings

    echo = args["echo_digest"]
    plan = _PLANS.get(echo)
    if plan is None or "env_set" not in plan["proposed"]:
        return None
    if (plan["project"], plan["script"]) != (ctx.project, ctx.script):
        return None
    if set(plan["proposed"]) != {"env_set"}:
        # 卡上只写变量：同一次写入里不许夹带卡上看不见的参数 / 标准输入
        raise od.Refused(
            "env_separately", "Plan environment variables on their own, without argv or stdin_text."
        )
    current = runsettings.state(ctx.project, ctx.script)["env"]["set"]
    proposed = plan["proposed"]["env_set"]
    if {name.upper() for name in current} - {name.upper() for name in proposed}:
        raise od.Refused("env_clear_unsupported", _NO_ENV_CLEAR)
    changed = {k: v for k, v in proposed.items() if current.get(k) != v}
    if not changed:
        return None
    card = agentconfirm.Card(kind="env", view={"names": sorted(changed)}, private=dict(changed))

    def execute(_card) -> tuple:
        # `apply` 自己按 echo_digest 复核：等待中设置变过就拒绝
        before = set(ctx.run_writes)
        result = _wrap(lambda _args, context: _write(echo, plan, context))(args, ctx)[:3]
        ctx.env_writes |= ctx.run_writes - before
        if result[0]:
            ctx.did("env_set")
        return result

    return od.Confirm(card, execute, "Nothing was changed.")


def _undo(args: dict, ctx: od.Context):
    from .. import runsettings

    mine = [t for t, r in _UNDO.items() if (r["project"], r["script"]) == (ctx.project, ctx.script)]
    token = args.get("undo_token") or (mine[-1] if mine else "")
    if token not in mine:
        raise runsettings.RunSettingsError(
            "run_settings_undo_unknown", "There is no run-settings write of this script to undo."
        )
    _writable(ctx)
    restored = runsettings.undo(_UNDO[token])
    _UNDO.pop(token, None)
    ctx.run_settings_undone(token)
    return {"restored": restored}


def _writable(ctx: od.Context) -> None:
    from .. import runsettings

    if ctx.cancelled():
        raise runsettings.RunSettingsError(
            "cancelled", "The task was cancelled; nothing was written."
        )


def _can(context: object) -> bool:
    return isinstance(context, od.Context) and bool(context.script) and context.writable


def _register(name: str, description: str, schema: dict, fn, card=None) -> None:
    od.register(
        od.OnDemandTool(
            key=f"builtin:figure_edit:{name}",
            description=description,
            schema=schema,
            run=_wrap(fn),
            available=_can,
            needs_context=True,
            card=card,
        )
    )


def register_all() -> None:
    _register(
        "run_settings_plan",
        "Compare new run settings of this script with the current ones; writes nothing. argv replaces the whole list; "
        "env_set holds only variables to add or change (the others are kept). "
        'stdin_text answers input() ("" clears). Env values are hidden in replies; writing them asks the user.',
        {
            "type": "object",
            "properties": {
                "argv": {"type": "array", "items": {"type": "string"}},
                "stdin_text": {"type": "string"},
                "env_set": {"type": "object"},
                "env_clear": {"type": "array", "items": {"type": "string"}},
            },
            "required": [],
        },
        _plan,
    )
    _register(
        "run_settings_apply",
        "Write the planned arguments / stdin answers / env (env asks the user). Refused if the settings changed since the plan.",
        {
            "type": "object",
            "properties": {"echo_digest": {"type": "string"}},
            "required": ["echo_digest"],
        },
        _apply,
        _env_card,
    )
    _register(
        "run_settings_undo",
        "Undo a run-settings write of this script (default: the latest one).",
        {"type": "object", "properties": {"undo_token": {"type": "string"}}, "required": []},
        _undo,
    )


register_all()
