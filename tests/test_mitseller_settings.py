from backend.utils import settings_store


def test_mitseller_address_change_preserves_credentials(api, monkeypatch):
    url = f"{api.root}/superadmin/settings"
    credentials = {
        "mitseller_provision_token": "test-token",
        "mitseller_server_cert": "test-certificate",
    }
    initial = {"mitseller_server": "192.0.2.1", **credentials}
    assert api.put(url, json=initial).status_code == 200

    change = {"mitseller_server": "192.0.2.2"}
    response = api.put(url, json=change)
    assert response.status_code == 200
    assert response.json()["data"]["mitseller_server"] == change["mitseller_server"]

    monkeypatch.setattr(settings_store, "_settings_cache", None)
    saved = api.get(url).json()["data"]
    for key, value in {**change, **credentials}.items():
        assert saved[key] == value
