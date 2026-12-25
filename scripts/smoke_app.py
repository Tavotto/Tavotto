#!/usr/bin/env python3
"""端到端冒烟：把打好的应用真正启动一次，走完一条完整的用户路径。

为什么要有这个脚本（而不是把命令堆在工作流 YAML 里）：
  * 本地能一条命令复现 CI 的失败，不用推一次 commit 等一轮流水线；
  * nightly 的安装测试与 PR 的快速冒烟共用同一条路径，不会两边慢慢跑偏；
  * 失败时统一把 app.log 收上来——Windows 上「双击没反应」的真正原因几乎
    永远在那个日志里，而不在标准输出里。

走的路径（每一步都必须真的发生，不是只看进程还活着）：
    启动 → /api/version → 渲染环境自检 → 打开示例项目 → 列面板
    → 引擎渲染一次 → **再渲染一次（热会话）** → 导出 PDF
    → **再导出一次覆盖同名文件** → 干净退出

第二次渲染与覆盖导出都是刻意的：前者验的是热会话没被第一次渲染搞坏，
后者验的是 Windows 上文件被占用/只读时的表现（与 POSIX 完全不同），
而「再来一次」正是用户最常做的动作。

`--expect-source bundled` 是**两个桌面平台**的核心验收：断言渲染用的是
随安装包附带的内置 runtime，不是运行器上碰巧装着的 Python。没有这条断言，
一台装了 matplotlib 的 CI 机器会让「内置环境根本没打进去」全程绿灯。
加上这个参数时，会话环境里所有可能抢在内置 runtime 前面的东西
（`TAVOTTO_WORKER_PYTHON`、Conda、`PYTHONHOME`/`PYTHONPATH`、活动 venv）
都会被**摘干净**——要验的是「一台干净电脑上装完即可用」。

`--expect-runtime` 再往前一步：断言 `runtime.expected` 与 `runtime.valid`
都为真。`--expect-source bundled` 只说明「这次用的是内置的」，而它回答
「这个安装形态**本来就该**带 runtime，且带的这份是完整的」——两者会在
不同的坏法下分别失败（前者被别的 Python 抢先，后者架构装错/文件损坏）。

`--expect-control-plane workerd` 是同一条思路的另一面：断言渲染真的跑在
Rust supervisor 上。回退到 Python 渲染池是**静默**的降级，包里没打进
tavotto-workerd 时功能一样不缺、只是慢，不断言就永远发现不了。

用法：
    python scripts/smoke_app.py --exe dist/Tavotto/Tavotto.exe
    python scripts/smoke_app.py --python .venv/bin/python      # 源码树/wheel
    python scripts/smoke_app.py --exe dist/Tavotto/Tavotto.exe \
        --figures examples/runtime_check --expect-source bundled \
        --expect-runtime --expect-control-plane workerd \
        --expect-packages numpy,pandas,scipy,seaborn,PIL,matplotlib
    # 中文 + 空格路径（用户目录整个搬过去，不只是项目路径）
    python scripts/smoke_app.py --exe ... --workdir "/tmp/我的 目录/smoke"
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Windows 上 stdout 被重定向成管道时会退回系统区域编码（cp1252/cp936），
# 打印带中文或 ✓ 的进度就会 UnicodeEncodeError——冒烟明明通过却以非零退出。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parent.parent
DEFAULT_FIGURES = REPO / "examples" / "figures"
BOOT_TIMEOUT_S = 120  # 冷启动 + 首次 import 在 Windows runner 上可能很慢
RENDER_TIMEOUT_S = 300  # 冷启动一个 matplotlib 会话
#: 整个 `GET /api/diagnostics` 的等待上限（#512）。服务端的最坏耗时是
#: `tavotto.app.DIAG_PROBE_WORST_CASE_S`（matplotlib 探测与 AI CLI 探测并行、
#: 两者预算取大）；这里不能 import 应用（冒烟客户端跑在 runner 的裸 Python 上），
#: 所以是第二份表达，由 `tests/test_diagnostics_budget.py` 对拍「客户端 ≥ 服务端
#: 最坏耗时 + 余量」。余量留给项目注册表扫描与 Windows runner 上的线程调度。
DIAGNOSTICS_TIMEOUT_S = 60

#: `--expect-source bundled` 时必须从子进程环境里摘掉的变量。
#:
#: 每一条都能让内置 runtime 轮不上，且失败方式各不相同：
#:   TAVOTTO_WORKER_PYTHON           优先级第一，直接顶掉内置的
#:   CONDA_PREFIX / CONDA_*     CI harness 或开发机的 conda 泄进来
#:   VIRTUAL_ENV                激活着的 venv 同理
#:   PYTHONHOME                 最狠的一条：内置解释器被指到别的前缀，起都起不来
#:   PYTHONPATH / PYTHONUSERBASE  import 到别处的 numpy，版本对不上却「能跑」
_HOSTILE_TO_BUNDLED = (
    "TAVOTTO_WORKER_PYTHON",
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
    "CONDA_EXE",
    "CONDA_PYTHON_EXE",
    "CONDA_PROMPT_MODIFIER",
    "CONDA_SHLVL",
    "VIRTUAL_ENV",
    "VIRTUAL_ENV_PROMPT",
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONUSERBASE",
    "PYTHONSTARTUP",
    "PYTHONEXECUTABLE",
)


class SmokeError(RuntimeError):
    pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# 会话认证（ADR 0008）：_assert_auth_enforced 验证默认 deny 后从凭据文件
# 装上本机认证头，此后所有请求都带着它
_AUTH: dict[str, str] = {}


def _get_bytes(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers=_AUTH)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:1500]
        raise SmokeError(f"{e.code} {e.reason} ← {url}\n{body}") from e


def _get(url: str, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, headers=dict(_AUTH))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, payload: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **_AUTH},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 产品的错误答复是 JSON（稳定 code + 原文）：只报 "HTTP Error 500" 等于把结论扔掉——
        # 冻结产物里一条 ImportError 与源码树上永远复现不了的那类问题全靠这一段（U10 实测）
        body = e.read().decode("utf-8", errors="replace")[:1500]
        raise SmokeError(f"{e.code} {e.reason} ← {url}\n{body}") from e


def _controlled_exit(proc: subprocess.Popen, base: str, wait_s: float = 30) -> bool:
    """请进程自己收尾；True = 它在时限内自己以 0 退出（这里从不硬停）。

    判据只看进程怎么退的，不看回应读没读到：进程收尾时可能先断开连接，
    客户端读不到回应，但它已经在正常退出（#2634，Windows 上偶发）。
    """
    try:
        _post(f"{base}/api/shutdown", {}, timeout=10)
    except (OSError, http.client.HTTPException, ValueError) as e:
        print(f"· 关闭请求没读到完整回应（{type(e).__name__}: {e}），继续等进程自己退出")
    try:
        return proc.wait(timeout=wait_s) == 0
    except subprocess.TimeoutExpired:
        return False


def _assert_auth_enforced(base: str, data_dir: Path, port: int) -> None:
    """默认 deny 是 1.0 的安全底线：未认证请求必须 401，凭据文件必须在。

    这里同时验证两件事——① 打包产物里认证真的开着（不是只在源码树里开）；
    ② 本机进程的凭据交接（0600 文件 + X-Tavotto-Auth 头）真的能用。
    验完把认证头装上，后续冒烟全部带着它走。
    """
    _AUTH.clear()  # 同进程跑第二轮冒烟时不许带着上一轮的凭据验「默认 deny」
    try:
        _get(f"{base}/api/project", timeout=10)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise SmokeError(f"未认证请求应 401，实际 {e.code}")
    else:
        raise SmokeError("未认证请求被放行了——会话认证没有生效（P0 回归）")
    if not adopt_session_credentials(data_dir, port):
        raise SmokeError(f"本机会话凭据文件缺失: {session_credential_path(data_dir, port)}")
    _get(f"{base}/api/session/ping", timeout=10)
    print("✓ 会话认证：默认 deny + 本机凭据交接可用")


def session_credential_path(data_dir: Path, port: int) -> Path:
    """本机会话凭据文件（ADR 0008）。

    路径公式与 `engine/session_client.session_file_path()` 是**同一条**，但那
    一份从**当前进程**的 `config.data_dir()` 推路径，而 CI 脚本是把
    `TAVOTTO_DATA_DIR` 塞进**子进程** env 的——父进程用不了它。所以这里按显式
    data_dir 再表达一次，并用 `test_ci_credential_path_matches_session_client`
    与产品那份对拍（与 patchspec ↔ Rust、preflight 双求值器同一套纪律）。
    """
    return data_dir / "session" / f"port-{port}.json"


def adopt_session_credentials(data_dir: Path, port: int) -> bool:
    """把本机会话凭据装进 `_AUTH`，装上了回 True。**这是唯一实现。**

    起完实例的每个调用方都要调它一次。凭据文件不在就什么都不装并回 False
    ——那可能是 `--insecure-no-auth`，也可能是早于 ADR 0008 的老版本（升级
    验收的 N-1 就是），两种都该继续裸走而不是失败。

    **每次都先清空**：`_AUTH` 是模块级的，一个进程里连起两个实例（升级验收的
    两个阶段、soak 的多轮）时，不清空会让后一个带着前一个的头。

    这个函数存在的理由是 v0.9.0 的教训：ADR 0008 之后，
    `upgrade_acceptance` / `visual_regression` / `soak` / `bench_render` 四个
    脚本全部还在裸调 API，而它们**一个都没跑过**，直到发行链第一次真正执行。
    我修了第一个却没扫其余三个——所以判据只能有一处，并且要有一条扫全部
    调用方的看护（`test_every_app_launcher_adopts_credentials`）。
    """
    _AUTH.clear()
    path = session_credential_path(data_dir, port)
    try:
        secret = json.loads(path.read_text(encoding="utf-8"))["secret"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if not isinstance(secret, str) or not secret:
        return False
    _AUTH["X-Tavotto-Auth"] = secret
    return True


def _wait_ready(base: str, proc: subprocess.Popen, timeout: float) -> dict:
    """等 /api/version 可访问；进程中途退出就立刻失败（别干等到超时）。"""
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SmokeError(f"进程在就绪前退出，returncode={proc.returncode}")
        try:
            return _get(f"{base}/api/version", timeout=5)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last = exc
            time.sleep(1)
    raise SmokeError(f"{timeout:.0f}s 内 /api/version 仍不可访问: {last}")


def _leftover_workers(data_dir: Path) -> list[str]:
    """**本次冒烟**留下的 worker 子进程。硬停之后如果还剩，就是僵尸进程。

    不引入 psutil（依赖边界要干净），用各平台自带的进程列表工具；工具本身
    不可用时返回空表——冒烟不该因为环境里没有 ps/tasklist 就红。

    三个条件缺一不可，最后一条是关键：

    * worker.py 的**完整路径**——ps 默认按终端宽度截断命令行，只匹配
      "worker.py" 既可能漏（被截掉）也可能误伤（别的项目的同名文件）；
    * `--figures-dir`——只匹配路径的话，连「正在查找 worker.py」的那条
      shell 命令自己都会被算成残留进程；
    * **本次隔离数据目录**出现在命令行里（worker 的 `--out-dir` 落在它下面）。
      少了这条，开发机上只要**另一个 Tavotto 正开着**（用户自己那份、
      另一个终端里的实例），冒烟就会报「退出后仍有 worker 残留」——
      而那个进程与本次运行毫无关系。假报一次，下次真出问题时这条提示
      就已经被学会无视了。
    """
    marker = os.path.join("tavotto", "engine", "worker.py")
    ours = str(data_dir)
    try:
        if os.name == "nt":
            out = subprocess.run(
                ["wmic", "process", "get", "CommandLine"],
                capture_output=True,
                text=True,
                timeout=20,
                encoding="utf-8",
                errors="replace",
            ).stdout
        else:
            # -ww：不按终端宽度截断（截断了就什么都匹配不上）
            out = subprocess.run(
                ["ps", "-eww", "-o", "args="],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [
        ln.strip()[:160]
        for ln in out.splitlines()
        if marker in ln and "--figures-dir" in ln and ours in ln
    ]


def _tail(path: Path, n: int = 120) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return f"（读不到 {path}）"
    return "\n".join(lines[-n:])


#: 字体缓存预热的上限（秒）。只防「真卡死」；正常冷机是 15 s 量级，负载高的 runner 上实测过两三分钟。
FONT_CACHE_WARMUP_TIMEOUT_S = 600


def warm_font_cache(python: str, data_dir: Path, env: dict[str, str]) -> float:
    """在**判据之外**先把内置 runtime 的 matplotlib 字体缓存建好，返回用时（秒）。

    为什么：冷机上第一次 `import matplotlib` 要建字体缓存，macOS 上还要等 `system_profiler SPFontsDataType`
    （真机 M 系列实测 冷 31.7 s / 热 3.1 s，其中 system_profiler 单独就 14 s；Intel runner 负载高时是它的数倍）。
    这一笔是 matplotlib + 操作系统的冷启动成本，**不是**本冒烟要证明的东西（runtime 在、workerd 真在渲染、
    包能 import），却会让第一个有时限的步骤（探测 60 s、首渲染 120 s）随机超时（#2517 三次）。
    与产物同一套启动条件：同一解释器、`-B`、`MPLCONFIGDIR=<数据目录>/cache/mpl`（`runtime.child_env` 的约定）。
    这一步**不下结论**：失败只打印，后面的真判据照常跑、照常红；只有它自己超过上限才判红（真卡死）。
    """
    wenv = {k: v for k, v in env.items() if k not in _HOSTILE_TO_BUNDLED}
    wenv["MPLCONFIGDIR"] = str(data_dir / "cache" / "mpl")
    wenv["PYTHONNOUSERSITE"] = "1"
    (data_dir / "cache" / "mpl").mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [python, "-B", "-c", "import matplotlib.font_manager"],
            env=wenv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=FONT_CACHE_WARMUP_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise SmokeError(
            f"matplotlib 字体缓存预热 {FONT_CACHE_WARMUP_TIMEOUT_S} s 仍未完成（机器卡死或 system_profiler 挂住）"
        ) from exc
    dt = time.monotonic() - t0
    note = (
        ""
        if proc.returncode == 0
        else f"（退出码 {proc.returncode}：{(proc.stderr or '')[-300:].strip()}）"
    )
    print(f"· 字体缓存预热（不计入判据）: {dt:.1f}s{note}", flush=True)
    return dt


def _check_environment(
    base: str,
    expect_source: str | None,
    expect_packages: list[str],
    expect_runtime: bool = False,
    warm: tuple[Path, dict[str, str]] | None = None,
) -> None:
    """渲染环境自检：解释器来源 + 内置 runtime 完整性 + 科学栈真能 import。

    分三步问是有意的：`source` 回答「用的是谁的 Python」，`runtime` 回答
    「随包那份完不完整」，`imports` 回答「那套 Python 到底能不能用」。
    文件都在但某个扩展模块被杀毒软件隔离（Windows）或没签名被 Gatekeeper
    拦下（macOS）时，只看前两步都会以为一切正常。
    """
    if warm and expect_packages:
        # 先问一次不带探测的现状拿解释器路径（不 import 任何包、瞬时），再在判据之外预热字体缓存
        pre = _get(f"{base}/api/engine/environment")
        if pre.get("python") and pre.get("bundled"):
            warm_font_cache(pre["python"], warm[0], warm[1])
    query = "?probe=" + (",".join(expect_packages) if expect_packages else "1")
    env = _get(f"{base}/api/engine/environment{query}", timeout=180)
    if isinstance(issue := env.get("imports_error"), dict) and issue:
        # CI 只展示稳定码，保留完整说明的接口响应不进日志。
        env = {**env, "imports_error": {"code": issue.get("code")}}
    src = env.get("source") or "(无)"
    print(f"✓ 渲染环境: python={env.get('python')} 来源={src} matplotlib={env.get('matplotlib')}")

    rt = env.get("runtime") or {}
    if rt.get("present"):
        print(
            f"  内置 runtime: Python {rt.get('python')}，"
            f"{len(rt.get('packages') or {})} 个锁定包，"
            f"expected={rt.get('expected')} valid={rt.get('valid')}"
        )

    if expect_source:
        if not env.get("ok"):
            raise SmokeError(f"渲染环境不可用: {env.get('error') or env}")
        if src != expect_source:
            raise SmokeError(
                f"解释器来源应为 {expect_source}，实际是 {src}"
                f"（python={env.get('python')}）。桌面版这一条不能将就："
                "说明内置 runtime 没进包，或者被机器上别的 Python 抢先了。"
            )

    if expect_runtime:
        if not rt.get("expected"):
            raise SmokeError(
                "runtime.expected 为假——这个产物没有被识别成「本该自带 runtime」"
                "的桌面形态。多半是 engine/runtime.ships_bundled_runtime() 没把"
                "本平台算进去，或者跑的根本不是冻结产物。"
            )
        if not rt.get("valid"):
            raise SmokeError(
                f"runtime.valid 为假：{rt.get('error') or rt.get('code') or rt}。"
                "内置渲染环境缺失/损坏/架构不符——这样的安装包不能发。"
            )
        print("✓ 内置 runtime: expected=True valid=True")

    if expect_packages:
        if env.get("imports_error"):
            # 探测没问到（超时 / 激活失败）≠ 包缺：如实报，别让人去查「缺包」
            raise SmokeError(f"版本探测没有给出结论: {env['imports_error']}（不是包缺失）")
        imports = env.get("imports") or {}
        missing = [n for n in expect_packages if not imports.get(n)]
        if missing:
            raise SmokeError(f"这些包在渲染环境里 import 不到: {missing}（实测结果 {imports}）")
        print("✓ 内置科学栈: " + "  ".join(f"{n}={imports[n]}" for n in expect_packages))


def _check_tutorial(base: str) -> None:
    """离线教程项目（ADR 0039）在**这份产物、这套渲染环境**上真的能用。

    三件事各问一次：资源在包里（`GET /api/tutorial`）、副本复制 + 打开不跑脚本
    （`POST /api/tutorial/open`）、两张教程图在当前渲染环境里都画得出来
    （`/api/engine/render`——这是唯一会执行教程脚本的地方，由冒烟显式触发）。
    最后 reset 一次，验证「重新开始教程」在真进程里走得通。
    `default=False`：冒烟的主项目仍是默认项目，别的断言不受影响。
    """
    info = _get(f"{base}/api/tutorial", timeout=30)
    if not info.get("available"):
        raise SmokeError(f"教程资源不可用: {info.get('problems')}")
    opened = _post(f"{base}/api/tutorial/open", {"default": False}, timeout=60)
    pj = opened["project"]["id"]
    if not opened["project"].get("tutorial"):
        raise SmokeError(f"教程项目没被标成 tutorial: {opened['project']}")
    meta = opened["tutorial"]
    print(f"✓ 教程项目已打开（v{meta['tutorial_version']}，{len(meta['panels'])} 张图）")
    for panel in meta["panels"]:
        t0 = time.time()
        res = _post(
            f"{base}/api/engine/render?pj={pj}",
            {"id": panel["file"], "patches": []},
            timeout=RENDER_TIMEOUT_S,
        )
        roles = {el.get("role") for el in (res.get("manifest") or {}).get("elements", [])}
        missing = set(panel.get("editable_roles") or []) - roles
        if missing:
            raise SmokeError(f"教程图 {panel['file']} 渲染出来缺少可编辑角色 {sorted(missing)}")
        print(f"✓ 教程图 {panel['file']}：{len(roles)} 种元素（{time.time() - t0:.1f}s）")
    reset = _post(f"{base}/api/tutorial/reset", {"default": False}, timeout=60)
    if not reset.get("reset") or reset["project"]["id"] != pj:
        raise SmokeError(f"教程重置没有回到同一份副本: {reset}")
    after = _get(f"{base}/api/tutorial", timeout=30)
    if not after.get("copy", {}).get("complete"):
        raise SmokeError(f"重置之后副本不完整: {after.get('copy')}")
    print("✓ 教程重置：干净副本已重新打开")


#: 数据出图冒烟用的小表：3 组 × 6 行，ASCII 列名与组名（不依赖中文字体）；放在项目里一个本次新建的子目录，用完删掉。
DATA_FIGURE_TABLE = "group,value\n" + "".join(
    f"{g},{v}\n"
    for g, vals in (
        ("ctrl", (2.0, 2.4, 2.8, 3.1, 2.6, 2.2)),
        ("low", (3.9, 4.4, 4.1, 4.8, 4.3, 3.6)),
        ("high", (5.8, 6.3, 5.5, 6.7, 6.1, 5.9)),
    )
    for v in vals
)


def _check_data_figure(base: str, figures: Path) -> None:
    """「从数据到图」在产物上真走一遍：出备选（`/api/ai/data-figure/propose`，不调模型）+ 取第一张缩略图。

    出备选时父进程要拼生成脚本的公共模块，那是几个引擎模块里函数的**源码原文**（`inspect.getsource`）；冻结产物
    默认只带字节码，1.0 beta 上打开任何表都 `OSError: could not get source code`，而源码树 / CI 后端测试 / 别的冒烟
    都没走这条路（`packaging/tavotto.spec` 的 `RUNTIME_SOURCE_MODULES`）。缩略图在内置 runtime 里真跑一次生成的
    脚本，连公共模块落盘后能不能被 import 一起验。判据是「候选 ≥ 1 且缩略图是 PNG」，不是 200。"""
    folder = figures / f"tavotto-smoke-data-{os.getpid()}"
    folder.mkdir()
    try:
        (folder / "t.csv").write_text(DATA_FIGURE_TABLE, encoding="utf-8")
        t0 = time.time()
        out = _post(
            f"{base}/api/ai/data-figure/propose",
            {"folder": folder.name, "table": "t.csv", "render": "lazy", "understand": False},
            timeout=RENDER_TIMEOUT_S,
        )
        if out.get("kind") != "candidates" or not out.get("items"):
            raise SmokeError(
                f"数据出图没出备选: kind={out.get('kind')} reasons={out.get('reasons')}"
            )
        first = out["items"][0]
        png = _get_bytes(f"{base}{first['thumbnail_url']}", RENDER_TIMEOUT_S)
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            raise SmokeError(f"数据出图的缩略图不是 PNG（前 16 字节 {png[:16]!r}）")
        _post(f"{base}/api/ai/data-figure/discard", {"session": out["session"]}, timeout=30)
        print(
            f"✓ 数据出图: {len(out['items'])} 个备选，缩略图 {first['title_code']} 画出"
            f"（{time.time() - t0:.1f}s）"
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _check_control_plane(base: str, expect: str | None) -> None:
    """渲染控制面自检：**在渲染之后**问，那时池里才有真会话。

    `selected` 回答「产物里有没有 tavotto-workerd」，`sessions` 回答「刚才那次
    渲染到底走了谁」。只看第一个不够：workerd 建会话失败会静默回退到 Python
    渲染池（那是刻意设计的降级），做出来的包功能一样不缺、只是慢，界面上
    一点异常都没有。
    """
    cp = _get(f"{base}/api/engine/environment").get("control_plane") or {}
    selected, sessions = cp.get("selected"), cp.get("sessions") or []
    print(f"✓ 渲染控制面: selected={selected} sessions={sessions}")
    if not expect:
        return
    if expect == "conda-fallback":
        # 需要 Conda 激活的解释器，workerd 按设计不接（spawn 规格不带激活增量）：
        # 二进制照常在（selected 仍是 workerd），但这次渲染必须落在 Python 池上。
        # 这是「预期内的回退」，与 workerd 起不来的「静默回退」是两回事。
        if selected != "workerd":
            raise SmokeError(
                f"conda-fallback 要求产物自带 workerd（selected=workerd），实际是 {selected}"
            )
        if "python" not in sessions or "workerd" in sessions:
            raise SmokeError(f"需要 Conda 激活的解释器应只走 Python 渲染池，实际会话是 {sessions}")
        return
    if selected != expect:
        raise SmokeError(
            f"渲染控制面应为 {expect}，实际是 {selected}（产物里没打进 tavotto-workerd？）"
        )
    if expect == "workerd" and "workerd" not in sessions:
        raise SmokeError(
            f"二进制在，但刚才那次渲染走的是 {sessions}——workerd 起不来，"
            "已静默回退到 Python 渲染池（看数据目录 cache/workerd.log）"
        )


#: `tavotto-cli mcp` 必须答出来的工具（「接入 AI 编辑器」写进宿主配置的就是这条命令）。只点名两个：
#: 全集归 `tavotto_mcp.server.HANDLERS`，这里不抄第二份，只证明冻结产物里服务端真的起来了、不是降级 server。
FROZEN_MCP_REQUIRED_TOOLS = ("tavotto_health", "tavotto_open_figure")


def frozen_cli_for(exe: str) -> Path:
    """GUI exe 同目录的 `tavotto-cli`，**绝对路径**：CI 传的是相对路径（`dist/Tavotto/Tavotto`），而握手子进程的
    cwd 是示例项目——相对路径会去那下面找（Codex #1451 P1）。"""
    p = Path(exe).resolve()
    return p.with_name("tavotto-cli" + p.suffix)


def check_frozen_mcp(cli: Path, project: Path, workdir: Path) -> None:
    """冻结产物的 `tavotto-cli mcp`：握手、列工具、调一次 tavotto_health（冻结态缺模块只有这样才露出来）。"""
    msgs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "smoke-app", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "tavotto_health", "arguments": {"probe_kernel": True}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "tavotto_guide", "arguments": {}},
        },
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TAVOTTO_", "MM_"))}
    env.update(
        TAVOTTO_DATA_DIR=str(workdir / "mcp-data"),
        TAVOTTO_CONFIG_DIR=str(workdir / "mcp-config"),
        TAVOTTO_MCP_ROOTS=str(project),
        TAVOTTO_NO_TELEMETRY="1",
    )
    proc = subprocess.run(
        [str(cli), "mcp"],
        input="".join(json.dumps(m) + "\n" for m in msgs),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(project),
        timeout=300,
    )
    try:
        out = {
            m.get("id"): m for m in (json.loads(x) for x in proc.stdout.splitlines() if x.strip())
        }
    except ValueError as exc:
        raise SystemExit(f"::error::tavotto-cli mcp 的 stdout 不是纯 JSON-RPC: {exc}") from exc
    tools = {t.get("name") for t in ((out.get(2) or {}).get("result") or {}).get("tools", [])}
    missing = [t for t in FROZEN_MCP_REQUIRED_TOOLS if t not in tools]
    health = (out.get(3) or {}).get("result") or {}
    if proc.returncode != 0 or missing or not health or health.get("isError"):
        raise SystemExit(
            f"::error::tavotto-cli mcp 不可用（退出码 {proc.returncode}，缺工具 {missing}，"
            f"health={json.dumps(health, ensure_ascii=False)[:300]}）: {proc.stderr.strip()[-600:]}"
        )
    sc = health_data(health)
    missing_engine = sc.get("engine_optional_missing")
    if missing_engine:
        # 冻结产物里引擎与插件同一版：可选引擎模块缺一个就是 tavotto.spec 漏收（桥按名字 import，静态分析看不见；#2247）
        raise SystemExit(f"::error::tavotto-cli mcp 缺可选引擎模块（打包漏收）: {missing_engine}")
    kernel = (sc.get("vector_kernel") or {}).get("available")
    if kernel is not True:
        # 矢量几何内核（vecops.wasm 经 wasmtime）：冻结产物要收 wasm 与 wasmtime 原生库，缺了 Agent 的布尔等四个操作回 kernel_unavailable
        raise SystemExit(
            f"::error::tavotto-cli mcp 的矢量几何内核加载不了: {sc.get('vector_kernel')}"
        )
    canvas = health_canvas(health)
    if not canvas.get("available"):
        # 画布随包（tavotto.spec 收进 widget/）：缺了宿主里就没有内嵌画布，工具照常——正因为不报错才要在这里拦
        raise SystemExit(f"::error::tavotto-cli mcp 的画布不可用: {canvas.get('reason') or canvas}")
    guide = (out.get(4) or {}).get("result") or {}
    if guide.get("isError") or "Tavotto Figure" not in json.dumps(guide, ensure_ascii=False):
        # 技能随包（tavotto.spec 收进 skills/）：缺了「接入」写不出技能，tavotto_guide 也读不到
        raise SystemExit(
            f"::error::tavotto-cli mcp 读不到技能: {json.dumps(guide, ensure_ascii=False)[:300]}"
        )
    # 技能脚本：桌面版没有解释器，AI 经 `tavotto-cli skill-script <name>` 跑（SKILL.md 开工三问的 prefs）
    sk = subprocess.run(
        [str(cli), "skill-script", "prefs", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(project),
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    try:
        sk_json = json.loads(sk.stdout)
    except ValueError:
        sk_json = None
    if sk.returncode != 0 or not isinstance(sk_json, dict):
        raise SystemExit(
            f"::error::tavotto-cli skill-script prefs 不可用（退出码 {sk.returncode}）: "
            f"{(sk.stdout + sk.stderr)[:300]}"
        )
    print("· tavotto-cli skill-script prefs --json 通过")
    print(
        f"· tavotto-cli mcp 通过：{len(tools)} 个工具，tavotto_health 正常，可选引擎模块齐、矢量内核可用，画布和技能随包"
    )


def health_data(result: dict) -> dict:
    """`tavotto_health` 的 tools/call 结果（结构化内容优先，退回第一段文本里的 JSON）。"""
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        try:
            data = json.loads((result.get("content") or [{}])[0].get("text") or "{}")
        except (ValueError, AttributeError, IndexError):
            data = {}
    return data if isinstance(data, dict) else {}


def health_canvas(result: dict) -> dict:
    """`tavotto_health` 的 tools/call 结果里的 `canvas` 一节。"""
    canvas = health_data(result).get("canvas")
    return canvas if isinstance(canvas, dict) else {}


def run_smoke(
    launch: list[str],
    figures: Path,
    workdir: Path,
    port: int | None = None,
    expect_source: str | None = None,
    expect_packages: list[str] | None = None,
    expect_control_plane: str | None = None,
    expect_runtime: bool = False,
    expect_tutorial: bool = False,
) -> None:
    port = port or _free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = workdir / "data"
    config_dir = workdir / "config"
    export_dir = workdir / "exports"
    for d in (data_dir, config_dir, export_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 隔离用户目录：绝不污染跑测试的机器，也保证「用户目录为空」这个
    # 首次启动场景每次都真的从零开始
    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data_dir),
        "TAVOTTO_CONFIG_DIR": str(config_dir),
        "APPDATA": str(workdir / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(workdir / "AppData" / "Local"),
        "HOME": str(workdir / "home"),
        "USERPROFILE": str(workdir / "home"),
        # 关掉联网检查更新：冒烟不该依赖 GitHub 可达
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        # 匿名用量统计**硬关**。两个理由，缺一不可：① CI 与冒烟绝不能产生
        # 真实的产品事件（那会把「有多少人在用」直接污染掉）；② 冒烟不该
        # 依赖 telemetry.tavotto.com 可达。它与上面那条是两个独立开关，
        # 别指望关了检查更新就顺带关掉这条。
        "TAVOTTO_NO_TELEMETRY": "1",
        # 让 /api/shutdown 可用：冒烟要验证的是**干净退出**，不是硬停
        "TAVOTTO_ALLOW_SHUTDOWN": "1",
    }
    # 冒烟验证的就是「认证默认开着」，外面误设的开发旁路不许泄进来
    env.pop("TAVOTTO_INSECURE_NO_AUTH", None)
    for key in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)

    if expect_source == "bundled":
        # 要验的是「一台干净电脑上装完即可用」，那台电脑上不会有这些东西。
        # 残留任何一个都会让内置 runtime 根本轮不上（`TAVOTTO_WORKER_PYTHON` 直接
        # 抢第一，Conda/venv 让 CI 的 harness 环境泄进来，PYTHONHOME 更狠——
        # 它会让内置解释器指向别的前缀，连启动都启动不了）。
        # 与其看着断言失败，不如在这里就摘干净并逐条说清楚。
        for key in _HOSTILE_TO_BUNDLED:
            if env.pop(key, None):
                print(
                    f"! 已从子进程环境移除 {key}"
                    "（--expect-source=bundled 要求不借助任何外部解释器）"
                )
        # 配置目录本来就是隔离的新目录，所以「用户在设置里指定的解释器」
        # 天然为空——这里不需要额外处理，但值得说明白，免得下次有人再加一条。

    cmd = [*launch, "--port", str(port), "--no-browser", "--figures", str(figures)]
    print(f"$ {' '.join(cmd)}", flush=True)
    # **绝不用 PIPE。** 这里读 stdout 是在 proc.wait() **之后**（见下面的
    # 「进程输出」），而应用一旦写满 64 KiB 管道缓冲就会永久阻塞在写日志上
    # ——`/api/shutdown` 不再应答、`wait()` 超时、走到 terminate/kill，
    # 冒烟报「强制停止」。**症状指向「关不干净」，与真实原因毫不相干。**
    # 「稍后再读」不构成排空：要么在子进程活着的时候并发读，要么根本别开
    # 这个管道。落文件同时满足两件事——没有缓冲上限，诊断还留在磁盘上。
    _child_log_path = workdir / "server-stdout.log"
    _child_log = _child_log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(cmd, env=env, stdout=_child_log, stderr=subprocess.STDOUT)
    log_path = data_dir / "cache" / "app.log"
    # 记几个墙钟数只是为了让排障时有个量级参照（「是不是比上次慢了一个数量级」），
    # **不是性能承诺**：CI runner 的负载天天不一样，真正的基线在
    # docs/perf-baseline.md 里由 scripts/bench_render.py 产出。
    timings: dict[str, float] = {}
    spawned_at = time.time()
    try:
        version = _wait_ready(base, proc, BOOT_TIMEOUT_S)
        timings["app_ready_s"] = time.time() - spawned_at
        print(
            f"✓ 已启动: version={version.get('version')} "
            f"build={version.get('build')}（{timings['app_ready_s']:.1f}s）"
        )

        _assert_auth_enforced(base, data_dir, port)

        _check_environment(
            base, expect_source, expect_packages or [], expect_runtime, warm=(data_dir, env)
        )

        project = _get(f"{base}/api/project")
        if not project.get("open"):
            raise SmokeError(f"项目没打开: {project}")
        print(f"✓ 项目: {project['figures_dir']}（{project.get('scripts')} 个脚本）")

        panels = _get(f"{base}/api/panels")["panels"]
        if not panels:
            raise SmokeError("示例项目里一个面板都没扫到")
        scripted = [p for p in panels if p.get("script")]
        print(f"✓ 面板 {len(panels)} 个，其中可参数化 {len(scripted)} 个")

        # 画布预览走 render child（RenderCore 的 PDFium 子进程；冻结产物里由同一个 exe 以 --render-child
        # 自起，ADR 0066 / 0072）：这一步只有真产物能验——源码树上 child 是 `-m renderchild`，永远起得来。
        # 判据是「交回来的是一张桶宽的 PNG」，不是 200。
        pdf_panel = next((p for p in panels if str(p["id"]).lower().endswith(".pdf")), None)
        if pdf_panel is None:
            raise SmokeError("示例项目里没有 PDF 面板——预览路径没验到")
        t0 = time.time()
        png = _get_bytes(f"{base}/api/render?id={urllib.parse.quote(pdf_panel['id'])}&w=400", 120)
        timings["preview_s"] = time.time() - t0
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            raise SmokeError(f"/api/render 交回来的不是 PNG（前 16 字节 {png[:16]!r}）")
        width = int.from_bytes(png[16:20], "big")
        if width != 400:
            raise SmokeError(f"/api/render 的 PNG 宽 {width}，要的是 400")
        print(
            f"✓ 画布预览 {pdf_panel['id']}: PNG {width} px（render child，{timings['preview_s']:.1f}s）"
        )

        if scripted:
            target = scripted[0]
            t0 = time.time()
            res = _post(
                f"{base}/api/engine/render",
                {"id": target["id"], "patches": []},
                timeout=RENDER_TIMEOUT_S,
            )
            timings["first_render_s"] = time.time() - t0
            if not res.get("manifest"):
                raise SmokeError(f"渲染没回 manifest: {res}")
            print(
                f"✓ 引擎渲染 {target['id']}: "
                f"{len(res['manifest'].get('elements', []))} 个元素"
                f"（{timings['first_render_s']:.1f}s，含冷启动）"
            )

            # 第二次渲染走热会话：验的是「第一次没把会话搞坏」。冷/热两个数
            # 差得很远（冷的要起解释器 + import 整个科学栈），混在一起看不出
            # 任何东西，所以分开记。
            t0 = time.time()
            res2 = _post(
                f"{base}/api/engine/render",
                {"id": target["id"], "patches": []},
                timeout=RENDER_TIMEOUT_S,
            )
            timings["second_render_s"] = time.time() - t0
            if not res2.get("manifest"):
                raise SmokeError(f"第二次渲染没回 manifest: {res2}")
            print(f"✓ 再渲染一次（热会话）（{timings['second_render_s']:.2f}s）")
            _check_control_plane(base, expect_control_plane)
        else:
            print("! 没有可参数化面板，跳过引擎渲染（注册表为空？）")
            if expect_control_plane:
                raise SmokeError(
                    "要求断言控制面，但这个示例项目里没有可参数化面板——"
                    "没渲染就无从判断走的是哪条控制面"
                )

        spec = {
            "page_w_mm": 80,
            "page_h_mm": 40,
            "formats": ["pdf"],
            "stem": "smoke",
            "objects": [
                {
                    "type": "text",
                    "text": "Smoke cm^{-1}",
                    "x_mm": 5,
                    "y_mm": 5,
                    "w_mm": 70,
                    "h_mm": 8,
                    "size_pt": 10,
                    "bold": False,
                    "color": "#000000",
                    "align": "left",
                },
                {
                    "type": "panel",
                    "id": panels[0]["id"],
                    "x_mm": 5,
                    "y_mm": 15,
                    "w_mm": 40,
                    "h_mm": 20,
                },
            ],
        }
        t0 = time.time()
        out = _post(f"{base}/api/export", spec, timeout=RENDER_TIMEOUT_S)
        timings["export_s"] = time.time() - t0
        first = Path(out["export_dir"]) / out["files"][0]["name"]
        if not first.is_file() or first.stat().st_size < 500:
            raise SmokeError(f"导出的 PDF 不对劲: {first}")
        print(f"✓ 导出 {first.name}（{first.stat().st_size} 字节，{timings['export_s']:.1f}s）")

        # 覆盖导出：Windows 上文件占用/只读的表现与 POSIX 完全不同，
        # 而「再导出一次」正是用户最常做的动作
        out2 = _post(f"{base}/api/export", {**spec, "overwrite": True}, timeout=RENDER_TIMEOUT_S)
        second = Path(out2["export_dir"]) / out2["files"][0]["name"]
        if not second.is_file():
            raise SmokeError("第二次导出没有产出文件")
        print(f"✓ 覆盖导出 {second.name}")

        _check_data_figure(base, figures)

        if expect_tutorial:
            _check_tutorial(base)

        diag = _get(f"{base}/api/diagnostics", timeout=DIAGNOSTICS_TIMEOUT_S)["checks"]
        bad = [c for c in diag if not c["ok"]]
        print(f"✓ 诊断 {len(diag)} 项，其中未通过 {len(bad)}: {[c['id'] for c in bad]}")
        if timings:
            print(
                "· 墙钟参考（**不是性能承诺**，基线见 docs/perf-baseline.md）: "
                + "  ".join(f"{k}={v:.2f}s" for k, v in timings.items())
            )
    except Exception:
        print("--- app.log ---", flush=True)
        print(_tail(log_path), flush=True)
        # worker 侧的 traceback 只在这些文件里；「渲染失败」十次有九次要看它
        for wlog in sorted((data_dir / "cache" / "engine").glob("*/worker.log")):
            print(f"--- {wlog.parent.name}/worker.log ---", flush=True)
            print(_tail(wlog, 60), flush=True)
        # 内置 runtime 的清单：装了哪个 Python、哪些包、构建时冒烟过没有。
        # 只看固定的几个落点，不 rglob 整个 dist（那是几万个文件）。
        exe_dir = Path(launch[0]).resolve().parent
        for mf in (
            exe_dir / "_internal" / "runtime" / "runtime-manifest.json",
            exe_dir / "runtime" / "runtime-manifest.json",
        ):
            if mf.is_file():
                print(f"--- {mf} ---", flush=True)
                print(_tail(mf, 80), flush=True)
                break
        raise
    finally:
        graceful = False
        if proc.poll() is None:
            # 先走受控退出，验证它真的会自己收尾（worker 子进程一起收掉）；
            # 只有这条路走不通才硬停——硬停测不出「关掉窗口留下僵尸进程」
            graceful = _controlled_exit(proc, base)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        try:
            _child_log.close()
        except OSError:
            pass
        out_text = (
            _child_log_path.read_text(encoding="utf-8", errors="replace")
            if _child_log_path.is_file()
            else ""
        )
        if out_text.strip():
            print("--- 进程输出 ---")
            print(out_text[-4000:])
        print(f"{'✓ 干净退出' if graceful else '! 强制停止'}，退出码 {proc.returncode}")
        # 无论怎么退出，都不能在用户机器上留下僵尸 worker
        leftover = _leftover_workers(data_dir)
        if leftover:
            raise SmokeError(f"退出后仍有 worker 子进程残留: {leftover}")
        if not graceful:
            raise SmokeError("受控退出失败，只能硬停——关窗口时很可能也是这样")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--exe", help="打好的可执行文件（PyInstaller 产物）")
    g.add_argument("--python", help="解释器路径，用 `-m tavotto` 启动")
    ap.add_argument("--figures", default=str(DEFAULT_FIGURES))
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--keep", action="store_true", help="保留临时工作目录便于排查")
    ap.add_argument(
        "--expect-source",
        default=None,
        help="断言渲染解释器的来源（bundled / configured / "
        "managed_venv / system / current_process / env_override）",
    )
    ap.add_argument(
        "--expect-packages",
        default="",
        help="逗号分隔的 import 名，断言在渲染环境里都能 import "
        "（如 numpy,pandas,scipy,seaborn,PIL,matplotlib）",
    )
    ap.add_argument(
        "--expect-control-plane",
        default=None,
        choices=["workerd", "python", "conda-fallback"],
        help="断言渲染控制面（workerd = Rust supervisor）。"
        "桌面产物用 workerd：回退是静默的，不断言就发现不了。"
        "conda-fallback：产物自带 workerd（selected=workerd），但需要 Conda 激活的"
        "解释器按设计只走 Python 池（sessions 有 python、无 workerd）",
    )
    ap.add_argument(
        "--expect-runtime",
        action="store_true",
        help="断言 runtime.expected 与 runtime.valid 均为真"
        "（该带内置 runtime 的形态，且带的这份完整可用）",
    )
    ap.add_argument(
        "--tutorial",
        action="store_true",
        help="打开、渲染并重置离线教程项目（教程脚本在这套渲染环境上真跑一遍）",
    )
    ap.add_argument(
        "--workdir",
        default=None,
        help="隔离用户目录的落点（默认系统临时目录）。指到中文/带空格的路径可覆盖那一档回归",
    )
    args = ap.parse_args(argv)

    launch = [args.exe] if args.exe else [args.python, "-m", "tavotto"]
    if args.exe and not Path(args.exe).is_file():
        print(f"找不到可执行文件: {args.exe}", file=sys.stderr)
        return 2

    if args.exe:
        # 先单独验一次「冻结产物里 ssl 能加载」（#1051）：不然 app 在 import 阶段就崩，下面只会看到一句
        # 「受控退出失败」，真因（DLL 不配套）被埋在 traceback 里。
        try:
            probe = subprocess.run(
                [args.exe, "--ssl-selftest"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"::error::ssl 自检没能运行: {exc}", file=sys.stderr)
            return 1
        if probe.returncode != 0:
            print(
                f"::error::冻结产物 ssl 自检失败（退出码 {probe.returncode}）: "
                f"{(probe.stderr or probe.stdout or '').strip()[-600:]}",
                file=sys.stderr,
            )
            return 1
        print(f"· ssl 自检通过: {(probe.stdout or '').strip()}")
        try:
            journal_probe = subprocess.run(
                [args.exe, "--journal-selftest"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"::error::期刊验签自检没能运行: {exc}", file=sys.stderr)
            return 1
        if journal_probe.returncode != 0:
            print(
                f"::error::冻结产物期刊验签自检失败（退出码 {journal_probe.returncode}）: "
                f"{(journal_probe.stderr or journal_probe.stdout or '').strip()[-600:]}",
                file=sys.stderr,
            )
            return 1
        print(f"· {(journal_probe.stdout or '').strip()}")

    figures = Path(args.figures).resolve()
    if not figures.is_dir():
        print(f"示例项目目录不存在: {figures}", file=sys.stderr)
        return 2

    packages = [p.strip() for p in args.expect_packages.split(",") if p.strip()]
    if args.workdir:
        # 调用方指定的路径可能带中文/空格——那正是要覆盖的一档，别去规避它
        base_dir = Path(args.workdir)
        base_dir.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="tavotto-smoke-", dir=str(base_dir)))
    else:
        workdir = Path(tempfile.mkdtemp(prefix="tavotto-smoke-"))
    print(f"· 隔离用户目录: {workdir}")
    if args.exe:
        cli = frozen_cli_for(args.exe)
        if not cli.is_file():
            print(f"::error::冻结产物里没有 {cli.name}", file=sys.stderr)
            return 1
        check_frozen_mcp(cli, figures, workdir)
    try:
        run_smoke(
            launch,
            figures,
            workdir,
            args.port,
            args.expect_source,
            packages,
            args.expect_control_plane,
            args.expect_runtime,
            args.tutorial,
        )
    except Exception as exc:  # noqa: BLE001 — 冒烟脚本要给人看结论
        print(f"::error::冒烟失败: {exc}", file=sys.stderr)
        return 1
    finally:
        if args.keep:
            print(f"工作目录保留在 {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)
    print("冒烟通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
