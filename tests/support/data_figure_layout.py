"""真实版式用例集：宽表、Excel 版式与「一句话点名多列」，量**用户什么都没答时**数据页给的第一张图（只跑规则，不调模型、不联网）。

用例在 `tests/fixtures/data_figure_cases/layout_cases.json`，来自外部评审 2026-12-11（附录 B-1 的 19 份表、B-2 的 8 句话；表是评审用固定种子生成的合成数据）。
与 `recommend_cases.json` 的分工：那边带着标准答案里的列角色（`picks`）量「答对之后规则能画到哪」；这边**不带任何答案**（只带用户的那句话），
量的是默认行为——评审指出用户体验差在这里，而那 41 条几乎都是 4 列以内的整洁表。

**用例字段**：`id`（`LC-` 表、`LH-` 一句话）/ `title` / `source` / `tables`（`{文件名: CSV 文本}`；XLSX 写成 `{"sheet": 名, "rows": [[格…]…]}`，现场生成，
不提交二进制）/ `hint`（可选，用户的那句话）/ `expect`（默认的期望）/ `needs`（可选：按维护者裁决，默认**不该**自动画对、要用户点选或确认之后才对的表）/
`status`（上次量出的判定，`write_back` 写；测试据此做双向棘轮）。

`expect` 的键（都可选）：`acceptable_top`（第一张属于这些画法就算对；画法名同 `data_figure_recommend.METHODS`，另加 `EXTRA_METHODS`）、
`forbidden`（第一张不许是这些）、`x`（横轴列名；`null` = 不该有横轴）、`y`（纵轴画的列，按集合比）、`forbidden_y`（纵轴不许出现这些列）、
`replicates`（真 = 应按重复测量合并）。`needs = {kind: confirm | option, ruling, after}`：默认只按 `forbidden` / `forbidden_y` 判（不许画出有害的图），
`after = {answers, acceptable_top}` 是用户点了 / 确认了之后的期望（`null` = 那个选项还没做）。

**判定** `verdict`：`ok` / `wrong`（第一张不合期望）/ `unreadable`（读不成或没有备选）/ `asks`（先问问题）/ `needs`（裁决要用户来定，且默认没画出有害的图）。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import data_figure_recommend as RC

from tavotto.engine import ai_data_propose as P

ROOT = Path(__file__).resolve().parents[2]
LAYOUT_FILE = ROOT / "tests" / "fixtures" / "data_figure_cases" / "layout_cases.json"
#: 公开数据考卷的原始文件（`data_figure_public`）
PUBLIC_DIR = ROOT / "tests" / "fixtures" / "data_figure_cases" / "public"
PROJECT = "layout-bench-project"
#: `classify` 现在给不出、但用例要求的画法（做出来时由 `classify` 认出、从这里删掉）；现在没有
EXTRA_METHODS: frozenset[str] = frozenset()
#: `expect.replicates` 没满足时的那一条
NOT_MERGED = "没有按重复测量合并"
VERDICTS = ("ok", "wrong", "unreadable", "asks", "needs")
EXPECT_KEYS = frozenset({"acceptable_top", "forbidden", "x", "y", "forbidden_y", "replicates"})
NEEDS_KINDS = ("confirm", "option")


def load_layout_cases(path: Path = LAYOUT_FILE) -> list[dict]:
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    return cases


def materialize(case: dict, root: Path) -> str:
    """把用例的表写进 `root/<id>/`（XLSX 用测试里的同一个最小写法现场生成）→ 文件夹名。"""
    folder = root / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    if "file" in case:  # 公开数据考卷：原样拷一份真实文件（`data_figure_public`）
        import shutil  # noqa: PLC0415

        src = PUBLIC_DIR / case["file"]
        shutil.copyfile(src, folder / src.name)
        return case["id"]
    for name, spec in case["tables"].items():
        if isinstance(spec, str):
            (folder / name).write_text(spec, encoding="utf-8")
            continue
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from tests.test_ai_data_profile import make_xlsx  # noqa: PLC0415 — 只有 XLSX 用例要

        make_xlsx(folder / name, {spec["sheet"]: spec["rows"]})
    return case["id"]


def run(case: dict, root: Path, answers: dict | None = None) -> dict:
    """懒模式出一次备选（不调模型）：只带用例的那句话与 `answers`（默认什么都不答）。"""
    folder = materialize(case, root)
    resp = P.propose(
        root,
        project=PROJECT,
        folder=folder,
        hint=case.get("hint"),
        render="lazy",
        answers={**(case.get("pick") or {}), **(answers or {})},
    )
    items = resp.get("items") or []
    top = next((it for it in items if it.get("recommended")), items[0] if items else None)
    # 横轴 / 纵轴 / 合并与否都读**第一张图自己的配方**（`values`），不读 `roles`：出图时丢掉或换掉了列，`roles` 不会跟着变
    drawn = (top or {}).get("values") or {}
    return {
        "kind": resp.get("kind"),
        "top": RC.method_of(top) if top else None,
        "x": drawn.get("x"),
        "y": list(drawn.get("y") or []),
        "replicates": bool(drawn.get("replicates")),
        "group": drawn.get("group"),
        "stack": list(drawn.get("stack") or []),
        "err": RC.error_columns_of(top) if top else None,
        "reasons": resp.get("reasons"),
        "session": resp.get("session"),
        "top_id": (top or {}).get("id"),
    }


def _misses(expect: dict, got: dict, *, harm_only: bool = False) -> list[str]:
    """`got` 哪几处不合 `expect`（空 = 合）。`harm_only`：只看「不许」的那几项。"""
    out = []
    if got["top"] in expect.get("forbidden", ()):
        out.append(f"top={got['top']} 是不该给的画法")
    bad_y = sorted(set(got["y"]) & set(expect.get("forbidden_y", ())))
    if bad_y:
        out.append(f"纵轴混进了 {bad_y}")
    if harm_only:
        return out
    if "acceptable_top" in expect and got["top"] not in expect["acceptable_top"]:
        out.append(f"top={got['top']}，应为 {expect['acceptable_top']}")
    if "x" in expect and got["x"] != expect["x"]:
        out.append(f"x={got['x']!r}，应为 {expect['x']!r}")
    if "y" in expect and set(got["y"]) != set(expect["y"]):
        out.append(f"y={got['y']}，应为 {expect['y']}")
    if expect.get("replicates") and not got["replicates"]:
        out.append(NOT_MERGED)
    return out


def judge(case: dict, root: Path) -> dict:
    """一条用例 → `{verdict, misses, got, after}`。"""
    got = run(case, root / "default")
    needs = case.get("needs")
    after = None
    if needs and needs.get("after"):
        a = run(case, root / "after", needs["after"]["answers"])
        after = {
            "got": a,
            "misses": _misses({"acceptable_top": needs["after"]["acceptable_top"]}, a),
        }
    if got["kind"] != "candidates":
        verdict = "asks" if got["kind"] == "ask" else "unreadable"
        return {"verdict": verdict, "misses": [str(got["kind"])], "got": got, "after": after}
    misses = _misses(case.get("expect") or {}, got, harm_only=bool(needs))
    verdict = "wrong" if misses else ("needs" if needs else "ok")
    return {"verdict": verdict, "misses": misses, "got": got, "after": after}


def run_all(cases: Sequence[dict], root: Path) -> list[tuple[dict, dict]]:
    return [(c, judge(c, root)) for c in cases]


def tally(rows: Sequence[tuple[dict, dict]]) -> dict:
    count = Counter(m["verdict"] for _c, m in rows)
    after = [m["after"] for _c, m in rows if m["after"] is not None]
    return {
        "cases": len(rows),
        **{v: count.get(v, 0) for v in VERDICTS},
        "after_ok": sum(1 for a in after if not a["misses"]),
        "after_measured": len(after),
    }


def format_report(rows: Sequence[tuple[dict, dict]]) -> str:
    lines = [f"{'用例':8s}{'判定':11s}{'第一张':18s}说明"]
    for c, m in rows:
        note = "；".join(m["misses"]) or c["title"]
        if m["after"] is not None:
            note += "　｜点选 / 确认后：" + (
                "对" if not m["after"]["misses"] else "；".join(m["after"]["misses"])
            )
        lines.append(f"{c['id']:8s}{m['verdict']:11s}{str(m['got']['top']):18s}{note}")
    t = tally(rows)
    lines.append(
        f"\n合计 {t['cases']} 条：对 {t['ok']}、错 {t['wrong']}、读不成 {t['unreadable']}、先问 {t['asks']}、"
        f"按裁决待用户点选 / 确认 {t['needs']}（其中点选后量过 {t['after_measured']} 条、对 {t['after_ok']} 条）"
    )
    return "\n".join(lines)


def check_case_shape(case: dict) -> None:
    """用例自身的形状（不跑规则）。"""
    assert set(case) <= {"id", "title", "source", "tables", "hint", "expect", "needs", "status"}, (
        case["id"]
    )
    assert case["id"].startswith(("LC-", "LH-")) and case["title"] and case["tables"], case["id"]
    assert len(case["tables"]) == 1, case["id"]
    known = set(RC.METHODS) | EXTRA_METHODS
    expect = case.get("expect") or {}
    assert set(expect) <= EXPECT_KEYS, case["id"]
    for key in ("acceptable_top", "forbidden"):
        assert set(expect.get(key, ())) <= known, (case["id"], key)
    needs = case.get("needs")
    if needs:
        assert needs["kind"] in NEEDS_KINDS and needs["ruling"], case["id"]
        assert "acceptable_top" not in expect, case["id"]  # 裁决说默认不自动画对：默认只判「不许」
        if needs.get("after"):
            assert set(needs["after"]["acceptable_top"]) <= known, case["id"]
    else:
        assert expect.get("acceptable_top"), case["id"]
    assert case.get("status") in VERDICTS, case["id"]


def write_back(path: Path = LAYOUT_FILE) -> list[tuple[dict, dict]]:
    """量一遍，把每条的判定写回 `status`（其余字段原样）。"""
    import tempfile  # noqa: PLC0415

    data = json.loads(path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="data-figure-layout-") as work:
        rows = run_all(data["cases"], Path(work))
    for c, m in rows:
        c["status"] = m["verdict"]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return rows


# --------------------------------------------------------------------------- 模型臂（连了 AI 的用户看到的第一张图）
def run_model(case: dict, root: Path, *, conn: dict, post=None, request_budget=None) -> dict:
    """连了 AI 时用户最终看到的第一张图：先出一次（规则臂）→ 同步等「读懂数据」→ 用户什么都没动，前端把建议直接并进 `answers` / 表头行
    （`dataFigureStore.onUnderstood` 的自动套用）→ 再出一次。返回与 `run` 同形，另带 `understanding`（任务结局）与 `wide`（建议里的排布）。"""
    from tavotto.engine import ai_data_roles as R  # noqa: PLC0415

    folder = materialize(case, root)
    extra = {"post": post} if post is not None else {}
    if request_budget is not None:
        extra["request_budget"] = request_budget
    old = R.set_overrides(conn=conn, sync=True, **extra)
    try:
        pick = dict(case.get("pick") or {})
        first = P.propose(
            root, project=PROJECT, folder=folder, hint=case.get("hint"), render="lazy", answers=pick
        )
        und = first.get("understanding") or {}
        answers = und.get("answers") or {} if und.get("state") == "ready" else {}
        header_rows = und.get("header_rows") or {} if und.get("state") == "ready" else {}
        if answers or header_rows:
            resp = P.propose(
                root,
                project=PROJECT,
                folder=folder,
                hint=case.get("hint"),
                render="lazy",
                answers={**pick, **answers},
                header_rows=dict(header_rows),
                understand=False,
            )
        else:
            resp = first
    finally:
        R.restore_overrides(old)
    items = resp.get("items") or []
    top = next((it for it in items if it.get("recommended")), items[0] if items else None)
    drawn = (top or {}).get("values") or {}
    return {
        "kind": resp.get("kind"),
        "top": RC.method_of(top) if top else None,
        "x": drawn.get("x"),
        "y": list(drawn.get("y") or []),
        "replicates": bool(drawn.get("replicates")),
        "group": drawn.get("group"),
        "stack": list(drawn.get("stack") or []),
        "err": RC.error_columns_of(top) if top else None,
        "reasons": resp.get("reasons"),
        "understanding": und.get("state") or "off",
        "wide": answers.get("wide"),
        "header_rows": header_rows,
        "session": resp.get("session"),
        "top_id": (top or {}).get("id"),
    }


def judge_model(case: dict, got: dict) -> dict:
    """模型臂的判定：先判「不许」（任何用例都判）；再按期望判对错——按裁决要用户点选的用例，期望取点选后的那一份（自动套用就是替用户点了）；
    确认类（配对等）没有点选后的期望，只判不许。"""
    if got["kind"] != "candidates":
        return {
            "verdict": "asks" if got["kind"] == "ask" else "unreadable",
            "misses": [str(got["kind"])],
        }
    harm = _misses(case.get("expect") or {}, got, harm_only=True)
    if harm:
        return {"verdict": "wrong", "misses": harm}
    needs = case.get("needs")
    if needs:
        after = needs.get("after")
        if not after:
            return {"verdict": "needs", "misses": []}
        misses = _misses({"acceptable_top": after["acceptable_top"]}, got)
    else:
        misses = _misses(case.get("expect") or {}, got)
    return {"verdict": "wrong" if misses else "ok", "misses": misses}
