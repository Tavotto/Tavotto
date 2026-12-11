"""Codex MCP server 的**真链路**验收：真 matplotlib、真 stdio、真产物。

`tests/test_mcp_server.py` 用假 worker 盯协议形状；这里盯的是**不变式**：

    hot_apply(canonical_patches)
      == fresh_worker_replay(canonical_patches)
      == writeback_then_reopen(canonical_patches)

MCP 是给引擎新开的一条入口。入口多一条，「热态所见 ≠ 重开后重放」这类事故就多
一条溜进来的路（FigS3 那次文字全体错位就是这个差）。所以这里逐条走一遍，
并且**用与写回事务同一把尺**比 manifest（bbox/anchor 0.5% figure 分数、
size_mm 0.01mm）。

缺 matplotlib 就跳过（.venv 里没有科学栈是常态）。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from support.pipedrain import StderrDrain

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import pool as engine_pool  # noqa: E402

SCRIPT = '''\
"""两条曲线 + 图例 + 误差棒：能覆盖大多数可编辑角色。"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    rng = np.random.default_rng(20260818)
    x = np.linspace(0, 10, 12)
    y1 = 1 - np.exp(-x / 3)
    y2 = 1 - np.exp(-x / 6)
    fig, ax = plt.subplots(figsize=(80 / 25.4, 60 / 25.4))
    ax.errorbar(x, y1, yerr=rng.uniform(0.01, 0.04, x.size), marker="o", ms=3,
                lw=1.0, capsize=2, label="Sample A")
    ax.plot(x, y2, ls="--", lw=1.0, marker="s", ms=3, label="Sample B")
    ax.set_xlabel("Time (min)")
    ax.set_ylabel("Conversion (-)")
    ax.set_title("Kinetics")
    ax.legend(loc="lower right", frameon=False)
    ax.tick_params(direction="in")
    fig.tight_layout(pad=0.4)
    fig.savefig(OUT / "FigM.pdf")


if __name__ == "__main__":
    main()
'''

REGISTRY = {"scripts": {"figm.py": {"entry": "main", "cost": "light", "stems": ["FigM"]}}}


#: 一张**打开时就带阻断项**的图：刻度字号 6pt 一定撞出版规范的绝对下限。
#: 没有它的话「有阻断项时该说什么」那条分支在整个用例集里从没被执行过——
#: 而 `blocking` 是布尔不是列表，切它会当场 TypeError，**恰恰只在这类图上炸**。
SCRIPT_BLOCKING = SCRIPT.replace(
    'ax.tick_params(direction="in")', 'ax.tick_params(direction="in", labelsize=6)'
)
REGISTRY_BLOCKING = {"scripts": {"figb.py": {"entry": "main", "cost": "light", "stems": ["FigB"]}}}


def _gid(manifest: dict, role: str, suffix: str = "") -> str:
    """按角色取一个真实存在的 gid。

    **不硬编码 gid**：`ax.errorbar()` 出来的是 errorbar 组而不是 `lines_0`，
    写死会让用例在「override 没写进去」上失败，而那本该是真缺陷的信号。
    """
    for el in manifest["elements"]:
        if el["role"] == role and (not suffix or el["gid"].endswith(suffix)):
            return el["gid"]
    raise AssertionError(f"manifest 里没有 role={role} 的元素")


def patches_for(manifest: dict) -> list[dict]:
    """覆盖 figure 锚定属性（拖动位置）、几何（子图 position）、样式三类。"""
    return [
        {"gid": _gid(manifest, "title"), "prop": "fontsize", "value": 10.0},
        {"gid": _gid(manifest, "title"), "prop": "pos_frac", "value": [0.35, 0.08]},
        {"gid": _gid(manifest, "axes"), "prop": "position", "value": [0.18, 0.2, 0.7, 0.68]},
        {"gid": _gid(manifest, "legend"), "prop": "loc_frac", "value": [0.55, 0.72]},
        {"gid": _gid(manifest, "line"), "prop": "linewidth", "value": 0.75},
        {"gid": _gid(manifest, "errorbar"), "prop": "linewidth", "value": 0.75},
        {"gid": _gid(manifest, "ticks", "xticks"), "prop": "direction", "value": "in"},
        {"gid": _gid(manifest, "axis_label", "xlabel"), "prop": "fontsize", "value": 9.0},
    ]


def _worker_python():
    try:
        return engine_pool.find_worker_python()
    except engine_pool.WorkerError:
        return None


pytestmark = pytest.mark.skipif(
    _worker_python() is None, reason="没有带科学栈的解释器，跳过真链路用例"
)


@pytest.fixture
def blocking_project(tmp_path):
    figures = tmp_path / "blocking"
    figures.mkdir()
    (figures / "figb.py").write_text(
        SCRIPT_BLOCKING.replace('OUT / "FigM.pdf"', 'OUT / "FigB.pdf"'), encoding="utf-8"
    )
    (figures / "tavotto_registry.json").write_text(
        json.dumps(REGISTRY_BLOCKING, ensure_ascii=False), encoding="utf-8"
    )
    proc = subprocess.run(
        [_worker_python(), str(figures / "figb.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(figures),
    )
    assert proc.returncode == 0, proc.stderr
    return figures


@pytest.fixture
def project(tmp_path):
    figures = tmp_path / "figures"
    figures.mkdir()
    (figures / "figm.py").write_text(SCRIPT, encoding="utf-8")
    (figures / "tavotto_registry.json").write_text(
        json.dumps(REGISTRY, ensure_ascii=False), encoding="utf-8"
    )
    proc = subprocess.run(
        [_worker_python(), str(figures / "figm.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(figures),
    )
    assert proc.returncode == 0, proc.stderr
    assert (figures / "FigM.pdf").is_file()
    return figures


class Client:
    """跑一个真的 MCP server 子进程，按行收发 JSON-RPC。"""

    def __init__(self, roots: str, data_dir: str, *, executable: Path | None = None):
        env = {
            **os.environ,
            "TAVOTTO_MCP_ROOTS": roots,
            "TAVOTTO_DATA_DIR": data_dir,
            "PYTHONPATH": str(ROOT / "src"),
        }
        command = (
            [str(executable), "mcp"]
            if executable is not None
            else [sys.executable, str(ROOT / "codex-plugin" / "mcp" / "server.py")]
        )
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(ROOT),
        )
        self._stderr = StderrDrain(
            self.proc
        )  # 与子进程并发排空 stderr（support/pipedrain.py；#549 Windows 分片的教训）
        self.n = 0

    def call(self, method: str, params=None) -> dict:
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise AssertionError("server 挂了:\n" + self._stderr.tail(4000, wait=10))
        return json.loads(line.decode("utf-8"))

    def tool(self, name: str, args: dict) -> dict:
        raw = self.call("tools/call", {"name": name, "arguments": args})
        assert "result" in raw, __import__("json").dumps(raw, ensure_ascii=False)[:1500]
        res = raw["result"]
        assert not res.get("isError"), json.dumps(res.get("structuredContent"), ensure_ascii=False)[
            :2000
        ]
        self.last_text = "\n".join(c.get("text", "") for c in res.get("content", []))
        return res["structuredContent"]

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait(timeout=120)


@pytest.fixture
def client(project, tmp_path):
    c = Client(str(tmp_path), str(tmp_path / "data"))
    c.call(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1"},
        },
    )
    yield c
    c.close()


def test_full_flow_over_real_stdio(client, project, tmp_path):
    """打开 → 改 → 预检 → 导出 → 关。**没有 UI 也能走完**。"""
    opened = client.tool(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    sid = opened["session_id"]
    assert opened["stem"] == "FigM"
    assert opened["registry"]["parameterizable"] is True
    assert opened["svg"].lstrip().startswith("<?xml") or "<svg" in opened["svg"]
    roles = {e["role"] for e in opened["manifest"]["elements"]}
    assert {"axes", "legend", "line", "ticks", "axis_label", "title"} <= roles

    patches = patches_for(opened["manifest"])
    applied = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    assert applied["applied"] == len(patches) and applied["rejected"] == []
    assert applied["warnings"] == [], f"override 没写进去: {applied['warnings']}"

    checks = client.tool("tavotto_preflight", {"session_id": sid})
    assert set(checks["counts"]) == {"error", "warn", "not_verifiable", "suggestion"}
    assert checks["profile"]["profile_id"] == "lab-publication-v1"

    # **打开与预检分离**（issue #102）：裁的是**给 agent 读的那段文字**，
    # 结构化结果一个字段都不许少——内嵌画布从 `open.preflight` 初始化并直接展开
    # 那四个数组，裁掉它等于把画布打死（Codex 在 PR #171 上指出）。
    default_open = opened["preflight"]
    assert default_open["detailed_text"] is False
    for key in (
        "counts",
        "blocking",
        "needs_confirm",
        "errors",
        "warnings",
        "not_verifiable",
        "suggestions",
    ):
        assert key in default_open, f"结构化结果少了 {key}——画布会在渲染前抛掉"
    assert set(default_open["counts"]) == {"error", "warn", "not_verifiable", "suggestion"}
    # 重开一次并当场取文字：`last_text` 记的是**最近一次**调用，上面刚跑过
    # tavotto_preflight，读它读的是那一条
    client.tool("tavotto_open_figure", {"project_path": str(project)})
    quiet_text = client.last_text
    assert "逐条建议未展开" in quiet_text
    assert "[建议]" not in quiet_text, "默认打开就把逐条建议糊进了文字——#102 抱怨的正是它"

    client.tool("tavotto_open_figure", {"project_path": str(project), "preflight": True})
    loud_text = client.last_text
    assert "逐条建议未展开" not in loud_text
    assert len(loud_text) > len(quiet_text), "显式要了明细，文字却没变多"

    out_dir = tmp_path / "export"
    done = client.tool(
        "tavotto_export",
        {
            "session_id": sid,
            "formats": ["pdf", "png", "svg"],
            "dpi": 300,
            "out_dir": str(out_dir),
            "explicit_confirm": True,
        },
    )
    files = {f["format"]: Path(f["path"]) for f in done["files"]}
    assert all(p.is_file() and p.stat().st_size > 0 for p in files.values())
    assert done["patch_hash"] == applied["patch_hash"]

    # PDF 必须是**真矢量**：文字取得出来才算
    import pymupdf

    with pymupdf.open(files["pdf"]) as doc:
        page = doc[0]
        assert "Time (min)" in page.get_text()
        assert len(page.get_drawings()) > 5
        assert not page.get_images(), "矢量导出里不该有嵌入位图"
        assert abs(page.rect.width / 72 * 25.4 - opened["manifest"]["size_mm"][0]) < 0.5

    # PNG 必须带**明确的 DPI**（pHYs 块）
    raw = files["png"].read_bytes()
    i = raw.find(b"pHYs")
    assert i > 0, "PNG 没写分辨率信息"
    import struct

    px_per_m, _, unit = struct.unpack(">IIB", raw[i + 4 : i + 13])
    assert unit == 1 and round(px_per_m * 0.0254) == 300

    proof = json.loads(Path(done["proof_path"]).read_text(encoding="utf-8"))
    assert proof["profile"]["profile_id"] == "lab-publication-v1"
    assert proof["patch_hash"] == applied["patch_hash"]
    # forced 的含义是「**带着阻断项**导出的」，不是「给了 explicit_confirm」。
    # 这张图预检没有阻断项，所以即便给了确认也不该记成强制导出。
    assert proof["forced"] is False and done["forced"] is False
    assert checks["counts"]["error"] == 0

    assert client.tool("tavotto_close_session", {"session_id": sid})["closed"] is True


@pytest.mark.parametrize("extra_texts", [0, 450])
def test_summary_receipt_over_real_stdio_preserves_the_edit_and_legacy_app(
    tmp_path, monkeypatch, extra_texts
):
    """真 matplotlib / stdio：量完整 CallToolResult，读快照不增加 revision，旧画布仍得原子负载。"""
    figures = tmp_path / "figures"
    figures.mkdir()
    script = SCRIPT.replace(
        "fig.tight_layout(pad=0.4)",
        f"""\
fig.set_size_inches(220 / 25.4, 250 / 25.4)
    for i in range({extra_texts}):
        fig.text(0.02 + (i % 20) * 0.048, 0.98 - (i // 20) * 0.04, f"T{{i}}", fontsize=8)
    fig.tight_layout(pad=0.4)""",
    )
    (figures / "figm.py").write_text(script, encoding="utf-8")
    (figures / "tavotto_registry.json").write_text(json.dumps(REGISTRY), encoding="utf-8")
    generated = subprocess.run(
        [_worker_python(), str(figures / "figm.py")],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert generated.returncode == 0, generated.stderr
    # 只声明协议资源可用，不以这个夹具冒充真实 iframe 或生成物验收。
    widget = tmp_path / "canvas.html"
    widget.write_text("<!doctype html><title>protocol fixture</title>", encoding="utf-8")
    monkeypatch.setenv("TAVOTTO_MCP_WIDGET", str(widget))
    c = Client(str(tmp_path), str(tmp_path / "data"))
    try:
        c.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        opened = c.tool("tavotto_open_figure", {"project_path": str(figures)})
        sid = opened["session_id"]
        initial = c.tool("tavotto_session_state", {"session_id": sid})
        patches = [{"gid": _gid(initial["manifest"], "title"), "prop": "fontsize", "value": 11}]
        raw = c.call(
            "tools/call",
            {
                "name": "tavotto_apply_overrides",
                "arguments": {"session_id": sid, "patches": patches, "summary": True},
            },
        )
        summary = raw["result"]
        body = summary["structuredContent"]
        size = len(json.dumps(summary, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        assert not summary.get("isError") and size <= 16 * 1024
        assert body["applied"] == 1 and body["warning_count"] == body["rejected_count"] == 0
        assert summary["_meta"]["ui"]["resourceUri"] == "ui://tavotto/canvas/v1.html"
        assert body["elided"]["fetch_with"] == "tavotto_session_state"
        current = c.tool("tavotto_session_state", {"session_id": sid})
        assert current["patches"] == patches
        assert current["patch_hash"] == body["patch_hash"]
        assert current["render_revision"] == body["render_revision"]
        assert current["last_apply"]["rejected"] == []
        title = next(e for e in current["manifest"]["elements"] if e["role"] == "title")
        assert next(p["value"] for p in title["editable"] if p["prop"] == "fontsize") == 11
        assert current["svg"] and "<svg" in current["svg"]
        # 模型读回全量 patches 后继续编辑：第一次的字号必须仍然在，而不是被增量请求撤掉。
        next_patches = [
            *current["patches"],
            {"gid": title["gid"], "prop": "text", "value": "Read after edit"},
        ]
        next_result = c.call(
            "tools/call",
            {
                "name": "tavotto_apply_overrides",
                "arguments": {"session_id": sid, "patches": next_patches, "summary": True},
            },
        )["result"]
        next_size = len(
            json.dumps(next_result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        assert not next_result.get("isError") and next_size <= 16 * 1024
        next_body = next_result["structuredContent"]
        assert next_body["render_revision"] == body["render_revision"] + 1
        assert next_body["patch_hash"] != body["patch_hash"] and next_body["applied"] == 2
        current = c.tool("tavotto_session_state", {"session_id": sid})
        assert current["patches"] == next_patches
        assert current["patch_hash"] == next_body["patch_hash"]
        assert current["render_revision"] == next_body["render_revision"]
        next_title = next(e for e in current["manifest"]["elements"] if e["gid"] == title["gid"])
        assert next(p["value"] for p in next_title["editable"] if p["prop"] == "fontsize") == 11
        assert (
            next(p["value"] for p in next_title["editable"] if p["prop"] == "text")
            == "Read after edit"
        )
        # 与省略参数的旧画布调用对拍：不靠二次读取来完成这次渲染。
        legacy_raw = c.call(
            "tools/call",
            {
                "name": "tavotto_apply_overrides",
                "arguments": {"session_id": sid, "patches": next_patches},
            },
        )
        legacy = legacy_raw["result"]
        legacy_body = legacy["structuredContent"]
        legacy_size = len(
            json.dumps(legacy, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        assert legacy_body["manifest"] == current["manifest"]
        assert legacy_body["patch_hash"] == next_body["patch_hash"]
        assert legacy_body["render_revision"] == next_body["render_revision"] + 1
        assert legacy_body["svg"] and "<svg" in legacy_body["svg"]
        assert legacy["_meta"] == summary["_meta"]
        if extra_texts:
            assert legacy_size > 1024 * 1024
        print(
            json.dumps(
                {
                    "extra_texts": extra_texts,
                    "elements": len(current["manifest"]["elements"]),
                    "summary_bytes": size,
                    "next_summary_bytes": next_size,
                    "legacy_bytes": legacy_size,
                    "patch_hash": body["patch_hash"],
                    "render_revision": body["render_revision"],
                }
            )
        )
    finally:
        c.close()


def test_hot_equals_fresh_worker_replay(client, project):
    """不变式一：热态 == 全新 worker 从零全量重放。"""
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    client.tool(
        "tavotto_apply_overrides", {"session_id": sid, "patches": patches_for(opened["manifest"])}
    )
    verdict = client.tool("tavotto_verify_replay", {"session_id": sid})
    assert verdict["ok"], json.dumps(verdict["divergence"][:8], ensure_ascii=False)
    assert verdict["compared_elements"] > 10
    assert verdict["hot_manifest_hash"] == verdict["fresh_manifest_hash"]


def test_desktop_and_mcp_replay_the_same_selected_edits(client, project, tmp_path, monkeypatch):
    from tavotto import app as desktop
    from tavotto.engine import project_watch

    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", _worker_python())
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "desktop"))
    monkeypatch.setattr(desktop, "CACHE_DIR", tmp_path / "desktop" / "cache")
    monkeypatch.setitem(desktop.app.config, "TESTING", True)
    desktop.reset_projects()
    desktop.open_project(str(project))
    try:
        http = desktop.app.test_client()

        def render(patches):
            response = http.post(
                "/api/engine/render",
                json={"id": "FigM.pdf", "inline_svg": True, "patches": patches},
            )
            assert response.status_code == 200, response.get_json()
            return response.get_json()

        initial = render([])
        opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
        patches = [
            {"gid": _gid(initial["manifest"], "title"), "prop": "text", "value": "Rate comparison"},
            {"gid": _gid(initial["manifest"], "legend"), "prop": "loc_frac", "value": [0.55, 0.72]},
        ]
        desktop_edited = render(patches)
        session_id = opened["session_id"]
        agent_edited = client.tool(
            "tavotto_apply_overrides", {"session_id": session_id, "patches": patches}
        )
        assert agent_edited["applied"] == len(patches)
        assert not desktop_edited["warnings"] and not agent_edited["warnings"]

        def equal_manifest(first, second):
            differences, compared = desktop._compare_manifests(
                first["manifest"], second["manifest"]
            )
            assert compared > 10
            return not differences

        def title_of(result):
            title = next(e for e in result["manifest"]["elements"] if e["role"] == "title")
            return next(p["value"] for p in title["editable"] if p["prop"] == "text")

        assert equal_manifest(desktop_edited, agent_edited)
        assert title_of(desktop_edited) == title_of(agent_edited) == "Rate comparison"
        assert not equal_manifest(initial, agent_edited), (
            "the comparison must detect an omitted edit"
        )

        handoff = client.tool("tavotto_session_state", {"session_id": session_id})
        assert handoff["patches"] == patches
        assert handoff["patch_hash"] == agent_edited["patch_hash"]
        assert handoff["render_revision"] == agent_edited["render_revision"]
        panel = {
            "id": "target",
            "type": "panel",
            "fileId": "FigM.pdf",
            "fileKind": "pdf",
            "x": 0,
            "y": 0,
            "w": 80,
            "h": 60,
            "nativeW": 80,
            "nativeH": 60,
            "overrides": handoff["patches"],
        }
        stored = http.post(
            "/api/layouts/Parity?target=project",
            json={
                "schema": 3,
                "project": {"id": "parity", "name": "Parity"},
                "canvases": [
                    {
                        "schema": 2,
                        "id": "canvas",
                        "page": {"w": 80, "h": 60},
                        "objects": [panel],
                        "guides": [],
                    }
                ],
                "activeCanvasId": "canvas",
            },
        )
        assert stored.status_code == 200, stored.get_json()
        loaded = http.get("/api/layouts/Parity")
        assert loaded.status_code == 200
        restored_patches = loaded.get_json()["canvases"][0]["objects"][0]["overrides"]
        engine_pool.shutdown_all(figures_dir=str(project), wait=True)
        replayed = render(restored_patches)
        assert equal_manifest(replayed, agent_edited)
        assert title_of(replayed) == "Rate comparison"

        desktop_restored = render([])
        agent_restored = client.tool(
            "tavotto_apply_overrides", {"session_id": session_id, "patches": []}
        )
        assert equal_manifest(desktop_restored, agent_restored)
        assert equal_manifest(initial, agent_restored)
        assert title_of(desktop_restored) == title_of(agent_restored) == "Kinetics"
    finally:
        engine_pool.shutdown_all(figures_dir=str(project), wait=True)
        desktop.reset_projects()
        project_watch.stop()


def test_figure_size_change_keeps_frac_anchored_props(client, project):
    """不变式二：figure 尺寸变了之后，figure 锚定属性仍然正确。

    pos_frac / loc_frac 的 setter 在应用那一刻把 figure 分数换算进 artist 本地
    坐标——几何一变就必须重放它们，否则热态 ≠ 全量重放（FigS3 事故）。
    这条经 MCP 入口再走一遍。
    """
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    patches = [
        {"gid": "figure", "prop": "size_mm", "value": [120.0, 70.0]},
        *patches_for(opened["manifest"]),
    ]
    applied = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    assert applied["manifest"]["size_mm"] == [120.0, 70.0]
    verdict = client.tool("tavotto_verify_replay", {"session_id": sid})
    assert verdict["ok"], json.dumps(verdict["divergence"][:8], ensure_ascii=False)


def test_axes_position_change_keeps_dependent_props(client, project):
    """不变式三：子图几何变了之后，依赖 axes 几何的属性仍然正确。"""
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    man = opened["manifest"]
    patches = [
        {"gid": _gid(man, "axes"), "prop": "position", "value": [0.25, 0.28, 0.6, 0.6]},
        {"gid": _gid(man, "title"), "prop": "pos_frac", "value": [0.4, 0.06]},
        {"gid": _gid(man, "legend"), "prop": "loc_frac", "value": [0.3, 0.5]},
    ]
    client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    verdict = client.tool("tavotto_verify_replay", {"session_id": sid})
    assert verdict["ok"], json.dumps(verdict["divergence"][:8], ensure_ascii=False)


def test_reopening_a_session_replays_to_the_same_place(client, project):
    """不变式四：关掉会话重新打开、重放同一组 patches，结果逐元素一致。

    这是用户真正会做的事（关掉 Codex 明天接着改），也是「重开就变样」这类
    事故最常见的入口。
    """
    first = client.tool("tavotto_open_figure", {"project_path": str(project)})
    patches = patches_for(first["manifest"])
    a = client.tool(
        "tavotto_apply_overrides", {"session_id": first["session_id"], "patches": patches}
    )
    client.tool("tavotto_close_session", {"session_id": first["session_id"]})

    second = client.tool("tavotto_open_figure", {"project_path": str(project)})
    b = client.tool(
        "tavotto_apply_overrides", {"session_id": second["session_id"], "patches": patches}
    )
    assert a["patch_hash"] == b["patch_hash"]

    from tavotto_mcp import bridge

    diffs, compared = bridge.compare_manifests(a["manifest"], b["manifest"])
    assert not diffs, json.dumps(diffs[:8], ensure_ascii=False)
    assert compared > 10
    assert bridge.manifest_hash(a["manifest"]) == bridge.manifest_hash(b["manifest"])


def _second_client(tmp_path) -> "Client":
    """同一个工作区根、同一个数据目录的**另一个** server 进程——WorkBuddy 回收了 CLI、
    Codex 改配置重启了 server，都是这个形状（ADR 0078）。"""
    c = Client(str(tmp_path), str(tmp_path / "data"))
    c.call(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "pytest-second", "version": "1"},
        },
    )
    return c


def test_a_new_server_process_resumes_the_session(client, project, tmp_path):
    """进程 A 开图、改一轮后**退出**；进程 B 拿同一个 session_id 接着改——
    B 里的结果与「一直在 A 里改」逐元素一致，且 B 如实说自己是恢复出来的。"""
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    patches = patches_for(opened["manifest"])
    first, more = patches[:4], patches
    client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": first})
    hot = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": more})
    client.close()  # 进程 A 退出：内存里的会话没了

    b = _second_client(tmp_path)
    try:
        state = b.tool("tavotto_session_state", {"session_id": sid})
        assert state["restored"] is True
        assert state["patches"] == more
        assert state["patch_hash"] == hot["patch_hash"]

        from tavotto_mcp import bridge

        diffs, compared = bridge.compare_manifests(hot["manifest"], state["manifest"])
        assert not diffs, json.dumps(diffs[:8], ensure_ascii=False)
        assert compared > 10

        # 接着改：画布发的是全量列表
        again = b.tool("tavotto_apply_overrides", {"session_id": sid, "patches": first})
        assert again["restored"] is False
        assert again["patch_hash"] != hot["patch_hash"]
        replay = b.tool("tavotto_verify_replay", {"session_id": sid})
        assert replay["ok"] and not replay["divergence"]
    finally:
        b.close()


def test_a_closed_session_does_not_come_back_in_a_new_process(client, project, tmp_path):
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    client.tool("tavotto_close_session", {"session_id": sid})
    client.close()

    b = _second_client(tmp_path)
    try:
        raw = b.call(
            "tools/call", {"name": "tavotto_session_state", "arguments": {"session_id": sid}}
        )
        assert raw["result"].get("isError")
        assert raw["result"]["structuredContent"]["code"] == "unknown_session"
    finally:
        b.close()


def test_opening_a_blocking_figure_says_so_without_crashing(client, blocking_project):
    """有阻断项时打开必须**照常成功**，并在文字里说清楚。

    `preflight.blocking` 是**布尔**（`engine/preflight.summarize` 里
    `len(buckets["error"]) > 0`），不是列表——把它当列表切会当场
    `TypeError: 'bool' object is not subscriptable`，而且**只在有阻断项的图上炸**。
    没有这条用例，那条分支在整个用例集里一次都不会被执行（第一版就是这样：变异
    把它改回切 blocking，全套照样绿）。
    """
    opened = client.tool(
        "tavotto_open_figure",
        {"project_path": str(blocking_project), "profile_id": "lab-publication-v1"},
    )
    assert opened["preflight"]["blocking"] is True
    assert opened["preflight"]["counts"]["error"] > 0
    text = client.last_text
    assert "阻断项" in text and "会挡住导出" in text
    # 默认仍然不糊逐条建议——阻断与噪声是两件事
    assert "逐条建议未展开" in text


def test_rejected_patches_are_never_silently_dropped(client, project):
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    body = client.tool(
        "tavotto_apply_overrides",
        {
            "session_id": sid,
            "patches": [
                {"gid": _gid(opened["manifest"], "title"), "prop": "fontsize", "value": 10.0},
                {"gid": "no-such-element", "prop": "fontsize", "value": 10.0},
            ],
        },
    )
    # 形状合法但元素不存在：**worker 的 warning**，不是 rejected——两者含义不同
    assert body["rejected"] == []
    assert any("no-such-element" in w for w in body["warnings"]), body["warnings"]


def test_export_is_blocked_until_explicitly_confirmed(client, project, tmp_path):
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    # 把刻度字号压到 6pt：一定撞绝对下限
    client.tool(
        "tavotto_apply_overrides",
        {
            "session_id": sid,
            "patches": [
                {
                    "gid": _gid(opened["manifest"], "ticks", "xticks"),
                    "prop": "fontsize",
                    "value": 6.0,
                }
            ],
        },
    )
    out = tmp_path / "blocked"
    res = client.call(
        "tools/call",
        {
            "name": "tavotto_export",
            "arguments": {"session_id": sid, "formats": ["pdf"], "out_dir": str(out)},
        },
    )["result"]
    assert res["isError"]
    assert res["structuredContent"]["code"] == "preflight_blocked"
    assert not out.exists(), "被阻断时一张图都不该出"

    # 明确确认之后放行，并且**记进 proof**——「这次是带着问题出的」必须留痕
    done = client.tool(
        "tavotto_export",
        {"session_id": sid, "formats": ["pdf"], "out_dir": str(out), "explicit_confirm": True},
    )
    assert done["forced"] is True
    proof = json.loads(Path(done["proof_path"]).read_text(encoding="utf-8"))
    assert proof["forced"] is True and proof["acknowledged"]


def test_open_and_apply_latency_budget(client, project):
    """性能预算（固定 fixture 图，真渲染链路）：

    * open（冷启动：spawn worker + import 科学栈 + 跑脚本）预算 60s——正常
      在几秒内，超一个量级说明冷启动链路坏了（比如字体缓存每次重建）；
    * 热 apply 预算 5s——正常几十到几百 ms，超了说明热会话没被复用。

    实测值随断言打印，进 perf 报告。
    """
    import time as _time

    t0 = _time.monotonic()
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    open_ms = int((_time.monotonic() - t0) * 1000)
    sid = opened["session_id"]

    patches = [{"gid": _gid(opened["manifest"], "title"), "prop": "fontsize", "value": 10.0}]
    t1 = _time.monotonic()
    client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    first_apply_ms = int((_time.monotonic() - t1) * 1000)
    t2 = _time.monotonic()
    body = client.tool("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    hot_apply_ms = int((_time.monotonic() - t2) * 1000)
    print(
        f"\n[perf] open(cold): {open_ms}ms  apply#1: {first_apply_ms}ms  "
        f"apply#2(hot): {hot_apply_ms}ms  worker timings: {body['timings']}"
    )
    assert open_ms < 60_000, f"冷启动 {open_ms}ms 超预算"
    assert hot_apply_ms < 5_000, f"热 apply {hot_apply_ms}ms 超预算——会话没复用？"
    # 热路径不该重跑脚本：worker 计时里没有 script_build（只有 patch/draw）
    assert not body["timings"].get("script_build_ms"), (
        "热 apply 重跑了脚本 build——稳定产物被重复渲染"
    )


def test_suggest_plan_writes_nothing_and_apply_replays(client, project):
    """建议待办（ADR 0214 第 3 期）：出方案在热 worker 上试渲染候选后放回会话那一份——之后热态 == 从零重放、patches 没变；
    写入只写勾着的图内待办，之后仍然热态 == 重放。回给宿主的位图有界。"""
    opened = client.tool("tavotto_open_figure", {"project_path": str(project)})
    sid = opened["session_id"]
    title = _gid(opened["manifest"], "title")
    before = client.tool("tavotto_session_state", {"session_id": sid})
    raw = client.call(
        "tools/call",
        {
            "name": "tavotto_suggest_plan",
            "arguments": {
                "session_id": sid,
                "todos": [
                    {
                        "label": "标题字号放大",
                        "kind": "figure",
                        "changes": [{"gid": title, "prop": "fontsize", "value": 14.0}],
                    },
                    {"label": "加误差线（SD）", "kind": "script"},
                ],
            },
        },
    )["result"]
    assert not raw.get("isError"), raw.get("structuredContent")
    plan = raw["structuredContent"]
    assert [r["ok"] for r in plan["results"]] == [True, True], json.dumps(
        plan["results"], ensure_ascii=False
    )
    image = next(c for c in raw["content"] if c["type"] == "image")
    assert len(image["data"]) < 400_000  # 900 px 宽的 PNG，进宿主上下文
    after = client.tool("tavotto_session_state", {"session_id": sid})
    assert after["patch_hash"] == before["patch_hash"]
    verdict = client.tool("tavotto_verify_replay", {"session_id": sid})
    assert verdict["ok"], json.dumps(verdict["divergence"][:8], ensure_ascii=False)
    done = client.tool(
        "tavotto_suggest_apply",
        {"session_id": sid, "plan_id": plan["plan_id"], "keys": [t["key"] for t in plan["todos"]]},
    )
    assert done["applied"] and done["script_todos"]
    state = client.tool("tavotto_session_state", {"session_id": sid})
    font = next(
        f["value"]
        for el in state["manifest"]["elements"]
        if el["gid"] == title
        for f in el["editable"]
        if f["prop"] == "fontsize"
    )
    assert font == 14.0
    verdict = client.tool("tavotto_verify_replay", {"session_id": sid})
    assert verdict["ok"], json.dumps(verdict["divergence"][:8], ensure_ascii=False)
