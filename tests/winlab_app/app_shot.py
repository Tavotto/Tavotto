"""Windows Lab `app-shot` 任务的场景驱动：起真实引擎 + 真实前端（浏览器模式），走到登记的界面、各截一张 PNG。

    python tests/winlab_app/app_shot.py --scenario data-page|data-ranking-dots|data-ai-menu|feedback-dialog|all \\
        --repo <检出根> --browser <msedge.exe | Chrome> --out <证据目录> --work <一次性工作目录>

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
from collections.abc import Callable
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
    )
}


# ----------------------------------------------------------------------------- 一个场景的完整流程
def run_scenario(scn: Scenario, repo: Path, browser: Path, out: Path, work: Path, D) -> dict:
    rep: dict = {"id": scn.id, "summary": scn.summary, "shots": [], "notes": [], "status": "failed"}
    reason = scn.requires(repo)
    if reason:
        rep.update(status="unavailable", reason=reason)
        return rep
    fixture = HERE / scn.fixture
    if not fixture.is_dir():
        rep.update(reason=f"夹具目录不在检出里：tests/winlab_app/{scn.fixture}")
        return rep
    work.mkdir(parents=True, exist_ok=True)
    project = work / "project"
    shutil.copytree(fixture, project)
    port = free_port()
    dead_port = DeadPort()
    dead = dead_port.port
    (work / "config").mkdir(exist_ok=True)
    (work / "config" / "config.json").write_text(
        json.dumps(engine_config(scn, dead)), encoding="utf-8"
    )
    engine = Engine(repo, project, work, engine_env(os.environ, work, port, dead, scn), port)
    shooter = None
    try:
        engine.wait_ready(ENGINE_BOOT_S)
        shooter = Shooter(scn, port, browser, work, out, D)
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
            shooter.close()
        engine.stop()
        rep["dead_port_connections"] = dead_port.connections()
        dead_port.close()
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
            if engine.log_path.is_file()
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
    ap.add_argument("--scenario", required=True, choices=[*SCENARIOS, "all"])
    ap.add_argument("--repo", type=Path, default=ROOT)
    ap.add_argument("--browser", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ns = ap.parse_args(argv)
    ns.out.mkdir(parents=True, exist_ok=True)
    D = load_desktop_driver()
    ids = list(SCENARIOS) if ns.scenario == "all" else [ns.scenario]
    reports = [
        run_scenario(SCENARIOS[i], ns.repo.resolve(), ns.browser, ns.out, ns.work / i, D)
        for i in ids
    ]
    print(json.dumps({"scenarios": reports}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
