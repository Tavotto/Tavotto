"""ADR 0219 §四 修订（2026-12-02）：确证来源高于 0034 的猜测——`legendmodel.bind_verified_sources` 在某项有确证来源、
而 0034 的编辑绑定指向另一个对象时，把编辑绑定改指确证那条、`default_binding = custom`。

真 worker：脚本在 `legend()` 之后把 Blank 的示意改成 Catalyst 的红色，0034 按样式指纹把它猜成 Catalyst（`follow_source`）；
改 Catalyst 颜色时 Blank 的示意就跟着变。确证来源（创建图例时实际传入的是 Blank 那条曲线）要让绑定回到 Blank。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import pool

TUTORIAL = (
    Path(__file__).resolve().parent.parent / "src" / "tavotto" / "resources" / "tutorial_project"
)

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

HEAD = (
    "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
    "from matplotlib.lines import Line2D\nimport numpy as np\n\n\ndef main():\n"
)
BASE = """    t = np.linspace(0, 10, 12)
    fig, ax = plt.subplots()
    blank, = ax.plot(t, t, color="blue", marker="o", label="Blank")
    cat, = ax.plot(t, t / 2, color="red", marker="o", label="Catalyst")
"""
TAIL = '    fig.savefig("f.pdf")\n'
B, C = "axes_0.legend.texts_0", "axes_0.legend.texts_1"


def _manifest(tmp: Path, body: str, patches=()) -> dict:
    (tmp / "figure.py").write_text(HEAD + body, encoding="utf-8")
    w = pool.one_shot("figure.py", str(tmp), "main")
    try:
        w.ensure_built()
        return w.override("f", list(patches))["manifest"]
    finally:
        pool.discard(w)


def _el(m: dict, gid: str) -> dict:
    return next(e for e in m["elements"] if e["gid"] == gid)


def _field(m: dict, gid: str, prop: str):
    return next((f["value"] for f in _el(m, gid)["editable"] if f["prop"] == prop), None)


@needs_worker
def test_normal_legend_is_unchanged(tmp_path):
    m = _manifest(tmp_path, BASE + "    ax.legend()\n" + TAIL)
    assert _el(m, B)["legend_entry"] == {
        "index": 0,
        "source_gid": "axes_0.lines_0",
        "binding_default": "follow_source",
    }
    assert _el(m, C)["legend_entry"]["source_gid"] == "axes_0.lines_1"
    assert "legend_style_mismatch" not in _el(m, B)


@needs_worker
def test_handle_restyled_like_other_series_is_rebound_to_the_verified_one(tmp_path):
    body = BASE + '    leg = ax.legend()\n    leg.get_lines()[0].set_color("red")\n' + TAIL
    m = _manifest(tmp_path, body)
    b = _el(m, B)
    # 0034 本来会按样式指纹猜成 Catalyst（lines_1，follow_source）；确证来源是 Blank
    assert b["legend_entry"] == {
        "index": 0,
        "source_gid": "axes_0.lines_0",
        "binding_default": "custom",
    }
    assert b["legend_style_source"] == "axes_0.lines_0"
    assert "color" in [d["prop"] for d in b["legend_style_mismatch"]]
    # Catalyst 那一项不受影响
    assert _el(m, C)["legend_entry"]["source_gid"] == "axes_0.lines_1"
    # 只改 Catalyst 的颜色：Blank 的示意不再跟着变（原先绑在 Catalyst 上会变）
    before = _field(m, B, "handle_color")
    m2 = _manifest(tmp_path, body, [{"gid": "axes_0.lines_1", "prop": "color", "value": "#00aa00"}])
    assert _field(m2, B, "handle_color") == before
    assert _field(m2, C, "handle_color") != _field(m, C, "handle_color")


@needs_worker
def test_same_look_proxy_is_not_verified_and_binding_is_untouched(tmp_path):
    body = (
        BASE
        + '    ax.legend([Line2D([], [], color="red", marker="o"), cat], ["Blank", "Catalyst"])\n'
        + TAIL
    )
    m = _manifest(tmp_path, body)
    b = _el(m, B)
    assert "legend_style_source" not in b
    # 0034 照旧按样式猜（今天的行为，逐字节不变）
    assert b["legend_entry"] == {
        "index": 0,
        "source_gid": "axes_0.lines_1",
        "binding_default": "follow_source",
    }


@needs_worker
def test_tutorial_figure_binding_is_unchanged(tmp_path):
    import shutil

    for f in TUTORIAL.iterdir():
        if f.suffix == ".py":
            shutil.copy(f, tmp_path / f.name)
    w = pool.one_shot("fig1_kinetics.py", str(tmp_path), "main")
    try:
        w.ensure_built()
        m = w.override("Fig1_kinetics", [])["manifest"]
    finally:
        pool.discard(w)
    assert [_el(m, g)["legend_entry"]["binding_default"] for g in (B, C)] == ["follow_source"] * 2


RESTYLED = BASE + '    leg = ax.legend()\n    leg.get_lines()[0].set_color("red")\n' + TAIL


def _two_renders(tmp: Path, body: str, patches) -> tuple[dict, dict]:
    """同一份脚本：一个 worker 先出原样再叠 override（热态），另一个全新 worker 一次带上全部 override（重放）。"""
    (tmp / "figure.py").write_text(HEAD + body, encoding="utf-8")
    w = pool.one_shot("figure.py", str(tmp), "main")
    try:
        w.ensure_built()
        w.override("f", [])
        hot = w.override("f", list(patches))["manifest"]
    finally:
        pool.discard(w)
    w2 = pool.one_shot("figure.py", str(tmp), "main")
    try:
        w2.ensure_built()
        cold = w2.override("f", list(patches))["manifest"]
    finally:
        pool.discard(w2)
    return hot, cold


@needs_worker
def test_saved_overrides_on_a_rebound_entry_replay_unchanged(tmp_path):
    """已存文档里该图例项已有 `binding` / `handle_*` override（改绑发生在 instrument、override 之前）：
    重放不报错、外观是 override 写的那份、热态 == 全量重放；已存 `binding = follow_source` 现在跟的是确证的 Blank 曲线。"""
    custom = [
        {"gid": B, "prop": "binding", "value": "custom"},
        {"gid": B, "prop": "handle_color", "value": "#00aa00"},
    ]
    hot, cold = _two_renders(tmp_path, RESTYLED, custom)
    for m in (hot, cold):
        assert _field(m, B, "handle_color") == "#00aa00"
        assert _field(m, B, "binding") == "custom"
        assert _el(m, B)["legend_entry"]["source_gid"] == "axes_0.lines_0"
    assert _field(hot, B, "handle_color") == _field(cold, B, "handle_color")

    follow = [{"gid": B, "prop": "binding", "value": "follow_source"}]
    hot, cold = _two_renders(tmp_path, RESTYLED, follow)
    for m in (hot, cold):
        assert _field(m, B, "binding") == "follow_source"
        # 跟随的是确证的 Blank 曲线（蓝），不再是被猜成的 Catalyst（红）
        assert _field(m, B, "handle_color") == _field(m, "axes_0.lines_0", "color")
        assert "legend_style_mismatch" not in _el(m, B)
    # 改 Catalyst 的颜色，已跟随 Blank 的那项不动
    both = follow + [{"gid": "axes_0.lines_1", "prop": "color", "value": "#00aa00"}]
    _hot, cold2 = _two_renders(tmp_path, RESTYLED, both)
    assert _field(cold2, B, "handle_color") == _field(cold, B, "handle_color")


@needs_worker
def test_link_changes_after_rebind_lists_the_right_legend_rows(tmp_path):
    """联动（ADR 0219 §五，`changeplan.link_changes` 按 `binding == custom` 列图例示意）：改绑后 Blank 是 custom、来源 = Blank 曲线。
    改 Blank 曲线颜色：示意（红）与曲线（蓝）此刻不同 → 不列（对：本来就不一致的不替作者统一）；改 Catalyst：不再牵动 Blank。
    示意与曲线一致的正常图：改 Blank 曲线时示意是 follow_source，自己会跟，不列。"""
    from tavotto.engine import changeplan as cp

    m = _manifest(tmp_path, RESTYLED)
    assert _field(m, B, "binding") == "custom"

    def links(gid, value):
        p = {
            "groups": [
                {"comment_id": "c1", "changes": [{"gid": gid, "prop": "color", "value": value}]}
            ],
            "unhandled": [],
        }
        out = cp.link_changes(p, m)
        return [(c["gid"], c["prop"]) for g in out["groups"] for c in g["changes"] if "link" in c]

    assert links("axes_0.lines_0", "#00aa00") == []
    cat = links("axes_0.lines_1", "#00aa00")
    assert (B, "handle_color") not in cat
    assert all(g != B for g, _ in cat)
    normal = _manifest(tmp_path, BASE + "    ax.legend()\n" + TAIL)
    p = {
        "groups": [
            {
                "comment_id": "c1",
                "changes": [{"gid": "axes_0.lines_0", "prop": "color", "value": "#00aa00"}],
            }
        ],
        "unhandled": [],
    }
    out = cp.link_changes(p, normal)
    assert [c for g in out["groups"] for c in g["changes"] if "link" in c] == []
