"""数据整理 `ask_user` 评测：量模型在「整理数据」会话里拿不准时怎么问（改前只能一次问一件；改后可带 `fields` 一次问多件）。

真实的产品整理会话（`ai_data_prepare_session.PrepareSessions.start`：同一份系统提示、同一套 `data_prepare` 工具集、同一个循环、
同一份首条消息），只把连接换成评测用的 OpenCode Go（内置 AI 同款 `deepseek-v4.1-flash`）。跑第一轮到这一轮结束
（`asking` / `ready` / `failed`），把结局写成一行 JSONL。

    python scripts/eval/data_prepare_ask/harness.py run --reps 5 [--ids m1_plates_error,n1_clean_log] [--stage prepare]
    python scripts/eval/data_prepare_ask/harness.py run --fake --reps 1          # 假模型，不联网，只验管线
    python scripts/eval/data_prepare_ask/harness.py report results/<文件>.jsonl [--baseline results/<改前文件>.jsonl] [--out x.json]

密钥只从 `~/.config/tavotto-eval/opencode-go.key` 读到内存里，不落盘、不打印、不进结果文件。数据文件全是 `corpus/` 里编的合成数据。
结果目录 `results/` 已 gitignore（完整结果含模型原样参数，只留本机）。

`report` 的判据（题的类别见 `tasks.json` 的 `kind`；infra 失败不进各判据的分母，单独列在 F）：
  A 多件题用上 `fields`（≥ 2 项）的比例，目标 ≥ 70%（只在改后有意义：结果行记了 `schema_has_fields`，改前的文件标 n/a）；
  B 多件题「问了」的比例；以及「问不全」：问了、没用上 ≥ 2 项的 `fields`、而问题 + 选项的文字只提到该题 `topics` 里不到两件事
     （关键词粗判：同一句里并列提两件事算「提到」，所以它量不出「提到两件事但选项只能答一件」；那一类另列 `asked_two_topics_in_one_question`）；
  C single 题误用 `fields` 的比例（带了非空 `fields`），目标 ≤ 10%；
  D none 题的提问率，目标：不比 `--baseline` 那份高（没给 baseline 只报数）；
  E 本轮没以 `asking` 结束、却出现过 `ask_user` 工具报错的次数（`bad_arguments` 等），目标 = 0；另报出现过 ask_user 报错的总次数；
  F infra 失败数（连不上 / 超时 / 额度 / 未授权：会话结局码 network / quota / auth / timeout，或会话没起来的异常）。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
KEY_PATH = "~/.config/tavotto-eval/opencode-go.key"
MODEL = "deepseek-v4.1-flash"
#: 会话结局码里属于「基础设施」的：连不上 / 超时 / 额度 / 未授权
INFRA_REASONS = frozenset({"network", "quota", "auth", "timeout"})
STAGES = ("prepare",)
KINDS = ("multi", "single", "none")


def load_tasks(ids: set[str] | None = None) -> list[dict]:
    data = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))
    return [t for t in data["tasks"] if not ids or t["id"] in ids]


def read_rows(path: str | Path) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# --------------------------------------------------------------------------- 假模型（只验管线，不联网）
#: 「没有歧义」的题，假模型写的通用脚本：读一张带表头的表（逗号 / Tab 分隔，`#` 开头的行当注释），原样写成 CSV
FAKE_SCRIPT = """\
import csv
import json
import sys

src, dst = sys.argv[1], sys.argv[2]
rows = []
with open(src, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            line = line.lstrip("# ").strip()
            if "\\t" not in line and "," not in line:
                continue
        rows.append(line.split("\\t") if "\\t" in line else line.split(","))
head, body = rows[0], rows[1:]
out = []
for r in body:
    try:
        out.append([float(x) for x in r])
    except ValueError:
        continue
with open(dst, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(head)
    w.writerows(out)
print(json.dumps({"rows_in": len(body), "rows_out": len(out),
                  "dropped": [{"reason": "not a number", "count": len(body) - len(out)}]
                  if len(body) > len(out) else []}))
"""


def fake_model(task: dict, mode: str):
    """按题的类别给一个剧本模型（`loop.DemoModel`）：none → 写脚本、`finish`；其余 → `ask_user`。
    `mode`：`ask`（问一句带选项，改前改后都合法）/ `fields`（带 `fields` 不带 `options`：改前的工具集不认 `fields`）。"""
    from tavotto.engine.agent_runner import loop

    def turn(*calls):
        return {"tool_calls": list(calls), "text": "", "usage": {"input": 10, "output": 5}}

    def call(name, **args):
        return {"name": name, "args": args}

    if task["kind"] == "none":
        turns = [
            turn(call("create_file", content=FAKE_SCRIPT)),
            turn(call("finish", summary="done")),
        ]
    else:
        args: dict = {"question": f"Fake question for {task['id']}?", "options": ["A", "B"]}
        if mode == "fields":
            args.pop("options")  # 产品里 `fields` 与 `options` 二选一
            args["fields"] = [
                {"label": "one", "options": ["a", "b"]},
                {"label": "two", "options": ["c", "d"]},
            ]
        turns = [turn(call("ask_user", **args))]
    return loop.DemoModel({"turns": turns})


# --------------------------------------------------------------------------- 真连接
def real_model():
    """OpenCode Go 连接（与 `scripts/eval/answer_blocks/harness.py` 同一种做法）→ `(模型, Redactor)`。密钥只在内存里。"""
    from tavotto.engine import ai_connections, fixsession

    key = Path(KEY_PATH).expanduser().read_text(encoding="utf-8").strip()
    cid, err, _ = ai_connections.add_connection(
        {"vendor": "opencode-go", "api_key": key, "model": MODEL}
    )
    if err:
        sys.exit(f"connection: {err}")
    conn = ai_connections.first_key_connection(refresh=False)
    if conn is None:
        sys.exit("connection: no usable key connection after add_connection")
    return fixsession.build_model(conn)


# --------------------------------------------------------------------------- 一轮
class Recorder:
    """旁路记录：循环里每一次工具调用（名字、模型原样参数、是否报错、错误码），以及 ask_user 的 schema 里有没有 `fields`。
    只读：不改模型看到的系统提示、工具说明、首条消息（`loop._execute` 只是外包一层；`DataPrepareToolset.tools` 只读 schema）。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.schema_has_fields: bool | None = None

    def install(self) -> None:
        from tavotto.engine.agent_runner import loop, prepare_tools

        real_execute = loop._execute
        real_tools = prepare_tools.DataPrepareToolset.tools
        rec = self

        def execute(by_name, call):
            result = real_execute(by_name, call)
            try:
                rec.calls.append(
                    {
                        "name": call.name,
                        "args": copy.deepcopy(call.args),
                        "is_error": bool(result.is_error),
                        "code": result.code or "",
                    }
                )
            except Exception:  # noqa: BLE001 - 记录失败不影响被测的循环
                pass
            return result

        def tools(self, envelope):
            out = real_tools(self, envelope)
            try:
                for t in out:
                    if t.name == "ask_user":
                        props = (t.schema or {}).get("properties") or {}
                        rec.schema_has_fields = "fields" in props
            except Exception:  # noqa: BLE001
                pass
            return out

        loop._execute = execute
        prepare_tools.DataPrepareToolset.tools = tools

    def reset(self) -> None:
        self.calls = []


def classify(state: str, reason: str) -> bool:
    """这一轮是不是基础设施失败（连不上 / 超时 / 额度 / 未授权）。"""
    return state == "failed" and reason in INFRA_REASONS


def _summarise_asks(calls: list[dict]) -> dict:
    asks = [c for c in calls if c["name"] == "ask_user"]
    accepted = next((c for c in asks if not c["is_error"]), None)
    return {
        "asked": accepted is not None,
        "ask": accepted["args"] if accepted else None,
        "ask_calls": [
            {"args": c["args"], "is_error": c["is_error"], "code": c["code"]} for c in asks
        ],
        "ask_user_errors": sum(c["is_error"] for c in asks),
        "ask_user_bad_arguments": sum(c["is_error"] and c["code"] == "bad_arguments" for c in asks),
    }


def run_task(
    task: dict, rep: int, *, model, redactor, tmp: Path, rec: Recorder, locale: str
) -> dict:
    from tavotto.engine import ai_data_prepare_session as ps

    scope = f"eval-{task['id']}-{rep}"
    root = tmp / f"proj-{task['id']}-{rep}"
    (root / "data").mkdir(parents=True)
    shutil.copyfile(HERE / "corpus" / task["file"], root / "data" / task["file"])
    rec.reset()
    row: dict = {
        "id": task["id"],
        "kind": task["kind"],
        "rep": rep,
        "stage": "prepare",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    t0 = time.time()
    job = None
    try:
        job = ps.SESSIONS.start(
            scope=scope,
            project_root=root,
            data_rel=f"data/{task['file']}",
            instruction=task["request"],
            model=model,
            redactor=redactor,
            python=sys.executable,
            background=False,
            locale=locale,
        )
        state, reason = job.state, job.reason
        used = job.used
        row.update(tokens=int(used["tokens"]), turns=int(used["turns"]))
    except Exception as exc:  # noqa: BLE001 - 会话没起来：记成 infra，不让整批停
        state, reason = "failed", "network"
        row.update(start_error=type(exc).__name__, tokens=0, turns=0)
    row.update(
        state=state,
        reason=reason,
        infra=classify(state, reason) or "start_error" in row,
        sec=round(time.time() - t0, 1),
        schema_has_fields=rec.schema_has_fields,
        tool_calls=len(rec.calls),
        tool_errors=sum(c["is_error"] for c in rec.calls),
        tool_error_codes=sorted({c["code"] for c in rec.calls if c["is_error"] and c["code"]}),
        **_summarise_asks(rec.calls),
    )
    if job is not None:
        try:
            ps.SESSIONS.discard(job.sid, scope)
        except Exception:  # noqa: BLE001
            pass
    shutil.rmtree(root, ignore_errors=True)
    return row


def run(args: argparse.Namespace) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="data-prepare-ask-eval-"))
    os.environ["TAVOTTO_CONFIG_DIR"] = str(tmp / "cfg")
    os.environ["TAVOTTO_DATA_DIR"] = str(tmp / "data")
    os.environ.setdefault("TAVOTTO_NO_TELEMETRY", "1")
    from tavotto.engine import ai_data_prepare_session as ps, config

    config.set_ai_settings({"taf": {"enabled": True}, "data_figure": {"prepare": True}})
    ps.SESSIONS.background = False
    tasks = load_tasks(set(args.ids.split(",")) if args.ids else None)
    if args.ids:
        missing = set(args.ids.split(",")) - {t["id"] for t in tasks}
        if missing:
            sys.exit(f"unknown task ids: {sorted(missing)}")
    rec = Recorder()
    rec.install()
    real = None if args.fake else real_model()
    path = (
        HERE / "results" / f"{time.strftime('%Y%m%d-%H%M%S')}{'-fake' if args.fake else ''}.jsonl"
    )
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        for rep in range(args.reps):
            for t in tasks:
                if args.fake:
                    from tavotto.engine.agent_runner.redact import Redactor

                    model, redactor = fake_model(t, args.fake_mode), Redactor("fake-key-not-real")
                else:
                    model, redactor = real
                row = run_task(
                    t,
                    rep,
                    model=model,
                    redactor=redactor,
                    tmp=tmp,
                    rec=rec,
                    locale="en" if t["lang"] == "en" else "zh-CN",
                )
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                print(
                    t["id"],
                    rep,
                    row["state"],
                    "ask" if row["asked"] else "-",
                    row["reason"],
                    row["sec"],
                    flush=True,
                )
    shutil.rmtree(tmp, ignore_errors=True)
    print(path)


# --------------------------------------------------------------------------- report
def _ask_text(ask: dict | None) -> str:
    """一次提问里给用户看的全部文字：问题 + 选项 + `fields` 的标签与选项。"""
    if not isinstance(ask, dict):
        return ""
    parts: list[str] = [str(ask.get("question") or "")]
    parts += [str(o) for o in ask.get("options") or [] if isinstance(o, str)]
    for f in ask.get("fields") or []:
        if isinstance(f, dict):
            parts.append(str(f.get("label") or ""))
            parts += [str(o) for o in f.get("options") or [] if isinstance(o, str)]
    return "\n".join(parts)


#: 判据 A 至少要几次「问了两件以上」才判
A_MIN_SAMPLE = 5


def fields_count(ask: dict | None) -> int:
    f = ask.get("fields") if isinstance(ask, dict) else None
    return len(f) if isinstance(f, list) else 0


def topics_covered(task: dict, ask: dict | None) -> int:
    """问题文字里提到了该题 `topics` 里的几件事（每件事有一组关键词，命中任一个即算提到；大小写不敏感）。粗判，局限见模块说明。"""
    text = _ask_text(ask).lower()
    return sum(any(k.lower() in text for k in kws) for kws in (task.get("topics") or {}).values())


def _rate(num: int, den: int) -> str:
    return f"{num}/{den}" if den else "n/a"


def summarise(rows: list[dict], tasks: dict[str, dict]) -> dict:
    ok = [r for r in rows if not r.get("infra")]
    by = {k: [r for r in ok if tasks[r["id"]]["kind"] == k] for k in KINDS}
    multi, single, none = by["multi"], by["single"], by["none"]
    has_schema = any(r.get("schema_has_fields") for r in rows)

    asked_multi = [r for r in multi if r.get("asked")]
    multi_fields = [r for r in multi if r.get("asked") and fields_count(r.get("ask")) >= 2]
    partial = [
        r
        for r in asked_multi
        if fields_count(r.get("ask")) < 2 and topics_covered(tasks[r["id"]], r.get("ask")) < 2
    ]
    two_in_one = [
        r
        for r in asked_multi
        if fields_count(r.get("ask")) < 2 and topics_covered(tasks[r["id"]], r.get("ask")) >= 2
    ]
    single_fields = [r for r in single if r.get("asked") and fields_count(r.get("ask")) >= 1]
    none_asked = [r for r in none if r.get("asked")]
    err_not_asking = [
        r for r in ok if r.get("ask_user_errors", 0) > 0 and r.get("state") != "asking"
    ]
    err_any = [r for r in ok if r.get("ask_user_errors", 0) > 0]
    infra = [r for r in rows if r.get("infra")]
    per_task = {}
    for tid, t in tasks.items():
        rs = [r for r in ok if r["id"] == tid]
        if rs:
            per_task[tid] = {
                "kind": t["kind"],
                "n": len(rs),
                "asked": sum(bool(r.get("asked")) for r in rs),
                "fields_ge2": sum(fields_count(r.get("ask")) >= 2 for r in rs if r.get("asked")),
                "states": {
                    s: sum(r.get("state") == s for r in rs)
                    for s in sorted({r["state"] for r in rs})
                },
            }
    return {
        "n_rows": len(rows),
        "n_valid": len(ok),
        "n_by_kind": {k: len(v) for k, v in by.items()},
        "schema_has_fields": has_schema,
        # A（维护者 Desk c-dcb51faf8c 改定）：模型「问了两件以上」时用上表单的比例——分母 = 用了 ≥ 2 项 fields 的
        # + 一句话里提到两件以上（没用 fields）的；模型肯不肯问另见 B（整理提示的既有规则是能自己定就不问）。样本 < 5 不判
        "A_multi_fields_ge2": {
            "value": _rate(len(multi_fields), len(multi_fields) + len(two_in_one)),
            "rate": round(len(multi_fields) / (len(multi_fields) + len(two_in_one)), 3)
            if multi_fields or two_in_one
            else None,
            "target": ">= 0.70",
            "pass": (len(multi_fields) >= 0.7 * (len(multi_fields) + len(two_in_one)))
            if has_schema and len(multi_fields) + len(two_in_one) >= A_MIN_SAMPLE
            else None,
            "note": None
            if not has_schema or len(multi_fields) + len(two_in_one) >= A_MIN_SAMPLE
            else f"样本不足（< {A_MIN_SAMPLE}），不判",
            "over_all_multi": _rate(len(multi_fields), len(multi)),
        }
        if has_schema
        else {
            "value": _rate(len(multi_fields), len(multi)),
            "pass": None,
            "note": "n/a: 这份结果里 ask_user 的 schema 没有 fields（改前）",
        },
        "B_multi_asked": {
            "asked": _rate(len(asked_multi), len(multi)),
            "rate": round(len(asked_multi) / len(multi), 3) if multi else None,
            "partial_ask": _rate(len(partial), len(asked_multi)),
            "partial_rate": round(len(partial) / len(asked_multi), 3) if asked_multi else None,
            "asked_two_topics_in_one_question": _rate(len(two_in_one), len(asked_multi)),
        },
        "C_single_fields_misuse": {
            "value": _rate(len(single_fields), len(single)),
            "rate": round(len(single_fields) / len(single), 3) if single else None,
            "target": "<= 0.10",
            "pass": (len(single_fields) <= 0.1 * len(single)) if single else None,
        },
        "D_none_asked": {
            "value": _rate(len(none_asked), len(none)),
            "rate": round(len(none_asked) / len(none), 3) if none else None,
            "target": "<= baseline",
            "counts": [len(none_asked), len(none)],
        },
        "E_ask_user_error_round_not_ended": {
            "value": len(err_not_asking),
            "target": 0,
            "pass": len(err_not_asking) == 0,
            "rounds_with_any_ask_user_error": len(err_any),
            "bad_arguments_total": sum(r.get("ask_user_bad_arguments", 0) for r in ok),
            "examples": [
                {"id": r["id"], "rep": r["rep"], "state": r["state"]} for r in err_not_asking[:5]
            ],
        },
        "F_infra_failures": {
            "value": len(infra),
            "reasons": {
                k: sum(r.get("reason") == k for r in infra)
                for k in sorted({r.get("reason", "") for r in infra})
            },
        },
        "p50_sec": statistics.median(r["sec"] for r in ok) if ok else None,
        "tokens_total": sum(int(r.get("tokens") or 0) for r in rows),
        "per_task": per_task,
    }


def report(args: argparse.Namespace) -> None:
    tasks = {t["id"]: t for t in load_tasks()}
    rows = read_rows(args.file)
    unknown = sorted({r["id"] for r in rows} - set(tasks))
    if unknown:
        sys.exit(f"result rows with unknown task ids: {unknown}")
    res: dict = {"file": Path(args.file).name, **summarise(rows, tasks)}
    if args.baseline:
        base = summarise(read_rows(args.baseline), tasks)
        res["baseline_file"] = Path(args.baseline).name
        res["baseline"] = {
            "B_multi_asked": base["B_multi_asked"],
            "D_none_asked": base["D_none_asked"],
            "C_single_fields_misuse": base["C_single_fields_misuse"],
            "F_infra_failures": base["F_infra_failures"],
        }
        (dn, dd), (bn, bd) = res["D_none_asked"]["counts"], base["D_none_asked"]["counts"]
        res["D_none_asked"]["baseline_rate"] = base["D_none_asked"]["rate"]
        # 用分数交叉相乘比，不拿四舍五入后的小数比
        res["D_none_asked"]["pass"] = (dn * bd <= bn * dd) if (dd and bd) else None
    text = json.dumps(res, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="跑第一轮并追加 results/<时间>.jsonl")
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--ids", help="逗号分隔的题号")
    r.add_argument("--stage", choices=STAGES, default="prepare")
    r.add_argument("--fake", action="store_true", help="假模型（不联网、不读密钥），只验管线")
    r.add_argument("--fake-mode", choices=("ask", "fields"), default="ask")
    r.set_defaults(fn=run)
    p = sub.add_parser("report", help="按判据出汇总 JSON")
    p.add_argument("file")
    p.add_argument("--baseline", help="改前那份结果（D 判据比它）")
    p.add_argument("--out")
    p.set_defaults(fn=report)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
