"""第三方许可声明生成器与 copyleft 门禁（issue #182，B3）。

看护：`scripts/ci/third_party_notices.py`、`packaging/third_party_overrides.json`、`tauri.conf.json` 的资源映射、
`ci.yml` 里的门禁步骤、`build_desktop.py` 的生成接线。真闭包（cargo metadata / pnpm / 已装 Python）的扫描在 CI 的
`frontend` job 里跑（`--check`），这里的用例不依赖 cargo / node_modules，用合成条目证明门禁会红。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "third_party_notices", ROOT / "scripts" / "ci" / "third_party_notices.py"
)
tpn = importlib.util.module_from_spec(_spec)
sys.modules["third_party_notices"] = tpn
_spec.loader.exec_module(tpn)


def _entry(name="dep", license="MIT", section="rust", version="1.0.0", **kw):
    kw.setdefault("url", "")
    return tpn.Entry(section=section, name=name, version=version, license=license, texts=[], **kw)


@pytest.mark.parametrize(
    ("expr", "copyleft"),
    [
        ("MIT", False),
        ("Apache-2.0 WITH LLVM-exception", False),
        ("MPL-2.0", False),
        ("MIT OR Apache-2.0 OR LGPL-2.1-or-later", False),  # r-efi：接收者可选宽松分支
        ("GPL-3.0-or-later", True),
        ("AGPL-3.0-only", True),
        ("LGPL-2.1-only", True),
        ("MIT AND GPL-2.0-only", True),
        ("GPL-2.0-only OR LGPL-3.0-only", True),  # 两支都是 copyleft
        ("GNU General Public License v3 (GPLv3)", True),
        ("GNU Lesser General Public License", True),
        ("BSD License", False),
    ],
)
def test_expression_copyleft(expr, copyleft):
    assert tpn.expression_is_copyleft(expr) is copyleft


def test_injected_gpl_dependency_fails_the_gate():
    errors, _ = tpn.gate([_entry("evil", "GPL-3.0-only")], [])
    assert len(errors) == 1 and "evil" in errors[0]


def test_reviewed_copyleft_passes_but_is_listed_as_pending():
    review = [
        dict(
            section="rust",
            name="evil",
            version="1.0.0",
            license="GPL-3.0-only",
            layer="src-tauri",
            reason="x",
        )
    ]
    errors, pending = tpn.gate([_entry("evil", "GPL-3.0-only")], review)
    assert errors == [] and len(pending) == 1


def test_stale_or_incomplete_review_entries_fail():
    stale = [dict(section="rust", name="gone", version="1", license="GPL", layer="x", reason="y")]
    assert tpn.gate([], stale)[0]
    incomplete = [dict(section="rust", name="evil", version="1.0.0", license="GPL-3.0-only")]
    assert tpn.gate([_entry("evil", "GPL-3.0-only")], incomplete)[0]


def test_the_copyleft_palette_asset_is_the_only_allowed_place():
    assets = tpn.asset_entries()
    assert assets and all(tpn.expression_is_copyleft(a["license"]) for a in assets), (
        "ggsci 应当读成 GPL"
    )
    assert tpn.gate(assets, [])[0] == []


def test_check_mode_exits_nonzero_when_a_gpl_dependency_is_injected(monkeypatch, capsys):
    clean = [_entry("fine", "MIT")]

    def fake_collect(**_kw):
        return list(clean), [], []

    monkeypatch.setattr(tpn, "collect", fake_collect)
    monkeypatch.setattr(tpn, "_carried_by_check", lambda _e: [])
    monkeypatch.setattr(
        tpn, "load_overrides", lambda: {"copyleft_review": [], "native_libraries": []}
    )
    assert tpn.main(["--check"]) == 0
    clean.append(_entry("evil-gpl", "GPL-3.0-only"))
    assert tpn.main(["--check"]) == 1
    assert "evil-gpl" in capsys.readouterr().err


def test_generate_refuses_to_write_when_the_gate_is_red(monkeypatch, tmp_path):
    monkeypatch.setattr(tpn, "collect", lambda **_k: ([_entry("evil", "AGPL-3.0-only")], [], []))
    monkeypatch.setattr(tpn, "_carried_by_check", lambda _e: [])
    monkeypatch.setattr(
        tpn, "load_overrides", lambda: {"copyleft_review": [], "native_libraries": []}
    )
    out = tmp_path / "N.txt"
    assert tpn.main(["--generate", str(out)]) == 1
    assert not out.exists()


def _fake_pnpm(monkeypatch, payload, which="/opt/bin/pnpm.cmd"):
    import subprocess

    seen = {}

    def run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(tpn.shutil, "which", lambda name: which if name == "pnpm" else None)
    monkeypatch.setattr(tpn.subprocess, "run", run)
    return seen


def test_frontend_launches_the_resolved_pnpm_path(monkeypatch):
    """Windows 上是 pnpm.cmd 垫片：shell=False 起裸 `pnpm` 会 FileNotFoundError（Codex #2814 P1）。"""
    seen = _fake_pnpm(monkeypatch, {})
    tpn.frontend_closure()
    assert seen["cmd"][0] == "/opt/bin/pnpm.cmd"


def test_frontend_without_pnpm_is_a_problem_not_a_crash(monkeypatch):
    monkeypatch.setattr(tpn.shutil, "which", lambda name: None)
    entries, problems = tpn.frontend_closure()
    assert entries == [] and problems and "pnpm" in problems[0]


@pytest.mark.parametrize("bucket", ["Unknown", ""])
def test_frontend_unknown_license_counts_as_missing_metadata(monkeypatch, tmp_path, bucket):
    """pnpm 把没有许可证元数据的包归到 "Unknown"：必须进「缺元数据」门禁（Codex #2814 P2）。"""
    pkg = {"name": "mystery", "versions": ["0.1.0"], "paths": [str(tmp_path)], "homepage": ""}
    _fake_pnpm(monkeypatch, {bucket: [pkg]})
    entries, _ = tpn.frontend_closure()
    assert [e["license"] for e in entries] == ["(no license metadata)"]


def test_render_lists_mpl_source_and_dedupes_texts():
    a = _entry("cssparser", "MPL-2.0", url="https://github.com/servo/rust-cssparser")
    a["texts"] = [("LICENSE", "Mozilla text")]
    a["mpl"] = True
    a["source_url"] = "https://crates.io/crates/cssparser/1.0.0"
    b = _entry("selectors", "MPL-2.0")
    b["texts"] = [("LICENSE", "Mozilla text")]
    b["mpl"] = True
    b["source_url"] = "https://crates.io/crates/selectors/1.0.0"
    text = tpn.render([a, b])
    assert "https://crates.io/crates/cssparser/1.0.0" in text
    assert "https://crates.io/crates/selectors/1.0.0" in text
    assert text.count("Mozilla text") == 1, "相同许可证正文只收一份"


def test_overrides_cover_exactly_the_runtime_lock():
    overrides = json.loads(
        (ROOT / "packaging" / "third_party_overrides.json").read_text(encoding="utf-8")
    )
    lock = json.loads((ROOT / "packaging" / "runtime-lock.json").read_text(encoding="utf-8"))
    pinned = {tpn._norm(n) for t in lock["targets"].values() for n in t["packages"]}
    table = {tpn._norm(k) for k in overrides["python_runtime_licenses"]}
    assert pinned == table, (
        f"runtime-lock 与 python_runtime_licenses 对不上：缺 {pinned - table}，多 {table - pinned}"
    )
    assert not [
        k
        for k, v in overrides["python_runtime_licenses"].items()
        if tpn.expression_is_copyleft(v["license"])
    ]


def test_native_library_list_is_complete_and_sourced():
    overrides = json.loads(
        (ROOT / "packaging" / "third_party_overrides.json").read_text(encoding="utf-8")
    )
    names = " ".join(r["name"] for r in overrides["native_libraries"])
    for needle in ("PDFium", "HarfBuzz", "libsodium", "qpdf"):
        assert needle in names
    for row in overrides["native_libraries"]:
        assert row["license"] and row["source_url"].startswith("https://") and row["carried_by"]


def test_installer_bundles_the_generated_notices():
    conf = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    assert (
        conf["bundle"]["resources"].get("../build/THIRD_PARTY_NOTICES.txt")
        == "THIRD_PARTY_NOTICES.txt"
    )
    build = (ROOT / "scripts" / "build_desktop.py").read_text(encoding="utf-8")
    assert "third_party_notices.py" in build and "build_notices(" in build


def test_ci_stubs_and_gate_step_exist():
    import yaml

    # 按解析后的工作流判，不按原文计数：原文里 `run: … && : > …` 是一行合法的 shell，
    # 却让整份 ci.yml 解析失败（`: ` 被当成映射），CI 一次都没跑起来（#2814 第一版）
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    runs = [
        str(step.get("run", "")) for job in doc["jobs"].values() for step in job.get("steps", [])
    ]
    stubs = [r for r in runs if "build/THIRD_PARTY_NOTICES.txt" in r and "--check" not in r]
    assert len(stubs) == 2, "两处 tauri-build 的空 sidecar 步骤都要摆空声明文件"
    assert any("scripts/ci/third_party_notices.py --check" in r for r in runs)
