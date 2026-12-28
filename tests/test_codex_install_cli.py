"""`tavotto codex install / doctor / uninstall`（ADR 0012）。

判据分两层：

* **确定性那层**用一个假 `codex`（临时目录里的一个小脚本，行为由环境变量驱动）。
  幂等、错误码、JSON 形状都在这一层钉死——它们不该依赖这台机器上装没装 Codex，
  更不该依赖网络。
* **真 CLI 那层**要网络与真实 marketplace，按 ADR 的口径留成显式 opt-in
  （`TAVOTTO_CODEX_REAL_SMOKE=1`），默认 skip。从没跑过的门禁不会保持正确，
  但把网络写进快线只会让它天天红。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

#: 假 codex：`plugin list` / `marketplace list` 的输出由 STATE 文件决定，
#: `add` / `remove` 改写它。这样「装过没有」是**可观察的真状态**，不是打桩。
FAKE_CODEX = """\
import json, os, sys
state = os.environ["FAKE_CODEX_STATE"]
def load():
    try:
        return json.load(open(state))
    except Exception:
        return {"marketplace": False, "plugin": False}
def save(d):
    json.dump(d, open(state, "w"))
def log(argv):
    with open(os.environ["FAKE_CODEX_LOG"], "a") as f:
        f.write(" ".join(argv) + "\\n")

argv = sys.argv[1:]
log(argv)
d = load()
want_json = "--json" in argv
argv = [a for a in argv if a != "--json"]
if os.environ.get("FAKE_CODEX_FAIL") == " ".join(argv[:3]):
    print("boom", file=sys.stderr); sys.exit(3)
if want_json and os.environ.get("FAKE_CODEX_TEXT_ONLY"):
    # 老客户端：不认识 --json
    print("error: unexpected argument '--json'", file=sys.stderr); sys.exit(2)
mk_root = os.environ.get("FAKE_CODEX_MK_ROOT", "/home/u/.codex/.tmp/marketplaces/tavotto")
plugin_path = os.environ.get("FAKE_CODEX_PLUGIN_PATH") or (
    "https://github.com/Tavotto/Tavotto.git, path `codex-plugin`, ref `plugin-stable`")
version = os.environ.get("FAKE_CODEX_VERSION", "0.12.0")
listed = d["marketplace"] and not os.environ.get("FAKE_CODEX_ENTRY_ABSENT")
entry = {
    "pluginId": "tavotto@tavotto", "name": "tavotto", "marketplaceName": "tavotto",
    "version": version or None, "installed": bool(d["plugin"]), "enabled": bool(d["plugin"]),
    "source": {"source": "git-subdir", "url": "https://github.com/Tavotto/Tavotto.git",
               "path": "./codex-plugin", "ref": "plugin-stable"},
    "marketplaceSource": {"sourceType": "git", "source": "https://github.com/Tavotto/Tavotto.git"},
}
if argv[:3] == ["plugin", "marketplace", "list"]:
    if want_json:
        # 真 CLI 0.151 的形状：pretty-printed 多行 JSON
        mks = [{"name": "personal", "root": "/home/u/tavotto-notes",
                "marketplaceSource": {"sourceType": "local", "source": "/home/u/tavotto-notes"}}]
        if d["marketplace"]:
            mks.append({"name": "tavotto", "root": mk_root,
                        "marketplaceSource": {"sourceType": "git",
                                              "source": "https://github.com/Tavotto/Tavotto.git"}})
        print(json.dumps({"marketplaces": mks}, indent=2))
    else:
        # 真 CLI 的形状：MARKETPLACE / ROOT 两列。ROOT 里带 tavotto 是常事
        # （用户目录、缓存路径），子串判据会在这里翻车
        print("MARKETPLACE  ROOT")
        print("personal     /home/u/tavotto-notes")
        if d["marketplace"]:
            print("tavotto      " + mk_root)
elif argv[:3] == ["plugin", "marketplace", "add"]:
    d["marketplace"] = True; save(d); print("added")
elif argv[:3] == ["plugin", "marketplace", "remove"]:
    if "/" in argv[3]:
        print("invalid marketplace name: " + argv[3], file=sys.stderr); sys.exit(2)
    d["marketplace"] = False; save(d); print("removed")
elif argv[:2] == ["plugin", "list"]:
    # **marketplace 加好之后插件照样会被列出来**，只是 STATUS 是 not installed
    if want_json:
        out = {"installed": [], "available": []}
        if listed:
            out["installed" if d["plugin"] else "available"].append(entry)
        print(json.dumps(out, indent=2))
    else:
        print("Marketplace `tavotto`")
        print(mk_root + "/.agents/plugins/marketplace.json")
        print("")
        print("PLUGIN           STATUS              VERSION  PATH")
        if listed:
            st = "installed, enabled" if d["plugin"] else "not installed  "
            print("tavotto@tavotto  " + st + "  " + (version or "-").ljust(7) + "  " + plugin_path)
elif argv[:2] == ["plugin", "add"]:
    d["plugin"] = True; save(d); print("added")
elif argv[:2] == ["plugin", "remove"]:
    d["plugin"] = False; save(d); print("removed")
else:
    print("unknown: " + " ".join(argv), file=sys.stderr); sys.exit(2)
"""


def _shim(bindir: Path, name: str, body_posix: str, body_nt: str) -> Path:
    """在 `bindir` 里放一个**真能执行**的小程序（POSIX 一个 sh 脚本，Windows 一个 .cmd）。

    这些用例判的是「跑起来会怎样」，所以不能用 `monkeypatch` 把 `shutil.which`
    打成想要的答案——那样量的还是「PATH 里有没有」，正是 issue #172 里答错的那个问题。
    """
    bindir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        exe = bindir / f"{name}.cmd"
        exe.write_text("@echo off\r\n" + body_nt + "\r\n", encoding="utf-8")
    else:
        exe = bindir / name
        exe.write_text("#!/bin/sh\n" + body_posix + "\n", encoding="utf-8")
        exe.chmod(0o755)
    return exe


def _real_python_shim(bindir: Path, name: str) -> Path:
    """一个换了名字的真 Python。"""
    return _shim(bindir, name, f'exec "{sys.executable}" "$@"', f'"{sys.executable}" %*')


def _store_alias_shim(bindir: Path, name: str) -> Path:
    """商店别名那个形状：**命令存在**、零输出、退出码非零。

    模拟的是它可观测的行为（用户报告里的那三件事），不是别名机制本身——被测的
    判据只看这三件事。`exit 9009` 在 POSIX 上会被截成 8 位（49），无所谓：判据
    从不读那个数字，读了就成了挑平台的判据。
    """
    return _shim(bindir, name, "exit 9009", "exit /b 9009")


def _complete_fake_plugin(plugin_dir: Path) -> None:
    """把假插件补成「形状完整」：doctor 的画布步按 REQUIRED 逐条点名，少一个都红。

    画布用 pluginkit 的假单文件（有指纹戳、有 root、过体量下限）；其余文件只要在。
    """
    from tests.support import pluginkit

    pluginkit.write_fake_widget(plugin_dir / "mcp" / "widget" / "canvas.html")
    for rel in (
        "mcp/tavotto_mcp/server.py",
        "mcp/tavotto_mcp/widget.py",
        "skills/tavotto-figure/SKILL.md",
        "skills/tavotto-figure/scripts/handoff.py",
        "assets/tavotto.svg",
    ):
        p = plugin_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_text("# placeholder\n", encoding="utf-8")


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    """一个假 codex + 一个假 CODEX_HOME（里面预置一份已装插件的落点）。"""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = tmp_path / "fake_codex.py"
    script.write_text(FAKE_CODEX, encoding="utf-8")
    if os.name == "nt":
        exe = bindir / "codex.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = bindir / "codex"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)

    codex_home = tmp_path / "codexhome"
    # 真 CLI 的缓存形状：plugins/cache/<marketplace>/<plugin>/<version>
    plugin_dir = codex_home / "plugins" / "cache" / "tavotto" / "tavotto" / "0.12.0"
    (plugin_dir / ".codex-plugin").mkdir(parents=True)
    (plugin_dir / ".codex-plugin" / "plugin.json").write_text(
        json.dumps({"name": "tavotto", "version": "0.12.0"}), encoding="utf-8"
    )
    (plugin_dir / "mcp").mkdir()
    # 假 server：--health 回一行 JSON，--provision 直接成功
    (plugin_dir / "mcp" / "server.py").write_text(
        'import sys\nprint(\'{"ok": true, "engine_version": "0.13.0"}\')\nsys.exit(0)\n',
        encoding="utf-8",
    )
    _complete_fake_plugin(plugin_dir)
    # marketplace 快照：插件条目已经是发行通道（git-subdir → plugin-stable）
    mk_root = tmp_path / "mk-snapshot"
    (mk_root / ".agents" / "plugins").mkdir(parents=True)
    (mk_root / ".agents" / "plugins" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "tavotto",
                "plugins": [
                    {
                        "name": "tavotto",
                        "source": {
                            "source": "git-subdir",
                            "url": "https://github.com/Tavotto/Tavotto.git",
                            "path": "./codex-plugin",
                            "ref": "plugin-stable",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("FAKE_CODEX_MK_ROOT", str(mk_root))
    # 已装副本的两份清单（严格同源对：command 必须一致）
    (plugin_dir / ".mcp.json").write_text(
        json.dumps(
            {"mcpServers": {"tavotto": {"command": "python3", "args": ["./mcp/server.py"]}}},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    agents = plugin_dir / "skills" / "tavotto-figure" / "agents"
    agents.mkdir(parents=True)
    (agents / "openai.yaml").write_text(
        "interface:\n"
        '  display_name: "Tavotto Figure"\n'
        "dependencies:\n"
        "  tools:\n"
        "    - type: mcp\n"
        "      value: tavotto\n"
        "      transport: stdio\n"
        "      command: python3\n"
        "policy:\n"
        "  allow_implicit_invocation: true\n",
        encoding="utf-8",
    )

    # PATH 上先摆一个**确定能跑**的 python3：`.mcp.json` 里钉的就是这个名字，
    # 不摆的话这些用例的结论取决于跑它的那台机器上 python3 是什么（Windows 上
    # 很可能就是商店别名）。要测「起不来」的用例自己再往前插一个。
    _real_python_shim(bindir, "python3")
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("FAKE_CODEX_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "calls.log"))
    return {"log": tmp_path / "calls.log", "home": codex_home, "plugin": plugin_dir}


def _run(argv: list[str], env_extra: dict | None = None) -> tuple[int, str, str]:
    env = {**os.environ, "PYTHONPATH": str(SRC), **(env_extra or {})}
    p = subprocess.run(
        [sys.executable, "-m", "tavotto.cli_entry", *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
    )
    return p.returncode, p.stdout, p.stderr


# --------------------------- 单一权威 ---------------------------
def test_readme_and_cli_use_the_same_command():
    """README 首用章节里的两条命令必须由 `brand.py` 的常量拼得出来。

    两处手写就会漂，而漂了之后的症状是「照文档做装不上」——用户没法自己发现
    是哪一边错。这条看的是**字面量同源**，不是「差不多」。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import brand

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in readme.splitlines()]

    # **整行相等，不是「包含」。** 子串匹配是一道空门禁：把 sparse 路径从两个
    # 删成一个，拼出来的短命令仍然是 README 那行的子串，判据照样绿（本用例第一版
    # 就是这么写的，变异当场抓住）。
    expected_market = " ".join(
        [
            "codex plugin marketplace add",
            brand.CODEX_MARKETPLACE,
            *[f"--sparse {p}" for p in brand.CODEX_SPARSE_PATHS],
        ]
    )
    market_lines = [ln for ln in lines if ln.startswith("codex plugin marketplace add")]
    assert market_lines, "README 首用章节里没有 marketplace add 那行了"
    assert market_lines == [expected_market], (
        f"README 与 brand.py 漂开了：\nREADME  {market_lines}\nbrand   [{expected_market}]"
    )

    expected_add = f"codex plugin add {brand.CODEX_PLUGIN_REF}"
    add_lines = [ln for ln in lines if ln.startswith("codex plugin add")]
    assert add_lines == [expected_add], (
        f"README 与 brand.py 漂开了：\nREADME  {add_lines}\nbrand   [{expected_add}]"
    )


def test_marketplace_name_matches_the_manifest():
    """`marketplace remove` 收的是**配置后的名字**，不是 `owner/repo`。

    给它源会被直接拒（`/` 不是合法名），症状是「插件删掉了、marketplace 永远留着」。
    名字的唯一出处是 `.agents/plugins/marketplace.json` 的 `name`。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import brand

    manifest = json.loads(
        (ROOT / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8")
    )
    assert brand.CODEX_MARKETPLACE_NAME == manifest["name"]
    assert "/" not in brand.CODEX_MARKETPLACE_NAME
    assert brand.CODEX_PLUGIN_REF == f"{manifest['plugins'][0]['name']}@{manifest['name']}"


def test_a_listed_but_uninstalled_plugin_is_not_mistaken_for_installed(fake_codex):
    """marketplace 加好、插件还没装时 `plugin list` **照样列出它**（STATUS 是 not
    installed）。拿「输出里有没有 tavotto」当判据，全新安装会被判成已装而跳过
    `plugin add`——主流程反而走不通（Codex 在 PR #169 上指出，真 CLI 复核属实）。"""
    # 先只把 marketplace 加上，插件仍未装
    rc, out, _ = _run(["codex", "doctor", "--json"])
    assert rc == 1
    assert json.loads(out.strip().splitlines()[-1])["error_code"] == "marketplace_add_failed"

    rc, out, err = _run(["codex", "install", "--json"])
    assert rc == 0, err
    steps = {s["step"]: s for s in json.loads(out.strip().splitlines()[-1])["steps"]}
    assert steps["plugin"]["skipped"] is False, "全新安装被判成「已装」，plugin add 被跳过了"
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert "plugin add" in calls


def test_uninstall_passes_the_configured_name_not_the_source(fake_codex):
    """假 codex 照真 CLI 的行为拒绝带 `/` 的名字——传错就红。"""
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, out, err = _run(["codex", "uninstall", "--json"])
    assert rc == 0, out + err
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert "marketplace remove tavotto" in calls
    assert "marketplace remove Tavotto/Tavotto" not in calls


def test_frozen_cli_does_not_use_itself_as_the_interpreter(monkeypatch, tmp_path):
    """桌面版的 `tavotto-cli` 是 PyInstaller 冻结产物，**不能当解释器用**。

    把它当 python 使只会被 `packaging/entry.py` 当成 Tavotto 的命令行参数解析掉，
    插件脚本根本不会跑（Codex 在 PR #169 上指出）。

    退回 PATH 时**候选要跑过才算数**：`shutil.which("python3")` 在 Windows 上会
    对商店别名答「有」，而那玩意儿启动起来是零输出 + 9009（issue #172）。所以这里
    摆的是真程序，不是打过桩的 which。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    monkeypatch.delenv("TAVOTTO_MCP_PYTHON", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    bindir = tmp_path / "bin"
    _store_alias_shim(bindir, "python3")  # 存在，但起不来
    real = _real_python_shim(bindir, "python")
    monkeypatch.setenv("PATH", str(bindir))
    # Windows 上 `shutil.which` 回的是 PATHEXT 那一份的大写扩展名（`python.CMD`），
    # 路径比较必须走 normcase——否则这条判据在真 Windows 上红在大小写上。
    assert os.path.normcase(codexinstall.plugin_python()) == os.path.normcase(str(real)), (
        "把「PATH 里有」当成「能跑」了"
    )

    # PATH 上只剩那个起不来的：说清楚，别装作能跑
    real.unlink()
    assert codexinstall.plugin_python() is None
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert codexinstall.plugin_python() == sys.executable


# --------------------------- 分派与依赖 ---------------------------
def test_codex_subcommand_runs_without_flask_or_pymupdf(tmp_path):
    """三个子命令跑在**没装 Flask/PyMuPDF** 的解释器里也要能用。

    与 `test_subcommands_run_without_flask_or_pymupdf` 同一条纪律：装在用户机器上
    的 `tavotto-cli` 每次都要付冷启动，而它一个 HTTP 端点都用不上。
    """
    blocker = tmp_path / "blocker"
    blocker.mkdir()
    for name in ("flask", "fitz", "pymupdf"):
        (blocker / f"{name}.py").write_text(
            "raise ImportError('本用例故意挡住它')", encoding="utf-8"
        )
    rc, out, err = _run(["codex", "--help"], {"PYTHONPATH": f"{blocker}{os.pathsep}{SRC}"})
    assert rc == 0, err
    assert "install" in out and "doctor" in out and "uninstall" in out


# --------------------------- 失败也是一行 JSON ---------------------------
def test_missing_codex_cli_reports_a_stable_code_and_where_it_looked(capsys, monkeypatch):
    """进程内验，不用子进程：这台机器上 `/opt/homebrew/bin` 里就有真的 codex，
    而**那正是探测该找的地方**——靠清空 PATH 造不出「找不到」的现场，只会把
    「探测范围比 PATH 宽」这条正确行为误当成 bug。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    monkeypatch.setattr(codexinstall, "find_codex", lambda: (None, ["PATH", "/nowhere/bin"]))
    rc = codexinstall.cli(["doctor", "--json"])
    assert rc == 1
    data = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert data["ok"] is False
    assert data["error_code"] == "codex_cli_missing"
    # 「找不到」三个字帮不上忙：找过哪些位置要如实报出来
    assert "PATH" in data["error"] and "/nowhere/bin" in data["error"]
    assert data["steps"][0]["step"] == "codex_cli"
    # 也不该顺手代装
    assert "本命令不代装" in data["error"]


def test_find_codex_looks_beyond_path_and_says_where(monkeypatch, tmp_path):
    """PATH 里没有时还要找几个常见位置，并把找过的位置如实报出来。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    home = tmp_path / "home"
    (home / ".codex" / "bin").mkdir(parents=True)
    exe = home / ".codex" / "bin" / ("codex.cmd" if os.name == "nt" else "codex")
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setattr(codexinstall.shutil, "which", lambda _n: None)
    monkeypatch.setattr(codexinstall.Path, "home", staticmethod(lambda: home))

    found, searched = codexinstall.find_codex()
    assert found == str(exe)
    assert searched[0] == "PATH" and str(home / ".codex" / "bin") in searched


# --------------------------- install 的幂等 ---------------------------
def test_install_is_idempotent_and_the_second_run_says_so(fake_codex):
    first_rc, first_out, first_err = _run(["codex", "install", "--json"])
    assert first_rc == 0, first_err
    first = json.loads(first_out.strip().splitlines()[-1])
    by_step = {s["step"]: s for s in first["steps"]}
    assert by_step["marketplace"]["skipped"] is False
    assert by_step["plugin"]["skipped"] is False

    second_rc, second_out, second_err = _run(["codex", "install", "--json"])
    assert second_rc == 0, second_err
    second = json.loads(second_out.strip().splitlines()[-1])
    again = {s["step"]: s for s in second["steps"]}
    # **重跑必须看得出「什么都没做」**——只看 ok 的话，装了一遍和跳过一遍长得一样
    assert again["marketplace"]["skipped"] is True
    assert again["plugin"]["skipped"] is True

    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert calls.count("plugin add") == 1, "第二次又装了一遍：不幂等"
    assert calls.count("plugin marketplace add") == 1


def test_doctor_diagnoses_without_changing_anything(fake_codex):
    rc, out, err = _run(["codex", "doctor", "--json"])
    assert rc == 1, "什么都没装的时候 doctor 该报有问题"
    data = json.loads(out.strip().splitlines()[-1])
    assert data["error_code"] == "marketplace_add_failed"
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert "add" not in calls, "doctor 只诊断不改动，却调了 add"


def test_a_failing_step_stops_the_pipeline_and_names_itself(fake_codex):
    rc, out, err = _run(
        ["codex", "install", "--json"], {"FAKE_CODEX_FAIL": "plugin marketplace add"}
    )
    assert rc == 1
    data = json.loads(out.strip().splitlines()[-1])
    assert data["error_code"] == "marketplace_add_failed"
    # 失败之后不该继续往下走：后面的步骤压根不该出现
    assert [s["step"] for s in data["steps"]] == ["codex_cli", "marketplace"]


def test_uninstall_removes_both_and_does_not_touch_the_engine(fake_codex):
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, out, err = _run(["codex", "uninstall", "--json"])
    assert rc == 0, err
    data = json.loads(out.strip().splitlines()[-1])
    steps = {s["step"]: s for s in data["steps"]}
    assert steps["plugin"]["ok"] and steps["marketplace"]["ok"]
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert "plugin remove" in calls and "marketplace remove" in calls
    # 引擎不归它管：卸载不许碰
    assert "provision" not in calls
    assert "engine" not in steps

    # 再卸一次：两步都该是 skipped
    rc, out, _ = _run(["codex", "uninstall", "--json"])
    assert rc == 0
    again = {s["step"]: s for s in json.loads(out.strip().splitlines()[-1])["steps"]}
    assert again["plugin"]["skipped"] and again["marketplace"]["skipped"]


def test_success_only_tells_the_user_to_open_a_new_session(fake_codex):
    """收尾只说一句。**不试图在旧会话里验证工具**——那验不出来，
    而一句「已启用」会让用户以为当场就能用（首次使用体验的原始教训）。"""
    rc, out, err = _run(["codex", "install"])
    assert rc == 0, err
    assert "新开一个 Codex 会话" in out
    assert "已启用" not in out


# ------------------- 启动命令：能不能跑，不是 PATH 里有没有 -------------------
# issue #172：`.mcp.json` 里钉死的 `python3` 在 Windows 上往往是微软商店的
# App Execution Alias——命令**存在**、退出码 9009、Codex 里一个工具都没有（连降级
# server 都起不来，也就没人能说话）。Codex 的 `.mcp.json` 没有按平台分支的字段、
# 没有候选链、`command` 也不过 shell，所以只能在安装时把已装副本换成一条真能跑的。


def _break_the_mcp_command(plugin_dir: Path, tmp_path) -> Path:
    """把已装副本的启动命令换成一个**起不来的绝对路径**。

    早先这里是往 PATH 前面插一个叫 `python3` 的 shim。真 Windows 上那招不成立：
    `subprocess` 走 CreateProcess，PATH 搜索**只补 `.exe`**，看不见 `.cmd`——名字
    照样解析到机器上真的 `python3.exe`，判据于是绿在了错的理由上（#256 的
    windows-latest 腿）。给全路径就没这个问题（日志里 `codex.CMD` 就是这么跑起来的）。
    """
    broken = _store_alias_shim(tmp_path / "storebin", "python3")
    data = json.loads((plugin_dir / ".mcp.json").read_text(encoding="utf-8"))
    next(iter(data["mcpServers"].values()))["command"] = str(broken)
    (plugin_dir / ".mcp.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return broken


def _mcp_command(plugin_dir: Path) -> str:
    data = json.loads((plugin_dir / ".mcp.json").read_text(encoding="utf-8"))
    return next(iter(data["mcpServers"].values()))["command"]


def _yaml_command(plugin_dir: Path) -> str:
    text = (plugin_dir / "skills" / "tavotto-figure" / "agents" / "openai.yaml").read_text(
        encoding="utf-8"
    )
    line = [ln for ln in text.splitlines() if ln.strip().startswith("command:")]
    assert len(line) == 1, f"openai.yaml 里的 command 行不是一条：{line}"
    return line[0].split(":", 1)[1].strip()


def test_install_pins_a_runnable_interpreter_when_the_command_cannot_start_the_launcher(
    fake_codex, tmp_path
):
    """启动命令起不来（存在、零输出、非零码）时，安装要把它换掉。

    两侧一起换：`.mcp.json` 的 `command` 与 `openai.yaml` 的
    `dependencies.tools[].command` 是根 AGENTS.md 的严格同源对（stdio 依赖按
    command 做规范键匹配），只换一侧的话技能声明的依赖对不上插件自带的 server。
    """
    broken = _break_the_mcp_command(fake_codex["plugin"], tmp_path)
    assert _mcp_command(fake_codex["plugin"]) == str(broken)

    rc, out, err = _run(["codex", "install", "--json"])
    assert rc == 0, err
    step = {s["step"]: s for s in json.loads(out.strip().splitlines()[-1])["steps"]}["interpreter"]
    assert step["ok"] and step["skipped"] is False, step

    plugin = fake_codex["plugin"]
    assert _mcp_command(plugin) != str(broken), "起不来的命令还留在 .mcp.json 里"
    assert _mcp_command(plugin) == sys.executable
    assert _yaml_command(plugin) == sys.executable, "同源对只改了一侧"

    # 幂等：换过之后再跑一次，什么都不该做
    rc, out, err = _run(["codex", "install", "--json"])
    assert rc == 0, err
    again = {s["step"]: s for s in json.loads(out.strip().splitlines()[-1])["steps"]}["interpreter"]
    assert again["skipped"] is True, "已经能跑了还再钉一次"


def test_the_pinned_interpreter_comes_from_the_plugins_own_resolver(fake_codex, tmp_path):
    """挑哪个解释器由**插件的 resolver** 说了算，安装器不自己再挑一遍。

    `mcp/server.py` 的候选链（显式覆盖 → worker 环境 → 自管 runtime → 从 CLI
    反推 → PATH）是唯一权威；安装器抄第二份的话，两边会各修一次同一个格子。
    """
    plugin = fake_codex["plugin"]
    _break_the_mcp_command(plugin, tmp_path)
    resolved = _real_python_shim(tmp_path / "resolved", "python-resolved")
    (plugin / "mcp" / "server.py").write_text(
        "import json,sys\n"
        f"print(json.dumps({{'ok': True, 'python': {str(resolved)!r}}}))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )

    assert _run(["codex", "install", "--json"])[0] == 0
    assert _mcp_command(plugin) == str(resolved), "没用体检报出来的那个解释器"
    assert _yaml_command(plugin) == str(resolved)


def test_doctor_reports_the_unusable_command_without_writing_anything(fake_codex, tmp_path):
    """doctor 只诊断：报出「是解释器的问题」和下一步，一个字节都不改。"""
    assert _run(["codex", "install", "--json"])[0] == 0
    plugin = fake_codex["plugin"]
    assert _mcp_command(plugin) == "python3", "夹具里的 python3 本来是能跑的"
    _break_the_mcp_command(plugin, tmp_path)
    before = (plugin / ".mcp.json").read_bytes()
    before_yaml = (plugin / "skills" / "tavotto-figure" / "agents" / "openai.yaml").read_bytes()

    rc, out, err = _run(["codex", "doctor", "--json"])
    assert rc == 1, out
    data = json.loads(out.strip().splitlines()[-1])
    assert data["error_code"] == "interpreter_unusable"
    assert "9009" in data["error"], "没说清是解释器/别名的问题，用户看不出下一步"
    assert "tavotto codex install" in data["error"], "没给可执行的下一步"
    assert (plugin / ".mcp.json").read_bytes() == before, "doctor 改了 .mcp.json"
    assert (
        plugin / "skills" / "tavotto-figure" / "agents" / "openai.yaml"
    ).read_bytes() == before_yaml


def test_no_usable_interpreter_says_so_instead_of_pinning_something_broken(fake_codex, tmp_path):
    """一个能跑的都找不到时报稳定 code，**不许随便钉一个**。"""
    plugin = fake_codex["plugin"]
    broken = _break_the_mcp_command(plugin, tmp_path)
    # 插件副本坏了：谁来跑启动器都回不出体检 JSON
    (plugin / "mcp" / "server.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")

    rc, out, err = _run(["codex", "install", "--json"])
    assert rc == 1, out
    data = json.loads(out.strip().splitlines()[-1])
    assert data["error_code"] == "interpreter_unusable"
    assert _mcp_command(plugin) == str(broken), "没找到能跑的却还是改了 .mcp.json"


def test_a_launcher_that_only_degrades_still_counts_as_startable(tmp_path):
    """降级 server（退出码 3）**算起得来**：Codex 里它是有工具的。

    起不来才是绝症——那时候连「装了桌面版」这句话都没人说得出口。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    server = tmp_path / "server.py"
    server.write_text(
        'import sys\nprint(\'{"ok": false, "code": "desktop_only"}\')\nsys.exit(3)\n',
        encoding="utf-8",
    )
    ok, detail = codexinstall.launcher_starts(sys.executable, server)
    assert ok, detail

    # 零输出 + 非零退出码 = 起不来。**判据不读那个数字**：现场报的是 9009，
    # 但 POSIX 的退出码只有 8 位（`exit 9009` 到这儿是 49），按数字认会挑平台。
    silent = tmp_path / "silent.py"
    silent.write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
    ok, detail = codexinstall.launcher_starts(sys.executable, silent)
    assert not ok and "没有体检 JSON" in detail, detail


def test_a_launcher_that_prints_before_the_json_does_not_count_as_startable(tmp_path):
    """#266 真机：0.17.0 的双语启动器在 Windows 上让 cmd 把 shebang 回显进 stdout，后面照样
    跟着体检 JSON。Codex 把 stdout 当协议流，那一行就让握手失败、零工具——所以「最后一行是
    JSON」不够，stdout 里 JSON 之外一行都不许有；否则 `tavotto codex install` 会把那种
    启动器判成起得来、不去钉解释器，用户手里唯一的绕行办法也跟着失效。stderr 不算杂音。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    echoing = tmp_path / "echoing.py"
    echoing.write_text(
        "import sys\n"
        "print(r'C:\\Users\\me\\plugin>#!/bin/sh')\n"
        'print(\'{"ok": true, "mode": "engine"}\')\n',
        encoding="utf-8",
    )
    ok, detail = codexinstall.launcher_starts(sys.executable, str(echoing))
    assert not ok and "#!/bin/sh" in detail, detail

    # 空行、JSON 形状的调试输出同样在握手前多出一帧：stdout 必须恰好一行体检 JSON（Codex #720）
    for name, before in (("blank", "print()"), ("jsonlog", 'print(\'{"level": "debug"}\')')):
        noisy = tmp_path / f"{name}.py"
        noisy.write_text(f"{before}\nprint('{{\"ok\": true}}')\n", encoding="utf-8")
        ok, detail = codexinstall.launcher_starts(sys.executable, str(noisy))
        assert not ok and "之外还有输出" in detail, (name, detail)

    chatty_stderr = tmp_path / "stderr.py"
    chatty_stderr.write_text(
        "import sys\n"
        "print('tavotto-mcp: diagnostics go here', file=sys.stderr)\n"
        'print(\'{"ok": true, "mode": "engine"}\')\n',
        encoding="utf-8",
    )
    ok, detail = codexinstall.launcher_starts(sys.executable, str(chatty_stderr))
    assert ok, detail


def _plugin_with_two_manifests(tmp_path):
    plugin = tmp_path / "plug"
    (plugin / "skills" / "s" / "agents").mkdir(parents=True)
    (plugin / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"tavotto": {"command": "python3"}}}) + "\n", encoding="utf-8"
    )
    (plugin / "skills" / "s" / "agents" / "openai.yaml").write_text(
        "dependencies:\n  tools:\n    - type: mcp\n      command: python3\npolicy:\n  x: 1\n",
        encoding="utf-8",
    )
    return plugin


def test_pinning_survives_crlf_manifests(tmp_path):
    """行尾是 CRLF 时两份**都要**换上去，且行尾原样保留。

    这条是真机逼出来的：原实现用跨行正则 `^dependencies:\n…`（`re.M | re.S`），
    CRLF 下 `^dependencies:` 后面是 `\r` 不是 `\n`，**永不匹配**，于是 openai.yaml
    静默不改、连错都不报——`.mcp.json` 钉上了、同源对只剩一侧，正是 Codex 反复
    提示重装的那个状态。Git for Windows 默认 `core.autocrlf=true` + Codex 走
    sparse-checkout，用户机器上那份大概率就是 CRLF。

    判据故意**同时钉「换了」与「行尾没被改掉」**：只钉前者的话，把整份文件规范化成
    LF 也能过，而那会让下一次 git 比较整份文件都是脏的。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    plugin = tmp_path / "plug"
    (plugin / "skills" / "s" / "agents").mkdir(parents=True)
    (plugin / ".mcp.json").write_bytes(
        (json.dumps({"mcpServers": {"tavotto": {"command": "python3"}}}) + "\n").encode()
    )
    yaml_path = plugin / "skills" / "s" / "agents" / "openai.yaml"
    crlf = (
        "interface:\r\n  display_name: keep\r\n"
        "dependencies:\r\n  tools:\r\n    - type: mcp\r\n      command: python3\r\n"
        "policy:\r\n  allow_implicit_invocation: true\r\n"
    )
    yaml_path.write_bytes(crlf.encode("utf-8"))

    changed = codexinstall.pin_launcher_command(plugin, "/opt/real/python")
    assert changed == [".mcp.json", "skills/s/agents/openai.yaml"], "CRLF 下同源对只换了一侧"
    after = yaml_path.read_bytes()
    assert b"      command: /opt/real/python\r\n" in after, after
    assert after.count(b"\r\n") == crlf.count("\r\n"), "行尾被改掉了"
    assert b"display_name: keep" in after and b"allow_implicit_invocation" in after


def test_a_silent_no_op_substitution_fails_loudly_instead_of_leaving_half_a_pair(
    tmp_path, monkeypatch
):
    """替换**静默没换上去**时要当场炸，不能只钉一侧就报成功。

    这条判据的主语不是正则，是「万一以后又静默失配会怎样」——CRLF 那次正是这个
    形状：函数原样返回、零报错、`.mcp.json` 钉上了、`openai.yaml` 没动，用户端
    表现成「每装一次被告知一次没装」。所以在计划阶段当场验一次目标行真的落进了
    文件，验的判据与那个扫描器无关（不拿它自己验自己）。

    注入点就是「扫描器原样返回」：任何一次静默失配都长这样。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    plugin = _plugin_with_two_manifests(tmp_path)
    mcp, yml = plugin / ".mcp.json", plugin / "skills" / "s" / "agents" / "openai.yaml"
    before = (mcp.read_bytes(), yml.read_bytes())

    monkeypatch.setattr(codexinstall, "_replace_dependency_command", lambda text, command: text)
    with pytest.raises(OSError):
        codexinstall.pin_launcher_command(plugin, "/opt/real/python")
    assert (mcp.read_bytes(), yml.read_bytes()) == before, "静默失配之后还是留下了半套状态"


def test_pinning_is_all_or_nothing_when_the_second_file_fails(tmp_path, monkeypatch):
    """第二份换不上去时，**磁盘上两份都保持原样**。

    半套状态正是这条 issue 想避免的那个坏结局：Codex 按 command 匹配 stdio 依赖，
    `.mcp.json` 换了、`openai.yaml` 没换的话，插件自带的 server 会被当成「还没装」，
    用户每装一次被告知一次没装。

    判据的主语是**那两个文件的字节**，不是「有没有抛异常」——只写一侧的实现照样抛，
    抛的时候磁盘已经坏了。故障注入钉在 `os.replace` 上：那是任何一份正确实现都必须
    经过的那一步（不是某个 helper），所以退回「两次独立写」时它同样会被打到。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import atomicio, codexinstall

    plugin = _plugin_with_two_manifests(tmp_path)
    mcp, yml = plugin / ".mcp.json", plugin / "skills" / "s" / "agents" / "openai.yaml"
    before = (mcp.read_bytes(), yml.read_bytes())

    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst, *a, **kw):
        if not Path(dst).is_relative_to(plugin):  # 后台线程换别的文件，不算
            return real_replace(src, dst, *a, **kw)
        calls["n"] += 1
        if calls["n"] == 2:  # 第二份的那一次 rename
            raise OSError(28, "No space left on device")
        return real_replace(src, dst, *a, **kw)

    # **先钉死「要落的就是两份」**。计划被静默削成一份时（CRLF 那条缺陷就是这么
    # 干的），第二次 replace 压根不会发生，本用例会以 DID NOT RAISE 的形式空转——
    # 缺陷存在时判据反而不红，那是最坏的一种。
    assert len(codexinstall._pin_plan(plugin, "/opt/real/python")) == 2

    monkeypatch.setattr(atomicio.os, "replace", flaky)
    with pytest.raises(OSError):
        codexinstall.pin_launcher_command(plugin, "/opt/real/python")

    assert (mcp.read_bytes(), yml.read_bytes()) == before, "留下了半套状态"
    assert calls["n"] >= 3, "根本没试过回滚"
    leftovers = sorted(q.name for q in plugin.rglob("*.tmp"))
    assert leftovers == [], f"留下了临时文件：{leftovers}"


def test_pinning_writes_through_a_symlinked_manifest(tmp_path):
    """清单是符号链接时，换的是**它指向的那个文件**，不是把链接替换成普通文件。

    `os.replace()` 换的是路径本身——PR #254 上正因为这条吃过一条 P1：链接被换成了
    普通文件，旧内容原封不动留在那头，而调用方报「换好了」。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    plugin = _plugin_with_two_manifests(tmp_path)
    real = tmp_path / "elsewhere" / "openai.yaml"
    real.parent.mkdir()
    link = plugin / "skills" / "s" / "agents" / "openai.yaml"
    real.write_bytes(link.read_bytes())
    link.unlink()
    try:
        link.symlink_to(real)
    except OSError as exc:  # Windows 上没开发者模式/无权限时建不了
        pytest.skip(f"这台机器建不了符号链接：{exc}")

    codexinstall.pin_launcher_command(plugin, "/opt/real/python")
    assert link.is_symlink(), "符号链接被换成了普通文件"
    assert "command: /opt/real/python" in real.read_text(encoding="utf-8"), "写的不是链接指向的那份"


def test_pinning_only_touches_the_dependency_command(tmp_path):
    """钉命令只动 `dependencies:` 块里那一行，`interface:` / `policy:` 不许被扫到。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    plugin = tmp_path / "plug"
    (plugin / "skills" / "s" / "agents").mkdir(parents=True)
    (plugin / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"tavotto": {"command": "python3"}}}), encoding="utf-8"
    )
    yaml_path = plugin / "skills" / "s" / "agents" / "openai.yaml"
    yaml_path.write_text(
        "interface:\n"
        "  command: 别动我\n"
        "dependencies:\n"
        "  tools:\n"
        "    - type: mcp\n"
        "      command: python3\n"
        "policy:\n"
        "  command: 也别动我\n",
        encoding="utf-8",
    )
    changed = codexinstall.pin_launcher_command(plugin, "/opt/py 3/bin/python")
    assert changed == [".mcp.json", "skills/s/agents/openai.yaml"]
    text = yaml_path.read_text(encoding="utf-8")
    assert "  command: 别动我" in text and "  command: 也别动我" in text
    assert "      command: /opt/py 3/bin/python\n" in text, text

    # `#` 会把后面吃成注释：这种值要加引号
    codexinstall.pin_launcher_command(plugin, "/opt/py #1/python")
    text = yaml_path.read_text(encoding="utf-8")
    assert "      command: '/opt/py #1/python'\n" in text, text


# --------------------------- 真 CLI（显式 opt-in） ---------------------------
@pytest.mark.skipif(
    not os.environ.get("TAVOTTO_CODEX_REAL_SMOKE"),
    reason="要网络与真实 marketplace：设 TAVOTTO_CODEX_REAL_SMOKE=1 才跑",
)
def test_real_codex_cli_install_then_doctor(tmp_path):
    import shutil

    if shutil.which("codex") is None:
        pytest.skip("这台机器上没有 codex CLI")
    codex_home = tmp_path / "codexhome"
    codex_home.mkdir()
    env = {"CODEX_HOME": str(codex_home)}
    rc, out, err = _run(["codex", "install", "--json"], env)
    assert rc == 0, out + err
    rc, out, err = _run(["codex", "doctor", "--json"], env)
    assert rc == 0, out + err
    assert json.loads(out.strip().splitlines()[-1])["ok"] is True


# ------------------- 诊断要回答的四个问题（ADR 0043） -------------------
# 装的是哪份插件、来自哪里、画布完整吗、引擎版本满足吗。判据的主语是 `--json`
# 输出里的 `summary` 与各步的 `error_code`，不是 stdout 的措辞。


def _doctor_json(env_extra: dict | None = None) -> tuple[int, dict, str]:
    rc, out, err = _run(["codex", "doctor", "--json"], env_extra)
    return rc, json.loads(out.strip().splitlines()[-1]), err


def _tree_digest(root: Path) -> dict[str, str]:
    import hashlib

    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_doctor_answers_the_four_questions_when_healthy(fake_codex):
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, data, err = _doctor_json()
    assert rc == 0, err
    s = data["summary"]
    assert s["plugin"]["version"] == "0.12.0"
    assert s["plugin"]["install_dir"] == str(fake_codex["plugin"])
    assert s["marketplace"]["registered"] is True
    assert s["marketplace"]["source"] == "https://github.com/Tavotto/Tavotto.git"
    assert s["channel"]["channel"] == "stable"
    assert s["canvas"]["complete"] is True
    assert s["engine"]["version"] == "0.13.0"
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["canvas"]["ok"] and steps["canvas"]["skipped"], (
        "健康时画布步是「跳过（本来就好）」"
    )


def test_doctor_is_read_only_even_when_it_finds_problems(fake_codex):
    assert _run(["codex", "install", "--json"])[0] == 0
    (fake_codex["plugin"] / "mcp" / "widget" / "canvas.html").unlink()
    before = _tree_digest(fake_codex["home"])
    calls_before = fake_codex["log"].read_text(encoding="utf-8")
    rc, data, _ = _doctor_json()
    assert rc == 1 and data["error_code"] == "canvas_incomplete"
    assert _tree_digest(fake_codex["home"]) == before, "doctor 改动了 CODEX_HOME 里的文件"
    new_calls = fake_codex["log"].read_text(encoding="utf-8")[len(calls_before) :]
    assert " add " not in new_calls and " remove " not in new_calls, (
        f"doctor 跑了 add / remove：{new_calls}"
    )


def test_a_missing_canvas_is_named_not_folded_into_reinstall(fake_codex):
    assert _run(["codex", "install", "--json"])[0] == 0
    canvas = fake_codex["plugin"] / "mcp" / "widget" / "canvas.html"
    canvas.write_bytes(b"")
    rc, data, _ = _doctor_json()
    assert data["error_code"] == "canvas_incomplete"
    assert "空文件" in data["error"]
    assert data["summary"]["canvas"]["complete"] is False
    # install 也不会假装修好：画布不是它补的，它如实报同一个 code
    rc, out, _ = _run(["codex", "install", "--json"])
    assert rc == 1 and json.loads(out.strip().splitlines()[-1])["error_code"] == "canvas_incomplete"
    assert canvas.stat().st_size == 0, "install 不许悄悄补画布"


def test_a_pinned_launcher_does_not_make_the_canvas_step_cry_wolf(fake_codex, tmp_path):
    """已装副本合法的本地修改（两份清单一起钉 command）不算损坏。

    让 install 走「钉解释器」那条路要用 `_break_the_mcp_command`（绝对路径的坏命令）：
    往 PATH 前面插 `python3` shim 在真 Windows 上不成立——CreateProcess 只补 `.exe`，
    看不见 `.cmd`（#256 与本 PR 的 windows-latest 腿都撞过）。
    """
    broken = _break_the_mcp_command(fake_codex["plugin"], tmp_path)
    assert _run(["codex", "install", "--json"])[0] == 0
    assert _mcp_command(fake_codex["plugin"]) != str(broken), "启动命令没被换掉"
    rc, data, err = _doctor_json()
    assert rc == 0, err
    assert data["summary"]["canvas"]["complete"] is True


def test_a_half_pinned_pair_is_reported_as_incomplete(fake_codex):
    assert _run(["codex", "install", "--json"])[0] == 0
    mcp = fake_codex["plugin"] / ".mcp.json"
    data = json.loads(mcp.read_text(encoding="utf-8"))
    data["mcpServers"]["tavotto"]["command"] = sys.executable
    mcp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    rc, out, _ = _doctor_json()
    assert out["error_code"] == "canvas_incomplete" and "只钉了一侧" in out["error"]


def test_unknown_marketplace_state_is_not_treated_as_absent(fake_codex):
    """`marketplace list` 本身失败 = 不知道；install 不许对着「不知道」跑 add。"""
    rc, data, _ = _doctor_json({"FAKE_CODEX_FAIL": "plugin marketplace list"})
    assert rc == 1 and data["error_code"] == "marketplace_state_unknown"
    rc, out, _ = _run(
        ["codex", "install", "--json"], {"FAKE_CODEX_FAIL": "plugin marketplace list"}
    )
    assert rc == 1
    assert json.loads(out.strip().splitlines()[-1])["error_code"] == "marketplace_state_unknown"
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert "marketplace add" not in calls


def test_a_registered_marketplace_whose_entry_the_client_skips_is_named(fake_codex):
    """快照登记了、插件却没被列出：来源类型客户端不认识（或快照过旧），不是「没装」。"""
    assert _run(["codex", "install", "--json"])[0] == 0  # 先把 marketplace 登记上
    rc, data, _ = _doctor_json({"FAKE_CODEX_ENTRY_ABSENT": "1"})
    assert rc == 1 and data["error_code"] == "plugin_source_unsupported"
    assert "marketplace upgrade" in data["error"]
    before = fake_codex["log"].read_text(encoding="utf-8").count("plugin add")
    rc, out, _ = _run(["codex", "install", "--json"], {"FAKE_CODEX_ENTRY_ABSENT": "1"})
    assert json.loads(out.strip().splitlines()[-1])["error_code"] == "plugin_source_unsupported"
    after = fake_codex["log"].read_text(encoding="utf-8").count("plugin add")
    assert after == before, "来源不支持时不该盲跑 plugin add"


def test_a_legacy_local_snapshot_is_reported_with_the_upgrade_path(fake_codex, tmp_path):
    """旧用户：快照里的插件条目还是 local ./codex-plugin。不是错误，但要说出下一步。"""
    mk_root = Path(os.environ["FAKE_CODEX_MK_ROOT"])
    (mk_root / ".agents" / "plugins" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "tavotto",
                "plugins": [
                    {"name": "tavotto", "source": {"source": "local", "path": "./codex-plugin"}}
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, data, err = _doctor_json()
    assert rc == 0, err
    assert data["summary"]["channel"]["channel"] == "legacy-local"
    steps = {st["step"]: st for st in data["steps"]}
    assert "codex plugin marketplace upgrade tavotto" in steps["marketplace"]["detail"]


def test_a_custom_source_is_left_alone(fake_codex):
    mk_root = Path(os.environ["FAKE_CODEX_MK_ROOT"])
    (mk_root / ".agents" / "plugins" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "tavotto",
                "plugins": [
                    {
                        "name": "tavotto",
                        "source": {
                            "source": "git-subdir",
                            "url": "https://github.com/someone/fork.git",
                            "path": "./codex-plugin",
                            "ref": "main",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, data, err = _doctor_json()
    assert rc == 0, err
    assert data["summary"]["channel"]["channel"] == "custom"
    calls = fake_codex["log"].read_text(encoding="utf-8")
    assert calls.count("marketplace add") == 1 and "marketplace remove" not in calls


def test_the_install_dir_is_the_version_codex_says_it_enabled(fake_codex, tmp_path):
    """git 来源的插件：`plugin list` 的 PATH 列是来源描述不是路径（codex 0.151 实测），
    安装目录 = cache/<marketplace>/<plugin>/<Codex 报的版本>。同名缓存并存时不按最高
    版本号猜；连版本都报不出来时才看缓存，且只认恰好一份。"""
    other = fake_codex["home"] / "plugins" / "cache" / "tavotto" / "tavotto" / "9.9.9"
    import shutil

    shutil.copytree(fake_codex["plugin"], other)
    assert _run(["codex", "install", "--json"])[0] == 0
    rc, data, err = _doctor_json()
    assert rc == 0, err
    assert data["summary"]["plugin"]["install_dir"] == str(fake_codex["plugin"]), (
        "该用 Codex 报的版本那份（0.12.0），不是最高版本号（9.9.9）"
    )
    # 客户端报不出版本：两份并存 → 歧义，把候选列出来
    rc, data, _ = _doctor_json({"FAKE_CODEX_VERSION": ""})
    assert rc == 1 and data["error_code"] == "plugin_install_ambiguous"
    assert "9.9.9" in data["error"] and "0.12.0" in data["error"]
    shutil.rmtree(other)
    rc, data, err = _doctor_json({"FAKE_CODEX_VERSION": ""})
    assert rc == 0, err
    assert data["summary"]["plugin"]["install_dir"] == str(fake_codex["plugin"]), "恰好一份就认它"


def test_a_local_source_plugin_is_located_in_the_cache_codex_runs_from(fake_codex, tmp_path):
    """本地来源（指向工作副本的 marketplace）：codex 0.157 的 `plugin add` 把插件复制进缓存、从缓存
    起 server，`plugin list` 的路径仍报来源目录。安装目录（钉 command、体检的对象）是缓存里那个版本；
    缓存里没有那个版本（老客户端从来源直接加载）时才认报的路径（Codex #725 P1）。"""
    local = tmp_path / "workcopy" / "codex-plugin"
    import shutil

    shutil.copytree(fake_codex["plugin"], local)
    env = {"FAKE_CODEX_PLUGIN_PATH": str(local)}
    assert _run(["codex", "install", "--json"], env)[0] == 0
    rc, data, err = _doctor_json(env)
    assert rc == 0, err
    assert data["summary"]["plugin"]["install_dir"] == str(fake_codex["plugin"]), "该是缓存那份"
    shutil.rmtree(fake_codex["plugin"])
    rc, data, err = _doctor_json(env)
    assert rc == 0, err
    assert data["summary"]["plugin"]["install_dir"] == str(local), "缓存里没有才认来源"


def test_a_text_only_client_still_gets_a_correct_diagnosis(fake_codex):
    """老客户端没有 --json：状态从文本表读，路径从 PATH 列读。"""
    env = {"FAKE_CODEX_TEXT_ONLY": "1"}
    assert _run(["codex", "install", "--json"], env)[0] == 0
    rc, data, err = _doctor_json(env)
    assert rc == 0, err
    assert data["summary"]["plugin"]["install_dir"] == str(fake_codex["plugin"])
    assert data["summary"]["plugin"]["version"] == "0.12.0"
    assert data["summary"]["marketplace"]["registered"] is True


@pytest.mark.parametrize("mirror", [False, True])
def test_an_engine_older_than_the_plugin_requires_is_named(fake_codex, mirror):
    """随包清单说最低 0.13.0，体检报引擎 0.5.0 → engine_too_old，不是笼统的 health_failed。
    pip 指向镜像时升级建议里不出现裸的 `pipx upgrade tavotto`（它会装回镜像上的旧版，Codex #724）。"""
    from tavotto.engine import pluginmanifest

    report = {"ok": True, "engine_version": "0.5.0"}
    if mirror:
        report["pip_index"] = {
            "url": "https://mirrors.example.cn/pypi/simple",
            "source": "user",
            "mirror": True,
        }

    plugin = fake_codex["plugin"]
    (plugin / "LICENSE").write_text("AGPL\n", encoding="utf-8")
    pluginmanifest.write_build_manifest(
        plugin,
        modes={},
        source_sha="a" * 40,
        fingerprint="feedfacecafebeef",
        lockfile_sha256=None,
        toolchain={},
        min_tavotto_version="0.13.0",
    )
    (plugin / "mcp" / "server.py").write_text(
        f"import sys\nprint({json.dumps(report)!r})\nsys.exit(0)\n", encoding="utf-8"
    )
    # 清单之后又改了 server.py：先把清单重写一遍，否则画布步会先报「发行文件被改过」
    pluginmanifest.write_build_manifest(
        plugin,
        modes={},
        source_sha="a" * 40,
        fingerprint="feedfacecafebeef",
        lockfile_sha256=None,
        toolchain={},
        min_tavotto_version="0.13.0",
    )
    assert _run(["codex", "install", "--json"])[0] == 1
    rc, data, _ = _doctor_json()
    assert rc == 1 and data["error_code"] == "engine_too_old"
    assert data["summary"]["engine"] == {
        **data["summary"]["engine"],
        "version": "0.5.0",
        "min_required": "0.13.0",
        "satisfied": False,
    }
    health = next(st for st in data["steps"] if st["step"] == "health")
    if mirror:
        assert "pipx upgrade tavotto" not in health["detail"], health["detail"]
        assert "--index-url https://pypi.org/simple" in health["detail"], health["detail"]
    else:
        assert "pipx upgrade tavotto" in health["detail"], health["detail"]


@pytest.mark.parametrize("code", ["engine_too_old", "engine_incompatible"])
def test_doctor_relays_the_plugins_engine_version_verdict(fake_codex, code):
    """插件的降级体检已经判出「引擎在、版本对不上」（#721）：doctor 原样沿用那个 code 与
    那段话术（版本号、升级命令、镜像提示只在插件那一份里写），不再笼统报 health_failed。"""
    error = (
        "这台机器上装着 Tavotto 引擎 0.15.0；恢复：`pipx install --force "
        '"tavotto[worker]==0.17.0" --index-url https://pypi.org/simple`'
    )
    report = {
        "ok": False,
        "mode": "degraded",
        "code": code,
        "error": error,
        "recovery": ["升级引擎：…", "自检：…"],
        "engine_version": "0.15.0",
        "pip_index": {"url": "https://mirrors.aliyun.com/pypi/simple/", "mirror": True},
    }
    (fake_codex["plugin"] / "mcp" / "server.py").write_text(
        f"import json, sys\nprint(json.dumps({report!r}, ensure_ascii=True))\nsys.exit(3)\n",
        encoding="utf-8",
    )
    assert _run(["codex", "install", "--json"])[0] == 1
    rc, data, err = _doctor_json()
    assert rc == 1, err
    assert data["error_code"] == code, data
    health = next(s for s in data["steps"] if s["step"] == "health")
    assert health["error_code"] == code
    assert error in health["detail"] and "恢复步骤" in health["detail"]
    assert data["summary"]["engine"]["version"] == "0.15.0"


@pytest.mark.parametrize("apply", [True, False], ids=["install", "doctor"])
def test_the_engine_step_relays_the_version_verdict_instead_of_provisioning(
    tmp_path, monkeypatch, apply
):
    """Codex #724 P1：冻结的桌面 CLI（或当前解释器 import 不到引擎）时，engine 那一步先跑插件的
    `--health`——插件判出 engine_too_old / engine_incompatible 时就在这一步原样转述，不当成「需要
    provision」：否则 doctor 以 provision_failed 收场、走不到 health 那一步，install 还会另建环境。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    plugin = tmp_path / "plugin"
    (plugin / "mcp").mkdir(parents=True)
    marker = tmp_path / "provisioned"
    report = {
        "ok": False,
        "mode": "degraded",
        "code": "engine_too_old",
        "error": "引擎 0.15.0 太旧",
        "recovery": ["升级引擎：pipx upgrade tavotto"],
    }
    (plugin / "mcp" / "server.py").write_text(
        "import json, sys\n"
        f"if '--provision' in sys.argv: open({str(marker)!r}, 'w').write('x'); sys.exit(0)\n"
        f"print(json.dumps({report!r}, ensure_ascii=True))\nsys.exit(3)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(codexinstall, "engine_importable", lambda: False)
    step = codexinstall._engine_step(plugin, sys.executable, apply=apply)
    assert step["ok"] is False and step["error_code"] == "engine_too_old", step
    assert "引擎 0.15.0 太旧" in step["detail"] and "恢复步骤" in step["detail"]
    assert not marker.exists(), "版本对不上时不该另建环境"


def test_json_output_parser_handles_pretty_printed_and_last_line_shapes():
    from tavotto.engine import codexinstall

    assert codexinstall._json_output('{\n  "a": [\n    1\n  ]\n}\n') == {"a": [1]}
    assert codexinstall._json_output('warning: x\n{\n  "a": 1\n}') == {"a": 1}
    assert codexinstall._json_output('noise\n{"ok": true}') == {"ok": True}
    assert codexinstall._json_output("nothing here") is None


# --------------------- 从 GUI 的最小 PATH 里问 Codex（用户反馈 05） ---------------------
@pytest.mark.skipif(
    os.name == "nt",
    reason="`#!/usr/bin/env node` 这条解析链是 POSIX 的；Windows 的 npm 外壳是 .cmd，node 由外壳自己的目录解析",
)
def test_an_npm_codex_shim_is_still_askable_from_the_gui_path(fake_codex, tmp_path):
    """Codex 里装着、启用着，桌面版设置页却说「插件市场登记失败」（用户反馈 05）。

    桌面壳从 Finder 启动继承的是 launchd 的最小 PATH（本机 `ps -E` 实测
    `/usr/bin:/bin:/usr/sbin:/sbin`），而 npm 装的 codex 是 `#!/usr/bin/env node` 的
    脚本：`find_codex()` 靠兜底目录找得到**文件**，子进程里却解析不到 node——
    `env: node: No such file or directory`、退出码 127（本机原样抓到的输出）。于是
    marketplace 步是 `marketplace_state_unknown`，界面上是「插件市场登记 失败」。

    夹具按现场的形状摆：codex 与 node 同住一个**不在 PATH 上**的目录（Homebrew 的
    `/opt/homebrew/bin` 正是这样），PATH 只留系统目录 + 一个真 python3。判据的主语是
    「从这份环境里 spawn 出来的 doctor，问不问得到 Codex」。
    """
    # 先用正常 PATH 把状态摆成「已登记 + 已装」——被测的是问法，不是状态
    assert _run(["codex", "install", "--json"])[0] == 0

    home = tmp_path / "gui-home"
    hb = home / ".codex" / "bin"  # find_codex() 的兜底目录之一；PATH 上没有它
    hb.mkdir(parents=True)
    codex = hb / "codex"
    codex.write_text("#!/usr/bin/env node\n" + FAKE_CODEX, encoding="utf-8")
    codex.chmod(0o755)
    _real_python_shim(hb, "node")  # 假 node：把脚本交给真 python 跑；只有 PATH 上有它才起得来
    minbin = tmp_path / "gui-minbin"
    _real_python_shim(minbin, "python3")  # `.mcp.json` 里钉的名字，让后面几步的结论不挑机器
    gui_env = {"HOME": str(home), "PATH": f"{minbin}{os.pathsep}/usr/bin{os.pathsep}/bin"}

    # 先证明观测有效：这份 PATH 里 codex 确实起不来，形状与现场一致（127 + node）
    probe = subprocess.run(
        [str(codex), "--version"],
        env={**gui_env, "FAKE_CODEX_STATE": os.environ["FAKE_CODEX_STATE"]},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert probe.returncode == 127 and "node" in probe.stderr, (probe.returncode, probe.stderr)

    rc, data, err = _doctor_json(gui_env)
    steps = {s["step"]: s for s in data["steps"]}
    assert steps["codex_cli"]["detail"] == str(codex), "没走到兜底目录那份 codex，夹具没摆对"
    assert data["summary"]["marketplace"]["state"] == "registered", (data, err)
    assert data["summary"]["plugin"]["state"] == "installed", (data, err)
    assert rc == 0 and data["ok"], (data, err)


def test_unknown_state_names_the_missing_node_and_says_it_is_not_absent():
    """「问不到」那一档的 detail 要把处方说出口，并且明说这不是「没有」。

    残留场景：node 不在任何一个补进去的目录里。这时用户看到的是 env 的一句报错，
    没有处方就会去重装插件——而插件本来就在。
    """
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    real = "env: node: No such file or directory"  # 本机原样抓到的 codex 输出
    hint = codexinstall._unknown_hint(real, "登记")
    assert "node" in hint and "PATH" in hint and "不等于没登记" in hint, hint
    plain = codexinstall._unknown_hint("boom", "装")
    assert "不等于没装" in plain and "node" not in plain, plain
    # Windows 的 .cmd 外壳报的是另一句，也要认得
    assert "PATH" in codexinstall._unknown_hint(
        "'node' is not recognized as an internal or external command", "登记"
    )


def test_the_bundled_relative_launcher_is_run_from_the_plugin_root_not_replaced(
    fake_codex, tmp_path
):
    """发行件的 command 是插件自带的 `./mcp/launch`（#266）。interpreter 步必须照 Codex 的
    解析法起它：按**插件根**解析（Codex 按 `.mcp.json` 的 cwd），Windows 上再按 PATHEXT 落到
    `launch.cmd`（Codex 的 program resolver 实测如此）。按本进程 cwd 解析、或在 Windows 上拿
    sh 脚本去 CreateProcess，都会把一个好好的启动器判成「起不来」，再把它换成绝对路径——
    等于亲手把 #266 的修复撤掉。"""
    plugin = fake_codex["plugin"]
    for name in ("launch", "launch.cmd"):
        launch = plugin / "mcp" / name
        launch.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "codex-plugin" / "mcp" / name, launch)
    (plugin / "mcp" / "launch").chmod(0o755)
    for name in (".mcp.json", "skills/tavotto-figure/agents/openai.yaml"):
        path = plugin / name
        path.write_text(
            path.read_text(encoding="utf-8").replace("python3", "./mcp/launch"),
            encoding="utf-8",
        )
    (plugin / "mcp" / "server.py").write_text(
        "import json,sys\nprint(json.dumps({'ok': True, 'mode': 'engine'}))\n", encoding="utf-8"
    )
    assert _mcp_command(plugin) == "./mcp/launch"

    started = time.monotonic()
    rc, out, _err = _run(["codex", "install", "--json"])
    elapsed = time.monotonic() - started
    assert rc == 0, out
    # 失败时要说得出是哪一种「起不来」：超时、stdout 多一行、还是别的。CI 上 Windows 偶发过一次
    # 只留下「被换掉了」，分不出是不是撞了探测的 120 s 超时（这条一般 2–3 s 跑完）。换掉时 interpreter
    # 步的 detail 带着原命令为什么被判起不来。
    step = {s["step"]: s for s in json.loads(out.strip().splitlines()[-1])["steps"]}["interpreter"]
    assert _mcp_command(plugin) == "./mcp/launch", (
        f"一个起得来的自带启动器被换掉了（interpreter 步：{step['detail']}；"
        f"install 共 {elapsed:.1f}s）"
    )
    assert _yaml_command(plugin) == "./mcp/launch"


def test_plugin_relative_command_resolves_like_codex_on_each_platform(tmp_path):
    """与 Codex 的 program resolver 同一个结论（真 Windows 11 + Codex Desktop，codex-cli 0.158
    日志：`Resolved "./mcp/launch" to "...\\mcp\\launch.cmd"`，彼时 `launch` 与 `launch.cmd`
    同在）：Windows 上无扩展名的路径先按 PATHEXT 补扩展名；POSIX 上原样。"""
    from tavotto.engine.codexinstall import plugin_relative_command

    (tmp_path / "mcp").mkdir()
    (tmp_path / "mcp" / "launch").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "mcp" / "launch.cmd").write_text("@echo off\n", encoding="ascii")
    win = plugin_relative_command(
        tmp_path, "./mcp/launch", windows=True, pathext=".COM;.EXE;.BAT;.CMD"
    )
    assert Path(win) == tmp_path / "mcp" / "launch.cmd"
    posix = plugin_relative_command(tmp_path, "./mcp/launch", windows=False)
    assert Path(posix) == tmp_path / "mcp" / "launch"
    # 有扩展名的、裸名字的、绝对路径的：原样（裸名字交给 PATH，与 Codex 一致）
    assert plugin_relative_command(tmp_path, "python3", windows=True) == "python3"
    assert Path(
        plugin_relative_command(tmp_path, "./mcp/launch.cmd", windows=True, pathext=".CMD")
    ) == (tmp_path / "mcp" / "launch.cmd")
    # 没有任何 PATHEXT 候选时退回原名（让执行去报错，而不是这里猜）
    (tmp_path / "mcp" / "launch.cmd").unlink()
    assert Path(
        plugin_relative_command(tmp_path, "./mcp/launch", windows=True, pathext=".CMD")
    ) == (tmp_path / "mcp" / "launch")


# ------------- 只装了 Codex 桌面版：codex 不在 PATH、没有 git（#722） -------------
#: 另一个假 codex：照真 CLI（macOS 0.157.1 与 Win11 桌面版自带 0.158 两台真机）在**没有 git**
#: 的机器上的行为写——git 市场 `add` 报 `failed to run git clone …: program not found`；
#: 本地目录可以 `add`；本地市场 `upgrade` 报「not configured as a Git marketplace」；
#: `plugin add` 把 `<市场>/codex-plugin` 拷进 `plugins/cache/tavotto/tavotto/<版本>` 并删掉旧版本；
#: 还没装的插件 `plugin list --json` 里两个数组都是空的，只有文本表列出 `not installed`。
FAKE_CODEX_NO_GIT = r"""
import json, os, shutil, sys
state_p = os.environ["FAKE_CODEX_STATE"]
home = os.environ["CODEX_HOME"]
def load():
    try:
        return json.load(open(state_p, encoding="utf-8"))
    except Exception:
        return {"mk": None, "installed": None}
def save(d):
    json.dump(d, open(state_p, "w", encoding="utf-8"))
argv = sys.argv[1:]
with open(os.environ["FAKE_CODEX_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
want_json = "--json" in argv
argv = [a for a in argv if a != "--json"]
d = load()
def mk_version():
    pj = os.path.join(d["mk"], "codex-plugin", ".codex-plugin", "plugin.json")
    return json.load(open(pj, encoding="utf-8"))["version"]
if argv == ["--version"]:
    print("codex-cli 0.158.0-alpha.2.1"); sys.exit(0)
if argv[:3] == ["plugin", "marketplace", "add"]:
    src = argv[3]
    if not os.path.isdir(src):
        print("Error: failed to run git clone --filter=blob:none --no-checkout "
              "https://github.com/" + src + ".git " + home + "/.tmp/marketplaces/.staging/x: "
              "program not found", file=sys.stderr)
        sys.exit(1)
    d["mk"] = os.path.abspath(src); save(d); print("Added marketplace `tavotto`"); sys.exit(0)
if argv[:3] == ["plugin", "marketplace", "list"]:
    mks = []
    if d["mk"]:
        mks.append({"name": "tavotto", "root": d["mk"],
                    "marketplaceSource": {"sourceType": "local", "source": d["mk"]}})
    print(json.dumps({"marketplaces": mks}, indent=2)); sys.exit(0)
if argv[:3] == ["plugin", "marketplace", "upgrade"]:
    print("Error: marketplace `tavotto` is not configured as a Git marketplace", file=sys.stderr)
    sys.exit(1)
if argv[:3] == ["plugin", "marketplace", "remove"]:
    d["mk"] = None; save(d); print("Removed marketplace `tavotto`."); sys.exit(0)
if argv[:2] == ["plugin", "list"]:
    out = {"installed": [], "available": []}
    if d["mk"]:
        entry = {"pluginId": "tavotto@tavotto", "name": "tavotto", "marketplaceName": "tavotto",
                 "version": d["installed"] or mk_version(), "installed": bool(d["installed"]),
                 "enabled": bool(d["installed"]),
                 "source": {"source": "local", "path": os.path.join(d["mk"], "codex-plugin")}}
    if want_json:
        # codex 0.157 的真形状：还没装的插件在 --json 里**哪个数组都不在**（文本表里却列着）
        if d["mk"] and d["installed"]:
            out["installed"].append(entry)
        print(json.dumps(out, indent=2))
    else:
        print("PLUGIN           STATUS              VERSION  SOURCE")
        if d["mk"]:
            st = "installed, enabled" if d["installed"] else "not installed"
            ver = d["installed"] or ""
            print("tavotto@tavotto  " + st + "  " + ver + "  " + entry["source"]["path"])
    sys.exit(0)
if argv[:2] == ["plugin", "add"]:
    ver = mk_version()
    base = os.path.join(home, "plugins", "cache", "tavotto", "tavotto")
    shutil.rmtree(base, ignore_errors=True)
    shutil.copytree(os.path.join(d["mk"], "codex-plugin"), os.path.join(base, ver))
    d["installed"] = ver; save(d)
    print("Added plugin `tavotto` from marketplace `tavotto`."); sys.exit(0)
print("unknown: " + " ".join(argv), file=sys.stderr); sys.exit(2)
"""

#: 秒回体检 JSON 的假 server：被测的是安装流程，不是 MCP server 本身
_FAKE_HEALTH_SERVER = (
    b"import json, sys\n"
    b"print(json.dumps({'ok': True, 'mode': 'engine', 'engine_version': '0.17.0',"
    b" 'python': sys.executable}))\n"
)
_BRANCH_SHA = "51fe6b1f552bba69d6db69f6fd2b31b823c7e89b"


def _stable_branch_zip(
    tmp_path: Path, version: str, *, tamper=None, zip_modes: dict[str, str] | None = None
) -> tuple[bytes, dict]:
    """照 GitHub 源码压缩包的形状造一份发行分支：顶层 `Tavotto-plugin-stable/`、zip 注释是
    提交 SHA、每个条目带 git 模式。插件是形状真实、清单自洽的合成 staging。"""
    import zipfile

    from tavotto.engine import brand
    from tests.support import pluginkit

    tree = tmp_path / f"branch-{version}"
    manifest = pluginkit.synthetic_staging(
        tree / "codex-plugin", version=version, overrides={"mcp/server.py": _FAKE_HEALTH_SERVER}
    )
    mk = tree / ".agents" / "plugins" / "marketplace.json"
    mk.parent.mkdir(parents=True)
    mk.write_text(
        json.dumps(
            {
                "name": "tavotto",
                "interface": {"displayName": "Tavotto"},
                "plugins": [
                    {
                        "name": "tavotto",
                        "source": {"source": "local", "path": "./codex-plugin"},
                        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                        "category": "Productivity",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (tree / "plugin-release.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "channel": "stable",
                "branch": "plugin-stable",
                "plugin": "tavotto",
                "kind": "promote",
                "version": version,
                "content_digest": manifest["content_digest"],
                "release_tag": f"v{version}",
            }
        ),
        encoding="utf-8",
    )
    if tamper is not None:
        tamper(tree)
    modes = {f"codex-plugin/{e['path']}": e["mode"] for e in manifest["files"]}
    modes.update(zip_modes or {})
    buf = io.BytesIO()
    prefix = brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR + "/"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(tree.rglob("*")):
            rel = p.relative_to(tree).as_posix()
            if p.is_dir():
                info = zipfile.ZipInfo(prefix + rel + "/")
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
                continue
            info = zipfile.ZipInfo(prefix + rel)
            info.external_attr = int(modes.get(rel, "100644"), 8) << 16
            info.create_system = 3
            zf.writestr(info, p.read_bytes())
        zf.comment = _BRANCH_SHA.encode()
    return buf.getvalue(), manifest


class _FakeGitHub:
    """`codexinstall._fetch` 的替身：只认两类地址（发行分支压缩包、release 附件），其余一律 404。"""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.calls: list[str] = []

    def publish(self, zip_bytes: bytes, manifest: dict, *, asset_digest: str | None = None):
        from tavotto.engine import brand

        self.files[brand.CODEX_PLUGIN_STABLE_ARCHIVE_URL] = zip_bytes
        asset = dict(manifest)
        if asset_digest is not None:
            asset["content_digest"] = asset_digest
        url = (
            f"{brand.RELEASES_URL}/download/v{manifest['plugin_version']}/"
            f"{brand.CODEX_PLUGIN_BUILD_ASSET}"
        )
        self.files[url] = json.dumps(asset).encode()

    def __call__(self, url: str, *, limit: int) -> bytes:
        from tavotto.engine import codexinstall

        self.calls.append(url)
        if url not in self.files:
            raise codexinstall.ArchiveError(f"下载 {url} 失败：HTTP Error 404")
        return self.files[url]


@pytest.fixture
def no_git_machine(tmp_path, monkeypatch):
    """一台「只装了 Codex 桌面版、没有 git」的机器：假 codex 照真 CLI 在无 git 时的行为答话，
    `CODEX_HOME` / 数据目录 / HOME 全在 tmp，GitHub 由 `_FakeGitHub` 扮演。

    codex 默认放在 PATH 上（跨平台都能跑）；「不在 PATH、只在桌面版目录」的那条由
    `test_desktop_only_…` 自己挪。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    script = tmp_path / "fake_codex_nogit.py"
    script.write_text(FAKE_CODEX_NO_GIT, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    # 不指定编码的 open() 在这个假 codex 里一律当错误：Windows 的默认编码是 cp1252，插件的
    # plugin.json 有中文，按默认编码读就崩——POSIX 上默认是 UTF-8 看不出来，#725 的这组用例在
    # Windows 腿上全红了 5 轮合并组才被发现。两个平台上都让它当场红
    strict = "-X warn_default_encoding -W error::EncodingWarning"
    if os.name == "nt":
        (bindir / "codex.cmd").write_text(
            f'@"{sys.executable}" {strict} "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        exe = bindir / "codex"
        exe.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" {strict} "{script}" "$@"\n', encoding="utf-8"
        )
        exe.chmod(0o755)
    _real_python_shim(bindir, "python3")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(codexinstall.Path, "home", staticmethod(lambda: home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codexhome"))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_CODEX_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "calls.log"))
    monkeypatch.delenv("TAVOTTO_MCP_PYTHON", raising=False)
    github = _FakeGitHub()
    monkeypatch.setattr(codexinstall, "_fetch", github)
    return {
        "tmp": tmp_path,
        "bin": bindir,
        "script": script,
        "home": home,
        "codex_home": tmp_path / "codexhome",
        "data": tmp_path / "data",
        "log": tmp_path / "calls.log",
        "github": github,
        "mod": codexinstall,
    }


def _codex_calls(machine) -> list[list[str]]:
    try:
        lines = machine["log"].read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [json.loads(ln) for ln in lines if ln.strip()]


def _cli_json(machine, capsys, *argv: str) -> tuple[int, dict]:
    rc = machine["mod"].cli([*argv, "--json"])
    out = capsys.readouterr().out
    return rc, json.loads(out.strip().splitlines()[-1])


def _cached_versions(machine) -> list[str]:
    base = machine["codex_home"] / "plugins" / "cache" / "tavotto" / "tavotto"
    return sorted(p.name for p in base.iterdir()) if base.is_dir() else []


def _local_adds(machine) -> list[str]:
    from tavotto.engine import brand

    return [
        c[3]
        for c in _codex_calls(machine)
        if c[:3] == ["plugin", "marketplace", "add"] and c[3] != brand.CODEX_MARKETPLACE
    ]


def test_without_git_install_falls_back_to_the_verified_branch_archive(no_git_machine, capsys):
    """README 主路在没有 git 的机器上第一步就死（`failed to run git clone … program not found`，
    真 Win11 原话）。`tavotto codex install` 要自己换成不需要 git 的来源：下载发行分支压缩包、
    核对、登记成本地市场，然后照常装插件、钉启动命令、体检——最后是一份能用的安装。"""
    from tavotto.engine import brand

    m = no_git_machine
    zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(zip_bytes, manifest)

    rc, data = _cli_json(m, capsys, "install")
    assert rc == 0 and data["ok"], data
    adds = [c for c in _codex_calls(m) if c[:3] == ["plugin", "marketplace", "add"]]
    # 先按 README 主路试 git 市场，Codex 说起不来 git 之后才改道；改道后登记的是本地目录
    assert adds[0][3] == brand.CODEX_MARKETPLACE, adds
    dest = m["data"] / "codex-marketplace" / brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR
    assert [Path(c[3]) for c in adds[1:]] == [dest], adds
    assert m["github"].calls[0] == brand.CODEX_PLUGIN_STABLE_ARCHIVE_URL
    s = data["summary"]
    assert s["channel"]["channel"] == "stable-archive", s
    assert s["archive"]["commit"] == _BRANCH_SHA and s["archive"]["version"] == "0.18.0"
    assert s["plugin"]["state"] == "installed" and s["plugin"]["version"] == "0.18.0"
    # 钉 / 体检的对象是 Codex 起 server 的缓存那份，不是本地市场里的来源（Codex #725 P1）
    cache = m["codex_home"] / "plugins" / "cache" / "tavotto" / "tavotto" / "0.18.0"
    assert s["plugin"]["install_dir"] == str(cache), s["plugin"]
    assert s["canvas"]["complete"] is True and s["canvas"]["verified_against_manifest"] is True
    steps = {st["step"]: st for st in data["steps"]}
    assert "压缩包" in steps["marketplace"]["detail"], steps["marketplace"]
    assert _cached_versions(m) == ["0.18.0"]
    # Tavotto 自己只写数据目录；`~/.codex` 一个字节都没碰（CODEX_HOME 里的东西是假 codex 写的）
    assert not (m["home"] / ".codex").exists()

    # 幂等：再跑一次什么都不做——不下载、不 add
    before = len(m["github"].calls)
    rc, data = _cli_json(m, capsys, "install")
    assert rc == 0 and data["ok"], data
    assert len(m["github"].calls) == before, "健康状态下又下载了一次"
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["marketplace"]["skipped"] and steps["plugin"]["skipped"], steps
    assert "tavotto codex upgrade" in steps["marketplace"]["detail"]


@pytest.mark.skipif(
    os.name == "nt",
    reason="假 codex.exe 在 POSIX 上是个脚本；Windows 上要真 PE，真机验收见 scripts/acceptance/codex-desktop-no-git/",
)
def test_desktop_only_codex_off_path_and_no_git_still_installs(no_git_machine, capsys, monkeypatch):
    """#722 的原场景两件事一起：codex 只在桌面版目录（`%LOCALAPPDATA%\\OpenAI\\Codex\\bin\\<哈希>\\
    codex.exe`，不在 PATH），机器上没有 git。"""
    m = no_git_machine
    (m["bin"] / "codex").unlink()  # PATH 上不再有 codex
    monkeypatch.setenv("PATH", os.pathsep.join([str(m["bin"]), "/usr/bin", "/bin"]))
    assert shutil.which("codex") is None, "前提：PATH 上没有 codex"
    local = m["tmp"] / "LocalAppData"
    exe = local / "OpenAI" / "Codex" / "bin" / "a1b2c3" / "codex.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{m["script"]}" "$@"\n', encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(m["mod"], "_is_windows", lambda: True)
    # 本机 /opt/homebrew/bin 里的真 codex 不算：主语是桌面版目录那一份
    monkeypatch.setattr(m["mod"], "_search_dirs", lambda: [])
    zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(zip_bytes, manifest)

    rc, data = _cli_json(m, capsys, "install")
    assert rc == 0 and data["ok"], data
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["codex_cli"]["detail"] == str(exe)
    assert data["summary"]["channel"]["channel"] == "stable-archive"
    assert _cached_versions(m) == ["0.18.0"]


@pytest.mark.skipif(os.name == "nt", reason="假 codex.exe 在 POSIX 上是个脚本（同上）")
def test_desktop_cli_search_takes_the_newest_that_actually_runs(tmp_path, monkeypatch):
    """桌面版更新后旧哈希目录可能还在：新到旧逐个跑 `--version`，第一个起得来的才用；
    找过的位置写进 searched。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import ai_agents, codexinstall

    local = tmp_path / "LocalAppData"
    base = local / "OpenAI" / "Codex" / "bin"
    made = {}
    for i, (name, body) in enumerate(
        (("old", "echo codex-cli 0.150"), ("mid", "echo codex-cli 0.157"), ("new", "exit 1"))
    ):
        exe = base / name / "codex.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        exe.chmod(0o755)
        os.utime(exe, (1_000_000 + i * 1000, 1_000_000 + i * 1000))
        made[name] = exe
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(codexinstall.shutil, "which", lambda _n: None)
    monkeypatch.setattr(codexinstall, "_search_dirs", lambda: [])
    monkeypatch.setattr(codexinstall, "_is_windows", lambda: True)
    found, searched = codexinstall.find_codex()
    assert found == str(made["mid"]), "最新那份起不来，应落到次新的那份"
    assert any("OpenAI" in s and "codex.exe" in s for s in searched), searched
    # 候选的排序本身（与平台无关）；唯一实现在 ai_agents（#726：AI 桥用同一份）
    assert ai_agents.desktop_codex_candidates(str(local))[0] == str(made["new"])
    assert ai_agents.desktop_codex_candidates(None) == []


def test_git_that_runs_but_fails_is_not_rerouted_to_a_download(no_git_machine, capsys):
    """改道的判据是「Codex 起不来 git」，不是「marketplace add 失败了」。git 起来了但克隆
    失败（没网、被墙）时，下载压缩包多半一样失败，而且会把真正的原因盖住——原样报。"""
    m = no_git_machine
    zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(zip_bytes, manifest)
    script = m["script"]
    text = script.read_text(encoding="utf-8")
    needle = '"Error: failed to run git clone --filter=blob:none --no-checkout "'
    assert needle in text  # 先证明替换落点在
    script.write_text(
        text.replace(needle, '"Error: git clone marketplace source failed: exit status 128 "'),
        encoding="utf-8",
    )
    rc, data = _cli_json(m, capsys, "install")
    assert rc == 1 and data["error_code"] == "marketplace_add_failed", data
    assert "exit status 128" in data["error"]
    assert m["github"].calls == [], "git 能跑时不该去下载压缩包"


@pytest.mark.parametrize(
    "case",
    [
        "tampered_file",
        "asset_digest_mismatch",
        "path_traversal",
        "receipt_from_other_branch",
        "corrupt_member",
        "corrupt_lzma_member",
        "mode_drift",
        "plugins_null",
    ],
)
def test_an_archive_that_does_not_verify_is_never_registered(no_git_machine, capsys, case):
    """核对不过的压缩包：不登记、不装、目标目录不出现，失败说清是哪一条，并给人话步骤。"""
    import zipfile

    from tavotto.engine import brand

    m = no_git_machine

    def tamper_file(tree: Path):
        p = tree / "codex-plugin" / "skills" / "tavotto-figure" / "SKILL.md"
        p.write_bytes(p.read_bytes() + b"\n<!-- injected -->\n")

    def other_branch(tree: Path):
        p = tree / "plugin-release.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["branch"] = "plugin-canary"
        p.write_text(json.dumps(data), encoding="utf-8")

    if case == "tampered_file":
        zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0", tamper=tamper_file)
        m["github"].publish(zip_bytes, manifest)
        expect = "sha256 对不上"
    elif case == "asset_digest_mismatch":
        zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
        m["github"].publish(zip_bytes, manifest, asset_digest="0" * 64)
        expect = "构建清单"
    elif case == "receipt_from_other_branch":
        zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0", tamper=other_branch)
        m["github"].publish(zip_bytes, manifest)
        expect = "收据"
    elif case == "plugins_null":
        # 市场清单是合法 JSON、`plugins` 却是 null：TypeError 也要是一行 JSON 失败（Codex #725）
        def null_plugins(tree: Path):
            mk = tree / ".agents" / "plugins" / "marketplace.json"
            data = json.loads(mk.read_text(encoding="utf-8"))
            data["plugins"] = None
            mk.write_text(json.dumps(data), encoding="utf-8")

        zip_bytes, manifest = _stable_branch_zip(m["tmp"], "0.18.0", tamper=null_plugins)
        m["github"].publish(zip_bytes, manifest)
        expect = "市场清单"
    elif case == "mode_drift":
        # 只有模式变了：启动器在压缩包里是 100644、清单仍写 100755。逐字节与 content_digest
        # 都按清单声明的模式算，照样一致——要单独比模式（Codex #725）
        zip_bytes, manifest = _stable_branch_zip(
            m["tmp"], "0.18.0", zip_modes={"codex-plugin/mcp/launch": "100644"}
        )
        assert {e["path"]: e["mode"] for e in manifest["files"]}["mcp/launch"] == "100755"
        m["github"].publish(zip_bytes, manifest)
        expect = "模式与随包清单对不上"
    elif case == "corrupt_lzma_member":
        # ZIP_LZMA 的条目数据坏了：zf.read 抛 lzma.LZMAError（Codex #725）
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_LZMA) as zf:
            zf.writestr(brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR + "/ok.txt", b"payload-bytes" * 64)
        raw = bytearray(buf.getvalue())
        info = zipfile.ZipFile(io.BytesIO(bytes(raw))).infolist()[0]
        start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
        for k in range(start + 4, start + 20):  # 压缩数据流开头（跳过 4 字节的 LZMA 属性头）
            raw[k] ^= 0xFF
        _zip, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
        m["github"].publish(bytes(raw), manifest)
        expect = "读不出来"
    elif case == "corrupt_member":
        # 目录表完好、某个条目的数据坏了（CRC 不符）：zf.read 抛 BadZipFile——也要是一行 JSON 失败
        # （Codex #725），不是 traceback
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR + "/ok.txt", b"payload-bytes")
        raw = bytearray(buf.getvalue())
        at = raw.index(b"payload-bytes")
        raw[at] ^= 0xFF
        _zip, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
        m["github"].publish(bytes(raw), manifest)
        expect = "读不出来"
    else:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR + "/ok.txt", b"x")
            zf.writestr(brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR + "/../../evil.txt", b"x")
        _zip, manifest = _stable_branch_zip(m["tmp"], "0.18.0")
        m["github"].publish(buf.getvalue(), manifest)
        expect = "不该有的条目"

    rc, data = _cli_json(m, capsys, "install")
    assert rc == 1 and data["error_code"] == "marketplace_add_failed", data
    assert expect in data["error"], data["error"]
    assert "手动装" in data["error"], "失败时要给人话步骤"
    assert _local_adds(m) == [], "核对不过的压缩包被登记了"
    dest = m["data"] / "codex-marketplace" / brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR
    assert not dest.exists()
    assert not list(m["tmp"].rglob("evil.txt")), "解包写到了压缩包目录之外"
    assert _cached_versions(m) == []


def test_upgrade_replaces_the_archive_and_reinstalls_only_when_it_changed(no_git_machine, capsys):
    """本地市场没有 `marketplace upgrade`（真 CLI：not configured as a Git marketplace）。
    `tavotto codex upgrade`：内容变了就换目录 + 让 Codex 重装；没变就什么都不做。"""
    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    assert _cached_versions(m) == ["0.18.0"]

    # 同一份：已是最新，不重装
    n_before = len(_codex_calls(m))
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0 and data["ok"], data
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["marketplace"]["skipped"] and "已是最新" in steps["marketplace"]["detail"]
    assert steps["plugin"]["skipped"], steps["plugin"]
    new_calls = _codex_calls(m)[n_before:]
    assert ["plugin", "add", "tavotto@tavotto"] not in new_calls
    assert not any(c[:3] == ["plugin", "marketplace", "upgrade"] for c in new_calls)

    # 发行分支前进到 0.18.1
    z2, man2 = _stable_branch_zip(m["tmp"], "0.18.1")
    m["github"].publish(z2, man2)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0 and data["ok"], data
    steps = {st["step"]: st for st in data["steps"]}
    assert "已更新" in steps["marketplace"]["detail"], steps["marketplace"]
    assert "0.18.0 → 0.18.1" in steps["plugin"]["detail"], steps["plugin"]
    assert _cached_versions(m) == ["0.18.1"]
    assert data["summary"]["canvas"]["complete"] is True


def test_upgrade_retries_the_plugin_add_that_failed_last_time(no_git_machine, capsys):
    """压缩包换成了新的、那次 `codex plugin add` 却失败了：下一次 upgrade 时本地市场「已是最新」
    （changed=False），Codex 里装着的仍是旧版——按已装副本与收据的 content_digest 判出来，照样重装
    （Codex #725），而不是报「已安装」就收工。"""
    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    fail = m["tmp"] / "fail-plugin-add"
    script = m["script"]
    text = script.read_text(encoding="utf-8")
    needle = 'if argv[:2] == ["plugin", "add"]:\n'
    assert needle in text, "前提：假 codex 的 plugin add 分支还在"
    script.write_text(
        text.replace(
            needle,
            needle
            + f"    if os.path.exists({str(fail)!r}):\n"
            + "        print('Error: failed to add plugin', file=sys.stderr); sys.exit(1)\n",
        ),
        encoding="utf-8",
    )
    z2, man2 = _stable_branch_zip(m["tmp"], "0.18.1")
    m["github"].publish(z2, man2)
    fail.write_text("x", encoding="utf-8")
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc != 0, data
    assert _cached_versions(m) == ["0.18.0"], "那次 plugin add 失败，Codex 里仍是旧版"
    fail.unlink()
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0 and data["ok"], data
    steps = {st["step"]: st for st in data["steps"]}
    assert "已是最新" in steps["marketplace"]["detail"], steps["marketplace"]
    assert _cached_versions(m) == ["0.18.1"], steps["plugin"]


def test_a_truncated_download_is_an_archive_error_not_a_traceback(monkeypatch):
    """分块响应被截断：`resp.read()` 抛 `http.client.IncompleteRead`（HTTPException，不是 OSError）——
    也要是 ArchiveError 的一行 JSON 失败（Codex #725）。"""
    import http.client

    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            raise http.client.IncompleteRead(b"partial")

    class _Opener:
        def open(self, req, timeout=None):
            return _Resp()

    monkeypatch.setattr(codexinstall.urllib.request, "build_opener", lambda *a, **k: _Opener())
    with pytest.raises(codexinstall.ArchiveError):
        codexinstall._fetch("https://example.invalid/x.zip", limit=10)


def test_one_shot_dirs_that_cannot_be_removed_are_reported_and_swept_next_time(
    no_git_machine, capsys, monkeypatch
):
    """解包用的一次性目录删不掉（Windows 上杀软占着文件）：不静默留在数据目录里——这次的结果里说出来，
    下一次运行开头再收掉，泄漏不跨次累积（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    real = codexinstall.shutil.rmtree

    def held(path, *a, **kw):
        if Path(path).name.startswith(".staging-") and not kw.get("ignore_errors"):
            raise PermissionError("held by antivirus")
        return real(path, *a, **kw)

    monkeypatch.setattr(codexinstall.shutil, "rmtree", held)
    rc, data = _cli_json(m, capsys, "install")
    assert rc == 0, data
    steps = {st["step"]: st for st in data["steps"]}
    assert "没删掉" in steps["marketplace"]["detail"], steps["marketplace"]
    base = codexinstall.archive_marketplace_dir().parent
    assert [p for p in base.iterdir() if p.name.startswith(".staging-")], "前提：留下了一个"
    monkeypatch.setattr(codexinstall.shutil, "rmtree", real)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0, data
    assert not [p for p in base.iterdir() if p.name.startswith((".staging-", ".old-"))]


def test_a_stuck_backup_dir_from_an_earlier_run_does_not_block_the_swap(
    no_git_machine, capsys, monkeypatch
):
    """上一次留下的 `.old-*` 删不掉（杀软占着、PID 被复用成同一个号）：换目录不能撞上它失败，
    也不能把它吞掉不说——这次照样换进新版，结果里说出删不掉的那个（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    base = codexinstall.archive_marketplace_dir().parent
    stuck = base / f".old-{os.getpid()}"
    (stuck / "held").mkdir(parents=True)
    real = codexinstall.shutil.rmtree

    def held(path, *a, **kw):
        if Path(path) == stuck:
            if kw.get("ignore_errors"):
                return None
            raise PermissionError("held by antivirus")
        return real(path, *a, **kw)

    monkeypatch.setattr(codexinstall.shutil, "rmtree", held)
    z2, man2 = _stable_branch_zip(m["tmp"], "0.18.1")
    m["github"].publish(z2, man2)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0 and data["ok"], data
    steps = {st["step"]: st for st in data["steps"]}
    assert "已更新" in steps["marketplace"]["detail"], steps["marketplace"]
    assert (
        "没删掉" in steps["marketplace"]["detail"] and stuck.name in steps["marketplace"]["detail"]
    ), steps["marketplace"]
    assert _cached_versions(m) == ["0.18.1"]


def test_a_backup_left_between_the_two_replaces_is_restored_not_deleted(no_git_machine, capsys):
    """上一次在「旧目录挪开」与「新目录换进」之间被杀：`.old-*` 是仅剩的那份已核对的市场。下一次
    （哪怕离线、下载失败）要先把它挪回去，不能当垃圾删掉、让 Codex 登记的目录从此不在（Codex #725）。"""
    from tavotto.engine import brand, codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    dest = codexinstall.archive_marketplace_dir()
    backup = dest.parent / ".old-424242"
    os.replace(dest, backup)  # 被杀在两次 replace 之间
    m["github"].files.clear()  # 离线：下载一律失败
    with pytest.raises(codexinstall.ArchiveError, match="404"):
        codexinstall.fetch_stable_snapshot()
    assert not backup.exists()
    receipt = json.loads((dest / "plugin-release.json").read_text(encoding="utf-8"))
    assert receipt["version"] == "0.18.0" and dest.name == brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR


def test_upgrade_recovers_a_stranded_backup_before_classifying_the_channel(no_git_machine, capsys):
    """上一次换目录时被杀在两次 replace 之间：Codex 登记的本地市场目录不在、已核对的那份在 `.old-*`。
    upgrade 要先挪回再判通道——不然收据读不到、通道判成自定义，永远「不替你升级」（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    dest = codexinstall.archive_marketplace_dir()
    backup = dest.parent / ".old-4242"
    os.replace(dest, backup)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 0 and data["ok"], data
    assert data["summary"]["marketplace"]["recovered_from_backup"] is True, data["summary"]
    assert data["summary"]["channel"]["channel"] == "stable-archive", data["summary"]["channel"]
    assert dest.is_dir() and not backup.exists()


def test_a_stranded_backup_that_cannot_be_moved_back_fails_the_marketplace_step(
    no_git_machine, capsys, monkeypatch
):
    """登记的托管市场不在、备份又挪不回（杀软占着）：marketplace 一步报失败并指名那份备份，不能把缺
    目录判成自定义来源跳过、靠缓存里的旧插件报成功（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    dest = codexinstall.archive_marketplace_dir()
    backup = dest.parent / ".old-4242"
    os.replace(dest, backup)
    real = codexinstall.os.replace

    def refuse(src, dst):
        if Path(src) == backup:
            raise PermissionError("held by antivirus")
        return real(src, dst)

    monkeypatch.setattr(codexinstall.os, "replace", refuse)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc != 0, data
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["marketplace"]["ok"] is False, steps["marketplace"]
    assert backup.name in steps["marketplace"]["detail"], steps["marketplace"]
    assert backup.is_dir(), "挪不回的备份仍是唯一的那份，不能删"


def test_overlapping_archive_updates_are_serialized(no_git_machine, capsys):
    """两个 install / upgrade 重叠时，后来的那个不能把前一个正在解的 `.staging-*` 当残留收掉：
    本地市场持内核文件锁，别人持有时直接失败、一个目录都不动（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    base = codexinstall.archive_marketplace_dir().parent
    live = base / ".staging-live"
    (live / "x").mkdir(parents=True)  # 另一个进程正在解的那棵树
    with codexinstall._marketplace_lock(base):
        with pytest.raises(codexinstall.ArchiveError, match="正在更新本地市场"):
            codexinstall.fetch_stable_snapshot()
        assert live.is_dir(), "别人正在用的一次性目录被收掉了"
        assert m["github"].calls == [], "拿不到锁就不该开始下载"
    info = codexinstall.fetch_stable_snapshot()  # 锁放开后照常
    assert info["version"] == "0.18.0" and not live.exists()


def test_a_missing_marketplace_seen_while_another_update_holds_the_lock_fails(
    no_git_machine, capsys
):
    """另一个 install / upgrade 正在换目录（持锁、目录在两次 replace 之间缺着）：这边不插手恢复，但
    marketplace 一步要报失败——不能当「没什么要恢复」判成自定义来源跳过、报成功（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)
    assert _cli_json(m, capsys, "install")[0] == 0
    dest = codexinstall.archive_marketplace_dir()
    backup = dest.parent / ".old-4242"
    os.replace(dest, backup)  # 对方正在两次 replace 之间
    with codexinstall._marketplace_lock(dest.parent):
        rc, data = _cli_json(m, capsys, "upgrade")
    assert rc != 0, data
    steps = {st["step"]: st for st in data["steps"]}
    assert steps["marketplace"]["ok"] is False, steps["marketplace"]
    assert "正在更新" in steps["marketplace"]["detail"], steps["marketplace"]
    assert backup.is_dir() and not dest.exists(), "持锁的那一方的目录一个都不能动"


def test_a_failed_archive_attempt_still_reports_dirs_it_could_not_remove(
    no_git_machine, capsys, monkeypatch
):
    """失败这一路也要说出删不掉的一次性目录：不然只在成功时报，反复失败时静默堆积（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine

    def tamper_file(tree: Path):
        p = tree / "codex-plugin" / "skills" / "tavotto-figure" / "SKILL.md"
        p.write_bytes(p.read_bytes() + b"x")

    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0", tamper=tamper_file)
    m["github"].publish(z1, man1)
    real = codexinstall.shutil.rmtree

    def held(path, *a, **kw):
        if Path(path).name.startswith(".staging-"):
            raise PermissionError("held by antivirus")
        return real(path, *a, **kw)

    monkeypatch.setattr(codexinstall.shutil, "rmtree", held)
    rc, data = _cli_json(m, capsys, "install")
    assert rc == 1 and data["error_code"] == "marketplace_add_failed", data
    assert "sha256 对不上" in data["error"], data["error"]
    assert "删不掉的一次性目录" in data["error"] and ".staging-" in data["error"], data["error"]


def test_a_cleanup_that_cannot_even_list_the_directory_reports_it(tmp_path):
    """列不出数据目录（拒绝访问等）时不能回「没有残留」——一个都没看过，要把目录本身报成没收干净（Codex #725）。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    not_a_dir = tmp_path / "base"
    not_a_dir.write_text("x", encoding="utf-8")  # iterdir 抛 NotADirectoryError（OSError）
    assert codexinstall._remove_one_shot_dirs(not_a_dir, not_a_dir / "dest") == [str(not_a_dir)]
    assert codexinstall._remove_one_shot_dirs(tmp_path / "missing", tmp_path / "d") == []


def test_a_backup_that_cannot_be_moved_back_is_kept_not_deleted(tmp_path, monkeypatch):
    """只剩备份、挪回 dest 又失败（杀软临时占着）：那份备份仍是唯一能恢复的安装——不能接着被当垃圾删掉，
    要报成没收干净、留给下一次（Codex #725）。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    base = tmp_path / "market"
    backup = base / ".old-1"
    (backup / "codex-plugin").mkdir(parents=True)
    dest = base / "Tavotto-plugin-stable"
    real = codexinstall.os.replace

    def refuse(src, dst):
        if Path(src) == backup:
            raise PermissionError("held by antivirus")
        return real(src, dst)

    monkeypatch.setattr(codexinstall.os, "replace", refuse)
    assert codexinstall._remove_one_shot_dirs(base, dest) == [str(backup)]
    assert (backup / "codex-plugin").is_dir(), "唯一的那份备份被删了"
    monkeypatch.setattr(codexinstall.os, "replace", real)
    assert codexinstall._remove_one_shot_dirs(base, dest) == []
    assert (dest / "codex-plugin").is_dir() and not backup.exists()


def test_an_archive_with_too_many_entries_is_refused_before_writing(tmp_path, monkeypatch):
    """字节上限挡不住几十万个空文件：条目数超上限时写盘之前就拒（Codex #725）。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    zip_bytes, _manifest = _stable_branch_zip(tmp_path, "0.18.0")
    monkeypatch.setattr(codexinstall, "_ARCHIVE_MAX_ENTRIES", 5)
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(codexinstall.ArchiveError, match="条目数"):
        codexinstall._unpack(zip_bytes, out)
    assert list(out.iterdir()) == []


def test_a_read_failure_during_verification_is_a_one_line_failure(
    no_git_machine, capsys, monkeypatch
):
    """核对解出来的文件时读不了（杀软临时拒读）：`verify_dir` 抛 OSError——也要是 ArchiveError 的
    一行 JSON 失败，不是 traceback（Codex #725）。"""
    from tavotto.engine import codexinstall

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    m["github"].publish(z1, man1)

    def denied(*_a, **_kw):
        raise PermissionError("access denied by antivirus")

    monkeypatch.setattr(codexinstall.pluginmanifest, "verify_dir", denied)
    rc, data = _cli_json(m, capsys, "install")
    assert rc == 1 and data["error_code"] == "marketplace_add_failed", data
    assert "access denied" in data["error"], data["error"]
    assert _local_adds(m) == []


def test_upgrade_leaves_a_local_marketplace_it_did_not_create_alone(no_git_machine, capsys):
    """用户手动解压到别处再登记的本地市场：认得出是发行分支，但不替他覆盖那个目录。"""
    import zipfile

    from tavotto.engine import brand

    m = no_git_machine
    z1, man1 = _stable_branch_zip(m["tmp"], "0.18.0")
    manual = m["tmp"] / "Downloads"
    zipfile.ZipFile(io.BytesIO(z1)).extractall(manual)
    root = manual / brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR
    Path(os.environ["FAKE_CODEX_STATE"]).write_text(
        json.dumps({"mk": str(root), "installed": None}), encoding="utf-8"
    )
    rc, data = _cli_json(m, capsys, "doctor")
    assert data["summary"]["channel"]["channel"] == "stable-archive", data
    m["github"].publish(z1, man1)
    rc, data = _cli_json(m, capsys, "upgrade")
    assert rc == 1 and data["error_code"] == "marketplace_add_failed", data
    assert "不替你覆盖" in data["error"]
    assert m["github"].calls == []


def test_the_archive_channel_needs_the_release_receipt(tmp_path):
    """`local ./codex-plugin` 有两种来历：发行分支的压缩包（根上有收据）与把仓库本体当插件装
    的老快照（没有）。前者升级走 `tavotto codex upgrade`，后者走 `marketplace upgrade`——
    认错了处方就是错的。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import codexinstall

    root = tmp_path / "mk"
    (root / ".agents" / "plugins").mkdir(parents=True)
    entry = {"name": "tavotto", "source": {"source": "local", "path": "./codex-plugin"}}
    (root / ".agents" / "plugins" / "marketplace.json").write_text(
        json.dumps({"name": "tavotto", "plugins": [entry]}), encoding="utf-8"
    )
    assert codexinstall.plugin_channel(str(root))["channel"] == "legacy-local"
    receipt = root / "plugin-release.json"
    receipt.write_text(json.dumps({"branch": "plugin-stable", "plugin": "tavotto"}), "utf-8")
    assert codexinstall.plugin_channel(str(root))["channel"] == "stable-archive"
    receipt.write_text(json.dumps({"branch": "plugin-canary", "plugin": "tavotto"}), "utf-8")
    assert codexinstall.plugin_channel(str(root))["channel"] == "legacy-local"


def _old_launcher_shape(plugin: Path) -> str:
    """把一份合成发行件改成 0.17.0 的形态（command 是 `./mcp/launch.cmd`），清单照改后的字节
    重写——发布器当年就是这么写的；本分支的 `describe()` 会拒绝这种形态，所以这里手工重算。
    回新的 content_digest。"""
    from tavotto.engine import pluginmanifest

    manifest = json.loads((plugin / pluginmanifest.BUILD_MANIFEST).read_text(encoding="utf-8"))
    # 只换 command；配置文件名按这份发行件自己的清单走（ADR 0109 起叫 codex.mcp.json）
    for rel in (pluginmanifest.mcp_config_rel(plugin), "skills/tavotto-figure/agents/openai.yaml"):
        f = plugin / rel
        f.write_text(
            f.read_text(encoding="utf-8").replace("./mcp/launch", "./mcp/launch.cmd"), "utf-8"
        )
        entry = next(e for e in manifest["files"] if e["path"] == rel)
        entry["sha256"] = pluginmanifest.sha256_file(f)
        entry["size"] = f.stat().st_size
    manifest["content_digest"] = pluginmanifest.content_digest(
        [(e["path"], e["mode"], e["sha256"]) for e in manifest["files"]]
    )
    (plugin / pluginmanifest.BUILD_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return manifest["content_digest"]


def test_integrity_only_verification_still_checks_every_byte(tmp_path):
    """`command_policy=False` 只放过「发行件 command 的形态」（旧发行件的 `./mcp/launch.cmd`
    按新规矩不合格，但它是完好的已发行件）；逐字节核对一条都不能少。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import pluginmanifest
    from tests.support import pluginkit

    plugin = tmp_path / "p"
    pluginkit.synthetic_staging(plugin, version="0.17.0")
    _old_launcher_shape(plugin)
    strict = pluginmanifest.verify_dir(plugin)
    assert strict and all("command" in p for p in strict), f"前提：只有形态规矩不过：{strict}"
    assert pluginmanifest.verify_dir(plugin, command_policy=False) == []
    skill = plugin / "skills" / "tavotto-figure" / "SKILL.md"
    skill.write_bytes(skill.read_bytes() + b"x")
    problems = pluginmanifest.verify_dir(plugin, command_policy=False)
    assert any("SKILL.md" in p and "sha256" in p for p in problems), problems


def test_an_installed_relative_launcher_resolves_against_the_plugin_root(tmp_path, monkeypatch):
    """已装副本体检（`installed=True`）里 `./` 开头的 command 按插件根解析，不按本进程 cwd。
    真 codex 0.157 + 已发行的 0.17.0（command `./mcp/launch.cmd`）：以前 doctor 的画布步报
    「指向不存在的解释器」，install 以失败收尾——文件明明就在插件里。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import pluginmanifest
    from tests.support import pluginkit

    plugin = tmp_path / "p"
    pluginkit.synthetic_staging(plugin, version="0.17.0")
    _old_launcher_shape(plugin)
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # 本进程 cwd 里当然没有 mcp/launch.cmd
    assert pluginmanifest.verify_dir(plugin, installed=True) == []
    (plugin / "mcp" / "launch.cmd").unlink()
    problems = pluginmanifest.verify_dir(plugin, installed=True)
    assert any("./mcp/launch.cmd" in p and "不存在" in p for p in problems), problems


def test_the_published_0_17_0_launcher_shape_still_verifies_as_an_archive(tmp_path):
    """plugin-stable 此刻发的是 0.17.0：command 是 `./mcp/launch.cmd`，按本分支（#266 之后）的
    发行规矩不合格。压缩包核对问的是「与发出去的那份逐字节一致吗」，不能因此把唯一能装的
    那份判成坏的——否则 #722 的用户在下一次发版之前什么都装不上。"""
    import zipfile

    sys.path.insert(0, str(SRC))
    from tavotto.engine import brand, codexinstall

    def old_shape(tree: Path):
        digest = _old_launcher_shape(tree / "codex-plugin")
        receipt = tree / "plugin-release.json"
        data = json.loads(receipt.read_text(encoding="utf-8"))
        data["content_digest"] = digest
        receipt.write_text(json.dumps(data), encoding="utf-8")

    zip_bytes, _manifest = _stable_branch_zip(tmp_path, "0.17.0", tamper=old_shape)
    out = tmp_path / "unzipped"
    zipfile.ZipFile(io.BytesIO(zip_bytes)).extractall(out)
    receipt = codexinstall.verify_stable_snapshot(out / brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR)
    assert receipt["version"] == "0.17.0"


def test_archive_constants_match_their_writers_and_the_readme():
    """压缩包这条路的每个名字都有一个写的一侧：收据名归发布器，构建清单附件名归 release 工作流，
    顶层目录名是 GitHub 的固定形状（README 的手动步骤 `Expand-Archive` 出来就是它）。"""
    sys.path.insert(0, str(SRC))
    from tavotto.engine import brand, pluginmanifest
    from tests.support import pluginkit

    publish = pluginkit.load_script("plugin_publish")
    assert pluginmanifest.RELEASE_RECEIPT == publish.RECEIPT
    assert brand.CODEX_PLUGIN_STABLE_BRANCH == publish.BRANCH
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert f"dist/{brand.CODEX_PLUGIN_BUILD_ASSET}" in release
    assert brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR == (
        f"{brand.REPO_NAME}-{brand.CODEX_PLUGIN_STABLE_BRANCH}"
    )
    for name in ("README.md", "README.zh-CN.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert brand.CODEX_PLUGIN_STABLE_ARCHIVE_URL in text, name
        assert brand.CODEX_PLUGIN_STABLE_ARCHIVE_DIR in text, name
        assert "tavotto codex upgrade" in text, name
        assert r"OpenAI\Codex\bin" in text, name
