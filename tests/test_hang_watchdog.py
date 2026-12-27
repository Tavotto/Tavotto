"""用例级挂死看门狗（issue #1226）：真起一个内层会话，让一条用例故意睡过很小的阈值。

不依赖真实的长时间等待：阈值给 2 秒，睡 120 秒，期望内层在几秒内以退出码 1 结束并把 nodeid、
线程栈、子进程名单打到 stderr。内层用例和一条「正常很快」的对照一起跑，证明没有误杀。
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import textwrap
import time

import pytest

from support import hang_watchdog as hw

REPO = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolate_from_shard_evidence(monkeypatch):
    """CI 的分片 pytest 步骤设了 TAVOTTO_TEST_EVIDENCE_DIR：本文件里进程内的单元用例会故意走一遍
    挂死 / 会话超时报告（exit 被注入、进程不退），不隔离就会往真分片的 hang-report.txt 追加一份
    「某用例挂死」的假报告，跟着 artifact 上传，误导之后看证据的人。真起内层会话的用例经 `_inner`
    另给环境，不受影响。"""
    monkeypatch.delenv(hw.EVIDENCE_ENV, raising=False)


CONFTEST = """
import importlib.util, sys
sys.path.insert(0, {tests!r})
spec = importlib.util.spec_from_file_location("outer_tests_conftest", {conftest!r})
mod = importlib.util.module_from_spec(spec)
sys.modules["outer_tests_conftest"] = mod
spec.loader.exec_module(mod)
# 只借真 conftest 里的这一个钩子，其余（兜底数据目录、分片选项、遥测门禁……）与本探针无关。
pytest_runtest_protocol = mod.pytest_runtest_protocol
pytest_sessionstart = mod.pytest_sessionstart
"""


def _inner(tmp_path, body: str, **env_extra):
    """在 tmp_path 里造一个只借用真 conftest 看门狗钩子的内层会话。"""
    (tmp_path / "conftest.py").write_text(
        CONFTEST.format(tests=str(REPO / "tests"), conftest=str(REPO / "tests" / "conftest.py")),
        encoding="utf-8",
    )
    inner = tmp_path / "test_inner_probe.py"
    inner.write_text(textwrap.dedent(body), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("TAVOTTO_TEST_")}
    env.update(env_extra)
    started = time.monotonic()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-o",
            "faulthandler_timeout=0",
            "-q",
            str(inner),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return proc, time.monotonic() - started


HANG_BODY = """
    import time

    def test_fast_control():
        assert True

    def test_sleeps_forever():
        time.sleep(120)
"""


def test_hung_case_is_named_dumped_and_ends_the_process(tmp_path):
    proc, elapsed = _inner(tmp_path, HANG_BODY, TAVOTTO_TEST_HANG_SECONDS="2")
    err = proc.stdout + proc.stderr
    assert proc.returncode == hw.HANG_EXIT_CODE, err
    assert elapsed < 60, elapsed  # 没有等 120 秒的 sleep
    assert "test_inner_probe.py::test_sleeps_forever" in err, err
    after = err.split("用例挂死", 1)[1]
    assert "Current thread" in after or "Thread 0x" in after, err
    assert "in test_sleeps_forever" in after, err  # 栈里指到了卡住的那一行
    assert "子进程：" in err, err
    assert "test_fast_control" not in err.split("用例挂死", 1)[1], err  # 对照用例没被误杀


def test_watchdog_is_off_by_default(tmp_path):
    proc, _ = _inner(tmp_path, "def test_ok():\n    assert True\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "用例挂死" not in proc.stdout + proc.stderr
    assert "[slow-test" not in proc.stdout + proc.stderr


def test_slow_case_leaves_a_live_note_without_failing(tmp_path):
    proc, _ = _inner(
        tmp_path,
        "import time\n\ndef test_a_bit_slow():\n    time.sleep(1.2)\n",
        TAVOTTO_TEST_HANG_SECONDS="60",
        TAVOTTO_TEST_SLOW_NOTE_SECONDS="1",
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "test_inner_probe.py::test_a_bit_slow" in out and "[slow-test" in out, out


@pytest.mark.parametrize("raw", [None, "", "0", "-5", "abc"])
def test_bad_or_missing_limit_means_disabled(raw):
    env = {} if raw is None else {hw.HANG_ENV: raw}
    assert hw.hang_seconds(env) is None
    assert hw.slow_note_seconds(env) is None


def test_slow_note_threshold_defaults_and_overrides():
    assert hw.slow_note_seconds({hw.HANG_ENV: "900"}) == hw.DEFAULT_SLOW_NOTE_SECONDS
    assert hw.slow_note_seconds({hw.HANG_ENV: "900", hw.SLOW_NOTE_ENV: "5"}) == 5
    assert (
        hw.slow_note_seconds({hw.HANG_ENV: "900", hw.SLOW_NOTE_ENV: "junk"})
        == hw.DEFAULT_SLOW_NOTE_SECONDS
    )


def test_report_and_exit_names_the_case_and_calls_exit():
    out, codes = [], []
    hw.report_and_exit("t.py::x", 7, write=out.append, exit_fn=codes.append)
    text = "".join(out)
    assert "t.py::x" in text
    assert "子进程：" in text
    assert codes == [hw.HANG_EXIT_CODE]


def test_ci_arms_the_watchdog_on_both_sharded_backend_lanes():
    """没有这一条，机制写得再对，CI 上也是一次都不会触发的空门禁。"""
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    step = re.compile(
        r"      - name: pytest\n        timeout-minutes: (?P<step>[^\n]+)\n        env:\n          "
        + hw.HANG_ENV
        + r': "(?P<hang>\d+)"\n          '
        + hw.SESSION_ENV
        + r": (?P<session>[^\n]+)\n          "
        + hw.EVIDENCE_ENV
        + r": \$\{\{ runner\.temp \}\}\n"
        r"        run: >-\n          python -m pytest --shard="
    )
    for job_id in ("backend-fast", "backend-platforms"):
        start = text.index(f"\n  {job_id}:\n")
        end = text.find("\n  # ───", start)
        match = step.search(text, start, end if end > 0 else len(text))
        assert match, f"{job_id} 的分片 pytest 步骤没有设置 {hw.HANG_ENV}"
        # 必须大于 pytest.ini 里 300 秒的 faulthandler 打栈线（先看到栈、再退出），且远小于 job 上限 90 分钟。
        assert 300 < int(match.group("hang")) <= 1800, (job_id, match.group("hang"))
        # 整片会话上限（#3057）：必须小于 step 超时（先点名再被兜底），step 超时必须小于 job 超时；
        # 每个出现的数值都要核（matrix 表达式里 `A && x || y` 的两个分支）。
        job_block = text[start : end if end > 0 else len(text)]
        job_limit = int(re.search(r"(?m)^    timeout-minutes: (\d+)", job_block).group(1))
        sessions = [int(x.strip("'\"")) for x in re.findall(r"\d+", match.group("session"))]
        steps = [int(x) for x in re.findall(r"\d+", match.group("step"))]
        assert (
            len(sessions) == len(steps)
            and sessions
            and all(sess + 120 <= st * 60 <= sess + 600 for sess, st in zip(sessions, steps))
        ), (job_id, sessions, steps)
        # 余量：不能比近 15 个成功合并组里该腿最慢的 pytest 步骤（backend-fast 48，2026-12-26 实测；其余 46 / 63，2026-12-17 实测）更紧。
        floor = {"backend-fast": [48], "backend-platforms": [63, 46]}[job_id]
        assert all(
            sess / 60 >= worst * 1.15
            for sess, worst in zip(sorted(sessions, reverse=True), sorted(floor, reverse=True))
        ), (job_id, sessions)
        assert max(steps) < job_limit, (job_id, steps, job_limit)


def test_report_survives_a_cp1252_stderr_and_still_exits(monkeypatch):
    """Windows runner 的 stderr 可能是 cp1252：中文表头不许让计时线程死在 os._exit 之前。"""
    import io

    raw = io.BytesIO()
    fake = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "__stderr__", fake)
    codes = []
    hw.report_and_exit("t.py::中文", 7, exit_fn=codes.append)
    fake.flush()
    assert codes == [hw.HANG_EXIT_CODE]
    assert "t.py::".encode() in raw.getvalue()


def test_exit_is_reached_even_when_the_writer_raises():
    def boom(_text):
        raise UnicodeEncodeError("ascii", "x", 0, 1, "boom")

    codes = []
    hw.report_and_exit("t.py::x", 7, write=boom, exit_fn=codes.append)
    assert codes == [hw.HANG_EXIT_CODE]


@pytest.mark.skipif(os.name == "nt", reason="ps 只在 POSIX")
def test_no_children_is_reported_as_none_not_as_the_ps_probe():
    """在一个刚起的干净解释器里调用：断言的主语是「没有后代时不把 ps 探针自己报出来」，与本片前面的
    用例有没有留下仍在退出中的子进程无关（#1285：同片残留的 renderchild 让它随分片组成随机红）。"""
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from support import hang_watchdog as hw; print(hw.describe_children())",
        ],
        cwd=REPO / "tests",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=True,
    ).stdout
    assert "没有子进程" in out, out
    assert "ps -axo" not in out, out


@pytest.mark.skipif(os.name == "nt", reason="ps 只在 POSIX")
def test_real_child_is_listed():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        out = hw.describe_children()
        assert f"pid={child.pid} " in out, out
    finally:
        child.kill()
        child.wait()


@pytest.mark.skipif(os.name == "nt", reason="ps 只在 POSIX")
def test_child_command_line_is_not_truncated():
    """#1285：Linux 的 ps 在 stdout 不是终端时把命令行截在 80 列，CI 报告只剩 `python -m`。"""
    tail = "x" * 300 + "-END"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", tail])
    try:
        out = hw.describe_children()
        assert f"pid={child.pid} " in out and tail in out, out
    finally:
        child.kill()
        child.wait()


# ---------------------------------------------------------------------------
# 整片会话上限 + 落盘证据（#3057）
# ---------------------------------------------------------------------------


def test_session_limit_names_the_running_case_ends_the_process_and_leaves_files(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    # 不比墙钟（L-090）：内层那条用例 sleep 120 秒、_inner 的 subprocess 超时也是 120 秒——
    # 会话上限没生效就会 TimeoutExpired 而不是走到下面；退出码是看门狗专用码，说明是它结束的进程。
    proc, _ = _inner(
        tmp_path,
        HANG_BODY,
        TAVOTTO_TEST_SESSION_SECONDS="2",
        TAVOTTO_TEST_EVIDENCE_DIR=str(evidence),
    )
    err = proc.stdout + proc.stderr
    assert proc.returncode == hw.HANG_EXIT_CODE, err
    assert "分片会话超时" in err and "test_inner_probe.py::test_sleeps_forever" in err, err
    report = (evidence / hw.REPORT_NAME).read_text(encoding="utf-8")
    assert "分片会话超时" in report and "test_sleeps_forever" in report, report
    assert "子进程：" in report, report
    progress = (evidence / hw.PROGRESS_NAME).read_text(encoding="utf-8")
    assert "已开始 2 条" in progress and "test_sleeps_forever" in progress, progress


def test_progress_file_is_written_without_any_limit_and_session_off_by_default(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    proc, _ = _inner(
        tmp_path,
        "def test_a():\n    assert True\n\ndef test_b():\n    assert True\n",
        TAVOTTO_TEST_EVIDENCE_DIR=str(evidence),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "已开始 2 条" in (evidence / hw.PROGRESS_NAME).read_text(encoding="utf-8")
    assert not (evidence / hw.REPORT_NAME).exists()  # 没超时就不写报告


@pytest.mark.parametrize("raw", [None, "", "0", "-5", "abc"])
def test_bad_or_missing_session_limit_means_disabled(raw):
    env = {} if raw is None else {hw.SESSION_ENV: raw}
    assert hw.session_seconds(env) is None


def test_unwritable_evidence_dir_never_breaks_the_run(tmp_path):
    proc, _ = _inner(
        tmp_path,
        "def test_a():\n    assert True\n",
        TAVOTTO_TEST_EVIDENCE_DIR=str(tmp_path / "no" / "such" / "dir"),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_session_report_reaches_exit_even_when_the_writer_raises():
    def boom(_text):
        raise UnicodeEncodeError("ascii", "x", 0, 1, "boom")

    codes = []
    hw.session_report_and_exit(hw.Progress(), 7, write=boom, exit_fn=codes.append)
    assert codes == [hw.HANG_EXIT_CODE]


def test_unit_cases_never_write_into_the_real_shard_evidence_dir():
    """回归（#3072 评审）：即使外层分片设了证据目录，本文件的进程内用例也看不到它。"""
    assert hw.EVIDENCE_ENV not in os.environ
    assert not hw.evidence_dir()
