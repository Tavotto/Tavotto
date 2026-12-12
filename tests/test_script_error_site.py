"""`script_error` 的出错现场（`exception` / `line` / `excerpt`），失败卡与「复制修复说明」用（UX 3.1 第 3 条）。

三层一起钉：

* **worker**：`_script_site_fact` 认得出异常类型、用户脚本里的行号（`SyntaxError` 走自己的 `lineno`）、前后各 2 行代码；
  读取有界、认不出的键不带、敏感运行（argv 含口令）不带源码；
* **错误转换合同**：`pool.recovery_params` 只做形状关与封顶，三个出口（渲染端点 / 探测 / 准备会话）同一份；
* **隐私**：`excerpt` 是**用户源码**，只进本机界面——遥测白名单没有这个字段、诊断包与任务快照里一个字都没有
  （正面对照：本机报告里确实有，否则下面的「没有」什么也没证明）。
"""

# ruff: noqa: F811 — 夹具（client / fake_pool）从兄弟测试文件导入复用，参数名与导入名相同
from __future__ import annotations

import io
import json
import sys
import zipfile

import pytest

from tavotto.engine import pool, taskdiag, telemetry, worker
from test_preparation_api import (  # noqa: F401 — 夹具与替身复用
    _open,
    _project,
    client,
    fake_pool,
)
from test_preparation_session import (  # noqa: F401
    SESSIONS,
    _act,
    _action,
    _create,
    _settle,
    sessions,
)

#: 出错行 `plot(x, y)` 的邻行：traceback 只引出错那一行，所以哨兵放在**邻行**——
#: 它出现在哪个产物里，就只可能来自 `excerpt`
NEIGHBOUR = "PATIENT_COHORT_SENTINEL_9137"

SCRIPT = f'import math\nax = None\nlabel = "{NEIGHBOUR}"\nplot(x, y)\nname = "fig.pdf"\n# 尾部\n'


def _raised(source: str, tmp_path, name: str = "fig8_broken.py"):
    """在真实文件上执行一段会出错的脚本，回 `(异常, 脚本路径)`——与 worker 里 `exec` 用户脚本同一形状。"""
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    try:
        exec(compile(source, str(path), "exec"), {"__name__": "__main__"})
    except BaseException as exc:  # noqa: BLE001 — 就是要接住它
        return exc, path
    raise AssertionError("脚本应当出错")


# ---------------------------------------------------------------- worker：认现场


def test_a_name_error_gives_type_line_and_two_lines_either_side(tmp_path):
    exc, path = _raised(SCRIPT, tmp_path)
    site = worker._script_site_fact(exc, path, sensitive=False)["script_site"]
    assert site["exception"] == "NameError"
    assert site["line"] == 4
    assert [r["n"] for r in site["excerpt"]] == [2, 3, 4, 5, 6]
    assert site["excerpt"][2] == {"n": 4, "text": "plot(x, y)"}


def test_a_syntax_error_takes_its_line_from_the_exception_itself(tmp_path):
    """语法错误出在解析阶段，没有「脚本里的那一帧」；行号在 `exc.lineno`，且只认这份脚本。"""
    exc, path = _raised("x = 1\ndef f(:\n    pass\n", tmp_path)
    site = worker._script_site_fact(exc, path, sensitive=False)["script_site"]
    assert site["exception"] == "SyntaxError"
    assert site["line"] == 2
    assert site["excerpt"][1] == {"n": 2, "text": "def f(:"}
    # 同一个异常、换一份「脚本」：行号不是它的，不冒充
    other = tmp_path / "other.py"
    other.write_text("a = 1\n", encoding="utf-8")
    assert "line" not in worker._script_site_fact(exc, other, sensitive=False)["script_site"]


def test_an_error_raised_inside_a_library_gives_no_line_of_ours(tmp_path):
    """异常出在别的文件里、用户脚本不在回溯上（例如被 import 的模块）：不拿库里的行号冒充，类型照给。"""
    exc, _ = _raised("import json\njson.loads('{')\n", tmp_path)
    other = tmp_path / "unrelated.py"
    other.write_text("pass\n", encoding="utf-8")
    assert worker._script_site_fact(exc, other, sensitive=False) == {
        "script_site": {"exception": "JSONDecodeError"}
    }


def test_the_excerpt_is_bounded_and_never_raises(tmp_path):
    long_line = "y = '" + "z" * 5000 + "'\n"
    exc, path = _raised(long_line + "undefined_name\n", tmp_path)
    site = worker._script_site_fact(exc, path, sensitive=False)["script_site"]
    assert site["line"] == 2
    assert all(len(r["text"]) <= worker._SITE_LINE_CHARS + 1 for r in site["excerpt"])
    # 文件读不到：只少了 excerpt，不抛
    assert "excerpt" not in worker._script_site_fact(
        exc, tmp_path / "gone.py", sensitive=False
    ).get("script_site", {})


def test_a_sensitive_run_never_carries_source_lines(tmp_path):
    exc, path = _raised(SCRIPT, tmp_path)
    site = worker._script_site_fact(exc, path, sensitive=True)["script_site"]
    assert site == {"exception": "NameError", "line": 4}


# ---------------------------------------------------------------- 错误转换合同


def _err(extra: dict | None, code: str = "script_error") -> pool.WorkerError:
    exc = pool.WorkerError("脚本执行失败: NameError", "tb", code=code)
    exc.extra = extra or {}
    return exc


def test_recovery_params_shapes_the_site_and_keeps_line_a_string():
    site = {
        "exception": "NameError",
        "line": 4,
        "excerpt": [{"n": 3, "text": "a"}, {"n": 4, "text": "b"}],
    }
    assert pool.recovery_params(_err({"script_site": site})) == {
        "exception": "NameError",
        "line": "4",
        "excerpt": [{"n": 3, "text": "a"}, {"n": 4, "text": "b"}],
    }


def test_recovery_params_drops_what_is_not_the_shape():
    bad = {
        "exception": "Name Error; rm -rf",
        "line": "4",  # 线上只收整数
        "excerpt": [{"n": 1, "text": "x"}],
    }
    assert pool.recovery_params(_err({"script_site": bad})) == {}
    capped = {
        "exception": "ValueError",
        "line": 9,
        "excerpt": [{"n": n, "text": "t" * 999} for n in range(20)],
    }
    out = pool.recovery_params(_err({"script_site": capped}))
    assert len(out["excerpt"]) == pool.SCRIPT_SITE_EXCERPT_LINES
    assert all(len(r["text"]) == pool.SCRIPT_SITE_LINE_CHARS for r in out["excerpt"])


@pytest.mark.parametrize("extra", [None, {}, {"script_site": "x"}, {"script_site": {}}])
def test_no_site_means_no_params_and_other_codes_never_get_one(extra):
    assert pool.recovery_params(_err(extra)) == {}
    site = {"exception": "NameError", "line": 4}
    assert pool.recovery_params(_err({"script_site": site}, code="missing_dependency")) == {}


@pytest.mark.skipif(
    not hasattr(pool, "find_worker_python") or sys.platform == "win32",
    reason="真 worker 用例只在 POSIX 跑",
)
def test_a_real_worker_reports_the_site_end_to_end(tmp_path):
    try:
        pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("找不到装有 matplotlib 的解释器")
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_broken.py").write_text(SCRIPT, encoding="utf-8")
    try:
        with pytest.raises(pool.WorkerError) as err:
            pool.build("fig_broken.py", str(figs), "__main__")
        assert err.value.code == "script_error"
        params = pool.recovery_params(err.value)
        assert params["exception"] == "NameError"
        assert params["line"] == "4"
        assert [r["n"] for r in params["excerpt"]] == [2, 3, 4, 5, 6]
        assert NEIGHBOUR in params["excerpt"][1]["text"]
    finally:
        pool.shutdown_all(str(figs), wait=True)


# ---------------------------------------------------------------- 隐私：excerpt 只进本机界面


def _site_error() -> pool.WorkerError:
    exc = pool.WorkerError(
        "脚本执行失败: NameError: name 'x' is not defined（第 4 行）",
        "Traceback (most recent call last):\n"
        '  File "/work/proj/fig.py", line 4, in <module>\n'
        "    plot(x, y)\n"
        "NameError: name 'x' is not defined\n",
        code="script_error",
    )
    exc.extra = {
        "script_site": {
            "exception": "NameError",
            "line": 4,
            "excerpt": [
                {"n": 3, "text": f'label = "{NEIGHBOUR}"'},
                {"n": 4, "text": "plot(x, y)"},
            ],
        }
    }
    return exc


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _everything_shared(client, pj, attempt) -> str:
    """能离开本机的所有产物：诊断包 zip 里每个文件、「复制诊断」文本、这次尝试的任务快照与包里的任务节。"""
    zipped = client.get("/api/diagnostics/bundle", query_string={"pj": pj})
    z = zipfile.ZipFile(io.BytesIO(zipped.data))
    texts = [z.read(n).decode("utf-8", errors="replace") for n in z.namelist()]
    texts.append(
        client.get("/api/diagnostics/summary", query_string={"pj": pj}).get_data(as_text=True)
    )
    task = client.get(
        "/api/diagnostics/task", query_string={"kind": "preparation", "ref": attempt, "pj": pj}
    )
    assert task.status_code == 200
    texts.append(_dump(task.get_json()))
    texts.append(_dump(taskdiag.bundle_section(taskdiag.STORE, pj)))
    return "\n".join(texts)


def test_the_excerpt_reaches_the_local_report_but_none_of_what_leaves_the_machine(
    client, tmp_path, fake_pool, sessions
):
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    fake_pool["error"] = _site_error()
    acted = _act(
        client, report["session_id"], _action(report, "run")["id"], report["config_revision"]
    )
    assert acted.status_code == 202, acted.get_json()
    done = _settle(client, report["session_id"])
    # 正面对照：本机报告里确实有——否则下面的「没有」什么也没证明
    params = done["result"]["error"]["params"]
    assert params["exception"] == "NameError" and params["line"] == "4"
    assert NEIGHBOUR in _dump(params["excerpt"])
    assert (
        NEIGHBOUR not in done["result"]["error"]["traceback"]
    )  # 邻行不在 traceback 里：哨兵只可能来自 excerpt
    shared = _everything_shared(client, pj, done["provider"]["attempt_id"])
    assert NEIGHBOUR not in shared
    assert "excerpt" not in shared
    assert "plot(x, y)" not in shared


def test_a_sensitive_run_report_has_no_excerpt_even_if_a_worker_sent_one(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    """敏感运行 worker 本来就不给源码；就算上游某一环漏了，准备出口再兜一道，类型与行号照留。"""
    monkeypatch.setattr(pool, "peek", lambda script, root, **_kw: None)
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(
        client, {"script": "fig.py", "argv": ["--token", "s3cret"], "argv_sensitive": True}
    ).get_json()
    fake_pool["error"] = _site_error()
    acted = _act(
        client, report["session_id"], _action(report, "run")["id"], report["config_revision"]
    )
    assert acted.status_code == 202, acted.get_json()
    err = _settle(client, report["session_id"])["result"]["error"]
    assert err["params"] == {"exception": "NameError", "line": "4"}
    assert "traceback" not in err


def test_telemetry_has_no_field_that_could_carry_the_excerpt():
    """遥测白名单（ADR 0134）逐字段挑、不认识的属性直接拒绝：任何事件都接不住 `excerpt` / `params` 这类名字。"""
    names = {name for props in telemetry.EVENTS.values() for name in props}
    for forbidden in ("excerpt", "script_site", "params", "traceback"):
        assert forbidden not in names, forbidden
    for event in telemetry.EVENTS:
        with pytest.raises(Exception):  # noqa: B017 — `_Invalid` 是模块私有类
            telemetry.validate(event, {"excerpt": [{"n": 1, "text": NEIGHBOUR}]})
