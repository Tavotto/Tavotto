"""内置 Agent 按需取的运行设置组（ADR 0248 §三 / §四，第 13 期 C）：出方案 → 写入 → 撤销。

服务是 `engine/runsettings`（宿主 `tavotto_run_settings_*` 同一份）。与宿主不同的三处：只管本任务的脚本；环境变量**只出对照、
不写**（`apply` 回 `confirmation_required`——确认卡接上之前不替用户改脚本的运行环境）；变量值一律只说「已设置」。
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

_NO_ENV_WRITE = (
    "Environment variables are not written by this assistant, so nothing was written. Tell the user honestly: the "
    "Tavotto app has no screen for editing a project's environment variables. Today they can be changed through the "
    "Tavotto plugin in Codex or Claude Code (tavotto_run_settings_plan / apply). To write arguments or stdin here, "
    "plan again without env_set / env_clear."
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
        view["env_note"] = _NO_ENV_WRITE
    return view


def _apply(args: dict, ctx: od.Context):
    from .. import runsettings

    plan = _PLANS.get(args["echo_digest"])
    if plan is None or (plan["project"], plan["script"]) != (ctx.project, ctx.script):
        raise runsettings.RunSettingsError(
            "run_settings_plan_unknown", "No such plan; call run_settings_plan again."
        )
    if "env_set" in plan["proposed"]:
        raise runsettings.RunSettingsError("confirmation_required", _NO_ENV_WRITE)
    _writable(ctx)
    record = runsettings.apply(
        ctx.project, ctx.script, plan["proposed"], args["echo_digest"], source="tavotto_agent"
    )
    _PLANS.pop(args["echo_digest"], None)
    token = "rs_" + uuid.uuid4().hex[:16]
    _keep(_UNDO, token, record)
    ctx.run_settings_written(token)
    return {
        "applied": [k for k in ("argv", "stdin") if k in record],
        "undo_token": token,
        "note": "Takes effect the next time the script runs. Tell the user what changed and that you can undo it.",
    }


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


def _register(name: str, description: str, schema: dict, fn) -> None:
    od.register(
        od.OnDemandTool(
            key=f"builtin:figure_edit:{name}",
            description=description,
            schema=schema,
            run=_wrap(fn),
            available=_can,
            needs_context=True,
        )
    )


def register_all() -> None:
    _register(
        "run_settings_plan",
        "Compare new run settings of this script with the current ones; writes nothing. argv replaces the whole list; "
        'stdin_text answers input() ("" clears). Env values are hidden and cannot be written here.',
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
        "Write the planned arguments / stdin answers. Refused if the settings changed since the plan.",
        {
            "type": "object",
            "properties": {"echo_digest": {"type": "string"}},
            "required": ["echo_digest"],
        },
        _apply,
    )
    _register(
        "run_settings_undo",
        "Undo a run-settings write of this script (default: the latest one).",
        {"type": "object", "properties": {"undo_token": {"type": "string"}}, "required": []},
        _undo,
    )


register_all()
