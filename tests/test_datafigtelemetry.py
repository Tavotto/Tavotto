# ruff: noqa: F811, F401 - `api` / `project` 等是从别的测试文件导入的 fixture，用例参数同名
"""「从数据到图」结果的匿名统计 `data_figure_result`（ADR 0231 三期，CONSENT_VERSION 6）。

判据的主语：
* **词表**——对着源常量（配方的图类 / 图元、`NOTHING_REASONS`、整理会话 `REASONS`、`ai_tasks.UNMET_REASON_CODES`、源码里的字面量稳定码）；
* **出站 payload**——`telemetry._post` 收到的东西（序列化后按字节搜金丝雀）与白名单校验器 `telemetry.validate`；
* **三个出口各自发几次**——A 采用提交（跳过 `deduped`）、B 整理会话第一轮失败 / 取消、C 同一张表第一次 `nothing`；
* **开关关系**——事件只受遥测同意与硬开关管，与 `ai.data_figure.feedback`（诊断包那份记录的开关）无关。
升版（旧同意不再授权任何发送、重新同意不换 install_id、说过「不」的人不被再问）在 `tests/test_telemetry_v3_consent.py` 的 5 → 6 一节。
"""

from __future__ import annotations

import ast
import io
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_prepare_session as ps,
    ai_data_recipe as recipe_mod,
    ai_tasks,
    config,
    datafigfeedback as feedback,
    datafigsettle,
    datafigtelemetry as dft,
    diagsend,
    onboardingstage,
    telemetry,
)
from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_session import Counting
from test_data_figure_feedback import _bundle_entries
from tests.test_ai_data_propose import (  # noqa: F401 - fixture
    commit as commit_item,
    needs_worker,
    project,
    put,
)

ENGINE = Path(ps.__file__).parent
EVENT = "data_figure_result"
CANARY_COLUMN = "ZZ_COLUMN_9K"
CANARY_FILE = "ZZ_FILE_9K"
CANARY_CELL = "ZZ_CELL_9K"
CANARY_WORDS = "ZZ_WORDS_9K"
CANARY_PATH = "/Users/zz_alice_9k/private/thesis.csv"
CANARY_MODEL = "zz-model-9k-ultra"
CANARIES = (CANARY_COLUMN, CANARY_FILE, CANARY_CELL, CANARY_WORDS, "zz_alice_9k", CANARY_MODEL)
SESSION_ID = "ps_zz9ksession"


# --------------------------------------------------------------------------- 夹具
@pytest.fixture
def sent(monkeypatch):
    """拦下传输层。**不**自带同意：由用例自己调 `consent()`（要在 `api` / `project` 这类换配置目录的夹具之后）。"""
    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    datafigsettle.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    yield box
    telemetry.reset_for_tests()
    datafigsettle.reset_for_tests()


def consent(box: list) -> None:
    telemetry.set_consent(telemetry.CONSENT_ENABLED)
    assert telemetry.flush(5.0)
    box.clear()  # 同意本身那两条不参与产品埋点的断言


def results(box: list) -> list[dict]:
    assert telemetry.flush(5.0)
    return [p for p in box if p["event"] == EVENT]


@pytest.fixture
def stage_dir():
    """数据目录下引导舞台根里的一个真目录（测试进程的数据目录是会话级共享的，所以取唯一名、用完删）。"""
    root = onboardingstage.stage_root()
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="zz9k-", dir=root))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def spy(monkeypatch):
    """记下每一次 `telemetry.capture` 调用（照常转发）：没同意 / 舞台副本这类「零调用」判据看它。"""
    calls: list[tuple] = []
    real = telemetry.capture

    def capture(event, properties=None):
        if event == EVENT:  # 同意本身的 `telemetry_enabled` 不算
            calls.append((event, properties))
        return real(event, properties)

    monkeypatch.setattr(telemetry, "capture", capture)
    return calls


def _summary(tmp_path, header=("group", CANARY_COLUMN), rows=None) -> adf.DataSummary:
    rows = rows or [[g, 1 + i + k / 10] for i, g in enumerate("abc") for k in range(6)]
    path = tmp_path / f"{CANARY_FILE}.csv"
    path.write_text(
        "\n".join(",".join(map(str, r)) for r in [header, *rows]) + "\n", encoding="utf-8"
    )
    return adf.inspect_data_source(path, v2=True)


def _sess(*, n=3, prepared=None, merged=False, large=False):
    return SimpleNamespace(
        items={f"i{k}": object() for k in range(n)},
        prepared=prepared,
        merge=object() if merged else None,
        large=large,
    )


def _item(item_id="i1", family="comparison", marks=("box",)):
    layers = [
        SimpleNamespace(mark=m, role="main" if k == 0 else "overlay") for k, m in enumerate(marks)
    ]
    return SimpleNamespace(id=item_id, recipe=SimpleNamespace(family=family, layers=layers))


# --------------------------------------------------------------------------- 词表对拍源常量
def test_vocabularies_equal_the_source_constants():
    assert dft.FAMILIES == tuple(recipe_mod.FAMILIES) and len(dft.FAMILIES) == 13
    assert dft.MARKS == tuple(recipe_mod.MARKS) and len(dft.MARKS) == 20
    assert dft.FAMILY_VALUES == (*recipe_mod.FAMILIES, "none", "other")
    assert dft.MARK_VALUES == (*recipe_mod.MARKS, "none", "other")
    assert dft.FILE_KINDS == feedback.FILE_KINDS
    assert dft.SIZE_BUCKETS == feedback.SIZE_BUCKETS
    assert dft.ROWS_BUCKETS == feedback.ROWS_BUCKETS
    assert dft.COLS_BUCKETS == feedback.COLS_BUCKETS
    # 整理会话原因码：datafigtelemetry 不能 import 它（会成环），逐条写出，这里对拍
    assert set(dft.PREPARE_REASONS) == set(ps.REASONS) and len(dft.PREPARE_REASONS) == len(
        ps.REASONS
    )
    assert set(recipe_mod.NOTHING_REASONS) - set(dft.WIRE_ALIASES) <= set(dft.REASONS)
    assert set(dft.WIRE_ALIASES) <= set(recipe_mod.NOTHING_REASONS)
    assert set(dft.WIRE_ALIASES.values()) <= set(dft.REASONS)
    assert set(ps.REASONS) <= set(dft.REASONS)
    assert set(ai_tasks.UNMET_REASON_CODES) <= set(dft.REASONS)
    assert len(set(dft.REASONS)) == len(dft.REASONS), "词表不许有重复项"
    assert {"none", "other"} <= set(dft.REASONS)
    assert dft.DATA_CHECKS == ("verified", "unverifiable", "mismatch", "unknown", "none")


def _literal_codes() -> set[str]:
    """`ai_data_*` / `ai_tasks` / `figureverify` 里写成字面量的稳定码：`TaskError` / `PrepareError` 的首参、`reason_code=` 关键字、
    `{"reason_code": …}` 字典值、`_check(…)` 的第五参、`_render(…)` 的第三参。"""
    positional = {"TaskError": 0, "PrepareError": 0, "_check": 4, "_render": 2}
    files = sorted(ENGINE.glob("ai_data_*.py")) + [
        ENGINE / "ai_tasks.py",
        ENGINE / "figureverify.py",
    ]

    def text(node):
        return (
            node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None
        )

    out: set[str] = set()
    for f in files:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call):
                name = getattr(n.func, "id", getattr(n.func, "attr", None))
                at = positional.get(name)
                if at is not None and len(n.args) > at and text(n.args[at]):
                    out.add(text(n.args[at]))
                out.update(
                    text(k.value) for k in n.keywords if k.arg == "reason_code" and text(k.value)
                )
            elif isinstance(n, ast.Dict):
                out.update(
                    text(v)
                    for k, v in zip(n.keys, n.values, strict=True)
                    if text(k) == "reason_code" and text(v)
                )
    return {c for c in out if re.fullmatch(r"[a-z][a-z0-9_]*", c)}


def test_every_literal_stable_code_is_in_the_closed_set():
    found = _literal_codes()
    assert {"data_changed", "prepare_target_exists", "disk_full", "data_mismatch"} <= found, (
        "扫描器要真的扫到东西"
    )
    missing = found - set(dft.REASONS)
    assert not missing, f"新的稳定码要补进 datafigtelemetry.REASONS 与代理契约：{sorted(missing)}"


def test_counter_proof_the_scan_goes_red_when_a_code_is_removed():
    """反证：从闭集里拿掉一个真存在的码，上面那条判据就红。"""
    shrunk = set(dft.REASONS) - {"prepare_target_exists"}
    assert _literal_codes() - shrunk == {"prepare_target_exists"}


def test_the_event_table_uses_exactly_these_vocabularies():
    spec = telemetry.EVENTS[EVENT]
    enums = {
        "outcome": dft.OUTCOMES,
        "data_check": dft.DATA_CHECKS,
        "reason": dft.REASONS,
        "source": dft.SOURCES,
        "file_kind": dft.FILE_KINDS,
        "size_bucket": dft.SIZE_BUCKETS,
        "rows_bucket": dft.ROWS_BUCKETS,
        "cols_bucket": dft.COLS_BUCKETS,
        "family": dft.FAMILY_VALUES,
        "mark": dft.MARK_VALUES,
    }
    for key, values in enums.items():
        assert spec[key] == {"kind": "enum", "values": tuple(values)}, key
    assert (
        spec["candidates"]["max"] == 50
        and spec["chosen_rank"]["max"] == 50
        and spec["rounds"]["max"] == 20
    )
    assert spec["merged"]["kind"] == "bool" and spec["large"]["kind"] == "bool"
    assert set(spec) == set(enums) | {"candidates", "chosen_rank", "merged", "large", "rounds"}
    assert all(s["kind"] in ("enum", "int", "bool") for s in spec.values()), (
        "没有 dict / list / 自由文本"
    )
    assert "data_figure_started" not in telemetry.EVENTS


# --------------------------------------------------------------------------- properties
def test_properties_pass_the_validator_and_carry_no_free_text(tmp_path):
    shape = feedback.shape_of(_summary(tmp_path))
    assert any(CANARY_COLUMN in json.dumps(c) for c in shape["columns"]), "前提：形状里确有列名"
    props = dft.properties(
        outcome="not_drawn",
        data_check="none",
        reason="render_failed",
        source="prepared",
        shape=shape,
        family="comparison",
        mark="box",
        candidates=4,
        chosen_rank=1,
        merged=True,
        large=False,
        rounds=2,
    )
    assert telemetry.validate(EVENT, props) == props
    blob = json.dumps(props)
    assert not [c for c in CANARIES if c in blob]
    assert (
        props["file_kind"] == "csv"
        and props["rows_bucket"] == "r_le_100"
        and props["cols_bucket"] == "c_le_3"
    )
    assert props["size_bucket"] == "b_le_100k"
    assert all(isinstance(v, (str, bool, int)) for v in props.values())


def test_canaries_injected_into_every_input_never_reach_the_output(tmp_path):
    shape = feedback.shape_of(_summary(tmp_path))
    shape.update(
        file_kind=CANARY_FILE,
        size_bucket=CANARY_PATH,
        rows_bucket=CANARY_CELL,
        cols_bucket=CANARY_WORDS,
    )
    props = dft.properties(
        outcome=CANARY_WORDS,
        data_check=CANARY_MODEL,
        reason=f"{CANARY_PATH} {CANARY_WORDS}",
        source=CANARY_FILE,
        shape=shape,
        family=CANARY_COLUMN,
        mark=CANARY_MODEL,
        candidates=CANARY_WORDS,
        chosen_rank=CANARY_PATH,
        merged=CANARY_FILE,
        large=CANARY_CELL,
        rounds=10**9,
    )
    assert telemetry.validate(EVENT, props) == props
    blob = json.dumps(props)
    assert not [c for c in CANARIES if c in blob]
    assert props["reason"] == "other" and props["family"] == "other" and props["mark"] == "other"
    assert props["file_kind"] == "none" and props["size_bucket"] == "none"
    assert props["merged"] is False and props["large"] is False, "只认真的 True"
    assert props["rounds"] == 20 and props["candidates"] == 0, "非整数一律 0；超上限的整数封顶"
    assert (
        dft.properties(outcome="drawn", rounds=10**9, candidates=10**9, chosen_rank=10**9)["rounds"]
        == 20
    )


def test_validator_rejects_free_text_properties():
    ok = dft.properties(outcome="drawn")
    for prop, value in (
        ("file_name", CANARY_FILE),
        ("columns", [CANARY_COLUMN]),
        ("model", CANARY_MODEL),
    ):
        with pytest.raises(telemetry._Invalid):
            telemetry.validate(EVENT, {**ok, prop: value})
    for prop in ("outcome", "reason", "family", "mark", "file_kind"):
        with pytest.raises(telemetry._Invalid):
            telemetry.validate(EVENT, {**ok, prop: CANARY_WORDS})


def test_main_mark_is_the_first_main_layer_else_layer_zero():
    layers = [
        SimpleNamespace(mark="points", role="overlay"),
        SimpleNamespace(mark="box", role="main"),
    ]
    assert dft.kinds_of(SimpleNamespace(family="comparison", layers=layers)) == (
        "comparison",
        "box",
    )
    only = [SimpleNamespace(mark="line", role="overlay")]
    assert dft.kinds_of(SimpleNamespace(family="trend", layers=only)) == ("trend", "line")
    assert dft.kinds_of(None) == ("none", "none")
    assert dft.kinds_of(SimpleNamespace(family="trend", layers=[])) == ("trend", "none")


def test_worst_case_payload_fits_the_proxy_body_limit():
    spec = telemetry.EVENTS[EVENT]
    props = {
        k: (
            v["max"]
            if v["kind"] == "int"
            else True
            if v["kind"] == "bool"
            else max(v["values"], key=len)
        )
        for k, v in spec.items()
    }
    assert telemetry.validate(EVENT, props) == props
    payload = {
        "schema_version": 1,
        "distinct_id": "x" * 36,
        "event": EVENT,
        "properties": {**telemetry._auto_props(), **props},
    }
    assert len(json.dumps(payload)) < 8 * 1024 - 1024


# --------------------------------------------------------------------------- 出口 A：采用提交
def test_commit_outcomes_drawn_mismatch_not_drawn(sent, tmp_path):
    consent(sent)
    values = _summary(tmp_path)
    project_dir = str(tmp_path / "proj")
    datafigsettle.commit(project_dir, _sess(), _item(), {"data_check": "verified"}, True, values)
    datafigsettle.commit(project_dir, _sess(), _item(), {"data_check": "mismatch"}, True, values)
    datafigsettle.commit(
        project_dir,
        _sess(),
        _item(),
        {"reason_code": "data_changed", "data_check": "verified"},
        False,
        values,
    )
    drawn, mismatch, failed = (p["properties"] for p in results(sent))
    assert (drawn["outcome"], drawn["data_check"], drawn["reason"]) == ("drawn", "verified", "none")
    assert (mismatch["outcome"], mismatch["data_check"]) == ("mismatch", "mismatch")
    assert (failed["outcome"], failed["data_check"], failed["reason"]) == (
        "not_drawn",
        "none",
        "data_changed",
    )
    assert drawn["family"] == "comparison" and drawn["mark"] == "box"
    assert drawn["candidates"] == 3 and drawn["chosen_rank"] == 1 and drawn["source"] == "direct"
    assert drawn["rounds"] == 0 and drawn["merged"] is False and drawn["large"] is False
    assert drawn["file_kind"] == "csv" and drawn["rows_bucket"] == "r_le_100"
    blob = json.dumps(sent)
    assert not [c for c in CANARIES if c in blob] and str(tmp_path) not in blob


def test_commit_of_a_prepared_table_carries_source_and_rounds(sent, tmp_path):
    consent(sent)
    prepared = SimpleNamespace(session=SESSION_ID, rounds=3)
    datafigsettle.commit(
        str(tmp_path),
        _sess(prepared=prepared, merged=True, large=True),
        _item(),
        {"data_check": "unknown"},
        True,
        None,
    )
    (event,) = results(sent)
    props = event["properties"]
    assert props["source"] == "prepared" and props["rounds"] == 3
    assert props["merged"] is True and props["large"] is True
    assert props["file_kind"] == "none" and props["rows_bucket"] == "none", "取不到摘要时记 none 档"
    assert SESSION_ID not in json.dumps(event)


def test_an_unknown_reason_code_is_sent_as_other(sent, tmp_path):
    consent(sent)
    datafigsettle.commit(
        str(tmp_path),
        _sess(),
        _item(),
        {"reason_code": f"executor_error:{CANARY_WORDS}"},
        False,
        None,
    )
    (event,) = results(sent)
    assert event["properties"]["reason"] == "other" and CANARY_WORDS not in json.dumps(event)


# --------------------------------------------------------------------------- 出口 B：整理会话失败 / 取消
def test_prepare_sends_once_per_session_and_state(sent, tmp_path):
    consent(sent)
    for _ in range(3):
        datafigsettle.prepare(str(tmp_path), SESSION_ID, "prepare_failed", "max_turns", 2)
    datafigsettle.prepare(str(tmp_path), "ps_other", "prepare_failed", "max_turns", 1)
    datafigsettle.prepare(str(tmp_path), "ps_third", "prepare_cancelled", "cancelled", 1)
    failed, other, cancelled = (p["properties"] for p in results(sent))
    assert (failed["outcome"], failed["reason"], failed["rounds"]) == (
        "prepare_failed",
        "max_turns",
        2,
    )
    assert failed["source"] == "prepared" and failed["data_check"] == "none"
    assert failed["family"] == "none" and failed["mark"] == "none" and failed["file_kind"] == "none"
    assert failed["candidates"] == 0 and failed["chosen_rank"] == 0
    assert other["rounds"] == 1
    assert (cancelled["outcome"], cancelled["reason"]) == ("prepare_cancelled", "cancelled")
    assert SESSION_ID not in json.dumps(sent)


def test_prepare_ignores_states_that_are_not_terminal(sent, tmp_path):
    consent(sent)
    for state in ("ready", "asking", "running", "adopted", "drawn", CANARY_WORDS):
        datafigsettle.prepare(str(tmp_path), SESSION_ID, state, "internal", 1)
    assert results(sent) == []


def test_prepare_reason_outside_the_closed_set_becomes_internal(sent, tmp_path):
    consent(sent)
    datafigsettle.prepare(str(tmp_path), SESSION_ID, "prepare_failed", f"boom {CANARY_PATH}", 1)
    (event,) = results(sent)
    assert event["properties"]["reason"] == "internal" and "zz_alice" not in json.dumps(event)


# --------------------------------------------------------------------------- 出口 C：这张表画不出
def test_nothing_is_sent_once_per_table_and_ask_is_never_sent(sent, tmp_path):
    consent(sent)
    values = _summary(tmp_path)
    project_dir, key = str(tmp_path / "p"), feedback.table_key("data", "t.csv", None)
    nothing = {"kind": "nothing", "reasons": ["no_numeric_column", "table_not_found"]}
    for _ in range(3):
        datafigsettle.nothing(
            project_dir, key, nothing, values, prepared=False, merged=False, rounds=0
        )
    datafigsettle.nothing(
        project_dir,
        feedback.table_key("other"),
        nothing,
        None,
        prepared=True,
        merged=True,
        rounds=2,
    )
    for kind in ("ask", "candidates", "weird"):
        datafigsettle.nothing(
            project_dir,
            feedback.table_key(kind),
            {"kind": kind},
            values,
            prepared=False,
            merged=False,
            rounds=0,
        )
    datafigsettle.nothing(  # 另一个项目里同样的键 = 另一张表
        str(tmp_path / "q"), key, nothing, values, prepared=False, merged=False, rounds=0
    )
    first, second, third = (p["properties"] for p in results(sent))
    assert first["outcome"] == "nothing" and first["reason"] == "no_numeric_column"
    assert first["data_check"] == "none" and first["family"] == "none" and first["mark"] == "none"
    assert first["file_kind"] == "csv" and first["source"] == "direct" and first["rounds"] == 0
    assert (second["source"], second["merged"], second["rounds"]) == ("prepared", True, 2)
    assert third["outcome"] == "nothing"


def test_the_nothing_dedupe_table_is_bounded(sent, tmp_path):
    consent(sent)
    assert datafigsettle.MAX_SEEN >= 64
    for i in range(datafigsettle.MAX_SEEN + 5):
        datafigsettle.nothing(
            str(tmp_path),
            f"k{i}",
            {"kind": "nothing", "reasons": ["x"]},
            None,
            prepared=False,
            merged=False,
            rounds=0,
        )
    assert len(datafigsettle._NOTHING_SEEN) == datafigsettle.MAX_SEEN


# --------------------------------------------------------------------------- 没同意 / 过期 / 硬开关 / 舞台：零调用
def _fire_everything(project_dir: str, tmp_path) -> None:
    nothing = {"kind": "nothing", "reasons": ["no_usable_table"]}
    datafigsettle.commit(project_dir, _sess(), _item(), {"data_check": "verified"}, True, None)
    datafigsettle.prepare(project_dir, SESSION_ID, "prepare_failed", "internal", 1)
    datafigsettle.nothing(project_dir, "k", nothing, None, prepared=False, merged=False, rounds=0)


def test_no_consent_sends_nothing_and_does_not_even_call_capture(sent, spy, tmp_path):
    _fire_everything(str(tmp_path), tmp_path)  # unset
    telemetry.set_consent(telemetry.CONSENT_DISABLED)
    _fire_everything(str(tmp_path), tmp_path)
    assert spy == [] and results(sent) == []


def test_an_expired_consent_version_sends_nothing(sent, spy, tmp_path):
    telemetry._save(
        {
            "consent": "enabled",
            "consent_version": telemetry.CONSENT_VERSION - 1,
            "install_id": "i" * 36,
        }
    )
    _fire_everything(str(tmp_path), tmp_path)
    assert spy == [] and results(sent) == []


def test_the_hard_switch_beats_consent(sent, spy, tmp_path, monkeypatch):
    consent(sent)
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    _fire_everything(str(tmp_path), tmp_path)
    assert spy == [] and results(sent) == []


def test_a_stage_copy_project_never_sends_or_records_and_a_normal_one_does(
    sent, spy, tmp_path, stage_dir
):
    consent(sent)
    stage = stage_dir
    assert onboardingstage.is_stage_path(stage)
    _fire_everything(str(stage), tmp_path)
    assert spy == [] and results(sent) == []
    _fire_everything(str(tmp_path / "normal"), tmp_path)  # 反证：同样的调用换成普通项目就发
    assert len(spy) == 3 and len(results(sent)) == 3


def test_a_capture_that_explodes_never_reaches_the_caller(sent, tmp_path, monkeypatch):
    consent(sent)

    def boom(*a, **k):
        raise RuntimeError("telemetry down")

    monkeypatch.setattr(telemetry, "capture", boom)
    _fire_everything(str(tmp_path), tmp_path)  # 不抛即过


# --------------------------------------------------------------------------- 接线：真走产品出口
def _event_blob(events: list[dict]) -> str:
    return json.dumps(events)


@needs_worker
def test_propose_nothing_sends_once_per_table_with_the_feedback_switch_off(project, sent, spy):
    """C 出口走真 `propose`：开关 `ai.data_figure.feedback` 缺省关，事件照发；同一张表重发 propose 只有第一次。"""
    _m, client, figs, _state = project
    consent(sent)
    assert feedback.enabled() is False
    put(figs, f"data/{CANARY_FILE}.csv", [["a", "b"]] + [["x", "y"]] * 6)  # 没有数值列：画不出
    put(figs, "data/other.csv", [["a", "b"]] + [["x", "y"]] * 6)
    for _ in range(3):
        body = client.post(
            "/api/ai/data-figure/propose", json={"folder": "data", "table": f"{CANARY_FILE}.csv"}
        ).get_json()
        assert body["kind"] == "nothing", body
    second = client.post(
        "/api/ai/data-figure/propose", json={"folder": "data", "table": "other.csv"}
    ).get_json()
    assert second["kind"] == "nothing"
    events = results(sent)
    assert len(events) == 2
    props = events[0]["properties"]
    assert props["outcome"] == "nothing" and props["reason"] == body["reasons"][0]
    assert props["file_kind"] == "csv" and props["source"] == "direct"
    assert not [c for c in CANARIES if c in _event_blob(events)] and str(figs) not in _event_blob(
        events
    )
    assert feedback.attempts_for(str(figs.resolve())) == [], "开关关着：内存记录没有、事件有"


@needs_worker
def test_with_the_feedback_switch_on_the_event_is_the_same_and_the_record_exists_too(
    project, sent, spy, monkeypatch
):
    """开关打开时：事件照样每表只发第一次（去重不借那份记录的 `nothing_counted`），诊断包的记录也在。"""
    _m, client, figs, _state = project
    consent(sent)
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": True, "feedback": True}}
    )
    feedback.reset_for_tests()
    put(figs, "data/words.csv", [["a", "b"]] + [["x", "y"]] * 6)
    for _ in range(3):
        client.post("/api/ai/data-figure/propose", json={"folder": "data", "table": "words.csv"})
    assert len(results(sent)) == 1
    assert [r["state"] for r in feedback.attempts_for(str(figs.resolve()))] == ["nothing"]
    feedback.reset_for_tests()  # 记录被清（进程内存的另一份）不影响事件的去重
    client.post("/api/ai/data-figure/propose", json={"folder": "data", "table": "words.csv"})
    assert len(results(sent)) == 1


@needs_worker
def test_propose_nothing_in_a_stage_copy_sends_nothing(project, sent, spy, monkeypatch):
    _m, client, figs, _state = project
    consent(sent)
    monkeypatch.setattr(onboardingstage, "is_stage_path", lambda path: True)
    put(figs, "data/words.csv", [["a", "b"]] + [["x", "y"]] * 6)
    body = client.post(
        "/api/ai/data-figure/propose", json={"folder": "data", "table": "words.csv"}
    ).get_json()
    assert body["kind"] == "nothing"
    assert spy == [] and results(sent) == []


@needs_worker
def test_commit_sends_one_event_and_a_deduped_resend_sends_none(project, sent, spy):
    """A 出口走真提交：落盘一条 `drawn`；同一请求号重发回 `deduped`，不再发。"""
    _m, client, figs, _state = project
    consent(sent)
    rows = [["group", CANARY_COLUMN]] + [
        [g, round(2 + gi * 1.5 + k * 0.3, 3)] for gi, g in enumerate("abc") for k in range(6)
    ]
    put(figs, f"data/{CANARY_FILE}.csv", rows)
    body = client.post(
        "/api/ai/data-figure/propose", json={"folder": "data", "table": f"{CANARY_FILE}.csv"}
    ).get_json()
    assert body["kind"] == "candidates", body
    assert feedback.enabled() is False
    first = commit_item(
        client, body["session"], body["items"][0]["id"], rid="rid-dft-0001"
    ).get_json()
    again = commit_item(
        client, body["session"], body["items"][0]["id"], rid="rid-dft-0001"
    ).get_json()
    assert first["task"]["outcome"] == "completed" and again["task"]["deduped"] is True
    events = results(sent)
    assert len(events) == 1, "去重的重发不发"
    props = events[0]["properties"]
    assert props["outcome"] == "drawn" and props["data_check"] == first["data_check"]
    assert (
        props["source"] == "direct"
        and props["chosen_rank"] == 0
        and props["candidates"] == len(body["items"])
    )
    assert props["file_kind"] == "csv" and props["family"] in recipe_mod.FAMILIES
    assert props["mark"] in recipe_mod.MARKS and props["rounds"] == 0
    blob = _event_blob(events)
    assert not [c for c in CANARIES if c in blob] and body["session"] not in blob
    # 采用另一个备选 = 另一次尝试：再发一条
    if len(body["items"]) > 1:
        commit_item(client, body["session"], body["items"][1]["id"], rid="rid-dft-0002")
        assert [p["properties"]["chosen_rank"] for p in results(sent)] == [0, 1]
    assert feedback.attempts_for(str(figs.resolve())) == []


@needs_worker
def test_propose_and_commit_inside_a_real_stage_copy_send_nothing(project, sent, spy, stage_dir):
    """引导舞台副本里走一遍 propose（画不出）→ 另一张表 propose → commit：用**真**的 `is_stage_path`（项目真的开在舞台根下），零调用。
    对照：同样的流程在普通项目里发（见上面几条）；这里先在普通项目里跑一遍证明这条流程本身会发，再换到舞台副本。"""
    m, client, figs, _state = project
    consent(sent)
    rows = [["group", "value_mV"]] + [
        [g, round(2 + gi * 1.5 + k * 0.3, 3)] for gi, g in enumerate("abc") for k in range(6)
    ]

    def flow(root: Path, pj: str = "") -> None:
        q = f"?pj={pj}" if pj else ""
        put(root, "data/g.csv", rows)
        put(root, "data/words.csv", [["a", "b"]] + [["x", "y"]] * 6)
        words = client.post(
            f"/api/ai/data-figure/propose{q}", json={"folder": "data", "table": "words.csv"}
        ).get_json()
        assert words["kind"] == "nothing"
        body = client.post(
            f"/api/ai/data-figure/propose{q}", json={"folder": "data", "table": "g.csv"}
        ).get_json()
        assert body["kind"] == "candidates", body
        out = client.post(
            f"/api/ai/data-figure/commit{q}",
            json={"session": body["session"], "id": body["items"][0]["id"]},
        ).get_json()
        assert out["task"]["outcome"] == "completed", out

    flow(figs)
    assert [p["properties"]["outcome"] for p in results(sent)] == ["nothing", "drawn"]
    sent.clear()
    spy.clear()
    stage = stage_dir
    (stage / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    assert onboardingstage.is_stage_path(stage)
    opened = m.open_project(str(stage))
    flow(stage, opened["id"])
    assert spy == [] and results(sent) == []


@needs_worker
def test_a_commit_the_task_layer_reports_as_deduped_sends_nothing(project, sent, spy, monkeypatch):
    """`run_task` 回 `deduped`（同一请求号已有任务）的那一条出口：与首次提交同一个函数，但不发。"""
    _m, client, figs, _state = project
    consent(sent)
    put(
        figs,
        "data/g.csv",
        [["group", "value_mV"]]
        + [[g, round(2 + gi + k * 0.3, 3)] for gi, g in enumerate("abc") for k in range(6)],
    )
    body = client.post(
        "/api/ai/data-figure/propose", json={"folder": "data", "table": "g.csv"}
    ).get_json()
    real = ai_tasks.run_task
    monkeypatch.setattr(ai_tasks, "run_task", lambda env, ex: {**real(env, ex), "deduped": True})
    out = commit_item(
        client, body["session"], body["items"][0]["id"], rid="rid-dft-0009"
    ).get_json()
    assert out["task"]["deduped"] is True
    assert spy == [] and results(sent) == []


def _fail_a_prepare_session(client, monkeypatch):
    bad = f'# {CANARY_WORDS}\nraise RuntimeError("{CANARY_WORDS}")\n'
    use_model(
        monkeypatch,
        Counting(
            [
                turn(call("create_file", content=bad)),
                turn(call("run_python", source="data/run1.log")),
                turn(call("finish", summary=f"done {CANARY_WORDS}")),
            ]
        ),
    )
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": CANARY_WORDS}
    ).get_json()
    assert out["state"] == "failed", out
    return out


@pytest.mark.parametrize("feedback_switch", [False, True])
def test_a_failed_prepare_session_sends_one_event_whatever_the_feedback_switch_says(
    api, sent, spy, monkeypatch, feedback_switch
):
    """B 出口走真会话：整理失败落一条 `prepare_failed`，**开关开不开都一样**；**发送包**里「数据出图」一节只在开关开着时才有
    （导出包任何时候都没有，所以必须看发送包——开关打开的那一半是这条判据不空转的对照）。"""
    _m, client, figs, _state = api
    consent(sent)
    base = config.ai_settings
    monkeypatch.setattr(
        config,
        "ai_settings",
        lambda: {"data_figure": {**base()["data_figure"], "feedback": feedback_switch}},
    )
    for name in (
        diagsend.ENV_ENABLE,
        diagsend.ENV_HARD_OFF,
        diagsend.ENV_ENDPOINT,
        diagsend.ENV_DEV_LOOPBACK,
    ):
        monkeypatch.delenv(name, raising=False)
    diagsend.reset_for_tests()
    feedback.reset_for_tests()
    assert feedback.enabled() is feedback_switch
    out = _fail_a_prepare_session(client, monkeypatch)
    (event,) = results(sent)
    props = event["properties"]
    assert props["outcome"] == "prepare_failed" and props["source"] == "prepared"
    assert props["reason"] in dft.PREPARE_REASONS and props["rounds"] == 1
    assert props["data_check"] == "none" and props["file_kind"] == "none"
    blob = _event_blob([event])
    assert out["sid"] not in blob and CANARY_WORDS not in blob and str(figs) not in blob
    entries = _bundle_entries(client)
    assert ("detail-data-figure.json" in entries) is feedback_switch
    # 再读一次会话状态不会再发（不靠轮询）
    client.get(f"/api/ai/data-prepare/{out['sid']}")
    assert len(results(sent)) == 1
    diagsend.reset_for_tests()
    feedback.reset_for_tests()


def test_a_failed_prepare_session_without_consent_sends_nothing(api, sent, spy, monkeypatch):
    _m, client, _figs, _state = api
    _fail_a_prepare_session(client, monkeypatch)
    assert spy == [] and results(sent) == []
