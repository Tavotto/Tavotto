"""`pool.py` 的控制面路由：找得到 workerd 就用它，否则原路走 Python 池。

这里不需要科学栈也不需要 cargo 产物——验的是**选路与规格构造**。真跑一遍
workerd 全链路的用例在 `test_worker_roundtrip.py` 末节（要 matplotlib + 二进制，
缺任一就整组跳过）。
"""

import subprocess
import sys

import pytest

from tavotto.engine import executionfact, patchspec, pool, runtime, workerd_client


@pytest.fixture(autouse=True)
def _isolated_pending_retirements(monkeypatch):
    """未确认的退役登记是进程级全局（`MAX_ALIVE` 条就拒绝一切冷启动）：用例之间不许漏到别的文件。"""
    monkeypatch.setattr(pool, "_pending_retirements", {})


def _command_payload(payload):
    """Check the request-bound observation token separately from command semantics."""
    payload = dict(payload)
    assert executionfact.valid_watch(payload.pop("execution_watch"))
    return payload


# ------------------------------ 选路 ------------------------------
def test_the_python_pool_is_the_default_when_workerd_is_absent(monkeypatch, tmp_path):
    """找不到二进制 = 一切照旧。加速件缺席绝不能让渲染整个不可用。"""
    (tmp_path / "fig.py").touch()
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: None)
    calls = []
    monkeypatch.setattr(pool, "EngineWorker", lambda *a: calls.append(a) or "python-pool")
    assert pool._new_worker("fig.py", str(tmp_path), "main") == "python-pool"
    assert calls == [("fig.py", str(tmp_path), "main")]


def test_workerd_is_used_when_the_binary_is_there(monkeypatch, tmp_path):
    (tmp_path / "fig.py").touch()
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: "/bin/true")
    monkeypatch.setattr(pool, "WorkerdWorker", lambda *a: "workerd")
    monkeypatch.setattr(pool, "EngineWorker", lambda *a: "python-pool")
    assert pool._new_worker("fig.py", str(tmp_path), "main") == "workerd"


def test_a_failing_workerd_falls_back_to_the_python_pool(monkeypatch, tmp_path, caplog):
    """workerd 建会话失败**必须回退**并留痕——用户的图比控制面重要得多。"""
    (tmp_path / "fig.py").touch()
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: "/bin/true")

    def boom(*_a):
        raise pool.WorkerdUnavailable("起不来")

    monkeypatch.setattr(pool, "WorkerdWorker", boom)
    monkeypatch.setattr(pool, "EngineWorker", lambda *a: "python-pool")
    with caplog.at_level("WARNING", logger="tavotto.engine"):
        assert pool._new_worker("fig.py", str(tmp_path), "main") == "python-pool"
    assert any("回退" in r.getMessage() for r in caplog.records)


def test_the_conftest_default_keeps_the_suite_on_the_python_path():
    """整套既有用例必须跑在参考实现上（conftest 里把开关钉成 0）。"""
    assert pool.workerd_path() is None


def test_control_plane_reports_both_the_choice_and_what_is_actually_running(monkeypatch, tmp_path):
    """`selected` 与 `sessions` 缺一不可。

    workerd 建会话失败会**静默**回退（`_new_worker()` 的 except 分支），只报
    「二进制在」就会把「打进去了但一直没用上」说成一切正常——功能全在、只是慢，
    是最难被发现的一类失灵。冒烟脚本与诊断包都按这两个字段判定。
    """
    # 这条断言的主语是「此刻池里活着的会话」，而前面跑过的用例（首开闭环、旧后端对照）
    # 会经 pool 起真实 worker，谁没收就漏到这里——2026-09-21 同一断言在三条不同分片上
    # 红了三次（#471 macOS 1 / #471 组 3.10-2 / #475 3.14-2），分片划分决定它落哪。
    # 「池是空的」这个前提要自己拥有：先清空再问，而不是指望上一个用例收干净。
    pool.shutdown_all(wait=True)
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: None)
    assert pool.control_plane() == {"selected": "python", "path": None, "sessions": []}

    monkeypatch.setattr(workerd_client, "find_workerd", lambda: "/opt/wd")
    wd, _ = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "s"}])
    monkeypatch.setattr(
        pool,
        "_workers",
        {
            ("d", "a.py"): wd,
            ("d", "b.py"): object(),  # 不是 WorkerdWorker = 这条已经回退到 Python 池
        },
    )
    assert pool.control_plane() == {
        "selected": "workerd",
        "path": "/opt/wd",
        "sessions": ["workerd", "python"],
    }


# ------------------------------ spawn 规格 ------------------------------
def _capture_engine_worker_argv(monkeypatch, tmp_path, source):
    """真去构造一个 EngineWorker，但把 Popen 换成录音机。"""
    box = {}

    class _Rec:
        def __init__(self, argv, **kw):
            box["argv"] = argv
            box["env"] = kw.get("env")
            self.pid = 1

        def poll(self):
            return None

    monkeypatch.setattr(pool.subprocess, "Popen", _Rec)
    monkeypatch.setattr(pool, "select_worker_python", lambda: ("/usr/bin/python3", source))
    w = pool.EngineWorker("fig.py", str(tmp_path), "draw")
    return w, box


@pytest.mark.no_project_copy
def test_the_spawn_spec_matches_what_the_python_pool_would_have_run(monkeypatch, tmp_path):
    """**同源性看护**：交给 workerd 的 argv 必须与 Python 池自己 Popen 的一致。

    两条路径各拼一次命令行的话，迟早有一条会漏掉 `--sandbox` 或 `--entry`——
    症状是「换个控制面就渲染不出来」，而错误信息在 worker 侧完全看不出原因。
    """
    w, box = _capture_engine_worker_argv(monkeypatch, tmp_path, pool.SOURCE_SYSTEM)
    spec = pool._spawn_spec(
        "fig.py",
        str(tmp_path),
        "draw",
        w.out_dir,
        w.sandbox,
        w.log_path,
        "/usr/bin/python3",
        pool.SOURCE_SYSTEM,
    )
    assert spec["argv"] == box["argv"]
    assert spec["env"] == {}  # 非内置 runtime 不注入任何 env
    assert spec["log_path"] == str(w.log_path)
    assert spec["handshake_timeout_ms"] == int(pool.HANDSHAKE_TIMEOUT * 1000)


@pytest.mark.no_project_copy
def test_the_bundled_runtime_still_gets_its_args_and_env(monkeypatch, tmp_path):
    """内置 runtime 的 `-B` 与改道的 MPLCONFIGDIR 是「不往安装目录写东西」
    那条纪律的实体，换控制面不许把它们丢掉。

    `PYTHONPYCACHEPREFIX` **刻意不在里面**（见 `runtime.child_env` 的
    docstring：它会把读也改道，预编译字节码就白发了）。"""
    w, box = _capture_engine_worker_argv(monkeypatch, tmp_path, pool.SOURCE_BUNDLED)
    spec = pool._spawn_spec(
        "fig.py",
        str(tmp_path),
        "draw",
        w.out_dir,
        w.sandbox,
        w.log_path,
        "/usr/bin/python3",
        pool.SOURCE_BUNDLED,
    )
    assert spec["argv"] == box["argv"]
    assert spec["argv"][1] == "-B"
    assert set(runtime.child_args()).issubset(spec["argv"])
    expected_env = {"MPLCONFIGDIR", "PYTHONNOUSERSITE"}
    if sys.platform.startswith("linux"):
        expected_env.add("FONTCONFIG_FILE")
    assert set(spec["env"]) == expected_env
    # env 只给增量：workerd 继承的本来就是 Flask 的环境
    assert "PATH" not in spec["env"]


def test_the_spec_hash_key_changes_with_entry_and_project(monkeypatch, tmp_path):
    """会话键 = spawn 规格：换 entry / 换项目就是另一条会话（argv 里都带着）。"""
    other = tmp_path / "other"
    other.mkdir()
    base = pool._spawn_spec(
        "fig.py",
        str(tmp_path),
        "main",
        tmp_path / "o",
        tmp_path / "s",
        tmp_path / "l",
        "py",
        pool.SOURCE_SYSTEM,
    )
    entry = pool._spawn_spec(
        "fig.py",
        str(tmp_path),
        "draw",
        tmp_path / "o",
        tmp_path / "s",
        tmp_path / "l",
        "py",
        pool.SOURCE_SYSTEM,
    )
    proj = pool._spawn_spec(
        "fig.py",
        str(other),
        "main",
        tmp_path / "o",
        tmp_path / "s",
        tmp_path / "l",
        "py",
        pool.SOURCE_SYSTEM,
    )
    assert base["argv"] != entry["argv"] != proj["argv"]
    assert base["argv"] != proj["argv"]


# ------------------------------ 错误映射 ------------------------------
def test_missing_dependency_still_wins_over_the_supervisor_code():
    """缺包对用户是完全不同的一件事（有可执行出口），优先于协议 code。

    这条体验在 Python 池里是 `EngineWorker._error_of` 保的；换控制面不许回退。
    """
    # 缺的是顶层 rdkit 时 CPython 报的就是顶层名（点分名 = 包内部坏了，QA ENV-05-B1）
    tb = "Traceback…\nModuleNotFoundError: No module named 'rdkit'\n"
    err = pool._worker_error("脚本执行失败", "script_error", tb)
    assert err.code == "missing_dependency"
    assert err.module == "rdkit"
    assert "rdkit" in str(err)


def test_ordinary_errors_keep_their_code_and_traceback():
    err = pool._worker_error("stem 不存在: nope", "unknown_stem", "tb", {"known": ["Fig1"]})
    assert err.code == "unknown_stem"
    assert err.traceback_text == "tb"
    assert err.extra["known"] == ["Fig1"]


def test_zero_captured_figures_get_their_own_code_and_the_script_output():
    """脚本跑完一张图都没有时，`unknown_stem` 等于把答案藏起来。

    真实来源（2026-09-06）：九个 ovito 脚本用 `os.path.exists("1/…")` 找数据，
    沙盒 cwd 下全部「未找到」→ 零张图 → 界面只说「stem 不存在」，而脚本自己
    那句「[ERROR] 文件未找到」就躺在 worker.log 里。
    """
    base = pool._worker_error("stem 不存在: nope", "unknown_stem", "", {"known": []})
    err = pool._explain_empty_capture(base, "run_all.py", [], "[INFO] 开始\n[ERROR] 文件未找到")
    assert err.code == pool.NO_FIGURES_CODE == "no_figures_captured"
    assert "run_all.py" in str(err) and "没有产生任何图" in str(err)
    assert err.traceback_text.endswith("[ERROR] 文件未找到")
    assert err.script_name == "run_all.py"
    # 什么都没打印是另一个 code：占位是界面文案，不塞进 traceback 区（英文界面
    # 里会漏出中文）
    silent = pool._explain_empty_capture(base, "x.py", [], "  \n")
    assert silent.code == pool.NO_FIGURES_SILENT_CODE == "no_figures_captured_silent"
    assert silent.traceback_text == ""


def test_log_tail_is_this_generation_only_and_decoded_as_utf8(tmp_path):
    """日志目录跨代复用、append 模式：尾部只取这一代之后的字节；按 UTF-8 解码。"""
    log = tmp_path / "worker.log"
    log.write_bytes("上一代: [ERROR] 旧的原因\n".encode("utf-8"))
    offset = pool._log_size(log, tmp_path)
    with log.open("ab") as f:
        f.write("这一代: 温度 25 µm\n".encode("utf-8") + b"\xff bad byte\n")
    tail = pool._log_tail_from(log, offset, root=tmp_path)
    assert "上一代" not in tail
    assert "温度 25 µm" in tail
    assert "bad byte" in tail  # 坏字节替换而不是抛
    assert pool._log_tail_from(log, 0, root=tmp_path).startswith("上一代")
    assert pool._log_tail_from(tmp_path / "missing.log", 0, root=tmp_path) == ""
    # 路径钉在根之内：根之外（默认根是 ENGINE_CACHE）一个字节都不读
    assert pool._log_tail_from(log, 0) == ""
    assert pool._log_size(log) == 0
    assert pool._log_tail_from(log, 0, root=tmp_path / "elsewhere") == ""


def test_a_plain_unknown_stem_is_left_alone():
    """有别的图、只是名字不对 → 仍是 `unknown_stem`；`known` 缺失也不动。"""
    for known in (["Fig1"], None):
        base = pool._worker_error("stem 不存在: nope", "unknown_stem", "tb", {"known": known})
        err = pool._explain_empty_capture(base, "x.py", known, "log")
        assert err is base and err.code == "unknown_stem"
    other = pool._worker_error("boom", "script_error", "tb", {"known": []})
    assert pool._explain_empty_capture(other, "x.py", [], "log") is other


def test_workerd_side_gives_the_same_answer_for_zero_figures(monkeypatch, tmp_path):
    """两条控制面在「脚本跑完没出图」上必须给同一个答案。"""
    # 上一代留下的尾巴：会话在构造时就打开（记偏移），所以要写在 `_worker()` 之前
    log = pool.ENGINE_CACHE / pool._cache_slug(pool._norm_dir(str(tmp_path)), "fig.py")
    log = log / "worker.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("[ERROR] 上一代的旧原因\n", encoding="utf-8")
    w, _ = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            {"ok": True, "stems": {}},
            workerd_client.WorkerdError(
                "stem 不存在: impact", code="unknown_stem", extra={"known": []}
            ),
        ],
    )
    assert w.log_path == log
    w.ensure_built()
    with w.log_path.open("a", encoding="utf-8") as f:
        f.write("[ERROR] 文件未找到!\n")
    with pytest.raises(pool.WorkerError) as e:
        w.override("impact", [])
    assert e.value.code == pool.NO_FIGURES_CODE
    assert "[ERROR] 文件未找到!" in e.value.traceback_text
    assert "上一代" not in e.value.traceback_text
    assert w.alive(), "这不是会话故障，不该标死"


class _FakeClient:
    """只实现 `WorkerdWorker` 用到的那一个方法。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def call(self, op, **kw):
        self.calls.append((op, kw))
        action = self.script.pop(0) if self.script else {"ok": True}
        if isinstance(action, Exception):
            raise action
        return action


def _worker(monkeypatch, tmp_path, script):
    monkeypatch.setattr(
        pool, "select_worker_python", lambda: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    client = _FakeClient(script)
    return pool.WorkerdWorker("fig.py", str(tmp_path), "main", client=client), client


def test_a_request_on_a_session_the_pool_took_back_sends_nothing(monkeypatch, tmp_path):
    """池在调用方取到会话之后把它收了（撤销受管安装 / LRU 淘汰立 `_evicted`）：迟到的请求一个字节不发，
    带 `extra["evicted"]`，调用方换会话重来是安全的——与 EngineWorker 拿到锁后的那道检查同义。"""
    w, client = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "s-1"}])
    w._evicted = True
    with pytest.raises(pool.WorkerError) as e:
        w.ensure_built()
    assert e.value.extra == {"evicted": True}
    assert [op for op, _ in client.calls if op != "open_session"] == []
    assert w._holds == 0


def test_fatal_codes_mark_the_session_dead_so_get_rebuilds(monkeypatch, tmp_path):
    """超时 / 崩溃 / 协议错乱之后 `alive()` 必须回 False。

    与 Python 池同一条纪律：状态未知的会话绝不复用，下一次 `get()` 原地重建。
    不标死的话上层会拿着一条已经被 workerd 杀掉的会话继续发请求。
    """
    for code in (
        "worker_timeout",
        "session_dead",
        "protocol_mismatch",
        "spawn_failed",
        "handshake_timeout",
        "workerd_dead",
    ):
        w, _ = _worker(
            monkeypatch,
            tmp_path,
            [
                {"ok": True, "session_id": "s-1"},
                workerd_client.WorkerdError("炸了", code=code, retryable=True),
            ],
        )
        assert w.alive()
        with pytest.raises(pool.WorkerError) as e:
            w.ensure_built()
        # 这一跳是 build：超时在这里换成 build 专用码（ADR 0050——build 走静默
        # 看门狗，判据与下一步都和热态超时不同），其余码原样透传。两者都必须
        # 让会话判死。
        want = pool.BUILD_TIMEOUT_CODE if code == "worker_timeout" else code
        assert e.value.code == want
        assert not w.alive(), f"{code} 之后会话必须被标死"


def test_transient_codes_do_not_kill_the_session(monkeypatch, tmp_path):
    """被顶替 / 被取消 / 队列满都是**正常的调度结果**，不是会话故障。"""
    for code in ("queue_superseded", "cancelled", "queue_full", "unknown_stem"):
        w, _ = _worker(
            monkeypatch,
            tmp_path,
            [
                {"ok": True, "session_id": "s-1"},
                workerd_client.WorkerdError("这条没跑", code=code),
            ],
        )
        with pytest.raises(pool.WorkerError):
            w.ensure_built()
        assert w.alive(), f"{code} 不该把会话标死"


def test_an_expired_session_is_reopened_once_and_the_call_retried(monkeypatch, tmp_path):
    """workerd 重启过 → session_id 作废。对上层来说这只该是一次稍慢的渲染。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            workerd_client.WorkerdError("会话不存在", code="unknown_session"),
            {"ok": True, "session_id": "s-2"},
            {"ok": True, "stems": {"Fig1": {}}},
        ],
    )
    assert w.ensure_built()["stems"] == {"Fig1": {}}
    assert [op for op, _ in client.calls] == ["open_session", "build", "open_session", "build"]
    assert w._session_id == "s-2"


def test_a_session_we_force_closed_is_not_transparently_reopened(monkeypatch, tmp_path):
    """取消 = `force_kill()` 关掉会话；在飞的 build 先于关闭回应收到 unknown_session。那不是 workerd 重启——
    不许重开（重开 = 把刚取消的脚本再跑一遍，会话永远停在 running；Windows 打包产物 e2e 实测）。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            workerd_client.WorkerdError("会话不存在", code="unknown_session"),
            {"ok": True, "session_id": "s-2"},
            {"ok": True, "stems": {"Fig1": {}}},
        ],
    )
    w._force_closing = True  # force_kill() 在发 close_session 之前落下
    with pytest.raises(pool.WorkerError):
        w.ensure_built()
    assert [op for op, _ in client.calls] == ["open_session", "build"]


def test_cancelling_while_an_expired_session_is_reopening_never_resends(monkeypatch, tmp_path):
    """重开进行中收到取消：`force_kill()` 只看得见旧的 session_id。新会话开好后必须当场关掉，
    请求不许再发——否则刚取消的脚本又跑起来。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            workerd_client.WorkerdError("会话不存在", code="unknown_session"),
        ],
    )
    original = client.call

    def call(op, **kw):
        if op == "open_session":
            client.calls.append((op, kw))
            assert w.force_kill()  # 取消落在重开窗口里
            return {"ok": True, "session_id": "s-2"}
        if op == "close_session":
            client.calls.append((op, kw))
            return {"ok": True, "closed": True}
        return original(op, **kw)

    client.call = call
    with pytest.raises(pool.WorkerError):
        w.ensure_built()
    assert [(op, kw.get("session_id")) for op, kw in client.calls[1:]] == [
        ("build", "s-1"),
        ("open_session", None),
        ("close_session", "s-1"),
        ("close_session", "s-2"),
    ]
    assert not w.alive()


def test_the_timeout_tier_travels_with_each_request(monkeypatch, tmp_path):
    """超时档位是 Flask 的策略：BUILD / REQUEST / EXPORT 各走各的，
    workerd 只负责按请求里带的那个执行。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            {"ok": True, "stems": {}},
            {"ok": True, "manifest": {}, "warnings": []},
            {"ok": True, "path": "/tmp/x.pdf", "warnings": []},
        ],
    )
    w.ensure_built()
    w.override("Fig1", [])
    w.export("Fig1", [], "/tmp/x.pdf")
    tiers = {op: kw["timeout"] for op, kw in client.calls if op != "open_session"}
    assert tiers == {
        # build 传的是兜底上限；真正判死的是静默看门狗（ADR 0050）
        "build": pool.BUILD_HARD_TIMEOUT,
        "render": pool.REQUEST_TIMEOUT,
        "export": pool.EXPORT_TIMEOUT,
    }


def test_the_pool_method_names_map_to_the_v1_command_names(monkeypatch, tmp_path):
    """池方法叫 override（app.py 一路这么叫），线上命令叫 render——
    映射只有一处，别在 workerd 那边再定义一次。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            {"ok": True, "stems": {}},
            {"ok": True, "manifest": {}, "warnings": []},
            {"ok": True, "path": "/tmp/a.png"},
            {"ok": True, "path": "/tmp/b.png"},
        ],
    )
    w.ensure_built()
    w.override("Fig1", [{"gid": "g", "prop": "text", "value": "x"}])
    w.render_png("Fig1", 800)
    w.preview_png("Fig1", [], 400, "hist3")
    ops = [op for op, _ in client.calls]
    assert ops == ["open_session", "build", "render", "render_png", "preview_png"]
    payloads = {op: kw["payload"] for op, kw in client.calls}
    assert _command_payload(payloads["render_png"]) == {"width": 800}
    assert _command_payload(payloads["preview_png"]) == {
        "patches": [],
        "width": 400,
        "tag": "hist3",
    }
    assert w.rev == 1  # render 之后前端缓存穿透用的版本 +1


@pytest.mark.parametrize("edited", [False, True])
def test_png_snapshot_preserves_the_edit_ledger(monkeypatch, tmp_path, edited):
    replies = [{"ok": True, "session_id": "s-1"}, {"ok": True, "stems": {}}]
    if edited:
        replies += [{"ok": True, "manifest": {}, "warnings": []}] * 2
    replies += [{"ok": True, "png": "cG5n", "manifest": {"elements": []}}]
    w, client = _worker(monkeypatch, tmp_path, replies)
    if edited:
        w.override("Fig1", [{"gid": "title", "prop": "text", "value": "first"}])
        w.override("Fig2", [{"gid": "title", "prop": "text", "value": "second"}])
    before = w.rev, dict(w.last_patch_hash_by_stem)
    result = w.preview_png_snapshot("Fig1", [], 800)
    assert [op for op, _ in client.calls] == ["open_session", "build"] + (
        ["render", "render"] if edited else []
    ) + ["preview_png"]
    assert w.built
    assert (w.rev, w.last_patch_hash_by_stem) == before
    assert result["png"] == "cG5n" and result["manifest"] == {"elements": []}
    assert _command_payload(client.calls[-1][1]["payload"]) == {
        "patches": [],
        "width": 800,
        "with_manifest": True,
    }


def test_the_cache_layout_is_identical_to_the_python_pool(monkeypatch, tmp_path):
    """两条控制面共用同一套会话目录：`prune_engine_cache` 按 base 豁免正在用的
    会话，落点不一致的话清理会把正在写的 out/sandbox 删掉。"""
    monkeypatch.setattr(
        pool.subprocess,
        "Popen",
        lambda *a, **k: type("P", (), {"pid": 1, "poll": lambda s: None})(),
    )
    monkeypatch.setattr(
        pool, "select_worker_python", lambda: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    a = pool.EngineWorker("fig.py", str(tmp_path), "main")
    b, _ = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "s-1"}])
    assert (b.base, b.out_dir, b.sandbox, b.log_path) == (a.base, a.out_dir, a.sandbox, a.log_path)


def test_generation_still_increments_per_pool_key(monkeypatch, tmp_path):
    """`generation` 是**池的账本**（这个池键重建过几次），两条路径同源。"""
    w1, _ = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "s-1"}])
    w2, _ = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "s-2"}])
    assert w2.generation == w1.generation + 1


def test_a_hash_mismatch_is_logged_but_the_result_is_used(monkeypatch, tmp_path, caplog):
    """两侧规范化分叉只是警告：worker 照常执行了，用户什么都不该损失。"""
    w, _ = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            {"ok": True, "stems": {}},
            {
                "ok": True,
                "manifest": {"elements": []},
                "warnings": [],
                "hash_mismatch": True,
                "canonical_patch_hash": "sha256:aaa",
                "worker_patch_hash": "sha256:bbb",
            },
        ],
    )
    with caplog.at_level("WARNING", logger="tavotto.engine"):
        resp = w.override("Fig1", [{"gid": "g", "prop": "text", "value": "x"}])
    assert resp["manifest"] == {"elements": []}
    assert any("哈希不一致" in r.getMessage() for r in caplog.records)


def test_shutdown_and_force_kill_map_to_close_session(monkeypatch, tmp_path):
    """`shutdown_all(wait=True)` 的兜底硬杀在 workerd 侧是 force close——
    优雅关停要等在飞的活跑完，而死循环脚本正是等不到的那一类。"""
    w, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "s-1"},
            {"ok": True, "closed": True},
        ],
    )
    w.force_kill()
    op, kw = client.calls[-1]
    assert op == "close_session"
    assert kw["payload"] == {"force": True}
    assert not w.alive()


def test_subprocess_is_still_imported_for_the_python_path():
    """回退路径一行都没删——冒烟一下它还在。"""
    assert pool.subprocess is subprocess
    assert hasattr(pool.EngineWorker, "request")
    assert hasattr(pool.EngineWorker, "_readline")


def test_a_failed_open_claims_and_closes_the_ghost_session(monkeypatch, tmp_path):
    """open 失败时也要认领响应里的 session_id，并把那条会话关掉。

    workerd 在 `open_session` 的**那一刻**就把会话记进了 sessions / by_hash，
    握手或 spawn 失败时那条记录不会自己消失。失败响应里的 `session_id`
    （workerd 的 `.with_session()` 成功失败两条路都附）是唯一的线索——
    以前 `_call_on` 只拆 `resp["error"]`，把它丢了，于是那条会话谁也够不着：
    refs 停在 1，只能等超出 max_sessions 时被淘汰，而被挤掉的往往是**真正
    在用**的那条。
    """
    calls: list[dict] = []

    class FakeClient:
        def call(self, op, *, session_id=None, stem=None, payload=None, timeout=None, slack=None):
            calls.append({"op": op, "session_id": session_id, "payload": payload})
            if op == "open_session":
                raise workerd_client.WorkerdError(
                    "握手超时", code="handshake_timeout", retryable=True, session_id="s-7"
                )
            return {"ok": True}

    monkeypatch.setattr(
        pool, "select_worker_python", lambda *a, **k: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    with pytest.raises(pool.WorkerError):
        pool.WorkerdWorker(
            "fig.py", str(tmp_path), "main", client=FakeClient(), base_dir=tmp_path / "b"
        )

    assert [c["op"] for c in calls] == ["open_session", "close_session"]
    assert calls[1]["session_id"] == "s-7"
    assert calls[1]["payload"] == {"force": True}


def test_cleanup_failure_never_hides_the_real_open_error(monkeypatch, tmp_path):
    """清理动作自己失败了，抛给调用方的仍必须是**真正的**失败原因。"""

    class FakeClient:
        def call(self, op, *, session_id=None, stem=None, payload=None, timeout=None, slack=None):
            if op == "open_session":
                raise workerd_client.WorkerdError("起不来", code="spawn_failed", session_id="s-9")
            raise workerd_client.WorkerdError("workerd 也没了", code="workerd_unavailable")

    monkeypatch.setattr(
        pool, "select_worker_python", lambda *a, **k: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    with pytest.raises(pool.WorkerError) as exc:
        pool.WorkerdWorker(
            "fig.py", str(tmp_path), "main", client=FakeClient(), base_dir=tmp_path / "b"
        )
    assert exc.value.code == "spawn_failed"


def test_recorded_stem_hash_survives_a_transparent_session_reopen():
    """账本里有记录就以它为准，**不再看 `built`**。

    workerd 那条路的透明重开（`_call` 撞上 unknown_session → `_open()` → 重试）
    会把包装对象的 `built` 置回 False，即便重试的那次 render 成功了、这个 stem
    的哈希也已经记下。拿 `built` 当前置条件的话，那次成功的热态会被当成「没有
    基准」，写回于是悄悄降级成 `fresh_only`，跳过热态与重放的分歧比对——而那
    正是这道校验存在的全部意义。
    """

    class W:
        built = False  # 重开之后就是这个样子
        last_patch_hash = "sha256:whatever"
        last_patch_hash_by_stem = {"Fig2_yield": "sha256:aaa"}

    w = W()
    assert pool.stem_patch_hash(w, "Fig2_yield") == "sha256:aaa"
    # 账本里没有这个 stem 时才轮到 built 说话
    assert pool.stem_patch_hash(w, "Fig2_correlation") == ""
    W.built = True
    assert pool.stem_patch_hash(w, "Fig2_correlation") == patchspec.patch_hash([])


def test_explicit_invalidation_fences_acquisition_until_workerd_force_close(monkeypatch, tmp_path):
    worker, client = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "old"}])
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    closed = []

    def close(op, **kw):
        assert op == "close_session" and kw["session_id"] == "old"
        assert kw["payload"] == {"force": True}
        acquired = pool._lock.acquire(blocking=False)
        if acquired:
            pool._lock.release()
        assert not acquired, "replacement acquisition must wait for supervisor retirement"
        closed.append(op)
        return {"ok": True, "closed": True}

    monkeypatch.setattr(client, "call", close)
    pool.invalidate("fig.py", str(tmp_path), force=True)
    assert closed == ["close_session"]
    assert key not in pool._workers
    assert not worker.alive()


def test_explicit_invalidation_refuses_an_unconfirmed_supervisor_close(monkeypatch, tmp_path):
    monkeypatch.setattr(pool, "_pending_retirements", {})
    worker, _client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "old"},
            workerd_client.WorkerdError("timeout", code="worker_timeout"),
        ],
    )
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    with pytest.raises(pool.WorkerError) as caught:
        pool.invalidate("fig.py", str(tmp_path), force=True)
    assert caught.value.code == "session_dead"
    assert pool._workers[key] is worker  # Retry must still be able to retire the old session.
    assert pool._pending_retirements[key] == [worker]
    assert pool.is_fenced(worker)


def _unconfirmed_close():
    return workerd_client.WorkerdError("timeout", code="worker_timeout")


def test_force_cancel_does_not_report_success_when_workerd_close_is_unconfirmed(
    monkeypatch, tmp_path
):
    """#875：close_session 超时 / 出错 → `force_kill()` 回 False；`force_cancel` 不许照报「已杀」。

    它回 False，调用方（试运行取消 / 准备取消）才会走各自的兜底硬杀；同时这条会话仍留在池里被围栏，
    不能当作「已移出池 = 已停止」。"""
    worker, _client = _worker(
        monkeypatch, tmp_path, [{"ok": True, "session_id": "old"}, _unconfirmed_close()]
    )
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    assert pool.force_cancel("fig.py", str(tmp_path), expected_worker=worker) is False
    assert pool._workers.get(key) is worker
    assert pool.is_fenced(worker)


def test_force_cancel_reports_success_when_workerd_close_is_confirmed(monkeypatch, tmp_path):
    worker, _client = _worker(
        monkeypatch, tmp_path, [{"ok": True, "session_id": "old"}, {"ok": True, "closed": True}]
    )
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    assert pool.force_cancel("fig.py", str(tmp_path), expected_worker=worker) is True
    assert key not in pool._workers
    assert not pool.is_fenced(worker)


def _acquire_env(monkeypatch):
    """acquire 的外围依赖换成可控替身；`_new_worker` 记账。"""
    spawned = []

    class Fresh:
        entry = "main"
        python = "/usr/bin/python3"
        last_used = 0.0

        def alive(self):
            return True

        def shutdown(self):
            pass

    def new_worker(*a, **kw):
        spawned.append(a)
        worker = Fresh()
        worker.script_name = a[0]
        return worker

    monkeypatch.setattr(pool, "ENVIRONMENT_DECIDERS", [])
    monkeypatch.setattr(
        pool, "resolve_worker_python", lambda *a, **kw: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    monkeypatch.setattr(pool, "_refuse_if_mutating", lambda *a, **kw: None)
    monkeypatch.setattr(pool.launcher_mod, "prewarm", lambda *a, **kw: None)
    monkeypatch.setattr(pool, "_schedule_prune", lambda: None)
    monkeypatch.setattr(pool, "_new_worker", new_worker)
    return spawned


def test_acquire_does_not_replace_a_worker_fenced_by_an_unconfirmed_force_close(
    monkeypatch, tmp_path
):
    """#837：强制关闭未确认而保留的 worker 已被标 dead；acquire 不得把它当「已死」丢掉并按同一规格重开
    （close 其实没到达 workerd 时，open_session 会按 by_hash 复用旧会话和旧的已构建图）。
    再次关闭仍未确认 → 拒绝；确认之后才放行重开。"""
    worker, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "old"},
            _unconfirmed_close(),  # 取消时的强制关闭
            _unconfirmed_close(),  # acquire 里的重试仍未确认
            {"ok": True, "closed": True},  # 之后确认
        ],
    )
    spawned = _acquire_env(monkeypatch)
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    assert pool.force_cancel("fig.py", str(tmp_path), expected_worker=worker) is False

    with pytest.raises(pool.WorkerError) as caught:
        pool.acquire("fig.py", str(tmp_path), "main")
    assert caught.value.code == "session_dead"
    assert spawned == []
    assert pool._workers[key] is worker

    fresh, created = pool.acquire("fig.py", str(tmp_path), "main")
    assert created and len(spawned) == 1
    assert pool._workers[key] is fresh
    assert [op for op, _ in client.calls].count("close_session") == 3


def test_explicit_invalidation_retains_a_fenced_worker_that_acquire_refuses(monkeypatch, tmp_path):
    """#837 的原始路径：`invalidate(force=True)` 关闭未确认保留句柄，acquire 同样不得越过它。"""
    worker, _client = _worker(
        monkeypatch,
        tmp_path,
        [{"ok": True, "session_id": "old"}, _unconfirmed_close(), _unconfirmed_close()],
    )
    spawned = _acquire_env(monkeypatch)
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    with pytest.raises(pool.WorkerError):
        pool.invalidate("fig.py", str(tmp_path), force=True)
    with pytest.raises(pool.WorkerError):
        pool.acquire("fig.py", str(tmp_path), "main")
    assert spawned == []


def test_workerd_first_dispatch_releases_only_the_acquire_lease(monkeypatch, tmp_path):
    """The same 30s lease as EngineWorker must end under hold, before the RPC."""
    worker, client = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "hot"}])
    _acquire_env(monkeypatch)
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    monkeypatch.setattr(pool, "_new_worker", lambda *a, **kw: worker)
    assert pool.get("fig.py", str(tmp_path), "main") is worker
    assert pool._is_leased(worker)

    during = []

    def record(op, **kw):
        during.append((op, worker._lease_until, pool._is_leased(worker)))
        return {"ok": True}

    monkeypatch.setattr(client, "call", record)
    worker._call("render", 3, stem="plot")
    assert during == [("render", 0.0, True)]
    assert not pool._is_leased(worker)


def test_workerd_evicted_reference_never_reopens_a_script(monkeypatch, tmp_path):
    worker, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "retired"},
            workerd_client.WorkerdError("gone", code="unknown_session", retryable=True),
            {"ok": True, "session_id": "unexpected"},
        ],
    )
    worker._evicted = True
    with pytest.raises(pool.WorkerError) as err:
        worker._call("build", 3)
    assert err.value.code == "session_dead" and err.value.extra["evicted"]
    assert [op for op, _ in client.calls] == ["open_session"]


def test_lru_skips_a_busy_oldest_and_reclaims_the_next_idle_session(monkeypatch, tmp_path):
    """Do not accumulate an arbitrary number of idle sessions behind one long build."""
    _acquire_env(monkeypatch)
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "MAX_ALIVE", 2)
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)
    first, idle = [pool.get(f"plot{i}.py", str(tmp_path), "main") for i in range(2)]
    first.last_used, idle.last_used = 1.0, 2.0
    with pool.hold(first):
        fresh = pool.get("foreground.py", str(tmp_path), "main")
        assert set(pool._workers.values()) == {first, fresh}
        assert idle._evicted and pool.alive_count() == 2


def test_hot_neighbour_does_not_reclaim_user_sessions_when_capacity_drops(monkeypatch, tmp_path):
    _acquire_env(monkeypatch)
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "MAX_ALIVE", 2)
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)
    first, other = [pool.get(f"plot{i}.py", str(tmp_path), "main") for i in range(2)]
    first.last_used, other.last_used = 1.0, 2.0
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    with pool.acquire_purpose(pool.PURPOSE_NEIGHBOUR):
        assert pool.get("plot1.py", str(tmp_path), "main") is other
    assert set(pool._workers.values()) == {first, other}


def _force_cancel_blocked_on_close(monkeypatch, tmp_path, close_outcome):
    """另一线程里 force_cancel，close_session 阻塞在 Event 上；返回 (worker, key, spawned, release, thread, result)。"""
    import threading

    worker, client = _worker(monkeypatch, tmp_path, [{"ok": True, "session_id": "old"}])
    spawned = _acquire_env(monkeypatch)
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    entered, release, result = threading.Event(), threading.Event(), []

    def close(op, **kw):
        assert op == "close_session"
        entered.set()
        assert release.wait(10)
        if isinstance(close_outcome, Exception):
            raise close_outcome
        return close_outcome

    monkeypatch.setattr(client, "call", close)
    t = threading.Thread(
        target=lambda: result.append(
            pool.force_cancel("fig.py", str(tmp_path), expected_worker=worker)
        )
    )
    t.start()
    assert entered.wait(10)
    return worker, key, spawned, release, t, result, client


def test_acquire_during_an_unconfirmed_force_cancel_does_not_respawn_nor_drop_the_fence(
    monkeypatch, tmp_path
):
    """Codex #1177 r4310498006：force_kill 等待期间键不能是空的——并发 acquire 会按同一规格重开，
    之后放回的围栏句柄被静默丢掉。占位必须贯穿整个关闭尝试。"""
    worker, key, spawned, release, t, result, client = _force_cancel_blocked_on_close(
        monkeypatch, tmp_path, _unconfirmed_close()
    )
    assert pool._workers.get(key) is worker  # 占位仍在表里
    with pytest.raises(pool.WorkerError) as caught:
        pool.acquire("fig.py", str(tmp_path), "main")
    assert caught.value.code == "session_dead"
    assert spawned == []
    release.set()
    t.join(10)
    assert result == [False]
    assert pool._workers.get(key) is worker and pool.is_fenced(worker)
    assert not worker._closing

    # 之后重试关闭成功才放行重开
    monkeypatch.setattr(client, "call", lambda op, **kw: {"ok": True, "closed": True})
    fresh, created = pool.acquire("fig.py", str(tmp_path), "main")
    assert created and len(spawned) == 1
    assert pool._workers[key] is fresh


def test_acquire_during_a_confirmed_force_cancel_is_refused_then_starts_fresh(
    monkeypatch, tmp_path
):
    worker, key, spawned, release, t, result, _client = _force_cancel_blocked_on_close(
        monkeypatch, tmp_path, {"ok": True, "closed": True}
    )
    with pytest.raises(pool.WorkerError) as caught:
        pool.acquire("fig.py", str(tmp_path), "main")
    assert caught.value.code == "session_dead"
    assert spawned == []
    release.set()
    t.join(10)
    assert result == [True]
    assert key not in pool._workers
    assert not pool.is_fenced(worker)
    fresh, created = pool.acquire("fig.py", str(tmp_path), "main")
    assert created and len(spawned) == 1
    assert pool._workers[key] is fresh


def _retire_via_invalidate(figures_dir):
    pool.invalidate("fig.py", figures_dir)


def _retire_via_invalidate_project(figures_dir):
    pool.invalidate_project(figures_dir)


def _retire_via_shutdown_all_project(figures_dir):
    pool.shutdown_all(figures_dir)


def _retire_via_shutdown_workers_using(figures_dir):
    pool.shutdown_workers_using("/usr/bin/python3")


@pytest.mark.parametrize(
    "retire",
    [
        _retire_via_invalidate,
        _retire_via_invalidate_project,
        _retire_via_shutdown_all_project,
        _retire_via_shutdown_workers_using,
    ],
)
@pytest.mark.parametrize("close_outcome", [{"ok": True, "closed": True}, "unconfirmed"])
def test_removal_paths_keep_the_fence_placeholder_during_a_force_cancel(
    monkeypatch, tmp_path, retire, close_outcome
):
    """Codex #1177 r4310523510：除 acquire 外，作废 / 项目作废 / 项目关闭 / 装包收会话也会摘表——
    摘掉关闭中的围栏占位，键变空，下一次 acquire 按同一规格重开。它们必须保留围栏占位。"""
    outcome = _unconfirmed_close() if close_outcome == "unconfirmed" else close_outcome
    worker, key, spawned, release, t, result, client = _force_cancel_blocked_on_close(
        monkeypatch, tmp_path, outcome
    )
    shutdowns = []
    monkeypatch.setattr(worker, "shutdown", lambda: shutdowns.append(1))
    retire(str(tmp_path))
    assert pool._workers.get(key) is worker  # 占位仍在
    with pytest.raises(pool.WorkerError) as caught:
        pool.acquire("fig.py", str(tmp_path), "main")
    assert caught.value.code == "session_dead"
    assert spawned == [] and shutdowns == []
    release.set()
    t.join(10)
    if close_outcome == "unconfirmed":
        assert result == [False]
        assert pool._workers.get(key) is worker and pool.is_fenced(worker)
        retire(str(tmp_path))  # 关闭失败后的围栏同样不被摘
        assert pool._workers.get(key) is worker

        def failing(op, **kw):
            raise _unconfirmed_close()

        monkeypatch.setattr(client, "call", failing)
        with pytest.raises(pool.WorkerError):
            pool.acquire("fig.py", str(tmp_path), "main")
        assert spawned == []
        monkeypatch.setattr(client, "call", lambda op, **kw: {"ok": True, "closed": True})
        fresh, created = pool.acquire("fig.py", str(tmp_path), "main")
        assert created and len(spawned) == 1 and pool._workers[key] is fresh
    else:
        assert result == [True] and key not in pool._workers


def test_lru_eviction_never_evicts_a_fence_placeholder(monkeypatch, tmp_path):
    worker, key, spawned, release, t, result, _client = _force_cancel_blocked_on_close(
        monkeypatch, tmp_path, _unconfirmed_close()
    )
    worker.last_used = 0.0  # 最久未用：LRU 的首选对象
    shutdowns = []
    monkeypatch.setattr(worker, "shutdown", lambda: shutdowns.append(1))

    class Other:
        entry = "main"
        python = "/usr/bin/python3"
        last_used = 1.0
        script_name = "other.py"

        def alive(self):
            return True

        def shutdown(self):
            pass

    for i in range(pool.max_alive()):
        pool._workers[pool._worker_key(str(tmp_path), f"o{i}.py")] = Other()
    monkeypatch.setattr(worker, "alive", lambda: True)  # 关闭进行中，尚未标死
    pool.acquire("new.py", str(tmp_path), "main")
    assert pool._workers.get(key) is worker and shutdowns == []
    release.set()
    t.join(10)


def test_force_cancel_input_does_not_detach_a_closing_worker(monkeypatch, tmp_path):
    from tavotto.engine.scriptinput import DIRNAME

    worker, key, spawned, release, t, result, _client = _force_cancel_blocked_on_close(
        monkeypatch, tmp_path, _unconfirmed_close()
    )
    assert pool.force_cancel_input(worker.out_dir / DIRNAME, str(tmp_path)) is False
    assert pool._workers.get(key) is worker
    release.set()
    t.join(10)


def test_force_cancel_input_keeps_an_already_fenced_worker_in_the_table(monkeypatch, tmp_path):
    """已围栏（上次关闭未确认）但没在关闭：force_cancel_input 仍 force_kill，但不摘表；acquire 仍走重试关闭。"""
    from tavotto.engine.scriptinput import DIRNAME

    worker, client = _worker(
        monkeypatch,
        tmp_path,
        [
            {"ok": True, "session_id": "old"},
            _unconfirmed_close(),
            _unconfirmed_close(),
            _unconfirmed_close(),
        ],
    )
    spawned = _acquire_env(monkeypatch)
    key = pool._worker_key(str(tmp_path), "fig.py")
    monkeypatch.setattr(pool, "_workers", {key: worker})
    assert pool.force_cancel("fig.py", str(tmp_path), expected_worker=worker) is False
    assert pool.is_fenced(worker) and not worker._closing

    assert pool.force_cancel_input(worker.out_dir / DIRNAME, str(tmp_path)) is True
    assert pool._workers.get(key) is worker and pool.is_fenced(worker)
    with pytest.raises(pool.WorkerError) as caught:
        pool.acquire("fig.py", str(tmp_path), "main")
    assert caught.value.code == "session_dead"
    assert spawned == []


@pytest.mark.parametrize(
    "key", ["PYTHONPATH", "MPLBACKEND", "TAVOTTO_WORKERD", "TAVOTTO_RUNTIME_DIR", "MATPLOTLIBRC"]
)
def test_startup_rejects_external_import_contexts(monkeypatch, tmp_path, key):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runtime, "is_frozen", lambda: True)
    monkeypatch.setattr("os.environ", {})
    assert runtime.can_preload_bundled()
    monkeypatch.setenv(key, "override")
    assert not runtime.can_preload_bundled()
    monkeypatch.delenv(key)
    (tmp_path / "matplotlibrc").touch()
    assert not runtime.can_preload_bundled()


@pytest.mark.parametrize(
    "skip", ["", "worker", "project", "gate", "capacity", "config", "rc", "missing"]
)
def test_startup_imports_never_resolve_user_environment_or_open_script(monkeypatch, tmp_path, skip):
    from types import SimpleNamespace

    calls = []
    client = SimpleNamespace(session_cap=0, preload=lambda *a, **k: calls.append((a, k)))
    python = str(tmp_path / "runtime" / "python")
    env = {"MPLCONFIGDIR": str(tmp_path)}
    monkeypatch.setattr(runtime, "can_preload_bundled", lambda: True)
    monkeypatch.setattr(runtime, "bundled_python", lambda: None if skip == "missing" else python)
    monkeypatch.setattr(pool, "worker_python_env", lambda: skip == "worker")
    monkeypatch.setattr(pool.config, "worker_python", lambda: skip == "config")
    monkeypatch.setattr(pool.projectenv, "remembered_record", lambda p: skip == "project")
    monkeypatch.setattr(pool, "_workdir_needs_confirmation", lambda *_: skip == "gate")
    monkeypatch.setattr(pool, "max_alive", lambda: 1 if skip == "capacity" else 2)
    monkeypatch.setattr(
        pool, "resolve_worker_python", lambda *a, **kw: pytest.fail("user interpreter probe")
    )
    monkeypatch.setattr(runtime, "child_env", lambda base: env)
    if skip == "rc":
        (tmp_path / "matplotlibrc").touch()
    pool._prepare_bundled_imports(client, str(tmp_path / "figures"), "private.py")
    if skip:
        assert not calls
        return
    (((argv, passed), kwargs),) = calls
    assert argv == [python, *runtime.worker_args(bundled=True), str(pool.WORKER_PY), "--wait-argv"]
    assert "-B" in argv and passed == env
    assert 0 < kwargs["ttl_ms"] < pool.HANDSHAKE_TIMEOUT * 1000
    assert client.session_cap == pool.workerd_session_cap()


@pytest.mark.parametrize(
    "mode", ["direct", "miss", "old", "external", "shadow", "overlay", "neighbour", "prewarm"]
)
def test_startup_handoff_requires_foreground_bundled_open(monkeypatch, tmp_path, mode):
    monkeypatch.setattr(pool._TRACE, "cur", {}, raising=False)
    client = _FakeClient([{"ok": True, "session_id": "s-1", "preloaded": mode == "direct"}])
    client.hello = {"capabilities": [] if mode == "old" else ["preload_once"]}
    source = pool.SOURCE_SYSTEM if mode == "external" else pool.SOURCE_BUNDLED
    monkeypatch.setattr(pool, "_resolve_for_worker", lambda *a: (sys.executable, source))
    kwargs = {}
    if mode == "shadow":
        kwargs["base_dir"] = tmp_path / "shadow"
    if mode == "overlay":
        kwargs["extra_env"] = {"TEST": "yes"}
    purpose = mode if mode in ("neighbour", "prewarm") else pool.PURPOSE_FOREGROUND
    with pool.acquire_purpose(purpose):
        pool.WorkerdWorker("fig.py", str(tmp_path), "main", client=client, **kwargs)
    ((op, request),) = client.calls
    assert op == "open_session"
    assert request["payload"].get("accept_preload", False) is (mode in ("direct", "miss"))
    assert ("preloaded_handshake_ms" in pool._TRACE.cur) is (mode == "direct")
    if mode == "direct":
        assert 0 <= pool._TRACE.cur["preloaded_handshake_ms"] <= pool._TRACE.cur["handshake_ms"]
