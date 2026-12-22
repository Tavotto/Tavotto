"""Native owner-thread export pairs leave the user's figure and rcParams intact."""

import hashlib
import json
import xml.etree.ElementTree as ET

import pymupdf

from support.bridgekit import write


def test_native_pair_is_state_neutral_and_keeps_script_font_policy(tmp_path, bridge_session):
    script = write(
        tmp_path / "paired.py",
        "import json\n"
        'import matplotlib\nmatplotlib.use("Agg")\n'
        "import matplotlib.pyplot as plt\n"
        'plt.rcParams["svg.fonttype"] = "none"\n'
        'with open("runs.txt", "a") as stream:\n    stream.write("run\\n")\n'
        "fig, ax = plt.subplots(figsize=(3, 2))\n"
        "ax.plot([0, 1], [0, 1])\n"
        'ax.set_title("Script title")\n'
        "plt.show()\n"
        'with open("after.json", "w") as stream:\n'
        '    json.dump({"title": ax.title.get_text(), "fonttype": plt.rcParams["svg.fonttype"]}, stream)\n',
    )
    with bridge_session(script, cwd=str(tmp_path)) as session:
        session.wait_event("barrier")
        stem = next(iter(session.ensure_built()["stems"]))
        manifest = session.override(stem, [])["manifest"]
        title = next(e["gid"] for e in manifest["elements"] if e.get("role") == "title")
        hot = [{"gid": title, "prop": "text", "value": "Hot title"}]
        session.override(stem, hot)
        before = session.render_png(stem, 400)
        # BridgeSession returns the raw worker response for render_png.
        from pathlib import Path

        png_before = Path(before["path"]).read_bytes()
        pdf, svg = tmp_path / "pair.pdf", tmp_path / "pair.svg"
        response = session.export(
            stem,
            [{"gid": title, "prop": "text", "value": "Export title"}],
            str(pdf),
            dpi=300,
            svg_path=str(svg),
        )
        assert response["svg"]["sha256"] == hashlib.sha256(svg.read_bytes()).hexdigest()
        assert not ET.fromstring(svg.read_bytes()).findall(".//{http://www.w3.org/2000/svg}text")
        with pymupdf.open(pdf) as doc:
            assert "Export title" in doc[0].get_text()
        assert Path(session.render_png(stem, 400)["path"]).read_bytes() == png_before
        assert (tmp_path / "runs.txt").read_text(encoding="utf-8") == "run\n"
        session.resume()
        session.wait_event("barrier")
        after = json.loads((tmp_path / "after.json").read_text(encoding="utf-8"))
        assert after == {"title": "Script title", "fonttype": "none"}


def test_late_pdf_save_changes_the_live_legend_at_the_next_barrier(tmp_path, bridge_session):
    """First show captures pyplot. Only the second show has a defining PDF."""
    script = write(
        tmp_path / "bound.py",
        r"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(4, 3))
ax.plot([1, 2], label=r"Rate $k=0.125\,\mathrm{min}^{-1}$")
ax.plot([2, 1], label=r"Blank $k=0.042\,\mathrm{min}^{-1}$")
ax.legend(loc="lower right", fontsize=8)
plt.show()
fig.savefig("bound.pdf")
plt.show()
""",
    )

    def origin(path):
        root = ET.parse(path).getroot()
        text = next(g for g in root.iter() if g.get("id") == "axes_0.legend.texts_0")
        return next(
            g.get("transform") for g in text.iter() if "translate" in g.get("transform", "")
        )

    with bridge_session(script, cwd=str(tmp_path)) as session:
        session.wait_event("barrier")
        (first,) = session.ensure_built()["descriptors"]
        assert first["capture_source"] == "pyplot"
        before = origin(session.svg_path("bound"))
        session.resume()
        session.wait_event("barrier")
        (second,) = session.ensure_built()["descriptors"]
        assert second["savefig_calls"][0]["format"] == "pdf"
        after = origin(session.svg_path("bound"))
        paired = tmp_path / "reference.svg"
        response = session.export(
            "bound", [], str(tmp_path / "reference.pdf"), svg_path=str(paired)
        )
        assert response["svg_pairing"] == "single_draw"
        assert before != after
        assert after == origin(paired)
        session.resume()
        session.wait_event("barrier")
        session.resume()
        session.wait_event("exit")


def test_table_inputs_restored_across_show_and_replaced_by_script(tmp_path, bridge_session):
    script = write(
        tmp_path / "small.py",
        r"""
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(2.25, 3.6))
table = ax.table(cellText=[["oxygen 13.42", "22.86"]], bbox=[0.05, 0.6, 0.77, 0.25])
cell = table[0, 0]

def inputs():
    return [cell.get_width(), cell.get_height(), cell.get_fontsize(), cell.get_text().get_text()]

values = [inputs()]
plt.show()
values.append(inputs())
table.auto_set_font_size(False)
table.set_fontsize(13)
cell.set_width(0.32)
cell.get_text().set_text("updated")
values.append(inputs())
plt.show()
values.append(inputs())
with open("inputs.json", "w") as stream:
    json.dump(values, stream)
""",
    )
    with bridge_session(script, cwd=str(tmp_path)) as session:
        session.wait_event("barrier")
        stem = next(iter(session.ensure_built()["stems"]))
        for i in (1, 2):
            size = [{"gid": "figure", "prop": "size_mm", "value": [152.4, 91.44]}]
            response = session.override(stem, size)
            assert not response["warnings"] and not response.get("unrestored")
            svg = tmp_path / f"table-{i}.svg"
            session.export(stem, size, str(svg), fmt="svg")
            assert ET.parse(svg).find(".//*[@id='axes_0.tables_0']") is not None
            session.resume()
            session.wait_event("barrier")
        before, first, updated, second = json.loads((tmp_path / "inputs.json").read_bytes())
        assert before[2:] == [10, "oxygen 13.42"] and updated[2:] == [13, "updated"]
        assert first == before and second == updated
        session.resume()
        session.wait_event("exit")
