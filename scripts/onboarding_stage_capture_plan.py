"""新手引导舞台夹具抓取（ADR 0229）助手一站：在隔离数据目录里出一份**示例**建议方案，交给抓取用的真窗口按真路径出卡。

示例内容与舞台运行时同一个出处：`tavotto.engine.onboardingstage.pick_example`（后端 `/api/onboarding-stage/suggest` 也只用它），
方案走插件同一条流水线（`tavotto_mcp.bridge.suggest_plan` → `changeplan.host_proposal` / `realize` / `build_plan` / `save`），
不经任何模型；候选图由本机引擎真画。

抓取窗口是普通工作台（不是舞台），所以这里出的方案要让窗口的 Agent 方案发现（ADR 0217 §五）读进来：脚本路的子图能按插件真流程绑定；
数据出图建出来的子图带 `figureOrigin`、插件按设计不让绑定（`composed_from_snapshot`），这时会话不绑定地打开、出完方案后把
「绑定到哪张子图」的几项改成窗口里那张子图——只在抓取时这样做，舞台运行时走 `/api/onboarding-stage/suggest`，不经这里。

只对 `STAGE_DATA_ROOT` 下的隔离数据目录运行（`TAVOTTO_DATA_DIR` 必须在它下面），不碰真实数据。
用法：STAGE_DATA_ROOT=<隔离目录> TAVOTTO_DATA_DIR=<它>/data python scripts/onboarding_stage_capture_plan.py <项目目录> '<子图 JSON>'
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "codex-plugin" / "mcp")]


def _guard() -> None:
    root = os.environ.get("STAGE_DATA_ROOT")
    data = os.environ.get("TAVOTTO_DATA_DIR")
    if not root or not data or not Path(data).resolve().is_relative_to(Path(root).resolve()):
        raise SystemExit("只对隔离数据目录运行：TAVOTTO_DATA_DIR 必须在 STAGE_DATA_ROOT 下面")


def _force_utf8() -> None:
    """Windows 上流不是真控制台时会退回系统区域编码：把 stdout / stderr 都钉成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main() -> int:
    _force_utf8()
    _guard()
    from tavotto.engine import changeplan as cp, onboardingstage as stage
    from tavotto_mcp import bridge as br

    project = Path(sys.argv[1])
    panel = json.loads(sys.argv[2])
    target = str(project / (panel.get("script") or "tavotto_figures/kinetics_figure.py"))
    forged = False
    try:
        opened = br.open_figure(target, layout=panel["layout"], panel=panel["id"])
    except br.BridgeError:
        opened = br.open_figure(target, bind=False)
        forged = True
    sid = opened["session_id"]
    try:
        if forged:
            br.apply_overrides(sid, panel["overrides"], user_authorized=True)
        todo = stage.pick_example(br.get_session(sid).manifest)
        r = br.suggest_plan(
            sid, [{k: v for k, v in todo.items() if k != "short"}], user_request="示例"
        )
        pid = br.project_id(br.get_session(sid).project)
        stem = br.get_session(sid).stem
    finally:
        br.close_session(sid)
    if forged:
        path = cp.plan_dir(pid, r["plan_id"]) / "plan.json"
        plan = json.loads(path.read_text(encoding="utf-8"))
        plan["base"]["target"] = panel["fileId"]
        plan["agent"] = {
            "session": sid,
            "stem": stem,
            "panel": panel["id"],
            "layout": panel["layout"],
            "at": time.time(),
        }
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    out = {
        "plan_id": r["plan_id"],
        "project": pid,
        "bound": not forged,
        "short": todo.get("short"),
        "results": r["results"],
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
