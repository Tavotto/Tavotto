"""页面加载失败页（`src-tauri/src/page_failure.rs` + `shell/page-failed.html`）的权限边界与两侧同源。

状态机、调用方判据、出口次序有 Rust 单测，页面行为在 `web/src/lib/pageFailedPage.test.ts`；这里站在两者之外
读 JSON / HTML / Rust 源码，核权限只落在这一页上、页面认的取值与壳给的是同一个闭集。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.support.rustsrc import (
    allow_permission,
    handler_commands,
    manifest_commands,
    rust_code,
    tauri_commands,
)
from tests.support.shellhtml import inline_script

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"
CAPS = TAURI / "capabilities"
PAGE = TAURI / "shell" / "page-failed.html"
COMMANDS = ["page_failed_reload", "page_failed_restart"]

pytestmark = pytest.mark.skipif(
    not PAGE.is_file(), reason="没有 src-tauri/（wheel/sdist 里不含桌面壳）"
)


def test_the_two_commands_exist_in_all_three_places_and_only_this_capability_grants_them():
    cmds, manifest, handler = tauri_commands(), manifest_commands(), handler_commands()
    for name in COMMANDS:
        assert name in cmds and name in manifest and name in handler, name
    caps = {f.name: json.loads(f.read_text(encoding="utf-8")) for f in CAPS.glob("*.json")}
    cap = caps.pop("page-failed.json")
    # 恰好这两条：不带任何 rescue 权限；只给主窗口的本机壳页面，127.0.0.1 上的引擎页拿不到
    assert sorted(cap["permissions"]) == sorted(allow_permission(n) for n in COMMANDS)
    assert cap["windows"] == ["main"] and cap["local"] is True and "remote" not in cap
    for name, other in caps.items():
        leaked = [p for p in other["permissions"] if p.startswith("allow-page-failed")]
        assert not leaked, f"{name} 放行了 {leaked}"


def test_the_page_and_the_shell_share_kinds_and_codes():
    rust = (TAURI / "src" / "page_failure.rs").read_text(encoding="utf-8")
    kinds = set(re.findall(r'Kind::\w+ => "(\w+)"', rust))
    codes = set(re.findall(r'Reason::\w+ => "(\w+)"', rust))
    script = inline_script(PAGE.read_text(encoding="utf-8"))
    for tag in ("zh-CN", "en-US"):
        start = script.index(f"'{tag}': {{")
        block = script[start : script.index("\n      },", start)]
        assert set(re.findall(r"^\s+(\w+): \[", block, re.M)) == kinds, tag
    listed = re.search(r"const CODES = \[(.*?)\]", script)
    assert listed and set(re.findall(r"'(\w+)'", listed.group(1))) == codes
    assert set(re.findall(r"'page_failed_' \+ what", script)), "页面没有调用壳命令"


def test_the_engine_page_does_not_know_these_commands():
    src = (ROOT / "web" / "src" / "lib" / "desktop.ts").read_text(encoding="utf-8")
    assert "page_failed" not in src


def test_both_guards_tell_the_state_machine_that_the_page_took_over():
    """「接手过」决定崩溃后显示哪一页、能不能从这里重启整个应用：漏接一处就会把可能有编辑的会话当成没打开过。"""
    main = rust_code((TAURI / "src" / "main.rs").read_text(encoding="utf-8"))
    for fn in ("fn arm_close_guard(", "fn arm_quit_guard("):
        body = main[main.index(fn) :]
        assert "note_page_mounted(" in body[: body.index("\n}\n")], fn
    gone = main[main.index("fn release_page_gates(") :]
    gone = gone[: gone.index("\n}\n")]
    assert "close_gates" in gone and "quit_gate" in gone


def test_windows_installs_the_webview2_listeners_on_the_main_window():
    main = rust_code((TAURI / "src" / "main.rs").read_text(encoding="utf-8"))
    assert main.count("page_failure_win::install(") == 1
    win = rust_code((TAURI / "src" / "page_failure_win.rs").read_text(encoding="utf-8"))
    for event in ("add_NavigationStarting", "add_NavigationCompleted", "add_ProcessFailed"):
        assert win.count(f"{event}(") == 1, event
