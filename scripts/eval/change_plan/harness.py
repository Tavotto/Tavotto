#!/usr/bin/env python3
"""改图助手「修改方案」评测：对每个 (脚本, 指令) 跑真实的方案管线，按改后真实 manifest 判对错。

用法见同目录 README.md。要点：

* 管线是真的：真脚本 → 真 worker 渲染 → `POST /api/change-plans`（助手来源）→ 方案候选 → 候选再渲染一遍 → **改后 manifest**。
* 判分只看改后 manifest 里「看得见的文字」等真实量（`checks.py`），不看提议长什么样。
* 模型来源：`--model-from fixture:<集>` 读预存回答（离线、确定性、不花钱）；`--model-from real` 才真连模型，
  还必须同时给 `--confirm-spend`，默认任何情况下都不会真调。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CORPUS = HERE / "corpus"
FIXTURES = HERE / "fixtures"
RESULTS = HERE / "results"

# 仓库守卫：入口脚本要把 stdout / stderr 钉成 UTF-8（Windows 被重定向时才不丢中文）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(HERE))
import cpe_checks as checks  # noqa: E402


# --------------------------------------------------------------------------- 任务清单
def load_tasks(only: set[str] | None = None) -> list[dict]:
    tasks = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids):
        raise SystemExit("tasks.json 里任务 id 重复")
    for t in tasks:
        if not (CORPUS / f"{t['script']}.py").is_file():
            raise SystemExit(f"任务 {t['id']} 指向不存在的脚本 {t['script']}")
    return [t for t in tasks if not only or t["id"] in only]


# --------------------------------------------------------------------------- worker
def _rpc(proc, obj: dict, timeout: float = 180) -> dict:
    """一问一答的行协议。worker 的 stdout 落在文件里（仓库守卫：scripts/ 里不许开没人读的管道），这里轮询读新行。"""
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()
    end = time.time() + timeout
    line = ""
    while time.time() < end:
        line += proc.out_reader.readline()
        if line.endswith("\n"):
            break
        if proc.poll() is not None and not line:
            raise RuntimeError(f"worker 已退出：{obj.get('cmd')}")
        time.sleep(0.01)
    else:
        raise RuntimeError(f"worker 无响应：{obj.get('cmd')}")
    resp = json.loads(line)
    if not resp.get("ok"):
        raise RuntimeError(f"worker 报错：{resp.get('error', resp)}")
    return resp


def spawn_worker(work: Path, script: str):
    """直连一个真 worker 子进程（写法同 `tests/test_specfix_real.py`），返回 `(proc, render)`。"""
    from tavotto.engine import pool as engine_pool

    py = engine_pool.find_worker_python()
    figs = work / "figures"
    figs.mkdir(parents=True)
    shutil.copyfile(CORPUS / f"{script}.py", figs / "fig.py")
    log = open(work / "worker-stderr.log", "w", encoding="utf-8")  # noqa: SIM115 - 跟着进程活
    out_log = open(work / "worker-stdout.log", "w", encoding="utf-8")  # noqa: SIM115 - 跟着进程活
    proc = subprocess.Popen(
        [
            py,
            str(engine_pool.WORKER_PY),
            "--script",
            str(figs / "fig.py"),
            "--figures-dir",
            str(figs),
            "--out-dir",
            str(work / "out"),
            "--sandbox",
            str(work / "sandbox"),
            "--entry",
            "main",
        ],
        stdin=subprocess.PIPE,
        stdout=out_log,
        stderr=log,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
    )
    log.close()
    out_log.close()
    proc.out_reader = open(work / "worker-stdout.log", encoding="utf-8")  # noqa: SIM115
    _rpc(proc, {"cmd": "build"})

    def render(patches: list) -> dict:
        return _rpc(proc, {"cmd": "override", "stem": script, "patches": patches})

    return proc, render


class Adapter:
    """把直连 worker 的协议命令包成端点用的 `override` / `preview_png_snapshot`。"""

    script_name = "fig.py"
    figures_dir = "/change-plan-eval-figures"
    execution_replaces_current = False

    def __init__(self, proc):
        self.proc = proc

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        return _rpc(self.proc, {"cmd": "override", "stem": stem, "patches": patches})

    def preview_png_snapshot(self, stem, patches, width, **_kw):
        return _rpc(
            self.proc,
            {
                "cmd": "preview_png",
                "stem": stem,
                "patches": patches,
                "width": width,
                "with_manifest": True,
                "tag": "cp",
            },
        )


# --------------------------------------------------------------------------- 模型
class ModelSource:
    """`--model-from` 的两种来源；统一记下每次调用看到的提示词，供结果里记长度与元素表规模。"""

    def __init__(self, spec: str, model_args: dict):
        self.spec = spec
        self.model_args = model_args
        self.fixture_dir: Path | None = None
        self.real = spec == "real"
        if spec.startswith("fixture:"):
            self.fixture_dir = FIXTURES / spec.split(":", 1)[1]
            if not self.fixture_dir.is_dir():
                raise SystemExit(f"没有这套 fixture：{self.fixture_dir}")
        elif not self.real:
            raise SystemExit("--model-from 只认 fixture:<集> 或 real")
        self.current_task: dict | None = None
        self.seen: dict = {}

    def answer_for(self, task_id: str) -> dict | None:
        assert self.fixture_dir is not None
        path = self.fixture_dir / f"{task_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def call(self, real_call=None):
        from tavotto.engine import ai_structured

        def _call(**kw):
            self.seen = {
                "system_chars": len(kw.get("system", "")),
                "user_chars": len(kw.get("user", "")),
                "table_elements": kw.get("user", "").count('"gid"'),
            }
            if self.real:
                res = real_call(**kw)
                self.seen["model_ok"] = bool(res.ok)
                self.seen["reason"] = res.reason
                self.seen["raw"] = res.value
                self.seen["usage"] = {
                    "input_tokens": getattr(res, "input_tokens", 0),
                    "output_tokens": getattr(res, "output_tokens", 0),
                    "cost_usd": getattr(res, "cost_usd", None),
                }
                return res
            answer = self.answer_for(self.current_task["id"])
            if answer is None:
                return ai_structured.StructuredResult(
                    False, reason="failed", detail="没有这条 fixture"
                )
            self.seen["raw"] = answer
            return ai_structured.StructuredResult(True, value=kw["validate"](answer))

        return _call


# --------------------------------------------------------------------------- 一次运行
def run_plan(
    client, adapter_box: dict, src: ModelSource, task: dict, stem: str, timeout: float
) -> dict:
    """走一遍 `POST /api/change-plans`，返回终态 JSON。"""
    body = {
        "id": f"{stem}.pdf",
        "patches": [],
        "source": "assistant",
        "instruction": task["instruction"],
        **({"target": task["target"]} if task.get("target") else {}),
        **src.model_args,
    }
    resp = client.post("/api/change-plans", json=body)
    if resp.status_code != 202:
        return {
            "state": "rejected",
            "http": resp.status_code,
            "code": (resp.get_json() or {}).get("code"),
        }
    plan_id = resp.get_json()["plan_id"]
    end = time.time() + timeout
    while time.time() < end:
        out = client.get(f"/api/change-plans/{plan_id}").get_json()
        if out.get("state") != "running":
            return out
        time.sleep(0.05)
    return {"state": "timeout"}


def run_all(args) -> int:
    if args.model_from == "real" and not args.confirm_spend:
        raise SystemExit("真连模型要花钱：请显式加 --confirm-spend（默认绝不真调）")
    if args.model_from != "real" and args.confirm_spend:
        raise SystemExit("--confirm-spend 只和 --model-from real 配合")
    tmp = Path(tempfile.mkdtemp(prefix="cp-eval-"))
    if args.model_from != "real":
        # 离线：配置 / 数据目录一律指向临时目录，不碰任何真实账号配置
        os.environ["TAVOTTO_CONFIG_DIR"] = str(tmp / "config")
        os.environ["TAVOTTO_DATA_DIR"] = str(tmp / "data")
    from tavotto import app as m
    from tavotto.engine import changeplan as cp

    tasks = load_tasks(set(args.tasks.split(",")) if args.tasks else None)
    if args.limit:
        tasks = tasks[: args.limit]
    model_args = {}
    if args.model_from == "real":
        for key in ("connection", "model", "effort"):
            if getattr(args, key):
                model_args[key] = getattr(args, key)
    src = ModelSource(args.model_from, model_args)
    out_path = (
        Path(args.out) if args.out else RESULTS / f"{args.model_from.replace(':', '-')}.jsonl"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    m.app.config["TESTING"] = True
    m.reset_projects()
    m.BAKED_DIR = tmp / "_baked"
    m.BAKED_PATH = tmp / "_legacy_baked.json"
    m.CACHE_DIR = tmp / "_cache"
    cp.config.data_dir = lambda: tmp / "plans"
    adapter_box: dict = {}
    m._resolve_engine_worker = lambda rel_id, **kw: (adapter_box["adapter"], adapter_box["stem"])
    m.engine_pool.invalidate = lambda *a, **kw: None
    real_call = cp._CALL
    if args.model_from == "real":
        # 真连模型也不许碰用户的项目记录：`open_project` 会把临时项目写进真实的「最近项目」（只留 20 条，会挤掉用户的）。
        # AI 连接配置照常读真实目录；这里只把项目记录这个副作用掐掉。
        m.engine_config.touch_recent = lambda *a, **kw: None
        if os.environ.get("CPE_FAKE_REAL_MODEL"):
            # 测试缝：不真调模型，只走 real 模式的其余路径（连接解析换成假的，回答读 fixture:ideal）
            fake = ModelSource("fixture:ideal", {})
            fake.current_task = None
            cp._PRECHECK = lambda cid=None: (True, "")
            cp._RESOLVE = lambda budget=None, **kw: ({"kind": "fake"}, "", "")

            def real_call(**kw):  # noqa: F811
                fake.current_task = src.current_task
                return fake.call()(**kw)

    cp._CALL = src.call(real_call)
    if args.model_from != "real":
        cp._PRECHECK = lambda cid=None: (True, "")
        cp._RESOLVE = lambda budget=None, **kw: ({"kind": "fake"}, "", "")
    client = m.app.test_client()

    by_script: dict[str, list[dict]] = {}
    for t in tasks:
        by_script.setdefault(t["script"], []).append(t)
    rows: list[dict] = []
    with out_path.open("w", encoding="utf-8") as fh:
        for script, group in by_script.items():
            work = tmp / script
            proc, render = spawn_worker(work, script)
            try:
                m.reset_projects()
                m.open_project(str(work / "figures"))
                adapter_box.update(adapter=Adapter(proc), stem=script)
                before = render([])["manifest"]
                for task in group:
                    cp._TASKS.clear()
                    cp._BY_FIGURE.clear()
                    cp._BY_RID.clear()
                    src.current_task, src.seen = task, {}
                    t0 = time.time()
                    row = {
                        "task": task["id"],
                        "script": script,
                        "instruction": task["instruction"],
                        "model_from": args.model_from,
                    }
                    try:
                        out = run_plan(client, adapter_box, src, task, script, args.timeout)
                        plan = out.get("plan") or {}
                        candidate = plan.get("candidate_patches") or []
                        after = render(candidate)["manifest"] if candidate else before
                        verdicts = checks.run_checks(task, before, after)
                        row["editable_elements"] = sum(
                            1 for e in checks.elements(before) if e.get("editable")
                        )
                        row.update(
                            state=out.get("state"),
                            code=out.get("code"),
                            groups=len(plan.get("groups") or []),
                            changes=sum(
                                len(g.get("changes") or []) for g in plan.get("groups") or []
                            ),
                            unhandled=[u.get("reason") for u in plan.get("unhandled") or []],
                            verdicts=verdicts,
                            passed=all(v["ok"] for v in verdicts),
                            **{f"model_{k}": v for k, v in src.seen.items() if k != "raw"},
                            model_raw=src.seen.get("raw"),
                        )
                    except checks.Skip as why:
                        row.update(state="skipped_env", passed=None, detail=str(why))
                    except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整轮
                        row.update(state="harness_error", error=repr(exc)[:400], passed=False)
                    row["seconds"] = round(time.time() - t0, 2)
                    rows.append(row)
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    fh.flush()
                    mark = (
                        "跳过" if row["passed"] is None else ("通过" if row["passed"] else "未过")
                    )
                    print(
                        f"[{mark}] {task['id']}  state={row.get('state')}  {row['seconds']}s",
                        flush=True,
                    )
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
    m.reset_projects()
    shutil.rmtree(tmp, ignore_errors=True)
    print(summarize(rows))
    print(f"结果：{out_path}")
    return 0


# --------------------------------------------------------------------------- 汇总
def summarize(rows: list[dict]) -> str:
    if not rows:
        return "没有结果"
    skipped = sum(1 for r in rows if r.get("passed") is None)
    rows = [r for r in rows if r.get("passed") is not None]
    n = len(rows)
    ok = sum(1 for r in rows if r.get("passed"))
    by_kind: dict[str, list[int]] = {}
    tasks = {t["id"]: t for t in load_tasks()}
    for r in rows:
        kind = tasks.get(r["task"], {}).get("kind", "?")
        slot = by_kind.setdefault(kind, [0, 0])
        slot[1] += 1
        slot[0] += 1 if r.get("passed") else 0
    lines = [
        f"通过 {ok}/{n}（{100 * ok / max(n, 1):.0f}%）"
        + (f"，另有 {skipped} 条本机测不了已跳过" if skipped else "")
    ]
    for kind, (p, total) in sorted(by_kind.items()):
        lines.append(f"  {kind:<14} {p}/{total}")
    states: dict[str, int] = {}
    for r in rows:
        states[str(r.get("state"))] = states.get(str(r.get("state")), 0) + 1
    lines.append("  终态：" + "、".join(f"{k} {v}" for k, v in sorted(states.items())))
    return "\n".join(lines)


def report(args) -> int:
    for path in args.files:
        rows = [
            json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line
        ]
        print(f"== {path}")
        print(summarize(rows))
        for r in rows:
            if not r.get("passed"):
                why = next(
                    (v["detail"] for v in r.get("verdicts") or [] if not v["ok"]),
                    r.get("error") or r.get("code"),
                )
                print(f"  × {r['task']}: {str(why)[:160]}")
    return 0


def show_manifest(args) -> int:
    """列出某个脚本改前 manifest 里每种角色有哪些可改属性（写任务 / 断言时查表用）。"""
    tmp = Path(tempfile.mkdtemp(prefix="cp-eval-manifest-"))
    os.environ.setdefault("TAVOTTO_CONFIG_DIR", str(tmp / "config"))
    os.environ.setdefault("TAVOTTO_DATA_DIR", str(tmp / "data"))
    proc, render = spawn_worker(tmp / args.script, args.script)
    try:
        manifest = render([])["manifest"]
    finally:
        proc.kill()
        proc.wait(timeout=10)
        shutil.rmtree(tmp, ignore_errors=True)
    roles: dict[str, dict] = {}
    for el in manifest["elements"]:
        slot = roles.setdefault(el.get("role", "?"), {"n": 0, "props": {}, "gids": []})
        slot["n"] += 1
        if len(slot["gids"]) < 3:
            slot["gids"].append(el["gid"])
        for f in el.get("editable") or []:
            slot["props"].setdefault(f["prop"], f.get("type"))
    for role, slot in roles.items():
        print(
            f"{role} x{slot['n']}  例 {slot['gids']}\n    "
            + ", ".join(f"{p}:{t}" for p, t in slot["props"].items())
        )
    if args.full:
        print(json.dumps(manifest["elements"], ensure_ascii=False)[:20000])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="跑评测")
    r.add_argument("--model-from", default="fixture:ideal", help="fixture:<集> 或 real")
    r.add_argument("--confirm-spend", action="store_true", help="真连模型必须显式加这个（会花钱）")
    r.add_argument("--connection", help="real：连接 id（同界面输入框选的那条）")
    r.add_argument("--model", help="real：型号")
    r.add_argument("--effort", help="real：思考强度")
    r.add_argument("--tasks", help="只跑这些任务 id（逗号分隔）")
    r.add_argument("--limit", type=int, help="只跑前 N 条")
    r.add_argument("--out", help="结果 jsonl 路径")
    r.add_argument("--timeout", type=float, default=300, help="单条方案任务的时限（秒）")
    r.set_defaults(func=run_all)
    rp = sub.add_parser("report", help="汇总已有 jsonl")
    rp.add_argument("files", nargs="+")
    rp.set_defaults(func=report)
    mf = sub.add_parser("manifest", help="看某个脚本的元素角色与可改属性")
    mf.add_argument("script")
    mf.add_argument("--full", action="store_true")
    mf.set_defaults(func=show_manifest)
    ls = sub.add_parser("list", help="列任务")
    ls.set_defaults(
        func=lambda a: (
            [print(f"{t['id']:<28} {t['script']:<22} {t['instruction']}") for t in load_tasks()]
            and 0
        )
    )
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
