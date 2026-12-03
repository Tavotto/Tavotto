# ruff: noqa: F811, F401 - `api` 等是从别的测试文件导入的 fixture，用例参数同名
"""「从数据到图」最近一次出图尝试的内存记录与诊断包一节（ADR 0231 一期）。

判据的主语是**整份诊断 ZIP 的字节**：哨兵字符串（单元格值、文件名、路径、用户要求、AI 写的脚本、对话里的话）放进真实的出图尝试与整理会话，
备包之后在 ZIP 的每个条目（含内层 zip）里按字节找；列名哨兵则必须找得到。再用「故意把哨兵塞进记录」的反证证明这道搜索真的会红。
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from tavotto.engine import (
    ai_data_prepare_session as ps,
    config,
    datafigfeedback as F,
    diagdetail,
    diagnostics,
    diagsend,
)
from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_session import Counting, finish_turns

CELL = "ZZ_CELL_7Q"
FILE = "ZZ_FILE_7Q"
HINT = "ZZ_HINT_7Q"
SCRIPT = "ZZ_SCRIPT_7Q"
WORDS = "ZZ_WORDS_7Q"
SHEET = "ZZ_SHEET_7Q"
COLUMN = "ZZ_COLUMN_7Q"
LEAKS = (CELL, FILE, HINT, SCRIPT, WORDS, SHEET)


@pytest.fixture
def feedback_on(api, monkeypatch):
    """在整理会话的 `api` fixture 上再打开 `ai.data_figure.feedback`，并让诊断发送入口可用（测试进程默认硬关）。"""
    base = config.ai_settings
    monkeypatch.setattr(
        config,
        "ai_settings",
        lambda: {"data_figure": {**base()["data_figure"], "feedback": True}},
    )
    for name in (
        diagsend.ENV_ENABLE,
        diagsend.ENV_HARD_OFF,
        diagsend.ENV_ENDPOINT,
        diagsend.ENV_DEV_LOOPBACK,
    ):
        monkeypatch.delenv(name, raising=False)
    diagsend.reset_for_tests()
    F.reset_for_tests()
    yield api
    diagsend.reset_for_tests()
    F.reset_for_tests()


def _csv(figs, rel, header, rows):
    path = figs / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(",".join(map(str, r)) for r in [header, *rows]) + "\n", encoding="utf-8"
    )
    return path


def _propose(client, folder="data", **body):
    return client.post("/api/ai/data-figure/propose", json={"folder": folder, **body})


def _bundle_entries(client) -> dict[str, bytes]:
    r = client.post("/api/diagnostics/send/prepare", json={})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()["id"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/diagnostics/send/{pid}/bundle").data))
    out: dict[str, bytes] = {}
    for n in z.namelist():
        raw = z.read(n)
        out[n] = raw
        if n.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(raw)) as inner:
                for m in inner.namelist():
                    out[f"{n}!{m}"] = inner.read(m)
    return out


def _find(entries: dict[str, bytes], needle: str) -> list[str]:
    return [n for n, raw in entries.items() if needle.encode() in raw]


def _seed(client, figs):
    """一张能出备选的表（文件名 / 列名 / 单元格 / 提示词都带哨兵）与一张画不出的表。"""
    rows = [
        [g, round(2 + gi * 1.5 + k * 0.3, 3), f"{CELL}{k}"]
        for gi, g in enumerate("abc")
        for k in range(6)
    ]
    _csv(figs, f"data/{FILE}.csv", ["group", COLUMN, "note"], rows)
    return _propose(client, table=f"{FILE}.csv", hint=HINT)


# --------------------------------------------------------------------------- 结构性看护：整份 ZIP 里搜哨兵
def test_the_whole_zip_has_no_leak_sentinel_but_the_column_name_is_there(feedback_on, monkeypatch):
    _m, client, figs, _state = feedback_on
    # 一个失败的整理会话：脚本里有哨兵、用户的话里有哨兵、报错里有哨兵
    bad = f'# {SCRIPT}\nraise RuntimeError("{SCRIPT}")\n'
    use_model(
        monkeypatch,
        Counting(
            [
                turn(call("create_file", content=bad)),
                turn(call("run_python", source="data/run1.log")),
                turn(call("finish", summary=f"done {WORDS}")),
            ]
        ),
    )
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS}
    ).get_json()
    assert out["state"] == "failed"
    # 一张有数据的表：propose（直接出备选）
    r = _seed(client, figs)
    assert r.status_code == 200, r.get_json()
    # 项目里放一个带哨兵的用户脚本：没勾「脚本源码」就不该进包
    (figs / "user_script.py").write_text(f"# {SCRIPT}\nprint('{CELL}')\n", encoding="utf-8")
    entries = _bundle_entries(client)
    assert "detail-data-figure.json" in entries
    for needle in LEAKS + (str(figs), str(figs.parent)):
        assert _find(entries, needle) == [], f"{needle} 出现在 {_find(entries, needle)}"
    assert _find(entries, COLUMN) == ["detail-data-figure.json"]  # 列名：只在这一节、且找得到
    doc = json.loads(entries["detail-data-figure.json"])
    states = {a["state"] for a in doc["attempts"]}
    assert "prepare_failed" in states and states & {"candidates", "nothing", "asked"}
    # 默认内容里没有出现过的键（闭集字段表）
    allowed = set(F.shape_of(None)) | {
        "state",
        "reason",
        "source",
        "merged",
        "family",
        "mark",
        "candidates",
        "data_check",
        "chosen_rank",
        "ai_prepared",
        "prepare_rounds",
    }
    for a in doc["attempts"]:
        assert set(a) <= allowed, set(a) - allowed
        assert "nothing_counted" not in a


def test_counter_proof_the_search_goes_red_when_a_leak_is_injected(feedback_on, monkeypatch):
    """反证：把文字样本 / 文件名 / 脚本片段硬塞进记录，同一道搜索必须报出来（证明上面的「没有」不是搜索失灵）。"""
    _m, client, figs, _state = feedback_on
    _seed(client, figs)
    real = F.attempts_for

    def dirty(project):
        got = real(project)
        got[0]["text_sample"] = [CELL]
        got[0]["file"] = f"{FILE}.csv"
        got[0]["script"] = f"# {SCRIPT}"
        return got

    monkeypatch.setattr(F, "attempts_for", dirty)
    entries = _bundle_entries(client)
    for needle in (CELL, FILE, SCRIPT):
        assert _find(entries, needle) == ["detail-data-figure.json"], needle


def test_the_section_is_absent_when_the_switch_is_off_and_nothing_is_recorded(api):
    _m, client, figs, _state = api  # 没有 feedback 开关
    F.reset_for_tests()
    _seed(client, figs)
    assert F.attempts_for(str(figs.resolve())) == []


def test_the_section_only_goes_into_the_send_bundle_not_the_export(feedback_on):
    _m, client, figs, _state = feedback_on
    _seed(client, figs)
    z = zipfile.ZipFile(io.BytesIO(client.post("/api/diagnostics/bundle", json={}).data))
    assert "detail-data-figure.json" not in z.namelist()


# --------------------------------------------------------------------------- 记录本身
def test_overwrite_per_table_is_bounded_and_nothing_is_counted_once(feedback_on):
    _m, client, figs, _state = feedback_on
    _csv(figs, "data/words.csv", ["a", "b"], [["x", "y"]] * 6)  # 没有数值列：画不出
    first = _propose(client, table="words.csv").get_json()
    assert first["kind"] == "nothing"
    project = str(figs.resolve())
    recs = F.attempts_for(project)
    assert (
        len(recs) == 1
        and recs[0]["state"] == "nothing"
        and recs[0]["reason"] == first["reasons"][0]
    )
    # 同一张表再 propose：覆盖写、不新增一条
    _propose(client, table="words.csv", hint="again")
    assert len(F.attempts_for(project)) == 1
    # 「第一次 nothing」只有第一次为真（三期去重的判据）
    key = F.table_key("data", "words.csv", None)
    assert F.note_propose(project, key, {"kind": "nothing", "reasons": ["x"]}, None) is False
    assert (
        F.note_propose(project, F.table_key("other"), {"kind": "nothing", "reasons": ["x"]}, None)
        is True
    )
    # 容量有界：每项目最多 MAX_TABLES 张
    for i in range(F.MAX_TABLES + 5):
        F.note_propose(project, F.table_key("t", i), {"kind": "ask"}, None)
    assert len(F.attempts_for(project)) == F.MAX_TABLES


def test_projects_are_bounded_and_separated():
    F.reset_for_tests()
    import tavotto.engine.ai_data_gate as G

    orig = G.feedback_enabled
    G.feedback_enabled = lambda: True
    try:
        for i in range(F.MAX_PROJECTS + 3):
            F.note_propose(f"/p{i}", "k", {"kind": "ask"}, None)
        assert F.attempts_for("/p0") == []  # 最老的项目被挤出
        assert len(F.attempts_for(f"/p{F.MAX_PROJECTS + 2}")) == 1
    finally:
        G.feedback_enabled = orig
        F.reset_for_tests()


@pytest.mark.parametrize(
    ("n", "want"),
    [
        (0, "r_le_10"),
        (10, "r_le_10"),
        (11, "r_le_100"),
        (1000, "r_le_1k"),
        (10**6, "r_le_1m"),
        (10**6 + 1, "r_gt_1m"),
        (None, "none"),
    ],
)
def test_row_bands(n, want):
    assert F.rows_bucket(n) == want


def test_every_band_and_kind_value_is_in_its_closed_set():
    assert {F.rows_bucket(n) for n in (None, 1, 50, 500, 5000, 50000, 5 * 10**5, 5 * 10**7)} == set(
        F.ROWS_BUCKETS
    )
    assert {F.cols_bucket(n) for n in (None, 2, 8, 20, 40)} == set(F.COLS_BUCKETS)
    assert {F.size_bucket(n) for n in (None, 10, 10**6, 10**7, 10**9)} == set(F.SIZE_BUCKETS)


def test_reason_codes_that_are_not_stable_code_shapes_become_other():
    F.reset_for_tests()
    import tavotto.engine.ai_data_gate as G

    orig = G.feedback_enabled
    G.feedback_enabled = lambda: True
    try:
        F.note_commit(
            "/p", "k", committed=False, data_check="", reason="C:\\Users\\张三\\x.csv 出错"
        )
        (rec,) = F.attempts_for("/p")
        assert rec["reason"] == "other" and rec["state"] == "not_drawn"
    finally:
        G.feedback_enabled = orig
        F.reset_for_tests()


def test_entry_kinds_priority_and_schema_are_registered():
    assert diagsend.ENTRY_KINDS["detail-data-figure.json"] == "detail_data_figure"
    assert "data_figure" in diagdetail.PRIORITY and "data_figure" in diagdetail.SHARE
    assert diagnostics.BUNDLE_SCHEMA_VERSION == 20


def test_capabilities_report_the_switch_and_default_is_off(feedback_on, monkeypatch):
    _m, client, _figs, _state = feedback_on
    assert client.get("/api/ai/capabilities").get_json()["data_feedback_available"] is True
    base = config.ai_settings()
    monkeypatch.setattr(
        config,
        "ai_settings",
        lambda: {"data_figure": {k: v for k, v in base["data_figure"].items() if k != "feedback"}},
    )
    assert client.get("/api/ai/capabilities").get_json()["data_feedback_available"] is False
    # 总开关关着时，子开关也不算开
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": False, "feedback": True}}
    )
    assert client.get("/api/ai/capabilities").get_json()["data_feedback_available"] is False
