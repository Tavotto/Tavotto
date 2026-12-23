"""Shared requests for the Origin HTTP tests, using the real project and renderer."""


def import_origin_page(client, name, data, *, statuses=(201,)):
    response = client.post(f"/api/assets/import?name={name}", data=data)
    assert response.status_code in statuses, response.get_json()
    asset = response.get_json()
    return asset["id"], asset["imported_chart"]
