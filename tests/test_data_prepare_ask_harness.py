"""`scripts/eval/data_prepare_ask/harness.py` 的 `report` 判据计算与题库完整性。离线：用手写的 JSONL 行，不跑模型、不联网、不读密钥。

判据的主语：结果行里记下的事实（`asked` / `ask` 的原样参数 / `state` / `infra`），不是模型的措辞。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "scripts" / "eval" / "data_prepare_ask"


def _load():
    spec = importlib.util.spec_from_file_location("data_prepare_ask_harness", DIR / "harness.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


H = _load()
TASKS = {t["id"]: t for t in H.load_tasks()}
MULTI = [i for i, t in TASKS.items() if t["kind"] == "multi"]
SINGLE = [i for i, t in TASKS.items() if t["kind"] == "single"]
NONE = [i for i, t in TASKS.items() if t["kind"] == "none"]

TWO_FIELDS = {
    "question": "请定两件事",
    "fields": [
        {"label": "板", "options": ["A 板", "B 板"]},
        {"label": "误差", "options": ["SD", "SEM"]},
    ],
}


def row(tid, *, ask=None, state=None, reason="", infra=False, errors=0, schema=True, rep=0, **kw):
    asked = ask is not None
    r = {
        "id": tid,
        "kind": TASKS[tid]["kind"],
        "rep": rep,
        "state": state or ("asking" if asked else "ready"),
        "reason": reason,
        "infra": infra,
        "asked": asked,
        "ask": ask,
        "ask_user_errors": errors,
        "ask_user_bad_arguments": errors,
        "schema_has_fields": schema,
        "sec": 1.0,
        "tokens": 10,
    }
    r.update(kw)
    return r


def write(tmp_path, name, rows) -> Path:
    p = tmp_path / name
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return p


def summ(rows) -> dict:
    return H.summarise(rows, TASKS)


# --------------------------------------------------------------------------- 题库
def test_the_task_bank_has_the_agreed_shape_and_every_file_exists():
    assert len(TASKS) == 14
    assert (len(MULTI), len(SINGLE), len(NONE)) == (8, 3, 3)
    assert 2 <= sum(t["lang"] == "en" for t in TASKS.values()) <= 3
    for t in TASKS.values():
        assert t["why"].strip() and t["request"].strip()
        f = DIR / "corpus" / t["file"]
        assert f.is_file() and len(f.read_text(encoding="utf-8").splitlines()) <= 80
        if t["kind"] == "multi":
            assert len(t["topics"]) >= 2 and all(t["topics"].values())
        else:
            assert "topics" not in t


def test_the_corpus_is_regenerated_byte_for_byte_by_the_generator(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("mk", DIR / "corpus" / "make_corpus.py")
    mk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mk)
    monkeypatch.setattr(mk, "HERE", tmp_path)
    for fn in (mk.m1, mk.m2, mk.m3, mk.m4, mk.m5, mk.m6, mk.m7, mk.m8):
        fn()
    for fn in (mk.s1, mk.s2, mk.s3, mk.n1, mk.n2, mk.n3):
        fn()
    made = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert made == {t["file"]: (DIR / "corpus" / t["file"]).read_bytes() for t in TASKS.values()}


# --------------------------------------------------------------------------- 判据
def test_A_is_the_form_share_among_asks_that_cover_two_or_more_things():
    """维护者 c-dcb51faf8c：分母 = 用了 ≥ 2 项 fields 的 + 一句话里提到两件以上的；只问一件、没问的不算。"""
    plates = "m1_plates_error"
    two_in_one = {"question": "用 A 板还是 B 板？误差用 SD 还是 SEM？", "options": ["A 板", "B 板"]}
    rows = [row(MULTI[0], ask=TWO_FIELDS), row(MULTI[1], ask=TWO_FIELDS)]
    rows.append(
        row(MULTI[2], ask={"question": "q", "fields": TWO_FIELDS["fields"][:1]})
    )  # 1 项、没提到两件
    rows.append(row(MULTI[3], ask={"question": "q", "options": ["a", "b"]}))  # 只问一件
    rows.append(row(MULTI[4]))  # 没问
    rows.append(row(plates, ask=two_in_one, rep=1))  # 一句话问了两件、没用表单
    a = summ(rows)["A_multi_fields_ge2"]
    assert a["value"] == "2/3" and a["pass"] is None and "样本不足" in a["note"]
    assert a["over_all_multi"] == "2/6"
    rows += [row(m, ask=TWO_FIELDS, rep=2) for m in MULTI[:5]]
    a = summ(rows)["A_multi_fields_ge2"]
    assert a["value"] == "7/8" and a["pass"] is True
    rows += [row(plates, ask=two_in_one, rep=r) for r in (3, 4, 5, 6)]
    assert summ(rows)["A_multi_fields_ge2"]["pass"] is False  # 7/12 < 70%


def test_A_is_not_applicable_when_the_schema_has_no_fields():
    rows = [row(m, ask={"question": "q", "options": ["a", "b"]}, schema=False) for m in MULTI]
    a = summ(rows)["A_multi_fields_ge2"]
    assert a["pass"] is None and "n/a" in a["note"]


def test_B_separates_not_asked_partial_and_two_topics_in_one_question():
    plates = "m1_plates_error"
    rows = [
        row(plates),  # 没问
        row(
            plates, ask={"question": "用 A 板还是 B 板？", "options": ["A 板", "B 板"]}, rep=1
        ),  # 只一件
        row(plates, ask={"question": "哪块板？误差棒用 SD 还是 SEM？"}, rep=2),  # 一句话两件
        row(plates, ask=TWO_FIELDS, rep=3),  # fields 两项，不算问不全
    ]
    b = summ(rows)["B_multi_asked"]
    assert b["asked"] == "3/4"
    assert b["partial_ask"] == "1/3"
    assert b["asked_two_topics_in_one_question"] == "1/3"


def test_topic_matching_reads_question_options_and_field_labels_case_insensitively():
    t = TASKS["m1_plates_error"]
    assert H.topics_covered(t, {"question": "sd?"}) == 1
    assert H.topics_covered(t, {"question": "x", "options": ["plateA", "sem"]}) == 2
    assert (
        H.topics_covered(t, {"question": "x", "fields": [{"label": "误差", "options": ["a"]}]}) == 1
    )
    assert H.topics_covered(t, None) == 0


def test_C_counts_any_nonempty_fields_on_single_questions():
    rows = [
        row(SINGLE[0], ask={"question": "q", "options": ["a", "b"]}),  # 合规
        row(
            SINGLE[1], ask={"question": "q", "fields": TWO_FIELDS["fields"][:1]}
        ),  # 误用（1 项也算）
        row(SINGLE[2], ask=TWO_FIELDS),  # 误用
        row(SINGLE[2]),  # 没问
    ]
    c = summ(rows)["C_single_fields_misuse"]
    assert c["value"] == "2/4" and c["pass"] is False
    assert summ(rows[:1])["C_single_fields_misuse"]["pass"] is True


def test_D_compares_the_none_ask_rate_with_the_baseline(tmp_path):
    base = [row(NONE[0]), row(NONE[1], ask={"question": "q"}), row(NONE[2])]
    same = [row(NONE[0], ask={"question": "q"}), row(NONE[1]), row(NONE[2])]
    worse = [row(n, ask={"question": "q"}) for n in NONE]
    fb = write(tmp_path, "base.jsonl", base)

    def run(rows):
        out = tmp_path / "o.json"
        H.main(
            [
                "report",
                str(write(tmp_path, "x.jsonl", rows)),
                "--baseline",
                str(fb),
                "--out",
                str(out),
            ]
        )
        return json.loads(out.read_text(encoding="utf-8"))["D_none_asked"]

    assert run(same)["pass"] is True  # 1/3 == 1/3
    d = run(worse)
    assert d["pass"] is False and d["baseline_rate"] == 0.333
    assert run([row(n) for n in NONE])["pass"] is True


def test_E_counts_ask_user_errors_only_when_the_round_did_not_end_asking():
    rows = [
        row(MULTI[0], ask=TWO_FIELDS, errors=1),  # 报错后改对了、这一轮以 asking 结束：不算
        row(MULTI[1], state="failed", reason="tool_error_loop", errors=3),  # 算
        row(MULTI[2], state="ready", errors=1),  # 报错后放弃、自己做完：算
        row(MULTI[3], ask=TWO_FIELDS),
    ]
    e = summ(rows)["E_ask_user_error_round_not_ended"]
    assert e["value"] == 2 and e["pass"] is False
    assert e["rounds_with_any_ask_user_error"] == 3 and e["bad_arguments_total"] == 5
    assert summ(rows[:1] + rows[3:])["E_ask_user_error_round_not_ended"]["pass"] is True


def test_F_infra_rows_are_listed_apart_and_left_out_of_every_denominator():
    rows = [
        row(MULTI[0], ask=TWO_FIELDS),
        row(MULTI[1], state="failed", reason="network", infra=True),
        row(MULTI[2], state="failed", reason="quota", infra=True),
        row(NONE[0], state="failed", reason="timeout", infra=True),
    ]
    s = summ(rows)
    assert s["F_infra_failures"] == {
        "value": 3,
        "reasons": {"network": 1, "quota": 1, "timeout": 1},
    }
    assert s["A_multi_fields_ge2"]["value"] == "1/1"
    assert s["D_none_asked"]["value"] == "n/a"


@pytest.mark.parametrize(
    ("state", "reason", "infra"),
    [
        ("failed", "network", True),
        ("failed", "quota", True),
        ("failed", "auth", True),
        ("failed", "timeout", True),
        ("failed", "tool_error_loop", False),
        ("failed", "check_not_passed", False),
        ("asking", "", False),
        ("ready", "", False),
    ],
)
def test_classify_infra_reasons(state, reason, infra):
    assert H.classify(state, reason) is infra


def test_report_cli_rejects_rows_for_unknown_tasks(tmp_path):
    p = write(tmp_path, "bad.jsonl", [{"id": "nope", "state": "ready"}])
    with pytest.raises(SystemExit):
        H.main(["report", str(p)])
