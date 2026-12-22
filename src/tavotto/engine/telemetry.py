"""匿名产品遥测（纯标准库，Flask 父进程 import）。

设计取舍，每一条都有理由：

- **没有 PostHog SDK**。Flask 父进程的依赖只有 flask + packaging + RenderCore 的几个包（见 AGENTS.md
  的「进程与依赖边界」）。为了埋点往那儿加一个分析 SDK，等于让一个可选的、
  失败无所谓的功能拥有让主进程起不来的权力。`urllib.request` 够用。
- **默认不发**。同意态是**三档** unset / enabled / disabled——「没设置」不等于
  「同意」。unset 时一个字节都不往外发，连 install_id 都不生成。
- **没有落盘队列**。断网时事件就丢了，这是刻意的：一个能把用户几周前的行为
  攒起来择机上传的队列，与「本地优先」这条产品承诺是冲突的，而且它必然要在
  磁盘上留下一份行为记录。丢事件是可接受的代价，攒事件不是。
- **distinct_id 是本机随机 UUIDv4**，不从任何机器信息推导（没有 MAC、没有
  machine GUID、没有主机名、没有用户名）。它是假名，不是身份：同一个人在两台
  机器上就是两个 id，重装一次也是新的 id。指标文档里因此只说
  「opted-in anonymous install」，不说「user」。
- **绝不影响产品行为**。队列满、超时、DNS 失败、代理挂了、返回体畸形——一律
  当场丢弃。`capture()` 不抛异常、不阻塞调用方、不写用户可见的日志。
  **唯一的日志是证书校验失败**（每进程一条 WARNING，只进 app.log / 诊断包那份日志，不弹任何
  界面）：断网是常态、不值一行；证书不被信任不是断网——#439（macOS 冻结 sidecar 缺 CA）与
  2026-09-28 干净 Windows 缺 ISRG Root X1 都是「遥测静默全丢」，事后只能另起进程复现。
- **证书按平台原生校验**（`tlstrust`：truststore）。投递用每次现建的
  `build_opener(tlstrust.https_handler(ctx))`，不是模块级 `urlopen`（后者走 OpenSSL 读到的根证书快照；
  干净 Windows 的证书库起初没有 `telemetry.tavotto.com` 链上的 ISRG Root X1，2026-09-28 实测 6/6 失败）。
- **只发白名单里的事件与属性**，且值只能是 bool / 有界整数 / 短枚举 / 受控
  版本串。没有任意字典、没有自由文本——文件名、路径、脚本、提示词、图内文字
  在**结构上**就发不出去，而不是靠调用方自觉。

环境变量：
    TAVOTTO_NO_TELEMETRY=1     硬开关，无视任何已保存的设置（CI / 冒烟 / 管理员）
    TAVOTTO_TELEMETRY_ENDPOINT 开发/自测时改投递地址（默认是 Tavotto 自己的代理）

**与 `TAVOTTO_NO_UPDATE_CHECK` 是两个独立开关**：一个管「查不查新版本」，
一个管「发不发匿名用量」，互不代管。
"""

from __future__ import annotations

import json
import logging
import os
import platform
import queue
import re
import sys
import threading
import urllib.error
import urllib.request
import uuid

from . import (
    brand,
    config,
    datafigtelemetry,
    fixtelemetry,
    logsafe,
    protelemetry,
    runtelemetry,
    tlstrust,
)

LOG = logging.getLogger("tavotto.telemetry")

SCHEMA_VERSION = 1
#: 同意书版本。将来**实质性扩大采集范围**时 +1：保存下来的同意会立刻失效
#: （`enabled()` 当场变 false，一个字节都不再发），界面重新征求一次。
#:
#: 「当初同意的不是这一版」是个真问题，不是形式主义——用户同意的是 v1 那张
#: 事件表，你把表加长了还按老同意接着发，等于替他做了他没做过的决定。
#:
#: **重新同意不换 install_id**：换一个等于在升版那天凭空造出一批「新安装」，
#: 留存曲线断掉、活跃数虚高一轮，而实际上一个新用户都没有。
#: 判据用 `>=` 而不是 `==`：降级回旧版本时，保存的是范围更大的那一版同意，
#: 它涵盖旧版本要采的东西，不该反过来失效。
#:
#: 版本史：1 = 首版九条事件；2 = Session 22 加了刷新 / 接入状态 / 教程 /
#: 多选栏 / 保存 / 恢复 / 包操作九条（`docs/analytics/telemetry-events.md`）；
#: 3 = 两个新采集范围一并升版（ADR 0134）：(a) 导出终态事件 `export_result`；(b) 用户**明确点发送**的
#: 诊断报告可随附一条不含内容的错误摘要（`engine/diagsummary.py`，走报告服务，不走本模块的事件通道）；
#: 4 = `mcp_tool_call` 的工具名闭集加 `tavotto_list_journals`（AI 编辑器查期刊列表，ADR 0155 §11；只有工具名，不含查询词与期刊）；
#: 5 = 新事件 `ai_fix_session`（ADR 0221 修订 §十三-7）：内置修复会话结束时一条——结局 / 收尾原因码 / 步数 / 各修复工具的调用与失败次数 /
#: 各结果码次数 / 是否触发纠正提示 / 连的提供方 / 问题形状 / 修好的做法 / 试运行与回滚次数 / 公开科研包名单内的包名与版本，全是闭集枚举与有界整数，不含文件名、路径、脚本、报错原文、模型或用户写的文字、会话 id。
#: 6 = 新事件 `data_figure_result`（ADR 0231 三期）：用「从数据到图」出图时，一次出图尝试走到终态一条——采用提交的结局 / 整理会话失败或取消 /
#: 这张表画不出（每表第一次）。结局、数据核对结论、失败原因码、数据来源、文件类型类别与行数 / 列数 / 体积分档、图类与主图元、备选个数与所选序号、
#: 是否合画 / 大表、整理会话轮数，全是闭集枚举、布尔与有界整数，不含文件名、路径、列名、单元格内容、用户或 AI 写的文字、脚本、会话 id、模型名。
#: 7 = 新事件 `pro_feature_result`：高级功能（一键排版 / 投稿核对）一次运行走到终点一条——哪一项、完成与否、未完成时的原因代码
#: （一键排版没排好时还有哪几类指标没达标）、图的数量、耗时分档，全是闭集枚举、布尔与有界整数，不含文件名、路径、图内文字、数据、图 / 画布 id、报错原文。
#: 8 = 新事件 `script_run_result`（ADR 0239 的基线）：用户发起的一次脚本运行走到终态一条——结局、执行了几次、是否改用了原样运行、问没问过用户、
#: 被安全运行拦下的是哪一类文件操作（摊平成布尔）、失败码、没有回退的理由、桌面或浏览器、耗时分档，全是闭集枚举、布尔与有界整数，
#: 不含文件名、路径、脚本与数据内容、报错原文、被拦操作的名字。
#: 9 = `pro_feature_result` 的功能闭集加三项：批注重改、机理图、带 Pro 加量凭证新建的审阅链接（各自的终点见 `prousage`）；
#: 属性不变，仍是哪一项、完成与否、原因代码、数量与耗时分档，不含批注、链接、审阅意见、图内文字。
CONSENT_VERSION = 9

#: 生产默认投递地址。**只发到 Tavotto 自己的代理**，应用里没有、也不该有
#: 任何 PostHog 项目密钥：开源桌面应用里嵌的东西一律是公开的。
DEFAULT_ENDPOINT = "https://telemetry.tavotto.com/v1/events"

#: 有界内存队列。满了就丢——阻塞调用方是绝对不允许的，而无界队列在代理长时间
#: 不可达时会把内存吃光。
QUEUE_MAX = 128
#: 单次 socket 操作的超时（建连 / TLS / 等响应各自计时）。投递在后台线程里，放宽不阻塞任何界面；
#: 3 s 时 2026-10-20 itdog 国内 321 个监测点里有少数慢网络整段 >3 s（均值约 1.3 s），会被静默丢掉
NETWORK_TIMEOUT_S = 5

CONSENT_UNSET = "unset"
CONSENT_ENABLED = "enabled"
CONSENT_DISABLED = "disabled"
_CONSENTS = (CONSENT_UNSET, CONSENT_ENABLED, CONSENT_DISABLED)

_LOCK = threading.Lock()
_QUEUE: "queue.Queue[dict] | None" = None
_SENDER: threading.Thread | None = None
#: 本进程是不是**真的**把应用服务跑起来了。`tavotto --help` / `doctor` /
#: 单测 import / 打包脚本都只是 import 了这个模块，它们不是一次产品会话。
_session_mode: str | None = None
_app_started_sent = False


# ---------------------------------------------------------------------------
# 事件契约（客户端这一份）
#
# 代理侧 services/telemetry_proxy 有**逐字对应的另一份**，两边由
# tests/test_telemetry_proxy.py::test_client_and_proxy_contracts_match 逐条比对。
# 刻意不做「共享 schema 编译器」：两份显式的表加一条对拍用例，比一个为了消除
# 十几行重复而引入的机制更容易读、也更难出错。
# ---------------------------------------------------------------------------
def _enum(*values: str) -> dict:
    return {"kind": "enum", "values": tuple(values)}


def _int(maximum: int) -> dict:
    return {"kind": "int", "max": maximum}


BOOL = {"kind": "bool"}
VERSION = {"kind": "version"}

#: 每条产品事件都自动带上的受控属性。**刻意不带** platform.platform()、
#: 内核版本、主机名、Python 可执行文件路径：那些只增加指纹面，对
#: 「哪个平台的人在用」这个问题一点帮助都没有。
AUTO_PROPS: dict[str, dict] = {
    "app_version": VERSION,
    "platform": _enum("macos", "windows", "linux", "other"),
    "arch": _enum("arm64", "x86_64", "other"),
    "distribution": _enum("desktop", "pipx", "pip", "source", "unknown"),
}

EVENTS: dict[str, dict[str, dict]] = {
    # 这个匿名标识第一次显式打开遥测。ever_enabled 已经为真时不再重发——
    # 关掉再打开不是一个新用户。
    "telemetry_enabled": {"source": _enum("first_run", "settings")},
    # 一次真实的应用会话。CLI 子命令、打包、单测 import 都不算。
    "app_started": {"app_mode": _enum("desktop", "browser")},
    # 用户真的进了某个面板的图内编辑流程（不是每次预览图请求）。
    "figure_opened": {"asset_kind": _enum("pdf", "raster"), "editable": BOOL},
    # 一次语义编辑落进历史（拖动 = 1 条，不是 120 条 pointermove）。
    "figure_edit_completed": {
        "edit_kind": _enum("text", "series", "axes", "annotation", "layout", "style", "other"),
        "patch_count": _int(1000),
    },
    "canvas_created": {"creation_kind": _enum("blank", "project", "duplicate")},
    # 只有计数，没有任何一条检查项的文字、字体名、文件名或对象 id。
    "preflight_completed": {
        "errors": _int(1000),
        "warnings": _int(1000),
        "not_verifiable": _int(1000),
        "suggestions": _int(1000),
        "passed": BOOL,
    },
    # 激活事件：**导出真的成功、文件真的写完之后**才发。
    "export_completed": {"pdf": BOOL, "png": BOOL, "with_proof": BOOL, "panel_count": _int(1000)},
    # 导出终态（2026-10-15 引入）：**每个被受理的导出作业走到终局时一条**（done / partial / failed /
    # cancelled；被拒的请求与 conflict 不记）。请求了哪些格式、落了几个、坏在哪一步、错误粗类——
    # 全是闭集，没有文件名 / 路径 / 错误码原文 / 异常文字。取值见 `engine/exporttelemetry.py`。
    # `export_completed` 语义不变（只在 done / partial 时发，且 pdf / png 是「真写成了」）。
    "export_result": {
        "outcome": _enum("done", "partial", "failed", "cancelled"),
        "scope": _enum("canvas", "original"),
        "pdf": BOOL,
        "png": BOOL,
        "eps": BOOL,
        "tiff": BOOL,
        "svg": BOOL,
        "with_report": BOOL,
        "delivered": _int(8),
        "stage": _enum(
            "prepare", "source", "compile", "compose", "raster", "inspect", "publish", "report"
        ),
        "error_class": _enum(
            "request",
            "environment",
            "backend",
            "artifact_rejected",
            "source_changed",
            "report",
            "other",
        ),
    },
    # 只有「用了哪个 agent」。提示词 / 脚本 / 目标 / 会话 id 一个都不发。
    "ai_assistant_invoked": {"agent": _enum("codex", "claude", "other")},
    # MCP server（Codex 插件 / 其他宿主）的一次 tools/call（ADR 0134 §MCP，CONSENT_VERSION 3 的范围之一）。
    # 只有工具名、结局、错误大类、耗时分档、宿主粗分、结果是否被裁剪——**参数与返回内容不发**：
    # 路径、脚本名、stem、gid、图内文字、错误原文都不在这张表里。属性由插件
    # `codex-plugin/mcp/tavotto_mcp/usage.py` 折出；同意仍是本模块这一份（MCP 自己不弹同意框）。
    "mcp_tool_call": {
        "tool": _enum(
            "tavotto_health",
            "tavotto_open_figure",
            "tavotto_apply_overrides",
            "tavotto_normalize_figure",
            "tavotto_preflight",
            "tavotto_export",
            "tavotto_verify_replay",
            "tavotto_refresh_project",
            "tavotto_session_state",
            "tavotto_close_session",
            "tavotto_list_journals",
            "other",
        ),
        "outcome": _enum("ok", "tool_error", "protocol_error", "internal_error"),
        "error_class": _enum(
            "none", "workspace", "needs_input", "request", "environment", "render", "other"
        ),
        "duration_bucket": _enum("lt_1s", "1_5s", "5_30s", "30_120s", "gt_120s"),
        "host": _enum("codex", "claude", "other"),
        "elided": BOOL,
    },
    "update_completed": {"update_kind": _enum("desktop", "pip", "pipx"), "target_version": VERSION},
    # ---- Session 22（CONSENT_VERSION 2）：跨入口整合之后的粗粒度事件 ----
    # 统一刷新**成功**之后（`app.refresh_project`）。source 只收四个用户可见的
    # 来由；probe / 手工登记 / 打开项目那几条是别的动作的副产物，不记。
    # changed_bucket 是脚本 + 素材变化条数的分桶，不带任何一个文件名。
    "project_refresh_completed": {
        "source": _enum("watcher", "manual", "codex", "ai"),
        "changed_bucket": _enum("none", "one", "few", "many"),
    },
    # 「项目接入状态」中心被打开。status_bucket 由报告的计数算出，不带图名。
    "project_readiness_opened": {
        "source": _enum("banner", "panel", "quickedit", "palette"),
        "status_bucket": _enum("all_editable", "mixed", "layout_only"),
    },
    # 教程：只有步骤 id（开发者写死的闭集，`web/src/lib/onboarding/stepIds.ts`）
    # 与流程版本号；教程项目 / 文档 id、提示记录一个都不发。
    "tutorial_started": {
        # replay（三步教程的「再看一遍」）随 ADR 0229 去掉，客户端不再发；代理侧作为 LEGACY 照收
        "source": _enum("picker", "help", "settings", "palette", "canvas"),
        "tutorial_version": _int(1000),
    },
    "tutorial_step_completed": {
        # 2026-12（ADR 0229，flow v5）：故事线新手引导，step_id = 站名（与 web/src/lib/onboarding/stepIds.ts 逐字同源）；
        # v2 的八个 coachmark 步骤与 v3 三步教程的 demo_* 只在代理侧作为 LEGACY 收（已发布的旧客户端还会发），客户端不再发
        "step_id": _enum(
            "data", "script", "figure", "open", "refine", "assistant", "export", "done"
        ),
        "tutorial_version": _int(1000),
    },
    "tutorial_completed": {"tutorial_version": _int(1000)},
    # 多选浮动栏上按了哪一类按钮；选区大小分桶，不带对象 id。
    "context_bar_multi_used": {
        "action_id": _enum(
            "align_left",
            "align_center",
            "align_right",
            "align_top",
            "align_middle",
            "align_bottom",
            "distribute_h",
            "distribute_v",
            "same_width",
            "same_height",
            "group",
            "ungroup",
            "more",
        ),
        "selection_size_bucket": _enum("2", "3_5", "6_plus"),
    },
    # 文档写盘的结局（手动 / 自动各一档），没有文档名、路径、修订号。
    "document_saved": {
        "trigger": _enum("manual", "autosave"),
        "outcome": _enum("ok", "conflict", "failed"),
    },
    # 恢复横幅上用户选了哪一边。
    "recovery_action": {"action": _enum("restore", "keep_main")},
    # 受管环境的包操作结局。**没有包名**：包名可能泄露私有项目依赖。
    "package_action": {
        "action": _enum("install", "update", "remove"),
        "outcome": _enum("ok", "failed", "cancelled"),
    },
    # ---- CONSENT_VERSION 5：内置修复会话结束的一条记录（ADR 0221 修订 §十三-7；出处只有 `fixsession._settle` → `fixtelemetry.emit`）----
    # 词表（工具名 / 结果码 / 收尾码 / 提供方）都来自 `engine/fixtelemetry.py` 的闭集，与 `fixtools.REGISTRY`、各工具的稳定错误码、
    # `ai_catalog` 厂商 id 逐条对拍（`tests/test_fixtelemetry.py`）。计数摊平成独立的有界整数属性（白名单仍然没有 dict / list）。
    "ai_fix_session": {
        "outcome": _enum(*fixtelemetry.OUTCOMES),
        "reason": _enum(*fixtelemetry.REASONS),
        "steps": _int(fixtelemetry.COUNT_MAX),
        "loop_nudged": BOOL,
        "provider": _enum(*fixtelemetry.PROVIDERS),
        "problem_shape": _enum(*fixtelemetry.SHAPES),
        "fix_kind": _enum(*fixtelemetry.FIX_KINDS),
        "attempts": _int(fixtelemetry.COUNT_MAX),
        "rollbacks": _int(fixtelemetry.COUNT_MAX),
        "package": _enum(*fixtelemetry.PACKAGES),
        "package_version": VERSION,
        "last_error_tool": _enum(*fixtelemetry.EVENT_TOOLS),
        "last_error_code": _enum(*(c for c in fixtelemetry.CODES if c != "ok")),
        **{f"calls_{t}": _int(fixtelemetry.COUNT_MAX) for t in fixtelemetry.EVENT_TOOLS},
        **{f"fails_{t}": _int(fixtelemetry.COUNT_MAX) for t in fixtelemetry.EVENT_TOOLS},
        **{f"code_{c}": _int(fixtelemetry.COUNT_MAX) for c in fixtelemetry.CODES},
    },
    # ---- CONSENT_VERSION 6：「从数据到图」一次出图尝试的结果（ADR 0231 三期；出处只有 `datafigsettle` 的三个出口：A 采用提交 / B 整理会话失败或取消 / C 这张表画不出）----
    # 词表来自 `engine/datafigtelemetry.py`（图类 / 图元 / 分档从源常量派生，原因码闭集由 `tests/test_datafigtelemetry.py` 用 AST 对拍）。没有 `data_figure_started`：没有可联结的尝试标识。
    "data_figure_result": {
        "outcome": _enum(*datafigtelemetry.OUTCOMES),
        "data_check": _enum(*datafigtelemetry.DATA_CHECKS),
        "reason": _enum(*datafigtelemetry.REASONS),
        "source": _enum(*datafigtelemetry.SOURCES),
        "file_kind": _enum(*datafigtelemetry.FILE_KINDS),
        "size_bucket": _enum(*datafigtelemetry.SIZE_BUCKETS),
        "rows_bucket": _enum(*datafigtelemetry.ROWS_BUCKETS),
        "cols_bucket": _enum(*datafigtelemetry.COLS_BUCKETS),
        "family": _enum(*datafigtelemetry.FAMILY_VALUES),
        "mark": _enum(*datafigtelemetry.MARK_VALUES),
        "candidates": _int(datafigtelemetry.CANDIDATES_MAX),
        "chosen_rank": _int(datafigtelemetry.RANK_MAX),
        "merged": BOOL,
        "large": BOOL,
        "rounds": _int(datafigtelemetry.ROUNDS_MAX),
    },
    # ---- CONSENT_VERSION 7：高级功能一次运行的结果（出处只有 `/api/pro/…/plan` 视图边界的 `app._pro_recorded`；词表与纯函数在 `engine/protelemetry.py`）----
    # 没授权（`not_licensed`）与被 4xx 拒绝的请求不是一次运行，不记。
    "pro_feature_result": {
        "feature": _enum(*protelemetry.FEATURES),
        "outcome": _enum(*protelemetry.OUTCOMES),
        "reason": _enum(*protelemetry.REASONS),
        "figures": _int(protelemetry.FIGURES_MAX),
        "elapsed_bucket": _enum(*protelemetry.ELAPSED_BUCKETS),
        **{prop: BOOL for prop in protelemetry.UNMET_PROPS},
    },
    # ---- CONSENT_VERSION 8：用户发起的一次脚本运行的结果（出处只有 `prepsession.SessionService._done_callback` 里这次运行最后一次尝试落定那一处；词表与纯函数在 `engine/runtelemetry.py`）----
    "script_run_result": {
        "outcome": _enum(*runtelemetry.OUTCOMES),
        "executions": _int(runtelemetry.COUNT_MAX),
        "native_runs": _int(runtelemetry.COUNT_MAX),
        "fell_back": BOOL,
        "asked_user": BOOL,
        "code": _enum(*runtelemetry.CODES),
        "declined": _enum(*runtelemetry.DECLINED),
        "app_mode": _enum(*runtelemetry.APP_MODES),
        "elapsed_bucket": _enum(*runtelemetry.ELAPSED_BUCKETS),
        **{prop: BOOL for prop in runtelemetry.BLOCKED_PROPS},
    },
}


class _Invalid(Exception):
    """事件或属性不在白名单里。只在进程内使用，绝不外泄给调用方。"""


def _coerce(spec: dict, value):
    kind = spec["kind"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise _Invalid("bool")
        return value
    if kind == "int":
        # bool 是 int 的子类，混进来会让 patch_count=True 这种值悄悄通过
        if isinstance(value, bool) or not isinstance(value, int):
            raise _Invalid("int")
        if value < 0 or value > spec["max"]:
            raise _Invalid("range")
        return value
    if kind == "enum":
        if value not in spec["values"]:
            raise _Invalid("enum")
        return value
    if kind == "version":
        text = str(value)
        if not text or len(text) > 32:
            raise _Invalid("version")
        if any(
            c not in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.+-_"
            for c in text
        ):
            raise _Invalid("version")
        return text
    raise _Invalid("kind")


def validate(event: str, properties: dict | None) -> dict:
    """按白名单校验并**只留下**认识的属性。不认识的一律拒绝，不是静默透传。

    这是防线本身：调用方就算把整条文件路径塞进 `properties`，也走不出这一步。
    """
    allowed = EVENTS.get(event)
    if allowed is None:
        raise _Invalid("event")
    out: dict = {}
    for key, value in (properties or {}).items():
        spec = allowed.get(key)
        if spec is None:
            raise _Invalid("property")
        out[key] = _coerce(spec, value)
    return out


# ---------------------------------------------------------------------------
# 硬开关与投递地址
# ---------------------------------------------------------------------------
def hard_disabled() -> bool:
    """`TAVOTTO_NO_TELEMETRY=1`：无视任何已保存的同意，一个字节都不发。

    CI / 冒烟 / 打包链路与管理员统一靠它。空串与 "0" 视为没设——
    环境变量被设成空值是常见的「取消设置」写法。
    """
    raw = (os.environ.get("TAVOTTO_NO_TELEMETRY") or "").strip().lower()
    return raw not in ("", "0", "false", "no")


def endpoint() -> str:
    return os.environ.get("TAVOTTO_TELEMETRY_ENDPOINT") or DEFAULT_ENDPOINT


# ---------------------------------------------------------------------------
# 设置（跟着 config.json 走）
# ---------------------------------------------------------------------------
def _saved_version(raw) -> int:
    """保存的同意版本；手改 / 旧版遗留的怪形状（`"v2"`、浮点、负数）一律当 0——即「同意的是旧范围」，
    会被重新征求，绝不当成当前版本的同意。不许抛：`settings()` 挂在发送诊断报告、设置页等路径上
    （Codex #1103 P2：`"v2"` 曾让「发送问题反馈」直接 500）。"""
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return max(raw, 0)
    # 只认有界的 ASCII 数字：`str.isdigit()` 也认 "²" 这类转不了 int 的字符、且不限长度（Codex #1103 P2）
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{1,6}", raw.strip()):
        return int(raw.strip())
    return 0


def settings() -> dict:
    """**内部**视图，含 install_id。绝不整体交给前端或诊断包。"""
    cfg = config.load().get("telemetry") or {}
    consent = cfg.get("consent")
    if consent not in _CONSENTS:
        consent = CONSENT_UNSET
    from . import telemetryid

    install_id = telemetryid.from_settings(cfg)
    return {
        "consent": consent,
        "install_id": install_id,
        "consent_version": _saved_version(cfg.get("consent_version")),
        "ever_enabled": bool(cfg.get("ever_enabled")),
    }


def public_settings() -> dict:
    """给界面看的那份：**没有 install_id**。

    前端只需要知道「现在发不发」；把假名 id 交出去只会让它出现在截图、
    localStorage 与前端日志里，凭空多出几个泄漏面，而界面拿它没有任何用处。
    """
    st = settings()
    return {
        "consent": st["consent"],
        "enabled": enabled(),
        "hard_disabled": hard_disabled(),
        "consent_version": CONSENT_VERSION,
        "saved_consent_version": st["consent_version"],
        # 同意过、但同意的是上一版采集范围 —— 界面据此重新问一次
        "needs_reconsent": needs_reconsent(),
    }


def _save(patch: dict) -> dict:
    # 模块锁管本模块的其它状态；配置的读-改-写走 config 的共享事务（与收藏、最近
    # 列表等所有写入方同一把锁，Codex #550）。锁序固定：模块锁 → config 锁
    with _LOCK, config.transaction() as cfg:
        merged = {**(cfg.get("telemetry") or {}), **patch}
        cfg["telemetry"] = {k: v for k, v in merged.items() if v is not None}
    return settings()


def _consent_is_current(st: dict) -> bool:
    """这份保存下来的同意，是不是**当前这一版采集范围**的同意。

    `enabled()` 与 `capture()` 共用这一个判据——分成两份迟早分叉，而分叉的
    表现是「界面说没在发，实际还在发」。
    """
    return st["consent"] == CONSENT_ENABLED and st["consent_version"] >= CONSENT_VERSION


def needs_reconsent() -> bool:
    """同意过，但同意的是上一版采集范围 —— 界面要再问一次。

    与「从没问过」(`unset`) 分开：那两种都要弹框，但这一种**不是新用户**，
    重新同意时不发 telemetry_enabled、也不换 install_id。
    说过「不」的人不在此列——升版之后再去问一次是骚扰，不是征求同意。
    硬开关关着时也不问：那个框点了也没用。
    """
    if hard_disabled():
        return False
    st = settings()
    return st["consent"] == CONSENT_ENABLED and st["consent_version"] < CONSENT_VERSION


def enabled() -> bool:
    if hard_disabled():
        return False
    return _consent_is_current(settings())


def install_id() -> str | None:
    """当前的匿名标识；没同意时是 None（**同意之前不生成**）。

    只有 `_deliver()` 会用它。任何对外接口都不回它。
    """
    from . import telemetryid

    return telemetryid.current()


def set_consent(consent: str, source: str = "settings") -> dict:
    """记录用户的选择并立即生效。

    * enabled：没有 install_id 就现生成一个 UUIDv4（**只在这一刻生成**）；
      第一次打开时补一条 telemetry_enabled，再补一条 app_started
      （本次会话已经在跑了，否则这台机器要等到下次启动才被观测到）。
    * disabled：立刻停止发送。已经在队列里的按丢弃处理。
    * 关掉再打开**不再重发** telemetry_enabled——那不是一个新用户。
    """
    if consent not in _CONSENTS:
        raise ValueError(f"unknown consent: {consent}")
    before = settings()
    patch: dict = {"consent": consent, "consent_version": CONSENT_VERSION}
    first_time = False
    if consent == CONSENT_ENABLED:
        if not before["install_id"]:
            # 随机，且只有随机：不掺任何机器信息，也不是从别的字段推出来的
            patch["install_id"] = str(uuid.uuid4())
        if not before["ever_enabled"]:
            patch["ever_enabled"] = True
            first_time = True
    after = _save(patch)
    if consent != CONSENT_ENABLED:
        _drop_pending()
        return after
    if first_time:
        capture(
            "telemetry_enabled", {"source": "first_run" if source == "first_run" else "settings"}
        )
    # 本次会话已经是一次真实的应用会话了，补记一次（不重复发）
    _maybe_send_app_started()
    return after


# ---------------------------------------------------------------------------
# 会话边界
# ---------------------------------------------------------------------------
def note_app_started(app_mode: str) -> None:
    """由 `app.main()` 在**真的要开始服务**时调用一次。

    刻意不放在 import 时：`tavotto --help`、`tavotto doctor`、打包脚本、
    单元测试都会 import 到这里，它们不是产品会话，把它们算成 DAU 会让
    「有多少人真的在用」这个数字从第一天起就是假的。
    """
    global _session_mode
    if app_mode not in ("desktop", "browser"):
        return
    _session_mode = app_mode
    _maybe_send_app_started()


def _maybe_send_app_started() -> None:
    global _app_started_sent
    if _app_started_sent or _session_mode is None or not enabled():
        return
    _app_started_sent = True
    capture("app_started", {"app_mode": _session_mode})


# ---------------------------------------------------------------------------
# 采集
# ---------------------------------------------------------------------------
def _platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return "other"


def _arch() -> str:
    machine = (platform.machine() or "").lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    return "other"


def _distribution() -> str:
    """安装方式。**复用既有的唯一出处**（diagnostics.install_kind），不另写一份。

    延迟 import：diagnostics 会拉起 pool / runtime / ai_bridge，遥测模块不该
    在被 import 的那一刻付这笔账，也不该和它们绕成环。
    """
    try:
        from . import diagnostics

        kind = diagnostics.install_kind()
    except Exception:  # noqa: BLE001 — 探测失败不该影响埋点
        return "unknown"
    return kind if kind in AUTO_PROPS["distribution"]["values"] else "unknown"


def _auto_props() -> dict:
    from .. import __version__

    return {
        "app_version": __version__,
        "platform": _platform(),
        "arch": _arch(),
        "distribution": _distribution(),
    }


def capture(event: str, properties: dict | None = None) -> bool:
    """记一条事件。回 True = 进了队列（**不代表送达**）。

    这个函数**永远不抛异常、永远不阻塞**。没同意、被硬开关关掉、事件不在
    白名单、队列满——全部安静地回 False。调用点因此可以放在导出成功、
    AI 启动成功这种关键路径上而不必包 try。
    """
    try:
        # 一次性读完设置：`enabled()` 与 `install_id()` 各读一次配置文件，
        # 而这个函数挂在编辑/导出这类调用路径上——没必要为一条埋点读两遍盘。
        st = settings()
        if hard_disabled() or not _consent_is_current(st):
            return False
        props = validate(event, properties)
        ident = st["install_id"]
        if not ident:
            return False
        payload = {
            "schema_version": SCHEMA_VERSION,
            "distinct_id": ident,
            "event": event,
            "properties": {**_auto_props(), **props},
        }
        return _enqueue(payload)
    except Exception:  # noqa: BLE001 — 埋点绝不上浮
        return False


def _enqueue(payload: dict) -> bool:
    global _QUEUE, _SENDER
    with _LOCK:
        if _QUEUE is None:
            _QUEUE = queue.Queue(maxsize=QUEUE_MAX)
        q = _QUEUE
        if _SENDER is None or not _SENDER.is_alive():
            _SENDER = threading.Thread(
                target=_run_sender, args=(q,), daemon=True, name="tavotto-telemetry"
            )
            _SENDER.start()
    try:
        q.put_nowait(payload)
        return True
    except queue.Full:
        # 丢，不阻塞。代理长时间不可达时这是唯一正确的行为。
        return False


def _drop_pending() -> None:
    """关掉遥测时把还没送出去的清空——「关了之后还在发」是最坏的一种。"""
    with _LOCK:
        q = _QUEUE
    if q is None:
        return
    try:
        while True:
            q.get_nowait()
            q.task_done()
    except queue.Empty:
        pass


def _run_sender(q: "queue.Queue[dict | None]") -> None:
    while True:
        payload = q.get()
        if payload is None:  # 退出哨兵（reset_for_tests）
            q.task_done()
            return
        try:
            # 出队时再确认一次：用户可能在事件排队期间关掉了遥测
            if enabled():
                _post(payload)
        except Exception:  # noqa: BLE001 — 网络失败是常态
            pass
        finally:
            q.task_done()


def _post(payload: dict) -> None:
    """真正的投递。测试把这个函数整体替换掉，一个真实请求都不发。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    from .. import __version__

    req = urllib.request.Request(
        endpoint(),
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"{brand.PRODUCT_NAME}/{__version__}",
        },
    )
    # 每次现建 opener（代理按投递那一刻的 `HTTP(S)_PROXY` / `NO_PROXY` 现读，与 privatepython 同一张脸），
    # HTTPS 上下文来自 `tlstrust`：平台原生校验（CERT_REQUIRED + 主机名），不降级。
    ctx = tlstrust.client_context()
    opener = urllib.request.build_opener(tlstrust.https_handler(ctx))
    # 发出前紧挨着再判一次硬开关（#440）——**排在建上下文 / opener 之后**：第一次建上下文要 import
    # truststore、建 opener 要读代理，都比几个字节码长；`TAVOTTO_NO_TELEMETRY=1` 在那段时间里被设上
    # （用户关掉 / 测试 teardown），这里仍拦得住（Codex #714 P1）。`_run_sender` 出队时判的 `enabled()`
    # 要读一次盘，真正收口的是 `reset_for_tests()` 的 join。
    if hard_disabled():
        return
    try:
        with opener.open(req, timeout=NETWORK_TIMEOUT_S) as resp:
            resp.read(1024)  # 读掉响应体好让连接能复用/关闭
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # 离线、代理挂了、DNS 失败——都不是错误，是常态。**不记日志**：
        # 一个断网的用户不该在 app.log 里看到几十条遥测投递失败。证书校验失败例外（见下）。
        _note_transport_failure(exc, tlstrust.source_of(ctx))
        return


#: 本进程是否已经记过一次「遥测投递证书校验失败」（每进程一条，不刷屏）。
_tls_failure_logged = False


def _note_transport_failure(exc: BaseException, trust_source: str) -> None:
    """投递失败：**只有证书校验失败**记一条 WARNING（每进程一次），别的传输失败照旧一个字不写。

    判据沿用 `tlstrust.cert_verification_error`（与私有 Python 的 `private_python_tls` 同一口径）；
    参数按 logsafe：根异常类型与信任来源是闭集明文，OpenSSL 的 verify_code 是数，消息是自由文本
    （app.log 原样、诊断包那份哈希）。不弹界面、不影响任何产品行为——用户看不见，排障的人看得见。"""
    global _tls_failure_logged
    cert = tlstrust.cert_verification_error(exc)
    if cert is None:
        return
    with _LOCK:
        if _tls_failure_logged:
            return
        _tls_failure_logged = True
    LOG.warning(
        "遥测投递失败：证书校验失败（%s，信任来源 %s，verify_code=%s；本进程只记这一次）: %s",
        logsafe.known(type(cert).__name__, tlstrust.TRANSPORT_ERROR_NAMES),
        logsafe.known(trust_source, tlstrust.SOURCES),
        getattr(cert, "verify_code", None),
        str(cert),
    )


def flush(timeout: float = 2.0) -> bool:
    """等队列排空（**只给测试与优雅退出用**）。回 False = 超时没排完。"""
    with _LOCK:
        q = _QUEUE
    if q is None:
        return True
    done = threading.Event()

    def wait():
        q.join()
        done.set()

    threading.Thread(target=wait, daemon=True).start()
    return done.wait(timeout)


def reset_for_tests() -> None:
    """清掉进程内状态（队列、发送线程、会话标记）。仅供测试调用。

    发送线程要用哨兵**收掉**，不能只是把 `_QUEUE` 置空：那样每 reset 一次就
    留下一条永远阻塞在 `q.get()` 上的守护线程，一轮测试下来能攒几十条。

    投完哨兵还要 **join 到它退出**（#440）：`_drop_pending()` 清得掉还在队列里的，
    清不掉已经出队、正在投递的那一条。不等的话，fixture teardown 把 `_post` 与
    `TAVOTTO_NO_TELEMETRY` 换回真的之后，那一条会用真 `_post` 发到真实 endpoint——
    每个 pytest 会话漏一条 `telemetry_enabled`。有上限：投递本身有网络超时兜着。
    """
    global _QUEUE, _SENDER, _session_mode, _app_started_sent, _tls_failure_logged
    _drop_pending()
    with _LOCK:
        old, sender, _QUEUE, _SENDER = _QUEUE, _SENDER, None, None
    if old is not None:
        try:
            old.put_nowait(None)
        except queue.Full:
            pass  # 满着的队列里那条自然会被丢掉
    if sender is not None and sender is not threading.current_thread():
        sender.join(NETWORK_TIMEOUT_S + 2)
    _session_mode = None
    _app_started_sent = False
    _tls_failure_logged = False
