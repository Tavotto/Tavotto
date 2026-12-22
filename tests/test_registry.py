"""注册表加载与校验：重复 stem 报错、方言/成本枚举、文件缺失。"""

import json
import sys
from pathlib import Path

import pytest

from tavotto.engine import discover, registry


@pytest.fixture(autouse=True)
def _isolate():
    """registry 是模块级状态；每个用例前后清空，避免串味。"""
    registry.load_data({"scripts": {}}, source="<test-reset>")
    yield
    registry.load_data({"scripts": {}}, source="<test-reset>")


VALID = {
    "version": 1,
    "scripts": {
        "fig_a.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["FigA_1", "FigA_2"]},
        "fig_b.py": {"entry": "render", "cost": "heavy", "notes": "3d", "stems": ["FigB_1"]},
    },
}


def test_load_from_file_and_lookup(tmp_path):
    registry.registry_path(tmp_path).write_text(
        json.dumps(VALID, ensure_ascii=False), encoding="utf-8"
    )
    registry.load(tmp_path)
    assert registry.loaded()
    assert registry.for_stem("FigA_2") == {
        "script": "fig_a.py",
        "entry": "main",
        "cost": "light",
        "notes": "",
    }
    assert registry.for_stem("FigB_1")["notes"] == "3d"
    assert registry.for_stem("nope") is None
    assert registry.all_scripts() == ["fig_a.py", "fig_b.py"]
    assert registry.stems_of("fig_a.py") == ["FigA_1", "FigA_2"]


def test_missing_file_raises_filenotfound(tmp_path):
    with pytest.raises(FileNotFoundError):
        registry.load(tmp_path)


@pytest.mark.parametrize("step", ["stat", "read_text"])
@pytest.mark.parametrize("operation", ["load", "register"])
def test_short_registry_lock_keeps_all_previous_owners(tmp_path, monkeypatch, step, operation):
    path = registry.registry_path(tmp_path)
    path.write_text(json.dumps(VALID), encoding="utf-8")
    # 旧名也在时，暂时读不了新文件仍不能退回旧版。
    (tmp_path / registry.LEGACY_REGISTRY_NAME).write_text('{"scripts":{}}', encoding="utf-8")
    original = getattr(Path, step)
    failures = [32, 33]
    pauses = []

    def busy(p, *args, **kwargs):
        if p == path and failures:
            error = PermissionError("busy")
            error.winerror = failures.pop(0)
            raise error
        return original(p, *args, **kwargs)

    monkeypatch.setattr(Path, step, busy)
    monkeypatch.setattr(registry, "sleep", pauses.append, raising=False)
    written = []
    if operation == "register":
        discover.register(tmp_path, "fresh.py", ["poster"], on_written=written.append)
        assert len(written) == 1
    loaded = registry.open_registry(tmp_path)
    assert loaded.for_stem("FigA_2")["script"] == "fig_a.py"
    assert loaded.for_stem("FigB_1")["notes"] == "3d"
    assert bool(loaded.for_stem("poster")) == (operation == "register")
    assert failures == [] and pauses == [0.05, 0.05]


@pytest.mark.parametrize(("code", "attempts"), [(5, 1), (32, 5), (33, 5)])
def test_unreadable_registry_never_becomes_an_empty_project(tmp_path, monkeypatch, code, attempts):
    path = registry.registry_path(tmp_path)
    path.write_text(json.dumps(VALID), encoding="utf-8")
    before = path.read_bytes()
    original = Path.read_text
    calls, pauses, written = [], [], []

    def denied(p, *args, **kwargs):
        if p == path:
            calls.append(p)
            error = PermissionError("access")
            error.winerror = code
            raise error
        return original(p, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    monkeypatch.setattr(registry, "sleep", pauses.append, raising=False)
    with pytest.raises(PermissionError):
        registry.open_registry(tmp_path)
    with pytest.raises(PermissionError):
        discover.register(tmp_path, "fresh.py", ["poster"], on_written=written.append)
    assert calls == [path] * (2 * attempts)
    assert pauses == [0.05] * (2 * (attempts - 1))
    assert path.read_bytes() == before and not written


@pytest.mark.parametrize("bad", [b"{oops", b"null", b'{"scripts":[]}', b"\xff"])
def test_a_broken_registry_cannot_be_replaced_by_registration(tmp_path, monkeypatch, bad):
    path = registry.registry_path(tmp_path)
    path.write_bytes(bad)
    pauses = []
    monkeypatch.setattr(registry, "sleep", pauses.append, raising=False)
    with pytest.raises(RuntimeError):
        discover.register(tmp_path, "fresh.py", ["poster"])
    assert path.read_bytes() == bad and not pauses


def test_registry_disappearing_after_stat_is_not_an_invitation_to_redraft(tmp_path, monkeypatch):
    path = registry.registry_path(tmp_path)
    path.write_text(json.dumps(VALID), encoding="utf-8")
    before = path.read_bytes()
    read = Path.read_text

    def vanished(p, *args, **kwargs):
        if p == path:
            raise FileNotFoundError("file being replaced")
        return read(p, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", vanished)
    with pytest.raises(OSError) as caught:
        registry.open_registry(tmp_path)
    assert not isinstance(caught.value, FileNotFoundError)
    with pytest.raises(OSError):
        discover.register(tmp_path, "fresh.py", ["poster"])
    assert path.read_bytes() == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows exclusive file handle")
def test_real_registry_lock_released_during_read_backoff(tmp_path, monkeypatch):
    import _winapi

    path = registry.registry_path(tmp_path)
    path.write_text(json.dumps(VALID), encoding="utf-8")
    handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
    pauses = []

    def release(delay):
        if not pauses:
            _winapi.CloseHandle(handle)
        pauses.append(delay)

    monkeypatch.setattr(registry, "sleep", release, raising=False)
    try:
        loaded = registry.open_registry(tmp_path)
    finally:
        if not pauses:
            _winapi.CloseHandle(handle)
    assert pauses == [0.05]
    assert loaded.for_stem("FigB_1")["notes"] == "3d"


def test_duplicate_stem_raises_with_both_scripts():
    bad = {
        "scripts": {
            "one.py": {"entry": "main", "cost": "light", "stems": ["X"]},
            "two.py": {"entry": "main", "cost": "light", "stems": ["X"]},
        }
    }
    with pytest.raises(RuntimeError, match="one.py.*two.py"):
        registry.load_data(bad)


def test_custom_entry_name_accepted():
    """入口名不限于 main/render——worker 是 getattr(module, entry)() 直接调的，
    图库按自己习惯把入口叫 plot()/build() 完全合法。"""
    registry.load_data({"scripts": {"a.py": {"entry": "plot", "stems": ["A"]}}})
    assert registry.for_stem("A")["entry"] == "plot"
    registry.load_data({"scripts": {}}, source="<test-reset>")


def test_invalid_entry_and_cost_rejected():
    with pytest.raises(RuntimeError, match="entry 非法"):
        registry.load_data({"scripts": {"a.py": {"entry": "not an entry", "stems": []}}})
    with pytest.raises(RuntimeError, match="entry 非法"):
        registry.load_data({"scripts": {"a.py": {"entry": 3, "stems": []}}})
    with pytest.raises(RuntimeError, match="cost 非法"):
        registry.load_data({"scripts": {"a.py": {"entry": "main", "cost": "huge", "stems": []}}})


def test_invalid_json_raises_runtime(tmp_path):
    registry.registry_path(tmp_path).write_text("{oops", encoding="utf-8")
    with pytest.raises(RuntimeError, match="合法 JSON"):
        registry.load(tmp_path)


def test_defaults_entry_main_cost_medium():
    registry.load_data({"scripts": {"a.py": {"stems": ["S"]}}})
    assert registry.for_stem("S") == {
        "script": "a.py",
        "entry": "main",
        "cost": "medium",
        "notes": "",
    }
