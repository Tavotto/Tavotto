"""试跑的空 `MPLCONFIGDIR` 先填入已有字体缓存（#2815）。

判据的主语：试跑子进程里 matplotlib **有没有重建字体表**（它自己的 `generated new fontManager` 日志），
不是耗时；以及复制只取 `fontlist-v*.json`、环境自己的缓存优先、取不到时静默退回冷建。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tavotto.engine import runtime
from tavotto.engine.fixtools import trial


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_seed_copies_only_font_lists_and_the_envs_own_cache_wins(tmp_path, monkeypatch):
    own, user, dest = tmp_path / "own", tmp_path / "user", tmp_path / "dest"
    dest.mkdir()
    _write(own / "fontlist-v390.json", "own")
    _write(user / "fontlist-v390.json", "user")
    _write(user / "fontlist-v3.11.0.json", "user-311")
    _write(user / "matplotlibrc", "lines.linewidth: 9")
    (user / "fontlist-vdir.json").mkdir()
    monkeypatch.setattr(runtime, "_user_matplotlib_dirs", lambda: [str(user)])

    trial._seed_font_cache(dest, str(own))

    assert sorted(p.name for p in dest.iterdir()) == ["fontlist-v3.11.0.json", "fontlist-v390.json"]
    assert (dest / "fontlist-v390.json").read_text() == "own"


def test_seed_skips_oversized_files_and_missing_sources(tmp_path, monkeypatch):
    user, dest = tmp_path / "user", tmp_path / "dest"
    dest.mkdir()
    _write(user / "fontlist-v390.json", "x" * 64)
    monkeypatch.setattr(trial, "_FONT_CACHE_MAX_BYTES", 10)
    monkeypatch.setattr(
        runtime, "_user_matplotlib_dirs", lambda: [str(tmp_path / "nope"), str(user)]
    )

    trial._seed_font_cache(dest, None)

    assert list(dest.iterdir()) == []


REBUILT = """\
import logging, sys
logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
import matplotlib.font_manager
"""


def _rebuilt(res: dict) -> bool:
    assert res.get("status") == "ok", res
    return "generated new fontManager" in (res.get("stdout") or "")


def test_trial_reuses_an_existing_font_cache_instead_of_rescanning(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    cache = tmp_path / "warm"
    cache.mkdir()
    monkeypatch.setattr(trial, "_font_cache_sources", lambda _env: [str(cache)])

    # 冷：源目录是空的，试跑里 matplotlib 自己重建字体表
    with trial.scratch_dir("fontcache-cold") as d:
        cold = trial.run_python(sys.executable, code=REBUILT, timeout=300, trial_dir=d)
        assert _rebuilt(cold)
        for f in (d / "mpl").glob("fontlist-v*.json"):
            (cache / f.name).write_bytes(f.read_bytes())
    assert list(cache.glob("fontlist-v*.json")), "冷建之后应有字体缓存可供复用"

    # 热：同一份缓存被复制进新的试跑目录，不再重建
    with trial.scratch_dir("fontcache-warm") as d:
        warm = trial.run_python(sys.executable, code=REBUILT, timeout=300, trial_dir=d)
        assert not _rebuilt(warm), warm.get("stdout")
