"""评测集（ADR 0223）的**真模型**试跑：`opencode run --standalone` + Tavotto MCP（排版工具），每题一个临时项目，读最终排版评分。

    TAVOTTO_FONTS_DIR=<批准字体目录> PYTHON=<带 matplotlib / numpy 的解释器> EVAL_RESULTS=results/<日期-标签> \\
    python scripts/eval/harness/hx_agent.py run [--only 题号[,题号…]] [--type A|B|C] [--timeout 600]
    python scripts/eval/harness/hx_agent.py list-tools      # 起一次 MCP，列出模型此刻看得到的 tavotto_* 工具
    python scripts/eval/harness/hx_agent.py probe-image     # 看图探测：模型经 opencode 收不收得到 render 回的图
    python scripts/eval/harness/hx_agent.py rescore         # 不重跑模型：用已存的日志 + 临时项目重新评分
    python scripts/eval/harness/hx_agent.py sheet [--out 图.png]   # 总览拼图（每题最终图；B 题参考图 | 成品）

纪律（沿用 `scripts/eval/vector_edit`）：
* 凭据走 opencode 自己的登录（`opencode auth`），这里**不读任何密钥**，进程环境里的相关变量名一律摘掉；
* agent 的 shell / 文件编辑 / 联网权限全关，只能走 Tavotto MCP（否则直接改 JSON，测不到工具面）；
* 独立进程组、不给 stdin、超时只结束自己起的进程组；
* opencode 退出码为 0 也要查 `Error:`；出现 usage limit / go-limit 立即停；
* 每行结果标 `simulated: false`、模型 id、被测 Tavotto 提交号。

**评分桥接**（`hx_run.score` 吃的是条目批，真模型留下的是排版）：
* 对象（审计 / 轮廓 IoU / 图元占比 / 易编辑的对象类指标）取最终排版 `layoutannotate.open_layout` 里相对初始画布新增的对象；
* 条目批（组成 F1 / 易编辑的锚点占比 / 参数扰动）取轨迹里**实际应用**的那次 `add` 的 items——**只有恰好一次成功应用、且那次补丁是单个 `add`** 时才有；
  多次 add、或用 set / move 等改过，依赖条目批的指标一律记 `not_applicable`，不编数。

**C 类（改参数）**：起点先落进临时项目的排版（`hx_run.make_edit_project`），起点画布与「条目名 → 对象 id」存 `runs/<run_id>/start.json`；
跑完从最终排版对象判（`hx_edit.judge`），不看模型用了哪些工具、几次。每行另有 `success` 与 `failure`（失败归因，`hx_edit.classify`），失败计入分母。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TREE = Path(os.environ.get("EVAL_TREE") or ROOT).resolve()  # 被测的 Tavotto 源码树
sys.path.insert(0, str(TREE / "src"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "vector_edit"))
RESULTS = Path(os.environ.get("EVAL_RESULTS") or (HERE / "results"))
#: 只放**临时**的东西（agent 的 data / config / home、MCP 启动脚本）；证据产物（agent.log + 最终项目）在 `RESULTS/runs/<run_id>/`，不放 /tmp
RUNS = Path(os.environ.get("EVAL_RUNS", "/tmp/tavotto-hx-agent-runs"))
SCRATCH = Path(os.environ.get("EVAL_SCRATCH", "/tmp/tavotto-hx-agent-scratch"))
PYTHON = os.environ.get("PYTHON") or sys.executable
MODEL = os.environ.get("EVAL_MODEL", "opencode-go/deepseek-v4.1-flash")
LAYOUT = "排版"
CANVAS_ID = "c_main0001"

import hx_common as C  # noqa: E402
import hx_edit as E  # noqa: E402
import hx_run as R  # noqa: E402
import hx_score as S  # noqa: E402
from opencode_runner import run_agent  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

PERMISSION = {
    "edit": "deny",
    "bash": "deny",
    "shell": "deny",
    "execute": "deny",
    "webfetch": "deny",
    "websearch": "deny",
    "external_directory": "deny",
    "opencode_session_move": "deny",
    "task": "deny",
}


def _forms(p: Path) -> list[str]:
    """一个本机目录的各种写法（原样、解析符号链接后——macOS 的 /tmp 是 /private/tmp——、正斜杠写法），长的在前；JSON 文本里还要再加转义过的一份（Windows 的反斜杠）。"""
    raw = {str(p), str(p.resolve()), p.as_posix(), p.resolve().as_posix()}
    raw |= {json.dumps(x, ensure_ascii=False)[1:-1] for x in list(raw)}
    return sorted(raw, key=len, reverse=True)


def scrub(text: str) -> str:
    """入库前把本机绝对路径换成占位符：被测仓库根 → `<TREE>`、暂存目录 → `<SCRATCH>`（先换长的、再换短的；幂等）。"""
    for name, root in (("<SCRATCH>", SCRATCH), ("<TREE>", TREE)):
        for form in _forms(root):
            text = text.replace(form, name)
    return text


def unscrub(text: str) -> str:
    """读回时把占位符还原成**当前机器**上的路径（按 JSON 文本转义，所以只用于 JSON / 日志文本）。"""
    for name, root in (("<SCRATCH>", SCRATCH), ("<TREE>", TREE)):
        text = text.replace(name, json.dumps(str(root), ensure_ascii=False)[1:-1])
    return text


def _scrub_leaf(s: str) -> str:
    return scrub(s)


def _unscrub_leaf(s: str) -> str:
    """还原一个字符串叶子：它本身是 JSON 文本（`{…}` / `[…]`，如 trajectory 的 `args`）时占位符还原成转义过一层的写法，否则原样路径。"""
    as_json = s.lstrip().startswith(("{", "["))
    for name, root in (("<SCRATCH>", SCRATCH), ("<TREE>", TREE)):
        s = s.replace(
            name, json.dumps(str(root), ensure_ascii=False)[1:-1] if as_json else str(root)
        )
    return s


def _walk(o, leaf):
    """在**结构**上换：dict / list 逐层递归，只改字符串叶子。不靠整行文本匹配——Windows 路径里的反斜杠在「JSON 字符串再被整行序列化」时转义两层，文本匹配会漏。"""
    if isinstance(o, dict):
        return {k: _walk(v, leaf) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk(v, leaf) for v in o]
    return leaf(o) if isinstance(o, str) else o


def scrub_obj(o):
    return _walk(o, _scrub_leaf)


def unscrub_obj(o):
    return _walk(o, _unscrub_leaf)


def _map_log(text: str, obj_fn, text_fn) -> str:
    """事件日志逐行处理：是 JSON 的走结构替换再序列化回去，不是的（`Error:` 行等）走文本替换。"""
    out = []
    for line in text.split("\n"):
        try:
            out.append(json.dumps(obj_fn(json.loads(line)), ensure_ascii=False))
        except ValueError:
            out.append(text_fn(line))
    return "\n".join(out)


def scrub_log(text: str) -> str:
    return _map_log(text, scrub_obj, scrub)


def unscrub_log(text: str) -> str:
    return _map_log(text, unscrub_obj, _unscrub_leaf)


def read_rows(path: Path) -> list[dict]:
    return [
        unscrub_obj(json.loads(x))
        for x in path.read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]


def write_rows(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(scrub_obj(r), ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )


READ_TOOLS = ("read", "list", "glob", "grep")


def permission_for(project: Path) -> dict:
    """agent 的权限：写 / 命令 / 联网全拒，项目目录之外一律拒（`external_directory: deny`，实测 `read` / `grep` / `glob` 读项目外的绝对路径都被拒）。
    这一条只在项目目录**不在 git 工作树里**时才拦：opencode 把 git 根当边界，项目在仓库里就等于整个仓库可读（r2 的污染）；
    所以项目目录必须放在仓库之外（`scratch_project_dir`）。不再给 `read` 另写路径规则：实测 opencode 拿相对路径去匹配，绝对路径的放行规则反而把项目内的读也拒了。"""
    return dict(PERMISSION)


def scratch_project_dir(run_id: str) -> Path:
    """agent 运行时的项目目录：**必须在被测仓库之外**（`SCRATCH` 默认在 /tmp）。跑完整个复制进 `RESULTS/runs/<run_id>/project`。"""
    p = SCRATCH / "_projects" / run_id / "project"
    for root in (TREE, ROOT):
        if p.resolve().is_relative_to(root.resolve()):
            raise SystemExit(
                f"EVAL_SCRATCH 不能在被测仓库里（{root}）：agent 会顺着路径读到源码和评测答案"
            )
    return p


_PROJECT_RE = re.compile(r'"project_path"\s*:\s*"((?:[^"\\]|\\.)+)"')
_PATH_RE = re.compile(r'"(?:path|filePath|file_path)"\s*:\s*"((?:[^"\\]|\\.)*)"')
_WIN_ABS = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _unjson(s: str) -> str:
    """参数 JSON 里抠出来的字符串还带着转义（Windows 路径的反斜杠是 `\\\\`）：还原成真实路径。"""
    try:
        return json.loads(f'"{s}"')
    except ValueError:
        return s


def _is_abs(p: str) -> bool:
    """绝对路径：POSIX 的 `/…` 或 Windows 的 `D:\\…` / `\\\\主机\\…`——日志里是哪种写法由运行它的平台决定，不能用本机的 `os.path.isabs`。"""
    return p.startswith("/") or bool(_WIN_ABS.match(p))


def _pure(p: str) -> PurePath:
    return PureWindowsPath(p) if _WIN_ABS.match(p) else PurePosixPath(p)


def _outside(p: str, root: str) -> bool:
    """`p` 是不是绝对路径且不在 `root` 之下（纯字符串路径比较、不碰磁盘：日志可能来自别的平台；Windows 写法不分大小写、不分斜杠方向）。
    两边写法不是同一种（Windows 项目里出现 POSIX 路径，或反过来）按「在外面」算。"""
    if not _is_abs(p):
        return False
    a, b = _pure(p), _pure(root)
    return type(a) is not type(b) or not a.is_relative_to(b)


def outside_project_reads(traj: list[dict]) -> list[dict]:
    """轨迹里 `read` / `list` / `glob` / `grep` 碰到项目目录之外的调用（参数里的绝对路径，或结果里列出的绝对路径）。"""
    project = next(
        (_unjson(m.group(1)) for r in traj if (m := _PROJECT_RE.search(r.get("args", "")))), None
    )
    if project is None:
        return []
    hits = []
    for r in traj:
        if (
            r["tool"] not in READ_TOOLS
            or r.get("error")
            or r.get("status") not in (None, "completed")
        ):
            continue  # 被拦下的读（权限拒绝 / 出错）没读到东西，不算污染
        paths = [_unjson(x) for x in _PATH_RE.findall(r.get("args", ""))]
        listed = [
            x.rstrip(":") for x in (r.get("result") or "").splitlines() if _is_abs(x.rstrip(":"))
        ]
        if any(_outside(p, project) for p in paths) or (
            not any(_is_abs(p) for p in paths) and any(_outside(p, project) for p in listed)
        ):
            hits.append({"tool": r["tool"], "args": r.get("args", "")[:160]})
    return hits


def mark_contamination(rec: dict) -> dict:
    hits = outside_project_reads(rec.get("trajectory") or [])
    if hits:
        rec["contaminated"] = True
        rec["contamination"] = (
            f"agent 读过项目目录之外的仓库文件（{len(hits)} 次：{'、'.join(sorted({h['tool'] for h in hits}))}）；"
            "运行时项目目录在仓库工作树内。步数 / tokens / 成败不能与项目在仓库之外的运行比。"
        )
    return rec


#: 提示词版本：改了就加一（结果行里记着，不同版本的数不能混着比）
PROMPT_REV = 1
PROMPT = """{instruction}

这是一个 Tavotto 项目：目录 {project}（就是当前目录），排版名「{layout}」（第 1 页，画布 id {canvas}）。请在 Tavotto 里完成（只用免费功能：示意图框 / 形状 / 文字 / 箭头，没有高级版图元），做完回复 DONE。"""

LIMIT_RE = re.compile(
    r"usage limit|go[- ]?limit|rate[- ]?limit|quota|insufficient (balance|credit)|\b429\b", re.I
)


def detect_limit(text: str) -> bool:
    """额度 / 限流：**只看 opencode 的错误事件与 `Error:` 行**（token 数字、正文、模型自己的话里出现「429」「quota」不算——
    第一版整份日志直接搜 `\\b429\\b`，误中了 `"reasoning":429` 这个 token 计数，把 A-s02 判成了 LIMIT）。"""
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            if "Error:" in line and LIMIT_RE.search(line):
                return True
            continue
        if ev.get("type") == "error" and LIMIT_RE.search(json.dumps(ev, ensure_ascii=False)):
            return True
    return False


PROMPT_B = """{instruction}

这是一个 Tavotto 项目：目录 {project}（就是当前目录），排版名「{layout}」（第 1 页，画布 id {canvas}）。参考图文件：{png}（请先用 tavotto_reference（mode=attach）附上它再复刻）。请在 Tavotto 里完成（只用免费功能：示意图框 / 形状 / 文字 / 箭头，没有高级版图元），做完回复 DONE。"""


PROMPT_C = """{instruction}

这是一个 Tavotto 项目：目录 {project}（就是当前目录），排版名「{layout}」（第 1 页，画布 id {canvas}）。排版里已经有一张画好的示意图：请在原图上修改，不要整张重画，没提到的内容保持原样。请在 Tavotto 里完成（只用免费功能：示意图框 / 形状 / 文字 / 箭头，没有高级版图元），做完回复 DONE。"""


def commit_id() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(TREE), "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            text=True,
            timeout=20,
        )  # noqa: S603, S607
        dirty = subprocess.run(
            ["git", "-C", str(TREE), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=20,
        )  # noqa: S603, S607
        return out.stdout.strip() + ("+dirty" if dirty.stdout.strip() else "")
    except Exception:  # noqa: BLE001
        return "unknown"


def load_corpus() -> dict:
    return json.loads((HERE / "corpus.json").read_text(encoding="utf-8"))


def new_run_id(task_id: str) -> str:
    """不可变的运行号：`<UTC 时间戳>-<题号>-r<第几次>`；同一题在这个结果目录里跑第几次由已有产物目录数出来。"""
    runs = RESULTS / "runs"
    n = len(list(runs.glob(f"*-{task_id}-r*"))) if runs.is_dir() else 0
    return f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{task_id}-r{n + 1}"


def artifacts_of(rec: dict) -> Path:
    """这一行**自己的**产物目录（`RESULTS/runs/<run_id>/`）。行里没记 run_id / artifacts 就报错——不按题号去找「最新的」。"""
    rel, run_id = rec.get("artifacts"), rec.get("run_id")
    if not rel or not run_id:
        raise SystemExit(
            f"{rec.get('id')}: 这一行没有 run_id / artifacts，无法绑定到某一次运行的产物（不回退到按题号找）"
        )
    return RESULTS / rel


def make_project(corpus: dict, task: dict, dest: Path) -> tuple[Path, list[str]]:
    """项目：排版文件（画布 = 语料的画布；C 题另把起点那批条目落上去）。回（项目目录, 初始对象 id）。"""
    from tavotto.engine import atomicio

    shutil.rmtree(dest, ignore_errors=True)
    if task["type"] == "C":
        canvas, _names = R.make_edit_project(corpus, task, dest)
        return dest, [o["id"] for o in canvas["objects"]]
    store = dest / "tavottofile"
    store.mkdir(parents=True)
    canvas = copy.deepcopy(corpus["canvas"])
    if task["type"] == "B":  # 参考图复刻：参考图放进临时项目目录（结束整个目录删掉）
        ref = next(r for r in corpus["refs"] if r["id"] == task["ref"])
        shutil.copyfile(HERE / ref["png"], dest / "参考图.png")
    atomicio.write_json(
        store / f"{LAYOUT}.json",
        {
            "schema": 3,
            "project": {"id": "p_hxlive01", "name": "t"},
            "canvases": [{**canvas, "guides": []}],
            "activeCanvasId": canvas["id"],
            "createdAt": 0,
            "updatedAt": 0,
        },
        indent=1,
    )
    return dest, [o["id"] for o in canvas["objects"]]


def mcp_config(wrapper_dir: Path, project: Path, work: Path) -> str:
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    sh = wrapper_dir / "mcp.sh"
    env = {
        "TAVOTTO_MCP_ROOTS": str(project),
        "TAVOTTO_DATA_DIR": str(work / "data"),
        "TAVOTTO_CONFIG_DIR": str(work / "config"),
        "HOME": str(work / "home"),
        "TAVOTTO_USER_ENV_DISCOVERY": "0",
        "PYTHONPATH": str(TREE / "src"),
        "TAVOTTO_FONTS_DIR": os.environ.get("TAVOTTO_FONTS_DIR", ""),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        "TAVOTTO_NO_TELEMETRY": "1",
    }
    lines = ["#!/bin/sh"] + [f"export {k}='{v}'" for k, v in env.items()]
    lines.append(f"exec '{PYTHON}' '{TREE / 'codex-plugin' / 'mcp' / 'server.py'}'")
    sh.write_text("\n".join(lines) + "\n")
    sh.chmod(0o755)
    return json.dumps(
        {
            "$schema": "https://opencode.ai/config.json",
            "permission": permission_for(project),
            "mcp": {"tavotto": {"type": "local", "command": ["/bin/sh", str(sh)], "enabled": True}},
        }
    )


def _trim(v, n: int) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + f"…(+{len(s) - n})"


def parse_events(text: str) -> dict:
    """`opencode --format json` 事件流 → 步数 / token / 工具轨迹 / 错误。`tavotto_*` 的参数与结果记（较）全。"""
    steps = tin = tout = tcache = 0
    traj: list[dict] = []
    errors: list[str] = []
    last_text = ""
    image_events = 0
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            if "Error:" in line:
                errors.append(line[:300])
            continue
        part = ev.get("part") or {}
        if ev.get("type") == "step_finish":
            steps += 1
            tk = part.get("tokens") or {}
            tin += tk.get("input", 0)
            tcache += (tk.get("cache") or {}).get("read", 0)
            tout += tk.get("output", 0) + tk.get("reasoning", 0)
        if part.get("type") == "text" and part.get("text"):
            last_text = part["text"]
        if part.get("type") == "tool":
            st = part.get("state") or {}
            name = part.get("tool", "?")
            out = st.get("output")
            outs = (
                out
                if isinstance(out, str)
                else (json.dumps(out, ensure_ascii=False) if out is not None else "")
            )
            atts = st.get("attachments") or (st.get("metadata") or {}).get("attachments") or []
            if atts or '"type":"image"' in outs.replace(" ", "") or "image/png" in outs:
                image_events += 1
            traj.append(
                {
                    "tool": name,
                    "args": _trim(st.get("input") or {}, 8000 if "tavotto" in name else 200),
                    "status": st.get("status"),
                    "result": _trim(outs, 1500 if "tavotto" in name else 200),
                    "attachments": len(atts) if isinstance(atts, list) else 1,
                    "error": bool(
                        st.get("status") == "error"
                        or re.search(r'"isError"\s*:\s*true|"ok"\s*:\s*false', outs)
                    ),
                }
            )
        if ev.get("type") == "error":
            errors.append(_trim(ev, 300))
    return {
        "steps": steps,
        "tokens_in": tin,
        "tokens_out": tout,
        "tokens_cache_read": tcache,
        "trajectory": traj,
        "agent_errors": errors[:5],
        "final_text": _trim(last_text, 400),
        "tool_image_events": image_events,
    }


def run_opencode(cwd: Path, prompt: str, timeout: int, config: str, log: Path) -> dict:
    env = {
        **os.environ,
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "PWD": str(cwd),
        "OPENCODE_CONFIG_CONTENT": config,
        "PATH": f"{Path(PYTHON).parent}:{os.environ['PATH']}",
    }
    for v in (
        "OPENCODE_GO_API_KEY",
        "EVAL_A_API_KEY",
        "OPENCODE_API_KEY",
    ):  # harness 不碰密钥：登录由 opencode 自己管
        env.pop(v, None)
    argv = ["opencode", "run", "--standalone", "-m", MODEL, "--format", "json", prompt]
    timed_out, wall_s = run_agent(cwd, argv, env, timeout, log)
    text = log.read_text(encoding="utf-8", errors="replace")
    return {
        **parse_events(text),
        "wall_s": wall_s,
        "timed_out": timed_out,
        "limit_hit": detect_limit(text),
    }


# ---------------------------------------------------------------- 评分桥接


def _is_mode(row: dict, tool: str, mode: str) -> bool:
    """这一步调的是不是合并工具的某个 `mode`（ADR 0248 §二）；`<工具>_<mode>` 是合并前的旧名，旧轨迹里还有。"""
    if row["tool"].endswith(f"{tool}_{mode}"):
        return True
    return row["tool"].endswith(tool) and bool(
        re.search(rf'"mode"\s*:\s*"{mode}"', str(row["args"]))
    )


def _applied_batches(traj: list[dict]) -> list[dict]:
    """轨迹里**真写进去**的应用：`edit_apply` / `annotate_apply`，结果里 `written: true`。"""
    out = []
    for row in traj:
        if (
            _is_mode(row, "tavotto_layout_edit", "apply")
            or _is_mode(row, "tavotto_layout_annotate", "apply")
        ) and (
            re.search(r'"written"\\?\s*:\s*true', row["result"])
            # 结果文本被截到 1500 字，`written` 可能落在截断之后：成功回包的开头是「已改「…」」/「已加进「…」」，失败是「没有写入」
            or re.match(r"已(改|加进)「", row["result"])
        ):
            try:
                args = json.loads(row["args"])
            except ValueError:
                args = None  # 参数被截断：认不出，保守按 not_applicable
            out.append({"tool": row["tool"], "args": args})
    return out


def single_add_items(batches: list[dict]) -> tuple[list[dict] | None, str]:
    """恰好一次成功应用、且是单个 `add`（或标注 apply 的 items）→ 条目批；否则 None + 原因。"""
    if len(batches) != 1:
        return None, f"applied_{len(batches)}_times"
    b = batches[0]
    a = b["args"]
    if not isinstance(a, dict):
        return None, "args_unreadable"
    if "items" in a and "ops" not in a:
        return (a["items"], "") if isinstance(a["items"], list) else (None, "items_not_list")
    ops = a.get("ops")
    if (
        isinstance(ops, list)
        and len(ops) == 1
        and isinstance(ops[0], dict)
        and ops[0].get("op") == "add"
        and isinstance(ops[0].get("items"), list)
    ):
        return ops[0]["items"], ""
    return None, "not_a_single_add"


def final_objects(project: Path) -> list[dict]:
    from tavotto.engine import layoutannotate as la

    return la.open_layout(project, LAYOUT).doc["canvases"][0]["objects"]


def score_live(
    corpus: dict,
    task: dict,
    items: list[dict] | None,
    why_no_items: str,
    objs: list[dict],
    applied: int,
) -> dict:
    import hx_render

    refs = {r["id"]: r for r in corpus["refs"]}
    ref = refs[task["ref"]]
    canvas = corpus["canvas"]
    truth = ref["items"]
    rec: dict = {
        "task": task["id"],
        "type": task["type"],
        "tier": task["tier"],
        "style": ref.get("style", "native"),
    }
    na = {"not_applicable": True, "why": why_no_items}
    rec["applied_batches"] = applied
    rec["new_objects"] = len(objs)
    rec["gate"] = {"ok": applied >= 1 and len(objs) > 0, "applied_batches": applied}
    if not rec["gate"]["ok"]:
        rec["success"] = False
        return rec
    foreign = ref.get("style") == "foreign"
    if items is None:
        rec["composition"] = na
        tgray = (
            S.png_gray(HERE / ref["png"])
            if foreign
            else S.objects_gray(
                C.propose(canvas, truth).get("objects") or [], canvas["page"], hx_render
            )
        )
    elif foreign:
        rec["composition"] = S.composition_expect(ref["expect"], items)
        tgray = S.png_gray(HERE / ref["png"])
    else:
        rec["composition"] = S.composition(truth, items)
        have = {o.get("id") for o in canvas["objects"]}
        t_objs = [
            o for o in (C.propose(canvas, truth).get("objects") or []) if o.get("id") not in have
        ]
        tgray = S.objects_gray(t_objs, canvas["page"], hx_render)
    if tgray is not None:
        rec["shape"] = S.shape_similarity(tgray, S.objects_gray(objs, canvas["page"], hx_render))
    else:
        rec["shape"] = na
    ed = S.editability(items or [], objs)
    refd = [
        o for o in objs if o.get("styleRefs")
    ]  # 样式变量引用（第 3 期 #2505 / #2520 已在 main）：按最终对象上的 styleRefs 统计
    ed["style_variable_refs"] = {
        "objects_with_refs": len(refd),
        "share": round(len(refd) / len(objs), 4) if objs else None,
        "ref_fields": sum(len(o["styleRefs"]) for o in refd),
    }
    if items is None:
        ed["anchoring"] = na  # 锚点占比吃条目批：没有单个 add 批就不报
    rec["editability"] = ed
    rec["audit"] = S.audit(objs, canvas["page"])
    rec["glyph_share"] = S.glyph_share(objs)
    rec["perturbation"] = na
    rec["success"] = not rec["audit"]["hard_fail"]
    return rec


# ---------------------------------------------------------------- 一题


def _layout_json_reads(traj: list[dict]) -> dict:
    """模型直接读项目里排版文件的次数（opencode 的 read 权限没关，和 vector_edit 的 B 组一致）：读 `排版.json` / 列目录 / glob。"""
    return {
        "read_layout_json": sum(r["tool"] == "read" and "排版.json" in r["args"] for r in traj),
        "read_directory": sum(r["tool"] == "read" and "排版.json" not in r["args"] for r in traj),
        "glob": sum(r["tool"] == "glob" for r in traj),
    }


def _reference_flow(traj: list[dict]) -> dict:
    renders = [r for r in traj if r["tool"].endswith("tavotto_layout_render")]

    def n(mode: str) -> int:
        return sum(_is_mode(r, "tavotto_reference", mode) for r in traj)

    return {
        "attach": n("attach"),
        "outline": n("outline"),
        "finish": n("finish"),
        "renders": len(renders),
        # with_reference 缺省开：附过参考图时 render 回包带「对照图」；显式关掉才没有
        "renders_with_reference_off": sum(
            bool(re.search(r'"with_reference"\s*:\s*false', r["args"])) for r in renders
        ),
        "renders_that_returned_reference_sheet": sum(
            "reference_sheet" in r["result"] or "对照图" in r["result"] for r in renders
        ),
    }


def edit_start(corpus: dict, task: dict, project: Path) -> dict:
    """C 题的起点存档：对象取**项目里已落盘的那份**。重铺一遍只有对象 id 相同，分组 id 是随机的，
    拿它当起点比，什么都没做也会算成「写过」。"""
    canvas, names = E.land(corpus, task)
    return {"canvas": {**canvas, "objects": final_objects(project)}, "names": names}


def score_edit(corpus: dict, task: dict, start: dict, final: list[dict], applied: int) -> dict:
    """C 题：从最终排版对象判。`start` = `{"canvas", "names"}`（本次运行落下的起点）。"""
    canvas = start["canvas"]
    got = E.judge(task, canvas, start["names"], E.start_items(corpus, task), final)
    hard = R._new_hard_fails(canvas, final)  # noqa: SLF001
    return {
        "task": task["id"],
        "type": "C",
        "tier": task["tier"],
        "applied_batches": applied,
        "gate": {"ok": final != canvas["objects"], "applied_batches": applied},
        "checks": got["checks"],
        "rebuilt": got["rebuilt"],
        "audit": {"hard_fail": hard},
        "success": got["ok"] and not hard,
    }


def settle(rec: dict) -> dict:
    """一行的最终成败与归因（`success` / `failure`）。没判到分（额度 / 基础设施）的也是失败、计入分母。"""
    sc = rec.get("score") or {}
    ran_clean = rec.get("status") not in ("LIMIT", "INFRA_ERROR", "AGENT_ERROR")
    rec["success"] = bool(sc.get("success")) and ran_clean
    checks = list(sc.get("checks") or [])
    wrote = bool((sc.get("gate") or {}).get("ok"))
    if sc and not wrote and not checks:  # A / B：什么都没画出来
        checks = [{"ok": False, "category": E.STRUCTURE}]
    rec["failure"] = (
        None
        if rec["success"]
        else E.classify(
            checks,
            hard_fail=(sc.get("audit") or {}).get("hard_fail"),
            wrote=wrote,
            error_codes=rec.get("error_codes") or (),
            tool_error=not ran_clean or bool(rec.get("timed_out")),
        )
    )
    return rec


def text_codes(result: str) -> set[str]:
    """失败回包的**文字**里认得出的原因：结果只留前 1500 字，`structuredContent` 里的错误码常被截掉。文字变了由单测（真工具层回包）报红。"""
    out = set(re.findall(r"：(label_no_room|not_editable)\b", result))
    if "核对没过" in result:
        out.add("checks_failed")
    if re.search(r"这幅图(的方案已经出了|已经写入过)", result):
        out.add("drawing_budget_exhausted")
    return out


def assess(
    corpus: dict,
    task: dict,
    run: dict,
    project: Path,
    orig_ids: list[str],
    rec: dict,
    start: dict | None = None,
) -> dict:
    """一次运行（opencode 解析结果 + 最终排版）→ 记录。`run` / `rescore` 共用，评分口径只此一处。"""
    keys = (
        "steps",
        "tokens_in",
        "tokens_out",
        "tokens_cache_read",
        "wall_s",
        "timed_out",
        "limit_hit",
        "agent_errors",
        "final_text",
        "tool_image_events",
    )
    rec.update({k: run[k] for k in keys if k in run})
    rec["trajectory"] = run["trajectory"]
    tools = [r["tool"] for r in run["trajectory"]]
    rec["tool_calls"] = {t: tools.count(t) for t in sorted(set(tools))}
    rec["reads"] = _layout_json_reads(run["trajectory"])
    if task["type"] == "B":
        rec["reference_flow"] = _reference_flow(run["trajectory"])
    rec.pop("status", None)
    rec.pop("score", None)
    if run["limit_hit"]:
        rec["status"] = "LIMIT"
        return settle(rec)
    if run["agent_errors"]:
        rec["status"] = "AGENT_ERROR"
    final = final_objects(project)
    batches = _applied_batches(run["trajectory"])
    if task["type"] == "C":
        rec["score"] = score_edit(corpus, task, start, final, len(batches))
    else:
        objs = [o for o in final if o.get("id") not in set(orig_ids)]
        items, why = single_add_items(batches)
        rec["score"] = score_live(corpus, task, items, why, objs, len(batches))
    rec.setdefault("status", "OK" if rec["score"].get("success") else "FAILED")
    # 失败模式的原始证据：失败的 plan / apply 的错误码
    codes = set()
    for r in run["trajectory"]:
        if r["error"]:
            codes |= text_codes(r["result"])
            codes.update(re.findall(r'"code"\\?\s*:\s*\\?"([a-z_]+)', r["result"]))
            codes.update(re.findall(r"：([a-z_]+)[（ ]", r["result"][:120]))
    rec["error_codes"] = sorted(codes)
    return settle(rec)


def run_task(corpus: dict, task: dict, timeout: int, commit: str) -> dict:
    run_id = new_run_id(task["id"])
    art = RESULTS / "runs" / run_id  # 证据产物：agent.log + 最终项目，随结果一起留档
    tmp = RUNS / run_id  # 临时：agent 的 data / config / home
    work = tmp / "work"
    for d in ("data", "config", "home"):
        (work / d).mkdir(parents=True)
    art.mkdir(parents=True)
    scratch = scratch_project_dir(run_id)  # agent 在仓库之外的目录里干活
    project, orig_ids = make_project(corpus, task, scratch)
    start = None
    if task["type"] == "C":
        start = edit_start(corpus, task, project)
        (art / "start.json").write_text(
            json.dumps(start, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    fmt = {"B": PROMPT_B, "C": PROMPT_C}.get(task["type"], PROMPT)
    prompt = fmt.format(
        instruction=task["instruction"],
        project=project,
        layout=LAYOUT,
        canvas=CANVAS_ID,
        png=project / "参考图.png",
    )
    cfg = mcp_config(SCRATCH / "_mcp" / run_id, project, work)
    rec: dict = {
        "simulated": False,
        "model": MODEL,
        "tavotto_commit": commit,
        "prompt_rev": PROMPT_REV,
        "id": task["id"],
        "run_id": run_id,
        "artifacts": f"runs/{run_id}",
    }
    try:
        run = run_opencode(project, prompt, timeout, cfg, art / "agent.log")
    except Exception as exc:  # noqa: BLE001
        return settle({**rec, "status": "INFRA_ERROR", "error": str(exc)[:300]})
    finally:
        shutil.copytree(project, art / "project", dirs_exist_ok=True)  # 跑完整个复制进产物目录
        log_file = art / "agent.log"
        if log_file.is_file():  # 日志入库前把本机绝对路径换成占位符（读回时 `unscrub`）
            log_file.write_text(
                scrub_log(log_file.read_text(encoding="utf-8", errors="replace")), encoding="utf-8"
            )
        shutil.rmtree(scratch.parent, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    return mark_contamination(assess(corpus, task, run, art / "project", orig_ids, rec, start))


def cmd_rescore(_a) -> int:
    """不重跑模型：用**每一行自己的**产物（`RESULTS/runs/<run_id>/agent.log` + `project/`）重新解析、重新评分，按行原位替换。
    行里没有 run_id、或它的产物不在了，一律报错退出、结果文件原样不动——不回退到别的运行（同一题跑过两次时那会把最新产物套到历史行上）。"""
    c = load_corpus()
    path = RESULTS / "Agent.jsonl"
    rows = read_rows(path)
    tasks = {t["id"]: t for t in c["tasks"]}
    plan = []
    for rec in rows:  # 先全部核一遍产物都在，再动手：半途报错不留下改了一半的结果文件
        art = artifacts_of(rec)
        log, project = art / "agent.log", art / "project"
        need_start = tasks[rec["id"]]["type"] == "C" and not (art / "start.json").is_file()
        if need_start or not (log.is_file() and project.is_dir()):
            raise SystemExit(
                f"{rec['id']}（{rec['run_id']}）：产物不在 {art}（agent.log / project/），无法重评分"
            )
        plan.append((rec, log, project))
    out = []
    for rec, log, project in plan:
        t = tasks[rec["id"]]
        text = unscrub_log(log.read_text(encoding="utf-8", errors="replace"))
        run = {
            **parse_events(text),
            "wall_s": rec.get("wall_s"),
            "timed_out": rec.get("timed_out", False),
            "limit_hit": detect_limit(text),
        }
        orig = [o["id"] for o in c["canvas"]["objects"]]
        keep = ("simulated", "model", "tavotto_commit", "prompt_rev", "id", "run_id", "artifacts")
        base = {k: rec[k] for k in (*keep, "contaminated", "contamination") if k in rec}
        sf = log.parent / "start.json"
        start = json.loads(sf.read_text(encoding="utf-8")) if t["type"] == "C" else None
        rec = assess(c, t, run, project, orig, base, start)
        print(line(rec), flush=True)
        out.append(rec)
    write_rows(path, out)
    return 0


def cmd_audit_reads(_a) -> int:
    """给结果文件里每一行查一遍：`read` / `list` / `glob` / `grep` 有没有碰项目目录之外的文件；有的标 `contaminated` + `contamination`（不删别的字段）。"""
    path = RESULTS / "Agent.jsonl"
    rows = read_rows(path)
    for rec in rows:
        mark_contamination(rec)
        print(
            f"{rec['id']:34s} {'污染：' + rec['contamination'][:60] if rec.get('contaminated') else '干净'}"
        )
    write_rows(path, rows)
    return 0


def append(rec: dict) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    with (RESULTS / "Agent.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(scrub_obj(rec), ensure_ascii=False) + "\n")


def line(rec: dict) -> str:
    sc = rec.get("score") or {}
    comp = (sc.get("composition") or {}).get("f1", "n/a")
    iou = (sc.get("shape") or {}).get("edge_iou", "n/a")
    anc = ((sc.get("editability") or {}).get("anchoring") or {}).get("relative_share", "n/a")
    hard = len((sc.get("audit") or {}).get("hard_fail", [])) if sc else "-"
    why = E.LABELS[rec["failure"]["category"]] if rec.get("failure") else "-"
    if sc.get("type") == "C":
        return (
            f"{rec['id']:34s} {rec.get('status', '?'):10s} 成={'过' if rec.get('success') else '×'} 归因={why} 硬失败={hard} "
            f"步={rec.get('steps')} tok={rec.get('tokens_in', 0)}+{rec.get('tokens_out', 0)} {rec.get('wall_s')}s"
        )
    return (
        f"{rec['id']:34s} {rec.get('status', '?'):10s} 门={'过' if (sc.get('gate') or {}).get('ok') else '×'} 硬失败={hard} 锚点={anc} F1={comp} IoU={iou} "
        f"步={rec.get('steps')} tok={rec.get('tokens_in', 0)}+{rec.get('tokens_out', 0)} {rec.get('wall_s')}s"
    )


def cmd_run(a) -> int:
    c = load_corpus()
    want = a.only.split(",") if a.only else None
    tasks = [
        t
        for t in c["tasks"]
        if (want is None or t["id"] in want) and (a.type is None or t["type"] == a.type)
    ]
    commit = commit_id()
    total_in = total_out = 0
    for t in tasks:
        used = (
            sum(
                json.loads(x).get("tokens_in", 0)
                for x in (RESULTS / "Agent.jsonl").read_text(encoding="utf-8").splitlines()
                if x.strip()
            )
            if (RESULTS / "Agent.jsonl").is_file()
            else 0
        )
        if a.budget_in and used >= a.budget_in:
            print(f"输入 token 已累计 {used} ≥ 预算 {a.budget_in}：先停，报给 lead。", flush=True)
            break
        rec = run_task(c, t, a.timeout, commit)
        append(rec)
        total_in += rec.get("tokens_in", 0)
        total_out += rec.get("tokens_out", 0)
        print(line(rec), flush=True)
        if rec.get("status") in ("LIMIT",) or rec.get("limit_hit"):
            print("出现 usage / go limit：立即停。", flush=True)
            break
    print(f"总 token：in={total_in} out={total_out}（共 {len(tasks)} 题）", flush=True)
    return 0


def cmd_probe_image(_a) -> int:
    """看图探测：模型经 opencode 能不能**真收到** `tavotto_layout_render` 回的图（MCP `image` 内容块）。

    项目里放两个只靠颜色区分的形状（名字 / 类型都不泄露颜色，`facts` 里没有颜色）：让模型只调一次 render，再答「左边方块 / 右边圆各是什么颜色」。
    答得出（红 / 蓝）= 图到了；答不出或承认看不到 = 图没到。"""
    from tavotto.engine import atomicio

    base = RUNS / "_probe_image"
    shutil.rmtree(base, ignore_errors=True)
    work = base / "work"
    for d in ("data", "config", "home"):
        (work / d).mkdir(parents=True)
    project = SCRATCH / "_probe_image" / "project"
    shutil.rmtree(project, ignore_errors=True)
    (project / "tavottofile").mkdir(parents=True)
    obj = lambda i, shape, x, color: {  # noqa: E731
        "id": f"s_probe{i}", "type": "shape", "shape": shape, "x": x, "y": 20.0, "w": 24.0, "h": 24.0,
        "strokePt": 0.5, "color": "#222222", "fill": color, "name": f"对象{i}",
    }  # fmt: skip
    atomicio.write_json(
        project / "tavottofile" / f"{LAYOUT}.json",
        {
            "schema": 3,
            "project": {"id": "p_probe001", "name": "t"},
            "canvases": [
                {
                    "id": CANVAS_ID,
                    "name": "图版 1",
                    "page": {"w": 120, "h": 80},
                    "objects": [
                        obj(1, "rect", 15.0, "#E02020"),
                        obj(2, "ellipse", 75.0, "#2040E0"),
                    ],
                    "guides": [],
                }
            ],
            "activeCanvasId": CANVAS_ID,
            "createdAt": 0,
            "updatedAt": 0,
        },
        indent=1,
    )
    prompt = (
        f"项目目录 {project}，排版名「{LAYOUT}」（画布 id {CANVAS_ID}）。请只调用一次 tavotto_layout_render（region 用 page）看这张排版，"
        "然后只根据你看到的图回答：左边的方块是什么颜色？右边的圆是什么颜色？如果你其实看不到图，请直说「没看到图」，不要猜。"
    )
    cfg = mcp_config(SCRATCH / "_mcp" / "_probe_image", project, work)
    run = run_opencode(project, prompt, 240, cfg, base / "agent.log")
    print("tool calls:", [(r["tool"], r["status"]) for r in run["trajectory"]])
    print("final:", run["final_text"])
    print("tokens:", run["tokens_in"], run["tokens_out"], "wall", run["wall_s"])
    return 0


def cmd_sheet(a) -> int:
    """总览拼图：每题最终排版渲染一格（写题号 + F1 / IoU）；B 题左参考图、右成品。读 `RESULTS/Agent.jsonl`，每行用**自己的**产物目录里的最终项目
    （项目目录没了就跳过那一格）。输出 `--out`（缺省 `RESULTS/overview.png`）。"""
    import io

    from PIL import Image, ImageDraw, ImageFont

    from tavotto.engine import layoutannotate as la

    rows = [
        json.loads(x)
        for x in (RESULTS / "Agent.jsonl").read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    corpus = load_corpus()
    tasks = {t["id"]: t for t in corpus["tasks"]}
    refs = {r["id"]: r for r in corpus["refs"]}
    fonts = Path(os.environ.get("TAVOTTO_FONTS_DIR", "")) / "noto" / "NotoSansSC-Regular.otf"
    font = ImageFont.truetype(str(fonts), 16) if fonts.is_file() else ImageFont.load_default()
    w, h = 480, 320

    def result_img(row: dict):
        proj = artifacts_of(row) / "project"
        if not proj.is_dir():
            return None
        out = la.render(proj, LAYOUT, lambda *_a, **_k: None, {}, region="page", max_px=w * 2)
        im = Image.open(io.BytesIO(out["png"])).convert("RGB")
        im.thumbnail((w, h))
        return im

    def tile(im, caption: str):
        t = Image.new("RGB", (w, h + 26), "white")
        if im is not None:
            t.paste(im, ((w - im.width) // 2, 0))
        d = ImageDraw.Draw(t)
        d.text((6, h + 3), caption, fill="black", font=font)
        d.rectangle([0, 0, w - 1, h + 25], outline="#cccccc")
        return t

    def cap(r: dict, extra: str = "") -> str:
        sc = r.get("score") or {}
        return f"{r['id']}  F1={(sc.get('composition') or {}).get('f1', 'n/a')} IoU={(sc.get('shape') or {}).get('edge_iou', 'n/a')}{extra}"

    tiles = [tile(result_img(r), cap(r)) for r in rows if r["id"].startswith(("A", "C"))]
    sheet = []
    for i in range(0, len(tiles), 2):
        row = Image.new("RGB", (2 * w + 10, h + 26), "white")
        for j, t in enumerate(tiles[i : i + 2]):
            row.paste(t, (j * (w + 10), 0))
        sheet.append(row)
    for r in (x for x in rows if x["id"].startswith("B")):
        ref = refs[tasks[r["id"]]["ref"]]
        ri = Image.open(HERE / ref["png"]).convert("RGB")
        ri.thumbnail((w, h))
        row = Image.new("RGB", (2 * w + 10, h + 26), "white")
        row.paste(tile(ri, f"{r['id']}  参考图（{ref.get('style', 'native')}）"), (0, 0))
        row.paste(tile(result_img(r), cap(r, "  成品")), (w + 10, 0))
        sheet.append(row)
    total = Image.new("RGB", (2 * w + 10, sum(x.height + 10 for x in sheet)), "white")
    y = 0
    for x in sheet:
        total.paste(x, (0, y))
        y += x.height + 10
    out = Path(a.out) if a.out else RESULTS / "overview.png"
    total.save(out)
    print(out, total.size)
    return 0


def cmd_list_tools(_a) -> int:
    import tempfile

    sys.path.insert(0, str(TREE / "codex-plugin" / "mcp"))
    os.environ["TAVOTTO_MCP_ROOTS"] = tempfile.gettempdir()
    from tavotto_mcp import server

    for t in server._tools():  # noqa: SLF001
        print(t["name"])
    import tavotto

    print("tavotto from:", Path(tavotto.__file__).resolve())
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--only")
    r.add_argument("--type", choices=["A", "B", "C"], help="只跑这一类")
    r.add_argument("--timeout", type=int, default=600)
    r.add_argument(
        "--budget-in",
        type=int,
        default=0,
        help="结果文件里累计输入 token 到这个数就先停（0 = 不限）",
    )
    sub.add_parser("list-tools")
    sub.add_parser("rescore")
    sub.add_parser("audit-reads")
    sh = sub.add_parser("sheet")
    sh.add_argument("--out")
    sub.add_parser("probe-image")
    a = ap.parse_args()
    return {
        "run": cmd_run,
        "list-tools": cmd_list_tools,
        "probe-image": cmd_probe_image,
        "rescore": cmd_rescore,
        "audit-reads": cmd_audit_reads,
        "sheet": cmd_sheet,
    }[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
