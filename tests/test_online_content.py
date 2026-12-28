"""线上内容（`engine/onlinecontent`）：验签、整份作废、rev 不倒退、旧版滤项、节流、离线回退。服务端是假的。"""

from __future__ import annotations

import json

import pytest

from journal_catalog_signing import OTHER_SEED, TEST_SEED, b64, envelope, public_key
from scripts import online_content
from tavotto import app as app_module
from tavotto.engine import (
    ai_data_purpose as PU,
    contactsend,
    journalremote as jr,
    license as lic,
    onlinecontent as oc,
)


def _item(id_: str, feature: str, **kw) -> dict:
    text = {
        loc: {"name": f"{id_} {loc}", "line": f"line {loc}"} for loc in ("zh-CN", "en-US", "ja-JP")
    }
    return {"id": id_, "feature": feature, "icon": "sparkles", "text": text, **kw}


def _doc(rev: int = 3, items: list | None = None) -> dict:
    items = items or [_item("brush", "style-brush"), _item("agent", "hosted-ai")]
    return {"schema": 1, "kind": oc.KIND, "rev": rev, "pro_list": items}


class Server:
    def __init__(self):
        self.calls: list[tuple] = []
        self.replies: list = []

    def __call__(self, method, url, cap, headers):
        self.calls.append((method, url, headers))
        r = self.replies.pop(0) if self.replies else None
        if r is None:
            raise jr.RemoteCatalogError("network", "offline")
        return r if isinstance(r, tuple) else (200, r)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("TAVOTTO_NO_ONLINE_CONTENT", raising=False)
    monkeypatch.setattr(oc.config, "data_dir", lambda: tmp_path)
    monkeypatch.setitem(jr.TRUSTED_KEYS, "test-1", b64(public_key(TEST_SEED)))
    monkeypatch.setattr(lic, "enabled", lambda: True)
    monkeypatch.setattr(contactsend, "region_is_cn", lambda loc=None: loc == "zh-CN")
    s = Server()
    monkeypatch.setattr(jr, "_request", s)
    return s


def _ids(locale="zh-CN"):
    got = oc.pro_list(locale)
    return got and [i["id"] for i in got]


def test_fetched_list_keeps_order_and_text(server):
    server.replies = [envelope(_doc())]
    assert oc.pro_list("zh-CN") is None
    oc.refresh("zh-CN")
    assert _ids() == ["brush", "agent"]
    assert oc.pro_list("ja-JP")[0]["text"]["name"] == "brush ja-JP"
    missing = oc.pro_list("de-DE")[0]
    assert missing["text"] is None and missing["fallback"]["name"] == "brush en-US"


def test_the_request_carries_nothing_about_the_user(server):
    server.replies = [envelope(_doc())]
    oc.refresh("zh-CN")
    assert server.calls == [("GET", "https://tavotto.cn/app-content/content.signed.json", {})]


def test_second_site_is_tried_and_order_follows_region(server):
    server.replies = [None, envelope(_doc())]
    oc.refresh("en-US")
    assert [u.split("/")[2] for _, u, _ in server.calls] == ["www.tavotto.com", "tavotto.cn"]
    assert _ids() == ["brush", "agent"]


@pytest.mark.parametrize(
    "raw",
    [
        envelope(_doc(9), seed=OTHER_SEED),
        envelope(_doc(9), key_id="nobody"),
        b"<html>login</html>",
        envelope({**_doc(9), "kind": "tavotto-journal-catalog-index"}),
        envelope({**_doc(9), "rev": True}),
        envelope(_doc(9, [_item("a", "hosted-ai"), _item("a", "style-brush")])),
        envelope(_doc(9, [_item("a", "hosted-ai", url="https://x")])),
        envelope(_doc(9, [_item("a", "hosted-ai", min_app="next")])),
        envelope(
            _doc(9, [{**_item("a", "hosted-ai"), "text": {"en-US": {"name": "a", "line": "b"}}}])
        ),
        envelope(_doc(2)),  # 倒退
        (404, b""),
    ],
)
def test_anything_wrong_keeps_what_we_had(server, raw):
    server.replies = [envelope(_doc(3))]
    oc.refresh("zh-CN", now=1000.0)
    server.replies = [raw, raw]
    oc.refresh("zh-CN", now=1000.0 + oc.SYNC_INTERVAL_S)
    assert len(server.calls) == 3, "两个站都该试过"
    assert _ids() == ["brush", "agent"]


@pytest.mark.parametrize("text", ["", "   ", "a\nb", "a\x00b", "a\u202eb", "x" * 200])
def test_unfit_text_is_refused(text):
    it = _item("a", "hosted-ai")
    it["text"]["zh-CN"]["line"] = text
    with pytest.raises(jr.RemoteCatalogError):
        oc._check_item(it)


def test_no_break_space_is_ordinary_text():
    it = _item("a", "hosted-ai")
    it["text"]["en-US"]["line"] = "20\u00a0liens\u202f!"
    oc._check_item(it)


def test_items_this_version_does_not_have_are_hidden(server):
    items = [
        _item("future", "not-yet-known"),
        _item("later", "style-brush", min_app="99.0.0"),
        _item("agent", "hosted-ai", min_app="0.1.0"),
    ]
    server.replies = [envelope(_doc(items=items))]
    oc.refresh("zh-CN")
    assert _ids() == ["agent"]


def test_nothing_left_to_show_falls_back_to_the_built_in_list(server):
    server.replies = [envelope(_doc(items=[_item("future", "not-yet-known")]))]
    oc.refresh("zh-CN")
    assert oc.pro_list("zh-CN") is None


def test_unknown_sections_do_not_break_older_apps(server):
    server.replies = [envelope({**_doc(), "chart_prefs": {"x": 1}})]
    oc.refresh("zh-CN")
    assert _ids() == ["brush", "agent"]


def test_throttle_success_a_day_failure_an_hour(server):
    t = 1_000_000.0
    oc.refresh("zh-CN", now=t)
    assert len(server.calls) == 2
    oc.refresh("zh-CN", now=t + oc.RETRY_AFTER_FAILURE_S - 1)
    assert len(server.calls) == 2
    server.replies = [envelope(_doc())]
    oc.refresh("zh-CN", now=t + oc.RETRY_AFTER_FAILURE_S)
    assert len(server.calls) == 3
    oc.refresh("zh-CN", now=t + oc.RETRY_AFTER_FAILURE_S + oc.SYNC_INTERVAL_S - 1)
    assert len(server.calls) == 3
    # 系统时钟往回拨：不能因此永远不再取
    oc.refresh("zh-CN", now=t - 10 * oc.SYNC_INTERVAL_S)
    assert len(server.calls) > 3


def test_rollback_is_refused_even_after_the_cache_is_lost(server, tmp_path):
    server.replies = [envelope(_doc(5))]
    oc.refresh("zh-CN", now=1000.0)
    (tmp_path / "online-content" / oc.FILE_NAME).unlink()
    server.replies = [envelope(_doc(4)), envelope(_doc(4))]
    oc.refresh("zh-CN", now=1000.0 + oc.SYNC_INTERVAL_S)
    assert oc.pro_list("zh-CN") is None


def test_tampered_cache_is_ignored(server, tmp_path):
    server.replies = [envelope(_doc())]
    oc.refresh("zh-CN")
    f = tmp_path / "online-content" / oc.FILE_NAME
    env = json.loads(f.read_bytes())
    env["payload"] = b64(json.dumps(_doc(99)).encode())
    f.write_text(json.dumps(env), encoding="utf-8")
    assert oc.pro_list("zh-CN") is None


def test_switches_stop_the_network(server, monkeypatch):
    monkeypatch.setattr(lic, "enabled", lambda: False)
    oc.refresh("zh-CN")
    monkeypatch.setattr(lic, "enabled", lambda: True)
    monkeypatch.setenv("TAVOTTO_NO_ONLINE_CONTENT", "1")
    oc.refresh("zh-CN")
    assert server.calls == []


def test_journal_client_refuses_this_content_and_vice_versa(server):
    with pytest.raises(jr.RemoteCatalogError):
        jr.verify_envelope(envelope(_doc()))


def test_endpoint_only_goes_online_when_asked(server):
    server.replies = [envelope(_doc())]
    c = app_module.app.test_client()
    url = "/api/online-content/pro-list"
    assert c.post(url, json={"locale": "zh-CN"}).get_json() == {"items": None}
    assert server.calls == []
    got = c.post(url, json={"locale": "zh-CN", "refresh": True}).get_json()["items"]
    assert [i["id"] for i in got] == ["brush", "agent"]
    assert c.post(url, json={"locale": ["x"]}).status_code == 200


def test_the_published_source_is_valid():
    doc = oc.check(json.loads(online_content.SOURCE.read_text("utf-8")))
    for it in doc["pro_list"]:
        assert it["feature"] in lic.FEATURES or "min_app" in it
    # 待上线的顺序里没有一条会被这一版应用悄悄略过
    for purpose, tiers in doc["recommend"]["order"].items():
        assert PU.usable_order({purpose: tiers})[purpose] == tuple(map(frozenset, tiers))
    assert set(doc["recommend"]["why_not"]) == set(PU.WHY_NOT)


def test_signing_tool_output_is_what_the_app_accepts(server, tmp_path):
    key, out = tmp_path / "key", tmp_path / "out.json"
    key.write_text(TEST_SEED.hex(), encoding="utf-8")
    args = ["sign", "--key", str(key), "--key-id", "test-1", "--out", str(out)]
    assert online_content.main(args) == 0
    server.replies = [out.read_bytes()]
    oc.refresh("zh-CN")
    assert len(oc.pro_list("zh-CN")) == 7


def test_signing_tool_writes_nothing_with_the_wrong_key(server, tmp_path):
    key, out = tmp_path / "key", tmp_path / "out.json"
    key.write_text(OTHER_SEED.hex(), encoding="utf-8")
    assert online_content.main(["sign", "--key", str(key), "--key-id", "test-1", "--out", str(out)])
    assert not out.exists()


RECOMMEND = {
    "order": {"trend": [["line_points"], ["line_band"]]},
    "why_not": {"line_needs_order": {"zh-CN": "甲", "en-US": "A"}},
}


def test_recommend_section_reaches_the_app(server):
    server.replies = [envelope({**_doc(4), "recommend": RECOMMEND})]
    c = app_module.app.test_client()
    url = "/api/online-content/recommend"
    assert c.post(url, json={"locale": "zh-CN"}).get_json() == {"why_not": {}}
    assert oc.recommend_order() is None and server.calls == []
    got = c.post(url, json={"locale": "zh-CN", "refresh": True}).get_json()
    assert got == {"why_not": {"line_needs_order": "甲"}}
    assert c.post(url, json={"locale": "de-DE"}).get_json() == {"why_not": {}}
    assert oc.recommend_order() == (4, RECOMMEND["order"])


def test_recommend_does_not_depend_on_the_pro_entry(server, monkeypatch):
    monkeypatch.setattr(lic, "enabled", lambda: False)
    server.replies = [envelope({**_doc(), "recommend": RECOMMEND})]
    oc.refresh("zh-CN", pro=False)
    assert oc.why_not_texts("en-US") == {"line_needs_order": "A"}


def test_content_without_the_section_uses_the_built_in_one(server):
    server.replies = [envelope(_doc())]
    oc.refresh("zh-CN")
    assert oc.recommend_order() is None and oc.why_not_texts("zh-CN") == {}


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"order": {}},
        {**RECOMMEND, "code": "x"},
        {**RECOMMEND, "order": {"trend": ["line_points"]}},
        {**RECOMMEND, "order": {"trend": []}},
        {**RECOMMEND, "order": {"trend": [["a"], ["a"]]}},
        {**RECOMMEND, "order": {"trend": [["<b>"]]}},
        {**RECOMMEND, "why_not": {"line_needs_order": {"en-US": "A"}}},
        {**RECOMMEND, "why_not": {"line_needs_order": {"zh-CN": "甲{{x}}", "en-US": "A"}}},
        {**RECOMMEND, "why_not": {"line_needs_order": {"zh-CN": "甲" * 200, "en-US": "A"}}},
    ],
)
def test_a_bad_recommend_section_voids_the_whole_file(bad):
    with pytest.raises(jr.RemoteCatalogError):
        oc.check({**_doc(), "recommend": bad})
