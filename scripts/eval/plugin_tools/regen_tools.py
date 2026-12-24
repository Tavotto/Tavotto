#!/usr/bin/env python3
"""重生成 `mocks/tavotto/_tools.json`：评测里「模拟的 Tavotto MCP」对外宣告的工具清单。

清单必须与真实宿主 MCP 一致，否则评测量的是一份过期的工具说明。来源是
`codex-plugin/mcp/tavotto_mcp/server.py` 的 `_tools()`——把全部条件开关打开（与
`tests/test_agent_tool_parity.py` 的 `_HOST_GATE_FUNCS` 同一个做法：评测盯「全开时模型看到什么」，
不随本机引擎版本 / 用户设置变），并关掉内嵌画布（`widget.available()` 取决于本机有没有构建产物，
不关会让 `_meta` 随机器变）。

用法（仓库根）::

    python scripts/eval/plugin_tools/regen_tools.py           # 写回 _tools.json
    python scripts/eval/plugin_tools/regen_tools.py --check   # 不写，不一致就退出 1（tests/ 里有同一份看护）

需要能 import `tavotto`（仓库 venv，或 PYTHONPATH=src）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Windows 上流被捕获/重定向时退回系统编码，中文输出会丢（tests/test_windows_regressions.py 的门禁）。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
TOOLS_JSON = HERE / "mocks" / "tavotto" / "_tools.json"

#: 条件开关函数名（`bridge` 里决定某组工具出不出现）。**新增一组条件工具时在这里补**；
#: 漏补会被 `tests/test_plugin_evals.py` 的「开关齐全」用例抓到（它与 test_agent_tool_parity 的表对拍）。
GATE_FUNCS = (
    "journal_catalog_enabled",
    "journal_facts_enabled",
    "fix_to_journal_available",
    "journal_report_available",
    "review_share_available",
    "review_feedback_available",
    "layout_annotate_available",
    "layout_story_available",
    "layout_arrange_available",
    "layout_edit_available",
    "layout_draw_available",
    "layout_render_available",
    "layout_export_available",
    "reference_available",
    "suggest_available",
    "run_settings_available",
    "data_figure_available",
    "fix_host_available",
    "convert_host_available",
    "versions_available",
    "project_journal_available",
    "data_prepare_available",
    "project_overview_available",
    "diagnostics_export_available",
    "feedback_available",
    "project_package_available",
    "palette_available",
)


def _import_server():
    for p in (REPO / "codex-plugin" / "mcp", REPO / "src"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from tavotto_mcp import bridge, server, widget  # noqa: PLC0415

    return bridge, server, widget


def render() -> str:
    """全开时的 `_tools()` → `_tools.json` 的完整文本（缩进 1、保留中文、末尾换行）。"""
    bridge, server, widget = _import_server()
    saved = {n: getattr(bridge, n) for n in GATE_FUNCS}
    saved_available = widget.available
    try:
        for n in GATE_FUNCS:
            setattr(bridge, n, lambda: True)
        widget.available = lambda: False
        tools = server._tools()  # noqa: SLF001
    finally:
        for n, fn in saved.items():
            setattr(bridge, n, fn)
        widget.available = saved_available
    return json.dumps({"tools": tools}, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="只核对，不写；不一致退出 1")
    args = ap.parse_args(argv)
    text = render()
    current = TOOLS_JSON.read_text(encoding="utf-8") if TOOLS_JSON.is_file() else ""
    if args.check:
        if text == current:
            print(f"{TOOLS_JSON.relative_to(REPO)} 与真实工具清单一致")
            return 0
        print(
            f"{TOOLS_JSON.relative_to(REPO)} 与真实工具清单不一致：\n"
            "  运行 python scripts/eval/plugin_tools/regen_tools.py 重生成，并检查新增 / 改名的工具有没有对应的 mock",
            file=sys.stderr,
        )
        return 1
    if text == current:
        print("未变化")
        return 0
    TOOLS_JSON.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {TOOLS_JSON.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
