"""内置 AI「Tavotto Agent」的**引擎侧客户端**（ADR 0200 §四 / §八 / §十一，功能键 `hosted-ai`）：买了高级版的用户不用自己申请模型 Key，
AI 请求经我们的网关（`ai.tavotto.cn`）转给上游模型。网关与账本在 `Tavotto/infra`；契约唯一出处是 ADR 0200 §四之一 A，本模块只做客户端那半：

* **开任务**：`open_task(kind)` 带授权令牌 + 设备签名（`op = "ai_task"`，签名规则同 `license.py`，复用它的签名器）POST `/v1/task`，
  换回一张**任务通行证**（`tvk_task_…`，30 分钟无请求失效、只能花这一个任务的 `ceiling`）与这个任务的上限（轮数 / 总 token / 单次输出）。
  之后这个任务里的每个模型请求，内置执行器照常发（Anthropic Messages 线路，`wires.post_json` 不改），通行证当 API key、模型名固定 `tavotto-auto`。
* **关任务**：任务结束时 `close_task`（`Lease.close()`，幂等、尽力而为）；不调则网关 30 分钟空闲后自动关闭。
* **一条虚拟连接**：`PROVIDER_ID = "tavotto-agent"`。只在 `available()` 时出现在连接列表，**永不写进 config.json、没有用户 Key**；
  功能代码里没有任何 `has()` 判断（ADR 0200 §一）——判断只在这里（`available()`）。选了自己的 Key / 订阅登录的人完全不经过本模块。
* **失败不卡人**（§八）：额度用完 / 每日上限 / 未授权 / 熔断 / 网络不通，一律是一个 `HostedError`（闭集 `FAILURES` + 可选 `retry_at`），
  由调用方落成「改用我自己的 key」/「X 号再试」两条路的安静结果；任务中途超上限走现有的预算用完结局（`agent_runner.loop`，不是新错误）。

目的地由代码钉死（同 `license.py`）：`HOSTED_HOSTS = {ai.tavotto.cn}`；`TAVOTTO_HOSTED_AI_ENDPOINT` 设了就必须合规（或回环开发模式
`TAVOTTO_DIAG_DEV_LOOPBACK=1`），不合规整个功能关闭、**不回退内置端点**；`TAVOTTO_NO_HOSTED_AI=1` 整个功能不出现、不联网；
`PRODUCTION_LIVE = False` 时没设端点 = 入口不出现、零网络。控制面出站（开 / 关任务）只经 `diagsend._send`；网关地址只取自解析后的 `Target`。

**秘密不落地**：任务通行证只在内存里（`TaskGrant.task_token` 不进 `repr`），不写盘、不进日志 / 事件 / 诊断包；日志模板是字面量，参数只有闭集里的任务类型与结果码。

纯标准库，Flask 父进程 import 链上的模块。
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field

from . import brand

LOG = logging.getLogger("tavotto.hosted_ai")

_impl = None  # 联网实现（`hosted_gateway`，入口层 import 它时登记进来）


def register(impl) -> None:
    """`hosted_gateway` 在被 import 时调用：登记联网实现。本模块是叶子，不 import 它（见 `hosted_gateway` 模块头）。"""
    global _impl
    _impl = impl


# ---------------------------------------------------------------------------
# 开关与端点
# ---------------------------------------------------------------------------
ENV_HARD_OFF = "TAVOTTO_NO_HOSTED_AI"
ENV_ENDPOINT = "TAVOTTO_HOSTED_AI_ENDPOINT"
HOSTED_HOSTS: frozenset[str] = frozenset({"ai.tavotto.cn"})
PRODUCTION_ENDPOINT = "https://ai.tavotto.cn"
#: 网关是否已在正式模式部署并验通（ADR 0200 §十一）。False 时只有显式设了 `TAVOTTO_HOSTED_AI_ENDPOINT`（开发 / 验收）才可用，
#: 正式安装里「Tavotto Agent」连接不出现、零网络。2026-12-05 维护者当面同意随 1.0 打开；仍要有效的 `hosted-ai` 授权才会出现，
#: 逃生口 `TAVOTTO_NO_HOSTED_AI=1` 不变。
PRODUCTION_LIVE = True

FEATURE = "hosted-ai"
#: 虚拟连接的 provider id（保留：`ai_providers._clean` 不许用户的连接占它）与网关认的固定型号名
PROVIDER_ID = "tavotto-agent"
MODEL = "tavotto-auto"
#: 任务类型闭集（ADR 0200 §一 / §四之一 A1）
KINDS: tuple[str, ...] = ("figure_edit", "fix", "data_roles", "convert", "data_prepare")

#: 失败码闭集：网关的错误码（§四之一 A1）+ 客户端自己判的 `network`（连不上）/ `disabled`（功能没开）。
#: 值 = 用户**稍后**再点一次有没有可能成功（false = 要换办法：用自己的 Key）。
FAILURES: dict[str, bool] = {
    "quota_exhausted": True,
    "daily_limit": True,
    "not_entitled": False,
    "kind_disabled": True,
    "paused": True,
    "rate_limited": True,
    "network": True,
    "server": True,
    "client_error": False,
    "disabled": False,
}
LOG_RESULTS = frozenset(FAILURES) | {"ok"}

API_TIMEOUT_S = 15
CLOSE_TIMEOUT_S = 5
API_MAX_BYTES = 64 * 1024
#: 网关回的数不信任：夹在合理范围里（防坏回复把引擎的上限撑成无限）
_LIMIT_CAPS = {"max_turns": 200, "max_total_tokens": 5_000_000, "max_output_tokens": 65_536}
_TOKEN_RE = re.compile(
    r"[\x21-\x7e]{8,512}"
)  # 通行证：可打印 ASCII、无空白（会进 HTTP 头与环境变量）
_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_UA = "Tavotto-hosted-ai-client/1"
_MAX_RETRY_AHEAD_MS = 400 * 86_400_000


class HostedError(Exception):
    """开任务失败：`code` 是 `FAILURES` 的键；`retry_at` = 额度恢复 / 可再试的时刻（UTC 毫秒），网关没给 = None。"""

    def __init__(self, code: str, retry_at: int | None = None) -> None:
        super().__init__(code)
        self.code = code if code in FAILURES else "client_error"
        self.retry_at = retry_at

    def public(self) -> dict:
        """给界面的形状（只有闭集码与时刻，没有任何文字）。"""
        return {"reason": self.code, "retry_at": self.retry_at}


def label() -> str:
    """连接的显示名：由品牌常量拼出，不手写产品名（ADR 0200 §一）。"""
    return f"{brand.PRODUCT_NAME} Agent"


# ---------------------------------------------------------------------------
# 虚拟连接（provider 记录的形状；只在内存里）
# ---------------------------------------------------------------------------
def is_hosted(rec: object) -> bool:
    """这条 provider 记录是不是 Tavotto Agent 的虚拟连接（含已换上任务通行证的那份）。"""
    return isinstance(rec, dict) and rec.get("hosted") is True and rec.get("id") == PROVIDER_ID


def conn_of(rec: dict) -> dict | None:
    """虚拟连接记录 → `builtin_conn` 形状（`ai_providers.builtin_conn` 在认出它时调用）。未开任务的（没有通行证）= 占位：
    调用方真要发请求前必须先 `lease()`（`api_key` 为空，发出去只会得到 `auth`）。地址不合规 = None。"""
    if not is_hosted(rec):
        return None
    from .agent_runner.wires import check_base_url

    base = str(rec.get("base_url") or "")
    if check_base_url(base) is not None:
        return None
    conn = {
        "wire": "anthropic",
        "base_url": base,
        "api_key": str(rec.get("api_key") or ""),
        "model": MODEL,  # 型号固定：网关按配置换成上游模型，请求里写别的也没有意义
        "auth": "key",
        "provider_id": PROVIDER_ID,
        "hosted": True,
    }
    lim = rec.get("hosted_limits")
    if isinstance(lim, dict):
        conn["limits"] = {k: int(lim[k]) for k in _LIMIT_CAPS if isinstance(lim.get(k), int)}
    return conn


def needs_task(conn: object) -> bool:
    """这条连接是不是「还没开任务」的占位（没有通行证的 Tavotto Agent 连接）。"""
    return isinstance(conn, dict) and conn.get("hosted") is True and not conn.get("api_key")


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TaskLimits:
    max_turns: int
    max_total_tokens: int
    max_output_tokens: int

    def as_dict(self) -> dict:
        return {
            "max_turns": self.max_turns,
            "max_total_tokens": self.max_total_tokens,
            "max_output_tokens": self.max_output_tokens,
        }


@dataclass(frozen=True)
class TaskGrant:
    """网关放行的一个任务。`task_token` 不进 `repr`（日志 / 断言失败信息里不会出现）。"""

    task_id: str
    task_token: str = field(repr=False)
    ceiling_micro: int
    limits: TaskLimits
    remaining: float | None
    base_url: str
    expires_idle_ms: int = 1_800_000
    model: str = MODEL
    #: 网关给这次调用的请求预算（人民币微元；ADR 0243 §五）。缺省 / 旧网关没有 = 0（调用方据此不设上限）
    request_budget_micro: int = 0
    #: 网关让客户端暂停提问回答的结构块（ADR 0245「看护」：每周评测连续两周超线、维护者批准后下发 `"answer_blocks": "off"`）。缺省 / 旧网关 = False
    answer_blocks_off: bool = False


class Lease:
    """一次内置 AI 任务的持有者：成功 = 有 `grant`，失败 = 有 `error`（二者必有其一）。`close()` 幂等、线程安全、永不抛。
    调用方在任务**结束的每一条路**上都要关（成功 / 失败 / 取消 / 超时 / 没起来就退出）。"""

    def __init__(self, kind: str, grant: TaskGrant | None = None, error: HostedError | None = None):
        self.kind = kind
        self.grant = grant
        self.error = error
        self._closed = False
        self._lock = threading.Lock()

    @property
    def ok(self) -> bool:
        return self.grant is not None

    def limits(self) -> TaskLimits | None:
        return self.grant.limits if self.grant else None

    def record(self) -> dict | None:
        """换上任务通行证的 provider 记录（普通 Key 连接的形状 + `hosted` 标记与上限）；开任务失败 = None。**含通行证，只给 spawn 注入用。**"""
        g = self.grant
        if g is None:
            return None
        return {
            "id": PROVIDER_ID,
            "label": label(),
            "agent": "claude",
            "base_url": g.base_url,
            "api_key": g.task_token,
            "models": [],
            "default_model": "",
            "protocol": "anthropic",
            "hosted": True,
            "hosted_limits": g.limits.as_dict(),
        }

    def conn(self) -> dict | None:
        """`builtin_conn` 形状的连接（带通行证与上限，`HttpModel` / `fixsession.build_model` 用）。"""
        rec = self.record()
        return conn_of(rec) if rec else None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self.grant is not None:
            close_task(self.grant)


def lease(kind: str) -> Lease:
    """开任务并包成 `Lease`；**永不抛**（失败落在 `lease.error`）。"""
    try:
        return Lease(kind, grant=open_task(kind))
    except HostedError as err:
        return Lease(kind, error=err)


def structured_reason(err: HostedError | None) -> str:
    """开任务失败码 → 单轮结构化调用（`ai_structured.REASONS`）的结局码：额度类 `quota`、未授权 / 客户端错 `auth`、其余（熔断 / 网络 / 网关故障）`transport`。
    调用方（数据出图）本来就静默退回规则结果，这里只是把原因归进已有的闭集。"""
    if err is None:
        return "transport"
    if err.code in ("quota_exhausted", "daily_limit", "kind_disabled"):
        return "quota"
    if err.code in ("not_entitled", "client_error", "disabled"):
        return "auth"
    return "transport"


# ---------------------------------------------------------------------------
# 委托给联网实现（没登记 = 功能不可用、零网络）
# ---------------------------------------------------------------------------
def resolve_target():
    """此刻允许连的网关（`diagsend.Target`）；没有 = None。"""
    return _impl.resolve_target() if _impl is not None else None


def available() -> bool:
    """「Tavotto Agent」连接此刻出不出现（本机判断、不联网、永不抛）。"""
    try:
        return bool(_impl is not None and _impl.available())
    except Exception:  # noqa: BLE001
        return False


def upsell() -> bool:
    """连接列表里要不要给一行「开通 Pro 以启用」（本机判断、不联网、永不抛）：网关与授权入口都开着、但本机没有 `hosted-ai` 授权。
    它**不是连接**：只给界面画一行，没有连接记录、不进路由、不参与任何自动挑选（ADR 0200 §一 修订）。"""
    try:
        return bool(_impl is not None and _impl.upsell())
    except Exception:  # noqa: BLE001
        return False


def virtual_record() -> dict | None:
    """尚未开任务的虚拟连接记录；不可用 = None。"""
    return _impl.virtual_record() if _impl is not None else None


def open_task(kind: str) -> TaskGrant:
    """开一个网关任务；失败一律抛 `HostedError`（没有联网实现 = `disabled`）。"""
    if _impl is None:
        raise HostedError("disabled")
    grant = _impl.open_task(kind)
    if kind == "figure_edit":
        note_request_budget(grant.request_budget_micro)
        note_answer_blocks_off(grant.answer_blocks_off)
    return grant


# 自动接力是否已由服务器打开（ADR 0243 §五 18）：只记「最近一次成功开的改图任务（`figure_edit`）」网关下发的请求预算；
# 别的任务类型、开任务失败都不改它。没记到过 = 关（进程刚启动、还没开过内置 AI 的改图任务时按关处理，行为与今天一致）
_request_budget_lock = threading.Lock()
_last_request_budget = 0


def note_request_budget(micro: object) -> None:
    global _last_request_budget
    with _request_budget_lock:
        _last_request_budget = (
            micro if isinstance(micro, int) and not isinstance(micro, bool) and micro > 0 else 0
        )


def relay_open() -> bool:
    """网关最近一次给改图任务的请求预算 > 0（接力打开）。只看服务器给的值，不联网。"""
    with _request_budget_lock:
        return _last_request_budget > 0


# 结构块暂停（ADR 0245「看护」）：同上，只记最近一次成功开的改图任务网关下发的值；没记到过 = 不暂停（与今天一致）。
# 只影响用内置 AI 的人：自己填 API 的连接不开网关任务，永远收不到这个值
_answer_blocks_lock = threading.Lock()
_answer_blocks_off = False


def note_answer_blocks_off(off: object) -> None:
    global _answer_blocks_off
    with _answer_blocks_lock:
        _answer_blocks_off = off is True


def answer_blocks_paused() -> bool:
    """网关最近一次给改图任务的回包说暂停结构块。只看服务器给的值，不联网。"""
    with _answer_blocks_lock:
        return _answer_blocks_off


def close_task(grant: TaskGrant) -> None:
    """通知网关任务结束；尽力而为、永不抛。"""
    if _impl is not None:
        _impl.close_task(grant)
