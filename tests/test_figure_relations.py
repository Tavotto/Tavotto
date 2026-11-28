"""ADR 0219 第 1 期「图的科研关系层」：worker 写的 `relations` + 预检折叠 + 事实块 + 逃生口。

手写的 golden（`tests/golden/preflight_vectors.json` 的 `relation-*`）只证明两个求值器对同一份 `relations` 结论一致；
这里证明**关系本身**是从真实 matplotlib 量出来的：规格（`docs/sciviz/validation-spec.md` V-012 / V-013 / V-014）里的每种
写法在真 worker 里渲染一次，读 manifest，再交给 `preflight.run` / `figure_facts`。每个「不报」配一个真报的对照。
夹具一律写进 pytest 的临时目录（教程 / 示例图拷一份副本再跑，源目录逐字节不动）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tavotto.engine import figure_facts, pool, preflight, profiles

ROOT = Path(__file__).resolve().parent.parent
TUTORIAL = ROOT / "src" / "tavotto" / "resources" / "tutorial_project"
EXAMPLES = ROOT / "examples" / "figures"
PROFILES = ("lab-publication-v1", "journal-base-v1", "free-form-v1")
RULES = {
    "legend-series-mismatch": "warn",
    "errorbar-color-mismatch": "suggestion",
    "condition-style-mismatch": "suggestion",
}

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)


# ------------------------------ 规则登记（不需要 worker） ------------------------------
def test_rules_registered_in_all_three_severity_tables():
    """没登记的检查项兜底是 warn：两条 suggestion 漏登记会被悄悄抬档，所以直接读表。"""
    raw = json.loads((ROOT / "src/tavotto/profiles/publication.json").read_text(encoding="utf-8"))
    tables = {pid: p.get("severity") or {} for pid, p in raw["profiles"].items()}
    for pid in PROFILES:
        for rule, sev in RULES.items():
            assert tables[pid].get(rule) == sev, (pid, rule)
            assert profiles.severity_of(profiles.load(pid), rule) == sev, (pid, rule)


def test_check_ids_are_one_closed_set_on_both_engine_sides():
    import sys

    sys.path.insert(0, str(ROOT / "src" / "tavotto" / "engine"))
    try:
        import figrelations  # noqa: PLC0415 —— worker 侧模块（平铺 import）
    finally:
        sys.path.pop(0)
    assert tuple(figrelations.ISSUE_CHECKS) == preflight.RELATION_CHECKS
    assert set(RULES) == set(preflight.RELATION_CHECKS)
    assert tuple(figrelations.LEGEND_PROPS) == preflight.RELATION_PROPS["legend-series-mismatch"]
    assert (
        tuple(figrelations.CONDITION_PROPS) == preflight.RELATION_PROPS["condition-style-mismatch"]
    )


# ------------------------------ 真 worker ------------------------------
def _render(tmp: Path, script: str, stem: str, patches=(), func: str = "main") -> dict:
    w = pool.one_shot(script, str(tmp), func)
    try:
        w.ensure_built()
        return w.override(stem, list(patches))["manifest"]
    finally:
        pool.discard(w)


def _copy(src: Path, tmp: Path) -> Path:
    for f in src.iterdir():
        if f.suffix == ".py":
            shutil.copy(f, tmp / f.name)
    return tmp


def _write(tmp: Path, body: str) -> Path:
    (tmp / "figure.py").write_text(
        "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
        "from matplotlib.lines import Line2D\nimport numpy as np\n\n\ndef main():\n" + body,
        encoding="utf-8",
    )
    return tmp


def _issues(manifest: dict, profile_id: str = "lab-publication-v1", **panel) -> list[dict]:
    spec = preflight.spec_from_manifest(manifest)
    spec["panels"][0].update(panel)
    return preflight.run(spec, profiles.load(profile_id))


def _relation_issues(manifest: dict, **panel) -> list[dict]:
    return [i for i in _issues(manifest, **panel) if i["id"] in RULES]


def _findings(manifest: dict, check: str | None = None) -> list[dict]:
    rel = manifest["relations"]
    assert rel["status"] == "ok", rel
    return [f for f in rel["findings"] if check is None or f["check"] == check]


@needs_worker
def test_blank_tutorial_figure_is_follow_source_certain_and_silent(tmp_path):
    """维护者 2026-11-28 真机那张示例图原样：两项图例都由 `ax.legend()` 自动派生 → `certain` + `follow_source`，零发现。

    记下它落在哪一档（ADR 0219 §八）：原样不报；真机看到的「Blank 标记色与曲线不一致」只可能来自之后的改动
    （见下一条：对图例项写 `handle_*` 之后报 `certain`）。"""
    m = _render(_copy(TUTORIAL, tmp_path), "fig1_kinetics.py", "Fig1_kinetics")
    rel = m["relations"]
    assert rel["status"] == "ok"
    legend = [r for r in rel["relations"] if r["type"] == "legend_entry->series"]
    assert [(r["from"], r["to"], r["confidence"], r["binding"]) for r in legend] == [
        ("axes_0.legend.texts_0", "axes_0.lines_0", "certain", "follow_source"),
        ("axes_0.legend.texts_1", "axes_0.lines_1", "certain", "follow_source"),
    ]
    assert rel["findings"] == []
    assert _relation_issues(m) == []
    facts = figure_facts.figure_facts(m)
    assert "已核对：图例与它代表的数据都对得上（不要凭空找这类问题）" in facts
    assert not any(line.startswith("关系（") for line in facts)


@needs_worker
def test_examples_kinetics_is_silent_too(tmp_path):
    m = _render(_copy(EXAMPLES, tmp_path), "fig1_kinetics.py", "Fig1_kinetics")
    assert _findings(m) == []
    assert _relation_issues(m) == []


@needs_worker
def test_handle_override_on_blank_is_a_certain_legend_mismatch_with_single_fix_detail(tmp_path):
    """对 Blank 那一项写 `handle_color`（用户在 Tavotto 里改了图例示意）：脱开跟随，示意与曲线不同 → warn。"""
    tmp = _copy(TUTORIAL, tmp_path)
    m = _render(
        tmp,
        "fig1_kinetics.py",
        "Fig1_kinetics",
        [{"gid": "axes_0.legend.texts_1", "prop": "handle_color", "value": "#1b3a6b"}],
    )
    (f,) = _findings(m, "legend-series-mismatch")
    assert f["confidence"] == "certain"
    assert (f["subject"], f["other"], f["props"]) == (
        "axes_0.legend.texts_1",
        "axes_0.lines_1",
        ["color"],
    )
    assert f["detail"]["values"]["color"] == ["#1b3a6b", "#c0562a"]
    (issue,) = _relation_issues(m)
    assert issue["id"] == "legend-series-mismatch" and issue["severity"] == "warn"
    assert issue["gids"] == ["axes_0.legend.texts_1"]
    assert issue["message"] == {
        "key": "legendSeriesMismatchColor",
        "params": {"legend": "#1b3a6b", "series": "#c0562a"},
    }
    # 单项修复「让图例跟随曲线」要知道脚本原样的绑定（是 follow_source 就删掉 override 回到「没表态」）
    assert issue["detail"]["binding_default"] == "follow_source"
    facts = figure_facts.figure_facts(m)
    assert any("binding 设为 follow_source" in line for line in facts)
    # 关系段排在版面事实之前（图幅之后第一段）
    assert facts[1].startswith("下面几行「关系」")
    # 0017：override 还没画进这份 manifest（显示回退）时不折叠
    assert _relation_issues(m, unapplied_overrides=1) == []
    assert _relation_issues(m, stale=True) == []


@needs_worker
def test_binding_override_alone_does_not_win_over_handle_overrides(tmp_path):
    """`handle_*` 在 = 脱开（`effective_binding` 先看它）：只写 `binding = follow_source` 修不好，所以界面的单项修复
    与事实块的修法都要连 `handle_*` 一起去掉（`legendModel.followSourcePlan`）。去掉之后回到零发现。"""
    tmp = _copy(TUTORIAL, tmp_path)
    handle = {"gid": "axes_0.legend.texts_1", "prop": "handle_color", "value": "#1b3a6b"}
    follow = {"gid": "axes_0.legend.texts_1", "prop": "binding", "value": "follow_source"}
    still = _render(tmp, "fig1_kinetics.py", "Fig1_kinetics", [handle, follow])
    assert [f["check"] for f in _findings(still, "legend-series-mismatch")] == [
        "legend-series-mismatch"
    ]
    fixed = _render(tmp, "fig1_kinetics.py", "Fig1_kinetics", [follow])
    assert _findings(fixed) == []


LEGEND_CASES = """\
    x = np.linspace(0, 1, 20)
    fig, axs = plt.subplots(2, 3, figsize=(9, 5))
    a, b, c, d, e, f = axs.ravel()
    # a：legend() 之后脚本改了示意的标记填充色。源就是 get_legend_handles_labels 同一位置的那条，但 matplotlib
    #    不留句柄来源，这与「顺序恰好相同的代理句柄」分不开 → inferred（只给助手）
    a.plot(x, x, "o-", color="C0", label="A")
    a.plot(x, x ** 2, "s-", color="C1", label="B")
    leg = a.legend()
    leg.legend_handles[1].set_markerfacecolor("C0")
    # b：代理图例、顺序与 get_legend_handles_labels() 不同，只有标签对上，颜色不同（inferred：只给助手，不进面板）
    b.plot(x, x, color="C0", label="P")
    b.plot(x, -x, color="C1", label="Q")
    b.legend(handles=[Line2D([], [], color="C3", label="Q"), Line2D([], [], color="C2", label="P")])
    # c：整个图例统一用灰色示意（不报颜色）
    c.plot(x, x, color="C0", label="G1")
    c.plot(x, -x, color="C1", label="G2")
    leg = c.legend()
    for h in leg.legend_handles:
        h.set_color("0.5")
    # d：只有线宽不同（只作事实，不出 issue）
    d.plot(x, x, color="C0", lw=2.0, label="W")
    leg = d.legend()
    leg.legend_handles[0].set_linewidth(0.8)
    # e：示意线型改成点线（同 a：inferred，linestyle）
    e.plot(x, x, color="C0", label="L")
    leg = e.legend()
    leg.legend_handles[0].set_linestyle(":")
    # f：标记大小不比（markerscale 常有意放大）
    f.plot(x, x, "o", color="C0", label="M")
    f.legend(markerscale=2.0)
    fig.savefig("legend_cases.pdf")
"""


@needs_worker
def test_legend_cases(tmp_path):
    m = _render(_write(tmp_path, LEGEND_CASES), "figure.py", "legend_cases")
    by_axes: dict[str, list] = {}
    for f in _findings(m):
        by_axes.setdefault(f["axes"], []).append(f)
    (fa,) = by_axes["axes_0"]
    assert fa["check"] == "legend-series-mismatch" and fa["confidence"] == "inferred"
    assert fa["props"] == ["marker_face"]
    inferred = [f for f in by_axes["axes_1"] if f["check"] == "legend-series-mismatch"]
    assert {f["confidence"] for f in inferred} == {"inferred"} and len(inferred) == 2
    assert "axes_2" not in by_axes  # 统一灰色
    (fd,) = by_axes["axes_3"]
    assert fd["check"] == "legend-series-linewidth"
    (fe,) = by_axes["axes_4"]
    assert fe["props"] == ["linestyle"] and fe["confidence"] == "inferred"
    assert "axes_5" not in by_axes  # markerscale
    assert _relation_issues(m) == []  # 只靠标签对上的一条都不进问题面板
    facts = "\n".join(figure_facts.figure_facts(m))
    assert "关系（推断）" in facts  # inferred 只进事实块


ERRORBAR_CASES = """\
    x = np.arange(5.0)
    fig, (a, b, c) = plt.subplots(1, 3, figsize=(9, 3))
    # a：误差线着了另一条曲线的颜色（certain：同一个 ErrorbarContainer 里有数据线）
    a.plot(x, x + 3, color="C1", label="other")
    a.errorbar(x, x, yerr=0.3, color="C0", ecolor="C1", label="mean ± SD")
    a.legend()  # 只认画出来的文字：label 不进图例就不算「写明了」
    # b：误差线与自己的系列同色 / 黑色：不报
    b.errorbar(x, x, yerr=0.3, color="C0", label="ok")
    b.errorbar(x, x + 2, yerr=0.3, color="C1", ecolor="k", label="black")
    # c：fmt="none" 的误差棒叠在一条线上，颜色是另一条线的（inferred：逐点重合，只给助手）
    c.plot(x, x, color="C0", label="own")
    c.plot(x, x + 5, color="C2", label="third")
    c.errorbar(x, x, yerr=0.4, fmt="none", ecolor="C2")
    fig.savefig("errorbar_cases.pdf")
"""


@needs_worker
def test_errorbar_cases(tmp_path):
    m = _render(_write(tmp_path, ERRORBAR_CASES), "figure.py", "errorbar_cases")
    mism = _findings(m, "errorbar-color-mismatch")
    assert [(f["axes"], f["confidence"]) for f in mism] == [
        ("axes_0", "certain"),
        ("axes_2", "inferred"),
    ]
    rels = [r for r in m["relations"]["relations"] if r["type"] == "errorbar->series"]
    assert {r["confidence"] for r in rels if r["from"].startswith("axes_2")} == {"inferred"}
    issues = _relation_issues(m)
    assert [(i["id"], i["severity"], len(i["gids"])) for i in issues] == [
        ("errorbar-color-mismatch", "suggestion", 1)
    ]
    # V-004：图例写了「± SD」→ 事实说写明了，不进问题面板
    (meaning,) = _findings(m, "errorbar-meaning")
    assert meaning["detail"]["stated"] == ["SD"]
    assert any("写明了代表 SD" in line for line in figure_facts.figure_facts(m))


@needs_worker
def test_errorbar_meaning_unstated_is_said_not_guessed(tmp_path):
    body = "    fig, ax = plt.subplots()\n    ax.errorbar([1, 2], [1, 2], yerr=0.2, label='err')\n    fig.savefig('eb.pdf')\n"
    m = _render(_write(tmp_path, body), "figure.py", "eb")
    (meaning,) = _findings(m, "errorbar-meaning")
    assert meaning["detail"]["stated"] == []  # 「err」不许被当成 SD
    assert any("图中没写误差线代表什么" in line for line in figure_facts.figure_facts(m))
    assert _relation_issues(m) == []


CONDITION_CASES = """\
    x = np.arange(6.0)
    fig, (a, b, c) = plt.subplots(1, 3, figsize=(9, 3))
    a.plot(x, x, "o-", color="C0", label="Control")
    a.plot(x, 2 * x, color="C1", label="Drug")
    a.plot(x, 3 * x, color="C2", label="Same")
    b.plot(x, x, "o-", color="C3", label="Control")   # 换了颜色
    b.plot(x, 2 * x, "s-", color="C1", label="Drug")  # 换了标记
    b.plot(x, 3 * x, color="C2", label="Same")        # 一致
    c.scatter(x, x, c=x, label="Mapped")               # 色图映射：不报
    a.scatter(x, x, c=x, cmap="magma", label="Mapped")
    c.plot(x, x, color="C4", label="Once")             # 只出现一次
    fig.savefig("condition_cases.pdf")
"""


@needs_worker
def test_condition_cases(tmp_path):
    m = _render(_write(tmp_path, CONDITION_CASES), "figure.py", "condition_cases")
    got = sorted(
        (f["detail"]["label"], f["props"]) for f in _findings(m, "condition-style-mismatch")
    )
    assert got == [("Control", ["color"]), ("Drug", ["marker"])]
    issues = _relation_issues(m)
    assert [(i["id"], i["severity"], len(i["gids"])) for i in issues] == [
        ("condition-style-mismatch", "suggestion", 2)
    ]


@needs_worker
def test_relations_are_deterministic(tmp_path):
    a = _render(_write(tmp_path, CONDITION_CASES), "figure.py", "condition_cases")
    b = _render(tmp_path, "figure.py", "condition_cases")
    assert json.dumps(a["relations"], sort_keys=True) == json.dumps(b["relations"], sort_keys=True)


@needs_worker
def test_escape_hatch_drops_the_key_and_outputs_return_to_today(tmp_path, monkeypatch):
    """`TAVOTTO_NO_FIGURE_RELATIONS=1`：worker 不写 `relations`；manifest 其余部分、预检、事实块与去掉该键的那份逐字节相同。"""
    tmp = _copy(TUTORIAL, tmp_path)
    patches = [{"gid": "axes_0.legend.texts_1", "prop": "handle_color", "value": "#1b3a6b"}]
    on = _render(tmp, "fig1_kinetics.py", "Fig1_kinetics", patches)
    monkeypatch.setenv("TAVOTTO_NO_FIGURE_RELATIONS", "1")
    off = _render(tmp, "fig1_kinetics.py", "Fig1_kinetics", patches)
    assert "relations" in on and "relations" not in off
    stripped = {k: v for k, v in on.items() if k != "relations"}
    assert json.dumps(stripped, sort_keys=True) == json.dumps(off, sort_keys=True)
    assert json.dumps(_issues(off), sort_keys=True) == json.dumps(_issues(stripped), sort_keys=True)
    assert figure_facts.figure_facts(off) == figure_facts.figure_facts(stripped)
    assert _relation_issues(off) == []


# ------------------------------ 不需要 worker ------------------------------
def _fake_manifest(relations: dict | None) -> dict:
    m = {
        "stem": "f",
        "size_mm": [80.0, 60.0],
        "elements": [
            {"gid": "figure", "role": "figure", "label": "Figure", "bbox": [0, 0, 1, 1]},
            {
                "gid": "axes_0.legend.texts_0",
                "role": "legend_text",
                "label": "图例项 “A”",
                "bbox": [0.5, 0.5, 0.1, 0.05],
                "editable": [],
            },
        ],
    }
    if relations is not None:
        m["relations"] = relations
    return m


def test_unknown_status_says_nothing_and_reports_nothing():
    m = _fake_manifest({"version": 1, "status": "unknown"})
    assert figure_facts.relation_facts(m) == []
    assert figure_facts.figure_facts(m) == figure_facts.figure_facts(_fake_manifest(None))
    assert _relation_issues(m) == []


def test_no_relations_at_all_is_byte_identical_to_today():
    """认不出任何关系（没有图例 / 误差线 / 跨子图同名系列）的图：事实块与预检逐字节同今天（ADR 0219 §七）。"""
    empty = {"version": 1, "status": "ok", "entities": [], "relations": [], "findings": []}
    m = _fake_manifest(empty)
    base = _fake_manifest(None)
    assert figure_facts.figure_facts(m) == figure_facts.figure_facts(base)
    assert json.dumps(_issues(m), sort_keys=True) == json.dumps(_issues(base), sort_keys=True)


def test_relation_section_is_capped_and_gives_unused_budget_back():
    finding = {
        "check": "legend-series-mismatch",
        "confidence": "inferred",
        "subject": "axes_0.legend.texts_0",
        "other": "axes_0.lines_0",
        "axes": "axes_0",
        "props": ["color"],
        "detail": {"values": {"color": ["#000000", "#ffffff"]}},
    }
    rel = {
        "version": 1,
        "status": "ok",
        "entities": [],
        "relations": [],
        "findings": [finding] * 30,
    }
    lines = figure_facts.relation_facts(_fake_manifest(rel))
    assert len(lines) > figure_facts.MAX_RELATION_LINES
    facts = figure_facts.figure_facts(_fake_manifest(rel))
    rel_lines = [ln for ln in facts if ln.startswith(("关系（", "下面几行「关系」"))]
    assert len(rel_lines) <= figure_facts.MAX_RELATION_LINES
    assert sum(len(ln) + 1 for ln in rel_lines) <= figure_facts.MAX_RELATION_CHARS


def test_build_failure_is_unknown(monkeypatch):
    import sys

    sys.path.insert(0, str(ROOT / "src" / "tavotto" / "engine"))
    try:
        import figrelations  # noqa: PLC0415
    finally:
        sys.path.pop(0)

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(figrelations, "_build", boom)
    assert figrelations.build(object(), []) == {"version": 1, "status": "unknown"}


#: 防误报：FigureBench（夹具在临时副本里执行）与仓库里带图例 / 误差棒 / 多子图的真脚本，每张图都不许进问题面板
FIGUREBENCH = ROOT / "tests" / "fixtures" / "figurebench"
REAL_SCRIPTS = (
    *(
        f"tests/fixtures/figurebench/{n}/figure.py"
        for n in (
            "line_two_series",
            "errorbar_fit",
            "multi_panel",
            "log_decay",
            "grouped_bars",
            "heatmap_colorbar",
            "cjk_labels",
        )
    ),
    "examples/figures/fig2_comparison.py",
    "tests/compat/cases/core_artists/ca_basic_series.py",
    "tests/compat/cases/core_artists/ca_research_patterns.py",
    "tests/acceptance/corpus/c01_lines_scatter_bars.py",
)


@needs_worker
@pytest.mark.parametrize("rel", REAL_SCRIPTS)
def test_real_scripts_in_the_repo_are_not_flagged(tmp_path, rel):
    src = ROOT / rel
    dst = tmp_path / src.parent.name
    shutil.copytree(src.parent, dst)
    w = pool.one_shot(src.name, str(dst), "main")
    try:
        stems = list(w.ensure_built().get("stems") or {})
        assert stems, rel
        for stem in stems:
            man = w.override(stem, [])["manifest"]
            assert man["relations"]["status"] == "ok", (rel, stem)
            certain = [f for f in man["relations"]["findings"] if f["confidence"] == "certain"]
            assert [f for f in certain if f["check"] in RULES] == [], (rel, stem)
            for pid in PROFILES:
                assert [i for i in _issues(man, pid) if i["id"] in RULES] == [], (rel, stem, pid)
    finally:
        pool.discard(w)
