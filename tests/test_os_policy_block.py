"""Windows 的系统安全策略拒绝装载编译扩展（TVD-4H2M，ADR 0148 修订 2026-12-01）。

现场：Windows 11 开着「智能应用控制」，`import pandas` 时系统拒绝装载没有签名的 `.pyd`，CPython 报
`ImportError: DLL load failed while importing parsing: 应用程序控制策略已阻止此文件。`。此前它是普通 `script_error`，
修复走向换 Python / 装包 / 装 VC++ 运行库——全是必败的修法。本文件钉：

* 识别（`bridgeboot.os_policy_block_facts`）：系统文案与**本进程** `ctypes.FormatError` 对闭集里的号相同才算；用户自己抛的同形消息、
  缺 VC++ 运行库（126）、非 ImportError、非 Windows、占位文案一律不算；回退形状 `with error code <号>` 认；异常链深处也认；
  `module` 取被拦文件相对 `sys.path` 目录的顶层段，`module_ok` 说不就不带。
* 敏感运行：worker 的带出纪律与 `_missing_module_fact` 一致（`_module_attributable_to_script`）；白名单放行这条事实。
* 父进程：`pool.os_policy_block_error` 的形状关、先于缺依赖、`recovery_params`；交接（`handoff`）的一句话。
* 端到端：真 safe worker 与真 native bridge（屏障之前就失败，事实随 exit 帧带回）。**非 Windows 上是模拟**：脚本自己把
  `sys.platform` 与 `ctypes.FormatError` 换掉，再抛加载器形状的 ImportError；Windows 上不替换，用的是系统真文案。

非 Windows 平台上 `ctypes.FormatError` 不存在，单元用例用 `monkeypatch.setattr(..., raising=False)` 补一个假的。
"""

from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sys
from types import SimpleNamespace

import pytest

from support import bridgekit
from tavotto.engine import bridgeboot, handoff, pool as engine_pool, startupphase

#: 假系统文案：结尾带句点与 CRLF（FormatMessageW 的原样），比较前两边都应去掉
_TEXTS = {
    4551: "An Application Control policy has blocked this file.\r\n",
    1260: "This program is blocked by group policy. For more information, contact your system administrator.\r\n",
    126: "The specified module could not be found.\r\n",
}
_PLACEHOLDER = "<no description>"


def _pretend_windows(monkeypatch) -> None:
    """让识别以为在 Windows 上：平台名 + 一个按号给文案的 `ctypes.FormatError`（没登记的号给占位文案）。
    改的是全进程的 `sys.platform`：要 import 的模块（worker 在模块层读 sysconfig）先 import 再调它。"""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        ctypes, "FormatError", lambda code=None: _TEXTS.get(code, _PLACEHOLDER), raising=False
    )


@pytest.fixture
def on_windows(monkeypatch):
    _pretend_windows(monkeypatch)


def _loader_error(code: int = 4551, *, short="parsing", path: str | None = None) -> ImportError:
    """CPython `dynload_win.c` 形状的 ImportError：`name` 是扩展最后一段，`path` 是那个文件。"""
    text = _TEXTS[code].rstrip("\r\n")
    return ImportError(f"DLL load failed while importing {short}: {text}", name=short, path=path)


def _chained(inner: BaseException, depth: int) -> BaseException:
    exc = inner
    for i in range(depth):
        try:
            raise ImportError(f"wrapper {i}") from exc
        except ImportError as wrapped:
            exc = wrapped
    return exc


# --------------------------------------------------------------------------- 识别
def test_app_control_block_is_recognised_with_its_closed_policy(on_windows):
    assert bridgeboot.os_policy_block_facts(_loader_error(4551)) == {
        "winerror": 4551,
        "policy": "app_control",
    }


def test_group_policy_block_is_recognised(on_windows):
    assert bridgeboot.os_policy_block_facts(_loader_error(1260)) == {
        "winerror": 1260,
        "policy": "group_policy",
    }


def test_windows_policy_codes_match_the_shell_in_both_loader_shapes(monkeypatch, on_windows):
    path = pathlib.Path(__file__).parent / "golden" / "windows_policy_blocks.json"
    cases = json.loads(path.read_bytes())
    expected = {
        code: policy for policy in ("group_policy", "app_control") for code in cases[policy]
    }
    for code, policy in expected.items():
        monkeypatch.setitem(_TEXTS, code, f"系统消息 {code}。\r\n")
        for exc in (
            _loader_error(code),
            ImportError(f"DLL load failed with error code {code} while importing parsing"),
        ):
            fact = bridgeboot.os_policy_block_facts(exc)
            assert fact == {"winerror": code, "policy": policy}
            assert startupphase.classify(exc) == "os_policy"
            err = engine_pool.os_policy_block_error("m", "", {"os_policy_block": fact})
            assert err.code == engine_pool.OS_POLICY_BLOCKED_CODE
            assert engine_pool.recovery_params(err)["winerror"] == str(code)
    assert bridgeboot.OS_POLICY_WINERRORS == expected
    for code in cases["not_policy"]:
        miss = ImportError(f"DLL load failed with error code {code} while importing parsing")
        assert bridgeboot.os_policy_block_facts(miss) == {}


@pytest.mark.parametrize(
    "suffix",
    [
        "4556",
        "4556 extra",
        "4556 while importing ",
        "04556 while importing x",
        "4556 while importing a path",
        "9" * 5000 + " while importing x",
    ],
    ids=["bare", "wrong-tail", "no-name", "padded", "bad-name", "huge"],
)
def test_loader_code_must_have_cpython_shape(on_windows, suffix):
    exc = ImportError("DLL load failed with error code " + suffix)
    assert bridgeboot.os_policy_block_facts(exc) == {}
    assert startupphase.classify(exc) == "dll_load"


def test_trailing_period_and_whitespace_do_not_matter(on_windows):
    exc = ImportError(
        "DLL load failed while importing parsing:   An Application Control policy has blocked this file  "
    )
    assert bridgeboot.os_policy_block_facts(exc)["winerror"] == 4551


def test_a_deep_cause_chain_still_counts_but_not_past_sixteen_links(on_windows):
    assert bridgeboot.os_policy_block_facts(_chained(_loader_error(), 5))["winerror"] == 4551
    assert bridgeboot.os_policy_block_facts(_chained(_loader_error(), 16)) == {}


def test_the_error_code_fallback_shape_is_recognised_only_for_the_closed_set(on_windows):
    hit = ImportError("DLL load failed with error code 4551 while importing parsing")
    assert bridgeboot.os_policy_block_facts(hit) == {"winerror": 4551, "policy": "app_control"}
    group = ImportError("DLL load failed with error code 1260 while importing x")
    assert bridgeboot.os_policy_block_facts(group)["policy"] == "group_policy"
    for code in (126, 193, 5):
        miss = ImportError(f"DLL load failed with error code {code} while importing parsing")
        assert bridgeboot.os_policy_block_facts(miss) == {}, code


def test_a_user_raised_lookalike_does_not_count(on_windows):
    """用户自己 `raise ImportError("DLL load failed while importing x: 随便什么")`：文案对不上系统的。"""
    for text in ("随便什么", "Access is denied.", "An Application Control policy has blocked", ""):
        exc = ImportError(f"DLL load failed while importing x: {text}")
        assert bridgeboot.os_policy_block_facts(exc) == {}, text


def test_missing_vc_runtime_is_not_a_policy_block(on_windows):
    """缺 VC++ 运行库是 126「找不到指定的模块」：那是 3k 的事，不在闭集。"""
    assert bridgeboot.os_policy_block_facts(_loader_error(126)) == {}


def test_only_import_errors_count(on_windows):
    msg = f"DLL load failed while importing parsing: {_TEXTS[4551]}"
    assert bridgeboot.os_policy_block_facts(OSError(msg)) == {}
    assert bridgeboot.os_policy_block_facts(RuntimeError(msg)) == {}


def test_a_system_text_equal_to_the_unknown_code_placeholder_never_counts(monkeypatch):
    """系统给不出闭集号的文案（每个号都是同一句占位）：不能因为消息里恰好是那句占位就命中。"""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "FormatError", lambda code=None: _PLACEHOLDER, raising=False)
    exc = ImportError(f"DLL load failed while importing parsing: {_PLACEHOLDER}")
    assert bridgeboot.os_policy_block_facts(exc) == {}


def test_off_windows_it_is_always_empty(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "FormatError", lambda code=None: _TEXTS[4551], raising=False)
    assert bridgeboot.os_policy_block_facts(_loader_error()) == {}


def test_module_is_the_top_level_package_of_the_blocked_file(on_windows, tmp_path, monkeypatch):
    """`ImportError.name` 只是扩展最后一段（parsing）；包名取被拦文件相对所在 `sys.path` 目录的顶层段。"""
    site = tmp_path / "site-packages"
    blocked = site / "pandas" / "_libs" / "tslibs" / "parsing.cp312-win_amd64.pyd"
    monkeypatch.setattr(sys, "path", [str(tmp_path), str(site), *sys.path])
    fact = bridgeboot.os_policy_block_facts(_loader_error(path=str(blocked)))
    assert fact == {"winerror": 4551, "policy": "app_control", "module": "pandas"}
    assert str(tmp_path) not in json.dumps(fact)
    # 不在任何 sys.path 目录下 / 没有路径：不猜
    elsewhere = tmp_path.parent / "elsewhere" / "pkg" / "x.pyd"
    assert "module" not in bridgeboot.os_policy_block_facts(_loader_error(path=str(elsewhere)))
    assert "module" not in bridgeboot.os_policy_block_facts(_loader_error(path=None))


def test_module_keeps_its_case_where_paths_compare_case_insensitively(
    on_windows, tmp_path, monkeypatch
):
    """Windows 上 `os.path.normcase` 把路径转小写：比较用规整形，名字要取原样路径里的那一段（`PIL` 不是 `pil`）。"""
    site = tmp_path / "Site-Packages"
    monkeypatch.setattr(sys, "path", [str(site), *sys.path])
    monkeypatch.setattr(os.path, "normcase", lambda p: p.lower())
    exc = _loader_error(short="_imaging", path=str(site / "PIL" / "_imaging.cp312-win_amd64.pyd"))
    assert bridgeboot.os_policy_block_facts(exc)["module"] == "PIL"


def test_module_ok_can_withhold_the_name(on_windows, tmp_path, monkeypatch):
    site = tmp_path / "lib"
    monkeypatch.setattr(sys, "path", [str(site), *sys.path])
    exc = _loader_error(path=str(site / "pandas" / "x.pyd"))
    assert bridgeboot.os_policy_block_facts(exc, lambda name: False) == {
        "winerror": 4551,
        "policy": "app_control",
    }
    assert (
        bridgeboot.os_policy_block_facts(exc, lambda name: name == "pandas")["module"] == "pandas"
    )


# --------------------------------------------------------------------------- 敏感运行（worker）
def _probe_report() -> dict:
    """敏感运行相关的断言现场在 worker 解释器子进程里（`worker.py` 模块层 import matplotlib，本进程没有）。"""
    import subprocess

    probe = pathlib.Path(__file__).parent / "support" / "os_policy_worker_probe.py"
    out = subprocess.run(  # noqa: S603 — 测试里起 worker 解释器跑探针
        [bridgekit.USER_PYTHON, str(probe)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        env=bridgekit.child_env(),
    ).stdout
    return json.loads(out.strip().splitlines()[-1])


@pytest.fixture(scope="module")
def probe_report():
    if bridgekit.USER_PYTHON is None:
        pytest.fail("找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）")
    return _probe_report()


def test_sensitive_worker_names_the_module_only_when_attributable(probe_report):
    got = probe_report["attribution"]
    assert got["plain"]["os_policy_block"]["module"] == "pandas"
    assert got["attributable"]["os_policy_block"]["module"] == "pandas"
    assert got["unattributable"] == {"os_policy_block": {"winerror": 4551, "policy": "app_control"}}


def test_the_sensitive_whitelist_keeps_the_fact_and_drops_the_text(probe_report):
    got = probe_report["whitelist"]
    assert got["fact"] == {"winerror": 4551, "policy": "app_control"}
    assert "secret-text" not in got["dump"]


# --------------------------------------------------------------------------- 父进程
def _extra(**over):
    fact = {"winerror": 4551, "policy": "app_control", "module": "pandas", **over}
    return {"os_policy_block": {k: v for k, v in fact.items() if v is not None}}


def test_the_fact_becomes_the_stable_code_with_params():
    err = engine_pool.os_policy_block_error("m", "tb", _extra())
    assert err.code == engine_pool.OS_POLICY_BLOCKED_CODE == "module_blocked_by_os_policy"
    assert str(err) == "m" and err.traceback_text == "tb"
    assert engine_pool.recovery_params(err) == {
        "policy": "app_control",
        "winerror": "4551",
        "module": "pandas",
    }
    assert engine_pool.OS_POLICY_BLOCKED_CODE in engine_pool.ERROR_CODES


def test_malformed_facts_are_not_trusted():
    for bad in (
        {"winerror": 126, "policy": "app_control"},
        {"winerror": 4551, "policy": "group_policy"},
        {"winerror": True, "policy": "app_control"},
        {"winerror": "4551", "policy": "app_control"},
        {"policy": "app_control"},
    ):
        assert engine_pool.os_policy_block_error("m", "tb", {"os_policy_block": bad}) is None, bad
    assert engine_pool.os_policy_block_error("m", "tb", None) is None
    assert engine_pool.os_policy_block_error("m", "tb", {"os_policy_block": "x"}) is None
    # 模块名不合形状：只丢名字，不丢整条事实
    err = engine_pool.os_policy_block_error("m", "tb", _extra(module="../evil"))
    assert engine_pool.recovery_params(err) == {"policy": "app_control", "winerror": "4551"}


def test_it_is_judged_before_missing_dependency():
    """同一条错误里也带着缺依赖的结构化事实（pandas 外层把它包成 ModuleNotFoundError 之类）：系统拦截才是真原因。"""
    extra = {**_extra(), "missing_dependency": True, "missing_module": "pandas"}
    err = engine_pool._worker_error("No module named 'pandas'", "script_error", "tb", extra)
    assert err.code == "module_blocked_by_os_policy"


def test_handoff_says_the_one_sentence_instead_of_the_project_environment_hint():
    err = handoff._probe_error(
        {
            "code": "module_blocked_by_os_policy",
            "message": "脚本执行失败: …",
            "params": {"policy": "group_policy", "winerror": "1260", "module": "pandas"},
        }
    )
    assert err.code == "module_blocked_by_os_policy"
    assert "组策略" in str(err) and "“pandas”" in str(err)


# --------------------------------------------------------------------------- 准备报告的出口与修复 Agent 的规则
@pytest.mark.parametrize(
    ("source", "switch"),
    [
        (engine_pool.SOURCE_SYSTEM, "project"),
        (engine_pool.SOURCE_CONFIGURED, "global"),
        # 失败的就是 Tavotto 自己的解释器：清掉选择换不出别的，不给「改用自带的 Python」
        (engine_pool.SOURCE_BUNDLED, None),
        (engine_pool.SOURCE_MANAGED, None),
    ],
)
def test_preparation_error_carries_the_builtin_switch_like_cache_denied(source, switch):
    from tavotto.engine import preparation

    plan = SimpleNamespace(environment={"source": source}, project_root="", interpreter="")
    for code in ("module_blocked_by_os_policy", "interpreter_cache_denied"):
        error = {"code": code, "params": {"policy": "app_control"}}
        preparation.attach_builtin_switch(error, plan)
        assert error["params"].get("switch") == switch, (code, error)
    other = {"code": "script_error"}
    preparation.attach_builtin_switch(other, plan)
    assert "params" not in other


def test_fix_agent_rules_stop_at_a_policy_block_and_3k_no_longer_claims_any_dll_failure():
    from tavotto.engine import fixsession

    prompt = fixsession.SYSTEM_PROMPT
    rule = prompt.split("3l. ", 1)[1].split("\n4. ", 1)[0]
    assert "`module_blocked_by_os_policy`" in rule and "`not_fixed`" in rule
    vc = prompt.split("3k. ", 1)[1].split("\n3l. ", 1)[0]
    # 3k 的「信号」一句：`DLL load failed` 只在点名 VC 运行库时才算缺系统组件
    signs = vc.split("Signs:", 1)[1].split("Call install_system_component", 1)[0]
    assert "(`DLL load failed` included) that names VCRUNTIME140" in signs
    assert "`DLL load failed` or" not in signs


# --------------------------------------------------------------------------- 端到端（非 Windows 上是模拟）
#: 脚本：非 Windows 上自己把平台名与 `FormatError` 换掉（模拟），再抛加载器形状的 ImportError，被拦的文件在
#: 项目里一个加进 sys.path 的目录下（`site/fakepkg/...`）；外层包一层，像 pandas 那样 `raise ... from`
SCRIPT = """\
import ctypes
import os
import sys

if sys.platform != "win32":
    sys.platform = "win32"
    ctypes.FormatError = lambda code=None: {4551: "Blocked by policy.\\r\\n"}.get(code, "<no description>")
here = os.path.dirname(os.path.abspath(__file__))
site = os.path.join(here, "site")
sys.path.insert(0, site)
blocked = os.path.join(site, "fakepkg", "_libs", "parsing.pyd")
inner = ImportError(
    "DLL load failed while importing parsing: " + ctypes.FormatError(4551).strip(),
    name="parsing",
    path=blocked,
)
try:
    raise inner
except ImportError as exc:
    raise ImportError("fakepkg failed to import") from exc
"""

needs_worker = pytest.mark.skipif(
    bridgekit.USER_PYTHON is None, reason="找不到装有 matplotlib 的解释器"
)


@needs_worker
def test_safe_worker_end_to_end_reports_the_stable_code(tmp_path):
    from tavotto.engine import workdir

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "fig.py").write_text(SCRIPT, encoding="utf-8")
    workdir.set_mode(proj, workdir.MODE_SANDBOX)
    try:
        with pytest.raises(engine_pool.WorkerError) as err:
            engine_pool.build("fig.py", str(proj), "__main__")
    finally:
        engine_pool.shutdown_all(str(proj), wait=True)
    assert err.value.code == "module_blocked_by_os_policy", (err.value.code, str(err.value))
    params = engine_pool.recovery_params(err.value)
    assert params == {"policy": "app_control", "winerror": "4551", "module": "fakepkg"}
    assert str(proj) not in json.dumps(params)


@needs_worker
def test_native_bridge_end_to_end_carries_the_fact_on_the_exit_frame(tmp_path):
    """脚本在建第一张图之前就失败（多半是开头的 import）：到不了屏障，事实只能随 exit 帧带回。"""
    from tavotto.engine import bridge, nativesession

    proj = tmp_path / "proj"
    proj.mkdir()
    script = bridgekit.write(proj / "fig.py", SCRIPT)
    spec = bridge.spec_for(
        str(script), interpreter=bridgekit.USER_PYTHON, cwd=str(proj), project_root=str(proj)
    )
    saved = os.environ.pop("PYTHONPATH", None)
    try:
        sess = bridge.BridgeSession(spec, out_dir=tmp_path / "out")
        sess.start()
        try:
            exit_frame = sess.wait_event("exit")
        finally:
            sess.close()
    finally:
        if saved is not None:
            os.environ["PYTHONPATH"] = saved
    fact = exit_frame.get("os_policy_block")
    assert fact == {"winerror": 4551, "policy": "app_control", "module": "fakepkg"}, exit_frame
    # 桌面会话收到的就是这一帧：经 `_native_run_error` 换成与 safe 同一个稳定码
    assert _native_failure_of(nativesession, exit_frame).code == "module_blocked_by_os_policy"


def _native_failure_of(nativesession, exit_frame: dict):
    from tavotto import app as m

    session = nativesession.NativeSession(session_id="policy", descriptor={})
    session._on_frame({**exit_frame, nativesession.EVENT_KEY: "exit"})
    return m._native_run_error(session)


def test_native_session_keeps_the_exit_fact_privately_and_the_desktop_gets_the_code():
    """exit 帧上的事实私下留住（不进公开状态与事件历史），`_native_run_error` 换成稳定码；没有这条事实仍是脚本错误。"""
    from tavotto.engine import nativesession

    frame = {
        "code": 1,
        "figures": 0,
        "os_policy_block": {"winerror": 1260, "policy": "group_policy", "module": "fakepkg"},
    }
    err = _native_failure_of(nativesession, frame)
    assert err.code == "module_blocked_by_os_policy"
    assert engine_pool.recovery_params(err)["policy"] == "group_policy"
    session = nativesession.NativeSession(session_id="policy2", descriptor={})
    session._on_frame({**frame, nativesession.EVENT_KEY: "exit"})
    assert session.os_policy_block() == frame["os_policy_block"]
    assert "fakepkg" not in json.dumps(session.public_state())
    assert "fakepkg" not in json.dumps(list(session.events))
    plain = _native_failure_of(nativesession, {"code": 1, "figures": 0})
    assert plain.code == engine_pool.SCRIPT_ERROR_CODE


# --------------------------------------------------------------------------- 异常链遍历规则（与 traceback 一致；缺依赖即停）
def _policy_then(raiser) -> BaseException:
    """策略 ImportError 被捕获后，在 except 里由 `raiser(策略错误)` 抛出新异常；返回外层异常对象。"""
    try:
        try:
            raise _loader_error()
        except ImportError as err:
            raiser(err)
    except Exception as outer:  # noqa: BLE001
        return outer
    raise AssertionError("unreachable")


def _raise_missing_from_none(_err):
    raise ModuleNotFoundError("No module named 'fallback'", name="fallback") from None


def _raise_missing_implicit(_err):
    raise ModuleNotFoundError("No module named 'fallback'", name="fallback")


def _raise_runtime_from_none(_err):
    raise RuntimeError("x") from None


def _raise_runtime_implicit(_err):
    raise RuntimeError("x")


def _raise_c_ext_from(err):
    raise ImportError("C extension: not built") from err


def test_missing_module_after_handled_policy_error_from_none_is_not_blocked(on_windows):
    assert bridgeboot.os_policy_block_facts(_policy_then(_raise_missing_from_none)) == {}


def test_missing_module_with_implicit_context_still_stops_the_walk(on_windows):
    assert bridgeboot.os_policy_block_facts(_policy_then(_raise_missing_implicit)) == {}


def test_from_none_hides_the_handled_policy_error(on_windows):
    assert bridgeboot.os_policy_block_facts(_policy_then(_raise_runtime_from_none)) == {}


def test_unsuppressed_implicit_context_still_finds_the_policy_error(on_windows):
    assert (
        bridgeboot.os_policy_block_facts(_policy_then(_raise_runtime_implicit))["winerror"] == 4551
    )


def test_explicit_cause_policy_error_behind_c_extension_wrapper_counts(on_windows):
    assert bridgeboot.os_policy_block_facts(_policy_then(_raise_c_ext_from))["winerror"] == 4551


def test_explicit_cause_wins_over_context(on_windows):
    unrelated = ValueError("unrelated")  # 在 except 之外造：自己没有上下文

    def raiser(_err):
        raise RuntimeError("x") from unrelated

    assert bridgeboot.os_policy_block_facts(_policy_then(raiser)) == {}
