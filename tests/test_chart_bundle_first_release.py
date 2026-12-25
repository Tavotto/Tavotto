"""1.0.3 导出的图表 SVG 在之后的构建里仍要能打开。

`fixtures/chart_bundle_1_0_3/` 是正式版 v1.0.3 真实导出的文件（自造数据），这里不许重新生成：
某次画法改动让它们打不开，改的应当是那次改动，不是样例。
"""

from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto import app as m, chartbundle, svgcompose
from tavotto.engine import pool, project_watch
from tavotto.rendercore import svgir

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures" / "chart_bundle_1_0_3"
RELEASED = sorted(FIXTURES.glob("*.svg"))


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    root = tmp_path / "project"
    root.mkdir()
    for path in RELEASED:
        (root / path.name).write_bytes(path.read_bytes())
    m.open_project(str(root))
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", pool.find_worker_python())
    try:
        yield m.app.test_client(), root
    finally:
        pool.shutdown_all(figures_dir=str(root), wait=True)
        m.reset_projects()
        project_watch.stop()


def _inspect(client, name: str):
    response = client.get("/api/svg/chart/inspect", query_string={"id": name})
    if (response.get_json() or {}).get("code") == "chart_engine_mismatch":
        # 只有钉住发行版依赖的那一腿能逐字节重放；版本本身由下面的锁文件用例看住
        pytest.skip("installed matplotlib / numpy differ from the released bundles")
    return response


def _metadata(data: bytes) -> dict:
    encoded = re.search(rb'data-tavotto-chart="([^"]+)"', data).group(1)
    return json.loads(base64.b64decode(encoded))


def test_the_released_files_are_present():
    assert [p.stem for p in RELEASED] == [
        "bar_category",
        "errorbar",
        "heatmap_colorbar",
        "heatmap_colorbar_linux",
        "heatmap_cropped",
        "heatmap_restacked",
        "heatmap_restacked_linux",
        "hidden_all_bars",
        "hidden_axes",
        "hidden_bar",
        "hidden_first_bar_legend",
        "line_legend",
        "line_log",
    ]


@pytest.mark.parametrize("path", RELEASED, ids=lambda p: p.stem)
def test_bundled_runtime_can_still_replay_the_released_files(path):
    """发行版换了 matplotlib / numpy，用户导出过的图表会整批报 `chart_engine_mismatch`。"""
    engine = _metadata(path.read_bytes())["model"]["engine"]
    lock = json.loads((REPO / "packaging" / "runtime-lock.json").read_text(encoding="utf-8"))
    for name, target in lock["targets"].items():
        for package in ("matplotlib", "numpy"):
            assert target["packages"][package] == engine[package], (name, package)


@pytest.mark.parametrize("path", RELEASED, ids=lambda p: p.stem)
def test_released_file_reopens_edits_exports_and_reopens(project, path):
    client, root = project
    response = _inspect(client, path.name)
    assert response.status_code == 200, response.get_json()
    opened = response.get_json()
    saved = _metadata(path.read_bytes())
    patches = opened["restored_render"]["overrides"]
    assert patches == saved["overrides"] and patches

    patches = [*patches, {"gid": "axes_0.yticks", "prop": "fontsize", "value": 7.0}]
    chart = opened["restored_chart"]
    edited = client.post(
        "/api/engine/render",
        json={"id": path.name, "chart": chart, "patches": patches, "inline_svg": True},
    )
    assert edited.status_code == 200, edited.get_json()

    exported = client.post(
        "/api/export",
        json={
            "scope": "original",
            "filename": "again",
            "formats": ["svg"],
            "original": {
                "figure_id": path.name,
                "source_kind": "vector",
                "w_mm": 101.6,
                "h_mm": 76.2,
                "chart": chart,
                "chart_render_profile": saved["render_profile"],
                "overrides": patches,
            },
        },
    ).get_json()
    assert not exported["error"], exported
    again = Path(exported["export_dir"]) / exported["files"][0]["name"]
    (root / "again.svg").write_bytes(again.read_bytes())
    reopened = _inspect(client, "again.svg")
    assert reopened.status_code == 200, reopened.get_json()
    assert reopened.get_json()["restored_render"]["overrides"] == patches


@pytest.mark.parametrize("what", ["visible", "edits"])
def test_tampered_released_file_is_still_refused(project, what):
    client, root = project
    data = (root / "line_legend.svg").read_bytes()
    _inspect(client, "line_legend.svg")
    if what == "visible":
        changed = data.replace(b"#123456", b"#654321", 1)
    else:
        payload = _metadata(data)
        payload["overrides"][-1]["value"] = [0.0, 99.0]
        encoded = base64.b64encode(json.dumps(payload).encode())
        changed = re.sub(
            rb'data-tavotto-chart="[^"]+"', b'data-tavotto-chart="' + encoded + b'"', data
        )
    assert changed != data
    (root / "changed.svg").write_bytes(changed)
    response = client.get("/api/svg/chart/inspect", query_string={"id": "changed.svg"})
    assert response.status_code == 422
    assert response.get_json()["code"] == "chart_source_mismatch"


def test_wrapper_reset_takes_nothing_new_without_a_decision():
    """`_INHERITED` 加了属性：默认不进复位样式。确要进，先说明旧文件怎么打开。"""
    known_elsewhere = {svgir.XML_SPACE, "visibility", "color-interpolation"}
    assert set(svgcompose._WRAPPER_RESET) == svgir._INHERITED - known_elsewhere


@pytest.mark.parametrize(
    ("source", "declared"),
    [
        ("<rect/>", False),
        ('<g color-interpolation-filters="sRGB"/>', False),
        ('<g color-interpolation="linearRGB"/>', True),
        ('<g style="color-interpolation:linearRGB"/>', True),
        ("<style>g { color-interpolation: linearRGB }</style>", True),
    ],
)
def test_wrapper_resets_color_interpolation_only_when_the_scene_declares_it(source, declared):
    scene = ET.fromstring(f'<svg xmlns="http://www.w3.org/2000/svg">{source}</svg>')
    assert ("color-interpolation:initial" in svgcompose._wrapper_reset(scene)) is declared


def test_outer_color_interpolation_does_not_reach_the_wrapped_gradient():
    inner = (
        '<defs><linearGradient id="shade"><stop offset="0" stop-color="#000000"/>'
        '<stop offset="1" stop-color="#ffffff"/></linearGradient></defs>'
        '<rect width="20" height="10" fill="url(#shade)"/>'
    )
    outer = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" '
        'color-interpolation="linearRGB">'
    )
    reset = svgcompose._wrapper_reset(ET.fromstring(outer + "</svg>"))
    svgir.svg_to_ir(f'{outer}<g style="{reset}">{inner}</g></svg>'.encode(), 100, 100, None)
    with pytest.raises(svgir.SVGIRError, match="svgir_gradient"):
        svgir.svg_to_ir(f"{outer}<g>{inner}</g></svg>".encode(), 100, 100, None)


def _bundle(svg: str) -> chartbundle.ChartBundle:
    digest = chartbundle._visible_digest(chartbundle._svg(svg.encode()))
    return chartbundle.ChartBundle(b"", {}, {}, digest)


_NS = 'xmlns="http://www.w3.org/2000/svg"'
_THEN = (
    f'<svg {_NS}><g style="color:initial;fill:initial">'
    '<text class="tvsrc_a_0_native"> 10 </text></g></svg>'
)
_NOW = (
    f'<svg {_NS}><g style="color:initial;color-interpolation:initial;fill:initial">'
    '<text xml:space="preserve" class="tvsrc_a_0_native"> 10 </text></g></svg>'
)


@pytest.mark.parametrize(
    ("old", "new"),
    [("> 10 <", "> 11 <"), ("fill:initial", "fill:red"), ("tvsrc_a_0_native", "tvsrc_b_0_native")],
)
def test_the_allowed_marks_do_not_excuse_any_other_difference(old, new):
    chartbundle.verify_replay(_bundle(_THEN), _NOW.encode())
    with pytest.raises(chartbundle.ChartBundleError, match="chart_source_mismatch"):
        chartbundle.verify_replay(_bundle(_THEN), _NOW.replace(old, new).encode())


_BAR_THEN = (
    f'<svg {_NS}><g><rect id="axes_0.barseries_0.bar_1" width="1"/>'
    '<g id="axes_0.barseries_0" display="none" class="c"/></g></svg>'
)
_BAR_NOW = (
    f'<svg {_NS}><g><g id="axes_0.barseries_0" class="c">'
    '<rect id="axes_0.barseries_0.bar_1" width="1"/></g></g></svg>'
)


def test_partly_hidden_bar_series_replays_against_the_released_record():
    chartbundle.verify_replay(_bundle(_BAR_THEN), _BAR_NOW.encode())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('width="1"', 'width="2"'),
        # 组上带会改画面的属性：拆掉它就把差别藏起来了
        ('class="c"', 'class="c" transform="translate(1 0)"'),
        ('class="c"', 'class="c" style="opacity:0.5"'),
        # 首根柱还画着：整组隐藏不是 1.0.3 对这张图的记法
        (
            '<rect id="axes_0.barseries_0.bar_1"',
            '<g id="axes_0.barseries_0.bar_0"><rect/></g><rect',
        ),
    ],
)
def test_the_hidden_bar_allowance_excuses_nothing_else(old, new):
    with pytest.raises(chartbundle.ChartBundleError, match="chart_source_mismatch"):
        chartbundle.verify_replay(_bundle(_BAR_THEN), _BAR_NOW.replace(old, new).encode())


@pytest.mark.parametrize(
    "name",
    ["hidden_all_bars.svg", "hidden_axes.svg", "hidden_bar.svg", "hidden_first_bar_legend.svg"],
)
def test_tampered_hidden_element_file_is_still_refused(project, name):
    client, root = project
    _inspect(client, name)
    data = (root / name).read_bytes()
    changed = data.replace(b"</svg>", b'<rect width="9" height="9"/></svg>')
    assert changed != data
    (root / "changed.svg").write_bytes(changed)
    response = client.get("/api/svg/chart/inspect", query_string={"id": "changed.svg"})
    assert response.status_code == 422
    assert response.get_json()["code"] == "chart_source_mismatch"


def _png(size=(4, 2), mode="RGB", dot=None, level=9, gamma=None) -> str:
    from PIL import Image, PngImagePlugin

    image = Image.new(mode, size)
    image.frombytes(bytes(i % 251 for i in range(len(image.tobytes()))))
    if dot is not None:
        image.putpixel((0, 0), dot)
    chunks = PngImagePlugin.PngInfo()
    if gamma:
        chunks.add(b"gAMA", gamma.to_bytes(4, "big"))
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=level, pnginfo=chunks)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _picture(uri: str, x: int = 0) -> str:
    return f'<svg {_NS}><image x="{x}" width="4" height="2" href="{uri}"/></svg>'


def _picture_bundle(uri: str) -> chartbundle.ChartBundle:
    return replace(_bundle(_picture(uri)), images=((uri, ""),))


def test_the_same_pixels_in_other_bytes_still_replay():
    then, now = _png(level=9), _png(level=0)
    assert then != now
    chartbundle.verify_replay(_picture_bundle(then), _picture(now).encode())


def _broken_png() -> str:
    raw = bytearray(base64.b64decode(_png(level=0).split(",")[1]))
    start = raw.index(b"IDAT") + 4
    raw[start : start + 6] = b"\xff" * 6
    return "data:image/png;base64," + base64.b64encode(bytes(raw)).decode()


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(lambda: _picture(_png(level=0, dot=(9, 9, 9))), id="one-pixel"),
        # 同样的像素字节、宽高对调
        pytest.param(lambda: _picture(_png(size=(2, 4), level=0)), id="size"),
        pytest.param(lambda: _picture(_png(mode="RGBA", level=0)), id="mode"),
        pytest.param(lambda: _picture(_png(level=0, gamma=45455)), id="colour-chunk"),
        pytest.param(lambda: _picture(_broken_png()), id="broken"),
        pytest.param(lambda: _picture(_png(level=0), x=1), id="moved"),
    ],
)
def test_a_different_picture_is_still_refused(other):
    with pytest.raises(chartbundle.ChartBundleError, match="chart_source_mismatch"):
        chartbundle.verify_replay(_picture_bundle(_png()), other().encode())


def test_pictures_over_the_budget_are_not_decoded(monkeypatch):
    budget = replace(chartbundle._SVG_BUDGET, max_image_pixels=1)
    monkeypatch.setattr(chartbundle, "_SVG_BUDGET", budget)
    with pytest.raises(chartbundle.ChartBundleError, match="chart_source_mismatch"):
        chartbundle.verify_replay(_picture_bundle(_png()), _picture(_png(level=0)).encode())


@pytest.mark.parametrize("prefix", ["", "tavotto-source-2-"])
def test_the_id_made_from_image_bytes_follows_the_bytes_back(prefix):
    then, now = _png(level=9), _png(level=0)
    old = _picture(then).replace("<image ", '<image id="image0123456789" ')
    new = _picture(now).replace("<image ", '<image id="imageabcdef0123" ')
    bundle = replace(_bundle(old), images=((then, f"{prefix}image0123456789"),))
    chartbundle.verify_replay(bundle, new.encode())
    with pytest.raises(chartbundle.ChartBundleError, match="chart_source_mismatch"):
        chartbundle.verify_replay(
            bundle, new.replace("imageabcdef0123", "axes_0.images_0").encode()
        )
