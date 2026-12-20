"""Measure actual FontManager calls inside the worker interpreter. No timing thresholds."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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


def legend_layout(source_format):
    """Observe actual scratch draws without intercepting the SVG or figure canvas."""
    from contextlib import nullcontext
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
    state = manifest.FigState(fig)
    state.source_format = source_format
    state.elements.append({"role": "legend", "artist": legend})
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


def title_metrics():
    """Compare actual PDF origins with the hint and observe cache ownership."""
    from matplotlib.backends.backend_pdf import RendererPdf
    from matplotlib.figure import Figure

    fig = Figure(figsize=(5, 3))
    title = fig.subplots().set_title(
        "A line", fontsize=9, fontfamily=["DejaVu Sans", "DejaVu Serif"]
    )
    state = manifest.FigState(fig)
    state.source_format = "pdf"
    facts = {}

    def proof():
        return manifest.pdf_title_offsets(state, title, 28)

    def verify():
        before = title.get_fontproperties()
        copy = before.copy()
        sample = proof()
        assert before == copy and sample
        renderer = RendererPdf(None, 72, 1, 1)
        text = title.get_text()

        def measure(size):
            prop = copy.copy()
            prop.set_size(size)
            return renderer.get_text_width_height_descent(text, prop, False)[0]

        width = measure(before.get_size())
        for size in (9, 10.2, 12.25, 13.4, 18):
            expected = (width * (size / before.get_size()) - measure(size)) / 2
            assert abs(sample[str(round(size * 100))] - expected) < 1e-9
        assert "1357" not in sample
        return state.title_metrics

    first = verify()
    before = manager._findfont_cached.cache_info().misses
    for size in (9.1, 9.3, 9.8, 10.1):
        title.set_fontsize(size)
        assert proof()
    facts["rescans"] = manager._findfont_cached.cache_info().misses - before
    facts["reused"] = first is state.title_metrics
    title.set_fontsize(11.73)
    assert verify() is first
    title.set_text("A different line")
    changed = verify()
    title.set_fontfamily(["DejaVu Serif", "DejaVu Sans"])
    reordered = verify()
    with mpl.rc_context({"text.kerning_factor": 3}):
        kern = verify()
    facts["fresh"] = first is not changed and changed is not reordered and reordered is not kern
    with patch.object(manager, "score_size", lambda a, b: 0):
        facts["custom"] = proof() is None
    with mpl.rc_context({"pdf.use14corefonts": True}):
        facts["afm"] = proof() is None
    faces = [*manager.ttflist, fm.FontEntry(fname="unknown", name="fixed", size="13")]
    with patch.object(manager, "ttflist", faces):
        facts["fixed"] = proof() is None
    return facts


def size_resolution():
    """Count actual searches on two scalable faces, then make size matter."""
    from unittest.mock import patch

    first = fm.findfont(fm.FontProperties(family=["DejaVu Sans"]))
    second = fm.findfont(fm.FontProperties(family=["DejaVu Serif"]))
    faces = [
        fm.FontEntry(fname=first, name="ProbeOne", size="scalable"),
        fm.FontEntry(fname=second, name="ProbeTwo", size="scalable"),
    ]
    prop = fm.FontProperties(family=["ProbeOne", "ProbeTwo"], size=11.5)
    cache = manager._findfont_cached
    resolve = manager._find_fonts_by_props
    facts = {}
    try:
        with patch.object(manager, "ttflist", faces), mpl.rc_context({"font.size": 10}):
            cache.cache_clear()
            with manifest.preview_font_paths():
                initial = manager._find_fonts_by_props(prop)
            prop.set_size(23.5)
            before = cache.cache_info().misses
            with manifest.preview_font_paths():
                edited = manager._find_fonts_by_props(prop)
            facts["rescans"] = cache.cache_info().misses - before
            facts["same"] = initial == edited == resolve(prop) == [first, second]
            facts["size"] = prop.get_size()
            # A callback can install its own scorer even on an all-scalable list.
            observed = []
            original = manager.score_size

            def score(size, face_size):
                observed.append(size)
                return original(size, face_size)

            cache.cache_clear()
            with patch.object(manager, "score_size", score), manifest.preview_font_paths():
                manager._find_fonts_by_props(prop)
            facts["scores"] = sorted(set(observed))

            # Register fixed sizes where the selected file actually changes.
            faces[0] = fm.FontEntry(fname=first, name="ProbeOne", size="10")
            faces.append(fm.FontEntry(fname=second, name="ProbeOne", size="23.5"))
            cache.cache_clear()
            with manifest.preview_font_paths():
                edited = manager._find_fonts_by_props(prop)
                prop.set_size(10)
                small = manager._find_fonts_by_props(prop)
            facts["fixed"] = edited == [second, second] and small == [first, second]
    finally:
        cache.cache_clear()
    return facts


def primary_only():
    """Count real face lookups, including cache hits that stat a file."""
    family = ["DejaVu Sans", "DejaVu Serif", "DejaVu Sans Mono"]
    paths = manifest._resolved_font_paths(family)
    visited = []

    def trace(frame, event, arg):
        if event == "call" and frame.f_code is manifest._ft_font.__code__:
            visited.append((frame.f_locals["path"], frame.f_locals["face_index"]))

    previous = sys.getprofile()
    sys.setprofile(trace)
    try:
        names = manifest.font_faces("Rate", family, None)
        scan = manifest._glyph_scan("Rate", family)
        sources = manifest.face_sources("Rate", family)
    finally:
        sys.setprofile(previous)
    return {
        "candidates": len(set(paths)),
        "primary": visited.count(paths[0]),
        "other": sum(pair != paths[0] for pair in visited),
        "names": names,
        "scan": scan,
        "source": sources["face_src"]["family"],
        "cjk": "cjk_src" in sources,
    }


def fallback_order():
    """An unreadable first face, then two faces in a collection used out of order."""
    paths = [("bad.ttf", 0), ("main.ttf", 0), ("other.ttc", 1), ("other.ttc", 2)]

    def face(name, chars):
        return SimpleNamespace(family_name=name, get_char_index=lambda cp: int(chr(cp) in chars))

    faces = [None, face("Latin", "R"), face("A", "甲"), face("B", "乙")]
    by_path = dict(zip(paths, faces))
    with (
        patch.object(manifest, "_resolved_font_paths", return_value=paths),
        patch.object(manifest, "_ft_font", lambda path, index: by_path[path, index]),
        patch.object(manifest, "_face_source", lambda path, index, ft: [ft.family_name, index]),
    ):
        return {
            "name": manifest.font_faces("R", [], None),
            "scan": manifest._glyph_scan("R乙甲丙", []),
            "sources": manifest.face_sources("R乙甲丙", []),
        }


def initial_scores():
    """Count executions of Matplotlib's scorers. Exercise the real resolver as well."""
    cls = fm.FontManager
    originals = (cls.score_weight, cls.score_stretch)
    codes = tuple(f.__code__ for f in originals)

    def measure_scores(scorers=None):
        weight, stretch = scorers or (manager.score_weight, manager.score_stretch)
        count = [0, 0]

        def profile(frame, event, arg):
            if event == "call" and frame.f_code in codes:
                count[codes.index(frame.f_code)] += 1

        prev = sys.getprofile()
        sys.setprofile(profile)
        try:
            for _ in range(9):
                weight("normal", 400)
                stretch("normal", "condensed")
        finally:
            sys.setprofile(prev)
        return count

    def resolve():
        manager._findfont_cached.cache_clear()
        return [
            (str(path), getattr(path, "face_index", 0))
            for family in ["DejaVu Sans", "DejaVu Serif", "sans-serif"]
            for weight in ["normal", "bold", 500]
            for stretch in ["normal", "condensed"]
            for path in [
                manager.findfont(fm.FontProperties(family=[family], weight=weight, stretch=stretch))
            ]
        ]

    expected = resolve()
    before = dict(vars(manager))
    result = {"plain": measure_scores()}
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with manifest.initial_font_scores():
                result["first"] = measure_scores()
                result["other"] = pool.submit(measure_scores).result(timeout=5)
                result["same"] = resolve() == expected
                result["no_instance_fields"] = vars(manager) == before
                retained = manager.score_weight, manager.score_stretch
                saved = manager.score_stretch
                with (
                    patch.dict(fm.stretch_dict, {"normal": 100, "condensed": 600}),
                    patch.dict(fm.weight_dict, {"normal": 900}),
                ):
                    result["updated"] = saved("normal", "condensed") == originals[1](
                        manager, "normal", "condensed"
                    ) and manager.score_weight("normal", 400) == originals[0](
                        manager, "normal", 400
                    )
                assert manager.score_weight(weight1="normal", weight2=500) == originals[0](
                    manager, "normal", 500
                )

                class UnhashableName(str):
                    __hash__ = None

                # The original can compare two identical names without consulting a table.
                result["custom"] = manager.score_weight(
                    UnhashableName("normal"), "normal"
                ) == originals[0](manager, UnhashableName("normal"), "normal")
                raise RuntimeError("stop after scoring")
        except RuntimeError as exc:
            if str(exc) != "stop after scoring":
                raise
    result["restored"] = originals == (cls.score_weight, cls.score_stretch)
    result["after"] = measure_scores()
    result["retained"] = measure_scores(retained)
    with patch.object(cls, "score_weight", return_value=0.81) as custom:
        with manifest.initial_font_scores():
            manager.score_weight("normal", 400)
            manager.score_weight("normal", 400)
        result["calls"] = custom.call_count
    try:
        with manifest.initial_font_scores():
            result["again"] = measure_scores()
            cls.score_stretch = lambda *args: 0.2
        result["kept"] = manager.score_stretch("normal", "normal") == 0.2
    finally:
        cls.score_stretch = originals[1]
    return result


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
    facts["initial_scores"] = initial_scores()
    facts["legend"] = {fmt: legend_layout(fmt) for fmt in ("svg", "pdf")}
    facts["title"] = title_metrics()
    facts["resolution"] = size_resolution()
    facts["primary_only"] = primary_only()
    facts["fallback"] = fallback_order()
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
