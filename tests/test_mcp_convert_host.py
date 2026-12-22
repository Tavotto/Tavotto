"""转成可编辑开放给宿主（ADR 0248 第 3 期）：`tavotto_convert`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

判据的主语：

* **项目里的文件**：start / 交内容 / 校验 / adopt 预览之后项目目录一个新文件都没有；只有带预览的 adopt 才新建一个，原脚本字节不变；
* **回包**：形状带 `next`（下一步是哪个工具、或问用户什么）；预览图走 image 内容块、不进结构化结果；结果里没有绝对路径；
* **授权**：项目只来自授权根；宿主改根之后旧 `convert_id` 不能再动项目；
* **开关**：引擎没有 `converthost` / 被关时工具不出现、调用回 `convert_unavailable`。

校验运行由 `bridge._convert_hooks` 缝注入假 runner（真 worker 的端到端在 `test_ai_convert_app.py`）；用例里不探 5089。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import ai_convert, config, converthost  # noqa: E402
from tavotto_mcp import bridge, server, usage  # noqa: E402
from test_converthost import GOOD, ORIGINAL, PNG, TINY_PNG_B64  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions  # noqa: E402, F401

PRIVACY = "转换时读到的脚本和预览图，会交给你在编辑器里使用的 AI。"


def _runner(figures_dir, rel, write_roots=None):
    return {
        "stems": ["out"],
        "size_mm": [100.0, 50.0],
        "svg": "<svg xmlns='http://www.w3.org/2000/svg'/>",
        "images": [{"mime_type": "image/png", "data": TINY_PNG_B64, "label": "Captured figure 1"}],
    }


_runner.with_images = _runner  # type: ignore[attr-defined]


@pytest.fixture
def figs(tmp_path, monkeypatch):
    proj = tmp_path / "figs"
    proj.mkdir()
    (proj / "fig.py").write_bytes(ORIGINAL)
    (proj / "out.png").write_bytes(PNG)
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    monkeypatch.setattr(ai_convert, "CONVERT_DIR", tmp_path / "convert")
    monkeypatch.setattr(config, "ai_settings", lambda: {})
    monkeypatch.setattr(bridge, "_convert_hooks", lambda project: {"runner": _runner})
    bridge._CONVERT_PROJECTS.clear()
    converthost.reset_for_tests()
    yield proj
    converthost.reset_for_tests()
    bridge._CONVERT_PROJECTS.clear()


def _files(proj: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(proj.iterdir()) if p.is_file()}


def _start(proj, **kw):
    args = {"mode": "start", "project_path": str(proj), "script": "fig.py", "library": "pillow"}
    return _call("tavotto_convert", {**args, **kw})


def _code(res):
    assert res.get("isError") is True, res
    return _body(res)["code"]


def _ready(proj):
    sid = _body(_start(proj, original="out.png"))["convert_id"]
    res = _call("tavotto_convert", {"mode": "start", "convert_id": sid, "content": GOOD})
    assert _body(res)["status"] == "ready", res
    return sid, res


# ------------------------------- 工具表 -------------------------------------
def test_the_tool_is_one_merged_tool_with_the_four_modes_and_the_privacy_sentence():
    tools = {t["name"]: t for t in server._tools()}
    tool = tools["tavotto_convert"]
    props = tool["inputSchema"]["properties"]
    assert tool["inputSchema"]["required"] == ["mode"]
    assert props["mode"]["enum"] == ["start", "status", "adopt", "discard"]
    assert set(props) == {
        "mode",
        "project_path",
        "script",
        "library",
        "source_language",
        "original",
        "convert_id",
        "content",
        "explicit_confirm",
    }
    assert "path" not in props  # 目标路径只由 Tavotto 定：没有任何一个参数能指别处
    assert PRIVACY in tool["description"]
    assert len(tool["description"]) <= 300
    assert "tavotto_convert" in server.HANDLERS


def test_tool_is_absent_and_refuses_when_the_engine_has_no_converthost(monkeypatch):
    real = bridge._optional_engine
    monkeypatch.setattr(
        bridge, "_optional_engine", lambda n: None if n == "converthost" else real(n)
    )
    assert "tavotto_convert" not in {t["name"] for t in server._tools()}
    assert _code(_call("tavotto_convert", {"mode": "start"})) == "convert_unavailable"


def test_tool_follows_the_desktop_off_switch(monkeypatch):
    monkeypatch.setattr(ai_convert, "enabled", lambda: False)
    assert "tavotto_convert" not in {t["name"] for t in server._tools()}
    assert _code(_call("tavotto_convert", {"mode": "start"})) == "convert_unavailable"


def test_the_degraded_server_and_usage_buckets_know_the_tool_name():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "tavotto_mcp_server_entry",
        Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp" / "server.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "tavotto_convert" in mod.NORMAL_TOOLS
    # 不进 usage.TOOLS（走 other 桶，不升同意版本）
    assert "tavotto_convert" not in usage.TOOLS


# ------------------------------- 流程 -------------------------------------
def test_start_without_content_returns_guidance_and_the_next_call_and_writes_nothing(figs):
    before = _files(figs)
    res = _start(figs)
    body = _body(res)
    assert not res.get("isError") and body["status"] == "awaiting_content"
    assert body["target_name"] == "fig_matplotlib.py" and "guidance" in body
    assert body["next"]["tool"] == "tavotto_convert"
    assert body["next"]["args"]["convert_id"] == body["convert_id"]
    assert _files(figs) == before
    assert str(figs) not in json.dumps(body)  # 结果里没有绝对路径
    assert "_project" not in body and "_images" not in body


def test_good_content_stages_with_images_as_content_blocks_and_asks_the_user(figs):
    sid, res = _ready(figs)
    body = _body(res)
    assert not res.get("isError")
    assert (
        body["adopt_adds"] == ["fig_matplotlib.py"]
        and body["comparison"]["original"]["path"] == "out.png"
    )
    assert body["next"]["action"] == "ask_user" and "fig_matplotlib.py" in body["next"]["question"]
    images = [c for c in res["content"] if c.get("type") == "image"]
    assert images and images[0]["mimeType"] == "image/png" and images[0]["data"] == TINY_PNG_B64
    assert "_images" not in body and "images" not in json.dumps(body["comparison"])  # 图只走内容块
    assert _files(figs) == {"fig.py": ORIGINAL, "out.png": PNG}  # 项目里没有候选
    assert str(figs) not in json.dumps(body)


def test_failed_check_is_an_error_result_with_a_fix_and_the_same_convert_id_to_retry(figs):
    sid = _body(_start(figs))["convert_id"]
    res = _call("tavotto_convert", {"mode": "start", "convert_id": sid, "content": "def f(:\n"})
    body = _body(res)
    assert res["isError"] is True and body["code"] == "convert_needs_fix"
    assert body["checks"][0]["id"] == "candidate.syntax" and body["checks"][0]["fix"]
    assert body["next"]["tool"] == "tavotto_convert" and body["next"]["args"]["convert_id"] == sid
    assert body["submissions_left"] == 2


def test_missing_package_points_at_tavotto_fix_not_at_installing(figs, monkeypatch):
    def missing(figures_dir, rel, write_roots=None):
        return {"error": {"code": "missing_dependency", "message": "x", "module": "scipy"}}

    monkeypatch.setattr(bridge, "_convert_hooks", lambda project: {"runner": missing})
    monkeypatch.setattr(bridge, "fix_host_available", lambda: True)
    sid = _body(_start(figs))["convert_id"]
    res = _call("tavotto_convert", {"mode": "start", "convert_id": sid, "content": GOOD})
    nxt = _body(res)["next"]
    assert nxt["tool"] == "tavotto_fix" and nxt["args"]["mode"] == "start"
    assert nxt["args"]["script"] == "fig.py"


def test_adopt_is_two_step_and_the_original_script_is_never_touched(figs):
    sid, _ = _ready(figs)
    before = _files(figs)
    first = _call("tavotto_convert", {"mode": "adopt", "convert_id": sid})
    body = _body(first)
    assert body["status"] == "needs_confirmation" and body["executed"] is False
    assert body["next"]["action"] == "ask_user" and "fig_matplotlib.py" in body["next"]["question"]
    assert _files(figs) == before  # 预览一个字节都没写
    done = _call("tavotto_convert", {"mode": "adopt", "convert_id": sid, "explicit_confirm": True})
    out = _body(done)
    assert out["status"] == "adopted" and out["script"] == "fig_matplotlib.py"
    assert out["next"]["tool"] == "tavotto_open_figure"
    assert out["next"]["args"]["script_path"].endswith("fig_matplotlib.py")
    files = _files(figs)
    assert files["fig.py"] == ORIGINAL and set(files) - set(before) == {"fig_matplotlib.py"}


def test_adopt_with_confirm_but_no_preview_writes_nothing(figs):
    sid, _ = _ready(figs)
    before = _files(figs)
    res = _call("tavotto_convert", {"mode": "adopt", "convert_id": sid, "explicit_confirm": True})
    assert _body(res)["status"] == "needs_confirmation" and _files(figs) == before


def test_status_and_discard_work_without_project_path_and_clean_up(figs):
    sid, _ = _ready(figs)
    assert (
        _body(_call("tavotto_convert", {"mode": "status", "convert_id": sid}))["status"] == "ready"
    )
    out = _call("tavotto_convert", {"mode": "discard", "convert_id": sid})
    assert _body(out)["status"] == "discarded" and not (ai_convert.CONVERT_DIR / sid).exists()
    assert _code(_call("tavotto_convert", {"mode": "status", "convert_id": sid})) in (
        "convert_not_found",
        "bad_arguments",
    )


# ------------------------------- 授权与参数 -------------------------------------
def test_a_project_outside_the_granted_roots_is_refused_before_anything_is_created(
    figs, tmp_path_factory
):
    outside = tmp_path_factory.mktemp("elsewhere")
    (outside / "fig.py").write_bytes(ORIGINAL)
    res = _start(outside)
    assert res.get("isError") is True
    assert not ai_convert.CONVERT_DIR.exists() or not list(ai_convert.CONVERT_DIR.iterdir())


def test_changing_the_roots_stops_an_old_convert_id_from_touching_the_project(
    figs, tmp_path_factory, monkeypatch
):
    sid, _ = _ready(figs)
    call = _call("tavotto_convert", {"mode": "adopt", "convert_id": sid})
    assert _body(call)["status"] == "needs_confirmation"
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path_factory.mktemp("other-root")))
    bridge.reset_root_authority()
    before = _files(figs)
    res = _call("tavotto_convert", {"mode": "adopt", "convert_id": sid, "explicit_confirm": True})
    assert res.get("isError") is True and _files(figs) == before


@pytest.mark.parametrize(
    "args",
    [
        {"mode": "nope"},
        {"mode": "status"},
        {"mode": "adopt", "convert_id": "abcdef012345", "explicit_confirm": "yes"},
        {"mode": "start"},
    ],
)
def test_bad_arguments_are_refused(figs, args):
    assert _code(_call("tavotto_convert", {"project_path": str(figs), **args})) == "bad_arguments"


def test_unknown_convert_id_and_unsafe_script_get_stable_codes(figs):
    res = _call(
        "tavotto_convert",
        {"mode": "adopt", "convert_id": "abcdef012345", "project_path": str(figs)},
    )
    assert _code(res) == "convert_not_found"
    # 越界的脚本路径：引擎的稳定码（不是「就近找一个」）
    assert _code(_start(figs, script="../fig.py")) == "script_not_found"


def test_after_adopt_status_next_opens_the_new_script_not_the_original(figs):
    sid, _ = _ready(figs)
    _call("tavotto_convert", {"mode": "adopt", "convert_id": sid})
    _call("tavotto_convert", {"mode": "adopt", "convert_id": sid, "explicit_confirm": True})
    # 采用后不再记着 convert_id 对应的项目，查状态要带 project_path
    res = _call("tavotto_convert", {"mode": "status", "convert_id": sid, "project_path": str(figs)})
    body = _body(res)
    assert body["status"] == "adopted" and body["script"] == "fig_matplotlib.py"
    assert body["next"]["tool"] == "tavotto_open_figure"
    assert body["next"]["args"]["script_path"].endswith("fig_matplotlib.py")


def test_a_candidate_swept_by_another_process_gives_a_clear_error_with_a_next_not_an_exception(
    figs,
):
    """同时开两个编辑器：另一个进程清扫掉了这里还在等 content 的候选，再提交时回包是明确的错误 + next。"""
    import os
    import time

    sid = _body(_start(figs))["convert_id"]
    old = time.time() - converthost.ORPHAN_S - 60
    os.utime(ai_convert.CONVERT_DIR / sid, (old, old))
    with converthost._LOCK:  # noqa: SLF001 - 模拟「清扫的是另一个进程」：对它而言本候选不在它的表里
        saved = dict(converthost._OPEN)  # noqa: SLF001
        converthost._OPEN.clear()  # noqa: SLF001
    assert converthost.sweep_orphans() == 1
    with converthost._LOCK:  # noqa: SLF001
        converthost._OPEN.update(saved)  # noqa: SLF001
    assert not (ai_convert.CONVERT_DIR / sid).exists()
    res = _call("tavotto_convert", {"mode": "start", "convert_id": sid, "content": GOOD})
    body = _body(res)
    assert res["isError"] is True and body["code"] == "convert_not_found"
    assert body["next"]["tool"] == "tavotto_convert" and body["next"]["args"]["mode"] == "start"
    assert _files(figs) == {"fig.py": ORIGINAL, "out.png": PNG}


@pytest.mark.parametrize(
    ("given", "want"),
    [
        # R / MATLAB：library 必须省略，不能补占位
        (
            {"project_path": "/p", "script": "fig.R", "source_language": "r"},
            {"mode": "start", "project_path": "/p", "script": "fig.R", "source_language": "r"},
        ),
        # Python 缺省 source_language：不补它；library 是必填，缺了才写占位
        (
            {"project_path": "/p", "script": "fig.py"},
            {"mode": "start", "project_path": "/p", "script": "fig.py", "library": "<library>"},
        ),
        # 带了就原样带上；original 可选
        (
            {"project_path": "/p", "script": "fig.py", "library": "pillow", "original": "out.png"},
            {
                "mode": "start",
                "project_path": "/p",
                "script": "fig.py",
                "library": "pillow",
                "original": "out.png",
            },
        ),
        # 什么都没带：只给必填项占位
        (
            {},
            {
                "mode": "start",
                "project_path": "<project_path>",
                "script": "<script>",
                "library": "<library>",
            },
        ),
    ],
)
def test_restart_next_only_placeholders_required_args(given, want):
    """候选被清后的「重新 start」：可选参数没带就继续省略，照着调用不会被拒成 bad_arguments（Codex #3172）。"""
    from tavotto_mcp import nextstep

    step = nextstep._restart_convert(nextstep.Ctx("tavotto_convert", given, {}))  # noqa: SLF001
    assert step["tool"] == "tavotto_convert" and step["args"] == want
