"""Assemble a chart from its parts: the scene SVG, the model that names it, and the binding.

Every producer of a new chart goes through here. Source-specific defaults are the
caller's sections, written into the model; nothing here depends on where the
chart came from.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

from tavotto.svgscene import scene_inventory

from . import chartmodel


def bound_page(
    root, engine, axes, series, dataset, entries, edits, diagnostics, *, legends=(), **sections
):
    """Bind the model to the SVG we actually emit; empty sections are left out."""
    source = ET.tostring(root, encoding="utf-8")
    digest = scene_inventory(source)["scene_digest"]
    model = chartmodel.create_model(
        axes=axes,
        series=series,
        dataset=dataset,
        scene_digest=digest,
        engine=engine,
        **{name: value for name, value in sections.items() if value},
    )
    binding = dict(model_rev=model["rev"], scene_digest=digest, entries=entries)
    if legends:
        binding["legend"] = legends
    chartmodel.validate_binding(binding, model)
    return source, {"model": model, "binding": binding}, edits, sorted(set(diagnostics))
