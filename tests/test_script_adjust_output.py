"""导出改过的 .py 时，改动只落在这张图自己的那几次存盘上（ADR 0171）。

认图按「存去了哪里」的完整目的地，不按图名：另一张图可以叫同一个名字、经别名或 getattr 保存。
走真 `/api/export`，再在干净目录里纯 matplotlib 运行交付的脚本。
"""

from __future__ import annotations

import os
import subprocess
import time
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from support.scriptadjust_harness import WORKER_PY, real_worker
from tavotto import app
from tavotto.engine import figcapture, pool, scriptadjust

TITLE = {"gid": "axes_0.title", "prop": "text", "value": "Changed"}
SIZE = {"gid": "figure", "prop": "size_mm", "value": [101.6, 76.2]}
POSITION = {"gid": "axes_0", "prop": "position", "value": [0.2, 0.2, 0.6, 0.6]}
MANIFEST = {"elements": [{"gid": "axes_0.title", "role": "title", "editable": []}]}


def _script(body: str) -> str:
    lines = "".join(f"    {line}\n" for line in body.strip("\n").split("\n"))
    return f"""\
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    here = Path(__file__).parent
    (here / "other").mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.set_title("Raw")
    control, cx = plt.subplots(figsize=(3, 2))
    cx.set_title("Control")
{lines}

if __name__ == "__main__":
    main()
"""


def _run(folder: Path, name: str, data: bytes, *, cwd: Path | None = None):
    (folder / name).write_bytes(data)
    return subprocess.run(
        [WORKER_PY, str(folder / name)],
        cwd=cwd or folder,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )


def _title(path: Path) -> str:
    with pymupdf.open(path) as doc:
        return next(t for t in ("Changed", "Control", "Raw") if t in doc[0].get_text())


def _delivered(tmp_path: Path, monkeypatch, script: str) -> bytes:
    from test_script_adjust import _close_project, _export, _open_project, _script_output

    m, figs = _open_project(tmp_path, monkeypatch, script, script_name="Fig1.py")
    try:
        if not (figs / "Fig1.pdf").exists():  # 目的地在子文件夹里：面板认的是这一份
            (figs / "Fig1.pdf").write_bytes(next(figs.rglob("Fig1.pdf")).read_bytes())
        body = _export(m.app.test_client(), [TITLE, SIZE, POSITION])
        assert body["status"] == "done", body
        return (Path(body["export_dir"]) / _script_output(body)["name"]).read_bytes()
    finally:
        _close_project(m, figs)


#: (脚本里两张图的存盘语句, 改过的文件, 必须保持原样的文件)
CASES = {
    "plain": (
        'fig.savefig("Fig1.pdf")\ncontrol.savefig("Fig2.pdf")',
        ["Fig1.pdf"],
        ["Fig2.pdf"],
    ),
    "aliases": (
        """\
fig.savefig(Path(__file__).with_suffix(".pdf"))
save = control.savefig
save(here / "other" / "Fig1_edited.pdf")
getattr(control, "savefig")(here / "other" / "Fig1.pdf")
for write in [control.savefig]:
    write("other/again.pdf")""",
        ["Fig1_edited.pdf"],
        ["other/Fig1_edited.pdf", "other/Fig1.pdf", "other/again.pdf"],
    ),
    "same-name-other-folder": (
        'fig.savefig("Fig1.pdf")\ncontrol.savefig("other/Fig1.pdf")',
        ["Fig1.pdf"],
        ["other/Fig1.pdf"],
    ),
    "taking-turns": (
        """\
fig.savefig("Fig1.pdf")
control.savefig("other/Fig1.pdf")
fig.savefig("Fig1-b.pdf")
control.savefig("other/Fig1-b.pdf")""",
        ["Fig1.pdf", "Fig1-b.pdf"],
        ["other/Fig1.pdf", "other/Fig1-b.pdf"],
    ),
    "script-name-and-fixed": (
        'fig.savefig(Path(__file__).with_suffix(".pdf"))\nfig.savefig("Fig1.pdf")\n'
        'control.savefig("other/Fig1.pdf")',
        ["Fig1_edited.pdf", "Fig1.pdf"],
        ["other/Fig1.pdf"],
    ),
    "control-first": (
        'control.savefig("other/first.pdf")\nfig.savefig(here / "Fig1.pdf")\n'
        'control.savefig(here / "other" / "Fig1.pdf")',
        ["Fig1.pdf"],
        ["other/first.pdf", "other/Fig1.pdf"],
    ),
}


@real_worker
@pytest.mark.parametrize("case", list(CASES))
def test_edits_stay_with_the_saves_of_the_edited_figure(tmp_path, monkeypatch, case):
    saves, edited, untouched = CASES[case]
    data = _delivered(tmp_path, monkeypatch, _script(saves))
    run = tmp_path / "run"
    run.mkdir()
    _run(run, "Fig1_edited.py", data)
    for name in edited:
        assert _title(run / name) == "Changed", name
        with pymupdf.open(run / name) as doc:
            assert [round(v) for v in doc[0].rect[2:]] == [288, 216], name
    for name in untouched:
        assert _title(run / name) == "Control", name
        with pymupdf.open(run / name) as doc:
            assert [round(v) for v in doc[0].rect[2:]] == [216, 144], name


@real_worker
def test_relative_saves_follow_the_folder_the_script_is_run_from(tmp_path, monkeypatch):
    data = _delivered(tmp_path, monkeypatch, _script('fig.savefig("Fig1.pdf")'))
    run, elsewhere = tmp_path / "run", tmp_path / "elsewhere"
    run.mkdir()
    elsewhere.mkdir()
    _run(run, "renamed.py", data, cwd=elsewhere)
    assert _title(elsewhere / "Fig1.pdf") == "Changed"


def test_a_shared_destination_leaves_the_figure_unidentified(tmp_path):
    class Figure:
        pass

    seen = figcapture.SavefigObservations()
    mine, theirs = Figure(), Figure()
    for fig, name in ((mine, "a.pdf"), (mine, "shared.pdf"), (theirs, "shared.pdf")):
        seen.record(fig, str(tmp_path / name), Path(name).stem, {})
    assert seen.script_targets(mine, tmp_path, tmp_path, tmp_path) == {
        "own": [],
        "others": ["shared.pdf"],
    }


def test_nothing_is_applied_but_said_when_no_destination_is_certain(tmp_path):
    source = b"import os\n"
    result = scriptadjust.build(
        source,
        "Fig1",
        [TITLE],
        MANIFEST,
        version="test",
        targets={"own": [], "others": ["Fig1.pdf"]},
    )
    assert result.written == 0 and result.residual == [TITLE]
    done = _run(tmp_path, "Fig1.py", result.data)
    assert "adjustments skipped (Fig1)" in done.stderr, done.stderr


#: 旧版块装的钩子的缩影：按图名匹配、用 `_tavotto_adjusted` 防重复。新块排在它后面装。
OLD_BLOCK = """\
import os as _os
import matplotlib.figure as _mfig

def _old_install(table, block, frames):
    script = _os.path.abspath(__file__)
    registry = _mfig.Figure._tavotto_adjust_registry = {(script, block): table}
    _mfig.Figure._tavotto_adjust_frames = {(script, block): frames}
    real = _mfig.Figure.savefig

    def savefig(self, fname, *args, **kwargs):
        stem = _os.path.splitext(_os.path.basename(_os.fsdecode(fname)))[0]
        if getattr(self, "_tavotto_adjusted", None) != stem:
            for key, t in registry.items():
                for _what, step in t.get(stem, ()):
                    self._tavotto_adjusted = stem
                    step(self)
        return real(self, fname, *args, **kwargs)

    _mfig.Figure.savefig = savefig

_old_install({"Fig1": [("old", lambda fig: fig.axes[0].set_xlabel("Older"))]}, 0, {})
OLD_END
"""


@real_worker
def test_a_block_from_an_earlier_export_still_applies_and_new_edits_stay_bound(tmp_path):
    body = """
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
control, cx = plt.subplots()
cx.set_title("Control")
fig.savefig("Fig1.pdf")
import os
os.mkdir("other")
control.savefig("other/Fig1.pdf")
"""
    # 结束标记让新块拿到下一个序号，和真的二次导出一样。
    source = (OLD_BLOCK.replace("OLD_END", scriptadjust.END) + body).encode()
    result = scriptadjust.build(
        source,
        "Fig1",
        [TITLE],
        MANIFEST,
        version="test",
        targets={"own": ["Fig1.pdf"], "others": ["other/Fig1.pdf"]},
    )
    # 新块插在 import 段之后、旧钩子之前；挪到后面，复现「旧钩子先装」。
    text = result.data.decode()
    start = text.index(scriptadjust.BEGIN)
    end = text.index(scriptadjust.END, start) + len(scriptadjust.END)
    block = text[start:end]
    rest = text[:start] + text[end:]
    data = rest.replace(
        "import matplotlib.pyplot as plt\n", f"import matplotlib.pyplot as plt\n{block}\n"
    )
    _run(tmp_path, "Fig1.py", data.encode())
    with pymupdf.open(tmp_path / "Fig1.pdf") as doc:
        assert "Changed" in doc[0].get_text() and "Older" in doc[0].get_text()
    # 旧项按图名匹配是它原来的行为；新改动不许落到同名的另一张图上
    with pymupdf.open(tmp_path / "other" / "Fig1.pdf") as doc:
        assert "Control" in doc[0].get_text() and "Changed" not in doc[0].get_text()


#: 目的地每次运行都不同的写法：时刻在文件夹名里 / 在文件名里
def _stamped(fig: str, name: str, where: str) -> str:
    if where == "folder-name":
        return (
            f'out = here / f"{name}_{{time.time_ns()}}"\nout.mkdir()\n'
            f'{fig}.savefig(out / "{name}.pdf")'
        )
    return f'{fig}.savefig(f"{name}_{{time.time_ns()}}.pdf")'


@real_worker
def test_the_only_saved_figure_keeps_its_edits_in_a_new_folder(tmp_path, monkeypatch):
    saves = _stamped("fig", "Fig1", "folder-name")
    data = _delivered(tmp_path, monkeypatch, "import time\n" + _script(saves))
    run = tmp_path / "run"
    run.mkdir()
    for _ in range(2):
        _run(run, "Fig1_edited.py", data)
    saved = list(run.rglob("*.pdf"))
    assert [_title(p) for p in saved] == ["Changed", "Changed"]


@real_worker
def test_a_file_name_only_the_edited_figure_uses_still_identifies_it(tmp_path, monkeypatch):
    saves = _stamped("control", "Fig2", "folder-name") + "\n"
    saves += _stamped("fig", "Fig1", "folder-name")
    data = _delivered(tmp_path, monkeypatch, "import time\n" + _script(saves))
    run = tmp_path / "run"
    run.mkdir()
    _run(run, "Fig1_edited.py", data)
    (edited,), (control,) = run.rglob("Fig1.pdf"), run.rglob("Fig2.pdf")
    assert (_title(edited), _title(control)) == ("Changed", "Control")


@real_worker
def test_two_figures_saving_the_same_name_to_new_folders_are_listed_as_unwritten(
    tmp_path, monkeypatch
):
    from test_script_adjust import _close_project, _export, _open_project, _script_output

    saves = _stamped("fig", "Fig1", "folder-name") + "\n"
    saves += _stamped("control", "Fig1", "folder-name")
    script = "import time\n" + _script(saves)
    m, figs = _open_project(tmp_path, monkeypatch, script, script_name="Fig1.py")
    try:
        (figs / "Fig1.pdf").write_bytes(next(figs.rglob("Fig1.pdf")).read_bytes())
        body = _export(m.app.test_client(), [TITLE])
        assert body["status"] == "done", body
        output = _script_output(body)
        assert output["script_report"]["written"] == 0, output
        assert [s["prop"] for s in output["script_report"]["skipped"]] == ["text"]
        data = (Path(body["export_dir"]) / output["name"]).read_bytes()
    finally:
        _close_project(m, figs)
    run = tmp_path / "run"
    run.mkdir()
    done = _run(run, "Fig1_edited.py", data)
    assert "adjustments skipped (Fig1)" in done.stderr, done.stderr
    assert "Changed" not in [_title(p) for p in run.rglob("*.pdf")]


@real_worker
@pytest.mark.parametrize("figures", [1, 2])
def test_a_stamped_file_name_is_followed_only_for_a_single_figure(tmp_path, figures):
    saves = _stamped("fig", "Fig1", "file-name")
    if figures == 2:
        saves += "\n" + _stamped("control", "Fig2", "file-name")
    source = ("import time\n" + _script(saves)).encode()
    (tmp_path / "Fig1.py").write_bytes(source)
    worker = pool.one_shot("Fig1.py", str(tmp_path), "main")
    try:
        worker.ensure_built()
        targets = worker.last_build_script_targets
        stem = next(s for s in targets if s.startswith("Fig1_"))
        worker.override(stem, [TITLE])
        hot = app._hot_manifest(worker, stem, [TITLE])
        adjusted = scriptadjust.build(
            source, stem, [TITLE], hot, version="test", targets=targets[stem]
        )
        stage = tmp_path / "stage"
        stage.mkdir()
        (stage / "edited.py").write_bytes(adjusted.data)

        def verify():
            return app._verify_edited_script(
                worker, stem, stage / "edited.py", adjusted, hot, stage
            )

        if figures == 1:
            assert verify() == []
        else:
            with pytest.raises(app._DestinationsMoved):
                verify()
            done = subprocess.run(
                [WORKER_PY, str(stage / "edited.py")],
                cwd=stage,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert f"adjustments skipped ({stem})" in done.stderr, done.stderr
            for path in stage.glob("Fig*.pdf"):
                assert _title(path) != "Changed"
    finally:
        pool.discard(worker)


def test_a_bound_block_warns_when_no_save_reaches_the_figure(tmp_path):
    body = """
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
control, cx = plt.subplots()
control.savefig("elsewhere.pdf")
fig.savefig("renamed.pdf")
"""
    result = scriptadjust.build(
        body.encode(),
        "Fig1",
        [TITLE],
        MANIFEST,
        version="test",
        targets={"own": ["Fig1.pdf"], "others": ["elsewhere.pdf"]},
    )
    (tmp_path / "Fig1.py").write_bytes(result.data)
    done = subprocess.run(
        [WORKER_PY, str(tmp_path / "Fig1.py")],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert "adjustments skipped (Fig1)" in done.stderr, done.stderr
    for name in ("elsewhere.pdf", "renamed.pdf"):
        with pymupdf.open(tmp_path / name) as doc:
            assert "Changed" not in doc[0].get_text()


#: 按日期命名；`RUN_DAY` 让测试换一天运行
DATED = 'day = os.environ.get("RUN_DAY") or f"{date.today():%Y%m%d}"\n'


@real_worker
@pytest.mark.parametrize("figures", [1, 2])
def test_dated_file_names_on_another_day(tmp_path, monkeypatch, figures):
    saves = DATED + 'fig.savefig(f"Fig1_{day}.pdf")'
    if figures == 2:
        saves += '\ncontrol.savefig(f"Fig2_{day}.pdf")'
    script = "import os\nfrom datetime import date\n" + _script(saves)
    (tmp_path / "Fig1.py").write_text(script, encoding="utf-8")
    stem = f"Fig1_{date.today():%Y%m%d}"
    worker = pool.one_shot("Fig1.py", str(tmp_path), "main")
    try:
        worker.ensure_built()
        targets = worker.last_build_script_targets[stem]
        worker.override(stem, [TITLE])
        hot = app._hot_manifest(worker, stem, [TITLE])
    finally:
        pool.discard(worker)
    result = scriptadjust.build(
        script.encode(), stem, [TITLE], hot, version="test", targets=targets
    )
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv("RUN_DAY", "19990101")
    done = _run(run, "Fig1_edited.py", result.data)
    if figures == 1:
        assert _title(run / "Fig1_19990101.pdf") == "Changed"
        assert "adjustments skipped" not in done.stderr, done.stderr
    else:
        assert f"adjustments skipped ({stem})" in done.stderr, done.stderr
        assert _title(run / "Fig1_19990101.pdf") == "Raw"
        assert _title(run / "Fig2_19990101.pdf") == "Control"


#: 导出的脚本被别的代码导入：`Fig1` 是交付的脚本
IMPORTED = """
import os
import time
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def make():
    fig, ax = plt.subplots()
    ax.set_title("Raw")
    return fig


def main():
    if os.environ.get("FAIL"):
        raise RuntimeError("before saving")
    fig = make()
    fig.savefig(NAME)
    plt.close(fig)


if __name__ == "__main__":
    main()
"""


def _imported(tmp_path: Path, name: str, own: str, driver: str) -> str:
    """生成 Fig1.py，再跑一段导入它的代码（空 = 直接运行它），回 stderr。"""
    source = IMPORTED.replace("NAME", name).encode()
    result = scriptadjust.build(
        source, "Fig1", [TITLE], MANIFEST, version="test", targets={"own": [own], "others": []}
    )
    assert result.written == 1
    (tmp_path / "Fig1.py").write_bytes(result.data)
    if not driver:
        return _run(tmp_path, "Fig1.py", result.data).stderr
    return _run(tmp_path, "driver.py", ("import os\nimport Fig1\n" + driver).encode()).stderr


TWICE = 'Fig1.main()\nos.replace("Fig1.pdf", "first.pdf")\nFig1.main()\n'
FOREIGN = 'Fig1.make().savefig("Fig1.pdf")\n'
FAILING = """\
os.environ["FAIL"] = "1"
try:
    Fig1.main()
except RuntimeError:
    pass
"""


@real_worker
@pytest.mark.parametrize("before", ["", FAILING], ids=["not-called", "raised-before-saving"])
def test_an_imported_script_that_is_not_running_changes_nothing(tmp_path, before):
    err = _imported(tmp_path, '"Fig1.pdf"', "Fig1.pdf", before + FOREIGN)
    assert _title(tmp_path / "Fig1.pdf") == "Raw"
    assert err.count("adjustments skipped (Fig1)") == 1, err


@real_worker
def test_an_import_that_draws_nothing_says_nothing(tmp_path):
    err = _imported(tmp_path, '"Fig1.pdf"', "Fig1.pdf", "pass\n")
    assert "adjustments skipped" not in err, err


@real_worker
@pytest.mark.parametrize("driver", ["", TWICE], ids=["direct", "twice"])
def test_a_fixed_name_applies_every_time_and_says_nothing(tmp_path, driver):
    err = _imported(tmp_path, '"Fig1.pdf"', "Fig1.pdf", driver)
    for path in tmp_path.glob("*.pdf"):
        assert _title(path) == "Changed", path
    assert len(list(tmp_path.glob("*.pdf"))) == (2 if driver else 1)
    assert "adjustments skipped" not in err, err


@real_worker
def test_a_second_call_with_a_new_name_is_not_applied_but_said(tmp_path):
    name = 'f"Fig1_{time.time_ns()}.pdf"'
    err = _imported(tmp_path, name, "Fig1_1.pdf", "Fig1.main()\nFig1.main()\n")
    first, second = sorted(tmp_path.glob("Fig1_*.pdf"))
    assert (_title(first), _title(second)) == ("Changed", "Raw")
    assert f"adjustments skipped ({second.stem}): " in err, err
    assert err.count("adjustments skipped") == 1, err


@real_worker
def test_an_imported_script_with_no_certain_figure_stays_quiet_until_it_draws(tmp_path):
    result = scriptadjust.build(
        IMPORTED.replace("NAME", '"Fig1.pdf"').encode(),
        "Fig1",
        [TITLE],
        MANIFEST,
        version="test",
        targets={"own": [], "others": []},
    )
    (tmp_path / "Fig1.py").write_bytes(result.data)
    quiet = _run(tmp_path, "driver.py", b"import Fig1\n").stderr
    assert "adjustments skipped" not in quiet, quiet
    called = _run(tmp_path, "driver.py", b"import Fig1\nFig1.main()\n").stderr
    assert "adjustments skipped (Fig1)" in called, called


def test_a_path_object_that_can_be_read_once_still_saves(tmp_path):
    body = """
import os
import matplotlib.pyplot as plt


class Once(os.PathLike):
    used = False

    def __fspath__(self):
        if Once.used:
            raise RuntimeError("read twice")
        Once.used = True
        return "Fig1.pdf"


fig, ax = plt.subplots()
fig.savefig(Once())
"""
    result = scriptadjust.build(
        body.encode(),
        "Fig1",
        [TITLE],
        MANIFEST,
        version="test",
        targets={"own": ["Fig1.pdf"], "others": []},
    )
    _run(tmp_path, "Fig1.py", result.data)
    assert _title(tmp_path / "Fig1.pdf") == "Changed"


@real_worker
@pytest.mark.parametrize("when", ["while-replaying", "while-reading"])
def test_a_retired_session_does_not_fail_the_export(tmp_path, monkeypatch, when):
    """项目刷新会在导出途中收掉热会话（脚本登记变了）：热会话空着的重放期间与刚开始取数时各一次。"""
    fired = []

    def retire(figures_dir):
        if fired:
            return
        fired.append(True)
        hot = app.engine_pool.peek("Fig1.py", figures_dir)
        app.engine_pool.invalidate("Fig1.py", figures_dir)
        deadline = time.monotonic() + 30
        while hot.alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not hot.alive()

    if when == "while-replaying":
        real = app.engine_pool.one_shot

        def one_shot(script, figures_dir, *args, **kwargs):
            retire(figures_dir)
            return real(script, figures_dir, *args, **kwargs)

        monkeypatch.setattr(app.engine_pool, "one_shot", one_shot)
    else:
        real_manifest = app._hot_manifest

        def hot_manifest(worker, stem, patches):
            found = real_manifest(worker, stem, patches)
            retire(str(worker.figures_dir))
            return found

        monkeypatch.setattr(app, "_hot_manifest", hot_manifest)
    data = _delivered(tmp_path, monkeypatch, _script('fig.savefig("Fig1.pdf")'))
    assert fired and b"_tavotto_adjust" in data
