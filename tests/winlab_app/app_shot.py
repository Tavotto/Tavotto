"""Windows Lab `app-shot` 任务的场景驱动：起真实引擎 + 真实前端（浏览器模式），走到登记的界面、各截一张 PNG。

    python tests/winlab_app/app_shot.py --scenario data-page|data-ranking-dots|data-ai-menu|feedback-dialog|ql-…|all|quick-layout \\
        --repo <检出根> --browser <msedge.exe | Chrome> --out <证据目录> --work <一次性工作目录> [--pro-package <组件 zip>]

`ql-*`（`quick-layout` = 四个依次全部；`all` 不含它们）走一键排版面板，要高级版组件：`--pro-package` 是测试通道的组件 zip（旁边放
`<zip>.release.json`、`pro-test-license.json`、`pro-test-release.pub`，与 pro-smoke 同一组文件），由产品自己的安装代码从回环假服务装进一次性数据目录；
本机预演可改用 `--pro-dir <组件源码目录>`（开发目录来源 + 现造的测试授权）。两个都没给 = `unavailable`，不算通过。

规则全文 `docs/rules/ci/windows-lab.md`「应用截图 app-shot」。由执行器（`scripts/winlab/agent.py` 的 `run_app_shot_task`）用 Lab 的 venv 解释器起；
Mac 上也能直接跑（`--browser` 给 Chrome / Edge 的路径），用来本地预演同一批场景。

这是**登记的闭集**，不是通用截图通道：场景只有下面 `SCENARIOS` 里这几个，每个场景用的数据文件都是本目录下手写的合成夹具
（`tests/winlab_app/<夹具名>/`，不含任何真实数据）；没有「任意 URL / 任意脚本 / 任意文件」的入口。

每个场景一个**全新的引擎**与**全新的配置 / 数据目录**（都在 `--work` 下、任务结束即删），所以场景之间互不影响：

* 遥测、更新检查、期刊同步、联系作者的硬开关全部关（`TAVOTTO_NO_TELEMETRY` / `TAVOTTO_NO_JOURNAL_SYNC` / `TAVOTTO_NO_CONTACT` / `auto_check: false`）；
* 「发送问题反馈」默认也硬关；只有 `feedback-dialog` 场景为了让窗口出现而摘掉它，且目的地只能是一个**没人监听的回环端口**（`TAVOTTO_DIAG_DEV_LOOPBACK`），
  这个场景从不点「发送」；
* 不连接任何 AI、不调用任何模型。`data-ai-menu` 场景为了让菜单出现，在**一次性配置**里登记一个假 Key 连接，地址是没人监听的回环端口、Key 是明显的假值；
  菜单只读本地配置，不发请求。

结论只由本驱动在页面里量到的事实决定：走不到的界面是 `failed`（写明停在哪一步），该提交根本没有这个功能是 `unavailable`（写明缺什么），
绝不把「没截到」说成「通过」。最后一行 stdout 是 JSON 报告。
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
#: 执行器目录：Lab 上是 `C:\TavottoLab\tools\winlab`（执行器经 `TAVOTTO_WINLAB_TOOLS` 告知）；Mac 上是仓库里的 `scripts/winlab`。
#: CDP 客户端的唯一出处是 `desktop_driver.py`，不另写一份
TOOLS = Path(os.environ.get("TAVOTTO_WINLAB_TOOLS") or ROOT / "scripts" / "winlab")

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

VIEWPORT = (1440, 900)
#: 一键排版场景走两遍：(缩放, 视口宽, 视口高, deviceScaleFactor)。150% 按 1920x1080 屏的 CSS 尺寸仿真
ZOOMS = (("100", 1440, 900, 1.0), ("150", 1280, 720, 1.5))
THEMES = ("light", "dark")
ENGINE_BOOT_S = 150
#: 一张推荐图要等多久：Lab 上第一次出图要冷启动 matplotlib 会话
DRAW_WAIT_S = 240
STEP_WAIT_S = 45
SETTLE_WAIT_S = 90
LOOPBACK = "127.0.0.1"
#: 引擎访问日志里出现这些就说明产品去问 AI 了（读懂数据 / 整理数据 / 改图助手）
AI_REQUEST_MARKERS = (
    "POST /api/ai/run",
    "POST /api/ai/fix",
    "POST /api/ai/convert",
    "POST /api/ai/data-figure/propose",
    "/api/ai/data-figure/understanding/",
    "POST /api/ai/data-prepare/start",
    "POST /api/ai/connections",
    "POST /api/ai/endpoints/models",
)


class StepFailed(Exception):
    """场景停在某一步：界面没按预期出现。报告里写明是哪一步。"""


class Unavailable(Exception):
    """被截的提交里没有这个场景要的功能（不是失败，也不是通过）。"""


# ----------------------------------------------------------------------------- 引擎
def free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((LOOPBACK, 0))
        return s.getsockname()[1]


class DeadPort:
    """一个**没人应答**的回环端口：只监听、从不读写。假 Key 连接的地址与诊断上传地址都指向它；
    场景结束时数一数有没有人连过来——「不连接任何 AI、不发送任何东西」靠这个量，不靠日志里的路由名。"""

    def __init__(self) -> None:
        import socket

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind((LOOPBACK, 0))
        self.sock.listen(32)
        self.sock.setblocking(False)
        self.port: int = self.sock.getsockname()[1]
        self._held: list = []

    def connections(self) -> int:
        """已经连进来的数量（握手由系统完成、排在监听队列里；接下来只数不读）。"""
        while True:
            try:
                conn, _addr = self.sock.accept()
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            self._held.append(conn)
        return len(self._held)

    def close(self) -> None:
        for c in self._held:
            with contextlib.suppress(OSError):
                c.close()
        with contextlib.suppress(OSError):
            self.sock.close()


def fake_connection(dead_port: int) -> dict:
    """AI 菜单场景用的假 Key 连接：地址是没人监听的回环端口、Key 是明显的假值、型号是占位名。菜单只读本地配置，不发请求。"""
    return {
        "id": "winlab-shot",
        "label": "示例 AI",
        "agent": "claude",
        "base_url": f"http://{LOOPBACK}:{dead_port}",
        "api_key": "sk-winlab-screenshot-NOT-A-REAL-KEY",
        "models": ["demo-model"],
        "default_model": "demo-model",
    }


@dataclass(frozen=True)
class Scenario:
    id: str
    summary: str
    fixture: str
    #: `ai.data_figure.feedback`：数据页「反馈绘图问题」入口，并摘掉「发送问题反馈」的硬关（目的地仍是死回环）
    feedback: bool = False
    #: 在一次性配置里登记假 Key 连接
    ai_connection: bool = False
    #: 该提交缺什么就返回原因（读检出里的源文件，不联网）；None = 可用
    requires: Callable[[Path], str | None] = lambda repo: None
    run: Callable[["Shooter"], list[str]] = lambda s: []
    #: 一键排版样例名（`quick-layout/figures.py` 的 `SETS`）：非空 = 要高级版组件、项目现场生成
    sample: str = ""


def engine_config(scn: Scenario, dead_port: int) -> dict:
    ai: dict = {"change_plan": {"enabled": False}, "data_figure": {"enabled": True}}
    if scn.feedback:
        ai["data_figure"]["feedback"] = True
    if scn.ai_connection:
        ai["providers"] = [fake_connection(dead_port)]
    return {"updates": {"auto_check": False}, "ai": ai}


def engine_env(base: dict, work: Path, port: int, dead_port: int, scn: Scenario) -> dict:
    home = work / "home"
    tmp = work / "tmp"
    for d in (
        home,
        tmp,
        work / "data",
        work / "config",
        home / "AppData" / "Roaming",
        home / "AppData" / "Local",
    ):
        d.mkdir(parents=True, exist_ok=True)
    env = dict(base)
    env.update(
        TAVOTTO_DATA_DIR=str(work / "data"),
        TAVOTTO_CONFIG_DIR=str(work / "config"),
        TAVOTTO_ALLOW_SHUTDOWN="1",
        # 本机回环、一次性端口：与 e2e 同一口径，不走会话认证（认证有自己的套件）
        TAVOTTO_INSECURE_NO_AUTH="1",
        TAVOTTO_NO_TELEMETRY="1",
        TAVOTTO_NO_JOURNAL_SYNC="1",
        TAVOTTO_NO_CONTACT="1",
        TAVOTTO_NO_DIAG_UPLOAD="1",
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / "AppData" / "Roaming"),
        LOCALAPPDATA=str(home / "AppData" / "Local"),
        TEMP=str(tmp),
        TMP=str(tmp),
        NO_PROXY=f"{LOOPBACK},localhost",
        PYTHONIOENCODING="utf-8",
    )
    if scn.feedback:
        # 摘掉硬关，目的地只能是下面这个没人监听的回环端口；窗口里从不点「发送」
        env.update(
            TAVOTTO_NO_DIAG_UPLOAD="0",
            TAVOTTO_DIAG_DEV_LOOPBACK="1",
            TAVOTTO_DIAG_ENDPOINT=f"https://{LOOPBACK}:{dead_port}",
        )
    return env


def http_ok(port: int, path: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with contextlib.suppress(OSError, ValueError):
        with opener.open(f"http://{LOOPBACK}:{port}{path}", timeout=5) as r:
            return r.status == 200
    return False


class Engine:
    def __init__(self, repo: Path, project: Path, work: Path, env: dict, port: int):
        self.port = port
        self.log_path = work / "engine.log"
        self._log = open(self.log_path, "wb")  # noqa: SIM115 — 随进程存活，stop() 里关
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tavotto",
                "--port",
                str(port),
                "--no-browser",
                "--figures",
                str(project),
            ],
            cwd=str(repo),
            env=dict(
                env,
                PYTHONPATH=os.pathsep.join([str(repo / "src"), env.get("PYTHONPATH", "")]).rstrip(
                    os.pathsep
                ),
            ),
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )

    def wait_ready(self, timeout: float) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise StepFailed(f"引擎在就绪前退出（exit={self.proc.returncode}）")
            if http_ok(self.port, "/api/version"):
                return
            time.sleep(0.5)
        raise StepFailed(f"引擎 {timeout:.0f}s 内没起来")

    def stop(self) -> None:
        if self.proc.poll() is None:
            with contextlib.suppress(OSError, ValueError):
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    urllib.request.Request(
                        f"http://{LOOPBACK}:{self.port}/api/shutdown", method="POST"
                    ),
                    timeout=5,
                )
            for _ in range(20):
                if self.proc.poll() is not None:
                    break
                time.sleep(0.5)
        if self.proc.poll() is None:
            self.proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=10)
        if self.proc.poll() is None:
            self.proc.kill()
        self._log.close()


# ----------------------------------------------------------------------------- 浏览器
class Shooter:
    """一个场景的现场：引擎地址 + 一个无头浏览器页面（CDP）。截图只写进 `--out`，文件名由场景与主题决定。"""

    def __init__(self, scn: Scenario, port: int, browser: Path, work: Path, out: Path, D):
        self.scn = scn
        self.port = port
        self.out = out
        self.D = D
        self.shots: list[str] = []
        self.notes: list[str] = []
        self.files: list[str] = []  # 要加进画布的文件（一键排版场景）
        #: 一键排版场景另记：每步用时（秒）、每次列出的候选、页面报错
        self.facts: dict = {}
        self.theme = "light"
        bport = free_port()
        args = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-extensions",
            "--no-proxy-server",
            "--lang=zh-CN",
            f"--remote-debugging-port={bport}",
            f"--user-data-dir={work / 'browser'}",
            f"--window-size={VIEWPORT[0]},{VIEWPORT[1]}",
            "about:blank",
        ]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.cdp = None
        try:
            self.cdp = D.connect_cdp(bport, 60)
            if self.cdp is None:
                raise StepFailed("浏览器的调试端口 60s 内没连上")
            target = self.cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            self.sid = self.cdp.call(
                "Target.attachToTarget", {"targetId": target, "flatten": True}
            )["sessionId"]
            self.call("Page.enable")
            self.call(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": VIEWPORT[0],
                    "height": VIEWPORT[1],
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            )
            # 界面语言由 --lang 与浏览器区域定；这个覆盖是锦上添花，个别浏览器不认就算了
            with contextlib.suppress(Exception):
                self.call("Emulation.setLocaleOverride", {"locale": "zh-CN"})
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.cdp is not None:
            with contextlib.suppress(Exception):
                self.cdp.ws.close()
        if self.proc.poll() is None:
            self.proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=10)
        if self.proc.poll() is None:
            self.proc.kill()

    # -- 基本动作
    def call(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        return self.cdp.call(method, params, session=self.sid, timeout=timeout)

    def js(self, expression: str):
        r = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in r:
            raise StepFailed(f"页面脚本出错：{r['exceptionDetails'].get('text')}")
        return (r.get("result") or {}).get("value")

    def goto(self, path: str = "/") -> None:
        self.call("Page.navigate", {"url": f"http://{LOOPBACK}:{self.port}{path}"})

    def wait(self, cond: str, what: str, timeout: float = STEP_WAIT_S) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with contextlib.suppress(StepFailed, TimeoutError):
                if self.js(f"Boolean({cond})"):
                    return
            time.sleep(0.4)
        raise StepFailed(f"等不到：{what}")

    def exists(self, selector: str) -> bool:
        return bool(self.js(f"!!document.querySelector({json.dumps(selector)})"))

    def click(self, selector: str, what: str) -> None:
        """真实的鼠标事件（先移过去再按下抬起）：Radix 的菜单触发器认 pointerdown，不认脚本的 `.click()`。"""
        self.wait(f"document.querySelector({json.dumps(selector)})", what)
        pos = self.js(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.scrollIntoView({{block: 'center'}});"
            " const r = e.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width}; })()"
        )
        if not pos or not pos.get("w"):
            raise StepFailed(f"点不到（没有可见的框）：{what}")
        x, y = pos["x"], pos["y"]
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.call(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
        self.call(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1},
        )

    def set_theme(self, theme: str) -> None:
        """浅 / 深：跟随系统（与 e2e 的外观切换同一口径：`data-theme` 不挂 = 跟随），用浏览器的 prefers-color-scheme 仿真。"""
        self.theme = theme
        self.call(
            "Emulation.setEmulatedMedia",
            {"features": [{"name": "prefers-color-scheme", "value": theme}]},
        )
        time.sleep(0.8)

    def viewport(self, width: int, height: int, scale: float) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
        )
        time.sleep(1.5)

    def key(self, key: str, code: int, modifiers: int = 0, text: str = "") -> None:
        """一次真实按键（只发给本场景的无头页面）。modifiers：2 = Ctrl、4 = Meta、8 = Shift。"""
        event = {"key": key, "windowsVirtualKeyCode": code, "modifiers": modifiers}
        if len(key) == 1:
            event["code"] = f"Key{key.upper()}"
        else:
            event["code"] = key
        down = dict(event, type="keyDown" if text else "rawKeyDown")
        if text:
            down["text"] = text
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", dict(event, type="keyUp"))

    def shot(self, name: str) -> None:
        """截当前页面到 `<out>/<场景>-<名>-<主题>.png`（名为空 = 场景主图）。文件名形状与 `winlab.py shot --name` 的约束一致。"""
        stem = f"{self.scn.id}-{name}" if name else self.scn.id
        fname = f"{stem}-{self.theme}.png"
        time.sleep(0.6)  # 动效与字体回退落稳
        data = self.call("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]
        (self.out / fname).write_bytes(base64.b64decode(data))
        self.shots.append(fname)

    def page_text(self) -> str:
        return str(self.js("document.body.innerText") or "")


# ----------------------------------------------------------------------------- 场景
def open_data_file(s: Shooter, filename: str) -> None:
    """首页 → 左栏「数据」→ 点这张表 → 等推荐图画出来（`data-candidate-image=ok`）。"""
    s.goto("/")
    s.click("[data-rail=data]", "左栏「数据」")
    s.wait(
        f"[...document.querySelectorAll('[data-studio-file]')].some(e => (e.title || '').startsWith({json.dumps(filename)}))",
        f"数据清单里的 {filename}",
    )
    s.js(
        f"(() => {{ const e = [...document.querySelectorAll('[data-studio-file]')].find(e => (e.title || '').startsWith({json.dumps(filename)}));"
        " e.scrollIntoView({block: 'center'}); })()"
    )
    s.click(f"[data-studio-file][title^={json.dumps(filename)}]", f"点开 {filename}")
    s.wait(
        "document.querySelector('[data-candidate-image=ok]')",
        "推荐图画出（data-candidate-image=ok）",
        DRAW_WAIT_S,
    )
    # 备选缩略图也画完再截（顶上那句「正在画…」随之消失）；等不到不算失败，只记一笔，截图里能看到
    try:
        s.wait(
            "!document.querySelector('[data-figure-thumb=pending]') && !document.querySelector('[data-candidate-image=wait]')",
            "备选缩略图全部画完",
            SETTLE_WAIT_S,
        )
    except StepFailed:
        s.notes.append("备选缩略图在等待上限内没画完，截图里仍有占位")


def both_themes(s: Shooter, shoot: Callable[[], None]) -> None:
    for theme in THEMES:
        s.set_theme(theme)
        shoot()
    s.set_theme("light")


def scn_data_page(s: Shooter) -> list[str]:
    open_data_file(s, "growth_signal.csv")
    both_themes(s, lambda: s.shot(""))
    return s.shots


def require_ranking_dots(repo: Path) -> str | None:
    recipe = repo / "src" / "tavotto" / "engine" / "ai_data_recipe.py"
    text = recipe.read_text(encoding="utf-8") if recipe.is_file() else ""
    if "ranking_dots" not in text:
        return (
            "这个提交里还没有横向排序点图（ai_data_recipe.py 里没有 ranking_dots）；功能合入后再截"
        )
    return None


def scn_ranking_dots(s: Shooter) -> list[str]:
    open_data_file(s, "species_scores.csv")
    title = str(s.js("document.querySelector('[data-candidate-title]')?.textContent || ''"))
    if "横向排序点图" not in title:
        raise StepFailed(f"推荐图的标题是「{title}」，不是横向排序点图")
    s.wait("document.querySelector('[data-data-role=\"group-keep\"]')", "右栏「显示」一行")
    both_themes(s, lambda: s.shot(""))
    # 再展开「显示」的多选列表：97 个名字、缺省选中数值最高的 20 个
    s.click('[data-data-role="group-keep"] [data-multi-select-trigger]', "右栏「显示」的多选触发器")
    s.wait("document.querySelector('[data-multi-option]')", "「显示」列表展开")
    both_themes(s, lambda: s.shot("display"))
    return s.shots


def scn_ai_menu(s: Shooter) -> list[str]:
    """不打开任何数据文件：打开表就会让产品在后台发起「读懂数据」（对假连接的请求）；只开抽屉、开菜单，本场景一个 AI 请求都不发。"""
    s.goto("/")
    s.click("[data-rail=data]", "左栏「数据」")
    s.wait("document.querySelector('[data-studio-file]')", "数据清单")
    s.click("[data-data-ai-choice]", "左下角的 AI 图标")
    s.wait("document.querySelector('[data-data-ai-menu]')", "AI 菜单展开")
    both_themes(s, lambda: s.shot(""))
    return s.shots


def scn_feedback_dialog(s: Shooter) -> list[str]:
    open_data_file(s, "growth_signal.csv")
    s.click("[data-studio-feedback]", "数据页的「反馈绘图问题」")
    s.wait(
        "document.querySelector('[data-diag-send-extra=\"data_files\"]')",
        "发送窗口里的「数据文件」一项",
        90,
    )
    # 把「额外内容」滚进视野；不勾选、不点发送
    s.js("document.querySelector('[data-diag-send-extras]')?.scrollIntoView({block: 'center'})")
    both_themes(s, lambda: s.shot(""))
    return s.shots


# ----------------------------------------------------------------------------- 一键排版面板
PANEL = '[data-dialog="quick-layout"]'
PANEL_JS = f"document.querySelector({json.dumps(PANEL)})"
OBJECT = "[data-canvas-stage] [data-object-id]"
COUNT_JS = f"document.querySelectorAll({json.dumps(OBJECT)}).length"
#: 画布上的图都画完了（没有在备图、没有待换的位图）
SETTLED_JS = (
    "!document.body.innerText.includes('正在准备图') && !document.querySelector('[data-engine-bitmap=\\'pending\\']')"
    " && !document.querySelector('[data-view-tweening]')"
)
#: 候选全部出齐：应用按钮可点、没有骨架、没有在算
READY_JS = (
    f"{PANEL_JS} && {PANEL_JS}.querySelector('[data-layout-apply]:not([disabled])')"
    f" && !{PANEL_JS}.querySelector('[data-layout-candidates][aria-busy], [data-layout-candidate][aria-busy], [data-layout-skeleton]')"
)
LISTED_JS = "performance.getEntriesByType('resource').filter(e => new URL(e.name).pathname === '/api/pro/quick-layout/grid').length"
#: 面板里出现滚动条的元素（记下来给人看，不判红：窄视口下候选区本来就可以滚）
SCROLLERS_JS = (
    f"[...({PANEL_JS}?.querySelectorAll('*') || [])].filter(e => {{ const s = getComputedStyle(e);"
    " return (/auto|scroll/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 1)"
    " || (/auto|scroll/.test(s.overflowX) && e.scrollWidth > e.clientWidth + 1); })"
    ".map(e => (e.getAttribute('data-layout-candidates') !== null ? 'candidates' : e.tagName.toLowerCase())"
    " + ' ' + e.clientWidth + 'x' + e.clientHeight + '<' + e.scrollWidth + 'x' + e.scrollHeight)"
)
#: 画布对象相对纸面的位置与纸面长宽比：视图缩放变了也能比「撤销是不是还原」
BOXES_JS = (
    "(() => { const p = document.querySelector('[data-page-sheet]').getBoundingClientRect();"
    f" return [p.width / p.height, ...[...document.querySelectorAll({json.dumps(OBJECT)})].flatMap(e => {{"
    " const r = e.getBoundingClientRect(); return [(r.x - p.x) / p.width, (r.y - p.y) / p.height, r.width / p.width, r.height / p.height]; })]; })()"
)
ERRORS_HOOK = (
    "window.__winlabErrors = [];"
    "addEventListener('error', e => window.__winlabErrors.push(String(e.message)));"
    "addEventListener('unhandledrejection', e => window.__winlabErrors.push('unhandled: ' + String(e.reason)));"
    # 一键排版接口回了「不成」的记下来：面板会直接关掉或换成空态，停下时要说得出为什么
    "window.__winlabRefused = [];"
    "const __fetch = window.fetch; window.fetch = async (...a) => { const r = await __fetch(...a);"
    " const u = String(a[0]?.url || a[0]); if (u.includes('/quick-layout/')) {"
    # 读完副本再把回包交给界面：界面一关面板会中止请求，副本就读不到了
    " const j = await r.clone().json().catch(() => null);"
    " if (!r.ok || j?.ok === false || j?.reason) window.__winlabRefused.push(r.status + ' ' + JSON.stringify(j).slice(0, 200)); }"
    " return r; };"
)


def same_boxes(a: list[float], b: list[float], tolerance: float = 0.01) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


@contextlib.contextmanager
def timed(s: Shooter, step: str) -> Iterator[None]:
    t0 = time.monotonic()
    yield
    s.facts.setdefault("timings", {})[step] = round(time.monotonic() - t0, 2)


def boxes(s: Shooter) -> list[float]:
    s.key("Escape", 27)
    s.wait(SETTLED_JS, "画布上的图画完", SETTLE_WAIT_S)
    time.sleep(1.5)
    return s.js(BOXES_JS)


def add_card(s: Shooter, name: str) -> None:
    """素材库里聚焦这张卡、Shift+Enter 添加到画布（与 e2e 的 `addSecondFigure` 同一个动作）。"""
    before = s.js(COUNT_JS)
    if not s.js(
        "document.querySelector('[data-rail=assets]')?.getAttribute('aria-expanded') === 'true'"
    ):
        s.click("[data-rail=assets]", "左栏「素材」")
    card = f"document.querySelector({json.dumps(f'[data-card={json.dumps(name, ensure_ascii=False)}]')})"
    s.wait(card, f"素材卡 {name}", DRAW_WAIT_S)
    time.sleep(1)
    s.js(f"{card}.focus()")
    s.key("Enter", 13, modifiers=8, text="\r")
    s.wait(f"{COUNT_JS} > {before}", f"{name} 加进画布", DRAW_WAIT_S)
    s.wait(SETTLED_JS, f"{name} 画完", DRAW_WAIT_S)


def rotate_only_figure(s: Shooter) -> None:
    """画布上只有一张图时就转 90°（之后会被别的图盖住、点不到）。"""
    s.click(OBJECT, "画布上的图")
    s.wait("document.querySelector('[data-panel-more]')", "属性栏「更多」")
    if not s.js(
        "document.querySelector('[data-panel-more]').getAttribute('aria-expanded') === 'true'"
    ):
        s.click("[data-panel-more]", "属性栏「更多」")
    field = '[data-inspector-panel] input[aria-label="旋转"]:not([disabled])'
    s.click(field, "「旋转」输入框")
    s.js(f"document.querySelector({json.dumps(field)}).select()")
    s.call("Input.insertText", {"text": "90"})
    s.key("Enter", 13, text="\r")
    s.wait(SETTLED_JS, "旋转后画完", SETTLE_WAIT_S)
    s.key("Escape", 27)


def candidates(s: Shooter) -> list[dict]:
    return s.js(
        f"[...{PANEL_JS}.querySelectorAll('[data-layout-candidate]')]"
        ".map(e => ({id: e.getAttribute('data-layout-candidate'), text: (e.parentElement.innerText || '').replace(/\\s+/g, ' ').trim()}))"
    )


def wait_listed(s: Shooter, what: str) -> None:
    """等候选出齐。单个候选排不成是正常的（不列出）；面板整个关掉且接口回过「不成」，就带着回话停下，不干等到上限。"""
    refused = "(window.__winlabRefused || [])"
    try:
        s.wait(f"({READY_JS}) || (!{PANEL_JS} && {refused}.length)", what, DRAW_WAIT_S)
        if s.js(f"Boolean({READY_JS})"):
            return
    except StepFailed:
        if not s.js(f"{refused}.length"):
            raise
    raise StepFailed(f"{what}：一键排版接口回了 {s.js(refused)[-1]}")


def panel_round(s: Shooter, zoom: str) -> None:
    """打开面板 → 出候选 → 选另一个 → 改一项勾选重算 → 应用 → 撤销。每步记用时，撤销后对位置。"""
    before = boxes(s)
    s.shot(f"{zoom}-canvas")
    with timed(s, f"{zoom}/first_candidates"):
        s.click("[data-quick-layout-run]", "工具条「一键排版」")
        wait_listed(s, "面板出齐候选")
    listed = candidates(s)
    s.facts.setdefault("candidates", {})[f"{zoom}/first"] = listed
    s.shot(f"{zoom}-panel")
    scrollers = s.js(SCROLLERS_JS)
    if scrollers:
        s.notes.append(f"{zoom}%：面板里有滚动条 {scrollers}")
    if len(listed) > 1:
        other = f"{PANEL} [data-layout-candidate={json.dumps(listed[1]['id'])}]"
        with timed(s, f"{zoom}/pick"):
            s.click(other, "第二个候选")
            s.wait(READY_JS, "选中第二个候选", DRAW_WAIT_S)
    else:
        s.notes.append(f"{zoom}%：只列出 {len(listed)} 个候选，没有另选")
    check = f"{PANEL} [data-layout-check]:not([disabled])"
    if not s.exists(check):
        raise StepFailed("面板里没有可改的勾选项")
    was, name = s.js(
        f"[{LISTED_JS}, document.querySelector({json.dumps(check)}).getAttribute('data-layout-check')]"
    )
    with timed(s, f"{zoom}/recompute"):
        s.js(f"document.querySelector({json.dumps(check)}).click()")
        s.wait(f"{LISTED_JS} > {was}", f"改「{name}」后重新列候选", DRAW_WAIT_S)
        s.wait(READY_JS, "重算后出齐候选", DRAW_WAIT_S)
    s.facts["candidates"][f"{zoom}/after:{name}"] = candidates(s)
    s.shot(f"{zoom}-recheck")
    with timed(s, f"{zoom}/apply"):
        s.click(f"{PANEL} [data-layout-apply]", "「应用」")
        s.wait(f"!{PANEL_JS}", "面板关闭", DRAW_WAIT_S)
        s.wait(SETTLED_JS, "应用后画完", DRAW_WAIT_S)
    applied = boxes(s)
    if same_boxes(before, applied, 0.002):
        raise StepFailed("应用之后画布上的图没有变化")
    s.shot(f"{zoom}-applied")
    with timed(s, f"{zoom}/undo"):
        s.key("z", 90, modifiers=4 if sys.platform == "darwin" else 2)
        s.wait(SETTLED_JS, "撤销后画完", SETTLE_WAIT_S)
    if not same_boxes(before, boxes(s)):
        raise StepFailed("撤销一次没有还原到应用之前的位置")
    s.shot(f"{zoom}-undone")


def scn_quick_layout(s: Shooter) -> list[str]:
    s.set_theme("light")  # 只截浅色；不设就跟随这台机器的系统外观
    s.call("Page.addScriptToEvaluateOnNewDocument", {"source": ERRORS_HOOK})
    s.goto("/")
    s.wait("document.querySelector('[data-rail=assets]')", "首页")
    ready = s.js(
        "Promise.all(['/api/license/status', '/api/pro/quick-layout/grid/available'].map(u => fetch(u).then(r => r.json())))"
    )
    licence, grid = ready
    if "quick-layout" not in (licence.get("features") or []):
        raise Unavailable(
            f"测试授权没有被认（{json.dumps(licence, ensure_ascii=False)[:300]}），面板打不开"
        )
    if grid.get("available") is not True:
        raise Unavailable("装上的组件不支持格子版面板（grid/available = false）")
    with timed(s, "add_figures"):
        for i, name in enumerate(s.files):
            add_card(s, name)
            if i == 0 and s.scn.sample == "rotated":
                rotate_only_figure(s)
    for zoom, width, height, scale in ZOOMS:
        s.viewport(width, height, scale)
        panel_round(s, zoom)
    errors = s.js("window.__winlabErrors") or []
    s.facts["page_errors"] = errors
    if errors:
        raise StepFailed(f"页面报错 {len(errors)} 条：{errors[0][:200]}")
    return s.shots


def generate_sample(sample: str, project: Path) -> list[str]:
    """现场生成样例项目，返回要按顺序加进画布的文件名。"""
    # 脚本用产品跑用户脚本的那个解释器出图（本机预演时它与跑驱动的解释器可以不是同一个）
    python = os.environ.get("TAVOTTO_WORKER_PYTHON") or sys.executable
    r = subprocess.run(
        [python, str(HERE / "quick-layout" / "figures.py"), sample, str(project)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if r.returncode != 0:
        raise StepFailed(f"样例图没生成出来：{r.stderr.strip()[-300:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


# ----------------------------------------------------------------------------- 高级版组件
@dataclass(frozen=True)
class Component:
    """组件从哪来：`package` = 测试通道的组件 zip（执行器用）；`source` = 本机预演的组件源码目录。"""

    package: Path | None = None
    source: Path | None = None


def self_signed_licence(data: Path) -> str:
    """本机预演用：现造一对密钥签一份只含 quick-layout 的测试授权，返回签发公钥（只在回环开发端点下被认）。"""
    from nacl.signing import SigningKey  # noqa: PLC0415 — 只有 --pro-dir 用

    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    device, issuer = SigningKey.generate(), SigningKey.generate()
    now = int(time.time())
    payload = json.dumps(
        {
            "v": 1,
            "features": ["quick-layout"],
            "exp": now + 86400,
            "iat": now,
            "refresh_after": now + 86000,
            "offline_until": now + 86400,
            "lid": "local-preview",
            "device": hashlib.sha256(bytes(device.verify_key)).hexdigest(),
        }
    ).encode()
    (data / "license").mkdir(parents=True, exist_ok=True)
    (data / "license" / "device.key").write_bytes(bytes(device))
    token = {
        "kid": "test-local",
        "payload": b64(payload),
        "sig": b64(issuer.sign(payload).signature),
    }
    (data / "license" / "token.json").write_text(
        json.dumps({"v": 1, "state": "ok", "token": token}), encoding="utf-8"
    )
    return b64(bytes(issuer.verify_key))


def install_component(
    component: Component, repo: Path, work: Path, env: dict
) -> tuple[dict, object]:
    """把授权与组件放进这个场景的一次性数据目录；返回 (引擎要加的环境变量, 要在场景结束时关掉的假服务)。"""
    data = work / "data"
    if component.source is not None:
        public = self_signed_licence(data)
        return {
            "TAVOTTO_PRO_DIR": str(component.source),
            "TAVOTTO_LICENSE_ENDPOINT": "http://127.0.0.1:9",
            "TAVOTTO_DIAG_DEV_LOOPBACK": "1",  # 回环端点只在开发模式下认
            "TAVOTTO_LICENSE_TEST_PUBKEY": public,
        }, None
    sys.path.insert(0, str(repo / "scripts" / "winlab"))
    import pro_smoke  # noqa: PLC0415 — 与 pro-smoke 同一条装法

    licence = json.loads(
        (component.package.parent / pro_smoke.LICENSE_FILE).read_text(encoding="utf-8")
    )
    pro_smoke.stage_test_license(data, licence)
    server, dev_env = pro_smoke.serve_test_release(component.package)
    install = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json; from tavotto.engine import proinstall; print(json.dumps(proinstall.check_for_update()))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        env=dict(env, **dev_env, PYTHONPATH=str(repo / "src")),
    )
    if '"installed"' not in install.stdout:
        server.shutdown()
        raise StepFailed(f"组件装不上：{(install.stdout + install.stderr).strip()[-300:]}")
    return dev_env, server


SCENARIOS: dict[str, Scenario] = {
    sc.id: sc
    for sc in (
        Scenario(
            "data-page", "数据页打开一张普通合成表，推荐图已画出", "data-page", run=scn_data_page
        ),
        Scenario(
            "data-ranking-dots",
            "97 个名字 × 1 列数值：横向排序点图 + 右栏「显示」控件",
            "ranking-dots",
            requires=require_ranking_dots,
            run=scn_ranking_dots,
        ),
        Scenario(
            "data-ai-menu",
            "数据页左下角 AI 图标菜单展开（一次性配置里登记假 Key 连接）",
            "data-page",
            ai_connection=True,
            run=scn_ai_menu,
        ),
        Scenario(
            "feedback-dialog",
            "数据页「反馈绘图问题」打开发送窗口，「额外内容」里有「数据文件」（不点发送）",
            "data-page",
            feedback=True,
            run=scn_feedback_dialog,
        ),
        *(
            Scenario(
                f"ql-{sample}",
                f"一键排版面板：{what}（100% 与 150%，打开 → 候选 → 另选 → 改勾选 → 应用 → 撤销）",
                "quick-layout",
                run=scn_quick_layout,
                sample=sample,
            )
            for sample, what in (
                ("photo", "脚本图 + 一张照片"),
                ("colorbar", "两格共用色条的组图 + 两张单图"),
                ("rotated", "其中一张旋转 90°"),
                ("similar", "几张同类的折线与柱状图"),
            )
        ),
    )
}
#: `all` 不含要组件的场景；`quick-layout` 是它们
GROUPS = {
    "all": [i for i, sc in SCENARIOS.items() if not sc.sample],
    "quick-layout": [i for i, sc in SCENARIOS.items() if sc.sample],
}


# ----------------------------------------------------------------------------- 一个场景的完整流程
def run_scenario(
    scn: Scenario,
    repo: Path,
    browser: Path,
    out: Path,
    work: Path,
    D,
    component: Component | None = None,
) -> dict:
    rep: dict = {"id": scn.id, "summary": scn.summary, "shots": [], "notes": [], "status": "failed"}
    reason = scn.requires(repo)
    if reason:
        rep.update(status="unavailable", reason=reason)
        return rep
    if scn.sample and (component is None or not (component.package or component.source)):
        rep.update(
            status="unavailable", reason="没有高级版组件：没给 --package（本机预演用 --pro-dir）"
        )
        return rep
    fixture = HERE / scn.fixture
    if not fixture.is_dir():
        rep.update(reason=f"夹具目录不在检出里：tests/winlab_app/{scn.fixture}")
        return rep
    if scn.sample:
        # 组件、数据目录与项目都放在带中文与空格的路径下
        work = work / "一键排版 目录"
    work.mkdir(parents=True, exist_ok=True)
    project = work / ("中文 项目" if scn.sample else "project")
    if not scn.sample:
        shutil.copytree(fixture, project)
    port = free_port()
    dead_port = DeadPort()
    dead = dead_port.port
    (work / "config").mkdir(exist_ok=True)
    (work / "config" / "config.json").write_text(
        json.dumps(engine_config(scn, dead)), encoding="utf-8"
    )
    env = engine_env(os.environ, work, port, dead, scn)
    engine = shooter = server = None
    try:
        files: list[str] = []
        if scn.sample:
            files = generate_sample(scn.sample, project)
            extra, server = install_component(component, repo, work, env)
            env.update(extra)
        engine = Engine(repo, project, work, env, port)
        engine.wait_ready(ENGINE_BOOT_S)
        shooter = Shooter(scn, port, browser, work, out, D)
        shooter.files = files
        scn.run(shooter)
        rep.update(status="captured")
    except Unavailable as e:
        rep.update(status="unavailable", reason=str(e))
    except StepFailed as e:
        rep.update(status="failed", reason=str(e))
    except Exception as e:  # noqa: BLE001 — 任何意外都是这个场景失败，不拖垮后面的场景
        rep.update(status="failed", reason=f"{type(e).__name__}: {e}")
    finally:
        if shooter is not None:
            if rep["status"] == "failed":
                # 停在哪一步，留一张当时的样子
                with contextlib.suppress(Exception):
                    shooter.shot("failed")
            with contextlib.suppress(Exception):
                rep["page_text_head"] = shooter.page_text()[:600]
            rep["shots"] = [
                {
                    "name": n,
                    "sha256": hashlib.sha256((out / n).read_bytes()).hexdigest(),
                    "bytes": (out / n).stat().st_size,
                }
                for n in shooter.shots
            ]
            rep["notes"] = shooter.notes
            rep.update(shooter.facts)
            shooter.close()
        if engine is not None:
            engine.stop()
        if server is not None:
            server.shutdown()
        rep["dead_port_connections"] = dead_port.connections()
        dead_port.close()
        if engine is not None:
            with contextlib.suppress(OSError):
                shutil.copyfile(engine.log_path, out / f"{scn.id}-engine.log")
    if rep["status"] == "captured" and rep["dead_port_connections"]:
        # 假连接 / 诊断上传的目的地一直没人应答：只要有人连过来，场景就走歪了（产品去问 AI 或发送了什么），不算截到
        rep.update(
            status="failed",
            reason=f"场景里有 {rep['dead_port_connections']} 个连接打到了不该有人连的回环端口（AI / 诊断上传）",
        )
    if rep["status"] == "captured" and scn.ai_connection:
        # 自检：有假连接的场景里，引擎日志不许出现任何会去问模型的请求（读懂数据 / 整理 / 助手）
        log = (
            engine.log_path.read_text(encoding="utf-8", errors="replace")
            if engine is not None and engine.log_path.is_file()
            else ""
        )
        hit = [m for m in AI_REQUEST_MARKERS if m in log]
        if hit:
            rep.update(
                status="failed",
                reason=f"场景里引擎收到了会去问 AI 的请求：{hit}（假连接场景必须一个都没有）",
            )
    if rep["status"] == "captured" and not rep["shots"]:
        rep.update(status="failed", reason="场景走完但没有截到图")
    return rep


def load_desktop_driver():
    """CDP 客户端：同一目录部署的 `desktop_driver.py`（它再导入同目录的 `agent` 与 `agent_verify`）。"""
    sys.path[:0] = [str(TOOLS), str(ROOT / "scripts" / "ci")]
    import desktop_driver as D  # noqa: PLC0415

    return D


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", required=True, choices=[*SCENARIOS, *GROUPS])
    ap.add_argument("--pro-package", type=Path, help="测试通道的高级版组件 zip（ql-* 场景要）")
    ap.add_argument("--pro-dir", type=Path, help="本机预演：组件源码目录（执行器不传）")
    ap.add_argument("--repo", type=Path, default=ROOT)
    ap.add_argument("--browser", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ns = ap.parse_args(argv)
    ns.out.mkdir(parents=True, exist_ok=True)
    D = load_desktop_driver()
    ids = GROUPS.get(ns.scenario, [ns.scenario])
    component = Component(
        package=ns.pro_package and ns.pro_package.resolve(),
        source=ns.pro_dir and ns.pro_dir.resolve(),
    )
    reports = [
        run_scenario(SCENARIOS[i], ns.repo.resolve(), ns.browser, ns.out, ns.work / i, D, component)
        for i in ids
    ]
    print(json.dumps({"scenarios": reports}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
