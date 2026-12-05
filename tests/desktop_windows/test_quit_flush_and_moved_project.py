"""1.0 发版前的 Windows 真窗口验收（2026-12-05）：两条原先只在 Mac 真机验过的行为。

* **「文件 → 退出」先冲刷再退**（#2573）：Windows 上「退出」原先是预定义角色（`PostQuitMessage`），
  直达 `RunEvent::Exit`、不经 `ExitRequested`，防抖窗口里的最后一次编辑就丢了。现在是壳自建的
  `shell-quit` → `app.exit` → 退出冲刷闸。判据：放一张图后**不等落盘立刻退出**（本机槽位停手 1 s 才写、
  写进项目停手 5 s 才写），退出后本机槽位与项目 `tavottofile/` 里都要有它，重开后它在画布上。
  没有冲刷闸时两处都还没写——这条的判别力来自「不等」。
* **整个项目文件夹挪走后重开，图直接回来**（ADR 0211）：自动保存写进项目自己的 `tavottofile/`，
  文件夹搬到哪里排版跟到哪里。判据：写进项目之后关窗、改名整个文件夹、用新路径打开，画布上是原来那几个对象。

菜单命令 id 从顶栏「菜单」弹出的那份真菜单读（同 `test_menu_keyboard_focus.py`）；「退出」在 Windows 上
不挂加速键，按文案认。
"""

from __future__ import annotations

import time
from pathlib import Path

from _canvas import object_ids, place_figure, wait_on_disk
from test_menu_keyboard_focus import _menu
from test_restart_restore import _assert_restored


def _project_docs_with(project_dir: Path, oid: str) -> list[Path]:
    """项目 `tavottofile/` 下含这个对象的 JSON（工作副本 / 时间线节点）。"""
    root = project_dir / "tavottofile"
    hits = []
    for f in sorted(root.rglob("*.json")) if root.is_dir() else []:
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            continue
        if oid in text:
            hits.append(f)
    return hits


def _listing(project_dir: Path) -> list[str]:
    root = project_dir / "tavottofile"
    if not root.is_dir():
        return ["（tavottofile 不存在）"]
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_file_quit_flushes_the_last_edit_before_exiting(desktop_app, project_dir, win32):
    d = desktop_app.launch("--open", str(project_dir))
    items = _menu(desktop_app, win32, d)
    quits = [i for i in items if i.label == "退出"]
    assert len(quits) == 1, f"菜单里叫「退出」的项不是一个：{[i.path for i in items]}"

    oid = place_figure(d, "Fig2_yield.pdf")
    # 不等落盘：这一刻本机槽位（停手 1 s）和项目（停手 5 s）都还没写
    hwnd = desktop_app.hwnd()
    desktop_app._detach()
    t0 = time.monotonic()
    win32.post_menu_command(hwnd, quits[0].command_id, from_accelerator=False)
    try:
        code = desktop_app.proc.wait(timeout=30)
    except Exception:
        raise AssertionError("「文件 → 退出」之后 30 s 壳还没退（退出冲刷闸卡住？）") from None
    took = time.monotonic() - t0
    assert code == 0, f"「文件 → 退出」之后壳的退出码是 {code}"
    assert desktop_app.leftovers() == [], "退出之后还有子进程活着（孤儿）"

    # 进程已经没了：现在磁盘上有就是退出前冲刷写的，没有就再也不会有
    slot = wait_on_disk(desktop_app.data_dir, oid, timeout=0.5)
    assert slot, "退出后本机槽位里没有刚放的图"
    assert _project_docs_with(project_dir, oid), (
        f"退出后项目 tavottofile/ 里没有刚放的图 {oid}（退出用了 {took:.1f}s）：{_listing(project_dir)}"
    )

    d = desktop_app.launch(expect="project")
    _assert_restored(d, [oid], "「文件 → 退出」再开", ("-", desktop_app.origin()))


def test_moved_project_folder_reopens_with_its_layout(desktop_app, project_dir):
    d = desktop_app.launch("--open", str(project_dir))
    oid = place_figure(d, "Fig2_yield.pdf")
    wait_on_disk(desktop_app.data_dir, oid)
    # 写进项目要停手 5 s（PROJECT_QUIET_MS）；给足余量
    deadline = time.monotonic() + 45
    while not _project_docs_with(project_dir, oid):
        assert time.monotonic() < deadline, (
            f"45 s 内项目 tavottofile/ 里没有写进含 {oid} 的文档：{_listing(project_dir)}"
        )
        time.sleep(0.5)
    before = object_ids(d)

    code = desktop_app.close_window()
    assert code == 0, f"WM_CLOSE 之后壳的退出码是 {code}"
    assert desktop_app.leftovers() == [], "关窗之后还有子进程活着（孤儿）"

    moved = project_dir.with_name(project_dir.name + "（挪过）")
    project_dir.rename(moved)
    assert not project_dir.exists() and moved.is_dir()

    d = desktop_app.launch("--open", str(moved))
    try:
        _assert_restored(d, before, "整夹挪走后重开", ("-", desktop_app.origin()))
    except AssertionError as e:
        body = d.js("return document.body.innerText.slice(0, 600)")
        raise AssertionError(
            f"{e}\n页面文字：{body!r}\n挪后 tavottofile：{_listing(moved)}"
        ) from None
