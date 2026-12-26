"""What Origin draws and this reader does not opens with a notice, and saves back untouched."""

from pathlib import Path

import pytest

from support.origin_http import read_origin_copy
from tavotto.engine import originchart
from test_chart_native_api import project as native_project
from test_origin_tick_pens import _render, _save

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _import(client, raw, page):
    query = {"name": "a.opju", **({"page": page} if page else {})}
    response = client.post("/api/assets/import", query_string=query, data=raw)
    assert response.status_code in (200, 201), response.get_json()
    asset = response.get_json()
    return asset["id"], asset["imported_chart"]


def _open_and_save_unchanged(client, raw, page):
    asset, panel = _import(client, raw, page)
    body = dict(
        id=asset,
        chart=panel["chart"],
        chart_source=panel["chart_source"],
        patches=panel["overrides"],
        origin_source=panel["origin_source"],
    )
    saved = _save(client, body, _render(client, body))
    assert saved.status_code == 201, saved.get_json()
    assert read_origin_copy(saved.get_json()) == raw
    return panel


def _outliers(monkeypatch):
    real = originchart.originquartiles.add_layer

    def undrawn(*args, **kwargs):
        return real(*args, **{**kwargs, "report_outliers": False})

    monkeypatch.setattr(originchart.originquartiles, "add_layer", undrawn)


def _node_symbol(monkeypatch):
    real = originchart.originnetwork.add_network

    def other_shape(raw, plot, *args, **kwargs):
        record = bytearray(plot[0])
        record[23] = 3
        return real(raw, (bytes(record), *plot[1:]), *args, **kwargs)

    monkeypatch.setattr(originchart.originnetwork, "add_network", other_shape)


def _density_fill(monkeypatch):
    module = originchart.origindistributionbox
    real, slots = module.add_layer, module.origingroupstyle._group_slots_with_mode
    kept = []

    def read(raw, curves, *args, **kwargs):
        return slots(raw, kept or curves, *args, **kwargs)

    def changed(raw, curves, *args, **kwargs):
        kept[:] = curves
        header = bytearray(curves[0][0])
        header[194] ^= 1
        return real(raw, [(bytes(header), *curves[0][1:]), *curves[1:]], *args, **kwargs)

    monkeypatch.setattr(module.origingroupstyle, "_group_slots_with_mode", read)
    monkeypatch.setattr(module, "add_layer", changed)


def _header_byte(module, offset, change):
    def patch(monkeypatch):
        real = module.add_layer

        def changed(raw, curves, *args, **kwargs):
            header = bytearray(curves[0][0])
            header[offset] = change(header[offset])
            return real(raw, [(bytes(header), *curves[0][1:]), *curves[1:]], *args, **kwargs)

        monkeypatch.setattr(module, "add_layer", changed)

    return patch


@pytest.mark.parametrize(
    "name,page,patch,notice",
    [
        ("BoxNWidth", "[Book2]GBoxGraph1", _outliers, "drawing_overlay"),
        ("CorrelationNetwork", None, _node_symbol, "symbol_appearance"),
        (
            "BoxHist",
            "Graph2",
            _header_byte(originchart.originboxhist, 131, lambda v: v | 1),
            "text_appearance",
        ),
        ("DistBoxData", "Graph1", _density_fill, "drawing_overlay"),
    ],
)
def test_an_unread_setting_opens_with_a_notice(project, monkeypatch, name, page, patch, notice):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    _, plain = _import(client, raw, page)
    patch(monkeypatch)
    panel = _open_and_save_unchanged(client, raw, page)
    assert panel["omissions"].count(notice) == 1
    if name != "BoxNWidth":
        assert notice not in plain["omissions"]


# 打开工程时界面上三句核对提示背后的三个代码。原样能触发的只有立体球符号，
# 其余改一个字节（偏移, 原值, 改成），与 web/e2e/origin-open-notices.spec.ts 同一批样本。
@pytest.mark.parametrize(
    "name,page,byte,notice",
    [
        ("originlab/glStackedLineSymb", None, None, "symbol_appearance"),
        ("originlab/CorrelationNetwork", None, (89218, 2, 3), "symbol_appearance"),
        ("iris", None, (38105, 0, 1), "plot_order"),
        ("originlab/MeanRef", None, (52276, 16, 255), "reference_lines_unread"),
    ],
)
def test_a_part_that_needs_checking_is_named_in_the_receipt(project, name, page, byte, notice):
    client, _ = project
    raw = bytearray((FIXTURES.parent / (name + ".opju")).read_bytes())
    if byte:
        offset, before, after = byte
        _, plain = _import(client, bytes(raw), page)
        assert notice not in plain["omissions"]
        assert raw[offset] == before
        raw[offset] = after
    _, panel = _import(client, bytes(raw), page)
    assert panel["omissions"].count(notice) == 1
