"""插件工具评测集（`scripts/eval/plugin_tools/`，`claude plugin eval` 的套件）的形状与同源看护。

评测本身会花 Claude 额度、要维护者批准才跑；这里只守**不花钱就能抓住的漂移**：

* `mocks/tavotto/_tools.json` 是评测里「模拟的 Tavotto MCP」宣告的工具清单，与真实 `server._tools()`
  （全部开关打开）是一对同源对——工具说明改了而它没重生成，评测量的就是一份过期的说明（红）；
* 每个工具有且只有一份 mock，每份 mock 是合法 JSON，带 `base_revision` 的 mock 与真实 schema 同为字符串
  （整数会让模型拿不到能填进下一个工具的值，四图排版那一例就是这样走不完的）；
* 每个 grader 点名的工具都真实存在；用例 frontmatter 只用 `claude plugin eval` 认得的键；
* 入库的只有用例与 mock，没有运行结果、没有本机路径。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "scripts" / "eval" / "plugin_tools"
MOCKS = EVALS / "mocks" / "tavotto"
SERVER_PY = ROOT / "codex-plugin" / "mcp" / "tavotto_mcp" / "server.py"
#: Claude Code 在 grader 里给本插件 MCP 工具起的全名前缀（插件名 tavotto、服务器名 tavotto）
TOOL_PREFIX = "mcp__plugin_tavotto_tavotto__"
#: `claude plugin eval` 文档列出的 prompt.md frontmatter 键；未知键是加载错误
PROMPT_KEYS = {
    "schema_version",
    "name",
    "description",
    "tags",
    "plugins",
    "runs",
    "expected_outcome",
    "model",
    "max_turns",
    "timeout_seconds",
    "allowed_tools",
    "disallowed_tools",
    "append_system_prompt",
    "env",
}
GRADER_TYPES = {"regex", "tool_used", "tool_order", "file_exists", "llm", "baseline"}


def _load_regen():
    spec = importlib.util.spec_from_file_location(
        "plugin_evals_regen_tools", EVALS / "regen_tools.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _frontmatter(path: Path) -> tuple[dict, str]:
    yaml = pytest.importorskip("yaml")
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    assert m, f"{path.relative_to(ROOT)}: 缺 frontmatter"
    return (yaml.safe_load(m.group(1)) or {}), m.group(2)


def _tools() -> list[dict]:
    return json.loads((MOCKS / "_tools.json").read_text(encoding="utf-8"))["tools"]


def _case_dirs() -> list[Path]:
    return sorted(p.parent for p in EVALS.glob("*/prompt.md"))


# --------------------------------------------------------------------------- 工具清单同源
def test_tools_json_matches_the_real_host_tool_list():
    """改了工具说明 / schema / 新增工具而没跑 `python scripts/eval/plugin_tools/regen_tools.py`：这里变红。"""
    regen = _load_regen()
    current = (MOCKS / "_tools.json").read_text(encoding="utf-8")
    assert regen.render() == current, (
        "scripts/eval/plugin_tools/mocks/tavotto/_tools.json 与真实工具清单不一致："
        "运行 python scripts/eval/plugin_tools/regen_tools.py 重生成，并给新增 / 改名的工具补 mock"
    )


def _bridge_gate_calls(node: ast.AST) -> set[str]:
    return {
        n.func.attr
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "bridge"
        and re.search(r"(available|enabled)$", n.func.attr)
    }


def test_regen_gate_list_covers_every_gate_in_tools():
    """`server._tools()`（含它调的 `_add_journal_catalog_tools`）里用到的每个 `bridge.*()` 条件开关都要在
    `regen_tools.GATE_FUNCS` 里；漏一个，重生成时那组工具按本机状态时有时无，`_tools.json` 会随机器变。"""
    regen = _load_regen()
    tree = ast.parse(SERVER_PY.read_text(encoding="utf-8"))
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    used = _bridge_gate_calls(fns["_inner_tools"]) | _bridge_gate_calls(
        fns["_add_journal_catalog_tools"]
    )
    assert used, "没解析到任何开关：_tools() 的写法变了，这条看护要跟着改"
    missing = sorted(used - set(regen.GATE_FUNCS))
    assert not missing, f"regen_tools.GATE_FUNCS 漏了这些开关: {missing}"
    stale = sorted(set(regen.GATE_FUNCS) - _bridge_gate_calls(tree))
    assert not stale, f"regen_tools.GATE_FUNCS 里有 server.py 已不用的开关: {stale}"


# --------------------------------------------------------------------------- mock
def test_every_tool_has_exactly_one_mock_and_no_orphans():
    tools = {t["name"] for t in _tools()}
    mocks = {p.stem for p in MOCKS.glob("tavotto_*.md")}
    assert tools - mocks == set(), (
        f"这些工具没有 mock（评测里模型调了会拿不到回包）: {sorted(tools - mocks)}"
    )
    assert mocks - tools == set(), f"这些 mock 对应的工具已不存在: {sorted(mocks - tools)}"


#: 按入参分回包的写法（`claude plugin eval` 的替换语法）：整份正文 = 一个按某个入参取的夹具
_BY_INPUT = re.compile(r"\{\{file:(fixtures/[A-Za-z0-9_.-]*)\{input\.(\w+)\}(\.json)\}\}\s*")


def _mock_bodies(path: Path) -> list:
    """一份 mock 可能回的每一种内容。按入参分回包时，schema 里那个入参的**每个**取值都要有夹具。"""
    text = path.read_text(encoding="utf-8")
    by_input = _BY_INPUT.fullmatch(text)
    if not by_input:
        return [json.loads(text)]
    head, field, tail = by_input.groups()
    tool = next(t for t in _tools() if t["name"] == path.stem)
    values = tool["inputSchema"]["properties"][field]["enum"]
    assert field in tool["inputSchema"]["required"], f"{path.name}: 按可省略的入参分回包"
    return [json.loads((MOCKS / f"{head}{v}{tail}").read_text(encoding="utf-8")) for v in values]


def test_mock_bodies_are_json_objects():
    for p in sorted(MOCKS.glob("tavotto_*.md")):
        for body in _mock_bodies(p):
            assert isinstance(body, dict), f"{p.name}: 回包要是 JSON 对象"


def test_mock_base_revision_is_a_string_like_the_real_schema():
    """真实 schema 里所有 `base_revision` 都是 string（`atomicio.revision_of` 的摘要）；mock 给整数 / 不给，
    模型就拿不到能传给 arrange / annotate 的值，评测在环境上走不通。"""
    for t in _tools():
        props = t["inputSchema"].get("properties", {})
        if "base_revision" in props:
            assert props["base_revision"]["type"] == "string", t["name"]
    for p in sorted(MOCKS.glob("tavotto_*.md")):
        for body in _mock_bodies(p):
            if "base_revision" in body:
                assert isinstance(body["base_revision"], str), f"{p.name}: base_revision 要是字符串"


def test_layout_story_mock_gives_the_values_arrange_plan_needs():
    """`tavotto_layout_arrange_plan` 要 `base_revision` 与短号 P1…（出自 layout_story）；story 的 mock 缺任何一样，
    模型就没法调 plan（12-17 那轮 c07 两次都因此没走到 plan）。"""
    story = json.loads((MOCKS / "tavotto_layout_story.md").read_text(encoding="utf-8"))
    assert story["base_revision"]
    refs = [f["ref"] for f in story["digest"]["figures"]]
    assert refs == [f"P{i}" for i in range(1, len(refs) + 1)]
    scene = json.loads((MOCKS / "tavotto_layout_scene.md").read_text(encoding="utf-8"))
    assert scene["base_revision"] == story["base_revision"]
    assert len(scene["panels"]) == len(refs), "scene 与 story 的子图数要一致"


# --------------------------------------------------------------------------- 用例
def test_cases_have_graders_and_known_frontmatter():
    cases = _case_dirs()
    assert len(cases) >= 15
    names = set()
    for d in cases:
        fm, body = _frontmatter(d / "prompt.md")
        assert set(fm) <= PROMPT_KEYS, (
            f"{d.name}: prompt.md 有 claude plugin eval 不认得的键 {set(fm) - PROMPT_KEYS}"
        )
        assert fm.get("name", d.name) == d.name
        assert body.strip(), f"{d.name}: 提示词为空"
        names.add(d.name)
        graders = sorted((d / "graders").glob("*.md"))
        assert graders, f"{d.name}: 没有 grader 的用例加载即失败"
        for g in graders:
            gfm, _ = _frontmatter(g)
            assert gfm.get("type") in GRADER_TYPES, f"{g.relative_to(EVALS)}: type 不认得"
    assert len(names) == len(cases)


def test_graders_only_name_real_tools():
    tools = {t["name"] for t in _tools()}
    seen = 0
    for g in sorted(EVALS.glob("*/graders/*.md")):
        for name in re.findall(rf"{TOOL_PREFIX}(\w+)", g.read_text(encoding="utf-8")):
            seen += 1
            assert name in tools, f"{g.relative_to(EVALS)}: 点名的工具 {name} 不在真实工具清单里"
    assert seen > 0


def test_project_cases_tell_the_model_the_sandbox_has_no_project_files():
    """提示词里的 /Users/demo/paper 在评测沙盒里不存在；不说明的话模型去 Read 落空、停下来问用户（没调工具就算没过）。"""
    for d in _case_dirs():
        fm, body = _frontmatter(d / "prompt.md")
        if "/Users/demo/paper" in body:
            assert "/Users/demo/paper" in fm.get("append_system_prompt", ""), (
                f"{d.name}: 提示词用了沙盒里不存在的项目路径，要在 append_system_prompt 里说明"
            )


# --------------------------------------------------------------------------- 入库卫生
def test_no_results_or_local_paths_are_committed():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "scripts/eval/plugin_tools/results/" in ignore, (
        "评测运行结果只留本机：.gitignore 要忽略 results/"
    )
    for p in EVALS.rglob("*"):
        if p.suffix not in {".md", ".json", ".py"} or "__pycache__" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for bad in ("/Volumes/", "/Users/jiaqi", "/private/tmp", "prepsession"):
            assert bad not in text, f"{p.relative_to(ROOT)}: 含本机路径 / 禁用词 {bad!r}"
