"""Combining page layers must rename every reference to a series along with the series."""

from pathlib import Path

import pytest

from tavotto.engine import chartfields, chartmodel, originchart, originlayers, originreplay

FIXTURES = Path(__file__).parent / "fixtures/origin"


@pytest.mark.parametrize(
    "name",
    [
        "originlab/CorrelationNetwork.opju",  # stroke_scale.links.markers
        "originlab/3DCylinder.opju",  # bar_plane width_source / shape_source
        "originlab/g3DStackedBar.opju",  # bar_volume width_source / shape_source
        "originlab/clusterellipse.opju",  # region.source
        "originlab/2Ys_StackedCol.opju",  # spine_fill_links
        "fmri.opju",  # series_order
    ],
)
def test_combined_layers_keep_their_series_references(monkeypatch, name):
    raw = (FIXTURES / name).read_bytes()
    engine = dict.fromkeys(chartfields.ENGINE_KEYS, "1")
    selected = originchart.select_page(raw, None)
    local = {}
    single = originchart._read_layer(
        raw,
        selected,
        engine,
        reader=originreplay.ReadOptions(),
        fields={},
        layout=local,
        caption_layer=1,
        caption_plots=None,
    )

    def read_layer(*_args, layout, **_options):
        layout.update(local)
        return single

    # The same real layer twice, as two independent layers of one page.
    monkeypatch.setattr(originlayers, "_layer_link", lambda *_: (0, 0))
    (page, header, anchors, stop), *project = selected
    state = originlayers.read_page(
        raw,
        ((page, header, anchors * 2, stop), *project),
        engine,
        fields={},
        layout={},
        read_layer=read_layer,
    )[1]

    chartmodel.validate_model(state["model"])
    chartmodel.validate_binding(state["binding"], state["model"])
