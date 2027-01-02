"""R (ggplot2) source for chart documents: run the script, fill the draft, write the copy.

The draft holds chart-model sections plus ``overrides``. Sizes and styles come from
the theme and the gtable; where text and legend keys must land comes from R's own
drawing of the same figure. ``calibrate`` turns those landing points into padding
and offsets by rendering the draft, so no measured number is written down here.
Figures this format cannot express are refused, never approximated.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

from tavotto import chartjob, chartrender, svgscene
from tavotto.engine import chartpage, chartprofile, rlocate
from tavotto.rchart import (
    TOLERANCE_PT as TOLERANCE_PT,
    Refusal,
    _need,
    axes,
    bars,
    drawing,
    jitter,
    labels,
    layers,
    legend,
    scripts,
    text,
    theme,
)
from tavotto.rchart.drawing import (
    _compare as _compare,
    _overlap as _overlap,
    _unlike as _unlike,
    display,
    painted,
)
from tavotto.rchart.svg import _corners, _unread, background, landmarks

_R = Path(__file__).parent / "resources" / "chart_r"
_ran = threading.local()


def _run(script: Path, work: Path, home: str = "", figure: int | None = None) -> dict:
    chartjob.checkpoint()
    rscript = rlocate.find_rscript()
    _need(rscript, "r_not_found")
    try:
        done = chartjob.run_owned(
            [rscript, str(_R / "r_chart.R"), str(script), str(work)],
            timeout=120,
            env=dict(
                os.environ,
                LANG="en_US.UTF-8",
                TMPDIR=str(work.resolve()),
                TAVOTTO_SCRIPT_DIR=home,
                TAVOTTO_SCRIPT_FIGURE=scripts.request(figure),
                TAVOTTO_SCRIPT_ENCODING=scripts.encoding(script.read_bytes()),
            ),
        )
        _need(done.returncode == 0, "r_script_failed")
        facts = json.loads((work / "r.json").read_text(encoding="utf-8"))
    except (OSError, subprocess.TimeoutExpired, UnicodeError, json.JSONDecodeError):
        # R's stderr, exceptions and command line can all contain user data.
        raise Refusal("r_script_failed") from None
    scripts.check_selection(facts, figure)
    if refused := facts.get("refuse"):
        error = Refusal(refused["code"], **(refused["params"] or {}))
        # The R reply lives only in the private run directory. Keep its message
        # out of exception arguments and the portable refusal parameters.
        local = facts.get("local_only")
        if error.reason_code == "r_script_failed" and isinstance(local, dict):
            if isinstance(message := local.get("message"), str):
                error.local_only = {"message": message}
        raise error
    return facts


def _read(script: Path, home: str, figure: int | None) -> tuple[dict, str]:
    with tempfile.TemporaryDirectory() as tmp:
        options = {} if figure is None else {"figure": figure}
        facts = _run(script, Path(tmp), home, **options)
        return facts, (Path(tmp) / "source.svg").read_text(encoding="utf-8")


def draft(script: Path, home: str = "", figure: int | None = None) -> tuple[dict, dict]:
    """(facts read from R, draft built from them); ``home`` is where its own files are."""
    script = Path(script).resolve()
    ran, _ran.copy = getattr(_ran, "copy", None), None
    if ran and ran[0] == (_hash(script), home, figure):  # 刚写出副本时已经跑过同样的内容
        facts, source = ran[1]
    else:
        key = None if home else _what_ran(script, figure)
        facts, source = _read(script, home, figure)
        if key:
            _keep(key, copy.deepcopy(facts))
    return facts, build(facts, source)


def build(facts: dict, source: str) -> dict:
    panel = facts["cells"]["panel"]
    indexed = layers.read(facts)
    entries = [layer for layer in indexed if layer.kind != "labels"]
    spans = [guide["span"] for guide in facts["guides"]]
    words = [f["span"] for f in (facts.get("faces") or {}).values()]
    if found := _unread(
        source, legend_spans=spans, text_spans=words, **layers.features(entries, facts)
    ):
        raise Refusal(found[0], what=found[1])
    panel_svg, pieces = legend.split(source, facts["guides"], source=True)
    marks = landmarks(panel_svg, float("inf"), set())
    measured = layers.measure(entries, panel_svg, float("inf"), facts)
    all_marks = landmarks(source, float("inf"), set())
    family = theme.font(all_marks)
    overrides = []

    def put(gid, **values):
        # The manifest reports lengths to two places; ask for what can be read back.
        # Steps are in data units and must keep their digits.
        overrides.extend(
            dict(
                gid=gid,
                prop=k,
                value=round(v, 2) if isinstance(v, float) and k != "minor_step" else v,
            )
            for k, v in values.items()
        )

    axis = axes.build(facts, put)
    panel_labels, page_marks, text_metrics = labels.split(indexed, marks)
    if text_metrics is not None:
        # A guide can precede the plot title. Keep the measured panel labels
        # and take all other text in paint order from the complete drawing.
        n = len(marks["texts"]) - len(page_marks["texts"])
        text_metrics[n:] = [(m, None) for m in all_marks["texts"][n:]]
    legend_steps = []
    guides, names = legend.read(facts, entries, pieces, marks, put, legend_steps)
    sections = layers.build(entries, marks, names, put)
    # A layer can produce both a range and its point. Clip by emitted series.
    if facts["clip"] and any(s["kind"] == "scatter" for s in sections["series"]):
        axis["clip_data"] = True
    texts, titled, own_steps = text.build(facts, page_marks, put)
    labels.build(panel_labels, panel, texts, put, clip=facts["clip"])
    targets, steps = axes.targets(facts, page_marks, titled, put, axis)

    # A legend rebuild re-samples the series, so lay the legend out before any
    # individual mark is painted. R keeps the key at the group style.
    overrides.sort(key=lambda o: ".legend" not in o["gid"])
    return dict(
        page=facts["page"],
        line_step=text.line_step(steps + legend_steps, own_steps),
        default_fontfamily=family,
        axes=[axis],
        **sections,
        legends=legend.bindings(guides, axis, sections),
        texts=texts,
        overrides=overrides,
        targets=targets,
        source_texts=all_marks["texts"],
        source_keys=[g.marks["keys"] for g in guides],
        # Count every pen in a statistical key, including a stroke hidden
        # exactly under a second opaque stroke. Keep the full-page check too.
        source_glyphs=[
            display(piece, keep_covered=True) if g.marks.get("composite") else None
            for g, piece in zip(guides, pieces, strict=True)
        ],
        panel=panel,
        **measured,
        source_paint=[g.paint for g in guides],
        source_segments=drawing.segments(source, float("inf")),
        source_areas=painted(source, float("inf")),
        source_marks=display(source, text_metrics=text_metrics),
        source_background=background(source, _corners(panel)),
    )


def calibrate(found: dict, render, passes: int = 3) -> dict:
    """Fit padding and offsets by drawing: ``render(draft) -> svg``.

    This is an automatic fit, not a formula. The result is checked by ``verify``.
    """
    result = copy.deepcopy(found)
    axes.prepare(result)
    for _ in range(passes):
        panel, _ = legend.split(render(result), result["legends"])
        marks = landmarks(panel, float("inf"), set())
        ours = functools.partial(text.locate, marks)
        axes.calibrate(result, ours)
    return result


def verify(found: dict, svg: str) -> list[dict]:
    """Preserve the order of differences, including the final check of all visible paint."""
    panel, pieces = legend.split(svg, found["legends"])
    marks = landmarks(svg, float("inf"), set())
    wrong = text.verify(found["source_texts"], marks["texts"])
    wrong += legend.verify(found, pieces)
    for glyphs, piece in zip(found["source_glyphs"], pieces, strict=True):
        if glyphs is not None:
            wrong.extend(_compare(glyphs, display(piece, keep_covered=True)))
    wrong += layers.verify(found, panel, float("inf"))
    wrong += drawing.verify(found, svg, float("inf"))
    return wrong


def _parts(found: dict, engine: dict) -> dict:
    # Matplotlib writes physical SVG dimensions to six decimal places in points.
    # Match the frame here without changing R's device size or measured layout.
    width, height = (round(found["page"][key], 6) for key in ("width_pt", "height_pt"))
    names = ["panel", *(s["id"] for s in found["series"])]
    names += [g["node"] for g in found["legends"]]
    names += [t["id"] for t in found["texts"]]
    nodes = "".join(f'<g id="{n}"><rect width="1" height="1" fill="none"/></g>' for n in names)
    root = ET.fromstring(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}pt" height="{height}pt" '
        f'viewBox="0 0 {width} {height}">{nodes}</svg>'
    )
    entries = [{"object": f"series:{s['id']}", "node": s["id"]} for s in found["series"]]
    entries.append({"object": "axes:panel", "node": "panel"})
    entries += [{"object": f"text:{t['id']}", "node": t["node"]} for t in found["texts"]]
    family = found["default_fontfamily"]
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
        column_metadata=found["column_metadata"],
        **({"default_fontfamily": family} if family else {}),
        **({"line_step": found["line_step"]} if found["line_step"] else {}),
    )
    return {"scene": scene, "chart": chart, "overrides": overrides}


def scaffold(folder, model, frame, **options):
    """Use the same check on opening, calibration and every subsequent edit."""
    result = chartrender.scaffold(folder, model, frame, check_font_faces=True, **options)
    missing = result["facts"].get("missing_font_face", {})
    _need(not missing, code="r_font_face_unavailable", **missing)
    return result


def _render(folder: Path, parts: dict) -> str:
    scene = parts["scene"]
    inventory = svgscene.scene_inventory(scene)
    svg, _ = chartrender.compose_declared(
        scene,
        parts["chart"]["model"],
        parts["chart"]["binding"],
        chartrender.source_frame(scene, inventory),
        chartprofile.NATIVE_PROFILE,
        parts["overrides"],
        scaffold=functools.partial(scaffold, folder),
    )
    return svg.decode("utf-8")


def _notices(texts: list) -> list[dict]:
    """What the user should know about a picture that did open."""
    from matplotlib import font_manager

    from tavotto.engine import chartmanifest, facemetadata

    missing = set()
    for family, face in {(t["family"], t.get("face", "")) for t in texts if t["family"]}:
        bold, italic = "bold" in face, "italic" in face
        prop = font_manager.FontProperties(
            family=[family],
            weight="bold" if bold else "normal",
            style="italic" if italic else "normal",
        )
        try:
            path = font_manager.findfont(prop, fallback_to_default=False)
            if bold or italic:
                # findfont may return a regular file for a missing bold or italic
                # face in an installed family. Match the worker's style check.
                index = facemetadata.font_face_index(path)
                if not chartmanifest.supports_font_style(
                    path, index, font_manager.get_font(path), prop, bold, italic
                ):
                    missing.add(family)
        except (ValueError, OSError, RuntimeError):
            missing.add(family)
    # Positions still follow R's anchors, which do not depend on the glyph widths.
    return [
        dict(code="r_font_unavailable", params={"family": family}) for family in sorted(missing)
    ]


def open_source(path: Path, engine: dict, home: str = "", figure: int | None = None) -> dict:
    """The parts of a chart document for one script; refuses what does not match R."""
    _, found = draft(Path(path), home, figure)
    with chartjob.project() as folder:
        render = functools.partial(lambda d: _render(folder, _parts(d, engine)))
        fitted = calibrate(found, render)
        wrong = verify(fitted, render(fitted))
    _need(not wrong, "r_picture_mismatch", differences=wrong)
    notices = _notices(found["source_texts"])
    return {
        **_parts(fitted, engine),
        "notices": notices,
        "source_marks": found["source_marks"],
        "figure": figure,
    }


_KEPT: dict[tuple, tuple] = {}


def _hash(path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def _stamp(path) -> tuple:
    try:
        found = os.stat(path)
    except OSError:
        return (str(path), None)
    return (str(path), found.st_mtime_ns, found.st_size)


def _what_ran(script: Path, figure: int | None) -> tuple:
    """脚本本身与运行它的处境：路径、内容、运行目录、环境变量。"""
    environment = json.dumps(sorted(os.environ.items()))
    return (
        str(script),
        _hash(script),
        figure,
        os.getcwd(),
        hashlib.sha256(environment.encode("utf-8", "surrogateescape")).hexdigest(),
    )


def _what_it_used(inputs: dict) -> tuple:
    """R 报上来的数据文件、R 与各包的版本；外加会改变脚本行为的启动文件。"""
    home = Path.home()
    profiles = [home / ".Rprofile", home / "Documents" / ".Rprofile", Path.cwd() / ".Rprofile"]
    profiles += [Path(inputs["rhome"]) / "etc" / "Rprofile.site"]
    profiles += [os.environ[k] for k in ("R_PROFILE", "R_PROFILE_USER") if os.environ.get(k)]
    return (
        tuple(_hash(path) for path in inputs["reads"]),
        _stamp(rlocate.find_rscript()),
        tuple(_stamp(Path(p) / "DESCRIPTION") for p in inputs["packages"]),
        tuple(_stamp(p) for p in inputs["libraries"]),
        tuple(_stamp(p) for p in profiles if Path(p).exists()),
    )


def _keep(key: tuple, facts: dict) -> None:
    inputs = facts.get("inputs")
    if not inputs or (used := _what_it_used(inputs))[-1]:  # 有启动文件：说不清读了什么
        return
    _KEPT[key] = (used, facts)
    while len(_KEPT) > 16:
        del _KEPT[next(iter(_KEPT))]


def _facts(script: Path, figure: int | None = None) -> dict:
    """原脚本的 R 结果。编辑时输入一样就沿用上次的；存回时永远重跑。"""
    key = _what_ran(script, figure)
    if chartjob.is_reusing() and (found := _KEPT.get(key)):
        used, facts = found
        if _what_it_used(facts["inputs"]) == used:
            return layers.Facts(copy.deepcopy(facts))
    facts, _ = _read(script, "", figure)
    _keep(key, copy.deepcopy(facts))
    return layers.Facts(facts)


def plan(document: dict, view: dict) -> list[dict]:
    """One write-back record for every edit the user made."""
    source = document["source"]
    facts = _facts(Path(source["path"]), source.get("figure"))
    entries = layers.read(facts)
    records = layers.data_records(entries, document)
    given = {(edit["gid"], edit["prop"]) for edit in document["overrides"]}
    scoped = (
        len(entries) > 1
        or entries[0].kind != "bars"
        or bars.needs_layer_edits(entries[0], document["overrides"])
    )
    for edit in document["overrides"]:
        record = dict(
            source={"path": source["path"], "sha256": source["sha256"]},
            object=edit["gid"],
            prop=edit["prop"],
            before=view["before"].get(edit["gid"], {}).get(edit["prop"]),
            after=edit["value"],
            locators=[],
            affected=[edit["gid"]],
            writable=False,
            reason="",
        )
        records.append(record)
        if scoped:
            record["scoped"] = True
        if legend.owns(facts["guides"], edit["gid"]):
            record["reason"] = (
                "r_label_write_unsupported"
                if edit["prop"] in ("text", "title")
                else "r_legend_write_unsupported"
            )
        elif at := text.TITLE.fullmatch(edit["gid"]):
            item = document["chart"]["model"]["texts"][int(at[1])]
            key = item["id"]
            if label := labels.ID.fullmatch(key):
                labels.plan(entries, record, label, view["before"].get(edit["gid"], {}), item)
            else:
                text.plan(record, key)
        else:
            layers.plan(entries, record, given)
    jitter.locate(records, entries)
    return records


def picture_differs(theirs: list, preview: bytes) -> bool:
    """Whether the preview shows something other than the marks R drew."""
    return bool(drawing.compare_svg(theirs, preview.decode("utf-8")))


def write(document: dict, records: list[dict], out_path: Path, home: str = "") -> None:
    """Apply the edits at draw time, leaving the user's statements and objects intact."""
    script = Path(document["source"]["path"])
    _need(records, "r_nothing_to_write")
    block = jitter.write(_R, document, records) + layers.write(_R, ".plot", records)
    home = home or str(script.parent)
    figure = document["source"].get("figure")
    # The scene already records the original physical canvas, including the
    # 5 x 4 inch default in documents created before we honoured ggsave().
    _, frame = svgscene.parse_scene(document["scene"].encode("utf-8"))
    output = scripts.copy_bytes(
        _R,
        document["source"],
        home,
        block,
        filename=Path(out_path).name,
        canvas_pt=(frame["w_pt"], frame["h_pt"]),
    )
    with tempfile.TemporaryDirectory() as tmp:
        copied = Path(tmp) / script.name
        copied.write_bytes(output)
        facts, source = _read(copied, home, figure)
    Path(out_path).write_bytes(output)
    # 紧接着的核对要打开同一份内容，不必让 R 再跑一次
    _ran.copy = ((_hash(out_path), home, figure), (facts, source))
