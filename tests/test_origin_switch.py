"""打开 Origin 工程默认关（1.1.0，维护者 2026-12-26）：关着时与 1.0.3 一样，当作不认识的文件。"""

from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import config

HELD_NOTES = Path(__file__).resolve().parents[1] / "docs" / "release-notes" / "held" / "origin"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("TAVOTTO_ORIGIN_PROJECTS")
    monkeypatch.setattr(m, "require_project", lambda: tmp_path)
    m.app.config["TESTING"] = True
    return m.app.test_client()


def test_off_by_default_and_only_explicit_values_turn_it_on(client, monkeypatch):
    assert client.get("/api/experiments").get_json()["origin_projects"] is False
    config.save({**config._defaults(), "experiments": {"origin_projects": "true"}})
    assert client.get("/api/experiments").get_json()["origin_projects"] is False
    config.save({**config._defaults(), "experiments": {"origin_projects": True}})
    assert client.get("/api/experiments").get_json()["origin_projects"] is True
    config.save(config._defaults())
    monkeypatch.setenv("TAVOTTO_ORIGIN_PROJECTS", "1")
    assert client.get("/api/experiments").get_json()["origin_projects"] is True


def test_origin_bytes_are_an_unknown_file_while_off(client, tmp_path):
    before = sorted(tmp_path.rglob("*"))
    for url, data in (
        ("/api/assets/import?name=a.opju", b"CPYUA 4.3811 178\n" + b"\0" * 64),
        ("/api/assets/import?name=a.opju&page=Graph1&origin_sha256=" + "0" * 64, b""),
    ):
        r = client.post(url, data=data)
        assert (r.status_code, r.get_json()["code"]) == (415, "asset_import_unsupported_type")
    assert sorted(tmp_path.rglob("*")) == before


def test_preview_and_native_copy_do_not_exist_while_off(client, monkeypatch):
    ask = lambda: (  # noqa: E731
        client.get("/api/assets/origin-preview/" + "0" * 64).status_code,
        client.post("/api/assets/origin-copy", json={}).status_code,
    )
    assert ask() == (404, 404)
    monkeypatch.setenv("TAVOTTO_ORIGIN_PROJECTS", "1")
    assert 404 not in ask()[1:]


def test_origin_bytes_reach_the_reader_when_on(client, monkeypatch):
    """同一段字节，开着时走 Origin 读取（内容残缺，按 Origin 的理由拒绝）。"""
    monkeypatch.setenv("TAVOTTO_ORIGIN_PROJECTS", "1")
    r = client.post("/api/assets/import?name=a.opju", data=b"CPYUA 4.3811 178\n" + b"\0" * 64)
    assert r.get_json()["code"] == "origin_import_unsupported"


def _forgotten_notes(folder):
    """入口默认开着时，还留在暂存目录里、没搬回 unreleased/ 的 Origin 说明片段。"""
    if not config.origin_projects_enabled():
        return []
    return sorted(p.name for p in folder.glob("*.md") if p.name != "README.md")


def test_held_origin_notes_return_once_origin_is_on_by_default(monkeypatch):
    """默认打开的那一版必须把说明收回来，否则用户看到了功能、更新日志里却没有。"""
    monkeypatch.delenv("TAVOTTO_ORIGIN_PROJECTS")  # 配置由 conftest 逐条隔离，这里即默认值
    left = _forgotten_notes(HELD_NOTES)
    assert not left, f"Origin 入口已默认打开，把这些片段搬回 docs/release-notes/unreleased/：{left}"


def test_held_origin_notes_guard_reports_only_when_on(tmp_path, monkeypatch):
    for name in ("README.md", "origin-x.md"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    monkeypatch.delenv("TAVOTTO_ORIGIN_PROJECTS")
    assert _forgotten_notes(tmp_path) == []
    monkeypatch.setenv("TAVOTTO_ORIGIN_PROJECTS", "1")
    assert _forgotten_notes(tmp_path) == ["origin-x.md"]
