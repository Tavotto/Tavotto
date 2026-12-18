"""公开数据考卷：论文附带的原始数据（CC0 / CC BY），量**真实形态的表**上数据页给的第一张图（规则臂不调模型、不联网；模型臂见 bench）。

用例在 `tests/fixtures/data_figure_cases/public_cases.json`，原始文件原样放在同目录 `public/`，出处与许可逐条记在 `public/SOURCES.md`。
维护者 2026-12-17 在 Desk 上批的方案：只收 CC0 / CC BY；**答案先写定再跑**（作者原图的画法默认算对，违反 firm 级准则的除外）；
一半开发集（`split = dev`，可以据它改规则）、一半留出集（`holdout`，只量不调）。与另两套的分工：`recommend_cases` 是自建的整洁表、带标准角色；
`layout_cases` 是评审合成的版式；这里是**真实文件**——多级表头、标题行、空列分隔、一个 sheet 里几块、多 sheet……

**用例字段**：`id`（`PX-`）/ `title` / `source`（`{doi, article, figure, file_url, license}`）/ `file`（`public/` 下的文件名）/
`pick`（可选：用户点了哪张表，`{"table": 文件名, "sheet": 表名}`——真实文件常有多张表，点表是用户自己会做的一步）/ `hint`（可选，用户的那句话）/
`discipline` / `lang` / `split` / `shape`（表的形态标签，`SHAPES`）/ `author_chart`（作者在论文里画成了什么）/ `task`（`data_figure_recommend.TASKS`）/
`expect`（同 `data_figure_layout`：`acceptable_top` / `forbidden` / `x` / `y` / `replicates`）/ `status`（上次量出的判定）/ `cause`（上次的失败归因）。

**三层**：读表（`kind == "candidates"`）→ 推荐（第一张合 `expect`）→ 出图（第一张真画出来、数据指纹对得上）。
**失败归因** `cause`：`unreadable`（读不成 / 没有备选）、`asks`（先问问题）、`wrong_layout`（横轴 / 纵轴 / 合并不对）、`wrong_method`（画法不在可接受之列）、
`no_method`（可接受的画法全是现在画不了的，`METHODS` 状态不是 `coded`——覆盖缺口）、`render_failed`（推荐对了但画不出来）；全对 = `None`。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import data_figure_layout as LAY
import data_figure_recommend as RC

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_FILE = ROOT / "tests" / "fixtures" / "data_figure_cases" / "public_cases.json"
SPLITS = ("dev", "holdout")
LICENSES = ("CC-BY-4.0", "CC0-1.0")
SHAPES = frozenset(
    {
        "title_row",
        "title_rows",
        "two_row_header",
        "three_row_header",
        "replicate_columns",
        "replicates_in_columns",
        "groups_in_rows",
        "sparse_header",
        "many_groups",
        "values_split_by_category",
        "long_table",
        "names_in_first_column",
        "blank_separator_columns",
        "mean_sd_pairs",
        "units_in_header",
        "multi_sheet",
        "unequal_n",
        "ordered_categories",
        "summary_table",
        "leading_blank_column",
        "side_note_block",
        "stats_columns",
        "multi_block_side_by_side",
        "ragged_columns",
    }
)
CAUSES = ("unreadable", "asks", "wrong_layout", "wrong_method", "no_method", "render_failed")
CASE_KEYS = frozenset(
    {
        "id",
        "title",
        "source",
        "file",
        "pick",
        "hint",
        "discipline",
        "lang",
        "split",
        "shape",
        "author_chart",
        "task",
        "expect",
        "status",
        "cause",
    }
)


def load_public_cases(path: Path = PUBLIC_FILE) -> list[dict]:
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    return cases


def _cause(case: dict, got: dict, misses: list[str]) -> str | None:
    if got["kind"] != "candidates":
        return "asks" if got["kind"] == "ask" else "unreadable"
    expect = case.get("expect") or {}
    ok = expect.get("acceptable_top") or []
    if (
        got["top"] not in ok
        and ok
        and all(RC.METHODS.get(m, ("missing",))[0] != "coded" for m in ok)
    ):
        return "no_method"
    if any(m.startswith("top=") for m in misses):
        return "wrong_method"
    return "wrong_layout" if misses else None


def render_top(got: dict, project: str = LAY.PROJECT) -> str | None:
    """第一张真画一次（懒模式的唯一画图入口 `ensure_thumbnail`：真渲染 + 数据指纹对拍）→ 画不出的原因码，画出来 = `None`。"""
    if not got.get("session") or not got.get("top_id"):
        return "no_candidate"
    try:
        P.ensure_thumbnail(project, got["session"], got["top_id"])
    except P.ProposeError as exc:
        return (getattr(exc, "params", None) or {}).get("reason") or exc.code
    return None


def judge(case: dict, root: Path, *, render: bool = True) -> dict:
    """一条用例 → `{verdict, cause, misses, got, rendered}`。`verdict`：`ok` / `wrong` / `unreadable` / `asks`。"""
    try:
        got = LAY.run(case, root)
    except (P.ProposeError, adf.DataSourceError) as exc:  # 应用里这是一条报错：读不成
        code = getattr(exc, "code", None) or type(exc).__name__
        got = {"kind": f"error:{code}", "top": None, "x": None, "y": [], "replicates": False}
    if got["kind"] != "candidates":
        cause = _cause(case, got, [])
        return {
            "verdict": cause,
            "cause": cause,
            "misses": [str(got["kind"])],
            "got": got,
            "rendered": None,
        }
    misses = LAY._misses(case.get("expect") or {}, got)
    cause = _cause(case, got, misses)
    rendered = render_top(got) if render else None
    if cause is None and rendered is not None:
        cause = "render_failed"
    return {
        "verdict": "ok" if cause is None else "wrong",
        "cause": cause,
        "misses": misses + ([f"画不出：{rendered}"] if rendered else []),
        "got": got,
        "rendered": rendered,
    }


def judge_model(
    case: dict, root: Path, *, conn: dict, request_budget=None, render: bool = True
) -> dict:
    """模型臂：连了 AI 时用户最终看到的第一张图（「读懂数据」的建议——含表头行——被自动套用之后，`data_figure_layout.run_model`），判法同 `judge`。"""
    try:
        got = LAY.run_model(case, root, conn=conn, request_budget=request_budget)
    except (P.ProposeError, adf.DataSourceError) as exc:
        code = getattr(exc, "code", None) or type(exc).__name__
        got = {
            "kind": f"error:{code}",
            "top": None,
            "x": None,
            "y": [],
            "replicates": False,
            "understanding": "-",
        }
    if got["kind"] != "candidates":
        cause = _cause(case, got, [])
        return {
            "verdict": cause,
            "cause": cause,
            "misses": [str(got["kind"])],
            "got": got,
            "rendered": None,
        }
    misses = LAY._misses(case.get("expect") or {}, got)
    cause = _cause(case, got, misses)
    rendered = render_top(got) if render else None
    if cause is None and rendered is not None:
        cause = "render_failed"
    return {
        "verdict": "ok" if cause is None else "wrong",
        "cause": cause,
        "misses": misses + ([f"画不出：{rendered}"] if rendered else []),
        "got": got,
        "rendered": rendered,
    }


def run_all(cases: Sequence[dict], root: Path, *, render: bool = True) -> list[tuple[dict, dict]]:
    return [(c, judge(c, root / c["id"], render=render)) for c in cases]


def tally(rows: Sequence[tuple[dict, dict]]) -> dict:
    """三层成功率与失败归因；另按 `split` 各算一份（留出集只量不调）。"""

    def one(rs):
        n = len(rs)
        read = sum(m["got"]["kind"] == "candidates" for _c, m in rs)
        rec = sum(
            m["got"]["kind"] == "candidates" and m["cause"] in (None, "render_failed")
            for _c, m in rs
        )
        return {
            "cases": n,
            "read": read,
            "recommend": rec,
            "render": sum(m["cause"] is None for _c, m in rs),
            "causes": dict(Counter(m["cause"] for _c, m in rs if m["cause"])),
        }

    out = one(rows)
    for split in SPLITS:
        out[split] = one([(c, m) for c, m in rows if c.get("split") == split])
    return out


def format_report(rows: Sequence[tuple[dict, dict]]) -> str:
    lines = [f"{'用例':7s}{'集':8s}{'判定':11s}{'归因':14s}{'第一张':18s}说明"]
    for c, m in rows:
        lines.append(
            f"{c['id']:7s}{c.get('split', '-'):8s}{m['verdict']:11s}{m['cause'] or '-':14s}"
            f"{m['got']['top']!s:18s}{'；'.join(m['misses']) or c['title']}"
        )
    t = tally(rows)
    lines.append(
        f"\n合计 {t['cases']} 条：读得成 {t['read']}、推荐对 {t['recommend']}、画出来 {t['render']}；"
        f"失败归因 {json.dumps(t['causes'], ensure_ascii=False)}"
    )
    for split in SPLITS:
        s = t[split]
        if s["cases"]:
            lines.append(
                f"  {split}：{s['cases']} 条，读 {s['read']} / 推荐 {s['recommend']} / 画出 {s['render']}"
            )
    return "\n".join(lines)


def check_case_shape(case: dict) -> None:
    """用例自身的形状（不跑规则）。"""
    cid = case["id"]
    assert set(case) <= CASE_KEYS, cid
    assert cid.startswith("PX-") and case["title"] and case["author_chart"], cid
    assert (LAY.PUBLIC_DIR / case["file"]).is_file(), cid
    src = case["source"]
    assert src["license"] in LICENSES and src["doi"] and src["file_url"], cid
    assert case["split"] in SPLITS and case["lang"] in ("en", "zh"), cid
    assert set(case["shape"]) <= SHAPES, cid
    assert case["task"] in RC.TASKS, cid
    expect = case["expect"]
    assert set(expect) <= LAY.EXPECT_KEYS and expect.get("acceptable_top"), cid
    for key in ("acceptable_top", "forbidden"):
        assert set(expect.get(key, ())) <= set(RC.METHODS), (cid, key)
    if case.get("pick"):
        assert set(case["pick"]) <= {"table", "sheet"}, cid
    assert case.get("status") in (None, "ok", "wrong", "unreadable", "asks"), cid
    assert case.get("cause") in (None, *CAUSES), cid


def write_back(path: Path = PUBLIC_FILE) -> list[tuple[dict, dict]]:
    """量一遍，把每条的判定与归因写回 `status` / `cause`（其余字段原样）。"""
    import tempfile  # noqa: PLC0415

    data = json.loads(path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="data-figure-public-") as work:
        rows = run_all(data["cases"], Path(work))
    for c, m in rows:
        c["status"] = m["verdict"]
        c["cause"] = m["cause"]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return rows


# --------------------------------------------------------------------------- 「让 AI 整理数据」那一路（读不成时应用给的出路，ADR 0215）
def prepare_instruction(case: dict) -> str | None:
    """用户在「由 AI 整理该文件」旁边会打的那句话：多张表的文件说明是哪一张，否则不打（用默认那句）。"""
    from tavotto.engine import xlsxread  # noqa: PLC0415

    sheet = (case.get("pick") or {}).get("sheet")
    src = LAY.PUBLIC_DIR / case["file"]
    if not sheet or src.suffix.lower() != ".xlsx":
        return None
    with xlsxread.XlsxBook(src) as book:
        many = len(book.sheets) > 1
    return f'Use the sheet named "{sheet}".' if many else None


def judge_prepare(case: dict, root: Path, *, scope: str = "public-exam") -> dict:
    """整理 → 在整理好的表上出备选 → 第一张真画一次，与应用同一条路（`SESSIONS.start` = `POST /api/ai/data-prepare/start`，
    `ai_data_prepare_figure.resolve` + `propose(prepared=…)` = 选整理好的表出图）。调用方负责连接（`resolve_connection`）与订阅 CLI 的回调端口。
    整理会改列名，所以只按画法判（`acceptable_top` / `forbidden`），不判横轴 / 纵轴的列名与合并。
    → `{verdict: ok | wrong | asks | failed | error, cause, state, misses, got, seconds}`。"""
    import shutil  # noqa: PLC0415
    import time  # noqa: PLC0415

    from tavotto.engine import (  # noqa: PLC0415
        ai_data_prepare_figure as PF,
        ai_data_prepare_session as S,
    )

    root.mkdir(parents=True, exist_ok=True)
    src = LAY.PUBLIC_DIR / case["file"]
    shutil.copyfile(src, root / src.name)
    t0 = time.monotonic()
    job = None
    out: dict = {"got": None, "misses": [], "state": None}
    try:
        job = S.SESSIONS.start(
            scope=scope,
            project_root=root,
            data_rel=src.name,
            instruction=prepare_instruction(case),
            background=False,
            locale=case.get("lang", "en"),
        )
        state = S.SESSIONS.public(job)
        out["state"] = state["state"]
        if state["state"] == S.STATE_ASKING:
            out.update(verdict="asks", cause="asks")
        elif state["state"] != S.STATE_READY:
            out.update(verdict="failed", cause="unreadable", misses=[str(state.get("reason"))])
        else:
            project = str(root.resolve())
            resp = P.propose(
                root,
                project=project,
                folder=None,
                render="lazy",
                prepared=PF.resolve(job.sid, scope, root),
                understand=False,
            )
            items = resp.get("items") or []
            top = next((it for it in items if it.get("recommended")), items[0] if items else None)
            drawn = (top or {}).get("values") or {}
            got = {
                "kind": resp.get("kind"),
                "top": RC.method_of(top) if top else None,
                "x": drawn.get("x"),
                "y": list(drawn.get("y") or []),
                "session": resp.get("session"),
                "top_id": (top or {}).get("id"),
            }
            out["got"] = {k: v for k, v in got.items() if k not in ("session", "top_id")}
            expect = {
                k: v
                for k, v in (case.get("expect") or {}).items()
                if k in ("acceptable_top", "forbidden")
            }
            if got["kind"] != "candidates":
                out.update(verdict="wrong", cause="unreadable", misses=[str(got["kind"])])
            else:
                misses = LAY._misses(expect, got)
                cause = _cause({**case, "expect": expect}, got, misses)
                rendered = render_top(got, project)
                if cause is None and rendered is not None:
                    cause = "render_failed"
                out.update(
                    verdict="ok" if cause is None else "wrong",
                    cause=cause,
                    misses=misses + ([f"画不出：{rendered}"] if rendered else []),
                )
    except (S.SessionError, P.ProposeError, adf.DataSourceError) as exc:
        out.update(verdict="error", cause="unreadable", misses=[str(getattr(exc, "code", exc))])
    finally:
        if job is not None:
            S.SESSIONS.discard(job.sid, scope)  # 同时在跑 / 待用的会话有上限（`prepare_busy`）
    out["seconds"] = round(time.monotonic() - t0)
    return out
