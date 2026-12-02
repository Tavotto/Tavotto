"""`scripts/ci/windows_pe_signing.py` 的看护（ADR 0228：Windows 安装树里每一个 PE 都要有签名）。

盘点用测试里现造的最小 PE 字节（不依赖任何真二进制）；`sign` / `warm` / `sign-one` 用一个假的
ssign（记录调用、给文件补上证书表）；`verify` 只测拆出来的判定函数与 PowerShell 输出解析——
真的 Get-AuthenticodeSignature 只在 Windows runner 上跑（desktop-tauri.yml 的验签两步）。
"""

from __future__ import annotations

import importlib.util
import json
import os
import struct
import sys
import textwrap
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "windows_pe_signing.py"

_spec = importlib.util.spec_from_file_location("windows_pe_signing", SCRIPT)
wps = importlib.util.module_from_spec(_spec)
sys.modules["windows_pe_signing"] = wps
_spec.loader.exec_module(wps)

OWN = "CN=Example Signer, O=Example Signer, L=Somewhere, C=PL"
PSF = "CN=Python Software Foundation, O=Python Software Foundation, L=Beaverton, S=Oregon, C=US"
MS = "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"
TS = "CN=Certum Timestamp 2026, O=Asseco Data Systems S.A., C=PL"


# ── 现造最小 PE ──────────────────────────────────────────────────────────────


def make_pe(
    *, bits: int = 64, cert: bytes = b"", overlay: bytes = b"", section: bytes = b"\x90" * 512
) -> bytes:
    """MZ 头 + PE 签名 + COFF + 可选头（16 项数据目录）+ 1 个节 + 节数据 [+ 尾部数据][+ 证书表]。"""
    lfanew = 0x40
    opt_size = 224 if bits == 32 else 240
    dd_off = 96 if bits == 32 else 112
    headers_end = lfanew + 24 + opt_size + 40
    raw_ptr = (headers_end + 0x1FF) // 0x200 * 0x200
    mz = bytearray(64)
    mz[0:2] = b"MZ"
    struct.pack_into("<I", mz, 0x3C, lfanew)
    coff = struct.pack("<HHIIIHH", 0x8664 if bits == 64 else 0x14C, 1, 0, 0, 0, opt_size, 0x22)
    opt = bytearray(opt_size)
    struct.pack_into("<H", opt, 0, 0x20B if bits == 64 else 0x10B)
    struct.pack_into("<I", opt, dd_off - 4, 16)  # NumberOfRvaAndSizes
    sect = bytearray(40)
    sect[0:5] = b".text"
    struct.pack_into("<II", sect, 16, len(section), raw_ptr)
    body = bytearray(mz + b"PE\0\0" + coff + opt + sect)
    body += b"\0" * (raw_ptr - len(body))
    body += section + overlay
    if cert:
        cert_off = len(body)
        body += cert
        struct.pack_into("<II", body, lfanew + 24 + dd_off + 4 * 8, cert_off, len(cert))
    return bytes(body)


def write(root: Path, rel: str, data: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# ── 盘点 ────────────────────────────────────────────────────────────────────


def _say(text: str) -> None:
    """把诊断行写到真实 stdout，非 ASCII 一律转义。

    托管 Windows runner 的 stdout 是 cp1252：`capsys.disabled()` 下直接 print 中文（或简体中文系统上的签名者主题、
    路径）会以 UnicodeEncodeError 收场——断言还没跑，用例就红了（#2504 的合并组就是这样被踢的；Lab 的控制台是
    UTF-8，所以那里看不出来）。"""
    sys.stdout.write(text.encode("ascii", "backslashreplace").decode("ascii") + "\n")


def test_say_survives_a_cp1252_stdout(monkeypatch):
    """`_say` 的看护：英文区域的 Windows runner 上 stdout 是 cp1252，中文与简体中文系统的签名者主题都要能写出去。"""
    import io

    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict"))
    _say("[必跑] 样本 CN=万佳奇, S=湖北省")
    sys.stdout.flush()
    out = raw.getvalue().decode("ascii")
    assert out.startswith("[\\u5fc5\\u8dd1]") and "CN=" in out and out.endswith("\n")


def test_inventory_reads_bytes_not_extensions(tmp_path):
    write(tmp_path, "a/core.pyd", make_pe(bits=64))
    write(tmp_path, "a/legacy.dll", make_pe(bits=32))
    write(tmp_path, "signed.dll", make_pe(cert=b"\x08\0\0\0\0\x02\x02\0" + b"x" * 24))
    write(tmp_path, "launcher.exe", make_pe(overlay=b"#!python\nPK" + b"z" * 300))
    write(tmp_path, "no_ext_binary", make_pe())
    write(tmp_path, "fake.exe", b"not a PE at all")
    write(tmp_path, "dos_only.exe", b"MZ" + b"\0" * 200)  # e_lfanew = 0：DOS 程序，不是 PE
    write(tmp_path, "readme.txt", b"MZ but tiny")
    pes = {p.rel: p for p in wps.inventory(tmp_path)}
    assert set(pes) == {"a/core.pyd", "a/legacy.dll", "signed.dll", "launcher.exe", "no_ext_binary"}
    assert pes["a/core.pyd"].bits == 64 and not pes["a/core.pyd"].signed
    assert pes["a/legacy.dll"].bits == 32 and not pes["a/legacy.dll"].signed
    assert pes["signed.dll"].signed and pes["signed.dll"].overlay == 0
    assert pes["launcher.exe"].overlay == len(b"#!python\nPK") + 300
    assert not any(p.malformed for p in pes.values())


def test_signed_pe_with_overlay_counts_only_the_bytes_outside_the_certificate(tmp_path):
    write(tmp_path, "x.exe", make_pe(overlay=b"A" * 100, cert=b"C" * 64))
    (pe,) = wps.inventory(tmp_path)
    assert pe.signed and pe.overlay == 100


def test_truncated_pe_is_reported_not_skipped(tmp_path):
    whole = make_pe()
    write(tmp_path, "cut_opt.dll", whole[: 0x40 + 24 + 50])  # 可选头截断
    write(tmp_path, "cut_sections.dll", whole[: 0x40 + 24 + 240 + 10])  # 节表截断
    bad = write(tmp_path, "cert_past_end.dll", make_pe(cert=b"C" * 64))
    bad.write_bytes(bad.read_bytes()[:-10])  # 证书表越过文件末尾
    pes = {p.rel: p for p in wps.inventory(tmp_path)}
    assert set(pes) == {"cut_opt.dll", "cut_sections.dll", "cert_past_end.dll"}
    assert all(p.malformed for p in pes.values()), pes


def test_inventory_json_and_counts(tmp_path, capsys):
    write(tmp_path, "a.dll", make_pe())
    write(tmp_path, "b.dll", make_pe(cert=b"C" * 16))
    assert wps.main(["inventory", str(tmp_path), "--json"]) == 0
    out = capsys.readouterr()
    rows = json.loads(out.out)
    assert [(r["rel"], r["signed"]) for r in rows] == [("a.dll", False), ("b.dll", True)]
    assert "PE 2 个：带内嵌签名 1、未签名 1、头部异常 0" in out.err


def test_inventory_refuses_a_missing_root(tmp_path):
    with pytest.raises(SystemExit, match="根目录不存在"):
        wps.main(["inventory", str(tmp_path / "nope")])


# ── 假 ssign ────────────────────────────────────────────────────────────────

_FAKE_SSIGN = textwrap.dedent(
    """
    import json, os, struct, sys
    log = os.environ["FAKE_SSIGN_LOG"]
    args = sys.argv[1:]
    files, i = [], 0
    while i < len(args):
        if args[i] in ("--name", "--url"):
            i += 2
            continue
        files.append(args[i])
        i += 1
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "argv": args,
            "files": files,
            "env": {k: os.environ.get(k) for k in (
                "XDG_RUNTIME_DIR", "CERTUM_EMAIL", "CERTUM_TOKEN", "CERTUM_OTP")},
        }) + "\\n")
    rt = os.environ.get("XDG_RUNTIME_DIR")
    if rt:
        os.makedirs(os.path.join(rt, "ssign"), exist_ok=True)
        with open(os.path.join(rt, "ssign", "session.json"), "w") as fh:
            fh.write("{}")
    fail_on = os.environ.get("FAKE_SSIGN_FAIL_ON", "")
    for f in files:
        if fail_on and os.path.basename(f) == fail_on:
            print("simulated failure for " + os.environ.get("CERTUM_EMAIL", ""), file=sys.stderr)
            sys.exit(3)
        data = bytearray(open(f, "rb").read())
        lf = struct.unpack_from("<I", data, 0x3C)[0]
        magic = struct.unpack_from("<H", data, lf + 24)[0]
        dd = lf + 24 + (96 if magic == 0x10B else 112) + 4 * 8
        if struct.unpack_from("<II", data, dd)[1]:
            print("file already has a signature", file=sys.stderr)
            sys.exit(4)
        if os.environ.get("FAKE_SSIGN_NOOP"):
            continue
        off = len(data)
        data += b"FAKESIG!" * 4
        struct.pack_into("<II", data, dd, off, 32)
        open(f, "wb").write(bytes(data))
    sys.exit(0)
    """
)


class _FakeSsign(str):
    """假 ssign 的路径（str 子类，直接当 `--ssign` 的值用）+ `calls()` 读它记下的调用。"""

    calls: object


@pytest.fixture
def fake_ssign(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    script = tools / "fake_ssign.py"
    script.write_text(_FAKE_SSIGN, encoding="utf-8")
    if os.name == "nt":
        exe = tools / "fake_ssign.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = tools / "fake_ssign"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    log = tmp_path / "ssign.log"
    monkeypatch.setenv("FAKE_SSIGN_LOG", str(log))
    for k in ("FAKE_SSIGN_FAIL_ON", "FAKE_SSIGN_NOOP", "CERTUM_TOKEN", "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(k, raising=False)

    def calls() -> list[dict]:
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    fake = _FakeSsign(str(exe))
    fake.calls = calls
    return fake


def _tree(root: Path, n_unsigned: int, n_signed: int = 0) -> None:
    for i in range(n_unsigned):
        write(root, f"pkg/m{i:03d}.pyd", make_pe())
    for i in range(n_signed):
        write(root, f"up/s{i}.dll", make_pe(cert=b"C" * 16))
    write(root, "pkg/data.bin", b"\0" * 100)


def test_sign_batches_skips_signed_and_rechecks(tmp_path, fake_ssign, monkeypatch):
    root = tmp_path / "dist"
    _tree(root, 25, n_signed=3)
    monkeypatch.setenv("CERTUM_EMAIL", "who@example.invalid")
    monkeypatch.setenv("CERTUM_OTP", "seed")
    limit = len(str(fake_ssign)) + 3 + len(str(root / "pkg/m000.pyd")) * 6
    rc = wps.main(
        ["sign", str(root), "--ssign", str(fake_ssign), "--name", "N", "--url", "U"]
        + ["--max-cmdline", str(limit)]
    )
    assert rc == 0
    calls = fake_ssign.calls()
    assert len(calls) > 1, "命令行上限压低后必须分批"
    signed_files = [Path(f).name for c in calls for f in c["files"]]
    assert sorted(signed_files) == [f"m{i:03d}.pyd" for i in range(25)], (
        "已带签名的不碰、未签的一个不漏"
    )
    for c in calls:
        assert c["argv"][-4:] == ["--name", "N", "--url", "U"]
        assert "seed" not in c["argv"] and "--otp" not in c["argv"], "种子只走环境变量"
        assert c["env"]["CERTUM_OTP"] == "seed"
    assert all(p.signed for p in wps.inventory(root))


def test_sign_failure_in_one_batch_fails_the_whole_run(tmp_path, fake_ssign, monkeypatch, capsys):
    root = tmp_path / "dist"
    _tree(root, 6)
    monkeypatch.setenv("FAKE_SSIGN_FAIL_ON", "m003.pyd")
    rc = wps.main(["sign", str(root), "--ssign", str(fake_ssign), "--max-cmdline", "1"])
    assert rc == 1
    assert "第 4 批失败" in capsys.readouterr().out
    assert len(fake_ssign.calls()) == 4, "一批失败后不再跑后面的批次"


def test_sign_rechecks_the_tree_after_ssign_says_ok(tmp_path, fake_ssign, monkeypatch, capsys):
    root = tmp_path / "dist"
    _tree(root, 2)
    monkeypatch.setenv("FAKE_SSIGN_NOOP", "1")
    rc = wps.main(["sign", str(root), "--ssign", str(fake_ssign)])
    out = capsys.readouterr().out
    assert rc == 1 and "签完复盘仍有 2 个 PE 没有内嵌签名" in out, out


def test_sign_refuses_malformed_pe(tmp_path, fake_ssign):
    root = tmp_path / "dist"
    write(root, "bad.dll", make_pe()[:200])
    assert wps.main(["sign", str(root), "--ssign", str(fake_ssign)]) == 1
    assert fake_ssign.calls() == []


def test_batches_respect_the_limit():
    paths = [f"C:/x/{i:04d}.pyd" for i in range(100)]
    groups = wps.batches(paths, fixed_len=50, limit=50 + 3 * (len(paths[0]) + 3))
    assert [len(g) for g in groups] == [3] * 33 + [1]
    assert [p for g in groups for p in g] == paths


# ── warm（S2）与 sign-one ───────────────────────────────────────────────────


def _warm(tmp_path, fake_ssign, monkeypatch) -> Path:
    probe = write(tmp_path, "probe/tavotto-workerd.exe", make_pe())
    session = tmp_path / "session"
    monkeypatch.setenv("CERTUM_EMAIL", "who@example.invalid")
    monkeypatch.setenv("CERTUM_OTP", "seed")
    rc = wps.main(
        ["warm", "--ssign", str(fake_ssign), "--session-dir", str(session), "--probe", str(probe)]
        + ["--name", "Prod", "--url", "https://example.invalid"]
    )
    assert rc == 0
    assert not wps.read_pe(probe, "p").signed, "签的是一次性副本，原件不动"
    (call,) = fake_ssign.calls()
    assert call["env"]["XDG_RUNTIME_DIR"] == str(session)
    monkeypatch.delenv("CERTUM_OTP")
    monkeypatch.delenv("CERTUM_EMAIL")
    return session


def test_warm_requires_the_seed_in_its_own_env(tmp_path, fake_ssign, monkeypatch):
    probe = write(tmp_path, "p.exe", make_pe())
    monkeypatch.delenv("CERTUM_OTP", raising=False)
    monkeypatch.setenv("CERTUM_EMAIL", "who@example.invalid")
    with pytest.raises(SystemExit, match="CERTUM_OTP"):
        wps.main(
            ["warm", "--ssign", str(fake_ssign), "--session-dir", str(tmp_path / "s")]
            + ["--probe", str(probe)]
        )


def test_sign_one_skips_an_already_signed_file_without_a_session(tmp_path, monkeypatch, capsys):
    target = write(tmp_path, "Tavotto.exe", make_pe(cert=b"C" * 16))
    monkeypatch.delenv(wps.SESSION_DIR_ENV, raising=False)
    monkeypatch.delenv(wps.SSIGN_EXE_ENV, raising=False)
    assert wps.main(["sign-one", str(target)]) == 0
    assert "已带内嵌签名，跳过" in capsys.readouterr().out


def test_sign_one_refuses_without_a_session(tmp_path, monkeypatch, fake_ssign, capsys):
    target = write(tmp_path, "uninstall.exe", make_pe())
    monkeypatch.delenv(wps.SESSION_DIR_ENV, raising=False)
    monkeypatch.setenv(wps.SSIGN_EXE_ENV, str(fake_ssign))
    assert wps.main(["sign-one", str(target)]) == 1
    assert "签名会话没预热" in capsys.readouterr().out
    assert fake_ssign.calls() == []


def test_sign_one_refuses_when_the_session_cache_was_cleaned(tmp_path, monkeypatch, fake_ssign):
    session = _warm(tmp_path, fake_ssign, monkeypatch)
    (session / "ssign" / "session.json").unlink()
    target = write(tmp_path, "x.exe", make_pe())
    monkeypatch.setenv(wps.SESSION_DIR_ENV, str(session))
    monkeypatch.setenv(wps.SSIGN_EXE_ENV, str(fake_ssign))
    assert wps.main(["sign-one", str(target)]) == 1
    assert len(fake_ssign.calls()) == 1, "只有预热那一次"


def test_sign_one_uses_the_cached_session_with_a_placeholder_token(
    tmp_path, monkeypatch, fake_ssign
):
    session = _warm(tmp_path, fake_ssign, monkeypatch)
    target = write(tmp_path, "bundle/Tavotto.exe", make_pe())
    monkeypatch.setenv(wps.SESSION_DIR_ENV, str(session))
    monkeypatch.setenv(wps.SSIGN_EXE_ENV, str(fake_ssign))
    monkeypatch.setenv("CERTUM_OTP", "leaked-seed")  # 就算环境里混进了种子，也不许交给 ssign
    assert wps.main(["sign-one", str(target)]) == 0
    call = fake_ssign.calls()[-1]
    assert call["files"] == [str(target)]
    assert call["argv"] == [str(target), "--name", "Prod", "--url", "https://example.invalid"]
    assert call["env"] == {
        "XDG_RUNTIME_DIR": str(session),
        "CERTUM_EMAIL": "who@example.invalid",
        "CERTUM_TOKEN": wps.PLACEHOLDER_TOKEN,
        "CERTUM_OTP": None,
    }
    assert wps.read_pe(target, "t").signed


def test_sign_one_failure_does_not_print_the_email(tmp_path, monkeypatch, fake_ssign, capsys):
    session = _warm(tmp_path, fake_ssign, monkeypatch)
    capsys.readouterr()
    target = write(tmp_path, "boom.exe", make_pe())
    monkeypatch.setenv(wps.SESSION_DIR_ENV, str(session))
    monkeypatch.setenv(wps.SSIGN_EXE_ENV, str(fake_ssign))
    monkeypatch.setenv("FAKE_SSIGN_FAIL_ON", "boom.exe")
    assert wps.main(["sign-one", str(target)]) == 1
    out = capsys.readouterr()
    assert "who@example.invalid" not in out.out + out.err
    assert "<邮箱>" in out.err


def test_sign_one_env_strips_every_certum_variable():
    env = wps.sign_one_env(
        {"PATH": "p", "CERTUM_OTP": "s", "certum_email": "x", "CERTUM_TOKEN": "t"}, "D", "e"
    )
    assert env == {
        "PATH": "p",
        "XDG_RUNTIME_DIR": "D",
        "CERTUM_EMAIL": "e",
        "CERTUM_TOKEN": wps.PLACEHOLDER_TOKEN,
    }


# ── verify 的判定 ───────────────────────────────────────────────────────────


def _pe(rel: str, signed: bool = True) -> wps.PEInfo:
    return wps.PEInfo(rel, 64, signed, 0)


def _rec(
    rel: str,
    signer: str = OWN,
    ts: str = TS,
    status: str = "Valid",
    kind: str = "Authenticode",
    embedded_status: str | None = None,
    embedded_signer: str = "",
):
    return wps.SigRecord(rel, status, signer, ts, "", kind, embedded_status, embedded_signer)


#: 目录的签名者（Get-AuthenticodeSignature 在 Catalog 时报的是它，不是内嵌签名的签名者）
MS_CATALOG = "CN=Microsoft Windows, O=Microsoft Corporation, L=Redmond, S=Washington, C=US"


def test_judge_passes_own_and_upstream_and_counts_by_signer():
    pes = [_pe("a.pyd"), _pe("b.pyd"), _pe("python313.dll"), _pe("vcruntime140.dll")]
    recs = [
        _rec("a.pyd"),
        _rec("b.pyd"),
        _rec("python313.dll", PSF, ""),
        _rec("vcruntime140.dll", MS),
    ]
    v = wps.judge(pes, recs, OWN, min_own=2)
    assert v.ok, v.failures
    assert v.own == 2
    assert v.by_signer == Counter({OWN: 2, PSF: 1, MS: 1})


def test_judge_rejects_valid_signer_outside_the_closed_set():
    v = wps.judge([_pe("x.dll")], [_rec("x.dll", "CN=Someone Else, O=Someone Else, C=US")], OWN, 0)
    assert not v.ok and "不在期望主题与上游闭集里" in v.failures[0]


def test_judge_rejects_own_signature_without_timestamp():
    v = wps.judge([_pe("x.dll")], [_rec("x.dll", OWN, "")], OWN, 0)
    assert not v.ok and "没有时间戳" in v.failures[0]


def test_judge_rejects_non_valid_status():
    v = wps.judge([_pe("x.exe")], [_rec("x.exe", status="HashMismatch")], OWN, 0)
    assert not v.ok and "HashMismatch" in v.failures[0]


def test_judge_rejects_a_catalog_valid_file_without_embedded_signature():
    v = wps.judge([_pe("x.dll", signed=False)], [_rec("x.dll", MS, kind="Catalog")], OWN, 0)
    assert not v.ok and "没有内嵌签名" in v.failures[0]


def test_judge_accepts_an_upstream_original_that_windows_reports_by_catalog():
    """首次真签演练（2026-12-02）：构建机装着同一份微软运行库，Windows 对 VCRUNTIME140.dll 报的类型是
    Catalog，而文件字节里带着微软的内嵌签名。这是上游原件，随文件走的是内嵌签名——放行。"""
    rec = _rec(
        "VCRUNTIME140.dll", MS_CATALOG, kind="Catalog", embedded_status="Valid", embedded_signer=MS
    )
    v = wps.judge([_pe("VCRUNTIME140.dll")], [rec], OWN, 0)
    assert v.ok, v.failures
    assert v.by_signer == Counter({MS: 1}), "计数记在内嵌签名者名下，不是目录的签名者"


def test_judge_rejects_our_own_signature_when_windows_judges_by_catalog():
    """本项目签的文件必须由内嵌签名判 Valid：报成 Catalog 说明 Windows 认的不是我们嵌进去的那份。"""
    rec = _rec("x.pyd", OWN, kind="Catalog", embedded_status="Valid", embedded_signer=OWN)
    v = wps.judge([_pe("x.pyd")], [rec], OWN, 0)
    assert not v.ok and "Catalog" in v.failures[0] and "不在上游闭集" in v.failures[0]


def test_judge_rejects_a_catalog_verdict_from_outside_the_closed_set():
    v = wps.judge(
        [_pe("x.dll")],
        [
            _rec(
                "x.dll",
                "CN=Someone Else, O=Someone Else, C=US",
                kind="Catalog",
                embedded_status="Valid",
                embedded_signer="CN=Someone Else, O=Someone Else, C=US",
            )
        ],
        OWN,
        0,
    )
    assert not v.ok and "Catalog" in v.failures[0] and "内嵌签名者不在上游闭集" in v.failures[0]


def test_judge_rejects_a_catalog_verdict_whose_embedded_signature_is_invalid():
    """Codex P1：目录只证明映像哈希，证书表坏了它照样 Valid——到用户机器上就是签名无效。"""
    rec = _rec(
        "VCRUNTIME140.dll",
        MS_CATALOG,
        kind="Catalog",
        embedded_status="0x80096010",
        embedded_signer=MS,
    )
    v = wps.judge([_pe("VCRUNTIME140.dll")], [rec], OWN, 0)
    assert not v.ok and "内嵌签名无效（0x80096010）" in v.failures[0]


def test_judge_rejects_a_catalog_verdict_whose_embedded_signer_is_outside_the_closed_set():
    """目录的签名者是微软，内嵌签名者却是别人：以随文件走的那份为准。"""
    rec = _rec(
        "x.dll",
        MS_CATALOG,
        kind="Catalog",
        embedded_status="Valid",
        embedded_signer="CN=Someone Else, O=Someone Else, C=US",
    )
    v = wps.judge([_pe("x.dll")], [rec], OWN, 0)
    assert not v.ok and "内嵌签名者不在上游闭集" in v.failures[0]
    rec = _rec("x.dll", MS_CATALOG, kind="Catalog", embedded_status="Valid", embedded_signer="")
    assert not wps.judge([_pe("x.dll")], [rec], OWN, 0).ok, "取不到内嵌签名者也拒绝"


@pytest.mark.parametrize("missing", [None, ""])
def test_judge_rejects_a_catalog_verdict_without_the_embedded_check(missing):
    """旧格式记录 / P/Invoke 失败：没拿到内嵌判定 = 拒绝（fail-closed）。"""
    rec = _rec("VCRUNTIME140.dll", MS, kind="Catalog", embedded_status=missing, embedded_signer=MS)
    v = wps.judge([_pe("VCRUNTIME140.dll")], [rec], OWN, 0)
    assert not v.ok and "没拿到内嵌签名的独立判定" in v.failures[0]


def test_judge_zero_pes_is_not_a_pass():
    v = wps.judge([], [], OWN, min_own=0)
    assert not v.ok and any("一个 PE 都没盘点到" in f for f in v.failures)


def test_judge_enforces_the_floor_of_own_signatures():
    pes = [_pe("python313.dll")]
    v = wps.judge(pes, [_rec("python313.dll", PSF)], OWN, min_own=1)
    assert not v.ok and "低于下限 1" in v.failures[-1]


def test_judge_rejects_missing_or_extra_records_and_empty_expectation():
    v = wps.judge([_pe("a.dll"), _pe("b.dll")], [_rec("a.dll"), _rec("c.dll")], OWN, 0)
    assert not v.ok
    assert any("b.dll：没有拿到 Windows 的判定" in f for f in v.failures)
    assert any("c.dll：判定里有、盘点里没有" in f for f in v.failures)
    v = wps.judge([_pe("a.dll")], [_rec("a.dll")], "", 0)
    assert not v.ok and "没有期望的签名者主题" in v.failures[0]


def test_judge_rejects_malformed_pe():
    bad = wps.PEInfo("x.dll", 64, False, 0, "节表截断")
    v = wps.judge([bad], [_rec("x.dll")], OWN, 0)
    assert not v.ok and "PE 头部异常" in v.failures[0]


def test_exemption_covers_only_named_unsigned_files_and_must_not_go_stale():
    ex = {"$PLUGINSDIR/nsExec.dll": "why"}
    unsigned = _pe("$PLUGINSDIR/nsExec.dll", signed=False)
    not_signed = _rec("$PLUGINSDIR/nsExec.dll", "", "", status="NotSigned")
    # 内层（不带豁免）：未签名就红
    assert not wps.judge([_pe("a"), unsigned], [_rec("a"), not_signed], OWN, 1).ok
    # 安装树带豁免：放行且记下
    v = wps.judge([_pe("a"), unsigned], [_rec("a"), not_signed], OWN, 1, ex)
    assert v.ok and v.exempted == ["$PLUGINSDIR/nsExec.dll"], v.failures
    # 豁免只认 NotSigned：签名坏了照样红
    broken = _rec("$PLUGINSDIR/nsExec.dll", OWN, TS, status="HashMismatch")
    assert not wps.judge(
        [_pe("a"), _pe("$PLUGINSDIR/nsExec.dll")], [_rec("a"), broken], OWN, 1, ex
    ).ok
    # 点名的文件已经签了 / 不在树里：豁免过期，红
    v = wps.judge(
        [_pe("a"), _pe("$PLUGINSDIR/nsExec.dll")],
        [_rec("a"), _rec("$PLUGINSDIR/nsExec.dll")],
        OWN,
        1,
        ex,
    )
    assert not v.ok and "已经带签名" in v.failures[0]
    v = wps.judge([_pe("a")], [_rec("a")], OWN, 1, ex)
    assert not v.ok and "不在这棵树里" in v.failures[0]


def test_the_shipped_exemptions_all_carry_a_reason():
    assert wps.UNSIGNED_EXEMPTIONS, "豁免表空了就把 --installer-tree 的豁免逻辑一起删掉"
    for rel, why in wps.UNSIGNED_EXEMPTIONS.items():
        assert "/" in rel and not rel.startswith("/") and "\\" not in rel, rel
        assert len(why) > 20, rel


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        (PSF, "Python Software Foundation"),
        # openssl 的写法（顺序相反、ST=）也认得出是同一张
        (
            "C=US, ST=Oregon, L=Beaverton, O=Python Software Foundation, CN=Python Software Foundation",
            "Python Software Foundation",
        ),
        (MS, "Microsoft Corporation"),
        (
            "CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation, "
            "L=Redmond, S=Washington, C=US",
            "Microsoft Windows Software Compatibility Publisher",
        ),
        # O 对不上（自称 Microsoft 的别家证书）不算
        ("CN=Microsoft Corporation, O=Evil Ltd, C=US", None),
        ("CN=Python Software Foundation, O=Python Software Foundation, C=GB", None),
        ("", None),
    ],
)
def test_upstream_closed_set_matches_parsed_attributes(subject, expected):
    rule = wps.upstream_match(subject)
    assert (rule["CN"] if rule else None) == expected


def test_parse_subject_handles_quoted_values():
    attrs = wps.parse_subject('CN="Acme, Inc.", O="Acme, Inc.", S=Mazowieckie, C=PL')
    assert attrs == {"CN": "Acme, Inc.", "O": "Acme, Inc.", "S": "Mazowieckie", "C": "PL"}


def test_every_upstream_rule_names_cn_o_c_and_a_reason():
    for rule in wps.UPSTREAM_PUBLISHERS:
        assert {"CN", "O", "C", "why"} <= set(rule), rule


def test_parse_ps_output_relativises_and_accepts_a_single_object(tmp_path):
    root = tmp_path / "tree"
    row = {
        "path": str(root / "$PLUGINSDIR" / "System.dll"),
        "status": "Valid",
        "signer": OWN,
        "timestamper": TS,
        "message": "ok",
        "kind": "Authenticode",
    }
    catalog = dict(row, kind="Catalog", embedded_status="Valid", embedded_signer=MS)
    (crec,) = wps.parse_ps_output(json.dumps(catalog), root)
    assert (crec.embedded_status, crec.embedded_signer) == ("Valid", MS)
    (old,) = wps.parse_ps_output(json.dumps(row), root)
    assert old.embedded_status is None, "旧格式（没有这两个字段）必须解析成「没采到」"
    recs = wps.parse_ps_output("\ufeff" + json.dumps(row), root)
    assert recs == [wps.SigRecord("$PLUGINSDIR/System.dll", "Valid", OWN, TS, "ok", "Authenticode")]
    assert len(wps.parse_ps_output(json.dumps([row, row]), root)) == 2
    with pytest.raises(ValueError):
        wps.parse_ps_output('"oops"', root)


def test_ps_script_checks_the_embedded_signature_without_catalogs():
    ps, cs = wps._EMBEDDED_PS_SCRIPT, wps._WVT_CSHARP
    assert "[TavottoWvt]::Verify($p)" in ps
    assert "CreateFromSignedFile($p)" in ps and "embedded_status = $es" in ps
    assert cs in ps, "P/Invoke 定义原样编进那段 PowerShell"
    assert "00AAC56B-CD44-11d0-8CC2-00C04FC295EE" in cs, "WINTRUST_ACTION_GENERIC_VERIFY_V2"
    for line in (
        "d.dwUnionChoice = 1;",  # WTD_CHOICE_FILE：不查目录
        "d.dwUIChoice = 2;",
        "d.fdwRevocationChecks = 0;",
        "d.dwProvFlags = 0x1000;",
        "d.dwStateAction = 2;",
    ):
        assert line in cs, line
    assert "signtool" not in ps.lower()


def test_parse_embedded_output_and_empty_fields_mean_not_collected():
    rows = [
        {"path": "C:/t/a.dll", "embedded_status": "Valid", "embedded_signer": MS},
        {"path": "C:/t/b.dll", "embedded_status": "", "embedded_signer": None},
    ]
    assert wps.parse_embedded_output("\ufeff" + json.dumps(rows)) == {
        "C:/t/a.dll": ("Valid", MS),
        "C:/t/b.dll": ("", ""),
    }
    assert wps.parse_embedded_output(json.dumps(rows[0])) == {"C:/t/a.dll": ("Valid", MS)}


def test_collect_signatures_asks_embedded_verdicts_only_for_catalog_files(tmp_path, monkeypatch):
    """verify 的接线：只有 Windows 报 Catalog 的文件才走 embedded_verdicts()，结果并进那条记录。"""
    root = tmp_path
    calls = []

    def fake_run_ps(script, paths):
        calls.append((script, list(paths)))
        if script is wps._PS_SCRIPT:
            return json.dumps(
                [
                    {
                        "path": paths[0],
                        "status": "Valid",
                        "signer": OWN,
                        "timestamper": TS,
                        "message": "",
                        "kind": "Authenticode",
                    },
                    {
                        "path": paths[1],
                        "status": "Valid",
                        "signer": MS_CATALOG,
                        "timestamper": "",
                        "message": "",
                        "kind": "Catalog",
                    },
                ]
            )
        assert script is wps._EMBEDDED_PS_SCRIPT
        return json.dumps([{"path": paths[0], "embedded_status": "Valid", "embedded_signer": MS}])

    monkeypatch.setattr(wps, "_run_ps", fake_run_ps)
    recs = wps.collect_signatures(root, [_pe("a.pyd"), _pe("VCRUNTIME140.dll")])
    assert [c[1] for c in calls] == [
        [str(root / "a.pyd"), str(root / "VCRUNTIME140.dll")],
        [str(root / "VCRUNTIME140.dll")],
    ]
    assert recs[0].embedded_status is None
    assert (recs[1].embedded_status, recs[1].embedded_signer) == ("Valid", MS)
    assert wps.judge([_pe("a.pyd"), _pe("VCRUNTIME140.dll")], recs, OWN, 1).ok


def test_ps_script_reads_paths_literally_and_reports_the_signature_type():
    ps = wps._PS_SCRIPT
    assert "Get-AuthenticodeSignature -LiteralPath $p" in ps, "$PLUGINSDIR 里有 $，不能当通配"
    assert "SignatureType" in ps and "TimeStamperCertificate" in ps and "SignerCertificate" in ps


@pytest.mark.skipif(os.name != "nt", reason="verify 只在 Windows 上起 PowerShell")
def test_verify_on_windows_flags_an_unsigned_pe(tmp_path, capsys):
    """真起一次 PowerShell：未签名的 PE 不能判 Valid，整体非 0 并点名它。"""
    write(tmp_path, "x.dll", make_pe())
    assert wps.main(["verify", str(tmp_path), "--expected-subject", OWN, "--min-own", "0"]) == 1
    assert "  x.dll：" in capsys.readouterr().out


def _cert_table(data: bytes) -> tuple[int, int]:
    lf = struct.unpack_from("<I", data, 0x3C)[0]
    magic = struct.unpack_from("<H", data, lf + 24)[0]
    dd = lf + 24 + (96 if magic == 0x10B else 112) + 4 * 8
    return struct.unpack_from("<II", data, dd)


_SPC_INDIRECT_DATA_OID = bytes.fromhex("060a2b0601040182370201 04".replace(" ", ""))


def _damage_certificate_table(data: bytes) -> bytes:
    """只改证书表里 PKCS#7 的字节：WIN_CERTIFICATE 头（前 8 字节）与映像都不动。

    改三处：被签名的 SpcIndirectData 内容里（签名必然对不上）、PKCS#7 中段与三分之二处（内嵌证书 /
    签名值一带）——任何一处都足以让内嵌签名不再有效；断言只要求「不是有效」。
    """
    off, size = _cert_table(data)
    assert size > 256 and off + size <= len(data), (off, size, len(data))
    lo, hi = off + 8, off + size - 8  # 跳过头部；末尾最多 7 字节可能是 8 字节对齐的填充
    spots = []
    oid = data.find(_SPC_INDIRECT_DATA_OID, lo, hi)
    if oid >= 0:
        spots.append(oid + len(_SPC_INDIRECT_DATA_OID) + 24)
    spots += [lo + (hi - lo) // 2, lo + (hi - lo) * 2 // 3]
    bad = bytearray(data)
    for at in spots:
        for i in range(max(at, lo), min(at + 8, hi)):
            bad[i] ^= 0xFF
    assert bad[:lo] == data[:lo], "映像与 WIN_CERTIFICATE 头一个字节都不许动"
    assert bad != bytearray(data)
    return bytes(bad)


def _interpreter_signed_sample() -> Path:
    """当前解释器自带的、带内嵌签名的 PE（python.org 的发行版都带 PSF / 微软的内嵌签名）。"""
    base = Path(sys.base_prefix)
    cands = [
        base / "python.exe",
        *sorted(base.glob("python3*.dll")),
        *sorted(base.glob("vcruntime140*.dll")),
        *sorted((base / "DLLs").glob("*.pyd")),
    ]
    for c in cands:
        info = wps.read_pe(c, c.name) if c.is_file() else None
        if info is not None and info.signed and not info.malformed:
            return c
    pytest.fail(
        f"{base} 下没有带内嵌签名的 PE（找过 {len(cands)} 个）——这条用例假设解释器是 python.org 的发行版，"
        "环境与假设不符"
    )


@pytest.mark.skipif(os.name != "nt", reason="WinVerifyTrust 只在 Windows 上有")
def test_embedded_verdicts_really_runs_wintrust_on_a_damaged_certificate_table(tmp_path, capsys):
    """必跑（Windows 上不许 skip）：P/Invoke 的 WinVerifyTrust 路径真的执行，且分得出好坏。

    a) 解释器自带的签名文件原样复制 → 内嵌签名有效、签名者在上游闭集 → 当 Catalog 记录喂给 judge 通过；
    b) 只改证书表里 PKCS#7 的字节 → 内嵌签名不是有效 → judge 拒绝。
    """
    sample = _interpreter_signed_sample()
    data = sample.read_bytes()
    a = write(tmp_path / "a", sample.name, data)
    b = write(tmp_path / "b", sample.name, _damage_certificate_table(data))
    got = wps.embedded_verdicts([a, b])
    with capsys.disabled():
        _say(f"\n[must-run] sample {sample}")
        _say(f"  a original: {got.get(str(a))}")
        _say(f"  b certificate table damaged: {got.get(str(b))}")
    status_a, signer_a = got[str(a)]
    status_b, signer_b = got[str(b)]
    assert status_a == "Valid", got
    assert wps.upstream_match(signer_a), signer_a
    assert status_b != "Valid", got

    def as_catalog(rel, status, signer):
        return _rec(
            rel, MS_CATALOG, "", kind="Catalog", embedded_status=status, embedded_signer=signer
        )

    v_a = wps.judge([_pe(sample.name)], [as_catalog(sample.name, status_a, signer_a)], OWN, 0)
    assert v_a.ok, v_a.failures
    v_b = wps.judge([_pe(sample.name)], [as_catalog(sample.name, status_b, signer_b)], OWN, 0)
    assert not v_b.ok, (got, v_b.failures)


def _find_catalog_sample() -> Path | None:
    """系统里「字节带内嵌签名、Windows 报 Catalog、内嵌签名有效且签名者在上游闭集」的真文件。"""
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    names = ["vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "ucrtbase.dll"]
    names += sorted(p.name for p in sysdir.glob("*.dll") if p.name.lower() not in names)
    pes = []
    for name in names:
        info = wps.read_pe(sysdir / name, name)
        if info is not None and info.signed and not info.malformed:
            pes.append(info)
        if len(pes) >= 150:
            break
    if not pes:
        return None
    for r in wps.collect_signatures(sysdir, pes):
        if (
            r.kind == "Catalog"
            and r.embedded_status == "Valid"
            and wps.upstream_match(r.embedded_signer)
        ):
            return sysdir / r.rel
    return None


@pytest.mark.skipif(os.name != "nt", reason="verify 只在 Windows 上起 PowerShell")
def test_catalog_file_with_a_damaged_certificate_table_is_rejected_on_windows(tmp_path, capsys):
    """Codex P1 的核心看护：目录命中只证明映像哈希，证书表坏了 Windows 照样可能报 Catalog Valid。

    a) 原样复制：kind=Catalog、内嵌签名有效、内嵌签名者在闭集 → judge 通过；
    b) 只改证书表范围内的字节（映像不动）→ 内嵌签名必须判无效 → judge 拒绝。
    """
    sample = _find_catalog_sample()
    if sample is None:
        pytest.skip(
            "环境前置：System32 里没找到「带内嵌签名、Windows 报 Catalog、内嵌签名者在上游闭集」的样本"
        )
    data = sample.read_bytes()
    off, size = _cert_table(data)
    assert size > 64 and off + size <= len(data)

    good = tmp_path / "good"
    write(good, sample.name, data)
    bad = tmp_path / "bad"
    write(bad, sample.name, _damage_certificate_table(data))

    verdicts = {}
    for label, root in (("a 原样", good), ("b 证书表被改", bad)):
        pes = wps.inventory(root)
        recs = wps.collect_signatures(root.resolve(), pes)
        with capsys.disabled():
            _say(f"\n[{label}] sample {sample}")
            for r in recs:
                _say(f"  {r}")
        verdicts[label] = (recs, wps.judge(pes, recs, OWN, 0))

    recs_a, v_a = verdicts["a 原样"]
    assert recs_a[0].kind == "Catalog" and recs_a[0].embedded_status == "Valid", recs_a
    assert v_a.ok, v_a.failures
    recs_b, v_b = verdicts["b 证书表被改"]
    assert not v_b.ok, recs_b
    if recs_b[0].kind == "Catalog":
        assert recs_b[0].embedded_status != "Valid", recs_b


def test_signcommand_config_is_an_object_with_an_absolute_forward_slash_script(tmp_path):
    out = tmp_path / "sign.json"
    assert wps.main(["signcommand-config", str(out)]) == 0
    cmd = json.loads(out.read_text(encoding="utf-8"))["bundle"]["windows"]["signCommand"]
    assert cmd["cmd"] == "python", "打包器不经 shell 起它：只能是可执行文件，不能是 .cmd / .ps1"
    script, verb, placeholder = cmd["args"]
    assert verb == "sign-one" and placeholder == "%1"
    assert "\\" not in script and Path(script).is_absolute()
    assert Path(script).resolve() == SCRIPT.resolve()
