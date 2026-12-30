"""差异包生成（ADR 0258）：还原必须逐字节等于新版；任何一处不对都不许留下产物。"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import make_update_delta as mud  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("zstd") is None, reason="这台机器没有 zstd 命令")

BLOB = random.Random(1).randbytes(200_000)


def _write(root: Path, files: dict[str, bytes]) -> Path:
    for k, v in files.items():
        p = root / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(v)
    return root


@pytest.fixture
def trees(tmp_path):
    old = _write(
        tmp_path / "old",
        {
            "app/main.bin": BLOB,
            "app/same.txt": b"same" * 50,
            "web/index-AAAAAAAA.js": BLOB[:50_000],
            "gone.txt": b"x",
            "empty": b"",
        },
    )
    new = _write(
        tmp_path / "new",
        {
            "app/main.bin": BLOB[:90_000] + b"changed" + BLOB[90_000:],
            "app/moved/same.txt": b"same" * 50,
            "web/index-BBBBBBBB.js": BLOB[:50_000] + b"!",
            "名 字.txt": "新".encode(),
            "empty": b"",
        },
    )
    (new / "hollow").mkdir()
    return old, new


def _run(old: Path, new: Path, out: Path, *extra: str, full="10000000") -> int:
    return mud.main(
        ["--old", str(old), "--new", str(new), "--from", "1.0.0", "--to", "1.0.1"]
        + ["--platform", "darwin-aarch64", "--full-size", full, "--out", str(out), *extra]
    )


def _head(delta: Path) -> dict:
    with tarfile.open(delta) as t:
        assert t.getnames()[0] == mud.MANIFEST, "清单要排在最前，客户端先读它"
        return json.load(t.extractfile(mud.MANIFEST))


def test_the_restored_tree_is_the_new_tree(trees, tmp_path):
    old, new = trees
    assert _run(old, new, tmp_path / "out") == 0
    delta = tmp_path / "out" / "Tavotto_1.0.0_to_1.0.1_darwin-aarch64.delta"
    assert [p.name for p in (tmp_path / "out").iterdir()] == [delta.name], "不许留下临时文件"
    assert delta.stat().st_size < 30_000, "没有真的在做差异"
    mud.restore(old, delta, tmp_path / "back")
    assert mud.scan(tmp_path / "back") == mud.scan(new)
    files = _head(delta)["files"]
    assert files["app/moved/same.txt"]["copy"] == "app/same.txt"
    assert files["web/index-BBBBBBBB.js"]["base"] == "web/index-AAAAAAAA.js"
    assert "gone.txt" not in files


@pytest.mark.skipif(os.name == "nt", reason="权限位与链接只在 macOS 包里有")
def test_links_and_modes_survive(trees, tmp_path):
    old, new = trees
    (new / "app/main.bin").chmod(0o755)
    (new / "cur").symlink_to("app")
    assert _run(old, new, tmp_path / "out") == 0
    mud.restore(old, next((tmp_path / "out").iterdir()), tmp_path / "back")
    assert (tmp_path / "back/cur").readlink() == Path("app")
    assert mud.scan(tmp_path / "back") == mud.scan(new)


def test_an_app_installed_from_the_dmg_can_use_the_package(trees, tmp_path):
    """从 DMG 装的 .app 没有公证票据，更新包里的才有：差异包不许拿旧票据做底。"""
    old, new = trees
    _write(old, {mud.TICKET: BLOB[:9_000]})
    _write(new, {mud.TICKET: BLOB[:9_000] + b"new", "app/was-ticket": BLOB[:9_000]})
    assert _run(old, new, tmp_path / "out") == 0
    (old / mud.TICKET).unlink()
    delta = next((tmp_path / "out").iterdir())
    mud.restore(old, delta, tmp_path / "back")
    assert mud.scan(tmp_path / "back") == mud.scan(new)


def test_same_input_gives_the_same_package(trees, tmp_path):
    for n in "ab":
        assert _run(*trees, tmp_path / n) == 0
    a, b = (next((tmp_path / n).iterdir()).read_bytes() for n in "ab")
    assert a == b


def test_a_changed_old_file_is_refused(trees, tmp_path):
    old, new = trees
    assert _run(old, new, tmp_path / "out") == 0
    (old / "app/same.txt").write_bytes(b"edited")
    with pytest.raises(ValueError, match="same.txt"):
        mud.restore(old, next((tmp_path / "out").iterdir()), tmp_path / "back")


def test_zstd_never_sees_a_non_ascii_path(trees, tmp_path, monkeypatch):
    """Windows 上的 zstd 命令按本机代码页读参数，中文路径会打不开：交给它的名字必须全是 ASCII。"""
    home = tmp_path / "安装 目录"
    home.mkdir()
    old, new = (shutil.move(t, home / t.name) for t in trees)
    (old / "数 据.bin").write_bytes(BLOB)
    (new / "数 据.bin").write_bytes(BLOB[:70_000] + b"changed" + BLOB[70_000:])
    seen = []
    real = mud.subprocess.run

    def run(cmd, **kw):
        seen.append(cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(mud.subprocess, "run", run)
    assert _run(old, new, home / "产物") == 0
    delta = next((home / "产物").iterdir())
    mud.restore(old, delta, home / "还原")
    assert mud.scan(home / "还原") == mud.scan(new)
    assert _head(delta)["files"]["数 据.bin"]["base"] == "数 据.bin"
    assert seen and all(str(x).isascii() for cmd in seen for x in cmd), seen


def test_a_wrong_restore_leaves_no_package(trees, tmp_path, monkeypatch):
    def lossy(old, delta, out, jobs):
        shutil.copytree(trees[1], out)
        (out / "empty").write_bytes(b"?")

    monkeypatch.setattr(mud, "restore", lossy)
    with pytest.raises(RuntimeError, match="不一致"):
        _run(*trees, tmp_path / "out")
    assert not list((tmp_path / "out").iterdir())


def test_a_delta_over_half_the_full_package_is_not_shipped(trees, tmp_path):
    assert _run(*trees, tmp_path / "out", full="1000") == mud.TOO_BIG
    assert not list((tmp_path / "out").iterdir())


def test_windows_carries_its_installer_and_others_never_do(trees, tmp_path):
    exe = tmp_path / "small.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(SystemExit):
        _run(*trees, tmp_path / "out", "--setup", str(exe))
    with pytest.raises(SystemExit):
        _run(*trees, tmp_path / "out", "--platform", "windows-x86_64")
    assert _run(*trees, tmp_path / "out", "--platform", "windows-x86_64", "--setup", str(exe)) == 0
    delta = next((tmp_path / "out").iterdir())
    assert _head(delta)["setup_sha256"] == mud._sha(exe)
    with tarfile.open(delta) as t:
        assert t.extractfile(mud.SETUP).read() == b"MZ"


@pytest.mark.parametrize("side", [0, 1], ids=["old", "new"])
@pytest.mark.parametrize("kind", ["missing", "file", "empty"])
def test_a_tree_that_cannot_be_read_is_not_an_empty_tree(trees, tmp_path, side, kind):
    bad = tmp_path / "bad"
    if kind == "file":
        bad.write_bytes(b"x")
    elif kind == "empty":
        bad.mkdir()
    roots = list(trees)
    roots[side] = bad
    with pytest.raises((OSError, ValueError)):
        _run(*roots, tmp_path / "out")
    assert not list((tmp_path / "out").glob("*"))


def test_a_subtree_that_cannot_be_listed_stops_the_build(trees, tmp_path, monkeypatch):
    real = os.scandir

    def denied(path):
        if Path(path).name == "web":
            raise PermissionError(13, "denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", denied)
    with pytest.raises(PermissionError):
        _run(*trees, tmp_path / "out")
    assert not list((tmp_path / "out").glob("*"))


@pytest.mark.parametrize("bad", ["../x", "/x", "a/../../x", "C:/x", "a\\b", ""])
def test_paths_that_leave_the_tree_are_refused(bad):
    with pytest.raises(ValueError):
        mud._safe(bad)


def test_the_committed_sample_still_restores(tmp_path):
    """客户端（`update_delta.rs`）的用例读同一份样本：格式一改，两边至少有一边会红。"""
    data = Path(__file__).resolve().parents[1] / "src-tauri" / "testdata" / "delta"
    head = mud.restore(data / "old", data / "sample.delta", tmp_path / "back")
    assert (head["from"], head["to"], head["platform"]) == ("1.0.0", "9.9.9", "test-x86_64")
    main = (data / "old/bin/main.bin").read_bytes()
    assert (tmp_path / "back/bin/main.bin").read_bytes() == main[:1000] + b"changed" + main[1000:]
    assert (tmp_path / "back/fresh.txt").read_text(encoding="utf-8") == "全新\n"
    assert sorted(mud.scan(tmp_path / "back")) == ["bin/main.bin", "fresh.txt", "moved/same.txt"]
