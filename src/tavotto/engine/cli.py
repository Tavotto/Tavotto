"""`tavotto` 的子命令分派：`open`、`run`、`doctor` 与 `codex`。

**为什么单独一个模块。** 这两条命令是给别的程序调的（Codex 插件、安装器、
编辑器），它们只需要纯标准库的那点逻辑，却曾经只能从 `app.main()` 进——
那条路会 import Flask、RenderCore 和整个 app.py。装在用户机器上的
`tavotto-cli.exe` 每次交接都要付这份冷启动，而它一个 HTTP 端点都用不上。

所以分派提到这里，`packaging/entry.py` 与 `app.main()` 都先问它一句；
它答不上来（不是子命令）才走原来的 argparse 主入口。**必须在 argparse
之前**——主入口是纯 flag 形态（`tavotto --figures …`），改成 subparsers
会把既有命令行整个换掉。

纯标准库。
"""

from __future__ import annotations

import argparse
import json
import sys

from .brand import ERR_BETA_CHANNEL, PRODUCT_NAME

#: 面向用户的子命令及一行说明（`tavotto --help` 的 epilog 从这里生成，新增子命令在此登记才会被列出）
USER_COMMANDS: dict[str, str] = {
    "open": f"Open a figure you just drew in {PRODUCT_NAME}",
    "run": f"Run your own Python script and hand its Matplotlib figures to {PRODUCT_NAME} (Beta)",
    "doctor": "Check this installation and maintain the install manifest",
    "codex": "Install, diagnose or remove the Codex integration",
    "hosts": "Connect or disconnect AI editors (Cursor, VS Code and others)",
    "mcp": f"Run the {PRODUCT_NAME} MCP server (called from an AI editor's configuration)",
}

#: 内部子命令：由 Tavotto 自己或宿主程序拉起，不在 `--help` 里列出
INTERNAL_COMMANDS: tuple[str, ...] = ("fix-mcp", "agent-run", "skill-script")

#: 认得的子命令。放在这里是为了让「它是不是子命令」这个判断只有一处。
COMMANDS = (*USER_COMMANDS, *INTERNAL_COMMANDS)


def commands_epilog() -> str:
    """`tavotto --help` 末尾的子命令清单（只列面向用户的）。"""
    width = max(len(name) for name in USER_COMMANDS)
    lines = [f"  tavotto {name.ljust(width)}  {text}" for name, text in USER_COMMANDS.items()]
    return "Other commands (see each command's --help):\n" + "\n".join(lines)


def use_utf8_streams() -> None:
    """把 stdout/stderr 钉成 UTF-8。**每个入口在做任何输出之前都要调一次。**

    Windows 上 stdout 一旦不是真控制台（被重定向到文件、由安装器或 Codex
    接管管道），就退回系统区域编码（cp1252 / cp936）。`doctor` 的结论、
    `open` 的提示、启动信息全是中文，一句 `print` 就是 UnicodeEncodeError
    直接打死进程——用户看到的是「启动即崩」或者一堆 traceback，而调用方
    等的是那行 JSON。

    这一份是**唯一出处**：`app.main()`、`tavotto/cli_entry.py` 与
    `packaging/entry.py` 都调它。分派提前到 cli_entry 之后，`doctor` 会跑在
    `app.main()` 那次重配**之前**——同一个坑必须由入口自己先填上
    （`test_cli_entry_survives_a_non_utf8_console` 看护）。
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass  # 已经被接管成不可重配的对象：不值得为它崩


def dispatch(argv: list[str]) -> int | None:
    """argv[0] 是子命令就执行并返回退出码；不是就返回 None（交回主入口）。"""
    if not argv or argv[0] not in COMMANDS:
        return None
    # 子命令的输出全是中文，而它们可能跑在 `app.main()` 的重配之前
    use_utf8_streams()
    if argv[0] == "open":
        from . import handoff

        return handoff.cli(argv[1:])
    if argv[0] == "run":
        # ADR 0021：Native Bridge 的产品入口（Beta）。用用户自己的 Python 跑
        # 他的原脚本，只接管那个进程里的 Matplotlib Figure。
        # **不 import Flask、不 import matplotlib**——这条命令要在用户敲下
        # 回车之后立刻给出反馈（解释器找不到、目标不存在这类），付不起
        # `app.py` 的冷启动。
        from . import runcli

        return runcli.cli(argv[1:])
    if argv[0] == "codex":
        # ADR 0012：安装 / 诊断 / 移除 Codex 集成。同样是纯标准库那一层——
        # 桌面设置页的按钮以后 spawn 的就是它，**不许另写一套安装器**。
        from . import codexinstall

        return codexinstall.cli(argv[1:])
    if argv[0] == "fix-mcp":
        # ADR 0149 D3：AI 修复会话里 Codex / Claude Code 拉起的 stdio MCP 服务（纯翻译，工具在应用进程里执行）。
        # stdout 归协议独占，所以不走上面的 `use_utf8_streams` 之外的任何输出。
        from . import fixmcp

        return fixmcp.cli(argv[1:])
    if argv[0] == "agent-run":
        # ADR 0147 第二阶段：改图助手的内置执行器子进程（= `python -m tavotto.engine.agent_runner`；冻结产物里没有 `-m`，
        # 所以同一个入口也挂在这里）。纯标准库；stdout 归事件流独占，提示词走 stdin，密钥只读环境变量。
        # 必须 import `runner_cli` 而不是 `agent_runner.__main__`：冻结产物不收 `__main__` 子模块（TVD-BCZ0）。
        from .agent_runner import runner_cli as agent_runner_main

        return agent_runner_main.main(argv[1:])
    if argv[0] == "hosts":
        # 「接入 AI 编辑器」的唯一安装器：设置里的「接入」按钮 spawn 它（与 `codex` 同一思路，ADR 0012）
        from . import hostconnect

        return hostconnect.cli(argv[1:])
    if argv[0] == "skill-script":
        # 技能自带的小脚本（prefs / handoff / update_check）在进程内跑：桌面版没有可调用的 Python 解释器
        from . import hostskills

        return hostskills.run_script_cli(argv[1:])
    if argv[0] == "mcp":
        # 「接入 AI 编辑器」（用户 2026-10-27）：宿主配置里写 `tavotto-cli mcp`，桌面版在进程内跑插件那一份
        # MCP 服务端，只装桌面版的用户不必再装 Python / pipx。stdout 归协议独占（见 mcpserve）。
        from . import mcpserve

        return mcpserve.cli(argv[1:])
    return doctor(argv[1:])


# ------------------------- doctor --migrate（P1-08） -----------------------
def _doctor_migrate(args) -> int:
    """Magplot 0.7 → Tavotto 的数据迁移入口（实现见 engine/migrate.py）。

    退出码：0 = 完成（含「没什么可迁」）；1 = 有冲突（部分文件因目标已存在
    被跳过，逐条列出）；2 = 参数冲突。dry-run 永远 0。
    """
    from . import migrate

    if args.migrate and args.rollback_migration:
        msg = "--migrate and --rollback-migration cannot be used together"
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "code": "bad_migrate_action", "error": msg}, ensure_ascii=False
                )
            )
        else:
            print(msg, file=sys.stderr)
        return 2

    if args.rollback_migration:
        result = migrate.rollback()
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": result["rolled_back"],
                        "code": (None if result["rolled_back"] else "rollback_unavailable"),
                        **result,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            if result["rolled_back"]:
                print(
                    f"* Migration rolled back: removed {len(result['removed'])} files "
                    "(the Magplot data was never modified)"
                )
            else:
                print(f"* Cannot roll back: {result['reason']}")
        return 0 if result["rolled_back"] else 1

    report = migrate.execute(dry_run=args.dry_run)
    plan = report["plan"]
    if args.json:
        print(json.dumps({"ok": True, "code": None, **report}, ensure_ascii=False))
    else:
        if plan["nothing_to_migrate"]:
            print(
                "* No Magplot data to migrate was found "
                f"(looked in {plan['legacy_config_dir']} and {plan['legacy_data_dir']})"
            )
        elif args.dry_run:
            print("* Migration plan (dry run, nothing was written):")
            print(f"  Will copy {len(plan['copies'])} files to {plan['target_data_dir']}")
            if plan["config_merge"]:
                print(
                    f"  Will merge settings {plan['config_merge']} (fills gaps only, never overwrites)"
                )
            for rel in plan["conflicts"]:
                print(f"  ! Target exists with different content, will skip: {rel}")
        else:
            print(f"* Copied {len(report['created'])} files to {plan['target_data_dir']}")
            if report.get("config", {}) and report["config"].get("merged"):
                a = report["config"]["added"]
                print(
                    f"* Settings merged: added {a['recent_projects']} recent projects "
                    f"and {a['projects']} project settings"
                )
            for rel in plan["conflicts"]:
                print(f"! Skipped (target exists with different content): {rel}")
            print(
                f"* Migration report: {migrate.report_path()} "
                "(to undo, run tavotto doctor --rollback-migration)"
            )
            print(
                "* The Magplot data is unchanged; you can delete it once you have checked the result"
            )
    return 1 if (not args.dry_run and plan["conflicts"]) else 0


# ---------------------------------- doctor --------------------------------
def doctor(argv: list[str]) -> int:
    """`tavotto doctor`：不起界面、不起服务的健康检查 + 安装清单维护。

    三种用法，都只在本机读写一个 JSON 文件：

      tavotto doctor --json                     只体检（安装器装完跑这一条就够）
      tavotto doctor --json --write-manifest    体检并把 install.json 刷新成「我在这儿」
      tavotto doctor --json --remove-manifest   卸载时清掉 install.json

    退出码：0 = 这套装置能用（找得到自己、CLI 可执行）；1 = 有硬伤（下面
    `problems` 里逐条说）。**安装器拿它当验收**：装完连自己都定位不到，
    那这个包发出去也只会在用户机器上表现为「Codex 找不到 Tavotto」。

    `problems` 的每一条都是 `{"code", "message"}`：**code 稳定，message 随时
    可改**（与 `tavotto open` 的失败同一条纪律）。只给一句中文的话，调用方
    要区分「清单写不出来」和「这个包漏打了 CLI」就只能去匹配字符串——而这两
    件事的处置完全不同：前者还能用，后者得重装。
    """
    ap = argparse.ArgumentParser(
        prog="tavotto doctor",
        description=f"Check this {PRODUCT_NAME} installation and maintain its install manifest.",
    )
    ap.add_argument("--json", action="store_true", help="print machine-readable output")
    ap.add_argument(
        "--write-manifest",
        action="store_true",
        help="refresh the install manifest to this installation (used by installers and upgrades)",
    )
    ap.add_argument(
        "--remove-manifest",
        action="store_true",
        help="delete the install manifest (used when uninstalling)",
    )
    ap.add_argument(
        "--migrate",
        action="store_true",
        help="copy user data from Magplot 0.7 (settings, layouts, version history, "
        f"AI records) into {PRODUCT_NAME}; existing files are never overwritten and the old data is left untouched",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="with --migrate: print the migration plan and write nothing",
    )
    ap.add_argument(
        "--rollback-migration",
        action="store_true",
        help="delete the files created by the last migration, as listed in its report (the old data is not affected)",
    )
    args = ap.parse_args(argv)

    from .. import __version__
    from . import locate

    if args.write_manifest and args.remove_manifest:
        # `--json` 一旦给了，**失败也必须是一行 JSON**（与 `tavotto open` 同一条
        # 纪律）。只往 stderr 写一句中文，机器调用方就拿不到 code，只能去匹配
        # 字符串——而这条恰恰是它自己把参数拼错了，最该被程序读懂。
        msg = "--write-manifest and --remove-manifest cannot be used together"
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "protocol": locate.PROTOCOL_VERSION,
                        "code": "bad_manifest_action",
                        "error": msg,
                        "problems": [{"code": "bad_manifest_action", "message": msg}],
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(msg, file=sys.stderr)
        return 2

    if args.migrate or args.rollback_migration:
        return _doctor_migrate(args)

    problems: list[dict] = []
    me = locate.describe_self()
    report = {
        "ok": True,
        "product": PRODUCT_NAME,
        "version": __version__,
        "protocol": locate.PROTOCOL_VERSION,
        "executable": sys.executable,
        "frozen": bool(me["frozen"]),
        "cli": me["cli"],
        "desktop": me["desktop"],
        "install_dir": me["install_dir"],
        "manifest": {
            "path": locate.manifest_path(),
            "action": "read",
            "written": False,
            "removed": False,
        },
        "problems": problems,
    }

    if (args.remove_manifest or args.write_manifest) and not locate.owns_manifest():
        # 测试版（ADR 0234）：清单是正式版的，安装 / 卸载测试版都不碰它。这不是故障，体检照样通过
        report["manifest"]["action"] = "skipped"
        report["manifest"]["code"] = ERR_BETA_CHANNEL
    elif args.remove_manifest:
        report["manifest"]["action"] = "remove"
        report["manifest"]["removed"] = locate.remove_manifest()
    elif args.write_manifest:
        report["manifest"]["action"] = "write"
        try:
            path = locate.write_manifest({**me, "source": "installer"})
            report["manifest"]["path"] = path
            report["manifest"]["written"] = True
        except OSError as exc:
            # 清单写不出来不代表这台机器不能用：已知安装位置那条腿还在。
            # 但要如实说，别让安装器以为一切正常。
            problems.append(
                {
                    "code": "manifest_write_failed",
                    "message": f"Could not write the install manifest ({exc}); other programs can still find {PRODUCT_NAME} at its known install locations",
                }
            )
    else:
        found = locate.read_manifest()
        report["manifest"]["found"] = bool(found)
        if found:
            report["manifest"]["stale"] = found["stale"]
            report["manifest"]["cli"] = found["cli"]
            report["manifest"]["desktop"] = found["desktop"]

    if me["frozen"] and not me["cli"]:
        # 冻结产物里没有 console 版 CLI = 这个安装包漏打了 tavotto-cli，
        # 外部程序（Codex 插件）只能看到一个不能当 CLI 用的 GUI 可执行文件。
        problems.append(
            {
                "code": "bundled_cli_missing",
                "message": "This installation does not include tavotto-cli (the console command line), "
                f"so other programs cannot find {PRODUCT_NAME} from its install location. "
                "Please reinstall the latest version.",
            }
        )
    # `notes` 是**不翻 ok 的提示**：装置能用，但有一件事值得知道。
    # 2026-08-20 实测的那台机器就是这样：旧 Magplot.app 目录被就地升级成了
    # Tavotto 0.8.0，文件都在、签名有效，doctor 报「一切正常」——而桌面启动
    # 异常时这条目录名错位正是第一线索，不说出来用户毫无抓手。
    notes: list[dict] = report.setdefault("notes", [])
    install_dir = me["install_dir"] or ""
    if (
        sys.platform == "darwin"
        and install_dir.endswith(".app")
        and not install_dir.endswith(f"/{PRODUCT_NAME}.app")
    ):
        notes.append(
            {
                "code": "bundle_dir_renamed",
                "message": f"The install folder name does not match the product: {install_dir} "
                "(usually an older folder that was upgraded in place). This does not affect "
                f"functionality; if the desktop app fails to start, uninstall it and reinstall to {PRODUCT_NAME}.app.",
            }
        )
    # 旧 Magplot 数据还在、又没迁移过：明说有一条产品化的迁移路，
    # 别让最早那批用户以为升级 = 从零开始（P1-08）。
    try:
        from . import migrate

        if migrate.legacy_found() and not migrate.report_path().is_file():
            notes.append(
                {
                    "code": "magplot_data_found",
                    "message": "Magplot 0.7 user data was found. Run `tavotto doctor --migrate` to copy "
                    f"its settings, layouts, version history and AI records into {PRODUCT_NAME} "
                    "(files are copied, never overwritten, and the old data is left untouched; "
                    "add --dry-run to preview the plan).",
                }
            )
    except Exception:  # noqa: BLE001 — 体检的附注绝不能把体检本身弄挂
        pass
    report["ok"] = not problems
    # 顶层也给一个 code：调用方最常问的就是「这次到底哪儿不对」，
    # 不该逼它先去翻数组。多个问题时取第一个（严重程度按追加顺序）。
    report["code"] = problems[0]["code"] if problems else None

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"* {PRODUCT_NAME} {report['version']}")
        print(f"* Executable:       {report['executable']}")
        print(f"* Command line:     {report['cli'] or '(none)'}")
        print(f"* Desktop app:      {report['desktop'] or '(not installed or not found)'}")
        print(f"* Install manifest: {report['manifest']['path']} ({report['manifest']['action']})")
        for problem in problems:
            print(f"! [{problem['code']}] {problem['message']}")
        for note in report["notes"]:
            print(f"~ [{note['code']}] {note['message']}")
    return 0 if report["ok"] else 1
