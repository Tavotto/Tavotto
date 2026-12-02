"""题库条目的可选 `platforms`：当前平台不在里面的题，run / probe 跳过且不记结果。"""

from __future__ import annotations

import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "fix_compat"
sys.path.insert(0, str(EVAL))

import harness  # noqa: E402


def test_no_platforms_key_means_every_platform():
    assert harness.platform_ok({"id": "x"})
    assert harness.platform_ok({"platforms": []})


def test_platform_names_follow_sys_platform(monkeypatch):
    for plat, name in (("win32", "windows"), ("darwin", "macos"), ("linux", "linux")):
        monkeypatch.setattr(sys, "platform", plat)
        assert harness.current_platform() == name


def test_items_for_other_platforms_are_skipped_and_reported(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    corpus = {
        "any": {},
        "win": {"platforms": ["windows"]},
        "mac": {"platforms": ["macos"]},
        "both": {"platforms": ["macos", "windows"]},
    }
    assert harness.skip_unsupported(corpus, list(corpus)) == ["any", "win", "both"]
    out = capsys.readouterr().out
    assert "mac SKIP" in out and "win SKIP" not in out
    monkeypatch.setattr(sys, "platform", "darwin")
    assert harness.skip_unsupported(corpus, ["win", "mac"]) == ["mac"]


def test_run_records_nothing_for_a_skipped_item(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(harness, "RESULTS", tmp_path)
    monkeypatch.setattr(
        harness, "load_corpus", lambda: {"w": {"family": "f", "platforms": ["windows"]}}
    )
    monkeypatch.setattr(
        harness, "one_run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run"))
    )

    class Args:
        cond, only, reps, timeout = "baseline", None, 1, 10

    harness.cmd_run(Args())
    assert "w SKIP" in capsys.readouterr().out
    assert not list(tmp_path.glob("*.jsonl"))


#: 有意只在部分平台跑的题（理由写在这里；新加平台限制必须登记，防止题悄悄在某个平台上被跳过）
PLATFORM_LIMITED = {
    # 项目 bin/ 里的无扩展名可执行脚本：Windows 的 CreateProcess 不认无扩展名命令、也没有可执行位
    "external-cmd-in-project-bin": ["macos", "linux"],
}


def test_only_registered_corpus_items_carry_a_platform_limit():
    """与当前平台无关地判（#2500 的旧写法用 platform_ok，只在 Windows 上才看得出 #2508 的新题被跳过）。"""
    limited = {
        pid: item["platforms"]
        for pid, item in harness.load_corpus().items()
        if item.get("platforms")
    }
    assert limited == PLATFORM_LIMITED
    for plats in limited.values():
        assert plats and set(plats) <= {"windows", "macos", "linux"}


def test_scrub_hides_windows_lab_paths():
    s = harness.scrub(r'{"p": "C:\\TavottoLab\\runs\\x\\work", "q": "C:/Users/tavotto-lab/a"}')
    assert "TavottoLab" not in s and "tavotto-lab" not in s
