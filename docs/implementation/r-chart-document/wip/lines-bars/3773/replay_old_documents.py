"""Read-only recovery tests on real documents persisted before the R3 changes."""
from pathlib import Path
import json

import pytest

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import _colors, _ok, _renderer as _renderer
from tests.test_chartdoc_r_multilayer import _run_copy


root = Path(__file__).parent
fixtures = root / "legacy/fixed"
classic = root / "legacy/classic"


def render(document, out):
    _ok(chartdoc.render(document, out))
    return out.read_bytes()


@pytest.mark.parametrize("style", ["negative", "fixed", "classic"])
def test_documents_saved_before_r3_still_open_edit_repaint_and_reopen(tmp_path, style):
    if style == "classic":
        old_edited = next(
            p
            for p in sorted(classic.glob("popen-gw*/test_a_bar_or_group_edit_looks[0-9]/e.json"))
            if (p.parent / "copy.R").is_file()
            and ".bar_" not in json.loads(p.read_bytes())["overrides"][0]["gid"]
        )
        old_source = old_edited.parent / "d.json"
    else:
        suffix = "0" if style == "negative" else "1"
        folder = fixtures / ("test_fixed_fill_changes_the_se" + suffix)
        old_source, old_edited = folder / "a.json", folder / "b.json"
    original = Path(json.loads(old_edited.read_bytes())["source"]["path"])
    protected = {p: p.read_bytes() for p in (old_source, old_edited, original)}
    old_view = render(old_source, tmp_path / "opened.svg")
    edited = render(old_edited, tmp_path / "edited.svg")
    assert old_view != edited
    expected = old_edited
    condition = ""
    if style == "fixed":
        expected = tmp_path / "new.json"
        edit = dict(object="axes_0.barseries_0.bar_1", prop="facecolor", value="#8C5277")
        changed = _ok(chartdoc.edit(old_edited, [edit], expected))
        assert chartdoc.copy_status(changed["copy"]["seq"], wait=120)["state"] == "ok"
        preview = render(expected, tmp_path / "current.svg")
        assert preview != edited
    else:
        preview = edited
    if style != "classic":
        middle = "#8C5277" if style == "fixed" else "#34785B"
        condition = (
            "d <- ggplot_build(printed[[1]])$data[[1]]\n"
            f'stopifnot(identical(d$fill,c("#B73729","{middle}","#34785B")))'
        )
    copy = tmp_path / "copy.R"
    saved = _ok(chartdoc.write_copy(expected, copy))
    assert all(r["writable"] for r in saved["records"])
    if style == "classic":
        assert copy.read_bytes() == (old_edited.parent / "copy.R").read_bytes()
    drawn = _run_copy(tmp_path, copy, condition)
    reopened = tmp_path / "reopened.json"
    _ok(chartdoc.open_source(copy, reopened))
    after = render(reopened, tmp_path / "reopened.svg")
    assert not chartdoc_r.picture_differs(drawn, preview)
    assert not chartdoc_r.picture_differs(drawn, after)
    assert _colors(expected) == _colors(reopened)
    assert all(p.read_bytes() == content for p, content in protected.items())
