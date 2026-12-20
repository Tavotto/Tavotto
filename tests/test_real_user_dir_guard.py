"""测试进程不许碰真实的用户配置 / 数据目录（#2869）。

起因：正式版「最近项目」里满是 pytest / tmp 目录。测试隔离原本全靠 `tests/conftest.py` 在 collection 前钉
`TAVOTTO_CONFIG_DIR`；测试文件被拷到仓库外跑（没有 conftest）、只设了 `TAVOTTO_DATA_DIR`（macOS 上配置目录不跟着它走）
的用例或子进程，就把项目写进了开发机真实的 `~/Library/Application Support/Tavotto/config.json`。
守卫在产品的 `engine/config.py` 里、跟着 pytest 进程走：没有环境变量覆盖、又落在系统临时目录之外的默认目录，直接 `RealUserDirInTest`。

判据的主语：**pytest 进程**里、**每一次解析默认目录**；不是「某个 conftest 有没有加载」。
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tavotto.engine import config

ROOT = Path(__file__).resolve().parents[1]


def _fake_user_env(monkeypatch, home: Path) -> None:
    """把「用户家目录」指到一个**不在系统临时目录下**的假路径（只解析，不创建、不写）。"""
    for name in ("TAVOTTO_CONFIG_DIR", "TAVOTTO_DATA_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))


def _not_under_temp() -> Path:
    # 仓库所在盘符下的一个假用户目录：不在任何临时根里，也不会被创建
    return Path(os.path.abspath(ROOT.anchor or "/")) / "tavotto-fake-real-user"


def test_default_dirs_outside_temp_are_refused_in_a_test_process(monkeypatch):
    _fake_user_env(monkeypatch, _not_under_temp())
    with pytest.raises(config.RealUserDirInTest, match="TAVOTTO_CONFIG_DIR"):
        config.config_dir()
    with pytest.raises(config.RealUserDirInTest, match="TAVOTTO_DATA_DIR"):
        config.data_dir()
    with pytest.raises(config.RealUserDirInTest):
        config.touch_recent(str(ROOT))  # 真实写入口：到不了磁盘


def test_default_dirs_under_a_temp_home_are_fine(monkeypatch, tmp_path):
    """用例把 HOME 等改到临时目录再走默认分支是合法的（默认路径公式的用例就这么测）。"""
    _fake_user_env(monkeypatch, tmp_path / "home")
    assert tmp_path in config.config_dir().parents
    assert tmp_path in config.data_dir().parents


def test_env_override_is_never_refused(monkeypatch, tmp_path):
    _fake_user_env(monkeypatch, _not_under_temp())
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "d"))
    assert config.config_dir() == tmp_path / "c"
    assert config.data_dir() == tmp_path / "d"


INNER = textwrap.dedent(
    """
    from pathlib import Path
    from tavotto.engine import config


    def test_inner_touch_recent(tmp_path):
        project = tmp_path / "project"
        project.mkdir()
        config.touch_recent(str(project))
    """
)


def test_a_test_run_without_conftest_cannot_write_the_real_recent_list(tmp_path):
    """复现 #2869 的形状：测试文件在仓库外（没有 conftest）、环境里没有任何 TAVOTTO_*，只有一个「真实家目录」。

    「真实家目录」= `tmp_path/home`，而系统临时根被指到 `tmp_path/sys-tmp`——于是它在守卫眼里不是临时目录，
    守卫失效时写入也只落在 `tmp_path/home` 里，不会碰这台机器真正的用户目录。
    """
    home = tmp_path / "home"
    sys_tmp = tmp_path / "sys-tmp"
    home.mkdir()
    sys_tmp.mkdir()
    suite = tmp_path / "outside" / "test_inner.py"
    suite.parent.mkdir()
    suite.write_text(INNER, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TAVOTTO_", "XDG_", "PYTEST_"))}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        APPDATA=str(home / "AppData" / "Roaming"),
        LOCALAPPDATA=str(home / "AppData" / "Local"),
        TMPDIR=str(sys_tmp),
        TMP=str(sys_tmp),
        TEMP=str(sys_tmp),
        PYTHONPATH=str(ROOT / "src"),
        TAVOTTO_NO_TELEMETRY="1",
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "--noconftest",
            "-q",
            f"--basetemp={sys_tmp / 'bt'}",
            "--rootdir",
            str(suite.parent),
            str(suite),
        ],
        cwd=suite.parent,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert "RealUserDirInTest" in out, out
    leaked = [p for p in home.rglob("config.json")]
    assert leaked == [], leaked
