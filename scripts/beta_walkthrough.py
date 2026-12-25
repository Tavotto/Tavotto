#!/usr/bin/env python3
"""交付前走查：对**打好的包**（或源码树）走一遍维护者最近反复撞到的用户路径，每步一个机器能核的结论 + 浅 / 深两张截图。

    python scripts/beta_walkthrough.py "/Applications/Tavotto beta.app" --out /tmp/walk
    python scripts/beta_walkthrough.py --source --python .venv/bin/python --out /tmp/walk      # 开发时：跑源码树
    python scripts/beta_walkthrough.py <包> --license-code <授权码>                            # 带上 Pro 才有的那一步

页面（口径、六步的通过条件、怎么读报告）：`docs/ci/beta-walkthrough.md`。样例包：`tests/fixtures/ugly_real/`。

做法：
  * **完全隔离**：一个全新的临时目录里放 HOME / TAVOTTO_CONFIG_DIR / TAVOTTO_DATA_DIR（Windows 另有 APPDATA / LOCALAPPDATA），
    遥测、期刊同步、诊断上传、联系作者的硬开关全开。不读、不写真实用户的任何目录；不调用任何真实 AI（订阅那一步用一个假的 `codex` / `claude` 命令行，
    它只记录自己被怎么调用）；
  * 后端：给 `.app` 就起包里的 sidecar（与 `web/e2e` 的 `TAVOTTO_EXE` 同一条命令行），`--source` 就起 `python -m tavotto`；
  * 界面：Playwright（用 `web/node_modules`，不加依赖）真点真看，驱动在 `scripts/beta_walkthrough_ui.mjs`；本脚本只管隔离、造样例、起停后端、写报告；
  * **结论只有三种且互不冒充**：通过 / 未通过 / 未执行（缺授权码、缺组件、界面还没有这个功能、驱动没跑起来……都写原因）。最后一行数一数三种各几步；
    退出码非零，除非**全部**通过。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_app as SA  # noqa: E402  # 本机会话凭据只有它那一份实现

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "tests" / "fixtures" / "ugly_real"
DRIVER = Path(__file__).resolve().with_name("beta_walkthrough_ui.mjs")
LOOPBACK = "127.0.0.1"

PASS, FAIL, SKIP = "通过", "未通过", "未执行"

#: 步骤清单的唯一出处（id → 标题）；驱动里同名的函数实现它。顺序即报告顺序。
STEPS: tuple[tuple[str, str], ...] = (
    ("quick-layout", "W1 四张柱状图一键排版"),
    ("merge-data", "W2 多选数据文件、合并成一张图"),
    ("missing-package", "W3 缺包脚本：不开检查器就能到修复入口"),
    ("repair-package", "W3b 缺包完整修复：确认包名 → 安装 → 重跑出图（要联网）"),
    ("palette-bars", "W4 柱状图改配色，颜色真的变了"),
    ("ai-disconnect", "W5 设置里断开 AI 订阅（假命令行）"),
    ("many-files", "W6 打开 64 个文件的文件夹，清单滚到底"),
    (
        "render-failure",
        "W7 画布上已有的图渲染失败：原因完整可见、修复入口不在检查器里、一点就修（要联网）",
    ),
)
STEP_IDS = tuple(s for s, _ in STEPS)

#: 硬开关：与 `web/e2e/fixtures.ts`、`tests/winlab_app/app_shot.py` 同一口径
HARD_OFF = {
    "TAVOTTO_NO_TELEMETRY": "1",
    "TAVOTTO_NO_JOURNAL_SYNC": "1",
    "TAVOTTO_NO_DIAG_UPLOAD": "1",
    "TAVOTTO_NO_CONTACT": "1",
}


@dataclass
class StepResult:
    id: str
    title: str
    status: str = SKIP
    detail: str = "没有执行（驱动没有给出这一步的结论）"
    shots: list[str] = field(default_factory=list)
    seconds: float = 0.0


def _load_generate():
    spec = importlib.util.spec_from_file_location("ugly_real_generate", KIT / "generate.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((LOOPBACK, 0))
        return s.getsockname()[1]


# ----------------------------------------------------------------------------- 找后端
def resolve_backend(
    app: str | None, source: bool, python: str, source_root: str | Path | None = None
) -> tuple[list[str], dict[str, str], str]:
    """返回 (命令行前半段, 额外环境, 说明)。给包就起包里的 sidecar；`--source` 起 `python -m tavotto`。"""
    if source or not app:
        if not source:
            raise SystemExit(
                "要么给一个打好的包（.app / 可执行文件 / 目录），要么加 --source 跑源码树"
            )
        root = Path(source_root or ROOT).resolve()
        env = {"PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)])}
        return [python, "-m", "tavotto"], env, f"源码树 {root}（解释器 {python}）"
    p = Path(app).expanduser()
    candidates: list[Path] = []
    if p.suffix == ".app":
        candidates += [p / "Contents" / "Resources" / "sidecar" / "Tavotto" / "Tavotto"]
        candidates += sorted((p / "Contents" / "Resources" / "sidecar").glob("*/Tavotto"))
        candidates += sorted((p / "Contents" / "Resources" / "sidecar").glob("*/Tavotto Beta"))
    elif p.is_dir():
        candidates += [
            p / "Tavotto",
            p / "Tavotto.exe",
            p / "Contents" / "Resources" / "sidecar" / "Tavotto" / "Tavotto",
        ]
    else:
        candidates.append(p)
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return [str(c)], {}, f"打好的包 {app}（后端 {c}）"
    raise SystemExit(
        f"在 {app} 里找不到可执行的后端；试过：{', '.join(str(c) for c in candidates)}"
    )


#: PATH 里这些名字的可执行文件不带进被测应用的环境：本机自己装的 Python / Conda / pyenv 不许被产品「发现」（W3 要缺包是确定的）
_HIDE_EXE = re.compile(
    r"^(python[\d.]*|pythonw[\d.]*|pip[\d.]*|conda|mamba|micromamba|pyenv|pipx|uv|uvx|poetry|ipython[\d.]*|py|virtualenv)(\.exe|\.bat|\.cmd)?$",
    re.I,
)


def build_clean_path(directory: Path, fake_bin: Path, base_path: str) -> str:
    """把 PATH 里除 Python 家族之外的可执行文件各做一个软链放进 `directory`，返回「假命令行目录 + 这个目录」。
    产品靠 PATH、登录 shell、HOME 下的 pyenv / Conda 找本机的 Python：HOME 已隔离，登录 shell 在 `Backend` 里用不可执行的 `SHELL` 关掉，这里管 PATH。"""
    directory.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    for d in base_path.split(os.pathsep):
        try:
            names = os.listdir(d) if d else []
        except OSError:
            continue
        for name in names:
            if name in seen or _HIDE_EXE.match(name):
                continue
            src = os.path.join(d, name)
            if not os.path.isfile(src) or not os.access(src, os.X_OK):
                continue
            seen.add(name)
            with contextlib.suppress(OSError):
                os.symlink(src, directory / name)
    return os.pathsep.join([str(fake_bin), str(directory)])


# ----------------------------------------------------------------------------- 假命令行
def write_fake_clis(directory: Path, log: Path) -> None:
    """假的 `codex` / `claude`：让「订阅登录」那一行有东西可连；**只记录被怎么调用**，从不联网、从不改任何登录。"""
    directory.mkdir(parents=True, exist_ok=True)
    for name, version in (("codex", "codex-cli 0.0.1"), ("claude", "2.0.0 (Claude Code)")):
        if os.name == "nt":
            (directory / f"{name}.cmd").write_text(
                f'@echo off\r\necho {name} %* >> "{log}"\r\n'
                f'if "%1"=="--version" echo {version}\r\n'
                f'if "%1"=="login" echo Logged in\r\n',
                encoding="utf-8",
            )
        else:
            f = directory / name
            f.write_text(
                "#!/bin/sh\n"
                f'echo "{name} $*" >> "{log}"\n'
                'case "$1" in\n'
                f'  --version) echo "{version}" ;;\n'
                '  login) echo "Logged in" ;;\n'
                '  auth) echo "{\\"loggedIn\\": true}" ;;\n'
                "  *) sleep 1 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            f.chmod(0o755)


# ----------------------------------------------------------------------------- 后端进程
class Backend:
    def __init__(
        self,
        cmd: list[str],
        extra_env: dict[str, str],
        work: Path,
        project: Path,
        port: int,
        fake_bin: Path,
        real_auth: bool = False,
    ):
        """`real_auth=True`：不设 `TAVOTTO_INSECURE_NO_AUTH`，走真实启动的会话认证。

        默认（False）与 e2e 同一口径，别的走查不受影响。打开后：`launch_url`（wait_ready 之后可用）是后端打印的带
        一次性 `#dnonce=` 的登录地址，**只能被浏览器第一次 goto 用**，之后靠 cookie；Python 侧的 API 调用靠
        `SA.adopt_session_credentials` 装进 `SA._AUTH` 的 `X-Tavotto-Auth`。
        """
        self.port = port
        self.base = f"http://{LOOPBACK}:{port}"
        self.real_auth = real_auth
        self.data_dir = work / "data"
        self.launch_url: str | None = None
        home = work / "home"
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("TAVOTTO_", "ANTHROPIC_", "OPENAI_", "CODEX_", "CLAUDE_"))
        }
        for d in (
            home,
            work / "config",
            work / "data",
            work / "tmp",
            home / "AppData" / "Roaming",
            home / "AppData" / "Local",
        ):
            d.mkdir(parents=True, exist_ok=True)
        # 与 e2e 同一口径：全新用户不许自己去查更新（会联网，还会弹「新版本」盖住界面）
        (work / "config" / "config.json").write_text(
            json.dumps({"updates": {"auto_check": False}}), encoding="utf-8"
        )
        env.update(
            HOME=str(home),
            USERPROFILE=str(home),
            APPDATA=str(home / "AppData" / "Roaming"),
            LOCALAPPDATA=str(home / "AppData" / "Local"),
            XDG_CONFIG_HOME=str(home / ".config"),
            XDG_DATA_HOME=str(home / ".local" / "share"),
            XDG_CACHE_HOME=str(home / ".cache"),
            TMPDIR=str(work / "tmp"),
            TEMP=str(work / "tmp"),
            TMP=str(work / "tmp"),
            TAVOTTO_CONFIG_DIR=str(work / "config"),
            TAVOTTO_DATA_DIR=str(work / "data"),
            TAVOTTO_ALLOW_SHUTDOWN="1",
            # 与 e2e 同一口径：走查测的是界面行为，不是会话认证（认证有自己的套件与 smoke_app 的强制断言）
            NO_PROXY=f"{LOOPBACK},localhost",
            PYTHONIOENCODING="utf-8",
            PATH=build_clean_path(work / "clean-bin", fake_bin, env.get("PATH", "")),
            # 不给登录 shell：用户在终端里敲 python3 得到的那个不许被产品问出来（`userenvs._login_shell` 认不了不可执行的路径）
            SHELL=str(work / "no-such-shell"),
            **HARD_OFF,
        )
        if not real_auth:
            # 关键字实参写法：`tests/test_ci_qualification.py::test_every_app_launcher_adopts_credentials` 按它认「显式旁路」
            env.update(TAVOTTO_INSECURE_NO_AUTH="1")
        for k, v in extra_env.items():
            env[k] = (
                os.pathsep.join([v, env["PYTHONPATH"]])
                if k == "PYTHONPATH" and env.get("PYTHONPATH")
                else v
            )
        self.env = env
        self.log_path = work / "backend.log"
        self._log = open(self.log_path, "wb")  # noqa: SIM115 — 随进程存活，stop() 里关
        self.proc = subprocess.Popen(
            [*cmd, "--port", str(port), "--no-browser", "--figures", str(project)],
            env=env,
            cwd=str(work),
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )

    def _get(self, path: str) -> int | None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with contextlib.suppress(OSError, ValueError, urllib.error.URLError):
            with opener.open(self.base + path, timeout=5) as r:
                return r.status
        return None

    def wait_ready(self, timeout: float = 180) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"后端在就绪前退出（exit={self.proc.returncode}）\n{self.tail()}"
                )
            if self._get("/api/version") == 200:
                if self.real_auth:
                    self._adopt_real_auth()
                return
            time.sleep(0.5)
        raise RuntimeError(f"后端 {timeout:.0f}s 内没起来\n{self.tail()}")

    def _adopt_real_auth(self) -> None:
        """取后端打印的登录地址（带一次性 nonce）并装好 Python 侧凭据。"""
        m = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            text = self.log_path.read_bytes().decode("utf-8", errors="replace")
            m = re.search(r"https?://\S+#dnonce=\S+", text)
            if m and SA.adopt_session_credentials(self.data_dir, self.port):
                break
            time.sleep(0.3)
        else:
            raise RuntimeError(f"真实认证模式没拿到登录地址或凭据文件\n{self.tail()}")
        self.launch_url = m.group(0)

    def tail(self, n: int = 3000) -> str:
        with contextlib.suppress(OSError):
            return self.log_path.read_bytes()[-n:].decode("utf-8", errors="replace")
        return ""

    def stop(self) -> None:
        """只按自己启动的 PID 收：先请它自己退，再 terminate，最后 kill。"""
        if self.proc.poll() is None:
            with contextlib.suppress(OSError, ValueError, urllib.error.URLError):
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    urllib.request.Request(
                        self.base + "/api/shutdown", headers=dict(SA._AUTH), method="POST"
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
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=10)
        self._log.close()


# ----------------------------------------------------------------------------- 驱动
def run_driver(cfg: dict, out: Path, timeout: float) -> tuple[dict[str, dict], str | None]:
    """跑 Node 驱动，返回 ({步骤 id: 驱动给的结论}, 驱动整体没跑起来的原因)。"""
    node = shutil.which("node")
    if node is None:
        return {}, "这台机器没有 node，驱动（Playwright）跑不起来"
    # 授权码只放在隔离目录里的配置（用完随目录删除）；留在报告目录里的那份是抹掉授权码的副本
    cfg_path = Path(cfg["workDir"]) / "driver-config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    shown = dict(cfg, licenseCode="***" if cfg.get("licenseCode") else None)
    (out / "driver-config.json").write_text(
        json.dumps(shown, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    results = out / "driver-results.json"
    results.unlink(missing_ok=True)
    log = out / "driver.log"
    with open(log, "wb") as lf:
        proc = subprocess.Popen(
            [node, str(DRIVER), str(cfg_path)],
            stdout=lf,
            stderr=subprocess.STDOUT,
            cwd=str(ROOT / "web"),
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=15)
            if proc.poll() is None:
                proc.kill()
            reason = f"驱动超过 {timeout:.0f}s 没跑完，已结束"
            return _read_results(results), reason
    tail = log.read_bytes()[-1500:].decode("utf-8", errors="replace")
    got = _read_results(results)
    if not got:
        return {}, f"驱动没有产出结论（exit={proc.returncode}）：{tail.strip()[-400:]}"
    return got, None if proc.returncode in (
        0,
        1,
    ) else f"驱动异常退出（exit={proc.returncode}）：{tail.strip()[-300:]}"


def _read_results(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {r["id"]: r for r in data.get("steps", []) if isinstance(r, dict) and "id" in r}


# ----------------------------------------------------------------------------- 报告
def fake_cli_calls(log: Path) -> list[str]:
    try:
        return [ln.strip() for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []


def post_check(results: list[StepResult], calls: list[str], work: Path | None = None) -> None:
    """驱动自己说「通过」之后，由本进程再核一件驱动看不到的事：断开订阅**不许**调用命令行的 logout / auth。"""
    bad = [c for c in calls if any(w in c.split() for w in ("logout", "signout"))]
    for r in results:
        if r.id == "ai-disconnect" and r.status == PASS and bad:
            r.status = FAIL
            r.detail = f"界面说断开了，但假命令行被调用了：{bad}（断开只许让 Tavotto 不再使用，不许动命令行自己的登录）"
        if r.id == "repair-package" and r.status == PASS and work is not None:
            if not _installed_under(Path(work) / "data", "humanize"):
                r.status = FAIL
                r.detail = (
                    "界面说装好了、图也出了，但隔离的数据目录里找不到 humanize（装到别处去了？）"
                )
        if r.id == "render-failure" and r.status == PASS and work is not None:
            if not _installed_under(Path(work) / "data", "squarify"):
                r.status = FAIL
                r.detail = (
                    "界面说修好了、图也重画了，但隔离的数据目录里找不到 squarify（装到别处去了？）"
                )


def _installed_under(root: Path, name: str) -> bool:
    return any((p / "__init__.py").is_file() for p in root.rglob(name) if p.is_dir())


def write_report(out: Path, results: list[StepResult], meta: dict) -> str:
    n = {s: sum(r.status == s for r in results) for s in (PASS, FAIL, SKIP)}
    summary = f"通过 {n[PASS]} / 未通过 {n[FAIL]} / 未执行 {n[SKIP]}（共 {len(results)} 步）"
    lines = [
        "# 交付前走查报告",
        "",
        f"- 被测：{meta['target']}",
        f"- 时间：{meta['when']}",
        f"- 隔离目录（运行后已删除，除非 --keep）：{meta['work']}",
        f"- 结论：**{summary}**",
        "",
        "| 步骤 | 结论 | 说明 | 截图 |",
        "| --- | --- | --- | --- |",
    ]
    for r in results:
        shots = " ".join(f"[{Path(s).stem.rsplit('-', 1)[-1]}]({s})" for s in r.shots) or "—"
        detail = r.detail.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {r.title} | {r.status} | {detail} | {shots} |")
    lines += ["", "## 截图", ""]
    for r in results:
        for s in r.shots:
            lines.append(f"- {r.title}：![{Path(s).stem}]({s})")
    if meta.get("driver_note"):
        lines += ["", "## 驱动备注", "", meta["driver_note"]]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


# ----------------------------------------------------------------------------- 主流程
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="交付前走查：对打好的包走一遍用户路径")
    ap.add_argument(
        "app",
        nargs="?",
        help="打好的包：macOS 的 .app、sidecar 目录或可执行文件（与 --source 二选一）",
    )
    ap.add_argument(
        "--source",
        action="store_true",
        help="跑源码树（开发时用）；前端要先 `python scripts/build_frontend.py`",
    )
    ap.add_argument(
        "--python", default=sys.executable, help="--source 时后端用的解释器（要带 matplotlib）"
    )
    ap.add_argument(
        "--source-root",
        default=None,
        help="--source 时的源码树根（缺省是本脚本所在的检出；对别的分支跑就指它，那棵树的前端要已构建 web/dist）",
    )
    ap.add_argument(
        "--out", default=None, help="报告与截图的输出目录（缺省 ./beta-walkthrough-<时间>）"
    )
    ap.add_argument(
        "--license-code",
        default=None,
        help="Pro 授权码；不给则要 Pro 的步骤记「未执行」。会真的向授权服务器激活，请自己决定要不要给",
    )
    ap.add_argument(
        "--steps", default=",".join(STEP_IDS), help="只跑这几步（逗号分隔 id）；没选的记「未执行」"
    )
    ap.add_argument("--timeout", type=float, default=900, help="驱动总时限（秒）")
    ap.add_argument("--keep", action="store_true", help="保留隔离的临时目录（排查用）")
    ap.add_argument("--headed", action="store_true", help="有头浏览器（本地看着跑）")
    args = ap.parse_args(argv)

    wanted = [
        s for s in STEP_IDS if s in {x for x in args.steps.split(",") if x}
    ]  # 顺序以 STEPS 为准（后面的步骤会换项目）
    unknown = [s for s in args.steps.split(",") if s and s not in STEP_IDS]
    if unknown:
        ap.error(f"不认识的步骤：{unknown}；可选 {list(STEP_IDS)}")
    cmd, extra_env, target = resolve_backend(args.app, args.source, args.python, args.source_root)

    out = Path(args.out or f"beta-walkthrough-{time.strftime('%Y%m%d-%H%M%S')}").resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="tavotto-beta-walk-"))
    gen = _load_generate()
    project = work / "project"
    many = work / "many-files"
    project.mkdir()
    gen.build_kit(project)
    gen.build_many_files(many)
    calls_log = work / "fake-cli-calls.log"
    fake_bin = work / "fake-bin"
    write_fake_clis(fake_bin, calls_log)

    results = {sid: StepResult(sid, title) for sid, title in STEPS}
    for sid in STEP_IDS:
        if sid not in wanted:
            results[sid].detail = "没有选中这一步（--steps）"
    meta = {"target": target, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "work": str(work)}
    backend = None
    driver_note = None
    try:
        port = free_port()
        backend = Backend(cmd, extra_env, work, project, port, fake_bin)
        try:
            backend.wait_ready()
        except RuntimeError as e:
            reason = f"后端没起来：{e}"
            for sid in wanted:
                results[sid].detail = reason
            driver_note = reason
        else:
            got, driver_note = run_driver(
                {
                    "baseURL": backend.base,
                    "projectDir": str(project),
                    "manyDir": str(many),
                    "outDir": str(out),
                    "workDir": str(work),
                    "licenseCode": args.license_code,
                    "steps": wanted,
                    "headed": args.headed,
                    "longScript": gen.LONG_SCRIPT,
                    "fakeCliLog": str(calls_log),
                },
                out,
                args.timeout,
            )
            for sid in wanted:
                g = got.get(sid)
                if g is None:
                    results[sid].detail = driver_note or "驱动没有给出这一步的结论"
                    continue
                st = g.get("status")
                results[sid].status = {"pass": PASS, "fail": FAIL, "skip": SKIP}.get(st, FAIL)
                results[sid].detail = str(g.get("detail") or "")
                results[sid].shots = [str(s) for s in g.get("shots") or []]
                results[sid].seconds = float(g.get("seconds") or 0)
                if st not in ("pass", "fail", "skip"):
                    results[
                        sid
                    ].detail = f"驱动给了不认识的结论 {st!r}，按未通过算：{results[sid].detail}"
    finally:
        if backend is not None:
            backend.stop()
            with contextlib.suppress(OSError):
                shutil.copyfile(backend.log_path, out / "backend.log")
        with contextlib.suppress(OSError):
            shutil.copyfile(calls_log, out / "fake-cli-calls.log")
        calls = fake_cli_calls(calls_log)
        ordered = [results[s] for s in STEP_IDS]
        post_check(ordered, calls, work)
        meta["driver_note"] = driver_note
        summary = write_report(out, ordered, meta)
        if args.keep:
            print(f"隔离目录保留在 {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)

    for r in ordered:
        print(f"[{r.status}] {r.title} — {r.detail[:160]}")
    print(f"报告：{out / 'report.md'}")
    print(summary)
    return 0 if all(r.status == PASS for r in ordered) else 1


if __name__ == "__main__":
    sys.exit(main())
