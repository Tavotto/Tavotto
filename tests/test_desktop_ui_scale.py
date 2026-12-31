"""界面大小（反馈 TVM-PW9K）：壳 ↔ 前端档位同源 + 命令只给主窗口。

档位漂了 = 设置里点了某一档、壳拒绝、控件自己弹回去；少了 ACL / 注册 = 每一档都弹回去。
`src-tauri/` 不进 wheel/sdist，这几条在没有它的树上跳过。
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

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"
CAPS = TAURI / "capabilities"

pytestmark = pytest.mark.skipif(not TAURI.is_dir(), reason="src-tauri/ 不在这棵树上")


def test_scale_steps_are_one_closed_set():
    rs = rust_code((TAURI / "src" / "ui_scale.rs").read_text(encoding="utf-8"))
    ts = (ROOT / "web" / "src" / "lib" / "uiScale.ts").read_text(encoding="utf-8")
    r = re.search(r"pub const UI_SCALES: \[u32; \d+\] = \[([\d, ]+)\];", rs)
    t = re.search(r"export const UI_SCALES = \[([\d, ]+)\] as const", ts)
    assert r and t, (r, t)
    steps = [[int(x) for x in m.group(1).split(",")] for m in (r, t)]
    assert steps[0] == steps[1] == [100, 110, 125]


def test_command_is_registered_and_granted_to_the_main_window_only():
    assert "set_ui_scale" in tauri_commands()
    assert "set_ui_scale" in manifest_commands()
    assert "set_ui_scale" in handler_commands()
    allow = allow_permission("set_ui_scale")
    for path in sorted(CAPS.glob("*.json")):
        granted = allow in json.loads(path.read_text(encoding="utf-8")).get("permissions", [])
        assert granted == (path.name == "main.json"), path.name
    main = rust_code((TAURI / "src" / "main.rs").read_text(encoding="utf-8"))
    body = main[main.index("fn set_ui_scale(") :]
    body = body[: body.index("\n}\n")]
    assert "only_main_window(&window)?" in body
    assert "ui_scale::factor(percent)" in body
