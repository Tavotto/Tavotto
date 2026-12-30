# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""「让 AI 整理数据」→ 出备选读候选表 → 采用与出图提交合成一步（ADR 0215 接线第 2 期，只有后端）。

判据的主语：**磁盘上的文件系统事实**（出备选前后整棵项目树逐字节不变；提交失败后整棵树与提交前逐字节相同、`tavotto_figures/` 不存在）与
**真 worker 里跑出的数据指纹**（`data_check == "verified"`）。会话是真的（假模型驱动第 1 期的会话层）。全程假模型，绝不调真模型。
"""

from __future__ import annotations

import errno
import hashlib
import json
import sys
from pathlib import Path

import pytest

from support import linkkit
from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_prepare as dp,
    ai_data_prepare_figure as pf,
    ai_data_prepare_session as ps,
    ai_data_propose as P,
    ai_data_roles,
    ai_data_task,
    ai_figure_edit,
    ai_history,
    ai_tasks,
    discover,
    pool,
    probe,
    scriptlock,
)
from test_ai_data_prepare import GOOD, RAW, call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_session import Counting

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None
needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="not_run：找不到装有 matplotlib 的解释器"
)
PNG = b"\x89PNG\r\n\x1a\n"

#: 整理成「分组 × 数值」的表：文字列 `grp` + 数值列 `val`（用来测「文字横轴 → 分组」的换算）
TEXT_CODE = """\
import csv, json, sys
src, dst = sys.argv[1], sys.argv[2]
rows = []
for gi, g in enumerate(("ctrl", "drugA", "drugB")):
    for k in range(6):
        rows.append((g, round(2 + gi * 1.5 + k * 0.3 + (k % 3) * 0.1, 3)))
with open(dst, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["grp", "val"])
    w.writerows(rows)
print(json.dumps({"rows_in": 18, "rows_out": 18, "dropped": []}))
"""


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_figure_edit, "CANDIDATE_DIR", tmp_path / "cand")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    yield
    P.reset_for_tests()
    ai_tasks.unregister(ai_data_task.V2_TASK_TYPE)


def tree(base: Path) -> dict[str, bytes | None]:
    return {
        p.relative_to(base).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(base.rglob("*"))
    }


def ready(client, monkeypatch, code=GOOD, plot=None, data="data/run1.log") -> str:
    args = {"summary": "done"} if plot is None else {"summary": "done", "plot": plot}
    use_model(
        monkeypatch,
        # 画不全的建议先退回一次，原样再交就收（ADR 0215 修订 2026-12-25）
        Counting([turn(call("create_file", content=code)), *([turn(call("finish", **args))] * 2)]),
    )
    out = post(client, "/api/ai/data-prepare/start", {"data": data}).get_json()
    assert out["state"] == "ready", out
    return out["sid"]


def propose(client, sid, **kw):
    return client.post(
        "/api/ai/data-figure/propose",
        json={"prepared": sid, "folder": "data", "render": "lazy", **kw},
    )


def commit(client, session, item):
    return client.post("/api/ai/data-figure/commit", json={"session": session, "id": item})


def state_of(client, sid) -> str:
    return client.get(f"/api/ai/data-prepare/{sid}").get_json()["state"]


PLOT = {"y": ["temp_c"], "x": "time_s"}


# --------------------------------------------------------------------------- 整理脚本用读表模块（ADR 0249 第 2 期）
@needs_worker
def test_a_prepare_script_that_imports_the_reader_lands_with_it_on_commit(api, monkeypatch):
    m, client, figs, _state = api
    mod_file, mod_bytes = dp.runtime_module()
    mod = mod_file.removesuffix(".py")
    code = f"import {mod} as tp  # noqa: F401\n" + GOOD
    sid = ready(client, monkeypatch, code=code, plot=PLOT)
    body = propose(client, sid).get_json()
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed", out
    figures = figs / "data" / "tavotto_figures"
    assert (figures / mod_file).read_bytes() == mod_bytes
    assert (
        (figures / "run1_prepare.py").read_text(encoding="utf-8").startswith(f"import {mod} as tp")
    )


# --------------------------------------------------------------------------- 整条流水
@needs_worker
def test_start_propose_thumbnail_commit_end_to_end(api, monkeypatch):
    m, client, figs, _state = api
    sid = ready(client, monkeypatch, plot=PLOT)
    before = tree(figs)
    raw_sha = hashlib.sha256((figs / "data" / "run1.log").read_bytes()).hexdigest()

    r = propose(client, sid)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["kind"] == "candidates" and "understanding" not in body
    info = body["prepared"]
    assert info["tier"] == "B" and info["session"] == sid
    assert info["source_sha256"] == raw_sha and info["source_bytes"] == len(RAW)
    assert (info["rows_read"], info["rows_written"], info["rows_dropped"]) == (32, 30, 2)
    assert "data_sha256" not in body  # 占位表不是项目里的文件：不给「数据变了没有」的依据
    first = body["items"][0]
    assert first["values"]["x"] == "time_s" and first["values"]["y"] == ["temp_c"]  # 模型建议
    t = client.get(first["thumbnail_url"])
    assert t.status_code == 200 and t.data.startswith(PNG)
    assert tree(figs) == before, "出备选与缩略图没有往项目里写任何东西"
    assert state_of(client, sid) == "ready"

    c = commit(client, body["session"], first["id"])
    out = c.get_json()
    assert c.status_code == 200 and out["task"]["outcome"] == "completed", out
    assert out["data_check"] == "verified"
    figures = figs / "data" / "tavotto_figures"
    names = sorted(p.name for p in figures.iterdir())
    assert "run1_prepare.py" in names and "run1_prepared.csv" in names
    assert out["script"] in {f"data/tavotto_figures/{n}" for n in names}
    assert out["prepared"]["tier"] == "B"
    assert out["prepared"]["prepare_script"] == "data/tavotto_figures/run1_prepare.py"
    assert out["prepared"]["table"] == "data/tavotto_figures/run1_prepared.csv"
    table = (figures / "run1_prepared.csv").read_text(encoding="utf-8")
    assert table.startswith("# tavotto-prepared table")
    assert f"# source_sha256: {raw_sha}" in table and "# script: run1_prepare.py" in table
    assert f"# source_bytes: {len(RAW.encode())}" in table
    script = (figs / out["script"]).read_text(encoding="utf-8")
    assert "../tavotto_figures/run1_prepared.csv" in script
    assert (figures / "run1_prepare.py").read_bytes()  # 准备脚本是候选的原字节
    # 画图脚本的来源注释指向落盘后的那张表（现有「这张图来自哪份数据」链路认得）
    assert discover.registered_stems(figs, out["script"])
    gen = probe.script_inventory(figs)
    from tavotto.engine import ai_data_overview

    ai_data_overview.annotate_generated_from(figs, gen)
    row = next(g for g in gen if g["script"] == out["script"])
    assert row["generated_from"]["data"] == "data/tavotto_figures/run1_prepared.csv"
    # 项目里别的文件一个字节没变；三样新文件之外只有注册表（登记）变了
    after = tree(figs)
    for rel, data in before.items():
        if rel != "tavotto_registry.json":
            assert after[rel] == data, rel
    # 会话进终态；同批别的备选不能再提交（表已在项目里，要重新出备选）
    assert state_of(client, sid) == "adopted"
    again = commit(client, body["session"], body["items"][-1]["id"])
    assert again.status_code == 409 and again.get_json()["code"] == "prepare_not_ready"
    # AI 历史里没有「让 AI 整理数据」的行，数据出图的行还在
    types = [s["task_type"] for s in ai_history.list_sessions(str(figs.resolve()))["sessions"]]
    assert dp.TASK_TYPE not in types and ai_data_task.V2_TASK_TYPE in types
    assert ai_history.recent_task_rows(str(figs.resolve()), dp.TASK_TYPE, 0)  # 行本身在库里


def test_history_hidden_types_match_the_task_type_and_changes_feed_agrees(api, monkeypatch):
    _m, client, figs, _s = api
    assert ai_history.HIDDEN_TASK_TYPES == (dp.TASK_TYPE,)
    ready(client, monkeypatch)
    project = str(figs.resolve())
    assert ai_history.recent_task_rows(project, dp.TASK_TYPE, 0)
    assert ai_history.list_sessions(project)["total"] == 0
    assert ai_history.list_sessions(project, status="open")["total"] == 0
    assert ai_history.changes_since(project, 0)["rows"] == []


# --------------------------------------------------------------------------- 建议画法的换算
@needs_worker
@pytest.mark.parametrize(
    ("plot", "want_x", "want_group"),
    [
        ({"y": ["val"], "x": "grp"}, None, "grp"),  # 文字 x → x: none + group
        ({"y": ["val"], "group": "grp"}, None, "grp"),
        (
            {"y": ["ghost"], "x": "grp"},
            None,
            "grp",
        ),  # 非法建议整份忽略 → 规则（一个分组列一个数值列）
        (None, None, "grp"),
    ],
)
def test_text_x_becomes_the_group_and_bad_suggestions_are_ignored(
    api, monkeypatch, plot, want_x, want_group
):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, code=TEXT_CODE, plot=plot)
    body = propose(client, sid).get_json()
    assert body["kind"] == "candidates", body
    for item in body["items"]:
        _sess, it = P.get_item(str(figs.resolve()), body["session"], item["id"])
        # 比较类图里类别在 `x`、分布类里在 `group`：文字列 `grp` 一定是类别，数值列 `val` 一定是纵轴，横轴不会是别的列
        assert want_group in (it.recipe.x, it.recipe.group), item["title_code"]
        assert it.recipe.y == ("val",) and it.recipe.x in (None, "grp"), item["title_code"]


def test_suggested_answers_conversion_is_pure_and_bounded(tmp_path):
    path = tmp_path / "t.csv"
    cols = [f"y{i}" for i in range(10)]
    rows = [["t", "g", *cols]] + [
        [str(i), "ab"[i % 2], *[str(i * (k + 1) + 0.5) for k in range(10)]] for i in range(12)
    ]
    path.write_text("\n".join(",".join(r) for r in rows) + "\n", encoding="utf-8")
    vals = adf.inspect_data_source(path, None, v2=True)
    got = P.suggested_answers(vals, {"y": cols, "x": "t", "group": "g"})
    assert got["y"] == cols[:8] and got["x"] == "t" and got["group"] == "g"  # y 至多 8 个
    # 文字横轴原样留着（类别横轴；2026-12-04 起不再换成 x=none + group）
    assert P.suggested_answers(vals, {"y": ["y0"], "x": "g"}) == {"y": "y0", "x": "g"}
    assert P.suggested_answers(vals, {"y": ["y0"], "x": "y0"}) == {"y": "y0"}  # x 不能是 y
    assert P.suggested_answers(vals, {"y": ["g"]}) == {}  # 文字列当纵轴不合法
    assert P.suggested_answers(vals, {"y": ["y0"], "group": "nope", "x": "nope"}) == {"y": "y0"}
    assert P.suggested_answers(vals, "garbage") == {}


@needs_worker
def test_the_users_explicit_answers_win_over_the_suggestion(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    body = propose(client, sid, answers={"x": "none"}).get_json()
    _sess, it = P.get_item(str(figs.resolve()), body["session"], body["items"][0]["id"])
    assert it.recipe.x is None


def test_a_conflict_drops_the_suggestion_never_the_users_choice():
    """一列不能同时担两个角色：撞了丢建议里的那一项，绝不丢用户的（Codex P1：以前把用户的 `x` 删了、画回建议的那张图）。"""
    sug = {"y": "temp_c", "x": "time_s"}
    assert (
        P.merge_suggested({"x": "temp_c"}, sug) == {}
    )  # 建议的纵轴被用户拿去当横轴：纵轴交给规则选，建议的横轴也不再硬补
    assert P.merge_suggested({"x": "temp_c"}, {"y": ["temp_c", "p_kpa"], "x": "time_s"}) == {
        "y": "p_kpa",
    }
    assert P.merge_suggested({"y": "time_s"}, sug) == {}  # 用户的纵轴正是建议的横轴：建议的横轴丢掉
    assert P.merge_suggested({"group": "temp_c"}, sug) == {"x": "time_s"}
    assert P.merge_suggested({}, sug) == sug
    assert P.merge_suggested({"x": "none"}, sug) == {"y": "temp_c"}
    assert P.merge_suggested({"y": ["a", "b"]}, {"y": "c", "x": "none", "group": "a"}) == {
        "x": "none"
    }


@needs_worker
def test_with_a_conflicting_explicit_x_the_suggestion_no_longer_decides_the_figure(
    api, monkeypatch
):
    """用户的 `x` 正是建议的纵轴时，建议整份让路：出来的备选与「模型没给任何建议」时逐项相同（之后怎么选列是规则的事，与普通的表一样）。"""
    _m, client, figs, _s = api
    with_sug = propose(
        client, ready(client, monkeypatch, plot=PLOT), answers={"x": "temp_c"}
    ).get_json()
    without = propose(client, ready(client, monkeypatch), answers={"x": "temp_c"}).get_json()
    assert with_sug["kind"] == without["kind"] == "candidates"

    def shape(body):
        return [
            (i["title_code"], i["values"]["x"], i["values"]["y"], i["values"]["group"])
            for i in body["items"]
        ]

    assert shape(with_sug) == shape(without)


# --------------------------------------------------------------------------- 读候选表不发模型请求
def test_propose_on_a_prepared_table_never_starts_the_understanding_task(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)

    def boom(**_kw):
        raise AssertionError("读懂数据不应被调用")

    monkeypatch.setattr(ai_data_roles, "start", boom)
    body = propose(client, sid).get_json()
    assert body["kind"] == "candidates" and "understanding" not in body


# --------------------------------------------------------------------------- 状态 / 项目 / 开关 / 互斥
def test_unknown_and_not_ready_sessions_give_stable_codes(api, monkeypatch):
    _m, client, figs, state = api
    r = propose(client, "aaaaaaaaaaaa")
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found"
    use_model(monkeypatch, Counting([turn(call("list_dir"))] * 60))
    monkeypatch.setattr(
        ps, "LIMITS", ps.LIMITS.__class__(max_turns=3, max_total_tokens=10**6, max_seconds=600)
    )
    failed = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()
    assert failed["state"] == "failed"
    r = propose(client, failed["sid"])
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"


def test_other_project_scope_is_not_found_and_disabled_switch_is_404(api, monkeypatch):
    _m, client, figs, state = api
    sid = ready(client, monkeypatch, plot=PLOT)
    with pytest.raises(ps.SessionError) as e:
        pf.resolve(sid, "some-other-project-id", figs)
    assert e.value.code == "prepare_not_found"
    state["prepare"] = False
    r = propose(client, sid)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"
    state["prepare"], state["taf"] = True, False
    r = propose(client, sid)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"


def test_prepared_is_exclusive_with_table_tables_sheet_and_header_rows(api, monkeypatch):
    _m, client, _f, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    for extra in (
        {"table": "run1.log"},
        {"tables": [{"path": "a.csv"}, {"path": "b.csv"}]},
        {"sheet": "S"},
        {"header_rows": {"a.csv": 2}},
    ):
        r = propose(client, sid, **extra)
        assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid", extra


@needs_worker
def test_switch_turned_off_after_propose_blocks_thumbnail_and_commit(api, monkeypatch):
    _m, client, figs, state = api
    sid = ready(client, monkeypatch, plot=PLOT)
    body = propose(client, sid).get_json()
    before = tree(figs)
    state["prepare"] = False
    t = client.get(body["items"][0]["thumbnail_url"])
    assert t.status_code == 404 and t.get_json()["code"] == "prepare_disabled"
    c = commit(client, body["session"], body["items"][0]["id"])
    assert c.status_code == 404 and c.get_json()["code"] == "prepare_disabled"
    assert tree(figs) == before
    state["prepare"] = True
    assert state_of(client, sid) == "ready"


# --------------------------------------------------------------------------- 提交失败：要么全有要么全无
def _proposed(client, monkeypatch):
    sid = ready(client, monkeypatch, plot=PLOT)
    body = propose(client, sid).get_json()
    assert body["kind"] == "candidates", body
    # 先把缩略图画了（提交前同一条取图路径）——失败用例比较的是「提交」前后
    assert client.get(body["items"][0]["thumbnail_url"]).status_code == 200
    return sid, body["session"], body["items"][0]["id"]


@needs_worker
@pytest.mark.parametrize("fail_on", [1, 2, 3, 4])
def test_a_failed_write_anywhere_leaves_nothing_and_the_session_stays_ready(
    api, monkeypatch, fail_on
):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    before = tree(figs)
    real = scriptlock.create_script
    calls = {"n": 0}

    def flaky(path, data, *a, **kw):
        calls["n"] += 1
        if calls["n"] == fail_on:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, data, *a, **kw)

    monkeypatch.setattr(scriptlock, "create_script", flaky)
    c = commit(client, session, item)
    out = c.get_json()
    assert calls["n"] == fail_on, "失败点没有被走到"
    assert out["task"]["outcome"] == "failed" and out["reason_code"] == "disk_full", out
    assert "script" not in out
    assert tree(figs) == before, "三样东西一样都不能留（含 tavotto_figures 目录）"
    assert not (figs / "data" / "tavotto_figures").exists()
    assert state_of(client, sid) == "ready"
    # 同一个会话可重试，成功后三样都在
    monkeypatch.setattr(scriptlock, "create_script", real)
    ok = commit(client, session, item).get_json()
    assert ok["task"]["outcome"] == "completed" and ok["data_check"] == "verified", ok
    assert state_of(client, sid) == "adopted"


@needs_worker
def test_a_registration_failure_undoes_all_three(api, monkeypatch):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    before = tree(figs)

    def boom(*_a, **_k):
        raise RuntimeError("registry broken")

    monkeypatch.setattr(discover, "register", boom)
    out = commit(client, session, item).get_json()
    assert out["task"]["outcome"] == "failed" and out["reason_code"] == "register_failed", out
    assert tree(figs) == before and state_of(client, sid) == "ready"


@needs_worker
def test_a_name_taken_between_propose_and_commit_is_never_overwritten_and_commit_picks_another(
    api, monkeypatch
):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    figures = figs / "data" / "tavotto_figures"
    figures.mkdir()
    mine = figures / "run1_prepare.py"
    mine.write_text("# user's own\n", encoding="utf-8")
    (figures / "run1_prepared.csv").write_text("user data\n", encoding="utf-8")
    out = commit(client, session, item).get_json()
    assert out["task"]["outcome"] == "completed", out
    assert mine.read_text() == "# user's own\n"
    assert (figures / "run1_prepared.csv").read_text() == "user data\n"
    assert out["prepared"]["prepare_script"].endswith("run1_prepare_2.py")
    assert (figures / "run1_prepared_2.csv").is_file()
    assert out["data_check"] == "verified"


@needs_worker
def test_a_create_race_on_the_chosen_name_fails_atomically_and_a_retry_succeeds(api, monkeypatch):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    figures = figs / "data" / "tavotto_figures"
    real = scriptlock.create_script
    state = {"armed": True}

    def racing(path, data, *a, **kw):
        if state["armed"] and path.name == "run1_prepared.csv":  # 别人刚好在这一刻建了它
            path.write_text("someone else\n", encoding="utf-8")
        return real(path, data, *a, **kw)

    monkeypatch.setattr(scriptlock, "create_script", racing)
    out = commit(client, session, item).get_json()
    assert out["task"]["outcome"] == "failed" and out["reason_code"] == "prepare_target_exists", out
    assert sorted(p.name for p in figures.iterdir()) == ["run1_prepared.csv"]
    assert (figures / "run1_prepared.csv").read_text() == "someone else\n"
    assert state_of(client, sid) == "ready"
    state["armed"] = False
    ok = commit(client, session, item).get_json()
    assert ok["task"]["outcome"] == "completed", ok
    assert (figures / "run1_prepared.csv").read_text() == "someone else\n"


@needs_worker
def test_data_changed_after_prepare_is_refused_before_anything_is_written(api, monkeypatch):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    (figs / "data" / "run1.log").write_text(RAW + "extra;1;ok\n", encoding="utf-8", newline="")
    before = tree(figs)
    c = commit(client, session, item)
    assert c.status_code == 409 and c.get_json()["code"] == "data_changed"
    assert tree(figs) == before and state_of(client, sid) in ("ready",)


@needs_worker
def test_candidate_changed_after_propose_is_refused_before_anything_is_written(api, monkeypatch):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    cand = next(iter(dp.PREPARE_DIR.iterdir()))
    out_csv = cand / dp.OUT_NAME
    st = out_csv.stat()
    raw = out_csv.read_bytes()
    out_csv.chmod(0o644)
    out_csv.write_bytes(raw.replace(b"2", b"3", 1))  # 同样大小、同样 mtime，字节不同
    import os

    os.utime(out_csv, ns=(st.st_atime_ns, st.st_mtime_ns))
    before = tree(figs)
    c = commit(client, session, item)
    assert c.status_code == 409 and c.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before and state_of(client, sid) == "ready"


@needs_worker
def test_a_candidate_that_vanished_or_resized_drops_the_session_with_a_stable_code(
    api, monkeypatch
):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    cand = next(iter(dp.PREPARE_DIR.iterdir()))
    (cand / dp.OUT_NAME).chmod(0o644)
    (cand / dp.OUT_NAME).write_text("time_s,temp_c\n1,2\n", encoding="utf-8")
    before = tree(figs)
    c = commit(client, session, item)
    assert c.status_code == 404 and c.get_json()["code"] == "prepare_not_found"
    assert tree(figs) == before


# --------------------------------------------------------------------------- 准备脚本不是图
def test_a_prepare_script_in_tavotto_figures_is_never_scanned_as_a_figure(tmp_path):
    figs = tmp_path / "proj"
    fdir = figs / "data" / "tavotto_figures"
    fdir.mkdir(parents=True)
    plotty = 'import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nfig.savefig("x.pdf")\n'
    for name in ("run1_prepare.py", "run1_prepare_2.py"):
        (fdir / name).write_text(plotty, encoding="utf-8")
    (figs / "my_prepare.py").write_text(plotty.replace("x.pdf", "y.pdf"), encoding="utf-8")
    (figs / "data" / "other_prepare.py").write_text(
        plotty.replace("x.pdf", "z.pdf"), encoding="utf-8"
    )
    scripts = discover.discover(figs)["scripts"]
    assert sorted(scripts) == [
        "data/other_prepare.py",
        "my_prepare.py",
    ]  # 别处的同名画图脚本不受影响
    inv = {i["script"]: i for i in probe.script_inventory(figs)}
    for name in ("run1_prepare.py", "run1_prepare_2.py"):
        row = inv[f"data/tavotto_figures/{name}"]
        assert row["reason"] == probe.REASON_INFRASTRUCTURE and row["registered"] is False
    assert inv["my_prepare.py"]["reason"] != probe.REASON_INFRASTRUCTURE


def test_the_adopted_prepare_script_is_not_registered_or_run_by_the_commit(api, monkeypatch):
    """采用只新建文件：准备脚本不进注册表，也没有任何一次执行它的路径（只有 `discover.register(画图脚本)`）。"""
    _m, client, figs, _s = api
    registered = []
    real = discover.register
    monkeypatch.setattr(
        discover,
        "register",
        lambda root, rel, *a, **k: (registered.append(rel), real(root, rel, *a, **k))[1],
    )
    sid = ready(client, monkeypatch, plot=PLOT)
    r = client.post(f"/api/ai/data-prepare/{sid}/adopt")  # 单独采用也一样
    assert r.status_code == 200
    assert registered == []
    assert "run1_prepare.py" not in json.dumps(
        json.loads((figs / "tavotto_registry.json").read_text())
    )


# --------------------------------------------------------------------------- 采用之后再出备选：表取自已落在项目里的那张
def _adopted_first_figure(client, monkeypatch, figs):
    sid = ready(client, monkeypatch, plot=PLOT)
    body = propose(client, sid).get_json()
    assert client.get(body["items"][0]["thumbnail_url"]).status_code == 200
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed", out
    assert state_of(client, sid) == "adopted"
    return sid, out


@needs_worker
def test_after_adoption_a_second_figure_reuses_the_table_without_another_prepare(api, monkeypatch):
    _m, client, figs, _s = api
    sid, first = _adopted_first_figure(client, monkeypatch, figs)
    figures = figs / "data" / "tavotto_figures"
    table = figures / "run1_prepared.csv"
    table_bytes = table.read_bytes()
    r = propose(client, sid)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["kind"] == "candidates" and body["prepared"]["tier"] == "B"
    assert body["prepared"]["reused_table"] is True and "understanding" not in body
    assert body["prepared"]["rows_written"] == 30  # 来源证明照带
    before = tree(figs)
    assert client.get(body["items"][0]["thumbnail_url"]).status_code == 200
    assert tree(figs) == before, "出备选与缩略图不写项目"
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed" and out["data_check"] == "verified", out
    assert out["script"] != first["script"] and out["prepared"]["reused_table"] is True
    names = sorted(p.name for p in figures.iterdir())
    assert names.count("run1_prepare.py") == 1 and "run1_prepare_2.py" not in names
    assert [n for n in names if n.endswith(".csv")] == ["run1_prepared.csv"]
    assert (figs / first["script"]).is_file() and (figs / out["script"]).is_file()
    assert table.read_bytes() == table_bytes
    assert state_of(client, sid) == "adopted"


@needs_worker
def test_standalone_adopt_also_lets_a_later_propose_reuse_the_table(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    assert client.post(f"/api/ai/data-prepare/{sid}/adopt").status_code == 200
    body = propose(client, sid).get_json()
    assert body["kind"] == "candidates" and body["prepared"]["reused_table"] is True
    # 单独采用会收掉候选目录：模型建议的画法要在那之前记下，之后出备选照样用得上（Codex P2）
    assert body["prepared"]["suggested_roles"] is True
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed" and out["data_check"] == "verified", out
    assert sorted(p.name for p in (figs / "data" / "tavotto_figures").glob("*.csv")) == [
        "run1_prepared.csv"
    ]


@needs_worker
@pytest.mark.parametrize("how", ["edited", "symlink", "deleted"])
def test_a_changed_adopted_table_is_refused_with_zero_writes(api, monkeypatch, how, tmp_path):
    _m, client, figs, _s = api
    sid, _first = _adopted_first_figure(client, monkeypatch, figs)
    body = propose(client, sid).get_json()  # 趁表还好，先出一批
    table = figs / "data" / "tavotto_figures" / "run1_prepared.csv"
    good = table.read_bytes()
    if how == "edited":
        table.write_bytes(good + b"9,9\n")
    elif how == "symlink":
        other = tmp_path / "same.csv"
        other.write_bytes(good)  # 字节一模一样，但是链接：不认
        table.unlink()
        linkkit.symlink_or_skip(other, table)  # 非管理员 Windows 建不了符号链接：只这一格跳过
    else:
        table.unlink()
    before = tree(figs)
    r = propose(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "data_changed", r.get_json()
    c = commit(client, body["session"], body["items"][0]["id"])
    assert c.status_code == 409 and c.get_json()["code"] == "data_changed"
    assert tree(figs) == before
    assert state_of(client, sid) == "adopted"


def test_after_a_restart_the_session_is_gone_so_the_adopted_table_cannot_be_found(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    assert client.post(f"/api/ai/data-prepare/{sid}/adopt").status_code == 200
    ps.SESSIONS.reset_for_tests()  # 进程重启：会话表在内存里
    r = propose(client, sid)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found"


# --------------------------------------------------------------------------- Codex 评审三条（撤销在锁内 / 不跟随链接的读 / 采用门按落盘收尾）
@needs_worker
def test_undo_runs_while_the_target_locks_are_still_held_and_never_deletes_a_newer_write(
    api, monkeypatch
):
    """P1：新建失败进入撤销时，准备脚本 / 表 / 公共模块的 `script_guard` 还握着；另一个遵守同一锁协议的写入者的新内容不会被撤销删掉。"""
    import threading

    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    figures = figs / "data" / "tavotto_figures"
    real_create = scriptlock.create_script
    n = {"n": 0}

    def fail_last(path, data, *a, **kw):
        n["n"] += 1
        if n["n"] == 4:  # 前三件（准备脚本、表、公共模块）已建好，画图脚本失败
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_create(path, data, *a, **kw)

    monkeypatch.setattr(scriptlock, "create_script", fail_last)
    real_undo = ai_data_task.TemplateExecutorV2._undo
    seen = {}
    table = figures / "run1_prepared.csv"
    started, done = threading.Event(), threading.Event()

    def writer():  # 另一个遵守锁协议的写入者：要写这张表，得先拿它的 guard
        started.set()
        with scriptlock.script_guard(table):
            table.parent.mkdir(
                exist_ok=True
            )  # 撤销随后会删本次新建的空目录：写入者自己负责它的父目录
            table.write_bytes(b"newer content\n")
        done.set()

    def spy(pl, prep, module_created, made_dir, made_extras=()):
        paths = [p for p, _b in made_extras] + ([pl.module_path] if module_created else [])
        if not paths:  # 外层那次只剩删目录，没有文件要撤
            return real_undo(pl, prep, module_created, made_dir, made_extras)
        seen.setdefault("calls", []).append([scriptlock.held(p) for p in paths])
        # 目录非空：撤销不会删它，写入者的父目录不会在中途消失。写字节而不是 `write_text`：英文区域的 Windows 上缺省编码写不了中文
        (table.parent / "keep.txt").write_bytes(b"someone else's file\n")
        t = threading.Thread(target=writer)
        t.start()
        started.wait(10)
        real_undo(pl, prep, module_created, made_dir, made_extras)
        seen["t"] = t

    monkeypatch.setattr(ai_data_task.TemplateExecutorV2, "_undo", staticmethod(spy))
    out = commit(client, session, item).get_json()
    assert out["task"]["outcome"] == "failed", out
    # 带文件的撤销只有一次，而且那一次三把锁都握着（外层那次只剩删目录）
    assert len(seen["calls"]) == 1 and all(seen["calls"][0]), seen["calls"]
    assert done.wait(10)
    seen["t"].join(10)
    assert table.read_bytes() == b"newer content\n", "别人刚写的内容不能被撤销删掉"
    assert state_of(client, sid) == "ready"


def test_an_undo_that_blows_up_is_not_repeated_outside_the_locks(api, monkeypatch):
    """锁内的撤销自己抛了意外（不是 `OSError`）：外层的收尾**不许**再拿同一批文件、在锁已经放掉之后重做一遍撤销——
    那正是 P1 要堵的窗口。（合并组的 Windows 腿上，上一条用例里探针的一处编码错误让锁内撤销抛了异常，暴露了这条路径。）"""
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    real_create = scriptlock.create_script
    n = {"n": 0}

    def fail_last(path, data, *a, **kw):
        n["n"] += 1
        if n["n"] == 4:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_create(path, data, *a, **kw)

    monkeypatch.setattr(scriptlock, "create_script", fail_last)
    real_undo = ai_data_task.TemplateExecutorV2._undo
    calls = []

    def spy(pl, prep, module_created, made_dir, made_extras=()):
        paths = [p for p, _b in made_extras] + ([pl.module_path] if module_created else [])
        if not paths:
            return real_undo(pl, prep, module_created, made_dir, made_extras)
        calls.append([scriptlock.held(p) for p in paths])
        real_undo(pl, prep, module_created, made_dir, made_extras)
        raise RuntimeError("undo blew up")

    monkeypatch.setattr(ai_data_task.TemplateExecutorV2, "_undo", staticmethod(spy))
    commit(client, session, item)
    assert len(calls) == 1 and all(calls[0]), calls
    assert state_of(client, sid) == "ready"


def test_the_nofollow_reader_refuses_links_and_non_regular_files(tmp_path):
    good = tmp_path / "t.csv"
    good.write_bytes(b"a,b\n1,2\n")
    assert pf._read_regular_nofollow(str(good), 8) == b"a,b\n1,2\n"
    with pytest.raises(OSError):
        pf._read_regular_nofollow(str(good), 9)  # 字节数不符
    link = tmp_path / "l.csv"
    linkkit.symlink_or_skip(good, link)
    with pytest.raises(OSError):
        pf._read_regular_nofollow(str(link))  # 链接（字节同样）也不读
    with pytest.raises(OSError):
        pf._read_regular_nofollow(str(tmp_path))  # 目录


@needs_worker
def test_a_table_swapped_for_a_same_bytes_link_after_verification_is_refused_at_commit(
    api, monkeypatch, tmp_path
):
    """P2-a：核验之后、提交之前把表换成指向同字节副本的链接 → 提交（项目锁内再核）拒绝，零新文件。"""
    _m, client, figs, _s = api
    sid, _first = _adopted_first_figure(client, monkeypatch, figs)
    body = propose(client, sid).get_json()
    assert client.get(body["items"][0]["thumbnail_url"]).status_code == 200
    table = figs / "data" / "tavotto_figures" / "run1_prepared.csv"
    real_pre = ai_data_task.DataFigureV2Adapter._precommit

    def swap_after_precommit(self, cand):
        out = real_pre(self, cand)  # 提交前检查都过了
        copy = tmp_path / "copy.csv"
        copy.write_bytes(table.read_bytes())
        table.unlink()
        linkkit.symlink_or_skip(copy, table)  # 同字节的链接
        return out

    monkeypatch.setattr(ai_data_task.DataFigureV2Adapter, "_precommit", swap_after_precommit)
    names_before = sorted(p.name for p in (figs / "data" / "tavotto_figures").iterdir())
    registry_before = (figs / "tavotto_registry.json").read_bytes()
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "failed" and out["reason_code"] == "data_changed", out
    assert sorted(p.name for p in (figs / "data" / "tavotto_figures").iterdir()) == names_before
    assert (figs / "tavotto_registry.json").read_bytes() == registry_before


@needs_worker
@pytest.mark.parametrize(
    ("error", "status"),
    [
        # 历史库写不进去（账本错误）：图已经做成，照实回完成
        (OSError(errno.ENOSPC, "database or disk is full"), 200),
        # 账本之外的异常照旧是一次未处理异常：`run_task` 不正常返回时，采用门的收尾也得对
        (RuntimeError("boom"), 500),
    ],
)
def test_a_failed_final_record_after_the_files_landed_still_marks_the_session_adopted(
    api, monkeypatch, error, status
):
    """P2-b：文件与注册表已提交、终态登记抛错 → 会话是 `adopted`，再出备选走「复用已采用的表」，不生成第二套。"""
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    body = propose(client, sid).get_json()
    assert client.get(body["items"][0]["thumbnail_url"]).status_code == 200
    real_end = ai_history.record_end

    def boom(*a, **kw):
        raise error

    monkeypatch.setattr(ai_history, "record_end", boom)
    r = commit(client, body["session"], body["items"][0]["id"])
    assert r.status_code == status
    if status == 200:
        assert r.get_json()["task"]["outcome"] == "completed", r.get_json()
    monkeypatch.setattr(ai_history, "record_end", real_end)
    figures = figs / "data" / "tavotto_figures"
    assert (figures / "run1_prepare.py").is_file() and (figures / "run1_prepared.csv").is_file()
    assert state_of(client, sid) == "adopted"
    body2 = propose(client, sid).get_json()
    assert body2["prepared"]["reused_table"] is True
    out = commit(client, body2["session"], body2["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed", out
    names = sorted(p.name for p in figures.iterdir())
    assert "run1_prepare_2.py" not in names and "run1_prepared_2.csv" not in names
