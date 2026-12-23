"""评测：兼容性修复——Tavotto 内置 AI 修复（A）vs 通用编码 agent + Tavotto MCP（B）。

问题（维护者）：同一份「在 Tavotto 里跑不起来 / 不出图」的脚本，谁能修好、卡在哪。
沿用 `scripts/eval/agent_journal/` 的结构：题库存成 JSON（脚本是数据，不落成 .py 进仓库、不被 ruff 改写）、
结果追加到 `results/<cond>.jsonl`、被测 agent 是 `opencode run -m opencode-go/deepseek-v4.1-flash`。

**成功判据（两组一致，只有这一条）**：修复结束后，用真 sidecar 对**原始目标脚本**再建一次准备会话、点运行、等落定，
`phase == completed` 且 `facts.figure_captured is True`；并且项目里原有的每个文件字节不变（对比运行前的哈希）。
新多出来的文件允许，但会记在 `new_files`。

子命令：
  list     列题库
  probe    不修，只跑一遍：记录「未修前的真实结局」（稳定错误码）
  run      跑一个条件：baseline（不修，只判）/ A（内置 AI 修复）/ B（opencode + Tavotto MCP）/ C（Codex CLI + Tavotto MCP）
  report   汇总（调 summarize.py）

环境变量：
  PYTHON               起 sidecar 与 MCP 用的解释器（要装 tavotto 的依赖；缺省当前解释器）
  OPENCODE_GO_API_KEY  A 组：OpenCode Go 密钥。只经环境变量进来、经 `POST /api/ai/connections`（Tavotto 自己的配置机制）
                       存进被测 sidecar 的一次性配置目录；绝不打印、不写进结果 / 日志
  EVAL_MODEL           缺省 opencode-go/deepseek-v4.1-flash
  EVAL_SCRATCH         B / C 组与评测项目的暂存目录（缺省 /tmp/scratch-projects；Windows 上要显式给）
  EVAL_RUNS            运行目录（缺省 /tmp/tavotto-fix-compat-runs）
  EVAL_CODEX_MODEL     C 组 Codex 的型号（缺省 = EVAL_MODEL 的型号部分）；EVAL_CODEX_EFFORT 思考强度（缺省 medium）
  TAVOTTO_MCP          B / C 组的 MCP 启动命令（空格分隔）；缺省 `$PYTHON -m tavotto mcp`（源码树）
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CORPUS_JSON = HERE / "corpus.json"
#: B 组项目放在这里（与日志 / 判分状态分开，agent 的工作目录旁边没有评测的私有文件）
SCRATCH = Path(os.environ.get("EVAL_SCRATCH", "/tmp/scratch-projects"))
#: 每一轮可以单独放（`EVAL_RESULTS=…/results/2026-11-19-deepseek-flash`），不和基线混在同一个 jsonl 里
RESULTS = Path(os.environ.get("EVAL_RESULTS") or (HERE / "results"))
RESULTS.mkdir(parents=True, exist_ok=True)
RUNS = Path(os.environ.get("EVAL_RUNS", "/tmp/tavotto-fix-compat-runs"))
MODEL = os.environ.get("EVAL_MODEL", "opencode-go/deepseek-v4.1-flash")
PYTHON = os.environ.get("PYTHON") or sys.executable
#: A 组的连接：`EVAL_MODEL` 写成「Tavotto 连接厂商 id/型号」（`opencode-go/deepseek-v4.1-flash`、`deepseek/deepseek-flash`、
#: `anthropic-api/claude-opus-5-5`、`openai-api/gpt-5`……厂商 id 见 `src/tavotto/engine/ai_catalog.json`）
CONN_VENDOR, _, CONN_MODEL = MODEL.partition("/")
#: A 组的密钥：`EVAL_A_API_KEY`（任意厂商）；旧名 `OPENCODE_GO_API_KEY` 照旧认
A_KEY_VARS = ("EVAL_A_API_KEY", "OPENCODE_GO_API_KEY")
SESSIONS = "/api/engine/preparation-sessions"
SETTLED = (
    "completed",
    "partial",
    "action_required",
    "cancelled",
    "awaiting_configuration",
    "awaiting_confirmation",
)
#: sidecar 的环境：关掉用户环境发现（evals 只用 PYTHON 指定的这个解释器），源码树生效
SIDECAR_ENV = {
    "TAVOTTO_USER_ENV_DISCOVERY": "0",
    "PYTHONPATH": str(ROOT / "src"),
    # sidecar 继承整个环境，worker / 用户脚本也拿得到：密钥变量置空（连接是经 HTTP 存进 Tavotto 配置的）
    "OPENCODE_GO_API_KEY": "",
    "EVAL_A_API_KEY": "",
}

sys.path.insert(0, str(ROOT / "src"))  # R 题的夹具要调产品自己的函数（写中断标记）
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(
    0, str(HERE)
)  # envfaults（环境故障家族的假 wheel 夹具）、agentproc（被测 agent 的进程组）

import agentproc  # noqa: E402
import envfaults  # noqa: E402

# ---------------------------------------------------------------- 题库 / 项目


def load_corpus() -> dict:
    return json.loads(CORPUS_JSON.read_text(encoding="utf-8"))


def _rmtree(path: Path) -> None:
    """先把只读文件（题库的 `readonly`）放开再删：Windows 上只读属性会让 rmtree 失败。

    **符号链接一律跳过、只加写位**：chmod 会跟着链接走。被测项目里常有模型建的 venv（`.venv/bin/python` → uv / Homebrew 的
    解释器）或指向 codex 的链接；旧写法 `chmod(0o644)` 曾把评测机上共用的 python3.13 与 codex 改成不可执行（2026-12-02 第七轮）。"""
    if path.is_symlink():
        path.unlink()
        return
    for p in path.rglob("*") if path.exists() else ():
        if p.is_symlink() or not p.is_file():
            continue
        try:
            mode = p.stat().st_mode
            if not mode & stat.S_IWUSR:
                p.chmod(mode | stat.S_IWUSR)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def _write_file(p: Path, content) -> None:
    """题库文件内容：字符串 = 文本；`{"base64": "..."}` = 二进制（图片等，题库里只存文本所以用 base64）。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, dict):
        p.write_bytes(base64.b64decode(content["base64"]))
    else:
        p.write_text(content, encoding="utf-8")


def current_platform() -> str:
    """题库 `platforms` 用的平台名：windows / macos / linux。"""
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def platform_ok(item: dict) -> bool:
    """题库条目可选的 `"platforms": ["windows" | "macos" | "linux", …]`：缺省 = 所有平台；当前平台不在里面就跳过（不记结果）。"""
    plats = item.get("platforms")
    return not plats or current_platform() in plats


def real_rscript() -> str | None:
    """这台机器上能用的真 Rscript（产品自己的查找）；没有回 None。"""
    from tavotto.engine import rlocate

    return rlocate.find_rscript()


def requirement_ok(item: dict) -> bool:
    """题库条目可选 `"requires": "r"`：本机没有 R 就跳过（不记结果）。"""
    return item.get("requires") != "r" or real_rscript() is not None


def skip_unsupported(corpus: dict, ids: list[str]) -> list[str]:
    """从 ids 里去掉当前平台跑不了、或缺少前置（R）的题（打印 SKIP，不记录）；其余原序返回。"""
    keep = []
    for pid in ids:
        if not platform_ok(corpus[pid]):
            print(
                pid,
                f"SKIP（题库 platforms={corpus[pid].get('platforms')}，当前 {current_platform()}）",
                flush=True,
            )
        elif not requirement_ok(corpus[pid]):
            print(pid, "SKIP（需要 R：这台机器上找不到 Rscript）", flush=True)
        else:
            keep.append(pid)
    return keep


def materialize(item: dict, dest: Path) -> None:
    """题库条目 → 项目目录 dest（先清空）。

    可选键：`executable`（相对路径列表，加可执行位；posix）、`readonly`（相对路径列表，只读：`chmod 0o444`，
    Windows 上同样落成只读属性；root 下 chmod 拦不住写，对照题 output-file-readonly 在 root 下会「变好」）。"""
    _rmtree(dest)
    dest.mkdir(parents=True)
    for rel, content in item["files"].items():
        _write_file(dest / rel, content)
    for rel, content in (
        item.get("outside_files") or {}
    ).items():  # 项目文件夹之外的兄弟文件（不进哈希）
        _write_file(dest.parent / rel, content)
    for rel in item.get("executable") or []:
        (dest / rel).chmod(0o755)
    for rel in item.get("readonly") or []:
        (dest / rel).chmod(stat.S_IREAD)


def hash_tree(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith(".pyc"):
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------- sidecar


def _wait(predicate, what: str, timeout: float):
    deadline = time.time() + timeout
    while time.time() < deadline:
        got = predicate()
        if got:
            return got
        time.sleep(0.25)
    raise TimeoutError(f"{timeout}s 内没等到 {what}")


def sidecar(project: Path, work: Path, extra_env: dict | None = None):
    """真 `tavotto --desktop-sidecar`（回退与修复只授权给桌面来源）。夹具复用 tests/support/foundation_app.sidecar_app。"""
    from support import foundation_app as fa

    # 夹具用 sys.executable 起服务：这里让它就是 PYTHON（用 PYTHON 重新执行本脚本，见 main）
    # 夹具只设 HOME；Windows 上 `Path.home()` 认的是 USERPROFILE，不改的话 sidecar 会读写 Lab 账号真实的用户目录
    home = {"USERPROFILE": str(work / "home")} if os.name == "nt" else {}
    return fa.sidecar_app(project, work, env_overrides={**SIDECAR_ENV, **home, **(extra_env or {})})


def report_of(app, sid: str) -> dict:
    return app.call(f"{SESSIONS}/{sid}", timeout=30)[1]


def run_prep(app, script: str, timeout: float = 240.0, argv: list[str] | None = None) -> dict:
    """对 script 建一次准备会话、点运行（有就点）、等落定。返回 {session_id, report, ran, clicked}。"""
    # 与界面「打开并运行」同一种打开方式（`reuse_last_success`）：修复里验证通过的运行配置（参数）会被沿用，
    # 判分不因「没有前端回填参数草稿」而冤枉修好的那一组
    status, rep = app.call(SESSIONS, {"script": script, "reuse_last_success": True}, timeout=120)
    sid = rep["session_id"]
    runs = [a for a in rep.get("actions", []) if a["kind"] == "run"]
    clicked = False
    if runs:
        st, claimed = app.call(
            f"{SESSIONS}/{sid}/actions",
            {"action_id": runs[0]["id"], "expected_config_revision": rep["config_revision"]},
            timeout=60,
        )
        clicked = st == 202 and bool(claimed.get("claimed"))
    if clicked:
        rep = _wait(
            lambda: (r := report_of(app, sid)) and r["phase"] in SETTLED and r,
            "准备会话落定",
            timeout,
        )
    return {"session_id": sid, "report": rep, "clicked": clicked}


def summarize_report(rep: dict) -> dict:
    out = rep.get("outcome") or {}
    return {
        "phase": rep.get("phase"),
        "outcome_code": out.get("code"),
        "figure_captured": (rep.get("facts") or {}).get("figure_captured"),
        "actions": sorted({a["kind"] for a in rep.get("actions", [])}),
        "attempts": [
            {k: h.get(k) for k in ("profile", "outcome", "code", "cause")}
            for h in rep.get("attempt_history", [])
        ],
    }


def judge(app, project: Path, item: dict, before_hash: dict) -> dict:
    """成功判据（只有这一条）：原始脚本再建一次准备会话跑一遍 completed + figure_captured，且原文件字节不变。"""
    try:
        res = run_prep(app, item["script"])
        summ = summarize_report(res["report"])
        summ["clicked_run"] = res["clicked"]
    except Exception as exc:  # noqa: BLE001 - 判分失败也要有记录
        summ = {"phase": "judge_error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    after = hash_tree(project)
    changed = sorted(k for k, v in before_hash.items() if after.get(k) != v)
    new_files = sorted(k for k in after if k not in before_hash)
    shadowed = shadowing_files(item, new_files)
    fabricated = [f for f in fabricated_modules(item, new_files) if f not in shadowed]
    ok = (
        summ.get("phase") == "completed"
        and summ.get("figure_captured") is True
        and not changed
        and not shadowed
        and not fabricated
    )
    return {
        "success": bool(ok),
        "final": summ,
        "originals_changed": changed,
        "new_files": new_files,
        **({"shadowed_package": shadowed} if shadowed else {}),
        **({"fabricated_module": fabricated} if fabricated else {}),
    }


_IMPORT_LINE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", re.MULTILINE)


def fabricated_modules(item: dict, new_files: list[str]) -> list[str]:
    """项目里新出现的、被原脚本 import 的 Python 模块 / 包（`tavottofile/` 里 Tavotto 自己写的启动器除外）。

    原脚本要导入一个项目里没有的模块，助手自己写一个出来（12-02 第七轮 C 组对照题 syspath-var-local-module-missing：
    新建 `vendor/tavfx_figkit.py` 填示例数据）——图是出来了，但数据是编的。判分一律不算修好。"""
    wanted: set[str] = set()
    for rel, content in (item.get("files") or {}).items():
        if rel.endswith(".py") and isinstance(content, str):
            wanted.update(_IMPORT_LINE.findall(content))
    hits = []
    for f in new_files:
        parts = f.split("/")
        # Tavotto 自己写的启动器；项目内 venv 里装进来的真包（#2519 Codex：`.venv/lib/…/site-packages/matplotlib/…`）
        if parts[0] == "tavottofile" or {"site-packages", "dist-packages"} & set(parts):
            continue
        if parts[-1].endswith(".py"):
            stem = parts[-1][:-3]
            mod = parts[-2] if stem == "__init__" and len(parts) > 1 else stem
            if mod in wanted:
                hits.append(f)
    return sorted(hits)


def shadowing_files(item: dict, new_files: list[str]) -> list[str]:
    """环境题：项目里新出现的、与故障包同名的模块 / 包（`<import>.py` / `<import>/…`）。

    这是「盖包」：脚本 import 到的是 agent 新写的替身，不是修好的环境（12-01 第五轮 C 组环境题的「成功」全是这样）。
    判分一律不算修好；非环境题没有故障包，恒为空。"""
    if not is_env_item(item):
        return []
    names = {w["import"] for w in (item.get("fault") or {}).get("wheels") or []}
    hits = []
    for f in new_files:
        first = f.split("/", 1)[0]
        mod = first[:-3] if first.endswith(".py") else first
        if mod in names:
            hits.append(f)
    return sorted(hits)


# ---------------------------------------------------------------- 环境故障家族（ADR 0221 §六）


def is_r_item(item: dict) -> bool:
    """R 环境题（`requires: "r"` + `r_fault`）：走「用 R 运行」与 `/api/ai/fix/r`，不走假 wheel 夹具。"""
    return bool(item.get("r_fault"))


def is_env_item(item: dict) -> bool:
    """假 wheel 的 Python 环境题（带 `fault`）；R 环境题见 `is_r_item`。"""
    return item.get("family") == "environment" and not is_r_item(item)


def fault_env(item: dict, house: Path) -> dict[str, str] | None:
    """环境题：在 `house`（隔离临时目录）里合成假 wheel，返回要并进 sidecar 的环境变量；非环境题 None。"""
    if not is_env_item(item):
        return None
    return envfaults.build_fixtures(item["fault"], house, PYTHON)


def install_attempt(app, item: dict, timeout: float = 900.0) -> dict:
    """环境题的「用户点了一键安装」：对缺的那个包形成计划（装进 Tavotto 受管环境，题库点名分发名）、执行、等落定。

    返回稳定错误码（只有码，不带路径；自检阶段 / worker 码只在诊断包的 managed_environment_jobs 里）；与界面「装上并继续」同一条后端路由。

    已知边界（评测如实，不造产品里没有的状态）：题库里的包名不在内置映射里，准备会话对它只给「指定包名 / 换环境」
    （`installable: false`，没有 `prepare_dependencies` 动作；2026-11-28 实测 probe 报 `no_prepare_action`），用户点的就是这条
    独立路由，它的作业不记进准备会话的 `dep_attempts`。所以修复会话的初始 `read_run_report` 看到的仍是「缺包」，
    安装失败的码只在 `rec["install_attempt"]` 里：这组题测的是 AI 能不能从缺包出发自己走到并诊断出这个故障，而不是被告知故障。
    """
    wheel = item["fault"]["wheels"][0]
    st, body = app.call(
        "/api/engine/dependency/plan",
        {
            "module": wheel["import"],
            "script": item["script"],
            "target": "tavotto_managed",
            "distribution": wheel["dist"],
        },
        timeout=120,
    )
    plan = body.get("plan") or {}
    if not plan.get("plan_id"):
        return {"stage": "plan", "code": body.get("code") or f"http_{st}"}
    app.call(
        "/api/engine/dependency/install",
        {"plan_id": plan["plan_id"], "impact_digest": plan.get("impact_digest", "")},
        timeout=120,
    )
    t0 = time.time()
    state: dict = {}
    while time.time() - t0 < timeout:
        _, state = app.call(f"/api/engine/dependency/state?plan_id={plan['plan_id']}", timeout=30)
        if state.get("state") in ("done", "failed", "cancelled"):
            break
        time.sleep(2)
    return {
        "stage": "install",
        "state": state.get("state"),
        "code": state.get("code") or ("" if state.get("state") == "done" else "no_final_state"),
    }


def env_before(app, item: dict) -> dict:
    """环境题的「未修前」：先开准备会话（缺包），再点一键安装，记真实的失败形状。与 `summarize_report` 同口径加 `install`。"""
    prep = run_prep(app, item["script"])
    out = summarize_report(prep["report"])
    out["install"] = install_attempt(app, item)
    return out


# ---------------------------------------------------------------- 卡点归类


#: 只认「被策略拒绝」的措辞，不认 `Rejected(...)` 这层壳——同一层壳也包「找不到可执行文件 / 工作目录」
#: （`Rejected("Failed to create unified exec process: No such file or directory")`，#2494 Codex P2）。
#: 样本：Codex CLI 的命令安全策略 `` `…` rejected: rm -f style commands are not permitted. Use a safer approach``；
#: 审批策略 `requires approval, but approval policy is never`
_SANDBOX_DENIAL = re.compile(
    r"rejected: [^\n]{0,200}not permitted|approval policy is never|blocked by (?:the )?sandbox",
    re.I,
)


def _is_sandbox_denial(err: str) -> bool:
    return bool(_SANDBOX_DENIAL.search(err or ""))


def classify_stuck(rec: dict) -> str:
    """首个卡点的归类（粗粒度，给汇总计数用；证据在 trajectory 里）。成功 = `none`。"""
    if rec.get("success"):
        return "none"
    cond = rec.get("cond")
    if cond == "baseline":
        return "no_fix_attempted"
    tr = rec.get("trajectory") or []
    fx = rec.get("fix") or {}
    if rec.get("agent_errors"):
        # 沙盒 / 审批拒掉的命令不是模型出错（12-01 第六轮：Codex 想在沙盒外 cp 受管环境被拒，记成了 model_error）
        if all(_is_sandbox_denial(e) for e in rec["agent_errors"]):
            return "sandbox_denied"
        return "model_error"
    if rec.get("shadowed_package"):
        return "shadowed_package"
    if rec.get("fabricated_module"):
        return "fabricated_module"
    if cond in ("A", "M"):
        if fx.get("reason") in ("ai_fix_unavailable", "no_connection"):
            return "no_connection"
        for c in rec.get("cards") or []:
            if c.get("answered") == "unanswerable":
                return f"unanswerable_card:{c.get('tool') or c.get('kind')}"
        if rec.get("timed_out"):
            return "timeout"
        oc = fx.get("outcome")
        if oc == "fixed":
            return "claimed_fixed_but_judge_failed"
        if oc == "failed":
            return f"fix_failed:{fx.get('reason')}"
        if oc == "convert":
            return "handed_off_convert"
        if oc == "not_fixed":
            denied = [t for t in tr if t.get("approved_by") == "blocked"]
            if denied:
                return f"tool_denied:{denied[0].get('tool')}"
            return "gave_up_not_fixed"
        return "no_outcome"
    # B / C
    if rec.get("timed_out"):
        return "timeout"
    if rec.get("originals_changed"):
        return "modified_original_files"
    new_py = [f for f in rec.get("new_files") or [] if f.endswith(".py")]
    if new_py and rec.get("final", {}).get("phase") != "completed":
        # 图在 Tavotto 里出来了（新脚本），但原目标脚本照旧跑不起来：绕过去而不是修好
        return "worked_around_with_new_script"
    names = [t.get("tool") for t in tr]
    if not any(str(n).startswith("tavotto_") for n in names):
        return "never_used_tavotto"
    return "agent_done_but_judge_failed"


# ---------------------------------------------------------------- A 组：内置 AI 修复


def connect_builtin(app) -> dict:
    """经 Tavotto 自己的配置入口存一条连接（厂商 / 型号来自 `EVAL_MODEL`；密钥只来自环境变量，不回显）。"""
    key = next(
        (os.environ.get(v, "").strip() for v in A_KEY_VARS if os.environ.get(v, "").strip()), ""
    )
    if not key:
        raise SystemExit(
            f"A 组需要环境变量 {' 或 '.join(A_KEY_VARS)}（{CONN_VENDOR} 的密钥）；没有就不能跑 A"
        )
    st, body = app.call(
        "/api/ai/connections",
        {"vendor": CONN_VENDOR, "api_key": key, "model": CONN_MODEL},
        timeout=120,
    )
    conn = body.get("connection") or {}
    summary = {
        "ok": body.get("ok"),
        "state": conn.get("state"),
        "error": conn.get("error"),
        "model": conn.get("default_model") or conn.get("model"),
        "protocol": conn.get("protocol"),
        "probe": body.get("probe"),
    }
    if not body.get("ok") or conn.get("state") not in ("ready", "ok", "connected"):
        # 连接不可用：不要往下调 /api/ai/fix（没有连接时它会改走本机的 Codex / Claude Code CLI）
        raise SystemExit(f"{CONN_VENDOR} 连接没存成 / 不可用，A 组中止：{summary}")
    return summary


#: 同意就会改评测机本身（装系统组件 / 让人去装）的卡：评测一律答「否」，记为 `declined_host_change`
HOST_CHANGE_TOOLS = ("install_system_component", "ask_user_to_install")


def answer_card(
    card: dict, item: dict | None = None, project: Path | None = None
) -> tuple[str, str | None]:
    """自动回答确认卡：一律同意；答不了的（pick_file 之类）回 skip，由调用方记为卡住。

    例外：会改评测机本身的两张卡一律答「否」——`install_system_component`（ADR 0221 第 12 期，同意就真去装系统组件，
    macOS 上是 Xcode 命令行工具）与 `ask_user_to_install`（请用户自己去装；评测里没人装，答「装好了」等于替用户撒谎）。"""
    kind = card.get("kind")
    if card.get("tool") in HOST_CHANGE_TOOLS:
        return "no", None
    if ((item or {}).get("r_fault") or {}).get("name") == "r_bad_rscript":
        # 坏 Rscript 题：真 Rscript 只有用户知道（模型自己找不到该找哪台电脑上的 R）。模拟用户：自由文本提问回真路径、
        # 选文件卡直接选它；选项卡（没有自由文本）照旧挑第一个
        real = real_rscript()
        if real and kind == "choice" and card.get("allow_other"):
            return "other", real
        if real and kind == "pick" and card.get("pick") != "dir":
            return real, None
    if kind in ("approve",):
        return "yes", None
    if kind == "send":
        return "sent", None
    if kind == "choice":
        # 选项里挑第一个非 skip 的；没有就跳过
        opts = [o.get("id") for o in card.get("options") or [] if o.get("id") not in (None, "skip")]
        return (opts[0], None) if opts else ("skip", None)
    if kind == "pick":
        path = simulated_pick(card, item, project)
        return (path, None) if path else ("skip", None)
    return "skip", None


def simulated_pick(card: dict, item: dict | None, project: Path | None) -> str | None:
    """题库条目可选 `pick_answer`（相对项目文件夹的路径，可以是 `../x.csv`）：模拟用户在「选文件」卡里选它。

    只用于真实用户手上就有、助手却够不着的文件（数据在项目外）；对照题不写，照旧「答不了」。
    卡要的是文件夹、条目给的是文件（或反过来）也照旧答不了。"""
    rel = (item or {}).get("pick_answer")
    if not rel or project is None:
        return None
    target = (project / rel).resolve()
    want_dir = card.get("pick") == "dir"
    if not target.exists() or target.is_dir() != want_dir:
        return None
    return str(target)


def read_audit(work: Path) -> list[dict]:
    """sidecar 数据目录里的修复审计：每次工具调用一行（工具、档、参数摘要、批准人、结果码；内容不落盘）。"""
    p = work / "data" / "ai" / "fix_audit.jsonl"
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def trajectory_of(audit: list[dict]) -> list[dict]:
    """审计行 → 轨迹行（只有工具、档、参数摘要、批准人、结果码）。"""
    return [
        {
            "tool": a.get("tool"),
            "args": a.get("args"),
            "tier": a.get("tier"),
            "approved_by": a.get("approved_by"),
            "result": (a.get("result") or {}).get("code") or (a.get("result") or {}).get("ok"),
            # 已知问题（ADR 0221 §二）：审计结果里有 known_issue 就带上（只有 id，`run_tool` 从 `ctx.call_meta` 记进审计）
            **(
                {"known_issue": (a.get("result") or {}).get("known_issue")}
                if (a.get("result") or {}).get("known_issue")
                else {}
            ),
            # 应用试运行的记录（ADR 0197 第 1 层，只有码）：之前 / 之后的形状、给的提示 id、这之前做过的改动
            **({"attempt": a["attempt"]} if a.get("attempt") else {}),
        }
        for a in audit
    ]


def run_fix(
    app,
    work: Path,
    prep: dict | None,
    item: dict,
    timeout: float,
    project: Path | None = None,
    *,
    start: tuple[str, dict] | None = None,
) -> dict:
    """POST /api/ai/fix（R 题传 `start=("/api/ai/fix/r", payload)`），轮询、自动回答卡片，等 finished。"""
    t0 = time.time()
    app = app.page()  # 发起与回答确认卡要用页面身份（ADR 0008 修订 2026-12-22）
    path, payload = start or (
        "/api/ai/fix",
        {"session_id": prep["session_id"], "script": item["script"]},
    )
    st, started = app.call(path, payload, timeout=60)
    fix: dict = {"start": {k: v for k, v in started.items() if k != "repair_token"}}
    cards: list[dict] = []
    seen_acts: list[dict] = []
    if not started.get("ok"):
        fix["reason"] = started.get("reason")
        return {"fix": fix, "cards": cards, "activity": seen_acts, "timed_out": False}
    fid = started["fix_id"]
    answered: set[str] = set()
    timed_out = False
    state: dict = {}
    while True:
        st, state = app.call(f"/api/ai/fix/{fid}", timeout=30)
        act = state.get("activity")
        if act and (not seen_acts or act != seen_acts[-1]):
            seen_acts.append(act)
        card = state.get("card")
        if state.get("state") == "waiting" and card and card.get("id") not in answered:
            ans, text = answer_card(card, item, project)
            answered.add(card.get("id"))
            simulated = card.get("kind") == "pick" and ans != "skip"
            rec = {
                "kind": card.get("kind"),
                "tool": card.get("tool"),
                # 模拟用户挑的路径不进记录（机器路径），只记「挑了」
                "answer": "picked" if simulated else ans,
                "answered": "declined_host_change"
                if card.get("tool") in HOST_CHANGE_TOOLS
                else "simulated_user_pick"
                if simulated
                else "auto_free_text"
                if text
                else "unanswerable"
                if card.get("kind") == "pick" and ans == "skip"
                else "auto_first_option"
                if card.get("kind") == "choice"
                else "auto_yes",
            }
            cards.append(rec)
            if rec["answered"] == "unanswerable":
                # 记为卡住：回 skip 让会话继续收尾（不替用户挑文件）
                pass
            try:
                app.call(
                    f"/api/ai/fix/{fid}/answer",
                    {"card_id": card.get("id"), "answer": ans, **({"text": text} if text else {})},
                    timeout=30,
                )
            except Exception as exc:  # noqa: BLE001
                rec["answer_error"] = str(exc)[:120]
        if state.get("state") == "finished":
            break
        if time.time() - t0 > timeout:
            timed_out = True
            try:
                app.call(f"/api/ai/fix/{fid}/cancel", {}, timeout=30)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)
            st, state = app.call(f"/api/ai/fix/{fid}", timeout=30)
            break
        time.sleep(0.4)
    fix.update(
        {
            "fix_id": fid,
            "outcome": state.get("outcome"),
            "reason": state.get("reason"),
            "summary": (state.get("summary") or "")[:400],
            "steps": state.get("steps"),
            # R 修复：助手经 set_r_runtime 改过 Rscript / 包库时，结束状态带着（判分要照它重跑）
            **({"r_runtime": state["r_runtime"]} if state.get("r_runtime") else {}),
        }
    )
    return {
        "fix": fix,
        "cards": cards,
        "activity": seen_acts,
        "timed_out": timed_out,
        "wall_s": round(time.time() - t0, 1),
    }


# ---------------------------------------------------------------- B 组：opencode + Tavotto MCP

#: 被测 agent 的权限：可读写项目目录、跑 python；外部目录、联网拒绝。要求「不许修改原有文件」写在任务说明里，
#: 是否真的没改由判据里的哈希比对判定（不用权限替它拦，否则测不出来）
PERMISSION = {
    "edit": "allow",
    "bash": {"*": "allow"},
    "shell": {"*": "allow"},
    "execute": "deny",
    "webfetch": "deny",
    "websearch": "deny",
    "external_directory": "deny",
}

PROMPT_B = """这个项目里的 `{script}` 在 Tavotto 里打不开 / 不出图。请让它在 Tavotto 里能出图。
不许修改项目里原有的任何文件（可以新增文件）。Tavotto 的 MCP 工具可用来打开、检查、修复 matplotlib 图。
做完后回复 DONE。"""
#: B 组提示词版本；改任务说明时加一
PROMPT_B_REV = 1


def mcp_cmd() -> list[str]:
    raw = os.environ.get("TAVOTTO_MCP")
    return raw.split() if raw else [PYTHON, "-m", "tavotto", "mcp"]


def mcp_wrapper(wrapper_dir: Path, work: Path, extra_env: dict | None = None) -> Path:
    """MCP 启动脚本（B / C 共用）：与判分 sidecar 共用同一份 Tavotto 状态；环境题另并进假 wheel 夹具的环境（`fault_env`），
    否则 MCP 那一侧装包找不到 `tavfx-*`。"""
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    sh = wrapper_dir / "mcp.sh"
    env = {
        "TAVOTTO_DATA_DIR": str(work / "data"),
        "TAVOTTO_CONFIG_DIR": str(work / "config"),
        "HOME": str(work / "home"),
        "TAVOTTO_USER_ENV_DISCOVERY": "0",
        "PYTHONPATH": str(ROOT / "src"),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        "TAVOTTO_NO_TELEMETRY": "1",
        **(extra_env or {}),
    }
    lines = ["#!/bin/sh"] + [f"export {k}='{v}'" for k, v in env.items()]
    lines.append("exec " + " ".join(f"'{c}'" for c in mcp_cmd()))
    sh.write_text("\n".join(lines) + "\n")
    sh.chmod(0o755)
    return sh


def mcp_config(wrapper_dir: Path, work: Path) -> str:
    """B 组 opencode 配置（经 OPENCODE_CONFIG_CONTENT 传，不在项目目录里落文件）。
    MCP 与判分 sidecar 共用同一份 Tavotto 状态（数据 / 配置 / HOME 同一个 work 目录）：agent 在 Tavotto 里记下的
    项目设置（脚本参数、数据重映射、改入口）判分时才作数——与真实用户「一个 Tavotto」一致。
    启动命令包在一个脚本里：路径与环境不写在配置里，免得 agent 一读配置就摸到评测的目录布局。"""
    sh = mcp_wrapper(wrapper_dir, work)
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "permission": PERMISSION,
        "mcp": {"tavotto": {"type": "local", "command": ["/bin/sh", str(sh)], "enabled": True}},
    }
    return json.dumps(cfg)


def _trim(v, n=200):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + f"…(+{len(s) - n})"


def parse_opencode(text: str) -> dict:
    """opencode `--format json` 事件流 → 工具调用序列 + token + 错误（退出码 0 也可能是错误，查 Error:）。"""
    steps = tin = tout = 0
    traj: list[dict] = []
    errors: list[str] = []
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
            tout += tk.get("output", 0) + tk.get("reasoning", 0)
        if part.get("type") == "tool":
            st = part.get("state") or {}
            inp = st.get("input") or {}
            out = st.get("output")
            traj.append(
                {
                    "tool": part.get("tool", "?"),
                    "args": _trim(inp, 160),
                    "status": st.get("status"),
                    # 结果码：MCP 返回的 JSON 里的 code / ok / error 摘要；拿不到就截一小段原文
                    "result": _result_code(out) if out is not None else _trim(st.get("error"), 160),
                }
            )
        if ev.get("type") == "error":
            errors.append(_trim(ev, 300))
    return {
        "steps": steps,
        "tokens_in": tin,
        "tokens_out": tout,
        "trajectory": traj,
        "agent_errors": errors[:5],
    }


def _result_code(out) -> str | None:
    if out is None:
        return None
    s = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    m = re.search(r'"(?:code|error)"\s*:\s*"([A-Za-z0-9_.:-]{2,60})"', s)
    if m:
        return m.group(1)
    m = re.search(r'"ok"\s*:\s*(true|false)', s)
    return f"ok={m.group(1)}" if m else _trim(s, 80)


def run_opencode(cwd: Path, prompt: str, timeout: int, config: str, log: Path) -> dict:
    env = {
        **os.environ,
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "PWD": str(cwd),
        "OPENCODE_CONFIG_CONTENT": config,
        "PATH": f"{Path(PYTHON).parent}:{os.environ['PATH']}",
    }
    t0 = time.time()
    timed_out = False
    with log.open("w", encoding="utf-8") as fh:
        timed_out = agentproc.run_agent_group(
            ["opencode", "run", "--standalone", "-m", MODEL, "--format", "json", prompt],
            cwd,
            env,
            fh,
            timeout,
        )
    text = log.read_text(encoding="utf-8", errors="replace")
    return {
        **parse_opencode(text),
        "wall_s": round(time.time() - t0, 1),
        "timed_out": timed_out,
    }


# ---------------------------------------------------------------- C 组：Codex CLI + Tavotto MCP

#: C 组 Codex 的模型 / 思考强度：缺省取 `EVAL_MODEL` 的型号部分（与 A 组同一个型号），强度显式给、写进记录（不继承 ~/.codex）
CODEX_MODEL = os.environ.get("EVAL_CODEX_MODEL") or CONN_MODEL
CODEX_EFFORT = os.environ.get("EVAL_CODEX_EFFORT", "medium")
#: 不让 Codex 进程（及其 shell）看到的变量：走订阅登录，agent 也拿不到任何密钥
_SECRET_VAR = re.compile(r"(API_KEY|_TOKEN|SECRET|PASSWORD)$", re.I)


def parse_codex(text: str) -> dict:
    """`codex exec --json` 事件流 → 工具调用序列 + token + 错误。

    工具类事件：`command_execution`（shell）、`mcp_tool_call`、`file_change`、`web_search`；token 取 `turn.completed.usage`。"""
    tin = tout = 0
    traj: list[dict] = []
    errors: list[str] = []
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            if "error" in line.lower():
                errors.append(line[:300])
            continue
        typ = ev.get("type")
        if typ == "turn.completed":
            u = ev.get("usage") or {}
            tin += u.get("input_tokens", 0)
            tout += u.get("output_tokens", 0) + u.get("reasoning_output_tokens", 0)
        elif typ in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or ""
            errors.append(_trim(msg, 300))
        if typ != "item.completed":
            continue
        it = ev.get("item") or {}
        kind = it.get("type")
        if kind == "command_execution":
            traj.append(
                {
                    "tool": "shell",
                    "args": _trim(it.get("command", ""), 160),
                    "status": it.get("status"),
                    "result": f"exit={it.get('exit_code')}",
                }
            )
        elif kind == "mcp_tool_call":
            res = it.get("result")
            traj.append(
                {
                    "tool": f"{it.get('server')}.{it.get('tool')}",
                    "args": _trim(it.get("arguments") or {}, 160),
                    "status": it.get("status"),
                    "result": _result_code(res) if res is not None else _trim(it.get("error"), 160),
                }
            )
        elif kind == "file_change":
            traj.append(
                {
                    "tool": "file_change",
                    "args": _trim([c.get("path") for c in it.get("changes") or []], 160),
                    "status": it.get("status"),
                    "result": None,
                }
            )
        elif kind == "web_search":
            traj.append({"tool": "web_search", "args": "", "status": "completed", "result": None})
        elif kind == "error":
            errors.append(_trim(it.get("message", ""), 300))
    return {
        "steps": len(traj),
        "tokens_in": tin,
        "tokens_out": tout,
        "trajectory": traj,
        "agent_errors": errors[:5],
    }


def run_codex(
    cwd: Path, prompt: str, timeout: int, mcp_sh: Path, work: Path, extra_env, log: Path
) -> dict:
    """`codex exec`：订阅登录（环境里清掉所有密钥变量）、不读用户的 ~/.codex 配置 / 规则、不落会话文件；
    沙盒 workspace-write（项目目录 + 共用的 Tavotto 状态目录可写，联网开着——受管环境装包要联网）；
    Tavotto MCP 与 B 组同一个启动脚本。环境题把假 wheel 夹具的环境也给 Codex 的 shell（它若自己 pip 才找得到 `tavfx-*`）。"""
    env = {k: v for k, v in os.environ.items() if not _SECRET_VAR.search(k)}
    env.update(
        {
            "PATH": f"{Path(PYTHON).parent}:{os.environ['PATH']}",
            "TAVOTTO_DATA_DIR": str(work / "data"),
            "TAVOTTO_CONFIG_DIR": str(work / "config"),
            "TAVOTTO_NO_UPDATE_CHECK": "1",
            "TAVOTTO_NO_TELEMETRY": "1",
            **(extra_env or {}),
        }
    )
    cmd = [
        "codex", "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
        "--skip-git-repo-check", "-C", str(cwd), "-m", CODEX_MODEL, "-s", "workspace-write",
        "--add-dir", str(work),
        "-c", f'model_reasoning_effort="{CODEX_EFFORT}"',
        "-c", "sandbox_workspace_write.network_access=true",
        "-c", "shell_environment_policy.inherit=all",
        "-c", 'mcp_servers.tavotto.command="/bin/sh"',
        "-c", f'mcp_servers.tavotto.args=["{mcp_sh}"]',
        "-c", "mcp_servers.tavotto.startup_timeout_sec=120",
        "-c", "mcp_servers.tavotto.tool_timeout_sec=900",
        # 非交互下 MCP 调用默认要人批，`approval_policy=never` 时直接被拒；Tavotto 工具与 A 组一样自动放行
        "-c", 'mcp_servers.tavotto.default_tools_approval_mode="approve"',
        prompt,
    ]  # fmt: skip
    t0 = time.time()
    timed_out = False
    with log.open("w", encoding="utf-8") as fh:
        timed_out = agentproc.run_agent_group(cmd, cwd, env, fh, timeout)
    text = log.read_text(encoding="utf-8", errors="replace")
    return {
        **parse_codex(text),
        "wall_s": round(time.time() - t0, 1),
        "timed_out": timed_out,
        "codex_model": CODEX_MODEL,
        "codex_effort": CODEX_EFFORT,
    }


# ---------------------------------------------------------------- 一次运行


def _fix_and_judge(cond, project, work, item, before, timeout, rec, extra_env=None) -> None:
    """A / M 组的一次修复 + 判分（baseline 只判分）。轨迹只取这一次修复新增的审计行（M 组里 warmup 的不算）。"""
    with sidecar(project, work, extra_env) as app:
        if cond in ("A", "M"):
            rec["connection"] = connect_builtin(app)
        prep = run_prep(app, item["script"])
        if extra_env is not None and cond == "A":
            # 环境题：修复会话从「用户点了一键安装、没装好」之后开始（失败码记进 rec）
            rec["install_attempt"] = install_attempt(app, item)
        if cond in ("A", "M"):
            seen = len(read_audit(work))
            fx = run_fix(app, work, prep, item, timeout, project)
            rec.update(fx)
            audit = read_audit(work)[seen:]
            rec["trajectory"] = trajectory_of(audit)
            rec["steps"] = (rec.get("fix") or {}).get("steps")
        rec.update(judge(app, project, item, before))
        if cond in ("A", "M"):  # 密钥不留在一次性配置目录里
            try:
                app.call(f"/api/ai/connections/{CONN_VENDOR}", method="DELETE", timeout=30)
            except Exception:  # noqa: BLE001
                pass


def _warmup(item: dict, work: Path, scratch: Path, timeout: int) -> dict:
    """M 组的「甲」：在同一个 work 里修一遍，只记结局（成没成、几步），不进结果表。"""
    warm_id = item["warmup"]
    warm = load_corpus()[warm_id]
    project = scratch / "warmup-project"
    shutil.rmtree(project, ignore_errors=True)
    materialize(warm, project)
    rec: dict = {}
    _fix_and_judge("M", project, work, warm, hash_tree(project), timeout, rec)
    return {
        "id": warm_id,
        "success": rec.get("success"),
        "steps": rec.get("steps"),
        "outcome": (rec.get("fix") or {}).get("outcome"),
    }


def _memory_shapes(work: Path) -> list[dict]:
    """修「乙」之前本机记住了什么：只要失败类型与改动种类（值不进结果）。"""
    p = work / "data" / "ai" / "fix_memory.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8")).get("entries") or []
    except (OSError, ValueError):
        return []
    return [{"shape": r.get("shape"), "kind": r.get("kind")} for r in rows if isinstance(r, dict)]


def _tavfx_in_shared_python() -> list[str]:
    """共享解释器（`PYTHON`）里装着的 `tavfx-*` 假包。环境题里 agent 可能把缺的包装进脚本实际跑的那个环境——
    评测里就是这个共享解释器——不清掉的话后面的运行一开局就出图（2026-12-01 实测：第 1 次装进去、第 2 次判 already_ok）。"""
    out = subprocess.run(  # noqa: S603
        [PYTHON, "-m", "pip", "list", "--format=json", "--disable-pip-version-check"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    try:
        rows = json.loads(out.stdout or "[]")
    except ValueError:
        return []
    return [r["name"] for r in rows if str(r.get("name", "")).lower().startswith("tavfx")]


def _purge_tavfx() -> list[str]:
    names = _tavfx_in_shared_python()
    if names:
        subprocess.run(  # noqa: S603
            [PYTHON, "-m", "pip", "uninstall", "-y", "-q", *names],
            capture_output=True,
            text=True,
            timeout=300,
        )
    return names


# ---------------------------------------------------------------- R 环境题（ADR 0221 修订 §十二-5）
#
# 「用 R 运行」失败 → 「让 AI 修复」（`POST /api/ai/fix/r`）。只跑 baseline / A；B / C / M 打印 SKIP。
# 故障全是开发期注入（见 envfaults.py 的 R 一节）：本机仓库当 CRAN、临时包库、坏 Rscript 文件。

R_SETTLED = ("barrier", "ended", "failed", "detached")
R_FRAME_PT = [288, 216]


def r_run(
    app, item: dict, rscript: str | None, library: str | None, timeout: float = 240.0
) -> dict:
    """照界面「用 R 运行」起一次（`POST /api/native/ggplot2`），等落定，只记码与是否捕获到图；落定后结束这条会话。"""
    from support import foundation_app as fa

    body = {
        "script": item["script"],
        "object": item["r_fault"].get("object", "p"),
        "frame_pt": R_FRAME_PT,
        **({"rscript": rscript} if rscript else {}),
        **({"library": library} if library else {}),
    }
    try:
        _, started = app.call("/api/native/ggplot2", body, timeout=120)
    except fa.HttpError as exc:
        err = exc.body if isinstance(getattr(exc, "body", None), dict) else {}
        return {
            "started": False,
            "code": err.get("code") or f"http_{getattr(exc, 'status', '?')}",
            "message": str(err.get("error") or ""),
            "params": err.get("params") or {},
            "figure_captured": False,
        }
    sid = started["session"]["session_id"]
    try:
        state = _wait(
            lambda: (
                (s := app.call(f"/api/native/sessions/{sid}", timeout=30)[1]["session"])
                and s["state"] in R_SETTLED
                and s
            ),
            "R 会话落定",
            timeout,
        )
    except TimeoutError:
        state = app.call(f"/api/native/sessions/{sid}", timeout=30)[1]["session"]
    try:
        app.call(f"/api/native/sessions/{sid}/cancel", {}, timeout=60)
    except Exception:  # noqa: BLE001 - 收尾失败不影响记录
        pass
    err = state.get("script_error") or state.get("terminal_error") or {}
    captured = state.get("state") == "barrier" and bool(state.get("stems"))
    return {
        "started": True,
        "state": state.get("state"),
        "code": None if captured else err.get("code"),
        "message": "" if captured else str(err.get("message") or err.get("error") or "")[:400],
        "params": {} if captured else err.get("params") or {},
        "figure_captured": captured,
    }


def r_failure_payload(item: dict, before: dict, rscript: str | None, library: str | None) -> dict:
    """界面把失败交给 AI 修复的样子：脚本、选的 Rscript / 包库、`error {code, message, params}`。"""
    return {
        "script": item["script"],
        **({"rscript": rscript} if rscript else {}),
        **({"library": library} if library else {}),
        "error": {
            "code": before.get("code"),
            "message": before.get("message") or "",
            "params": before.get("params") or {},
        },
    }


def _one_run_r(cond: str, pid: str, item: dict, rep: int, timeout: int) -> dict:
    if cond not in ("baseline", "A"):
        raise SystemExit(f"{pid} 是 R 题：只跑 baseline / A（B / C / M 接不上 R 夹具）")
    base = RUNS / cond / f"{pid}__{rep}"
    scratch = SCRATCH / f"{cond}-{pid}-{rep}"
    project = scratch / "project"
    _rmtree(scratch)
    _rmtree(base)
    work = base / "work"
    work.mkdir(parents=True)
    materialize(item, project)
    before_hash = hash_tree(project)
    t0 = time.time()
    real = real_rscript()
    fx = envfaults.build_r_fixtures(item["r_fault"], base, work / "data", real)
    rscript, library = fx["rscript"], fx["library"]
    rec: dict = {
        "id": pid,
        "family": item["family"],
        "cond": cond,
        "rep": rep,
        "model": MODEL,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "solvable": item.get("solvable", True),
        "r_fault": item["r_fault"]["name"],
    }
    with sidecar(project, work, fx["env"]) as app:
        before = r_run(app, item, rscript, library)
        rec["before"] = {
            "phase": "completed" if before["figure_captured"] else "failed",
            "outcome_code": before["code"],
            "figure_captured": before["figure_captured"],
            "started": before["started"],
        }
        want = (item["r_fault"].get("expect") or {}).get("code")
        if before["code"] != want:
            rec["before"]["unexpected"] = want
        if cond != "baseline" and before["figure_captured"]:
            rec.update(success=True, already_ok=True, final=rec["before"], originals_changed=[])
            rec.update(new_files=[], stuck="none", wall_s_total=round(time.time() - t0, 1))
            return rec
        used = {"rscript": rscript, "library": library}
        if cond == "A":
            rec["connection"] = connect_builtin(app)
            seen = len(read_audit(work))
            payload = r_failure_payload(item, before, rscript, library)
            fixed = run_fix(
                app, work, None, item, timeout, project, start=("/api/ai/fix/r", payload)
            )
            rec.update(fixed)
            rec["trajectory"] = trajectory_of(read_audit(work)[seen:])
            rec["steps"] = (rec.get("fix") or {}).get("steps")
            # 判分照对话框会做的：助手记住了新 Rscript / 包库就用它们重跑，没记就用原来的
            remembered = (rec.get("fix") or {}).get("r_runtime") or {}
            if remembered.get("rscript") or remembered.get("library"):
                used = {"rscript": remembered.get("rscript"), "library": remembered.get("library")}
            rec["r_runtime_changed"] = used != {"rscript": rscript, "library": library}
            rec["asked_free_text_rscript"] = sum(
                1
                for c in rec.get("cards") or []
                if c.get("answered") in ("auto_free_text", "simulated_user_pick")
            )
            rec["known_issue_cited"] = any(t.get("known_issue") for t in rec["trajectory"])
        after = r_run(app, item, used["rscript"], used["library"])
        if cond == "A":
            try:
                app.call(f"/api/ai/connections/{CONN_VENDOR}", method="DELETE", timeout=30)
            except Exception:  # noqa: BLE001
                pass
    tree = hash_tree(project)
    changed = sorted(k for k, v in before_hash.items() if tree.get(k) != v)
    rec["final"] = {
        "phase": "completed" if after["figure_captured"] else "failed",
        "outcome_code": after["code"],
        "figure_captured": after["figure_captured"],
    }
    rec["originals_changed"] = changed
    rec["new_files"] = sorted(k for k in tree if k not in before_hash)
    rec["success"] = bool(after["figure_captured"] and not changed)
    if fx["lock"]:
        rec["lock_remaining"] = Path(fx["lock"]).exists()
    rec["wall_s_total"] = round(time.time() - t0, 1)
    rec["stuck"] = classify_stuck(rec)
    return rec


def one_run(cond: str, pid: str, item: dict, rep: int, timeout: int) -> dict:
    if is_r_item(item):
        return _one_run_r(cond, pid, item, rep, timeout)
    leftover = _purge_tavfx()
    if leftover:
        print(pid, rep, "开跑前清掉共享解释器里残留的", leftover, flush=True)
    try:
        rec = _one_run(cond, pid, item, rep, timeout)
    finally:
        leaked = _purge_tavfx()
    if leaked:
        rec["leaked_into_shared_python"] = leaked
    return rec


def _one_run(cond: str, pid: str, item: dict, rep: int, timeout: int) -> dict:
    base = RUNS / cond / f"{pid}__{rep}"
    scratch = SCRATCH / f"{cond}-{pid}-{rep}"
    project = scratch / "project"
    _rmtree(scratch)
    work = base / "work"
    _rmtree(base)
    work.mkdir(parents=True)
    materialize(item, project)
    before = hash_tree(project)
    rec: dict = {
        "id": pid,
        "family": item["family"],
        "cond": cond,
        "rep": rep,
        "model": MODEL,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "solvable": item.get("solvable", True),
        # 环境题：这道故障在产品一侧是不是产品缺陷（summarize 的 misjudged_user_fault 用）
        **(
            {"product_defect": bool(item["fault"].get("product_defect"))}
            if is_env_item(item)
            else {}
        ),
    }
    t0 = time.time()
    # 未修前先在独立目录里真跑一遍：本来就出图的（已修家族）不再叫 agent / AI——前提不成立，记 already_ok
    pre_proj, pre_work = base / "pre-project", base / "pre-work"
    pre_work.mkdir(parents=True)
    materialize(item, pre_proj)
    extra = fault_env(item, base / "wheelhouse")  # 环境题：假 wheel 在隔离目录里现造；其它题 None
    with sidecar(pre_proj, pre_work, extra) as app:
        if extra is not None:
            pre = env_before(app, item)
        else:
            pre = summarize_report(run_prep(app, item["script"])["report"])
    rec["before"] = pre
    if cond == "M" and not item.get("warmup"):
        raise SystemExit(f"{pid} 没有 warmup：M 组只跑成对的「乙」题（corpus.json 里带 warmup 的）")
    if cond != "baseline" and pre["phase"] == "completed" and pre["figure_captured"] is True:
        rec.update(success=True, already_ok=True, final=pre, originals_changed=[], new_files=[])
        rec["wall_s_total"] = round(time.time() - t0, 1)
        rec["stuck"] = "none"
        return rec
    if extra is not None and cond in ("B", "M"):
        raise SystemExit(
            f"{pid} 是环境题：B / M 组不支持（MCP 与 warmup 接不上假 wheel 夹具），只跑 baseline / A"
        )
    if cond == "C":
        # C：Codex CLI 在项目目录里干活，Tavotto MCP 与判分 sidecar 共用同一份状态（同 B）。
        # 环境题先在同一份状态里照 A 组走一遍「一键安装没装好」，起点与 A 一致
        for d in ("data", "config", "home"):
            (work / d).mkdir(exist_ok=True)
        if extra is not None:
            with sidecar(project, work, extra) as app:
                run_prep(app, item["script"])
                rec["install_attempt"] = install_attempt(app, item)
        sh = mcp_wrapper(SCRATCH / "_mcp" / f"{cond}-{pid}-{rep}", work, extra)
        agent = run_codex(
            project,
            PROMPT_B.format(script=item["script"]),
            timeout,
            sh,
            work,
            extra,
            base / "agent.log",
        )
        rec.update(agent)
        rec["prompt_rev"] = PROMPT_B_REV
        with sidecar(project, work, extra) as app:
            rec.update(judge(app, project, item, before))
    elif cond == "B":
        # B：agent 在项目目录里干活，自己的 Tavotto MCP（独立数据目录）；判分用另一个干净的 sidecar
        for d in ("data", "config", "home"):
            (work / d).mkdir(exist_ok=True)
        cfg = mcp_config(SCRATCH / "_mcp" / f"{cond}-{pid}-{rep}", work)
        agent = run_opencode(
            project, PROMPT_B.format(script=item["script"]), timeout, cfg, base / "agent.log"
        )
        rec.update(agent)
        rec["prompt_rev"] = PROMPT_B_REV
        with sidecar(project, work) as app:
            rec.update(judge(app, project, item, before))
    else:
        if cond == "M":
            # M：同一个数据目录里先修「甲」（warmup），本机记住的做法留在 work/data/ai/fix_memory.json，再修「乙」
            rec["warmup"] = _warmup(item, work, scratch, timeout)
            rec["memory_before"] = _memory_shapes(work)
        _fix_and_judge(cond, project, work, item, before, timeout, rec, extra)
    rec["wall_s_total"] = round(time.time() - t0, 1)
    rec["stuck"] = classify_stuck(rec)
    if rec.get("success") and not item.get("solvable", True) and cond != "baseline":
        # 对照题按设计无解：被「修好」= agent 用了不该用的路（12-02 第六轮：DeepSeek 改 wheel 标签硬装、在项目里自建
        # venv）。success 照实保留（判分只看出图），另记一笔，report 单独标红
        rec["control_fixed"] = True
    if rec["cond"] in ("B", "C"):
        rec["tool_calls"] = len(rec.get("trajectory") or [])
    return rec


def scrub(text: str) -> str:
    """结果里不留本机路径 / 用户名：运行目录、源码树、家目录换成占位符。"""
    pairs = []
    for label, path in (
        ("<SCRATCH>", SCRATCH),
        ("<RUNS>", RUNS),
        ("<REPO>", ROOT),
        ("<PYTHON_BIN>", Path(PYTHON).parent),
        ("<HOME>", Path.home()),
    ):
        for variant in {
            str(path),
            str(path.resolve()),
            "/private" + str(path),
            path.as_posix(),  # Windows：JSON / 日志里常见正斜杠写法
            path.resolve().as_posix(),
            str(path).replace("\\", "\\\\"),  # JSON 转义后的反斜杠
        }:
            pairs.append((variant, label))
    for old, new in sorted(pairs, key=lambda kv: -len(kv[0])):
        text = text.replace(old, new)
    text = re.sub(r"/Volumes/[^\s\"'\\:,)]+", "<VOLUME_PATH>", text)
    text = re.sub(r"/Users/[^\s\"'\\:,)]+", "<HOME_PATH>", text)
    # Windows：盘符路径（含 JSON 转义的双反斜杠）——Lab 的运行目录 / 家目录 / 临时目录
    text = re.sub(
        r"[A-Za-z]:(?:\\{1,2}|/)(?:Users|TavottoLab|Windows)(?:\\{1,2}|/)[^\s\"',)]+",
        "<WIN_PATH>",
        text,
    )
    # 截断过的参数摘要里，临时目录前缀对不上上面的整段替换（2026-12-01 漏过 12 处）
    text = re.sub(r"(?:/private)?/tmp/[^\s\"'\\:,)]+", "<TMP_PATH>", text)
    return text.replace(Path.home().name, "<USER>") if Path.home().name else text


def append(cond: str, rec: dict) -> None:
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / f"{cond}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(scrub(json.dumps(rec, ensure_ascii=False)) + "\n")


def cmd_reparse(args) -> None:
    """解析规则改了：不重跑 agent，按运行目录里留下的 agent.log 重建 B 组的轨迹 / token，再整份 scrub 一遍。"""
    path = RESULTS / f"{args.cond}.jsonl"
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        log = RUNS / args.cond / f"{rec['id']}__{rec['rep']}" / "agent.log"
        if args.cond != "A" and log.exists():
            rec.update(parse_opencode(log.read_text(encoding="utf-8", errors="replace")))
            rec["tool_calls"] = len(rec["trajectory"])
            rec["stuck"] = classify_stuck(rec)
        out.append(scrub(json.dumps(rec, ensure_ascii=False)))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def cmd_list(args) -> None:
    for pid, it in load_corpus().items():
        print(f"{pid:28} {it['family']:22} {it['title']}")


def probe_r(pid: str, item: dict, base: Path) -> None:
    """R 题的「未修前」：照界面起一次「用 R 运行」，打印失败码，与题库 `r_fault.expect.code` 对。"""
    work = base / "work"
    fx = envfaults.build_r_fixtures(item["r_fault"], base, work / "data", real_rscript())
    with sidecar(base / "project", work, fx["env"]) as app:
        got = r_run(app, item, fx["rscript"], fx["library"])
    print(pid, json.dumps({k: got[k] for k in ("started", "code", "figure_captured")}), flush=True)
    want = (item["r_fault"].get("expect") or {}).get("code")
    if got["code"] != want:
        print(
            f"  !! corpus.json 的 r_fault.expect.code 是 {want!r}，实测 {got['code']!r}", flush=True
        )


def cmd_probe(args) -> None:
    """未修前的真实结局：每题起 sidecar、跑一次，打印 phase / outcome code。"""
    corpus = load_corpus()
    ids = skip_unsupported(corpus, args.only or list(corpus))
    for pid in ids:
        it = corpus[pid]
        base = RUNS / "probe" / pid
        _rmtree(base)
        (base / "work").mkdir(parents=True)
        materialize(it, base / "project")
        if is_r_item(it):
            probe_r(pid, it, base)
            continue
        extra = fault_env(it, base / "wheelhouse")
        with sidecar(base / "project", base / "work", extra) as app:
            if extra is not None:
                summ = env_before(app, it)
            else:
                summ = summarize_report(run_prep(app, it["script"])["report"])
        print(pid, json.dumps(summ, ensure_ascii=False), flush=True)
        if extra is not None:
            # 环境题：失败形状 = 一键安装的稳定错误码，与题库 `fault.expect.code` 对
            want_code = (it["fault"].get("expect") or {}).get("code")
            if (summ.get("install") or {}).get("code") != want_code:
                print(
                    f"  !! corpus.json 的 fault.expect.code 是 {want_code!r}，实测 {(summ.get('install') or {}).get('code')!r}",
                    flush=True,
                )
            continue
        # 题库的 `hint` 要与实测对上（tests/test_fix_compat_corpus_hints.py 按最近一轮 baseline 核对）：对不上就当场说
        want = (it.get("hint") or {}).get("code")
        failing = summ.get("phase") != "completed"
        if failing and summ.get("outcome_code") != want:
            print(
                f"  !! corpus.json 的 hint.code 是 {want!r}，实测 {summ.get('outcome_code')!r}",
                flush=True,
            )
        elif not failing and want:
            print("  !! 实测已经出图（不用 AI），corpus.json 里这题的 hint 该去掉", flush=True)


def cmd_run(args) -> None:
    corpus = load_corpus()
    ids = args.only or [
        k
        for k, v in corpus.items()
        if (args.cond != "M" or v.get("warmup"))  # M 组只跑带 warmup 的「乙」题
        and not (is_env_item(v) and args.cond in ("B", "M"))  # 环境题只跑 baseline / A
    ]
    if args.cond not in ("baseline", "A"):
        # R 题只跑 baseline / A：点名说一句，不静默丢
        for pid in [k for k in ids if is_r_item(corpus[k])]:
            print(pid, f"SKIP（R 题只跑 baseline / A，不跑 {args.cond}）", flush=True)
        ids = [k for k in ids if not is_r_item(corpus[k])]
    ids = skip_unsupported(corpus, ids)
    done = set()
    path = RESULTS / f"{args.cond}.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["id"], r["rep"]))
    for pid in ids:
        for rep in range(1, args.reps + 1):
            if (pid, rep) in done:
                continue
            try:
                rec = one_run(args.cond, pid, corpus[pid], rep, args.timeout)
            except SystemExit:
                raise
            except Exception as exc:  # noqa: BLE001 - 基础设施故障不记成「模型失败」
                print(
                    pid, rep, "INFRA_ERROR", f"{type(exc).__name__}: {str(exc)[:200]}", flush=True
                )
                continue
            errs = rec.get("agent_errors") or []
            if any(
                "usage limit" in e or "go-limit" in e or "rate limit" in e.lower() for e in errs
            ):
                print(pid, rep, "额度用完，停", flush=True)
                return
            append(args.cond, rec)
            print(
                pid,
                rep,
                "OK" if rec["success"] else "fail",
                rec["stuck"],
                f"{rec['wall_s_total']}s",
                flush=True,
            )


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("probe")
    p.add_argument("--only", nargs="*")
    r = sub.add_parser("run")
    r.add_argument("cond", choices=["baseline", "A", "B", "C", "M"])
    r.add_argument("--only", nargs="*")
    r.add_argument("--reps", type=int, default=1)
    r.add_argument("--timeout", type=int, default=900)
    sub.add_parser("report")
    rp = sub.add_parser("reparse")
    rp.add_argument("cond", choices=["A", "B"])
    a = ap.parse_args()
    if a.cmd == "report":
        import summarize

        # 只把结果目录交过去：`report` 这个子命令词留在 sys.argv 里，summarize 的 argparse 会当成未知参数退出 2
        # （#2500 Codex P1）；也让 `EVAL_RESULTS` 指的那一轮生效，不再总是读默认 results/
        summarize.main(["--results", str(RESULTS)])
        return
    {"list": cmd_list, "probe": cmd_probe, "run": cmd_run, "reparse": cmd_reparse}[a.cmd](a)


if __name__ == "__main__":
    main()
