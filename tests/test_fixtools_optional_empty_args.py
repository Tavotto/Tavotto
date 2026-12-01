"""可选参数传空值（`null` / `""` / `[]` / `{}`）= 没传：集中在 `run_tool` 分派处（评测 2026-12-01）。

判据的主语：**注册表里每个工具的 schema**（可选键 = 不在 `required`）与**经真实分派到达 handler 的参数**。
必填键的空值不动（交给工具自己的校验）；`set_run_environment` 的 `set` / `path_prepend` / `dll_dirs` 里空值是「清空该项」，是例外。
"""

from __future__ import annotations

import pytest

from tavotto.engine.fixtools import REGISTRY, AuditLog, FixTool, drop_empty_optionals
from tavotto.engine.fixtools.base import EMPTY_IS_A_VALUE
from tests import test_fixtools_change as _tc
from tests.test_fixtools import call

box = _tc.box
change_ctx, audit_lines, fake_python = _tc.change_ctx, _tc.audit_lines, _tc.fake_python

EMPTIES = [None, "", "  ", [], {}]


def _optional_keys(tool: FixTool) -> list[str]:
    required = set(tool.schema.get("required") or ())
    return [k for k in tool.schema.get("properties", {}) if k not in required]


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_every_tool_drops_empty_optionals_and_keeps_required_and_real_values(name):
    tool = REGISTRY[name]
    required = list(tool.schema.get("required") or ())
    exempt = EMPTY_IS_A_VALUE.get(name, frozenset())
    for key in _optional_keys(tool):
        for empty in EMPTIES:
            got = drop_empty_optionals(tool, {key: empty})
            assert (key in got) == (key in exempt), (name, key, empty)
        # 非空值、0 / False 不算空
        for real in ("x", ["x"], {"a": 1}, 0, False):
            assert drop_empty_optionals(tool, {key: real}) == {key: real}
    for key in required:
        for empty in EMPTIES:
            assert drop_empty_optionals(tool, {key: empty}) == {key: empty}, (name, key)


def test_the_only_exemption_is_set_run_environment_whose_empty_list_clears_that_field():
    assert EMPTY_IS_A_VALUE == {"set_run_environment": {"set", "path_prepend", "dll_dirs"}}
    assert set(EMPTY_IS_A_VALUE["set_run_environment"]) <= set(
        REGISTRY["set_run_environment"].schema["properties"]
    )


def test_the_input_dict_is_not_mutated():
    args = {"env": "e", "packages": ["a"], "allow_source_build": []}
    drop_empty_optionals(REGISTRY["install_packages"], args)
    assert args["allow_source_build"] == []


# --------------------------------------------------------------------------- 端到端（真实分派）
@pytest.mark.parametrize("empty", [[], None])
def test_install_packages_with_an_empty_allow_source_build_installs_like_absent(box, empty):
    ctx = change_ctx(box)
    r = call(
        ctx,
        "install_packages",
        {"env": "e", "packages": ["seaborn"], "allow_source_build": empty},
        AuditLog(),
    )
    assert not r.is_error, (r.code, r.content)
    assert ctx.fake_env.installs == [["seaborn"]]
    # 审计记的是模型原样发来的（空值也在），不隐藏模型行为
    assert "allow_source_build" in audit_lines(box)[-1]["args"]


@pytest.mark.parametrize("empty", ["", "  ", None])
def test_change_python_with_an_empty_version_means_pick_for_me(box, empty):
    seen = []
    newpy = fake_python(box, "py312")

    def changer(req):
        seen.append(req)
        return {"ok": True, "message": "Created.", "python": newpy}

    ctx = change_ctx(box, python_changer=changer)
    r = call(ctx, "change_python", {"version": empty})
    assert not r.is_error, (r.code, r.content)
    assert seen[0]["version"] is None


def test_an_empty_required_value_still_reaches_the_tool_own_validation(box):
    ctx = change_ctx(box)
    r = call(ctx, "install_packages", {"env": "e", "packages": []})
    assert r.is_error and r.code in {"bad_arguments", "bad_requirement"}
    assert ctx.fake_env.installs == []


def test_set_run_environment_empty_list_is_not_treated_as_nothing_given(box):
    ctx = change_ctx(box)
    r = call(ctx, "set_run_environment", {"path_prepend": []})
    # 被丢掉的话会是 bad_arguments（"Give `set`, ..."）；例外保住了「清空该项」的含义
    assert r.code != "bad_arguments", (r.code, r.content)
