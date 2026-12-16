"""每周评测循环（ADR 0244）用的三件小工具：留出题、两次运行逐题配对比较、把一次运行记进仓库。

    python scripts/eval/vector_edit/loop.py split                       # 列出每题属于 dev 还是 holdout
    python scripts/eval/vector_edit/loop.py compare OLD NEW [--split dev|holdout|all]   # A.jsonl 或已入库的 summary.json
    python scripts/eval/vector_edit/loop.py record RUN_DIR [--label 2026-12-21] [--results DIR]

* **留出题**：按题号的 SHA-1 定（与题库顺序、增删别的题无关），约四分之一是 holdout。循环里看轨迹、找原因、改代码只看 dev；
  holdout 只用来最后验收一个改动，不拿来找原因——否则改动会对着这几道题长。
* **比较**：两次运行的同一道题配对，差值 = 新的通过次数 − 旧的通过次数。对「差值不为零的题」做精确的符号翻转置换检验（单侧）。
  `improved`：总差值 > 0 且单侧 p < 0.05；`regressed`：总差值 < 0 且单侧 p < 0.05，或有题掉了 ≥ 2 次（3 次里）——单题大掉也要人看；
  其余 `no_change`。「这次不改」是正常结果。只比两边都有的题（新加的题不算进比较）。
  **验收一个改动**（`accept`）：全部题上 `improved`，且 holdout 题的总差值不为负——holdout 只有几道，单独算不出显著，只当否决票。
* **记录**：只把汇总（`summary.json`）、失败的记录与它们的调用轨迹写进仓库，再往 `history.jsonl` 追加一行；完整轨迹留在运行目录（本机）。
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
WEEKLY = HERE / "results" / "weekly"
ALPHA = 0.05
BIG_DROP = 2
EXACT_LIMIT = 20  # 差值非零的题不超过这么多就全枚举，否则固定种子抽样
SAMPLES = 200_000


def split_of(task_id: str) -> str:
    """dev / holdout：题号 SHA-1 的第一个字节 < 64（约 1/4）为 holdout。"""
    return "holdout" if hashlib.sha1(task_id.encode("utf-8")).digest()[0] < 64 else "dev"


def load(path: Path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def load_any(path: Path) -> list[dict]:
    """`A.jsonl`，或已入库的 `summary.json`（按 `per_task` 还原成每次一行，只够比较用）。"""
    path = Path(path)
    if path.suffix != ".json":
        return load(path)
    s = json.loads(path.read_text(encoding="utf-8"))
    return [
        {"id": t, "rep": i + 1, "success": i < k}
        for t, (k, n) in s["per_task"].items()
        for i in range(n)
    ]


def per_task(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """题号 → （通过次数，运行次数）。"""
    acc: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        acc[r["id"]][0] += bool(r.get("success"))
        acc[r["id"]][1] += 1
    return {k: (v[0], v[1]) for k, v in acc.items()}


def _p_one_sided(diffs: list[int], observed: int, greater: bool) -> float:
    """符号翻转置换检验：在「改动没有作用」（每题差值的正负等可能）下，总差值至少这么极端的概率。"""
    nz = [abs(d) for d in diffs if d]
    if not nz:
        return 1.0

    def hit(total: int) -> bool:
        return total >= observed if greater else total <= observed

    if len(nz) <= EXACT_LIMIT:
        hits = sum(
            hit(sum(s * d for s, d in zip(signs, nz, strict=True)))
            for signs in itertools.product((1, -1), repeat=len(nz))
        )
        return hits / 2 ** len(nz)
    rng = random.Random(0)
    hits = sum(hit(sum(d if rng.random() < 0.5 else -d for d in nz)) for _ in range(SAMPLES))
    return (hits + 1) / (SAMPLES + 1)


def compare(old: list[dict], new: list[dict], split: str = "all") -> dict:
    """逐题配对比较。

    * 只比两边都有、且**运行次数相同**的题：次数不同（例如 harness 遇基础设施错误跳过了几行）时原始通过次数
      不可比，这些题列进 ``rep_mismatch``，不参与检验，并且一票否决 ``accept``（重跑补齐再比）。
    * ``accept`` 永远按**全部**共有题算（全部题 ``improved``、holdout 不变差、没有次数不齐），与 ``split`` 无关：
      只看 dev 时 holdout 没被量过，不能当作「没有变差」（M-07）。
    """
    a, b = per_task(old), per_task(new)
    shared = [t for t in b if t in a]
    mismatch = sorted(t for t in shared if a[t][1] != b[t][1])
    ids = [t for t in shared if t not in mismatch and (split == "all" or split_of(t) == split)]
    tasks = {t: {"old": list(a[t]), "new": list(b[t]), "diff": b[t][0] - a[t][0]} for t in ids}
    diffs = [v["diff"] for v in tasks.values()]
    total = sum(diffs)
    p_up = _p_one_sided(diffs, total, greater=True)
    p_down = _p_one_sided(diffs, total, greater=False)
    drops = sorted(t for t, v in tasks.items() if v["diff"] <= -BIG_DROP)
    if total < 0 and p_down < ALPHA or drops:
        verdict = "regressed"
    elif total > 0 and p_up < ALPHA:
        verdict = "improved"
    else:
        verdict = "no_change"
    full = compare(old, new) if split != "all" else None
    holdout_diff = (
        full["holdout_diff"]
        if full
        else sum(v["diff"] for t, v in tasks.items() if split_of(t) == "holdout")
    )
    if full:
        accept = full["accept"]
    else:
        # 验收一个改动：全部题上 `improved`，且 holdout 上没有变差（holdout 题太少，单独算不出显著，只当否决）
        accept = verdict == "improved" and holdout_diff >= 0 and not mismatch
    return {
        "split": split,
        "accept": accept,
        "holdout_diff": holdout_diff,
        "tasks_compared": len(ids),
        "rep_mismatch": mismatch,
        "old": [sum(a[t][0] for t in ids), sum(a[t][1] for t in ids)],
        "new": [sum(b[t][0] for t in ids), sum(b[t][1] for t in ids)],
        "diff": total,
        "p_improved": round(p_up, 4),
        "p_regressed": round(p_down, 4),
        "big_drops": drops,
        "verdict": verdict,
        "changed": {t: v for t, v in tasks.items() if v["diff"]},
    }


def _kind_totals(rows: list[dict]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        for key in ("all", r.get("kind", "?"), *(["hard"] if r["id"].startswith("hard-") else [])):
            out[key][0] += bool(r.get("success"))
            out[key][1] += 1
    return dict(out)


def summary(rows: list[dict], commit: str, label: str) -> dict:
    models = sorted({m for r in rows for m in r.get("models_called") or []})
    usage = defaultdict(int)
    for r in rows:
        for k, v in (r.get("usage") or {}).items():
            if isinstance(v, int):
                usage[k] += v
    return {
        "label": label,
        "commit": commit,
        "models": models,
        "totals": _kind_totals(rows),
        "per_task": {t: list(v) for t, v in sorted(per_task(rows).items())},
        "calls": sum(r.get("calls") or 0 for r in rows),
        "usage": dict(usage),
        "call_failures": sorted({f for r in rows for f in r.get("call_failures") or []}),
        "failures": [
            {"id": r["id"], "rep": r.get("rep"), "stuck": r.get("stuck")}
            for r in rows
            if not r.get("success")
        ],
    }


def record(run_dir: Path, label: str, results: Path = WEEKLY) -> Path:
    """运行目录（`A.jsonl`、`commit.txt`、`traces/A/`）→ `results/<label>/`，并追加 `history.jsonl`。返回目标目录。"""
    rows = load(run_dir / "A.jsonl")
    commit = (run_dir / "commit.txt").read_text(encoding="utf-8").strip()
    out = results / label
    if out.exists():
        raise SystemExit(f"{out} 已经有了：一个标签只记一次")
    (out / "traces").mkdir(parents=True)
    failed = [r for r in rows if not r.get("success")]
    (out / "failures.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in failed), encoding="utf-8"
    )
    for r in failed:
        src = run_dir / "traces" / "A" / f"{r['id']}-r{r.get('rep')}.json"
        if src.is_file():
            shutil.copy2(src, out / "traces" / src.name)
    s = summary(rows, commit, label)
    (out / "summary.json").write_text(
        json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    line = {
        "label": label,
        "commit": commit,
        "models": s["models"],
        "pass": s["totals"]["all"],
        "calls": s["calls"],
        "input_tokens": s["usage"].get("input_tokens", 0),
    }
    with (results / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("split")
    c = sub.add_parser("compare")
    c.add_argument("old", type=Path)
    c.add_argument("new", type=Path)
    c.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    r = sub.add_parser("record")
    r.add_argument("run_dir", type=Path)
    r.add_argument("--label", required=True)
    r.add_argument("--results", type=Path, default=WEEKLY)
    args = ap.parse_args(argv)
    if args.cmd == "split":
        corpus = json.loads((HERE / "corpus.json").read_text(encoding="utf-8"))
        for t in corpus["tasks"] if isinstance(corpus, dict) else corpus:
            print(f"{split_of(t['id'])}\t{t['id']}")
    elif args.cmd == "compare":
        print(
            json.dumps(
                compare(load_any(args.old), load_any(args.new), args.split),
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        print(record(args.run_dir, args.label, args.results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
