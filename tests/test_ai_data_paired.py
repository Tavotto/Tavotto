# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""用户确认「同一批对象在两个条件下各测一次」后，第一张是配对连线（外部评审 2026-12-11 P6-1，ADR 0178 修订 2026-12-13）。

判据的主语：推荐那张图的画法与画进 PDF 的每一条连线 / 每个点；**没确认就逐字照旧**（不猜配对）。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_recipe as R, ai_data_template as T
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

LONG = (
    "subject_id,timepoint,weight_g\n"
    "M1,pre,24.2\nM1,post,22.2\nM2,pre,28.1\nM2,post,26.2\nM3,pre,23.0\nM3,post,20.6\n"
    "M4,pre,25.2\nM4,post,22.5\nM5,pre,24.5\nM5,post,21.2\nM6,pre,25.9\nM6,post,\n"
)


def run(project, text, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(client, render="lazy", understand=False, answers=answers).get_json()
    assert out["kind"] == "candidates", out
    return out


def codes(out):
    return [i["title_code"] for i in out["items"]]


def test_without_confirmation_nothing_changes(project):
    out = run(project, LONG, y="weight_g", group="timepoint")
    assert "paired_lines" not in codes(out)


def test_confirmed_pairs_draw_one_line_per_subject(project):
    _m, client, figs, _state = project
    out = run(project, LONG, y="weight_g", group="timepoint", design="paired")
    assert codes(out)[0] == "paired_lines", codes(out)
    first = out["items"][0]
    assert first["recommended"]
    thumb = client.get(first["thumbnail_url"])
    assert thumb.status_code == 200, thumb.get_data(as_text=True)[:300]
    done = commit(client, out["session"], first["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "paired_segments(d)" in script.read_text(encoding="utf-8")


def test_a_subject_missing_one_condition_has_a_point_but_no_line():
    header = ["subject_id", "timepoint", "weight_g"]
    rows = [r.split(",") for r in LONG.strip().splitlines()[1:]]
    d = T.paired_data(header, rows, "timepoint", "weight_g", "subject_id")
    assert d["levels"] == ["pre", "post"]
    segs = T.paired_segments(d)
    assert [u for u, _x, _y in segs] == ["M1", "M2", "M3", "M4", "M5"]
    assert segs[0][2] == [24.2, 22.2]
    xs, _ys = T.paired_points(d)
    assert len(xs) == 11  # M6 只有 pre 那一个点


@pytest.mark.parametrize(
    "text",
    [
        LONG.replace("M1,post,22.2", "M1,later,22.2"),  # 三个条件
        "subject_id,timepoint,weight_g\nM1,pre,1\nM1,post,2\nM2,pre,3\nM2,post,4\n",  # 只有两个完整对象
        LONG + "M1,pre,25.0\n",  # 同一对象同一条件两个值
    ],
    ids=["three_levels", "too_few_pairs", "duplicate"],
)
def test_data_that_is_not_a_clean_pairing_is_not_drawn_as_one(project, text):
    out = run(project, text, y="weight_g", group="timepoint", design="paired")
    assert "paired_lines" not in codes(out)


def test_a_paired_looking_table_is_asked_about_not_assumed(project):
    out = run(project, LONG, y="weight_g", group="timepoint")
    assert {"question_code": "pick_pairing", "answer": {"design": "unsure"}} in out["defaults"]
    assert codes(out)[0] != "paired_lines"


@pytest.mark.parametrize(
    "text",
    [
        "well_id,treatment,v\nW1,a,1\nW2,a,2\nW3,a,3\nW4,b,4\nW5,b,5\nW6,b,6\n",  # 每个编号只出现一次
        LONG.replace("pre", "a").replace("post", "b").replace("M3,b", "M3,c"),  # 三个条件
    ],
    ids=["independent_wells", "three_levels"],
)
def test_tables_that_do_not_look_paired_are_not_asked(project, text):
    y = "v" if text.startswith("well") else "weight_g"
    grp = "treatment" if text.startswith("well") else "timepoint"
    out = run(project, text, y=y, group=grp)
    assert not any(d["question_code"] == "pick_pairing" for d in out["defaults"])


def test_two_id_like_columns_still_pair_on_the_one_that_fits(project):
    # 笼号也像编号，但同一笼在同一时间点有两只：配对编号只能是 subject_id
    text = "subject_id,cage_id,timepoint,weight_g\n" + "".join(
        f"M{i},C{(i + 1) // 2},{tp},{20 + i + (0 if tp == 'pre' else -1)}\n"
        for i in range(1, 9)
        for tp in ("pre", "post")
    )
    out = run(project, text, y="weight_g", group="timepoint", design="paired")
    assert codes(out)[0] == "paired_lines", codes(out)


def test_without_lazy_rendering_the_pairing_question_is_asked(project):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(LONG, encoding="utf-8")
    out = propose(
        client, understand=False, answers={"y": "weight_g", "group": "timepoint"}
    ).get_json()
    assert out["kind"] == "ask" and out["question_code"] == "pick_pairing", out
    assert [o["code"] for o in out["options"]] == ["design_independent", "design_paired"]


def test_a_row_without_a_subject_id_is_reported_as_not_drawn(project):
    out = run(project, LONG + ",pre,99\n", y="weight_g", group="timepoint", design="paired")
    first = out["items"][0]
    assert first["title_code"] == "paired_lines"
    # LONG 里 M6 的 post 本来就是空的（1 行）；没有对象编号的那一行再记 1 行
    assert first["unplotted"]["count"] == 2, first.get("unplotted")


def test_subjects_missing_their_value_do_not_count_towards_the_question(project):
    # 4 个对象里 2 个缺后测的值：完整的只有 2 对，不够画配对，也就不问
    text = (
        "subject_id,timepoint,weight_g\n"
        "M1,pre,1\nM1,post,2\nM2,pre,3\nM2,post,4\nM3,pre,5\nM3,post,\nM4,pre,7\nM4,post,\n"
    )
    out = run(project, text, y="weight_g", group="timepoint")
    assert not any(d["question_code"] == "pick_pairing" for d in out["defaults"])


def test_a_faceted_pairing_from_the_model_is_dropped_not_crashed(tmp_path):
    """模型交的分面配对：规则认、模板只画不分面的长表 → 解析时就丢掉并带原因码。"""
    from tavotto.engine import ai_data_figure as adf, ai_data_model as M, ai_data_recipe as R

    rows = ["phase,mouse,site,v"] + [
        f"{ph},m{m},{site},{m}"
        for site in ("s1", "s2")
        for m in range(1, 6)
        for ph in ("pre", "post")
    ]
    (tmp_path / "t.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    profile = adf.profile_folder(tmp_path)
    values = adf.inspect_data_source(tmp_path / "t.csv", None, v2=True)
    faceted = {
        "table": "t.csv",
        "family": "paired",
        "layers": [{"mark": "paired_lines", "summary": "none", "role": "main"}],
        "x": "phase",
        "y": ["v"],
        "unit": "mouse",
        "facet": "site",
        "paired": True,
        "why": "前后",
    }
    kept, dropped, _moves = M.parse_recipes(
        profile,
        {"recipes": [faceted], "extra": 0},
        confirmed=R.Confirmed("paired", "mouse"),
        values=values,
    )
    assert kept == () and [d.codes for d in dropped] == [(M.NOT_RENDERABLE,)]


# --------------------------------------------------------------------------- 用户亲手打的那句话（维护者 2026-12-13 裁决：说了同一批对象算确认）
@pytest.mark.parametrize(
    "text",
    [
        "同一批小鼠给药前后各称一次体重",
        "这是配对数据",
        "Body weight of the same mice before and after treatment",
        "paired design, pre vs post",
    ],
)
def test_saying_it_is_the_same_subjects_counts_as_confirming(text):
    assert R.said_paired(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "比较给药前后的体重",
        "compare before and after",
        "不是同一批小鼠，前后是不同的小鼠",
        "not paired: different mice in each group",
        "两组是独立的样本，不是配对",
        "plot SBP_before and SBP_after",
        "不要配对，画两组散点",
        "别画配对连线",
        "这些数据是否配对？",
        "是同一批小鼠吗",
        "Do not use paired lines",
        "Don't treat them as paired",
        "Are these the same mice?",
        "if paired, draw lines",
    ],
)
def test_anything_else_does_not(text):
    assert not R.said_paired(text)


def user_said(project, text, said, **answers):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")
    out = propose(
        client, render="lazy", understand=False, answers=answers, user_text=said
    ).get_json()
    assert out["kind"] == "candidates", out
    return out


def test_the_users_own_sentence_draws_the_paired_lines(project):
    out = user_said(project, LONG, "同一批小鼠给药前后各称一次", y="weight_g", group="timepoint")
    assert codes(out)[0] == "paired_lines", codes(out)
    assert {"question_code": "pick_pairing", "answer": {"design": "paired"}} in out["defaults"]


def test_an_explicit_answer_beats_the_sentence(project):
    out = user_said(
        project, LONG, "同一批小鼠", y="weight_g", group="timepoint", design="independent"
    )
    assert "paired_lines" not in codes(out)


def test_the_sentence_alone_does_not_pair_a_table_that_is_not_shaped_like_pairs(project):
    wells = "well_id,treatment,v\nW1,a,1\nW2,a,2\nW3,a,3\nW4,b,4\nW5,b,5\nW6,b,6\n"
    out = user_said(project, wells, "这是配对数据", y="v", group="treatment")
    assert "paired_lines" not in codes(out)


def test_the_agents_hint_is_not_the_users_confirmation(project):
    _m, client, figs, _state = project
    (figs / "data").mkdir(exist_ok=True)
    (figs / "data" / "t.csv").write_text(LONG, encoding="utf-8")
    out = propose(
        client,
        render="lazy",
        understand=False,
        answers={"y": "weight_g", "group": "timepoint"},
        hint="同一批小鼠给药前后各称一次",
    ).get_json()
    assert "paired_lines" not in codes(out)


@pytest.mark.parametrize("said", ["同一批小鼠\n给药前后", "x" * 2000, 42])
def test_an_odd_user_text_never_fails_the_request(project, said):
    out = user_said(project, LONG, said, y="weight_g", group="timepoint")
    assert out["items"]


@pytest.mark.parametrize(
    "text, answers",
    [
        (
            "sample,anatase_%,rutile_%,brookite_%\nS1,80,15,5\nS2,65,30,5\nS3,40,55,5\nS4,20,78,2\n",
            {},
        ),
        (
            "epoch,train_loss,val_loss,train_acc,val_acc\n1,2.1,2.3,0.3,0.28\n2,1.6,1.9,0.5,0.45\n3,1.2,1.5,0.62,0.57\n4,0.9,1.3,0.7,0.63\n5,0.7,1.2,0.75,0.66\n",
            {},
        ),
    ],
    ids=["composition", "panels"],
)
def test_the_sentence_changes_nothing_on_other_tables(project, text, answers):
    plain = codes(user_said(project, text, None, **answers))
    said = codes(user_said(project, text, "这是配对数据", **answers))
    assert said == plain
