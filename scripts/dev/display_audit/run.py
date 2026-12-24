"""一键跑：取证 + 引擎清单（并行）→ 界面取样（并行分片）→ 比对。只报告，不改任何东西。

退出码：查出不一致不算失败（清单在 `findings.json`）；取证、取样跑不起来，或校准漏检，才是非零。

    python scripts/dev/display_audit/run.py --python <科学栈解释器> --out <目录> [--corpus] [脚本::入口 ...]

不带 `--corpus` 只跑校准图、正常对照和组合图；带上则再扫 tests/compat 的语料与不变式夹具。
带 `--edits` 改查「改过之后」：对代表图一次改一个属性，见 `edits.py`。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # Windows 默认代码页写不出中文
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def node_env() -> dict[str, str]:
    """Node 25 起自带的 webstorage 会顶掉 jsdom 的 localStorage；更早的 Node 没有这个问题，也不一定认这个开关。"""
    out = subprocess.run(["node", "--version"], capture_output=True, text=True, check=True).stdout
    new = int(out.lstrip("v").split(".")[0]) >= 25
    return {"NODE_OPTIONS": "--no-experimental-webstorage"} if new else {}


def corpus() -> list[str]:
    root = REPO / "tests" / "compat"
    seen: dict[str, str] = {}
    for c in json.loads((root / "manifest.json").read_text(encoding="utf-8"))["cases"]:
        seen.setdefault(c["script"], f"{root / c['script']}::{c.get('entry') or '__main__'}")
    return list(seen.values())


def parallel(cmds: list[tuple[list[str], dict]], logs: Path) -> list[int]:
    procs = []
    for i, (cmd, kw) in enumerate(cmds):
        log = open(logs / f"{Path(cmd[0]).name}-{i}.log", "w", encoding="utf-8")
        procs.append((subprocess.Popen(cmd, stdout=log, stderr=log, **kw), log))
    codes = []
    for p, log in procs:
        codes.append(p.wait())
        log.close()
    return codes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=os.environ.get("TAVOTTO_WORKER_PYTHON", sys.executable))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--corpus", action="store_true")
    ap.add_argument("--edits", action="store_true")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("scripts", nargs="*")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "findings.json").exists() or not out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error(f"{out} 非空，且不是本工具的旧输出")
    logs = out / "logs"
    logs.mkdir()
    names = ("cal_bad", "cal_good", "combo", *(["edits"] if a.edits else []))
    specs = a.scripts or [f"{HERE / 'figs' / n}.py::main" for n in names]
    if a.corpus:
        lib = logs / "invariants.py"
        sys.path.insert(0, str(REPO / "tests"))
        from support.invariant_figures import ENTRY, LIBRARY

        lib.write_text(LIBRARY, encoding="utf-8")
        specs += [f"{lib}::{ENTRY}", *corpus()]
    chunks = [c for c in (specs[i :: a.jobs] for i in range(a.jobs)) if c]
    env = {
        **os.environ,
        "TAVOTTO_NO_TELEMETRY": "1",
    }
    edits = [a.python, str(HERE / "edits.py")]
    take = (
        [[*edits, f"{i}/{a.jobs}", str(out), *specs] for i in range(a.jobs)]
        + [[*edits, "calibrate"]]
        if a.edits
        else [[a.python, str(HERE / "collect.py"), str(out), *c] for c in chunks]
    )
    codes = parallel([(cmd, {"env": env}) for cmd in take], logs)
    if any(codes):
        print(f"取证进程异常退出 {codes}，见 {logs}", file=sys.stderr)
        return 1
    node = node_env()
    vit = str(REPO / "web/node_modules/.bin/vitest")
    ui = [
        (
            [vit, "run", "src/components/inspector/displayAudit.dump.test.tsx"],
            {
                "cwd": REPO / "web",
                "env": {
                    **env,
                    "DISPLAY_AUDIT_DIR": str(out),
                    "DISPLAY_AUDIT_SHARD": f"{i}/{a.jobs}",
                    "VITEST_MAX_WORKERS": "1",
                    **node,
                },
            },
        )
        for i in range(a.jobs)
    ]
    codes = parallel(ui, logs)
    # 分片比图多时有的片是空的（0 个元素 = 该片判失败），只在缺结果时算错
    missing = [
        f.name
        for f in out.glob("*.json")
        if not f.name.endswith(".ui.json") and not f.with_name(f.stem + ".ui.json").exists()
    ]
    if missing:
        print(f"界面取样缺 {len(missing)} 份 {missing[:5]}，见 {logs}", file=sys.stderr)
        return 1
    judge = [*edits, "report"] if a.edits else [a.python, str(HERE / "compare.py")]
    return subprocess.run([*judge, str(out)]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
