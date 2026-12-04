"""桌面壳的关窗询问闸（issue #223）：两侧同源 + 兜底不许被摘掉。

为什么这几条要用 Python 测（而不是留给任一侧的单测）：

* **同源对站在两侧之外。** 壳发 `tavotto:close-requested`、前端听同一个名字；
  答复的词汇表（`hold`/`close`/`cancel`）壳认一份、前端写一份。名字或词汇漂了，
  Rust 的 `cargo test` 与前端的 vitest **各自都是绿的**——坏法只在真机上现形，
  表现是「点关闭按钮之后什么都不发生，两秒后窗口自己关了」。
* **`#[tauri::command]` 的 ACL 漏配是静默失败**（`src-tauri/AGENTS.md`：三处
  少一处 invoke 被直接拒）。这里对本闸的两个命令各查三处，与
  `test_desktop_i18n.py::test_set_menu_locale_is_declared_in_all_three_places`
  同一形状。（PR #255 用**枚举** `main.rs` 里所有命令的方式取代这类白名单；
  它落地之后本文件这两条就是冗余的，删掉即可。）
* **能拦住窗口的地方只许有一个。** 拦下窗口却没人应答时若不强关，用户得到的
  是一个**关不掉的窗口**——那比「关窗不提示」坏得多，他只能去杀进程，而杀进程
  连防抖窗口内的最后一次编辑都保不住。所以「拦」的入口收成一个（`hold_window`），
  这里数它有几个；**那个入口真的起了看门狗**由 Rust 侧的行为判据钉住
  （文本判据看不见可达性，`if false { … }` 能大摇大摆走过去）。

`src-tauri/` 不进 wheel/sdist，因此整个文件在没有它的树上跳过。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.support.rustsrc import (
    allow_permission,
    capability_permissions,
    handler_commands,
    manifest_commands,
    tauri_commands,
)

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"
MAIN_RS = TAURI / "src" / "main.rs"
DESKTOP_TS = ROOT / "web" / "src" / "lib" / "desktop.ts"
CLOSE_GUARD_TS = ROOT / "web" / "src" / "lib" / "closeGuard.ts"

pytestmark = pytest.mark.skipif(
    not MAIN_RS.is_file(), reason="没有 src-tauri/（wheel/sdist 里不含桌面壳）"
)

#: 壳 → 前端的关窗询问事件。两侧各自写死，这里是它们唯一的比对处。
CLOSE_EVENT = "tavotto:close-requested"

#: 本闸新增的命令。ACL 三处齐全才 invoke 得动。
CLOSE_COMMANDS = ("arm_close_guard", "resolve_close_request")

#: 壳 → 前端的退出冲刷通知（⌘Q / 「退出」菜单，2026-12-04）与它的两个命令。
QUIT_EVENT = "tavotto:quit-requested"
QUIT_COMMANDS = ("arm_quit_guard", "resolve_quit_request")
QUIT_GUARD_TS = ROOT / "web" / "src" / "lib" / "quitGuard.ts"


def _main_rs() -> str:
    return MAIN_RS.read_text(encoding="utf-8")


def test_the_close_event_name_is_one_string_on_both_sides():
    """壳发的与前端听的必须逐字相同，且各自只出现一次。"""
    rs = _main_rs()
    ts = DESKTOP_TS.read_text(encoding="utf-8")
    assert rs.count(f'"{CLOSE_EVENT}"') == 1, "壳里这个事件名不是恰好一处"
    assert ts.count(f"'{CLOSE_EVENT}'") == 1, "前端里这个事件名不是恰好一处"
    # 询问只发给**被拦的那个窗口**（主窗口 / 远程实例窗口各一道闸，ADR 0105）
    hold = rs[rs.index("impl CloseHold for TauriCloseHold") :]
    hold = hold[: hold.index("\n}\n")]
    assert re.search(
        rf'emit_to\(\s*self\s*\.\s*label\s*\.\s*as_str\(\)\s*,\s*"{CLOSE_EVENT}"', hold
    ), "壳没有把询问发给被拦的那个窗口"
    assert f"listen('{CLOSE_EVENT}'" in ts, "前端没有订阅它"


def test_the_decision_vocabulary_is_the_same_closed_set_on_both_sides():
    """`hold` / `close` / `cancel` 三个词，壳认一份、前端写一份。

    前端多写一个壳不认的词，壳会把它当错误退回去——而 `resolveDesktopCloseRequest`
    吞掉异常返回 false，于是那次答复**静默丢失**，窗口挂到看门狗超时。
    """
    rs = _main_rs()
    impl = rs[rs.index("impl CloseDecision {") :]
    impl = impl[: impl.index("\n}\n")]
    rust_words = set(re.findall(r'"(\w+)" => Some\(', impl))

    ts = DESKTOP_TS.read_text(encoding="utf-8")
    union = re.search(r"export type CloseDecision =([^\n]+)", ts)
    assert union, "前端没有 CloseDecision 联合类型"
    ts_words = set(re.findall(r"'(\w+)'", union.group(1)))

    assert rust_words == ts_words == {"hold", "close", "cancel"}, (
        f"关窗答复的词汇表两侧不一致：rust={sorted(rust_words)} ts={sorted(ts_words)}"
    )


@pytest.mark.parametrize("command", CLOSE_COMMANDS + QUIT_COMMANDS)
def test_the_close_guard_commands_are_declared_in_all_three_places(command: str):
    # 三处都读结构（`tests/support/rustsrc.py`）：注释里、无关字符串里写着命令名不算登记
    assert command in tauri_commands(), "main.rs 里没有这个 #[tauri::command]"
    assert command in manifest_commands(), "build.rs 的 AppManifest::commands 里没有它"
    assert allow_permission(command) in capability_permissions(), "capability 没放行它"
    assert command in handler_commands(), "generate_handler 里没有它"


def test_only_one_place_in_the_shell_can_stop_a_window_from_closing():
    """`api.prevent_close()` 在整个壳里只许有一处，且必须在 `hold_window` 那条路上。

    **这条不负责证明「看门狗真的起了」**——那是行为判据，在 Rust 侧
    （`holding_a_window_always_arms_a_watchdog_for_the_same_generation`：用一个
    记录型 fake 跑 `hold_window`，断言「拦 + 问 + 起看门狗」三件事都发生、
    且代号一致）。这里只回答一个**计数**问题：有几个地方能让窗口关不掉。

    原先这一位写成「在 `on_close_requested` 的函数体里搜 `spawn_close_watchdog(`」，
    那是个**空门禁**：`if false { spawn_close_watchdog(…) }` 也含那个 token，
    剥掉注释也拦不住——子串判据看不见可达性。换成「拦的入口只有一个，而那个入口
    的行为有单测钉住」之后，两条合起来才真的守住了「没有看门狗 = 关不掉的窗口」。
    """
    rs = _main_rs()
    calls = rs.count("prevent_close()")
    # trait 里的定义 + impl 里的实现 + 实现体内对真 api 的那一次调用
    assert calls == 3, (
        f"`prevent_close()` 出现了 {calls} 次（预期 3：trait 声明 / impl 签名 / "
        "impl 体内对 api 的调用）。多出来的那一处能独立拦住窗口，"
        "而它不在 hold_window 上，也就没有看门狗兜底"
    )
    impl = rs[rs.index("impl CloseHold for TauriCloseHold") :]
    impl = impl[: impl.index("\n}\n")]
    assert "self.api.prevent_close()" in impl, "真正拦窗口的那一下不在 CloseHold 的实现里"

    handler = rs[rs.index("fn on_close_requested(window: &tauri::Window") :]
    handler = handler[: handler.index("\n}\n")]
    assert "hold_window(" in handler, "窗口事件处理器没有走 hold_window 这唯一入口"


def test_the_close_guard_reuses_the_one_unsaved_predicate():
    """「有没有未落盘的工作」全产品只有一份判据（ADR 0024 的关闭保护）。

    在这里另写一份的表现是**刷新会拦、关窗不拦**（或者反过来），而两侧的单测
    各自都绿——因为它们各自问的是自己那一份。
    """
    src = CLOSE_GUARD_TS.read_text(encoding="utf-8")
    assert re.search(
        r"import \{[^}]*\bhasUnsavedWork\b[^}]*\} from '@/store/documentStore'", src
    ), "closeGuard.ts 没有从 documentStore 取那份唯一的判据"


def _production(rs: str) -> str:
    """去掉 `#[cfg(test)] mod tests` 与整行 `//` 注释：注释里写着 `api.prevent_exit()` 不算一处。"""
    end = rs.find("#[cfg(test)]\nmod tests")
    body = rs[:end] if end >= 0 else rs
    return "\n".join(line.split("//")[0] for line in body.splitlines())


def test_the_quit_event_name_is_one_string_on_both_sides():
    """退出冲刷通知：壳发的与前端听的逐字相同，且只发给 arm 过的那些窗口。"""
    rs = _main_rs()
    ts = DESKTOP_TS.read_text(encoding="utf-8")
    assert rs.count(f'"{QUIT_EVENT}"') == 1, "壳里这个事件名不是恰好一处"
    assert ts.count(f"'{QUIT_EVENT}'") == 1, "前端里这个事件名不是恰好一处"
    hold = rs[rs.index("impl QuitHold for TauriQuitHold") :]
    hold = hold[: hold.index("\n}\n")]
    assert re.search(rf'emit_to\(\s*label\s*\.\s*as_str\(\)\s*,\s*"{QUIT_EVENT}"', hold), (
        "壳没有把通知发给被等的那些窗口"
    )
    assert f"listen('{QUIT_EVENT}'" in ts, "前端没有订阅它"


def test_the_quit_vocabulary_is_the_same_closed_set_on_both_sides():
    """`hold` / `done` 两个词，壳认一份、前端写一份；**没有取消**——用户要的是退出。"""
    rs = _main_rs()
    impl = rs[rs.index("impl QuitDecision {") :]
    impl = impl[: impl.index("\n}\n")]
    rust_words = set(re.findall(r'"(\w+)" => Some\(', impl))

    ts = DESKTOP_TS.read_text(encoding="utf-8")
    union = re.search(r"export type QuitDecision =([^\n]+)", ts)
    assert union, "前端没有 QuitDecision 联合类型"
    ts_words = set(re.findall(r"'(\w+)'", union.group(1)))

    assert rust_words == ts_words == {"hold", "done"}, (
        f"退出答复的词汇表两侧不一致：rust={sorted(rust_words)} ts={sorted(ts_words)}"
    )


def test_only_the_quit_gate_can_stop_the_app_from_exiting():
    """`api.prevent_exit()` 在生产代码里只许两处：`TauriQuitHold`（拦 + 问 + 起两条看门狗，
    行为由 Rust 单测 `holding_the_app_always_arms_both_watchdogs_for_the_same_generation` 钉住）
    与 `on_exit_requested` 的重复退出那一臂（不起新的一代，第一代的看门狗仍在跑）。

    多出来的一处能独立拦住退出、却没有看门狗兜底——那就是「退不掉的应用」。
    """
    prod = _production(_main_rs())
    calls = re.findall(r"\bapi\s*\.\s*prevent_exit\(\)", prod)
    assert len(calls) == 2, f"`api.prevent_exit()` 出现了 {len(calls)} 次（预期 2）"
    impl = prod[prod.index("impl QuitHold for TauriQuitHold") :]
    impl = impl[: impl.index("\n}\n")]
    assert "self.api.prevent_exit()" in impl
    handler = prod[prod.index("fn on_exit_requested(app: &tauri::AppHandle") :]
    handler = handler[: handler.index("\n}\n")]
    assert re.search(r"QuitVerdict::Hold\s*=>\s*api\.prevent_exit\(\)", handler)
    assert "hold_app(" in handler, "退出事件处理器没有走 hold_app 这唯一入口"
    # 退出事件真的接到了处理器上
    assert re.search(r"RunEvent::ExitRequested\s*\{[^}]*\}\s*=\s*&event", prod)
    assert "on_exit_requested(app_handle" in prod


def test_the_quit_flush_writes_the_local_copy_before_answering():
    """前端答 `hold` 之前必须已经冲刷过（本机副本是 `flushAutosave` 的第一步，同步写）；
    `done` 必须在 `finally` 里——写不成、超时、抛了都照样答，退出不许被冲刷卡住。"""
    src = QUIT_GUARD_TS.read_text(encoding="utf-8")
    body = src[src.index("export async function answerQuitRequest") :]
    body = body[: body.index("\n}\n")]
    # 第一次通知那条路（`flushing = true` 之后）：先冲刷、后答 hold
    # 先收尾正在进行的编辑（与手动保存同一套），再冲刷——不然打字中的新文字不在快照里
    first = body[body.index("flushing = true") :]
    assert (
        first.index("finishFocusedRichText()")
        < first.index("runDiscreteAction('app'")
        < first.index("flushAutosaveBeforeQuit")
        < first.index("resolveDesktopQuitRequest('hold')")
    )
    fin = body[body.index("} finally {") :]
    assert "resolveDesktopQuitRequest('done')" in fin
