"""运行设置的标准输入（启动脚本）改动后，旧 worker / 热会话不能再给人看旧结果；包里的脚本启动脚本保留包上下文（#2495 Codex）。

真 MCP 桥、真 worker、真 matplotlib（没有带科学栈的解释器就跳过真链路那几条）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import bridgeboot, execpolicy, launchscript, pool as engine_pool  # noqa: E402
from tavotto_mcp import bridge  # noqa: E402

try:
    _HAS_WORKER = engine_pool.find_worker_python() is not None
except engine_pool.WorkerError:
    _HAS_WORKER = False
needs_worker = pytest.mark.skipif(not _HAS_WORKER, reason="没有带科学栈的解释器")

SCRIPT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, ax = plt.subplots(figsize=(4, 2))
ax.plot([0, 1, 2], [0, 1, 4])
ax.set_title(input("title? "))
fig.savefig("fig.png")
"""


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
    bridge._RUN_PLANS.clear()
    bridge._RUN_UNDO.clear()
    yield
    bridge.shutdown_all()
    bridge.reset_root_authority()


def _project(tmp_path: Path) -> Path:
    figures = tmp_path / "fig"
    figures.mkdir()
    (figures / "fig.py").write_text(SCRIPT, encoding="utf-8")
    (figures / "tavotto_registry.json").write_text(
        json.dumps(
            {"scripts": {"fig.py": {"entry": "__main__", "cost": "light", "stems": ["fig"]}}}
        ),
        encoding="utf-8",
    )
    return figures


def _title(manifest: dict) -> str:
    el = next(e for e in manifest["elements"] if e["gid"] == "axes_0.title")
    return str(next(p["value"] for p in el["editable"] if p["prop"] == "text"))


def _set_stdin(figures: Path, text: str) -> str:
    plan = bridge.run_settings_plan(str(figures), "fig.py", stdin_text=text)
    return bridge.run_settings_apply(str(figures), plan["echo_digest"])["undo_token"]


@needs_worker
def test_changing_stdin_answers_reruns_the_open_session_not_the_stale_worker(tmp_path):
    figures = _project(tmp_path)
    _set_stdin(figures, "first\n")
    opened = bridge.open_figure(str(figures), stem="fig")
    sid = opened["session_id"]
    assert _title(opened["manifest"]) == "first"

    token = _set_stdin(figures, "second\n")
    again = bridge.open_figure(str(figures), stem="fig")
    assert again["session_id"] == sid  # 同一个会话按新启动脚本重跑，不是拿旧结果
    assert _title(again["manifest"]) == "second"
    assert again["script_rerun"]["reason"] == "script_changed"

    # undo 回到 first：同样不许沿用 second 的旧 worker
    bridge.run_settings_undo(token)
    back = bridge.open_figure(str(figures), stem="fig")
    assert _title(back["manifest"]) == "first"


@needs_worker
def test_stdin_clear_via_undo_of_first_write_invalidates_too(tmp_path):
    figures = _project(tmp_path)
    token = _set_stdin(figures, "only\n")
    assert _title(bridge.open_figure(str(figures), stem="fig")["manifest"]) == "only"
    bridge.run_settings_undo(token)  # 启动脚本被删：脚本回到真的读不到输入
    with pytest.raises(bridge.BridgeError):
        bridge.open_figure(str(figures), stem="fig")


def test_invalidate_marks_only_matching_sessions(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        bridge.engine_pool, "invalidate", lambda *a, **k: calls.append((a, k)), raising=True
    )
    proj = str(tmp_path)

    class S:
        def __init__(self, project, script):
            self.project, self.script, self.native = project, script, None
            self.script_sha1, self.apply_receipt = "abc", object()

    mine, other = S(proj, "fig.py"), S(proj, "other.py")
    bridge._SESSIONS.update({"a": mine, "b": other})
    try:
        bridge._invalidate_script_runs(proj, "fig.py")
    finally:
        bridge._SESSIONS.pop("a", None)
        bridge._SESSIONS.pop("b", None)
    assert calls and calls[0][0] == ("fig.py", proj) and calls[0][1]["force"] is True
    assert mine.script_sha1 == bridge.LAUNCHER_CHANGED_MARK and other.script_sha1 == "abc"


# ----------------------------- 包里的脚本保留包上下文 -----------------------------
def _package_project(tmp_path: Path) -> Path:
    proj = tmp_path / "pkgproj"
    (proj / "plots").mkdir(parents=True)
    (proj / "plots" / "__init__.py").write_text("", encoding="utf-8")
    (proj / "plots" / "data.py").write_text("values = [1, 2, 3]\n", encoding="utf-8")
    (proj / "plots" / "fig.py").write_text(
        "from .data import values\nanswer = input('n? ')\nresult = (list(values), answer)\n",
        encoding="utf-8",
    )
    return proj


def _exec_launcher(proj: Path, monkeypatch):
    import io

    path = launchscript.source_for(str(proj), "plots/fig.py")
    assert path is not None
    script = str(proj / "plots" / "fig.py")
    g = {
        "__file__": script,
        "__name__": "__main__",
        "run_original": bridgeboot.make_run_original(script),
    }
    monkeypatch.setattr(sys, "stdin", sys.stdin)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "path", list(sys.path))
    import builtins

    monkeypatch.setattr(builtins, "input", builtins.input)
    for name in [m for m in sys.modules if m == "plots" or m.startswith("plots.")]:
        monkeypatch.delitem(sys.modules, name)
    exec(compile(Path(path).read_text(encoding="utf-8"), path, "exec"), g)
    return g


def test_stdin_launcher_keeps_package_context_for_relative_imports(tmp_path, monkeypatch):
    proj = _package_project(tmp_path)
    plan = bridge.run_settings_plan(str(proj), "plots/fig.py", stdin_text="42\n")
    bridge.run_settings_apply(str(proj), plan["echo_digest"])
    g = _exec_launcher(proj, monkeypatch)
    assert g["result"] == ([1, 2, 3], "42")
    # 读回来的答案仍是同一份（胶水不影响读取）
    assert (
        bridge.run_settings_plan(str(proj), "plots/fig.py", stdin_text="42\n")["changed"] is False
    )


def test_plain_script_launcher_has_no_package_glue(tmp_path):
    proj = tmp_path / "plain"
    proj.mkdir()
    (proj / "fig.py").write_text("x = input()\n", encoding="utf-8")
    plan = bridge.run_settings_plan(str(proj), "fig.py", stdin_text="1\n")
    bridge.run_settings_apply(str(proj), plan["echo_digest"])
    assert "__package__" not in launchscript.read(str(proj), "fig.py")
