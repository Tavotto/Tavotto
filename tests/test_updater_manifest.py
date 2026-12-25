"""桌面版「软件内直接更新」的清单合成（scripts/make_updater_manifest.py）。

看护的是发行链上最容易静默坏掉的一环：清单产不出来 / 产出半份，壳那边表现
都是「一直显示已是最新」——用户停在旧版本上，而 CI 全绿。
"""

import base64
import importlib.util
import io
import json
import plistlib
import tarfile
from pathlib import Path

import pytest

from tavotto.engine import brand

SPEC = importlib.util.spec_from_file_location(
    "make_updater_manifest",
    Path(__file__).resolve().parents[1] / "scripts" / "make_updater_manifest.py",
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def _artifact(root: Path, name: str, sig: str | None = "SIG") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    p = root / name
    p.write_bytes(b"payload")
    if sig is not None:
        (root / (name + ".sig")).write_text(sig, encoding="utf-8")
    return p


def _signed(root: Path, name: str, version: str, signed_as: str | None = None) -> Path:
    """形态与发版链一致的包 + 签名：命令行入口会核对包自己的版本。"""
    p = _artifact(root, name)
    if name.endswith(".app.tar.gz"):
        body = plistlib.dumps(
            {
                "CFBundleShortVersionString": version,
                "CFBundleIdentifier": brand.desktop_bundle_id("stable"),
            }
        )
        with tarfile.open(p, "w:gz") as tar:
            info = tarfile.TarInfo("Tavotto.app/Contents/Info.plist")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    text = (
        "untrusted comment: signature from tauri secret key\nAAAA\n"
        f"trusted comment: timestamp:1797692599\tfile:{signed_as or name}\nBBBB\n"
    )
    sig = base64.b64encode(text.encode()).decode()
    (root / (name + ".sig")).write_text(sig, encoding="utf-8")
    return p


def test_two_platforms_land_in_one_manifest(tmp_path):
    """两条 matrix 腿各自上传的产物，拼成同一份清单。"""
    _artifact(tmp_path / "desktop-tauri-dmg", "Tavotto.app.tar.gz", "MAC-SIG\n")
    _artifact(tmp_path / "desktop-tauri-nsis", "Tavotto_0.7.0_x64-setup.nsis.zip", "WIN-SIG")

    man = mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "更新说明")

    assert man["version"] == "0.7.0"
    assert man["notes"] == "更新说明"
    assert set(man["platforms"]) == {"darwin-aarch64", "windows-x86_64"}
    # 签名原样搬运（末尾换行要去掉，minisign 的签名是一行）
    assert man["platforms"]["darwin-aarch64"]["signature"] == "MAC-SIG"
    assert man["platforms"]["windows-x86_64"]["url"] == (
        "https://github.com/Tavotto/Tavotto/releases/download/v0.7.0/"
        "Tavotto_0.7.0_x64-setup.nsis.zip"
    )


def test_missing_signature_is_a_hard_error(tmp_path):
    """有包没签名 = 装到一半才发现对不上。宁可不发清单。"""
    _artifact(tmp_path, "Tavotto.app.tar.gz", sig=None)
    with pytest.raises(SystemExit, match="没有配套的 .sig"):
        mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")


def test_no_artifacts_at_all_is_an_error(tmp_path):
    """一个包都没有还产出清单 = 壳拉到一份空清单，永远查不到新版。"""
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit, match="一个更新包都没找到"):
        mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")


def test_installer_and_dmg_are_not_mistaken_for_update_packages(tmp_path):
    """安装包本身不是更新包：更新器要的是 .app.tar.gz / *-setup.nsis.zip。"""
    _artifact(tmp_path, "Tavotto-0.7.0-macOS.dmg")
    _artifact(tmp_path, "Tavotto-0.7.0-Windows-Setup.exe")
    with pytest.raises(SystemExit, match="一个更新包都没找到"):
        mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")


def test_each_mac_arch_gets_exactly_its_own_package(tmp_path):
    """两个 macOS 包各进各的平台，谁也不认下对方的（ADR 0076）。

    判据的主语是**每个平台条目的 url 指向哪个文件**：宽模式（`\\.app\\.tar\\.gz$`）
    会同时认下两个包，靠先后顺序决定谁赢——把一个装不上的更新推给另一个架构的
    用户，比「查不到更新」糟糕得多。所以两条都是精确名，互换目录顺序也不影响。
    """
    _artifact(tmp_path / "desktop-tauri-dmg-intel", "Tavotto-Intel.app.tar.gz", "INTEL-SIG\n")
    _artifact(tmp_path / "desktop-tauri-dmg", "Tavotto.app.tar.gz", "ARM-SIG\n")
    man = mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")
    assert man["platforms"]["darwin-aarch64"]["url"].endswith("/Tavotto.app.tar.gz")
    assert man["platforms"]["darwin-aarch64"]["signature"] == "ARM-SIG"
    assert man["platforms"]["darwin-x86_64"]["url"].endswith("/Tavotto-Intel.app.tar.gz")
    assert man["platforms"]["darwin-x86_64"]["signature"] == "INTEL-SIG"


def test_an_unknown_mac_package_name_is_not_claimed_by_either_arch(tmp_path):
    """名字对不上精确名的 .app.tar.gz 不进清单——不猜它是哪个架构。"""
    _artifact(tmp_path, "Tavotto-universal.app.tar.gz")
    with pytest.raises(SystemExit, match="一个更新包都没找到"):
        mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")


def test_intel_is_required_alongside_the_other_two(tmp_path):
    """--require 三平台时缺 Intel 那份要报出名字，不是只查「有没有 mac」。"""
    _artifact(tmp_path / "desktop-tauri-dmg", "Tavotto.app.tar.gz")
    _artifact(tmp_path / "desktop-tauri-nsis", "Tavotto_0.7.0_x64-setup.nsis.zip")
    with pytest.raises(SystemExit, match="清单缺平台：darwin-x86_64"):
        mod.build_manifest(
            tmp_path,
            "0.7.0",
            "v0.7.0",
            "Tavotto",
            "Tavotto",
            "",
            ["darwin-aarch64", "darwin-x86_64", "windows-x86_64"],
        )


def test_cli_writes_the_file(tmp_path):
    _signed(tmp_path / "in", "Tavotto.app.tar.gz", "1.2.3")
    out = tmp_path / "out" / "latest.json"
    assert (
        mod.main(["--artifacts", str(tmp_path / "in"), "--tag", "v1.2.3", "--out", str(out)]) == 0
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == "1.2.3"
    assert data["platforms"]["darwin-aarch64"]["url"].endswith("/v1.2.3/Tavotto.app.tar.gz")


def test_half_a_manifest_is_rejected_when_both_platforms_are_required(tmp_path):
    """v0.7.0 真实发生过：只有 Windows 那半进了清单，链路全绿。

    根因在工作流（macOS 的 out/ 没被传成 desktop-tauri-* artifact，只挂了
    Release），但脚本这一侧当时也拦不住——「一个都没有」是硬错误，「只有
    一半」却照常产出。缺的那个平台的用户于是永远显示「已是最新」。
    """
    _artifact(tmp_path / "desktop-tauri-nsis", "Tavotto_0.7.0_x64-setup.nsis.zip")

    with pytest.raises(SystemExit, match="清单缺平台：darwin-aarch64"):
        mod.build_manifest(
            tmp_path,
            "0.7.0",
            "v0.7.0",
            "Tavotto",
            "Tavotto",
            "",
            ["darwin-aarch64", "windows-x86_64"],
        )


def test_require_passes_when_both_are_present(tmp_path):
    _artifact(tmp_path / "desktop-tauri-dmg", "Tavotto.app.tar.gz")
    _artifact(tmp_path / "desktop-tauri-nsis", "Tavotto_0.7.0_x64-setup.nsis.zip")

    man = mod.build_manifest(
        tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "", ["darwin-aarch64", "windows-x86_64"]
    )
    assert set(man["platforms"]) == {"darwin-aarch64", "windows-x86_64"}


def test_require_is_opt_in(tmp_path):
    """不传 --require 时行为不变（手工 dispatch 单腿构建仍能用）。"""
    _artifact(tmp_path / "desktop-tauri-nsis", "Tavotto_0.7.0_x64-setup.nsis.zip")
    man = mod.build_manifest(tmp_path, "0.7.0", "v0.7.0", "Tavotto", "Tavotto", "")
    assert set(man["platforms"]) == {"windows-x86_64"}


def test_notes_url_points_at_this_releases_notes_json(tmp_path):
    """ADR 0232：有结构化日志的版本在清单顶层写 notes_url；没有就不写这个键（旧版本照旧）。"""
    _artifact(tmp_path / "a", "Tavotto.app.tar.gz")
    plain = mod.build_manifest(tmp_path, "1.0.4", "v1.0.4", "Tavotto", "Tavotto", "n")
    assert "notes_url" not in plain
    man = mod.build_manifest(tmp_path, "1.0.4", "v1.0.4", "Tavotto", "Tavotto", "n", notes_url=True)
    assert (
        man["notes_url"] == "https://github.com/Tavotto/Tavotto/releases/download/v1.0.4/notes.json"
    )
    assert list(man)[:3] == ["version", "notes", "notes_url"] and "platforms" in man


def test_cli_notes_url_flag(tmp_path):
    _signed(tmp_path / "a", "Tavotto.app.tar.gz", "1.0.4")
    out = tmp_path / "latest.json"
    mod.main(
        ["--artifacts", str(tmp_path / "a"), "--tag", "v1.0.4", "--notes-url", "--out", str(out)]
    )
    assert json.loads(out.read_text(encoding="utf-8"))["notes_url"].endswith("/v1.0.4/notes.json")


WIN = "Tavotto_{}_x64-setup.nsis.zip"


@pytest.mark.parametrize("name", ["Tavotto.app.tar.gz", "Tavotto-Intel.app.tar.gz", WIN])
def test_cli_accepts_packages_of_the_released_version(tmp_path, name):
    _signed(tmp_path / "a", name.format("1.0.4"), "1.0.4")
    out = tmp_path / "latest.json"
    assert mod.main(["--artifacts", str(tmp_path / "a"), "--tag", "v1.0.4", "--out", str(out)]) == 0


@pytest.mark.parametrize(
    ("name", "version", "signed_as"),
    [
        ("Tavotto.app.tar.gz", "1.0.3", None),
        # 改文件名没用：看的是签名时的文件名
        (WIN.format("1.0.4"), "1.0.3", WIN.format("1.0.3")),
        # 读不出版本同样不发：客户端会拒装
        (WIN.format("1.0.4"), "1.0.4", "renamed.zip"),
    ],
)
def test_cli_refuses_a_package_of_another_version(tmp_path, name, version, signed_as):
    """客户端拒装版本对不上的包（ADR 0121 §十一）；清单发出去就等于那个平台全员更新不了。"""
    _signed(tmp_path / "a", name, version, signed_as)
    out = tmp_path / "latest.json"
    with pytest.raises(SystemExit, match="自己的版本是"):
        mod.main(["--artifacts", str(tmp_path / "a"), "--tag", "v1.0.4", "--out", str(out)])
    assert not out.exists()
