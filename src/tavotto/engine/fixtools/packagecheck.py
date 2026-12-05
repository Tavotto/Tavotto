"""`check_package_availability`（ADR 0221 §三，`outward` 档）：在**这个环境**里装 X 会得到哪一版、为什么不是最新版。

引擎侧的事实与判因在 `engine/packagecheck.py`（安装器同一份参数 + 同一索引选择与回退 + simple 页 + 环境自己的兼容标签）。
这里只做工具的壳：参数校验 → **每会话第一次问用户**（`change.approve`，之后同会话放行）→ 查 → 闭集输出。

* 先校验参数、再弹卡：环境 id 不认 / 包名不合语法的调用不打扰用户。
* 出站只发包名（pip 装包本来就发；simple 页请求就是 `GET <索引>/<包名>/`）。索引地址（可能带凭据）不进结果 / 审计 / 日志。
* 只读：不改环境、不打快照，所以不作废「验证过」的结论（`base.READ_ONLY_OUTWARD`）。
* 没有 `ctx.ask`（无界面）= 未获同意，不查。
"""

from __future__ import annotations

import json

from .. import deprepair, depresolve
from ..agent_runner.wires import ToolResult
from .availability import availability
from .base import FixContext, FixTool, err, obj, ok
from .change import approve


def check_package_availability(ctx: FixContext, args: dict) -> ToolResult:
    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    raw = args.get("package")
    parsed = depresolve.parse_requirement(raw.strip()) if isinstance(raw, str) else None
    if parsed is None or parsed[1]:
        return err(
            "bad_arguments",
            "`package` must be a plain package name such as `scipy` (no version, extras, path or URL).",
        )
    canonical = depresolve.normalize_distribution(parsed[0])
    # 与 `deprepair.lookup_package` 同一条纪律：归一之后再过一次语法，进 argv 的串由常量字母表重拼
    if depresolve.parse_requirement(canonical) != (canonical, ""):
        return err("bad_arguments", "That package name is not valid after normalising it.")
    try:
        canonical = deprepair.argv_package_name(canonical)
    except deprepair.RepairError:
        return err("bad_arguments", "That package name is not valid.")

    if not ctx.package_check_approved:
        denied = approve(
            ctx,
            "check_package_availability",
            f"Ask the Python package index which versions of `{canonical}` exist and which Python versions and "
            "systems they are built for, to see why it may not install here. Only the package name is sent.",
            package=canonical,
        )
        if denied is not None:
            return denied
        ctx.package_check_approved = True

    res = availability(ctx, python, canonical)
    if isinstance(res, ToolResult):
        return res
    return ok(json.dumps(res, ensure_ascii=False, indent=1), res["reason"])


PACKAGE_CHECK_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "check_package_availability",
        "Ask the package index what installing one package would give in ONE environment, and why it is not the "
        "newest version. Returns `would_install` (what Tavotto's installer would install there, taken from the "
        "installer itself), `latest`, `latest_requires` (Python tags and platforms of the newest version's wheels), "
        "`reason` (up_to_date, no_wheel_for_python, no_wheel_for_platform, not_found, index_unreachable, or "
        "held_back when the newest version has a usable wheel but the installer did not pick it) and, when another "
        "Python version would get the newest version, `suggest` (call change_python with that version). "
        "Only the package name goes out. The user is asked once per session before the first use. "
        "`env` must be an id from list_environments; `package` is a plain distribution name.",
        obj(
            {
                "env": {"type": "string", "description": "Environment id from list_environments."},
                "package": {
                    "type": "string",
                    "description": "Package name to install, for example `scipy`.",
                },
            },
            ["env", "package"],
        ),
        check_package_availability,
        tier="outward",
        waits_for_user=True,
    ),
)
