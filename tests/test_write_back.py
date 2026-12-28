"""「写回原始文件」的事务纪律：prepare → verify → commit，任一环不过零改动。

写回是全工具唯一会**覆盖用户原始文件**的一步。这里看护整条事务：

  * **prepare**：素材在用户按下确认之后被外部改过（`expected_mtime` 对不上）
    → 409 `source_changed`；生成脚本在会话 spawn 之后被改过（sha1 对不上）
    → 409 `script_changed`。后者的窗口来自 mtime watcher 的 2 秒轮询——
    那一小段里热会话跑的还是旧代码，写进去的图与下次渲染出来的对不上。
  * **verify**：staging 一律由**全新的一次性 worker** 全量重放产出，再与热态
    manifest 逐元素比几何。热会话是增量的，它「现在的样子」未必等于「重开项目
    按这组 patches 重放一次的样子」（FigS3 事故就是这个差）——对不上就 409
    `replay_divergence`，并把分歧清单交出来。几何过了还要过**像素门**
    （issue #81）：颜色 / 线型 / 字体 / 透明度这类几何不变的纯属性分歧只有
    像素量得到，两侧各出一张 `render_png` 探针图逐像素比。
    worker 报了任何 warning（元素不存在 / 属性不支持 / 应用失败）同样**阻断**
    ——半对的图比报错糟糕得多：画布上有这条修改、写进 PDF 的没有，而原文件
    已经被换掉了，事后根本对不出来。
    staging 阶段任何一步抛异常，已经生成的 `.<名字>.updating` 临时文件必须
    清干净，一次性 worker 也必须被回收。
  * **commit**：第 2 个目标撞上独占锁时，已经替换掉的要从本次备份**回滚**。
    一张图的 PDF 是新的、PNG 还是旧的，比整件事失败糟糕得多。

用 Flask test client + 假 worker（同 test_windows_regressions.py 的做法）：
这一段逻辑与真实渲染无关，不该为了测它去 spawn 一个科学栈解释器。真实链路
（真 matplotlib + 真重放）由 test_worker_roundtrip.py 的写回一节看护。
"""

import errno
import hashlib
import json
import logging
import os
import stat
import sys
from pathlib import Path

import pymupdf
import pytest

from support.previewkit import publish_fixture
from tavotto import app as m
from tavotto.engine import patchspec, pool as engine_pool, project_watch as engine_watch


@pytest.fixture
def client(tmp_path, monkeypatch):
    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    yield m.app.test_client()
    m.reset_projects()
    engine_watch.stop()


def _figs(tmp_path, with_png: bool = True) -> Path:
    figs = tmp_path / "figs"
    figs.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "Fig1.pdf")
    doc.close()
    if with_png:
        (figs / "Fig1.png").write_bytes(b"\x89PNG\r\n\x1a\nORIGINAL")
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "fig1.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["Fig1"]},
                },
            }
        ),
        encoding="utf-8",
    )
    (figs / "fig1.py").write_text("def main():\n    pass\n", encoding="utf-8")
    m.open_project(str(figs))
    return figs


def _manifest(*, bbox=(0.10, 0.10, 0.20, 0.20), size_mm=(35.28, 17.64)) -> dict:
    """写回事务只比几何，所以假 manifest 只带 gid / bbox / anchor / size_mm。

    size_mm 默认与 `_figs()` 造的 100×50pt 页面同尺寸，落盘后的尺寸自检才算
    真的走过一遍（100pt = 35.28mm）。
    """
    return {
        "stem": "Fig1",
        "size_mm": list(size_mm),
        "elements": [
            {"gid": "axes_0", "bbox": list(bbox)},
            {"gid": "axes_0.title", "bbox": [0.30, 0.05, 0.40, 0.05], "anchor": [0.50, 0.07]},
        ],
    }


class _FakeWorker:
    """按真实协议回应的假 worker（热会话与一次性重放共用一套接口）。

    `override` 把 manifest 落到 out_dir（真 worker 也是这么做的，写回事务正是
    从那儿读），`export` 回 {"ok", "path", "warnings"}。
    """

    def __init__(
        self,
        figs: Path,
        out_dir: Path,
        *,
        warnings=(),
        future_props=(),
        fail_on=None,
        manifest=None,
        applied=(),
        pixels=(30, 30, 30),
    ):
        self.script_name = "fig1.py"
        self.figures_dir = str(figs)
        self.entry = "main"
        self.base = out_dir
        self.out_dir = out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        self.script_sha1 = engine_pool.script_sha1(str(figs), "fig1.py")
        self.warnings = list(warnings)
        self.future_props = list(future_props)  # 更新的 Tavotto 写下、这一版认不出的修改
        self.fail_on = fail_on  # 这个后缀的导出直接抛 WorkerError
        self.manifest = manifest if manifest is not None else _manifest()
        # render_png 出的探针图是这个颜色的纯色块：热与重放给不同颜色 = 像素分歧
        self.pixels = tuple(int(v) for v in pixels)
        self.calls: list[str] = []
        self.built = True
        self.shutdowns = 0
        # 热会话「最后应用的是哪一组 patches」：与写回请求一致时两份 manifest 才可比
        self.last_patch_hash = patchspec.patch_hash(list(applied))
        self._write_manifest()

    def _write_manifest(self) -> None:
        publish_fixture(self.out_dir, self.manifest["stem"], self.manifest)

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        self.calls.append("override")
        self.last_patch_hash = patchspec.patch_hash(patches)
        self._write_manifest()
        return {"ok": True, "manifest": self.manifest, "warnings": list(self.warnings)}

    def export(self, stem, patches, path, fmt="pdf", dpi=600):
        self.calls.append(fmt)
        Path(path).write_bytes(f"NEW-{fmt}".encode())  # 半成品先落到 .updating
        if self.fail_on == fmt:
            raise engine_pool.WorkerError("导出炸了", "traceback…")
        return {
            "ok": True,
            "path": path,
            "warnings": list(self.warnings),
            "future_props": list(self.future_props),
        }

    def render_png(self, stem, width_px):
        """像素门的探针：出一张 16×16 的纯色 PNG（真 worker 画的是 live figure）。"""
        self.calls.append("render_png")
        path = self.out_dir / f"{stem}_w{int(width_px)}.png"
        pix = pymupdf.Pixmap(pymupdf.csRGB, 16, 16, bytes(self.pixels) * 256, False)
        pix.save(str(path))
        return path

    def shutdown(self):
        self.shutdowns += 1


def _use(monkeypatch, hot, fresh=None) -> list:
    """接上假 worker；返回被 `discard()` 回收的一次性 worker 清单。"""
    monkeypatch.setattr(m.engine_pool, "get", lambda *a, **k: hot)
    monkeypatch.setattr(
        m.engine_pool, "one_shot", lambda *a, **k: fresh if fresh is not None else hot
    )
    discarded: list = []
    monkeypatch.setattr(
        m.engine_pool, "discard", lambda w: (discarded.append(w), w.shutdown()) and None
    )
    return discarded


def _pair(figs: Path, tmp_path: Path, **kw) -> tuple[_FakeWorker, _FakeWorker]:
    """(热会话, 一次性重放) 两个假 worker，各自独立的 out_dir。

    `hot_*` 开头的关键字给热会话，其余给重放那个——写回事务里 staging 全部
    出自后者，所以「导出报 warning」「导出炸了」这类都设在重放侧。
    """
    hot_kw = {k[4:]: v for k, v in kw.items() if k.startswith("hot_")}
    fresh_kw = {k: v for k, v in kw.items() if not k.startswith("hot_")}
    hot = _FakeWorker(figs, tmp_path / "_hot", **hot_kw)
    fresh = _FakeWorker(figs, tmp_path / "_fresh", **fresh_kw)
    return hot, fresh


def _leftovers(figs: Path) -> list[str]:
    return [p.name for p in figs.iterdir() if p.name.endswith(".updating")]


def _mtime(p: Path) -> int:
    return int(p.stat().st_mtime)


# --------------------------- verify：worker warnings -------------------------
def test_write_back_blocked_by_worker_warnings(client, tmp_path, monkeypatch):
    """orphan gid 这类 warning 必须阻断写回，且原文件一个字节都不动。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path, warnings=["元素不存在（脚本可能已改动）: axes_0.texts_3"])
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post(
        "/api/engine/update_source",
        json={
            "id": "Fig1.pdf",
            "patches": [{"gid": "axes_0.texts_3", "prop": "text", "value": "x"}],
        },
    )
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "write_back_warnings"
    assert body["warnings"] == ["元素不存在（脚本可能已改动）: axes_0.texts_3"]
    assert "axes_0.texts_3" in body["error"]  # 摘要进 error，界面直接可读

    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert discarded == [fresh], "被阻断的写回也必须回收一次性 worker"
    # 阻断的写回不进版本历史（基线仍是空的）
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_write_back_refuses_edits_from_a_newer_version_with_its_own_code(
    client, tmp_path, monkeypatch
):
    """更新的 Tavotto 写下、这一版认不出的修改（引擎不应用、不算 warning）：写回不静默把它们丢在原文件外，
    回 409 `write_back_future_props`（说清楚请更新），原文件零改动、不进版本历史、一次性 worker 照样回收。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path, future_props=["axes_0.lines_0.bend_magic"])
    discarded = _use(monkeypatch, hot, fresh)
    resp = client.post(
        "/api/engine/update_source",
        json={
            "id": "Fig1.pdf",
            "patches": [{"gid": "axes_0.lines_0", "prop": "bend_magic", "value": [1, 2]}],
        },
    )
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "write_back_future_props"
    assert body["props"] == ["axes_0.lines_0.bend_magic"]  # PDF / PNG 两次导出报同一批，不重复
    assert "更新版本" in body["error"]
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_ordinary_warnings_still_win_over_future_props(client, tmp_path, monkeypatch):
    """同时有真 warning（认得的键落不下去）时照旧按 `write_back_warnings` 报——那是数据级问题。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(
        figs,
        tmp_path,
        warnings=["属性不支持: axes_0.texts_0.markersize"],
        future_props=["axes_0.lines_0.bend_magic"],
    )
    _use(monkeypatch, hot, fresh)
    body = client.post(
        "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
    ).get_json()
    assert body["code"] == "write_back_warnings"


def test_write_back_dedupes_warnings_across_targets(client, tmp_path, monkeypatch):
    """PDF / PNG 两次导出报的是同一批 warning，不要在界面上重复两遍。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path, warnings=["属性不支持: figure.wat"])
    _use(monkeypatch, hot, fresh)
    body = client.post(
        "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
    ).get_json()
    assert body["warnings"] == ["属性不支持: figure.wat"]


@pytest.mark.parametrize(
    ("url", "extra"),
    [("/api/engine/update_source", {"patches": []}), ("/api/engine/history/restore", {"n": -1})],
)
def test_write_back_cleans_updating_when_second_export_fails(
    client, tmp_path, monkeypatch, url, extra
):
    """PDF 导出成功、PNG 导出抛 WorkerError：图库里不许留 `.Fig1.pdf.updating`。

    状态码是 **409**（QA 2026-09-24 SCI-04-B1）：WorkerError 只可能出在 verify 段
    （commit 段不调 worker），此时原件零改动——正是根 AGENTS.md「任一环不过一律
    409」那一类。worker 自己的 code / traceback 原样保留（前端按 code 出文案，
    `missing_dependency` 之类的恢复引导不能因为换了状态码就丢），另带
    `stage: "verify"` 与其它 409 区分开。
    """
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path, fail_on="png")
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post(url, json={"id": "Fig1.pdf", **extra})
    assert fresh.calls[-1] == "png", "前提：失败确实发生在 PNG 导出那一步"
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["stage"] == "verify"
    assert body["error"] == "导出炸了" and body["traceback"] == "traceback…"
    assert _leftovers(figs) == []
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf  # 原文件完好
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_write_back_over_pixel_budget_is_a_409_with_params_and_zero_file_changes(
    client, tmp_path, monkeypatch
):
    """PNG 目标按 600 dpi 超过 worker 直出的像素预算（`export_raster_too_large`）：

    与别的 verify 段 worker 失败同一纪律——409 + `stage: "verify"`、原件字节不变、不留 `.updating`；
    错误体带 code 与 `params`（宽 / 高 / 上限），界面据此说得出「图太大」而不是「worker 挂了」。
    WorkerError 的形状与 `pool` 从 worker 错误信封转出来的一致（真 worker 的转换见
    `tests/test_worker_export_pixel_budget.py`）。
    """
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    real_export = fresh.export

    def export(stem, patches, path, fmt="pdf", dpi=600):
        if fmt != "png":
            return real_export(stem, patches, path, fmt, dpi)
        err = engine_pool.WorkerError("位图导出太大", "", code="export_raster_too_large")
        err.extra = {"width": 20000, "height": 15000, "max_pixels": 100_000_000}
        raise err

    fresh.export = export
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["code"] == "export_raster_too_large" and body["stage"] == "verify"
    assert body["params"] == {"width": 20000, "height": 15000, "max_pixels": 100_000_000}
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


# ------------------------------ verify：干净重放 ------------------------------
def test_staging_comes_from_a_fresh_worker_not_the_hot_session(client, tmp_path, monkeypatch):
    """写进用户原件的必须是**可复现的那一版**：热会话一次导出都不该被调用。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    # 热会话只被像素门拿去出过一张探针图（render_png 不改状态），staging
    # （override / 导出）一次都不该落在它头上
    assert hot.calls == ["render_png"], "热会话被拿去出 staging 了"
    assert fresh.calls == ["override", "render_png", "pdf", "png"], "重放只该 build/探针/导出各一次"
    assert discarded == [fresh] and fresh.shutdowns == 1


def test_write_back_blocked_by_replay_divergence(client, tmp_path, monkeypatch):
    """热态 manifest 与干净重放对不上 = FigS3 级问题，阻断并交出分歧清单。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    patches = [{"gid": "axes_0.title", "prop": "pos_frac", "value": [0.5, 0.9]}]
    # 热会话最后应用的正是这组 patches（两份 manifest 因此可比），但重放出来的
    # 标题位置差了一大截——正是「热态所见 ≠ 重开后重放」的形状
    hot = _FakeWorker(figs, tmp_path / "_hot", applied=patches)
    fresh = _FakeWorker(
        figs, tmp_path / "_fresh", manifest=_manifest(bbox=(0.10, 0.42, 0.20, 0.20))
    )
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": patches})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "replay_divergence"
    assert [(d["gid"], d["field"]) for d in body["diffs"]] == [("axes_0", "bbox")]
    assert body["diffs"][0]["hot"] == [0.10, 0.10, 0.20, 0.20]
    assert body["diffs"][0]["fresh"] == [0.10, 0.42, 0.20, 0.20]
    assert "报告给开发者" in body["error"]

    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_replay_comparison_tolerates_float_noise_and_stringified_numbers(
    client, tmp_path, monkeypatch
):
    """manifest 经 JSON 落盘，numpy 标量可能被 default= 写成字符串。

    不统一 float() 化的话「"0.1"」与 0.1 会被判成分歧——一条真防线会变成
    天天误报的噪音，用户学到的是「这个提示可以无视」。
    """
    figs = _figs(tmp_path)
    hot = _FakeWorker(figs, tmp_path / "_hot")
    noisy = _manifest(bbox=("0.1", 0.1 + 1e-9, 0.2, 0.2))
    fresh = _FakeWorker(figs, tmp_path / "_fresh", manifest=noisy)
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["verification"] == {"replay": "ok", "elements": 2, "pixels": "ok"}


# ------------------------------ verify：像素门 --------------------------------
def test_write_back_blocked_by_pixel_divergence(client, tmp_path, monkeypatch):
    """几何完全一致、只有像素不同（颜色级差异）→ 阻断，原件零改动（issue #81）。

    两个假 worker 的 manifest 逐字节相同（几何那把尺子量出 0 处分歧），探针图
    却是两种颜色——PR #49 那类「facecolor 恢复顺序错了」的形状。旧比较器对它
    报 0 处分歧直接放行，像素门必须接住。
    """
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot = _FakeWorker(figs, tmp_path / "_hot", pixels=(200, 30, 30))
    fresh = _FakeWorker(figs, tmp_path / "_fresh")  # 默认 (30, 30, 30)
    discarded = _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "replay_divergence"
    assert [(d["gid"], d["field"]) for d in body["diffs"]] == [("", "pixels")]
    d = body["diffs"][0]
    # 结构化 params：指标 + 越界项 + 阈值，中英文界面都能按它成文
    assert d["metrics"]["changed_pixel_ratio"] == 1.0
    assert d["metrics"]["max_abs_diff"] > m.REPLAY_PIXEL_TOL["max_abs_diff"]
    assert "changed_pixel_ratio" in d["exceeded"]
    assert d["tolerance"] == m.REPLAY_PIXEL_TOL
    assert "报告给开发者" in body["error"]

    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_pixel_gate_tolerates_sub_noise_jitter(client, tmp_path, monkeypatch):
    """底噪之内的逐像素抖动（±2，抗锯齿 / PNG 量化级）不算分歧。

    真通过态是逐字节相同；这条余量只为万一的解码抖动兜底，不给真实属性差异
    留活口——把它设没了的话，一条真防线会变成天天误报的噪音。
    """
    figs = _figs(tmp_path)
    hot = _FakeWorker(figs, tmp_path / "_hot", pixels=(32, 32, 32))
    fresh = _FakeWorker(figs, tmp_path / "_fresh", pixels=(30, 30, 30))
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["verification"]["pixels"] == "ok"


def test_pixel_gate_degrades_when_the_hot_session_is_rebuilt_mid_probe(
    client, tmp_path, monkeypatch
):
    """workerd 在探针中途透明重开热会话（`unknown_session` → `_open()` → 重试）：
    重开后的会话画的是**脚本原样**、不再是「用户所见」，拿它比出来的分歧全是
    假的。必须如实降级（`pixels: "hot_rebuilt"`），不许误报 409——误报一次，
    用户学到的就是「这个提示可以无视」。
    """
    figs = _figs(tmp_path)
    hot = _FakeWorker(figs, tmp_path / "_hot", pixels=(200, 30, 30))
    fresh = _FakeWorker(figs, tmp_path / "_fresh")

    orig = hot.render_png

    def rebuilt_mid_probe(stem, width_px):
        path = orig(stem, width_px)
        hot.built = False  # 透明重开的可观测痕迹（_open 置 False 且不清账本）
        return path

    hot.render_png = rebuilt_mid_probe
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    v = resp.get_json()["verification"]
    assert v["replay"] == "ok"  # 几何那道比过了（manifest 在磁盘上）
    assert v["pixels"] == "hot_rebuilt"  # 像素这道没比成，如实报告
    assert "render_png" not in fresh.calls, "基准已作废就不该再让重放出探针图"


def test_pixel_gate_runs_only_with_a_matching_hot_state(client, tmp_path, monkeypatch):
    """热态不是这组 patches 时像素门与 manifest 比对一样**不许装比过**。"""
    figs = _figs(tmp_path)
    hot = _FakeWorker(
        figs,
        tmp_path / "_hot",
        pixels=(200, 30, 30),
        applied=[{"gid": "axes_0.title", "prop": "text", "value": "热态"}],
    )
    fresh = _FakeWorker(figs, tmp_path / "_fresh")
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    v = resp.get_json()["verification"]
    assert v["replay"] == "fresh_only"
    assert "pixels" not in v, "没比就不许说比过"
    assert "render_png" not in hot.calls and "render_png" not in fresh.calls


def test_a_hot_session_holding_other_patches_is_not_compared(client, tmp_path, monkeypatch):
    """热态压根不是这组 patches 时不许拿去比——比出来的差异全是假的。

    跨面板同步、历史恢复都走这条：写回的是会话里没应用过的 patches。假报一次
    `replay_divergence`，用户学到的就是「这个提示可以无视」。
    """
    figs = _figs(tmp_path)
    hot = _FakeWorker(
        figs, tmp_path / "_hot", applied=[{"gid": "axes_0.title", "prop": "text", "value": "热态"}]
    )
    fresh = _FakeWorker(figs, tmp_path / "_fresh", manifest=_manifest(bbox=(0.9, 0.9, 0.05, 0.05)))
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    v = resp.get_json()["verification"]
    assert v["replay"] == "fresh_only" and v["elements"] == 0
    assert v["reason"] == "hot_state_differs"


# --------------------------- prepare：素材 / 脚本变更 -------------------------
def test_write_back_rejects_a_stale_expected_mtime(client, tmp_path, monkeypatch):
    """素材在用户按下确认之后被外部改过：按旧状态覆盖 = 悄悄吃掉别人的改动。"""
    figs = _figs(tmp_path)
    before = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)

    stale = _mtime(figs / "Fig1.pdf") - 100
    resp = client.post(
        "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": [], "expected_mtime": stale}
    )
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "source_changed"
    assert body["file"] == "Fig1.pdf"
    assert body["expected"] == stale and body["actual"] == _mtime(figs / "Fig1.pdf")
    assert "刷新素材" in body["error"]
    assert (figs / "Fig1.pdf").read_bytes() == before
    assert _leftovers(figs) == []
    assert fresh.calls == [], "前置校验没过就不该起一次性 worker"


def test_a_matching_expected_mtime_lets_the_write_back_through(client, tmp_path, monkeypatch):
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    resp = client.post(
        "/api/engine/update_source",
        json={"id": "Fig1.pdf", "patches": [], "expected_mtime": _mtime(figs / "Fig1.pdf")},
    )
    assert resp.status_code == 200, resp.get_json()


def _bump(path: Path, data: bytes) -> None:
    """模拟外部程序换了源文件：内容与大小都变，mtime 也往后推。"""
    st = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def _assert_untouched(figs: Path, expect: dict[str, bytes]) -> None:
    for name, data in expect.items():
        assert (figs / name).read_bytes() == data, name
    assert _leftovers(figs) == []


def test_source_swapped_during_replay_is_a_409_before_any_backup(client, tmp_path, monkeypatch):
    """QA-WIN-51：prepare 通过后、备份前（重放阶段）外部换了源图：409，新版不被备份也不被覆盖。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real_export = fresh.export

    def export(stem, patches, path, fmt="pdf", dpi=600):
        r = real_export(stem, patches, path, fmt=fmt, dpi=dpi)
        if fmt == "pdf":
            _bump(figs / "Fig1.pdf", b"EXTERNAL-NEW-PDF")
        return r

    fresh.export = export
    png_before = (figs / "Fig1.png").read_bytes()
    resp = client.post(
        "/api/engine/update_source",
        json={"id": "Fig1.pdf", "patches": [], "expected_mtime": _mtime(figs / "Fig1.pdf")},
    )
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "source_changed"
    _assert_untouched(figs, {"Fig1.pdf": b"EXTERNAL-NEW-PDF", "Fig1.png": png_before})
    assert _backup_files() == [], "没通过复核就不该产生备份"


def test_source_swapped_after_backup_before_replace_rolls_back_to_zero_change(
    client, tmp_path, monkeypatch
):
    """备份落盘之后、第一个替换之前外部换了源图：409，源图字节不变，无 tmp，备份目录不残留。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    import shutil

    real = shutil.copyfile
    state = {"n": 0}

    def copyfile(src, dst, *a, **k):
        r = real(src, dst, *a, **k)
        state["n"] += Path(src).parent == figs and "project_replicas" not in Path(dst).parts
        if state["n"] == 2:  # 两个目标都备份完了
            _bump(figs / "Fig1.pdf", b"EXTERNAL-NEW-PDF")
        return r

    monkeypatch.setattr(m.shutil, "copyfile", copyfile)
    png_before = (figs / "Fig1.png").read_bytes()
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "source_changed"
    _assert_untouched(figs, {"Fig1.pdf": b"EXTERNAL-NEW-PDF", "Fig1.png": png_before})
    assert _backup_files() == []


def test_second_target_swapped_before_its_replace_rolls_the_first_back(
    client, tmp_path, monkeypatch
):
    """PDF 已替换、轮到 PNG 前 PNG 被外部换掉：PDF 从备份回滚，409，PNG 保留外部那一版。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real = Path.replace

    def replace(self, target):
        r = real(self, target)
        if Path(target).name == "Fig1.pdf":
            _bump(figs / "Fig1.png", b"EXTERNAL-NEW-PNG")
        return r

    monkeypatch.setattr(Path, "replace", replace)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "source_changed"
    _assert_untouched(figs, {"Fig1.pdf": before_pdf, "Fig1.png": b"EXTERNAL-NEW-PNG"})


def test_external_edit_of_both_after_first_replace_keeps_external_versions(
    client, tmp_path, monkeypatch
):
    """PDF 替换后、PNG 复核前外部同时改了 PDF 和 PNG：回滚不得拿备份盖掉外部 PDF（Codex #1697 P1）。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real = m._assert_sources_unchanged

    def recheck(base, paths):
        # PDF 已发布完成；轮到复核 PNG 的这一刻，外部把两个都改了
        if [p.name for p in paths] == ["Fig1.png"]:
            _bump(figs / "Fig1.pdf", b"EXTERNAL-NEW-PDF")
            _bump(figs / "Fig1.png", b"EXTERNAL-NEW-PNG")
        return real(base, paths)

    monkeypatch.setattr(m, "_assert_sources_unchanged", recheck)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["code"] == "source_changed"
    assert body["kept_external"] == ["Fig1.pdf"]
    _assert_untouched(figs, {"Fig1.pdf": b"EXTERNAL-NEW-PDF", "Fig1.png": b"EXTERNAL-NEW-PNG"})


def test_external_edit_right_after_replace_is_not_taken_as_ours(client, tmp_path, monkeypatch):
    """PDF 刚 replace 完、记发布身份之前外部就改了它，接着 PNG 复核失败要回滚：发布身份必须是暂存文件
    的那一版，外部 PDF 保留，不拿备份覆盖（Codex #1697 P1：替换之后才取指纹会把外部版本当成自己的）。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real = Path.replace

    def replace(self, target):
        r = real(self, target)
        if Path(target).name == "Fig1.pdf":
            _bump(figs / "Fig1.pdf", b"EXTERNAL-NEW-PDF")
            _bump(figs / "Fig1.png", b"EXTERNAL-NEW-PNG")
        return r

    monkeypatch.setattr(Path, "replace", replace)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["code"] == "source_changed"
    assert body["kept_external"] == ["Fig1.pdf"]
    _assert_untouched(figs, {"Fig1.pdf": b"EXTERNAL-NEW-PDF", "Fig1.png": b"EXTERNAL-NEW-PNG"})


@pytest.mark.parametrize("endpoint", ["update_source", "history/restore"])
@pytest.mark.parametrize("after", ["Fig1.pdf", "Fig1.png"])
@pytest.mark.parametrize("fate", ["edited", "removed"])
def test_the_receipt_only_claims_what_this_write_published(
    client, tmp_path, monkeypatch, endpoint, after, fate
):
    """PDF 刚发布就被外部改掉 / 删掉，PNG 照常：回执与基线只认本次发布的那一版，不认领磁盘上此刻的文件。

    认领了的话，外部那份 PDF 会带着本次的修改记录当作「仍是写回基线」，画面与文件从此静默分叉。
    """
    figs = _figs(tmp_path)
    pdf, png = figs / "Fig1.pdf", figs / "Fig1.png"
    doc = pymupdf.open()
    doc.new_page(width=300, height=300)  # 页面尺寸与重放的不同：量错对象就会报 size_mismatch
    external = doc.tobytes()
    doc.close()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real = Path.replace

    def replace(self, target):
        r = real(self, target)
        if Path(target).name == after:
            if fate == "edited":
                _bump(pdf, external)
            else:
                pdf.unlink()
        return r

    monkeypatch.setattr(Path, "replace", replace)
    body = {"id": "Fig1.pdf"} | ({"patches": []} if endpoint == "update_source" else {"n": -1})
    resp = client.post(f"/api/engine/{endpoint}", json=body)
    assert resp.status_code == 200, resp.get_json()
    ours = {
        "Fig1.pdf": hashlib.sha1(b"NEW-pdf").hexdigest(),
        "Fig1.png": hashlib.sha1(b"NEW-png").hexdigest(),
    }
    assert resp.get_json()["source_sha1"] == ours
    version = m.load_baked()["Fig1"]["versions"][-1]
    assert {n: f["sha1"] for n, f in version["files"].items()} == ours
    assert not m._baked_matches_file(version, pdf)
    assert m._baked_matches_file(version, png)
    if fate == "edited":
        assert pdf.read_bytes() == external
    else:
        assert not pdf.exists()
    assert "post_check" not in resp.get_json(), "量的是别人的文件，不该算到这次写回头上"


def _unreadable(monkeypatch, *when) -> list[str]:
    """`_source_fingerprint` 读内容时，凡 `when` 里有一条判真的路径就抛读失败；回实际注入过的文件名。"""
    real, hit = m._sha1_of, []

    def sha1(path):
        if any(cond(Path(path)) for cond in when):
            hit.append(Path(path).name)
            raise OSError("injected read failure")
        return real(path)

    monkeypatch.setattr(m, "_sha1_of", sha1)
    return hit


@pytest.mark.parametrize("name", [".Fig1.pdf.updating", ".Fig1.png.updating"])
def test_an_unverifiable_staged_file_stops_before_any_replace(client, tmp_path, monkeypatch, name):
    """暂存文件读不出身份就不许发布：发布了以后，回滚时没有依据判断目标是不是我们写的那一版。

    两个目标都要在**第一次**替换之前核过——只核正要替换的那个，PNG 读不出时 PDF 已经换掉了。
    """
    figs = _figs(tmp_path)
    before = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    hit = _unreadable(monkeypatch, lambda p: p.name == name)
    replaced = []
    real = Path.replace

    def replace(self, target):
        if Path(target).name in before:
            replaced.append(Path(target).name)
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert hit, "没注入到"
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "write_back_persist_failed"
    assert replaced == []
    _assert_untouched(figs, before)
    assert _backup_files() == []
    assert "Fig1" not in m.load_baked()


@pytest.mark.parametrize("edited", [True, False])
def test_rollback_keeps_a_target_it_cannot_verify(client, tmp_path, monkeypatch, edited):
    """PDF 已替换、PNG 撞锁要回滚，而此刻 PDF 读不出身份：不知道是谁的版本就不许拿备份盖。"""
    figs = _figs(tmp_path)
    png = (figs / "Fig1.png").read_bytes()
    original = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    published = []
    hit = _unreadable(monkeypatch, lambda p: p.name == "Fig1.pdf" and bool(published))
    real = Path.replace

    def replace(self, target):
        if Path(target).name == "Fig1.png":
            raise PermissionError("locked")
        r = real(self, target)
        if Path(target).name == "Fig1.pdf":
            published.append(1)
            if edited:
                _bump(figs / "Fig1.pdf", b"EXTERNAL-NEW-PDF")
        return r

    monkeypatch.setattr(Path, "replace", replace)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert hit == ["Fig1.pdf"]
    body = resp.get_json()
    assert (resp.status_code, body["code"]) == (409, "file_locked"), body
    assert body["rolled_back"] == [] and body["kept_external"] == ["Fig1.pdf"]
    assert body["updated"] == ["Fig1.pdf"]
    _assert_untouched(
        figs, {"Fig1.pdf": b"EXTERNAL-NEW-PDF" if edited else b"NEW-pdf", "Fig1.png": png}
    )
    # 备份留着：用户要回到原件只能靠它
    root = m.project_backup_dir(m.PROJECTS[next(iter(m.PROJECTS))])
    assert original in [(root / p).read_bytes() for p in _backup_files()]


@pytest.mark.parametrize("staged_known", [True, False])
@pytest.mark.parametrize("current_known", [True, False])
@pytest.mark.parametrize("edited", [True, False])
def test_rollback_needs_two_known_and_equal_identities(
    tmp_path, monkeypatch, staged_known, current_known, edited
):
    """八种组合只有一种许可恢复：发布身份已知、当前身份已知、两者相等。「未知 == 未知」不算相等。"""
    target = tmp_path / "Fig1.pdf"
    target.write_bytes(b"PUBLISHED")
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / target.name).write_bytes(b"ORIGINAL")
    identity = m._source_fingerprint([target])[target]
    assert identity is not None
    if edited:
        _bump(target, b"EXTERNAL-VERSION")
    now = target.read_bytes()
    if not current_known:
        _unreadable(monkeypatch, lambda p: p == target)
    rolled, failed, kept = m._rollback(
        [target], backup, {target: identity if staged_known else None}
    )
    assert failed == []
    if staged_known and current_known and not edited:
        assert (rolled, kept, target.read_bytes()) == ([target.name], [], b"ORIGINAL")
    else:
        assert (rolled, kept, target.read_bytes()) == ([], [target.name], now)


def test_untouched_sources_still_write_back_normally(client, tmp_path, monkeypatch):
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf"
    assert _leftovers(figs) == []


def test_write_back_blocked_when_the_script_changed_under_the_session(
    client, tmp_path, monkeypatch
):
    """watcher 有 2 秒轮询窗口：那一小段里热会话跑的还是旧代码，必须关死。"""
    figs = _figs(tmp_path)
    before = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    (figs / "fig1.py").write_text("def main():\n    pass  # 改过了\n", encoding="utf-8")

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "script_changed" and body["script"] == "fig1.py"
    assert "重新渲染" in body["error"]
    assert (figs / "Fig1.pdf").read_bytes() == before
    assert _leftovers(figs) == []
    assert fresh.calls == []


# ------------------------------ commit：成功与回滚 ----------------------------
def test_write_back_success_carries_the_full_transaction_receipt(client, tmp_path, monkeypatch):
    """成功响应要能把「磁盘上这张图」与「哪一版 patches / 哪一份 manifest」对上。"""
    figs = _figs(tmp_path)
    patches = [{"gid": "g", "prop": "p", "value": 1}]
    hot, fresh = _pair(figs, tmp_path, hot_applied=patches)
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": patches})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["warnings"] == []
    assert sorted(body["updated"]) == ["Fig1.pdf", "Fig1.png"]
    assert body["patch_hash"] == patchspec.patch_hash(patches)
    assert body["manifest_hash"] == m._manifest_hash(fresh.manifest)
    assert set(body["source_sha1"]) == {"Fig1.pdf", "Fig1.png"}
    assert body["source_sha1"]["Fig1.pdf"] == m._sha1_of(figs / "Fig1.pdf")
    assert body["verification"] == {"replay": "ok", "elements": 2, "pixels": "ok"}
    assert "post_check" not in body  # 尺寸对得上就不该出现这个字段

    assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf"
    assert (figs / "Fig1.png").read_bytes() == b"NEW-png"
    assert _leftovers(figs) == []
    ctx = m.PROJECTS[m._project_id(figs.resolve())]
    baked = m.load_baked(ctx)
    assert m._baseline_patches("Fig1", baked)[0]["gid"] == "g"
    # 版本条目带上权威 patch_hash，与响应里的是同一个值
    assert baked["Fig1"]["versions"][-1]["patch_hash"] == body["patch_hash"]
    # 基线绑定 commit 后的文件身份（sha1 / mtime_ns / size）：外部重写产物后
    # `_baked_matches_file` 靠它把「文件已是那个样子」判成失效
    files = baked["Fig1"]["versions"][-1]["files"]
    assert set(files) == {"Fig1.pdf", "Fig1.png"}
    for name, ident in files.items():
        st = (figs / name).stat()
        assert ident["sha1"] == m._sha1_of(figs / name)
        assert ident["mtime_ns"] == st.st_mtime_ns
        assert ident["size"] == st.st_size
    assert m._baked_matches_file(baked["Fig1"]["versions"][-1], figs / "Fig1.pdf") is True


def test_post_check_reports_a_size_mismatch_without_rolling_back(client, tmp_path, monkeypatch):
    """落盘后尺寸对不上：如实报告（文件已换、备份仍在），不再自动回滚。"""
    figs = _figs(tmp_path)
    big = _manifest(size_mm=(200.0, 100.0))
    hot, fresh = _pair(figs, tmp_path, manifest=big, hot_manifest=big)
    # 导出的 PDF 得是真 PDF，post-check 才读得出页面尺寸
    real = pymupdf.open()
    real.new_page(width=100, height=50)
    pdf_bytes = real.tobytes()
    real.close()
    fresh.export = lambda stem, patches, path, fmt="pdf", dpi=600: (  # noqa: ARG005
        Path(path).write_bytes(pdf_bytes if fmt == "pdf" else b"NEW-png"),
        {"ok": True, "path": path, "warnings": []},
    )[1]
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["post_check"] == "size_mismatch"
    assert sorted(body["updated"]) == ["Fig1.pdf", "Fig1.png"]  # 文件确实换了


def _lock_replace(monkeypatch, name: str) -> None:
    """让某个目标文件的原子替换抛 PermissionError（Windows 独占锁的形状）。"""
    real = Path.replace

    def guarded(self, target):
        if Path(target).name == name:
            raise PermissionError(f"[WinError 32] 另一个程序正在使用 {name}")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", guarded)


def test_a_locked_second_target_rolls_the_first_one_back(client, tmp_path, monkeypatch):
    """PNG 撞锁时把已经换掉的 PDF 从备份恢复回去——绝不留下 PDF 新 / PNG 旧。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    _lock_replace(monkeypatch, "Fig1.png")

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "file_locked" and body["file"] == "Fig1.png"
    assert body["rolled_back"] == ["Fig1.pdf"]
    assert body["rollback_failed"] == []
    assert body["updated"] == [], "回滚成功后没有任何文件处于「已被换掉」状态"
    assert "已回滚" in body["error"]

    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []


def test_a_locked_first_target_reports_nothing_updated(client, tmp_path, monkeypatch):
    """第一个就撞锁：没有可回滚的，照旧如实报告。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    _lock_replace(monkeypatch, "Fig1.pdf")

    body = client.post(
        "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
    ).get_json()
    assert body["code"] == "file_locked" and body["file"] == "Fig1.pdf"
    assert body["updated"] == [] and body["rolled_back"] == []
    assert _leftovers(figs) == []


# ------------------- commit：备份 / 替换在磁盘层面失败（QA SCI-05-B1） -------------------
def _fail_nth_backup(monkeypatch, n: int) -> list[str]:
    """第 n 次 `shutil.copyfile`（commit 段的备份）抛 ENOSPC，返回每次调用的源文件名。

    只数**写回事务自己**的 copyfile，按源文件名认：`m.shutil` 就是全进程那一个模块，后台线程复制别的文件也会经过这里。
    磁盘满时 copyfile 已经在目标处建了个半截文件——照真实形状也留一个。
    """
    import errno
    import shutil

    real = shutil.copyfile
    calls: list[str] = []

    def copyfile(src, dst, *a, **k):
        if Path(src).name not in ("Fig1.pdf", "Fig1.png") or "project_replicas" in Path(dst).parts:
            return real(src, dst, *a, **k)
        calls.append(Path(src).name)
        if len(calls) == n:
            Path(dst).write_bytes(b"half")
            raise OSError(errno.ENOSPC, "No space left on device", str(dst))
        return real(src, dst, *a, **k)

    monkeypatch.setattr(m.shutil, "copyfile", copyfile)
    return calls


def _backup_files() -> list[str]:
    root = m.project_backup_dir(m.PROJECTS[next(iter(m.PROJECTS))])
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


@pytest.mark.parametrize("nth", [1, 2])
def test_a_failed_backup_leaves_every_original_untouched(client, tmp_path, monkeypatch, nth):
    """备份第 n 个目标时磁盘满：409、两份原件逐字节不变、没有 `.updating`、基线不入账。

    QA 2026-09-24 SCI-05-B1 的形状：以前备份在替换循环里、try 之外，第二个目标
    备份失败时 PDF 已经换成新的、PNG 还是旧的，`.Fig1.png.updating` 留在图库里，
    HTTP 500，没有回滚。备份必须在**任何一个原件被替换之前**全部做完。
    """
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    discarded = _use(monkeypatch, hot, fresh)
    calls = _fail_nth_backup(monkeypatch, nth)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert calls[:nth] == ["Fig1.pdf", "Fig1.png"][:nth], "前提：失败落在第 n 个目标的备份上"
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["code"] == "write_back_persist_failed"
    assert "No space left on device" in body["params"]["reason"]

    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert _backup_files() == [], "失败的这次不该留下半截备份"
    assert discarded == [fresh]
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


def test_a_failed_backup_still_answers_409_when_a_temp_file_cannot_be_removed(
    client, tmp_path, monkeypatch
):
    """备份失败后清 `.updating` 也失败（Windows 上被短暂锁住）：清理是尽力而为，
    不许用第二个 OSError 盖掉备份失败本身——仍是 409 `write_back_persist_failed`、原件零改动。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    _fail_nth_backup(monkeypatch, 2)
    real_unlink = Path.unlink
    refused: list[str] = []

    def unlink(self, *a, **k):
        if self.name.endswith(".updating"):
            refused.append(self.name)
            raise PermissionError(f"[WinError 32] 另一个程序正在使用 {self.name}")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    monkeypatch.setattr(Path, "unlink", real_unlink)

    assert refused, "前提：清 `.updating` 确实失败过"
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "write_back_persist_failed"
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png


@pytest.mark.parametrize(
    ("url", "extra"),
    [("/api/engine/update_source", {"patches": []}), ("/api/engine/history/restore", {"n": -1})],
)
def test_a_verify_worker_error_still_answers_409_when_a_temp_file_cannot_be_removed(
    client, tmp_path, monkeypatch, url, extra
):
    """verify 段 worker 崩了、清 `.updating` 又撞上 Windows 短暂锁：清理尽力而为，
    第二个 OSError 不许盖掉 WorkerError——仍是 409 + worker 原 code + `stage: "verify"`
    （Codex #595 P2：以前这一处清理没兜，回的是 500）。"""
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path, fail_on="png")
    discarded = _use(monkeypatch, hot, fresh)
    real_unlink = Path.unlink
    refused: list[str] = []

    def unlink(self, *a, **k):
        if self.name.endswith(".updating"):
            refused.append(self.name)
            raise PermissionError(f"[WinError 32] 另一个程序正在使用 {self.name}")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    resp = client.post(url, json={"id": "Fig1.pdf", **extra})
    monkeypatch.setattr(Path, "unlink", real_unlink)

    assert refused, "前提：清 `.updating` 确实失败过"
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["stage"] == "verify"
    assert body["error"] == "导出炸了"
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert discarded == [fresh]


@pytest.mark.parametrize("second_fails", [False, True])
def test_two_write_backs_in_the_same_second_keep_separate_backups(
    client, tmp_path, monkeypatch, second_fails
):
    """同一 stem 一秒内写回两次：各用各的备份目录（Codex #595 P2）。

    以前目录按秒命名、两次共用：第二次的备份覆盖掉第一次的（第一次写回**之前**的原件
    就此没了），第二次备份失败时的清理还会把第一次的备份删掉。钉死时钟让两次必然同秒。
    """
    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    monkeypatch.setattr(m.time, "strftime", lambda fmt, *a: "0925_120000")

    first = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert first.status_code == 200, first.get_json()
    first_dir = Path(first.get_json()["backup_dir"])
    if second_fails:
        _fail_nth_backup(monkeypatch, 2)
    second = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert second.status_code == (409 if second_fails else 200), second.get_json()

    # 第一次写回前的原件，仍然完整地待在第一次的备份目录里
    assert (first_dir / "Fig1.pdf").read_bytes() == before_pdf
    assert (first_dir / "Fig1.png").read_bytes() == before_png
    if not second_fails:
        second_dir = Path(second.get_json()["backup_dir"])
        assert second_dir != first_dir and second_dir.parent == first_dir.parent


def test_a_failed_second_replace_rolls_the_first_one_back(client, tmp_path, monkeypatch):
    """第二个目标的替换抛的不是锁、是一般 I/O 错误：同样回滚第一个、409、零改动。"""
    import errno

    figs = _figs(tmp_path)
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    before_png = (figs / "Fig1.png").read_bytes()
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    real = Path.replace
    replaced: list[str] = []

    def guarded(self, target):
        replaced.append(Path(target).name)
        if Path(target).name == "Fig1.png":
            raise OSError(errno.EIO, "Input/output error")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", guarded)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert replaced == ["Fig1.pdf", "Fig1.png"], "前提：第一个确实先被换掉了"
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["file"] == "Fig1.png"
    assert body["rolled_back"] == ["Fig1.pdf"] and body["rollback_failed"] == []
    assert body["updated"] == []
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert (figs / "Fig1.png").read_bytes() == before_png
    assert _leftovers(figs) == []
    assert m.load_baked(m.PROJECTS[m._project_id(figs.resolve())]) == {}


# ----------------------- commit 的落盘（issue #252） -------------------------
def _ident(st) -> tuple[int, int]:
    return (st.st_dev, st.st_ino)


def _fsync_spy(monkeypatch, fail=None) -> list[tuple[int, int]]:
    """把 `os.fsync` 换成记账版；`fail(st)` 为真时抛 EIO（真 I/O 错误的形状）。

    返回被 fsync 过的 (st_dev, st_ino) 清单——replace 不换 inode，所以
    「目标现在的 inode 在清单里」= 「替换进来的那份内容 replace 前落过盘」。
    """
    real = os.fsync
    seen: list[tuple[int, int]] = []

    def spy(fd):
        st = os.fstat(fd)
        if fail is not None and fail(st):
            raise OSError(errno.EIO, "模拟的 I/O 错误")
        seen.append(_ident(st))
        return real(fd)

    monkeypatch.setattr(os, "fsync", spy)
    return seen


def test_staging_and_backups_are_fsynced_before_any_replace(client, tmp_path, monkeypatch):
    """每一次 replace 发生时，全部 staging 与备份都已落盘（ADR 0023 §3.1）。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    seen = _fsync_spy(monkeypatch)
    real_replace = Path.replace
    snapshots: list[set] = []

    def replace(self, target):
        snapshots.append(set(seen))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", replace)

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    backup_dir = Path(resp.get_json()["backup_dir"])
    staged = {_ident(p.stat()) for p in (figs / "Fig1.pdf", figs / "Fig1.png")}
    backups = {_ident(p.stat()) for p in backup_dir.iterdir()}
    assert len(snapshots) == 2 and len(backups) == 2
    # 第一次 replace 时就要齐：「先 fsync 完全部再动任何目标」
    assert staged | backups <= snapshots[0]


@pytest.mark.parametrize("which", ["staging", "backup"])
def test_fsync_failure_before_replace_is_a_clean_409(client, tmp_path, monkeypatch, which):
    """replace 之前落盘失败：409 `write_back_persist_failed`，原文件零改动，不留 tmp。"""
    figs = _figs(tmp_path)
    before = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    originals = {_ident((figs / n).stat()) for n in before}

    def fail(st):
        if not stat.S_ISREG(st.st_mode):
            return False
        is_staging = _ident(st) not in originals and any(
            _ident(p.stat()) == _ident(st) for p in figs.glob(".*.updating")
        )
        return is_staging if which == "staging" else not is_staging

    _fsync_spy(monkeypatch, fail)
    replaced: list[str] = []
    real_replace = Path.replace
    monkeypatch.setattr(
        Path, "replace", lambda self, t: (replaced.append(Path(t).name), real_replace(self, t))[1]
    )

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    body = resp.get_json()
    assert body["code"] == "write_back_persist_failed"
    assert "模拟的 I/O 错误" in body["params"]["reason"]
    assert replaced == [], "落盘失败必须发生在任何 replace 之前"
    assert {n: (figs / n).read_bytes() for n in before} == before
    assert _leftovers(figs) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 上打不开目录，没有目录 fsync 这一步")
def test_the_new_backup_directory_is_published_in_its_parent_before_any_replace(
    client, tmp_path, monkeypatch
):
    """新建的时间戳备份目录，它的名字要在父目录（备份根）里落盘之后才动原图：
    只 fsync 备份目录本身，掉电后可能原图已换、备份目录整个不见（#580 评审）。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    backup_root = m.project_backup_dir()
    backup_root.mkdir(parents=True, exist_ok=True)
    root_id = _ident(backup_root.stat())
    synced: list = []
    real_fsync = os.fsync
    monkeypatch.setattr(
        os, "fsync", lambda fd: (synced.append(_ident(os.fstat(fd))), real_fsync(fd))[1]
    )
    at_first_replace: list = []
    real_replace = Path.replace
    monkeypatch.setattr(
        Path,
        "replace",
        lambda self, t: (
            at_first_replace or at_first_replace.append(list(synced)),
            real_replace(self, t),
        )[1],
    )
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert root_id in at_first_replace[0], "备份根目录没在第一次 replace 之前落盘"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 上打不开目录是常态，那里本就忽略")
def test_failing_to_open_a_backup_parent_for_fsync_is_a_clean_409(client, tmp_path, monkeypatch):
    """POSIX 上打不开备份根目录去 fsync（不可读 / EIO）不许被当成「没有这一步」：
    否则名字没落盘就去替换原图（#580 评审）。"""
    figs = _figs(tmp_path)
    before = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    backup_root = m.project_backup_dir()
    backup_root.mkdir(parents=True, exist_ok=True)
    real_open = os.open

    def fake_open(path, flags, *a, **kw):
        if Path(path) == backup_root and not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            raise OSError(errno.EIO, "模拟的 I/O 错误")
        return real_open(path, flags, *a, **kw)

    monkeypatch.setattr(os, "open", fake_open)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "write_back_persist_failed"
    assert {n: (figs / n).read_bytes() for n in before} == before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 上打不开目录，没有目录 fsync 这一步")
def test_the_backup_root_is_fsynced_through_the_descriptor_that_was_opened(
    client, tmp_path, monkeypatch
):
    """验证能打开、再二次打开去 fsync 的写法，第二次打开的瞬时错误会被吞掉：
    第一次之后的打开全部 EIO 时，备份根仍须在第一次 replace 前落盘（#580 评审）。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    backup_root = m.project_backup_dir()
    backup_root.mkdir(parents=True, exist_ok=True)
    root_id = _ident(backup_root.stat())
    real_open = os.open
    opens = {"n": 0}

    def fake_open(path, flags, *a, **kw):
        if Path(path) == backup_root and not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            opens["n"] += 1
            if opens["n"] > 1:
                raise OSError(errno.EIO, "模拟的 I/O 错误")
        return real_open(path, flags, *a, **kw)

    synced: list = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(
        os, "fsync", lambda fd: (synced.append(_ident(os.fstat(fd))), real_fsync(fd))[1]
    )
    at_first_replace: list = []
    real_replace = Path.replace
    monkeypatch.setattr(
        Path,
        "replace",
        lambda self, t: (
            at_first_replace or at_first_replace.append(list(synced)),
            real_replace(self, t),
        )[1],
    )
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert root_id in at_first_replace[0]


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX 权限位语义；root 无视只读位，量不到",
)
def test_read_only_originals_still_write_back(client, tmp_path, monkeypatch):
    """原图是 0444、目录可写：以前照样能 replace；补 fsync 之后也不许因为备份
    继承了只读位、再以可写方式打开它 fsync 而整单 409（#580 评审）。"""
    figs = _figs(tmp_path)
    for n in ("Fig1.pdf", "Fig1.png"):
        (figs / n).chmod(0o444)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert sorted(resp.get_json()["updated"]) == ["Fig1.pdf", "Fig1.png"]


def test_cleanup_failure_does_not_mask_the_persist_error(client, tmp_path, monkeypatch):
    """落盘失败时文件系统往往连 unlink 也失败：清理错误不许盖掉结构化的 409。"""
    figs = _figs(tmp_path)
    before = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    originals = {_ident((figs / n).stat()) for n in before}
    _fsync_spy(monkeypatch, lambda st: stat.S_ISREG(st.st_mode) and _ident(st) not in originals)
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.endswith(".updating"):
            raise OSError(errno.EROFS, "模拟的只读文件系统")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "write_back_persist_failed"
    assert {n: (figs / n).read_bytes() for n in before} == before


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 上打不开目录，没有目录 fsync 这一步")
def test_dir_fsync_failure_after_replace_is_logged_not_rolled_back(
    client, tmp_path, monkeypatch, caplog
):
    """replace 之后目录项落盘失败：文件已换，照常成功，只记 ERROR——绝不回滚半边。"""
    figs = _figs(tmp_path)
    before = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    figs_id = _ident(figs.stat())
    _fsync_spy(monkeypatch, lambda st: _ident(st) == figs_id)

    with caplog.at_level(logging.ERROR, logger=m.LOG.name):
        resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert sorted(body["updated"]) == ["Fig1.pdf", "Fig1.png"]
    for n, old in before.items():
        assert (figs / n).read_bytes() != old, f"{n} 必须保持新内容（不回滚）"
    assert any("目录项落盘失败" in r.getMessage() for r in caplog.records)
    assert _leftovers(figs) == []


# ------------------------------ 历史恢复走同一条路 ----------------------------
def test_history_restore_blocked_by_worker_warnings(client, tmp_path, monkeypatch):
    """历史恢复走同一条写回路径，同样必须被 warning 阻断。"""
    figs = _figs(tmp_path)
    before = (figs / "Fig1.pdf").read_bytes()
    hot, fresh = _pair(figs, tmp_path, warnings=["应用失败 axes_0.title.text: boom"])
    _use(monkeypatch, hot, fresh)

    resp = client.post("/api/engine/history/restore", json={"id": "Fig1.pdf", "n": -1})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "write_back_warnings"
    assert (figs / "Fig1.pdf").read_bytes() == before
    assert _leftovers(figs) == []


def test_history_restore_returns_the_same_receipt_shape(client, tmp_path, monkeypatch):
    """恢复的响应与写回同构；恢复的是热态没应用过的一版，不谎称比对过。"""
    figs = _figs(tmp_path)
    hot = _FakeWorker(
        figs, tmp_path / "_hot", applied=[{"gid": "axes_0.title", "prop": "text", "value": "热态"}]
    )
    fresh = _FakeWorker(figs, tmp_path / "_fresh")
    _use(monkeypatch, hot, fresh)

    body = client.post("/api/engine/history/restore", json={"id": "Fig1.pdf", "n": -1}).get_json()
    assert body["patches"] == []
    assert body["patch_hash"] == patchspec.patch_hash([])
    assert body["manifest_hash"] == m._manifest_hash(fresh.manifest)
    assert body["verification"]["replay"] == "fresh_only"
    assert sorted(body["source_sha1"]) == ["Fig1.pdf", "Fig1.png"]


def test_history_restore_honours_expected_mtime(client, tmp_path, monkeypatch):
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    resp = client.post(
        "/api/engine/history/restore",
        json={"id": "Fig1.pdf", "n": -1, "expected_mtime": _mtime(figs / "Fig1.pdf") - 100},
    )
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "source_changed"


def test_hot_manifest_is_matched_per_stem_not_per_worker(tmp_path):
    """池键是 (figures_dir, script_name)、**不含 stem**：一个脚本登记多个
    stem 时（examples 里的 fig2.py 就有两个）它们共用同一条会话。

    只看 worker 级的 `last_patch_hash`，就会出现这种事：先编辑 A 并渲染，
    再对 **B** 点「更新原图」，而两次的 patches 恰好同一组（最常见的就是
    两边都是空列表，或用户在两张图上做了同样的改动）——写回自检于是认为
    「热态就是这组 patches」，拿 B 那份**从没被 override 过**的热态
    manifest 去和 B 的全量重放结果比，比出一堆假分歧，一次合法的写回被
    409 `replay_divergence` 拦下。反过来（该比的没比）同样成立。

    判据必须按 stem 问：B 没被 override 过，它的热态是「脚本原样」，
    与请求里的这组 patches 不是一回事，直接判为不可比（回 None，
    响应据实写 `replay: fresh_only`）。
    """
    out = tmp_path / "out"
    out.mkdir()
    patches = [{"gid": "axes_0.title", "prop": "fontsize", "value": 7}]
    for stem in ("Fig2_yield", "Fig2_correlation"):
        man = {**_manifest(), "stem": stem}
        publish_fixture(out, stem, man)

    class Hot:
        """热会话：只在 Fig2_yield 上应用过 patches。"""

        built = True
        out_dir = out
        last_patch_hash = patchspec.patch_hash(patches)  # worker 级：像是「就是它」
        last_patch_hash_by_stem = {"Fig2_yield": patchspec.patch_hash(patches)}

        def override(self, *a, **k):  # pragma: no cover
            raise AssertionError("不可比的 stem 不该触发重渲染")

    hot = Hot()
    assert m._hot_manifest(hot, "Fig2_yield", patches) is not None  # 这个才可比
    assert m._hot_manifest(hot, "Fig2_correlation", patches) is None  # 另一个不可比


def test_hot_manifest_rereads_the_path_after_the_rerender_repairs_an_invalid_stem(tmp_path):
    """发布失败且还原也失败后 stem 被作废（`usable_preview_path` 返回哨兵）。同一组 patches 的写回
    触发 `override` 重渲染，把标记清掉、manifest 重新发布——此时必须按**修好之后**的路径重读，
    否则读的仍是哨兵、回 None，写回自检降成 `fresh_only`，热态与重放的比对和像素门被跳过。"""
    from tavotto.engine import figcapture

    out = tmp_path / "out"
    out.mkdir()
    stem = "Fig1"
    patches = [{"gid": "axes_0.title", "prop": "fontsize", "value": 7}]
    figcapture.mark_preview_invalid(out, stem)
    assert figcapture.preview_invalid(out, stem)

    class Hot:
        built = True
        out_dir = out
        last_patch_hash = patchspec.patch_hash(patches)
        last_patch_hash_by_stem = {stem: patchspec.patch_hash(patches)}
        calls = 0

        def override(self, s, p):
            Hot.calls += 1
            publish_fixture(out, s, {**_manifest(), "stem": s})
            figcapture.clear_preview_invalid(out, s)

    got = m._hot_manifest(Hot(), stem, patches)
    assert Hot.calls == 1
    assert got is not None and got["stem"] == stem


def test_verify_replay_answers_script_input_with_the_hot_answers(client, tmp_path, monkeypatch):
    """脚本 `input()` 的答案（ADR 0099 §五）：一次性重放拿的是热会话 build 时**实际用到**的那一组——
    不是此刻记住的、也不是空的。热态 == 重放靠它成立。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    hot.last_build_script_inputs = [
        {"index": 1, "kind": "input", "prompt": "which: ", "answer": "2"}
    ]
    _use(monkeypatch, hot, fresh)
    seen: list = []
    monkeypatch.setattr(m.engine_pool, "one_shot", lambda *a, **k: (seen.append(k), fresh)[1])
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert [k["script_inputs"] for k in seen] == [hot.last_build_script_inputs]
    # 解释器钉热会话自己的（#820 r4221133372）：形状与 `pool.pin_of_worker` 同一个出处
    assert [k["pinned"] for k in seen] == [m.engine_pool.pin_of_worker(hot)]


# ---------------------------------------------------------------- 备份的默认位置（2026-12-08）
def test_default_backup_root_is_inside_the_project_store(client, tmp_path, monkeypatch):
    """没有项目设置时备份落在 `<项目>/tavottofile/original_backups/`，不再进数据目录的 cache。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    ctx = m.PROJECTS[next(iter(m.PROJECTS))]
    expected = figs / "tavottofile" / "original_backups"
    assert m.project_backup_dir(ctx) == expected
    assert not str(m.project_backup_dir(ctx)).startswith(str(m.CACHE_DIR))

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    backup = Path(resp.get_json()["backup_dir"])
    assert backup.parent == expected and (backup / "Fig1.pdf").is_file()
    # 备份进了 tavottofile/，不能被当成素材
    assert all(
        "original_backups" not in a["id"] for a in client.get("/api/panels").get_json()["panels"]
    )


def test_old_cache_backups_are_left_alone_and_not_pruned_or_moved(client, tmp_path, monkeypatch):
    """旧位置（数据目录 cache/original_backups）里已有的备份不挪、不删，也不被新根的清理碰到。"""
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    old_root = m.legacy_backup_dir()
    old = old_root / "0101_000000"
    old.mkdir(parents=True)
    (old / "Fig1.pdf").write_bytes(b"old-original")
    for _ in range(2):
        assert (
            client.post(
                "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
            ).status_code
            == 200
        )
    assert (old / "Fig1.pdf").read_bytes() == b"old-original"
    new_root = figs / "tavottofile" / "original_backups"
    assert len([p for p in new_root.iterdir() if p.is_dir()]) == 2  # 新备份进新根
    assert m.prune_backups(new_root, keep=1) == 1  # 清理只管新根
    assert (old / "Fig1.pdf").read_bytes() == b"old-original"


def test_explicit_backup_dir_setting_still_wins(client, tmp_path, monkeypatch):
    figs = _figs(tmp_path)
    hot, fresh = _pair(figs, tmp_path)
    _use(monkeypatch, hot, fresh)
    custom = tmp_path / "my_backups"
    assert (
        client.patch("/api/project/settings", json={"backup_dir": str(custom)}).status_code == 200
    )
    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    assert Path(resp.get_json()["backup_dir"]).parent == custom
    assert not (figs / "tavottofile" / "original_backups").exists()
    # 清掉设置回到项目内默认
    client.patch("/api/project/settings", json={"backup_dir": ""})
    ctx = m.PROJECTS[next(iter(m.PROJECTS))]
    assert m.project_backup_dir(ctx) == figs / "tavottofile" / "original_backups"
