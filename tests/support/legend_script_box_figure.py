"""脚本建完图例再改它的三种写法（`test_legend_script_box.py` 与写回用例共用）。"""

SCRIPT_NAME = "fig_legend_script_box.py"
STEM = "Leg"
ENTRY = "attributes"

LIBRARY = """\
import matplotlib.pyplot as plt
from matplotlib.patches import Patch


def _fig(fontsize=8.2):
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    ax.bar([0], [1], label="First group\\n(n = 3)")
    ax.bar([1], [2], label="Second group\\n(n = 4)")
    handles, labels = ax.get_legend_handles_labels()
    handles.append(Patch(facecolor="0.5", edgecolor="k"))
    labels.append("Proxy")
    leg = ax.legend(handles, labels, loc="upper left", fontsize=fontsize, title="Two\\nlines")
    return fig, leg


def spacing(fontsize=8.2):
    fig, leg = _fig(fontsize)
    for t in [*leg.get_texts(), leg.get_title()]:
        t.set_linespacing(0.9)
    fig.savefig("Leg.pdf")


def spacing_native():
    spacing(fontsize=6)


def attributes():
    fig, leg = _fig()
    leg.borderpad, leg.labelspacing, leg.handlelength = 0.2, 0.3, 1.2
    fig.savefig("Leg.pdf")


def sizes():
    fig, leg = _fig()
    leg._fontsize = 5.0
    for t in leg.get_texts():
        t.set_fontsize(4.5)
    fig.savefig("Leg.pdf")
"""
