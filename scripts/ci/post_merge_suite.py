#!/usr/bin/env python3
"""合入后全套检查（post-merge suite）：从 ci.yml 生成镜像 workflow 与「应有多少格」清单。

为什么是生成而不是手抄：ci.yml 里的重型 job 只在 `merge_group` / `full-ci` 上跑，条件写在每个 job 的
`if:` 里，4000 多行的 ci.yml 又被 `tests/test_merge_queue_workflows.py` 逐字钉住，不能为了多开一个
触发点去改它。这里把 15 个 job 的**块原文**（步骤、矩阵、超时、权限）原样搬进
`.github/workflows/post-merge-suite.yml`，只做下面这些**有名字的**改写，别的一个字不动：

* 整行注释删掉（`run: |` 这类块标量里的原样保留）——ci.yml 只改注释时不必重新生成；
* `if:` 换成「plan 说要跑」；`needs:` 去掉 `docs-scope`、加上 `plan`；
* `backend-platforms` 按系统拆成两个 job：macOS 那个排在其他 macOS 腿之后、`max-parallel` 限到
  `MACOS_BACKEND_PARALLEL`，整套同时占用的 macOS 不超过 `MACOS_BUDGET` 台（合并队列要用剩下的）；
* macOS 后端恢复成**全集**：合并组那条命令里的 `--defer-files=…` 删掉、片数回到 `MACOS_FULL_SHARDS`
  ——合并组挪走的那些文件，这里是它们在 macOS 上唯一跑到的地方；
* `upload-artifact` 一律 `overwrite: true`——「只重跑失败的部分」时同一个 run 里名字已被第一次尝试占用；
* `actions/*@vN` 这类浮动标签换成提交 SHA（顶部 `ACTION_PINS`，值取自本仓库其他 workflow 已在用的 SHA）；
* `frontend` 的「功能登记表条目不许消失」那一步，base 取被测提交自己、标签取 `null`：它是 PR diff 的门禁，
  合入后没有 diff 可判（带 `feature:removal` 标签合法下线的条目不该在这里变红）；
* 删掉 merge_group 的「快速失败」步骤与它独占的 `actions: write`——这里的任何一片红了都要让其余片跑完。

生成物与 `ci.yml` 漂开就是红：`tests/test_post_merge_suite.py` 重新生成一遍逐字比对，
所以改 ci.yml 里这 15 个 job 的任何一行，都要 `python scripts/ci/post_merge_suite.py --write`。
同一次生成还产出 `post-merge-suite.expected.json`：每个 job 应有多少格、其中多少格在 macOS 上，
判定器（post_merge_verdict.py）用它认出「没跑 / 缺格」。

纯标准库，不用 PyYAML（与 tests/test_merge_queue_workflows.py 同一条纪律：只认本仓库的缩进形状，认不出就抛）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
HEAD_TEMPLATE = Path(__file__).resolve().parent / "post_merge_suite_head.yml"
OUT_YML = ROOT / ".github" / "workflows" / "post-merge-suite.yml"
OUT_EXPECTED = ROOT / ".github" / "post-merge-suite.expected.json"

MARKER = "# @@MIRRORED_JOBS@@"

#: 镜像哪些 job（顺序即输出顺序）。合并组今天跑、第 3 步可能要挪走的东西都在里面：
#: backend-fast 三个 Python 版本、backend-platforms 的 macOS 10 片与 Windows 20 片、
#: 前端 / e2e / 打包 / 桌面壳。不含 PR 专属的（CLA、发行说明、docs-scope、cancel-superseded）、
#: 两个 Gate、push main 的两个 job、Intel 打包补跑两个（红了由判定器按「同一提交只重跑失败的」统一处理）。
SELECTED = (
    "python-lint",
    "invariants",
    "backend-fast",
    "backend-platforms",
    "compat-smoke",
    "frontend",
    "frontend-test",
    "plugin-candidate",
    "workerd",
    "vecops",
    "desktop-shell",
    "package",
    "windows-exe-smoke",
    "macos-app-smoke",
    "posix-e2e",
)

#: 整套同时占用的 macOS 上限，与其中后端分片能占几台。
MACOS_BUDGET = 5
MACOS_BACKEND_PARALLEL = 5
MACOS_BACKEND_ID = "backend-platforms-macos"
#: 合并组的 macOS 不跑只起渲染进程的那批后端测试（片数更少）；这里跑全集，片数单独定。
MACOS_FULL_SHARDS = 10
_DEFER_LINE = re.compile(
    r"^ +\$\{\{ matrix\.os == 'macos-latest' && '--defer-files=[\w./-]+' \|\| '' \}\}$"
)
#: macOS 后端排在这些 macOS 腿之后（它们一轮只跑一次、合计 4 台）。
MACOS_OTHER_JOBS = ("desktop-shell", "package", "macos-app-smoke")

#: 不进镜像的 ci.yml job，各写一句为什么。`test_every_ci_job_is_mirrored_or_excused` 要求
#: SELECTED ∪ EXCUSED == ci.yml 的全部 job：新增一个 job，必须当场表态镜像还是豁免。
EXCUSED = {
    "cancel-superseded": "只对 PR 有意义",
    "cla-check": "PR / 队列候选的贡献者协议，main 上的提交早已通过",
    "cla-stale-failfast": "只服务 merge_group 的陈旧组",
    "release-note-gate": "核的是 PR 自己的发行说明片段",
    "docs-scope": "PR 改了哪些文件的分类；这里没有 PR，一律按「全套」",
    "package-rescue": "合并组里 Intel 失联的补跑；这里统一由判定器「同一提交只重跑失败的一次」处理",
    "package-retry": "同上",
    "ci-fast-gate": "三个 required Gate 之一，只给 PR / 队列用；这里的判定器是 post_merge_verdict.py",
    "ci-integration-gate": "同上",
    "main-landing-audit": "push main 的落地审计，本来就在 main 上跑",
    "cache-seed": "push main 的缓存种子，非门禁",
}

#: 浮动标签 → 提交 SHA。取本仓库其他 workflow 已在用的同一 SHA（`test_actions_are_pinned_…` 核对）；
#: 只有 actions/cache 仓库里没有钉过的先例，取的是 v5 标签当时指向的提交（v5.1.0，2026-12-22 用 API 核过）。
ACTION_PINS = {
    "actions/checkout@v5": "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09",
    "actions/setup-python@v6": "ece7cb06caefa5fff74198d8649806c4678c61a1",
    "actions/upload-artifact@v6": "b7c566a772e6b6bfb58ed0dc250532a479d7789f",
    "actions/download-artifact@v7": "37930b1c2abaa49bbe596cd826c3c89aef350131",
    "actions/setup-node@v6": "249970729cb0ef3589644e2896645e5dc5ba9c38",
    "pnpm/action-setup@v6": "0977fd99725f1db4007ccb2928dbb4e90d06cc86",
    "Swatinem/rust-cache@v2": "6323deb102c322ba6fcbdcafc7e3dddab59af2b6",
    "dtolnay/rust-toolchain@stable": "4360b52568e2003a75bf9bc1d59f33a8e3fc893c",
    "actions/cache@v5": "caa296126883cff596d87d8935842f9db880ef25",
}

#: 条件：plan 决定要跑，并且是 main 上的那份 workflow（手动派发到别的分支一律不跑）。
IF_EXPR = "${{ github.ref == 'refs/heads/main' && needs.plan.outputs.run == 'true' }}"
#: macOS 后端另带 `!cancelled()`：前面那几条 macOS 腿红了，它照样要跑。
IF_AFTER = (
    "${{ !cancelled() && github.ref == 'refs/heads/main' && needs.plan.outputs.run == 'true' }}"
)

_JOB_HEADER = re.compile(r"^  ([a-z][a-z0-9-]*):\s*$")


class MirrorError(Exception):
    """ci.yml 的形状变了、认不出：宁可当场抛，也不生成一份看似正确的错镜像。"""


# ── 切块 ────────────────────────────────────────────────────────────────


def split_jobs(ci_text: str) -> dict[str, list[str]]:
    """`jobs:` 之下每个 job 的行（去掉块尾属于下一个 job 的横幅注释与空行）。"""
    lines = ci_text.splitlines()
    try:
        start = lines.index("jobs:")
    except ValueError:
        raise MirrorError("ci.yml 里没有顶格的 `jobs:`") from None
    heads = [
        (i, m.group(1)) for i in range(start + 1, len(lines)) if (m := _JOB_HEADER.match(lines[i]))
    ]
    if not heads:
        raise MirrorError("`jobs:` 下一个 job 都没切出来")
    blocks: dict[str, list[str]] = {}
    for n, (i, name) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        block = lines[i:end]
        while block and (not block[-1].strip() or re.match(r"^  #", block[-1])):
            block.pop()
        blocks[name] = block
    return blocks


def job_ids(ci_text: str) -> list[str]:
    return list(split_jobs(ci_text))


# ── 改写 ────────────────────────────────────────────────────────────────


_BLOCK_SCALAR = re.compile(r"^\s*(?:- )?(?:[\w.-]+:)?\s*[|>][+-]?\s*(?:#.*)?$")


def _strip_comments(job: str, block: list[str]) -> list[str]:
    """删掉整行注释与连续空行；块标量（`run: |`、`if: >-`）里的行一个不动。"""
    out: list[str] = []
    inside: int | None = None
    for line in block:
        indent = len(line) - len(line.lstrip(" "))
        if inside is not None:
            if not line.strip() or indent > inside:
                out.append(line)
                continue
            inside = None
        if line.lstrip().startswith("#"):
            continue
        if not line.strip() and (not out or not out[-1].strip()):
            continue
        out.append(line)
        if _BLOCK_SCALAR.match(line):
            inside = indent + (2 if line.lstrip().startswith("- ") else 0)
    while out and not out[-1].strip():
        out.pop()
    return out


def _overwrite_uploads(job: str, block: list[str]) -> list[str]:
    out: list[str] = []
    pending = False
    for line in block:
        if pending and re.match(r"^      - ", line):
            raise MirrorError(f"{job}: upload-artifact 步骤没有 `with:`")
        if "uses: actions/upload-artifact@" in line:
            pending = True
        out.append(line)
        if pending and line == "        with:":
            out.append("          overwrite: true")
            pending = False
    if pending:
        raise MirrorError(f"{job}: upload-artifact 步骤没有 `with:`")
    return out


def _set_matrix(job: str, block: list[str], os_name: str, shards: list[int]) -> list[str]:
    start = block.index("      matrix:")
    end = start + 1
    while end < len(block) and (not block[end].strip() or block[end].startswith("        ")):
        end += 1
    matrix = [
        "      matrix:",
        f"        os: [{os_name}]",
        f"        shard: [{', '.join(map(str, shards))}]",
    ]
    return block[:start] + matrix + block[end:]


def _full_macos_backend(block: list[str], merge_group_shards: int) -> list[str]:
    """合并组的减量改写回全集：删掉 `--defer-files` 那一行，命令里 macOS 的片数换成全集的片数。
    两处各必须恰好一处——认不出就抛，绝不生成一份仍带着名单的「全套」。"""
    job = "backend-platforms"
    deferred = [i for i, ln in enumerate(block) if _DEFER_LINE.match(ln)]
    old = f"matrix.os == 'macos-latest' && {merge_group_shards} ||"
    counts = [i for i, ln in enumerate(block) if "--shard=" in ln and old in ln]
    if len(deferred) != 1 or len(counts) != 1:
        raise MirrorError(
            f"{job}: 认不出合并组的 macOS 减量写法（{len(deferred)} / {len(counts)}）"
        )
    out = list(block)
    out[counts[0]] = out[counts[0]].replace(
        old, f"matrix.os == 'macos-latest' && {MACOS_FULL_SHARDS} ||"
    )
    del out[deferred[0]]
    if any("--defer-files" in ln for ln in out):
        raise MirrorError(f"{job}: 还有别处带着 --defer-files")
    return out


def _split_platforms(block: list[str]) -> dict[str, list[str]]:
    """`backend-platforms` → Windows（原 id）与 macOS（限流）两个 job；片号从原矩阵算出来。"""
    job = "backend-platforms"
    shards: dict[str, list[int]] = {}
    for cell in matrix_cells(block):
        shards.setdefault(cell["os"], []).append(int(cell["shard"]))
    if set(shards) != {"macos-latest", "windows-latest"}:
        raise MirrorError(f"{job}: 系统集合变了：{sorted(shards)}——按系统拆分要跟着改")
    for os_name, got in shards.items():
        if sorted(got) != list(range(1, len(got) + 1)):
            raise MirrorError(f"{job}: {os_name} 的片号不是 1..N：{got}")
    block = _full_macos_backend(block, len(shards["macos-latest"]))
    windows = _set_matrix(job, block, "windows-latest", sorted(shards["windows-latest"]))
    mac = _set_matrix(job, block, "macos-latest", list(range(1, MACOS_FULL_SHARDS + 1)))
    mac[mac.index(f"  {job}:")] = f"  {MACOS_BACKEND_ID}:"
    mac.insert(mac.index("      matrix:"), f"      max-parallel: {MACOS_BACKEND_PARALLEL}")
    at = mac.index(f"    if: {IF_EXPR}")
    mac[at] = f"    if: {IF_AFTER}"
    needs = next(i for i, ln in enumerate(mac) if ln.startswith("    needs: ["))
    deps = mac[needs].removeprefix("    needs: [").removesuffix("]").split(", ")
    mac[needs] = f"    needs: [{', '.join(deps + list(MACOS_OTHER_JOBS))}]"
    return {job: windows, MACOS_BACKEND_ID: mac}


def _replace_if_and_needs(job: str, block: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    seen_if = seen_needs = False
    while i < len(block):
        line = block[i]
        if line.startswith("    if:"):
            seen_if = True
            i += 1
            while i < len(block) and (block[i].startswith("      ") or not block[i].strip()):
                i += 1
            out.append(f"    if: {IF_EXPR}")
            continue
        m = re.match(r"^    needs: \[(.*)\]\s*$", line)
        if m:
            seen_needs = True
            deps = [d.strip() for d in m.group(1).split(",") if d.strip()]
            deps = ["plan"] + [d for d in deps if d != "docs-scope"]
            out.append(f"    needs: [{', '.join(deps)}]")
        elif line.startswith("    needs:"):
            raise MirrorError(f"{job}: needs 不是单行 `[a, b]` 写法：{line!r}")
        else:
            out.append(line)
        i += 1
    if not seen_if:
        raise MirrorError(f"{job}: 没有 job 级 `if:`，认不出入口条件")
    if not seen_needs:
        # 没有 needs 的 job（python-lint）：紧跟在 if 之后补一行
        at = next(k for k, ln in enumerate(out) if ln.startswith("    if:"))
        out.insert(at + 1, "    needs: [plan]")
    return out


def _pin_actions(job: str, block: list[str]) -> list[str]:
    out = []
    for line in block:
        m = re.match(r"^(\s*(?:- )?uses: )([A-Za-z0-9_./-]+)@(\S+)(\s*)$", line)
        if not m:
            if re.search(r"\buses: [A-Za-z0-9_./-]+@", line):
                raise MirrorError(f"{job}: 认不出的 uses 写法：{line!r}")
            out.append(line)
            continue
        prefix, repo, ref, _ = m.groups()
        if re.fullmatch(r"[0-9a-f]{40}", ref):
            out.append(line)
            continue
        key = f"{repo}@{ref}"
        sha = ACTION_PINS.get(key)
        if sha is None:
            raise MirrorError(f"{job}: {key} 没有登记 SHA（ACTION_PINS）")
        out.append(f"{prefix}{repo}@{sha} # {ref}")
    return out


def _drop_anchor(job: str, block: list[str]) -> list[str]:
    """`steps: &x` 的锚点只给被排除的补跑 job 引用；留着 actionlint 报「定义了没用」。"""
    return [re.sub(r"^(    steps:) &[\w-]+\s*$", r"\1", ln) for ln in block]


def _drop_quick_fail(job: str, block: list[str]) -> list[str]:
    """删掉 merge_group 的「快速失败」步骤（取消整个 run），以及随之无用的 `actions: write`。"""
    out: list[str] = []
    i = 0
    dropped = False
    while i < len(block):
        line = block[i]
        if line.startswith("      - name: merge_group 快速失败"):
            dropped = True
            i += 1
            while i < len(block) and (block[i].startswith("        ") or not block[i].strip()):
                i += 1
            continue
        out.append(line)
        i += 1
    if dropped:
        out = [ln for ln in out if ln.rstrip() != "      actions: write"]
    while out and not out[-1].strip():
        out.pop()
    return out


def _frontend_base(job: str, block: list[str]) -> list[str]:
    if job != "frontend":
        return block
    text = "\n".join(block)
    old_base = (
        "BASE_SHA: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.sha"
        " || github.event.merge_group.base_sha }}"
    )
    old_labels = (
        "LABELS: ${{ github.event_name == 'pull_request' && toJSON(github.event.pull_request.labels.*.name)"
        " || 'null' }}"
    )
    for old in (old_base, old_labels):
        if text.count(old) != 1:
            raise MirrorError(f"frontend: 功能登记表那一步的写法变了，认不出：{old[:40]}…")
    text = text.replace(old_base, "BASE_SHA: ${{ needs.plan.outputs.base_sha }}")
    text = text.replace(old_labels, "LABELS: 'null'")
    return text.split("\n")


def mirror_job(job: str, block: list[str]) -> list[str]:
    block = _strip_comments(job, block)
    block = _replace_if_and_needs(job, block)
    block = _pin_actions(job, block)
    block = _drop_anchor(job, block)
    block = _drop_quick_fail(job, block)
    block = _frontend_base(job, block)
    return _overwrite_uploads(job, block)


def mirror(ci_blocks: dict[str, list[str]]) -> dict[str, list[str]]:
    """镜像后的全部 job（含拆分）。"""
    out: dict[str, list[str]] = {}
    for job in SELECTED:
        block = mirror_job(job, ci_blocks[job])
        out.update(_split_platforms(block) if job == "backend-platforms" else {job: block})
    return out


#: 镜像里仍留着的事件字段引用——逐个说明为什么无害；多出一个就红，逼人看一眼。
ALLOWED_EVENT_REFS = {
    # 协议模型报告里记 PR head；这里没有 PR，为空即可（`or None`）。
    "github.event.pull_request.head.sha": {"invariants"},
    # 插件候选清单里的审计字段 event=<事件名>，如实写 schedule / workflow_dispatch。
    "EVENT: ${{ github.event_name }}": {"frontend"},
}


def leftover_event_refs(mirrored: dict[str, list[str]]) -> dict[str, set[str]]:
    """镜像后的每个 job 里还出现的 `github.event.*` / `github.event_name` 引用 → 出现在哪些 job。"""
    found: dict[str, set[str]] = {}
    for job, block in mirrored.items():
        for line in block:
            if "github.event" not in line or line.lstrip().startswith("#"):
                continue
            if line.startswith("    if:"):
                continue
            for key in ALLOWED_EVENT_REFS:
                if key in line:
                    found.setdefault(key, set()).add(job)
                    break
            else:
                found.setdefault(line.strip(), set()).add(job)
    return found


# ── 矩阵展开（只认本仓库用到的写法）──────────────────────────────────────


def _split_flow(body: str) -> dict[str, str]:
    cell: dict[str, str] = {}
    for part in re.findall(r'[\w-]+\s*:\s*(?:"[^"]*"|\'[^\']*\'|[^,]+)', body):
        k, _, v = part.partition(":")
        cell[k.strip()] = v.strip().strip("\"'")
    return cell


def matrix_cells(block: list[str]) -> list[dict[str, str]]:
    """job 的 matrix 展开后的每一格（含 exclude；值里带 `${{` 的 exclude 行在非 PR 事件上什么都不去掉，跳过）。
    没有 matrix 就是一格空字典。"""
    try:
        m = next(i for i, ln in enumerate(block) if ln == "      matrix:")
    except StopIteration:
        return [{}]
    body: list[str] = []
    for ln in block[m + 1 :]:
        if ln.strip() and not ln.startswith("        "):
            break
        if ln.lstrip().startswith("#"):
            continue
        body.append(ln)
    axes: dict[str, list[str]] = {}
    includes: list[dict[str, str]] = []
    excludes: list[dict[str, str]] = []
    section = None
    for ln in body:
        if not ln.strip():
            continue
        top = re.match(r"^        ([\w-]+):\s*(.*)$", ln)
        if top:
            key, rest = top.groups()
            if key in ("include", "exclude") and not rest:
                section = key
                continue
            section = None
            lst = re.fullmatch(r"\[(.*)\]", rest.strip())
            if not lst:
                raise MirrorError(f"matrix 轴的写法认不出：{ln!r}")
            axes[key] = [v.strip().strip("\"'") for v in lst.group(1).split(",") if v.strip()]
            continue
        row = re.match(r"^          - \{(.*)\}\s*$", ln)
        if row and section:
            cell = _split_flow(row.group(1))
            (includes if section == "include" else excludes).append(cell)
            continue
        raise MirrorError(f"matrix 里认不出的一行：{ln!r}")
    cells: list[dict[str, str]] = [{}]
    for key, values in axes.items():
        cells = [{**c, key: v} for c in cells for v in values]
    if axes:
        rules = [r for r in excludes if not any("${{" in v for v in r.values())]
        cells = [c for c in cells if not any(r.items() <= c.items() for r in rules)]
    if includes:
        if axes:
            raise MirrorError("同时有轴和 include：本仓库没有这种写法，不猜它的语义")
        cells = includes
    if not cells:
        raise MirrorError("matrix 展开后一格都没有")
    return cells


def _job_field(block: list[str], key: str) -> str | None:
    for ln in block:
        m = re.match(rf"^    {key}:\s*(.*?)\s*$", ln)
        if m:
            value = re.sub(r"\s+#.*$", "", m.group(1))
            return value.strip("\"'")
    return None


def job_label(job: str, block: list[str]) -> str:
    """jobs API 里这个 job（各格）的显示名前缀：`name:` 里 `${{` 之前的部分，没有 name 就是 job id。"""
    name = _job_field(block, "name")
    if name is None:
        return job
    return name.split("${{", 1)[0].rstrip().rstrip("(").rstrip()


def expected_manifest(mirrored: dict[str, list[str]]) -> dict:
    jobs = []
    for job, block in mirrored.items():
        cells = matrix_cells(block)
        runs_on = _job_field(block, "runs-on") or ""
        macos = 0
        for cell in cells:
            target = cell.get("os") if "matrix.os" in runs_on else runs_on
            if target and "macos" in target:
                macos += 1
        entry = {
            "id": job,
            "label": job_label(job, block),
            "cells": len(cells),
            "macos_cells": macos,
        }
        if job in ("backend-platforms", MACOS_BACKEND_ID):
            # 两个 job 显示名同前缀，靠系统名区分
            entry["prefix"] = f"backend-platforms ({cells[0]['os']},"
        jobs.append(entry)
    return {
        "_doc": "由 scripts/ci/post_merge_suite.py 生成，勿手改；判定器据此认「缺格 / 没跑」。",
        "jobs": jobs,
    }


# ── 生成 ────────────────────────────────────────────────────────────────


def render(ci_text: str, head_text: str) -> tuple[str, str]:
    """返回 (workflow 文本, expected.json 文本)。"""
    if MARKER not in head_text:
        raise MirrorError(f"头部模板里缺 {MARKER}")
    blocks = split_jobs(ci_text)
    missing = [j for j in SELECTED if j not in blocks]
    if missing:
        raise MirrorError(f"ci.yml 里已经没有这些 job：{missing}")
    mirrored = mirror(blocks)
    body = "\n\n".join("\n".join(block) for block in mirrored.values())
    workflow = head_text.replace(MARKER, body, 1)
    if not workflow.endswith("\n"):
        workflow += "\n"
    manifest = json.dumps(expected_manifest(mirrored), ensure_ascii=False, indent=2) + "\n"
    return workflow, manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="重新生成并写入两个文件")
    mode.add_argument("--check", action="store_true", help="只核对，不一致就退出 1")
    args = ap.parse_args(argv)
    workflow, manifest = render(
        CI_YML.read_text(encoding="utf-8"), HEAD_TEMPLATE.read_text(encoding="utf-8")
    )
    if args.write:
        OUT_YML.write_text(workflow, encoding="utf-8", newline="\n")
        OUT_EXPECTED.write_text(manifest, encoding="utf-8", newline="\n")
        print(f"已写入 {OUT_YML.relative_to(ROOT)} 与 {OUT_EXPECTED.relative_to(ROOT)}")
        return 0
    stale = [
        p.relative_to(ROOT).as_posix()
        for p, want in ((OUT_YML, workflow), (OUT_EXPECTED, manifest))
        if not p.is_file() or p.read_text(encoding="utf-8") != want
    ]
    if stale:
        print(
            f"与 ci.yml 不一致：{stale}。运行 python scripts/ci/post_merge_suite.py --write",
            file=sys.stderr,
        )
        return 1
    print("镜像与 ci.yml 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
