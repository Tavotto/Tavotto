"""测试版的版本号、清单与固定预发布（ADR 0234 第三期）：`scripts/ci/beta_release.py`、`beta-publish.yml`。"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import plistlib
import tarfile
from pathlib import Path

import pytest
import yaml

from tavotto.engine import brand

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("beta_release", ROOT / "scripts/ci/beta_release.py")
beta = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(beta)

V = "1.0.4-beta.57"
SHA = "a" * 40
UPDATERS = [
    f"Tavotto-Beta-{V}.app.tar.gz",
    f"Tavotto-Beta-{V}-Intel.app.tar.gz",
    f"Tavotto-Beta_{V}_x64-setup.nsis.zip",
]


def _package(root: Path, name: str, version=V, bundle_id=None, signed_as=None) -> None:
    data = b"zip"
    if name.endswith(".app.tar.gz"):
        info = plistlib.dumps(
            {
                "CFBundleShortVersionString": version,
                "CFBundleIdentifier": bundle_id or brand.desktop_bundle_id("beta"),
            }
        )
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            member = tarfile.TarInfo("Tavotto Beta.app/Contents/Info.plist")
            member.size = len(info)
            tar.addfile(member, io.BytesIO(info))
        data = buf.getvalue()
    (root / name).write_bytes(data)
    sig = f"untrusted comment: x\nAAAA\ntrusted comment: timestamp:1\tfile:{signed_as or name}\nBBBB\n"
    (root / f"{name}.sig").write_text(base64.b64encode(sig.encode()).decode(), encoding="utf-8")


@pytest.fixture
def artifacts(tmp_path):
    root = tmp_path / "artifacts"
    root.mkdir()
    for name in UPDATERS:
        _package(root, name)
    for name in beta.installer_names(V):
        (root / name).write_bytes(b"installer")
    (root / "artifact-manifest-dmg.json").write_text("{}", encoding="utf-8")
    return root


def test_assemble_collects_exactly_the_release_files(artifacts, tmp_path):
    out = tmp_path / "out"
    beta.assemble(artifacts, V, SHA, out)
    want = {*UPDATERS, *(f"{n}.sig" for n in UPDATERS), *beta.installer_names(V), "latest.json"}
    assert {p.name for p in out.iterdir()} == want
    doc = json.loads((out / "latest.json").read_text(encoding="utf-8"))
    assert doc["version"] == V and set(doc["platforms"]) == set(beta.PLATFORMS)
    for p in doc["platforms"].values():
        base, name = p["url"].rsplit("/", 1)
        assert base == f"{brand.RELEASES_URL}/download/desktop-beta" and name in UPDATERS


@pytest.mark.parametrize("missing", [*UPDATERS, *beta.installer_names(V)])
def test_assemble_refuses_a_missing_platform(artifacts, tmp_path, missing):
    (artifacts / missing).unlink()
    with pytest.raises(SystemExit):
        beta.assemble(artifacts, V, SHA, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("name", "wrong"),
    [
        (UPDATERS[0], {"bundle_id": "com.tavotto.tavotto"}),
        (UPDATERS[0], {"version": "1.0.4"}),
        (UPDATERS[2], {"signed_as": f"Tavotto_{V}_x64-setup.nsis.zip"}),
    ],
)
def test_assemble_refuses_a_package_of_another_app_or_version(artifacts, tmp_path, name, wrong):
    _package(artifacts, name, **wrong)
    with pytest.raises(SystemExit, match="自己的版本是"):
        beta.assemble(artifacts, V, SHA, tmp_path / "out")


@pytest.mark.parametrize("bad", ["1.0.4", "v1.0.4-beta.1", "1.0.4-rc.1", "1.0.4-beta", ""])
def test_only_beta_versions_are_accepted(tmp_path, bad):
    conf = tmp_path / "c.json"
    conf.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        beta.stamp(bad, conf)
    beta.stamp(V, conf)
    assert json.loads(conf.read_text(encoding="utf-8")) == {"version": V}


def test_cleanup_keeps_recent_versions_and_unknown_files():
    versions = ["1.0.4-beta.9", "1.0.4-beta.10", "1.0.4-beta.57", "1.1.0-beta.58"]
    names = [f"Tavotto-Beta-{v}-macOS.dmg" for v in versions] + ["latest.json", "README.txt"]
    assert beta.outdated(names) == ["Tavotto-Beta-1.0.4-beta.9-macOS.dmg"]


class FakeGh:
    """记下每次调用；`live` 是线上 latest.json 的版本（None = 还没有这个预发布）。"""

    def __init__(self, live=None, prerelease=True, assets=()):
        self.live, self.prerelease, self.assets = live, prerelease, list(assets)
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args):
        self.calls.append(args)
        verb = args[1]
        if verb == "list":
            return json.dumps([{"tagName": "desktop-beta"}] if self.live else [{"tagName": "v1"}])
        if verb == "view":
            names = [*self.assets, *(["latest.json"] if self.live else [])]
            return json.dumps(
                {"isPrerelease": self.prerelease, "assets": [{"name": n} for n in names]}
            )
        if verb == "download":
            where = Path(args[args.index("--dir") + 1]) / "latest.json"
            where.write_text(json.dumps({"version": self.live}), encoding="utf-8")
        return ""

    def verbs(self):
        return [c[1] for c in self.calls]


@pytest.fixture
def assets(artifacts, tmp_path):
    beta.assemble(artifacts, V, SHA, tmp_path / "out")
    return tmp_path / "out"


def test_the_first_publish_never_becomes_the_latest_release(assets):
    gh = FakeGh()
    beta.publish(assets, V, SHA, gh=gh)
    (create,) = [c for c in gh.calls if c[1] == "create"]
    assert {"desktop-beta", "--prerelease", "--latest=false"} <= set(create)
    assert create[create.index("--target") + 1] == SHA


def test_packages_go_up_before_the_manifest_and_cleanup_is_last(assets):
    old = [f"Tavotto-Beta-1.0.4-beta.{n}-macOS.dmg" for n in (3, 50, 51)]
    gh = FakeGh(live="1.0.4-beta.51", assets=old)
    beta.publish(assets, V, SHA, gh=gh)
    assert "create" not in gh.verbs()
    first, last = [c for c in gh.calls if c[1] == "upload"]
    assert not any(a.endswith("latest.json") for a in first)
    assert sum(a.endswith("latest.json") for a in last) == 1
    assert gh.verbs()[-1] == "delete-asset" and gh.calls[-1][3] == old[0]
    assert gh.verbs().count("delete-asset") == 1


@pytest.mark.parametrize("live", [V, "1.0.4-beta.58", "1.1.0-beta.1"])
def test_an_older_or_equal_build_is_never_published(assets, live):
    gh = FakeGh(live=live)
    with pytest.raises(SystemExit, match="不发"):
        beta.publish(assets, V, SHA, gh=gh)
    assert not {"upload", "edit", "delete-asset"} & set(gh.verbs())


def test_a_release_that_is_not_a_prerelease_is_left_alone(assets):
    gh = FakeGh(live="1.0.4-beta.1", prerelease=False)
    with pytest.raises(SystemExit, match="不是预发布"):
        beta.publish(assets, V, SHA, gh=gh)
    assert gh.verbs() == ["list", "view"]


def test_the_publish_workflow_is_manual_and_checks_the_source():
    wf = yaml.safe_load((ROOT / ".github/workflows/beta-publish.yml").read_text(encoding="utf-8"))
    assert set(wf[True]) == {"workflow_dispatch"}
    assert wf["permissions"] == {"contents": "read"}
    (job,) = wf["jobs"].values()
    assert job["if"] == "github.ref == 'refs/heads/main'"
    runs = [s.get("run", "") for s in job["steps"]]
    source, verify, publish = [
        next(i for i, r in enumerate(runs) if key in r)
        for key in ("actions/runs/$RUN_ID", "gh attestation verify", "beta_release.py publish")
    ]
    assert source < verify < publish
    for need in ('"success"', '"main"', ".github/workflows/release.yml"):
        assert need in runs[source]
    # 证明里记的是那次运行的提交，不是被打包的提交
    assert '--source-digest "$RUN_SHA"' in runs[verify] and ".head_sha run.json" in runs[verify]
    assert "merge-base --is-ancestor" in runs[verify]


def test_beta_downloads_do_not_count_as_distribution():
    spec = importlib.util.spec_from_file_location(
        "metrics", ROOT / "scripts/collect_distribution_metrics.py"
    )
    metrics = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(metrics)
    asset = {"id": 1, "name": f"Tavotto-Beta-{V}-macOS.dmg", "download_count": 3}
    rel = {"id": 1, "assets": [asset]}
    snap = metrics.github_release_snapshots
    assert snap([rel | {"tag_name": brand.BETA_RELEASE_TAG}], "2026-12-25") == []
    assert len(snap([rel | {"tag_name": "v1.0.4"}], "2026-12-25")) == 1


# --- 差异包（ADR 0258 第四期）-------------------------------------------------
OLD = "1.0.4-beta.56"


def _delta(platform="windows-x86_64", old=OLD, new=V) -> str:
    return f"Tavotto-Beta_{old}_to_{new}_{platform}.delta"


def test_deltas_go_into_the_manifest_and_the_release(artifacts, tmp_path):
    names = [_delta(), _delta("darwin-aarch64"), _delta(old="1.0.4-beta.55")]
    for n in names:
        _package(artifacts, n)
    out = tmp_path / "out"
    doc = beta.assemble(artifacts, V, SHA, out)
    assert set(doc["deltas"]) == {"windows-x86_64", "darwin-aarch64"}
    assert set(doc["deltas"]["windows-x86_64"]) == {OLD, "1.0.4-beta.55"}
    assert doc["deltas"]["windows-x86_64"][OLD]["name"] == _delta()
    assert all((out / n).is_file() and (out / f"{n}.sig").is_file() for n in names)


def test_without_deltas_the_manifest_is_unchanged(artifacts, tmp_path):
    assert "deltas" not in beta.assemble(artifacts, V, SHA, tmp_path / "out")


@pytest.mark.parametrize(
    ("name", "signed_as"),
    [
        (_delta(), "别的.delta"),
        (_delta(new="1.0.4-beta.58"), None),
        (_delta("linux-x86_64"), None),
        ("Tavotto_1.1.0_to_1.1.1_windows-x86_64.delta", None),
    ],
)
def test_a_delta_the_client_would_refuse_stops_the_release(artifacts, tmp_path, name, signed_as):
    _package(artifacts, name, signed_as=signed_as)
    with pytest.raises(SystemExit):
        beta.assemble(artifacts, V, SHA, tmp_path / "out")


def test_an_unsigned_delta_stops_the_release(artifacts, tmp_path):
    (artifacts / _delta()).write_bytes(b"x")
    with pytest.raises(SystemExit, match="没有配套的 .sig"):
        beta.assemble(artifacts, V, SHA, tmp_path / "out")


def test_a_delta_belongs_to_the_version_it_updates_to():
    assert beta.asset_version(_delta()) == beta.asset_version(_delta() + ".sig") == V
