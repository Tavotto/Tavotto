"""MATLAB 脚本的图表文档适配：拼模型、标定、与来源导出页逐图元核对。

脚本在项目副本里运行，外面再套系统沙盒：只有临时目录可写。存图类调用只记名不落盘，
相对路径的写出落在副本里；用绝对路径写到别处（writematrix、save、fopen 等）由系统拒绝，
脚本就此报错，用户原文件不动。没有可用沙盒的系统不运行脚本。读取与联网不限（许可证要用）。
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from . import chartjob, chartrender, svgscene
from .engine import chartmodel, chartpage, chartprofile
from .engine.fixtools import trial
from .mchart import Refusal, build, edges, fit, need, paint, writeback

_log = logging.getLogger(__name__)
_M = Path(__file__).parent / "resources" / "mchart"
_COPY_LIMIT_BYTES, _COPY_LIMIT_FILES = 200_000_000, 5000
_TIMEOUT_S = 600  # 冷启动可达数分钟
# 来源导出的字号落在 0.375 pt 的格子上，14 号实际画成 13.875
ROUNDED = {"fontsize": 0.19}
_wrote = threading.local()


def find_matlab() -> str:
    return os.environ.get("TAVOTTO_MATLAB") or shutil.which("matlab") or ""


def _copy_project(source: Path, target: Path) -> None:
    """脚本所在目录整个复制一份：相对路径的数据照读，写出去的落在副本里。"""
    size = count = 0
    for root, _, names in os.walk(source):
        for name in names:
            path = Path(root, name)
            if path.is_symlink():
                continue
            size, count = size + path.stat().st_size, count + 1
            need(
                size <= _COPY_LIMIT_BYTES and count <= _COPY_LIMIT_FILES,
                "matlab_project_too_large",
            )
    shutil.copytree(source, target, ignore=_links)


def _links(folder, names):
    return [n for n in names if Path(folder, n).is_symlink()]


def _quoted(path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _write_guard(work: Path) -> list[str]:
    """只许写 ``work`` 的命令前缀，与试跑用同一套系统沙盒。

    MATLAB 启动时必须能写自己的端口登记目录（R2025a 实测只此一处），其它状态目录照旧只读。
    Linux 与 Windows 没有实测过，不冒险运行。
    """
    kind, _ = trial._os_sandbox_prefix(work)  # noqa: SLF001
    need(kind == "macos-sandbox-exec", "matlab_isolation_unavailable")
    state = Path.home() / "Library/Application Support/MathWorks/mwEndpointRegistry"
    return [trial.SANDBOX_EXEC, "-p", trial.macos_profile(str(work), writable=[str(state)])]


def run(script: Path, work: Path, project: Path | None = None) -> Path:
    """在 ``project`` 的副本里跑一次脚本，返回导出页与提取结果所在目录。

    ``project`` 缺省是脚本所在目录。
    """
    chartjob.checkpoint()
    matlab = find_matlab()
    need(matlab, "matlab_not_found")
    guard = _write_guard(work)
    copy, out = work / "project", work / "out"
    if project is None:
        _copy_project(script.parent, copy)
    else:
        if getattr(_wrote, "alone", False):  # 存到别处的副本要能在空目录里跑起来
            copy.mkdir()
        else:
            _copy_project(project, copy)
        shutil.copyfile(script, copy / script.name)
    statement = (
        f"addpath({_quoted(_M)}); matlab_chart({_quoted(copy / script.name)},{_quoted(out)})"
    )
    for name in ("tmp", "prefs"):
        (work / name).mkdir()
    env = dict(os.environ, TMPDIR=str(work / "tmp"), MATLAB_PREFDIR=str(work / "prefs"))
    done = chartjob.run_owned([*guard, matlab, "-batch", statement], timeout=_TIMEOUT_S, env=env)
    need(
        done.returncode == 0 and (out / "result.json").is_file(),
        "matlab_script_failed",
        local=(done.stderr or done.stdout)[-600:],
    )
    return out


def from_run(out: Path, engine: dict, figure: int | None = None) -> dict:
    """``run`` 写出的目录 → 图表文档的部件。``figure`` 从 1 起。

    没料到的异常一律变成 ``matlab_internal_error``：用户看到的是拒绝码，原始堆栈进日志、
    挂在 ``__cause__`` 上。
    """
    try:
        return _from_run(out, engine, figure)
    except Refusal:
        raise
    except Exception as error:  # 兜底：任何图都不许让用户看到程序报错
        _log.exception("打开 MATLAB 图时出错")
        raise Refusal("matlab_internal_error", local=f"{type(error).__name__}: {error}") from error


def _from_run(out: Path, engine: dict, figure: int | None) -> dict:
    result = json.loads((out / "result.json").read_text(encoding="utf-8-sig"))
    if error := result.get("error"):
        raise Refusal("matlab_script_failed", local=str(error.get("message", "")))
    figures = result.get("figures") or []
    figures = figures if isinstance(figures, list) else [figures]
    need(figures, "matlab_no_figure")
    if figure is None:
        need(
            len(figures) == 1,
            "matlab_figure_choice",
            figures=[{"index": f["index"], "title": f["title"]} for f in figures],
        )
        figure = 1
    need(1 <= figure <= len(figures), "matlab_no_figure")
    chosen = figures[figure - 1]
    need(not chosen["error"], "matlab_unreadable", local=chosen["error"])
    found = from_export(
        out / f"{chosen['name']}.json",
        out / f"{chosen['name']}.pdf",
        engine,
        custom_background=chosen["custom_background"],
    )
    return {**found, "run": result, "chosen": chosen}


def open_source(path: Path, engine: dict, home: str = "", figure: int | None = None) -> dict:
    """一份 MATLAB 脚本的图表文档部件；画面与 MATLAB 导出页对不上就拒绝。

    ``home``：核对副本时，它将要放进的目录。
    """
    path = Path(path).resolve()
    with tempfile.TemporaryDirectory() as temp:
        out = run(path, Path(temp).resolve(), *([Path(home)] if home else []))
        found = from_run(out, engine, figure)
    found["run"]["script"] = str(path)
    if home:
        writeback.check_saves(_wrote.ran, found["run"], path.name)
    else:
        _keep(_key(path, figure), found)
    return {**found, "figure": figure}


_KEPT: dict[
    tuple, tuple
] = {}  # (脚本路径, 内容, 图号) → 存回要用的定位信息；只省重跑，认错由核对拦


def _key(path, figure) -> tuple:
    path = Path(path).resolve()
    return str(path), hashlib.sha256(path.read_bytes()).hexdigest(), figure


def _keep(key: tuple, found: dict) -> None:
    _KEPT[key] = (found["run"], found["chosen"], found["sources"])
    while len(_KEPT) > 16:
        del _KEPT[next(iter(_KEPT))]


def _known(source: dict) -> tuple:
    key = _key(source["path"], source.get("figure"))
    if key not in _KEPT:
        open_source(Path(source["path"]), _engine(), figure=source.get("figure"))
    return _KEPT[key]


def _engine() -> dict:
    with chartjob.project() as folder:
        return chartrender.engine_identity(folder)


def plan(document: dict, view: dict) -> list[dict]:
    """每处用户修改一条写回记录。"""
    source, edits = document["source"], document["overrides"]
    if not edits:
        return []
    _, _, sources = _known(source)
    planned = writeback.plan(edits, document, dict(view, after=view["after"]()), sources)
    return [
        dict(
            source={"path": source["path"], "sha256": source["sha256"]},
            object=edit["gid"],
            prop=edit["prop"],
            before=view["before"].get(edit["gid"], {}).get(edit["prop"]),
            after=edit["value"],
            locators=[] if "reason" in how else [how],
            affected=[edit["gid"]],
            writable="reason" not in how,
            reason=how.get("reason", ""),
        )
        for edit, how in zip(edits, planned, strict=True)
    ]


def write(document: dict, records: list[dict], out_path: Path, home: str = "") -> None:
    need(records, "matlab_nothing_to_write")
    source = Path(document["source"]["path"])
    ran, chosen, _ = _known(document["source"])
    elsewhere = bool(home) and Path(home).resolve() != source.parent.resolve()
    written = writeback.copy_bytes(
        source.read_bytes(), ran, chosen, records, source.parent if elsewhere else None
    )
    Path(out_path).write_bytes(written)
    _wrote.alone, _wrote.ran = elsewhere, ran


def picture_differs(theirs: dict, preview: bytes) -> bool:
    """副本导出页与预览的图元是否有别；文字的内容与样式由共用流程逐项比。"""
    width, height = theirs["size"]
    with tempfile.TemporaryDirectory() as temp:
        ours = page_of(preview, width, height, Path(temp) / "ours.pdf")
        source = Path(temp) / "source.pdf"  # 位图要再读一次来源页，打开时的文件已经删了
        source.write_bytes(theirs["pdf"])
        a, b = (dict(page, texts=[]) for page in (dict(theirs["page"], path=str(source)), ours))
        b, _ = edges.drop_unprinted(a, b, theirs["edges"])
        return bool(paint.compare(a, b, None, theirs["bands"]))


def parts(found: dict, engine: dict) -> dict:
    width, height = found["page"]["width_pt"], found["page"]["height_pt"]
    panels = [a["id"] for a in found["axes"]]
    names = [*panels, *(s["id"] for s in found["series"])]
    names += [legend["node"] for legend in found["legends"]]
    names += [s["cbar_node"] for s in found["series"] if "cbar_node" in s]
    names += [t["id"] for t in found["texts"]]
    nodes = "".join(f'<g id="{n}"><rect width="1" height="1" fill="none"/></g>' for n in names)
    root = ET.fromstring(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}pt" height="{height}pt" '
        f'viewBox="0 0 {width} {height}">{nodes}</svg>'
    )
    entries = [{"object": f"series:{s['id']}", "node": s["id"]} for s in found["series"]]
    entries += [
        {"object": f"axes:{s['axes']}", "node": s["cbar_node"]}
        for s in found["series"]
        if "cbar_node" in s
    ]
    entries += [{"object": f"axes:{n}", "node": n} for n in panels]
    entries += [{"object": f"text:{t['id']}", "node": t["node"]} for t in found["texts"]]
    scene, chart, overrides, _ = chartpage.bound_page(
        root,
        engine,
        found["axes"],
        found["series"],
        found["dataset"],
        entries,
        found["overrides"],
        [],
        legends=found["legends"],
        texts=found["texts"],
        metric_compatible_fonts=True,
        default_fontfamily=found["default_fontfamily"],
        fallback_fontfamilies=found["fallback_fontfamilies"],
        math_layout=found["math_layout"],
    )
    return {"scene": scene, "chart": chart, "overrides": overrides}


def render(folder, document: dict) -> bytes:
    scene = document["scene"]
    inventory = svgscene.scene_inventory(scene)
    svg, _ = chartrender.compose_declared(
        scene,
        document["chart"]["model"],
        document["chart"]["binding"],
        chartrender.source_frame(scene, inventory),
        chartprofile.NATIVE_PROFILE,
        document["overrides"],
        scaffold=functools.partial(chartrender.scaffold, folder),
    )
    return svg


def page_of(svg: bytes, width: float, height: float, out: Path) -> dict:
    """画面按应用导出 PDF 的同一条路写出来，再读成图元。"""
    from .rendercore import facade
    from .rendercore.pdfwriter import write_pdf
    from .rendercore.svgir import svg_to_ir

    provider, files = facade.provider(), {}
    page, _ = svg_to_ir(svg, width, height, provider, files=files, compact_path_instances=True)
    write_pdf(page, out, provider, files=files)
    return paint.read(out)


def from_export(facts_path, pdf_path, engine: dict, *, custom_background: bool = False) -> dict:
    """一张图的提取结果与导出页 → 图表文档的部件；与导出页对不上就拒绝。"""
    facts = json.loads(Path(facts_path).read_text(encoding="utf-8-sig"))
    facts["custom_background"] = custom_background
    return from_page(facts, paint.read(pdf_path), engine)


def from_page(facts: dict, ref: dict, engine: dict) -> dict:
    """``ref`` 是来源导出页读出的图元（``paint.read``）。"""
    found = build.build(facts, ref)
    width, height = found["page"]["width_pt"], found["page"]["height_pt"]
    with chartjob.project() as folder, tempfile.TemporaryDirectory() as temp:

        def draw(draft):
            chartjob.checkpoint()
            svg = render(folder, parts(draft, engine))
            return page_of(svg, width, height, Path(temp) / "ours.pdf")

        ref, crowded = fit.anchored(found, ref)
        if crowded:
            raise Refusal("matlab_picture_mismatch", differences=crowded)
        try:
            fitted = fit.calibrate(found, ref, draw)
            ours, unprinted = edges.drop_unprinted(ref, draw(fitted), edges.boxes(fitted))
            wrong = paint.compare(ref, ours, fit.turned_labels(fitted), fit.colour_bands(fitted))
        except chartmodel.ChartModelError as error:  # 共用模型装不下的图
            raise Refusal("matlab_not_supported", what="model", detail=str(error)) from error
    if wrong:
        raise Refusal("matlab_picture_mismatch", differences=wrong)
    return {
        **parts(fitted, engine),
        # 来源导出页漏画了压在边上的点，画面里补全
        "notices": fitted["notices"]
        + ([dict(code="matlab_edge_marks_shown")] if unprinted else []),
        "nominal_sizes": fitted["nominal_sizes"],
        "sources": fitted["sources"],
        "source_marks": dict(
            page=ref,
            size=(width, height),
            bands=fit.colour_bands(fitted),
            edges=edges.boxes(fitted),
            pdf=Path(ref["path"]).read_bytes() if "path" in ref else b"",
        ),
    }
