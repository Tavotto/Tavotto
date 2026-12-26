"""脚本走到项目上一级时不用副本（ADR 0255 第四期）：判断本身。"""

from __future__ import annotations

import pytest

from tavotto.engine import outsidereach as reach

HEAD = "import os, sys\nfrom pathlib import Path\nimport os.path as osp\n"

OUT = {
    "parent-parent": "p = Path(__file__).resolve().parent.parent / 'data'",
    "two-steps": "HERE = Path(__file__).parent\nROOT = HERE.parent\nopen(ROOT / 'x')",
    "used-before-assigned": "def f():\n    return HERE.parent\nHERE = Path(__file__).parent",
    "parents-1": "p = Path(__file__).resolve().parents[1]",
    "parents-loop": "for p in Path(__file__).resolve().parents: print(p)",
    "dirname-twice": "p = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))",
    "join-dots": "p = osp.join(osp.dirname(__file__), '..', 'data')",
    "join-pardir": "p = osp.join(osp.dirname(__file__), os.pardir, 'data')",
    "relative": "open('../data/x.csv')",
    "backslash": "open('..\\\\data\\\\x.csv')",
    "through-a-folder": "open('sub/../../x.csv')",
    "f-string": "n = 1\nopen(f'../data/{n}.csv')",
    "chdir": "os.chdir(Path(__file__).parent.parent)\nopen('data/x.csv')",
    "chdir-dots": "os.chdir('..')",
    "cwd-parent": "p = Path.cwd().parent",
    "getcwd-dirname": "p = os.path.dirname(os.getcwd())",
    "path-dot-parent": "p = Path('.').resolve().parent",
    "attribute": "class C:\n    def __init__(self):\n        self.here = Path(__file__).parent\n"
    "    def up(self):\n        return self.here.parent",
    "argv0": "p = Path(sys.argv[0]).resolve().parent.parent",
    "import-path": "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))",
}
IN = {
    "beside": "HERE = Path(__file__).resolve().parent\nopen(HERE / 'data' / 'x.csv')",
    "make-its-folder": "out = Path(__file__).parent / 'out' / 'a.png'\nout.parent.mkdir(exist_ok=True)",
    "each-on-its-own": "a = Path(__file__).parent / 'a'\nb = Path(__file__).parent / 'b'",
    "down-and-back": "open('sub/../x.csv')",
    "unknown": "def f(p):\n    return p.parent.parent",
    "text": "print('wait..')\nt = 'a .. b'\ns = 'x..y'",
    "docstring": "'''see\n../notes\n'''",
}


@pytest.mark.parametrize("name", OUT)
def test_scripts_that_leave_the_project(tmp_path, name):
    (tmp_path / "s.py").write_text(HEAD + OUT[name] + "\n", encoding="utf-8")
    assert reach.leaves_project(tmp_path, "s.py")


@pytest.mark.parametrize("name", IN)
def test_scripts_that_stay(tmp_path, name):
    (tmp_path / "s.py").write_text(HEAD + IN[name] + "\n", encoding="utf-8")
    assert not reach.leaves_project(tmp_path, "s.py")


def test_depth_counts_from_the_project(tmp_path):
    """脚本在子文件夹里：上一级还在项目内，再上一级才出去。"""
    (tmp_path / "panels").mkdir()
    s = tmp_path / "panels" / "s.py"
    s.write_text(HEAD + "open('../data/x.csv')\np = Path(__file__).parent.parent\n", "utf-8")
    assert not reach.leaves_project(tmp_path, "panels/s.py")
    s.write_text(HEAD + "p = Path(__file__).parent.parent.parent\n", "utf-8")
    assert reach.leaves_project(tmp_path, "panels/s.py")


def test_an_imported_module_counts_too(tmp_path):
    (tmp_path / "s.py").write_text("import config\nopen(config.DATA)\n", "utf-8")
    (tmp_path / "config.py").write_text(HEAD + "DATA = Path(__file__).parent.parent\n", "utf-8")
    assert reach.leaves_project(tmp_path, "s.py")
    (tmp_path / "s.py").write_text("from config import HERE\nopen(HERE.parent / 'x')\n", "utf-8")
    (tmp_path / "config.py").write_text(HEAD + "HERE = Path(__file__).parent\n", "utf-8")
    assert reach.leaves_project(tmp_path, "s.py")
    # 项目里别的脚本不相干
    (tmp_path / "s.py").write_text("print(1)\n", "utf-8")
    assert not reach.leaves_project(tmp_path, "s.py")


@pytest.mark.parametrize("raw", [b"def broken(:\n..", b"\xff\xfe..", b""])
def test_unreadable_source_never_raises(tmp_path, raw):
    (tmp_path / "s.py").write_bytes(raw)
    assert not reach.leaves_project(tmp_path, "s.py")
    assert not reach.leaves_project(tmp_path, "gone.py")


def test_a_failed_run_is_remembered_until_the_source_changes(tmp_path):
    s = tmp_path / "s.py"
    s.write_text("print(1)\n", "utf-8")
    assert not reach.rules_out_copy(tmp_path, "s.py")
    reach.avoid_next(tmp_path, "s.py")
    assert reach.rules_out_copy(tmp_path, "s.py")
    s.write_text("print(2)\n", "utf-8")
    assert not reach.rules_out_copy(tmp_path, "s.py")
