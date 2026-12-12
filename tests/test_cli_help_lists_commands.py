"""`tavotto --help` 要列出面向用户的全部子命令，并把内部子命令藏起来（QA 1.0 P2-20）。"""

from __future__ import annotations

import sys

import pytest

from tavotto import __version__, app
from tavotto.engine import cli as engine_cli
from tavotto.engine.brand import PRODUCT_NAME


def _help_text(monkeypatch, capsys) -> str:
    monkeypatch.setattr(sys, "argv", ["tavotto", "--help"])
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 0
    return capsys.readouterr().out


def test_every_command_is_classified_exactly_once():
    # 新增子命令必须在 USER_COMMANDS 或 INTERNAL_COMMANDS 里登记，否则 --help 会悄悄漏掉
    assert set(engine_cli.COMMANDS) == set(engine_cli.USER_COMMANDS) | set(
        engine_cli.INTERNAL_COMMANDS
    )
    assert not set(engine_cli.USER_COMMANDS) & set(engine_cli.INTERNAL_COMMANDS)
    assert len(engine_cli.COMMANDS) == len(set(engine_cli.COMMANDS))


def test_help_lists_user_commands_and_hides_internal(monkeypatch, capsys):
    out = _help_text(monkeypatch, capsys)
    for name in engine_cli.USER_COMMANDS:
        assert f"tavotto {name}" in out, name
    for name in engine_cli.INTERNAL_COMMANDS:
        assert name not in out, name


def test_help_documents_port_and_no_browser_and_not_dev_runner(monkeypatch, capsys):
    out = _help_text(monkeypatch, capsys)
    assert "local server port" in out
    assert "do not open a browser" in out
    assert "run.sh" not in out


def test_help_hides_dev_and_internal_flags_and_uses_tavotto_prog(monkeypatch, capsys):
    out = _help_text(monkeypatch, capsys)
    for hidden in ("insecure", "desktop-sidecar", "__main__", "--open-stem", "--open-pick"):
        assert hidden not in out, hidden
    assert out.startswith("usage: tavotto ")
    assert "扫描 figures" not in out


def test_hidden_flags_still_parse(monkeypatch):
    # 只隐藏帮助，不改行为：被隐藏的参数仍然被接受（`--insecure-no-auth` 在发行版被拒是另一条看护）
    monkeypatch.setattr(sys, "argv", ["tavotto", "--desktop-sidecar", "--bogus"])
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 2  # 死在 --bogus 上（unrecognized），而不是 --desktop-sidecar


def test_version_flag_prints_product_and_version(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["tavotto", "--version"])
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out.strip()
    assert out == f"{PRODUCT_NAME} {__version__}"
