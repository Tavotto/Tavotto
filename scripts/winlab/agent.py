"""Windows Lab 执行器（Windows 端；规则全文 docs/rules/ci/windows-lab.md）。

部署在 `C:\\TavottoLab\\tools\\winlab\\`（测试账户只读），由 sshd 的
`ForceCommand` 拉起：`tavotto-lab` 这把钥匙**只能**调用这里登记过的动词与任务，
拿不到任意 shell。命令行来自 `SSH_ORIGINAL_COMMAND`，本地调试也可以直接给 argv。

    doctor | status | prepare --sha SHA（bundle 经 stdin）| fonts（zip 经 stdin）| test TASK [选项]
    reports [--id RUN] | clean [--keep N] | stop

结果闭集、聚合与 junit 判定复用 `scripts/ci/agent_verify.py`（同目录部署的那一份），
任何非 passed 都不会被聚合成 passed。
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as _dt
import functools
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_verify as av  # noqa: E402 — 与本文件一同部署；结果闭集的唯一出处

# Windows 上流被重定向（SSH 管道）时退回 ANSI 代码页：中文报文会丢或炸父进程读线程（test_windows_regressions）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = 1
REPORT_KIND = "tavotto-winlab-run"
DEFAULT_ROOT = Path(r"C:\TavottoLab")
GIT = r"C:\Program Files\Git\cmd\git.exe"
BASE_PYTHON = r"C:\Program Files\Python313\python.exe"
NODE_DIR = r"C:\Program Files\nodejs"
PIP_INDEX = "https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple"
NPM_REGISTRY = "https://registry.npmmirror.com"

#: run id：时间 + 随机后缀。清理只认这个形状的目录名（见 `safe_remove_child`）。
RUN_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
#: `--tests` 只收仓库内的测试文件 / 节点 id，不收任何 pytest 选项（不以 `-` 开头、无空白）。
TEST_SELECTOR_RE = re.compile(r"^tests/[A-Za-z0-9_./-]+\.py(::[A-Za-z0-9_\[\]./-]+)*$")
SHARD_RE = re.compile(r"^([1-9][0-9]?)/([1-9][0-9]?)$")
MAX_SELECTORS = 40
#: hosts-live 的 --mode：真宿主的闭集（实现见 LIVE_HOSTS）
LIVE_HOST_IDS = ("claude-code", "codex-cli", "codebuddy", "minimax-code", "dsh")
#: render-bench 的 --mode：测量场景的闭集（实现见 run_render_bench_task）。路径与解释器都写死在这里，不收任何自由输入：
#: rotation = 池上限轮转 + 解释器探针；cold = 冷启动分解（项目在 cache 下含中文与空格的路径）+ 探针；
#: cold-store = 渲染解释器换成 WindowsApps 应用执行别名里的 Python（`winlab admin perf-fixtures` 装的 Python 安装管理器，
#: %LOCALAPPDATA%\\Microsoft\\WindowsApps\\python.exe）；cold-drive-p = 项目放在 perf-fixtures 建的 VHDX 盘 P:（路径含中文与空格）；
#: cold-store-drive-p = 两者叠加（别名入口 + 另一块盘，最接近「商店版 Python + U 盘上的中文路径项目」）；all = rotation + cold + 探针
RENDER_BENCH_MODES = ("rotation", "cold", "cold-store", "cold-drive-p", "cold-store-drive-p", "all")
#: perf-fixtures 的 VHDX 盘符与里面的目录：「科研 数据」\「项目」（脚本是 ASCII，这里与 winlab.py 的 PERF_DIR_* 是同一份码点）
PERF_DRIVE = "P"
PERF_DIR_PARTS = ("\u79d1\u7814 \u6570\u636e", "\u9879\u76ee")
#: Python 安装管理器装好的真实运行时目录（别名入口 vs 真实 exe 的对照）
PERF_RUNTIME_GLOB = "pythoncore-3.11*"
RENDER_BENCH_FIXTURES = Path("scripts") / "winlab" / "fixtures" / "renderbench"
RENDER_BENCH_ROUNDS = 20
RENDER_BENCH_COLD_RUNS = 5
RENDER_BENCH_TIMEOUT_S = 3600
#: convert-live 的 --mode：转换场景的闭集（实现见 convert_plan）；all = 三组依次跑
CONVERT_MODES = (
    "baseline",
    "cjk-path",
    "long-path",
    "all",
)
#: 一次 convert-live 最多发起几次真实转换（每次都是一次真模型长任务，费用与时间的硬上限；测试核对 all 的计划不超过它）
CONVERT_MAX_RUNS = 8
#: 单次转换的时限按脚本行数由产品自己的公式给（ai_convert.convert_timeout_s，基线 900 s、封顶 1800 s）；
#: 驱动与外层进程都在它之上加完成余量。所 prepare 的代码没有这个函数就退回 900 s + 余量。
CONVERT_TIMEOUT_FALLBACK_S = 900
CONVERT_TIMEOUT_MARGIN_S = 120
#: 产品公式的封顶（1800 s）+ 余量：任务总时限按它估上界
CONVERT_TIMEOUT_CEIL_S = 1800 + CONVERT_TIMEOUT_MARGIN_S
#: long-path：转换工作区的绝对路径目标长度（MAX_PATH=260；留出文件名的余量，让工作区里的文件落在 260 附近）
CONVERT_LONG_WS_LEN = 236
#: `desktop-hosts --mode`：桌面宿主 L2（固定版本见 DESKTOP_HOSTS）
DESKTOP_HOST_IDS = ("vscode", "cursor", "trae-cn", "workbuddy", "zcode", "claude-desktop")
#: `desktop-live --mode`：桌面宿主 + 其中的 AI 扩展，到 L3–L5（宿主 × 扩展的闭集见 DESKTOP_LIVE）
DESKTOP_LIVE_MODES = (
    "vscode-claude",
    "cursor-claude",
    "trae-claude",
    "zcode-native",
    "workbuddy-native",
    "workbuddy-native-phone",
    "claude-desktop-native",
)
#: 要用户扫码登录宿主账户的格（用户 2026-10-27：专用账户、每次扫、跑完清掉登录态）
DESKTOP_LIVE_LOGIN_MODES = ("workbuddy-native", "workbuddy-native-phone")
#: 推理用宿主账户自带模型、不经我们任何 key 的格：客户端不要求先录 key，Lab 也不读 stdin（Codex #1448 P2；
#: winlab.py 的 ACCOUNT_MODEL_MODES 同一份，测试核对）
DESKTOP_LIVE_ACCOUNT_MODEL_MODES = DESKTOP_LIVE_LOGIN_MODES
#: 宿主只能从明文配置读 key 的格：用落盘专用 key（winlab.py ONDISK_MODES 同一份，测试核对），跑完 wipe_ondisk_key
DESKTOP_LIVE_ONDISK_MODES = ("zcode-native", "claude-desktop-native")
#: `desktop-connect --mode`：「接入 AI 编辑器」真机验收——这几格 desktop-live 的 MCP 配置不由执行器写，而由装好的
#: Tavotto 桌面版设置里那一行的「接入」按钮写；值是那一行的宿主 id（`engine/hostconnect.py` 的 HOST_IDS）
CONNECT_CELLS = {"zcode-native": "zcode", "workbuddy-native": "workbuddy"}
#: fix-compat 的 --mode：baseline = 不修只判（不叫模型）；A = Tavotto 内置 AI 修复（DeepSeek）
FIX_COMPAT_MODES = ("baseline", "A")
#: 只有 A 要模型凭据
FIX_COMPAT_MODEL_MODES = ("A",)
#: A 组的连接：Tavotto 内置连接厂商 id / 型号（src/tavotto/engine/ai_catalog.json 的 deepseek）；Lab 不跑官方 Anthropic / OpenAI
FIX_COMPAT_MODEL = "deepseek/deepseek-flash"
#: 题库条目 id 形状（corpus.json 的键）；经 `--tests` 传入，不是 pytest 选择器
FIX_COMPAT_ITEM_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
#: 脚本兼容题每题 1 次、环境题（family == environment）每题 3 次——与 Mac 上的跑法一致
FIX_COMPAT_SCRIPT_REPS = 1
FIX_COMPAT_ENV_REPS = 3
#: 单次运行的时限（harness --timeout 缺省）；总时限按 20 题上界估
FIX_COMPAT_RUN_TIMEOUT_S = 900
FIX_COMPAT_TIMEOUT_S = 4 * 3600
#: 依赖安装配方的版本：改了 prepare 的安装步骤就加一，已有 venv 随之重装（散列戳里含它）。
DEPS_RECIPE = "2"

#: e2e-exe 的 --mode：Playwright project 的闭集（与 web/playwright.config.ts 的 projects 逐项对拍，见 tests/test_winlab.py）
E2E_PROJECTS = ("chromium", "webkit", "chromium-en")
#: e2e-exe 的 `--package`：Mac 端 `winlab admin stage-e2e-package` 把 CI 的 `windows-exe-dist-shard1` 产物打成的 zip（顶层目录 Tavotto\\，
#: 并带 tavotto-e2e-meta.json 记构建提交），只认 cache\\packages\\ 里带 .sha256 的文件
E2E_PACKAGE_RE = re.compile(r"^tavotto-e2e-[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.zip$")
#: `--tests` 在 e2e-exe 里只收 spec 文件名（web/e2e 下，不含路径与选项）
E2E_SPEC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.spec\.ts$")
E2E_MAX_SPECS = 12
E2E_MAX_REPEAT = 20
#: 取回失败证据的 zip 体积上限（trace / 截图 / error-context；不含 video）
E2E_FAILURES_ZIP_MAX = 48 * 1024**2
E2E_FAILURES_ZIP_NAME = "e2e-failures.zip"
#: Playwright 浏览器：装进 Lab 缓存、直连国内镜像（Lab 取不到 cdn.playwright.dev 的大文件）
E2E_BROWSERS_DIR = "ms-playwright"
E2E_PLAYWRIGHT_MIRROR = "https://cdn.npmmirror.com/binaries/playwright"
E2E_INSTALL_TIMEOUT_S = 1500
E2E_KEEP_EXTRACTED = 2

# ----------------------------------------------------------------------------- 网络模式
#: 本机 sing-box 的回环入口（bootstrap / proxy-install 写死同一组端口）。没有 direct 出站：
#: 代理断开时请求失败，绝不悄悄直连（docs/rules/ci/windows-lab.md「代理纪律」）。
PROXY_PORTS = {"trojan": 7890, "hysteria2": 7891}
NETWORK_MODES = ("direct", "trojan", "hysteria2")
#: 本地 / tailnet 流量永远不进代理：MCP stdio 之外的本机 HTTP、Tailscale 100.64/10 与 MagicDNS。
NO_PROXY = "localhost,127.0.0.1,::1,[::1],100.64.0.0/10,.ts.net,10.0.0.0/8,192.168.0.0/16"
#: 只用于 L1 网络探测的目标：都是小请求（HEAD / 小 GET），不下载任何大文件。
PROBE_TARGETS = (
    ("anthropic_api", "https://api.anthropic.com/v1/models"),
    ("openai_api", "https://api.openai.com/v1/models"),
    ("chatgpt_web", "https://chatgpt.com/"),
    ("github", "https://github.com/"),
    ("pypi_mirror", "https://mirrors.tuna.tsinghua.edu.cn/"),
)
EGRESS_URL = "https://api.ipify.org"
STREAM_URL = "https://httpbin.org/drip?duration=4&numbytes=8&delay=0"
PROBE_SAMPLES = 3
#: 每个网络模式「必须可达」的目标集合（至少 1/3 样本通）。表里没有的目标只记录、不判：
#: 直连下境外目标预期可能不可达或 403（区域限制、GitHub 直连不稳），代理模式下国内镜像不是代理的职责。
PROBE_MUST_REACH = {
    "trojan": frozenset({"anthropic_api", "openai_api", "github"}),
    "hysteria2": frozenset({"anthropic_api", "openai_api", "github"}),
    "direct": frozenset({"pypi_mirror"}),
}
#: 流式（分块到达）探测是否算判据：代理模式必须通；直连时 httpbin 不稳，只记录。
PROBE_STREAM_REQUIRED = {"trojan": True, "hysteria2": True, "direct": False}


def iso_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id() -> str:
    return (
        _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    )


def network_env(mode: str, base: dict[str, str]) -> dict[str, str]:
    """按模式给**单个进程**的环境；从不碰系统 / WinHTTP 代理。"""
    if mode not in NETWORK_MODES:
        raise ValueError(f"unknown network mode {mode!r}")
    env = {k: v for k, v in base.items() if k.upper() not in _PROXY_KEYS}
    if mode != "direct":
        url = f"http://127.0.0.1:{PROXY_PORTS[mode]}"
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
            env[k] = url
        env["NO_PROXY"] = env["no_proxy"] = NO_PROXY
    return env


_PROXY_KEYS = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})


# ----------------------------------------------------------------------------- 任务登记表
@dataclass(frozen=True)
class Task:
    id: str
    kind: str  # network | pytest | hosts | page-shot | …
    summary: str
    timeout_s: int
    claim: str
    unverified: tuple[str, ...]
    #: 允许的网络模式；第一个是默认。pytest 类任务只许 direct（依赖、构建不进 DMIT）。
    networks: tuple[str, ...] = ("direct",)
    #: pytest：固定的用例清单；空 = 必须给 `--tests` 或 `--shard`。
    tests: tuple[str, ...] = ()
    accepts_tests: bool = False
    accepts_shard: bool = False
    needs_venv: bool = True
    #: 需要一次性凭据：Mac 经 stdin 传入、只进被测宿主进程的环境，Lab 上不落盘
    needs_model_conf: bool = False
    #: 安装包：`--package` / `--from` 只收 cache\packages\ 里带 .sha256 的文件名
    accepts_package: bool = False
    #: 收 `--package` 但不是必填（app-shot：只有一键排版那几个场景要组件包）
    package_optional: bool = False
    #: corpus：`--mode` 只收登记值
    modes: tuple[str, ...] = ()
    #: 非空 = 只有这些 `--mode` 才要一次性凭据（其余模式 Lab 不读 stdin、Mac 端也不要求先录 key）；空 = 按 needs_model_conf
    model_conf_modes: tuple[str, ...] = ()
    #: fix-compat：`--tests` 当作题库条目 id 用（可选，缺省全题库），不是 pytest 选择器
    accepts_items: bool = False
    #: e2e-exe：`--tests` 当作 Playwright spec 文件名用（`xxx.spec.ts`，可选，缺省 = 该 project 的全部 spec），不是 pytest 选择器
    accepts_specs: bool = False
    #: `--shard` 可省（pytest-shard 必须给；e2e-exe 缺省 = 不分片）
    shard_optional: bool = False
    #: e2e-exe：`--repeat-each N`（1..E2E_MAX_REPEAT）
    accepts_repeat: bool = False


#: Windows 回归 + 编码 / 路径 / 导出 / 保存重载这一组都是仓库里已有的用例，Lab 只负责在真
#: Windows（zh-CN、GB2312 代码页、Defender 开、LongPathsEnabled=0）上跑它们。
_RENDER_ROUNDTRIP = (
    "tests/test_windows_regressions.py",
    "tests/test_tracked_paths_are_windows_safe.py",
    "tests/test_export_pipeline.py",
    "tests/test_export_svg.py",
    "tests/test_compat_matrix_svg_export.py",
    "tests/test_savefig_frame.py",
    "tests/test_project_layout_save.py",
    "tests/test_modified_after_save.py",
    "tests/test_mcp_roundtrip.py",
)

#: page-shot 能截的页面：`--mode` 只收这里的名字，页面是仓库里经评审的静态 HTML（不联网、不跑脚本以外的东西）。
#: 加一页 = 在 `tests/winlab_pages/` 放文件 + 在这里登记一行，走 PR。
SHOT_PAGES: dict[str, str] = {
    "glance-fonts": "tests/winlab_pages/glance-fonts.html",
}


#: app-shot 的场景闭集（`--mode`；`all` = 依次全部）。场景本身（走哪几步、截哪几张）写在仓库里的驱动 `APP_SHOT_DRIVER`，
#: 随被验的提交走（不另部署）；这里只登记名字，与驱动的 `SCENARIOS` 逐项对拍（tests/test_winlab.py）。
#: 加一个场景 = 驱动里加一个 + 这里登记一个，走 PR；改场景的步骤不需要重新部署执行器。
APP_SHOT_DRIVER = "tests/winlab_app/app_shot.py"
APP_SHOT_BASE_SCENARIOS = ("data-page", "data-ranking-dots", "data-ai-menu", "feedback-dialog")
#: 一键排版面板的四组样例：要高级版组件（`--package` 给测试通道的组件包，文件要求同 pro-smoke）。
#: `all` 不含它们（别的界面改动跑 `all` 不该因为没送组件包而降成 skipped），`quick-layout` = 这四个依次全部
APP_SHOT_PRO_SCENARIOS = ("ql-photo", "ql-colorbar", "ql-rotated", "ql-similar")
APP_SHOT_SCENARIOS = (*APP_SHOT_BASE_SCENARIOS, *APP_SHOT_PRO_SCENARIOS)
APP_SHOT_MODES = ("all", "quick-layout", *APP_SHOT_SCENARIOS)
APP_SHOT_PACKAGE_MODES = ("quick-layout", *APP_SHOT_PRO_SCENARIOS)
APP_SHOT_BUILD_TIMEOUT_S = 900
APP_SHOT_DRIVER_TIMEOUT_S = 2400


#: managed-cli：只收锁里的来源键（各走一次）或 all（依次全部）
MANAGED_CLI_MODES = ("all", "npmjs", "mirror")
#: hosted-smoke 的 --mode：keygen = 生成 / 复用设备种子、只回公钥；run = 真开一个内置 AI 任务（≤ 2 个请求，花钱）
HOSTED_SMOKE_MODES = ("keygen", "run")
#: pro-license-smoke 的 --mode：copy = 把 Lab 上已有的**成对授权**（device.key + token.json）拷进隔离数据目录；
#: seed-refresh = 只拷设备种子（hosted-smoke 的那一把），令牌由驱动用产品自己的 refresh 向正式授权服务换（同 hosted-smoke run 的第一步，不花钱）
PRO_LICENSE_MODES = ("copy", "seed-refresh")
#: startup-fault（TVD-3HE6）：冻结包上的启动故障注入。驱动随被验提交走（不另部署），场景名与驱动的 `MODES` 对拍（tests/test_winlab.py）
STARTUP_FAULT_DRIVER = "scripts/winlab/startup_fault_driver.py"
STARTUP_FAULT_MODES = ("all", "dll-corrupt", "data-corrupt", "kill-mid-import", "deny-load")
STARTUP_FAULT_DRIVER_TIMEOUT_S = 2400
#: 吃 CI 冻结产物 zip（`tavotto-e2e-*.zip`，经 `admin stage-e2e-package` 送入）的任务
FROZEN_PACKAGE_KINDS = ("e2e-exe", "startup-fault")


TASKS: dict[str, Task] = {
    t.id: t
    for t in (
        Task(
            id="network",
            kind="network",
            summary="L1 网络探测：本地代理入口、出口身份、TLS 校验、首响应延迟、流式、断开后不回落直连",
            timeout_s=300,
            networks=("all", "direct", "trojan", "hysteria2"),
            needs_venv=False,
            claim="对每个模式：小请求在完整 TLS 校验下的可达性与延迟；代理模式的出口确为 DMIT（只比对散列）",
            unverified=(
                "不代表任何 AI 服务的账户授权或真实模型调用（L4/L5）",
                "样本数小（每目标 3 次），不是稳定性结论",
            ),
        ),
        Task(
            id="pytest",
            kind="pytest",
            summary="在 Windows Lab 上跑指定的仓库用例（--tests 必填）",
            timeout_s=3600,
            accepts_tests=True,
            claim="所列用例在真 Windows Server 2025（zh-CN / GB2312 / Defender 开）上的 junit 结论",
            unverified=(
                "真窗口 / WebView2 交互不在此任务内",
                "不覆盖 Windows 10 / 11 客户端版本差异",
            ),
        ),
        Task(
            id="pytest-shard",
            kind="pytest",
            summary="与 CI backend-platforms 同口径的全量后端套件分片（--shard N/M 必填；Lab 比 hosted 慢约一倍，建议 M=8）",
            timeout_s=7200,
            accepts_shard=True,
            claim="该分片的全部用例在 Lab 上的 junit 结论；skip 一律让结论降为 skipped",
            unverified=("与 hosted windows-latest 的镜像差异（预装软件、代码页）不由此消除",),
        ),
        Task(
            id="render-roundtrip",
            kind="pytest",
            summary="真实绘图渲染 + 导出 PDF/SVG/PNG + 保存重载 + MCP 往返（固定用例清单）",
            timeout_s=2400,
            tests=_RENDER_ROUNDTRIP,
            claim="清单内用例在 Lab 上全部通过（含真 matplotlib 渲染、导出与保存重载）",
            unverified=("不经过安装包 / 冻结 sidecar", "不经过真窗口"),
        ),
        Task(
            id="hosts",
            kind="hosts",
            summary="AI 宿主 L2/L3：装官方 CLI、取版本、隔离配置里登记 Tavotto MCP 并让宿主自己连上它",
            timeout_s=1800,
            needs_venv=True,
            claim=(
                "L2 = 官方 CLI 可安装可启动；L3 = 宿主 CLI 自己的健康检查（`claude mcp list`）拉起 Tavotto MCP"
                " 并完成握手（真宿主，不是模拟 client）"
            ),
            unverified=(
                "L3 的健康检查只证明握手成功，不证明宿主列出了全部工具（那要 L4 会话里看）",
                "MCP 由 venv 里的仓库 server.py 直接拉起，未经过插件的 mcp/launch 与插件安装路径",
                "L4/L5 需要登录与真实模型调用：未获授权时一律 blocked，不推定",
                "只覆盖 CLI，不覆盖桌面版 / IDE 宿主",
            ),
        ),
        Task(
            id="managed-cli",
            kind="managed-cli",
            summary="应用内托管安装 Codex 真机验收：按锁从指定来源下载、校验、解包、--version（不登录、不调模型）",
            timeout_s=2400,
            modes=MANAGED_CLI_MODES,
            claim=(
                "对每个来源：产品的 managedcli.provision 在 Lab（zh-CN、Defender 开、直连国内网络）上装出锁里那棵树"
                "（独立复算 tree_sha256 一致）且 `--version` 报锁里的版本"
            ),
            unverified=(
                "只验 codex 的托管安装；不经过界面里的「安装」按钮与进度条",
                "直连一次的耗时不是速度结论；慢了换源的判据在单来源模式下不触发",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="hosted-smoke",
            kind="hosted-smoke",
            summary="内置 AI（ADR 0200）真跑一次：keygen 出设备公钥；run 用临时正式授权换令牌、开 1 个任务、≤ 2 个请求、关任务",
            timeout_s=600,
            modes=HOSTED_SMOKE_MODES,
            claim=(
                "keygen：Lab 上有一把持久的设备种子，只回它的公钥与 sha256。run：用这把种子在一次性数据目录里经正式 license.tavotto.cn"
                "换令牌、本机判得出 hosted-ai、经正式 ai.tavotto.cn 开 1 个任务、发 1 个最短的结构化请求（回复过 schema）并关任务；"
                "每步状态码 / 耗时 / 网关回的扣费金额进证据"
            ),
            unverified=(
                "令牌换取只走 refresh（没有激活码，授权只认预登记的设备公钥）；激活码路径与界面里的「连接 AI」不在内",
                "只发一个 data_roles 的最短请求：没有多轮、没有 figure_edit / fix / convert，不证明任务内上限与额度扣减在长任务里成立",
                "请求不经产品的内置执行器 / 工具循环，直接发 Messages 线路（为了读到扣费头）；Windows 上执行器的联网行为不在内",
                "Server 2025 不是 Windows 10 / 11 客户端；run 花真钱（网关一次最多 ¥0.05 的单任务上限）",
            ),
        ),
        Task(
            id="pro-smoke",
            kind="pro-smoke",
            summary="高级版组件（ADR 0198）Windows 真机冒烟：产品 proinstall 验签→下载→安装、prohost 拉起、要授权的命令、Authenticode、Defender",
            timeout_s=1800,
            accepts_package=True,
            claim=(
                "这个具体的组件包（测试通道、签好的清单）在 Lab（非管理员、zh-CN、Defender 实时防护开、数据目录带中文与空格）上："
                "产品自己的安装代码装得上且第二次判 current；宿主拉得起组件、hello 与清单一致；组件自己读得到授权（要授权的命令放行到负载校验）；"
                "exe 的 Authenticode 为 Valid；Defender 扫安装目录无检出"
            ),
            unverified=(
                "授权服务与 CDN 是本机回环假服务（真服务端与 CDN 的那一段在 Mac 上另行端到端验过）",
                "不在 MSIX 包身份下运行：桌面版启动时脱离包身份（#1574），包身份下（脱离失败 / 将来 MCP 侧直接调用）的执行位置未验",
                "SSH 会话在 session 0，组件没有界面，不涉及真窗口",
                "Server 2025 不是 Windows 10 / 11 客户端；SmartScreen 不在内（组件不经浏览器下载）",
            ),
        ),
        Task(
            id="pro-license-smoke",
            kind="pro-license-smoke",
            summary=(
                "高级版（真实 Pro 授权）验收：装正式 beta 包，把 Lab 上已有的授权副本放进隔离数据目录，"
                "起 sidecar 查授权状态、组件按清单下载验签安装并拉起、一键排版方案调用组件、审阅额度（不生成链接），跑完删副本"
            ),
            timeout_s=2700,
            accepts_package=True,
            modes=PRO_LICENSE_MODES,
            claim=(
                "这个具体安装包（正式签名的 beta）在 Lab 上，用 Lab 已有的真实 Pro 授权：`/api/license/status` 为 active 且功能键齐全；"
                "产品自己的安装链按 Windows 版清单（正式发布公钥验签、dl.tavotto.cn 下载）装出组件、`current.json` 指向它、组件进程拉得起；"
                "`/api/pro/quick-layout/plan` 经组件算出方案且不改项目文件；`/api/review/quota` 回 `new_left`（不生成链接）；"
                "授权副本与数据目录跑完删除并核对"
            ),
            unverified=(
                "一键排版的『撤销能复原』在前端（⌘Z），这个任务没有驱动界面：该项记 skipped（NOT TESTED），整次结论不会是 passed",
                "不测内置 AI（Lab 不调官方模型）；不触碰 activate / release / checkout / usage 端点，不解绑设备",
                "授权的来源是 Lab 上登记的目录（报告 `license_source` 只写标签）；seed-refresh 模式下令牌是本次向正式服务现换的，不是 Lab 上原有的令牌",
                "sidecar 在 SSH 会话（session 0）里起，不是桌面壳；不涉及真窗口与 MSIX 包身份",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="installer",
            kind="installer",
            summary="安装包验收：静默安装（可先装 --from 旧包再升级）、布局、壳→sidecar、内置 runtime 冒烟、覆盖安装、卸载",
            timeout_s=3600,
            accepts_package=True,
            claim=(
                "与 nightly windows-install 同一组检查，在 Lab（非管理员 currentUser 安装、zh-CN、Defender 开）上对"
                "这个具体安装包成立（记录完整才算：缺步骤 / 缺收尾哨兵都不是 passed）；给了 --from 时另证升级后版本为目标版本、"
                "卸载项唯一、两份合成文件标记保留"
            ),
            unverified=(
                "已有的 Tavotto 安装若不是本执行器装的（账本对不上），任务停下且不改动它：不会替你清理未知安装",
                "合成状态只是文件标记：不证明旧版真的使用过那个目录，也不证明项目迁移成功",
                "安装界面那几屏（非 /S）与 SmartScreen 体验不在内",
                "SSH 会话在 session 0：壳能拉起 sidecar 不代表真窗口能显示",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="coexist",
            kind="coexist",
            summary="正式版与测试版并存（ADR 0234）：--package 测试版安装包、--from 正式版安装包；两种先后顺序各装、同开、卸一遍",
            timeout_s=2400,
            accepts_package=True,
            claim=(
                "与 nightly beta-coexist 同一份脚本，在 Lab（非管理员、zh-CN、Defender 开）上对这两个具体安装包成立："
                "两版能同时运行、各写各的数据目录；装 / 开 / 卸其中一版，另一版的文件、正在运行的窗口进程、安装清单与 "
                "tavotto:// 归属都不变，共用授权目录里的文件保留"
            ),
            unverified=(
                "授权只核共用目录里的文件标记，不做真激活",
                "SSH 会话在 session 0：进程能共存不代表真窗口能显示",
                "已有的 Tavotto 安装若不是本执行器装的，任务停下且不改动它",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="e2e-exe",
            kind="e2e-exe",
            summary=(
                "打包产物上的 Playwright e2e：把 CI 的 windows-exe-dist-shard1（冻结 Tavotto.exe + 内置 runtime）解到 Lab、"
                "用被验提交的 web/e2e 在 Lab 上跑（--mode = project；--tests = spec；--shard N/M；--repeat-each）"
            ),
            timeout_s=4 * 3600,
            accepts_package=True,
            accepts_specs=True,
            accepts_shard=True,
            shard_optional=True,
            accepts_repeat=True,
            modes=E2E_PROJECTS,
            claim=(
                "所选 project / spec 在 Lab（zh-CN、GB2312、Defender 开、LongPathsEnabled=0）上对这个具体打包产物的 Playwright 结论：通过 / 失败 / 抖动条数、"
                "失败用例的错误信息与 trace / 截图（取回见 `winlab.py shot --name e2e-failures.zip`）；retries 固定为 0，抖动按失败报"
            ),
            unverified=(
                "不是 Tauri 壳 / WebView2 真窗口（那是 desktop-window）；e2e 打的是冻结 sidecar 的浏览器模式",
                "不带 CI 的 retries=1：CI 上靠重试变绿的用例在这里会报失败，这是有意的（要看抖动）",
                "包与 spec 要同源：报告的 package_commit 与 commit 不同时，差异里的用例结论不可靠",
                "Server 2025 不是 Windows 10 / 11 客户端；Playwright 的 chromium / webkit 不是用户机上的 WebView2",
                "假模型入口只在源码形态：SOURCE_ONLY 的 spec 不列入，与 CI 的 windows-exe-smoke 一致",
            ),
        ),
        Task(
            id="startup-fault",
            kind="startup-fault",
            summary=(
                "冻结包启动故障注入（TVD-3HE6）：把 CI 的 windows-exe-dist-shard1 解到 Lab、拷一份，照壳的样子起 "
                "`Tavotto.exe --desktop-sidecar`，先验原样能起到 serving，再逐个注入故障（--mode：坏 .pyd / 导入中途被结束 / 拒绝加载），"
                "看 sidecar.log 的出错类别标记与退出码"
            ),
            timeout_s=3600,
            accepts_package=True,
            modes=STARTUP_FAULT_MODES,
            claim=(
                "这个具体打包产物在 Lab（zh-CN、Defender 开）上：原样能起到 serving；_lzma.pyd 头坏了 → 标记 dll_load、退出码 1；"
                "导入中途被外部结束 → 没有出错类别标记（壳记 none）、最后阶段 interpreter、退出码 1；本账户被拒绝读取该 .pyd → 标记 dll_load、退出码 1"
            ),
            unverified=(
                "壳（Rust）把标记写进最小诊断包、救援页按类别给出路，不在冻结包上跑：由 cargo test 的单测覆盖，这里按壳的同一条读法从日志算出它会记的值",
                "系统级应用程序控制策略（WDAC / 智能应用控制，os_policy）要改系统配置，不模拟",
                "被结束的时机由轮询日志决定；导入窗口太短、三次都没抓到时这一格记 skipped",
                "Server 2025 不是 Windows 10 / 11 客户端；安全软件的真实拦截方式可能与这三种注入不同",
            ),
        ),
        Task(
            id="desktop-window",
            kind="desktop-window",
            summary="真窗口：装包后在已登录的交互会话里跑 tests/desktop_windows（WebView2 + msedgedriver 附着），与 nightly 同一套用例",
            timeout_s=2400,
            accepts_package=True,
            claim=(
                "tests/desktop_windows 的真窗口用例在 Lab 的交互桌面（非管理员、zh-CN、Defender 开）上对这个安装包的 junit 结论；"
                "任何 skip 都让结论降为 skipped"
            ),
            unverified=(
                "交互会话是自动登录的控制台会话，不是 RDP、不是多显示器 / 高 DPI",
                "键鼠经 CDP 与窗口消息投递，不是真实硬件输入（IME 不覆盖）",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="desktop-hosts",
            kind="desktop-hosts",
            summary="桌面宿主 L2：下载固定版本安装包（核 SHA-256 + Authenticode）、静默装、在交互会话里起出主窗口、卸载",
            timeout_s=2400,
            modes=DESKTOP_HOST_IDS,
            claim=(
                "L2 = 这个固定版本的官方安装包在 Lab（非管理员 currentUser、zh-CN、Defender 开）上静默安装成功，"
                "且在 tavotto-lab 的交互会话里起出了属于安装目录进程的、可见且稳定的主窗口"
            ),
            unverified=(
                "L3+ 要在宿主里登录各自账户、配置 MCP：Lab 没有这些账户，一律 blocked，不推定",
                "主窗口出现 ≠ 能用：首次启动的登录 / 欢迎页之后的界面不在内",
                "海外 CDN 的安装包经 DMIT 下载（用户授权），国内 CDN 直连；下载线路不代表宿主运行时的网络",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="desktop-native",
            kind="desktop-native",
            summary="桌面宿主原生 Agent 首屏探查：装、起、只看不点，记下它要什么账户、有没有自定义模型入口，然后卸载",
            timeout_s=1800,
            modes=DESKTOP_HOST_IDS,
            claim=(
                "宿主自带 Agent 的首屏（不登录、不点、不调模型）：每个 CDP 页面的文字与截图、顶层窗口标题；"
                "按文字判有没有登录要求、有没有自定义模型 / API key 入口"
            ),
            unverified=(
                "只看首屏：登录之后的界面、自定义模型实际能否接国内接口不在内",
                "文字匹配是启发式：判据词表写在 NATIVE_LOGIN_RE / NATIVE_BYOK_RE，截图才是证据",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="desktop-live",
            kind="desktop-live",
            summary="桌面宿主 L3–L5：VS Code 里的 Claude Code 扩展（国内 Anthropic 兼容模型）经 CDP 驱动，调用 Tavotto MCP，改图、导出、重开核对",
            timeout_s=4800,
            needs_model_conf=True,
            modes=DESKTOP_LIVE_MODES,
            claim=(
                "判据与 hosts-live 同一个 judge_live：L3 = 录制器见到 tools/list，且那条 MCP 流量的父进程链里有桌面宿主安装目录下的程序"
                "（不是有人另起了 CLI）；L4 = 有成功的 tools/call；L5 = 改图、导出 PDF、重放一致、全新的宿主进程凭 session_id 恢复同一组修改"
            ),
            unverified=(
                "模型不是 Claude：宿主是真 VS Code + 真 Claude Code 扩展，推理由国内 Anthropic 兼容接口提供（报告写明供应商与模型）",
                "提示词经 CDP 注入输入框并点发送，不是真实键鼠输入（IME 不覆盖）",
                "扩展包经 DMIT 从 Open VSX 下载（用户授权的范围，固定版本与散列），宿主运行时的网络是直连国内模型",
                "只覆盖列出的宿主 × 扩展组合；其它桌面宿主 / 扩展仍是 L2 或 BLOCKED",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="desktop-connect",
            kind="desktop-connect",
            summary="「接入 AI 编辑器」真机验收：装 Tavotto 安装包，在它的设置里真点那一行的「接入」，宿主凭它写的配置连上桌面版自带的 MCP 服务端做到 L5，再点「断开」",
            timeout_s=5400,
            needs_model_conf=True,
            accepts_package=True,
            modes=tuple(CONNECT_CELLS),
            claim=(
                "按钮这一侧：装好的 Tavotto 设置里点「接入」（第一次接入在系统选文件夹框里选项目文件夹）后，宿主读的那几个配置文件里出现"
                "且只多出 tavotto 一条，命令是安装目录里的 tavotto-cli.exe mcp、授权根是选的文件夹（WorkBuddy 另有这一条的信任记录）；"
                "宿主这一侧：L3–L5 与 desktop-live 同一个 judge_live，服务端是桌面版自带的 tavotto-cli mcp；"
                "点「断开」后这些文件与接入前逐键相同"
            ),
            unverified=(
                "录制器在跑宿主的那段时间包在按钮写的命令外面（只换 command / args，env 与位置不动），断开前改回按钮写的原样；"
                "按钮写的那一条本身由逐字核对证明，不是由宿主读它原样证明",
                "提示词与点击经 CDP 投递（不是硬件键鼠，IME 不覆盖）；选文件夹框经窗口消息填写",
                "只覆盖列出的宿主；其余各行（Cursor / VS Code / TRAE / Claude 桌面版 / Codex / Claude Code）不在这一格",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="env-matrix",
            kind="env-matrix",
            summary="环境矩阵：装包后对每个解释器环境跑 nightly 同款冒烟（内置 / 官方 CPython / uv 3.10·3.12·3.14 / conda / 中文空格路径 venv）",
            timeout_s=5400,
            accepts_package=True,
            claim=(
                "每条腿：装好的 sidecar 在中文 + 空格的项目路径下渲染导出成功，且渲染解释器来源与期望一致"
                "（不指定 → bundled 并带全科学栈；TAVOTTO_WORKER_PYTHON 指定 → env_override 压过内置）"
            ),
            unverified=(
                "uv 装的是 python-build-standalone，不是 python.org 安装器（只有 3.13 是官方安装器）",
                "不覆盖 Microsoft Store Python、pyenv-win、企业代理 / 证书拦截环境",
                "项目自带 .venv 的自动采用（project_venv）不在本任务",
            ),
        ),
        Task(
            id="corpus",
            kind="corpus",
            summary="脚本语料：CompatBench（scripts/ci/compat_matrix.py）在 Lab 上跑——smoke 与 CI compat-smoke 同口径，all 跑全部 case",
            timeout_s=5400,
            modes=("smoke", "all"),
            claim="经评审的 CompatBench 语料在真 Windows（cp936、非管理员、Defender 开）上的结论；不比像素保真度",
            unverified=(
                "只跑仓库里经评审的语料，不跑用户提交的脚本（那要一次性隔离环境）",
                "--no-fidelity：不比像素基线",
            ),
        ),
        Task(
            id="page-shot",
            kind="page-shot",
            summary="页面截图：用 Lab 自带的 Edge（与 WebView2 同一 Chromium 内核）无头打开仓库里登记的静态页并截图（--mode 选页）",
            timeout_s=300,
            needs_venv=False,
            modes=tuple(SHOT_PAGES),
            claim="这一页在 Lab 的 Windows 字体与 Edge 文字回退下画出来的样子（evidence\\page.png，用 `winlab.py shot` 取回）",
            unverified=(
                "Edge 浏览器不是 WebView2：内核与字体回退相同，但版本号可能不同",
                "只是一张静态页，不是 Tavotto 真窗口；页面里的字体栈要与产品保持一致（tests/test_winlab.py 看护）",
                "Server 2025 的字体集不等于 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="app-shot",
            kind="app-shot",
            summary="应用截图：在 Lab 上起真实引擎 + 前端（浏览器模式，Lab 自带 Edge 无头），走到登记的界面并各截一张 PNG（--mode 选场景或 all）",
            timeout_s=3600,
            modes=APP_SHOT_MODES,
            accepts_package=True,
            package_optional=True,
            claim=(
                "被验提交的真实引擎与真实前端，在 Lab 的 Windows 字体与 Edge 文字回退下、对仓库里手写的合成数据夹具，走到登记的界面的样子"
                "（evidence\\app-shot\\<场景>-<浅|深>.png，用 `winlab.py shot --name` 逐张取回；`ql-*` 是一键排版面板在 100% 与 150% 缩放下"
                "从打开到撤销的一遍，带每步用时、候选清单与页面报错，组件由产品自己的安装代码装上）；每个场景的状态按量到的事实写：captured / unavailable（该提交没有这个功能）/ failed（停在哪一步）"
            ),
            unverified=(
                "Edge 无头浏览器页面，不是 WebView2、不是桌面壳窗口（没有标题栏、没有 Tauri 壳行为、没有原生文件对话框）；视口固定 1440x900、缩放 100%（`ql-*` 另走一遍 1280x720 @150%，是浏览器仿真，不是系统缩放）",
                "`ql-*`：授权服务与组件下载点是本机回环假服务，组件是 --package 送来的测试通道包，不是线上正式包；只有浅色",
                "会话认证关（与 e2e 同口径，仅本机回环、一次性端口）；遥测 / 更新检查 / 期刊同步 / 联系作者全关",
                "不连接任何 AI、不调用任何模型：data-ai-menu 用一次性配置里的假 Key 连接，菜单只读本地配置，任务只开抽屉与菜单、不打开数据文件，监听那个回环端口核实零连接",
                "feedback-dialog 只打开发送窗口，不点「发送」；诊断上传地址是本任务监听着的回环端口，核实零连接",
                "只用 tests/winlab_app/ 下手写的合成数据；截图不含任何真实用户数据，也不代表真实用户项目的图",
                "浅 / 深色靠浏览器的 prefers-color-scheme 仿真，不是 Windows 的系统主题切换",
                "前端由本任务在 Lab 上现构建（pnpm 直连国内镜像）：构建失败是 environment_unavailable / failed，不是通过",
                "Server 2025 的字体集不等于 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="hosts-live",
            kind="hosts-live",
            summary="AI 宿主 L4/L5：真 Claude Code（国内 Anthropic 兼容模型）调用 Tavotto MCP，改图、导出、重开核对",
            timeout_s=2400,
            needs_model_conf=True,
            modes=tuple(LIVE_HOST_IDS),
            claim=(
                "L4 = 真 Claude Code CLI 在 Lab 上执行了 Tavotto MCP 工具调用并拿到成功结果；"
                "L5 = 同一张真实 matplotlib 图经宿主打开、改线宽与图例、导出 PDF、重放校验，"
                "再由一个全新的宿主进程重新打开并读到同一组修改；PDF 与每一步结果由执行器独立核对"
            ),
            unverified=(
                "模型不是 Claude：宿主是真 Claude Code，推理由国内 Anthropic 兼容接口提供（报告写明供应商与模型）",
                "Lab 在中国大陆：Anthropic / OpenAI 的真实模型调用按服务商地区政策不在这里做",
                "只覆盖 CLI 宿主，不覆盖桌面版 / IDE / 插件安装路径",
                "模型行为有随机性：一次通过不代表每次都会这样调用工具",
            ),
        ),
        Task(
            id="convert-live",
            kind="convert-live",
            summary="转换真模型复现：Tavotto 真实的 R→Python 转换（POST /api/ai/convert、真 Codex、DeepSeek）在 Windows 路径场景下的结果与耗时",
            timeout_s=CONVERT_MAX_RUNS * (CONVERT_TIMEOUT_CEIL_S + 180) + 1800,
            needs_model_conf=True,
            networks=("direct",),
            modes=CONVERT_MODES,
            claim=(
                "产品真实转换路径（引擎 + 候选工作区 + 真 CodexAgent.build_command + 真 Codex CLI）在 Lab（zh-CN、cp936、"
                "非管理员、LongPathsEnabled=0、Defender 开）上，对内置的 R 项目夹具，逐次得到的转换结果、耗时、Codex 事件流、"
                "工作区最终文件清单与 token 用量；超时与「正常退出却缺目标文件」按产品自己的判定如实记录"
            ),
            unverified=(
                "模型不是产品默认的：Codex CLI 是真的，推理由 DeepSeek 的 OpenAI 兼容 Responses 接口提供，行为与官方模型不同；Lab 在中国大陆，Anthropic / OpenAI 官方模型的调用按服务商地区政策不在这里做",
                "不经产品的连接配置界面：用 CODEX_HOME 的 env_key 引用密钥，绕过了 ai_providers 的第三方接口记录（为了密钥不落盘）",
                "Codex CLI 用 npm 最新版（与 hosts-live 共用缓存前缀，不钉版本；报告写明版本）",
                "用 Flask test client 调接口，不经桌面壳 / WebView / sidecar 进程边界",
                "R 项目是内置的小夹具，不是用户的真实项目；Lab 没装 R，转换不运行 R（产品本来也不运行）",
                "模型行为有随机性：一次不复现不代表没有问题；每次真实调用要花费用",
            ),
        ),
        Task(
            id="fix-compat",
            kind="fix-compat",
            summary="兼容性修复评测（scripts/eval/fix_compat）：baseline = 不修只判；A = Tavotto 内置 AI 修复（DeepSeek）；可选 --tests 题库条目 id 只跑子集",
            timeout_s=FIX_COMPAT_TIMEOUT_S,
            needs_model_conf=True,
            model_conf_modes=FIX_COMPAT_MODEL_MODES,
            accepts_items=True,
            modes=FIX_COMPAT_MODES,
            claim=(
                "对内置合成题库，真 sidecar（桌面来源）在 Lab（zh-CN、cp936、非管理员、Defender 开、LongPathsEnabled=0）上：先对每题跑一次"
                "未修前的准备会话（baseline），A 模式再叫 Tavotto 内置 AI 修复，并用判分口径（原脚本再跑一遍 completed 且出图、原文件字节不变）"
                "逐题记录成败与轨迹；脚本兼容题每题 1 次、环境题每题 3 次。题库里的成败是数据，不是本任务的通过判据——"
                "本任务 passed = 评测跑完且汇总报告生成"
            ),
            unverified=(
                "题库全是合成脚本，不是用户的真实项目；成败不等于真实用户的修复率",
                "模型只有 DeepSeek（deepseek/deepseek-flash，经 Tavotto 内置连接）；Lab 在中国大陆，Anthropic / OpenAI 官方模型的调用按服务商地区政策不在这里做",
                "没有 B（opencode + MCP）与 C（Codex）组：这两组要联网编码 agent，不在 Lab 上跑",
                "网络直连（国内镜像）；环境题装 matplotlib 等包走清华镜像，不经代理",
                "模型行为有随机性：每题 1 或 3 次不是稳定性结论；A 每次要花费用",
                "Server 2025 不是 Windows 10 / 11 客户端",
            ),
        ),
        Task(
            id="render-bench",
            kind="render-bench",
            summary="渲染测量（只读）：池上限轮转（2/3/4/6 张图 × 20 轮）+ 冷启动分解（含解释器入口 / 导入耗时），项目路径与解释器按 --mode 选",
            timeout_s=RENDER_BENCH_TIMEOUT_S,
            modes=RENDER_BENCH_MODES,
            claim=(
                "Tavotto 后端（Python 池控制面）在 Lab（zh-CN、cp936、非管理员、Defender 开）上，对内置的 6 张最简 matplotlib 图："
                "轮流渲染时每次的 server_ms / wall_ms、是否冷启动、app.log 里 LRU 淘汰次数的中位数与 P90；"
                "同一张图冷启动 5 次的各段计时（worker_get_ms / script_build_ms / script_exec_ms …）；"
                '渲染解释器 `-c "import sys"` 与 `import numpy, matplotlib` 的耗时'
            ),
            unverified=(
                "只测 Python 池控制面：Lab 上没有 tavotto-workerd 二进制时 workerd 控制面记为 skipped",
                "6 张图是最简夹具，不是用户的脚本；冷启动里没有项目自带的重依赖",
                "不经安装包 / 冻结 sidecar / 桌面壳；后端是 Lab venv 的源码态，渲染解释器默认由产品自己选",
                "cold-store* 需要 perf-fixtures 装好别名入口的 Python（含 numpy / matplotlib）；cold-*drive-p 需要 perf-fixtures 建好的 P: 盘；它们都不等于用户机器上的微软商店版 Python 3.11 与真实 U 盘（别名机制相同、运行时与盘速不同）",
                "Defender 实时扫描的影响包含在数字里，本任务不关它",
            ),
        ),
    )
}


PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.exe$")
#: 高级版组件包（pro-smoke）：私有仓库发布的 Windows zip，同样只认 cache\\packages\\ 里带 .sha256 的
PRO_PACKAGE_RE = re.compile(r"^tavotto-pro-[0-9A-Za-z][0-9A-Za-z._+-]{0,31}-windows-x64\.zip$")


def package_path(lab: Lab, name: str) -> tuple[Path | None, str | None]:
    """安装包只认 cache\\packages\\ 下名字合规、带 .sha256 且散列吻合的文件（Mac 端核过、经管理员送进来的）。"""
    if not (
        PACKAGE_NAME_RE.fullmatch(name)
        or PRO_PACKAGE_RE.fullmatch(name)
        or E2E_PACKAGE_RE.fullmatch(name)
    ):
        return None, f"bad package name {name!r}"
    p = lab.cache / "packages" / name
    want = lab.cache / "packages" / f"{name}.sha256"
    if not p.is_file() or not want.is_file():
        return None, f"package {name} not staged"
    got = hashlib.sha256(p.read_bytes()).hexdigest()
    if got != want.read_text(encoding="ascii").strip().lower():
        return None, f"package {name} sha256 mismatch"
    return p, None


def wants_model_conf(task: Task, mode: str | None) -> bool:
    """这次运行要不要一次性模型凭据：Mac 端（要不要先读本机 key 文件）与 Lab 端（要不要读 stdin）共用这一份判断。"""
    if not task.needs_model_conf:
        return False
    if task.model_conf_modes:
        return (mode or task.modes[0]) in task.model_conf_modes
    return mode not in DESKTOP_LIVE_ACCOUNT_MODEL_MODES


def validate_test_args(
    task: Task,
    tests: list[str],
    shard: str | None,
    network: str,
    package: str | None = None,
    frm: str | None = None,
    mode: str | None = None,
    repeat: int | None = None,
) -> str | None:
    """返回错误文本；None = 合法。所有参数都可审计：没有透传通道。"""
    if mode and mode not in task.modes:
        return f"task {task.id} does not accept --mode {mode} (allowed: {', '.join(task.modes) or 'none'})"
    if (package or frm) and not task.accepts_package:
        return f"task {task.id} does not accept --package / --from"
    if task.accepts_package and not package and not task.package_optional:
        return f"task {task.id} requires --package"
    if task.kind == "coexist" and not frm:
        return f"task {task.id} requires --from (the stable installer)"
    if (
        package
        and task.kind == "app-shot"
        and (mode or task.modes[0]) not in APP_SHOT_PACKAGE_MODES
    ):
        return (
            f"task {task.id} takes --package only with --mode {' | '.join(APP_SHOT_PACKAGE_MODES)}"
        )
    if frm and task.kind in ("pro-smoke", "pro-license-smoke", "app-shot"):
        return f"task {task.id} does not accept --from"
    pattern = (
        PRO_PACKAGE_RE
        if task.kind in ("pro-smoke", "app-shot")
        else E2E_PACKAGE_RE
        if task.kind in FROZEN_PACKAGE_KINDS
        else PACKAGE_NAME_RE
    )
    if task.kind in FROZEN_PACKAGE_KINDS and frm:
        return f"task {task.id} does not accept --from"
    if repeat is not None and not task.accepts_repeat:
        return f"task {task.id} does not accept --repeat-each"
    if task.accepts_repeat and repeat is not None and not (1 <= repeat <= E2E_MAX_REPEAT):
        return f"--repeat-each must be 1..{E2E_MAX_REPEAT}"
    for name in (package, frm):
        if name and not pattern.fullmatch(name):
            return f"bad package name {name!r}"
    allowed = TASKS["network"].networks if task.kind == "network" else task.networks
    if network not in allowed:
        return f"task {task.id} does not accept network={network} (allowed: {', '.join(allowed)})"
    if task.accepts_items:
        # --tests 在这里是题库条目 id（可选）：只收 corpus 键的形状，不收 pytest 选择器
        if len(tests) > MAX_SELECTORS or len(set(tests)) != len(tests):
            return f"at most {MAX_SELECTORS} distinct --tests item ids"
        for item_id in tests:
            if not FIX_COMPAT_ITEM_RE.fullmatch(item_id):
                return f"bad item id {item_id!r}"
        tests = []
    if task.accepts_specs:
        if len(tests) > E2E_MAX_SPECS or len(set(tests)) != len(tests):
            return f"at most {E2E_MAX_SPECS} distinct --tests spec names"
        for spec in tests:
            if not E2E_SPEC_RE.fullmatch(spec):
                return f"bad spec name {spec!r} (expected <name>.spec.ts)"
        tests = []
    if tests and not task.accepts_tests:
        return f"task {task.id} does not accept --tests"
    if shard and not task.accepts_shard:
        return f"task {task.id} does not accept --shard"
    if task.accepts_tests and not tests:
        return f"task {task.id} requires --tests"
    if task.accepts_shard and not shard and not task.shard_optional:
        return f"task {task.id} requires --shard N/M"
    if len(tests) > MAX_SELECTORS:
        return f"at most {MAX_SELECTORS} --tests selectors"
    for sel in tests:
        if not TEST_SELECTOR_RE.fullmatch(sel) or ".." in sel.split("::")[0].split("/"):
            return f"bad test selector {sel!r}"
    if shard:
        m = SHARD_RE.fullmatch(shard)
        if not m or not (1 <= int(m.group(1)) <= int(m.group(2))):
            return f"bad shard {shard!r}"
    return None


# ----------------------------------------------------------------------------- 路径安全
def _is_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return stat.S_ISLNK(st.st_mode) or bool(
        attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def safe_remove_child(parent: Path, name: str) -> bool:
    """删 `parent` 下名为 `name` 的 run 目录。不靠字符串前缀判断：

    - 名字必须是 run id 形状（无分隔符、无 `..`、无盘符）；
    - `parent` 自身与目标都不许是符号链接 / junction；规范化后目标的父目录必须**就是** `parent`；
    - 递归删除时遇到链接 / junction 只删链接本身，绝不跟进去（防止跳出工作区）。
    """
    if not RUN_ID_RE.fullmatch(name):
        return False
    if _is_reparse(parent):
        return False
    target = parent / name
    if not target.exists() and not _is_reparse(target):
        return False
    if _is_reparse(target):
        _unlink_link(target)
        return True
    if os.path.normcase(os.path.realpath(target.parent)) != os.path.normcase(
        os.path.realpath(parent)
    ):
        return False
    _rmtree_no_follow(target)
    return True


def _unlink_link(p: Path) -> None:
    try:
        os.unlink(p)
    except (IsADirectoryError, PermissionError, OSError):
        os.rmdir(p)  # Windows 上目录 junction / 目录符号链接要用 rmdir 删链接本身


def _rmtree_no_follow(top: Path) -> None:
    for entry in os.scandir(top):
        p = Path(entry.path)
        if _is_reparse(p):
            _unlink_link(p)
        elif entry.is_dir(follow_symlinks=False):
            _rmtree_no_follow(p)
        else:
            with contextlib.suppress(OSError):
                os.chmod(p, stat.S_IWRITE)
            os.unlink(p)
    os.rmdir(top)


# ----------------------------------------------------------------------------- 进程树与资源
_JOB_MEMORY_LIMIT = 6 * 1024**3  # 8 GB 机器：给系统和 sshd 留 2 GB


class ProcessTree:
    """一次任务的全部子孙进程。Windows 用 Job Object（KILL_ON_JOB_CLOSE + 内存上限），
    子进程在挂进 Job 之前保持挂起，孙进程逃不出去；其它平台用进程组（单测用）。"""

    def __init__(self, argv: list[str], *, cwd: Path, env: dict, stdout, stderr, stdin=None):
        self._job = None
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k32 = k32
            job = k32.CreateJobObjectW(None, None)
            if not job:
                raise OSError(ctypes.get_last_error(), "CreateJobObject")

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    (n, ctypes.c_ulonglong)
                    for n in (
                        "ReadOperationCount",
                        "WriteOperationCount",
                        "OtherOperationCount",
                        "ReadTransferCount",
                        "WriteTransferCount",
                        "OtherTransferCount",
                    )
                ]

            class BASIC(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class EXTENDED(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", BASIC),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = EXTENDED()
            info.BasicLimitInformation.LimitFlags = 0x2000 | 0x200  # KILL_ON_JOB_CLOSE | JOB_MEMORY
            info.JobMemoryLimit = _JOB_MEMORY_LIMIT
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise OSError(ctypes.get_last_error(), "SetInformationJobObject")
            self._job = job
            flags = 0x00000004 | subprocess.CREATE_NEW_PROCESS_GROUP  # CREATE_SUSPENDED
            self.proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdout=stdout,
                stderr=stderr,
                stdin=stdin if stdin is not None else subprocess.DEVNULL,
                creationflags=flags,
            )
            if not k32.AssignProcessToJobObject(job, int(self.proc._handle)):  # noqa: SLF001
                err = ctypes.get_last_error()
                self.proc.kill()
                raise OSError(err, "AssignProcessToJobObject")
            ntdll = ctypes.WinDLL("ntdll")
            ntdll.NtResumeProcess(int(self.proc._handle))  # noqa: SLF001
        else:
            self.proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdout=stdout,
                stderr=stderr,
                stdin=stdin if stdin is not None else subprocess.DEVNULL,
                start_new_session=True,
            )

    def wait(self, timeout: float) -> tuple[int | None, bool]:
        try:
            return self.proc.wait(timeout=max(timeout, 1)), False
        except subprocess.TimeoutExpired:
            self.kill_all()
            self.proc.wait()
            return None, True

    def kill_all(self) -> None:
        if self._job is not None:
            self._k32.TerminateJobObject(self._job, 1)
        else:
            import signal

            with contextlib.suppress(OSError):
                os.killpg(self.proc.pid, signal.SIGKILL)

    def close(self) -> None:
        """任务结束：哪怕主进程已正常退出，留下的孙进程也随 Job 关闭一起结束。"""
        if self._job is not None:
            self._k32.TerminateJobObject(self._job, 0)
            self._k32.CloseHandle(self._job)
            self._job = None


# ----------------------------------------------------------------------------- 工作区
@dataclass
class Lab:
    root: Path = DEFAULT_ROOT

    @property
    def repo(self) -> Path:
        return self.root / "repo"

    @property
    def runs(self) -> Path:
        return self.root / "runs"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def lock_path(self) -> Path:
        return self.state / "job.lock"

    def venv_python(self) -> Path:
        return self.cache / "venvs" / "py313" / "Scripts" / "python.exe"

    @property
    def fonts(self) -> Path:
        return self.cache / "fonts"


def _pid_alive(pid: int) -> bool:
    """Windows 用 OpenProcess + GetExitCodeProcess（STILL_ACTIVE=259），不解析 tasklist 的本地化输出：
    10-24 在 Lab 上实测，基于 tasklist / taskkill 的判定把一个还在跑的任务判成已退出，锁被删掉、第二个任务并行起跑。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        return _pid_alive_nt(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _pid_alive_nt(pid: int) -> bool:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        # 拒绝访问 = 进程在但不归我们：当作活着，绝不据此删锁
        return ctypes.get_last_error() == 5
    try:
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        return bool(ok) and code.value == 259
    finally:
        k32.CloseHandle(h)


def _terminate(pid: int) -> None:
    if os.name == "nt":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x0001 | 0x1000, False, pid)  # PROCESS_TERMINATE | QUERY_LIMITED
        if h:
            try:
                k32.TerminateProcess(h, 1)
            finally:
                k32.CloseHandle(h)
        return
    import signal

    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


#: 锁文件读不出持有者记录时，mtime 在这个秒数内就视为「正被写入的活锁」，不能当陈旧锁回收。
LOCK_GRACE_S = 30


@contextlib.contextmanager
def job_lock(lab: Lab, run_id: str, task: str):
    """同一时刻只有一个任务（4 核 8 GB；也保证 DMIT 上最多一个联网测试）。
    记录先完整写进同目录临时文件，再用硬链接（原子、目标已存在则失败）发布成 job.lock：
    别的进程要么看不到锁，要么看到完整记录，不会读到写了一半的空文件。"""
    lab.state.mkdir(parents=True, exist_ok=True)
    record = {"pid": os.getpid(), "run_id": run_id, "task": task, "started": iso_now()}
    tmp = lab.lock_path.with_name(f"{lab.lock_path.name}.{os.getpid()}.{run_id}.tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    try:
        for _ in range(2):
            try:
                os.link(tmp, lab.lock_path)
            except FileExistsError:
                holder = read_lock(lab)
                if holder is None:
                    if not lab.lock_path.exists():
                        continue  # 读的当口锁被释放了：重试发布
                    if lock_is_fresh(lab):
                        raise LabBusy({}) from None  # 读不出记录但刚写过：不能当持有者已退出
                elif not _pid_alive(int(holder.get("pid", 0))):
                    pass  # 持有者已不在：陈旧锁
                else:
                    raise LabBusy(holder) from None
                if not _reclaim_stale(lab, holder):
                    raise LabBusy(read_lock(lab) or {}) from None
                continue
            break
        else:
            raise LabBusy(read_lock(lab) or {})
    finally:
        tmp.unlink(missing_ok=True)
    try:
        yield
    finally:
        # 只删自己的锁：持有者判定一旦出错、别的任务已经接手，不能把它的锁一起带走
        if (read_lock(lab) or {}).get("run_id") == run_id:
            lab.lock_path.unlink(missing_ok=True)


def _reclaim_stale(lab: Lab, judged: dict | None) -> bool:
    """回收陈旧锁：不 `unlink`（两个回收者同时判陈旧时，后删的那个会删掉先到者刚发布的新锁），而是原子改名成
    唯一的墓碑——只有一个回收者改得走；再核墓碑里就是刚才判陈旧的那份记录，不是就放回原处并报忙。"""
    tomb = lab.lock_path.with_name(
        f"{lab.lock_path.name}.{os.getpid()}.{secrets.token_hex(4)}.stale"
    )
    try:
        os.rename(lab.lock_path, tomb)
    except FileNotFoundError:
        return True  # 别人已经回收了：重试发布
    except OSError:
        return False
    try:
        got = json.loads(tomb.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    if got != judged:
        with contextlib.suppress(OSError):
            os.link(tomb, lab.lock_path)  # 改走的是别人刚发布的新锁：放回去
        tomb.unlink(missing_ok=True)
        return False
    tomb.unlink(missing_ok=True)
    return True


class LabBusy(Exception):
    pass


def read_lock(lab: Lab) -> dict | None:
    try:
        rec = json.loads(lab.lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def lock_is_fresh(lab: Lab) -> bool:
    """锁文件存在、但读不出持有者记录，且 mtime 在宽限期内：当作正被写入的活锁。"""
    try:
        age = time.time() - lab.lock_path.stat().st_mtime
    except OSError:
        return False
    return age < LOCK_GRACE_S


# ----------------------------------------------------------------------------- 环境事实
def _reg_dword(path: str, name: str):
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def windows_facts() -> dict:
    import locale
    import platform

    facts = {
        "platform": platform.platform(),
        "windows_build": platform.version(),
        "python": platform.python_version(),
        "ansi_codepage": locale.getpreferredencoding(False),
        "long_paths_enabled": _reg_dword(
            r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled"
        ),
        "pythonutf8": os.environ.get("PYTHONUTF8", "unset"),
        "user": os.environ.get("USERNAME", ""),
        "is_admin": _is_admin(),
    }
    return facts


def _is_admin() -> bool | None:
    if os.name != "nt":
        return None
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _tool_version(argv: list[str]) -> str | None:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=30, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    line = (out.stdout or out.stderr).strip().splitlines()
    return line[0] if out.returncode == 0 and line else None


def proxy_listeners() -> dict:
    """每个代理端口：回环上能否连上；以及非回环地址上**连不上**（不能对外监听）。"""
    out = {}
    for mode, port in PROXY_PORTS.items():
        out[mode] = {"port": port, "loopback_open": _tcp_open("127.0.0.1", port)}
        try:
            lan = socket.gethostbyname(socket.gethostname())
        except OSError:
            lan = None
        out[mode]["non_loopback_open"] = (
            _tcp_open(lan, port) if lan and not lan.startswith("127.") else None
        )
    return out


def _tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ----------------------------------------------------------------------------- 网络探测
def _opener(mode: str, ca_pem: str | None = None, cafile: str | None = None):
    if mode == "direct":
        handler = urllib.request.ProxyHandler({})
    else:
        url = f"http://127.0.0.1:{PROXY_PORTS[mode]}"
        handler = urllib.request.ProxyHandler({"http": url, "https": url})
    ctx = ssl.create_default_context()  # 完整证书校验；绝不关
    if cafile:  # venv 里 certifi 的 CA 包（只用于固定散列下载这一条路径）
        ctx.load_verify_locations(cafile=cafile)
    if ca_pem:  # 只多信一个钉死散列的根证书（见 STARFIELD_ROOT_G2_*），不是放宽校验
        ctx.load_verify_locations(cadata=ca_pem)
    return urllib.request.build_opener(handler, urllib.request.HTTPSHandler(context=ctx))


def _timed_request(opener, url: str, method: str = "GET", timeout: float = 15.0) -> dict:
    t0 = time.monotonic()
    req = urllib.request.Request(
        url, method=method, headers={"User-Agent": "tavotto-winlab-probe/1"}
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            ttfb = time.monotonic() - t0
            r.read(256)
            return {"ok": True, "status": r.status, "ttfb_ms": round(ttfb * 1000)}
    except urllib.error.HTTPError as e:  # 4xx/5xx 说明 TLS 与链路是通的
        return {"ok": True, "status": e.code, "ttfb_ms": round((time.monotonic() - t0) * 1000)}
    except ssl.SSLCertVerificationError as e:
        return {"ok": False, "error": "tls_verify_failed", "detail": e.verify_message}
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        reason = getattr(e, "reason", e)
        return {
            "ok": False,
            "error": type(reason).__name__,
            "ms": round((time.monotonic() - t0) * 1000),
        }


def egress_digest(mode: str) -> dict:
    r = _timed_request(_opener(mode), EGRESS_URL)
    if not r.get("ok") or r.get("status") != 200:
        return {"ok": False, **r}
    # 再取一次正文（_timed_request 只读了前 256 字节，IP 足够短）
    try:
        with _opener(mode).open(EGRESS_URL, timeout=15) as resp:
            ip = resp.read(64).decode("ascii", "replace").strip()
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "error": type(e).__name__}
    return {"ok": True, "sha256": hashlib.sha256(ip.encode()).hexdigest(), "ttfb_ms": r["ttfb_ms"]}


def _stream_probe(mode: str) -> dict:
    """长连接 / 分块到达：服务端 4 s 内滴 8 字节，看是否逐块收到而不是一次性或中断。"""
    t0 = time.monotonic()
    try:
        with _opener(mode).open(STREAM_URL, timeout=20) as r:
            arrivals = []
            while True:
                b = r.read(1)
                if not b:
                    break
                arrivals.append(round((time.monotonic() - t0) * 1000))
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "error": type(getattr(e, "reason", e)).__name__}
    spread = (arrivals[-1] - arrivals[0]) if len(arrivals) > 1 else 0
    return {
        "ok": len(arrivals) == 8 and spread >= 2000,
        "chunks": len(arrivals),
        "spread_ms": spread,
    }


def probe_mode(mode: str, expected_egress_sha: str | None) -> dict:
    rec: dict = {"mode": mode}
    if mode != "direct":
        port = PROXY_PORTS[mode]
        if not _tcp_open("127.0.0.1", port):
            # 不探测、不回落：代理入口不在 = 这个模式环境不可用
            rec.update(result="environment_unavailable", reason=f"127.0.0.1:{port} not listening")
            return rec
    eg = egress_digest(mode)
    rec["egress"] = {k: v for k, v in eg.items() if k != "sha256"}
    if mode != "direct":
        if not eg.get("ok"):
            rec.update(result="environment_unavailable", reason="egress check through proxy failed")
            return rec
        if expected_egress_sha is None:
            rec.update(
                result="environment_unavailable", reason="no expected egress digest installed"
            )
            return rec
        rec["egress"]["is_dmit"] = eg["sha256"] == expected_egress_sha
        if not rec["egress"]["is_dmit"]:
            rec.update(result="failed", reason="proxy egress is not the DMIT node")
            return rec
    elif eg.get("ok") and expected_egress_sha:
        rec["egress"]["is_dmit"] = eg["sha256"] == expected_egress_sha
    opener = _opener(mode)
    targets = {}
    for name, url in PROBE_TARGETS:
        samples = [
            _timed_request(opener, url, "HEAD" if "api." not in url else "GET")
            for _ in range(PROBE_SAMPLES)
        ]
        ok = [s for s in samples if s.get("ok")]
        targets[name] = {
            "reachable": f"{len(ok)}/{len(samples)}",
            "status": sorted({s["status"] for s in ok}),
            "ttfb_ms": sorted(s["ttfb_ms"] for s in ok),
            "errors": sorted({s.get("error", "") for s in samples if not s.get("ok")}),
        }
    rec["targets"] = targets
    rec["stream"] = _stream_probe(mode)
    must = PROBE_MUST_REACH[mode]
    problems: list[str] = []
    for name, t in targets.items():
        if "tls_verify_failed" in t["errors"]:
            problems.append(f"{name}: tls_verify_failed")
        if name in must:
            if not t["status"]:
                problems.append(f"{name}: unreachable ({t['reachable']})")
        elif mode == "direct" and (not t["status"] or 403 in t["status"]):
            t["expected_unreachable"] = True
    if PROBE_STREAM_REQUIRED[mode] and not rec["stream"].get("ok"):
        problems.append(f"stream: {rec['stream']}")
    if problems:
        rec.update(result="failed", reason="; ".join(problems))
    else:
        rec["result"] = "passed"
    return rec


def fail_closed_probe() -> dict:
    """代理入口不存在时，请求必须失败，而不是被系统层面悄悄直连。"""
    dead = 7899
    if _tcp_open("127.0.0.1", dead):
        return {"result": "error", "reason": f"port {dead} unexpectedly open"}
    handler = urllib.request.ProxyHandler({"https": f"http://127.0.0.1:{dead}"})
    opener = urllib.request.build_opener(handler)
    r = _timed_request(opener, "https://github.com/", "HEAD", timeout=5)
    return {
        "result": "passed" if not r.get("ok") else "failed",
        "request_ok": r.get("ok"),
        "error": r.get("error"),
    }


# ----------------------------------------------------------------------------- 任务执行
def base_env(lab: Lab) -> dict[str, str]:
    keep = (
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERNAME",
        "USERDOMAIN",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "HOMEDRIVE",
        "HOMEPATH",
        "PUBLIC",
        "ALLUSERSPROFILE",
    )
    env = {k: os.environ[k] for k in os.environ if k.upper() in keep}
    env["PATH"] = os.pathsep.join(
        [
            str(lab.venv_python().parent),
            r"C:\Program Files\Git\cmd",
            NODE_DIR,
            str(lab.cache / "npm-global"),
            r"C:\Windows\System32",
            r"C:\Windows",
            r"C:\Windows\System32\WindowsPowerShell\v1.0",
        ]
    )
    env["TAVOTTO_NO_TELEMETRY"] = "1"
    # repo\ 由管理员初始化时建、属主是 Administrators：tavotto-lab 的 git 会以「可疑属主」拒认它。
    # 用命令行级（受保护）配置只信任这一个目录，不改任何全局配置
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "safe.directory"
    env["GIT_CONFIG_VALUE_0"] = lab.repo.as_posix()
    # 不设 PYTHONDONTWRITEBYTECODE：CI 不设、用户机器也不设；需要「不留 .pyc」的验证器在自己的子进程里设。
    # 写字节码缓存还省掉每个子进程的重复编译（Defender 会扫描每个读到的源文件）。
    env["TAVOTTO_FONTS_DIR"] = str(lab.fonts)
    env["PIP_INDEX_URL"] = PIP_INDEX
    env["npm_config_registry"] = NPM_REGISTRY
    # 不设 PYTHONUTF8：Lab 的价值之一就是在用户默认的 ANSI 代码页（GB2312）下跑
    return env


def junit_failures(junit: Path, lab_root: Path, limit: int = 60) -> list[dict]:
    """失败 / 错误用例的名字与首行信息（截 200 字）；Lab 根路径换成 `<lab>`，报告不带本机绝对路径。"""
    import xml.etree.ElementTree as ET

    try:
        root = ET.parse(junit).getroot()
    except (OSError, ET.ParseError):
        return []
    out = []
    roots = {str(lab_root), str(lab_root).replace("\\", "\\\\"), lab_root.as_posix()}
    for case in root.iter("testcase"):
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is None:
            continue
        msg = " ".join((bad.get("message") or bad.text or "").split())
        for r in roots:
            msg = msg.replace(r, "<lab>")
        out.append(
            {
                "test": f"{case.get('classname', '')}::{case.get('name', '')}",
                "kind": bad.tag,
                "message": msg[:200],
            }
        )
        if len(out) >= limit:
            break
    return out


def run_pytest_task(
    lab: Lab, task: Task, run_dir: Path, tests: list[str], shard: str | None, env: dict
) -> dict:
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    sel = list(task.tests) or tests
    missing = [s for s in sel if not (lab.repo / s.split("::")[0]).exists()]
    if missing:
        return {"result": "not_run", "summary": f"registered tests missing in checkout: {missing}"}
    junit = run_dir / "evidence" / "junit.xml"
    argv = [
        str(py),
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "--durations=50",
        "-rs",
        "-vv",
        f"--junitxml={junit}",
        "-o",
        "junit_family=xunit2",
    ]
    if shard:
        argv.append(f"--shard={shard}")
    argv += sel
    work = run_dir / "work"
    env = dict(env)
    env.update(
        {
            # 不设 TAVOTTO_DATA_DIR / MPLCONFIGDIR：与 CI 同口径，用例的隔离由 tests/conftest.py 自己做
            "TAVOTTO_CI_STATE_ROOT": str(work / "ci-state"),
            "TEMP": str(work / "tmp"),
            "TMP": str(work / "tmp"),
            "PYTHONPATH": str(lab.repo / "src"),
            # 与 CI 同一只挂死看门狗（tests/support/hang_watchdog.py）：单条超 900 s 就点名失败，不是整片跑满
            "TAVOTTO_TEST_HANG_SECONDS": "900",
        }
    )
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    step = _run_logged(argv, lab.repo, env, run_dir / "evidence" / "pytest", task.timeout_s)
    if step.get("timed_out"):
        return {"result": "error", "summary": f"timed out after {task.timeout_s}s", "step": step}
    if step.get("spawn_error"):
        return {"result": "environment_unavailable", "summary": step["spawn_error"], "step": step}
    result, summary, counts = av.judge_pytest(step, junit)
    return {
        "result": result,
        "summary": summary,
        "counts": counts,
        "step": step,
        "failures": junit_failures(junit, lab.root),
    }


def _run_logged(
    argv: list[str],
    cwd: Path,
    env: dict,
    prefix: Path,
    timeout: float,
    stdin_data: bytes | None = None,
) -> dict:
    prefix.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with open(f"{prefix}.stdout.log", "wb") as out, open(f"{prefix}.stderr.log", "wb") as err:
        try:
            tree = ProcessTree(
                argv,
                cwd=cwd,
                env=env,
                stdout=out,
                stderr=err,
                stdin=subprocess.PIPE if stdin_data is not None else None,
            )
        except OSError as exc:
            err.write(f"{type(exc).__name__}: {exc}\n".encode("utf-8", "replace"))
            return {
                "exit_code": None,
                "timed_out": False,
                "duration_s": 0.0,
                "spawn_error": type(exc).__name__,
            }
        _ACTIVE.append(tree)
        try:
            if stdin_data is not None:
                tree.proc.stdin.write(stdin_data)
                tree.proc.stdin.close()
            rc, timed_out = tree.wait(timeout)
        finally:
            tree.close()
            _ACTIVE.remove(tree)
    return {"exit_code": rc, "timed_out": timed_out, "duration_s": round(time.monotonic() - t0, 3)}


_ACTIVE: list[ProcessTree] = []


def run_network_task(lab: Lab, modes: list[str]) -> dict:
    expected = None
    with contextlib.suppress(OSError):
        expected = (lab.state / "proxy-egress.sha256").read_text(encoding="ascii").strip() or None
    records = [probe_mode(m, expected) for m in modes]
    fc = fail_closed_probe()
    results = [r["result"] for r in records] + [fc["result"]]
    overall = av.aggregate(results)
    return {
        "result": overall,
        "summary": ", ".join(f"{r['mode']}={r['result']}" for r in records),
        "modes": records,
        "fail_closed": fc,
        "listeners": proxy_listeners(),
    }


#: L2/L3 宿主。包名与版本来自官方 npm 包；装进 Lab 自己的前缀，不碰全局。
HOSTS = (
    {
        "id": "claude-code",
        "npm": "@anthropic-ai/claude-code",
        "bin": "claude.cmd",
        "mcp_list": ["mcp", "list"],
        "config_env": "CLAUDE_CONFIG_DIR",
    },
    {
        "id": "codex-cli",
        "npm": "@openai/codex",
        "bin": "codex.cmd",
        "mcp_list": ["mcp", "list", "--json"],
        "config_env": "CODEX_HOME",
    },
)


def run_hosts_task(lab: Lab, run_dir: Path, env: dict) -> dict:
    prefix = lab.cache / "npm-global"
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    npm = Path(NODE_DIR) / "npm.cmd"
    records = []
    for h in HOSTS:
        rec: dict = {"host": h["id"], "levels": {}}
        ev = run_dir / "evidence" / h["id"]
        inst = _run_logged(
            [
                str(npm),
                "install",
                "-g",
                "--prefix",
                str(prefix),
                h["npm"],
                "--no-fund",
                "--no-audit",
            ],
            lab.root,
            env,
            ev / "npm-install",
            900,
        )
        exe = prefix / h["bin"]
        version = _tool_version([str(exe), "--version"]) if exe.exists() else None
        rec["version"] = version
        rec["levels"]["L2"] = "passed" if inst.get("exit_code") == 0 and version else "failed"
        if rec["levels"]["L2"] != "passed":
            rec["levels"]["L3"] = "not_run"
        else:
            cfg = run_dir / "work" / f"{h['id']}-config"
            cfg.mkdir(parents=True, exist_ok=True)
            henv = dict(env)
            henv[h["config_env"]] = str(cfg)
            server = [str(py), str(lab.repo / "codex-plugin" / "mcp" / "server.py")]
            if h["id"] == "claude-code":
                add = [
                    str(exe),
                    "mcp",
                    "add",
                    "tavotto",
                    "--scope",
                    "user",
                    "--",
                    *server,
                ]
            else:
                add = [str(exe), "mcp", "add", "tavotto", "--", *server]
            _run_logged(add, lab.root, henv, ev / "mcp-add", 120)
            listed = _run_logged([str(exe), *h["mcp_list"]], lab.root, henv, ev / "mcp-list", 180)
            text = Path(f"{ev / 'mcp-list'}.stdout.log").read_text(
                encoding="utf-8", errors="replace"
            )
            if h["id"] == "claude-code":
                # `claude mcp list` 会真正拉起每个 server 做健康检查：这是宿主自己连上 Tavotto
                ok = (
                    listed.get("exit_code") == 0
                    and re.search(r"tavotto:.*(Connected|✓)", text) is not None
                )
                rec["levels"]["L3"] = "passed" if ok else "failed"
            else:
                # codex 的 `mcp list` 只读配置、不连接：只能算 config_tested，不升格为 L3
                ok = listed.get("exit_code") == 0 and '"tavotto"' in text
                rec["levels"]["L3"] = "not_run"
                rec["config_tested"] = ok
        rec["levels"]["L4"] = "environment_unavailable"
        rec["levels"]["L5"] = "environment_unavailable"
        rec["blocked_reason"] = (
            "L4/L5 need an authorized login and real model calls; not granted on the Lab"
        )
        records.append(rec)
    l23 = [v for r in records for k, v in r["levels"].items() if k in ("L2", "L3")]
    return {
        "result": av.aggregate(l23),
        "summary": "; ".join(f"{r['host']} {r['levels']}" for r in records),
        "hosts": records,
    }


#: L5 用的真实科研绘图脚本：两条带误差带的曲线 + 图例，写进 run 自己的项目目录。
LIVE_FIGURE = """import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

t = np.linspace(0, 10, 200)
fig, ax = plt.subplots(figsize=(3.5, 2.6))
for k, label in ((1.0, "control"), (1.6, "treated")):
    y = np.exp(-t / 4) * np.cos(k * t)
    ax.plot(t, y, label=label)
    ax.fill_between(t, y - 0.08, y + 0.08, alpha=0.2)
ax.set_xlabel("time (s)")
ax.set_ylabel("response (a.u.)")
ax.legend(loc="lower right")
fig.savefig("figure.pdf")
"""

LIVE_SESSION_1 = (
    "In this project there is a matplotlib script plot.py that produced figure.pdf. "
    "Use only the tavotto MCP tools. Steps: (1) call tavotto_health; "
    "(2) call tavotto_open_figure on plot.py; (3) with tavotto_apply_overrides set the line width "
    "of the first data line to 3 and move the legend to the upper left (pick gids/props from the "
    "manifest); (4) call tavotto_export with format pdf into the project's out/ folder. The user has "
    "explicitly confirmed exporting even if preflight reports issues, so pass explicit_confirm=true; "
    "(5) call tavotto_verify_replay. Do NOT close the session. "
    "Finish with one line: SESSION <session_id>."
)
#: 第二轮是全新的宿主进程，只拿到第一轮的 session_id：服务端得从会话日志恢复、从零重放同一组修改
LIVE_SESSION_2 = (
    "Use only the tavotto MCP tools. Call tavotto_verify_replay with session_id {sid}, then call "
    "tavotto_close_session with session_id {sid}. Finish with one line: REPLAY <ok field of verify_replay>."
)


DEFAULT_HOST_MODEL = "deepseek-flash"


def _host_model_env(conf: dict) -> dict[str, str]:
    """国内 Anthropic 兼容接口（供应商官方给的 Claude Code 接入变量）+ 关掉 Claude Code 发往 Anthropic 的
    非必要流量：Lab 在中国大陆，不经代理、也不碰海外服务。"""
    model = conf.get("model") or DEFAULT_HOST_MODEL
    return {
        "ANTHROPIC_BASE_URL": conf["base_url"],
        "ANTHROPIC_AUTH_TOKEN": conf["api_key"],
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
        "CLAUDE_CODE_SUBAGENT_MODEL": model,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
    }


def parse_stream(text: str) -> dict:
    """claude `--output-format stream-json` → 工具调用与结果的事实（只取名字、成败、结果文本前 4 KB）。"""
    calls: dict[str, dict] = {}
    order: list[str] = []
    final = ""
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev, dict) else None
        if not isinstance(msg, dict):  # system / result 事件里 message 可以是字符串
            msg = {}
        for block in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
            if block.get("type") == "tool_use":
                calls[block["id"]] = {"name": block.get("name", ""), "input": block.get("input")}
                order.append(block["id"])
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                content = block.get("content")
                if isinstance(content, list):
                    content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
                calls[block["tool_use_id"]].update(
                    is_error=bool(block.get("is_error")), result=str(content)[:4096]
                )
        if isinstance(ev, dict) and ev.get("type") == "result":
            final = str(ev.get("result") or "")
    return {"calls": [calls[i] for i in order], "final": final[:4096]}


def _ok_calls(facts: dict, tool: str) -> list[dict]:
    return [
        c
        for c in facts["calls"]
        if c["name"] == f"mcp__tavotto__{tool}" and c.get("is_error") is False
    ]


SESSION_ID_RE = re.compile(r'"session_id"\s*:\s*"(s-[0-9a-f]{12})"')
_OK_TRUE = re.compile(r'"ok"\s*:\s*true')
_PATCH_HASH_RE = re.compile(r'"patch_hash"\s*:\s*"(sha256:[0-9a-f]+)"')
_ANY_SESSION_ID_RE = re.compile(r'"session_id"\s*:\s*"(s-[0-9a-f]{12})"')


def _first(rx: re.Pattern, text: str) -> str | None:
    m = rx.search(text)
    return m.group(1) if m else None


def opened_session_id(facts: dict) -> str | None:
    """会话 id：open 的结果可能大到被宿主转存成文件（模型只拿到一句提示），所以看所有成功的 Tavotto 结果，
    最后才退回模型自己写的 `SESSION s-…` 那一行。"""
    for c in facts["calls"]:
        if c["name"].startswith("mcp__tavotto__") and c.get("is_error") is False:
            m = SESSION_ID_RE.search(c.get("result", ""))
            if m:
                return m.group(1)
    m = re.search(r"SESSION\s+(s-[0-9a-f]{12})", facts.get("final", ""))
    return m.group(1) if m else None


def journal_has_edits(data_dir: Path, sid: str | None) -> bool:
    """执行器自己读 Tavotto 的会话日志（`mcp-sessions/<sid>.json`），不信模型的转述：线宽 3 那一条要真在里面。"""
    if not sid:
        return False
    for p in data_dir.rglob(f"{sid}.json"):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for patch in rec.get("patches") or []:
            if (
                isinstance(patch, dict)
                and str(patch.get("prop", "")).lower() in ("linewidth", "lw")
                and float(patch.get("value", 0) or 0) == 3
            ):
                return True
    return False


def judge_live(s1: dict, s2: dict, pdf: Path | None, journal_ok: bool, sid: str | None) -> dict:
    """L4 / L5 只看真实发生的事：工具调用要有成功的结果，PDF 要真在、是 PDF，修改要真落进会话日志，
    全新宿主进程凭 session_id 恢复后，会话 id 与 patch_hash 要和第一轮编辑后的一模一样
    （只看 ok:true 不够：恢复丢了修改时，空 patch 集的重放同样一致）。解析不到字段就是失败。"""
    l4 = (
        "passed"
        if _ok_calls(s1, "tavotto_health") or _ok_calls(s1, "tavotto_open_figure")
        else "failed"
    )
    replay1 = _ok_calls(s1, "tavotto_verify_replay")
    replay2 = _ok_calls(s2, "tavotto_verify_replay")
    applies = _ok_calls(s1, "tavotto_apply_overrides")
    edited_hash = _first(_PATCH_HASH_RE, applies[-1].get("result", "")) if applies else None

    def restored_same(c: dict) -> bool:
        text = c.get("result", "")
        return bool(
            sid
            and edited_hash
            and _OK_TRUE.search(text)
            and _first(_ANY_SESSION_ID_RE, text) == sid
            and _first(_PATCH_HASH_RE, text) == edited_hash
        )

    checks = {
        "opened": bool(_ok_calls(s1, "tavotto_open_figure")),
        "applied": bool(applies),
        "exported_pdf": bool(pdf and pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-"),
        "replay_verified": any(_OK_TRUE.search(c.get("result", "")) for c in replay1),
        "edits_in_session_journal": journal_ok,
        "fresh_process_restored_same_edits": any(restored_same(c) for c in replay2),
    }
    l5 = "passed" if all(checks.values()) else "failed"
    return {"L4": l4, "L5": l5, "checks": checks}


def parse_recorded(path: Path, start_line: int = 0) -> dict:
    """mcp_recorder 的 jsonl（服务端事实）→ 与 parse_stream 同形：判定只认 Tavotto 这一侧真发生了什么，
    不认宿主怎么转述。`start_line` 之后的记录属于这一轮。"""
    calls, listed = [], []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[start_line:]
    except OSError:
        lines = []
    for line in lines:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if rec.get("dir") != "server":
                continue
            if rec.get("method") == "tools/list" and not rec.get("error"):
                listed += rec.get("tools") or []
            if rec.get("method") == "tools/call":
                calls.append(
                    {
                        "name": f"mcp__tavotto__{rec.get('tool')}",
                        "is_error": bool(rec.get("error")),
                        "result": json.dumps(rec.get("facts") or {}, separators=(",", ":")),
                    }
                )
    return {"calls": calls, "final": "", "listed_tools": sorted(set(listed))}


def _line_count(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0


@dataclass
class LiveHost:
    id: str
    npm: str
    bin: str
    #: (lab, run_dir, proj, exe, mcp_command, mcp_env, model_conf, env) → 宿主进程的额外环境（配置写在 run 自己的目录里）
    configure: object
    #: prompt → argv（无头模式，提示词紧跟在前面，避免被可变长选项吞掉）
    argv: object


def _claude_configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, conf, env) -> dict:
    cfg = run_dir / "work" / "claude-config"
    cfg.mkdir(parents=True, exist_ok=True)
    henv = dict(_host_model_env(conf), CLAUDE_CONFIG_DIR=str(cfg))
    add = [str(exe), "mcp", "add", "tavotto", "--scope", "user"]
    for k, v in mcp_env.items():
        add += ["-e", f"{k}={v}"]
    _run_logged(
        [*add, "--", *mcp_cmd],
        proj,
        {**env, **henv},
        run_dir / "evidence" / "live" / "mcp-add",
        120,
    )
    return henv


def _claude_argv(exe: Path, prompt: str, henv: dict) -> list[str]:
    return [
        str(exe),
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        "30",
        "--allowedTools",
        "mcp__tavotto",
    ]


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _codex_provider_lines(conf: dict) -> list[str]:
    """Codex config.toml 的顶层键：模型 + 自定义供应商 + 只走 API（不走登录）。hosts-live 与 convert-live 共用。"""
    return [
        f"model = {_toml_str(conf.get('openai_model') or 'deepseek-flash')}",
        'model_provider = "lab"',
        'forced_login_method = "api"',
    ]


def _codex_provider_table(conf: dict) -> list[str]:
    """供应商表：DeepSeek 的 OpenAI 兼容 Responses 接口，密钥只以 `env_key` 引用（配置里没有 key 本身）。"""
    return [
        "[model_providers.lab]",
        'name = "lab"',
        f"base_url = {_toml_str(conf.get('openai_base_url') or 'https://api.deepseek.com/')}",
        'wire_api = "responses"',
        'env_key = "WINLAB_MODEL_KEY"',
    ]


def _codex_configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, conf, env) -> dict:
    """Codex：隔离的 CODEX_HOME + 自定义供应商（DeepSeek 的 OpenAI 兼容 Responses 接口，env_key 取密钥，不走登录）。"""
    home = run_dir / "work" / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    env_lines = ", ".join(f"{k} = {_toml_str(v)}" for k, v in mcp_env.items())
    toml = "\n".join(
        [
            *_codex_provider_lines(conf),
            'approval_policy = "never"',
            'sandbox_mode = "workspace-write"',
            "",
            *_codex_provider_table(conf),
            "",
            "[mcp_servers.tavotto]",
            f"command = {_toml_str(mcp_cmd[0])}",
            "args = [" + ", ".join(_toml_str(a) for a in mcp_cmd[1:]) + "]",
            f"env = {{ {env_lines} }}",
            "startup_timeout_sec = 60",
            "tool_timeout_sec = 1800",
            'default_tools_approval_mode = "approve"',
            "",
        ]
    )
    (home / "config.toml").write_text(toml, encoding="utf-8")
    return {"CODEX_HOME": str(home), "WINLAB_MODEL_KEY": conf["api_key"]}


def _codex_argv(exe: Path, prompt: str, henv: dict) -> list[str]:
    return [
        str(exe),
        "exec",
        prompt,
        "--skip-git-repo-check",
        "--json",
        "--sandbox",
        "workspace-write",
    ]


def _isolated_home(run_dir: Path) -> dict[str, str]:
    """宿主的用户级配置落在本次 run 的目录里：不碰 tavotto-lab 的真实配置，也不在两次 run 之间串味。"""
    home = run_dir / "work" / "home"
    for sub in ("AppData/Roaming", "AppData/Local"):
        (home / sub).mkdir(parents=True, exist_ok=True)
    return {
        "USERPROFILE": str(home),
        "HOME": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
    }


def _mcp_servers_json(mcp_cmd: list[str], mcp_env: dict) -> dict:
    return {"mcpServers": {"tavotto": {"command": mcp_cmd[0], "args": mcp_cmd[1:], "env": mcp_env}}}


def _codebuddy_configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, conf, env) -> dict:
    """CodeBuddy CLI：models.json 指向 OpenAI 兼容的 Chat Completions（密钥只以 ${变量} 引用），MCP 走 --mcp-config。"""
    henv = _isolated_home(run_dir)
    cfg = Path(henv["USERPROFILE"]) / ".codebuddy"
    cfg.mkdir(parents=True, exist_ok=True)
    model = conf.get("openai_model") or "deepseek-flash"
    base = (conf.get("openai_base_url") or "https://api.deepseek.com/").rstrip("/")
    models = {
        "models": [
            {
                "id": model,
                "name": model,
                "vendor": conf.get("provider") or "lab",
                "url": f"{base}/v1/chat/completions",
                "apiKey": "${WINLAB_MODEL_KEY}",
                "maxInputTokens": 128000,
                "maxOutputTokens": 8192,
                "supportsToolCall": True,
                "supportsImages": False,
            }
        ],
        "availableModels": [model],
    }
    (cfg / "models.json").write_text(json.dumps(models, indent=2), encoding="utf-8")  # 无 BOM
    mcp = run_dir / "work" / "codebuddy-mcp.json"
    mcp.write_text(json.dumps(_mcp_servers_json(mcp_cmd, mcp_env), indent=2), encoding="utf-8")
    henv.update(
        {
            "CODEBUDDY_CONFIG_DIR": str(cfg),
            "WINLAB_MODEL_KEY": conf["api_key"],
            "WINLAB_MCP_CONFIG": str(mcp),
            "WINLAB_MODEL": model,
        }
    )
    return henv


def _codebuddy_argv(exe: Path, prompt: str, henv: dict) -> list[str]:
    # MCP 工具是延迟加载的：经 ToolSearch 找到、经 DeferExecuteTool 执行——无头模式下三者都要预先授权
    return [
        str(exe),
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--model",
        henv["WINLAB_MODEL"],
        "--mcp-config",
        henv["WINLAB_MCP_CONFIG"],
        "--strict-mcp-config",
        "--allowedTools",
        "mcp__tavotto",
        "ToolSearch",
        "DeferExecuteTool",
    ]


def _minimax_configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, conf, env) -> dict:
    """MiniMax Code：自定义供应商（OpenAI 兼容 completions，密钥经 --api-key-env 引用），MCP 走项目根 .mcp.json。"""
    henv = _isolated_home(run_dir)
    model = conf.get("openai_model") or "deepseek-flash"
    henv.update({"WINLAB_MODEL_KEY": conf["api_key"], "WINLAB_MODEL": f"lab/{model}"})
    (proj / ".mcp.json").write_text(
        json.dumps(_mcp_servers_json(mcp_cmd, mcp_env), indent=2), encoding="utf-8"
    )
    _run_logged(
        [
            str(exe),
            "provider",
            "add",
            "--name",
            "lab",
            "--base-url",
            (conf.get("openai_base_url") or "https://api.deepseek.com/").rstrip("/"),
            "--api-format",
            "openai-completions",
            "--model",
            model,
            "--api-key-env",
            "WINLAB_MODEL_KEY",
            "--use",
        ],
        proj,
        {**env, **henv},
        run_dir / "evidence" / "live" / "provider-add",
        300,
    )
    return henv


def _minimax_argv(exe: Path, prompt: str, henv: dict) -> list[str]:
    # `provider add --use` 已把它设成默认；`--model lab/<id>` 在 cn-prod 路由上不认（10-24 实测）
    return [str(exe), "exec", prompt]


def _dsh_configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, conf, env) -> dict:
    """DSH：隔离 DSH_HOME / DSH_AGENTS_HOME；模型走 DEEPSEEK_BASE_URL（Anthropic Messages，ADR 0104 同法）；
    MCP 用一层 --patch 插入官方 dsh-mcp-client（与 codex-plugin/dsh/cordis.patch.yml 同一个插件），命令写死不用 !!js。"""
    work = run_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    patch = [
        {
            "insert": [
                {
                    "id": "tavotto-mcp",
                    "name": "@deepseek-ai/dsh-mcp-client",
                    "config": {
                        "transport": "stdio",
                        "serverName": "tavotto",
                        "command": mcp_cmd[0],
                        "args": mcp_cmd[1:],
                        "cwd": str(proj),
                        "toolCallTimeoutMs": 1800000,
                    },
                }
            ]
        }
    ]
    pf = work / "dsh-tavotto.patch.yml"
    pf.write_text(json.dumps(patch, indent=2), encoding="utf-8")  # JSON 即合法 YAML
    henv = {
        "DSH_HOME": str(work / "dsh-home"),
        "DSH_AGENTS_HOME": str(work / "dsh-agents"),
        "DEEPSEEK_BASE_URL": conf.get("base_url") or "https://api.deepseek.com/anthropic",
        "DEEPSEEK_API_KEY": conf["api_key"],
        "WINLAB_DSH_PATCH": str(pf),
    }
    # dsh-mcp-client 不收 env：MCP server 继承宿主进程的环境
    henv.update(mcp_env)
    return henv


def _dsh_argv(exe: Path, prompt: str, henv: dict) -> list[str]:
    return [str(exe), "headless", "--patch", henv["WINLAB_DSH_PATCH"], prompt]


#: 宿主自己说「要登录官方账户」的字样：出现且一次 Tavotto 工具都没调到 → BLOCKED（需要账户），不是 FAIL
LOGIN_MARKERS = re.compile(r"sign in|log ?in to|please login|not logged in|请先登录|需要登录", re.I)

LIVE_HOSTS = {
    "claude-code": LiveHost(
        "claude-code", "@anthropic-ai/claude-code", "claude.cmd", _claude_configure, _claude_argv
    ),
    "codex-cli": LiveHost("codex-cli", "@openai/codex", "codex.cmd", _codex_configure, _codex_argv),
    "codebuddy": LiveHost(
        "codebuddy",
        "@tencent-ai/codebuddy-code",
        "codebuddy.cmd",
        _codebuddy_configure,
        _codebuddy_argv,
    ),
    "minimax-code": LiveHost(
        "minimax-code", "@minimax-ai/code", "mcode.cmd", _minimax_configure, _minimax_argv
    ),
    "dsh": LiveHost("dsh", "@deepseek-ai/dsh@next", "dsh.cmd", _dsh_configure, _dsh_argv),
}


def _seed_live_project(py: Path, run_dir: Path, env: dict, ev: Path) -> tuple[Path, bool]:
    """种图：项目目录里放 LIVE_FIGURE 并跑一遍产出 figure.pdf（hosts-live 与 desktop-live 同一张图）。"""
    proj = run_dir / "work" / "project"
    (proj / "out").mkdir(parents=True)
    (proj / "plot.py").write_text(LIVE_FIGURE, encoding="utf-8")
    seed_env = dict(env, MPLCONFIGDIR=str(run_dir / "work" / "mpl"))
    seed = _run_logged([str(py), "plot.py"], proj, seed_env, ev / "seed-figure", 300)
    return proj, seed.get("exit_code") == 0


def ensure_live_host(lab: Lab, env: dict, host: LiveHost, ev: Path) -> tuple[Path, str | None]:
    """宿主 CLI 用 npm 装进 Lab 自己的前缀（cache\\npm-global，与 hosts-live 共用；已装就复用）。→ (可执行文件, 版本或 None)。"""
    prefix = lab.cache / "npm-global"
    exe = prefix / host.bin
    if not exe.exists():
        _run_logged(
            [
                str(Path(NODE_DIR) / "npm.cmd"),
                "install",
                "-g",
                "--prefix",
                str(prefix),
                host.npm,
                "--no-fund",
                "--no-audit",
            ],
            lab.root,
            dict(env, npm_config_better_sqlite3_binary_host=SQLITE_BINARY_MIRROR),
            ev / "npm-install",
            900,
        )
    return exe, (_tool_version([str(exe), "--version"]) if exe.exists() else None)


def run_hosts_live_task(
    lab: Lab, run_dir: Path, env: dict, model_conf: dict, host_id: str = "claude-code"
) -> dict:
    host = LIVE_HOSTS[host_id]
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    ev = run_dir / "evidence" / "live"
    exe, version = ensure_live_host(lab, env, host, ev)
    if not version:
        return {
            "result": "failed",
            "summary": f"{host.id}: official CLI did not install or start (L2)",
            "levels": {"L2": "failed"},
        }
    proj, seeded = _seed_live_project(py, run_dir, env, ev)
    if not seeded:
        return {
            "result": "error",
            "summary": "seeding the figure script failed",
            "host_version": version,
        }
    rec_log = ev / "mcp-recorder.jsonl"
    recorder = Path(__file__).resolve().parent / "mcp_recorder.py"
    mcp_cmd = [
        str(py),
        str(recorder),
        str(rec_log),
        "--",
        str(py),
        str(lab.repo / "codex-plugin" / "mcp" / "server.py"),
    ]
    # 只给 MCP 服务器项目根与遥测开关（写进宿主的 MCP 配置）；模型凭据只进宿主进程。数据目录不指定：
    # MCP server 用 tavotto-lab 自己的默认数据目录，与真实用户一致，会话日志按唯一的 session_id 去那里找
    mcp_env = {"TAVOTTO_MCP_ROOTS": str(proj), "TAVOTTO_NO_TELEMETRY": "1"}
    henv = dict(env)
    henv.update(host.configure(lab, run_dir, proj, exe, mcp_cmd, mcp_env, model_conf, env))
    r1 = _run_logged(host.argv(exe, LIVE_SESSION_1, henv), proj, henv, ev / "session-1", 1200)
    s1 = parse_recorded(rec_log)
    split = _line_count(rec_log)
    sid = opened_session_id(s1)
    # MCP server 继承宿主进程的环境：宿主的用户目录被隔离时（CodeBuddy / MiniMax），它的默认数据目录也跟着走
    data_dir = (
        Path(henv.get("LOCALAPPDATA") or os.environ.get("LOCALAPPDATA") or Path.home()) / "Tavotto"
    )
    journal_ok = journal_has_edits(data_dir, sid)
    if sid:
        r2 = _run_logged(
            host.argv(exe, LIVE_SESSION_2.format(sid=sid), henv), proj, henv, ev / "session-2", 900
        )
    else:
        r2 = {"exit_code": None, "skipped": "no session id from session 1"}
    unscrubbed = _scrub(ev, model_conf["api_key"]) + _scrub(run_dir / "work", model_conf["api_key"])
    if unscrubbed:
        return {
            "result": "error",
            "summary": f"could not check {len(unscrubbed)} file(s) for the key: {unscrubbed[:3]}",
        }
    s2 = parse_recorded(rec_log, split)
    host_text = ""
    for f in ev.glob("session-1.*.log"):
        host_text += f.read_text(encoding="utf-8", errors="replace")[-20000:]
    if not s1["calls"] and LOGIN_MARKERS.search(host_text):
        return {
            "result": "environment_unavailable",
            "summary": f"{host.id} {version}: the host requires signing in to its own account before any tool call (L4/L5 blocked)",
            "host": {"id": host.id, "version": version},
            "levels": {
                "L2": "passed",
                "L3": "passed" if "tavotto_open_figure" in s1["listed_tools"] else "not_run",
                "L4": "environment_unavailable",
                "L5": "environment_unavailable",
            },
            "blocked_reason": "host login required",
        }
    pdfs = sorted((proj / "out").glob("*.pdf"))
    levels = judge_live(s1, s2, pdfs[0] if pdfs else None, journal_ok, sid)
    levels["L2"] = "passed"
    # L3：宿主自己发了 tools/list 并拿到了 Tavotto 的工具（服务端看到的，不是宿主的自述）
    levels["L3"] = "passed" if "tavotto_open_figure" in s1["listed_tools"] else "failed"
    levels["session_id_from_session_1"] = bool(sid)
    if r1.get("timed_out") or r2.get("timed_out"):
        levels["L5"] = "error"
    return {
        "result": av.aggregate([levels["L2"], levels["L3"], levels["L4"], levels["L5"]]),
        "summary": f"{host.id} {version} via {model_conf.get('provider', '?')}: "
        f"L3={levels['L3']} L4={levels['L4']} L5={levels['L5']}",
        "host": {
            "id": host.id,
            "version": version,
            "provider": model_conf.get("provider"),
            "network": "direct",
        },
        "levels": levels,
        "server_side_calls": {
            "session_1": [
                {"tool": c["name"].split("__")[-1], "ok": not c["is_error"]} for c in s1["calls"]
            ],
            "session_2": [
                {"tool": c["name"].split("__")[-1], "ok": not c["is_error"]} for c in s2["calls"]
            ],
        },
        "exit_codes": {"session_1": r1.get("exit_code"), "session_2": r2.get("exit_code")},
    }


# ----------------------------------------------------------------------------- convert-live
#: 转换夹具（随仓库同步，`prepare` 后在 lab.repo 下）：a = 单脚本 + 同目录 data\；d / e = analysis\ + R\ + data\ 三层（e 是长脚本）
CONVERT_FIXTURES = Path("scripts") / "winlab" / "fixtures" / "convert"
CONVERT_FIXTURE_SCRIPTS = {
    "a": "fig1.R",
    "d": "analysis/02_Fig3_7_parasitoid_two_versions.R",
    "e": "analysis/02_Fig3_22_parasitoid_two_versions.R",
}
#: 含中文与空格的项目路径（两层，像用户「论文图表\第 2 版 终稿」）
CONVERT_CJK_PARTS = ("论文 图表 备份", "第 2 版 终稿")


@dataclass(frozen=True)
class ConvertCase:
    scenario: str  # baseline | cjk-path | long-path
    project: str  # CONVERT_FIXTURE_SCRIPTS 的键
    backslash: bool = False  # 脚本里的相对路径写成 Windows 反斜杠（source("..\\R\\utils.R")）
    cjk: bool = False  # 项目路径含中文与空格
    long_ws: bool = False  # 转换工作区路径接近 MAX_PATH

    @property
    def key(self) -> str:
        return f"{self.scenario}-{self.project}"


def convert_plan(mode: str) -> list[ConvertCase]:
    """--mode → 要发起的转换（闭集，总数 ≤ CONVERT_MAX_RUNS）。"""
    baseline = [ConvertCase("baseline", "a"), ConvertCase("baseline", "e")]
    cjk = [
        ConvertCase("cjk-path", "d", backslash=True, cjk=True),
        ConvertCase("cjk-path", "e", backslash=True, cjk=True),
    ]
    long_ = [ConvertCase("long-path", "a", long_ws=True)]
    plan = {
        "baseline": baseline,
        "cjk-path": cjk,
        "long-path": long_,
        "all": baseline + cjk + long_,
    }[mode]
    assert len(plan) <= CONVERT_MAX_RUNS
    return plan


def _long(p: Path) -> Path:
    r"""Windows 上给超过 MAX_PATH 的路径加 `\\?\` 前缀（LongPathsEnabled=0 时执行器自己的清理 / 抹密钥 / 列目录才不会漏）。"""
    if os.name == "nt" and not str(p).startswith("\\\\?\\"):
        return Path("\\\\?\\" + str(p))
    return p


_R_REL_PATH_RE = re.compile(r'"(\.\./[^"\n]+)"')


def backslash_r_paths(text: str) -> str:
    r"""R 脚本里的 `"../R/utils.R"` → `"..\\R\\utils.R"`（R 源码里写两个反斜杠）：用户在 Windows 上常这样写。"""
    return _R_REL_PATH_RE.sub(lambda m: '"' + m.group(1).replace("/", "\\\\") + '"', text)


def materialize_convert_case(
    case: ConvertCase, fixtures: Path, base: Path
) -> tuple[Path, str, Path]:
    """把夹具放进 base\\ 下 → (项目根, 脚本的项目相对路径, 本次的数据目录 TAVOTTO_DATA_DIR)。
    long-path 通过拉长数据目录（候选工作区在 data\\cache\\ai_convert\\<sid>）让工作区路径逼近 MAX_PATH。"""
    root = base / Path(*CONVERT_CJK_PARTS) if case.cjk else base / "project"
    shutil.copytree(fixtures / case.project, root)
    rel = CONVERT_FIXTURE_SCRIPTS[case.project]
    if case.backslash:
        script = root / rel
        script.write_text(
            backslash_r_paths(script.read_text(encoding="utf-8")), encoding="utf-8", newline="\n"
        )
    data = base / "data"
    if case.long_ws:
        # 工作区 = data\cache\ai_convert\<12 位 sid>：用若干 ≤ 60 字符的目录段垫到目标长度
        fixed = len(str(data / "cache" / "ai_convert")) + 1 + 12
        pad = max(0, CONVERT_LONG_WS_LEN - fixed)
        segs = []
        while pad > 0:
            n = min(60, pad - 1) if pad > 1 else 1
            segs.append("d" * max(1, n))
            pad -= len(segs[-1]) + 1
        data = base / "data" / Path(*segs) if segs else data
    return root, rel, data


def trees_disjoint(a: Path, b: Path) -> bool:
    """两棵目录树互不包含（CODEX_HOME 与 R 项目 / 转换工作区：模型曾 rg 到 CODEX_HOME\\shell_snapshots 把 key 发出去）。"""
    na, nb = os.path.normcase(os.path.abspath(a)), os.path.normcase(os.path.abspath(b))
    sep = os.sep
    return not (na == nb or na.startswith(nb + sep) or nb.startswith(na + sep))


def usage_from_jsonl(text: str) -> dict:
    """Codex `--json` 事件流里所有 `turn.completed.usage` 的汇总（数值字段逐项相加）。"""
    total: dict[str, int] = {}
    turns = 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "turn.completed":
            continue
        turns += 1
        usage = ev.get("usage")
        if isinstance(usage, dict):
            for k, v in usage.items():
                if isinstance(v, int) and not isinstance(v, bool):
                    total[k] = total.get(k, 0) + v
    return {"turns": turns, **total}


def _write_convert_codex_home(home: Path, conf: dict) -> None:
    """convert-live 的 CODEX_HOME；不配 MCP / 沙箱 / 审批（这些由产品自己的命令行决定）。
    DeepSeek：自定义供应商 + `env_key`，不把 key 写进文件。"""
    home.mkdir(parents=True, exist_ok=True)
    toml = "\n".join([*_codex_provider_lines(conf), "", *_codex_provider_table(conf), ""])
    (home / "config.toml").write_text(toml, encoding="utf-8")


def convert_case_timeout_s(py: Path, script: Path, src: Path, env: dict) -> int:
    """这一例的时限：让驱动（它的 `--print-timeout`）按脚本行数用所 prepare 代码里产品同一个公式求；
    取不到（没有该函数 / 子进程失败 / 输出不是正整数）就退回 900 s + 余量。"""
    fallback = CONVERT_TIMEOUT_FALLBACK_S + CONVERT_TIMEOUT_MARGIN_S
    driver = Path(__file__).resolve().parent / "convert_driver.py"
    try:
        cp = subprocess.run(
            [str(py), str(driver), "--print-timeout", "--script-file", str(script)],
            env={**env, "PYTHONPATH": str(src)},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        n = int(cp.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return fallback
    return n if n > 0 else fallback


def _convert_outcome(res: dict) -> str:
    """一次转换的结论：done = 产品判定成功；timeout = 到点仍无结论；failed = 产品给了失败；driver_error = 驱动没跑完。"""
    if res.get("driver_error") or not res:
        return "driver_error"
    if not res.get("session"):
        return "not_started"
    if not res.get("finished_in_time"):
        return "timeout"
    # 产品自己的任务结局词表（ai_tasks.OUTCOMES）：completed 才算转换完成；partial / needs_input / failed / … 都是未完成
    return "done" if res.get("outcome") == "completed" else "failed"


def run_convert_live_task(
    lab: Lab,
    run_dir: Path,
    env: dict,
    model_conf: dict,
    mode: str = "baseline",
    network: str = "direct",
) -> dict:
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    fixtures = lab.repo / CONVERT_FIXTURES
    driver = Path(__file__).resolve().parent / "convert_driver.py"
    if not fixtures.is_dir() or not driver.is_file():
        return {
            "result": "environment_unavailable",
            "summary": "convert fixtures / driver missing: `prepare` a ref that has scripts/winlab/fixtures/convert and `admin deploy-agent`",
        }
    ev = run_dir / "evidence" / "convert-live"
    ev.mkdir(parents=True, exist_ok=True)
    host = LIVE_HOSTS["codex-cli"]
    exe, version = ensure_live_host(lab, env, host, ev)
    if not version:
        return {"result": "failed", "summary": "codex CLI did not install or start"}
    # CODEX_HOME 在 run 目录；R 项目与转换工作区在另一棵树（cache\convert-work\<run>：tavotto-lab 在 Lab 根下只能写
    # runs\ / cache\ 等既有目录，不能新建顶层目录）——模型曾 rg 到 CODEX_HOME\shell_snapshots 把 key 发出去
    codex_home = run_dir / "work" / "codex-home"
    cw_base = lab.cache / "convert-work"
    work_root = cw_base / run_dir.name
    if not trees_disjoint(codex_home, work_root):
        return {"result": "error", "summary": "CODEX_HOME and the project workspace share a tree"}
    for stale in cw_base.glob("*") if cw_base.is_dir() else ():
        if RUN_ID_RE.fullmatch(stale.name) and stale.name != run_dir.name:
            with contextlib.suppress(OSError):
                _rmtree_no_follow(_long(stale))
    config_dir = run_dir / "work" / "tavotto-config"
    config_dir.mkdir(parents=True, exist_ok=True)
    _write_convert_codex_home(codex_home, model_conf)
    key = model_conf["api_key"]
    key_env = "WINLAB_MODEL_KEY"
    plan = convert_plan(mode)
    conversions: list[dict] = []
    usage_total: dict[str, int] = {}
    try:
        for i, case in enumerate(plan, 1):
            base = work_root / f"{i}"
            root, rel, data = materialize_convert_case(case, fixtures, base)
            data.mkdir(parents=True, exist_ok=True)
            cev = ev / case.key
            cev.mkdir(parents=True, exist_ok=True)
            result_file = cev / "result.json"
            cenv = dict(env)
            cenv.update(
                {
                    "PYTHONPATH": str(lab.repo / "src"),
                    "MPLCONFIGDIR": str(run_dir / "work" / "mpl"),
                    "TAVOTTO_CONFIG_DIR": str(config_dir),
                    "TAVOTTO_DATA_DIR": str(data),
                    "CODEX_HOME": str(codex_home),
                    # 只在这个子进程的环境里；不进 argv、文件、日志
                    key_env: key,
                    "PYTHONIOENCODING": "utf-8",
                    # Lab 实验场景的显式旁路：驱动在这个隔离子进程里把 app 起在 127.0.0.1:<空闲端口>，
                    # 不装载会话凭据；实例只绑回环、数据目录是一次性的，不对外提供服务
                    "TAVOTTO_INSECURE_NO_AUTH": "1",
                }
            )
            case_timeout = convert_case_timeout_s(py, root / rel, lab.repo / "src", cenv)
            step = _run_logged(
                [
                    str(py),
                    str(driver),
                    "--project",
                    str(root),
                    "--script",
                    rel,
                    "--out",
                    str(cev),
                    "--result",
                    str(result_file),
                    "--timeout",
                    str(case_timeout),
                ],
                lab.repo,
                cenv,
                cev / "driver",
                case_timeout + 180,
            )
            res: dict = {}
            with contextlib.suppress(OSError, ValueError):
                res = json.loads(result_file.read_text(encoding="utf-8"))
            jsonl = cev / "codex_stdout.jsonl"
            usage = (
                usage_from_jsonl(jsonl.read_text(encoding="utf-8", errors="replace"))
                if jsonl.is_file()
                else {}
            )
            for k, v in usage.items():
                usage_total[k] = usage_total.get(k, 0) + v
            facts = None
            if (cev / "facts.json").is_file():
                with contextlib.suppress(OSError, ValueError):
                    facts = json.loads((cev / "facts.json").read_text(encoding="utf-8"))
            conversions.append(
                {
                    "case": case.key,
                    "scenario": case.scenario,
                    "project": case.project,
                    "script": rel,
                    "project_path_len": len(str(root / rel)),
                    "outcome": _convert_outcome(res),
                    "elapsed_s": res.get("elapsed_s"),
                    "status": res.get("status"),
                    "code": res.get("code"),
                    "product_outcome": res.get("outcome"),
                    "convert_state": res.get("convert_state"),
                    "convert_failure": res.get("convert_failure"),
                    "start": res.get("start_body"),
                    "driver_error": res.get("driver_error"),
                    "driver_exit_code": step.get("exit_code"),
                    "driver_timed_out": step.get("timed_out"),
                    "cli_run_facts_available": res.get("cli_run_facts_available"),
                    "cli_run_facts": facts,
                    # #1628 的写入工具在转换会话里是否被调用且成功；所 prepare 的代码没有该事实就是 None
                    "target_tool_ok": (facts or {}).get("target_tool_ok"),
                    "server_port": res.get("server_port"),
                    "workspace_path_len": res.get("workspace_path_len"),
                    "workspace_files": [f.get("name") for f in res.get("workspace_files") or []],
                    "workspace_max_file_path_len": max(
                        (f.get("path_len", 0) for f in res.get("workspace_files") or []), default=0
                    ),
                    "listing_error": res.get("listing_error"),
                    "usage": usage,
                    "evidence": f"evidence/convert-live/{case.key}",
                }
            )
    finally:
        # 收尾：模型可能读到的地方先清（shell_snapshots 是 Codex 把 shell 环境快照落盘的地方），再抹一遍证据与工作树
        snaps = codex_home / "shell_snapshots"
        if snaps.is_dir():
            with contextlib.suppress(OSError):
                _rmtree_no_follow(snaps)
        unscrubbed = (
            _scrub(ev, key)
            + _scrub(_long(work_root) if work_root.exists() else work_root, key)
            + _scrub(codex_home, key)
            + _scrub(config_dir, key)
        )
        if work_root.exists():
            with contextlib.suppress(OSError):
                _rmtree_no_follow(_long(work_root))
    counts = {"runs": len(conversions)}
    for o in ("done", "failed", "timeout", "not_started", "driver_error"):
        counts[o] = sum(1 for c in conversions if c["outcome"] == o)
    counts["target_missing"] = sum(
        1
        for c in conversions
        if c["outcome"] == "done" and not any(str(n).endswith(".py") for n in c["workspace_files"])
    )
    if unscrubbed:
        return {
            "result": "error",
            "summary": f"could not check {len(unscrubbed)} file(s) for the key: {unscrubbed[:3]}",
            "counts": counts,
        }
    bad_driver = counts["driver_error"] + counts["not_started"]
    result = (
        "error" if bad_driver else ("passed" if counts["done"] == len(conversions) else "failed")
    )
    return {
        "result": result,
        "summary": f"{mode}: {counts['done']}/{len(conversions)} conversions done"
        + "".join(
            f"; {k}={counts[k]}"
            for k in ("failed", "timeout", "driver_error", "not_started")
            if counts[k]
        ),
        "mode": mode,
        "host": {
            "id": host.id,
            "version": version,
            "provider": model_conf.get("provider"),
            "model": model_conf.get("openai_model") or "deepseek-flash",
            "network": network,
        },
        "counts": counts,
        "conversions": conversions,
        "usage_total": usage_total,
    }


# ----------------------------------------------------------------------------- fix-compat
FIX_COMPAT_DIR = Path("scripts") / "eval" / "fix_compat"


def fix_compat_plan(corpus: dict, items: list[str]) -> tuple[list[str], list[str]] | str:
    """（脚本题 id，环境题 id）；`items` 空 = 全题库。未知 id 返回错误文本。平台限定由 harness 自己跳过。"""
    unknown = [i for i in items if i not in corpus]
    if unknown:
        return f"unknown item id(s): {unknown[:5]}"
    ids = items or list(corpus)
    env_ids = [i for i in ids if corpus[i].get("family") == "environment"]
    return [i for i in ids if i not in env_ids], env_ids


def fix_compat_counts(results: Path) -> dict:
    """每组 成功数 / 运行数（solvable=false 的对照题、already_ok 的单列，不混进有区分度的分母）。"""
    out: dict[str, dict] = {}
    for f in sorted(results.glob("*.jsonl")):
        runs = []
        with contextlib.suppress(OSError, ValueError):
            runs = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        out[f.stem] = {
            "runs": len(runs),
            "success": sum(1 for r in runs if r.get("success")),
            "already_ok": sum(1 for r in runs if r.get("already_ok")),
            "control": sum(1 for r in runs if not r.get("solvable", True)),
            "control_fixed": sum(1 for r in runs if r.get("control_fixed")),
        }
    return out


FIX_COMPAT_TAIL_CHARS = 1500
FIX_COMPAT_REASON_CHARS = 300


def fix_compat_per_item(results_file: Path, corpus: dict) -> dict:
    """逐题一行：runs / success / 卡点类（stuck != none 的去重）/ 对照题标记。只取 id、success、stuck 与题库的
    family / solvable——不带轨迹、参数、文件名与任何模型文字。"""
    rows = []
    with contextlib.suppress(OSError, ValueError):
        rows = [
            json.loads(x)
            for x in results_file.read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
    out: dict[str, dict] = {}
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str):
            continue
        item = out.setdefault(r["id"], {"runs": 0, "success": 0, "stuck": []})
        item["runs"] += 1
        item["success"] += 1 if r.get("success") else 0
        st = r.get("stuck")
        if isinstance(st, str) and st and st != "none" and st not in item["stuck"]:
            item["stuck"].append(st)
    for iid, item in out.items():
        item["stuck"].sort()
        meta = corpus.get(iid) if isinstance(corpus.get(iid), dict) else {}
        if meta.get("family"):
            item["family"] = str(meta["family"])[:40]
        if meta.get("solvable") is False:
            item["control"] = True
    return dict(sorted(out.items()))


def fix_compat_failure_tail(prefix: Path, secrets: list[str], lab_root: Path) -> str:
    """harness 非零退出时的尾部：先 stderr，空则 stdout；key 与 Lab 根路径抹掉。"""
    text = ""
    for suffix in ("stderr", "stdout"):
        text = _tail_text(Path(f"{prefix}.{suffix}.log"), FIX_COMPAT_TAIL_CHARS).strip()
        if text:
            break
    for r in {str(lab_root), str(lab_root).replace("\\", "\\\\"), lab_root.as_posix()}:
        text = text.replace(r, "<lab>")
    for sec in secrets:
        if len(sec or "") >= 8:
            text = text.replace(sec, "<redacted>")
    return text


def fix_compat_reason_line(tail: str) -> str:
    """尾部里最后一个非空行（SystemExit 文案 / traceback 末行），一行、截断。"""
    for line in reversed(tail.splitlines()):
        if line.strip():
            return " ".join(line.split())[:FIX_COMPAT_REASON_CHARS]
    return ""


def run_fix_compat_task(
    lab: Lab,
    run_dir: Path,
    env: dict,
    model_conf: dict | None,
    mode: str = "baseline",
    items: list[str] | None = None,
) -> dict:
    """在 Lab 上跑 scripts/eval/fix_compat/harness.py（baseline / A）。判分与轨迹全是 harness 的；这里只负责：
    解释器 = Lab venv、所有工作目录在 run 目录里、A 的 key 只进子进程环境、结束后抹一遍证据与工作树。"""
    py = lab.venv_python()
    harness = lab.repo / FIX_COMPAT_DIR / "harness.py"
    corpus_json = lab.repo / FIX_COMPAT_DIR / "corpus.json"
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    if not harness.is_file() or not corpus_json.is_file():
        return {
            "result": "environment_unavailable",
            "summary": "scripts/eval/fix_compat missing in the checkout: `prepare` a ref that has it",
        }
    if mode == "A" and not (model_conf or {}).get("api_key"):
        return {
            "result": "environment_unavailable",
            "summary": "mode A needs the model key on stdin",
        }
    corpus = json.loads(corpus_json.read_text(encoding="utf-8"))
    plan = fix_compat_plan(corpus, list(items or []))
    if isinstance(plan, str):
        return {"result": "error", "summary": plan}
    script_ids, env_ids = plan
    ev = run_dir / "evidence" / "fix-compat"
    results = ev / "results"
    work = run_dir / "work"
    results.mkdir(parents=True, exist_ok=True)
    for d in ("runs", "scratch", "tmp", "mpl"):
        (work / d).mkdir(parents=True, exist_ok=True)
    key = (model_conf or {}).get("api_key", "") if mode == "A" else ""
    cenv = dict(env)
    cenv.update(
        {
            "PYTHON": str(py),
            "PYTHONPATH": str(lab.repo / "src"),
            "PYTHONIOENCODING": "utf-8",
            "EVAL_RESULTS": str(results),
            "EVAL_RUNS": str(work / "runs"),
            "EVAL_SCRATCH": str(work / "scratch"),
            "EVAL_MODEL": FIX_COMPAT_MODEL,
            "TEMP": str(work / "tmp"),
            "TMP": str(work / "tmp"),
            "MPLCONFIGDIR": str(work / "mpl"),
        }
    )
    if key:
        cenv["EVAL_A_API_KEY"] = key  # 只在这个子进程的环境里；不进 argv、文件、日志
    steps: list[dict] = []
    # 与 Mac 上一致：脚本题 1 次、环境题 3 次
    groups = [
        ("scripts", script_ids, FIX_COMPAT_SCRIPT_REPS),
        ("env", env_ids, FIX_COMPAT_ENV_REPS),
    ]
    try:
        for label, ids, reps in groups:
            if not ids:
                continue
            argv = [
                str(py),
                str(harness),
                "run",
                mode,
                "--reps",
                str(reps),
                "--timeout",
                str(FIX_COMPAT_RUN_TIMEOUT_S),
                "--only",
                *ids,
            ]
            step = _run_logged(
                argv, lab.repo, cenv, ev / f"run-{mode}-{label}", FIX_COMPAT_TIMEOUT_S
            )
            step["group"] = label
            step["items"] = len(ids)
            steps.append(step)
            if step.get("spawn_error") or step.get("timed_out"):
                break
        report_step = _run_logged(
            [str(py), str(harness), "report"], lab.repo, cenv, ev / "report", 600
        )
    finally:
        unscrubbed = _scrub(ev, key) + _scrub(work, key)
    counts = fix_compat_counts(results)
    per_item = fix_compat_per_item(results / f"{mode}.jsonl", corpus)
    infra = 0
    quota_stop = False
    for p in ev.glob("run-*.stdout.log"):
        text = p.read_text(encoding="utf-8", errors="replace")
        infra += text.count("INFRA_ERROR")
        quota_stop = quota_stop or "额度用完" in text
    report_text = ev / "report.stdout.log"
    report_ok = (
        report_step.get("exit_code") == 0
        and report_text.is_file()
        and report_text.stat().st_size > 0
    )
    if unscrubbed:
        return {
            "result": "error",
            "summary": f"could not check {len(unscrubbed)} file(s) for the key: {unscrubbed[:3]}",
            "counts": counts,
        }
    bad = [s for s in steps if s.get("spawn_error") or s.get("timed_out") or s.get("exit_code")]
    for s in bad:
        s["stderr_tail"] = fix_compat_failure_tail(
            ev / f"run-{mode}-{s.get('group')}", [key], lab.root
        )
    if bad or infra or quota_stop or not report_ok:
        why = (
            "spawn error"
            if any(s.get("spawn_error") for s in bad)
            else "timed out"
            if any(s.get("timed_out") for s in bad)
            else f"harness exit {bad[0].get('exit_code')}"
            + (f": {r}" if (r := fix_compat_reason_line(bad[0]["stderr_tail"])) else "")
            if bad
            else f"{infra} infra error(s)"
            if infra
            else "model quota exhausted"
            if quota_stop
            else "no report"
        )
        return {
            "result": "error",
            "summary": f"fix-compat {mode} did not run to completion: {why}",
            "mode": mode,
            "counts": counts,
            "infra_errors": infra,
            "per_item": per_item,
            "steps": steps,
        }
    cond = counts.get(mode, {})
    return {
        "result": "passed",
        "summary": f"{mode}: {cond.get('success', 0)}/{cond.get('runs', 0)} runs fixed"
        f" (already_ok {cond.get('already_ok', 0)}, control {cond.get('control', 0)}"
        f", control_fixed {cond.get('control_fixed', 0)})",
        "mode": mode,
        "model": FIX_COMPAT_MODEL if mode == "A" else None,
        "items": {"scripts": script_ids, "environment": env_ids},
        "counts": counts,
        "per_item": per_item,
        "steps": steps,
    }


# ----------------------------------------------------------------------------- render-bench
def render_bench_plan(mode: str) -> dict:
    """--mode → 驱动的测量块与位置（闭集，全是常量，不收自由输入）。"""
    return {
        "driver_mode": {"rotation": "rotation", "all": "all"}.get(mode, "cold"),
        "store": mode in ("cold-store", "cold-store-drive-p"),
        "drive": PERF_DRIVE if mode in ("cold-drive-p", "cold-store-drive-p") else None,
    }


def _local_appdata(env: dict) -> Path | None:
    base = env.get("LOCALAPPDATA") or os.environ.get("LOCALAPPDATA") or ""
    return Path(base) if base else None


def store_python_path(env: dict) -> Path | None:
    """WindowsApps 应用执行别名里的 python.exe：%LOCALAPPDATA%\\Microsoft\\WindowsApps\\python.exe；不存在就是 None。"""
    base = _local_appdata(env)
    if base is None:
        return None
    p = base / "Microsoft" / "WindowsApps" / "python.exe"
    return p if p.exists() or p.is_symlink() else None


def alias_runtime_python_path(env: dict) -> Path | None:
    """Python 安装管理器把运行时装到 %LOCALAPPDATA%\\Python\\pythoncore-3.11*\\python.exe——和别名是同一个解释器的真实 exe 路径。"""
    base = _local_appdata(env)
    if base is None:
        return None
    hits = sorted((base / "Python").glob(f"{PERF_RUNTIME_GLOB}/python.exe"))
    return hits[-1] if hits else None


def run_render_bench_task(lab: Lab, run_dir: Path, env: dict, mode: str) -> dict:
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    fixtures = lab.repo / RENDER_BENCH_FIXTURES
    driver = Path(__file__).resolve().parent / "render_bench_driver.py"
    if not fixtures.is_dir() or not driver.is_file():
        return {
            "result": "environment_unavailable",
            "summary": "render-bench fixtures / driver missing: `prepare` a ref that has scripts/winlab/fixtures/renderbench and `admin deploy-agent`",
        }
    if mode not in RENDER_BENCH_MODES:
        return {"result": "error", "summary": f"unknown mode {mode!r}"}
    plan = render_bench_plan(mode)
    worker_python: str | None = None
    if plan["store"]:
        store = store_python_path(env)
        if store is None:
            return {
                "result": "environment_unavailable",
                "summary": "Microsoft Store python alias (WindowsApps\\python.exe) not found for tavotto-lab",
            }
        worker_python = str(store)
    if plan["drive"]:
        root = Path(f"{plan['drive']}:\\")
        perf_dir = root.joinpath(*PERF_DIR_PARTS)
        if os.name != "nt" or not perf_dir.is_dir():
            return {
                "result": "environment_unavailable",
                "summary": f"{perf_dir} not present: run `winlab admin perf-fixtures` (user must be present)",
            }
        base = perf_dir / run_dir.name
    else:
        base = lab.cache / "render-bench" / run_dir.name
    ev = run_dir / "evidence" / "render-bench"
    ev.mkdir(parents=True, exist_ok=True)
    project = base / Path(*CONVERT_CJK_PARTS)
    work = run_dir / "work" / "render-bench"
    try:
        # 旧的残留（上次被打断）：只清 run id 形状的兄弟目录
        parent = base.parent
        for stale in parent.glob("*") if parent.is_dir() else ():
            if RUN_ID_RE.fullmatch(stale.name) and stale.name != run_dir.name:
                with contextlib.suppress(OSError):
                    _rmtree_no_follow(_long(stale))
        project.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(fixtures, project)
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {
            "result": "environment_unavailable",
            "summary": f"cannot create the project folder under {base.parent}: {type(exc).__name__}",
        }
    result_file = ev / "result.json"
    benv = dict(env)
    benv.update(
        {
            "PYTHONPATH": str(lab.repo / "src"),
            "PYTHONIOENCODING": "utf-8",
            "MPLCONFIGDIR": str(run_dir / "work" / "mpl"),
        }
    )
    argv = [
        str(py),
        str(driver),
        "--mode",
        plan["driver_mode"],
        "--python",
        str(py),
        "--figures",
        str(project),
        "--work",
        str(work),
        "--mplconfigdir",
        benv["MPLCONFIGDIR"],
        "--rounds",
        str(RENDER_BENCH_ROUNDS),
        "--cold-runs",
        str(RENDER_BENCH_COLD_RUNS),
        "--planes",
        "python",
        "--result",
        str(result_file),
    ]
    if worker_python:
        argv += ["--worker-python", worker_python]
    # 探针对照：Lab venv 的解释器、别名入口、别名背后的真实 exe（装了才有）——「是不是别名入口慢」直接看 import_sys 这一项
    probes = [str(py)]
    for extra in (store_python_path(env), alias_runtime_python_path(env)):
        if extra is not None:
            probes.append(str(extra))
    for pp in dict.fromkeys(probes):
        argv += ["--probe-python", pp]
    try:
        step = _run_logged(argv, lab.repo, benv, ev / "driver", RENDER_BENCH_TIMEOUT_S - 300)
        data: dict = {}
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(result_file.read_text(encoding="utf-8"))
    finally:
        with contextlib.suppress(OSError):
            _rmtree_no_follow(_long(base))
    errors = data.get("errors") or []
    rot = data.get("rotation") or []
    cold = data.get("cold") or []
    summary_rows = [
        {
            "scripts": r["scripts"],
            "cold": f"{r['cold_count']}/{r['renders']}",
            "lru_evictions": r["lru_evictions"],
            "server_ms_median": r["server_ms"]["median"],
            "server_ms_p90": r["server_ms"]["p90"],
        }
        for p in rot
        for r in p.get("sets", [])
    ]
    if not data:
        return {
            "result": "error",
            "summary": f"driver wrote no result (exit={step.get('exit_code')}, timed_out={step.get('timed_out')})",
            "step": step,
        }
    got = bool(rot or cold or data.get("probe"))
    return {
        "result": "error" if errors or not got else "passed",
        "summary": f"{mode}: rotation sets={len(summary_rows)} cold planes={len(cold)} probes={len(data.get('probe') or [])}"
        + (f"; errors={len(errors)}" if errors else ""),
        "mode": mode,
        "project_path_len": len(str(project)),
        "worker_python": worker_python,
        "rotation_summary": summary_rows,
        "bench": data,
        "evidence": "evidence/render-bench",
        "step": step,
    }


def _scrub(folder: Path, needle: str) -> list[str]:
    """兜底：哪怕宿主把凭据回显进了日志，也在落成证据前抹掉。返回读不了 / 写不回的文件（宿主的后台进程还开着它：
    WorkBuddy 自动更新把安装包下进 TEMP，Lab run 20261028T114129Z-d49586 读它 Errno 22 崩了整个 agent）——
    调用方决定这算不算没抹干净，这里不让一个文件中断收尾。"""
    if len(needle or "") < 8 or not folder.is_dir():
        # 没有真 key 的格用占位 "\0"（key_placeholder）：拿它去抹会把每个二进制文件里的 NUL 都换掉——Lab run
        # 20261028T124404Z-2a15f4 就这样写坏了 Tavotto 的 SQLite（第二次起渲染服务崩在 ai_history）
        return []
    raw = needle.encode()
    skipped: list[str] = []
    for p in folder.rglob("*"):
        try:
            if p.is_file():
                data = p.read_bytes()
                if raw in data:
                    p.write_bytes(data.replace(raw, b"<redacted>"))
        except OSError:
            skipped.append(str(p.relative_to(folder)))
    return skipped


MODEL_KEY_SHAPE_RE = re.compile(r"^[A-Za-z0-9_\-\.]{16,200}$")


def read_model_conf(stream) -> dict | str:
    """stdin 上一行 JSON：{"provider", "base_url", "api_key", "model"?}。返回 dict 或错误文本。"""
    raw = stream.read(8192)
    try:
        d = json.loads(raw)
    except ValueError:
        return "model config on stdin is not JSON"
    if not isinstance(d, dict) or not MODEL_KEY_SHAPE_RE.fullmatch(str(d.get("api_key", ""))):
        return "model config needs a plausible api_key"
    if not str(d.get("base_url", "")).startswith("https://"):
        return "model config base_url must be https"
    return d


def _evidence_list(run_dir: Path) -> list[dict]:
    out = []
    ev = run_dir / "evidence"
    if ev.is_dir():
        for p in sorted(ev.rglob("*")):
            if p.is_file():
                out.append(
                    {
                        "path": p.relative_to(run_dir).as_posix(),
                        "bytes": p.stat().st_size,
                        "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                    }
                )
    return out


def repo_head(lab: Lab) -> str | None:
    if not (lab.repo / ".git").exists():
        return None
    out = subprocess.run(
        [GIT, "-C", str(lab.repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        env=base_env(lab),
    )
    return out.stdout.strip() if out.returncode == 0 else None


def known_main(lab: Lab) -> str | None:
    if not (lab.repo / ".git").exists():
        return None
    out = subprocess.run(
        [GIT, "-C", str(lab.repo), "rev-parse", "-q", "--verify", "refs/winlab/main"],
        capture_output=True,
        env=base_env(lab),
        text=True,
    )
    return out.stdout.strip() if out.returncode == 0 else None


def fonts_ok(lab: Lab) -> bool:
    py = lab.venv_python() if lab.venv_python().exists() else Path(BASE_PYTHON)
    if not (lab.repo / "scripts" / "fetch_fonts.py").exists() or not lab.fonts.is_dir():
        return False
    out = subprocess.run(
        [str(py), "scripts/fetch_fonts.py", "--dest", str(lab.fonts), "--check"],
        cwd=lab.repo,
        capture_output=True,
        env=base_env(lab),
    )
    return out.returncode == 0


FONT_MEMBER_RE = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_. -]+)*$")


def receive_fonts(lab: Lab, data: bytes) -> dict:
    """Mac 核过 sha256 的字体（`fetch_fonts.py --check` 全绿）打成 zip 经 stdin 送来；这里只做安全解包，
    逐文件 sha256 由随后的 `fetch_fonts.py --check` 按 allowlist 复核。"""
    import io
    import zipfile

    staging = lab.cache / "fonts.incoming"
    if staging.exists():
        _rmtree_no_follow(staging)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():
                continue
            if not FONT_MEMBER_RE.fullmatch(name) or ".." in name.split("/"):
                _rmtree_no_follow(staging)
                return {"result": "error", "summary": f"refused zip member {name!r}"}
            dest = staging / Path(*name.split("/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
    if lab.fonts.exists():
        _rmtree_no_follow(lab.fonts)
    staging.rename(lab.fonts)
    return {
        "result": "passed",
        "summary": "fonts received",
        "files": sum(1 for p in lab.fonts.rglob("*") if p.is_file()),
    }


# --- installer 任务的验收判定（第一期，质量体系升级 ③）：判定全在这里，PowerShell 只如实逐步输出 -------------
#: 旧包不认识新 smoke_app.py 传来的参数（0.18.0 不认 --ssl-selftest，2026-10-24 实测）：这是「验证器与旧包不兼容」，
#: 不是升级失败。只对 smoke:from 这一步认。
SMOKE_ARG_REJECTED_RE = re.compile(
    r"unrecogni[sz]ed arguments?|unexpected argument|unknown (?:option|argument|flag|command)"
    r"|no such option|invalid choice",
    re.IGNORECASE,
)
INSTALLER_LEDGER_NAME = "installer-ledger.json"
_INSTALLER_LAYOUT = (
    "sidecar",
    "bundled:runtime\\python.exe",
    "bundled:runtime\\runtime-manifest.json",
    "bundled:tavotto-workerd.exe",
    "license",
)


def installer_required_steps(upgrade: bool) -> list[str]:
    """这个场景必须出现的步骤名（与 installer-check.ps1 同源；test_winlab 逐项对拍）。缺任何一项 = 记录不完整。"""

    def layout(label: str) -> list[str]:
        return [f"{kind}:{label}" for kind in _INSTALLER_LAYOUT]

    req = ["preflight:identity"]
    if upgrade:
        req += ["install:from", "registry:from", "channel:from", *layout("from"), "smoke:from"]
        req += ["user-data-before-upgrade"]
    req += ["install:new", "registry:new", "channel:new", *layout("new")]
    if upgrade:
        req += ["version-changed", "target-version", "uninstall-entry-single", "state-key-kept"]
        req += ["user-data-dir:config"]
    req += [
        "shell-starts-sidecar:new",
        "kill-shell:new",
        "sidecar-follows-shell-exit:new",
        "smoke:new",
        "reinstall",
        *layout("reinstall"),
        "smoke:reinstall",
        "hosts-connected",
        "hosts-kept:manual-upgrade",
        # 成功的运行里卸载由 Check-Hosts 完成（hosts-removed:uninstall 已核 uninstall.exe 消失），之后的
        # Uninstall-All 'after' 找不到卸载项、只发 registry-clean:after，不会有 uninstall:after——不能把它列为必需
        "hosts-removed:uninstall",
        "registry-clean:after",
    ]
    return req


def _coexist_steps() -> tuple[str, ...]:
    def install(rnd: str, which: str) -> list[str]:
        return [f"{rnd}:install:{which}", f"{rnd}:identity:{which}"]

    def run(rnd: str, which: str) -> list[str]:
        return [f"{rnd}:start:{which}", f"{rnd}:stop:{which}"]

    return (
        "preflight:identity",
        *install("r1", "stable"),
        *install("r1", "beta"),
        "r1:start:stable",
        "r1:editor-connected",
        "r1:stable-running:beta-installed",
        "r1:stable-owns:beta-installed",
        "r1:start:beta-alongside",
        "r1:both-running",
        "r1:stop:beta",
        "r1:stable-running:beta-closed",
        "r1-inuse:uninstall:beta",
        "r1-inuse:stable-running:beta-uninstalled",
        *install("r1-inuse", "beta"),
        "r1:stop:stable",
        *run("r1", "beta-alone"),
        "r1:data:stable-untouched-by-beta",
        *run("r1", "stable-alone"),
        "r1:data:beta-untouched-by-stable",
        "r1:uninstall:beta",
        "r1:data:stable-untouched-by-beta-uninstall",
        "r1:stable-owns:beta-uninstalled",
        "r1:license-kept",
        *run("r1", "stable-after"),
        "r1:uninstall:stable",
        "r1:stable-owns:stable-uninstalled",
        *install("r2", "beta"),
        "r2:stable-owns:beta-only",
        *install("r2", "stable"),
        "r2:stable-owns:stable-installed",
        *run("r2", "beta"),
        *run("r2", "stable"),
        "r2:both-running",
        "r2:uninstall:stable",
        "r2:beta-running:stable-uninstalled",
        "r2:stable-owns:stable-uninstalled",
        "r2:license-kept",
        *run("r2", "beta-after"),
        "r2:uninstall:beta",
        "config-kept",
        "registry-clean",
    )


#: `coexist-check.ps1` 一次完整运行必须出现的步骤（与脚本逐项对拍，tests/test_winlab_coexist.py）。
COEXIST_STEPS = _coexist_steps()


def parse_installer_output(text: str) -> tuple[list[dict], int]:
    """逐行读 PowerShell 的 JSON 步骤行；返回（步骤，坏行数）。以 `{` 开头却解析不了的行 = 被截断，要计数。"""
    steps: list[dict] = []
    malformed = 0
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if isinstance(obj, dict) and "step" in obj:
            steps.append(obj)
        else:
            malformed += 1
    return steps, malformed


def judge_installer_steps(
    steps: list[dict],
    *,
    upgrade: bool,
    malformed: int = 0,
    exit_code: int | None = 0,
    timed_out: bool = False,
    required_steps: tuple[str, ...] | None = None,
) -> dict:
    """步骤记录 → 结论（`required_steps` 给别的场景换一份必需步骤，如 COEXIST_STEPS）。passed 只在：必需步骤齐全、`finished` 是最后一行且计数吻合、没有坏行、退出码 0、
    没有失败步、没有阻断性的未核实项。其余一律不是 passed。"""
    status: dict[str, str] = {}
    for s in steps:
        name = str(s.get("step"))
        cause = str(s.get("cause") or "")
        detail = str(s.get("detail") or "")
        if s.get("ok"):
            st = "ok"
        elif name == "smoke:from" and SMOKE_ARG_REJECTED_RE.search(detail):
            st = "validator_incompatible"
        elif cause == "unverified":
            st = "unverified"
        elif cause == "noted":
            st = "noted"
        else:
            st = "failed"
        # 同名步骤出现多次：最坏的那次算数
        order = ("ok", "noted", "unverified", "validator_incompatible", "failed")
        if name not in status or order.index(st) > order.index(status[name]):
            status[name] = st
    names = [str(s.get("step")) for s in steps]
    required = (
        list(required_steps) if required_steps is not None else installer_required_steps(upgrade)
    )
    for n in list(status):
        if n.startswith("user-data-dir:") and status[n] == "ok":
            label = n.split(":", 1)[1]
            required += [f"user-data-kept:{label}", f"cleanup:marker:{label}"]
    missing = [n for n in required if n not in names]
    body = [s for s in steps if s.get("step") != "finished"]
    fin = steps[-1] if steps and steps[-1].get("step") == "finished" else None
    m = re.fullmatch(r"steps=(\d+)", str((fin or {}).get("detail", "")))
    count_ok = bool(fin and fin.get("ok") and m and int(m.group(1)) == len(body))
    incomplete = []
    if not count_ok:
        incomplete.append("no complete `finished` record (output cut short or script died)")
    if malformed:
        incomplete.append(f"{malformed} unreadable step line(s)")
    if missing:
        incomplete.append(f"missing steps: {missing}")
    if exit_code not in (0, None):
        incomplete.append(f"installer-check exit code {exit_code}")
    failed = [n for n, st in status.items() if st == "failed"]
    unverified = sorted(
        n for n, st in status.items() if st in ("unverified", "validator_incompatible", "noted")
    )
    base = {
        "step_status": status,
        "missing_steps": missing,
        "unverified_steps": unverified,
        "incomplete": incomplete,
    }
    ok_n = sum(1 for v in status.values() if v == "ok")
    tally = f"{ok_n}/{len(status)} steps ok"
    if timed_out:
        return {"result": "error", "summary": "installer check timed out", **base}
    if not steps:
        return {"result": "error", "summary": "installer check produced no steps", **base}
    if status.get("preflight:identity") == "failed":
        return {
            "result": "environment_unavailable",
            "summary": "stopped before any change: an existing Tavotto install or process is not owned by this executor",
            **base,
        }
    if failed:
        early = failed == ["aborted"] and len(steps) < 4
        return {
            "result": "error" if early else "failed",
            "summary": f"{tally}; failed: {failed}"
            + (f"; also incomplete: {incomplete}" if incomplete else ""),
            **base,
        }
    if incomplete:
        return {
            "result": "failed",
            "summary": f"{tally}; INCOMPLETE record, not a pass: {incomplete}",
            **base,
        }
    if any(status[n] == "validator_incompatible" for n in status):
        return {
            "result": "environment_unavailable",
            "summary": f"{tally}; the old package rejected this repo's smoke_app.py arguments (validator compatibility, not an upgrade failure): use a --ref source matching the old package for that step",
            **base,
        }
    if any(status[n] == "unverified" for n in status):
        return {
            "result": "not_run",
            "summary": f"{tally}; not verified: {[n for n in status if status[n] == 'unverified']}",
            **base,
        }
    return {"result": "passed", "summary": tally, **base}


def _norm_loc(value: object) -> str:
    return str(value or "").strip().strip('"').rstrip("\\/").casefold()


def read_installer_ledger(lab: Lab) -> list[dict]:
    """本执行器装过、仍应在机器上的安装（键名 + 位置 + 显示名）。读不出来 = 空：宁可拦下也不放行。"""
    try:
        raw = json.loads((lab.state / INSTALLER_LEDGER_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = raw.get("entries") if isinstance(raw, dict) else None
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def write_installer_ledger(lab: Lab, run_id: str, installs: list[dict]) -> None:
    lab.state.mkdir(parents=True, exist_ok=True)
    entries = [
        {
            "key": i.get("key"),
            "display_name": i.get("DisplayName"),
            "install_location": _norm_loc(i.get("InstallLocation")),
            "run_id": run_id,
        }
        for i in installs
    ]
    (lab.state / INSTALLER_LEDGER_NAME).write_text(
        json.dumps({"entries": entries}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def installer_preflight(installs: list[dict], ledger: list[dict]) -> dict:
    """已有的 Tavotto* 安装逐条对账本：键名、安装位置、显示名三者都对得上才算「本执行器装的」。
    对不上的（含没有安装位置的、Beta 等名字相近的）一律是身份不明——整个任务停下，什么都不改。"""
    owned, unknown = [], []
    for inst in installs:
        hit = any(
            str(e.get("key", "")).casefold() == str(inst.get("key", "")).casefold()
            and _norm_loc(e.get("install_location")) == _norm_loc(inst.get("InstallLocation"))
            and str(e.get("display_name", "")).casefold()
            == str(inst.get("DisplayName", "")).casefold()
            for e in ledger
        )
        (owned if hit else unknown).append(inst)
    return {"ok": not unknown, "owned_keys": [i["key"] for i in owned], "unknown": unknown}


def pick_user_data_dir(
    names: list[str], root: str, expected: str = "Tavotto"
) -> tuple[str | None, str]:
    """用户数据目录只认 `<root>\\Tavotto`（engine/config.py 的规则）：不按通配取第一个。
    `Tavotto Beta`、`com.tavotto.*`、`Tavotto-old` 之类名字相近的是别人的目录，不选。
    大小写不同的同名目录有两个（区分大小写的文件系统）= 身份不明，返回 None。"""
    hits = sorted({n for n in names if n.casefold() == expected.casefold()})
    if len(hits) > 1:
        return None, f"ambiguous: {hits}"
    if hits:
        return str(PureWindowsPath(root) / hits[0]), "existing"
    return str(PureWindowsPath(root) / expected), "absent (the product creates it on first run)"


def resolve_installer_user_dirs(env: dict, listdir=os.listdir, expected: str = "Tavotto") -> dict:
    out: dict = {}
    for key, var in (("config", "APPDATA"), ("data", "LOCALAPPDATA")):
        root = env.get(var) or ""
        if not root:
            out[key] = (None, f"{var} not set")
            continue
        try:
            names = [n for n in listdir(root)]
        except OSError:
            names = []
        out[key] = pick_user_data_dir(names, root, expected)
    return out


def expected_target_version(lab: Lab) -> str | None:
    """被验提交（--ref，应与安装包同源）里的应用版本；读不到就让升级的版本核对记 unverified，不猜。"""
    try:
        conf = json.loads((lab.repo / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ver = conf.get("version") if isinstance(conf, dict) else None
    return ver if isinstance(ver, str) and ver else None


def _hkcu_tavotto_entries() -> list[dict]:
    """HKCU 卸载项里一切名字带 tavotto 的（含 Beta、含没有 InstallLocation 的）：身份核对要看全，不是只看能用的。"""
    import winreg

    out: list[dict] = []
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            vals: dict = {"key": name}
            with winreg.OpenKey(root, name) as k:
                for v in ("DisplayName", "DisplayVersion", "InstallLocation"):
                    with contextlib.suppress(OSError):
                        vals[v] = winreg.QueryValueEx(k, v)[0]
            if "tavotto" in f"{name} {vals.get('DisplayName', '')}".casefold():
                out.append(vals)
    return out


def _version_from_steps(steps: list[dict], step: str) -> str | None:
    for s in steps:
        if s.get("step") == step:
            m = re.search(r"DisplayVersion=(\S+)", str(s.get("detail", "")))
            if m:
                return m.group(1)
    return None


def run_coexist_task(lab: Lab, run_dir: Path, env: dict, beta: str, stable: str) -> dict:
    setups = {}
    for label, name in (("beta", beta), ("stable", stable)):
        path, err = package_path(lab, name)
        if err:
            return {"result": "environment_unavailable", "summary": err}
        setups[label] = path
    packages = {
        label: {"name": path.name, "sha256": _file_sha256(path)} for label, path in setups.items()
    }
    installs = _hkcu_tavotto_entries()
    pre = installer_preflight(installs, read_installer_ledger(lab))
    if not pre["ok"]:
        return {
            "result": "environment_unavailable",
            "summary": "stopped before any change: Tavotto install(s) this executor did not install: "
            + "; ".join(f"{u.get('DisplayName')} [{u.get('key')}]" for u in pre["unknown"]),
            "packages": packages,
        }
    out = run_dir / "evidence" / "coexist-check"
    argv = [
        r"C:\Program Files\PowerShell\7\pwsh.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(Path(__file__).resolve().parent / "coexist-check.ps1"),
        "-Stable",
        str(setups["stable"]),
        "-Beta",
        str(setups["beta"]),
        "-Evidence",
        str(run_dir / "evidence" / "coexist"),
        "-OwnedKeys",
        ",".join(pre["owned_keys"]),
    ]
    try:
        step = _run_logged(argv, lab.repo, env, out, 2300)
    finally:
        left = _hkcu_tavotto_entries()
        write_installer_ledger(lab, run_dir.name, left)
    steps, malformed = parse_installer_output(
        Path(f"{out}.stdout.log").read_text(encoding="utf-8", errors="replace")
    )
    verdict = judge_installer_steps(
        steps,
        upgrade=False,
        malformed=malformed,
        exit_code=step.get("exit_code"),
        timed_out=bool(step.get("timed_out")),
        required_steps=COEXIST_STEPS,
    )
    return {
        **verdict,
        "packages": packages,
        "steps": steps,
        "installs_left": [{"key": i.get("key"), "name": i.get("DisplayName")} for i in left],
    }


def run_installer_task(lab: Lab, run_dir: Path, env: dict, package: str, frm: str | None) -> dict:
    setup, err = package_path(lab, package)
    if err:
        return {"result": "environment_unavailable", "summary": err}
    old = None
    if frm:
        old, err = package_path(lab, frm)
        if err:
            return {"result": "environment_unavailable", "summary": err}
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    run_id = run_dir.name
    # 身份核对在任何改动之前：不是本执行器装的 Tavotto 安装 = 停，不碰
    installs = _hkcu_tavotto_entries()
    pre = installer_preflight(installs, read_installer_ledger(lab))
    packages = {
        "new": {"name": package, "sha256": _file_sha256(setup)},
        **({"from": {"name": frm, "sha256": _file_sha256(old)}} if old and frm else {}),
    }
    if not pre["ok"]:
        return {
            "result": "environment_unavailable",
            "summary": "stopped before any change: Tavotto install(s) this executor did not install: "
            + "; ".join(f"{u.get('DisplayName')} [{u.get('key')}]" for u in pre["unknown"]),
            "preflight": {"ok": False, "unknown_installs": pre["unknown"]},
            "packages": packages,
            "unverified_steps": ["every installer step (nothing was run)"],
        }
    # 两个通道的目录都交给脚本：用哪一套由装出来的那一份决定（ADR 0234），不靠包名猜
    dirs = resolve_installer_user_dirs(env)
    beta_dirs = resolve_installer_user_dirs(env, expected="Tavotto Beta")
    target = expected_target_version(lab)
    pwsh = r"C:\Program Files\PowerShell\7\pwsh.exe"
    script = Path(__file__).resolve().parent / "installer-check.ps1"
    ev = run_dir / "evidence" / "installer"
    argv = [
        pwsh,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(script),
        "-Setup",
        str(setup),
        "-Repo",
        str(lab.repo),
        "-Python",
        str(py),
        "-Evidence",
        str(ev),
        "-RunId",
        run_id,
        "-OwnedKeys",
        ",".join(pre["owned_keys"]),
        "-ConfigDir",
        dirs["config"][0] or "",
        "-DataDir",
        dirs["data"][0] or "",
        "-BetaConfigDir",
        beta_dirs["config"][0] or "",
        "-BetaDataDir",
        beta_dirs["data"][0] or "",
    ]
    if target and frm:
        argv += ["-ExpectVersion", target]
    if old:
        argv += ["-From", str(old)]
    try:
        step = _run_logged(argv, lab.repo, env, run_dir / "evidence" / "installer-check", 3500)
    finally:
        # 不论怎么结束，机器上还剩的 Tavotto 安装都是这次（或之前被核过的）运行装的：记进账本，下次对账用
        left = _hkcu_tavotto_entries()
        write_installer_ledger(lab, run_id, left)
    log = Path(f"{run_dir / 'evidence' / 'installer-check'}.stdout.log")
    steps, malformed = parse_installer_output(log.read_text(encoding="utf-8", errors="replace"))
    verdict = judge_installer_steps(
        steps,
        upgrade=bool(old),
        malformed=malformed,
        exit_code=step.get("exit_code"),
        timed_out=bool(step.get("timed_out")),
    )
    if any(
        s.get("step") == "channel:new" and str(s.get("detail", "")).startswith("channel=beta ")
        for s in steps
    ):
        dirs = beta_dirs
    for label in ("from", "new"):
        v = _version_from_steps(steps, f"registry:{label}")
        if v and label in packages:
            packages[label]["version"] = v
    cleanup = {
        "installs_left": [
            {"key": i.get("key"), "name": i.get("DisplayName"), "version": i.get("DisplayVersion")}
            for i in left
        ],
        "steps": {
            s["step"]: bool(s.get("ok"))
            for s in steps
            if str(s.get("step", "")).startswith(("uninstall:", "registry-clean:", "cleanup:"))
        },
    }
    return {
        **verdict,
        "package": package,
        "from": frm,
        "packages": packages,
        "target_version": target if frm else None,
        "user_data_dirs": {k: {"path": v[0], "note": v[1]} for k, v in dirs.items()},
        "cleanup": cleanup,
        # 只记录、不参与通过与否：PR 构建的包没有签名，发版前看这里是不是 Valid
        "signature": authenticode(setup),
        "steps": steps,
    }


# ----------------------------------------------------------------------------- 交互会话
GUI_TASK = "TavottoLab-GUI"
GUI_START_WAIT_S = 60
WEBVIEW2_RT_KEY = (
    r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
)
WEBVIEW2_POLICY_KEY = r"SOFTWARE\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
DEBUG_PORT = 9222


def ensure_gui_task(lab: Lab) -> dict:
    """tavotto-lab 名下的计划任务：只在它已登录的交互会话里运行（/IT），动作是 gui_host.py。幂等。"""
    host = Path(__file__).resolve().parent / "gui_host.py"
    tr = f'"{BASE_PYTHON}" -I "{host}"'
    out = subprocess.run(
        [
            "schtasks",
            "/Create",
            "/TN",
            GUI_TASK,
            "/TR",
            tr,
            "/SC",
            "ONCE",
            "/ST",
            "00:00",
            "/IT",
            "/RL",
            "LIMITED",
            "/F",
        ],
        capture_output=True,
        text=True,
        errors="replace",
    )
    return {"exit_code": out.returncode}


#: 交互会话请求里密钥走的命名管道名（request.json 只带这个名字，不带值）
GUI_PIPE_RE = re.compile(r"^tavotto-winlab-[0-9a-f]{32}$")
GUI_PIPE_DIR = "\\\\.\\pipe\\"


def split_secret_env(env: dict, secret_values: list[str]) -> tuple[dict, dict]:
    """env → (公开部分, 密钥部分)：值里含有任何一个密钥字符串的项一律归密钥部分，不看变量名。"""
    secret_values = [v for v in secret_values if v]
    public, secret = {}, {}
    for k, v in env.items():
        (secret if any(sv in str(v) for sv in secret_values) else public)[k] = v
    return public, secret


def _pipe_path(name: str) -> str:
    return GUI_PIPE_DIR + name


class SecretPipe:
    """把一小份密钥环境交给交互会话里的 gui_host，**不落盘**：session 0 的 agent 建一个只给 tavotto-lab 的
    命名管道（单实例、拒绝远程客户端），写一次；gui_host 读一次就关。request.json 里只有管道名。
    Windows 专用；测试里 `agent._open_secret_pipe` 换成假的。"""

    def __init__(self, payload: dict):
        self.name = "tavotto-winlab-" + secrets.token_hex(16)
        self._data = json.dumps(payload).encode("utf-8")
        self._handle = None
        self.delivered = False
        self.error: str | None = None
        self._thread = None
        self._lock = threading.Lock()

    def start(self) -> SecretPipe:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CreateNamedPipeW.restype = wintypes.HANDLE
        k32.CreateNamedPipeW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k32.WriteFile.argtypes = [
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        ]
        k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        adv.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        adv.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        adv.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
            wintypes.LPVOID,
        ]

        # ACL 只给当前用户（tavotto-lab）：取自己的 SID，DACL 受保护、只有这一条允许项
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(
            k32.GetCurrentProcess(), 0x8, ctypes.byref(token)
        ):  # TOKEN_QUERY
            raise OSError(ctypes.get_last_error(), "OpenProcessToken")
        need = wintypes.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(need))  # TokenUser
        buf = ctypes.create_string_buffer(need.value)
        if not adv.GetTokenInformation(token, 1, buf, need, ctypes.byref(need)):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation")
        k32.CloseHandle(token)
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        sid_str = wintypes.LPWSTR()
        if not adv.ConvertSidToStringSidW(sid_ptr, ctypes.byref(sid_str)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSid")
        sddl = f"D:P(A;;FA;;;{sid_str.value})"

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [
                ("nLength", wintypes.DWORD),
                ("lpSecurityDescriptor", wintypes.LPVOID),
                ("bInheritHandle", wintypes.BOOL),
            ]

        psd = wintypes.LPVOID()
        if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(psd), None
        ):
            raise OSError(ctypes.get_last_error(), "ConvertStringSecurityDescriptor")
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), psd, False)
        # PIPE_ACCESS_OUTBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE；字节流、阻塞、拒绝远程客户端
        handle = k32.CreateNamedPipeW(
            _pipe_path(self.name),
            0x2 | 0x00080000,
            0x0 | 0x0 | 0x8,
            1,
            65536,
            65536,
            0,
            ctypes.byref(sa),
        )
        if handle in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_last_error(), "CreateNamedPipe")
        self._handle = handle

        def serve() -> None:
            ok = k32.ConnectNamedPipe(handle, None) or ctypes.get_last_error() == 535
            if not ok:
                self.error = f"ConnectNamedPipe winerror={ctypes.get_last_error()}"
                return
            written = wintypes.DWORD()
            if k32.WriteFile(handle, self._data, len(self._data), ctypes.byref(written), None):
                self.delivered = bool(k32.FlushFileBuffers(handle)) and written.value == len(
                    self._data
                )
            else:
                self.error = f"WriteFile winerror={ctypes.get_last_error()}"
            # 直接关句柄、不 DisconnectNamedPipe：断开后读端下一次 read 得 ERROR_PIPE_NOT_CONNECTED
            # （CRT 映射成 errno 22），关掉则是 ERROR_BROKEN_PIPE = 正常 EOF；管道名随之消失，只能读一次
            with self._lock:
                k32.CloseHandle(handle)
                self._handle = None

        self._k32 = k32
        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        """没人来读时（交互会话不在）：自己连一下把阻塞中的 ConnectNamedPipe 放走，再关句柄。"""
        if self._handle is None and self._thread is None:
            return
        if self._thread is not None and self._thread.is_alive():
            with contextlib.suppress(OSError):
                open(_pipe_path(self.name), "rb").close()  # noqa: SIM115
            self._thread.join(timeout=5)
        with self._lock:
            if self._handle is not None:
                self._k32.CloseHandle(self._handle)
                self._handle = None
        self._data = b""


def _open_secret_pipe(payload: dict) -> SecretPipe:
    return SecretPipe(payload).start()


def read_secret_pipe(name: str) -> dict:
    """gui_host 一侧：读一次、关掉。管道名必须是 agent 生成的形状（不接受任意路径）。"""
    if not GUI_PIPE_RE.fullmatch(name):
        raise ValueError("bad secret pipe name")
    last: OSError | None = None
    for _ in range(50):
        try:
            with open(_pipe_path(name), "rb") as f:
                return json.loads(f.read(65536).decode("utf-8"))
        except OSError as exc:  # ERROR_PIPE_BUSY：agent 那一端刚好还没进入等待
            last = exc
            time.sleep(0.2)
    raise last or OSError("secret pipe unreadable")


def run_in_gui(
    lab: Lab,
    run_id: str,
    argv: list[str],
    cwd: Path,
    env: dict,
    out_prefix: Path,
    timeout: float,
    secret_env: dict | None = None,
) -> dict:
    """把一条登记过的命令交给交互会话执行（gui_host.py），等结果。会话不在就 environment_unavailable——
    绝不退回 session 0 里假装跑过。`env` 会明文写进 request.json，**不许装密钥**：密钥放 `secret_env`，
    经命名管道交给 gui_host（只给 tavotto-lab，读一次即关，不落盘）。"""
    gui = lab.state / "gui"
    gui.mkdir(parents=True, exist_ok=True)
    reg = ensure_gui_task(lab)
    if reg["exit_code"] != 0:
        return {"exit_code": None, "gui": "task_register_failed"}
    pipe = _open_secret_pipe(secret_env) if secret_env else None
    try:
        res = _run_in_gui_request(lab, gui, run_id, argv, cwd, env, out_prefix, timeout, pipe)
        if pipe is not None:  # 诊断：只记结果与错误码，不含内容
            res["secret_pipe"] = {"delivered": pipe.delivered, "error": pipe.error}
        return res
    finally:
        if pipe is not None:
            pipe.close()


def _run_in_gui_request(lab, gui, run_id, argv, cwd, env, out_prefix, timeout, pipe) -> dict:
    req = {
        "run_id": run_id,
        "argv": argv,
        "cwd": str(cwd),
        "env": env,
        "timeout": timeout,
        "out_prefix": str(out_prefix),
        "written": time.time(),
    }
    if pipe is not None:
        req["env_pipe"] = pipe.name
    tmp = gui / "request.json.tmp"
    tmp.write_text(json.dumps(req), encoding="utf-8")
    os.replace(tmp, gui / "request.json")
    subprocess.run(["schtasks", "/Run", "/TN", GUI_TASK], capture_output=True)
    started = gui / f"{run_id}.started"
    deadline = time.monotonic() + GUI_START_WAIT_S
    while not started.exists():
        if time.monotonic() > deadline:
            (gui / "request.json").unlink(missing_ok=True)
            return {"exit_code": None, "gui": "no_interactive_session"}
        time.sleep(1)
    info = json.loads(started.read_text(encoding="utf-8"))
    result_path = gui / f"{run_id}.result.json"
    deadline = time.monotonic() + timeout + 120
    while not result_path.exists():
        if time.monotonic() > deadline:
            (gui / f"{run_id}.stop").write_text("timeout", encoding="utf-8")
            return {
                "exit_code": None,
                "timed_out": True,
                "gui": "no_result",
                "session_id": info.get("session_id"),
            }
        time.sleep(2)
    res = json.loads(result_path.read_text(encoding="utf-8"))
    for f in (started, result_path):
        f.unlink(missing_ok=True)
    res["gui"] = "ran"
    return res


def _hkcu_installs() -> list[dict]:
    import winreg

    out = []
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            vals = {}
            # 卸载器正在跑时，项可能在枚举到打开之间就没了
            with contextlib.suppress(OSError), winreg.OpenKey(root, name) as k:
                for v in ("DisplayName", "DisplayVersion", "InstallLocation"):
                    with contextlib.suppress(OSError):
                        vals[v] = winreg.QueryValueEx(k, v)[0]
            if str(vals.get("DisplayName", "")).startswith("Tavotto") and vals.get(
                "InstallLocation"
            ):
                vals["InstallLocation"] = str(vals["InstallLocation"]).strip('"')
                out.append(vals)
    return out


def install_package(setup: Path) -> dict:
    subprocess.run([str(setup), "/S"], capture_output=True, timeout=900)
    found = _hkcu_installs()
    if not found:
        return {"ok": False}
    inst = Path(found[-1]["InstallLocation"])
    shells = [p for p in inst.glob("*.exe") if p.name.lower().startswith("tavotto")]
    return {
        "ok": bool(shells),
        "shell": str(shells[0]) if shells else None,
        "version": found[-1].get("DisplayVersion"),
        "name": found[-1].get("DisplayName"),
    }


#: 等一次静默卸载收尾的轮询次数（每次 0.5 s）
UNINSTALL_WAIT_POLLS = 240


def uninstall_all() -> bool:
    for ent in _hkcu_installs():
        loc = ent["InstallLocation"]
        u = Path(loc) / "uninstall.exe"
        if u.exists():
            subprocess.run([str(u), "/S"], capture_output=True, timeout=600)
            # NSIS 卸载器会从 %TEMP% 重新拉起自己。卸载段先删 uninstall.exe，之后才删快捷方式、最后删卸载登记：
            # 只等文件消失就收场，任务结束时会把还在跑的卸载器一起结束掉，留下登记与快捷方式
            for _ in range(UNINSTALL_WAIT_POLLS):
                if not u.exists() and all(e["InstallLocation"] != loc for e in _hkcu_installs()):
                    break
                time.sleep(0.5)
    return not _hkcu_installs()


def _reports_unclean_uninstall(task):
    """任务收尾那次 `uninstall_all()` 没卸干净时写进结论（不改 result）。被包的任务把它的返回值放进 `cleanup`。"""

    @functools.wraps(task)
    def run(*args, **kwargs):
        cleanup: list[bool] = []
        out = task(*args, cleanup=cleanup, **kwargs)
        if not all(cleanup):
            left: list[str] = []
            with contextlib.suppress(ImportError, OSError):
                left = sorted(str(e.get("DisplayName")) for e in _hkcu_installs())
            out["uninstall_left"] = left
            out["summary"] = f"{out.get('summary', '')}；清理失败：最终卸载未卸干净 {left}"
        return out

    return run


def webview2_policy_ok(shell: Path) -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WEBVIEW2_POLICY_KEY) as k:
            value = winreg.QueryValueEx(k, shell.name)[0]
    except OSError:
        return False
    return f"--remote-debugging-port={DEBUG_PORT}" in str(value)


def ensure_msedgedriver(lab: Lab, env: dict) -> tuple[Path | None, str]:
    """与本机 WebView2 Runtime 同版本的 msedgedriver（微软下载点直连），核 Authenticode 与版本号后缓存。"""
    import winreg
    import zipfile

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WEBVIEW2_RT_KEY) as k:
            rt = str(winreg.QueryValueEx(k, "pv")[0])
    except OSError:
        return None, "cannot read the WebView2 Runtime version"
    if not re.fullmatch(r"\d+(\.\d+){3}", rt):
        return None, f"odd WebView2 version {rt!r}"
    d = lab.cache / "msedgedriver" / rt
    drv = d / "msedgedriver.exe"
    if not drv.exists():
        d.mkdir(parents=True, exist_ok=True)
        z = d / "edgedriver_win64.zip"
        with _opener("direct").open(
            f"https://msedgedriver.microsoft.com/{rt}/edgedriver_win64.zip", timeout=300
        ) as r:
            z.write_bytes(r.read())
        with zipfile.ZipFile(z) as zf:
            zf.extract("msedgedriver.exe", d)
        z.unlink()
    pwsh = r"C:\Program Files\PowerShell\7\pwsh.exe"
    sig = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-c",
            f"$s=Get-AuthenticodeSignature '{drv}'; \"$($s.Status)|$($s.SignerCertificate.Subject)\"",
        ],
        capture_output=True,
        text=True,
        errors="replace",
    ).stdout.strip()
    if not (sig.startswith("Valid|") and "O=Microsoft Corporation" in sig):
        drv.unlink(missing_ok=True)
        return None, f"msedgedriver signature check failed: {sig[:120]}"
    ver = _tool_version([str(drv), "--version"]) or ""
    if rt not in ver:
        return None, f"msedgedriver {ver!r} does not match WebView2 {rt}"
    return drv, rt


@_reports_unclean_uninstall
def run_desktop_window_task(
    lab: Lab, run_id: str, run_dir: Path, env: dict, package: str, *, cleanup: list[bool]
) -> dict:
    setup, err = package_path(lab, package)
    if err:
        return {"result": "environment_unavailable", "summary": err}
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    drv, rt = ensure_msedgedriver(lab, env)
    if drv is None:
        return {"result": "environment_unavailable", "summary": rt}
    uninstall_all()
    inst = install_package(setup)
    if not inst.get("ok"):
        return {
            "result": "error",
            "summary": "silent install did not produce a shell",
            "install": inst,
        }
    shell = Path(inst["shell"])
    try:
        if not webview2_policy_ok(shell):
            return {
                "result": "environment_unavailable",
                "summary": f"HKLM WebView2 debug-port policy missing for {shell.name}: run `winlab.py admin gui-setup`",
            }
        junit = run_dir / "evidence" / "junit.xml"
        genv = dict(env)
        genv.update(
            {
                "TAVOTTO_DESKTOP_EXE": str(shell),
                "TAVOTTO_MSEDGEDRIVER": str(drv),
                "TAVOTTO_DESKTOP_WINDOW_REQUIRED": "1",
                "TAVOTTO_WEBVIEW2_DEBUG_PORT": str(DEBUG_PORT),
                "TAVOTTO_DW_ARTIFACTS": str(run_dir / "evidence" / "desktop-window"),
                # 与 nightly 那一步同：失败信息与 xfail 理由是中文，别让代码页把它们转成 \uXXXX
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONPATH": str(lab.repo / "src"),
                "TEMP": str(run_dir / "work" / "tmp"),
                "TMP": str(run_dir / "work" / "tmp"),
            }
        )
        (run_dir / "work" / "tmp").mkdir(parents=True, exist_ok=True)
        argv = [
            str(py),
            "-m",
            "pytest",
            "tests/desktop_windows",
            "-p",
            "no:cacheprovider",
            "-v",
            "-rA",
            f"--junitxml={junit}",
        ]
        step = run_in_gui(lab, run_id, argv, lab.repo, genv, run_dir / "evidence" / "pytest", 1800)
    finally:
        cleanup.append(uninstall_all())
    if step.get("gui") == "no_interactive_session":
        return {
            "result": "environment_unavailable",
            "summary": "no interactive session for tavotto-lab (autologon off, or someone RDP'd in as it): run `winlab.py admin gui-setup` and reboot",
        }
    if step.get("gui") != "ran":
        return {"result": "error", "summary": f"gui bridge: {step.get('gui')}", "step": step}
    if not step.get("session_id"):
        # 会话 0 = 服务会话，没有用户桌面：那就不是真窗口验收
        return {
            "result": "error",
            "summary": f"gui host ran in session {step.get('session_id')}, not an interactive one",
            "step": step,
        }
    if step.get("timed_out"):
        return {"result": "error", "summary": "desktop window tests timed out", "step": step}
    result, summary, counts = av.judge_pytest(step, junit)
    return {
        "result": result,
        "summary": summary,
        "counts": counts,
        "step": step,
        "webview2": rt,
        "package": {"name": package, "version": inst.get("version"), "display": inst.get("name")},
        "session_id": step.get("session_id"),
        "failures": junit_failures(junit, lab.root),
    }


# ----------------------------------------------------------------------------- 桌面宿主 L2
@dataclass(frozen=True)
class DesktopHost:
    """一个桌面宿主的固定版本安装包。URL 与 SHA-256 取自 microsoft/winget-pkgs 的清单（经评审的公开来源），
    Lab 上下载后先核散列、再核 Authenticode；升级版本 = 改这里、走 PR。"""

    id: str
    name: str
    version: str
    #: 登记在 HKCU 卸载项里的 DisplayVersion（Lab 实测）；与 URL 里的 `version` 可以不同（TRAE 的构建号 ≠ 3.4.4）
    display_version: str
    url: str
    sha256: str
    #: 下载走哪条线路：国内 CDN 直连；海外 CDN 经 DMIT（用户 10-25 授权，只限这些安装包、一次一个）
    network: str
    #: inno | nsis | squirrel —— 决定静默安装 / 卸载参数
    installer: str
    #: HKCU 卸载项 DisplayName 的匹配（不区分大小写）
    display_re: str
    #: 主程序文件名（DisplayIcon 不指向 .exe 时在安装目录里找它）
    exe_name: str
    #: VS Code 系：用独立的 --user-data-dir / --extensions-dir 启动，不碰账户的真实配置
    vscode_like: bool = False
    #: VS Code 系：宿主注册的 URL 协议（扩展的 URI 入口 `<scheme>://<扩展>/open`）。空 = 只走命令面板：
    #: Cursor 打开扩展 URI 前弹模态确认框（run 20261026T134946Z-82ba4a），会挡住命令面板
    url_scheme: str = ""


_INNO_SILENT = (
    "/VERYSILENT",
    "/SUPPRESSMSGBOXES",
    "/NORESTART",
    "/SP-",
    "/CURRENTUSER",
    "/MERGETASKS=!runcode",
)
DESKTOP_HOSTS: dict[str, DesktopHost] = {
    h.id: h
    for h in (
        DesktopHost(
            id="vscode",
            name="Visual Studio Code",
            version="1.141.2",
            display_version="1.141.2",
            url="https://vscode.download.prss.microsoft.com/dbazure/download/stable/16507d91be0dc1ce4f94c04d4d0430210b8685d9/VSCodeUserSetup-x64-1.141.2.exe",
            sha256="9b9e7305bc5f2d9176dff8263ba146fc7b0d65ce1fb499271fd7746ec53d66ed",
            network="direct",
            installer="inno",
            display_re=r"^Microsoft Visual Studio Code",
            exe_name="Code.exe",
            vscode_like=True,
            url_scheme="vscode",
        ),
        DesktopHost(
            id="cursor",
            name="Cursor",
            version="3.20.14",
            display_version="3.20.14",
            url="https://downloads.cursor.com/production/67ac8ff8cc118b1eddcb5f2de564c20cffcae94d/win32/x64/user-setup/CursorUserSetup-x64-3.20.14.exe",
            sha256="67508e9be8187996f48328f16297b411487a2a74d9acff5625c90e656e7502dd",
            network="trojan",
            installer="inno",
            display_re=r"^Cursor",
            exe_name="Cursor.exe",
            vscode_like=True,
        ),
        DesktopHost(
            id="trae-cn",
            name="TRAE CN",
            version="2.3.93438",
            display_version="3.4.4",
            url="https://lf-cdn.trae.com.cn/obj/trae-com-cn/pkg/app/releases/stable/2.3.93438/win32/TRAE_CN-Setup-x64.exe",
            sha256="518d939b4715bf238fc54e2bd9f0373e2602e0fd3f69af2e812a0cbe157ef20f",
            network="direct",
            installer="inno",
            display_re=r"^Trae CN|^TRAE CN",
            exe_name="Trae CN.exe",
            vscode_like=True,
        ),
        DesktopHost(
            id="workbuddy",
            name="WorkBuddy",
            version="5.8.3",
            display_version="5.8.3",
            url="https://download.codebuddy.cn/workbuddy/saas/win32-x64-user/WorkBuddy-win32-x64-user-5.8.3.41334564-db0e9b51.exe",
            sha256="824de10f3196c501004f540eb84ee881292fef2f5df9fb3fc48af9ea5366c03c",
            network="direct",
            installer="nsis",
            display_re=r"^WorkBuddy",
            exe_name="WorkBuddy.exe",
        ),
        DesktopHost(
            id="zcode",
            name="ZCode",
            version="3.14.1",
            display_version="3.14.1",
            url="https://cdn-zcode.z.ai/zcode/electron/releases/3.14.1/windows-x64/ZCode-3.14.1-win-x64.exe",
            sha256="f5216f6df1d5f5cf69d55d732c64927533fe9eeb31e8b39bed2493fac09ed9a0",
            network="trojan",
            installer="nsis",
            display_re=r"^ZCode",
            exe_name="ZCode.exe",
        ),
        DesktopHost(
            id="claude-desktop",
            name="Claude Desktop",
            version="2.42304.2",
            display_version="2.42304.2",
            url="https://downloads.claude.ai/releases/win32/x64/2.42304.2/Claude-af65c0e384c1657459441aac3083c6e622789afe.exe",
            sha256="9eff78c6fd1fde2035806401bd3933578842d9a377b76dacfdb7b14571a002b0",
            network="trojan",
            installer="squirrel",
            display_re=r"^Claude",
            exe_name="claude.exe",
        ),
    )
}
assert tuple(DESKTOP_HOSTS) == DESKTOP_HOST_IDS
#: 单个安装包的上限：超过就停（防止误把别的东西当安装包拖下来）
DESKTOP_MAX_BYTES = 600 * 1024**2


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _fetch_pinned_file(
    d: Path,
    url: str,
    sha256: str,
    network: str,
    max_bytes: int,
    ca_pem: str | None = None,
    cafile: str | None = None,
) -> tuple[Path | None, dict]:
    """下载（或复用缓存）一个固定散列的文件到目录 d。代理线路不通就 environment_unavailable，绝不改走直连；
    超过体积上限即停，散列不符即删。"""
    dest = d / url.rsplit("/", 1)[-1]
    info: dict = {"network": network, "cached": False}
    if dest.exists() and _file_sha256(dest) == sha256:
        info["cached"] = True
        return dest, info
    if network != "direct" and not _tcp_open("127.0.0.1", PROXY_PORTS[network]):
        info["unavailable"] = f"proxy {network} not listening"
        return None, info
    d.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": "tavotto-winlab/1"})
    try:
        extra = {k: v for k, v in (("ca_pem", ca_pem), ("cafile", cafile)) if v}
        opener = _opener(network, **extra)
        info["trust_source"] = "certifi" if cafile else "pinned-root" if ca_pem else "system"
        with opener.open(req, timeout=60) as r, open(part, "wb") as f:
            total = 0
            while chunk := r.read(1 << 20):
                total += len(chunk)
                if total > max_bytes:
                    raise OSError(f"larger than {max_bytes} bytes")
                h.update(chunk)
                f.write(chunk)
    except (OSError, urllib.error.URLError) as exc:
        part.unlink(missing_ok=True)
        info["unavailable"] = f"download failed: {type(exc).__name__}: {exc}"[:300]
        return None, info
    info.update(bytes=total, seconds=round(time.monotonic() - t0, 1))
    if h.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        info["sha256_mismatch"] = h.hexdigest()
        return None, info
    os.replace(part, dest)
    return dest, info


def _pinned_cached(lab: Lab, host: DesktopHost) -> bool:
    dest = lab.cache / "desktop-hosts" / host.id / host.version / host.url.rsplit("/", 1)[-1]
    return dest.is_file() and _file_sha256(dest) == host.sha256


def fetch_pinned(lab: Lab, host: DesktopHost) -> tuple[Path | None, dict]:
    """下载（或复用缓存）固定版本的安装包并核 SHA-256（规矩见 `_fetch_pinned_file`）。"""
    return _fetch_pinned_file(
        lab.cache / "desktop-hosts" / host.id / host.version,
        host.url,
        host.sha256,
        host.network,
        DESKTOP_MAX_BYTES,
    )


@dataclass(frozen=True)
class ExtensionPin:
    """宿主里的 AI 扩展包（.vsix）：与安装包同规矩——固定版本、固定散列、经 DMIT、一次一个。"""

    id: str  # 发布者.名字（小写，VS Code 的扩展 id）
    version: str
    url: str
    #: Open VSX 公布的 sha256（<包>.sha256），与这里逐字一致才可改动本表
    sha256: str
    network: str
    max_bytes: int
    #: 装好后 --extensions-dir 里的目录名
    dir_name: str
    #: 服务器链的根不在 Lab 的 Windows 根存储里时，多信的那一个根（PEM；散列钉死，见 EXTENSION_CA_SHA256）
    extra_ca_pem: str = ""


#: Open VSX（open-vsx.org 与它重定向到的 openvsx.eclipsecontent.org）的证书链止于 Starfield Root Certificate
#: Authority - G2。Lab 在中国大陆，Windows 的受信任根是按需从微软下发的，这台机器的 ROOT 存储里没有它
#: （Python 的 ssl 不会触发按需下载），于是 `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`
#: （2026-10-26 实测）。解法是只多信这一个**钉死散列**的公开根（SHA-256 与 EXTENSION_CA_SHA256 对得上才用），
#: 其余校验照旧；TLS 校验不关。
STARFIELD_ROOT_G2_PEM = """-----BEGIN CERTIFICATE-----
MIID3TCCAsWgAwIBAgIBADANBgkqhkiG9w0BAQsFADCBjzELMAkGA1UEBhMCVVMx
EDAOBgNVBAgTB0FyaXpvbmExEzARBgNVBAcTClNjb3R0c2RhbGUxJTAjBgNVBAoT
HFN0YXJmaWVsZCBUZWNobm9sb2dpZXMsIEluYy4xMjAwBgNVBAMTKVN0YXJmaWVs
ZCBSb290IENlcnRpZmljYXRlIEF1dGhvcml0eSAtIEcyMB4XDTA5MDkwMTAwMDAw
MFoXDTM3MTIzMTIzNTk1OVowgY8xCzAJBgNVBAYTAlVTMRAwDgYDVQQIEwdBcml6
b25hMRMwEQYDVQQHEwpTY290dHNkYWxlMSUwIwYDVQQKExxTdGFyZmllbGQgVGVj
aG5vbG9naWVzLCBJbmMuMTIwMAYDVQQDEylTdGFyZmllbGQgUm9vdCBDZXJ0aWZp
Y2F0ZSBBdXRob3JpdHkgLSBHMjCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoC
ggEBAL3twQP89o/8ArFvW59I2Z154qK3A2FWGMNHttfKPTUuiUP3oWmb3ooa/RMg
nLRJdzIpVv257IzdIvpy3Cdhl+72WoTsbhm5iSzchFvVdPtrX8WJpRBSiUZV9Lh1
HOZ/5FSuS/hVclcCGfgXcVnrHigHdMWdSL5stPSksPNkN3mSwOxGXn/hbVNMYq/N
Hwtjuzqd+/x5AJhhdM8mgkBj87JyahkNmcrUDnXMN/uLicFZ8WJ/X7NfZTD4p7dN
dloedl40wOiWVpmKs/B/pM293DIxfJHP4F8R+GuqSVzRmZTRouNjWwl2tVZi4Ut0
HZbUJtQIBFnQmA4O5t78w+wfkPECAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAO
BgNVHQ8BAf8EBAMCAQYwHQYDVR0OBBYEFHwMMh+n2TB/xH1oo2Kooc6rB1snMA0G
CSqGSIb3DQEBCwUAA4IBAQARWfolTwNvlJk7mh+ChTnUdgWUXuEok21iXQnCoKjU
sHU48TRqneSfioYmUeYs0cYtbpUgSpIB7LiKZ3sx4mcujJUDJi5DnUox9g61DLu3
4jd/IroAow57UvtruzvE03lRTs2Q9GcHGcg8RnoNAX3FWOdt5oUwF5okxBDgBPfg
8n/Uqgr/Qh037ZTlZFkSIHc40zI+OIF1lnP6aI+xy84fxez6nH7PfrHxBy22/L/K
pL/QlwVKvOoYKAKQvVR4CSFx09F9HdkWsKlhPdAKACL8x3vLCWRFCztAgfd9fDL1
mMpYjn0q7pBZc2T5NnReJaH1ZgUufzkVqSr7UIuOhWn0
-----END CERTIFICATE-----
"""
EXTENSION_CA_SHA256 = "2ce1cb0bf9d2f9e102993fbe215152c3b2dd0cabde1c68e5319b839154dbb7f5"


def extension_ca_pem(ext: ExtensionPin) -> str | None:
    """扩展下载多信的根：PEM 的 DER 散列必须等于钉死的值，否则不用（下载照常走完整校验、多半会失败）。"""
    if not ext.extra_ca_pem:
        return None
    der = ssl.PEM_cert_to_DER_cert(ext.extra_ca_pem)
    return ext.extra_ca_pem if hashlib.sha256(der).hexdigest() == EXTENSION_CA_SHA256 else None


DESKTOP_EXTENSIONS: dict[str, ExtensionPin] = {
    e.id: e
    for e in (
        ExtensionPin(
            id="anthropic.claude-code",
            version="2.1.310",
            url="https://open-vsx.org/api/Anthropic/claude-code/win32-x64/2.1.310/file/Anthropic.claude-code-2.1.310@win32-x64.vsix",
            sha256="ebb9f5016589f0a654ed330fb488dcd42f0f64456216b63ab8242104487cd39c",
            network="trojan",
            max_bytes=400 * 1024**2,
            dir_name="anthropic.claude-code-2.1.310-win32-x64",
            extra_ca_pem=STARFIELD_ROOT_G2_PEM,
        ),
    )
}


def certifi_cafile(lab: Lab) -> str | None:
    """venv 里 certifi 的 CA 包（它含 Starfield Root CA G2）：有就优先用，只作用于固定散列的扩展下载。"""
    p = lab.venv_python().parent.parent / "Lib" / "site-packages" / "certifi" / "cacert.pem"
    return str(p) if p.is_file() else None


def fetch_extension(lab: Lab, ext: ExtensionPin) -> tuple[Path | None, dict]:
    cafile = certifi_cafile(lab)
    return _fetch_pinned_file(
        lab.cache / "desktop-extensions" / ext.id / ext.version,
        ext.url,
        ext.sha256,
        ext.network,
        ext.max_bytes,
        ca_pem=None if cafile else extension_ca_pem(ext),
        cafile=cafile,
    )


def authenticode(path: Path) -> dict:
    pwsh = r"C:\Program Files\PowerShell\7\pwsh.exe"
    out = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-c",
            f"$s=Get-AuthenticodeSignature -LiteralPath '{path}'; \"$($s.Status)|$($s.SignerCertificate.Subject)\"",
        ],
        capture_output=True,
        text=True,
        errors="replace",
    ).stdout.strip()
    status, _, subject = out.partition("|")
    org = re.search(r"O=(\"[^\"]+\"|[^,]+)", subject)
    return {"status": status, "org": org.group(1).strip('"') if org else None}


def _uninstall_entries(display_re: str) -> list[dict]:
    import winreg

    rx = re.compile(display_re, re.I)
    out = []
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            with winreg.OpenKey(root, name) as k:
                vals = {"key": name}
                for v in (
                    "DisplayName",
                    "DisplayVersion",
                    "InstallLocation",
                    "DisplayIcon",
                    "UninstallString",
                    "QuietUninstallString",
                ):
                    with contextlib.suppress(OSError):
                        vals[v] = str(winreg.QueryValueEx(k, v)[0])
            if rx.search(vals.get("DisplayName", "")):
                out.append(vals)
    return out


def _host_exe(host: DesktopHost, ent: dict) -> Path | None:
    """主程序：DisplayIcon 就是 .exe 时直接用；否则在 InstallLocation、图标所在目录、卸载器所在目录里找
    `exe_name`——electron-builder 的 NSIS 包（ZCode）InstallLocation 留空、DisplayIcon 指向 .ico。"""
    icon = ent.get("DisplayIcon", "").split(",")[0].strip().strip('"')
    if icon.lower().endswith(".exe") and Path(icon).exists():
        return Path(icon)
    dirs = [ent.get("InstallLocation", "").strip().strip('"')]
    if icon:
        dirs.append(str(Path(icon).parent))
    for key in ("QuietUninstallString", "UninstallString"):
        if ent.get(key):
            dirs.append(str(Path(_command_argv(ent[key])[0]).parent))
    for d in dirs:
        if d and (Path(d) / host.exe_name).exists():
            return Path(d) / host.exe_name
    return None


def _command_argv(cmd: str) -> list[str]:
    """卸载项里的命令行：开头一段是程序（带不带引号都有），其余按空白切。"""
    cmd = cmd.strip()
    if cmd.startswith('"'):
        exe, _, rest = cmd[1:].partition('"')
    else:
        m = re.match(r"(.+?\.exe)(.*)$", cmd, re.I)
        exe, rest = (m.group(1), m.group(2)) if m else (cmd, "")
    return [exe, *rest.split()]


def _run_until(argv: list[str], cwd: Path, env: dict, log: Path, done, timeout: float) -> dict:
    """跑安装 / 卸载器：主进程退出**且** `done()` 成立才算完——NSIS 卸载器会把自己拷进 %TEMP% 再起一份，
    主进程一退就关 Job 会把真正干活的那份杀掉。主进程**非 0** 退出就是失败，立刻返回，不等到超时。"""
    t0 = time.monotonic()
    with open(f"{log}.log", "wb") as out:
        tree = ProcessTree(argv, cwd=cwd, env=env, stdout=out, stderr=out)
        try:
            while time.monotonic() - t0 < timeout:
                rc = tree.proc.poll()
                if rc not in (None, 0):
                    return {"exit_code": rc, "seconds": round(time.monotonic() - t0, 1)}
                if rc is not None and done():
                    return {
                        "exit_code": tree.proc.returncode,
                        "seconds": round(time.monotonic() - t0, 1),
                    }
                time.sleep(1)
            return {"exit_code": tree.proc.poll(), "timed_out": True}
        finally:
            tree.close()


def install_desktop_host(host: DesktopHost, setup: Path, work: Path, env: dict) -> dict:
    args = {
        "inno": list(_INNO_SILENT),
        "nsis": ["/S", "/currentuser"],
        "squirrel": ["--silent"],
    }[host.installer]
    found: dict = {}

    def done() -> bool:
        # 只认登记版本等于固定版本的那一条：残留的旧版本不算装好
        for ent in reversed(_uninstall_entries(host.display_re)):
            if ent.get("DisplayVersion") != host.display_version:
                continue
            exe = _host_exe(host, ent)
            if exe:
                found.update(entry=ent, exe=exe)
                return True
        return False

    step = _run_until([str(setup), *args], work, env, work / "install", done, 900)
    registered = [e.get("DisplayVersion") for e in _uninstall_entries(host.display_re)]
    if not found or step.get("exit_code") != 0 or step.get("timed_out"):
        return {"ok": False, "step": step, "registered_versions": registered}
    ent = found["entry"]
    return {
        "ok": True,
        "step": step,
        "exe": str(found["exe"]),
        "root": str(found["exe"].parent),
        "display": ent.get("DisplayName"),
        "version": ent.get("DisplayVersion"),
    }


def uninstall_desktop_host(host: DesktopHost, work: Path, env: dict) -> dict:
    flags = {
        "inno": ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
        "nsis": ["/S", "/currentuser"],
        "squirrel": ["-s"],
    }[host.installer]
    steps = []
    for ent in _uninstall_entries(host.display_re):
        cmd = ent.get("QuietUninstallString") or ent.get("UninstallString")
        if not cmd:
            continue
        argv = _command_argv(cmd)
        if not ent.get("QuietUninstallString"):
            argv += [f for f in flags if f.lower() not in (a.lower() for a in argv)]
        key = ent["key"]
        steps.append(
            _run_until(
                argv,
                work,
                env,
                work / f"uninstall-{len(steps)}",
                lambda key=key: (
                    not any(e["key"] == key for e in _uninstall_entries(host.display_re))
                ),
                600,
            )
        )
    steps_ok = all(not st.get("timed_out") and st.get("exit_code") == 0 for st in steps)
    return {"ok": steps_ok and not _uninstall_entries(host.display_re), "steps": steps}


def _cleanup_note(base: dict) -> str:
    return "" if base.get("uninstall", {}).get("ok", True) else "；清理失败：最终卸载未卸干净"


def _install_failure_summary(host: DesktopHost, inst: dict) -> str:
    step = inst.get("step", {})
    if step.get("timed_out"):
        return "silent install timed out"
    if step.get("exit_code") not in (0, None):
        return f"installer exited with code {step['exit_code']}"
    seen = [v for v in inst.get("registered_versions", []) if v]
    if seen and host.display_version not in seen:
        return f"installed version {', '.join(seen)} != pinned {host.display_version}"
    return "silent install did not register the host"


#: 原生 Agent 首屏文字里的「要登录」与「能自带 key / 自定义模型」——启发式，截图才是证据
NATIVE_LOGIN_RE = re.compile(
    r"sign ?in|log ?in|sign up|登录|登入|注册|continue with (?:google|github|email)|扫码", re.I
)
NATIVE_BYOK_RE = re.compile(
    r"api ?key|custom model|自定义模型|添加模型|bring your own|base ?url|模型服务商|model provider",
    re.I,
)


#: 原生探查时允许点的唯一入口按钮（逐字）：只为看下一屏要填什么，不填、不提交、不登录
#: WorkBuddy 只点「Sign In」看它提供哪些登录方式（扫码 / 手机号…）；不输入、不提交（用户 2026-10-27：专用账户扫码登录）
NATIVE_PEEK = {"zcode": "Use API key", "workbuddy": "Sign In"}
#: 入口按钮之后再点的那一个（只读：WorkBuddy 把登录链接放进剪贴板，报告只记链接的协议 / 主机 / 路径）
NATIVE_PEEK_FOLLOW = {"workbuddy": "Copy Login Link"}


def summarize_native(win: dict) -> dict:
    text = "\n".join([*win.get("titles", []), *(p.get("text", "") for p in win.get("pages", []))])
    return {
        "cdp": bool(win.get("cdp")),
        "pages": len(win.get("pages", [])),
        "titles": win.get("titles", []),
        "login_markers": sorted({m.group(0).lower() for m in NATIVE_LOGIN_RE.finditer(text)})[:12],
        "byok_markers": sorted({m.group(0).lower() for m in NATIVE_BYOK_RE.finditer(text)})[:12],
        "text_tail": text[-1500:],
        "peek": win.get("peek"),
    }


def run_desktop_hosts_task(
    lab: Lab, run_id: str, run_dir: Path, env: dict, mode: str, native: bool = False
) -> dict:
    host = DESKTOP_HOSTS[mode]
    levels = {"L2": "not_tested", "L3": "blocked", "L4": "blocked", "L5": "blocked"}
    base = {
        "host": {"id": host.id, "name": host.name, "pinned_version": host.version, "url": host.url},
        "levels": levels,
        "blocked_reason": "L3+ 要在宿主里登录各自的账户并配置 MCP（Lab 没有这些账户）",
    }
    setup, dl = fetch_pinned(lab, host)
    base["download"] = dl
    if setup is None:
        if "sha256_mismatch" in dl:
            return {
                **base,
                "result": "error",
                "summary": "installer SHA-256 does not match the pin",
            }
        return {
            **base,
            "result": "environment_unavailable",
            "summary": dl.get("unavailable", "download failed"),
        }
    sig = authenticode(setup)
    base["signature"] = sig
    if sig["status"] != "Valid":
        return {
            **base,
            "result": "error",
            "summary": f"installer Authenticode status {sig['status']!r}",
        }
    py = lab.venv_python()
    if not py.exists():
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    work = run_dir / "work"
    ev = run_dir / "evidence" / "desktop-host"
    work.mkdir(parents=True, exist_ok=True)
    ev.mkdir(parents=True, exist_ok=True)
    henv = network_env("direct", env)
    henv.update({"TEMP": str(work), "TMP": str(work)})
    base["preexisting_uninstall"] = uninstall_desktop_host(host, work, henv)
    if not base["preexisting_uninstall"]["ok"]:
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "残留的旧安装卸不掉",
        }
    inst = install_desktop_host(host, setup, work, henv)
    base["install"] = {k: v for k, v in inst.items() if k != "root"}
    if not inst["ok"]:
        levels["L2"] = "failed"
        base["uninstall"] = uninstall_desktop_host(host, work, henv)  # 装了一半的也收掉，结果进报告
        return {
            **base,
            "result": "failed",
            "summary": _install_failure_summary(host, inst) + _cleanup_note(base),
        }
    try:
        extra = []
        if host.vscode_like:
            prof = run_dir / "work" / "profile"
            extra = [
                f"--user-data-dir={prof / 'data'}",
                f"--extensions-dir={prof / 'ext'}",
                "--skip-welcome",
                "--disable-workspace-trust",
                "--new-window",
            ]
        probe = Path(__file__).resolve().parent / "window_probe.py"
        out = ev / "window.json"
        argv = [
            str(py),
            "-I",
            str(probe),
            "--exe",
            inst["exe"],
            "--root",
            inst["root"],
            "--out",
            str(out),
            "--shot",
            str(ev / "window.png"),
            "--",
            *extra,
        ]
        if native:
            (work / "project").mkdir(exist_ok=True)
            argv = [
                str(py),
                "-I",
                str(Path(__file__).resolve().parent / "native_probe.py"),
                "--exe",
                inst["exe"],
                "--root",
                inst["root"],
                "--out",
                str(out),
                "--shots",
                str(ev),
                *(
                    [
                        "--vscode-profile",
                        str(run_dir / "work" / "profile"),
                        "--workspace",
                        str(work / "project"),
                    ]
                    if host.vscode_like
                    else []
                ),
                *(["--peek-button", NATIVE_PEEK[host.id]] if host.id in NATIVE_PEEK else []),
                *(
                    ["--follow-button", NATIVE_PEEK_FOLLOW[host.id]]
                    if host.id in NATIVE_PEEK_FOLLOW
                    else []
                ),
            ]
        step = run_in_gui(lab, run_id, argv, work, henv, ev / "probe", 900 if native else 240)
    finally:
        base["uninstall"] = uninstall_desktop_host(host, work, henv)
    if step.get("gui") == "no_interactive_session":
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "no interactive session for tavotto-lab: run `winlab.py admin gui-setup` and reboot"
            + _cleanup_note(base),
        }
    if step.get("gui") != "ran" or not step.get("session_id"):
        return {
            **base,
            "result": "error",
            "summary": f"gui bridge: {step.get('gui')} session={step.get('session_id')}"
            + _cleanup_note(base),
            "step": step,
        }
    try:
        win = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            **base,
            "result": "error",
            "summary": "window probe wrote no result" + _cleanup_note(base),
            "step": step,
            "probe_log_tail": _tail_text(ev / "probe.stderr.log", 1500),
        }
    base["window"] = win if not native else {"window": win.get("window"), "error": win.get("error")}
    base["session_id"] = step["session_id"]
    if native and win.get("window"):
        levels["L2"] = "passed"
        nat = summarize_native(win)
        base["native"] = nat
        if win.get("error"):
            # 窗口出来了但取证中途中止 / 出错（调试端口能从非回环连上、CDP 取文字失败…）：不当成一次成功的首屏探查
            return {
                **base,
                "result": "error",
                "summary": f"{host.name}: native probe aborted after the main window: {win['error']}"
                + _cleanup_note(base),
            }
        base["blocked_reason"] = (
            f"原生 Agent 首屏有登录要求：{', '.join(nat['login_markers'])}"
            if nat["login_markers"]
            else "首屏没有认出登录要求（看截图核对）"
        )
        seen = (
            f"{host.name} {inst.get('version')}: native first screen, cdp={nat['cdp']}, "
            f"login={nat['login_markers'] or 'none seen'}, byok={nat['byok_markers'] or 'none seen'}"
        )
        if not base["uninstall"]["ok"]:
            return {**base, "result": "error", "summary": f"探查完成但清理失败：{seen}"}
        return {**base, "result": "passed", "summary": seen}
    if win.get("window"):
        levels["L2"] = "passed"
        seen = f"{host.name} {inst.get('version')}: main window {win['window']['title']!r} in session {step['session_id']} after {win['seconds_to_window']} s"
        if not base["uninstall"]["ok"]:
            # 常驻机器上留着残余安装会污染后续运行：L2 如实记 passed，但整次不报 passed
            return {**base, "result": "error", "summary": f"L2 通过但清理失败：{seen}"}
        return {**base, "result": "passed", "summary": seen}
    levels["L2"] = "failed"
    return {
        **base,
        "result": "failed",
        "summary": f"{host.name} started but no main window within the probe timeout"
        + _cleanup_note(base),
    }


# ----------------------------------------------------------------------------- 桌面宿主 L3–L5（desktop-live）
@dataclass(frozen=True)
class DesktopLive:
    """宿主 × 扩展的一格：宿主见 DESKTOP_HOSTS，扩展见 DESKTOP_EXTENSIONS。`native` = 不装扩展，
    用宿主自己的 Agent（ZCode：自定义 Anthropic 兼容接口 + 项目级 MCP 配置）。"""

    host: str
    extension: str = ""
    native: bool = False
    #: 宿主账户怎么登录：qr = 截二维码给用户扫；phone = 手机号 + 短信验证码（经 `winlab login-input`）
    login: str = ""


DESKTOP_LIVE: dict[str, DesktopLive] = {
    "vscode-claude": DesktopLive("vscode", "anthropic.claude-code"),
    "cursor-claude": DesktopLive("cursor", "anthropic.claude-code"),
    "trae-claude": DesktopLive("trae-cn", "anthropic.claude-code"),
    "zcode-native": DesktopLive("zcode", native=True),
    "workbuddy-native": DesktopLive("workbuddy", native=True, login="qr"),
    "workbuddy-native-phone": DesktopLive("workbuddy", native=True, login="phone"),
    "claude-desktop-native": DesktopLive("claude-desktop", native=True),
}
assert tuple(DESKTOP_LIVE) == DESKTOP_LIVE_MODES
#: 宿主装扩展时自报「版本不兼容」：这是宿主限制（not_supported），不是 Tavotto 的故障
EXT_NOT_COMPATIBLE_RE = re.compile(
    r"not compatible with|incompatible with|requires (?:vs ?code|visual studio code)|engine", re.I
)
#: 驱动器（交互会话一侧）静默多久、最长等多久；首个 MCP 流量最晚多久必须出现
DRIVER_QUIET_S = 45
DRIVER_MAX_S = 1200
DRIVER_FIRST_TRAFFIC_S = 300
PANEL_TAIL_CHARS = 2000


def _grep_tail(folder: Path, pat: re.Pattern, n: int) -> list[str]:
    """诊断：目录里所有日志中匹配的行，取最后 n 行（每行截 300 字）。"""
    hits: list[str] = []
    if folder.is_dir():
        for f in sorted(folder.rglob("*")):
            if f.is_file():
                with contextlib.suppress(OSError):
                    hits += [
                        line[:300]
                        for line in f.read_text(encoding="utf-8", errors="replace").splitlines()
                        if pat.search(line)
                    ]
    return hits[-n:]


def _tail_text(path: Path, n: int) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-n:]
    except OSError:
        return ""


def host_provenance(path: Path, start_line: int = 0, end_line: int | None = None) -> dict:
    """录制器记下的**首个** initialize：clientInfo 与父进程链。`from_host` = 祖先里有桌面宿主安装目录下的程序
    （录制器带 --host-root 才会写 host_ancestor）。没有 initialize 记录就是 seen=False、from_host=False。"""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[start_line:end_line]
    except OSError:
        lines = []
    for line in lines:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if rec.get("dir") == "host" and rec.get("method") == "initialize":
                anc = rec.get("host_ancestor")
                return {
                    "seen": True,
                    "client": rec.get("client") or {},
                    "ancestry": list(rec.get("ancestry") or []),
                    "host_ancestor": Path(anc).name if anc else None,
                    "from_host": bool(anc),
                }
    return {"seen": False, "from_host": False}


def judge_desktop_live(
    s1: dict,
    s2: dict,
    pdf: Path | None,
    journal_ok: bool,
    sid: str | None,
    prov1: dict,
    prov2: dict,
) -> dict:
    """judge_live 一字不改地下 L4 / L5 的结论；桌面这里只在它**之外**加前置条件：
    L3 还要求流量来自桌面宿主的进程树，否则 failed——此时 L4 / L5 的证据不能算「宿主里的扩展」做的，
    一并 failed（原因写进 provenance）；第二轮同理，凭「全新的宿主进程」恢复的 L5 要求第二轮也来自宿主。"""
    levels = judge_live(s1, s2, pdf, journal_ok, sid)
    listed = "tavotto_open_figure" in s1["listed_tools"]
    levels["L3"] = "passed" if listed and prov1.get("from_host") else "failed"
    if levels["L3"] == "failed" and listed:
        levels["L4"] = levels["L5"] = "failed"
    elif not prov2.get("from_host") and levels["L5"] == "passed":
        levels["L5"] = "failed"
    levels["provenance"] = {"session_1": prov1, "session_2": prov2}
    return levels


def key_placeholder(model_conf: dict) -> str:
    return str(model_conf.get("api_key") or "\0")


def _json_merge_file(path: Path, patch: dict) -> None:
    """把 patch 浅合并进一个 JSON 文件（不存在就新建）。"""
    cur: dict = {}
    with contextlib.suppress(OSError, ValueError):
        cur = json.loads(path.read_text(encoding="utf-8"))
    cur.update(patch)
    path.write_text(json.dumps(cur, indent=2), encoding="utf-8")


def vscode_user_settings(login_prompt_off: bool = True) -> dict:
    """隔离 user-data-dir 里的 settings.json：只放行为开关，**没有任何密钥**（模型凭据只在进程环境里）。"""
    return {
        "telemetry.telemetryLevel": "off",
        "update.mode": "none",
        "extensions.autoUpdate": False,
        "extensions.autoCheckUpdates": False,
        "workbench.startupEditor": "none",
        "workbench.tips.enabled": False,
        "security.workspace.trust.enabled": False,
        "window.restoreWindows": "none",
        "claudeCode.disableLoginPrompt": login_prompt_off,
    }


#: 桌面面板里没人点权限弹窗：会弹窗的工具一律事先定好。放行 tavotto 与只读工具（open_figure 的结果超过
#: 扩展的 MCP 输出上限时会落成文件，模型要能 Read 回来）；会改东西 / 跑命令 / 上网的直接拒绝——
#: 拒绝会立刻回给模型，不会像弹窗那样一直挂着（run 20261026T132012Z-44023f 卡在 Bash 弹窗）。
DESKTOP_CLAUDE_PERMISSIONS = {
    "allow": ["mcp__tavotto", "Read", "Glob", "Grep"],
    "deny": [
        "Bash",
        "PowerShell",
        "Write",
        "Edit",
        "NotebookEdit",
        "WebFetch",
        "WebSearch",
        "Task",
    ],
}


#: ZCode 原生 Agent：事先定好权限，面板里不留没人点的弹窗。ZCode 没有 Claude Code 那样按工具前缀放行的写法，
#: 用 `yolo`（只在这个隔离的数据目录里）+ 明确禁用会执行 / 写入 / 上网的内置工具；名称取自 ZCode CLI 文档的工具名
ZCODE_DISALLOWED_TOOLS = (
    "Bash",
    "PowerShell",
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Task",
)
ZCODE_PROVIDER_ID = "tavotto-lab-deepseek"


def tavotto_tool_names(server_dir: Path) -> list[str]:
    """MCP 服务端登记的工具名（`HANDLERS` 的键）——ZCode 的 allowedTools 只认完整工具名，不认前缀。
    从 Lab 仓库里的服务端源码现读，不在这里抄一份会漂移的清单。"""
    src = (server_dir / "tavotto_mcp" / "server.py").read_text(encoding="utf-8")
    m = re.search(r"^HANDLERS = \{(.*?)^\}", src, re.S | re.M)
    return re.findall(r'^\s*"(tavotto_[a-z_]+)":', m.group(1), re.M) if m else []


def zcode_isolated_config(
    zdata: Path,
    proj: Path,
    mcp_cmd: list[str],
    mcp_env: dict,
    model_conf: dict,
    tool_names: list[str] | None = None,
    with_mcp: bool = True,
) -> Path:
    """ZCode 的隔离配置（ZCODE_DATA_BASE_DIR=zdata）：自定义 Anthropic 兼容接口 + tavotto MCP（项目级与用户级各一份）。
    **provider_config.json 里有明文 key**（落盘例外，见 docs/rules/ci/windows-lab.md）；返回它的路径，跑完由
    wipe_ondisk_key 删除。"""
    model = model_conf.get("model") or DEFAULT_HOST_MODEL
    pc = zdata / ".zcode" / "v2" / "provider_config.json"
    pc.parent.mkdir(parents=True, exist_ok=True)
    provider = {
        "schemaVersion": 1,
        "config": {
            "providerConfigRules": {
                "providerRules": [
                    {
                        "providerId": ZCODE_PROVIDER_ID,
                        "providerName": "DeepSeek (Tavotto Lab)",
                        "config": {
                            "group": "standard-personal",
                            "access": {"type": "api-key", "apiKey": model_conf["api_key"]},
                            # ZCode 在 baseUrl 后面接 /messages；DeepSeek 的 Anthropic 兼容入口是 …/anthropic/v1/messages
                            "api": {
                                "type": "anthropic-messages",
                                "baseUrl": model_conf["base_url"].rstrip("/") + "/v1",
                            },
                            "personalModelIds": [model],
                        },
                    }
                ]
            },
            "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
            "defaultModelSelection": {"providerId": ZCODE_PROVIDER_ID, "modelId": model},
        },
    }
    pc.write_text(json.dumps(provider, indent=2), encoding="utf-8")
    run_conf = {
        "features": {"mcp": True},
        "mcp": {
            "servers": {
                "tavotto": {
                    "type": "stdio",
                    "command": mcp_cmd[0],
                    "args": mcp_cmd[1:],
                    "env": mcp_env,
                    "enabled": True,
                    "timeoutMs": 120000,
                }
            }
        },
        # 只放行 tavotto 自己的工具（完整名，run 20261026T154420Z-ca5927：配置里的 yolo 在桌面版不生效，
        # health 弹了权限框）；会执行 / 写入 / 上网的明确禁用
        "permission": {
            "mode": "yolo",
            "allowedTools": [f"mcp__tavotto__{n}" for n in tool_names or []],
            "disallowedTools": list(ZCODE_DISALLOWED_TOOLS),
        },
    }
    if not with_mcp:
        # desktop-connect：tavotto 那一条由 Tavotto 桌面版的「接入」按钮写进用户级两处（旁人条目见 prepare_connect_targets）
        run_conf["mcp"] = {"servers": {}}
    # 三处各放一份：项目目录、用户级（数据目录下的 cli/）、以及「非项目对话」的默认工作目录
    # `<数据目录>/.zcode/workspace/default`——桌面版不开文件夹时对话就在那里，项目配置从工作目录发现；
    # 只写前两处时 MCP 与权限都没生效（run 20261026T153350Z-c4c8f7：工具列表里没有 tavotto、Bash 弹了权限框）
    for f in (
        proj / ".zcode" / "config.json",
        zdata / ".zcode" / "cli" / "config.json",
        zdata / ".zcode" / "workspace" / "default" / ".zcode" / "config.json",
    ):
        f.parent.mkdir(parents=True, exist_ok=True)
        conf = run_conf
        if not with_mcp and f.parent.parent == proj:
            # 按钮不写项目级：这里不放 mcp 键，空的服务器表会盖掉用户级那两处（Lab run 20261028T111218Z-773916：
            # 录制器一行都没收到）
            conf = {k: v for k, v in run_conf.items() if k != "mcp"}
        f.write_text(json.dumps(conf, indent=2), encoding="utf-8")
    return pc


#: ZCode 自己的应用数据目录（Electron userData 等）：key 可能被它另存一份，跑完一并核对
#: 落盘例外的宿主把东西写进哪些应用数据目录（名字前缀）：收尾时在这些目录里找 key
ONDISK_APP_DIR_PREFIXES = ("zcode", "claude")


def _zcode_app_dirs(env: dict) -> list[Path]:
    """宿主的应用数据目录：传入环境的和这个账户真实的 APPDATA / LOCALAPPDATA 都看（Electron 不一定认环境变量）。
    AnthropicClaude 是安装目录（几百 MB 的程序文件、随卸载删），不扫。"""
    out: list[Path] = []
    for var in ("APPDATA", "LOCALAPPDATA"):
        for base in {env.get(var), os.environ.get(var)} - {None, ""}:
            if Path(base).is_dir():
                out += [
                    p
                    for p in Path(base).iterdir()
                    if p.name.lower().startswith(ONDISK_APP_DIR_PREFIXES) and p not in out
                ]
    return out


def _file_contains(f: Path, needle: bytes, chunk: int = 1 << 20) -> bool:
    """分块流式找（任意大小，跨块边界也认得出）；读不了就抛 OSError，由调用方当「没核对」。"""
    tail = b""
    with open(f, "rb") as fh:
        while block := fh.read(chunk):
            if needle in tail + block:
                return True
            tail = block[-(len(needle) - 1) :] if len(needle) > 1 else b""
    return False


def _files_containing(roots: list[Path], needle: bytes) -> tuple[list[Path], list[Path]]:
    """返回 (含 needle 的文件, 读不了的文件)。读不了 ≠ 没有：调用方必须当核对未完成（Codex #1439）。"""
    hits: list[Path] = []
    unreadable: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for f in [root] if root.is_file() else root.rglob("*"):
            if f.is_symlink() or not f.is_file():
                continue
            try:
                if _file_contains(f, needle):
                    hits.append(f)
            except OSError:
                unreadable.append(f)
    return hits, unreadable


#: Claude Desktop 第三方推理（用户 2026-10-27：「不连接claude的官方服务，只用DeepSeek连接」）：推理只走 DeepSeek 的
#: Anthropic 兼容接口；官方文档「Disabling all Anthropic-bound connections」列的六条全关，Cowork / Code 不开（Code 的
#: WebFetch 预检会连 Anthropic；Cowork 要从 Anthropic 下载 VM 包），只用 Chat + 托管的 tavotto MCP
CLAUDE3P_NO_ANTHROPIC = {
    "disableEssentialTelemetry": True,
    "disableNonessentialTelemetry": True,
    "disableNonessentialServices": True,
    "disableAutoUpdates": True,
    "modelCatalogEnabled": False,
    "skipWebFetchPreflight": True,
    # 同 desktop-live 其它格：执行 / 写入 / 上网的内置工具一律拒（run 20261027T091823Z-aeeda4 模型「ran a command」：
    # Windows 上执行工具是 PowerShell，只拒 Bash 不够）；只读的 Read / Glob / Grep 留着（大结果会落成文件要读回）
    "disabledBuiltinTools": [
        "WebFetch",
        "WebSearch",
        "Bash",
        "PowerShell",
        "Write",
        "Edit",
        "NotebookEdit",
        "Task",
        # 应用自带的工作区 shell（run 20261027T093311Z-8822e5 的会话记录里模型用了它 2 次）：名字不叫 Bash
        "mcp__workspace__bash",
    ],
    "chatAdvancedFileAnalysisEnabled": False,
    "chatTabEnabled": True,
    "coworkTabEnabled": False,
    "isClaudeCodeForDesktopEnabled": False,
}


#: 见 claude3p_isolated_config 的 inferenceModels
CLAUDE3P_ROUTE = "claude-sonnet-4-5"
#: 会话开始时应用要从这里下内置的 Claude Code（run 20261027T090928Z-bc8056 直连 3 次超时、会话起不来）。
#: 用户 2026-10-27：「如果一定要下载，就是用dmit吧」——只这一个主机经 DMIT，其余（含 DeepSeek 推理）直连
CLAUDE3P_DOWNLOAD_HOST = "downloads.claude.ai"
CLAUDE3P_PAC = (
    "function FindProxyForURL(url, host) {"
    f' if (host === "{CLAUDE3P_DOWNLOAD_HOST}") return "PROXY 127.0.0.1:{PROXY_PORTS["trojan"]}";'
    ' return "DIRECT"; }'
)


def serve_pac(pac: str) -> int:
    """本次 run 的 PAC 脚本，只在回环上、只回 /proxy.pac；守护线程，随 agent 进程结束。返回端口。"""
    import http.server

    body = pac.encode("ascii")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 — http.server 的接口名
            if self.path.split("?")[0] != "/proxy.pac":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ns-proxy-autoconfig")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


_TOOL_USE_RE = re.compile(r'"type"\s*:\s*"tool_use"[^{}]*?"name"\s*:\s*"([^"]{1,80})"')
#: 执行类工具的命令原文（截 300 字）：要知道模型拿 shell 做了什么
_SHELL_CMD_RE = re.compile(
    r'"name"\s*:\s*"(?:mcp__workspace__bash|Bash|PowerShell)"\s*,\s*"input"\s*:\s*\{\s*"command"\s*:\s*"((?:[^"\\]|\\.){0,300})'
)


def claude3p_shell_commands(home: Path) -> list[str]:
    out: list[str] = []
    for f in (home / "AppData").rglob("*"):
        if f.is_file() and f.suffix in (".json", ".jsonl") and f.stat().st_size < 50_000_000:
            with contextlib.suppress(OSError):
                for c in _SHELL_CMD_RE.findall(f.read_text(encoding="utf-8", errors="replace")):
                    if c not in out:
                        out.append(c)
    return out[:10]


def claude3p_tool_uses(home: Path) -> dict[str, int]:
    """Claude Desktop 会话记录（应用数据下 local-agent-mode-sessions / claude-code-sessions 的 json / jsonl）里每个
    工具名出现的次数。只取名字。"""
    counts: dict[str, int] = {}
    for sub in ("local-agent-mode-sessions", "claude-code-sessions"):
        for base in (
            home / "AppData" / "Local" / "Claude-3p",
            home / "AppData" / "Roaming" / "Claude-3p",
        ):
            d = base / sub
            if not d.is_dir():
                continue
            for f in d.rglob("*"):
                if (
                    f.is_file()
                    and f.suffix in (".json", ".jsonl")
                    and f.stat().st_size < 50_000_000
                ):
                    with contextlib.suppress(OSError):
                        for name in _TOOL_USE_RE.findall(
                            f.read_text(encoding="utf-8", errors="replace")
                        ):
                            counts[name] = counts.get(name, 0) + 1
    return counts


def claude3p_config_dirs(home: Path, env: dict) -> list[Path]:
    """configLibrary 写两处：重定向的 run 家目录下，和这个账户真实的 %LOCALAPPDATA%（Electron 取应用目录不一定认
    环境变量）。真实那处跑完由 wipe_ondisk_key 删掉。"""
    dirs = [home / "AppData" / "Local" / "Claude-3p" / "configLibrary"]
    real = os.environ.get("LOCALAPPDATA")
    if real:
        dirs.append(Path(real) / "Claude-3p" / "configLibrary")
    return dirs


#: 用户级策略（官方 MDM 位置之一，CC Desktop Switch 在 Windows 上也写这里）：本地 configLibrary 没被读到时
#: 应用仍按标准模式加载 claude.ai（run 20261027T082635Z-022557 没有 Claude-3p 日志）。值一律 REG_SZ，数组 / 对象
#: 写成 JSON 字符串、布尔写 "true" / "false"（configuration-format：Value types in a profile or registry policy）
CLAUDE_POLICY_KEY = r"SOFTWARE\Policies\Claude"


def _policy_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return v if isinstance(v, str) else json.dumps(v)


def claude3p_policy_write(conf: dict) -> list[str]:
    """写 HKCU 策略的值。键本身由 `winlab admin claude-policy-acl` 一次性建好并授 tavotto-lab 写这一个键
    （Policies 普通用户写不进：run 20261027T084529Z-3dfb43 写入 0 条）；没建就写不进，返回空表。"""
    try:
        import winreg
    except ImportError:
        return []
    names = []
    with contextlib.suppress(OSError):
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, CLAUDE_POLICY_KEY, 0, winreg.KEY_SET_VALUE
        ) as k:
            for name, v in conf.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, _policy_value(v))
                names.append(name)
    return names


def claude3p_policy_wipe(key: str) -> dict:
    """删掉 HKCU 策略键下的全部值（键留着：它是管理员建的、tavotto-lab 只能写值），再核对：还有任何值都算没清干净。
    `present` = 还有值。"""
    try:
        import winreg
    except ImportError:
        return {"wiped": True, "present": False}
    with contextlib.suppress(OSError):
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            CLAUDE_POLICY_KEY,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE,
        ) as k:
            while True:
                try:
                    name = winreg.EnumValue(k, 0)[0]
                except OSError:
                    break
                winreg.DeleteValue(k, name)
    leaked, present = False, False
    with contextlib.suppress(OSError):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAUDE_POLICY_KEY) as k:
            i = 0
            while True:
                try:
                    _, val, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                present = True
                leaked = leaked or key in str(val)
                i += 1
    return {"wiped": not present and not leaked, "present": present}


def claude3p_isolated_config(
    home: Path,
    env: dict,
    mcp_cmd: list[str],
    mcp_env: dict,
    model_conf: dict,
    tool_names: list[str],
    pac_url: str = "",
) -> dict:
    """Claude Desktop on 3P 的本地配置（`configLibrary\\_meta.json` 记 appliedId，`<id>.json` 平铺键值，格式同
    in-app 配置窗口写的）：gateway → DeepSeek，模型显式列出、不做发现；tavotto 经 `managedMcpServers` 起本地
    stdio → 录制器，只预先放行 tavotto 自己的工具。返回 {files: 写下的配置文件（含 key，落盘例外）,
    policy_written: 写进策略键的值名, policy_expected: 应写的值名}——调用方要核对策略写全了才能起应用。"""
    model = model_conf.get("model") or DEFAULT_HOST_MODEL
    conf = {
        "inferenceProvider": "gateway",
        "inferenceGatewayBaseUrl": model_conf["base_url"],
        "inferenceGatewayApiKey": model_conf["api_key"],
        "inferenceGatewayAuthScheme": "bearer",
        # 应用只收「指向 Anthropic 模型名」的路由，非 claude 名字整条删掉（run 20261027T085727Z-9ddf76）；
        # DeepSeek 的 Anthropic 接口把 claude-sonnet* 映射到 deepseek-flash（其官方文档），请求只到 DeepSeek
        "inferenceModels": [{"name": CLAUDE3P_ROUTE, "labelOverride": f"DeepSeek ({model})"}],
        "modelDiscoveryEnabled": False,
        **CLAUDE3P_NO_ANTHROPIC,
        **({"egressProxyPacUrl": pac_url} if pac_url else {}),
        "managedMcpServers": [
            {
                "name": "tavotto",
                "transport": "stdio",
                "command": mcp_cmd[0],
                "args": mcp_cmd[1:],
                "env": mcp_env,
                "toolPolicy": {n: "allow" for n in tool_names},
            }
        ],
    }
    written = []
    policy_written = claude3p_policy_write(conf)
    for d in claude3p_config_dirs(home, env):
        d.mkdir(parents=True, exist_ok=True)
        cid = "tavotto-lab"
        (d / "_meta.json").write_text(json.dumps({"appliedId": cid}), encoding="utf-8")
        f = d / f"{cid}.json"
        f.write_text(json.dumps(conf, indent=2), encoding="utf-8")
        written.append(f)
    return {"files": written, "policy_written": policy_written, "policy_expected": list(conf)}


def sweep_stale_ondisk_configs(runs: Path) -> list[str]:
    """上一次 run 被强行结束（超时 / stop）时 finally 没机会跑：开跑前把所有旧 run 里残留的
    provider_config.json 删掉（不看内容，文件本身就是落盘例外的产物）。返回删掉的 run id。"""
    swept = []
    if runs.is_dir():
        for pc in runs.glob("*/work/zdata/.zcode/v2/provider_config.json"):
            with contextlib.suppress(OSError):
                pc.unlink()
                swept.append(pc.parents[4].name)
        for pc in runs.glob("*/work/cdhome/AppData/Local/Claude-3p/configLibrary/*.json"):
            with contextlib.suppress(OSError):
                pc.unlink()
                swept.append(pc.parents[6].name)
    real = os.environ.get("LOCALAPPDATA")
    if real:
        for pc in (Path(real) / "Claude-3p" / "configLibrary").glob("*.json"):
            with contextlib.suppress(OSError):
                pc.unlink()
                swept.append("LOCALAPPDATA")
    if claude3p_policy_wipe("\0")["wiped"] is False:
        swept.append("HKCU-policy-left")
    return sorted(set(swept))


def wipe_ondisk_key(run_dir: Path, env: dict, key: str) -> dict:
    """落盘例外的收尾：删掉含 key 的配置，抹掉 run 目录里其它出现，再扫 run 目录与 ZCode 应用数据目录核对**一处都没有**。
    应用数据目录里发现的直接删掉那个文件后再扫。返回 {"wiped": bool, "residual": [相对 / 应用目录名]}。"""
    needle = key.encode("utf-8")
    zdata = run_dir / "work" / "zdata"
    pc = zdata / ".zcode" / "v2" / "provider_config.json"
    with contextlib.suppress(OSError):
        pc.unlink()
    for d in claude3p_config_dirs(run_dir / "work" / "cdhome", env):
        for f in d.glob("*.json"):
            with contextlib.suppress(OSError):
                f.unlink()
    # 先删应用数据目录里的副本，再逐个文件抹 run 目录：任何一个文件读写失败都不中断收尾（Codex #1439），
    # 失败的文件留给下面的核对计入 residual / unreadable
    app_dirs = _zcode_app_dirs(env)
    for f in _files_containing(app_dirs, needle)[0]:
        with contextlib.suppress(OSError):
            f.unlink()
    for f in _files_containing([run_dir], needle)[0]:
        with contextlib.suppress(OSError):
            f.write_bytes(f.read_bytes().replace(needle, b"<redacted>"))
    left, unreadable = _files_containing([run_dir, *app_dirs], needle)
    policy = claude3p_policy_wipe(key)

    def name(p: Path) -> str:
        return str(p.relative_to(run_dir)) if run_dir in p.parents else p.name

    return {
        "wiped": not left
        and not unreadable
        and policy["wiped"],  # 读不了的文件 = 没核对完，不算清干净
        "policy_key_present": policy["present"],
        "residual": [name(p) for p in left][:10],
        "unreadable": [name(p) for p in unreadable][:10],
        "checked_app_dirs": [p.name for p in app_dirs],
    }


WORKBUDDY_LOGIN_HOST = "workbuddy.cn"
#: WorkBuddy 自动更新把新版本安装包下进 TEMP 下的这个目录（Lab 实测 `workbuddy-update-x64\WorkBuddy-Setup-5.9.3.….exe`）
WORKBUDDY_UPDATE_GLOB = "workbuddy-update-*"
#: WorkBuddy 的后台进程（daemon / 运行时）映像路径里都带这个；删「家」之前要先结束它们（否则 WinError 5）
WORKBUDDY_PROCESS_TOKENS = ("workbuddy",)
QR_LOGIN_TIMEOUT_S = 600


def _home_env(home: Path) -> dict[str, str]:
    """把宿主的用户目录整个指到 run 目录（Electron 的 homedir 取 USERPROFILE，应用数据取 APPDATA / LOCALAPPDATA）。"""
    roaming, local = home / "AppData" / "Roaming", home / "AppData" / "Local"
    for d in (roaming, local):
        d.mkdir(parents=True, exist_ok=True)
    return {
        "USERPROFILE": str(home),
        "HOME": str(home),
        "APPDATA": str(roaming),
        "LOCALAPPDATA": str(local),
    }


def workbuddy_isolated_config(home: Path, mcp_cmd: list[str], mcp_env: dict) -> Path:
    """WorkBuddy 的 MCP 配置（`~/.workbuddy/mcp.json` 的 mcpServers，stdio → 录制器）。不写任何凭据。"""
    f = home / ".workbuddy" / "mcp.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "tavotto": {"command": mcp_cmd[0], "args": mcp_cmd[1:], "env": mcp_env}
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    # 用户自己加的 MCP 要在连接器页点「Trust」才会加载（run 20261027T071832Z-65d729：Agent 回「tavotto 工具不在」）。
    # WorkBuddy 5.8.3 把信任记在同目录 mcp-approvals.json：键 = 「配置指纹::服务名」，值 = 毫秒时间戳；指纹 =
    # sha256(command | 排序后的 args 逗号连接 | 排序后的 env 键名逗号连接)。这里替用户点一次，只信任这一条
    approvals = f.parent / "mcp-approvals.json"
    try:
        known = json.loads(approvals.read_text(encoding="utf-8"))
        known = known if isinstance(known, dict) else {}
    except (OSError, ValueError):
        known = {}
    known[f"{workbuddy_trust_hash(mcp_cmd, mcp_env)}::tavotto"] = int(time.time() * 1000)
    approvals.write_text(json.dumps(known, indent=2), encoding="utf-8")
    return f


def workbuddy_trust_hash(mcp_cmd: list[str], mcp_env: dict) -> str:
    """WorkBuddy 5.8.3 computeTrustConfigHash 对 stdio 服务的算法（没有 cwd 字段时）。"""
    material = "|".join(
        [mcp_cmd[0], ",".join(sorted(str(a) for a in mcp_cmd[1:])), ",".join(sorted(mcp_env))]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


#: Windows 凭据管理器里可能属于 WorkBuddy 的条目（Electron keytar 等写在这里，不随环境变量隔离）
WORKBUDDY_CRED_FILTERS = ("*workbuddy*", "*WorkBuddy*", "*codebuddy*", "*CodeBuddy*")


def _delete_credentials(filters: tuple[str, ...]) -> list[str]:
    """按目标名通配删掉当前用户的凭据条目；返回删掉的目标名。非 Windows 返回空。"""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    removed: list[str] = []
    for flt in filters:
        count = wintypes.DWORD()
        arr = ctypes.POINTER(ctypes.POINTER(CREDENTIAL))()
        if not adv.CredEnumerateW(flt, 0, ctypes.byref(count), ctypes.byref(arr)):
            continue
        try:
            items = [(arr[i].contents.TargetName, arr[i].contents.Type) for i in range(count.value)]
        finally:
            adv.CredFree(arr)
        for target, typ in items:
            if target not in removed and adv.CredDeleteW(target, typ, 0):
                removed.append(target)
    return removed


def workbuddy_home(lab: Lab) -> Path:
    return lab.state / "workbuddy-home"


def wipe_login_state(run_dir: Path) -> dict:
    """扫码登录格的收尾：删掉 run 目录里的「家」与登录用 Edge 配置，删掉凭据管理器里 WorkBuddy 的条目，再核对都不在了。"""
    work = run_dir / "work"
    left_dirs = []
    errors = {}
    # 登录态常驻在 state\workbuddy-home（用户 2026-10-27）；这里只收本次 run 的东西：登录用的 Edge 配置、旧版放在
    # run 里的「家」。WorkBuddy 的后台进程一并结束（不让它在两次 run 之间常驻）
    if os.name == "nt":
        with contextlib.suppress(Exception):
            _kill_matching(lambda img: any(t in img.lower() for t in WORKBUDDY_PROCESS_TOKENS))
    for d in (work / "wbhome", work / "edge-login"):
        err = _force_rmtree(d, WORKBUDDY_PROCESS_TOKENS)
        if d.exists():
            left_dirs.append(d.name)
            errors[d.name] = err
    removed: list[str] = []
    left: list[str] = []  # 凭据管理器里的登录条目随常驻登录态保留；撤销走 sweep --workbuddy-logout
    return {
        "wiped": not left_dirs,
        "persistent_login": "state\\workbuddy-home (user-approved 2026-10-27; `winlab sweep --workbuddy-logout` removes it)",
        "dirs_left": left_dirs,
        "errors": errors,
        "credentials_removed": removed,
        "credentials_left": left,
    }


_LONG_PREFIX = "\\\\?\\"


def _long_path(p: Path) -> Path:
    """Windows 扩展长度路径前缀：WorkBuddy 的运行时目录很深，Lab 的 LongPathsEnabled=0 时普通路径删不掉
    （run 20261026T164733Z-d2e08d 的 wbhome 留了下来）。"""
    if os.name != "nt":
        return p
    s = str(p.resolve())
    return Path(s if s.startswith(_LONG_PREFIX) else _LONG_PREFIX + s)


def _under_dir(img: str, d: Path) -> bool:
    a = os.path.normcase(os.path.normpath(img))
    b = os.path.normcase(os.path.normpath(str(d)))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _kill_matching(pred) -> list[str]:
    """结束当前用户下映像路径满足 pred 的进程（不在 Job 里的宿主后台进程，如 WorkBuddy 的 daemon）。"""
    import ctypes
    from ctypes import wintypes

    import window_probe as P  # 同目录部署；映像路径查询的唯一出处

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi")
    arr = (wintypes.DWORD * 4096)()
    got = wintypes.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
        return []
    killed = []
    for pid in list(arr)[: got.value // ctypes.sizeof(wintypes.DWORD)]:
        if pid in (0, os.getpid()):
            continue
        img = P._image_path(pid) or ""
        if not img or not pred(img):
            continue
        h = k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if h:
            if k32.TerminateProcess(h, 1):
                killed.append(Path(img).name)
            k32.CloseHandle(h)
    if killed:
        time.sleep(2)  # 句柄释放
    return killed


def _force_rmtree(d: Path, kill_tokens: tuple[str, ...] = ()) -> str | None:
    """删一个目录树，删不掉也不抛：先结束映像在它下面的进程（WorkBuddy 在「家」里跑的运行时不在 Job 里，
    run 20261026T170159Z-0b45c5 的 wbhome 因此删不掉、登录态留在了盘上），再用长路径删、最多三次。返回最后的错误。"""
    if not d.exists():
        return None
    if os.name == "nt":
        with contextlib.suppress(Exception):
            _kill_matching(
                lambda img: _under_dir(img, d) or any(t in img.lower() for t in kill_tokens)
            )
    err = None
    for attempt in range(3):
        try:
            _rmtree_no_follow(_long_path(d))
            return None
        except FileNotFoundError:
            return None
        except OSError as exc:
            err = f"{type(exc).__name__}: {exc}"[:200]
            if attempt == 0 and os.name == "nt":
                # 宿主给自己的目录设了只给它自己的 ACL（WorkBuddy 的 connectors\、logs\：WinError 5）：
                # 我们是所有者，改回继承的权限再删（只动这棵要删的树）
                subprocess.run(
                    ["icacls", str(d), "/reset", "/T", "/C", "/Q"],
                    capture_output=True,
                    timeout=300,
                )
                subprocess.run(
                    ["attrib", "-R", "-S", "-H", str(d / "*"), "/S", "/D"],
                    capture_output=True,
                    timeout=300,
                )
            time.sleep(2)
    return err if d.exists() else None


def cmd_sweep(lab: Lab, workbuddy_logout: bool = False) -> dict:
    """只做收尾：删掉所有旧 run 里的落盘 key 配置与登录目录（不跑任何任务）。正在跑的那一个不碰。"""
    holder = read_lock(lab)
    if holder is not None or lock_is_fresh(lab):
        return {"result": "error", "summary": "a job is running; retry after it finishes"}
    swept = sweep_stale_ondisk_configs(lab.runs) + sweep_stale_login_dirs(lab.runs)
    logout = None
    if workbuddy_logout:
        # 撤销常驻登录态：结束 WorkBuddy 进程、删「家」、删凭据管理器条目，再核对
        err = _force_rmtree(workbuddy_home(lab), WORKBUDDY_PROCESS_TOKENS)
        removed = _delete_credentials(WORKBUDDY_CRED_FILTERS)
        logout = {
            "home_removed": not workbuddy_home(lab).exists(),
            "error": err,
            "credentials_removed": removed,
            "credentials_left": _delete_credentials(WORKBUDDY_CRED_FILTERS),
        }
    left = {
        str(d.relative_to(lab.runs)): (
            _force_rmtree(d, WORKBUDDY_PROCESS_TOKENS) if d.is_dir() else "file remains"
        )
        for pat in (
            "*/work/wbhome",
            "*/work/edge-login",
            "*/work/zdata/.zcode/v2/provider_config.json",
        )
        for d in lab.runs.glob(pat)
    }
    left = {k: v for k, v in left.items() if (lab.runs / k).exists()}
    # 撤销登录态是用户要的那件事：「家」删不掉或凭据还在，整次就不算完成（Codex #1448 P2）
    logout_failed = logout is not None and (
        not logout["home_removed"] or bool(logout["credentials_left"])
    )
    return {
        "result": "passed" if not left and not logout_failed else "error",
        "summary": f"swept {len(swept)} run(s); {len(left)} left"
        + ("; WorkBuddy sign-in state NOT fully revoked" if logout_failed else ""),
        "swept": swept,
        "left": dict(list(left.items())[:20]),
        **({"workbuddy_logout": logout} if logout is not None else {}),
    }


def sweep_stale_login_dirs(runs: Path) -> list[str]:
    """被强行结束的旧 run 留下的「家」与登录用 Edge 配置：开跑前删掉。返回 run id。"""
    swept: list[str] = []
    if runs.is_dir():
        for d in [*runs.glob("*/work/wbhome"), *runs.glob("*/work/edge-login")]:
            _force_rmtree(d, WORKBUDDY_PROCESS_TOKENS)
            rid = d.parents[1].name
            if not d.exists() and rid not in swept:
                swept.append(rid)
    return swept


def claude_isolated_config(cfg: Path, proj: Path) -> None:
    """隔离的 CLAUDE_CONFIG_DIR：预先放行 mcp__tavotto（只这一个服务器，不是放开全部），跳过首次引导，信任项目目录。
    `claude mcp add` 已经在这里写好 .claude.json 的 mcpServers，这里只合并其它键。"""
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "settings.json").write_text(
        json.dumps({"permissions": DESKTOP_CLAUDE_PERMISSIONS}, indent=2), encoding="utf-8"
    )
    _json_merge_file(
        cfg / ".claude.json",
        {"hasCompletedOnboarding": True},
    )
    state = json.loads((cfg / ".claude.json").read_text(encoding="utf-8"))
    projects = state.setdefault("projects", {})
    for key in {str(proj), proj.as_posix()}:
        projects.setdefault(key, {}).update(hasTrustDialogAccepted=True)
    (cfg / ".claude.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


def driver_argv(
    py: Path,
    driver: Path,
    *,
    exe: str,
    root: str,
    profile: Path,
    ext_dir: Path,
    workspace: Path,
    prompt_file: Path,
    rec_log: Path,
    out_dir: Path,
    label: str,
    open_uri: str = "none",
    kind: str = "vscode",
    extra: list[str] | None = None,
) -> list[str]:
    """交互会话里跑驱动器的 argv（登记任务的固定形状；没有任何透传）。"""
    return [
        str(py),
        "-I",
        str(driver),
        "--exe",
        exe,
        "--root",
        root,
        "--user-data-dir",
        str(profile / "data"),
        "--extensions-dir",
        str(ext_dir),
        "--workspace",
        str(workspace),
        "--prompt-file",
        str(prompt_file),
        "--rec-log",
        str(rec_log),
        "--out-dir",
        str(out_dir),
        "--label",
        label,
        "--quiet-s",
        str(DRIVER_QUIET_S),
        "--max-s",
        str(DRIVER_MAX_S),
        "--first-traffic-s",
        str(DRIVER_FIRST_TRAFFIC_S),
        "--open-uri",
        open_uri,
        "--kind",
        kind,
        *(extra or []),
    ]


# ----------------------------------------------------------------------------- 「接入 AI 编辑器」真机验收
#: 接入前放进每个目标文件的「旁人条目」：断开后必须原样还在（按钮只删 tavotto 那一项）。它起不来也无害：
#: ZCode 那份 enabled=false，WorkBuddy 没有它的信任记录就不加载
CONNECT_DECOY = "lab-keep-me"
CONNECT_DECOY_ENTRY = {"command": "cmd.exe", "args": ["/c", "exit", "0"], "env": {}}
#: 按钮写的那一条里，授权根的环境变量（`TAVOTTO_MCP_ROOTS`，与服务端读的同名）。点一下就接、不选文件夹之后（用户
#: 2026-11-04，ADR 0009 §1b）按钮不再写它
CONNECT_ROOTS_ENV = "TAVOTTO_MCP_ROOTS"
#: 按钮应当给每个宿主写的 `env`——执行器自己的知识，不 import 产品：WorkBuddy 的服务 cwd 是会话工作目录、自己报项目，
#: 什么都不写；ZCode 写本机兜底（服务端的范围 = 本机任意位置，只拦凭据类文件）
CONNECT_EXPECTED_ENV = {"zcode": {"TAVOTTO_MCP_SCOPE": "local"}, "workbuddy": {}}


def connect_targets(host_id: str, home: Path) -> list[tuple[Path, tuple[str, ...]]]:
    """按钮应当写的文件，以及 tavotto 那一条所在的键路径。这是**执行器自己的**知识——zcode-native / workbuddy-native
    两格实测宿主读这些位置——不 import 产品的 hostconnect：拿被测代码当判据等于没判。"""
    if host_id == "zcode":
        servers = ("mcp", "servers")
        return [
            (home / ".zcode" / "cli" / "config.json", servers),
            (home / ".zcode" / "workspace" / "default" / ".zcode" / "config.json", servers),
        ]
    if host_id == "workbuddy":
        return [(home / ".workbuddy" / "mcp.json", ("mcpServers",))]
    raise KeyError(host_id)


def _read_json(f: Path) -> dict | None:
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _servers(d: dict, path: tuple[str, ...], create: bool = False) -> dict | None:
    box = d
    for k in path:
        nxt = box.get(k)
        if not isinstance(nxt, dict):
            if not create:
                return None
            nxt = box[k] = {}
        box = nxt
    return box


def _decoy(path: tuple[str, ...]) -> dict:
    return (
        dict(CONNECT_DECOY_ENTRY, type="stdio", enabled=False)
        if path == ("mcp", "servers")
        else dict(CONNECT_DECOY_ENTRY)
    )


def prepare_connect_targets(targets: list[tuple[Path, tuple[str, ...]]]) -> dict[str, dict]:
    """接入之前：每个目标文件里去掉上一次留下的 tavotto、放进旁人条目，其余键不动。返回接入前的样子（断开后要逐键相同）。"""
    before: dict[str, dict] = {}
    for f, path in targets:
        d = _read_json(f) or {}
        box = _servers(d, path, create=True)
        box.pop("tavotto", None)
        box[CONNECT_DECOY] = _decoy(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d, indent=2), encoding="utf-8")
        before[str(f)] = json.loads(json.dumps(d))
    return before


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def judge_connect_written(connect: dict) -> dict:
    """按钮写完之后逐字核对：每个目标文件里有且只多了 tavotto 一条；命令 = 安装目录里的 tavotto-cli.exe，参数 = ["mcp"]，
    env = `CONNECT_EXPECTED_ENV` 里这个宿主的那一份；几个文件里的那一条相同；WorkBuddy 另有这一条的信任记录（键按执行器自己的算法算）。"""
    problems: list[str] = []
    written = None
    for f, path in connect["targets"]:
        d = _read_json(f)
        if d is None:
            problems.append(f"{f.name}: missing or not JSON")
            continue
        box = _servers(d, path) or {}
        entry = box.get("tavotto")
        if not isinstance(entry, dict):
            problems.append(f"{f.name}: no tavotto entry under {'.'.join(path)}")
            continue
        rest = json.loads(json.dumps(d))
        (_servers(rest, path) or {}).pop("tavotto", None)
        if rest != connect["before"][str(f)]:
            problems.append(f"{f.name}: other keys changed")
        if not _same_path(str(entry.get("command", "")), str(connect["cli"])):
            problems.append(f"{f.name}: command is not the installed tavotto-cli.exe")
        if entry.get("args") != ["mcp"]:
            problems.append(f"{f.name}: args {entry.get('args')!r} != ['mcp']")
        env = entry.get("env")
        want_env = CONNECT_EXPECTED_ENV[connect["host_id"]]
        if env != want_env:
            problems.append(f"{f.name}: env {env!r} != {want_env!r}")
        if written is None:
            written = entry
        elif entry != written:
            problems.append(f"{f.name}: entry differs from the first target's")
    if written is not None and connect["host_id"] == "workbuddy":
        approvals = _read_json(connect["real_home"] / ".workbuddy" / "mcp-approvals.json") or {}
        cmd = [str(written.get("command")), *[str(a) for a in written.get("args") or []]]
        trust = f"{workbuddy_trust_hash(cmd, written.get('env') or {})}::tavotto"
        if trust not in approvals:
            problems.append("mcp-approvals.json: no trust record for the written entry")
    return {"ok": not problems and written is not None, "problems": problems, "written": written}


#: 发行安装包的文件名里带版本（`Tavotto-0.19.0-Windows-Setup.exe`），与卸载项的 DisplayVersion 对得上
SETUP_VERSION_RE = re.compile(r"^Tavotto-(\d+\.\d+\.\d+(?:[-.][0-9A-Za-z.]+)?)-Windows-Setup\.exe$")


def pick_fresh_tavotto(found: list[dict], before: set[str], package: str) -> dict | None:
    """这次装出来的那一份。卸不掉的旧安装（如只剩卸载项的 beta）不挡这次，但也绝不能顶替它：
    包名带版本时只认 `DisplayName == "Tavotto"` 且 DisplayVersion 与包名相同的那一份（同版本覆盖装也认得出）；
    包名读不出版本时只认这次新出现的安装位置。Lab run 20261028T104530Z-f3adab：按位置取拿到了残留的 beta。"""
    m = SETUP_VERSION_RE.fullmatch(package)
    if m:
        hits = [
            e
            for e in found
            if e.get("DisplayName") == "Tavotto" and e.get("DisplayVersion") == m.group(1)
        ]
    else:
        hits = [e for e in found if e["InstallLocation"] not in before]
    return hits[-1] if len(hits) == 1 else None


def install_tavotto_for_connect(setup: Path, base: dict) -> tuple[dict | None, dict | None]:
    """装被测的 Tavotto 安装包（非管理员 currentUser 静默装，同 desktop-window）；返回 (connect 上下文, 提前收场的结论)。"""
    cleaned = uninstall_all()
    before = {e["InstallLocation"] for e in _hkcu_installs()}
    proc = subprocess.run([str(setup), "/S"], capture_output=True, timeout=900)
    found = _hkcu_installs()
    mine = pick_fresh_tavotto(found, before, setup.name)
    base["tavotto"] = {
        "installer_exit_code": proc.returncode,
        "version": mine.get("DisplayVersion") if mine else None,
        "display": mine.get("DisplayName") if mine else None,
        "leftover_installs": []
        if cleaned
        else sorted(str(e.get("DisplayName")) for e in found if e is not mine),
    }
    if proc.returncode != 0 or mine is None:
        # 装失败、或认不出哪一份是这次装的：绝不拿残留的旧版本当被测版本（Codex #1473 P1）
        return None, {
            **base,
            "result": "error",
            "summary": f"Tavotto installer exit {proc.returncode}; no install matching {setup.name}",
        }
    shell = Path(mine["InstallLocation"]) / "Tavotto.exe"
    if not shell.is_file():
        return None, {
            **base,
            "result": "error",
            "summary": "Tavotto silent install did not produce Tavotto.exe",
        }
    # 冻结的引擎在安装目录的子目录里（sidecar 那一份旁边，同 installer-check 的找法），不在壳旁边
    cli = next(
        iter(sorted(shell.parent.rglob("tavotto-cli.exe"))), shell.with_name("tavotto-cli.exe")
    )
    if not cli.is_file():
        return None, {
            **base,
            "result": "failed",
            "summary": "installed Tavotto has no tavotto-cli.exe",
        }
    if not webview2_policy_ok(shell):
        return None, {
            **base,
            "result": "environment_unavailable",
            "summary": f"HKLM WebView2 debug-port policy missing for {shell.name}: run `winlab.py admin gui-setup`",
        }
    return {"shell": shell, "cli": cli, "wrapped": False, "install_dir": shell.parent}, None


def tavotto_config_env(env: dict, work: Path) -> dict:
    """问装好的 `tavotto-cli hosts list` 时的环境：配置目录与驱动器给 Tavotto 的同一个（hosts.json 在那里）。
    用户目录**不改**——Tavotto 本身也用真实的用户目录起（见 connect_driver 的 `tavotto_env`）。"""
    return dict(env, TAVOTTO_CONFIG_DIR=str(work / "tavotto-config"), TAVOTTO_NO_TELEMETRY="1")


def _connect_driver_round(
    lab: Lab, run_id: str, run_dir: Path, env: dict, connect: dict, action: str
) -> dict:
    work = run_dir / "work"
    ev = run_dir / "evidence" / "desktop-connect"
    ev.mkdir(parents=True, exist_ok=True)
    opened = work / "tavotto-open"
    if not opened.is_dir():
        # 给 Tavotto 打开的项目：只放示例 PDF（「仅排版」素材，打开时不跑脚本），与宿主用的项目分开
        opened.mkdir(parents=True)
        for pdf in sorted((lab.repo / "examples" / "figures").glob("*.pdf")):
            shutil.copy2(pdf, opened / pdf.name)
    label = f"tavotto-{action}"
    argv = [
        str(lab.venv_python()),
        "-I",
        str(Path(__file__).resolve().parent / "connect_driver.py"),
        "--exe",
        str(connect["shell"]),
        "--root",
        str(connect["shell"].parent),
        "--open",
        str(opened),
        "--host",
        connect["host_id"],
        "--action",
        action,
        "--out-dir",
        str(ev),
        "--label",
        label,
        "--state-dir",
        str(work),
    ]
    step = run_in_gui(lab, run_id, argv, work, env, ev / f"driver-{action}", 1200)
    info: dict = {}
    with contextlib.suppress(OSError, ValueError):
        info = json.loads((ev / f"{label}.json").read_text(encoding="utf-8"))
    return {"step": step, "driver": info}


def tavotto_hosts_list(connect: dict, env: dict, work: Path) -> dict | None:
    """装好的 tavotto-cli 自己怎么看（`hosts list --json`，与界面那一组同一个来源）：界面和文件对不上时看它。"""
    try:
        p = subprocess.run(
            [str(connect["cli"]), "hosts", "list", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tavotto_config_env(env, work),
            timeout=180,
        )
        d = json.loads(p.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    row = [h for h in d.get("hosts") or [] if h.get("id") == connect["host_id"]]
    return {"project_root": d.get("project_root"), "row": row[0] if row else None}


def _backups(targets: list[tuple[Path, tuple[str, ...]]]) -> set[str]:
    return {
        str(b)
        for f, _ in targets
        if f.parent.is_dir()
        for b in f.parent.glob(f"{f.name}.tavotto-backup-*")
    }


def snapshot_real_targets(connect: dict) -> None:
    """真实用户目录里的目标文件（与 WorkBuddy 的信任文件）跑前的原样；`restore_real_targets` 跑完还原。"""
    files = [f for f, _ in connect["targets"]]
    if connect["host_id"] == "workbuddy":
        files.append(connect["real_home"] / ".workbuddy" / "mcp-approvals.json")
    connect["originals"] = {str(f): (f.read_bytes() if f.is_file() else None) for f in files}
    connect["backups_before"] = _backups(connect["targets"])
    # 这台账户上宿主的用户目录可能还不存在（WorkBuddy 平时跑在隔离的家里）：接入前由 prepare 建出来，跑完删掉建的
    created: list[str] = []
    for f in files:
        d = f.parent
        while d != connect["real_home"] and not d.exists() and str(d) not in created:
            created.append(str(d))
            d = d.parent
    connect["created_dirs"] = sorted(created, key=len, reverse=True)


def restore_real_targets(connect: dict) -> dict:
    """还原跑前的原样，但**不留 tavotto 那一条**（Lab 账户的真实目录不该带着它，含此前调试留下的）；删掉本次接入时
    Tavotto 生成的备份文件。返回还原了什么，进报告。"""
    paths = dict(connect["targets"])
    restored, removed = [], []
    for name, raw in (connect.get("originals") or {}).items():
        f = Path(name)
        if raw is None:
            if f.exists():
                f.unlink()
                removed.append(f.name)
            continue
        if f in paths:
            d = json.loads(raw.decode("utf-8-sig") or "{}")
            box = _servers(d, paths[f])
            if box is not None:
                box.pop("tavotto", None)
            raw = json.dumps(d, indent=2).encode("utf-8")
        f.write_bytes(raw)
        restored.append(f.name)
    for b in _backups(connect["targets"]) - connect.get("backups_before", set()):
        with contextlib.suppress(OSError):
            Path(b).unlink()
            removed.append(Path(b).name)
    for d in connect.get("created_dirs", []):
        with contextlib.suppress(OSError):
            Path(d).rmdir()  # 只删空的：里面要是有别人的东西就留着
            removed.append(Path(d).name + "\\")
    return {"restored": restored, "removed": removed}


def connect_via_button(lab, run_id, run_dir, env, connect, host_home, proj, base) -> dict | None:
    """在 Tavotto 里真点「接入」，在真实用户目录里逐字核对它写的配置；返回 None = 可以接着跑宿主，否则是提前收场的结论。
    宿主自己跑在隔离的家里（`host_home`）：核对通过后由 `wrap_connected_entry` 把那一条（包上录制器）放进宿主的家。"""
    levels = base["levels"]
    real_home = Path(os.environ.get("USERPROFILE") or Path.home())
    connect.update(
        real_home=real_home,
        host_home=host_home,
        proj=proj,
        targets=connect_targets(connect["host_id"], real_home),
        host_targets=connect_targets(connect["host_id"], host_home),
    )
    snapshot_real_targets(connect)
    connect["before"] = prepare_connect_targets(connect["targets"])
    r = _connect_driver_round(lab, run_id, run_dir, env, connect, "connect")
    base["connect"] = {"driver": r["driver"], "gui": r["step"].get("gui")}
    if r["step"].get("gui") == "no_interactive_session":
        levels["connect"] = "environment_unavailable"
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "no interactive session for tavotto-lab: run `winlab.py admin gui-setup` and reboot",
        }
    drv = r["driver"]
    if drv.get("error"):
        levels["connect"] = "error"
        return {
            **base,
            "result": "error",
            "summary": f"Tavotto 「接入」 for {connect['host_id']}: {drv['error']}",
        }
    verdict = judge_connect_written(connect)
    base["connect"]["written"] = {"ok": verdict["ok"], "problems": verdict["problems"]}
    base["connect"]["entry"] = verdict["written"]
    base["connect"]["cli_list"] = tavotto_hosts_list(connect, env, run_dir / "work")
    ui_connected = bool((drv.get("after") or {}).get("connected"))
    base["connect"]["ui_connected"] = ui_connected
    if not verdict["ok"]:
        levels["connect"] = "failed"
        return {
            **base,
            "result": "failed",
            "summary": f"Tavotto wrote the {connect['host_id']} config wrong: {'; '.join(verdict['problems'])[:300]}",
        }
    # 文件写对了、界面却没认出「已接入」：按钮这一侧算失败，但宿主照跑（写下的那一条能不能用是另一件事）
    levels["connect"] = "passed" if ui_connected else "failed"
    connect["written"] = verdict["written"]
    return None


def wrap_connected_entry(connect: dict, mcp_cmd: list[str]) -> None:
    """跑宿主的那段时间：录制器包在按钮写的那条命令外面（只换 command / args，env 不动），**真实用户目录与宿主隔离的家
    两处都放**——ZCode 设了 ZCODE_DATA_BASE_DIR 仍读真实 `~/.zcode` 的用户级配置（Lab run 20261028T112629Z-e43fb2：
    宿主用的是按钮原样写的那条，录制器一行没收到）。断开前 `unwrap_connected_entry` 把真实目录里的换回原样。
    WorkBuddy 的信任按条目指纹记：给包过的那一条在宿主的家里另记一条。"""
    wrapped = {**connect["written"], "command": mcp_cmd[0], "args": mcp_cmd[1:]}
    for f, path in [*connect["targets"], *connect["host_targets"]]:
        d = _read_json(f) or {}
        _servers(d, path, create=True)["tavotto"] = wrapped
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d, indent=2), encoding="utf-8")
    if connect["host_id"] == "workbuddy":
        approvals = connect["host_home"] / ".workbuddy" / "mcp-approvals.json"
        known = _read_json(approvals) or {}
        key = f"{workbuddy_trust_hash(mcp_cmd, wrapped.get('env') or {})}::tavotto"
        known[key] = int(time.time() * 1000)
        approvals.write_text(json.dumps(known, indent=2), encoding="utf-8")
        connect["wrapped_trust"] = key
    connect["wrapped"] = True


def unwrap_connected_entry(connect: dict) -> None:
    """宿主跑完：真实目录里换回按钮写的原样（断开要在它上面判），宿主的家里删掉放进去的那一条与另记的信任。"""
    for f, path in connect["targets"]:
        d = _read_json(f) or {}
        _servers(d, path, create=True)["tavotto"] = connect["written"]
        f.write_text(json.dumps(d, indent=2), encoding="utf-8")
    for f, path in connect["host_targets"]:
        if any(f == g for g, _ in connect["targets"]):
            continue
        d = _read_json(f)
        box = _servers(d, path) if d else None
        if box is not None and "tavotto" in box:
            box.pop("tavotto")
            f.write_text(json.dumps(d, indent=2), encoding="utf-8")
    if connect.get("wrapped_trust"):
        approvals = connect["host_home"] / ".workbuddy" / "mcp-approvals.json"
        known = _read_json(approvals) or {}
        known.pop(connect["wrapped_trust"], None)
        approvals.write_text(json.dumps(known, indent=2), encoding="utf-8")
    connect["wrapped"] = False


def judge_disconnected(connect: dict) -> list[str]:
    """断开之后：每个目标文件与接入前逐键相同（tavotto 没了，旁人条目与其余键都在）。"""
    problems = []
    for f, _ in connect["targets"]:
        d = _read_json(f)
        if d is None:
            problems.append(f"{f.name}: missing or not JSON after disconnect")
        elif d != connect["before"][str(f)]:
            problems.append(f"{f.name}: differs from before connect")
    return problems


def finish_connect_cell(lab, run_id, run_dir, env, connect, out: dict) -> dict:
    """宿主跑完 → Tavotto 认出「已接入」→ 点「断开」→ 核对文件与接入前相同；把两项并进结论。"""
    levels = out["levels"]
    unwrap_connected_entry(connect)
    r = _connect_driver_round(lab, run_id, run_dir, env, connect, "disconnect")
    drv = r["driver"]
    if drv.get("error") == "no page on the sidecar origin":
        # 起来了但渲染服务没就绪（错误页）。嫌疑：宿主拉起的 `tavotto-cli mcp` 在宿主退出后还活着（WorkBuddy 的 daemon
        # 不在 Job 里）。先记下此刻还活着的 Tavotto 进程，只结束它们，再起一次——第二次好了就坐实了这个冲突
        first = {
            "error": drv["error"],
            "targets": drv.get("targets"),
            "sidecar_log_tail": drv.get("sidecar_log_tail"),
        }
        if os.name == "nt":
            tav = str(connect["install_dir"]).lower()
            first["tavotto_procs_killed"] = _kill_matching(lambda img: img.lower().startswith(tav))
            if connect["host_id"] == "workbuddy":
                # WorkBuddy 的后台进程不全在安装目录下（运行时在它的家里）：按映像路径里的名字结束
                first["host_procs_killed"] = _kill_matching(
                    lambda img: any(t in img.lower() for t in WORKBUDDY_PROCESS_TOKENS)
                )
        out["disconnect_first_try"] = first
        r = _connect_driver_round(lab, run_id, run_dir, env, connect, "disconnect")
        drv = r["driver"]
    problems = []
    if drv.get("error"):
        problems.append(drv["error"])
    elif not (drv.get("before") or {}).get("connected"):
        problems.append("Tavotto did not show its own entry as connected before disconnect")
    elif (drv.get("after") or {}).get("connected"):
        problems.append("row still shows connected after 「断开」")
    problems += judge_disconnected(connect)
    levels["disconnect"] = "passed" if not problems else ("error" if drv.get("error") else "failed")
    out["disconnect"] = {
        "driver": drv,
        "gui": r["step"].get("gui"),
        "problems": problems,
        "host_procs_killed": connect.get("host_procs_killed", []),
    }
    out["result"] = av.aggregate(
        [levels[k] for k in ("L2", "L3", "L4", "L5", "connect", "disconnect")]
    )
    out["summary"] = (
        f"{out.get('summary', '')}; connect={levels['connect']} disconnect={levels['disconnect']}"
    )
    return out


def run_desktop_live_task(
    lab: Lab,
    run_id: str,
    run_dir: Path,
    env: dict,
    model_conf: dict,
    mode: str,
    connect_package: str | None = None,
) -> dict:
    cell = DESKTOP_LIVE[mode]
    host = DESKTOP_HOSTS[cell.host]
    ext = DESKTOP_EXTENSIONS[cell.extension] if cell.extension else None
    swept = sweep_stale_ondisk_configs(lab.runs) if mode in DESKTOP_LIVE_ONDISK_MODES else []
    if mode in DESKTOP_LIVE_LOGIN_MODES:
        swept += sweep_stale_login_dirs(lab.runs)
    levels = {"L2": "not_tested", "L3": "not_run", "L4": "not_run", "L5": "not_run"}
    base: dict = {
        "host": {"id": host.id, "name": host.name, "pinned_version": host.version},
        "extension": {"id": ext.id, "pinned_version": ext.version, "sha256": ext.sha256}
        if ext
        else None,
        "native_agent": cell.native,
        **({"swept_stale_ondisk_configs": swept} if swept else {}),
        # WorkBuddy 用登录账户自带的模型（界面上可见，如 GLM-5.3-Flash），不经我们的 key
        "model": {"provider": "workbuddy-account", "model": None}
        if cell.native and host.id == "workbuddy"
        else {
            "provider": model_conf.get("provider"),
            "model": "deepseek-flash",  # DeepSeek 把 claude-sonnet* 路由映射到它
            "route": CLAUDE3P_ROUTE,
        }
        if cell.native and host.id == "claude-desktop"
        else {
            "provider": model_conf.get("provider"),
            "model": model_conf.get("model")
            or DEFAULT_HOST_MODEL,  # 与 _host_model_env 实际传给宿主的同一个
        },
        "levels": levels,
    }
    py = lab.venv_python()
    if not py.exists():
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    tavotto_setup = None
    if connect_package is not None:
        tavotto_setup, err = package_path(lab, connect_package)
        if err:
            return {**base, "result": "environment_unavailable", "summary": err}
        levels.update(connect="not_run", disconnect="not_run")
    if mode == "claude-desktop-native" and not _pinned_cached(lab, host):
        # 这一格不从 Anthropic 下载任何东西（用户 2026-10-27）：只用 L2 时已下好、已核散列的那份
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "Claude Desktop installer is not in the Lab cache; this cell never downloads it",
        }
    setup, dl = fetch_pinned(lab, host)
    base["download"] = {"host": dl}
    if setup is None:
        res = "error" if "sha256_mismatch" in dl else "environment_unavailable"
        return {**base, "result": res, "summary": dl.get("unavailable", "host installer rejected")}
    vsix, xl = fetch_extension(lab, ext) if ext else (None, {"skipped": "native agent"})
    base["download"]["extension"] = xl
    if ext and vsix is None:
        if "sha256_mismatch" in xl:
            return {
                **base,
                "result": "error",
                "summary": "extension package SHA-256 does not match the pin",
            }
        return {**base, "result": "environment_unavailable", "summary": xl.get("unavailable", "")}
    sig = authenticode(setup)
    base["signature"] = sig
    if sig["status"] != "Valid":
        return {
            **base,
            "result": "error",
            "summary": f"installer Authenticode status {sig['status']!r}",
        }
    work = run_dir / "work"
    ev = run_dir / "evidence" / "desktop-live"
    work.mkdir(parents=True, exist_ok=True)
    ev.mkdir(parents=True, exist_ok=True)
    henv = network_env("direct", env)
    henv.update({"TEMP": str(work), "TMP": str(work)})
    base["preexisting_uninstall"] = uninstall_desktop_host(host, work, henv)
    if not base["preexisting_uninstall"]["ok"]:
        return {**base, "result": "environment_unavailable", "summary": "残留的旧安装卸不掉"}
    inst = install_desktop_host(host, setup, work, henv)
    base["install"] = {k: v for k, v in inst.items() if k != "root"}
    if not inst["ok"]:
        levels["L2"] = "failed"
        base["uninstall"] = uninstall_desktop_host(host, work, henv)
        return {
            **base,
            "result": "failed",
            "summary": _install_failure_summary(host, inst) + _cleanup_note(base),
        }
    ext_dir = (
        run_dir / "ext"
    )  # 扩展目录放在 work 之外：里面有 300 MB 的随包二进制，不参与抹密钥扫描
    connect = None
    try:
        if tavotto_setup is not None:
            connect, early = install_tavotto_for_connect(tavotto_setup, base)
            if early is not None:
                return early
            connect["host_id"] = CONNECT_CELLS[mode]
        out = _desktop_live_body(
            lab,
            run_id,
            run_dir,
            henv,
            model_conf,
            cell,
            host,
            ext,
            vsix,
            inst,
            ext_dir,
            base,
            connect=connect,
        )
        if connect and connect.get("wrapped"):
            # 断开放在判完 L3–L5 之后、卸载之前：先把录制器换回按钮写的原样，再点「断开」
            # 宿主不在 Job 里的后台进程（WorkBuddy 的 daemon 等）先结束：它们还在时第二次起 Tavotto，渲染服务 60 s 没起来
            # （Lab run 20261028T120133Z-b8ed52 的断开那一次）
            if os.name == "nt":
                root = str(inst["root"]).lower()
                connect["host_procs_killed"] = _kill_matching(
                    lambda img: img.lower().startswith(root)
                )
            out = finish_connect_cell(lab, run_id, run_dir, henv, connect, out)
    finally:
        try:
            if connect and connect.get("originals") is not None:
                base["connect_restore"] = restore_real_targets(connect)
            if tavotto_setup is not None:
                # 只核对这次装的那一份（Lab 上另有卸不掉的残留 beta 卸载项，不算这次的）。卸载器从 %TEMP% 重新拉起
                # 自己、慢的时候一轮等不完（Lab run 20261028T113530Z-944fa9 留下了这一份）：再等再试一轮
                mine = connect["install_dir"] if connect else None
                for attempt in range(3):
                    uninstall_all()
                    left = [
                        e for e in _hkcu_installs() if mine and Path(e["InstallLocation"]) == mine
                    ]
                    if not left:
                        break
                    time.sleep(20)
                base["tavotto_uninstall"] = {
                    "ok": not left and not (mine and (mine / "Tavotto.exe").exists()),
                    "left": [str(e.get("DisplayName")) for e in left],
                    "attempts": attempt + 1,
                }
            base["uninstall"] = uninstall_desktop_host(host, work, henv)
            if ext_dir.exists():
                _rmtree_no_follow(ext_dir)
        finally:
            # 卸载自己抛异常也要清 key（Codex #1439）：落盘例外的收尾放在最外层
            if mode in DESKTOP_LIVE_ONDISK_MODES:
                base["ondisk_key"] = wipe_ondisk_key(run_dir, henv, model_conf["api_key"])
            if mode in DESKTOP_LIVE_LOGIN_MODES:
                base["login_state"] = wipe_login_state(run_dir)
    out["uninstall"] = base["uninstall"]
    for k in ("connect_restore", "tavotto_uninstall"):
        if k in base:
            out[k] = base[k]
    if "login_state" in base:
        out["login_state"] = base["login_state"]
        if not base["login_state"]["wiped"]:
            out["result"] = "error"  # 登录态留在 Lab 上 = 违反用户的前提
            out["summary"] = str(out.get("summary", "")) + " (sign-in state NOT fully wiped)"
    if "ondisk_key" in base:
        out["ondisk_key"] = base["ondisk_key"]
        if not base["ondisk_key"]["wiped"]:
            out["result"] = "error"  # 落盘例外的前提是跑完不留：留下了就不算这次跑通
            out["summary"] = str(out.get("summary", "")) + " (on-disk key NOT fully wiped)"
    if not base["uninstall"]["ok"]:
        out["summary"] = str(out.get("summary", "")) + _cleanup_note(base)
        if out.get("result") == "passed":
            out["result"] = "error"  # 常驻机器上留着残余安装会污染后续运行
    return out


def host_cli(root: Path) -> Path | None:
    """VS Code 系宿主自带的命令行入口（装扩展用）：VS Code / TRAE 在 `bin\\`，Cursor 在 `resources\\app\\bin\\`。
    只认安装目录里这两处的 `.cmd`，不在 PATH 里找。"""
    for d in (root / "bin", root / "resources" / "app" / "bin"):
        if d.is_dir():
            cmds = sorted(d.glob("*.cmd"))
            if cmds:
                return cmds[0]
    return None


def _install_extension(env, host, ext, vsix, inst, ext_dir, work, ev, profile, base, model_conf):
    """VS Code 系宿主：用宿主自带的命令行入口把固定版本的扩展装进 run 目录。
    返回 (结论或 None, 扩展随包的 claude.exe)。"""
    levels = base["levels"]
    key = key_placeholder(model_conf)  # noqa: F841 — 与正文同名，日志抹密钥用

    def body():
        code_cmd = host_cli(Path(inst["root"]))
        if code_cmd is None:
            return {
                **base,
                "result": "error",
                "summary": f"{host.name}: no command-line launcher (bin\\*.cmd) under the install dir",
            }
        (profile / "data" / "User").mkdir(parents=True, exist_ok=True)
        (profile / "data" / "User" / "settings.json").write_text(
            json.dumps(vscode_user_settings(), indent=2), encoding="utf-8"
        )
        ext_dir.mkdir(parents=True, exist_ok=True)
        install_args = [
            str(code_cmd),
            "--install-extension",
            str(vsix),
            "--force",
            f"--extensions-dir={ext_dir}",
            f"--user-data-dir={profile / 'data'}",
        ]
        step = _run_logged(install_args, work, env, ev / "ext-install", 600)
        log_text = ""
        for f in ev.glob("ext-install.*.log"):
            log_text += f.read_text(encoding="utf-8", errors="replace")
        found = sorted(ext_dir.glob(f"{ext.id}-{ext.version}*")) if ext_dir.is_dir() else []
        installed = found[0] if found else ext_dir / ext.dir_name
        base["extension"]["install_log_tail"] = log_text.replace(
            key_placeholder(model_conf), "<redacted>"
        )[-1500:]
        base["extension"]["extensions_dir_listing"] = sorted(p.name for p in ext_dir.iterdir())[:20]
        claude_exe = installed / "resources" / "native-binary" / "claude.exe"
        base["extension"]["install_exit_code"] = step.get("exit_code")
        if not installed.is_dir() or not claude_exe.is_file():
            if EXT_NOT_COMPATIBLE_RE.search(log_text):
                levels.update(
                    L2="passed", L3="not_supported", L4="not_supported", L5="not_supported"
                )
                return {
                    **base,
                    "result": "skipped",
                    "summary": f"{host.name} {host.version} refused extension {ext.id} {ext.version} as incompatible "
                    "(host limitation, not a Tavotto failure; see evidence/desktop-live/ext-install.*.log)",
                    "not_supported_reason": "host rejected the extension as incompatible",
                }
            levels["L2"] = "passed"
            return {
                **base,
                "result": "failed",
                "summary": f"extension {ext.id} did not install (exit {step.get('exit_code')})",
            }
        return None

    early = body()
    claude_exe = None
    found = sorted(ext_dir.glob(f"{ext.id}-{ext.version}*")) if ext_dir.is_dir() else []
    installed = found[0] if found else ext_dir / ext.dir_name
    claude_exe = installed / "resources" / "native-binary" / "claude.exe"
    return early, claude_exe


def _desktop_live_body(
    lab, run_id, run_dir, env, model_conf, cell, host, ext, vsix, inst, ext_dir, base, connect=None
) -> dict:
    py = lab.venv_python()
    levels = base["levels"]
    work = run_dir / "work"
    ev = run_dir / "evidence" / "desktop-live"
    # 用账户自带模型的格（WorkBuddy）不经我们的 key：没有就用占位，抹它是空操作（Codex #1448 P2）
    key = key_placeholder(model_conf)
    profile = work / "profile"
    claude_exe = None
    if not cell.native:
        early, claude_exe = _install_extension(
            env, host, ext, vsix, inst, ext_dir, work, ev, profile, base, model_conf
        )
        if early is not None:
            return early
    agent_label = ext.id if ext else f"{host.name} native agent"
    proj, seeded = _seed_live_project(py, run_dir, env, ev)
    if not seeded:
        return {**base, "result": "error", "summary": "seeding the figure script failed"}
    rec_log = ev / "mcp-recorder.jsonl"
    recorder = Path(__file__).resolve().parent / "mcp_recorder.py"
    mcp_cmd = [
        str(py),
        str(recorder),
        str(rec_log),
        "--host-root",
        inst["root"],
        "--",
        str(py),
        str(lab.repo / "codex-plugin" / "mcp" / "server.py"),
    ]
    mcp_env = {"TAVOTTO_MCP_ROOTS": str(proj), "TAVOTTO_NO_TELEMETRY": "1"}
    zdata = work / "zdata"
    login_args: list[str] = []
    if cell.native and host.id == "workbuddy":
        # 「家」常驻在 state\workbuddy-home（用户 2026-10-27：专用账户登录态留在 Lab、只扫一次）：MCP 配置
        # （~/.workbuddy/mcp.json，每次 run 改指本次的录制器）、应用数据、登录态都在这里，不进证据、不随 run 删。
        # 推理用 WorkBuddy 账户自己的模型，不碰我们的 key
        home = workbuddy_home(lab)
        if connect is None:
            workbuddy_isolated_config(home, mcp_cmd, mcp_env)
        gui_env = dict(env, **_home_env(home))
        public_env, secret_env = gui_env, None
        login_args = [
            "--workspace-pick",
            "folder",
            "--login",
            "qr",
            "--login-host",
            WORKBUDDY_LOGIN_HOST,
            "--edge-profile",
            str(work / "edge-login"),
            "--login-timeout",
            str(QR_LOGIN_TIMEOUT_S),
            "--login-method",
            cell.login or "qr",
            "--login-inbox",
            str(work),
        ]
    elif cell.native and host.id == "claude-desktop":
        # Claude Desktop on 3P：gateway → DeepSeek（落盘例外同 ZCode：专用限额 key，跑完 wipe_ondisk_key）；整个用户目录
        # 指到 run 里（~/.claude、应用数据都隔离），配置另写一份到真实 LOCALAPPDATA（跑完删）
        names = tavotto_tool_names(lab.repo / "codex-plugin" / "mcp")
        if not names:
            return {**base, "result": "error", "summary": "could not read tavotto MCP tool names"}
        home = work / "cdhome"
        if not _tcp_open("127.0.0.1", PROXY_PORTS["trojan"]):
            # 内置 Claude Code 只能经 DMIT 取到；代理不在就如实不可用，不退回直连
            return {
                **base,
                "result": "environment_unavailable",
                "summary": f"DMIT proxy not listening; {CLAUDE3P_DOWNLOAD_HOST} is reachable only through it",
            }
        pac_port = serve_pac(CLAUDE3P_PAC)
        base["egress"] = {
            "pac": f"http://127.0.0.1:{pac_port}/proxy.pac",
            "via_dmit": [CLAUDE3P_DOWNLOAD_HOST],
            "everything_else": "DIRECT",
        }
        cfg = claude3p_isolated_config(
            home, env, mcp_cmd, mcp_env, model_conf, names, pac_url=base["egress"]["pac"]
        )
        missing = sorted(set(cfg["policy_expected"]) - set(cfg["policy_written"]))
        base["claude3p_policy_values"] = len(cfg["policy_written"])
        if missing:
            # 策略没写全就不起应用（Codex #1450 P1）：configLibrary 会被忽略，应用以标准模式起来、先连 claude.ai，
            # 违反「不连接claude的官方服务」。已写的值由外层 finally 的 wipe_ondisk_key 删掉
            return {
                **base,
                "result": "environment_unavailable",
                "summary": "Claude Desktop policy values not written "
                f"({len(missing)} missing, e.g. {missing[0]}): run `winlab admin claude-policy-acl` once; app not launched",
            }
        gui_env = dict(env, **_home_env(home))
        public_env, secret_env = gui_env, None
    elif cell.native:
        # ZCode 只从明文 provider_config.json 读 key（用户 2026-10-26 同意的落盘例外，专用限额 key）：
        # 只写本次 run 的 ZCODE_DATA_BASE_DIR，跑完 wipe_ondisk_key 删除并核对无残留
        names = tavotto_tool_names(lab.repo / "codex-plugin" / "mcp")
        if not names:
            return {**base, "result": "error", "summary": "could not read tavotto MCP tool names"}
        zcode_isolated_config(
            zdata, proj, mcp_cmd, mcp_env, model_conf, names, with_mcp=connect is None
        )
        # 日志进证据目录（落证前同样抹 key）：MCP 没连上时看它的诊断
        gui_env = dict(env, ZCODE_DATA_BASE_DIR=str(zdata), ZCODE_LOG_DIR=str(ev / "zcode-logs"))
        public_env, secret_env = gui_env, None
    else:
        cfg = work / "claude-config"
        cfg.mkdir(parents=True, exist_ok=True)
        add = [str(claude_exe), "mcp", "add", "tavotto", "--scope", "user"]
        for k, v in mcp_env.items():
            add += ["-e", f"{k}={v}"]
        _run_logged(
            [*add, "--", *mcp_cmd],
            proj,
            {**env, "CLAUDE_CONFIG_DIR": str(cfg)},
            ev / "mcp-add",
            120,
        )
        claude_isolated_config(cfg, proj)
        # 进程环境：隔离配置目录 + 国内 Anthropic 兼容接口。密钥那一项只走命名管道，不进 request.json
        gui_env = dict(env, CLAUDE_CONFIG_DIR=str(cfg), **_host_model_env(model_conf))
        public_env, secret_env = split_secret_env(gui_env, [key])
    if connect is not None:
        home = workbuddy_home(lab) if connect["host_id"] == "workbuddy" else zdata
        early = connect_via_button(lab, run_id, run_dir, env, connect, home, proj, base)
        if early is not None:
            return early
        # 宿主跑的是按钮写的那条命令（桌面版自带的 tavotto-cli mcp），外面包一层录制器
        written = connect["written"]
        mcp_cmd = [
            str(py),
            str(recorder),
            str(rec_log),
            "--host-root",
            inst["root"],
            "--",
            written["command"],
            *written["args"],
        ]
        wrap_connected_entry(connect, mcp_cmd)
    driver = Path(__file__).resolve().parent / "desktop_driver.py"

    def one_round(n: int, prompt: str) -> dict:
        pf = work / f"prompt-{n}.txt"
        pf.write_text(prompt, encoding="utf-8")
        if host.id == "workbuddy":
            # WorkBuddy 在后台把新版本下进 TEMP（= work），下一次启动就去装它、9 s 退出（Lab run 20261028T115015Z-01d080：
            # 第二轮没起来）。固定版本的验收不让宿主中途自己升级：每轮启动前删掉下好的更新包，报告记下
            for d in sorted(work.glob(WORKBUDDY_UPDATE_GLOB)):
                _rmtree_no_follow(d)
                base.setdefault("host_update_removed", []).append(
                    {"round": n, "dir": d.name, "left": d.exists()}
                )
        argv = driver_argv(
            py,
            driver,
            exe=inst["exe"],
            root=inst["root"],
            profile=profile,
            ext_dir=ext_dir,
            workspace=proj,
            prompt_file=pf,
            rec_log=rec_log,
            out_dir=ev,
            label=f"round{n}",
            open_uri=f"{host.url_scheme}://{ext.id}/open"
            if host.url_scheme and not cell.native
            else "none",
            kind=("uia" if host.id == "claude-desktop" else "native") if cell.native else "vscode",
            extra=login_args,
        )
        step = run_in_gui(
            lab,
            run_id,
            argv,
            work,
            public_env,
            ev / f"driver-{n}",
            DRIVER_MAX_S + 600,
            secret_env=secret_env,
        )
        info: dict = {}
        with contextlib.suppress(OSError, ValueError):
            info = json.loads((ev / f"round{n}.json").read_text(encoding="utf-8"))
        tail = ""
        for f in sorted(ev.glob(f"driver-{n}.*.log")):
            tail += f.read_text(encoding="utf-8", errors="replace")[-1200:]
        progress: list = []
        with contextlib.suppress(OSError):
            for line in (ev / f"round{n}-progress.jsonl").read_text(encoding="utf-8").splitlines():
                with contextlib.suppress(ValueError):
                    progress.append(json.loads(line))
        return {
            "step": step,
            "driver": info,
            "progress": progress,
            "log_tail": tail.replace(key, "<redacted>"),
        }

    lead = f"The project folder is {proj}. " if cell.native else ""
    r1 = one_round(1, lead + LIVE_SESSION_1)
    if r1["step"].get("gui") == "no_interactive_session":
        return {
            **base,
            "result": "environment_unavailable",
            "summary": "no interactive session for tavotto-lab: run `winlab.py admin gui-setup` and reboot",
        }
    if r1["step"].get("gui") != "ran" or not r1["step"].get("session_id"):
        return {
            **base,
            "result": "error",
            "summary": f"gui bridge: {r1['step'].get('gui')} session={r1['step'].get('session_id')}",
            "step": r1["step"],
        }
    base["session_id"] = r1["step"]["session_id"]
    win = r1["driver"].get("window")
    levels["L2"] = "passed" if win else "failed"
    s1 = parse_recorded(rec_log)
    split = _line_count(rec_log)
    sid = opened_session_id(s1)
    # 宿主拉起的 Tavotto 继承的是宿主的环境：WorkBuddy 的 LOCALAPPDATA 指在常驻家目录下（run 20261027T073602Z-c417c0
    # 在 run 的 LOCALAPPDATA 里找不到会话日志）
    data_dir = (
        Path(public_env.get("LOCALAPPDATA") or env.get("LOCALAPPDATA") or Path.home()) / "Tavotto"
    )
    journal_ok = journal_has_edits(data_dir, sid)
    r2: dict = {"step": {"skipped": "no session id from session 1"}, "driver": {}}
    if sid:
        r2 = one_round(
            2, lead + LIVE_SESSION_2.format(sid=sid)
        )  # 全新的 VS Code 进程，只拿 session_id
    unscrubbed = _scrub(ev, key) + _scrub(work, key)
    if unscrubbed:
        base["scrub_unreadable"] = unscrubbed[:20]
        if model_conf.get("api_key"):
            # 用了我们的 key：没核对完就不能说抹干净了（WorkBuddy 那一格不经我们的 key，只记下）
            return {
                **base,
                "result": "error",
                "summary": f"could not check {len(unscrubbed)} file(s) for the key: {unscrubbed[:3]}",
            }
    s2 = parse_recorded(rec_log, split)
    base["driver"] = {"session_1": r1["driver"], "session_2": r2["driver"]}
    base["driver_step"] = {"session_1": r1["step"], "session_2": r2["step"]}
    base["driver_progress"] = {"session_1": r1["progress"], "session_2": r2.get("progress", [])}
    base["driver_log_tail"] = r1["log_tail"] if not r1["driver"] else ""
    if cell.native and host.id == "zcode":
        base["host_mcp_log"] = _grep_tail(ev / "zcode-logs", re.compile(r"mcp", re.I), 30)
    if cell.native and host.id == "claude-desktop":
        # 应用自己的日志（配置被拒的键、MCP 起没起来）；key 不进日志，落证前仍按 key 抹一遍
        logs = [
            work / "cdhome" / "AppData" / sub / app / "logs"
            for sub in ("Local", "Roaming")
            for app in ("Claude-3p", "Claude")
        ]
        for var, sub in (
            ("LOCALAPPDATA", "Claude-3p"),
            ("APPDATA", "Claude"),
            ("LOCALAPPDATA", "Claude"),
        ):
            if os.environ.get(var):
                logs.append(Path(os.environ[var]) / sub / "logs")
        base["host_mcp_log"] = [
            line.replace(key, "<redacted>")
            for d in logs
            for line in _grep_tail(
                d,
                re.compile(
                    r"mcp|configLibrary|inference|gateway|region|3p|policy|managed|deployment"
                    r"|downloads\.claude|claude\.ai|anthropic\.com|bundle|\bvm\b|sandbox|download",
                    re.I,
                ),
                80,
            )
        ]
    if cell.native and host.id == "claude-desktop":
        # 模型实际用过的工具名（不含参数与结果）：会话记录里的 tool_use。面板只说「ran a command」，要知道是哪个工具
        base["host_tool_uses"] = claude3p_tool_uses(work / "cdhome")
        base["host_shell_commands"] = [
            c.replace(key, "<redacted>") for c in claude3p_shell_commands(work / "cdhome")
        ]
    if r1["driver"].get("region_blocked"):
        levels.update(
            L3="environment_unavailable", L4="environment_unavailable", L5="environment_unavailable"
        )
        return {
            **base,
            "result": "environment_unavailable",
            "summary": f"{host.name}: the app itself reports it is unavailable in this region (L3–L5 BLOCKED; not bypassed)",
            "blocked_reason": "host unavailable in region",
        }
    if r1["driver"].get("login_required"):
        levels.update(
            L3="environment_unavailable", L4="environment_unavailable", L5="environment_unavailable"
        )
        return {
            **base,
            "result": "environment_unavailable",
            "summary": f"{host.name}: QR sign-in was not completed within {QR_LOGIN_TIMEOUT_S} s (L3–L5 blocked)",
            "blocked_reason": "host account sign-in not completed",
        }
    # 面板文字尾部进报告（证据文件不回传 Mac）：判不出 L5 时能看到模型最后在说什么；已在 _scrub 之后
    base["panel_tail"] = {
        f"session_{n}": _tail_text(ev / f"round{n}-panel.txt", PANEL_TAIL_CHARS).replace(
            key, "<redacted>"
        )
        for n in (1, 2)
    }
    last = (r1["progress"] or [{}])[-1].get("step")
    base["driver_last_step"] = last
    if not win:
        return {
            **base,
            "result": "failed",
            "summary": f"{host.name}: driver stopped after step {last!r} without a main window (error: {r1['driver'].get('error')})",
        }
    # 只看扩展自己的 webview：宿主自己的登录提示（如 Cursor 的 AI 功能要登录）不是扩展要登录
    panel = _tail_text(ev / "round1-webview.txt", 20000)
    if not s1["calls"] and LOGIN_MARKERS.search(panel):
        levels.update(L4="environment_unavailable", L5="environment_unavailable")
        levels["L3"] = "passed" if "tavotto_open_figure" in s1["listed_tools"] else "not_run"
        return {
            **base,
            "result": "environment_unavailable",
            "summary": f"{agent_label} requires signing in to its own account before any tool call (L3–L5 blocked)",
            "blocked_reason": "extension login required",
        }
    if not r1["driver"].get("submitted"):
        levels.update(L3="not_run", L4="not_run", L5="not_run")
        return {
            **base,
            "result": "error",
            "summary": f"driver could not operate the {agent_label} panel: {r1['driver'].get('error')}",
        }
    prov1 = host_provenance(rec_log, 0, split)
    prov2 = host_provenance(rec_log, split)
    pdfs = sorted((proj / "out").glob("*.pdf"))
    judged = judge_desktop_live(s1, s2, pdfs[0] if pdfs else None, journal_ok, sid, prov1, prov2)
    judged["L2"] = "passed"
    judged["session_id_from_session_1"] = bool(sid)
    if r1["step"].get("timed_out") or r2["step"].get("timed_out"):
        judged["L5"] = "error"
    levels.update(judged)
    return {
        **base,
        "result": av.aggregate([levels["L2"], levels["L3"], levels["L4"], levels["L5"]]),
        "summary": f"{host.id} {host.display_version} + {agent_label}{' ' + ext.version if ext else ''} via {base['model']['provider'] or '?'}: "
        f"L3={levels['L3']} L4={levels['L4']} L5={levels['L5']}",
        "server_side_calls": {
            "session_1": [
                {"tool": c["name"].split("__")[-1], "ok": not c["is_error"]} for c in s1["calls"]
            ],
            "session_2": [
                {"tool": c["name"].split("__")[-1], "ok": not c["is_error"]} for c in s2["calls"]
            ],
        },
    }


# ----------------------------------------------------------------------------- 环境矩阵
#: better-sqlite3 等原生模块的预编译件默认从 GitHub release 取（这台机器取不到）→ npmmirror 的二进制镜像
SQLITE_BINARY_MIRROR = "https://registry.npmmirror.com/-/binary/better-sqlite3"
UV_PYTHON_MIRROR = "https://registry.npmmirror.com/-/binary/python-build-standalone"
CONDA_FORGE_MIRROR = "https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"
MINIFORGE_URL = (
    "https://mirrors.tuna.tsinghua.edu.cn/github-release/conda-forge/miniforge/LatestRelease"
)
UV_PYTHONS = ("3.10", "3.12", "3.14")
MATRIX_FIGURES_DIR = "张三 的论文"


def _py_in(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe"


def prepare_envs(lab: Lab, env: dict, log: Path) -> tuple[dict[str, Path], dict[str, str]]:
    """各解释器环境（幂等、缓存在 cache\\envs\\）：每个都是一个装了 matplotlib 的环境。返回 (可用, 失败原因)。"""
    envs = lab.cache / "envs"
    envs.mkdir(parents=True, exist_ok=True)
    ok: dict[str, Path] = {}
    bad: dict[str, str] = {}
    py = str(lab.venv_python())

    def pip_mpl(target: Path, name: str) -> bool:
        if (target.parent.parent / ".winlab-mpl").exists():
            return True
        r = _run_logged(
            [
                str(target),
                "-m",
                "pip",
                "install",
                "-q",
                "--disable-pip-version-check",
                "--only-binary=matplotlib",
                "matplotlib",
            ],
            lab.root,
            env,
            log / f"pip-{name}",
            1200,
        )
        if r.get("exit_code") == 0:
            (target.parent.parent / ".winlab-mpl").write_text("ok")
            return True
        return False

    def venv_from(base: str, venv: Path, name: str) -> None:
        if not _py_in(venv).exists():
            r = _run_logged(
                [base, "-m", "venv", str(venv)], lab.root, env, log / f"venv-{name}", 300
            )
            if r.get("exit_code") != 0:
                bad[name] = "venv creation failed"
                return
        if pip_mpl(_py_in(venv), name):
            ok[name] = _py_in(venv)
        else:
            bad[name] = "pip install matplotlib failed"

    venv_from(BASE_PYTHON, envs / "cpython-3.13", "cpython-3.13")
    venv_from(BASE_PYTHON, envs / "张三 的环境" / "venv", "cpython-3.13-cjk-path")

    # uv（PyPI 镜像装进 Lab venv）→ python-build-standalone（npmmirror），不写注册表、不进 PATH
    uv = lab.venv_python().parent / "uv.exe"
    if not uv.exists():
        _run_logged(
            [py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "uv"],
            lab.root,
            env,
            log / "pip-uv",
            600,
        )
    uenv = dict(
        env,
        UV_PYTHON_INSTALL_MIRROR=UV_PYTHON_MIRROR,
        UV_PYTHON_INSTALL_DIR=str(lab.cache / "uv-python"),
        UV_INDEX_URL=PIP_INDEX,
        UV_NO_CONFIG="1",
    )
    for ver in UV_PYTHONS:
        name = f"uv-{ver}"
        venv = envs / name
        if not _py_in(venv).exists():
            r = _run_logged(
                [str(uv), "venv", "--python", ver, "--seed", str(venv)],
                lab.root,
                uenv,
                log / f"uv-{ver}",
                900,
            )
            if r.get("exit_code") != 0:
                bad[name] = "uv venv failed"
                continue
        if pip_mpl(_py_in(venv), name):
            ok[name] = _py_in(venv)
        else:
            bad[name] = "pip install matplotlib failed"

    # Miniforge：TUNA 镜像，核同目录的 .sha256；JustMe 装进 cache，不注册、不进 PATH
    mf = envs / "miniforge"
    conda = mf / "Scripts" / "conda.exe"
    if not conda.exists():
        try:
            with _opener("direct").open(MINIFORGE_URL + "/", timeout=60) as r:
                listing = r.read().decode("utf-8", "replace")
            exe = re.search(r"Miniforge3-[0-9.]+-\d+-Windows-x86_64\.exe(?=[\"'])", listing).group(
                0
            )
            inst = lab.cache / "installers" / exe
            inst.parent.mkdir(parents=True, exist_ok=True)
            if not inst.exists():
                with _opener("direct").open(f"{MINIFORGE_URL}/{exe}", timeout=900) as r:
                    inst.write_bytes(r.read())
            with _opener("direct").open(f"{MINIFORGE_URL}/{exe}.sha256", timeout=60) as r:
                want = r.read().decode("ascii", "replace").split()[0].lower()
            if hashlib.sha256(inst.read_bytes()).hexdigest() != want:
                inst.unlink()
                bad["conda"] = "miniforge sha256 mismatch"
            else:
                _run_logged(
                    [
                        str(inst),
                        "/InstallationType=JustMe",
                        "/RegisterPython=0",
                        "/AddToPath=0",
                        "/S",
                        f"/D={mf}",
                    ],
                    lab.root,
                    env,
                    log / "miniforge",
                    1800,
                )
        except (urllib.error.URLError, OSError, AttributeError) as exc:
            bad["conda"] = f"miniforge download failed: {type(exc).__name__}"
    if conda.exists() and "conda" not in bad:
        cenv = envs / "conda-mpl"
        if not (cenv / "python.exe").exists():
            r = _run_logged(
                [
                    str(conda),
                    "create",
                    "-y",
                    "-q",
                    "-p",
                    str(cenv),
                    "--override-channels",
                    "-c",
                    CONDA_FORGE_MIRROR,
                    "python=3.12",
                    "matplotlib",
                    # conda 26.9：新环境里给 noarch 包（pip / wheel）生成入口要目标环境自带 conda-launchers，
                    # 否则整个事务失败（10-24 实测：FileNotFoundError cli-64.exe）
                    "conda-launchers",
                ],
                lab.root,
                env,
                log / "conda-create",
                1800,
            )
            if r.get("exit_code") != 0:
                bad["conda-prefix"] = "conda create -p failed"
        if (cenv / "python.exe").exists():
            ok["conda-prefix"] = cenv / "python.exe"
        # 第二种布局：`-n` 建在 Miniforge 自己的 envs\\ 下（用户最常见的用法）——两种布局走的是不同的识别 / 激活路径
        named = mf / "envs" / "mpl"
        if not (named / "python.exe").exists():
            r = _run_logged(
                [
                    str(conda),
                    "create",
                    "-y",
                    "-q",
                    "-n",
                    "mpl",
                    "--override-channels",
                    "-c",
                    CONDA_FORGE_MIRROR,
                    "python=3.12",
                    "matplotlib",
                    "conda-launchers",
                ],
                lab.root,
                env,
                log / "conda-create-named",
                1800,
            )
            if r.get("exit_code") != 0:
                bad["conda-named"] = "conda create -n failed"
        if (named / "python.exe").exists():
            ok["conda-named"] = named / "python.exe"
    elif "conda" not in bad:
        bad["conda"] = "miniforge install failed"
    return ok, bad


def _find_sidecar(shell: Path) -> Path | None:
    for p in shell.parent.rglob("Tavotto.exe"):
        if p != shell and p.parent.name.lower() == "tavotto" and (p.parent / "_internal").is_dir():
            return p
    return None


def matrix_leg_argv(
    py: Path, side: Path, name: str, expect: str, figs: str, extra: list[str]
) -> list[str]:
    """一条矩阵腿的 smoke argv。需要 Conda 激活的解释器 workerd 按设计不接，走 Python 渲染池
    （用户 10-25 裁决，与 nightly 同）：`conda-fallback` = 产物带 workerd、这次渲染只走了 Python 池
    （smoke_app 的这个取值随 #1410 进 main）；其余腿必须真走 workerd。"""
    return [
        str(py),
        "scripts/smoke_app.py",
        "--exe",
        str(side),
        "--figures",
        figs,
        "--expect-source",
        expect,
        "--expect-control-plane",
        "conda-fallback" if name.startswith("conda") else "workerd",
        *extra,
    ]


@_reports_unclean_uninstall
def run_env_matrix_task(
    lab: Lab, run_dir: Path, env: dict, package: str, *, cleanup: list[bool]
) -> dict:
    setup, err = package_path(lab, package)
    if err:
        return {"result": "environment_unavailable", "summary": err}
    if not lab.venv_python().exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    log = run_dir / "evidence" / "envs"
    ready, broken = prepare_envs(lab, env, log)
    uninstall_all()
    inst = install_package(setup)
    legs = []
    try:
        side = _find_sidecar(Path(inst["shell"])) if inst.get("ok") else None
        if side is None:
            return {
                "result": "error",
                "summary": "install produced no sidecar",
                "install": inst,
                "env_problems": broken,
            }
        figures = run_dir / "work" / MATRIX_FIGURES_DIR / "figures"
        shutil.copytree(lab.repo / "examples" / "figures", figures)
        plan = [
            (
                "bundled",
                None,
                "bundled",
                "examples\\runtime_check",
                ["--expect-packages", "numpy,pandas,scipy,seaborn,PIL,matplotlib"],
            )
        ]
        plan += [
            (name, str(pyexe), "env_override", str(figures), [])
            for name, pyexe in sorted(ready.items())
        ]
        for name, worker, expect, figs, extra in plan:
            lenv = dict(env)
            lenv["PYTHONUTF8"] = "0"  # 与 nightly 冒烟同：中文区域的默认值
            lenv.pop("TAVOTTO_WORKER_PYTHON", None)
            if worker:
                lenv["TAVOTTO_WORKER_PYTHON"] = worker
            argv = matrix_leg_argv(lab.venv_python(), side, name, expect, figs, extra)
            step = _run_logged(argv, lab.repo, lenv, run_dir / "evidence" / f"leg-{name}", 900)
            legs.append(
                {
                    "leg": name,
                    "expect_source": expect,
                    "result": "passed"
                    if step.get("exit_code") == 0
                    else ("error" if step.get("timed_out") else "failed"),
                    "exit_code": step.get("exit_code"),
                    "duration_s": step.get("duration_s"),
                }
            )
    finally:
        cleanup.append(uninstall_all())
    for name, why in sorted(broken.items()):
        legs.append({"leg": name, "result": "environment_unavailable", "reason": why})
    overall = av.aggregate([leg["result"] for leg in legs])
    return {
        "result": overall,
        "summary": ", ".join(f"{leg['leg']}={leg['result']}" for leg in legs),
        "legs": legs,
        "package": {"name": package, "version": inst.get("version")},
    }


# ----------------------------------------------------------------------------- 内置 AI 真跑
def hosted_smoke_state(lab: Lab) -> Path:
    """设备种子的持久目录：`state\\hosted-smoke\\`。不放 `secrets\\`——那里只有 SYSTEM / Administrators 能读（代理凭据），tavotto-lab 读不到。
    `clean` 只删 `runs\\`，不碰这里；种子只是一把「设备」身份，权益在服务端的授权上（用完由维护者撤掉授权）。"""
    return lab.state / "hosted-smoke"


def run_hosted_smoke_task(lab: Lab, run_dir: Path, env: dict, mode: str) -> dict:
    if mode not in HOSTED_SMOKE_MODES:
        return {"result": "error", "summary": f"bad mode {mode!r}"}
    if not lab.venv_python().exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    out = run_dir / "evidence" / "hosted-smoke.json"
    argv = [
        str(lab.venv_python()),
        str(lab.repo / "scripts" / "winlab" / "hosted_smoke.py"),
        "--mode",
        mode,
        "--state",
        str(hosted_smoke_state(lab)),
        "--work",
        str(run_dir / "work"),
        "--out",
        str(out),
    ]
    step = _run_logged(argv, lab.repo, env, run_dir / "evidence" / "hosted-smoke", 540)
    try:
        got = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "result": "error",
            "summary": "hosted_smoke.py wrote no result"
            + (" (timed out)" if step.get("timed_out") else ""),
            "step": step,
        }
    checks = got.get("checks") or []
    return {
        "result": got.get("result", "error"),
        "summary": ", ".join(f"{c.get('check')}={c.get('result')}" for c in checks)
        or got.get("summary", ""),
        "hosted_smoke": got,
        "step": step,
    }


# ----------------------------------------------------------------------------- 高级版组件冒烟
#: pro-smoke 在 cache\\packages\\ 里另要的两个文件（Mac 端与组件包一起经管理员送进来）：测试授权与测试发布公钥
PRO_SMOKE_COMPANIONS = ("pro-test-license.json", "pro-test-release.pub")


def run_pro_smoke_task(lab: Lab, run_dir: Path, env: dict, package: str) -> dict:
    zip_path, err = package_path(lab, package)
    if err:
        return {"result": "environment_unavailable", "summary": err}
    missing = [
        n
        for n in (f"{package}.release.json", *PRO_SMOKE_COMPANIONS)
        if not (zip_path.parent / n).is_file()
    ]
    if missing:
        return {"result": "environment_unavailable", "summary": f"not staged: {', '.join(missing)}"}
    if not lab.venv_python().exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    out = run_dir / "evidence" / "pro-smoke.json"
    argv = [
        str(lab.venv_python()),
        str(lab.repo / "scripts" / "winlab" / "pro_smoke.py"),
        "--package",
        str(zip_path),
        "--work",
        str(run_dir / "work"),
        "--out",
        str(out),
    ]
    step = _run_logged(argv, lab.repo, env, run_dir / "evidence" / "pro-smoke", 1500)
    try:
        got = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "result": "error",
            "summary": "pro_smoke.py wrote no result"
            + (" (timed out)" if step.get("timed_out") else ""),
            "step": step,
        }
    checks = got.get("checks") or []
    return {
        "result": got.get("result", "error"),
        "summary": ", ".join(f"{c.get('check')}={c.get('result')}" for c in checks)
        or got.get("summary", ""),
        "pro_smoke": got,
        "step": step,
    }


# ----------------------------------------------------------------------------- 高级版真实授权验收
#: 授权目录里只许拷这两个文件（令牌绑设备种子）；别的（plate.json 等）一律不拷
PRO_LICENSE_FILES = ("device.key", "token.json")


def pro_license_candidates(lab: Lab, environ: dict | None = None) -> list[tuple[str, Path]]:
    """Lab 上可能放着已激活授权的目录：写死的闭集，没有自由路径。标签进报告，路径不进。"""
    environ = os.environ if environ is None else environ
    out = [("hosted-smoke-state", hosted_smoke_state(lab) / "license")]
    for label, var in (("local-appdata", "LOCALAPPDATA"), ("roaming-appdata", "APPDATA")):
        base = environ.get(var)
        if base:
            out.append((label, Path(base) / "Tavotto" / "license"))
    return out


def stage_pro_license(lab: Lab, dest: Path, mode: str, environ: dict | None = None) -> dict:
    """在装包**之前**把授权副本拷进 `dest`（安装 / 卸载可能动应用数据目录）。只看文件在不在与字节数，不读内容。
    copy 要成对（device.key 恰 32 字节 + 非空 token.json）；seed-refresh 只要种子。回 `{"ok", "source", "candidates"}`。"""
    facts = []
    chosen: tuple[str, Path] | None = None
    for label, d in pro_license_candidates(lab, environ):
        key, tok = d / "device.key", d / "token.json"
        fact = {
            "source": label,
            "device_key": key.is_file() and key.stat().st_size == 32,
            "token": tok.is_file() and tok.stat().st_size > 0,
        }
        facts.append(fact)
        want = fact["device_key"] and (fact["token"] or mode == "seed-refresh")
        if want and chosen is None:
            chosen = (label, d)
    if chosen is None:
        return {"ok": False, "source": None, "candidates": facts}
    label, d = chosen
    dest.mkdir(parents=True, exist_ok=True)
    for name in PRO_LICENSE_FILES:
        if name == "token.json" and mode == "seed-refresh":
            continue
        if (d / name).is_file():
            shutil.copyfile(d / name, dest / name)
    return {"ok": True, "source": label, "candidates": facts}


@_reports_unclean_uninstall
def run_pro_license_task(
    lab: Lab, run_dir: Path, env: dict, package: str, mode: str, *, cleanup: list[bool]
) -> dict:
    if mode not in PRO_LICENSE_MODES:
        return {"result": "error", "summary": f"bad mode {mode!r}"}
    setup, err = package_path(lab, package)
    if err:
        return {"result": "environment_unavailable", "summary": err}
    if not lab.venv_python().exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    staged = run_dir / "work" / "license-src"
    got_lic = stage_pro_license(lab, staged, mode)
    if not got_lic["ok"]:
        shutil.rmtree(staged, ignore_errors=True)
        return {
            "result": "environment_unavailable",
            "summary": f"no usable license directory for mode {mode} (see license_candidates)",
            "license_candidates": got_lic["candidates"],
        }
    out = run_dir / "evidence" / "pro-license-smoke.json"
    inst: dict = {}
    step: dict = {}
    try:
        uninstall_all()
        inst = install_package(setup)
        side = _find_sidecar(Path(inst["shell"])) if inst.get("ok") else None
        if side is None:
            return {
                "result": "error",
                "summary": "install produced no sidecar",
                "install": inst,
                "license_source": got_lic["source"],
            }
        argv = [
            str(lab.venv_python()),
            str(lab.repo / "scripts" / "winlab" / "pro_license_smoke.py"),
            "--sidecar",
            str(side),
            "--license-src",
            str(staged),
            "--mode",
            mode,
            "--repo",
            str(lab.repo),
            "--work",
            str(run_dir / "work" / "pro-license"),
            "--out",
            str(out),
        ]
        step = _run_logged(argv, lab.repo, env, run_dir / "evidence" / "pro-license-smoke", 2400)
    finally:
        # 授权副本一律删：驱动里的数据目录自己也删一遍，这里再核对一次
        shutil.rmtree(staged, ignore_errors=True)
        shutil.rmtree(run_dir / "work" / "pro-license", ignore_errors=True)
        cleanup.append(uninstall_all())
    residual = staged.exists() or (run_dir / "work" / "pro-license").exists()
    try:
        got = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "result": "error",
            "summary": "pro_license_smoke.py wrote no result"
            + (" (timed out)" if step.get("timed_out") else ""),
            "step": step,
            "license_source": got_lic["source"],
        }
    checks = got.get("checks") or []
    clean_ok = not residual
    checks.append({"check": "agent_cleaned", "result": "passed" if clean_ok else "failed"})
    result = got.get("result", "error")
    if not clean_ok:
        result = "failed"
    return {
        "result": result,
        "summary": ", ".join(f"{c.get('check')}={c.get('result')}" for c in checks),
        "pro_license_smoke": {**got, "checks": checks},
        "license_source": got_lic["source"],
        "package": {"name": package, "version": inst.get("version")},
        "step": step,
    }


# ----------------------------------------------------------------------------- 脚本语料
def corpus_venv(lab: Lab) -> Path:
    return lab.cache / "venvs" / "py313-corpus" / "Scripts" / "python.exe"


def run_corpus_task(lab: Lab, run_dir: Path, env: dict, mode: str) -> dict:
    py = corpus_venv(lab)
    log = run_dir / "evidence" / "setup"
    stamp = py.parents[1] / "winlab-corpus.sha256"
    pins = subprocess.run(
        [BASE_PYTHON, "scripts/ci/runtime_pins.py", "--include-corpus"],
        cwd=lab.repo,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if pins.returncode != 0:
        return {"result": "error", "summary": "runtime_pins.py failed"}
    digest = hashlib.sha256(
        (pins.stdout + (lab.repo / "pyproject.toml").read_text(encoding="utf-8")).encode()
    ).hexdigest()
    if not py.exists():
        _run_logged(
            [BASE_PYTHON, "-m", "venv", str(py.parents[1])], lab.root, env, log / "venv", 300
        )
    if not stamp.exists() or stamp.read_text().strip() != digest:
        # 与 CI compat-smoke 同：项目 [dev,ci] + 锁定的语料依赖
        for i, args in enumerate((["-e", ".[dev,ci]"], pins.stdout.split())):
            r = _run_logged(
                [str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", *args],
                lab.repo,
                env,
                log / f"pip-{i}",
                2400,
            )
            if r.get("exit_code") != 0:
                return {"result": "error", "summary": "installing the corpus environment failed"}
        stamp.write_text(digest)
    else:
        _run_logged(
            [
                str(py),
                "-m",
                "pip",
                "install",
                "-q",
                "--disable-pip-version-check",
                "--no-deps",
                "-e",
                ".",
            ],
            lab.repo,
            env,
            log / "pip-nodeps",
            900,
        )
    out = run_dir / "evidence" / "compat"
    scope = ["--smoke", "--gate", "pr"] if mode == "smoke" else ["--all"]
    argv = [str(py), "scripts/ci/compat_matrix.py", *scope, "--no-fidelity", "--out", str(out)]
    step = _run_logged(
        argv,
        lab.repo,
        dict(env, PYTHONPATH=str(lab.repo / "src")),
        run_dir / "evidence" / "compat_matrix",
        5000,
    )
    reports = sorted(out.rglob("compat-report.json")) if out.exists() else []
    summary = {}
    if reports:
        with contextlib.suppress(OSError, ValueError):
            rep = json.loads(reports[-1].read_text(encoding="utf-8"))
            summary = {k: rep.get(k) for k in ("summary", "counts", "totals", "gate") if k in rep}
    if step.get("timed_out"):
        result = "error"
    elif step.get("exit_code") == 0:
        result = "passed"
    elif reports:
        result = "failed"
    else:
        result = "error"
    return {
        "result": result,
        "summary": f"compat_matrix --{mode} exit={step.get('exit_code')}",
        "mode": mode,
        "report": summary,
        "step": step,
    }


def find_edge(env: dict) -> Path | None:
    """系统装的 Edge 浏览器（Server 2025 自带）；只看两个 Program Files 下的固定位置。"""
    for var in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        base = next((v for k, v in env.items() if k.upper() == var), None)
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.is_file():
                return p
    return None


def run_page_shot_task(lab: Lab, run_dir: Path, env: dict, mode: str) -> dict:
    """无头 Edge 打开登记页、截一张 PNG 进 evidence\\page.png。页面只能是 SHOT_PAGES 里、仓库内的文件。"""
    rel = SHOT_PAGES.get(mode)
    if rel is None:
        return {"result": "error", "summary": f"unknown page {mode!r}"}
    page = (lab.repo / rel).resolve()
    if not page.is_file() or lab.repo.resolve() not in page.parents:
        return {"result": "error", "summary": f"{rel} not in the prepared checkout"}
    edge = find_edge(env)
    if edge is None:
        return {"result": "environment_unavailable", "summary": "msedge.exe not found"}
    ev = run_dir / "evidence"
    shot = ev / "page.png"
    argv = [
        str(edge),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-extensions",
        "--hide-scrollbars",
        f"--user-data-dir={run_dir / 'work' / 'edge'}",
        "--window-size=1200,1600",
        f"--screenshot={shot}",
        page.as_uri(),
    ]
    step = _run_logged(argv, run_dir, env, ev / "edge", 240)
    ok = shot.is_file() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    if step.get("spawn_error"):
        return {"result": "environment_unavailable", "summary": step["spawn_error"], "step": step}
    return {
        "result": "passed" if ok else "error",
        "summary": f"{mode}: {'page.png' if ok else 'no screenshot'} (edge exit={step.get('exit_code')})",
        "mode": mode,
        "shot": "page.png" if ok else None,
        "sha256": hashlib.sha256(shot.read_bytes()).hexdigest() if ok else None,
        "step": step,
    }


def _app_shot_png_ok(path: Path) -> bool:
    try:
        return path.is_file() and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def app_shot_result(scenarios: list[dict], out: Path) -> tuple[str, str]:
    """驱动报告 → (result, summary)。只有每个场景都 captured 且每张图是存在的 PNG 才是 passed；
    有失败就是 failed；没有失败但有 unavailable（该提交没有这个功能）是 skipped；报告空 / 没有场景 = error。"""
    if not scenarios:
        return "error", "driver reported no scenarios"
    parts: list[str] = []
    bad = False
    unavailable = False
    for sc in scenarios:
        sid = str(sc.get("id"))
        status = sc.get("status")
        shots = [str(x.get("name")) for x in sc.get("shots") or [] if isinstance(x, dict)]
        if status == "captured" and shots and all(_app_shot_png_ok(out / n) for n in shots):
            parts.append(f"{sid}: captured ({len(shots)} shots)")
        elif status == "unavailable":
            unavailable = True
            parts.append(f"{sid}: unavailable ({sc.get('reason')})")
        else:
            bad = True
            parts.append(f"{sid}: failed ({sc.get('reason') or 'no shot'})")
    result = "failed" if bad else "skipped" if unavailable else "passed"
    return result, "; ".join(parts)


def run_app_shot_task(
    lab: Lab, run_dir: Path, env: dict, mode: str, package: str | None = None
) -> dict:
    """起真实引擎 + 前端（浏览器模式）、走登记的场景并截图。场景驱动是被验提交里的 `APP_SHOT_DRIVER`（随 prepare 走）；
    这里只做三件事：备好前端（`web/dist` 缺就在检出里 pnpm 装依赖 + vite 构建，直连国内镜像）、用 Lab 的 venv 解释器与 Edge 起驱动、
    把驱动报告按 `app_shot_result` 压成结论。不收任何路径 / 地址 / 脚本参数，场景只能是 `APP_SHOT_MODES` 里的名字。"""
    if mode not in APP_SHOT_MODES:
        return {"result": "error", "summary": f"unknown scenario {mode!r}"}
    zip_path = None
    if package:
        zip_path, err = package_path(lab, package)
        if err:
            return {"result": "environment_unavailable", "summary": err}
        missing = [
            n
            for n in (f"{package}.release.json", *PRO_SMOKE_COMPANIONS)
            if not (zip_path.parent / n).is_file()
        ]
        if missing:
            return {
                "result": "environment_unavailable",
                "summary": f"not staged: {', '.join(missing)}",
            }
    driver = lab.repo / APP_SHOT_DRIVER
    if not driver.is_file():
        return {
            "result": "not_run",
            "summary": f"{APP_SHOT_DRIVER} not in the prepared checkout: `prepare` a ref that has it",
        }
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    edge = find_edge(env)
    if edge is None:
        return {"result": "environment_unavailable", "summary": "msedge.exe not found"}
    ev = run_dir / "evidence"
    steps: dict = {}
    web = lab.repo / "web"
    if not (web / "package.json").is_file():
        return {"result": "not_run", "summary": "web/package.json not in the prepared checkout"}
    if not (web / "dist" / "index.html").is_file():
        pnpm = Path(NODE_DIR) / "pnpm.cmd"
        benv = dict(env, CI="true")
        steps["pnpm_install"] = _run_logged(
            [
                str(pnpm),
                "install",
                "--frozen-lockfile",
                "--store-dir",
                str(lab.cache / "pnpm-store"),
            ],
            web,
            benv,
            ev / "pnpm-install",
            APP_SHOT_BUILD_TIMEOUT_S,
        )
        if steps["pnpm_install"].get("exit_code") != 0:
            return {
                "result": "environment_unavailable",
                "summary": f"pnpm install failed (exit={steps['pnpm_install'].get('exit_code')})",
                "steps": steps,
            }
        steps["vite_build"] = _run_logged(
            [str(pnpm), "exec", "vite", "build"], web, benv, ev / "vite-build", 600
        )
        if steps["vite_build"].get("exit_code") != 0 or not (web / "dist" / "index.html").is_file():
            return {
                "result": "failed",
                "summary": f"frontend build failed (exit={steps['vite_build'].get('exit_code')})",
                "steps": steps,
            }
    out = ev / "app-shot"
    work = run_dir / "work" / "app-shot"
    out.mkdir(parents=True, exist_ok=True)
    argv = [
        str(py),
        str(driver),
        "--scenario",
        mode,
        "--repo",
        str(lab.repo),
        "--browser",
        str(edge),
        "--out",
        str(out),
        "--work",
        str(work),
        *(["--pro-package", str(zip_path)] if zip_path else []),
    ]
    denv = dict(env, TAVOTTO_WINLAB_TOOLS=str(Path(__file__).resolve().parent))
    steps["driver"] = _run_logged(
        argv, lab.repo, denv, ev / "app-shot-driver", APP_SHOT_DRIVER_TIMEOUT_S
    )
    # 工作目录里是一次性的配置 / 数据 / 浏览器配置（只有合成夹具），用完即删；删不掉不影响结论
    if work.exists():
        with contextlib.suppress(OSError):
            _rmtree_no_follow(work)
    report: dict = {}
    try:
        lines = (
            Path(f"{ev / 'app-shot-driver'}.stdout.log")
            .read_text(encoding="utf-8")
            .strip()
            .splitlines()
        )
        report = json.loads(lines[-1])
    except (OSError, ValueError, IndexError):
        pass
    if steps["driver"].get("spawn_error"):
        return {
            "result": "environment_unavailable",
            "summary": steps["driver"]["spawn_error"],
            "steps": steps,
        }
    scenarios = [s for s in report.get("scenarios") or [] if isinstance(s, dict)]
    if steps["driver"].get("timed_out") or steps["driver"].get("exit_code") != 0:
        return {
            "result": "error",
            "summary": f"driver did not finish (exit={steps['driver'].get('exit_code')}, timed_out={steps['driver'].get('timed_out')})",
            "scenarios": scenarios,
            "steps": steps,
        }
    result, summary = app_shot_result(scenarios, out)
    return {
        "result": result,
        "summary": summary,
        "mode": mode,
        "shots": [
            x["name"]
            for sc in scenarios
            for x in sc.get("shots") or []
            if isinstance(x, dict) and "name" in x
        ],
        "scenarios": [
            {
                **{k: sc.get(k) for k in ("id", "status", "reason", "notes", "shots")},
                **{k: sc[k] for k in ("timings", "candidates", "page_errors") if k in sc},
            }
            for sc in scenarios
        ],
        "steps": steps,
    }


# ----------------------------------------------------------------------------- e2e-exe
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def e2e_strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def e2e_collect(report: dict) -> dict:
    """Playwright JSON 报告 → 计数与失败清单。一条用例的结论取 Playwright 自己的 `status`
    （expected / unexpected / flaky / skipped）；失败只留首个错误信息（去 ANSI、限长），附件只记相对路径。"""
    counts = {"expected": 0, "unexpected": 0, "flaky": 0, "skipped": 0}
    failures: list[dict] = []

    def walk(suite: dict, file: str | None) -> None:
        file = suite.get("file") or file
        for spec in suite.get("specs") or []:
            for t in spec.get("tests") or []:
                status = t.get("status")
                if status not in counts:
                    status = "unexpected"
                counts[status] += 1
                if status not in ("unexpected", "flaky"):
                    continue
                results = [r for r in t.get("results") or [] if isinstance(r, dict)]
                bad = next(
                    (r for r in results if r.get("status") not in ("passed", "skipped")), None
                )
                bad = bad or (results[-1] if results else {})
                err = (bad.get("error") or {}).get("message") or (
                    (bad.get("errors") or [{}])[0].get("message") if bad.get("errors") else ""
                )
                failures.append(
                    {
                        "status": status,
                        "project": t.get("projectName"),
                        "file": spec.get("file") or file,
                        "title": spec.get("title"),
                        "error": e2e_strip_ansi(err or "")[:800],
                        "duration_ms": bad.get("duration"),
                        "attachments": [
                            a.get("path")
                            for a in bad.get("attachments") or []
                            if isinstance(a, dict) and a.get("path")
                        ],
                    }
                )
        for child in suite.get("suites") or []:
            walk(child, file)

    for top in report.get("suites") or []:
        walk(top, None)
    return {"counts": counts, "failures": failures}


def e2e_result(counts: dict, rc: int | None, timed_out: bool, has_report: bool) -> tuple[str, str]:
    """结论闭集：有失败 / 抖动 = failed；全部通过且无 skip = passed；有 skip 无失败 = skipped；
    没有报告、一条没跑或超时 = error（不聚合成 passed）。"""
    total = sum(counts.values())
    if timed_out:
        return "error", f"timed out after running {total} test results"
    if not has_report:
        return "error", f"no Playwright report (exit={rc})"
    if total == 0:
        return "error", "Playwright ran 0 tests (filter matched nothing?)"
    line = (
        f"{counts['expected']} passed, {counts['unexpected']} failed, "
        f"{counts['flaky']} flaky, {counts['skipped']} skipped"
    )
    if counts["unexpected"] or counts["flaky"]:
        return "failed", line
    if counts["skipped"]:
        return "skipped", line
    if rc not in (0, None):
        return "error", f"{line}, but Playwright exited {rc}"
    return "passed", line


def e2e_extract_package(lab: Lab, zip_path: Path) -> tuple[Path | None, dict, str | None]:
    """把 zip 解到 cache\\e2e-exe\\<sha 前 10 位>\\（同一个包只解一次；只留最近 E2E_KEEP_EXTRACTED 份）。
    路径要短：LongPathsEnabled=0，冻结产物的 _internal 很深；解压用 \\\\?\\ 前缀。返回 (Tavotto 目录, meta, 错误)。"""
    import zipfile

    sha = _file_sha256(zip_path)[:10]
    base = lab.cache / "e2e-exe"
    dest = base / sha
    marker = dest / ".extracted"
    meta: dict = {}
    if not marker.is_file():
        if dest.exists():
            with contextlib.suppress(OSError):
                _rmtree_no_follow(_long(dest))
        dest.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(zip_path) as zf:
                names = zf.namelist()
                for n in names:
                    parts = n.replace("\\", "/").split("/")
                    if n.startswith(("/", "\\")) or ".." in parts or ":" in parts[0]:
                        return None, {}, f"unsafe path in package: {n!r}"
                zf.extractall(_long(dest))
        except (OSError, zipfile.BadZipFile) as exc:
            return None, {}, f"cannot extract package: {type(exc).__name__}: {exc}"[:300]
        marker.write_text(sha, encoding="ascii")
    with contextlib.suppress(OSError):
        os.utime(dest, None)
    # 只留最近用过的几份解压目录
    try:
        others = sorted(
            (d for d in base.iterdir() if d.is_dir() and d != dest),
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        for old in others[max(0, E2E_KEEP_EXTRACTED - 1) :]:
            with contextlib.suppress(OSError):
                _rmtree_no_follow(_long(old))
    except OSError:
        pass
    mf = dest / "tavotto-e2e-meta.json"
    if mf.is_file():
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(mf.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = {k: loaded.get(k) for k in ("commit", "run_id", "built_at") if loaded.get(k)}
    meta["extracted"] = sha
    return dest / "Tavotto", meta, None


def e2e_failures_zip(out_dir: Path, test_results: Path, failures: list[dict]) -> dict:
    """把失败用例的 trace / 截图 / error-context 打成 evidence\\e2e-failures.zip（不含 video，体积封顶）。
    附件路径取 Playwright 报告里的绝对路径，只收落在 test-results 下的文件。"""
    import zipfile

    zpath = out_dir / E2E_FAILURES_ZIP_NAME
    root = test_results.resolve()
    added: list[str] = []
    index: list[str] = []
    seen: dict[Path, str] = {}
    total = 0
    skipped = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED) as zf:
        for f in failures:
            dirs: set[Path] = set()
            for a in f.get("attachments") or []:
                try:
                    ap = Path(a).resolve()
                except OSError:
                    continue
                if root in ap.parents:
                    dirs.add(ap.parent)
            for d in sorted(dirs):
                if d in seen:
                    continue
                # 用例目录名是中文标题（GB2312 机器上的压缩包文件名在 Mac 上解不开）：包里只放 NN/ASCII 文件名，对照写进 index.txt
                seen[d] = f"{len(seen) + 1:02d}"
                index.append(
                    f"{seen[d]}\t{f.get('project')}\t{f.get('title')}\t{d.relative_to(root).as_posix()}"
                )
                for p in sorted(d.iterdir()):
                    if not p.is_file() or p.suffix.lower() in (".webm", ".mp4"):
                        continue
                    size = p.stat().st_size
                    if total + size > E2E_FAILURES_ZIP_MAX:
                        skipped += 1
                        continue
                    arc = f"{seen[d]}/{p.name}"
                    zf.write(p, arc)
                    total += size
                    added.append(arc)
        if added:
            zf.writestr("index.txt", "\n".join(index) + "\n")
    if not added:
        zpath.unlink(missing_ok=True)
        return {"zip": None, "files": 0, "skipped_over_cap": skipped}
    return {
        "zip": E2E_FAILURES_ZIP_NAME,
        "files": len(added),
        "bytes": total,
        "skipped_over_cap": skipped,
    }


def run_e2e_exe_task(
    lab: Lab,
    run_dir: Path,
    env: dict,
    package: str,
    project: str,
    specs: list[str],
    shard: str | None,
    repeat: int,
) -> dict:
    """打包产物上的 Playwright e2e：解包 → 备 web 依赖 → 备浏览器（国内镜像）→ `playwright test`。
    所有可变量都来自闭集参数（project / spec 名 / N/M / 重复次数），不收路径与选项。TAVOTTO_WORKER_PYTHON 不设（与 CI 同：
    要验的就是「没有用户 Python 也能跑」）；不设任何模型 key——e2e 只用产品里的假数据与假入口。"""
    if project not in E2E_PROJECTS:
        return {"result": "error", "summary": f"unknown project {project!r}"}
    pkg_path, perr = package_path(lab, package)
    if pkg_path is None:
        return {"result": "environment_unavailable", "summary": perr}
    web = lab.repo / "web"
    if not (web / "package.json").is_file() or not (web / "playwright.config.ts").is_file():
        return {
            "result": "not_run",
            "summary": "web/ (playwright config) not in the prepared checkout",
        }
    ev = run_dir / "evidence"
    steps: dict = {}
    shell_dir, meta, xerr = e2e_extract_package(lab, pkg_path)
    if shell_dir is None:
        return {"result": "environment_unavailable", "summary": xerr, "steps": steps}
    exe = shell_dir / "Tavotto.exe"
    runtime_py = shell_dir / "_internal" / "runtime" / "python.exe"
    for need in (exe, runtime_py):
        if not need.is_file():
            return {
                "result": "environment_unavailable",
                "summary": f"package has no {need.relative_to(shell_dir.parent)}",
                "package": meta,
            }
    pnpm = Path(NODE_DIR) / "pnpm.cmd"
    # base_env 不带 TEMP / TMP，落到 C:\\Windows\\Temp，tavotto-lab 写不了（playwright 下载的 mkdtemp EPERM）：放进 run 目录
    tmp = run_dir / "work" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    benv = dict(env, CI="true", TEMP=str(tmp), TMP=str(tmp))
    if not (web / "node_modules" / ".bin").is_dir():
        steps["pnpm_install"] = _run_logged(
            [
                str(pnpm),
                "install",
                "--frozen-lockfile",
                "--store-dir",
                str(lab.cache / "pnpm-store"),
            ],
            web,
            benv,
            ev / "pnpm-install",
            APP_SHOT_BUILD_TIMEOUT_S,
        )
        if steps["pnpm_install"].get("exit_code") != 0:
            return {
                "result": "environment_unavailable",
                "summary": f"pnpm install failed (exit={steps['pnpm_install'].get('exit_code')})",
                "log_tail": e2e_strip_ansi(_tail_text(ev / "pnpm-install.stderr.log", 1500))[
                    -1500:
                ],
                "package": meta,
                "steps": steps,
            }
    # mcp-canvas 等 spec 读构建产物 codex-plugin/mcp/widget/canvas.html（不进版本库；CI 在 e2e 前跑 build_mcp_widget.py）。
    # prepare 的 git clean 每次都清掉它，所以每次现构建
    steps["mcp_widget"] = _run_logged(
        [str(lab.venv_python()), "scripts/build_mcp_widget.py"],
        lab.repo,
        benv,
        ev / "mcp-widget",
        900,
    )
    if steps["mcp_widget"].get("exit_code") != 0:
        return {
            "result": "environment_unavailable",
            "summary": f"build_mcp_widget.py failed (exit={steps['mcp_widget'].get('exit_code')})",
            "log_head": e2e_strip_ansi(
                _tail_text(ev / "mcp-widget.stderr.log", 100000)
                + _tail_text(ev / "mcp-widget.stdout.log", 100000)
            )[:1200],
            "package": meta,
            "steps": steps,
        }
    browsers = lab.cache / E2E_BROWSERS_DIR
    pw_env = dict(
        benv,
        PLAYWRIGHT_BROWSERS_PATH=str(browsers),
        PLAYWRIGHT_DOWNLOAD_HOST=E2E_PLAYWRIGHT_MIRROR,
    )
    engine = "webkit" if project == "webkit" else "chromium"
    steps["browser_install"] = _run_logged(
        [str(pnpm), "exec", "playwright", "install", engine],
        web,
        pw_env,
        ev / "playwright-install",
        E2E_INSTALL_TIMEOUT_S,
    )
    if steps["browser_install"].get("exit_code") != 0:
        return {
            "result": "environment_unavailable",
            "summary": f"playwright install {engine} failed (exit={steps['browser_install'].get('exit_code')})",
            "log_head": e2e_strip_ansi(
                _tail_text(ev / "playwright-install.stderr.log", 100000)
                + _tail_text(ev / "playwright-install.stdout.log", 100000)
            )[:1200],
            "log_tail": e2e_strip_ansi(_tail_text(ev / "playwright-install.stdout.log", 600)),
            "package": meta,
            "steps": steps,
        }
    e2e_out = ev / "e2e"
    results_dir = e2e_out / "test-results"
    report_json = e2e_out / "report.json"
    e2e_out.mkdir(parents=True, exist_ok=True)
    argv = [
        str(pnpm),
        "exec",
        "playwright",
        "test",
        f"--project={project}",
        "--retries=0",
        f"--repeat-each={repeat}",
        "--reporter=list,json",
        f"--output={results_dir}",
    ]
    if shard:
        argv.append(f"--shard={shard}")
    argv.extend(sp.replace(".", r"\.") for sp in specs)
    renv = dict(
        pw_env,
        TAVOTTO_EXE=str(exe),
        TAVOTTO_PYTHON=str(runtime_py),
        PLAYWRIGHT_JSON_OUTPUT_NAME=str(report_json),
    )
    # CI=true 留着（没有它 pnpm exec 的依赖检查会因无 TTY 中止）；retries 与 reporter 都由命令行显式覆盖，不吃 CI 的默认值
    renv.pop("TAVOTTO_WORKER_PYTHON", None)
    steps["playwright"] = _run_logged(argv, web, renv, ev / "playwright", 3 * 3600)
    if steps["playwright"].get("spawn_error"):
        return {
            "result": "environment_unavailable",
            "summary": steps["playwright"]["spawn_error"],
            "package": meta,
            "steps": steps,
        }
    report: dict = {}
    try:
        report = json.loads(report_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    collected = (
        e2e_collect(report)
        if report
        else {
            "counts": dict.fromkeys(("expected", "unexpected", "flaky", "skipped"), 0),
            "failures": [],
        }
    )
    result, summary = e2e_result(
        collected["counts"],
        steps["playwright"].get("exit_code"),
        bool(steps["playwright"].get("timed_out")),
        bool(report),
    )
    log_head = None
    if not report:
        log_head = e2e_strip_ansi(
            _tail_text(ev / "playwright.stderr.log", 100000)
            + _tail_text(ev / "playwright.stdout.log", 100000)
        )[:1500]
    zinfo = (
        e2e_failures_zip(ev, results_dir, collected["failures"])
        if results_dir.is_dir()
        else {"zip": None}
    )
    notes = []
    commit = repo_head(lab)
    if meta.get("commit") and commit and meta["commit"] != commit:
        notes.append(
            f"package built from {meta['commit'][:10]} but specs come from {commit[:10]}: results on changed specs are unreliable"
        )
    return {
        "result": result,
        "summary": f"{project} x{repeat}: {summary}",
        "project": project,
        "specs": specs,
        "shard": shard,
        "repeat_each": repeat,
        "counts": collected["counts"],
        "failures": collected["failures"][:60],
        "failures_total": len(collected["failures"]),
        "failures_zip": zinfo,
        "package_commit": meta.get("commit"),
        "package": meta,
        "notes": notes,
        "log_head": log_head,
        "steps": steps,
        "duration_s": steps["playwright"].get("duration_s"),
    }


# ----------------------------------------------------------------------------- startup-fault
def startup_fault_result(report: dict) -> tuple[str, str]:
    """驱动报告 → 结论。驱动自己按 ADR 0131 聚合；这里只核它报的值在闭集里、各场景的状态与它一致，不认就是 error。"""
    allowed = ("passed", "failed", "skipped", "error")
    scenarios = [s for s in report.get("scenarios") or [] if isinstance(s, dict)]
    result = report.get("result")
    if result == "error" and report.get("error"):
        return "error", str(report["error"])[:300]
    if result == "error" and not scenarios and report.get("summary"):
        return "error", str(report["summary"])[:300]
    if result not in allowed or not scenarios:
        return "error", "driver report has no result / scenarios"
    statuses = [s.get("status") for s in scenarios]
    if any(st not in allowed for st in statuses):
        return "error", "driver report has an unknown scenario status"
    worst = next((st for st in ("error", "failed", "skipped") if st in statuses), "passed")
    if worst != result:
        return "error", f"driver result {result} does not match its scenarios ({worst})"
    return result, str(report.get("summary") or "")[:300]


def run_startup_fault_task(lab: Lab, run_dir: Path, env: dict, package: str, mode: str) -> dict:
    """冻结包启动故障注入：解包（与 e2e-exe 同一份缓存，只读）→ 用 Lab 的 venv 起被验提交里的 `STARTUP_FAULT_DRIVER`。
    驱动只改它自己在 run 目录里的拷贝；这里不收路径，场景只能是 `STARTUP_FAULT_MODES` 里的名字。"""
    if mode not in STARTUP_FAULT_MODES:
        return {"result": "error", "summary": f"unknown mode {mode!r}"}
    pkg_path, perr = package_path(lab, package)
    if pkg_path is None:
        return {"result": "environment_unavailable", "summary": perr}
    driver = lab.repo / STARTUP_FAULT_DRIVER
    if not driver.is_file():
        return {
            "result": "not_run",
            "summary": f"{STARTUP_FAULT_DRIVER} not in the prepared checkout: `prepare` a ref that has it",
        }
    py = lab.venv_python()
    if not py.exists():
        return {
            "result": "environment_unavailable",
            "summary": "venv missing: run `winlab prepare` first",
        }
    shell_dir, meta, xerr = e2e_extract_package(lab, pkg_path)
    if shell_dir is None:
        return {"result": "environment_unavailable", "summary": xerr}
    if not (shell_dir / "Tavotto.exe").is_file():
        return {
            "result": "environment_unavailable",
            "summary": "package has no Tavotto/Tavotto.exe",
            "package": meta,
        }
    ev = run_dir / "evidence"
    out = ev / "startup-fault"
    work = run_dir / "work" / "sf"
    out.mkdir(parents=True, exist_ok=True)
    argv = [
        str(py),
        str(driver),
        "--dist",
        str(shell_dir),
        "--repo",
        str(lab.repo),
        "--work",
        str(work),
        "--out",
        str(out),
        "--mode",
        mode,
    ]
    steps = {
        "driver": _run_logged(
            argv, lab.repo, env, ev / "startup-fault-driver", STARTUP_FAULT_DRIVER_TIMEOUT_S
        )
    }
    if work.exists():
        with contextlib.suppress(OSError):
            _rmtree_no_follow(_long(work))
    if steps["driver"].get("spawn_error"):
        return {
            "result": "environment_unavailable",
            "summary": steps["driver"]["spawn_error"],
            "steps": steps,
        }
    report: dict = {}
    try:
        lines = (
            Path(f"{ev / 'startup-fault-driver'}.stdout.log")
            .read_text(encoding="utf-8")
            .strip()
            .splitlines()
        )
        loaded = json.loads(lines[-1])
        report = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError, IndexError):
        pass
    if steps["driver"].get("timed_out") or steps["driver"].get("exit_code") != 0:
        return {
            "result": "error",
            "summary": f"driver did not finish (exit={steps['driver'].get('exit_code')}, timed_out={steps['driver'].get('timed_out')})",
            "package": meta,
            "steps": steps,
        }
    result, summary = startup_fault_result(report)
    notes = []
    commit = repo_head(lab)
    if meta.get("commit") and commit and meta["commit"] != commit:
        notes.append(
            f"package built from {meta['commit'][:10]} but the driver comes from {commit[:10]}"
        )
    keep = (
        "id",
        "status",
        "reason",
        "expected",
        "kind",
        "exit_code",
        "last_phase",
        "phases",
        "seconds",
        "attempts",
    )
    return {
        "result": result,
        "summary": summary,
        "mode": mode,
        "package": meta,
        "victim": report.get("victim_path"),
        "scenarios": [
            {k: sc.get(k) for k in keep if k in sc}
            for sc in report.get("scenarios") or []
            if isinstance(sc, dict)
        ],
        "notes": notes,
        "steps": steps,
    }


def run_managed_cli_task(lab: Lab, run_dir: Path, env: dict, mode: str) -> dict:
    """调仓库里的 `scripts/verify_managed_cli.py --source <mode>`（一次性数据目录、验完即删），读它最后一行 JSON。"""
    if mode not in MANAGED_CLI_MODES:
        return {"result": "error", "summary": f"unknown mode {mode!r}"}
    script = lab.repo / "scripts" / "verify_managed_cli.py"
    if not script.is_file():
        return {
            "result": "not_run",
            "summary": "scripts/verify_managed_cli.py not in the prepared checkout",
        }
    ev = run_dir / "evidence"
    work = run_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    env = dict(env, TEMP=str(work), TMP=str(work))
    argv = [str(lab.venv_python()), str(script), "--source", mode]
    step = _run_logged(argv, lab.repo, env, ev / "verify", TASKS["managed-cli"].timeout_s - 60)
    if step.get("spawn_error"):
        return {"result": "environment_unavailable", "summary": step["spawn_error"], "step": step}
    try:
        lines = Path(f"{ev / 'verify'}.stdout.log").read_text(encoding="utf-8").strip().splitlines()
        report = json.loads(lines[-1])
    except (OSError, ValueError, IndexError):
        return {
            "result": "error",
            "summary": f"no JSON from verifier (exit={step.get('exit_code')})",
            "step": step,
        }
    results = report.get("results") or []
    brief = "; ".join(
        f"{r.get('source')}: {'ok' if r.get('ok') else r.get('error') or 'mismatch'} ({r.get('seconds')}s)"
        for r in results
    )
    return {
        "result": "passed" if report.get("ok") and step.get("exit_code") == 0 else "failed",
        "summary": f"codex {report.get('version')} — {brief}",
        "mode": mode,
        "managed_cli": report,
        "step": step,
    }


def _run_body(
    lab: Lab,
    task: Task,
    run_dir: Path,
    tests,
    shard,
    network: str,
    model_conf: dict | None,
    pkg: dict | None = None,
) -> dict:
    if task.kind == "network":
        return run_network_task(lab, list(NETWORK_MODES) if network == "all" else [network])
    env = network_env(network, base_env(lab))
    if task.kind == "pytest":
        return run_pytest_task(lab, task, run_dir, tests, shard, env)
    if task.kind == "hosts-live":
        return run_hosts_live_task(
            lab, run_dir, env, model_conf or {}, (pkg or {}).get("mode") or "claude-code"
        )
    if task.kind == "convert-live":
        return run_convert_live_task(
            lab,
            run_dir,
            env,
            model_conf or {},
            (pkg or {}).get("mode") or "baseline",
            network,
        )
    if task.kind == "fix-compat":
        return run_fix_compat_task(
            lab, run_dir, env, model_conf, (pkg or {}).get("mode") or FIX_COMPAT_MODES[0], tests
        )
    if task.kind == "render-bench":
        return run_render_bench_task(lab, run_dir, env, (pkg or {}).get("mode") or "rotation")
    if task.kind == "env-matrix":
        return run_env_matrix_task(lab, run_dir, env, (pkg or {}).get("package", ""))
    if task.kind == "corpus":
        return run_corpus_task(lab, run_dir, env, (pkg or {}).get("mode") or "smoke")
    if task.kind == "page-shot":
        return run_page_shot_task(
            lab, run_dir, env, (pkg or {}).get("mode") or tuple(SHOT_PAGES)[0]
        )
    if task.kind == "app-shot":
        return run_app_shot_task(
            lab,
            run_dir,
            env,
            (pkg or {}).get("mode") or APP_SHOT_MODES[0],
            (pkg or {}).get("package") or None,
        )
    if task.kind == "desktop-window":
        return run_desktop_window_task(
            lab, run_dir.name, run_dir, env, (pkg or {}).get("package", "")
        )
    if task.kind == "desktop-hosts":
        return run_desktop_hosts_task(
            lab, run_dir.name, run_dir, env, (pkg or {}).get("mode") or DESKTOP_HOST_IDS[0]
        )
    if task.kind == "desktop-native":
        return run_desktop_hosts_task(
            lab,
            run_dir.name,
            run_dir,
            env,
            (pkg or {}).get("mode") or DESKTOP_HOST_IDS[0],
            native=True,
        )
    if task.kind == "desktop-connect":
        return run_desktop_live_task(
            lab,
            run_dir.name,
            run_dir,
            env,
            model_conf or {},
            (pkg or {}).get("mode") or tuple(CONNECT_CELLS)[0],
            connect_package=(pkg or {}).get("package", ""),
        )
    if task.kind == "desktop-live":
        return run_desktop_live_task(
            lab,
            run_dir.name,
            run_dir,
            env,
            model_conf or {},
            (pkg or {}).get("mode") or DESKTOP_LIVE_MODES[0],
        )
    if task.kind == "managed-cli":
        return run_managed_cli_task(lab, run_dir, env, (pkg or {}).get("mode") or "all")
    if task.kind == "pro-smoke":
        return run_pro_smoke_task(lab, run_dir, env, (pkg or {}).get("package", ""))
    if task.kind == "pro-license-smoke":
        p = pkg or {}
        return run_pro_license_task(
            lab, run_dir, env, p.get("package", ""), p.get("mode") or PRO_LICENSE_MODES[0]
        )
    if task.kind == "hosted-smoke":
        return run_hosted_smoke_task(
            lab, run_dir, env, (pkg or {}).get("mode") or HOSTED_SMOKE_MODES[0]
        )
    if task.kind == "e2e-exe":
        p = pkg or {}
        return run_e2e_exe_task(
            lab,
            run_dir,
            env,
            p.get("package", ""),
            p.get("mode") or E2E_PROJECTS[0],
            list(tests or []),
            shard,
            int(p.get("repeat_each") or 1),
        )
    if task.kind == "startup-fault":
        p = pkg or {}
        return run_startup_fault_task(
            lab, run_dir, env, p.get("package", ""), p.get("mode") or STARTUP_FAULT_MODES[0]
        )
    if task.kind == "coexist":
        p = pkg or {}
        return run_coexist_task(lab, run_dir, env, p.get("package", ""), p.get("from") or "")
    if task.kind == "installer":
        return run_installer_task(
            lab, run_dir, env, (pkg or {}).get("package", ""), (pkg or {}).get("from")
        )
    return run_hosts_task(lab, run_dir, env)


def _write_report(lab: Lab, run_dir: Path, run_id: str, report: dict) -> None:
    lab.reports.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    (run_dir / "report.json").write_text(payload, encoding="utf-8")
    (lab.reports / f"{run_id}.json").write_text(payload, encoding="utf-8")


def run_task(
    lab: Lab,
    task: Task,
    tests: list[str],
    shard: str | None,
    network: str,
    model_conf: dict | None = None,
    pkg: dict | None = None,
) -> dict:
    run_id = new_run_id()
    run_dir = lab.runs / run_id
    (run_dir / "evidence").mkdir(parents=True)
    # 先报 run id：SSH 断了任务照跑（会话不带走进程），Mac 端凭它轮询 `reports --id`
    print(f"WINLAB_RUN_ID {run_id}", file=sys.stderr, flush=True)
    started = iso_now()
    t0 = time.monotonic()
    with job_lock(lab, run_id, task.id):
        # 被测提交在执行 body 之前、锁内记下；报告也在锁内写盘：
        # 锁一放，别的 prepare 可能已切走提交、clean 也可能删掉这个 run
        commit = repo_head(lab)
        try:
            body = _run_body(lab, task, run_dir, tests, shard, network, model_conf, pkg)
        except Exception as exc:  # 执行器自己的缺陷也要落成一份 error 报告，而不是没有报告
            import traceback

            (run_dir / "evidence" / "agent-traceback.txt").write_text(
                traceback.format_exc(), encoding="utf-8"
            )
            body = {
                "result": "error",
                "summary": f"agent crashed: {type(exc).__name__}: {exc}"[:400],
            }
        report = {
            "schema": SCHEMA,
            "kind": REPORT_KIND,
            "run_id": run_id,
            "task": task.id,
            "args": {"tests": tests, "shard": shard, "network": network, **(pkg or {})},
            "commit": commit,
            "started": started,
            "finished": iso_now(),
            "duration_s": round(time.monotonic() - t0, 3),
            "environment": windows_facts(),
            "claim": task.claim,
            "unverified": list(task.unverified),
            **body,
        }
        report["result"] = body["result"]
        report["exit_code"] = av.exit_code_for(report["result"])
        report["evidence"] = _evidence_list(run_dir)
        _write_report(lab, run_dir, run_id, report)
    return report


# ----------------------------------------------------------------------------- prepare
def prepare(lab: Lab, sha: str) -> dict:
    """代码只经 stdin 上的 git bundle 进来：这台机器取不到 GitHub 的 git 大传输（实测首次 clone 25 分钟 0 字节），
    Lab 上也不放任何仓库凭据。bundle 带 `refs/winlab/target`（目标提交）与 `refs/winlab/main`（Mac 的 origin/main），
    以 Lab 已有的 `refs/winlab/main` 为基——之后每次只传增量。"""
    steps = {}
    log = lab.state / "prepare"
    log.mkdir(parents=True, exist_ok=True)
    env = base_env(lab)
    if not (lab.repo / ".git").exists():
        steps["init"] = _run_logged(
            [GIT, "init", "-q", str(lab.repo)], lab.root, env, log / "init", 120
        )
    bundle = lab.cache / "incoming.bundle"
    with open(bundle, "wb") as f:
        shutil.copyfileobj(sys.stdin.buffer, f)
    if bundle.stat().st_size == 0:
        # Mac 判定 Lab 已有目标提交：不收 bundle，但必须核实它真在本地
        bundle.unlink()
        have = subprocess.run(
            [GIT, "-C", str(lab.repo), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            env=env,
        )
        if have.returncode != 0:
            return {
                "result": "error",
                "summary": "empty bundle but target commit is not on the Lab",
                "steps": steps,
            }
        return _prepare_checkout(lab, sha, steps, log, env)
    steps["verify_bundle"] = _run_logged(
        [GIT, "-C", str(lab.repo), "bundle", "verify", "-q", str(bundle)],
        lab.root,
        env,
        log / "bundle-verify",
        600,
    )
    if steps["verify_bundle"].get("exit_code") != 0:
        bundle.unlink(missing_ok=True)
        return {
            "result": "error",
            "summary": "bundle incomplete or missing prerequisites (ssh dropped mid-transfer?)",
            "steps": steps,
        }
    steps["fetch"] = _run_logged(
        [GIT, "-C", str(lab.repo), "fetch", "-q", str(bundle), "+refs/winlab/*:refs/winlab/*"],
        lab.root,
        env,
        log / "fetch",
        1200,
    )
    bundle.unlink(missing_ok=True)
    if steps["fetch"].get("exit_code") != 0:
        return {"result": "error", "summary": "fetch from bundle failed", "steps": steps}
    return _prepare_checkout(lab, sha, steps, log, env)


def _prepare_checkout(lab: Lab, sha: str, steps: dict, log: Path, env: dict) -> dict:
    # 工作区只属于 Lab：丢掉上一次运行的任何改动，再钉到目标提交
    steps["checkout"] = _run_logged(
        [GIT, "-C", str(lab.repo), "checkout", "--force", "--detach", sha],
        lab.root,
        env,
        log / "checkout",
        600,
    )
    steps["clean"] = _run_logged(
        [GIT, "-C", str(lab.repo), "clean", "-ffdx", "-q"], lab.root, env, log / "clean", 600
    )
    if repo_head(lab) != sha:
        return {"result": "error", "summary": "checkout did not land on target", "steps": steps}
    venv = lab.venv_python().parents[1]
    if not lab.venv_python().exists():
        steps["venv"] = _run_logged(
            [BASE_PYTHON, "-m", "venv", str(venv)], lab.root, env, log / "venv", 300
        )
    stamp = venv / "winlab-deps.sha256"
    deps = hashlib.sha256(DEPS_RECIPE.encode())
    for name in ("pyproject.toml", "requirements.txt", "requirements-dev.txt"):
        p = lab.repo / name
        if p.exists():
            deps.update(p.read_bytes())
    digest = deps.hexdigest()
    py = str(lab.venv_python())
    if not stamp.exists() or stamp.read_text().strip() != digest:
        steps["pip"] = _run_logged(
            [py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-e", ".[dev]"],
            lab.repo,
            env,
            log / "pip",
            2400,
        )
        if steps["pip"].get("exit_code") != 0:
            return {"result": "error", "summary": "pip install -e .[dev] failed", "steps": steps}
        # 与 CI backend-platforms 同口径：matplotlib 不在 [dev] 里，单独只装二进制轮子
        steps["matplotlib"] = _run_logged(
            [
                py,
                "-m",
                "pip",
                "install",
                "-q",
                "--disable-pip-version-check",
                "--only-binary=matplotlib",
                "matplotlib",
            ],
            lab.repo,
            env,
            log / "matplotlib",
            1200,
        )
        if steps["matplotlib"].get("exit_code") != 0:
            return {"result": "error", "summary": "pip install matplotlib failed", "steps": steps}
        stamp.write_text(digest)
    else:
        # 依赖没变：只把 editable 安装指回当前检出（版本号可能随提交变）
        steps["pip"] = _run_logged(
            [
                py,
                "-m",
                "pip",
                "install",
                "-q",
                "--disable-pip-version-check",
                "--no-deps",
                "-e",
                ".",
            ],
            lab.repo,
            env,
            log / "pip-nodeps",
            900,
        )
    steps["fonts_check"] = _run_logged(
        [py, "scripts/fetch_fonts.py", "--dest", str(lab.fonts), "--check"],
        lab.repo,
        env,
        log / "fonts-check",
        120,
    )
    ok = all(s.get("exit_code") == 0 for s in steps.values())
    return {
        "result": "passed" if ok else "error",
        "summary": "prepared" if ok else "a prepare step failed",
        "commit": repo_head(lab),
        "steps": steps,
    }


# ----------------------------------------------------------------------------- 动词
def cmd_doctor(lab: Lab) -> dict:
    facts = windows_facts()
    tools = {
        "python": _tool_version([BASE_PYTHON, "--version"]),
        "git": _tool_version([GIT, "--version"]),
        "node": _tool_version([str(Path(NODE_DIR) / "node.exe"), "--version"]),
        "pnpm": _tool_version([str(Path(NODE_DIR) / "pnpm.cmd"), "--version"]),
        "pwsh": _tool_version(
            [
                r"C:\Program Files\PowerShell\7\pwsh.exe",
                "-NoProfile",
                "-c",
                "$PSVersionTable.PSVersion.ToString()",
            ]
        ),
        "sing-box": _tool_version(
            [str(lab.root / "tools" / "sing-box" / "sing-box.exe"), "version"]
        ),
        "tailscale": _tool_version([r"C:\Program Files\Tailscale\tailscale.exe", "version"]),
        "venv": str(lab.venv_python().exists()),
    }
    usage = shutil.disk_usage(str(lab.root)) if lab.root.exists() else None
    secrets_readable = os.access(lab.root / "secrets" / "sing-box.json", os.R_OK)
    checks = {
        "not_admin": facts.get("is_admin") is False,
        "secrets_not_readable_by_lab_user": not secrets_readable,
        "proxy_loopback_only": all(
            v["non_loopback_open"] in (False, None) for v in proxy_listeners().values()
        ),
    }
    return {
        "result": "passed" if all(checks.values()) else "failed",
        "facts": facts,
        "tools": tools,
        "checks": checks,
        "listeners": proxy_listeners(),
        "disk_free_gb": round(usage.free / 1024**3, 1) if usage else None,
        "repo_head": repo_head(lab),
        "lock": read_lock(lab),
    }


def cmd_status(lab: Lab) -> dict:
    reps = sorted(lab.reports.glob("*.json"), reverse=True)[:10] if lab.reports.exists() else []
    recent = []
    for p in reps:
        with contextlib.suppress(OSError, ValueError):
            d = json.loads(p.read_text(encoding="utf-8"))
            recent.append(
                {
                    k: d.get(k)
                    for k in ("run_id", "task", "result", "summary", "commit", "duration_s")
                }
            )
    return {
        "lock": read_lock(lab),
        "repo_head": repo_head(lab),
        "known_main": known_main(lab),
        "fonts_ok": fonts_ok(lab),
        "recent": recent,
    }


def cmd_reports(lab: Lab, run_id: str | None) -> dict:
    if run_id:
        if not RUN_ID_RE.fullmatch(run_id):
            return {"result": "error", "summary": "bad run id"}
        p = lab.reports / f"{run_id}.json"
        if not p.exists():
            return {"result": "error", "summary": "no such run"}
        return json.loads(p.read_text(encoding="utf-8"))
    return {"runs": sorted((p.stem for p in lab.reports.glob("*.json")), reverse=True)[:50]}


LOGIN_INPUT_RE = {"phone": re.compile(r"1\d{10}"), "code": re.compile(r"\d{4,8}")}


def cmd_login_input(lab: Lab, run_id: str, kind: str, value: str) -> dict:
    """把用户给的手机号 / 短信验证码送进**正在跑**的那次 run（work\\login-<kind>.txt，驱动器读到即删）。
    只认形状正确的值；不回显值本身。"""
    holder = read_lock(lab) or {}
    if not RUN_ID_RE.fullmatch(run_id or "") or holder.get("run_id") != run_id:
        return {"result": "error", "summary": "that run is not the one running"}
    pat = LOGIN_INPUT_RE.get(kind)
    if pat is None or not pat.fullmatch(value.strip()):
        return {"result": "error", "summary": f"bad {kind}"}
    work = lab.runs / run_id / "work"
    tmp = work / f"login-{kind}.txt.tmp"
    tmp.write_text(value.strip(), encoding="utf-8")
    os.replace(tmp, work / f"login-{kind}.txt")
    return {"result": "passed", "summary": f"{kind} delivered"}


SHOT_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}\.png|e2e-failures\.zip")
SHOT_MAX_BYTES = 4 * 1024**2


def cmd_shot(lab: Lab, run_id: str, name: str) -> dict:
    """取回某次 run 证据目录里的一张截图（只读，run 进行中也能取：WorkBuddy 扫码登录时把二维码交给用户）。
    只认 run id 与形状固定的文件名、只在 evidence\\ 下找、必须是 PNG、有体积上限，不接受任何路径。"""
    if not RUN_ID_RE.fullmatch(run_id or "") or not SHOT_NAME_RE.fullmatch(name or ""):
        return {"result": "error", "summary": "bad run id or shot name"}
    ev = lab.runs / run_id / "evidence"
    hits = [p for p in ev.rglob(name) if p.is_file() and not p.is_symlink()] if ev.is_dir() else []
    if len(hits) != 1:
        return {"result": "error", "summary": f"{len(hits)} files named {name} in that run"}
    data = hits[0].read_bytes()
    if name == E2E_FAILURES_ZIP_NAME:
        if len(data) > E2E_FAILURES_ZIP_MAX + 1024**2 or not data.startswith(b"PK"):
            return {"result": "error", "summary": "not a size-capped zip"}
    elif len(data) > SHOT_MAX_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"result": "error", "summary": "not a small PNG"}
    return {
        "result": "passed",
        "summary": name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "png_b64": base64.b64encode(data).decode("ascii"),
    }


def cmd_clean(lab: Lab, keep: int) -> dict:
    """只删 runs\\ 下最旧的 run 目录（报告 JSON 保留）；正在跑的那一个永远不删。"""
    holder = read_lock(lab)
    if holder is None and lock_is_fresh(lab):
        return {"result": "error", "summary": "lock is being written; retry shortly", "removed": []}
    active = (holder or {}).get("run_id")
    names = (
        sorted(n for n in os.listdir(lab.runs) if RUN_ID_RE.fullmatch(n))
        if lab.runs.exists()
        else []
    )
    victims = [n for n in names[: max(0, len(names) - keep)] if n != active]
    removed = [n for n in victims if safe_remove_child(lab.runs, n)]
    return {"result": "passed", "removed": removed, "kept": len(names) - len(removed)}


def cmd_stop(lab: Lab) -> dict:
    """结束持锁的 agent 进程：它持有的 Job Object 句柄随之关闭（KILL_ON_JOB_CLOSE），整棵子孙树一起结束。
    只有确认进程已退出才释放锁；没确认就报 error、锁原样保留。"""
    holder = read_lock(lab)
    if not holder:
        if lock_is_fresh(lab):
            return {
                "result": "error",
                "summary": "lock is being written; retry shortly",
                "stopped": None,
            }
        return {"result": "passed", "summary": "no active job"}
    pid = int(holder.get("pid", 0))
    if RUN_ID_RE.fullmatch(str(holder.get("run_id", ""))):
        # 交互会话里那一半不是本进程的子孙：留停止标记，gui_host 看到就结束它的 Job
        gui = lab.state / "gui"
        gui.mkdir(parents=True, exist_ok=True)
        (gui / f"{holder['run_id']}.stop").write_text("stop", encoding="utf-8")
    _terminate(pid)
    deadline = time.monotonic() + 15
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.5)
    if _pid_alive(pid):
        return {"result": "error", "summary": f"pid {pid} still alive; lock kept", "stopped": None}
    if (read_lock(lab) or {}).get("run_id") == holder.get("run_id"):
        lab.lock_path.unlink(missing_ok=True)
    return {"result": "passed", "stopped": holder.get("run_id")}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="winlab-agent", add_help=False, exit_on_error=False)
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("doctor")
    sub.add_parser("status")
    p = sub.add_parser("prepare")
    p.add_argument("--sha", required=True)
    sub.add_parser("fonts")
    t = sub.add_parser("test")
    t.add_argument("task", choices=sorted(TASKS))
    t.add_argument("--tests", nargs="+", default=[])
    t.add_argument("--shard")
    t.add_argument("--network")
    t.add_argument("--package")
    t.add_argument("--from", dest="frm")
    t.add_argument("--mode")
    t.add_argument("--repeat-each", dest="repeat_each", type=int)
    r = sub.add_parser("reports")
    r.add_argument("--id")
    li = sub.add_parser("login-input")
    li.add_argument("--id", required=True)
    li.add_argument("--kind", choices=("phone", "code"), required=True)
    sw = sub.add_parser("sweep")
    sw.add_argument("--workbuddy-logout", action="store_true")
    sh = sub.add_parser("shot")
    sh.add_argument("--id", required=True)
    sh.add_argument("--name", required=True)
    c = sub.add_parser("clean")
    c.add_argument("--keep", type=int, default=20)
    sub.add_parser("stop")
    return ap


def _emit(payload: dict) -> int:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()
    res = payload.get("result")
    return av.exit_code_for(res) if res in av.RESULTS else 0


def main(argv: list[str] | None = None, lab: Lab | None = None) -> int:
    if argv is None:
        if "--ssh" in sys.argv[1:]:
            argv = shlex.split(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        else:
            argv = sys.argv[1:]
    lab = lab or Lab()
    try:
        ns = build_parser().parse_args(argv)
    except (argparse.ArgumentError, SystemExit) as e:
        sys.stdout.write(json.dumps({"result": "error", "summary": f"usage: {e}"}) + "\n")
        return av.EXIT_USAGE
    if ns.verb == "doctor":
        return _emit(cmd_doctor(lab))
    if ns.verb == "status":
        return _emit(cmd_status(lab))
    if ns.verb == "reports":
        return _emit(cmd_reports(lab, ns.id))
    if ns.verb == "shot":
        return _emit(cmd_shot(lab, ns.id, ns.name))
    if ns.verb == "sweep":
        return _emit(cmd_sweep(lab, ns.workbuddy_logout))
    if ns.verb == "login-input":
        return _emit(cmd_login_input(lab, ns.id, ns.kind, sys.stdin.read(64)))
    if ns.verb == "clean":
        return _emit(cmd_clean(lab, max(0, ns.keep)))
    if ns.verb == "stop":
        return _emit(cmd_stop(lab))
    if ns.verb == "fonts":
        try:
            with job_lock(lab, "fonts", "fonts"):
                return _emit(receive_fonts(lab, sys.stdin.buffer.read()))
        except LabBusy as busy:
            return _emit(
                {"result": "environment_unavailable", "summary": "lab busy", "lock": busy.args[0]}
            )
    if ns.verb == "prepare":
        if not SHA_RE.fullmatch(ns.sha):
            return (
                _emit({"result": "error", "summary": "--sha must be a full 40-hex commit id"})
                or av.EXIT_USAGE
            )
        try:
            with job_lock(lab, "prepare", "prepare"):
                out = prepare(lab, ns.sha)
                out["sha"], out["finished"] = ns.sha, iso_now()
                (lab.state / "prepare-last.json").write_text(
                    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                return _emit(out)
        except LabBusy as busy:
            return _emit(
                {"result": "environment_unavailable", "summary": "lab busy", "lock": busy.args[0]}
            )
    task = TASKS[ns.task]
    network = ns.network or task.networks[0]
    err = validate_test_args(
        task, ns.tests, ns.shard, network, ns.package, ns.frm, ns.mode, ns.repeat_each
    )
    if err:
        sys.stdout.write(json.dumps({"result": "error", "summary": err}) + "\n")
        return av.EXIT_USAGE
    try:
        model_conf = None
        if wants_model_conf(task, ns.mode):
            parsed = read_model_conf(sys.stdin)
            if isinstance(parsed, str):
                return _emit({"result": "environment_unavailable", "summary": parsed})
            model_conf = parsed
        pkg = {"package": ns.package, "from": ns.frm} if task.accepts_package else None
        if task.modes:
            pkg = {**(pkg or {}), "mode": ns.mode or task.modes[0]}
        if task.accepts_repeat:
            pkg = {**(pkg or {}), "repeat_each": ns.repeat_each or 1}
        return _emit(run_task(lab, task, ns.tests, ns.shard, network, model_conf, pkg))
    except LabBusy as busy:
        return _emit(
            {"result": "environment_unavailable", "summary": "lab busy", "lock": busy.args[0]}
        )


if __name__ == "__main__":
    sys.exit(main())
