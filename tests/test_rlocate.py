"""找 Rscript（`engine/rlocate.py`，ADR 0221 修订 §十二-3 / ADR 0224）。

判据的主语：`find_rscript` 交出的路径；「用 R 运行」的默认 Rscript（`resolve_rscript(None)`）与系统组件清单 `rscript`
复验用的是同一个函数。注册表一律注入，不读真注册表；文件都建在临时目录里。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tavotto.engine import nativeggplot, rlocate, runcodes, syscomponents as sc


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_path_wins_over_the_usual_install_locations(tmp_path, monkeypatch):
    on_path = _exe(tmp_path / "bin" / "Rscript")
    framework = _exe(tmp_path / "framework" / "Rscript")
    monkeypatch.setattr(rlocate.shutil, "which", lambda name: str(on_path))
    monkeypatch.setattr(rlocate, "candidates", lambda: [framework])
    assert rlocate.find_rscript() == str(on_path)


def test_an_r_missing_from_path_is_still_found_where_installers_put_it(tmp_path, monkeypatch):
    framework = _exe(tmp_path / "framework" / "Rscript")
    monkeypatch.setattr(rlocate.shutil, "which", lambda name: None)
    monkeypatch.setattr(rlocate, "candidates", lambda: [tmp_path / "nope" / "Rscript", framework])
    assert rlocate.find_rscript() == str(framework)


def test_nothing_usable_means_no_r(tmp_path, monkeypatch):
    monkeypatch.setattr(rlocate.shutil, "which", lambda name: None)
    folder = tmp_path / "Rscript"
    folder.mkdir()  # 同名目录不是 Rscript
    monkeypatch.setattr(rlocate, "candidates", lambda: [folder, tmp_path / "missing"])
    assert rlocate.find_rscript() is None


@pytest.mark.skipif(os.name == "nt", reason="Windows 不看执行位")
def test_a_file_that_cannot_be_executed_is_skipped(tmp_path, monkeypatch):
    plain = tmp_path / "plain" / "Rscript"
    plain.parent.mkdir()
    plain.write_text("", encoding="utf-8")
    plain.chmod(0o644)
    monkeypatch.setattr(rlocate.shutil, "which", lambda name: None)
    monkeypatch.setattr(rlocate, "candidates", lambda: [plain])
    assert rlocate.find_rscript() is None


def test_macos_looks_at_the_cran_framework_and_homebrew():
    found = [p.as_posix() for p in rlocate.candidates("darwin")]
    assert found[0] == "/Library/Frameworks/R.framework/Resources/bin/Rscript"
    assert "/opt/homebrew/bin/Rscript" in found and "/usr/local/bin/Rscript" in found


def test_windows_prefers_the_registry_then_the_newest_default_install(tmp_path, monkeypatch):
    program_files = tmp_path / "Program Files"
    for version in ("R-4.3.3", "R-4.10.0", "R-4.5.1", "not-R"):
        (program_files / "R" / version).mkdir(parents=True)
    local = tmp_path / "Local"
    (local / "Programs" / "R" / "R-4.6.0").mkdir(parents=True)
    registered = str(tmp_path / "Registered" / "R-4.4.0")
    monkeypatch.setattr(rlocate, "_registry_install_paths", lambda: [registered])
    env = {"ProgramFiles": str(program_files), "LOCALAPPDATA": str(local)}
    found = rlocate.candidates("win32", env)
    homes = [p.parent.parent for p in found]
    assert [h.name for h in homes] == ["R-4.4.0", "R-4.10.0", "R-4.5.1", "R-4.3.3", "R-4.6.0"]
    assert all(p.name == "Rscript.exe" and p.parent.name == "bin" for p in found)


def test_run_with_r_and_the_install_check_use_the_same_finder(tmp_path, monkeypatch):
    """「装好了」的复验通过，「用 R 运行」就一定找得到同一个 Rscript（反之亦然）。"""
    name = "Rscript.exe" if sys.platform == "win32" else "Rscript"
    found = _exe(tmp_path / "R" / "bin" / name)
    monkeypatch.setattr(rlocate, "find_rscript", lambda: str(found))
    comp = sc.load_manifest()["r_runtime"]
    assert sc.is_installed(comp) is True
    assert nativeggplot.resolve_rscript(None) == str(found)
    monkeypatch.setattr(rlocate, "find_rscript", lambda: None)
    assert sc.is_installed(comp) is False
    with pytest.raises(runcodes.RunError):
        nativeggplot.resolve_rscript(None)
