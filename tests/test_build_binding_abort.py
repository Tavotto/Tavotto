"""r4221675663：转录没绑上（StaleTranscriptError）时，热 worker 不能带着未绑定的结果继续被复用。"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from tavotto.engine import inputbroker, inputtranscript, pool


@contextlib.contextmanager
def _no_serving(_worker, *_a):
    yield


def _boom(*_a, **_k):
    raise inputtranscript.StaleTranscriptError("blocked")


def _bare(cls):
    w = object.__new__(cls)
    w.built = False
    w.build_failed = False
    w.last_build_descriptors = []
    w.last_patch_hash_by_stem = {}
    # WorkerdWorker.ensure_built 会起「worker.log 在长」的进度小线程，它读 log_path；裸对象没走 __init__，
    # 缺了它线程在后台抛 AttributeError（CI 里变成 PytestUnhandledThreadExceptionWarning，还被记到别的用例头上）
    w.log_path = Path(os.devnull)
    w.progress = pool.ProgressListeners()
    return w


@pytest.mark.parametrize("cls", [pool.EngineWorker, pool.WorkerdWorker])
def test_a_binding_abort_leaves_the_worker_unbuilt(cls, monkeypatch):
    monkeypatch.setattr(inputbroker, "serving", _no_serving)
    monkeypatch.setattr(inputbroker, "finished", _boom)
    w = _bare(cls)
    resp = {"descriptors": [{"id": 1}]}
    monkeypatch.setattr(w, "request", lambda *a, **k: resp, raising=False)
    monkeypatch.setattr(w, "_call", lambda *a, **k: resp, raising=False)
    with pytest.raises(inputtranscript.StaleTranscriptError):
        w.ensure_built()
    assert w.built is False and w.build_failed is True


@pytest.mark.parametrize("cls", [pool.EngineWorker, pool.WorkerdWorker])
def test_a_build_that_cannot_capture_its_basis_fails_and_the_worker_is_not_reused(cls, monkeypatch):
    # r4224357981：基线取不到 → build 失败（不跑脚本），worker 不算已 build
    def boom(*_a, **_k):
        raise OSError("transient")

    monkeypatch.setattr(inputtranscript, "basis", boom)
    w = _bare(cls)
    w.figures_dir = "/nonexistent-project"
    w.script_name = "s.py"
    w.out_dir = None
    ran = []
    monkeypatch.setattr(w, "request", lambda *a, **k: ran.append(1), raising=False)
    monkeypatch.setattr(w, "_call", lambda *a, **k: ran.append(1), raising=False)
    with pytest.raises(pool.WorkerError) as ei:
        w.ensure_built()
    assert ei.value.code == "script_input_transcript_failed"
    assert not ran and w.built is False and w.build_failed is True
