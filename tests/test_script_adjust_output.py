"""导出改过的 .py 时，图片名来自脚本名，还是一份固定的约定（ADR 0171）？"""

from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path

import pytest

from support.scriptadjust_harness import WORKER_PY, real_worker
from tavotto.engine import scriptadjust

MANIFEST = {"elements": [{"gid": "axes_0.title", "role": "title", "editable": []}]}
EDIT = {"gid": "axes_0.title", "prop": "text", "value": "Changed"}
SOURCE = """\
from pathlib import Path
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
ax.set_title("Raw")
"""


def _build(src, stem="example", *, original="example", manifest=MANIFEST):
    return scriptadjust.build(
        src.encode(), stem, [EDIT], manifest, version="test", source_stem=original
    ).data


def _registration(data, run_name):
    # 只取块最外层传给 _install 的两张表。判的是重命名后实际注册的键，不是某段代码有没有出现。
    body = next(
        node.body
        for node in ast.parse(data).body
        if isinstance(node, ast.FunctionDef) and node.name == "_tavotto_adjust"
    )
    captured = []
    ns = {"__file__": run_name}
    for stmt in body:
        if isinstance(stmt, ast.Import | ast.ImportFrom | ast.ClassDef):
            continue
        if isinstance(stmt, ast.FunctionDef) and stmt.name in {"_install", "_stem", "_watch_show"}:
            continue
        ns["_watch_show"] = lambda *_: None
        ns["_install"] = lambda table, _ordinal, frames: captured.append((set(table), set(frames)))
        ns["_stem"] = lambda name: Path(name).stem
        exec(compile(ast.Module(body=[stmt], type_ignores=[]), "edited.py", "exec"), ns)
    return captured[0]


@pytest.mark.parametrize(
    "source",
    [
        'fig.savefig(Path(__file__).with_suffix(".pdf"))',
        'fig.savefig(fname=Path(__file__).resolve().with_suffix(".svg"))',
        'plt.savefig(Path(__file__).stem + ".pdf")',
        'fig.savefig(f"{Path(__file__).stem}.png")',
        'import pathlib as p\nfig.savefig(p.Path(__file__).with_suffix(".pdf"))',
        'from pathlib import Path as P\nfig.savefig(P(__file__).with_suffix(".pdf"))',
        'out = Path(__file__).with_suffix(".pdf")\nfig.savefig(out)',
        'source = Path(__file__)\nout: Path = source.resolve().with_suffix(".pdf")\nplt.savefig(out)',
        'label = Path(__file__).stem\nout = f"{label}.pdf"\nfig.savefig(fname=out)',
        'target = Path(__file__).with_suffix(".pdf")\nfig.savefig(str(target))',
        'def main():\n    dest = Path(__file__).with_suffix(".pdf")\n    fig.savefig(dest)',
        'dest = Path(__file__).with_suffix(".pdf")\ndef save():\n    fig.savefig(dest)',
        'folder = Path(__file__).parent\nfig.savefig(folder / f"{Path(__file__).stem}.pdf")',
        'import os\nfig.savefig(os.path.splitext(os.path.basename(__file__))[0] + ".pdf")',
        'import os as host\nout = host.path.splitext(__file__)[0] + ".pdf"\nfig.savefig(out)',
        'from os import path as p\nfile = p.abspath(__file__)\nname = p.splitext(file)[0]\nfig.savefig(f"{name}.pdf")',
        'from os.path import splitext\nname = splitext(__file__)[0]\nfig.savefig(name + ".eps")',
        'import os.path as p\nfig.savefig(p.splitext(p.basename(__file__))[0] + ".svg")',
        'fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig(Path(__file__).with_suffix(".svg"))',
    ],
)
def test_save_and_crop_use_the_same_runtime_stem(source):
    manifest = {**MANIFEST, "frame": {"active": True, "savefig_in": [0.1, 0.2, 3.1, 2.2]}}
    data = _build(SOURCE + source + "\n", manifest=manifest)
    assert _registration(data, "figures/图.1.py") == ({"图.1"}, {"图.1"})
    assert _registration(data, "example.py") == ({"example"}, {"example"})


@pytest.mark.parametrize(
    "source",
    [
        'print(__file__)\nfig.savefig("example.pdf")',
        'fig.savefig(Path(__file__).parent / "example.pdf")',
        'fig.savefig(Path("example.py").with_suffix(".pdf"))',
        'fig.savefig(Path(__file__).with_name("example.pdf"))',
        'fig.savefig(f"{Path(__file__).stem}_summary.pdf")',
        'fig.savefig(Path(__file__).with_suffix(".result.pdf"))',
        'fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig("example.svg")',
        'fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig(other)',
        'fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig(**options)',
        'Path = other\nfig.savefig(Path(__file__).with_suffix(".pdf"))',
        '__file__ = "example.py"\nfig.savefig(Path(__file__).with_suffix(".pdf"))',
        'def export(Path):\n    fig.savefig(Path(__file__).with_suffix(".pdf"))',
        'out = Path(__file__).with_suffix(".pdf")\nout = "example.pdf"\nfig.savefig(out)',
        'out = Path(__file__).with_suffix(".pdf")\nfor out in paths:\n    fig.savefig(out)',
        'out = Path(__file__).with_suffix(".pdf")\ndef plot(out):\n    fig.savefig(out)',
        'out = Path(__file__).with_suffix(".pdf")\nfig.savefig(out.with_name("example.pdf"))',
        'out = Path(__file__).with_suffix(".pdf")\nfig.savefig(factory(out))',
        'out = Path(__file__).with_suffix(".pdf")\nstr = convert\nfig.savefig(str(out))',
        'def unrelated():\n    out = Path(__file__).with_suffix(".pdf")\nfig.savefig(out)',
        'class Config:\n    out = Path(__file__).with_suffix(".pdf")\nfig.savefig(out)',
        'def one():\n    out = Path(__file__).with_suffix(".pdf")\ndef another():\n    fig.savefig(out)',
        'import os\nfig.savefig(os.path.splitext("example.py")[0] + ".pdf")',
        'import os\nfig.savefig(os.path.splitext(__file__)[1] + ".pdf")',
        'import os\nfig.savefig(os.path.splitext(os.path.dirname(__file__))[0] + ".pdf")',
        'import os\nos = replacement\nfig.savefig(os.path.splitext(__file__)[0] + ".pdf")',
        'from not_os import path\nfig.savefig(path.splitext(__file__)[0] + ".pdf")',
        'from os.path import splitext\nsplitext = f\nfig.savefig(splitext(__file__)[0] + ".pdf")',
        'from os import path as Path\nfig.savefig(Path(__file__).with_suffix(".pdf"))',
        "a = b\nb = a\nfig.savefig(b)",
        '# fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig("example.pdf")',
    ],
)
def test_literal_names_and_uncertain_expressions_do_not_register_an_alias(source):
    data = _build(SOURCE + source + "\n")
    assert _registration(data, "new.py") == ({"example"}, set())


def test_dynamic_name_only_applies_to_the_source_stem_and_never_to_show():
    src = SOURCE + 'fig.savefig(Path(__file__).with_suffix(".pdf"))\nplt.show()\n'
    data = _build(src, "other")
    assert _registration(data, "renamed.py") == ({"other"}, set())
    shown = scriptadjust.build(
        src.encode(),
        "example",
        [EDIT],
        MANIFEST,
        version="test",
        source_stem="example",
        shown_index=0,
    )
    assert _registration(shown.data, "renamed.py") == ({"example"}, set())


def test_renaming_to_a_fixed_control_output_cannot_give_it_the_other_figures_edits():
    source = (
        SOURCE
        + """
dest = Path(__file__).with_suffix(".pdf")
control = "comparison.pdf"
fig.savefig(dest)
different.savefig(control)
"""
    )
    data = _build(source)
    assert _registration(data, "later.py") == ({"later"}, set())
    assert "comparison" not in _registration(data, "comparison.py")[0]


def test_unrecognized_name_expressions_are_never_run_by_the_exporter(tmp_path):
    trace = tmp_path / "side-effect.txt"
    source = (
        SOURCE
        + f"""
dest = Path(__file__).with_suffix(".pdf")
fig.savefig(dest)
fig.savefig(Path({str(trace)!r}).write_text("ran"))
"""
    )
    data = _build(source)
    assert _registration(data, "renamed.py") == ({"example"}, set())
    assert not trace.exists()


@real_worker
def test_two_exports_still_target_the_right_figure_in_plain_python(tmp_path):
    src = (
        SOURCE
        + """
import json
other, bx = plt.subplots()
bx.set_title("Control")
other.savefig("control.pdf")
fig.savefig(Path(__file__).with_suffix(".pdf"))
print(json.dumps([ax.get_title(), ax.title.get_color(), bx.get_title(), bx.title.get_color()]))
"""
    )
    first = _build(src)
    second = scriptadjust.build(
        first,
        "example_edited",
        [{**EDIT, "prop": "color", "value": "#123456"}],
        MANIFEST,
        version="test",
        source_stem="example_edited",
    )
    (tmp_path / "latest.py").write_bytes(second.data)
    out = subprocess.run(
        [WORKER_PY, "latest.py"],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(out.stdout) == ["Changed", "#123456", "Control", "black"]
    assert {p.name for p in tmp_path.glob("*.pdf")} == {"latest.pdf", "control.pdf"}
