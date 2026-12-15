"""打包入口只在命中 AppContainer 子进程标志时才 import `fixtools`（TVD-3HE6）。

`packaging/entry.py` 在 Windows 上曾为读一个常量，在每次启动的 `interpreter` 阶段、日志改道之前 import 整个
`tavotto.engine.fixtools`（包的 `__init__` 带进整个修复工具箱）。现在先比参数，命中才 import。
"""

from __future__ import annotations

import ast
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "packaging" / "entry.py"


def test_the_entry_flag_mirrors_the_child_flag():
    from tavotto.engine.fixtools import winappcontainer

    ns = runpy.run_path(str(ENTRY), run_name="not_main")
    assert ns["WIN_APPCONTAINER_CHILD_FLAG"] == winappcontainer.CHILD_FLAG


def _imports_fixtools(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.ImportFrom)
        and n.module
        and (
            n.module == "tavotto.engine.fixtools" or n.module.startswith("tavotto.engine.fixtools.")
        )
        or isinstance(n, ast.Import)
        and any(a.name.startswith("tavotto.engine.fixtools") for a in n.names)
        for n in ast.walk(node)
    )


def test_main_imports_fixtools_only_inside_the_branch_that_matched_the_flag():
    tree = ast.parse(ENTRY.read_text("utf-8"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    guarded = []
    for stmt in main.body:
        if not _imports_fixtools(stmt):
            continue
        # 唯一允许的形状：if 的条件里比较了参数与 WIN_APPCONTAINER_CHILD_FLAG，import 在它的分支体里
        assert isinstance(stmt, ast.If), ast.unparse(stmt)[:200]
        test = ast.dump(stmt.test)
        assert "WIN_APPCONTAINER_CHILD_FLAG" in test and "argv" in test, ast.unparse(stmt.test)
        assert not _imports_fixtools(stmt.test)
        assert not any(_imports_fixtools(s) for s in stmt.orelse)
        guarded.append(stmt)
    assert len(guarded) == 1, "AppContainer 子进程的分派应当恰好一处"
