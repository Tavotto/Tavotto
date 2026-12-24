"""测试版与正式版并存：身份与数据（ADR 0234 第一期）。

主语是**产品真入口的行为**：两版各自的目录在哪、测试版碰不碰正式版的东西（授权共用、清单 / 编辑器配置 / 更新 / 链接协议不碰）。
通道只在 `engine/brand.CHANNEL` 读一次，用例把它换成 `beta` 就等于在跑测试版。
"""

from __future__ import annotations

import importlib.util
import json
import multiprocessing
import os
import plistlib
import re
import sys
import types
from pathlib import Path

import pytest

from tavotto.engine import (
    brand,
    buildchannel as bc,
    cli,
    codexinstall,
    config,
    handoff,
    hostconnect,
    license as lic,
    locate,
    msixmigrate,
    updater,
)

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "src-tauri"
sys.path.insert(0, str(ROOT / "scripts"))
import build_channel  # noqa: E402
import build_desktop  # noqa: E402

STABLE_CONF = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
BETA_CONF = json.loads((TAURI / "tauri.beta.conf.json").read_text(encoding="utf-8"))


@pytest.fixture
def beta(monkeypatch):
    monkeypatch.setattr(brand, "CHANNEL", brand.CHANNEL_BETA)


@pytest.fixture
def home(monkeypatch, tmp_path):
    """真实的默认目录规则，落在临时家目录里（不设覆盖变量，否则两版会被指到同一处）。"""
    for name in ("TAVOTTO_CONFIG_DIR", "TAVOTTO_DATA_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("APPDATA", str(h / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(h / "Local"))
    return h


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


# ---------------------------------------------------------------------------
# 通道从哪来
# ---------------------------------------------------------------------------
def test_source_tree_is_stable_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv(bc.ENV_PRODUCT_CHANNEL, "beta")
    assert bc.product_channel() == "stable" and brand.CHANNEL == brand.CHANNEL_STABLE
    assert (brand.CHANNEL_STABLE, brand.CHANNEL_BETA) == bc.PRODUCT_CHANNELS


class PyiFrozenLoader:
    """只借名字：判据认的是装载器类名。"""


@pytest.mark.parametrize(
    ("value", "loader", "want"),
    [
        ("beta", PyiFrozenLoader(), "beta"),
        ("stable", PyiFrozenLoader(), "stable"),
        ("nightly", PyiFrozenLoader(), "stable"),
        (None, PyiFrozenLoader(), "stable"),
        ("beta", object(), "stable"),  # 不是编进包的同名模块（PYTHONPATH）翻不动
    ],
)
def test_frozen_channel_comes_only_from_the_embedded_marker(monkeypatch, value, loader, want):
    mod = types.ModuleType(bc.MARKER_MODULE)
    mod.__spec__ = types.SimpleNamespace(loader=loader, name=bc.MARKER_MODULE)
    setattr(mod, bc.MARKER_ATTR, bc.CHANNEL_RELEASE)
    if value is not None:
        setattr(mod, bc.PRODUCT_MARKER_ATTR, value)
    monkeypatch.setitem(sys.modules, bc.MARKER_MODULE, mod)
    monkeypatch.setattr(bc, "is_frozen", lambda: True)
    monkeypatch.setenv(bc.ENV_PRODUCT_CHANNEL, "beta")  # 运行时不看环境变量
    assert bc.product_channel() == want
    assert bc.is_release_build() is True  # 测试版同样是发行构建：开发开关照样不认


def test_packaging_writes_the_product_channel_into_the_marker(tmp_path):
    env = {bc.ENV_PRODUCT_CHANNEL: "beta"}
    d, kind = build_channel.prepare(tmp_path, env)
    ns: dict = {}
    exec((d / f"{bc.MARKER_MODULE}.py").read_text(encoding="utf-8"), ns)
    assert (kind, ns[bc.MARKER_ATTR], ns[bc.PRODUCT_MARKER_ATTR]) == ("release", "release", "beta")
    assert build_channel.resolve_product_channel({}) == "stable"
    with pytest.raises(SystemExit):
        build_channel.resolve_product_channel({bc.ENV_PRODUCT_CHANNEL: "nightly"})
    assert build_desktop.tauri_channel_config("stable") == []
    assert build_desktop.tauri_channel_config("beta") == [
        "--config",
        str(TAURI / "tauri.beta.conf.json"),
    ]


def test_brand_still_loads_by_path_without_the_package():
    """`plugin_publish.py` 按路径单独装载 brand.py：没有包上下文也要装得起来。"""
    spec = importlib.util.spec_from_file_location(
        "_brand_by_path", ROOT / "src/tavotto/engine/brand.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.CHANNEL == "stable" and mod.REPO_URL == brand.REPO_URL


# ---------------------------------------------------------------------------
# 身份同源：两个通道逐一比对
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("channel", "conf"), [("stable", STABLE_CONF), ("beta", BETA_CONF)])
def test_shell_and_engine_agree_on_the_identity(channel, conf):
    assert conf["identifier"] == brand.desktop_bundle_id(channel)
    assert conf["productName"] == conf["mainBinaryName"] == brand.display_name(channel)


def test_the_two_channels_share_no_identity():
    for key in ("identifier", "productName", "mainBinaryName"):
        assert STABLE_CONF[key] != BETA_CONF[key]
    assert brand.app_dir_name("stable") != brand.app_dir_name("beta")
    assert (
        brand.app_dir_name("beta", lower=True),
        brand.app_dir_name("stable", lower=True),
    ) == ("tavotto-beta", "tavotto")


def test_beta_overlay_has_no_update_source_and_no_link_scheme():
    assert BETA_CONF["plugins"]["updater"]["endpoints"] == []
    assert BETA_CONF["bundle"]["createUpdaterArtifacts"] is False
    overlay = TAURI / BETA_CONF["bundle"]["macOS"]["infoPlist"]
    assert plistlib.loads(overlay.read_bytes())["CFBundleURLTypes"] == []
    for icon in [
        *BETA_CONF["bundle"]["icon"],
        BETA_CONF["bundle"]["windows"]["nsis"]["installerIcon"],
    ]:
        beta_icon = (TAURI / icon).resolve()
        assert beta_icon.is_file(), icon
        assert beta_icon.read_bytes() not in [
            (TAURI / i).resolve().read_bytes() for i in STABLE_CONF["bundle"]["icon"]
        ]


# ---------------------------------------------------------------------------
# 数据分开，授权共用
# ---------------------------------------------------------------------------
def test_config_and_data_dirs_are_separate(home, monkeypatch):
    stable = config.config_dir(), config.data_dir()
    monkeypatch.setattr(brand, "CHANNEL", "beta")
    beta_dirs = config.config_dir(), config.data_dir()
    assert not set(stable) & set(beta_dirs)
    for s, b in zip(stable, beta_dirs, strict=True):
        assert s.parent == b.parent and s not in b.parents and b not in s.parents
        assert b.name in ("Tavotto Beta", "tavotto-beta")


def test_env_overrides_still_win_on_beta(beta, monkeypatch, tmp_path):
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "d"))
    assert (config.config_dir(), config.data_dir()) == (tmp_path / "c", tmp_path / "d")


def test_license_store_is_the_stable_one_on_both_channels(home, monkeypatch):
    pytest.importorskip("nacl")
    first = lic.sign_body({"op": "activate", "ts": 1})["device_pub"]
    where = lic._key_path()
    monkeypatch.setattr(brand, "CHANNEL", "beta")
    assert lic._key_path() == where and lic._token_path().parent == where.parent
    assert where.is_relative_to(config.data_dir(channel="stable"))
    assert not where.is_relative_to(config.data_dir())
    assert lic.sign_body({"op": "activate", "ts": 1})["device_pub"] == first


def _first_use(env: dict, barrier, out) -> None:
    os.environ.update(env)
    from tavotto.engine import license as child_lic

    real = child_lic.atomicio.write_bytes

    def slow(path, data, *, mode=None):
        import time

        time.sleep(0.3)  # 把「判断没有密钥」与「写下密钥」之间拉开：没有锁时两个进程必然都生成
        return real(path, data, mode=mode)

    child_lic.atomicio.write_bytes = slow
    barrier.wait(30)
    out.put(child_lic.sign_body({"op": "activate", "ts": 1})["device_pub"])


def test_two_apps_activating_at_once_end_up_with_one_device_key(tmp_path):
    """两个应用同时首次激活：只许有一把密钥，否则多占一个设备名额、令牌对不上。"""
    pytest.importorskip("nacl")
    env = {"TAVOTTO_DATA_DIR": str(tmp_path / "d"), "TAVOTTO_CONFIG_DIR": str(tmp_path / "c")}
    ctx = multiprocessing.get_context("spawn")
    barrier, out = ctx.Barrier(2), ctx.Queue()
    procs = [ctx.Process(target=_first_use, args=(env, barrier, out)) for _ in range(2)]
    for p in procs:
        p.start()
    try:
        keys = {out.get(timeout=60) for _ in procs}
    finally:
        for p in procs:
            p.join(30)
            if p.is_alive():
                p.kill()
    assert len(keys) == 1


def test_msix_leftovers_are_looked_up_under_the_running_channel(home, monkeypatch):
    cache = home / "Local" / "Packages" / "OpenAI.Codex_x" / "LocalCache"
    (cache / "Local" / "Tavotto").mkdir(parents=True)
    monkeypatch.setattr(msixmigrate, "_is_windows", lambda: True)
    assert len(msixmigrate.sources()) == 1
    monkeypatch.setattr(brand, "CHANNEL", "beta")
    assert msixmigrate.sources() == []  # 测试版不把正式版的旧数据搬进自己目录


# ---------------------------------------------------------------------------
# 测试版不碰正式版的安装清单与编辑器配置
# ---------------------------------------------------------------------------
def test_beta_neither_writes_nor_removes_the_install_manifest(home, monkeypatch, capsys):
    path = Path(locate.write_manifest({"version": "1.0.3", "source": "installer"}))
    before = path.read_bytes()
    monkeypatch.setattr(brand, "CHANNEL", "beta")
    assert locate.manifest_path() == str(path)  # 外部发现恒指正式版
    assert locate.refresh_manifest() is None and locate.remove_manifest() is False
    with pytest.raises(OSError, match="beta_channel"):
        locate.write_manifest({"version": "x"})
    for flag in ("--write-manifest", "--remove-manifest"):  # 安装器 / 卸载器走的就是这两条
        cli.doctor(["--json", flag])
        got = json.loads(capsys.readouterr().out)["manifest"]
        assert (got["action"], got["code"]) == ("skipped", "beta_channel")
        assert not got["written"] and not got["removed"]
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "argv",
    [
        ["connect", "cursor"],
        ["connect", "cursor", "--force-skill"],
        ["disconnect", "cursor"],
        ["disconnect-all"],
        ["sync", "--upgrade-plugins"],
        ["connect", "codex"],
        ["disconnect", "codex"],
        ["list"],
    ],
)
def test_beta_hosts_command_never_touches_editor_config(home, beta, monkeypatch, capsys, argv):
    cursor = home / ".cursor" / "mcp.json"
    cursor.parent.mkdir()
    # 正式版接好的那一条，而且指向已经不在的程序：`sync` 在正式版里会去「修」它
    cursor.write_text(
        '{"mcpServers":{"tavotto":{"command":"/gone/tavotto-cli","args":["mcp"]}}}',
        encoding="utf-8",
    )
    before = _tree(home)
    monkeypatch.setattr(
        codexinstall, "_codex_run", lambda *a, **k: pytest.fail("测试版不许动 Codex 的配置")
    ) if argv != ["list"] else None
    rc = hostconnect.cli([*argv, "--json"])
    out = json.loads(capsys.readouterr().out)
    assert _tree(home) == before
    if argv[0] in ("connect", "disconnect"):
        assert rc == 1 and out["error_code"] == "beta_channel"
    else:
        assert rc == 0 and out["ok"]


@pytest.mark.parametrize("action", ["install", "upgrade", "uninstall"])
def test_beta_never_runs_the_codex_installer(beta, monkeypatch, capsys, action):
    monkeypatch.setattr(codexinstall, "_codex_run", lambda *a, **k: pytest.fail("不许跑 codex"))
    assert codexinstall.cli([action, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "beta_channel"


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_bundled_cli_finds_its_own_shell_and_outside_discovery_stays_stable(beta, system):
    mac = system == "darwin"
    root = "/Applications/Tavotto Beta.app" if mac else "C:\\Apps\\Tavotto Beta"
    sep = "/" if mac else "\\"
    resources = sep.join([root, "Contents", "Resources"]) if mac else root
    shell = locate.desktop_exe_for(root, system=system, name="Tavotto Beta")
    cli = sep.join([resources, "sidecar", "Tavotto", "tavotto-cli" + ("" if mac else ".exe")])
    me = locate.describe_self(
        executable=cli,
        frozen=True,
        system=system,
        version="1",
        isfile={shell, cli}.__contains__,
    )
    assert (me["desktop"], me["install_dir"]) == (shell, root)
    assert "Beta" not in locate.desktop_exe_for("x", system=system)


# ---------------------------------------------------------------------------
# 更新与应用名
# ---------------------------------------------------------------------------
def test_beta_updater_never_goes_online(home, beta, monkeypatch):
    monkeypatch.setattr(updater, "_fetch_latest_release", lambda: pytest.fail("不许联网"))
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: pytest.fail("不许升级"))
    got = updater.check(force=True)
    assert got["update_available"] is False and got["code"] == "beta_channel"
    assert updater.apply_upgrade()["ok"] is False


@pytest.mark.parametrize("desktop", [True, False])
def test_update_status_carries_the_channel_in_both_modes(home, beta, monkeypatch, desktop):
    """设置页靠这两个字段决定显示什么：桌面与浏览器模式走的是两个分支，都要带。"""
    from tavotto import app as app_module

    monkeypatch.setitem(app_module.app.config, "TAVOTTO_DESKTOP_MODE", desktop)
    got = app_module.app.test_client().get("/api/update/check").get_json()
    assert (got["channel"], got["app_name"]) == ("beta", "Tavotto Beta")


def test_version_endpoint_reports_the_channel(monkeypatch):
    from tavotto import app as app_module

    client = app_module.app.test_client()
    got = client.get("/api/version").get_json()
    assert (got["channel"], got["app_name"]) == ("stable", "Tavotto")
    monkeypatch.setattr(brand, "CHANNEL", "beta")
    got = client.get("/api/version").get_json()
    assert (got["channel"], got["app_name"]) == ("beta", "Tavotto Beta")


def test_sidecar_log_path_follows_the_channel(beta):
    got = handoff.sidecar_log_path(system="darwin", environ={"HOME": "/Users/x"})
    assert got == "/Users/x/Library/Logs/com.tavotto.tavotto.beta/sidecar.log"


# ---------------------------------------------------------------------------
# Windows 安装器：同一份模板打两版，测试版那一遍不许碰正式版
# ---------------------------------------------------------------------------
NSI = (TAURI / "windows" / "installer.nsi").read_text(encoding="utf-8")


def _nsi_code(bundle_id: str) -> list[str]:
    """按 `TAVOTTO_STABLE` 展开后的非注释行（别的条件编译原样留着）。"""
    out: list[str] = []
    stack: list[bool | None] = []  # None = 别的条件块
    stable = bundle_id == brand.desktop_bundle_id("stable")
    for raw in NSI.splitlines():
        line = raw.strip()
        if line.startswith(";"):
            continue
        if re.match(r"!if", line):
            stack.append(stable if line == "!ifdef TAVOTTO_STABLE" else None)
        elif line == "!else" and stack and stack[-1] is not None:
            stack[-1] = not stack[-1]
        elif line == "!endif":
            stack.pop()
        if all(v is not False for v in stack):
            out.append(line)
    assert not stack
    return out


def test_installer_template_knows_which_id_is_stable():
    assert f'!if "${{BUNDLEID}}" == "{brand.desktop_bundle_id("stable")}"' in NSI


def test_beta_installer_leaves_the_stable_app_alone():
    stable, beta_code = (_nsi_code(brand.desktop_bundle_id(c)) for c in ("stable", "beta"))
    writes = [x for x in stable if x.startswith('WriteRegStr SHCTX "Software\\Classes\\tavotto')]
    kills = [x for x in stable if "KillProcessCurrentUser" in x and "tavotto-cli.exe" in x]
    assert len(writes) == 4 and kills  # 正式版那一遍两样都在，下面的「没有」才有意义
    assert not set(writes) & set(beta_code)
    assert not set(kills) & set(beta_code)


def test_installer_never_hardcodes_the_stable_app_directory():
    """目录、注册表项、快捷方式都要从 `PRODUCTNAME` 来；`sidecar\\Tavotto` 是包内目录，两版相同。"""
    hits = [
        x
        for x in _nsi_code(brand.desktop_bundle_id("beta"))
        if re.search(r"\\Tavotto(?![\w}])", x.replace("sidecar\\Tavotto", ""))
    ]
    assert not hits
