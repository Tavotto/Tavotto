"""发行构建判据（`engine/buildchannel.py`，ADR 0193 §三 / 0198 §八 / 0008 修订）。

看护三件事：① 判据本身（冻结 + 标记的取值表、标记只认冻结导入器装的那份）；② 发行构建下三个授权开发开关与 `--insecure-no-auth` 不起作用，
非发行构建的开发联调照旧；③ 打包侧确实写入并带上标记、发行链拒绝验收种类（AST / YAML 结构，不是子串）。
消费方测试只 patch 一个函数 `buildchannel.is_frozen`（「这个进程是冻结产物」）；判据自身的测试走注入参数与真实 import 路径。
"""

from __future__ import annotations

import ast
import base64
import hashlib
import importlib
import json
import sys
import time
from pathlib import Path

import pytest
import yaml

from tavotto.engine import buildchannel as bc, diagsend, license as lic, prohost, proinstall

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_channel  # noqa: E402

ECHO = Path(__file__).parent / "fixtures" / "pro_echo"
PROD = "https://license.tavotto.cn"
LOOPBACK = "http://127.0.0.1:9"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


# ---------------------------------------------------------------------------
# ① 判据
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("frozen", "marker", "release", "insecure_ok"),
    [
        (False, None, False, True),  # 源码 / pytest / wheel
        (False, "release", False, True),  # 非冻结：标记无意义
        (True, "release", True, False),
        (True, None, True, False),  # 冻结但标记缺失 = fail closed
        (True, "garbage", True, False),
        (True, "acceptance", False, True),  # 验收构建
    ],
)
def test_is_release_build_table(frozen, marker, release, insecure_ok):
    assert bc.is_release_build(frozen=frozen, marker=marker) is release


def test_real_inputs_in_this_process_are_not_release():
    assert bc.is_frozen() is False
    assert bc.is_release_build() is False
    assert bc.dev_licensing_allowed() is True and bc.insecure_no_auth_allowed() is True


def test_marker_must_come_from_the_frozen_importer(monkeypatch, tmp_path):
    """PYTHONPATH / 当前目录里同名的「acceptance」模块翻不掉发行判定：装它的不是冻结导入器。"""
    (tmp_path / f"{bc.MARKER_MODULE}.py").write_text(f'{bc.MARKER_ATTR} = "acceptance"\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop(bc.MARKER_MODULE, None)
    importlib.invalidate_caches()
    try:
        monkeypatch.setattr(bc, "is_frozen", lambda: True)
        assert bc._marker_channel() is None
        assert bc.is_release_build() is True
        assert bc.insecure_no_auth_allowed() is False
    finally:
        sys.modules.pop(bc.MARKER_MODULE, None)


# ---------------------------------------------------------------------------
# ② 消费方
# ---------------------------------------------------------------------------
@pytest.fixture
def lic_env(monkeypatch, tmp_path):
    monkeypatch.delenv(lic.ENV_HARD_OFF, raising=False)  # conftest 全局关着授权
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv(diagsend.ENV_DEV_LOOPBACK, raising=False)
    lic.reset_for_tests()
    yield
    lic.reset_for_tests()


def _install_self_signed_token(monkeypatch):
    """自己生成一把 Ed25519 密钥当「测试公钥」、签一张含全部功能键的令牌放进数据目录。"""
    from nacl import signing as nacl_signing

    sk = nacl_signing.SigningKey.generate()
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, _b64(bytes(sk.verify_key)))
    dev_pub = bytes(lic._signing_key(create=True).verify_key)
    iat = int(time.time())
    exp = iat + 86400
    payload = {
        "v": 1,
        "lid": "lic_abcdefghijklmn",
        "features": sorted(lic.FEATURES),
        "exp": exp,
        "iat": iat,
        "device": hashlib.sha256(dev_pub).hexdigest(),
        "refresh_after": iat + 3600,
        "offline_until": exp,
        "email_hint": "x***@example.com",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    lic._save({"payload": _b64(raw), "sig": _b64(sk.sign(raw).signature), "kid": "test-self"})


def _all_features() -> dict[str, bool]:
    """经 `status()` 读（`license.has` 只许登记的功能模块调用，tests/test_license_callsites.py）。"""
    granted = set(lic.status().get("features") or [])
    return {f: f in granted for f in sorted(lic.FEATURES)}


def test_self_signed_token_unlocks_nothing_on_the_production_host(lic_env, monkeypatch):
    """复现的绕过：正式主机 + 自己的测试公钥。非冻结也不再成立（只认回环开发端点）。"""
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", True)
    monkeypatch.setenv(lic.ENV_ENDPOINT, PROD)
    _install_self_signed_token(monkeypatch)
    assert lic.enabled()
    assert not any(_all_features().values())


@pytest.mark.parametrize("frozen", [False, True])
def test_self_signed_token_on_loopback_only_in_a_non_frozen_process(lic_env, monkeypatch, frozen):
    monkeypatch.setenv(diagsend.ENV_DEV_LOOPBACK, "1")
    monkeypatch.setenv(lic.ENV_ENDPOINT, LOOPBACK)
    monkeypatch.setattr(bc, "is_frozen", lambda: frozen)
    _install_self_signed_token(monkeypatch)
    got = _all_features()
    assert len(got) == 7
    assert all(got.values()) is (not frozen)
    assert any(got.values()) is (not frozen)


@pytest.mark.parametrize("frozen", [False, True])
def test_pro_dir_and_release_key_follow_the_same_predicate(lic_env, monkeypatch, frozen):
    monkeypatch.setenv(diagsend.ENV_DEV_LOOPBACK, "1")
    monkeypatch.setenv(lic.ENV_ENDPOINT, LOOPBACK)
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(ECHO))
    monkeypatch.setenv(proinstall.ENV_TEST_RELEASE_PUBKEY, _b64(b"\x01" * 32))
    monkeypatch.setattr(bc, "is_frozen", lambda: frozen)
    assert (prohost.locate() == ECHO) is (not frozen)
    assert (proinstall._release_pubkey(proinstall.TEST_KID) is not None) is (not frozen)


def test_pro_dir_ignored_on_the_production_host_even_when_not_frozen(lic_env, monkeypatch):
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", True)
    monkeypatch.setenv(lic.ENV_ENDPOINT, PROD)
    monkeypatch.setenv(prohost.ENV_PRO_DIR, str(ECHO))
    monkeypatch.setenv(proinstall.ENV_TEST_RELEASE_PUBKEY, _b64(b"\x01" * 32))
    assert prohost.locate() is None
    assert proinstall._release_pubkey(proinstall.TEST_KID) is None


@pytest.mark.parametrize("dev", [False, True])
def test_component_env_drops_license_and_pro_switches_unless_dev_loopback(
    lic_env, monkeypatch, dev
):
    if dev:
        monkeypatch.setenv(diagsend.ENV_DEV_LOOPBACK, "1")
        monkeypatch.setenv(lic.ENV_ENDPOINT, LOOPBACK)
    else:
        monkeypatch.setenv(lic.ENV_ENDPOINT, PROD)
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, "x")
    monkeypatch.setenv(proinstall.ENV_TEST_RELEASE_PUBKEY, "y")
    monkeypatch.setenv("TAVOTTO_PRO_SOMETHING", "z")
    monkeypatch.setenv("UNRELATED_VAR", "keep")
    cmd = prohost._command(ECHO)
    assert cmd is not None
    env = cmd[1]
    assert env["UNRELATED_VAR"] == "keep" and env["TAVOTTO_DATA_DIR"]
    leaked = [k for k in env if k.startswith(("TAVOTTO_LICENSE_", "TAVOTTO_PRO_"))]
    assert bool(leaked) is dev


@pytest.mark.parametrize("via", ["flag", "env"])
def test_release_build_refuses_insecure_no_auth_before_any_side_effect(
    monkeypatch, tmp_path, via, capsys
):
    from tavotto import app

    monkeypatch.setattr(bc, "is_frozen", lambda: True)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("TAVOTTO_INSECURE_NO_AUTH", raising=False)
    argv = ["tavotto", "--no-browser"]
    if via == "flag":
        argv.append("--insecure-no-auth")
    else:
        monkeypatch.setenv("TAVOTTO_INSECURE_NO_AUTH", "1")
    monkeypatch.setattr(sys, "argv", argv)

    def boom(*_a, **_k):
        raise AssertionError("启动副作用不该在拒绝之前发生")

    monkeypatch.setattr(app.engine_msixmigrate, "run_once", boom)
    monkeypatch.setattr(app, "claim_port", boom)
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 2
    assert "不支持关闭本地会话认证" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# ③ 打包侧
# ---------------------------------------------------------------------------
def _module_ast(rel: str) -> ast.Module:
    return ast.parse((ROOT / rel).read_text(encoding="utf-8"))


def _kw(call: ast.Call, name: str):
    return next(k.value for k in call.keywords if k.arg == name)


def test_spec_puts_the_marker_into_the_analysis():
    tree = _module_ast("packaging/tavotto.spec")
    analysis = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Analysis"
    )
    pathex = _kw(analysis, "pathex")
    assert any(
        isinstance(e, ast.Call)
        and [getattr(x, "id", None) for x in e.args] == ["BUILD_CHANNEL_DIR"]
        for e in pathex.elts
    )
    hidden = _kw(analysis, "hiddenimports")
    assert any(isinstance(e, ast.Constant) and e.value == bc.MARKER_MODULE for e in hidden.elts)
    # BUILD_CHANNEL_DIR 来自 build_channel.prepare（写标记的那个函数）
    assign = next(
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Tuple)
        and [t.id for t in n.targets[0].elts] == ["BUILD_CHANNEL_DIR", "BUILD_CHANNEL"]
    )
    assert getattr(assign.value.func, "id", "") == "_prepare_build_channel"
    imp = next(
        n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "build_channel"
    )
    assert [(a.name, a.asname) for a in imp.names] == [("prepare", "_prepare_build_channel")]


def test_prepare_writes_an_importable_marker(tmp_path, monkeypatch):
    for channel in bc.CHANNELS:
        d, got = build_channel.prepare(tmp_path / channel, {bc.ENV_BUILD_CHANNEL: channel})
        assert got == channel
        sys.modules.pop(bc.MARKER_MODULE, None)
        monkeypatch.syspath_prepend(str(d))
        importlib.invalidate_caches()
        try:
            assert getattr(importlib.import_module(bc.MARKER_MODULE), bc.MARKER_ATTR) == channel
        finally:
            sys.modules.pop(bc.MARKER_MODULE, None)
            monkeypatch.undo()


def test_default_channel_is_release_and_unknown_aborts():
    assert build_channel.resolve_channel({}) == bc.CHANNEL_RELEASE
    assert build_channel.resolve_channel({bc.ENV_BUILD_CHANNEL: "  "}) == bc.CHANNEL_RELEASE
    with pytest.raises(SystemExit):
        build_channel.resolve_channel({bc.ENV_BUILD_CHANNEL: "debug"})


def test_release_chain_refuses_the_acceptance_channel():
    build_channel.release_chain_guard({})
    with pytest.raises(SystemExit):
        build_channel.release_chain_guard({bc.ENV_BUILD_CHANNEL: bc.CHANNEL_ACCEPTANCE})
    main = next(
        n
        for n in _module_ast("scripts/build_desktop.py").body
        if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    calls = [
        c.func.id
        for c in ast.walk(main)
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
    ]
    assert "release_chain_guard" in calls
    # 且对刚打出来的 cli 真产物做自报探针
    consts = [
        c.value for c in ast.walk(main) if isinstance(c, ast.Constant) and isinstance(c.value, str)
    ]
    assert "--build-channel-selftest" in consts


def test_entry_answers_the_selftest_flag():
    main = next(
        n
        for n in _module_ast("packaging/entry.py").body
        if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    flags = [
        c.value
        for c in ast.walk(main)
        if isinstance(c, ast.Constant) and c.value == "--build-channel-selftest"
    ]
    assert flags


def _env_keys(node) -> set[str]:
    """一个 workflow 文档里**所有位置**（工作流 / job / step）声明的 env 键。"""
    found: set[str] = set()
    if isinstance(node, dict):
        env = node.get("env")
        if isinstance(env, dict):
            found |= set(map(str, env))
        for v in node.values():
            found |= _env_keys(v)
    elif isinstance(node, list):
        for v in node:
            found |= _env_keys(v)
    return found


def test_only_the_ci_windows_exe_leg_declares_the_acceptance_channel():
    wf = ROOT / ".github" / "workflows"
    declaring = []
    for f in sorted(wf.glob("*.yml")):
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
        if bc.ENV_BUILD_CHANNEL in _env_keys(doc):
            declaring.append(f.name)
    # post-merge-suite.yml 是 ci.yml 那条腿的生成镜像（tests/test_post_merge_suite.py 逐步对拍）。
    # 发行链（desktop-tauri / release-publish / nightly）都不声明
    assert declaring == ["ci.yml", "post-merge-suite.yml"]
    doc = yaml.safe_load((wf / "ci.yml").read_text(encoding="utf-8"))
    hits = []
    for job_id, job in doc["jobs"].items():
        for step in job.get("steps", []):
            env = step.get("env") or {}
            if bc.ENV_BUILD_CHANNEL in env:
                hits.append(
                    (
                        job_id,
                        env[bc.ENV_BUILD_CHANNEL],
                        "pyinstaller packaging/tavotto.spec" in step.get("run", ""),
                    )
                )
    assert hits == [("windows-exe-smoke", bc.CHANNEL_ACCEPTANCE, True)]
