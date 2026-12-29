"""An axis title's stored offset: the counts, and a full step kept beside them."""

import json
import lzma
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy
from tavotto import svgscene
from tavotto.engine import chartmodel, chartprofile, originchart, originsave
from test_chart_native_api import _render, project as _native_project
from test_origin_tick_pens import _upload

FIXTURES = Path(__file__).parent / "fixtures/origin"
project = _native_project


def _read(path, engine, page="Graph1"):
    """Read without storing: two equal pages would share one stored asset."""
    return originchart.import_page((FIXTURES / path).read_bytes(), engine, page=page)[1]["model"]


def _offset(model):
    return model["axes"][0]["left_ylabel_layout"]["offset_pt"]


def test_a_resaved_title_offset_reads_like_the_original():
    # Origin 2027 writes 11 steps and 100 hundredths where it had 12 steps.
    engine = chartmodel.engine_identity("3.11.1", "2.5.2", "0.0")
    original = _read("originlab/xrdpdf.opju", engine)
    resaved = _read("resaved/xrdpdf.opju", engine)
    assert _offset(resaved) == pytest.approx(_offset(original))


def _archived(client, monkeypatch, sample):
    """Import what 815cca406b recorded for the sample, through the product's own import."""
    name = Path(sample).name
    path = FIXTURES / "archived" / f"{name}-815cca406b.json.xz"
    old = json.loads(lzma.decompress(path.read_bytes()))
    read = originsave.origin_render

    def as_then(host, raw, engine, page, **options):
        source, chart, now, omissions, _, _ = read(host, raw, engine, page, **options)
        model = {
            **old["chart"]["model"],
            "engine": chart["model"]["engine"],
            "scene_digest": chart["model"]["scene_digest"],
        }
        binding = {**old["chart"]["binding"], "scene_digest": chart["binding"]["scene_digest"]}
        assert (model, binding) != (chart["model"], chart["binding"])
        frame = host.source_frame(source, svgscene.scene_inventory(source))
        edits = old["overrides"]
        profile = chartprofile.NATIVE_PROFILE
        svg, scaffold = host.compose_chart(source, model, binding, frame, profile, edits)
        return source, {"model": model, "binding": binding}, edits, omissions, svg, scaffold

    raw = (FIXTURES / f"{sample}.opju").read_bytes()
    with monkeypatch.context() as then:
        then.setattr(originsave, "origin_render", as_then)
        return _upload(client, raw, name, old["page"])


@pytest.mark.parametrize("recolour", [False, True])
@pytest.mark.parametrize(
    "sample",
    [
        # A title recorded without the full step beside its count.
        "originlab/VarHist",
    ],
)
def test_a_panel_imported_before_these_readings_saves_as_it_is(
    project, monkeypatch, sample, recolour
):
    client, _ = project
    panel = _archived(client, monkeypatch, sample)
    patches = list(panel["patches"])
    if recolour:
        patches.append(dict(gid="axes_0.xlabel", prop="color", value="#1a7f3c"))
    hot = _render(client, panel["chart"], patches, file=panel["id"])
    reply = post_origin_copy(
        client, panel["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    # No preview to confirm first: the copy is checked against the panel as it is.
    assert reply.status_code == 201, reply.json
    assert not reply.json.get("not_saved")


def test_a_smaller_fraction_does_not_move_the_title():
    # -7 counts with -98 hundredths: the Arial export sits at the counts.
    engine = chartmodel.engine_identity("3.11.1", "2.5.2", "0.0")
    sample = "originlab/RngLabelsHisto.opju"
    model = _read(sample, engine)
    counts = originchart.import_page(
        (FIXTURES / sample).read_bytes(), engine, page="Graph1", native_title_full_steps=False
    )[1]["model"]
    assert _offset(model) == _offset(counts)
