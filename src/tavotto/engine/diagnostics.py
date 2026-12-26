"""一键诊断包：把排障需要的东西一次性收齐，并且**先脱敏再交出去**。

存在的理由：剩下那些没法提前覆盖的 bug，来回问十次（「你什么系统」「装的哪个
Python」「日志在哪」）才能定位一次。有了这个包，用户点一下、发过来，一次定位。

包里有什么：
    report.json   版本 / 系统 / 安装方式 / 数据目录 / 渲染解释器 / matplotlib /
                  端口 / AI CLI 探测结果 / 项目与注册表概况 / 最近错误
    app.log       最近若干行日志（取自 cache/diagnostics.log：模板原样、参数换形，见 ExportLogFormatter）
    config.json   用户配置（**密钥已抹掉**）

脱敏两件事，缺一不可：
    * 密钥：api_key / token / 形如 sk-… 的串一律换成 ***；
    * 个人路径：用户主目录换成 ~，用户名换成 <user>。
用户把包发到群里或贴进 issue 时，不该顺手泄露自己的密钥和目录结构。

纯标准库，Flask 父进程 import。
"""

from __future__ import annotations

import builtins
import dataclasses
import hashlib
import io
import json
import logging
import os
import platform
import re
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

from . import (
    ai_bridge,
    ai_history,  # noqa: F401 - import 时向 msixmigrate 登记历史库的「旧库多几条」计数（msix_legacy_history）
    bootstrap,
    cmddiag,
    config,
    depresolve,
    diagnostics_frontend,
    logsafe,
    msixbreakaway,
    msixmigrate,
    pool,
    projectenv,
    runtime,
    telemetry,
    updater,
)
from .diagnostictext import _digest, _redact_text, redact_text  # noqa: F401 - public compatibility

LOG_TAIL_LINES = 400
ERROR_TAIL = 30  # 报告里单列的最近错误条数
#: 报告里带几份 worker.log 的尾巴、每份多少行。渲染进程死在哪一句只有它知道
#: （app.log 里只有一句「渲染进程退出了」）——#435 的诊断包里 24 条错误全是空壳，
#: 正是因为这份日志不在包里。按 mtime 取最近的几份：用户报的问题就是最近发生的。
WORKER_LOG_FILES = 3
#: 报告里每份 worker.log 最多带多少行证据（按块截，见 `last_blocks_within`）。
WORKER_LOG_TAIL_LINES = 60
#: 抽证据之前先看日志的最后多少行。**必须比一段完整的 faulthandler 栈长**：先按 60 行
#: 截、再抽证据的话，一段 80 行的崩溃栈只剩帧行、没有头，状态机一条都不认，报告里
#: 就没有崩溃位置（评审 #443）。与 app.log 的 `LOG_TAIL_LINES` 同一个量级。
WORKER_LOG_SCAN_LINES = 400
#: 读文件时的字节上限（一份 worker.log 可能被脚本刷到几十 MB）。`_scan_start` 会从这一截
#: 里回溯到最近一个崩溃头，所以它要远大于一段完整的崩溃栈。
WORKER_LOG_SCAN_BYTES = 4 * 1024 * 1024
# 敏感判据要扫「这一代」的全部字节（提示行可能在诊断窗口之前），但必须有界：超出这个预算还没扫完
# 就按敏感处理（fail closed）。比诊断窗口大 4 倍：正常运行的一代远小于它
WORKER_LOG_SENSITIVE_SCAN_BYTES = 16 * 1024 * 1024

#: 诊断包整体格式的版本。**读包的人不该靠 Tavotto 版本号去猜 schema**
#: ——manifest.json 自报这个数。1 = 只有 report/app.log/config 的那一版；
#: 2 = 增加了 frontend-state.json / interaction-trace.jsonl / manifest.json；
#: 3 = report.json 的 project 段换形（#524）：去掉 `name`，`figures_dir` 只剩 `<project:哈希>`，
#: 新增 `location`，导出 / 备份 / 文档目录按段哈希——schema 2 的读法认不出这些，必须升号（#524 评审）。
#: 4 = report.json 的 project 段新增 `missing_dependencies`（最近几次缺依赖的现场：import 名、脚本哈希、
#: 当时的解释器来源、体检过的系统候选表、修复目标可用性；2026-09-28 Windows 实测诊断包说不清缺依赖）。
#: 5 = 新增 `task-diagnostics.json`（T04）：本项目最近几次任务（导出 / 准备 / 脚本试运行）在终局时冻结的白名单
#: 快照，失败在前；report.json 的形状没变，读不认识的文件的人忽略它即可。
#: 6 = report.json 的 project 段新增 `recent_runs`（本项目最近几次脚本运行 / 准备的结果分类：成功 / 失败 / 取消计数、
#: 稳定错误码计数、逐条的 outcome + error_code；2026-10 Windows 实测脚本跑失败多次，recent_errors / worker_logs /
#: missing_dependencies 全空）；缺依赖现场也开始覆盖试运行与准备两条路（此前只有渲染端点）。
#: 与 `web/src/diagnostics/types.ts` 的同名常量是严格同源对。
#: 8 = 发送包新增 `detail-…` / `optional-…` 条目与 manifest 的 `contains_detail` / `detail_files` / `detail_options` / `truncated`
#: （ADR 0118 修订 2026-10-13）；导出包的 report.json 与老文件一个字节没动，只有 manifest 多了这几个键。
#: 9 = 新增 `exec-traces.json`（ADR 0151 PR4）：本项目最近几次任务的执行追踪（层级阶段、耗时、稳定错误码、首个失败与
#: 归因摘要），出门前经 `exectrace_diag` 的独立白名单投影；report.json 形状没变，读不认识的文件的人忽略它即可。
#: 10 = report.json 新增顶层 `ai_probe`（AI 候选链探测摘要）与每个 agent 的 `readiness` / `readiness_detail` /
#: `broken_path`（托管 Codex 安装 PR）；旧读法忽略这些键即可，但换形必升号。
#: 11 = project.managed_environment_jobs: requested and observed installed package names and
#: versions, job outcomes and environment generation observations (user-authorized disclosure).
#: 12 = report.json 的 `system.has_package_identity`、`system.msix_breakaway`（闭集字符串）与 `paths.data_dir_under_packages` /
#: `paths.config_dir_under_packages`（三个 bool，MSIX 宿主下数据被重定向的分诊，#1574；不带用户名与包名）。
#: 13 = report.json 的 `system.msix_data_migration`（#1574 善后：包私有区旧数据补回真实目录的结果，闭集 `state`
#: none / partial / done + 几个计数与 `config_merged` 布尔；不带路径与包族名）。
#: 14 = report.json 顶层 `render_pool`（渲染池健康摘要：上限 / 存活 / 累计淘汰与冷启动 / 最近几次冷启动的分段毫秒；
#: `pool.health_snapshot()`，闭集字段，不带脚本名与路径，TVM-Y37X）。
#: 15 = report.json 的 project 段新增 `missing_commands`（脚本拉起外部命令却找不到可执行文件时的闭集事实：命令名白名单
#: 原样/其余哈希、渲染进程 PATH 上有没有、固定常见目录枚举里有没有、Homebrew keg 未链接布尔、PATH 形状；TVD-1FCJ）。
#: 16 = `project.managed_environment_jobs` 每条新增 `selftest`（worker 自检没过时的闭集形状：失败在哪一步、退出码、
#: worker 回的稳定错误码、`[structure]` 摘要与最深一帧引擎源码位置；不带报错文字与路径，TVD-JXMR）。
#: 17 = report.json 的 `system.msix_legacy_history`（#2282 已中招用户的补救 A：旧包私有区的历史库比真实目录那份多几条——
#: 每个旧包一项，闭集 `state` ok / timeout / error + 会话与请求账本的总数、缺数；只读两边、不带路径与包族名；
#: 非 Windows 为 `{"state": "not_windows"}`）。
#: 18 = `managed_environment_jobs[].selftest` 新增 `operations` 与 `fidelity`（自检被守卫判 `safe_file_operation_blocked`
#: 时拦下的是哪类操作、账本三档摘要；只有 `figcapture.BlockedFileOps` 的闭集枚举与计数，没有路径，TVD-FTH9）。
#: 19 = `managed_environment_jobs[]` 新增 `adopted_over_selftest`（布尔：这一代受管环境自检没过、但修复会话里用户看过
#: 「用你的脚本在里面跑出了图」后点头采用了它；ADR 0221 §四，只有真假值，没有路径与原文）。
#: 20 = 发送包新增 `detail-data-figure.json`（数据出图最近一次尝试：列名、类型与计数、分档、闭集码；没有单元格内容、文件名、路径，ADR 0231 一期）。
#: 21 = 发送包新增两个可选附件 `optional-prepare-log.zip`（整理会话的对话与脚本）与 `optional-data.zip`（数据文件整份原样），manifest 的 `detail_options` 多 `prepare_log` / `data_files` 两键（ADR 0231 二期）。
BUNDLE_SCHEMA_VERSION = 22
#: 两个子 schema 各自独立演进（ADR 0016 §20）。读取方**忽略不认识的字段**。
FRONTEND_SNAPSHOT_SCHEMA = 1
TRACE_SCHEMA = 1

_SECRET_KEYS = ("api_key", "token", "secret", "password", "auth")

#: 假名标识：不是密钥，但也不该被顺手复制进 issue 或群聊。
#: 它把这台机器的**全部**遥测事件串在一起——诊断包里带上它，等于把
#: 「这条 issue 的作者」和后台那串匿名行为对上号，而排障一次都用不到它。
#: 开关本身（enabled / consent）不脱敏：知道遥测开没开对排障是有用的。
_PSEUDONYM_KEYS = ("install_id", "anonymous_id", "distinct_id")

#: 用户自己的「东西清单」：项目名 + 路径逐条列着，对排障零帮助，
#: 对隐私却是实打实的暴露面（用户在往 issue 上贴自己所有课题的名字）。
#: 只留条数。当前打开的那个项目仍在 report.json 的 project 段里。
_USER_INVENTORY_KEYS = ("recent_projects", "pinned_projects", "projects")


def _root_variants(path: str) -> list[str]:
    """一条项目根在文本里可能的写法：原样、realpath（macOS 的 /tmp → /private/tmp、软链接）、
    Windows 的正斜杠写法。去掉末尾分隔符，免得 `…/paper` 与 `…/paper/` 各算一条。"""
    out: list[str] = []
    for cand in (path, os.path.realpath(path)):
        cand = cand.rstrip("/\\")
        if not cand:
            continue
        out.append(cand)
        if "\\" in cand:
            out.append(cand.replace("\\", "/"))
    return list(dict.fromkeys(out))


def project_roots(project: dict | None = None) -> list[tuple[str, str]]:
    """诊断包里要整体换掉的项目根：(文本里的写法, `<project:哈希>`)，长的在前。

    **项目路径是用户最私人的那段**：云盘目录名带邮箱、课题目录带人名和论文题目，而
    `_redact_text` 原本只把主目录换成 `~`，`~/Library/CloudStorage/坚果云-<邮箱>/…/<人名>/…`
    原样出门（2026-09-23 beta 诊断包实测）。当前项目 + 最近打开过的项目都换成同一个哈希记号：
    读包的人仍能对上「这几行说的是同一个项目」，项目叫什么、在哪一个字都不知道。
    """
    paths: list[str] = []
    if project and isinstance(project.get("figures_dir"), str):
        paths.append(project["figures_dir"])
    try:
        cfg = config.load()
        # 收藏与最近列表是同一种东西（用户自己的项目路径），两份都要换成记号
        for key in ("recent_projects", "pinned_projects"):
            paths += [e["path"] for e in cfg.get(key, [])]
    except Exception:  # noqa: BLE001 — 配置读不出来不该拖垮诊断
        pass
    out: list[tuple[str, str]] = []
    for path in dict.fromkeys(p for p in paths if p and os.path.isabs(p)):
        token = f"<project:{_digest(os.path.normcase(os.path.realpath(path)))}>"
        out += [(v, token) for v in _root_variants(path)]
    return sorted(out, key=lambda pair: len(pair[0]), reverse=True)


#: 键名以这些结尾的字符串值是**网址**：只留 `scheme://host[:port]`（`_url_fact`）。按出处放行——网址里
#: 凭据能藏在 userinfo、查询串（`?access_token=`）、片段（`#token=`）与路径段（`/v1/<key>/…`），
#: 按键名认密钥的脱敏器认不出它们（Codex #923 P2：自定义 AI 接口的 `base_url`）。
_URL_KEY_SUFFIXES = ("url", "uri", "endpoint")


def _url_fact(value: str) -> str:
    """网址 → `scheme://host[:port]`；没有 userinfo / 路径 / 查询串 / 片段。解析不出就 `url:<哈希>`。"""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(value.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        host, port, parts = None, None, None
    if parts is None or not host or parts.scheme not in ("http", "https", "ws", "wss"):
        return f"url:{hashlib.sha1(value.encode('utf-8', 'replace')).hexdigest()[:10]}"
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}" + (f":{port}" if port else "")


def _redact_obj(obj, roots: list[tuple[str, str]] | None = None):
    """结构化数据脱敏：按键名判定的敏感字段整体换掉，其余走文本规则（`roots` 同 `_redact_text`）。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k).lower()
            if any(s in key for s in _SECRET_KEYS) or key in _PSEUDONYM_KEYS:
                out[k] = "***" if v else v
            elif key.endswith(_URL_KEY_SUFFIXES) and isinstance(v, str) and v:
                out[k] = _url_fact(v)
            elif key in _USER_INVENTORY_KEYS:
                # 「用户还有哪些项目」是一份**目录清单**：每条都带项目名与路径，
                # 而排障一次都用不到它——要看的是**当前**这个项目（report.json
                # 的 project 段已经有了）。只留条数，清单本身不出门。
                out[k] = {"count": len(v)} if isinstance(v, (list, dict)) else v
            else:
                out[k] = _redact_obj(v, roots)
        return out
    if isinstance(obj, list):
        return [_redact_obj(v, roots) for v in obj]
    if isinstance(obj, str):
        return _redact_text(obj, roots)
    return obj


#: 路径出门时原样保留的段：Tavotto 自己起的目录名、解释器布局、系统的通用目录。其余一律 `seg:<哈希>`
_KNOWN_SEGMENTS = frozenset(
    {
        config.PROJECT_STORE_DIRNAME,
        "export",
        "exports",
        "canvases",
        "layouts",
        "original_backups",
        "cache",
        "tavotto",
        ".venv",
        "venv",
        "env",
        "bin",
        "Scripts",
        "lib",
        "site-packages",
        "python",
        "python3",
        "python.exe",
        "Users",
        "home",
        "Volumes",
        "Library",
        "CloudStorage",
        "Mobile Documents",
        "Documents",
        "Desktop",
        "Downloads",
        "tmp",
        "private",
        "var",
        "opt",
        "Applications",
        # 解释器的常见安装布局（缺依赖现场的系统候选表要让读的人认出「那是 WindowsApps 的
        # 占位 python3.EXE」「那是 pyenv 的 3.7.6」）：系统 / 发行版起的目录名，不是用户起的
        "AppData",
        "Local",
        "Roaming",
        "Microsoft",
        "WindowsApps",
        "Programs",
        "Program Files",
        "Program Files (x86)",
        "usr",
        "local",
        "Frameworks",
        "Python.framework",
        "Versions",
        "Current",
        "Cellar",
        "homebrew",
        ".pyenv",
        "pyenv",
        "versions",
        "shims",
        "miniconda3",
        "anaconda3",
        "miniforge3",
        "mambaforge",
        "envs",
    }
)
#: 解释器文件名 / 目录：`python3.EXE`、`pythonw.exe`、`Python37`、`python3.11`——固定词加至多三位数字。
#: **只在解释器布局的位置上**原样（上一段是 `_INTERPRETER_PARENTS` 之一、盘符或已原样的解释器目录：`bin/python3.11`、
#: `WindowsApps/python3.EXE`、`C:/Python37`、`Programs/Python/Python37`）；别处叫 `Python37` / `python911`
#: 的 Conda 环境、导出目录、课题文件夹照样哈希（Codex #708 P1）。不带数字的 `python` / `python3` 在
#: `_KNOWN_SEGMENTS` 里，哪里都原样——那几个词不带任何用户的信息。
_INTERPRETER_SEGMENT = re.compile(r"(?i)^python[w]?(?:\d{1,3}|\d\.\d{1,2})?(?:\.exe)?$")
_INTERPRETER_PARENTS = frozenset({"bin", "Scripts", "WindowsApps", "Programs", "Python"})
#: 纯版本号目录（`3.7.6`）：**只在解释器布局的版本位上**原样（`.pyenv/versions/3.7.6`、
#: `Python.framework/Versions/3.11`）。别处的 `12.34` / `3.7.6` 可能是用户起的名字（Conda 环境、导出目录、
#: 课题编号），照样哈希。
_VERSION_SEGMENT = re.compile(r"^\d{1,2}(?:\.\d{1,3}){1,2}$")
_VERSION_PARENTS = frozenset({"versions", "Versions"})
#: 「项目在云盘同步目录里」：同步冲突 / 按需下载的占位文件是一类常见故障，值得留一个布尔
_CLOUD_HINT = re.compile(
    r"CloudStorage|Mobile Documents|OneDrive|Dropbox|Google Drive|Nutstore|坚果云|iCloud", re.I
)


def _path_fact(value: str, roots: list[tuple[str, str]], *, interpreter: bool = False) -> str:
    """一条路径出门的样子：项目根 → `<project:…>`、主目录 → `~`，之后的每一段只有 `_KNOWN_SEGMENTS`
    里的名字原样，其余 `seg:<sha1 前 10 位>`——导出目录可以被用户改到 `~/Desktop/<论文题目>/`，只换主目录
    挡不住题目。

    `interpreter=True` 只给**体检过的候选解释器路径**（缺依赖现场的 `system_candidates`）：那时才认解释器
    布局上的 `Python37` / `python3.11` / `3.7.6`。导出 / 备份 / 文档目录、项目设置、日志里的路径一律不认——
    那些路径的每一段都可能是用户起的名字，`bin/`、`Python/` 这些父目录名同样可以是用户起的（Codex #708 P1
    第三轮：`~/Desktop/bin/Python911/out.pdf`），按位置判也挡不住。"""
    text = _redact_text(value, roots)
    out: list[str] = []
    for seg in re.split(r"[/\\]", text):
        keep = (
            seg in ("", "~", "<user>")
            or seg in _KNOWN_SEGMENTS
            or (
                interpreter
                and bool(out)
                and (
                    out[-1] in _INTERPRETER_PARENTS
                    or re.fullmatch(r"[A-Za-z]:", out[-1]) is not None
                    # 已原样的解释器目录之下（`Python37/pythonw.exe`）；被哈希的上一段是 `seg:…`，不匹配
                    or _INTERPRETER_SEGMENT.match(out[-1]) is not None
                )
                and _INTERPRETER_SEGMENT.match(seg) is not None
            )
            or (
                interpreter
                and bool(out)
                and out[-1] in _VERSION_PARENTS
                and _VERSION_SEGMENT.match(seg) is not None
            )
            or seg.startswith(("<project:", "seg:"))
            or "-acct:" in seg
            or re.fullmatch(r"[A-Za-z]:", seg) is not None
        )
        out.append(seg if keep else f"seg:{_digest(seg)}")
    return "/".join(out)


def _paths_in(obj, roots: list[tuple[str, str]]):
    """结构里凡是长得像绝对路径（或 `~` 开头）的字符串都走 `_path_fact`；其余原样交给后面的 `_redact_obj`。"""
    if isinstance(obj, dict):
        return {k: _paths_in(v, roots) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_paths_in(v, roots) for v in obj]
    if isinstance(obj, str) and (os.path.isabs(obj) or obj.startswith("~")):
        return _path_fact(obj, roots)
    return obj


def _project_section(project: dict | None, roots: list[tuple[str, str]]) -> dict:
    """report.json 的 project 段：**项目在哪、叫什么不出门**，对排障有用的事实留下。

    * `name`（项目目录名，常常就是论文题目 / 人名）去掉；
    * `figures_dir` 只剩 `<project:哈希>`，另给 `location`：在不在云盘同步目录、有没有非 ASCII
      字符、有没有空格——这三样是真实故障的来源（同步占位文件、编码、命令行引号），名字本身不是；
    * 导出 / 备份 / 文档目录与项目设置里的路径走 `_path_fact`。
    """
    if not project or not project.get("open"):
        return project or {"open": False}
    out = dict(project)
    out.pop("name", None)
    fig = out.get("figures_dir")
    if isinstance(fig, str):
        out["location"] = {
            "cloud_storage": bool(_CLOUD_HINT.search(fig)),
            "non_ascii": not fig.isascii(),
            "has_space": " " in fig,
        }
    for key in ("figures_dir", "export_dir", "backup_dir", "document_dir"):
        if isinstance(out.get(key), str):
            out[key] = _path_fact(out[key], roots)
    if isinstance(out.get("settings"), dict):
        out["settings"] = _paths_in(out["settings"], roots)
    if "missing_dependencies" in out:
        records = out.get("missing_dependencies")
        out["missing_dependencies"] = [
            _missing_dependency_for_export(r, roots)
            for r in (records if isinstance(records, list) else [])
            if isinstance(r, dict)
        ]
    if "missing_commands" in out:
        records = out.get("missing_commands")
        out["missing_commands"] = [
            _missing_command_for_export(r)
            for r in (records if isinstance(records, list) else [])
            if isinstance(r, dict)
        ][:8]
    if "managed_environment_jobs" in out:
        from . import envdiag

        rows = out.get("managed_environment_jobs")
        out["managed_environment_jobs"] = [
            envdiag._project(row)
            for row in (rows if isinstance(rows, list) else [])
            if isinstance(row, dict)
        ][:16]
    return out


# ---- 最近的缺依赖现场（bundle schema 4）----------------------------------------------------------
# 原值来自 `deprepair.recent_missing_dependencies`（渲染出错那一刻已经算好的结论，不重新体检）。
# 出门规则与日志的明文放行同一条：**按出处放行**——值是源码里某个闭集的成员才原样，其余哈希；
# 路径走 `_path_fact`（项目根 → 记号、主目录 → `~`、其余段只有已知布局名原样）。
#: 解释器来源（`pool.SOURCE_*`）
_DEP_SOURCES = frozenset(pool.SOURCE_LABELS)
#: 体检给出的全部 code：`projectenv` 里 `ERROR_*` 常量的值（源码里的闭集，不是按形状猜）
_DEP_CODES = frozenset(
    v for k, v in vars(projectenv).items() if k.startswith("ERROR_") and isinstance(v, str)
) | {pool.PROJECT_ENV_ALREADY_ATTEMPTED}
_DEP_SUPPORT = frozenset(
    {projectenv.SUPPORT_VERIFIED, projectenv.SUPPORT_UNVERIFIED, projectenv.SUPPORT_UNSUPPORTED}
)
#: 修复 offer 那几个字段（offer code / 目标 kind / 不可用原因 / 解析来源 / 钉住的来源）的闭集在
#: `deprepair` 里，而本模块不能 import 它（`deprepair` 的安装日志反过来用 `redact_text`，两边互相
#: import 会把 deprepair 拉进 diagnostics | telemetry | updater 那个登记过的环）。所以那几个值由
#: **产出方按自己的常量**放行（`deprepair._evidence_value`：不是自家常量的值在记录那一刻就换成
#: `str:<哈希>`）；这里只再验一道形状——小写标识符或 `str:<十六进制>`，其余一律再哈希一次。
_VETTED_VALUE = re.compile(r"^(?:[a-z][a-z0-9_]{0,63}|str:[0-9a-f]{10})$")


def _closed(value, allowed: frozenset) -> str:
    """闭集成员原样、空串原样，其余 `str:<sha1 前 10 位>`。"""
    text = str(value or "")
    if not text or text in allowed:
        return text
    return "str:" + _digest(text)


def _vetted(value) -> str:
    """产出方已按自家常量放行过的值（见 `_VETTED_VALUE`）：形状对原样，不对再哈希。"""
    text = str(value or "")
    if not text or _VETTED_VALUE.match(text):
        return text
    return "str:" + _digest(text)


def _version_for_export(value) -> str:
    text = str(value or "")
    if not text or isinstance(logsafe.version(text), logsafe.Plain):
        return text
    return "str:" + _digest(text)


def _import_name_for_export(name: str) -> str:
    """缺的 import 名：标准库 / 已知科学栈 / `depresolve` 的两张 curated 表里的名字原样，其余 `mod:<哈希>`。

    与 worker 证据块里加载器文案的规则同源（`_module_name_for_export`），多认的只有 curated 表——
    那是 Tavotto 源码里登记过的公开 PyPI 包名（`adjustText`），不会是用户的私有包名。"""
    text = str(name or "")
    if text in depresolve.CURATED or text in depresolve.SAME_NAME:
        return text
    return _module_name_for_export(text) if text else ""


def _missing_command_for_export(record: dict) -> dict:
    """一条「找不到外部命令」现场 → report.json 里的样子（`cmddiag`）。字段白名单，没有路径与用户文字：
    命令名在公开白名单里原样、其余 `cmd:<哈希>`（与缺依赖现场同一个 `_digest`）；目录只认 `cmddiag.dir_names()` 的枚举名。"""
    at = record.get("at")
    names = cmddiag.dir_names()
    name = str(record.get("command") or "")
    if name and name not in cmddiag.PUBLIC_COMMANDS:
        name = "cmd:" + _digest(name)
    has = record.get("path_has") if isinstance(record.get("path_has"), dict) else {}
    segments = record.get("path_segments")

    def _tri(key: str) -> bool | None:
        v = record.get(key)
        return None if v is None else bool(v)

    out = {
        "at": _iso(at) if isinstance(at, (int, float)) else "",
        "command": name,
        "on_path": bool(record.get("on_path")),
        "path": {
            "segments": segments if isinstance(segments, int) and segments >= 0 else 0,
            "has": {k: bool(v) for k, v in sorted(has.items()) if k in names},
        },
        "found_in": sorted(
            k for k in (record.get("found_in") or []) if isinstance(k, str) and k in names
        ),
        "keg_present": _tri("keg_present"),
        "keg_unlinked": _tri("keg_unlinked"),
    }
    if record.get("scan_truncated"):
        out["scan_truncated"] = True
    return out


def _missing_dependency_for_export(record: dict, roots: list[tuple[str, str]]) -> dict:
    """一条缺依赖现场 → report.json 里的样子。字段是白名单：原值里多出来的键一概不出门。"""
    at = record.get("at")
    offer = record.get("offer") if isinstance(record.get("offer"), dict) else None
    rounds = offer.get("rounds_remaining") if offer else None
    out = {
        "at": _iso(at) if isinstance(at, (int, float)) else "",
        "import_name": _import_name_for_export(record.get("module", "")),
        # 脚本名与日志里同一种写法（`file:<哈希>.py`），读的人能把两处对上，反推不回名字
        "script": _shorten_path_text(str(record["script"])) if record.get("script") else "",
        "python_source": _closed(record.get("python_source"), _DEP_SOURCES),
        "project_env_code": _closed(record.get("project_env_code"), _DEP_CODES),
        "system_candidates": [
            {
                "python": _path_fact(str(e.get("python") or ""), roots, interpreter=True)
                if e.get("python")
                else "",
                "source": _closed(e.get("source"), _DEP_SOURCES),
                "ok": bool(e.get("ok")),
                "code": _closed(e.get("code"), _DEP_CODES),
                "support": _closed(e.get("support"), _DEP_SUPPORT),
                "python_version": _version_for_export(e.get("python_version")),
                "matplotlib_version": _version_for_export(e.get("matplotlib_version")),
                "requested_module_ok": e.get("requested_module_ok")
                if isinstance(e.get("requested_module_ok"), bool)
                else None,
            }
            for e in (record.get("system") or [])
            if isinstance(e, dict)
        ],
        "repair": None,
    }
    if offer is not None:
        out["repair"] = {
            "code": _vetted(offer.get("code")),
            "resolution_source": _vetted(offer.get("resolution_source")),
            "installable": bool(offer.get("installable")),
            "rounds_remaining": rounds if isinstance(rounds, int) else None,
            "pinned_source": _closed(offer.get("pinned_source"), _DEP_SOURCES),
            "targets": [
                {
                    "kind": _vetted(t.get("kind")),
                    "available": t.get("available")
                    if isinstance(t.get("available"), bool)
                    else None,
                    "reason": _vetted(t.get("reason")),
                    "modifies_user_environment": bool(t.get("modifies_user_environment")),
                    "creates_environment": bool(t.get("creates_environment")),
                }
                for t in (offer.get("targets") or [])
                if isinstance(t, dict)
            ],
        }
    return out


#: 诊断包里的 `app.log` 与 report.json 的 `recent_errors` **只读这一份**（`cache/diagnostics.log`），
#: 不读 `cache/app.log`。那份是写给用户自己看的：日志参数原样（报错文字、脚本名、请求的查询串），
#: 窗口化打包下 stdout / stderr 也改道进去（`packaging/entry.py`）——事后在它身上做脱敏只能靠
#: 正则猜哪一段是用户的字（REL-05-B1：`引擎渲染失败: boom: 脚本执行失败: <用户 raise 的文字>`
#: 原样进了包）。这一份由 `ExportLogFormatter` 在**写入那一刻**从日志记录的结构生成，唯一的写入者
#: 是 `app.setup_logging` 挂上的那个 handler。
EXPORT_LOG_NAME = "diagnostics.log"


def _app_log_path() -> Path:
    """用户自己的完整日志（report.json 的 `paths.log` 告诉维护者去哪要）。"""
    return config.data_dir() / "cache" / "app.log"


def _log_path() -> Path:
    """进诊断包的那份日志。"""
    return config.data_dir() / "cache" / EXPORT_LOG_NAME


#: 模板（`record.msg`）可信的 logger：Tavotto 自己的（`tavotto` / `tavotto.*`，
#: `tests/test_diagnostics_log_privacy.py` 用 AST 看护每一处调用的模板都是字符串字面量）与
#: werkzeug（访问日志，模板是它源码里的常量）。其余第三方 logger 的模板不归我们管——
#: 它可能是 f-string 拼好的——只留级别与 logger 名，正文 `…`。
_TRUSTED_TEMPLATE_LOGGERS = ("tavotto", "werkzeug")
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
#: werkzeug 访问日志的请求行：路径换成 Flask 的**路由规则**（`/api/render`、
#: `/api/native/sessions/<session_id>`——代码里写的字符串），查询串一律不带；
#: 匹配不上任何路由（404 / 越界探测）的整段哈希（REL-05-B2）。
_REQUEST_LINE = re.compile(r"^([A-Z]{3,7}) (\S+) (HTTP/\d(?:\.\d)?)$")
#: 纯数字串（werkzeug 以字符串传状态码 / 字节数）与 `-`：与 int 参数同等对待。
_NUMERIC_TEXT = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$|^-$")
#: 异常的错误 code：小写标识符（`script_error`、`missing_dependency`）。
_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
#: 像文件名的参数（无空白、带扩展名或路径分隔符）走路径缩写（`…/file:<哈希>.py`），其余 `str:<哈希>`。
_FILE_LIKE_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")


class _ExportArg:
    """已换好形的日志参数：`%s` 与 `%r` 都打印同一段文字。"""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text

    __repr__ = __str__


def _exception_label(exc: BaseException) -> str:
    """异常参数 → 类型 + 错误 code（+ errno），**不带 message**。

    类型名按来历放行：`builtins` 原样；定义在 `tavotto` 包里的类原样（这是 Flask 进程里
    真实的类对象，用户脚本不在这个进程里跑，`__module__` 冒充不进来）；其余走与收尾行同一条
    `_exception_type_for_export`（点分名只留闭集里的包名，其余哈希）。"""
    cls = type(exc)
    module = cls.__module__ or ""
    if module == "builtins":
        label = cls.__name__
    elif module == "tavotto" or module.startswith("tavotto."):
        label = cls.__qualname__
    else:
        label = _exception_type_for_export(f"{module}.{cls.__qualname__}")
    code = getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        label += f"[{code}]"
    elif isinstance(code, str) and _ERROR_CODE.match(code):
        label += f"[{code}]"
    errno = getattr(exc, "errno", None)
    if isinstance(errno, int) and not isinstance(errno, bool):
        label += f"[errno={errno}]"
    return label


def _numeric_json(text: str) -> str | None:
    """`{"build_total_ms": 17.4, …}` 这种**键是标识符、值全是数**的 JSON 对象原样放行
    （渲染计时那一行；排「慢」要它）。别的 JSON 不认。"""
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    for key, value in obj.items():
        if not _ERROR_CODE.match(key):
            return None
        if value is None or isinstance(value, (bool, int, float)):
            continue
        return None
    return json.dumps(obj, sort_keys=True)


def _arg_for_export(value, route_of=None):
    """一个日志参数 → 出门的形态。**出门的每一段要么是数、要么是闭集成员、要么是哈希**。

    闭集成员由调用点用 `logsafe` 标出来（`known` / `known_each` / `route` / `version`，判据是值的
    出处）；没标的字符串一律按下面的规则缩写或哈希。"""
    if isinstance(value, logsafe.Plain):
        return _ExportArg(value.text)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, BaseException):
        return _ExportArg(_exception_label(value))
    if isinstance(value, os.PathLike):
        return _ExportArg(_path_arg(os.fspath(value)))
    if isinstance(value, dict):
        try:
            numeric = _numeric_json(json.dumps(value))
        except (TypeError, ValueError):
            numeric = None
        return _ExportArg(numeric or f"str:{_digest(repr(value))}")
    if not isinstance(value, str):
        return _ExportArg(f"str:{_digest(repr(value))}")
    text = _ANSI_ESCAPE.sub("", value)
    if not text or _NUMERIC_TEXT.match(text):
        return _ExportArg(text)
    request = _REQUEST_LINE.match(text)
    if request:
        method, target, proto = request.groups()
        rule = None
        if route_of is not None:
            try:
                rule = route_of(method, target.split("?", 1)[0])
            except Exception:  # noqa: BLE001 — 查不到路由就按「不认识」哈希
                rule = None
        return _ExportArg(f"{method} {rule or 'route:' + _digest(target)} {proto}")
    numeric = _numeric_json(text)
    if numeric is not None:
        return _ExportArg(numeric)
    if _is_absolute_path(text):
        return _ExportArg(_path_arg(text))
    if not re.search(r"\s", text) and ("/" in text or "\\" in text or _FILE_LIKE_EXT.search(text)):
        return _ExportArg(_shorten_path_text(text))
    return _ExportArg(f"str:{_digest(text)}")


#: 绝对路径参数在 diagnostics.log 里先**括起来原样存**（本机文件），出包那一刻由
#: `_export_log_lines` 换成 `_path_fact`：项目根 → 与 report.json 同一个 `<project:…>` 记号、
#: 主目录 → `~`、其余段只留 `_KNOWN_SEGMENTS`，别的 `seg:<哈希>`。写入时还不知道哪些是项目根。
#: 括号是**结构**：由这里写、只在这里写；路径自己带了括号字符的直接缩成哈希，不给它拆括号的机会。
_PATH_OPEN, _PATH_CLOSE = "⟦", "⟧"
_WRAPPED_PATH = re.compile(f"{_PATH_OPEN}([^{_PATH_OPEN}{_PATH_CLOSE}\n]*){_PATH_CLOSE}")


def _is_absolute_path(text: str) -> bool:
    return os.path.isabs(text) or re.match(r"^(?:[A-Za-z]:[\\/]|\\\\)", text) is not None


def _path_arg(raw: str) -> str:
    if not _is_absolute_path(raw) or any(c in raw for c in (_PATH_OPEN, _PATH_CLOSE, "\n", "\r")):
        return _shorten_path_text(raw)
    return f"{_PATH_OPEN}{raw}{_PATH_CLOSE}"


class ExportLogFormatter(logging.Formatter):
    """`cache/diagnostics.log` 的格式：**日志模板原样、参数按类型换形**。

    存在的理由（REL-05-B1 / B2）：事后看一行文字，分不出哪一段是代码写的、哪一段是用户的——
    `LOG.error("引擎渲染失败: %s: %s", stem, exc)` 格式化之后，异常 message（用户脚本 raise 的
    文字）与模板长在同一行里。写入那一刻两者是分开的：`record.msg` 是源码里的字面量，
    `record.args` 是运行时的值。于是：

    * 模板只在 `_TRUSTED_TEMPLATE_LOGGERS` 的 logger 上原样，其余 logger 正文 `…`；
    * 参数：数原样；异常只留类型 + 错误 code（`_exception_label`，message 不出门）；
      像路径 / 文件名的走 `_shorten_path_text`（`…/file:<哈希>.py`，脚本名 `fig_priv.py` 同样）；
      请求行只留方法 + 路由规则；键是标识符、值全是数的 JSON 原样（渲染计时）；其余 `str:<哈希>`；
    * `exc_info` 的 traceback 走 `evidence_lines`（帧行只留缩写路径 + 行号、收尾行只留类型）；
    * 绝对路径参数括成 `⟦…⟧` 原样存，出包时才换成与 report 同一套记号（`_export_log_lines`）；
    * 一条记录一行，形如 `<时间> <级别> <logger> | <正文>`（正文里的换行换成 ` ⏎ `），证据块跟在它
      下面。` | ` 是**出处标记**：`cache/app.log` 的记录是 `<logger>: `，`recent_errors` 靠它分辨
      一条 ERROR 行是不是这里写的（`_EXPORT_RECORD`）。

    不在事后猜哪一段是用户的字，也就不依赖任何「像不像敏感信息」的正则。"""

    def __init__(self, route_of=None) -> None:
        super().__init__()
        self._route_of = route_of

    def _message(self, record: logging.LogRecord) -> str:
        name = record.name
        trusted = any(name == n or name.startswith(n + ".") for n in _TRUSTED_TEMPLATE_LOGGERS)
        if not trusted or not isinstance(record.msg, str):
            return "…"
        args = record.args
        if not args:
            return record.msg
        try:
            if isinstance(args, dict):
                return record.msg % {k: _arg_for_export(v, self._route_of) for k, v in args.items()}
            return record.msg % tuple(_arg_for_export(a, self._route_of) for a in args)
        except (TypeError, ValueError, KeyError):
            return f"{record.msg} （参数 {len(args)} 个，未能套进模板）"

    def format(self, record: logging.LogRecord) -> str:
        # 不调 `super().format`：它会把格式化好的 traceback 缓存到 `record.exc_text` 上，
        # 同一条记录接着交给 app.log 的 handler 时就会用上这份删节版。
        try:
            message = self._message(record)
        except Exception:  # noqa: BLE001 — 日志不许因为出门版本出错而丢
            message = "…"
        message = message.replace("\r", "").replace("\n", " ⏎ ")
        line = f"{self.formatTime(record)} {record.levelname} {record.name} | {message}"
        exc = record.exc_info[1] if record.exc_info else None
        if exc is not None:
            text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            evidence, _dropped = evidence_lines(text.splitlines())
            if evidence:
                line += "\n" + "\n".join(evidence)
        return line


def _log_tail(n: int = LOG_TAIL_LINES) -> list[str]:
    try:
        lines = _log_path().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def _export_log_lines(roots: list[tuple[str, str]]) -> list[str]:
    """diagnostics.log 的尾巴，括起来的绝对路径换成 `_path_fact`（项目记号 / `~` / 段哈希）。
    report.json 的 `recent_errors`、复制诊断与包里的 app.log 都从这里取。"""
    return [_WRAPPED_PATH.sub(lambda m: _path_fact(m.group(1), roots), ln) for ln in _log_tail()]


#: `ExportLogFormatter` 写的记录行：`<时间> <级别> <logger> | <正文>`。
_EXPORT_RECORD = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (?P<level>[A-Z]+) [\w.\-]+ \| ")
#: 任何其它出处的 ERROR 行（`cache/app.log` 的 `<logger>: <正文>`）只认得出这个前缀：时间、级别、
#: logger 名。正文不知道哪一段是用户的字，一律 `…`；前缀都凑不齐的（脚本 print 进来的一句
#: 「… ERROR …」）整行不要。
_FOREIGN_ERROR_PREFIX = re.compile(
    r"^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[,.]\d+)? ERROR [\w.\-]+)(?::|\s|$)"
)


def recent_errors(lines: list[str], limit: int = ERROR_TAIL) -> list[str]:
    """app.log 尾巴里的错误条目：ERROR 行，以及每段 traceback **最后那一句**。

    以前只留含 `Traceback` 的那一行，于是 24 条 `Traceback (most recent call last):`
    并排躺在报告里，而每一段真正说了什么（`ModuleNotFoundError: …`、
    `OSError: [WinError 5] …`）一个字都没带出来——报告长了一屏，信息量为零。
    这里把 traceback 头与它的收尾异常行配成一条；文件路径那些帧不进报告
    （脱敏面更小，读的人要的也只是那一句）。

    ERROR 行**按出处**放行（REL-05-B1）：`ExportLogFormatter` 写的（`_EXPORT_RECORD`，正文由
    日志模板 + 换过形的参数组成）原样；别的形状的只留「时间 级别 logger: …」——
    `引擎渲染失败: boom: 脚本执行失败: <用户 raise 的文字>` 这种行里，哪一段是代码写的、
    哪一段是用户的，事后分不出来，缩路径也救不了。
    """
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if "Traceback (most recent call last):" in ln:
            j = i + 1
            # 帧行以空白开头（`  File …` / 源码行 / `    ^^^`）；第一条不缩进的
            # 非空行就是异常本身。链式异常（`The above exception…`）中间会再出现
            # 一段 traceback，各自配对，不合并。
            while j < len(lines) and (not lines[j].strip() or lines[j][:1].isspace()):
                j += 1
            tail = lines[j].strip() if j < len(lines) else ""
            # 收尾那句与 worker 证据同一条规则（`_closer_for_export`：只留异常类型，
            # ImportError 家族只留加载器形状）——它的 message 同样可能是用户数据
            # （评审 #443 第四、七轮）
            out.append(f"{ln.strip()} → {_closer_for_export(tail)}" if tail else ln)
            i = j + 1 if tail else j
            continue
        exported = _EXPORT_RECORD.match(ln)
        if exported:
            if exported.group("level") == "ERROR":
                out.append(shorten_paths(ln))
        elif " ERROR " in ln:
            foreign = _FOREIGN_ERROR_PREFIX.match(ln)
            if foreign:
                out.append(f"{foreign.group(1)}: …")
        i += 1
    return out[-limit:]


#: worker.log 里**允许进诊断包**的只有两种**结构块**，不认单行的长相：
#:   * Python traceback 块：`Traceback (most recent call last):` 头 → 若干 `File "…", line N`
#:     帧行（帧下面那行源码丢掉）→ 第一条不缩进的非空行是收尾的异常行，块到此为止；
#:   * faulthandler 块：`Fatal Python error` / `Windows fatal exception` 头 →
#:     `Current thread` / `Thread 0x` 行与 `File "…", line N` 帧行 → `Extension modules` 收尾。
#: **不再按行首长相放行**（评审 #443 第二轮 P1）：用户脚本的 stdout 也进这份日志，
#: `print("RuntimeError: patient-123")` 或 `print("[guard] …")` 长得和引擎的证据一模一样，
#: 按前缀放行就是把用户数据当证据带出门。异常行只在它**收尾一段 traceback** 时算数——
#: 来历（前面那串帧）跟着它一起在。`[guard]` 这类引擎标记行不进包：它们不是崩溃证据，
#: 而用户完全可以打印出同样的前缀。
_TB_HEADER = re.compile(r"^Traceback \(most recent call last\):$")
_TB_FRAME = re.compile(r'^\s+File "(?P<path>[^"]*)", line (?P<line>\d+)')
#: 收尾的异常行：`ExcType: message` 或裸 `ExcType`（`KeyboardInterrupt`），类型名是点分标识符。
#: `next sample: patient-124` 这种词间带空格的不算——块没有合法收尾就整块不算。
_TB_CLOSER = re.compile(r"^[A-Za-z_][\w.]*(?::\s.*|:)?$")
#: 收尾行里**保留信息**的异常类型：它们的 message 是解释器 / 加载器生成的（缺哪个模块、
#: 哪个 DLL 加载失败），正是排障要的；其余类型的 message 是自由文本，`traceback.print_exc()`
#: 里 `KeyError: 'patient-123'` 与引擎自己的一模一样，分不出来历就只留类型名。
_CLOSER_KEEP_MESSAGE = frozenset({"ImportError", "ModuleNotFoundError"})
_FH_HEADER = re.compile(r"^(?:Fatal Python error|Windows fatal exception): \S")
_FH_THREAD = re.compile(r"^(?:Current thread|Thread) 0x[0-9a-fA-F]+")
_FH_FOOTER = re.compile(r"^Extension modules\b")
#: 崩溃头里**允许原样出门**的故障名——闭集：CPython 的信号名与 Windows 的异常名。
#: 其它（`Py_FatalError` 的自由文本、用户 print 的伪装）一律 `…`。
_FH_KNOWN_FAULTS = re.compile(
    r"^(?:Segmentation fault|Bus error|Illegal instruction|Floating-point exception|Aborted"
    r"|Stack overflow|access violation|stack overflow|int divide by zero|float divide by zero"
    r"|code 0x[0-9a-fA-F]+)$"
)
#: **块要完整才算证据**（评审 #443 第四轮）：traceback 块 = 头 + ≥1 帧 + 合法收尾；
#: faulthandler 块 = 头 + ≥1 `Current thread` / `Thread 0x…` + ≥1 帧。用户
#: `print("Fatal Python error: patient-123")` 只有一个头、`print("Traceback (most recent
#: call last):")` 后面跟一行数据——都凑不齐一个块，整块不算。
#: 链式异常的两句连接语——**逐字**匹配（用户 `print("During handling … patient-123")`
#: 那种带尾巴的不算），且只在它前面紧挨着一段刚收尾的 traceback 块时保留。
_TB_CHAIN = re.compile(
    r"^(?:The above exception was the direct cause of the following exception:"
    r"|During handling of the above exception, another exception occurred:)$"
)

#: 绝对路径的两种写法：Windows（盘符 / UNC，正反斜杠都认）与 POSIX（至少两段，免得把
#: argparse usage 里的 `-c/--clstr` 当成路径）。
#: Windows 那支的中间段允许带空格（`D:\\Study Data\\a.pdf`），只要后面还跟着分隔符——
#: 末段仍以空白收尾。POSIX 裸路径无法分辨空格是不是路径的一部分，靠引号那一支。
_ABS_PATH = re.compile(
    r"""(?:[A-Za-z]:[\\/]|\\\\)(?:[^\\/'"`<>|\r\n]*?[\\/])*[^\\/\s'"`<>|]*"""
    r"""|/(?:[^/\s'"`<>|]+/)+[^/\s'"`<>|]*"""
)


def _shorten_path(match: re.Match) -> str:
    return _shorten_path_text(match.group(0))


def _shorten_path_text(raw: str) -> str:
    """一条路径（或帧里的任何「文件名」）→ 只留能定位的那一截。

    README 承诺包里不含「完整的本地文件路径」，且文件名一律换成不可逆的短哈希
    （`file:…`）；`_redact_text` 只认当前主目录，D 盘、外接盘、`\\\\wsl.localhost\\…`
    上的项目路径它一个字都不动。三档：

    * `site-packages/<已知第三方包>/…`：保留**包名**，文件名照样哈希
      （`…/site-packages/matplotlib/file:2f0c1e…py`）。包名来自闭集 `_KNOWN_SITE_PACKAGES`，
      出门的只有「属于哪个库」这一位信息；库的文件名是公开的、可枚举的，读的人拿包里的
      文件名逐个哈希就能对上，而用户的文件名不可枚举——同一个哈希对两种人两种意义。
      路径分量的名字证明不了来历（`/mnt/site-packages/numpy/private-study/patient.py`，
      评审 #443 第七、八轮），而这个进程里未必装着 matplotlib（它在 worker 的解释器里），
      按「真实安装根」验不可靠；结构上不带任何用户能控制的字符串才是稳的。
    * Tavotto 自己的引擎源码：`tavotto/engine/<引擎目录里真实存在的文件>` 保留；
    * 其余（用户的脚本、数据文件）只留 `…/file:<sha1 前 10 位><扩展名>`：行号还在，
      同一个文件的哈希稳定，读的人能对上「同一份」，反推不回名字。

    帧里的文件名不一定是绝对路径（评审 #443 第十轮）：`exec(compile(src, "patient_123.py",
    "exec"))` 打出来的帧是相对名，`<string>` / `<frozen runpy>` 是虚拟名——都是用户能起的
    字符串，与绝对路径同一条规则（`<frozen runpy>` 也哈希：CPython 的伪文件名可枚举，
    读的人对得上）。
    """
    parts = [seg for seg in re.split(r"[\\/]+", raw) if seg]
    if not parts:
        return raw
    lowered = [seg.lower() for seg in parts]
    name = parts[-1]
    stem, dot, ext = name.rpartition(".")
    # 扩展名也是用户起的字符串（`data.patient`，评审 #443 第十二轮）：只带闭集里的那些
    suffix = f".{ext.lower()}" if dot and stem and ext.lower() in _KNOWN_EXTENSIONS else ""
    hashed = "file:" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10] + suffix
    # `site-packages/<已知包>/…`：只留包名这一位来自闭集的信息，文件名照样哈希——
    # 包名之后的每一段都可能是用户起的（评审 #443 第八轮），一律不带。
    if "site-packages" in lowered:
        idx = len(lowered) - 1 - lowered[::-1].index("site-packages")
        rest = parts[idx + 1 :]
        if rest and rest[0] in _KNOWN_SITE_PACKAGES:
            return f"…/site-packages/{rest[0]}" + (f"/{hashed}" if len(rest) > 1 else "")
    # Tavotto 自己的引擎源码：按**真实文件清单**验（`pool.WORKER_PY` 所在目录里有这个名字），
    # 不是看路径里有没有 `tavotto` 这一段。
    if len(parts) >= 3 and lowered[-3] == "tavotto" and lowered[-2] == "engine":
        if name in _ENGINE_FILES:
            return "…/tavotto/engine/" + name
    return "…/" + hashed


#: 哈希后的文件名还带着的扩展名——闭集：Python 源码 / 扩展模块 / 常见的图与数据格式。
#: 不在表里的（`.patient`）一个字不带，不看长度。
_KNOWN_EXTENSIONS = frozenset(
    {
        "py", "pyc", "pyi", "pyx", "pyw", "so", "pyd", "dll", "dylib",
        "png", "pdf", "svg", "eps", "ps", "tif", "tiff", "jpg", "jpeg", "gif", "bmp", "webp",
        "csv", "tsv", "txt", "json", "yaml", "yml", "toml", "ini", "cfg", "log", "md", "dat",
        "npy", "npz", "pkl", "pickle", "h5", "hdf5", "parquet", "feather", "xlsx", "xls", "mat",
        "zip", "gz", "tar", "bz2", "xz", "fasta", "fa", "fastq", "gff", "gtf", "bed", "vcf", "bam",
    }
)  # fmt: skip
#: `site-packages/<这些>/…` 保留包名：我们发行 / 认识的第三方科学栈与命令行库。
#: 闭集，不在表里的包名连同文件名一起哈希——不认识的名字可能是用户自己 pip 安装的私有包。
_KNOWN_SITE_PACKAGES = frozenset(
    {
        "matplotlib", "mpl_toolkits", "numpy", "pandas", "scipy", "seaborn", "PIL",
        "contourpy", "cycler", "fontTools", "kiwisolver", "packaging", "pyparsing", "dateutil",
        "six", "click", "typer", "docopt", "fire", "IPython", "matplotlib_inline", "lxml",
    }
)  # fmt: skip
#: 引擎目录里真实存在的文件名（一次性读，进程内不会变）。
_ENGINE_FILES = (
    frozenset(p.name for p in pool.WORKER_PY.parent.iterdir() if p.is_file())
    if pool.WORKER_PY.parent.is_dir()
    else frozenset()
)


#: 引号里的路径整体算一个（`File "C:\\Clinical Trial\\x.py", line 3` / `'/mnt/a b/c.csv'`）：
#: 裸路径的正则在第一个空格就停了，会把 `Clinical Trial\\…` 那一截留在外面（评审 #443）。
_QUOTED_PATH = re.compile(r"""(['"])((?:[A-Za-z]:[\\/]|\\\\|/)[^'"]*)\1""")


def shorten_paths(line: str) -> str:
    def quoted(match: re.Match) -> str:
        inner = match.group(2)
        # 只认「像路径」的：POSIX 至少两段（`/--clstr` 不算）
        if inner.startswith("/") and inner.count("/") < 2:
            return match.group(0)
        return match.group(1) + _shorten_path(re.match(r".*", inner, re.S)) + match.group(1)

    line = _QUOTED_PATH.sub(quoted, line)

    def unquoted(match: re.Match) -> str:
        # 引号那一支已经缩过的（`…/site-packages/…`）别再缩一遍
        if match.start() > 0 and line[match.start() - 1] == "…":
            return match.group(0)
        return _shorten_path(match)

    return _ABS_PATH.sub(unquoted, line)


#: 加载器生成的 ImportError 文案——**只认这几种形状**，且里面的名字必须是点分标识符：
#: `ImportError` 是普通的公开异常类，用户 `raise ImportError("patient-123 …")` 再
#: `print_exc()` 一样是这个类型（评审 #443 第六轮）。形状对不上的一律只留类型。
_LOADER_MESSAGES = (
    re.compile(
        r"^No module named '(?P<a>[A-Za-z_][\w.]*)'(?:; '(?P<b>[A-Za-z_][\w.]*)' is not a package)?$"
    ),
    re.compile(r"^cannot import name '(?P<a>[A-Za-z_]\w*)' from '(?P<b>[A-Za-z_][\w.]*)'"),
    re.compile(r"^DLL load failed while importing (?P<a>[A-Za-z_]\w*)\b"),
)
#: 加载器文案里**允许原样出门**的模块名：标准库（CPython 自己的闭集）与已知第三方包的
#: **顶层名**；点分名的余下部分与不认识的名字一律 `mod:<sha1 前 10 位>`（`numpy.mod:…` /
#: `mod:…`）——`raise ModuleNotFoundError("No module named 'patient_123'")` 再 `print_exc()`
#: 形状与加载器一模一样，名字却是用户的（评审 #443 第十二轮）；真缺的私有包名同样可能是
#: 项目术语。与路径、异常类型名同一条规则：出门的每一段要么是闭集成员要么是哈希。
_STDLIB_MODULES = frozenset(getattr(sys, "stdlib_module_names", ()))


def _module_name_for_export(name: str) -> str:
    top, dot, rest = name.partition(".")
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
    if top in _STDLIB_MODULES or top in _KNOWN_SITE_PACKAGES:
        return f"{top}.mod:{digest}" if dot else top
    return "mod:" + digest


def _loader_message_for_export(m: re.Match) -> str:
    """命中的加载器文案 → 形状原样、里面的名字按闭集放行或哈希。"""
    text = m.group(0)
    # 从后往前换，前面的位置不漂
    for key, value in sorted(m.groupdict().items(), key=lambda kv: -m.start(kv[0])):
        if value is None:
            continue
        start, end = m.span(key)
        text = text[:start] + _module_name_for_export(value) + text[end:]
    return text


def _frame_for_export(line: str) -> str:
    """帧行 → `  File "<缩写路径>", line N`：函数名不带（`in analyze_patient_123` 是用户的
    标识符，评审 #443 第七轮），faulthandler 的 `line N in f` 与 traceback 的
    `line N, in f` 归成一种写法。"""
    m = _TB_FRAME.match(line)
    assert m is not None  # 调用方已经用同一个正则筛过
    # 直接对文件名做缩写，不经 `shorten_paths`：那条只认绝对路径，相对名 / 虚拟名
    # （`patient_123.py`、`<string>`）会原样漏出去（评审 #443 第十轮）
    path = _shorten_path_text(m.group("path")) if m.group("path") else ""
    return f'  File "{path}", line {m.group("line")}'


def _fh_header_for_export(line: str) -> str:
    head, _, fault = line.partition(": ")
    return f"{head}: {fault.strip()}" if _FH_KNOWN_FAULTS.match(fault.strip()) else f"{head}: …"


def _fh_thread_for_export(line: str) -> str:
    m = re.match(r"^((?:Current thread|Thread) 0x[0-9a-fA-F]+)", line)
    return (
        f"{m.group(1)} (most recent call first):"
        if m
        else "Current thread (most recent call first):"
    )


def _fh_footer_for_export(line: str) -> str:
    m = re.search(r"\(total: \d+\)\s*$", line)
    return f"Extension modules: … {m.group(0)}" if m else "Extension modules: …"


#: 收尾行里**允许原样出门**的异常类型名：只有本进程 `builtins` 里的异常类（闭集——traceback
#: 打印 builtins 与 `__main__` 里定义的类都不带模块前缀，`Patient_123Error` 与 `KeyError`
#: 长得一样，只有查表分得开）。点分名只留来自 `_KNOWN_SITE_PACKAGES` 的包名，其余
#: `exc:<sha1 前 10 位>`：用户 `class Patient_123Error(Exception)` 再 `traceback.print_exc()`，
#: 类型名就是用户源码里的标识符（评审 #443 第九、十一轮）。
_BUILTIN_EXCEPTIONS = frozenset(
    name
    for name, obj in vars(builtins).items()
    if isinstance(obj, type) and issubclass(obj, BaseException)
)


def _exception_type_for_export(head: str) -> str:
    """异常类型名 → 进包的形态：builtins 原样；点分名只留来自闭集的**包名**，其余哈希
    （`matplotlib.units.ConversionError` → `matplotlib.exc:…`）——`__module__` 是用户能改的
    （`Patient_123Error.__module__ = "numpy"` 打出来就是 `numpy.Patient_123Error`，评审 #443
    第十一轮），包名之后的每一段都当用户起的名字看。库的异常类可枚举，读的人对得上。"""
    name = head.strip()
    if name in _BUILTIN_EXCEPTIONS:
        return name
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
    pkg, dot, _rest = name.partition(".")
    if dot and pkg in _KNOWN_SITE_PACKAGES:
        return f"{pkg}.exc:{digest}"
    return "exc:" + digest


#: `_exception_type_for_export` 的哈希形态（`exc:…` / `matplotlib.exc:…`）开头的收尾行。
_EXPORTED_EXC_TYPE = re.compile(r"^((?:[A-Za-z_]\w*\.)?exc:[0-9a-f]{10})(:.*)?$")


def _closer_for_export(line: str) -> str:
    """traceback 的收尾行 → 进包的形态：类型名按闭集放行（否则哈希），自由文本的
    message 换成 `…`。

    用户脚本 `except … : traceback.print_exc()` 打出来的块与引擎自己的结构一模一样
    （评审 #443 第五轮）：结构齐全证明不了来历，能保证的只有「message 不出门」、
    「类型名不是用户起的」。`ImportError` / `ModuleNotFoundError` 的 message 只在长成
    加载器那几种形状时保留，而且只保留形状本身（模块名是标识符，`DLL load failed while
    importing X` 之后的操作系统文案也不带）。
    """
    exported = _EXPORTED_EXC_TYPE.match(line)
    if exported:
        # 已经出过门的收尾行（`diagnostics.log` 里由 `ExportLogFormatter` 写的）：类型名本身
        # 就是哈希，再按冒号切会把 `exc:…` 切成 `exc` 再哈希一遍
        return exported.group(1) + (": …" if exported.group(2) else "")
    head, sep, message = line.partition(":")
    exc_type = _exception_type_for_export(head)
    if not sep or not message.strip():
        return exc_type
    if head.strip() in _CLOSER_KEEP_MESSAGE:
        for pattern in _LOADER_MESSAGES:
            m = pattern.match(message.strip())
            if m:
                return f"{exc_type}: {_loader_message_for_export(m)}"
    return f"{exc_type}: …"


def evidence_blocks(tail: list[str]) -> tuple[list[list[str]], int]:
    """worker.log 尾巴 → (可进诊断包的证据块, 略去的行数)。

    只是 `_scan_evidence` 的前两项；第三项（被略去的行里的结构线索）只给 `worker_log_tails`。
    """
    blocks, dropped, _orphans = _scan_evidence(tail)
    return blocks, dropped


def _scan_evidence(tail: list[str]) -> tuple[list[list[str]], int, list[str]]:
    """`evidence_blocks` 的本体，多交一份 `orphans`：**块外**被略去的行里与结构有关的原行
    （帧行、不缩进的行），给 `_structure_summaries` 提取「异常类型 / 模块 / 帧分类」用。

    orphans 是**原行**，不会进包：它只经 `_structure_summaries` 的闭集白名单变成摘要。
    块内的源码行（缩进的非帧行）与帧行之外的缩进行不收——那是用户源码。

    只认上面说的两种结构块；留下的行里绝对路径缩成 `…/site-packages/pkg/mod.py` 或
    `…/文件名`。块外的一切（脚本自己 print 的、matplotlib 的噪音、引擎的标记行）
    都略去只计数。按块交出去是为了让调用方**按块截尾**：一个块被拦腰截断之后
    剩下的帧行没有头，读的人不知道它们是谁的。
    """
    blocks: list[list[str]] = []
    dropped = 0
    orphans: list[str] = []
    i = 0
    n = len(tail)
    #: 上一个非空行是不是刚收尾的 traceback 块——链接语只在这时才算数
    just_closed_tb = False
    while i < n:
        ln = tail[i].rstrip()
        if not ln.strip():
            i += 1
            continue
        if _TB_HEADER.match(ln):
            block = [ln]
            raw_block: list[str] = []  # 凑不齐时交给结构摘要的原行（帧行 / 收尾行）
            frames = 0
            i += 1
            closed = False
            # 帧行留、源码行丢，直到第一条不缩进的非空行——那是异常本身
            while i < n:
                cur = tail[i].rstrip()
                if not cur.strip():
                    i += 1
                    continue
                if cur[:1].isspace():
                    if _TB_FRAME.match(cur):
                        block.append(_frame_for_export(cur))
                        raw_block.append(cur)
                        frames += 1
                    else:
                        dropped += 1
                    i += 1
                    continue
                if _TB_CLOSER.match(cur):
                    block.append(_closer_for_export(cur))  # 收尾的异常行
                    raw_block.append(cur)
                    i += 1
                    closed = True
                break
            if not (closed and frames):
                # 没凑齐「头 + 帧 + 收尾」的不是 traceback，是长得像的用户输出
                dropped += len(block)
                orphans.extend(raw_block)
                just_closed_tb = False
                continue
            # 链式异常：上一块以链接语结尾时，这一块并进去（它们本来就是一段）
            if blocks and _TB_CHAIN.match(blocks[-1][-1]):
                blocks[-1].extend(block)
            else:
                blocks.append(block)
            orphans.append(_ORPHAN_BOUNDARY)  # 完整块是栈的边界：块前的无头帧不跨块累积
            just_closed_tb = True
            continue
        if _FH_HEADER.match(ln):
            block = [_fh_header_for_export(ln)]
            threads = frames = 0
            i += 1
            while i < n:
                cur = tail[i].rstrip()
                if not cur.strip():
                    i += 1
                    continue
                if _FH_THREAD.match(cur):
                    block.append(_fh_thread_for_export(cur))
                    threads += 1
                    i += 1
                    continue
                if _TB_FRAME.match(cur):
                    block.append(_frame_for_export(cur))
                    frames += 1
                    i += 1
                    continue
                if _FH_FOOTER.match(cur):
                    block.append(_fh_footer_for_export(cur))
                    i += 1
                break
            if not (threads and frames):
                dropped += len(block)
                just_closed_tb = False
                continue
            blocks.append(block)
            orphans.append(_ORPHAN_BOUNDARY)
            just_closed_tb = False
            continue
        if just_closed_tb and _TB_CHAIN.match(ln):
            # 逐字相同的链接语，且紧跟在一段刚收尾的 traceback 后面：接到那一块上
            blocks[-1].append(ln)
            just_closed_tb = False
            i += 1
            continue
        dropped += 1
        if _TB_FRAME.match(ln) or not ln[:1].isspace():
            orphans.append(ln)
        just_closed_tb = False
        i += 1
    # 以链接语收尾却没等到下一段 traceback（尾巴正好截在中间）：链接语本身不是证据
    if blocks and _TB_CHAIN.match(blocks[-1][-1]):
        blocks[-1].pop()
        dropped += 1
    return blocks, dropped, orphans


#: `_scan_evidence` 在 orphan 流里为每个被接受的完整块放的边界标记（带 NUL；日志里伪造它的最坏结果只是多切一段栈）。
_ORPHAN_BOUNDARY = "\x00block-boundary"

#: 结构摘要行的前缀——明确标出「这是 Tavotto 从被略去的行里提取的结构，不是日志原文」。
STRUCTURE_PREFIX = "[structure] "
#: 敏感运行里 worker 把脚本输出改道给排空器，排空器往 worker.log 写的就是这句。**与
#: `worker._PRIVATE_OUTPUT_NOTICE.strip()` 同源对**（worker 只在子进程里，父进程不能 import，
#: 靠 `tests/test_diagnostics_worker_evidence.py` 钉住两边相等）。日志里出现它 = 这一代是敏感运行。
_SENSITIVE_NOTICE = "[sensitive run: script output omitted]"
#: 一次最多留几行摘要（取最后几条——最新的失败）。
STRUCTURE_MAX_SUMMARIES = 3
#: 自由行里的「异常行」：整行只能是 `[限定前缀.]类型名[: 文本]`，类型名（最后一段）必须是 builtins
#: 里的异常类——用户自定义的异常名可能含业务词，一个字不出。Warning 家族不收（那是警告行不是失败）。
_STRUCT_CLOSER = re.compile(r"^(?:[A-Za-z_][\w]*\.)*(?P<name>[A-Za-z_]\w*)(?::\s*(?P<msg>.*))?$")
_STRUCT_OMITTED = "omitted-exception"  # 类型名被白名单略去的收尾行：只出这个固定占位
_STRUCT_MODULE_ERRORS = frozenset({"ModuleNotFoundError", "ImportError"})
_STRUCT_NO_MODULE = re.compile(
    r"^No module named '(?P<name>[A-Za-z_][\w.]*)'(?:; '[A-Za-z_][\w.]*' is not a package)?$"
)


def _is_trusted_package(top: str) -> bool:
    return top in _KNOWN_SITE_PACKAGES or top in depresolve.CURATED or top in depresolve.SAME_NAME


def _frame_class(path: str) -> str:
    """帧行里的文件名 → 只出分类：`user` / `engine`（Tavotto 引擎）/ `runtime`（标准库、冻结模块）/
    `site:<已知包>` / `site:other`。**路径、文件名一个字都不出**；分类只可能把别的归错，不会多露。"""
    if path.startswith("<frozen"):
        return "runtime"
    parts = [seg for seg in re.split(r"[\\/]+", path) if seg]
    lowered = [seg.lower() for seg in parts]
    if "site-packages" in lowered:
        idx = len(lowered) - 1 - lowered[::-1].index("site-packages")
        rest = parts[idx + 1 :]
        if rest:
            top = rest[0].split(".", 1)[0] if len(rest) == 1 else rest[0]
            return f"site:{top}" if _is_trusted_package(top) else "site:other"
        return "site:other"
    if len(parts) >= 3 and lowered[-3] == "tavotto" and lowered[-2] == "engine":
        return "engine"
    for i, seg in enumerate(lowered[:-1]):
        nxt = parts[i + 1].split(".", 1)[0]
        if re.fullmatch(r"python3(?:\.\d+)?t?", seg) or (seg == "lib" and nxt in _STDLIB_MODULES):
            return "runtime"
    return "user"


def _frame_breakdown(classes: list[str]) -> str:
    order = {"user": 0, "engine": 1, "runtime": 2}
    counts: dict[str, int] = {}
    for c in classes:
        counts[c] = counts.get(c, 0) + 1
    items = sorted(counts.items(), key=lambda kv: (order.get(kv[0], 3), kv[0]))
    return ", ".join(f"{k}={v}" for k, v in items)


def _structure_summary(
    exc_name: str | None, message: str | None, frames: list[str], *, sensitive: bool
) -> str:
    """一条摘要。每一段要么是闭集成员（builtins 异常名、已知包名、帧分类）、要么是哈希、要么是个数。"""
    parts = [exc_name or "no-exception-line"]
    if sensitive:
        # 敏感运行：只出异常类型名——模块名可能来自敏感参数，帧分类也一并收起
        return f"{STRUCTURE_PREFIX}{parts[0]} (sensitive run: details withheld)"
    if exc_name in _STRUCT_MODULE_ERRORS and message is not None:
        m = _STRUCT_NO_MODULE.match(message.strip())
        if m:
            parts.append("module=" + _import_name_for_export(m.group("name")))
    if frames:
        parts.append(f"frames={len(frames)} ({_frame_breakdown(frames)})")
    return STRUCTURE_PREFIX + " ".join(parts)


def _structure_summaries(orphans: list[str], *, sensitive: bool) -> list[str]:
    """被整行略去的行 → 结构摘要（白名单提取，原行不出）。

    按出现顺序走：帧行累计成「待配帧」，遇到异常行就与待配帧合成一条；末尾剩下的帧单独一条
    （`no-exception-line`）。异常类型只认 builtins 的（最后一段）；`No module named 'X'` 的 X 经
    `_import_name_for_export`（标准库 / 已知包原样、其余 `mod:<哈希>`）。其余一律不出。"""
    out: list[str] = []
    pending: list[str] = []
    for raw in orphans:
        if raw == _ORPHAN_BOUNDARY:
            # 一个被 `blocks` 认走的完整块在这里：它前面的无头帧自成一段，不挂到块后的异常上
            if pending:
                out.append(_structure_summary(None, None, pending, sensitive=sensitive))
            pending = []
            continue
        fm = _TB_FRAME.match(raw)
        if fm:
            pending.append(_frame_class(fm.group("path")))
            continue
        m = _STRUCT_CLOSER.match(raw.strip())
        if not m:
            continue
        name = m.group("name")
        if name not in _BUILTIN_EXCEPTIONS or issubclass(getattr(builtins, name), Warning):
            # 收尾形状的行不论类型是否被略去都结束当前这段栈：否则它的帧会留在 pending 里，
            # 记到后面另一段栈的 builtins 异常头上（评审 #868 P2）。名字不出，帧摘要仍留
            if pending:
                out.append(_structure_summary(_STRUCT_OMITTED, None, pending, sensitive=sensitive))
            pending = []
            continue
        out.append(_structure_summary(name, m.group("msg"), pending, sensitive=sensitive))
        pending = []
    if pending:
        out.append(_structure_summary(None, None, pending, sensitive=sensitive))
    # 相邻重复的合并，取最后几条
    dedup = [s for i, s in enumerate(out) if i == 0 or s != out[i - 1]]
    return dedup[-STRUCTURE_MAX_SUMMARIES:]


#: 引擎自己的源文件名（`tavotto/engine/<名字>.py`）：公开源码里的模块名，不是用户的东西。
_ENGINE_FILE = re.compile(r"[a-z_][a-z0-9_]{0,40}\.py")


def failure_shape(text: str) -> dict:
    """一段报错文本（traceback / stderr）→ 只含闭集事实的形状，给受管环境 worker 自检失败用（TVD-JXMR）。

    `structure`：与 worker 日志 `[structure]` 摘要同一套规则（builtins 异常名、缺的模块名白名单 / 哈希、帧分类计数），
    最多 `STRUCTURE_MAX_SUMMARIES` 条；`engine_frame`：最深的一帧 Tavotto 引擎源码位置（`worker.py:752`）——
    引擎文件名是公开源码，行号定位到我们自己的哪一行出的错。报错文字、路径、用户文件名一个字都不出。"""
    lines = str(text or "").splitlines()[-400:]
    engine_frame = None
    for ln in lines:
        fm = _TB_FRAME.match(ln)
        if not fm:
            continue
        # 按路径末三段认引擎帧（`…/tavotto/engine/worker.py`）：wheel 安装时它在 site-packages 下，
        # `_frame_class` 会先判成 `site:other`（Codex #1932 P2）；分类本身不动——worker 日志摘要也用它
        parts = [seg for seg in re.split(r"[\\/]+", fm.group("path")) if seg]
        if (
            len(parts) >= 3
            and parts[-3].lower() == "tavotto"
            and parts[-2].lower() == "engine"
            and _ENGINE_FILE.fullmatch(parts[-1])
        ):
            engine_frame = f"{parts[-1]}:{int(fm.group('line'))}"
    return {
        "structure": _structure_summaries(lines, sensitive=False),
        "engine_frame": engine_frame,
    }


def evidence_lines(tail: list[str]) -> tuple[list[str], int]:
    """`evidence_blocks` 摊平成行（老口径）。"""
    blocks, dropped = evidence_blocks(tail)
    return [ln for block in blocks for ln in block], dropped


def last_blocks_within(blocks: list[list[str]], budget: int) -> list[list[str]]:
    """从尾巴往前**整块**地取，直到行数超预算；最后那一块再长也要——它是最新的崩溃。"""
    out: list[list[str]] = []
    total = 0
    for block in reversed(blocks):
        if out and total + len(block) > budget:
            break
        out.append(block)
        total += len(block)
    out.reverse()
    return out


def owned_worker_logs(
    project_dir: str | Path | None, root: Path | None = None
) -> list[tuple[float, Path]]:
    """**当前项目**名下的 `worker.log`，最近的在前：`[(mtime, 路径), …]`。

    目录名是 `pool._cache_slug` 拼出来的 `<项目哈希>-<脚本标识>`（一次性重放是
    `_replay-<nonce>-<项目哈希>-<脚本标识>`），只取哈希等于 `pool.cache_digest(project_dir)` 的那些。
    **没打开项目就一份都没有**。`worker_log_tails`（出门版）与发送包的 `detail-*-log.txt`（原文尾巴）共用
    这一个「谁属于当前项目」的判据（评审 #443 P1：别的项目的脚本名与报错不该跟着出门）。"""
    if not project_dir:
        return []
    digest = pool.cache_digest(project_dir)
    owned = re.compile(rf"^(?:_replay-[0-9a-f]+-)?{re.escape(digest)}-")
    base = Path(root) if root is not None else pool.ENGINE_CACHE
    try:
        candidates = [
            p for p in base.glob("*/worker.log") if p.is_file() and owned.match(p.parent.name)
        ]
    except OSError:
        return []
    stamped: list[tuple[float, Path]] = []
    for p in candidates:
        try:
            mtime = p.stat().st_mtime
            # 这个目录最近一次 spawn 的时刻也算：worker 一个字没写就死时 worker.log 的
            # mtime 不会动，只按它排会漏掉刚失败的那一份（评审 #443 第十四轮）
            try:
                mtime = max(mtime, (p.parent / pool.LOG_GENERATION_FILE).stat().st_mtime)
            except OSError:
                pass
            stamped.append((mtime, p))
        except OSError:
            continue
    stamped.sort(reverse=True)
    return stamped


def worker_log_tails(
    root: Path | None = None,
    *,
    project_dir: str | Path | None,
    files: int = WORKER_LOG_FILES,
    lines: int = WORKER_LOG_TAIL_LINES,
) -> list[dict]:
    """**当前项目**最近几份 `worker.log` 尾巴里的证据行（未脱敏——调用方经 `_redact_obj`）。

    只读、不起任何子进程。目录名是 `pool._cache_slug` 拼出来的 `<项目哈希>-<脚本标识>`
    （一次性重放是 `_replay-<nonce>-<项目哈希>-<脚本标识>`），只取哈希等于
    `pool.cache_digest(project_dir)` 的那些：诊断包是「当前打开的这个项目」的，
    别的项目的脚本名与报错一个字都不该跟着出门（评审 #443 P1）。**没打开项目就
    一份都不带**——没有项目就没有「属于谁」这个判据，宁可少给。
    `empty` 说的是这一份日志尾巴**整个**是空的（进程一个字没留下就没了——硬崩溃
    的形状），`omitted` 是按 `evidence_lines` 略去的行数。
    """
    stamped = owned_worker_logs(project_dir, root)
    out: list[dict] = []
    for mtime, p in stamped[:files]:
        try:
            # 起点与大小各**只读一次**：tail 扫描与敏感判定共用同一份快照。worker 在导出期间
            # 重生时，第二次读到的是下一代的偏移，上一代的敏感判定会错位（评审 #868 第三轮）
            gen_start = pool.log_generation_start(p)
            gen_end = p.stat().st_size
            # 只看**这一代**：worker.log 是跨代追加的，`pool.start_log_generation` 在 spawn
            # 前把起点落在旁边；不带这个边界会把上一代的 traceback 当成这一代的
            text = _read_tail_bytes(p, WORKER_LOG_SCAN_BYTES, start=gen_start, end=gen_end).decode(
                "utf-8", errors="replace"
            )
        except OSError:
            continue
        all_lines = text.splitlines()
        scanned = all_lines[_scan_start(all_lines) :]
        sensitive = _generation_is_sensitive(p, gen_start, gen_end)
        blocks, omitted, orphans = _scan_evidence(scanned)
        kept = last_blocks_within(blocks, lines)
        summaries = _structure_summaries(orphans, sensitive=sensitive)
        out.append(
            {
                # README 承诺文件名一律换成不可逆的短哈希：目录名里带着脚本名，只出哈希。
                # 同一台机器上同一个 (项目, 脚本) 的哈希稳定，读的人能对上「是同一份」。
                "session": "session:"
                + hashlib.sha1(p.parent.name.encode("utf-8")).hexdigest()[:12],
                "replay": p.parent.name.startswith("_replay-"),
                "modified": _iso(mtime),
                "empty": not any(t.strip() for t in scanned),
                "omitted": omitted,
                "tail": "\n".join([ln for block in kept for ln in block] + summaries),
            }
        )
    return out


def _generation_is_sensitive(path: Path, start: int, end: int | None = None) -> bool:
    """这一代 worker.log 里**任何位置**出现排空器的提示行 = 敏感运行。

    敏感与否只在 worker 子进程里知道，父进程唯一的载体就是这句提示。它可能出现在诊断扫描窗口
    （最后 400 行 / 4 MB）之前——一次早期 stdout 写入后大量 stderr——所以不能从窗口里判，
    要流式扫这一代的字节（评审 #868 P2）。

    **有界**（第三轮）：只读 `[start, end)`，`end` 是调用方快照的文件大小（缺省取现在的大小），
    日志在扫描期间继续增长也不会多读；总预算 `WORKER_LOG_SENSITIVE_SCAN_BYTES`，预算内没找到
    提示行、又还有没扫的区间 → 按敏感处理。读不了同样按敏感处理：宁可少出。"""
    needle = _SENSITIVE_NOTICE.encode("utf-8")
    try:
        with path.open("rb") as fh:
            if end is None:
                fh.seek(0, os.SEEK_END)
                end = fh.tell()
            pos = max(start, 0)
            if end - pos > WORKER_LOG_SENSITIVE_SCAN_BYTES:
                budget_end = pos + WORKER_LOG_SENSITIVE_SCAN_BYTES
            else:
                budget_end = end
            fh.seek(pos)
            carry = b""
            while pos < budget_end:
                chunk = fh.read(min(1 << 20, budget_end - pos))
                if not chunk:
                    break
                pos += len(chunk)
                buf = carry + chunk
                if needle in buf:
                    return True
                carry = buf[-(len(needle) - 1) :]
            return budget_end < end
    except OSError:
        return True


def _read_tail_bytes(path: Path, limit: int, *, start: int = 0, end: int | None = None) -> bytes:
    """`start` 之后、最多最后 `limit` 字节——**seek 过去再读**，不是整个读进来再切（评审
    #443 第十一轮）：一份被脚本刷了几个小时的 worker.log 能有几百 MB，`read_bytes()[-limit:]`
    会先把整个文件装进 Flask 进程的内存，「扫描上限」就成了一句空话。`start` 是这一代的
    起点（第十四轮）：之前的字节属于上一代，一个都不读。`end` 是调用方快照的大小：
    之后追加的字节不读（缺省取现在的大小）。"""
    with path.open("rb") as fh:
        if end is None:
            fh.seek(0, os.SEEK_END)
            end = fh.tell()
        begin = max(start, end - limit, 0)
        fh.seek(begin)
        return fh.read(max(0, end - begin))


def _scan_start(all_lines: list[str]) -> int:
    """从哪一行开始抽证据：默认最后 `WORKER_LOG_SCAN_LINES` 行，但**至少回溯到最近一个
    崩溃头**——`all_threads=True` 的 faulthandler 遇上几条深栈线程，一段就能超过 400 行，
    按行截会把唯一的 `Fatal Python error` 头切掉，后面的帧一条都不算（评审 #443）。"""
    start = max(0, len(all_lines) - WORKER_LOG_SCAN_LINES)
    for idx in range(len(all_lines) - 1, -1, -1):
        if _FH_HEADER.match(all_lines[idx]) or _TB_HEADER.match(all_lines[idx]):
            return min(start, idx)
    return start


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


def install_kind() -> str:
    """怎么装的——升级指令、路径写权限、能不能自己修都由它决定。

    **这是安装方式的唯一出处**：诊断报告与遥测的 `distribution` 属性都调它。
    埋点为了拿这个值另写一份探测，就是制造第二个权威，两边迟早给出不同答案。
    """
    if pool.is_frozen():
        return "desktop"  # .app / .exe 独立应用
    return updater.install_method()


def _runtime_section() -> dict:
    """内置渲染 runtime 的现状 + **实测** import 结果。

    只在 runtime 完好时才真去 import：坏掉的时候那一轮探测必然全 None，
    白白让用户等上一分钟。
    """
    st = runtime.status()
    info = st.get("manifest") or {}
    section = {
        "present": st["present"],
        "valid": st["valid"],
        "expected": runtime.ships_bundled_runtime(),
        "root": st["root"],
        "code": st["code"],
        "python": (info.get("python") or {}).get("version"),
        "build": info.get("build") or {},
        "packages": info.get("packages") or {},
        "imports": {},
    }
    if st["valid"] and st["python"]:
        try:
            section["imports"] = runtime.probe_packages(st["python"], bundled=True)
        except runtime.ProbeTimeout as exc:
            # 没问到 ≠ 全缺：不写 imports（空 = 没数据），把稳定码留在报告里
            section["imports_error"] = {"code": exc.code}
    return section


#: 报告里 AI 能力的刷新上限（秒）。缓存里的结论可能是装/登录之前的（用户刚装完 CLI 就来反馈很常见）：
#: 生成报告时在后台线程里真刷新一次；到点没回就用缓存兜底并在 `ai_probe` 里如实写 `stale`/`timeout`，
#: 刷新线程继续跑完并写回缓存。比 `app.DIAG_AI_PROBE_BUDGET_S`（30 s，诊断页自己的等待）短：包是在用户点
#: 「导出」时同步生成的，不能让它比诊断页还慢。
AI_REFRESH_BUDGET_S = 20.0


def _fresh_ai_capabilities() -> tuple[dict, str]:
    """→ (能力表, 来源)：`refreshed`（刚真探测过）| `stale`（超时，用的缓存）| `timeout`（超时且缓存为空）。"""
    box: dict = {}

    def work() -> None:
        try:
            box["caps"] = ai_bridge.capabilities(refresh=True)
        except Exception as exc:  # noqa: BLE001 — 探测失败不许拖垮诊断包
            box["error"] = type(exc).__name__

    t = threading.Thread(target=work, daemon=True, name="mm-diag-ai-refresh")
    t.start()
    t.join(AI_REFRESH_BUDGET_S)
    if "caps" in box:
        return box["caps"], "refreshed"
    cached = ai_bridge.cached_capabilities()
    return cached, ("stale" if cached else "timeout")


def _render_pool_summary() -> dict:
    try:
        return pool.health_snapshot()
    except Exception as exc:  # noqa: BLE001 — 摘要取不到不许让备包失败
        return {"error": type(exc).__name__}


def build_report(
    project: dict | None = None, port: int | None = None, *, probe_ai: bool = True
) -> dict:
    """结构化诊断报告（已脱敏）。project 由 app 层传入，避免这里反向依赖。

    `probe_ai=False`（宿主插件）：不起编码 Agent 的 CLI 探测——那些第三方命令联不联网不归我们管；
    `ai` 段留空、`ai_probe` 记 `skipped`。
    """
    from .. import __version__

    worker_python, worker_error = None, None
    try:
        worker_python = pool.find_worker_python()
    except pool.WorkerError as exc:
        worker_error = str(exc)

    mpl = (
        bootstrap.matplotlib_version(
            worker_python, bundled=pool.source_of(worker_python) == pool.SOURCE_BUNDLED
        )
        if worker_python
        else None
    )
    roots = project_roots(project)
    caps, ai_probe = _fresh_ai_capabilities() if probe_ai else ({}, "skipped")
    lines = _export_log_lines(roots)
    errors = recent_errors(lines)

    report = {
        "tavotto": {
            "version": __version__,
            "install": install_kind(),
            "frozen": pool.is_frozen(),
            "executable": sys.executable,
            "port": port,
        },
        "system": {
            "platform": platform.platform(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "os_name": os.name,
            # MSIX 包身份（#1574）：从 Codex 桌面版等 MSIX 宿主拉起时为 true，数据会被重定向进包私有区。
            # 只回 bool，不带包名。
            "has_package_identity": msixbreakaway.has_package_identity(),
            # 桌面壳兜底（重新拉起到包外）的结果，闭集：none / relaunched / still_packaged / failed
            "msix_breakaway": msixbreakaway.shell_breakaway_outcome(),
            # 包私有区旧数据补回真实目录的结果（闭集 state + 计数，不带路径与包族名）
            "msix_data_migration": msixmigrate.diagnostic_facts(),
            # 旧包私有区的历史库比真实目录那份多出多少条（#2282 已中招用户的补救 A）：只数、不搬，闭集 state + 计数
            "msix_legacy_history": msixmigrate.legacy_gap_facts(),
            "encoding": {
                "stdout": getattr(sys.stdout, "encoding", None),
                "filesystem": sys.getfilesystemencoding(),
                "preferred": __import__("locale").getpreferredencoding(False),
            },
        },
        "paths": {
            "data_dir": str(config.data_dir()),
            "config_dir": str(config.config_dir()),
            "log": str(_app_log_path()),
            # realpath 是否落在 `\\Packages\\` 段下（#1574）：true = 数据在 MSIX 宿主的私有区，
            # 与直接启动的那套分叉。只回 bool。
            "data_dir_under_packages": msixbreakaway.path_under_packages(config.data_dir()),
            "config_dir_under_packages": msixbreakaway.path_under_packages(config.config_dir()),
        },
        "render": {
            "worker_python": worker_python,
            "worker_source": pool.source_of(worker_python) if worker_python else None,
            "worker_error": worker_error,
            "matplotlib": mpl,
            # 走 pool 那份读取器：诊断包要如实反映**实际生效的**那个值，
            # 用户设的是旧名 MM_WORKER_PYTHON 时直接读新名会报 null，
            # 于是「明明设了却没生效」在诊断包里看起来像「压根没设」。
            "env_override": pool.worker_python_env(),
            # 控制面（Rust supervisor / Python 池）+ 池里每条会话实际走的哪条。
            # workerd 建会话失败是静默回退的，「装了但没用上」只有这里看得出来。
            "control_plane": pool.control_plane(),
            # 「装了但用不了」全靠这一段：内置 runtime 在不在、装的是哪些版本、
            # 实测能不能 import。只贴 manifest 不够——杀毒软件隔离掉一个 .pyd
            # 时 manifest 照样完好。
            "bundled_runtime": _runtime_section(),
            # 渲染进程自己最后说了什么：崩在 import 哪一句、faulthandler 的栈、
            # 脚本自己的报错都只在这里。app.log 里对应的只有一句「渲染进程退出了」。
            "worker_logs": worker_log_tails(project_dir=(project or {}).get("figures_dir")),
        },
        # 每个已注册编码 Agent 的探测结论。**不含就绪检查的账号细节**——
        # 那条只回 ready/needs_auth/unknown，邮箱与组织名一个字都不出现。
        "ai": {
            entry["id"]: {
                "installed": entry["installed"],
                "enabled": entry["enabled"],
                "state": entry["state"],
                "path": entry["executable_path"],
                "source": entry["detection_source"],
                "version": entry["version"],
                # 「装了但用不了 / 没登录」的分诊（TVD 反馈里常缺）：就绪状态是闭集三值，detail 是适配器写死的
                # 稳定诊断串（不含账号信息，见 `ReadinessResult`）；broken_path 是第一个起不来的候选路径
                "readiness": (entry.get("diagnostics") or {}).get("readiness"),
                "readiness_detail": (entry.get("diagnostics") or {}).get("readiness_detail"),
                "broken_path": (entry.get("diagnostics") or {}).get("broken_path"),
            }
            for entry in caps.get("agents", [])
        },
        "ai_probe": ai_probe,
        "ai_endpoints": [
            {
                "id": e["id"],
                "label": e["label"],
                "agent": e["agent"],
                "base_url": _url_fact(e["base_url"]) if e["base_url"] else "",
                "has_key": e["has_key"],
            }
            for e in caps.get("endpoints", [])
        ],
        # 遥测**开没开**对排障有用（「我关了它为什么还联网」），
        # 所以这里给状态；假名 id 由 _redact_obj / _redact_text 抹掉。
        "telemetry": {
            "consent": telemetry.settings()["consent"],
            "enabled": telemetry.enabled(),
            "hard_disabled": telemetry.hard_disabled(),
        },
        "project": _project_section(project, roots),
        # 渲染池健康摘要（内存计数器，闭集字段，无脚本名 / 路径）；导出包与发送包共用 report.json 这一处出口
        "render_pool": _render_pool_summary(),
        "recent_errors": errors,
    }
    return _redact_obj(report, roots)


def render_text(report: dict) -> str:
    """把（已脱敏的）报告摊平成可粘贴的文本：`a.b.c: value` 一行一条。

    给设置里的「复制诊断」用。不另起一份采集逻辑——输入就是 `build_report()`
    的产物，所以脱敏那一道它天然过了；这里只做排版。列表按序号展开，长文本
    （最近错误）原样多行。
    """
    lines: list[str] = []

    def walk(prefix: str, value) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}.{k}" if prefix else str(k), v)
        elif isinstance(value, list):
            if not value:
                lines.append(f"{prefix}: []")
            for i, v in enumerate(value):
                walk(f"{prefix}[{i}]", v)
        else:
            text = "" if value is None else str(value)
            if "\n" in text:
                lines.append(f"{prefix}:")
                lines.extend("    " + ln for ln in text.splitlines())
            else:
                lines.append(f"{prefix}: {text}")

    walk("", report)
    return "\n".join(lines) + "\n"


@dataclasses.dataclass
class DetailPayload:
    """发送包的 `detail-…` / `optional-…` 部分（`engine/diagdetail.py` 组装）。**导出路径永远不带它。**"""

    files: list[tuple[str, bytes]]  # (扁平条目名 `detail-…` / `optional-…`, 字节)
    options: dict[str, bool]
    truncated: list[dict]


def build_bundle(
    project: dict | None = None,
    port: int | None = None,
    frontend: dict | None = None,
    frontend_dropped: bool = False,
    task_snapshots: dict | None = None,
    detail: DetailPayload | None = None,
    report: dict | None = None,
    exec_traces: dict | None = None,
) -> bytes:
    """诊断包 zip 的字节流（全部内容已脱敏）。

    `frontend` 是前端在用户点「导出诊断包」那一刻现采的载荷
    （`{frontend_state, interaction_trace}`，见 ADR 0016）。**它是可选的**：
    老的 GET 端点不带，出的包就是 schema 2 但只有老三件 + manifest。
    """
    report = report if report is not None else build_report(project, port)
    roots = project_roots(project)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.json", json.dumps(report, ensure_ascii=False, indent=1))
        # 包里的 app.log 取自 diagnostics.log（`ExportLogFormatter` 写的出门版），不是 cache/app.log
        z.writestr("app.log", _redact_text("\n".join(_export_log_lines(roots)), roots))
        try:
            cfg = json.loads(config.config_path().read_text(encoding="utf-8"))
            z.writestr(
                "config.json", json.dumps(_redact_obj(cfg, roots), ensure_ascii=False, indent=1)
            )
        except (OSError, ValueError):
            pass

        # ---- 前端状态与交互轨迹（ADR 0016）。没带就干脆不放这两个文件 ----
        snapshot, trace, truncated = _frontend_sections(frontend)
        # 请求体超限被整份丢掉时：包照出（用户要的是一个包，不是一个错误），
        # 但 manifest 必须如实说「这份 trace 不完整」
        truncated = truncated or frontend_dropped
        if snapshot is not None:
            z.writestr("frontend-state.json", json.dumps(snapshot, ensure_ascii=False, indent=1))
        if trace:
            z.writestr("interaction-trace.jsonl", diagnostics_frontend.trace_to_jsonl(trace))

        # ---- 任务快照（T04）：终局时冻结的白名单投影，这里原样放进去，不重新采集、不二次加工 ----
        if task_snapshots is not None:
            z.writestr(
                "task-diagnostics.json", json.dumps(task_snapshots, ensure_ascii=False, indent=1)
            )

        # ---- 执行追踪（ADR 0151 PR4）：调用方给的已是 `exectrace_diag.bundle_section` 的出门投影，原样放进去 ----
        if exec_traces is not None and exec_traces.get("traces"):
            z.writestr("exec-traces.json", json.dumps(exec_traces, ensure_ascii=False, indent=1))

        # ---- 发送包独有的 detail-… / optional-… 条目（diagdetail 组装；导出路径 detail=None，一个都不会有）----
        detail_files: list[dict] = []
        if detail is not None:
            for name, blob in sorted(detail.files):
                z.writestr(name, blob)
                detail_files.append({"path": name, "bytes": len(blob)})

        z.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema_version": BUNDLE_SCHEMA_VERSION,
                    "created_at": _now_iso(),
                    "tavotto_version": report.get("tavotto", {}).get("version"),
                    "contains_frontend_state": snapshot is not None,
                    "contains_interaction_trace": bool(trace),
                    "contains_task_snapshots": task_snapshots is not None,
                    "task_snapshot_count": len((task_snapshots or {}).get("snapshots") or []),
                    "privacy_mode": "safe-default",
                    "trace_event_count": len(trace),
                    "trace_truncated": truncated,
                    "frontend_snapshot_schema": FRONTEND_SNAPSHOT_SCHEMA,
                    "trace_schema": TRACE_SCHEMA,
                    "contains_detail": detail is not None,
                    "detail_files": detail_files,
                    "detail_options": dict(
                        detail.options
                        if detail is not None
                        else {
                            "source": False,
                            "crash_reports": False,
                            "corrupt_sessions": False,
                            "prepare_log": False,
                            "data_files": False,
                        }
                    ),
                    "truncated": list(detail.truncated) if detail is not None else [],
                },
                ensure_ascii=False,
                indent=1,
            ),
        )
        z.writestr(
            "README.txt",
            _readme(
                snapshot is not None,
                bool(trace),
                list(report.get("project") or {}),
                has_tasks=task_snapshots is not None,
                has_exec_traces=bool(exec_traces and exec_traces.get("traces")),
                detail=detail,
            ),
        )
    return buf.getvalue()


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _frontend_sections(frontend: dict | None) -> tuple[dict | None, list[dict], bool]:
    """前端载荷 → (快照, 事件列表, 有没有被截断)。**服务端的第二道校验在这里**。

    `frontend` 为 None（老的 GET 端点、或者前端没给）时三个都空，包里就没有
    那两个文件——**不放一个空壳**：空的 frontend-state.json 读起来像
    「前端当时什么状态都没有」，而真相是「这次根本没采集」。
    """
    if not isinstance(frontend, dict):
        return None, [], False
    snapshot = diagnostics_frontend.sanitize_snapshot(frontend.get("frontend_state"), _redact_text)
    trace, truncated = diagnostics_frontend.sanitize_trace(
        frontend.get("interaction_trace"), _redact_text
    )
    return snapshot, trace, truncated


def _readme(
    has_state: bool,
    has_trace: bool,
    project_keys: list[str] | None = None,
    *,
    has_tasks: bool = False,
    has_exec_traces: bool = False,
    detail: DetailPayload | None = None,
) -> str:
    """包里有什么、**没有什么**。双语——用户得看得懂自己在往 issue 上贴什么。

    「不含」那一段是承诺，不是免责声明：它对应的是代码里的字段 allowlist
    与服务端校验（ADR 0016 §4 / §8），不是「我们尽量不放」。

    project 段带了哪些字段**不手写**：`project_keys` 是这一份 report.json 里实际写出的键，
    手写的清单在 `project_status` / `_diagnostics_project_status` 加字段那天就漂了（#536 评审）。
    """
    keys = ", ".join(project_keys or ["open"])
    extra_zh, extra_en = "", ""
    if has_state:
        extra_zh += "- frontend-state.json：导出那一刻的前端状态摘要（匿名）\n"
        extra_en += "- frontend-state.json: anonymized snapshot of the app state\n"
    if has_trace:
        extra_zh += "- interaction-trace.jsonl：最近的编辑操作记录（匿名，一行一条）\n"
        extra_en += "- interaction-trace.jsonl: recent anonymized interaction events\n"
    if has_tasks:
        extra_zh += (
            "- task-diagnostics.json：最近几次导出 / 准备 / 试运行在结束那一刻留下的摘要"
            "（阶段、状态、稳定错误码、格式、数量、开始/结束时间戳与耗时、Python/matplotlib 版本、"
            "执行与配置选择、输出尺寸/PPI、修订摘要和本机不透明的任务/配置引用；"
            "没有文件名、路径、参数原文、报错文字）\n"
        )
        extra_en += (
            "- task-diagnostics.json: a summary of the last few exports / preparations / test runs "
            "taken when each one ended (stages, statuses, stable error codes, formats, counts, "
            "start/end timestamps and duration, Python/matplotlib versions, execution and "
            "configuration choices, output dimensions/PPI, revision hashes and opaque local "
            "attempt/configuration references; no file names, paths, argument values or error text)\n"
        )
    if has_exec_traces:
        extra_zh += (
            "- exec-traces.json：最近几次任务的执行追踪（阶段的父子关系、耗时、状态、稳定错误码、首个失败与归因摘要、"
            "可验证的 Token 与估算费用；记录不完整会注明；没有提示词、脚本、文件名、路径、工具参数、模型输出）\n"
        )
        extra_en += (
            "- exec-traces.json: execution traces of recent tasks (step hierarchy, timings, statuses, stable error "
            "codes, first failure and an attribution summary, verifiable tokens and estimated cost; incomplete records "
            "are marked; no prompts, scripts, file names, paths, tool arguments or model output)\n"
        )
    text = (
        "Tavotto 诊断包 / Tavotto diagnostic package\n"
        "\n"
        "包含 / This package contains:\n"
        "- report.json：系统、运行环境与探测结果\n"
        "- app.log：最近的应用日志（只有日志语句本身的固定文字；其中的文件名、路径、报错文字、\n"
        "  请求参数换成哈希，异常只留类型与错误码）\n"
        "- config.json：用户配置（密钥已抹掉）\n"
        "  （report.json 的 render.worker_logs 段：渲染进程日志里的 Python 报错块与崩溃栈——\n"
        "  只留 traceback 的帧行（文件名换成哈希 + 行号，函数名不带；第三方库的文件多留一个\n"
        "  包名）与异常类型名；崩溃栈只留故障名与帧行、扩展模块只留计数；报错文字、脚本自己\n"
        "  打印的内容与源码行已略去；不成块的报错行另给一行 [structure] 摘要：只含内置异常类型名、\n"
        "  缺的模块名（公开常见包原样、其余哈希）与帧数分类，不含路径、文件名和文字）\n"
        "  （report.json 的 project.missing_dependencies 段：最近几次「缺依赖」的现场——缺的包名\n"
        "  （只有公开的常见科研包原样，其余换成哈希）、脚本文件名哈希、当时用的是哪类 Python、\n"
        "  体检过的其他 Python 的版本与结论、一键修复各选项能否使用；路径按段换成哈希）\n"
        "  （report.json 的 project.missing_commands 段：脚本调用外部命令却找不到时的现场——命令名\n"
        "  （只有公开常见工具原样，其余换成哈希）、渲染进程的 PATH 上有没有它、几个固定常见安装位置\n"
        "  （只写位置名，不写路径）里有没有、Homebrew 装了但未链接的是/否（目录太多没扫完时标 scan_truncated，是/否留空），以及 PATH 的段数；不含任何路径）\n"
        "  （report.json 的 project.managed_environment_jobs 段：受管环境安装和重建请求的 Python 包名、\n"
        "  实际观察到的已安装包名和版本、结果及环境代；装好后自检没过时另记失败在哪一步、退出码、稳定错误码、\n"
        "  上面那种 [structure] 摘要和出错的 Tavotto 引擎源码行号；不含路径、包源网址、凭据、报错文字或 pip 原始输出）\n"
        + extra_zh
        + "- manifest.json：本诊断包自身的格式说明\n"
        "\n"
        "- report.json: system and runtime information\n"
        "- app.log: recent Tavotto application logs (the fixed text of each log statement only;\n"
        "  file names, paths, error messages and request parameters in it are hashed, exceptions\n"
        "  keep only their type and error code)\n"
        "- config.json: user configuration (secrets removed)\n"
        "  (report.json, render.worker_logs: Python traceback blocks and crash stacks from\n"
        "  the render process logs — only frame lines (hashed file name + line number, no\n"
        "  function names; files of known third-party libraries also carry the package name)\n"
        "  and the exception type; crash stacks keep the fault name, frames and the\n"
        "  extension-module count; error messages, anything your script printed, and source\n"
        "  lines are left out; error lines that are not a complete block get one [structure]\n"
        "  summary line: built-in exception type, missing module (hashed unless a well-known\n"
        "  package) and frame counts by category — never paths, file names or message text)\n"
        "  (report.json, project.missing_dependencies: the last few missing-dependency failures —\n"
        "  the missing package (well-known public packages by name, anything else hashed), the\n"
        "  hashed script name, which kind of Python was rendering, the version and verdict of\n"
        "  every other Python that was checked, and whether each one-click fix was available;\n"
        "  paths are hashed segment by segment)\n"
        "  (report.json, project.missing_commands: when a script calls an external command that cannot be\n"
        "  found — the command name (public well-known tools as-is, others hashed), whether it is on the\n"
        "  render process PATH, whether it exists in a few fixed common install locations (location names\n"
        "  only, no paths), whether a Homebrew install is present but unlinked (null plus scan_truncated when too many\n"
        "  directories to scan), and the PATH segment count; no paths at all)\n"
        "  (report.json, project.managed_environment_jobs: requested Python package names, observed installed\n"
        "  package names and versions, outcomes and environment generations; when the post-install self-test\n"
        "  fails, also the step that failed, the exit code, the stable error code, a [structure] summary as above\n"
        "  and the Tavotto engine source line it failed at; no paths, index URLs, credentials, error text or\n"
        "  raw pip output)\n" + extra_en + "- manifest.json: describes this package's own format\n"
        "\n"
        "不包含 / It does NOT intentionally contain:\n"
        "- 图中文字（标题、坐标轴标签、图例、标注）\n"
        "- Python 脚本与源代码\n"
        "- 科研数据、数据数组\n"
        "- SVG / PDF / PNG 图像内容\n"
        "- API 密钥、令牌\n"
        "- 完整的本地文件路径、用户名、主目录\n"
        "- 项目名称与项目所在位置（统一换成 <project:哈希>）、邮箱、云盘账号\n"
        "\n"
        "- text drawn inside your figures (titles, axis labels, legends, annotations)\n"
        "- Python source code or scripts\n"
        "- raw datasets or data arrays\n"
        "- SVG / PDF / PNG image content\n"
        "- API keys or tokens\n"
        "- full local file paths, usernames, or home directories\n"
        "- project names and where they live (replaced by <project:hash>), email addresses,\n"
        "  cloud-storage account names\n"
        "\n"
        "当前打开的项目叫什么、在哪，在 report.json 里只以 <project:哈希> 记号和 location 的\n"
        "三个是 / 否（在不在云盘同步目录、路径有没有非 ASCII 字符、有没有空格）出现；\n"
        "其余目录按段换成哈希，其余项目只留条数。\n"
        "The open project's name and location appear in report.json only as <project:hash>\n"
        "and three yes/no facts under location (cloud-sync folder, non-ASCII path, spaces);\n"
        "other directories are hashed segment by segment, other projects are only counted.\n"
        "这一份 report.json 的 project 段含这些字段 / Fields in this report's project section:\n"
        f"  {keys}\n"
        "\n"
        "文件名、路径与图内文字在诊断包里一律换成不可逆的短哈希（doc:… / "
        "panel:… / file:… / var:…），\n"
        "只用来判断「两个状态是不是同一个」，反推不回原值。\n"
        "Identifiers are replaced with irreversible short hashes; they only tell\n"
        "whether two states are the same, and cannot be reversed.\n"
        "\n"
        "发出去之前仍建议自己扫一眼。/ You may still want to skim it before sharing.\n"
    )
    if detail is None:
        return text
    return text[: text.index("不包含 / It does NOT intentionally contain:")] + _readme_detail(
        detail
    )


def _readme_detail(detail: DetailPayload) -> str:
    """发送包的 README 后半：取代「不包含」那一节（那一节对发送包不成立）。"""
    opts = detail.options
    on_zh = (
        "、".join(
            n
            for k, n in (
                ("source", "脚本源码"),
                ("crash_reports", "系统崩溃报告"),
                ("corrupt_sessions", "会话损坏副本内容"),
                ("prepare_log", "与 AI 的对话和整理脚本"),
                ("data_files", "数据文件"),
            )
            if opts.get(k)
        )
        or "（无）"
    )
    on_en = (
        ", ".join(
            n
            for k, n in (
                ("source", "script source"),
                ("crash_reports", "system crash reports"),
                ("corrupt_sessions", "corrupted-session contents"),
                ("prepare_log", "data-preparation conversation and script"),
                ("data_files", "data files"),
            )
            if opts.get(k)
        )
        or "(none)"
    )
    return (
        '这是「发送问题反馈」的包 / This package was built for "Send problem report":\n'
        "\n"
        "为了帮维护者详细定位问题，`detail-…` / `optional-…` 条目里放了更多内容：报错原文与完整调用栈、应用 / sidecar / 渲染进程日志的末尾、\n"
        "会话状态文件、最近的后端请求记录（只有方法、路由规则、状态码、耗时、错误码）、样式改动、渲染环境、运行记录、\n"
        "桌面壳与安装信息、存储环境、前端 console 报错、显示环境、网络概况。\n"
        "文件名、图中的文字，以及你主目录内的项目文件夹名，在这些文件中不会被去除。项目位于主目录以外（例如外置盘）时，\n"
        "项目文件夹的路径会以代号代替。家目录统一写成 ~，系统用户名写成 <user>，\n"
        "凭证 / cookie / API key / token / 代理账号密码一律去掉。\n"
        f"你在确认框里勾选了的额外内容 / Extras you ticked: {on_zh}。\n"
        "「脚本源码」包括 Python / R / MATLAB 脚本，以及「生成可编辑版本」任务留在本机缓存里、没被采用的 AI 候选脚本，\n"
        "和这些脚本运行时从项目外加载过的本地 Python 模块（第三方包与 Python 自带的不收）。\n"
        "没有勾选「脚本源码」时，包里没有任何脚本源码（日志里 traceback 的源码行也已去掉）。\n"
        "\n"
        "This package carries more in its detail-… / optional-… entries so maintainers can diagnose in depth: error messages with full stack\n"
        "traces, tails of the app / sidecar / render-process logs, session state files, recent backend requests\n"
        "(method, route rule, status, duration, error code only), style edits, the render environment, run records,\n"
        "desktop-shell and install facts, storage environment, front-end console errors, display environment and\n"
        "network facts. File names, text inside figures, and the names of project folders inside your home directory are\n"
        "not removed from these files. When a project is outside your home directory, for example on an external drive,\n"
        "a code replaces the path of its folder. Your home directory is\n"
        "written as ~, the system user name as <user>, and credentials / cookies / API keys / tokens / proxy\n"
        "passwords are removed. Extras you ticked: "
        + on_en
        + '. "Script source" covers Python, R and MATLAB scripts, the unadopted AI candidate scripts that\n'
        '"generate editable version" tasks left in the local cache, and the local Python modules those scripts loaded from\n'
        'outside the project folder (never third-party packages or Python\'s own). Without "script source" ticked, the package contains\n'
        "no script source at all (source lines inside log tracebacks are removed too).\n"
        "\n"
        "manifest.json 的 detail_files 列出了每个 detail-… / optional-… 条目与大小；truncated 记录因体积上限被截短的类别。\n"
        "manifest.json lists every detail-… / optional-… entry with its size (detail_files) and any category cut short to fit the\n"
        "size limit (truncated).\n"
        "\n"
        "脱敏是尽力而为，不保证绝对；发送前可以保存并查看这份包。\n"
        "Redaction is best effort, not absolute; you can save and inspect this package before sending.\n"
    )
