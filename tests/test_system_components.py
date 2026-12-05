"""系统组件清单 + `install_system_component` / `ask_user_to_install`（ADR 0221 §九-3，第 12 期）。

判据的主语：**有没有下载 / 有没有启动安装器 / 启动时的路径与参数 / 弹了什么卡**。一律不碰真实网络、不提权、不下载、不运行任何安装器、
不读真实注册表：下载、签名校验、文件锁、ShellExecuteEx、注册表 / 命令验证全部是 `SystemComponentHooks` 里的桩；autouse 夹具再把真实实现
换成「被调到就失败」，防止哪条路径漏注入时悄悄真干。所有 Windows 真实路径（ctypes / winreg / PowerShell）**未在本机执行**，待 Windows Lab。
"""

from __future__ import annotations

import copy
import json
import os
import threading
import urllib.error
from contextlib import contextmanager
from pathlib import Path

import pytest

import test_fixtools as _tf
from tavotto.engine import syscomponents as sc
from tavotto.engine.fixtools import REGISTRY, STAGE_OF_TOOL, command as fixcommand

box = _tf.box
make_ctx, call = _tf.make_ctx, _tf.call

_REAL_DOWNLOAD = sc.default_download
_REAL_OPENER = sc._opener
GOOD_SIG = {
    "status": "Valid",
    "subject": "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US",
    "root_subject": "CN=Microsoft Root Certificate Authority 2011, O=Microsoft Corporation, C=US",
    "root_sha1": "8F43288AD272F3103B6FB1428485EA3014C0BCFE",
}


class RealPathReached(BaseException):
    """BaseException：产品代码里到处是 `except Exception`，AssertionError 会被当成「这一步失败」吞掉，测试照样绿。"""


@pytest.fixture(autouse=True)
def _nothing_real_runs(monkeypatch):
    """真实的下载 / 提权 / 签名 / 子进程路径被调到 = 测试漏注入了：抛 BaseException 穿过所有 `except Exception`，且收尾再断言一次。"""
    reached: list[str] = []

    def guard(name):
        def boom(*_a, **_k):
            reached.append(name)
            raise RealPathReached(name)

        return boom

    for name in (
        "default_download",
        "default_check_signature",
        "default_launch_elevated",
        "_run_real",
    ):
        monkeypatch.setattr(sc, name, guard(name))
    yield
    assert reached == [], f"a real path was reached: {reached}"


@pytest.fixture(autouse=True)
def _no_real_interpreter_resolution(monkeypatch):
    """`ask_user_to_install` / `install_system_component` 取「此刻项目用的解释器」走 `pool.resolve_worker_python`：
    默认桩成「解析不出来」（回退会话快照），绝不读用户真实设置、不探测真实解释器。"""
    from tavotto.engine import pool

    def unresolved(*_a, **_k):
        raise pool.WorkerError("stubbed")

    monkeypatch.setattr(pool, "resolve_worker_python", unresolved)


class Fake:
    """一整套桩 + 调用顺序记录。`installed` 是一个队列：每次 verify 弹一个（最后一个重复）。"""

    def __init__(
        self, tmp_path, platform="windows", installed=(False, True), sig=None, launch=None
    ):
        self.calls: list[tuple] = []
        self.platform_name = platform
        self.installed = list(installed)
        self.sig = GOOD_SIG if sig is None else sig
        self.launch_result = launch or {"state": "done", "exit_code": 0}
        self.root = tmp_path / "work"
        self.download_error: sc.DownloadError | None = None
        self.lock_error = False
        self.sig_error = False
        self.swap_after_check = False
        self.release: dict = {"ID": "ubuntu", "ID_LIKE": "debian"}
        self.commands: list[list[str]] = []
        self.sleeps: list[float] = []
        self.clock = 0.0
        self.last_path: Path | None = None
        self.hooks = sc.SystemComponentHooks(
            platform=lambda: self.platform_name,
            verify=self._verify,
            download=self._download,
            lock_file=self._lock,
            check_signature=self._check,
            launch_elevated=self._launch,
            run_command=self._run,
            os_release=lambda: self.release,
            sleep=self._sleep,
            monotonic=lambda: self.clock,
            work_root=lambda: self.root,
        )

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]

    def _verify(self, comp, python):
        self.calls.append(("verify", comp.id))
        return self.installed.pop(0) if len(self.installed) > 1 else self.installed[0]

    def _download(self, source, dest, cancel):
        self.calls.append(("download", source["url"], dest))
        if self.download_error is not None:
            raise self.download_error
        dest.write_bytes(b"MZ" + b"\0" * 100)
        self.last_path = dest

    @contextmanager
    def _lock(self, path):
        if self.lock_error:
            raise OSError("busy")
        self.calls.append(("lock", path))
        try:
            yield
        finally:
            self.calls.append(("unlock", path))

    def _check(self, path, spec):
        self.calls.append(("check_signature", path))
        if self.sig_error:
            raise OSError("powershell failed")
        if self.swap_after_check:
            path.write_bytes(b"MZ-swapped")
        return self.sig

    def _launch(self, path, args, wait_s):
        self.calls.append(("launch", path, list(args), wait_s))
        return self.launch_result

    def _run(self, argv, timeout_s):
        self.commands.append(list(argv))
        self.calls.append(("run", tuple(argv)))
        return 0, ""

    def _sleep(self, s):
        self.sleeps.append(s)
        self.clock += s


def ctx_with(box, fake, *, answer="yes", locale="en-US", **kw):
    cards: list[dict] = []

    def ask(card):
        cards.append(card)
        return {"answer": answer}

    ctx = make_ctx(box, ask=ask, locale=locale, **kw)
    ctx.system_components = fake.hooks
    return ctx, cards


# =========================================================================== 清单
def test_the_bundled_manifest_is_closed_and_valid():
    m = sc.load_manifest()
    assert set(m) == {
        "vcredist_x64",
        "xcode_clt",
        "msvc_build_tools",
        "c_compiler",
        "python_headers",
        "r_runtime",
    }
    assert {i for i, c in m.items() if c.mode == "auto"} == {"vcredist_x64", "xcode_clt"}
    assert m["vcredist_x64"].platforms == ("windows",)
    assert m["xcode_clt"].platforms == ("macos",)
    assert m["c_compiler"].platforms == m["python_headers"].platforms == ("linux",)
    # R 本身（ADR 0221 修订 §十二-3）：三个平台都只请用户来装，复验与「用 R 运行」找 Rscript 同一个函数
    r = m["r_runtime"]
    assert r.mode == sc.MODE_MANUAL and set(r.platforms) == {"windows", "macos", "linux"}
    assert r.verify == {"kind": "rscript"}
    assert r.manual == {"url": "https://cran.r-project.org/"}
    v = m["vcredist_x64"]
    assert v.source["url"].startswith("https://")
    assert v.source["signer"]["subject_cn"] == "Microsoft Corporation"
    assert v.elevation == {
        "kind": "shell_runas",
        "args": ["/install", "/quiet", "/norestart"],
        "wait_s": 300,
    }
    assert v.verify["key"] == "SOFTWARE\\Microsoft\\VisualStudio\\14.0\\VC\\Runtimes\\x64"
    for c in m.values():
        assert c.title_zh and c.title_en and c.why_zh and c.why_en
        assert c.mode == sc.MODE_AUTO or c.elevation is None  # 手动项绝不带提权


def test_ids_line_up_with_the_source_build_closed_set_when_that_module_exists():
    """第 9 期的 `sourcebuild.COMPONENT_*` 与本清单的 id 同源；该模块还没合进来时只钉清单自己的 id。"""
    try:
        from tavotto.engine import sourcebuild
    except ImportError:
        pytest.skip("engine/sourcebuild.py（第 9 期）还没在这条基线上")
    ids = {
        sourcebuild.COMPONENT_MSVC,
        sourcebuild.COMPONENT_XCODE_CLT,
        sourcebuild.COMPONENT_C_COMPILER,
        sourcebuild.COMPONENT_PYTHON_HEADERS,
    }
    assert ids <= set(sc.load_manifest())


def _doc():
    return json.loads(sc.manifest_path().read_text("utf-8"))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(schema=2),
        lambda d: d["components"][0].update(surprise=1),
        lambda d: d["components"].append(copy.deepcopy(d["components"][0])),
        lambda d: d["components"][0]["source"].update(
            url="http://aka.ms/vs/17/release/vc_redist.x64.exe"
        ),
        lambda d: d["components"][0]["source"].update(
            redirect_hosts=["download.visualstudio.microsoft.com"]
        ),
        lambda d: d["components"][0]["source"]["signer"].update(root_cn=[]),
        lambda d: d["components"][0]["elevation"].update(args=["/install; calc"]),
        lambda d: d["components"][0]["elevation"].update(kind="shell"),
        lambda d: d["components"][0].update(platforms=["macos"]),
        lambda d: d["components"][2].update(
            elevation={"kind": "shell_runas", "args": [], "wait_s": 30}
        ),
        lambda d: d["components"][0]["verify"].update(kind="shell"),
        lambda d: d["components"][1]["elevation"].update(argv=["xcode-select", "--install"]),
    ],
)
def test_a_manifest_that_is_not_closed_is_refused_whole(mutate):
    d = _doc()
    mutate(d)
    with pytest.raises(ValueError):
        sc.validate_manifest(d)


def test_an_unreadable_manifest_means_no_components(tmp_path, monkeypatch):
    bad = tmp_path / "m.json"
    bad.write_text("{not json", "utf-8")
    with pytest.raises(ValueError):
        sc.load_manifest(bad)
    monkeypatch.setattr(sc, "manifest_path", lambda: bad)
    assert sc.component_ids() == ()


# =========================================================================== 签名判定
def test_a_matching_signature_passes():
    spec = sc.load_manifest()["vcredist_x64"].source["signer"]
    assert sc.judge_signature(GOOD_SIG, spec) is None


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        ({"status": "NotSigned"}, sc.CODE_SIGNATURE_INVALID),
        ({"status": "HashMismatch"}, sc.CODE_SIGNATURE_INVALID),
        ({"status": "UnknownError"}, sc.CODE_SIGNATURE_INVALID),
        ({"status": None}, sc.CODE_SIGNATURE_CHECK_FAILED),
        (
            {"subject": "CN=Microsoft Corporation Ltd, O=Microsoft Corporation"},
            sc.CODE_SIGNER_MISMATCH,
        ),
        ({"subject": "CN=Evil, O=Microsoft Corporation"}, sc.CODE_SIGNER_MISMATCH),
        ({"subject": "CN=Microsoft Corporation, O=Someone Else"}, sc.CODE_SIGNER_MISMATCH),
        (
            {"subject": "CN=Microsoft Corporation, CN=Other, O=Microsoft Corporation"},
            sc.CODE_SIGNER_MISMATCH,
        ),
        ({"subject": "O=Microsoft Corporation"}, sc.CODE_SIGNER_MISMATCH),
        ({"subject": ""}, sc.CODE_SIGNER_MISMATCH),
        ({"root_subject": "CN=Some Other Root, O=Microsoft Corporation"}, sc.CODE_SIGNER_MISMATCH),
        ({"root_subject": ""}, sc.CODE_SIGNER_MISMATCH),
    ],
)
def test_every_wrong_signature_is_refused_with_a_closed_code(patch, code):
    spec = sc.load_manifest()["vcredist_x64"].source["signer"]
    assert sc.judge_signature({**GOOD_SIG, **patch}, spec) == code
    assert sc.judge_signature("garbage", spec) == sc.CODE_SIGNATURE_CHECK_FAILED
    assert sc.judge_signature({}, spec) == sc.CODE_SIGNATURE_CHECK_FAILED


def test_a_root_fingerprint_pin_is_enforced_when_the_manifest_has_one():
    spec = dict(sc.load_manifest()["vcredist_x64"].source["signer"])
    spec["root_sha1"] = ["8F43288AD272F3103B6FB1428485EA3014C0BCFE"]
    assert sc.judge_signature(GOOD_SIG, spec) is None
    assert sc.judge_signature({**GOOD_SIG, "root_sha1": "00" * 20}, spec) == sc.CODE_SIGNER_MISMATCH


def test_subject_parsing_keeps_quoted_commas_together():
    assert sc.parse_subject('CN=A, O="B, Inc.", C=US') == [
        ("CN", "A"),
        ("O", "B, Inc."),
        ("C", "US"),
    ]


# =========================================================================== 工具：只认清单
def test_an_id_outside_the_manifest_is_refused_before_anything_happens(box, tmp_path):
    fake = Fake(tmp_path)
    ctx, cards = ctx_with(box, fake)
    for bad in ("calc", "../vcredist_x64", "vcredist_x64 ", "VCREDIST_X64", "", "powershell -c x"):
        r = call(ctx, "install_system_component", {"id": bad})
        assert r.is_error and r.code in (sc.CODE_UNKNOWN, "bad_arguments")
    for extra in (
        {"id": "vcredist_x64", "url": "https://evil.example/x.exe"},
        {"id": "vcredist_x64", "args": ["x"]},
        {"id": 3},
        {},
    ):
        r = call(ctx, "install_system_component", extra)
        assert r.is_error and r.code == "bad_arguments"
    assert cards == [] and fake.calls == []


def test_a_platform_mismatch_is_refused_without_a_card(box, tmp_path):
    fake = Fake(tmp_path, platform="linux")
    ctx, cards = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_WRONG_PLATFORM
    r = call(ctx, "ask_user_to_install", {"id": "msvc_build_tools"})
    assert r.is_error and r.code == sc.CODE_WRONG_PLATFORM
    assert cards == [] and fake.calls == []


def test_manual_only_components_are_not_installed_by_tavotto(box, tmp_path):
    fake = Fake(tmp_path, platform="linux")
    ctx, cards = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "c_compiler"})
    assert r.is_error and r.code == sc.CODE_NOT_AUTO and "ask_user_to_install" in r.content
    assert cards == [] and fake.calls == []


def test_an_already_installed_component_returns_without_a_card_or_download(box, tmp_path):
    fake = Fake(tmp_path, installed=(True,))
    ctx, cards = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert not r.is_error and "already_installed" in r.content and not r.mutated
    assert cards == [] and fake.names() == ["verify"]


def test_without_an_interface_nothing_is_downloaded(box, tmp_path):
    fake = Fake(tmp_path, installed=(False,))
    ctx = make_ctx(box)  # 没有 ask
    ctx.system_components = fake.hooks
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == "needs_approval"
    assert fake.names() == ["verify"]


def test_declining_the_card_downloads_nothing(box, tmp_path):
    fake = Fake(tmp_path, installed=(False,))
    ctx, cards = ctx_with(box, fake, answer="no")
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == "needs_approval"
    assert fake.names() == ["verify"]
    assert len(cards) == 1


# =========================================================================== 提权安装（Windows）
def test_the_card_is_a_prominent_danger_card_built_only_from_the_manifest(box, tmp_path):
    fake = Fake(tmp_path)
    ctx, cards = ctx_with(box, fake, locale="zh-CN")
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert not r.is_error
    (card,) = cards
    comp = sc.load_manifest()["vcredist_x64"]
    assert card["kind"] == "approve" and card["tool"] == "install_system_component"
    assert card["danger"] is True and card["component"] == "vcredist_x64"
    assert card["title"] == comp.title_zh and card["why"] == comp.why_zh
    assert card["source"] == comp.source["url"]
    ctx_en, cards_en = ctx_with(box, Fake(tmp_path), locale="en-US")
    call(ctx_en, "install_system_component", {"id": "vcredist_x64"})
    assert cards_en[0]["title"] == comp.title_en and cards_en[0]["why"] == comp.why_en


def test_a_verified_installer_is_launched_with_only_its_own_path_and_the_fixed_arguments(
    box, tmp_path
):
    fake = Fake(tmp_path)
    ctx, _cards = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert not r.is_error and "status: installed" in r.content and r.mutated
    # 顺序：验证没装 → 下载 → 锁 → 校验签名 → 启动 → 解锁 → 验证装好
    assert fake.names() == [
        "verify",
        "download",
        "lock",
        "check_signature",
        "launch",
        "unlock",
        "verify",
    ]
    dl, lock, chk, launch, unlock = (fake.calls[i] for i in (1, 2, 3, 4, 5))
    assert dl[1] == "https://aka.ms/vs/17/release/vc_redist.x64.exe"
    # 校验的、锁住的、启动的是**同一个路径**；参数只有清单里写死的那三个
    assert lock[1] == chk[1] == launch[1] == unlock[1] == dl[2]
    assert launch[2] == ["/install", "/quiet", "/norestart"] and launch[3] == 300.0
    assert launch[1].name == "vc_redist.x64.exe" and launch[1].parent.parent == fake.root
    # 清理：下载目录已删
    assert not launch[1].exists() and not launch[1].parent.exists()


@pytest.mark.parametrize(
    ("sig", "code"),
    [
        ({**GOOD_SIG, "status": "NotSigned"}, sc.CODE_SIGNATURE_INVALID),
        ({**GOOD_SIG, "status": "HashMismatch"}, sc.CODE_SIGNATURE_INVALID),
        (
            {**GOOD_SIG, "subject": "CN=Totally Legit Ltd, O=Totally Legit Ltd"},
            sc.CODE_SIGNER_MISMATCH,
        ),
        ({**GOOD_SIG, "root_subject": "CN=Home Made Root"}, sc.CODE_SIGNER_MISMATCH),
    ],
)
def test_an_installer_that_fails_the_signature_check_is_deleted_and_never_started(
    box, tmp_path, sig, code
):
    fake = Fake(tmp_path, sig=sig)
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == code
    assert "launch" not in fake.names()
    assert (
        fake.last_path is not None
        and not fake.last_path.exists()
        and not fake.last_path.parent.exists()
    )


def test_a_signature_check_that_cannot_run_counts_as_failed(box, tmp_path):
    fake = Fake(tmp_path)
    fake.sig_error = True
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_SIGNATURE_CHECK_FAILED
    assert "launch" not in fake.names() and not fake.last_path.exists()


def test_a_file_that_changes_after_the_check_is_not_started(box, tmp_path):
    fake = Fake(tmp_path)
    fake.swap_after_check = True
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_FILE_CHANGED
    assert "launch" not in fake.names() and not fake.last_path.exists()


def test_a_file_that_cannot_be_locked_is_not_checked_or_started(box, tmp_path):
    fake = Fake(tmp_path)
    fake.lock_error = True
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_LOCK_FAILED
    assert not {"check_signature", "launch"} & set(fake.names())


@pytest.mark.parametrize(
    "code",
    [
        sc.CODE_DOWNLOAD_FAILED,
        sc.CODE_DOWNLOAD_TOO_BIG,
        sc.CODE_DOWNLOAD_TLS,
        sc.CODE_DOWNLOAD_REDIRECT,
    ],
)
def test_a_failed_download_is_a_closed_error_and_nothing_runs(box, tmp_path, code):
    fake = Fake(tmp_path)
    fake.download_error = sc.DownloadError(code)
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == code
    assert not {"lock", "check_signature", "launch"} & set(fake.names())
    assert not list(fake.root.glob("*"))  # 下载目录没留


def test_declining_the_system_authorization_dialog_is_its_own_code(box, tmp_path):
    fake = Fake(tmp_path, launch={"state": "declined", "exit_code": None})
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_DECLINED_BY_OS and not fake.last_path.exists()


def test_an_installer_that_outlives_the_wait_is_kept_and_reported_as_still_running(box, tmp_path):
    fake = Fake(tmp_path, launch={"state": "timeout", "exit_code": None})
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_STILL_RUNNING
    assert fake.last_path.exists()  # 提权进程我们杀不掉：不删它脚下的文件


def test_exit_codes_do_not_decide_success_the_check_does(box, tmp_path):
    reboot = Fake(tmp_path / "a", launch={"state": "done", "exit_code": 3010})
    ctx, _ = ctx_with(box, reboot)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert not r.is_error and "restart_needed" in r.content
    failed = Fake(tmp_path / "b", launch={"state": "done", "exit_code": 1603}, installed=(False,))
    ctx, _ = ctx_with(box, failed)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_INSTALLER_FAILED and "exit_code: 1603" in r.content
    ok_but_missing = Fake(
        tmp_path / "c", launch={"state": "done", "exit_code": 0}, installed=(False,)
    )
    ctx, _ = ctx_with(box, ok_but_missing)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_NOT_VERIFIED
    never = Fake(tmp_path / "d", launch={"state": "failed_to_start", "exit_code": None})
    ctx, _ = ctx_with(box, never)
    assert (
        call(ctx, "install_system_component", {"id": "vcredist_x64"}).code == sc.CODE_LAUNCH_FAILED
    )


def test_stale_download_folders_are_swept_before_a_new_install(box, tmp_path):
    fake = Fake(tmp_path)
    old = fake.root / "deadbeef"
    old.mkdir(parents=True)
    (old / "vc_redist.x64.exe").write_bytes(b"MZ")
    import os
    import time

    past = time.time() - 3 * 24 * 3600
    os.utime(old, (past, past))
    fresh = fake.root / "cafe"
    fresh.mkdir()
    ctx, _ = ctx_with(box, fake)
    call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert not old.exists() and fresh.exists()


# =========================================================================== 提权安装（macOS：系统弹窗）
def test_xcode_clt_opens_the_system_dialog_and_polls_the_check(box, tmp_path):
    fake = Fake(tmp_path, platform="macos", installed=(False, False, False, True))
    ctx, cards = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "xcode_clt"})
    assert not r.is_error and "status: installed" in r.content and r.mutated
    assert fake.commands == [
        ["/usr/bin/xcode-select", "--install"]
    ]  # 没有下载、没有 shell、没有额外参数
    assert not {"download", "launch", "lock", "check_signature"} & set(fake.names())
    assert fake.sleeps == [3.0, 3.0]
    assert cards[0]["danger"] is True and cards[0]["component"] == "xcode_clt"


def test_xcode_clt_that_never_finishes_is_reported_not_pretended(box, tmp_path):
    fake = Fake(tmp_path, platform="macos", installed=(False,))
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "xcode_clt"})
    assert r.is_error and r.code == sc.CODE_NOT_FINISHED
    assert sum(fake.sleeps) >= 300 - 3


def test_xcode_clt_waiting_stops_when_the_session_is_cancelled(box, tmp_path):
    fake = Fake(tmp_path, platform="macos", installed=(False,))
    ctx, _ = ctx_with(box, fake)
    ctx.cancel = threading.Event()
    ctx.cancel.set()
    r = call(ctx, "install_system_component", {"id": "xcode_clt"})
    assert r.is_error and r.code == sc.CODE_CANCELLED


# =========================================================================== 「请你来装」
def test_the_install_it_yourself_card_carries_link_or_command_from_the_manifest(box, tmp_path):
    fake = Fake(tmp_path, platform="windows", installed=(False, True))
    ctx, cards = ctx_with(box, fake, locale="zh-CN")
    r = call(ctx, "ask_user_to_install", {"id": "msvc_build_tools"})
    assert not r.is_error and "status: installed" in r.content and r.mutated
    (card,) = cards
    assert (
        card["kind"] == "approve"
        and card["tool"] == "ask_user_to_install"
        and card["manual"] is True
    )
    assert (
        card["link"] == "https://visualstudio.microsoft.com/visual-cpp-build-tools/"
        and card["how"] == ""
    )
    assert card["why"] == sc.load_manifest()["msvc_build_tools"].why_zh and "danger" not in card
    # 没有下载、没有启动、没有任何命令
    assert fake.names() == ["verify", "verify"] and fake.commands == []


@pytest.mark.parametrize(
    ("release", "cid", "expect"),
    [
        (
            {"ID": "ubuntu", "ID_LIKE": "debian"},
            "c_compiler",
            "sudo apt install build-essential python3-dev",
        ),
        ({"ID": "fedora"}, "c_compiler", "sudo dnf install gcc gcc-c++ make python3-devel"),
        ({"ID": "arch"}, "python_headers", "sudo pacman -S --needed python"),
        (
            {"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"},
            "python_headers",
            "sudo zypper install python3-devel",
        ),
        (
            {"ID": "rocky", "ID_LIKE": "rhel centos fedora"},
            "python_headers",
            "sudo dnf install python3-devel",
        ),
    ],
)
def test_linux_commands_follow_the_distribution(box, tmp_path, monkeypatch, release, cid, expect):
    from tavotto.engine import pool

    monkeypatch.setattr(
        pool, "resolve_worker_python", lambda *a, **k: ("/envs/p/bin/python", "project")
    )
    fake = Fake(tmp_path, platform="linux", installed=(False,))
    fake.release = release
    ctx, cards = ctx_with(box, fake)
    call(ctx, "ask_user_to_install", {"id": cid})
    assert cards[0]["how"] == expect and cards[0]["link"] == ""


def test_an_unknown_distribution_gets_the_generic_sentence(box, tmp_path):
    fake = Fake(tmp_path, platform="linux", installed=(False,))
    fake.release = {"ID": "mystery"}
    ctx, cards = ctx_with(box, fake, locale="en-US")
    call(ctx, "ask_user_to_install", {"id": "c_compiler"})
    assert cards[0]["how"] == sc.load_manifest()["c_compiler"].manual["generic_en"]


def test_i_installed_it_but_the_check_does_not_find_it_is_not_believed(box, tmp_path):
    fake = Fake(tmp_path, platform="linux", installed=(False,))
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "ask_user_to_install", {"id": "c_compiler"})
    assert r.is_error and r.code == "not_verified" and not r.mutated


def test_not_now_is_a_calm_answer_not_an_error(box, tmp_path):
    fake = Fake(tmp_path, platform="linux", installed=(False,))
    ctx, _ = ctx_with(box, fake, answer="no")
    r = call(ctx, "ask_user_to_install", {"id": "c_compiler"})
    assert not r.is_error and "user_declined" in r.content and not r.mutated
    assert fake.names() == ["verify"]  # 没有再验证、没有任何动作


def test_install_it_yourself_needs_an_interface_and_a_listed_id(box, tmp_path):
    fake = Fake(tmp_path, platform="linux", installed=(False,))
    ctx = make_ctx(box)
    ctx.system_components = fake.hooks
    assert call(ctx, "ask_user_to_install", {"id": "c_compiler"}).code == "needs_approval"
    ctx2, cards = ctx_with(box, fake)
    assert call(ctx2, "ask_user_to_install", {"id": "gcc"}).code == sc.CODE_UNKNOWN
    assert (
        call(ctx2, "ask_user_to_install", {"id": "c_compiler", "how": "rm -rf /"}).code
        == "bad_arguments"
    )
    assert cards == []


def test_an_already_present_component_is_not_asked_about(box, tmp_path):
    fake = Fake(tmp_path, platform="linux", installed=(True,))
    ctx, cards = ctx_with(box, fake)
    r = call(ctx, "ask_user_to_install", {"id": "c_compiler"})
    assert not r.is_error and "already_installed" in r.content and cards == []


# =========================================================================== 注册表与硬拦表
def test_registry_and_tiers():
    inst, ask = REGISTRY["install_system_component"], REGISTRY["ask_user_to_install"]
    assert inst.tier == "user_env" and inst.waits_for_user
    assert ask.waits_for_user and ask.tier == "observe"
    for t in (inst, ask):
        assert set(t.schema["properties"]) == {"id"} and t.schema["required"] == ["id"]
        assert t.schema["additionalProperties"] is False
        assert set(t.schema["properties"]["id"]["enum"]) == set(sc.component_ids())
        assert STAGE_OF_TOOL[t.name] == "fix"
    assert "rollback" not in inst.description.lower()


def test_run_command_hard_block_table_is_unchanged(box):
    ctx = make_ctx(box)
    for argv in (
        ["sudo", "apt", "install", "gcc"],
        ["runas", "/user:Administrator", "x.exe"],
        ["pkexec", "apt", "install", "gcc"],
        ["doas", "pkg", "add", "gcc"],
        ["env", "sudo", "ls"],
    ):
        assert fixcommand.hard_block_reason(ctx, argv, " ".join(argv)), argv
    assert fixcommand._PRIVILEGE == frozenset({"sudo", "doas", "su", "runas", "pkexec"})
    r = call(ctx, "run_command", {"argv": ["sudo", "apt", "install", "gcc"]})
    assert r.is_error and r.code == "hard_blocked"


# =========================================================================== 下载（唯一出站）
class _Resp:
    def __init__(self, body: bytes, url: str, length=None):
        self._body, self._url, self._pos = body, url, 0
        self.headers = {"Content-Length": str(len(body) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def geturl(self):
        return self._url

    def read(self, n):
        chunk = self._body[self._pos : self._pos + n]
        self._pos += n
        return chunk


class _Opener:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.requests = resp, exc, []

    def open(self, req, timeout=None):
        self.requests.append((req.full_url, timeout))
        if self.exc:
            raise self.exc
        return self.resp


def _source(**kw):
    s = copy.deepcopy(sc.load_manifest()["vcredist_x64"].source)
    s.update(kw)
    return s


def _download(monkeypatch, tmp_path, opener, source=None):
    monkeypatch.setattr(sc, "_opener", lambda hosts: opener)
    return _REAL_DOWNLOAD(source or _source(), tmp_path / "x.exe", None)


def test_download_writes_a_pe_file_from_the_manifest_host(monkeypatch, tmp_path):
    body = b"MZ" + b"\1" * (6 * 1024 * 1024)
    op = _Opener(
        _Resp(body, "https://download.visualstudio.microsoft.com/download/pr/x/VC_redist.x64.exe")
    )
    _download(monkeypatch, tmp_path, op)
    assert (tmp_path / "x.exe").read_bytes() == body
    assert op.requests[0][0] == "https://aka.ms/vs/17/release/vc_redist.x64.exe"


@pytest.mark.parametrize(
    ("resp", "code"),
    [
        (_Resp(b"MZ" + b"\0" * 10, "https://evil.example/x.exe"), sc.CODE_DOWNLOAD_REDIRECT),
        (_Resp(b"MZ" + b"\0" * 10, "http://aka.ms/x.exe"), sc.CODE_DOWNLOAD_REDIRECT),
        (_Resp(b"MZ", "https://aka.ms/x.exe", length=10**9), sc.CODE_DOWNLOAD_TOO_BIG),
        (_Resp(b"MZ" + b"\0" * 100, "https://aka.ms/x.exe"), sc.CODE_DOWNLOAD_INCOMPLETE),
        (
            _Resp(b"<html>" + b"\0" * (6 * 1024 * 1024), "https://aka.ms/x.exe"),
            sc.CODE_DOWNLOAD_INCOMPLETE,
        ),
    ],
)
def test_download_refuses_foreign_hosts_oversize_and_non_executables(
    monkeypatch, tmp_path, resp, code
):
    with pytest.raises(sc.DownloadError) as ei:
        _download(monkeypatch, tmp_path, _Opener(resp))
    assert ei.value.code == code


def test_download_stops_at_the_size_cap_even_without_a_content_length(monkeypatch, tmp_path):
    big = _Resp(b"MZ" + b"\0" * 4000, "https://aka.ms/x.exe", length=0)
    src = _source(min_bytes=10, max_bytes=3000)
    with pytest.raises(sc.DownloadError) as ei:
        _download(monkeypatch, tmp_path, _Opener(big), src)
    assert ei.value.code == sc.CODE_DOWNLOAD_TOO_BIG


def test_download_maps_transport_errors_to_closed_codes(monkeypatch, tmp_path):
    cases = (
        (urllib.error.HTTPError("u", 404, "nf", {}, None), sc.CODE_DOWNLOAD_FAILED),
        (urllib.error.HTTPError("u", 302, "redirect", {}, None), sc.CODE_DOWNLOAD_REDIRECT),
        (TimeoutError("slow"), sc.CODE_DOWNLOAD_FAILED),
    )
    for i, (exc, code) in enumerate(cases):
        d = tmp_path / str(i)
        d.mkdir()
        with pytest.raises(sc.DownloadError) as ei:
            _download(monkeypatch, d, _Opener(exc=exc))
        assert ei.value.code == code


def test_redirects_are_limited_to_the_manifest_hosts_https_and_a_hop_cap():
    guard = sc._RedirectGuard(frozenset({"aka.ms", "download.visualstudio.microsoft.com"}))

    class Req:
        full_url = "https://aka.ms/x"
        headers: dict = {}

        def get_method(self):
            return "GET"

        def get_full_url(self):
            return self.full_url

        origin_req_host = "aka.ms"
        unverifiable = False
        data = None

        def header_items(self):
            return []

    ok_req = guard.redirect_request(
        Req(), None, 301, "m", {}, "https://download.visualstudio.microsoft.com/a/b.exe"
    )
    assert ok_req is not None
    for target in (
        "https://evil.example/a.exe",
        "http://aka.ms/a.exe",
        "https://user:pw@aka.ms/a",
        "file:///etc/passwd",
    ):
        with pytest.raises(urllib.error.HTTPError):
            guard.redirect_request(Req(), None, 301, "m", {}, target)
    capped = sc._RedirectGuard(frozenset({"aka.ms"}))
    capped.hops = sc.MAX_REDIRECTS
    with pytest.raises(urllib.error.HTTPError):
        capped.redirect_request(Req(), None, 301, "m", {}, "https://aka.ms/y")


def test_the_real_opener_uses_the_platform_trust_and_the_guard():
    op = _REAL_OPENER(frozenset({"aka.ms"}))
    import urllib.request

    assert any(isinstance(h, sc._RedirectGuard) for h in op.handlers)
    assert any(isinstance(h, urllib.request.HTTPSHandler) for h in op.handlers)


# =========================================================================== 清单里写死的 verify 判据（不经 `hooks.verify`）
def _verify_comp(cid):
    return sc.load_manifest()[cid]


def _hooks_with(**kw):
    return sc.SystemComponentHooks(**kw)


@pytest.mark.parametrize(("rc", "expect"), [(0, True), (2, False)])
def test_xcode_clt_verify_is_the_exit_code_of_xcode_select_p(rc, expect):
    seen = []
    h = _hooks_with(run_command=lambda argv, t: seen.append(argv) or (rc, ""))
    assert sc.is_installed(_verify_comp("xcode_clt"), h) is expect
    assert seen == [["/usr/bin/xcode-select", "-p"]]


def test_a_verify_that_raises_counts_as_not_installed():
    def boom(argv, t):
        raise OSError("no such program")

    assert sc.is_installed(_verify_comp("xcode_clt"), _hooks_with(run_command=boom)) is False


@pytest.mark.parametrize(("found", "expect"), [({"gcc"}, True), ({"clang"}, True), (set(), False)])
def test_c_compiler_verify_looks_for_a_compiler_on_the_path(monkeypatch, found, expect):
    monkeypatch.setattr(sc.shutil, "which", lambda n: f"/usr/bin/{n}" if n in found else None)
    assert sc.is_installed(_verify_comp("c_compiler"), _hooks_with()) is expect


@pytest.mark.parametrize(
    ("rc", "out", "expect"), [(0, "1\n", True), (0, "0\n", False), (1, "1\n", False)]
)
def test_python_headers_verify_asks_the_environments_own_python(rc, out, expect):
    seen = []
    h = _hooks_with(run_command=lambda argv, t: seen.append(argv) or (rc, out))
    assert sc.is_installed(_verify_comp("python_headers"), h, python="/envs/p/bin/python") is expect
    assert seen[0][:3] == ["/envs/p/bin/python", "-I", "-c"] and "Python.h" in seen[0][3]


def test_the_registry_verify_reads_the_manifests_key_and_value(monkeypatch):
    seen = []
    monkeypatch.setattr(sc, "_registry_dword", lambda k, v, e: seen.append((k, v, e)) or True)
    assert sc.is_installed(_verify_comp("vcredist_x64"), _hooks_with()) is True
    assert seen == [("SOFTWARE\\Microsoft\\VisualStudio\\14.0\\VC\\Runtimes\\x64", "Installed", 1)]
    monkeypatch.setattr(sc, "_registry_dword", lambda k, v, e: False)
    assert sc.is_installed(_verify_comp("vcredist_x64"), _hooks_with()) is False


@pytest.mark.skipif(
    os.name == "nt", reason="测的是「不在 Windows 上」的分支；Windows 上的真实读法见下一条"
)
def test_the_registry_and_vswhere_checks_say_no_off_windows():
    # 不是 Windows：不 import winreg、不起任何进程，直接「没装」
    assert sc._registry_dword("SOFTWARE\\x", "Installed", 1) is False
    assert sc._vswhere(_hooks_with()) is False


@pytest.mark.skipif(os.name != "nt", reason="真读 Windows 注册表")
def test_a_missing_registry_key_reads_as_not_installed_on_windows():
    """Windows 上真读注册表（只读、不起进程）：不存在的键 = 没装，不抛。"""
    assert sc._registry_dword("SOFTWARE\\Tavotto-test-no-such-key-9f3a", "Installed", 1) is False


# =========================================================================== 提权启动前的最后两道
def test_anything_else_in_the_installers_folder_stops_the_launch(box, tmp_path):
    """提权安装器会从自己的目录加载 DLL：目录里多出别的文件，不启动。"""
    fake = Fake(tmp_path)
    real_check = fake._check

    def check_then_plant(path, spec):
        (path.parent / "VERSION.dll").write_bytes(b"MZ")
        return real_check(path, spec)

    fake.hooks.check_signature = check_then_plant
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_WORKDIR_CHANGED
    assert "launch" not in fake.names() and not fake.last_path.parent.exists()


def test_a_slow_system_installer_tells_the_model_not_to_ask_again(box, tmp_path):
    slow = Fake(tmp_path / "a", platform="macos", installed=(False,))
    ctx, _ = ctx_with(box, slow)
    r = call(ctx, "install_system_component", {"id": "xcode_clt"})
    assert r.code == sc.CODE_NOT_FINISHED and "ask_user_to_install" in r.content
    running = Fake(tmp_path / "b", launch={"state": "timeout", "exit_code": None})
    ctx, _ = ctx_with(box, running)
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.code == sc.CODE_STILL_RUNNING and "ask_user_to_install" in r.content


# =========================================================================== 取消：每个阶段边界都查，绝不启动
def _cancel_scenario(box, tmp_path, arm):
    fake = Fake(tmp_path)
    cancel = threading.Event()
    arm(fake, cancel)
    ctx, _ = ctx_with(box, fake)
    ctx.cancel = cancel
    r = call(ctx, "install_system_component", {"id": "vcredist_x64"})
    assert r.is_error and r.code == sc.CODE_CANCELLED
    assert "launch" not in fake.names()
    assert fake.last_path is not None and not fake.last_path.parent.exists()
    return fake


def test_cancel_during_the_signature_check_never_starts_the_installer(box, tmp_path):
    def arm(fake, cancel):
        real = fake._check

        def check(path, spec):
            cancel.set()
            return real(path, spec)

        fake.hooks.check_signature = check

    _cancel_scenario(box, tmp_path, arm)


def test_cancel_during_the_sha_recheck_never_starts_the_installer(box, tmp_path, monkeypatch):
    def arm(fake, cancel):
        real, n = sc._sha256, []

        def sha(path):
            n.append(1)
            if len(n) == 2:  # 启动前复核那一次
                cancel.set()
            return real(path)

        monkeypatch.setattr(sc, "_sha256", sha)

    _cancel_scenario(box, tmp_path, arm)


def test_cancel_while_taking_the_lock_never_starts_the_installer(box, tmp_path):
    def arm(fake, cancel):
        real = fake._lock

        @contextmanager
        def lock(path):
            cancel.set()
            with real(path):
                yield

        fake.hooks.lock_file = lock

    fake = _cancel_scenario(box, tmp_path, arm)
    assert "check_signature" not in fake.names()


def test_cancel_after_download_stops_before_the_lock(box, tmp_path):
    def arm(fake, cancel):
        real = fake._download

        def download(source, dest, c):
            real(source, dest, c)
            cancel.set()

        fake.hooks.download = download

    fake = _cancel_scenario(box, tmp_path, arm)
    assert "lock" not in fake.names()


# =========================================================================== 解释器取此刻的，不取会话快照
def test_python_headers_verify_follows_the_environment_selected_mid_session(
    box, tmp_path, monkeypatch
):
    from tavotto.engine import pool

    chosen = {"py": "/envs/old/bin/python"}
    monkeypatch.setattr(pool, "resolve_worker_python", lambda *a, **k: (chosen["py"], "project"))
    fake = Fake(tmp_path, platform="linux")
    seen: list[str | None] = []

    def verify(comp, python):
        seen.append(python)
        return False

    fake.hooks.verify = verify
    ctx, _ = ctx_with(box, fake)
    ctx.current_environment = {"python": "/envs/snapshot/bin/python"}
    call(ctx, "ask_user_to_install", {"id": "python_headers"})
    chosen["py"] = "/envs/new/bin/python"  # 会话中途 select_environment / change_python
    call(ctx, "ask_user_to_install", {"id": "python_headers"})
    assert seen[0] == "/envs/old/bin/python" and seen[-1] == "/envs/new/bin/python"
    assert "/envs/snapshot/bin/python" not in seen


def test_unresolvable_python_is_an_error_not_the_stale_session_snapshot(box, tmp_path):
    """#2420 Codex 复核：解析不出此刻的解释器时如实报错，绝不拿会话开始时的快照去核对（会误报已装好）。"""
    fake = Fake(tmp_path, platform="linux")
    seen: list[str | None] = []
    fake.hooks.verify = lambda comp, python: seen.append(python) or True
    ctx, cards = ctx_with(box, fake)
    ctx.current_environment = {"python": "/envs/snapshot/bin/python"}
    r = call(ctx, "ask_user_to_install", {"id": "python_headers"})
    assert r.is_error and "cannot tell which Python" in r.content
    assert seen == [] and cards == []


def test_components_that_do_not_check_python_never_need_it(box, tmp_path):
    fake = Fake(tmp_path, platform="linux")
    fake.hooks.verify = lambda comp, python: python is None
    ctx, _ = ctx_with(box, fake)
    r = call(ctx, "ask_user_to_install", {"id": "c_compiler"})
    assert not r.is_error and "already_installed" in r.content
