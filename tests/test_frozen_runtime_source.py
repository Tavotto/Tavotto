"""冻结产物里，运行时要读自己源码的模块必须连 `.py` 原文一起收（1.0 beta 实测）。

数据出图生成脚本时要拼一份公共模块，内容是几个引擎模块里函数的**源码原文**（`ai_data_template._runtime_source`
用 `inspect.getsource`）。PyInstaller 默认只把字节码编进 PYZ，冻结产物里 getsource 报
`OSError: could not get source code`，「从数据到图」打开任何表都失败；源码树、wheel、CI 后端测试里 `.py` 都在，
所以这里测不出那个错误本身——这里看护的是**名单**：

* **名单完整**：`RUNTIME_SOURCE_MODULES` 恰好是 `RUNTIME_FUNCTIONS` 的定义处加上 `xlsxread`。以后往公共模块里
  加一个别的模块的函数而忘了更新名单，这里先红。
* **spec 真的按名单收**：`packaging/tavotto.spec` 里求名单的那几行照原样执行，结果与名单相同；`Analysis` 的
  `module_collection_mode` 对名单里每个模块都是 `"pyz+py"`。

产物上的真验证在 `scripts/smoke_app.py` 的 `_check_data_figure`（真调 `/api/ai/data-figure/propose` 并取一张缩略图）。
"""

from __future__ import annotations

import ast
from pathlib import Path

from tavotto.engine import ai_data_template as T, xlsxread

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "packaging" / "tavotto.spec"


def test_the_list_is_exactly_where_the_runtime_source_comes_from():
    used = {f.__module__ for f in T.RUNTIME_FUNCTIONS} | {xlsxread.__name__}
    assert set(T.RUNTIME_SOURCE_MODULES) == used
    assert len(T.RUNTIME_SOURCE_MODULES) == len(set(T.RUNTIME_SOURCE_MODULES))


def _spec_tree() -> ast.Module:
    return ast.parse(SPEC.read_text(encoding="utf-8"))


def _spec_list() -> tuple[str, ...]:
    """把 spec 里求 `RUNTIME_SOURCE_MODULES` 的语句原样执行一遍（不跑 PyInstaller）。"""
    wanted = {"_tpl_assign", "RUNTIME_SOURCE_MODULES"}
    stmts = [
        node
        for node in _spec_tree().body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in wanted for t in node.targets)
    ]
    assert {t.id for node in stmts for t in node.targets} == wanted
    scope = {"ast": ast, "PKG": ROOT / "src" / "tavotto"}
    exec(compile(ast.Module(body=stmts, type_ignores=[]), str(SPEC), "exec"), scope)
    return scope["RUNTIME_SOURCE_MODULES"]


def test_the_spec_reads_the_same_list():
    assert _spec_list() == T.RUNTIME_SOURCE_MODULES


def test_the_spec_collects_their_source_next_to_the_bytecode():
    calls = [
        node
        for node in ast.walk(_spec_tree())
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Analysis"
    ]
    assert len(calls) == 1
    (kw,) = [k for k in calls[0].keywords if k.arg == "module_collection_mode"]
    comp = kw.value
    assert isinstance(comp, ast.DictComp)
    assert isinstance(comp.value, ast.Constant) and comp.value.value == "pyz+py"
    (gen,) = comp.generators
    assert isinstance(gen.iter, ast.Name) and gen.iter.id == "RUNTIME_SOURCE_MODULES"
    assert isinstance(comp.key, ast.Name) and isinstance(gen.target, ast.Name)
    assert comp.key.id == gen.target.id and not gen.ifs
