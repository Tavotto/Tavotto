"""安装文件清单（TVD-MHQJ）：构建侧写的格式与壳侧读的格式同一份（`tests/golden/desktop_install_manifest.json`）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

GOLDEN = json.loads(
    (Path(__file__).parent / "golden" / "desktop_install_manifest.json").read_text("utf-8")
)


def test_name_and_header_are_the_golden_pair():
    import build_desktop as bd

    assert bd.INSTALL_MANIFEST_NAME == GOLDEN["file_name"]
    assert bd.INSTALL_MANIFEST_HEADER == GOLDEN["header"]
    assert {
        "files": list(bd.INSTALL_MANIFEST_HASHED_FILES),
        "under": bd.INSTALL_MANIFEST_HASHED_UNDER,
        "suffix": bd.INSTALL_MANIFEST_HASHED_SUFFIX,
    } == GOLDEN["hashed"]


def test_the_manifest_lists_every_file_once_sorted_relative_and_not_itself(tmp_path):
    import build_desktop as bd

    side = tmp_path / "Tavotto"
    (side / "_internal" / "pkg").mkdir(parents=True)
    for rel in ("Tavotto.exe", "_internal/b.dll", "_internal/pkg/_a.pyd", "_internal/a.dll"):
        (side / rel).write_bytes(b"x")
    # 旧的清单（重跑构建）不把自己记进去
    (side / GOLDEN["file_name"]).write_text("stale\n", encoding="utf-8")
    assert bd.write_install_manifest(side) == 4
    raw = (side / GOLDEN["file_name"]).read_bytes()
    assert b"\r\n" not in raw, "换行固定 LF：壳在任何平台上按同一种格式读"
    lines = raw.decode("utf-8").splitlines()
    assert lines[0] == GOLDEN["header"]
    assert lines[1:] == [
        "Tavotto.exe",
        "_internal/a.dll",
        "_internal/b.dll",
        "_internal/pkg/_a.pyd",
    ]


def test_data_files_the_engine_reads_at_startup_carry_a_content_digest(tmp_path):
    """TVD-T56B：内容坏了的 JSON 在、也读得了，只核在不在看不出来。签名会改的二进制不记摘要。"""
    import build_desktop as bd

    side = tmp_path / "Tavotto"
    vec = GOLDEN["digest_vector"]
    rel, digest = vec["line"].split("\t")
    hashed = {rel, *GOLDEN["hashed"]["files"], "_internal/tavotto/profiles/b.json"}
    plain = {
        "Tavotto.exe",
        "_internal/tavotto/x.pyd",
        "_internal/tavotto/w.js",
        "_internal/o/c.json",
    }
    for r in hashed | plain:
        (side / r).parent.mkdir(parents=True, exist_ok=True)
        (side / r).write_bytes(vec["content"].encode())
    bd.write_install_manifest(side)
    lines = (side / GOLDEN["file_name"]).read_text("utf-8").splitlines()[1:]
    assert vec["line"] in lines
    assert {x for x in lines if "\t" not in x} == plain
    assert {tuple(x.split("\t")) for x in lines if "\t" in x} == {(r, digest) for r in hashed}


def test_every_json_read_while_importing_the_app_is_covered_by_the_digest_rule():
    """判据的主语是「import tavotto.app 时真读了哪些包内数据文件」：用审计钩子量，不靠手写名单。"""
    import os
    import subprocess

    import build_desktop as bd

    code = (
        "import sys, pathlib, tavotto\n"
        "root = pathlib.Path(tavotto.__file__).resolve().parent\n"
        "seen = set()\n"
        "def hook(ev, args):\n"
        "    if ev == 'open' and isinstance(args[0], (str, pathlib.Path)):\n"
        "        s = str(args[0])\n"
        "        if s.startswith(str(root)) and not s.endswith(('.py', '.pyc')) and '__pycache__' not in s:\n"
        "            seen.add(s)\n"
        "sys.addaudithook(hook)\n"
        "import tavotto.app\n"
        "print('\\n'.join('R ' + pathlib.Path(s).relative_to(root).as_posix() for s in sorted(seen)))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=True,
        env={**os.environ, "PYTHONPATH": str(REPO / "src"), "PYTHONUTF8": "1"},
    )
    read = [x[2:] for x in r.stdout.splitlines() if x.startswith("R ")]
    assert "engine/ai_catalog.json" in read, "探针没量到东西"
    missed = [x for x in read if not bd.manifest_hashes_content("_internal/tavotto/" + x)]
    assert missed == [], "启动期读的数据文件没有内容摘要：损坏时救援页又会只剩「重新启动」"


def test_an_empty_sidecar_dir_stops_the_build(tmp_path):
    import build_desktop as bd

    (tmp_path / "Tavotto").mkdir()
    with pytest.raises(SystemExit):
        bd.write_install_manifest(tmp_path / "Tavotto")


def test_the_manifest_is_written_after_the_last_sidecar_self_check_and_before_tauri():
    """清单记的必须是进安装包的那一份：写在所有成品自检之后、`--skip-tauri` 分叉（发行链在那里停下交给 Tauri）之前。"""
    src = (Path(__file__).resolve().parents[1] / "scripts" / "build_desktop.py").read_text("utf-8")
    body = src[src.index("def main()") :]
    write = body.index("write_install_manifest(sidecar.parent)")
    assert body.index('"run", "python", "x.py"') < write < body.index("if args.skip_tauri:")
