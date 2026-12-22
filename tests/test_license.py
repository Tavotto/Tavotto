"""高级版授权客户端（ADR 0193 §四 / §五 / §七）：设备签名与服务端固定向量对拍、令牌验签、零网络、失败码映射、本机路由。

出站全部打桩 `diagsend._send`（没有任何真网络）；「服务端」是本文件里的 `FakeServer`：按 README 的规则验设备签名、用测试密钥签令牌。
会话认证对每条路由的默认拒绝由 `test_browser_auth.py` 从 url_map 枚举（这里再钉“这些路由确实在 url_map 里”）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat
import time

import pytest

from tavotto import app as m
from tavotto.engine import diagnostictext, diagsend, license as lic, reviewshare

nacl_signing = pytest.importorskip("nacl.signing")

# serverless/license/test/license.test.ts 的固定向量（README「设备签名」一节同值）
VECTOR_BODY = {
    "code": "TVK-AAAA-BBBB-CCCC",
    "op": "activate",
    "device_pub": "AAAA",
    "ts": 1_700_000_000_000,
    "n": {"b": 1, "a": "é"},
}
VECTOR_CANON = (
    '{"code":"TVK-AAAA-BBBB-CCCC","device_pub":"AAAA","n":{"a":"é","b":1},'
    '"op":"activate","ts":1700000000000}'
)
VECTOR_SHA = "c95af6d458b77e912bbf42a8eb51bfbd9ccd2e64a6d20f8259fc1a001c319dc4"

ENDPOINT = "https://license.tavotto.cn"
#: 联调用的回环开发端点：测试公钥只在它上面认（指向正式主机时不认，ADR 0193 §三 修订）
DEV_ENDPOINT = "https://127.0.0.1:8788"
KID = "test-1"
LID = "lic_abcdefghijklmn"
CODE = "TVK-ABCD-EFGH-JKMN"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class FakeServer:
    """按 serverless/license 的规则回应；记录每一次请求。`script` 里排队的 `(status, body)` 优先于正常逻辑。"""

    def __init__(self, now=time.time):
        self.signing = nacl_signing.SigningKey.generate()
        self.now = now
        self.calls: list[tuple[str, dict]] = []
        self.script: list[object] = []
        self.features = ["review-plus"]
        self.exp = int(now()) + 30 * 86400
        self.offline_days = 14
        self.extra: dict = {}  # 额外的令牌键（创始标记等）

    @property
    def pubkey_b64(self) -> str:
        return _b64(bytes(self.signing.verify_key))

    def mint(self, device_pub_b64: str, **over) -> dict:
        iat = int(self.now())
        payload = {
            "v": 1,
            "lid": LID,
            "features": self.features,
            "exp": self.exp,
            "iat": iat,
            "device": hashlib.sha256(base64.b64decode(device_pub_b64)).hexdigest(),
            "refresh_after": iat + 86400,
            "offline_until": min(self.exp, iat + self.offline_days * 86400),
            "email_hint": "m***@gmail.com",
            **self.extra,
            **over,
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return {
            "payload": _b64(raw),
            "sig": _b64(self.signing.sign(raw).signature),
            "kid": KID,
        }

    def _check_sig(self, path: str, body: dict, op: str) -> None:
        assert body["op"] == op, f"op 与端点不一致: {path}"
        pub = base64.b64decode(body["device_pub"])
        nacl_signing.VerifyKey(pub).verify(lic.signed_bytes(body), base64.b64decode(body["sig"]))
        assert abs(self.now() * 1000 - body["ts"]) < 600_000

    def __call__(self, req, timeout, limit=0):
        path = req.full_url.removeprefix(DEV_ENDPOINT)
        body = json.loads(req.data.decode())
        self.calls.append((path, body))
        assert req.get_method() == "POST"
        if self.script:
            status, payload = self.script.pop(0)
            if isinstance(status, Exception):
                raise status
            return diagsend._Response(status, {}, json.dumps(payload).encode())
        if path == "/v1/activate":
            self._check_sig(path, body, "activate")
            return self._ok({"token": self.mint(body["device_pub"])})
        if path == "/v1/refresh":
            self._check_sig(path, body, "refresh")
            return self._ok({"token": self.mint(body["device_pub"])})
        if path == "/v1/devices/release":
            self._check_sig(path, body, "release")
            return self._ok({"ok": True})
        if path == "/v1/checkout":
            if "renew" in body:
                self._check_sig(path, body["renew"], "renew")
            return self._ok({"url": "https://checkout.stripe.com/c/pay/cs_test_x"})
        raise AssertionError(path)

    @staticmethod
    def _ok(payload):
        return diagsend._Response(200, {}, json.dumps(payload).encode())


def err(status: int, code: str):
    return (status, {"error": {"code": code, "message": "x"}})


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.delenv(lic.ENV_HARD_OFF, raising=False)
    monkeypatch.setenv(diagsend.ENV_DEV_LOOPBACK, "1")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(lic.ENV_ENDPOINT, DEV_ENDPOINT)
    srv = FakeServer(now=lambda: lic._time())
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, srv.pubkey_b64)
    monkeypatch.setattr(diagsend, "_send", srv)
    lic.reset_for_tests()
    yield srv
    lic.reset_for_tests()


@pytest.fixture
def clock(monkeypatch):
    t = {"now": time.time()}
    monkeypatch.setattr(lic, "_time", lambda: t["now"])
    return t


def activated(server):
    lic.activate(CODE)
    server.calls.clear()


# ---------------------------------------------------------------------------
# 签名：与服务端固定向量逐字节对拍
# ---------------------------------------------------------------------------
def test_canonical_json_and_signed_bytes_match_server_vector():
    assert lic.canonicalize({k: v for k, v in VECTOR_BODY.items()}) == VECTOR_CANON
    msg = lic.signed_bytes({**VECTOR_BODY, "sig": "ignored"})
    assert msg == f"1700000000000\n{VECTOR_SHA}".encode()
    assert hashlib.sha256(VECTOR_CANON.encode()).hexdigest() == VECTOR_SHA
    assert lic.signed_bytes({**VECTOR_BODY, "sig": "other"}) == msg  # sig 不参与


def test_second_vector_computed_by_the_real_server_code():
    """用服务端 `src/devicesig.ts` 的 `signedBytes` 实算（node 26）的边角向量：转义、DEL、U+2028、代理对、UTF-16 键序、嵌套数组。"""
    body = {
        "license_id": "lic_abcdefghijklmn",
        "op": "refresh",
        "device_pub": "AAAA",
        "ts": 1_700_000_000_123,
        "s": 'é\n"\x7f\u2028\U0001f600',
        "n": {"z": [1, True, None], "\U0001f600": 1, "\uff5e": 2},
    }
    assert lic.signed_bytes(body) == (
        b"1700000000123\nbe555c698159043c6401d1301c048904be739c40977bc0f2d54430455487f92c"
    )


def test_canonical_json_rules():
    assert (
        lic.canonicalize({"b": [True, None, 'x\n"é'], "a": 0})
        == '{"a":0,"b":[true,null,"x\\n\\"é"]}'
    )
    # UTF-16 码元序：U+FF5E（BMP）排在 U+1F600（代理对 D83D…）之后
    assert lic.canonicalize({"～": 1, "\U0001f600": 2}) == '{"\U0001f600":2,"～":1}'
    for bad in (1.5, float("nan"), 2**53, object()):
        with pytest.raises(ValueError):
            lic.canonicalize({"x": bad})


def test_sign_body_is_verifiable_and_op_is_closed(server):
    body = lic.sign_body({"op": "refresh", "ts": 1_700_000_000_000, "license_id": LID})
    pub = base64.b64decode(body["device_pub"])
    assert len(pub) == 32
    nacl_signing.VerifyKey(pub).verify(lic.signed_bytes(body), base64.b64decode(body["sig"]))
    with pytest.raises(diagsend._Failure):
        lic.sign_body({"op": "recover", "ts": 1})


def test_license_name_taken_by_a_file_uses_pro_license_and_never_touches_the_file(server):
    """TVM-VCKA 真因：Windows 默认安装时数据目录 = 安装目录，里面有许可证全文文件 `LICENSE`（不分大小写 = `license`），
    `license/` 永远建不出来。现在改用 `pro-license/` 激活成功，那个文件一个字节都不动。"""
    data = lic.config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    taken = data / "license"  # 用小写名，大小写敏感的文件系统上也能复现同一占名
    taken.write_bytes(b"GNU AFFERO GENERAL PUBLIC LICENSE")
    lic.activate(CODE)
    assert lic._key_path().parent.name == lic.ALT_DIR_NAME
    assert len(lic._key_path().read_bytes()) == 32
    assert lic._token_path().is_file() and lic._token_path().parent.name == lic.ALT_DIR_NAME
    assert taken.is_file() and taken.read_bytes() == b"GNU AFFERO GENERAL PUBLIC LICENSE"
    assert lic.status()["state"] == "active"


def test_store_dir_is_sticky_so_the_device_key_never_changes(server):
    """一旦用过 `pro-license/`，之后那个文件被删（升级清理）也不切回 `license/`；反之已有 `license/` 目录的老用户照旧用它。"""
    data = lic.config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    (data / "license").write_bytes(b"text")
    first = bytes(lic._signing_key(create=True).verify_key)
    (data / "license").unlink()
    assert lic._key_path().parent.name == lic.ALT_DIR_NAME
    assert bytes(lic._signing_key(create=True).verify_key) == first


def test_existing_license_dir_keeps_its_key(server):
    lic.sign_body({"op": "refresh", "ts": 1})
    before = lic._key_path().read_bytes()
    assert lic._key_path().parent.name == "license"
    lic.reset_for_tests()
    assert lic._key_path().parent.name == "license" and lic._key_path().read_bytes() == before


def test_device_key_is_0600_in_0700_dir_and_not_the_review_key(server):
    lic.sign_body({"op": "refresh", "ts": 1})
    p = lic._key_path()
    assert len(p.read_bytes()) == 32
    if os.name != "nt":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
        assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert p.parent.name == "license"
    assert p != lic.config.data_path("review", reviewshare.KEY_FILE)
    first = p.read_bytes()
    lic.sign_body({"op": "refresh", "ts": 2})
    assert p.read_bytes() == first  # 第二次不换密钥


@pytest.mark.parametrize("winerror", [None, 5])
def test_device_key_write_failure_is_local_storage_and_logs_the_reason_without_path(
    server, monkeypatch, caplog, winerror
):
    """TVM-VCKA：Windows 上设备密钥写不下去，以前回 client_error（界面「请稍后再试」，重试永远不会好）、日志也不说原因。
    现在回 local_storage（界面提示安全软件拦截），日志带阶段码与 errno / winerror，不带路径；一个字节都没发出去。"""
    cause = PermissionError(13, "Access is denied", str(lic._key_path()))
    if winerror is not None:
        cause.winerror = winerror

    def deny(path, data, *, mode=None):
        raise lic.atomicio.AtomicWriteError("replace_failed", "替换失败", path) from cause

    monkeypatch.setattr(lic.atomicio, "write_bytes", deny)
    caplog.set_level(logging.WARNING, logger=lic.LOG.name)
    with pytest.raises(diagsend._Failure) as e:
        lic.sign_body({"op": "activate", "ts": 1})
    assert e.value.code == "local_storage"
    assert server.calls == []
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "设备密钥写入失败 replace_failed EACCES" in text
    assert ("winerror=5" in text) == (winerror is not None)
    with pytest.raises(
        lic.LicenseError
    ) as e2:  # 用户点「激活」走的那条路：本机 500 + local_storage，不联网
        lic.activate(CODE)
    assert (e2.value.code, e2.value.status) == ("local_storage", 500)
    assert server.calls == []
    assert str(lic._key_path().parent) not in text and "Access is denied" not in text


def _broken_siblings(directory):
    return sorted(x.name for x in directory.iterdir() if ".broken-" in x.name)


def test_license_name_taken_by_a_file_uses_pro_license_and_leaves_the_file_alone(server):
    """`license` 被同名文件（安装目录里的 LICENSE）占着：改用 pro-license/，文件原样、不改名。"""
    legacy = lic.config.data_path(lic.DIR_NAME)
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"not a dir")
    lic.sign_body({"op": "activate", "ts": 1})
    key_path = lic._key_path()
    assert key_path.parent.name == lic.ALT_DIR_NAME and len(key_path.read_bytes()) == 32
    assert legacy.read_bytes() == b"not a dir" and _broken_siblings(legacy.parent) == []


def test_device_key_heals_when_key_slot_is_a_directory(server):
    key_path = lic._key_path()
    key_path.mkdir(parents=True)
    (key_path / "x").write_bytes(b"1")
    lic.sign_body({"op": "activate", "ts": 1})
    assert len(key_path.read_bytes()) == 32
    assert len(_broken_siblings(key_path.parent)) == 1


@pytest.mark.parametrize("junk", [b"", b"abc", b"x" * 64])
def test_device_key_heals_a_bad_length_key_that_blocks_the_replace(server, monkeypatch, junk):
    """长度不是 32 的残留（0 字节 / 损坏）挡住写入：改名 .broken-*（不删），重试一次后成功。"""
    key_path = lic._key_path()
    key_path.parent.mkdir(parents=True)
    key_path.write_bytes(junk)
    real = lic.atomicio.write_bytes
    calls = []

    def blocked_once(path, data, *, mode=None):
        calls.append(path)
        if len(calls) == 1:  # 模拟 Windows 上「目标带只读属性，replace 被拒」
            raise lic.atomicio.AtomicWriteError("replace_failed", "x", path) from PermissionError(
                13, "d"
            )
        return real(path, data, mode=mode)

    monkeypatch.setattr(lic.atomicio, "write_bytes", blocked_once)
    lic.sign_body({"op": "activate", "ts": 1})
    assert len(calls) == 2 and len(key_path.read_bytes()) == 32
    moved = _broken_siblings(key_path.parent)
    assert len(moved) == 1 and (key_path.parent / moved[0]).read_bytes() == junk


def test_device_key_heal_retries_at_most_once(server, monkeypatch):
    key_path = lic._key_path()
    key_path.parent.mkdir(parents=True)
    key_path.write_bytes(b"abc")
    calls = []

    def always(path, data, *, mode=None):
        calls.append(path)
        raise lic.atomicio.AtomicWriteError("replace_failed", "x", path) from PermissionError(
            13, "d"
        )

    monkeypatch.setattr(lic.atomicio, "write_bytes", always)
    with pytest.raises(diagsend._Failure) as e:
        lic.sign_body({"op": "activate", "ts": 1})
    assert e.value.code == "local_storage" and len(calls) == 2


def test_valid_device_key_is_never_moved_or_replaced_when_a_write_would_fail(server, monkeypatch):
    """有效的 32 字节密钥读得出来就直接用，根本不写；换密钥 = 换设备。"""
    lic.sign_body({"op": "activate", "ts": 1})
    key_path = lic._key_path()
    before = key_path.read_bytes()
    monkeypatch.setattr(lic.atomicio, "write_bytes", lambda *a, **k: pytest.fail("不该写"))
    lic.sign_body({"op": "refresh", "ts": 2})
    assert key_path.read_bytes() == before and _broken_siblings(key_path.parent) == []


def test_unreadable_device_key_is_not_overwritten_nor_moved(server, monkeypatch, caplog):
    """读不出来（多半被安全软件占着）的密钥可能是有效的：等一下再读一次，仍读不出就回 local_storage，不覆盖、不改名。"""
    lic.sign_body({"op": "activate", "ts": 1})
    key_path = lic._key_path()
    before = key_path.read_bytes()
    reads = []
    real_read = type(key_path).read_bytes

    def locked(self):
        if self == key_path:
            reads.append(1)
            raise PermissionError(13, "sharing violation")
        return real_read(self)

    monkeypatch.setattr(type(key_path), "read_bytes", locked)
    monkeypatch.setattr(lic.time, "sleep", lambda s: None)
    monkeypatch.setattr(lic.atomicio, "write_bytes", lambda *a, **k: pytest.fail("不该写"))
    caplog.set_level(logging.WARNING, logger=lic.LOG.name)
    with pytest.raises(diagsend._Failure) as e:
        lic.sign_body({"op": "refresh", "ts": 2})
    assert e.value.code == "local_storage" and len(reads) == 2
    monkeypatch.undo()
    assert key_path.read_bytes() == before and _broken_siblings(key_path.parent) == []


def test_unreadable_then_readable_device_key_is_used(server, monkeypatch):
    """第一次读被占着、第二次读得出：用原来的密钥（设备不变）。"""
    lic.sign_body({"op": "activate", "ts": 1})
    key_path = lic._key_path()
    before = key_path.read_bytes()
    real_read = type(key_path).read_bytes
    n = []

    def flaky(self):
        if self == key_path and not n:
            n.append(1)
            raise PermissionError(13, "sharing violation")
        return real_read(self)

    monkeypatch.setattr(type(key_path), "read_bytes", flaky)
    monkeypatch.setattr(lic.time, "sleep", lambda s: None)
    monkeypatch.setattr(lic.atomicio, "write_bytes", lambda *a, **k: pytest.fail("不该写"))
    lic.sign_body({"op": "refresh", "ts": 2})
    monkeypatch.undo()
    assert key_path.read_bytes() == before


def test_server_cannot_claim_local_storage():
    assert lic.classify(500, "local_storage") == "server"
    assert lic.classify(400, "local_storage") == "client_error"


# ---------------------------------------------------------------------------
# 令牌：验签 / 篡改 / kid / 设备 / 时间
# ---------------------------------------------------------------------------
def test_has_true_for_a_valid_token_and_only_for_its_features(server):
    activated(server)
    assert lic.has("review-plus") is True
    assert lic.has("hosted-ai") is False  # 令牌里没有
    assert lic.has("not-registered") is False  # 不在闭集
    assert lic.has(None) is False  # type: ignore[arg-type]
    st = lic.status()
    assert st["licensed"] and st["state"] == "active" and st["features"] == ["review-plus"]


def test_unregistered_feature_in_token_is_false_even_if_signed(server):
    server.features = ["review-plus", "time-travel"]
    activated(server)
    assert lic.has("time-travel") is False
    assert lic.status()["features"] == ["review-plus"]


def _rewrite(env_mutator):
    rec = json.loads(lic._token_path().read_text())
    env_mutator(rec["token"])
    lic._token_path().write_text(json.dumps(rec))


def test_tampered_payload_fails(server):
    activated(server)

    def tamper(env):
        raw = json.loads(base64.b64decode(env["payload"]))
        raw["features"] = ["hosted-ai", "review-plus"]
        env["payload"] = _b64(json.dumps(raw, separators=(",", ":")).encode())

    _rewrite(tamper)
    assert lic.has("review-plus") is False and lic.has("hosted-ai") is False


def test_tampered_signature_fails(server):
    activated(server)

    def tamper(env):
        sig = bytearray(base64.b64decode(env["sig"]))
        sig[0] ^= 1
        env["sig"] = _b64(bytes(sig))

    _rewrite(tamper)
    assert lic.has("review-plus") is False


def test_unknown_kid_fails(server, monkeypatch):
    activated(server)
    # 测试服务端的 kid 是部署时随意配的（k-test / local …），所以测试公钥对「内置表里没有的任何 kid」都认——但只在设了
    # 合规端点 + 测试公钥时；没有测试公钥，未知 kid 一律不认
    monkeypatch.delenv(lic.ENV_TEST_PUBKEY)
    _rewrite(lambda env: env.update(kid="prod-9"))
    assert lic.has("review-plus") is False
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, "not base64!")
    assert lic.has("review-plus") is False
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, _b64(b"short"))
    assert lic.has("review-plus") is False


def test_token_for_another_device_fails(server):
    other = nacl_signing.SigningKey.generate()
    env = server.mint(_b64(bytes(other.verify_key)))
    lic.sign_body({"op": "refresh", "ts": 1})  # 生成本机设备密钥
    lic._save(env, "ok")
    assert lic.has("review-plus") is False
    assert lic.status()["state"] == "lapsed"


def test_past_offline_until_and_past_exp_fail(server, clock):
    activated(server)
    assert lic.has("review-plus") is True
    clock["now"] += 14 * 86400 + 5  # 过了断网宽限
    assert lic.has("review-plus") is False
    st = lic.status()
    assert st["state"] == "lapsed" and st["needs_refresh"] is True and not st["licensed"]
    clock["now"] = server.exp + 5
    assert lic.has("review-plus") is False
    assert lic.status()["state"] == "expired"


def test_garbage_token_file_never_raises(server):
    lic._token_path().parent.mkdir(parents=True, exist_ok=True)
    for junk in (
        b"",
        b"{",
        b"[]",
        b'{"token": 5}',
        b'{"token": {"payload": 1, "sig": 2, "kid": 3}}',
    ):
        lic._token_path().write_bytes(junk)
        assert lic.has("review-plus") is False
        assert lic.status()["licensed"] is False


def test_test_pubkey_is_ignored_without_an_endpoint_override(server, monkeypatch):
    activated(server)
    assert lic.has("review-plus") is True
    monkeypatch.delenv(lic.ENV_ENDPOINT)
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", True)
    assert lic.enabled() is True
    assert lic.has("review-plus") is False  # 正式安装不认测试服务端签的令牌


def test_builtin_public_keys_take_precedence_over_the_test_key(server, monkeypatch):
    activated(server)
    monkeypatch.setitem(lic.PUBLIC_KEYS, KID, bytes(nacl_signing.SigningKey.generate().verify_key))
    assert lic.has("review-plus") is False
    monkeypatch.setitem(lic.PUBLIC_KEYS, KID, bytes(server.signing.verify_key))
    assert lic.has("review-plus") is True


def test_production_public_keys_are_pinned():
    # 只有正式 kid；测试密钥的公钥绝不进这张表（ADR 0193 §七）。换 / 加 kid 要同步 ADR 与发版
    assert set(lic.PUBLIC_KEYS) == {"live-2026-11"}
    assert all(len(v) == 32 for v in lic.PUBLIC_KEYS.values())
    assert (
        lic.PUBLIC_KEYS["live-2026-11"].hex()
        == "c4e27e8827e05bd65a60243f3e176dfa93fe923ff8ee91d7b8937be1e8857056"
    )


# ---------------------------------------------------------------------------
# 零网络与开关
# ---------------------------------------------------------------------------
def test_no_token_means_zero_network(server):
    assert lic.status()["state"] == "none"
    assert lic.has("review-plus") is False
    lic.maybe_refresh()
    assert lic.refresh()["refreshed"] is False
    assert lic.refresh(force=True)["refreshed"] is False
    assert lic.release()["ok"] is True
    with pytest.raises(lic.LicenseError) as e:
        lic.checkout("pro_year", "zh", renew=True)
    assert e.value.code == "client_error"
    assert server.calls == []
    assert not lic._key_path().exists()  # 连设备密钥都不生成


def test_hard_off_and_not_live_mean_zero_network_and_disabled(server, monkeypatch):
    activated(server)
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    assert lic.enabled() is False and lic.status() == {"enabled": False}
    assert lic.has("review-plus") is False
    for call in (lambda: lic.activate(CODE), lic.refresh, lic.release, lambda: lic.checkout("k")):
        with pytest.raises(lic.LicenseError) as e:
            call()
        assert e.value.code == "disabled" and e.value.status == 404
    lic.maybe_refresh()
    assert server.calls == []

    monkeypatch.delenv(lic.ENV_HARD_OFF)
    monkeypatch.delenv(lic.ENV_ENDPOINT)
    # 上线开关关着（关回去的那条路）：没设端点 = 入口不出现、零网络
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", False)
    assert lic.enabled() is False and lic.status() == {"enabled": False}
    assert lic.has("review-plus") is False
    with pytest.raises(lic.LicenseError):
        lic.activate(CODE)
    assert server.calls == []


@pytest.mark.parametrize(
    "raw",
    [
        "https://evil.example",
        "https://license.tavotto.cn.evil.example",
        "http://license.tavotto.cn",
        "https://license.tavotto.cn/v1",
        "https://user@license.tavotto.cn",
        "https://127.0.0.1:8788",  # 回环没开开发模式
        "https://tavotto.cn",
    ],
)
def test_noncompliant_endpoint_disables_without_falling_back(server, monkeypatch, raw):
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", True)
    monkeypatch.delenv(
        diagsend.ENV_DEV_LOOPBACK
    )  # fixture 默认开着回环开发模式；这里要验的是「没开」
    monkeypatch.setenv(lic.ENV_ENDPOINT, raw)
    assert lic.resolve_target() is None and lic.enabled() is False
    with pytest.raises(lic.LicenseError):
        lic.activate(CODE)
    assert server.calls == []


def test_live_flag_with_builtin_endpoint(monkeypatch):
    monkeypatch.delenv(lic.ENV_ENDPOINT, raising=False)
    monkeypatch.delenv(lic.ENV_HARD_OFF, raising=False)
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", False)
    assert lic.resolve_target() is None
    monkeypatch.setattr(lic, "PRODUCTION_LIVE", True)
    t = lic.resolve_target()
    assert t is not None and t.host == "license.tavotto.cn" and t.base == ENDPOINT
    assert lic.LICENSE_HOSTS == frozenset({"license.tavotto.cn"})


def test_dev_loopback_allows_http_loopback_only_with_the_flag(monkeypatch):
    monkeypatch.delenv(lic.ENV_HARD_OFF, raising=False)
    monkeypatch.setenv(lic.ENV_ENDPOINT, "http://127.0.0.1:8788")
    assert lic.resolve_target() is None
    monkeypatch.setenv(diagsend.ENV_DEV_LOOPBACK, "1")
    t = lic.resolve_target()
    assert t is not None and t.base == "http://127.0.0.1:8788"
    monkeypatch.setenv(lic.ENV_ENDPOINT, "http://evil.example:8788")
    assert lic.resolve_target() is None


# ---------------------------------------------------------------------------
# 激活 / 刷新 / 解绑 / 付款
# ---------------------------------------------------------------------------
def test_activate_persists_token_and_signs_the_right_op(server):
    out = lic.activate(" tvk-abcd-efgh-jkmn ")
    assert out["ok"] and out["licensed"] and out["email_hint"] == "m***@gmail.com"
    ((path, body),) = server.calls
    assert path == "/v1/activate" and body["code"] == CODE and body["op"] == "activate"
    assert set(body) == {"code", "op", "device_pub", "ts", "sig"}
    assert lic.has("review-plus") is True
    rec = json.loads(lic._token_path().read_text())
    assert set(rec["token"]) == {"payload", "sig", "kid"} and rec["state"] == "ok"
    if os.name != "nt":
        assert stat.S_IMODE(lic._token_path().stat().st_mode) == 0o600
    # status 不含令牌原文与设备密钥
    blob = json.dumps(lic.status())
    assert rec["token"]["sig"] not in blob and rec["token"]["payload"] not in blob
    assert _b64(lic._key_path().read_bytes()) not in blob


@pytest.mark.parametrize(
    ("status", "code", "want"),
    [
        (404, "invalid_code", "invalid_code"),
        (409, "device_limit", "device_limit"),
        (403, "revoked", "revoked"),
        (403, "expired", "expired"),
        (422, "price_unavailable", "price_unavailable"),
        (429, "rate_limited", "rate_limited"),
        (500, "server", "server"),
        (401, "client_error", "client_error"),
        (400, "client_error", "client_error"),
        (404, "", "server"),  # 裸 404 = 网关问题
        (502, "", "server"),
        (429, "", "rate_limited"),
        (418, "", "client_error"),
        (400, "network", "client_error"),  # network 是客户端自己判的，服务端发了也不认
        (400, "made_up", "client_error"),
    ],
)
def test_activate_failure_mapping(server, status, code, want):
    server.script = [(status, {"error": {"code": code}} if code else {})]
    with pytest.raises(lic.LicenseError) as e:
        lic.activate(CODE)
    assert e.value.code == want and want in lic.FAILURES
    assert lic.has("review-plus") is False and not lic._token_path().exists()


@pytest.mark.parametrize("code", ["network", "timeout", "tls"])
def test_transport_failures_are_network(server, code):
    server.script = [(diagsend._Failure(code), None)]
    with pytest.raises(lic.LicenseError) as e:
        lic.activate(CODE)
    assert e.value.code == "network" and e.value.status == 502


def test_bad_responses_are_server_errors_and_never_saved(server):
    other = nacl_signing.SigningKey.generate()
    bad_tokens = [
        {},  # 没有 token
        {"token": "x"},
        {"token": server.mint(_b64(bytes(other.verify_key)))},  # 不是这台设备
    ]
    for body in bad_tokens:
        server.script = [(200, body)]
        with pytest.raises(lic.LicenseError) as e:
            lic.activate(CODE)
        assert e.value.code == "server"
        assert not lic._token_path().exists()


def test_activate_rejects_junk_codes_without_network(server):
    for junk in (None, 5, "", "   ", "x" * 100, "码"):
        with pytest.raises(lic.LicenseError) as e:
            lic.activate(junk)
        assert e.value.code == "invalid_code"
    assert server.calls == []


def test_refresh_is_throttled(server, clock):
    activated(server)
    # 还没到 refresh_after：零网络
    assert lic.refresh()["refreshed"] is False
    lic.maybe_refresh()
    assert server.calls == []
    clock["now"] += 86400 + 10
    assert lic.status()["needs_refresh"] is True
    lic.maybe_refresh()
    assert [p for p, _ in server.calls] == ["/v1/refresh"]
    assert server.calls[0][1]["license_id"] == LID and server.calls[0][1]["op"] == "refresh"
    # 新令牌的 refresh_after 又是一天后；启动期间再调也不再联网
    lic.maybe_refresh()
    clock["now"] += 86400 + 10
    lic.maybe_refresh()  # 每天最多一次（本进程内已有一次尝试）：距上次不满一天时不发；满一天才发
    assert len(server.calls) == 2


def test_failed_refresh_keeps_the_token_and_is_not_retried_in_a_loop(server, clock):
    activated(server)
    clock["now"] += 86400 + 10
    server.script = [(diagsend._Failure("network"), None)]
    lic.maybe_refresh()
    assert len(server.calls) == 1
    assert lic.has("review-plus") is True  # 断网宽限内照常
    lic.maybe_refresh()  # 当天不再试
    assert len(server.calls) == 1
    server.script = [(diagsend._Failure("network"), None)]
    assert lic.refresh(force=True)["refreshed"] is False  # 手动刷新有 60 秒的最小间隔：不发、不抛
    assert len(server.calls) == 1
    clock["now"] += 61
    with pytest.raises(lic.LicenseError) as e:
        lic.refresh(force=True)
    assert e.value.code == "network" and len(server.calls) == 2


@pytest.mark.parametrize(
    "how", ["state_revoked", "state_expired", "error_revoked", "error_expired"]
)
def test_revoked_or_expired_from_server_kills_the_token_but_keeps_the_device_key(
    server, clock, how
):
    activated(server)
    key_before = lic._key_path().read_bytes()
    clock["now"] += 86400 + 10
    verdict = how.split("_")[1]
    server.script = [(200, {"state": verdict}) if how.startswith("state") else err(403, verdict)]
    try:
        out = lic.refresh()
        assert out["refreshed"] is False
    except lic.LicenseError as e:
        assert e.code == verdict
    assert lic.has("review-plus") is False
    assert lic.status()["state"] == verdict and lic.status()["licensed"] is False
    assert lic._key_path().read_bytes() == key_before
    n = len(server.calls)
    clock["now"] += 3 * 86400
    if verdict == "revoked":
        # 作废后不再联网刷新，只能重新激活
        lic.maybe_refresh()
        lic.refresh(force=True)
        assert len(server.calls) == n
    else:
        # 过期后仍每天试一次刷新（续费后要靠它拿新令牌），没拿到之前权益照旧关着
        server.script = [(200, {"state": "expired"})]
        lic.maybe_refresh()
        assert len(server.calls) == n + 1
        assert lic.has("review-plus") is False


def test_expired_then_renewed_then_refresh_restores_the_license(server, clock):
    """过期 → 续费付款（服务端顺延）→ 刷新：不用重新输激活码就拿回权益。"""
    activated(server)
    clock["now"] += 86400 + 10
    server.script = [(200, {"state": "expired"})]
    lic.refresh()
    assert lic.has("review-plus") is False and lic.status()["state"] == "expired"
    # 续费付款完成后，服务端给出新令牌（fake 默认签一张新的）
    clock["now"] += 61
    out = lic.refresh(force=True)
    assert out["refreshed"] is True
    assert lic.has("review-plus") is True and lic.status()["state"] == "active"


def test_background_refresh_stops_30_days_after_expiry_but_manual_refresh_still_contacts(
    server, clock
):
    """12-12 维护者决定：过期 30 天内后台照常每天刷新；之后后台不再联系（不再每天叫醒服务端），
    打开 Pro 页 / 手动刷新（`refresh()`）照常联系。"""
    activated(server)
    exp = lic._open_token(lic._load()[0])["exp"]
    clock["now"] = exp + 86400
    server.script = [(200, {"state": "expired"})]
    lic.refresh()
    assert lic.status()["state"] == "expired"
    # 过期第 29 天：后台照常刷新
    clock["now"] = exp + lic.EXPIRED_BACKGROUND_REFRESH_S - 86400
    n = len(server.calls)
    server.script = [(200, {"state": "expired"})]
    lic.maybe_refresh()
    assert len(server.calls) == n + 1
    # 过期满 30 天之后：后台一次都不发
    clock["now"] = exp + lic.EXPIRED_BACKGROUND_REFRESH_S + 86400
    n = len(server.calls)
    lic.maybe_refresh()
    clock["now"] += 5 * 86400
    lic.maybe_refresh()
    assert len(server.calls) == n
    # 打开 Pro 页（前端调 refresh）：照常联系（续费后拿回权益见 test_expired_then_renewed_then_refresh_restores_the_license）
    server.script = [(200, {"state": "expired"})]
    lic.refresh()
    assert len(server.calls) == n + 1


def test_background_refresh_cutoff_uses_the_token_expiry_even_if_the_stored_state_is_ok(
    server, clock
):
    """Codex #2809：到期前关掉、过期 30 天后才打开时，存下的状态仍是 "ok"（过期只由令牌算出、不落盘）；
    后台也照样不联系。"""
    activated(server)
    assert lic._load()[1] == "ok"
    exp = lic._open_token(lic._load()[0])["exp"]
    clock["now"] = exp + lic.EXPIRED_BACKGROUND_REFRESH_S + 86400
    n = len(server.calls)
    lic.maybe_refresh()
    assert len(server.calls) == n
    # 过期不足 30 天、存下的仍是 "ok"：照常刷新
    clock["now"] = exp + 86400
    lic._LAST["attempt"] = 0
    server.script = [(200, {"state": "expired"})]
    lic.maybe_refresh()
    assert len(server.calls) == n + 1


def test_reactivating_after_revoked_works(server, clock):
    activated(server)
    clock["now"] += 86400 + 10
    server.script = [(200, {"state": "revoked"})]
    lic.refresh()
    assert lic.has("review-plus") is False
    lic.activate(CODE)
    assert lic.has("review-plus") is True


def test_refresh_with_a_foreign_license_id_is_rejected(server, clock):
    activated(server)
    clock["now"] += 86400 + 10
    server.script = [
        (
            200,
            {
                "token": server.mint(
                    base64.b64encode(
                        bytes(nacl_signing.SigningKey(lic._key_path().read_bytes()).verify_key)
                    ).decode(),
                    lid="lic_zzzzzzzzzzzzzz",
                )
            },
        )
    ]
    with pytest.raises(lic.LicenseError) as e:
        lic.refresh()
    assert e.value.code == "server"


def test_release_unbinds_and_removes_the_token_but_keeps_the_key(server):
    activated(server)
    out = lic.release()
    assert out["ok"] and out["licensed"] is False
    ((path, body),) = server.calls
    assert path == "/v1/devices/release" and body["op"] == "release" and body["license_id"] == LID
    assert not lic._token_path().exists() and lic._key_path().exists()
    assert lic.has("review-plus") is False


def test_release_failure_keeps_the_token(server):
    activated(server)
    server.script = [(diagsend._Failure("network"), None)]
    with pytest.raises(lic.LicenseError):
        lic.release()
    assert lic.has("review-plus") is True


def test_checkout_new_purchase_has_no_renew_object(server):
    out = lic.checkout("pro_year", "en")
    assert out == {"ok": True, "url": "https://checkout.stripe.com/c/pay/cs_test_x"}
    ((path, body),) = server.calls
    assert path == "/v1/checkout" and body == {"lookup_key": "pro_year", "locale": "en"}
    assert not lic._key_path().exists()  # 新购不需要设备密钥、不要求有令牌


def test_checkout_renew_carries_a_signed_renew_object(server, clock):
    activated(server)
    clock["now"] = server.exp + 100  # 过期了也能续费
    out = lic.checkout("pro_year", "zh", renew=True)
    assert out["ok"]
    ((_, body),) = server.calls
    r = body["renew"]
    assert (
        r["op"] == "renew"
        and r["license_id"] == LID
        and set(r) == {"op", "license_id", "device_pub", "ts", "sig"}
    )
    assert body["lookup_key"] == "pro_year"


@pytest.mark.parametrize("lookup_key", [None, "", "a b", "x" * 101, "../x", 5])
def test_checkout_bad_lookup_key_is_client_error(server, lookup_key):
    with pytest.raises(lic.LicenseError) as e:
        lic.checkout(lookup_key)
    assert e.value.code == "client_error" and server.calls == []


def test_checkout_unknown_locale_falls_back_and_price_unavailable_maps(server):
    server.script = [err(422, "price_unavailable")]
    with pytest.raises(lic.LicenseError) as e:
        lic.checkout("pro", "zh-CN-x-evil")
    assert e.value.code == "price_unavailable"
    assert server.calls[0][1]["locale"] == "zh"


@pytest.mark.parametrize(
    "url",
    [
        "http://checkout.stripe.com/x",
        "https://evil.example/x",
        "https://checkout.stripe.com.evil.example/x",
        "https://u@checkout.stripe.com/x",
        "javascript:alert(1)",
        "",
        None,
        5,
    ],
)
def test_checkout_url_must_be_a_stripe_https_page(server, url):
    server.script = [(200, {"url": url})]
    with pytest.raises(lic.LicenseError) as e:
        lic.checkout("pro")
    assert e.value.code == "server"


def test_checkout_url_with_stripe_fragment_is_accepted(server):
    """Stripe 真实的 Checkout 地址末尾带 `#fid…` 片段（2026-11-23 测试环境实测）；拒了它，应用里的购买 / 续费就全坏。"""
    url = "https://checkout.stripe.com/c/pay/cs_test_a1B2#fidkdWxOYHwnPyd1blpxYHZxWjA0"
    server.script = [(200, {"url": url})]
    assert lic.checkout("pro") == {"ok": True, "url": url}


def test_failure_codes_are_the_adr_closed_set():
    assert set(lic.FAILURES) == {
        "invalid_code", "device_limit", "device_cooldown", "revoked", "expired", "price_unavailable",
        "rate_limited", "network", "server", "local_storage", "client_error",
    }  # fmt: skip
    assert set(lic.HTTP_STATUS) == set(lic.FAILURES)
    assert lic.OPS == {
        "activate",
        "refresh",
        "release",
        "renew",
        "pro_manifest",  # ADR 0198 §五
        "me",
        "ai_usage",  # Pro 页的两个只读接口
        "review_pass",  # 外部审阅加量凭证（ADR 0187 修订 2026-12-03）
        "ai_task",  # 内置 AI 网关开任务（ADR 0200 §四之一 A1）
        "plate_name",  # 创始铭牌名字公开（ADR 0193 修订 2026-12-14）
        "renewal_portal",  # 管理银行卡自动续费（ADR 0193 修订 2026-12-18）
    }
    assert (
        lic.FEATURES
        == {
            "hosted-ai",
            "review-plus",
            "quick-layout",
            "change-plan-rerun",
            "submission-pack",
            "mechanism-diagram",
            "style-brush",
        }
    )  # quick-layout：ADR 0199；change-plan-rerun：ADR 0206 §五；submission-pack：ADR 0216 §七；mechanism-diagram：ADR 0220；style-brush：ADR 0250


def test_background_refresh_thread_is_a_noop_when_disabled(monkeypatch):
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    lic.reset_for_tests()
    lic.start_background_refresh()
    assert not lic._started.is_set()


# ---------------------------------------------------------------------------
# 诊断包与脱敏
# ---------------------------------------------------------------------------
def test_scrub_covers_activation_codes_and_token_payloads(server):
    activated(server)
    env = json.loads(lic._token_path().read_text())["token"]
    for text in (
        f"activate failed for {CODE} twice",
        "code tvk-abcd-efgh-jkmn!",
        f'{{"payload":"{env["payload"]}"}}',
    ):
        out = diagnostictext.redact_text(text)
        assert "ABCD-EFGH" not in out.upper() and env["payload"] not in out, out
        assert "***" in out
    # 反证：普通文字不受影响
    assert diagnostictext.redact_text("TVK is a prefix; TVK-1 too") == "TVK is a prefix; TVK-1 too"


def test_license_dir_never_reaches_the_diagnostics_bundle(server, monkeypatch):
    import io
    import zipfile

    activated(server)
    secrets = [
        CODE,
        json.loads(lic._token_path().read_text())["token"]["payload"],
        _b64(lic._key_path().read_bytes()),
        lic._key_path().read_bytes().hex(),
        "m***@gmail.com",
    ]
    m.app.config["TESTING"] = True
    m.reset_projects()
    res = m.app.test_client().get("/api/diagnostics/bundle")
    assert res.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(res.data))
    assert z.namelist()
    for name in z.namelist():
        assert "license" not in name.lower() or name.endswith("README.md") is False
        body = z.read(name)
        for s in secrets:
            assert s.encode() not in body, f"{name} 带出了授权信息"
        assert lic._key_path().read_bytes() not in body


# ---------------------------------------------------------------------------
# 本机路由
# ---------------------------------------------------------------------------
@pytest.fixture
def client(monkeypatch):
    m.app.config["TESTING"] = True
    m.reset_projects()
    return m.app.test_client()


ROUTES = [
    ("GET", "/api/license/status"),
    ("POST", "/api/license/activate"),
    ("POST", "/api/license/refresh"),
    ("POST", "/api/license/release"),
    ("POST", "/api/license/checkout"),
    ("POST", "/api/license/renewal-portal"),
    ("POST", "/api/license/plate-public"),
]


def test_routes_exist_in_the_url_map_so_the_auth_enumeration_covers_them():
    have = {(meth, str(r.rule)) for r in m.app.url_map.iter_rules() for meth in r.methods}
    for route in ROUTES:
        assert route in have
    assert not any("/api/license" in p for p in m.security._PUBLIC_PATHS)


def test_routes_when_disabled(client, server, monkeypatch):
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    assert client.get("/api/license/status").get_json() == {"enabled": False}
    for method, path in ROUTES[1:]:
        res = client.open(path, method=method, json={})
        assert res.status_code == 404
        assert res.get_json()["enabled"] is False
    assert server.calls == []


def test_routes_end_to_end(client, server):
    assert client.get("/api/license/status").get_json()["state"] == "none"
    res = client.post("/api/license/activate", json={"code": CODE})
    body = res.get_json()
    assert (
        res.status_code == 200
        and body["ok"]
        and body["licensed"]
        and body["features"] == ["review-plus"]
    )
    assert "payload" not in json.dumps(body)
    assert client.get("/api/license/status").get_json()["licensed"] is True
    res = client.post("/api/license/refresh", json={})
    assert (
        res.status_code == 200 and res.get_json()["refreshed"] is False
    )  # 路由的刷新 force 只跳过 refresh_after；60 秒内刚尝试过（activate）不再发
    res = client.post(
        "/api/license/checkout", json={"lookup_key": "pro", "locale": "en", "renew": True}
    )
    assert res.get_json()["url"].startswith("https://checkout.stripe.com/")
    assert "renew" in server.calls[-1][1]
    res = client.post("/api/license/release", json={})
    assert res.status_code == 200 and res.get_json()["licensed"] is False


def test_route_failures_use_the_closed_codes(client, server):
    server.script = [err(409, "device_limit")]
    res = client.post("/api/license/activate", json={"code": CODE})
    assert res.status_code == 409
    assert res.get_json() == {"ok": False, "error": "device_limit", "code": "license_device_limit"}
    res = client.post("/api/license/activate", json={"code": 5})
    assert res.status_code == 400 and res.get_json()["error"] == "invalid_code"
    res = client.post("/api/license/checkout", json={})
    assert res.get_json()["error"] == "client_error"


# ---------------------------------------------------------------------------
# 创始会员标记（founding_no / founding_since）
# ---------------------------------------------------------------------------
FOUNDING = {"founding_no": 37, "founding_since": 1_763_000_000}


def test_status_has_no_founding_for_a_regular_license(server):
    activated(server)
    assert "founding" not in lic.status()


def test_status_carries_founding_when_the_signed_token_has_it(server, clock):
    server.exp = 1_798_113_375  # The ordinary expiration also contains the digits 37.
    clock["now"] = server.exp - 30 * 86400
    activated(server)
    regular = lic.status()
    assert regular["state"] == "active"
    assert regular["exp"] == server.exp

    server.extra = dict(FOUNDING)
    activated(server)
    assert lic.status() == {
        **regular,
        "founding": {"no": 37, "since": 1_763_000_000, "name": "", "public": False},
    }


def test_founding_survives_expiry_and_lapse_but_not_revocation(server, clock):
    server.extra = dict(FOUNDING)
    activated(server)
    clock["now"] += 14 * 86400 + 5  # lapsed
    st = lic.status()
    assert st["state"] == "lapsed" and st["founding"]["no"] == 37
    clock["now"] = server.exp + 5
    st = lic.status()
    assert st["state"] == "expired" and st["founding"]["no"] == 37
    # 服务端判吊销：标记不给
    rec = json.loads(lic._token_path().read_text())
    rec["state"] = "revoked"
    lic._token_path().write_text(json.dumps(rec))
    st = lic.status()
    assert st["state"] == "revoked" and "founding" not in st


@pytest.mark.parametrize(
    "extra",
    [
        {"founding_no": 0, "founding_since": 1_763_000_000},
        {"founding_no": 1000, "founding_since": 1_763_000_000},
        {"founding_no": -3, "founding_since": 1_763_000_000},
        {"founding_no": True, "founding_since": 1_763_000_000},
        {"founding_no": 5.0, "founding_since": 1_763_000_000},
        {"founding_no": "5", "founding_since": 1_763_000_000},
        {"founding_no": 5, "founding_since": 0},
        {"founding_no": 5, "founding_since": -1},
        {"founding_no": 5, "founding_since": True},
        {"founding_no": 5, "founding_since": "1763000000"},
        {"founding_no": 5},
        {"founding_since": 1_763_000_000},
    ],
)
def test_malformed_founding_is_treated_as_absent_and_never_raises(server, extra):
    server.extra = extra
    activated(server)
    st = lic.status()
    assert "founding" not in st
    assert st["state"] == "active" and st["licensed"] is True  # 授权本身不受影响


def test_founding_bounds_are_inclusive(server):
    for no in (1, 999):
        server.extra = {"founding_no": no, "founding_since": 1}
        lic.activate(CODE)
        assert lic.status()["founding"] == {"no": no, "since": 1, "name": "", "public": False}


def test_unsigned_founding_cannot_be_forged_by_editing_the_token(server):
    activated(server)

    def tamper(env):
        raw = json.loads(base64.b64decode(env["payload"]))
        raw.update(FOUNDING)
        env["payload"] = _b64(json.dumps(raw, separators=(",", ":")).encode())

    _rewrite(tamper)
    assert "founding" not in lic.status()


# ---------------------------------------------------------------------------
# 铭牌刻字：只存本机，不联网，不进令牌 / 诊断包
# ---------------------------------------------------------------------------
def test_plate_name_roundtrip_is_local_only_and_in_the_license_dir(server):
    server.extra = dict(FOUNDING)
    activated(server)
    assert lic.status()["founding"]["name"] == ""
    n = len(server.calls)
    out = lic.set_plate_name("  林小雨  ")
    assert out["founding"]["name"] == "林小雨" and lic.plate_name() == "林小雨"
    assert len(server.calls) == n  # 零网络
    p = lic._plate_path()
    assert p.parent == lic._token_path().parent and p.parent.name == "license"
    if os.name != "nt":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    # 令牌文件里没有名字
    assert "林小雨" not in lic._token_path().read_text(encoding="utf-8")
    lic.set_plate_name("")
    assert not p.exists() and lic.status()["founding"]["name"] == ""


def test_plate_name_is_cleaned_and_capped(server):
    server.extra = dict(FOUNDING)
    activated(server)
    lic.set_plate_name("a\n\tb\x00c" + "x" * 100)
    got = lic.plate_name()
    assert len(got) == lic.PLATE_NAME_MAX
    assert "\n" not in got and "\x00" not in got and "\t" not in got
    with pytest.raises(lic.LicenseError) as e:
        lic.set_plate_name(123)  # type: ignore[arg-type]
    assert e.value.code == "client_error"


def test_plate_name_survives_release_and_reactivation_and_junk_file_is_empty(server):
    server.extra = dict(FOUNDING)
    activated(server)
    lic.set_plate_name("林小雨")
    lic.release()
    assert lic.plate_name() == "林小雨"
    lic._plate_path().write_text("{not json", encoding="utf-8")
    assert lic.plate_name() == ""
    lic._plate_path().write_text(json.dumps({"name": ["x"]}), encoding="utf-8")
    assert lic.plate_name() == ""


def test_plate_name_is_not_in_status_for_non_founders_and_route_is_gated(
    server, monkeypatch, client
):
    activated(server)
    lic.set_plate_name("路人")
    assert "founding" not in lic.status()
    r = client.post("/api/license/plate-name", json={"name": "林小雨"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    assert client.post("/api/license/plate-name", json={"name": "x"}).status_code == 404


# ---------------------------------------------------------------------------
# 铭牌公开（默认关；勾选才把名字发给授权服务，取消即撤下）
# ---------------------------------------------------------------------------
def _founder(server):
    server.extra = dict(FOUNDING)
    activated(server)


def _plate_calls(server):
    return [(p, b) for p, b in server.calls if p == "/v1/founding/name"]


def test_plate_public_defaults_off_with_zero_network(server):
    _founder(server)
    assert lic.status()["founding"]["public"] is False
    lic.set_plate_name("林小雨")
    lic.set_plate_name("林小雨2")
    lic.set_plate_name("")
    assert server.calls == []
    lic._plate_sync()
    assert lic.plate_sync_pending() is False and server.calls == []


def test_plate_public_check_sends_name_and_uncheck_sends_null(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [(200, {"state": "ok", "shown": True})]
    out = lic.set_plate_public(True)
    assert out["ok"] is True and out["founding"]["public"] is True
    (path, body) = _plate_calls(server)[-1]
    assert path == "/v1/founding/name" and body["op"] == "plate_name"
    assert body["license_id"] == LID and body["name"] == "林小雨"
    assert lic.plate_sync_pending() is False
    server.script = [(200, {"state": "ok", "shown": False})]
    out = lic.set_plate_public(False)
    assert out["founding"]["public"] is False
    assert _plate_calls(server)[-1][1]["name"] is None
    assert lic.plate_sync_pending() is False
    assert lic.plate_name() == "林小雨"  # 本机名字还在


def test_plate_rename_while_public_resyncs_and_clear_withdraws(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [(200, {"state": "ok"}), (200, {"state": "ok"}), (200, {"state": "ok"})]
    lic.set_plate_public(True)
    lic.set_plate_name("小雨")
    assert _plate_calls(server)[-1][1]["name"] == "小雨"
    out = lic.set_plate_name("")
    assert _plate_calls(server)[-1][1]["name"] is None
    assert out["founding"]["public"] is False and out["founding"]["name"] == ""
    assert not lic._plate_path().exists()  # 撤下成功后回到出厂状态


def test_plate_uncheck_during_publish_ack_is_not_lost(server, monkeypatch):
    """勾选的确认正要写回时用户取消勾选（比较完、写回前那一下）：取消不得被覆盖成「已同步的公开」，撤下要照样发出去。"""
    import threading

    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [(200, {"state": "ok", "shown": True}), (200, {"state": "ok", "shown": False})]
    real_write, done, worker = lic._plate_write, threading.Event(), []

    def write(name, public, synced):
        if public and synced and not worker:
            # 界面线程恰在此刻取消勾选；修好后它要等这次确认写完才能落盘
            t = threading.Thread(target=lambda: (lic.set_plate_public(False), done.set()))
            worker.append(t)
            t.start()
            t.join(0.3)
        return real_write(name, public, synced)

    monkeypatch.setattr(lic, "_plate_write", write)
    lic.set_plate_public(True)
    assert done.wait(5)
    assert [b["name"] for _, b in _plate_calls(server)] == ["林小雨", None]
    assert lic.plate_public() is False and lic.plate_sync_pending() is False


def test_plate_sync_failure_stays_pending_and_refresh_loop_retries(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [err(500, "server")]
    out = lic.set_plate_public(True)  # 不因网络失败报错
    assert out["ok"] is True and out["founding"]["public"] is True
    assert lic.plate_sync_pending() is True
    server.script = [(200, {"state": "revoked"})]
    lic._plate_sync()
    assert lic.plate_sync_pending() is True
    server.script = [(200, {"state": "ok"})]
    lic._plate_sync()  # 后台刷新每轮做的就是这个
    assert lic.plate_sync_pending() is False
    n = len(server.calls)
    lic._plate_sync()
    assert len(server.calls) == n


def test_plate_pending_withdraw_is_retried_after_uncheck_failure(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [(200, {"state": "ok"}), (200, {"state": "x"})]
    lic.set_plate_public(True)
    lic.set_plate_public(False)
    assert lic.plate_sync_pending() is True and lic.plate_public() is False
    server.script = [(200, {"state": "ok"})]
    lic._plate_sync()
    assert _plate_calls(server)[-1][1]["name"] is None and lic.plate_sync_pending() is False


def test_plate_not_a_founding_member_409_turns_public_off(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [err(409, "client_error")]
    out = lic.set_plate_public(True)
    assert out["founding"]["public"] is False
    assert lic.plate_sync_pending() is False and lic.plate_name() == "林小雨"


def test_plate_server_400_does_not_uncheck(server):
    _founder(server)
    lic.set_plate_name("林小雨")
    server.script = [err(400, "client_error")]
    lic.set_plate_public(True)
    assert lic.plate_public() is True and lic.plate_sync_pending() is True


def test_old_plate_file_without_new_keys_reads_public_false(server):
    _founder(server)
    p = lic._plate_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"v": 1, "name": "老用户"}), encoding="utf-8")
    assert lic.plate_public() is False and lic.plate_name() == "老用户"
    assert lic.status()["founding"] == {
        **lic.status()["founding"],
        "name": "老用户",
        "public": False,
    }
    assert lic.plate_sync_pending() is False and server.calls == []


def test_set_plate_public_rejects_non_bool_and_route_works(server, client):
    _founder(server)
    for bad in ("true", 1, None):
        with pytest.raises(lic.LicenseError) as e:
            lic.set_plate_public(bad)  # type: ignore[arg-type]
        assert e.value.code == "client_error"
    assert server.calls == []
    client.post("/api/license/plate-name", json={"name": "林小雨"})
    server.script = [(200, {"state": "ok"})]
    r = client.post("/api/license/plate-public", json={"public": True})
    assert r.status_code == 200 and r.get_json()["founding"]["public"] is True
    assert client.post("/api/license/plate-public", json={"public": "yes"}).status_code == 400


def test_plate_op_is_in_the_signing_closed_set():
    assert "plate_name" in lic.OPS


# ---------------------------------------------------------------------------
# Pro 页的两个只读接口：/v1/me（账户）与 /v1/ai/usage（内置 AI 用量）——失败一律静默降级
# ---------------------------------------------------------------------------
def _me(**over):
    base = {
        "state": "active",
        "tier": "founding_year_cny",
        "term_days": 365,
        "paid_at": 1_795_000_000,
        "exp": 1_826_536_000,
        "devices": {"used": 1, "limit": 2},
    }
    return (200, {**base, **over})


def test_account_maps_tier_and_signs_with_op_me(server):
    activated(server)
    server.script = [_me()]
    out = lic.account()
    assert out == {
        "ok": True,
        "tier": {"key": "year", "term_days": 365},
        "devices": {"used": 1, "limit": 2},
        "paid_at": 1_795_000_000,
        "exp": 1_826_536_000,
    }
    path, body = server.calls[-1]
    assert path == "/v1/me" and body["op"] == "me" and body["license_id"] == LID
    nacl_signing.VerifyKey(base64.b64decode(body["device_pub"])).verify(
        lic.signed_bytes(body), base64.b64decode(body["sig"])
    )


@pytest.mark.parametrize(
    ("lookup", "key"),
    [
        ("year_usd", "year"),
        ("founding_year_usd", "year"),
        ("season_90_cny", "season"),
        ("sprint_30_usd", "sprint"),
        ("team_year_cny", "other"),
        ("", "other"),
    ],
)
def test_account_tier_keys(server, lookup, key):
    activated(server)
    server.script = [_me(tier=lookup)]
    assert lic.account()["tier"]["key"] == key


def test_account_without_a_token_is_silent_and_offline(server):
    assert lic.account() == {"ok": False}
    assert server.calls == []


@pytest.mark.parametrize(
    "reply",
    [
        err(403, "revoked"),
        err(404, "invalid_code"),
        err(500, "server"),
        (200, {"state": "active"}),
        _me(term_days=0),
        _me(devices={"used": -1, "limit": 2}),
        _me(devices="x"),
        _me(exp="soon"),
        _me(tier=7),
        (200, ["not", "an", "object"]),
    ],
)
def test_account_failures_degrade_silently(server, reply):
    activated(server)
    server.script = [reply]
    assert lic.account() == {"ok": False}


def test_account_network_error_is_silent(server):
    activated(server)
    server.script = [(diagsend._Failure("network"), None)]
    assert lic.account() == {"ok": False}


def test_account_revoked_marks_the_local_token(server):
    activated(server)
    server.script = [(200, {"state": "revoked"})]
    assert lic.account() == {"ok": False}
    assert lic.status()["state"] == "revoked" and lic.has("review-plus") is False


def test_account_expired_license_still_reads(server, clock):
    activated(server)
    clock["now"] = server.exp + 5
    server.script = [_me(state="expired")]
    assert lic.account()["ok"] is True


def test_account_reports_auto_renew_only_when_well_formed(server, clock):
    activated(server)
    for raw, want in [
        ({"next_at": 1_800_000_000}, {"next_at": 1_800_000_000}),
        ({"next_at": None}, {"next_at": None}),  # 本期的钱还没到账
        (None, None),
        ({"next_at": "soon"}, None),
        ([], None),
    ]:
        clock["now"] += lic.READ_TTL_S + 1
        server.script = [_me(auto_renew=raw)]
        out = lic.account()
        assert out["ok"] and out.get("auto_renew") == want


def test_renewal_portal_is_signed(server):
    activated(server)
    url = "https://billing.stripe.com/p/session/test_x"
    server.script = [(200, {"url": url})]
    assert lic.renewal_portal("en") == {"ok": True, "url": url}
    path, body = server.calls[-1]
    assert path == "/v1/renewal/portal" and body["license_id"] == LID and body["locale"] == "en"
    server._check_sig(path, body, "renewal_portal")


def test_account_is_not_cached_while_auto_renewing(server):
    """打开管理页后先回来一次、再去取消：一分钟内第二次回来也要读到已取消，不是第一次回来存下的旧状态。"""
    activated(server)
    on = _me(auto_renew={"next_at": 1_800_000_000})
    server.script = [on, (200, {"url": "https://billing.stripe.com/p/session/test_x"}), on, _me()]
    assert "auto_renew" in lic.account()
    lic.renewal_portal()
    assert "auto_renew" in lic.account()  # 还没取消就切回来
    assert "auto_renew" not in lic.account()  # 取消后再切回来，时钟没动


def test_renewal_portal_without_a_token_is_offline_and_rejects_foreign_urls(server):
    with pytest.raises(lic.LicenseError) as e:
        lic.renewal_portal()
    assert e.value.code == "client_error" and server.calls == []
    activated(server)
    server.script = [(200, {"url": "https://billing.stripe.com.evil.example/x"})]
    with pytest.raises(lic.LicenseError) as e:
        lic.renewal_portal()
    assert e.value.code == "server"


def test_read_endpoints_cache_for_a_minute(server, clock):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [_me(), _me(exp=1)]
    lic.account()
    lic.account()
    assert [p for p, _b in server.calls].count("/v1/me") == 1
    clock["now"] += lic.READ_TTL_S + 1
    assert lic.account()["exp"] == 1


def test_ai_usage_is_used_ratio_rounded(server):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [(200, {"remaining": 0.75})]
    assert lic.ai_usage() == {"agent_used": 0.25}
    path, body = server.calls[-1]
    assert path == "/v1/ai/usage" and body["op"] == "ai_usage"


@pytest.mark.parametrize(
    ("reply", "want"),
    [
        ((200, {"remaining": 0}), 1.0),
        ((200, {"remaining": 1}), 0.0),
        ((200, {"remaining": 0.333}), 0.67),
        ((200, {"remaining": 5}), 0.0),  # 越界先夹到 0–1
        ((200, {"remaining": -1}), 1.0),
        ((200, {"remaining": None}), None),
        ((200, {"remaining": "x"}), None),
        ((200, {"remaining": True}), None),
        ((200, {}), None),
        (err(403, "not_entitled"), None),
        (err(500, "server"), None),
    ],
)
def test_ai_usage_edge_values_and_failures(server, reply, want):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [reply]
    assert lic.ai_usage() == {"agent_used": want}


@pytest.mark.parametrize(
    ("extra", "want"),
    [
        (
            {"period": {"kind": "refill", "at": 1803000000}},
            {"period": {"kind": "refill", "at": 1803000000}},
        ),
        (
            {"period": {"kind": "until", "at": 1803000000}},
            {"period": {"kind": "until", "at": 1803000000}},
        ),
        ({"period": {"kind": "daily", "x": 1}}, {"period": {"kind": "daily"}}),
        ({"day_reset_at": 1803000000}, {"day_reset_at": 1803000000}),
        (
            {"period": {"kind": "refill", "at": 1803000000, "front_days": 90}},
            {"period": {"kind": "refill", "at": 1803000000, "front_days": 90}},
        ),
        (
            {"period": {"kind": "refill", "at": 1803000000, "front_days": "90"}},
            {"period": {"kind": "refill", "at": 1803000000}},
        ),
        # 形状不对：当没有，比例照给
        ({"period": {"kind": "refill"}}, {}),
        ({"period": {"kind": "until", "at": True}}, {}),
        ({"period": {"kind": "later", "at": 1803000000}}, {}),
        ({"period": "daily", "day_reset_at": "soon"}, {}),
        ({"period": {"kind": "until", "at": 10**15}, "day_reset_at": -1}, {}),
    ],
)
def test_ai_usage_passes_the_quota_period_through_only_when_well_formed(server, extra, want):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [(200, {"remaining": 0.5, **extra})]
    assert lic.ai_usage() == {"agent_used": 0.5, **want}


@pytest.mark.parametrize(
    "field",
    [
        lambda at: {"day_reset_at": at},
        lambda at: {"period": {"kind": "refill", "at": at}},
    ],
)
def test_ai_usage_cache_ends_when_its_reset_time_passes(server, monkeypatch, field):
    server.features = ["hosted-ai"]
    activated(server)
    start = lic._now()
    at = int(start) + 10
    server.script = [(200, {"remaining": 0.5, **field(at)}), (200, {"remaining": 0.9})]
    assert lic.ai_usage() == {"agent_used": 0.5, **field(at)}
    assert lic.ai_usage() == {"agent_used": 0.5, **field(at)}  # 时限前走缓存
    monkeypatch.setattr(lic, "_now", lambda: float(at))
    assert lic.ai_usage() == {"agent_used": 0.1}


def test_ai_usage_null_remaining_logs_a_distinct_code(server, caplog):
    """服务端 200 但 remaining:null（账上金额没补齐）≠ 成功：日志码要能分开，且不进缓存（下次照常再问）。"""
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [(200, {"remaining": None}), (200, {"remaining": 0.5})]
    with caplog.at_level("INFO"):
        assert lic.ai_usage() == {"agent_used": None}
        assert "ai_usage remaining_unknown" in caplog.text
        assert lic.ai_usage() == {"agent_used": 0.5}
        assert "ai_usage ok" in caplog.text


def test_ai_usage_without_the_feature_or_token_is_offline(server):
    assert lic.ai_usage() == {"agent_used": None}  # 没有令牌
    activated(server)  # 令牌里只有 review-plus
    assert lic.ai_usage() == {"agent_used": None}
    assert server.calls == []


def test_ai_usage_network_error_is_silent(server):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [(diagsend._Failure("network"), None)]
    assert lic.ai_usage() == {"agent_used": None}


def test_pro_page_routes_are_gated_and_silent(server, client, monkeypatch):
    server.features = ["hosted-ai"]
    activated(server)
    server.script = [_me(), (200, {"remaining": 0.5})]
    r = client.get("/api/license/account")
    assert r.status_code == 200 and r.get_json()["ok"] is True
    r = client.get("/api/license/usage")
    assert r.status_code == 200 and r.get_json() == {"agent_used": 0.5}
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    assert client.get("/api/license/account").status_code == 404
    assert client.get("/api/license/usage").status_code == 404


def test_pro_name_is_one_constant_on_both_sides():
    """`engine/brand.py` 与 `web/src/lib/brand.ts` 的 `PRO_NAME` 是同一个名字（严格同源对，维护者 2026-11-24：中英文都叫 Pro）。"""
    import re
    from pathlib import Path

    from tavotto.engine import brand as engine_brand

    brand_ts = (Path(__file__).resolve().parent.parent / "web/src/lib/brand.ts").read_text(
        encoding="utf-8"
    )
    (ts,) = re.findall(r"^export const PRO_NAME = '([^']+)'$", brand_ts, re.M)
    assert engine_brand.PRO_NAME == ts == "Pro"


# ---------------------------------------------------------------------------
# 买断（ADR 0230 §四）：令牌可选字段 perpetual
# ---------------------------------------------------------------------------
LOCAL = ["change-plan-rerun", "quick-layout"]


def _perpetual_server(server):
    server.features = ["hosted-ai", *LOCAL]
    server.extra = {
        "perpetual": {"features": LOCAL, "maint_until": int(server.now()) + 365 * 86400}
    }


def test_perpetual_features_survive_exp_and_offline_grace(server, clock):
    _perpetual_server(server)
    activated(server)
    clock["now"] = server.exp + 10 * 365 * 86400  # 在线期过后多年、常年断网
    assert lic.has("quick-layout") is True
    assert lic.has("hosted-ai") is False  # 在线服务照常到期
    st = lic.status()
    assert st["state"] == "perpetual" and st["licensed"] is True
    assert st["features"] == LOCAL and st["perpetual"]["features"] == LOCAL


def test_perpetual_during_the_online_year_is_merged_into_features(server):
    _perpetual_server(server)
    activated(server)
    st = lic.status()
    assert st["state"] == "active" and st["features"] == [
        "change-plan-rerun",
        "hosted-ai",
        "quick-layout",
    ]


def test_perpetual_lapsed_offline_keeps_local_features(server, clock):
    _perpetual_server(server)
    activated(server)
    clock["now"] += 14 * 86400 + 5  # 过了断网宽限、在线期内
    assert lic.has("hosted-ai") is False
    assert lic.has("quick-layout") is True
    st = lic.status()
    assert st["state"] == "lapsed" and st["licensed"] and "hosted-ai" not in st["features"]


def test_perpetual_needs_this_device_and_not_revoked(server, clock):
    _perpetual_server(server)
    activated(server)
    clock["now"] = server.exp + 5
    lic._mark("expired")
    assert lic.has("quick-layout") is True  # 服务端标的 expired 不挡买断
    lic._mark("revoked")
    assert lic.has("quick-layout") is False
    assert "perpetual" not in lic.status()


def test_perpetual_for_another_device_fails(server, clock):
    _perpetual_server(server)
    activated(server)

    def other_device(env):
        payload = json.loads(base64.b64decode(env["payload"]))
        payload["device"] = "0" * 64
        raw = json.dumps(payload, separators=(",", ":")).encode()
        env["payload"] = _b64(raw)
        env["sig"] = _b64(server.signing.sign(raw).signature)

    _rewrite(other_device)
    clock["now"] = server.exp + 5
    assert lic.has("quick-layout") is False


@pytest.mark.parametrize(
    "bad",
    [
        {"features": "quick-layout", "maint_until": 1},
        {"features": ["quick-layout"]},
        ["quick-layout"],
        {"features": ["time-travel"], "maint_until": 1},
    ],
)
def test_malformed_perpetual_grants_nothing(server, clock, bad):
    server.extra = {"perpetual": bad}
    activated(server)
    clock["now"] = server.exp + 5
    assert lic.has("quick-layout") is False
    assert lic.has("time-travel") is False


def test_pass_without_perpetual_still_expires(server, clock):
    # 反证：第二条路径只认 perpetual，通行证照旧在 exp 后置灰
    server.features = LOCAL
    activated(server)
    clock["now"] = server.exp + 5
    assert lic.has("quick-layout") is False
    assert lic.status()["state"] == "expired"


def test_activation_after_the_online_year_accepts_a_lifetime_token(server, clock):
    # 在线期过后重装 / 换机：服务端签的令牌 exp 已过，但带 perpetual，要能落盘（Codex #2552 P1）
    _perpetual_server(server)
    server.exp = int(clock["now"]) - 10
    lic.activate(CODE)
    assert lic.has("quick-layout") is True
    assert lic.has("hosted-ai") is False
    assert lic.status()["state"] == "perpetual"


def test_refresh_after_the_online_year_saves_the_lifetime_token(server, clock):
    activated(server)  # 退款期内激活：令牌还不带 perpetual
    clock["now"] = server.exp + 400 * 86400  # 断网到在线期与维护期都过了
    assert lic.has("quick-layout") is False
    _perpetual_server(server)
    server.exp = int(clock["now"]) - 10
    lic.refresh(force=True)
    assert lic.has("quick-layout") is True


def test_expired_token_without_perpetual_is_still_rejected(server, clock):
    # 反证：放宽只为带 perpetual 的；过期的普通令牌照旧是 server、不落盘
    server.exp = int(clock["now"]) - 10
    with pytest.raises(lic.LicenseError) as e:
        lic.activate(CODE)
    assert e.value.code == "server"
    assert not lic._token_path().exists()
    server.extra = {"perpetual": {"features": [], "maint_until": 1}}
    with pytest.raises(lic.LicenseError):
        lic.activate(CODE)


# ---------------------------------------------------------------------------
# 外部审阅加量凭证（ADR 0187 修订 2026-12-03）：Pro 在线期内向授权服务换；其余一律 None、不报错
# ---------------------------------------------------------------------------
RPUB = "A" * 43


def _pass_reply(exp: int):
    inner = base64.b64encode(
        json.dumps({"v": 1, "kind": "review_pass", "exp": exp}).encode()
    ).decode()
    return (200, {"pass": {"payload": inner, "sig": "c2ln", "kid": KID}})


def test_review_pass_fetched_once_and_cached_until_near_expiry(server, clock):
    activated(server)
    server.script = [_pass_reply(int(clock["now"]) + 26 * 3600)]
    h = lic.review_pass(RPUB)
    env = json.loads(base64.urlsafe_b64decode(h + "=" * (-len(h) % 4)))
    assert env["kid"] == KID and env["sig"] == "c2ln"
    path, body = server.calls[-1]
    assert path == "/v1/review/pass" and body["op"] == "review_pass"
    assert body["review_pub"] == RPUB and body["license_id"] == LID
    assert lic.review_pass(RPUB) == h
    assert len(server.calls) == 1  # 第二次走缓存
    clock["now"] += 25.5 * 3600  # 距到期不足 1 小时：换新的
    server.script = [_pass_reply(int(clock["now"]) + 26 * 3600)]
    lic.review_pass(RPUB)
    assert len(server.calls) == 2


@pytest.mark.parametrize("features", [["hosted-ai"], []])
def test_review_pass_needs_review_plus(server, features):
    server.features = features
    activated(server)
    assert lic.review_pass(RPUB) is None
    assert server.calls == []


def test_review_pass_none_after_online_year_and_without_token(server, clock):
    assert lic.review_pass(RPUB) is None  # 没激活：零网络
    activated(server)
    clock["now"] = server.exp + 10
    assert lic.review_pass(RPUB) is None
    assert server.calls == []


@pytest.mark.parametrize(
    "reply",
    [
        err(403, "not_entitled"),
        (200, {"pass": "x"}),
        (200, {"pass": {"payload": "!!", "sig": "s", "kid": "k"}}),
        (200, {"pass": {"payload": base64.b64encode(b"{}").decode(), "sig": "s", "kid": "k"}}),
        diagsend._Failure("network"),
    ],
)
def test_review_pass_failures_are_silent(server, reply):
    activated(server)
    server.script = [(reply, None) if isinstance(reply, Exception) else reply]
    assert lic.review_pass(RPUB) is None


def test_production_live_is_on_for_1_0():
    """维护者 2026-11-30 同意随 1.0 打开（ADR 0193 §七 第 5 步）：正式安装用内置端点。关回去要单独一个 PR 改这条。"""
    assert lic.PRODUCTION_LIVE is True
