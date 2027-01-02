"""The Origin half of saving an edited copy of an archived project.

Where each field lands in the project's records, how one page is planned, redrawn and
verified, and which bytes are written. The steps every source needs are in ``saveflow``.
Nothing here reads a request, builds a response or publishes a file: ``plan_copy`` takes
the request's ``pages`` and the archived bytes, borrows rendering from a ``Host`` and
returns ``SaveRefused`` when no copy can be made.
"""

from __future__ import annotations

import copy
import dataclasses
import functools
import logging
import math
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import pdfbackend
from . import saveflow
from .patchspec import SourcePatch, from_source, make_patch
from .saveflow import Copy, SaveRefused, refused_save

if TYPE_CHECKING:
    from .originchart import ProjectPages
    from .originwrite import ProjectEdits

LOG = logging.getLogger("tavotto")


def refusal_params(exc: BaseException) -> dict:
    """The English detail, plus the code the interface words in its own language."""
    codes = getattr(exc, "codes", ())
    reasons = [c for c in codes if isinstance(c, str) and c.startswith("origin_")]
    return {"detail": str(exc), **({"reasons": reasons} if reasons else {})}


def origin_render(
    host,
    raw,
    engine,
    page,
    *,
    selected=None,
    suggest_layers=False,
    fields=None,
    layout=None,
    like=None,
    stacking=...,
    **page_options,
):
    """Keep compatibility defaults on the Origin importer, including for archived pages."""
    from .. import chartbundle, svgscene
    from . import chartprofile, originchart, originlayers, originreplay

    if layout is None:
        layout = {}
    view = page if isinstance(page, originlayers.LayerView) else None
    if selected is None:
        selected = originchart.select_page(raw, view.page if view else page)
    if engine is None:
        engine = host.engine_identity()
    source, chart, edits, omissions = originchart.import_view(
        raw,
        selected,
        engine,
        view=view,
        suggest_layers=suggest_layers,
        check_state=lambda chart, edits: chartbundle.validate_render_state(
            chart, chartprofile.NATIVE_PROFILE, edits
        ),
        fields=fields,
        layout=layout,
        **page_options,
    )
    frame = host.source_frame(source, svgscene.scene_inventory(source))
    # 重放归档时只认归档自己的记录；全新读入才按第一次画出来的结果记。
    detect = stacking is ... and like is None
    if stacking not in (..., None):
        chart["binding"]["stacking"] = stacking
    if like is not None:
        chart = originreplay.drawn_like(chart, like)

    def render(patches, binding, model=None):
        return host.compose_chart(
            source,
            model or chart["model"],
            binding,
            frame,
            chartprofile.NATIVE_PROFILE,
            patches,
        )

    if legends := chart["binding"].get("legend"):
        boxes = originchart.legend_boxes(layout)

        @functools.cache
        def measure_legends():
            # Only free layouts need a second draw. Measure all authored rows
            # together, before hidden series or a hidden legend collapse them.
            visibility = {(gid, "visible") for gid, _ in boxes.values()}
            measurement = [e for e in edits if (e["gid"], e["prop"]) not in visibility]
            complete = [dict(leg, follow_visibility=False) for leg in legends]
            _, scaffold = render(measurement, {**chart["binding"], "legend": complete})
            return {el["gid"]: el for el in scaffold["manifest"]["elements"]}

        for legend in legends:
            gid, box = boxes[legend["id"]]
            edits = originchart.fit_legend(legend, edits, measure_legends, frame, box, gid)
    svg, scaffold = render(edits, chart["binding"])
    if detect:
        series = {
            gid
            for role, info in scaffold["roles"].items()
            if role.startswith("series:")
            for gid in info["gids"]
        }
        parts = tuple(gid + "." for gid in series)
        shown = [
            e
            for e in edits
            if e["prop"] != "visible"
            or e["value"]
            or not (e["gid"] in series or e["gid"].startswith(parts))
        ]
        # 文件里藏着系列或其中几项时按都画着判定，存回隐藏后重新读入才和原来一样叠。
        model = chart["model"]
        drawn = [
            {**sr, "style": {**sr["style"], "visible": True}}
            if sr.get("style", {}).get("visible") is False
            else sr
            for sr in model["series"]
        ]
        hidden_series = len(shown) != len(edits) or drawn != model["series"]
        if hidden_series:
            full = render(shown, chart["binding"], {**model, "series": drawn})[1]
        else:
            full = scaffold
        if found := full["composition"].get("hidden_stacking"):
            chart["binding"]["stacking"] = found
            if hidden_series:
                svg, scaffold = render(edits, chart["binding"])
    return source, chart, edits, omissions, svg, scaffold


def _origin_local_thumbnail(host, before, after, native, width, omissions):
    from .. import svgasset
    from . import originpreview

    _, chart, edits, _, svg, scaffold = before
    model, new_edits, new_svg, manifest = after

    def effective(patches):
        return {(e["gid"], e["prop"]): e["value"] for e in patches}

    old, new = effective(edits), effective(new_edits)
    missing = object()
    changed = {
        gid
        for gid, key in old.keys() | new.keys()
        if old.get((gid, key), missing) != new.get((gid, key), missing)
    }
    if changed:
        if chart["model"] != model:
            return None
        return originpreview.update_scale(
            native, scaffold["roles"], changed, svg, new_svg, host.thumbnail
        )
    if omissions != ["colorbar_style"]:
        return None

    def render_pair():
        _, size = svgasset.inspect_bytes(svg)
        frame = size["w_pt"], size["h_pt"]
        return host.thumbnail(svg, frame, width), host.thumbnail(new_svg, frame, width)

    return originpreview.update_cells(
        native, chart["model"], model, scaffold, manifest, render_pair
    )


def _origin_sibling_cell_thumbnail(
    host, original, prepared, engine, page, native, width, omissions
):
    if omissions != ["colorbar_style"]:
        return None
    before = origin_render(host, original.raw, engine, page, selected=original.select(page))
    _, chart, edits, _, svg, scaffold = origin_render(
        host, prepared.raw, engine, page, selected=prepared.select(page)
    )
    after = chart["model"], edits, svg, scaffold["manifest"]
    return _origin_local_thumbnail(host, before, after, native, width, omissions)


def _origin_page_thumbnail(host, project, engine, page, width):
    from .. import svgasset

    _, _, _, _, svg, _ = origin_render(
        host, project.raw, engine, page, selected=project.select(page)
    )
    _, size = svgasset.inspect_bytes(svg)
    return host.thumbnail(svg, (size["w_pt"], size["h_pt"]), width)


def _literal_objects(manifest, overrides, formulas):
    """Page texts whose ``$…$`` the preview does not parse (``origintext.drawn_as_formula``)."""
    from . import origintext

    originals = {
        element["gid"]: field["value"]
        for element in manifest["elements"]
        if element["gid"].startswith("fig.texts_")
        for field in element["editable"]
        if field["prop"] == "text"
    }
    return {
        patch["gid"]
        for patch in overrides
        if patch["prop"] == "text"
        and patch["gid"] in originals
        and isinstance(value := patch["value"], str)
        and "$" in value
        and not origintext.drawn_as_formula(value, originals[patch["gid"]], formulas)
    }


def _split_ticks(model):
    """Which tick groups a chart split, and how the labels then keep clear of them."""
    return [
        (
            sorted(ax.get("secondary_ticks", ())),
            "x" in ax.get("secondary_ticks", ())
            and (ax.get("tick_label_pad", {}).get("x") or {}).get("anchor") == "auto",
        )
        for ax in model["axes"]
    ]


@dataclasses.dataclass
class _OriginPagePlan:
    name: str | None
    whole: bool
    edits: ProjectEdits
    hot: Any
    widened: list[str]
    worksheet_changed: bool
    refresh_preview: Callable[[ProjectPages], tuple[bytes, str]]
    verify: Callable[[bytes], SaveRefused | None]
    #: ``reopen(candidate)`` -> (worksheet, manifest, SVG, captions) as a fresh import reads them.
    reopen: Callable[[bytes], tuple[dict, dict, str, dict]]
    dataset: dict
    #: Values ``verify`` accepted as storage rounding but large enough to name.
    rounded: list[dict]
    #: Objects whose wording went in as bare characters.
    bare_wordings: frozenset


def _restated(hot, embedded):
    """The displayed overrides as the copy states them, or ``None`` when that changes nothing.

    Typed script characters are saved as the runs a fresh import reads as formulas.
    """
    from . import origintext

    if not hot.chart["model"].get("title_formulas"):
        return None
    stored = {p["gid"]: p["value"] for p in embedded.overrides if p["prop"] == "text"}
    return origintext.spelled_scripts(hot.overrides, stored)


def _plan_origin_page(host, body, project):
    """Resolve one displayed snapshot on the archived bytes and retain its final-file checks."""
    from .. import chartbundle
    from . import (
        chartmodel,
        chartprofile,
        opju,
        originaxisstyle,
        originchart,
        originibox,
        originlayers,
        originmatrix,
        originpie,
        originpolar,
        originprofiles,
        originreplay,
        originscaleaxis,
        originsoftsave,
        originspatialtitles,
        originternary,
        origintext,
        origintextbox,
        originworksheet,
        originwrite,
    )

    original = project.raw
    ref = body["origin_source"]
    name = ref.get("page")
    if name is not None and not isinstance(name, str):
        return refused_save(host, "origin_copy_unavailable", 409, {"detail": "Invalid graph page"})
    view = None
    if "layer" in ref:
        if not name or type(ref["layer"]) is not int:
            return refused_save(
                host, "origin_copy_unavailable", 409, {"detail": "Invalid graph layer"}
            )
        view = originlayers.LayerView(name, ref["layer"])
    page = view or name
    file_id = body.get("id")
    if (
        not isinstance(file_id, str)
        or not file_id
        or not isinstance(body.get("chart_revision"), str)
    ):
        return refused_save(
            host, "origin_copy_unavailable", 409, {"detail": "Missing displayed chart revision"}
        )
    source_ref = {"chart_source": body["chart_source"]} if "chart_source" in body else {}
    hot = host.render_snapshot(
        file_id,
        body.get("chart"),
        render_profile=body.get("render_profile", chartprofile.NATIVE_PROFILE),
        overrides=body.get("patches", []),
        **source_ref,
    )
    if hot.render_revision != body["chart_revision"]:
        raise ValueError("The displayed chart revision has changed")
    embedded = chartbundle.extract_chart(hot.input_svg)
    if embedded is None:
        raise ValueError("Missing original worksheet binding")
    # 属性栏改不了的坐标项，经接口硬写的也不存进副本，逐项列进「未写入」。
    held = {
        (element["gid"], field["prop"])
        for element in hot.manifest["elements"]
        for field in element.get("locked_fields", ())
    }
    if asked := sorted(held & {(p["gid"], p["prop"]) for p in hot.overrides}):
        raise opju.not_written("This axis is locked by the page layout", *asked)
    if spelled := _restated(hot, embedded):
        hot = host.render_snapshot(
            file_id,
            hot.chart,
            render_profile=hot.render_profile,
            overrides=spelled,
            **source_ref,
        )
    # A project stores a legend as a page position and minor ticks as a count.
    # Say a named corner or an automatic interval that way before saving,
    # provided the page stays pixel for pixel what is on screen.
    for spell_out in (originwrite.pinned_legend_overrides, originwrite.explicit_minor_overrides):
        if not (spelled := spell_out(hot.overrides, hot.manifest)):
            continue
        placed = host.render_snapshot(
            file_id,
            hot.chart,
            render_profile=hot.render_profile,
            overrides=spelled,
            **source_ref,
        )
        if host.compare_manifests(hot.manifest, placed.manifest)[0]:
            continue
        host.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="origin-spelled-", dir=host.cache_dir) as temp:
            if pdfbackend.compare_svg_preview_pixels(
                hot.svg, placed.svg, host.replay_width, Path(temp)
            ):
                hot = placed
    # Same-source previews must use the displayed profile and source reference.
    # A replacement source has its own explicit render in preview_source below.
    render_preview = functools.partial(
        host.render_snapshot, file_id, render_profile=hot.render_profile, **source_ref
    )

    def preview_required(code, params, released=()):
        # A proposed edit is only valid for the exact file the user saw.
        host.assert_source(hot.path, hot.source_sha256)
        patches = params.get("patches") or params.get("floor_layout", {}).get("patches") or ()
        # Only what was marked where it was read from the file, and inherited
        # values the preview releases. The page counts all else as modifications.
        proposed = {(p["gid"], p["prop"]) for p in patches}
        original = [
            {"gid": p["gid"], "prop": p["prop"]}
            for p in (*patches, *(r for r in released if (r["gid"], r["prop"]) not in proposed))
            if isinstance(p, SourcePatch)
        ]
        if original:
            params = {**params, "original": original}
        return refused_save(host, code, 409, params)

    def layout_model():
        # Layout upgrades only mutate axes and series. Keep the worksheet read-only.
        model = hot.chart["model"]
        return {
            **model,
            "axes": copy.deepcopy(model["axes"]),
            "series": copy.deepcopy(model["series"]),
        }

    fields, layout = {}, {}
    engine = hot.chart["model"]["engine"]
    # Only the immutable source can share a page selection. Verification
    # must parse the actual candidate bytes and use a fresh reader.
    selected = project.select(name)
    render_original = functools.partial(
        origin_render,
        host,
        original,
        engine,
        page,
        selected=selected,
        like=embedded.model,
        stacking=hot.chart["binding"].get("stacking"),
    )
    replay_options = originreplay.archive_options(embedded.chart, hot.chart["model"])

    def read_base(**options):
        # A previous caption/axis probe may have bound fields that the
        # matching reader did not expose. Only its own records can be edited.
        fields.clear()
        layout.clear()
        source, state, initial, *output = render_original(
            fields=fields, layout=layout, **(replay_options | options)
        )
        model = originibox.archived_positions(state["model"], hot.chart["model"])
        model, initial = originternary.archived_tick_pens(model, embedded.model, initial)
        model = originreplay.archived_curve_styles(fields, layout, model, embedded.model["series"])
        model = originreplay.archived_axis_labels(
            original, fields, layout, model, embedded.model, hot.chart["model"]
        )
        return source, {**state, "model": model}, initial, *output

    def drawing_present(key):
        return layout.get(key) or any(
            layer["layout"].get(key) for layer in layout.get("layers", ())
        )

    # A chart that a fresh import splits the same way is not an archived one: it
    # keeps today's refusals, above all when the written copy is read again.
    try:
        _, today, today_edits, _ = originchart.import_view(original, selected, engine, view=view)
        opens_today = True
    except opju.OriginFormatError:
        today, today_edits, opens_today = None, [], False
    if today and _split_ticks(today["model"]) == _split_ticks(hot.chart["model"]):
        replay_options.update(saved_split_ticks=None, saved_tick_pad=False)
    drawing = originreplay.drawing_options(hot.chart["model"], today and today["model"])
    moved = today and originreplay.moved_titles(hot.chart["model"], today["model"])
    whole_steps = False
    if moved:
        _, whole, _, _ = originchart.import_view(
            original, selected, engine, view=view, native_title_full_steps=False
        )
        whole_steps = originreplay.whole_step_titles(moved, whole["model"])
    replay_options["native_title_full_steps"] = not whole_steps
    resized = today and originreplay.resized_texts(
        embedded.model, embedded.overrides, today["model"], today_edits
    )
    whole_points = False
    if resized:
        _, whole, whole_edits, _ = originchart.import_view(
            original, selected, engine, view=view, native_half_point_text=False
        )
        halved = originreplay.resized_texts(
            whole["model"], whole_edits, today["model"], today_edits
        )
        whole_points = originreplay.whole_point_texts(halved, embedded.model, embedded.overrides)
    replay_options["native_half_point_text"] = not whole_points
    replay_options.update(drawing)
    replay_options["native_column_edge_scale"] = originreplay.scaled_column_edges(
        hot.chart["model"], today and today["model"]
    )
    replay_options["native_layer_names"] = originreplay.named_layer_marks(
        hot.chart["model"], today and today["model"]
    )
    replay_options["native_mean_slots"] = not originreplay.means_painted_last(hot.source_svg)
    baseline = read_base()
    # Static palette strips live in the source SVG, not in editable series.
    # Match the old source exactly before offering to refresh those drawings.
    old_palette = baseline[0] != hot.source_svg and drawing_present("page_palette")
    if old_palette:
        replay_options["native_palette"] = False
        baseline = read_base()
    source, base, defaults, source_omissions, _, scaffold = baseline
    # Older panels have no semantic object for a dormant native title.
    # Keep its complete header and linked payload intact when saving their other edits.
    omitted = {
        e["gid"]
        for e in defaults
        if e["prop"] == "visible"
        and e["value"] is False
        and e["gid"] in ("axes_0.xlabel", "axes_0.ylabel")
        and e["gid"].split(".")[1] not in hot.chart["model"]["axes"][0]
    }

    def dormant_records(data, bindings):
        records = []
        for gid in sorted(omitted):
            for prop in ("visible", "text"):
                field = bindings.get((gid, prop))
                if field is None:
                    raise ValueError("Missing dormant native title after replay")
                (a, z), _, _ = field
                records.append(data[a:z])
        return records

    kept = dormant_records(layout.get("record_source", original), fields)
    if omitted:
        source, base, defaults, _, _, scaffold = read_base(omit_hidden_titles=omitted)
    original_manifest = scaffold["manifest"]
    legacy_text = source != hot.source_svg and bool(base["model"].get("texts"))
    if legacy_text:
        # Match old annotation nodes, including their palette and literal font escapes.
        source, base, defaults, _, _, scaffold = read_base(
            legacy_text=True, omit_hidden_titles=omitted
        )
    # Data edits must originate from the chart embedded on import. The
    # editable panel can change its table; the archived page must still
    # reproduce that original table and all of its bindings.
    # An older panel shows a newly typed page-text formula as characters; write it so.
    # (``OriginWriter.plan`` restores the variable.)
    origintext.LITERAL_FORMULAS.set(
        _literal_objects(original_manifest, hot.overrides, "page_formulas" in embedded.model)
    )
    new_dataset = originworksheet.native_dataset(
        base["model"]["dataset"], hot.chart["model"]["dataset"]
    )
    expected = {
        **hot.chart,
        "model": {
            **hot.chart["model"],
            "dataset": embedded.model["dataset"],
            "data_digest": embedded.model["data_digest"],
        },
    }

    expected["model"]["series"], plot_header_changes, root_inks, ring_edits = (
        originpie.layout_changes(
            base["model"]["series"],
            embedded.model["series"],
            expected["model"]["series"],
            layout,
        )
    )
    expected["model"]["series"], head_changes = originpolar.head_changes(
        expected["model"]["series"], embedded.model["series"], layout.get("vector_heads")
    )
    plot_header_changes.update(head_changes)
    new_metadata, header_edits = chartmodel.resolve_tick_captions(hot.chart["model"], hot.overrides)
    # On a restored layout the source reader also knows the formerly unbound
    # long-name cells. These are the original file's verified header records.
    header_model = (
        base["model"]
        if any(
            "floor_axes" in ax.get("depth_projection", {}).get("camera", {})
            for ax in base["model"]["axes"]
        )
        else embedded.model
    )
    depth_cells = originworksheet.depth_header_cells(
        header_model, new_metadata, layout, embedded.binding
    )
    if depth_cells:
        if "column_metadata" in header_model:
            expected["model"]["column_metadata"] = header_model["column_metadata"]
        else:
            expected["model"].pop("column_metadata", None)

    legends = base["binding"].get("legend", ())
    boxes = originchart.legend_boxes(layout) if legends else {}

    def archived_page(legends, boxes):
        return originreplay.ArchivedPage(
            embedded.chart,
            expected,
            axes=baseline[1]["model"]["axes"],
            edits=hot.overrides,
            legends=legends,
            boxes=boxes,
        )

    archive = archived_page(legends, boxes)
    metric_ids, sample_layouts = archive.metric_ids, archive.sample_layouts
    matched = archive.matches(base, layout)
    # Authenticate the former scatter reader before trying literal captions.
    # A literal %(1) may have been a failed worksheet link, not user text.
    archived_scatter = False
    legend_context = originwrite.legend_size_context(fields) if boxes else {}
    scaled_keys = legend_context.get("legend_scales", {})
    if (
        source == hot.source_svg
        and expected == embedded.chart
        and any(
            s["kind"] in ("scatter", "line") or "error_anchor" in s
            for s in embedded.model["series"]
        )
        and (
            not matched
            or scaled_keys
            and (
                sample_layouts
                or originchart.legend_layout_upgrade(
                    embedded.overrides, hot.overrides, defaults, sample_owners=scaled_keys
                )
            )
        )
    ):
        prior_fields, prior_layout = {}, {}
        prior_svg, prior, *_ = render_original(
            fields=prior_fields, layout=prior_layout, archived_scatter_defaults=True
        )
        # That reader may also have named a group's shapes differently.
        model = originreplay.archived_curve_styles(
            prior_fields, prior_layout, prior["model"], embedded.model["series"]
        )
        if prior_svg == source and {**prior, "model": model} == embedded.chart:
            archived_scatter = matched = True

    def retry(**options):
        nonlocal source, base, defaults, scaffold, original_manifest, matched
        source, base, defaults, _, _, scaffold = read_base(omit_hidden_titles=omitted, **options)
        original_manifest = scaffold["manifest"]
        matched = source == hot.source_svg and archive.matches(base, layout)

    cartesian_scales = originaxisstyle.cartesian_scales(base["model"]["axes"], layout)
    if cartesian_scales and not matched:
        # Reproduce the complete former import, including nominal grid and
        # tick defaults. The same binding and source checks still apply.
        replay_options["native_cartesian_scale"] = False
        retry(legacy_text=legacy_text)
    # Which rounding placed a square's labels is not recorded: try the former one.
    if not matched and any("square_cells" in s for s in base["model"]["series"]):
        replay_options["native_device_faces"] = False
        retry(legacy_text=legacy_text)
        if not matched:
            replay_options["native_device_faces"] = True
            retry(legacy_text=legacy_text)

    def linked_legends(binding):
        return {
            (legend["id"], entry["index"]): entry["worksheet_label"]
            for legend in binding.get("legend", ())
            for entry in legend["entries"]
            if "worksheet_label" in entry
        }

    # Archived pages can already have XY links in another layer. Recreate
    # their original group tick overrides and projected title bindings together.
    # The full archived chart must match and the saved copy still reopens with
    # the current reader, including the live worksheet references.
    def caption_sources(chart):
        return (
            list(chartmodel.worksheet_caption_parts(chart["model"])),
            linked_legends(chart["binding"]),
        )

    previous_sources = caption_sources(embedded.chart)
    archived_titles = (
        caption_sources(base) != previous_sources and caption_sources(expected) == previous_sources
    )
    if archived_titles and source == hot.source_svg and not matched:
        retry(native_worksheet_titles=False)

    # Old panels can present precisely the same text as a frozen caption.
    # A current panel must retain the worksheet links in its archived INPUT.
    if (
        source == hot.source_svg
        and not matched
        and not any("axis_label_links" in ax for ax in embedded.model["axes"])
        and linked_legends(embedded.binding) == linked_legends(expected["binding"])
        and (
            layout.get("cartesian_captions")
            or any(child["layout"].get("cartesian_captions") for child in layout.get("layers", ()))
        )
    ):
        retry(native_cartesian_captions=False)

    older_captions = {}
    for mode in ("flat_templates", "numbered_columns", "local_layers"):
        if source == hot.source_svg and matched:
            break
        choices = originlayers.previous_captions(layout, scaffold, mode)
        if choices and choices != older_captions:
            older_captions = choices
            # A layer title also owns a text node in the immutable SVG. Recover
            # both the old source and its caption binding before comparing them.
            retry(legacy_caption_mode=mode)
            if legacy_text and source != hot.source_svg:
                retry(legacy_caption_mode=mode, legacy_text=True)

    # Old layouts kept native formulas as their base labels. Match that entire
    # original model before applying their edits. Verify the copy with a fresh import.
    if (
        source == hot.source_svg
        and not matched
        and (
            any(encoding == "linked_text" for _, _, encoding in fields.values())
            or any("anchor" in leg for leg in base["binding"].get("legend", []))
        )
    ):
        retry(
            legacy_captions=True,
            legacy_text=legacy_text,
        )

    if source != hot.source_svg or not matched:
        raise ValueError(
            "The current chart binding or dataset differs from the imported Origin page"
        )

    def preview_source(
        code, native_page, model, extra, *, sample_owners=(), metric_owners=(), **context
    ):
        from . import documentassets

        source, modern, new_defaults, _, svg, _ = native_page
        native = chartbundle.embed_chart(
            svg,
            source,
            modern,
            render_profile=chartprofile.NATIVE_PROFILE,
            overrides=new_defaults,
        )
        chart_source = documentassets.freeze_source(
            host.layout_dir(), file_id, native, scene_digest=modern["model"]["scene_digest"]
        )
        if code == "origin_copy_axis_layout" and drawing_present("archived_scale_layout"):
            # Apply both changes in one preview when the same page also needs
            # new page units. The live dataset and explicit overrides stay put.
            model = {**model, "axes": copy.deepcopy(model["axes"])}
            for axis, fresh in zip(model["axes"], modern["model"]["axes"], strict=True):
                for dim, policy in fresh.get("log_ticks", {}).items():
                    for key in ("linear_region", "linear_break"):
                        if key in policy:
                            axis.setdefault("log_ticks", {}).setdefault(dim, policy)[key] = policy[
                                key
                            ]
        chart = {
            "model": {**model, "scene_digest": modern["model"]["scene_digest"]},
            "binding": modern["binding"],
        }
        retained = hot.overrides
        if reset := context.get("reset_annotations"):
            retained = [p for p in retained if p["gid"] not in reset]
        if sample_owners:
            # Adopting a native corner drops the old computed position, never a drag.
            old, live, native_positions = (
                {p["gid"]: p["value"] for p in patches if p["prop"] == "loc_frac"}
                for patches in (embedded.overrides, retained, new_defaults)
            )
            reset = {
                gid
                for gid in (sample_owners & old.keys()) - native_positions.keys()
                if live.get(gid) == old[gid]
            }
            if reset:
                context["reset_legend_anchors"] = sorted(reset)
                retained = [p for p in retained if p["prop"] != "loc_frac" or p["gid"] not in reset]
        # Replacing the embedded source also replaces its inherited legend
        # metrics. Preview their changes now, while the old defaults can still
        # be distinguished from an explicit gap or a dragged position.
        extra = [
            *extra,
            *from_source(
                originchart.legend_layout_upgrade(
                    embedded.overrides,
                    [*retained, *extra],
                    new_defaults,
                    metric_owners=metric_owners,
                    sample_owners=sample_owners,
                )
            ),
        ]
        host.render_snapshot(
            file_id,
            chart,
            chart_source=chart_source,
            render_profile=hot.render_profile,
            overrides=[*retained, *extra],
        )
        return preview_required(
            code,
            {"chart": chart, "source": chart_source, "patches": extra, **context},
            # Both resets above only drop values the user never changed.
            released=from_source(p for p in hot.overrides if p not in retained),
        )

    if archived_scatter:
        native_page = render_original()
        model = native_page[1]["model"]

        def plots(state):
            return [
                (s["id"], s["axes"], s["kind"], s.get("x"), s.get("y")) for s in state["series"]
            ]

        if model["dataset"] != embedded.model["dataset"] or plots(model) != plots(embedded.model):
            raise ValueError("The scatter worksheet or plot order differs from the archived chart")
        symbols = model["series"] != embedded.model["series"]
        # Caption length can change the measured symbol gap. Only
        # replace inherited spacing, never a drag or an explicit edit.
        captions = linked_legends(native_page[1]["binding"]) != previous_sources[1]
        return preview_source(
            "origin_copy_symbol_layout" if symbols else "origin_copy_annotation_layout",
            native_page,
            {
                **model,
                "dataset": new_dataset,
                "data_digest": hot.chart["model"]["data_digest"],
            },
            [],
            sample_owners={gid for gid, _ in boxes.values()} if captions else set(scaled_keys),
            **legend_context,
            **({} if symbols else {"reset_annotations": []}),
        )

    if (labels := layout.get("axis_label_updates")) and not drawing_present(
        "archived_scatter_groups"
    ):
        updated = layout_model()
        for axis in updated["axes"]:
            axis.update(labels.get(axis["id"], {}))
        render_preview({**hot.chart, "model": updated}, overrides=hot.overrides)
        return preview_required("origin_copy_axis_layout", {"axes": labels})

    if drawing_present("archived_annotations"):
        new_fields = {}
        native_page = render_original(fields=new_fields)
        model, patches, reset = originreplay.annotation_preview(
            embedded,
            hot,
            native_page[1],
            native_page[2],
            originreplay.annotation_records(scaffold, fields),
            originreplay.annotation_records(native_page[5], new_fields),
        )
        return preview_source(
            "origin_copy_annotation_layout",
            native_page,
            model,
            from_source(patches),
            reset_annotations=reset,
        )

    def restored_ticks(native_page):
        axes, extra = originaxisstyle.restore_page_points(
            hot.chart["model"]["axes"],
            native_page[1]["model"]["axes"],
            cartesian_scales,
            embedded.overrides,
            hot.overrides,
            native_page[2],
        )
        return axes, from_source(extra)

    if drawing_present("archived_scatter_groups"):
        # A previously independent symbol or nominal size can affect an
        # entire pen group. Refresh its source without replacing edited cells.
        native_layout, new_fields = {}, {}
        native_page = render_original(
            fields=new_fields,
            layout=native_layout,
            **(
                replay_options
                | {
                    "native_group_pens": True,
                    "native_cartesian_scale": True,
                    "native_axis_breaks": True,
                }
            ),
        )
        modern = native_page[1]
        model = modern["model"]
        # A group can also own the legend sample. Only its inherited
        # spacing and positioning can change when the pen is restored.
        keys = modern["binding"].get("legend", ())
        owners = originchart.legend_boxes(native_layout) if keys else {}
        previous = archived_page(keys, owners)
        if (
            expected != embedded.chart
            or not previous.matches({**base, "binding": modern["binding"]}, native_layout)
            or model["dataset"] != embedded.model["dataset"]
            or [s["id"] for s in model["series"]] != [s["id"] for s in embedded.model["series"]]
        ):
            raise ValueError("The scatter group does not match the archived chart")
        updated = {
            **model,
            "dataset": new_dataset,
            "data_digest": hot.chart["model"]["data_digest"],
        }
        _, extra = restored_ticks(native_page)
        return preview_source(
            "origin_copy_axis_layout" if cartesian_scales else "origin_copy_symbol_layout",
            native_page,
            updated,
            extra,
            sample_owners={owners[key][0] for key in previous.sample_layouts},
            **originwrite.legend_size_context(new_fields),
        )

    if cartesian_scales:
        # Secondary tick defaults live in the patches. Their old nominal
        # sizes can coexist with an already scaled primary axis and model.
        scaled = replay_options["native_cartesian_scale"]
        new_fields = fields if scaled else {}
        native_page = baseline if scaled else render_original(fields=new_fields)
        updated, extra = restored_ticks(native_page)
        # Font-only previews belong to scaled_font_preview, which also
        # restores the inherited face and preserves explicit font edits.
        if not scaled or any(p["prop"] != "fontsize" for p in extra):
            return preview_source(
                "origin_copy_axis_layout",
                native_page,
                {**hot.chart["model"], "axes": updated},
                extra,
                sample_owners={boxes[key][0] for key in sample_layouts},
                metric_owners={boxes[key][0] for key in metric_ids},
                **originwrite.legend_size_context(new_fields),
            )

    if layout.get("legacy_matrix_guide") or layout.get("legacy_matrix_frame"):
        # Older matrix pages estimated the scale from the bin count and
        # ignored linked strokes. Keep edited cells, captions and axis bounds.
        new_fields = {}
        native_page = render_original(fields=new_fields)
        updated = layout_model()
        extra = []
        if layout.get("legacy_matrix_guide"):
            [modern] = native_page[1]["model"]["series"]
            [current] = updated["series"]
            current["image_spec"].update(
                (k, v) for k, v in modern["image_spec"].items() if k.startswith("colorbar_")
            )
            extra = from_source(
                originscaleaxis.missing_label_edits(
                    new_fields, native_page[2], embedded.overrides, hot.overrides, include_size=True
                )
            )
        if layout.get("legacy_matrix_frame"):
            extra.extend(
                originmatrix.restore_matrix_frame(
                    updated["axes"][0],
                    native_page[1]["model"]["axes"][0],
                    embedded.overrides,
                    hot.overrides,
                    native_page[2],
                )
            )
        return preview_source("origin_copy_axis_layout", native_page, updated, extra)

    missing_tick_styles = any(
        originaxisstyle.needs_tick_preview(native, live, layout)
        for live, native in zip(hot.chart["model"]["axes"], base["model"]["axes"], strict=True)
    )
    bottom_text = {
        f"axes_{i}.{role}"
        for i, ax in enumerate(base["model"]["axes"])
        if "offset_pt" in (clearance := ax.get("xlabel_tick_clearance", {}))
        and "alignment" not in clearance
        for role in ("xticks", "xlabel")
    }
    selected_fonts = {
        p["gid"] for p in (*embedded.overrides, *hot.overrides) if p["prop"] == "fontfamily"
    }
    missing_fonts = bottom_text - selected_fonts
    inherited_fonts = from_source(
        p for p in defaults if p["prop"] == "fontfamily" and p["gid"] in missing_fonts
    )
    # Panels predating tick groups drew matplotlib's fixed minor arms in
    # page points. Recreate the native unit conversion in a reversible
    # preview. Preserve the displayed length, including an explicit zero.
    missing_groups = originaxisstyle.missing_tick_groups(hot.chart["model"]["axes"], layout)
    if missing_tick_styles or inherited_fonts or missing_groups:
        # The compatibility reader may have suppressed widths throughout
        # an older panel. Restore from the current import, retaining edits.
        native_page = render_original()
        restored_styles = [
            originaxisstyle.restore_tick_styles(live, native)
            for live, native in zip(
                hot.chart["model"]["axes"], native_page[1]["model"]["axes"], strict=True
            )
        ]
        extra = inherited_fonts + originaxisstyle.restore_tick_groups(
            restored_styles, native_page[1]["model"]["axes"], missing_groups, hot.manifest
        )
        if extra or restored_styles != hot.chart["model"]["axes"]:
            return preview_source(
                "origin_copy_axis_layout",
                native_page,
                {**hot.chart["model"], "axes": restored_styles},
                extra,
            )

    vertex_cells = replay_options["native_vertex_titles"]
    vertex_anchors = replay_options["native_vertex_anchors"]
    base_ticks = replay_options["native_base_ticks"]
    if any("ternary" in s for s in embedded.model["series"]) and not (
        vertex_cells and base_ticks and vertex_anchors
    ):
        modern_page = render_original(
            native_header_captions=replay_options["native_header_captions"]
        )
        modern_model = modern_page[1]["model"]
        model = dict(hot.chart["model"])
        cells = {
            t["id"]: t
            for t in modern_model.get("texts", ())
            if ("font_cell_edge" in t and not vertex_cells)
            or ("base_tick_clearance" in t and not base_ticks)
            or ("font_cell_anchor" in t and not vertex_anchors)
        }
        if cells:
            model["texts"] = [
                {
                    **t,
                    **{
                        k: v
                        for k, v in cells[t["id"]].items()
                        if k
                        in ("x", "y", "font_cell_edge", "base_tick_clearance", "font_cell_anchor")
                    },
                }
                if t["id"] in cells
                else t
                for t in model["texts"]
            ]
        extra = []
        if not base_ticks:
            native = {
                a["id"]: a
                for a in modern_model["axes"]
                if a.get("kind") == "ternary" and "linear_ticks" in a
            }
            owners = {
                f"axes_{i}.{dim}ticks"
                for i, a in enumerate(model["axes"])
                if a["id"] in native
                for dim in native[a["id"]]["linear_ticks"]
            }
            if native:
                upgraded = []
                for axis in model["axes"]:
                    if axis["id"] in native:
                        original_axis = native[axis["id"]]
                        added = {
                            k: {**original_axis[k], **axis.get(k, {})}
                            for k in ("linear_ticks", "gridlines", "grid_dash_stroke", "tick_marks")
                            if k in original_axis
                        }
                        if "y_axis_side" in original_axis and "y_axis_side" not in axis:
                            added["y_axis_side"] = original_axis["y_axis_side"]
                        axis = {**axis, **added}
                    upgraded.append(axis)
                model["axes"] = upgraded
                existing = {(p["gid"], p["prop"]) for p in hot.overrides}
                extra = from_source(
                    p
                    for p in modern_page[2]
                    if p["gid"] in owners and (p["gid"], p["prop"]) not in existing
                )
        if model != hot.chart["model"]:
            return preview_source("origin_copy_axis_layout", modern_page, model, extra)
    if any(
        ("angle_scale" in policy and not replay_options["native_radial_grid"])
        or ("spoke_column" in policy and not replay_options["native_angular_rim"])
        for ax in embedded.model["axes"]
        if (policy := ax.get("polar"))
    ):
        # Archived panels may lack the dial grid or the two worksheet rulers.
        # Adopt the source paint order and newly bound pens together, preserving edits.
        modern_page = render_original()
        native_axes = {
            ax["id"]: ax
            for ax in modern_page[1]["model"]["axes"]
            if {"radial_grid", "rulers"}.intersection(ax.get("polar", {}))
        }
        if native_axes:
            axes = [
                {
                    **ax,
                    **{
                        key: native_axes[ax["id"]][key]
                        for key in (
                            "polar",
                            "gridlines",
                            "grid_dash_stroke",
                            "tick_marks",
                            "tick_label_spines",
                        )
                        if key in native_axes[ax["id"]]
                    },
                }
                if ax["id"] in native_axes
                else ax
                for ax in hot.chart["model"]["axes"]
            ]
            existing = {(p["gid"], p["prop"]) for p in (*defaults, *hot.overrides)}
            owners = {
                f"axes_{i}.{dim}ticks"
                for i, ax in enumerate(axes)
                if ax["id"] in native_axes
                for dim in ("x", "y")
            }
            samples = set()
            for i, ax in enumerate(axes):
                if ax["id"] in native_axes and "rulers" in ax.get("polar", {}):
                    owners.add(f"axes_{i}")
                    samples.add(f"axes_{i}.legend")
            extra = from_source(
                p
                for p in modern_page[2]
                if p["gid"] in owners and (p["gid"], p["prop"]) not in existing
            )
            return preview_source(
                "origin_copy_axis_layout",
                modern_page,
                {**hot.chart["model"], "axes": axes},
                extra,
                sample_owners=samples,
            )
    captions = from_source(
        originreplay.caption_preview(defaults, embedded.overrides, hot.overrides)
    )
    if drawing_present("archived_row_positions") or drawing_present("archived_scale_layout"):
        # Re-project the same live worksheet. Only the row positions and scale
        # change, so data edits, manual pens and unrelated layer layouts survive.
        modern_page = render_original()
        native = modern_page[1]["model"]
        live = hot.chart["model"]
        model = {
            **live,
            "axes": copy.deepcopy(live["axes"]),
            "series": copy.deepcopy(live["series"]),
        }
        for axis, fresh in zip(model["axes"], native["axes"], strict=True):
            if "row_tick_labels" in fresh:
                axis.setdefault("row_tick_labels", fresh["row_tick_labels"])
        for series, fresh in zip(model["series"], native["series"], strict=True):
            if "row_x_start" in fresh and "row_x_start" not in series:
                series["row_x_start"] = fresh["row_x_start"]
                if fresh["kind"] == "bar":
                    series["style"].pop("bar_width_fraction", None)
                    series["style"]["bar_width"] = fresh["style"]["bar_width"]
        return preview_source("origin_copy_axis_layout", modern_page, model, captions)

    if old_palette or drawing_present("archived_segments"):
        modern_page = render_original()
        axes = [
            {**old, "direction_arrows": fresh["direction_arrows"]}
            if any("space" in a for a in fresh.get("direction_arrows", ()))
            else old
            for old, fresh in zip(
                hot.chart["model"]["axes"], modern_page[1]["model"]["axes"], strict=True
            )
        ]
        return preview_source(
            "origin_copy_drawing_layout",
            modern_page,
            {**hot.chart["model"], "axes": axes},
            captions,
        )
    if captions:
        return preview_required("origin_copy_layer_captions", {"patches": captions})
    if layout.get("archived_drawing_polygons"):
        # The old SVG has no node to bind these drawings to.
        modern_page = render_original()
        _, modern, new_defaults, _, _, _ = modern_page
        previous_series = {sr["id"] for sr in base["model"]["series"]}
        polygons = [
            sr
            for sr in modern["model"]["series"]
            if sr["id"] not in previous_series
            and (
                sr.get("region", {}).get("shape") == "polygon" or sr.get("missing_rows") == "close"
            )
        ]
        columns = modern["model"]["dataset"]["columns"]
        vertices = {s[dim]: columns[s[dim]] for s in polygons for dim in ("x", "y")}
        if not polygons or vertices.keys() & new_dataset["columns"].keys():
            raise ValueError("Unresolved archived drawing data")
        dataset = {**new_dataset, "columns": {**new_dataset["columns"], **vertices}}
        model = {
            **hot.chart["model"],
            "series": [*hot.chart["model"]["series"], *polygons],
            "dataset": dataset,
            "data_digest": chartmodel.digest_of(dataset),
        }
        extra = from_source(
            p
            for p in new_defaults
            if p["gid"].startswith(("axes_0.fill_", "axes_0.lines_"))
            and p["prop"] == "visible"
            and p not in defaults
        )
        return preview_source("origin_copy_drawing_layout", modern_page, model, extra)
    source_axes = base["model"]["axes"]
    original_axes = []
    for axis, old, live in zip(
        source_axes, embedded.model["axes"], expected["model"]["axes"], strict=True
    ):
        blank = {
            title: ""
            for title, (previous, _) in originreplay.unbound_titles(layout, old["id"]).items()
            if old.get(title) == live.get(title) == "" and "" in previous
        }
        original_axes.append({**axis, **blank} if blank else axis)
    if original_axes != source_axes:
        # An empty archived label has no typography in the inspector. Take
        # its original pens from that layout, retaining all other native defaults.
        archived_snapshot = render_preview(
            {**base, "model": {**base["model"], "axes": original_axes}}, overrides=defaults
        )
        original_manifest = archived_snapshot.manifest
    native_edits = originscaleaxis.resolved_font_edits(
        fields, defaults, header_edits, hot.facts.get("scale_font_sizes")
    )
    axis_fonts = originaxisstyle.scaled_font_preview(
        fields, defaults, embedded.overrides, native_edits
    )
    axis_fonts.extend(originwrite.panel_font_preview(hot.facts, native_edits))
    axis_fonts.extend(
        from_source(
            originscaleaxis.missing_label_edits(fields, defaults, embedded.overrides, native_edits)
        )
    )
    sizes, positions, tick_lengths, tick_widths, sector_sizes = [], [], [], [], []
    fixed_heights = []
    size_context = originwrite.legend_size_context(fields)
    viewports = {}
    title_offsets = {}
    requested = {(e["gid"], e["prop"]): e["value"] for e in native_edits}
    # Older panels had only the series brush. Preview missing point colours
    # and hidden bars together, preserving manual edits and deliberate resets.
    archived = {(p["gid"], p["prop"]) for p in embedded.overrides}
    missing = [
        p
        for p in defaults
        if (key := (p["gid"], p["prop"])) not in requested
        and key not in archived
        and (field := fields.get(key))
        and field[2] == "bar_point"
    ]
    if missing:
        return preview_required("origin_copy_column_styles", {"patches": from_source(missing)})
    major_intervals = hot.facts.get("major_intervals")
    if intervals := originwrite.subdivision_preview(fields, defaults, requested, major_intervals):
        return preview_required("origin_copy_minor_step", {"patches": intervals})
    tick_selection = originscaleaxis.tick_selection_preview(
        fields, requested, hot.facts.get("image_palettes", {})
    )
    if tick_selection:
        return preview_required("origin_copy_scale_ticks", {"patches": tick_selection})
    for (gid, prop), value in requested.items():
        field = fields.get((gid, prop))
        if prop == "fontsize":
            nearest = originwrite.sector_size_preview(fields, gid, value)
            if nearest is not None:
                sector_sizes.append(make_patch(gid, prop, nearest))
        if field and field[2] in ("viewport", "scale_position"):
            viewports[gid] = value
        if field and field[2] == "spatial_title" and prop == "pos_frac":
            title_offsets[field[:2]] = hot.facts.get("spatial_title_offsets", {}).get(gid)
        if field and field[2] in ("axis_title_offset", "scale_title_position"):
            counts, point = originwrite.axis_title_placement(
                original,
                field,
                hot.facts.get("title_anchors", {}).get(gid),
                value,
                fixed_y=gid in hot.facts.get("fixed_title_y", ())
                or (gid, "title_fraction") in fields,
            )
            if field[2] == "scale_title_position":
                # Do not offer a rounded preview outside the native title's range.
                size = requested.get((gid, "fontsize"), field[1].style["fontsize"])
                counts = field[1].counts(counts, size)
            title_offsets[field[0]] = counts
            # 这类标题纵向存不进：不让用户确认，只写横向、纵向列为未写入
            if (gid, "title_fraction") in fields and not math.isclose(
                point[1], value[1], abs_tol=1e-12, rel_tol=0
            ):
                fixed_heights.append(make_patch(gid, prop, point))
            elif any(
                not math.isclose(a, b, abs_tol=1e-12, rel_tol=0)
                for a, b in zip(point, value, strict=True)
            ):
                positions.append(make_patch(gid, prop, point))
        if field and field[2] == "scale_fontsize":
            nearest, _ = originscaleaxis.font_sizes(value, field[1])
            if not math.isclose(value, nearest, rel_tol=1e-12):
                axis_fonts.append(make_patch(gid, prop, nearest))
        if field and field[2] == "spatial_tick" and prop in ("direction", "length", "minor_length"):
            slot = field[1]
            direction = requested.get((gid, "direction"))
            lengths = slot.implicit_lengths(direction) if prop == "direction" else {prop: value}
            for level, length in lengths.items():
                if prop == "direction" and (gid, level) in requested:
                    continue
                nearest = slot.nearest_length(level, length, direction)
                if length != nearest:
                    tick_lengths.append(make_patch(gid, level, nearest))
        if field and field[2] == "spatial_tick" and prop in originspatialtitles.PEN_WIDTHS:
            nearest = field[1].nearest_width(value)
            if value != nearest:
                tick_widths.append(make_patch(gid, prop, nearest))
        if field and field[2] == "scale_tick_pen" and prop == "width":
            nearest, _ = originscaleaxis.tick_widths(value, field[1]["right"].scale)
            if not math.isclose(value, nearest, rel_tol=1e-12):
                tick_widths.append(make_patch(gid, prop, nearest))
        if (
            field
            and field[2] == "scale_tick_pen"
            and (prop == "length" or (prop == "direction" and (gid, "length") not in requested))
        ):
            nearest = originscaleaxis.tick_length_preview(
                field[1].values(), requested.get((gid, "direction")), requested.get((gid, "length"))
            )
            if nearest is not None:
                tick_lengths.append(make_patch(gid, "length", nearest))
        if field and field[2] in originwrite.LEGEND_SIZE_STEPS:
            native_size, _ = originwrite.legend_sizes(value, field[2], field[1])
            if value != native_size:
                sizes.append(make_patch(gid, prop, native_size))
        if field and field[2] == "scaled_text_size":
            nearest = originwrite.scaled_text_size_preview(value, field[1])
            if nearest is not None:
                sizes.append(make_patch(gid, prop, nearest))
    sizes.extend(originwrite.legend_pen_preview(fields, defaults, requested))
    if axis_fonts:
        return preview_required("origin_copy_axis_font", {"patches": axis_fonts})
    if sector_sizes:
        return preview_required("origin_copy_sector_size", {"patches": sector_sizes})
    if cartesian_scales and (
        points := originwrite.cartesian_pen_preview(
            cartesian_scales, hot.chart["model"]["axes"], hot.facts, requested, fields, scaffold
        )
    ):
        return preview_required("origin_copy_axis_points", {"patches": points})
    if tick_widths:
        return preview_required("origin_copy_scale_tick_width", {"patches": tick_widths})
    if shared := originaxisstyle.shared_pen_preview(
        base["model"]["axes"],
        layout,
        hot.facts,
        original_manifest,
        hot.manifest,
        {(p["gid"], p["prop"]) for p in (*embedded.overrides, *native_edits)},
    ):
        return preview_required(
            "origin_copy_scale_tick_width",
            {"patches": [make_patch(p["gid"], p["prop"], p["value"]) for p in shared]},
        )
    if tick_lengths:
        return preview_required("origin_copy_scale_tick_length", {"patches": tick_lengths})
    if positions:
        return preview_required("origin_copy_title_position", {"patches": positions})
    if fixed_heights:
        raise originsoftsave.FixedHeight(fixed_heights)
    legend_updates = from_source(
        originchart.legend_layout_upgrade(
            embedded.overrides,
            hot.overrides,
            defaults,
            metric_owners={boxes[key][0] for key in metric_ids},
            sample_owners={boxes[key][0] for key in sample_layouts},
        )
    )
    if not legend_updates and not sizes:
        legend_updates = originchart.radial_legend_preview(
            boxes, fields, hot.manifest, defaults, hot.overrides
        )
    if not legend_updates and not sizes:
        legend_updates = originwrite.legend_column_preview(fields, requested)
    metrics_changed = False
    if metric_ids:
        upgraded = {**hot.chart, "binding": copy.deepcopy(hot.chart["binding"])}
        for leg in upgraded["binding"]["legend"]:
            if leg["id"] in metric_ids:
                leg["label_metrics"] = "typographic"
        preview = render_preview(upgraded, overrides=[*hot.overrides, *legend_updates])
        metrics_changed = preview.svg != hot.svg
    if legend_updates or metrics_changed or sample_layouts:
        return preview_required(
            "origin_copy_legend_layout",
            {
                "patches": legend_updates,
                **size_context,
                **({"typographic_legends": metric_ids} if metric_ids else {}),
                **({"sample_layouts": sample_layouts} if sample_layouts else {}),
            },
        )
    solid = originwrite.opaque_text_preview(fields, scaffold, requested, hot.manifest)
    imported = {(p["gid"], p["prop"]): p["value"] for p in defaults}
    if solid := solid + origintextbox.faded_border_preview(requested, imported):
        return preview_required("origin_copy_text_opacity", {"patches": solid})
    if resets := originwrite.removed_heading_sizes(fields, defaults, requested):
        return preview_required("origin_copy_legend_title", {"patches": resets})
    if resets := originwrite.hidden_legend_paints(fields, defaults, requested):
        return preview_required("origin_copy_legend_frame", {"patches": resets})
    # Old panels can still be displaying the unscaled nominal default.
    # Restore its effective size before snapping any explicit page-size edit.
    if sizes:
        return preview_required("origin_copy_legend_size", {"patches": sizes, **size_context})
    patches = [
        {"gid": gid, "prop": "pos_frac", "value": point}
        for gid, point in layout.get("cached_note_positions", {}).items()
    ] + native_edits
    # Earlier panels used fixed widths estimated from all the columns on the axis.
    # Carry their displayed width into each newly understood native spacing field.
    legacy_widths = []
    for series in base["model"]["series"]:
        owner = "series:" + series["id"]
        field = fields.get((owner, "bar_width"))
        style = series.get("style", {})
        if field and field[2] == "relative_column_width" and "bar_width_fraction" not in style:
            legacy_widths.append(
                make_patch(
                    scaffold["roles"][owner]["primary_gid"],
                    "bar_width",
                    style.get("bar_width", 0.8),
                )
            )
    patches = legacy_widths + patches
    data_positions = hot.facts.get("text_data_positions")
    if legacy_notes := layout.get("cached_data_notes"):
        # Measure the old canvas's visible positions through the native data
        # transform, including any range, scale and direction edits in this panel.
        from .. import svgscene

        projected_model = {
            **base["model"],
            "texts": [
                {**note, **legacy_notes[note["id"]][1]} if note["id"] in legacy_notes else note
                for note in base["model"]["texts"]
            ],
        }
        # Apply axis edits before converting old page coordinates to data
        # values. In the old panel these figure texts did not move with axes.
        legacy_gids = {gid for gid, _ in legacy_notes.values()}
        projection_edits = sorted(
            patches, key=lambda edit: edit["gid"] in legacy_gids and edit["prop"] == "pos_frac"
        )
        frame = host.source_frame(source, svgscene.scene_inventory(source))
        _, projected = host.compose_chart(
            source,
            projected_model,
            base["binding"],
            frame,
            chartprofile.NATIVE_PROFILE,
            projection_edits,
        )
        data_positions = projected["facts"]["text_data_positions"]
    if not replay_options["hidden_grids"] and len(layout.get("grid_frames", {})) == 4:
        # Older layouts displayed matplotlib's grid styles. Carry those
        # actual inspector values into the copy so an ordinary new import
        # reproduces the legacy canvas, including after enabling a grid.
        axes = next(e for e in scaffold["manifest"]["elements"] if e["gid"] == "axes_0")
        legacy_styles = [
            {"gid": "axes_0", "prop": f["prop"], "value": f["value"]}
            for f in axes["editable"]
            if f["prop"] in ("grid_color", "grid_linewidth", "grid_linestyle")
        ]
        patches = legacy_styles + patches
    patches = [
        *patches,
        *hot.facts.get("range_view_edits", ()),
        *hot.facts.get("cluster_width_edits", ()),
    ]
    record_source = layout.get("record_source", original)
    if depth_cells:
        originworksheet.refresh_caption_fields(fields, layout, new_metadata)
    new_ring_labels = {}
    if "radial_anchors" in layout:
        viewport = viewports.get("axes_0")
        anchors, new_ring_labels = originpie.anchor_changes(
            base["model"]["series"][0],
            embedded.model["dataset"]["columns"],
            new_dataset["columns"],
            layout,
            viewport=originwrite.viewport_bounds(fields["axes_0", "position"][1], viewport)
            if viewport
            else None,
        )
        plot_header_changes.update(anchors)
    worksheet_plan = originworksheet.plan(
        record_source, base["model"]["dataset"], new_dataset, layout, depth_cells=depth_cells
    )
    # 用列名作刻度标签的改动在上面改成了工作表表头的写入，同样是裸字符
    bare_wordings = {p["gid"] for p in hot.overrides if p not in header_edits}
    edits = originwrite.plan_records(
        record_source,
        fields,
        scaffold,
        defaults,
        patches,
        columns=new_dataset["columns"],
        column_metadata=new_metadata,
        y_stack=layout.get("y_stack"),
        title_offsets=title_offsets,
        worksheet_plan=worksheet_plan,
        isolated_layer_span=layout.get("isolated_layer_span"),
        plot_order=layout.get("plot_order"),
        plot_header_changes=plot_header_changes,
        ring_setting_edits=ring_edits,
        new_ring_labels=new_ring_labels,
        root_inks=root_inks,
        legend_box=layout.get("legend"),
        masked_objects=layout.get("masked_objects"),
        grid_frames=layout.get("grid_frames"),
        grid_scale=layout.get("grid_scale", 1),
        axis_frames=layout.get("axis_frames", ()),
        divisor_records=layout.get("divisor_records"),
        layers=layout.get("layers"),
        hot_axes=hot.facts.get("axes"),
        panel_strip_gids=hot.facts.get("panel_strip_gids"),
        grouped_series_gids=hot.facts.get(
            "grouped_series_gids", hot.facts.get("grouped_line_gids")
        ),
        tick_mark_frames=layout.get("tick_mark_frames"),
        cartesian=layout.get("cartesian"),
        unshared_tick_styles=layout.get("unshared_tick_styles", ()),
        axis_line_edges=layout.get("axis_line_edges"),
        auto_minor_ticks=hot.chart["model"]["axes"][0].get("minor_tick_length_ratio", {}),
        hot_tick_marks=hot.facts.get("tick_marks"),
        major_intervals=major_intervals,
        x_at_y_min=base["model"]["axes"][0].get("x_axis_at_y_min", False),
        y_at_x_min=base["model"]["axes"][0].get("y_axis_at_x_min", False),
        legacy_frame=layout.get("legacy_frame"),
        source_spine_styles=layout.get("source_spine_styles"),
        hot_manifest=hot.manifest,
        original_manifest=original_manifest,
        image_palettes=hot.facts.get("image_palettes"),
        text_data_positions=data_positions,
        decimal_axes=hot.chart["model"]["axes"][0].get("decimal_exponents", {}),
        bare=bare_wordings,
    )
    if sheet_graph := layout.get("worksheet_graph"):
        edits = edits.from_sheet(original, record_source, sheet_graph)

    # 旧瀑布图面板保持原样、旧的分类极坐标页没有层缩放：像素比对、缩略图与复核都按当时的读法重读。
    archived_reading = {k: replay_options[k] for k in (*originreplay.VERIFIED_SWITCHES, *drawing)}

    def refresh_preview(candidate):
        # Showing a previously hidden object can expose an unsupported native
        # layout. Preserve its stored thumbnail when the edited scene is partial.
        current = candidate.select(name)
        _, _, _, edited_omissions = originchart.import_view(
            candidate.raw, current, engine, view=view, **archived_reading
        )
        if view:
            edited_omissions = [*edited_omissions, "other_layers"]
        return originwrite.refresh_page_preview(
            candidate,
            name,
            sorted(set(source_omissions).union(edited_omissions)),
            lambda width: host.thumbnail(hot.svg, host.frame_pt(hot), width),
            render_local=functools.partial(
                _origin_local_thumbnail,
                host,
                baseline,
                (hot.chart["model"], hot.overrides, hot.svg, hot.manifest),
            ),
        )

    def reread(candidate):
        candidate_fields = {} if omitted else None
        cold_layout = {}
        _, cold, replay_edits, _, svg, replay = origin_render(
            host,
            candidate,
            engine,
            page,
            fields=candidate_fields,
            layout=cold_layout,
            like=hot.chart["model"],
            stacking=hot.chart["binding"].get("stacking"),
            **(originreplay.annotation_options(embedded.model) | archived_reading),
        )
        dataset = originibox.archived_positions(cold["model"], hot.chart["model"])["dataset"]
        first = replay
        # A hidden axis title still has a measurable anchor in the inspector.
        # Compare it in the archived schema while checking pixels against the
        # current import above, including the native layer visibility switches.
        # Older charts expose floating artist zorders. The current reader
        # reports list positions for a discrete plot stack. Preserve the full
        # fresh-import pixel comparison and compare controls in the old schema.
        archived_plot_order = any("series_order" in ax for ax in cold["model"]["axes"]) and not any(
            "series_order" in ax for ax in hot.chart["model"]["axes"]
        )
        if (
            omitted
            or archived_plot_order
            or replay_options["legacy_group_rows"]
            or layout.get("legacy_frame")
            or not replay_options["native_spatial_view"]
            or archived_titles
        ):
            _, _, replay_edits, _, _, replay = origin_render(
                host,
                candidate,
                engine,
                page,
                like=hot.chart["model"],
                stacking=hot.chart["binding"].get("stacking"),
                omit_hidden_titles=omitted,
                legacy_group_rows=replay_options["legacy_group_rows"],
                native_frame="legacy_frame" not in layout,
                native_spatial_view=replay_options["native_spatial_view"],
                native_worksheet_titles=not archived_titles,
                native_plot_order=not archived_plot_order,
                **archived_reading,
            )

        return dataset, cold, cold_layout, candidate_fields, svg, (first, replay), replay_edits

    def reopen(candidate):
        dataset, cold, _, _, svg, (_, replay), _ = reread(candidate)
        captions = cold["model"].get("column_metadata", {})
        return dataset, replay["manifest"], svg, captions

    rounded_places = []

    def verify(candidate):
        rounded_places.clear()
        dataset, cold, cold_layout, candidate_fields, svg, both, replay_edits = reread(candidate)
        first, replay = both
        if dataset != new_dataset:
            raise ValueError("Source data differs after replay")
        if opens_today and (
            archived_reading["saved_split_ticks"] is not None or not all(drawing.values())
        ):
            # An older reading tolerates settings that today's refuses. A copy
            # must not be harder to open than the project it was made from.
            origin_render(
                host, candidate, engine, page, **originreplay.annotation_options(embedded.model)
            )
        # A shifted break or a recoloured bin need not affect a single pixel
        # until a later worksheet edit brings a sample into that interval.
        if any(
            p["prop"] in ("vmin", "vmax")
            or fields.get((p["gid"], p["prop"]), (None, None, None))[2] == "scale_ticks"
            for p in hot.overrides
        ) and hot.facts.get("image_palettes") != first["facts"].get("image_palettes"):
            from . import originsoftsave

            raise originsoftsave.UnseenMismatch("Colour intervals differ after replay")
        if depth_cells and cold["model"].get("column_metadata", {}) != new_metadata:
            raise ValueError("Worksheet depth headers differ after replay")
        if omitted:
            if kept != dormant_records(
                cold_layout.get("record_source", candidate), candidate_fields
            ):
                raise ValueError("Dormant native title changed after replay")
            # Compare the complete inspector in the panel's original schema.
            # The pixel gate below still uses the ordinary new import, including the titles.

        def editable_objects(manifest):
            return [
                (
                    el["gid"],
                    el.get("geometry"),
                    originwrite.compared_values(
                        el["gid"], {f["prop"]: f["value"] for f in el["editable"] if "value" in f}
                    ),
                )
                for el in manifest["elements"]
            ]

        replay_objects = editable_objects(replay["manifest"])

        def mismatch(snapshot, temp):
            if (
                host.compare_manifests(snapshot.manifest, replay["manifest"])[0]
                or editable_objects(snapshot.manifest) != replay_objects
            ):
                return "Object geometry or editable properties differ after replay"
            if not pdfbackend.compare_svg_preview_pixels(
                snapshot.svg, svg, host.replay_width, temp
            ):
                return "Pixels differ after replay"
            return None

        host.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="origin-verify-", dir=host.cache_dir) as temp:
            # An archive that opened in its former look is compared in the look
            # the copy will have. Its objects and values are the same.
            shown = hot
            if hot.former_looks:
                shown = render_preview(hot.chart, overrides=hot.overrides, current_look=True)
            failure = mismatch(shown, Path(temp))
            if failure and (awake := originwrite.dormant_minor_overrides(hot.overrides, defaults)):
                reduced = render_preview(
                    hot.chart,
                    overrides=awake,
                    **({"current_look": True} if hot.former_looks else {}),
                )
                if mismatch(reduced, Path(temp)) is None:
                    failure = None
            if failure:

                def matches_preview(chart, *, overrides):
                    preview = render_preview(chart, overrides=overrides)
                    return mismatch(preview, Path(temp)) is None

                # 工程文件按整数单位存绘图区边界和线宽。先拿对齐到这一格的预览做
                # 同样严格的比对，看不出的舍入不必让人确认，也不必拒绝
                replayed = {
                    gid: props["position"]
                    for gid, _, props in replay_objects
                    if "position" in props
                }
                # 跟着父层走的子层框也要各自对齐，不能从对齐后的父层再推一遍。
                followed = [
                    edit
                    for edit in hot.facts.get("range_view_edits", ())
                    if edit["prop"] == "position"
                ]
                snapped = originwrite.snapped_to_native(
                    fields,
                    scaffold.get("gid_roles", {}),
                    replayed,
                    [*hot.overrides, *followed],
                )
                if snapped and matches_preview(hot.chart, overrides=snapped):
                    failure = None
                    from . import originsoftsave

                    rounded_places.extend(
                        originsoftsave.shifted(
                            hot.manifest,
                            replay["manifest"],
                            (hot.scene["w_pt"], hot.scene["h_pt"]),
                        )
                    )
            if failure and (box := layout.get("legend")) is not None and box.rows_fill:
                # A row box is stored in whole units and its rows fill it, so a
                # new font size moves them by less than one unit.
                # An attached legend's place is derived, not an edit: read it
                # from the reopened inspector.
                attached = [
                    make_patch(gid, "loc_anchor", props["loc_anchor"])
                    for gid, _, props in replay_objects
                    if gid.endswith(".legend") and props.get("loc_anchor")
                ]
                rounded = originwrite.rounded_row_box(
                    hot.overrides, [*replay_edits, *attached], box
                )
                if rounded and matches_preview(hot.chart, overrides=rounded):
                    failure = None
            if failure:
                # A dragged legend is stored by its rectangle and reads back
                # hung from that corner. Draw the preview with the stored
                # rectangle, if that puts the key where the drag did.
                dragged = [
                    p
                    for p in hot.overrides
                    if p["prop"] == "loc_frac"
                    and p["gid"].endswith(".legend")
                    and p not in defaults
                ]
                stored = cold["binding"].get("legend", [])
                asked = hot.chart["binding"].get("legend", [])
                if len(dragged) == len(stored) == len(asked) == 1:
                    binding = {
                        **hot.chart["binding"],
                        "legend": [{**asked[0], "rect": stored[0]["rect"]}],
                    }
                    from . import originsoftsave

                    asked_for = [p for p in hot.overrides if p is not dragged[0]]
                    # A new font size also rederives the spacing nobody edited.
                    spaced = originwrite.redrawn_legend_spacing(asked_for, replay_edits, defaults)
                    for patches in filter(None, (asked_for, spaced)):
                        preview = render_preview(
                            {**hot.chart, "binding": binding}, overrides=patches
                        )
                        both = hot.manifest, preview.manifest
                        size = hot.scene["w_pt"], hot.scene["h_pt"]
                        if (
                            not originsoftsave.shifted(*both, size)
                            and originsoftsave.stays(*both, size, dragged[0]["gid"])
                            and mismatch(preview, Path(temp)) is None
                        ):
                            failure = None
                            break
            if failure:
                spaced = originwrite.redrawn_legend_spacing(hot.overrides, replay_edits, defaults)
                if spaced and matches_preview(hot.chart, overrides=spaced):
                    failure = None
            if failure:
                displayed_objects = editable_objects(hot.manifest)
                if viewports:
                    displayed = {
                        gid: props.get("position")
                        for gid, _, props in displayed_objects
                        if gid in viewports
                    }
                    patches = [
                        make_patch(gid, "position", props["position"])
                        for gid, _, props in replay_objects
                        if gid in viewports
                        and "position" in props
                        and props["position"] != displayed.get(gid)
                        and props["position"] != viewports[gid]
                    ]
                    if patches:
                        return preview_required("origin_copy_viewport", {"patches": patches})
                lengths = {
                    (gid, prop): value
                    for gid, _, values in displayed_objects
                    for prop, value in values.items()
                    if fields.get((gid, prop), (None, None, None))[2]
                    in ("edge_major_length", "edge_minor_length")
                }
                if lengths:
                    patches = [
                        make_patch(gid, prop, value)
                        for gid, _, values in replay_objects
                        for prop, value in values.items()
                        if (gid, prop) in lengths and value != lengths[gid, prop]
                    ]
                    if patches and matches_preview(hot.chart, overrides=[*hot.overrides, *patches]):
                        return preview_required(
                            "origin_copy_scale_tick_length", {"patches": patches}
                        )

                if older_captions:
                    edited = {p["gid"] for p in hot.overrides if p["prop"] == "text"}
                    patches = from_source(
                        {"gid": gid, "prop": "text", "value": displayed}
                        for gid, (_, displayed) in older_captions.items()
                        if gid not in edited
                    )
                    if patches and matches_preview(hot.chart, overrides=[*hot.overrides, *patches]):
                        return preview_required("origin_copy_layer_captions", {"patches": patches})

                # Scale edges and their linked captions are one change in an older
                # panel. Build its preview from the untouched archive: the candidate
                # already contains the user's edits and cannot be a calibration source.
                def scale_edges(chart):
                    return {
                        (ax["id"], "minor" in camera["spatial_ticks"])
                        for ax in chart["model"]["axes"]
                        if (camera := ax.get("depth_projection", {}).get("camera"))
                        and "spatial_ticks" in camera
                        and ("floor_axes" in camera or "axis_edges" in camera)
                    }

                if scale_edges(cold) - scale_edges(hot.chart):
                    new_fields = {}
                    native_source, native, native_defaults, _, _, _ = render_original(
                        fields=new_fields
                    )
                    upgrade = originchart.spatial_layout_upgrade(
                        hot.chart,
                        native,
                        defaults,
                        native_defaults,
                        hot.overrides,
                        fields,
                        new_fields,
                    )
                    if native_source == hot.source_svg and upgrade:
                        updated, delta = upgrade
                        delta["patches"] = from_source(delta["patches"])
                        if matches_preview(updated, overrides=[*hot.overrides, *delta["patches"]]):
                            return preview_required(
                                "origin_copy_axis_layout", {"floor_layout": delta}
                            )
                # Older panels may omit native axes objects. Offer a reversible preview
                # only when it reproduces the freshly opened copy with all current edits.
                updated = {**hot.chart, "model": layout_model()}
                # Preserved label formulas acquire visible objects in a pre-label panel.
                # Preview the original policy with the user's current data and edits.
                source_labels = {
                    s["id"]: s["pie"]["labels"]
                    for s in base["model"]["series"]
                    if "labels" in s.get("pie", {})
                }
                added_labels = {}
                for s in updated["model"]["series"]:
                    if s["id"] in source_labels and "labels" not in s["pie"]:
                        added_labels[s["id"]] = s["pie"]["labels"] = source_labels[s["id"]]
                if added_labels and matches_preview(updated, overrides=hot.overrides):
                    return preview_required("origin_copy_sector_labels", {"labels": added_labels})
                old_axes = {ax["id"]: ax for ax in embedded.model["axes"]}
                native_axes = {ax["id"]: ax for ax in cold["model"]["axes"]}
                additions = {}
                for ax in updated["model"]["axes"]:
                    key = ax["id"]
                    extra = {
                        prop: native_axes[key][prop]
                        for prop in (
                            "xlabel_tick_clearance",
                            "top_xlabel_layout",
                            "left_ylabel_layout",
                            "secondary_minor_tick_length_ratio",
                            "mean_lines",
                            "identity_line",
                            "grid_dash_stroke",
                            "reference_dash_stroke",
                            "power_guides",
                            "bound_guides",
                            "mean_markers",
                            "spatial_titles",
                            "band_end_labels",
                            "spatial_major_grid",
                            "bar_frame",
                            "line_frame",
                            "inner_angular_axis",
                            "tick_label_pad",
                            "date_tick_unit_pt",
                            "named_ticks",
                        )
                        if prop not in ax and prop not in old_axes[key] and prop in native_axes[key]
                    }
                    # Preserve the archived locator and reveal only the omitted
                    # labels on its existing subdivisions.
                    prior = old_axes[key].get("log_ticks")
                    if prior and ax.get("log_ticks") == prior:
                        native = native_axes[key].get("log_ticks", {})
                        restored = {
                            dim: {**policy, "label_subs": native[dim]["label_subs"]}
                            if "label_subs" not in policy
                            and "label_subs" in native.get(dim, {})
                            and policy.get("decade_subs") == native[dim].get("decade_subs")
                            else policy
                            for dim, policy in prior.items()
                        }
                        if restored != prior:
                            extra["log_ticks"] = restored
                    # The group strip used to hide the independent X tick row.
                    # Extend only unchanged maps. Preserve every user-owned Y pen.
                    if any(
                        s["axes"] == key and "panel_header" in s.get("bridge", {})
                        for s in updated["model"]["series"]
                    ):
                        for prop in ("tick_marks", "tick_label_spines", "minor_tick_length_ratio"):
                            before = old_axes[key].get(prop, {})
                            complete = native_axes[key].get(prop, {})
                            if (
                                before == ax.get(prop, {})
                                and before.keys() < complete.keys()
                                and all(complete[k] == v for k, v in before.items())
                            ):
                                extra[prop] = complete
                    # Archived abscissa titles already measured tick clearance but
                    # had no attachment on the text cell. Keep their distances.
                    for prop in ("xlabel_tick_clearance", "tick_label_pad"):
                        previous = old_axes[key].get(prop)
                        complete = native_axes[key].get(prop, {})
                        if (
                            previous
                            and previous == ax.get(prop)
                            and previous.keys() < complete.keys()
                            and all(complete[k] == v for k, v in previous.items())
                            and (
                                prop == "tick_label_pad"
                                or ("alignment" not in previous and "alignment" in complete)
                            )
                        ):
                            extra[prop] = complete
                    for title, (previous, displayed) in originreplay.unbound_titles(
                        layout, key
                    ).items():
                        if (
                            old_axes[key].get(title) == ax.get(title) in previous
                            and native_axes[key].get(title) == displayed
                        ):
                            extra[title] = displayed
                    if extra:
                        additions[key] = extra
                        ax.update(extra)
                scales = layout.get("source_scale_layouts", {})
                for sr in updated["model"]["series"]:
                    if sr["id"] in scales:
                        spec = chartmodel.series_color_scale(sr)
                        spec.update(scales[sr["id"]])
                marker_updates = originprofiles.archived_marker_updates(
                    base["model"]["series"], embedded.model["series"]
                )
                changed_markers = {}
                for sr in updated["model"]["series"]:
                    changes = marker_updates.get(sr["id"])
                    if changes and any(sr.get(k) != v for k, v in changes.items()):
                        sr.update(changes)
                        changed_markers[sr["id"]] = changes
                if additions or scales or changed_markers:
                    # Earlier imports stored the cached text angle as an override.
                    # Release just the inherited angles when previewing the new
                    # attachment. An actual edit must still pass the replay gate.
                    labels = {
                        scaffold["roles"]["text:" + g["caption"]]["primary_gid"]
                        for extra in additions.values()
                        for g in extra.get("power_guides", ())
                        if "caption" in g
                    }
                    inherited = {
                        p["gid"]: p["value"]
                        for p in embedded.overrides
                        if p["prop"] == "rotation" and p["gid"] in labels
                    }
                    angles = {
                        p["gid"]: p["value"] for p in hot.overrides if p["prop"] == "rotation"
                    }
                    reset = {
                        gid: value for gid, value in inherited.items() if angles.get(gid) == value
                    }
                    if matches_preview(
                        updated,
                        overrides=[
                            p
                            for p in hot.overrides
                            if p["prop"] != "rotation" or p["gid"] not in reset
                        ],
                    ):
                        context = {"reset_guide_rotations": reset} if reset else {}
                        released = from_source(
                            p
                            for p in hot.overrides
                            if p["prop"] == "rotation" and p["gid"] in reset
                        )
                        if changed_markers:
                            return preview_required(
                                "origin_copy_symbol_layout",
                                {
                                    "axes": additions,
                                    **({"scales": scales} if scales else {}),
                                    "symbols": changed_markers,
                                    **context,
                                },
                                released=released,
                            )
                        if scales:
                            return preview_required(
                                "origin_copy_axis_layout",
                                {"axes": additions, "scales": scales, **context},
                                released=released,
                            )
                        if any(
                            extra.keys() - {"xlabel_tick_clearance"} for extra in additions.values()
                        ):
                            return preview_required(
                                "origin_copy_axis_layout",
                                {"axes": additions, **context},
                                released=released,
                            )
                        gaps = {
                            key: extra["xlabel_tick_clearance"] for key, extra in additions.items()
                        }
                        return preview_required(
                            "origin_copy_title_layout", {"axes": gaps}, released=released
                        )
                raise ValueError(failure)

    return _OriginPagePlan(
        name=name,
        whole=view is None,
        edits=edits,
        hot=hot,
        widened=worksheet_plan.widened_columns,
        worksheet_changed=new_dataset != embedded.model["dataset"] or bool(depth_cells),
        refresh_preview=refresh_preview,
        verify=verify,
        reopen=reopen,
        dataset=new_dataset,
        rounded=rounded_places,
        bare_wordings=frozenset(bare_wordings),
    )


def _assert_origin_of_panel(project, body, embedded) -> None:
    """A panel must never be saved into a project its worksheet did not come from."""
    from . import originchart, originlayers, originsoftsave, originworksheet

    ref = body["origin_source"]
    view = originlayers.LayerView(ref.get("page"), ref["layer"]) if "layer" in ref else None
    try:
        _, chart, _, _ = originchart.import_view(
            project.raw,
            project.select(ref.get("page")),
            body["chart"]["model"]["engine"],
            view=view,
        )
    except (ValueError, OverflowError):
        return  # A page today's reader cannot open offers nothing to compare.
    imported = originworksheet.native_dataset(chart["model"]["dataset"], embedded.model["dataset"])
    if originsoftsave.foreign(chart["model"]["dataset"], imported):
        raise ValueError("Source data differs from the imported Origin page")


def _refresh_origin_previews(host, project, candidate, plans):
    """Redraw the thumbnails of every page the edited bytes changed."""
    from . import originchart, originwrite

    original = project.raw
    previews = dict.fromkeys((p.name for p in plans), "unchanged")
    sibling_previews = {}
    if candidate == original:
        return candidate, previews, sibling_previews
    prepared = current = originchart.ProjectPages(candidate)
    owners = {}
    for plan in plans:
        if plan.whole or plan.name not in owners:
            owners[plan.name] = plan
    changed = {p.name for p in plans if p.edits.records or p.edits.slots}
    data_owner = next((p for p in plans if p.worksheet_changed), None)
    if data_owner:
        engine = data_owner.hot.chart["model"]["engine"]
        for name, omissions in originchart.changed_sibling_pages(
            project, prepared, data_owner.name, engine
        ):
            if name in owners:
                changed.add(name)
            else:
                current = current.for_bytes(candidate)
                candidate, sibling_previews[name] = originwrite.refresh_page_preview(
                    current,
                    name,
                    omissions,
                    functools.partial(_origin_page_thumbnail, host, prepared, engine, name),
                    render_local=functools.partial(
                        _origin_sibling_cell_thumbnail, host, project, prepared, engine, name
                    ),
                )
    for name, plan in owners.items():
        if name in changed:
            current = current.for_bytes(candidate)
            candidate, previews[name] = plan.refresh_preview(current)
    return candidate, previews, sibling_previews


class OriginWriter:
    """What ``saveflow`` needs to know about an Origin project."""

    PAGE_FAILED = "origin_copy_page_failed"
    PAGE_FAILED_RENDER = "origin_copy_page_failed_render"

    def open(self, original):
        from . import originchart

        return originchart.ProjectPages(original)

    def page_of(self, body):
        return body["origin_source"].get("page")

    def plan(self, host, body, project):
        from . import origintext

        stored = project.raw.decode("latin-1")
        token = origintext.PROJECT_SYMBOLS.set(origintext.symbol_letters(stored))
        try:
            with origintext.writing_formulas_literally(()):
                return _plan_origin_page(host, body, project)
        finally:
            origintext.PROJECT_SYMBOLS.reset(token)

    def is_plan(self, value):
        return isinstance(value, _OriginPagePlan)

    def new_edits(self):
        from . import originwrite

        return originwrite.ProjectEdits()

    def fork_edits(self, edits):
        from . import originwrite

        return originwrite.ProjectEdits(dict(edits.records), dict(edits.slots))

    def has_edits(self, plan):
        return bool(plan.edits.records or plan.edits.slots)

    def assert_same_source(self, project, body, embedded):
        _assert_origin_of_panel(project, body, embedded)

    def align_dataset(self, like, base):
        from . import originworksheet

        return originworksheet.native_dataset(like, base)

    def restated(self, hot, embedded):
        return _restated(hot, embedded)

    def compared_values(self, gid, values):
        from . import originwrite

        return originwrite.compared_values(gid, values)

    def _view(self, body):
        ref = body["origin_source"]
        view = ref.get("page")
        if "layer" in ref:
            from . import originlayers

            view = originlayers.LayerView(view, ref["layer"])
        return view

    def _redraw(self, host, data, body, hot, embedded):
        from . import originreplay

        return origin_render(
            host,
            data,
            hot.chart["model"]["engine"],
            self._view(body),
            stacking=hot.chart["binding"].get("stacking"),
            **originreplay.annotation_options(embedded.model),
        )

    def read_page(self, host, data, body, hot, embedded):
        """``(dataset, manifest, svg, captions)`` of a page that has no plan."""
        _, state, _, _, svg, replay = self._redraw(host, data, body, hot, embedded)
        dataset = state["model"]["dataset"]
        return dataset, replay["manifest"], svg, state["model"].get("column_metadata", {})

    def read_chart(self, host, data, body, hot, embedded):
        """The chart today's reader builds for a page."""
        _, state, *_ = self._redraw(host, data, body, hot, embedded)
        return {"model": state["model"], "binding": state["binding"]}

    def read_stored(self, data, body):
        """What a page holds without drawing it."""
        from . import originchart

        return originchart.import_page(
            data, body["chart"]["model"]["engine"], page=self._view(body)
        )

    def refresh_previews(self, host, project, candidate, plans):
        return _refresh_origin_previews(host, project, candidate, plans)

    def conflict_reason(self, exc):
        from . import originwrite

        if isinstance(exc, originwrite.SharedRecordConflict):
            return "shared_conflict"
        if isinstance(exc, originwrite.LayerScopeError):
            return "layer_scope"
        return None

    def refusal(self, host, exc):
        from . import originwrite

        if isinstance(exc, originwrite.SharedRecordConflict):
            return refused_save(host, "origin_copy_shared_conflict", 409)
        if isinstance(exc, originwrite.LayerScopeError):
            return refused_save(host, "origin_copy_layer_scope", 409)
        if isinstance(exc, originwrite.AxisReverseError):
            return refused_save(host, "origin_copy_axis_reverse", 409, {"axis": exc.axis})
        return refused_save(host, "origin_copy_unavailable", 409, refusal_params(exc))


WRITER = OriginWriter()


def plan_copy(pages, read_original, host, *, digest, batch) -> Copy | SaveRefused:
    """``saveflow.plan_copy`` with the Origin writer."""
    return saveflow.plan_copy(WRITER, pages, read_original, host, digest=digest, batch=batch)
