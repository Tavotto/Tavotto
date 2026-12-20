"""scripts/ci/notarize_submit.py：公证提交的瞬时错误重试与 JSON 解析报错（issue #1911）。

`xcrun` 是 PATH 上的假二进制：按计数文件逐次回放预设的 (退出码, stdout, stderr)。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="假 xcrun 是 POSIX shell 脚本")

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "notarize_submit.py"
CREDS = ["--apple-id", "a@example.com", "--password", "pw", "--team-id", "T"]


def _fake_xcrun(tmp_path: Path, replies: list[tuple[int, str, str]]) -> dict:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (tmp_path / "replies.json").write_text(json.dumps(replies), encoding="utf-8")
    (bindir / "xcrun").write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
cnt = Path({str(tmp_path / "count")!r})
n = int(cnt.read_text() or 0) if cnt.exists() else 0
cnt.write_text(str(n + 1))
replies = json.loads(Path({str(tmp_path / "replies.json")!r}).read_text())
rc, out, err = replies[min(n, len(replies) - 1)]
sys.stdout.write(out); sys.stderr.write(err)
sys.exit(rc)
""",
        encoding="utf-8",
    )
    (bindir / "xcrun").chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}


def _submit(env, extra=()):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "submit", "x.dmg", "--backoff", "0", *extra, "--", *CREDS],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=False,
    )


def _calls(tmp_path: Path) -> int:
    return int((tmp_path / "count").read_text(encoding="utf-8"))


ABORT = "Error: abortedUpload(Error Domain=NSURLErrorDomain Code=-1005)"


def test_aborted_upload_is_retried_then_succeeds(tmp_path):
    env = _fake_xcrun(tmp_path, [(1, "", ABORT), (1, "", ABORT), (0, '{"id": "abc-123"}', "")])
    r = _submit(env)
    assert r.returncode == 0 and r.stdout.strip() == "abc-123"  # stdout 只有 ID
    assert _calls(tmp_path) == 3
    assert "abortedUpload" in r.stderr


def test_gives_up_after_three_attempts_with_clear_error(tmp_path):
    env = _fake_xcrun(tmp_path, [(1, "", ABORT)])
    r = _submit(env)
    assert r.returncode == 1 and _calls(tmp_path) == 3
    assert "::error title=公证提交失败" in r.stdout and "abortedUpload" in r.stdout
    assert "Traceback" not in r.stderr


def test_credential_errors_are_not_retried(tmp_path):
    env = _fake_xcrun(tmp_path, [(1, "", "Error: HTTP status code: 401. Invalid credentials.")])
    r = _submit(env)
    assert r.returncode == 1 and _calls(tmp_path) == 1


def test_exit_zero_without_id_is_not_retried(tmp_path):
    env = _fake_xcrun(tmp_path, [(0, "{}", "")])
    r = _submit(env)
    assert r.returncode == 1 and _calls(tmp_path) == 1


def test_empty_output_with_failure_counts_as_transient(tmp_path):
    env = _fake_xcrun(tmp_path, [(1, "", ""), (0, '{"id": "zzz"}', "")])
    r = _submit(env)
    assert r.returncode == 0 and r.stdout.strip() == "zzz" and _calls(tmp_path) == 2


def _field(key, stdin):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "field", key],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def test_field_reads_status():
    r = _field("status", '{"id": "1", "status": "Accepted"}')
    assert r.returncode == 0 and r.stdout.strip() == "Accepted"


@pytest.mark.parametrize("bad", ["", "   \n", "Error: boom", '["x"]', '{"id": "1"}'])
def test_field_reports_unparseable_output_without_traceback(bad):
    r = _field("status", bad)
    assert r.returncode == 1
    assert "::error title=公证输出无法解析" in r.stdout
    assert "JSONDecodeError" not in r.stderr and "Traceback" not in r.stderr
