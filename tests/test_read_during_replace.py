"""读文档时正好撞上保存的替换（Windows）：短暂重试，不回 500；真读不了仍照旧报错。"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import atomicio

DOC_ID = "read-while-saving"


@pytest.fixture
def blocked(monkeypatch):
    """让目标文件的前 N 次读取抛 Windows 那种只有 errno、没有 winerror 的 PermissionError。"""

    def arm(target: Path, times: int) -> list[Path]:
        real, tries = Path.read_bytes, []

        def read(self):
            if self == target:
                tries.append(self)
                if len(tries) <= times:
                    raise PermissionError(errno.EACCES, "Permission denied", str(self))
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", read)
        monkeypatch.setattr(atomicio.time, "sleep", lambda _s: None)
        return tries

    return arm


@pytest.mark.parametrize("times", [1, 4])
def test_a_brief_block_is_retried_on_windows(tmp_path, monkeypatch, blocked, times):
    target = tmp_path / "doc.json"
    target.write_bytes(b"{}")
    monkeypatch.setattr(atomicio, "_WINDOWS", True)
    tries = blocked(target, times)
    assert atomicio.read_bytes_during_replace(target) == b"{}"
    assert len(tries) == times + 1


def test_a_file_that_stays_unreadable_still_raises(tmp_path, monkeypatch, blocked):
    target = tmp_path / "doc.json"
    target.write_bytes(b"{}")
    monkeypatch.setattr(atomicio, "_WINDOWS", True)
    tries = blocked(target, 99)
    with pytest.raises(PermissionError):
        atomicio.read_bytes_during_replace(target)
    assert len(tries) == 5


def test_other_platforms_do_not_retry(tmp_path, monkeypatch, blocked):
    target = tmp_path / "doc.json"
    target.write_bytes(b"{}")
    monkeypatch.setattr(atomicio, "_WINDOWS", False)
    tries = blocked(target, 1)
    with pytest.raises(PermissionError):
        atomicio.read_bytes_during_replace(target)
    assert len(tries) == 1


def test_a_missing_file_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(atomicio, "_WINDOWS", True)
    monkeypatch.setattr(atomicio.time, "sleep", lambda _s: pytest.fail("不该等"))
    with pytest.raises(FileNotFoundError):
        atomicio.read_bytes_during_replace(tmp_path / "gone.json")


@pytest.mark.parametrize(("times", "status"), [(1, 200), (99, 500)])
def test_the_autosave_endpoint_survives_a_save_in_progress(monkeypatch, blocked, times, status):
    target = m._autosave_path(DOC_ID)
    target.parent.mkdir(parents=True, exist_ok=True)
    body = b'{"schema": 3, "canvases": []}'
    target.write_bytes(body)
    try:
        monkeypatch.setattr(atomicio, "_WINDOWS", True)
        monkeypatch.setitem(m.app.config, "PROPAGATE_EXCEPTIONS", False)
        blocked(target, times)
        resp = m.app.test_client().get(f"/api/autosave/{DOC_ID}")
        assert resp.status_code == status  # 读不动仍是 500，绝不折成 404
        if status == 200:
            assert resp.data == body
            assert resp.headers["X-Tavotto-Revision"] == atomicio.revision_of(body)
    finally:
        target.unlink(missing_ok=True)
