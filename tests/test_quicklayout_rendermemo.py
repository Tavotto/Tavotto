"""一键排版的渲染记忆（`engine.rendermemo`，ADR 0199）：没动过就不重画；任何输入动了都不许给旧图。

走真实路由、真实会话池与真实 worker，只把高级组件的求解器换成假的。「旧图」用图上的文字认：脚本把
纵轴名、标题、横轴名分别取自脚本本身 / 数据文件 / 样式模块，改哪个就看新清单量到的那一处。
"""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from tavotto import app as m
from tavotto.engine import (
    pool as engine_pool,
    profiles,
    prohost,
    project_watch as engine_watch,
    quicklayout,
    quicklayoutgrid as grid,
    rendermemo,
)
from test_quicklayout_grid import _side_by_side

SCRIPT = """
from pathlib import Path

import matplotlib.pyplot as plt

import lab_style

HERE = Path(__file__).parent


def main():
    fig, ax = plt.subplots(figsize=(3.2, 2.4))
    ax.plot([0, 1, 2], [0, 1, 4])
    ax.set_ylabel("from-script-1")
    ax.set_title((HERE / "data.csv").read_text(encoding="utf-8").strip())
    ax.set_xlabel(lab_style.XLABEL)
    fig.savefig(HERE / "{stem}.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "figures"
    root.mkdir()
    (root / "data.csv").write_text("from-data-1\n", encoding="utf-8")
    (root / "lab_style.py").write_text('XLABEL = "from-style-1"\n', encoding="utf-8")
    scripts = {}
    for stem in ("One", "Two"):
        name = f"{stem.lower()}.py"
        (root / name).write_text(SCRIPT.replace("{stem}", stem), encoding="utf-8")
        subprocess.run(
            [sys.executable, str(root / name)],
            check=True,
            env={**os.environ, "MPLBACKEND": "Agg"},
        )
        scripts[name] = {"entry": "main", "cost": "light", "stems": [stem]}
    (root / "tavotto_registry.json").write_text(json.dumps({"scripts": scripts}), encoding="utf-8")
    shutil.rmtree(root / "__pycache__", ignore_errors=True)
    # 监听器会自己作废改过的脚本会话：关掉，看的是记忆这一层自己认不认得出
    monkeypatch.setattr(engine_watch, "start", lambda *_a, **_k: None)
    monkeypatch.setattr(engine_watch, "before_acquire", lambda *_a, **_k: None)
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(prohost, "call", lambda _cmd, payload, **_k: _side_by_side(payload))
    monkeypatch.setattr(prohost, "caps", lambda _f: frozenset({"layout_grid"}))
    m.open_project(str(root))
    yield root
    m.engine_pool.shutdown_all(wait=True)


@pytest.fixture
def renders(monkeypatch):
    """真的发给 worker 的渲染。"""
    calls: list = []
    for cls in (engine_pool.EngineWorker, engine_pool.WorkerdWorker):
        real = cls.override

        def override(self, stem, patches, *a, _real=real, **k):
            calls.append((stem, list(patches)))
            return _real(self, stem, patches, *a, **k)

        monkeypatch.setattr(cls, "override", override)
    return calls


def _body(patches=()):
    return {
        "panels": [
            {"key": k, "id": f"{k}.pdf", "patches": list(patches), "box": [i * 90, 0, 81.3, 61]}
            for i, k in enumerate(("One", "Two"))
        ],
        "fixed": [],
        "page_labels": [],
        "page": {"w": 180, "h": 120, "margin": 0},
        "target": "auto",
        "gap_mm": 3,
        "profile": profiles.load(),
        "label_pt": 9,
        "fix_spec": True,
        "columns": None,
        "canvas": "fit",
        "options": {"same_size": True, "group_adjacent": True, "inner_reorder": True},
    }


def _layout(body=None):
    """列候选、画第一个、关面板。回 `(两张图量到的文字, 去掉任务号的两份回包)`。"""
    client = m.app.test_client()
    listed = client.post("/api/pro/quick-layout/grid", json=body or _body()).get_json()
    assert listed.get("ok"), listed
    job = listed.pop("job")
    texts = [
        sorted(set(re.findall(r"from-[a-zA-Z0-9-]+", json.dumps(p.manifest, ensure_ascii=False))))
        for p in grid._JOBS[job].prepared  # noqa: SLF001
    ]
    url = f"/api/pro/quick-layout/grid/{job}"
    drawn = client.post(f"{url}/candidates/{listed['candidates'][0]['id']}", json={}).get_json()
    assert drawn.get("ok"), drawn
    client.delete(url)
    return texts, (listed, drawn)


def _words(texts):
    return {w for figure in texts for w in figure if w.startswith("from-")}


def _workers():
    with m.app.test_request_context():
        return [m._engine_worker(f"{k}.pdf", safe_only=True)[0] for k in ("One", "Two")]


def test_unchanged_figures_are_not_drawn_again(project, renders):
    texts, first = _layout()
    assert renders
    renders.clear()
    again_texts, again = _layout()
    assert renders == []  # 量、画候选、渲回，一张都没重画
    assert again_texts == texts
    assert json.dumps(again, sort_keys=True) == json.dumps(first, sort_keys=True)
    assert rendermemo.held_bytes() > 0


def _external(path, text):
    """另一个进程改文件。"""
    code = "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2], encoding='utf-8')"
    subprocess.run([sys.executable, "-c", code, str(path), text], check=True)


@pytest.mark.parametrize(
    "change,old,new",
    [
        (
            lambda root: [
                (root / f).write_text(
                    (root / f)
                    .read_text(encoding="utf-8")
                    .replace("from-script-1", "from-script-22"),
                    encoding="utf-8",
                )
                for f in ("one.py", "two.py")
            ],
            "from-script-1",
            "from-script-22",
        ),
        (
            lambda root: (root / "data.csv").write_text("from-data-22\n", encoding="utf-8"),
            "from-data-1",
            "from-data-22",
        ),
        (
            lambda root: (root / "lab_style.py").write_text(
                'XLABEL = "from-style-22"\n', encoding="utf-8"
            ),
            "from-style-1",
            "from-style-22",
        ),
        (
            lambda root: _external(root / "data.csv", "from-data-33\n"),
            "from-data-1",
            "from-data-33",
        ),
    ],
    ids=["script", "data", "style-module", "another-process"],
)
def test_a_changed_input_is_never_answered_with_the_old_picture(project, renders, change, old, new):
    texts, _ = _layout()
    assert old in _words(texts)
    before = _workers()
    renders.clear()
    change(project)
    texts, _ = _layout()
    assert new in _words(texts) and old not in _words(texts)
    assert renders
    assert all(a is not b for a, b in zip(before, _workers(), strict=True))


@pytest.mark.parametrize("name", ["matplotlibrc", "Project.ttf"])
def test_changed_rc_or_font_files_drop_the_memory(project, renders, name):
    (project / name).write_bytes(b"# one\n")
    _layout()
    renders.clear()
    _layout()
    assert renders == []
    before = _workers()
    (project / name).write_bytes(b"# two two\n")
    _layout()
    assert renders
    assert all(a is not b for a, b in zip(before, _workers(), strict=True))


def test_matplotlibrc_env_naming_a_file_still_remembers(project, renders, tmp_path, monkeypatch):
    rc = tmp_path / "lab.rc"
    rc.write_bytes(b"# one\n")
    monkeypatch.setenv("MATPLOTLIBRC", str(rc))
    _layout()
    renders.clear()
    _layout()
    assert renders == []
    rc.write_bytes(b"# two two\n")
    _layout()
    assert renders


def test_an_unreadable_fingerprint_only_turns_the_memory_off(project, renders, monkeypatch):
    def broken(_path):
        raise PermissionError("no access")

    monkeypatch.setattr(rendermemo, "file_state", broken)
    texts, _ = _layout()
    assert "from-script-1" in _words(texts)
    renders.clear()
    _layout()
    assert renders


def test_overrides_undo_and_redo_pick_their_own_picture(project, renders):
    def label(text):
        return _body([{"gid": "axes_0.ylabel", "prop": "text", "value": text}])

    for text in ("from-override-A", "from-override-B"):
        texts, _ = _layout(label(text))
        assert text in _words(texts)
    renders.clear()
    # 撤销回 A、重做到 B：各拿各的；热会话停在别的覆盖上，只为渲回各画一次
    for text, other in (
        ("from-override-A", "from-override-B"),
        ("from-override-B", "from-override-A"),
    ):
        texts, _ = _layout(label(text))
        assert text in _words(texts) and other not in _words(texts)
        assert [p for _s, p in renders] == [label(text)["panels"][0]["patches"]] * 2
        renders.clear()


def test_a_canvas_render_in_between_is_put_back(project, renders):
    _layout()
    workers = _workers()
    for wk, stem in zip(workers, ("One", "Two"), strict=True):
        wk.override(stem, [{"gid": "axes_0.ylabel", "prop": "text", "value": "canvas"}])
    renders.clear()
    texts, _ = _layout()
    assert "canvas" not in _words(texts)
    assert sorted(renders) == [("One", []), ("Two", [])]


def test_a_rotated_figure_is_read_once_and_again_when_its_data_changes(project, renders):
    def rotated():
        body = _body()
        body["panels"][1].update(rigid=True, view={"rotate": 90})
        return body

    _layout(rotated())
    renders.clear()
    _layout(rotated())
    assert renders == []
    before = _workers()[1]
    (project / "data.csv").write_text("from-data-22\n", encoding="utf-8")
    _layout(rotated())
    assert [stem for stem, _ in renders].count("Two") == 1
    assert _workers()[1] is not before


def test_the_engines_replica_folder_is_not_an_input(project, tmp_path):
    from types import SimpleNamespace

    from tavotto.engine import projectreplica

    replicas = projectreplica.base_dir()
    replicas.mkdir(parents=True, exist_ok=True)
    worker = SimpleNamespace(spawned_ns=2**63)
    stamp = rendermemo.take_stamp(worker, str(project), "one.py", ["one.py", str(replicas)])
    assert stamp is not None
    (replicas / "another-project").mkdir()
    assert rendermemo._current(stamp)  # noqa: SLF001


def test_memory_goes_with_the_session_and_the_project(project):
    _layout()
    one, two = _workers()
    assert one.render_memo.entries and two.render_memo.entries
    full = rendermemo.held_bytes()
    engine_pool.invalidate("one.py", str(project))
    assert not hasattr(one, "render_memo") and 0 < rendermemo.held_bytes() < full
    m.engine_pool.shutdown_all(str(project), wait=True)
    assert not hasattr(two, "render_memo")
    del one, two
    assert rendermemo.held_bytes() == 0


def test_memory_stays_under_its_cap(project, renders, monkeypatch):
    _layout()
    cap = rendermemo.held_bytes() // 3
    m.engine_pool.shutdown_all(str(project), wait=True)
    monkeypatch.setattr(rendermemo, "MAX_BYTES", cap)
    _layout()
    assert 0 < rendermemo.held_bytes() <= cap
    assert sum(len(w.render_memo.entries) for w in _workers()) > 0


def test_a_script_whose_inputs_cannot_all_be_seen_is_not_remembered(project, renders):
    for name in ("one.py", "two.py"):
        text = (project / name).read_text(encoding="utf-8")
        (project / name).write_text(
            text.replace(
                "def main():\n",
                "def main():\n    import subprocess, sys\n"
                "    subprocess.run([sys.executable, '-c', ''], check=True)\n",
            ),
            encoding="utf-8",
        )
    _layout()
    renders.clear()
    _layout()
    assert renders
    assert rendermemo.held_bytes() == 0


def test_two_requests_hitting_the_same_memory_never_read_half_a_picture(project, monkeypatch):
    """两个请求同时命中同一份记忆：第二个写到一半时，第一个手里的图必须仍是完整的。"""
    _layout()
    worker = _workers()[0]
    first = rendermemo.get(worker, "One", [])
    assert first is not None
    whole = rendermemo.Path(first["svg_path"]).read_bytes()
    seen = []
    path_type = type(rendermemo.Path())
    real = path_type.write_bytes

    def halfway(self, data):
        real(self, data[: len(data) // 2])
        seen.append(rendermemo.Path(first["svg_path"]).read_bytes() == whole)
        return real(self, data)

    monkeypatch.setattr(path_type, "write_bytes", halfway)
    second = rendermemo.get(worker, "One", [])
    assert second is not None and seen == [True]
    assert rendermemo.Path(second["svg_path"]).read_bytes() == whole
    assert not list(rendermemo.Path(worker.base).glob("*.part"))


def test_an_override_naming_a_font_file_is_not_remembered(project, tmp_path, monkeypatch):
    """请求里给的字体文件路径：不记，也不去读它。"""
    _layout()
    worker = _workers()[0]
    resp = rendermemo.get(worker, "One", [])
    font = tmp_path / "Outside.TTF"
    font.write_bytes(b"x")
    patches = [{"gid": "axes_0.title", "prop": "fontfamily", "value": str(font)}]
    read = []
    real = rendermemo.file_state
    monkeypatch.setattr(rendermemo, "file_state", lambda p: read.append(str(p)) or real(p))
    rendermemo.put(worker, "One", patches, resp, lambda: None)
    assert rendermemo.get(worker, "One", patches) is None
    assert str(font) not in read
