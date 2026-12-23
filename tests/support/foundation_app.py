"""首开场景（FirstOpenBench）经**真实公共入口**跑的装置：`python -m tavotto` + 会话认证。

U01-S1（`tests/test_foundation_harness.py`）把这套装置写在用例里；U03 起多条场景共用，
收成一个模块。纪律一个字不变（05_TEST_STRATEGY §4）：

* **harness 不替产品选环境、不装包、不预设 cwd**：服务子进程的环境里
  `TAVOTTO_WORKER_PYTHON` / `MM_WORKER_PYTHON` **一律摘掉**（除非用例明确要测显式选择），
  用户配置目录是空的；产品自己发现、体检、记住；
* **凭据交接只有一份实现**：`scripts/smoke_app.adopt_session_credentials`；
* 默认拒绝（401）是每条场景都先验一次的前提，不是可选步骤。

用法：

    with running_app(project_dir, work_dir) as app:
        app.call("/api/panels")                # GET，带凭据
        app.call("/api/engine/preparation", {"id": ...})   # POST
        app.prepare(panel_id)                  # 起准备并等终局
"""

from __future__ import annotations

import contextlib
import functools
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from support import stalls

ROOT = Path(__file__).resolve().parent.parent.parent
TERMINAL = ("ready", "error", "cancelled", "static_source_available", "needs_input")

#: 承担 R / matplotlib 首次启动的那几步的等待上限，只用在真的超时过的位置：托管 Intel Mac 上超过 120 s，
#: Windows 上 R 会话就绪超过 30 s（#2758）。只防挂死，不是性能断言；进程报错退出仍立即失败。
COLD_START_TIMEOUT_S = 300
#: R 写回的预览 / 提交。Windows 重放共用一份只读 R 副本（ADR 0224 修订，#2790）后，CI 实测首次建副本 12–24 s、
#: 之后中位约 5 s；以前每次整份复制时慢盘上超过 120 s（#2775）。
R_WRITEBACK_TIMEOUT_S = 120


def smoke_module():
    spec = importlib.util.spec_from_file_location(
        "_foundation_smoke_app", ROOT / "scripts" / "smoke_app.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class HttpError(Exception):
    def __init__(self, status: int, body: dict):
        # 带上 error 正文：原子写失败的正文里有 WinError 和目标文件，偶发失败只靠一个 code 定位不了（#2464）
        code, detail = body.get("code"), body.get("error")
        super().__init__(
            f"HTTP {status}: {code or detail}" + (f" ({detail})" if code and detail else "")
        )
        self.status = status
        self.body = body


class RunningApp:
    def __init__(
        self,
        base: str,
        auth: dict,
        proc: subprocess.Popen,
        log_path: Path,
        work: Path,
        env: dict | None = None,
    ):
        self.env = dict(
            env or {}
        )  # 服务子进程 Popen 的**完整**环境：探针要复现 worker 启动环境时用它
        self.base = base
        self.auth = auth
        self.proc = proc
        self.log_path = log_path
        self.work = work
        self.stall_reported = False

    def page(self) -> "RunningApp":
        """同一个服务，但以「页面」身份访问（会话 cookie、不带凭据头）：发起修复与回答确认卡要用它。桌面夹具本来就是。"""
        secret = self.auth.get("X-Tavotto-Auth")
        if secret is None:
            return self

        def post(path: str, payload: dict):
            req = urllib.request.Request(
                self.base + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            return urllib.request.urlopen(req, timeout=30)

        with post("/api/session/relaunch", {"secret": secret}) as r:
            nonce = json.loads(r.read())["nonce"]
        with post("/api/session/bootstrap", {"nonce": nonce}) as r:
            cookie = r.headers["Set-Cookie"].split(";", 1)[0]
        return RunningApp(
            self.base, {"Cookie": cookie}, self.proc, self.log_path, self.work, self.env
        )

    # ---- HTTP ----
    def call(
        self,
        path: str,
        payload: dict | None = None,
        *,
        method: str | None = None,
        timeout: float = 60.0,
    ):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json", **self.auth} if data else dict(self.auth)
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        watch = stalls.Watch(path, timeout, self.proc.pid, self.work, self.log_path)
        try:
            with watch, urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except ValueError:
                body = {}
            raise HttpError(exc.code, body) from None
        except TimeoutError:
            # 每个实例只取证一次：轮询式的调用方可能连着超时。
            if not self.stall_reported:
                self.stall_reported = True
                watch.report()
            raise

    def adopt_project_environment(self) -> dict:
        """用户在渲染环境里点「使用」项目自己的 `.venv`（真实采用端点，体检通过才记）。

        ADR 0114 起首开不再静默采用项目 venv；依赖准备类用例的前提「目标环境就是用户的项目 venv」
        由这一步显式建立，而不是靠机器替用户挑。"""
        rel = ".venv/Scripts/python.exe" if sys.platform == "win32" else ".venv/bin/python"
        status, body = self.call(
            "/api/engine/environment", {"scope": "project", "python": rel}, method="PATCH"
        )
        assert status == 200 and body.get("ok"), body
        return body

    def prepare(self, panel_id: str, *, timeout: float = 300.0) -> dict:
        """POST 准备 → 轮询到终局，回 `{plan, result}`。"""
        status, prep = self.call("/api/engine/preparation", {"id": panel_id}, timeout=30)
        assert status == 202, prep
        plan_id = prep["plan"]["plan_id"]
        deadline = time.time() + timeout
        while True:
            _, state = self.call(f"/api/engine/preparation/{plan_id}", timeout=30)
            if state["result"]["status"] in TERMINAL:
                return state
            assert time.time() < deadline, state
            time.sleep(0.2)

    def render(self, panel_id: str, patches: list | None = None, *, timeout: float = 300.0) -> dict:
        _, body = self.call(
            "/api/engine/render", {"id": panel_id, "patches": patches or []}, timeout=timeout
        )
        return body

    def server_log(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


@functools.cache
def _r_user_library() -> str | None:
    """换 HOME 之前这台机器上的 R 用户包库：R 按 HOME 展开它，换掉之后本机装在那里的包就「缺了」。

    只在变量没设、装了 R、目录确实存在时给（CI 的包装在 site 库或已设变量，不受影响）。"""
    rscript = shutil.which("Rscript")
    if os.environ.get("R_LIBS_USER") or not rscript:
        return None
    probe = subprocess.run(
        [rscript, "--vanilla", "-e", 'cat(path.expand(Sys.getenv("R_LIBS_USER")))'],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    path = probe.stdout.strip()
    return path if probe.returncode == 0 and path and os.path.isdir(path) else None


@contextlib.contextmanager
def running_app(
    project: Path, work: Path, *, env_overrides: dict | None = None, ready_timeout: float = 120.0
):
    """起一个真实服务（会话认证默认开），交接凭据，退出时干净关掉。

    `env_overrides` 只给「明确要测显式选择」的用例用（例如 FO15 里点名一条坏的
    `TAVOTTO_WORKER_PYTHON`）；默认把两个渲染解释器变量都摘掉。
    """
    smoke = smoke_module()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir, config_dir, home = work / "data", work / "config", work / "home"
    for d in (data_dir, config_dir, home):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data_dir),
        "TAVOTTO_CONFIG_DIR": str(config_dir),
        "HOME": str(home),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        "TAVOTTO_NO_TELEMETRY": "1",
        "TAVOTTO_ALLOW_SHUTDOWN": "1",
    }
    for name in ("TAVOTTO_INSECURE_NO_AUTH", "TAVOTTO_WORKER_PYTHON", "MM_WORKER_PYTHON"):
        env.pop(name, None)
    r_libs = _r_user_library()
    if r_libs:
        env["R_LIBS_USER"] = r_libs
    env.update(env_overrides or {})
    log_path = work / "server.log"
    log = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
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
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        cwd=str(work),
    )
    app: RunningApp | None = None
    try:
        deadline = time.time() + ready_timeout
        while True:
            assert proc.poll() is None, f"服务在就绪前退出: {log_path.read_text('utf-8')[-2000:]}"
            try:
                urllib.request.urlopen(f"{base}/api/version", timeout=5).read()
                break
            except (urllib.error.URLError, OSError):
                assert time.time() < deadline, f"{ready_timeout} s 内 /api/version 仍不可访问"
                time.sleep(0.3)
        # 默认拒绝（ADR 0008）→ 凭据文件交接（唯一实现在 smoke_app）
        try:
            urllib.request.urlopen(f"{base}/api/panels", timeout=10).read()
        except urllib.error.HTTPError as denied:
            assert denied.code == 401, denied.code
        else:
            raise AssertionError("未认证的 /api/panels 没有被拒绝")
        assert smoke.adopt_session_credentials(data_dir, port), "本机会话凭据文件缺失"
        app = RunningApp(base, dict(smoke._AUTH), proc, log_path, work, env)
        yield app
        with contextlib.suppress(Exception):
            app.call("/api/shutdown", {}, timeout=30)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)
        log.close()


NONCE = "e2e-desktop-nonce-0123456789"


@contextlib.contextmanager
def sidecar_app(
    project: Path,
    work: Path,
    *,
    env_overrides: dict | None = None,
    executable: Path | None = None,
):
    """真的 `tavotto --desktop-sidecar`（Tauri 壳启动它的方式）：启动 nonce 走 stdin，窗口用它兑换会话 cookie。
    回退只授权给这条来源（桌面用户主动发起）——浏览器模式的 `fa.running_app` 在这里是反例。"""
    data_dir, config_dir, home = work / "data", work / "config", work / "home"
    for d in (data_dir, config_dir, home):
        d.mkdir(parents=True, exist_ok=True)
    handshake = work / "handshake.json"
    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data_dir),
        "TAVOTTO_CONFIG_DIR": str(config_dir),
        "HOME": str(home),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        "TAVOTTO_NO_TELEMETRY": "1",
        "TAVOTTO_DESKTOP_HANDSHAKE": str(handshake),
        **({"R_LIBS_USER": r_libs} if (r_libs := _r_user_library()) else {}),
        **(env_overrides or {}),
    }
    for name in ("TAVOTTO_INSECURE_NO_AUTH", "TAVOTTO_WORKER_PYTHON", "MM_WORKER_PYTHON"):
        env.pop(name, None)
    log_path = work / "server.log"
    log = log_path.open("w", encoding="utf-8")
    command = [str(executable)] if executable is not None else [sys.executable, "-m", "tavotto"]
    proc = subprocess.Popen(  # noqa: S603
        [*command, "--figures", str(project), "--desktop-sidecar"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=log,
        stderr=subprocess.STDOUT,
        cwd=str(work),
        text=True,
        encoding="utf-8",
    )
    try:
        proc.stdin.write(json.dumps({"nonce": NONCE}) + "\n")
        proc.stdin.flush()
        deadline = time.time() + 120
        port = None
        while time.time() < deadline:
            assert proc.poll() is None, log_path.read_text("utf-8")[-2000:]
            with contextlib.suppress(OSError, ValueError):
                shake = json.loads(handshake.read_text("utf-8"))
                if shake.get("ready"):
                    port = shake["port"]
                    break
            time.sleep(0.2)
        assert port, "sidecar 没有就绪"
        base = f"http://127.0.0.1:{port}"
        req = urllib.request.Request(
            base + "/api/session/bootstrap",
            data=json.dumps({"nonce": NONCE}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            cookie = resp.headers["Set-Cookie"].split(";", 1)[0]
        yield RunningApp(base, {"Cookie": cookie}, proc, log_path, work)
    finally:
        with contextlib.suppress(Exception):
            proc.stdin.close()  # EOF = 父进程没了 → sidecar 跟随关闭
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)
        log.close()


def independent_identity(python: str) -> dict:
    """独立探针：目标解释器自报 version / prefix / executable（不经产品代码）。"""
    out = subprocess.run(
        [
            python,
            "-c",
            "import sys, json, platform; print(json.dumps({'prefix': sys.prefix, 'executable': sys.executable, "
            "'version': platform.python_version(), 'base_prefix': sys.base_prefix}))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=True,
    )
    return json.loads(out.stdout.strip().splitlines()[-1])
