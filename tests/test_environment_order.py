"""同一服务内两次明确选择并发：先开始的探测不能覆盖后保存的解释器。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from tavotto import app
from tavotto.engine import config, deprepair, envadvice, pool, projectenv


@pytest.fixture
def choices(tmp_path, monkeypatch):
    monkeypatch.delenv("TAVOTTO_WORKER_PYTHON", raising=False)
    monkeypatch.setenv("TAVOTTO_ENV_ADOPTION", "confirm")
    root = tmp_path / "project"
    root.mkdir()
    paths = [tmp_path / name / "python" for name in ("a", "b")]
    for path in paths:
        path.parent.mkdir()
        path.touch()
    monkeypatch.setitem(app.app.config, "TESTING", True)
    client = app.app.test_client()
    opened = client.post("/api/projects/open", json={"path": str(root)})
    assert opened.status_code == 200, opened.get_json()
    pj = opened.get_json()["id"]

    # 用真实的 Flask、安装互斥、解释器选择和配置文件。只替换探测、枚举和返回后的只读报告。
    monkeypatch.setattr(app, "_project_environment_state", lambda **kwargs: {"open": True})
    monkeypatch.setattr(
        app.engine_bootstrap, "status_with_resolution", lambda: ({"ok": True}, None)
    )
    monkeypatch.setattr(envadvice, "candidate_python", lambda root, script, key: key)
    monkeypatch.setattr(deprepair, "user_environment_python", lambda *_: str(paths[0]))
    resets = []
    monkeypatch.setattr(pool, "reset_worker_python", lambda: resets.append("reset"))
    monkeypatch.setattr(pool, "shutdown_all", lambda *args, **kwargs: resets.append("close"))

    def write(kind, index):
        target = str(paths[index])
        body = {"scope": "project", "python": target}
        if kind == "global":
            body = {"python": target}
        elif kind == "clear":
            body = {"python": None}
        elif kind == "default":
            body["python"] = None
        elif kind == "candidate":
            body = {
                "scope": "project",
                "candidate": target,
                "expected_generation": projectenv.environment_generation(target),
            }
        elif kind == "repair":
            body = {"scope": "project", "user_environment": "user", "script": "plot.py"}
        return app.app.test_client().patch(
            "/api/engine/environment", json=body, query_string={"pj": pj}
        )

    try:
        yield root, paths, resets, write
    finally:
        app.reset_projects()


@pytest.mark.parametrize(
    "old,new",
    [
        ("global", "global"),
        ("global", "clear"),
        ("manual", "manual"),
        ("manual", "candidate"),
        ("manual", "default"),
        ("candidate", "manual"),
        ("candidate", "default"),
        ("repair", "default"),
        ("candidate", "global"),
        ("manual", "global"),
    ],
)
def test_a_late_probe_cannot_replace_a_new_choice(choices, old, new, monkeypatch):
    root, paths, resets, write = choices
    entered, release = Event(), Event()

    def probe(python, module=None):
        if python == str(paths[0]):
            entered.set()
            assert release.wait(15)
        return {"ok": True, "python": python, "satisfies": True}

    monkeypatch.setattr(projectenv, "probe_environment", probe)
    monkeypatch.setattr(deprepair, "recheck_user_environment", lambda *_: probe(str(paths[0])))
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(write, old, 0)
        try:
            assert entered.wait(10)
            changed = write(new, 1)
            assert changed.status_code == 200, changed.get_json()
            persisted = config.config_path().read_bytes()
            side_effects = resets.copy()
        finally:
            release.set()
        late = pending.result(timeout=10)
    assert config.config_path().read_bytes() == persisted
    assert resets == side_effects
    assert late.status_code == 409, late.get_json()
    assert late.get_json()["code"] == (
        "environment_locked"
        if old != "global" and new == "global"
        else "environment_selection_changed"
    )
    if new in ("global", "clear"):
        assert config.worker_python() == (str(paths[1]) if new == "global" else None)
        assert projectenv.remembered_record(root) is None
    elif new == "default":
        assert projectenv.remembered_record(root)["mode"] == projectenv.MODE_DEFAULT_CHAIN
    else:
        assert projectenv.remembered(root) == str(paths[1])


def test_a_failed_global_save_reports_the_error_and_keeps_workers(choices, monkeypatch):
    _, paths, resets, write = choices
    config.set_worker_python(str(paths[0]))
    monkeypatch.setattr(projectenv, "probe_environment", lambda *_: {"ok": True})

    def full(_):
        raise OSError("no space")

    monkeypatch.setattr(config, "save", full)
    old = config.config_path().read_bytes()
    failed = write("global", 1)
    assert failed.status_code == 500
    assert failed.get_json()["code"] == "interpreter_save_failed"
    assert config.config_path().read_bytes() == old
    assert config.worker_python() == str(paths[0])
    assert resets == []


@pytest.mark.parametrize("kind", ["global", "manual", "candidate"])
def test_failed_later_selection_does_not_discard_a_good_probe(choices, kind, monkeypatch):
    root, paths, resets, write = choices

    def probe(python, module=None):
        if python == str(paths[1]):
            return {"ok": False, "code": projectenv.ERROR_UNUSABLE}
        failed = write(kind, 1)
        assert failed.status_code == 400, failed.get_json()
        assert resets == []
        return {"ok": True}

    monkeypatch.setattr(projectenv, "probe_environment", probe)
    success = write(kind, 0)
    assert success.status_code == 200, success.get_json()
    if kind == "global":
        assert config.worker_python() == str(paths[0])
    else:
        assert projectenv.remembered(root) == str(paths[0])


def test_selection_order_is_local_to_the_project_and_does_not_retain_closed_projects(tmp_path):
    import gc
    import weakref

    a = tmp_path / "a"
    b = tmp_path / "b"
    project_a = envadvice.ExplicitSelection(a, default=True)
    project_b = envadvice.ExplicitSelection(b, default=True)
    global_setting = envadvice.ExplicitSelection()
    newer = envadvice.ExplicitSelection(a, default=True)
    order = weakref.ref(newer._order)
    assert global_setting.commit(lambda: True)
    assert project_b.commit(lambda: True)
    assert project_a.commit(lambda: True)
    assert newer.commit(lambda: True)
    assert project_a._order is newer._order
    del project_a, newer
    gc.collect()
    assert order() is None
    assert projectenv._key(a) not in envadvice._selection_orders


def test_a_newer_failed_write_does_not_retire_earlier_writes(tmp_path):
    a = envadvice.ExplicitSelection(tmp_path, default=True)
    b = envadvice.ExplicitSelection(tmp_path, default=True)
    c = envadvice.ExplicitSelection(tmp_path, default=True)
    assert not c.commit(lambda: False)
    assert b.commit(lambda: True)
    with pytest.raises(envadvice.AdoptionRefused) as out:
        a.commit(lambda: pytest.fail("a superseded write ran"))
    assert out.value.code == envadvice.ERROR_SELECTION_CHANGED


@pytest.mark.parametrize("kind", ["global", "manual", "repair", "candidate"])
def test_a_rebuilt_interpreter_does_not_inherit_the_previous_health(choices, kind, monkeypatch):
    root, paths, resets, write = choices
    before = config.config_path().read_bytes()
    probed = []

    def rebuild(python, module=None):
        assert python == str(paths[0])
        original = projectenv.environment_generation(python)
        replacement = paths[0].with_suffix(".new")
        replacement.write_bytes(b"different interpreter")
        replacement.replace(paths[0])
        assert original != projectenv.environment_generation(python)
        probed.append(original)
        return {"ok": True, "python": python, "satisfies": True}

    monkeypatch.setattr(projectenv, "probe_environment", rebuild)
    monkeypatch.setattr(deprepair, "recheck_user_environment", lambda *_: rebuild(str(paths[0])))
    response = write(kind, 0)
    assert len(probed) == 1
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["code"] == "environment_changed"
    assert config.config_path().read_bytes() == before
    assert projectenv.remembered_record(root) is None
    assert resets == []


@pytest.mark.parametrize("kind", ["manual", "candidate", "repair"])
def test_a_path_replaced_at_persistence_never_gets_the_previous_consent(choices, kind, monkeypatch):
    """即使操作系统在最后一次核对之后又换了文件，授权也只属于实际体检过的那一代。"""
    root, paths, _, write = choices
    python = str(paths[0])
    generation = projectenv.environment_generation(python)
    remember = projectenv.remember

    def switchover(*args, **kwargs):
        paths[0].write_bytes(b"rebuilt during save")
        assert projectenv.environment_generation(python) != generation
        return remember(*args, **kwargs)

    monkeypatch.setattr(projectenv, "remember", switchover)
    monkeypatch.setattr(projectenv, "probe_environment", lambda *_: {"ok": True})
    monkeypatch.setattr(
        deprepair,
        "recheck_user_environment",
        lambda *_: {"ok": True, "python": python, "satisfies": True},
    )
    saved = write(kind, 0)
    assert saved.status_code == 200, saved.get_json()
    record = projectenv.remembered_record(root)
    assert record["generation"] == generation
    assert projectenv.generation_changed(record)
    with pytest.raises(pool.WorkerError) as exc:
        pool.resolve_worker_python(str(root))
    assert exc.value.code == pool.PROJECT_PYTHON_UNUSABLE_CODE
    assert exc.value.explicit["reason"] == "rebuilt"
