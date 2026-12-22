"""样式刷的存储与权益（ADR 0250）：没有 Pro 不能新建 / 导入 / 改动，但已存的照样能看、能导出、能删。"""

import pytest

from tavotto import app as m
from tavotto.engine import profilestore as store, stylebrush

ITEM = {
    "id": "a",
    "role": "line",
    "prop": "color",
    "value": ["#111111", "#222222"],
    "on": True,
    "scheme": "okabe-ito",
}
ONE = {
    "id": "b",
    "role": "line",
    "prop": "linewidth",
    "value": 1.5,
    "on": False,
    "only": {"name": "x", "index": 0},
}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "layouts")
    m.app.config["TESTING"] = True
    return m.app.test_client()


@pytest.fixture
def pro(monkeypatch):
    state = {"on": True}
    monkeypatch.setattr(stylebrush, "licensed", lambda: state["on"])
    return state


def _new(client, items=(ITEM, ONE)):
    return client.post(
        "/api/profiles/brush", json={"display_name": "Fig3a 样式", "data": {"items": list(items)}}
    )


def test_round_trip(client, pro):
    assert client.get("/api/profiles/brush").get_json()["profiles"] == []
    rec = _new(client).get_json()["profile"]
    assert rec["data"]["items"] == [ITEM, ONE]
    assert client.get("/api/profiles/brush").get_json()["profiles"] == [rec]
    out = client.patch(
        f"/api/profiles/brush/{rec['id']}", json={"data": {"items": [ONE]}, "expected_revision": 1}
    )
    assert out.get_json()["profile"]["data"]["items"] == [ONE]


def test_without_pro_nothing_is_written_but_saved_ones_stay_usable(client, pro):
    rec = _new(client).get_json()["profile"]
    url = f"/api/profiles/brush/{rec['id']}"
    exported = client.get(f"{url}/export").get_json()
    pro["on"] = False
    tries = (
        _new(client),
        client.patch(url, json={"display_name": "x", "expected_revision": 1}),
        client.post(f"{url}/duplicate", json={}),
        client.post("/api/profiles/brush/import", json=exported),
    )
    for res in tries:
        assert (res.status_code, res.get_json()["code"]) == (403, "brush_not_licensed")
    assert client.get("/api/profiles/brush").get_json()["profiles"] == [rec]
    assert client.get(f"{url}/export").status_code == 200
    assert client.delete(url).status_code == 200
    # 免费的样式与规范不受影响
    free = client.post("/api/profiles/style", json={"display_name": "s", "data": {"element": {}}})
    assert free.status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {**ITEM, "value": None},
        {**ITEM, "value": []},
        {**ITEM, "value": {"a": 1}},
        {**ITEM, "value": float("nan")},
        {**ITEM, "role": ""},
        {**ONE, "only": {"name": "x", "index": -1}},
        {**ONE, "only": {"name": "x", "index": True}},
        {**ITEM, "scheme": ""},
        {**ITEM, "scheme": 3},
    ],
)
def test_a_broken_item_rejects_the_whole_brush(pro, bad):
    with pytest.raises(store.ProfileStoreError) as err:
        store.create_profile(store.KIND_BRUSH, {"items": [ITEM, bad]}, "x")
    assert err.value.code == "profile_bad_brush"
    assert store.list_profiles(store.KIND_BRUSH) == []
