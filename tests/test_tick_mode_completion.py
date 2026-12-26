"""AI / MCP 只给刻度间隔或位置、没给模式时的补全（真 MCP 桥、真 worker、真 matplotlib）。

引擎对单独存着的间隔一直按「模式没开」处理，已存排版靠它保持原样；补全只在提出修改的
入口做。观测量是渲染出来的刻度位置。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import changeplan, execpolicy, patchspec, pool as engine_pool  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402


def _worker_python():
    try:
        return engine_pool.find_worker_python()
    except engine_pool.WorkerError:
        return None


pytestmark = pytest.mark.skipif(
    _worker_python() is None, reason="没有带科学栈的解释器，跳过真链路用例"
)

SCRIPT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(4, 3))
ax.plot(range(11), range(11))
fig.savefig("fig.png")
"""

X = "axes_0.xticks"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setenv("TAVOTTO_USER_ENV_DISCOVERY", "0")
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    monkeypatch.delenv(execpolicy.FALLBACK_ENV, raising=False)
    bridge.reset_root_authority()
    bridge.sessions().clear()
    yield
    bridge.shutdown_all()
    bridge.reset_root_authority()


def _open(tmp_path: Path, script: str = SCRIPT) -> str:
    figures = tmp_path / "fig"
    figures.mkdir()
    (figures / "fig.py").write_text(script, encoding="utf-8")
    (figures / "tavotto_registry.json").write_text(
        json.dumps(
            {"scripts": {"fig.py": {"entry": "__main__", "cost": "light", "stems": ["fig"]}}}
        ),
        encoding="utf-8",
    )
    return bridge.open_figure(str(figures), stem="fig")["session_id"]


def _ticks(manifest: dict, prop: str = "major_values"):
    el = next(e for e in manifest["elements"] if e["gid"] == X)
    return next(p["value"] for p in el["editable"] if p["prop"] == prop)


def _p(prop: str, value: object) -> dict:
    return {"gid": X, "prop": prop, "value": value}


def _call(sid: str, patches: list, **extra) -> dict:
    return server._call_apply({"session_id": sid, "patches": patches, "summary": True, **extra})


def _manifest(sid: str) -> dict:
    return bridge.get_session(sid).manifest


@pytest.mark.parametrize(
    "prop, value, mode_prop, mode",
    [
        ("major_step", 4, "major_mode", "step"),
        ("major_values", [0, 3, 10], "major_mode", "fixed"),
        ("minor_step", 0.5, "minor_mode", "step"),
    ],
)
def test_mcp_completes_the_mode(tmp_path, prop, value, mode_prop, mode):
    sid = _open(tmp_path)
    reply = _call(sid, [_p(prop, value)])
    out = reply["structuredContent"]
    assert out["added_patches"] == [_p(mode_prop, mode)]
    assert "ineffective_patches" not in out
    assert f"{mode_prop}={mode}" in reply["content"][0]["text"]
    assert bridge.get_session(sid).patches == [_p(prop, value), _p(mode_prop, mode)]
    if prop == "major_step":
        assert _ticks(_manifest(sid)) == pytest.approx([-4, 0, 4, 8, 12])
    elif prop == "major_values":
        assert _ticks(_manifest(sid)) == pytest.approx(value)
    else:
        assert _ticks(_manifest(sid), "minor_mode") == mode


def test_mcp_reports_a_contradicting_mode(tmp_path):
    sid = _open(tmp_path)
    before = _ticks(_manifest(sid))
    out = _call(sid, [_p("major_mode", "auto"), _p("major_step", 4)])["structuredContent"]
    assert out["ineffective_patches"] == [{**_p("major_step", 4), "mode": "auto"}]
    assert "added_patches" not in out
    assert _ticks(_manifest(sid)) == pytest.approx(before)


def test_lone_step_already_in_the_session_is_left_alone(tmp_path):
    """旧排版里单独存着间隔：原样带回来、改别的属性，都不许把它悄悄变成生效。"""
    sid = _open(tmp_path)
    before = _ticks(_manifest(sid))
    session = bridge.get_session(sid)
    session.patches = [_p("major_step", 4)]  # 旧会话 / 旧排版带进来的列表
    out = _call(sid, [_p("major_step", 4), _p("fontsize", 9)])["structuredContent"]
    assert "added_patches" not in out
    assert _ticks(_manifest(sid)) == pytest.approx(before)
    # 改了这个值就是新的要求
    out = _call(sid, [_p("major_step", 5), _p("fontsize", 9)])["structuredContent"]
    assert out["added_patches"] == [_p("major_mode", "step")]
    assert _ticks(_manifest(sid)) == pytest.approx([-5, 0, 5, 10, 15])


def test_canvas_lists_are_applied_as_sent(tmp_path):
    sid = _open(tmp_path)
    before = _ticks(_manifest(sid))
    out = _call(sid, [_p("major_step", 4)], base_patches=[])["structuredContent"]
    assert "added_patches" not in out
    assert _ticks(_manifest(sid)) == pytest.approx(before)


def test_rendering_a_stored_lone_step_is_unchanged(tmp_path):
    """引擎照旧忽略单独的间隔：整份 SVG 与没有它时相同（只去掉逐次不同的 id 与时间戳）。"""
    sid = _open(tmp_path)
    session = bridge.get_session(sid)
    worker = session.acquire()

    def svg(patches: list) -> str:
        out = worker.override(session.stem, patches, None, inline_svg=True)["svg"]
        return re.sub(
            r'<metadata>.*?</metadata>|id="[^"]*"|url\([^)]*\)|href="#[^"]*"', "", out, flags=re.S
        )

    plain = svg([])
    assert svg([_p("major_step", 4)]) == plain
    assert svg([_p("major_step", 4), _p("major_mode", "step")]) != plain


def test_change_plan_completes_the_mode(tmp_path):
    """界面内 AI 改图（方案卡）：模型只给间隔，方案里带上模式行，渲染出来确实改了。"""
    sid = _open(tmp_path)
    session = bridge.get_session(sid)
    manifest = session.manifest
    proposal = changeplan.validate_proposal(
        {"groups": [{"comment_id": "a1", "changes": [_p("major_step", 4)]}]}, manifest
    )
    assert [(c["prop"], c["value"]) for c in proposal["groups"][0]["changes"]] == [
        ("major_step", 4),
        ("major_mode", "step"),
    ]
    patches = [
        patchspec.make_patch(X, c["prop"], c["value"]) for c in proposal["groups"][0]["changes"]
    ]
    after = session.acquire().override(session.stem, patches, None)["manifest"]
    groups, unhandled = changeplan.effective_changes(manifest, after, proposal)
    assert unhandled == []
    assert [c["prop"] for c in groups[0]["changes"]] == ["major_step", "major_mode"]
    assert _ticks(after) == pytest.approx([-4, 0, 4, 8, 12])


def test_change_plan_keeps_the_mode_row_for_a_scripted_step(tmp_path):
    """脚本自己定了间隔时元素表的模式本来就是 step，补的那行改前改后一样，但缺了它不生效。"""
    sid = _open(
        tmp_path,
        SCRIPT.replace(
            "fig.savefig",
            "from matplotlib.ticker import MultipleLocator\n"
            "ax.xaxis.set_major_locator(MultipleLocator(2))\nfig.savefig",
        ),
    )
    session = bridge.get_session(sid)
    manifest = session.manifest
    assert _ticks(manifest, "major_mode") == "step"
    proposal = changeplan.validate_proposal(
        {"groups": [{"comment_id": "a1", "changes": [_p("major_step", 5)]}]}, manifest
    )
    patches = [
        patchspec.make_patch(X, c["prop"], c["value"]) for c in proposal["groups"][0]["changes"]
    ]
    after = session.acquire().override(session.stem, patches, None)["manifest"]
    groups, _ = changeplan.effective_changes(manifest, after, proposal)
    assert [c["prop"] for c in groups[0]["changes"]] == ["major_step", "major_mode"]
    assert _ticks(after) == pytest.approx([-5, 0, 5, 10, 15])


def test_change_plan_does_not_claim_a_contradicted_step(tmp_path):
    sid = _open(tmp_path)
    proposal = changeplan.validate_proposal(
        {
            "groups": [
                {"comment_id": "a1", "changes": [_p("major_mode", "auto"), _p("major_step", 4)]}
            ]
        },
        _manifest(sid),
    )
    assert [c["prop"] for g in proposal["groups"] for c in g["changes"]] == ["major_mode"]
    assert {"comment_id": "a1", "reason": "no_effect"} in proposal["unhandled"]
