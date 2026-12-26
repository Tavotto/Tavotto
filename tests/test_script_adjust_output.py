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
        text=True,
        check=True,
    )
    assert json.loads(out.stdout) == ["Changed", "#123456", "Control", "black"]
    assert {p.name for p in tmp_path.glob("*.pdf")} == {"latest.pdf", "control.pdf"}
