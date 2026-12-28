"""`atomicio` 失败的对外 code（S1）：阶段 code 不变，HTTP 载荷按真实 errno 归因、不含路径、占位符有值。

守三件事：

1. **阶段不变**：`AtomicWriteError.code` 仍是 write / replace / mkdir / dir_fsync_failed——
   `retry_windows_replace`、`scriptbackup`、`envdiag` 靠它判断「replace 之前还是之后」；
   Windows 的 winerror 5/32/33 经**真实抛出点**（monkeypatch `os.replace`）仍会被重试；
2. **载荷归因**：ENOSPC → `disk_full`、EROFS/EACCES/EPERM → `folder_read_only`、
   winerror 32/33（以及 replace 阶段的 5）→ `file_locked`；`dir_fsync_failed` 不套「没存上」类说法；
3. **不泄路径、不留空占位符**：响应正文只有 `error` + `code`，不含绝对路径；文案里的 `{{…}}`
   必须是载荷真的给了的 params（现在一个都不给，所以文案里不许有）。
"""

from __future__ import annotations

import errno
import json
import os
import re
import sys
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import atomicio, documents

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "web" / "src" / "i18n" / "locales"


class _WinError(PermissionError):
    """POSIX 上给 `PermissionError` 补一个 `winerror`，模拟 Windows 的拒绝访问 / 占用。"""

    def __init__(self, winerror: int, name: str = "x") -> None:
        super().__init__(errno.EACCES, "denied", name)
        self.winerror = winerror


def _raise_in(monkeypatch, where: str, exc: OSError) -> None:
    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr(os, where, boom)


@pytest.mark.parametrize(
    ("where", "stage"),
    [("replace", "replace_failed"), ("fsync", "write_failed")],
)
def test_real_raise_points_keep_their_stage_code_and_never_carry_the_path(
    tmp_path, monkeypatch, where, stage
):
    target = tmp_path / "very-private-folder" / "doc.json"
    _raise_in(monkeypatch, where, OSError(errno.ENOSPC, "No space left on device", str(target)))
    with pytest.raises(atomicio.AtomicWriteError) as caught:
        atomicio.write_bytes(target, b"{}")
    err = caught.value
    assert err.code == stage  # 阶段不变
    assert err.public_code == "disk_full"
    payload = err.as_payload()
    assert payload == {"error": err.message, "code": "disk_full"}
    assert "very-private-folder" not in json.dumps(payload, ensure_ascii=False)
    assert str(tmp_path) not in err.message


@pytest.mark.parametrize(
    ("exc", "stage", "expected"),
    [
        (OSError(errno.ENOSPC, "full"), "write_failed", "disk_full"),
        (OSError(getattr(errno, "EDQUOT", errno.ENOSPC), "quota"), "mkdir_failed", "disk_full"),
        (OSError(errno.EROFS, "ro"), "write_failed", "folder_read_only"),
        (PermissionError(errno.EACCES, "denied"), "mkdir_failed", "folder_read_only"),
        (PermissionError(errno.EPERM, "denied"), "replace_failed", "folder_read_only"),
        (_WinError(32), "replace_failed", "file_locked"),
        (_WinError(33), "write_failed", "file_locked"),
        # winerror 5：replace 阶段（同目录临时文件刚写成功）= 目标被占着；更早的阶段 = 位置不让写
        (_WinError(5), "replace_failed", "file_locked"),
        (_WinError(5), "write_failed", "folder_read_only"),
        (_WinError(5), "mkdir_failed", "folder_read_only"),
        # 归不出原因的保留阶段 code
        (OSError(errno.EIO, "io"), "write_failed", "write_failed"),
        (OSError(errno.EIO, "io"), "replace_failed", "replace_failed"),
        # replace 已成功：目录项没落稳，换成「没存上」类的说法会撒谎，所以永远保留
        (OSError(errno.ENOSPC, "full"), "dir_fsync_failed", "dir_fsync_failed"),
        (PermissionError(errno.EACCES, "denied"), "dir_fsync_failed", "dir_fsync_failed"),
    ],
)
def test_public_code_follows_the_real_cause(exc, stage, expected):
    try:
        raise atomicio.AtomicWriteError(stage, "m", Path("x")) from exc
    except atomicio.AtomicWriteError as err:
        assert err.code == stage
        assert err.public_code == expected
        assert atomicio.classify_oserror(stage, exc) == expected


def test_without_a_cause_the_stage_code_is_kept():
    assert (
        atomicio.AtomicWriteError("replace_failed", "m", Path("x")).public_code == "replace_failed"
    )


def test_windows_sharing_violation_is_still_retried_through_the_real_replace(tmp_path, monkeypatch):
    """`retry_windows_replace` 判的是阶段（`replace_failed`）+ 真实 winerror；新 code 不许把它弄哑。"""
    target = tmp_path / "doc.json"
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        if str(dst) != str(target):  # 后台线程换别的文件，不算这次写入的
            return real_replace(src, dst)
        calls["n"] += 1
        if calls["n"] < 3:
            raise _WinError(32, str(dst))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(atomicio.time, "sleep", lambda _s: None)
    atomicio.retry_windows_replace(lambda: atomicio.write_bytes(target, b"ok"))
    assert calls["n"] == 3
    assert target.read_bytes() == b"ok"


def test_retry_gives_up_on_a_stage_that_is_not_replace(tmp_path, monkeypatch):
    target = tmp_path / "doc.json"
    _raise_in(monkeypatch, "fsync", _WinError(32, str(target)))
    sleeps = []
    monkeypatch.setattr(atomicio.time, "sleep", sleeps.append)
    with pytest.raises(atomicio.AtomicWriteError) as caught:
        atomicio.retry_windows_replace(lambda: atomicio.write_bytes(target, b"x"))
    assert caught.value.code == "write_failed" and sleeps == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 没有目录 fsync，这一步不存在")
def test_dir_fsync_failure_stays_dir_fsync_failed(tmp_path, monkeypatch):
    target = tmp_path / "doc.json"
    real_fsync = os.fsync

    def the_directory_fails(fd):
        if os.path.sameopenfile(fd, folder):  # 只认目标所在的目录，后台线程落别的盘不算
            raise OSError(errno.ENOSPC, "full")
        return real_fsync(fd)

    folder = os.open(tmp_path, os.O_RDONLY)
    monkeypatch.setattr(os, "fsync", the_directory_fails)
    with pytest.raises(atomicio.AtomicWriteError) as caught:
        atomicio.write_bytes(target, b"x")
    os.close(folder)
    assert caught.value.code == "dir_fsync_failed"
    assert caught.value.as_payload()["code"] == "dir_fsync_failed"
    assert target.read_bytes() == b"x"  # replace 已成功，内容已可见


# --- 反向断言：文案里的占位符，抛出点必须给 -------------------------------------------------


def _family_payloads(tmp_path) -> dict[str, dict]:
    """逐个 code 用**真实抛出点**造一份载荷（不手写 params）。"""
    out: dict[str, dict] = {}
    for code in atomicio.ERROR_CODES:
        if code == "non_finite_number":
            with pytest.raises(atomicio.AtomicWriteError) as caught:
                atomicio.dumps_json({"x": float("nan")})
        else:
            stage, cause = {
                "write_failed": ("write_failed", OSError(errno.EIO, "io")),
                "replace_failed": ("replace_failed", OSError(errno.EIO, "io")),
                "mkdir_failed": ("mkdir_failed", OSError(errno.EIO, "io")),
                "dir_fsync_failed": ("dir_fsync_failed", OSError(errno.EIO, "io")),
                "disk_full": ("write_failed", OSError(errno.ENOSPC, "full")),
                "folder_read_only": ("write_failed", PermissionError(errno.EACCES, "d")),
                "file_locked": ("replace_failed", _WinError(32)),
            }[code]
            with pytest.raises(atomicio.AtomicWriteError) as caught:
                try:
                    raise cause
                except OSError as exc:
                    raise atomicio.AtomicWriteError(stage, "m", tmp_path / "secret") from exc
        out[code] = caught.value.as_payload()
        assert out[code]["code"] == code, f"{code} 没有被真实抛出点报出来"
    return out


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_atomicio_family_texts_use_only_params_the_payload_carries(tmp_path, locale):
    table = json.loads((LOCALES / locale / "errors.json").read_text(encoding="utf-8"))["backend"]
    for code, payload in _family_payloads(tmp_path).items():
        given = set(payload.get("params", {}))
        used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", table[code]))
        assert used <= given, f"{locale} {code}：文案要 {used}，载荷只给了 {given}"
        assert "secret" not in json.dumps(payload, ensure_ascii=False), f"{code} 的载荷带了路径"


# --- HTTP：ENOSPC 保存 → 稳定 code、没有路径、没有原样占位符 ----------------------------------

PD = {
    "schema": 3,
    "project": {"id": "p", "name": "排版一"},
    "canvases": [
        {"id": "c1", "name": "Figure 1", "page": {"w": 10, "h": 10}, "objects": [], "guides": []}
    ],
    "activeCanvasId": "c1",
    "createdAt": 0,
    "updatedAt": 1,
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    m.reset_projects()
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "data_layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "data_layouts" / documents.AUTOSAVE_DIRNAME)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "userdata"))
    m.app.config["TESTING"] = True
    project = tmp_path / "private-proj"
    project.mkdir()
    yield m.app.test_client(), project, tmp_path
    m.reset_projects()


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (OSError(errno.ENOSPC, "No space left on device"), "disk_full"),
        (_WinError(32), "file_locked"),
        (OSError(errno.EIO, "io"), "replace_failed"),
    ],
)
def test_project_save_failure_payload_is_stable_and_path_free(env, monkeypatch, exc, code):
    client, project, tmp_path = env
    pj = m.open_project(str(project))["id"]
    real_replace = os.replace

    def fail_only_the_document(src, dst):
        if str(dst).endswith(".json") and "tavottofile" in str(dst):
            raise exc
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_only_the_document)
    r = client.post(
        "/api/layouts/排版一?target=project&base_revision=" + m.REVISION_ABSENT,
        json=PD,
        headers={"X-Tavotto-Project": pj},
    )
    assert r.status_code == 500, r.get_json()
    body = r.get_json()
    assert body["code"] == code
    assert "params" not in body
    assert "private-proj" not in json.dumps(body, ensure_ascii=False)
    assert str(tmp_path) not in json.dumps(body, ensure_ascii=False)


def test_log_reason_has_stage_errno_winerror_but_no_path_or_os_text():
    """设备密钥等写失败的日志原因（TVM-VCKA）：阶段码 + errno 名 + winerror，不含路径与系统说明原文。"""
    from tavotto.engine import atomicio as _aio

    cause = PermissionError(13, "Access is denied", "/home/someone/secret/device.key")
    cause.winerror = 5
    try:
        raise _aio.AtomicWriteError(
            "replace_failed", "替换失败", Path("/home/someone/secret/device.key")
        ) from cause
    except _aio.AtomicWriteError as exc:
        text = _aio.log_reason(exc)
    assert text == "replace_failed EACCES winerror=5"
    assert _aio.log_reason(FileNotFoundError(2, "nope", "/x/y")) == "FileNotFoundError ENOENT"
    assert _aio.log_reason(OSError("bare")) == "OSError"
