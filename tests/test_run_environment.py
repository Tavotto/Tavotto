"""按项目的运行环境变量（ADR 0221 修订 §九-2，`engine/runenv.py` + `set_run_environment`）。

判据的主语：

* **校验**（`runenv.clean` 写入 / `runenv.normalize` 读取）：拒绝键逐个拒（大小写折叠）、凭据形状键名拒、路径类必须是已存在的绝对目录；
  config.json 被手改成不合格的内容时，读取一侧**丢掉**它，绝不交给子进程；
* **同源**：safe worker 的 Python 池 spawn 与桌面拥有的 native 会话都经 `runenv.apply`，两条入口各真起一个子进程读 `os.environ`；
* **池键**：设了才多一段、没设逐字节不变、内容变了键变（变了要换 worker）；
* **工具**：弹卡逐条列值、PYTHONPATH 单独提示、拒绝时不写、快照后 `rollback` 能撤回、被拒不计入「尝试过修复」；
* **Windows `dll_dirs`**：私有变量 + 启动钩子（`bridgeboot.install_run_dll_directories`），用替身 `os` 模拟。
"""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest

from support import desktopkit
from support.bridgekit import USER_PYTHON, needs_user_python
from tavotto.engine import (
    bridgeboot,
    config as engine_config,
    pool as engine_pool,
    runenv,
)
from tavotto.engine.fixtools import REGISTRY, run_tool
from test_fixtools import box, call, make_ctx  # noqa: F401


@pytest.fixture
def proj(box):  # noqa: F811
    return box.proj


def _dirs(tmp_path: Path, *names: str) -> list[str]:
    out = []
    for name in names:
        d = tmp_path / name
        d.mkdir(parents=True, exist_ok=True)
        out.append(str(d))
    return out


# =========================================================================== 校验
@pytest.mark.parametrize(
    "key",
    [
        "PYTHONHOME",
        "pythonhome",
        "PYTHONSTARTUP",
        "PythonInspect",
        "PYTHONIOENCODING",
        "pythonwarnings",
        "LD_PRELOAD",
        "ld_audit",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "dyld_framework_path",
        "TAVOTTO_ROOT_DLL_DIR",
        "tavotto_anything",
        "TAVOTTO_RUN_DLL_DIRS",
        "PATH",
        "Path",
    ],
)
def test_denied_keys_are_refused_case_insensitively(key):
    with pytest.raises(runenv.RunEnvError) as err:
        runenv.clean(set_vars={key: "x"})
    assert err.value.code == runenv.CODE_DENIED_KEY


@pytest.mark.parametrize(
    "key",
    [
        "MY_API_KEY",
        "GITHUB_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "db_password",
        "SharedAccessKey",
        "x_sig",
    ],
)
def test_credential_shaped_names_are_refused_by_the_scrub_table(key):
    with pytest.raises(runenv.RunEnvError) as err:
        runenv.clean(set_vars={key: "x"})
    assert err.value.code == runenv.CODE_CREDENTIAL_KEY


@pytest.mark.parametrize("key", ["", "1A", "A=B", "A B", "A\x00B", "é", "A" * 65, 3, None])
def test_malformed_names_are_refused(key):
    with pytest.raises(runenv.RunEnvError) as err:
        runenv.clean(set_vars={key: "x"})
    assert err.value.code == runenv.CODE_BAD_KEY


def test_ordinary_and_pythonpath_names_are_allowed():
    got = runenv.clean(
        set_vars={
            "OMP_NUM_THREADS": "1",
            "MPLBACKEND": "Agg",
            "PYTHONPATH": "/x",
            "LD_LIBRARY_PATH": "/y",
            "MAX_TOKENS": "5",
        }
    )
    assert set(got["set"]) == {
        "OMP_NUM_THREADS",
        "MPLBACKEND",
        "PYTHONPATH",
        "LD_LIBRARY_PATH",
        "MAX_TOKENS",
    }


def test_limits_on_counts_lengths_and_shapes(tmp_path):
    with pytest.raises(runenv.RunEnvError) as err:
        runenv.clean(set_vars={f"V{i}": "1" for i in range(runenv.MAX_VARIABLES + 1)})
    assert err.value.code == runenv.CODE_TOO_MANY
    for bad in ("x" * (runenv.MAX_VALUE_LEN + 1), "a\nb", "a\x00b", 5):
        with pytest.raises(runenv.RunEnvError) as err:
            runenv.clean(set_vars={"V": bad})
        assert err.value.code == runenv.CODE_BAD_VALUE
    with pytest.raises(runenv.RunEnvError):
        runenv.clean(set_vars={"Foo": "1", "FOO": "2"})  # Windows 上是同一个变量
    many = _dirs(tmp_path, *[f"d{i}" for i in range(runenv.MAX_DIRS + 1)])
    with pytest.raises(runenv.RunEnvError) as err:
        runenv.clean(path_prepend=many)
    assert err.value.code == runenv.CODE_TOO_MANY


def test_folder_entries_must_be_existing_absolute_directories(tmp_path):
    good, other = _dirs(tmp_path, "a", "b")
    assert runenv.clean(path_prepend=[good, good, other], dll_dirs=[other]) == {
        "path_prepend": [os.path.normpath(good), os.path.normpath(other)],
        "dll_dirs": [os.path.normpath(other)],
    }
    afile = tmp_path / "f.txt"
    afile.write_text("x")
    for bad in (str(tmp_path / "missing"), "relative/dir", str(afile), "", "a\x00b", 5):
        for field in ("path_prepend", "dll_dirs"):
            with pytest.raises(runenv.RunEnvError) as err:
                runenv.clean(**{field: [bad]})
            assert err.value.code == runenv.CODE_BAD_DIR
    with pytest.raises(runenv.RunEnvError):
        runenv.clean(path_prepend="/tmp")  # 不是列表


def test_a_hand_edited_store_drops_what_the_write_path_would_refuse(proj, tmp_path):
    """config.json 可以被手改：读取一侧丢掉不合格条目，`apply` 因此绝不把 `PYTHONHOME` 之类交给子进程。"""
    (good,) = _dirs(tmp_path, "g")
    engine_config.set_project_settings(
        str(proj),
        {
            runenv.SETTINGS_KEY: {
                "set": {
                    "PYTHONHOME": "/evil",
                    "ok_var": "1",
                    "LD_PRELOAD": "x",
                    "A_TOKEN": "s",
                    3: "x",
                },
                "path_prepend": [good, "relative", 7],
                "dll_dirs": "not-a-list",
            }
        },
    )
    cfg = runenv.for_project(proj)
    assert cfg == {"set": {"ok_var": "1"}, "path_prepend": [good], "dll_dirs": []}
    env = runenv.apply({"PATH": "/bin"}, cfg, nt=False)
    assert "PYTHONHOME" not in env and "LD_PRELOAD" not in env and env["ok_var"] == "1"
    engine_config.set_project_settings(str(proj), {runenv.SETTINGS_KEY: "garbage"})
    assert runenv.is_empty(runenv.for_project(proj))


# =========================================================================== 叠加
def test_apply_sets_prepends_and_does_not_mutate(tmp_path):
    a, b = _dirs(tmp_path, "a", "b")
    cfg = {"set": {"X": "1"}, "path_prepend": [a, b], "dll_dirs": [a]}
    base = {"PATH": "/usr/bin", "KEEP": "k"}
    out = runenv.apply(base, cfg, nt=False)
    assert base == {"PATH": "/usr/bin", "KEEP": "k"}
    assert out["X"] == "1" and out["KEEP"] == "k"
    assert (
        out["PATH"] == f"{a}:{b}:/usr/bin"
    )  # nt=False 固定用「:」连接；不按「:」拆（Windows 临时目录带盘符）
    assert runenv.DLL_DIRS_ENV not in out  # 非 Windows 不设


def test_apply_skips_folders_that_have_vanished_and_empty_is_a_copy(tmp_path):
    (a,) = _dirs(tmp_path, "a")
    gone = str(tmp_path / "gone")
    out = runenv.apply(
        {"PATH": "/p"}, {"set": {}, "path_prepend": [gone, a], "dll_dirs": []}, nt=False
    )
    assert out["PATH"] == f"{a}:/p"
    base = {"A": "1"}
    same = runenv.apply(base, {"set": {}, "path_prepend": [], "dll_dirs": []})
    assert same == base and same is not base


def test_apply_on_windows_folds_names_uses_semicolon_and_sets_the_dll_variable(tmp_path):
    a, b = _dirs(tmp_path, "a", "b")
    cfg = {"set": {"Omp": "2"}, "path_prepend": [a], "dll_dirs": [a, b, str(tmp_path / "gone")]}
    out = runenv.apply({"Path": "C:\\Windows", "OMP": "9"}, cfg, nt=True)
    assert out["Path"] == f"{a};C:\\Windows" and "PATH" not in out  # 沿用原来的写法，不并存两个
    assert out["Omp"] == "2" and "OMP" not in out
    assert out[runenv.DLL_DIRS_ENV] == f"{a};{b}"


def test_the_dll_variable_name_has_one_spelling_on_both_sides():
    assert runenv.DLL_DIRS_ENV == bridgeboot.RUN_DLL_DIRS_ENV


def test_the_dll_startup_hook_registers_only_existing_folders_on_windows(tmp_path, monkeypatch):
    a, b = _dirs(tmp_path, "a", "b")
    added: list[str] = []
    fake_os = types.SimpleNamespace(
        name="nt",
        environ={bridgeboot.RUN_DLL_DIRS_ENV: f"{a};{tmp_path / 'gone'};;{b}"},
        path=os.path,
        add_dll_directory=lambda p: added.append(p) or object(),
    )
    monkeypatch.setattr(bridgeboot, "os", fake_os)
    monkeypatch.setattr(bridgeboot, "_RUN_DLL_HANDLES", [])
    assert bridgeboot.install_run_dll_directories() == 2
    assert added == [a, b] and len(bridgeboot._RUN_DLL_HANDLES) == 2
    fake_os.name = "posix"
    assert bridgeboot.install_run_dll_directories() == 0
    fake_os.name = "nt"
    fake_os.environ = {}
    assert bridgeboot.install_run_dll_directories() == 0


# =========================================================================== 池键
def test_pool_key_and_cache_dir_gain_a_segment_only_when_set(proj, tmp_path):
    (good,) = _dirs(tmp_path, "g")
    plain_key = engine_pool._worker_key(str(proj), "s/fig.py")
    plain_base = engine_pool._worker_base(str(proj), "s/fig.py")
    assert plain_key == (engine_pool._norm_dir(str(proj)), "s/fig.py")  # 没设：逐字节不变
    assert runenv.key(proj) == ""

    runenv.write(proj, {"set": {"A": "1"}, "path_prepend": [], "dll_dirs": []})
    first = engine_pool._worker_key(str(proj), "s/fig.py")
    assert first[:2] == plain_key and len(first) == 3 and first[2].startswith("re")
    assert engine_pool._worker_base(str(proj), "s/fig.py") != plain_base
    assert "A" not in first[2]  # 原文不进键

    runenv.write(proj, {"set": {"A": "2"}, "path_prepend": [], "dll_dirs": []})
    second = engine_pool._worker_key(str(proj), "s/fig.py")
    assert second != first  # 变了就是另一条会话（旧 worker 不会被当成它）
    runenv.write(proj, {"set": {"A": "2"}, "path_prepend": [good], "dll_dirs": []})
    assert engine_pool._worker_key(str(proj), "s/fig.py") != second
    runenv.write(proj, None)
    assert engine_pool._worker_key(str(proj), "s/fig.py") == plain_key
    # 固定的图表任务 worker 不带这一段
    runenv.write(proj, {"set": {"A": "1"}, "path_prepend": [], "dll_dirs": []})
    assert engine_pool._worker_key(str(proj), "", task="chart") == (
        engine_pool._norm_dir(str(proj)),
        "",
        "task:chart",
    )


# =========================================================================== 两条入口同源（各真起一个子进程）
READ_ENV = (
    "import os, sys\n"
    "print('RUNENV_OMP=' + os.environ.get('OMP_NUM_THREADS', '-'))\n"
    "print('RUNENV_PATH0=' + os.environ.get('PATH', '').split(os.pathsep)[0])\n"
    "sys.stdout.flush()\n"
)


def _configure(proj: Path, tmp_path: Path) -> str:
    (folder,) = _dirs(tmp_path, "tools")
    runenv.write(proj, {"set": {"OMP_NUM_THREADS": "7"}, "path_prepend": [folder], "dll_dirs": []})
    return os.path.normpath(folder)


def test_launch_env_applies_the_run_environment_after_the_overlay(tmp_path):
    (folder,) = _dirs(tmp_path, "tools")
    cfg = {"set": {"PYTHONPATH": "/mine"}, "path_prepend": [folder], "dll_dirs": []}
    overlay = None
    got = engine_pool.launch_env(None, "/p", {"PATH": "/bin"}, overlay, bundled=True, run_env=cfg)
    assert got["PYTHONPATH"] == "/mine" and got["PATH"].split(os.pathsep)[0] == folder
    assert engine_pool.launch_env(None, "/p", None, None, bundled=False, run_env=None) is None
    empty = {"set": {}, "path_prepend": [], "dll_dirs": []}
    assert engine_pool.launch_env(None, "/p", None, None, bundled=False, run_env=empty) is None


@needs_user_python
def test_safe_worker_child_sees_the_run_environment(proj, tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", USER_PYTHON)
    monkeypatch.setattr(
        engine_pool.workdir, "mode_for", lambda *a, **k: engine_pool.workdir.MODE_SANDBOX
    )
    folder = _configure(proj, tmp_path)
    (proj / "plot.py").write_text(
        "import os\n"
        "assert os.environ.get('OMP_NUM_THREADS') == '7', os.environ.get('OMP_NUM_THREADS')\n"
        f"assert os.environ['PATH'].split(os.pathsep)[0] == {folder!r}, os.environ['PATH'][:200]\n",
        encoding="utf-8",
    )
    worker = engine_pool.EngineWorker("plot.py", str(proj), "__main__", base_dir=tmp_path / "w")
    try:
        worker.ensure_built()  # 断言不过 = 脚本报错 = WorkerError
    finally:
        worker.force_kill()


@needs_user_python
def test_safe_worker_child_without_settings_does_not_see_them(proj, tmp_path, monkeypatch):
    """反面：没设的项目，子进程里没有这个变量（断言恒真的证据）。"""
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", USER_PYTHON)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    monkeypatch.setattr(
        engine_pool.workdir, "mode_for", lambda *a, **k: engine_pool.workdir.MODE_SANDBOX
    )
    (proj / "plot.py").write_text(
        "import os\nassert 'OMP_NUM_THREADS' not in os.environ\n", encoding="utf-8"
    )
    worker = engine_pool.EngineWorker("plot.py", str(proj), "__main__", base_dir=tmp_path / "w")
    try:
        worker.ensure_built()
    finally:
        worker.force_kill()


@needs_user_python
def test_native_desktop_session_child_sees_the_same_run_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    proj = tmp_path / "proj"
    proj.mkdir()
    folder = _configure(proj, tmp_path)
    session = desktopkit.start(tmp_path, READ_ENV)
    try:
        desktopkit.finish(session)
        out = desktopkit.tail(session)
    finally:
        if not session.owned.finished:
            session.cancel_owned()
    assert "RUNENV_OMP=7" in out
    assert f"RUNENV_PATH0={folder}" in out


@needs_user_python
def test_native_child_without_settings_is_untouched(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    session = desktopkit.start(tmp_path, READ_ENV)
    try:
        desktopkit.finish(session)
        out = desktopkit.tail(session)
    finally:
        if not session.owned.finished:
            session.cancel_owned()
    assert "RUNENV_OMP=-" in out


def test_terminal_native_spec_still_inherits_the_callers_environment(tmp_path):
    """`tavotto run`（terminal 档）是用户自己的 shell：spec 里 env 恒 None，运行环境不进 spec。"""
    from tavotto.engine import execspec

    proj = tmp_path / "p"
    proj.mkdir()
    (proj / "f.py").write_text("x=1\n")
    py = (
        sys.executable
    )  # 绝对路径（Windows 上 "/py" 不算绝对，会被 desktop_native_spec 的校验拒掉）
    spec = execspec.native_spec(
        str(proj / "f.py"), interpreter=py, cwd=str(proj), project_root=str(proj)
    )
    assert spec.env is None
    assert (
        execspec.desktop_native_spec(
            str(proj / "f.py"), interpreter=py, cwd=str(proj), project_root=str(proj)
        ).env
        is None
    )


# =========================================================================== 修复工具
def _ctx(box, cards, answer="yes", **kw):  # noqa: F811
    def ask(card):
        cards.append(card)
        return {"answer": answer}

    return make_ctx(box, ask=ask, **kw)


def test_tool_is_registered_in_the_fix_stage_with_the_tavotto_tier():
    from tavotto.engine.fixtools import STAGE_OF_TOOL

    tool = REGISTRY["set_run_environment"]
    assert tool.tier == "tavotto" and tool.waits_for_user
    assert STAGE_OF_TOOL["set_run_environment"] == "fix"


def test_approved_change_lists_every_value_snapshots_and_notifies(box, tmp_path):  # noqa: F811
    cards: list[dict] = []
    changed: list[int] = []
    (folder,) = _dirs(tmp_path, "t")
    ctx = _ctx(box, cards, on_run_environment_changed=lambda: changed.append(1))
    r = call(
        ctx,
        "set_run_environment",
        {"set": {"OMP_NUM_THREADS": "1", "MPLBACKEND": "Agg"}, "path_prepend": [folder]},
    )
    assert not r.is_error and r.mutated, r.content
    assert "snapshot: snap_" in r.content
    (card,) = cards
    assert card["kind"] == "approve" and card["tool"] == "set_run_environment"
    for line in ("OMP_NUM_THREADS=1", "MPLBACKEND=Agg", os.path.normpath(folder)):
        assert line in card["details"]
    assert card["note_pythonpath"] is False and "PYTHONPATH" not in card["details"]
    assert runenv.for_project(box.proj)["set"] == {"OMP_NUM_THREADS": "1", "MPLBACKEND": "Agg"}
    assert changed == [1] and ctx.changes_attempted == 1


def test_pythonpath_gets_its_own_note_on_the_card(box, tmp_path):  # noqa: F811
    cards: list[dict] = []
    ctx = _ctx(box, cards)
    r = call(ctx, "set_run_environment", {"set": {"PYTHONPATH": "/x"}})
    assert not r.is_error
    assert cards[0]["note_pythonpath"] is True
    assert "PYTHONPATH makes the scripts look in these folders" in cards[0]["details"]


def test_declined_or_unaskable_change_writes_nothing(box):  # noqa: F811
    cards: list[dict] = []
    changed: list[int] = []
    ctx = _ctx(box, cards, answer="no", on_run_environment_changed=lambda: changed.append(1))
    r = call(ctx, "set_run_environment", {"set": {"A": "1"}})
    assert r.is_error and r.code == "needs_approval"
    assert runenv.is_empty(runenv.for_project(box.proj)) and changed == []
    assert not (box.data / "cache" / "fix_snapshots").exists()  # 没批准就没快照
    assert ctx.changes_attempted == 0
    no_ui = make_ctx(box)
    assert call(no_ui, "set_run_environment", {"set": {"A": "1"}}).code == "needs_approval"
    assert runenv.is_empty(runenv.for_project(box.proj))


@pytest.mark.parametrize(
    "args,code",
    [
        ({"set": {"PYTHONHOME": "/x"}}, "run_env_denied_key"),
        ({"set": {"LD_PRELOAD": "/x"}}, "run_env_denied_key"),
        ({"set": {"DYLD_INSERT_LIBRARIES": "/x"}}, "run_env_denied_key"),
        ({"set": {"TAVOTTO_X": "1"}}, "run_env_denied_key"),
        ({"set": {"PATH": "/x"}}, "run_env_denied_key"),
        ({"set": {"MY_API_KEY": "x"}}, "run_env_credential_key"),
        ({"path_prepend": ["/definitely/not/here"]}, "run_env_bad_dir"),
        ({"dll_dirs": ["relative"]}, "run_env_bad_dir"),
        ({"set": {"A": "x\ny"}}, "run_env_bad_value"),
        ({}, "bad_arguments"),
        ({"clear": True, "set": {"A": "1"}}, "bad_arguments"),
        ({"clear": "yes"}, "bad_arguments"),
    ],
)
def test_refused_arguments_never_ask_write_or_count_as_an_attempt(box, args, code):  # noqa: F811
    cards: list[dict] = []
    ctx = _ctx(box, cards)
    r = call(ctx, "set_run_environment", args)
    assert r.is_error and r.code == code
    assert cards == [] and runenv.is_empty(runenv.for_project(box.proj))
    assert ctx.changes_attempted == 0  # 动手之前的拒绝，什么都没试


def test_unchanged_request_is_a_no_op_and_fields_replace_individually(box, tmp_path):  # noqa: F811
    cards: list[dict] = []
    (folder,) = _dirs(tmp_path, "t")
    ctx = _ctx(box, cards)
    call(ctx, "set_run_environment", {"set": {"A": "1"}, "path_prepend": [folder]})
    again = call(ctx, "set_run_environment", {"set": {"A": "1"}})
    assert again.summary == "no change" and len(cards) == 1
    call(ctx, "set_run_environment", {"set": {"B": "2"}})
    cfg = runenv.for_project(box.proj)
    assert cfg["set"] == {"B": "2"} and cfg["path_prepend"] == [
        os.path.normpath(folder)
    ]  # 没给的字段不动
    call(ctx, "set_run_environment", {"clear": True})
    assert runenv.is_empty(runenv.for_project(box.proj))
    assert engine_config.project_settings(str(box.proj)).get(runenv.SETTINGS_KEY) is None


def test_rollback_restores_the_previous_settings_and_notifies(box, tmp_path):  # noqa: F811
    cards: list[dict] = []
    changed: list[int] = []
    ctx = _ctx(box, cards, on_run_environment_changed=lambda: changed.append(1))
    first = call(ctx, "set_run_environment", {"set": {"A": "1"}})
    second = call(ctx, "set_run_environment", {"set": {"A": "2", "B": "3"}})
    snap2 = second.content.split("snapshot: ", 1)[1].split()[0]
    snap1 = first.content.split("snapshot: ", 1)[1].split()[0]
    changed.clear()
    assert not call(ctx, "rollback", {"snapshot": snap2}).is_error
    assert runenv.for_project(box.proj)["set"] == {"A": "1"} and changed == [1]
    assert not call(ctx, "rollback", {"snapshot": snap1}).is_error
    assert runenv.is_empty(runenv.for_project(box.proj))  # 原来没设：回滚 = 清掉这个键
    assert engine_config.project_settings(str(box.proj)).get(runenv.SETTINGS_KEY) is None
    assert changed == [1, 1]


def test_audit_never_records_the_values(box, tmp_path):  # noqa: F811
    from tavotto.engine.fixtools import AuditLog

    cards: list[dict] = []
    audit = AuditLog(box.data / "ai" / "fix_audit.jsonl")
    ctx = _ctx(box, cards)
    run_tool(
        REGISTRY["set_run_environment"],
        ctx,
        {"set": {"SECRETLIKE_VALUE_NAME": "hunter2-xyz"}},
        audit,
    )
    text = (box.data / "ai" / "fix_audit.jsonl").read_text(encoding="utf-8")
    assert (
        "hunter2-xyz" not in text
        and json.loads(text.splitlines()[0])["tool"] == "set_run_environment"
    )


# =========================================================================== workerd 让位
def test_workerd_yields_to_the_python_pool_when_the_project_has_a_run_environment(
    monkeypatch, tmp_path
):
    """workerd 的 spawn 规格没有它的位置：不让位就是**静默不生效**。没设时照常接。"""
    from test_workerd_pool import _FakeClient

    monkeypatch.setattr(
        engine_pool, "select_worker_python", lambda: ("/usr/bin/python3", engine_pool.SOURCE_SYSTEM)
    )
    engine_pool.WorkerdWorker(
        "fig.py", str(tmp_path), "main", client=_FakeClient([])
    )  # 没设：能构造
    runenv.write(tmp_path, {"set": {"A": "1"}, "path_prepend": [], "dll_dirs": []})
    with pytest.raises(engine_pool.WorkerdUnavailable):
        engine_pool.WorkerdWorker("fig.py", str(tmp_path), "main", client=_FakeClient([]))


def test_the_tool_schema_takes_set_as_name_value_pairs_every_provider_can_carry():
    """`set` 不用「值为对象的 additionalProperties」：各家 wire 的 strict / 兼容层对它的支持不一，数组 + 固定属性处处能带。"""
    schema = REGISTRY["set_run_environment"].schema
    set_schema = schema["properties"]["set"]
    assert set_schema["type"] == "array"
    assert set_schema["items"]["required"] == ["name", "value"]

    def walk(node):
        if isinstance(node, dict):
            assert node.get("additionalProperties", False) is False
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)


def test_pairs_are_accepted_and_duplicates_or_malformed_items_are_refused(box):  # noqa: F811
    cards: list[dict] = []
    ctx = _ctx(box, cards)
    ok = call(ctx, "set_run_environment", {"set": [{"name": "OMP_NUM_THREADS", "value": "2"}]})
    assert not ok.is_error and runenv.for_project(box.proj)["set"] == {"OMP_NUM_THREADS": "2"}
    cards.clear()
    for bad, code in (
        ([{"name": "A", "value": "1"}, {"name": "A", "value": "2"}], "run_env_bad_key"),
        ([{"name": "A"}], "bad_arguments"),
        ([{"name": ["x"], "value": "1"}], "bad_arguments"),
        (["A=1"], "bad_arguments"),
    ):
        r = call(ctx, "set_run_environment", {"set": bad})
        assert r.is_error and r.code == code, (bad, r.content)
    assert cards == [] and runenv.for_project(box.proj)["set"] == {"OMP_NUM_THREADS": "2"}


@pytest.mark.parametrize(
    "key",
    ["TOKENIZERS_PARALLELISM", "MAX_TOKENS", "NUMEXPR_MAX_THREADS", "OMP_NUM_THREADS", "HF_HOME"],
)
def test_common_non_credential_names_are_not_refused_and_scrub_keeps_them(key):
    from tavotto.engine.fixtools import readscope

    assert runenv.clean(set_vars={key: "false"})["set"] == {key: "false"}
    assert readscope.scrub(f"{key}=false") == f"{key}=false"
    assert readscope.is_credential_name("HF_TOKENS_SECRET") is True  # 豁免只认整键
