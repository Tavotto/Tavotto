"""位图图类识别（ADR 0227 第 2 期）：只产出事实，结论只是「看起来」。

夹具全部在测试里用 Pillow 现场生成（固定随机种子），不提交二进制。断言只比 status；
每个样本离阈值足够远——再把每个阈值上下各挪 20%，结论不变。
"""

from __future__ import annotations

import random

import pytest

pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from tavotto.engine import rasterkind as rk  # noqa: E402


def _line_chart() -> Image.Image:
    im = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(im)
    d.line([(80, 50), (80, 520), (750, 520)], fill="black", width=2)
    pts = [(80 + i * 60, 500 - (i * 37 % 11) * 30 - i * 10) for i in range(11)]
    d.line(pts, fill="black", width=2)
    for x, y in pts:
        d.ellipse([x - 4, y - 4, x + 4, y + 4], outline="black")
    for k in range(6):  # 文字块
        d.rectangle([100 + k * 100, 540, 160 + k * 100, 552], fill="black")
    return im


def _bar_chart() -> Image.Image:
    im = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(im)
    cols = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40)]
    for i in range(8):
        top = 500 - (i * 53 % 300) - 60
        d.rectangle([80 + i * 80, top, 130 + i * 80, 500], fill=cols[i % 4], outline=(0, 0, 0))
    d.line([(60, 500), (750, 500)], fill="black", width=2)
    d.line([(60, 50), (60, 500)], fill="black", width=2)
    return im


def _photo(w=600, h=450, seed=1) -> Image.Image:
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(w):
            n = rnd.randint(-2, 2)
            px[x, y] = (
                max(0, min(255, 60 + x * 150 // w + y * 30 // h + n)),
                max(0, min(255, 40 + y * 170 // h + n)),
                max(0, min(255, 120 + (x + y) * 60 // (w + h) + n)),
            )
    return im


def _combination() -> Image.Image:
    im = Image.new("RGB", (900, 700), "white")
    d = ImageDraw.Draw(im)
    im.paste(_photo(360, 300, 2), (500, 30))
    d.line([(60, 40), (60, 600), (850, 600)], fill="black", width=2)
    d.line([(60, 500), (200, 300), (350, 420), (450, 200)], fill="black", width=2)
    for i in range(8):
        d.rectangle([80 + i * 90, 640, 150 + i * 90, 652], fill="black")
    return im


def _save(tmp_path, name, im, **kw):
    p = tmp_path / name
    im.save(p, **kw)
    return p


@pytest.fixture
def samples(tmp_path):
    return {
        "line_png": (_save(tmp_path, "line.png", _line_chart()), "line_art"),
        "line_jpg": (_save(tmp_path, "line.jpg", _line_chart(), quality=75), "line_art"),
        "bar_png": (_save(tmp_path, "bar.png", _bar_chart()), "line_art"),
        "bar_jpg": (_save(tmp_path, "bar.jpg", _bar_chart(), quality=75), "line_art"),
        "photo": (_save(tmp_path, "photo.png", _photo()), "photo"),
        "photo_jpg": (_save(tmp_path, "photo.jpg", _photo(), quality=90), "photo"),
        "combo": (_save(tmp_path, "combo.png", _combination()), "combination"),
        "white": (_save(tmp_path, "white.png", Image.new("RGB", (300, 300), "white")), "unknown"),
        "one": (_save(tmp_path, "one.png", Image.new("RGB", (1, 1), "red")), "unknown"),
    }


def test_classify_conclusions(samples):
    for name, (path, want) in samples.items():
        got = rk.classify(path)
        assert got == {"status": want, "basis": "auto", "version": 1}, name


def test_transparent_png_is_composited_on_white(tmp_path):
    im = Image.new("RGBA", (800, 600), (0, 0, 0, 0))
    ImageDraw.Draw(im).line([(50, 50), (700, 500)], fill=(0, 0, 0, 255), width=3)
    assert rk.classify(_save(tmp_path, "t.png", im))["status"] == "line_art"


def test_thresholds_have_margin(samples):
    """每个阈值上下各挪 20%，样本结论不变。"""
    feats = {n: rk._extract(str(p)) for n, (p, _) in samples.items()}
    for key in rk.THRESHOLDS:
        for factor in (0.8, 1.2):
            t = dict(rk.THRESHOLDS)
            t[key] = t[key] * factor
            for name, (_, want) in samples.items():
                assert rk._decide(feats[name], t) == want, (key, factor, name)


def test_unreadable_inputs_are_unknown_and_never_raise(tmp_path):
    bad = tmp_path / "broken.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n not really")
    trunc = tmp_path / "trunc.png"
    trunc.write_bytes(b"")
    for p in (bad, trunc, tmp_path / "missing.png", tmp_path):
        assert rk.classify(p)["status"] == "unknown"


def test_oversized_header_is_not_decoded(tmp_path, monkeypatch):
    p = _save(tmp_path, "a.png", Image.new("RGB", (40, 40), "white"))
    from tavotto.rendercore import rasterstats

    monkeypatch.setattr(rasterstats, "MAX_PIXELS", 100)  # 40×40 = 1600 > 100：头里就拒
    decoded = []
    real = Image.Image.load
    monkeypatch.setattr(Image.Image, "load", lambda self: decoded.append(1) or real(self))
    assert rk.classify(p)["status"] == "unknown"
    assert decoded == []


def test_cache_hits_then_invalidates_on_change(tmp_path, monkeypatch):
    rk.clear_for_tests()
    p = _save(tmp_path, "c.png", _line_chart())
    calls = []
    real = rk._extract
    monkeypatch.setattr(rk, "_extract", lambda path: calls.append(path) or real(path))
    assert rk.classify(p)["status"] == "line_art"
    assert rk.classify(p)["status"] == "line_art"
    assert len(calls) == 1  # 第二次不解码
    import os

    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    rk.classify(p)
    assert len(calls) == 2  # mtime 变了：重新算


def test_engine_module_stays_stdlib_only():
    """Pillow 只在 rendercore 的 native 适配层里（进程边界文档）：engine/rasterkind.py 不 import PIL。"""
    import ast
    from pathlib import Path

    tree = ast.parse(Path(rk.__file__).read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    assert "PIL" not in mods
    assert mods <= {"os", "queue", "threading", "collections", "pathlib", "__future__"}, mods


def test_missing_stats_are_unknown(tmp_path, monkeypatch):
    """后端给不出统计（装不上 / 抛错）：unknown，不抛。"""
    from tavotto import pdfbackend

    rk.clear_for_tests()
    p = _save(tmp_path, "e.png", _line_chart())

    def boom(path):
        raise RuntimeError("backend down")

    monkeypatch.setattr(pdfbackend, "raster_kind_stats", boom)
    assert rk.classify(p)["status"] == "unknown"
    rk.clear_for_tests()


def test_returned_dict_is_a_fresh_copy(tmp_path):
    p = _save(tmp_path, "d.png", _line_chart())
    a = rk.classify(p)
    a["status"] = "photo"
    assert rk.classify(p)["status"] == "line_art"


def _project(tmp_path):
    from tavotto import app as m

    figs = tmp_path / "proj"
    figs.mkdir()
    m.reset_projects()
    m.open_project(str(figs))
    return m, figs


def test_scan_panels_attaches_raster_kind_only_to_bitmaps(tmp_path):
    m, figs = _project(tmp_path)
    try:
        _save(figs, "chart.png", _line_chart())
        (figs / "vec.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="30" '
            'viewBox="0 0 40 30"><rect width="40" height="30" fill="#c00"/></svg>',
            encoding="utf-8",
        )
        pymupdf = pytest.importorskip("pymupdf")
        doc = pymupdf.open()
        doc.new_page(width=100, height=50)
        doc.save(figs / "doc.pdf")
        doc.close()
        m.app.config["TESTING"] = True
        rk.clear_for_tests()

        def scan():
            got = m.app.test_client().get("/api/panels").get_json()["panels"]
            return {p["id"]: p for p in got}

        first = scan()
        assert "raster_kind" not in first["chart.png"]  # 还没算：缺席，不是 unknown
        assert rk.wait_idle()
        panels = scan()
        assert panels["chart.png"]["raster_kind"] == {
            "status": "line_art",
            "basis": "auto",
            "version": 1,
        }
        assert "raster_kind" not in panels["doc.pdf"]
        if "vec.svg" in panels:
            assert "raster_kind" not in panels["vec.svg"]
    finally:
        m.reset_projects()


def test_lookup_is_absent_until_background_done_then_present(tmp_path):
    rk.clear_for_tests()
    p = _save(tmp_path, "l.png", _line_chart())
    assert rk.lookup(p) is None
    assert rk.wait_idle()
    assert rk.lookup(p)["status"] == "line_art"
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"nope")
    assert rk.lookup(bad) is None
    assert rk.wait_idle()
    assert rk.lookup(bad)["status"] == "unknown"  # 算过了、判不出 ≠ 缺席


def test_same_file_is_queued_and_computed_once(tmp_path, monkeypatch):
    import threading

    rk.clear_for_tests()
    p = _save(tmp_path, "q.png", _line_chart())
    gate = threading.Event()
    calls = []

    def slow(path):
        calls.append(path)
        gate.wait(5)
        return {"other": 0, "ink": 50, "flat": 900, "smooth": 0}

    monkeypatch.setattr(rk, "_extract", slow)
    assert rk.lookup(p) is None
    assert rk.lookup(p) is None  # 已在队里 / 在算：不再排
    gate.set()
    assert rk.wait_idle()
    assert len(calls) == 1
    assert rk.lookup(p)["status"] == "line_art"


def test_changed_file_is_recomputed(tmp_path, monkeypatch):
    import os

    rk.clear_for_tests()
    p = _save(tmp_path, "m.png", _line_chart())
    calls = []
    real = rk._extract
    monkeypatch.setattr(rk, "_extract", lambda path: calls.append(path) or real(path))
    rk.lookup(p)
    assert rk.wait_idle()
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert rk.lookup(p) is None  # 键变了：又是「还没算」
    assert rk.wait_idle()
    assert len(calls) == 2


def test_full_queue_never_blocks_and_drops(tmp_path, monkeypatch):
    import queue
    import time

    rk.clear_for_tests()
    monkeypatch.setattr(rk, "_QUEUE", queue.Queue(maxsize=1))
    monkeypatch.setattr(rk, "_ensure_worker", lambda: None)  # 没有消费者：队列只会满
    files = [_save(tmp_path, f"f{i}.png", Image.new("RGB", (4, 4), "white")) for i in range(3)]
    t0 = time.perf_counter()
    assert [rk.lookup(f) for f in files] == [None, None, None]
    assert time.perf_counter() - t0 < 1
    assert len(rk._PENDING) == 1  # 满了的丢弃，没留下「永远在排队」的假状态
    rk._PENDING.clear()


def test_scan_does_not_wait_for_a_slow_statistic(tmp_path, monkeypatch):
    import threading
    import time

    m, figs = _project(tmp_path)
    gate = threading.Event()
    try:
        for i in range(5):
            _save(figs, f"s{i}.png", Image.new("RGB", (60, 60), (i, 0, 0)))
        rk.clear_for_tests()
        monkeypatch.setattr(rk, "_extract", lambda path: gate.wait(10) and None)
        m.app.config["TESTING"] = True
        t0 = time.perf_counter()
        got = m.app.test_client().get("/api/panels").get_json()["panels"]
        assert time.perf_counter() - t0 < 5  # 统计卡 10 秒也不拖扫描
        assert len(got) == 5 and all("raster_kind" not in p for p in got)
    finally:
        gate.set()
        rk.wait_idle()
        m.reset_projects()
