"""朋友在 Windows 上撞出来的那几类问题，先在这里钉死再谈修。

原则：**每个「只在别人电脑上发生」的 bug 都先变成回归测试**。否则修掉的是
这一次的现象，下个版本它会换个形式回来。这里覆盖的类别：

  * 默认编码不是 UTF-8（cp936）——中文标签一出现就打死 worker/启动流程
  * 文件被别的程序占用（PDF 阅读器开着）——「写回原始文件」的覆盖行为
  * 路径：盘符、反斜杠、中文与空格
  * 端口被占用
  * 换名盖不掉正被读的文件（os.replace → WinError 5）
  * 关进程慢：poll() 还说活着，握手其实早就失败了
  * AI CLI 只有 .cmd 外壳 / 装在微软商店的执行别名下
  * 渲染解释器探测：python.org / conda / 商店版
  * 只装了桌面版时外部程序找不到 CLI（GUI 子系统的 exe 没有 stdout）
  * 测试自己的 id 太长撑爆环境变量（32767 上限）
  * 开发工具往控制台打中文（本地代码页 ≠ UTF-8）

跨平台可跑：拿不到真实 Windows 语义的地方就直接测**那段逻辑本身**
（monkeypatch 出同样的失败），而不是假装在 Windows 上跑。
"""

import ast
import errno
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

import pymupdf
import pytest

from support.pipedrain import StderrDrain
from support.previewkit import publish_fixture
from tavotto import app as m
from tavotto.engine import (
    ai_agents,
    ai_bridge,
    config as engine_config,
    pool,
    project_watch,
    workerd_client,
)


def test_chart_package_publishes_after_transient_windows_directory_not_empty(tmp_path, monkeypatch):
    from tempfile import TemporaryDirectory

    from tavotto.engine import chartpackage, packagebudget
    from test_chart_document_assets import document, freeze

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "app-data"))
    storage = tmp_path / "project"
    doc = document(freeze(storage))
    destination = tmp_path / "visible.tavotto"
    original_cleanup = TemporaryDirectory.cleanup
    attempts = []

    def delayed_remove(directory):
        if Path(directory.name).name.startswith("chart-package-"):
            attempts.append(directory.name)
            if len(attempts) == 1:
                exc = OSError("directory not empty")
                exc.winerror = 145
                raise exc
        original_cleanup(directory)

    monkeypatch.setattr(TemporaryDirectory, "cleanup", delayed_remove)
    budget = packagebudget.input_budget()
    chartpackage.write_chart_package(destination, doc, storage, budget=budget)

    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert not Path(attempts[0]).exists()
    assert destination.is_file()
    with chartpackage.inspect_chart_package(destination.read_bytes(), budget=budget) as prepared:
        assert prepared.document == doc


def test_windows_file_drop_reads_the_string_message_without_json_double_encoding():
    """0.21.0 拖 .py 仍弹选择器：发送端必须能经过 wry 的字符串消息读取。

    前端行为由 desktopDropForwarder.test.ts 验；这里看护 COM 接收边界：
    WebMessageAsJson 会给字符串再包一层 JSON 引号，导致合法标记被当成非拖放消息。
    真窗口路径与选择器结果仍由 desktop_windows/test_home_drop.py 验，不把此结构检查当真机证据。
    """
    from tests.support.rustsrc import rust_code

    root = Path(__file__).resolve().parents[1]
    source = root / "src-tauri" / "src" / "native_drop_win.rs"
    code = rust_code(source.read_text(encoding="utf-8"))
    readers = re.findall(r"\bargs\s*\.\s*(TryGetWebMessageAsString|WebMessageAsJson)\s*\(", code)
    assert readers == ["TryGetWebMessageAsString"], (
        "页面发 JSON 字符串以通过 wry；原生旁听必须读原字符串，不能再次 JSON 编码",
        readers,
    )


@pytest.fixture
def client():
    m.app.config["TESTING"] = True
    m.reset_projects()
    yield m.app.test_client()
    m.reset_projects()
    project_watch.stop()


def test_missing_posix_stdlib_on_windows_does_not_recommend_changing_python(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(pool, "os", SimpleNamespace(name="nt"))
    err = pool._worker_error(
        "脚本执行失败", "script_error", "ModuleNotFoundError: No module named 'pwd'"
    )
    assert err.install_route == "unsupported_platform"
    assert pool.should_try_project_env(err) is False


def _figs(tmp_path, name="figs"):
    figs = tmp_path / name
    figs.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "Fig1.pdf")
    doc.close()
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "fig1.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["Fig1"]},
                },
            }
        ),
        encoding="utf-8",
    )
    (figs / "fig1.py").write_text("def main():\n    pass\n", encoding="utf-8")
    return figs


# ---------------- 文件被占用（Windows 独占锁） -------------------------------


def _fake_workers(monkeypatch, figs, tmp_path, payload: bytes) -> None:
    """接上假 worker（热会话 + 写回用的一次性重放）。

    写回的 staging 一律出自一次性 worker（干净重放，见 app._write_source_files），
    所以这里两个角色都要给：热会话只用来读 manifest，导出全在重放那边。
    """
    out = tmp_path / "_replay_out"
    out.mkdir(exist_ok=True)
    man = {"stem": "Fig1", "size_mm": [35.28, 17.64], "elements": []}
    publish_fixture(out, "Fig1", man)

    class FakeWorker:
        script_name, entry = "fig1.py", "main"
        figures_dir = str(figs)
        base = out_dir = out
        built = True
        script_sha1 = ""  # 空 = 会话没记指纹，前置的脚本检查自然跳过
        last_patch_hash = ""

        def override(self, stem, patches, preview_dpi=None, inline_svg=False):
            return {"ok": True, "manifest": man, "warnings": []}

        def export(self, stem, patches, path, fmt="pdf", dpi=600):
            Path(path).write_bytes(payload)
            return {"ok": True, "path": path, "warnings": []}

        def shutdown(self):
            pass

    worker = FakeWorker()
    monkeypatch.setattr(m.engine_pool, "get", lambda *a, **k: worker)
    monkeypatch.setattr(m.engine_pool, "one_shot", lambda *a, **k: worker)
    monkeypatch.setattr(m.engine_pool, "discard", lambda w: None)


def _lock(monkeypatch, name: str) -> None:
    """让某个目标文件的原子替换抛 PermissionError（独占锁的形状）。"""
    real_replace = Path.replace

    def locked(self, target):
        if Path(target).name == name:
            raise PermissionError(13, "另一个程序正在使用此文件")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)


def test_write_back_reports_locked_file_instead_of_500(client, tmp_path, monkeypatch):
    """目标 PDF 被别的程序打开时，写回必须给一个能照做的错误。

    Windows 上文件被 Acrobat / 看图工具打开就是**独占锁**，`Path.replace`
    直接抛 PermissionError。不接住的话用户拿到 500 + 一串 traceback，
    图库里还留下一个 `.Fig1.pdf.updating` 垃圾文件。
    """
    figs = _figs(tmp_path)
    m.open_project(str(figs))
    _fake_workers(monkeypatch, figs, tmp_path, b"%PDF-1.4\n")  # 假装导出成功
    _lock(monkeypatch, "Fig1.pdf")

    resp = client.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "file_locked"
    assert body["file"] == "Fig1.pdf"
    assert "关闭" in body["error"]  # 告诉用户该去做什么
    # 半成品不许留在图库里
    assert not list(figs.glob(".*updating"))
    assert (figs / "Fig1.pdf").is_file()  # 原文件完好


def test_write_back_rolls_back_when_the_second_target_is_locked(client, tmp_path, monkeypatch):
    """PDF 换成功、PNG 被占用：把 PDF 从备份恢复回去，并说清事情的结局。

    一张图的 PDF 是新的、PNG 还是旧的，比整件事失败糟糕得多——用户在画布上看
    位图、投出去的是矢量，两者从此不一致且没有任何提示。
    """
    figs = _figs(tmp_path)
    (figs / "Fig1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    before_pdf = (figs / "Fig1.pdf").read_bytes()
    m.open_project(str(figs))
    _fake_workers(monkeypatch, figs, tmp_path, b"x" * 16)
    _lock(monkeypatch, "Fig1.png")

    body = client.post(
        "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
    ).get_json()
    assert body["file"] == "Fig1.png"
    assert body["rolled_back"] == ["Fig1.pdf"] and body["rollback_failed"] == []
    assert body["updated"] == []  # 回滚成功 = 没有文件停在「已被换掉」
    assert (figs / "Fig1.pdf").read_bytes() == before_pdf
    assert not list(figs.glob(".*updating"))


# ---------------- 路径：盘符、反斜杠、中文与空格 ------------------------------


def test_browse_accepts_backslashes_and_chinese_spaces(client, tmp_path):
    """路径可以手输/粘贴，用户粘过来的就是资源管理器那种反斜杠写法。"""
    target = tmp_path / "我的 论文" / "figures"
    target.mkdir(parents=True)
    for raw in (str(target), str(target).replace("/", "\\") if os.name == "nt" else str(target)):
        body = client.get(f"/api/projects/browse?path={raw}").get_json()
        assert body["path"] == str(target)


def test_open_project_with_chinese_and_spaces(client, tmp_path):
    figs = _figs(tmp_path / "我的 论文 图")
    body = client.post("/api/projects/open", json={"path": str(figs)}).get_json()
    assert body["open"] is True
    assert client.get("/api/panels").get_json()["panels"][0]["id"] == "Fig1.pdf"


def test_drive_roots_listed_on_windows_only(client):
    """驱动器层：Windows 给盘符，POSIX 给 `/`。缺了它 Windows 上到不了 D 盘。"""
    roots = client.get("/api/projects/browse?path=@roots").get_json()["dirs"]
    assert roots
    if os.name == "nt":
        assert all(r["path"].endswith(":\\") for r in roots)
        assert any(r["name"].upper() == "C:" for r in roots)
    else:
        assert roots == [{"name": "/", "path": "/"}]


# ---------------- 端口被占用 --------------------------------------------------


def test_busy_port_falls_back_instead_of_crashing():
    """5089 被别的程序占着时顺延到下一个空闲端口。

    双击启动的应用不能因为端口冲突就一声不响地退出——窗口化打包下用户连
    traceback 都看不到。

    **取材有两个坑，都不是产品缺陷，但都会让这条红成别的形状：**

    ① **`tries` 给大**（默认 20 是产品值，这里不是在量它）。判据的主语是
    "它会不会让开"，不是"20 个够不够"。用默认值时这条在全量套件里会偶发红：
    这里拿的是**临时端口**，而内核是**顺序**发的——`busy + 1 … busy + 20`
    精确地就是接下来要发出去的那 20 个号；而 `resolve_port` 在扫描之前先做
    一次 **1.5 秒超时**的 `tavotto_is_serving()` 探测（对端 listen 了但从不
    accept），那 1.5 秒足够同进程的池 / 子进程 / 后台线程把它们全用掉。
    真实入参是固定的 5089（不在临时端口区间），这条链一条都不成立。

    ② **要一个离天花板还有余量的端口**：顺延不越过 `MAX_PORT`，`busy` 落在
    顶端 `tries` 个之内时它无处可去、只能退回 `preferred`——那时红的是
    "没让开"，与本判据无关。

    天花板本身**不在这条用例里量**：它依赖抢得到那几个高位端口，而那是概率
    性的，CI 上大概率 skip，而 skip 在报告里长得和通过一模一样。那条不变式由
    下面两条确定性用例看着。
    """
    tries = 200
    s = socket.socket()
    try:
        for _ in range(20):
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            busy = s.getsockname()[1]
            if busy + tries <= m.MAX_PORT:
                break
            s.close()
            s = socket.socket()
        else:  # pragma: no cover - 连要 20 次都落在顶端，只可能是端口耗尽
            pytest.skip("要不到一个离端口天花板还有余量的临时端口")
        chosen = m.resolve_port(busy, tries=tries)
        assert chosen is not None and chosen != busy
        assert m.port_is_free(chosen), f"让开了，但让到一个也不空闲的端口: {chosen}"
    finally:
        s.close()


def _leave_time_wait_on_a_port() -> int:
    """造一个只剩 TIME_WAIT 的端口：服务端先关连接（主动关闭方进 TIME_WAIT），再关 listener。

    就是「上一个 Tavotto 实例刚退出」那一刻的形状：端口上没人 listen，但还挂着
    服务端这一侧的 TIME_WAIT。
    """
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    cli = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn, _ = srv.accept()
    conn.close()  # 服务端主动关 → 它这一侧（本地端口 = port）进 TIME_WAIT
    assert cli.recv(1) == b""  # 读到 EOF 再关，四次挥手走完
    cli.close()
    srv.close()
    return port


@pytest.mark.skipif(
    os.name == "nt", reason="Windows 的 bind 本来就不被 TIME_WAIT 挡住，探测刻意不带 SO_REUSEADDR"
)
def test_a_port_left_in_time_wait_by_the_last_instance_counts_as_free():
    """QA STATE-08-B1：上一个实例留下的 TIME_WAIT 不算「占用」。

    真正 listen 的 server（`localserver.LocalWSGIServer`，`allow_reuse_address`）bind 得上
    这个端口；探测却判占用的话，浏览器模式同端口快速重启会被顺延到下一个端口，按源存的
    localStorage（「上次文档」）就丢了。

    前提断言防空转：不带 `SO_REUSEADDR` 的裸 bind 在这一刻**确实**失败——否则这台机器上
    TIME_WAIT 根本没留下，下面那条绿了也什么都没证明。
    """
    port = _leave_time_wait_on_a_port()
    bare = socket.socket()
    try:
        with pytest.raises(OSError):
            bare.bind(("127.0.0.1", port))
    finally:
        bare.close()
    assert m.port_is_free(port), "TIME_WAIT 被当成占用：同端口重启会被顺延"


def test_a_port_with_a_live_listener_is_still_busy():
    """另一条边：有人正 listen 的端口仍然是占用（带不带 `SO_REUSEADDR` 都不许放行）。
    任何平台都跑——Windows 上若误带 `SO_REUSEADDR`，这条会绿→红。"""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        assert not m.port_is_free(s.getsockname()[1])
    finally:
        s.close()


def test_the_port_probe_raises_above_the_ceiling_instead_of_saying_busy():
    """**这条是下一条的前提，先把它钉住。**

    `port_is_free()` 只 catch `OSError`，而 `bind()` 收到 65535 以上的号抛的是
    `OverflowError`——所以越界不是"返回 False"，是**一个没人接的异常**。哪天
    CPython 改成抛 `OSError`（或者有人给 `port_is_free` 加上 catch），下面那条
    clamp 的用例就不再是在量真问题了，这里会先红出来提醒。

    不占任何端口，任何平台任何时刻都跑。
    """
    with pytest.raises(OverflowError):
        m.port_is_free(m.MAX_PORT + 1)


def test_resolve_port_never_probes_above_the_ceiling(monkeypatch):
    """顺延**绝不越过 `MAX_PORT`**。

    越过去的表现恰恰是这个函数自己承诺不许发生的那件事：`bind(65536)` 抛
    `OverflowError`，而 `port_is_free()` 不 catch 它——`preferred` 落在顶端
    `tries` 个之内、且那几个都被占着时，`resolve_port` **当场崩掉**。
    默认参数下窗口是 65516–65535；`tries` 调大窗口就跟着变大。

    **刻意不占真端口**：那需要抢到 65530–65535 那几个号，而它们在临时端口
    区间里、归谁每次都不一样——CI 上大概率 skip，而一条从没执行过的门禁不会
    保持正确，何况 skip 在报告里长得和通过一模一样。这里用替身把"全占满"
    做成确定性的（`tests/test_projects.py` 里已经是这个写法），并让替身在越界
    时**抛真实的那个异常**——不然量到的只是"循环范围写对了"，不是"崩不掉"。
    """
    probed: list[int] = []

    def fake_port_is_free(p: int) -> bool:
        if p > m.MAX_PORT:  # 与真 bind() 同一种失败
            raise OverflowError("bind(): port must be 0-65535.")
        probed.append(p)
        return False  # 全占满：确定性地走完整个扫描循环

    monkeypatch.setattr(m, "port_is_free", fake_port_is_free)
    monkeypatch.setattr(m, "tavotto_is_serving", lambda p: False)

    chosen = m.resolve_port(m.MAX_PORT - 5, tries=20)

    assert chosen == m.MAX_PORT - 5, "扫不动了要退回 preferred（与'全占满了'同一条出口）"
    assert probed, "一个端口都没探——判据其实没跑到扫描循环"
    # **两条边都要钉**。只写 `<= MAX_PORT` 的话，把 clamp 写成
    # `min(..., MAX_PORT)`（少一个 +1）照样绿——那会**悄悄丢掉 65535 这个合法
    # 端口**：不崩、不报错，只是永远不用它。变异测试里这一条正是漏网的那个。
    assert max(probed) == m.MAX_PORT, (
        f"扫描没覆盖到 65535（最高只探到 {max(probed)}）——合法端口被 clamp 吃掉了"
    )
    # `preferred` 自己那次探测也在 probed 里（`resolve_port` 的第一行），
    # 所以区间是 [preferred, MAX_PORT] 而不是 (preferred, MAX_PORT]
    assert probed == list(range(m.MAX_PORT - 5, m.MAX_PORT + 1)), f"扫描区间不对: {probed}"


# ---------------- 默认编码不是 UTF-8（cp936） --------------------------------

WORKER_PY = pool.WORKER_PY


def test_worker_pipes_survive_non_utf8_locale(tmp_path):
    """系统区域编码是 cp936 时，中文标签不能把 worker 打死。

    worker 的 stdin/stdout 与 pool 侧的管道都显式钉了 UTF-8；这里用
    PYTHONIOENCODING 模拟一个非 UTF-8 的默认编码，确认协议照常往返。
    """
    try:
        worker_py = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("找不到装有 matplotlib 的解释器")

    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_cjk.py").write_text(
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n\n"
        "def main():\n"
        "    fig, ax = plt.subplots(figsize=(2, 1.5))\n"
        "    ax.plot([0, 1], [0, 1])\n"
        "    ax.set_xlabel('波长 / µm⁻¹')\n"  # 中文 + µ + 上标：cp936 的经典雷区
        "    fig.savefig('CJK_1.pdf')\n",
        encoding="utf-8",
    )

    proc = subprocess.Popen(
        [
            worker_py,
            str(WORKER_PY),
            "--script",
            str(figs / "fig_cjk.py"),
            "--figures-dir",
            str(figs),
            "--out-dir",
            str(tmp_path / "out"),
            "--sandbox",
            str(tmp_path / "sandbox"),
            "--entry",
            "main",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "gbk:replace", "PYTHONUTF8": "0", "LC_ALL": "C"},
    )
    drain = StderrDrain(
        proc
    )  # 与子进程并发排空 stderr（support/pipedrain.py；#549 Windows 分片的教训）
    try:
        proc.stdin.write(json.dumps({"cmd": "build"}) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, f"worker 无响应\n{drain.tail(2000, wait=10)}"
        resp = json.loads(line)
        assert resp.get("ok"), resp
        assert "CJK_1" in resp["stems"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_every_entry_point_reconfigures_stdout_to_utf8():
    """启动信息与子命令的输出都有中文；stdout 一旦不是真控制台就退回系统
    区域编码，print 会 UnicodeEncodeError 直接打死进程（用户看到「启动即崩」，
    调用方拿到的是 traceback 而不是那行 JSON）。

    实现是**唯一一份**（`engine/cli.py::use_utf8_streams`），三个入口各自
    在做任何输出之前调它一次。少一个都会在某条安装形态上复现：
      * `tavotto/cli_entry.py` —— pip/pipx 的 console script 与 `python -m tavotto`
      * `packaging/entry.py`   —— 冻结产物（Tavotto.exe / tavotto-cli.exe）
      * `app.py::main`         —— 主入口自己
    """
    repo = Path(__file__).resolve().parent.parent
    impl = (repo / "src" / "tavotto" / "engine" / "cli.py").read_text(encoding="utf-8")
    assert 'reconfigure(encoding="utf-8"' in impl
    for rel in ("src/tavotto/cli_entry.py", "packaging/entry.py", "src/tavotto/app.py"):
        src = (repo / rel).read_text(encoding="utf-8")
        assert "use_utf8_streams()" in src, f"{rel} 没有把 stdout 钉成 UTF-8"


@pytest.mark.parametrize("argv", [["doctor"], ["doctor", "--json"], ["--help"]])
def test_cli_entry_survives_a_non_utf8_console(tmp_path, argv):
    """**子命令的输出全是中文，而分派发生在 UTF-8 重配之前就会当场崩。**

    `app.main()` 一开头就把 stdout/stderr reconfigure 成 utf-8，正是为了
    Windows 上「stdout 不是真控制台就退回系统区域编码」这件事。把子命令
    分派提前到 `tavotto/cli_entry.py`（为了不为一次交接付 Flask 的冷启动）
    之后，`doctor` 跑在重配**之前**：cp1252/cp936 的控制台上第一句
    `print(f"* Tavotto …（交接协议 v1）")` 直接 UnicodeEncodeError，
    退出码 1，调用方（安装器、Codex 插件）拿到的是一堆 traceback。

    只在 Windows 上发作，本机与 Linux 全绿——所以用 `PYTHONIOENCODING`
    把那台机器搬过来（与本文件里 worker 那条同一手法）。
    """
    env = {
        **os.environ,
        "PYTHONIOENCODING": "cp1252",
        "TAVOTTO_CONFIG_DIR": str(tmp_path / "cfg"),
        "TAVOTTO_DATA_DIR": str(tmp_path / "data"),
        "PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "tavotto", *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    assert "UnicodeEncodeError" not in proc.stderr, proc.stderr
    assert proc.returncode == 0, proc.stderr


def test_packaging_entry_points_reconfigure_stdout_to_utf8():
    """打包/冒烟脚本的日志带中文与 ✓✗↓；Windows 管道 stdout 默认 cp1252/cp936，
    不 reconfigure 的话第一条日志就 UnicodeEncodeError 打死整个构建
    （windows-exe-smoke 首跑连撞两处：build_worker_runtime 的「↓」、
    tavotto.spec 的中文 print）。新加的入口脚本都要沿用 build_frontend.py
    的同一段写法。"""
    repo = Path(__file__).resolve().parent.parent
    for rel in (
        "packaging/tavotto.spec",
        "scripts/build_frontend.py",
        "scripts/build_desktop.py",
        "scripts/build_worker_runtime.py",
        "scripts/smoke_app.py",
        "scripts/smoke_desktop.py",
        # Codex 插件的交接脚本：Codex 调它时 stdout 就是管道，
        # 输出的 JSON 带中文（hint / tavotto open 回来的错误）
        "codex-plugin/skills/tavotto-figure/scripts/handoff.py",
        # 这两个的结论全是中文，而 pytest 与 CI 都是捕获着调它们的
        "scripts/gen_preflight_vectors.py",
        "scripts/build_mcp_widget.py",
    ):
        src = (repo / rel).read_text(encoding="utf-8")
        assert 'reconfigure(encoding="utf-8"' in src, (
            f"{rel} 没做 stdout reconfigure，Windows 管道下中文日志会打死进程"
        )


def test_support_probes_reconfigure_stdout_to_utf8():
    """`tests/support/` 里每一个**子进程入口**都要钉 UTF-8 stdout。

    这些探针无一例外是被 `subprocess.run(capture_output=True)` 调起来的——也就
    是说 stdout 永远是管道，而 Windows 上管道会退回系统区域编码（cp1252/cp936）。
    它们打的又都是**带中文的 JSON**（`plan.detail`、报错说明），于是第一次
    `print` 就 UnicodeEncodeError，退出码 1。

    **父进程看不见这件事**：`check=True` 抛的 `CalledProcessError` 里没有子进程
    的 stderr，日志上只有一句 "returned non-zero exit status 1"。实测
    `backend-platforms (windows-latest)` 上 27 条用例一起 ERROR，而它是
    merge_group 才跑的一档——PR 上一路绿灯，进了合并队列才炸。

    **名单是扫出来的，不是手写的**（上面那条打包脚本的门禁是手写枚举，
    加一个脚本就要记得回来补一行；靠「记得」维持的纪律等于没有）。判据只问一
    件事：这个文件有 `__main__` 吗——有就意味着它会被 spawn，就得钉。
    """
    support = Path(__file__).resolve().parent / "support"
    entry_points = [
        p
        for p in sorted(support.glob("*.py"))
        if '__name__ == "__main__"' in p.read_text(encoding="utf-8")
    ]
    # 判据本身要证明它看得见东西：一个都没扫到时上面那个循环恒真
    assert len(entry_points) >= 5, f"只扫到 {len(entry_points)} 个入口——glob 坏了？"
    missing = [
        p.name
        for p in entry_points
        if 'reconfigure(encoding="utf-8"' not in p.read_text(encoding="utf-8")
    ]
    assert not missing, (
        f"这些探针没钉 UTF-8 stdout：{missing}——Windows 管道下第一条中文输出就会"
        "把它们打死，而父进程只看得见 exit status 1"
    )


def test_foundation_pack_tools_reconfigure_stdout_to_utf8():
    """`docs/implementation/tavotto-foundation/tools/` 里每一个入口都要钉 UTF-8 两条流。

    它们与 `tests/support/` 的探针同一形状：被 `subprocess.run(capture_output=True)`
    调起来（`generate_enrollment.py --check` 由 `test_foundation_harness` 起；
    `validate_plan.py` 打的是 `ensure_ascii=False` 的中文 JSON），Windows 上管道退回
    cp1252，第一句中文就 UnicodeEncodeError——PR #451 的 backend-platforms windows 片 1
    正是这样红的（「ENROLLMENT.md 是最新的」那一句）。名单按 `__main__` 扫出来。
    """
    tools = (
        Path(__file__).resolve().parent.parent
        / "docs"
        / "implementation"
        / "tavotto-foundation"
        / "tools"
    )
    entry_points = [
        p
        for p in sorted(tools.glob("*.py"))
        if '__name__ == "__main__"' in p.read_text(encoding="utf-8")
    ]
    assert len(entry_points) >= 4, f"只扫到 {len(entry_points)} 个入口——目录搬家了？"
    missing = [
        p.name
        for p in entry_points
        if 'reconfigure(encoding="utf-8"' not in p.read_text(encoding="utf-8")
    ]
    assert not missing, (
        f"这些实施包工具没钉 UTF-8 stdout/stderr：{missing}——Windows 管道下第一条中文输出"
        "就会把它们打死，而父进程只看得见 exit status 1"
    )


# ── scripts/ 的子进程入口：输出编码必须钉住（issue #284） ──────────────────
#
# **判据的主语**：`scripts/**/*.py` 里**每一个会被当子进程 spawn 的入口**（AST 判出
# `if __name__ == "__main__"`），问的是「进程走到自己的输出之前，stdout/stderr 有
# 没有被钉成 UTF-8」——**不是**「这个文件的源码里有没有中文」。
#
# 为什么主语选结构、不选内容（#284 的粗扫用的是后者，它只是粗扫）：
#
#   * 「源码含非 ASCII」会被**散文**满足——注释、docstring，乃至这段说明自己。
#     判源码内容的判据早晚会咬到解释它的那句话（根 AGENTS.md「判据的主语」）。
#   * 今天没中文不代表明天不加，而**加中文的那次改动不会有任何东西提醒你回来钉
#     编码**。`check_pending_release_notes.py` 正是这么逃出去的。
#   * 非 ASCII 也不是唯一的触发条件：`✓ ↓ ——` 在 cp1252 下同样编不出，而 `——` 还
#     能编成单字节 `0x97`——父进程按 UTF-8 严格解就炸在那个字节上，**而这个异常
#     没人接**：Windows 的 `communicate()` 在 `_readerthread` 里解码，线程死掉、
#     缓冲区留空，`subprocess.run` 照常返回，`returncode` 对、`stderr` 是 `None`。
#     退出码那一维全绿，报文那一维静默消失（2026-09-04，PR #253 实测）。
#
# **名单是扫出来的，不是手写的**：上面 `test_packaging_entry_points_...` 是手写清单，
# 它自己的 docstring 就写着「靠『记得』维持的纪律等于没有」——而它九条里只有七条
# 落在 `scripts/` 下，`scripts/` 的 53 个入口另外 46 个没有任何东西看着。
# 加一个脚本自动进这份名单。

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
_CI_COMMON = "_common"


#: 要钉住的两条流。**stderr 不是可选的**：#284 的原始现场里，Windows 的
#: `communicate()` 在 `_readerthread` 里解码，线程死掉之后 `stderr` 静默变成
#: `None` 而 `returncode` 照常——诊断信息全在 stderr，只钉 stdout 的脚本
#: 复现的正是同一个「退出码全绿、报文消失」。
_REQUIRED_STREAMS = frozenset({"stdout", "stderr"})


def _sys_stream(expr: ast.expr) -> str | None:
    """`sys.stdout` / `sys.stderr` → `"stdout"` / `"stderr"`；别的一律 None。"""
    if (
        isinstance(expr, ast.Attribute)
        and expr.attr in _REQUIRED_STREAMS
        and isinstance(expr.value, ast.Name)
        and expr.value.id == "sys"
    ):
        return expr.attr
    return None


def _is_utf8_reconfigure(call: ast.Call) -> bool:
    """这个 Call 是不是 `<x>.reconfigure(encoding="utf-8", ...)`。

    要 AST 的 Call，不要子串：注释、docstring、以及「告诉用户去加这一行」的那句
    `print` 全都满足子串判据。`encoding` 还必须是 utf-8 **字面量**——`encoding=None`
    就是「按系统默认」，而那正是这个 bug 本身。
    """
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "reconfigure":
        return False
    enc = next((k.value for k in call.keywords if k.arg == "encoding"), None)
    return (
        isinstance(enc, ast.Constant)
        and isinstance(enc.value, str)
        and enc.value.lower().replace("-", "").replace("_", "") == "utf8"
    )


def _statically_dead(test: ast.expr) -> bool:
    """`if False:` / `if 0:` / `while None:` ——静态就走不到的分支。"""
    return isinstance(test, ast.Constant) and not test.value


def _statically_taken(test: ast.expr) -> bool:
    """`if True:` / `if 1:` ——`orelse` 静态就走不到。"""
    return isinstance(test, ast.Constant) and bool(test.value)


def _scan(node: ast.AST, aliases: dict[str, set[str]]) -> tuple[set[str], set[str]]:
    """扫一个节点，返回（**被钉住的流**, 出现过的被调函数名）。

    两件事在这里同时做，因为它们要共享同一份「剪过死分支」的遍历：

    * **接收者要认**。`.reconfigure(encoding="utf-8")` 挂在什么上决定它钉了谁：
      `sys.stdout` / `sys.stderr` 直接认；`for _stream in (sys.stdout, sys.stderr):`
      这种循环别名跟一层（仓库里 40 处 reconfigure 全是这两种形状之一）。
      **判不出的接收者一律不算钉住**（fail closed）——写成别的形状会被打红，
      而不是安静放行；要支持新形状就回来扩这里，别放宽判据。
    * **静态死分支要剪**。`if False:` 里的那一钉进程永远走不到，AGENTS.md
      「判源码结构用 AST」那条明写了要剪掉它。这与下面调用图那层是**两个不同的
      维度**：那层问「这个函数被调到了吗」，这层问「走到这个函数里之后，这条语句
      会不会执行」，缺哪一个都能让门禁把没钉住的读成钉住了。

    函数 / 类定义体不下钻——**定义不是执行**，要不要看它们由调用图那一层决定。
    """
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return set(), set()

    pinned: set[str] = set()
    calls: set[str] = set()

    def merge(child: ast.AST, env: dict[str, set[str]] | None = None) -> None:
        p, c = _scan(child, aliases if env is None else env)
        pinned.update(p)
        calls.update(c)

    if isinstance(node, ast.Call):
        calls.add(getattr(node.func, "attr", getattr(node.func, "id", "")) or "")
        if _is_utf8_reconfigure(node):
            receiver = node.func.value  # type: ignore[union-attr]
            named = _sys_stream(receiver)
            if named:
                pinned.add(named)
            elif isinstance(receiver, ast.Name):
                pinned.update(aliases.get(receiver.id, ()))
        for child in ast.iter_child_nodes(node):
            merge(child)
        return pinned, calls

    if isinstance(node, ast.If):
        merge(node.test)
        if not _statically_dead(node.test):
            for st in node.body:
                merge(st)
        if not _statically_taken(node.test):
            for st in node.orelse:
                merge(st)
        return pinned, calls

    if isinstance(node, ast.While):
        merge(node.test)
        if not _statically_dead(node.test):
            for st in node.body:
                merge(st)
        for st in node.orelse:
            merge(st)
        return pinned, calls

    if isinstance(node, (ast.For, ast.AsyncFor)):
        merge(node.iter)
        inner = dict(aliases)
        if isinstance(node.target, ast.Name):
            bound: set[str] | None = None
            if isinstance(node.iter, (ast.Tuple, ast.List)):
                named = [_sys_stream(e) for e in node.iter.elts]
                if named and all(named):
                    bound = {n for n in named if n}
            if bound:
                inner[node.target.id] = bound
            else:
                inner.pop(node.target.id, None)  # 重绑成了别的东西，旧别名作废
        for st in node.body:
            merge(st, inner)
        for st in node.orelse:
            merge(st)
        return pinned, calls

    # 其余语法（try / with / match / 普通语句）按子节点通用递归：将来新增一种
    # 复合语法时它不会变成一个「不剪死分支」的洞。
    for child in ast.iter_child_nodes(node):
        merge(child)
    return pinned, calls


def _pinned_streams(tree: ast.Module) -> set[str]:
    """这份模块跑起来时，**哪几条流**真的被钉成了 UTF-8。

    「跑起来时」= 在本模块的调用图上从进程入口到得了：直接钉在模块作用域
    （`build_frontend.py` 那一段），或者钉在一个从模块作用域可达的本模块函数里
    （`_force_utf8()` 定义在上面、`main()` 里调一次——仓库里九个脚本是这个形状）。

    **这一层可达性不能省**：只写 `def _force_utf8(): ...` 而从不调用它，子串判据
    照样绿，而进程该炸还是炸——「定义满足了判据」是本仓库反复踩的那个洞。控制流
    方向的死分支由 `_scan` 剪掉，两层是不同的维度。

    盲点写在明处：判到**函数**粒度为止。运行期才定的分支（`if os.name == "nt":`
    之类）两侧都算走得到；按名字动态取出来再调、跨模块的间接钉法都判不出——
    判不出的一律**不算钉住**，行为级那三条抽样（下面）是它们的兜底。
    """
    funcs = {
        st.name: st for st in tree.body if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    pinned: set[str] = set()
    queue: list[str] = []
    for st in tree.body:
        p, c = _scan(st, {})
        pinned |= p
        queue.extend(c)

    seen: set[str] = set()
    while queue:
        name = queue.pop()
        if name in seen or name not in funcs:
            continue
        seen.add(name)
        for st in funcs[name].body:
            p, c = _scan(st, {})
            pinned |= p
            queue.extend(c)
    return pinned


def _imports_the_ci_common_module(tree: ast.Module) -> bool:
    """模块作用域上真的 `import _common` / `from _common import ...`。

    **这是本门禁唯一的豁免**，覆盖 `scripts/ci/` 下十一个脚本。

    理由：`scripts/ci/_common.py` 在 **import 期**调一次 `use_utf8_streams()`，
    于是 import 它的脚本连 argparse 之前就已经钉好——要求它们再显式写一遍，是让
    同一条保证实现两遍，而两遍会各自漂。

    **它的前提**：`_common` 那一句留在 import 期。前提失效（挪进函数、改名、被删）
    时这条豁免会**安静地变成盲区**，因此它由
    `test_the_ci_common_module_still_pins_utf8_at_import_time` 单独钉住——前提没了，
    那条先红，而不是这十一个脚本一起变成没人看着的。

    判的是 AST 的 Import 节点，不是子串：docstring 里写 `import _common` 不算。
    """
    for st in tree.body:
        if isinstance(st, ast.Import) and any(
            a.name == _CI_COMMON or a.name.startswith(_CI_COMMON + ".") for a in st.names
        ):
            return True
        if isinstance(st, ast.ImportFrom) and (st.module or "") == _CI_COMMON:
            return True
    return False


def _script_entry_points() -> list[Path]:
    """`scripts/**/*.py` 里有 `if __name__ == "__main__"` 的——**扫出来的名单**。"""
    found = []
    for path in sorted(_SCRIPTS_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(st, ast.If)
            and {"__name__", "__main__"} <= set(re.findall(r"\w+", ast.unparse(st.test)))
            for st in ast.walk(tree)
        ):
            found.append(path)
    return found


def test_the_script_entry_point_scan_actually_sees_the_scripts():
    """**先证明观测有效，再解释零值。**

    下面那条是「名单上每个都要钉住」——名单空了它就恒真，而恒真在报告里和全部
    通过长得一模一样。目录搬家、`rglob` 写错、`__main__` 的写法变了，症状都是
    「门禁还在，只是什么都没扫」。2026-09-07 实测 53 个；45 留给删脚本的余量。
    """
    assert _SCRIPTS_DIR.is_dir(), f"{_SCRIPTS_DIR} 不在了——下面那条判据在扫空气"
    n = len(_script_entry_points())
    assert n >= 45, f"只扫到 {n} 个 scripts/ 入口——rglob 坏了，还是 __main__ 的写法变了？"


def test_script_entry_points_pin_their_output_encoding():
    """`scripts/` 下每一个会被 spawn 的入口都必须钉住自己的 stdout **和** stderr。

    主语与理由见本节抬头。缺口的形状：Windows 上流一旦不是真控制台就退回系统区域
    编码，第一句中文输出要么 `UnicodeEncodeError` 打死脚本，要么按 `backslashreplace`
    编出父进程解不了的字节——两种都让**报文**消失而**退出码**看不出异样。

    **两条流都要，stderr 不是可选的**：#284 的原始现场里，父进程炸在
    `_readerthread` 之后 `stderr` 静默变成 `None` 而 `returncode` 照常。脚本的
    诊断信息全在 stderr——只钉 stdout 的话，报文照样在同一个地方消失，而这条门禁
    会替它作证。判据落在 `_pinned_streams()`：它认接收者、并剪掉静态死分支。

    豁免只有一条（`import _common`，见 `_imports_the_ci_common_module` 的
    docstring），**写在判据里、带前提、前提由另一条用例钉住**——不靠「这个文件不
    算入口」的口头约定。要放行一个新文件，得在这里写下理由，而不是把它从名单里
    拿掉。
    """
    missing = []
    for path in _script_entry_points():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _imports_the_ci_common_module(tree):
            continue
        absent = _REQUIRED_STREAMS - _pinned_streams(tree)
        if not absent:
            continue
        rel = str(path.relative_to(_SCRIPTS_DIR.parent))
        missing.append(f"{rel}（没钉住：{'、'.join(sorted(absent))}）")
    assert not missing, (
        "这些入口脚本没把 stdout/stderr 都钉成 UTF-8，Windows 上被捕获/重定向时"
        "中文输出会静默丢掉（甚至炸掉父进程的读线程）：\n  "
        + "\n  ".join(missing)
        + "\n**两条流都要钉**——诊断信息全在 stderr，只钉 stdout 会让报文照样消失。"
        "\n照 scripts/build_frontend.py 抬头那段加上：\n"
        "  for _stream in (sys.stdout, sys.stderr):\n"
        '      if hasattr(_stream, "reconfigure"):\n'
        '          _stream.reconfigure(encoding="utf-8", errors="replace")'
    )


def test_the_ci_common_module_still_pins_utf8_at_import_time():
    """上面那条豁免的**前提**：`scripts/ci/_common.py` 在 import 期就钉住 UTF-8。

    十一个 `scripts/ci/` 脚本靠的是 `import _common` 的副作用。那一句一旦被挪进
    函数、改名或删掉，它们会**同时**失去保护，而上面那条门禁**照样绿**——豁免的
    前提失效时没有任何机制会提醒你，所以在这里把前提本身变成一条会红的判据。
    """
    common = _SCRIPTS_DIR / "ci" / "_common.py"
    assert common.is_file(), f"{common} 不在了——上面那条豁免正在放行十一个没人看着的脚本"
    tree = ast.parse(common.read_text(encoding="utf-8"))
    absent = _REQUIRED_STREAMS - _pinned_streams(tree)
    assert not absent, (
        f"_common.py 不再在 import 期钉住 {'、'.join(sorted(absent))} 了——"
        "`import _common` 那条豁免的前提没了。要么把那一句放回模块作用域，"
        "要么删掉豁免、让那十一个脚本各自显式钉一次。"
    )


#: 行为级抽样：**真的用那个编码起一个子进程，量它吐出来的字节**。
#:
#: 源码级那条只证明「那一行在」，证明不了输出真的写得出去（换个写法就漏）。
#: `PYTHONIOENCODING` 正是 CPython 用来设定 stdout 编码的那个开关，与 Windows
#: runner 上管道退回代码页的行为同源——所以这三条**在 macOS/Linux 上就能红**，
#: 不必等 Windows 腿。实测（2026-09-07、macOS）：修之前裸着的那 25 个入口里，
#: 有 20 个连 `--help` 都当场 `UnicodeEncodeError`。
#:
#: 三条各覆盖一种「怎么钉住的」，抽样不是清单：
_CODEPAGE_SAMPLES = [
    # 模块作用域直接钉（本 PR 新加的 25 个都是这个形状）。锚点里那个 `——` 就是
    # #253 上编成 `0x97`、炸掉父进程读线程的那个字符。
    ("scripts/ci/release_blockers.py", "退出条件——系统"),
    # 钉在 main() 里（逃出去的就是这一个，#253 的 46081fce 修的）。
    ("scripts/check_pending_release_notes.py", "待发条目"),
    # 豁免那一档：靠 `import _common` 的 import 期副作用——这条让那个前提**被行为
    # 验证过**，而不只是被静态判据相信。
    ("scripts/ci/lab_preflight.py", "开跑前体检"),
]


@pytest.mark.parametrize("rel,needle", _CODEPAGE_SAMPLES, ids=[r for r, _ in _CODEPAGE_SAMPLES])
def test_script_entry_points_survive_a_windows_codepage(rel, needle):
    """在 cp1252 的 stdout 上跑 `--help`，那句中文必须以 **UTF-8 字节**出现。

    `capture_output` 后**不进文本模式**：要量的是子进程写出去的字节，`text=True`
    会先按我们指定的编码解一遍，把「它写出了什么」换成「我们打算怎么读」。

    `needle` 是这条判据的锚点，取自各自 `--help` 的正文；改了那段措辞就把它一起改。
    """
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}  # 复现 runner 上的默认编码
    r = subprocess.run(
        [sys.executable, str(_SCRIPTS_DIR.parent / rel), "--help"],
        capture_output=True,  # 刻意不给 text/encoding：拿原始字节
        env=env,
        timeout=120,
    )
    err = r.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in r.stderr, f"{rel} 在 cp1252 stdout 上打死了：\n{err}"
    assert r.returncode == 0, f"{rel} --help 退出码 {r.returncode}：\n{err}"
    assert needle.encode("utf-8") in r.stdout, (
        f"{rel} 的 --help 里找不到 {needle!r} 的 UTF-8 字节——"
        "要么它没钉住编码（中文被 replace 成了问号），要么那段措辞改了。\n"
        f"实际前 300 字节：{r.stdout[:300]!r}"
    )


def test_codex_handoff_json_survives_cp1252_stdout():
    """Codex 插件的交接脚本在非 UTF-8 stdout 下必须照样吐出那行 JSON。

    实测（CI 的 windows-latest 腿）：Codex 调这个脚本时 stdout 是管道，Windows 上
    于是退回 cp1252/cp936；输出里有中文（这里走的是「路径不存在」那条），
    第一次 print 直接 UnicodeEncodeError——**调用方看到的是脚本挂了，
    而不是那行说明该怎么修的 JSON**，整条交接在 Windows 上等于不可用。
    """
    repo = Path(__file__).resolve().parent.parent
    script = repo / "codex-plugin/skills/tavotto-figure/scripts/handoff.py"
    r = subprocess.run(
        [sys.executable, str(script), str(repo / "不存在的图.pdf")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )
    assert r.returncode == 2, r.stderr  # 2 = 路径不对，不是 1（崩了）
    assert "路径不存在" in json.loads(r.stdout.strip().splitlines()[-1])["error"]


def test_maintenance_scripts_report_under_cp1252_stdout(tmp_path):
    """两个新维护脚本在非 UTF-8 stdout 下必须照样把结论说出来。

    它们都是**被捕获着调用**的（`tests/test_preflight.py` spawn 校验器、
    CI 的 frontend job 跑画布同步门禁），输出又全是中文。不钉 UTF-8 的话
    Windows 上第一次 print 就 UnicodeEncodeError——退出码变成 1，
    于是「向量对不上」和「画布产物过期」这两个门禁在 Windows 腿上**永远是红的，
    而且红的原因与它们要看护的事毫无关系**。空转的门禁比没有门禁更坏。
    """
    repo = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}

    # 校验器：向量与实现一致时退 0，并把那句中文结论说出来
    r = subprocess.run(
        [sys.executable, str(repo / "scripts/gen_preflight_vectors.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Python 实现一致" in r.stdout

    # 画布同步门禁：--check 不需要 Node，纯指纹比对。**主语是 stdout 编码**，不是产物
    # 在不在：画布不入库（ADR 0043），干净 checkout 上它是「还没构建」（2）。三档结论
    # 都不许死在 UnicodeEncodeError 上，且那句中文真写出来了。
    r = subprocess.run(
        [sys.executable, str(repo / "scripts/build_mcp_widget.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        env=env,
    )
    assert r.returncode in (0, 1, 2), r.stdout + r.stderr
    assert "UnicodeEncodeError" not in r.stderr, r.stderr
    verdict = {0: "画布产物与源码一致", 1: "画布产物过期", 2: "画布产物还没构建"}[r.returncode]
    assert verdict in r.stdout + r.stderr, r.stdout + r.stderr


def test_widget_fingerprint_is_the_same_on_windows_and_posix():
    """画布同步门禁的指纹**必须跨平台一致**，否则它在 Windows 腿上永远是红的。

    CI 的 windows-latest 腿实测（本 PR 连撞两轮），三处差异各占一份：

      * **路径分隔符**——`str(Path("web/src/a.ts"))` 在 Windows 上是
        `web\\src\\a.ts`；
      * **行尾**——GitHub 的 Windows runner 默认 `core.autocrlf=true`，
        检出的文本文件是 CRLF；
      * **遍历顺序**——`sorted(Path)` 在 Windows 上比的是**小写化**后的字符串
        （大小写不敏感），`Zebra.ts` 与 `apple.ts` 的先后在两个平台正好相反。

    「永远红的门禁」与「空转的门禁」一样坏：它报的不是它要看护的那件事，
    看的人学会的是忽略它。

    这条在 macOS/Linux 上照样跑得出来——`PureWindowsPath` 是纯路径，
    不像 `WindowsPath` 那样在别的平台上构造就抛 UnsupportedOperation。
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import build_mcp_widget

    # 一份「Windows 视角」：反斜杠 + CRLF + 大小写不敏感的那个顺序
    windows = build_mcp_widget.digest(
        [
            (PureWindowsPath(r"web\src\lib\apple.ts"), b"a\r\nb\r\n"),
            (PureWindowsPath(r"web\src\lib\Zebra.ts"), b"z\r\n"),
        ]
    )
    # 一份「POSIX 视角」：正斜杠 + LF + 大小写敏感的那个顺序
    posix = build_mcp_widget.digest(
        [
            (PurePosixPath("web/src/lib/Zebra.ts"), b"z\n"),
            (PurePosixPath("web/src/lib/apple.ts"), b"a\nb\n"),
        ]
    )
    assert windows == posix, "同一份源码在两个平台上算出了不同的指纹"


def test_widget_fingerprint_still_notices_a_real_change():
    """上一条是「别乱报」，这条是「别不报」——规范化不能规范到什么都一样。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import build_mcp_widget

    base = [(PurePosixPath("web/src/a.ts"), b"x\n")]
    assert build_mcp_widget.digest(base) != build_mcp_widget.digest(
        [(PurePosixPath("web/src/a.ts"), b"y\n")]
    ), "内容变了却算出同一个指纹"
    assert build_mcp_widget.digest(base) != build_mcp_widget.digest(
        [(PurePosixPath("web/src/b.ts"), b"x\n")]
    ), "文件名变了却算出同一个指纹"


def test_codex_handoff_pins_utf8_on_every_decoding_spawn():
    """它读的是 `tavotto open` 的中文 JSON 与用户脚本的 traceback。

    `text=True` 不钉 encoding 就跟随系统区域编码，cp936 下解码当场抛——
    与 `test_every_backend_subprocess_that_decodes_pins_utf8` 同一条纪律，
    只是那条只扫 engine/ 与 app.py，够不到插件目录。
    """
    repo = Path(__file__).resolve().parent.parent
    script = repo / "codex-plugin/skills/tavotto-figure/scripts/handoff.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    checked = 0
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "run"
        ):
            continue
        kwargs = {kw.arg for kw in node.keywords}
        if "text" not in kwargs:
            continue  # 只看 returncode 的那次不解码
        assert "encoding" in kwargs and "errors" in kwargs, (
            f"handoff.py 第 {node.lineno} 行 text=True 却没钉 encoding/errors"
        )
        checked += 1
    assert checked >= 2, "一处都没扫到 = 匹配逻辑坏了，别让空断言冒充通过"


def test_runtime_build_log_survives_cp1252_stdout():
    """runtime 构建脚本的日志带「↓」（U+2193）；Windows 上管道 stdout 默认
    cp1252/cp936，第一条下载日志就 UnicodeEncodeError 打死整个构建
    （GitHub CI windows-exe-smoke 实测）。log() 必须自己兜底。"""
    scripts = Path(__file__).resolve().parent.parent / "scripts"
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "import build_worker_runtime as brt; brt.log('↓ https://example.invalid')",
            str(scripts),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )
    assert r.returncode == 0, r.stderr


# ---------------- AI CLI 的 Windows 落点 --------------------------------------


def test_cli_search_dirs_cover_windows_install_locations(monkeypatch):
    """Windows 上 PATH 最不可靠：npm 全局目录要重开终端才进 PATH，从桌面
    快捷方式启动的进程拿到的又是启动那一刻的旧环境块。"""
    monkeypatch.setattr(os, "name", "nt", raising=False)
    locs = ai_agents.search_locations("codex")
    dirs = " | ".join(loc.path for loc in locs).lower()
    assert "npm" in dirs
    # 微软商店版 codex 的真身在受 ACL 保护的 WindowsApps 包体里，
    # 能用的入口是这个执行别名目录——少了它，商店版就是「系统找不到」
    assert "microsoft\\windowsapps" in dirs
    assert "winget" in dirs and "scoop" in dirs
    # 来源标签要如实分辨这几类落点（详情页的诊断区按来源解释「从哪找到的」）
    by_source = {loc.source for loc in locs}
    assert {"npm_global", "windows_alias", "common_location"} <= by_source


def test_npm_cmd_shim_resolves_to_real_executable(tmp_path, monkeypatch):
    """npm 装出来的是 `codex.cmd` 外壳，经 cmd.exe 中转会吃掉提示词里的
    `%`、`&`、`^`、`<`、`>`、`|`——中文提示里写个「透明度调到 50%」就够出事。
    外壳里指向的原生 exe 拿出来直接跑，整类问题消失。"""
    pkg = tmp_path / "node_modules" / "@openai" / "codex" / "bin"
    pkg.mkdir(parents=True)
    exe = pkg / "codex.exe"
    exe.write_bytes(b"MZ")
    shim = tmp_path / "codex.cmd"
    shim.write_text(
        '@ECHO off\r\n"%dp0%\\node_modules\\@openai\\codex\\bin\\codex.exe" %*\r\n',
        encoding="utf-8",
    )
    assert ai_agents.resolve_shim(str(shim)) == [str(exe.resolve())]


def test_plain_executable_is_not_treated_as_shim(tmp_path):
    """真正的可执行文件不该被当成外壳去解析。"""
    exe = tmp_path / "codex.exe"
    exe.write_bytes(b"MZ")
    assert ai_agents.resolve_shim(str(exe)) is None


def test_executable_bit_gate_is_a_noop_on_windows(tmp_path, monkeypatch):
    """Windows 没有可执行位语义：`os.access(X_OK)` 对任何存在的文件都为真。

    自定义可执行文件的校验里那道「可执行位」闸因此在 Windows 上**等于没有**
    ——这不是缺陷，是那个平台上没东西可查。真正兜底的是「拿它跑一次
    `--version`」，两个平台上都是它说了算。

    这条用例是 PR #128 在 merge queue 的 windows-latest 腿上红出来的：
    原来的断言（无可执行位 → 拒）写的是 POSIX 语义，在 Windows 上必红。
    修法不是把断言删掉，而是把**两边各自的真实行为**都钉住。
    """
    from tavotto.engine import ai_agents as agents

    codex = agents.get_agent("codex")
    plain = tmp_path / "codex"
    plain.write_text("不是可执行文件", encoding="utf-8")
    try:
        plain.chmod(0o644)  # POSIX 上摘掉可执行位；Windows 上无效
    except OSError:
        pass

    # 模拟 Windows：X_OK 恒真
    monkeypatch.setattr(agents.os, "access", lambda *a, **k: True)
    monkeypatch.setattr(agents, "probe_version_detailed", lambda argv: (None, "launch_failed"))
    res = agents.validate_executable(codex, str(plain))
    # 那道闸放行了，但结论一样是「拒」——由启动验证兜住
    assert res.argv is None and res.error == "launch_failed"

    # 反过来：真能起来的就该过（否则这条用例用「恒拒」也能假绿）
    monkeypatch.setattr(agents, "probe_version_detailed", lambda argv: ("codex-cli 1.0", None))
    ok = agents.validate_executable(codex, str(plain))
    assert ok.argv is not None and ok.version == "codex-cli 1.0"


def test_capabilities_tells_where_it_looked_when_missing(monkeypatch):
    """没找到 CLI 时要说清「找过哪些地方」。干甩一句「未安装」的结果是
    用户明明装了却无从下手（朋友的商店版 codex 就是这样）。"""
    monkeypatch.setattr(ai_agents, "candidates", lambda agent, override=None: [])
    monkeypatch.setattr(ai_agents, "_run_probe", lambda argv, timeout=10: None)
    ai_bridge.invalidate_capabilities()
    caps = ai_bridge.capabilities(refresh=True)
    assert [a["id"] for a in caps["agents"]] == ["codex", "claude"]
    for info in caps["agents"]:
        assert info["installed"] is False
        assert info["state"] == "not_installed"  # 没装不是「坏了」
        assert info["diagnostics"]["searched"], "必须报出找过的目录"
    ai_bridge.invalidate_capabilities()


# ---------------- 渲染解释器探测 ----------------------------------------------


def test_worker_python_candidates_cover_common_windows_installs(monkeypatch):
    """python.org、conda、以及 PATH 里的 python 都要在候选里。
    独立应用没有「自己的解释器」可用，全靠这份清单把用户已有环境翻出来。"""
    monkeypatch.setattr(os, "name", "nt", raising=False)
    monkeypatch.setattr(sys, "platform", "win32", raising=False)
    monkeypatch.setattr(pool, "is_frozen", lambda: True)
    # 用户配置的读取会经 pathlib（config_dir 在 nt 分支上构造 WindowsPath），
    # 这里测的是候选清单本身，把它短路掉
    monkeypatch.setattr(pool.config, "worker_python", lambda: None)
    # shutil.which 在 os.name 被改成 nt 之后会去调只有 Windows 才有的 _winapi
    monkeypatch.setattr(pool.shutil, "which", lambda *a, **k: None)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\u\AppData\Local")
    # glob 命中与否取决于跑测试的这台机器，所以盯的是「有没有去这些地方找」
    probed: list[str] = []
    monkeypatch.setattr(pool, "_glob", lambda pat: probed.append(pat) or [])

    cands = " | ".join(c for c in pool._candidate_pythons() if c).lower()
    assert "anaconda3" in cands and "miniconda3" in cands  # conda
    globbed = " | ".join(probed).lower()
    assert r"programs\python" in globbed  # python.org 安装器
    assert globbed.count("python*") >= 2  # 还兜了 C:\ 根


def test_frozen_app_never_probes_its_own_executable(monkeypatch):
    """打包成独立应用时 sys.executable 是 Tavotto 自己，不是解释器。
    拿它去 `-c "import matplotlib"` 会以莫名其妙的参数把应用再启动一次。"""
    monkeypatch.setattr(pool, "is_frozen", lambda: True)
    assert sys.executable not in pool._candidate_pythons()
    monkeypatch.setattr(pool, "is_frozen", lambda: False)
    assert sys.executable in pool._candidate_pythons()


# ---------------- 一键诊断包 --------------------------------------------------


def test_diagnostics_bundle_redacts_secrets_and_home(client, tmp_path, monkeypatch):
    """诊断包会被用户贴进 issue 或发到群里：密钥和个人目录一个都不许漏。"""
    import io
    import zipfile

    from tavotto.engine import ai_providers, diagnostics

    ai_providers.save(
        {
            "label": "Kimi",
            "agent": "claude",
            "api_key": "sk-abcdef123456",
            "base_url": "https://api.moonshot.cn/anthropic",
        }
    )
    monkeypatch.setattr(
        diagnostics,
        "_log_tail",
        lambda n=400: [
            f"用户目录 {os.path.expanduser('~')}/paper",
            "Authorization: Bearer sk-abcdef123456",
        ],
    )

    resp = client.get("/api/diagnostics/bundle")
    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(resp.data))
    assert set(z.namelist()) >= {"report.json", "app.log", "README.txt"}

    blob = "\n".join(z.read(n).decode("utf-8") for n in z.namelist())
    assert "sk-abcdef123456" not in blob  # 密钥
    assert os.path.expanduser("~") not in blob  # 个人主目录
    report = json.loads(z.read("report.json"))
    assert report["tavotto"]["version"]
    assert "platform" in report["system"]
    assert report["ai_endpoints"][0]["has_key"] is True  # 有没有 key 要报，key 本身不报


def test_diagnostics_bundle_survives_missing_log(client, monkeypatch):
    """日志文件还没生成时也要出得来包——排障工具自己不能先炸。"""
    from tavotto.engine import diagnostics

    monkeypatch.setattr(diagnostics, "_log_path", lambda: Path("/nonexistent/app.log"))
    assert client.get("/api/diagnostics/bundle").status_code == 200


# ---------------- 内置渲染 runtime（Windows 桌面版）----------------------------
#
# 「干净的 Windows 电脑上装完就能渲染」是产品承诺，而验证它的地方只有 CI 的
# Windows runner。下面这些是**不需要真 Windows 也能钉死**的部分——恰好也是
# 历来最容易出错的部分：路径解析在非目标平台上直接崩、`._pth` 写成正斜杠、
# 往安装目录里写缓存。


def test_runtime_path_logic_never_instantiates_a_foreign_pathlib():
    """`Path(...)` 按 os.name 分派 Posix/Windows 实现，在另一个平台上构造
    直接抛 UnsupportedOperation——真踩过：加了内置 runtime 之后，
    两个「模拟 Windows」的老用例当场全红。

    engine/runtime.py 的定位逻辑因此全程 os.path 拼字符串。这条用例盯住它，
    别哪天有人图省事又把 pathlib 写回去。
    """
    from tavotto.engine import runtime as rt

    src = Path(rt.__file__).read_text(encoding="utf-8")
    body = src.split("# 定位", 1)[1].split("# manifest", 1)[0]
    # 只看真代码：注释和 docstring 里当然要提到 Path(...) 说明为什么不用它
    code = "\n".join(
        ln for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    )
    assert "Path(" not in code, "定位逻辑里不允许出现 pathlib"

    # 直接验行为：把 os.name 改成 nt，整条链路都不许炸
    import os as _os

    old = _os.name
    try:
        _os.name = "nt"
        rt._candidate_roots()
        rt.status()
        assert rt.runtime_python(r"C:\Tavotto\runtime").endswith(r"\python.exe")
    finally:
        _os.name = old


def test_bundled_runtime_lives_under_the_onedir_internal_folder(tmp_path, monkeypatch):
    """PyInstaller onedir 的布局是 `Tavotto.exe` + `_internal\\`，
    spec 的 datas 落在 `_internal\\runtime`。安装程序按 recursesubdirs 收，
    免安装 zip 直接打包整个目录——两条发行路径都指望这个落点。"""
    import json as _json

    from tavotto.engine import runtime as rt

    internal = tmp_path / "_internal" / "runtime"
    internal.mkdir(parents=True)
    # 解释器落点必须问 runtime_python()：Windows 是 runtime\python.exe，
    # POSIX 是 runtime/bin/python3。以前硬编码 bin/python3，这个「Windows
    # 回归」用例反而只在 macOS/Linux 上绿——真 Windows 上一跑就穿帮。
    py = Path(rt.runtime_python(str(internal)))
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("#!/bin/sh\n")
    (internal / "runtime-manifest.json").write_text(
        _json.dumps(
            {"schema": 1, "python": {"version": "3.13.15"}, "packages": {"numpy": "2.5.2"}}
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(rt, "is_frozen", lambda: True)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Tavotto.exe"))
    assert rt.runtime_root() == str(internal)


def test_bundled_worker_writes_no_cache_into_the_install_directory(monkeypatch):
    """安装目录常在 `C:\\Program Files\\Tavotto`（普通用户没写权限），
    而 Python 默认会往 site-packages 旁边写 __pycache__、matplotlib 会往
    `~/.matplotlib` 写字体缓存。前者会报权限错，后者卸载后留垃圾。"""
    from tavotto.engine import config as cfg, runtime as rt

    # 真正的保证是命令行的 -B：embeddable 靠 ._pth 定路径，而 CPython 找到
    # ._pth 就 use_environment = 0，PYTHON* 那条路在这里不可靠
    assert "-B" in rt.child_args()
    env = rt.child_env({"PATH": r"C:\Windows\system32"})
    data = str(cfg.data_dir())
    # MPLCONFIGDIR 不是 PYTHON* 变量，matplotlib 直接读 os.environ，一定生效
    assert env["MPLCONFIGDIR"].startswith(data)
    assert env["PATH"] == r"C:\Windows\system32", "不该动用户原有的 PATH"


def test_windows_desktop_missing_runtime_says_reinstall_not_install_python(tmp_path, monkeypatch):
    """朋友那台机器上如果 runtime 没打进去，弹「请先安装 Python 3.10 以上」
    是纯粹的误导——他什么都没做错，是我们的包不完整。"""
    from tavotto.engine import runtime as rt

    monkeypatch.setattr(rt, "is_frozen", lambda: True)
    monkeypatch.setattr(pool, "is_frozen", lambda: True)
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Tavotto.exe"))
    monkeypatch.delenv("TAVOTTO_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(pool, "_prioritized_candidates", lambda: [])
    pool.reset_worker_python()
    try:
        with pytest.raises(pool.WorkerError) as exc:
            pool.find_worker_python()
        assert exc.value.code == rt.CODE_MISSING
        assert "Python 3.10" not in str(exc.value)
    finally:
        pool.reset_worker_python()


# ---------------- 子进程卫生：黑框与解码 --------------------------------------
#
# 桌面版是 GUI 子系统进程（console=False），自己没有控制台。它每 spawn 一个
# 控制台子系统的子进程（python.exe / pip / codex），Windows 就现分配一个新
# 控制台并显示出来——用户每渲染一张图都看见黑框闪一下。macOS 上完全看不到
# 这个现象，所以只能靠静态扫描钉死。


def _subprocess_spawns(path: Path) -> list[tuple[str, int, ast.Call]]:
    """文件里所有 `subprocess.Popen` / `subprocess.run` 调用节点。

    连 `import subprocess as sp` 这种别名一起认——只匹配字面量 `subprocess.`
    的话，换个写法就能绕过这条用例，那它就白写了。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = {"subprocess"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "subprocess":
                    aliases.add(a.asname or a.name)

    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("Popen", "run")
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in aliases
        ):
            found.append((f"{path.name}:{node.lineno}", node.lineno, node))
    return found


def _spawn_sites() -> list[tuple[str, ast.Call]]:
    """全后端（engine/ 各模块 + app.py）的 spawn 点。

    app.py 必须一起扫：审计只点了 engine/ 的六处，而 `/api/diagnostics` 里
    还藏着第七处（`import subprocess as sp` 的别名写法）——正是「只扫一个
    目录」这种局部视野让它漏了两轮。
    """
    engine = Path(pool.__file__).parent
    files = sorted(engine.glob("*.py")) + [Path(m.__file__)]
    return [(where, call) for py in files for where, _lineno, call in _subprocess_spawns(py)]


#: `creationflags` 允许的两个值——**闭集**。每个 spawn 必须说清自己属于哪一类：
#:
#: * `CREATE_NO_WINDOW` —— **GUI 拥有的隐藏子进程**（桌面版起 python/pip/codex）。
#:   不传就是用户可见的黑框；
#: * `INHERIT_CONSOLE` —— **CLI 拥有的控制台子进程**（`tavotto run` 起用户的
#:   Python，ADR 0021 §1）。它必须留在用户的终端上，加 `CREATE_NO_WINDOW`
#:   会让 `input()` 当场 EOF、Ctrl+C 送不到。
#:
#: 值都是 0（非 Windows）/ 一个是 0（`INHERIT_CONSOLE` 在所有平台都是 0），
#: 所以这条判据**不改变任何运行时行为**——它要的是"源码里写得出这个 spawn
#: 属于哪一类"。
#: 判据按**常量名**判（`value.rsplit(".", 1)[-1]`），不按整串：模块别名各处
#: 不同（`runtime.` / `engine_runtime.` / 裸名），把别名也钉进闭集只会让这条
#: 用例在下一次改 import 时假红。
#: * `CREATE_NEW_CONSOLE` —— **要让用户看见并操作的新控制台**（官方登录按钮在 Windows 上
#:   为 `claude auth login` 开的窗口）；全仓库只许 `ai_bridge.py` 一处，见下面的钉子。
_ALLOWED_CREATIONFLAGS = {"CREATE_NO_WINDOW", "INHERIT_CONSOLE", "CREATE_NEW_CONSOLE"}
#: 只认**具名常量**（可带模块前缀）。字面量 `0`、`A | B` 这类表达式一律拒——
#: 那是绕过声明的写法。
_CREATIONFLAGS_SHAPE = re.compile(r"^(?:\w+\.)?[A-Z_]+$")


def test_every_backend_subprocess_declares_its_console_ownership():
    """每个 spawn 都必须传 `creationflags`，而且只能是那两个具名常量之一。

    原来这条只要求"传了 creationflags"，因为那时后端只有一类子进程：桌面版
    起的隐藏子进程，漏传 = 用户可见的黑框（审计当时六处漏传，外加 app.py 里
    没点出来的第七处）。

    2026-08-28 多了第二类：`tavotto run` 起的**用户自己的 Python**，它跑在
    用户的终端里，加 `CREATE_NO_WINDOW` 恰恰是**错的**。所以判据从"传了没有"
    升级成"**声明的是哪一类**"——两类都写得出名字，谁都不能靠"漏传"或者
    "抄了旁边那一行"蒙混过去。

    这不是给新代码开豁免：`INHERIT_CONSOLE` 的值就是 0，与"不传"运行时等价；
    它买到的是**可读性与可审查性**——下一个人在一个 GUI 路径里看到
    `INHERIT_CONSOLE` 会知道那不对，而看到一个空白的 kwargs 不会。
    """
    checked, console_owned, visible_console = [], [], []
    for where, call in _spawn_sites():
        kwargs = {kw.arg: ast.unparse(kw.value) for kw in call.keywords if kw.arg}
        assert "creationflags" in kwargs, (
            f"{where} 的 subprocess 调用漏了 creationflags——"
            "GUI 拥有的子进程用 CREATE_NO_WINDOW，CLI 拥有的用 INHERIT_CONSOLE"
        )
        value = kwargs["creationflags"]
        assert _CREATIONFLAGS_SHAPE.match(value), (
            f"{where} 的 creationflags={value!r} 不是具名常量——"
            "只认 CREATE_NO_WINDOW / INHERIT_CONSOLE（可带模块前缀）"
        )
        assert value.rsplit(".", 1)[-1] in _ALLOWED_CREATIONFLAGS, (
            f"{where} 的 creationflags={value!r} 不在闭集里 {sorted(_ALLOWED_CREATIONFLAGS)}"
        )
        checked.append(where)
        if value.endswith("INHERIT_CONSOLE"):
            console_owned.append(where)
        if value.endswith("CREATE_NEW_CONSOLE"):
            visible_console.append(where)
    # 一个都没扫到 = 匹配逻辑坏了，别让空断言冒充通过
    assert len(checked) >= 10, f"只扫到 {checked}，AST 匹配逻辑可能失效了"
    # **CLI 拥有的那一类只有一处**：`tavotto run` 起用户的 Python。多出来一处
    # 就要有人解释为什么——这不是可以顺手复制的写法。
    assert [w.split(":")[0] for w in console_owned] == ["runcli.py"], console_owned
    # **用户可见的新控制台同样只有一处**：官方登录按钮的 Windows 终端（ai_bridge）。
    assert [w.split(":")[0] for w in visible_console] == ["ai_bridge.py"], visible_console


def test_the_user_python_is_never_detached_from_the_terminal():
    """反方向：`tavotto run` 起的用户 Python **绝不能**带 `CREATE_NO_WINDOW`。

    上面那条防的是"漏了声明"；这条防的是"有人好心把它'修'成和别处一样"。
    Windows 上加了它的表现全都是静默的：`input()` 立刻 EOF、Ctrl+C 送不到、
    `print` 去了一个没人看的地方——而 macOS 上一切正常，看不出来。
    """
    from tavotto.engine import runcli

    src = Path(runcli.__file__).read_text(encoding="utf-8")
    body = src.split("def _spawn_user_python", 1)[1].split("\ndef ", 1)[0]
    body = body.split('"""', 2)[-1]  # docstring 里恰恰会解释"为什么不用它"
    assert "CREATE_NO_WINDOW" not in body, (
        "tavotto run 起的用户 Python 带上了 CREATE_NO_WINDOW——"
        "那会把它从用户的终端上摘下来（ADR 0021 §1）"
    )
    assert "INHERIT_CONSOLE" in body


def test_every_backend_subprocess_that_decodes_pins_utf8():
    """凡是 `text=True` 的 spawn 都要钉死 UTF-8。

    不钉就跟随系统区域编码，cp936 下读到中文路径 / pip 进度条 / worker 回来的
    µ、⁻¹ 直接抛 UnicodeDecodeError。`text=True` 才需要——不解码的调用
    （只看 returncode）拿的是 bytes，钉了反而是噪音。
    """
    for where, call in _spawn_sites():
        kwargs = {kw.arg for kw in call.keywords}
        if "text" not in kwargs and "universal_newlines" not in kwargs:
            continue
        assert "encoding" in kwargs and "errors" in kwargs, (
            f"{where} 用了 text=True 却没钉 encoding/errors，cp936 下会解码失败"
        )


def test_create_no_window_has_exactly_one_definition():
    """常量散成好几份就会各自漂移（ai_bridge 曾自带一份）。

    唯一出处是 runtime.py——CLAUDE.md 把它定为 Windows 平台判断的唯一出处。
    """
    from tavotto.engine import runtime as rt

    engine = Path(pool.__file__).parent
    definers = [
        py.name
        for py in sorted(engine.glob("*.py"))
        if any(
            ln.startswith("CREATE_NO_WINDOW") for ln in py.read_text(encoding="utf-8").splitlines()
        )
    ]
    assert definers == ["runtime.py"], f"重复定义：{definers}"

    # 值本身：Windows 上是 CREATE_NO_WINDOW，别处必须是 0（等同于不传）
    expected = 0x08000000 if os.name == "nt" else 0
    assert rt.CREATE_NO_WINDOW == expected


def test_upgrade_pins_utf8_so_pip_output_cannot_explode(monkeypatch):
    """cp936 环境下 pip 的输出（进度条、中文路径）用系统编码一解码就抛
    UnicodeDecodeError，而 apply_upgrade 只接 OSError/TimeoutExpired——
    异常会原样逃出去变成 500，用户点「立即升级」拿到一串 traceback。
    """
    from tavotto.engine import updater

    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(updater, "_fetch_latest_release", lambda: None)
    monkeypatch.setattr(updater, "upgrade_command", lambda r: ["pip", "install", "-U", "x"])
    monkeypatch.setattr(updater.subprocess, "run", fake_run)

    out = updater.apply_upgrade()
    assert out["ok"] is True and out["restart_required"] is True
    assert seen.get("encoding") == "utf-8"
    assert seen.get("errors") == "replace"


# ---------------- 换名盖不掉正被读的文件（os.replace → WinError 5） ----------


def test_render_cache_yields_when_the_target_is_locked_by_a_reader(tmp_path, monkeypatch):
    """Windows：目标正被 `send_file` 读着时 `os.replace` 报 WinError 5。

    POSIX 的 rename 盖得掉一个开着的文件，Windows 盖不掉（werkzeug 的
    `open(path, "rb")` 没带 FILE_SHARE_DELETE）。真机现象：16 个并发
    `/api/render` 撞一次就有人拿到 500，而图其实好好地躺在磁盘上。
    U10 起这条路是 `rendercore.preview.PreviewCache`（ADR 0072）；退让的纪律一字不变。
    """
    pytest.importorskip("pypdfium2", reason="RenderCore 依赖未装（not_run，不是绿）")
    from tavotto.rendercore import facade, preview as rc_preview, renderhost

    figs = _figs(tmp_path)
    src = figs / "Fig1.pdf"
    facade.reset_for_tests()
    try:
        cache = facade.preview_cache(m.CACHE_DIR)
        cached = cache.get("Fig1.pdf", src, 200)  # 先有一份完整的
        good = cached.read_bytes()
        assert good.startswith(b"\x89PNG\r\n\x1a\n")

        def denied(_a, _b):
            raise PermissionError(5, "Access is denied")

        monkeypatch.setattr(rc_preview.os, "replace", denied)
        cache._write(src, 200, cached, transparent=False, page=0)  # 退让，不许抛
        assert cached.read_bytes() == good, "已经在那儿的同一张图不该被动过"
        assert not list(m.CACHE_DIR.glob("*.part.png")), "临时文件必须清掉"
    finally:
        facade.reset_for_tests()
        renderhost.shutdown_shared()


def test_a_replace_that_never_succeeds_still_fails_loudly(tmp_path, monkeypatch):
    """退让只对「目标已经是同一张完整的图」成立。

    目标不存在还一直换不过去 = 真出事了（盘满、权限、杀毒软件锁着临时文件），
    这时**必须如实抛出**——伪装成成功，用户得到的是一个永远画不出来的面板。
    """
    pytest.importorskip("pypdfium2", reason="RenderCore 依赖未装（not_run，不是绿）")
    from tavotto.rendercore import facade, preview as rc_preview, renderhost

    figs = _figs(tmp_path)
    m.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = m.CACHE_DIR / "never-lands.png"
    facade.reset_for_tests()
    try:
        cache = facade.preview_cache(m.CACHE_DIR)
        monkeypatch.setattr(rc_preview, "_REPLACE_BACKOFF_S", 0.0)  # 别让重试拖慢测试
        monkeypatch.setattr(
            rc_preview.os,
            "replace",
            lambda _a, _b: (_ for _ in ()).throw(PermissionError(5, "Access is denied")),
        )
        with pytest.raises(PermissionError):
            cache._write(figs / "Fig1.pdf", 200, cached, transparent=False, page=0)
        assert not list(m.CACHE_DIR.glob("*.part.png")), "失败路径也不许留临时文件"
    finally:
        facade.reset_for_tests()
        renderhost.shutdown_shared()


# ---------------- 会话记录正被恢复列表读着 ----------------


@pytest.mark.parametrize("release_reader", [True, False], ids=["released", "still-open"])
@pytest.mark.parametrize(
    "native",
    [
        False,
        pytest.param(
            True, marks=pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
        ),
    ],
    ids=["simulated", "native"],
)
def test_session_save_with_open_reader(client, tmp_path, monkeypatch, native, release_reader):
    from tavotto.engine import layoutsession

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "layouts" / "_autosave")
    route = "/api/layout-session/last"
    assert client.put(route, json={"doc_id": "d_old", "name": "old"}).status_code == 200
    state = layoutsession.state_path()
    before = state.read_bytes()
    backup_before = layoutsession.backup_path().read_bytes()
    real_replace = os.replace
    denied = []

    with state.open("rb") as reader:

        def replace(src, dst):
            if Path(dst) != state:
                return real_replace(src, dst)
            try:
                if not native and not reader.closed:
                    exc = PermissionError(errno.EACCES, "open reader denies replacement")
                    exc.winerror = 32
                    raise exc
                return real_replace(src, dst)
            except PermissionError as exc:
                assert exc.winerror in (5, 32, 33)
                assert state.read_bytes() == before
                denied.append(src)
                if release_reader:
                    reader.close()
                raise

        monkeypatch.setattr(os, "replace", replace)
        response = client.put(route, json={"doc_id": "d_new", "name": "new"})

    assert denied, "replacement must meet the held read handle"
    view = client.get("/api/layout-session").get_json()
    if release_reader:
        assert response.status_code == 200, response.get_json()
        assert len(denied) == 1
        assert view["pending"]["doc_id"] == "d_new"
        assert layoutsession.backup_path().read_bytes() == state.read_bytes()
    else:
        assert response.status_code == 503, response.get_json()
        assert response.get_json()["code"] == "session_unavailable"
        assert len(denied) > 1
        assert view["pending"]["doc_id"] == "d_old"
        assert state.read_bytes() == before
        assert layoutsession.backup_path().read_bytes() == backup_before
    assert not list(state.parent.glob("*.tmp"))


# ---------------- 项目切换时 config.json 正被普通读句柄占着 ----------------


_CONFIG_READER_MODES = [
    "synthetic",
    pytest.param(
        "native",
        marks=pytest.mark.skipif(os.name != "nt", reason="真实 Windows 文件共享语义"),
    ),
]


def _config_replace_observer(monkeypatch, reader, mode, failures, on_denied=lambda: None):
    """native 只观察真正的 replace；synthetic 只在普通读句柄还开着时注入 WinError 32。

    不在观察器里重试或假造成功：释放句柄之后能否重新发布，只由产品代码决定。
    """
    target = engine_config.config_path()
    original_replace = Path.replace

    def observed(source, destination):
        if Path(destination) != target:
            return original_replace(source, destination)
        try:
            if mode == "synthetic" and not reader.closed:
                error = PermissionError(errno.EACCES, "config reader denies replacement")
                error.winerror = 32
                raise error
            return original_replace(source, destination)
        except PermissionError as error:
            failures.append(error)
            on_denied()
            raise

    monkeypatch.setattr(Path, "replace", observed)


def _seed_project_open_settings(target, other):
    with engine_config.transaction() as cfg:
        cfg["pinned_projects"] = [{"path": str(other), "name": "Keep this pin"}]
        cfg["projects"][str(target)] = {"allow_write_back": False}
        cfg["updates"] = {"auto_check": False}
        cfg["telemetry"] = {"consent": "denied"}


@pytest.mark.parametrize("mode", _CONFIG_READER_MODES)
@pytest.mark.parametrize("close_while_waiting", [False, True], ids=["still-open", "closed"])
def test_project_reopen_waits_for_config_reader(
    client, tmp_path, monkeypatch, mode, close_while_waiting
):
    """已打开项目的真实 HTTP 请求遇到短暂读句柄，应在同一次请求中完成落盘。

    native 必须先量到操作系统自己的共享拒绝；屏障控制释放时刻，不靠睡眠碰运气。
    baseline 在释放后仍回 400，修复必须自己重试并真正写入最近列表。
    """
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    target_id = client.post("/api/projects/open", json={"path": str(target)}).json["id"]
    other_id = client.post("/api/projects/open", json={"path": str(other)}).json["id"]
    _seed_project_open_settings(target, other)
    path = engine_config.config_path()
    before = path.read_bytes()
    failures, responses = [], []
    denied, released = threading.Event(), threading.Event()

    def on_denied():
        denied.set()
        if not released.wait(10):
            raise TimeoutError("test did not release the config reader")

    def reopen():
        with m.app.test_client() as request_client:
            responses.append(
                request_client.post(
                    "/api/projects/open", query_string={"pj": other_id}, json={"path": str(target)}
                )
            )

    thread = threading.Thread(target=reopen, daemon=True)
    reader = path.open("rb")  # Windows: ordinary CPython read handle, no FILE_SHARE_DELETE.
    try:
        _config_replace_observer(monkeypatch, reader, mode, failures, on_denied)
        thread.start()
        assert denied.wait(10), "the first real/synthetic replace never met the held reader"
        assert path.read_bytes() == before, "failed replacement changed the old JSON"
        if close_while_waiting:
            # 另一个标签页在配置写入屏障处关掉目标；恢复后不许把已关闭 pid 发布成默认。
            assert client.post("/api/projects/close", json={"id": target_id}).json["ok"] is True
    finally:
        reader.close()
        released.set()
        thread.join(10)
    assert not thread.is_alive(), "project open failed to finish after the reader closed"
    assert len(failures) == 1
    assert failures[0].winerror in (5, 32, 33), repr(failures[0])
    response = responses[0]
    if close_while_waiting:
        assert response.status_code == 400, response.json
        assert response.json["code"] == "open_project_failed"
        assert "项目已关闭" in response.json["params"]["reason"]
        assert target_id not in m.PROJECTS
        assert m.DEFAULT_PROJECT == other_id
        assert client.get("/api/project").json["id"] == other_id
    else:
        assert response.status_code == 200, response.json
        assert response.json["id"] == target_id and response.json["reused"] is True
        assert m.DEFAULT_PROJECT == target_id
    after = json.loads(path.read_bytes())
    assert after.pop("recent_projects")[0]["path"] == str(target)
    previous = json.loads(before)
    previous.pop("recent_projects")
    assert after == previous, "retry lost unrelated settings"
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("mode", _CONFIG_READER_MODES)
@pytest.mark.parametrize("reused", [True, False], ids=["reopen", "first-open"])
def test_project_open_config_denial_preserves_identity(client, tmp_path, monkeypatch, mode, reused):
    """句柄一直不释放：必须有限次失败，旧 JSON / 默认项目 / 已打开 ctx 都原样保留。"""
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    if reused:
        client.post("/api/projects/open", json={"path": str(target)})
    other_id = client.post("/api/projects/open", json={"path": str(other)}).json["id"]
    _seed_project_open_settings(target, other)
    path = engine_config.config_path()
    before, contexts = path.read_bytes(), dict(m.PROJECTS)
    failures = []
    with path.open("rb") as reader:
        _config_replace_observer(monkeypatch, reader, mode, failures)
        response = client.post(
            "/api/projects/open", query_string={"pj": other_id}, json={"path": str(target)}
        )
    assert response.status_code == 400, response.json
    assert response.json["code"] == "open_project_failed"
    assert response.json["params"]["reason"] == str(failures[-1])
    assert path.read_bytes() == before, "persistent denial must preserve every config byte"
    assert not list(path.parent.glob("*.tmp")), "failed config save leaked a temporary file"
    assert m.DEFAULT_PROJECT == other_id, "failed open switched the backend default project"
    assert m.PROJECTS == contexts, "failed first open published a project context"
    for query in ({}, {"pj": other_id}):
        assert client.get("/api/project", query_string=query).json["id"] == other_id
    assert len(failures) == 5, "sharing denial must exhaust the bounded replace attempts"


@pytest.mark.parametrize("mode", _CONFIG_READER_MODES)
def test_concurrent_first_open_keeps_watcher_on_published_context(
    client, tmp_path, monkeypatch, mode
):
    """A 等配置读句柄时 B 也打开同一项目；倒序启动不能把 watcher 绑到被覆盖的 ctx。"""
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    client.post("/api/projects/open", json={"path": str(other)})
    target_id = m._project_id(target)
    contexts, started, failures, responses = [], [], [], {}
    denied, released = threading.Event(), threading.Event()
    second_touch, first_start, release_start = (threading.Event() for _ in range(3))
    original_seed = m.engine_refresh.seed_state
    original_touch = engine_config.touch_recent
    original_start = project_watch.start

    def seed(ctx):
        result = original_seed(ctx)
        if ctx.id == target_id:
            contexts.append(ctx)
        return result

    def touch(path, name=None):
        if threading.current_thread() is second:
            second_touch.set()
            # 钉住 A 先发布、B 后到；否则二者竞争配置锁后的项目锁，B 也可合法先赢。
            if len(contexts) == 2 and not first_start.wait(10):
                raise TimeoutError("first open did not publish before second config save")
        return original_touch(path, name)

    def start(ctx, **kwargs):
        if ctx.id == target_id:
            if ctx is contexts[0] and denied.is_set():
                first_start.set()
                if not release_start.wait(10):
                    raise TimeoutError("test did not release the first watcher start")
            started.append(ctx)
        return original_start(ctx, **kwargs)

    def on_denied():
        denied.set()
        if not released.wait(10):
            raise TimeoutError("test did not release the config reader")

    def open_target(name):
        with m.app.test_client() as request_client:
            responses[name] = request_client.post("/api/projects/open", json={"path": str(target)})

    first = threading.Thread(target=open_target, args=("first",), daemon=True)
    second = threading.Thread(target=open_target, args=("second",), daemon=True)
    reader = engine_config.config_path().open("rb")
    try:
        monkeypatch.setattr(m.engine_refresh, "seed_state", seed)
        monkeypatch.setattr(engine_config, "touch_recent", touch)
        monkeypatch.setattr(project_watch, "start", start)
        _config_replace_observer(monkeypatch, reader, mode, failures, on_denied)
        first.start()
        assert denied.wait(10), "first open did not meet the config reader"
        second.start()
        assert second_touch.wait(10), "second open did not reach config persistence"
        reader.close()
        released.set()
        # 旧的「先注册后保存」只会构造一个 ctx；新的等待窗口可能构造两个。
        # 两种顺序都要求同一结果：复用赢家，只有赢家启动 watcher。
        if len(contexts) == 2:
            assert first_start.wait(10), "first publication did not reach watcher start"
    finally:
        reader.close()
        released.set()
        release_start.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert failures and failures[0].winerror in (5, 32, 33)
    assert responses["first"].status_code == responses["second"].status_code == 200, responses
    registered = m.PROJECTS[target_id]
    assert registered is contexts[0], "second first-open replaced the published winner"
    assert project_watch.watcher_of(target).ctx is registered
    assert started == [registered], "only the publishing request may start the watcher"
    assert responses["first"].json["reused"] is False
    assert responses["second"].json["reused"] is True
    assert client.get("/api/project").json["id"] == target_id


@pytest.mark.parametrize("after_open", ["edit", "close", "close-reopen"])
@pytest.mark.parametrize("make_default", [False, True])
def test_concurrent_open_waits_for_watcher_baseline(
    client, tmp_path, monkeypatch, after_open, make_default
):
    """赢家 prime 尚未完成时，复用者不能回 200 后改文件 / 关闭项目（PR #799）。

    两条请求与真 prime 用屏障交错；观察复用者实际等待初始化或完成请求的时刻，
    不靠 sleep 猜它有没有机会运行。线程循环不参与：最后手动 poll 验证那次编辑。
    """
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    other_id = client.post("/api/projects/open", json={"path": str(other)}).json["id"]
    target_id = m._project_id(target)
    priming, release_prime, second_progress = (threading.Event() for _ in range(3))
    responses, changes = {}, []
    original_prime = project_watch.ProjectWatcher.prime
    original_wait = threading.Event.wait
    original_change_handler = m._script_change_handler

    def prime(watcher):
        if watcher.ctx.id == target_id and threading.current_thread() is first:
            priming.set()
            assert release_prime.wait(10), "test did not release the initial snapshot"
        return original_prime(watcher)

    def wait(event, timeout=None):
        if threading.current_thread() is second:
            second_progress.set()
        return original_wait(event, timeout)

    def change_handler(ctx, reason="watcher"):
        original = original_change_handler(ctx, reason)

        def changed(scripts):
            changes.append((ctx, scripts))
            return original(scripts)

        return changed

    def open_target(name):
        with m.app.test_client() as request_client:
            responses[name] = request_client.post(
                "/api/projects/open", json={"path": str(target), "default": make_default}
            )
            if name == "second" and responses[name].status_code == 200:
                if after_open == "edit":
                    (target / "fig1.py").write_text(
                        "def main():\n    print('changed')\n", encoding="utf-8"
                    )
                else:
                    responses["close"] = request_client.post(
                        "/api/projects/close", json={"id": target_id}
                    )
                    if after_open == "close-reopen":
                        responses["reopen"] = request_client.post(
                            "/api/projects/open",
                            json={"path": str(target), "default": make_default},
                        )
            if name == "second":
                second_progress.set()

    first = threading.Thread(target=open_target, args=("first",), daemon=True)
    second = threading.Thread(target=open_target, args=("second",), daemon=True)
    monkeypatch.setattr(project_watch.ProjectWatcher, "prime", prime)
    monkeypatch.setattr(
        project_watch.ProjectWatcher, "run", lambda watcher: watcher.stop_event.wait(10)
    )
    monkeypatch.setattr(threading.Event, "wait", wait)
    monkeypatch.setattr(m, "_script_change_handler", change_handler)
    try:
        first.start()
        assert priming.wait(10)
        published_during_prime = target_id in m.PROJECTS
        default_during_prime = m.DEFAULT_PROJECT
        second.start()
        assert second_progress.wait(10), "contender neither waited for readiness nor returned"
        returned_before_prime = "second" in responses
    finally:
        release_prime.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert responses["first"].status_code == responses["second"].status_code == 200
    watcher = project_watch.watcher_of(target)
    if after_open == "edit":
        watcher.debounce = 0
        watcher.poll()
        assert changes == [(m.PROJECTS[target_id], ["fig1.py"])], (
            "edit after successful open was swallowed by prime"
        )
    elif after_open == "close":
        assert target_id not in m.PROJECTS
        assert watcher is None, "initializer installed a watcher after the project was closed"
    else:
        assert responses["reopen"].status_code == 200
        assert watcher.ctx is m.PROJECTS[target_id], (
            "old initializer replaced the reopened project's watcher"
        )
    assert not returned_before_prime, "open returned before its watcher baseline existed"
    assert not published_during_prime and default_during_prime == other_id
    assert m.DEFAULT_PROJECT == (target_id if make_default and after_open != "close" else other_id)


@pytest.mark.parametrize("failure_at", ["prime", "thread-start"])
def test_failed_watcher_initialization_releases_open_waiters(
    client, tmp_path, monkeypatch, failure_at
):
    """初始化失败不发布身份，收掉部分安装，唤醒复用者；别的项目仍能开，随后可重试。"""
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    target_id = m._project_id(target)
    priming, release_prime, waiting = (threading.Event() for _ in range(3))
    responses, candidates = {}, []
    original_prime = project_watch.ProjectWatcher.prime
    original_start = threading.Thread.start
    original_wait = threading.Event.wait

    def prime(watcher):
        if threading.current_thread() is first:
            candidates.append(watcher)
            priming.set()
            assert release_prime.wait(10)
            if failure_at == "prime":
                raise RuntimeError("injected snapshot failure")
        return original_prime(watcher)

    def start(thread):
        if threading.current_thread() is first and failure_at == "thread-start":
            assert project_watch.watcher_of(target) is candidates[0]
            raise RuntimeError("injected thread startup failure")
        return original_start(thread)

    def wait(event, timeout=None):
        if threading.current_thread() is second:
            waiting.set()
        return original_wait(event, timeout)

    def open_target(name):
        with m.app.test_client() as request_client:
            responses[name] = request_client.post("/api/projects/open", json={"path": str(target)})

    first = threading.Thread(target=open_target, args=("first",), daemon=True)
    second = threading.Thread(target=open_target, args=("second",), daemon=True)
    monkeypatch.setattr(project_watch.ProjectWatcher, "prime", prime)
    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(threading.Event, "wait", wait)
    try:
        first.start()
        assert priming.wait(10)
        second.start()
        assert waiting.wait(10), "contender did not wait for the initializing owner"
        # 真请求证明全局锁没被慢扫描 / 等待者占着；失败也不能回滚掉这个新的默认项目。
        other_response = client.post("/api/projects/open", json={"path": str(other)})
        assert other_response.status_code == 200
    finally:
        release_prime.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert responses["first"].status_code == responses["second"].status_code == 400
    assert target_id not in m.PROJECTS and target_id not in m._OPENING_PROJECTS
    assert m.DEFAULT_PROJECT == other_response.json["id"]
    assert project_watch.watcher_of(target) is None
    assert project_watch.watcher_of(other).ctx is m.PROJECTS[m.DEFAULT_PROJECT]
    if failure_at == "thread-start":
        assert candidates[0].stop_event.is_set(), "partially registered watcher was not stopped"
    retried = client.post("/api/projects/open", json={"path": str(target), "default": False})
    assert retried.status_code == 200
    assert project_watch.watcher_of(target).ctx is m.PROJECTS[target_id]
    assert m.DEFAULT_PROJECT == other_response.json["id"]


@pytest.mark.parametrize("reopen", [False, True], ids=["closed", "reopened"])
def test_open_waiter_rechecks_initialized_context_identity(client, tmp_path, monkeypatch, reopen):
    """等初始化的标签页被唤醒前，赢家已关掉；同 pid 重开也不能让旧等待者切回它。"""
    target, other = _figs(tmp_path).resolve(), _figs(tmp_path, "other").resolve()
    other_id = client.post("/api/projects/open", json={"path": str(other)}).json["id"]
    target_id = m._project_id(target)
    priming, release_prime, waiting, awakened, release_waiter = (
        threading.Event() for _ in range(5)
    )
    responses = {}
    original_prime = project_watch.ProjectWatcher.prime
    original_wait = threading.Event.wait

    def prime(watcher):
        if threading.current_thread() is first:
            priming.set()
            assert release_prime.wait(10)
        return original_prime(watcher)

    def wait(event, timeout=None):
        if threading.current_thread() is second:
            waiting.set()
            result = original_wait(event, timeout)
            awakened.set()
            assert original_wait(release_waiter, 10)
            return result
        return original_wait(event, timeout)

    def open_target(name):
        with m.app.test_client() as request_client:
            responses[name] = request_client.post("/api/projects/open", json={"path": str(target)})

    first = threading.Thread(target=open_target, args=("first",), daemon=True)
    second = threading.Thread(target=open_target, args=("second",), daemon=True)
    monkeypatch.setattr(project_watch.ProjectWatcher, "prime", prime)
    monkeypatch.setattr(threading.Event, "wait", wait)
    try:
        first.start()
        assert priming.wait(10)
        second.start()
        assert waiting.wait(10)
        release_prime.set()
        assert awakened.wait(10)
        first.join(10)
        assert responses["first"].status_code == 200
        closed_ctx = m.PROJECTS[target_id]
        assert client.post("/api/projects/close", json={"id": target_id}).json["ok"]
        if reopen:
            assert (
                client.post(
                    "/api/projects/open", json={"path": str(target), "default": False}
                ).status_code
                == 200
            )
            assert m.PROJECTS[target_id] is not closed_ctx
    finally:
        release_prime.set()
        release_waiter.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert responses["second"].status_code == 400, (
        "old initialization waiter reused a closed generation"
    )
    assert responses["second"].json["code"] == "open_project_failed"
    assert m.DEFAULT_PROJECT == other_id
    if reopen:
        assert project_watch.watcher_of(target).ctx is m.PROJECTS[target_id]
    else:
        assert target_id not in m.PROJECTS and project_watch.watcher_of(target) is None


def test_project_publication_releases_only_its_own_initialization(client, tmp_path, monkeypatch):
    """发布后立即关 / 重开：成功发布必须一起释放预留；旧 finally 不能清掉新一代。"""
    target = _figs(tmp_path).resolve()
    target_id = m._project_id(target)
    published, release_owner, reopening, release_reopen = (threading.Event() for _ in range(4))
    responses, candidates = {}, []
    original_lock = m._PROJECT_LOCK
    original_prime = project_watch.ProjectWatcher.prime
    original_wait = threading.Event.wait

    class PublicationLock:
        def __enter__(self):
            return original_lock.__enter__()

        def __exit__(self, *args):
            result = original_lock.__exit__(*args)
            if (
                threading.current_thread() is first
                and target_id in m.PROJECTS
                and not published.is_set()
            ):
                published.set()
                assert release_owner.wait(10)
            return result

    def prime(watcher):
        if threading.current_thread() is second:
            candidates.append(watcher.ctx)
            reopening.set()
            assert original_wait(release_reopen, 10)
        return original_prime(watcher)

    def wait(event, timeout=None):
        if threading.current_thread() is second:
            reopening.set()  # 旧代码误等旧 owner 时也给主线程一个确定的观测点。
        return original_wait(event, timeout)

    def open_target(name):
        with m.app.test_client() as request_client:
            responses[name] = request_client.post("/api/projects/open", json={"path": str(target)})

    first = threading.Thread(target=open_target, args=("first",), daemon=True)
    second = threading.Thread(target=open_target, args=("second",), daemon=True)
    monkeypatch.setattr(m, "_PROJECT_LOCK", PublicationLock())
    monkeypatch.setattr(project_watch.ProjectWatcher, "prime", prime)
    monkeypatch.setattr(threading.Event, "wait", wait)
    try:
        first.start()
        assert published.wait(10)
        assert client.post("/api/projects/close", json={"id": target_id}).json["ok"]
        second.start()
        assert reopening.wait(10)
        assert len(candidates) == 1, (
            "reopen attached to an already-published generation's reservation"
        )
        release_owner.set()
        first.join(10)
        assert not first.is_alive()
        assert m._OPENING_PROJECTS[target_id][0] is candidates[0]
    finally:
        release_owner.set()
        release_reopen.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert responses["first"].status_code == responses["second"].status_code == 200
    assert m.PROJECTS[target_id] is candidates[0]
    assert project_watch.watcher_of(target).ctx is candidates[0]
    assert target_id not in m._OPENING_PROJECTS


def test_close_stops_watcher_before_reopen_can_install_one(client, tmp_path, monkeypatch):
    """旧 close 暂停在 stop 时，新 open 不得先装好 watcher 再被按路径误停。"""
    target = _figs(tmp_path).resolve()
    target_id = client.post("/api/projects/open", json={"path": str(target)}).json["id"]
    old_watcher = project_watch.watcher_of(target)
    stopping, release_stop, reopen_progress = (threading.Event() for _ in range(3))
    responses = {}
    original_lock = m._PROJECT_LOCK
    original_stop = project_watch.stop

    class ContentionLock:
        def __enter__(self):
            if threading.current_thread() is opener:
                if original_lock.acquire(blocking=False):
                    return self
                reopen_progress.set()  # 确实被 close 持的锁挡住，不靠定时猜测。
            original_lock.acquire()
            return self

        def __exit__(self, *_args):
            original_lock.release()

    def stop(path=None):
        if threading.current_thread() is closer:
            stopping.set()
            assert release_stop.wait(10)
        return original_stop(path)

    def close():
        with m.app.test_client() as request_client:
            responses["close"] = request_client.post("/api/projects/close", json={"id": target_id})

    def reopen():
        with m.app.test_client() as request_client:
            responses["reopen"] = request_client.post(
                "/api/projects/open", json={"path": str(target)}
            )
        reopen_progress.set()

    closer = threading.Thread(target=close, daemon=True)
    opener = threading.Thread(target=reopen, daemon=True)
    monkeypatch.setattr(m, "_PROJECT_LOCK", ContentionLock())
    monkeypatch.setattr(project_watch, "stop", stop)
    try:
        closer.start()
        assert stopping.wait(10)
        opener.start()
        assert reopen_progress.wait(10)
    finally:
        release_stop.set()
        for thread in (closer, opener):
            if thread.ident is not None:
                thread.join(10)
    assert not closer.is_alive() and not opener.is_alive()
    assert responses["close"].json["ok"] and responses["reopen"].status_code == 200
    assert old_watcher.stop_event.is_set()
    watcher = project_watch.watcher_of(target)
    assert watcher is not None, "old close stopped the reopened generation's watcher"
    assert watcher.ctx is m.PROJECTS[target_id] and watcher is not old_watcher
    assert not watcher.stop_event.is_set()


# ---------------- 关进程慢：poll() 还说活着，握手其实早就失败了 --------------


class _ZombiePopen:
    """起得来、握不上手、还迟迟不肯退——Windows 关进程的那个窗口。

    `stdin` 一写就 EINVAL（真机上 hello 就是这么失败的），`stdout` 立刻 EOF，
    而 `poll()` 永远回 None：进程对象看着还活着。
    """

    instances: list = []

    def __init__(self, *_a, **_kw):
        self.pid = 4321 + len(self.instances)
        self.stdout = io.StringIO("")
        self.stdin = self
        self.killed = False
        _ZombiePopen.instances.append(self)

    # stdin
    def write(self, _line):
        raise OSError(22, "Invalid argument")

    def flush(self):
        pass

    # 进程
    def poll(self):
        return None  # ← 关键：永远说「我还活着」

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


def test_workerd_that_dies_while_poll_still_says_alive_gets_disabled(monkeypatch):
    """起来就崩的 workerd 必须停用（回退 Python 池），不能无限重启。

    「进程对象还在」不等于「起来了」——Windows 上进程拆除比 POSIX 慢，
    hello 已经失败而 `poll()` 还是 None。少了握手这一层，重启计数一次都不加，
    `_MAX_RESTARTS` 永远到不了：每次渲染白等一轮 spawn + 握手，用户只觉得
    「越来越慢」，日志里一个字都没有。CI 的 windows-latest 上实测过。
    """
    _ZombiePopen.instances = []
    monkeypatch.setattr(workerd_client.subprocess, "Popen", _ZombiePopen)

    c = workerd_client.WorkerdClient("tavotto-workerd")
    for _ in range(6):
        try:
            c.ensure_started()
        except workerd_client.WorkerdError:
            pass
        if c.disabled:
            break

    assert c.disabled, "反复起来就崩必须停用 workerd"
    assert len(_ZombiePopen.instances) <= workerd_client._MAX_RESTARTS + 1, "重启次数不该超过上限"
    # 半启动的都被收掉了：不收就是每重启一次泄漏一个子进程
    assert all(z.killed for z in _ZombiePopen.instances[:-1])


def test_no_test_id_can_blow_the_windows_env_var_limit():
    """没有哪条用例的 id 长到能撑爆 Windows 的环境变量上限。

    pytest 把当前用例的 id 写进 `PYTEST_CURRENT_TEST`。Windows 的环境变量
    上限是 32767 字符，超了就 `ValueError: the environment variable is longer
    than 32767 characters` —— **在 Linux/macOS 上全绿，只在 Windows 上炸**，
    而且报错和被测的东西毫无关系，得翻半天才看出来是 id 的问题。

    真实来源：`@pytest.mark.parametrize` 直接拿**整个文件的内容**当参数。
    工作流文件慢慢变长，某天加几行就越线（本仓库在 desktop-tauri.yml 上撞过
    一次）。参数化要按名字/路径，内容在用例里自己读。

    这里量的是 pytest 真正生成的 id，不是猜哪些用例可疑——阈值取上限的
    四分之一，给「文件还会长」留足余量，同时任何按内容参数化的写法都会
    立刻越线（那些 id 动辄上万字符）。

    pytest 9.2 起超过 100 字符的 str/bytes 参数默认改用「参数名 + 序号」当 id，
    9.2 之前（requirements-dev.txt 锁的版本在内）仍用全文。CI 装的是最新版，
    照默认收集的话这条守卫永远看不见按内容参数化——所以子进程里切回全文
    （`legacy`）；旧版本不认这个键，`-o` 上的未知键会被静默忽略，行为本来就是全文。
    """
    # **不能加 -q**：安静模式把每个文件折叠成一行计数，id 根本不出现，
    # 这条守卫就永远是绿的（第一版正是这么写的，改回原 bug 也没红）
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "-o",
            "parametrize_long_str_id_strategy=legacy",
            str(Path(__file__).parent),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=Path(__file__).resolve().parents[1],
    )
    assert out.returncode == 0, f"收集用例就失败了:\n{out.stdout[-3000:]}\n{out.stderr[-2000:]}"

    LIMIT = 32767 // 4
    worst = max((ln for ln in out.stdout.splitlines() if "::" in ln), key=len, default="")
    assert len(worst) <= LIMIT, (
        f"有用例 id 长达 {len(worst)} 字符（上限 {LIMIT}）——多半是 parametrize "
        f"直接吃了整个文件的内容。开头：{worst[:200]}"
    )


# ---------------- 只装桌面版：外部程序发现不了 CLI ----------------------------
#
# 朋友的现象：Windows 上装好 Tavotto 桌面程序，Codex 的 Tavotto 插件一直说
# 「没找到 Tavotto」。他没装 Python、没装 Conda、PATH 里没有 tavotto、也没设
# TAVOTTO_CLI——插件当时查的正好就是这三处。
#
# 根因不是「少查了一个目录」，而是**装出来的东西里根本没有能当命令行用的
# 可执行文件**：Tavotto.exe（Tauri 壳）与 sidecar 都是 console=False 打的，
# 没有真终端时 sys.stdout 是 None，packaging/entry.py 会把输出改道进 app.log，
# 调用方 capture_output 拿到的是空 stdout 而不是那行 JSON。
#
# 下面两条是这个 bug 的 Windows 语义定版。**跨平台可跑**（注入假文件系统 +
# 显式 system="win32"），完整的环境矩阵与插件那侧的同源比对在
# tests/test_install_locate.py，真安装产物的验收在 nightly 的「装一遍再冒烟」。

WIN_INSTALL = "C:\\Users\\张三\\AppData\\Local\\Tavotto"
WIN_DESKTOP_EXE = WIN_INSTALL + "\\Tavotto.exe"
WIN_CLI_EXE = WIN_INSTALL + "\\sidecar\\Tavotto\\tavotto-cli.exe"
WIN_ENVIRON = {
    "LOCALAPPDATA": "C:\\Users\\张三\\AppData\\Local",
    "APPDATA": "C:\\Users\\张三\\AppData\\Roaming",
}


def test_desktop_only_windows_install_exposes_a_usable_cli():
    """只装了桌面版的 Windows 机器上，必须找得到一条能当命令行调的入口。

    没有 TAVOTTO_CLI、PATH 里没有 tavotto、没有安装清单（模拟被清掉的情况）
    ——只剩「按已知安装位置找」这一条腿，它必须撑得住。
    """
    from tavotto.engine import locate

    installed = {WIN_DESKTOP_EXE, WIN_CLI_EXE}
    got = locate.find_cli(
        system="win32",
        environ=WIN_ENVIRON,
        isfile=lambda p: p in installed,
        which=lambda name: None,
        reg_dirs=(),
    )
    assert got["cmd"] == [WIN_CLI_EXE], "只装桌面版就找不到 CLI = 那个 bug 回来了"
    assert got["source"] == "install"


def test_the_gui_binary_is_never_offered_as_a_command_line():
    """**绝不能把 Tavotto.exe 当命令行交出去。**

    它是 GUI 子系统的可执行文件：调用方拿不到 stdout，只会看到「命令没有输出」。
    这一版没带 tavotto-cli（v0.7.0 及更早的安装包就是这样）时，正确的回答是
    「装了但缺 CLI，去升级」，而不是拿 Tavotto.exe 顶上，也不是说「没装」。
    """
    from tavotto.engine import locate

    only_gui = {WIN_DESKTOP_EXE}
    got = locate.find_cli(
        system="win32",
        environ=WIN_ENVIRON,
        isfile=lambda p: p in only_gui,
        which=lambda name: None,
        reg_dirs=(),
    )
    assert got["cmd"] is None, "把 GUI exe 当 CLI 交出去了"
    assert got["desktop"] == WIN_DESKTOP_EXE, "得说清楚「装了，只是缺 CLI」"


def test_the_windows_installer_ships_and_registers_that_cli():
    """光有发现逻辑不够：安装器得真的把 tavotto-cli 装进来并登记。

    这三处任何一处漏掉，上面两条仍然全绿，而用户那里照旧「找不到 Tavotto」。
    """
    root = Path(__file__).resolve().parent.parent
    spec = (root / "packaging" / "tavotto.spec").read_text(encoding="utf-8")
    assert 'name="tavotto-cli"' in spec, "安装产物里没有 console 版 CLI"
    assert "console=True" in spec

    nsi = (root / "src-tauri" / "windows" / "installer.nsi").read_text(encoding="utf-8")
    from tavotto.engine import locate

    assert locate.CLI_NAME in nsi, "安装器没提到 tavotto-cli.exe"
    assert "doctor --json --write-manifest" in nsi, "装完没有登记安装清单"


# ---------------- 生成物在 Windows 上被改成 CRLF，逐字节比对当场失败 ----------
#
# 现象：`package (windows-latest)` 与 `windows-exe-smoke` 一起红，报
# 「TypeScript definitions are out of date. Run 'i18next-cli types'」，而
# ubuntu / macOS 全绿，本机怎么跑都复现不了。
#
# 成因：`web/src/i18n/resources.d.ts` 是 `i18next-cli types` 生成的，写出来是
# LF；Git for Windows 默认 `core.autocrlf=true`，检出时把它换成 CRLF。
# `types --ci` 拿磁盘上那份与新生成的**逐字节**比，于是必然不一致——
# 文件内容一个字都没错，只是换行符被 git 改了。
#
# 修法是 .gitattributes 把这类「会被逐字节比对的生成物」钉成 LF。


def _byte_compared_generated_files() -> list[str]:
    """会被逐字节 / 逐指纹比对的生成物。新增一个就往这里加一行。"""
    return [
        # `pnpm i18n:check` 的第一步就是 `i18next-cli types --ci`
        "web/src/i18n/resources.d.ts",
        # CLA 正文：SHA-256 记在 .github/cla-policy.json，判据逐字节核对。
        # 不是生成物，是人写的法律文本——但同样「字节必须确定」，而且
        # 2026-08-28 就是在 Windows 那条腿上红过（policy 是 LF 哈希、
        # 检出成 CRLF），所以同样归这张表管。
        "docs/legal/CLA_INDIVIDUAL.md",
        "docs/legal/CLA_CORPORATE.md",
        # U00 合成夹具的手写 PDF：没有 NUL 字节，git 当文本；生成器逐字节比对
        # （tests/test_foundation_fixtures.py）。钉成 binary 而不是 eol=lf——它是 PDF。
        # PR #446 windows 片 1 红过。
        "tests/fixtures/foundation/pdf_png_assets/page.pdf",
        # 统一实施包的来源归档：sources_manifest.json 记 sha256，validate_plan 逐字节核
        # （PR #446 windows 片 2 红过）。
        "docs/implementation/tavotto-foundation/archive/README.md",
        "docs/implementation/tavotto-foundation/archive/compatibility_full.md",
        "docs/implementation/tavotto-foundation/archive/compatibility_requirements.json",
        "docs/implementation/tavotto-foundation/archive/firstopen_cases.json",
        "docs/implementation/tavotto-foundation/archive/firstopen_full.md",
        "docs/implementation/tavotto-foundation/archive/original_proposal",
        "docs/implementation/tavotto-foundation/archive/rendercore_assessment.md",
        "docs/implementation/tavotto-foundation/archive/rendercore_full.md",
        "docs/implementation/tavotto-foundation/archive/rendercore_requirements.json",
        # 统一实施包的 case enrollment 台账（ADR 0053 §五）：派生 md 由
        # `tools/generate_enrollment.py --check` 与按 json 现渲染的文本逐字符比
        "docs/implementation/tavotto-foundation/enrollment.json",
        "docs/implementation/tavotto-foundation/ENROLLMENT.md",
        # U02 render_spike 的 evidence：tests/test_foundation_u02_render.py 按 sha256 把 truth.json
        # 同 report.json 记的值互相钉住。spike.pdf / PNG 是二进制（压缩流里 0d 0a 会自然出现），
        # 只在 .gitattributes 里钉 binary、由 hash 互钉看住，**不进这张 LF 表**（Codex #455 P2）
        "docs/implementation/tavotto-foundation/evidence/u02/render/truth.json",
        "docs/implementation/tavotto-foundation/evidence/u02/render/report.json",
        # U06 的 evidence（同一条纪律：JSON 进 LF 表，PDF / PNG 只钉 binary 由 hash 互钉看住）
        "docs/implementation/tavotto-foundation/evidence/u06/truth.json",
        "docs/implementation/tavotto-foundation/evidence/u06/report.json",
        "docs/implementation/tavotto-foundation/evidence/u06/canvas_coverage.rendercore.json",
        "docs/implementation/tavotto-foundation/evidence/u06/coverage_diff.json",
        # U07 的 evidence（同一条纪律；u07.pdf / PNG 只钉 binary）
        "docs/implementation/tavotto-foundation/evidence/u07/truth.json",
        "docs/implementation/tavotto-foundation/evidence/u07/report.json",
        # U06 的批准字体 allowlist：report.json 记它的 sha256、evidence 用例逐字节核。人写的 JSON，
        # 与 CLA 正文同一类——u06-rendercore.yml windows 腿 CRLF 检出后哈希对不上红过一次。
        "src/tavotto/rendercore/fonts_allowlist.json",
        # 运行时锁：research cohort 记它的 sha256、load_cohort() 逐字节核（#1682 windows 片 4）
        "packaging/runtime-lock.json",
        # 研究语料的科学环境配方：research-manifest 记 sha256、check_project_contract() 逐字节核。
        # 按目录现读而不是手抄：新增一个 S0 case 时，没在 .gitattributes 登记就在这里红（#1682 windows 片 4）
        *sorted(
            p.relative_to(Path(__file__).resolve().parent.parent).as_posix()
            for p in (Path(__file__).resolve().parent / "compat" / "research-environments").glob(
                "*.txt"
            )
        ),
        # Codex 插件的启动器对（#266）：POSIX 半边的 shebang 遇 CRLF 即失效；Windows 半边逐字节稳定
        "codex-plugin/mcp/launch",
        "codex-plugin/mcp/launch.cmd",
        # Playground 案例源码：前端 examples.test.ts 把源码 sha256 与生成的
        # examples-manifest.json 逐字比。按目录现读，新增案例没登记就红。
        *sorted(
            p.relative_to(Path(__file__).resolve().parent.parent).as_posix()
            for p in (
                Path(__file__).resolve().parent.parent / "web" / "src" / "playground" / "examples"
            ).glob("*.py")
        ),
        # 「让 AI 整理数据」追问评测的语料：与 make_corpus.py 重新生成的逐字节比（#3209 windows 片 15）。
        # 按目录现读，新增语料没在 .gitattributes 登记就红。
        *sorted(
            p.relative_to(Path(__file__).resolve().parent.parent).as_posix()
            for p in (
                Path(__file__).resolve().parent.parent
                / "scripts"
                / "eval"
                / "data_prepare_ask"
                / "corpus"
            ).iterdir()
            if p.is_file() and p.suffix != ".py"
        ),
    ]


@pytest.mark.parametrize("rel", _byte_compared_generated_files())
def test_byte_compared_artifacts_are_pinned_to_lf(rel):
    """会被逐字节比对的生成物必须钉成 LF，否则只在 Windows 上红。

    两件事都要有：
      1. 仓库里存的就是 LF（生成器写的就是 LF，混进 CRLF 说明有人在 Windows
         上重新生成并提交了）；
      2. `.gitattributes` 里有规则挡住 Windows 检出时的 autocrlf 转换——
         只做第 1 条的话，仓库里干净，Windows 的**工作区**照旧是 CRLF。
    """
    root = Path(__file__).resolve().parent.parent
    path = root / rel
    assert path.is_file(), f"{rel} 不在了——改了路径就同步改这张表"
    assert b"\r\n" not in path.read_bytes(), (
        f"{rel} 里有 CRLF：它是生成物，生成器写的是 LF，"
        f"混进 CRLF 说明有人在 Windows 上重新生成并提交了"
    )

    ga = root / ".gitattributes"
    assert ga.is_file(), (
        "没有 .gitattributes：Git for Windows 默认 core.autocrlf=true，"
        "检出时会把这些生成物换成 CRLF，逐字节比对当场失败"
    )
    rules = [
        ln.strip()
        for ln in ga.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    # `eol=lf` 钉文本；`binary`（= `-text -diff`）/ `-text` 让 git 根本不碰换行——
    # 三种都挡得住 autocrlf，PDF 这类本来就不是文本的用后两种。
    hit = [
        r
        for r in rules
        if r.split()[0] in (rel, "*")
        and ("eol=lf" in r or "binary" in r.split()[1:] or "-text" in r.split()[1:])
    ]
    assert hit, f".gitattributes 没有把 {rel} 钉成 eol=lf / binary；现有规则：{rules}"


def test_no_test_judges_executability_by_filesystem_mode() -> None:
    """用例里不许拿 `os.stat().st_mode` 判「有没有可执行位」。

    Windows 上普通文件的 `st_mode` 恒为 `0o100666`，`& 0o111` **永远是 0**，
    于是这种断言在 Windows 上必然红——而在作者的 macOS 上永远绿。
    2026-08-20 真的红了一次（`scf_bootstrap` 那条）。

    真正决定 Linux/macOS 上 checkout 出来有没有 +x 的、以及 zip 打包时取的，
    是 **git 索引里的 mode**（`100755`）。它跨平台一致，而且判的是正确的东西：

        entry = subprocess.run(["git", "ls-files", "-s", "--", rel], ...)
        assert entry.stdout.split()[0] == "100755"

    这条是 meta 检查：它不测产品行为，它拦住一类**只在别人电脑上失败**的写法。
    """
    import tokenize

    root = Path(__file__).resolve().parent
    offenders = []
    for path in sorted(root.glob("test_*.py")):
        # **按 token 扫，不是按行切 `#`**：docstring 里解释这个坑的文字
        # 会被行级判据当成犯规（第一版就是这么误报的）。字符串与注释都跳过。
        with tokenize.open(path) as fh:
            names = [
                t
                for t in tokenize.generate_tokens(fh.readline)
                if t.type == tokenize.NAME or t.type == tokenize.NUMBER
            ]
        for i, tok in enumerate(names):
            if tok.string != "st_mode":
                continue
            near = {t.string for t in names[max(0, i - 6) : i + 7]}
            if near & {"0o111", "0o100", "S_IXUSR", "S_IXGRP", "S_IXOTH"}:
                offenders.append(f"{path.name}:{tok.start[0]}")

    assert not offenders, (
        "这些断言在 Windows 上恒假（st_mode 没有执行位），"
        "改查 git 索引里的 mode：\n  " + "\n  ".join(offenders)
    )


# ---------------------------------------------------------------------------
# 提交进仓库的生成物：换行不许跟平台走
# ---------------------------------------------------------------------------
def test_compat_baseline_is_written_with_lf_on_every_platform(tmp_path):
    """CompatBench 基线的换行必须钉死 `\\n`。

    `Path.write_text` 默认文本模式（`newline=None`）会把 `\\n` 翻成
    `os.linesep`——Windows 上就是 `\\r\\n`。基线是**提交进仓库、要被逐条读
    diff** 的资产，而 `--update-baseline` 明确是给人在本地跑的：一个 Windows
    开发者重生成一次，149 个 case 全变成整文件 CRLF diff，真正的分类变化就
    淹在噪音里了。而「有人真的读过这份 diff」是整条基线纪律唯一的立足点。

    本机（macOS/Linux）上这条恒真，它的价值全在 ci.yml backend 矩阵的
    windows-latest 那一档——与本文件里其它用例同一个道理。

    姊妹问题（同一类「只在别的平台上成立的不变式」）：`_common` 的 cp1252
    stdout、`browser.py` 把用户脚本写进虚拟 FS 时的 CRLF 翻译。
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))
    import compat_corpus as CC

    payload = {
        "schema": 1,
        "generated_for": {"target": "bundled", "matplotlib": "3.11.1"},
        "cases": {
            "a": {"classification": "full_support", "stages": {"execute": True, "capture": True}}
        },
    }
    CC.validate_baseline(payload)
    dest = CC.write_baseline(payload, tmp_path / "baseline.json")
    raw = dest.read_bytes()
    assert b"\r\n" not in raw, "基线被写成了 CRLF——review 里会变成整文件 diff"
    assert raw.endswith(b"\n")
    # 写出去的还得是能读回来的合法基线，别为了换行把内容写坏
    CC.validate_baseline(json.loads(raw.decode("utf-8")))


def test_compat_text_writes_all_pin_the_newline():
    """CompatBench 每一处文本写盘都必须钉 `newline="\\n"`。

    上面那条行为用例在 macOS/Linux 上是**恒真**的（`os.linesep` 本来就是
    `\\n`），只有 windows-latest 那一档才抓得到——实测确认过：把
    `newline` 摘掉，本机照样绿。所以还需要这一条**平台无关的静态检查**，
    否则「只在别人电脑上发生」的东西在本机开发时毫无阻力地被写进来。

    覆盖的是「产出物」那几处：提交进仓库的基线、会被 upload-artifact 收走
    并拿去 diff 的报告。临时文件（driver 的请求 JSON）不在此列——它写完就
    被同一个进程读掉，换行是什么无所谓。
    """
    ci = Path(__file__).resolve().parents[1] / "scripts" / "ci"
    targets = {
        "compat_corpus.py": ("path.write_text(",),
        "compat_matrix.py": ("json_path.write_text(",),
    }
    checked = 0
    for name, calls in targets.items():
        lines = (ci / name).read_text(encoding="utf-8").splitlines()
        for i, ln in enumerate(lines):
            if not any(c in ln for c in calls):
                continue
            checked += 1
            block = "\n".join(lines[i : i + 4])
            assert 'newline="\\n"' in block, (
                f"{name}:{i + 1} 的 write_text 没钉换行——Windows 上会写成 "
                f"CRLF，而这是提交进仓库/要被 diff 的产出物"
            )
    assert checked >= 3, (
        f"只扫到 {checked} 处写入，比预期少——写盘的地方挪了位置？"
        f"这条用例要跟着改，别让它安静地什么都不检查"
    )


def test_playground_writes_the_workspace_source_byte_for_byte():
    """playground 往虚拟 FS 写用户脚本必须是**二进制写**，不能用文本模式。

    文本模式在 Windows 上把 `\\n` 翻成 `\\r\\n`，于是磁盘上的字节不再是用户
    交出来的那份，「figure.py · 未改动」那条跨边界哈希比对当场变成永远
    mismatch——而界面把 mismatch 当作**不变式失效**，是要常驻报警的那一档。
    CI 的 windows 腿实测逮到过（`test_workspace_source_hash_...` 与
    `test_tampered_...` 双双红）。

    生产环境（Pyodide 的 Emscripten FS）恰好不翻译换行，所以这个坑在浏览器里
    看不出来，在 macOS/Linux 上跑测试也看不出来——**一个只在别的平台上成立的
    不变式不算不变式**。所以这条不去比哈希（那只在 Windows 上才失败），而是
    按源码判「写法本身对不对」，与 st_mode 那条同一路数：拦住一类只在别人
    电脑上失败的写法。
    """
    import ast

    repo = Path(__file__).resolve().parent.parent
    src = (repo / "src" / "tavotto" / "engine" / "browser.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    modes = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "open"):
            continue
        # open(path, mode) —— 只看写用户源码那一处（第二个实参是字面量）
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            modes.append(node.args[1].value)

    writes = [m for m in modes if "w" in str(m)]
    assert writes, "用例前提失效：browser.py 不再往工作区写脚本了？"
    assert all("b" in str(m) for m in writes), (
        f"browser.py 必须用二进制模式写工作区源文件（现在是 {writes}）——"
        "文本模式会在 Windows 上翻译换行，源文件完整性校验永远 mismatch。"
    )


def test_artist_census_prints_chinese_under_a_legacy_code_page(tmp_path):
    """普查工具的中文表头在**非 UTF-8 控制台**上必须打得出来。

    CI 的 windows 腿实测逮到的：GitHub runner 的控制台是 cp1252，
    `print("元素")` 当场 `UnicodeEncodeError`，工具在别人电脑上根本跑不完
    ——而 macOS / Linux 上永远看不见（那儿默认就是 UTF-8）。中文机器上是
    cp936，同一个坑。

    这里用 `PYTHONIOENCODING` 把子进程的 stdio 强制成旧代码页，所以**任何
    平台都跑得出来**——与本文件其余用例同一条纪律：拿不到真实 Windows 语义
    的地方就直接测那段逻辑本身。

    它只是个诊断工具，但正因为如此才更不能崩：它存在的意义就是别人跑得起来。
    """
    from tavotto.engine import pool

    try:
        worker_py = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("找不到装有 matplotlib 的解释器")

    repo = Path(__file__).resolve().parent.parent
    tool = repo / "scripts" / "dev" / "matplotlib_artist_census.py"
    script = tmp_path / "fig.py"
    script.write_text(
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "fig, ax = plt.subplots()\n"
        "ax.plot([0, 1], [0, 1])\n"
        "ax.set_title('中文标题')\n"
        "fig.savefig('cp_probe.pdf')\n",
        encoding="utf-8",
    )

    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    # 父进程这一侧指名 UTF-8：工具的 stdout 已经钉成 UTF-8，而 `text=True`
    # 用的是**父进程** locale。两边不一致时 subprocess 的读线程会死在解码上，
    # `communicate()` 把那一路交成 None，报出来的是一句莫名其妙的 TypeError。
    proc = subprocess.run(
        [worker_py, str(tool), "fig.py"],
        cwd=str(tmp_path),
        capture_output=True,
        timeout=300,
        env=env,
        encoding="utf-8",
        errors="replace",
    )
    assert "UnicodeEncodeError" not in (proc.stdout + proc.stderr), (
        f"普查工具在非 UTF-8 控制台上崩了——stdout 必须钉成 UTF-8\n{proc.stdout}\n{proc.stderr}"
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------- 子进程输出的解码（本地代码页 ≠ UTF-8）------------------------


def test_child_output_survives_a_legacy_codepage():
    """真复现：子进程打中文，用**旧代码页**解码就会丢掉整段诊断。

    Windows 上 `text=True` 不给 encoding 时按系统默认（cp1252 / 中文机器
    cp936）解码。我们的 CLI 与脚本大量输出中文，于是读线程当场
    `UnicodeDecodeError` 并死掉——而 `returncode` 不经解码、照样拿得到，
    **用例继续绿**，只是 `stdout` / `stderr` 变成空的。

    **后果不是「没解码成功」，是「诊断在最需要它的时候是空的」**：
    `assert out.returncode == 0, f"...：{out.stderr}"` 这类断言一旦真的失败，
    报错信息也是空的。

    这条**平台无关**：不假装在 Windows 上跑，而是显式指定那个失败的编码，
    直接测那段逻辑本身——与本文件其余用例同一策略。
    """
    # **子进程必须是确定性的 UTF-8 字节生产者。** 写成 `sys.stdout.write(中文)`
    # 是不行的：Windows 旧代码页下子进程的 stdout（管道）按那个代码页编码，
    # 写中文当场 `UnicodeEncodeError`，`returncode != 0`——用例会在它本该保护
    # 的那个平台上直接失败，而且失败原因与被测的「父进程解码」毫无关系。
    # 走 `stdout.buffer.write` 绕开文本层，产出的字节与 locale 无关。
    # （Codex 在 #57 上指出的正是这个：上一版只控制了父进程的解码器。）
    child = "import sys; sys.stdout.buffer.write('渲染环境不可用：缺少 matplotlib'.encode('utf-8'))"

    # ① 按旧代码页解码：诊断没了（丢字节或整段变成替换字符）
    legacy = subprocess.run(  # 复现用：这里就是要那个会丢字节的旧代码页
        [sys.executable, "-c", child],
        capture_output=True,
        text=True,
        encoding="cp1252",
        errors="replace",
        timeout=60,
    )
    assert legacy.returncode == 0, "子进程本身应当成功——失败的只是解码"
    assert "渲染环境不可用" not in legacy.stdout, (
        "这条用例的前提失效了：cp1252 竟然解出了中文，说明构造的复现不成立"
    )

    # ② 按 utf-8 解码：诊断完整
    ok = subprocess.run(
        [sys.executable, "-c", child],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert ok.returncode == 0
    assert "渲染环境不可用：缺少 matplotlib" in ok.stdout, (
        "显式 utf-8 之后诊断必须完整——否则这条修复没有意义"
    )


def test_the_repo_scripts_really_round_trip_chinese_help():
    """端到端：真跑 `lab_preflight.py --help`（帮助文本是中文）并读回来。

    上面那条验的是「解码规则」，这条验的是**我们真正会跑的那条命令**在当前
    写法下拿不拿得到中文——静态判据（有没有 encoding 关键字）证明不了这件事，
    Codex 在 #57 上指出的正是这个缺口。
    """
    script = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "lab_preflight.py"
    out = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert out.returncode == 0, f"--help 都跑不了：{out.stderr}"
    assert any("一" <= ch <= "鿿" for ch in out.stdout), (
        "帮助文本里一个中文都没读到——要么脚本变了，要么解码又丢了"
    )


def test_no_ci_script_hard_codes_a_posix_only_signal():
    """`signal.SIGKILL` **在 Windows 上不存在**，写死它会 AttributeError。

    2026-08-22 实测：`lab_preflight.reap_stale_processes` 里写了
    `signal.SIGKILL`，于是 `test_self_heal_still_blocks_when_a_process_survives`
    在 CI 的 windows 腿上炸掉：

        AttributeError: module 'signal' has no attribute 'SIGKILL'.
                        Did you mean: 'SIGILL'?

    那段代码**只在实验室的 Linux runner 上真跑**（`find_ci_owned_tavotto`
    没有 `/proc` 就回空表），但**模块要在所有平台上 import 得动、用例要在
    所有平台上跑得了**。「它在生产里跑不到」不是写死平台专属常量的理由——
    本仓库这条纪律的原话是：每个「只在别人电脑上发生」的 bug 先变成这里的
    用例再谈修。

    正确写法是 `getattr(signal, "SIGKILL", signal.SIGTERM)`：Windows 上
    `os.kill(pid, SIGTERM)` 走的是 TerminateProcess，本来就是强制终止，
    退化成它是正确的语义、不是凑合。

    判据按 **AST** 走，不按文本：注释里解释「SIGKILL 在 Windows 上不存在」
    时必然写出这个名字，按子串判会让「把原因写清楚」反而变红
    （这个坑本轮已经踩过四次）。
    """
    import ast

    ci_dir = Path(__file__).resolve().parents[1] / "scripts" / "ci"
    POSIX_ONLY = {"SIGKILL", "SIGSTOP", "SIGCONT", "SIGUSR1", "SIGUSR2", "SIGHUP"}
    offenders = []
    for path in sorted(ci_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            # `signal.SIGKILL` / `_sig.SIGKILL` 这种直接取属性
            if not (isinstance(node, ast.Attribute) and node.attr in POSIX_ONLY):
                continue
            base = node.value
            if not (isinstance(base, ast.Name) and "sig" in base.id.lower()):
                continue
            # `getattr(signal, "SIGKILL", …)` 是**正确写法**，不在此列；
            # 它是 ast.Call，走不到这个分支。
            offenders.append(f"{path.name}:{node.lineno} {base.id}.{node.attr}")
    assert not offenders, (
        "这些地方直接取了 POSIX 专属信号，Windows 上会 AttributeError：\n  "
        + "\n  ".join(offenders)
        + '\n用 getattr(signal, "SIGKILL", signal.SIGTERM) 代替'
    )


def test_artifact_manifest_summary_survives_a_windows_codepage(tmp_path):
    """**产物清单的中文摘要不能因为终端编码而炸掉整条构建腿。**

    GitHub 的 windows runner 上 Python 的 stdout 默认编码是 cp1252
    （中文 Windows 上是 cp936），而这个脚本的摘要是中文的。修复之前
    `print(render_summary(m))` 直接抛
    `UnicodeEncodeError: 'charmap' codec can't encode characters in
    position 4-9`——**产物已经造好了，倒在打印摘要这一步上**。
    2026-08-23 v0.9.2 的 publish=false 演练实测到（run 32617869026），
    desktop / build (windows-latest, nsis) 因此失败。

    判据是**真的用那个编码跑一遍子进程**，不是「源码里有没有 reconfigure」：
    后者换个写法就漏，而且证明不了输出真的写得出去。`PYTHONIOENCODING`
    正是 CPython 用来设定 stdout 编码的那个开关，与 runner 上的默认行为同源。
    """
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    script = repo / "scripts" / "ci" / "artifact_manifest.py"
    wheel = tmp_path / "tavotto-0.9.2-py3-none-any.whl"
    wheel.write_bytes(b"not a real wheel, only needs to exist and hash")
    out = tmp_path / "artifact-manifest.json"

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"  # 复现 runner 上的默认编码
    env.pop("GITHUB_STEP_SUMMARY", None)  # 不往真的 step summary 里写

    r = subprocess.run(
        [
            sys.executable,
            str(script),
            "build",
            "--version",
            "0.9.2",
            "--source-sha",
            "a" * 40,
            "--add",
            f"wheel:{wheel.name}:any",
            "--base",
            str(tmp_path),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )

    assert r.returncode == 0, f"cp1252 下 build 挂了（returncode={r.returncode}）：\n{r.stderr}"
    assert "UnicodeEncodeError" not in r.stderr, r.stderr
    assert out.is_file(), "清单没写出来"


# ---------------- 注册表把 .js 关联成 text/plain（issue #115） ----------------
# Windows 上 mimetypes 从 HKCR 读文件关联，某些机器上 .js 的 Content Type 被
# 第三方软件改成 text/plain。send_from_directory 照猜发出去，而入口脚本是
# <script type="module">——WebView2 按严格 MIME 检查拒绝执行，React 不挂载，
# 桌面版整窗白屏、零报错。资产的 Content-Type 必须与机器级关联无关。


def _broken_registry_guess(_name, strict=True):
    """模拟被改坏的 Windows 注册表：所有扩展名都猜成 text/plain。"""
    return ("text/plain", None)


def test_js_assets_ignore_broken_windows_mime_registry(client, tmp_path, monkeypatch):
    import mimetypes

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index-abc123.js").write_text("export {}\n", encoding="utf-8")
    (assets / "index-abc123.css").write_text("body{}\n", encoding="utf-8")
    (assets / "logo.svg").write_text("<svg/>\n", encoding="utf-8")
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)
    # werkzeug 的 send_file 在响应那一刻才调 mimetypes.guess_type，
    # 换掉这个函数 == 在一台注册表被改坏的 Windows 上跑
    monkeypatch.setattr(mimetypes, "guess_type", _broken_registry_guess)

    for name, want in [
        ("index-abc123.js", "text/javascript"),
        ("index-abc123.css", "text/css"),
        ("logo.svg", "image/svg+xml"),
    ]:
        r = client.get(f"/assets/{name}")
        assert r.status_code == 200
        assert r.mimetype == want, f"{name} 发成了 {r.mimetype}——严格 MIME 检查下浏览器会拒载"
        # 缓存策略不因强制 MIME 而丢
        assert "immutable" in r.headers.get("Cache-Control", "")


def test_unlisted_asset_extensions_still_use_guessing(client, tmp_path, monkeypatch):
    """白名单之外的类型照旧交给 mimetypes 猜——只接管浏览器严格校验的那几类。"""
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)

    r = client.get("/assets/photo.png")
    assert r.status_code == 200
    assert r.mimetype == "image/png"


def test_index_busts_the_poisoned_asset_cache(client, tmp_path, monkeypatch):
    """0.10.x 在注册表改坏的机器上，text/plain 的 .js 已按
    max-age=31536000, immutable 缓存进浏览器；bundle 内容哈希不变时升级后
    浏览器根本不再发资产请求——强制 MIME 的新逻辑够不着老缓存。`/` 是
    no-cache 必回源的，Clear-Site-Data: "cache" 挂在它上面才能把中毒条目
    清掉（值必须带双引号，这是该头的语法不是风格）。"""
    (tmp_path / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)

    r = client.get("/")
    assert r.status_code == 200
    assert r.headers.get("Clear-Site-Data") == '"cache"', (
        "没有这个头，0.10.x 缓存过错误 MIME 的浏览器升级后仍旧白屏"
    )
    assert r.headers.get("Cache-Control") == "no-cache"


def test_index_for_the_onboarding_stage_does_not_clear_the_cache(client, tmp_path, monkeypatch):
    """新手引导的舞台（`/?stage=1`，ADR 0229 §2）是外层已经开着的页面嵌进来的同一份 index：它不发 Clear-Site-Data，
    否则每开一次舞台就把外层与舞台的资产缓存一起清掉。只认 `stage=1`；别的查询串照旧清。"""
    (tmp_path / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)

    r = client.get("/?stage=1")
    assert r.status_code == 200
    assert "Clear-Site-Data" not in r.headers
    assert r.headers.get("Cache-Control") == "no-cache"
    for q in ("/?stage=0", "/?stage=true", "/?pj=abc"):
        assert client.get(q).headers.get("Clear-Site-Data") == '"cache"', q


# ---------------- 一次性 replay worker：kill 之后没 reap，目录就删不掉 --------
# run 32937999297（merge_group / windows-latest / 3.13）：Windows 全量 pytest
# 里四条写回用例集体炸在 `_replay-…-fig_cbar.py` 上——那是**上一个测试文件**
# （test_colorbar_orientation.py）留下的残留。链路是
#   discard → shutdown → request(shutdown) → EOF → kill（不 wait）
#   → rmtree(ignore_errors=True) 撞 sharing violation → 静默留下整棵树。
# 下面这条用例把那个窗口在任何平台上确定性地复现出来：进程没被 reap 之前，
# 删除就抛 Windows 风格的 PermissionError。


class _LingeringPopen:
    """Windows 关进程的真实时序：kill 只是「发出请求」，wait 才是「它没了」。

    * `poll()` 在被 reap 之前**永远**回 None（进程对象看着还活着）；
    * shutdown 请求立刻读到 EOF（worker 收到就 `raise SystemExit(0)`，
      协议上本来就不回普通信封）；
    * `kill()` 只置一个「信号发出去了」的标记，**不代表进程已经消失**；
    * `wait()` 才把它标成真的退出——文件句柄也是这一刻才还给系统。
    """

    instances: list = []

    def __init__(self, *_a, **_kw):
        self.pid = 9100 + len(self.instances)
        self.stdout = _LingeringPopen._Pipe(eof=True)
        self.stdin = _LingeringPopen._Pipe()
        self.kill_called = False
        self.wait_called = False
        self.reaped = False
        type(self).instances.append(self)  # 子类各记各的（见 _StubbornPopen）

    class _Pipe:
        def __init__(self, eof: bool = False):
            self.eof = eof
            self.closed = False

        def write(self, _line):
            if self.closed:
                raise ValueError("I/O operation on closed file")

        def flush(self):
            pass

        def readline(self):
            return ""  # ← shutdown 之后的 EOF

        def close(self):
            self.closed = True

    def poll(self):
        return 0 if self.reaped else None

    def kill(self):
        self.kill_called = True  # ← 只发信号，进程还在，句柄还占着

    def wait(self, timeout=None):
        self.wait_called = True
        self.reaped = True  # ← 到这一刻它才真的没了
        return 0


def _windows_locked_rmtree(fake: _LingeringPopen, calls: list):
    """未 reap 前删除就是 sharing violation；`ignore_errors=True` 静默留下整棵树。

    第二段是真 `shutil.rmtree` 的语义，不是简化——正因为它静默，旧实现才能
    「删除失败」却让 `discard()` 看起来一切正常。
    """
    real = shutil.rmtree

    def rmtree(path, ignore_errors=False, **kw):
        calls.append(Path(path))
        if not fake.reaped:
            exc = PermissionError(
                13, "The process cannot access the file because it is being used by another process"
            )
            exc.winerror = 32
            if ignore_errors:
                return None  # ← 真 shutil 就是这么把失败吞掉的
            raise exc
        return real(path, ignore_errors=ignore_errors, **kw)

    return rmtree


def test_discard_reaps_the_process_before_deleting_the_replay_dir(tmp_path, monkeypatch):
    """`discard()` 返回时：进程已被 wait 回收、句柄已关、exact base 已消失。

    旧实现在这里必然红：整条关停路径一次 `proc.wait()` 都没有（shutdown 命令
    导致的 EOF 让 `request()` 先把 `_dead` 置上，`finally` 里的
    `if self.alive()` 于是恒假，连那句 `kill()` 都走不到），于是 rmtree 撞在
    还没释放的句柄上，被 `ignore_errors=True` 静默吞掉。
    """
    _LingeringPopen.instances = []
    calls: list[Path] = []
    fake_cls = _LingeringPopen

    monkeypatch.setattr(pool, "ENGINE_CACHE", tmp_path / "engine")
    monkeypatch.setattr(pool.subprocess, "Popen", fake_cls)
    monkeypatch.setattr(pool, "select_worker_python", lambda: ("py-fake", pool.SOURCE_SYSTEM))
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: None)

    figs = _figs(tmp_path)
    (figs / "fig_lock.py").write_text("def main():\n    pass\n", encoding="utf-8")

    w = pool.one_shot("fig_lock.py", str(figs), "main")
    assert isinstance(w, pool.EngineWorker), "这条用例只问 Python 控制面"
    fake = fake_cls.instances[-1]
    base = w.base
    assert base.is_dir() and (base / "worker.log").is_file()
    assert str(base) in pool._oneshot_bases, "一次性目录必须先受 prune 豁免"
    # 删除的锁窗口由「有没有 reap」决定——注册在拿到 fake 之后
    monkeypatch.setattr(pool.shutil, "rmtree", _windows_locked_rmtree(fake, calls))

    pool.discard(w)

    assert fake.wait_called, "kill 之后必须 wait：只发信号不等于进程已经退出"
    assert fake.poll() is not None, "discard() 返回时进程还没被回收"
    assert fake.stdin.closed and fake.stdout.closed, "父进程的管道句柄没关"
    assert w._log.closed, "worker.log 的句柄没关"
    assert not base.exists(), f"exact base 没删掉：{base}（rmtree 调用={calls}）"
    assert str(base) not in pool._oneshot_bases, "删干净了还占着 prune 豁免名额"


def test_discard_logs_the_exact_path_when_the_tree_survives(tmp_path, monkeypatch, caplog):
    """删到底还是删不掉时：不静默、不抛、注销豁免让 prune 还有机会回收。"""
    _LingeringPopen.instances = []
    monkeypatch.setattr(pool, "ENGINE_CACHE", tmp_path / "engine")
    monkeypatch.setattr(pool.subprocess, "Popen", _LingeringPopen)
    monkeypatch.setattr(pool, "select_worker_python", lambda: ("py-fake", pool.SOURCE_SYSTEM))
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: None)

    figs = _figs(tmp_path)
    (figs / "fig_stuck.py").write_text("def main():\n    pass\n", encoding="utf-8")
    w = pool.one_shot("fig_stuck.py", str(figs), "main")
    base = w.base

    attempts: list = []
    real_rmtree = shutil.rmtree

    def never_deletable(path, ignore_errors=False, **kw):
        if Path(path).name != base.name:  # 别的线程也在删自己的目录（项目副本的后台清理）
            return real_rmtree(path, ignore_errors=ignore_errors, **kw)
        attempts.append(path)
        exc = PermissionError(13, "used by another process")
        exc.winerror = 32
        if ignore_errors:
            return None
        raise exc

    monkeypatch.setattr(pool.shutil, "rmtree", never_deletable)
    monkeypatch.setattr(pool, "_RMTREE_BACKOFF", (0.0, 0.0, 0.0))

    with caplog.at_level("WARNING", logger="tavotto.engine"):
        pool.discard(w)  # 绝不抛：写回的成败与收尾无关

    assert len(attempts) == 3, "有限退让：既不是只试一次，也不是无限重试"
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert str(base) in text, "日志里没有 exact path，线上根本对不上号"
    assert "fig_stuck.py" in text and "PermissionError" in text
    assert str(base) not in pool._oneshot_bases, (
        "删不掉更要注销，否则这棵孤儿目录被永久豁免、prune 再也收不走"
    )


class _StubbornPopen(_LingeringPopen):
    """收到 shutdown 也不退的 worker（死循环脚本）：只有 kill 之后才会消失。

    `shutdown_all(wait=True)` 的兜底分支走的正是这条路——`force_kill()` 必须
    在这里也等到收尸，否则「wait=True」只是个名字：函数返回了，用户机器上
    python.exe 还在，Popen 没回收，句柄还占着目录。
    """

    def wait(self, timeout=None):
        self.wait_called = True
        if not self.kill_called:
            raise subprocess.TimeoutExpired("worker", timeout or 0.0)
        self.reaped = True
        return -9


def test_force_kill_waits_until_the_process_is_actually_gone(tmp_path, monkeypatch):
    """`force_kill()` 返回时进程已经被 reap，目录随即删得掉。

    这条用例专门盯住 kill **之后**的那次 wait：优雅关停走得通时那次 wait 根本
    到不了（进程自然退出就被收了），少了这条覆盖，post-kill 的 reap 会是一道
    没人执行过的门禁。
    """
    _StubbornPopen.instances = []
    calls: list[Path] = []
    monkeypatch.setattr(pool, "ENGINE_CACHE", tmp_path / "engine")
    monkeypatch.setattr(pool.subprocess, "Popen", _StubbornPopen)
    monkeypatch.setattr(pool, "select_worker_python", lambda: ("py-fake", pool.SOURCE_SYSTEM))
    monkeypatch.setattr(workerd_client, "find_workerd", lambda: None)
    monkeypatch.setattr(pool, "_REAP_TIMEOUT", 1.0)

    figs = _figs(tmp_path)
    (figs / "fig_loop.py").write_text("def main():\n    pass\n", encoding="utf-8")
    w = pool.one_shot("fig_loop.py", str(figs), "main")
    fake = _StubbornPopen.instances[-1]
    base = w.base
    monkeypatch.setattr(pool.shutil, "rmtree", _windows_locked_rmtree(fake, calls))

    w.force_kill()

    assert fake.kill_called, "硬杀路径连 kill 都没发"
    assert fake.reaped, "kill 之后没有再 wait 一次：进程还没消失就返回了"
    assert not w.alive(), "被硬杀的会话必须判死，绝不许被 get() 捡回去复用"
    assert fake.stdin.closed and fake.stdout.closed and w._log.closed

    pool.discard(w)  # 幂等：第二次关停不许抛
    assert not base.exists(), f"exact base 没删掉：{base}（rmtree 调用={calls}）"
    assert str(base) not in pool._oneshot_bases


def test_preview_svg_is_written_without_newline_translation():
    """预览 SVG 的**判定量**在 Windows 上不许比别的平台大。

    `svg_bytes` 取自 `stat().st_size`，而 `mode_for_svg_bytes()` 拿它决定
    vector 还是 raster。matplotlib 拿到**路径**时走
    `cbook.to_filehandle` → `open(fname, "w", encoding=…)`——**没有 `newline`
    参数**，于是 Windows 上每个 `\\n` 变成 `\\r\\n`，同一张图的判定量凭空
    大约 **+3.8%**（实测 22511 vs 21688，差值正好是换行数），**更早掉进
    raster**。用户看到的是「同一份项目，在 Windows 上预览掉档了」，而没有
    任何地方会报错。

    **这条判据是源码级的，因为行为级的在 POSIX 上恒绿**——`\\r\\n` 在这里
    根本不会发生，写完再去数字节永远相等。今晚第四条「本机恒绿、单平台红」
    的缺陷，能提前挡住的只有这个形态。

    反证：把那句改回 `state.fig.savefig(<路径>, format="svg")`，本条当场红。
    """
    src = (Path(__file__).resolve().parent.parent / "src/tavotto/engine/figsession.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(src)

    offenders = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "savefig":
            continue
        fmt = next(
            (k.value for k in node.keywords if k.arg == "format"),
            None,
        )
        # 只管文本格式（svg）；png/pdf 走二进制，matplotlib 用 "wb"，不翻译
        if not (isinstance(fmt, ast.Constant) and fmt.value == "svg"):
            continue
        target = node.args[0] if node.args else None
        # 允许的形状：传一个**已经打开的文件对象**（名字里带 fh/handle/buf）
        if isinstance(target, ast.Name) and any(
            k in target.id.lower() for k in ("fh", "handle", "buf")
        ):
            continue
        offenders.append(f"figsession.py:{node.lineno} savefig(…, format='svg') 传的不是文件对象")
    assert not offenders, (
        "写文本格式必须传 `open(..., newline='')` 出来的文件对象，不能传路径"
        "——传路径时 matplotlib 用文本模式打开，Windows 上 `\\n` 会变 `\\r\\n`，"
        "而 `svg_bytes` 是判定 vector/raster 的量：\n  " + "\n  ".join(offenders)
    )

    # 第二侧：确实是用 `newline=""` 打开的（光"传了个文件对象"不够，
    # 传一个默认模式打开的照样翻译）
    assert 'open(svg_part, "w", encoding="utf-8", newline="")' in src, (
        'figsession 写预览 SVG 必须显式 `newline=""`——默认的 universal '
        "newlines 会在 Windows 上把 `\\n` 翻成 `\\r\\n`"
    )


@pytest.mark.skipif(
    os.name == "nt",
    reason=(
        "这条是**在 POSIX 上模拟 Windows 语义**的用例，靠 `fcntl` 读 fd 的访问模式，"
        "而 Windows 上根本没有 `fcntl`。真 Windows 上这条性质由 `os.fsync()` 本身兑现——"
        "整套件走的就是真的那条路，不需要也不可能在这里再模拟一遍。"
    ),
)
def test_publish_file_fsyncs_through_a_writable_handle(tmp_path, monkeypatch):
    """Windows 的 `os.fsync()` 只接受**可写**句柄。

    MSVCRT 的 `_commit()` 对一个 `O_RDONLY` 的 fd 直接回
    `[Errno 9] Bad file descriptor`；POSIX 上只读 fd 照样 fsync 得了，
    **所以这条缺陷在 mac/Linux 上一次都不会现形**——本机全套件、CI 的
    ubuntu 腿、macOS 腿全绿，它是在合并队列的 Windows 那条腿上第一次被看见的，
    形态是 `publish_file()` 每次都抛 `write_failed`，也就是**每一次导出全失败**
    （70 条用例连带红，打包版冒烟里 `POST /api/export` 直接 500）。

    这里把 Windows 的两条规矩搬到本机（本文件的一贯做法：拿不到真实语义就
    monkeypatch 出同样的失败）：

    * 只读 fd 上 fsync → `EBADF`；
    * `os.open()` 打开一个**目录**直接失败（`_fsync_dir()` 因此整段跳过）。
    """
    import fcntl

    from tavotto.engine import atomicio

    real_fsync = os.fsync
    real_os_open = os.open
    synced: list[int] = []

    def windows_fsync(fd):
        mode = fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE
        if mode == os.O_RDONLY:
            raise OSError(errno.EBADF, "Bad file descriptor")
        synced.append(mode)
        return real_fsync(fd)

    def windows_os_open(path, flags, *args, **kwargs):
        if Path(path).is_dir():
            raise OSError(errno.EACCES, "Permission denied")
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", windows_fsync)
    monkeypatch.setattr(os, "open", windows_os_open)

    tmp = tmp_path / "Fig 1.pdf.tmp"
    tmp.write_bytes(b"%PDF-1.4\n")
    dest = tmp_path / "Fig 1.pdf"

    atomicio.publish_file(tmp, dest)

    assert dest.read_bytes() == b"%PDF-1.4\n"
    assert not tmp.exists(), "临时文件没被 replace 掉"
    # **不是"没报错"就算过。** 把 fsync 整段删掉也能让上面三条通过，而那样
    # `os.replace` 会在掉电时留下一个空文件——这一步的存在本身要被量到。
    assert synced, "文件根本没有 fsync 过"


def test_publish_file_still_reports_a_real_fsync_failure(tmp_path, monkeypatch):
    """改成可写句柄之后，**真正的** I/O 失败仍然要响亮地失败。

    上一条钉的是"别把好的当坏的"；这一条钉反方向——别为了让上一条过而把
    整个 fsync 吞掉。
    """
    from tavotto.engine import atomicio

    def boom(fd):
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(os, "fsync", boom)

    tmp = tmp_path / "Fig 1.pdf.tmp"
    tmp.write_bytes(b"%PDF-1.4\n")
    dest = tmp_path / "Fig 1.pdf"

    with pytest.raises(atomicio.AtomicWriteError) as got:
        atomicio.publish_file(tmp, dest)
    assert got.value.code == "write_failed"
    assert not dest.exists(), "失败了却留下了产物"
    assert not tmp.exists(), "失败了却留下了半个临时文件"


# ── 构建脚本找 pnpm：Windows 上 which() 回的是 pnpm.CMD（PR #349 windows-exe-smoke） ──
#
# `scripts/build_mcp_widget.py` 与 `scripts/build_browser_playground.py` 都要跑
# `vite build --config <…>`。找工具时先 pnpm 再 npx，两者的形状不同：pnpm 得走
# `pnpm exec vite build`，npx 走 `npx vite build`。此前「找到的是哪个」按**路径**判
# （`found.endswith("pnpm")`），而 Windows 上 `shutil.which("pnpm")` 回的是
# `…\pnpm.CMD`，对它恒假——于是 Windows 上一直在跑 `pnpm build --config …`：那是
# package.json 里的 `build` **脚本**，多出来的参数被追加到脚本最后一条命令上。
# main 上碰巧能用只因为脚本最后一条正是 `vite build`；#322 在 build 末尾接上扫描面
# 门禁后，`--config/--outDir` 落到了门禁上，vite 按默认配置建到 dist/，临时目录里
# 没有 mcp.html → FileNotFoundError。
#
# 判据的主语是**构造出来的 argv**（`vite_build_argv`），不跑 vite；两个脚本从同一个
# 函数取命令，另用 AST 钉住「没有第二份按路径判的实现」。


def _build_scripts():
    """按 tests/test_playground_build.py 的写法把 scripts/ 放进 sys.path 再 import。"""
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    import build_browser_playground  # noqa: PLC0415
    import build_mcp_widget  # noqa: PLC0415

    return build_mcp_widget, build_browser_playground


@pytest.mark.parametrize(
    "shim",
    [
        r"C:\Users\x\AppData\Roaming\npm\pnpm.CMD",  # npm -g 装的 shim（大写 .CMD）
        r"C:\Program Files\nodejs\pnpm.cmd",  # corepack 放出来的
        "/opt/homebrew/bin/pnpm",  # 对照：POSIX 上没有后缀，改前改后都该走 exec
    ],
)
def test_build_scripts_run_vite_through_pnpm_exec_even_when_which_returns_the_cmd_shim(
    monkeypatch, shim
):
    widget, playground = _build_scripts()
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: shim if name == "pnpm" else None)
    # 两个脚本各问一次：playground 那份是从 build_mcp_widget 导入的（下面用 AST 钉住），
    # 但别拿 `is` 比模块身份——test_plugin_stage 用另一个 loader 再装一份时身份就变了
    for module in (widget, playground):
        for config in ("vite.mcp.config.ts", "vite.playground.config.ts"):
            argv = module.vite_build_argv(config, "--outDir", "X")
            assert argv[:4] == [shim, "exec", "vite", "build"], (
                f"{module.__name__} / {config}: 构造出来的是 {argv}——`{argv[1]}` 不是 `exec`，"
                "这是在跑 package.json 的 build 脚本，参数会落到脚本最后一条命令上"
            )
            assert argv[4:] == ["--config", config, "--outDir", "X"]


def test_build_scripts_fall_back_to_npx_vite_when_pnpm_is_absent(monkeypatch):
    """反方向：修「pnpm.CMD 判成 npx」不许把 npx 那一支也改成 `exec`——npx 没有 exec 子命令。"""
    widget, playground = _build_scripts()
    npx = r"C:\Program Files\nodejs\npx.cmd"
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: npx if name == "npx" else None)
    for module in (widget, playground):
        argv = module.vite_build_argv("vite.mcp.config.ts")
        assert argv == [npx, "vite", "build", "--config", "vite.mcp.config.ts"], module.__name__


def test_build_scripts_have_one_tool_check_and_it_is_not_by_path_suffix():
    """结构：命令只在 build_mcp_widget 里构造一次，playground 从它导入；两个脚本里都不许再
    出现 `.endswith("pnpm")`——按路径判是这个缺陷的根。判据用 AST 不用子串。"""
    trees = {
        rel: ast.parse((_SCRIPTS_DIR / rel).read_text(encoding="utf-8"))
        for rel in ("build_mcp_widget.py", "build_browser_playground.py")
    }
    for rel, tree in trees.items():
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "endswith"
            and any(isinstance(a, ast.Constant) and a.value == "pnpm" for a in node.args)
        ]
        assert not offenders, (
            f"scripts/{rel}:{offenders} 还在按路径尾巴判 pnpm——Windows 上是 pnpm.CMD"
        )
    playground = trees["build_browser_playground.py"]
    assert not [
        n
        for n in ast.walk(playground)
        if isinstance(n, ast.FunctionDef) and n.name == "vite_build_argv"
    ], "playground 自己又定义了一份 vite_build_argv——第二份实现迟早与第一份分叉"
    imported = [
        alias.name
        for n in ast.walk(playground)
        if isinstance(n, ast.ImportFrom) and n.module == "build_mcp_widget"
        for alias in n.names
    ]
    assert "vite_build_argv" in imported, (
        f"playground 从 build_mcp_widget 导入的是 {imported}，没有 vite_build_argv"
    )


# ---------------------------------------------------------------------------
# os.kill(pid, 0) 在 Windows 上不是存活探测（#523）
# ---------------------------------------------------------------------------
#: 扫哪些源码根。主语是「会在某台机器上被执行的仓库 Python」：产品源码、脚本、用例。
_KILL0_ROOTS = ("src", "scripts", "tests")


def _is_os_name(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "name"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def _is_sys_platform(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "platform"
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )


def _platform_test(test: ast.expr) -> str | None:
    """`if` 条件在问「是不是 Windows」：回 "nt"（真 = Windows）/ "posix"（真 = 非 Windows）/ None（判不出）。

    认得的只有四种正面写法：`os.name == "nt"` / `os.name != "nt"` / `os.name == "posix"` /
    `sys.platform ==|!= "win32"`。其余写法（`platform.system()`、`startswith("win")`、
    `and` / `or` 组合）一律判不出 → 不算守卫——宁可误报一次让人改成这四种之一，也不猜。
    """
    if not (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], (ast.Eq, ast.NotEq))
        and isinstance(test.comparators[0], ast.Constant)
    ):
        return None
    left, value = test.left, test.comparators[0].value
    if _is_os_name(left) and value == "nt" or _is_sys_platform(left) and value == "win32":
        means_nt = True
    elif _is_os_name(left) and value == "posix":
        means_nt = False
    else:
        return None
    if isinstance(test.ops[0], ast.NotEq):
        means_nt = not means_nt
    return "nt" if means_nt else "posix"


def _always_leaves(body: list[ast.stmt]) -> bool:
    """这段语句块走完一定离开当前函数（最后一句是 return / raise）。"""
    return bool(body) and isinstance(body[-1], (ast.Return, ast.Raise))


def _is_kill_zero(node: ast.AST) -> bool:
    """真实的 `os.kill(<任意>, 0)` 调用——信号是字面量 0（不是 False，也不是 SIGTERM 之类）。"""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "kill"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "os"
        and len(node.args) == 2
        and isinstance(node.args[1], ast.Constant)
        and type(node.args[1].value) is int
        and node.args[1].value == 0
    )


def _kill_zero_sites(stmts: list[ast.stmt], posix_only: bool, out: list[tuple[int, bool]]) -> None:
    """按语句顺序走一遍，给每个 `os.kill(x, 0)` 记下（行号, 是否只在非 Windows 上可达）。

    「只在非 Windows 上可达」在结构上只认两种：
      ① 词法上在 `if <非 Windows>:` 的 body 里，或 `if <Windows>:` 的 else 里；
      ② 同一语句块里、它之前有一句 `if <Windows>:`（无 else）且那段 body 以 return / raise 结尾——
         即 `if os.name == "nt": return ...` 这种提前离开。
    """
    for st in stmts:
        kind = _platform_test(st.test) if isinstance(st, ast.If) else None
        if kind is not None:
            _kill_zero_sites(st.body, posix_only or kind == "posix", out)
            _kill_zero_sites(st.orelse, posix_only or kind == "nt", out)
            if kind == "nt" and not st.orelse and _always_leaves(st.body):
                posix_only = True  # ② 之后的兄弟语句只有非 Windows 走得到
            continue
        for _field, value in ast.iter_fields(st):
            items = value if isinstance(value, list) else [value]
            if items and all(isinstance(item, ast.stmt) for item in items):
                # 整个语句块一起走：② 的「提前离开」只对同一块里**之后**的兄弟语句成立
                _kill_zero_sites(items, posix_only, out)
                continue
            for item in items:
                if isinstance(item, (ast.excepthandler, ast.match_case)):
                    _kill_zero_sites(item.body, posix_only, out)
                elif isinstance(item, ast.AST):
                    # 表达式（含 if 的条件、装饰器、默认值）：里面不会再有语句，直接找调用
                    out.extend((n.lineno, posix_only) for n in ast.walk(item) if _is_kill_zero(n))


def _kill_zero_report(source: str) -> list[tuple[int, bool]]:
    out: list[tuple[int, bool]] = []
    _kill_zero_sites(ast.parse(source).body, False, out)
    return out


@pytest.mark.parametrize(
    ("source", "guarded"),
    [
        ("import os\nos.kill(pid, 0)\n", False),
        (
            "import os\ndef f(p):\n    try:\n        os.kill(p, 0)\n    except OSError:\n        pass\n",
            False,
        ),
        ('import os\nif os.name == "nt":\n    os.kill(p, 0)\n', False),
        ('import os\nif os.name == "nt":\n    pass\nos.kill(p, 0)\n', False),  # 没有提前离开
        (
            'import os\nif os.name == "nt":\n    return None\nelse:\n    x = 1\nos.kill(p, 0)\n',
            False,
        ),
        ('import os\nif os.name == "posix":\n    os.kill(p, 0)\n', True),
        ('import os\nif os.name != "nt":\n    os.kill(p, 0)\n', True),
        ('import sys, os\nif sys.platform == "win32":\n    pass\nelse:\n    os.kill(p, 0)\n', True),
        (
            'import os\ndef f(p):\n    if os.name == "nt":\n        return None\n'
            "    try:\n        os.kill(p, 0)\n    except OSError:\n        return False\n",
            True,
        ),
        (
            'import os\ndef f(p):\n    if os.name == "nt":\n        raise RuntimeError\n    os.kill(p, 0)\n',
            True,
        ),
    ],
)
def test_kill_zero_guard_recognizer(source, guarded):
    """判据自己的反证：认得出守卫，也认得出**不是**守卫的那几种长相。"""
    lineno = next(i for i, line in enumerate(source.splitlines(), 1) if "os.kill(" in line)
    assert _kill_zero_report(source) == [(lineno, guarded)]


def test_no_unguarded_os_kill_zero():
    """仓库里每一处 `os.kill(pid, 0)` 都必须结构上只在非 Windows 上可达（#523）。

    Windows 上信号 0 不是探测：CPython 把它交给 TerminateProcess，pid 眼下属于谁就杀谁；
    而 Windows 回收 pid 很快，于是「探测」会误报活着、顺手杀掉一个无关进程。
    用例里判「那个子进程还在不在」请用 `tests/support/procprobe.alive / wait_gone`；
    不在 tests/ 里的代码（产品、脚本）就写 `if os.name == "nt": return/raise …` 提前离开。

    判据走 AST 的真实 Call 节点（注释、docstring 里解释这个坑的 `os.kill(pid, 0)` 不算），
    守卫只认 `_kill_zero_sites` 写明的两种结构。**盲点（写在明处）**：
    `from os import kill` 之后的裸 `kill(p, 0)`、信号写成变量、`pytest.mark.skipif(win32)`
    装饰的用例（那种用例本身安全，但这里认不出，要么改写成上面的结构，要么改用 procprobe）。
    """
    root = Path(__file__).resolve().parent.parent
    guarded, offenders, unparsable = [], [], []
    for top in _KILL0_ROOTS:
        for path in sorted((root / top).rglob("*.py")):
            if "node_modules" in path.parts:
                continue
            try:
                source = path.read_text(encoding="utf-8")
                sites = _kill_zero_report(source)
            except (SyntaxError, UnicodeDecodeError):
                unparsable.append(path.relative_to(root).as_posix())
                continue
            for lineno, ok in sites:
                where = f"{path.relative_to(root).as_posix()}:{lineno}"
                (guarded if ok else offenders).append(where)
    assert not offenders, (
        "这些 os.kill(pid, 0) 在 Windows 上会终止进程（#523）；改用 tests/support/procprobe，"
        '或在前面加 `if os.name == "nt": return/raise …`：\n  ' + "\n  ".join(offenders)
    )
    # 正面形式：扫描真的看见了已知的正确写法——rglob 坏了 / 识别器全失灵时这里先红，而不是一片空绿
    assert any(g.startswith("tests/support/procprobe.py:") for g in guarded), guarded
    assert not unparsable, f"这些文件解析不了，判据看不见它们：{unparsable}"


@pytest.mark.parametrize("walker", ["scripts", "assets"])
@pytest.mark.parametrize("redirect_kind", ["symlink_dir", "junction", "symlink_file"])
def test_budget_scan_never_follows_redirect_before_classification(
    tmp_path, monkeypatch, walker, redirect_kind
):
    """模拟 Windows UNC 重解析项；任何跟随目标的元数据查询都当场失败，不接触网络。"""
    import stat
    from contextlib import contextmanager
    from types import SimpleNamespace

    from tavotto.engine import discover, project_refresh, scanbudget

    root = tmp_path / "project"
    root.mkdir()
    (root / "local.py").write_text("pass\n", encoding="utf-8")
    (root / "local.pdf").write_bytes(b"%PDF")
    name = "redirect.py" if redirect_kind == "symlink_file" else "redirect"
    blocked = root / name
    metadata = SimpleNamespace(
        st_mode=stat.S_IFDIR if redirect_kind == "junction" else stat.S_IFLNK,
        st_file_attributes=0x400,
        st_reparse_tag=0xA0000003 if redirect_kind == "junction" else 0xA000000C,
    )
    followed = []
    real_stat = Path.stat

    def guarded_stat(path, *args, **kwargs):
        if path == blocked:
            if kwargs.get("follow_symlinks", True):
                followed.append("Path.stat")
                raise AssertionError("followed a synthetic remote redirect")
            return metadata
        return real_stat(path, *args, **kwargs)

    class Redirect:
        def __init__(self):
            self.name = name

        def stat(self, *, follow_symlinks=True):
            if follow_symlinks:
                followed.append("DirEntry.stat")
                raise AssertionError("followed a synthetic remote redirect")
            return metadata

        def is_dir(self, *, follow_symlinks=True):
            if follow_symlinks:
                followed.append("DirEntry.is_dir")
                raise AssertionError("followed a synthetic remote redirect")
            return stat.S_ISDIR(metadata.st_mode)

        def is_symlink(self):
            return redirect_kind != "junction"

    real_scandir = os.scandir

    @contextmanager
    def guarded_scandir(path):
        assert Path(path) != blocked, "entered a synthetic remote redirect"
        with real_scandir(path) as entries:
            rows = list(entries)
        if Path(path) == root:
            rows.append(Redirect())
        yield iter(rows)

    monkeypatch.setattr(Path, "stat", guarded_stat)
    monkeypatch.setattr(os, "scandir", guarded_scandir)
    budget = scanbudget.Budget()
    if walker == "scripts":
        assert discover.iter_all_scripts(root, budget=budget) == [root / "local.py"]
    else:
        assert project_refresh.iter_assets(root, budget=budget) == [(root / "local.pdf", "pdf")]
    assert followed == []
    assert any(row.get("path") == name for row in budget.issues())


@pytest.mark.parametrize(
    ("mode", "attrs", "tag", "expected"),
    [
        (0o100644, 0, 0, False),
        (0o040755, 0x400, 0xA0000003, True),
        (0o100644, 0x400, 0, True),
        (0o100644, 0x400 | 0x400000, 0x9000001A, False),
        (0o120777, 0, 0, True),
    ],
)
def test_scan_redirect_metadata_preserves_nonredirect_cloud_placeholders(
    mode, attrs, tag, expected
):
    """Windows name-surrogate 与云盘 tag 是两个维度；不为跳过链接吞掉占位文件。"""
    from types import SimpleNamespace

    from tavotto.engine import scanbudget

    metadata = SimpleNamespace(st_mode=mode, st_file_attributes=attrs, st_reparse_tag=tag)
    assert scanbudget.is_redirect(metadata) is expected
    if tag == 0x9000001A:
        assert scanbudget.is_placeholder(metadata)


@pytest.mark.parametrize("shim", [r"C:\科研工具\Node 环境\pnpm.CMD", "/opt/homebrew/bin/pnpm"])
@pytest.mark.parametrize("override", [None, r"D:\用户环境\python.exe"])
def test_perf_agent_resolves_cli_shim_and_passes_its_backend_python(
    tmp_path, monkeypatch, shim, override
):
    """判构造的真实 argv/env；不把 Linux mock 冒充 Windows 真机执行。"""
    from test_perf_agent import A, report

    current_python = r"C:\科研工具\Python 环境\python.exe"
    monkeypatch.setattr(shutil, "which", lambda name: shim if name == "pnpm" else None)
    monkeypatch.setattr(sys, "executable", current_python)
    if override is None:
        monkeypatch.delenv("TAVOTTO_PYTHON", raising=False)
    else:
        monkeypatch.setenv("TAVOTTO_PYTHON", override)
    output = tmp_path / "run.json"
    calls = []

    def execute(argv, **kwargs):
        calls.append((argv, kwargs["env"]))
        if len(calls) == 1:
            Path(kwargs["env"]["TAVOTTO_PERF_AGENT_OUTPUT"]).write_text(json.dumps(report()))
        elif len(calls) == 2:
            Path(kwargs["env"]["TAVOTTO_PERF_REPORT_OUT"]).write_text("{}")
        else:
            Path(argv[argv.index("--json") + 1]).write_text("[]")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", execute)
    assert A.main(["run", "--out", str(output), "--include-drag"]) == 0
    assert len(calls) == 3
    for argv, env in calls[:2]:
        assert argv[:4] == [shim, "exec", "playwright", "test"]
        assert env["TAVOTTO_PYTHON"] == (override or current_python)
    assert calls[2][0][0] == current_python


def test_perf_probe_finds_the_app_bundle_plist_with_windows_separators(monkeypatch):
    """#1001 合并组 Windows 腿：按 "/Contents/MacOS/" 字符串切路径，反斜杠下版本恒为 None。"""
    scripts = str(Path(__file__).resolve().parents[1] / "scripts")
    monkeypatch.syspath_prepend(scripts)
    import perf_macos_window as mod

    exe = PureWindowsPath("C:\\x\\Tavotto.app\\Contents\\MacOS\\Tavotto")
    assert mod.info_plist_for_executable(exe) == PureWindowsPath(
        "C:\\x\\Tavotto.app\\Contents\\Info.plist"
    )


def test_matplotlib_svg_with_crlf_line_endings_is_accepted_but_custom_dtds_still_fail(tmp_path):
    """#1230 Windows 腿：matplotlib 在 Windows 以文本模式写 SVG，声明里的换行是 CRLF；
    原先只认 LF 的固定声明失配，整份 SVG 素材被 `svg_dtd_forbidden` 误拒。"""
    from tavotto import svgasset
    from tavotto.rendercore import svgcheck

    body = b'<svg xmlns="http://www.w3.org/2000/svg" width="96" height="48" viewBox="0 0 96 48"><path d="M0 0L96 48"/></svg>'
    prolog = b'<?xml version="1.0" encoding="utf-8" standalone="no"?>\r\n'
    stock = svgcheck._MATPLOTLIB_DOCTYPE.replace(b"\n", b"\r\n")
    source = tmp_path / "F.svg"
    source.write_bytes(prolog + stock + b"\r\n" + body)
    data, facts = svgasset.read(source)
    assert b"DOCTYPE" not in data and facts["w_pt"] == 72
    # 换行不同不等于放宽：别的声明、被改过一个字的声明、带内部子集的声明仍然拒绝
    for dtd in (
        b'<!DOCTYPE svg SYSTEM "https://example.org/evil.dtd">',
        stock.replace(b"1.1//EN", b"1.0//EN"),
        stock[:-1] + b' [<!ENTITY x "y">]>',
    ):
        source.write_bytes(prolog + dtd + b"\r\n" + body)
        with pytest.raises(svgasset.UnsupportedSVG):
            svgasset.read(source)


def test_nonadmin_windows_cannot_symlink_fixtures_skip_only_on_privilege_error_and_aliases_use_hardlinks(
    tmp_path,
):
    """Windows Lab（非管理员）上 `os.symlink` 抛 WinError 1314，hosted windows-latest 是管理员所以 CI 看不到。
    夹具 helper 的契约：只有 1314 才 skip；别的 OSError 原样抛（不把真故障吞成 skip）；
    只需要「第二个目录项」的场景用硬链接，不依赖特权。"""
    from support import linkkit

    class _NoPrivilege(OSError):
        winerror = 1314

    target = tmp_path / "t.txt"
    target.write_text("x")
    real = os.symlink
    try:
        os.symlink = lambda *a, **k: (_ for _ in ()).throw(_NoPrivilege("1314"))
        with pytest.raises(pytest.skip.Exception):
            linkkit.symlink_or_skip(target, tmp_path / "l1")
        os.symlink = lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "denied"))
        with pytest.raises(PermissionError):
            linkkit.symlink_or_skip(target, tmp_path / "l2")
    finally:
        os.symlink = real
    linkkit.hardlink(target, tmp_path / "h")
    assert os.path.samefile(target, tmp_path / "h")
    # 两个用例不得再直接造符号链接（回到只在管理员账户下能跑）
    import inspect

    import test_capture_saved_facts_identity as ident
    import test_layout_recovery_backend as layout

    twin = inspect.getsource(
        ident.TestUnicodeNormalization.test_two_symlinks_are_two_entries_not_normalization
    )
    assert "os.symlink" not in twin
    assert "symlink_to" not in inspect.getsource(layout.test_a15_bad_files_do_not_block_the_listing)


# ---------------------------------------------------------------------------------------------
# 非管理员 Windows 上 `taskkill /T /F` 不可靠：scripts/ci 里结束进程树只许走 proctree
# ---------------------------------------------------------------------------------------------
_CI_DIR = Path(__file__).resolve().parents[1] / "scripts" / "ci"


def _proctree_calls(path: Path) -> set[str]:
    """`proctree.<name>(…)` 在这个文件里被调用的名字（AST，不是子串）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "proctree"
    }


def test_ci_scripts_never_spawn_taskkill_and_use_one_process_tree_implementation():
    """主语：scripts/ci 里每个**构造 argv 的字面量**（不是 docstring）。

    hosted windows-latest 是管理员账户，`taskkill /T /F` 在那里表现正常；非管理员（Windows Lab、
    用户机器）上它既慢又枚举不全（agent_verify 的超时 30 s > 用例的 20 s 上限、package_smoke
    的 worker 残留）。三处调用方必须共用 `proctree`，不再各自裸调 taskkill。"""
    offenders = []
    for path in sorted(_CI_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, (ast.List, ast.Tuple))
                and node.elts
                and isinstance(node.elts[0], ast.Constant)
                and isinstance(node.elts[0].value, str)
                and node.elts[0].value.lower().startswith("taskkill")
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"scripts/ci 里还有裸 taskkill argv：{offenders}"

    assert {"kill_tree", "spawn"} <= _proctree_calls(_CI_DIR / "agent_verify.py")
    assert {"kill_tree", "tree_gone"} <= _proctree_calls(_CI_DIR / "package_smoke.py")
    assert "terminate_pid" in _proctree_calls(_CI_DIR / "cleanup.py")


def test_proctree_kills_a_live_tree_including_grandchild(tmp_path):
    """行为：根进程还活着时，`kill_tree` 收得到整棵树（含孙进程）。判据是孙进程的 pid **不存在**，不是「发过信号」。"""
    sys.path.insert(0, str(_CI_DIR))
    try:
        import proctree
    finally:
        sys.path.remove(str(_CI_DIR))
    pid_file = tmp_path / "grandchild.pid"
    child = (
        "import subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(g.pid))\n"
        "time.sleep(600)\n"
    )
    kwargs = {"start_new_session": True} if os.name != "nt" else {}
    proc = proctree.spawn(
        [sys.executable, "-c", child],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )
    grandchild = None
    try:
        deadline = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        grandchild = int(pid_file.read_text(encoding="utf-8"))
        assert proctree.is_alive(grandchild)
        assert proctree.kill_tree(proc) is not None
        proc.wait(timeout=20)
        assert proctree.tree_gone(proc, 20)
        deadline = time.monotonic() + 20
        while proctree.is_alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not proctree.is_alive(grandchild), "孙进程成了孤儿"
    finally:
        if grandchild is not None and proctree.is_alive(grandchild):
            proctree.terminate_pid(grandchild)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@pytest.mark.skipif(
    os.name != "nt", reason="Job Object 语义：POSIX 的进程组随根进程被回收后无从寻址"
)
def test_proctree_job_reaches_a_descendant_whose_parents_are_all_gone(tmp_path):
    """行为：根进程与中间进程都**已退出**、叶子仍在时，`kill_tree` 靠 Job Object 仍收得到叶子。
    叶子的父进程（中间进程）已死，进程快照回退顺着父子链从根往下找不到它——只有 Job 路径能过。"""
    sys.path.insert(0, str(_CI_DIR))
    try:
        import proctree
    finally:
        sys.path.remove(str(_CI_DIR))
    pid_file = tmp_path / "leaf.pid"
    mid = (
        "import subprocess, sys\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(g.pid))\n"
    )
    root = f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {mid!r}]).wait()\n"
    proc = proctree.spawn(
        [sys.executable, "-c", root],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    leaf = None
    try:
        proc.wait(timeout=30)  # 根与中间进程都已退出
        leaf = int(pid_file.read_text(encoding="utf-8"))
        assert proc.tavotto_job is not None, "进程没放进 Job，这条用例没有意义"
        assert proctree.is_alive(leaf), "前提：叶子必须在根进程退出后仍然活着"
        assert proctree.kill_tree(proc) == "job"
        assert proctree.tree_gone(proc, 20)
        deadline = time.monotonic() + 20
        while proctree.is_alive(leaf) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not proctree.is_alive(leaf), "叶子成了孤儿"
    finally:
        if leaf is not None and proctree.is_alive(leaf):
            proctree.terminate_pid(leaf)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# --- 真窗口用例（tests/desktop_windows/）随产品改版失效的两处前提 -------------------------
# 真窗口用例只在 nightly / Windows Lab 里跑，普通 CI 看不到它们过期（10-21 起一直红、没人发现）。
# 这里在普通 CI 上钉住两处前提：用例引用的选择器必须仍在前端源码里，且用例不再拿「放大
# 取景前量到的尺寸」去比「取景改变之后量到的尺寸」。

_DESKTOP_WINDOW_TESTS = Path(__file__).parent / "desktop_windows"
_WEB_SRC = Path(__file__).resolve().parents[1] / "web" / "src"


def test_desktop_window_picker_test_leaves_the_tutorial_welcome_first():
    """全新配置目录的第一屏是新手引导（`StoryHost`：`aria-modal` 的整屏 fixed 层，底下的主页 inert
    且被盖住；ADR 0229 起替换三步教程的欢迎页），用户必须先点「跳过，直接进入工作台」才点得到主页的
    「导入我的脚本」。真窗口用例若直接点主页按钮就是 `element click intercepted`——点不到不是用例的毛病，
    是用户也点不到，所以用例要走用户走的那条路。"""
    exit_selector = "data-story-leave"
    story = (_WEB_SRC / "components" / "onboarding" / "story" / "StoryOnboarding.tsx").read_text(
        encoding="utf-8"
    )
    shell = (_WEB_SRC / "components" / "onboarding" / "StoryHost.tsx").read_text(encoding="utf-8")
    assert exit_selector in story, "引导的出口选择器改了：真窗口用例要跟着改"
    assert 'aria-modal="true"' in shell and "fixed inset-0" in shell, (
        "引导层不再整屏盖住主页：这条前提（以及用例里先离开引导）可以重新评估"
    )
    for name in ("test_file_picker.py", "test_home_drop.py"):
        src = (_DESKTOP_WINDOW_TESTS / name).read_text(encoding="utf-8")
        first_click = src.index("d.click(d.find(")
        assert src.startswith(f'd.click(d.find("[{exit_selector}]"))', first_click), (
            f"{name} 的第一次点击不是离开新手引导（全新配置目录的第一屏），点不到底下的主页"
        )


def test_desktop_window_paste_test_compares_sizes_within_one_view():
    """粘贴第二个对象会让画布从单图编辑切到多图排版并重新取景（#1292），屏幕上的 px 尺度随之变。
    用例若拿粘贴前量的 `original` 去比粘贴后量的对象，就把取景缩放当成了「粘贴没读系统剪贴板」。
    正确的量法：粘贴之后在同一个取景里量原对象与新对象，比它们的比值。"""
    src = (_DESKTOP_WINDOW_TESTS / "test_clipboard.py").read_text(encoding="utf-8")
    body = src[src.index("def test_paste_reads_what_another_app_put_there") :]
    tail = body[body.index("assert len(new) == 1") :]
    assert "original[" not in tail, "粘贴后的尺寸不能和粘贴前量的原对象比：取景已经变了"
    assert "rect(d, oid)" in tail, "粘贴之后要在同一个取景里重新量原对象"


def test_msix_private_store_data_is_copied_back_without_overwriting(tmp_path, monkeypatch):
    """#1574 善后：0.20 之前从 MSIX 宿主（Codex 桌面版）拉起的 Tavotto，数据在
    `%LOCALAPPDATA%\\Packages\\<包>\\LocalCache\\...`。脱包后真实目录里没有这些：
    补回缺的、不覆盖已有的、原件不删。（真机的重定向行为只能在 Windows 上验。）"""
    from tavotto.engine import msixmigrate

    local = tmp_path / "Local"
    pkg = local / "Packages" / "OpenAI.Codex_x" / "LocalCache" / "Local" / "Tavotto" / "origin"
    pkg.mkdir(parents=True)
    (pkg / "a.json").write_text("pkg", encoding="utf-8")
    (pkg / "b.json").write_text("pkg", encoding="utf-8")
    real = tmp_path / "data"
    (real / "origin").mkdir(parents=True)
    (real / "origin" / "b.json").write_text("real", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(real))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(msixmigrate, "_is_windows", lambda: True)
    monkeypatch.setattr(msixmigrate.msixbreakaway, "has_package_identity", lambda **_k: False)
    msixmigrate.run_once()
    assert (real / "origin" / "a.json").read_text(encoding="utf-8") == "pkg"
    assert (real / "origin" / "b.json").read_text(encoding="utf-8") == "real"
    assert (pkg / "b.json").read_text(encoding="utf-8") == "pkg"


def test_codex_on_windows_runs_with_unelevated_sandbox(monkeypatch):
    """TVD-BCZ0：Windows 上 Codex 默认沙盒起不来（所有命令启动前被拒、0 命令 0 写入），
    `-c windows.sandbox="unelevated"` 是 Lab 真机验证过的修法；转换与修复会话都要带。"""
    from tavotto.engine import ai_agents

    monkeypatch.setattr(ai_agents.os, "name", "nt")
    codex = ai_agents.CodexAgent()
    run = codex.build_command(ai_agents.RunContext(argv=["codex"], prompt="p", cwd="C:\\w")).argv
    fix = codex.build_fix_command(
        ai_agents.FixRunContext(
            argv=["codex"],
            prompt="p",
            cwd="C:\\w",
            mcp_command=["m", "fix-mcp"],
            mcp_name="tavotto_fix",
            token_env="T",
            tool_timeout_s=10,
        )
    ).argv
    for argv in (run, fix):
        assert 'windows.sandbox="unelevated"' in argv


def test_codex_convert_on_windows_has_unelevated_sandbox_and_tavotto_write_tool(monkeypatch):
    """TVD-BCZ0（Lab run 20261102T055146Z-8fc66e）：unelevated 沙盒里 Codex 自带的写文件工具一律 `Failed to write file`，
    所以 Windows 上的转换 argv 必须同时带 `windows.sandbox="unelevated"`（命令能跑）与 Tavotto 代写目标的 MCP 注入
    （目标文件由沙盒外的 Tavotto 写）；令牌只以环境变量名出现。"""
    from tavotto.engine import ai_agents, convertwrite

    monkeypatch.setattr(ai_agents.os, "name", "nt")
    mcp = ai_agents.ConvertMcp(
        command=[
            "C:\\T\\tavotto-cli.exe",
            "fix-mcp",
            "--url",
            "http://127.0.0.1:5089",
            "--convert-id",
            "s1",
        ],
        name=convertwrite.CONVERT_SERVER_NAME,
        token_env=convertwrite.CONVERT_TOKEN_ENV,
    )
    argv = (
        ai_agents.CodexAgent()
        .build_command(
            ai_agents.RunContext(argv=["codex"], prompt="p", cwd="C:\\w", convert_mcp=mcp)
        )
        .argv
    )
    assert 'windows.sandbox="unelevated"' in argv
    assert any(a.startswith("mcp_servers.tavotto_convert.command=") for a in argv)
    assert 'mcp_servers.tavotto_convert.env_vars=["TAVOTTO_CONVERT_TOKEN"]' in argv
    assert 'mcp_servers.tavotto_convert.default_tools_approval_mode="approve"' in argv


def test_codex_windows_convert_switch_picks_danger_full_access_or_unelevated(monkeypatch):
    """TVD-BCZ0 方案 B：设置里的「转换时允许 AI 不受沙盒限制」打开时，Windows 转换 argv 是 `--sandbox danger-full-access`
    （不再带 `windows.sandbox` 覆盖）；关闭（默认）时仍是 workspace-write + unelevated。改图 / 修复会话不受开关影响。"""
    from tavotto.engine import ai_agents

    monkeypatch.setattr(ai_agents.os, "name", "nt")

    def argv(on):
        return (
            ai_agents.CodexAgent()
            .build_command(
                ai_agents.RunContext(
                    argv=["codex"],
                    prompt="p",
                    cwd="C:\\w",
                    convert_task=True,
                    convert_unsandboxed=on,
                )
            )
            .argv
        )

    on, off = argv(True), argv(False)
    assert on[on.index("--sandbox") + 1] == "danger-full-access"
    assert not any("windows.sandbox" in a for a in on)
    assert off[off.index("--sandbox") + 1] == "workspace-write"
    assert 'windows.sandbox="unelevated"' in off


def _pip_says(env, target):
    """真起一个 pip 进程，让它在输出里报出带中文的路径；按 Tavotto 的口径（UTF-8、坏字节替换）解码。"""
    argv = [sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", str(target)]
    r = subprocess.run(
        argv, capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=180
    )
    return r.stdout + r.stderr


def test_owned_pip_output_with_a_chinese_path_decodes_cleanly(tmp_path, monkeypatch):
    """#1601：Tavotto 自管的 pip 子进程经 `runtime.pip_child_env` 补 UTF-8，中文 Windows（cp936）上
    pip 报错里的中文路径按 UTF-8 解码不出乱码。真进程、真管道，不 mock 解码。

    前提反证：本机标准流默认编码不是 UTF-8（Windows Lab 的 zh-CN）时，同一条命令不补环境就必须是乱码——
    否则这条用例在这台机器上证明不了什么。UTF-8 默认的机器（mac / Linux）上前提反证不适用，只断言正路。"""
    import locale

    from tavotto.engine import runtime

    monkeypatch.setattr(runtime, "is_owned_python", lambda _p: True)
    target = tmp_path / "中文目录 测试" / "不存在的包"
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}

    fixed = _pip_says(runtime.pip_child_env(sys.executable, base), target)
    assert "中文目录" in fixed, fixed[-400:]
    assert "�" not in fixed, fixed[-400:]

    if locale.getpreferredencoding(False).replace("-", "").lower() != "utf8":
        raw = _pip_says(base, target)
        assert "中文目录" not in raw, "前提不成立：不补 UTF-8 也没乱码，这台机器上反证不了"


@pytest.mark.skipif(os.name != "nt", reason="260 字符限制只在 Windows 上存在")
def test_convert_candidate_workspace_survives_paths_over_260_chars(tmp_path, monkeypatch):
    """issue #1623：项目里数据文件的相对路径很深时，转换候选工作区（data_dir/cache/ai_convert/<sid>/project_context/…）
    超过 260 字符也要建得出来（`LongPathsEnabled=0` 下曾 WinError 206 → internal_error）。"""
    from tavotto.engine import ai_convert, convertcontext, longpath

    monkeypatch.setattr(ai_convert, "CONVERT_DIR", tmp_path / "convert")
    figs = tmp_path / "figs"
    # 项目侧路径约 240 字符（普通 API 还能读），候选侧多出 convert/<sid>/project_context 约 30 字符 → 超 260
    room = 240 - len(str(figs / "measurement.csv")) - 1
    parts = []
    while room > 0:
        parts.append(("实验数据目录" * 10)[: min(60, room - 1)] or "d")
        room -= len(parts[-1]) + 1
    rel_dir = Path(*parts)
    long_dir = longpath.long(figs / rel_dir)
    long_dir.mkdir(parents=True)
    (long_dir / "measurement.csv").write_bytes(b"x,y\n1,2\n")
    script = figs / "fig.R"
    script.write_bytes(f'd <- read.csv("{(rel_dir / "measurement.csv").as_posix()}")\n'.encode())
    cand = ai_convert.create_candidate(
        "0123456789ab", script, figs, "fig.R", library=None, source_language="r"
    )
    try:
        assert len(str(cand.dir / convertcontext.DIRECTORY / rel_dir / "measurement.csv")) > 260
        copied = longpath.long(cand.dir / convertcontext.DIRECTORY / rel_dir / "measurement.csv")
        assert copied.read_bytes() == b"x,y\n1,2\n"
        assert not str(cand.dir).startswith("\\\\?\\")  # 给 Codex 的路径保持普通形式
    finally:
        ai_convert.remove_dir(cand.dir)
        assert not os.path.exists(longpath.extended(cand.dir))


# --- AI 修复 run_command：Windows 没有沙盒，默认调用直接走第②档的卡（TVD-V7R4，ADR 0149 §七 修订 2026-11-06）
# 判据的主语：真 Windows 上**命令留下的标记文件**，不看工具返回值；卡片由替身 asker 点「是」。
def _windows_fix_ctx(tmp_path, monkeypatch):
    from tests.test_fixtools_change import change_ctx

    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    for name, value in (
        ("USERPROFILE", home),
        ("HOME", home),
        ("TAVOTTO_CONFIG_DIR", cfg),
        ("TAVOTTO_DATA_DIR", data),
    ):
        monkeypatch.setenv(name, str(value))
    (cfg / "config.json").write_bytes(b'{"ai": {"providers": []}}')
    box = type("Box", (), {"home": home, "proj": proj, "cfg": cfg, "data": data, "tmp": tmp_path})
    return change_ctx(box)


def _run_command(ctx, argv):
    from tests.test_fixtools import call

    return call(ctx, "run_command", {"argv": argv, "timeout_s": 60})


@pytest.mark.skipif(os.name != "nt", reason="真 Windows 才有 Job Object 与 .bat 语义")
def test_ai_command_runs_after_the_card_and_its_background_child_cannot_outlive_it(
    tmp_path, monkeypatch
):
    ctx = _windows_fix_ctx(tmp_path, monkeypatch)
    ran, late = tmp_path / "ran.txt", tmp_path / "late.txt"
    child = f"import time; time.sleep(6); open({str(late)!r}, 'w').write('x')"
    code = (
        "import subprocess, sys\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        f"open({str(ran)!r}, 'w').write('x')\n"
    )
    r = _run_command(ctx, [sys.executable, "-c", code])
    assert not r.is_error, r.content
    assert ran.exists() and ctx.asker.cards[0]["danger"] is True
    assert "processes_left" not in r.content
    time.sleep(8)
    assert not late.exists()  # 后台孙进程被 Job Object 收掉，绕不过核对与放锁


@pytest.mark.skipif(os.name != "nt", reason="真 Windows 才有 .bat 语义")
@pytest.mark.parametrize("spelling", ["full_path", "bare_name_on_path"])
def test_ai_command_starts_a_conda_style_batch_file(tmp_path, monkeypatch, spelling):
    """Anaconda 的 condabin 里只有 conda.bat，模型写 `conda install …` 时要真能起来。"""
    ctx = _windows_fix_ctx(tmp_path, monkeypatch)
    tools = tmp_path / "cond abin"  # 路径带空格：批处理走 cmd.exe，引号要对
    tools.mkdir()
    out = tmp_path / "bat-ran.txt"
    (tools / "fakeconda.bat").write_text(f'@echo off\r\necho %1> "{out}"\r\n', encoding="ascii")
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    program = str(tools / "fakeconda.bat") if spelling == "full_path" else "fakeconda"
    r = _run_command(ctx, [program, "install"])
    assert not r.is_error, r.content
    assert out.read_text(encoding="ascii").strip() == "install"
    assert "fakeconda.bat" in ctx.asker.cards[0]["command"].lower()  # 卡上是实际执行的全路径


@pytest.mark.skipif(os.name != "nt", reason="解析只在 Windows 上做")
@pytest.mark.parametrize("named", [False, True], ids=["base", "named"])
def test_ai_command_bare_conda_uses_the_install_that_owns_the_environment(
    tmp_path, monkeypatch, named
):
    """TVD-V7R4：未枚举环境，PATH 没有 conda；从应用真实上下文定位所属安装并真正执行。"""
    from types import SimpleNamespace

    from tavotto import app as appmod
    from tavotto.engine.fixtools import command

    ctx = _windows_fix_ctx(tmp_path, monkeypatch)
    ctx.environments.clear()
    root = ctx.home / "miniconda3"
    prefix = root / "envs" / "research" if named else root
    prefix.mkdir(parents=True)
    (prefix / "python.exe").touch()  # 环境解释器只用来分类；命令与 freeze 各有执行器
    (prefix / "conda-meta").mkdir()
    (root / "conda-meta").mkdir(exist_ok=True)
    conda = root / "Scripts" / "conda.exe"
    conda.parent.mkdir()
    # 用真实 Python 充当 conda 可执行文件；保留其原标准库与 DLL 来源，不装 Conda、不联网。
    base = Path(sys.base_prefix)
    shutil.copy2(base / "python.exe", conda)
    for dll in base.glob("python*.dll"):
        shutil.copy2(dll, conda.parent / dll.name)
    monkeypatch.setenv("PYTHONHOME", str(base))
    monkeypatch.setenv("PATH", str(Path(os.environ["SystemRoot"]) / "System32"))
    monkeypatch.delenv("CONDA_EXE", raising=False)
    facts = appmod._fix_session_env(
        SimpleNamespace(
            plan=SimpleNamespace(
                interpreter=str(prefix / "python.exe"), environment={"source": "conda"}
            )
        )
    )
    ctx.env_prefixes = facts["env_prefixes"]
    ctx.current_environment = facts["current_environment"]
    assert ctx.environments == {}
    out = tmp_path / "conda-ran.txt"
    code = f"open({str(out)!r}, 'w').write('x')"
    r = _run_command(ctx, ["conda", "-c", code])
    assert not r.is_error, r.content
    assert out.exists()
    assert ctx.asker.cards[0]["command"] == command.scrub(command._shown([str(conda), "-c", code]))
    assert command.writable_envs(ctx) == [(os.path.realpath(prefix), str(prefix / "python.exe"))]
    assert any(py == str(prefix / "python.exe") for py in ctx.environments.values())


def test_environment_diagnostics_retries_sharing_conflict_with_newest_cache(tmp_path, monkeypatch):
    """A Windows sharing violation cannot silently retain an expired package row."""
    import json

    from tavotto.engine import atomicio, envdiag

    monkeypatch.setattr(envdiag.config, "data_dir", lambda: tmp_path / "data")
    key = envdiag._key(tmp_path / "project")
    path = envdiag._path(key)
    path.parent.mkdir(parents=True)
    path.write_text('[{"requested": ["expired-package"]}]', encoding="utf-8")
    envdiag._cache[key] = [{"requested": ["old-snapshot"]}]
    replace = atomicio.os.replace
    calls = []

    def sharing_once(src, dst):
        if str(dst) == str(path):
            calls.append(str(dst))
            if len(calls) == 1:
                # Another observation arrived while the first atomic write failed.
                with envdiag._lock:
                    envdiag._cache[key] = [{"requested": ["newest"]}]
                exc = PermissionError(13, "simulated Windows sharing violation")
                exc.winerror = 32
                raise exc
        return replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", sharing_once)
    try:
        envdiag._save(key, path)
        assert len(calls) == 2
        assert json.loads(path.read_text(encoding="utf-8")) == [{"requested": ["newest"]}]
    finally:
        envdiag._cache.pop(key, None)


def test_environment_diagnostics_does_not_retry_other_replace_errors(tmp_path, monkeypatch):
    from tavotto.engine import atomicio, envdiag

    monkeypatch.setattr(envdiag.config, "data_dir", lambda: tmp_path / "data")
    key = envdiag._key(tmp_path / "project")
    path = envdiag._path(key)
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    envdiag._cache[key] = [{"requested": ["newest"]}]
    replace = atomicio.os.replace
    calls = []

    def disk_full(src, dst):
        if str(dst) == str(path):
            calls.append(str(dst))
            raise OSError(errno.ENOSPC, "simulated full disk")
        return replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", disk_full)
    try:
        envdiag._save(key, path)
        assert len(calls) == 1
        assert path.read_text(encoding="utf-8") == "[]"
        assert list(path.parent.glob("*.tmp")) == []
    finally:
        envdiag._cache.pop(key, None)


def test_environment_diagnostics_retries_again_on_access_after_a_long_lock(tmp_path, monkeypatch):
    from tavotto.engine import atomicio, envdiag

    monkeypatch.setattr(envdiag.config, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(envdiag, "_SHARING_RETRY_DELAYS_S", (0, 0))
    project = tmp_path / "project"
    key = envdiag._key(project)
    path = envdiag._path(key)
    path.parent.mkdir(parents=True)
    path.write_text('[{"requested": ["expired-package"]}]', encoding="utf-8")
    retained = [{"requested": ["newest"], "finished_at": time.time()}]
    envdiag._cache[key] = retained
    replace = atomicio.os.replace
    blocked = True
    written = threading.Event()

    def sharing_then_release(src, dst):
        if str(dst) == str(path):
            if blocked:
                exc = PermissionError(13, "simulated Windows sharing violation")
                exc.winerror = 32
                raise exc
            result = replace(src, dst)
            written.set()
            return result
        return replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", sharing_then_release)
    try:
        envdiag._save(key, path)
        assert key in envdiag._pending_writes
        assert "expired-package" in path.read_text(encoding="utf-8")
        blocked = False
        assert [row["requested"] for row in envdiag.recent(project)] == [["newest"]]
        assert written.wait(5), "the next access did not schedule another write"
        with envdiag._write_lock:
            assert json.loads(path.read_text(encoding="utf-8")) == retained
        assert key not in envdiag._pending_writes
    finally:
        envdiag._cache.pop(key, None)
        envdiag._pending_writes.discard(key)


@pytest.mark.skipif(os.name != "nt", reason="requires real Windows file sharing")
def test_environment_diagnostics_recovers_after_windows_reader_closes(tmp_path, monkeypatch):
    """Hold the destination open to exercise the real Windows replace failure."""
    from tavotto.engine import atomicio, envdiag

    monkeypatch.setattr(envdiag.config, "data_dir", lambda: tmp_path / "data")
    key = envdiag._key(tmp_path / "project")
    path = envdiag._path(key)
    path.parent.mkdir(parents=True)
    path.write_text('[{"requested": ["expired-package"]}]', encoding="utf-8")
    envdiag._cache[key] = [{"requested": ["retained-package"]}]
    replace = atomicio.os.replace
    sharing_failure = threading.Event()

    def observe_replace(src, dst):
        try:
            return replace(src, dst)
        except OSError as exc:
            if str(dst) == str(path) and getattr(exc, "winerror", None) in (5, 32, 33):
                sharing_failure.set()
            raise

    monkeypatch.setattr(atomicio.os, "replace", observe_replace)
    thread = threading.Thread(target=envdiag._save, args=(key, path))
    try:
        with path.open("rb"):
            thread.start()
            assert sharing_failure.wait(5), "the Windows replace did not encounter a sharing error"
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert json.loads(path.read_text(encoding="utf-8")) == [{"requested": ["retained-package"]}]
    finally:
        thread.join(timeout=5)
        envdiag._cache.pop(key, None)


# --------------------------------------------------------------------------- 修改方案的脚本修改：换行风格（ADR 0206 PR 6）
# Windows 上 Agent / CLI 以文本模式写回脚本（`write_text`）会把整份 LF 写成 CRLF（或相反）：方案里的 diff 变成整份、
# 应用后用户脚本的换行风格被悄悄改掉。候选字节进方案前归一到原脚本的风格；原文混用时不动。POSIX 上同样可跑（用字节构造）。
@pytest.mark.parametrize(
    "base, new, want",
    [
        (b"a\nb\nc\n", b"a\r\nB\r\nc\r\n", b"a\nB\nc\n"),  # 原文 LF、候选 CRLF → 去成 LF
        (b"a\r\nb\r\nc\r\n", b"a\nB\nc\n", b"a\r\nB\r\nc\r\n"),  # 原文 CRLF、候选 LF → 补成 CRLF
        (b"a\r\nb\r\n", b"a\r\nB\r\n", b"a\r\nB\r\n"),  # 已经一致：不重复补 \r
        (b"a\r\nb\nc\n", b"a\nB\r\nc\n", b"a\nB\r\nc\n"),  # 原文混用：不动
        (b"no newline", b"x\r\ny\n", b"x\r\ny\n"),  # 原文没有换行：不动
        (b"a\nb\n", b"a\rb\r\n", b"a\rb\n"),  # 孤立的 CR 原样保留
    ],
)
def test_script_plan_candidate_newlines_follow_the_original_script(base, new, want):
    from tavotto.engine import changeplan

    assert changeplan.match_newlines(base, new) == want


@pytest.mark.parametrize("base_eol, agent_eol", [(b"\n", b"\r\n"), (b"\r\n", b"\n")])
def test_script_plan_diff_counts_only_real_changes_when_the_agent_rewrites_newlines(
    base_eol, agent_eol
):
    from tavotto.engine import changeplan

    lines = [b"import x", b"ax.set_title('old')", b"ax.plot(1)", b"print(1)"]
    base = base_eol.join(lines) + base_eol
    edited = [lines[0], b"ax.set_title('new')", *lines[2:]]
    agent = agent_eol.join(edited) + agent_eol  # 文本模式写回后的样子：整份换了换行
    assert changeplan.script_diff("fig.py", base, agent)[1:] != (1, 1), (
        "不归一时 diff 是整份（这条是对照）"
    )
    fixed = changeplan.match_newlines(base, agent)
    _diff, added, removed = changeplan.script_diff("fig.py", base, fixed)
    assert (added, removed) == (1, 1)
    assert fixed.count(base_eol) == len(lines) and (base_eol == b"\r\n" or b"\r" not in fixed)


# --- inspect_environment：探测代码不许起子进程（Lab：platform.release() 在 Windows 上会 `cmd /c ver`，被试跑守卫拦出附注、JSON 读不回）
#: 只读解释器自身、不经 `uname()` / `win32_ver()` 的 `platform` 函数（Windows 分支内外都可用）
_PLATFORM_NO_UNAME = frozenset({"python_version", "python_implementation", "python_version_tuple"})


def _platform_calls(nodes) -> set[str]:
    """一组 AST 节点里所有 `platform.<名字>(...)` 调用的名字（按结构认调用，不按源码子串）。"""
    return {
        n.func.attr
        for node in nodes
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "platform"
    }


def _is_win32_test(test) -> bool:
    """`sys.platform == "win32"`（正面形式）。"""
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Attribute)
        and isinstance(test.left.value, ast.Name)
        and test.left.value.id == "sys"
        and test.left.attr == "platform"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "win32"
    )


def test_inspect_environment_probe_never_goes_through_platform_uname_on_windows():
    """按 AST 判（#2428 Codex）：Windows 分支里一个经 `uname()` 的 `platform.*` 调用都没有（`machine()` 也不行），
    且只有 Windows 分支之外（`else`）才调 `platform.system / release / machine`。"""
    from tavotto.engine.fixtools import observe

    tree = ast.parse(observe._INSPECT_SRC)
    branches = [n for n in ast.walk(tree) if isinstance(n, ast.If) and _is_win32_test(n.test)]
    assert len(branches) == 1, '探测代码里应恰有一个 `if sys.platform == "win32":` 分支'
    win = branches[0]
    assert _platform_calls(win.body) <= _PLATFORM_NO_UNAME, _platform_calls(win.body)
    assert any(
        isinstance(n, ast.Attribute) and n.attr == "getwindowsversion"
        for b in win.body
        for n in ast.walk(b)
    )
    # 分支之外（模块顶层的其余语句）也只许用不经 uname 的那几个
    rest = [stmt for stmt in tree.body if stmt is not win]
    assert _platform_calls(rest) <= _PLATFORM_NO_UNAME, _platform_calls(rest)
    # 非 Windows 的展示保持原样
    assert {"system", "release", "machine"} <= _platform_calls(win.orelse)


def test_inspect_environment_answer_is_one_clean_json_document_without_guard_notes(tmp_path):
    from tavotto.engine.fixtools import REGISTRY, FixContext, run_tool

    ctx = FixContext.for_fix_session(
        "s1", tmp_path, home=tmp_path, case_insensitive=False, environments={"e": sys.executable}
    )
    r = run_tool(REGISTRY["inspect_environment"], ctx, {"env": "e"}, None)
    assert not r.is_error
    info = json.loads(
        r.content
    )  # 整份内容就是一个 JSON 文档：后面不许多出 blocked_spawns / blocked_writes 附注
    assert info["platform"] and info["os_sandbox"]


@pytest.mark.skipif(
    os.name != "nt", reason="真实的 Windows 系统文案（FormatMessageW）与真实的扩展加载器"
)
def test_os_policy_block_texts_are_real_and_the_loader_shape_matches(tmp_path, monkeypatch, capsys):
    """TVD-4H2M：「系统安全策略拦下编译扩展」的识别建立在两条假设上，只有真 Windows 能证——

    1. `ctypes.FormatError(4551)` / `(1260)` 是两句真实、互不相同的系统文案（不是「找不到错误号」的占位）；
    2. CPython 加载器报的 `DLL load failed while importing <名字>: <文案>` 里的文案与本进程 `ctypes.FormatError` 同语言、同字
       （用一个垃圾 `.pyd` 真触发加载器，拿 193「不是有效的 Win32 应用程序」对比）。

    4550–4562 各号与 1260 的原文都打印出来（`capsys.disabled()`，不加 -s 也看得到），供维护者在中文 Windows 上核对闭集。"""
    import ctypes
    import importlib

    from tavotto.engine import bridgeboot

    norm = bridgeboot._policy_text
    placeholder = ctypes.FormatError(bridgeboot._INVALID_WINERROR)
    texts = {code: ctypes.FormatError(code) for code in (*range(4550, 4563), 1260)}
    with capsys.disabled():
        print(f"\n[os-policy] placeholder: {placeholder!r}")
        for code, text in texts.items():
            print(f"[os-policy] {code}: {text!r}")
    app_control, group = norm(texts[4551]), norm(texts[1260])
    assert app_control and group and app_control != group
    assert norm(placeholder) not in (app_control, group)
    if ctypes.windll.kernel32.GetUserDefaultUILanguage() == 0x0804:
        # 反馈包 TVD-4H2M 里的系统原文（简体中文 Windows）：把 4551 这个号与那份真实报错钉在一起。
        # 只在简体中文界面语言下判；别的语言由上面的「真实、互不相同、非占位」三条看护。
        assert "应用程序控制策略已阻止此文件" in texts[4551], texts[4551]
    for code, policy in ((4551, "app_control"), (1260, "group_policy")):
        exc = ImportError(f"DLL load failed while importing parsing: {ctypes.FormatError(code)}")
        assert bridgeboot.os_policy_block_facts(exc) == {"winerror": code, "policy": policy}

    site = tmp_path / "site"
    (site / "JunkPkg").mkdir(parents=True)
    (site / "JunkPkg" / "__init__.py").write_text("", encoding="utf-8")
    (site / "JunkPkg" / "_ext.pyd").write_bytes(b"this is not a DLL")
    monkeypatch.syspath_prepend(str(site))
    importlib.invalidate_caches()
    with pytest.raises(ImportError) as err:
        importlib.import_module("JunkPkg._ext")
    exc = err.value
    with capsys.disabled():
        print(f"[os-policy] loader: name={exc.name!r} path={exc.path!r} msg={exc.msg!r}")
    head, _, said = exc.msg.partition(": ")
    assert head == "DLL load failed while importing _ext", exc.msg
    assert norm(said) == norm(ctypes.FormatError(193)), (said, ctypes.FormatError(193))
    # 193 不在闭集：这条真实的加载失败不是策略拦截；模块名按被拦文件所在的 sys.path 目录取顶层包
    assert bridgeboot.os_policy_block_facts(exc) == {}
    assert bridgeboot._policy_module(exc.path) == "JunkPkg"
    sys.modules.pop("JunkPkg", None)


class _SharingViolation(PermissionError):
    """跨平台拿到 Windows 的共享冲突：杀毒 / 别的进程读着注册表时 os.replace 抛的就是它。"""

    def __init__(self, winerror: int):
        super().__init__(13, "The process cannot access the file")
        self.winerror = winerror


def _registry_after_native_capture(tmp_path, monkeypatch, *, failures, winerror, concurrent=None):
    """让注册表的前 `failures` 次 replace 撞上共享冲突，再走 `/build` 的那一处登记（#2464）。"""
    from tavotto import app as appmod
    from tavotto.engine import atomicio

    monkeypatch.setattr(appmod.time, "sleep", lambda _s: None)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        if Path(dst).name == "tavotto_registry.json":
            calls["n"] += 1
            if calls["n"] <= failures:
                if concurrent is not None and calls["n"] == 1:
                    concurrent()
                raise _SharingViolation(winerror)
        return real_replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", flaky_replace)
    appmod._register_native_capture(tmp_path, "fig.R", ["plot"])
    return json.loads((tmp_path / "tavotto_registry.json").read_text(encoding="utf-8")), calls["n"]


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_native_r_build_registration_survives_a_brief_windows_sharing_violation(
    tmp_path, monkeypatch, winerror
):
    """#2464：Windows 上取图登记撞上一瞬的共享冲突，不该让整次「用 R 运行」失败。"""
    cfg, attempts = _registry_after_native_capture(
        tmp_path, monkeypatch, failures=3, winerror=winerror
    )
    assert attempts == 4
    assert cfg["scripts"]["fig.R"]["stems"] == ["plot"]


def test_native_r_build_registration_retry_rereads_a_registry_changed_meanwhile(
    tmp_path, monkeypatch
):
    """重试前重读注册表：被占住的那段时间里别的进程登记的脚本，不能被这次重试盖掉。"""

    def other_process_registers():
        (tmp_path / "tavotto_registry.json").write_text(
            json.dumps({"version": 1, "scripts": {"other.py": {"entry": "main", "stems": ["b"]}}}),
            encoding="utf-8",
        )

    cfg, _ = _registry_after_native_capture(
        tmp_path, monkeypatch, failures=1, winerror=32, concurrent=other_process_registers
    )
    assert cfg["scripts"]["other.py"]["stems"] == ["b"]
    assert cfg["scripts"]["fig.R"]["stems"] == ["plot"]


def test_native_r_build_registration_retry_is_bounded_and_only_for_sharing_violations(
    tmp_path, monkeypatch
):
    """一直被占住：有限次后把原错误抛出；不是共享冲突（如 WinError 3 路径不存在）不重试。"""
    from tavotto.engine import atomicio

    with pytest.raises(atomicio.AtomicWriteError) as held:
        _registry_after_native_capture(tmp_path, monkeypatch, failures=10**6, winerror=32)
    assert held.value.code == "replace_failed"
    assert not (tmp_path / "tavotto_registry.json").exists()

    calls = {"n": 0}
    real_replace = os.replace

    def missing(src, dst):
        if Path(dst).parent != tmp_path:
            return real_replace(src, dst)
        calls["n"] += 1
        raise _SharingViolation(3)

    monkeypatch.setattr(atomicio.os, "replace", missing)
    from tavotto import app as appmod

    with pytest.raises(atomicio.AtomicWriteError):
        appmod._register_native_capture(tmp_path, "fig.R", ["plot"])
    assert calls["n"] == 1
    monkeypatch.setattr(atomicio.os, "replace", real_replace)


def test_every_registration_path_survives_a_brief_windows_sharing_violation(tmp_path, monkeypatch):
    """合并组 run 50261065084：脚本跑成功了，登记撞上一瞬的 WinError 5，准备会话落成 partial。重试在 `discover.register`
    里，试运行 / 准备会话 / R 取图共用；每次重读注册表，中间别的进程登记的脚本不丢。"""
    from tavotto.engine import atomicio, discover

    monkeypatch.setattr("time.sleep", lambda _s: None)
    path = tmp_path / "tavotto_registry.json"
    real_replace, calls, written = os.replace, [], []

    def flaky(src, dst):
        if Path(dst) == path:
            calls.append(dst)
            if len(calls) == 1:
                other = {"other.py": {"entry": "main", "stems": ["b"]}}
                path.write_text(json.dumps({"version": 1, "scripts": other}), encoding="utf-8")
            if len(calls) <= 2:
                raise _SharingViolation(5)
        return real_replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", flaky)
    discover.register(tmp_path, "fig.py", ["a"], on_written=written.append)
    scripts = json.loads(path.read_text(encoding="utf-8"))["scripts"]
    assert scripts["fig.py"]["stems"] == ["a"] and scripts["other.py"]["stems"] == ["b"]
    assert len(calls) == 3 and len(written) == 1


def test_conversion_state_write_survives_a_status_poll_holding_the_file(tmp_path, monkeypatch):
    """合并组 run 50242354169：轮询正读着 meta.json，落 ready 的替换被拒，已成功的转换变成 failed。"""
    from tavotto.engine import ai_convert, atomicio

    monkeypatch.setattr(atomicio.time, "sleep", lambda _s: None)
    real_replace, calls = os.replace, []

    def flaky(src, dst):
        if Path(dst).name != ai_convert.META_NAME:  # 不比整条路径：Windows 上带长路径前缀
            return real_replace(src, dst)
        calls.append(dst)
        if len(calls) <= 2:
            raise _SharingViolation(5)
        return real_replace(src, dst)

    monkeypatch.setattr(atomicio.os, "replace", flaky)
    ai_convert._write_meta(tmp_path, {"state": "ready"})
    assert json.loads((tmp_path / ai_convert.META_NAME).read_text("utf-8")) == {"state": "ready"}
    assert len(calls) == 3


# --- 新手引导副本：Windows 260 字符路径上限（ADR 0229；Lab 2026-12-03 源码直跑 38/59 红、真窗口全程离线）------
#: 真实数据目录的长度按这么多字符算：`%LOCALAPPDATA%\Tavotto` = `C:\Users\<用户名>\AppData\Local\Tavotto`，31 + 用户名；
#: 80 = 用户名 49 字符（Windows 本地账户名上限 20，域账户 / 重定向的配置文件更长，这里再放宽）
TYPICAL_DATA_DIR_CHARS = 80


def test_onboarding_stage_copy_fits_windows_max_path_under_a_typical_data_dir():
    """没开长路径的 Windows 上一条路径最多 259 字符（Lab 实测：旧布局下最深那条 278 / 280 字符，WinError 3）。

    副本里最深的是图快照（`tavottofile\\figure_snapshots\\<子目录>\\<64 位十六进制>.json`，108 字符）；开出来之后引擎还会在
    同一层写原子写临时名（再加 `WRITE_SUFFIX_CHARS`）。整条 = 数据目录 + `\\onb\\<短 id>\\kinetics\\` + 最深那条 + 临时名后缀：
    数据目录按 80 字符算仍要低于 259（现在 80 + 151 = 231，余量 28；能容下的数据目录最长 108 字符）。临时目录名
    只比最终目录名多一个点；`prepare_copy` 先按真实根目录量（超了回 `stage_path_too_long`），再复制。

    结构性断言，非 Windows 上照样跑：模板加深一层、文件名变长、布局多一层或某段变长，这里先红。"""
    from tavotto.engine import onboardingstage as st

    data_dir = PureWindowsPath("C:/" + "x" * (TYPICAL_DATA_DIR_CHARS - 3))
    assert len(str(data_dir)) == TYPICAL_DATA_DIR_CHARS
    for name in st.TEMPLATES:
        src = st.template_dir(name)
        deepest = max(
            (PureWindowsPath(*p.relative_to(src).parts) for p in src.rglob("*")),
            key=lambda p: len(str(p)),
        )
        final = data_dir / st.STAGE_DIRNAME / "0123abcd" / st.PROJECT_DIRNAME / deepest
        total = len(str(final)) + st.WRITE_SUFFIX_CHARS
        assert total < st.MAX_PATH_CHARS, (name, total, str(deepest))
    assert st.WRITE_SUFFIX_CHARS >= len(".4294967295.9999.tmp")
    assert st._TMP_NAME.match(".0123abcd") and len(".0123abcd") == len("0123abcd") + 1
    src = Path(st.__file__).read_text(encoding="utf-8")
    body = src[src.index("def prepare_copy(") :]
    assert body.index("_path_limit()") < body.index("shutil.copytree("), (
        "prepare_copy 要在复制之前量路径长度（超限时不建、日志写明），不能等复制半途失败"
    )
    assert '"stage_path_too_long"' in body


# ---------------- 随包资源里「旁边记着大小 / 散列」的文件不许被 autocrlf 改写 ----------------
#
# 引导舞台模板的快照 blob（svg / pdf）旁边的记录写了 size_bytes 与 bytes_sha256，各模板的
# tavotto_registry.json 记了脚本的 sha256。.gitattributes 没规则时，Windows CI 检出把 svg 换成 CRLF、
# 个别 pdf 多出 1 字节，打出的包与记录对不上，`svgstore._durable_bytes` 每次抛
# 「unsafe or changed durable Figure snapshot blob」，引导副本拿不到导出级 SVG 快照（#2667）。


def _recorded_byte_resources() -> list[str]:
    """随包发出、且有记录写了其大小或散列的资源（相对仓库根，POSIX 路径）。"""
    root = Path(__file__).resolve().parent.parent
    stage = root / "src" / "tavotto" / "resources" / "onboarding_stage"
    out = [
        p.relative_to(root).as_posix()
        for p in sorted(stage.rglob("*"))
        if p.is_file()
        and (
            "figure_snapshots" in p.relative_to(stage).parts
            or p.name == "tavotto_registry.json"
            or p.suffix in (".py", ".csv")
        )
    ]
    return out


def test_shipped_resources_with_recorded_bytes_are_not_text_converted():
    """`git check-attr text` 不得为 set / auto：否则 Windows 检出会改换行，对不上记录。"""
    import subprocess

    root = Path(__file__).resolve().parent.parent
    rels = _recorded_byte_resources()
    assert rels, "没找到引导舞台的随包资源——改了路径就同步改 _recorded_byte_resources"
    assert any("/blobs/" in r and r.endswith(".svg") for r in rels)
    proc = subprocess.run(
        ["git", "check-attr", "text", "-z", "--stdin"],
        input=("\0".join(rels) + "\0").encode("utf-8"),
        capture_output=True,
        cwd=root,
        check=True,
    )
    fields = proc.stdout.decode("utf-8").split("\0")
    seen = {}
    for i in range(0, len(fields) - 2, 3):
        seen[fields[i]] = fields[i + 2]
    bad = sorted(r for r in rels if seen.get(r) != "unset")
    assert not bad, f"这些随包资源会被 autocrlf 转换（text 应为 unset）：{bad[:5]}"


def test_onboarding_stage_snapshot_blobs_match_their_records():
    """模板快照 blob 的实际字节与记录的 size_bytes / bytes_sha256 一致，且不含 CRLF 污染。"""
    import hashlib
    import json

    root = Path(__file__).resolve().parent.parent
    stage = root / "src" / "tavotto" / "resources" / "onboarding_stage"
    checked = 0

    def walk(node, blobs):
        nonlocal checked
        if isinstance(node, dict):
            if {"bytes_sha256", "size_bytes", "kind"} <= node.keys():
                blob = blobs / f"{node['bytes_sha256']}.{node['kind']}"
                data = blob.read_bytes()
                assert len(data) == node["size_bytes"], f"{blob} 大小与记录不符"
                assert hashlib.sha256(data).hexdigest() == node["bytes_sha256"], (
                    f"{blob} 散列与记录不符"
                )
                checked += 1
            for v in node.values():
                walk(v, blobs)
        elif isinstance(node, list):
            for v in node:
                walk(v, blobs)

    for snaps in sorted(stage.glob("*/tavottofile/figure_snapshots")):
        for rec in sorted(snaps.glob("*/*.json")):
            walk(json.loads(rec.read_text(encoding="utf-8")), snaps / "blobs")
    assert checked >= 30, f"只核到 {checked} 条快照记录——记录结构变了就同步改这条用例"

    for reg_path in sorted(stage.glob("*/tavotto_registry.json")):
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        for rel, entry in reg["scripts"].items():
            digest = hashlib.sha256((reg_path.parent / rel).read_bytes()).hexdigest()
            assert digest == entry["sha256"], f"{reg_path.parent.name}/{rel} 散列与登记不符"


def test_pro_activation_works_when_install_dir_ships_LICENSE(tmp_path, monkeypatch):
    """TVM-VCKA：Windows 按用户安装时 `%LOCALAPPDATA%\\Tavotto` 既是安装目录也是数据目录，安装包放了 `LICENSE` 文件；
    NTFS 不分大小写，`license\\` 目录建不出来，激活卡在「设备密钥写入失败」。在真 Windows 上用大写 `LICENSE` 钉死。"""
    from tavotto.engine import license as lic

    data = tmp_path / "Tavotto"
    data.mkdir()
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    (data / "LICENSE").write_bytes(b"GNU AFFERO GENERAL PUBLIC LICENSE")
    # 写密钥之前判断：不分大小写的文件系统（Windows / 默认 macOS）上 `license` 此刻已被 `LICENSE` 占着
    case_insensitive = (data / "license").exists()
    lic.reset_for_tests()
    try:
        key = lic._signing_key(create=True)
        assert key is not None and len(lic._key_path().read_bytes()) == 32
        if case_insensitive:
            assert lic._key_path().parent.name == lic.ALT_DIR_NAME
        else:
            assert lic._key_path().parent.name == lic.DIR_NAME
        assert (data / "LICENSE").read_bytes() == b"GNU AFFERO GENERAL PUBLIC LICENSE"
    finally:
        lic.reset_for_tests()


# ---------------------------------------------------------------------------
# 设备密钥写不下去（TVM-VCKA）：真 Windows 上哪些本机状态会让 license/device.key 写失败，
# 其中确定无效的自愈、有效 / 读不出来的一律不碰。实测的阶段码 / errno / winerror 写在各用例注释里（Lab 2026-12-15）。
# ---------------------------------------------------------------------------
def _key_slot(tmp_path, monkeypatch):
    pytest.importorskip("nacl.signing")
    from tavotto.engine import license as lic

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    lic.reset_for_tests()
    return lic, lic._key_path()


def _attrib(*flags_and_path):
    subprocess.run(["attrib", *flags_and_path], check=True, capture_output=True)


def _held_open(path, *, access, share):
    """另一个「进程」（这里是同进程的另一个句柄，Windows 共享语义一样）以给定共享方式占着文件。"""
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    h = k.CreateFileW(str(path), access, share, None, 3, 0x80, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    return lambda: k.CloseHandle(h)


def _broken(directory):
    return sorted(x.name for x in directory.iterdir() if ".broken-" in x.name)


@pytest.mark.skipif(os.name != "nt", reason="只有 Windows 有这些文件属性 / 共享语义")
class TestDeviceKeyWriteStates:
    def test_license_is_a_plain_file(self, tmp_path, monkeypatch):
        # 实测：mkdir 抛 FileExistsError（errno 17 / winerror 183）；这是安装目录里的 LICENSE 占名：改用 pro-license/，文件原样
        lic, key = _key_slot(tmp_path, monkeypatch)
        legacy = lic.config.data_path(lic.DIR_NAME)
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"x")
        lic.sign_body({"op": "activate", "ts": 1})
        key = lic._key_path()
        assert key.parent.name == lic.ALT_DIR_NAME and len(key.read_bytes()) == 32
        assert legacy.read_bytes() == b"x" and _broken(legacy.parent) == []

    @pytest.mark.parametrize("junk", [b"", b"abc"])
    def test_readonly_bad_length_key(self, tmp_path, monkeypatch, junk):
        # 实测（带 +R 的 3 字节）：replace_failed，EACCES / winerror 5；0 字节但可写的本来就能直接覆盖
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        key.write_bytes(junk)
        _attrib("+R", str(key))
        lic.sign_body({"op": "activate", "ts": 1})
        assert len(key.read_bytes()) == 32
        assert len(_broken(key.parent)) == 1

    def test_zero_byte_key_and_tmp_pile_need_no_heal(self, tmp_path, monkeypatch):
        # 实测：0 字节密钥、3000 个残留 device.key.*.tmp 都不挡写入（OK，无需自愈）
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        key.write_bytes(b"")
        for i in range(3000):
            (key.parent / f"device.key.{i}.{i}.tmp").write_bytes(b"x")
        lic.sign_body({"op": "activate", "ts": 1})
        assert len(key.read_bytes()) == 32 and _broken(key.parent) == []

    def test_key_slot_is_a_directory(self, tmp_path, monkeypatch):
        # 实测：replace_failed，EACCES / winerror 5
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.mkdir(parents=True)
        lic.sign_body({"op": "activate", "ts": 1})
        assert len(key.read_bytes()) == 32 and len(_broken(key.parent)) == 1

    def test_exclusively_held_key_is_never_replaced(self, tmp_path, monkeypatch):
        # 实测：被别的句柄不共享占着，读与 replace 都失败（replace_failed，EACCES / winerror 5）。
        # 占着的可能是有效密钥：不覆盖、不改名，回 local_storage；释放后原密钥仍可用。
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        key.write_bytes(bytes(range(32)))
        monkeypatch.setattr(lic.time, "sleep", lambda s: None)
        release = _held_open(key, access=0x80000000, share=0)
        try:
            with pytest.raises(lic.diagsend._Failure) as e:
                lic.sign_body({"op": "activate", "ts": 1})
            assert e.value.code == "local_storage"
        finally:
            release()
        assert key.read_bytes() == bytes(range(32)) and _broken(key.parent) == []

    def test_key_held_open_for_read_sharing_is_used_as_is(self, tmp_path, monkeypatch):
        # 实测：别的句柄只读且共享读时，读得出来：直接用原密钥，不写、不改名
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        key.write_bytes(bytes(range(32)))
        release = _held_open(key, access=0x80000000, share=1)
        try:
            lic.sign_body({"op": "activate", "ts": 1})
        finally:
            release()
        assert key.read_bytes() == bytes(range(32)) and _broken(key.parent) == []

    def test_valid_readonly_key_is_used_as_is(self, tmp_path, monkeypatch):
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        key.write_bytes(bytes(range(32)))
        _attrib("+R", "+H", "+S", str(key))
        lic.sign_body({"op": "activate", "ts": 1})
        assert key.read_bytes() == bytes(range(32)) and _broken(key.parent) == []

    def test_directory_acl_denying_write_stays_local_storage(self, tmp_path, monkeypatch):
        # 实测：write_failed（建临时文件阶段），EACCES、无 winerror；这是真被拦，不自愈
        lic, key = _key_slot(tmp_path, monkeypatch)
        key.parent.mkdir(parents=True)
        user = os.environ["USERNAME"]
        subprocess.run(
            ["icacls", str(key.parent), "/deny", f"{user}:(WD,AD)"], check=True, capture_output=True
        )
        try:
            with pytest.raises(lic.diagsend._Failure) as e:
                lic.sign_body({"op": "activate", "ts": 1})
            assert e.value.code == "local_storage"
        finally:
            subprocess.run(["icacls", str(key.parent), "/remove:d", user], capture_output=True)
        assert not key.exists() and _broken(key.parent) == []


# ---------------------------------------------------------------------------
# TVM-VCKA：安装根与数据目录同址时，顶层名字不分大小写不许重名
# ---------------------------------------------------------------------------
#
# Windows 默认按用户安装（currentUser）：安装根 %LOCALAPPDATA%\Tavotto 同时是数据目录
# （config.data_dir()）。NTFS 不分大小写，安装包放在根上的 `LICENSE` 文件让引擎建不出
# `license\` 目录，1.0.0 的默认安装用户全部激活不了 Pro。这里两侧都从真实来源取数，
# 不手抄清单：安装根看 tauri.conf.json（resources 目标 + 主程序 + 卸载器），数据目录看
# 引擎源码里 `data_path(<常量或字面量>)` / `data_dir() / <字面量>` 的第一段。


def _engine_data_top_names() -> set[str]:
    engine = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(engine.glob("*.py"))}
    consts: dict[str, set[str]] = {}  # 常量名 → 所有模块里该名字的字符串值
    for tree in trees.values():
        for node in tree.body:
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        consts.setdefault(t.id, set()).add(node.value.value)

    def resolve(arg: ast.expr) -> set[str]:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return {arg.value}
        if isinstance(arg, ast.Name):
            return consts.get(arg.id, set())
        if isinstance(arg, ast.Attribute):  # reviewinbox.DIR_NAME 之类
            return consts.get(arg.attr, set())
        return set()

    names: set[str] = set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, (ast.Name, ast.Attribute))
                and getattr(node.func, "attr", getattr(node.func, "id", "")) == "data_path"
                and node.args
            ):
                names |= resolve(node.args[0])
            elif (
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.Div)
                and isinstance(node.left, ast.Call)
                and getattr(node.left.func, "attr", getattr(node.left.func, "id", "")) == "data_dir"
            ):
                names |= resolve(node.right)
    return {n.replace("\\", "/").split("/")[0] for n in names if n}


def _installer_root_top_names() -> set[str]:
    conf = json.loads(
        (Path(__file__).resolve().parents[1] / "src-tauri" / "tauri.conf.json").read_text(
            encoding="utf-8"
        )
    )
    names = {"uninstall.exe", conf["productName"] + ".exe"}
    for target in conf["bundle"]["resources"].values():
        names.add(target.replace("\\", "/").split("/")[0])
    return names


def _case_collisions(a: set[str], b: set[str]) -> list[tuple[str, str]]:
    folded = {n.casefold(): n for n in b}
    return sorted((n, folded[n.casefold()]) for n in a if n.casefold() in folded)


def test_installer_root_names_never_collide_with_data_dir_names_case_insensitively():
    data = _engine_data_top_names()
    # 取数没有悄悄变空：授权目录两个名字与几个老牌目录必须扫得到
    assert {"license", "pro-license", "cache", "review"} <= data, sorted(data)
    root = _installer_root_top_names()
    assert {"sidecar", "Tavotto.exe"} <= root, sorted(root)
    clash = _case_collisions(root, data)
    assert not clash, (
        f"安装根顶层名字与数据目录顶层名字（NTFS 不分大小写）重名：{clash}——"
        "默认按用户安装时两者同址，重名会让引擎建不出对应目录（TVM-VCKA）"
    )


def test_the_collision_check_would_have_caught_the_old_licence_name():
    """反向对照：把安装根的名字换回 1.0.0 的 `LICENSE`，检查必须红。"""
    data = _engine_data_top_names()
    old_root = (_installer_root_top_names() - {"LICENSE.txt"}) | {"LICENSE"}
    assert _case_collisions(old_root, data) == [("LICENSE", "license")]


def _ps_function(text: str, name: str) -> str:
    """从 PowerShell 源码里取出 `function <name> … }` 整段（按行走到与 function 同缩进的单独 `}`）。"""
    lines = text.splitlines()
    for k, line in enumerate(lines):
        if line.lstrip().startswith(f"function {name}("):
            indent = line[: len(line) - len(line.lstrip())]
            for m in range(k + 1, len(lines)):
                if lines[m] == indent + "}":
                    return "\n".join(x[len(indent) :] for x in lines[k : m + 1])
    raise AssertionError(f"function {name} not found")


def _ps_code_lines(text: str) -> list[str]:
    """可执行行：去掉整行注释与行尾注释（本文件里的这几行不含字符串里的 #）。"""
    out = []
    for line in text.splitlines():
        code = line.split("#", 1)[0].strip()
        if code:
            out.append(code)
    return out


def _nightly_install_script() -> str:
    import yaml

    root = Path(__file__).resolve().parents[1]
    wf = yaml.safe_load(
        (root / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8")
    )
    runs = [
        step.get("run", "")
        for job in wf["jobs"].values()
        for step in job.get("steps", [])
        if "Test-LicenseLayout" in step.get("run", "")
    ]
    assert len(runs) == 1, "nightly.yml 里应恰有一步用 Test-LicenseLayout"
    return runs[0]


def test_install_layout_licence_checks_enforce_the_shipped_name(tmp_path):
    """1.0.2 验收：#3018 把安装根的许可证改名为 LICENSE.txt，夜跑 windows-install 与 Lab installer 检查却还找 `LICENSE`，
    升级验收报红。现在两处都用 Test-LicenseLayout：这里把两份函数取出来，在 pwsh 里对真实目录布局跑一遍。
    新装 / 重装：必须有 AGPL 全文的 LICENSE.txt（名字取自 tauri.conf.json），且旧名 LICENSE 文件不在；
    升级基线（-From 的旧包，label=from）：两种名字都认。"""
    import shutil
    import subprocess

    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("需要 pwsh 才能执行 PowerShell 检查函数")
    root = Path(__file__).resolve().parents[1]
    conf = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    shipped = conf["bundle"]["resources"]["../LICENSE"]
    assert shipped == "LICENSE.txt"
    lab_src = (root / "scripts" / "winlab" / "installer-check.ps1").read_text(encoding="utf-8")
    nightly_src = _nightly_install_script()

    # 调用点是可执行代码（注释掉就红），并且按结果判定
    lab_code = _ps_code_lines(lab_src)
    assert "$licence = Test-LicenseLayout $inst.loc $label" in lab_code
    assert 'Emit "license:$label" $licence.ok $licence.detail' in lab_code
    nightly_code = _ps_code_lines(nightly_src)
    assert "$licence = Test-LicenseLayout $inst 'new'" in nightly_code
    assert any(c.startswith("if (-not $licence.ok) { throw ") for c in nightly_code)

    agpl = "GNU AFFERO GENERAL PUBLIC LICENSE\n"
    cases = {
        # 名字: (文件 {相对路径: 内容}, 目录列表, new 期望, from 期望)
        "new-layout": ({shipped: agpl}, [], True, True),
        "leftover-old-file": ({shipped: agpl, "LICENSE": agpl}, [], False, True),
        "old-layout-only": ({"LICENSE": agpl}, [], False, True),
        "txt-not-agpl": ({shipped: "MIT License\n"}, [], False, False),
        "nothing": ({}, [], False, False),
        "data-dir-license-folder": ({shipped: agpl}, ["license"], True, True),
    }
    calls = []
    for name, (files, dirs, _new, _from) in cases.items():
        d = tmp_path / name
        d.mkdir()
        for rel, body in files.items():
            (d / rel).write_text(body, encoding="utf-8")
        for rel in dirs:
            (d / rel).mkdir()
        for label in ("new", "from"):
            calls.append(f"'{name}|{label}|' + (Test-LicenseLayout '{d}' '{label}').ok")
    for src_name, src in (("lab", lab_src), ("nightly", nightly_src)):
        fn = _ps_function(src, "Test-LicenseLayout")
        script = tmp_path / f"licence-{src_name}.ps1"
        script.write_text(fn + "\n" + "\n".join(calls) + "\n", encoding="utf-8")
        out = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-File", str(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        assert out.returncode == 0, out.stderr
        got = {}
        for line in out.stdout.splitlines():
            if line.count("|") == 2:
                name, label, ok = line.split("|")
                got[(name, label)] = ok == "True"
        want = {}
        for name, (_f, _d, new_ok, from_ok) in cases.items():
            want[(name, "new")] = new_ok
            want[(name, "from")] = from_ok
        assert got == want, (src_name, out.stdout, out.stderr)


def test_session_dirs_deeper_than_260_chars_are_deleted(tmp_path, monkeypatch):
    """会话目录里放原始数据副本的那层很深，整条路径会超过 260：一次性目录与缓存清理都要删得掉。"""
    from tavotto.engine import longpath, pool

    def deep(top):
        folder = top / ("a" * 90) / ("b" * 90) / ("c" * 90)
        longpath.long(folder).mkdir(parents=True)
        longpath.long(folder / "f.bin").write_bytes(b"x")
        return top

    assert pool._remove_oneshot_tree(deep(tmp_path / "one")) is True
    assert not (tmp_path / "one").exists()

    monkeypatch.setattr(pool, "ENGINE_CACHE", tmp_path / "cache")
    deep(tmp_path / "cache" / "old")
    assert pool.prune_engine_cache(max_bytes=0, keep=0) == 1
    assert not (tmp_path / "cache" / "old").exists()
