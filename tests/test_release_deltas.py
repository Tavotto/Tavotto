"""发布流程里的差异包（ADR 0258）：`scripts/ci/release_deltas.py` 与两条工作流的接线。"""

from __future__ import annotations

import importlib.util
import json
import shutil
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "release_deltas", ROOT / "scripts/ci/release_deltas.py"
)
rd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rd)

NEW = "1.0.4-beta.60"
needs_tools = pytest.mark.skipif(
    not (shutil.which("zstd") and shutil.which("tar")), reason="没有 zstd / tar"
)


def _name(v: str) -> str:
    return f"Tavotto-Beta-{v}.app.tar.gz"


def _app(root: Path, version: str) -> Path:
    app = root / f"src-{version}" / "Tavotto Beta.app" / "Contents"
    app.mkdir(parents=True)
    (app / "big.bin").write_bytes(bytes(range(256)) * 400 + version.encode())
    (app / "same.txt").write_text("same", encoding="utf-8")
    pkg = root / _name(version)
    with tarfile.open(pkg, "w:gz") as tar:
        tar.add(app.parent, "Tavotto Beta.app")
    return pkg


def _build(tmp_path, names, fetch):
    pkg = _app(tmp_path, NEW)
    out = tmp_path / "out"
    out.mkdir()

    # 样本太小，整包也只有几百字节：把比例判据放开，只看流程
    def olds(platform, version):
        return {v: ("desktop-beta", n) for v, n in rd.bases(names, platform, version).items()}

    made = rd.build("darwin-aarch64", NEW, pkg, None, out, olds=olds, fetch=fetch)
    return made, out


def test_stable_bases_are_recent_versions_that_know_about_deltas():
    tags = ["v1.0.3", "v1.1.1", "v1.1.2", "v1.2.0", "v1.10.0", "v1.3.0", "v2.0.0", "desktop-beta"]
    assert rd.stable_versions(tags, "2.0.0") == ["1.10.0", "1.3.0", "1.2.0"]
    assert rd.stable_versions(tags, "1.1.2") == [], "1.1.1 及更早不会用差异包"
    with pytest.raises(SystemExit):
        rd.stable_versions(tags, "1.2")


def test_stable_packages_come_from_each_versions_own_release(monkeypatch, capsys):
    listed = [
        {"tagName": t, "isDraft": d, "isPrerelease": p}
        for t, d, p in [
            ("v1.2.0", False, False),
            ("v1.2.1", False, False),
            ("v1.2.2", True, False),
            ("v1.2.3", False, True),
        ]
    ]
    assets = {
        "v1.2.0": ["Tavotto.app.tar.gz", "Tavotto-Intel.app.tar.gz", "Tavotto.app.tar.gz.sig"],
        "v1.2.1": ["Tavotto-1.2.1-macOS.dmg"],
    }

    def run(*argv):
        if argv[2] == "list":
            return json.dumps(listed)
        return json.dumps({"assets": [{"name": n} for n in assets[argv[3]]]})

    monkeypatch.setattr(rd, "_run", run)
    assert rd.published("darwin-aarch64", "1.3.0") == {"1.2.0": ("v1.2.0", "Tavotto.app.tar.gz")}
    assert "::warning::v1.2.1" in capsys.readouterr().out


@needs_tools
def test_two_stable_versions_with_the_same_package_name_do_not_collide(tmp_path, monkeypatch):
    monkeypatch.setattr(rd.make_update_delta, "MAX_RATIO", 1000)
    new = _app(tmp_path, "1.4.0")
    for v in ("1.2.0", "1.3.0"):
        (tmp_path / v).mkdir()
        shutil.move(_app(tmp_path, v), tmp_path / v / "Tavotto.app.tar.gz")
    out = tmp_path / "out"
    out.mkdir()
    made = rd.build(
        "darwin-aarch64", "1.4.0", new, None, out,
        olds=lambda *_: {v: (f"v{v}", "Tavotto.app.tar.gz") for v in ("1.3.0", "1.2.0")},
        fetch=lambda tag, n, w: Path(shutil.copy2(tmp_path / tag[1:] / n, w / n)),
    )  # fmt: skip
    assert [p.name for p in made] == [
        f"Tavotto_{v}_to_1.4.0_darwin-aarch64.delta" for v in ("1.3.0", "1.2.0")
    ]


def test_only_older_versions_of_the_same_platform_are_bases():
    names = [
        *(_name(f"1.0.4-beta.{n}") for n in (55, 56, 58, 59, 60, 61)),
        "Tavotto-Beta-1.0.4-beta.59-Intel.app.tar.gz",
        "Tavotto-Beta_1.0.4-beta.58_to_1.0.4-beta.59_darwin-aarch64.delta",
        "Tavotto-Beta-1.0.4-beta.59-macOS.dmg",
        "latest.json",
    ]
    want = {f"1.0.4-beta.{n}": _name(f"1.0.4-beta.{n}") for n in (59, 58, 56)}
    assert rd.bases(names, "darwin-aarch64", NEW) == want


def test_the_first_beta_simply_has_no_delta(tmp_path):
    made, out = _build(tmp_path, [], lambda *_: pytest.fail("不该去取"))
    assert made == [] and not list(out.iterdir())


@needs_tools
def test_a_base_that_cannot_be_fetched_is_skipped_and_the_rest_are_built(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(rd.make_update_delta, "MAX_RATIO", 1000)
    good, gone = "1.0.4-beta.58", "1.0.4-beta.59"
    _app(tmp_path, good)

    def fetch(_tag, name, where):
        if name == _name(gone):
            raise rd.Unavailable("网络断了")
        return Path(shutil.copy2(tmp_path / name, where / name))

    made, out = _build(tmp_path, [_name(gone), _name(good)], fetch)
    assert [p.name for p in made] == [f"Tavotto-Beta_{good}_to_{NEW}_darwin-aarch64.delta"]
    assert made[0].is_file()
    assert f"::warning::{gone}" in capsys.readouterr().out


@needs_tools
def test_a_delta_that_does_not_restore_exactly_stops_the_build(tmp_path, monkeypatch):
    monkeypatch.setattr(rd.make_update_delta, "MAX_RATIO", 1000)
    real = rd.make_update_delta.restore

    def broken(old, delta, out, jobs=4):
        head = real(old, delta, out, jobs)
        (out / "Contents" / "same.txt").write_text("oops", encoding="utf-8")
        return head

    monkeypatch.setattr(rd.make_update_delta, "restore", broken)
    old = "1.0.4-beta.59"
    _app(tmp_path, old)
    with pytest.raises(RuntimeError, match="不一致"):
        _build(tmp_path, [_name(old)], lambda _t, n, w: Path(shutil.copy2(tmp_path / n, w / n)))
    assert not list((tmp_path / "out").glob("*.delta"))


def _wf(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


def test_stable_builds_turn_it_on_and_beta_builds_choose():
    release, desktop = _wf("release.yml"), _wf("desktop-tauri.yml")
    on = True  # yaml 1.1 把 `on` 读成 True
    assert release[on]["workflow_dispatch"]["inputs"]["delta"]["default"] is False
    assert desktop[on]["workflow_call"]["inputs"]["delta"]["default"] is False
    want = "${{ needs.trust.outputs.channel == 'stable' || inputs.delta == true }}"
    assert release["jobs"]["desktop"]["with"]["delta"] == want
    text = (ROOT / ".github/workflows/desktop-tauri.yml").read_text(encoding="utf-8")
    assert text.count("TAVOTTO_DELTA_UPDATE=1") == 1
    steps = desktop["jobs"]["build"]["steps"]
    names = [s.get("name", "") for s in steps]
    (gate,) = [s for s in steps if "TAVOTTO_DELTA_UPDATE=1" in s.get("run", "")]
    assert gate["if"] == "inputs.delta" and '"$IS_RELEASE_BUILD" != "1"' in gate["run"]
    first_build = min(i for i, s in enumerate(steps) if "@tauri-apps/cli" in s.get("run", ""))
    assert steps.index(gate) < first_build, "开关是编译时常量，要赶在编译之前"
    (unit,) = [s for s in steps if s.get("run", "").strip() == "cargo test"]
    assert unit["env"]["TAVOTTO_DELTA_UPDATE"] == "", "单测断言开关是关的，不能继承打开的值"
    (make,) = [s for s in steps if "release_deltas.py build" in s.get("run", "")]
    assert make["if"] == "env.BUILD_DELTAS == '1'"
    at = steps.index(make)
    assert names.index("Windows 更新包（必须在签名之后重做）") < at
    assert at < names.index("上传最终桌面产物（更新清单的输入）")


def test_the_small_installer_is_signed_while_the_session_is_alive():
    steps = _wf("desktop-tauri.yml")["jobs"]["build"]["steps"]
    (step,) = [s for s in steps if "swap-installer" in s.get("run", "")]
    run = step["run"]
    assert run.index(" bundle --bundles") < run.index("swap-installer") < run.index("sign-one")
