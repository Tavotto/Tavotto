"""应用页没了的两种真机情形：页面进程退出、引擎不在时重新加载。规则 docs/rules/desktop/page-failure.md。

判据的主语是**用户看到的那一页与它的按钮**：窗口落在壳自带的 page-failed.html、显示对应的情况、
按「重新加载」后画布上的对象回来、点关闭立刻关得掉。页面进程用操作系统的 TerminateProcess 真杀。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from _canvas import object_ids, place_figure, wait_on_disk
from _identity import bundle_id
from _webdriver import Driver, WebDriverError


def _page(app) -> str:
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{app.port}/json/list", timeout=2) as r:
            pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
    except OSError:
        return ""
    return pages[0]["url"] if len(pages) == 1 else ""


def _on_failed_page(app, kind: str, timeout: float = 30.0) -> Driver:
    """等窗口落到失败页的这一种情况，再重新附着（旧会话随页面进程一起没了）。"""
    deadline = time.monotonic() + timeout
    while f"/page-failed.html?kind={kind}&" not in (url := _page(app)):
        assert app.proc.poll() is None, "壳自己退了"
        assert time.monotonic() < deadline, f"没有落到 {kind} 页，现在是 {url.split('#')[0]}"
        time.sleep(0.1)
    app._detach()
    app.driver = Driver(app.driver_url, f"127.0.0.1:{app.port}", attach_timeout=30)
    return app.driver


def _command_line(pid: int) -> str:
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",  # 命令行里有中文路径，控制台代码页不一定是 UTF-8；这里只找 ASCII 参数
        timeout=60,
        check=False,
    )
    return out.stdout


def _kill(app, wanted) -> int:
    """只结束本用例起的那棵进程树里的进程（按句柄持有，PID 不会被复用）。"""
    app._capture_tree()
    hit = [p for p in app.tree if p.alive() and wanted(p)]
    assert hit, "进程树里没有要结束的那个进程"
    for p in hit:
        assert p.terminate(), p
    return len(hit)


def _is_renderer(p) -> bool:
    return p.name.casefold() == "msedgewebview2.exe" and "--type=renderer" in _command_line(p.pid)


def _click_primary(d: Driver) -> None:
    try:
        d.js("document.getElementById('primary').click()")
    except (OSError, WebDriverError):
        pass  # 页面随即被换掉，驱动可能收不到回复


def _log(app) -> str:
    import os

    path = Path(os.environ["LOCALAPPDATA"], bundle_id(), "logs", "sidecar.log")
    return path.read_text(encoding="utf-8", errors="replace")


def test_a_dead_page_process_shows_crash_and_reload_brings_the_autosave_back(
    desktop_app, project_dir
):
    d = desktop_app.launch("--open", str(project_dir))
    oid = place_figure(d, "Fig2_yield.pdf")
    wait_on_disk(desktop_app.data_dir, oid)
    before = sorted(object_ids(d))
    logged = len(_log(desktop_app))

    _kill(desktop_app, _is_renderer)
    d = _on_failed_page(desktop_app, "crash")
    assert d.js("return document.getElementById('code').textContent") == "page_process_gone"
    assert d.js("return document.getElementById('second').hidden") is True
    lines = [x for x in _log(desktop_app)[logged:].splitlines() if x.startswith("[page]")]
    assert lines == ["[page] page_process_gone detail=render_process_exited action=crash"]

    # 会话里有过编辑：壳不许从这一页重启整个应用
    denied = d.js_async(
        "const done = arguments[arguments.length - 1];"
        "window.__TAURI_INTERNALS__.invoke('page_failed_restart').then(() => done('ok'), e => done(String(e)))"
    )
    assert denied == "not_available"

    _click_primary(d)
    desktop_app.ready()
    d = desktop_app.driver
    d.wait_js(
        "return JSON.stringify([...document.querySelectorAll('[data-object-id]')]"
        ".map(e => e.getAttribute('data-object-id')).sort()) === JSON.stringify(arguments[0])",
        before,
        timeout=60,
        what="自动保存的对象回到画布",
    )


def test_closing_the_crash_page_does_not_wait_for_the_close_guard(desktop_app, project_dir, win32):
    desktop_app.launch("--open", str(project_dir))
    _kill(desktop_app, _is_renderer)
    _on_failed_page(desktop_app, "crash")
    hwnd = desktop_app.hwnd()
    desktop_app._detach()
    start = time.monotonic()
    win32.post_close(hwnd)
    while any(x.hwnd == hwnd and x.visible for x in win32.top_windows({desktop_app.proc.pid})):
        # 关窗询问的看门狗是 2 秒（CLOSE_ACK_TIMEOUT）：窗口必须明显早于它消失
        # wallclock-ok: 实测 28–60 ms（Lab 8 次，run 20261222T122534Z-ecea13）；上限 = 1.5 s；反证 闸没放开就要等满 2000 ms
        assert time.monotonic() - start < 1.5, "失败页上点关闭在等看门狗"
        time.sleep(0.02)
    assert desktop_app.proc.wait(timeout=30) == 0


def test_with_the_engine_gone_reloading_offers_a_restart_that_works(desktop_app, project_dir):
    from scripts.ci import proctree

    d = desktop_app.launch("--open", str(project_dir))
    logged = len(_log(desktop_app))
    sidecar = desktop_app.exe.name.casefold()
    _kill(
        desktop_app,
        lambda p: p.name.casefold() == sidecar and "--desktop-sidecar" in _command_line(p.pid),
    )
    time.sleep(1.5)  # 壳每秒看一次引擎还在不在
    try:
        d.js("location.reload()")
    except (OSError, WebDriverError):
        pass
    # 页面接手过，但引擎已经没了：重新加载不可能成功，直接给「重新启动」
    d = _on_failed_page(desktop_app, "again")
    assert d.js("return document.getElementById('code').textContent") == "page_load_failed"
    assert d.js("return document.getElementById('second').hidden") is False
    lines = [x for x in _log(desktop_app)[logged:].splitlines() if x.startswith("[page]")]
    assert [x.rsplit("=", 1)[1] for x in lines] == ["retry", "again"], lines
    assert all(x.startswith("[page] page_load_failed detail=") for x in lines)

    job = proctree.adopt(desktop_app.proc)
    assert job is not None
    try:
        _click_primary(d)
        desktop_app._detach()
        assert desktop_app.proc.wait(timeout=30) == 0
        deadline = time.monotonic() + 90
        while not (url := _page(desktop_app)).startswith("http://127.0.0.1:"):
            assert time.monotonic() < deadline, f"重新启动后没有打开页面：{url.split('#')[0]}"
            time.sleep(0.25)
    finally:
        job.close()


#: 假引擎：握手与就绪探测照真的来，首页连接一律直接断开——「引擎好好的，页面就是加载不出来」。
#: 有 `serve` 标记文件时首页正常回一句话（重新启动之后那一次用）。stdin 关闭即退出，同真引擎。
FAKE_ENGINE = r"""
import http.server, json, os, pathlib, socket, struct, sys, threading
here = pathlib.Path(__file__).parent
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        home = self.path.split('?')[0] == '/'
        with (here / 'hits.txt').open('a') as f:
            f.write('home\n' if home else 'other\n')
        if home and not (here / 'serve').exists():
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('hh', 1, 0))
            self.connection.close()
            return
        body = b'{"version": "0", "build": "0"}' if not home else b'<p id="served">served</p>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html' if home else 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
sys.stdin.readline()
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
out = pathlib.Path(os.environ['TAVOTTO_DESKTOP_HANDSHAKE'])
tmp = out.with_name(out.name + '.tmp')
tmp.write_text(json.dumps({'ready': True, 'port': srv.server_address[1], 'pid': os.getpid()}))
os.replace(tmp, out)
sys.stdin.read()
os._exit(0)
"""


def test_a_page_that_never_loads_goes_load_then_again_then_restarts(desktop_app, monkeypatch):
    import sys

    from scripts.ci import proctree

    desktop_app.data_dir.mkdir(parents=True, exist_ok=True)
    script = desktop_app.data_dir / "engine.py"
    script.write_text(FAKE_ENGINE, encoding="utf-8")
    monkeypatch.setenv("TAVOTTO_SIDECAR_EXE", getattr(sys, "_base_executable", sys.executable))
    monkeypatch.setenv("TAVOTTO_SIDECAR_ARGS", str(script))
    logged = len(_log(desktop_app))

    def homes() -> int:
        return (script.parent / "hits.txt").read_text().split().count("home")

    desktop_app.proc = subprocess.Popen(
        [str(desktop_app.exe)], env=desktop_app.env(), cwd=str(desktop_app.data_dir)
    )
    d = _on_failed_page(desktop_app, "load", timeout=90)
    tried = homes()
    assert d.js("return document.getElementById('second').hidden") is True
    _click_primary(d)
    d = _on_failed_page(desktop_app, "again")
    assert homes() > tried, "点了重新加载却没有再去加载"
    lines = [x for x in _log(desktop_app)[logged:].splitlines() if x.startswith("[page]")]
    assert [x.rsplit("=", 1)[1] for x in lines] == ["retry", "load", "again"], lines

    # 「重新启动」：原壳正常退出，替代它的新壳打开了页面
    (script.parent / "serve").touch()
    job = proctree.adopt(desktop_app.proc)
    assert job is not None
    try:
        _click_primary(d)
        desktop_app._detach()
        assert desktop_app.proc.wait(timeout=30) == 0
        deadline = time.monotonic() + 60
        while not (url := _page(desktop_app)).startswith("http://127.0.0.1:"):
            assert time.monotonic() < deadline, f"重新启动后没有打开页面：{url.split('#')[0]}"
            time.sleep(0.25)
        assert job.active_count()
    finally:
        job.close()
