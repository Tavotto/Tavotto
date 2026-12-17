"""「所有字体改为 X pt」的确定性核对（`fontuniform` + 提交前 / `check` / 改后渲染三处接线）。

典型事故：Agent 只改了脚本开头的 rcParams，脚本里写死的 fontsize / labelsize 原样不动 → 图上字号大小不一。
合成脚本（2×2 子图 + rcParams + 多处写死字号 + 色条 + 图例 + 图内文字）走**真 worker 的真 manifest**，
Agent 用假的（直接给候选字节），永不调模型。"""

# ruff: noqa: F811
from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_convert,
    ai_figure_edit,
    ai_prompt_pack,
    ai_tasks,
    fontuniform,
)
from tests.test_ai_edit_check_app import world  # noqa: F401
from tests.test_changeplan_script import _real_render, cp as changeplan, plan_env, sc  # noqa: F401

# 用户的真实脚本不进仓库：这份是结构相同的合成脚本
SCRIPT = """import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

mpl.rcParams.update({'font.size': 8, 'axes.labelsize': 8, 'xtick.labelsize': 7, 'ytick.labelsize': 7,
                     'legend.fontsize': 6.3})


def main():
    x = np.linspace(0, 1, 20)
    fig, axs = plt.subplots(2, 2, figsize=(6, 5))
    for i, ax in enumerate(axs.flat):
        ax.plot(x, x * (i + 1), label='s%d' % i)
        ax.set_xlabel('time')
        ax.set_ylabel('signal')
        ax.set_title('panel %d' % i, fontsize=8)
        ax.text(0.1, 0.8, 'SECRETNOTE', fontsize=5.6, transform=ax.transAxes)
        ax.legend(fontsize=5.8)
    im = axs[0, 0].imshow(np.random.RandomState(0).rand(5, 5))
    cb = fig.colorbar(im, ax=axs[0, 0])
    cb.ax.tick_params(labelsize=6)
    plt.show()


if __name__ == '__main__':
    main()
"""
# 假 Agent 的两种结果：只改 rcParams / 连写死的一起改
ONLY_RCPARAMS = (
    SCRIPT.replace("'font.size': 8", "'font.size': 7")
    .replace("'axes.labelsize': 8", "'axes.labelsize': 7")
    .replace("'legend.fontsize': 6.3", "'legend.fontsize': 7")
)
ALL_CHANGED = (
    ONLY_RCPARAMS.replace("fontsize=8", "fontsize=7")
    .replace("fontsize=5.6", "fontsize=7")
    .replace("fontsize=5.8", "fontsize=7")
    .replace("labelsize=6", "labelsize=7")
)


# --------------------------------------------------------------------------- 识别规则（保守）
@pytest.mark.parametrize(
    "text, want",
    [
        ("所有字体改为7pt", 7.0),
        ("把图中全部文字统一成 6.5 磅", 6.5),
        ("请统一字号为7pt", 7.0),
        ("Make all fonts 7 pt", 7.0),
        ("set every text to 8pt", 8.0),
        ("所有文字设为 7 pt", 7.0),
        ("统一把全部 7pt 的字体", 7.0),
        # pt 后面紧跟汉字 / font 前面紧挨汉字：词边界只按 ASCII 判（付费用户原话）
        ("所有的字体都改为7pt大小", 7.0),
        ("把所有字体改为7pt大小", 7.0),
        ("所有font改为7pt", 7.0),
        ("所有字体改为7磅大小", 7.0),
        # 几件互不相干的要求写在一句里：按小句判，其余小句与文字无关就放过（来信 TVM-JR9W 的写法）
        ("字号统一 7 pt、坐标从 4.5 起、图例与注释框换位", 7.0),
        ("所有字体改为 7 pt，图例与注释框换位", 7.0),
        ("所有字体改为7pt，线宽改为2pt", 7.0),  # 另一小句是别的度量
        ("线宽 1 pt，所有字号 7 pt", 7.0),
        ("所有字体改为7pt，边距 7pt", 7.0),
    ],
)
def test_clear_uniform_size_instructions_are_recognised(text, want):
    assert fontuniform.target_pt(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "把标题改成 new",
        "字体改为7pt",  # 没有全称词
        "所有字体放大 2pt",  # 相对量
        "所有字体加大一点",
        "所有字体至少7pt",  # 下限
        "所有字体在6到8pt之间",
        "所有字体改为7pt，除了标题",  # 例外
        "只把标题改成7pt，所有其他不变",
        "所有刻度文字改为7pt",  # 点名某一类
        "所有字体改为7",  # 没有单位
        "所有字体改为7号",
        "all fonts bigger by 2 pt",
        "所有字体改为0.5pt",  # 离谱值不认
        # 数值修饰的不是字号 / 否定（Codex P1）
        "所有字体保持不变，间距改为7pt",
        "不要把所有字体改成7pt",
        "线宽改为1pt，所有字体不变",
        "所有字体不变，线宽设为 1 pt",
        "Don't change all fonts to 7 pt",
        "keep all fonts unchanged and set the spacing to 7 pt",
        "make all fonts not 7 pt",
        "把所有图的间距统一成7pt，字体不动",
        # 别的小句可能是给「全图统一」开的口子：一律不认
        "全图字号统一 7 pt，图例保持不变",
        "所有字体改为7pt，图例保持原字号",
        "所有字体改为7pt，标题 9 pt",
        "标题、轴标签和图例统一改为7pt",
        "所有字体改为7pt，把图放大一点",
        "所有字体改为7pt，统一8pt",
        # 点名某类文字、单位省略或说相对大小的小句（Codex P1）
        "all fonts 7pt, title size 12",
        "所有字体改为7pt，标题大一号",
        "所有字体改为7pt，图例字小一点",
        "所有字体改为7pt，标题12",
        "所有字体改为7pt，再大一号",
        "all fonts 7pt, size 9 for the rest",
    ],
)
def test_anything_ambiguous_is_not_recognised(text):
    assert fontuniform.target_pt(text) is None


# --------------------------------------------------------------------------- 真 manifest：内置执行器的 check
def _check(m, figs, new_src, pt):
    script = figs / "plot.py"
    script.write_text(SCRIPT, encoding="utf-8")
    ctx = next(iter(m.PROJECTS.values()))
    runner = m._convert_runner(ctx, "plot.py", with_manifests=True)
    baseline = runner(str(figs), "plot.py", None).get("manifests")
    assert baseline and "plot" in baseline
    cand = ai_figure_edit.create_candidate("fu1", script, figs, "plot.py")
    cand.target.write_text(new_src, encoding="utf-8")
    cand.extras.update({"runner": runner, "check_before": lambda: baseline})
    if pt:
        cand.extras["uniform_font_pt"] = pt
    return cand, ai_figure_edit.agent_check(
        cand, ai_convert.run_validation, data_change_allowed=True
    )


def test_check_catches_an_rcparams_only_edit_and_names_role_and_size(world):  # noqa: F811
    m, figs = world
    cand, (ok, report) = _check(m, figs, ONLY_RCPARAMS, 7.0)
    try:
        assert not ok and "font_size_not_uniform" in report, report
        # 写死的 5.6 / 5.8 / 6 / 8 都被点名：角色 + 当前字号 + 个数
        for needle in ("text 5.6 pt x4", "legend_text 5.8 pt x4", "title 8 pt x4"):
            assert needle in report, report
        assert "6 pt" in report  # 色条刻度
        assert "SECRETNOTE" not in report and "panel" not in report, "不带图内文字原文"
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


def test_check_lets_a_complete_edit_through(world):  # noqa: F811
    m, figs = world
    cand, (ok, report) = _check(m, figs, ALL_CHANGED, 7.0)
    try:
        assert ok, report
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


def test_without_a_recognised_size_the_check_does_not_look_at_fonts(world):  # noqa: F811
    m, figs = world
    cand, (ok, report) = _check(m, figs, ONLY_RCPARAMS, None)
    try:
        assert ok and "font_size_not_uniform" not in report, report
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


# --------------------------------------------------------------------------- 真 manifest：提交前检查 + 有界修正文字（CLI 连接也走这条）
def _precommit(m, figs, new_src):
    script = figs / "plot.py"
    script.write_text(SCRIPT, encoding="utf-8")
    ctx = next(iter(m.PROJECTS.values()))
    runner = m._convert_runner(ctx, "plot.py", with_manifests=True)
    cand = ai_figure_edit.create_candidate("fu2", script, figs, "plot.py")
    cand.target.write_text(new_src, encoding="utf-8")
    cand.extras.update(
        {
            "runner": runner,
            "dependency_validation": ai_convert.run_validation,
            "uniform_font_pt": 7.0,
        }
    )
    run = type("R", (), {"cancel_event": None})()
    run.used = {"corrections": 0}
    run.envelope = type("E", (), {"budget": type("B", (), {"limit": lambda self, k: 1})()})()
    return run, cand, ai_figure_edit.ADAPTER.verify("precommit", run, cand)


def test_precommit_fails_an_rcparams_only_edit_and_the_correction_carries_the_report(world):  # noqa: F811
    m, figs = world
    run, cand, checks = _precommit(m, figs, ONLY_RCPARAMS)
    try:
        failed = [c for c in checks if c.verdict == "failed"]
        assert [(c.id, c.reason_code) for c in failed] == [("font.uniform", "size_uneven")]
        fix = ai_figure_edit.ADAPTER.correction(run, failed)
        assert fix is not None and "text 5.6 pt" in fix["prompt"], fix
        assert "SECRETNOTE" not in fix["prompt"]
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


def test_precommit_passes_a_complete_edit(world):  # noqa: F811
    m, figs = world
    _run, cand, checks = _precommit(m, figs, ALL_CHANGED)
    try:
        assert all(c.verdict in ("verified", "not_applicable") for c in checks), checks
        assert any(c.id == "font.uniform" and c.verdict == "verified" for c in checks)
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


# --------------------------------------------------------------------------- app 接线：目标值进 hooks、改后渲染仍不齐就如实失败
def _man_fonts(hidden=(), empty=(), **sizes):
    out = []
    for g, v in sizes.items():
        fields = [{"prop": "fontsize", "value": v}]
        if g in hidden:
            fields.append({"prop": "visible", "value": False})
        if g in empty:
            fields.append({"prop": "text", "value": "  "})
        out.append({"gid": g, "role": "text", "editable": fields})
    return {"elements": out}


def test_final_render_still_gives_a_plan_with_coverage_when_sizes_are_uneven(
    sc, monkeypatch, tmp_path
):  # noqa: F811
    m, _client, _figs, state = sc
    ok = {"fig": _man_fonts(a=7.0, b=7.0)}
    png, _confirm, _after, cov = _real_render(m, state, monkeypatch, tmp_path, ok, ok, font_pt=7.0)
    assert png and cov == [
        {"comment_id": "a1", "prop": "fontsize", "value": 7.0, "matched": 2, "reached": 2}
    ], "做过核对就总带，全部达到时 reached == matched"
    bad = {"fig": _man_fonts(a=7.0, b=5.6, c=5.6)}
    png, _confirm, _after, cov = _real_render(
        m, state, monkeypatch, tmp_path, bad, bad, font_pt=7.0
    )
    assert png, "没统一也照常出方案，不再整张失败"
    assert cov == [
        {"comment_id": "a1", "prop": "fontsize", "value": 7.0, "matched": 3, "reached": 1}
    ]
    # 没有目标字号就不核
    assert _real_render(m, state, monkeypatch, tmp_path, bad, bad)[3] is None


def test_coverage_is_measured_on_the_card_after_figure_with_the_users_b0_override(
    sc, monkeypatch, tmp_path
):
    """B0 把标题设成 10 pt、候选脚本里其余全是 7：影子运行的 manifest（不带 override）全是 7，但卡片上的「改后」图标题是 10，不能报全部达到。"""
    m, _client, _figs, state = sc
    shadow = {"fig": _man_fonts(title=7.0, a=7.0, b=7.0)}  # 候选脚本自己的构建产物：全 7
    card = _man_fonts(title=10.0, a=7.0, b=7.0)  # 套了 B0 的快照
    _png, _confirm, _after, cov = _real_render(
        m, state, monkeypatch, tmp_path, shadow, shadow, font_pt=7.0, snap_man=card
    )
    assert cov == [
        {"comment_id": "a1", "prop": "fontsize", "value": 7.0, "matched": 3, "reached": 2}
    ]
    # 对照：快照里也全是 7 才算全部达到
    _png, _confirm, _after, cov = _real_render(
        m, state, monkeypatch, tmp_path, shadow, shadow, font_pt=7.0, snap_man=shadow["fig"]
    )
    assert cov[0]["matched"] == cov[0]["reached"] == 3


def test_hidden_and_empty_texts_count_neither_as_matched_nor_as_reached():
    man = {"fig": _man_fonts(hidden=("h",), empty=("e",), a=7.0, b=5.6, h=5.6, e=5.6)}
    assert fontuniform.coverage(man, 7.0) == (2, 1)
    assert [(i["role"], i["size"], i["count"]) for i in fontuniform.uneven(man, 7.0)] == [
        ("text", 5.6, 1)
    ]
    only_hidden = {"fig": _man_fonts(hidden=("h",), empty=("e",), h=5.6, e=5.6)}
    assert fontuniform.coverage(only_hidden, 7.0) == (0, 0)
    assert fontuniform.uneven(only_hidden, 7.0) == []


HIDDEN_TICKS = SCRIPT.replace(
    "    plt.show()",
    "    for ax in axs.flat:\n        ax.tick_params(labelleft=False, labelbottom=False)\n    plt.show()",
).replace(
    "'xtick.labelsize': 7, 'ytick.labelsize': 7", "'xtick.labelsize': 5, 'ytick.labelsize': 5"
)


def test_real_manifest_hidden_tick_labels_do_not_trigger_the_check(world):  # noqa: F811
    """刻度文字关了显示（`labelbottom=False`）的轴，刻度字号再不对也不算、不触发修正；其余文字都改对了就通过。"""
    m, figs = world
    src = (
        ALL_CHANGED.replace(
            "    plt.show()",
            "    for ax in axs.flat:\n        ax.tick_params(labelleft=False, labelbottom=False)\n"
            "    plt.show()",
        )
        .replace(
            "'xtick.labelsize': 7, 'ytick.labelsize': 7",
            "'xtick.labelsize': 5, 'ytick.labelsize': 5",
        )
        .replace("labelsize=7", "labelsize=7")
    )
    cand, (ok, report) = _check(m, figs, src, 7.0)
    try:
        # 色条刻度仍显示且已是 7：只有 4 个子图的刻度被隐藏
        assert ok, report
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


def test_precommit_asks_for_one_correction_only_then_lets_the_plan_through(world):  # noqa: F811
    m, figs = world
    run, cand, checks = _precommit(m, figs, ONLY_RCPARAMS)
    try:
        run.used = {"corrections": 0}
        run.envelope = type("E", (), {"budget": type("B", (), {"limit": lambda self, k: 1})()})()
        cand.extras.pop("font_uniform_tried", None)  # _precommit 的那次校验已经报过一次
        first = ai_figure_edit.ADAPTER.verify("precommit", run, cand)
        assert [(c.id, c.verdict) for c in first if c.id == "font.uniform"] == [
            ("font.uniform", "failed")
        ]
        again = ai_figure_edit.ADAPTER.verify("precommit", run, cand)
        assert [(c.verdict, c.reason_code) for c in again if c.id == "font.uniform"] == [
            ("not_applicable", "uneven_after_correction")
        ]
        assert ai_tasks.precommit_admits(again)
        # 修正预算没有了：第一次就不拦
        cand.extras.pop("font_uniform_tried")
        run.used = {"corrections": 1}
        spent = ai_figure_edit.ADAPTER.verify("precommit", run, cand)
        assert ai_tasks.precommit_admits(spent)
    finally:
        ai_figure_edit.remove_candidate(cand.dir)


def test_the_plan_carries_the_coverage_fact_at_top_level(sc):  # noqa: F811
    from tests.test_changeplan_script import _make

    _m, client, _figs, state = sc
    cov = [{"comment_id": "a1", "prop": "fontsize", "value": 7.0, "matched": 40, "reached": 31}]
    state["coverage"] = cov
    assert _make(client)["plan"]["coverage"] == cov
    state["coverage"] = None
    assert "coverage" not in _make(client)["plan"]


@pytest.mark.parametrize(
    "instruction, want",
    [("所有字体改为7pt", 7.0), ("把标题改成 new", None), ("所有字体放大 2pt", None)],
)
def test_only_a_clear_instruction_puts_the_target_into_the_task_hooks(sc, instruction, want):  # noqa: F811
    from tests.test_changeplan_script import _make

    _m, client, _figs, state = sc
    _make(client, instruction=instruction)
    hooks = state["runs"][0][3]["task_hooks"]
    assert hooks.get("uniform_font_pt") == want


def test_the_font_note_is_attached_only_when_the_instruction_mentions_fonts():
    note = ai_prompt_pack.font_literals_note()
    assert "rcParams" in note and "fontsize" in note and "labelsize" in note
    assert fontuniform.mentions_font("所有字体改为7pt") and fontuniform.mentions_font(
        "make fonts 7 pt"
    )
    assert fontuniform.mentions_font("全部改为7pt大小")  # pt 紧挨汉字
    assert not fontuniform.mentions_font("把标题改成 new") and not fontuniform.mentions_font(None)
    assert not fontuniform.mentions_font("adapt the layout")  # 单词里的 pt 不算


# --------------------------------------------------------------------------- 统一字体（族）：只核正文文字，公式不核
@pytest.mark.parametrize(
    "text, want",
    [
        ("所有字体改为 Times New Roman", "Times New Roman"),
        ("所有字体都改成Times New Roman", "Times New Roman"),
        ("统一字体为 times", "Times New Roman"),
        ("全部字体统一用 arial", "Arial"),
        ("change all fonts to Helvetica", "Arial"),  # 同组替身按规范名
        ("所有字体改为 Times New Roman，7pt", "Times New Roman"),
        ("所有字体改为 DejaVu Sans Mono", "DejaVu Sans Mono"),  # 长名字不被短名字截短
        ("所有字体改为 Times New Roman、图例与注释框换位", "Times New Roman"),  # 另一小句与文字无关
        (
            "所有字体改为 Times New Roman\n线宽改为1pt",
            "Times New Roman",
        ),  # 多行输入（Codex P2：曾 KeyError）
    ],
)
def test_clear_uniform_family_instructions_are_recognised(text, want):
    assert fontuniform.target_family(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "字体改为 Arial",  # 没有全称词
        "把所有 Arial 改成 Times New Roman",  # 两种字体
        "所有字体不要用 Arial",  # 否定
        "所有标题字体改为 Arial",  # 点名某一类
        "所有字体改为 Comic Neue",  # 闭集外的名字不认
        "change all fonts to Arial Black",  # 闭集外的全名不认成前缀 Arial（Codex P2）
        "所有字体改为 Arial Narrow",
        "所有字体改为7pt",  # 没有字体名
        "所有字体改为 Times New Roman，标题用 Arial",
        "所有字体改为 Times New Roman，图例保持不变",
    ],
)
def test_anything_unclear_about_the_family_is_not_recognised(text):
    assert fontuniform.target_family(text) is None


def test_a_family_named_in_the_same_sentence_no_longer_hides_the_size():
    """「所有字体改为 Times New Roman，7pt」：字体名夹在中间时字号也认得出（之前整句不认、字号核对一起跳过）。"""
    for text in (
        "所有字体改为 Times New Roman，7pt",
        "所有字体改为Times New Roman 7pt",
        "change all fonts to Times New Roman, 7 pt",
    ):
        assert fontuniform.target_pt(text) == 7.0, text


def _fam_el(gid, family, role="text", text="x", math=None):
    el = {
        "gid": gid,
        "role": role,
        "editable": [
            {"prop": "fontsize", "value": 7.0},
            {"prop": "fontfamily", "value": family},
            {"prop": "text", "value": text},
        ],
    }
    if math:
        el["math_face"] = math
    return el


def _fam_man(*els, installed=("Times New Roman", "Arial", "DejaVu Sans")):
    return {"fig": {"font_families": list(installed), "elements": list(els)}}


def test_family_check_flags_only_what_is_certainly_another_font():
    man = _fam_man(
        _fam_el("a", "serif"),  # 泛称、与目标同一大类：看不出，不算
        _fam_el("b", "Times New Roman"),
        _fam_el("c", "Nimbus Roman"),  # 度量兼容的替身：算同一种
        _fam_el("d", "monospace"),  # 不同大类：确定没改到
        _fam_el("e", "monospace"),
        _fam_el("f", "Arial", role="title"),
        _fam_el("g", "serif", role="axis_label", text="$\\eta_c$", math="STIXGeneral"),  # 公式不核
        _fam_el("h", "sans-serif", text="  "),  # 空文字不算
        _fam_el(
            "i", "sans-serif", text="$x$", math="STIXGeneral"
        ),  # 纯公式：不同大类也不核（Codex P2）
        _fam_el("j", "sans-serif", role="ticks", text="$10^{2}$ $10^{3}$", math="STIXGeneral"),
    )
    items = fontuniform.uneven_family(man, "Times New Roman")
    assert items == [
        {"role": "text", "family": "monospace", "count": 2, "gids": ["d", "e"]},
        {"role": "title", "family": "Arial", "count": 1, "gids": ["f"]},
    ]
    # 正文与公式混排的照常核：正文部分用的是正文字体
    mixed = _fam_man(_fam_el("m", "sans-serif", text="Speed $v$ (m/s)", math="STIXGeneral"))
    assert fontuniform.uneven_family(mixed, "Times New Roman")[0]["gids"] == ["m"]
    text = fontuniform.report_family(items, "Times New Roman")
    assert "font_family_not_uniform" in text and "monospace" in text and "eta_c" not in text
    assert "x2" in text


def test_family_check_stays_silent_when_the_font_is_not_installed():
    """没装的字体 Agent 怎么改都画不出来：整条不核，不白费那一轮修正。"""
    man = _fam_man(_fam_el("d", "monospace"), installed=("DejaVu Sans",))
    assert fontuniform.uneven_family(man, "Times New Roman") == []
    assert fontuniform.report_family([], "Times New Roman") == ""


def test_family_target_goes_into_the_task_hooks(sc):  # noqa: F811
    from tests.test_changeplan_script import _make

    _m, client, _figs, state = sc
    _make(client, instruction="所有字体改为 Times New Roman，7pt")
    hooks = state["runs"][0][3]["task_hooks"]
    assert hooks.get("uniform_font_family") == "Times New Roman"
    assert hooks.get("uniform_font_pt") == 7.0


FAMILY_SCRIPT = SCRIPT.replace(
    "mpl.rcParams.update({'font.size': 8,",
    "mpl.rcParams.update({'font.family': 'sans-serif', 'font.size': 8,",
).replace("transform=ax.transAxes)", "transform=ax.transAxes, family='monospace')")


def test_precommit_names_a_family_only_miss_as_family_uneven(world):  # noqa: F811
    """真 worker 的真 manifest：图内文字写死了 monospace，目标是一定装着的 DejaVu Sans（matplotlib 自带）。"""
    m, figs = world
    script = figs / "plot.py"
    script.write_text(SCRIPT, encoding="utf-8")
    ctx = next(iter(m.PROJECTS.values()))
    runner = m._convert_runner(ctx, "plot.py", with_manifests=True)
    cand = ai_figure_edit.create_candidate("fu3", script, figs, "plot.py")
    cand.target.write_text(FAMILY_SCRIPT, encoding="utf-8")
    cand.extras.update(
        {
            "runner": runner,
            "dependency_validation": ai_convert.run_validation,
            "uniform_font_family": "DejaVu Sans",
        }
    )
    run = type("R", (), {"cancel_event": None})()
    run.used = {"corrections": 0}
    run.envelope = type("E", (), {"budget": type("B", (), {"limit": lambda self, k: 1})()})()
    try:
        checks = ai_figure_edit.ADAPTER.verify("precommit", run, cand)
        failed = [c for c in checks if c.verdict == "failed"]
        assert [(c.id, c.reason_code) for c in failed] == [("font.uniform", "family_uneven")]
        fix = ai_figure_edit.ADAPTER.correction(run, failed)
        assert fix is not None and "字体没有统一" in fix["prompt"], fix
        assert "text 'monospace' x4" in fix["prompt"], fix["prompt"]
        assert "SECRETNOTE" not in fix["prompt"]
    finally:
        ai_figure_edit.remove_candidate(cand.dir)
