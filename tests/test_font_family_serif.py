"""「期刊要求无衬线字体、图里用了衬线字体」（`font-family-serif`，suggestion 级）。

- 衬线判断只按名字认，纯标准库，与 worker 侧 `overrides._SERIF_NAME` 钉成同一张线索表（两份不能各演进）。
- 真 worker：Nature + Times 报、Nature + Arial 不报、没有字体要求的期刊不报；手写 golden 只证明两个求值器一致，
  这里证明 manifest 里的 `fontfamily` 事实确实是真渲染出来的。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tavotto.engine import journals, pool, preflight, profiles

RULE = "font-family-serif"

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)


def test_serif_name_table_is_the_worker_side_one():
    """worker 侧 `overrides` 要 import 一串 worker 模块，Flask 父进程 / 测试里 import 不了：按源码里的字面量比。"""
    src = (Path(profiles.__file__).parent / "overrides.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    call = next(
        n.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(getattr(t, "id", "") == "_SERIF_NAME" for t in n.targets)
    )
    assert ast.literal_eval(call.args[0]) == profiles.SERIF_FONT_NAME.pattern


@pytest.mark.parametrize(
    ("name", "serif"),
    [
        ("Times New Roman", True),
        ("Liberation Serif", True),
        ("serif", True),
        ("STIXGeneral", True),
        ("Arial", False),
        ("Helvetica", False),
        ("sans-serif", False),
        ("Sans Serif", False),
        ("DejaVu Sans", False),
        ("", False),
        (None, False),
        (12, False),
    ],
)
def test_is_serif_font_name(name, serif):
    assert profiles.is_serif_font_name(name) is serif


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Lettering should be in a sans-serif typeface", True),
        ("use a Sans Serif font", True),
        ("sansserif", True),
        ("serif or sans-serif fonts", False),
        ("Times New Roman", False),
        ("", False),
        (None, False),
    ],
)
def test_text_requires_sans_serif(text, want):
    assert profiles.text_requires_sans_serif(text) is want


def test_nature_seed_yields_the_advisory_and_a_journal_without_font_rule_does_not():
    nature = journals.journal_profile("nature")
    adv = [a for a in nature["advisories"] if a["check"] == RULE]
    assert len(adv) == 1
    assert adv[0]["journal"] == "Nature"
    assert "sans-serif typeface" in adv[0]["quote"]
    assert adv[0]["fonts"] == ["Helvetica", "Arial"]
    # 提示不是判据：没有折进字体白名单，也就没有新增的 font-family-substituted
    assert not nature["font_family"].get("latin_accepted") or nature["font_family"][
        "latin_accepted"
    ] == profiles.load("journal-base-v1")["font_family"].get("latin_accepted")
    base = profiles.load("journal-base-v1")
    assert not [a for a in base.get("advisories", []) if a.get("check") == RULE]


def test_registered_as_suggestion_in_every_severity_table():
    for pid in ("lab-publication-v1", "journal-base-v1", "free-form-v1", "journal-nature-v1"):
        try:
            p = profiles.load(pid)
        except Exception:  # noqa: BLE001 - 没有这个内置规范就跳过
            continue
        assert profiles.severity_of(p, RULE) == "suggestion", pid


# ------------------------------ 真 worker ------------------------------
SCRIPT = """\
import matplotlib.pyplot as plt
def main():
    fig, ax = plt.subplots(figsize=(3, 2.2))
    ax.plot([0, 1], [0, 1])
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Signal")
    fig.savefig("Fig.pdf")
"""


def _manifest(tmp: Path, family: str) -> dict:
    (tmp / "fig.py").write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot("fig.py", str(tmp), "main")
    try:
        w.ensure_built()
        patches = [
            {"gid": gid, "prop": "fontfamily", "value": family}
            for gid in ("axes_0.xlabel", "axes_0.ylabel", "axes_0.xticks", "axes_0.yticks")
        ]
        return w.override("Fig", patches)["manifest"]
    finally:
        pool.discard(w)


def _spec(manifest: dict) -> dict:
    w, h = manifest.get("size_mm") or (80.0, 60.0)
    rect = [0, 0, float(w), float(h)]
    panel = {
        "id": "p1",
        "name": "p1",
        "kind": "pdf",
        "rect_mm": rect,
        "scale": 1.0,
        "manifest": manifest,
        "px_w": None,
        "missing": False,
        "stale": False,
        "render_error": None,
        "unapplied_overrides": 0,
        "hidden": False,
    }
    return {
        "page": {"w_mm": rect[2], "h_mm": rect[3], "margin_mm": 0.0},
        "panels": [panel],
        "texts": [],
        "objects": [{"id": "p1", "type": "panel", "rect_mm": rect, "hidden": False}],
    }


def _hits(manifest: dict, journal_id: str | None):
    profile = (
        journals.journal_profile(journal_id) if journal_id else profiles.load("journal-base-v1")
    )
    return [i for i in preflight.run(_spec(manifest), profile) if i["id"] == RULE]


@needs_worker
def test_real_worker_nature_with_times_reports_with_the_journal_quote(tmp_path):
    man = _manifest(tmp_path, "Times New Roman")
    hits = _hits(man, "nature")
    assert len(hits) == 1
    h = hits[0]
    assert h["severity"] == "suggestion"
    assert h["message"]["key"] == "fontFamilySerifAdvised"
    assert h["message"]["params"]["journal"] == "Nature"
    assert "sans-serif typeface" in h["message"]["params"]["quote"]
    assert h["message"]["params"]["family"] == "Times New Roman"
    assert "axes_0.xlabel" in h["gids"]


@needs_worker
def test_real_worker_nature_with_arial_is_silent(tmp_path):
    assert _hits(_manifest(tmp_path, "Arial"), "nature") == []


@needs_worker
def test_real_worker_journal_without_font_requirement_is_silent(tmp_path):
    man = _manifest(tmp_path, "Times New Roman")
    assert _hits(man, None) == []
