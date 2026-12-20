"""会在 Windows 上跑的步骤，用了 bash 写法就必须写明 `shell: bash`。

Windows runner 的默认 shell 是 pwsh。#3083 把三平台共用的 sidecar 构建步骤改成 bash 写法、没写 shell，
PR 的 CI 不跑发行构建，直到 1.0.3 演练才在 Windows 腿上以 ParserError 失败。
"""

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"

# pwsh 解析不了、或含义不同的 bash 写法（行首）：if [ … / fi / set -e… / for …; do / NAME=值 / 行尾反斜杠续行
BASH_ONLY = re.compile(r"(?m)^\s*(?:if \[|fi\b|set -[a-z]|for .*; do\b|[A-Za-z_]\w*=)|\\$")
NOT_WINDOWS = re.compile(r"runner\.os == '(?:macOS|Linux)'|runner\.os != 'Windows'")


def _default_shell(node: dict) -> str | None:
    return ((node.get("defaults") or {}).get("run") or {}).get("shell")


def offenders(workflow: dict) -> list[str]:
    found = []
    for job_id, job in (workflow.get("jobs") or {}).items():
        where = f"{job.get('runs-on')} {(job.get('strategy') or {}).get('matrix')}"
        if "windows" not in where.lower():
            continue
        default = _default_shell(job) or _default_shell(workflow)
        for step in job.get("steps") or []:
            cond = str(step.get("if") or "")
            # 带 `||` 的条件不能靠其中一支排除 Windows
            if NOT_WINDOWS.search(cond) and "||" not in cond:
                continue
            if not (step.get("shell") or default) and BASH_ONLY.search(step.get("run") or ""):
                found.append(f"{job_id} / {step.get('name')}")
    return found


def test_windows_steps_with_bash_syntax_declare_bash():
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert files
    bad = {
        p.name: o for p in files if (o := offenders(yaml.safe_load(p.read_text(encoding="utf-8"))))
    }
    assert not bad, f"这些步骤会在 Windows 的 pwsh 里跑 bash 写法，请写明 `shell: bash`：{bad}"


def test_sidecar_build_step_declares_bash():
    """点名事故那一步：改名 / 搬走都要有人重新看一眼。"""
    jobs = yaml.safe_load((WORKFLOWS / "desktop-tauri.yml").read_text(encoding="utf-8"))["jobs"]
    steps = [
        s for s in jobs["build"]["steps"] if "build_desktop.py --skip-tauri" in (s.get("run") or "")
    ]
    assert [s.get("shell") for s in steps] == ["bash"]


@pytest.mark.parametrize(
    ("step", "bad"),
    [
        ({"run": 'if [ "$A" = 1 ]; then\n  echo\nfi'}, True),
        ({"run": 'if [ "$A" = 1 ]; then\n  echo\nfi', "shell": "bash"}, False),
        ({"run": "set -euo pipefail", "if": "runner.os == 'macOS' && env.X != ''"}, False),
        ({"run": "set -euo pipefail", "if": "runner.os == 'macOS' || env.X != ''"}, True),
        ({"run": "python build.py --clean"}, False),
        ({"run": '$ErrorActionPreference = "Stop"\ncargo install x `\n  --locked'}, False),
    ],
)
def test_detector(step, bad):
    job = {
        "runs-on": "${{ matrix.os }}",
        "strategy": {"matrix": {"os": ["windows-latest"]}},
        "steps": [step],
    }
    assert bool(offenders({"jobs": {"b": job}})) is bad
