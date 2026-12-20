"""第 2 步用例集（`recommend_cases.json`）格式良好：闭集取值合法、准则 id 存在且 `forbidden` 只引 firm / strong、最小对结构相同、三档理由合 G-039。
只校验形状，**不**断言 `expressible`（事后量的，下一个实现功能的代理会让它变）。不联网、不调模型。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "support"))

import data_figure_recommend as RC  # noqa: E402

from tavotto.engine import ai_data_recipe as recipe_mod  # noqa: E402

CASES = RC.load_recommend_cases()


def test_the_set_has_the_promised_shape():
    tiers = [c["tier"] for c in CASES]
    assert len(CASES) == 43  # 2026-12-17 加 RC-H10 相关系数矩阵、RC-H11 距离矩阵
    assert tiers.count("pair") >= 24 and tiers.count("plain") >= 8 and tiers.count("hard") >= 9
    assert len({c["pair"]["id"] for c in CASES if c["tier"] == "pair"}) >= 12
    assert {c["lang"] for c in CASES} == {"zh", "en", "mixed"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_is_well_formed(case, tmp_path):
    RC.check_case_shape(case, tmp_path)


def test_pairs_have_identical_structure_and_different_answers(tmp_path):
    RC.check_pairs(CASES, tmp_path)


def test_coded_methods_are_exactly_the_default_candidate_codes():
    assert set(RC.methods_by_status("coded")) == set(recipe_mod.CANDIDATE_CODES)


def test_method_families_and_statuses_are_consistent():
    for method, (status, family, _title) in RC.METHODS.items():
        assert status in RC.COMMON_STATUSES, method
        assert family in recipe_mod.FAMILIES, method
        if status in ("coded", "legal_uncoded", "missing"):
            continue
        assert not recipe_mod.renderable(family), method  # no_template = 族有规则、没有模板
    for method in RC.methods_by_status("coded") + RC.methods_by_status("legal_uncoded"):
        assert recipe_mod.renderable(RC.METHODS[method][1]), method


def test_guidance_table_covers_the_54_entries():
    assert len(RC.GUIDANCE_STRENGTH) == 54
    assert set(RC.GUIDANCE_STRENGTH.values()) <= {"firm", "strong", "preference", "inference"}


def test_classify_maps_default_candidates_back_to_their_codes(tmp_path):
    """每个 `default_candidates` 实际给出的候选，归到的画法 id 与它的 `title_code` 一致（`classify` 不靠字符串，但对这 14 个码必须对得上）。
    横轴按倍数取值时折线两个码自动用对数横轴（ADR 0178 修订 2026-12-11）：码不变，画法 id 多 `_logx`——只认这一种差别。"""
    for case in CASES:
        run = RC.rules_run(case, tmp_path / case["id"])
        for method, title in zip(run["methods"], run["titles"], strict=True):
            want = {title, f"{title}_logx"} if title in ("line_points", "line_band") else {title}
            assert method in want, (case["id"], method, title)


def test_a_dose_axis_is_log_unless_it_holds_a_zero_control(tmp_path):
    """RC-P04A（0.01–1000 µM）第一张就是对数横轴；RC-H09 多了剂量 0 的对照，仍是线性、不丢点。"""
    tops = {
        case["id"]: RC.rules_run(case, tmp_path / case["id"])["recommended"]
        for case in CASES
        if case["id"] in ("RC-P04A", "RC-H09")
    }
    assert tops == {"RC-P04A": "line_band_logx", "RC-H09": "line_band"}


def test_ideal_column_roles_remove_every_recommended_forbidden_trend_line(tmp_path):
    """G-018（第 2 步之一）：把用例标准答案里每列的角色当「理想模型」回放（真的 `interpret`，不调模型）——被标推荐的 forbidden 折线类降到 0，且只动这几条。
        规则臂（没有模型）：RC-P03B / RC-H01 两列是同一个量，直接给 `scatter_identity`（ADR 0178 修订 2026-12-11）；另外两条的折线带因 `band_n_small`
    （几乎每个 x 只有一个值，ADR 0178 修订 2026-12-09）被拒，规则臂首选已回到散点加拟合线，不再是折线类。"""
    lines = {"line_points", "line_band", "line_points_logx", "line_band_logx", "line_units"}
    identity = ("RC-P03B", "RC-H01")  # 两列是同一个量：规则自己就不连线、给等比例散点 + y = x
    g018 = ("RC-P04B", "RC-N03")
    changed = []
    for case in CASES:
        base = RC.rules_run(case, tmp_path / "a" / case["id"])
        ideal = RC.rules_run(case, tmp_path / "b" / case["id"], ideal_roles=True)
        forb = {f["method"] for f in case.get("forbidden", [])}
        if ideal["recommended"] in forb:
            assert ideal["recommended"] not in lines, case["id"]
        if base["methods"] != ideal["methods"]:
            changed.append(case["id"])
    assert changed == list(g018) or sorted(changed) == sorted(g018), changed
    for cid in (*identity, *g018):
        case = next(c for c in CASES if c["id"] == cid)
        top = RC.rules_run(case, tmp_path / "c" / cid)["recommended"]
        want = "scatter_identity" if cid in identity else "scatter_fit"
        assert top == want, (cid, top)
        ideal = RC.rules_run(case, tmp_path / "d" / cid, ideal_roles=True)
        assert ideal["recommended"] == want and not set(ideal["methods"]) & lines


def test_tally_survives_a_filtered_run_with_only_one_side_of_a_pair():
    """`--only RC-P03B` 这样只跑一对里的一边：成对的统计只算两边都在的，不崩；那一条仍计入逐条合计（Codex 评审 #2159）。"""
    one = [c for c in CASES if c["id"] == "RC-P03B"]
    assert len(one) == 1 and one[0]["tier"] == "pair"
    t = RC.tally(RC.run_all(one))
    assert t["cases"] == 1
    whole = RC.tally(RC.run_all([c for c in CASES if c["id"] in ("RC-P03A", "RC-P03B")]))
    assert whole["cases"] == 2


def test_every_rules_candidate_is_in_its_legal_universe(tmp_path):
    """`legal_universe` 的约定：规则给出的每个候选必在合法全集里（全集是「现有模板画得出来的全部画法」，候选是它的子集）。
    新增一种取自现成误差列的画法却没进 `ERR_METHODS` 时它会走 `_shape`、得到 None，候选就跑到全集外面——这里逐条核全部用例（以前只有 A2 报告里一行「必须 0」的自检，没有断言）。"""
    for case in CASES:
        run = RC.rules_run(case, tmp_path / case["id"] / "run")
        uni, _role = RC.legal_universe(case, tmp_path / case["id"] / "uni")
        assert set(run["methods"]) <= uni, (case["id"], run["methods"], sorted(uni))
