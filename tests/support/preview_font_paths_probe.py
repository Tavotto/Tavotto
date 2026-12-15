"""Measure actual FontManager calls inside the worker interpreter. No timing thresholds."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/tavotto/engine"))

import matplotlib as mpl  # noqa: E402

mpl.use("Agg")

from matplotlib import font_manager as fm  # noqa: E402

import manifest  # noqa: E402

manager = fm.fontManager
calls = fm.FontManager.findfont.__code__


def measure(prop, *args):
    count = 0

    def profile(frame, event, arg):
        nonlocal count
        if event == "call" and frame.f_code is calls:
            count += 1

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        paths = manager._find_fonts_by_props(prop, *args)
    finally:
        sys.setprofile(previous)
    return count, paths


def legend_layout():
    """Observe actual scratch draws without intercepting the SVG or figure canvas."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(3, 2), dpi=96)
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.plot([1, 2], label=r"$x^2$")
    legend = ax.legend()
    fig.canvas.draw()
    legend.set_visible(False)
    state = SimpleNamespace(elements=[{"role": "legend", "artist": legend}])
    label = legend.get_texts()[0]
    calls = []
    original = RendererAgg.draw_text

    def observe(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    def measure():
        calls.clear()
        # Perturb the old offset. A skipped layout must not pass.
        legend.set_bbox_to_anchor((0.25, 0.5))
        manifest._layout_legends_for_measure(state, fig)
        before = label.get_window_extent().bounds
        legend.set_bbox_to_anchor((0.75, 0.7))
        manifest._layout_legends_for_measure(state, fig)
        after = label.get_window_extent().bounds
        return len(calls), before, after

    with patch.object(RendererAgg, "draw_text", observe):
        with patch.object(RendererAgg, "_draw_disabled", lambda self: nullcontext()):
            control = measure()
        actual = measure()
    return {
        "control": control[0],
        "painted": actual[0],
        "moved": control[1] != control[2],
        "same": control[1:] == actual[1:],
    }


def main():
    original = fm.FontManager._find_fonts_by_props
    family = ["sans-serif", "DejaVu Serif"]
    prop = fm.FontProperties(family=family)
    mpl.rcParams["font.sans-serif"] = ["DejaVu Sans"]
    facts = {}
    facts["control"], expected = measure(prop)
    try:
        with manifest.preview_font_paths():
            retained = manager._find_fonts_by_props
            facts["first"], returned = measure(prop)
            returned.clear()
            facts["repeat"], again = measure(prop.copy())
            facts["same"] = [str(x) for x in again] == [str(x) for x in expected]
            facts["faces"] = [getattr(x, "face_index", 0) for x in again]
            facts["control_faces"] = [getattr(x, "face_index", 0) for x in expected]
            with ThreadPoolExecutor(max_workers=1) as executor:
                facts["other_thread"], _ = executor.submit(measure, prop).result()
            facts["explicit"], _ = measure(prop, "ttf")
            locked = fm.FontProperties(fname=str(expected[0]), family=family)
            measure(locked)
            facts["locked"], _ = measure(locked)
            missing = fm.FontProperties(family=[*family, "nonexistent-font-a40b"])
            measure(missing)
            facts["missing"], _ = measure(missing)
            # Same mutable properties, changed in place.
            for field, value in [
                ("size", 17.5),
                ("weight", "bold"),
                ("variant", "small-caps"),
                ("style", "italic"),
                ("stretch", "expanded"),
                ("math_fontfamily", "cm"),
                ("family", family[::-1]),
            ]:
                getattr(prop, "set_" + field)(value)
                facts[field], actual = measure(prop)
                facts[field + "_same"] = actual == original(manager, prop)
            mpl.rcParams["font.sans-serif"][:] = ["DejaVu Sans Mono"]
            facts["alias"], changed = measure(prop)
            facts["resolved_alias"] = (
                changed == original(manager, prop) and changed[-1] != expected[0]
            )
            facts["after_alias"], _ = measure(prop)
            manager.addfont(str(expected[0]))
            facts["registered"], _ = measure(prop)
            raise InterruptedError
    except InterruptedError:
        pass
    facts["restored"] = fm.FontManager._find_fonts_by_props is original
    facts["outside"], _ = measure(prop)
    with manifest.preview_font_paths():
        facts["next_frame"], _ = measure(prop)
        facts["next_hit"], _ = measure(prop)
    facts["retained"] = retained(prop) == original(manager, prop)
    facts["legend"] = legend_layout()
    try:
        with manifest.preview_font_paths():
            del fm.FontManager._find_fonts_by_props
        facts["callback_kept"] = not hasattr(fm.FontManager, "_find_fonts_by_props")
    except AttributeError:
        facts["callback_kept"] = False
    finally:
        fm.FontManager._find_fonts_by_props = original
    with manifest.preview_font_paths():
        measure(prop)
        facts["hit_after_callback"], _ = measure(prop)
    print(json.dumps(facts))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
