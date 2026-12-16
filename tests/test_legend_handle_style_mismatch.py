"""代理图例句柄（`plt.Line2D` 示意）与它按文字唯一对上的线不一致（`legend-handle-style-mismatch`，ADR 0219 修订 2026-12-14）
及「改系列样式图内改不全 → 整条意见改走脚本」（`changeplan.route_partial_series`）。

真机验收（#2890）那张图的形态：点层（散点）+ 线层（`line | 分组`）+ 脚本自己画的 `plt.Line2D` 代理图例。
每个「不报 / 不改走」的用例都配一个「报 / 改走」的对照。
"""

from __future__ import annotations

import pytest

from tavotto.engine import changeplan, pool, preflight, profiles

RULE = "legend-handle-style-mismatch"

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

XS = [0, 1, 2, 3]
YS = [1, 2, 3, 4]


def panel(ax, title, handle_color, handle_style, *, twin_line=False, points=True):
    ax.set_title(title)
    if points:
        ax.scatter(XS, YS, s=9, color="#1f77b4", label="points | treated")
    ax.plot(XS, YS, color="#1f77b4", linestyle="-", label="line | treated")
    if twin_line:
        ax.plot(XS, [y + 1 for y in YS], color="#1f77b4", linestyle="-", label="line | treated")
    ax.legend(handles=[Line2D([], [], color=handle_color, linestyle=handle_style, label="treated")])


def main():
    fig, axes = plt.subplots(1, 4, figsize=(8, 2.4))
    panel(axes[0], "mismatch", "#d62728", "--")  # 颜色和线型都不一致
    panel(axes[1], "same", "#1f77b4", "-")  # 一致
    panel(axes[2], "ambiguous", "#d62728", "--", twin_line=True)  # 文字对上两条线
    panel(axes[3], "bare", "#d62728", "--", points=False)  # 没有点层，只有线 + 代理图例
    fig.savefig("Cases.pdf")
"""


def _render(tmp_path):
    (tmp_path / "cases.py").write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot("cases.py", str(tmp_path), "main")
    try:
        w.ensure_built()
        return w, w.override("Cases", [])["manifest"]
    except BaseException:
        pool.discard(w)
        raise


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    w, man = _render(tmp_path_factory.mktemp("lhsm"))
    yield w, man
    pool.discard(w)


def _titles(man):
    out = {}
    for e in man["elements"]:
        if e["role"] == "title" and e["gid"].endswith(".title"):
            text = next((f["value"] for f in e["editable"] if f["prop"] == "text"), "")
            out[e["gid"].split(".", 1)[0]] = text
    return out


def _by_panel(man):
    titles = _titles(man)
    out: dict[str, dict] = {}
    for e in man["elements"]:
        t = titles.get(e["gid"].split(".", 1)[0], "")
        slot = out.setdefault(t, {"legend": [], "lines": [], "points": []})
        if e["role"] == "legend_text" and e.get("legend_entry"):
            slot["legend"].append(e)
        elif e["role"] == "line":
            slot["lines"].append(e)
        elif e["role"] == "scatter":
            slot["points"].append(e)
    return out


@needs_worker
def test_real_worker_facts_for_proxy_legend(cases):
    _w, man = cases
    by = _by_panel(man)
    (bad,) = by["mismatch"]["legend"]
    (line,) = by["mismatch"]["lines"]
    assert bad["legend_proxy_source"] == line["gid"]
    assert [d["prop"] for d in bad["legend_proxy_mismatch"]] == ["color", "linestyle"]
    assert "legend_style_source" not in bad  # 代理句柄：来源没确证，不走 legend-style-mismatch
    (ok,) = by["same"]["legend"]
    assert ok["legend_proxy_source"]  # 唯一对上，但样式一致
    assert "legend_proxy_mismatch" not in ok
    (amb,) = by["ambiguous"]["legend"]  # 文字对上两条线：宁可不说
    assert "legend_proxy_source" not in amb and "legend_proxy_mismatch" not in amb


@needs_worker
def test_real_worker_same_label_parts(cases):
    _w, man = cases
    by = _by_panel(man)
    (line,) = by["mismatch"]["lines"]
    (pts,) = by["mismatch"]["points"]
    assert line["same_label_gids"] == [pts["gid"]]
    assert pts["same_label_gids"] == [line["gid"]]
    (bare,) = by["bare"]["lines"]
    assert "same_label_gids" not in bare  # 没有别的部件时缺席


def _spec(manifest):
    rect = [0, 0, 80.0, 60.0]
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
        "page": {"w_mm": 80.0, "h_mm": 60.0, "margin_mm": 0.0},
        "panels": [panel],
        "texts": [],
        "objects": [{"id": "p1", "type": "panel", "rect_mm": rect, "hidden": False}],
    }


def _hits(man, profile_id="lab-publication-v1"):
    return [i for i in preflight.run(_spec(man), profiles.load(profile_id)) if i["id"] == RULE]


@needs_worker
def test_real_worker_preflight_reports_only_the_unique_mismatch(cases):
    _w, man = cases
    by = _by_panel(man)
    want = sorted([by["mismatch"]["legend"][0]["gid"], by["bare"]["legend"][0]["gid"]])
    for pid in ("lab-publication-v1", "journal-base-v1", "free-form-v1"):
        (hit,) = _hits(man, pid)
        assert hit["severity"] == "warn", pid
        assert sorted(hit["gids"]) == want or len(_hits(man, pid)) == 1
    hits = _hits(man)
    got = sorted(g for h in hits for g in h["gids"])
    assert got == want
    assert all(h["message"]["key"] == "legendStyleMismatchMany" for h in hits)


def test_rule_is_warn_in_all_profiles_and_never_blocks():
    assert RULE in preflight.NON_BLOCKING_RULES
    for pid in ("lab-publication-v1", "journal-base-v1", "free-form-v1"):
        assert profiles.severity_of(profiles.load(pid), RULE) == "warn", pid


def _legend(props, *, source="axes_0.lines_1", verified=None):
    el = {
        "gid": "axes_0.legend.texts_0",
        "role": "legend_text",
        "label": "图例项 “treated”",
        "editable": [{"prop": "text", "type": "text", "value": "treated"}],
        "legend_entry": {"index": 0},
    }
    if source:
        el["legend_proxy_source"] = source
    if props:
        el["legend_proxy_mismatch"] = [
            {"prop": p, "legend": "#d62728", "source": "#1f77b4"} for p in props
        ]
    if verified:
        el["legend_style_source"] = verified
    return el


def test_preflight_fact_table_report_vs_silence():
    # 报：唯一对上 + 颜色不一致
    (hit,) = _hits({"elements": [_legend(["color"])]})
    assert hit["text"] == "图例「treated」的线条颜色与曲线不一致"
    assert hit["detail"] == {"props": ["color"], "source_gid": "axes_0.lines_1"}
    # 不报：样式一致（worker 不给 mismatch）/ 对不上（没有 source）/ 线宽等不在闭集的 prop / 来源已确证（归另一条规则）
    assert _hits({"elements": [_legend([])]}) == []
    assert _hits({"elements": [_legend(["color"], source=None)]}) == []
    assert _hits({"elements": [_legend(["linewidth"])]}) == []
    assert _hits({"elements": [_legend(["color"], verified="axes_0.lines_1")]}) == []


def _manifest_for_plan(*, siblings=True, proxy=True):
    line = {
        "gid": "axes_0.lines_0",
        "role": "line",
        "label": "line",
        "editable": [
            {"prop": "color", "type": "color", "value": "#1f77b4"},
            {
                "prop": "linestyle",
                "type": "choice",
                "value": "-",
                "options": ["-", "--", ":", "-."],
            },
        ],
    }
    if siblings:
        line["same_label_gids"] = ["axes_0.collections_0"]
    els = [line]
    if siblings:
        els.append(
            {
                "gid": "axes_0.collections_0",
                "role": "scatter",
                "label": "points",
                "editable": [{"prop": "color", "type": "color", "value": "#1f77b4"}],
                "same_label_gids": ["axes_0.lines_0"],
            }
        )
    if proxy:
        els.append(
            {
                "gid": "axes_0.legend.texts_0",
                "role": "legend_text",
                "label": "图例项",
                "editable": [
                    {"prop": "handle_color", "type": "color", "value": "#1f77b4"},
                    {
                        "prop": "handle_linestyle",
                        "type": "choice",
                        "value": "-",
                        "options": ["-", "--"],
                    },
                ],
                "legend_entry": {"index": 0},
                "legend_proxy_source": "axes_0.lines_0",
            }
        )
    return {"elements": els}


def _proposal(*changes):
    return {
        "groups": [
            {
                "comment_id": "a1",
                "changes": [{"gid": g, "prop": p, "value": v} for g, p, v in changes],
            }
        ],
        "unhandled": [],
    }


GREY = "#808080"


def test_line_only_change_is_routed_to_script_when_parts_would_be_left_behind():
    out = changeplan.route_partial_series(
        _proposal(("axes_0.lines_0", "color", GREY), ("axes_0.lines_0", "linestyle", "--")),
        _manifest_for_plan(),
    )
    assert out["groups"] == []
    assert out["unhandled"] == [
        {"comment_id": "a1", "reason": "needs_script", "note": "partial_series"}
    ]


def test_change_that_covers_points_and_proxy_handle_stays_in_figure():
    prop = _proposal(
        ("axes_0.lines_0", "color", GREY),
        ("axes_0.collections_0", "color", GREY),
        ("axes_0.legend.texts_0", "handle_color", GREY),
    )
    assert changeplan.route_partial_series(prop, _manifest_for_plan()) is prop


def test_only_proxy_missing_or_only_points_missing_still_routes():
    covers_handle = _proposal(
        ("axes_0.lines_0", "color", GREY), ("axes_0.legend.texts_0", "handle_color", GREY)
    )
    assert changeplan.route_partial_series(covers_handle, _manifest_for_plan())["groups"] == []
    covers_points = _proposal(
        ("axes_0.lines_0", "color", GREY), ("axes_0.collections_0", "color", GREY)
    )
    assert changeplan.route_partial_series(covers_points, _manifest_for_plan())["groups"] == []


def test_plain_series_without_parts_or_proxy_is_untouched():
    prop = _proposal(("axes_0.lines_0", "color", GREY))
    assert (
        changeplan.route_partial_series(prop, _manifest_for_plan(siblings=False, proxy=False))
        is prop
    )


def test_unrelated_props_are_untouched():
    man = _manifest_for_plan()
    man["elements"][0]["editable"].append({"prop": "linewidth", "type": "number", "value": 1.0})
    prop = _proposal(("axes_0.lines_0", "linewidth", 2.0))
    assert changeplan.route_partial_series(prop, man) is prop


def _two_series_manifest():
    """A（线 + 点层）与 B（线 + 未被覆盖的代理图例示意）。"""
    el = lambda gid, role, label, sib=None: {  # noqa: E731
        "gid": gid,
        "role": role,
        "label": label,
        "editable": [{"prop": "color", "type": "color", "value": "#1f77b4"}],
        **({"same_label_gids": sib} if sib else {}),
    }
    return {
        "elements": [
            el("axes_0.lines_0", "line", "A", ["axes_0.collections_0"]),
            el("axes_0.collections_0", "scatter", "A", ["axes_0.lines_0"]),
            el("axes_0.lines_1", "line", "B"),
            {
                "gid": "axes_0.legend.texts_0",
                "role": "legend_text",
                "label": "B",
                "editable": [{"prop": "handle_color", "type": "color", "value": "#1f77b4"}],
                "legend_proxy_source": "axes_0.lines_1",
            },
        ]
    }


def test_removing_a_partial_group_also_removes_groups_that_relied_on_it():
    # C1 只改 A 的线，靠 C2 顺带改了 A 的点层才算齐；C2 因 B 的示意线没改被转去脚本 → C1 也必须跟着转
    prop = {
        "groups": [
            {
                "comment_id": "c1",
                "changes": [{"gid": "axes_0.lines_0", "prop": "color", "value": GREY}],
            },
            {
                "comment_id": "c2",
                "changes": [
                    {"gid": "axes_0.collections_0", "prop": "color", "value": GREY},
                    {"gid": "axes_0.lines_1", "prop": "color", "value": GREY},
                ],
            },
        ],
        "unhandled": [],
    }
    out = changeplan.route_partial_series(prop, _two_series_manifest())
    assert out["groups"] == []
    assert {u["comment_id"] for u in out["unhandled"]} == {"c1", "c2"}
    assert all(u["note"] == "partial_series" for u in out["unhandled"])


def _linked_proposal(certain):
    return {
        "groups": [
            {
                "comment_id": "a1",
                "changes": [
                    {"gid": "axes_0.lines_0", "prop": "color", "value": GREY},
                    {"gid": "axes_0.collections_0", "prop": "color", "value": GREY},
                    {
                        "gid": "axes_1.lines_0",
                        "prop": "color",
                        "value": GREY,
                        "link": {
                            "from": "axes_0.lines_0",
                            "prop": "color",
                            "via": "same_name",
                            "certain": certain,
                        },
                    },
                ],
            }
        ],
        "unhandled": [],
    }


def _linked_manifest():
    man = _manifest_for_plan(proxy=False)
    man["elements"].append(
        {
            "gid": "axes_1.lines_0",
            "role": "line",
            "label": "line",
            "editable": [{"prop": "color", "type": "color", "value": "#1f77b4"}],
            "same_label_gids": ["axes_1.collections_0"],
        }
    )
    man["elements"].append(
        {
            "gid": "axes_1.collections_0",
            "role": "scatter",
            "label": "points",
            "editable": [{"prop": "color", "type": "color", "value": "#1f77b4"}],
            "same_label_gids": ["axes_1.lines_0"],
        }
    )
    return man


def test_default_off_inferred_link_row_is_not_mandatory_coverage():
    prop = _linked_proposal(certain=False)
    assert changeplan.route_partial_series(prop, _linked_manifest()) is prop


def test_certain_link_row_still_counts_as_required():
    out = changeplan.route_partial_series(_linked_proposal(certain=True), _linked_manifest())
    assert out["groups"] == []
