"""设置 › 通用 ›「界面大小」（反馈 TVM-PW9K）：真 WebView2 上整页放大。

jsdom / 浏览器量不到的三件事：壳真的把页面放大了（CSS 视口按比例变小）；顶栏「菜单」弹出的系统菜单仍贴着
按钮（页面给的是 CSS 像素，壳按窗口逻辑像素弹）；关掉再开仍是选过的那一档。
"""

from __future__ import annotations

import time

_ROW = '[data-testid="settings-ui-scale"]'


def _viewport(d) -> tuple[float, float]:
    return tuple(d.js("return [innerWidth, devicePixelRatio]"))


def _choose(d, percent: int) -> None:
    d.js("document.querySelector('[data-rail=\"settings\"]').click()")
    d.wait_js(f"return !!document.querySelector('{_ROW}')", timeout=15, what="「界面大小」这一行")
    hit = d.js(
        f"const r = [...document.querySelectorAll('{_ROW} [role=\"radio\"]')]"
        ".find(e => e.textContent === arguments[0]); r && r.click(); return !!r",
        f"{percent}%",
    )
    assert hit, f"没有 {percent}% 这一档"


def _menu_drop(app, win32, d) -> float:
    """点「菜单」按钮，返回弹出菜单顶边离窗口顶边多少物理像素。"""
    hwnd, pid = app.hwnd(), app.proc.pid
    d.js("document.querySelector('[data-app-menu-button]').click()")
    deadline = time.monotonic() + 15
    while not (pops := win32.popup_menu_windows(pid)):
        assert time.monotonic() < deadline, "点了「菜单」按钮 15s 还没弹出菜单"
        time.sleep(0.1)
    try:
        return win32.window_rect(pops[0].hwnd)[1] - win32.window_rect(hwnd)[1]
    finally:
        win32.dismiss_popup_menu(pid, hwnd)


def test_interface_size_scales_the_page_and_survives_restart(desktop_app, project_dir, win32):
    d = desktop_app.launch("--open", str(project_dir))
    width, dpr = _viewport(d)
    bottom = (
        "return document.querySelector('[data-app-menu-button]').getBoundingClientRect().bottom"
    )
    css_before, drop_before = d.js(bottom), _menu_drop(desktop_app, win32, d)

    _choose(d, 125)
    d.wait_js(
        "return Math.abs(innerWidth * 1.25 - arguments[0]) <= 2",
        width,
        timeout=15,
        what="CSS 视口缩到原来的 1/1.25",
    )
    assert abs(_viewport(d)[1] - dpr * 1.25) < 0.02
    assert d.js("return document.documentElement.scrollWidth <= innerWidth"), "放大后出现横向溢出"

    # 弹出位置只比**差值**：窗框与菜单自身的边距在两次测量里相同
    moved = _menu_drop(desktop_app, win32, d) - drop_before
    expected = (d.js(bottom) * 1.25 - css_before) * dpr
    assert abs(moved - expected) <= 3, f"菜单没跟着按钮走：移了 {moved}px，应为 {expected:.1f}px"

    desktop_app.close_window(save_if_prompted=True)
    d = desktop_app.launch("--open", str(project_dir))
    d.wait_js(
        "return Math.abs(innerWidth * 1.25 - arguments[0]) <= 2",
        width,
        timeout=15,
        what="重开后仍是 125%",
    )
