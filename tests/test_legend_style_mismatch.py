"""图例示意与它代表的曲线 / 柱样式不一致（`legend-style-mismatch`）：真 worker 的只读事实 + 预检 + 改图助手的事实。

事实 `legend_style_mismatch` 只在图例项元素上、**来源确证**（ADR 0219：创建图例时这一项实际传入的就是同一面板里
那条已画系列，worker 写 `legend_style_source`）、认得准、确实不一致时出现（产生者只有
`engine/legendmodel.legend_style_mismatch`）；预检两侧与改图助手的「图上的事实」都只读它。0034 的
`legend_entry.source_gid` / `follow_source` 是编辑绑定（可能按样式指纹、标签或位置猜），不是来源证据。
每个「不报」的用例都配一个「报」的对照，用例才有鉴别力。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tavotto.engine import changeplan, figure_facts, normalize, pool, preflight, profiles

ROOT = Path(__file__).resolve().parent.parent
RULE = "legend-style-mismatch"
REAL_SNAPSHOT = ROOT / "tests" / "golden" / "legend_style_mismatch_real.json"
PROFILES = ("lab-publication-v1", "journal-base-v1", "free-form-v1")

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)


# ------------------------------ 不需要 worker ------------------------------
def test_rule_is_registered_as_warn_in_all_three_severity_tables():
    raw = json.loads((ROOT / "src/tavotto/profiles/publication.json").read_text(encoding="utf-8"))
    tables = {pid: p.get("severity") or {} for pid, p in raw["profiles"].items()}
    for pid in PROFILES:
        assert tables[pid].get(RULE) == "warn", pid
        assert profiles.severity_of(profiles.load(pid), RULE) == "warn", pid


def test_rule_never_blocks_a_transaction():
    """改曲线是用户要的 / 规范要的，图例项不跟随而没跟上不该挡掉那一处改动。"""
    assert RULE in preflight.NON_BLOCKING_RULES
    issue = {"id": RULE, "severity": "error", "gids": ["axes_0.legend.texts_0"]}
    assert normalize._blocks(issue, {}) is False  # noqa: SLF001


def _entry(diffs, *, text="Blank", source="axes_0.lines_1", visible=True, gid=None, guessed=None):
    """`source` = worker 确证的来源（`legend_style_source`）；`guessed` = 0034 的编辑绑定（缺省同 `source`）。"""
    guessed = source if guessed is None else guessed
    el = {
        "gid": gid or "axes_0.legend.texts_1",
        "role": "legend_text",
        "label": f"图例项 “{text}”",
        "editable": [
            {"prop": "text", "type": "text", "value": text},
            {"prop": "visible", "type": "bool", "value": visible},
        ],
        "legend_entry": {"index": 1, **({"source_gid": guessed} if guessed else {})},
    }
    if diffs is not None:
        el["legend_style_mismatch"] = diffs
        if source:
            el["legend_style_source"] = source
    return el


def _spec(manifest):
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


def _hits(manifest, profile_id="lab-publication-v1"):
    return [i for i in preflight.run(_spec(manifest), profiles.load(profile_id)) if i["id"] == RULE]


FACE = {"prop": "markerfacecolor", "legend": "#9467bd", "source": "#ff7f0e"}


def test_preflight_reads_the_fact_and_says_which_entry_and_what():
    man = {"elements": [_entry([FACE])]}
    (hit,) = _hits(man)
    assert hit["severity"] == "warn"
    assert hit["gids"] == ["axes_0.legend.texts_1"] and hit["object_ids"] == ["p1"]
    assert hit["message"] == {"key": "legendStyleMismatchMarkerColor", "params": {"label": "Blank"}}
    assert hit["text"] == "图例「Blank」的标记颜色与曲线不一致"
    assert hit["detail"] == {"props": ["markerfacecolor"], "source_gid": "axes_0.lines_1"}


@pytest.mark.parametrize(
    ("props", "key"),
    [
        (["color"], "legendStyleMismatchColor"),
        (["linestyle"], "legendStyleMismatchLinestyle"),
        (["linewidth"], "legendStyleMismatchLinewidth"),
        (["marker"], "legendStyleMismatchMarker"),
        (["markerfacecolor", "markeredgecolor"], "legendStyleMismatchMarkerColor"),
        (["facecolor"], "legendStyleMismatchFill"),
        (["color", "marker"], "legendStyleMismatchMany"),
    ],
)
def test_message_key_per_kind_of_difference(props, key):
    diffs = [{"prop": p, "legend": "a", "source": "b"} for p in props]
    (hit,) = _hits({"elements": [_entry(diffs)]})
    assert hit["message"]["key"] == key


@pytest.mark.parametrize(
    "el",
    [
        _entry(None),  # 没有事实 = 一致 / 判不了
        _entry([FACE], source=None),  # 没有对应关系
        # 只有 0034 猜的绑定、来源没确证（独立设计的代理图例按标签 / 长相对上了曲线）：不报
        _entry([FACE], source=None, guessed="axes_0.lines_1"),
        _entry([FACE], visible=False),  # 条目藏起来了
        _entry([{"prop": "zorder", "legend": 1, "source": 2}]),  # 不认得的属性
        _entry("garbage"),
    ],
)
def test_preflight_stays_quiet_without_a_usable_fact(el):
    assert _hits({"elements": [el]}) == []


def test_change_verification_does_not_count_it_as_a_new_problem():
    """改图验收（`figureverify._issue_keys`）不把它算进「这次新增的问题」，问题面板照报。"""
    from tavotto.engine import figureverify

    man = {"size_mm": [80.0, 60.0], "elements": [_entry([FACE])]}
    prof = profiles.load("lab-publication-v1")
    assert len(_hits(man)) == 1
    assert not any(k[0] == RULE for k in figureverify._issue_keys(man, prof))  # noqa: SLF001


def test_hidden_legend_is_not_reported():
    leg = {
        "gid": "axes_0.legend",
        "role": "legend",
        "editable": [{"prop": "visible", "type": "bool", "value": False}],
    }
    assert _hits({"elements": [leg, _entry([FACE])]}) == []
    leg["editable"][0]["value"] = True
    assert len(_hits({"elements": [leg, _entry([FACE])]})) == 1


def test_figure_facts_list_the_mismatch_first_with_the_fix():
    fixable = {**FACE, "fix": {"prop": "binding", "value": "follow_source"}}
    stuck = {"prop": "markerfacecolor", "legend": "#9467bd", "source": "#2ca02c"}
    color = {
        "prop": "color",
        "legend": "#ff7f0e",
        "source": "#2ca02c",
        "fix": {"prop": "handle_color", "value": "#2ca02c"},
    }
    man = {
        "elements": [
            _entry([fixable]),
            _entry(
                [color, stuck],
                text="Catalyst",
                gid="axes_0.legend.texts_0",
                source="axes_0.lines_0",
            ),
        ]
    }
    lines = figure_facts.figure_facts(man)
    assert lines[0] == (
        "图例项「Blank」（axes_0.legend.texts_1）与它代表的 axes_0.lines_1 样式不一致："
        "标记填充色 图例 #9467bd / 曲线 #ff7f0e。改法：axes_0.legend.texts_1 的 binding 设为 follow_source"
    )
    assert lines[1] == (
        "图例项「Catalyst」（axes_0.legend.texts_0）与它代表的 axes_0.lines_0 样式不一致："
        "线色 图例 #ff7f0e / 曲线 #2ca02c；标记填充色 图例 #9467bd / 曲线 #2ca02c。"
        "改法：axes_0.legend.texts_0 的 handle_color 设为 #2ca02c，标记填充色在图内改不了（要回脚本改句柄）"
    )
    assert figure_facts.figure_facts({"elements": [_entry(None)]}) == []
    # 来源没确证（只有 0034 猜的 `source_gid`）：事实里一个字不提，也不给改法
    unverified = _entry([fixable], source=None, guessed="axes_0.lines_1")
    assert figure_facts.legend_mismatch_facts({"elements": [unverified]}) == []
    # 说的「它代表的」是确证的那条，不是 0034 猜的那条
    other = _entry([color], source="axes_0.lines_0", guessed="axes_0.lines_1")
    (line,) = figure_facts.legend_mismatch_facts({"elements": [other]})
    assert "它代表的 axes_0.lines_0 " in line and "axes_0.lines_1" not in line


def test_mismatch_fact_survives_the_line_cap_on_a_busy_figure():
    """多系列图上事实很多：不一致排在最前，不被 `MAX_LINES` 截掉。"""
    axes = [
        {
            "gid": f"axes_{i}",
            "role": "axes",
            "label": f"子图 {i}",
            "bbox": [0.1 + 0.2 * (i % 4), 0.1 + 0.2 * (i // 4), 0.15, 0.15],
            "editable": [{"prop": "position", "type": "rect", "value": [0, 0, 1, 1]}],
        }
        for i in range(12)
    ]
    notes = [
        {
            "gid": f"axes_{i}.texts_{k}",
            "role": "text",
            "label": f"注 {k}",
            "bbox": [0.12 + 0.2 * (i % 4), 0.12 + 0.2 * (i // 4), 0.01, 0.01],
            "editable": [],
        }
        for i in range(12)
        for k in range(6)
    ]
    lines = figure_facts.figure_facts({"elements": [*axes, *notes, _entry([FACE])]})
    assert len(lines) == figure_facts.MAX_LINES
    assert any("图例项「Blank」" in ln for ln in lines)


def test_facts_reach_the_change_plan_prompt_with_the_rule():
    facts = figure_facts.figure_facts({"elements": [_entry([FACE])]})
    for source in ("assistant", "review"):
        system, user = changeplan.build_review_prompt(
            [{"id": "a1", "anchor": {"kind": "overall"}, "text": "有什么问题"}],
            [],
            source=source,
            facts=facts,
        )
        assert "图例项「Blank」" in user and "<figure_facts>" in user
        assert "样式不一致" in system and "不动曲线" in system
        # 什么时候主动提只在助手提示里（审阅提示没有 reply / 待办）
        assert ("图例与曲线对不上要主动说" in system) == (source == "assistant")
        # 事实没列的图例项不当成错、不建议跟随（独立设计的图例，ADR 0219）
        assert "图例与曲线是否不一致只按这条事实说" in system and "不要建议它跟随曲线" in system


# ------------------------------ 真 worker ------------------------------
CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D


def main():
    t = np.linspace(0, 60, 30)
    fig, axs = plt.subplots(4, 4, figsize=(12, 10), dpi=50)
    a = iter(axs.ravel())

    def nxt(title):
        ax = next(a)
        ax.set_title(title)
        return ax

    # 一致：默认图例
    ax = nxt("same")
    ax.plot(t, t, color="#1f77b4", label="A")
    ax.plot(t, t / 2, color="#ff7f0e", ls="--", marker="s", label="B")
    ax.legend()

    # 标记填充色：作者单独改了图例句柄
    ax = nxt("face")
    ax.plot(t, t, color="#ff7f0e", marker="s", label="B")
    ax.legend().legend_handles[0].set_markerfacecolor("#9467bd")

    # 线色
    ax = nxt("color")
    ax.plot(t, t, color="#ff7f0e", label="B")
    ax.legend().legend_handles[0].set_color("#9467bd")

    # 标记形状：真来源（图例按曲线建），作者事后改了图例句柄的形状
    ax = nxt("marker")
    ax.plot(t, t, color="#2ca02c", marker="s", label="C")
    ax.legend().legend_handles[0].set_marker("o")

    # 线型
    ax = nxt("linestyle")
    ax.plot(t, t, color="#2ca02c", ls="--", label="D")
    ax.legend().legend_handles[0].set_linestyle("-")

    # 线宽：差得少不报（1.0 vs 1.2），差得多报（1.0 vs 2.5）
    ax = nxt("linewidth")
    ax.plot(t, t, color="#2ca02c", lw=1.0, label="thin")
    ax.plot(t, t / 2, color="#d62728", lw=1.0, label="thick")
    leg = ax.legend()
    leg.legend_handles[0].set_linewidth(1.2)
    leg.legend_handles[1].set_linewidth(2.5)

    # 'none' / 不可见：曲线空心标记 + 图例实心；图例只画标记、曲线有线（只一边画的不比）
    ax = nxt("none")
    ax.plot(t, t, color="#1f77b4", marker="o", mfc="none", label="hollow")
    ax.plot(t, t / 2, color="#ff7f0e", marker="s", label="nolines")
    leg = ax.legend()
    leg.legend_handles[0].set_markerfacecolor("#d62728")
    leg.legend_handles[1].set_linestyle("None")

    # 代理句柄（没加进坐标轴的 `Line2D([], [])`）：与曲线同名、形状 / 线型 / 线宽不同——来源没确证，一律不报
    # （上面三格的真来源对照会报）
    ax = nxt("proxy")
    ax.plot(t, t, color="#2ca02c", marker="s", label="C")
    ax.plot(t, t / 2, color="#2ca02c", ls="--", label="D")
    ax.plot(t, t / 3, color="#d62728", lw=1.0, label="thick")
    ax.legend(handles=[
        Line2D([], [], color="#2ca02c", marker="o", label="C"),
        Line2D([], [], color="#2ca02c", ls="-", label="D"),
        Line2D([], [], color="#d62728", lw=2.5, label="thick"),
    ])

    # 看不见的曲线
    ax = nxt("hidden")
    ln, = ax.plot(t, t, color="#ff7f0e", label="gone")
    ax.legend().legend_handles[0].set_color("#9467bd")
    ln.set_visible(False)

    # 找不到对应关系：代理句柄的名字和样式都对不上任何曲线
    ax = nxt("nosource")
    ax.plot(t, t, color="#ff7f0e", label="real")
    ax.legend(handles=[Line2D([], [], color="#9467bd", label="other")])

    # 误差棒 / 填充带：句柄认不准，改了图例颜色也不报
    ax = nxt("errorbar")
    ax.errorbar(t[:5], t[:5], yerr=1, color="#ff7f0e", label="eb")
    ax.fill_between(t, t, t + 5, color="#1f77b4", alpha=0.3, label="band")
    leg = ax.legend()
    for h in leg.legend_handles:
        try:
            h.set_color("#9467bd")
        except Exception:
            pass

    # 柱：图例色块的面色
    ax = nxt("bars")
    ax.bar([0, 1, 2], [1, 2, 3], color="#ff7f0e", label="bars")
    ax.legend().legend_handles[0].set_facecolor("#9467bd")

    # 隐藏的图例
    ax = nxt("hiddenlegend")
    ax.plot(t, t, color="#ff7f0e", label="B")
    leg = ax.legend()
    leg.legend_handles[0].set_color("#9467bd")
    leg.set_visible(False)

    fig.savefig("Cases.pdf")


if __name__ == "__main__":
    main()
"""


def _render(tmp: Path, source: str, stem: str):
    (tmp / "cases.py").write_text(source, encoding="utf-8")
    w = pool.one_shot("cases.py", str(tmp), "main")
    try:
        w.ensure_built()
        return w, w.override(stem, [])["manifest"]
    except BaseException:
        pool.discard(w)
        raise


def _by_title(manifest) -> dict[str, list[dict]]:
    """子图标题 → 该子图里的图例项元素（按 gid 排序）。"""
    titles = {}
    for e in manifest["elements"]:
        if e["role"] == "title" and e["gid"].endswith(".title"):
            text = next((f["value"] for f in e["editable"] if f["prop"] == "text"), "")
            titles[e["gid"].split(".", 1)[0]] = text
    out: dict[str, list[dict]] = {}
    for e in manifest["elements"]:
        if e["role"] == "legend_text" and e.get("legend_entry"):
            out.setdefault(titles.get(e["gid"].split(".", 1)[0], ""), []).append(e)
    return {k: sorted(v, key=lambda e: e["gid"]) for k, v in out.items()}


def _props(e):
    return [d["prop"] for d in e.get("legend_style_mismatch") or []]


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    w, man = _render(tmp_path_factory.mktemp("lsm"), CASES, "Cases")
    yield w, man
    pool.discard(w)


@needs_worker
def test_real_worker_facts_per_case(cases):
    _w, man = cases
    by = _by_title(man)
    assert [_props(e) for e in by["same"]] == [[], []]
    (face,) = by["face"]
    assert face["legend_style_mismatch"] == [
        {
            "prop": "markerfacecolor",
            "legend": "#9467bd",
            "source": "#ff7f0e",
            "fix": {"prop": "binding", "value": "follow_source"},
        }
    ]
    assert _props(by["color"][0]) == ["color"]
    assert _props(by["marker"][0]) == ["marker"]
    assert _props(by["linestyle"][0]) == ["linestyle"]
    thin, thick = by["linewidth"]
    assert _props(thin) == [] and _props(thick) == ["linewidth"]
    assert [_props(e) for e in by["none"]] == [[], []]
    # 代理句柄：0034 照旧按标签绑上了曲线（编辑行为不变），但来源没确证 → 不报
    assert all(e["legend_entry"].get("source_gid") for e in by["proxy"])
    assert [_props(e) for e in by["proxy"]] == [[], [], []]
    assert all("legend_style_source" not in e for e in by["proxy"])
    assert [_props(e) for e in by.get("hidden", [])] == [[] for _ in by.get("hidden", [])]
    assert all("source_gid" not in e["legend_entry"] for e in by["nosource"])
    assert [_props(e) for e in by["errorbar"]] == [[] for _ in by["errorbar"]]
    assert _props(by["bars"][0]) == ["facecolor"]
    assert [_props(e) for e in by["hiddenlegend"]] == [[]]
    # 报的每一项都写了确证来源，且就是同一子图里它代表的那条
    for items in by.values():
        for e in items:
            if "legend_style_mismatch" in e:
                assert e["legend_style_source"].split(".", 1)[0] == e["gid"].split(".", 1)[0]


@needs_worker
def test_real_worker_preflight_reports_exactly_the_mismatched_entries(cases):
    _w, man = cases
    by = _by_title(man)
    want = sorted(
        e["gid"] for t in ("face", "color", "marker", "linestyle", "bars") for e in by[t]
    ) + [by["linewidth"][1]["gid"]]
    for pid in PROFILES:
        (hit,) = _hits(man, pid)
        assert sorted(hit["gids"]) == sorted(want), pid


def _snapshot(manifest) -> dict:
    """前端消费的真 worker 快照：图例与图例项元素只留规则读的那几格（`visible` / `text` 的 prop / value、
    `legend_entry`、`legend_style_mismatch`、`legend_style_source`）。"""
    keep = {"visible", "text"}
    els = []
    for e in manifest["elements"]:
        if e["role"] not in ("legend", "legend_text") or (
            e["role"] == "legend_text" and not e.get("legend_entry")
        ):
            continue
        out = {
            "gid": e["gid"],
            "role": e["role"],
            "label": e["label"],
            "editable": [
                {"prop": f["prop"], "value": f["value"]}
                for f in e["editable"]
                if f.get("prop") in keep
            ],
        }
        for key in ("legend_entry", "legend_style_mismatch", "legend_style_source"):
            if key in e:
                out[key] = e[key]
        els.append(out)
    (hit,) = _hits(manifest)
    return {
        "comment": "真 worker 渲染 tests/test_legend_style_mismatch.py 的 CASES 得到的图例 / 图例项元素"
        "（只留 gid / role / label、visible 与 text 两格 editable、legend_entry、legend_style_mismatch、legend_style_source）。"
        "pytest 重渲染逐字比对；web/src/lib/preflight.legendStyle.test.ts 消费它。",
        "elements": els,
        "expected": {
            "gids": sorted(hit["gids"]),
            "message": hit["message"],
            "detail": hit["detail"],
        },
    }


@needs_worker
def test_real_snapshot_for_the_frontend_is_what_the_worker_emits(cases):
    """`legend_style_mismatch_real.json` 不许手改：`PYTHONPATH=$PWD/src python tests/test_legend_style_mismatch.py --write`。"""
    assert json.loads(REAL_SNAPSHOT.read_text(encoding="utf-8")) == _snapshot(cases[1])


@needs_worker
def test_fixes_named_in_the_fact_actually_clear_it(tmp_path):
    """事实里写的「改法」重渲染后真的清掉；写不出改法的（显式另一种标记填充色 + 已有 handle_* override）只报不修。"""
    src = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    t = np.linspace(0, 60, 60)  # 60 个点 = 密集曲线（改图助手不许给它加标记，但已有的标记可换）
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot(t, t, color="#1f77b4", label="Catalyst")
    ax.plot(t, t / 2, color="#ff7f0e", ls="--", marker="s", label="Blank")
    ax.legend().legend_handles[1].set_markerfacecolor("#9467bd")
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""
    w, man = _render(tmp_path, src, "Fig")
    entry = "axes_0.legend.texts_1"

    seen: dict = {}

    def facts(patches):
        m = w.override("Fig", patches)["manifest"]
        seen["manifest"] = m
        return next(e for e in m["elements"] if e["gid"] == entry).get("legend_style_mismatch")

    def model_takes(fixes):
        """事实里的改法原样交给改图助手的校验：元素表里有这条属性、值合选项，进 `groups` 不进 `unhandled`。"""
        man = seen["manifest"]
        table = {e["gid"]: e for e in changeplan.element_table(man, focus_gids=[entry])}
        for fx in fixes:
            row = next(r for r in table[entry]["props"] if r["prop"] == fx["prop"])
            assert "options" not in row or fx["value"] in row["options"], (fx, row)
        changes = [{"gid": entry, **fx} for fx in fixes]
        out = changeplan.validate_proposal(
            {
                "groups": [{"comment_id": "a1", "changes": changes}],
                "unhandled": [],
                "intent": "edit",
            },
            man,
            comment_ids={"a1"},
            advice=True,
        )
        assert out["unhandled"] == [], out
        assert out["groups"] == [{"comment_id": "a1", "changes": changes}]

    # 顺序有讲究：先跟随、再撤掉跟随并写 handle_* 的热会话里，示意线留着跟随时的标记色（引擎既有的热态问题，
    # 不是这条检查的事），所以「恢复跟随」放在最后验
    try:
        (d,) = facts([])
        assert d["fix"] == {"prop": "binding", "value": "follow_source"}
        model_takes([d["fix"]])
        # 只改一条跟随中的曲线：图例跟着变，另一项照旧
        assert facts([{"gid": "axes_0.lines_0", "prop": "color", "value": "#2ca02c"}]) == [d]
        # 曲线改了色、图例项已有 handle_* override（不再跟随）：线色与描边改得掉，显式紫色的标记填充改不掉
        base = [
            {"gid": entry, "prop": "handle_marker", "value": "s"},
            {"gid": "axes_0.lines_1", "prop": "color", "value": "#2ca02c"},
        ]
        got = {x["prop"]: x.get("fix") for x in facts(base)}
        assert got == {
            "color": {"prop": "handle_color", "value": "#2ca02c"},
            "markerfacecolor": None,
            "markeredgecolor": {"prop": "handle_color", "value": "#2ca02c"},
        }
        facts(base)
        model_takes([{"prop": "handle_color", "value": "#2ca02c"}])
        # 用户把图例标记改成了圆（密集曲线已有方块标记）：改法 handle_marker = s，校验照收（只拦给密集曲线新加标记）
        (mk,) = facts([{"gid": entry, "prop": "handle_marker", "value": "o"}])
        assert mk["prop"] == "marker" and mk["fix"] == {"prop": "handle_marker", "value": "s"}
        model_takes([mk["fix"]])
        # 改回方块后形状对上了；剩下脚本原样的紫色填充，而这一项已有 handle_* override（不再能靠恢复跟随），只报不修
        (rest,) = facts([{"gid": entry, "prop": "handle_marker", "value": "s"}])
        assert rest["prop"] == "markerfacecolor" and "fix" not in rest
        left = facts([*base, {"gid": entry, "prop": "handle_color", "value": "#2ca02c"}])
        assert [x["prop"] for x in left] == ["markerfacecolor"] and "fix" not in left[0]
        assert facts([]) == [d]
        assert facts([{"gid": entry, **d["fix"]}]) is None
    finally:
        pool.discard(w)


#: ADR 0219「第 1 期验收：外观相同，不代表来源相同」三例 + 维护者真机那例（#2342 实测）：蓝色 Blank、红色 Catalyst
#: 两条线，标记都用 `o`；每个子图一种建图例的方法
ADR_CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D


def main():
    t = np.linspace(0, 10, 12)
    fig, axs = plt.subplots(1, 4, figsize=(12, 3))
    for ax, title in zip(axs, ("normal", "conflict", "proxy", "green")):
        ax.set_title(title)
        blank, = ax.plot(t, t, color="blue", marker="o", label="Blank")
        cat, = ax.plot(t, t / 2, color="red", marker="o", label="Catalyst")
        if title == "normal":
            ax.legend([blank, cat], ["Blank", "Catalyst"])
        elif title == "conflict":
            h = ax.legend([blank, cat], ["Blank", "Catalyst"]).legend_handles[0]
            h.set_color("red")
            h.set_markerfacecolor("red")
            h.set_markeredgecolor("red")
        elif title == "proxy":
            ax.legend([Line2D([], [], color="red", marker="o"), cat], ["Blank", "Catalyst"])
        else:
            ax.legend([Line2D([], [], color="green", marker="o"), cat], ["Blank", "Catalyst"])
    fig.savefig("Adr.pdf")


if __name__ == "__main__":
    main()
"""


def _el(manifest, gid):
    return next(e for e in manifest["elements"] if e["gid"] == gid)


def _value(el, prop):
    return next((f.get("value") for f in el["editable"] if f["prop"] == prop), None)


@needs_worker
def test_adr_0219_same_look_is_not_same_source(tmp_path):
    """只有创建图例时实际传入的 artist 就是同面板那条已画系列，才比、才报；代理句柄长相 / 标签再像也不算确证。"""
    w, man = _render(tmp_path, ADR_CASES, "Adr")
    try:
        by = _by_title(man)
        # 正常对照：实际配对核实了、样式一致 → 不报
        assert [_props(e) for e in by["normal"]] == [[], []]
        # 维护者那例（独立设计的绿色 Blank）与同外观代理（红色 `Line2D([], [])` 标签 Blank）：没有确证 → 不报、不给改法。
        # 0034 照旧按标签把绿色 Blank 绑上了蓝色 Blank 曲线（编辑行为不变），但那不是来源证据
        green = by["green"][0]
        assert green["legend_entry"]["source_gid"] == "axes_3.lines_0"
        for title in ("green", "proxy"):
            for e in by[title]:
                assert "legend_style_mismatch" not in e and "legend_style_source" not in e, title
        # 真来源、样式冲突：报 Blank 与**蓝色 Blank 曲线**不一致。0034 按指纹把它猜去了 Catalyst，确证高于猜测
        # （ADR 0219 §四 修订 2026-12-02）：编辑绑定改指确证的 Blank 曲线、默认 custom（外观不动）；
        # 绑定就是确证的那条且没有 handle_* override → 改法是 binding = follow_source
        blank, cat = by["conflict"]
        assert blank["legend_entry"]["source_gid"] == "axes_1.lines_0"
        assert blank["legend_entry"]["binding_default"] == "custom"
        assert blank["legend_style_source"] == "axes_1.lines_0"
        fix = {"prop": "binding", "value": "follow_source"}
        assert blank["legend_style_mismatch"] == [
            {"prop": "color", "legend": "#ff0000", "source": "#0000ff", "fix": fix},
            {"prop": "markerfacecolor", "legend": "#ff0000", "source": "#0000ff", "fix": fix},
            {"prop": "markeredgecolor", "legend": "#ff0000", "source": "#0000ff", "fix": fix},
        ]
        assert _props(cat) == []
        # 预检两边只报冲突那一项；助手事实只有那一行、说的是 Blank 曲线
        for pid in PROFILES:
            (hit,) = _hits(man, pid)
            assert hit["gids"] == [blank["gid"]], pid
            assert hit["detail"] == {
                "props": ["color", "markerfacecolor", "markeredgecolor"],
                "source_gid": "axes_1.lines_0",
            }
        (fact,) = figure_facts.legend_mismatch_facts(man)
        assert fact.startswith(
            "图例项「Blank」（axes_1.legend.texts_0）与它代表的 axes_1.lines_0 样式不一致"
        )
        assert "binding" in fact and "follow_source" in fact
        assert not any(
            "axes_2.legend" in ln or "axes_3.legend" in ln for ln in figure_facts.figure_facts(man)
        )

        # 改法经改图助手校验照收，写进去之后：冲突清掉、Blank 示意变蓝；Catalyst 项不动
        changes = [{"gid": blank["gid"], **fix}]
        out = changeplan.validate_proposal(
            {
                "groups": [{"comment_id": "a1", "changes": changes}],
                "unhandled": [],
                "intent": "edit",
            },
            man,
            comment_ids={"a1"},
            advice=True,
        )
        assert out["unhandled"] == [] and out["groups"] == [
            {"comment_id": "a1", "changes": changes}
        ]
        # 同时打一条会让图例整个重建的 override（列数）：重建传的是 0034 猜的源，不许被当成新的确证
        after = w.override("Adr", [*changes, {"gid": "axes_3.legend", "prop": "ncol", "value": 2}])[
            "manifest"
        ]
        fixed = _el(after, blank["gid"])
        assert "legend_style_mismatch" not in fixed
        assert _value(fixed, "handle_color") == "#0000ff"
        assert (
            _value(_el(after, cat["gid"]), "handle_color")
            == _value(cat, "handle_color")
            == "#ff0000"
        )
        # 维护者那例：重建之后仍不判错、绿色图例仍是绿色（没有任何修法被给出、被执行）
        g_after = _el(after, green["gid"])
        assert "legend_style_mismatch" not in g_after
        assert _value(g_after, "handle_color") == _value(green, "handle_color") == "#008000"
        assert [i for i in _hits(after) if i["gids"] != []] == []
    finally:
        pool.discard(w)


RENAMED = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    t = np.linspace(0, 10, 12)
    fig, ax = plt.subplots(figsize=(4, 3))
    line, = ax.plot(t, t, color="blue", lw=1.0, label="_hidden")
    ax.plot(t, t / 2, color="blue", lw=1.0, label="_other")  # 同长相的另一条：指纹并列、标签也对不上
    ax.legend([line], ["renamed"]).legend_handles[0].set_color("red")
    fig.savefig("Ren.pdf")


if __name__ == "__main__":
    main()
"""


@needs_worker
def test_verified_but_not_bound_by_0034_gets_a_handle_fix_that_clears_it(tmp_path):
    """确证了来源、0034 却没绑上（换了标签、长相被改）：确证来源补上编辑绑定（custom），改法是 `binding = follow_source`，校验照收，写入后清掉。"""
    w, man = _render(tmp_path, RENAMED, "Ren")
    try:
        el = _el(man, "axes_0.legend.texts_0")
        # 0034 没绑上，确证来源补上编辑绑定（ADR 0219 §四 修订 2026-12-02）
        assert el["legend_entry"]["source_gid"] == "axes_0.lines_0"
        assert el["legend_entry"]["binding_default"] == "custom"
        assert el["legend_style_source"] == "axes_0.lines_0"
        fix = {"prop": "binding", "value": "follow_source"}
        assert el["legend_style_mismatch"] == [
            {"prop": "color", "legend": "#ff0000", "source": "#0000ff", "fix": fix}
        ]
        changes = [{"gid": el["gid"], **fix}]
        out = changeplan.validate_proposal(
            {
                "groups": [{"comment_id": "a1", "changes": changes}],
                "unhandled": [],
                "intent": "edit",
            },
            man,
            comment_ids={"a1"},
            advice=True,
        )
        assert out["unhandled"] == [] and out["groups"] == [
            {"comment_id": "a1", "changes": changes}
        ]
        after = w.override("Ren", changes)["manifest"]
        assert "legend_style_mismatch" not in _el(after, el["gid"])
    finally:
        pool.discard(w)


FORGED = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D


def main():
    t = np.linspace(0, 10, 12)
    fig, axs = plt.subplots(1, 2, figsize=(8, 3))
    for ax, title in zip(axs, ("forged", "erased")):
        ax.set_title(title)
        blank, = ax.plot(t, t, color="blue", marker="o", label="Blank")
        cat, = ax.plot(t, t / 2, color="red", marker="o", label="Catalyst")
        if title == "forged":
            # 独立绿色代理做图例，再把同轴蓝线伪装成「创建时传入的句柄」
            leg = ax.legend([Line2D([], [], color="green", marker="o"), cat], ["Blank", "Catalyst"])
            leg._tavotto_legend_handles = (blank, cat)
        else:
            # 真来源（Blank 曲线）、图例项被改红；脚本把记录属性写成 None 想抹掉确证
            leg = ax.legend([blank, cat], ["Blank", "Catalyst"])
            leg.legend_handles[0].set_color("red")
            leg._tavotto_legend_handles = None
    fig.savefig("Forged.pdf")


if __name__ == "__main__":
    main()
"""


@needs_worker
def test_script_cannot_forge_or_erase_legend_source_proof(tmp_path):
    """脚本改写图例实例属性 `_tavotto_legend_handles`：伪造不能造出确证，写 None 也抹不掉真确证。"""
    w, man = _render(tmp_path, FORGED, "Forged")
    try:
        by = _by_title(man)
        forged = by["forged"][0]
        assert "legend_style_mismatch" not in forged and "legend_style_source" not in forged
        assert [i for i in _hits(man) if forged["gid"] in i["gids"]] == []
        erased = by["erased"][0]
        assert erased["legend_style_source"].startswith("axes_1.lines_")
        assert {m["prop"] for m in erased["legend_style_mismatch"]} >= {"color"}
    finally:
        pool.discard(w)


LEGEND_CAPTURE_PROBE = """
import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
import matplotlib.legend as mlegend
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.text import Text
import figcapture


def make():
    fig, ax = plt.subplots(figsize=(3, 2), dpi=60)
    a, = ax.plot([0, 1], [0, 1], label="a")
    b, = ax.plot([0, 1], [1, 0], label="b")
    proxy = Line2D([], [], color="g")
    junk = Text(0, 0, "x")  # matplotlib 不给它 handler：不进 legend_handles 也没有文字
    legs = {
        "auto": ax.legend(),
        "reverse": ax.legend([a, b], ["a", "b"], reverse=True),
        "iterator": ax.legend(iter([a, b]), iter(["a", "b"])),
        "array_labels": ax.legend([a, b], np.array(["a", "b"])),
        "explicit": ax.legend([proxy, junk, b], ["p", "j", "b"]),  # 最后建的这个是画出来的那个
    }
    leg = legs["explicit"]
    fig.canvas.draw()
    pixels = hashlib.sha256(bytes(fig.canvas.buffer_rgba())).hexdigest()
    names = {id(a): "a", id(b): "b", id(proxy): "proxy"}
    got = {}
    for k, lg in legs.items():
        rec = figcapture.captured_legend_handles(lg)
        got[k] = rec if rec is None else [names.get(id(h), "?") for h in rec]
    # Tavotto 重建图例时自己再调一次：记录不许被覆盖（否则 0034 猜的源被洗成确证）
    leg._init_legend_box([a, b], ["a", "b"])
    rec = figcapture.captured_legend_handles(leg)
    got["after_rebuild"] = rec if rec is None else [names.get(id(h), "?") for h in rec]
    # 改实例属性不影响捕获记录（脚本可随便赋值，捕获器不读它）
    leg._tavotto_legend_handles = (proxy, proxy)
    rec = figcapture.captured_legend_handles(leg)
    got["after_attr_write"] = rec if rec is None else [names.get(id(h), "?") for h in rec]
    leg._tavotto_legend_handles = None
    rec = figcapture.captured_legend_handles(leg)
    got["after_attr_none"] = rec if rec is None else [names.get(id(h), "?") for h in rec]
    plt.close(fig)
    return pixels, got


plain_pixels, _ = make()
original = mlegend.Legend._init_legend_box
figcapture.install_legend_capture(mlegend)
hook = mlegend.Legend._init_legend_box
figcapture.install_legend_capture(mlegend)
assert mlegend.Legend._init_legend_box is hook and hook.__wrapped__ is original
pixels, got = make()
print(json.dumps({"same_pixels": pixels == plain_pixels, "got": got}))
"""


@needs_worker
def test_legend_capture_records_the_actual_handles_once(tmp_path):
    """`figcapture.install_legend_capture`：记创建时实际传入的 handle（与 `legend_handles` 去 None 后同序号），
    `reverse` 之后的顺序；ndarray 标签照记；重建再调不覆盖；像素与不装时逐字节相同。"""
    import subprocess

    probe = tmp_path / "probe.py"
    probe.write_text(LEGEND_CAPTURE_PROBE, encoding="utf-8")
    engine = ROOT / "src" / "tavotto" / "engine"
    out = subprocess.run(
        [WORKER_PY, str(probe), str(engine)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["same_pixels"] is True
    assert res["got"] == {
        "auto": ["a", "b"],
        "explicit": ["proxy", "b"],
        "reverse": ["b", "a"],
        "iterator": ["a", "b"],  # `Legend.__init__` 自己先 `list(handles)`，到这里已是 list
        "array_labels": ["a", "b"],
        "after_rebuild": ["proxy", "b"],
        "after_attr_write": ["proxy", "b"],
        "after_attr_none": ["proxy", "b"],
    }


SVG_PAIR_PROBE = r"""
import importlib.util, json, sys
from pathlib import Path
engine = sys.argv[1]
spec = importlib.util.spec_from_file_location("boot", Path(engine) / "bridgeboot.py")
boot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot)
pkg = boot.load_engine_modules(engine, ("figcapture", "patchspec", "pathgeom", "axestraversal",
    "spinemodel", "tickmodel", "colorbarmodel", "legendmodel", "overrides", "manifest",
    "preview_hybrid", "teedraw", "figsession", "wireproto"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.legend as mlegend
import matplotlib.pyplot as plt
blocker = pkg.figsession._svg_pair_blocker


def fig_with_legend():
    fig, ax = plt.subplots()
    ax.plot([0, 1], label="a")
    ax.legend()
    return fig


out = {"before": blocker(fig_with_legend(), single_draw=True)}
pkg.figcapture.install_legend_capture(mlegend)
out["captured"] = blocker(fig_with_legend(), single_draw=True)
real = mlegend.Legend._init_legend_box
mlegend.Legend._init_legend_box = lambda self, *a, **k: real(self, *a, **k)
out["user_patch"] = blocker(fig_with_legend(), single_draw=True)
print(json.dumps(out))
"""


@needs_worker
def test_legend_capture_keeps_svg_pairing_but_user_patches_still_block(tmp_path):
    """装了句柄观察包装的 `Legend` 仍能走 SVG 配对（`figsession._svg_pair_owned` 按代码出处认它）；脚本自己 patch 照旧挡。"""
    import subprocess

    probe = tmp_path / "svgpair.py"
    probe.write_text(SVG_PAIR_PROBE, encoding="utf-8")
    out = subprocess.run(
        [WORKER_PY, str(probe), str(ROOT / "src" / "tavotto" / "engine")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["before"] is None and res["captured"] is None
    assert "Legend._init_legend_box" in (res["user_patch"] or "")


#: 仓库里带图例的真脚本：一张都不许报（不误报优先）
REAL_SCRIPTS = (
    "src/tavotto/resources/tutorial_project/fig1_kinetics.py",
    "src/tavotto/resources/tutorial_project/fig2_correlation.py",
    "examples/figures/fig2_comparison.py",
    "tests/acceptance/corpus/c01_lines_scatter_bars.py",
    "tests/compat/cases/core_artists/ca_legend_colorbar.py",
    "tests/compat/cases/core_artists/ca_research_patterns.py",
    "tests/fixtures/figurebench/line_two_series/figure.py",
    "tests/fixtures/figurebench/errorbar_fit/figure.py",
    "tests/fixtures/figurebench/grouped_bars/figure.py",
)


@needs_worker
@pytest.mark.parametrize("rel", REAL_SCRIPTS)
def test_real_scripts_in_the_repo_are_not_flagged(tmp_path, rel):
    import shutil

    src = ROOT / rel
    dst = tmp_path / src.parent.name
    shutil.copytree(src.parent, dst)
    w = pool.one_shot(src.name, str(dst), "main")
    try:
        stems = list(w.ensure_built().get("stems") or {})
        assert stems, rel
        bound = 0
        for stem in stems:
            man = w.override(stem, [])["manifest"]
            bound += sum(
                1 for e in man["elements"] if (e.get("legend_entry") or {}).get("source_gid")
            )
            assert [e["gid"] for e in man["elements"] if "legend_style_mismatch" in e] == [], stem
            assert _hits(man) == [], stem
    finally:
        pool.discard(w)
    assert bound > 0, rel


if __name__ == "__main__":
    import sys
    import tempfile

    if sys.argv[1:] != ["--write"]:
        raise SystemExit(
            "用法：PYTHONPATH=$PWD/src python tests/test_legend_style_mismatch.py --write"
        )
    _w, _man = _render(Path(tempfile.mkdtemp()), CASES, "Cases")
    pool.discard(_w)
    REAL_SNAPSHOT.write_text(
        json.dumps(_snapshot(_man), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"已写入 {REAL_SNAPSHOT}")
