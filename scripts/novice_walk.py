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
        # 原来用 missing_pkg_scipy：夜跑机器的系统 Python 带 scipy，产品静默改用它就出图，缺包那条路一晚都没走到（12-12～12-14 四晚）
        "有一个脚本 missing_pkg_repairable.py 是师兄留给你的。请把它画的图显示出来；如果显示不了，弄清楚为什么、该怎么办。",
        "图显示出来了；或者界面明确说了缺什么，并且用户已经走到能修复它的那一步。",
    ),
    "data-elsewhere": (
        "analysis 文件夹里的 plot_growth.py 会读同一个文件夹里的生长曲线数据。请把它画的图显示出来。",
        "画面上有一张生长曲线图（横轴时间、纵轴 OD600，能看到数据点）。",
    ),
    "write-then-read": (
        "fit_decay_cached.py 会先把拟合结果存下来再读回来画图。请把它画的图显示出来；如果显示不了，弄清楚为什么、该怎么办。",
        "图显示出来了；或者界面明确说了为什么画不出来，并且用户已经走到能让它画出来的那一步。",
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

#: 只在对应任务里额外放进项目的样例（失败路径；ADR 0239 P0）。不进共享样例包 `build_kit`：其余任务与交付前走查数到的脚本数不能变，
#: 否则前后几晚没法比。每个都在真后端上核过走到哪条路（浏览器模式，`_desktop_initiated()` 恒假）：
#:   data-elsewhere  脚本用相对 glob 找同目录数据 → 首开就问运行目录（`workdir_confirmation_required`）
#:   write-then-read 写进项目的缓存再 `getsize` → 覆盖层够不着的探测 → `safe_file_operation_blocked`；浏览器来源不回退（`not_desktop_initiated`）
_GROWTH = """\"\"\"生长曲线：读同一文件夹里的 csv。\"\"\"
import csv
import glob

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

rows = []
for name in sorted(glob.glob("*.csv")):
    with open(name, newline="", encoding="utf-8") as fh:
        rows += [(float(r["hour"]), float(r["od600"])) for r in csv.DictReader(fh)]
fig, ax = plt.subplots(figsize=(4, 3))
ax.plot([r[0] for r in rows], [r[1] for r in rows], "o-")
ax.set_xlabel("Time (h)")
ax.set_ylabel("OD600")
fig.savefig("growth_curve.pdf")
"""
_FIT = """\"\"\"指数衰减拟合：先把参数存进脚本旁的缓存，再读回来画。\"\"\"
import json
import os
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

cache = Path(__file__).resolve().parent / "fit_cache.json"
x = np.linspace(0, 10, 40)
y = 2.0 * np.exp(-x / 3.0)
cache.write_text(json.dumps({"tau": 3.0, "a": 2.0}), encoding="utf-8")
if os.path.getsize(cache) > 0:
    p = json.loads(cache.read_text(encoding="utf-8"))
fig, ax = plt.subplots(figsize=(4, 3))
ax.plot(x, y, ".")
ax.plot(x, p["a"] * np.exp(-x / p["tau"]), "-")
ax.set_xlabel("Time (s)")
ax.set_ylabel("Signal")
fig.savefig(cache.with_name("fit_decay.pdf"))
"""
TASK_FILES: dict[str, dict[str, str]] = {
    "data-elsewhere": {
        "analysis/plot_growth.py": _GROWTH,
        "analysis/growth_od600.csv": "hour,od600\n"
        + "".join(f"{h},{0.05 * 1.6 ** (h / 2):.3f}\n" for h in range(13)),
    },
    "write-then-read": {"fit_decay_cached.py": _FIT},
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
    t0_epoch = time.time()
    net: list[dict] = []
    attempts: list[dict] = []
    ended = "步数用完"
    try:
        for n in range(1, max_steps + 1):
            shot = d / f"{n:02d}.png"
            seen = ui(cmd="observe", shot=str(shot))
            if seen.get("error"):
                raise RuntimeError(seen["error"])
            m = seen.get("machine") or {}
            net += m.get("net") or []
            attempts = m.get("attempts") or attempts
            t_seen = round(time.monotonic() - t0, 1)
            a = model.ask(step_prompt(goal, seen, history), STEP_SCHEMA, effort, [shot])
            name = next((c["text"] for c in seen["controls"] if c["id"] == a.get("target")), "")
            rec = {
                "step": n,
                "t": t_seen,
                **a,
                "target_text": name,
                "page_errors": seen["errors"],
                "dialogs": m.get("dialogs") or [],
                "prep": m.get("prep") or [],
                "native_fallback": bool(m.get("native_fallback")),
            }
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
        if ended == "步数用完":
            # 最后一步的动作也会触发请求与执行；不再看一眼就关浏览器，这些机器记录就丢了（画面也留给评审）
            seen = ui(cmd="observe", shot=str(d / f"{max_steps + 1:02d}.png"))
            m = seen.get("machine") or {}
            net += m.get("net") or []
            attempts = m.get("attempts") or attempts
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
        "metrics": metrics(t0_epoch, net, attempts, log),
        "log": log,
    }


#: 「出了一张图」的三条路：脚本图重画（``/api/engine/render``）、准备会话跑完后取运行时图（``GET /api/runtime/preview``，
#: 「添加所选图」那条路不经过 render）、数据出图的候选缩略图（``GET …/thumbnail/:id``，不含 ``/facts``）
_FIGURE_PATHS = {
    ("POST", "/api/engine/render"): "render",
    ("GET", "/api/runtime/preview"): "runtime",
    ("GET", "/api/ai/data-figure/thumbnail/:id"): "data_figure",
}


def _figure_source(n: dict) -> str | None:
    return _FIGURE_PATHS.get((n.get("method"), n.get("path")))


def metrics(t0_epoch: float, net: list[dict], attempts: list[dict], log: list[dict]) -> dict:
    """机器记的数（ADR 0239 P0），报警只看这些：模型的点击数会被它自己点错放大，不作数。

    * ``render_ok`` / ``render_failed`` / ``figure_via``：出图请求的成败与走的哪条路（见 ``_FIGURE_PATHS``）；
    * ``first_figure_s``：任务开始到第一次渲染成功（含模型思考时间，所以只和自己前几晚比）；
    * ``run_to_figure_s``：第一次渲染成功之前**最后一次**认领准备动作（点了运行 / 作答）到这次出图——中间被问、被拦时模型的思考与操作
      都在那次动作之前，所以不算进来，最接近用户点下最后一下之后的等待；
    * ``executions`` / ``native`` / ``fallbacks``：准备会话账本里的真实执行尝试、其中原样运行几次、执行语义换了几次；
    * ``dialogs``：先后出现过的对话框标题（同一个连着出现只算一次）。
    """
    shown = [n for n in net if _figure_source(n)]
    ok = [n["t"] / 1000 for n in shown if n["status"] < 400]
    acts = [
        n["t"] / 1000
        for n in net
        if n["method"] == "POST" and n["path"].endswith("/actions") and n["status"] < 400
    ]
    first = min(ok) if ok else None
    before = [t for t in acts if first is not None and t <= first]
    dialogs: list[str] = []
    for r in log:
        for d in r.get("dialogs") or []:
            if d and (not dialogs or dialogs[-1] != d):
                dialogs.append(d)
    return {
        "first_figure_s": None if first is None else round(first - t0_epoch, 1),
        "run_to_figure_s": round(first - max(before), 1) if before else None,
        "render_ok": len(ok),
        "render_failed": sum(1 for n in shown if n["status"] >= 400),
        "figure_via": sorted({_figure_source(n) for n in shown if n["status"] < 400}),
        "prep_actions": len(acts),
        "executions": len(attempts),
        "native": sum(1 for a in attempts if a.get("profile") == "native"),
        "fallbacks": sum(1 for a in attempts if "profile" in (a.get("changed") or [])),
        "blocked_codes": sorted({a["code"] for a in attempts if a.get("code")}),
        "native_fallback_shown": any(r.get("native_fallback") for r in log),
        "dialogs": dialogs,
    }


#: 变差的判据：执行次数 / 回退次数变多，或从点运行到出图慢了一倍以上且多出 10 秒（短任务的抖动不算）
def _worse(cur: dict, prev: dict) -> list[str]:
    out = []
    for k, label in (("executions", "脚本执行次数"), ("fallbacks", "回退次数")):
        if (cur.get(k) or 0) > (prev.get(k) or 0):
            out.append(f"{label} {prev.get(k) or 0}→{cur.get(k) or 0}")
    a, b = prev.get("run_to_figure_s"), cur.get("run_to_figure_s")
    if a is not None and b is not None and b > 2 * a and b - a > 10:
        out.append(f"点运行到出图 {a}s→{b}s")
    if a is not None and b is None and prev.get("render_ok"):
        out.append("上一晚出过图，这一晚没出")
    return out


def previous_nights(out: Path, n: int = 2) -> list[dict]:
    """同一父目录下、名字排在这一晚之前的最近 n 晚的 results.json（按任务 id 索引）；读不出的跳过。"""
    nights = []
    for d in sorted(
        (p for p in out.parent.iterdir() if p.is_dir() and p.name < out.name), reverse=True
    ):
        try:
            rows = json.loads((d / "results.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        nights.append({r["id"]: r.get("metrics") or {} for r in rows if "id" in r})
        if len(nights) == n:
            break
    return nights


def regressions(rows: list[dict], nights: list[dict]) -> list[str]:
    """连续两晚变差才报（这一晚比上一晚差，上一晚也比再上一晚差）；单晚变差只在逐任务行里写。"""
    if len(nights) < 2:
        return []
    out = []
    for r in rows:
        cur, p1, p2 = r.get("metrics"), nights[0].get(r["id"]), nights[1].get(r["id"])
        if cur and p1 and p2 and (w := _worse(cur, p1)) and _worse(p1, p2):
            out.append(f"{r['id']}：{'；'.join(w)}")
    return out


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
    nights = previous_nights(out)
    md += [f"⚠ 连续两晚变差 {x}" for x in regressions(rows, nights)]
    md += [
        "夜跑是浏览器模式：安全运行被拦后不会像桌面窗口那样静默改用原样运行（ADR 0127）；修 R 与 AI 修复两条路不在夜跑里（产品不连 AI）。",
        "",
    ]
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
        if mt := r.get("metrics"):
            md.append(
                f"- 机器计数：首图 {mt['first_figure_s'] if mt['first_figure_s'] is not None else '—'} 秒"
                f"（点运行到出图 {mt['run_to_figure_s'] if mt['run_to_figure_s'] is not None else '—'} 秒）；"
                f"脚本执行 {mt['executions']} 次（原样运行 {mt['native']}、换执行语义 {mt['fallbacks']}）；"
                f"准备动作 {mt['prep_actions']} 次；渲染成功 {mt['render_ok']} / 失败 {mt['render_failed']}"
                + (f"；拦下 {', '.join(mt['blocked_codes'])}" if mt["blocked_codes"] else "")
            )
            if mt["dialogs"]:
                md.append(f"- 出现过的对话框：{' → '.join(mt['dialogs'])}")
            if nights and (prev := nights[0].get(r["id"])) and (w := _worse(mt, prev)):
                md.append(f"- 比上一晚差：{'；'.join(w)}")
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


#: 导出留存单个文件的上限；超过的只记名字与大小，不复制
EXPORT_KEEP_MAX = 20 * 1024 * 1024


def snapshot_files(project: Path) -> set[str]:
    """任务开始前项目里已有的文件（相对路径）；之后新出现的才算这个任务产出的。"""
    return {p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()}


def keep_exports(project: Path, before: set[str], dest: Path) -> list[dict]:
    """把任务期间新写进项目、路径里带 ``export`` 目录的文件（导出的 PDF / PNG / 报告）留到运行目录。

    隔离环境随任务一起删，导出文件只在里面；不留的话「导出是否完整」之后没有任何东西可核。只留存，不参与判定。
    返回写进 results.json 的 ``artifacts``：``path`` 相对运行目录，超限的没有 ``path``（旧报告没有这个键）。
    """
    kept: list[dict] = []
    for p in sorted(project.rglob("*")):
        rel = p.relative_to(project)
        if not p.is_file() or rel.as_posix() in before or "export" not in rel.parts[:-1]:
            continue
        row: dict = {"name": p.name, "size": p.stat().st_size}
        if row["size"] <= EXPORT_KEEP_MAX:
            dest.mkdir(parents=True, exist_ok=True)
            target = dest / p.name
            n = 1
            while target.exists():  # 同名（例如两次导出）不互相覆盖
                n += 1
                target = dest / f"{p.stem}-{n}{p.suffix}"
            shutil.copyfile(p, target)
            row["path"] = f"{dest.parent.name}/{dest.name}/{target.name}"
        kept.append(row)
    return kept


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
        before: set[str] = set()
        try:
            (work / "project").mkdir()
            gen.build_kit(work / "project")
            for rel, text in TASK_FILES.get(tid, {}).items():
                (work / "project" / rel).parent.mkdir(parents=True, exist_ok=True)
                (work / "project" / rel).write_text(text, encoding="utf-8")
            (work / "bin").mkdir()
            backend = bw.Backend(
                cmd, extra, work, work / "project", bw.free_port(), work / "bin", real_auth=True
            )
            backend.wait_ready()
            before = snapshot_files(work / "project")
            rows.append(
                run_task(
                    tid,
                    model,
                    backend.launch_url or backend.base,
                    out,
                    args.max_steps,
                    args.effort,
                    args.first_run,
                )
            )
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            rows.append({"id": tid, "failure": str(e)[:500]})
        finally:
            # 导出文件在隔离环境里，随它一起删之前先留一份（只留存、不参与判定）；失败的任务也留
            if rows and rows[-1].get("id") == tid and (work / "project").is_dir():
                with contextlib.suppress(OSError):
                    # 空列表也写：有这个键 = 这一晚是带留存的格式，监督（scripts/qa/health.py）才能分清「没导出」与「旧格式」
                    rows[-1]["artifacts"] = keep_exports(
                        work / "project", before, out / "exports" / tid
                    )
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
