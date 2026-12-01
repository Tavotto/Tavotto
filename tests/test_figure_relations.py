"""ADR 0219 第 1 期「图的科研关系层」：worker 写的 `relations` + 预检折叠 + 事实块 + 逃生口。

手写的 golden（`tests/golden/preflight_vectors.json` 的 `relation-*`）只证明两个求值器对同一份 `relations` 结论一致；
这里证明**关系本身**是从真实 matplotlib 量出来的：规格（`docs/sciviz/validation-spec.md` V-012 / V-013 / V-014）里的每种
写法在真 worker 里渲染一次，读 manifest，再交给 `preflight.run` / `figure_facts`。每个「不报」配一个真报的对照。

图例 ↔ 系列只有一份判据（`legend-style-mismatch`，`tests/test_legend_style_mismatch.py` 看护）；这里只看关系层**读**它的
确证结果：确证的项是 `certain` 关系、没确证的项不建关系，事实块的否定句只对真比过的项说（ADR 0219 §一 / §三）。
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
    "errorbar-color-mismatch": "suggestion",
    "condition-style-mismatch": "suggestion",
    "colorbar-range-clipped": "suggestion",
    "twin-axis-color-mismatch": "suggestion",
    "annotation-target-outside": "suggestion",
}
#: 关系层可能牵动的全部预检 id（图例那条是 main 的 `legend-style-mismatch`）
ALL_RULES = (*RULES, "legend-style-mismatch")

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
        # 图例只留一份：旧的关系层图例 id 不许再登记
        assert "legend-series-mismatch" not in tables[pid], pid


def _figrelations():
    import sys

    sys.path.insert(0, str(ROOT / "src" / "tavotto" / "engine"))
    try:
        import figrelations  # noqa: PLC0415 —— worker 侧模块（平铺 import）
    finally:
        sys.path.pop(0)
    return figrelations


def test_check_ids_are_one_closed_set_on_both_engine_sides():
    figrelations = _figrelations()
    assert tuple(figrelations.ISSUE_CHECKS) == preflight.RELATION_CHECKS
    assert set(RULES) == set(preflight.RELATION_CHECKS)
    assert tuple(preflight.RELATION_PROPS) == (
        "condition-style-mismatch",
        "colorbar-range-clipped",
        "twin-axis-color-mismatch",
        "annotation-target-outside",
    )
    assert (
        tuple(figrelations.ANNOTATION_OUTSIDE_PROPS)
        == preflight.RELATION_PROPS["annotation-target-outside"]
    )
    assert (
        tuple(figrelations.CONDITION_PROPS) == preflight.RELATION_PROPS["condition-style-mismatch"]
    )
    assert tuple(figrelations.COLORBAR_SIDES) == preflight.RELATION_PROPS["colorbar-range-clipped"]
    assert (
        tuple(figrelations.TWIN_AXIS_PARTS) == preflight.RELATION_PROPS["twin-axis-color-mismatch"]
    )


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("mean ± SD", ["SD"]),
        ("Error bars: SEM", ["SEM"]),
        ("data are mean ± s.d. (n = 3)", ["SD"]),
        ("Mean ± SEM (n = 3)", ["SEM"]),
        ("95% CI", ["CI"]),
        ("shaded: 95 % C.I.", ["CI"]),
        ("standard deviation", ["SD"]),
        ("均值 ± 标准差", ["SD"]),
        ("置信区间", ["CI"]),
        # 缩写撞别的意思：没有误差语境就不算写明了（认不准就不认）
        ("SEM image of the film", []),
        ("SEM", []),
        ("CI", []),
        ("mean CI", []),  # 裸 CI 有语境也不算，要带百分数或全称
        ("CI = Cu/In ratio", []),
        ("SD card", []),
        ("SDS-PAGE mean", []),
        ("err", []),
    ],
)
def test_v004_stated_meaning_is_strict(text, want):
    assert sorted(_figrelations()._meanings_in(text)) == want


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


def _legend_rels(manifest: dict) -> list[tuple]:
    return [
        (r["from"], r["to"], r["confidence"], r["basis"], r["check"])
        for r in manifest["relations"]["relations"]
        if r["type"] == "legend_entry->series"
    ]


@needs_worker
def test_blank_tutorial_figure_legend_is_certain_from_captured_handles(tmp_path):
    """维护者 2026-11-28 真机那张示例图原样：`ax.legend()` 自动派生，创建图例时实际传入的就是两条曲线 →
    两条 `certain` 关系（依据 = 捕获，不是 0034 的指纹）、核对一致；零发现，事实块只对这两项说「都对得上」。"""
    m = _render(_copy(TUTORIAL, tmp_path), "fig1_kinetics.py", "Fig1_kinetics")
    assert _legend_rels(m) == [
        ("axes_0.legend.texts_0", "axes_0.lines_0", "certain", "captured", "consistent"),
        ("axes_0.legend.texts_1", "axes_0.lines_1", "certain", "captured", "consistent"),
    ]
    assert m["relations"]["findings"] == []
    assert [i for i in _issues(m) if i["id"] in ALL_RULES] == []
    facts = figure_facts.figure_facts(m)
    assert facts[1] == "已核对：图例 2 项与它代表的数据都对得上（不要凭空找这类问题）"
    assert not any(line.startswith("关系（") for line in facts)


@needs_worker
def test_examples_kinetics_is_silent_too(tmp_path):
    m = _render(_copy(EXAMPLES, tmp_path), "fig1_kinetics.py", "Fig1_kinetics")
    assert _findings(m) == []
    assert [i for i in _issues(m) if i["id"] in ALL_RULES] == []


@needs_worker
def test_handle_override_mismatch_comes_from_main_once_and_relation_says_mismatch(tmp_path):
    """对 Blank 那一项写 `handle_color`：不一致只报一份（`legend-style-mismatch`，main 的判据），关系层只把这条
    确证关系记成 `mismatch`、不另出发现；事实块只有 main 的那一行，不再说「图例都对得上」。"""
    m = _render(
        _copy(TUTORIAL, tmp_path),
        "fig1_kinetics.py",
        "Fig1_kinetics",
        [{"gid": "axes_0.legend.texts_1", "prop": "handle_color", "value": "#1b3a6b"}],
    )
    assert _legend_rels(m)[1] == (
        "axes_0.legend.texts_1",
        "axes_0.lines_1",
        "certain",
        "captured",
        "mismatch",
    )
    assert m["relations"]["findings"] == []
    issues = [i for i in _issues(m) if i["id"] in ALL_RULES]
    assert [(i["id"], i["gids"]) for i in issues] == [
        ("legend-style-mismatch", ["axes_0.legend.texts_1"])
    ]
    facts = figure_facts.figure_facts(m)
    assert facts[1].startswith("图例项「Blank")
    assert sum(1 for ln in facts if "axes_0.legend.texts_1" in ln) == 1
    assert not any(ln.startswith("已核对") for ln in facts)


PROXY_CASE = """    t = np.linspace(0, 10, 12)
    fig, ax = plt.subplots()
    blank, = ax.plot(t, t, color="blue", marker="o", label="Blank")
    cat, = ax.plot(t, t / 2, color="red", marker="o", label="Catalyst")
    # 同外观的代理（ADR 0219 第 1 期验收第三例）：未绘入坐标轴的红色 Line2D，标签仍是 Blank
    ax.legend([Line2D([], [], color="red", marker="o"), cat], ["Blank", "Catalyst"])
    fig.savefig("proxy.pdf")
"""


@needs_worker
def test_same_look_proxy_is_not_a_relation_and_facts_say_only_what_was_checked(tmp_path):
    """代理句柄：不建关系（0034 照旧按样式 / 标签猜了一个 `source_gid`，那不是来源证据）、不出发现、不进问题面板；
    Catalyst 那项核对成功也不能说整个图例已核对——只说「已核对的 1 项…其余 1 项未能确认来源」。"""
    m = _render(_write(tmp_path, PROXY_CASE), "figure.py", "proxy")
    blank = next(e for e in m["elements"] if e["gid"] == "axes_0.legend.texts_0")
    assert blank["legend_entry"].get("source_gid")  # 0034 的编辑绑定照旧（猜的）
    assert _legend_rels(m) == [
        ("axes_0.legend.texts_1", "axes_0.lines_1", "certain", "captured", "consistent")
    ]
    assert m["relations"]["findings"] == []
    assert [i for i in _issues(m) if i["id"] in ALL_RULES] == []
    facts = figure_facts.figure_facts(m)
    assert (
        "已核对的 1 项图例未见不一致，其余 1 项未能确认来源（不当错，也不要说整个图例已核对）"
        in facts
    )
    assert not any("图例 2 项" in ln for ln in facts)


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
    assert {(r["basis"], r["confidence"]) for r in rels} == {
        ("container", "certain"),
        ("points", "inferred"),
    }
    assert sorted(r["check"] for r in rels if r["from"].startswith("axes_0")) == [
        "mismatch_other_series"
    ]
    assert {r["check"] for r in rels if r["from"].startswith("axes_1")} == {"consistent"}
    assert {r["check"] for r in rels if r["from"].startswith("axes_2")} == {"mismatch_other_series"}
    issues = _relation_issues(m)
    assert [(i["id"], i["severity"], len(i["gids"])) for i in issues] == [
        ("errorbar-color-mismatch", "suggestion", 1)
    ]
    # V-004：图例写了「± SD」→ 事实说写明了，不进问题面板（读文字得来，所以是 inferred）
    (meaning,) = _findings(m, "errorbar-meaning")
    assert meaning["detail"]["stated"] == ["SD"] and meaning["confidence"] == "inferred"
    assert any("写明了代表 SD" in line for line in figure_facts.figure_facts(m))


@needs_worker
def test_single_series_with_other_colored_errorbar_gets_no_negative_fact(tmp_path):
    """蓝线红误差线、没有别的红系列：不撞别人（不判错、无发现），但也不能说「误差线都与自己系列同色」。"""
    body = (
        "    fig, ax = plt.subplots()\n"
        "    ax.errorbar([1, 2, 3], [1, 2, 3], yerr=0.2, color='blue', ecolor='red', label='s')\n"
        "    fig.savefig('eb1.pdf')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "eb1")
    (rel,) = [r for r in m["relations"]["relations"] if r["type"] == "errorbar->series"]
    assert rel["check"] == "differs" and rel["confidence"] == "certain"
    assert _findings(m, "errorbar-color-mismatch") == []
    assert _relation_issues(m) == []
    assert not any("已核对：误差线" in ln for ln in figure_facts.figure_facts(m))


@needs_worker
def test_errorbar_negative_fact_when_all_consistent(tmp_path):
    body = (
        "    fig, ax = plt.subplots()\n"
        "    ax.errorbar([1, 2, 3], [1, 2, 3], yerr=0.2, color='blue', label='s')\n"
        "    fig.savefig('eb2.pdf')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "eb2")
    assert any("已核对：误差线" in ln for ln in figure_facts.figure_facts(m))


@needs_worker
def test_fmt_none_errorbars_need_point_coincidence_not_interval_containment(tmp_path):
    """Codex 反例：中心 y=0、yerr=1，另一条线在 y=0.5（落在区间里）→ 不建归属；中心正好在线的点上 → 照旧 inferred。"""
    body = (
        "    x = np.arange(4.0)\n"
        "    fig, (a, b) = plt.subplots(1, 2)\n"
        "    a.plot(x, 0 * x + 0.5, color='C0')\n"
        "    a.errorbar(x, 0 * x, yerr=1.0, fmt='none', ecolor='C2')\n"
        "    b.plot(x, x + 0.5, color='C0')\n"
        "    b.errorbar(x, x + 0.5, yerr=1.0, fmt='none', ecolor='C2')\n"
        "    b.plot(x, x + 5, color='C2')\n"
        "    fig.savefig('eb3.pdf')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "eb3")
    rels = [r for r in m["relations"]["relations"] if r["type"] == "errorbar->series"]
    assert [r["from"].split(".")[0] for r in rels] == ["axes_1"]
    assert rels[0]["confidence"] == "inferred" and rels[0]["basis"] == "points"
    assert [f["axes"] for f in _findings(m, "errorbar-color-mismatch")] == ["axes_1"]


@needs_worker
def test_errorbar_meaning_unstated_is_said_not_guessed(tmp_path):
    body = (
        "    fig, ax = plt.subplots()\n"
        "    ax.errorbar([1, 2], [1, 2], yerr=0.2, label='err')\n"
        "    ax.set_title('SEM image vs CI (SD card)')\n"
        "    ax.legend()\n"
        "    fig.savefig('eb.pdf')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "eb")
    (meaning,) = _findings(m, "errorbar-meaning")
    # 「err」「SEM image」「CI」「SD card」都不许被当成写明了误差含义
    assert meaning["detail"]["stated"] == []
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
    # 同名 ≠ 同一条件来源（ADR 0219 §一「认不准就不认」）：关系与发现一律 inferred，只给改图助手、不进问题面板
    rels = [r for r in m["relations"]["relations"] if r["type"] == "same_condition"]
    assert rels and {r["confidence"] for r in rels} == {"inferred"}
    assert {f["confidence"] for f in _findings(m, "condition-style-mismatch")} == {"inferred"}
    assert _relation_issues(m) == []
    facts = figure_facts.figure_facts(m)
    assert any(ln.startswith("关系（推断）：同名系列「Control」") for ln in facts)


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


def _cond_finding(i: int = 0) -> dict:
    return {
        "check": "condition-style-mismatch",
        "confidence": "inferred",
        "subject": "axes_0.legend.texts_0",
        "other": "axes_0.lines_0",
        "axes": "axes_0",
        "props": ["color"],
        "detail": {"label": f"C{i}", "values": {"color": ["#000000", "#ffffff"]}},
    }


def test_relation_section_is_capped_and_gives_unused_budget_back():
    rel = {
        "version": 1,
        "status": "ok",
        "entities": [],
        "relations": [],
        "findings": [_cond_finding(i) for i in range(30)],
    }
    lines = figure_facts.relation_facts(_fake_manifest(rel))
    assert len(lines) > figure_facts.MAX_RELATION_LINES
    facts = figure_facts.figure_facts(_fake_manifest(rel))
    rel_lines = [ln for ln in facts if ln.startswith(("关系（", "下面几行「关系」"))]
    assert len(rel_lines) <= figure_facts.MAX_RELATION_LINES
    assert sum(len(ln) + 1 for ln in rel_lines) <= figure_facts.MAX_RELATION_CHARS


def _legend_fact_manifest(n_mismatch: int, rel: dict | None) -> dict:
    """带 main 那份图例不一致事实（`legend_style_mismatch` + `legend_style_source`）的假 manifest。"""
    m = _fake_manifest(rel)
    for i in range(n_mismatch):
        m["elements"].append(
            {
                "gid": f"axes_0.legend.texts_{i + 1}",
                "role": "legend_text",
                "label": f"图例项 “S{i}”",
                "bbox": [0.5, 0.5, 0.1, 0.05],
                "editable": [{"prop": "text", "type": "text", "value": f"S{i}"}],
                "legend_style_source": f"axes_0.lines_{i + 1}",
                "legend_style_mismatch": [
                    {
                        "prop": "color",
                        "legend": "#ff0000",
                        "source": "#0000ff",
                        "fix": {"prop": "handle_color", "value": "#0000ff"},
                    }
                ],
            }
        )
    return m


def test_legend_lines_are_mains_verbatim_and_share_the_relation_quota():
    """事实块只有一套：图例不一致是 main 的 `legend_mismatch_facts` 原样（不另写一行同一件事），排在关系段最前；
    `relations` 的其余几行只拿剩下的配额。"""
    rel = {
        "version": 1,
        "status": "ok",
        "entities": [],
        "relations": [],
        "findings": [_cond_finding(i) for i in range(30)],
    }
    m = _legend_fact_manifest(6, rel)
    legend_lines = figure_facts.legend_mismatch_facts(m)
    assert len(legend_lines) == figure_facts.MAX_LEGEND_MISMATCH
    facts = figure_facts.figure_facts(m)
    assert facts[1 : 1 + len(legend_lines)] == legend_lines
    section = [ln for ln in facts if ln.startswith(("图例项「", "关系（", "下面几行「关系」"))]
    assert len(section) <= figure_facts.MAX_RELATION_LINES
    # 没有 `relations`（逃生口）：与 main 逐字节相同——图例行原样、一行关系都没有
    off = _legend_fact_manifest(6, None)
    assert [ln for ln in figure_facts.figure_facts(off) if ln.startswith("关系（")] == []
    assert figure_facts.figure_facts(off)[1:7] == legend_lines


def _legend_rel(i: int, check: str, conf: str = "certain") -> dict:
    return {
        "type": "legend_entry->series",
        "from": f"axes_0.legend.texts_{i}",
        "to": f"axes_0.lines_{i}",
        "confidence": conf,
        "basis": "captured",
        "check": check,
    }


def _entities(n: int) -> list[dict]:
    return [{"gid": f"axes_0.legend.texts_{i}", "kind": "legend_entry"} for i in range(n)]


@pytest.mark.parametrize(
    ("rels", "n_entries", "extra", "want"),
    [
        # 全部确证、全部比过、一致 → 说都对得上
        (
            ["consistent", "consistent"],
            2,
            {},
            "已核对：图例 2 项与它代表的数据都对得上（不要凭空找这类问题）",
        ),
        # 部分确证 → 只说比过的那几项
        (
            ["consistent"],
            3,
            {},
            "已核对的 1 项图例未见不一致，其余 2 项未能确认来源（不当错，也不要说整个图例已核对）",
        ),
        # 确证了但认不准、没比（散点 / 误差棒源）：不算核对过
        (
            ["unchecked", "consistent"],
            2,
            {},
            "已核对的 1 项图例未见不一致，其余 1 项未能确认来源（不当错，也不要说整个图例已核对）",
        ),
        (["unchecked"], 1, {}, None),
        # 有不一致：不说否定句（不一致那行由 main 的事实说）
        (["consistent", "mismatch"], 2, {}, None),
        # 截断过：不说
        (["consistent"], 1, {"truncated": ["relations"]}, None),
        # 一项都没确证：不说
        ([], 2, {}, None),
    ],
)
def test_negative_legend_fact_only_for_what_was_actually_checked(rels, n_entries, extra, want):
    rel = {
        "version": 1,
        "status": "ok",
        "entities": _entities(n_entries),
        "relations": [_legend_rel(i, c) for i, c in enumerate(rels)],
        "findings": [],
        **extra,
    }
    lines = [ln for ln in figure_facts.relation_facts(_fake_manifest(rel)) if "图例" in ln]
    assert lines == ([want] if want else [])


def test_inferred_legend_relation_never_counts_as_checked():
    """防回退：哪怕有人把图例关系写成 inferred（例如按标签对上），否定句也不认它。"""
    rel = {
        "version": 1,
        "status": "ok",
        "entities": _entities(1),
        "relations": [_legend_rel(0, "consistent", conf="inferred")],
        "findings": [],
    }
    assert figure_facts.relation_facts(_fake_manifest(rel)) == []


def test_build_failure_is_unknown(monkeypatch):
    figrelations = _figrelations()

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
    # 第 2 期：色条 / 双轴的真脚本
    "tests/compat/cases/axes_layout/al_twin_manual.py",
    "tests/compat/cases/axes_layout/al_shared_twin.py",
    "tests/compat/cases/axes_layout/al_layout_engines.py",
    "tests/compat/cases/core_artists/ca_images.py",
    "tests/compat/cases/core_artists/ca_contours.py",
    "tests/compat/cases/core_artists/ca_legend_colorbar.py",
    "tests/compat/cases/metamorphic/mm_imagecbar_oo.py",
    "tests/acceptance/corpus/c02_axes_and_scales.py",
    # 第 3 期：带 annotate 箭头的真脚本
    "tests/compat/cases/metamorphic/mm_annotated_oo.py",
    "tests/compat/cases/metamorphic/mm_annotated_helper.py",
    "tests/compat/cases/core_artists/ca_text_shapes.py",
    "tests/acceptance/corpus/c03_text_legend_images.py",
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
            # 第 3 期的推断档也不许在真脚本上冒出来（指向空白、显著性错位都只给助手，但误报照样误导）
            assert [
                f
                for f in man["relations"]["findings"]
                if f["check"] in ("annotation-target-blank", "significance-marker-misplaced")
            ] == [], (rel, stem)
            for pid in PROFILES:
                assert [i for i in _issues(man, pid) if i["id"] in ALL_RULES] == [], (
                    rel,
                    stem,
                    pid,
                )
    finally:
        pool.discard(w)


# ------------------------------ 第 2 期：色条、双轴、单位、子图编号 ------------------------------
_HEAT = (
    "    fig, ax = plt.subplots(figsize=(3, 2.5))\n"
    "    data = np.linspace(0, 10, 400).reshape(20, 20)\n"
    "    im = ax.imshow(data{kw})\n"
    "    fig.colorbar(im, ax=ax{cbkw})\n"
    "    ax.set_xlabel('x (µm)')\n    ax.set_ylabel('y (µm)')\n"
    "    fig.savefig('heat.png')\n"
)


def _rels(manifest: dict, rtype: str) -> list[dict]:
    return [r for r in manifest["relations"]["relations"] if r["type"] == rtype]


@needs_worker
@pytest.mark.parametrize(
    ("kw", "cbkw", "want_props", "want_check", "want_key", "want_ext"),
    [
        (", vmin=0, vmax=5", "", ["max"], "clipped", "colorbarRangeClippedMax", "'max'"),
        (", vmin=2, vmax=8", "", ["min", "max"], "clipped", "colorbarRangeClippedBoth", "'both'"),
        # 截掉的那一侧有延伸箭头：读者看得出来，不报
        (", vmin=0, vmax=5", ", extend='max'", [], "extended", None, None),
        (", vmin=2, vmax=8", ", extend='both'", [], "extended", None, None),
        # 只盖住一侧：另一侧照报，建议并上已有的箭头（'both'），不能把上端的箭头改没了
        (
            ", vmin=2, vmax=8",
            ", extend='max'",
            ["min"],
            "clipped",
            "colorbarRangeClippedMin",
            "'both'",
        ),
        # 自动范围 / 范围比数据宽：没截
        ("", "", [], "consistent", None, None),
        (", vmin=-1, vmax=12", "", [], "consistent", None, None),
    ],
)
def test_colorbar_clipping(tmp_path, kw, cbkw, want_props, want_check, want_key, want_ext):
    m = _render(_write(tmp_path, _HEAT.format(kw=kw, cbkw=cbkw)), "figure.py", "heat")
    rels = _rels(m, "colorbar->mappable")
    assert len(rels) == 1 and rels[0]["confidence"] == "certain", rels
    assert rels[0]["check"] == want_check
    found = _findings(m, "colorbar-range-clipped")
    if not want_props:
        assert found == []
        assert _relation_issues(m) == []
        facts = figure_facts.figure_facts(m)
        assert any("已核对：色条都把超出色标范围的数据交代清楚了" in ln for ln in facts), facts
        return
    assert [f["props"] for f in found] == [want_props]
    assert found[0]["confidence"] == "certain" and found[0]["other"] == rels[0]["to"]
    issues = _relation_issues(m)
    assert [i["id"] for i in issues] == ["colorbar-range-clipped"]
    assert issues[0]["severity"] == "suggestion"
    assert issues[0]["message"]["key"] == want_key
    facts = figure_facts.figure_facts(m)
    assert any(f"extend={want_ext}" in ln for ln in facts), facts
    assert not any("已核对：色条" in ln for ln in facts)


@needs_worker
def test_colorbar_lognorm_and_contourf_are_handled(tmp_path):
    body = (
        "    from matplotlib.colors import LogNorm, BoundaryNorm\n"
        "    fig, (a, b, c) = plt.subplots(1, 3, figsize=(6, 2))\n"
        "    d = np.logspace(0, 4, 400).reshape(20, 20)\n"
        "    fig.colorbar(a.imshow(d, norm=LogNorm(vmin=1, vmax=1e4)), ax=a)\n"
        "    fig.colorbar(b.contourf(d, levels=[1, 10, 100]), ax=b)\n"
        "    fig.colorbar(c.imshow(d, norm=BoundaryNorm([1, 10, 100], 256)), ax=c)\n"
        "    fig.savefig('log.png')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "log")
    checks = sorted(r["check"] for r in _rels(m, "colorbar->mappable"))
    # LogNorm 比过且没截；等高线与 BoundaryNorm 不比（没比成 ≠ 一致）
    assert checks.count("consistent") == 1, checks
    assert _findings(m, "colorbar-range-clipped") == []
    # 部分比过：只说比过的那几条，不说全部色条已核对
    facts = figure_facts.figure_facts(m)
    assert any("已核对的 1 条色条未见截掉数据，其余 2 条未能比较" in ln for ln in facts), facts


@needs_worker
def test_same_label_colorbars_with_different_ranges_are_inferred_facts(tmp_path):
    body = (
        "    fig, (a, b) = plt.subplots(1, 2, figsize=(5, 2))\n"
        "    d = np.linspace(0, 1, 100).reshape(10, 10)\n"
        "    fig.colorbar(a.imshow(d), ax=a, label='Intensity (a.u.)')\n"
        "    fig.colorbar(b.imshow(d * 3), ax=b, label='Intensity (a.u.)')\n"
        "    fig.savefig('two.png')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "two")
    found = _findings(m, "colorbar-range-differs")
    assert len(found) == 1 and found[0]["confidence"] == "inferred"
    assert _relation_issues(m) == []
    assert any("Intensity" in ln for ln in figure_facts.figure_facts(m))


_TWIN = (
    "    fig, ax = plt.subplots(figsize=(3, 2.5))\n"
    "    x = np.arange(5)\n"
    "    ax.plot(x, x, color='tab:blue', label='A')\n"
    "    ax2 = ax.twinx()\n"
    "    ax2.plot(x, x ** 2, color='tab:red', label='B')\n"
    "    ax.set_xlabel('t (s)')\n"
    "    ax.set_ylabel('A (mV){lkw}')\n"
    "    ax2.set_ylabel('B (mA){rkw}')\n"
    "{extra}"
    "    fig.savefig('twin.png')\n"
)


@needs_worker
@pytest.mark.parametrize(
    ("lkw", "rkw", "extra", "want"),
    [
        # 右轴标签着了左轴系列的色：报，主语是右轴标签
        ("", "', color='tab:blue", "", ("axes_1.ylabel", ["label"])),
        # 刻度字也着错：label + ticks
        (
            "",
            "', color='tab:blue",
            "    ax2.tick_params(axis='y', labelcolor='tab:blue')\n",
            ("axes_1.ylabel", ["label", "ticks"]),
        ),
        # 只有刻度字着错：主语是那根轴的第一个刻度字（画出来的元素，问题面板点得到）
        (
            "",
            "",
            "    ax2.tick_params(axis='y', labelcolor='tab:blue')\n",
            ("axes_1.yticklabels_", ["ticks"]),
        ),
        # 着对了 / 没着色：不报
        ("', color='tab:blue", "', color='tab:red", "", None),
        ("", "", "", None),
        # 着了一种谁都不是的颜色：不报（不撞别的系列）
        ("", "', color='green", "", None),
    ],
)
def test_twin_axis_color(tmp_path, lkw, rkw, extra, want):
    script = _TWIN.format(lkw=lkw, rkw=rkw, extra=extra)
    m = _render(_write(tmp_path, script), "figure.py", "twin")
    rels = sorted((r["from"], r["to"], r.get("side")) for r in _rels(m, "series->axis"))
    assert rels == [
        ("axes_0.lines_0", "axes_0", "left"),
        ("axes_1.lines_0", "axes_1", "right"),
    ], rels
    found = _findings(m, "twin-axis-color-mismatch")
    if want is None:
        assert found == [] and _relation_issues(m) == []
        return
    assert [(f["props"], f["other"]) for f in found] == [(want[1], "axes_0.lines_0")]
    assert found[0]["subject"].startswith(want[0]), found[0]["subject"]
    assert [i["id"] for i in _relation_issues(m)] == ["twin-axis-color-mismatch"]


@needs_worker
def test_single_axes_has_no_series_axis_relations(tmp_path):
    m = _render(_copy(TUTORIAL, tmp_path), "fig1_kinetics.py", "Fig1_kinetics")
    assert _rels(m, "series->axis") == []


@needs_worker
def test_unit_facts_are_inferred_and_conservative(tmp_path):
    body = (
        "    fig, (a, b, c) = plt.subplots(1, 3, figsize=(6, 2))\n"
        "    a.plot([0, 1], [0, 1]); a.set_xlabel('Time'); a.set_ylabel('Signal (mV)')\n"
        "    b.bar(['x', 'y'], [1, 2]); b.set_xlabel('Treatment'); b.set_ylabel('Cell count')\n"
        "    c.plot([0, 1], [0, 1]); c.set_xlabel('Wavelength / nm'); c.set_ylabel('Current')\n"
        "    d = fig.add_axes([0.1, 0.1, 0.1, 0.1]); d.plot([0, 1], [0, 1])\n"
        "    d.set_xlabel('Concentration'); d.set_ylabel('Phase')\n"
        "    fig.savefig('u.png')\n"
    )
    m = _render(_write(tmp_path, body), "figure.py", "u")
    found = sorted(f["subject"] for f in _findings(m, "axis-unit-missing"))
    # Concentration 里有 ratio、Phase 以 ph 开头：单位词按整词认，不吞掉它们
    assert found == ["axes_0.xlabel", "axes_2.ylabel", "axes_3.xlabel", "axes_3.ylabel"], found
    assert all(f["confidence"] == "inferred" for f in _findings(m, "axis-unit-missing"))
    assert _relation_issues(m) == []


_PANELS = (
    "    fig, axs = plt.subplots(2, 2, figsize=(4, 4))\n"
    "    for ax, lab in zip(axs.flat, {labels!r}):\n"
    "        ax.plot([0, 1], [0, 1])\n"
    "        ax.text(-0.2, 1.05, lab, transform=ax.transAxes{kw})\n"
    "    axs[0, 0].text(0.5, 0.5, 'Q')\n"  # 数据坐标里的单个字母（标点）不算编号
    "    fig.savefig('p.png')\n"
)


@needs_worker
@pytest.mark.parametrize(
    ("labels", "kw", "want"),
    [
        (["a", "b", "c", "d"], "", None),
        (["(a)", "(b)", "(c)", "(d)"], ", fontweight='bold'", None),
        (["a", "b", "d", "e"], "", ["gap"]),
        (["a", "b", "b", "c"], "", ["duplicate"]),
        (["b", "a", "c", "d"], "", ["order"]),
        (["a", "B", "c", "d"], "", ["case"]),
        (["(a)", "b", "c", "d"], "", ["brackets"]),
    ],
)
def test_panel_labels(tmp_path, labels, kw, want):
    m = _render(_write(tmp_path, _PANELS.format(labels=labels, kw=kw)), "figure.py", "p")
    found = _findings(m, "panel-label-inconsistent")
    if want is None:
        assert found == []
    else:
        assert [f["props"] for f in found] == [want]
        assert found[0]["confidence"] == "inferred"
        assert any("子图编号" in ln for ln in figure_facts.figure_facts(m))
    assert _relation_issues(m) == []


def test_clip_check_skips_oversized_arrays_before_converting(monkeypatch):
    """超过 `MAX_CLIP_VALUES` 的数组在转 float64 之前就放弃（Codex P2：大图不许多拷两份）。"""
    figrelations = _figrelations()
    import numpy as np
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import Normalize

    monkeypatch.setattr(figrelations, "MAX_CLIP_VALUES", 100)
    m = ScalarMappable(norm=Normalize(0, 5))
    m.set_array(np.zeros((20, 20), dtype=np.float32))
    calls = []
    real = np.ma.asarray
    monkeypatch.setattr(np.ma, "asarray", lambda *a, **k: calls.append(1) or real(*a, **k))

    class _Cb:
        extend = "neither"

    assert figrelations._clip_sides(_Cb(), m) is None
    assert calls == []


# ------------------------------ 第 3 期：标注箭头 ↔ 目标 ------------------------------
_ARROWS = """    fig, ax = plt.subplots(figsize=(5, 4))
    x = np.linspace(0, 3, 60)
    ax.plot(x, x ** 2, label="fit")
    ax.annotate("on", xy=(2, 4), xytext=(2.0, 0.6), arrowprops=dict(arrowstyle="->"))
    ax.annotate("hidden", xy=(10, 4), xytext=(2.0, 1.4), arrowprops=dict(arrowstyle="->"))
    ax.annotate("outside", xy=(10, 4), xytext=(2.0, 2.2), arrowprops=dict(arrowstyle="->"),
                annotation_clip=False)
    ax.annotate("blank", xy=(0.4, 8.5), xytext=(1.5, 2), arrowprops=dict(facecolor="k", shrink=0.05))
    ax.annotate("edge", xy=(3, 9), xytext=(1.2, 0.5), arrowprops=dict(arrowstyle="->"))
    # 无头 / 双头：标尺、显著性横线一类，不问它指没指到数据
    ax.annotate("", xy=(0.3, 9.3), xytext=(1.2, 9.3), arrowprops=dict(arrowstyle="<->"))
    # 目标不是数据坐标：不认
    ax.annotate("frac", xy=(0.1, 0.9), xycoords="axes fraction", xytext=(1.5, 3),
                arrowprops=dict(arrowstyle="->"))
    # 文字没箭头：不认
    ax.annotate("plain", xy=(10, 2))
    # 指着图内的文字框：是「指向另一元素」，不算空白
    ax.text(0.2, 3.5, "region A")
    ax.annotate("to text", xy=(0.35, 3.6), xytext=(2.4, 3.2), arrowprops=dict(arrowstyle="->"))
    ax.set_xlim(0, 3)
    ax.set_ylim(0, 10)
    fig.savefig("a.png")
"""


def _arrow(m: dict, n: int) -> str:
    return f"axes_0.texts_{n}.arrow"


@needs_worker
def test_annotation_targets(tmp_path):
    m = _render(_write(tmp_path, _ARROWS), "figure.py", "a")
    outside = {f["subject"]: f for f in _findings(m, "annotation-target-outside")}
    # 默认 annotation_clip：整条没画 → 主语是所在子图，箭头记在 other；画出来的那条主语是箭头
    assert set(outside) == {"axes_0", _arrow(m, 2)}, outside
    assert outside["axes_0"]["props"] == ["hidden"]
    assert outside["axes_0"]["other"] == _arrow(m, 1)
    assert outside[_arrow(m, 2)]["props"] == ["outside"]
    assert all(f["confidence"] == "certain" for f in outside.values())
    blank = _findings(m, "annotation-target-blank")
    assert [f["subject"] for f in blank] == [_arrow(m, 3)]
    assert blank[0]["confidence"] == "inferred"
    rels = {
        (r["from"], r["to"])
        for r in m["relations"]["relations"]
        if r["type"] == "annotation->target"
    }
    assert (_arrow(m, 0), "axes_0.lines_0") in rels
    assert (_arrow(m, 4), "axes_0.lines_0") in rels
    assert all(
        r["confidence"] == "inferred"
        for r in m["relations"]["relations"]
        if r["type"] == "annotation->target"
    )
    # 问题面板只收确定档的两条；同一面板并成一条（sink 按检查 id 合并），文案取更严重的「没画出来」
    issues = _relation_issues(m)
    assert [(i["id"], sorted(i["gids"])) for i in issues] == [
        ("annotation-target-outside", sorted(["axes_0", _arrow(m, 2)]))
    ]
    assert issues[0]["message"]["key"] == "annotationTargetHidden"
    facts = "\n".join(figure_facts.figure_facts(m))
    assert "「hidden」" in facts and "annotation_clip=False" in facts
    assert "「outside」" in facts
    assert "「blank」" in facts and "没有指到" in facts
    for quiet in ("「on」", "「edge」", "「frac」", "「plain」", "「to text」"):
        assert quiet not in facts, quiet


@needs_worker
def test_annotation_blank_is_not_judged_over_images(tmp_path):
    """坐标区里有图像：整片都可能是数据，「指向空白」认不准就不认；越界照样是确定的。"""
    body = """    fig, ax = plt.subplots()
    ax.imshow(np.random.default_rng(0).random((8, 8)), extent=(0, 8, 0, 8))
    ax.annotate("cell", xy=(6, 6), xytext=(1, 1), arrowprops=dict(arrowstyle="->"))
    ax.annotate("far", xy=(20, 6), xytext=(1, 2), arrowprops=dict(arrowstyle="->"), annotation_clip=False)
    fig.savefig("a.png")
"""
    m = _render(_write(tmp_path, body), "figure.py", "a")
    assert _findings(m, "annotation-target-blank") == []
    assert [f["props"] for f in _findings(m, "annotation-target-outside")] == [["outside"]]


# ------------------------------ 第 3 期：显著性标记 ↔ 组 ------------------------------
_SIG = """    fig, ax = plt.subplots(figsize=(5, 4))
    ax.bar([0, 1, 2], [3, 4, 5], color="0.7")
    ax.plot([0, 0, 1, 1], [5.2, 5.5, 5.5, 5.2], color="k")
    ax.text(0.5, 5.5, "*", ha="center", va="bottom")
    ax.plot([1, 1, 2.7, 2.7], [6.2, 6.5, 6.5, 6.2], color="k")
    ax.text(1.85, 6.5, "**", ha="center", va="bottom")
    ax.plot([0, 2], [7.5, 7.5], color="k")
    ax.text(1, 7.5, "ns", ha="center", va="top")
    ax.annotate("", xy=(0, 8.5), xytext=(2, 8.5), arrowprops=dict(arrowstyle="-"))
    ax.text(1, 8.6, "p < 0.01", ha="center", va="bottom")
    ax.set_ylim(0, 10)
    fig.savefig("s.png")
"""


@needs_worker
def test_significance_markers(tmp_path):
    m = _render(_write(tmp_path, _SIG), "figure.py", "s")
    found = {f["subject"]: f for f in _findings(m, "significance-marker-misplaced")}
    assert {k: v["props"] for k, v in found.items()} == {
        "axes_0.texts_1": ["off_group"],  # ** 的横线右端在 2.7，没有柱
        "axes_0.texts_2": ["below_line"],  # ns 用 va="top" 挂在横线下面
    }
    assert found["axes_0.texts_1"]["other"] == "axes_0.lines_1"
    assert all(f["confidence"] == "inferred" for f in found.values())
    groups = sorted(
        (r["from"], r["side"], r["to"])
        for r in m["relations"]["relations"]
        if r["type"] == "significance->groups"
    )
    assert ("axes_0.texts_0", "left", "axes_0.barseries_0.bar_0") in groups
    assert ("axes_0.texts_0", "right", "axes_0.barseries_0.bar_1") in groups
    # 注释画的无头横线也认
    assert ("axes_0.texts_4", "right", "axes_0.barseries_0.bar_2") in groups
    assert not any(g[0] == "axes_0.texts_1" and g[1] == "right" for g in groups)
    facts = "\n".join(figure_facts.figure_facts(m))
    assert "「**」" in facts and "「ns」" in facts
    assert "「*」" not in facts and "「p < 0.01」" not in facts
    assert _relation_issues(m) == []


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (
            # 两条横线都在星号下方 1.5 个字高内：配对有歧义，什么都不说
            """    ax.plot([0, 2.7], [5.75, 5.75], color="k")
    ax.plot([0, 2.7], [5.9, 5.9], color="k")
    ax.text(1, 5.95, "*", ha="center", va="bottom")
""",
            "ambiguous",
        ),
        (
            # 两端落在同一根柱上：是柱顶的帽，不是比较横线
            """    ax.plot([0.8, 1.2], [4.3, 4.3], color="k")
    ax.text(1, 4.3, "*", ha="center", va="top")
""",
            "cap",
        ),
        (
            # 有图例标签的水平线是数据，不是显著性横线
            """    ax.plot([0, 2.7], [5.5, 5.5], color="k", label="threshold")
    ax.text(1, 5.5, "*", ha="center", va="top")
""",
            "labelled",
        ),
    ],
)
@needs_worker
def test_significance_says_nothing_when_unsure(tmp_path, body, why):
    full = (
        """    fig, ax = plt.subplots()
    ax.bar([0, 1, 2], [3, 4, 5], color="0.7")
"""
        + body
        + """    ax.set_ylim(0, 8)
    fig.savefig("s.png")
"""
    )
    m = _render(_write(tmp_path, full), "figure.py", "s")
    assert _findings(m, "significance-marker-misplaced") == [], why


@needs_worker
def test_significance_without_bars_never_says_off_group(tmp_path):
    """箱线图 / 散点的「组」在哪认不准：没有竖直柱就不判端点，只看星号在不在横线上方。"""
    body = """    fig, ax = plt.subplots()
    ax.boxplot([[1, 2, 3, 4], [2, 3, 4, 5], [3, 4, 5, 6]])
    ax.plot([1, 1, 3.6, 3.6], [6.5, 6.8, 6.8, 6.5], color="k")
    ax.text(2.3, 6.8, "*", ha="center", va="bottom")
    ax.set_ylim(0, 8)
    fig.savefig("s.png")
"""
    m = _render(_write(tmp_path, body), "figure.py", "s")
    assert _findings(m, "significance-marker-misplaced") == []


@needs_worker
def test_annotation_on_a_step_line_is_not_blank(tmp_path):
    """阶梯线量画出来的台阶，不量数据点之间的斜线（Codex P2）：指在水平台阶上的箭头不算指向空白；对照组画成普通折线时才算。"""
    body = """    fig, (a, b) = plt.subplots(1, 2)
    for ax, kw in ((a, {"drawstyle": "steps-post"}), (b, {})):
        ax.plot([0, 1], [0, 1], **kw)
        ax.annotate("step", xy=(0.5, 0), xytext=(0.1, 0.8), arrowprops=dict(arrowstyle="->"))
        ax.set_xlim(-0.2, 1.2)
        ax.set_ylim(-0.2, 1.2)
    fig.savefig("s.png")
"""
    m = _render(_write(tmp_path, body), "figure.py", "s")
    assert [f["axes"] for f in _findings(m, "annotation-target-blank")] == ["axes_1"]


@needs_worker
def test_annotation_blank_skips_what_it_does_not_measure(tmp_path):
    """孪生轴 / 嵌入小图 / 图例框里的东西这里不量：目标落进去就不判「指向空白」（只有对照那张报）。"""
    body = """    fig, axs = plt.subplots(1, 4, figsize=(12, 3))
    for ax in axs:
        ax.plot([0, 1], [0, 0.1], label="base")
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
    tw = axs[0].twinx()
    tw.plot([0, 1], [0.8, 0.8], color="C1")
    tw.set_ylim(0, 1)
    axs[0].annotate("twin", xy=(0.5, 0.8), xytext=(0.2, 0.4), arrowprops=dict(arrowstyle="->"))
    ins = axs[1].inset_axes([0.55, 0.55, 0.4, 0.4])
    ins.plot([0, 1], [0, 1])
    axs[1].annotate("inset", xy=(0.75, 0.75), xytext=(0.1, 0.4), arrowprops=dict(arrowstyle="->"))
    axs[2].legend(loc="upper left")
    axs[2].annotate("legend", xy=(0.08, 0.93), xytext=(0.5, 0.5), arrowprops=dict(arrowstyle="->"))
    axs[3].annotate("blank", xy=(0.5, 0.8), xytext=(0.2, 0.4), arrowprops=dict(arrowstyle="->"))
    fig.savefig("s.png")
"""
    m = _render(_write(tmp_path, body), "figure.py", "s")
    assert [f["detail"]["text"] for f in _findings(m, "annotation-target-blank")] == ["blank"]
