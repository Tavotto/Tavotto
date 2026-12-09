"""一键排版「免费试用一次」（ADR 0193 §四之二 / ADR 0199「试用」）：试用令牌的签名、设备绑定、过期、用掉之后不再有，
以及 `quicklayout.authorize` / `settle` 与 `plan` 的放行规则。出站全部打桩 `diagsend._send`，「服务端」沿用 `test_license.FakeServer`。"""

from __future__ import annotations

import base64
import json
import threading
import time

import pytest

from tavotto import app as m
from tavotto.engine import diagsend, license as lic, proinstall, quicklayout
from test_license import ENDPOINT, FakeServer, _b64, _rewrite, err

TRL = "trl_abcdefghijklmn"


class TrialServer(FakeServer):
    """在 FakeServer 上加 /v1/trial 与 /v1/trial/consume（规则同 serverless/license/src/trial.ts）。"""

    def __init__(self, now=time.time):
        super().__init__(now)
        self.used = False
        self.ttl = 7200
        self.trial_overrides: dict = {}

    def mint_trial(self, device_pub_b64: str, **over) -> dict:
        iat = int(self.now())
        exp = iat + self.ttl
        return self.mint(
            device_pub_b64,
            **{
                "lid": TRL,
                "features": ["quick-layout"],
                "trial": True,
                "uses": 1,
                "exp": exp,
                "refresh_after": exp,
                "offline_until": exp,
                "email_hint": "",
                **self.trial_overrides,
                **over,
            },
        )

    def __call__(self, req, timeout, limit=0):
        path = req.full_url.removeprefix(ENDPOINT)
        if path in ("/v1/trial", "/v1/trial/consume") and not self.script:
            body = json.loads(req.data.decode())
            self.calls.append((path, body))
            if path == "/v1/trial":
                self._check_sig(path, body, "trial")
                if self.used:
                    return self._ok({"state": "used"})
                return self._ok({"token": self.mint_trial(body["device_pub"])})
            self._check_sig(path, body, "trial_consume")
            self.used = True
            return self._ok({"ok": True})
        return super().__call__(req, timeout, limit)


@pytest.fixture
def tserver(monkeypatch, tmp_path):
    monkeypatch.delenv(lic.ENV_HARD_OFF, raising=False)
    monkeypatch.delenv(diagsend.ENV_DEV_LOOPBACK, raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(lic.ENV_ENDPOINT, ENDPOINT)
    srv = TrialServer(now=lambda: lic._time())
    monkeypatch.setenv(lic.ENV_TEST_PUBKEY, srv.pubkey_b64)
    monkeypatch.setattr(diagsend, "_send", srv)
    lic.reset_for_tests()
    yield srv
    # 记账的后台线程按「当时的数据目录」读写：不等它们收尾会漏进下一个用例
    for t in [t for t in threading.enumerate() if t.name == "trial-report"]:
        t.join(5)
    lic.reset_for_tests()


@pytest.fixture
def clock(monkeypatch):
    t = {"now": time.time()}
    monkeypatch.setattr(lic, "_time", lambda: t["now"])
    return t


def _wait(cond, secs=3.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def _paths(srv):
    return [p for p, _ in srv.calls]


def _token_payload():
    env = json.loads(lic._token_path().read_text())["token"]
    return json.loads(base64.b64decode(env["payload"]))


# ---------------------------------------------------------------------------
# 本机判断：没有授权才有试用，不联网
# ---------------------------------------------------------------------------
def test_fresh_install_has_trial_and_status_says_so_without_network(tserver):
    assert lic.has_trial("quick-layout") is True
    assert lic.has_trial("hosted-ai") is False  # 只有一键排版能试
    assert lic.status()["trial_available"] is True
    assert tserver.calls == []


def test_a_real_token_ends_the_trial_offer_even_when_expired(tserver, clock):
    lic.activate("TVK-ABCD-EFGH-JKMN")
    assert lic.has_trial("quick-layout") is False
    assert lic.status()["trial_available"] is False
    clock["now"] += 90 * 86400  # 老用户的授权过期了：也不再给试用
    assert lic.has_trial("quick-layout") is False
    with pytest.raises(lic.LicenseError) as exc:
        lic.trial_begin("quick-layout")
    assert exc.value.code == "trial_used"
    assert "/v1/trial" not in _paths(tserver)


def test_disabled_feature_means_no_trial(monkeypatch, tserver):
    monkeypatch.setenv(lic.ENV_HARD_OFF, "1")
    assert lic.has_trial("quick-layout") is False
    assert "trial_available" not in lic.status()


# ---------------------------------------------------------------------------
# 试用令牌：签发 / 不是授权 / 设备绑定 / 过期
# ---------------------------------------------------------------------------
def test_trial_begin_stores_a_signed_device_bound_short_token_that_is_not_a_license(tserver):
    lic.trial_begin("quick-layout")
    assert _paths(tserver) == ["/v1/trial"]
    body = tserver.calls[0][1]
    assert set(body) == {"op", "ts", "device_pub", "sig"}  # 只有设备签名，没有任何项目信息
    p = _token_payload()
    assert p["features"] == ["quick-layout"] and p["trial"] is True and p["uses"] == 1
    assert p["exp"] - p["iat"] == 7200 and p["offline_until"] == p["exp"]
    assert p["device"] == lic._device_hash()
    # 不是授权：has / status / token_envelope / 解绑 / 账户都不认
    assert lic.has("quick-layout") is False
    st = lic.status()
    assert st["licensed"] is False and st["state"] == "none" and st["features"] == []
    assert st["trial_available"] is True  # 令牌在、但还没用掉
    assert lic.token_envelope() is None
    assert lic.trial_token_present() is True


def test_trial_token_signature_is_checked(tserver):
    def forge(env):
        raw = json.loads(base64.b64decode(env["payload"]))
        raw["features"] = ["quick-layout", "hosted-ai"]
        env["payload"] = _b64(json.dumps(raw, separators=(",", ":")).encode())

    lic.trial_begin("quick-layout")
    _rewrite(forge)
    assert lic.trial_token_present() is False  # 验签不过
    assert lic.has("hosted-ai") is False


def test_a_token_for_another_device_is_refused(tserver, monkeypatch):
    other = TrialServer()
    other_key = __import__("nacl.signing", fromlist=["SigningKey"]).SigningKey.generate()
    monkeypatch.setattr(
        tserver,
        "mint_trial",
        lambda pub, **o: TrialServer.mint_trial(tserver, _b64(bytes(other_key.verify_key)), **o),
    )
    del other
    with pytest.raises(lic.LicenseError) as exc:
        lic.trial_begin("quick-layout")
    assert exc.value.code == "server"
    assert lic.trial_token_present() is False


def test_token_copied_to_another_machine_does_not_count(tserver, tmp_path, monkeypatch):
    lic.trial_begin("quick-layout")
    copied = lic._token_path().read_bytes()
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "other"))
    lic._token_path().parent.mkdir(parents=True)
    lic._token_path().write_bytes(copied)
    lic.sign_op("trial", {})  # 另一台机器自己的设备密钥
    assert lic.trial_token_present() is False


def test_expired_token_is_refetched_and_unexpired_one_is_reused(tserver, clock):
    lic.trial_begin("quick-layout")
    lic.trial_begin("quick-layout")
    assert _paths(tserver).count("/v1/trial") == 1  # 没过期：零网络
    clock["now"] += 7201
    assert lic.trial_token_present() is False
    lic.trial_begin("quick-layout")
    assert _paths(tserver).count("/v1/trial") == 2  # 签发不扣次数：过期了再要一张
    assert lic.has_trial("quick-layout") is True


def test_server_says_used_stops_the_offer_for_good(tserver):
    tserver.used = True
    with pytest.raises(lic.LicenseError) as exc:
        lic.trial_begin("quick-layout")
    assert exc.value.code == "trial_used"
    assert lic.has_trial("quick-layout") is False
    assert lic.status()["trial_available"] is False
    n = len(tserver.calls)
    with pytest.raises(lic.LicenseError):
        lic.trial_begin("quick-layout")
    assert len(tserver.calls) == n  # 本机已记下，不再打扰服务端


@pytest.mark.parametrize(
    "scripted,code",
    [
        (err(429, "rate_limited"), "rate_limited"),
        (err(500, "server"), "server"),
        (err(401, "client_error"), "client_error"),
    ],
)
def test_server_errors_keep_the_trial_and_the_document_untouched(tserver, scripted, code):
    tserver.script.append(scripted)
    with pytest.raises(lic.LicenseError) as exc:
        lic.trial_begin("quick-layout")
    assert exc.value.code == code
    assert lic.has_trial("quick-layout") is True  # 没烧掉
    assert not lic._token_path().exists()


def test_offline_keeps_the_trial(tserver):
    tserver.script.append((diagsend._Failure("network"), None))
    with pytest.raises(lic.LicenseError) as exc:
        lic.trial_begin("quick-layout")
    assert exc.value.code == "network"
    assert lic.has_trial("quick-layout") is True


# ---------------------------------------------------------------------------
# 用掉：本机先记、服务端后补
# ---------------------------------------------------------------------------
def test_consume_marks_local_removes_token_and_reports(tserver):
    lic.trial_begin("quick-layout")
    lic.trial_consume("quick-layout")
    assert lic.has_trial("quick-layout") is False
    assert lic.status()["trial_available"] is False
    assert not lic._token_path().exists()  # 试用令牌删掉：组件之后也认不出
    assert _wait(lambda: "/v1/trial/consume" in _paths(tserver))
    assert _wait(lambda: lic._trial_record().get("reported") is True)
    assert tserver.used is True
    with pytest.raises(lic.LicenseError):
        lic.trial_begin("quick-layout")


def test_consume_offline_is_retried_later(tserver):
    lic.trial_begin("quick-layout")
    tserver.script.append((diagsend._Failure("network"), None))
    lic.trial_consume("quick-layout")
    assert _wait(lambda: len(tserver.calls) >= 2)
    time.sleep(0.05)
    assert lic.has_trial("quick-layout") is False  # 报不上去也已经算用掉
    assert lic._trial_record().get("reported") is False
    lic.maybe_refresh()  # 每天的后台刷新顺手补报
    assert lic._trial_record().get("reported") is True and tserver.used is True


def test_consume_is_idempotent_and_ignores_other_features(tserver):
    lic.trial_begin("quick-layout")
    lic.trial_consume("hosted-ai")
    assert lic.has_trial("quick-layout") is True
    lic.trial_consume("quick-layout")
    lic.trial_consume("quick-layout")
    assert _wait(lambda: lic._trial_record().get("reported") is True)
    assert _paths(tserver).count("/v1/trial/consume") == 1


def test_trial_token_never_goes_through_refresh_release_or_account(tserver):
    lic.trial_begin("quick-layout")
    tserver.calls.clear()
    assert lic.refresh(force=True)["refreshed"] is False
    assert lic.release()["ok"] is True
    assert lic._lid_of_local_token() is None
    assert tserver.calls == []  # 全部零网络


def test_trial_token_fetches_the_component_manifest_under_the_trial_id(tserver):
    lic.trial_begin("quick-layout")
    tserver.script.append((200, {"state": "none"}))
    assert lic.pro_manifest("macos-arm64", [1]) == {"state": "none"}
    path, body = tserver.calls[-1]
    assert path == "/v1/pro/manifest" and body["license_id"] == TRL and body["op"] == "pro_manifest"


def test_proinstall_checks_for_the_component_with_only_a_trial_token(tserver, monkeypatch):
    monkeypatch.setattr(proinstall, "platform_key", lambda: "macos-arm64")
    assert proinstall._check()["status"] == "unlicensed"
    lic.trial_begin("quick-layout")
    tserver.script.append((200, {"state": "none"}))
    assert proinstall._check()["status"] == "no_release"
    assert _paths(tserver)[-1] == "/v1/pro/manifest"


def test_begin_triggers_the_component_download_flow(tserver, monkeypatch):
    seen = []
    monkeypatch.setattr(lic, "_AFTER_LICENSE", [lambda: seen.append(1)])
    lic.trial_begin("quick-layout")
    assert _wait(lambda: seen)


# ---------------------------------------------------------------------------
# quicklayout：放行规则
# ---------------------------------------------------------------------------
def _plan_args():
    return dict(page={"w": 180, "h": 120}, target="double", gap_mm=3, profile={}, label_pt=9)


def test_authorize_licensed_never_touches_trial(monkeypatch):
    monkeypatch.setattr(lic, "has", lambda _f: True)
    boom = lambda *_a: (_ for _ in ()).throw(AssertionError("不该碰试用"))  # noqa: E731
    monkeypatch.setattr(lic, "has_trial", boom)
    monkeypatch.setattr(lic, "trial_begin", boom)
    assert quicklayout.authorize() == "licensed"
    quicklayout.settle("licensed")  # 有授权不记账


def test_authorize_allows_trial_then_refuses_once_exhausted(tserver):
    assert quicklayout.authorize() == "trial"
    quicklayout.settle("trial")
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.authorize()
    assert exc.value.code == "not_licensed"


def test_authorize_when_the_server_says_used(tserver):
    tserver.used = True
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.authorize()
    assert (exc.value.code, exc.value.detail) == ("not_licensed", "trial_used")


@pytest.mark.parametrize(
    "scripted,detail",
    [
        ((diagsend._Failure("network"), None), "trial_offline"),
        (err(500, "server"), "trial_offline"),
        (err(429, "rate_limited"), "trial_offline"),
        (err(401, "client_error"), "trial_refused"),
    ],
)
def test_authorize_failure_is_unavailable_with_a_reason(tserver, scripted, detail):
    tserver.script.append(scripted)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.authorize()
    assert (exc.value.code, exc.value.detail) == ("unavailable", detail)
    assert lic.has_trial("quick-layout") is True  # 没烧掉


def test_plan_gate_trial_flag_opens_it_and_default_stays_closed(monkeypatch):
    monkeypatch.setattr(lic, "has", lambda _f: False)
    with pytest.raises(quicklayout.QuickLayoutError) as exc:  # 过了授权闸门才轮到 too_few
        quicklayout.plan([], [], trial=True, **_plan_args())
    assert exc.value.code == "too_few"
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan([], [], **_plan_args())
    assert exc.value.code == "not_licensed"
    with pytest.raises(quicklayout.QuickLayoutError) as exc:
        quicklayout.plan_figure(None, **{**_plan_args(), "fixed": [], "outer_gap_mm": 3})  # type: ignore[arg-type]
    assert exc.value.code == "not_licensed"


# ---------------------------------------------------------------------------
# 路由：成功才扣、失败不扣、原因带给前端
# ---------------------------------------------------------------------------
def _route_body():
    return {
        "panels": [],
        "profile": {"severity": {}},
        "page": {"w": 180, "h": 120},
        "target": "double",
    }


@pytest.fixture
def client():
    m.app.config["TESTING"] = True
    m.reset_projects()
    return m.app.test_client()


def test_route_consumes_only_after_a_successful_plan(tserver, client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        quicklayout,
        "plan",
        lambda *a, **k: calls.append(k.get("trial")) or {"ok": True, "panels": []},
    )
    out = client.post("/api/pro/quick-layout/plan", json=_route_body()).get_json()
    assert out["ok"] is True and calls == [True]
    assert _wait(lambda: lic._trial_record().get("used") is True)
    out = client.post("/api/pro/quick-layout/plan", json=_route_body()).get_json()
    assert out == {"ok": False, "code": "not_licensed"}  # 试用完了：回到「需要高级版」


def test_route_failed_plan_does_not_consume(tserver, client, monkeypatch):
    def boom(*_a, **_k):
        raise quicklayout.QuickLayoutError("not_converged", "gap")

    monkeypatch.setattr(quicklayout, "plan", boom)
    out = client.post("/api/pro/quick-layout/plan", json=_route_body()).get_json()
    assert out["ok"] is False and out["code"] == "not_converged" and "reason" not in out
    assert lic.has_trial("quick-layout") is True  # 这一次没烧掉
    assert lic._trial_record().get("used") is not True


def test_route_offline_refusal_tells_the_frontend_why_and_changes_nothing(
    tserver, client, monkeypatch
):
    tserver.script.append((diagsend._Failure("network"), None))
    called = []
    monkeypatch.setattr(quicklayout, "plan", lambda *a, **k: called.append(1))
    out = client.post("/api/pro/quick-layout/plan", json=_route_body()).get_json()
    assert out == {"ok": False, "code": "unavailable", "reason": "trial_offline"}
    assert called == [] and lic.has_trial("quick-layout") is True


def test_route_licensed_user_is_unaffected(tserver, client, monkeypatch, clock):
    tserver.features = ["quick-layout"]
    lic.activate("TVK-ABCD-EFGH-JKMN")
    tserver.calls.clear()
    monkeypatch.setattr(
        quicklayout, "plan", lambda *a, **k: {"ok": True, "panels": [], "t": k.get("trial")}
    )
    out = client.post("/api/pro/quick-layout/plan", json=_route_body()).get_json()
    assert out["ok"] is True and out["t"] is False
    assert tserver.calls == [] and lic._trial_record() == {}


# ---------------------------------------------------------------------------
# 试用令牌与正式令牌共用 token.json：谁覆盖谁、谁以谁为准
# ---------------------------------------------------------------------------
def test_activation_overwrites_the_trial_token_and_the_license_wins(tserver):
    lic.trial_begin("quick-layout")
    assert _token_payload()["trial"] is True
    tserver.features = ["quick-layout"]
    lic.activate("TVK-ABCD-EFGH-JKMN")
    assert "trial" not in _token_payload()  # token.json 里现在是正式令牌
    assert lic.has("quick-layout") is True and lic.status()["licensed"] is True
    assert lic.trial_token_present() is False and lic.has_trial("quick-layout") is False


def test_consume_after_activation_never_deletes_the_real_token(tserver):
    lic.trial_begin("quick-layout")
    tserver.features = ["quick-layout"]
    lic.activate("TVK-ABCD-EFGH-JKMN")
    lic.trial_consume("quick-layout")  # 与激活重叠：先激活、后记账
    assert lic.has("quick-layout") is True and lic._token_path().exists()


def test_trial_begin_after_activation_is_refused_and_keeps_the_real_token(tserver):
    tserver.features = ["quick-layout"]
    lic.activate("TVK-ABCD-EFGH-JKMN")
    with pytest.raises(lic.LicenseError):
        lic.trial_begin("quick-layout")
    assert lic.has("quick-layout") is True and "trial" not in _token_payload()


def test_used_trial_always_removes_its_token_but_only_its_own(tserver):
    lic.trial_begin("quick-layout")
    lic.trial_consume("quick-layout")
    assert not lic._token_path().exists()
    assert lic.trial_token_present() is False


def test_activation_racing_past_the_eligibility_check_is_not_overwritten(tserver, monkeypatch):
    """资格判断在锁外：判完之后、拿锁之前激活落了盘（这里用「资格判断看的是旧状态」模拟），
    试用不能再要令牌、更不能盖掉正式令牌（Codex #2713）。"""
    tserver.features = ["quick-layout"]
    lic.activate("TVK-ABCD-EFGH-JKMN")
    monkeypatch.setattr(lic, "_trial_open", lambda feature: True)  # 锁外那次判断发生在激活之前
    lic.trial_begin("quick-layout")
    assert "trial" not in _token_payload()
    assert lic.has("quick-layout") is True and lic.status()["licensed"] is True
