"""scripts/ci/step_watchdog.py：挂死 → 取证 → 清场 → 重试一次（issue #1911）。

被包装的「构建」是 tmp_path 里的一个小 shell 脚本：按计数文件决定这一次是挂死还是成功，
挂死时还会起一个 `sleep` 孙进程——用来证明终止的是整棵自己起的进程树。
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="看门狗只支持 POSIX（进程组 / ps）")

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ci" / "step_watchdog.py"


def _run(args: list[str], env_extra: dict | None = None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
        check=False,
    )


def _fake_build(tmp_path: Path, hang_first: int, exit_code: int = 0) -> tuple[Path, Path, Path]:
    """前 hang_first 次挂死（起孙进程后睡死），之后 exit_code 退出。返回 (脚本, 计数文件, 孙进程 pid 文件)。"""
    count = tmp_path / "count"
    grand = tmp_path / "grandchild.pid"
    script = tmp_path / "fake_build.sh"
    script.write_text(
        f"""#!/bin/sh
n=$(cat "{count}" 2>/dev/null || echo 0)
n=$((n + 1))
echo "$n" > "{count}"
if [ "$n" -le {hang_first} ]; then
  sleep 300 &
  echo $! > "{grand}"
  wait
fi
exit {exit_code}
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, count, grand


def _gone(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    return False


def test_hang_once_then_retry_succeeds(tmp_path):
    script, count, grand = _fake_build(tmp_path, hang_first=1)
    partial = tmp_path / "dist" / "Tavotto"
    partial.mkdir(parents=True)
    (partial / "half.bin").write_text("x", encoding="utf-8")
    diag = tmp_path / "diag"

    r = _run(
        [
            "--timeout-min",
            "0.03",
            "--diag-dir",
            str(diag),
            "--clean",
            str(partial.parent),
            "--",
            str(script),
        ]
    )

    assert r.returncode == 0, r.stdout + r.stderr
    assert count.read_text(encoding="utf-8").strip() == "2"  # 恰好重试一次
    assert not partial.parent.exists()  # 半成品被清
    report = (diag / "attempt-1.txt").read_text(encoding="utf-8")
    assert "pid,ppid,etime,stat,command" in report and "df -h" in report
    assert "sleep 300" in report  # 孙进程在取证时还活着、被记进了后代表
    assert "::warning::" in r.stdout and "原地重试" in r.stdout
    assert _gone(int(grand.read_text(encoding="utf-8")))  # 孙进程随进程树被终止


def test_second_timeout_fails_loudly(tmp_path):
    script, count, grand = _fake_build(tmp_path, hang_first=99)
    r = _run(["--timeout-min", "0.03", "--diag-dir", str(tmp_path / "diag"), "--", str(script)])

    assert r.returncode == 124
    assert count.read_text(encoding="utf-8").strip() == "2"  # 默认 2 次、不会无限重试
    assert "::error" in r.stdout and "#1911" in r.stdout
    assert (tmp_path / "diag" / "attempt-2.txt").is_file()
    assert _gone(int(grand.read_text(encoding="utf-8")))


def test_real_failure_is_not_retried(tmp_path):
    script, count, _ = _fake_build(tmp_path, hang_first=0, exit_code=3)
    r = _run(["--timeout-min", "1", "--", str(script)])

    assert r.returncode == 3
    assert count.read_text(encoding="utf-8").strip() == "1"  # 编译错误不重跑
    assert not (tmp_path / "diag").exists()


def test_zero_timeout_is_passthrough(tmp_path):
    script, count, _ = _fake_build(tmp_path, hang_first=0, exit_code=0)
    r = _run(["--timeout-min", "0", "--", str(script)])

    assert r.returncode == 0
    assert count.read_text(encoding="utf-8").strip() == "1"
    assert "未设看门狗" in r.stdout


@pytest.mark.skipif(sys.platform != "darwin", reason="sample 只在 macOS")
def test_macos_samples_the_longest_running_descendants(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "sample.log"
    fake = bindir / "sample"
    fake.write_text(
        f'#!/bin/sh\necho "$@" >> "{log}"\necho "Sampling process $1"\n', encoding="utf-8"
    )
    fake.chmod(0o755)
    script, _, _ = _fake_build(tmp_path, hang_first=99)

    r = _run(
        [
            "--timeout-min",
            "0.03",
            "--attempts",
            "1",
            "--diag-dir",
            str(tmp_path / "diag"),
            "--",
            str(script),
        ],
        {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"},
    )

    assert r.returncode == 124
    calls = log.read_text(encoding="utf-8").split("\n")
    assert any(c.endswith(" 5") for c in calls if c)  # sample <pid> 5
    assert list((tmp_path / "diag").glob("attempt-1-sample-*.txt"))


def test_parse_etime():
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    try:
        import step_watchdog as sw
    finally:
        sys.path.pop(0)
    assert sw.parse_etime("05:09") == 309
    assert sw.parse_etime("1:02:03") == 3723
    assert sw.parse_etime("2-00:00:01") == 172801
    assert sw.parse_etime("garbage") == 0


def test_missing_command_is_a_usage_error():
    r = _run(["--timeout-min", "1"])
    assert r.returncode == 2 and "::error::" in r.stdout
