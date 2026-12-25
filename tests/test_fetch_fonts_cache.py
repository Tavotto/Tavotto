"""Restored CI archives are untrusted bytes, never a substitute for the allowlist.

Synthetic approved sources keep every corruption/transport case offline. Concurrent
jobs own separate destinations; warm jobs may also read the same immutable archive.
The downloader and product runtime are unchanged by the CI cache.
"""

from __future__ import annotations

import copy
import hashlib
import io
import sys
import tarfile
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_fonts as ff  # noqa: E402


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tar_bytes(members: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            if name == symlink:
                info.type = tarfile.SYMTYPE
                info.linkname = "../../outside"
                archive.addfile(info)
            else:
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
    return buf.getvalue()


@pytest.fixture
def approved(monkeypatch):
    face, license_text = b"approved font bytes", b"approved OFL license text"
    archive_url = "https://approved.example/fonts.tar.gz"
    archive = tar_bytes({"release/Face.ttf": face, "release/LICENSE": license_text})
    source = {"kind": "tarball-member", "url": archive_url, "sha256": digest(archive)}
    data = {
        "schema": 1,
        "faces": {
            "face": {
                "file": "family/Face.ttf",
                "sha256": digest(face),
                "source": {**source, "member": "release/Face.ttf"},
            },
        },
        "license_files": {
            "family/LICENSE": {
                **source,
                "member": "release/LICENSE",
                "file_sha256": digest(license_text),
            },
        },
    }
    requests = []

    def open_approved(url, *, timeout):
        assert url == archive_url and timeout == 300
        requests.append(url)
        return io.BytesIO(archive)

    monkeypatch.setattr(ff.urllib.request, "urlopen", open_approved)
    monkeypatch.setattr(ff.time, "sleep", lambda _delay: None)
    return data, archive, requests


def test_cold_cache_downloads_one_archive_and_verifies_fonts_and_license(tmp_path, approved):
    data, archive, requests = approved
    dest, cache = tmp_path / "fonts", tmp_path / "cache"
    out = ff.fetch(dest, cache=cache, allowlist=data)
    assert out == {"face": dest / "family/Face.ttf"}
    assert ff.check(dest, data) == []
    assert len(requests) == 1
    assert (cache / "fonts.tar.gz").read_bytes() == archive
    assert sorted(p.name for p in cache.iterdir()) == ["fonts.tar.gz"]


def test_warm_archive_avoids_get_but_reextracts_and_rechecks_every_file(tmp_path, approved):
    data, archive, requests = approved
    cache = tmp_path / "restored"
    cache.mkdir()
    (cache / "fonts.tar.gz").write_bytes(archive)
    for name in ("fresh", "corrupt-destination"):
        dest = tmp_path / name
        if name == "corrupt-destination":
            (dest / "family").mkdir(parents=True)
            (dest / "family/Face.ttf").write_bytes(b"tampered")
            (dest / "family/LICENSE").write_bytes(b"truncated license")
        ff.fetch(dest, cache=cache, allowlist=data)
        assert ff.check(dest, data) == []
    assert requests == []


@pytest.mark.parametrize("kind", ["corrupt", "truncated", "empty", "stale"])
def test_invalid_restored_archive_is_replaced_from_the_approved_source(tmp_path, approved, kind):
    data, archive, requests = approved
    bad = {
        "corrupt": b"not a tarball",
        "truncated": archive[:20],
        "empty": b"",
        "stale": tar_bytes({"release/Face.ttf": b"older approved release"}),
    }[kind]
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "fonts.tar.gz").write_bytes(bad)
    ff.fetch(tmp_path / "fonts", cache=cache, allowlist=data)
    assert ff.check(tmp_path / "fonts", data) == []
    assert requests == [data["faces"]["face"]["source"]["url"]]
    assert (cache / "fonts.tar.gz").read_bytes() == archive


def test_partial_archive_is_never_a_hit(tmp_path, approved):
    data, archive, requests = approved
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "fonts.tar.gz.part").write_bytes(archive[:10])
    ff.fetch(tmp_path / "fonts", cache=cache, allowlist=data)
    assert len(requests) == 1
    assert (cache / "fonts.tar.gz").read_bytes() == archive
    assert not (cache / "fonts.tar.gz.part").exists()


def test_invalid_restore_fails_closed_before_tar_open_when_source_is_unavailable(
    tmp_path, approved, monkeypatch
):
    data, _archive, _requests = approved
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "fonts.tar.gz").write_bytes(b"malformed untrusted restore")
    calls, waited = [], []

    def unavailable(url, *, timeout):
        calls.append(url)
        raise urllib.error.URLError("504 from approved source")

    def never_extract(*args, **kwargs):
        pytest.fail("unverified restored archive reached tarfile.open")

    monkeypatch.setattr(ff.urllib.request, "urlopen", unavailable)
    monkeypatch.setattr(ff.time, "sleep", waited.append)
    monkeypatch.setattr(ff.tarfile, "open", never_extract)
    with pytest.raises(urllib.error.URLError):
        ff.fetch(tmp_path / "fonts", cache=cache, allowlist=data)
    assert len(calls) == len(waited) + 1 == 6
    assert 45 <= sum(waited) <= 90, "短时断网（约 1 分钟）撑得过去，又不会无限等"
    assert list(cache.iterdir()) == []
    assert not (tmp_path / "fonts/family/Face.ttf").exists()


def test_a_short_network_outage_is_waited_out(tmp_path, monkeypatch):
    """#2777：runner 有几十秒解析不了域名，恢复后照样下载、照样核 hash。"""
    content, clock = b"approved font bytes", [0.0]

    def flaky(url, *, timeout):
        if clock[0] < 25:
            raise urllib.error.URLError("nodename nor servname provided, or not known")
        return io.BytesIO(content)

    monkeypatch.setattr(ff.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(ff.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    target = tmp_path / "Face.otf"
    assert ff.download_verified("https://approved.example/f", target, digest(content)) == target
    assert target.read_bytes() == content


def test_download_hash_mismatch_is_not_retried_or_published(tmp_path, approved, monkeypatch):
    data, _archive, _requests = approved
    calls = []

    def tampered(url, *, timeout):
        calls.append(url)
        return io.BytesIO(b"wrong downloaded bytes")

    monkeypatch.setattr(ff.urllib.request, "urlopen", tampered)
    with pytest.raises(ff.HashMismatch):
        ff.fetch(tmp_path / "fonts", cache=tmp_path / "cache", allowlist=data)
    assert len(calls) == 1
    assert list((tmp_path / "cache").iterdir()) == []


@pytest.mark.parametrize("member", ["face", "license"])
def test_trusted_archive_hash_cannot_replace_individual_member_hashes(tmp_path, approved, member):
    data, archive, requests = approved
    data = copy.deepcopy(data)
    if member == "face":
        data["faces"]["face"]["sha256"] = digest(b"different approved face")
    else:
        data["license_files"]["family/LICENSE"]["file_sha256"] = digest(
            b"different approved license"
        )
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "fonts.tar.gz").write_bytes(archive)
    with pytest.raises(ff.HashMismatch):
        ff.fetch(tmp_path / "fonts", cache=cache, allowlist=data)
    assert requests == []
    assert ff.check(tmp_path / "fonts", data)


def test_archive_symlink_member_is_refused_even_with_a_matching_archive_hash(tmp_path, approved):
    data, _archive, _requests = approved
    malicious = tar_bytes({"release/Face.ttf": b""}, symlink="release/Face.ttf")
    data["faces"]["face"]["source"]["sha256"] = digest(malicious)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "fonts.tar.gz").write_bytes(malicious)
    with pytest.raises(ValueError, match="不是普通文件"):
        ff.fetch(tmp_path / "fonts", cache=cache, allowlist=data)
    assert not (tmp_path / "outside").exists()
    assert not (tmp_path / "fonts/family/Face.ttf").exists()


@pytest.mark.parametrize("warm", [False, True])
def test_concurrent_jobs_keep_destinations_and_partial_writes_separate(tmp_path, approved, warm):
    data, archive, requests = approved
    shared = tmp_path / "immutable-restored-cache"
    if warm:
        shared.mkdir()
        (shared / "fonts.tar.gz").write_bytes(archive)

    def run_job(index):
        job = tmp_path / f"job-{index}"
        # Hosted cold jobs have distinct checkout/cache roots. Restored bytes are
        # immutable; even a shared warm archive is read-only throughout fetch.
        cache = shared if warm else job / "cache"
        ff.fetch(job / "fonts", cache=cache, allowlist=data)
        assert ff.check(job / "fonts", data) == []
        return (job / "fonts/family/LICENSE").read_bytes()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_job, range(4)))
    assert results == [b"approved OFL license text"] * 4
    assert len(requests) == (0 if warm else 4)
    assert not list(tmp_path.rglob("*.part"))


COMMIT = "523d033d6cb47f4a80c58a35753646f5c3608a78"
RAW = f"https://raw.githubusercontent.com/owner/repo/{COMMIT}/dir/Face.otf"
MIRROR = f"https://cdn.jsdelivr.net/gh/owner/repo@{COMMIT}/dir/Face.otf"


@pytest.mark.parametrize(
    "url",
    [
        "https://approved.example/fonts.tar.gz",
        "https://raw.githubusercontent.com/owner/repo/main/dir/Face.otf",
        f"https://raw.githubusercontent.com/owner/repo/{COMMIT}",
    ],
)
def test_only_files_pinned_to_a_full_commit_get_a_mirror(url):
    assert ff.candidate_urls(url) == (url,)


def _serve(monkeypatch, replies: dict[str, bytes | None]) -> list[str]:
    asked: list[str] = []

    def open_source(url, *, timeout):
        asked.append(url)
        if replies[url] is None:
            raise urllib.error.HTTPError(url, 503, "Backend.max_conn reached", None, None)
        return io.BytesIO(replies[url])

    monkeypatch.setattr(ff.urllib.request, "urlopen", open_source)
    monkeypatch.setattr(ff.time, "sleep", lambda _delay: None)
    return asked


def test_a_busy_source_falls_back_to_the_mirror(tmp_path, monkeypatch):
    font = b"approved font bytes"
    asked = _serve(monkeypatch, {RAW: None, MIRROR: font})
    out = ff.download_verified(RAW, tmp_path / "Face.otf", digest(font))
    assert out.read_bytes() == font
    assert asked == [RAW, MIRROR]


def test_the_mirror_is_not_asked_when_the_source_answers(tmp_path, monkeypatch):
    font = b"approved font bytes"
    asked = _serve(monkeypatch, {RAW: font, MIRROR: b"unused"})
    ff.download_verified(RAW, tmp_path / "Face.otf", digest(font))
    assert asked == [RAW]


def test_wrong_bytes_from_the_mirror_are_refused_without_retrying(tmp_path, monkeypatch):
    asked = _serve(monkeypatch, {RAW: None, MIRROR: b"other bytes"})
    with pytest.raises(ff.HashMismatch):
        ff.download_verified(RAW, tmp_path / "Face.otf", digest(b"approved font bytes"))
    assert asked == [RAW, MIRROR]
    assert list(tmp_path.iterdir()) == []


def test_both_sources_down_still_fails_after_the_same_number_of_attempts(tmp_path, monkeypatch):
    asked = _serve(monkeypatch, {RAW: None, MIRROR: None})
    with pytest.raises(urllib.error.HTTPError):
        ff.download_verified(RAW, tmp_path / "Face.otf", digest(b"x"))
    assert len(asked) == len(ff.RETRY_WAITS_S) + 1
