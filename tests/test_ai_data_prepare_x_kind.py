# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""整理出的表给建议画法时，模型说明「横轴是顺序还是测量值」（`finish(plot.x_kind)`，ADR 0215 修订 2026-12-03）。

起因：整理出「一行一个个体」的表（每个原子一行）时，模型建议的横轴是一个坐标——测量值，不单调、大量重复；
出图规则却把任何数值横轴当有序自变量，趋势类排第一，`line_band` 成了推荐。这里只验**模型明确说 `measure`**：
建议里的横轴被采用时转成既有的 `answers.x_measure`（`x_independent` 机制），其余一切不变。
判据的主语是推荐顺序（`items[].title_code` / `recommended`）与会话里留下的建议；没有任何「规则自己猜」的启发式——
`ordered` / 缺省 / 非法值与不带这个字段逐字相同。全程假模型，不发请求。
"""

from __future__ import annotations

import json
import re

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_prepare as dp, ai_data_propose as P
from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_figure import _dirs, commit, propose, ready, state_of  # noqa: F401
from test_ai_data_prepare_session import Counting

#: 一行一个原子：z 取晶格坐标（大量重复、不单调）；atom_id 是编号、atom_type 是 1/2 的类别、charge 是量到的值
ATOM_CODE = """\
import csv, json, random, sys
dst = sys.argv[2]
r = random.Random(3)
rows = []
for i in range(600):
    t = r.choice([1, 2])
    rows.append((i + 1, t, round(r.gauss(0, 0.05), 4), round(r.randrange(0, 30) * 0.89 + 12, 3)))
with open(dst, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["atom_id", "atom_type", "charge", "z"])
    w.writerows(rows)
print(json.dumps({"rows_in": 600, "rows_out": 600, "dropped": []}))
"""

#: 一行一个时间步：横轴是有先后的自变量
STEP_CODE = """\
import csv, json, sys
dst = sys.argv[2]
with open(dst, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["step", "value"])
    for i in range(60):
        w.writerow((i, round(1.0 + 0.05 * i + 0.1 * ((i * 7) % 5), 3)))
print(json.dumps({"rows_in": 60, "rows_out": 60, "dropped": []}))
"""

PLOT = {"y": ["charge"], "x": "z"}
TREND = {"line_band", "line_points", "line_mean"}


def with_kind(kind, **kw):
    return {**PLOT, "x_kind": kind, **kw}


def codes(body) -> list[str]:
    return [i["title_code"] for i in body["items"]]


def recommended(body) -> str:
    rec = [i["title_code"] for i in body["items"] if i.get("recommended")]
    return rec[0] if rec else body["items"][0]["title_code"]


def normalized(body) -> str:
    """响应里除 id 类字段（会话 / 备选 / 候选的随机 id）之外逐字比较。"""
    return re.sub(r"[0-9a-f]{12,24}", "<id>", json.dumps(body, ensure_ascii=False, sort_keys=True))


@pytest.fixture
def spy(monkeypatch):
    """记下 `merge_suggested` 补进 `answers` 的那几项（出图时 `answers` 里到底有没有 `x_measure`）。"""
    seen: list[dict] = []
    real = P.merge_suggested

    def wrapped(explicit, suggested):
        out = real(explicit, suggested)
        seen.append(dict(out))
        return out

    monkeypatch.setattr(P, "merge_suggested", wrapped)
    return seen


def _cand_sid(sid):
    """候选目录名 = 候选 sid（每个用例的 `PREPARE_DIR` 是新的；同一用例里有两份时取最新）。"""
    dirs = sorted(dp.PREPARE_DIR.iterdir(), key=lambda p: p.stat().st_mtime_ns)
    return dirs[-1].name


def run(api, monkeypatch, plot, code=ATOM_CODE, **answers):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, code=code, plot=plot)
    body = propose(client, sid, **({"answers": answers} if answers else {})).get_json()
    assert body["kind"] == "candidates", body
    return sid, body


# --------------------------------------------------------------------------- 核心：measure → 散点
def test_measure_is_stored_and_turns_the_recommendation_into_a_scatter(api, monkeypatch, spy):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, code=ATOM_CODE, plot=with_kind("measure"))
    assert dp.candidate_roles(_cand_sid(sid)) == {"y": ["charge"], "x": "z", "x_kind": "measure"}
    body = propose(client, sid).get_json()
    assert spy[-1] == {"y": "charge", "x": "z", "x_measure": "z"}
    assert recommended(body) not in TREND and not (set(codes(body)[:1]) & TREND), codes(body)

    # 对照：同一张表不带 x_kind，推荐是 line_band——差别只来自这个字段
    sid2 = ready(client, monkeypatch, code=ATOM_CODE, plot=PLOT)
    base = propose(client, sid2).get_json()
    assert "x_measure" not in spy[-1]
    assert recommended(base) == "line_band" or codes(base)[0] in TREND, codes(base)
    assert codes(body) != codes(base)


@pytest.mark.parametrize("plot", [PLOT, with_kind("ordered")], ids=["absent", "ordered"])
def test_ordered_and_absent_are_byte_identical(api, monkeypatch, spy, plot):
    _m, client, _f, _s = api
    baseline = propose(client, ready(client, monkeypatch, code=ATOM_CODE, plot=PLOT)).get_json()
    got = propose(client, ready(client, monkeypatch, code=ATOM_CODE, plot=plot)).get_json()
    assert normalized(got) == normalized(baseline)
    assert all("x_measure" not in s for s in spy)


@pytest.mark.parametrize(
    "bad", ["scatter", 1, 0, "", None, ["measure"], {"k": "measure"}, "MEASURE"]
)
def test_illegal_values_are_dropped_and_behave_like_absent(api, monkeypatch, spy, bad):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, code=ATOM_CODE, plot=with_kind(bad))  # 任务照样通过
    assert dp.candidate_roles(_cand_sid(sid)) == {"y": ["charge"], "x": "z"}
    got = propose(client, sid).get_json()
    baseline = propose(client, ready(client, monkeypatch, code=ATOM_CODE, plot=PLOT)).get_json()
    assert normalized(got) == normalized(baseline)
    assert all("x_measure" not in s for s in spy)


@pytest.mark.parametrize(
    "plot",
    [
        {"y": ["charge"], "x_kind": "measure"},  # 没给 x
        {"y": ["charge"], "x": None, "x_kind": "measure"},
        {"y": ["charge"], "x": "ghost", "x_kind": "measure"},  # x 不在表里
        {"y": ["charge"], "x": "charge", "x_kind": "measure"},  # x 与 y 相同
    ],
)
def test_x_kind_without_a_valid_x_is_dropped(api, monkeypatch, spy, plot):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, code=ATOM_CODE, plot=plot)
    assert "x_kind" not in dp.candidate_roles(_cand_sid(sid))
    propose(client, sid)
    assert all("x_measure" not in s for s in spy)


# --------------------------------------------------------------------------- 用户优先
def test_the_users_explicit_x_wins_and_x_kind_never_lands_on_the_users_column(
    api, monkeypatch, spy
):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, code=ATOM_CODE, plot=with_kind("measure"))
    propose(client, sid, answers={"x": "atom_id"})
    assert "x_measure" not in spy[-1] and "x" not in spy[-1]
    propose(client, sid, answers={"x": "none"})
    assert "x_measure" not in spy[-1]


def test_merge_suggested_binds_x_measure_to_the_adopted_x():
    sug = {"y": "charge", "x": "z", "x_measure": "z"}
    assert P.merge_suggested({}, sug) == sug
    assert P.merge_suggested({"x": "atom_id"}, sug) == {"y": "charge"}
    assert P.merge_suggested({"y": "z"}, sug) == {}  # x 撞了用户的纵轴：x 丢，x_measure 跟着丢
    assert P.merge_suggested({"x_measure": "atom_id"}, sug) == {"y": "charge", "x": "z"}
    assert P.merge_suggested({}, {"y": "charge", "x": "z"}) == {"y": "charge", "x": "z"}


def test_suggested_answers_only_converts_a_numeric_x_and_the_closed_set(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text(
        "z,g,v\n" + "\n".join(f"{i % 4},{'ab'[i % 2]},{i * 0.5}" for i in range(12)) + "\n",
        encoding="utf-8",
    )
    vals = adf.inspect_data_source(path, None, v2=True)
    base = {"y": ["v"], "x": "z"}
    assert P.suggested_answers(vals, {**base, "x_kind": "measure"}) == {
        "y": "v",
        "x": "z",
        "x_measure": "z",
    }
    for kind in ("ordered", "scatter", 1, None, ""):
        assert P.suggested_answers(vals, {**base, "x_kind": kind}) == {"y": "v", "x": "z"}
    # 文字横轴：原样留着当类别横轴（2026-12-04 起不再换成分组），与 x_kind 无关、没有 x_measure（见 test_ai_data_text_x.py）
    assert P.suggested_answers(vals, {"y": ["v"], "x": "g", "x_kind": "measure"}) == {
        "y": "v",
        "x": "g",
    }


# --------------------------------------------------------------------------- 采用之后
def test_after_adoption_x_kind_still_takes_effect(api, monkeypatch, spy):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, code=ATOM_CODE, plot=with_kind("measure"))
    assert client.post(f"/api/ai/data-prepare/{sid}/adopt").status_code == 200
    body = propose(client, sid).get_json()
    assert body["prepared"]["reused_table"] is True
    assert spy[-1] == {"y": "charge", "x": "z", "x_measure": "z"}
    assert codes(body)[0] not in TREND, codes(body)


# --------------------------------------------------------------------------- 没有误伤有序的横轴
def test_a_time_series_marked_ordered_still_gets_a_line(api, monkeypatch, spy):
    _m, client, _f, _s = api
    plot = {"y": ["value"], "x": "step", "x_kind": "ordered"}
    _sid, body = run(api, monkeypatch, plot, code=STEP_CODE)
    assert codes(body)[0] in TREND, codes(body)
    assert all("x_measure" not in s for s in spy)
    _sid, plain = run(api, monkeypatch, {"y": ["value"], "x": "step"}, code=STEP_CODE)
    assert codes(plain) == codes(body)
