"""装好的 Tavotto 桌面版：起、关（WM_CLOSE）、强杀、附着 WebDriver。

主语钉死：被测对象是 `TAVOTTO_DESKTOP_EXE` 指向的**安装产物里的壳**（NSIS 装出来的
`Tavotto.exe`），它自己拉起 sidecar、自己建 WebView2——用例不碰 sidecar、不走浏览器。
WebView2 的远程调试端口由 HKLM 策略 `AdditionalBrowserArguments`（值名 `Tavotto.exe`）
打开：环境变量 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` 会被 Tauri 自带的参数覆盖、HKCU 策略
不生效（2026-09-29 在 Windows Server 2025 + 正式版 0.17.0 上实测），这一步归 CI 步骤，
这里只核对它在不在（`policy_problem()`）。
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

import _win32 as w
from _webdriver import Driver, WebDriverError

SHELL_WINDOW_CLASS = "Tauri Window"
POLICY_KEY = r"SOFTWARE\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"

#: 页面「起来了」：在 sidecar 的 http 源上（不是 tauri:// 的启动页），React 根上有东西
PAGE_READY = """
return !window.__dwBeforeReload && location.protocol === 'http:' && document.readyState === 'complete'
  && !!document.querySelector('#root') && document.querySelector('#root').children.length > 0
"""
#: 两种落点：项目编辑器 / 主页
PROJECT_OPEN = "return !!document.querySelector('[data-project-switcher]')"
HOME_SHOWN = "return !!document.querySelector('[data-home-variant]')"


def policy_problem(exe: Path, port: int) -> str | None:
    """HKLM 策略没配好时说清是哪一项；配好了回 None。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_KEY) as k:
            value, _ = winreg.QueryValueEx(k, exe.name)
    except OSError:
        return f"HKLM\\{POLICY_KEY} 下没有值 {exe.name}（CI 步骤负责写入，见 nightly.yml windows-install）"
    if f"--remote-debugging-port={port}" not in value:
        return f"HKLM 策略 {exe.name} = {value!r}，里面没有 --remote-debugging-port={port}"
    return None


def cdp_version(port: int, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as r:
            return json.loads(r.read())
    except OSError:
        return None


def _page_phase(port: int, timeout: float) -> str:
    """The browser endpoint can be live while the window still has no renderer.

    /json/list describes the pages. Retain only a closed phase name. Titles,
    URLs, and the debugger address may contain private startup data.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=timeout) as r:
            targets = json.loads(r.read())
    except (OSError, ValueError, http.client.HTTPException):
        return "unavailable"
    if not isinstance(targets, list):
        return "invalid"
    pages = [t for t in targets if isinstance(t, dict) and t.get("type") == "page"]
    if len(pages) != 1:
        return "multiple" if pages else "empty"
    page = pages[0]
    debugger = page.get("webSocketDebuggerUrl")
    if not isinstance(debugger, str) or not debugger.strip():
        return "not-debuggable"
    try:
        url = urllib.parse.urlsplit(str(page.get("url", "")))
        if url.scheme == "http" and url.hostname == "127.0.0.1" and url.port and url.path == "/":
            return "app"
        if url.scheme in ("http", "https") and url.hostname == "tauri.localhost":
            return {"/error.html": "rescue", "/splash.html": "splash"}.get(url.path, "other")
    except ValueError:
        return "invalid"
    return "other"


class DesktopApp:
    """一个被测实例。用例之间不共用：每条用例自己起、自己关，失败时 `stop()` 兜底强杀。"""

    def __init__(self, exe: Path, driver_url: str, port: int, home: Path):
        self.exe = exe
        self.driver_url = driver_url
        self.port = port
        #: 数据 / 配置目录跨「关掉再开」保持不变——第 9 / 12 项量的正是它们
        self.data_dir = home / "data"
        self.config_dir = home / "config"
        self.proc: subprocess.Popen | None = None
        #: 本实例的子进程（sidecar / WebView2），按**句柄**持有：PID 会被复用，陈旧 PID 绝不拿来杀
        self.tree: list[w.ProcHandle] = []
        self.driver: Driver | None = None
        self.attachments: list[dict] = []
        #: 反证用（conftest 的 TAVOTTO_DW_INJECT_JS）：每次界面就绪后注进页面
        self.inject_js: str | None = None
        #: 这条用例还没起过应用：第一次起来时先清掉 WebView2 里这个 origin 的本机存储（见 `launch`）
        self.fresh = True
        self.close_save_clicked = False
        self.close_save_snapshot: dict | None = None

    # ---------------------------------------------------------------- 环境

    def env(self) -> dict[str, str]:
        env = dict(os.environ)
        # 仓库 tests/conftest.py 为后端单测设的几条不该漏进被测产物：装好的桌面版要自己
        # 发现 workerd 与内置 runtime（nightly 冒烟的同一条约定：不设 TAVOTTO_WORKERD）
        for k in ("TAVOTTO_WORKERD", "TAVOTTO_WORKER_PYTHON", "TAVOTTO_USER_ENV_DISCOVERY"):
            env.pop(k, None)
        env.update(
            TAVOTTO_DATA_DIR=str(self.data_dir),
            TAVOTTO_CONFIG_DIR=str(self.config_dir),
            TAVOTTO_NO_TELEMETRY="1",
            TAVOTTO_NO_UPDATE_CHECK="1",
        )
        return env

    def foreign_shells(self) -> list[w.Window]:
        """别的 Tavotto 壳：单实例插件会把我们这次启动转交给它，然后我们的进程直接退出。"""
        mine = {self.proc.pid} if self.proc and self.proc.poll() is None else set()
        return [
            win
            for win in w.top_windows()
            if win.cls == SHELL_WINDOW_CLASS and win.title == "Tavotto" and win.pid not in mine
        ]

    # ---------------------------------------------------------------- 起

    def launch_to_window(
        self, *args: str, timeout: float = 120.0, allow_splash: bool = True
    ) -> Driver:
        """Attach to our new shell even if it has not reached the editor yet."""
        assert self.proc is None or self.proc.poll() is not None, "上一个实例还活着"
        others = self.foreign_shells()
        assert not others, f"已有别的 Tavotto 窗口在跑（单实例会吞掉这次启动）：{others}"
        assert cdp_version(self.port) is None, (
            f"127.0.0.1:{self.port} 在应用起来之前就已经有调试端点——附着上去的不会是这次起的窗口"
        )
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self._release_tree()
        env = self.env()
        self.started_ns = time.perf_counter_ns()
        self.proc = subprocess.Popen([str(self.exe), *args], env=env, cwd=str(self.data_dir))
        deadline = time.monotonic() + timeout

        # ① 壳的主窗口（按 pid 过滤：只认这次起的这个进程）
        while (window := self.window()) is None:
            if self.proc.poll() is not None:
                raise AssertionError(f"壳自己退了（退出码 {self.proc.returncode}），连窗口都没建")
            if time.monotonic() > deadline:
                raise TimeoutError("壳的主窗口一直没出现")
            time.sleep(0.25)

        self.window_seen_ns = time.perf_counter_ns()

        proc = self.proc
        return self._attach(window, deadline, lambda: proc.poll() is None, allow_splash)

    def _attach(
        self,
        window: w.Window,
        deadline: float,
        active: Callable[[], bool],
        allow_splash: bool = False,
    ) -> Driver:
        """Observe navigation before the one and only session creation attempt."""
        pid, hwnd = window.pid, window.hwnd
        trace = {"early": allow_splash, "status": "discovery", "phase": "unseen", "probes": 0}
        self.attachments.append(trace)

        def same_window() -> bool:
            return active() and any(
                win.hwnd == hwnd and win.cls == SHELL_WINDOW_CLASS and win.visible
                for win in w.top_windows({pid})
            )

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                trace["status"] = "timeout"
                raise TimeoutError(f"WebView2 没有可附着的页面（{trace}）")
            if not active():
                trace["status"] = "exited"
                raise AssertionError("附着前壳进程已退出")
            phase = _page_phase(self.port, min(2.0, remaining))
            trace["probes"] += 1
            if phase != trace["phase"]:
                print(f"WebView2 discovery: {phase} (probe {trace['probes']})")
                trace["phase"] = phase
            # Recheck ownership after the blocking read, including on restarts.
            if not same_window():
                trace["status"] = "window_lost"
                raise AssertionError("附着前原窗口已退出或替换")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                continue
            if phase in ("app", "rescue") or (allow_splash and phase == "splash"):
                # Do not replay a failed POST. In particular, a real renderer
                # crash must still fail the run, even if another page appears.
                trace["status"] = "attaching"
                self.driver = Driver(
                    self.driver_url, f"127.0.0.1:{self.port}", attach_timeout=remaining
                )
                if not same_window():
                    trace["status"] = "window_lost"
                    self._detach()
                    raise AssertionError("建立会话时原窗口已退出或替换")
                trace["status"] = "attached"
                return self.driver
            time.sleep(min(0.05, remaining))

    def launch(self, *args: str, expect: str = "project", timeout: float = 120.0) -> Driver:
        deadline = time.monotonic() + timeout
        self.launch_to_window(*args, timeout=timeout, allow_splash=False)
        self.ready(expect, timeout=max(5.0, deadline - time.monotonic()))
        # ④ 用例之间的隔离：壳把端口记在 Tauri 的 app_config_dir（#718，ADR 0108——这正是 #715 要的
        # 「origin 跨启动不变」），WebView2 的用户数据目录也是全机一份。于是本 job 里所有启动（前面装机
        # 冒烟的、上一条用例的）落在同一个 origin，UI 偏好（左栏收起、上次打开的排版……）跨用例带过来：
        # 2026-09-30 nightly 36588916009 里 9/12 条都卡在「左栏收起、找不到素材卡」。以前每次启动端口随机
        # = 新 origin = 空存储，隔离是白捡的。这里在**本条用例第一次**起来时清掉这个 origin 的本机存储
        # 再重载；同一条用例里的「关掉再开 / 强杀再开」不清——第 9 / 12 项量的正是它们跨启动留下来。
        # 不靠 WEBVIEW2_USER_DATA_FOLDER / 改 LOCALAPPDATA：Tauri 自己给 WebView2 传数据目录（取自系统
        # 已知文件夹），环境变量是否生效要另证，而这条做法不依赖它
        if self.fresh:
            self.fresh = False
            left = self.driver.js(
                "localStorage.clear(); sessionStorage.clear(); return localStorage.length"
            )
            assert left == 0, f"清不掉这个 origin 的本机存储（还剩 {left} 条）：用例之间没有隔离"
            # 重载时应用自己的 beforeunload（documentStore 的兜底冲刷）会把内存里带过来的状态写回去：
            # 在 pagehide 上再清一次——它晚于 beforeunload、且排在应用已挂的监听者之后。
            # reload 返回时旧页可能仍是 complete，沿用重开对照用例的标记，不能在旧页开始点脚本。
            self.driver.js(
                "addEventListener('pagehide', () => { localStorage.clear(); sessionStorage.clear() },"
                " { once: true }); window.__dwBeforeReload = 1; location.reload()"
            )
            self.ready(expect, timeout=max(5.0, deadline - time.monotonic()))
        # sidecar 等子进程：关掉 / 杀掉之后要逐个确认它们跟着没了
        self._capture_tree()
        return self.driver

    def check_rescue_restart(self, project: Path) -> None:
        """点救援页的重新启动。只接受原壳起的替代窗口，用同一个项目核对参数传递。"""
        from scripts.ci import proctree

        assert self.proc is not None and self.driver is not None
        retry = self.driver.find("#retry")
        # 在点击之前约束新起的整棵树，含原壳退出后才启动的进程。失败也不遗留替代实例。
        # 点击之前已有的 WebView2 子进程仍在 self.tree，最后两组都要验空。
        job = proctree.adopt(self.proc)
        assert job is not None, "无法跟踪重启后的进程，未触发重启"
        try:
            try:
                self.driver.click(retry)
            except (WebDriverError, OSError):
                # 原窗口可能在驱动回复前消失。以下仍要求原壳正常退出、同一项目在新壳打开。
                pass
            self._detach()
            assert self.proc.wait(timeout=30) == 0
            # Popen 保留原壳的进程句柄，父 PID 在这段时间不能被复用。
            deadline = time.monotonic() + 60
            while True:
                children = {
                    p.pid
                    for p in w.processes()
                    if p.ppid == self.proc.pid and p.name.casefold() == self.exe.name.casefold()
                }
                windows = [
                    win
                    for win in w.top_windows(children)
                    if win.visible and win.cls == SHELL_WINDOW_CLASS
                ]
                if len(windows) == 1:
                    break
                if time.monotonic() >= deadline or job.active_count() == 0:
                    raise AssertionError("点击重新启动后未出现替代窗口")
                time.sleep(0.25)
            window = windows[0]
            assert job.active_count()
            self._attach(window, deadline, lambda: job.active_count() > 0)
            self.ready()
            self.driver.wait_js(
                "return document.querySelector('[data-project-switcher]')?.innerText.trim() === arguments[0]",
                project.name,
                what="重新启动后回到原来的项目",
            )
            # 用例目录同名，单看切换器无法排除启动时误恢复了上次的项目。
            opened = self.driver.js_async("""
                const done = arguments[arguments.length - 1];
                const url = new URL('/api/project', location.origin);
                const pj = new URL(location.href).searchParams.get('pj');
                if (pj) url.searchParams.set('pj', pj);
                fetch(url, {cache:'no-store', mode:'same-origin', redirect:'error',
                  signal:AbortSignal.timeout(5000)})
                  .then(r => r.ok ? r.json() : null)
                  .then(info => done(info?.open ? info.figures_dir : null), () => done(null));
            """)
            assert opened and project.samefile(opened), "重启后项目目录不一致"
            self._detach()
            assert any(win.hwnd == window.hwnd for win in w.top_windows({window.pid}))
            w.post_close(window.hwnd)
            deadline = time.monotonic() + 30
            while job.active_count() != 0:
                if time.monotonic() >= deadline:
                    raise AssertionError("重启后的实例关窗后仍有残留")
                time.sleep(0.25)
            assert not self.leftovers()
        finally:
            job.close()

    def _capture_tree(self) -> None:
        root = w.open_process(self.proc.pid, self.exe.name)  # Popen 自己也持着句柄：PID 此刻可信
        assert root is not None, "壳刚起来就没了"
        try:
            known = {p.pid for p in self.tree}
            for child in w.descendants(root):
                if child.pid in known:
                    child.close()
                else:
                    self.tree.append(child)
        finally:
            root.close()

    def _release_tree(self) -> None:
        for p in self.tree:
            p.close()
        self.tree = []

    def ready(self, expect: str = "project", timeout: float = 60.0) -> None:
        """等界面落到 `expect`（project / home / any）；页面重新加载之后也调它。"""
        d = self.driver
        assert d is not None
        d.wait_js(PAGE_READY, timeout=timeout, what="界面在 sidecar 的 http 源上渲染出来")
        if expect == "project":
            d.wait_js(PROJECT_OPEN, timeout=timeout, what="项目编辑器（data-project-switcher）")
        elif expect == "home":
            d.wait_js(HOME_SHOWN, timeout=timeout, what="主页（data-home-variant）")
        if self.inject_js:
            d.js(self.inject_js)

    def window(self) -> w.Window | None:
        if self.proc is None:
            return None
        for win in w.top_windows({self.proc.pid}):
            if win.cls == SHELL_WINDOW_CLASS and win.visible:
                return win
        return None

    def hwnd(self) -> int:
        win = self.window()
        assert win is not None, "找不到壳的主窗口"
        return win.hwnd

    def origin(self) -> str:
        assert self.driver is not None
        return self.driver.js("return location.origin")

    # ---------------------------------------------------------------- 关 / 杀

    def _detach(self) -> None:
        if self.driver is not None:
            self.driver.close()
            self.driver = None

    def close_window(self, timeout: float = 60.0, *, save_if_prompted: bool = False) -> int:
        """发 WM_CLOSE，等壳退出。只有显式要求保存的用例才接手关窗询问。"""
        hwnd = self.hwnd()
        self.close_save_clicked = False
        self.close_save_snapshot = None
        if save_if_prompted:
            # 在 WebView 就绪后才按需启动的渲染进程也要检查清理。早先的句柄保留到退出。
            self._capture_tree()
        else:
            self._detach()
        w.post_close(hwnd)
        deadline = time.monotonic() + timeout
        if save_if_prompted:
            assert self.driver is not None
            # 落盘与新一轮重画之间仍可能有编辑。保持驱动连接，看到真实的保存按钮才点一次。
            while self.proc.poll() is None and time.monotonic() < deadline:
                try:
                    clicked = self.driver.js("""
                        const buttons = document.querySelectorAll('[data-close-guard="save"]');
                        if (buttons.length !== 1 || !buttons[0].checkVisibility() ||
                            buttons[0].disabled) return false;
                        const at = performance.now();
                        buttons[0].click();
                        return window.__dwColdOpen?.atSave?.(at) ?? true;
                    """)
                    self.close_save_clicked = clicked is True or isinstance(clicked, dict)
                    if isinstance(clicked, dict):
                        self.close_save_snapshot = clicked
                except (OSError, WebDriverError):
                    # 窗口正常退出也会让正在执行的 WebDriver 命令中断，仍须核对进程退出码。
                    break
                if self.close_save_clicked:
                    break
                time.sleep(0.2)
        try:
            code = self.proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise AssertionError(
                f"WM_CLOSE 之后 {timeout:.0f}s 壳还没退（关窗询问闸卡住？）"
            ) from None
        self._detach()
        return code

    def kill(self) -> None:
        """强杀壳（TerminateProcess）：没有关窗询问闸、没有 beforeunload、没有最后一次冲刷。"""
        assert self.proc is not None and self.proc.poll() is None, "要杀的实例已经不在了"
        self._detach()
        self.proc.kill()  # Popen 经它自己持有的进程句柄调 TerminateProcess
        self.proc.wait(timeout=30)

    def leftovers(self, timeout: float = 30.0) -> list[w.ProcHandle]:
        """壳没了之后，它起过的子进程（sidecar / WebView2）在 `timeout` 内还活着的。"""
        deadline = time.monotonic() + timeout
        while True:
            alive = [p for p in self.tree if p.alive()]
            if not alive or time.monotonic() > deadline:
                return alive
            time.sleep(0.5)

    def stop(self) -> None:
        """兜底收尾：只杀本实例起的进程树，别的一概不碰。"""
        self._detach()
        if self.proc is not None and self.proc.poll() is None:
            if not self.tree:
                self._capture_tree()
            self.proc.kill()
            self.proc.wait(timeout=30)
        for p in self.leftovers(timeout=15):
            p.terminate()
        self._release_tree()
        # 调试端点跟着 WebView2 一起没了，下一条用例才能确认它附着的是新窗口
        deadline = time.monotonic() + 20
        while cdp_version(self.port) is not None and time.monotonic() < deadline:
            time.sleep(0.25)
