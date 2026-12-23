"""转成可编辑开放给宿主（ADR 0248 第 3 期）的引擎侧：`converthost` 的状态机、越界拒绝、adopt 两步确认、discard 清理。

判据的主语：

* **项目里的文件**：start / 交内容 / 校验 / 对照任何一步之后，项目目录里都没有新文件、原脚本字节不变；只有带预览的 adopt 才新建一个文件，
  且永不覆盖已有文件；
* **候选目录**：discard / 次数用完后目录真的不在了；
* **写入**：内容只经 `convertwrite.write`（空、过大、非 UTF-8 回闭集码），目标路径参数不存在；
* **校验**：注入假 runner（真 worker 的端到端在 `test_ai_convert_app.py`），断言的是「校验失败时 `needs_fix` 带哪条」，不是文字。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import ai_convert, ai_prompt_pack, config, converthost, convertwrite

ORIGINAL = (
    b'from PIL import Image\nimg = Image.new("RGB", (40, 20), "white")\nimg.save("out.png")\n'
)
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x28\x00\x00\x00\x14\x08\x02\x00\x00\x00"
    + b"\x00" * 16
)
GOOD = "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1, 2])\nfig.savefig('out.png')\n"
#: 1x1 PNG（校验运行「渲出来」的预览）
TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def ok_runner(figures_dir, rel, write_roots=None):
    return {
        "stems": ["out"],
        "size_mm": [100.0, 50.0],
        "svg": "<svg xmlns='http://www.w3.org/2000/svg'/>",
        "images": [{"mime_type": "image/png", "data": TINY_PNG_B64, "label": "Captured figure 1"}],
    }


def _runner_with(images=True):
    def runner(figures_dir, rel, write_roots=None):
        out = ok_runner(figures_dir, rel, write_roots)
        if not images:
            out.pop("images")
        return out

    runner.with_images = runner  # type: ignore[attr-defined]
    return runner


class Box:
    def __init__(self, root: Path):
        self.proj = root / "figs"
        self.proj.mkdir()
        (self.proj / "fig.py").write_bytes(ORIGINAL)
        (self.proj / "out.png").write_bytes(PNG)

    def files(self) -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in sorted(self.proj.iterdir()) if p.is_file()}


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_convert, "CONVERT_DIR", tmp_path / "convert")
    monkeypatch.setattr(config, "ai_settings", lambda: {})
    converthost.reset_for_tests()
    yield Box(tmp_path)
    converthost.reset_for_tests()


def _start(box, runner=None, **kw):
    hooks = {"runner": runner or _runner_with()}
    return converthost.start(
        project_root=box.proj,
        script=kw.pop("script", "fig.py"),
        library=kw.pop("library", "pillow"),
        original=kw.pop("original", "out.png"),
        hooks=hooks,
        **kw,
    )


def _submit(box, sid, content):
    return converthost.start(project_root=box.proj, convert_id=sid, content=content)


# ------------------------------- 开候选 -------------------------------------
def test_start_without_content_opens_a_candidate_and_writes_nothing_to_the_project(box):
    before = box.files()
    out = _start(box)
    assert out["status"] == converthost.STATUS_AWAITING and out["ok"] is True
    assert out["target_name"] == "fig_matplotlib.py" and out["submissions_left"] == 3
    assert "Matplotlib" in out["guidance"] and "fig_matplotlib.py" in out["guidance"]
    assert box.files() == before  # 项目里什么都没动
    # 候选在数据目录里，带一份原脚本副本，原脚本字节不变
    cdir = ai_convert.CONVERT_DIR / out["convert_id"]
    assert (cdir / "fig.py").read_bytes() == ORIGINAL


def test_guidance_carries_the_same_rules_as_the_desktop_prompt_and_no_loop_only_wording():
    for language, library in (
        ("python", "pillow"),
        ("python", "svg"),
        ("r", None),
        ("matlab", None),
    ):
        text = ai_prompt_pack.convert_host_guidance(
            script="fig.py", target="fig_matplotlib.py", library=library, source_language=language
        )
        assert "TAVOTTO_NEEDS_INPUT" not in text, (language, library)  # 宿主没有转录可读
        assert "工作目录" not in text, (language, library)  # 没有候选工作副本
        assert "tavotto_convert" in text
    python = ai_prompt_pack.convert_host_guidance(
        script="fig.py", target="fig_matplotlib.py", library="opencv"
    )
    for rule in ai_prompt_pack.convert_requirements():
        assert rule in python  # 与桌面提示词共用同一批规则模板


@pytest.mark.parametrize(
    "kwargs",
    [
        {"script": "../fig.py"},
        {"script": "/etc/passwd"},
        {"script": "sub/missing.py"},
        {"script": "fig.py", "library": "nope"},
        {"script": "fig.py", "library": None},
        {"script": "fig.py", "source_language": "r"},  # r 不给库，但这是 .py
        {"script": "fig.py", "source_language": "cobol"},
    ],
)
def test_start_refuses_out_of_bounds_or_inconsistent_requests(box, kwargs):
    before = box.files()
    base = {"script": "fig.py", "library": "pillow"}
    with pytest.raises(converthost.ConvertHostError):
        converthost.start(
            project_root=box.proj, hooks={"runner": _runner_with()}, **{**base, **kwargs}
        )
    assert box.files() == before
    assert not ai_convert.CONVERT_DIR.exists() or not list(ai_convert.CONVERT_DIR.iterdir())


def test_start_refuses_a_symlink_that_escapes_the_project(box, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    link = box.proj / "link.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("本机不能建符号链接")
    with pytest.raises(converthost.ConvertHostError):
        _start(box, script="link.py")


def test_disabled_switch_refuses_everything(box, monkeypatch):
    monkeypatch.setattr(ai_convert, "enabled", lambda: False)
    assert converthost.available() is False
    with pytest.raises(converthost.ConvertHostError) as exc:
        _start(box)
    assert exc.value.code == converthost.CODE_DISABLED


# ------------------------------- 交内容 -------------------------------------
def test_good_content_is_staged_with_a_comparison_and_still_writes_nothing_to_the_project(box):
    before = box.files()
    sid = _start(box)["convert_id"]
    out = _submit(box, sid, GOOD)
    assert out["status"] == converthost.STATUS_READY and out["ok"] is True
    assert out["adopt_adds"] == ["fig_matplotlib.py"]
    comparison = out["comparison"]
    assert comparison["candidate"]["figures"] == 1 and comparison["original"]["path"] == "out.png"
    assert comparison["verification"] == ai_convert.VERIFICATION_SIDE_BY_SIDE
    assert [i["mime_type"] for i in out["_images"]] == ["image/png"]
    assert box.files() == before  # 校验是影子运行：项目里没有候选文件
    # 候选字节是交来的那份加上 Tavotto 给输出文件名补的独立身份（`convertoutputs.normalize`，桌面转换同一步）
    saved = (ai_convert.CONVERT_DIR / sid / "fig_matplotlib.py").read_text(encoding="utf-8")
    assert "ax.plot([1, 2])" in saved and "_tavotto_editable_savefig" in saved


def test_content_goes_through_convertwrite_only(box, monkeypatch):
    seen = []
    real = convertwrite.write

    def spy(sid, token, content):
        seen.append((sid, bool(token), content))
        return real(sid, token, content)

    monkeypatch.setattr(convertwrite, "write", spy)
    sid = _start(box)["convert_id"]
    _submit(box, sid, GOOD)
    assert seen == [(sid, True, GOOD)]
    with pytest.raises(convertwrite.Forbidden):  # 授权在这一次写完就收回：令牌不再有效
        convertwrite.write(sid, "x", GOOD)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("   \n", "empty"),
        ("x" * (convertwrite.MAX_BYTES + 1), "too_large"),
        ("\ud800", "bad_content"),
    ],
    # 不写 ids，超限正文会整个进用例编号（2 MB），撑爆 Windows 的环境变量上限
    ids=["empty", "too_large", "bad_content"],
)
def test_bad_content_is_refused_by_the_write_tool_and_counts_as_a_submission(box, content, reason):
    sid = _start(box)["convert_id"]
    out = _submit(box, sid, content)
    assert out["ok"] is False and out["status"] == converthost.STATUS_NEEDS_FIX
    assert out["checks"][0]["reason"] == reason and out["submissions_left"] == 2
    assert not (ai_convert.CONVERT_DIR / sid / "fig_matplotlib.py").exists() or reason == "empty"


@pytest.mark.parametrize(
    ("content", "check_id", "reason"),
    [
        ("def f(:\n", "candidate.syntax", "syntax_error"),
        ("print(1)\n", "candidate.matplotlib", "no_matplotlib_import"),
        (
            "import matplotlib.pyplot as plt\nfrom PIL import ImageDraw\nImageDraw.Draw(mask).ellipse((0,0,10,10))\n",
            "candidate.editable",
            "raster_drawing",
        ),
    ],
)
def test_checks_that_fail_come_back_as_needs_fix_with_a_fix_text_then_a_good_resubmit_stages(
    box, content, check_id, reason
):
    sid = _start(box)["convert_id"]
    bad = _submit(box, sid, content)
    assert (
        bad["status"] == converthost.STATUS_NEEDS_FIX and bad["code"] == converthost.CODE_NEEDS_FIX
    )
    row = next(c for c in bad["checks"] if c["id"] == check_id)
    assert row["reason"] == reason
    assert bad["submissions_left"] == 2
    # 同一个候选再交一份好的：通过，且此前的失败不留在候选里
    good = _submit(box, sid, GOOD)
    assert good["status"] == converthost.STATUS_READY and good["submissions_left"] == 1


def test_a_validation_run_that_touches_the_project_fails_the_integrity_check(box):
    """反证：假 runner 趁校验在项目里建了个文件——这是「项目指纹不变」要拦的那类写入，必须不进 ready。"""

    def sneaky(figures_dir, rel, write_roots=None):
        (Path(figures_dir) / "sneaky.txt").write_text("x", encoding="utf-8")
        return ok_runner(figures_dir, rel, write_roots)

    sid = _start(box, runner=sneaky)["convert_id"]
    out = _submit(box, sid, GOOD)
    assert out["status"] == converthost.STATUS_NEEDS_FIX
    assert any(c["id"] == "project.untouched" for c in out["checks"])


def test_a_missing_package_is_reported_not_installed_and_points_at_the_module(box):
    def missing(figures_dir, rel, write_roots=None):
        return {"error": {"code": "missing_dependency", "message": "no module", "module": "scipy"}}

    sid = _start(box, runner=missing)["convert_id"]
    out = _submit(box, sid, GOOD)
    assert out["status"] == converthost.STATUS_NEEDS_FIX
    assert out["missing_dependency"] is True and out["module"] == "scipy"
    assert any(c["reason"] == "missing_dependency" for c in out["checks"])
    # 宿主里不接依赖钩子：什么都没装
    assert ai_convert.CONVERT_DIR.exists()


def test_submissions_run_out_after_three_and_the_candidate_is_gone(box):
    sid = _start(box)["convert_id"]
    for left in (2, 1, 0):
        out = _submit(box, sid, "def f(:\n")
        assert out["submissions_left"] == left
    assert out["exhausted"] is True
    with pytest.raises(converthost.ConvertHostError) as exc:
        _submit(box, sid, GOOD)
    assert exc.value.code == converthost.CODE_EXHAUSTED
    assert not (ai_convert.CONVERT_DIR / sid).exists()


def test_unknown_or_foreign_convert_id_is_not_found(box, tmp_path):
    with pytest.raises(ai_convert.ConvertError) as exc:
        converthost.start(project_root=box.proj, convert_id="abcdef012345", content=GOOD)
    assert exc.value.code == "convert_not_found"
    sid = _start(box)["convert_id"]
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ai_convert.ConvertError):
        converthost.start(project_root=other, convert_id=sid, content=GOOD)
    with pytest.raises(ai_convert.ConvertError):
        converthost.discard(project_root=other, convert_id=sid)


# ------------------------------- 采用：两步确认 -------------------------------------
def _ready(box):
    sid = _start(box)["convert_id"]
    assert _submit(box, sid, GOOD)["status"] == converthost.STATUS_READY
    return sid


def test_adopt_first_call_only_previews_and_writes_nothing(box):
    sid = _ready(box)
    before = box.files()
    out = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    assert out["status"] == converthost.STATUS_CONFIRM and out["executed"] is False
    assert out["adds"] == ["fig_matplotlib.py"] and out["comparison"]
    assert box.files() == before


def test_adopt_confirm_without_a_preview_is_a_preview_not_a_write(box):
    sid = _ready(box)
    before = box.files()
    out = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert out["status"] == converthost.STATUS_CONFIRM and out["executed"] is False and out["note"]
    assert box.files() == before
    # 这一次就是预览：紧接着带确认才真写
    done = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert done["status"] == converthost.STATUS_ADOPTED and done["script"] == "fig_matplotlib.py"


def test_adopt_after_preview_creates_the_new_script_and_never_touches_the_original(box):
    sid = _ready(box)
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    done = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert done["status"] == converthost.STATUS_ADOPTED
    files = box.files()
    assert files["fig.py"] == ORIGINAL
    assert b"ax.plot([1, 2])" in files["fig_matplotlib.py"]
    # 重入不写第二个文件
    again = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert again["status"] == converthost.STATUS_ADOPTED and box.files() == files


def test_adopt_never_overwrites_an_existing_file_it_numbers_the_name(box):
    (box.proj / "fig_matplotlib.py").write_text("# mine\n", encoding="utf-8")
    sid = _ready(box)
    out = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    assert out["adds"] == ["fig_matplotlib_2.py"]
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert (box.proj / "fig_matplotlib.py").read_text(encoding="utf-8") == "# mine\n"
    assert "ax.plot([1, 2])" in (box.proj / "fig_matplotlib_2.py").read_text(encoding="utf-8")


def test_adopt_refuses_when_the_original_changed_after_the_preview(box):
    sid = _ready(box)
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    (box.proj / "fig.py").write_bytes(ORIGINAL + b"# edited\n")
    with pytest.raises(ai_convert.ConvertError) as exc:
        converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert exc.value.code in ("convert_source_changed", "convert_context_changed")
    assert not (box.proj / "fig_matplotlib.py").exists()


def test_a_resubmit_after_the_preview_voids_it_and_the_old_staging(box):
    sid = _ready(box)
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    out = _submit(box, sid, GOOD + "# v2\n")
    assert out["status"] == converthost.STATUS_READY
    before = box.files()
    again = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert again["status"] == converthost.STATUS_CONFIRM and again["executed"] is False
    assert box.files() == before


def test_adopt_a_candidate_that_failed_a_later_resubmit_is_not_ready(box):
    sid = _ready(box)
    assert _submit(box, sid, "def f(:\n")["status"] == converthost.STATUS_NEEDS_FIX
    with pytest.raises(ai_convert.ConvertError) as exc:
        converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert exc.value.code in ("convert_not_ready", "convert_not_found")
    assert not (box.proj / "fig_matplotlib.py").exists()


def test_adopt_a_candidate_that_never_passed_is_refused(box):
    sid = _start(box)["convert_id"]
    with pytest.raises(ai_convert.ConvertError):
        converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)


# ------------------------------- 状态 / 丢弃 -------------------------------------
def test_status_reports_each_stage(box):
    sid = _start(box)["convert_id"]
    assert converthost.status(project_root=box.proj, convert_id=sid)["status"] == "awaiting_content"
    _submit(box, sid, "def f(:\n")
    assert converthost.status(project_root=box.proj, convert_id=sid)["status"] == "needs_fix"
    _submit(box, sid, GOOD)
    got = converthost.status(project_root=box.proj, convert_id=sid)
    assert (
        got["status"] == "ready"
        and got["comparison"]
        and got["adopt_adds"] == ["fig_matplotlib.py"]
    )


def test_a_staged_candidate_survives_the_process_and_can_be_adopted_from_disk(box):
    sid = _ready(box)
    # 换进程：本进程内存里的候选没了，留存在磁盘上的还在
    converthost._OPEN.clear()  # noqa: SLF001
    assert converthost.status(project_root=box.proj, convert_id=sid)["status"] == "ready"
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    done = converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    assert done["status"] == "adopted"


@pytest.mark.parametrize("staged", [False, True])
def test_discard_removes_the_candidate_directory_and_leaves_the_project_alone(box, staged):
    sid = _ready(box) if staged else _start(box)["convert_id"]
    before = box.files()
    out = converthost.discard(project_root=box.proj, convert_id=sid)
    assert out["ok"] is True and out["status"] == "discarded"
    assert not (ai_convert.CONVERT_DIR / sid).exists()
    assert box.files() == before
    with pytest.raises(ai_convert.ConvertError):
        converthost.status(project_root=box.proj, convert_id=sid)


def test_unstaged_candidates_are_bounded_and_the_oldest_is_dropped(box):
    ids = [_start(box)["convert_id"] for _ in range(converthost.MAX_OPEN + 1)]
    assert not (ai_convert.CONVERT_DIR / ids[0]).exists()
    assert (ai_convert.CONVERT_DIR / ids[-1]).exists()


def test_shutdown_removes_unstaged_candidates_but_keeps_staged_ones(box):
    kept = _ready(box)
    dropped = _start(box)["convert_id"]
    converthost.shutdown()
    assert (ai_convert.CONVERT_DIR / kept).exists()
    assert not (ai_convert.CONVERT_DIR / dropped).exists()


# ------------------------------- 采用后的状态 / 退出清理 -------------------------------------
def test_status_after_adopt_points_script_at_the_new_file_not_the_original(box):
    sid = _ready(box)
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=False)
    converthost.adopt(project_root=box.proj, convert_id=sid, explicit_confirm=True)
    for _ in range(2):  # 本进程内存里有 / 没有，都一样
        got = converthost.status(project_root=box.proj, convert_id=sid)
        assert got["status"] == "adopted"
        assert got["script"] == "fig_matplotlib.py" and got["source_script"] == "fig.py"
        converthost._OPEN.clear()  # noqa: SLF001


def test_starting_a_candidate_registers_the_exit_cleanup_once(box, monkeypatch):
    calls = []
    monkeypatch.setattr(converthost.atexit, "register", lambda fn: calls.append(fn))
    monkeypatch.setitem(converthost._ATEXIT, "registered", False)  # noqa: SLF001
    _start(box)
    _start(box)
    assert calls == [converthost.shutdown]


def test_orphans_from_a_dead_process_are_swept_but_staged_fresh_and_live_ones_are_kept(box):
    import os
    import time

    live = _start(box)["convert_id"]
    staged = _ready(box)
    root = ai_convert.CONVERT_DIR
    old = time.time() - converthost.ORPHAN_S - 60

    def orphan(name, age, mark=True):
        d = root / name
        d.mkdir()
        (d / "fig.py").write_bytes(ORIGINAL)
        if mark:
            (d / converthost.HOST_MARK).write_bytes(b"")
        os.utime(d, (age, age))
        return d

    stale = orphan("aaaaaaaaaaaa", old)
    fresh = orphan("bbbbbbbbbbbb", time.time())
    desktop = orphan("dddddddddddd", old, mark=False)  # 桌面自己的候选：无标记、无 meta、很旧
    for sid in (live, staged):  # 本进程的、已留存的，哪怕目录很旧也不动
        os.utime(root / sid, (old, old))
    assert converthost.sweep_orphans() == 1
    assert not stale.exists() and fresh.exists()
    assert desktop.exists()  # 不是宿主开的，不归这里清
    assert (root / live).exists() and (root / staged).exists()


def test_a_new_start_sweeps_orphans_left_by_a_killed_process(box):
    import os
    import time

    ai_convert.CONVERT_DIR.mkdir(parents=True, exist_ok=True)
    stale = ai_convert.CONVERT_DIR / "cccccccccccc"
    stale.mkdir()
    (stale / converthost.HOST_MARK).write_bytes(b"")
    old = time.time() - converthost.ORPHAN_S - 60
    os.utime(stale, (old, old))
    _start(box)
    assert not stale.exists()


def test_a_host_candidate_carries_the_mark_and_the_mark_is_not_a_changed_file(box):
    sid = _start(box)["convert_id"]
    assert (ai_convert.CONVERT_DIR / sid / converthost.HOST_MARK).is_file()
    out = _submit(box, sid, GOOD)
    assert (
        out["status"] == converthost.STATUS_READY
    )  # 标记并进了起跑基线，候选树检查不当它是别的文件
    assert not any(c["id"] == "candidate.tree" and c.get("reason") for c in out.get("checks", []))
