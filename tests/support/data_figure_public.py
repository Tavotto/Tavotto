"""公开数据考卷：论文附带的原始数据（CC0 / CC BY），量**真实形态的表**上数据页给的第一张图（规则臂不调模型、不联网；模型臂见 bench）。

用例在 `tests/fixtures/data_figure_cases/public_cases.json`，原始文件原样放在同目录 `public/`，出处与许可逐条记在 `public/SOURCES.md`。
维护者 2026-12-17 在 Desk 上批的方案：只收 CC0 / CC BY；**答案先写定再跑**（作者原图的画法默认算对，违反 firm 级准则的除外）；
现在全部是开发题（`split = dev`，可以据它改规则）。PX-16～PX-60 与 PX-86～PX-114 原是留出题，分别于 2026-12-24、2026-12-26 经维护者批准打开：此后它们的分数不再代表没见过的表。
再收留出题（`holdout`，只量不调）时，查看其内容——表、答案、判卷明细——要维护者批准。与另两套的分工：`recommend_cases` 是自建的整洁表、带标准角色；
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
        "structure",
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


#: 没真画（`render=False`）：「画得出」这一层不计，不能把「有备选」当成画出来了
NOT_RENDERED = "not_rendered"


STRUCTURE_KEYS = frozenset(
    {
        "region",
        "header_rows",
        "interpretation",
        "x",
        "groups",
        "subgroups",
        "row_groups",
        "replicates_per_group",
        "replicate_index",
        "row_label",
        "label",
        "value",
        "count",
        "err",
        "not_y",
        "blocks",
        "separators",
        "empty_cols",
        "ragged",
    }
)
INTERPRETATIONS = ("plain", "matrix", "row_groups")


def _norm(name: object) -> str:
    return " ".join(str(name or "").split()).casefold()


def _col_name(ref: str) -> str:
    """答案里「列号:表头」→ 表头文字；没写列号就是表头文字本身。"""
    head, sep, rest = ref.partition(":")
    return rest if sep and head.isalpha() and head.isupper() else ref


def _bare(name: str) -> str:
    """去掉列名开头的「#」（注释式表头，读表时本来就会去掉）；整名只有「#」的照旧。"""
    return name.lstrip("#").strip() or name


def _col_number(letters: str) -> int:
    """表格列号 → 从 1 数的位置：A → 1，AB → 28。"""
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - ord("A") + 1
    return n


def _same(drawn: object, answer: str) -> bool:
    """画出来的列名对得上答案里的表头：整名相同，或多层表头拼成的名字（ADR 0246「组 · 子列」）最后一层相同，
    或重名列按原表列号另起的名字（ADR 0247 P1「Value (C)」）——答案写了列号时，只认同一列。
    只差开头「#」的算同名；答案里没有名字的列（「A:」）按位置对应显示名「col1」（ADR 0247 修订 2026-12-26，维护者批准）。"""
    d, a = _bare(_norm(drawn)), _bare(_norm(_col_name(answer)))
    head, sep, _ = answer.partition(":")
    lettered = bool(sep) and head.isascii() and head.isalpha() and head.isupper()
    if lettered and not a:
        return d == f"col{_col_number(head)}"
    if d == a or d.rsplit(" · ", 1)[-1] == a:
        return True
    return lettered and d == f"{a} ({head.casefold()})"


def structure_misses(case: dict, got: dict) -> list[str]:
    """第一张图的配方对不对得上用例的结构答案（ADR 0247 P1 前写定）：横轴、不许当纵轴的列、误差列绑没绑对。
    区域 / 表头行 / 矩阵或行分组这些答案要等 `table_layout`（P1）出来才能直接比，这里只比配方看得见的部分。"""
    st = case.get("structure") or {}
    out = []
    if st.get("x") and got.get("x") is not None and not _same(got["x"], st["x"]):
        out.append(f"结构：横轴 {got['x']!r}，应为 {st['x']!r}")
    if (
        st.get("replicate_index")
        and got.get("x") is not None
        and _same(got["x"], st["replicate_index"])
    ):
        out.append(f"结构：重复编号 {got['x']!r} 当了横轴")
    bad = [y for y in got.get("y") or [] if any(_same(y, n) for n in st.get("not_y", ()))]
    if bad:
        out.append(f"结构：{bad} 不该当纵轴")
    err = got.get("err")
    errs = [err] if isinstance(err, str) else list(err or [])
    for value, error in (st.get("err") or {}).items():
        drawn = [y for y in got.get("y") or [] if _same(y, value)]
        if drawn and not any(_same(e, error) for e in errs):
            out.append(f"结构：{drawn} 没用 {_col_name(error)!r} 当误差")
    return out


#: 按组画出每个重复样本、或画出它们的误差的画法
SHOWS_REPEATS = frozenset(
    {
        "points_mean",
        "box_points",
        "bar_points",
        "violin_points",
        "points_err",
        "line_err",
        "line_band",
    }
)


def shows_repeats(case: dict, got: dict) -> bool:
    """第一张图按**答案里的分组**画出了每个重复样本或误差：每行一个样本的长表、每列一组的宽表不走「重复列」那条配方（`replicates`），
    这样画同样是「按重复测量处理」（维护者 2026-12-25 批准，Desk c-ad32adf9f9）。分组画错了、或答案没写分组 = 不算。"""
    groups = (case.get("structure") or {}).get("groups")
    if got.get("top") not in SHOWS_REPEATS or not groups:
        return False
    if isinstance(groups, str):
        return any(got.get(k) and _same(got[k], groups) for k in ("x", "group"))
    stack = got.get("stack") or []
    return len(stack) == len(groups) and all(any(_same(d, g) for d in stack) for g in groups)


def all_misses(case: dict, got: dict) -> list[str]:
    """第一张图不合答案的全部几处（期望 + 结构）。"""
    misses = LAY._misses(case.get("expect") or {}, got) + structure_misses(case, got)
    if shows_repeats(case, got):
        misses = [m for m in misses if m != LAY.NOT_MERGED]
    return misses


def layout_misses(misses) -> list[str]:
    """读表 / 列角色这一层的错（横轴、纵轴、合并重复……）：判据里不是画法（`top=`）、也不是画不出的那些。"""
    return [m for m in misses if not m.startswith("top=") and not m.startswith("画不出")]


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
    misses = all_misses(case, got)
    cause = _cause(case, got, misses)
    rendered = render_top(got) if render else NOT_RENDERED
    if cause is None and rendered not in (None, NOT_RENDERED):
        cause = "render_failed"
    return {
        "verdict": "ok" if cause is None else "wrong",
        "cause": cause,
        "misses": misses
        + ([f"画不出：{rendered}"] if rendered not in (None, NOT_RENDERED) else []),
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
    misses = all_misses(case, got)
    cause = _cause(case, got, misses)
    rendered = render_top(got) if render else NOT_RENDERED
    if cause is None and rendered not in (None, NOT_RENDERED):
        cause = "render_failed"
    return {
        "verdict": "ok" if cause is None else "wrong",
        "cause": cause,
        "misses": misses
        + ([f"画不出：{rendered}"] if rendered not in (None, NOT_RENDERED) else []),
        "got": got,
        "rendered": rendered,
    }


def run_all(cases: Sequence[dict], root: Path, *, render: bool = True) -> list[tuple[dict, dict]]:
    return [(c, judge(c, root / c["id"], render=render)) for c in cases]


def tally(rows: Sequence[tuple[dict, dict]]) -> dict:
    """三层成功率与失败归因；另按 `split` 各算一份（留出集只量不调）。"""

    def one(rs):
        n = len(rs)
        read = [(c, m) for c, m in rs if m["got"]["kind"] == "candidates"]
        # 三层拆硬（ADR 0247 P0）：读得成 = 出了备选；结构对 = 读得成且列角色没错；推荐对 = 结构对且画法对；画得出 = 推荐对且真画过、画出来了
        structure = [(c, m) for c, m in read if not layout_misses(m["misses"])]
        rec = [(c, m) for c, m in structure if m["cause"] in (None, "render_failed")]
        return {
            "cases": n,
            "read": len(read),
            "structure": len(structure),
            "recommend": len(rec),
            "render": sum(m["cause"] is None and m.get("rendered") is None for _c, m in rec),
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
        f"\n合计 {t['cases']} 条：读得成 {t['read']}、结构对 {t['structure']}、推荐对 {t['recommend']}、画出来 {t['render']}；"
        f"失败归因 {json.dumps(t['causes'], ensure_ascii=False)}"
    )
    for split in SPLITS:
        s = t[split]
        if s["cases"]:
            lines.append(
                f"  {split}：{s['cases']} 条，读 {s['read']} / 结构 {s['structure']} / 推荐 {s['recommend']} / 画出 {s['render']}"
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
    st = case["structure"]
    assert set(st) <= STRUCTURE_KEYS and st["interpretation"] in INTERPRETATIONS, cid
    assert st["region"] and st["header_rows"] and "x" in st, cid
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
