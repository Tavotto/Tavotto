"""数据找不到时请用户指认一次、按项目记住的只读改指表（ADR 0106）。

四层：规则怎么匹配（`figcapture.remap_target`，父进程与 worker 同一份）、从一次指认推规则
（`inputremap.derive`）、worker 里的改道与落空记账（`install_input_remap` / `missing_input_of`，
进程内）、真 worker 经 `pool.build` 从 `missing_input` 到指认后出图（输出等于指认那份数据的真值，
旁边放一份同名不同值的文件也不影响——FO08 的反例）。
"""

from __future__ import annotations

import builtins
import io
import json
import os
import pathlib
from pathlib import Path

import pytest

from support.previewkit import publish_fixture
from tavotto.engine import (
    execspec,
    figcapture,
    inputremap,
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

P = figcapture.REMAP_PREFIX
F = figcapture.REMAP_FILE


# --------------------------------------------------------------- 匹配
def test_relative_root_rule_serves_every_relative_path():
    rules = [{"kind": P, "from": "", "to": "/B/proj"}]
    assert figcapture.remap_target(rules, "data/x.csv") == "/B/proj/data/x.csv"
    assert figcapture.remap_target(rules, "./x.csv") == "/B/proj/x.csv"
    # 相对规则不碰绝对路径
    assert figcapture.remap_target(rules, "/A/data/x.csv") is None


def test_rule_remainder_cannot_walk_above_the_selected_target():
    rules = [{"kind": P, "from": "data", "to": "/chosen"}]
    assert figcapture.remap_target(rules, "data/../outside.csv") is None
    assert figcapture.remap_target(rules, "data/sub/../../outside.csv") is None
    assert figcapture.remap_target(rules, "data/sub/../inside.csv") == "/chosen/sub/../inside.csv"
    rules = [{"kind": P, "from": "../data", "to": "/chosen"}]
    assert figcapture.remap_target(rules, "../data/x.csv") == "/chosen/x.csv"
    # 最长前缀拒绝了，不能换另一条更短的规则继续读。
    more_specific = {"kind": P, "from": "data", "to": "/most-specific"}
    fallback = {"kind": P, "from": "", "to": "/other-project"}
    for rules in [[more_specific, fallback], [fallback, more_specific]]:
        assert figcapture.remap_target(rules, "data/../x.csv") is None


def test_whole_root_targets_stay_absolute():
    for target in ["/", "C:/", "//server/share/"]:
        rule = {"kind": P, "from": "data", "to": target}
        assert figcapture.remap_target([rule], "data", whole=True) == target
    rule = {"kind": P, "from": "data", "to": "/chosen"}
    assert figcapture.remap_target([rule], "data/*.csv/") == "/chosen/*.csv/"


def test_absolute_prefix_rule_and_the_longest_prefix_wins():
    rules = [
        {"kind": P, "from": "/Users/a/proj", "to": "/Volumes/B/proj"},
        {"kind": P, "from": "/Users/a/proj/raw", "to": "/Volumes/C/raw"},
    ]
    assert (
        figcapture.remap_target(rules, "/Users/a/proj/data/x.csv") == "/Volumes/B/proj/data/x.csv"
    )
    assert figcapture.remap_target(rules, "/Users/a/proj/raw/1.dat") == "/Volumes/C/raw/1.dat"
    # 按路径段比，不按字符前缀比：`/Users/a/project` 不是 `/Users/a/proj` 下面的东西
    assert figcapture.remap_target(rules, "/Users/a/project/x.csv") is None
    # 前缀本身（目录）不是被改指的文件
    assert figcapture.remap_target(rules, "/Users/a/proj") is None


def test_file_rule_only_moves_that_one_file_and_beats_prefixes():
    rules = [
        {"kind": P, "from": "/A", "to": "/B"},
        {"kind": F, "from": "/A/x.csv", "to": "/C/renamed.csv"},
    ]
    assert figcapture.remap_target(rules, "/A/x.csv") == "/C/renamed.csv"
    assert figcapture.remap_target(rules, "/A/y.csv") == "/B/y.csv"


def test_windows_written_paths_and_parent_prefixes():
    rules = [
        {"kind": P, "from": "C:/Users/a", "to": "/Volumes/B"},
        {"kind": P, "from": "..", "to": "/Volumes/up"},
    ]
    assert figcapture.remap_target(rules, r"c:\Users\a\d\x.csv") == "/Volumes/B/d/x.csv"
    assert figcapture.remap_target(rules, "../data/x.csv") == "/Volumes/up/data/x.csv"


def test_unc_server_share_is_its_own_root():
    """UNC `\\\\server\\share\\…`：server/share 是一个根段，不是 `/` 下的两段——否则拼回去成了本机的
    `/server/share/…`，自检去查当前盘上的路径（Codex 评 #716 P2）。纯字符串，POSIX 上照样跑。"""
    unc = r"\\Server\Share\proj\data\x.csv"
    assert figcapture.remap_parts(unc) == (True, ("//server/share", "proj", "data", "x.csv"))
    assert (
        figcapture._join_parts(figcapture.remap_parts(unc)[1]) == "//server/share/proj/data/x.csv"
    )
    # `derive` 从指认那一侧截掉公共后缀再拼回去：根段必须原样留着
    assert inputremap._join(figcapture.remap_parts(unc)[1][:2]) == "//server/share/proj"
    # 只有 server 没有 share、或 `///`：不是 UNC
    assert figcapture.remap_parts("//server") == (True, ("/", "server"))
    assert figcapture.remap_parts("///a/b") == (True, ("/", "a", "b"))
    rules = [{"kind": P, "from": "C:/Users/a/proj", "to": r"\\nas\lab\proj"}]
    assert (
        figcapture.remap_target(rules, r"c:\Users\a\proj\data\x.csv") == "//nas/lab/proj/data/x.csv"
    )
    # 脚本里写的是 UNC、数据挪到了本机盘
    rules = [{"kind": P, "from": r"\\Server\Share\proj", "to": "D:/moved"}]
    assert figcapture.remap_target(rules, unc) == "D:/moved/data/x.csv"
    # 另一个 share 不配
    assert figcapture.remap_target(rules, r"\\Server\Other\proj\data\x.csv") is None


@pytest.mark.skipif(os.name != "nt", reason="UNC 管理共享只在 Windows 上有")
def test_derive_accepts_a_file_chosen_through_a_unc_share(tmp_path):
    chosen = _touch(tmp_path / "moved" / "data" / "x.csv")
    drive, rest = os.path.splitdrive(str(chosen))
    unc = rf"\\localhost\{drive[0]}${rest}"
    if not os.path.isfile(unc):
        pytest.skip("本机管理共享不可用")
    rule = inputremap.derive("C:/Users/a/proj/data/x.csv", unc, chosen_is_dir=False)
    assert rule["from"] == "c:/Users/a/proj"
    assert rule["to"] == str(Path(unc).parents[1])
    assert os.path.isfile(figcapture.remap_target([rule], "C:/Users/a/proj/data/x.csv"))


def test_bad_rules_are_dropped_not_raised():
    assert figcapture.clean_remap_rules(
        [
            {"kind": P, "from": "", "to": "relative/target"},  # 目标必须是绝对路径
            {"kind": "glob", "from": "a", "to": "/b"},
            "nope",
            {"kind": F, "from": "", "to": "/b"},  # file 规则不能是空串
            {"kind": P, "from": "d", "to": "/b"},
        ]
    ) == [{"kind": P, "from": "d", "to": "/b"}]


# --------------------------------------------------------------- 推规则
def _touch(p: Path, text: str = "1") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_derive_from_a_file_with_the_same_tail(tmp_path):
    chosen = _touch(tmp_path / "moved" / "data" / "run1" / "x.csv")
    rule = inputremap.derive("data/run1/x.csv", str(chosen), chosen_is_dir=False)
    assert rule == {"kind": P, "from": "", "to": str(tmp_path / "moved")}
    rule = inputremap.derive("/Users/a/proj/data/run1/x.csv", str(chosen), chosen_is_dir=False)
    assert rule == {"kind": P, "from": "/Users/a/proj", "to": str(tmp_path / "moved")}
    # 只对上文件名：前缀规则到文件所在目录
    other = _touch(tmp_path / "elsewhere" / "x.csv")
    rule = inputremap.derive("/Users/a/proj/data/run1/x.csv", str(other), chosen_is_dir=False)
    assert rule == {"kind": P, "from": "/Users/a/proj/data/run1", "to": str(tmp_path / "elsewhere")}


def test_derive_to_keeps_the_native_separator_and_case_on_windows_shaped_paths():
    """`derive()` 的 `to` 是用户真正指认的那个目录：不能经 `remap_parts` 按路径段重拼——重拼
    会把 Windows 路径按内部匹配的规范（正斜杠、盘符小写）改写，与用户选中的路径对不上
    （Codex 评 #716 Windows full-ci 红：真实场景是 `C:\\Users\\…\\moved` 变成了
    `c:/Users/…/moved`）。这台机器跑不了 Windows，直接喂 `ntpath.dirname` 验证纯字符串函数。"""
    import ntpath

    to = inputremap._ancestor(r"C:\Users\a\proj\moved\data\run1\x.csv", 3, dirname=ntpath.dirname)
    assert to == r"C:\Users\a\proj\moved"
    to = inputremap._ancestor(r"C:\Users\a\proj\elsewhere\x.csv", 1, dirname=ntpath.dirname)
    assert to == r"C:\Users\a\proj\elsewhere"


def test_derive_from_a_renamed_file_moves_only_that_file(tmp_path):
    chosen = _touch(tmp_path / "y.csv")
    rule = inputremap.derive("/Users/a/x.csv", str(chosen), chosen_is_dir=False)
    assert rule == {"kind": F, "from": "/Users/a/x.csv", "to": str(chosen)}


def test_derive_from_a_folder_uses_the_longest_tail_that_exists(tmp_path):
    _touch(tmp_path / "new" / "data" / "x.csv")
    rule = inputremap.derive("data/x.csv", str(tmp_path / "new"), chosen_is_dir=True)
    assert rule == {"kind": P, "from": "", "to": str(tmp_path / "new")}
    rule = inputremap.derive("data/x.csv", str(tmp_path / "new" / "data"), chosen_is_dir=True)
    assert rule == {"kind": P, "from": "data", "to": str(tmp_path / "new" / "data")}
    with pytest.raises(inputremap.RemapError) as err:
        inputremap.derive("data/z.csv", str(tmp_path / "new"), chosen_is_dir=True)
    assert err.value.code == inputremap.ERROR_NOT_FOUND_IN_DIR


def test_derive_refuses_what_it_cannot_honor(tmp_path):
    with pytest.raises(inputremap.RemapError) as err:
        inputremap.derive("x.csv", "relative.csv", chosen_is_dir=False)
    assert err.value.code == inputremap.ERROR_CHOSEN_INVALID
    with pytest.raises(inputremap.RemapError) as err:
        inputremap.derive("x.csv", str(tmp_path / "absent.csv"), chosen_is_dir=False)
    assert err.value.code == inputremap.ERROR_CHOSEN_INVALID
    with pytest.raises(inputremap.RemapError) as err:
        inputremap.derive("", str(tmp_path), chosen_is_dir=True)
    assert err.value.code == inputremap.ERROR_REQUESTED_INVALID


def test_rules_are_project_scoped_and_removable(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    inputremap.add_rule(a, {"kind": P, "from": "", "to": str(tmp_path)})
    assert inputremap.rules_for(a) == [{"kind": P, "from": "", "to": str(tmp_path)}]
    assert inputremap.rules_for(b) == []
    # 同一处重新指认：替换，不叠加
    inputremap.add_rule(a, {"kind": P, "from": "", "to": str(b)})
    assert inputremap.rules_for(a) == [{"kind": P, "from": "", "to": str(b)}]
    assert inputremap.state(a)["rules"][0]["target_exists"] is True
    inputremap.remove_rule(a, P, "")
    assert inputremap.rules_for(a) == []
    with pytest.raises(inputremap.RemapError) as err:
        inputremap.remove_rule(a, P, "")
    assert err.value.code == inputremap.ERROR_RULE_UNKNOWN


# --------------------------------------------------------------- 代次（ADR 0106 §五）
def test_concurrent_mutations_keep_both_rules_and_advance_the_generation(tmp_path, monkeypatch):
    """两个窗口同时指认（Codex 评 #716 P2）：读、改、写与换代同一把锁，后写的不吞掉先写的。
    读到旧表之后停一下，让另一个线程也读到同一张旧表——没有锁时后写的一方会整值覆盖。"""
    import threading

    root = tmp_path / "proj"
    root.mkdir()
    real = inputremap.config.project_settings
    both_read = threading.Barrier(2, timeout=0.5)

    def slow_read(r):
        out = real(r)
        try:
            both_read.wait()  # 有锁时第二个线程进不来，等不到：超时后照常往下走
        except threading.BrokenBarrierError:
            pass
        return out

    monkeypatch.setattr(inputremap.config, "project_settings", slow_read)
    before = inputremap.generation(root)
    rules = [
        {"kind": P, "from": "a", "to": str(tmp_path)},
        {"kind": P, "from": "b", "to": str(tmp_path)},
    ]
    threads = [threading.Thread(target=inputremap.add_rule, args=(root, r)) for r in rules]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    got = sorted(r["from"] for r in inputremap.rules_for(root))
    assert got == ["a", "b"]
    assert inputremap.generation(root) == before + 2
    inputremap.remove_rule(root, P, "a")
    assert inputremap.generation(root) == before + 3
    with pytest.raises(inputremap.RemapError):
        inputremap.remove_rule(root, P, "a")  # 没改成：不换代
    assert inputremap.generation(root) == before + 3


def test_landing_refuses_work_started_under_an_older_generation(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    gen, rules = inputremap.snapshot(root)
    assert rules == []
    with inputremap.landing(root, gen, None):  # None：不带代次的工作不拦
        pass
    inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
    with pytest.raises(inputremap.RemapChanged) as err:
        with inputremap.landing(root, gen):
            raise AssertionError("旧代次的工作不许落地")
    assert err.value.code == inputremap.ERROR_CHANGED


def test_a_probe_that_ran_under_the_old_table_is_not_registered(tmp_path, monkeypatch):
    """试运行途中改了指认（Codex 评 #716 P1）：结果按旧位置的数据来，登记在锁里核对代次——
    丢弃、可重试，注册表零改动。"""
    from tavotto.engine import discover, probe as engine_probe

    root = tmp_path / "proj"
    root.mkdir()
    registered: list = []

    def run_while_the_table_changes(figures_dir, script, should_cancel=None):
        gen = inputremap.generation(figures_dir)  # 起 worker 的那一刻
        inputremap.add_rule(figures_dir, {"kind": P, "from": "", "to": str(tmp_path)})
        return {
            "script": script,
            "entry": "__main__",
            "stems": ["fig"],
            "descriptors": [],
            "tried": ["__main__"],
            "error": None,
            "remap_generation": gen,
        }

    monkeypatch.setattr(engine_probe, "probe", run_while_the_table_changes)
    monkeypatch.setattr(discover, "register", lambda *a, **k: registered.append(a))
    got = engine_probe.probe_and_register(root, "fig.py")
    assert got["registered"] is False
    assert got["error"]["code"] == inputremap.ERROR_CHANGED
    assert registered == []


def test_a_probe_registration_remembers_the_table_it_ran_under(tmp_path, monkeypatch):
    """试运行登记时记下改指表指纹：之后表一变，`registration_stale` 才说得出这条登记要跟着重来。"""
    from tavotto.engine import discover, probe as engine_probe

    root = tmp_path / "proj"
    root.mkdir()

    def ran(figures_dir, script, should_cancel=None):
        return {
            "script": script,
            "entry": "__main__",
            "stems": ["fig"],
            "descriptors": [],
            "tried": ["__main__"],
            "error": None,
            "remap_generation": inputremap.generation(figures_dir),
        }

    monkeypatch.setattr(engine_probe, "probe", ran)
    monkeypatch.setattr(discover, "register", lambda *a, **k: None)
    monkeypatch.setattr(engine_probe.registry, "load", lambda *a, **k: None)
    assert engine_probe.probe_and_register(root, "fig.py")["registered"] is True
    assert not inputremap.registration_stale(root, "fig.py")
    inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
    assert inputremap.registration_stale(root, "fig.py")


def test_a_parameterized_probe_only_marks_its_own_variant_as_current(tmp_path, monkeypatch):
    """Codex 评 #909 补审 P2：带 argv 的试运行只跑了这一份配置——不许把无参数登记与没有自己标记的别的变体
    也标成已对账，否则改指后它们渲染时跳过重新登记，注册表里留着按旧表算出的图名。"""
    from tavotto.engine import discover, probe as engine_probe

    root = tmp_path / "proj"
    root.mkdir()
    inputremap.record_registration(root, "fig.py")  # 无参数登记：空表
    inputremap.record_registration(root, "fig.py", "rc_b")
    inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
    assert inputremap.registration_stale(root, "fig.py")
    monkeypatch.setattr(discover, "register", lambda *a, **k: None)
    monkeypatch.setattr(engine_probe.registry, "load", lambda *a, **k: None)
    result = {
        "script": "fig.py",
        "entry": "__main__",
        "stems": ["fig"],
        "run_config": "rc_a",
        "remap_generation": inputremap.generation(root),
    }
    assert engine_probe.register_probed(root, "fig.py", result)["registered"] is True
    assert not inputremap.registration_stale(root, "fig.py", "rc_a")
    assert inputremap.registration_stale(root, "fig.py")  # 无参数那一份没被跑过
    assert inputremap.registration_stale(root, "fig.py", "rc_b")
    assert inputremap.registration_stale(
        root, "fig.py", "rc_c"
    )  # 没有自己标记的变体回落到脚本级：仍过期
    # 真正的无参数试运行照旧标脚本级
    result.pop("run_config")
    assert engine_probe.register_probed(root, "fig.py", result)["registered"] is True
    assert not inputremap.registration_stale(root, "fig.py")


def test_a_pooled_session_from_an_older_table_is_not_reused(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()

    class _W:
        remap_generation = inputremap.generation(root)

    assert engine_pool._remap_current(_W(), str(root))
    inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
    assert not engine_pool._remap_current(_W(), str(root))


# --------------------------------------------------------------- worker 里的改道（进程内）
@pytest.fixture
def remapped(tmp_path, monkeypatch):
    """在一个空 cwd 里装改指；用例结束卸载，四个入口还原。"""
    box = tmp_path / "box"
    box.mkdir()
    monkeypatch.chdir(box)
    originals = (builtins.open, io.open, pathlib.Path.open)
    installed = []

    def install(rules, **kw):
        misses = figcapture.InputMisses()
        installed.append(figcapture.install_input_remap(rules, misses, str(box), **kw))
        return misses

    yield install
    for undo in reversed(installed):
        undo()
    assert (builtins.open, io.open, pathlib.Path.open) == originals


def test_missing_read_is_served_from_the_rule(remapped, tmp_path):
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    misses = remapped([{"kind": P, "from": "", "to": str(tmp_path / "moved")}])
    assert open("data/x.csv").read() == "moved"
    assert Path("data/x.csv").read_text() == "moved"
    assert misses.items == []


def test_the_original_path_always_wins(remapped, tmp_path):
    _touch(tmp_path / "moved" / "x.csv", "moved")
    _touch(Path("x.csv"), "here")
    remapped([{"kind": P, "from": "", "to": str(tmp_path / "moved")}])
    assert open("x.csv").read() == "here"


def test_writes_are_never_redirected(remapped, tmp_path):
    _touch(tmp_path / "moved" / "out" / "x.csv", "moved")
    misses = remapped([{"kind": P, "from": "", "to": str(tmp_path / "moved")}])
    with pytest.raises(FileNotFoundError):
        open("out/x.csv", "w")
    with pytest.raises(FileNotFoundError):
        open("out/x.csv", "r+")
    assert (tmp_path / "moved" / "out" / "x.csv").read_text() == "moved"
    assert misses.items == [], "写模式的落空不是输入"


def test_unresolved_reads_are_noted_and_raise_the_original_error(remapped, tmp_path):
    misses = remapped([{"kind": P, "from": "", "to": str(tmp_path / "nowhere")}])
    with pytest.raises(FileNotFoundError) as err:
        open("data/x.csv")
    assert err.value.filename == "data/x.csv"
    assert misses.names() == ["data/x.csv"]
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None
    assert fact["requested"] == "data/x.csv" and fact["absolute"] is False


def test_a_miss_normalized_against_the_base_is_matched_after_a_chdir(
    remapped, tmp_path, monkeypatch
):
    """脚本 chdir 进子目录后打开 base 下缺失的**绝对**路径：记账记的是相对 base 的那一段，它相对的
    就是 base，不是此刻的 cwd——按 cwd 拼回去是 base/sub/sub/x.csv，分类对不上（Codex 评 #716 P2）。
    脚本自己写的相对路径仍相对当时的 cwd。"""
    misses = remapped([{"kind": P, "from": "", "to": str(tmp_path / "nowhere")}])
    box = pathlib.Path.cwd()
    (box / "sub").mkdir()
    monkeypatch.chdir(box / "sub")
    with pytest.raises(FileNotFoundError) as err:
        open(pathlib.Path("x.csv").resolve())
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == "sub/x.csv"
    assert os.path.realpath(fact["cwd"]) == os.path.realpath(box)
    with pytest.raises(FileNotFoundError) as err:
        open("y.csv")
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == "y.csv"
    assert os.path.realpath(fact["cwd"]) == os.path.realpath(box / "sub")


def test_a_relpath_computed_with_backslashes_is_shown_with_forward_slashes(
    remapped, tmp_path, monkeypatch
):
    """`os.path.relpath` 在 Windows 上回反斜杠分隔的字符串；记账 / 弹窗展示的名字统一按正斜杠算，
    不随运行的 OS 变出两种拼法（Codex 评 #716 Windows full-ci 红：
    test_a_miss_normalized_against_the_base_is_matched_after_a_chdir 在 Windows 腿上得到
    `'sub\\x.csv'`，和其余平台的 `'sub/x.csv'` 不一致）。这台机器跑不了 Windows，直接把
    `os.path.relpath` 换成一个回反斜杠的版本来模拟。"""
    misses = remapped([])
    real_relpath = os.path.relpath
    monkeypatch.setattr(
        os.path, "relpath", lambda *a, **kw: real_relpath(*a, **kw).replace("/", "\\")
    )
    box = pathlib.Path.cwd()
    (box / "sub").mkdir()
    with pytest.raises(FileNotFoundError) as err:
        open(str(box / "sub" / "x.csv"))
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == "sub/x.csv"


def test_an_absolute_path_the_script_wrote_keeps_its_absolute_identity(remapped, tmp_path):
    """`cwd_mode=project`：脚本显式写的 `<项目>/data/x.csv`（落在 cwd 里）缺了——一条宽泛的相对规则不许悄悄接管它，
    落空也按**绝对**路径记（弹窗据此推出的是绝对的 `from`，不是影响全项目相对读取的 `from=""`，Codex 评 #716 P1）。
    证据是脚本源码：只有相对常量能认领、绝对常量没认领的，才当成相对路径被库规范化出来的（PIL 那种）。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    # 脚本里恰好也有个 `"data"` 常量（字典键）：相对常量能认领它，但绝对常量认领在先——仍是绝对身份
    source = f"import pandas as pd\ncfg = {{'data': 1}}\npd.read_csv({absolute!r})\n"
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute
    # 同一个绝对串，脚本写的是相对的 `data/x.csv`（库先 realpath 再打开）：仍按相对那一段查表、被规则救回
    remapped(rules, script_source='from PIL import Image\nImage.open("data/x.csv")\n')
    assert open(absolute).read() == "moved"


def test_a_path_built_from_file_dunder_keeps_its_absolute_identity(remapped, tmp_path):
    """`Path(__file__).parent / "data" / "x.csv"`：`"data"`、`"x.csv"` 是拼绝对路径用的片段，不是
    「脚本写着相对路径 data/x.csv」的证据——宽泛的相对规则不许接管它（Codex 评 #716 P1
    "Require actual relative-use evidence before remapping"）。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    source = "from pathlib import Path\np = Path(__file__).parent / 'data' / 'x.csv'\n"
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute


def test_a_path_built_with_os_path_join_and_dirname_keeps_its_absolute_identity(remapped, tmp_path):
    """同上，换成 `os.path.join(os.path.dirname(__file__), "data", "x.csv")` 这种拼法。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    source = "import os\np = os.path.join(os.path.dirname(__file__), 'data', 'x.csv')\n"
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute


def test_path_literals_excludes_fragments_used_to_build_an_absolute_path():
    """`path_literals` 本身的单测：绝对锚点后面的拼接片段一个都不进相对/绝对证据。"""
    abs_lits, rel_lits = figcapture.path_literals(
        "from pathlib import Path\np = Path(__file__).parent / 'data' / 'x.csv'\n"
    )
    assert abs_lits == [] and rel_lits == []
    abs_lits, rel_lits = figcapture.path_literals(
        "import os\np = os.path.join(os.path.dirname(__file__), 'data', 'x.csv')\n"
    )
    assert abs_lits == [] and rel_lits == []


def test_path_literals_still_counts_a_join_with_no_absolute_anchor():
    """`os.path.join("data", "x.csv")` 拼出来的结果本身就是相对路径：没有绝对锚点时两段仍然算数。"""
    abs_lits, rel_lits = figcapture.path_literals("import os\np = os.path.join('data', 'x.csv')\n")
    assert abs_lits == []
    assert rel_lits == [("data",), ("x.csv",)]


def test_a_path_built_from_an_anchor_assigned_to_a_local_keeps_its_absolute_identity(
    remapped, tmp_path
):
    """`root = Path(__file__).parent; root / "data" / "x.csv"`：把绝对锚点先赋给局部变量再拼接，
    拼接的操作数是一个解析不了的名字（`Name("root")`），不是「已知的相对常量」——不去追踪 `root`
    是不是绝对锚点的赋值，解析不了就不算数（Codex 评 #716 第二轮 P1
    "Reject unresolved anchors as relative-path evidence"）。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    source = "from pathlib import Path\nroot = Path(__file__).parent\np = root / 'data' / 'x.csv'\n"
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute


def test_a_path_built_with_os_path_join_of_an_assigned_dirname_keeps_its_absolute_identity(
    remapped, tmp_path
):
    """同上，换成 `base = os.path.dirname(__file__); os.path.join(base, "data", "x.csv")`。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    source = (
        "import os\nbase = os.path.dirname(__file__)\np = os.path.join(base, 'data', 'x.csv')\n"
    )
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute


def test_path_literals_excludes_fragments_behind_an_assigned_anchor():
    """`path_literals` 单测：锚点先赋给局部变量再拼接，`Name` 操作数一样建不了相对证据。"""
    abs_lits, rel_lits = figcapture.path_literals(
        "from pathlib import Path\nroot = Path(__file__).parent\np = root / 'data' / 'x.csv'\n"
    )
    assert abs_lits == [] and rel_lits == []
    abs_lits, rel_lits = figcapture.path_literals(
        "import os\nbase = os.path.dirname(__file__)\np = os.path.join(base, 'data', 'x.csv')\n"
    )
    assert abs_lits == [] and rel_lits == []


def test_a_compound_operand_behind_an_absolute_anchor_keeps_its_absolute_identity(
    remapped, tmp_path
):
    """`root / Path("data") / "x.csv"`：绝对锚点后面跟复合操作数，`Path("data")` 里嵌套的字面量
    不是「脚本写过相对路径 data」——整个操作数子树都不算证据（Codex 评 #716 P1
    "Suppress nested literals under unresolved join operands"）。"""
    _touch(tmp_path / "moved" / "data" / "x.csv", "moved")
    box = pathlib.Path.cwd()
    absolute = str(box / "data" / "x.csv")
    rules = [{"kind": P, "from": "", "to": str(tmp_path / "moved")}]
    source = (
        "from pathlib import Path\nroot = Path(__file__).parent\n"
        "p = root / Path('data') / 'x.csv'\n"
    )
    misses = remapped(rules, script_source=source)
    with pytest.raises(FileNotFoundError) as err:
        open(absolute)
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == absolute


@pytest.mark.parametrize(
    "source",
    [
        "from pathlib import Path\nroot = Path(__file__).parent\np = root / Path('data') / 'x.csv'\n",
        "from pathlib import Path\nroot = Path(__file__).parent\np = root / str('data') / 'x.csv'\n",
        "from pathlib import Path\nroot = Path(__file__).parent\np = root / ('da' + 'ta') / 'x.csv'\n",
        "from pathlib import Path\nroot = Path(__file__).parent\np = root / f'data{1}' / 'x.csv'\n",
        "import os\nbase = os.path.dirname(__file__)\np = os.path.join(base, os.path.join('data'), 'x.csv')\n",
        "import os\np = os.path.join(os.path.dirname(__file__), str('data'), 'x.csv')\n",
    ],
)
def test_path_literals_excludes_nested_literals_under_a_non_constant_operand(source):
    """锚点后面的操作数是调用 / 拼接 / f-string 时，嵌套在里面的字符串常量一样不进证据。"""
    abs_lits, rel_lits = figcapture.path_literals(source)
    assert abs_lits == [] and rel_lits == []


def test_numpy_loadtxt_is_remapped_and_named_without_a_filename(remapped, tmp_path):
    np = pytest.importorskip("numpy")
    _touch(tmp_path / "moved" / "d.txt", "1 2 3")
    remapped([{"kind": P, "from": "", "to": str(tmp_path / "moved")}])
    assert np.loadtxt("d.txt").tolist() == [1.0, 2.0, 3.0]
    # numpy 自己的 "x not found."——没有 filename，靠落空记账说出是哪个
    misses = remapped([])
    with pytest.raises(FileNotFoundError) as err:
        np.loadtxt("absent.txt")
    fact = figcapture.missing_input_of(err.value, misses)
    assert fact is not None and fact["requested"] == "absent.txt"


def test_a_file_not_found_that_was_not_a_read_is_not_claimed(remapped):
    misses = remapped([])
    with pytest.raises(FileNotFoundError):
        open("x.csv")  # 一次只读落空……
    try:
        open("no_dir/out.csv", "w")  # ……但抛出去的是写
    except FileNotFoundError as exc:
        assert figcapture.missing_input_of(exc, misses) is None
    # 没有任何落空记账：不判
    assert (
        figcapture.missing_input_of(FileNotFoundError(2, "x", "y.csv"), figcapture.InputMisses())
        is None
    )


def test_an_exception_without_a_filename_only_claims_the_miss_it_names(remapped):
    """#1253：pyarrow 的 `FileNotFoundError("cg_data.parquet")` 没有 filename、消息也没有引号。
    以前退到「最近一次落空的」，被 try 吞掉的可选读（或 import 机制的探测）就被指认成缺失的输入。"""
    misses = remapped([])
    for name in ("cg_data.parquet", "optional.cfg"):  # 后一条是「最近一次」
        with pytest.raises(FileNotFoundError):
            open(name)
    named = figcapture.missing_input_of(FileNotFoundError("cg_data.parquet"), misses)
    assert named is not None and named["requested"] == "cg_data.parquet"
    # 点的名不在任何一次落空里 / 根本没点名：不判，不拿 optional.cfg 凑数
    assert figcapture.missing_input_of(FileNotFoundError("other.parquet"), misses) is None
    assert figcapture.missing_input_of(FileNotFoundError(2, "No such file"), misses) is None
    # 路径段边界：`a.txt` 不算被 `data.txt` 点了名，`d` 不算被 `d.txt` 点了名
    with pytest.raises(FileNotFoundError):
        open("a.txt")
    assert figcapture.missing_input_of(FileNotFoundError("data.txt not found."), misses) is None
    with pytest.raises(FileNotFoundError):
        open("d")
    assert figcapture.missing_input_of(FileNotFoundError("d.txt not found."), misses) is None
    # 路径分隔符也不是边界（Codex #1297 r4344277214）：先吞掉的 `open("data")` 是真失败路径
    # `data/file.parquet` 的前缀，`file.parquet` 是它的后缀——两者都不算被点了名
    for name in ("data", "file.parquet"):
        with pytest.raises(FileNotFoundError):
            open(name)
    assert figcapture.missing_input_of(FileNotFoundError("data/file.parquet"), misses) is None
    assert figcapture.missing_input_of(FileNotFoundError("data\\file.parquet"), misses) is None


def test_the_interpreters_own_sys_path_probes_are_not_recorded_as_inputs(remapped, monkeypatch):
    """#1253：`importlib.metadata` 对不存在的 sys.path 条目（Homebrew 的 `python313.zip`）试 zipfile 打开，
    自己吞掉异常；记账不许收，也不许占掉 `MAX_INPUT_MISSES` 的名额。"""
    import sys

    ghost = os.path.abspath("/nonexistent-tavotto-sys-path/python399.zip")
    monkeypatch.setattr(sys, "path", [*sys.path, ghost])
    misses = remapped([])
    with pytest.raises(FileNotFoundError):
        open(ghost, "rb")
    assert misses.items == []
    other = os.path.abspath("/nonexistent-tavotto-sys-path/data.csv")  # 脚本自己写的绝对路径照旧记
    with pytest.raises(FileNotFoundError):
        open(other)
    assert misses.names() == [other]


def test_a_script_that_checks_exists_then_raises_itself_is_a_probe_miss(remapped, tmp_path):
    """一份用户反馈：`if not path.exists(): raise FileNotFoundError(f"... {path}")`——没有一次只读打开落空，
    以前记账为空、判不出缺数据。探路答「没有」的绝对路径记账，脚本自己抛、点了名它 → `missing_input`；
    exists 也查改指表，所以事实与只读打开同形（不带 `via`，对话框给选择器、AI 接得上）。"""
    misses = remapped([])
    data = tmp_path / "proj" / "sub" / "data.xlsx"
    for check in (lambda: data.exists(), lambda: os.path.exists(str(data)), lambda: data.is_file()):
        assert check() is False  # 返回值原样
    fact = figcapture.missing_input_of(FileNotFoundError(f"Excel file not found: {data}"), misses)
    assert fact is not None and "via" not in fact
    assert fact["requested"] == str(data) and fact["absolute"] is True
    # 引号括着点名也认
    quoted = figcapture.missing_input_of(FileNotFoundError(f"'{data}' is missing"), misses)
    assert quoted is not None and quoted["requested"] == str(data)
    # 系统抛的 ENOENT（带 errno，写进不存在的目录之类）不认领探路
    assert (
        figcapture.missing_input_of(FileNotFoundError(2, "No such file", str(data)), misses) is None
    )
    # 没点名 / 点的是别的 / 按路径段只是前缀：不判
    assert figcapture.missing_input_of(FileNotFoundError("data file not found"), misses) is None
    assert figcapture.missing_input_of(FileNotFoundError(f"{data}.bak not found"), misses) is None
    # 此刻已经在了（别处救回来 / 脚本随后建了）：不是缺数据
    _touch(data)
    assert figcapture.missing_input_of(FileNotFoundError(f"missing: {data}"), misses) is None


def test_a_system_enoent_from_an_unrescued_stat_names_the_probed_path(remapped, tmp_path):
    """一份用户反馈：脚本拼出数据的绝对路径、读之前 `path.stat()`（`getsize` / `getmtime` / `os.stat` /
    `os.listdir` 同理），系统抛的 ENOENT 一路到终局——以前只认「脚本自己构造」的异常（errno 为 None），
    这里判成 `script_error`，AI 指认数据也答 `requested_unknown`。改指救不回的那次落空给异常打标：
    终局正是**那一个**异常 → `missing_input`；别的系统 ENOENT（写进不存在的目录）照旧不认领。"""
    misses = remapped([])
    data = tmp_path / "proj" / "output" / "data_1.csv"
    calls = (
        lambda: data.stat(),
        lambda: os.stat(str(data)),
        lambda: os.path.getmtime(data),
        lambda: os.path.getsize(str(data)),
    )
    for call in calls:
        with pytest.raises(FileNotFoundError) as caught:
            call()
        fact = figcapture.missing_input_of(caught.value, misses)
        assert fact is not None and "via" not in fact and "probe_kind" not in fact
        assert fact["requested"] == str(data) and fact["absolute"] is True
    folder = tmp_path / "proj" / "runs"
    with pytest.raises(FileNotFoundError) as caught:
        os.listdir(folder)
    fact = figcapture.missing_input_of(caught.value, misses)
    assert fact is not None and fact["requested"] == str(folder)
    assert fact["probe_kind"] == figcapture.PROBE_DIR_KIND
    # 同一条路径、但不是那次 stat 抛的（写进不存在的目录）：不认领
    with pytest.raises(FileNotFoundError) as caught:
        open(data, "w")
    assert figcapture.missing_input_of(caught.value, misses) is None
    # 异常被脚本包了一层再抛（`raise RuntimeError(...) from exc`）：链上还是那一个，照认
    with pytest.raises(FileNotFoundError) as caught:
        data.stat()
    wrapped = RuntimeError("cannot load data")
    wrapped.__cause__ = caught.value
    assert figcapture.missing_input_of(wrapped, misses)["requested"] == str(data)
    # 此刻已经在了：不是缺数据
    _touch(data)
    assert figcapture.missing_input_of(caught.value, misses) is None


def test_a_sandboxed_relative_stat_miss_is_not_tagged(remapped):
    """沙盒 cwd 下相对路径的 stat 落空不记账、不打标：出口仍是「在脚本目录里运行」的提示。"""
    misses = remapped([])
    with pytest.raises(FileNotFoundError) as caught:
        os.stat("values.csv")
    assert figcapture.missing_input_of(caught.value, misses) is None


def test_a_parser_error_that_names_a_missed_probe_is_missing_input(remapped, tmp_path):
    """`parser.error(...)` 的消息（worker 已证明是用户代码调的）点了名一次没救回的探路 → `missing_input`；
    整条路径照 `_named_miss` 的边界，只写了文件名时按文件名认（左边是汉字也算），取最长的文件名。"""
    misses = remapped([])
    data = tmp_path / "proj" / "不同污染物.xlsx"
    short = tmp_path / "proj" / "物.xlsx"
    folder = tmp_path / "proj" / "data"
    for p in (data, short, folder):
        assert p.exists() is False
    fact = figcapture.parser_error_missing_input(
        "找不到输入表格，请用 --input 指定不同污染物.xlsx 的位置。", misses
    )
    assert fact is not None and fact["requested"] == str(data) and fact["absolute"] is True
    full = figcapture.parser_error_missing_input(f"missing {short}", misses)
    assert full is not None and full["requested"] == str(short)
    # 没点名 / 只点了文件夹名 / 文件名只是更长名字的一段 / 别的文件夹里的同名：不判
    for text in (
        "请用 --input 指定数据文件",
        "找不到 data，请指定",
        "找不到 my不同污染物.xlsx.bak",
        "找不到 other/不同污染物.xlsx",
        "找不到 x不同污染物.xlsx",
    ):
        got = figcapture.parser_error_missing_input(text, misses)
        assert got is None or got["requested"] != str(data), text
    # 只写了文件名的那条若是另一个文件夹里的同名，整条路径不同：不认成 data
    assert figcapture.parser_error_missing_input(
        "找不到 /elsewhere/不同污染物.xlsx", misses
    ) is None or (
        figcapture.parser_error_missing_input("找不到 /elsewhere/不同污染物.xlsx", misses)[
            "requested"
        ]
        != str(data)
    )
    # 此刻已经在了：不是缺数据
    _touch(data)
    assert figcapture.parser_error_missing_input("请指定不同污染物.xlsx", misses) is None


def test_the_script_directory_still_wins_over_a_rule_when_probes_are_remapped(remapped, tmp_path):
    """Codex #1821 P1：顺序永远是 原路径 → 脚本目录（只读回退）→ 用户规则。回退判「沙盒里有没有」问的是真实
    文件系统；改指层让 stat 按规则作答之后，回退若经它问，规则目标会冒充「沙盒里已经有」，脚本旁边的原件被跳过。"""
    project = tmp_path / "project"
    _touch(project / "data.csv", "ORIGINAL")
    mapped = _touch(tmp_path / "mapped" / "data.csv", "MAPPED")
    remapped([{"kind": P, "from": "", "to": str(mapped.parent)}])  # 装在内层
    undo = figcapture.install_relative_read_fallback(
        str(project), str(project)
    )  # 外层，cwd 是空沙盒
    try:
        assert open("data.csv").read() == "ORIGINAL"
        assert pathlib.Path("data.csv").read_text() == "ORIGINAL"
        # 脚本目录里没有的，才轮到规则
        _touch(tmp_path / "mapped" / "only_mapped.csv", "M2")
        assert open("only_mapped.csv").read() == "M2"
    finally:
        undo()


def test_path_glob_follows_a_rule_for_a_folder_named_in_the_pattern(remapped, tmp_path):
    """Codex #1821 P2：`Path(".").glob("old/*.csv")`——要列的文件夹写在模式里，不是接收者本身。"""
    new = tmp_path / "new"
    _touch(new / "a.csv", "1")
    _touch(new / "b.csv", "2")
    remapped([{"kind": P, "from": "old", "to": str(new)}])
    got = sorted(str(p) for p in pathlib.Path(".").glob("old/*.csv"))
    assert got == [os.path.join("old", "a.csv"), os.path.join("old", "b.csv")]
    assert [open(g).read() for g in got] == ["1", "2"]
    assert sorted(p.name for p in pathlib.Path(".").glob("old/**/*.csv")) == ["a.csv", "b.csv"]
    assert list(pathlib.Path(".").glob("elsewhere/*.csv")) == []


def test_path_glob_keeps_rglob_depth_and_directory_only_patterns(remapped, tmp_path):
    """Codex #1821 P2 两条：`rglob("sub/*.csv")` 要在每一层找 `sub`，不能把 `sub` 当成前缀；`glob("*/")` 末尾的
    `/` 表示只要文件夹，换到规则目标里 glob 时不能丢。"""
    new = tmp_path / "new"
    _touch(new / "sub" / "a.csv", "1")
    _touch(new / "nested" / "sub" / "b.csv", "2")
    _touch(new / "top.csv", "3")
    old = tmp_path / "old"
    remapped([{"kind": P, "from": str(old), "to": str(new)}])
    assert sorted(str(p.relative_to(old)) for p in old.rglob("sub/*.csv")) == [
        os.path.join("nested", "sub", "b.csv"),
        os.path.join("sub", "a.csv"),
    ]
    # 与本解释器直接 glob 真实文件夹一致（3.11 起只给文件夹；3.10 自己就连文件一起给）
    native = sorted(p.name for p in new.glob("*/"))  # `new` 本身在：包装原样放行
    assert sorted(p.name for p in old.glob("*/")) == native


def test_the_fallback_does_not_let_a_rule_fake_a_script_directory_file(remapped, tmp_path):
    """Codex #1821 P2：回退判「脚本目录里有没有这个文件」时，`os.path.isfile` 在 POSIX 上内部调的是此刻的
    `os.stat`——改指层包过之后，一条指向脚本目录的绝对规则会让不存在的候选「是文件」，回退就抢在相对规则前面。"""
    project = tmp_path / "project"
    project.mkdir()
    rel_target = _touch(tmp_path / "new" / "a.csv", "1")
    abs_target = _touch(tmp_path / "elsewhere" / "a.csv", "ABS")
    remapped(
        [
            {"kind": P, "from": "", "to": str(rel_target.parent)},
            {"kind": F, "from": str(project / "a.csv"), "to": str(abs_target)},
        ]
    )
    undo = figcapture.install_relative_read_fallback(str(project), str(project))
    try:
        assert open("a.csv").read() == "1"
    finally:
        undo()


def test_relative_probes_are_left_to_the_sandbox_hint_unless_asked(remapped):
    """沙盒 cwd 下相对探路落空：数据多半就在脚本目录里，出口是「在脚本目录里运行」（`ProbeMisses`），
    不当缺数据；cwd 已是脚本目录 / 项目根（`record_relative_probes`）才记。"""
    misses = remapped([])
    assert os.path.exists("data/x.csv") is False
    assert misses.probes == []
    assert figcapture.missing_input_of(FileNotFoundError("data/x.csv not found"), misses) is None
    misses = remapped([], record_relative_probes=True)
    assert os.path.exists("data/x.csv") is False
    fact = figcapture.missing_input_of(FileNotFoundError("data/x.csv not found"), misses)
    assert fact is not None and fact["requested"] == "data/x.csv" and fact["absolute"] is False


def test_file_probes_answer_through_the_remap_table(remapped, tmp_path):
    """exists / isfile / lexists / Path.exists / Path.is_file / stat / getsize 在原路径不在时查同一张改指表：
    规则指向存在的文件就按它答，随后的读经同一张表改道——「先检查再读」的脚本指认一次就跑通。
    类型对不上的（问文件夹、目标是文件）照旧 False；没救回的照旧 False 并记账。"""
    gone = tmp_path / "gone" / "data.csv"
    truth = _touch(tmp_path / "moved" / "data.csv", "truth")
    misses = remapped([{"kind": F, "from": str(gone), "to": str(truth)}])
    assert os.path.exists(str(gone)) and os.path.isfile(str(gone)) and os.path.lexists(str(gone))
    assert gone.exists() and gone.is_file()
    assert os.path.getsize(str(gone)) == 5 and gone.stat().st_size == 5
    assert gone.read_text() == "truth"
    assert all(p["requested"] != str(gone) for p in misses.probes)  # 救回来的不记账
    assert not gone.is_dir() and not os.path.isdir(str(gone))  # 目标是文件：问文件夹照旧 False
    other = tmp_path / "gone" / "other.csv"
    assert not other.exists()
    with pytest.raises(FileNotFoundError):
        os.stat(str(other))
    assert misses.probes[-1]["requested"] == str(other)


def test_folder_probes_list_the_linked_folder_under_the_scripts_own_paths(remapped, tmp_path):
    """数据文件夹整个挪走、用户指认了新文件夹（`prefix` 规则）：listdir / scandir / isdir / os.walk / glob /
    Path.iterdir / Path.glob 都看到新文件夹的内容，而给回脚本的路径仍是脚本写的那个前缀——随后的读经改指表。"""
    import glob

    old = tmp_path / "old" / "runs"
    new = tmp_path / "new" / "runs"
    _touch(new / "a.csv", "1")
    _touch(new / "b.csv", "2")
    _touch(new / "sub" / "c.csv", "3")
    remapped([{"kind": P, "from": str(old), "to": str(new)}])
    assert os.path.isdir(str(old)) and old.is_dir() and old.exists()
    assert sorted(os.listdir(str(old))) == ["a.csv", "b.csv", "sub"]
    with os.scandir(str(old)) as it:
        assert sorted(e.name for e in it) == ["a.csv", "b.csv", "sub"]
    hits = sorted(glob.glob(str(old / "*.csv")))
    assert hits == [str(old / "a.csv"), str(old / "b.csv")]
    assert [open(h).read() for h in hits] == ["1", "2"]
    assert sorted(glob.glob(str(old / "**" / "*.csv"), recursive=True)) == [
        str(old / "a.csv"),
        str(old / "b.csv"),
        str(old / "sub" / "c.csv"),
    ]
    walked = {root: sorted(files) for root, _dirs, files in os.walk(str(old))}
    assert walked == {str(old): ["a.csv", "b.csv"], str(old / "sub"): ["c.csv"]}
    assert sorted(p.name for p in old.iterdir()) == ["a.csv", "b.csv", "sub"]
    assert all(p.parent == old for p in old.iterdir())
    assert sorted(p.read_text() for p in old.iterdir() if p.suffix == ".csv") == ["1", "2"]
    assert sorted(str(p) for p in old.glob("*.csv")) == [str(old / "a.csv"), str(old / "b.csv")]
    assert sorted(str(p) for p in old.rglob("*.csv"))[-1] == str(old / "sub" / "c.csv")
    # 没规则命中的文件夹：照旧不存在
    with pytest.raises(FileNotFoundError):
        os.listdir(str(tmp_path / "elsewhere"))


def test_enoent_fact_names_a_bare_message_path_and_native_miss_pairs_it(tmp_path):
    (tmp_path / "fig.py").write_text(
        "import pyarrow.parquet as pq\n"
        "y = pq.read_table('cg_data.parquet').column('y').to_pylist()\n",
        encoding="utf-8",
    )
    fact = figcapture.enoent_fact(FileNotFoundError("cg_data.parquet"))
    assert fact["filename"] is None and fact["named"] == "cg_data.parquet"
    hit = inputremap.native_miss("fig.py", tmp_path, fact)
    assert (
        hit is not None
        and hit["requested"] == "cg_data.parquet"
        and hit["literal"] == "cg_data.parquet"
    )
    # 多行 / errno 二元形态不是「一条路径」
    assert figcapture.enoent_fact(FileNotFoundError(2, "No such file"))["named"] is None
    assert figcapture.enoent_fact(FileNotFoundError("a\nb"))["named"] is None


def test_pyarrow_parquet_readers_are_read_calls():
    import ast

    for call in (
        "pq.read_table('a.parquet')",
        "pq.ParquetFile('a.parquet')",
        "pq.ParquetDataset('d')",
    ):
        assert inputremap.is_read_call(ast.parse(call).body[0].value), call


# --------------------------------------------------------------- 执行描述
def _spec(rules=()):
    return execspec.safe_spec(
        "fig.py", "/proj", "main", interpreter="/usr/bin/python3", sandbox="/box", input_remap=rules
    )


def test_no_rules_leaves_the_argv_byte_for_byte():
    plain = execspec.worker_argv(_spec(), worker_py="/w.py", out_dir="/o")
    rules = [{"kind": P, "from": "", "to": "/data"}]
    with_rules = execspec.worker_argv(_spec(rules), worker_py="/w.py", out_dir="/o")
    assert "--input-remap" not in plain
    assert with_rules[: len(plain)] == plain
    assert with_rules[len(plain)] == "--input-remap"
    # 规则是本机路径：不进跨机器稳定的那一档
    assert _spec(rules).stable_payload() == _spec().stable_payload()
    assert execspec.spec_from_payload(_spec(rules).to_payload()) == _spec(rules)


# --------------------------------------------------------------- 真 worker
SCRIPT_REL = """\
import matplotlib.pyplot as plt
with open("data/values.txt") as f:
    value = f.read().strip()
print(f"[value] {value}")
fig, ax = plt.subplots()
ax.set_title(value)
fig.savefig("values.png")
"""


@pytest.fixture
def figs(tmp_path):
    root = tmp_path / "figs"
    root.mkdir()
    yield root
    engine_pool.shutdown_all(str(root), wait=True)
    for r in inputremap.rules_for(root):
        inputremap.remove_rule(root, r["kind"], r["from"])


EXISTS_THEN_RAISE = """
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
BASE_DIR = Path(__file__).resolve().parent
DATA = BASE_DIR / "values.csv"

def load(path):
    if not path.exists():
        raise FileNotFoundError(f"Data file not found: {path}")
    return [float(v) for v in path.read_text().split()]

values = load(DATA)
print("[loaded]", values)
plt.plot(values)
plt.savefig("values.png")
"""


@needs_worker
@pytest.mark.parametrize("mode", [workdir.MODE_SANDBOX, workdir.MODE_PROJECT])
def test_a_script_that_checks_then_raises_is_missing_input_and_one_pick_fixes_it(
    figs, tmp_path, mode
):
    """一份用户反馈：脚本按 `__file__` 拼绝对路径，先 `exists()` 再自己 raise。数据不在 → `missing_input`
    （不再是 script_error），主条目给选择器；用户（或经确认的 AI）指认一次，重跑就读到那份数据出图。"""
    (figs / "fig.py").write_text(EXISTS_THEN_RAISE, encoding="utf-8")
    workdir.set_mode(figs, mode)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    offer = err.value.missing_input
    assert offer is not None and offer["via"] == inputremap.VIA_OPEN and offer["absolute"] is True
    assert Path(offer["requested"]).name == "values.csv"
    known = inputremap.known_requests("fig.py", figs, offer)
    assert known == {offer["requested"]: inputremap.VIA_OPEN}
    # 数据在上一级文件夹（反馈里的形状）：指认那一份，重跑出图、读的就是它
    chosen = _touch(tmp_path / "values.csv", "4 5 6")
    inputremap.link(figs, offer["requested"], str(chosen), "file")
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["values"]
    assert "[loaded] [4.0, 5.0, 6.0]" in worker._log_tail()


ARGPARSE_ERROR_ON_MISSING = """
import argparse
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE_DIR = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--input", default=None)
args = parser.parse_args()
path = Path(args.input) if args.input else BASE_DIR / "不同数据.csv"
if not path.exists():
    parser.error("找不到输入表格，请用 --input 指定不同数据.csv 的位置。")
values = [float(v) for v in path.read_text(encoding="utf-8").split()]
print("[loaded]", values)
plt.plot(values)
plt.savefig("values.png")
"""


@needs_worker
def test_a_script_that_reports_missing_data_through_parser_error_is_missing_input(figs, tmp_path):
    """一份用户反馈：参数都有默认值，脚本 `parse_args()` 之后自己查数据、找不到就 `parser.error("找不到 …")`
    （exit 2 + usage）。以前判成 `script_needs_arguments`、引去「运行参数」——死胡同；缺的是数据。
    消息只写了文件名、前面紧挨着汉字也认（ADR 0106 修订 2026-11-14）；指认一次，重跑出图。"""
    (figs / "fig.py").write_text(ARGPARSE_ERROR_ON_MISSING, encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    offer = err.value.missing_input
    assert offer is not None and offer["via"] == inputremap.VIA_OPEN and offer["absolute"] is True
    assert Path(offer["requested"]).name == "不同数据.csv"
    chosen = _touch(tmp_path / "elsewhere" / "不同数据.csv", "4 5 6")
    inputremap.link(figs, offer["requested"], str(chosen), "file")
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["values"]
    assert "[loaded] [4.0, 5.0, 6.0]" in worker._log_tail()


@needs_worker
def test_argparse_own_errors_and_unrelated_parser_errors_still_ask_for_arguments(figs):
    """反面：argparse 解析时自己报的（缺必填）、脚本自己 `parser.error` 但没点名任何落空的探路，都仍是
    `script_needs_arguments`——只有「点了名一次没找到的数据」才改判。"""
    (figs / "req.py").write_text(
        "import argparse\np = argparse.ArgumentParser()\np.add_argument('--input', required=True)\n"
        "p.parse_args()\n",
        encoding="utf-8",
    )
    (figs / "own.py").write_text(
        "import argparse, os\np = argparse.ArgumentParser()\np.add_argument('--n', type=int, default=0)\n"
        "a = p.parse_args()\nos.path.exists(os.path.abspath(__file__) + '.missing.csv')\n"
        "if a.n < 1:\n    p.error('--n 必须大于 0')\n",
        encoding="utf-8",
    )
    # argparse 自己在解析时报的（`type=` 回调探路落空、抛 ArgumentTypeError 点名文件）：调 `error` 的是 argparse，
    # 是「你给的参数不对」，不改判
    (figs / "typed.py").write_text(
        "import argparse, os\n"
        "def existing(v):\n"
        "    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), v)\n"
        "    if not os.path.exists(p):\n"
        "        raise argparse.ArgumentTypeError('找不到 ' + v)\n"
        "    return p\n"
        "ap = argparse.ArgumentParser()\nap.add_argument('--input', type=existing, default='typed.csv')\n"
        "ap.parse_args()\n",
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    for script in ("req.py", "own.py", "typed.py"):
        with pytest.raises(engine_pool.WorkerError) as err:
            engine_pool.build(script, str(figs), "__main__")
        assert err.value.code == "script_needs_arguments", script


GLOB_FOLDER = """
import glob, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
RUNS = {runs!r}
files = sorted(glob.glob(os.path.join(RUNS, "*.csv")))
if not files:
    raise FileNotFoundError(f"no csv files in {{RUNS}}")
values = [float(open(f).read()) for f in files]
print("[loaded]", values, [os.path.basename(f) for f in files])
plt.plot(values)
plt.savefig("runs.png")
"""


@needs_worker
def test_a_globbed_data_folder_that_moved_is_fixed_by_pointing_at_the_new_folder(figs, tmp_path):
    """数据文件夹整个挪走，脚本 `glob("<文件夹>/*.csv")` 一个都找不到、自己报错：`missing_input`、要的是文件夹；
    指认新文件夹一次，重跑 glob 就找到那里的文件、读到那里的数据（ADR 0106 修订 2026-11-09）。"""
    old = tmp_path / "old" / "runs"
    (figs / "fig.py").write_text(GLOB_FOLDER.format(runs=str(old)), encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    offer = err.value.missing_input
    assert offer is not None and offer["via"] == inputremap.VIA_OPEN
    assert offer["requested"] == str(old) and offer["probe_kind"] == inputremap.PROBE_DIR
    new = tmp_path / "new" / "runs"
    _touch(new / "a.csv", "7")
    _touch(new / "b.csv", "8")
    inputremap.link(figs, offer["requested"], str(new), "dir")
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["runs"]
    assert "[loaded] [7.0, 8.0] ['a.csv', 'b.csv']" in worker._log_tail()


@needs_worker
@pytest.mark.no_project_copy
def test_a_sandboxed_relative_check_then_raise_stays_a_script_error(figs):
    """沙盒 cwd 下相对路径 exists 落空再自己 raise：数据就在脚本目录里时出口是「在脚本目录里运行」，不改判缺数据。"""
    (figs / "fig.py").write_text(
        "import os\nif not os.path.exists('values.csv'):\n"
        "    raise FileNotFoundError('values.csv not found')\n",
        encoding="utf-8",
    )
    (figs / "values.csv").write_text("1 2 3", encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == "script_error"


STAT_THEN_READ = """
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

SOURCE = Path(__file__).resolve().parent.parent / "output" / ("values" + "_1.csv")
print("[size]", SOURCE.stat().st_size > 0)
values = [float(v) for v in SOURCE.read_text().split()]
print("[loaded]", values)
plt.plot(values)
plt.savefig("values.png")
"""


@needs_worker
@pytest.mark.parametrize("mode", [workdir.MODE_SANDBOX, workdir.MODE_PROJECT])
def test_a_computed_path_that_is_stat_first_is_missing_input_and_one_pick_fixes_it(
    figs, tmp_path, mode
):
    """一份用户反馈：脚本拼出数据路径（没有可对账的整串常量），先 `SOURCE.stat()` 再读；数据文件不在 →
    以前 `script_error`、AI 指认答 `requested_unknown`。现在 `missing_input`，指认一次重跑读到那份数据出图。"""
    (figs / "fig.py").write_text(STAT_THEN_READ, encoding="utf-8")
    workdir.set_mode(figs, mode)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    offer = err.value.missing_input
    assert offer is not None and offer["via"] == inputremap.VIA_OPEN and offer["absolute"] is True
    assert Path(offer["requested"]).name == "values_1.csv"
    known = inputremap.known_requests("fig.py", figs, offer)
    assert known == {offer["requested"]: inputremap.VIA_OPEN}
    chosen = _touch(tmp_path / "output" / "values.csv", "4 5 6")
    inputremap.link(figs, offer["requested"], str(chosen), "file")
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["values"]
    assert "[loaded] [4.0, 5.0, 6.0]" in worker._log_tail()


@needs_worker
def test_relative_data_missing_then_pointed_at(figs, tmp_path):
    (figs / "fig.py").write_text(SCRIPT_REL, encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    # FO08 的反例：项目里别处有一份同名不同值的文件——不搜同名，只认用户指认的
    _touch(figs / "old" / "data" / "values.txt", "decoy")
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    offer = err.value.missing_input
    assert offer is not None and offer["requested"] == "data/values.txt"
    assert offer["absolute"] is False and offer["script"] == "fig.py"

    chosen = _touch(tmp_path / "moved" / "data" / "values.txt", "truth-42")
    inputremap.add_rule(
        figs, inputremap.derive("data/values.txt", str(chosen), chosen_is_dir=False)
    )
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["values"]
    assert "[value] truth-42" in worker._log_tail()
    assert worker.spec.input_remap == tuple(inputremap.rules_for(figs))


@needs_worker
def test_absolute_data_moved_then_pointed_at(figs, tmp_path):
    gone = tmp_path / "gone" / "proj" / "data" / "values.txt"
    (figs / "fig.py").write_text(
        SCRIPT_REL.replace('"data/values.txt"', repr(gone.as_posix())), encoding="utf-8"
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    assert err.value.missing_input["requested"] == gone.as_posix()
    assert err.value.missing_input["absolute"] is True

    chosen = _touch(tmp_path / "new" / "proj" / "data" / "values.txt", "truth-7")
    inputremap.add_rule(figs, inputremap.derive(gone.as_posix(), str(chosen), chosen_is_dir=False))
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["values"]
    assert "[value] truth-7" in worker._log_tail()
    # 原路径回来了：规则不起作用，读原件
    _touch(gone, "original")
    engine_pool.shutdown_all(str(figs), wait=True)
    worker, _ = engine_pool.build("fig.py", str(figs), "__main__")
    assert "[value] original" in worker._log_tail()


@needs_worker
def test_the_same_rules_hold_in_the_script_dir_mode(figs, tmp_path):
    (figs / "fig.py").write_text(SCRIPT_REL, encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_PROJECT)
    chosen = _touch(tmp_path / "moved" / "data" / "values.txt", "truth-3")
    inputremap.add_rule(
        figs, inputremap.derive("data/values.txt", str(chosen), chosen_is_dir=False)
    )
    try:
        worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
        assert "[value] truth-3" in worker._log_tail()
    finally:
        workdir.set_mode(figs, workdir.MODE_SANDBOX)


@needs_worker
def test_a_script_that_checks_first_gets_the_static_list(figs):
    (figs / "fig.py").write_text(
        'import os\nif os.path.exists("data/values.txt"):\n'
        "    import matplotlib.pyplot as plt\n    plt.plot([1])\n"
        'else:\n    print("找不到数据")\n',
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    worker, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert resp.get("stems") == {}
    err = engine_pool.missing_stem_error(worker, "fig", [])
    assert err is not None and err.code == engine_pool.NO_FIGURES_CODE
    assert err.missing_input is not None and err.missing_input["requested"] is None
    assert err.missing_input["others"] == [
        {
            "path": "data/values.txt",
            "absolute": False,
            # exists 也查改指表（ADR 0106 修订 2026-11-09）：只被它问过的路径给选择器
            "via": inputremap.VIA_OPEN,
            "probe_kind": inputremap.PROBE_ANY,
        }
    ]


@needs_worker
def test_a_script_that_checks_then_exits_gets_the_static_list(figs):
    """最常见的写法是判空后自己 `sys.exit("找不到数据")`——码是 `script_exited`，同样挂静态载荷。"""
    (figs / "fig.py").write_text(
        'import os, sys\nif not os.path.exists("data/values.txt"):\n    sys.exit("找不到数据")\n',
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.SCRIPT_EXITED_CODE
    assert err.value.missing_input is not None
    assert err.value.missing_input["others"] == [
        {
            "path": "data/values.txt",
            "absolute": False,
            # exists 也查改指表（ADR 0106 修订 2026-11-09）：只被它问过的路径给选择器
            "via": inputremap.VIA_OPEN,
            "probe_kind": inputremap.PROBE_ANY,
        }
    ]


def test_absolute_paths_that_are_only_probed_get_no_picker(tmp_path):
    """绝对路径被 `exists()` / `listdir()` / `glob()` / `getsize()` / `Path(...).exists()` 问：探路也查改指表
    （ADR 0106 修订 2026-11-09），按 `open` 给选择器，问的是文件夹 / glob 的 `probe_kind` 是 `dir`。只有不查表的
    ovito `import_file`（C++ 读取器）问过的仍是探路——给了选择器就是死循环（指认 → 重跑 → 照样落空 → 再弹）。
    先赋给一个只赋值一次的名字再探（`DATA = "…"; exists(DATA)`）同样认得出是哪一串。"""
    (tmp_path / "fig.py").write_text(
        "import glob, os\nfrom pathlib import Path\n"
        'if not os.path.exists("/nonexistent/tavotto/a/x.csv"):\n    raise SystemExit(1)\n'
        'os.listdir("/nonexistent/tavotto/b/runs")\n'
        'glob.glob("/nonexistent/tavotto/c/*.csv")\n'
        'Path("/nonexistent/tavotto/d/y.csv").exists()\n'
        'open("/nonexistent/tavotto/e/z.csv")\n'
        'open("/nonexistent/tavotto/a/x.csv")\n'
        'DATA = "/nonexistent/tavotto/f/w.csv"\n'  # 最常见的写法：常量先进名字，再被探
        "if not os.path.exists(DATA):\n    raise SystemExit(1)\n"
        'TWICE = "/nonexistent/tavotto/g/v.csv"\nTWICE = "/nonexistent/tavotto/g/u.csv"\n'
        "os.path.exists(TWICE)\n"  # 赋值两次：说不清探的是哪个，不跟
        # 别名与首开探路同一份（`databinding._Aliases`）：换个名字 import 照样是探路
        "import glob as g\nfrom glob import iglob as gg\nfrom pathlib import Path as P\n"
        'g.glob("/nonexistent/tavotto/h/*.csv")\n'
        'gg("/nonexistent/tavotto/i/*.csv")\n'
        'P("/nonexistent/tavotto/j/t.csv").exists()\n'
        # glob 的起算目录 `root_dir=` 同样是 glob 在问（模式是变量也一样）
        'glob.glob("*.csv", root_dir="/nonexistent/tavotto/k")\n'
        'ROOT = "/nonexistent/tavotto/l"\npat = "*.csv"\ng.glob(pat, root_dir=ROOT)\n'
        'os.path.getsize("/nonexistent/tavotto/m/s.csv")\n'
        # 不查表的 C++ 读取器；同一串 exists 也问过，仍按探路算
        "from ovito.io import import_file\n"
        'import_file("/nonexistent/tavotto/n/t.dump")\n'
        'os.path.exists("/nonexistent/tavotto/n/t.dump")\n',
        encoding="utf-8",
    )
    got = {
        o["path"]: (o["via"], o["probe_kind"])
        for o in inputremap.static_missing("fig.py", tmp_path, [])
    }
    OP, ANY_, DIR_ = inputremap.VIA_OPEN, inputremap.PROBE_ANY, inputremap.PROBE_DIR
    assert got == {
        "/nonexistent/tavotto/a/x.csv": (OP, ANY_),
        "/nonexistent/tavotto/b/runs": (OP, DIR_),
        "/nonexistent/tavotto/c/*.csv": (OP, DIR_),
        "/nonexistent/tavotto/d/y.csv": (OP, ANY_),
        "/nonexistent/tavotto/e/z.csv": (OP, ANY_),
        "/nonexistent/tavotto/f/w.csv": (OP, ANY_),
        # 赋值两次的 TWICE：说不清被探的是哪一个，两个值又都不在任何读取调用里——不是能证明的输入，不列
        "/nonexistent/tavotto/h/*.csv": (OP, DIR_),
        "/nonexistent/tavotto/i/*.csv": (OP, DIR_),
        "/nonexistent/tavotto/j/t.csv": (OP, ANY_),
        "/nonexistent/tavotto/k": (OP, DIR_),
        "/nonexistent/tavotto/l": (OP, DIR_),
        "/nonexistent/tavotto/m/s.csv": (OP, ANY_),
        "/nonexistent/tavotto/n/t.dump": (inputremap.VIA_PROBE, inputremap.PROBE_FILE),
    }


def test_only_arguments_of_read_calls_count_as_missing_data(tmp_path):
    """「一并修好」里只列脚本**真要读**的（用户 09-29 截图）：坐标轴标签、存图 / 写出的目标、写模式打开、
    `.py`、当输出目录用的路径都不是缺的数据；`color.txt` 这类名字按用法——只出现在写出调用里的不算。
    从来源判（进没进读取调用），不按字符串长相事后去猜。"""
    (tmp_path / "fig.py").write_text(
        "import os, numpy as np, pandas as pd, matplotlib.pyplot as plt\n"
        "from pathlib import Path\n"
        'OUT = "数据汇总/part2/绘图缓存"\n'
        "os.makedirs(OUT, exist_ok=True)\n"
        'ax = plt.gca(); ax.set_xlabel("Distance $z$ ($\\mu$m)")\n'
        'ax.set_ylabel("rate/day (a.u.)")\n'
        'plt.savefig(os.path.join(OUT, "fig2.png"))\n'
        'plt.savefig("results/fig1.pdf")\n'
        'with open("color.txt", "w") as f:\n    f.write("red")\n'
        'open("logs/stream.txt", mode="a").write("x")\n'
        'exec(open("helpers/util.py").read()) if False else None\n'
        'np.savetxt("out/table.csv", [1])\n'
        # 真要读的：相对 / 绝对 / 拼出来的 / 先赋给名字的 / Path 的读
        'df = pd.read_csv("data/points.csv")\n'
        'arr = np.loadtxt("/nonexistent/tavotto/raw/a.dat")\n'
        'SRC = "/nonexistent/tavotto/raw/b.csv"\n'
        "b = pd.read_csv(SRC)\n"
        'c = Path("inputs/c.json").read_text()\n'
        'd = open(os.path.join("inputs", "d.txt")).read()\n'
        # 目录常量拼出来的：打头的那一段算（它是那条路径的前缀）
        'RAW = "/nonexistent/tavotto/raw2"\n'
        'e = np.load(os.path.join(RAW, "e.npy"))\n'
        'f = pd.read_csv(Path("inputs") / "f.csv")\n',
        encoding="utf-8",
    )
    got = sorted(o["path"] for o in inputremap.static_missing("fig.py", tmp_path))
    assert got == sorted(
        [
            "data/points.csv",
            "/nonexistent/tavotto/raw/a.dat",
            "/nonexistent/tavotto/raw/b.csv",
            "inputs/c.json",
            "/nonexistent/tavotto/raw2",
        ]
    ), got
    # `open(os.path.join("inputs", "d.txt"))`：打头的 `inputs` 不像数据路径、后面的 `d.txt` 只是片段——不列，
    # 运行时 worker 会说出真正缺的那一串；`helpers/util.py` 是在读，但读的是代码不是数据


def test_the_requested_path_keeps_the_probe_classification_of_the_same_literal(tmp_path):
    """运行时缺的那一串在脚本里也被不查改指表的探路问过（`import_file("x.csv"); open("x.csv")`，ovito 的 C++
    读取器）：顶层 `via` 跟着静态那一条走，不给选择器——改指救不回它（Codex 评 #716 P2）。Python 的探路
    （exists / getsize / listdir / glob）都查改指表，不在此列（ADR 0106 修订 2026-11-09）。"""
    (tmp_path / "fig.py").write_text(
        'import sys\nfrom ovito.io import import_file\npresent = import_file("x.csv")\n'
        'data = open("x.csv").read()\n'
        "if not present:\n    sys.exit(1)\n"
        'open("y.csv")\n',
        encoding="utf-8",
    )
    got = inputremap.payload_for("fig.py", tmp_path, {"requested": "x.csv", "absolute": False})
    assert got is not None and got["via"] == inputremap.VIA_PROBE
    assert [o["path"] for o in got["others"]] == ["y.csv"]
    # 只被 open 读的那一串：照旧给选择器
    got = inputremap.payload_for("fig.py", tmp_path, {"requested": "y.csv", "absolute": False})
    assert got is not None and got["via"] == inputremap.VIA_OPEN


@needs_worker
def test_a_plain_script_error_stays_a_script_error(figs):
    (figs / "fig.py").write_text("raise ValueError('boom')\n", encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == "script_error"
    assert err.value.missing_input is None


# --------------------------------------------------------------- #1253 真 worker：C++ 读取器的落空不被错配
PARQUET_SCRIPT = """\
import sys
import importlib.metadata as md
import matplotlib.pyplot as plt
import pyarrow.parquet as pq

# 先造两笔与这次异常无关的落空：被 try 吞掉的可选读（最近一次落空的候选），
# 以及 importlib.metadata 扫 sys.path 时对不存在的 zip 条目的 zipfile 打开
sys.path.append({ghost!r})
list(md.distributions())
try:
    open("optional.cfg")
except OSError:
    pass
y = pq.read_table({name!r}).column("y").to_pylist()
fig, ax = plt.subplots()
ax.plot(y)
fig.savefig("p.png")
"""


def _write_parquet(path: Path) -> None:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    pq.write_table(pa.table({"y": [1, 2, 3]}), str(path))


def _worker_has_pyarrow() -> bool:
    import subprocess
    import sys

    return (
        subprocess.run(
            [WORKER_PY or sys.executable, "-c", "import pyarrow.parquet"], capture_output=True
        ).returncode
        == 0
    )


@needs_worker
def test_a_cpp_reader_miss_in_the_sandbox_is_not_pinned_on_an_unrelated_path(figs, tmp_path):
    """#1253：数据就在脚本目录，沙盒 cwd 下 pyarrow 读不到 → `script_error` + `extra.enoent`（点名
    `cg_data.parquet`）；绝不指认 import 探测的 zip 或被吞掉的 `optional.cfg`，不报 `missing_input`。
    （数据在脚本目录里找得到，所以静态证据里它不是「哪儿都找不到」的候选：不挂 native 载荷。）"""
    if not _worker_has_pyarrow():
        pytest.skip("worker 解释器没有 pyarrow")
    ghost = str(tmp_path / "ghost" / "python399.zip")
    _write_parquet(figs / "cg_data.parquet")
    (figs / "fig.py").write_text(
        PARQUET_SCRIPT.format(ghost=ghost, name="cg_data.parquet"), encoding="utf-8"
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == "script_error"
    assert err.value.missing_input is None
    assert err.value.extra["enoent"]["named"] == "cg_data.parquet"
    assert "python399.zip" not in str(err.value) and "optional.cfg" not in str(err.value)

    # 同一项目切到脚本目录：数据就在 cwd，出图
    workdir.set_mode(figs, workdir.MODE_PROJECT)
    engine_pool.shutdown_all(str(figs), wait=True)
    _, resp = engine_pool.build("fig.py", str(figs), "__main__")
    assert sorted(resp.get("stems") or {}) == ["p"]


@needs_worker
def test_a_cpp_reader_miss_of_a_file_that_exists_nowhere_is_native(figs, tmp_path):
    """数据哪儿都没有：静态证据对得上 → `script_error` + `via=native` 指向缺的那串（ADR 0110 §一），
    而不是最近一次落空的 `optional.cfg` / import 探测的 zip。"""
    if not _worker_has_pyarrow():
        pytest.skip("worker 解释器没有 pyarrow")
    ghost = str(tmp_path / "ghost" / "python399.zip")
    (figs / "fig.py").write_text(
        PARQUET_SCRIPT.format(ghost=ghost, name="cg_absent.parquet"), encoding="utf-8"
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == "script_error"
    offer = err.value.missing_input
    assert offer is not None and offer["via"] == "native"
    assert offer["requested"] == "cg_absent.parquet"
    # 被指认的与消息里都没有它们（`others` 是脚本里写着、此刻哪儿都找不到的常量，那两串本来就在脚本里）
    assert "python399.zip" not in str(err.value) and "optional.cfg" not in str(err.value)
    assert "python399.zip" not in offer["requested"] and "optional.cfg" not in offer["requested"]


@needs_worker
def test_a_cpp_reader_miss_that_matches_no_literal_claims_nothing(figs, tmp_path):
    """静态证据对不上（路径是运行时拼出来的）：不判 `missing_input`，也不指认无关的落空。"""
    if not _worker_has_pyarrow():
        pytest.skip("worker 解释器没有 pyarrow")
    ghost = str(tmp_path / "ghost" / "python399.zip")
    script = PARQUET_SCRIPT.format(ghost=ghost, name="x").replace(
        "pq.read_table('x')", 'pq.read_table(chr(99) + "g_missing" + chr(46) + "parquet")'
    )
    assert "chr(99)" in script
    (figs / "fig.py").write_text(script, encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == "script_error"
    assert err.value.missing_input is None
    assert "python399.zip" not in str(err.value) and "optional.cfg" not in str(err.value)


@needs_worker
def test_a_python_open_of_a_missing_file_is_still_missing_input(figs, tmp_path):
    """原路径不被改坏：Python 层 `open` 读缺失的文件仍是 `missing_input`（via=open）。"""
    ghost = str(tmp_path / "ghost" / "python399.zip")
    (figs / "fig.py").write_text(
        "import sys\nimport importlib.metadata as md\n"
        f"sys.path.append({ghost!r})\nlist(md.distributions())\n"
        'with open("data/absent.txt") as f:\n    f.read()\n',
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    with pytest.raises(engine_pool.WorkerError) as err:
        engine_pool.build("fig.py", str(figs), "__main__")
    assert err.value.code == engine_pool.MISSING_INPUT_CODE
    assert err.value.missing_input["requested"] == "data/absent.txt"


# --------------------------------------------------------------- HTTP
@pytest.fixture
def client():
    from tavotto import app as m

    m.app.config["TESTING"] = True
    return m.app.test_client()


def test_runtime_materialization_from_an_older_generation_is_dropped(
    client, figs, tmp_path, monkeypatch
):
    """试运行 / 渲染途中改了指认：物化在改指表的锁里核对代次——旧代次的预览不写进 cache，也就不会带着
    **新**表的指纹被当成新鲜（Codex 评 #716 P1）。代次对得上照常物化。"""
    import types

    from tavotto import app as m

    m.open_project(str(figs))
    try:
        materialized: list = []
        monkeypatch.setattr(
            m.engine_runtimeasset, "materialize", lambda *a, **k: materialized.append(a)
        )
        monkeypatch.setattr(
            m, "_safe_worker", lambda *a, **k: types.SimpleNamespace(svg_path=lambda st: figs / st)
        )
        old = inputremap.generation(figs)
        inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})
        with m.app.test_request_context():
            m._materialize_runtime("fig.py", "__main__", [{"stem": "fig"}], remap_generation=old)
            assert materialized == []
            m._materialize_runtime(
                "fig.py",
                "__main__",
                [{"stem": "fig"}],
                remap_generation=inputremap.generation(figs),
            )
        assert len(materialized) == 1
    finally:
        m.close_project(
            next(p for p, c in m.PROJECTS.items() if str(c.path) == str(figs)), wait=True
        )


def test_http_add_list_and_remove(client, figs, tmp_path):
    from tavotto import app as m

    m.open_project(str(figs))
    try:
        chosen = _touch(tmp_path / "moved" / "data" / "values.txt")
        resp = client.post(
            "/api/engine/input-remap",
            json={"requested": "data/values.txt", "chosen": str(chosen), "chosen_kind": "file"},
        )
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()["rule"] == {"kind": P, "from": "", "to": str(tmp_path / "moved")}
        env = client.get("/api/engine/environment").get_json()
        assert env["project"]["input_remap"]["rules"][0]["to"] == str(tmp_path / "moved")
        resp = client.post(
            "/api/engine/input-remap",
            json={"requested": "data/z.txt", "chosen": str(tmp_path), "chosen_kind": "dir"},
        )
        assert resp.status_code == 400
        assert resp.get_json()["code"] == inputremap.ERROR_NOT_FOUND_IN_DIR
        assert resp.get_json()["params"]["name"] == "z.txt"
        resp = client.delete("/api/engine/input-remap", json={"kind": P, "from": ""})
        assert resp.status_code == 200 and resp.get_json()["input_remap"]["rules"] == []
        resp = client.delete("/api/engine/input-remap", json={"kind": P, "from": ""})
        assert resp.get_json()["code"] == inputremap.ERROR_RULE_UNKNOWN
    finally:
        for pid in [p for p, ctx in list(m.PROJECTS.items()) if str(ctx.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_the_endpoint_and_ai_repair_share_one_link_function(client, figs, tmp_path, monkeypatch):
    """数据失联弹窗的端点与 AI 修复的 `link_data_file` 只调 `inputremap.link`：校验与推导不复制第二份。"""
    from tavotto import app as m

    m.open_project(str(figs))
    try:
        seen = []
        real = inputremap.link

        def spy(root, requested, chosen, kind):
            seen.append((requested, kind))
            return real(root, requested, chosen, kind)

        monkeypatch.setattr(inputremap, "link", spy)
        chosen = _touch(tmp_path / "moved" / "data" / "values.txt")
        resp = client.post(
            "/api/engine/input-remap",
            json={"requested": "data/values.txt", "chosen": str(chosen), "chosen_kind": "auto"},
        )
        assert resp.status_code == 200, resp.get_json()
        assert seen == [("data/values.txt", "auto")]
        bad = client.post(
            "/api/engine/input-remap", json={"requested": 1, "chosen": "x", "chosen_kind": "file"}
        )
        assert bad.status_code == 400
        assert bad.get_json()["code"] == inputremap.ERROR_REQUESTED_INVALID
    finally:
        for pid in [p for p, ctx in list(m.PROJECTS.items()) if str(ctx.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_every_window_of_the_project_hears_that_the_remap_table_changed(client, figs, tmp_path):
    """两个窗口开着同一个项目（两条事件流）：A 改指 / 删指，B 同样收到 `input_remap_changed`（带代次），
    据此作废按旧表画的东西（Codex 评 #716 P1）。事件带的代次与接口响应里的一致，前端据此去重。"""
    import queue as _queue

    from tavotto import app as m

    m.open_project(str(figs))
    a, b = _queue.Queue(), _queue.Queue()
    m._sse_subs.extend([a, b])
    try:
        chosen = _touch(tmp_path / "moved" / "data" / "values.txt")
        resp = client.post(
            "/api/engine/input-remap",
            json={"requested": "data/values.txt", "chosen": str(chosen), "chosen_kind": "file"},
        )
        assert resp.status_code == 200, resp.get_json()
        added_gen = resp.get_json()["input_remap"]["generation"]
        resp = client.delete("/api/engine/input-remap", json={"kind": P, "from": ""})
        assert resp.status_code == 200
        removed_gen = resp.get_json()["input_remap"]["generation"]

        def remap_events(q):
            out = []
            while not q.empty():
                ev, data = q.get_nowait()
                if ev == "input_remap_changed":
                    out.append(data)
            return out

        got_a, got_b = remap_events(a), remap_events(b)
        assert [e["reason"] for e in got_b] == ["added", "removed"]
        assert got_a == got_b
        assert got_b[1]["generation"] == got_b[0]["generation"] + 1
        assert got_b[1]["generation"] == inputremap.generation(figs)
        # 发起的窗口按接口响应本地作废的那一代，就是事件里的那一代
        assert [e["generation"] for e in got_b] == [added_gen, removed_gen]
        assert {e["pj"] for e in got_b} == {m.current_ctx().id}
    finally:
        for q in (a, b):
            if q in m._sse_subs:
                m._sse_subs.remove(q)
        for pid in [p for p, ctx in list(m.PROJECTS.items()) if str(ctx.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_probe_registered_stems_follow_the_table_after_a_rebuild(
    client, figs, tmp_path, monkeypatch
):
    """试运行在旧表下登记了 `group_A`；改指之后按新数据只捕获得到 `group_B`。这个脚本的会话按新表 build 之后
    （渲染里、`unknown_stem` 或成功都一样），注册表按这次 build 的真实产出重新登记，自动重渲染不再一直
    `unknown_stem`（Codex 评 #716 P1）。不多跑一次脚本；代次不对、没记过的不动。"""
    import types

    from tavotto import app as m
    from tavotto.engine import discover, registry

    m.open_project(str(figs))
    try:
        (figs / "fig.py").write_text("print(1)\n", encoding="utf-8")
        discover.register(figs, "fig.py", ["group_A"], entry="__main__")
        m.refresh_project(m.current_ctx(), reason="probe", allow_static_merge=False)
        inputremap.record_registration(figs, "fig.py")  # 在「空表」下登记的
        inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})

        def stems_on_disk():
            path = registry.existing_registry_path(figs)
            return json.loads(path.read_text(encoding="utf-8"))["scripts"]["fig.py"]["stems"]

        def worker(gen):
            return types.SimpleNamespace(
                script_name="fig.py",
                figures_dir=str(figs),
                entry="__main__",
                remap_generation=gen,
                last_build_descriptors=[{"stem": "group_B"}],
            )

        ctx = m.current_ctx()
        stale_gen = inputremap.generation(figs) - 1
        assert m._resync_registration(ctx, worker(stale_gen)) is False  # 按旧表 build 的：不动
        assert stems_on_disk() == ["group_A"]
        assert m._resync_registration(ctx, worker(inputremap.generation(figs))) is True
        assert stems_on_disk() == ["group_B"]
        assert not inputremap.registration_stale(figs, "fig.py")
        # 再来一次：已对上，不重复登记
        assert m._resync_registration(ctx, worker(inputremap.generation(figs))) is False
        # 没登记过的脚本不在这里替它登记（那是试运行 / 发现的事）
        (figs / "other.py").write_text("print(2)\n", encoding="utf-8")
        other = worker(inputremap.generation(figs))
        other.script_name = "other.py"
        assert m._resync_registration(ctx, other) is False
        assert "other.py" not in ctx.registry.all_scripts()
    finally:
        for pid in [p for p, c in list(m.PROJECTS.items()) if str(c.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_remap_resync_of_one_argv_variant_keeps_sibling_variant_stems(client, figs, tmp_path):
    """Codex 评 #812 P2：A、B 两份 argv 配置各登记了自己的图名；改指后重渲染 A，注册表只并入 A 的新图名，
    B 的留着；对完账的只是 A 这一份——B 渲染时仍会按它自己的真实产出对账一次。"""
    import types

    from tavotto import app as m
    from tavotto.engine import discover, execspec, registry

    m.open_project(str(figs))
    try:
        (figs / "fig.py").write_text("print(1)\n", encoding="utf-8")
        discover.register(figs, "fig.py", ["a_old"], entry="__main__", append=True)
        discover.register(figs, "fig.py", ["b_old"], entry="__main__", append=True)
        ctx = m.current_ctx()
        m.refresh_project(ctx, reason="probe", allow_static_merge=False)
        inputremap.record_registration(figs, "fig.py")
        inputremap.record_registration(figs, "fig.py", "rc_a")
        inputremap.record_registration(figs, "fig.py", "rc_b")
        inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})

        def stems_on_disk():
            path = registry.existing_registry_path(figs)
            return json.loads(path.read_text(encoding="utf-8"))["scripts"]["fig.py"]["stems"]

        def worker(config, stem):
            return types.SimpleNamespace(
                script_name="fig.py",
                figures_dir=str(figs),
                entry="__main__",
                remap_generation=inputremap.generation(figs),
                run=execspec.RunSelection(config, ("--k", config)),
                last_build_descriptors=[{"stem": stem}],
            )

        assert m._resync_registration(ctx, worker("rc_a", "a_new")) is True
        assert stems_on_disk() == ["a_new", "a_old", "b_old"]  # B 的图名还在
        assert not inputremap.registration_stale(figs, "fig.py", "rc_a")
        assert inputremap.registration_stale(figs, "fig.py", "rc_b")  # 只对了 A
        assert m._resync_registration(ctx, worker("rc_b", "b_new")) is True
        assert {"a_new", "b_new"} <= set(stems_on_disk())
        assert not inputremap.registration_stale(figs, "fig.py", "rc_b")
    finally:
        for pid in [p for p, c in list(m.PROJECTS.items()) if str(c.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_a_remap_that_yields_no_figures_removes_the_old_registration(client, figs, tmp_path):
    """改指之后按新数据一张图都没出（`no_figures_captured`）：这也是按新表跑出的权威结果——旧 stems 整条摘掉，
    素材库不再挂着必然失败的条目（Codex 评 #716 P2）。没跑完的 build 说明不了什么，不动；没改指的项目不受影响。"""
    import types

    from tavotto import app as m
    from tavotto.engine import discover, registry

    m.open_project(str(figs))
    try:
        (figs / "fig.py").write_text("print(1)\n", encoding="utf-8")
        discover.register(figs, "fig.py", ["group_A"], entry="__main__")
        ctx = m.current_ctx()
        m.refresh_project(ctx, reason="probe", allow_static_merge=False)
        inputremap.record_registration(figs, "fig.py")

        def scripts_on_disk():
            path = registry.existing_registry_path(figs)
            return json.loads(path.read_text(encoding="utf-8"))["scripts"]

        def worker(**kw):
            return types.SimpleNamespace(
                script_name="fig.py",
                figures_dir=str(figs),
                entry="__main__",
                remap_generation=inputremap.generation(figs),
                last_build_descriptors=[],
                built=True,
                build_failed=False,
                **kw,
            )

        # 表没变：一张没出也不动登记（不是改指引起的）
        assert m._resync_registration(ctx, worker()) is False
        assert "fig.py" in scripts_on_disk()
        inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})
        failed = worker()
        failed.build_failed = True
        assert m._resync_registration(ctx, failed) is False  # build 没跑完
        assert "fig.py" in scripts_on_disk()
        assert m._resync_registration(ctx, worker()) is True
        assert "fig.py" not in scripts_on_disk()
        assert "fig.py" not in m.current_ctx().registry.all_scripts()
        # 渲染入口看到的是换过的码：`no_figures_captured*` 同样触发重新登记
        assert m.engine_pool.NO_FIGURES_CODE in m._RESYNC_RENDER_CODES
        assert m.engine_pool.NO_FIGURES_SILENT_CODE in m._RESYNC_RENDER_CODES
    finally:
        for pid in [p for p, c in list(m.PROJECTS.items()) if str(c.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_a_probe_only_miss_stays_offered_when_a_broad_rule_resolves_it(tmp_path):
    """一条宽泛的改指规则碰巧让某条只被不查表的读取器（ovito `import_file`）问过的路径「解析得了」：它照样
    读不到——这一条仍要在载荷里，按「改指救不回」说（Codex 评 #716 P2）。真读取（open）与 Python 的探路
    （exists / getsize / listdir / glob 都查表，ADR 0106 修订 2026-11-09）被规则救回的照旧被压掉。"""
    root = tmp_path / "proj"
    root.mkdir()
    moved = tmp_path / "moved"
    _touch(moved / "data" / "values.txt")
    _touch(moved / "data" / "flag.txt")
    _touch(moved / "data" / "seen.txt")
    (root / "fig.py").write_text(
        "import os\nfrom ovito.io import import_file\n"
        'import_file("data/flag.txt")\n'
        'if not os.path.getsize("data/seen.txt"):\n'
        "    raise SystemExit(1)\n"
        'open("data/values.txt").read()\n',
        encoding="utf-8",
    )
    rules = [{"kind": P, "from": "", "to": str(moved)}]
    got = {o["path"]: o["via"] for o in inputremap.static_missing("fig.py", root, rules)}
    assert got == {"data/flag.txt": inputremap.VIA_PROBE}
    before = {o["path"] for o in inputremap.static_missing("fig.py", root, [])}
    assert before == {"data/flag.txt", "data/seen.txt", "data/values.txt"}


def test_a_legacy_registration_without_a_mark_reconciles_conservatively(
    client, figs, tmp_path, monkeypatch
):
    """升级前登记的脚本没有指纹标记（Codex 评 #716 P1）：项目里有任何改指规则，就不知道它是在哪张表下登记的，
    按过期处理——下一次 build 按真实产出重新登记一次；没有规则的维持原样（只可能是在「无表」下登记的）。"""
    import types

    from tavotto import app as m
    from tavotto.engine import discover, registry

    m.open_project(str(figs))
    try:
        (figs / "fig.py").write_text("print(1)\n", encoding="utf-8")
        discover.register(figs, "fig.py", ["group_A"], entry="__main__")
        ctx = m.current_ctx()
        m.refresh_project(ctx, reason="probe", allow_static_merge=False)
        assert inputremap.REGISTERED_KEY not in inputremap.config.project_settings(str(figs))

        def stems_on_disk():
            path = registry.existing_registry_path(figs)
            return json.loads(path.read_text(encoding="utf-8"))["scripts"]["fig.py"]["stems"]

        def worker():
            return types.SimpleNamespace(
                script_name="fig.py",
                figures_dir=str(figs),
                entry="__main__",
                remap_generation=inputremap.generation(figs),
                last_build_descriptors=[{"stem": "group_B"}],
            )

        # 无规则：没标记也不动
        assert not inputremap.registration_stale(figs, "fig.py")
        assert m._resync_registration(ctx, worker()) is False
        assert stems_on_disk() == ["group_A"]
        # 有规则、没标记：保守对账，按这次 build 重新登记并补上标记
        inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})
        assert inputremap.registration_stale(figs, "fig.py")
        assert m._resync_registration(ctx, worker()) is True
        assert stems_on_disk() == ["group_B"]
        assert not inputremap.registration_stale(figs, "fig.py")
        assert m._resync_registration(ctx, worker()) is False
    finally:
        for pid in [p for p, c in list(m.PROJECTS.items()) if str(c.path) == str(figs)]:
            m.close_project(pid, wait=True)


def test_a_remap_during_the_writeback_replace_loop_waits_for_the_commit(
    client, tmp_path, monkeypatch
):
    """写回在替换循环中途（第一个目标已换、第二个还没换）时，另一个窗口改了指认（Codex 评 #716 P1）：改指持项目锁，
    要等这次提交整个落完才能改表、换代——写回不会一半按旧表、一半在新表之后落地。barrier 把写回钉在替换中途。"""
    import threading

    import pymupdf

    from tavotto import app as m

    figs = tmp_path / "figs"
    figs.mkdir()
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "Fig1.pdf")
    doc.close()
    (figs / "Fig1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (figs / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {"fig1.py": {"entry": "main", "stems": ["Fig1"]}}}),
        encoding="utf-8",
    )
    (figs / "fig1.py").write_text("def main():\n    pass\n", encoding="utf-8")
    payload = {"pdf": (figs / "Fig1.pdf").read_bytes(), "png": (figs / "Fig1.png").read_bytes()}
    out = tmp_path / "_replay_out"
    out.mkdir()
    man = {"stem": "Fig1", "size_mm": [35.28, 17.64], "elements": []}
    publish_fixture(out, "Fig1", man)

    class FakeWorker:
        script_name, entry = "fig1.py", "main"
        figures_dir = str(figs)
        base = out_dir = out
        built = True
        script_sha1 = ""
        last_patch_hash = ""
        remap_generation = inputremap.generation(figs)

        def override(self, stem, patches, preview_dpi=None, inline_svg=False):
            return {"ok": True, "manifest": man, "warnings": []}

        def export(self, stem, patches, path, fmt="pdf", dpi=600):
            Path(path).write_bytes(payload[fmt])
            return {"ok": True, "path": path, "warnings": []}

        def shutdown(self):
            pass

    w = FakeWorker()
    monkeypatch.setattr(m.engine_pool, "get", lambda *a, **k: w)
    monkeypatch.setattr(m.engine_pool, "one_shot", lambda *a, **k: w)
    monkeypatch.setattr(m.engine_pool, "discard", lambda _w: None)
    monkeypatch.setattr(m, "_stop_remap_dependent_work", lambda root: None)

    mid_replace = threading.Barrier(2, timeout=10)
    release = threading.Event()
    real_replace = Path.replace
    order: list[str] = []

    def replace_then_pause(self, target):
        got = real_replace(self, target)
        if Path(target).stem != "Fig1":
            return got  # 配置 / 备份等别的原子写不算
        order.append(f"replaced {Path(target).name}")
        if Path(target).suffix == ".pdf":
            mid_replace.wait()  # 第一个目标已换：告诉主线程「此刻在替换循环中途」
            release.wait(10)
        return got

    monkeypatch.setattr(Path, "replace", replace_then_pause)
    m.open_project(str(figs))
    try:
        before = inputremap.generation(figs)
        result: dict = {}

        def write_back():
            with m.app.test_client() as c:
                result["resp"] = c.post(
                    "/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []}
                )

        def remap():
            inputremap.add_rule(figs, {"kind": P, "from": "", "to": str(tmp_path)})
            order.append("remapped")

        wb = threading.Thread(target=write_back)
        wb.start()
        mid_replace.wait()
        rm = threading.Thread(target=remap)
        rm.start()
        rm.join(0.5)
        # 改指在等：表没改、代次没动
        assert rm.is_alive(), "改指没有等在途的写回提交"
        assert inputremap.generation(figs) == before
        release.set()
        wb.join(10)
        rm.join(10)
        assert result["resp"].status_code == 200, result["resp"].get_json()
        assert order == ["replaced Fig1.pdf", "replaced Fig1.png", "remapped"]
        assert inputremap.generation(figs) == before + 1
    finally:
        release.set()
        for pid in [p for p, c in list(m.PROJECTS.items()) if str(c.path) == str(figs)]:
            m.close_project(pid, wait=True)


def _export_job(tmp_path):
    from tavotto.engine import exportjob

    return exportjob.prepare(
        {
            "scope": "canvas",
            "filename": "F",
            "formats": ["pdf"],
            "overwrite": "replace",
            "canvas": {"page_w_mm": 10, "page_h_mm": 10, "objects": []},
        },
        tmp_path / "out",
    )


def test_an_export_is_not_published_when_the_table_changed_after_it_started(tmp_path):
    """导出作业开始时记下代次，一路带到发布那一步（Codex 评 #716 P1）：渲染途中改了指认，提交守卫在锁里再核一次，
    对不上就一个文件都不发布、报 `input_remap_changed`（可重试）；没改的照常发布。"""
    from tavotto import app as m
    from tavotto.engine import exportjob

    root = tmp_path / "proj"
    root.mkdir()

    def produce_while(change):
        def produce(j, tmp_dir):
            p = tmp_dir / "F.pdf"
            p.write_bytes(b"%PDF-1.4\n")
            if change:
                inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
            return [exportjob.Produced(format="pdf", tmp_path=p, vector=True)]

        return produce

    job = _export_job(tmp_path)
    payload = exportjob.run(
        job,
        produce_while(True),
        classify_error=m._classify_export_error,
        commit_guard=m._export_commit_guard(root),
    )
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == inputremap.ERROR_CHANGED
    assert not (tmp_path / "out" / "F.pdf").exists()
    assert not list((tmp_path / "out").glob(exportjob.TMP_PREFIX + "*"))

    job = _export_job(tmp_path)
    payload = exportjob.run(
        job,
        produce_while(False),
        classify_error=m._classify_export_error,
        commit_guard=m._export_commit_guard(root),
    )
    assert payload["status"] == "done", payload
    assert (tmp_path / "out" / "F.pdf").exists()


def test_a_remap_during_export_publishing_waits_for_the_publish(tmp_path, monkeypatch):
    """发布循环中途改指：改指的项目锁等发布落完，发布出去的每个文件都属于同一代（barrier 把作业钉在发布中途）。"""
    import threading

    from tavotto import app as m
    from tavotto.engine import atomicio, exportjob

    root = tmp_path / "proj"
    root.mkdir()
    mid_publish = threading.Barrier(2, timeout=10)
    release = threading.Event()
    real_publish = atomicio.publish_file

    def publish_then_pause(src, dest):
        got = real_publish(src, dest)
        mid_publish.wait()
        release.wait(10)
        return got

    monkeypatch.setattr(exportjob.atomicio, "publish_file", publish_then_pause)

    def produce(j, tmp_dir):
        p = tmp_dir / "F.pdf"
        p.write_bytes(b"%PDF-1.4\n")
        return [exportjob.Produced(format="pdf", tmp_path=p, vector=True)]

    job = _export_job(tmp_path)
    before = inputremap.generation(root)
    result: dict = {}
    t = threading.Thread(
        target=lambda: result.setdefault(
            "payload",
            exportjob.run(
                job,
                produce,
                classify_error=m._classify_export_error,
                commit_guard=m._export_commit_guard(root),
            ),
        )
    )
    t.start()
    try:
        mid_publish.wait()
        rm = threading.Thread(
            target=inputremap.add_rule, args=(root, {"kind": P, "from": "", "to": str(tmp_path)})
        )
        rm.start()
        rm.join(0.5)
        assert rm.is_alive(), "改指没有等在途的导出发布"
        assert inputremap.generation(root) == before
    finally:
        release.set()
    t.join(10)
    rm.join(10)
    assert result["payload"]["status"] == "done"
    assert inputremap.generation(root) == before + 1


def test_two_concurrent_re_registrations_keep_both_updates(tmp_path, monkeypatch):
    """两个脚本同时重新登记（Codex 评 #716 P1）：注册表整段读改写在项目锁里，后写的不整值覆盖先写的。
    读完文件之后停一下，让另一个线程也读到同一份——没有锁时后写的一方吞掉前一方的 stems。"""
    import threading

    from tavotto.engine import discover, registry

    root = tmp_path / "proj"
    root.mkdir()
    discover.register(root, "a.py", ["a_old"], entry="__main__")
    discover.register(root, "b.py", ["b_old"], entry="__main__")
    real_write = discover.write_config
    both_read = threading.Barrier(2, timeout=0.5)

    def slow_write(figures_dir, cfg):
        try:
            both_read.wait()  # 有锁时另一个线程进不来，等不到：超时后照常写
        except threading.BrokenBarrierError:
            pass
        return real_write(figures_dir, cfg)

    monkeypatch.setattr(discover, "write_config", slow_write)
    threads = [
        threading.Thread(
            target=discover.register, args=(root, name, [stem]), kwargs={"entry": "__main__"}
        )
        for name, stem in (("a.py", "a_new"), ("b.py", "b_new"))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    path = registry.existing_registry_path(root)
    scripts = json.loads(path.read_text(encoding="utf-8"))["scripts"]
    assert scripts["a.py"]["stems"] == ["a_new"]
    assert scripts["b.py"]["stems"] == ["b_new"]


def test_state_reads_the_table_and_its_generation_together(tmp_path, monkeypatch):
    """设置页读改指表时另一个窗口正在改（Codex 评 #716 P2）：表与代次在同一次持锁里取——读到的永远是配套的
    一对，不会是「旧表 + 新代次」（前端记下新代次之后会把随后的事件当已见，列表就一直是旧的）。"""
    import threading

    root = tmp_path / "proj"
    root.mkdir()
    before = inputremap.generation(root)
    real_entries = inputremap._entries
    in_state = threading.Event()
    proceed = threading.Event()
    state_thread: dict = {}

    def slow_entries(r):
        out = real_entries(r)
        if threading.get_ident() == state_thread.get("id"):
            in_state.set()
            proceed.wait(0.5)  # 有锁时改指进不来；没锁时它此刻改表、换代
        return out

    monkeypatch.setattr(inputremap, "_entries", slow_entries)
    got: dict = {}

    def read_state():
        state_thread["id"] = threading.get_ident()
        got["state"] = inputremap.state(root)

    t = threading.Thread(target=read_state)
    t.start()
    assert in_state.wait(5)
    w = threading.Thread(
        target=inputremap.add_rule, args=(root, {"kind": P, "from": "", "to": str(tmp_path)})
    )
    w.start()
    w.join(0.3)
    proceed.set()
    t.join(10)
    w.join(10)
    st = got["state"]
    assert (st["rules"], st["generation"]) == ([], before), "读到的表与代次不是同一刻的"
    assert inputremap.generation(root) == before + 1


def test_the_project_mutex_is_reentrant_on_one_thread(tmp_path):
    """同一线程落地里再落地、落地里改表（登记 → 记标记、物化 → 取状态）不自锁。"""
    root = tmp_path / "proj"
    root.mkdir()
    with inputremap.landing(root):
        with inputremap.landing(root):
            inputremap.add_rule(root, {"kind": P, "from": "", "to": str(tmp_path)})
        assert inputremap.state(root)["rules"]


def test_canonically_equal_sources_replace_each_other(tmp_path):
    """`data` / `./data` / `data/`、反斜杠写法是同一处：新指认的那条替换旧的，不被旧的遮住（Codex 评 #716 P2）。"""
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    (tmp_path / "three").mkdir()
    inputremap.add_rule(root, {"kind": P, "from": "data", "to": str(tmp_path / "one")})
    inputremap.add_rule(root, {"kind": P, "from": "./data", "to": str(tmp_path / "two")})
    assert inputremap.rules_for(root) == [
        {"kind": P, "from": "./data", "to": str(tmp_path / "two")}
    ]
    assert (
        figcapture.remap_target(inputremap.rules_for(root), "data/x.csv")
        == str(tmp_path / "two").replace("\\", "/") + "/x.csv"
    )
    inputremap.add_rule(root, {"kind": P, "from": "C:\\Users\\a", "to": str(tmp_path / "one")})
    inputremap.add_rule(root, {"kind": P, "from": "c:/Users/a/", "to": str(tmp_path / "three")})
    froms = [r["from"] for r in inputremap.rules_for(root)]
    assert froms == ["./data", "c:/Users/a/"]
    inputremap.remove_rule(root, P, "data/")  # 删也按同一处认
    assert [r["from"] for r in inputremap.rules_for(root)] == ["c:/Users/a/"]


@pytest.mark.no_project_copy
def test_all_three_spawn_paths_take_the_rules_from_one_place(monkeypatch, tmp_path):
    box = {}

    class _Rec:
        def __init__(self, argv, **kw):
            box.setdefault("argv", []).append(argv)
            self.pid = 1

        # 只记录启动参数，模拟已退出的进程。收尾仍需 wait 并关日志。
        def poll(self):
            return 0

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(engine_pool.subprocess, "Popen", _Rec)
    monkeypatch.setattr(
        engine_pool, "select_worker_python", lambda: ("/usr/bin/python3", engine_pool.SOURCE_SYSTEM)
    )
    rule = {"kind": P, "from": "", "to": str(tmp_path / "data")}
    inputremap.add_rule(tmp_path, rule)
    try:
        w = engine_pool.EngineWorker("fig.py", str(tmp_path), "draw")
        assert w.shutdown() and w._log.closed
        assert w.spec.input_remap == (rule,)
        assert "--input-remap" in box["argv"][-1]
        spec = engine_pool._spawn_spec(
            "fig.py",
            str(tmp_path),
            "draw",
            w.out_dir,
            w.sandbox,
            w.log_path,
            "/usr/bin/python3",
            engine_pool.SOURCE_SYSTEM,
        )
        assert spec["argv"] == box["argv"][-1]
        shot = engine_pool.one_shot("fig.py", str(tmp_path), "draw")
        try:
            assert shot.spec.input_remap == (rule,)
        finally:
            engine_pool.discard(shot)
        assert not shot.base.exists()
    finally:
        inputremap.remove_rule(tmp_path, P, "")


# --------------------------------------------------------------- 试运行（素材库「运行并发现图」）
@needs_worker
def test_the_probe_entry_carries_the_same_offer(figs, tmp_path):
    from tavotto.engine import probe as engine_probe

    (figs / "fig.py").write_text(SCRIPT_REL, encoding="utf-8")
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    result = engine_probe.probe(figs, "fig.py")
    err = result["error"]
    assert err["code"] == engine_probe.ERROR_MISSING_INPUT
    assert err["missing_input"]["requested"] == "data/values.txt"
    assert "FileNotFoundError" in err["params"]["error"]

    chosen = _touch(tmp_path / "moved" / "data" / "values.txt", "truth-9")
    inputremap.add_rule(
        figs, inputremap.derive("data/values.txt", str(chosen), chosen_is_dir=False)
    )
    engine_pool.shutdown_all(str(figs), wait=True)
    result = engine_probe.probe(figs, "fig.py")
    assert result["error"] is None and result["stems"] == ["values"]


@needs_worker
def test_the_probe_no_figure_path_carries_the_static_list(figs):
    from tavotto.engine import probe as engine_probe

    (figs / "fig.py").write_text(
        'import os\nif os.path.exists("data/values.txt"):\n'
        "    import matplotlib.pyplot as plt\n    plt.plot([1])\n",
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    err = engine_probe.probe(figs, "fig.py")["error"]
    assert err["code"] == engine_probe.ERROR_NO_FIGURE
    assert [o["path"] for o in err["missing_input"]["others"]] == ["data/values.txt"]
