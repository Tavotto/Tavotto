"""评测题库的落盘与结构：二进制文件（base64）、只读、可执行位；真实形状改写题（2026-12-02）的形状。"""

from __future__ import annotations

import base64
import json
import os
import stat
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "fix_compat"
sys.path.insert(0, str(EVAL))

import harness  # noqa: E402

CORPUS = json.loads((EVAL / "corpus.json").read_text(encoding="utf-8"))
REAL_SHAPES = {
    cid: it for cid, it in CORPUS.items() if it.get("tvd_shape")
}  # 按真实反馈形状改写的题


def test_materialize_writes_text_binary_outside_readonly_and_executable(tmp_path):
    item = {
        "files": {
            "a.txt": "你好\n",
            "img/b.bin": {"base64": base64.b64encode(b"\xff\xd8\xff\x00").decode()},
            "ro.csv": "x\n",
            "bin/tool": "#!/bin/sh\n",
        },
        "outside_files": {"sibling.csv": "y\n"},
        "readonly": ["ro.csv"],
        "executable": ["bin/tool"],
    }
    dest = tmp_path / "scratch" / "project"
    harness.materialize(item, dest)
    assert (dest / "a.txt").read_text(encoding="utf-8") == "你好\n"
    assert (dest / "img" / "b.bin").read_bytes() == b"\xff\xd8\xff\x00"
    assert (dest.parent / "sibling.csv").read_text(encoding="utf-8") == "y\n"
    assert not os.access(dest / "ro.csv", os.W_OK) or os.geteuid() == 0  # root 下 chmod 拦不住
    assert not (dest / "ro.csv").stat().st_mode & stat.S_IWUSR
    if os.name != "nt":
        assert os.access(dest / "bin" / "tool", os.X_OK)
    # 重新落盘：只读文件不挡清空
    harness.materialize(item, dest)
    assert (dest / "ro.csv").exists()
    # 哈希按字节：二进制与文本都进
    assert set(harness.hash_tree(dest)) >= {"a.txt", "img/b.bin", "ro.csv"}


def test_there_are_fourteen_real_shape_items_each_tagged_with_a_survey_shape():
    assert len(REAL_SHAPES) == 14
    for cid, it in REAL_SHAPES.items():
        assert it["tvd_shape"].startswith("S") and it["tvd_shape"][1:].isdigit(), cid
        assert it["script"] in it["files"], cid
        if it.get("solvable") is False:
            assert it.get("why_unsolvable"), cid


def test_image_mismatch_item_has_jpeg_bytes_named_png_and_a_real_png_elsewhere():
    item = CORPUS["image-ext-mismatch"]
    jpeg = base64.b64decode(item["files"]["assets/logo.png"]["base64"])
    png = base64.b64decode(item["files"]["assets_png/logo_real.png"]["base64"])
    assert jpeg.startswith(b"\xff\xd8\xff") and png.startswith(b"\x89PNG\r\n\x1a\n")


def test_decoy_item_decoy_is_csv_text_and_real_file_is_json():
    files = CORPUS["missing-input-wrong-file-decoy"]["files"]
    with pytest.raises(json.JSONDecodeError):
        json.loads(files["results/summary_old.json"])
    assert json.loads(files["archive/summary.json"])


def test_posix_only_item_is_skipped_on_windows_only():
    item = CORPUS["external-cmd-in-project-bin"]
    # 可执行位 / 无扩展名命令只在 posix 上成立：用题库通用的 `platforms` 字段（#2500）限定
    assert item["platforms"] == ["macos", "linux"] and item["executable"] == ["bin/tavfx-pdfthumb"]
    assert harness.platform_ok(item) is (os.name != "nt")
    assert harness.platform_ok(CORPUS["argv-unpack"]) is True


def test_corpus_items_contain_no_machine_paths():
    text = (EVAL / "corpus.json").read_text(encoding="utf-8")
    for needle in ("/Users/", "/private/tmp", "/Volumes/"):
        assert needle not in text


@pytest.mark.skipif(os.name == "nt", reason="建符号链接要特权；chmod 跟链接走的问题在 posix 上")
def test_rmtree_never_touches_files_behind_symlinks(tmp_path):
    """被测项目里的 venv 链接指向评测机共用的解释器：清理时不许改它的权限（第七轮把 python3.13 / codex 改成了不可执行）。"""
    outside = tmp_path / "shared-python"
    outside.write_text("#!/bin/sh\n", encoding="utf-8")
    outside.chmod(0o755)
    proj = tmp_path / "project"
    (proj / ".venv" / "bin").mkdir(parents=True)
    (proj / ".venv" / "bin" / "python").symlink_to(outside)
    (proj / "ro.csv").write_text("x\n", encoding="utf-8")
    (proj / "ro.csv").chmod(stat.S_IREAD)
    (proj / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
    (proj / "tool").chmod(0o555)
    harness._rmtree(proj)
    assert not proj.exists()
    assert stat.S_IMODE(outside.stat().st_mode) == 0o755
