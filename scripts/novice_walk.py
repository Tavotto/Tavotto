#!/usr/bin/env python3
"""AI 扮演第一次用 Tavotto 的人：只给任务，不教操作，记录它卡在哪里。

    python scripts/novice_walk.py "/Applications/Tavotto beta.app" --out /tmp/novice
    python scripts/novice_walk.py --source --python .venv/bin/python --tasks line-from-csv --out /tmp/novice

口径、任务表、怎么读报告：`docs/ci/novice-walk.md`。隔离启动、样例与假命令行都复用 `beta_walkthrough.py`。

  * 模型看到的只有**一张截图 + 人看得见的控件**（编号、上面写的字、位置）；没有字的图标按钮就叫「图标按钮」，不透露它的读屏名；
  * 产品里不配任何 AI，数据全部仿造；发给模型的只有这些仿造画面；
  * 结论由**另一次独立的判定**看最后一张图与操作记录给出，不采信扮演者自己说的「做完了」；
  * 这是**观察**，不是门禁：模型会点错，所以单次失败不等于产品有问题；同一处连续几晚卡住才值得看。退出码只反映跑没跑起来。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import beta_walkthrough as bw  # noqa: E402

UI = Path(__file__).resolve().with_name("novice_walk_ui.mjs")

#: id → (对新用户说的话, 判定「做成了」的画面条件)。话里**不许**出现按钮名、快捷键或界面词
TASKS: dict[str, tuple[str, str]] = {
    "line-from-csv": (
        "你手里有一个实验数据文件 units_second_row.csv。请把它画成一张图。",
        "画面上有一张由这份数据画出来的图（能看到坐标轴和数据点或曲线）。",
    ),
    "merge-runs": (
        "data/merge_series 文件夹里是同一个实验重复测了几次的数据。请把它们画在同一张图里作比较。",
        "同一张图里同时出现至少两次测量的数据。",
    ),
    "four-figures": (
        "这个文件夹里有几张做好的柱状图（文件名以 bars 开头）。请把其中四张整齐地拼成一张投稿用的大图。",
        "画布上有四张图，排成整齐的行列，互不重叠。",
    ),
    "missing-package": (
        "有一个脚本 missing_pkg_scipy.py 是师兄留给你的。请把它画的图显示出来；如果显示不了，弄清楚为什么、该怎么办。",
        "图显示出来了；或者界面明确说了缺什么，并且用户已经走到能修复它的那一步。",
    ),
    "recolor-bars": (
        "把 bars_value_labels_edge 这张图里柱子的颜色换成另一套你觉得好看的配色。",
        "柱子的颜色与一开始明显不同。",
    ),
    "edit-and-export": (
        "把 bars_grouped_long_titles 这张图的纵轴标题字号改大一些，然后存成一个 PDF 文件。",
        "纵轴标题变大了，并且界面显示导出已完成。",
    ),
}

ACTIONS = [
    "click",
    "double_click",
    "right_click",
    "shift_click",
    "cmd_click",
    "hover",
    "drag",
    "type",
    "key",
    "scroll",
    "wait",
    "done",
    "give_up",
]
STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "saw": {"type": "string", "description": "一句话：现在画面上发生了什么"},
        "confused": {
            "type": "string",
            "description": "此刻让你困惑的地方，原话引用界面上的字；没有就留空",
        },
        "action": {"type": "string", "enum": ACTIONS},
        "target": {"type": "integer", "description": "控件编号；点空白处或图里面时不填，改填 x、y"},
        "x": {"type": "number"},
        "y": {"type": "number"},
        "to_x": {"type": "number"},
        "to_y": {"type": "number"},
        "text": {
            "type": "string",
            "description": "type 要输入的字 / key 的键名 / scroll 的 up 或 down / done 与 give_up 的理由",
        },
    },
    "required": ["saw", "confused", "action"],
}
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "completed": {"type": "boolean"},
        "why": {"type": "string"},
        "stuck_points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "steps": {"type": "string"},
                    "what": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": [
                            "点了没反应",
                            "找不到入口",
                            "看不懂文字",
                            "不知道下一步",
                            "报错",
                            "模型自己点错",
                        ],
                    },
                },
                "required": ["steps", "what", "kind"],
            },
        },
    },
    "required": ["completed", "why", "stuck_points"],
}


class Agy:
    """一次一问，不续会话；只给看图目录，跑在它自己的沙盒里。用量逐次累加。"""

    def __init__(self, model: str, shots: Path):
        self.model, self.shots = model, shots
        self.calls = self.tokens = self.cached = 0

    def ask(self, prompt: str, schema: dict, effort: str) -> dict:
        cmd = [
            "agy",
            "--model",
            self.model,
            "--effort",
            effort,
            "--sandbox",
            "--mode",
            "plan",
            "--output-format",
            "json",
        ]
        cmd += [
            "--json-schema",
            json.dumps(schema, ensure_ascii=False),
            "--add-dir",
            str(self.shots),
            "-p",
            prompt,
        ]
        last = ""
        for _ in range(3):
            try:
                r = subprocess.run(
                    cmd,
                    cwd=self.shots,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    stdin=subprocess.DEVNULL,
                )
            except subprocess.TimeoutExpired:
                last = "180 s 没有回应"
                continue
            self.calls += 1
            with contextlib.suppress(ValueError, AttributeError):
                body = json.loads(r.stdout)
                use = body.get("usage") or {}
                self.tokens += int(use.get("total_tokens") or 0)
                self.cached += int(use.get("cache_read_tokens") or 0)
                if isinstance(body.get("structured_output"), dict):
                    return body["structured_output"]
            last = (r.stdout or r.stderr)[-300:]
        raise RuntimeError(f"模型没有给出可用的回答：{last}")


class Browser:
    def __init__(self, cfg: dict, log: Path):
        self._log = open(log, "wb")  # noqa: SIM115 — close() 里关
        self.p = subprocess.Popen(
            ["node", str(UI), json.dumps(cfg)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
        )

    def __call__(self, **msg) -> dict:
        self.p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("浏览器驱动退出了（见 browser.log）")
        return json.loads(line)

    def close(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.p.stdin.write('{"cmd":"quit"}\n')
            self.p.stdin.close()
        try:
            self.p.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self._log.close()


def step_prompt(goal: str, shot: Path, seen: dict, history: list[str]) -> str:
    rows = "\n".join(
        f"{c['id']}. {c['text']}{'（灰的）' if c['disabled'] else ''} @({c['x']},{c['y']})"
        for c in seen["controls"][:140]
    )
    past = "\n".join(history[-12:]) or "（还没有操作）"
    return f"""你是一名研究生，第一次打开一个科研作图软件，没人教过你，也没有说明书。你不懂编程。
你的任务：{goal}

先打开图片 {shot} 看现在的画面（1440×900）。看得见的控件：
{rows}

你已经做过的：
{past}

像真人那样决定下一步，只做一个动作。只凭画面上看得到的东西判断，不要猜测隐藏功能；「图标按钮」是没有字的图标，想知道是什么可以先 hover。
画面没有反应时，换个办法，不要重复同一个动作两次以上。确认任务完成了就用 done；试过几种办法仍不知道怎么办就用 give_up，并说明卡在哪里。"""


def run_task(
    tid: str, agy: Agy, base: str, out: Path, max_steps: int, effort: str, first_run: bool
) -> dict:
    goal, want = TASKS[tid]
    d = agy.shots / tid
    d.mkdir(parents=True)
    ui = Browser({"baseURL": base, "seed": None if first_run else SEED}, out / f"{tid}-browser.log")
    log: list[dict] = []
    history: list[str] = []
    t0 = time.monotonic()
    ended = "步数用完"
    try:
        for n in range(1, max_steps + 1):
            shot = d / f"{n:02d}.png"
            seen = ui(cmd="observe", shot=str(shot))
            if seen.get("error"):
                raise RuntimeError(seen["error"])
            a = agy.ask(step_prompt(goal, shot, seen, history), STEP_SCHEMA, effort)
            name = next((c["text"] for c in seen["controls"] if c["id"] == a.get("target")), "")
            rec = {"step": n, **a, "target_text": name, "page_errors": seen["errors"]}
            log.append(rec)
            if a["action"] in ("done", "give_up"):
                ended = {"done": "自己说做完了", "give_up": "放弃"}[a["action"]]
                break
            got = ui(cmd="act", **{k: v for k, v in a.items() if k not in ("saw", "confused")})
            rec["changed"] = got.get("changed")
            rec["error"] = got.get("error")
            what = f"{a['action']}「{name or a.get('text') or (a.get('x'), a.get('y'))}」"
            result = got.get("error") or ("画面有变化" if got.get("changed") else "画面没有变化")
            history.append(f"{n}. {what} → {result}")
    finally:
        ui.close()
    last = sorted(d.glob("*.png"))[-1]
    steps = "\n".join(
        f"{r['step']}. 看到：{r['saw']}｜困惑：{r['confused'] or '无'}｜{r['action']}「{r['target_text'] or r.get('text') or ''}」"
        f"｜{'' if r.get('changed') is None else ('有变化' if r['changed'] else '没有变化')}{r.get('error') or ''}"
        for r in log
    )
    verdict = agy.ask(
        f"""你是产品可用性评审。一名新用户做了这个任务：{goal}
做成的标准：{want}
先看第一张图 {d / "01.png"} 和最后一张图 {last}，再读操作记录：
{steps}

只按画面判断做没做成，不要相信用户自己说的「做完了」。再列出用户卡住的地方（最多 5 处，引用界面原文），
分清是产品的问题，还是这名用户自己点错（kind 填「模型自己点错」）。没有卡住就给空列表。用中文。""",
        JUDGE_SCHEMA,
        "medium",
    )
    return {
        "id": tid,
        "goal": goal,
        "ended": ended,
        "steps": len(log),
        "seconds": round(time.monotonic() - t0),
        "verdict": verdict,
        "log": log,
    }


#: 除「第一次打开」外都跳过新手引导：测的是做任务的路，引导有自己的用例
SEED: dict[str, str] = {}


def _load_seed() -> None:
    """引导完成态与走查驱动同一份（`beta_walkthrough_ui.mjs` 的 ONBOARDING_DONE），不在这里再抄一遍。"""
    src = bw.DRIVER.read_text(encoding="utf-8")
    js = src[src.index("const HINTS") : src.index("})", src.index("const ONBOARDING_DONE")) + 2]
    r = subprocess.run(
        ["node", "-e", js + ";process.stdout.write(ONBOARDING_DONE)"],
        capture_output=True,
        text=True,
        check=True,
    )
    key = src[src.index("localStorage.getItem('") + len("localStorage.getItem('") :].split("'", 1)[
        0
    ]
    SEED[key] = r.stdout


def report(out: Path, target: str, rows: list[dict], agy: Agy) -> str:
    ok = sum(1 for r in rows if r.get("verdict", {}).get("completed"))
    bad = [r for r in rows if "failure" in r]
    total = f"做成 {ok} / 没做成 {len(rows) - ok - len(bad)} / 没跑起来 {len(bad)}；模型调用 {agy.calls} 次，{agy.tokens} token（其中缓存 {agy.cached}）"
    md = [f"# AI 新用户试用 {time.strftime('%Y-%m-%d %H:%M')}", "", target, "", total, ""]
    for r in rows:
        if "failure" in r:
            md += [f"## {r['id']}：没跑起来", "", r["failure"], ""]
            continue
        v = r["verdict"]
        md += [
            f"## {r['id']}：{'做成了' if v['completed'] else '没做成'}（{r['steps']} 步，{r['seconds']} 秒，{r['ended']}）",
            "",
            f"任务：{r['goal']}",
            "",
            v["why"],
            "",
        ]
        md += [f"- **{p['kind']}**（第 {p['steps']} 步）：{p['what']}" for p in v["stuck_points"]]
        dead = [
            x
            for x in r["log"]
            if x.get("changed") is False
            and x["action"] in ("click", "double_click", "shift_click", "cmd_click")
        ]
        md += [
            f"- 机器记录：第 {x['step']} 步点「{x['target_text'] or '画面'}」后画面没有变化"
            for x in dead
        ]
        md += [f"- 页面报错：{e}" for x in r["log"] for e in x.get("page_errors") or []]
        md.append("")
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    (out / "results.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AI 扮演新用户试用（观察，不是门禁）")
    ap.add_argument("app", nargs="?", help="打好的包；与 --source 二选一")
    ap.add_argument("--source", action="store_true")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--source-root", default=None, help="--source 时改跑另一份检出")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--max-steps", type=int, default=25)
    ap.add_argument(
        "--max-tokens", type=int, default=3_000_000, help="整晚的 token 上限；到了就不再开新任务"
    )
    ap.add_argument("--model", default="gemini-4-hydrogen")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--first-run", action="store_true", help="不跳过新手引导")
    args = ap.parse_args(argv)
    ids = [t for t in args.tasks.split(",") if t]
    if unknown := [t for t in ids if t not in TASKS]:
        ap.error(f"不认识的任务 {unknown}；可选 {list(TASKS)}")
    if not shutil.which("agy") or not shutil.which("node"):
        ap.error("需要 agy 与 node")
    cmd, extra, target = bw.resolve_backend(args.app, args.source, args.python, args.source_root)
    out = Path(args.out).resolve()
    (out / "shots").mkdir(parents=True)
    _load_seed()
    agy = Agy(args.model, out / "shots")
    gen = bw._load_generate()
    rows: list[dict] = []
    for tid in ids:
        if agy.tokens >= args.max_tokens:
            rows.append({"id": tid, "failure": f"已到 token 上限 {args.max_tokens}，没有开始"})
            continue
        # 每个任务一份全新的隔离环境：上一个任务留下的状态不能帮忙，也不能添乱
        work = Path(tempfile.mkdtemp(prefix="tavotto-novice-"))
        backend = None
        try:
            (work / "project").mkdir()
            gen.build_kit(work / "project")
            (work / "bin").mkdir()
            backend = bw.Backend(cmd, extra, work, work / "project", bw.free_port(), work / "bin")
            backend.wait_ready()
            rows.append(
                run_task(tid, agy, backend.base, out, args.max_steps, args.effort, args.first_run)
            )
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            rows.append({"id": tid, "failure": str(e)[:500]})
        finally:
            if backend is not None:
                backend.stop()
                shutil.copyfile(backend.log_path, out / f"{tid}-backend.log")
            shutil.rmtree(work, ignore_errors=True)
        r = rows[-1]
        print(
            f"[{'没跑起来' if 'failure' in r else '做成' if r['verdict']['completed'] else '没做成'}] {tid} — {(r.get('failure') or r['verdict']['why'])[:200]}",
            flush=True,
        )
    print(report(out, target, rows, agy))
    return 1 if all("failure" in r for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
