"""进程在文档交换的两个边界退出。只检查进程退出，不能替代断电测试。"""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import atomicio

_CRASH_WRITER = """
import os, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from tavotto.engine import atomicio as io
target = Path(sys.argv[2])
stop = int(sys.argv[3])
original = io._exchange_document
count = 0
def exchange(src, path):
    global count
    count += 1
    writer = path.with_name("editor")
    writer.write_bytes(b"external" if count == 1 else b"newer")
    os.replace(writer, path)
    backup = original(src, path)
    if count == stop:
        os._exit(72)
    return backup

io._exchange_document = exchange
io.write_document_bytes(target, b"candidate", io.ExpectedRevision(io.revision_of(b"original")))
"""


@pytest.mark.parametrize(
    ("stop", "visible", "spare"),
    [(1, b"candidate", b"external"), (2, b"external", b"newer")],
)
def test_process_exit_leaves_displaced_edits_outside_temp_cleanup(tmp_path, stop, visible, spare):
    target = tmp_path / "排版.json"
    target.write_bytes(b"original")
    source = Path(atomicio.__file__).resolve().parents[2]
    child = subprocess.run(
        [sys.executable, "-IB", "-c", _CRASH_WRITER, str(source), str(target), str(stop)],
        capture_output=True,
        timeout=30,
    )
    assert child.returncode == 72, child.stderr
    assert target.read_bytes() == visible
    (backup,) = tmp_path.glob("recover-*.bak")
    assert backup.read_bytes() == spare
    assert atomicio.tmp_target(backup.name) is None
    # 真正的清理器也跑一轮，放入一个同龄的可回收样本作阳性对照。
    orphan = tmp_path / f"{target.name}.321.1.tmp"
    orphan.write_bytes(b"incomplete")
    os.utime(backup, (10, 10))
    os.utime(orphan, (10, 10))
    assert atomicio.reap_orphan_tmps(tmp_path, now=10**11) == [orphan.name]
    assert not orphan.exists()
    assert backup.read_bytes() == spare
    assert target.read_bytes() == visible


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 创建链接需要特殊权限")
@pytest.mark.parametrize("entry", ["directory", "symlink", "fifo"])
def test_swapped_non_file_is_never_read_or_deleted(entry, tmp_path, monkeypatch):
    target = tmp_path / "文档.json"
    target.write_bytes(b"original")
    outside = tmp_path / "untouched"
    outside.write_bytes(b"outside")
    expected = atomicio.ExpectedRevision(atomicio.revision_of(b"original"))
    exchange = atomicio._exchange_document
    seen = []
    read = Path.read_bytes

    def check_read(path):
        if seen and path.exists():
            assert os.path.samestat(path.lstat(), seen[0]) is False
        return read(path)

    def replace(src, dest):
        if not seen:
            target.unlink()
            if entry == "directory":
                target.mkdir()
                (target / "nested").write_bytes(b"keep")
            elif entry == "symlink":
                target.symlink_to(outside)
            else:
                os.mkfifo(target)
            seen.append(target.lstat())
        return exchange(src, dest)

    monkeypatch.setattr(atomicio, "_exchange_document", replace)
    monkeypatch.setattr(Path, "read_bytes", check_read)
    with pytest.raises((atomicio.RevisionUnreadable, atomicio.AtomicWriteError)):
        atomicio.write_document_bytes(target, b"candidate", expected)
    assert len(seen) == 1 and os.path.samestat(seen[0], target.lstat())
    assert outside.read_bytes() == b"outside"
    if entry == "directory":
        assert (target / "nested").read_bytes() == b"keep"
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize("error", [32, 1175, 1176, 1177])
def test_replacefile_failure_keeps_the_actual_original(tmp_path, monkeypatch, error):
    """只模拟系统调用的四种失败结果。断言落盘与对外异常，不能把 1177 当作未发布。"""
    target = tmp_path / "doc.json"
    target.write_bytes(b"original")
    expected = atomicio.ExpectedRevision(atomicio.revision_of(b"original"))
    calls = []

    def fail(src, dest, backup):
        assert dest == target and src.read_bytes() == b"candidate"
        assert backup.parent == target.parent and backup.read_bytes() == b""
        calls.append(backup)
        if error == 1177:
            os.replace(dest, backup)
        cause = PermissionError("blocked") if error == 32 else OSError("rename")
        cause.winerror = error
        raise cause

    monkeypatch.setattr(atomicio, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(atomicio, "_replace_with_backup", fail)
    failure = atomicio.DocumentRecoveryRequired if error == 1177 else atomicio.AtomicWriteError
    with pytest.raises(failure) as exc:
        atomicio.write_document_bytes(target, b"candidate", expected)
    assert exc.value.__cause__.winerror == error
    (reserved,) = calls
    original = reserved if error == 1177 else target
    assert list(tmp_path.iterdir()) == [original]
    assert original.read_bytes() == b"original"
    if error != 1177:
        assert exc.value.public_code == ("file_locked" if error == 32 else "replace_failed")
