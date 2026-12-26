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


def test_exported_layout_runtime_uses_public_matplotlib_methods():
    data = _build(MAN, dpi=150).data
    private = {
        node.attr
        for node in ast.walk(ast.parse(data))
        if isinstance(node, ast.Attribute)
        and node.attr.startswith("_")
        and not node.attr.startswith("_tavotto_")
        and not node.attr.startswith("__")
    }
    assert not private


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
        text=True,
    )
    assert json.loads(proc.stdout) == [3, 80]
    with (
        pymupdf.open(tmp_path / "sheet.pdf") as target,
        pymupdf.open(tmp_path / "control.pdf") as control,
    ):
        assert {f[2] for f in control[0].get_fonts()} == {"Type3"}
        assert {f[2] for f in target[0].get_fonts()} == ({"Type0"} if pdf_dpi else {"Type3"})
        (image,) = target[0].get_images()
        assert abs(image[2] - 3 * 0.34 * (explicit or pdf_dpi or 80)) <= 2
        assert "Amplitude" in target[0].get_text() and "Control" in control[0].get_text()
    png = pymupdf.Pixmap(str(tmp_path / "sheet.png"))
    assert (png.width, png.height) == (240, 160)
