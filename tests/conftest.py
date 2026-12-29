"""测试跑在 .venv（flask+pymupdf，无 matplotlib）。

需要科学栈的用例（worker round-trip）自行 spawn worker 解释器子进程，
本进程始终保持与 Flask 父进程相同的依赖边界。
"""

import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

import pytest

from support import (
    hang_watchdog as _hang,
    product_timers as _product_timers,
    render_children as _render_children,
    shard as _shard,
    system_fonts_shim as _system_fonts_shim,
    system_use as _system_use,
)

# 模块级设置：app / engine 的路径常量在 import 时求值，必须先于用例模块被
# import 就位，否则测试会写到真实的用户数据目录。单个用例仍各自 monkeypatch
# 具体常量，这里只是兜底护栏。
_DATA_DIR = tempfile.mkdtemp(prefix="tavotto-data-")
# **无条件**覆盖，不用 setdefault：开发者 / 会话自己 export 过 TAVOTTO_DATA_DIR（指向日常数据）时，
# setdefault 会让整个会话写进那份真实数据（#2869）。与下面的 TAVOTTO_CONFIG_DIR 同一道理。
os.environ["TAVOTTO_DATA_DIR"] = _DATA_DIR

# 用户配置同理，而且**必须在 collection 之前**：`_isolated_user_config` 是 fixture，
# 管不到 collection 时求值的模块级常量——`WORKER_PY = pool.find_worker_python()`
# （test_mcp_normalize / test_compat_capture_parity / support.nativekit / support.bridgekit）
# 在那一刻读的若是开发机真实配置里的 `worker_python`，而用例里 `reset_worker_python()`
# 之后产品在隔离配置下重选了别的解释器，「参考侧」与「产品侧」就出自两个解释器：
# 像素 / 描述符对比恒红、stdout 里带上别人的路径（#452、#483）。主语是「哪个时刻」：
# collection 期与用例期读到的必须是**同一份**（空的）用户配置。
_CONFIG_DIR = tempfile.mkdtemp(prefix="tavotto-config-")
# **无条件**覆盖，不用 setdefault：开发者自己 export 过 TAVOTTO_CONFIG_DIR（指向
# 日常配置）时，setdefault 会让 collection 期仍读那份，而用例期的 fixture 又换成
# 临时目录——两个时刻又不是同一份了。
os.environ["TAVOTTO_CONFIG_DIR"] = _CONFIG_DIR

# 渲染控制面**默认走 Python 池**。开发机上 `cargo build` 之后
# `workerd/target/debug/tavotto-workerd` 就在那儿，pool 会自动认出来——
# 那样整套既有用例会在不知不觉间换一条控制面跑，「Python 实现是参考实现」
# 这件事就没人看着了。走 workerd 的用例自己把这个变量改掉（见
# tests/test_workerd_pool.py 的 workerd_enabled fixture）。
os.environ.setdefault("TAVOTTO_WORKERD", "0")

# 跑前的门里「找用户自己的 Python 并自动改用」（ADR 0079）**默认关**：开着的话每条走到真门的用例
# 都会去问这台机器的登录 shell、体检它的系统 Python，而某台 CI 机器上的 Python 碰巧装了用例要的包，
# 门就会自动改用——用例结果随机器而变。测这件事的用例自己打开（tests/test_user_environments.py）。
os.environ.setdefault("TAVOTTO_USER_ENV_DISCOVERY", "0")

# 匿名遥测在测试里**硬关**。用 setdefault 之外还要真的钉住：这不是「默认值」
# 那一类偏好，而是「测试进程绝不产生真实的 PostHog 事件」这条硬约束——
# 开发机上的用户配置里很可能已经同意过遥测（那是同一个 config.json），
# 而上面的 TAVOTTO_CONFIG_DIR 是 setdefault——外面已经设了就沿用外面那份。
# 遥测自己的用例把它摘掉并替换掉传输层（tests/test_telemetry.py）。
os.environ["TAVOTTO_NO_TELEMETRY"] = "1"

# 远程期刊目录（ADR 0155 §10）同样硬关：测试进程绝不连 tavotto.cn / tavotto.com、也不签发设备令牌。
# `TAVOTTO_NO_TELEMETRY` 不代管它（与 updater 同一先例），所以单独钉；期刊远程用例（tests/test_journal_remote.py）自己摘掉并注入假服务器。
os.environ["TAVOTTO_NO_JOURNAL_SYNC"] = "1"
# 线上内容（`engine/onlinecontent`）同理；它自己的用例摘掉并注入假服务器
os.environ["TAVOTTO_NO_ONLINE_CONTENT"] = "1"

# 「发送问题反馈」（ADR 0118）发行版默认开启入口、内置生产端点 `https://tavotto.cn`（G-DIAG 开放，2026-10-13）。
# 测试进程同样**硬关**：没设任何开关的 pytest 进程里 `diagsend.enabled()` 为 False，不可能误连生产。
# 诊断发送自己的用例（tests/test_diag_send*.py）在 fixture 里摘掉它，再用下面的会话级探针兜底。
os.environ["TAVOTTO_NO_DIAG_UPLOAD"] = "1"

# 「联系作者」（ADR 0145）同理：线路是内置的两个生产主机，测试进程里硬关；它的用例（tests/test_contact_send*.py）自己摘掉
# 开关并指向回环模拟端，生产主机由下面的会话级探针兜底。
os.environ["TAVOTTO_NO_CONTACT"] = "1"

# 打开 Origin 工程默认关（1.1.0）；它的用例照跑，关着时的样子由 test_origin_switch.py 看护。
os.environ["TAVOTTO_ORIGIN_PROJECTS"] = "1"

# 「外部审阅」（ADR 0187）同理：内置端点是生产主机 review.tavotto.cn，测试进程里硬关；它的用例（tests/test_review*.py）自己摘掉
# 开关并指向回环模拟端，生产主机由下面的会话级探针兜底。
os.environ["TAVOTTO_NO_REVIEW_SHARE"] = "1"

# 「高级版授权」（ADR 0193）同理：内置端点是生产主机 license.tavotto.cn（1.0 起 `PRODUCTION_LIVE = True`），测试进程里硬关；
# 它的用例（tests/test_license*.py）自己摘掉开关并打桩 `diagsend._send`，生产主机由下面的会话级探针兜底。
os.environ["TAVOTTO_NO_LICENSE"] = "1"

# 「内置 AI / Tavotto Agent」（ADR 0200）同理：内置端点是生产主机 ai.tavotto.cn（且 `PRODUCTION_LIVE = False`），测试进程里硬关；
# 它的用例（tests/test_hosted_ai*.py）自己摘掉开关并指向回环假网关，生产主机由下面的会话级探针兜底。
os.environ["TAVOTTO_NO_HOSTED_AI"] = "1"

# macOS：出图子进程共用一份 `system_profiler SPFontsDataType` 输出。每个用例给子进程的新
# `MPLCONFIGDIR` 都会让 matplotlib 重建字体缓存，而重建的开销几乎全在这一条命令上（单次约 12 s
# CPU）；同样必须在 collection 之前就位，模块级 spawn 的子进程也要继承到。原理与边界见模块文档。
_SYSTEM_FONTS_SHIM_DIR = _system_fonts_shim.install()

# ---------------------------------------------------------------------------
# 会话级零网络断言：遥测 endpoint 一次都不许被真的请求（#440）
# ---------------------------------------------------------------------------
# 上面那条硬开关管的是「同意判定」，管不到**判定之后**：发送线程在出队时判过
# `enabled()`，随后某条用例的 teardown 把 `_post` 与 `TAVOTTO_NO_TELEMETRY` 换回真的，
# 那一条就以真 `_post` 发到 PostHog——#440 里 249 个「source」幻影安装全是这么来的。
#
# 判据的主语：**这个 pytest 进程**里、**任何线程**、**整个会话任何时刻**（含用例之间与
# 收集期），经 `urllib.request.OpenerDirector.open` 请求了**遥测 endpoint 那台主机**。探针在
# conftest import 时就装上（早于任何用例模块与 tavotto 的 import），命中就记下线程与当时的用例并
# **拒绝发出**，会话结束时有记录就判红。
#
# 为什么截 `OpenerDirector.open` 而不是 `urlopen`（2026-09-28 起）：遥测投递改成每次现建的
# `build_opener(tlstrust.https_handler(ctx)).open(...)`（平台原生证书校验）——只截模块级 `urlopen`
# 的话探针当场变空。`urlopen` 本身也是 `build_opener().open(...)`，两条路都经过这一个方法。
#
# 前提与盲点（写在明处）：`engine/telemetry.py` 纯标准库，传输只经 urllib 的 opener。哪天遥测换了
# 传输（http.client 直连、自己的 socket），这道探针就量不到了，要跟着改。用例自己 monkeypatch
# `OpenerDirector.open` 期间调用走的是它的替身，也不经过这里；undo 之后回到探针。
_REAL_OPENER_OPEN = urllib.request.OpenerDirector.open
#: 命中记录：`线程名 | 当时的用例 | URL`。为空 = 本会话一次都没请求过遥测 endpoint。
_TELEMETRY_LEAKS: list[str] = []
#: 同一探针对**生产诊断接收端**（`diagsend.PRODUCTION_ENDPOINT` 的主机）的命中记录；为空 = 一次都没请求过。
_DIAG_LEAKS: list[str] = []


def _refuse_telemetry_open(self, fullurl, *args, **kwargs):
    from tavotto.engine.contactsend import CONTACT_HOSTS  # 地址唯一出处；调用时才 import
    from tavotto.engine.diagsend import PRODUCTION_ENDPOINT  # 地址唯一出处；调用时才 import
    from tavotto.engine.hosted_ai import HOSTED_HOSTS  # 地址唯一出处；调用时才 import
    from tavotto.engine.license import LICENSE_HOSTS  # 地址唯一出处；调用时才 import
    from tavotto.engine.reviewshare import (
        REVIEW_LINE_HOSTS,
    )  # 地址唯一出处（cn + 海外两条线路）；调用时才 import
    from tavotto.engine.telemetry import DEFAULT_ENDPOINT  # 地址唯一出处；调用时才 import

    target = fullurl.full_url if isinstance(fullurl, urllib.request.Request) else str(fullurl)
    if urllib.parse.urlsplit(target).hostname in {
        urllib.parse.urlsplit(PRODUCTION_ENDPOINT).hostname,
        *CONTACT_HOSTS,
        *(h for hosts in REVIEW_LINE_HOSTS.values() for h in hosts),
        *LICENSE_HOSTS,
        *HOSTED_HOSTS,
    }:
        current = os.environ.get("PYTEST_CURRENT_TEST", "（不在任何用例里）")
        _DIAG_LEAKS.append(f"{threading.current_thread().name} | {current} | {target}")
        raise urllib.error.URLError("测试进程不许请求生产诊断接收端（tests/conftest.py，ADR 0118）")
    if urllib.parse.urlsplit(target).hostname == urllib.parse.urlsplit(DEFAULT_ENDPOINT).hostname:
        current = os.environ.get("PYTEST_CURRENT_TEST", "（不在任何用例里）")
        _TELEMETRY_LEAKS.append(f"{threading.current_thread().name} | {current} | {target}")
        raise urllib.error.URLError("测试进程不许请求真实遥测 endpoint（tests/conftest.py，#440）")
    return _REAL_OPENER_OPEN(self, fullurl, *args, **kwargs)


urllib.request.OpenerDirector.open = _refuse_telemetry_open


def _fail_session_on_telemetry_leaks(session) -> None:
    """会话结束：本进程请求过遥测 endpoint 就判红（#440 的零网络断言）。

    由下面的 `pytest_sessionfinish` 调用（一个 conftest 里同名钩子只能有一个）。
    判之前先把还活着的发送线程收掉（`reset_for_tests()` 会 join 它）：一条在飞的
    投递若要漏，就让它在判定之前漏进探针，而不是在判定之后。
    """
    telemetry = sys.modules.get("tavotto.engine.telemetry")
    if telemetry is not None:
        telemetry.reset_for_tests()
    if _DIAG_LEAKS:
        _write_report_to_stderr(
            f"\n本会话请求了 {len(_DIAG_LEAKS)} 次生产诊断接收端（已拦下，未发出；线程 | 当时的用例 | URL）：\n"
            + "\n".join(f"  - {line}" for line in _DIAG_LEAKS)
            + "\n\n测试进程绝不上传真实诊断包：诊断发送用例必须指向回环模拟端（tests/support/diag_fakes.py）。\n"
        )
        if session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if not _TELEMETRY_LEAKS:
        return
    _write_report_to_stderr(
        f"\n本会话请求了 {len(_TELEMETRY_LEAKS)} 次真实遥测 endpoint（已拦下，未发出；"
        "线程 | 当时的用例 | URL）：\n"
        + "\n".join(f"  - {line}" for line in _TELEMETRY_LEAKS)
        + "\n\n测试进程绝不产生真实的产品事件（docs/rules/backend/telemetry.md）。"
        "常见成因：fixture teardown 恢复真 `_post` 时发送线程还有一条在飞——"
        "见 `telemetry.reset_for_tests()` 的 join。\n"
    )
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


#: 会改变「渲染解释器选谁」的进程级环境变量。用例之间必须互不影响。
_INTERPRETER_ENV = ("TAVOTTO_WORKER_PYTHON",)


@pytest.fixture(autouse=True)
def _journal_facts_index_always_stale(monkeypatch):
    """v2 签名索引的 5 分钟新鲜期在测试里关掉：很多用例连续 `sync()` 并期待每次都去「服务器」取。
    新鲜期自己的用例（tests/test_journalfacts_remote.py）把它改回来并注入假时钟。"""
    from tavotto.engine import journalfacts_remote as _facts

    monkeypatch.setattr(_facts, "INDEX_FRESH_S", 0)


@pytest.fixture(autouse=True)
def _no_project_copy(request, monkeypatch):
    """`@pytest.mark.no_project_copy`：这条用例考的是**不用项目副本**时的行为（守卫、覆盖层、回退原生）。

    副本默认打开后这条路仍在用：项目太大、含链接、磁盘不够、用户关掉开关时都走它。新行为另有用例。"""
    if request.node.get_closest_marker("no_project_copy"):
        monkeypatch.setenv("TAVOTTO_PROJECT_COPY", "0")


#: 测试里的项目只有几个小文件，正常几十毫秒就备完；到这个数还没完就是卡住了
PROJECT_COPY_WAIT_S = 30


@pytest.fixture(autouse=True)
def _project_copy_is_ready_when_open_returns(request, monkeypatch):
    """打开项目时后台先备一份副本（`projectreplica.prepare`）：测试里等它备完再往下走。

    否则它和用例抢跑：用例换掉 `shutil` / `os` 的函数来数次数、注入故障，会被后台那几次复制用掉，偶发变红。
    照样真的备，只是不并行；考并行本身的用例标 `@pytest.mark.background_project_copy`，独立进程不受影响。"""
    if request.node.get_closest_marker("background_project_copy"):
        yield
        return
    from tavotto.engine import projectreplica

    start, late = projectreplica.prepare, []

    def prepare(*args, **kwargs):
        thread = start(*args, **kwargs)
        if thread is not None:
            thread.join(PROJECT_COPY_WAIT_S)
            if thread.is_alive():
                late.append(
                    f"打开项目 {args[0]} 后等了 {PROJECT_COPY_WAIT_S} 秒，后台的项目副本还没备完"
                )
                pytest.fail(late[-1])
        return thread

    monkeypatch.setattr(projectreplica, "prepare", prepare)
    yield
    # 项目是在别的线程里打开的：那边的失败传不到用例，这里补报
    assert not late, late[0]


@pytest.fixture(autouse=True)
def _origin_isolation_never_times_out(monkeypatch):
    """Origin 软保存的逐项排查有 90 秒上限；慢机器上用满后原因会变成 time_limit。
    测试一律放宽，测时限的用例自己给短值。"""
    from tavotto.engine import originsoftsave

    monkeypatch.setattr(originsoftsave, "TIME_LIMIT_S", 3600.0)


@pytest.fixture(autouse=True)
def _no_after_license_hooks(monkeypatch):
    """授权后回调（`proinstall.register` 在 `app.py` 导入时登记）清空：否则同一进程里先导入过 app 的用例之后，
    每次激活 / 刷新都会起后台线程去要 `/v1/pro/manifest`，打乱假服务器的请求记录与排队响应。要测回调的用例自己登记。"""
    from tavotto.engine import license as _lic

    monkeypatch.setattr(_lic, "_AFTER_LICENSE", [])


@pytest.fixture(autouse=True)
def _isolated_interpreter_env():
    """每个用例结束后把渲染解释器相关的环境变量恢复原状。

    `monkeypatch.delenv(name, raising=False)` **在变量本来就没设的时候什么都
    不记账**（pytest 的 delitem 直接返回），所以「先 delenv 再由被测代码
    `os.environ[name] = …`」这条组合逃得掉自动还原——CompatBench 的驱动
    `_worker_python()` 正是直接写 `os.environ`（它是 CI 驱动，不是被测函数）。
    结果是一条解释器路径漏给同一进程里后面的每一个用例：单跑绿、全量红，
    而且红在完全无关的文件里。这里兜住整类问题，不是某一个用例。
    """
    saved = {k: os.environ.get(k) for k in _INTERPRETER_ENV}
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(autouse=True)
def _isolated_login_shell_cache():
    """登录 shell 的答案是进程级缓存（`userenvs._login_shell_cache`），导入即扫描会把「已被明确问过」的答案并进候选
    （ADR 0114 §三）。同进程里某条用例经应用问过真 shell，后面所有「候选应为空」的用例就会多出一条机器级候选：
    单跑绿、成组红。每条用例前后清掉，用例间互不影响。"""
    from tavotto.engine import userenvs

    userenvs.reset_cache()
    yield
    userenvs.reset_cache()


@pytest.fixture(autouse=True)
def _isolated_system_pythons(monkeypatch):
    """系统解释器是环境候选的一个正式来源（`userenvs.system_candidates`：执行路径、证据、建议同一个入口）。
    它随机器变（Homebrew / `/usr/bin` / 当前解释器），默认置空，各用例需要时自己注入——否则「候选应为空」的用例
    单跑绿、换台机器红。"""
    from tavotto.engine import pool

    monkeypatch.setattr(pool, "system_python_candidates", lambda **_: [])


@pytest.fixture(autouse=True)
def _offline_api_root_probe(monkeypatch):
    """接口地址探测（`ai_catalog.api_root_fix`：保存连接 / spawn 之前核地址少没少 `/v1`）会真去请求服务商。用例里存的是
    真实厂商地址（api.deepseek.com …），不桩就会在测试进程里联网。默认「判不了」（不联网、记录不改，与改动前的行为一致）；
    测它本身的用例自己注入 `_probe_kind`。"""
    from tavotto.engine import ai_catalog

    monkeypatch.setattr(ai_catalog, "_probe_kind", lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def _offline_protocol_probe(monkeypatch):
    """保存 / 重新检查连接时的协议探测（`ai_probe.detect`）会真往服务商发一条对话请求。默认「没拿到任何结论」（不联网、记录不改，
    与探测上线前的行为一致）；测它本身的用例自己换成真 `detect` + 桩掉 `wires.post_json`（见 `tests/test_ai_probe.py`）。"""
    from tavotto.engine import ai_probe

    monkeypatch.setattr(
        ai_probe,
        "detect",
        lambda *_a, **_k: {
            "protocol": None,
            "base_url": None,
            "token_field": None,
            "reasons": {},
            "reason": "network",
            "conclusive": False,
        },
    )


@pytest.fixture(autouse=True)
def _offline_structured_cli(monkeypatch):
    """订阅登录（Codex / Claude Code CLI）的无工具单轮调用（`ai_structured._call_cli`，ADR 0178）会起真 CLI、花订阅额度。
    本机装了登录过的 CLI 时，任何走到 `propose(render="lazy")` 的用例都可能把它放行：所以默认 ① 发现函数说「没有 CLI 连接」
    （与没装一致）、② 真起进程的那一处（`_run_process`）被换成「记一笔、不起进程」，用例结束时记过就红。
    **不能靠在里面抛异常**：`call_structured` 永不抛，会把它吞成 `transport/internal`，用例照样绿。
    要测 CLI 路径的用例自己注入假连接与假 `runner`，永不真起进程。"""
    from tavotto.engine import ai_structured

    hits: list[tuple] = []

    def refuse(*args, **_kw):
        hits.append(args)
        return ai_structured.CliProc(None, launch_failed=True)

    monkeypatch.setattr(
        ai_structured, "find_cli_connection", lambda *, cached_only: (None, "no_connection", "none")
    )
    monkeypatch.setattr(ai_structured, "_run_process", refuse)
    yield
    assert not hits, "a real structured CLI process would have been started"


@pytest.fixture(autouse=True)
def _pinned_pool_cap(monkeypatch):
    """worker 池上限按本机可用内存自适应（`pool.max_alive()`，ADR 0159）：测试机内存不同，淘汰 / 容量用例的
    结果就不同。默认钉成下限 3；测自适应本身的用例自己把 `pool.MAX_ALIVE` 置回 None。"""
    from tavotto.engine import pool

    monkeypatch.setattr(pool, "MAX_ALIVE", pool.MIN_ALIVE)
    monkeypatch.setattr(pool, "_cap_cache", None)


@pytest.fixture(autouse=True)
def _isolated_windows_registry(monkeypatch):
    """PEP 514 注册表是 Windows 机器级来源（`userenvs._windows_registry_pythons`）：CI 的 Windows runner 上真有
    `PythonCore\\3.x`，「候选应为空 / 机器线索只有两条」的用例会多出五条。默认读空注册表；需要内容的用例自己注入 `reader`。"""
    from tavotto.engine import userenvs

    class _EmptyRegistry:
        def subkeys(self, *a, **k):
            return []

        def values(self, *a, **k):
            return {}

    monkeypatch.setattr(userenvs, "_WinregReader", _EmptyRegistry)


@pytest.fixture(autouse=True)
def _stub_diag_detail_probes(monkeypatch):
    """发送包 `detail/` 里两处会碰外部世界的采集默认换成桩：对渲染解释器起子进程（import matplotlib，秒级）与
    对 tavotto.cn / github.com 的系统名字解析。`prepare` 在很多用例里都会走，不该每次都真探测一遍、
    更不该在测试进程里发 DNS。需要真探测的用例（tests/test_diag_send_detail.py）自己取回原函数。"""
    from tavotto.engine import diagdetail

    monkeypatch.setattr(
        diagdetail,
        "_probe_subprocess",
        lambda python, bundled, cwd=None, env_extra=None: {"status": "stubbed"},
        raising=True,
    )
    monkeypatch.setattr(diagdetail, "_resolve", lambda host: ["203.0.113.7"], raising=True)
    yield


_WATCH_THREAD_PREFIX = "tavotto-project-watch-"


def _watch_threads() -> dict[int, threading.Thread]:
    return {
        t.ident: t
        for t in threading.enumerate()
        if t.name.startswith(_WATCH_THREAD_PREFIX) and t.ident is not None
    }


@pytest.fixture(autouse=True)
def _stop_project_watchers_started_by_this_test():
    """用例里 `open_project()` 起的 watcher 线程，用例结束时停掉并等它退出。

    不少用例自己的 fixture 只开项目不关（2026-09-29 实测 7 个文件 77 条），watcher 线程
    就一直活着、每秒 `os.walk` 一遍已经没人要的目录——同进程里后面的用例若替换了
    `os.scandir` 来计数，数到的是全进程（合并队列 run 36434650944 / 36441131048 的
    `assert 44 <= 41`、`assert 5003 <= 5000`）。**只对这条用例起的负责**：进来之前已经在的
    watcher / 线程（模块级 fixture 开的项目）一概不碰，也不断言「全局为空」。
    `stop()` 只 set 事件，正在跑的那一轮要跑完，所以要 join；join 不回来就是真泄漏。
    """
    watch = sys.modules.get("tavotto.engine.project_watch")
    before = {id(w) for w in watch._watchers.values()} if watch is not None else set()
    threads_before = set(_watch_threads())
    yield
    watch = sys.modules.get("tavotto.engine.project_watch")
    if watch is None:
        return
    with watch._lock:
        mine = [w for w in watch._watchers.values() if id(w) not in before]
    for w in mine:
        watch.stop(w.ctx.path)
    stuck = []
    for ident, t in _watch_threads().items():
        if ident in threads_before:
            continue
        t.join(10)
        if t.is_alive():
            stuck.append(t.name)
    assert not stuck, f"本用例起的 project watcher 线程停不下来：{stuck}"


@pytest.fixture(autouse=True)
def _stop_ai_owner_loop_started_by_this_test():
    """用例里跑过 AI 会话就会留下属主心跳线程（`ai_bridge._owner_loop`，每 2 s 开一次历史库），用例结束时停掉。

    不停的话它会跑进同进程后面的用例：历史库还不存在时，Windows 上开库前会先补迁旧历史，把
    `state/msix-migration.lock` 建进**当时那条用例**的数据目录（#3126 合并组 run 50357019203：「参考图不落盘」
    多出 data / state / 迁移锁；11-27 在 `test_msix_migrate.py` 也红过一次）。产品里数据目录不会中途换，不受影响。
    只停这条用例起的；`run()` 会按需重起。"""

    def alive():
        bridge = sys.modules.get("tavotto.engine.ai_bridge")
        t = bridge._OWNER_LOOP if bridge is not None else None
        return t if t is not None and t.is_alive() else None

    before = alive()
    yield
    mine = alive()
    if mine is None or mine is before:
        return
    sys.modules["tavotto.engine.ai_bridge"].stop_owner_loop(10)
    assert not mine.is_alive(), "本用例起的 AI 属主心跳线程停不下来"


@pytest.fixture(autouse=True)
def _cancel_product_timers_started_by_this_test():
    """产品起的延时回调（受管安装 30 分钟后回收旧代等）不留给后面的用例，见 `support/product_timers.py`。
    只取消这条用例起的。"""
    before = _product_timers.live()
    yield
    stuck = _product_timers.cancel(_product_timers.live() - before)
    assert not stuck, f"本用例起的 Timer 停不下来：{stuck}"


@pytest.fixture(autouse=True)
def _render_children_reaped():
    """用例 teardown：**本用例自建**的 `RenderHost`（不是进程级共享实例）起的 render child 必须已经退出。

    #1285：CI 上 `describe_children()` 在同片里撞见存活数分钟的 `python -m tavotto.rendercore.renderchild`。
    判据的主语：本用例期间新建的非共享宿主的 child；时刻是用例 teardown。没 `close()` 就失败，打出 pid 与完整
    命令行，随后只杀登记过的 PID。进程级共享实例按模块收，见 `_render_shared_host_reaped_per_module`。"""
    _render_children.install()
    mark = _render_children.mark()
    yield
    _render_children.reap(mark)


@pytest.fixture(scope="module", autouse=True)
def _render_shared_host_reaped_per_module():
    """模块 teardown：收掉进程级共享 render child（`renderhost.shared()`，懒建、合法的会话级资源）。
    不按用例收：每条都关会让下一条重起 child，用共享宿主多的文件慢两成左右。按模块收同样保证它不跨模块
    活下去——这就是 #1285 里看门狗那条「此刻没有子进程」用例要的：进入它的模块之前，前一个模块的共享 child 已经收掉。"""
    yield
    if "tavotto.rendercore.renderhost" in sys.modules:
        _render_children.reap_shared()


@pytest.fixture(autouse=True)
def _ai_task_adapters_restored():
    """AI 任务适配器登记在进程级的 `ai_tasks.ADAPTERS` 里：用例跑完还原成开跑前的样子。

    漏了的话，同一分片里排在后面的 `test_production_adapter_registry_is_empty_in_phase_1` 会红，
    红不红取决于分片怎么凑（`test_ai_data_prepare_reading.py` 那次）。没加载过这个模块的用例不为它 import。"""
    name = "tavotto.engine.ai_tasks"
    before = dict(sys.modules[name].ADAPTERS) if name in sys.modules else {}
    yield
    mod = sys.modules.get(name)
    if mod is not None and mod.ADAPTERS != before:
        mod.ADAPTERS.clear()
        mod.ADAPTERS.update(before)


@pytest.fixture(autouse=True)
def _native_registry_reopened():
    """`REGISTRY.shutdown_all()` 会把进程单例置为 closing（sidecar 退出语义）；用例之间必须重新打开，
    否则一条关停用例之后，同进程里所有桌面拥有的启动都被拒。"""
    from tavotto.engine import nativesession

    nativesession.REGISTRY.reopen()
    yield
    nativesession.REGISTRY.reopen()


@pytest.fixture(autouse=True)
def _isolated_user_config(tmp_path_factory, monkeypatch):
    """所有测试的用户级配置（最近项目等）落在临时目录，绝不碰真实用户配置。"""
    monkeypatch.setenv(
        "TAVOTTO_CONFIG_DIR",
        str(tmp_path_factory.mktemp("tavotto-config")),
    )


@pytest.fixture(autouse=True)
def _no_mcp_update_notice(request, monkeypatch):
    """MCP 服务端的「有新版本」检查到期会在后台线程联网：除它自己的用例外一律关掉，
    免得任何一条 health/export 用例真去请求 GitHub。（不用环境变量：交接路径的
    update_check 用例要继承干净的环境。）"""
    mod = sys.modules.get("tavotto_mcp.updatenotice")
    if mod is not None and request.module.__name__ != "test_mcp_update_notice":
        monkeypatch.setattr(mod, "notice", lambda mine: None)
        monkeypatch.setattr(mod, "notice_once", lambda mine: None)


@pytest.fixture
def telemetry_sent(_isolated_user_config, monkeypatch):
    """打开匿名遥测并**拦下传输层**：返回收集到的 payload 列表。

    产品侧的埋点用例（导出 / AI / 预检）靠它断言「发了什么、没发什么」，
    而整个过程里一个真实网络请求都不会发出去。
    """
    from tavotto.engine import telemetry

    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    telemetry.set_consent(telemetry.CONSENT_ENABLED)
    telemetry.flush(5.0)
    box.clear()  # 同意本身那两条不参与产品埋点的断言
    yield box
    telemetry.reset_for_tests()


# ---------------------------------------------------------------------------
# 用例级挂死看门狗（issue #1226）：默认关闭，CI 用环境变量打开
# ---------------------------------------------------------------------------
# 机制与取值理由见 `tests/support/hang_watchdog.py`。这里只是把它挂到每条用例的整个
# 生命周期（setup + call + teardown）上。


def _write_past_capture(config, text: str, *, resume: bool) -> None:
    """绕过 pytest 的 fd 捕获往真正的 stderr 写——否则报告进了捕获缓冲，进程一退就丢。"""
    capman = config.pluginmanager.getplugin("capturemanager")
    try:
        if capman is not None:
            capman.suspend_global_capture(in_=False)
        _hang._stderr_write(text)
    finally:
        if capman is not None and resume:
            capman.resume_global_capture()


_PROGRESS = _hang.Progress()
_SESSION_TIMER: list = []


def pytest_sessionstart(session):
    """整片会话上限（#3057）：只在设了 `TAVOTTO_TEST_SESSION_SECONDS` 时起计时线程；本机默认不设 = 关闭。"""
    limit = _hang.session_seconds()
    if limit is None or _SESSION_TIMER:
        return
    config = session.config
    _PROGRESS.session_started = time.time()
    _SESSION_TIMER.append(
        _hang.start_session_timer(
            _PROGRESS,
            limit,
            lambda progress, lim: _hang.session_report_and_exit(
                progress, lim, write=lambda t: _write_past_capture(config, t, resume=False)
            ),
        )
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if _hang.evidence_dir() is not None or _hang.session_seconds() is not None:
        _PROGRESS.begin(item.nodeid)
    limit = _hang.hang_seconds()
    if limit is None:
        try:
            return (yield)
        finally:
            _PROGRESS.end()
    config = item.config
    dog = _hang.Watchdog(
        item.nodeid,
        limit,
        lambda nodeid, lim: _hang.report_and_exit(
            nodeid, lim, write=lambda t: _write_past_capture(config, t, resume=False)
        ),
    )
    started = time.monotonic()
    dog.start()
    try:
        return (yield)
    finally:
        dog.cancel()
        _PROGRESS.end()
        took = time.monotonic() - started
        note = _hang.slow_note_seconds()
        if note is not None and took >= note:
            _write_past_capture(config, _hang.format_slow_note(item.nodeid, took), resume=True)


# ---------------------------------------------------------------------------
# 合并组 macOS 不跑的那些文件：跑的时候只许起渲染进程（support/system_use.py）
# ---------------------------------------------------------------------------
_DEFERRED_FILES: frozenset[str] = frozenset()


def pytest_configure(config):
    global _DEFERRED_FILES
    # Windows 每个合并组照跑全部，那边收尾要用系统工具，不核
    if sys.platform != "win32":
        try:
            _DEFERRED_FILES = frozenset(_shard.load_deferred(_system_use.LIST, _system_use.ROOT))
        except _shard.ShardError as exc:
            raise pytest.UsageError(str(exc)) from exc


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    """import 测试模块那一刻起的进程也算（模块级的 `skipif` 常这么探工具）。"""
    file = _system_use.relative(getattr(collector, "path", None))
    if file not in _DEFERRED_FILES or not isinstance(collector, pytest.Module):
        return (yield)
    _system_use.RECORDER.begin(file)
    report = yield
    _system_use.RECORDER.end()
    found = _system_use.RECORDER.take()
    if found and report.outcome == "passed":
        report.outcome = "failed"
        report.longrepr = _system_use.message(file, found)
        report.result = []
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    """包住整个 setup：模块级夹具比函数级的先起，放在 fixture 里就漏掉它们。"""
    file = _system_use.relative(getattr(item, "path", None))
    if file in _DEFERRED_FILES:
        _system_use.RECORDER.begin(file)
    else:
        _system_use.RECORDER.end()
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """teardown 做完才下结论：夹具收尾里起的进程也算。"""
    report = yield
    if call.when == "teardown":
        found = _system_use.RECORDER.take()
        if found and report.outcome == "passed":
            report.outcome = "failed"
            report.longrepr = _system_use.message(_system_use.relative(item.path), found)
    return report


# ---------------------------------------------------------------------------
# 会话结束：不许有活着的非 daemon 线程
# ---------------------------------------------------------------------------
# pytest 内置的 faulthandler（`pytest.ini` 的 `faulthandler_timeout`）只在
# **单条用例执行期间**武装：它挂在 `pytest_runtest_protocol` 上，用例之间
# `cancel_dump_traceback_later()`，会话结束之后一个 timer 都不剩。
#
# 而 2026-08-28 合并队列那次挂了 8 小时 20 分的 job（根因见 `d9e2b60`）恰恰
# **不在那个窗口里**：40 轮用例全绿、pytest 打完摘要，**解释器退出时**
# `threading._shutdown()` 去 join 一条泄漏的非 daemon 线程，永久挂住。那一刻没有
# 任何 timer 武装，所以同一条路径再挂一次，faulthandler 一个字都不会打——只剩
# job 的 `timeout-minutes` 在 45 分钟后把它杀掉，日志里仍然零信息。
#
# 这条门禁补的就是那个窗口。它做两件事，缺一不可：
#
#   1. **点名**——会话结束时枚举还活着的非 daemon 线程，连它们停在哪一行一起
#      打出来。这正是那 8 小时里没人拿到的东西。
#   2. **别再挂着**——报完之后 `os._exit()` 硬退出，跳过 `threading._shutdown()`。
#      只报不退的话，进程照样会挂在退出上，pytest 永远返回不了退出码，CI 上仍然
#      是「job 超时被取消」而不是「测试失败」。**这条路径上唯一的替代方案是永久
#      挂住**，所以硬退出跳过的那些收尾（atexit、缓冲区、logging.shutdown）本来
#      也一次都不会跑到。
#
# 它不只保住 `d9e2b60` 修的那一条用例：任何人将来漏一个 `daemon=True`、或者写一个
# 没有上限的等待，都会在当次会话结束时当场红。

#: 给非 daemon 线程的收尾宽限（秒）。它吸收的是「最后一条用例刚撒手、线程还差
#: 一口气」这种时序噪声；吸收不了「永久 park」——后者等多久都还在，而恰恰只有
#: 后者会把解释器挂死。所以宽限不会让这条判据变空。
_THREAD_SHUTDOWN_GRACE_SECONDS = 5.0

#: 会话结束时的**嫌疑**：`(session, 该用的退出码)`。为空表示这条门禁没有发现问题。
#: 它只是嫌疑不是裁决——裁决要等 `pytest_unconfigure` 里退出前再枚举一次才作数。
_STUCK_THREAD_SUSPECTS: list[tuple[pytest.Session, int]] = []


def _threads_that_block_interpreter_exit() -> list[threading.Thread]:
    """返回解释器退出时 `threading._shutdown()` 会去 join、此刻还活着的线程。

    主语必须说清楚三件事，否则量的就不是「会不会挂在退出上」：

    * **这个进程**——跑 pytest 的这一个。用例 spawn 出去的 worker / CLI 子进程里
      有多少线程都不归这里管，它们随各自的解释器退出；
    * **非 daemon**——daemon 线程解释器退出时直接丢下，挂不住谁；
    * **主线程之外**——主线程自己就是执行 `_shutdown()` 的那个。
    """
    main = threading.main_thread()
    return [t for t in threading.enumerate() if t is not main and not t.daemon and t.is_alive()]


def _describe_stuck_threads(threads: list[threading.Thread]) -> str:
    """逐条列出线程与它停在哪一行——不带栈的话，「谁泄漏的」还是得靠猜。"""
    frames = sys._current_frames()
    blocks = []
    for t in threads:
        frame = frames.get(t.ident)
        where = (
            "".join(traceback.format_stack(frame)).rstrip()
            if frame is not None
            else "    （拿不到栈：这条线程刚好在这一瞬结束了）"
        )
        blocks.append(f"  - {t!r}\n{where}")
    return "\n".join(blocks)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    """用例跑完还活着的非 daemon 线程 == 解释器一定会挂在退出上。

    `trylast=True`：让别的插件先跑完各自的 `pytest_sessionfinish`（有的插件在那里
    关自己的后台线程），免得把「还没轮到它关」诬告成泄漏。

    唯一的例外是 `INTERRUPTED`：Ctrl+C / `pytest.exit()` 之后用例根本没走到
    teardown，此时还有线程活着说明不了任何事。CI 上这一档只出现在 job 被取消时
    （那种 run 本来也不产生结论），所以这个例外挡不住任何真实的泄漏。
    """
    # 兜底数据目录会话结束就删。以前从不删：U04 / U05 起真 venv + 真 pip 的用例往 `environments/` 里建受管
    # 环境，一次会话 600 MB 上下，系统临时目录里攒了 3 311 个、31 GB，整机 ENOSPC，全量套件成片报
    # 「could not create numbered dir」（2026-09-22 U09 合并态全量撞上）。删不掉（Windows 上 worker 还握着
    # 句柄）就算了——下一次会话仍是新目录，不复用。放在线程判定之前：目录该删与线程泄不泄漏无关，
    # Ctrl+C 那一档也一样要删。验证在 tests/test_conftest_data_dir.py：子进程跑一个会话，结束后目录不在。
    shutil.rmtree(_DATA_DIR, ignore_errors=True)
    _fail_session_on_telemetry_leaks(session)
    if exitstatus == pytest.ExitCode.INTERRUPTED:
        return
    stuck = _threads_that_block_interpreter_exit()
    if stuck:
        deadline = time.monotonic() + _THREAD_SHUTDOWN_GRACE_SECONDS
        for t in stuck:
            t.join(max(0.0, deadline - time.monotonic()))
        stuck = _threads_that_block_interpreter_exit()
    if not stuck:
        return
    # 别把已有的失败降级成「只有线程泄漏」：本来就红的会话保留它自己的退出码。
    # 这里只记**嫌疑**，不设 `session.exitstatus`、也不写报告——见 `pytest_unconfigure`。
    _STUCK_THREAD_SUSPECTS.append((session, int(exitstatus) or int(pytest.ExitCode.TESTS_FAILED)))


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """**退出前再枚举一次**，然后报告 + 硬退出。

    放在 unconfigure 而不是在 `pytest_sessionfinish` 里抛异常，有两个理由：抛异常
    会打断 terminal reporter 的 wrapper（摘要那一行就没了），而且进程照样挂在
    `threading._shutdown()` 上。这里跑在摘要之后、所有插件收尾之后。

    「所有插件收尾之后」正是**必须重新枚举**的原因：别的插件完全可以在自己的
    `pytest_unconfigure` 里关掉它的非 daemon worker，那样解释器根本不会挂——拿
    `pytest_sessionfinish` 那一刻的名单直接判 1，判的是**过去那一刻的状态**，会把
    一个干净的会话诬告成红的。判据的主语要包含**哪个时刻**：这里的时刻是「就要
    退出了」，不是「用例刚跑完」。
    """
    if not _STUCK_THREAD_SUSPECTS:
        return
    session, code = _STUCK_THREAD_SUSPECTS[0]
    stuck = _threads_that_block_interpreter_exit()
    if not stuck:  # 有人在自己的 unconfigure 里收干净了——解释器不会挂，这不是缺陷
        return
    report = (
        f"用例跑完还有 {len(stuck)} 条非 daemon 线程活着，解释器会挂在退出上"
        f"（宽限 {_THREAD_SHUTDOWN_GRACE_SECONDS:g} 秒之后、所有插件收尾之后，"
        "仍然活着）：\n"
        f"{_describe_stuck_threads(stuck)}\n\n"
        "三条修法（`d9e2b60` 用的是前两条）：给等待一个有上限的形式"
        "（`wait(timeout)` 到点抛出，线程死掉而不是继续 park）、"
        "把线程标成 `daemon=True`、或者在用例里 join 干净再返回。"
    )
    # 退出码有两处兑现：`session.exitstatus`（`wrap_session` 在 unconfigure 之后才
    # `return session.exitstatus`）与下面的 `os._exit`。两处都设在**确认之后**，
    # 所以上面那条早退不会留下一个「已经被判红」的干净会话。
    session.exitstatus = code
    sys.stdout.flush()  # 先把摘要冲出去，报告才会落在日志最后一段
    _write_report_to_stderr(f"\n{report}\n")
    os._exit(code)


def _write_report_to_stderr(text: str) -> None:
    """把报告写出去，中文要**以中文的样子**落进日志。

    Windows 的 runner 上重定向的 stderr 默认还是旧代码页（cp1252 / cp936）。裸
    `print()` 一段中文在那里**不会抛异常**——`sys.stderr` 的错误处理器天生是
    `backslashreplace`，它会安静地把整段话变成一串 `\\u7528\\u4f8b`。门禁最该说话
    的那一刻说出来的是转义序列，等于半个零信息，而且没有任何东西会报错提醒。
    直接往二进制层写 UTF-8（CI 的日志按 UTF-8 渲染）就绕开了 stdio 的编码。
    """
    buf = getattr(sys.stderr, "buffer", None)
    if buf is None:  # stderr 被换成了没有二进制层的东西，只能按文本层写
        sys.stderr.write(text)
        sys.stderr.flush()
        return
    sys.stderr.flush()
    buf.write(text.encode("utf-8", "replace"))
    buf.flush()


# ---------------------------------------------------------------------------
# 按文件分片（CI03a）：`--shard K/N` 与 `--shard-manifest PATH`
# ---------------------------------------------------------------------------
# 分片在**同一进程 collection 之后**做（不是按目录切命令行）：每个 shard 进程都看见
# 完整的 collection（`-m "not slow"` 等 pytest 自己的反选已经生效——mark 插件的
# modifyitems 是 tryfirst，本钩子是 trylast），算出**全部 N 片**、自验并集 == 全集
# 之后，才把不属于自己的那些 deselect 掉。于是「漏片」在每个 shard 进程里都会当场
# rc 4，而不是等 CI 上两片都绿了才有人发现少了一个文件。
#
# **不带 `--shard` 时两个钩子完全不动 collection**：nightly.yml / desktop-tauri.yml 的
# pytest 命令一个字不改，它们跑的仍是全集——tests/test_merge_queue_workflows.py
# `test_unsharded_pytest_lanes_stay_unsharded` 钉住那两个文件里没有 `--shard`。
# lab（`_lab-qualification.yml`，含 release 的资格）的常规套件 2026-09-19 起在**同一台机器**
# 上起 N 个 `--shard=K/N` 进程——每个进程仍走上面那条自验（并集 == 全集），覆盖面与单进程
# 全集相同，被切开的只有时间；slow / 操作序列 harness 那两条仍不带 `--shard`。
# `test_lab_pytest_runs_every_shard_in_one_step`（形状）与
# `test_lab_regular_suite_step_exits_nonzero_iff_a_shard_fails`（真跑）钉住。
#
# 分配算法、权重表与自验的判据都在 tests/support/shard.py（纯函数，有单测）。


def pytest_addoption(parser):
    group = parser.getgroup("shard", "按文件分片（CI03a）")
    # 两个选项都要写成 `--opt=值`：它们是 conftest 注册的，pytest 预解析时会把未知选项的
    # 下一个 token 当路径去找 conftest——`--shard-manifest PATH` 在 PATH 已存在时只加载
    # PATH 所在目录的 conftest，本文件没被加载，选项就成了 unrecognized（rc 4）。
    group.addoption(
        "--shard",
        default=None,
        metavar="K/N",
        help="只跑第 K 片（1 ≤ K ≤ N），写成 --shard=K/N。按文件分组、按 "
        "tests/support/shard_weights.json 的权重贪心平衡；每个进程都先算全部 N 片并自验"
        "并集 == 全集。不带时不分片。",
    )
    group.addoption(
        "--shard-manifest",
        default=None,
        metavar="PATH",
        help="把这一片的分配写成 JSON，写成 --shard-manifest=PATH（只作证据与日后重平衡的"
        "数据，不作任何判定输入）。只在带 --shard 时有意义。",
    )
    group.addoption(
        "--defer-files",
        default=None,
        metavar="PATH",
        help="名单里的测试文件这次不跑（留给合入后的全套检查），写成 --defer-files=PATH。"
        "只在带 --shard 时有意义；先去掉名单再分片，其余文件的并集自验照旧。",
    )


def _shard_file_of(item, rootpath) -> str:
    """item → 相对仓库根的 POSIX 路径（`tests/x.py`），与权重表的键同一形状。"""
    path = getattr(item, "path", None)
    if path is None:
        raise _shard.ShardError(f"{item.nodeid} 没有 path，分不了片")
    try:
        return path.relative_to(rootpath).as_posix()
    except ValueError as exc:
        raise _shard.ShardError(f"{path} 不在 rootdir {rootpath} 之下") from exc


def _shard_unit_of(item, rootpath) -> str:
    """item → 分片单位：一般就是文件；`_shard.SPLIT_UNITS` 里的文件按组拆（`<文件>::<组>`）。"""
    file = _shard_file_of(item, rootpath)
    if file not in _shard.SPLIT_UNITS:
        return file
    callspec = getattr(item, "callspec", None)
    stem = callspec.params.get("stem") if callspec is not None else None
    rest = item.get_closest_marker("invariant_rest") is not None
    try:
        group = _shard.invariant_group_of(stem, rest)
    except _shard.ShardError as exc:
        raise _shard.ShardError(f"{item.nodeid}：{exc}") from exc
    return _shard.unit_key(file, group)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    spec = config.getoption("--shard")
    manifest_path = config.getoption("--shard-manifest")
    defer_path = config.getoption("--defer-files")
    if spec is None:
        if defer_path is not None:
            raise pytest.UsageError("--defer-files 只在带 --shard 时有意义")
        if manifest_path is not None:
            # 要证据却没分片：这是半套配置，不是「顺手写份空的」——静默写一份
            # 「全集 = 第 1/1 片」的 manifest 会让人拿它当分片证据用
            raise pytest.UsageError("--shard-manifest 只在带 --shard 时有意义")
        return
    try:
        shard, shards = _shard.parse_spec(spec)
        file_weights = _shard.load_weights(_shard.weights_path())
        deferred_files: frozenset[str] = frozenset()
        if defer_path is not None:
            deferred_files = frozenset(
                _shard.load_deferred(config.rootpath / defer_path, config.rootpath)
            )
        deferred = [i for i in items if _shard_file_of(i, config.rootpath) in deferred_files]
        in_scope = [i for i in items if _shard_file_of(i, config.rootpath) not in deferred_files]
        by_unit: dict[str, list[str]] = {}
        for item in in_scope:
            by_unit.setdefault(_shard_unit_of(item, config.rootpath), []).append(item.nodeid)
        plan = _shard.plan(
            by_unit,
            _shard.unit_weights(file_weights),
            shard,
            shards,
            default=_shard.default_weight(file_weights),
        )
        _shard.verify(plan, [item.nodeid for item in in_scope])
    except _shard.ShardError as exc:
        raise pytest.UsageError(f"--shard {spec}：{exc}") from exc
    if manifest_path is not None:
        _write_shard_manifest(
            manifest_path, plan, config, sorted(deferred_files), [i.nodeid for i in deferred]
        )
    config.stash[_SHARD_PLAN_KEY] = plan
    config.stash[_SHARD_DEFERRED_KEY] = (len(deferred_files), len(deferred))
    keep = set(plan.selected_nodeids)
    selected = [item for item in items if item.nodeid in keep]
    deselected = [item for item in items if item.nodeid not in keep]
    # 走 pytest 自己的 deselect 通道：摘要里会如实出现「N deselected」，
    # `--collect-only` 也只列这一片
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected


_SHARD_PLAN_KEY = pytest.StashKey["_shard.Plan"]()
_SHARD_DEFERRED_KEY = pytest.StashKey[tuple[int, int]]()


def pytest_report_collectionfinish(config, start_path, items):
    plan = config.stash.get(_SHARD_PLAN_KEY, None)
    if plan is None:
        return None
    # 这一行故意只用 ASCII：Windows runner 上捕获的 stdout 是 cp1252，pytest 遇到
    # 编不出的字符会整行转成 \uXXXX 转义（不崩，但没人读得懂）。manifest 才是证据，
    # 这行只是让日志里一眼看得到「这片跑了多少」。
    est = ", ".join(f"{s:.0f}s" for s in plan.estimated_seconds)
    return [
        f"shard {plan.shard}/{plan.shards}: files {len(plan.selected_files)}/"
        f"{sum(len(f) for f in plan.files)}, nodeids {len(plan.selected_nodeids)}/"
        f"{sum(len(n) for n in plan.nodeids)}, estimated per shard [{est}], "
        f"files without a weight {len(plan.unknown_files)} (default {plan.default_weight:g}s), "
        "deferred to the post-merge suite: {} files / {} nodeids".format(
            *config.stash[_SHARD_DEFERRED_KEY]
        )
    ]


def _git_head(rootpath) -> str:
    """manifest 里的 git_head：先问 git，再退回 GITHUB_SHA，都没有就 unknown。"""
    import subprocess

    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(rootpath),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.environ.get("GITHUB_SHA") or "unknown"


def _write_shard_manifest(path: str, plan, config, deferred_files, deferred_nodeids) -> None:
    """一片的分配写成 JSON。只是证据：任何判定都不读它。"""
    import json
    import platform

    doc = {
        "git_head": _git_head(config.rootpath),
        "shard": plan.shard,
        "shards": plan.shards,
        "files_total": sum(len(f) for f in plan.files),
        "files_selected": len(plan.selected_files),
        "nodeids_total": sum(len(n) for n in plan.nodeids),
        "nodeids_selected": len(plan.selected_nodeids),
        "weights_source": _shard.weights_path().relative_to(config.rootpath).as_posix(),
        "default_weight": plan.default_weight,
        "unknown_files": list(plan.unknown_files),
        "per_shard_estimated_seconds": [round(s, 2) for s in plan.estimated_seconds],
        "per_shard_files": [len(f) for f in plan.files],
        "per_shard_nodeids": [len(n) for n in plan.nodeids],
        "selected_files": list(plan.selected_files),
        "deferred_files": list(deferred_files),
        "deferred_nodeids_total": len(deferred_nodeids),
        "platform": platform.platform(),
        "python": platform.python_version(),
    }
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_real_dns_for_plain_http_policy(monkeypatch):
    """明文 http 的放行判据（`netpolicy`）对主机名会做 DNS。测试里一律不查真 DNS：默认解析不出（= 拒绝）；
    需要的用例自己 monkeypatch `netpolicy.resolve_host`。判定缓存每条用例前后清掉。"""
    from tavotto.engine import netpolicy

    monkeypatch.setattr(netpolicy, "resolve_host", lambda host: [])
    netpolicy.clear_cache()
    yield
    netpolicy.clear_cache()


@pytest.fixture
def point_density_reader(monkeypatch):
    """Open Origin point density pages, which the product refuses (wrong colours)."""
    from tavotto.engine import originchart

    monkeypatch.setattr(originchart, "POINT_DENSITY_COLOURS", True)
