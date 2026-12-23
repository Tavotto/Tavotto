"""注册表的公共件：`FixTool`、会话上下文 `FixContext`、结果构造（ADR 0149 §六）。

注册表与「接法」无关：内置执行器经 `build_agent_tools` 适配成原生工具调用；CLI 经 MCP 的接法（D3）读同一张 `REGISTRY`。
工具拿到的是**注入的上下文对象**，不 import app / Flask。
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ..agent_runner.wires import ToolResult
from . import readscope

#: `observe` = 只读；`run` = 诊断子进程的 safe 保护。生产 try_run 另外逐次批准应用的真实 run 动作；
#: 开启修复会话不隐含授权真实项目写入或 native 执行。诊断子进程也不是「什么都不改」的承诺，盲区见 ADR 0149。
Tier = Literal["observe", "run", "tavotto", "listed", "user_env", "outward"]
TIERS: tuple[str, ...] = ("observe", "run", "tavotto", "listed", "user_env", "outward")

#: 修复会话（D2 创建方）默认放行的档。`tavotto` / `listed` / `user_env` / `outward` 放行 ≠ 不问：
#: 要不要问用户由各工具自己的 `ctx.ask` 把关（listed 名单内不问、user_env 一律问、outward 问：每次，或每会话第一次，由工具定）；没有 `ask` 一律按未获同意处理
FIX_SESSION_TIERS: frozenset[str] = frozenset(
    {"observe", "run", "tavotto", "listed", "user_env", "outward"}
)

#: `outward` 档里**只读**的工具：只问外面、不改环境，所以不像别的会改变执行的档那样作废「验证过」的结论 / 重置环境缓存
READ_ONLY_OUTWARD: frozenset[str] = frozenset(
    {"check_package_availability", "search_fix_references", "read_reference"}
)

#: R 修复会话（`ctx.r_runtime` 非空，ADR 0221 修订 §十二）只开放这些：读报告 / 读文件、R 工具、回滚、问与报。
#: Python 的试运行 / 装包 / 换环境 / 跑命令一律不给——它们会拿 Python 跑 `.R` 或改 Python 环境。
R_SESSION_TOOLS: frozenset[str] = frozenset(
    {
        "read_run_report",
        "read_file",
        "list_dir",
        "find_files",
        "grep_files",
        "read_logs",
        "read_r_environment",
        "run_r_selftest",
        # 第 14 期：装 R 包（每会话第一次弹卡）、记住 Rscript 与包库（每次弹卡）；两者都打快照，回滚撤销
        "install_r_packages",
        "set_r_runtime",
        # 第 15 期：清 Tavotto 自己中断安装留下的锁（每次弹卡）；没装 R 时请用户来装（清单里只认 `r_runtime`）
        "clear_r_install_lock",
        "ask_user_to_install",
        "rollback",
        "propose_fix",
        "ask_user",
        "prepare_diagnostics",
        "finish",
    }
)
#: 插件（宿主）里的 R 修复会话（ADR 0248 第 8 期）：只看环境、自检、改 Tavotto 记住的 Rscript / 包库。装包、清锁、
#: 请用户安装和只为它们服务的 `propose_fix` 都不给
R_HOST_SESSION_TOOLS: frozenset[str] = R_SESSION_TOOLS - {
    "install_r_packages",
    "clear_r_install_lock",
    "ask_user_to_install",
    "propose_fix",
    "prepare_diagnostics",
}
#: 只在 R 修复会话里出现的工具（`rtools.R_TOOLS` 的名字；`tests/test_fix_rtools.py` 对拍）
R_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "read_r_environment",
        "run_r_selftest",
        "install_r_packages",
        "set_r_runtime",
        "clear_r_install_lock",
    }
)


#: 宿主里的修复会话（ADR 0248 §五）不给的工具：`pick_file` 要弹 Tavotto 自己的系统选择框、`prepare_diagnostics` 的「发送」卡
#: 只有桌面对话框能落成真上传（宿主答「已发送」就是谎报；问题反馈留给 ADR 0248 第 11 期）、`convert_script` 的交接记录在宿主里没人接
#: （「转成可编辑」开放给宿主是第 3 期）。
HOST_WITHHELD: frozenset[str] = frozenset({"pick_file", "prepare_diagnostics", "convert_script"})


def offered(name: str, ctx) -> bool:
    """这个工具在本会话里给不给模型（与档位放行是两件事：档位管「能不能做」，这里管「这类会话用不用得上」）。"""
    if getattr(ctx, "host", False) and name in HOST_WITHHELD:
        return False
    if getattr(ctx, "r_runtime", None) is not None:
        return name in (R_HOST_SESSION_TOOLS if getattr(ctx, "host", False) else R_SESSION_TOOLS)
    return name not in R_ONLY_TOOLS


#: 这些错误码 = 「被拦」：审计里记 approved_by=blocked
BLOCKED_CODES = frozenset(
    {
        readscope.REASON_DENIED,
        readscope.REASON_OUTSIDE,
        "tier_not_allowed",
        "env_unknown",
        "needs_approval",  # 需要用户点头而没拿到（没有界面 / 用户说不 / 超时）
        "hard_blocked",  # `run_command` 的硬拦表：问也不给
        "use_install_tools",  # `run_command` 的装包 / 建环境 / 改 wheel 形状拦截（`installguard`）：这些只走 install_packages / change_python
    }
)


@dataclass
class FixContext:
    session_id: str
    project_root: Path
    #: 匿名统计 `ai_fix_session` 的内存计数 `{(工具名, 闭集结果码或 "ok"): 次数}` 与最后一次出错的 `(工具, 码)`（`engine/fixtelemetry`）；不含任何文字
    tool_tally: dict = field(default_factory=dict)
    last_error: tuple | None = None
    #: 真生效的改动（工具名，按时间；回滚清空）与 AI 第一个动手装 / 钉的包 `(规范名, 版本约束)`：同样只供匿名统计，名字过名单才出去
    fix_tools: list = field(default_factory=list)
    fix_package: tuple | None = None
    #: R 修复会话（ADR 0221 修订 §十二）：`{"rscript": 绝对路径, "library": 包库目录或 None}`，由「让 AI 修复」的请求带来、
    #: 已过 `nativeggplot.resolve_rscript` / `check_library`。非 None 时会话只开放 `R_SESSION_TOOLS`；None = Python 修复会话，看不到 R 工具
    r_runtime: dict | None = None
    #: 最近一次 R 探测算出的闭集事实（`knownissues.R_FACTS` 的子集）：装包失败时与包库现状一起认已知问题（ADR 0221 修订 §十二-10）
    r_facts: frozenset = field(default_factory=frozenset)
    #: R 探测的执行器 `(command, timeout) -> stdout 文本 | None（超时）`；None = `nativeggplot_setup._run`。测试注入假的，绝不起真 R
    r_runner: Callable[[list[str], int], str | None] | None = None
    #: 用户主目录；测试里一律给 tmp_path 假主目录，不碰真实的
    home: Path = field(default_factory=Path.home)
    #: 当前项目所用 Python 环境的前缀（可能在主目录外）
    env_prefixes: list[Path] = field(default_factory=list)
    #: 环境 id → 解释器路径。`inspect_environment` / `try_*` 只认这张表里的 id，不接受任意解释器路径
    environments: dict[str, str] = field(default_factory=dict)
    #: 当前准备会话的报告（原始 dict）；没有会话就是 None
    report: Callable[[], dict | None] | None = None
    #: 候选环境清单 `() -> [evaluate() 结果形状的 entry]`；None = 用 `userenvs.discover(project_root)`
    environment_source: Callable[[], list[dict]] | None = None
    #: 准备会话此刻在用的环境 `{"python", "source", "label"}`（含内置 runtime）；`list_environments` 把它排第一并标 `current`
    current_environment: dict | None = None
    #: 日志来源 → 文件路径；缺省 app = `data_dir()/cache/app.log`
    log_paths: dict[str, Path] = field(default_factory=dict)
    #: 被诊断的脚本（仅 diagnostic try_run 复制它去跑）
    script_path: Path | None = None
    #: `try_run` 的执行器 `(python, work_dir, script_name, mode, timeout) -> dict`；None = 内置的一次性子进程
    runner: Callable[..., dict] | None = None
    #: Application verification `(python, timeout, cancel, approve) -> dict`; never a scratch executor.
    application_runner: Callable[..., dict] | None = None
    #: Read-only fresh preparation check, used to reject stale completion evidence.
    application_check: Callable[[], dict] | None = None
    verification: dict | None = None
    #: Cwd setting changes retire workers spawned with the old cwd.
    on_workdir_changed: Callable[[], None] | None = None
    #: 弹卡并阻塞等用户点（D2b 的修复会话实现；None = 没有界面，需要用户点的一律按「未获同意」处理）。
    #: 入参 card: {"kind": "approve"|"choice"|"pick"|"send", "tool": str, "summary": str, ...}
    #: 返回 {"answer": "yes"|"no"|<选项 id>|<路径>|"sent"|"cancelled"|"timeout", ...}
    ask: Callable[[dict], dict] | None = None
    #: 修复会话的取消信号（`fixsession` 传 `s.cancel`）；耗时的执行器（换 Python 的下载 / 建环境）据此中途停下。None = 不可取消
    cancel: threading.Event | None = None
    #: 「改」组的执行器，全部可注入（测试一律用假的，绝不往真实环境装包）。None = 用应用里现有的那条路径（见 `change.py`）：
    #: 装 / 卸包 `(python, [需求串]) -> {"ok": bool, "code": str, "done": [需求串]}`
    installer: Callable[[str, list[str]], dict] | None = None
    uninstaller: Callable[[str, list[str]], dict] | None = None
    #: `pip freeze` 文本 `(python) -> str | None`：成功回文本（全新空环境成功是 `""`），问不出来（退出码非 0 / 起不来）回 `None`
    freezer: Callable[[str], str | None] | None = None
    #: 环境自检的现场复现执行器 `(python, *, probe: dict) -> dict`（`run_environment_selftest`）：返回 `worker_self_test` 的形状，
    #: 并把账本 / stderr 写进 `probe`。None = 产品同一条 `deprepair.worker_self_test`；测试注入假的，绝不起真 worker
    selftest_runner: Callable[..., dict] | None = None
    #: 另建合适版本的 Tavotto 私有环境 `({"version", "project"}) -> {"ok", "code", "message", "python"?}`；None = 缺省走 `pyversionfix`（`executors._default_python_changer`）；请求另带 `script`（项目相对，可缺）
    python_changer: Callable[[dict], dict] | None = None
    #: `convert_script` 的交接记录 `{"kind": "convert", "script": 项目相对 posix 路径, "library": 位图库}`：工具只记这一笔、不写任何文件，
    #: 会话收尾后界面把它交给「生成可编辑版本」（ADR 0143 / 0149 §七）；None = 没有交接
    handoff: dict | None = None
    #: 数据改指表被 AI 修复改了 / 回滚了 `(新状态, "added"|"restored") -> None`：应用侧据此收掉这个项目的会话、取消在跑的试运行、
    #: 告诉开着这个项目的窗口（与数据失联弹窗的端点同一串）。None = 没有应用（测试 / 无界面），规则照写
    on_input_remap_changed: Callable[[dict, str], None] | None = None
    #: 「跳过这个文件夹」的名单被 AI 修复改了 / 回滚了 `() -> None`（ADR 0154）：应用侧据此收掉这个项目的会话
    #: （`--ignore-paths` 是 spawn 时交给 worker 的）。None = 没有应用（测试 / 无界面），名单照写
    on_ignored_paths_changed: Callable[[], None] | None = None
    #: 项目的运行环境变量变了（`set_run_environment` / 回滚）：env 是 spawn 时交给 worker 的，旧会话要收掉（ADR 0221 修订 §九-2）。
    on_run_environment_changed: Callable[[], None] | None = None
    #: 登记的入口被 `fix_entry` 纠正后 `(脚本项目相对路径) -> None`：应用侧据此刷新项目（重载注册表、作废旧 worker）。None = 没有应用
    on_registry_changed: Callable[[str], None] | None = None
    #: 换运行参数 `(argv 元组) -> None`（`set_run_arguments`）：应用侧把这次修复的验证运行换到带这组参数的准备会话上。
    #: 空元组 = 不带参数。None = 没有应用（测试 / 无界面），工具如实报做不了
    on_run_arguments_changed: Callable[[tuple], None] | None = None
    #: 这次修复的验证运行此刻用的参数（会话开始时取自准备会话；`set_run_arguments` / 回滚更新）。None = 不带参数
    run_arguments: tuple | None = None
    #: 本会话里 `set_run_arguments` 是否改过参数（修好后界面据此把参数填进「运行参数」再重跑）
    run_arguments_changed: bool = False
    #: 准备会话的运行参数被用户标成敏感（密码 / 令牌）：值不进上下文、不进快照，AI 不许改（只有用户在「运行参数」里改）
    run_arguments_sensitive: bool = False
    #: 环境 id → 叠加环境（`list_environments` 登记；`select_environment` 记住环境时要带上）
    environment_overlays: dict[str, dict] = field(default_factory=dict)
    #: 本次调用的元信息：`run_tool` 每次调用前清空，工具写 `approved_by`（"user"）与 `snapshot`（快照 id），审计读它
    call_meta: dict = field(default_factory=dict)
    #: 本会话允许的档；裸构造只放行 observe（只读），修复会话用 `for_fix_session` 加上 run
    allowed_tiers: frozenset[str] = frozenset({"observe"})
    #: Reviewed (canonical name, exact version constraint) -> approval step.
    approved_installs: dict = field(default_factory=dict)
    #: 环境 id -> 本会话里经用户同意源码构建装上的规范包名（闭集：只由 `install_packages` 的 source_build 成功路径写入）。
    #: 快照把它按环境抄一份，`rollback` 撤回到「用户同意过源码构建的那个版本」时对这些包用同一套授权（不再弹卡）
    source_built: dict = field(default_factory=dict)
    #: 本会话 install_packages 成功装过 / 升过的包：环境 id → {规范化发行包名}。「刚装的包导入失败 → 试更旧的版本」提示只对它们说；
    #: 回滚后清空（环境已回到装之前，失败不再算刚装的）。只在内存
    installed_here: dict = field(default_factory=dict)
    #: `check_package_availability`（outward）：用户本会话已同意过出站查包，之后同会话不再问（ADR 0221 §三）
    package_check_approved: bool = False
    #: R 修复会话里用户已同意装 R 包（`install_r_packages` 每个会话第一次弹卡，ADR 0221 修订 §十二-2 维护者裁决的例外）
    r_install_approved: bool = False
    #: 本会话里用户已批准过的「试跑校验」卡面（`try_run` 应用路径的整句话：运行方式、工作目录、写入模式都在里面）。
    #: 同一句话不再问第二次；运行方式 / 工作目录一变，卡面就变，会再问（ADR 0239 D4-1）
    run_verification_approved: set = field(default_factory=set)
    #: R 修复会话里用户在一张「修复计划」卡上批准的范围（ADR 0239 D4-2）：`install` / `runtime` / `lock` 各一项，
    #: 只写入由 `propose_fix(r_plan=…)` 展示给用户的那几项；三个 R 工具执行时各自逐项核对并取走，核不上就走原来的单项卡
    r_plan_grant: dict = field(default_factory=dict)
    #: 同一个工具的可注入执行器（`engine.packagecheck.PackageCheckHooks`）；None = 应用里现有的真实路径。测试一律注入假的
    package_check: object | None = None
    #: `search_fix_references` / `read_reference`（outward）：用户本会话已同意过出站查资料，之后同会话不再问（ADR 0221 修订 §十-1）
    reference_lookup_approved: bool = False
    #: 已同意发出过的 (包名, 查询行)：要发的那一行变了就再问（维护者 11-30）；`read_reference` 只看上面那个总同意
    reference_lines_approved: set = field(default_factory=set)
    #: 同一组工具的可注入执行器（`engine.fixreference.LookupHooks`）；None = 真实出站。测试一律注入假的
    reference_lookup: object | None = None
    #: 本会话最近一次装包失败 `{"code", "line"}`（`line` 是安装器输出里的异常行，**未脱敏**，只在内存；出站前由
    #: `fixreference.sanitize_line` 处理）。`search_fix_references` 的 `error_code` 等于这里的 code 时取它
    last_install_failure: dict | None = None
    #: `install_system_component` / `ask_user_to_install` 的可注入执行器（`engine.syscomponents.SystemComponentHooks`：下载、签名校验、
    #: 提权启动、注册表 / 命令验证）；None = 真实路径。测试一律注入假的，绝不真的提权 / 下载 / 运行安装器（ADR 0221 §九-3）
    system_components: object | None = None
    #: 用户亲手选过的路径：真实路径 -> 选它的那一步（`pick_file` 的回答、`ask_user` 选中的选项里写着的存在的路径）。
    #: `link_data_file` 的文件模式 `chosen` 在这里就不再弹第二张卡；前缀模式影响整条规则，仍要确认
    user_chosen_paths: dict = field(default_factory=dict)
    #: 本会话持有的环境租约 `[(解释器, 租约 id)]`：`change_python` 动手前给项目当前用的受管环境那一代加租约（`envlease`），
    #: 换到新一代后 `retire_unused` 才不会删掉旧代、`rollback` 才有地方回去；会话收尾时 `release_leases()`
    leases: list = field(default_factory=list)
    #: 项目外的读取清单（供卡片详情列出）
    reads: list[dict] = field(default_factory=list)
    #: 执行追踪（ADR 0151，只观察）：`run_tool` 在它下面记 tool_call，`trace_parent` 是会话的 agent_run Span；
    #: `trace_tool_span` 是正在执行的那次调用（等用户的卡片挂在它下面）。None = 不记
    trace: object = None
    trace_parent: str | None = None
    trace_tool_span: str | None = None
    #: 本次调用里用户对卡片的决定（`user` / `denied`），只给执行追踪用；`run_tool` 读完即清
    trace_wait_decision: str | None = None
    step: int = 0
    #: 本会话里循环是否拉过一次「连续同错」的纠正提示（`FixToolset.on_loop_nudge` 置位；修复会话统计读它）
    loop_nudged: bool = False
    #: 本会话里真正尝试过的改动次数（会改变执行的档、且没被策略挡下；`prepare_diagnostics` 的闸门读它）
    changes_attempted: int = 0
    #: 试运行记录（ADR 0197 第 1 层）：每次应用试运行一条 `{n, before, after, hint, changes}`，只有形状码与工具名，没有内容
    attempts: list = field(default_factory=list)
    #: 上一次试运行之后真做过的改动（工具名），下一次试运行把它们记进那一条
    changes_since_try: list = field(default_factory=list)
    #: 修复经过的内容（ADR 0197 第 4 条，维护者 11-19 裁决「总是收，脱敏后」）：每次工具调用返回给模型的文字（已过 `scrub`）
    #: 的有界尾部，**只在内存**——不落盘（ADR 0149 §六 3），会话还在时诊断包才取得到
    transcript: list = field(default_factory=list)
    #: 本会话真做成的改动（种类, 真实参数）——会话以「修好」收尾时交给 `engine/fixmemory` 记在本机（ADR 0197 第 3 层·在线）。
    #: 只在内存；记不记、记什么由 fixmemory 决定（敏感参数不记、像凭据的变量不记值）
    fixes_made: list = field(default_factory=list)
    #: 本会话启动脚本里认出过的凭据值：与 `fixes_made` 分开累积，被覆盖 / 回滚的改动丢了它们也还在（Codex #2100 P1），
    #: 记住做法时其余字段照它抹。只在内存
    fix_secrets: set = field(default_factory=set)
    #: 本会话有哪一版启动脚本碰过凭据（`fixmemory.launcher_is_risky`）：碰过就不记运行参数与数据路径，覆盖 / 回滚后也不撤
    fix_risky: bool = False
    #: 会话开始时报告里的失败形状（`hints.shape_of_report`）：改动之后报告会被重置成「还没跑」，第一次试运行前读不到形状，
    #: 试运行记录与「记住修好的做法」就以它为准（评测 11-23：设好参数再试运行，失败类型读成空，做法一条都没记）
    first_shape: str = ""
    #: 界面语言（前端 `i18n.language`，可空）：已知问题等给用户看的句子按它选中 / 英文（ADR 0221 §二）
    locale: str = ""
    case_insensitive: bool | None = None
    extra_deny: list[Path] | None = None
    #: 宿主里的修复会话（ADR 0248）：`host=True` 时不给 `pick_file` / `prepare_diagnostics` / `convert_script`（`offered`）。
    #: 读取范围：宿主会话（Desk 卡 c-72ead3ca20）与桌面修复会话（`/api/ai/fix`、`/api/ai/fix/r`，Desk 卡 c-f13704c3c3）不限，CLI 会话保持原样
    host: bool = False
    #: 读取范围不限（只留凭据硬拦），见 `ReadScope(unrestricted=…)`：宿主会话与桌面修复会话设，CLI 不设
    read_unrestricted: bool = False
    #: 宿主里这一次调用已被用户点过头（`fixhost` 的两步确认：预览过同一份工具 + 参数）；只在 `call_tool` 那一次调用里为真，
    #: `fixhost` 的 `ask` 据此对「批准」类卡片答 yes，其余一律不替用户答
    host_confirmed: bool = False
    #: 等别的进程装完环境时给界面报进度（`envfilelock`）：`fixsession` 接到会话活动上；None = 不报。参数是要显示的文字，空串 = 不再等
    on_wait: Callable[[str], None] | None = None

    def __post_init__(self) -> None:
        self.project_root = Path(self.project_root)
        self.home = Path(self.home)
        self.scope = readscope.ReadScope(
            home=self.home,
            project_root=self.project_root,
            env_prefixes=self.env_prefixes,
            extra_deny=self.extra_deny,
            case_insensitive=self.case_insensitive,
            unrestricted=self.read_unrestricted,
        )

    @classmethod
    def for_fix_session(cls, session_id: str, project_root: Path, **kw) -> FixContext:
        """修复会话的构造帮手：放行 `FIX_SESSION_TIERS`（需要用户点头的动作由各工具经 `ctx.ask` 把关）；其余字段同构造。"""
        kw.setdefault("allowed_tiers", FIX_SESSION_TIERS)
        return cls(session_id=session_id, project_root=project_root, **kw)

    def release_leases(self, only: list[tuple[str, str]] | None = None) -> None:
        """释放本会话的环境租约（幂等）。不带参数 = 全部，会话任何一种收尾（finish / 取消 / 失败 / 自动取消）都要调；
        `only` = 只放这几条（一次换代失败时撤销它自己新加的，此前成功换代保留的不动）。"""
        from .. import envlease

        if only is None:
            leases, self.leases = self.leases, []
        else:
            leases = [x for x in only if x in self.leases]
            self.leases = [x for x in self.leases if x not in leases]
        for python, owner in leases:
            envlease.release_retain(python, owner)
        if only is None:
            # 会话收尾（结束 / 取消 / 失败）：自检没过留下的候选代一并清掉（ADR 0221 §四，清理走现有的旧代清理）
            from .. import deprepair

            deprepair.discard_candidates(f"fix:{self.session_id}")

    def python_of(self, env_id: object) -> str | None:
        return self.environments.get(env_id) if isinstance(env_id, str) else None

    def note_read(self, resolved: readscope.Resolved, tool: str) -> None:
        """项目外的读取才记；项目内不记。"""
        if resolved.in_project:
            return
        self.reads.append({"tool": tool, "path": resolved.real, "step": self.step})


@dataclass(frozen=True)
class FixTool:
    name: str
    description: str
    schema: dict
    handler: Callable[[FixContext, dict], ToolResult]
    tier: Tier = "observe"
    waits_for_user: bool = False


#: 「空值 = 没传」的例外：这些工具的这些可选参数里，显式的空值有独立含义，不能当没传。
#: `set_run_environment` 的 `set` / `path_prepend` / `dll_dirs`：「给出的字段整个替换该字段，没给的不动」，
#: 所以 `[]` 是「把这一项清空」（见 `change.set_run_environment`），而不是没传。
EMPTY_IS_A_VALUE: dict[str, frozenset[str]] = {
    "set_run_environment": frozenset({"set", "path_prepend", "dll_dirs"}),
}


def _is_empty_value(value: object) -> bool:
    return (
        value is None
        or (isinstance(value, str) and not value.strip())
        or (isinstance(value, (list, dict)) and not value)
    )


def drop_empty_optionals(tool: FixTool, args: dict) -> dict:
    """可选参数传了空值（`null` / `""` / `[]` / `{}`）一律按没传处理（评测 2026-12-01：模型常给可选项填空值，
    `install_packages(allow_source_build=[])` 被逐次拒成 `bad_arguments` 直至 `tool_error_loop`）。
    必填键不动（空的必填值要走工具自己的校验）；`0` / `false` 不算空。返回新 dict，不改入参。"""
    required = set(tool.schema.get("required") or ())
    keep = EMPTY_IS_A_VALUE.get(tool.name, frozenset())
    return {k: v for k, v in args.items() if k in required or k in keep or not _is_empty_value(v)}


def ok(text: str, summary: str = "", *, compact: str | None = None) -> ToolResult:
    return ToolResult("", "", readscope.scrub(text), summary=summary, compact=compact)


def err(code: str, message: str) -> ToolResult:
    return ToolResult("", "", message, is_error=True, code=code, summary=f"error: {code}")


def obj(props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
        "additionalProperties": False,
    }


def resolve_or_error(ctx: FixContext, raw: object, tool: str) -> readscope.Resolved | ToolResult:
    r = ctx.scope.check(raw)
    if r.ok:
        ctx.note_read(r, tool)
        return r
    msg = {
        readscope.REASON_DENIED: "That location holds credentials or private browser data and cannot be read.",
        readscope.REASON_OUTSIDE: "That path is outside the folders you may read (your home folder, "
        "the project, and the Python environment in use).",
        readscope.REASON_BAD_PATH: "`path` must be a non-empty string.",
    }[r.reason]
    return err(r.reason, msg)


def home_relative(ctx: FixContext, real: str) -> str:
    """给模型看的路径：主目录下的写成 `~/…`（少带一层本机用户名）。"""
    home = os.path.realpath(ctx.home)
    if real == home or real.startswith(home + os.sep):
        return "~" + real[len(home) :].replace(os.sep, "/")
    return real.replace(os.sep, "/")


def shadow_note(
    ctx: FixContext,
    text: str | None,
    *,
    project_on_path: bool = True,
    roots: list[Path] | None = None,
) -> str:
    """错误文本里若是「项目内同名包遮蔽」（`importshadow`），回一段说明（以换行开头）；不是回空串。
    候选根 = 脚本所在目录（先于 site-packages）+ 项目根（之后）；只读文件系统，不执行任何用户代码。"""
    from .. import importshadow

    late: list[Path] = []
    if roots is None:
        # 与 worker 的导入顺序一致（`worker._put_project_on_path`）：脚本目录在 sys.path[0]，先于 site-packages；
        # 项目根追加在末尾，已装的同名包优先——只有进程真的加载过它（traceback 帧）才算遮蔽
        roots = []
        if ctx.script_path is not None:
            roots.append(Path(ctx.script_path).parent)
        late.append(ctx.project_root)
    try:
        fact = importshadow.detect(text, roots, project_on_path=project_on_path, late_roots=late)
    except Exception:  # noqa: BLE001 - 说明是锦上添花，判不出不能让工具失败
        return ""
    return f"\nproject_package_shadow: {fact['note']}" if fact else ""
