"""ADR 0171：整套布局的写出、与图名／格式绑定的 PDF 设置及保守回退。"""

from __future__ import annotations

import ast
import copy
import json
import os
import subprocess

import pymupdf
import pytest

from support.scriptadjust_harness import WORKER_PY, real_worker
from tavotto.engine import scriptadjust

SIZE = {"gid": "figure", "prop": "size_mm", "value": [76.2, 50.8]}
LEFT = {"gid": "axes_0", "prop": "position", "value": [0.12, 0.2, 0.34, 0.7]}
RIGHT = {"gid": "axes_1", "prop": "position", "value": [0.58, 0.2, 0.34, 0.7]}
TITLE = {"gid": "axes_0.title", "prop": "text", "value": "Amplitude"}
ALL = [TITLE, RIGHT, SIZE, LEFT]
MAN = {
    "size_mm": SIZE["value"],
    "elements": [
        {"gid": "axes_0", "role": "axes"},
        {"gid": "axes_1", "role": "axes"},
        {"gid": "axes_0.title", "role": "title"},
    ],
    "script_layout": {
        "figsize_in": [3.0, 2.0],
        "axes": {"axes_0": LEFT["value"], "axes_1": RIGHT["value"]},
        "freeze": False,
        "colorbars": [],
    },
}


def _build(manifest, patches=ALL, *, dpi=None, source=b"import os\n"):
    return scriptadjust.build(source, "sheet", patches, manifest, version="test", pdf_dpi=dpi)


def _calls(data):
    return [
        (node.func.id, node)
        for node in ast.walk(ast.parse(data))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.pop("script_layout"),
        lambda m: m.update(frame_unavailable="render_failed"),
        lambda m: m.update(frame={"active": False, "savefig_in": [0, 0, 3, 2]}),
        lambda m: m.update(frame={"active": True}),
        lambda m: m.update(size_mm=[76, 51]),
        lambda m: m["script_layout"].update(axes={}),
        lambda m: m["script_layout"].update(colorbars=["axes_9"]),
        lambda m: m["script_layout"].update(extended_colorbars=["axes_0"]),
        lambda m: m["script_layout"].update(extended_colorbars="axes_0"),
        lambda m: m["script_layout"].update(freeze=1),
        lambda m: m["script_layout"].update(figsize_in=[2, 0]),
        lambda m: m["script_layout"].update(figsize_in=[float("nan"), 1]),
        lambda m: m["script_layout"].update(figsize_in=[1, float("inf")]),
        lambda m: m["script_layout"]["axes"].pop("axes_1"),
        lambda m: m["script_layout"]["axes"].update(axes_2=[0.1, 0.1, 0.2, 0.2]),
        lambda m: m["script_layout"]["axes"].update(axes_1=[0, 0, -0.3, 0.9]),
        lambda m: m["script_layout"]["axes"].update(axes_1=[0, "0", 0.3, 0.9]),
        lambda m: m["script_layout"]["axes"].update(axes_1=[0, 0, 0.3]),
        lambda m: m["script_layout"]["axes"].update(axes_1=[0, 0, 1, False]),
    ],
)
def test_missing_or_damaged_layout_keeps_the_whole_group_in_document_order(change):
    man = copy.deepcopy(MAN)
    change(man)
    result = _build(man, dpi=600)
    assert result.residual == [RIGHT, SIZE, LEFT]
    assert result.written == 1
    assert [item["prop"] for item in result.skipped] == ["position", "size_mm", "position"]
    assert not any(name == "_page_layout" for name, _ in _calls(result.data))


@pytest.mark.parametrize("key", [("figure", "size_mm"), ("axes", "position")])
def test_both_translations_must_be_available(monkeypatch, key):
    monkeypatch.delitem(scriptadjust.WRITES, key)
    result = _build(MAN)
    assert result.residual == [RIGHT, SIZE, LEFT] and result.written == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"gid": "figure", "prop": "frame", "value": "figsize"},
        {"gid": "axes_1.colorbar", "prop": "extend", "value": "both"},
        {"gid": "axes_1.colorbar", "prop": "orientation", "value": "horizontal"},
    ],
)
def test_another_geometry_step_cannot_be_left_until_after_the_layout(extra):
    result = _build(MAN, [TITLE, RIGHT, extra, SIZE, LEFT])
    assert result.residual == [RIGHT, extra, SIZE, LEFT]
    assert result.written == 1


def test_only_geometry_present_in_both_the_request_and_the_measurement_is_baked():
    assert _build(MAN, [SIZE]).residual == [SIZE]
    assert _build(MAN, [LEFT, RIGHT]).residual == [LEFT, RIGHT]
    assert _build(MAN, [SIZE, LEFT]).residual == [SIZE, LEFT]
    # 重复的图幅覆盖取最后一条，轴位置与图幅合为一次调用。修改放在布局前也一样。
    result = _build(MAN, [{**SIZE, "value": [60, 60]}, *ALL])
    assert result.written == 4 and not result.residual
    calls = [node for name, node in _calls(result.data) if name == "_page_layout"]
    assert len(calls) == 1
    assert ast.literal_eval(calls[0].args[1]) == (3, 2)
    assert ast.literal_eval(calls[0].args[-1]) is None
    assert scriptadjust._rank("size_mm", "layout") < scriptadjust._rank("copy_of", "copy")
    steps, _ = scriptadjust._translate(ALL, MAN, "utf-8")
    assert {w for w in steps[0][0].split()} == {
        "figure.size_mm",
        "axes_0.position",
        "axes_1.position",
    }


def test_cropped_layout_uses_the_engine_local_coordinates_not_the_displayed_box():
    man = copy.deepcopy(MAN)
    man["frame"] = {"savefig_in": [-0.1, 0.2, 2.9, 2.2], "active": True}
    layout = man["script_layout"]
    layout["figsize_in"] = [3.2, 2.6]
    layout["axes"] = {
        "axes_0": [0.08125, 0.23, 0.31875, 0.54],
        "axes_1": [0.51, 0.23, 0.31875, 0.54],
    }
    result = _build(man)
    assert result.written == len(ALL)
    (call,) = [node for name, node in _calls(result.data) if name == "_page_layout"]
    assert ast.literal_eval(call.args[1]) == (3.2, 2.6)
    positions = ast.literal_eval(call.args[2])
    assert positions[0][:2] == (1, tuple(layout["axes"]["axes_1"]))
    assert positions[1][:2] == (0, tuple(layout["axes"]["axes_0"]))


@pytest.mark.parametrize("extensions", [False, True])
def test_exported_layout_runtime_uses_public_matplotlib_methods(extensions):
    man = copy.deepcopy(MAN)
    if extensions:
        man["script_layout"].update(colorbars=["axes_1"], extended_colorbars=["axes_1"])
    result = _build(man, dpi=150)
    assert result.written == len(ALL)
    data = result.data
    assert (b"def _layout_with_extensions" in data) is extensions
    tree = ast.parse(data)
    # 线宽 0 的虚线在 matplotlib ≤3.10 上画不出来，兜底只能改私有的 `_dash_pattern`（#3706），与排版无关
    fallback = [n for n in ast.walk(tree) if getattr(n, "name", None) == "_solid_zero_width"]
    allowed = {id(n) for f in fallback for n in ast.walk(f)}
    private = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and id(node) not in allowed
        and node.attr.startswith("_")
        and not node.attr.startswith("_tavotto_")
        and not node.attr.startswith("__")
    }
    assert not private


def _shared_layout():
    man = copy.deepcopy(MAN)
    man["elements"].extend(
        [
            {
                "gid": "fig.legend_0",
                "role": "legend",
                "editable": [
                    {"prop": "loc", "value": "upper center"},
                    {"prop": "loc_anchor", "value": None},
                    {"prop": "ncol", "value": 2},
                ],
            },
            {
                "gid": "fig.legend_0.texts_0",
                "role": "legend_text",
                "editable": [{"prop": "handle_linewidth", "value": 0.8}],
            },
        ]
    )
    return man


def test_shared_legend_layout_keeps_the_line_keys_and_rebuilds_once():
    man = _shared_layout()
    size = {"gid": "fig.legend_0", "prop": "fontsize", "value": 7.8}
    key = {"gid": "fig.legend_0.texts_0", "prop": "handle_linewidth", "value": 0.8}
    out = _build(man, [key, *ALL, size])
    assert out.written == len(ALL) + 2 and not out.residual
    assert out.data.count(b"_legend_rebuild(fig,") == 1
    assert out.data.index(b"_legend_rebuild(fig,") < out.data.index(b"_legend_detach(fig, 0)")
    assert out.data.index(b"_legend_detach(fig, 0)") < out.data.index(b"_legend_handle_set(fig,")
    assert _build(man, [key, size]).residual == [key, size]
    for bad in (0, -1, float("nan"), [4, 9], False):
        invalid = {**size, "value": bad}
        assert _build(man, [invalid, *ALL]).residual == [invalid]


def test_shared_legend_does_not_reorder_other_legends_or_guess_custom_handles():
    size = {"gid": "fig.legend_0", "prop": "fontsize", "value": 7.8}
    ncols = {**size, "prop": "ncol", "value": 1}
    man = _shared_layout()
    assert _build(man, [size, ncols, *ALL]).residual == [size, ncols]
    man["elements"].append({"gid": "fig.legend_1", "role": "legend"})
    assert _build(man, [size, *ALL]).residual == [size]
    man = _shared_layout()
    man["elements"][-1]["editable"] = [{"prop": "handle_color", "value": "red"}]
    assert _build(man, [size, *ALL]).residual == [size]
    man = _shared_layout()
    man["elements"][-1]["legend_entry"] = {"source_gid": "axes_1.stemseries_0"}
    assert _build(man, [size, *ALL]).residual == [size]
    man = _shared_layout()
    del man["elements"][-2]["editable"][1]  # 四元组锚框没有 loc_anchor
    assert _build(man, [size, *ALL]).residual == [size]


def test_resizing_an_empty_legend_title_never_creates_one():
    man = copy.deepcopy(MAN)
    man["elements"].append({"gid": "axes_0.legend", "role": "legend"})
    size = {"gid": "axes_0.legend", "prop": "title_fontsize", "value": 7.65}
    title = {**size, "prop": "title", "value": "NEW"}
    out = _build(man, [size, title, *ALL])
    assert out.residual == [title]
    assert b".get_title().set_fontsize(7.65)" in out.data
    assert _build(man, [size]).residual == [size]


def test_contour_width_does_not_unlock_a_shared_scale_or_unvalidated_styles():
    man = copy.deepcopy(MAN)
    gid = "axes_1.collections_2"
    man["elements"].append(
        {
            "gid": gid,
            "role": "collection",
            "editable": [{"prop": "linewidth", "value": 0.65}],
            "scale_gids": [gid, "axes_0.collections_0"],
        }
    )
    key = {"gid": gid, "prop": "linewidth", "value": 0.65}
    residual = [
        {**key, "prop": "cmap", "value": "viridis"},
        {**key, "prop": "facecolor", "value": "red"},
        {**key, "prop": "label", "value": "new"},
    ]
    result = _build(man, [*ALL, key, *residual])
    assert result.written == len(ALL) + 1
    assert result.residual == residual
    assert b"_at(_ax(fig, 1).collections, 2)" in result.data
    for v in (0, -1, float("nan"), [0.25, 0.75], True):
        item = {**key, "value": v}
        assert _build(man, [item]).residual == [item]


def test_projected_tick_styles_keep_unreliable_properties_for_replay():
    man = copy.deepcopy(MAN)
    man["elements"][0]["role"] = "axes3d"
    z = "axes_0.zticks"
    widths = [{"gid": f"axes_0.{axis}ticks", "prop": "width", "value": 0.56} for axis in "xyz"]
    not_z = {"gid": "axes_1.zticks", "prop": "fontsize", "value": 9.0}
    unsupported = [
        *widths,
        not_z,
        {"gid": z, "prop": "major_step", "value": 0.5},
        {"gid": z, "prop": "visible", "value": False},
        {"gid": z, "prop": "fontfamily", "value": "serif"},
    ]
    edits = [
        {"gid": z, "prop": "fontsize", "value": 12.0},
        {"gid": z, "prop": "length", "value": 2.5},
        {"gid": z, "prop": "color", "value": "#125566"},
    ]
    adjusted = _build(man, [*unsupported, *edits, *ALL])
    assert adjusted.written == len(ALL) + len(edits)
    assert adjusted.residual == unsupported
    assert b"_axinfo" not in adjusted.data


def test_projected_width_needs_the_matching_live_axis_and_the_whole_layout():
    man = copy.deepcopy(MAN)
    man["elements"][0]["role"] = "axes3d"
    gid = "axes_0.zticks"
    width = {"gid": gid, "prop": "width", "value": 0.561}
    man["script_layout"]["projected_widths"] = {gid: 0.561}
    result = _build(man, [width, *ALL])
    assert result.written == len(ALL) + 1 and not result.residual
    assert b"_axinfo" not in result.data
    assert b"_projected_width(" in result.data
    assert _build(man, [width]).residual == [width]
    for value in [float("nan"), 0.62, -1, True, 0]:
        patch = {**width, "value": value}
        assert _build(man, [patch, *ALL]).residual == [patch]
    man["script_layout"]["projected_widths"] = [gid]
    assert _build(man, [width, *ALL]).residual == [width]
    man["script_layout"]["projected_widths"] = {gid: True}
    one = {**width, "value": 1}
    assert _build(man, [one, *ALL]).residual == [one]


@real_worker
def test_projected_width_follows_new_ticks_and_a_second_edit_without_replacing_user_effects(
    tmp_path,
):
    man = copy.deepcopy(MAN)
    man["elements"][0]["role"] = "axes3d"
    man["script_layout"]["projected_widths"] = {"axes_0.xticks": 0.51, "axes_0.zticks": 1.72}
    source = b"""\
import matplotlib.pyplot as plt
from matplotlib import patheffects
fig = plt.figure(figsize=(5, 2))
ax = fig.add_subplot(1, 2, 1, projection='3d')
other = fig.add_subplot(1, 2, 2)
ax.set_xticks([0, 1])
ax.set_zticks([0, 1])
ax.view_init(elev=25, azim=37)
fig.savefig("sheet.pdf")
assert ax.elev == 25 and ax.azim == 37
ax.tick_params(axis='x', which='major', width=1.33)
ax.view_init(elev=15, azim=55)
ax.set_xticks([0, 0.25, 0.5, 0.75, 1])
fig.savefig("sheet.pdf")
assert ax.elev == 15 and ax.azim == 55
"""
    widths = [
        {"gid": "axes_0.xticks", "prop": "width", "value": 0.51},
        {"gid": "axes_0.zticks", "prop": "width", "value": 1.72},
    ]
    result = _build(man, [*widths, SIZE, LEFT, RIGHT], source=source, dpi=300)
    assert result.written == 5

    def run(data):
        (tmp_path / "width.py").write_bytes(data)
        return subprocess.run(
            [WORKER_PY, "width.py"],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        )

    run(result.data)
    with pymupdf.open(tmp_path / "sheet.pdf") as doc:
        lines = [round(item["width"], 3) for item in doc[0].get_drawings() if item["type"] == "s"]
        assert lines.count(1.33) == 5 and lines.count(1.72) == 2

    # 交付后又手动加了描边，导出块必须让它继续生效。
    custom = result.data.replace(
        b"ax.view_init(elev=25, azim=37)",
        b"line = ax.xaxis.get_major_ticks()[0].tick1line\n"
        b"stroke = patheffects.Stroke(linewidth=3.3)\n"
        b"line.set_path_effects([stroke])\nax.view_init(elev=25, azim=37)",
    )
    rerun = run(custom + b"\nassert line.get_path_effects() == [stroke]\n")
    assert b"adjustment skipped" in rerun.stderr


@real_worker
@pytest.mark.parametrize("pdf_dpi, explicit", [(None, None), (240, None), (240, 144)])
def test_print_options_are_scoped_to_the_matching_pdf(tmp_path, pdf_dpi, explicit):
    # 同一脚本保存另一个 PDF、同一 stem 再存一张 PNG。原脚本指定的 dpi 胜过配套 PDF 的默认值。
    src = b"""\
import json
import matplotlib.pyplot as plt

plt.rcParams.update({"pdf.fonttype": 3, "savefig.dpi": 80})
fig, (a, b) = plt.subplots(1, 2)
a.imshow([[1, 2], [3, 4]], aspect="auto")
a.set_title("Raw")
fig.savefig("sheet.pdf", **OPTIONS)
fig.savefig("sheet.png")
other, ax = plt.subplots(figsize=(3, 2))
ax.set_title("Control")
other.savefig("control.pdf")
print(json.dumps([plt.rcParams["pdf.fonttype"], plt.rcParams["savefig.dpi"]]))
"""
    src = src.replace(b"OPTIONS", repr({"dpi": explicit} if explicit else {}).encode())
    edited = _build(MAN, dpi=pdf_dpi, source=src)
    assert edited.written == 4
    script = tmp_path / "sheet_edited.py"
    script.write_bytes(edited.data)
    proc = subprocess.run(
        [WORKER_PY, script.name],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    assert json.loads(proc.stdout) == [3, 80]
    with (
        pymupdf.open(tmp_path / "sheet.pdf") as target,
        pymupdf.open(tmp_path / "control.pdf") as control,
    ):
        assert {f[2] for f in control[0].get_fonts()} == {"Type3"}
        # 字体嵌入方式保持脚本自己的设置：改成 TrueType 会让 CFF 中文字体在部分阅读器里空白。
        assert {f[2] for f in target[0].get_fonts()} == {"Type3"}
        (image,) = target[0].get_images()
        assert abs(image[2] - 3 * 0.34 * (explicit or pdf_dpi or 80)) <= 2
        assert "Amplitude" in target[0].get_text() and "Control" in control[0].get_text()
    png = pymupdf.Pixmap(str(tmp_path / "sheet.png"))
    assert (png.width, png.height) == (240, 160)


@real_worker
@pytest.mark.parametrize("source", [(0.0, 0.0, 4.0, 3.0), None], ids=["explicit", "tight"])
def test_only_the_box_that_defined_the_page_is_replaced(tmp_path, source):
    # 同一张图另存一张只裁左下角的图：那是脚本自己的意图，不能换成整页的框。
    full = "Bbox.from_extents(0, 0, 4, 3)" if source else '"tight"'
    src = f"""\
import matplotlib.pyplot as plt
from matplotlib.transforms import Bbox
fig, ax = plt.subplots(figsize=(4, 3))
ax.set_title("Raw")
fig.savefig("sheet.pdf", bbox_inches={full})
fig.savefig("sheet.png", dpi=100, bbox_inches=Bbox.from_extents(0, 0, 2, 1.5))
""".encode()
    man = {
        "elements": [{"gid": "axes_0.title", "role": "title"}],
        "frame": {"active": True, "savefig_in": [0, 0, 5, 3]},
    }
    result = scriptadjust.build(src, "sheet", [TITLE], man, version="test", crop_source=source)
    (tmp_path / "crop.py").write_bytes(result.data)
    subprocess.run(
        [WORKER_PY, "crop.py"],
        cwd=tmp_path,
        check=True,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )
    png = pymupdf.Pixmap(str(tmp_path / "sheet.png"))
    assert (png.width, png.height) == (200, 150)
    with pymupdf.open(tmp_path / "sheet.pdf") as doc:
        assert [round(v) for v in doc[0].rect[2:]] == [360, 216]
