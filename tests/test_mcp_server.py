"""Codex MCP server 的看护。

盯的是这几件「坏了不报错、只是悄悄不生效」的事：

* **协议层**：initialize 的版本协商、tools/list 的形状、tools/call 的双份返回
  （人类可读 + 机器可读）。任何一条坏了，Codex 里表现为「插件没有工具」。
* **路径范围**：Codex 传来的路径可能是模型推断的，越界必须当场拒。
* **没有 UI 也能干活**：五个工具在不渲染 iframe 的 host 里要走完整条流程。
* **stdout 独占**：协议帧写错到 stderr 上，症状是「服务器不回消息」且没有任何报错。

需要 matplotlib 的全链路在 `tests/test_mcp_roundtrip.py`（自己 spawn worker）。
这里用假 worker，跑在 .venv 里。
"""

import base64
import io
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "codex-plugin"
sys.path.insert(0, str(PLUGIN / "mcp"))

from support import artifactbytes  # noqa: E402
from tavotto.engine import previewbudget  # noqa: E402
from tavotto_mcp import bridge, rpc, server, widget  # noqa: E402


# ------------------------------ 假 worker -----------------------------------
class FakeWorker:
    """只回声不渲染：协议层的用例不该依赖 matplotlib。"""

    def __init__(self) -> None:
        self.rev = 0
        self.generation = 1
        self.calls: list[tuple] = []
        self.exported: list[tuple] = []

    def _manifest(self, patches):
        size = [80.0, 60.0]
        elements = [
            {
                "gid": "figure",
                "role": "figure",
                "label": "整图",
                "draggable": False,
                "bbox": [0, 0, 1, 1],
                "editable": [],
            },
            {
                "gid": "axes_0",
                "role": "axes",
                "label": "子图",
                "draggable": False,
                "bbox": [0.1, 0.1, 0.8, 0.8],
                "editable": [
                    {"prop": "spine_top", "value": True},
                    {"prop": "spine_right", "value": True},
                    {"prop": "spine_bottom", "value": True},
                    {"prop": "spine_left", "value": True},
                    {"prop": "spine_linewidth", "value": 0.75},
                ],
            },
            {
                "gid": "axes_0.xticks",
                "role": "ticks",
                "label": "x 刻度",
                "draggable": False,
                "bbox": [0.1, 0.9, 0.8, 0.05],
                "editable": [
                    {"prop": "direction", "value": "in"},
                    {
                        "prop": "fontsize",
                        "value": next(
                            (
                                p["value"]
                                for p in patches
                                if p["gid"] == "axes_0.xticks" and p["prop"] == "fontsize"
                            ),
                            9.0,
                        ),
                    },
                ],
            },
        ]
        return {"stem": "Fig1", "size_mm": size, "elements": elements}

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        self.calls.append(("override", stem, list(patches), preview_dpi, inline_svg))
        self.rev += 1
        out = {"manifest": self._manifest(patches), "warnings": [], "timings": {"total_ms": 1}}
        if inline_svg:
            out["svg"] = "<svg width='1pt' height='1pt'></svg>"
        return out

    def export(self, stem, patches, path, fmt="pdf", dpi=600):
        self.exported.append((stem, list(patches), path, fmt, dpi))
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # 写出来的得是**合法**的最小文件（U08：导出产物在提交点之前会被重新打开检查；
        # 一个假 PDF 会被如实判成 integrity failed、不发布——那是检查器该有的样子，
        # 不是协议层用例想量的东西）；尺寸与 `_manifest` 的 80 × 60 mm 对齐
        w_mm, h_mm = self._manifest(patches)["size_mm"]
        if fmt == "pdf":
            data = artifactbytes.blank_pdf(w_mm / 25.4 * 72.0, h_mm / 25.4 * 72.0)
        elif fmt == "png":
            data = artifactbytes.solid_png(
                int(round(w_mm / 25.4 * dpi)), int(round(h_mm / 25.4 * dpi)), dpi=dpi
            )
        elif fmt == "svg":
            data = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_mm}mm" '
                f'height="{h_mm}mm" viewBox="0 0 {w_mm} {h_mm}">'
                '<path d="M0 0L1 1"/></svg>'
            ).encode()
        else:
            data = b"fake"  # EPS has no reader; unsupported fixtures stay explicitly unknown.
        Path(path).write_bytes(data)
        return {"path": path, "warnings": []}

    def preview_png(self, stem, patches, width, tag):
        raise AssertionError("协议层用例不该走到位图预览")


@pytest.fixture(autouse=True)
def _clean_sessions(monkeypatch):
    bridge.reset_root_authority()
    bridge.sessions().clear()
    bridge._REFRESH_CTX.clear()
    # 刷新工具默认先探 127.0.0.1:5089 上有没有运行中的 Tavotto。**用例里绝不
    # 真的去探**——开发机上很可能真开着一个，tmp 项目会被打开进用户的应用。
    monkeypatch.setattr(bridge.engine_handoff, "http_json_status", lambda *a, **k: (None, None))
    yield
    bridge.sessions().clear()
    bridge._REFRESH_CTX.clear()
    bridge.reset_root_authority()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """一个最小图库：脚本 + 产物 + 注册表，落在允许的范围内。"""
    figures = tmp_path / "figures"
    figures.mkdir()
    (figures / "fig1.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (figures / "Fig1.pdf").write_bytes(b"%PDF-1.4\n")
    (figures / "tavotto_registry.json").write_text(
        json.dumps({"scripts": {"fig1.py": {"entry": "main", "cost": "light", "stems": ["Fig1"]}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    return figures


@pytest.fixture
def fake_pool(monkeypatch):
    worker = FakeWorker()
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    return worker


def _call(name: str, args: dict) -> dict:
    return server.call_tool(name, args)


def _body(result: dict) -> dict:
    return result["structuredContent"]


# ------------------------------- 协议层 -------------------------------------
def test_initialize_echoes_a_version_we_support():
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    res = s.dispatch("initialize", {"protocolVersion": "2025-06-18"})
    assert res["protocolVersion"] == "2025-06-18"
    assert res["capabilities"]["tools"] == {"listChanged": False}
    assert res["serverInfo"]["name"] == "tavotto"
    assert "tavotto_open_figure" in res["instructions"]


def test_initialize_falls_back_to_our_latest_for_unknown_versions():
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    res = s.dispatch("initialize", {"protocolVersion": "1999-01-01"})
    assert res["protocolVersion"] == server.SUPPORTED_PROTOCOL_VERSIONS[0]


def test_tools_list_shape():
    tools = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO())).dispatch(
        "tools/list", {}
    )["tools"]
    names = [t["name"] for t in tools]
    assert (
        names
        == [
            "tavotto_health",
            "tavotto_open_figure",
            "tavotto_apply_overrides",
            "tavotto_normalize_figure",
            "tavotto_preflight",
            "tavotto_export",
            "tavotto_verify_replay",
            "tavotto_refresh_project",
            "tavotto_session_state",
            "tavotto_close_session",
            "tavotto_guide",
            "tavotto_fix_to_journal",  # 同受期刊库总开关管（ADR 0180）
            "tavotto_make_journal_ready",  # 同上（ADR 0192 §1）
            "tavotto_list_journals",  # 期刊库开关已打开（ADR 0155 §11）
            "tavotto_get_journal_facts",
            "tavotto_layout_scene",  # 排版标注（ADR 0208 第 2 期），缺省开
            "tavotto_layout_annotate_plan",
            "tavotto_layout_annotate_apply",
            "tavotto_layout_annotate_undo",
            "tavotto_layout_story",
            "tavotto_layout_arrange_plan",
            "tavotto_layout_arrange_apply",
            "tavotto_layout_edit_plan",  # 改已有矢量对象（ADR 0212 第 5 期）
            "tavotto_layout_edit_apply",
            "tavotto_layout_draw_plan",  # 从零画整张机理图（Pro，ADR 0223 修订 2026-12-24）
            "tavotto_layout_draw_apply",
            "tavotto_layout_render",  # 渲染截图（ADR 0223 §3.2）：只读，同样缺省开
            "tavotto_layout_preflight",  # 整页排版的预检 / 导出（ADR 0248 第 1 期）
            "tavotto_layout_export",
            "tavotto_reference_attach",  # 参考图复刻（ADR 0223 §四）
            "tavotto_reference_outline",
            "tavotto_reference_finish",
            "tavotto_suggest_plan",  # 建议待办（ADR 0214 第 3 期）
            "tavotto_suggest_apply",
            "tavotto_suggest_status",
            "tavotto_run_settings_plan",  # 运行设置（ADR 0221 §十三-6）
            "tavotto_run_settings_apply",
            "tavotto_run_settings_undo",
            "tavotto_data_inspect",  # 从数据到图（ADR 0236 §二），跟随 ai.data_figure.enabled（缺省开）
            "tavotto_data_layout",  # ADR 0249 第 3 期
            "tavotto_data_propose",
            "tavotto_data_commit",
            "tavotto_fix",  # AI 修复开放给宿主（ADR 0248 第 2 期）：引擎带 fixhost 就出现
            "tavotto_convert",  # 转成可编辑开放给宿主（ADR 0248 第 3 期）：引擎带 converthost 且开关开着就出现
            "tavotto_versions",  # 版本时间线开放给宿主（ADR 0248 第 4 期）：引擎带 versionhost 且排版读写能力齐全就出现
            "tavotto_project_journal",  # 项目目标期刊（ADR 0248 第 6 期）：引擎带 projectjournal、期刊库开着就出现
            "tavotto_data_prepare",  # 整理数据开放给宿主（ADR 0248 第 7 期）：引擎带 preparehost 且两道开关都开就出现
            "tavotto_project",  # 项目概览（ADR 0248 第 9 期）：引擎带 projectoverview 就出现
            "tavotto_feedback",  # 发给作者（ADR 0248 第 11 期）：引擎带 agentsend 就出现
            "tavotto_palette",  # 推荐配色（ADR 0248 第 5 期）：引擎带 palettehost 就出现
        ]
    )
    for t in tools:
        assert t["description"] and t["inputSchema"]["type"] == "object"


def test_only_canvas_tools_carry_the_ui_resource():
    """每个工具调用都拖一块 iframe 出来 = 画布不停重建。"""
    if not widget.available():
        pytest.skip("画布产物未构建")
    tools = {t["name"]: t for t in server._tools()}
    for name in server.UI_TOOLS:
        assert tools[name]["_meta"]["ui"]["resourceUri"] == widget.RESOURCE_URI
    for name in (
        "tavotto_normalize_figure",
        "tavotto_preflight",
        "tavotto_export",
        "tavotto_refresh_project",
        "tavotto_session_state",
        "tavotto_close_session",
    ):
        assert "_meta" not in tools[name]


def test_unknown_method_is_a_clean_error():
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    with pytest.raises(rpc.RpcError) as exc:
        s.dispatch("nope/nope", {})
    assert exc.value.code == rpc.METHOD_NOT_FOUND


def test_notifications_are_never_answered():
    """通知不能回响应——回了就是协议错误，host 侧会当成野消息。"""
    out = io.BytesIO()
    s = server.Server(rpc.StdioConnection(io.BytesIO(), out))
    s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert out.getvalue() == b""


def test_real_protocol_roundtrip_acquires_host_roots_and_opens_canvas(
    project, fake_pool, monkeypatch
):
    """假 Codex host 走完整双向协议，不靠 TAVOTTO_MCP_ROOTS 偷渡答案。

    roots/list 必须嵌在真实 tools/call 处理窗口里；拿到根后 health 能说明来源，
    随后的 open 返回真正的 MCP App metadata，而不是只证明某个 Python 函数能调。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    root_uri = project.parent.resolve().as_uri()
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {"roots": {"listChanged": True}},
                "clientInfo": {"name": "codex-test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_health",
                "arguments": {},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": "tavotto-roots-1",
            "result": {"roots": [{"uri": root_uri, "name": "fixture"}]},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": "figures"},
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    s = server.Server(rpc.StdioConnection(io.BytesIO(wire), out))
    assert s.serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]

    assert frames[1]["method"] == "roots/list"
    health = frames[2]["result"]["structuredContent"]
    assert health["roots"] == [str(project.parent.resolve())]
    assert health["root_authority"]["source"] == "mcp_roots"
    assert health["root_authority"]["mcp_roots"] == {
        "advertised": True,
        "list_changed": True,
        "state": "ready",
        "error": None,
        "compatibility_only": True,
        "deprecated_since": "2026-07-28",
    }
    opened = frames[3]["result"]
    assert not opened.get("isError"), opened.get("structuredContent")
    assert opened["structuredContent"]["stem"] == "Fig1"
    if widget.available():
        assert opened["_meta"]["ui"]["resourceUri"] == widget.RESOURCE_URI
        assert opened["_meta"]["openai/outputTemplate"] == widget.RESOURCE_URI


def test_roots_change_notification_refreshes_only_inside_the_next_tool_call(tmp_path, monkeypatch):
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {"roots": {"listChanged": True}},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_health",
                "arguments": {},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": "tavotto-roots-1",
            "result": {
                "roots": [{"uri": first.resolve().as_uri()}],
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "tavotto_health",
                "arguments": {},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": "tavotto-roots-2",
            "result": {
                "roots": [{"uri": second.resolve().as_uri()}],
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    assert server.Server(rpc.StdioConnection(io.BytesIO(wire), out)).serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [frame.get("method") for frame in frames] == [
        None,
        "roots/list",
        None,
        "roots/list",
        None,
    ]
    assert frames[2]["result"]["structuredContent"]["roots"] == [str(first.resolve())]
    refreshed = frames[4]["result"]["structuredContent"]["root_authority"]
    assert refreshed["roots"] == [str(second.resolve())]
    assert refreshed["mcp_roots"]["state"] == "ready"


def test_real_protocol_roundtrip_elicits_one_connection_scoped_root_and_opens_canvas(
    project, fake_pool, monkeypatch
):
    """当前 Codex 不声明 roots，但声明 elicitation：用户确认必须成为授权边界。"""
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    candidate = str(project.resolve())
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}},
                "clientInfo": {"name": "codex-mcp-client", "version": "0.149.1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": candidate},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": "tavotto-elicitation-1",
            "result": {
                "action": "accept",
                "content": {"approve": True},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "tavotto_health",
                "arguments": {},
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    s = server.Server(rpc.StdioConnection(io.BytesIO(wire), out))
    assert s.serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]

    prompt = frames[1]
    assert prompt["method"] == "elicitation/create"
    assert candidate in prompt["params"]["message"]
    assert prompt["params"]["requestedSchema"]["properties"]["approve"] == {
        "type": "boolean",
        "title": "允许 Tavotto 访问这个目录",
        "description": "请核对上方完整路径；不确定时保持关闭。",
        "default": False,
    }
    opened = frames[2]["result"]
    assert not opened.get("isError"), opened.get("structuredContent")
    assert opened["structuredContent"]["stem"] == "Fig1"
    if widget.available():
        assert opened["_meta"]["ui"]["resourceUri"] == widget.RESOURCE_URI
        assert opened["_meta"]["openai/outputTemplate"] == widget.RESOURCE_URI
    authority = frames[3]["result"]["structuredContent"]["root_authority"]
    assert authority["source"] == "user_elicitation"
    assert authority["roots"] == [candidate]
    assert authority["workspace_confirmation"]["lifetime"] == "mcp_connection"


def _answer_after(monkeypatch, seconds: float) -> None:
    """让宿主「过了 seconds 秒才作答」：假宿主的回帧是预先写好的，墙钟上是 0 ms。

    只替换量作答耗时的那只钟（``server._confirmation_clock``），每读一次前进
    ``seconds``——发请求前读一次、收到回应后读一次，差值正好是 ``seconds``。
    """
    ticks = iter(range(10_000))
    monkeypatch.setattr(server, "_confirmation_clock", lambda: next(ticks) * seconds)


#: 真人读完整路径、再点一下所需的量级；远高于 ``HUMAN_RESPONSE_FLOOR_S``。
A_PERSON_READING_THE_PROMPT_S = 4.0


@pytest.mark.parametrize(
    "action,state",
    [
        ("decline", "declined"),
        ("cancel", "cancelled"),
    ],
)
def test_workspace_elicitation_refusal_fails_closed(project, monkeypatch, action, state):
    """用户真的看见框并作了选择——**这一档才允许说「再问一次」**。"""
    _answer_after(monkeypatch, A_PERSON_READING_THE_PROMPT_S)
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": str(project.resolve())},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": "tavotto-elicitation-1",
            "result": {
                "action": action,
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    assert server.Server(rpc.StdioConnection(io.BytesIO(wire), out)).serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    opened = frames[2]["result"]
    assert opened["isError"] is True
    payload = opened["structuredContent"]
    assert payload["code"] == f"workspace_confirmation_{state}"
    assert payload["disposition"] == "ask_user_again"
    assert "不要自动循环重试" in payload["recovery"]
    # 用户确实作出了选择：不许被说成「宿主没把框送到用户面前」（#173 的反面）
    assert "没有把确认框送到用户面前" not in payload["error"]
    # code 是给机器的，文案是给人的：不许把 code 原样念出来
    assert payload["code"] not in payload["error"]
    assert bridge.sessions() == {}


def test_rootless_elicitation_requires_an_absolute_existing_candidate(monkeypatch):
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": "figures"},
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    assert server.Server(rpc.StdioConnection(io.BytesIO(wire), out)).serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(frames) == 2, "没有稳定基准时不应向用户展示一个猜出来的路径"
    payload = frames[1]["result"]["structuredContent"]
    assert payload["code"] == "workspace_confirmation_required"
    assert "绝对" in payload["recovery"]


@pytest.mark.parametrize("which", ["home", "parent"])
def test_rootless_elicitation_given_the_home_folder_says_too_broad(tmp_path, monkeypatch, which):
    """调用方给的**就是**绝对路径，只是它是主目录（或上级）：不弹框，也不能回「请改传绝对路径」
    ——那句恢复话术对它是错的；要回「太宽，给项目目录」（ADR 0109，Codex 在 #712 评审里指出）。"""
    home = tmp_path / "home"
    (home / "paper").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    for name in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    target = home if which == "home" else home.parent
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": str(target)},
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    assert server.Server(rpc.StdioConnection(io.BytesIO(wire), out)).serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(frames) == 2, "主目录不该弹确认框"
    payload = frames[1]["result"]["structuredContent"]
    assert payload["code"] == "workspace_root_too_broad"
    assert "项目目录" in payload["recovery"]


def test_roots_client_that_disconnects_fails_closed_without_internal_error(tmp_path, monkeypatch):
    """声明 capability 却不回答的 host 不得锁死，也不得退回插件 cwd。

    而且它**不是**「宿主根本没配」：告诉这种用户去设 `TAVOTTO_MCP_ROOTS` 之前，
    先得说清宿主已经声明了能力却没接线，否则下一步指错了地方（#173）。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {"roots": {"listChanged": False}},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": str(tmp_path)},
            },
        },
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    s = server.Server(rpc.StdioConnection(io.BytesIO(wire), out))
    assert s.serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    assert frames[1]["method"] == "roots/list"
    opened = frames[2]["result"]
    assert opened["isError"] is True
    payload = opened["structuredContent"]
    assert payload["code"] == "workspace_roots_no_response"
    assert payload["disposition"] == "fix_host_wiring"
    assert "不是用户拒绝" in payload["recovery"]
    assert all(frame.get("error", {}).get("code") != rpc.INTERNAL_ERROR for frame in frames)


# --------------------- #173：授权失败的四档不许合并 --------------------------
def _open_over_stdio(capabilities: dict, project_path: str, replies=()) -> dict:
    """走真 stdio 帧打开一次图，回 `tavotto_open_figure` 的 structuredContent。"""
    incoming = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": capabilities},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "tavotto_open_figure",
                "arguments": {"project_path": project_path},
            },
        },
        *replies,
    ]
    wire = b"".join((json.dumps(msg) + "\n").encode() for msg in incoming)
    out = io.BytesIO()
    assert server.Server(rpc.StdioConnection(io.BytesIO(wire), out)).serve_forever() == 0
    frames = [json.loads(line) for line in out.getvalue().splitlines()]
    answered = [f for f in frames if f.get("id") == 2 and "result" in f]
    assert len(answered) == 1, frames
    assert answered[0]["result"]["isError"] is True, answered
    return answered[0]["result"]["structuredContent"]


def test_the_four_workspace_authorisation_failures_do_not_collapse(tmp_path, monkeypatch):
    """四档失败 = 四个稳定 code + 四种不同的处置（issue #173）。

    现场就是把「宿主声明支持 elicitation 却从没弹框」并进了「用户拒绝」：
    用户被要求「再点一次」，而根本没有框可以点。把任意两档合并回一档，这条
    用例就红。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()

    _answer_after(monkeypatch, A_PERSON_READING_THE_PROMPT_S)
    declined = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [{"jsonrpc": "2.0", "id": "tavotto-elicitation-1", "result": {"action": "decline"}}],
    )
    # 声明了 elicitation 却一帧都不回 —— 框从没到过用户面前。
    silent = _open_over_stdio({"elicitation": {}}, str(inside))
    unconfigured = _open_over_stdio({}, str(inside))
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inside))
    out_of_scope = _open_over_stdio({}, str(outside))

    buckets = {
        "用户明确拒绝": declined,
        "宿主没弹框": silent,
        "路径越界": out_of_scope,
        "宿主没配": unconfigured,
    }
    codes = {name: body["code"] for name, body in buckets.items()}
    dispositions = {name: body["disposition"] for name, body in buckets.items()}
    assert len(set(codes.values())) == 4, codes
    assert len(set(dispositions.values())) == 4, dispositions

    assert codes["用户明确拒绝"] == "workspace_confirmation_declined"
    assert dispositions["用户明确拒绝"] == "ask_user_again"

    assert codes["宿主没弹框"] == "workspace_confirmation_no_response"
    assert dispositions["宿主没弹框"] == "fix_host_wiring"
    # 处置与「用户拒绝」正好相反：明说别再让用户点
    assert "这不是用户拒绝" in silent["recovery"]
    assert "下一步" not in silent["error"], "下一步只住在 recovery 一处，别拼进 error"
    assert "再让用户点一次也不会出现提示" in silent["recovery"]

    assert codes["路径越界"] == "path_out_of_scope"
    assert dispositions["路径越界"] == "narrow_the_path"
    # 说清允许的是哪些
    assert str(inside.resolve()) in out_of_scope["error"]
    assert out_of_scope["roots"] == [str(inside.resolve())]

    assert codes["宿主没配"] == "no_workspace_root"
    assert dispositions["宿主没配"] == "configure_roots"
    assert bridge.ROOTS_ENV in unconfigured["recovery"]

    for name, body in buckets.items():
        # 每一档都说得出「下一步做什么」，而且不是把 code 原样念给用户
        assert body["recovery"].strip(), name
        assert body["code"] not in body["recovery"], name
        assert body["code"] not in body["error"], name


def test_tool_errors_never_read_the_machine_code_out_loud(tmp_path, monkeypatch):
    """`content` 是念给用户听的那一份：**错误 + 下一步，不含 code**。

    分档做对了、出口仍把 `[workspace_confirmation_no_response]` 摆在最前面的话，
    模型多半连着念出去——用户听到一串下划线等于什么都没听到。code 只属于
    `structuredContent`（同 ADR 0021「code 稳定，文案随时可改」）。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()

    seen = []
    res = _call(
        "tavotto_open_figure", {"project_path": str(inside), "profile_id": "lab-publication-v1"}
    )
    seen.append((res, "no_workspace_root", True))
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inside))
    res = _call(
        "tavotto_open_figure", {"project_path": str(outside), "profile_id": "lab-publication-v1"}
    )
    seen.append((res, "path_out_of_scope", True))
    # 没有 recovery 的普通失败也不许把 code 念出来
    res = _call("tavotto_apply_overrides", {"session_id": "nope", "patches": []})
    seen.append((res, "unknown_session", False))

    for result, code, has_recovery in seen:
        assert result["isError"] is True
        payload = _body(result)
        text = result["content"][0]["text"]
        if code:
            assert payload["code"] == code
        assert payload["code"] not in text, payload["code"]
        assert payload["error"] in text
        if has_recovery:
            # 下一步必须真的出现在人读的那一份里，而不是只躺在结构化字段里
            assert payload["recovery"] in text


#: Codex 0.155.1 在 approval_policy = never（桌面版「完全访问」）与 codex exec 下
#: 回给 server 的原帧，逐字取自本机探针（没有 content、没有 _meta）。
CODEX_AUTO_DECLINE_FRAME = {"action": "decline"}


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_a_host_that_answers_for_the_user_is_not_a_user_refusal(tmp_path, monkeypatch, action):
    """宿主不弹框、当场替用户回拒绝：与 #173 同一个缺陷，只是答得快而不是不答。

    现场（2026-09-24 用户反馈、#38 的 08-25 跟进）：宿主声明了 elicitation，框没出现，
    server 立刻收到 decline，于是报「用户拒绝了」、叫人再点一次。这里用**真实墙钟**
    与真 stdio 帧——宿主就是这么快回的，不需要任何替身钟。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    payload = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [
            {
                "jsonrpc": "2.0",
                "id": "tavotto-elicitation-1",
                "result": {**CODEX_AUTO_DECLINE_FRAME, "action": action},
            }
        ],
    )
    assert payload["code"] == "workspace_confirmation_auto_declined"
    assert payload["disposition"] == "fix_host_wiring"
    assert payload["workspace_confirmation"]["state"] == "auto_declined"
    assert "这不是用户拒绝" in payload["recovery"]
    assert "再让用户点一次也不会出现提示" in payload["recovery"]
    # 指得出宿主侧该改的那个开关（桌面版权限下拉里的两档名字，取自 ChatGPT.app 26.917）
    assert "完全访问" in payload["recovery"] and "请求批准" in payload["recovery"]
    assert "不要自动循环重试" in payload["recovery"]
    assert bridge.sessions() == {}


@pytest.mark.parametrize(
    "answered_in,code",
    [
        (server.HUMAN_RESPONSE_FLOOR_S * 0.9, "workspace_confirmation_auto_declined"),
        (server.HUMAN_RESPONSE_FLOOR_S * 1.1, "workspace_confirmation_declined"),
    ],
)
def test_the_human_response_floor_separates_the_two_buckets(
    tmp_path, monkeypatch, answered_in, code
):
    """判据的两条边都钉住：刚低于下限是宿主代答，刚高于下限是人的选择。"""
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    _answer_after(monkeypatch, answered_in)
    payload = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [{"jsonrpc": "2.0", "id": "tavotto-elicitation-1", "result": CODEX_AUTO_DECLINE_FRAME}],
    )
    assert payload["code"] == code


def test_a_host_marked_auto_review_is_not_the_user_even_when_slow(tmp_path, monkeypatch):
    """新版 codex-rs 代答时带 ``_meta.approvals_reviewer = auto_review``：自动审核可以
    慢过真人，但它仍然不是用户——有标记就不看耗时。"""
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    _answer_after(monkeypatch, A_PERSON_READING_THE_PROMPT_S)
    payload = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [
            {
                "jsonrpc": "2.0",
                "id": "tavotto-elicitation-1",
                "result": {"action": "decline", "_meta": {"approvals_reviewer": "auto_review"}},
            }
        ],
    )
    assert payload["code"] == "workspace_confirmation_auto_declined"
    # 同样慢、标记是 user 的，才是人的选择
    _answer_after(monkeypatch, A_PERSON_READING_THE_PROMPT_S)
    payload = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [
            {
                "jsonrpc": "2.0",
                "id": "tavotto-elicitation-1",
                "result": {"action": "decline", "_meta": {"approvals_reviewer": "user"}},
            }
        ],
    )
    assert payload["code"] == "workspace_confirmation_declined"


@pytest.mark.parametrize(
    "content",
    [{"approve": False}, {}, None, {"approve": "true"}],
)
def test_accepting_without_ticking_the_box_says_to_tick_it_and_a_refusal_does_not(
    tmp_path, monkeypatch, content
):
    """issue #959：点了「确认」却没勾选复选框 ≠ 拒绝。

    两条路都 fail-closed、都不授权；但只有前者的 recovery 该告诉用户「先勾选再确认」，
    真拒绝（decline）绝不能被说成「没勾选」。
    """
    _answer_after(monkeypatch, A_PERSON_READING_THE_PROMPT_S)
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    result = {"action": "accept"} if content is None else {"action": "accept", "content": content}
    unchecked = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [{"jsonrpc": "2.0", "id": "tavotto-elicitation-1", "result": result}],
    )
    declined = _open_over_stdio(
        {"elicitation": {}},
        str(inside),
        [{"jsonrpc": "2.0", "id": "tavotto-elicitation-1", "result": {"action": "decline"}}],
    )
    assert unchecked["code"] == "workspace_confirmation_unchecked"
    assert unchecked["disposition"] == "ask_user_again"
    assert "先勾选" in unchecked["recovery"]
    assert "不要自动重试" in unchecked["recovery"]
    assert unchecked["workspace_confirmation"]["state"] == "unchecked"
    assert declined["code"] == "workspace_confirmation_declined"
    assert "勾选" not in declined["recovery"]
    assert "勾选" not in declined["error"]


def test_a_host_that_never_answers_the_prompt_is_not_a_user_refusal(tmp_path, monkeypatch):
    """超时那条腿：EOF 之外，真的等满超时也必须落在「宿主没回应」这一档。

    EOF 与超时是同一档的两个入口，但只测 EOF 会让超时那条分支从没被执行过。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    sent: list[str] = []

    def timed_out(self, label, method, params, timeout):
        sent.append(method)
        return None, f"{method} 在 {timeout:g}s 内没有响应"

    monkeypatch.setattr(server.Server, "_client_request", timed_out)
    payload = _open_over_stdio({"elicitation": {}}, str(inside))
    assert sent == ["elicitation/create"]
    assert payload["code"] == "workspace_confirmation_no_response"
    assert payload["disposition"] == "fix_host_wiring"
    assert "没有响应" in payload["error"]
    assert payload["workspace_confirmation"]["state"] == "no_response"


@pytest.mark.parametrize(
    "capabilities,request_id,method,code",
    [
        (
            {"elicitation": {}},
            "tavotto-elicitation-1",
            "elicitation/create",
            "workspace_confirmation_error",
        ),
        ({"roots": {}}, "tavotto-roots-1", "roots/list", "workspace_roots_error"),
    ],
)
def test_a_host_error_is_its_own_bucket(
    tmp_path, monkeypatch, capabilities, request_id, method, code
):
    """宿主收下请求后回了错：仍是宿主侧的问题，但与「一声不吭」是两个 code。"""
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    inside = tmp_path / "inside"
    inside.mkdir()
    payload = _open_over_stdio(
        capabilities,
        str(inside),
        [
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"{method} 没实现"},
            }
        ],
    )
    assert payload["code"] == code
    assert payload["disposition"] == "fix_host_wiring"
    assert "没实现" in payload["error"]


def test_handler_exceptions_do_not_kill_the_connection(monkeypatch):
    out = io.BytesIO()
    s = server.Server(rpc.StdioConnection(io.BytesIO(), out))
    monkeypatch.setattr(server, "_tools", lambda: 1 / 0)
    s.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
    msg = json.loads(out.getvalue())
    assert msg["id"] == 7 and msg["error"]["code"] == rpc.INTERNAL_ERROR


def test_protocol_owns_the_real_stdout(monkeypatch):
    """`hijack_stdout` 之后再取 `sys.stdout.buffer` 拿到的是 stderr。

    这条曾经真的写错过：协议帧全落到 stderr 上，host 那边表现为
    「initialize 永远等不到响应」，而且没有任何报错。
    """
    real = io.BytesIO()
    fake_stdout = io.TextIOWrapper(real, encoding="utf-8")
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    monkeypatch.setattr(rpc, "_REAL_STDOUT", None)
    rpc.StdioConnection.hijack_stdout()
    assert sys.stdout is sys.stderr  # 后续 print 一律去 stderr
    conn = rpc.StdioConnection(io.BytesIO())
    conn.result(1, {"ok": True})
    assert b'"ok"' in real.getvalue()  # 协议帧仍走真正的 stdout


def test_a_flood_of_blank_lines_does_not_blow_the_stack():
    """跳过空行必须是循环，不能是递归。

    递归会让栈深度跟着对端输入走：连续上千个裸换行（管道拥塞、被截断的
    写入都会产生）就抛 `RecursionError`，而 `serve_forever()` 只捕获
    RpcError/OSError/ValueError，于是整个 server 进程当场终止——host 那边
    看到的是「服务器意外断开」，JSON-RPC 层面一条错误响应都没有。
    """
    flood = b"\n" * 5000 + b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    conn = rpc.StdioConnection(io.BytesIO(flood), io.BytesIO())
    assert conn.read() == {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert conn.read() is None  # 空行吃完即 EOF，不是无限循环


# ------------------------------ 路径范围 ------------------------------------
def test_paths_outside_the_allowed_roots_are_refused(tmp_path, monkeypatch):
    """越界一律拒，并如实回报**规范化后的那个路径**。

    这里不拿 `/etc` 当反例：Windows 上 `os.path.realpath("/etc")` 是 `D:\\etc`，
    断言里写死 POSIX 路径只会让用例在那条腿上假红（CI 实测撞到）。
    改用一个明确落在允许根之外的兄弟目录，两个平台语义一致。
    """
    inside = tmp_path / "inside"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inside))

    assert bridge.check_scope(str(inside)) == os.path.realpath(str(inside))
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.check_scope(str(outside))
    payload = exc.value.payload()
    assert exc.value.code == "path_out_of_scope"
    # 越界绝不「就近找一个能用的」：回的是用户给的那个路径，不是某个替代品
    assert payload["path"] == os.path.realpath(str(outside))
    assert payload["roots"] == [os.path.realpath(str(inside))]


def test_allowed_roots_default_to_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    assert bridge.allowed_roots() == [str(Path(tmp_path).resolve())]


def test_relative_paths_resolve_from_one_trusted_root(monkeypatch, tmp_path):
    figures = tmp_path / "figures"
    figures.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    monkeypatch.chdir(PLUGIN / "mcp")
    assert bridge.check_scope("figures") == os.path.realpath(str(figures))


def test_relative_paths_are_not_guessed_across_multiple_roots(monkeypatch, tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, os.pathsep.join((str(first), str(second))))
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.check_scope("figures")
    assert exc.value.code == "ambiguous_workspace_root"


def test_symlink_cannot_escape_a_trusted_root(monkeypatch, tmp_path):
    inside = tmp_path / "inside"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()
    link = inside / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"当前平台不能创建目录 symlink: {exc}")
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inside))
    with pytest.raises(bridge.BridgeError) as caught:
        bridge.check_scope(str(link))
    assert caught.value.code == "path_out_of_scope"


def test_open_refuses_out_of_scope(project, fake_pool):
    res = _call("tavotto_open_figure", {"project_path": "/etc"})
    assert res["isError"] and _body(res)["code"] == "path_out_of_scope"


def test_open_without_a_profile_checks_against_readability(project, fake_pool):
    """没给 `profile_id` / `journal_id`：会话按检查依据 `readability-v1`（通用可读性）体检（ADR 0029 §6e，MCP 与画布同一口径）；
    要课题组的严格版式必须点名 `profile_id: lab-publication-v1`，点名后行为与此前相同。"""
    opened = _body(_call("tavotto_open_figure", {"project_path": str(project)}))
    assert opened["profile"]["profile_id"] == "readability-v1"
    assert opened["profile"]["label"] == "通用可读性"
    strict = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1", "stem": "Fig1"},
        )
    )
    assert strict["profile"]["profile_id"] == "lab-publication-v1"


# ------------------------------ 会话生命周期 ---------------------------------
def test_open_apply_preflight_export_close_without_any_ui(project, fake_pool, tmp_path):
    """**没有 UI 的 host 里这条链必须完整**——这就是 fallback 的验收。"""
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    assert not res.get("isError"), _body(res)
    opened = _body(res)
    sid = opened["session_id"]
    assert opened["stem"] == "Fig1"
    assert opened["manifest"]["size_mm"] == [80.0, 60.0]
    assert opened["patch_hash"].startswith("sha256:")
    assert opened["profile"]["profile_id"] == "lab-publication-v1"
    assert "counts" in opened["preflight"]
    assert res["content"][0]["text"]

    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}]
    applied = _body(_call("tavotto_apply_overrides", {"session_id": sid, "patches": patches}))
    assert applied["applied"] == 1 and applied["rejected"] == []
    # worker 拿到的是**过滤后仍保持原始顺序**的那份，与 Flask 走的完全一样
    assert fake_pool.calls[-1][2] == patches

    checks = _body(_call("tavotto_preflight", {"session_id": sid}))
    assert checks["blocking"] is True  # 7pt 撞绝对下限
    assert any(i["id"] == "font-below-absolute-floor" for i in checks["errors"])
    assert "阻断" in checks["report"]

    out_dir = tmp_path / "out"
    blocked = _call(
        "tavotto_export", {"session_id": sid, "formats": ["pdf"], "out_dir": str(out_dir)}
    )
    assert blocked["isError"] and _body(blocked)["code"] == "preflight_blocked"
    assert not out_dir.exists(), "被阻断时一张图都不该出"

    done = _body(
        _call(
            "tavotto_export",
            {
                "session_id": sid,
                "formats": ["pdf", "png"],
                "dpi": 300,
                "out_dir": str(out_dir),
                "explicit_confirm": True,
            },
        )
    )
    assert [f["format"] for f in done["files"]] == ["pdf", "png"]
    assert done["forced"] is True
    assert [f["vector"] for f in done["files"]] == [True, False]
    assert done["files"][1]["dpi"] == 300

    closed = _body(_call("tavotto_close_session", {"session_id": sid}))
    assert closed["closed"] is True
    assert "unexported_changes" not in closed  # 这一版已经导出过
    # 重复关闭不算错（Codex 可能重试）
    assert _body(_call("tavotto_close_session", {"session_id": sid}))["closed"] is False


def test_closing_a_session_with_unexported_changes_says_they_are_gone(project, fake_pool, tmp_path):
    """改过没导出就关：照关（不卡住），结果与文字都要说修改已存为草稿、用户文件没变。"""
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    plain = _body(_call("tavotto_close_session", {"session_id": sid}))
    assert plain["closed"] is True and "unexported_changes" not in plain  # 没改过不提醒

    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    first = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 9.0}]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": first})
    out_dir = tmp_path / "out"
    done = _body(
        _call(
            "tavotto_export",
            {
                "session_id": sid,
                "formats": ["pdf"],
                "out_dir": str(out_dir),
                "explicit_confirm": True,
            },
        )
    )
    assert done["files"]
    # 导出之后又改了一版：这一版没导出
    second = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 10.0}]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": second})
    res = _call("tavotto_close_session", {"session_id": sid})
    body = _body(res)
    assert body["closed"] is True and body["unexported_changes"] is True
    assert body["draft_saved"] is True  # ADR 0192：没导出的修改存成草稿，不再「已丢」
    assert "草稿" in res["content"][0]["text"] and "重新打开" in res["content"][0]["text"]


def test_closing_after_a_process_switch_still_reports_unexported_changes(project, fake_pool):
    """进程换过、会话只在落盘记录里时关：照样要说修改丢了（Codex #1903 P2）。"""
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 9.0}]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": patches})
    bridge.sessions().pop(sid)  # 模拟 server 换了进程：内存里没有，只剩记录
    res = _call("tavotto_close_session", {"session_id": sid})
    body = _body(res)
    assert body["closed"] is True and body["unexported_changes"] is True
    assert body["draft_saved"] is True  # ADR 0192：没导出的修改存成草稿，不再「已丢」
    assert "草稿" in res["content"][0]["text"] and "重新打开" in res["content"][0]["text"]
    assert bridge.sessionjournal.load(bridge._journal_dir(), sid) is None  # 记录照样删了
    assert _body(_call("tavotto_close_session", {"session_id": sid}))["closed"] is False


def test_fix_report_tells_the_agent_to_export_before_closing():
    out = {"ok": True, "exit": "fixed", "size": {}, "issues": {}}
    assert any("tavotto_export" in line for line in server.fix_report_lines(out))
    exported = dict(out, exported=[{"path": "/x/Fig1.pdf"}])
    assert not any("tavotto_export" in line for line in server.fix_report_lines(exported))
    assert not any(
        "tavotto_export" in line for line in server.fix_report_lines(dict(out, dry_run=True))
    )


def test_unknown_session_says_which_ones_exist(project, fake_pool):
    res = _call("tavotto_apply_overrides", {"session_id": "s-nope", "patches": []})
    assert res["isError"] and _body(res)["code"] == "unknown_session"


def test_patches_are_a_full_list_and_dirty_entries_are_reported(project, fake_pool):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    patches = [
        {"gid": "axes_0.xticks", "prop": "fontsize", "value": 9.0},
        {"gid": "", "prop": "x", "value": 1},  # 坏 gid
        {"gid": "a", "prop": "b", "value": float("inf")},  # 非有限浮点
    ]
    body = _body(_call("tavotto_apply_overrides", {"session_id": sid, "patches": patches}))
    # 脏条目**不静默丢**：连同原因一起交出来
    assert [d["reason"] for d in body["rejected"]] == ["bad_gid", "non_finite_float"]
    assert body["applied"] == 1
    assert fake_pool.calls[-1][2] == [patches[0]]


def test_patch_hash_is_the_canonical_one(project, fake_pool):
    from tavotto.engine import patchspec

    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    a = [{"gid": "g2", "prop": "p", "value": 1}, {"gid": "g1", "prop": "p", "value": 2}]
    b = [{"gid": "g1", "prop": "p", "value": 2}, {"gid": "g2", "prop": "p", "value": 1}]
    ha = _body(_call("tavotto_apply_overrides", {"session_id": sid, "patches": a}))["patch_hash"]
    hb = _body(_call("tavotto_apply_overrides", {"session_id": sid, "patches": b}))["patch_hash"]
    # 顺序不同、内容相同 → 同一个身份（与 patchspec 的规范化一致）
    assert ha == hb == patchspec.patch_hash(a)


def test_export_defaults_to_the_project_export_dir(project, fake_pool, monkeypatch):
    """与画布导出同一条规则（engine/config.project_export_dir），不另写一份。"""
    from tavotto.engine import config as engine_config

    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": []})
    done = _body(
        _call("tavotto_export", {"session_id": sid, "formats": ["pdf"], "explicit_confirm": True})
    )
    assert Path(done["export_dir"]) == engine_config.project_export_dir(str(project))
    assert Path(done["export_dir"]).name == "export"


def test_export_writes_a_proof_report(project, fake_pool, tmp_path):
    from tavotto.engine.brand import PROOF_KIND

    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    _call(
        "tavotto_apply_overrides",
        {
            "session_id": sid,
            "patches": [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}],
        },
    )
    done = _body(
        _call(
            "tavotto_export",
            {
                "session_id": sid,
                "formats": ["pdf"],
                "explicit_confirm": True,
                "out_dir": str(tmp_path / "out"),
            },
        )
    )
    proof = json.loads(Path(done["proof_path"]).read_text(encoding="utf-8"))
    assert proof["kind"] == PROOF_KIND and proof["version"] == 2
    assert proof["source"] == "codex-mcp"
    assert proof["profile"]["profile_id"] == "lab-publication-v1"
    assert proof["profile"]["profile_version"]
    assert proof["forced"] is True and proof["acknowledged"]
    assert proof["patch_hash"] == done["patch_hash"]
    assert any(c["id"] == "font-below-absolute-floor" for c in proof["checks"])
    assert "not_verifiable" in proof


def test_journal_override_reaches_preflight(project, fake_pool):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    base = _body(_call("tavotto_preflight", {"session_id": sid}))
    assert not any(i["id"] == "page-width" for i in base["errors"])
    tight = _body(
        _call(
            "tavotto_preflight",
            {"session_id": sid, "journal": {"widths_mm": {"single": 55.0, "double": 120.0}}},
        )
    )
    assert any(i["id"] == "page-width" for i in tight["errors"])
    assert tight["profile"]["journal"]["widths_mm"]["double"] == 120.0


def test_bad_format_and_dpi_are_refused(project, fake_pool):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    assert (
        _body(_call("tavotto_export", {"session_id": sid, "formats": ["docx"]}))["code"]
        == "bad_format"
    )
    assert _body(_call("tavotto_export", {"session_id": sid, "dpi": 0}))["code"] == "bad_dpi"


def test_a_directory_without_a_registry_is_a_clear_error(tmp_path, monkeypatch, fake_pool):
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    empty = tmp_path / "empty"
    empty.mkdir()
    res = _call(
        "tavotto_open_figure", {"project_path": str(empty), "profile_id": "lab-publication-v1"}
    )
    assert res["isError"]
    assert _body(res)["code"] in ("no_registry", "no_figure")


def test_session_eviction_keeps_the_lid_on(batch_project, batch_pool, monkeypatch):
    """四张**不同**的图逐张打开：账本封顶，最后开的那张一定在。

    （用不同的 stem 是必须的：同一张图重复 open 会沿用同一个会话，压根不新建，
    那样量的就不是「盖子还在不在」了。）
    """
    batch_pool()
    monkeypatch.setattr(bridge, "MAX_SESSIONS", 2)
    ids = [
        _body(
            _call(
                "tavotto_open_figure",
                {
                    "project_path": str(batch_project),
                    "stem": stem,
                    "profile_id": "lab-publication-v1",
                },
            )
        )["session_id"]
        for stem in BATCH_STEMS
    ]
    assert len(set(ids)) == 4
    assert len(bridge.sessions()) == 2
    assert ids[-1] in bridge.sessions()


def test_eviction_says_out_loud_who_it_dropped(batch_project, batch_pool, monkeypatch):
    """静默淘汰的表现是「我的 session_id 突然不认识了，而我什么都没做」。"""
    batch_pool()
    monkeypatch.setattr(bridge, "MAX_SESSIONS", 2)
    first = _body(
        _call(
            "tavotto_open_figure",
            {
                "project_path": str(batch_project),
                "stem": BATCH_STEMS[0],
                "profile_id": "lab-publication-v1",
            },
        )
    )["session_id"]
    for stem in BATCH_STEMS[1:3]:
        res = _call(
            "tavotto_open_figure",
            {"project_path": str(batch_project), "stem": stem, "profile_id": "lab-publication-v1"},
        )
    body, text = _body(res), res["content"][0]["text"]
    assert body["evicted_sessions"] == [first]
    assert first in text and "挤掉" in text
    assert first not in bridge.sessions()


def test_reopening_the_same_figure_reuses_its_session(batch_project, batch_pool):
    """同一张图不开第二个会话——多占一格的代价是别人被挤掉。"""
    batch_pool()
    args = {
        "project_path": str(batch_project),
        "stem": BATCH_STEMS[0],
        "profile_id": "lab-publication-v1",
    }
    first = _body(_call("tavotto_open_figure", args))
    again = _call("tavotto_open_figure", args)
    body = _body(again)
    assert body["session_id"] == first["session_id"] and body["reused"] is True
    assert first["reused"] is False
    assert len(bridge.sessions()) == 1
    assert "沿用" in again["content"][0]["text"]
    # 沿用也**重渲染一次**：manifest / SVG 必须与会话此刻的状态配对（ADR 0022）
    assert body["manifest"] and body["svg"]


def test_an_edited_figure_is_reopened_as_a_new_session(batch_project, batch_pool):
    """改过的会话不许沿用：画布 seed 的是 overrides=[]，账本会与引擎对不上。"""
    batch_pool()
    args = {
        "project_path": str(batch_project),
        "stem": BATCH_STEMS[0],
        "profile_id": "lab-publication-v1",
    }
    first = _body(_call("tavotto_open_figure", args))["session_id"]
    _call(
        "tavotto_apply_overrides",
        {
            "session_id": first,
            "patches": [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}],
        },
    )
    body = _body(_call("tavotto_open_figure", args))
    assert body["session_id"] != first and body["reused"] is False
    # 老会话原样留着（用户的修改没被谁悄悄丢掉），新会话是干净的
    assert bridge.sessions()[first].patches
    assert bridge.sessions()[body["session_id"]].patches == []


def test_opening_one_for_the_canvas_after_a_full_batch_keeps_the_batch(
    batch_project, batch_pool, monkeypatch
):
    """P2 ①：批量填满预算之后，照指引再单独打开其中一张，原批次一个都不能少。

    旧行为下这一步会新建会话 → `_evict_if_needed()` 静默挤掉这批里最久没用的
    那个，而那正好是先开的第一张。
    """
    batch_pool()
    monkeypatch.setattr(bridge, "MAX_SESSIONS", 4)
    batch = _body(
        _call(
            "tavotto_open_figure",
            {
                "project_path": str(batch_project),
                "stems": BATCH_STEMS,
                "profile_id": "lab-publication-v1",
            },
        )
    )
    assert batch["counts"]["opened"] == 4
    before = dict(bridge.sessions())
    # 指引里那句「要在画布里改哪一张，就用 stem 单独调一次」——照做
    again = _call(
        "tavotto_open_figure", {"project_path": str(batch_project), "stem": BATCH_STEMS[0]}
    )
    body = _body(again)
    assert body["reused"] is True and body["evicted_sessions"] == []
    assert set(bridge.sessions()) == set(before), "原批次的会话一个都不许少"
    # 而且它带得出画布（单图那一路照常挂 _meta）
    assert ("_meta" in again) is widget.available()
    for entry in batch["opened"]:
        assert entry["session_id"] in bridge.sessions()


def test_a_crashing_preflight_never_takes_the_batch_with_it(batch_project, batch_pool):
    """P2 ②：预检抛 BridgeError 之外的东西，已经开好的会话与 id 一个都不能丢。"""
    batch_pool()
    real = bridge.run_preflight

    def crash(session_id, **kw):
        if bridge.sessions()[session_id].stem == "XPS_C_Ti_800C":
            raise IndexError("list index out of range")  # 畸形 manifest 几何
        return real(session_id, **kw)

    import unittest.mock

    with unittest.mock.patch.object(bridge, "run_preflight", crash):
        res = _call(
            "tavotto_open_figure", {"project_path": str(batch_project), "stems": BATCH_STEMS}
        )
    assert not res.get("isError"), "预检炸了不许把整批变成一条错误"
    body = _body(res)
    assert [e["stem"] for e in body["opened"]] == BATCH_STEMS
    for entry in body["opened"]:
        assert entry["session_id"] in bridge.sessions()
    bad = next(e for e in body["opened"] if e["stem"] == "XPS_C_Ti_800C")
    # 「意料之外的异常」与「预期内的失败」是两档：code 分得开，都不算通过
    assert bad["preflight"]["code"] == "preflight_crashed"
    assert "IndexError" in bad["preflight"]["error"]
    assert body["preflight"]["unknown_stems"] == ["XPS_C_Ti_800C"]
    assert body["preflight"]["blocking_stems"] == []


def test_a_crashing_preflight_never_takes_a_single_open_with_it(batch_project, batch_pool):
    """同一条判据的另一个消费点：单图那一路的会话也不能被预检带走。"""
    batch_pool()

    def crash(session_id, **kw):
        raise ValueError("bad bbox")

    import unittest.mock

    with unittest.mock.patch.object(bridge, "run_preflight", crash):
        res = _call(
            "tavotto_open_figure", {"project_path": str(batch_project), "stem": BATCH_STEMS[0]}
        )
    assert not res.get("isError"), _body(res)
    body = _body(res)
    assert body["session_id"] in bridge.sessions()
    assert body["preflight"]["code"] == "preflight_crashed"
    assert "不等于通过" in res["content"][0]["text"]
    # 会话是好的：拿它继续改图必须成功
    applied = _call(
        "tavotto_apply_overrides",
        {
            "session_id": body["session_id"],
            "patches": [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 9.0}],
        },
    )
    assert not applied.get("isError"), _body(applied)


# ------------------------------ 画布产物 ------------------------------------
def test_widget_artifact_is_in_sync_with_the_frontend():
    """产物过期 = 用户装到的是旧画布。指纹算法纯 Python，CI 不需要 Node。"""
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_mcp_widget

    override = os.environ.get("TAVOTTO_MCP_WIDGET")
    out = Path(override) if override else build_mcp_widget.OUT
    have = build_mcp_widget.current_fingerprint(out)
    if have is None:
        pytest.skip("画布产物未构建（源码检出后跑一次 scripts/build_mcp_widget.py）")
    assert have == build_mcp_widget.source_fingerprint(), (
        "codex-plugin/mcp/widget/canvas.html 与 web/src 不同步，"
        "跑一次 python scripts/build_mcp_widget.py"
    )


def test_widget_check_tells_missing_apart_from_stale(tmp_path, monkeypatch, capsys):
    """`--check` 的三档必须分得开：**不存在** ≠ **过期**。

    上一版把两者并成一句「产物过期……产物里是 None」。措辞不是重点，**处置
    不同才是**：刚 clone 下来还没跑过构建的人看到「过期」会去找自己改坏了
    什么；而在发布链上「不存在」意味着打出去的插件没有画布，是致命的。
    调用方按退出码分流（0 / 1 / 2），不靠读那句中文。
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_mcp_widget

    out = tmp_path / "canvas.html"
    monkeypatch.setattr(build_mcp_widget, "OUT", out)

    # 不存在 → 2，而且那句话要说「还没构建」，不是「过期」
    assert build_mcp_widget.main(["--check"]) == 2, "产物不存在时必须是 2，不能与过期共用 1"

    # 存在但指纹对不上 → 1
    out.write_text(f"{build_mcp_widget.STAMP}deadbeefdeadbeef -->\n", encoding="utf-8")
    assert build_mcp_widget.main(["--check"]) == 1, "指纹不符是「过期」，退 1"

    # **存在但指纹读不出来 → 也是 1，不是 2**：截断的产物、或早于打戳那一版的
    # 旧产物，`current_fingerprint()` 同样回 None。拿那个返回值当「文件在不在」
    # 的代理，就会对着一个明明躺在磁盘上的文件说「它不存在」，并让调用方按
    # 「还没构建」处置——而正确动作是重建。评审 P2 抓的就是这一条。
    out.write_text("<!-- 截断了", encoding="utf-8")
    capsys.readouterr()  # 先清空：前两步的 stderr 还在缓冲里，不清就是量错对象
    rc = build_mcp_widget.main(["--check"])
    assert rc == 1, f"存在但读不出指纹是「过期」，退 1；实得 {rc}"
    err = capsys.readouterr().err
    assert "不存在" not in err, f"文件明明在，不许说它不存在：{err}"

    # 指纹对上 → 0
    out.write_text(
        f"{build_mcp_widget.STAMP}{build_mcp_widget.source_fingerprint()} -->\n",
        encoding="utf-8",
    )
    assert build_mcp_widget.main(["--check"]) == 0


def test_widget_resource_is_self_contained():
    """CSP 声明的是空 connectDomains：画布不许发任何跨源请求。"""
    if not widget.available():
        pytest.skip("画布产物未构建")
    meta = widget.resource_meta()
    assert meta["ui"]["csp"] == {"connectDomains": [], "resourceDomains": []}
    assert meta["ui"]["resourceUri"] == widget.RESOURCE_URI
    assert meta["openai/outputTemplate"] == widget.RESOURCE_URI
    html = widget.html()
    # 单文件才塞得进 MCP 资源：外链的 <script src> / <link href> 在 iframe 里
    # 根本没有可寻址的来源（我们也刻意把 resourceDomains 留空）。
    # 只看**标签**，不看正文——压缩过的 JS 里满地都是 `src=`。
    import re as _re

    externals = [
        m.group(0)
        for m in _re.finditer(r"<(?:script|link)\b[^>]*>", html, _re.I)
        if _re.search(r'\b(?:src|href)\s*=\s*"(?!data:)', m.group(0), _re.I)
    ]
    assert not externals, f"画布 HTML 里有外链: {externals[:3]}"
    assert "<script" in html and "<style" in html
    contents = widget.resource_contents()
    assert contents["mimeType"] == "text/html;profile=mcp-app"


def test_server_degrades_cleanly_without_the_widget(monkeypatch):
    """没有 UI 产物时**不声明资源、不挂 _meta**，五个工具照常可用。"""
    monkeypatch.setattr(widget, "available", lambda: False)
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    assert s.dispatch("resources/list", {})["resources"] == []
    assert "resources" not in s.dispatch("initialize", {})["capabilities"]
    assert all("_meta" not in t for t in s.dispatch("tools/list", {})["tools"])


def test_missing_widget_is_said_out_loud_on_open(project, fake_pool, monkeypatch):
    """产物缺失时 open 照常干活，但**必须把「这次没有画布、为什么」说出口**
    ——不说的话用户看到的是「说好的画布呢」，零线索（C5 假成功修复）。"""
    monkeypatch.setattr(widget, "available", lambda: False)
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert body["ok"] is True  # 工具本身没坏
    assert body["canvas_ui"]["available"] is False
    assert body["canvas_ui"]["code"] == "widget_missing"
    assert "内嵌画布不可用" in res["content"][0]["text"]
    assert "_meta" not in res


def test_resources_read_for_a_missing_widget_is_an_explicit_error(monkeypatch):
    """URI 对、文件不在：报「缺失 + 怎么修」，绝不回一段空 HTML（白框）。"""
    monkeypatch.setattr(widget, "available", lambda: False)
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    with pytest.raises(rpc.RpcError, match="画布资源缺失"):
        s.dispatch("resources/read", {"uri": widget.RESOURCE_URI})


def test_health_tool_reports_capabilities(project, fake_pool):
    """能力体检：引擎版本、画布可用性、允许的根——出图前的第一站。"""
    res = _call("tavotto_health", {})
    body = _body(res)
    assert body["ok"] is True and body["engine"]["available"] is True
    assert body["canvas"]["resource_uri"] == widget.RESOURCE_URI
    assert body["roots"], "允许的根要能看见"
    assert "health_ms" in body["timings"]
    assert "_meta" not in res, "体检不挂 UI——它的产出是文字"


# ===========================================================================
# Codex review (#8/#10) 抓到的那批：桥接层的边界、会话生命周期与导出判据
# ===========================================================================


# ------------------------------ 允许的项目根 ---------------------------------
def test_plugin_cwd_is_not_a_workspace(monkeypatch):
    """装好的插件里 cwd 就是**插件自己的目录**（`./mcp/server.py` 靠它解析）。

    「不给 TAVOTTO_MCP_ROOTS 就用 cwd」在真实安装下于是把用户工作区里的
    每一张图都判成 `path_out_of_scope`——默认流程根本跑不起来，而报出来的
    话又与真实原因（谁都没设过那个变量）毫不相干。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    assert bridge.allowed_roots() == []
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.check_scope(str(PLUGIN / "mcp"))
    # 说清楚要设什么，而不是甩一句「不在允许范围内」
    assert exc.value.code == "no_workspace_root"
    assert bridge.ROOTS_ENV in str(exc.value)


def test_deleted_plugin_cwd_is_a_structured_missing_root(monkeypatch, tmp_path):
    """插件热更新会替换缓存目录，旧 MCP 进程的 cwd 随后可能已被删除。

    ``resources/list`` 不读 cwd，所以画布资源仍能被发现；旧实现直到
    ``tools/call`` 才在 ``os.getcwd()`` 抛 ``ENOENT``，host 最终只看见
    ``-32603 Internal error``。体检必须继续可用，而任何文件操作都应保持
    fail-closed，返回可恢复的 ``no_workspace_root``。
    """
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)

    def deleted_cwd():
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(bridge.os, "getcwd", deleted_cwd)

    def must_not_resolve_without_a_root(_path):
        raise AssertionError("没有安全边界时不应规范化目标路径")

    monkeypatch.setattr(bridge.os.path, "realpath", must_not_resolve_without_a_root)

    health = _call("tavotto_health", {})
    assert not health.get("isError")
    assert _body(health)["roots"] == []

    opened = _call(
        "tavotto_open_figure", {"project_path": str(tmp_path), "profile_id": "lab-publication-v1"}
    )
    assert opened["isError"] is True
    assert _body(opened)["code"] == "no_workspace_root"


@pytest.mark.parametrize("name", bridge.WORKSPACE_ENVS)
def test_host_workspace_env_supplies_the_default_root(monkeypatch, tmp_path, name):
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for other in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(other, raising=False)
    monkeypatch.chdir(PLUGIN / "mcp")
    monkeypatch.setenv(name, str(tmp_path))
    assert bridge.allowed_roots() == [os.path.realpath(str(tmp_path))]


def test_protocol_root_survives_a_deleted_plugin_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    for name in bridge.WORKSPACE_ENVS:
        monkeypatch.delenv(name, raising=False)
    nested = tmp_path / "nested"
    nested.mkdir()
    resolved_tmp_path = str(tmp_path.resolve())
    resolved_nested = str(nested.resolve())
    bridge.observe_mcp_client("2025-11-25", {"roots": {}}, {})
    bridge.accept_protocol_roots({"roots": [{"uri": tmp_path.as_uri()}]})

    def deleted_cwd():
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(bridge.os, "getcwd", deleted_cwd)
    assert bridge.allowed_roots() == [resolved_tmp_path]
    assert bridge.check_scope(str(nested)) == resolved_nested


def test_open_session_is_revoked_when_host_switches_workspace(
    project, fake_pool, monkeypatch, tmp_path
):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    sid = opened["session_id"]
    other = tmp_path / "other-workspace"
    other.mkdir()

    monkeypatch.delenv(bridge.ROOTS_ENV, raising=False)
    bridge.observe_mcp_client("2025-11-25", {"roots": {"listChanged": True}}, {})
    bridge.accept_protocol_roots({"roots": [{"uri": other.resolve().as_uri()}]})
    result = _call("tavotto_apply_overrides", {"session_id": sid, "patches": []})
    assert result["isError"] is True
    assert _body(result)["code"] == "workspace_root_changed"
    assert sid not in bridge.sessions()


def test_open_session_is_revoked_when_project_retargets_outside_workspace(
    project, fake_pool, tmp_path, tmp_path_factory
):
    """会话不能在项目目录被换成越界 symlink 后继续复用旧的词法路径。"""
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    sid = opened["session_id"]
    worker_calls = len(fake_pool.calls)

    original = tmp_path / "figures-before-retarget"
    project.rename(original)
    outside = tmp_path_factory.mktemp("outside-workspace")
    try:
        project.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"当前平台不能创建目录 symlink: {exc}")

    result = _call("tavotto_apply_overrides", {"session_id": sid, "patches": []})
    assert result["isError"] is True
    assert _body(result)["code"] == "workspace_root_changed"
    assert sid not in bridge.sessions()
    assert len(fake_pool.calls) == worker_calls


def test_session_project_is_recanonicalized_before_worker_access(
    project, fake_pool, monkeypatch, tmp_path_factory
):
    """Windows 无 symlink 权限时也要确定会话检查真的重新解析当前目标。"""
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    sid = opened["session_id"]
    worker_calls = len(fake_pool.calls)
    stored_project = os.path.normcase(os.path.normpath(opened["project"]))
    outside = str(tmp_path_factory.mktemp("simulated-retarget").resolve())
    original_canonical_path = bridge.canonical_path

    def retargeted(path):
        if os.path.normcase(os.path.normpath(str(path))) == stored_project:
            return outside
        return original_canonical_path(path)

    monkeypatch.setattr(bridge, "canonical_path", retargeted)
    result = _call("tavotto_apply_overrides", {"session_id": sid, "patches": []})
    assert result["isError"] is True
    assert _body(result)["code"] == "workspace_root_changed"
    assert _body(result)["resolved_project"] == outside
    assert sid not in bridge.sessions()
    assert len(fake_pool.calls) == worker_calls


def test_registry_outside_the_root_is_never_written(tmp_path, monkeypatch, fake_pool):
    """**范围校验要在 `ensure_registered` 之前**——后者是写操作。

    允许的根嵌套在一个本身已是图库的目录下面时，`resolve_target` 会向上走到
    那个父目录。旧顺序是「先登记再校验」：调用最终被拒，可范围外那份注册表
    **已经被改过了**，边界形同虚设。
    """
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    reg = outer / "tavotto_registry.json"
    before = json.dumps({"scripts": {"a.py": {"entry": "main", "stems": ["A"]}}})
    reg.write_text(before, encoding="utf-8")
    # 脚本必须是**能被静态扫描认出来**的形态：那样 ensure_registered 才真的
    # 会去写 outer/tavotto_registry.json（实测 status=merged）。写不动的脚本会让
    # 这条用例变成空转的门禁——它还在报平安。
    (inner / "fig1.py").write_text(
        "import matplotlib.pyplot as plt\n\n\n"
        'def main():\n    fig = plt.figure()\n    fig.savefig("Fig1.pdf")\n',
        encoding="utf-8",
    )
    (inner / "Fig1.pdf").write_bytes(b"%PDF-1.4\n")
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inner))  # 只允许 inner

    with pytest.raises(bridge.BridgeError) as exc:
        bridge.open_figure(str(inner / "Fig1.pdf"))
    assert exc.value.code == "path_out_of_scope"
    assert reg.read_text(encoding="utf-8") == before, "范围外的注册表被改写了"


# ------------------------------ 会话生命周期 ---------------------------------
def test_failed_first_render_leaves_no_session_behind(project, monkeypatch):
    """渲染失败时调用方只拿到错误，**永远拿不到 session_id**，也就关不掉它。

    先登记后渲染的话，反复失败的 open 会把账本堆满，再靠 `_evict_if_needed()`
    把**真正在用的**会话挤出去。
    """

    class Boom:
        rev = 0
        generation = 1

        def override(self, *a, **k):
            raise bridge.engine_pool.WorkerError("脚本自己抛了", code="build_failed")

    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: Boom())
    for _ in range(bridge.MAX_SESSIONS + 3):
        with pytest.raises(bridge.BridgeError):
            bridge.open_figure(str(project))
    assert bridge.sessions() == {}, "失败的 open 在账本里留下了够不着的会话"


def test_preview_png_failure_still_hands_back_the_session(project, fake_pool, monkeypatch):
    """位图那一跳失败不能把会话变成「够不着的幽灵」。

    主渲染成功后会话已经登记，而 `include_png` 的位图是**第二次独立的
    worker 调用**（超时/崩溃/磁盘错误都可能）。让它抛出去的话，调用方拿到
    的是一条 isError 结果、里面没有 session_id——这条会话谁也关不掉，占着
    账本直到被 `_evict_if_needed()` 挤掉，而被挤掉的往往是真正在用的那条。
    位图是顺带产物：降级，但如实回一个 code（不静默）。
    """

    def boom(*a, **k):
        raise bridge.BridgeError("位图挂了", code="preview_failed")

    monkeypatch.setattr(bridge, "preview_png", boom)
    out = bridge.open_figure(str(project), include_png=True)
    assert out["ok"] is True
    assert out["session_id"] in bridge.sessions(), "会话必须还够得着"
    assert "preview_png_base64" not in out
    assert out["preview_png_error"] == "preview_failed"  # 不静默


def test_unreadable_preview_file_is_still_a_bridge_error(project, fake_pool, tmp_path):
    """worker 说成了、文件却读不出来，也必须走降级而不是裸 OSError。

    `Path(path).read_bytes()` 那一步在 try 之外，抛的是 OSError（被杀毒隔离、
    磁盘满、缓存目录被清都会）。`open_figure` 的降级只接 BridgeError，接不住
    它——那条刚登记的会话又变回谁也够不着的幽灵，正是这次修复要堵的洞。
    """
    # worker 报告成功、文件却不在（被杀毒隔离、缓存目录被清、磁盘满写了个寂寞）
    fake_pool.preview_png = lambda stem, patches, width, tag: str(tmp_path / "gone" / "nope.png")
    out = bridge.open_figure(str(project), include_png=True)
    assert out["ok"] is True
    assert out["session_id"] in bridge.sessions()
    assert out["preview_png_error"] == "preview_unreadable"


def test_every_operation_reacquires_the_worker_from_the_pool(project, monkeypatch):
    """池按 MAX_ALIVE 淘汰，桥的会话上限是另一个数——两者必然打架。

    抱着 worker 引用的话，第 4 个脚本一开，第 1 个会话手里那个已经被池
    shutdown 了，可它在账本里还「开着」：用户看到「会话还在，一 apply 就说
    worker 死了」，且没有任何办法恢复。
    """
    workers = [FakeWorker()]
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: workers[-1])
    sid = bridge.open_figure(str(project))["session_id"]
    assert workers[0].calls, "第一次渲染应当用当时池里那个"

    # 池把它淘汰后重建了：现在 get() 回的是另一个对象
    workers.append(FakeWorker())
    bridge.apply_overrides(sid, [])
    assert workers[1].calls, "后续操作没有向池重新要 worker，还抱着旧引用"

    # 导出与位图预览同理
    workers.append(FakeWorker())
    bridge.export(sid, formats=["pdf"])
    assert workers[2].exported, "导出还在用旧的 worker 引用"


# -------------------------------- 导出判据 ----------------------------------
def _open(project) -> str:
    return bridge.open_figure(str(project))["session_id"]


def test_export_default_dir_goes_through_check_scope(project, fake_pool, tmp_path, monkeypatch):
    """项目设置里的 `export_dir` 可以是任意绝对路径（桌面版下完全合法）。

    默认值不过尺的话，一个对桌面版有效的项目就能让导出落到 MCP 的边界之外
    ——而调用方**显式**传同一个路径反而会被拒。
    """
    sid = _open(project)
    outside = tmp_path.parent / "elsewhere-export"
    monkeypatch.setattr(bridge.engine_config, "project_export_dir", lambda *a, **k: outside)
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.export(sid, formats=["pdf"])
    assert exc.value.code == "path_out_of_scope"
    assert not outside.exists(), "被拒之前就已经把目录建出来了"


def test_png_below_the_profile_dpi_needs_explicit_confirm(project, fake_pool):
    """`dpi=72` 以前只要是正数就放行，proof 里还盖着「已按规范检查」的章。"""
    sid = _open(project)
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.export(sid, formats=["png"], dpi=72)
    assert exc.value.code == "preflight_blocked"
    ids = [i["id"] for i in exc.value.extra["preflight"]["errors"]]
    assert "raster-dpi" in ids, "低 dpi 没进预检结论"
    # 明确要求后可以出，但要记进 proof
    done = bridge.export(sid, formats=["png"], dpi=72, explicit_confirm=True)
    assert done["forced"] is True
    assert "raster-dpi" in done["acknowledged"]
    # 矢量格式不吃这条
    assert bridge.export(sid, formats=["pdf"], dpi=72)["files"][0]["format"] == "pdf"


def test_default_formats_follow_the_profile_of_this_call(project, fake_pool):
    """带了 journal 覆盖时，预检与 proof 盖的是新 profile 的章——格式也必须是。"""
    sid = _open(project)
    done = bridge.export(
        sid,
        formats=[],
        journal={
            "name": "Some Journal",
            "preferred_formats": {"export_default": ["svg"]},
        },
    )
    assert [f["format"] for f in done["files"]] == ["svg"]


# ------------- issue #224：这条入口走统一导出管线，不是第二份实现 -------------
class _FlakyWorker(FakeWorker):
    """指定的那个格式渲染时炸掉，其余照常。"""

    def __init__(self, failing: str) -> None:
        super().__init__()
        self.failing = failing

    def export(self, stem, patches, path, fmt="pdf", dpi=600):
        if fmt == self.failing:
            raise bridge.engine_pool.WorkerError(f"{fmt} 渲染炸了", code="render_failed")
        return super().export(stem, patches, path, fmt, dpi)


class _PeekingWorker(FakeWorker):
    """每次渲染**之前**看一眼最终目录里已经有什么，并记下拿到的目标路径。"""

    def __init__(self, final_dir: Path) -> None:
        super().__init__()
        self.final_dir = final_dir
        self.seen: list[list[str]] = []
        self.targets: list[Path] = []

    def export(self, stem, patches, path, fmt="pdf", dpi=600):
        self.seen.append(
            sorted(p.name for p in self.final_dir.iterdir()) if self.final_dir.exists() else []
        )
        self.targets.append(Path(path))
        return super().export(stem, patches, path, fmt, dpi)


def test_export_names_come_from_the_shared_filename_rules(project, fake_pool, tmp_path):
    """`tests/golden/filename_vectors.json` 现在也守着 MCP 这条路（#224）。

    以前这条入口自己拼名字（`_safe_stem` 是 `exportreq._LEGACY_STEM` 的第二份
    抄写），于是同源对的向量**一条也够不着它**。现在名字全部来自
    `exportreq.legacy_stem()` + `exportjob._plan_names()`，判据就能直接拿那份
    向量逐条驱动这条路。

    期望值**从规则算出来**，不是照抄向量的 `reason`：旧契约的名字是
    `<stem>_<MMDD_HHMMSS>`，一个本身合法的 120 字名字接上 12 个字符的时间戳
    之后就超了 `FILENAME_MAX`——**判据的主语是磁盘上那个名字**，不是用户
    给的那半截。
    """
    import re as _re

    from tavotto.engine import exportreq

    vectors = json.loads(
        (ROOT / "tests" / "golden" / "filename_vectors.json").read_text(encoding="utf-8")
    )
    sid = _open(project)
    checked_ok = checked_bad = 0
    for i, case in enumerate(vectors["check"]):
        raw = case["name"]
        # 空 stem 走的是会话自己的 stem（这条入口的兜底），不是 `legacy_stem` 的
        base = exportreq.legacy_stem(raw or bridge.get_session(sid).stem)
        out = tmp_path / f"names-{i}"
        # 时间戳的长度是固定的，拿一个同形状的探针问一次同一份规则
        bad = exportreq.check_filename(f"{base}_0101_000000")
        if bad is not None:
            with pytest.raises(bridge.BridgeError) as exc:
                bridge.export(sid, formats=["pdf"], stem=raw, out_dir=str(out))
            assert exc.value.code == "bad_filename", raw
            assert not out.exists() or not list(out.iterdir()), "被拒之后还留下了文件"
            checked_bad += 1
            continue
        done = bridge.export(sid, formats=["pdf"], stem=raw, out_dir=str(out))
        name = Path(done["files"][0]["path"]).name
        assert _re.fullmatch(rf"{_re.escape(base)}_\d{{4}}_\d{{6}}\.pdf", name), (raw, name)
        # 落到磁盘上的那个名字，**它自己**要过得了跨平台规则
        assert exportreq.check_filename(name[: -len(".pdf")]) is None, name
        assert (out / name).is_file()
        checked_ok += 1
    assert checked_ok > 20 and checked_bad >= 2, (checked_ok, checked_bad)


def test_one_format_failing_is_partial_and_publishes_nothing_for_it(project, monkeypatch, tmp_path):
    """一个格式挂了：另一个照常交付，失败那项带自己的 code，**盘上不留半套**。

    以前是 `raise BridgeError` —— 已经写进最终目录的 PDF 留在那儿，调用方
    只看到一句"导出失败"。`partial` 是独立一档（ADR 0031 §4）。
    """
    from tavotto.engine import exportjob as engine_exportjob

    worker = _FlakyWorker("png")
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    sid = _open(project)
    out = tmp_path / "partial"
    done = bridge.export(sid, formats=["pdf", "png"], out_dir=str(out))

    assert done["status"] == engine_exportjob.STATUS_PARTIAL
    assert done["ok"] is False, "半成的导出被报成了全部成功"
    by_fmt = {f["format"]: f for f in done["files"]}
    assert by_fmt["pdf"]["status"] == "done"
    assert Path(by_fmt["pdf"]["path"]).read_bytes().startswith(b"%PDF")
    assert by_fmt["png"]["status"] == "failed"
    assert by_fmt["png"]["error"]["code"] == "render_failed"
    assert by_fmt["png"]["path"] is None
    # 判据的主语是**磁盘上的字节**：失败的那一项在最终目录里一个文件都没有
    assert not list(out.glob("*.png")), sorted(p.name for p in out.iterdir())
    assert not [p for p in out.iterdir() if p.name.startswith(engine_exportjob.TMP_PREFIX)], (
        "临时目录没清掉"
    )


def test_every_format_failing_is_still_an_error(project, monkeypatch, tmp_path):
    """全挂 = `failed`，仍然抛结构化错误（调用方的错误契约一个字节不变）。

    导出目录里**一张图都没有**；留档仍然会写出来——那是统一管线对所有入口
    一视同仁的行为（画布那条路同样如此），而它如实记着"这次落盘的文件：无"。
    """
    from tavotto.engine import exportjob as engine_exportjob

    worker = _FlakyWorker("pdf")
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    sid = _open(project)
    out = tmp_path / "allfail"
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.export(sid, formats=["pdf"], out_dir=str(out))
    assert exc.value.code == "render_failed"
    assert not list(out.glob("*.pdf")), "全失败还在导出目录里留下了图"
    assert not [p for p in out.iterdir() if p.name.startswith(engine_exportjob.TMP_PREFIX)]
    leftover = json.loads(next(out.glob("*_proof.json")).read_text(encoding="utf-8"))
    assert leftover["files"] == []


def test_files_are_published_only_after_every_format_is_rendered(project, monkeypatch, tmp_path):
    """**临时目录 → 全部产出完成 → 原子 replace**（ADR 0031 §4 第 1 条）。

    直接写最终路径的话，第二个格式渲染到一半时第一个格式的成品已经躺在导出
    目录里了——中途断电/被杀就是"半套文件"。这条用例量的正是那一刻的磁盘。
    """
    from tavotto.engine import exportjob as engine_exportjob

    out = tmp_path / "atomic"
    out.mkdir()
    worker = _PeekingWorker(out)
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    sid = _open(project)
    done = bridge.export(sid, formats=["pdf", "png"], out_dir=str(out))

    assert len(worker.seen) == 2
    for snapshot in worker.seen:
        assert not [n for n in snapshot if n.endswith((".pdf", ".png"))], (
            f"还没全部渲完，成品就已经在最终目录里了：{snapshot}"
        )
    # 渲染写的是作业私有的临时目录，不是最终路径
    for target in worker.targets:
        assert target.parent.name.startswith(engine_exportjob.TMP_PREFIX), target
        assert target.parent.parent == out
    assert sorted(Path(f["path"]).suffix for f in done["files"]) == [".pdf", ".png"]
    assert all(Path(f["path"]).is_file() for f in done["files"])
    assert not [p for p in out.iterdir() if p.name.startswith(engine_exportjob.TMP_PREFIX)]


def test_the_proof_report_is_named_and_published_by_the_job(project, fake_pool, tmp_path):
    """留档也由作业命名与落盘：同一个时间戳、旧后缀 `_proof.json` 一字未改。

    自己拼名字的下场 ADR 0031 §7b 第 2 条写过——覆盖策略够不着它。
    """
    sid = _open(project)
    out = tmp_path / "proof"
    done = bridge.export(sid, formats=["pdf"], out_dir=str(out))
    fig = Path(done["files"][0]["path"])
    proof = Path(done["proof_path"])
    assert proof.name == fig.name[: -len(".pdf")] + "_proof.json"
    assert proof.parent == out
    payload = json.loads(proof.read_text(encoding="utf-8"))
    # 留档里记的是**真的落了盘的那几个**路径
    assert payload["files"] == [str(fig)]
    assert payload["source"] == "codex-mcp"


# ------------------------------ 重放自检 ------------------------------------
def test_replay_reports_missing_and_extra_elements():
    """结构分歧也是分歧。

    静默跳过「重放里没有这个元素」会让 `ok: true` 出现在两张画得完全不一样
    的图上——而脚本不确定 / 重放有 bug 正是这个自检唯一要抓的东西。
    """
    hot = {
        "size_mm": [80.0, 60.0],
        "elements": [
            {"gid": "figure", "bbox": [0, 0, 1, 1]},
            {"gid": "axes_0.line_0", "bbox": [0.1, 0.1, 0.5, 0.5]},
        ],
    }
    fresh = {
        "size_mm": [80.0, 60.0],
        "elements": [
            {"gid": "figure", "bbox": [0, 0, 1, 1]},
            {"gid": "axes_0.line_1", "bbox": [0.1, 0.1, 0.5, 0.5]},
        ],
    }
    diffs, compared = bridge.compare_manifests(hot, fresh)
    fields = {d["field"] for d in diffs}
    assert "missing_in_fresh" in fields, "热态有、重放没有的元素被静默跳过了"
    assert "missing_in_hot" in fields, "只在重放里出现的元素也要报"
    assert compared == 1


def test_open_with_an_unknown_profile_carries_a_code(project, fake_pool):
    """`run_preflight` 早就把 ProfileError 翻成 unknown_profile，open 这条漏了。"""
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.open_figure(str(project), profile_id="没有这个规范")
    assert exc.value.code == "unknown_profile"


# --------------------- raster 档：内嵌画布不能变成空白 -----------------------
#
# 内嵌画布里**没有可连的 HTTP 服务**（sidecar 端口是动态的，MCP Apps 的 CSP
# 也不许连），所以 `svg=None` 那一刻要是响应里再没有别的东西，Codex 那边就是
# 一张全白的画布。ADR 0022 不变量 5：降级是**换一种画法**，不是不给画。
class RasterWorker(FakeWorker):
    """超过硬闸的那种图：manifest 照给，`svg` 一个字节都不给。"""

    def __init__(self) -> None:
        super().__init__()
        self.png_calls: list[tuple] = []

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        out = super().override(stem, patches, preview_dpi, inline_svg)
        out.pop("svg", None)
        out["preview"] = previewbudget.metadata(
            svg_bytes=126_132_735,
            mode=previewbudget.MODE_RASTER,
            reason=previewbudget.REASON_SVG_HARD_LIMIT,
        )
        return out

    def preview_png(self, stem, patches, width, tag):
        self.png_calls.append((stem, list(patches), width, tag))
        path = Path(self.png_dir) / f"{tag}.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"fake-pixels")
        return path

    def preview_png_snapshot(self, stem, patches, width):
        path = self.preview_png(stem, patches, width, "paired")
        return {
            "png": base64.b64encode(path.read_bytes()).decode("ascii"),
            "manifest": {"elements": [], "size_mm": [123, 456]},
        }


@pytest.fixture
def raster_pool(monkeypatch, tmp_path):
    worker = RasterWorker()
    worker.png_dir = tmp_path / "png"
    worker.png_dir.mkdir()
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    return worker


def test_raster_open_carries_a_bounded_png_instead_of_the_svg(project, raster_pool):
    out = bridge.open_figure(str(project))
    assert out["svg"] is None
    assert out["preview"]["mode"] == "raster"
    # **同一次响应**里就有画面，不必再跳一次
    assert out["preview_png_base64"]
    assert out["preview_png_manifest"] == {"elements": [], "size_mm": [123, 456]}
    state = bridge.session_state(out["session_id"])
    assert state["manifest"] == out["manifest"] != out["preview_png_manifest"]
    assert state["preview_png_manifest"] == out["preview_png_manifest"]
    assert base64.b64decode(out["preview_png_base64"]).startswith(b"\x89PNG")
    # 尺寸受控：绝不把 giant SVG 转成 base64 塞回来
    assert raster_pool.png_calls[-1][2] == previewbudget.RASTER_PREVIEW_WIDTH_PX


def test_raster_apply_pairs_the_png_with_this_variant(project, raster_pool):
    """位图必须是**这一组 patches** 的。拿错一张就是「一个面板显示了另一个
    面板的图」——HTTP 那条路上正是为此才不再用 `/api/engine/png`。"""
    session = bridge.open_figure(str(project))["session_id"]
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 11}]
    out = bridge.apply_overrides(session, patches)

    assert out["svg"] is None
    assert out["preview_png_base64"]
    assert raster_pool.png_calls[-1][1] == patches


def test_raster_png_failure_does_not_turn_a_good_render_into_an_error(project, raster_pool):
    """manifest 是对的、编辑语义是完整的，缺的只是画面——如实回一个 code，
    别把整次渲染判成失败（那条会话就再也编辑不了了）。"""
    session = bridge.open_figure(str(project))["session_id"]

    def boom(*a, **k):
        raise bridge.BridgeError("画不出来", code="preview_failed")

    raster_pool.preview_png = boom
    out = bridge.apply_overrides(session, [])
    assert out["ok"] is True
    assert out["manifest"]["elements"]
    assert "preview_png_base64" not in out
    assert out["preview_png_error"] == "preview_failed"


def test_vector_render_never_pays_for_a_png(project, fake_pool):
    """普通图**一分钱都不多付**：`FakeWorker.preview_png` 一被调用就 assert。"""
    out = bridge.open_figure(str(project))
    assert out["svg"]
    assert "preview_png_base64" not in out


# ------------------------------ 刷新工具（ADR 0041） -------------------------
def _refresh(**args) -> dict:
    return _call("tavotto_refresh_project", args)


def _second_project(tmp_path, name: str, stem: str) -> Path:
    figs = tmp_path / name
    figs.mkdir()
    (figs / f"{stem.lower()}.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (figs / f"{stem}.pdf").write_bytes(b"%PDF-1.4\n")
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {"scripts": {f"{stem.lower()}.py": {"entry": "main", "cost": "light", "stems": [stem]}}}
        ),
        encoding="utf-8",
    )
    return figs


CANARY_SCRIPT = (
    "from pathlib import Path\n"
    "Path('IMPORTED.txt').write_text('x')\n\n\n"
    "def main():\n    Path('RAN.txt').write_text('x')\n"
    "    fig.savefig('Fig2.pdf')\n"
)


def test_refresh_tool_schema_and_description():
    """(1) schema (13) description：说清「不是运行脚本」「needs_probe 别猜」「conflict 别裁决」。"""
    tools = {t["name"]: t for t in server._tools()}
    tool = tools["tavotto_refresh_project"]
    schema = tool["inputSchema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert set(schema["properties"]) == {"session_id", "project_path", "reason"}
    assert schema.get("required", []) == [], "输入尽量少：三个都可选"
    assert schema["properties"]["reason"]["enum"] == ["codex"]
    desc = tool["description"]
    for needle in (
        "不是运行脚本",
        "不 probe",
        "needs_probe",
        "conflict",
        "不需要手动刷新",
        "session_id",
    ):
        assert needle in desc, needle
    # (15) 不挂 UI：它的产出是文字与结构化结果，挂 UI 只会让画布不停重建
    assert "_meta" not in tool and "tavotto_refresh_project" not in server.UI_TOOLS
    # initialize 的 instructions 也告诉模型改完 .py 之后调它
    s = server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))
    assert (
        "tavotto_refresh_project"
        in s.dispatch("initialize", {"protocolVersion": "2025-06-18"})["instructions"]
    )


def test_refresh_via_the_authorized_session(project, fake_pool):
    """(2) 项目来自会话，不来自模型的文本。"""
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    res = _refresh(session_id=sid)
    assert not res.get("isError"), res
    body = _body(res)
    assert body["ok"] is True and body["reason"] == "codex"
    assert body["project_id"] == bridge.project_id(str(project))
    assert body["delivered"] == "local"  # 用例里 Tavotto 不可达
    assert body["sessions"] == [sid]
    assert "已刷新" in res["content"][0]["text"]


def test_refresh_rejects_an_unauthorized_path_and_writes_nothing(tmp_path, monkeypatch, fake_pool):
    """(3) 越界路径当场拒，且它的注册表一个字节都没动。"""
    inside = tmp_path / "inside"
    inside.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(inside))
    outside = _second_project(tmp_path, "outside", "Fig9")
    (outside / "fig_new.py").write_text("def main():\n    pass\n", encoding="utf-8")
    before = (outside / "tavotto_registry.json").read_bytes()
    res = _refresh(project_path=str(outside))
    assert res["isError"] and _body(res)["code"] == "path_out_of_scope"
    assert (outside / "tavotto_registry.json").read_bytes() == before
    # **先校验范围再碰文件系统**：越界的、不存在的路径也只能是 path_out_of_scope，
    # 回 not_found 等于替模型探测范围外有没有这个目录
    res = _refresh(project_path=str(tmp_path / "nowhere" / "figs"))
    assert res["isError"] and _body(res)["code"] == "path_out_of_scope"


def test_refresh_with_nothing_changed_is_an_empty_diff(project, fake_pool):
    """(4) 第二次起素材 diff 是真的跨轮比（第一次如实报 baseline）。"""
    first = _body(_refresh(project_path=str(project)))
    assert first["assets"]["baseline"] is True
    second = _body(_refresh(project_path=str(project)))
    assert second["assets"] == {"added": [], "removed": [], "changed": [], "baseline": False}
    assert second["registry"]["added_scripts"] == []
    assert second["registry"]["removed_scripts"] == []
    assert second["registry"]["changed_scripts"] == []


def test_refresh_sees_a_new_script_and_a_new_asset(project, fake_pool):
    """(5) Codex 新建了脚本与产物：diff 里都有，注册表已登记。"""
    _body(_refresh(project_path=str(project)))
    (project / "fig2.py").write_text("def main():\n    fig.savefig('Fig2.pdf')\n", encoding="utf-8")
    (project / "Fig2.pdf").write_bytes(b"%PDF-1.4\n")
    res = _refresh(project_path=str(project))
    body = _body(res)
    assert body["registry"]["added_scripts"] == ["fig2.py"]
    assert body["assets"]["added"] == ["Fig2.pdf"]
    reg = json.loads((project / "tavotto_registry.json").read_text(encoding="utf-8"))
    assert "fig2.py" in reg["scripts"]
    assert "fig2.py" in res["content"][0]["text"]


def test_refresh_returns_a_readiness_summary(project, fake_pool):
    """(6) readiness 只带 summary + 每张图的状态 / 原因 / 脚本，都是项目相对名。"""
    (project / "Orphan.pdf").write_bytes(b"%PDF-1.4\n")
    body = _body(_refresh(project_path=str(project)))
    ready = body["readiness"]
    assert ready["summary"]["total"] == 2 and ready["summary"]["editable"] == 1
    by_id = {p["id"]: p for p in ready["panels"]}
    assert by_id["Fig1.pdf"]["status"] == "editable" and by_id["Fig1.pdf"]["script"] == "fig1.py"
    assert by_id["Orphan.pdf"]["status"] != "editable"
    assert set(by_id["Orphan.pdf"]) == {
        "id",
        "stem",
        "status",
        "reason_code",
        "script",
        "candidates",
    }


def test_refresh_never_probes_or_runs_user_code(project, fake_pool, monkeypatch):
    """(7)(8) 刷新只读 AST：不起 worker、不 import、不调 main()。"""
    from tavotto.engine import probe as engine_probe

    monkeypatch.setattr(engine_probe, "probe", lambda *a, **k: pytest.fail("不许 probe"))
    monkeypatch.setattr(
        engine_probe, "probe_and_register", lambda *a, **k: pytest.fail("不许 probe")
    )
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: pytest.fail("不许起 worker"))
    (project / "fig2.py").write_text(CANARY_SCRIPT, encoding="utf-8")
    body = _body(_refresh(project_path=str(project)))
    assert "fig2.py" in body["registry"]["added_scripts"]
    assert not (project / "IMPORTED.txt").exists() and not (project / "RAN.txt").exists()


def test_refresh_falls_back_to_local_when_the_app_is_unreachable(project, fake_pool):
    """(9a) 后端不可达：本地完成，`delivered=local` 说出口。"""
    res = _refresh(project_path=str(project))
    assert _body(res)["delivered"] == "local"
    assert "未在运行" in res["content"][0]["text"]


def test_refresh_delegates_to_a_running_app(project, fake_pool):
    """(9b) 后端可达：开项目（default=false）→ /api/project/refresh?pj= reason=codex → readiness。"""
    calls: list[tuple[str, dict | None]] = []

    def http(url, payload=None, timeout=10.0):
        calls.append((url, payload))
        if url.endswith("/api/version"):
            return 200, {"version": "x"}
        if url.endswith("/api/projects/open"):
            return 200, {"id": "pj-app"}
        if "/api/project/refresh" in url:
            return 200, {
                "reason": "codex",
                "registry": {
                    "added_scripts": ["fig2.py"],
                    "removed_scripts": [],
                    "changed_scripts": [],
                    "script_changes": {},
                    "added_stems": ["Fig2"],
                    "removed_stems": [],
                    "moved_stems": [],
                    "conflicts": {},
                    "conflicts_changed": False,
                },
                "assets": {"added": [], "removed": [], "changed": [], "baseline": False},
                "published": ["registry.changed"],
            }
        if "/api/project/readiness" in url:
            return 200, {"summary": {"total": 1, "editable": 1}, "panels": [], "conflicts": []}
        raise AssertionError(url)

    body = bridge.refresh_project(project_path=str(project), http_status=http)
    assert body["delivered"] == "app"
    assert body["registry"]["added_scripts"] == ["fig2.py"]
    assert body["readiness"]["summary"] == {"total": 1, "editable": 1}
    urls = [u for u, _ in calls]
    assert urls[1].endswith("/api/projects/open") and calls[1][1] == {
        "path": str(project),
        "default": False,
    }
    assert "/api/project/refresh?pj=pj-app" in urls[2] and calls[2][1] == {"reason": "codex"}
    assert "/api/project/readiness?pj=pj-app" in urls[3]


def test_refresh_surfaces_the_running_apps_error_code(project, fake_pool):
    """(9c) 运行中的 Tavotto 刷不成：原样带回它的 code，不退回本地再试一遍。"""

    def http(url, payload=None, timeout=10.0):
        if url.endswith("/api/version"):
            return 200, {}
        if url.endswith("/api/projects/open"):
            return 200, {"id": "pj-app"}
        return 400, {"error": "扫描失败", "code": "scan_failed", "params": {"reason": "x"}}

    with pytest.raises(bridge.BridgeError) as exc:
        bridge.refresh_project(project_path=str(project), http_status=http)
    assert exc.value.code == "scan_failed"


def test_refresh_without_a_project_is_no_project(project, fake_pool):
    """(10) 没会话、没路径：说清要先开图或传路径。"""
    res = _refresh()
    assert res["isError"] and _body(res)["code"] == "no_project"
    assert "tavotto_open_figure" in _body(res)["error"]


def test_refresh_is_ambiguous_with_two_projects_and_isolated_with_a_session(
    project, tmp_path, fake_pool
):
    """(11) 两个项目都开着会话：不传就拒；传 session_id 只刷那一个。"""
    other = _second_project(tmp_path, "other", "Fig7")
    sid_a = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    sid_b = _body(
        _call(
            "tavotto_open_figure", {"project_path": str(other), "profile_id": "lab-publication-v1"}
        )
    )["session_id"]
    res = _refresh()
    assert res["isError"] and _body(res)["code"] == "ambiguous_project"
    # 错误里列的是会话 id → 项目短 id，不是路径
    assert str(tmp_path) not in json.dumps(_body(res))

    (project / "fig_a.py").write_text(
        "def main():\n    fig.savefig('FigA.pdf')\n", encoding="utf-8"
    )
    (other / "fig_b.py").write_text("def main():\n    fig.savefig('FigB.pdf')\n", encoding="utf-8")
    body = _body(_refresh(session_id=sid_a))
    assert body["registry"]["added_scripts"] == ["fig_a.py"]
    assert body["sessions"] == [sid_a]
    reg_b = json.loads((other / "tavotto_registry.json").read_text(encoding="utf-8"))
    assert "fig_b.py" not in reg_b["scripts"], "另一个项目的注册表不该被这次刷新碰到"
    assert sid_b in bridge.sessions()


def test_refresh_result_contains_no_absolute_paths(project, tmp_path, fake_pool):
    """(12) 结果里只有项目短 id 与相对名。"""
    (project / "sub").mkdir()
    (project / "sub" / "fig3.py").write_text(
        "def main():\n    fig.savefig('Fig3.pdf')\n", encoding="utf-8"
    )
    res = _refresh(project_path=str(project))
    blob = json.dumps(res, ensure_ascii=False)
    assert str(tmp_path) not in blob and str(project) not in blob
    assert "sub/fig3.py" in json.dumps(_body(res)["registry"]["added_scripts"])


def test_refresh_reason_is_fixed_to_codex_whatever_the_model_passes(
    project, fake_pool, monkeypatch
):
    """来由进日志、事件与遥测维度：模型传什么都不透传。"""
    seen: list[str] = []
    real = bridge.engine_refresh.refresh_project_index

    def spy(ctx, **kw):
        seen.append(kw["reason"])
        return real(ctx, **kw)

    monkeypatch.setattr(bridge.engine_refresh, "refresh_project_index", spy)
    _refresh(project_path=str(project), reason="manual")
    assert seen == ["codex"]


def test_refresh_on_a_directory_without_a_registry_is_a_clear_error(
    tmp_path, monkeypatch, fake_pool
):
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "fig.py").write_text("def main():\n    pass\n", encoding="utf-8")
    res = _refresh(project_path=str(empty))
    assert res["isError"] and _body(res)["code"] in ("no_registry", "handoff_failed")


# ------------------ 批量打开（issue #174）--------------------------------
#: 现场那四张图：一个脚本出四个温度点，本来就是四个独立 stem。
BATCH_STEMS = ["XPS_C_Ti_700C", "XPS_C_Ti_800C", "XPS_C_Ti_900C", "XPS_C_Ti_1000C"]


class BatchWorker(FakeWorker):
    """按 stem 挑一张来失败 / 挑一张字号过小——批量里的「哪一张」只有这样才量得到。"""

    def __init__(self, broken: str | None = None, tiny: str | None = None) -> None:
        super().__init__()
        self.broken = broken
        self.tiny = tiny

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        if self.broken is not None and stem == self.broken:
            raise bridge.engine_pool.WorkerError(
                f"{stem}: 脚本第 3 行炸了", traceback_text="Traceback...", code="script_error"
            )
        out = super().override(stem, patches, preview_dpi, inline_svg)
        out["manifest"]["stem"] = stem
        if stem == self.tiny:
            for el in out["manifest"]["elements"]:
                for prop in el["editable"]:
                    if prop["prop"] == "fontsize":
                        prop["value"] = 5.0
        return out


@pytest.fixture
def batch_project(tmp_path, monkeypatch):
    """一个脚本、四张独立产物的图库（issue #174 的现场）。"""
    figures = tmp_path / "figures"
    figures.mkdir()
    (figures / "xps.py").write_text("def main():\n    pass\n", encoding="utf-8")
    for stem in BATCH_STEMS:
        (figures / f"{stem}.pdf").write_bytes(b"%PDF-1.4\n")
    (figures / "tavotto_registry.json").write_text(
        json.dumps(
            {"scripts": {"xps.py": {"entry": "main", "cost": "light", "stems": list(BATCH_STEMS)}}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    return figures


@pytest.fixture
def batch_pool(monkeypatch):
    def install(broken: str | None = None, tiny: str | None = None) -> BatchWorker:
        worker = BatchWorker(broken, tiny)
        monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
        return worker

    return install


def test_one_call_opens_n_independently_editable_sessions(batch_project, batch_pool):
    """关闭条件 1：一个调用打开 N 张图、拿到 N 个可独立编辑的 session。"""
    batch_pool()
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    assert not res.get("isError"), _body(res)
    body = _body(res)
    assert body["mode"] == "batch" and body["status"] == "done"
    assert body["counts"] == {"requested": 4, "opened": 4, "failed": 0, "skipped": 0}
    assert [e["stem"] for e in body["opened"]] == BATCH_STEMS
    sids = [e["session_id"] for e in body["opened"]]
    assert len(set(sids)) == 4, "四张图必须是四个独立会话，不是同一个"
    # 会话账本里真的有这四条（不是只在响应里编出来的）
    assert set(sids) <= set(bridge.sessions())
    for sid, stem in zip(sids, BATCH_STEMS):
        assert bridge.sessions()[sid].stem == stem
    # **不能被当成一次单图 open 来读**：顶层没有 session_id / manifest / svg
    assert not {"session_id", "manifest", "svg"} & set(body)


def test_every_batch_session_edits_only_its_own_figure(batch_project, batch_pool):
    """「保留单图编辑能力」：拿 batch 里的 session_id 改图，改的是它自己那张。"""
    worker = batch_pool()
    body = _body(
        _call(
            "tavotto_open_figure",
            {
                "project_path": str(batch_project),
                "stems": BATCH_STEMS,
                "profile_id": "lab-publication-v1",
            },
        )
    )
    third = body["opened"][2]
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}]
    applied = _body(
        _call("tavotto_apply_overrides", {"session_id": third["session_id"], "patches": patches})
    )
    assert applied["applied"] == 1
    # worker 收到的 stem 是第三张，不是第一张，也不是「最后打开的那张」
    assert worker.calls[-1][1] == "XPS_C_Ti_900C"
    assert worker.calls[-1][2] == patches
    # 别的会话不受影响：第一张仍是它自己的 patch 集（空）
    first = body["opened"][0]["session_id"]
    assert bridge.sessions()[first].patches == []
    checks = _body(_call("tavotto_preflight", {"session_id": third["session_id"]}))
    assert checks["stem"] == "XPS_C_Ti_900C" and checks["blocking"] is True


def test_one_broken_figure_does_not_take_down_the_batch(batch_project, batch_pool):
    """关闭条件 2 + 4：第二张失败 → 其余三张仍可用，失败那张点得出名字。"""
    worker = batch_pool(broken="XPS_C_Ti_800C")
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    assert not res.get("isError"), "一张坏了不许把整批变成一条错误"
    body = _body(res)
    assert body["status"] == "partial"
    assert body["counts"] == {"requested": 4, "opened": 3, "failed": 1, "skipped": 0}
    # 失败那张：稳定 code + 它自己的 stem 名
    assert [f["stem"] for f in body["failed"]] == ["XPS_C_Ti_800C"]
    assert body["failed"][0]["code"] == "script_error"
    # 其余三张**真的可用**：拿它们的 session_id 继续改图，一条都不许失败
    for entry in body["opened"]:
        assert entry["stem"] != "XPS_C_Ti_800C"
        applied = _call(
            "tavotto_apply_overrides",
            {
                "session_id": entry["session_id"],
                "patches": [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 9.0}],
            },
        )
        assert not applied.get("isError"), _body(applied)
        assert worker.calls[-1][1] == entry["stem"]
    # 坏的那张没有留下会话
    assert {s.stem for s in bridge.sessions().values()} == set(BATCH_STEMS) - {"XPS_C_Ti_800C"}


def test_partial_looks_like_neither_full_success_nor_full_failure(batch_project, batch_pool):
    """部分成功是独立一档：计数与 status 都摆在明处，文字里两边都点了名。"""
    batch_pool(broken="XPS_C_Ti_800C")
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    body = _body(res)
    assert body["status"] == "partial" and body["status"] not in ("done", "failed")
    counts = body["counts"]
    assert counts["opened"] + counts["failed"] + counts["skipped"] == counts["requested"]
    text = res["content"][0]["text"]
    assert "3 张已打开" in text and "1 张失败" in text
    assert "XPS_C_Ti_800C" in text and "脚本第 3 行炸了" in text
    assert "status=partial" in text
    # code 只进 structuredContent：念给用户听的那一份里不出现机器码
    assert "script_error" not in text and body["failed"][0]["code"] == "script_error"


def test_a_batch_where_nothing_opens_is_an_error_with_per_stem_detail(batch_project, monkeypatch):
    """一张都没开成就是失败：isError + 每张自己的 code，不装成部分成功。"""

    def boom(*a, **k):
        raise bridge.engine_pool.WorkerError("全挂了", code="script_error")

    monkeypatch.setattr(bridge.engine_pool, "get", boom)
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    assert res["isError"]
    body = _body(res)
    assert body["code"] == "batch_all_failed" and body["status"] == "failed"
    assert [f["stem"] for f in body["failed"]] == BATCH_STEMS
    assert {f["code"] for f in body["failed"]} == {"script_error"}
    assert body["counts"]["opened"] == 0
    assert not bridge.sessions(), "一个会话都不该留下"


def test_discover_only_takes_registered_stems_with_an_artifact(batch_project, batch_pool):
    """关闭条件 3：discover_stems 只发现 registry 里可参数化的那些，不猜。"""
    batch_pool()
    # 目录里多一张**没登记**的产物（没有产出它的脚本）→ 不许被发现
    (batch_project / "Orphan.pdf").write_bytes(b"%PDF-1.4\n")
    # 注册表里多一个**产物还没跑出来**的 stem → 也不许被发现
    cfg = json.loads((batch_project / "tavotto_registry.json").read_text(encoding="utf-8"))
    cfg["scripts"]["xps.py"]["stems"] = [*BATCH_STEMS, "XPS_C_Ti_1100C"]
    (batch_project / "tavotto_registry.json").write_text(json.dumps(cfg), encoding="utf-8")

    body = _body(
        _call("tavotto_open_figure", {"project_path": str(batch_project), "discover_stems": True})
    )
    assert body["source"] == "discover"
    assert sorted(body["requested"]) == sorted(BATCH_STEMS)
    assert "Orphan" not in body["requested"] and "XPS_C_Ti_1100C" not in body["requested"]
    assert body["counts"]["opened"] == 4


def test_discover_on_a_project_with_no_produced_figure_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    figures = tmp_path / "figures"
    figures.mkdir()
    (figures / "fig.py").write_text("def main():\n    pass\n", encoding="utf-8")
    (figures / "tavotto_registry.json").write_text(
        json.dumps({"scripts": {"fig.py": {"entry": "main", "cost": "light", "stems": ["Later"]}}}),
        encoding="utf-8",
    )
    res = _call("tavotto_open_figure", {"project_path": str(figures), "discover_stems": True})
    assert res["isError"] and _body(res)["code"] == "no_figure"


def test_batch_stops_at_the_session_budget_instead_of_evicting_its_own(
    batch_project, batch_pool, monkeypatch
):
    """未尝试是第三档：预算用光时不许悄悄把自己刚开的挤掉，也不许报成失败。"""
    batch_pool()
    monkeypatch.setattr(bridge, "MAX_SESSIONS", 2)
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    body, text = _body(res), res["content"][0]["text"]
    assert body["counts"] == {"requested": 4, "opened": 2, "failed": 0, "skipped": 2}
    assert body["status"] == "partial"
    assert [s["stem"] for s in body["skipped"]] == BATCH_STEMS[2:]
    assert {s["code"] for s in body["skipped"]} == {"session_budget_exhausted"}
    # 机器码不进人读的那一份，但「为什么没试、下一步做什么」要在
    assert "session_budget_exhausted" not in text and "tavotto_close_session" in text
    assert body["failed"] == [], "没试过 ≠ 试过并失败"
    # 先开的两条**还活着**（被自己这一批挤掉的话，返回的 session_id 就是假的）
    for entry in body["opened"]:
        assert entry["session_id"] in bridge.sessions()


def test_batch_preflight_is_a_summary_unless_asked(batch_project, batch_pool):
    """#102 第 4 条：批量默认只回汇总计数与阻断项，不逐张糊一屏建议。"""
    batch_pool()
    args = {"project_path": str(batch_project), "stems": BATCH_STEMS}
    brief = _call("tavotto_open_figure", args)
    text = brief["content"][0]["text"]
    assert "投稿前检查合计" in text
    assert "逐条建议未展开" in text
    # 逐张的预检成文（`format_preflight` 的抬头 + 尺寸行）一份都不许出现
    assert text.count("尺寸 80.0×60.0 mm") == 0, "默认不许把四份预检成文糊上来"
    body = _body(brief)
    # 结构化那份一个字段都不少：每张自己的计数还在（画布/程序化调用方读它）
    assert all("counts" in e["preflight"] for e in body["opened"])
    assert body["preflight"]["counts"] and body["preflight"]["blocking_stems"] == []

    detailed = _call("tavotto_open_figure", {**args, "preflight": True})
    # 要就给全：四张各一份成文，与 tavotto_preflight 用的是同一个渲染
    assert detailed["content"][0]["text"].count("尺寸 80.0×60.0 mm") == 4
    assert _body(detailed)["preflight"]["detailed_text"] is True


def test_batch_reports_which_figures_block_export(batch_project, batch_pool):
    """汇总里「哪几张有阻断项」必须点名——只报一个总数，用户还是得一张张去找。"""
    batch_pool(tiny="XPS_C_Ti_900C")
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    body = _body(res)
    assert body["preflight"]["blocking_stems"] == ["XPS_C_Ti_900C"]
    assert "XPS_C_Ti_900C" in res["content"][0]["text"].split("会挡住导出: ")[1]
    # 合计是**所有图加起来**，不是最后一张的
    assert body["preflight"]["counts"]["error"] == 1
    assert [e["preflight"]["blocking"] for e in body["opened"]] == [False, False, True, False]


def test_batch_counts_an_unscored_figure_as_unknown_not_as_clean(batch_project, batch_pool):
    """预检没跑出结论 ≠ 通过：并进那几个 0 会让没体检过的图看起来是干净的。"""
    batch_pool()
    real = bridge.run_preflight

    def flaky(session_id, **kw):
        if bridge.sessions()[session_id].stem == "XPS_C_Ti_800C":
            raise bridge.BridgeError("算不出来", code="no_manifest")
        return real(session_id, **kw)

    import unittest.mock

    with unittest.mock.patch.object(bridge, "run_preflight", flaky):
        res = _call(
            "tavotto_open_figure", {"project_path": str(batch_project), "stems": BATCH_STEMS}
        )
    body = _body(res)
    assert body["preflight"]["unknown_stems"] == ["XPS_C_Ti_800C"]
    assert body["preflight"]["blocking_stems"] == []
    entry = next(e for e in body["opened"] if e["stem"] == "XPS_C_Ti_800C")
    assert entry["preflight"]["code"] == "no_manifest"
    assert "counts" not in entry["preflight"], "不许拿一份空计数冒充「通过」"
    assert "没跑出结论" in res["content"][0]["text"]


def test_batch_says_out_loud_that_it_carries_no_canvas(batch_project, batch_pool):
    """静默少一块 UI 是这里最不该发生的事：批量不挂画布，就得说出口。"""
    batch_pool()
    res = _call(
        "tavotto_open_figure",
        {
            "project_path": str(batch_project),
            "stems": BATCH_STEMS,
            "profile_id": "lab-publication-v1",
        },
    )
    assert "_meta" not in res, "批量负载挂上画布 = iframe 永远停在「等待 open」"
    canvas = _body(res)["canvas_ui"]
    assert canvas == {"available": False, "code": "batch_open", "reason": canvas["reason"]}
    assert "内嵌画布" in res["content"][0]["text"]
    # 单图那一路照常带画布（批量不许把它一起关掉）
    single = _call(
        "tavotto_open_figure", {"project_path": str(batch_project), "stem": "XPS_C_Ti_700C"}
    )
    assert ("_meta" in single) is widget.available()


@pytest.mark.parametrize(
    "args, why",
    [
        ({"stem": "XPS_C_Ti_700C", "stems": ["XPS_C_Ti_800C"]}, "stem 与 stems"),
        ({"stems": ["XPS_C_Ti_700C"], "discover_stems": True}, "stems 与 discover_stems"),
        ({"stems": ["XPS_C_Ti_700C"], "include_png": True}, "批量不回位图"),
        ({"stems": []}, "空清单"),
        ({"stems": ["  "]}, "空字符串"),
        ({"stems": "XPS_C_Ti_700C"}, "不是数组"),
    ],
)
def test_ambiguous_batch_requests_are_refused(batch_project, batch_pool, args, why):
    """互斥参数不许「按优先级挑一个」——静默挑的代价是「我写了 stems 它只开一张」。"""
    batch_pool()
    with pytest.raises(rpc.RpcError):
        server.call_tool("tavotto_open_figure", {"project_path": str(batch_project), **args})


def test_batch_params_are_declared_in_the_schema(batch_project):
    schema = next(t for t in server._tools() if t["name"] == "tavotto_open_figure")["inputSchema"]
    props = schema["properties"]
    assert props["stems"]["type"] == "array" and props["stems"]["items"]["type"] == "string"
    assert props["discover_stems"]["type"] == "boolean"
    assert schema["additionalProperties"] is False


# ------- issue #457：工具结果的体积预算与画布经 session_state 取件 -------------
#
# Codex 把 MCP 工具结果送给桌面 UI 的那份副本封顶在 1 MiB，超过就把
# structuredContent / _meta 整个置空（`server.HOST_EVENT_RESULT_CAP_BYTES` 的注释）。
# 症状是分裂的：模型看到完整结果、后续工具都好使，iframe 永远停在「等待 open」。
# 这一节钉的是：结果自己守预算、省略有顺序且说出口、画布另有一条不截断的取件路。


class BigFakeWorker(FakeWorker):
    """manifest 有几百个带长 editable 表的元素——issue 里那张 422 元素的图的形状。"""

    def __init__(self, elements: int = 600, pad: int = 1800) -> None:
        super().__init__()
        self.elements = elements
        self.pad = pad

    def _manifest(self, patches):
        base = super()._manifest(patches)
        # 摆成互不重叠的网格：六百段文字叠在同一处会让预检报出 C(600, 2) 条
        # text-overlap（73 MB），那测的就不再是「manifest 大」而是「预检大」。
        for i in range(self.elements):
            x, y = (i % 25) * 0.04, (i // 25) * 0.04
            base["elements"].append(
                {
                    "gid": f"axes_0.texts_{i}",
                    "role": "text",
                    "label": f"文字 “p{i}”",
                    "draggable": True,
                    "bbox": [x, y, 0.03, 0.03],
                    "anchor": [x, y],
                    "drag_prop": "pos_frac",
                    "editable": [{"prop": "text", "type": "text", "value": "x" * self.pad}],
                }
            )
        return base


@pytest.fixture
def big_pool(monkeypatch):
    worker = BigFakeWorker()
    monkeypatch.setattr(bridge.engine_pool, "get", lambda *a, **k: worker)
    return worker


@pytest.fixture
def widget_present(monkeypatch):
    """画布产物在不在磁盘上与这一节无关：只要 `_meta` 会被挂上，预算就得连它一起量。"""
    monkeypatch.setattr(widget, "available", lambda: True)


def _wire_bytes(result: dict) -> int:
    return server._serialized_bytes(result)


def test_inline_budget_sits_under_the_host_cap_with_headroom():
    """预算是宿主上限的镜像，而且**必须留余量**：贴着 1 MiB 量的是序列化差异。"""
    assert server.HOST_EVENT_RESULT_CAP_BYTES == 1024 * 1024
    assert server.CANVAS_INLINE_BUDGET_BYTES <= server.HOST_EVENT_RESULT_CAP_BYTES * 3 // 4


def test_serialized_bytes_counts_like_serde_json():
    """量的口径 = 紧凑 JSON、UTF-8、非 ASCII 不转义（Python 默认的 ensure_ascii 会把
    每个汉字数成 6 字节，预算就会在 CJK 标签多的图上提前触发）。"""
    assert server._serialized_bytes({"a": "中"}) == len('{"a":"中"}'.encode("utf-8"))
    assert server._serialized_bytes({"a": [1, 2]}) == len('{"a":[1,2]}')


def test_open_result_no_longer_duplicates_the_payload_into_meta(project, fake_pool, widget_present):
    """`_meta` 只挂资源元数据。复制一份 structuredContent 进 `_meta.widgetData` 会让结果
    体积翻倍——issue #457 那张图正是被这一半推过宿主上限的。"""
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    assert res["_meta"]["ui"]["resourceUri"] == widget.RESOURCE_URI
    assert "widgetData" not in res["_meta"]


def test_small_open_result_is_left_exactly_as_it_was(project, fake_pool, widget_present):
    """没超预算的结果一个字段都不动：小图走的还是 08-24 验收过的那条路。"""
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert "elided" not in body
    assert body["manifest"]["elements"] and body["svg"].startswith("<svg")
    assert "tavotto_session_state" not in res["content"][0]["text"]


def test_open_result_over_the_cap_elides_in_order_and_says_so(project, big_pool, widget_present):
    """超预算：先省 svg，不够再省 manifest，够了就停；预检的计数与阻断布尔永远在；
    `elided` 说清省了什么、去哪儿取；文字里也提一句。"""
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert not res.get("isError")
    assert _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert body["elided"]["fields"] == ["svg", "manifest"]
    assert body["elided"]["fetch_with"] == "tavotto_session_state"
    assert body["elided"]["inline_bytes"] > server.CANVAS_INLINE_BUDGET_BYTES
    assert "manifest" not in body and "svg" not in body
    # 画布认会话靠的把手一个都不能少
    for key in ("session_id", "project", "stem", "script", "profile", "patch_hash"):
        assert key in body, key
    assert "counts" in body["preflight"] and "blocking" in body["preflight"]
    assert "tavotto_session_state" in res["content"][0]["text"]
    assert "widgetData" not in res["_meta"]


def test_elision_keeps_going_into_the_preflight_lists_only_when_it_must(
    project, big_pool, widget_present, monkeypatch
):
    """manifest / svg 都省了还超（预检清单本身巨大）：先省 warn / suggestion /
    not_verifiable 三档，最后才是 errors——计数永远留着。"""
    real = server._safe_preflight

    def bloated(session_id):
        out = real(session_id)
        assert out is not None and "counts" in out
        out["warnings"] = [
            {"id": "w", "severity": "warn", "text": "y" * 2000, "object_ids": [], "gids": []}
            for _ in range(500)
        ]
        out["counts"] = {**out["counts"], "warn": 500}
        return out

    monkeypatch.setattr(server, "_safe_preflight", bloated)
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert body["elided"]["fields"] == [
        "svg",
        "manifest",
        "preflight.warnings",
        "preflight.suggestions",
        "preflight.not_verifiable",
    ]
    assert body["preflight"]["counts"]["warn"] == 500
    assert "errors" in body["preflight"], "阻断项清单还放得下就不该省"


def test_detailed_preflight_report_in_content_cannot_push_the_result_over_the_cap(
    project, big_pool, widget_present, monkeypatch
):
    """`preflight=true` 把整份预检报告放进 `content`；宿主量的是整个结果，文字把它顶过
    上限的话 structuredContent 一样被清空。结构化字段省到底之后文字也要截，
    并在 `elided` 里说出来（Codex 评审 P2）。"""
    real = server._safe_preflight

    def huge_report(session_id):
        out = real(session_id)
        assert out is not None and "counts" in out
        out["report"] = "报告" * 600_000  # 3.6 MB
        return out

    monkeypatch.setattr(server, "_safe_preflight", huge_report)
    res = _call("tavotto_open_figure", {"project_path": str(project), "preflight": True})
    body = _body(res)
    assert not res.get("isError")
    assert _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert body["elided"]["content_truncated"] is True
    assert body["elided"]["final_bytes"] == _wire_bytes(res)
    text = res["content"][0]["text"]
    assert text.endswith(server.CONTENT_TRUNCATED_MARKER)
    assert text.startswith("已打开"), "截的是尾巴，开头那几行（会话 id、摘要）留着"
    assert body["session_id"] and "counts" in body["preflight"]


def test_fitted_result_records_its_final_size_and_leaves_room_for_the_note(
    project, big_pool, widget_present
):
    """`elided` 说明与那行文字本身也占体积：逐步省时留了余量，省完再量一次记进
    `final_bytes`，而不是在「刚好卡进预算」上被说明推出去。"""
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert body["elided"]["final_bytes"] == _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert "content_truncated" not in body["elided"]
    assert server.INLINE_ELISION_RESERVE_BYTES >= 1024


def test_unlisted_large_fields_fall_back_to_a_handle_only_result(
    project, big_pool, widget_present, monkeypatch
):
    """省略表之外的字段自己就能很大（几千个 stem 的 `registry.stems`）：省略表到底了
    还超，就退到只剩把手——画布认会话、模型认结局的那几个键永远装得下（Codex 评审）。"""
    monkeypatch.setattr(
        bridge, "_all_stems", lambda registry: [f"stem_{i:06d}" for i in range(70_000)]
    )
    res = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(res)
    assert not res.get("isError")
    assert _wire_bytes(res) <= server.CANVAS_INLINE_BUDGET_BYTES
    assert body["elided"]["handle_only"] is True
    assert "registry" in body["elided"]["fields"] and "registry" not in body
    for key in ("session_id", "project", "stem", "script", "profile", "patch_hash"):
        assert key in body, key
    assert set(body["preflight"]) <= set(server.HANDLE_PREFLIGHT_KEYS)
    assert "counts" in body["preflight"]
    assert set(body) <= server.HANDLE_ONLY_KEYS


def test_batch_and_widgetless_opens_never_enter_the_fitter(project, fake_pool, monkeypatch):
    """fitter 只为带出 iframe 的那一次调用而设：批量结果没有 iframe、也没有一个能取件的
    会话，画布缺失时同样没有 iframe——进了 fitter 只会被指去 `tavotto_session_state`
    （Codex 评审）。"""
    calls: list[str] = []
    real = server.fit_inline_budget
    monkeypatch.setattr(
        server,
        "fit_inline_budget",
        lambda result, *a, **k: (calls.append("x"), real(result, *a, **k))[1],
    )

    monkeypatch.setattr(widget, "available", lambda: True)
    batch = _body(_call("tavotto_open_figure", {"project_path": str(project), "stems": ["Fig1"]}))
    assert batch["mode"] == bridge.BATCH_MODE and "elided" not in batch
    assert calls == []

    monkeypatch.setattr(widget, "available", lambda: False)
    single = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert single["canvas_ui"]["code"] == "widget_missing" and "elided" not in single
    assert calls == []

    monkeypatch.setattr(widget, "available", lambda: True)
    _call("tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"})
    assert calls == ["x"], "单图 + 有画布：正是 fitter 该管的那一次"


def test_reusing_a_session_refreshes_its_cost_from_the_registry(project, fake_pool):
    """沿用会话时 `cost` 跟着这次读到的注册表走：画布经 session_state 拿的档位决定
    渲染看门狗是 2 分钟还是 15 分钟（Codex 评审）。"""
    first = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert first["cost"] == "light"
    (project / "tavotto_registry.json").write_text(
        json.dumps({"scripts": {"fig1.py": {"entry": "main", "cost": "heavy", "stems": ["Fig1"]}}}),
        encoding="utf-8",
    )
    again = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert again["reused"] is True and again["session_id"] == first["session_id"]
    assert again["cost"] == "heavy"
    state = _body(_call("tavotto_session_state", {"session_id": first["session_id"]}))
    assert state["cost"] == "heavy"


def test_session_state_hands_the_canvas_the_full_payload_without_rerendering(
    project, big_pool, widget_present, monkeypatch
):
    """画布取件那条路：manifest / svg 全量、与 open 那次渲染同一份；不碰 worker；
    预检复用会话上缓存的那份（大图的预检是十秒级，画布不该再等一次）。"""
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert "manifest" not in opened  # 前提：这张图确实被省略了
    renders_before = len(big_pool.calls)
    monkeypatch.setattr(
        server, "_safe_preflight", lambda sid: pytest.fail("session_state 不该重算预检")
    )

    res = _call("tavotto_session_state", {"session_id": opened["session_id"]})
    body = _body(res)
    assert not res.get("isError")
    assert "_meta" not in res, "取件不带出第二块 iframe"
    assert len(big_pool.calls) == renders_before
    assert body["session_id"] == opened["session_id"]
    assert body["manifest"] == big_pool._manifest([])
    assert body["svg"].startswith("<svg")
    assert body["patches"] == [] and body["patch_hash"] == opened["patch_hash"]
    assert body["preflight"] == opened["preflight"]
    for key in ("project", "stem", "script", "profile", "render_revision"):
        assert body[key] == opened[key], key
    assert "elided" not in body, "取件通道不截断"


def test_session_state_after_apply_carries_the_patches_and_a_fresh_preflight(
    project, fake_pool, widget_present
):
    """apply 之后取快照：patches 是当前那组、manifest 是它们对应的那份、预检按新
    hash 重算——画布 seed 账本靠的就是这三样对得上。"""
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}]
    applied = _body(
        _call("tavotto_apply_overrides", {"session_id": opened["session_id"], "patches": patches})
    )
    body = _body(_call("tavotto_session_state", {"session_id": opened["session_id"]}))
    assert body["patches"] == patches
    assert body["patch_hash"] == applied["patch_hash"] != opened["patch_hash"]
    assert body["manifest"] == applied["manifest"]
    assert body["preflight"]["counts"]  # 算出来了，而且不是 open 那份的复用
    assert body["render_revision"] == applied["render_revision"]


def test_cached_preflight_is_invalidated_by_patch_hash_and_profile(project, fake_pool):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    session = bridge.get_session(opened["session_id"])
    assert bridge.cached_preflight(session) is not None
    session.patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 7.0}]
    assert bridge.cached_preflight(session) is None, "patch_hash 变了就不能复用"
    session.patches = []
    assert bridge.cached_preflight(session) is not None
    session.profile = {**session.profile, "version": "9.9.9"}
    assert bridge.cached_preflight(session) is None, "规范版本变了就不能复用"


def test_rerender_drops_the_cached_preflight_even_when_the_hash_is_unchanged(
    project, fake_pool, monkeypatch
):
    """重开沿用会话（patches 仍为空）→ `_render` 出了一份新 manifest：键没变，结论
    也不能沿用。脚本改过、worker 重建后同一组 patches 画出来的就是另一张图。"""
    first = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    runs: list[str] = []
    real = server._safe_preflight

    def counted(session_id):
        runs.append(session_id)
        return real(session_id)

    monkeypatch.setattr(server, "_safe_preflight", counted)
    again = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert again["reused"] is True and again["patch_hash"] == first["patch_hash"]
    assert runs == [first["session_id"]], "重渲染之后预检必须重算，不能吃上一次的缓存"
    # 而没有重渲染的取件仍然复用
    _call("tavotto_session_state", {"session_id": first["session_id"]})
    assert runs == [first["session_id"]]


def test_session_state_for_an_unknown_session_is_a_structured_error(project, fake_pool):
    res = _call("tavotto_session_state", {"session_id": "s-nope"})
    assert res["isError"] is True
    assert _body(res)["code"] == "unknown_session"


@pytest.mark.parametrize("pool_fixture", ["fake_pool", "big_pool"])
@pytest.mark.parametrize("ui", [False, True])
def test_apply_summary_preserves_the_handle_and_current_state(
    project, pool_fixture, ui, request, monkeypatch
):
    """量本次成功 apply 的整个 UTF-8 回执；取件不能再画，也不能丢已提交的编辑。"""
    worker = request.getfixturevalue(pool_fixture)
    monkeypatch.setattr(widget, "available", lambda: ui)
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 11}]
    res = _call(
        "tavotto_apply_overrides",
        {"session_id": opened["session_id"], "patches": patches, "summary": True},
    )
    body = _body(res)
    assert _wire_bytes(res) <= 16 * 1024
    assert body["ok"] is True and body["session_id"] == opened["session_id"]
    assert body["applied"] == body["canonical_patch_count"] == 1
    assert body["contract_released"] is False and body["restored"] is False
    assert body["worker_generation"] == worker.generation
    assert body["warnings"] == body["rejected"] == []
    assert body["warning_count"] == body["rejected_count"] == 0
    assert body["elided"]["fetch_with"] == "tavotto_session_state"
    assert {"manifest", "svg"} <= set(body["elided"]["fields"])
    assert "manifest" not in body and "svg" not in body
    if ui:
        assert res["_meta"] == widget.resource_meta()
    else:
        assert body["canvas_ui"]["code"] == "widget_missing"
    rendered = len(worker.calls)
    state = _body(_call("tavotto_session_state", {"session_id": body["session_id"]}))
    assert len(worker.calls) == rendered
    assert state["patches"] == patches
    assert state["patch_hash"] == body["patch_hash"]
    assert state["render_revision"] == body["render_revision"] == worker.rev
    assert state["svg"].startswith("<svg") and state["manifest"]["elements"]
    ticks = next(e for e in state["manifest"]["elements"] if e["gid"] == "axes_0.xticks")
    assert next(e["value"] for e in ticks["editable"] if e["prop"] == "fontsize") == 11
    assert state["last_apply"]["patch_hash"] == body["patch_hash"]
    assert state["last_apply"]["rejected"] == []
    if pool_fixture == "big_pool":
        assert _wire_bytes({"structuredContent": state}) > 1024 * 1024


@pytest.mark.parametrize("summary_args", [{}, {"summary": False}])
def test_legacy_app_apply_keeps_its_full_response(project, big_pool, widget_present, summary_args):
    """旧画布不传新参数：manifest 与 SVG 必须仍与本次 apply 原子返回，不能另跳取件。"""
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    res = _call(
        "tavotto_apply_overrides",
        {"session_id": opened["session_id"], "patches": [], **summary_args},
    )
    assert _wire_bytes(res) > 1024 * 1024
    assert set(_body(res)) == {
        "manifest",
        "svg",
        "patch_hash",
        "worker_generation",
        "render_revision",
        "warnings",
        "timings",
        "ok",
        "session_id",
        "stem",
        "restored",
        "applied",
        "rejected",
        "canonical_patch_count",
        "contract_released",
    }
    assert _body(res)["manifest"] is bridge.get_session(opened["session_id"]).manifest
    assert res["_meta"] == widget.resource_meta()


@pytest.mark.parametrize("legacy_args", [{}, {"summary": False}])
@pytest.mark.parametrize(
    "fragment, reason_elided",
    [
        ("x" * 64, False),
        ("x" * 7000, False),
        ("x" * 8000, True),
        ("x" * 20_000, True),
        ("图" * 5000, True),
        ('\\"\n' * 5000, True),
    ],
    ids=["short", "below-budget", "near-budget", "ascii-long", "utf8-long", "escaped-long"],
)
def test_apply_summary_bounds_real_missing_widget_reason_and_keeps_legacy_full(
    project, fake_pool, monkeypatch, fragment, reason_elided, legacy_args
):
    """真实 widget 缺失说明；量 content + body，含 UTF-8 / JSON 转义及预算两侧。"""
    monkeypatch.setenv(widget.WIDGET_ENV, "/tmp/" + fragment)
    assert widget.available() is False
    reason = widget.missing_reason()
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    res = _call("tavotto_apply_overrides", {"session_id": sid, "patches": [], "summary": True})
    body = _body(res)
    size = _wire_bytes(res)
    print({"reason_utf8_bytes": len(reason.encode("utf-8")), "summary_bytes": size})
    assert not res.get("isError") and size <= 16 * 1024
    assert body["canvas_ui"]["available"] is False and body["canvas_ui"]["code"] == "widget_missing"
    if reason_elided:
        assert "reason" not in body["canvas_ui"]
        assert "canvas_ui.reason" in body["elided"]["fields"]
    else:
        assert body["canvas_ui"]["reason"] == reason
    if body["elided"]["reason"] == "inline_budget":
        assert body["elided"]["final_bytes"] == size
    assert body["applied"] == body["canonical_patch_count"] == 0
    assert body["warning_count"] == body["rejected_count"] == 0
    assert body["worker_generation"] == fake_pool.generation
    assert body["restored"] is False and body["contract_released"] is False
    state = _body(_call("tavotto_session_state", {"session_id": sid}))
    assert (
        state["patch_hash"] == body["patch_hash"]
        and state["render_revision"] == body["render_revision"]
    )
    legacy = _call("tavotto_apply_overrides", {"session_id": sid, "patches": [], **legacy_args})
    assert not legacy.get("isError")
    assert _body(legacy)["canvas_ui"] == {
        "available": False,
        "code": "widget_missing",
        "reason": reason,
    }
    assert _body(legacy)["manifest"] == state["manifest"] and _body(legacy)["svg"] == state["svg"]


def test_apply_summary_bounds_the_envelope_and_keeps_diagnostics_on_demand(
    project, fake_pool, widget_present, monkeypatch
):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    original = fake_pool.override
    warnings = ['警告\n"' * 100_000]

    def noisy(*args, **kwargs):
        return {**original(*args, **kwargs), "warnings": warnings}

    monkeypatch.setattr(fake_pool, "override", noisy)
    patches = [None] * 20
    res = _call(
        "tavotto_apply_overrides",
        {"session_id": opened["session_id"], "patches": patches, "summary": True},
    )
    body = _body(res)
    assert not res.get("isError")
    assert _wire_bytes(res) <= 16 * 1024
    assert body["applied"] == body["canonical_patch_count"] == 0
    assert body["warning_count"] == 1 and body["rejected_count"] == 20
    assert {"warnings", "rejected"} <= set(body["elided"]["fields"])
    assert body["elided"]["final_bytes"] == _wire_bytes(res)
    assert body["session_id"] == opened["session_id"] and body["patch_hash"]
    count = len(fake_pool.calls)
    state = _body(_call("tavotto_session_state", {"session_id": body["session_id"]}))
    assert len(fake_pool.calls) == count
    receipt = state["last_apply"]
    assert receipt["render_revision"] == body["render_revision"]
    assert receipt["patch_hash"] == body["patch_hash"]
    assert state["warnings"] == warnings
    assert "warnings" not in receipt
    assert len(receipt["rejected"]) == 20
    assert receipt["rejected"][0]["index"] == 0 and receipt["rejected"][-1]["index"] == 19
    assert receipt["timings"] == {"total_ms": 1}
    assert body["worker_generation"] == fake_pool.generation
    assert body["contract_released"] is False and body["restored"] is False


def test_apply_summary_caps_extra_resident_diagnostics_and_replaces_them(project, fake_pool):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    sid = opened["session_id"]
    body = _body(
        _call(
            "tavotto_apply_overrides",
            {"session_id": sid, "patches": [None] * 6000, "summary": True},
        )
    )
    state = _body(_call("tavotto_session_state", {"session_id": sid}))
    session = bridge.get_session(sid)
    receipt = session.apply_receipt
    assert _wire_bytes(receipt) <= 64 * 1024
    assert state["last_apply"]["diagnostics_unavailable"] == ["rejected"]
    assert receipt["rejected_count"] == body["rejected_count"] == 6000
    assert receipt["warning_count"] == 0 and "rejected" not in receipt
    assert receipt["patch_hash"] == state["patch_hash"] == body["patch_hash"]
    assert "warnings" not in receipt and "manifest" not in receipt and "svg" not in receipt
    newer = _body(
        _call("tavotto_apply_overrides", {"session_id": sid, "patches": [], "summary": True})
    )
    assert session.apply_receipt is not receipt
    assert session.apply_receipt["rejected"] == []
    assert session.apply_receipt["rejected_count"] == 0
    assert session.apply_receipt["render_revision"] == newer["render_revision"]
    assert "diagnostics_unavailable" not in session.apply_receipt


@pytest.mark.parametrize("release", ["close", "evict", "shutdown", "scope"])
def test_apply_summary_diagnostics_are_released_with_the_session(
    project, fake_pool, monkeypatch, tmp_path, release
):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": [], "summary": True})
    session = bridge.get_session(sid)
    assert session.apply_receipt is not None
    if release == "close":
        assert bridge.close_session(sid)["closed"] is True
        assert (
            _body(_call("tavotto_session_state", {"session_id": sid}))["code"] == "unknown_session"
        )
    elif release == "evict":
        monkeypatch.setattr(bridge, "MAX_SESSIONS", 0)
        assert bridge._evict_if_needed() == [sid]
    elif release == "shutdown":
        bridge.shutdown_all()
    else:
        other = tmp_path / "other"
        other.mkdir()
        monkeypatch.setenv(bridge.ROOTS_ENV, str(other))
        bridge.reset_root_authority()
        assert (
            _body(_call("tavotto_session_state", {"session_id": sid}))["code"]
            == "workspace_root_changed"
        )
    assert sid not in bridge.sessions()
    assert session.apply_receipt is None


@pytest.mark.parametrize("invalid", [None, "true", 0, 1, [], {}])
def test_bad_summary_option_is_rejected_before_editing(project, fake_pool, invalid):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    count = len(fake_pool.calls)
    with pytest.raises(rpc.RpcError) as exc:
        _call(
            "tavotto_apply_overrides",
            {"session_id": opened["session_id"], "patches": [], "summary": invalid},
        )
    assert exc.value.code == rpc.INVALID_PARAMS
    assert len(fake_pool.calls) == count


def test_apply_summary_tracks_repeated_edits_and_does_not_mask_failure(
    project, fake_pool, monkeypatch
):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    args = {"session_id": opened["session_id"], "summary": True}
    first = _body(_call("tavotto_apply_overrides", {**args, "patches": []}))
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 12}]
    second = _body(_call("tavotto_apply_overrides", {**args, "patches": patches}))
    state = _body(_call("tavotto_session_state", {"session_id": args["session_id"]}))
    assert first["patch_hash"] != second["patch_hash"] == state["patch_hash"]
    assert first["render_revision"] + 1 == second["render_revision"] == state["render_revision"]
    assert state["last_apply"]["applied"] == 1

    def failed(*a, **k):
        raise bridge.engine_pool.WorkerError("渲染失败", code="render_failed")

    monkeypatch.setattr(fake_pool, "override", failed)
    failed_res = _call("tavotto_apply_overrides", {**args, "patches": []})
    assert failed_res["isError"] is True and _body(failed_res)["code"] == "render_failed"
    after = _body(_call("tavotto_session_state", {"session_id": args["session_id"]}))
    assert after["patches"] == patches and after["last_apply"] == state["last_apply"]
    assert after["patch_hash"] == second["patch_hash"]
    assert after["render_revision"] == second["render_revision"]


def test_apply_summary_contract_and_unknown_session_errors_stay_structured(project, fake_pool):
    missing = _call(
        "tavotto_apply_overrides", {"session_id": "missing", "patches": [], "summary": True}
    )
    assert missing["isError"] is True and _body(missing)["code"] == "unknown_session"
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    session = bridge.get_session(opened["session_id"])
    session.contract = {"contract_id": "test", "allowed": [], "allowed_adjust": []}
    count = len(fake_pool.calls)
    denied = _call(
        "tavotto_apply_overrides",
        {
            "session_id": session.id,
            "summary": True,
            "patches": [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 12}],
        },
    )
    assert denied["isError"] is True and _body(denied)["code"] == "requires_authorization"
    assert _body(denied)["contract_id"] == "test" and _body(denied)["violations"]
    assert len(fake_pool.calls) == count and session.contract["contract_id"] == "test"


@pytest.mark.parametrize("legacy_args", [{}, {"summary": False}])
@pytest.mark.parametrize(
    "diagnostic", ["x" * 100_000, "图" * 40_000, '\\"\n' * 40_000], ids=["ascii", "utf8", "escapes"]
)
def test_apply_summary_bounds_worker_errors_without_changing_state_or_legacy(
    project, fake_pool, monkeypatch, diagnostic, legacy_args
):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 12}]
    _call("tavotto_apply_overrides", {"session_id": sid, "patches": patches, "summary": True})
    before = _body(_call("tavotto_session_state", {"session_id": sid}))
    message = "渲染失败：" + diagnostic + "；请修正脚本后重试。"
    trace = "Traceback start\n" + diagnostic + "\nTraceback end"

    def failed(*a, **k):
        raise bridge.engine_pool.WorkerError(message, traceback_text=trace, code="render_failed")

    monkeypatch.setattr(fake_pool, "override", failed)
    args = {"session_id": sid, "patches": []}
    res = _call("tavotto_apply_overrides", {**args, "summary": True})
    size = len(json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    print({"error_kind": diagnostic[:1], "summary_error_bytes": size})
    assert size <= 16 * 1024
    body = _body(res)
    assert res["isError"] is True and body["ok"] is False and body["code"] == "render_failed"
    assert body["error"].startswith("渲染失败：") and body["error"].endswith("；请修正脚本后重试。")
    assert body["traceback"].startswith("Traceback start") and body["traceback"].endswith(
        "Traceback end"
    )
    assert set(body["elided"]["fields"]) == {"error", "traceback"}
    assert body["elided"]["diagnostics_unavailable"] is True
    assert "fetch_with" not in body["elided"]
    assert body["code"] not in res["content"][0]["text"]
    after = _body(_call("tavotto_session_state", {"session_id": sid}))
    assert after == before
    legacy = _call("tavotto_apply_overrides", {**args, **legacy_args})
    # `next` 是增量字段（ADR 0192 §3）：去掉它，旧调用方看到的失败回包一字不变
    assert _body(legacy)["next"]["action"] == "edit_script"
    del legacy["structuredContent"]["next"]
    assert legacy == {
        "isError": True,
        "content": [{"type": "text", "text": message}],
        "structuredContent": {
            "ok": False,
            "code": "render_failed",
            "error": message,
            "traceback": trace,
            "module": "",
        },
    }


def test_apply_summary_bounds_contract_errors_without_releasing_the_contract(project, fake_pool):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    session = bridge.get_session(sid)
    keys = [[f"text_{i}", "fontsize"] for i in range(6000)]
    contract = {"contract_id": "test", "allowed": keys, "allowed_adjust": keys}
    session.contract = contract
    before = _body(_call("tavotto_session_state", {"session_id": sid}))
    count = len(fake_pool.calls)
    patches = [{"gid": gid, "prop": prop, "value": 12} for gid, prop in keys]
    args = {"session_id": sid, "patches": patches}
    full = _call("tavotto_apply_overrides", args)
    res = _call("tavotto_apply_overrides", {**args, "summary": True})
    size = len(json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    print({"violations": len(_body(full)["violations"]), "summary_error_bytes": size})
    assert size <= 16 * 1024
    body = _body(res)
    assert res["isError"] is True and body["ok"] is False
    assert body["code"] == "requires_authorization" and body["contract_id"] == "test"
    assert body["error"] == _body(full)["error"]
    for key in ("violations", "allowed", "allowed_adjust"):
        assert body[key] and body[key] == _body(full)[key][: len(body[key])]
        assert body["elided"]["counts"][key] == 6000
    assert set(body["elided"]["fields"]) == {"violations", "allowed", "allowed_adjust"}
    assert "user_authorized=true" in body["error"]
    assert session.contract == contract and len(fake_pool.calls) == count
    assert _body(_call("tavotto_session_state", {"session_id": sid})) == before
    assert len(_body(full)["violations"]) == 6000 and _body(full)["allowed"] == keys


@pytest.mark.parametrize(
    "recovery",
    ["请用户检查：" + "图" * 40_000 + "；不要自动重试。", ["确认环境", "修正脚本"] * 6000],
    ids=["long_text", "many_steps"],
)
def test_apply_summary_bounds_recovery_and_marks_unavailable_details(monkeypatch, recovery):
    extra = {
        "recovery": recovery,
        "disposition": "ask_user_again",
        "confirmation": {"detail": "x" * 100_000},
    }
    exc = bridge.BridgeError("需要用户决定", code="needs_input", **extra)

    def failed(args):
        raise exc

    monkeypatch.setitem(server.HANDLERS, "tavotto_apply_overrides", failed)
    res = _call("tavotto_apply_overrides", {"summary": True})
    assert (
        len(json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 16 * 1024
    )
    body = _body(res)
    assert res["isError"] is True and body["code"] == "needs_input" and body["ok"] is False
    assert body["error"] == "需要用户决定" and body["disposition"] == "ask_user_again"
    assert body["recovery"] and set(body["elided"]["fields"]) == {"recovery", "confirmation"}
    if isinstance(recovery, str):
        assert body["recovery"].startswith("请用户检查：") and body["recovery"].endswith(
            "；不要自动重试。"
        )
    else:
        assert body["recovery"] == recovery[: len(body["recovery"])]
        assert body["elided"]["counts"]["recovery"] == len(recovery)
    assert "fetch_with" not in body["elided"] and "confirmation" not in body
    assert exc.payload() == {"ok": False, "code": "needs_input", "error": "需要用户决定", **extra}


@pytest.mark.parametrize("summary_args", [{}, {"summary": False}, {"summary": True}])
def test_small_apply_errors_remain_exactly_compatible(monkeypatch, summary_args):
    exc = bridge.BridgeError(
        "需要用户决定",
        code="needs_input",
        recovery=["确认环境", "修正脚本"],
        confirmation={"option": "project"},
    )

    def failed(args):
        raise exc

    monkeypatch.setitem(server.HANDLERS, "tavotto_apply_overrides", failed)
    res = _call("tavotto_apply_overrides", summary_args)
    assert res == {
        "isError": True,
        "content": [{"type": "text", "text": "需要用户决定\n恢复步骤：\n- 确认环境\n- 修正脚本"}],
        "structuredContent": exc.payload(),
    }


def test_apply_summary_keeps_a_large_recovery_step_and_bounds_combined_extras(monkeypatch):
    step = "请用户确认：" + '\\"\n' * 40_000 + "；不要自动授权。"
    extra = {f"detail_{i}": "x" * 900 for i in range(40)}
    exc = bridge.BridgeError("请先检查", code="needs_input", recovery=[step], **extra)

    def failed(args):
        raise exc

    monkeypatch.setitem(server.HANDLERS, "tavotto_apply_overrides", failed)
    res = _call("tavotto_apply_overrides", {"summary": True})
    assert (
        len(json.dumps(res, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 16 * 1024
    )
    body = _body(res)
    assert res["isError"] is True and body["code"] == "needs_input" and body["ok"] is False
    assert body["error"] == "请先检查" and len(body["recovery"]) == 1
    assert body["recovery"][0].startswith("请用户确认：")
    assert body["recovery"][0].endswith("；不要自动授权。")
    assert body["elided"]["counts"]["recovery"] == 1
    assert set(body["elided"]["fields"]) == {"recovery", *extra}
    assert exc.extra == {"recovery": [step], **extra}


def test_summary_option_is_declared_without_changing_legacy_defaults():
    tool = next(t for t in server._tools() if t["name"] == "tavotto_apply_overrides")
    option = tool["inputSchema"]["properties"]["summary"]
    assert option["type"] == "boolean" and option["default"] is False
    assert "summary" not in tool["inputSchema"]["required"]


def test_apply_summary_preserves_authorized_contract_release(project, fake_pool):
    sid = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )["session_id"]
    session = bridge.get_session(sid)
    session.contract = {"contract_id": "contract", "allowed": [], "allowed_adjust": []}
    session.normalized = {"patch_hash": session.patch_hash()}
    patches = [{"gid": "axes_0.xticks", "prop": "fontsize", "value": 11}]
    res = _call(
        "tavotto_apply_overrides",
        {"session_id": sid, "patches": patches, "summary": True, "user_authorized": True},
    )
    body = _body(res)
    assert not res.get("isError") and body["contract_released"] is True
    assert session.contract is None and session.normalized is None
    state = _body(_call("tavotto_session_state", {"session_id": sid}))
    assert state["patches"] == patches and state["patch_hash"] == body["patch_hash"]
    assert state["last_apply"]["contract_released"] is True


@pytest.mark.parametrize("summary_args", [{}, {"summary": True}])
def test_summary_keeps_raster_payloads_available_as_an_atomic_pair(
    project, fake_pool, widget_present, monkeypatch, summary_args
):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    original = fake_pool.override
    png = "iVBORw0KGgo=" * 120_000
    manifest = {"stem": "Fig1", "size_mm": [80, 60], "elements": []}

    def raster(*args, **kwargs):
        return {**original(*args, **kwargs), "svg": None, "preview": {"mode": "raster"}}

    monkeypatch.setattr(fake_pool, "override", raster)
    monkeypatch.setattr(
        fake_pool,
        "preview_png_snapshot",
        lambda *a: {"png": png, "manifest": manifest},
        raising=False,
    )
    res = _call(
        "tavotto_apply_overrides",
        {"session_id": opened["session_id"], "patches": [], **summary_args},
    )
    body = _body(res)
    count = len(fake_pool.calls)
    state = _body(_call("tavotto_session_state", {"session_id": opened["session_id"]}))
    assert len(fake_pool.calls) == count
    assert state["svg"] is None and state["preview"]["mode"] == "raster"
    assert state["preview_png_base64"] == png and state["preview_png_manifest"] == manifest
    assert state["patch_hash"] == body["patch_hash"]
    assert state["render_revision"] == body["render_revision"]
    if summary_args:
        assert _wire_bytes(res) <= 16 * 1024
        assert {"preview_png_base64", "preview_png_manifest"} <= set(body["elided"]["fields"])
        assert "preview_png_base64" not in body and "preview_png_manifest" not in body
    else:
        assert body["preview_png_base64"] == png and body["preview_png_manifest"] == manifest


def test_new_render_invalidates_the_previous_apply_receipt(project, fake_pool):
    opened = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    _call(
        "tavotto_apply_overrides",
        {"session_id": opened["session_id"], "patches": [], "summary": True},
    )
    before = _body(_call("tavotto_session_state", {"session_id": opened["session_id"]}))
    assert before["last_apply"]["render_revision"] == before["render_revision"]
    again = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert again["reused"] is True and again["render_revision"] > before["render_revision"]
    assert "last_apply" not in _body(
        _call("tavotto_session_state", {"session_id": opened["session_id"]})
    )


def test_open_carries_the_missing_input_offer_and_points_back_to_tavotto(project, monkeypatch):
    """数据找不到（ADR 0106）：载荷原样进 structuredContent，recovery 请用户回 Tavotto 里指认。"""
    offer = {
        "script": "fig1.py",
        "requested": "data/values.txt",
        "absolute": False,
        "via": "open",
        "others": [],
    }

    def fail(*a, **k):
        err = bridge.engine_pool.WorkerError("脚本要读取的文件不存在", code="missing_input")
        err.missing_input = offer
        raise err

    monkeypatch.setattr(bridge.engine_pool, "get", fail)
    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    assert result["isError"] is True
    body = _body(result)
    assert body["code"] == "missing_input"
    assert body["missing_input"] == offer
    human = result["content"][0]["text"]
    assert "data/values.txt" in human and "Tavotto" in human


def test_a_probe_or_native_miss_points_to_the_confirmed_rewrite_in_tavotto(project, monkeypatch):
    """exists / glob / C++ 读取器（ADR 0110）：recovery 指向 Tavotto 窗口里经确认的改写，不叫 Agent 改脚本。"""
    offer = {
        "script": "fig1.py",
        "requested": "/Users/a/proj/run/x.h5",
        "absolute": True,
        "via": "native",
        "others": [],
    }

    def fail(*a, **k):
        err = bridge.engine_pool.WorkerError("脚本执行失败", code="script_error")
        err.missing_input = offer
        raise err

    monkeypatch.setattr(bridge.engine_pool, "get", fail)
    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(result)
    assert body["missing_input"] == offer
    assert "勾选确认后才改写脚本" in body["recovery"] and "不要自己改用户的脚本" in body["recovery"]
    assert "token" not in json.dumps(body)


def test_the_rewrite_vias_mirror_the_engine():
    """插件不 import `inputremap`（最低版本兼容），它那份镜像必须与引擎逐项相等。"""
    from tavotto.engine import inputremap

    assert tuple(bridge.VIAS_NEED_REWRITE) == tuple(inputremap.VIAS_NEED_REWRITE)


# --------------------- U03：首开的「需要输入」与它的回答 -----------------------
#
# 桌面确认框、HTTP 的 `PATCH /api/engine/workdir`、MCP 的 `workdir=` 参数是**同一份**决定
# （`engine/workdir.set_mode`，ADR 0057 §三）。这里盯 MCP 这一面：pool 抛出的
# `workdir_confirmation_required` 要以结构化 `confirmation` + 可读的 `recovery` 回到 Codex，
# `workdir=` 要真的写进项目设置并让下一次 open 不再撞门。


def test_open_projects_the_workdir_confirmation_and_says_how_to_answer(project, monkeypatch):
    from tavotto.engine import workdir

    payload = {
        "kind": "workdir",
        "code": workdir.ERROR_CONFIRMATION_REQUIRED,
        "script": "fig1.py",
        "reason": workdir.REASON_PROJECT_ROOT_EVIDENCE,
        "recommended": "project_root",
        "options": [
            {
                "mode": "project_root",
                "cwd_origin": "project.root",
                "write_mode": "project_dir",
                "found": ["data/x.csv"],
                "recommended": True,
            },
            {
                "mode": "project",
                "cwd_origin": "script.parent",
                "write_mode": "project_dir",
                "found": [],
                "recommended": False,
            },
            {
                "mode": "sandbox",
                "cwd_origin": "sandbox",
                "write_mode": "sandboxed",
                "found": [],
                "recommended": False,
            },
        ],
        "conflicts": [],
        "reads": ["data/x.csv"],
    }

    def gate(*a, **k):
        err = bridge.engine_pool.WorkerError("要先选目录", code=workdir.ERROR_CONFIRMATION_REQUIRED)
        err.confirmation = payload
        raise err

    monkeypatch.setattr(bridge.engine_pool, "get", gate)
    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    assert result["isError"] is True
    body = _body(result)
    assert body["code"] == workdir.ERROR_CONFIRMATION_REQUIRED
    assert body["confirmation"] == payload
    # 给人 / 给 Codex 读的那份说得出下一步：带 workdir 再调一次；机器码不进 content
    human = result["content"][0]["text"]
    assert "workdir" in human and "project_root" in human
    assert workdir.ERROR_CONFIRMATION_REQUIRED not in human
    # 没有会话被登记（一张图都没开成）
    assert bridge.sessions() == {}


def test_open_with_workdir_records_the_decision_and_restarts_sessions(
    project, fake_pool, monkeypatch
):
    from tavotto.engine import workdir

    closed: list[str] = []
    monkeypatch.setattr(
        bridge.engine_pool, "shutdown_all", lambda root=None, wait=False: closed.append(root)
    )
    assert workdir.decided(project) is False
    out = _body(
        _call("tavotto_open_figure", {"project_path": str(project), "workdir": "project_root"})
    )
    assert out["ok"] is True
    assert workdir.mode_for(project) == "project_root"
    assert workdir.grant_for(project)["cwd_write"] == {
        "granted": True,
        "granted_at": workdir.grant_for(project)["cwd_write"]["granted_at"],
        "mode": "project_root",
    }
    assert closed == [str(project)]  # 模式变了：旧会话关掉（cwd 是 spawn 时定的）
    # 再开一次不带 workdir：决定记住了，同一模式，不再关会话
    _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
    )
    assert closed == [str(project)]
    # 选「继续沙盒」也是决定：模式没变，但 decided 为真，且没有授权
    bridge.sessions().clear()
    _body(_call("tavotto_open_figure", {"project_path": str(project), "workdir": "sandbox"}))
    assert workdir.decided(project) is True
    assert workdir.grant_for(project)["cwd_write"]["granted"] is False


def test_batch_open_honours_workdir_before_opening_anything(project, fake_pool, monkeypatch):
    """批量（stems / discover_stems）与单张同一处记账：带 workdir 的重试不能静默忽略，
    而且非字符串在分派之前就被拒（Codex #456 P2）。"""
    from tavotto.engine import workdir

    closed: list[str] = []
    monkeypatch.setattr(
        bridge.engine_pool, "shutdown_all", lambda root=None, wait=False: closed.append(root)
    )
    out = _body(
        _call(
            "tavotto_open_figure",
            {"project_path": str(project), "stems": ["Fig1"], "workdir": "project"},
        )
    )
    assert out["status"] in ("done", "partial", "failed")
    assert workdir.mode_for(project) == "project" and workdir.decided(project) is True
    assert closed == [str(project)]
    with pytest.raises(rpc.RpcError):
        _call(
            "tavotto_open_figure", {"project_path": str(project), "stems": ["Fig1"], "workdir": 3}
        )


def test_open_with_an_unknown_workdir_is_a_structured_error(project, fake_pool):
    from tavotto.engine import workdir

    result = _call("tavotto_open_figure", {"project_path": str(project), "workdir": "native"})
    assert result["isError"] is True
    assert _body(result)["code"] == workdir.ERROR_MODE_INVALID
    assert workdir.decided(project) is False


def test_an_unusable_explicit_interpreter_is_projected_with_its_reason(project, monkeypatch):
    def broken(*a, **k):
        err = bridge.engine_pool.WorkerError(
            "用不了", code=bridge.engine_pool.EXPLICIT_UNUSABLE_CODE
        )
        err.explicit = {
            "source": "configured",
            "python": "/secret/venv/bin/python",
            "reason": "no_matplotlib",
        }
        raise err

    monkeypatch.setattr(bridge.engine_pool, "get", broken)
    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    body = _body(result)
    assert body["code"] == bridge.engine_pool.EXPLICIT_UNUSABLE_CODE
    assert body["explicit"] == {"source": "configured", "reason": "no_matplotlib"}
    assert "/secret/venv" not in json.dumps(body["explicit"])  # 投影不带机器路径
    assert "不会自动换成别的环境" in result["content"][0]["text"]


# ---------------------------------------------------------------------------
# U04（ADR 0061）：跑前的依赖门在 MCP 这一面
#
# 桌面授权框、HTTP 的 `/api/engine/dependencies/plan` + `/prepare`、MCP 的 `prepare_dependencies=`
# 是**同一份**决定（`deprepair.create_joint_plan` + `prepare`）。这里盯 MCP：pool 抛出的
# `dependency_preparation_required` 要以结构化 `dependency_preparation` + 可读的 `recovery` 回到
# Codex；`prepare_dependencies=` 要真的走同一个事务（这里替身掉执行，事务本身在
# `tests/test_dependency_transaction.py` 真跑）；目标闭集；批量不接受。
# ---------------------------------------------------------------------------
def _dependency_offer() -> dict:
    return {
        "code": "dependency_preparation_required",
        "script": "fig1.py",
        "plan": {
            "status": "ready",
            "requirements": ["six==1.17.0", "tabulate[widechars]==0.9.0"],
            "constraints": [],
            "missing": [{"import_name": "six", "distribution": "six"}],
            "unknown": ["zzz_private"],
            "blocked": [],
        },
        "target_kind": "tavotto_managed",
        "targets": [{"kind": "tavotto_managed", "available": True, "reason": ""}],
        "rounds_remaining": 3,
        "asked_before": False,
    }


def test_open_projects_the_dependency_preparation_and_says_how_to_answer(project, monkeypatch):
    from tavotto.engine import deprepair

    payload = _dependency_offer()

    def gate(*a, **k):
        err = bridge.engine_pool.WorkerError(
            "要先准备依赖", code=deprepair.ERROR_PREPARATION_REQUIRED
        )
        err.dependency_preparation = payload
        raise err

    monkeypatch.setattr(bridge.engine_pool, "get", gate)
    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "profile_id": "lab-publication-v1"}
    )
    assert result["isError"] is True
    body = _body(result)
    assert body["code"] == deprepair.ERROR_PREPARATION_REQUIRED
    assert body["dependency_preparation"] == payload
    human = result["content"][0]["text"]
    assert "prepare_dependencies" in human and "tavotto_managed" in human
    assert "six==1.17.0" in human and "zzz_private" in human  # 装什么 / 不装什么都说了
    assert deprepair.ERROR_PREPARATION_REQUIRED not in human
    assert bridge.sessions() == {}


def test_open_on_a_clean_machine_says_the_download_out_loud(project, monkeypatch):
    """U05：门带 `private_python` 段（这台机器没有可用的 Python）时，`recovery` 把「先下载 Python x（约 N MB）」
    说出口；有缓存时说不联网；没有这一段一个字都不出现。"""
    from tavotto.engine import deprepair

    private = {
        "id": "cpython-3.13.15-7d50bb42813a",
        "version": "3.13.15",
        "target": "macos-arm64",
        "download_bytes": 25304407,
        "source_host": "github.com",
        "required": True,
        "cached": False,
        "network_required": True,
    }

    def _open_with(payload: dict) -> str:
        def gate(*a, **k):
            err = bridge.engine_pool.WorkerError(
                "要先准备依赖", code=deprepair.ERROR_PREPARATION_REQUIRED
            )
            err.dependency_preparation = payload
            raise err

        monkeypatch.setattr(bridge.engine_pool, "get", gate)
        result = _call(
            "tavotto_open_figure",
            {"project_path": str(project), "profile_id": "lab-publication-v1"},
        )
        assert result["isError"] is True
        assert _body(result)["dependency_preparation"] == payload
        return result["content"][0]["text"]

    human = _open_with({**_dependency_offer(), "private_python": private})
    assert "3.13.15" in human and "约 24 MB" in human and "不改动系统与 PATH" in human
    human = _open_with(
        {
            **_dependency_offer(),
            "private_python": {
                **private,
                "cached": True,
                "download_bytes": 0,
                "network_required": False,
            },
        }
    )
    assert "不联网" in human and "MB" not in human
    human = _open_with(_dependency_offer())
    assert "Python 3.13.15" not in human and "MB" not in human
    # 有渲染解释器、没有基础解释器：顶层没有这一段，下载只挂在受管目标上——选 tavotto_managed 才会下，
    # 版本与体积同样要说出口（Codex #475 P2）
    nested = {
        **_dependency_offer(),
        "targets": [
            {"kind": "tavotto_managed", "available": True, "reason": "", "private_python": private}
        ],
    }
    human = _open_with(nested)
    assert "选择 tavotto_managed 时会先下载" in human and "3.13.15" in human and "约 24 MB" in human
    assert "这台电脑没有可用的 Python" not in human
    human = _open_with(
        {
            **nested,
            "targets": [
                {
                    "kind": "tavotto_managed",
                    "available": True,
                    "reason": "",
                    "private_python": {**private, "cached": True, "download_bytes": 0},
                }
            ],
        }
    )
    assert "选择 tavotto_managed 时会先使用已下载" in human and "MB" not in human
    # 别的项目已经供应好了（required=false、零字节）：本项目仍是干净机器，来源照样说出口（Codex #475 P1）
    present = {
        **private,
        "required": False,
        "cached": True,
        "download_bytes": 0,
        "network_required": False,
    }
    human = _open_with({**_dependency_offer(), "clean_machine": True, "private_python": present})
    assert "这台电脑没有可用的 Python：授权后会先使用已下载" in human and "3.13.15" in human


def test_open_with_prepare_dependencies_runs_the_same_transaction_then_opens(
    project, fake_pool, monkeypatch
):
    """`prepare_dependencies=` = `create_joint_plan` + `prepare`（同一个事务，这里替身掉执行）；
    装完接着开图，返回里带 `prepared`。"""
    from tavotto.engine import deprepair

    calls: list = []

    class _Plan:
        plan_id = "jp-1"
        requirements = ("six==1.17.0",)

    def _create(root, script, *, target_kind, groups=None):
        calls.append(("create", script, target_kind))
        return _Plan()

    def _prepare(plan_id, on_event=None, *, claimed=False, confirmed_impact=None):
        calls.append(("prepare", plan_id, confirmed_impact))
        return {
            "ok": True,
            "target_kind": "tavotto_managed",
            "generation": "gabc",
            "installed": {"six": "1.17.0"},
        }

    monkeypatch.setattr(deprepair, "create_joint_plan", _create)
    monkeypatch.setattr(deprepair, "prepare", _prepare)
    out = _body(
        _call(
            "tavotto_open_figure",
            {
                "project_path": str(project),
                "prepare_dependencies": "tavotto_managed",
                "prepare_impact_digest": "d" * 32,
            },
        )
    )
    assert out["ok"] is True
    # 用户授权时看到的摘要原样交给执行端核对（Codex r4217992305）
    assert calls == [
        ("create", "fig1.py", "tavotto_managed"),
        ("prepare", "jp-1", "d" * 32),
    ]
    assert out["prepared"] == {
        "target_kind": "tavotto_managed",
        "generation": "gabc",
        "installed": {"six": "1.17.0"},
        "requirements": ["six==1.17.0"],
    }


def test_prepare_dependencies_target_is_a_closed_set_and_failures_are_structured(
    project, fake_pool, monkeypatch
):
    from tavotto.engine import deprepair

    result = _call(
        "tavotto_open_figure", {"project_path": str(project), "prepare_dependencies": "bundled"}
    )
    assert result["isError"] is True
    assert _body(result)["code"] == "dependency_target_invalid"
    # 计划 blocked：RepairError 带 joint → 结构化回去
    joint = {"status": "blocked", "blocked": [{"code": "dependency_conflict"}]}

    def _blocked(root, script, *, target_kind, groups=None):
        raise deprepair.RepairError(deprepair.ERROR_PLAN_BLOCKED, "联合计划不可执行", joint=joint)

    monkeypatch.setattr(deprepair, "create_joint_plan", _blocked)
    result = _call(
        "tavotto_open_figure",
        {
            "project_path": str(project),
            "prepare_dependencies": "tavotto_managed",
            "prepare_impact_digest": "d" * 32,
        },
    )
    assert result["isError"] is True
    body = _body(result)
    assert body["code"] == deprepair.ERROR_PLAN_BLOCKED and body["joint"] == joint
    # skip = 用户明确不准备、直接运行：记进门、不装、照常开图
    skipped: list = []
    monkeypatch.setattr(deprepair, "skip_preparation", lambda p, s: skipped.append((p, s)))
    monkeypatch.setattr(deprepair, "prepare", lambda *a, **k: pytest.fail("skip 不该执行任何安装"))
    out = _body(
        _call("tavotto_open_figure", {"project_path": str(project), "prepare_dependencies": "skip"})
    )
    assert out["ok"] is True and out["prepared"]["target_kind"] == "skip"
    assert skipped == [(str(project), "fig1.py")]
    # 非字符串在分派之前就拒；批量不接受
    with pytest.raises(rpc.RpcError):
        _call("tavotto_open_figure", {"project_path": str(project), "prepare_dependencies": 3})
    with pytest.raises(rpc.RpcError):
        _call(
            "tavotto_open_figure",
            {
                "project_path": str(project),
                "stems": ["Fig1"],
                "prepare_dependencies": "tavotto_managed",
            },
        )


@pytest.mark.parametrize("target", ["tavotto_managed", "project_venv"])
def test_prepare_dependencies_requires_and_binds_the_displayed_digest(
    project, fake_pool, monkeypatch, target
):
    """Codex r4217992305：MCP 入口与 HTTP 同一道门——会改环境的目标缺摘要 → `dependency_impact_required`，
    摘要与此刻计划对不上 → `dependency_impact_changed`（带此刻的摘要），两种都**一个字节没装**。"""
    from tavotto.engine import deprepair

    created: list = []
    executed: list = []

    class _Plan:
        plan_id = "jp-2"
        requirements = ("six==1.17.0",)
        impact_digest = "a" * 32

    def _create(root, script, *, target_kind, groups=None):
        created.append(target_kind)
        return _Plan()

    def _prepare(plan_id, on_event=None, *, claimed=False, confirmed_impact=None):
        if confirmed_impact != _Plan.impact_digest:
            raise deprepair.RepairError(
                deprepair.ERROR_IMPACT_CHANGED,
                "影响变了",
                impact={"installs": 1},
                impact_digest=_Plan.impact_digest,
            )
        executed.append(plan_id)
        return {"ok": True, "target_kind": target, "generation": "g", "installed": {}}

    monkeypatch.setattr(deprepair, "create_joint_plan", _create)
    monkeypatch.setattr(deprepair, "prepare", _prepare)
    base = {"project_path": str(project), "prepare_dependencies": target}
    for extra in ({}, {"prepare_impact_digest": ""}):
        result = _call("tavotto_open_figure", {**base, **extra})
        assert result["isError"] is True
        assert _body(result)["code"] == "dependency_impact_required"
    assert created == [] and executed == []  # 缺摘要连计划都不形成
    result = _call("tavotto_open_figure", {**base, "prepare_impact_digest": "b" * 32})
    assert result["isError"] is True
    body = _body(result)
    assert body["code"] == "dependency_impact_changed"
    assert body["impact_digest"] == "a" * 32  # 把此刻的实际影响交回去，Codex 请用户重新确认
    assert executed == []
    with pytest.raises(rpc.RpcError):
        _call("tavotto_open_figure", {**base, "prepare_impact_digest": 5})
    ok = _body(_call("tavotto_open_figure", {**base, "prepare_impact_digest": "a" * 32}))
    assert ok["ok"] is True and executed == ["jp-2"]


def test_raster_old_worker_remains_viewable_without_fabricating_geometry(project, raster_pool):
    raster_pool.preview_png_snapshot = None
    out = bridge.open_figure(str(project))
    assert base64.b64decode(out["preview_png_base64"]).startswith(b"\x89PNG")
    assert "preview_png_manifest" not in out
    assert out["preview_png_error"] == "preview_geometry_unavailable"
    assert any("升级 Tavotto" in warning for warning in out["warnings"])
    applied = bridge.apply_overrides(out["session_id"], [])
    state = bridge.session_state(out["session_id"])
    assert state["preview_png_base64"] == applied["preview_png_base64"]
    assert state["preview_png_manifest"] is None


def test_raster_replay_compares_canonical_manifests(project, raster_pool, monkeypatch):
    out = bridge.open_figure(str(project))
    monkeypatch.setattr(bridge.engine_pool, "one_shot", lambda *a, **k: FakeWorker())
    monkeypatch.setattr(bridge.engine_pool, "discard", lambda *a, **k: None)
    assert bridge.verify_replay(out["session_id"])["ok"]


# ----------------- 内置期刊库的 Agent 入口（ADR 0155 §9；夹具库 fx-*） -----------------
@pytest.fixture
def journal_catalog_on(tmp_path, monkeypatch):
    """开关打开 + 夹具期刊库（测试专用：生产里没有任何入口能设这个常量）。"""
    from tavotto.engine import journals

    vectors = json.loads(
        (Path(__file__).parent / "golden" / "journal_vectors.json").read_text("utf-8")
    )
    path = tmp_path / "journals.json"
    path.write_text(json.dumps(vectors["catalog"]), encoding="utf-8")
    monkeypatch.setenv(journals.JOURNALS_ENV, str(path))
    monkeypatch.setattr(journals, "JOURNAL_CATALOG_AGENTS", True)
    return journals


def _tool_names() -> list[str]:
    return [t["name"] for t in server._tools()]


@pytest.fixture
def journal_catalog_off(monkeypatch):
    """造「开关关着」：开关已随 ADR 0155 §11 打开，关着时的行为仍是契约（回滚时用）。"""
    from tavotto.engine import journals

    monkeypatch.setattr(journals, "JOURNAL_CATALOG_AGENTS", False)


def test_journal_surface_is_absent_while_the_switch_is_off(journal_catalog_off):
    tools = {t["name"]: t for t in server._tools()}
    assert "tavotto_list_journals" not in tools
    for name in server.JOURNAL_ID_TOOLS:
        assert "journal_id" not in tools[name]["inputSchema"]["properties"]


def test_journal_id_is_refused_with_a_structured_code_while_off(
    project, fake_pool, journal_catalog_off
):
    sid = _open(project)
    for name, args in (
        ("tavotto_preflight", {"session_id": sid, "journal_id": "fx-alpha"}),
        ("tavotto_export", {"session_id": sid, "journal_id": "fx-alpha"}),
        ("tavotto_open_figure", {"project_path": str(project), "journal_id": "fx-alpha"}),
        ("tavotto_list_journals", {}),
    ):
        res = _call(name, args)
        assert res["isError"] is True and _body(res)["code"] == "journal_catalog_disabled", name


def test_journal_surface_appears_when_the_switch_is_on(journal_catalog_on):
    tools = {t["name"]: t for t in server._tools()}
    assert "tavotto_list_journals" in tools
    for name in server.JOURNAL_ID_TOOLS:
        assert tools[name]["inputSchema"]["properties"]["journal_id"]["type"] == "string"
    assert tools["tavotto_list_journals"]["inputSchema"]["additionalProperties"] is False


def test_list_journals_tool_filters_and_reports_catalog_rev(journal_catalog_on):
    full = _body(_call("tavotto_list_journals", {}))
    assert full["catalog_rev"] == 1 and {j["id"] for j in full["journals"]} >= {"fx-alpha"}
    hit = _body(_call("tavotto_list_journals", {"query": "ＦＸＡ"}))
    assert [j["id"] for j in hit["journals"]] == ["fx-alpha"]
    assert _body(_call("tavotto_list_journals", {"query": "zzz"}))["journals"] == []


def test_journal_id_equals_the_desktop_binding_in_preflight_and_proof(
    project, fake_pool, journal_catalog_on, tmp_path
):
    sid = _open(project)
    out = _body(_call("tavotto_preflight", {"session_id": sid, "journal_id": "fx-alpha"}))
    expected = journal_catalog_on.journal_override("fx-alpha")
    assert out["profile"]["profile_id"] == journal_catalog_on.BASE_PROFILE_ID
    assert out["profile"]["journal"] == expected
    ref = out["journal_ref"]
    assert ref["id"] == "fx-alpha" and ref["catalog_rev"] == 1 and ref["retrieved"]
    assert out["profile"]["journal_ref"] == ref
    # 导出：结果与 proof report 都带 journal_ref
    done = bridge.export(sid, formats=["pdf"], journal_id="fx-alpha", explicit_confirm=True)
    assert done["journal_ref"] == ref
    proof = json.loads(Path(done["proof_path"]).read_text("utf-8"))
    assert proof["journal_ref"] == ref and proof["profile"]["journal_ref"] == ref


def test_journal_id_on_open_pins_the_session_profile(project, fake_pool, journal_catalog_on):
    opened = _body(
        _call("tavotto_open_figure", {"project_path": str(project), "journal_id": "fx-alpha"})
    )
    assert opened["journal_ref"]["id"] == "fx-alpha"
    # 之后不带参数的预检沿用会话里的期刊，journal_ref 还在
    again = _body(_call("tavotto_preflight", {"session_id": opened["session_id"]}))
    assert again["journal_ref"] == opened["journal_ref"]


def test_journal_id_conflicts_and_unknown_are_structured(project, fake_pool, journal_catalog_on):
    sid = _open(project)
    for extra in ({"profile_id": "lab-publication-v1"}, {"journal": {"widths_mm": {"single": 50}}}):
        res = _call("tavotto_preflight", {"session_id": sid, "journal_id": "fx-alpha", **extra})
        assert res["isError"] is True and _body(res)["code"] == "journal_id_conflict"
    res = _call("tavotto_preflight", {"session_id": sid, "journal_id": "no-such"})
    assert res["isError"] is True and _body(res)["code"] == "journal_unknown"
    batch = _call(
        "tavotto_open_figure",
        {"project_path": str(project), "stems": ["Fig1"], "journal_id": "no-such"},
    )
    assert batch["isError"] is True and _body(batch)["code"] == "journal_unknown"


@pytest.fixture
def old_engine_journals(monkeypatch):
    """旧引擎：已有 `engine.journals`（桌面期刊库），但没有 Agent 入口的新 API。"""
    import types

    old = types.SimpleNamespace(list_journals=lambda *a, **k: [], catalog_rev=lambda *a, **k: 1)
    real = bridge._optional_engine
    monkeypatch.setattr(
        bridge, "_optional_engine", lambda name: old if name == "journals" else real(name)
    )


def test_old_engine_journals_module_without_agent_api_means_off(old_engine_journals, project):
    tools = {t["name"]: t for t in server._tools()}  # 不抛 AttributeError
    assert "tavotto_list_journals" not in tools
    assert "journal_id" not in tools["tavotto_preflight"]["inputSchema"]["properties"]
    res = _call("tavotto_list_journals", {})
    assert res["isError"] is True and _body(res)["code"] == "journal_catalog_disabled"
    res = _call("tavotto_open_figure", {"project_path": str(project), "journal_id": "fx-alpha"})
    assert res["isError"] is True and _body(res)["code"] == "journal_catalog_disabled"
