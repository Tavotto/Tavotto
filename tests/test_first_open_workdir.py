"""首开的工作目录决定（U03，ADR 0057）：`workdir.decision_for / resolve_mode`、`project_root`
模式与 `pool` 里那道门。

判据的主语：**这个项目 × 这个脚本**在起第一个 worker 之前的决定——决定过就用记住的；
没决定过按静态证据要不要问；问就抛结构化的「需要输入」，不猜、不就近、不自动切真实 cwd。
真 worker 的用例只跑 `project_root` 这一档新东西（`project` 档在 `test_workdir_mode.py`）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tavotto.engine import (
    config as engine_config,
    execspec,
    pool as engine_pool,
    workdir,
)

try:
    WORKER_PY = engine_pool.find_worker_python()
except engine_pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

ROOT_ONLY = "import matplotlib.pyplot as plt\nopen('data/x.csv').read()\nfig, ax = plt.subplots()\nax.plot([1])\nfig.savefig('fig.pdf')\n"
SAME_DIR = "import matplotlib.pyplot as plt\nopen('x.csv').read()\nfig, ax = plt.subplots()\nax.plot([1])\nfig.savefig('fig.pdf')\n"
NO_READS = "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1])\nfig.savefig('fig.pdf')\n"


def _project(tmp_path: Path, script: str, files: dict[str, str], *, name: str = "proj") -> Path:
    root = tmp_path / name
    (root / "s").mkdir(parents=True)
    (root / "s" / "fig.py").write_text(script, encoding="utf-8")
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _clean_pool():
    engine_pool.reset_worker_python()
    yield
    engine_pool.shutdown_all(wait=True)
    engine_pool.reset_worker_python()


# ---------------------------------------------------------------- 决定与门
def test_undecided_root_only_evidence_asks_with_a_recommendation(tmp_path):
    root = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"})
    d = workdir.decision_for(root, "s/fig.py")
    assert d["decided"] is False and d["needs_confirmation"] is True
    assert d["mode"] == workdir.MODE_SANDBOX  # 没问到之前的默认，不是决定
    c = d["confirmation"]
    assert c["code"] == workdir.ERROR_CONFIRMATION_REQUIRED
    assert c["reason"] == workdir.REASON_PROJECT_ROOT_EVIDENCE
    assert c["recommended"] == workdir.MODE_PROJECT_ROOT
    assert [o["mode"] for o in c["options"]] == ["project_root", "project", "sandbox"]
    assert c["options"][0]["found"] == ["data/x.csv"] and c["options"][0]["recommended"]
    assert c["options"][0]["cwd_origin"] == execspec.CWD_ORIGIN_PROJECT_ROOT
    assert c["options"][2]["write_mode"] == execspec.WRITE_MODE_SANDBOXED
    # 载荷里一条机器路径都没有
    assert str(root) not in json.dumps(c)
    with pytest.raises(workdir.ConfirmationRequired) as exc:
        workdir.resolve_mode(root, "s/fig.py")
    assert exc.value.payload == c


def test_undecided_ambiguous_evidence_asks_without_a_recommendation(tmp_path):
    root = _project(tmp_path, SAME_DIR, {"s/x.csv": "x\n1\n", "x.csv": "x\n2\n"})
    c = workdir.decision_for(root, "s/fig.py")["confirmation"]
    assert c["reason"] == workdir.REASON_AMBIGUOUS_DATA
    assert c["recommended"] is None and not any(o["recommended"] for o in c["options"])
    assert c["conflicts"] == ["x.csv"]


@pytest.mark.parametrize(
    "script,files",
    [
        (SAME_DIR, {"s/x.csv": "x\n"}),  # default_ok：脚本目录就有
        (NO_READS, {}),  # none：没有相对路径字面量
        (ROOT_ONLY, {}),  # unknown：一处都找不到——说不出话就不问
    ],
)
def test_undecided_but_default_suffices_or_evidence_is_silent_does_not_ask(tmp_path, script, files):
    root = _project(tmp_path, script, files)
    d = workdir.decision_for(root, "s/fig.py")
    assert d["needs_confirmation"] is False and d["confirmation"] is None
    assert workdir.resolve_mode(root, "s/fig.py") == workdir.MODE_SANDBOX


@pytest.mark.parametrize("mode", workdir.MODES)
def test_a_decided_project_is_never_asked_again_whatever_the_evidence(tmp_path, mode):
    root = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"})
    workdir.set_mode(root, mode)
    d = workdir.decision_for(root, "s/fig.py")
    assert d == {
        "mode": mode,
        "decided": True,
        "needs_confirmation": False,
        "evidence": None,
        "confirmation": None,
    }
    assert workdir.resolve_mode(root, "s/fig.py") == mode


def test_forgetting_the_decision_reopens_the_question(tmp_path):
    """项目搬家 / 用户要求重新问：`forget()` 回到没决定过，证据要问就再问。"""
    root = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"})
    workdir.set_mode(root, workdir.MODE_PROJECT_ROOT)
    assert workdir.resolve_mode(root, "s/fig.py") == workdir.MODE_PROJECT_ROOT
    workdir.forget(root)
    with pytest.raises(workdir.ConfirmationRequired):
        workdir.resolve_mode(root, "s/fig.py")


def test_the_decision_is_project_scoped(tmp_path):
    a = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"}, name="a")
    b = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"}, name="b")
    workdir.set_mode(a, workdir.MODE_PROJECT_ROOT)
    assert workdir.resolve_mode(a, "s/fig.py") == workdir.MODE_PROJECT_ROOT
    with pytest.raises(workdir.ConfirmationRequired):
        workdir.resolve_mode(b, "s/fig.py")


# ---------------------------------------------------------------- pool 里那道门
def test_pool_raises_the_structured_confirmation_before_spawning_anything(tmp_path, monkeypatch):
    """四类入口都从 `pool.get()` 起会话：门在这里，一个进程都不起。"""
    root = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"})
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/nonexistent/python", "system")
    )
    spawned = []
    monkeypatch.setattr(engine_pool.subprocess, "Popen", lambda *a, **k: spawned.append(a) or 0)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.get("s/fig.py", str(root), "__main__")
    assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED
    assert err.value.confirmation["recommended"] == workdir.MODE_PROJECT_ROOT
    assert err.value.script_name == "s/fig.py"
    assert spawned == []
    assert not engine_pool._workers


class _LiveSession:
    """池里一条活着的会话替身。三种状态：`built`（热态）/ `in_flight`（第一次 build 正在跑：`built=False`、
    `build_failed=False`）/ `failed`（上一次 build 失败留下的：下一次用它会重跑整个脚本）。"""

    def __init__(self, state: str):
        self.built = state == "built"
        self.build_failed = state == "failed"
        self.entry = "__main__"
        self.python = "/nonexistent/python"
        self.script_name = "s/fig.py"
        self.last_used = 0.0
        self.shutdowns = 0

    def alive(self) -> bool:
        return True

    def shutdown(self, *a, **k) -> None:
        self.shutdowns += 1


@pytest.mark.parametrize("state", ["failed", "in_flight", "built"])
def test_a_live_session_whose_build_failed_passes_the_same_gate_before_reuse(
    tmp_path, monkeypatch, state
):
    """QA 2026-09-24 PATH-B3：会话起在「证据说不用问」的时候（数据还没放进项目根，verdict=unknown），build 失败留在
    池里；之后数据出现在项目根，证据变成要问。准备接口说 `needs_input`——渲染入口复用那条 build 失败的会话就是在
    旧沙盒里把脚本再跑一遍（曾报 `script_error`）。build 失败的会话复用前要过同一道门、同一个 code、同一份载荷；
    会话本身不动。

    **正在 build 的**会话（`built` 也是 False）不过门（Codex #599 P2）：第二个调用方只是在 worker 锁上排队、等
    那次 build 完成后复用它，不会重跑脚本——拿它当「失败」拦下来就是把一个本来会成功的请求变成「需要输入」。
    已 build 的热态会话同理，原样复用。"""
    root = _project(tmp_path, ROOT_ONLY, {})
    # 起会话那一刻不用问
    assert workdir.decision_for(root, "s/fig.py")["needs_confirmation"] is False
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/nonexistent/python", "system")
    )
    live = _LiveSession(state)
    key = (engine_pool._norm_dir(str(root)), "s/fig.py")
    engine_pool._workers[key] = live
    try:
        (root / "data").mkdir()
        (root / "data" / "x.csv").write_text("x\n", encoding="utf-8")  # 证据变了：只有项目根找得到
        expected = workdir.decision_for(root, "s/fig.py")["confirmation"]
        assert expected is not None
        if state == "failed":
            with pytest.raises(engine_pool.WorkerError) as err:
                engine_pool.acquire("s/fig.py", str(root), "__main__")
            assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED
            assert err.value.confirmation == expected
            assert err.value.script_name == "s/fig.py"
        else:
            w, created = engine_pool.acquire("s/fig.py", str(root), "__main__")
            assert w is live and created is False
        assert engine_pool._workers.get(key) is live and live.shutdowns == 0
    finally:
        engine_pool._workers.pop(key, None)


@pytest.mark.parametrize("control_plane", ["python_pool", "workerd"])
def test_build_failed_is_set_by_a_finished_failing_build_and_cleared_by_a_success(
    control_plane, tmp_path
):
    """`build_failed` 的主语：这条会话**上一次跑完的** build 的结局——不是「此刻 built 是不是 False」。
    两条控制面同一个判据：失败那一刻置上，成功那一刻清掉；构造出来（第一次 build 之前 / 正在跑）是 False。"""
    cls = engine_pool.EngineWorker if control_plane == "python_pool" else engine_pool.WorkerdWorker
    w = cls.__new__(cls)
    w.built = False
    w.build_failed = False
    w.last_patch_hash_by_stem = {}
    outcome = {"raise": True}

    def call(*a, **k):
        if outcome["raise"]:
            raise engine_pool.WorkerError("boom", code="script_error")
        return {"descriptors": [], "stems": {}}

    if control_plane == "python_pool":
        w.request = call
    else:
        # __new__ 跳过了初始化，build 的日志进度线程仍会读取这个路径。
        w.log_path = tmp_path / "worker.log"
        w._call = call
    with pytest.raises(engine_pool.WorkerError):
        w.ensure_built()
    assert w.build_failed is True and w.built is False
    outcome["raise"] = False
    w.ensure_built()
    assert w.build_failed is False and w.built is True


# ---------------------------------------------------------------- execspec：project_root 档
def test_project_root_mode_is_a_third_cwd_mode_and_project_keeps_its_meaning(tmp_path):
    root = tmp_path / "p"
    (root / "s").mkdir(parents=True)
    spec_parent = execspec.safe_spec(
        "s/fig.py", root, "main", interpreter="/py", sandbox="/box", cwd_mode=execspec.CWD_PROJECT
    )
    spec_root = execspec.safe_spec(
        "s/fig.py",
        root,
        "main",
        interpreter="/py",
        sandbox="/box",
        cwd_mode=execspec.CWD_PROJECT_ROOT,
    )
    assert spec_parent.cwd == str(root / "s")  # ADR 0047：project 仍是脚本目录
    assert spec_root.cwd == str(root)
    assert execspec.launch_context(spec_parent)["cwd_origin"] == execspec.CWD_ORIGIN_SCRIPT_PARENT
    lc = execspec.launch_context(spec_root)
    assert lc["cwd_origin"] == execspec.CWD_ORIGIN_PROJECT_ROOT
    assert lc["write_mode"] == execspec.WRITE_MODE_PROJECT_DIR
    argv = execspec.worker_argv(spec_root, worker_py="/w.py", out_dir="/o")
    assert argv[-2:] == ["--cwd", str(root)]
    assert spec_root.stable_payload()["cwd_mode"] == "project_root"
    assert execspec.spec_from_payload(spec_root.to_payload()) == spec_root
    # native 没有 cwd_mode 这个维度：第三档也一样拒绝
    with pytest.raises(ValueError):
        execspec.ExecutionSpec(
            profile=execspec.PROFILE_NATIVE,
            interpreter="/py",
            target_kind="script",
            target="f.py",
            entry=None,
            argv=(),
            cwd="/c",
            env=None,
            project_root=str(root),
            passthrough_savefig=True,
            raw_target="f.py",
            cwd_mode=execspec.CWD_PROJECT_ROOT,
        )


def test_the_workdir_endpoint_accepts_the_third_mode(tmp_path, monkeypatch):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    root = _project(tmp_path, NO_READS, {})
    m.open_project(str(root))
    try:
        client = m.app.test_client()
        body = client.patch("/api/engine/workdir", json={"mode": "project_root"}).get_json()
        assert body["ok"] is True and body["workdir"]["mode"] == "project_root"
        assert body["workdir"]["modes"] == ["sandbox", "project", "project_root"]
        assert body["workdir"]["grant"]["cwd_write"]["mode"] == "project_root"
        bad = client.patch("/api/engine/workdir", json={"mode": "native"})
        assert bad.status_code == 400 and bad.get_json()["code"] == workdir.ERROR_MODE_INVALID
    finally:
        for pid in [p for p, ctx in list(m.PROJECTS.items()) if str(ctx.path) == str(root)]:
            m.close_project(pid, wait=True)


# ---------------------------------------------------------------- 真 worker：project_root
@needs_worker
def test_project_root_mode_really_runs_at_the_project_root_with_cjk_and_spaces(tmp_path):
    """FO02 + FO09 的机制面：cwd 真的是项目根（worker 自报），相对路径 `data/x.csv` 读得到，
    路径里的中文与空格按平台语义原样成立；守卫仍在（相对写落进项目根，删除被拦）。"""
    root = tmp_path / "论文 项目 v2"
    (root / "scripts").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "data" / "x.csv").write_text("x\n2\n4\n8\n", encoding="utf-8")
    (root / "scripts" / "fig.py").write_text(
        "import csv, os\nimport matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
        "assert os.path.exists('data/x.csv'), os.getcwd()\n"
        "xs = [float(r['x']) for r in csv.DictReader(open('data/x.csv', encoding='utf-8'))]\n"
        "open('cache.txt', 'w').write('written')\n"
        "os.remove('data/x.csv')\n"  # 守卫：真实图库里的删除被拦下
        "fig, ax = plt.subplots()\nax.plot(xs, [3 * x + 1 for x in xs])\nfig.savefig('fig.pdf')\n",
        encoding="utf-8",
    )
    workdir.set_mode(root, workdir.MODE_PROJECT_ROOT)
    engine_config.set_project_settings(str(root), {})  # 触碰一次设置文件（中文路径当键）
    worker, resp = engine_pool.build("scripts/fig.py", str(root), "__main__")
    assert sorted(resp["stems"]) == ["fig"]
    assert Path(resp["runtime"]["cwd"]).resolve() == root.resolve()
    assert worker.spec.cwd_mode == execspec.CWD_PROJECT_ROOT
    render = worker.override("fig", [], None, inline_svg=False)
    axes = next(e for e in render["manifest"]["elements"] if e["role"] == "axes")
    ylim = next(f["value"] for f in axes["editable"] if f["prop"] == "ylim")
    assert ylim == pytest.approx([7 - 0.9, 25 + 0.9], abs=1e-6)  # 3x+1 of [2,4,8] ± 5%
    assert (root / "cache.txt").read_text(encoding="utf-8") == "written"  # 相对写落进项目根
    assert (root / "data" / "x.csv").is_file()  # 删除被守卫拦下
    assert (
        not (root / "fig.pdf").exists() and not (root / "scripts" / "fig.pdf").exists()
    )  # savefig 不落盘
    assert os.path.isdir(worker.spec.sandbox)  # 沙盒仍在，只是不当 cwd


# ---------------------------------------------------------------- 探路调用（ADR 0084）
#: 用户实报（2026-09-26）的形状：相对 glob 找脚本同目录的数据，找不到就打印一句退出——
#: 脚本就在项目根，路径里有中文与空格。
GLOB_SCRIPT = (
    "import glob\nimport matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
    "all_files = sorted(glob.glob('run-*-*[Ll]ongrun.traj'))\n"
    "if not all_files:\n"
    "    print('[ERROR] no data files found')\n"
    "    exit()\n"
    "fig, ax = plt.subplots()\n"
    "ax.plot(range(len(all_files)), [len(open(f).read()) for f in all_files])\n"
    "fig.savefig('longrun_summary.png')\n"
)


def _glob_project(tmp_path: Path) -> Path:
    root = tmp_path / "外置 盘" / "长时间 数据"
    root.mkdir(parents=True)
    (root / "analysis.py").write_text(GLOB_SCRIPT, encoding="utf-8")
    for tag in ("Ar", "O", "ArO11"):
        (root / f"run-{tag}-longrun.traj").write_text(tag * 3, encoding="utf-8")
    return root


def test_a_relative_glob_asks_first_and_recommends_the_script_directory(tmp_path, monkeypatch):
    """门在 `pool.get()`：一个进程都不起就回结构化的「需要输入」，推荐脚本所在目录；沙盒那档不说
    「找得到」（回退救不回 glob）。"""
    root = _glob_project(tmp_path)
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/nonexistent/python", "system")
    )
    spawned = []
    monkeypatch.setattr(engine_pool.subprocess, "Popen", lambda *a, **k: spawned.append(a) or 0)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.get("analysis.py", str(root), "__main__")
    assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED
    c = err.value.confirmation
    assert c["reason"] == workdir.REASON_SCRIPT_DIR_EVIDENCE
    assert c["recommended"] == workdir.MODE_PROJECT
    by_mode = {o["mode"]: o for o in c["options"]}
    assert by_mode["project"]["recommended"] is True
    assert by_mode["project"]["found"] == ["run-*-*[Ll]ongrun.traj"]
    assert by_mode["sandbox"]["found"] == []
    assert c["probes"] == ["run-*-*[Ll]ongrun.traj"]
    assert spawned == [] and not engine_pool._workers


def test_a_glob_built_from_a_module_constant_and_an_f_string_also_asks_first(tmp_path, monkeypatch):
    """qudit_tomography（真实科研脚本）：`data_dir = "./data/"` + `glob.glob(data_dir + f"times_{tag}_d*.txt")`。
    以前首开认不出（模式拼自常量名与 f-string），不问就进沙盒，`np.vstack([])` 崩；现在与字面量 glob 同一道门。"""
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True)
    (root / "data" / "times_CB_d2-140.txt").write_text("1 2\n", encoding="utf-8")
    (root / "plot.py").write_text(
        "import glob\nimport matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
        "import numpy as np\n"
        'data_dir = "./data/"\n'
        "def get_data(tag):\n"
        '    files = sorted(glob.glob(data_dir + f"times_{tag}_d*.txt"))\n'
        "    return np.vstack([np.loadtxt(f) for f in files])\n"
        "plt.plot(*get_data('CB').T)\nplt.savefig('p.png')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/nonexistent/python", "system")
    )
    spawned = []
    monkeypatch.setattr(engine_pool.subprocess, "Popen", lambda *a, **k: spawned.append(a) or 0)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.get("plot.py", str(root), "__main__")
    assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED
    c = err.value.confirmation
    assert c["reason"] == workdir.REASON_SCRIPT_DIR_EVIDENCE
    assert c["recommended"] == workdir.MODE_PROJECT
    assert c["probes"] == ["./data/times_*_d*.txt"]
    assert spawned == [] and not engine_pool._workers


@pytest.mark.no_project_copy
@needs_worker
def test_answering_the_recommended_mode_makes_the_relative_glob_script_draw(tmp_path):
    """端到端：没决定过 → 问；按推荐回答（`set_mode` 是 `PATCH /api/engine/workdir` 的落点）→
    glob 在脚本目录里找到三个文件、图被捕获、savefig 不落盘。对照：用户选「继续沙盒」时脚本仍然
    一张图都不画——盲区没被偷偷填上（ADR 0047：回退不扩到 glob）。"""
    root = _glob_project(tmp_path)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("analysis.py", str(root), "__main__")
    assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED

    workdir.set_mode(root, workdir.MODE_SANDBOX)
    worker, resp = engine_pool.build("analysis.py", str(root), "__main__")
    assert resp.get("stems") == {}
    assert "[ERROR] no data files found" in worker._log_tail()
    engine_pool.shutdown_all(str(root), wait=True)

    workdir.set_mode(root, err.value.confirmation["recommended"])
    worker, resp = engine_pool.build("analysis.py", str(root), "__main__")
    assert sorted(resp["stems"]) == ["longrun_summary"]
    assert worker.spec.cwd_mode == execspec.CWD_PROJECT
    assert Path(resp["runtime"]["cwd"]).resolve() == root.resolve()
    assert not (root / "longrun_summary.png").exists()


def test_speculative_environment_prefetch_waits_for_the_workdir_gate(tmp_path, monkeypatch):
    """首开要问工作目录时，解析解释器那段的投机事实预取也不许起：门之前一个进程都不起（与机器上有没有别的
    Python 无关——CI 的 macOS 上 `/Library/...` 有解释器，预取就真去探了）。"""
    root = _project(tmp_path, ROOT_ONLY, {"data/x.csv": "x\n"})
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/nonexistent/python", "system")
    )
    started = []
    monkeypatch.setattr(
        engine_pool,
        "ENVIRONMENT_PREFETCHERS",
        [lambda figures_dir, script_name: lambda: started.append(script_name)],
    )
    monkeypatch.setattr(engine_pool, "ENVIRONMENT_DECIDERS", [lambda *a, **k: None])
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.get("s/fig.py", str(root), "__main__")
    assert err.value.code == workdir.ERROR_CONFIRMATION_REQUIRED
    assert started == []


# ---------------------------------------------------------------- ADR 0084 修订（2026-12-21）：两处 glob 命中不同文件
GROWTH = "import glob\nfor n in glob.glob('*.csv'):\n    open(n).read()\n"


def _data_elsewhere(tmp_path: Path) -> Path:
    """夜跑 data-elsewhere 的形状：脚本旁边是它的数据，项目根另有一份无关的 csv。"""
    return _project(
        tmp_path,
        GROWTH,
        {"s/growth_od600.csv": "hour,od600\n0,0.05\n", "原始数据.csv": "t,v\n0,1\n"},
    )


def test_glob_hits_different_files_in_both_places_does_not_ask_and_uses_the_script_dir(tmp_path):
    root = _data_elsewhere(tmp_path)
    d = workdir.decision_for(root, "s/fig.py")
    assert d["needs_confirmation"] is False and d["confirmation"] is None
    assert d["decided"] is False  # 不是用户的决定
    assert d["mode"] == workdir.MODE_PROJECT
    assert d["auto_choice"] == workdir.IMPLIED_BY_PROBE_TIEBREAK
    # decision_for 只读：什么都没记
    assert workdir.implied_by(root) is None and workdir.mode_for(root) == workdir.MODE_SANDBOX


def test_resolve_mode_records_the_derived_default_like_runtime_evidence(tmp_path):
    root = _data_elsewhere(tmp_path)
    assert workdir.resolve_mode(root, "s/fig.py") == workdir.MODE_PROJECT  # 不抛
    assert workdir.implied_by(root) == workdir.IMPLIED_BY_PROBE_TIEBREAK
    assert workdir.mode_for(root) == workdir.MODE_PROJECT
    assert workdir.decided(root) is False
    g = workdir.grant_for(root)
    assert g["decided"] is False and g["implied_by"] == "probe_tiebreak"
    assert g["cwd_write"] == {"granted": True, "granted_at": None, "mode": "project"}


def test_a_decision_of_sandbox_beats_the_tie_break(tmp_path):
    root = _data_elsewhere(tmp_path)
    workdir.set_mode(root, workdir.MODE_SANDBOX)
    d = workdir.decision_for(root, "s/fig.py")
    assert d["decided"] is True and d["mode"] == workdir.MODE_SANDBOX
    assert workdir.resolve_mode(root, "s/fig.py") == workdir.MODE_SANDBOX
    assert workdir.implied_by(root) is None


def test_glob_hitting_the_same_file_in_both_places_still_asks(tmp_path):
    root = _project(tmp_path, GROWTH, {"s/a.csv": "same", "a.csv": "same"})
    d = workdir.decision_for(root, "s/fig.py")
    assert d["needs_confirmation"] is True
    assert d["confirmation"]["reason"] == workdir.REASON_AMBIGUOUS_DATA


def test_glob_only_matching_in_the_project_root_still_asks_with_that_recommendation(tmp_path):
    root = _project(tmp_path, GROWTH, {"a.csv": "x"})
    c = workdir.decision_for(root, "s/fig.py")["confirmation"]
    assert c["recommended"] == workdir.MODE_PROJECT_ROOT


def test_the_tie_break_grant_is_absorbable_by_the_preparation_plan(tmp_path):
    from tavotto.engine import preparation

    root = _data_elsewhere(tmp_path)
    zero = {
        "cwd_write": {"granted": False, "granted_at": None, "mode": None},
        "decided": False,
        "implied_by": None,
    }
    workdir.resolve_mode(root, "s/fig.py")
    derived = workdir.grant_for(root)
    assert preparation.implied_grant_absorbable(str(root), zero, derived)
