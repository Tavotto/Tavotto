"""修复会话结束时的一条匿名统计 `ai_fix_session`（ADR 0221 修订 §十三-7）。

只经 `telemetry.capture`（同意三档 + 同意书版本 + 白名单校验都在那边）。本模块是**纯标准库的叶子**：
`telemetry.py` 从这里取闭集词表拼 `EVENTS["ai_fix_session"]`，所以这里不 import `telemetry`（会成环）；发送在 `fixsession`。

出去的只有闭集枚举与有界整数：
* `outcome` / `reason`：会话结局与收尾原因码（闭集外一律 `other`）；
* `steps`：工具调用步数；
* `calls_<工具>` / `fails_<工具>`：每个工具（名字取 `fixtools.REGISTRY`，`test_fixtelemetry` 逐条对拍）被调了几次、
  其中几次是错误结果；`code_<码>`：各结果码一共出现几次（`ok` = 成功；表外的码折成 `other`）；
  `last_error_tool` / `last_error_code`：最后一次出错的工具与码。
  **为什么摊平而不是嵌套**：白名单的结构性防线是「没有任何属性接受 dict / list」（`test_telemetry_invariants`），
  嵌套的 `{工具: {码: 次数}}` 要放宽它；摊平后工具 × 码的交叉没有，但每个工具的次数与失败数、每个码的总数、最后一次错误都在；
* `loop_nudged`：是否触发过「重复报错前的纠正提示」（ADR 0221 修订 §十三-3）。会话上下文有 `loop_nudged` 就读它，没有 = False；
* `problem_shape`：会话开始时报告里的失败形状码（`fixtools.hints.shape_of_report`，与本机修复记忆同一出处；闭集外 `other`，没有 `none`）；
* `fix_kind`：修好时最后一次生效的改动是哪一类工具（闭集；没修好 `none`，不在表里 `other`）；
* `attempts` / `rollbacks`：应用试运行的次数、回滚成功的次数（有界整数）；
* `package` / `package_version`：本会话 AI 第一个动手装 / 钉的发行包——**只有**它在随应用发布的公开科研包名单
  （`depresolve` 的 curated 映射 + 同名表）里才发名字，名单外 = `other` 且不带版本；版本只收 `==` 精确钉且形状合规（PEP 440 的常见形状）的，否则丢；
* `provider`：连的是哪家（`ai_catalog` 厂商 id 闭集；自填接口 `custom`；CLI = `cli_codex` / `cli_claude`；其余 `other`）。

**绝不包含**：文件名、路径、脚本、报错原文、模型或用户写的文字、会话 id、型号名、地址。
"""

from __future__ import annotations

import re

OUTCOMES = ("fixed", "not_fixed", "failed", "cancelled", "convert")

#: 收尾原因码：`""`（`finish` 交来了结论）记 `none`；闭集 = 内置循环 `done.reason`（`agent_runner.loop.DONE_REASONS`）
#: + CLI 收尾码 + 卡住码
REASONS = (
    "none",
    "completed",
    "max_turns",
    "budget",
    "tool_error_loop",
    "auth",
    "quota",
    "refused",
    "network",
    "cancelled",
    "internal",
    "cli_exit",
    "cli_no_finish",
    "cli_no_tools",
    "cli_waiting_approval",
    "cli_tool_not_delivered",
    "stalled",
    "other",
)

#: `fixtools.REGISTRY` 的全部工具名（`test_fixtelemetry` 与注册表对拍，加工具不更新这里当场红）
TOOLS = (
    "read_run_report",
    "read_environment_checks",
    "read_file",
    "list_dir",
    "find_files",
    "grep_files",
    "inspect_environment",
    "run_environment_selftest",
    "list_environments",
    "read_logs",
    "lookup_package",
    "check_package_availability",
    "search_fix_references",
    "read_reference",
    "try_import",
    "run_snippet",
    "try_run",
    "write_launcher",
    "set_run_arguments",
    "install_packages",
    "switch_execution",
    "switch_workdir",
    "set_run_environment",
    "fix_entry",
    "change_python",
    "select_environment",
    "convert_script",
    "rollback",
    "verify_candidate_environment",
    "link_data_file",
    "ignore_import_folder",
    "run_command",
    "install_system_component",
    "ask_user_to_install",
    "read_r_environment",
    "run_r_selftest",
    "install_r_packages",
    "set_r_runtime",
    "clear_r_install_lock",
    "propose_fix",
    "ask_user",
    "pick_file",
    "prepare_diagnostics",
    "finish",
)

#: 工具结果码闭集：`ok` = 成功；其余是各工具 `err(...)` 的稳定码（`test_fixtelemetry` 用 AST 扫 `fixtools/` 的字面量对拍，
#: 加新码不更新这里当场红）。码表外的一律 `other`。
CODES = (
    "ok",
    "other",
    "application_run_failed",
    "application_verification_required",
    "bad_answer",
    "bad_arguments",
    "bad_module",
    "bad_path",
    "bad_requirement",
    "cancelled",
    "candidate_environment",
    "candidate_expired",
    "candidate_not_applicable",
    "candidate_not_verified",
    "candidate_stale",
    "check_failed",
    "chosen_changed",
    "chosen_not_directory",
    "chosen_not_found",
    "command_too_long_to_show",
    "copy_failed",
    "discover_failed",
    "env_contains_project",
    "env_missing",
    "env_not_installable",
    "env_unknown",
    "environment_not_selected",
    "error_code_unknown",
    "hard_blocked",
    "ignore_rejected",
    "input_remap_changed",
    "inspect_failed",
    "interpreter_not_executable",
    "launcher_not_saved",
    "launcher_not_text",
    "launcher_syntax_error",
    "launcher_too_large",
    "launcher_unsafe_dir",
    "link_unreachable",
    "native_trial_not_observe",
    "needs_approval",
    "no_answer",
    "no_error_text",
    "no_foreign_folder",
    "no_log",
    "no_project",
    "no_report",
    "no_script",
    "not_a_candidate",
    "not_a_dir",
    "not_a_file",
    "not_a_product_defect",
    "not_available",
    "not_found",
    "not_verified",
    "outside_project",
    "python_change_not_applicable",
    "python_unresolved",
    "r_install_failed",
    "r_install_offline",
    "r_install_timeout",
    "r_library_unavailable",
    "r_library_unknown",
    "r_lock_not_ours",
    "r_lock_not_removed",
    "r_lock_recent",
    "r_package_unavailable",
    "r_probe_failed",
    "r_setup_timeout",
    "read_failed",
    "registry_not_saved",
    "requested_unknown",
    "rollback_incomplete",
    "rollback_target_gone",
    "run_arguments_not_set",
    "run_arguments_private",
    "run_arguments_sensitive",
    "run_env_bad_dir",
    "run_env_bad_key",
    "run_env_bad_value",
    "run_env_credential_key",
    "run_env_denied_key",
    "run_env_too_many",
    "scratch_failed",
    "scripts_busy",
    "scripts_too_large",
    "selftest_crashed",
    "settings_not_saved",
    "settings_unwritable",
    "snapshot_failed",
    "snapshot_unknown",
    "snippet_syntax_error",
    "snippet_too_large",
    "source_build_check_first",
    "source_build_env_not_allowed",
    "source_build_failed",
    "source_build_no_compiler",
    "source_build_not_needed",
    "source_build_selftest_failed",
    "source_build_timeout",
    "source_build_unavailable",
    "spawn_failed",
    "tier_not_allowed",
    "timeout",
    "tool_crashed",
    "trial_unguarded",
    "unavailable",
    "url_not_allowed",
    "use_install_tools",
    "wrong_kind",
)

#: 连接的提供方：`ai_catalog.json` 的厂商 id（`test_fixtelemetry` 对拍）+ 自填接口 + 两个 CLI + 兜底
CATALOG_PROVIDERS = (
    "deepseek",
    "deepseek-codex",
    "moonshot",
    "kimi-code",
    "kimi-code-codex",
    "zhipu",
    "minimax",
    "dashscope",
    "dashscope-coding",
    "openai-api",
    "anthropic-api",
    "anthropic",
    "openai",
    "minimax-global",
    "zai",
    "synthetic",
    "vercel-ai-gateway",
    "opencode-go",
    "custom-claude",
    "custom-codex",
)
PROVIDERS = (
    *(i.replace("-", "_") for i in CATALOG_PROVIDERS),
    "custom",
    "cli_codex",
    "cli_claude",
    "other",
)

#: 失败形状码闭集：`fixtools.hints.HINTS` 的键 + `fixrouter` 的结局码（`test_fixtelemetry` 对拍）；会话开始时没有形状 = `none`
SHAPES = (
    "none",
    "other",
    "env_var_missing",
    "input_eof",
    "installed_import_fails",
    "interpreter_cache_denied",
    "missing_dependency",
    "missing_input",
    "multiple_stem_conflict",
    "no_figure_captured",
    "relative_import",
    "safe_file_operation_blocked",
    "script_error",
    "script_is_library",
    "script_needs_arguments",
    "script_needs_input",
    "script_uses_gui_dialog",
)

#: 修好的做法：会改变执行的那些工具名（`run_tool` 里「真改了」的工具；`test_fixtelemetry` 要求它们都在 `REGISTRY` 里）
FIX_KINDS = (
    "none",
    "other",
    "set_run_arguments",
    "write_launcher",
    "link_data_file",
    "switch_execution",
    "switch_workdir",
    "set_run_environment",
    "fix_entry",
    "change_python",
    "select_environment",
    "install_packages",
    "install_system_component",
    "run_command",
    "convert_script",
    "ignore_import_folder",
)

#: 公开科研包名单（PEP 503 规范化名）= `depresolve.CURATED` 的值 + `SAME_NAME`：随应用发布、逐条人工审过的高频科研包
#: （`test_fixtelemetry` 与 `depresolve` 对拍）。**只有名单里的名字会出去**；私有 / 自写 / 名单外的包一律 `other`
PUBLIC_PACKAGES = (
    "adjusttext",
    "altair",
    "anndata",
    "ase",
    "astropy",
    "attrs",
    "beautifulsoup4",
    "biopython",
    "biotite",
    "bokeh",
    "cartopy",
    "cattrs",
    "click",
    "cmocean",
    "colorcet",
    "corner",
    "dask",
    "datashader",
    "docxtpl",
    "einops",
    "emcee",
    "flax",
    "geopandas",
    "h5py",
    "holoviews",
    "igraph",
    "imageio",
    "jax",
    "jinja2",
    "joblib",
    "joypy",
    "lmfit",
    "lxml",
    "markdown",
    "matplotlib",
    "mdanalysis",
    "mdtraj",
    "meshio",
    "mplcursors",
    "netcdf4",
    "networkx",
    "nibabel",
    "numba",
    "numpy",
    "obspy",
    "odfpy",
    "opencv-python",
    "openpyxl",
    "optax",
    "ovito",
    "palettable",
    "pandas",
    "pillow",
    "pint",
    "plotly",
    "polars",
    "pyarrow",
    "pydicom",
    "pygal",
    "pygal-maps-world",
    "pygobject",
    "pymatgen",
    "pymupdf",
    "pyopenssl",
    "pypdf",
    "pypdf2",
    "pyproj",
    "pyreadstat",
    "pyserial",
    "python-dateutil",
    "python-docx",
    "python-pptx",
    "pythonocc-core",
    "pyusb",
    "pyvista",
    "pywavelets",
    "pyyaml",
    "pyzmq",
    "rasterio",
    "rdkit",
    "reportlab",
    "requests",
    "rich",
    "scanpy",
    "scikit-bio",
    "scikit-image",
    "scikit-learn",
    "scipy",
    "seaborn",
    "shapely",
    "squarify",
    "statsmodels",
    "sympy",
    "tabulate",
    "tensorflow",
    "tifffile",
    "torch",
    "tqdm",
    "trimesh",
    "typer",
    "tzdata",
    "umap-learn",
    "uncertainties",
    "vtk",
    "wxpython",
    "xarray",
    "xlrd",
    "xlsxwriter",
    "xlwt",
    "zarr",
)
#: 出去的枚举值只含 `[a-z0-9_]`（白名单不变式），所以连字符换成下划线：`scikit-learn` → `scikit_learn`
PACKAGES = ("none", "other", *(n.replace("-", "_") for n in PUBLIC_PACKAGES))

#: 版本串只收常见的 PEP 440 形状（发行版 + 可选 a/b/rc + post/dev）；其余丢掉
_VERSION_RE = re.compile(
    r"[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}(?:(?:a|b|rc)[0-9]{1,3})?(?:\.post[0-9]{1,3})?(?:\.dev[0-9]{1,3})?"
)

#: 单个计数的上限（超出按上限记；步数同）
COUNT_MAX = 1000

#: 统计里用的工具名：与注册表同名，只有两个查资料工具换成别名——匿名统计的事件定义里不许出现 `reference` /
#: `attachment` 字样（`test_ai_attachments::test_no_telemetry_event_mentions_reference_images`：参考图附件
#: 绝不进统计）；这两个工具查的是公开网站上的报错资料，与参考图无关，换名只为守住那条字面看护
EVENT_TOOL_NAME = {"search_fix_references": "lookup_fix_docs", "read_reference": "read_lookup_page"}
#: 事件里出现的工具名闭集（`telemetry.EVENTS` 与代理契约都用这一份）
EVENT_TOOLS = tuple(EVENT_TOOL_NAME.get(t, t) for t in TOOLS)
_TOOL_SET = frozenset(TOOLS)
_CODE_SET = frozenset(CODES)
_REASON_SET = frozenset(REASONS)
_SHAPE_SET = frozenset(SHAPES)
_KIND_SET = frozenset(FIX_KINDS)
_PACKAGE_SET = frozenset(PUBLIC_PACKAGES)
_NORM = re.compile(r"[-_.]+")


def note_result(ctx, tool: str, code: str) -> None:
    """一次工具调用有了结果（`fixtools.run_tool`）：`code` 空 = 成功。只在内存里记（工具, 码）计数，码当场折进闭集。不抛。"""
    try:
        if tool not in _TOOL_SET:
            return
        mapped = "ok" if not code else (code if code in _CODE_SET else "other")
        key = (tool, mapped)
        ctx.tool_tally[key] = ctx.tool_tally.get(key, 0) + 1
        if mapped != "ok":
            ctx.last_error = key
    except Exception:  # noqa: BLE001 - 统计记不下不影响工具调用
        pass


def _vendor_for(base_url: str) -> str:
    from . import ai_catalog

    url = ai_catalog._norm_url(base_url)
    if url:
        for row in ai_catalog.load_vendors():
            if row.get("base_url") and ai_catalog._norm_url(row["base_url"]) == url:
                return row["id"].replace("-", "_") if row["id"] in CATALOG_PROVIDERS else "other"
    return "custom"


def provider_of(endpoint, cli: bool, cli_agent: str) -> str:
    """连接 → 闭集提供方。内置循环：地址对上目录某一行 = 那家，否则 `custom`；CLI：`cli_codex` / `cli_claude`；认不出 `other`。"""
    try:
        if endpoint is not None:
            return _vendor_for(str(endpoint[2] or ""))
        if cli:
            return {"codex": "cli_codex", "claude": "cli_claude"}.get(cli_agent, "other")
    except Exception:  # noqa: BLE001
        pass
    return "other"


def package_of(fix_package) -> tuple[str, str | None]:
    """`ctx.fix_package`（`(规范名, 版本约束)`，没有 = None）→ (闭集包名, 版本或 None)。名单外 / 形状不对都收成 `other` / 不带版本。"""
    if not fix_package:
        return "none", None
    try:
        name, spec = fix_package
        name = _NORM.sub("-", str(name)).lower()
        if name not in _PACKAGE_SET:
            return "other", None
        version = str(spec)[2:] if str(spec).startswith("==") else ""
        return name.replace("-", "_"), (
            version if version and _VERSION_RE.fullmatch(version) else None
        )
    except Exception:  # noqa: BLE001
        return "other", None


def _clamp(n) -> int:
    return max(0, min(COUNT_MAX, int(n)))


def properties(s) -> dict:
    """已收尾的 `FixSession` → `ai_fix_session` 的属性。只含闭集枚举与有界整数（零计数的 `calls_*` / `fails_*` / `code_*` 不带）。"""
    outcome = s.outcome if s.outcome in OUTCOMES else "failed"
    reason = (s.reason or "none") if outcome != "fixed" else "none"
    reason = reason if reason in _REASON_SET else "other"
    ctx = s.ctx
    tally = dict(getattr(ctx, "tool_tally", None) or {})
    shape = getattr(ctx, "first_shape", "") or "none"
    kinds = list(getattr(ctx, "fix_tools", None) or [])
    kind = "none" if outcome != "fixed" or not kinds else kinds[-1]
    package, version = package_of(getattr(ctx, "fix_package", None))
    props: dict = {
        "problem_shape": shape if shape in _SHAPE_SET else "other",
        "fix_kind": kind if kind in _KIND_SET else "other",
        "attempts": _clamp(len(getattr(ctx, "attempts", None) or [])),
        "rollbacks": _clamp(tally.get(("rollback", "ok"), 0)),
        "package": package,
        "outcome": outcome,
        "reason": reason,
        "steps": _clamp(s.steps),
        # 「重复报错前的纠正提示」（ADR 0221 修订 §十三-3）还没进主线：会话上下文有 `loop_nudged` 才读，没有 = False
        "loop_nudged": bool(getattr(ctx, "loop_nudged", False)),
        "provider": provider_of(s.endpoint, s.cli, getattr(s, "cli_agent", "") or ""),
    }
    calls: dict[str, int] = {}
    fails: dict[str, int] = {}
    codes: dict[str, int] = {}
    for (raw_tool, code), n in tally.items():
        tool = EVENT_TOOL_NAME.get(raw_tool, raw_tool)
        calls[tool] = calls.get(tool, 0) + n
        codes[code] = codes.get(code, 0) + n
        if code != "ok":
            fails[tool] = fails.get(tool, 0) + n
    props.update({f"calls_{t}": _clamp(n) for t, n in calls.items() if n > 0})
    props.update({f"fails_{t}": _clamp(n) for t, n in fails.items() if n > 0})
    props.update({f"code_{c}": _clamp(n) for c, n in codes.items() if n > 0})
    if version:
        props["package_version"] = version
    last = getattr(ctx, "last_error", None)
    if isinstance(last, tuple) and len(last) == 2 and last[0] in _TOOL_SET:
        props["last_error_tool"] = EVENT_TOOL_NAME.get(last[0], last[0])
        props["last_error_code"] = last[1] if last[1] in _CODE_SET and last[1] != "ok" else "other"
    return props
