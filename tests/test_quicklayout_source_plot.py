"""原始绘图区只取决于脚本：首次点击（缩图后自动布局重排过）与再点一次取到同一份。"""

from __future__ import annotations

from tavotto.engine import quicklayout as q

SCRIPT = [0.1, 0.62, 0.25, 0.32]  # 脚本尺寸下的轴位置（图幅分数，Y 向上）
RELAID = [0.085, 0.63, 0.238, 0.29]  # 缩图后 constrained 布局重排出来的位置


def _field(prop, value, original=None):
    out = {"prop": prop, "value": value}
    return out if original is None else {**out, "value_original": original}


def _manifest(size, position, *, original=None, size_original=None):
    x, y, w, h = position
    return {
        "size_mm": size,
        "elements": [
            {
                "gid": "figure",
                "role": "figure",
                "editable": [_field("size_mm", size, size_original)],
            },
            {
                "gid": "axes_0",
                "role": "axes",
                "bbox": [x, 1 - y - h, w, h],
                "editable": [
                    _field("position", position, original),
                    _field("fontsize", 10),
                ],
            },
        ],
    }


def _panel(base, manifest, pristine):
    p = q.Panel(key="k", rel_id="k", base=base, box=[0, 0, 80, 40], render=None)
    p.manifest, p.pristine, p.size_mm = manifest, pristine, list(manifest["size_mm"])
    return p


def test_the_source_plot_does_not_depend_on_the_current_overrides():
    pristine = _manifest([177.8, 101.6], SCRIPT)
    first = _panel([], _manifest([124.46, 71.12], RELAID), pristine)
    size = {"gid": "figure", "prop": "size_mm", "value": [90, 52]}
    again = _manifest([90, 52], RELAID, original=SCRIPT, size_original=[177.8, 101.6])
    repeat = _panel([size], again, again)
    assert q._source_plot(first, 89) == q._source_plot(repeat, 89)
    assert q._source_boxes(first, 89) == q._source_boxes(repeat, 89)
