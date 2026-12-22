"""The optional Windows startup pass must never change picker results or the input ledger."""

from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace

import pytest

from tavotto.engine import facemetadata, pool


def test_only_registered_regular_system_faces_can_seed_the_picker(tmp_path, monkeypatch):
    directory = tmp_path.resolve() / "Fonts"
    directory.mkdir()
    external = tmp_path / "outside.ttf"
    external.write_bytes(b"outside")
    files = [
        directory / name
        for name in ("test.ttc", "broken.ttf", "changed.ttf", "unused.ttf", "desktop.ini")
    ]
    for file in files:
        file.write_bytes(b"font")
    monkeypatch.setattr(facemetadata, "_windows_font_directory", lambda: str(directory))
    opened = []

    def open_face(path, index):
        opened.append((path, index))
        if path == str(files[1]):
            raise OSError("denied")
        if path == str(files[2]):
            files[2].write_bytes(b"replacement")
        return SimpleNamespace(
            fname=path,
            face_index=index,
            get_sfnt=lambda: {},
            get_charmap=lambda: {65: 1},
            get_char_index=lambda cp: int(index == 1 and cp == 0x4E2D),
        )

    def face(name, index=0):
        return SimpleNamespace(fname=os.fspath(name), index=index)

    entries = [
        face(external),
        face(files[4]),
        face(directory / ".." / "outside.ttf"),
        face("test.ttc"),
        face(files[1]),
        face(files[2]),
        face(files[0]),
        face(files[0]),
        face(files[0], 1),
    ]
    measured = facemetadata.windows_picker_metadata(entries, open_face, (".ttf", ".ttc"))
    assert opened == [(str(files[i]), j) for i, j in ((1, 0), (2, 0), (0, 0), (0, 1))]
    assert measured == {
        facemetadata.font_file_key(files[0], 0): (True, {}),
        facemetadata.font_file_key(files[0], 1): (False, {}),
    }


def test_system_font_symlinks_never_expand_startup_reads(tmp_path, monkeypatch):
    directory = tmp_path.resolve() / "Fonts"
    directory.mkdir()
    target = tmp_path / "project.ttf"
    target.write_bytes(b"font")
    link = directory / "indirect.ttf"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    monkeypatch.setattr(facemetadata, "_windows_font_directory", lambda: str(directory))
    calls = []
    entries = [SimpleNamespace(fname=str(link))]
    assert not facemetadata.windows_picker_metadata(
        entries, lambda *args: calls.append(args), (".ttf",)
    )
    assert not calls


@pytest.mark.parametrize("problem", ["wrong_file", "wrong_index", "missing_names", "missing_cmap"])
def test_picker_does_not_cache_wrong_or_incomplete_faces(tmp_path, monkeypatch, problem):
    directory = tmp_path.resolve() / "Fonts"
    directory.mkdir()
    regular = directory / "regular.ttc"
    regular.write_bytes(b"test")
    monkeypatch.setattr(facemetadata, "_windows_font_directory", lambda: str(directory))
    opened = []

    def denied():
        raise OSError("unreadable font table")

    def open_face(path, index):
        opened.append((path, index))
        return SimpleNamespace(
            fname=path + ".other" if problem == "wrong_file" else path,
            face_index=0 if problem == "wrong_index" else index,
            get_sfnt=denied if problem == "missing_names" else dict,
            get_char_index=lambda cp: 0,
            get_charmap=denied if problem == "missing_cmap" else dict,
        )

    entries = [SimpleNamespace(fname=str(regular), index=1)]
    assert not facemetadata.windows_picker_metadata(entries, open_face, (".ttc",))
    assert opened == [(str(regular), 1)]


def test_picker_handoff_never_masks_a_project_read_or_remapped_font(tmp_path):
    try:
        python = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("Matplotlib worker unavailable")
    code = """\
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
from tavotto.engine import worker

catalog = worker._PKG.facemetadata
path = Path(sys.argv[2]).resolve()
project = path / "project"
project.mkdir()
local = project / "local.ttf"
system = path / "system.ttf"
for f in (local, system):
    f.write_bytes(b"initial")
a, b = [catalog.font_file_key(p, 0) for p in (local, system)]
catalog.imported.clear()
mock = SimpleNamespace(figures_dir=project, input_remap=[{}], write_roots=None)
observed = {a: (False, {}), b: (True, {})}
worker._adopt_picker_metadata(mock, observed)
assert not catalog.imported
mock.input_remap = []
mock.write_roots = []
worker._adopt_picker_metadata(mock, observed)
assert not catalog.imported
mock.write_roots = None
worker._adopt_picker_metadata(mock, observed)
assert catalog.imported == {b: (True, {})}
manifest = worker._PKG.manifest
assert manifest._face_metadata(b) == (True, {})
assert not catalog.imported
system.write_bytes(b"replacement")
assert manifest._face_metadata(catalog.font_file_key(system, 0)) == (False, {})
if sys.platform == "win32":
    sys.argv[1:] = ["--wait-argv"]
    actual = worker._startup_picker_metadata()
    assert actual
    for key, value in actual.items():
        assert manifest._face_metadata(key) == value
    sys.argv[1:] = []
catalog.windows_picker_metadata = lambda *args: observed
sys.platform = "linux"
sys.argv[1:] = ["--wait-argv"]
assert not worker._startup_picker_metadata()
sys.platform = "win32"
sys.argv[1:] = []
assert not worker._startup_picker_metadata()
sys.argv[1:] = ["--wait-argv"]
sys.dont_write_bytecode = False
assert not worker._startup_picker_metadata()
sys.dont_write_bytecode = True
assert worker._startup_picker_metadata() == observed
def denied(*args):
    raise OSError("enumeration denied")
catalog.windows_picker_metadata = denied
assert not worker._startup_picker_metadata()
"""
    subprocess.run(
        [python, "-I", "-B", "-c", code, str(pool.WORKER_PY.parents[2]), str(tmp_path)],
        timeout=180,
        check=True,
    )
