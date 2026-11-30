"""「用 R 运行」的识别对象与安装包端点：不需要真 R，用假的 Rscript 桩。

判的是 Python 这一侧：同一道门（桌面发起 + 页面认证）、请求体闭集、包名白名单、镜像随
`netregion.region_is_cn` 变、库目录原样传给 R、对象识别解析 R 的输出、`last_plot()` 不能写回。
R 脚本本身的真实行为由 `native-ggplot.yml` 在真 R 上验。
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

from tavotto import security
from tavotto.engine import nativeggplot, nativeggplot_setup, nativeggplot_source, scriptadjust

pytestmark = pytest.mark.skipif(os.name == "nt", reason="假 Rscript 是 shebang 脚本")

NATIVE = Path(__file__).resolve().parent.parent / "src" / "tavotto" / "resources" / "native"

FAKE = """#!{python}
import json, os, sys
with open(os.environ["FAKE_R_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
script = os.path.basename(sys.argv[2])
if script == "ggplot_find_objects.R":
    print(os.environ.get("FAKE_R_FIND", ""))
elif script == "ggplot_install_packages.R":
    failing = set(filter(None, os.environ.get("FAKE_R_FAIL", "").split(",")))
    for note in filter(None, os.environ.get("FAKE_R_NOTES", "").split("|")):
        print("TAVOTTO_NOTE\t" + note)
    for name in sys.argv[4].split(","):
        print("TAVOTTO_INSTALL\\t" + ("FAIL" if name in failing else "OK") + "\\t" + name)
elif script == "ggplot_check_packages.R":
    done = set(filter(None, os.environ.get("FAKE_R_DONE", "").split(",")))
    print("TAVOTTO_TARGET\t" + (sys.argv[4] if len(sys.argv) > 4 else os.environ["FAKE_R_TARGET"]))
    for name in filter(None, sys.argv[3].split(",")):
        print("TAVOTTO_INSTALL\t" + ("OK" if name in done else "FAIL") + "\t" + name)
"""


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    from tavotto import app as service

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("TAVOTTO_NETWORK_REGION", raising=False)
    root = tmp_path / "项目"
    root.mkdir()
    (root / "plot.R").write_text("p <- ggplot2::ggplot()\n", encoding="utf-8")
    log = tmp_path / "fake.log"
    monkeypatch.setenv("FAKE_R_LOG", str(log))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rscript = bin_dir / "Rscript"
    rscript.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
    rscript.chmod(rscript.stat().st_mode | stat.S_IXUSR)
    nonce = "setup-test"
    auth = security.SessionState(nonce)
    monkeypatch.setitem(service.app.config, "TESTING", True)
    monkeypatch.setitem(service.app.config, "TAVOTTO_DESKTOP_MODE", True)
    monkeypatch.setitem(service.app.config, security.STATE_KEY, auth)
    client = service.app.test_client()
    client.set_cookie(security.COOKIE_NAME, auth.redeem(nonce))
    service.open_project(str(root))

    class Env:
        pass

    env = Env()
    env.client, env.root, env.rscript, env.log, env.service = (
        client,
        root,
        str(rscript),
        log,
        service,
    )

    def calls():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    env.calls = calls
    return env


def _install(env, **body):
    body.setdefault("packages", ["ggplot2", "svglite"])
    body.setdefault("rscript", env.rscript)
    return env.client.post("/api/native/ggplot2/install", json=body)


def _objects(env, **body):
    body.setdefault("script", "plot.R")
    body.setdefault("rscript", env.rscript)
    return env.client.post("/api/native/ggplot2/objects", json=body)


# --- 同一道门 -------------------------------------------------------------


@pytest.mark.parametrize("path", ["objects", "install"])
def test_endpoints_refuse_requests_that_are_not_desktop_initiated(desktop, monkeypatch, path):
    monkeypatch.setitem(desktop.service.app.config, "TAVOTTO_DESKTOP_MODE", False)
    body = {"script": "plot.R"} if path == "objects" else {"packages": ["ggplot2"]}
    response = desktop.client.post(
        f"/api/native/ggplot2/{path}", json={**body, "rscript": desktop.rscript}
    )
    assert response.status_code >= 400
    assert response.get_json()["code"] == "native_desktop_required"
    assert desktop.calls() == [], "被拒的请求不许起 R"


@pytest.mark.parametrize("path", ["objects", "install"])
def test_request_bodies_are_a_closed_set(desktop, path):
    body = {"script": "plot.R"} if path == "objects" else {"packages": ["ggplot2"]}
    response = desktop.client.post(
        f"/api/native/ggplot2/{path}", json={**body, "rscript": desktop.rscript, "extra": 1}
    )
    assert response.status_code == 400 and response.get_json()["code"] == "bad_request"
    assert desktop.calls() == []


# --- 安装包 ---------------------------------------------------------------


@pytest.mark.parametrize(
    "packages",
    [
        ['x"); system("echo hi'],
        ["ggplot2; rm -rf ~"],
        ["a b"],
        ["1abc"],
        ["ab."],
        ["a"],
        ["../evil"],
        ["ggplot2,svglite"],
        [3],
        [],
        "ggplot2",
        [f"pkg{i}" for i in range(11)],
    ],
)
def test_install_rejects_names_that_are_not_cran_package_names(desktop, packages):
    response = _install(desktop, packages=packages)
    assert response.status_code == 400 and response.get_json()["code"] == "bad_request"
    assert desktop.calls() == []


def test_install_passes_package_names_as_data_not_as_r_code(desktop):
    response = _install(desktop, packages=["ggplot2", "svglite", "ggplot2", "data.table"])
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["installed"] == ["ggplot2", "svglite", "data.table"]
    (call,) = desktop.calls()
    assert "-e" not in call["argv"] and "--vanilla" in call["argv"]
    assert call["argv"][1].endswith("ggplot_install_packages.R")
    assert call["argv"][3] == "ggplot2,svglite,data.table"


@pytest.mark.parametrize(
    "region,mirror",
    [
        ("cn", "https://mirrors.tuna.tsinghua.edu.cn/CRAN/"),
        ("global", "https://cloud.r-project.org"),
    ],
)
def test_install_mirror_follows_the_one_region_check(desktop, monkeypatch, region, mirror):
    monkeypatch.setenv("TAVOTTO_NETWORK_REGION", region)
    assert _install(desktop).status_code == 200
    assert desktop.calls()[0]["argv"][2] == mirror


def test_install_mirror_uses_netregion_not_a_second_copy(desktop, monkeypatch):
    monkeypatch.setattr(nativeggplot_setup.netregion, "region_is_cn", lambda *a: True)
    assert nativeggplot_setup.cran_mirror() == nativeggplot_setup.CRAN_MIRROR_CN
    monkeypatch.setattr(nativeggplot_setup.netregion, "region_is_cn", lambda *a: False)
    assert nativeggplot_setup.cran_mirror() == nativeggplot_setup.CRAN_MIRROR_GLOBAL


def test_install_target_is_the_chosen_library_else_left_to_r(desktop, tmp_path):
    chosen = tmp_path / "我的 R 库"
    chosen.mkdir()
    assert _install(desktop, library=str(chosen)).status_code == 200
    assert _install(desktop).status_code == 200
    with_lib, without = desktop.calls()
    assert with_lib["argv"][4:] == [str(chosen)]
    assert without["argv"][4:] == [], "没选库就不传，由 R 用 R_LIBS_USER"
    missing = _install(desktop, library=str(tmp_path / "不存在"))
    assert missing.status_code == 400 and len(desktop.calls()) == 2


def test_install_failure_names_the_packages_and_keeps_what_worked(desktop, monkeypatch):
    monkeypatch.setenv("FAKE_R_FAIL", "svglite")
    response = _install(desktop)
    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "r_install_failed"
    assert body["params"] == {"packages": "svglite"}
    assert body["installed"] == ["ggplot2"] and body["failed"] == ["svglite"]


def _kill_install(monkeypatch):
    """只让「装包」那一次超时（被杀），别的 R 调用（核对）照常跑。"""
    real = nativeggplot_setup._run

    def run(command, cwd, timeout):
        if "ggplot_install_packages.R" in " ".join(command):
            return None
        return real(command, cwd, timeout)

    monkeypatch.setattr(nativeggplot_setup, "_run", run)


def test_install_timeout_sorts_installed_from_not_yet_and_asks_to_retry(
    desktop, monkeypatch, tmp_path
):
    _kill_install(monkeypatch)
    monkeypatch.setenv("FAKE_R_DONE", "ggplot2")
    lib = tmp_path / "库"
    lib.mkdir()
    response = _install(desktop, library=str(lib))
    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "r_install_timeout"
    assert body["params"] == {"packages": "svglite"}
    assert body["installed"] == ["ggplot2"] and body["failed"] == ["svglite"]


def test_install_timeout_with_everything_in_place_counts_as_done(desktop, monkeypatch, tmp_path):
    _kill_install(monkeypatch)
    monkeypatch.setenv("FAKE_R_DONE", "ggplot2,svglite")
    lib = tmp_path / "库"
    lib.mkdir()
    response = _install(desktop, library=str(lib))
    assert response.status_code == 200 and response.get_json()["failed"] == []


def test_install_timeout_is_a_thirty_minute_limit():
    assert nativeggplot_setup.INSTALL_TIMEOUT_SECONDS == 1800


def _marker(tmp_path):
    return tmp_path / "data" / nativeggplot_setup.INTERRUPTED_MARKER


def test_killed_install_leaves_a_marker_naming_the_library(desktop, monkeypatch, tmp_path):
    _kill_install(monkeypatch)
    lib = tmp_path / "库"
    lib.mkdir()
    _install(desktop, library=str(lib))
    data = json.loads(_marker(tmp_path).read_text(encoding="utf-8"))
    assert data["library"] == str(lib) and data["time"] > 0


def _lock_library(tmp_path, name="库"):
    lib = tmp_path / name
    (lib / "00LOCK-ggplot2").mkdir(parents=True)
    (lib / "00LOCK").mkdir()
    (lib / "00LOCK-ggplot2" / "partial").write_text("x", encoding="utf-8")
    (lib / "ggplot2").mkdir()
    return lib


def test_stale_locks_are_removed_only_when_we_marked_this_library(desktop, tmp_path):
    lib = _lock_library(tmp_path)
    _marker(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    _marker(tmp_path).write_text(json.dumps({"library": str(lib), "time": 1}), encoding="utf-8")
    assert _install(desktop, library=str(lib)).status_code == 200
    assert not (lib / "00LOCK-ggplot2").exists() and not (lib / "00LOCK").exists()
    assert (lib / "ggplot2").is_dir(), "只删锁，不碰已装的包"
    assert not _marker(tmp_path).exists(), "清完锁就清标记"


def test_locks_are_left_alone_without_a_marker(desktop, tmp_path):
    lib = _lock_library(tmp_path)  # 用户可能正在 RStudio 里装：那把锁是活的
    assert _install(desktop, library=str(lib)).status_code == 200
    assert (lib / "00LOCK-ggplot2").is_dir() and (lib / "00LOCK").is_dir()


def test_locks_are_left_alone_when_the_marker_names_another_library(desktop, tmp_path):
    lib = _lock_library(tmp_path)
    other = tmp_path / "别的库"
    other.mkdir()
    _marker(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    _marker(tmp_path).write_text(json.dumps({"library": str(other), "time": 1}), encoding="utf-8")
    assert _install(desktop, library=str(lib)).status_code == 200
    assert (lib / "00LOCK-ggplot2").is_dir()
    assert _marker(tmp_path).exists(), "别的库的标记留着"


def test_default_library_is_resolved_by_r_before_comparing_with_the_marker(
    desktop, monkeypatch, tmp_path
):
    lib = _lock_library(tmp_path, "默认库")
    monkeypatch.setenv("FAKE_R_TARGET", str(lib))
    _marker(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    _marker(tmp_path).write_text(json.dumps({"library": str(lib), "time": 1}), encoding="utf-8")
    assert _install(desktop).status_code == 200
    assert not (lib / "00LOCK-ggplot2").exists()


@pytest.mark.parametrize(
    ("notes", "code", "packages"),
    [
        (
            "package ‘notapkg123’ is not available for this version of R",
            "r_package_unavailable",
            "notapkg123",
        ),
        (
            "package 'notapkg123' is not available (for R version 4.5.0)",
            "r_package_unavailable",
            "notapkg123",
        ),
        (
            "unable to access index for repository https://x: cannot open URL 'https://x/PACKAGES'",
            "r_install_offline",
            "ggplot2, svglite",
        ),
        ("Could not resolve host: cloud.r-project.org", "r_install_offline", "ggplot2, svglite"),
        ("Timeout was reached", "r_install_offline", "ggplot2, svglite"),
        ("cannot open the connection", "r_install_offline", "ggplot2, svglite"),
        # 断网时 R 同时报 is not available：先说网络，别让人去改没写错的包名
        (
            "unable to access index for repository x|package ‘ggplot2’ is not available",
            "r_install_offline",
            "ggplot2, svglite",
        ),
        ("ERROR: compilation failed for package ‘svglite’", "r_install_failed", "ggplot2, svglite"),
        ("", "r_install_failed", "ggplot2, svglite"),
    ],
)
def test_install_failure_reason_is_read_from_rs_own_words(
    desktop, monkeypatch, notes, code, packages
):
    monkeypatch.setenv(
        "FAKE_R_FAIL",
        "ggplot2,svglite" if code != "r_package_unavailable" else "ggplot2,svglite,notapkg123",
    )
    monkeypatch.setenv("FAKE_R_NOTES", notes)
    body = _install(
        desktop,
        packages=["ggplot2", "svglite", "notapkg123"]
        if code == "r_package_unavailable"
        else ["ggplot2", "svglite"],
    ).get_json()
    assert body["code"] == code
    expected = packages if code != "r_package_unavailable" else "notapkg123"
    assert body["params"] == ({} if code == "r_install_offline" else {"packages": expected})


def test_install_rejects_an_rscript_that_is_not_rscript(desktop, tmp_path):
    other = tmp_path / "bash"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    response = _install(desktop, rscript=str(other))
    assert response.status_code >= 400
    assert response.get_json()["code"] == "interpreter_not_executable"
    assert desktop.calls() == []


# --- 识别对象 -------------------------------------------------------------


def test_objects_parses_the_r_answer_and_runs_in_the_script_folder(desktop, monkeypatch):
    answer = {"objects": [{"name": "p1", "line": 12}, {"name": "q", "line": 30}], "printed": False}
    monkeypatch.setenv("FAKE_R_FIND", "noise\nTAVOTTO_RESULT\t" + json.dumps(answer))
    response = _objects(desktop)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["objects"] == answer["objects"]
    assert response.get_json()["printed"] is False
    (call,) = desktop.calls()
    assert call["cwd"] == str(desktop.root.resolve()) or call["cwd"] == str(desktop.root)
    assert call["argv"][:2] == ["--vanilla", str(nativeggplot_setup.FIND_OBJECTS)]
    assert call["argv"][2].endswith("plot.R")


def test_objects_passes_the_library_through(desktop, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_R_FIND", 'TAVOTTO_RESULT\t{"objects": [], "printed": true}')
    lib = tmp_path / "lib"
    lib.mkdir()
    response = _objects(desktop, library=str(lib))
    assert response.get_json() == {"ok": True, "objects": [], "printed": True}
    assert desktop.calls()[0]["argv"][-1] == str(lib)


def test_objects_missing_jsonlite_uses_the_existing_missing_packages_code(desktop, monkeypatch):
    monkeypatch.setenv("FAKE_R_FIND", "TAVOTTO_ERROR\tr_packages_missing\tggplot2, jsonlite")
    response = _objects(desktop)
    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "r_packages_missing"
    assert body["params"] == {"packages": "ggplot2, jsonlite"}


@pytest.mark.parametrize("output", ["", "garbage", 'TAVOTTO_RESULT\t{"objects": 3}'])
def test_objects_unreadable_answer_is_a_coded_failure(desktop, monkeypatch, output):
    monkeypatch.setenv("FAKE_R_FIND", output)
    response = _objects(desktop)
    assert response.status_code == 422
    assert response.get_json()["code"] == "r_script_unparsable"


@pytest.mark.parametrize("script", ["../outside.R", "missing.R", "data.csv", 7])
def test_objects_only_reads_existing_project_r_scripts(desktop, script):
    (desktop.root / "data.csv").write_text("a\n", encoding="utf-8")
    response = _objects(desktop, script=script)
    assert response.status_code == 400
    assert desktop.calls() == []


# --- last_plot() ----------------------------------------------------------


def test_last_plot_is_a_valid_target_that_can_not_be_a_variable_name():
    target = nativeggplot.GgplotTarget(nativeggplot.LAST_PLOT, (288, 216))
    assert target.stem("plot.R") != nativeggplot.GgplotTarget("p", (288, 216)).stem("plot.R")
    assert not re.fullmatch(r"[A-Za-z.][A-Za-z0-9._]*", nativeggplot.LAST_PLOT)


def test_last_plot_figures_refuse_source_writeback_with_the_known_code():
    target = nativeggplot.GgplotTarget(nativeggplot.LAST_PLOT, (288, 216))
    with pytest.raises(scriptadjust.ScriptAdjustError) as caught:
        nativeggplot_source.replay(None, target, "stem", [], 800)
    assert caught.value.code == "script_export_r_source_unavailable"


def test_last_plot_sentinel_is_the_same_string_on_all_three_sides():
    api = Path(__file__).resolve().parent.parent / "web" / "src" / "lib" / "api.ts"
    if not api.is_file():
        pytest.skip("没有 web/")
    found = re.search(r"NATIVE_GGPLOT_LAST_PLOT = '([^']+)'", api.read_text(encoding="utf-8"))
    assert found and found.group(1) == nativeggplot.LAST_PLOT
    bridge = (NATIVE / "ggplot_bridge.R").read_text(encoding="utf-8")
    assert f'identical(object_name, "{nativeggplot.LAST_PLOT}")' in bridge


def test_bridge_reads_last_plot_only_for_the_sentinel():
    text = (NATIVE / "ggplot_bridge.R").read_text(encoding="utf-8")
    assert nativeggplot.LAST_PLOT in text and "ggplot2::last_plot()" in text


# --- 随应用发行的两份 R：不执行用户代码、不拼代码 -----------------------------------


def _code(name: str) -> str:
    return "\n".join(
        re.sub(r"#.*", "", line)
        for line in (NATIVE / name).read_text(encoding="utf-8").splitlines()
    )


def test_find_objects_script_never_evaluates_the_users_code():
    code = _code("ggplot_find_objects.R")
    assert "parse(file" in code
    assert not re.search(r"\b(eval|evalq|source|sys\.source|system2?|do\.call|Rscript)\s*\(", code)
    assert not re.search(r"parse\(\s*text", code)


@pytest.mark.parametrize("name", ["ggplot_install_packages.R", "ggplot_check_packages.R"])
def test_install_scripts_take_data_from_argv_and_run_no_shell(name):
    code = _code(name)
    assert "commandArgs(trailingOnly = TRUE)" in code
    assert not re.search(r"\b(eval|evalq|parse|source|system2?|shell)\s*\(", code)


def test_install_script_re_emits_installer_chatter_as_tagged_lines_only():
    code = _code("ggplot_install_packages.R")
    assert "muffleWarning" in code and "muffleMessage" in code and "TAVOTTO_NOTE" in code


def test_objects_timeout_is_not_reported_as_a_syntax_error(desktop, monkeypatch):
    from tavotto.engine import nativeggplot_setup

    monkeypatch.setattr(nativeggplot_setup, "_run", lambda *a, **k: None)
    response = _objects(desktop)
    assert response.get_json()["code"] == "r_setup_timeout"
