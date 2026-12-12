#!/usr/bin/env python3
"""AI 扮演第一次用 Tavotto 的人：只给任务，不教操作，记录它卡在哪里。

    uv run --no-project --with anthropic python scripts/novice_walk.py "/Applications/Tavotto beta.app" --out /tmp/novice
    uv run --no-project --with anthropic python scripts/novice_walk.py --source --python .venv/bin/python --tasks line-from-csv --out /tmp/novice

口径、任务表、怎么读报告：`docs/ci/novice-walk.md`。隔离启动、样例与假命令行都复用 `beta_walkthrough.py`。

  * 模型看到的只有**一张截图 + 人看得见的控件**（编号、上面写的字、位置）；没有字的图标按钮就叫「图标按钮」，不透露它的读屏名；
  * 产品里不配任何 AI，数据全部仿造；发给模型的只有这些仿造画面；
  * 结论由**另一次独立的判定**看最后一张图与操作记录给出，不采信扮演者自己说的「做完了」；
  * 这是**观察**，不是门禁：模型会点错，所以单次失败不等于产品有问题；同一处连续几晚卡住才值得看。退出码只反映跑没跑起来。
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import beta_walkthrough as bw  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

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
    "additionalProperties": False,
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
    "additionalProperties": False,
    "properties": {
        "completed": {"type": "boolean"},
        "why": {"type": "string"},
        "stuck_points": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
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


#: 每百万 token 的美元价（输入 / 输出 / 读缓存），只用来在报告里估这一晚花了多少；没列的模型只报 token
PRICE = {"claude-opus-5-5": (4.0, 20.0, 0.2)}


class Model:
    """一次一问，不续会话：提示 + 截图进，按 schema 的 JSON 出。走 Claude API（官方 SDK），用量逐次累加。"""

    def __init__(self, model: str):
        import anthropic  # 只有真跑时才要；测试与 --help 不装它也能用

        self.model = model
        self.client = anthropic.Anthropic(max_retries=4, timeout=180.0)
        # 被测的软件继承本进程的环境：把密钥摘掉，否则它会以为这名「新用户」已经连好了 AI
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            os.environ.pop(k, None)
        self.error = anthropic.APIError
        self.calls = self.tokens_in = self.tokens_out = self.cached = 0

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out + self.cached

    @property
    def cost(self) -> float | None:
        if self.model not in PRICE:
            return None
        i, o, c = PRICE[self.model]
        return (self.tokens_in * i + self.tokens_out * o + self.cached * c) / 1e6

    def ask(self, prompt: str, schema: dict, effort: str, shots: list[Path]) -> dict:
        content: list[dict] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.standard_b64encode(s.read_bytes()).decode(),
                },
            }
            for s in shots
        ]
        content.append({"type": "text", "text": prompt})
        try:
            r = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={
                    "effort": effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                messages=[{"role": "user", "content": content}],
            )
        except self.error as e:
            raise RuntimeError(f"模型调用失败：{type(e).__name__} {str(e)[:300]}") from None
        self.calls += 1
        u = r.usage
        self.tokens_in += u.input_tokens + (u.cache_creation_input_tokens or 0)
        self.tokens_out += u.output_tokens
        self.cached += u.cache_read_input_tokens or 0
        if r.stop_reason != "end_turn":
            raise RuntimeError(f"模型没有答完：{r.stop_reason}")
        return json.loads(next(b.text for b in r.content if b.type == "text"))


class Browser:
    def __init__(self, cfg: dict, log: Path):
        self._log = open(log, "wb")  # noqa: SIM115 — close() 里关
        # 回复走文件、不走 stdout 管道：scripts/ 里的启动器一律不开输出管道（tests/test_source_hygiene.py）
        self._replies = Path(tempfile.mkdtemp(prefix="novice-replies-"))
        self._n = 0
        self.p = subprocess.Popen(
            ["node", str(UI), json.dumps(cfg)],
            stdin=subprocess.PIPE,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def __call__(self, **msg) -> dict:
        self._n += 1
        reply = self._replies / f"{self._n}.json"
        self.p.stdin.write(json.dumps({**msg, "reply": str(reply)}, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        while not reply.exists():
            if self.p.poll() is not None:
                raise RuntimeError("浏览器驱动退出了（见 browser.log）")
            time.sleep(0.05)
        return json.loads(reply.read_text(encoding="utf-8"))

    def close(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.p.stdin.write('{"cmd":"quit"}\n')
            self.p.stdin.close()
        try:
            self.p.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self._log.close()
        shutil.rmtree(self._replies, ignore_errors=True)


def step_prompt(goal: str, seen: dict, history: list[str]) -> str:
    rows = "\n".join(
        f"{c['id']}. {c['text']}{'（灰的）' if c['disabled'] else ''} @({c['x']},{c['y']})"
        for c in seen["controls"][:140]
    )
    past = "\n".join(history[-12:]) or "（还没有操作）"
    return f"""你是一名研究生，第一次打开一个科研作图软件，没人教过你，也没有说明书。你不懂编程。
你的任务：{goal}

附图是现在的画面（1440×900）。看得见的控件：
{rows}

你已经做过的：
{past}

像真人那样决定下一步，只做一个动作。只凭画面上看得到的东西判断，不要猜测隐藏功能；「图标按钮」是没有字的图标，想知道是什么可以先 hover。
画面没有反应时，换个办法，不要重复同一个动作两次以上。确认任务完成了就用 done；试过几种办法仍不知道怎么办就用 give_up，并说明卡在哪里。"""


def run_task(
    tid: str, model: Model, base: str, out: Path, max_steps: int, effort: str, first_run: bool
) -> dict:
    goal, want = TASKS[tid]
    d = out / "shots" / tid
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
            a = model.ask(step_prompt(goal, seen, history), STEP_SCHEMA, effort, [shot])
            name = next((c["text"] for c in seen["controls"] if c["id"] == a.get("target")), "")
            rec = {"step": n, **a, "target_text": name, "page_errors": seen["errors"]}
            log.append(rec)
            if a["action"] in ("done", "give_up"):
                ended = {"done": "自己说做完了", "give_up": "放弃"}[a["action"]]
                break
            got = ui(cmd="act", **{k: v for k, v in a.items() if k not in ("saw", "confused")})
            rec["changed"] = got.get("changed")
            rec["error"] = got.get("error")
            typed = f" 输入「{a['text']}」" if a.get("text") else ""
            what = f"{a['action']}「{name or (a.get('x'), a.get('y'))}」{typed}"
            result = got.get("error") or ("画面有变化" if got.get("changed") else "画面没有变化")
            history.append(f"{n}. {what} → {result}")
    finally:
        ui.close()
    last = sorted(d.glob("*.png"))[-1]
    steps = "\n".join(
        f"{r['step']}. 看到：{r['saw']}｜困惑：{r['confused'] or '无'}｜{r['action']}「{r['target_text']}」{'输入「' + r['text'] + '」' if r.get('text') else ''}"
        f"｜{'' if r.get('changed') is None else ('有变化' if r['changed'] else '没有变化')}{r.get('error') or ''}"
        for r in log
    )
    verdict = model.ask(
        f"""你是产品可用性评审。一名新用户做了这个任务：{goal}
做成的标准：{want}
附图依次是第一步的画面和最后的画面。操作记录：
{steps}

只按画面判断做没做成，不要相信用户自己说的「做完了」。再列出用户卡住的地方（最多 5 处，引用界面原文），
分清是产品的问题，还是这名用户自己点错（kind 填「模型自己点错」）。没有卡住就给空列表。用中文。""",
        JUDGE_SCHEMA,
        "medium",
        [d / "01.png", last],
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


def report(out: Path, target: str, rows: list[dict], model: Model) -> str:
    ok = sum(1 for r in rows if r.get("verdict", {}).get("completed"))
    bad = [r for r in rows if "failure" in r]
    total = f"做成 {ok} / 没做成 {len(rows) - ok - len(bad)} / 没跑起来 {len(bad)}；{model.model} 调用 {model.calls} 次，{model.tokens} token"
    if model.cost is not None:
        total += f"，约 ${model.cost:.2f}"
    md = [f"# AI 新用户试用 {time.strftime('%Y-%m-%d %H:%M')}", "", target, "", total, ""]
    if hasattr(os, "getloadavg") and (load := os.getloadavg()[2]) > 4 * (os.cpu_count() or 1):
        md += [
            f"注意：这台机器当时很忙（15 分钟平均负载 {load:.0f}），等待与超时类的卡点先别当产品问题。",
            "",
        ]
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


def keep_worker_logs(work: Path, dest: Path) -> None:
    """渲染进程自己的日志在隔离目录里，随任务一起删；「没画出来」的原因只写在那里，所以先留一份。"""
    parts = [
        f"== {p.parent.name}\n{p.read_text(encoding='utf-8', errors='replace')[-8000:]}"
        for p in sorted((work / "data").rglob("worker.log"))
    ]
    if parts:
        dest.write_text("\n\n".join(parts), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AI 扮演新用户试用（观察，不是门禁）")
    ap.add_argument("app", nargs="?", help="打好的包；与 --source 二选一")
    ap.add_argument("--source", action="store_true")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--source-root", default=None, help="--source 时改跑另一份检出")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--max-steps", type=int, default=25)
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--first-run", action="store_true", help="不跳过新手引导")
    args = ap.parse_args(argv)
    ids = [t for t in args.tasks.split(",") if t]
    if unknown := [t for t in ids if t not in TASKS]:
        ap.error(f"不认识的任务 {unknown}；可选 {list(TASKS)}")
    if not shutil.which("node"):
        ap.error("需要 node")
    cmd, extra, target = bw.resolve_backend(args.app, args.source, args.python, args.source_root)
    out = Path(args.out).resolve()
    (out / "shots").mkdir(parents=True)
    _load_seed()
    model = Model(args.model)
    gen = bw._load_generate()
    rows: list[dict] = []
    for tid in ids:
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
                run_task(tid, model, backend.base, out, args.max_steps, args.effort, args.first_run)
            )
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            rows.append({"id": tid, "failure": str(e)[:500]})
        finally:
            if backend is not None:
                backend.stop()
                shutil.copyfile(backend.log_path, out / f"{tid}-backend.log")
                keep_worker_logs(work, out / f"{tid}-worker.log")
            shutil.rmtree(work, ignore_errors=True)
        r = rows[-1]
        print(
            f"[{'没跑起来' if 'failure' in r else '做成' if r['verdict']['completed'] else '没做成'}] {tid} — {(r.get('failure') or r['verdict']['why'])[:200]}",
            flush=True,
        )
    print(report(out, target, rows, model))
    return 1 if all("failure" in r for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
