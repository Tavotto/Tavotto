"""render child 与 RenderHost（统一实施包 U07，ADR 0066）——U02 的 `test_foundation_u02_render_child.py` 收编。

两层：

* **假 child**（任何机器，主仓库 .venv 就能跑）：同一套行协议的小脚本，验父进程的控制流——串行 + 无串包、
  有界队列背压、超时 kill + reap + 下一次恢复、崩溃 / 外杀恢复、父侧像素预算、close、256 KiB 的 chatty
  输出被并发排空（`tests/test_source_hygiene.py` 对 `stdout=PIPE` 的动态前提）。
* **真 child**（pypdfium2 在子进程主线程里渲染 U00 夹具 / U06 evidence）：候选包不在时 **skip 并写明理由**
  （skip 是 not_run，不是绿）；在 rc-venv / `foundation-u06-rendercore.yml` 里真跑——probe 含 /UserUnit、
  render 的尺寸规则与 straight alpha、child 侧预算、坏 PDF 结构化错误且 child 不死、超时 → kill → reap → 恢复、
  并发 preview / probe / inspect 全部经同一个 child 顺序处理（RC-047）。
"""

from __future__ import annotations

import importlib.util
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest

from tavotto.rendercore import renderchild as rc, renderhost as rh

SUPPORT = Path(__file__).resolve().parent / "support"
if str(SUPPORT) not in sys.path:
    sys.path.insert(0, str(SUPPORT))
import procprobe  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "foundation" / "pdf_png_assets"
U06_PDF = ROOT / "docs" / "implementation" / "tavotto-foundation" / "evidence" / "u06" / "u06.pdf"

HAS_PDFIUM = importlib.util.find_spec("pypdfium2") is not None
HAS_PIKEPDF = importlib.util.find_spec("pikepdf") is not None

#: 假 child：同一套行协议；`hang` 睡到被杀，`crash` 直接 _exit，`render` 写一个 2×1 RGBA 原样文件。
FAKE_CHILD = r"""
import json, os, sys, time
seq = 0
out = sys.stdout.buffer
for raw in sys.stdin.buffer:
    req = json.loads(raw)
    seq += 1
    op = req["op"]
    if op == "ping":
        resp = {"id": req["id"], "ok": True, "seq": seq, "pid": os.getpid(), "pdfium": "fake"}
    elif op == "close":
        out.write((json.dumps({"id": req["id"], "ok": True, "seq": seq}) + "\n").encode()); out.flush()
        break
    elif op == "probe":
        resp = {"id": req["id"], "ok": True, "seq": seq, "pages": 1, "page": 0, "width_pt": 200.0, "height_pt": 100.0,
                "raw_width_pt": 200.0, "raw_height_pt": 100.0, "user_unit": 1.0, "rotation": 0,
                "media_box": [0, 0, 200, 100], "crop_box": [0, 0, 200, 100]}
    elif op == "render":
        if req["pdf"].endswith("chatty.pdf"):
            # 应答前吐 256 KiB 的「日志」：父进程不并发排空的话，这里就会堵在 64 KiB 的管道上
            for _ in range(256):
                out.write(json.dumps({"id": None, "log": "x" * 1000}).encode() + b"\n")
            out.flush()
        w = int(req.get("width_px") or 2)
        if w * w > req["max_pixels"]:
            resp = {"id": req["id"], "ok": False, "seq": seq, "error": {"code": "pixel_budget_exceeded", "message": "child side"}}
        else:
            if req["pdf"].endswith("hangpart.pdf"):
                with open(req["out"] + ".part", "wb") as fh:  # 写到一半被杀：留下 .part
                    fh.write(b"\x00" * 16)
                time.sleep(30)
            if req["pdf"].endswith("hang.pdf"):
                time.sleep(30)
            if req["pdf"].endswith("crash.pdf"):
                os._exit(3)
            if req["pdf"].endswith("slow.pdf"):
                time.sleep(0.3)
            if req["pdf"].endswith("slower.pdf"):
                time.sleep(1.0)
            data = bytes([255, 0, 0, 255, 0, 0, 255, 128])
            with open(req["out"], "wb") as fh:
                fh.write(data)
            if req["pdf"].endswith("nofile.pdf"):
                os.remove(req["out"])  # 说成功，像素文件却不在
            nbytes = 999 if req["pdf"].endswith("shortbytes.pdf") else 8  # 说的与写的对不上
            if req["pdf"].endswith("nullbytes.pdf"):
                nbytes = None  # bytes 字段畸形（null）
            if req["pdf"].endswith("strbytes.pdf"):
                nbytes = "eight"  # bytes 字段畸形（非数字）
            width = 3 if req["pdf"].endswith("badshape.pdf") else 2  # bytes 对得上，尺寸说谎（3×1×4 = 12 ≠ 8）
            resp = {"id": req["id"], "ok": True, "seq": seq, "width": width, "height": 1, "stride": 8, "channels": 4, "bytes": nbytes, "ms": 0}
    else:
        resp = {"id": req["id"], "ok": False, "seq": seq, "error": {"code": "bad_request", "message": op}}
    out.write((json.dumps(resp) + "\n").encode()); out.flush()
"""


@pytest.fixture
def fake_host(tmp_path):
    script = tmp_path / "fake_child.py"
    script.write_text(FAKE_CHILD, encoding="utf-8")
    host = rh.RenderHost(
        [sys.executable, str(script)],
        max_pixels=10_000,
        default_timeout=5,
        max_waiting=4,
        scratch_dir=tmp_path,
    )
    yield host
    host.close()


#: 每个 child 起来那一刻的创建时间（Windows），按 pid 记：`_assert_not_alive` 的主语是**我们起的那个进程**，不是
#: 「这个 pid 此刻有没有进程」——Windows 回收 pid 很快，`os.kill(pid, 0)` 在那里还是 TerminateProcess（见 procprobe）。
_BORN: dict[int, int] = {}


@pytest.fixture(autouse=True)
def _record_child_birth(monkeypatch):
    if os.name != "nt":
        yield
        return
    real_start = rh.RenderHost._start

    def start(self):
        real_start(self)
        if self._proc is not None:
            born = procprobe.started(self._proc.pid)
            if born is not None:
                _BORN[self._proc.pid] = born

    monkeypatch.setattr(rh.RenderHost, "_start", start)
    yield
    _BORN.clear()


def _assert_not_alive(pid: int) -> None:
    if not procprobe.wait_gone(pid, _BORN.get(pid)):
        raise AssertionError(f"pid {pid} 仍然活着（没 kill 或没 reap）")


# ---------------------------------------------------------------------------
# 假 child：父进程控制流
# ---------------------------------------------------------------------------
def test_requests_are_serialized_and_each_thread_gets_its_own_answer(fake_host, tmp_path):
    """8 个线程各发 5 次 render：每个响应的 id 对得上（无串包），child 的 seq 严格递增且恰好等于总请求数
    （所有请求都经同一个 child 顺序处理，没有第二个 child）。"""
    fake_host.max_waiting = 64
    fake_host._slots = threading.BoundedSemaphore(65)
    pdf = tmp_path / "ok.pdf"
    pdf.write_bytes(b"%PDF-")
    seqs: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def work() -> None:
        try:
            for _ in range(5):
                buf = fake_host.render(pdf, width_px=2)
                assert (buf.width, buf.height, buf.channels) == (2, 1, 4)
                assert buf.pixel(1, 0) == (0, 0, 255, 128)
                resp = fake_host.ping()
                with lock:
                    seqs.append(resp["seq"])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert fake_host.starts == 1 and fake_host.pid is not None
    assert len(seqs) == 40 and sorted(seqs) == seqs  # ping 的 seq 递增：只有一个 child、一条队


def test_a_bounded_queue_pushes_back_instead_of_piling_up(fake_host, tmp_path):
    """max_waiting=4：一个慢请求占着锁，再来 4 个在等，第 6 个立刻 `render_queue_full`（不排队、不起第二个 child）。"""
    slow = tmp_path / "slow.pdf"
    slow.write_bytes(b"%PDF-")
    started = threading.Barrier(6)
    results: list[str] = []
    lock = threading.Lock()

    def work(i: int) -> None:
        started.wait()
        time.sleep(0.02 * i)  # 错开一点，让第一个先拿到锁
        try:
            fake_host.render(slow, width_px=2)
            outcome = "ok"
        except rh.RenderChildError as exc:
            outcome = exc.code
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("render_queue_full") >= 1, results
    assert results.count("ok") == 6 - results.count("render_queue_full")
    assert fake_host.starts == 1


def test_the_timeout_covers_waiting_for_the_lock_and_does_not_kill_a_busy_child(
    fake_host, tmp_path
):
    """Codex #471 P2：一个 deadline 管到底。A 拿着锁渲一个 1 s 的慢请求；B 带 0.05 s 超时进来，必须在 A 做完
    **之前**拿到 `render_child_timeout`（不是等 A 做完才开始计时），而且 **child 不被打断**——A 照常成功、没有重启。
    判据的主语是「B 回来时 A 还没完」（`"a" not in results`）+ 一个余量 0.5 s 的上界：第一版写的是 0.3 s 慢请求
    + `elapsed < 0.25`，Windows runner 上 `Lock.acquire(timeout=0.05)` 回来花了 0.28 s，贴边的定时判据量的是
    调度抖动，不是被测行为（2026-09-21 #471 run 35590586039 windows 腿）。"""
    slow = tmp_path / "slower.pdf"
    slow.write_bytes(b"%PDF-")
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    results: dict[str, object] = {}
    started = threading.Event()

    def slow_work() -> None:
        started.set()
        results["a"] = fake_host.render(slow, width_px=2)

    t = threading.Thread(target=slow_work)
    t.start()
    started.wait()
    time.sleep(0.05)  # 让 A 先拿到锁
    t0 = time.monotonic()
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(ok, width_px=2, timeout=0.05)
    elapsed = time.monotonic() - t0
    a_done_when_b_returned = "a" in results
    assert ei.value.code == "render_child_timeout"
    assert not a_done_when_b_returned and elapsed < 0.5, (elapsed, a_done_when_b_returned)
    t.join()
    assert results["a"].width == 2  # A 没被打断
    assert fake_host.pid == pid and fake_host.restarts == 0  # child 没被 kill、没重启
    assert fake_host.render(ok, width_px=2).width == 2


def test_timeout_kills_the_child_and_the_next_request_recovers(fake_host, tmp_path):
    hang = tmp_path / "hang.pdf"
    hang.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    assert pid is not None
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(hang, width_px=2, timeout=0.5)
    assert ei.value.code == "render_child_timeout"
    _assert_not_alive(pid)
    assert fake_host.last_exit is not None, "kill 之后必须 wait() reap"
    assert fake_host.pid is None
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    buf = fake_host.render(ok, width_px=2)
    assert buf.width == 2 and fake_host.restarts == 1 and fake_host.pid not in (None, pid)


def test_child_crash_reports_died_and_the_next_request_recovers(fake_host, tmp_path):
    crash = tmp_path / "crash.pdf"
    crash.write_bytes(b"%PDF-")
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(crash, width_px=2)
    assert ei.value.code == "render_child_died"
    assert fake_host.last_exit == 3
    assert fake_host.ping()["ok"] and fake_host.restarts == 1


def test_external_kill_is_recovered_within_one_request(fake_host):
    fake_host.ping()
    pid = fake_host.pid
    assert pid is not None
    os.kill(pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
    deadline = time.time() + 5
    while fake_host._proc is not None and fake_host._proc.poll() is None:
        assert time.time() < deadline
        time.sleep(0.02)
    resp = fake_host.ping()  # 请求前 poll() 发现已死 → reap → 重启
    assert resp["ok"] and fake_host.restarts == 1 and fake_host.pid != pid


def test_pixel_budget_is_rejected_by_the_parent_before_any_child_call(fake_host, tmp_path):
    pdf = tmp_path / "ok.pdf"
    pdf.write_bytes(b"%PDF-")
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=200, page_size_pt=(100, 100))  # 200×200 > 10 000
    assert ei.value.code == "pixel_budget_exceeded"
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, dpi=1000, page_size_pt=(100, 100))  # 1389² > 10 000
    assert ei.value.code == "pixel_budget_exceeded"
    assert fake_host.starts == 0, "父侧预算先拒，一个 child 都不该起"
    # 父侧粗判（没有 page_size_pt）过了、child 侧按真实尺寸拒：结构化错误，child 不死
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=150)  # 150² = 22 500 > 10 000（假 child 按宽平方判）
    assert ei.value.code == "pixel_budget_exceeded" and fake_host.pid is not None


def test_width_and_dpi_are_mutually_exclusive_and_positive(fake_host, tmp_path):
    pdf = tmp_path / "ok.pdf"
    pdf.write_bytes(b"%PDF-")
    for kwargs in ({}, {"width_px": 2, "dpi": 72}, {"width_px": 0}, {"dpi": -1}):
        with pytest.raises(rh.RenderChildError) as ei:
            fake_host.render(pdf, **kwargs)
        assert ei.value.code == "bad_request", kwargs


def test_reader_drains_more_than_a_pipe_buffer_while_the_child_runs(fake_host, tmp_path):
    """child 在应答前吐 256 KiB：读线程必须在 child 运行期间持续排空（`test_source_hygiene` 那条判据的动态前提）。"""
    chatty = tmp_path / "chatty.pdf"
    chatty.write_bytes(b"%PDF-")
    buf = fake_host.render(chatty, width_px=2, timeout=10)
    assert buf.width == 2


def test_close_lets_the_child_exit_cleanly_and_reaps_it(fake_host):
    fake_host.ping()
    pid = fake_host.pid
    fake_host.close()
    assert fake_host.last_exit == 0 and fake_host.pid is None
    _assert_not_alive(pid)


def test_the_pixel_file_is_removed_after_reading(fake_host, tmp_path):
    pdf = tmp_path / "ok.pdf"
    pdf.write_bytes(b"%PDF-")
    fake_host.render(pdf, width_px=2)
    assert not list(tmp_path.glob("render-*.rgba"))


def test_a_stale_part_file_is_removed_when_the_render_fails(fake_host, tmp_path):
    """Codex #471 P2：child 写到一半被 kill 留下的 `.part` 也要清，不然每次 mkstemp 新名字、失败的高分辨率
    渲染会攒成一堆孤儿。"""
    pdf = tmp_path / "hangpart.pdf"
    pdf.write_bytes(b"%PDF-")
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2, timeout=0.5)
    assert ei.value.code == "render_child_timeout"
    assert not list(tmp_path.glob("render-*.rgba*")), list(tmp_path.glob("render-*"))


def test_a_pixel_file_that_disagrees_with_the_response_reaps_the_child(fake_host, tmp_path):
    """Codex #471 P2：child 说 999 字节、写了 8 字节——协议不可信，与 request() 里的 protocol 失败同一处置：
    kill + reap，下一次请求换一个 child。"""
    pdf = tmp_path / "shortbytes.pdf"
    pdf.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2)
    assert ei.value.code == "render_child_protocol"
    _assert_not_alive(pid)
    assert fake_host.last_exit is not None and fake_host.pid is None
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    assert fake_host.render(ok, width_px=2).width == 2 and fake_host.restarts == 1


def test_a_child_that_cannot_be_spawned_is_a_structured_failure_not_an_oserror(tmp_path):
    """Codex #471 第三轮 P2：exe 不在 / 没权限（冻结产物命令写错）时 `Popen` 抛 OSError——那不是 `RenderChildError`，
    `job.produce` 的 `except RenderChildError` 接不住，整个作业会炸而不是该格式 `format_failed`。现在它是
    `render_child_spawn_failed`；锁与队列槽都释放（第二次请求照样得到同一个结构化错误，不是卡死）。"""
    host = rh.RenderHost(
        [str(tmp_path / "no-such-render-child")], default_timeout=5, scratch_dir=tmp_path
    )
    try:
        for _ in range(2):
            with pytest.raises(rh.RenderChildError) as ei:
                host.ping(timeout=2)
            assert ei.value.code == "render_child_spawn_failed"
            assert "no-such-render-child" in ei.value.message
        assert host.pid is None and host.starts == 2
        pdf = tmp_path / "ok.pdf"
        pdf.write_bytes(b"%PDF-")
        with pytest.raises(rh.RenderChildError) as ei:
            host.render(pdf, width_px=2, timeout=2)
        assert ei.value.code == "render_child_spawn_failed"
        assert not list(tmp_path.glob("render-*.rgba*"))  # 像素临时文件照常清
    finally:
        host.close()


def test_a_response_whose_shape_does_not_fit_the_bytes_is_a_protocol_failure_reaped_in_the_lock(
    fake_host, tmp_path
):
    """Codex #471 第五轮 P2：child 说 bytes=8（对得上），但 width=3 / stride=8 / channels=4 与 8 个字节不成一张图。
    第三轮只核 bytes，`RasterBuffer(...)` 在 request() 释放锁之后才炸（RasterError 不是 RenderChildError：job 整个
    export_failed，说谎的 child 还留着给下一个请求用）。现在 RasterBuffer 在锁内的 verify 里建，建不出来 =
    `render_child_protocol`，释放锁那一刻 child 已被 reap。"""
    pdf = tmp_path / "badshape.pdf"
    pdf.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    inner = fake_host._lock
    reaped_at_release: list[bool] = []

    class SpyLock:
        def acquire(self, *a, **k):
            return inner.acquire(*a, **k)

        def release(self):
            reaped_at_release.append(fake_host._proc is None)
            inner.release()

        def __enter__(self):
            inner.acquire()
            return self

        def __exit__(self, *a):
            self.release()
            return False

    fake_host._lock = SpyLock()
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2)
    assert ei.value.code == "render_child_protocol" and "不成一张图" in ei.value.message
    assert reaped_at_release == [True], reaped_at_release
    _assert_not_alive(pid)
    fake_host._lock = inner
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    assert fake_host.render(ok, width_px=2).width == 2 and fake_host.restarts == 1


def test_a_missing_pixel_file_after_a_successful_reply_is_a_protocol_failure_reaped_in_the_lock(
    fake_host, tmp_path
):
    """Codex #471 第七轮 P2：child 说 ok、像素文件却不在（或读不了）——`read_bytes()` 的 OSError 不是
    `RenderChildError`，会越过处置：锁释放、child 不 reap、job 整个炸。现在它是 `render_child_protocol`，
    释放锁那一刻 child 已被 reap，下一次请求换新 child。"""
    pdf = tmp_path / "nofile.pdf"
    pdf.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    inner = fake_host._lock
    reaped_at_release: list[bool] = []

    class SpyLock:
        def acquire(self, *a, **k):
            return inner.acquire(*a, **k)

        def release(self):
            reaped_at_release.append(fake_host._proc is None)
            inner.release()

        def __enter__(self):
            inner.acquire()
            return self

        def __exit__(self, *a):
            self.release()
            return False

    fake_host._lock = SpyLock()
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2)
    assert ei.value.code == "render_child_protocol" and "读不了" in ei.value.message
    assert reaped_at_release == [True], reaped_at_release
    _assert_not_alive(pid)
    fake_host._lock = inner
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    assert fake_host.render(ok, width_px=2).width == 2 and fake_host.restarts == 1


@pytest.mark.parametrize("name", ["nullbytes.pdf", "strbytes.pdf"])
def test_a_malformed_byte_count_in_a_successful_reply_is_a_protocol_failure_reaped_in_the_lock(
    fake_host, tmp_path, name
):
    """Codex #471 第八轮 P2：id 对、ok 为真，但 `bytes` 是 null / 非数字——`int()` 的 TypeError / ValueError 在
    受保护的构造之前抛，越过处置：锁释放、child 不 reap、job 整个炸。现在 bytes 在锁内的 verify 里解析，畸形 =
    `render_child_protocol`，释放锁那一刻 child 已被 reap，下一次请求换新 child。"""
    pdf = tmp_path / name
    pdf.write_bytes(b"%PDF-")
    fake_host.ping()
    pid = fake_host.pid
    inner = fake_host._lock
    reaped_at_release: list[bool] = []

    class SpyLock:
        def acquire(self, *a, **k):
            return inner.acquire(*a, **k)

        def release(self):
            reaped_at_release.append(fake_host._proc is None)
            inner.release()

        def __enter__(self):
            inner.acquire()
            return self

        def __exit__(self, *a):
            self.release()
            return False

    fake_host._lock = SpyLock()
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2)
    assert ei.value.code == "render_child_protocol" and "bytes 字段不是数" in ei.value.message
    assert reaped_at_release == [True], reaped_at_release
    _assert_not_alive(pid)
    fake_host._lock = inner
    ok = tmp_path / "ok.pdf"
    ok.write_bytes(b"%PDF-")
    assert fake_host.render(ok, width_px=2).width == 2 and fake_host.restarts == 1


def test_pixel_validation_runs_inside_the_request_lock(fake_host, tmp_path):
    """Codex #471 第三轮 P2：像素文件长度核对若在 `request()` 释放锁之后才做，排在后面的请求会在「释放锁 →
    发现说谎 → kill」之间挤进去，和那个 child 说话。判据：render 那次请求**释放锁的那一刻** child 已经被 reap。"""
    pdf = tmp_path / "shortbytes.pdf"
    pdf.write_bytes(b"%PDF-")
    fake_host.ping()
    inner = fake_host._lock
    reaped_at_release: list[bool] = []

    class SpyLock:
        def acquire(self, *a, **k):
            return inner.acquire(*a, **k)

        def release(self):
            reaped_at_release.append(fake_host._proc is None)
            inner.release()

        def __enter__(self):
            inner.acquire()
            return self

        def __exit__(self, *a):
            self.release()
            return False

    fake_host._lock = SpyLock()
    with pytest.raises(rh.RenderChildError) as ei:
        fake_host.render(pdf, width_px=2)
    assert ei.value.code == "render_child_protocol"
    assert reaped_at_release == [True], reaped_at_release


def test_a_child_that_answers_a_band_request_with_something_else_is_reaped(fake_host, tmp_path):
    """条带（ADR 0077 P2）：要的是 [y0, y0 + rows) 这一带，child 回的若不是这一带（假 child 不认条带、照旧回整张），
    就是协议失败——拼进 PNG / TIFF 的会是错位的行。锁内判、kill + reap。"""
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    with pytest.raises(rh.RenderChildError) as exc:
        fake_host.render(pdf, dpi=72.0, band=(0, 1))
    assert exc.value.code == "render_child_protocol" and fake_host.pid is None


def test_error_codes_are_a_closed_set():
    assert set(rc.ERROR_CODES) == {
        "render_child_timeout",
        "render_child_died",
        "render_child_spawn_failed",
        "render_child_protocol",
        "render_queue_full",
        "pixel_budget_exceeded",
        "render_failed",
        "bad_request",
        "render_child_unavailable",
    }
    with pytest.raises(AssertionError):
        rc.RenderChildError("not_a_code", "x")


def test_child_argv_is_this_interpreter_running_the_module_when_not_frozen():
    assert rc.child_argv() == [sys.executable, "-m", "tavotto.rendercore.renderchild"]


def test_importing_the_host_does_not_import_the_candidate_packages():
    """父进程 import renderhost / renderchild 不该拉起 pypdfium2 / pikepdf（native 只在 child 进程里）。"""
    code = (
        "import sys\n"
        "import tavotto.rendercore.renderhost, tavotto.rendercore.renderchild\n"
        "bad = [m for m in ('pypdfium2', 'pikepdf', 'PIL') if m in sys.modules]\n"
        "print(bad)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]),
        },
    )
    assert proc.stdout.strip() == "[]", proc.stdout


# ---------------------------------------------------------------------------
# 真 child（需要 pypdfium2 + pikepdf；没有就 skip 并写明）
# ---------------------------------------------------------------------------
real = pytest.mark.skipif(
    not (HAS_PDFIUM and HAS_PIKEPDF),
    reason="本解释器里没有 pypdfium2 / pikepdf（候选包只装在 rc-venv）——这里是 not_run，不是绿",
)


@pytest.fixture
def real_host(tmp_path):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), env.get("PYTHONPATH", "")])
    host = rh.RenderHost(env=env, default_timeout=60, scratch_dir=tmp_path)
    yield host
    host.close()


@real
def test_real_child_pings_with_its_pdfium_version_and_memory_limit(real_host):
    info = real_host.ping()
    assert info["pdfium"].count(".") >= 2 and info["frozen"] is False
    assert info["memory_limit"] in ("set", "set-but-not-enforced-by-kernel", "unsupported") or info[
        "memory_limit"
    ].startswith("failed")


@real
def test_real_child_probe_reports_the_visible_size_with_rotation_and_userunit(real_host, tmp_path):
    """U00 夹具：CropBox [15 10 285 170] → 270 × 160；合成一页 /Rotate 90 + /UserUnit 2 → 320 × 540
    （PDFium 自己的 get_size() 忽略 UserUnit：child 补上那一次乘）。"""
    p = real_host.probe(FIXTURE / "page.pdf")
    assert (p["pages"], p["width_pt"], p["height_pt"], p["user_unit"], p["rotation"]) == (
        1,
        270.0,
        160.0,
        1.0,
        0,
    )
    assert p["crop_box"] == [15.0, 10.0, 285.0, 170.0] and p["media_box"] == [
        0.0,
        0.0,
        300.0,
        200.0,
    ]
    p = real_host.probe(_rotated_userunit_pdf(tmp_path))
    assert (p["width_pt"], p["height_pt"], p["user_unit"], p["rotation"]) == (320.0, 540.0, 2.0, 90)
    assert (p["raw_width_pt"], p["raw_height_pt"]) == (160.0, 270.0)


@real
def test_real_child_size_is_the_probe_size_without_loading_the_page(real_host, tmp_path):
    """`size` 走 `FPDF_GetPageSizeByIndexF`（不加载页、不解析内容流）：可见尺寸必须与 `probe` 逐项相同——CropBox、
    /Rotate、/UserUnit 三种情形各一；页号越界同样是 `render_failed`、child 不死。"""
    for pdf in (FIXTURE / "page.pdf", _rotated_userunit_pdf(tmp_path), U06_PDF):
        p, s = real_host.probe(pdf), real_host.size(pdf)
        assert (s["pages"], s["width_pt"], s["height_pt"]) == (
            p["pages"],
            p["width_pt"],
            p["height_pt"],
        ), pdf.name
    assert (s["width_pt"], s["height_pt"]) != (0, 0)
    with pytest.raises(rc.RenderChildError) as exc:
        real_host.size(FIXTURE / "page.pdf", page=5)
    assert exc.value.code == "render_failed" and real_host.pid is not None


def _rotated_userunit_pdf(tmp_path) -> Path:
    """MediaBox 300×200、CropBox [15 10 285 170]、/Rotate 90、/UserUnit 2：PDFium 说 160 × 270，物理 320 × 540 pt。"""
    import pikepdf

    pdf = pikepdf.new()
    page = pikepdf.Dictionary(
        Type=pikepdf.Name.Page,
        MediaBox=[0, 0, 300, 200],
        CropBox=[15, 10, 285, 170],
        Rotate=90,
        UserUnit=2,
        Contents=pdf.make_stream(b"0 0 1 rg 20 20 40 30 re f"),
    )
    pdf.pages.append(pikepdf.Page(page))
    pdf.save(tmp_path / "rot.pdf")
    return tmp_path / "rot.pdf"


@real
def test_real_child_dpi_render_is_sized_by_the_physical_page_including_userunit(
    real_host, tmp_path
):
    """Codex #471 第三轮 P2：dpi 是物理密度。/UserUnit 2 的页 PDFium 报 160 × 270，物理 320 × 540 pt——72 dpi
    必须出 320 × 540 像素（与 probe 报的尺寸同一次乘），不是 160 × 270；width_px 路径不受影响。"""
    pdf = _rotated_userunit_pdf(tmp_path)
    by_dpi = real_host.render(pdf, dpi=72, page_size_pt=(320, 540))
    assert (by_dpi.width, by_dpi.height, by_dpi.dpi) == (320, 540, 72.0)
    by_w = real_host.render(pdf, width_px=160, page_size_pt=(320, 540))
    assert (by_w.width, by_w.height) == (160, 270)


@real
def test_real_child_renders_by_width_and_by_dpi_with_round_sizes(real_host):
    """page.pdf 可见 270×160 pt：width_px=400 → 400 × round(160·400/270)=237；dpi=150 → round(562.5)=562 × 333
    （Python 的 `round` 是四舍六入五成双，与旧 `app._export_produce_canvas` 报 `width_px` 用的同一个函数——
    报出去的数就是 buffer 的尺寸）。白底是 RGB（3 通道，没有一条全 255 的 alpha）。"""
    by_w = real_host.render(FIXTURE / "page.pdf", width_px=400, page_size_pt=(270, 160))
    assert (by_w.width, by_w.height, by_w.channels, by_w.dpi) == (400, 237, 3, None)
    by_dpi = real_host.render(FIXTURE / "page.pdf", dpi=150, page_size_pt=(270, 160))
    assert (by_dpi.width, by_dpi.height, by_dpi.channels, by_dpi.dpi) == (562, 333, 3, 150.0)
    assert by_dpi.stride >= by_dpi.width * 3
    assert len(by_dpi.samples) >= by_dpi.stride * (by_dpi.height - 1)
    # 源 (60,45) 在蓝矩形里（CropBox 空间 (45,35)）→ 像素 (45·562/270, 333 − 35·333/160)
    px = by_dpi.pixel(int(45 * 562 / 270), int(333 - 35 * 333 / 160))
    assert px == (0, 0, 255), px


@real
def test_native_grid_cannot_override_page_geometry_or_pixel_budgets(real_host, tmp_path):
    """先在父侧挡住不合理的尺寸，再直接请求 child，确保它也独立核对真实页框和分配预算。"""
    pdf = FIXTURE / "page.pdf"  # 实际 270 × 160 pt
    before = real_host.requests
    real_host.max_pixels = 270 * 160
    for grid, code in (
        ((272, 160), "bad_request"),
        ((270, -1), "bad_request"),
        ((270, 161), "pixel_budget_exceeded"),
    ):
        with pytest.raises(rc.RenderChildError) as exc:
            real_host.render(
                pdf,
                dpi=72,
                page_size_pt=(270, 160),
                native_grid=rc.NativeGrid(size_px=grid, sampling=None),
            )
        assert exc.value.code == code and real_host.requests == before
    target = tmp_path / "bad.rgba"
    for grid, code in (((272, 160), "bad_request"), ((270, 161), "pixel_budget_exceeded")):
        with pytest.raises(rc.RenderChildError) as exc:
            real_host.request(
                "render",
                pdf=str(pdf),
                out=str(target),
                dpi=72,
                native_grid=rc.NativeGrid(size_px=grid, sampling=None),
                max_pixels=real_host.max_pixels,
            )
        assert exc.value.code == code
        assert not target.exists()
    for axes in ((72, 72.1), (71.9, 71.9), (72, 36), (72, 0), (72, "x"), (72,)):
        native = {"size_px": (270, 160), "dpi_xy": axes}
        before = real_host.requests
        with pytest.raises(rc.RenderChildError) as exc:
            real_host.render(pdf, dpi=72, page_size_pt=(270, 160), native_grid=native)
        assert exc.value.code == "bad_request" and real_host.requests == before
        with pytest.raises(rc.RenderChildError) as exc:
            real_host.request("render", pdf=str(pdf), out=str(target), dpi=72, native_grid=native)
        assert exc.value.code == "bad_request"
        assert not target.exists()
    for sampling in ((1, 1, 1.5, 0), (1, -1, 0, 0), (2, 1, 0, 0), (1, 1, 0, "x")):
        native = {"size_px": (270, 160), "sampling": sampling}
        with pytest.raises(rc.RenderChildError) as exc:
            real_host.request("render", pdf=str(pdf), out=str(target), dpi=72, native_grid=native)
        assert exc.value.code == "bad_request"
        assert not target.exists()


@real
def test_real_child_transparent_render_has_straight_alpha_and_white_render_is_opaque(real_host):
    """透明：没画到的地方 alpha 0；page.pdf 里 α=0.5 的红矩形单独落在透明底上时 alpha≈128 且颜色是**straight**
    的红 (255,0,0)——预乘会给 (128,0,0)。白底：RGB 三通道，同一点是红以 0.5 合成到白 (255,128,128)。"""
    t = real_host.render(
        FIXTURE / "page.pdf", width_px=540, transparent=True, page_size_pt=(270, 160)
    )
    assert t.channels == 4 and t.pixel(5, 5) == (0, 0, 0, 0)
    # 源 (170, 110)：红 α=0.5 单独（蓝矩形 40..140 之外、折线之外）→ CropBox (155, 100) → 像素 (310, 320−200=120)
    px = t.pixel(310, 120)
    assert abs(px[3] - 128) <= 2 and px[0] >= 250 and px[1] <= 4 and px[2] <= 4, px
    w = real_host.render(
        FIXTURE / "page.pdf", width_px=540, transparent=False, page_size_pt=(270, 160)
    )
    assert w.channels == 3 and w.pixel(5, 5) == (255, 255, 255)
    got = w.pixel(310, 120)
    assert all(abs(a - b) <= 2 for a, b in zip(got, (255, 128, 128))), got


@real
def test_real_child_child_side_budget_bad_pdf_and_timeout_recovery(real_host, tmp_path):
    # 像素预算 child 侧：绕过父侧精确判据（给错的 page_size_pt），child 打开页面后按真实高度拒
    real_host.max_pixels = 400 * 237 - 1
    with pytest.raises(rh.RenderChildError) as ei:
        real_host.render(FIXTURE / "page.pdf", width_px=400, page_size_pt=(400, 1))
    assert ei.value.code == "pixel_budget_exceeded"
    assert not list(tmp_path.glob("render-*.rgba"))
    real_host.max_pixels = rc.DEFAULT_MAX_PIXELS
    # 坏输入：结构化错误而不是 child 死掉
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 not really")
    with pytest.raises(rh.RenderChildError) as ei:
        real_host.render(bad, width_px=100, page_size_pt=(100, 100))
    assert ei.value.code == "render_failed"
    assert real_host.pid is not None, "坏输入不该杀 child"
    with pytest.raises(rh.RenderChildError) as ei:
        real_host.probe(bad)
    assert ei.value.code == "render_failed"
    # 零超时 → kill → 下一次恢复（真 child、真 kill、真 reap）。
    # 不写 0.0001：那是在跟渲染赛跑——Windows 的 `queue.get(timeout=…)` 受 ~15.6 ms 定时器粒度，实际会多等到
    # 下一个 tick，热 child 渲这页（本机 8–20 ms）可以先交卷，于是 `DID NOT RAISE`（合并组 10-24 / 10-28 三次，
    # 只在 Windows 腿）。timeout=0 在 `_recv` 里于读响应之前就判到点，请求已发出、child 正在渲，与时钟粒度和
    # 渲染快慢都无关；「到点才发现慢」那条路径由上面 fake child 的 hang 用例（0.5 s）覆盖。
    pid = real_host.pid
    with pytest.raises(rh.RenderChildError) as ei:
        real_host.render(FIXTURE / "page.pdf", width_px=3000, page_size_pt=(270, 160), timeout=0)
    assert ei.value.code == "render_child_timeout"
    _assert_not_alive(pid)
    buf = real_host.render(FIXTURE / "page.pdf", width_px=200, page_size_pt=(270, 160))
    assert (buf.width, buf.height) == (200, 119) and real_host.restarts == 1


@real
def test_real_child_inspect_counts_objects_and_extracts_text(real_host):
    info = real_host.inspect(FIXTURE / "page.pdf")
    assert info["pages"] == 1 and info["objects"]["text"] >= 1 and info["objects"]["path"] >= 2
    assert "U00 fixture: y = 3x + 1" in info["text"]


@real
def test_concurrent_probe_render_inspect_all_go_through_one_child_in_order(real_host):
    """RC-047：并发 preview / probe / inspect 没有进程内 native 并发——它们全部经同一个 child、seq 严格递增。"""
    real_host.max_waiting = 64
    real_host._slots = threading.BoundedSemaphore(65)
    errors: list[BaseException] = []
    seqs: list[int] = []
    lock = threading.Lock()

    def work(i: int) -> None:
        try:
            for _ in range(3):
                if i % 3 == 0:
                    real_host.probe(FIXTURE / "page.pdf")
                elif i % 3 == 1:
                    real_host.render(FIXTURE / "page.pdf", width_px=120, page_size_pt=(270, 160))
                else:
                    real_host.inspect(U06_PDF if U06_PDF.is_file() else FIXTURE / "page.pdf")
                with lock:
                    seqs.append(real_host.ping()["seq"])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert real_host.starts == 1 and sorted(seqs) == seqs and len(seqs) == 18


@real
def test_shared_host_is_one_per_process_and_can_be_shut_down():
    rh.shutdown_shared()
    a = rh.shared()
    b = rh.shared()
    assert a is b
    a.ping()
    pid = a.pid
    rh.shutdown_shared()
    _assert_not_alive(pid)
    assert rh.shared() is not a
    rh.shutdown_shared()


@pytest.fixture
def isolated_shared_hosts(monkeypatch):
    """终止只发生在这一组 host；不封住 pytest 进程里其它用例的共享 renderer。"""
    hosts = []

    class Host(rh.RenderHost):
        def __init__(self):
            super().__init__([sys.executable, "-c", FAKE_CHILD], default_timeout=5)
            hosts.append(self)

    monkeypatch.setattr(rh, "RenderHost", Host)
    monkeypatch.setattr(rh, "_SHARED", None)
    monkeypatch.setattr(rh, "_SHARED_STOPPING", threading.Event())
    monkeypatch.setattr(rh, "_SHARED_HOSTS", weakref.WeakSet())
    monkeypatch.setattr(rh, "_SHARED_EXIT_LOCK", threading.Lock())
    yield hosts
    for host in hosts:
        host.close()


def test_final_shutdown_without_a_host_is_lazy_and_repeatable(isolated_shared_hosts):
    rh.shutdown_shared_for_exit()
    rh.shutdown_shared_for_exit()
    with pytest.raises(rh.RenderChildError, match="shutting down") as exc:
        rh.shared()
    assert exc.value.code == "render_child_died"
    assert isolated_shared_hosts == []


def test_final_shutdown_reaps_and_fences_all_held_shared_generations(isolated_shared_hosts):
    old = rh.shared()
    old.ping()
    first = old._proc
    old.close()
    assert first.returncode == 0
    old.ping()  # 普通 close 仍可重开。
    second = old._proc
    rh.shutdown_shared()
    assert second.returncode == 0
    old.ping()  # reset 前留在外面的旧引用仍可用，也必须进入最终回收集合。
    current = rh.shared()
    assert current is not old
    current.ping()
    procs = [old._proc, current._proc]
    starts = [old.starts, current.starts]
    rh.shutdown_shared_for_exit()
    assert [proc.returncode for proc in procs] == [0, 0]
    for host in (old, current):
        with pytest.raises(rh.RenderChildError, match="shutting down") as exc:
            host.ping()
        assert exc.value.code == "render_child_died"
    assert [old.starts, current.starts] == starts
    # 直接创建的 host 不属于应用 shared 生命周期，close/reopen 合同照旧。
    direct = rh.RenderHost()
    direct.ping()
    direct.close()
    direct.ping()
    assert direct.starts == 2


@pytest.mark.parametrize("held", [False, True])
def test_final_shutdown_fences_prewarm_already_past_its_cancel_check(
    isolated_shared_hosts, monkeypatch, caplog, held
):
    import atexit

    from tavotto.rendercore import facade

    entered, release = threading.Event(), threading.Event()
    retained = rh.shared() if held else None
    registered = []

    def delayed_host():
        entered.set()  # facade.run 已经过 cancel.is_set()，尚未取得/使用 host。
        assert release.wait(5)
        return retained if held else rh.shared()

    monkeypatch.setattr(facade, "host", delayed_host)
    monkeypatch.setattr(atexit, "register", lambda *args: registered.append(args))
    monkeypatch.setattr(facade, "_faces", lambda *args: pytest.fail("不应进入 native 预热"))
    thread = facade.prewarm()
    try:
        assert entered.wait(5)
        rh.shutdown_shared_for_exit()
        stop, *args = registered[0]
        stop(*args)  # 保留既有 atexit 取消契约；只设 cancel 挡不住已经越过它的 host/ping。
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert "shutting down" in caplog.text
    assert sum(host.starts for host in isolated_shared_hosts) == 0


def test_final_shutdown_waits_for_inflight_request_and_every_concurrent_caller(
    isolated_shared_hosts, monkeypatch
):
    """真协议 child + 事件握手：请求持锁、第二个请求排队、两个退出者都不能早于 reap 返回。"""
    host = rh.shared()
    host.ping()
    proc = host._proc
    verifying, release = threading.Event(), threading.Event()
    queued, closing, second_exit = threading.Event(), threading.Event(), threading.Event()
    errors, returns = [], []

    class ObservedLock:
        def __init__(self, lock, observed, thread_name):
            self.lock, self.observed, self.thread_name = lock, observed, thread_name

        def acquire(self, *args, **kwargs):
            if threading.current_thread().name == self.thread_name:
                self.observed.set()
            return self.lock.acquire(*args, **kwargs)

        def release(self):
            self.lock.release()

        def __enter__(self):
            self.acquire()

        def __exit__(self, *args):
            self.release()

    monkeypatch.setattr(host, "_lock", ObservedLock(host._lock, queued, "queued-request"))
    monkeypatch.setattr(
        rh, "_SHARED_EXIT_LOCK", ObservedLock(rh._SHARED_EXIT_LOCK, second_exit, "second-exit")
    )
    real_close = host.close

    def close():
        closing.set()
        if threading.current_thread().name == "second-exit":
            second_exit.set()
        real_close()

    monkeypatch.setattr(host, "close", close)

    def verify(resp):
        verifying.set()
        assert release.wait(5)

    def request():
        try:
            host.request("ping", verify=verify)
        except BaseException as exc:
            errors.append(exc)

    def queued_request():
        try:
            host.ping()
            errors.append(AssertionError("排队请求在最终退出开始之后被执行"))
        except rh.RenderChildError as exc:
            if exc.code != "render_child_died" or "shutting down" not in exc.message:
                errors.append(exc)

    def finish():
        try:
            rh.shutdown_shared_for_exit()
            returns.append(proc.returncode)  # 不用 poll/wait 代产品回收。
        except BaseException as exc:
            errors.append(exc)
        finally:
            if threading.current_thread().name == "second-exit":
                second_exit.set()  # 早返回的失效实现也要到达检查点，不能靠等待时长判绿。

    threads = [
        threading.Thread(target=request),
        threading.Thread(target=queued_request, name="queued-request"),
        threading.Thread(target=finish, name="first-exit"),
        threading.Thread(target=finish, name="second-exit"),
    ]
    started = []
    try:
        for thread, event in zip(threads, (verifying, queued, closing, second_exit), strict=True):
            thread.start()
            started.append(thread)
            assert event.wait(5)
        assert returns == [] and proc.returncode is None
    finally:
        release.set()
        for thread in started:
            thread.join(10)
    assert all(not thread.is_alive() for thread in started)
    assert not errors, errors
    assert returns == [0, 0]
    assert host.starts == 1


def test_final_shutdown_interrupts_a_blocked_rpc_within_the_desktop_exit_budget(
    isolated_shared_hosts, monkeypatch
):
    """child 经独立 socket 告知已经收下请求、等待放行；不用 sleep 猜在途时机。

    普通请求仍有 60s deadline；最终退出必须在既有 smoke 的 15s 内结束，不能排在它后面。
    """
    script = r"""
import json, socket, sys
with socket.create_connection(("127.0.0.1", int(sys.argv[1]))) as control:
    for line in sys.stdin:
        req = json.loads(line)
        if req["op"] == "close":
            break
        control.sendall(b"entered")
        control.recv(1)
        print(json.dumps({"id": req["id"], "ok": True}), flush=True)
"""
    host = rh.shared()
    host.default_timeout = 60
    errors, finished, waiting = [], threading.Event(), threading.Event()
    real_start = host._start

    def start():
        real_start()
        real_wait = host._lines.not_empty.wait

        def wait(timeout=None):
            waiting.set()  # 已取得 queue 条件锁；put 只能在下面原子释放锁后唤醒它。
            return real_wait(timeout)

        host._lines.not_empty.wait = wait

    monkeypatch.setattr(host, "_start", start)

    def request():
        try:
            host.ping()
        except rh.RenderChildError as exc:
            errors.append(exc)

    def finish():
        try:
            rh.shutdown_shared_for_exit()
        finally:
            finished.set()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        host.command = [sys.executable, "-c", script, str(listener.getsockname()[1])]
        request_thread = threading.Thread(target=request)
        request_thread.start()
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(5)
            entered = b""
            while len(entered) < 7:
                chunk = connection.recv(7 - len(entered))
                assert chunk
                entered += chunk
            assert entered == b"entered" and waiting.wait(5)
            proc = host._proc
            final_thread = threading.Thread(target=finish)
            final_thread.start()
            try:
                assert finished.wait(15), "最终退出排在了 60s RPC 后面"
                assert proc.returncode is not None, "最终入口返回时 child 尚未 reap"
            finally:
                try:
                    connection.sendall(b"x")  # 失效实现反证也释放自己起的 child。
                except OSError:
                    pass
                request_thread.join(10)
                final_thread.join(10)
    assert not request_thread.is_alive() and not final_thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "render_child_died"
    assert "shutting down" in errors[0].message


@pytest.mark.parametrize("stage", ["before_start", "after_queue", "before_recv", "after_recv"])
def test_final_shutdown_signal_survives_start_and_receive_boundaries(
    isolated_shared_hosts, monkeypatch, stage
):
    host = rh.shared()
    host.default_timeout = 60
    if stage != "after_recv":
        host.command = [
            sys.executable,
            "-c",
            "import sys, threading; sys.stdin.buffer.readline(); threading.Event().wait()",
        ]
    entered, release, closing, finished = (threading.Event() for _ in range(4))
    errors, procs = [], []
    real_start, real_recv, real_close, real_popen = (
        host._start,
        host._recv,
        host.close,
        subprocess.Popen,
    )

    def gate():
        entered.set()
        assert release.wait(5)

    def popen(*args, **kwargs):
        if stage == "after_queue":
            gate()  # _start 已经替换 _lines，尚未把 Popen 赋给 host。
        proc = real_popen(*args, **kwargs)
        procs.append(proc)
        return proc

    def start():
        if stage == "before_start":
            gate()  # _ensure 已经放行；final 的唤醒会进入即将被换掉的旧队列。
        real_start()
        if stage == "after_recv":
            real_get = host._lines.get

            def get(*args, **kwargs):
                line = real_get(*args, **kwargs)
                gate()  # 已有真实响应，但尚未交给 _recv；终止后不再消费旧响应。
                return line

            host._lines.get = get

    def recv(*args, **kwargs):
        if stage == "before_recv":
            gate()
        return real_recv(*args, **kwargs)

    def close():
        closing.set()
        real_close()

    def request():
        try:
            host.ping()
        except rh.RenderChildError as exc:
            errors.append(exc)

    def finish():
        try:
            rh.shutdown_shared_for_exit()
        finally:
            finished.set()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(host, "_start", start)
    monkeypatch.setattr(host, "_recv", recv)
    monkeypatch.setattr(host, "close", close)
    request_thread, final_thread = threading.Thread(target=request), threading.Thread(target=finish)
    request_thread.start()
    try:
        assert entered.wait(5)
        final_thread.start()
        assert closing.wait(5)  # final 已set事件并送出唤醒，才放开被测边界。
        release.set()
        assert finished.wait(15), "最终退出信号在启动/接收边界丢失"
        assert len(procs) == 1 and procs[0].returncode is not None
    finally:
        release.set()
        for proc in procs:
            if proc.poll() is None:
                proc.kill()  # 只收本用例的进程，让失效实现反证也不会留下挂住的 child。
        request_thread.join(10)
        if final_thread.ident is not None:
            final_thread.join(10)
    assert not request_thread.is_alive() and not final_thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "render_child_died"
    assert "shutting down" in errors[0].message


def test_final_shutdown_attempts_every_host_before_reporting_a_close_failure(
    isolated_shared_hosts, monkeypatch
):
    first = rh.shared()
    rh.shutdown_shared()
    second = rh.shared()
    second.ping()
    proc = second._proc
    failure = OSError("injected close failure")

    def fail():
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(
            rh, "_SHARED_HOSTS", [first, second]
        )  # 固定异常发生在有活 child 的 host 之前。
        patch.setattr(first, "close", fail)
        with pytest.raises(OSError) as exc:
            rh.shutdown_shared_for_exit()
        assert exc.value is failure
        assert proc.returncode == 0
    with pytest.raises(rh.RenderChildError, match="shutting down"):
        rh.shared()


@pytest.mark.skipif(not HAS_PDFIUM, reason="pypdfium2 未装（not_run）")
@pytest.mark.parametrize("broken", ["pikepdf", "pypdfium2"])
def test_a_native_dependency_that_fails_to_load_in_the_child_is_backend_unavailable(
    broken, tmp_path
):
    """Codex #539：父进程的预检只看「模块找不找得到」。模块在、原生库起不来（或 pikepdf 根本缺）时，child 以前在
    import 那一行死掉，父进程只看到 render_child_died；pikepdf 缺了 `_user_unit` 还会算错。现在 child 启动时真装载
    两者，失败就报一行 startup_error 再退出，host 收掉并 reap 它、翻成 `CandidatePackagesMissing`（契约层据此报
    backend_unavailable）。用真 child_main，只把那个模块在 child 里弄成 import 失败。"""
    from tavotto.rendercore.hbshaper import CandidatePackagesMissing

    boot = (
        "import sys; sys.modules[%r] = None\n"
        "from tavotto.rendercore.renderchild import child_main\n"
        "sys.exit(child_main(sys.argv[1:]))\n"
    ) % broken
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(ROOT / "src"), os.environ.get("PYTHONPATH")])
        ),
    }
    host = rh.RenderHost(
        [sys.executable, "-c", boot], env=env, default_timeout=60, scratch_dir=tmp_path
    )
    try:
        with pytest.raises(CandidatePackagesMissing) as exc:
            host.ping()
        assert broken in str(exc.value), exc.value
        assert host.last_exit is not None, "child 报完 startup_error 之后必须被 reap"
    finally:
        host.close()
