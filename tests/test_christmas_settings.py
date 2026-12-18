from fastapi.testclient import TestClient

from backend.app import app
from backend.auth.auth import get_current_superadmin
from backend.bot import reseller
from backend.config import config
from backend.utils import settings_store


def test_christmas_is_global_and_only_changes_cosmetics(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(settings_store, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_store, "_settings_cache", None)
    monkeypatch.setattr(settings_store, "_settings_cache_time", 0)
    monkeypatch.setattr(reseller, "branding_for_slug", lambda slug: {
        "brand_name": "Reseller", "has_logo": False, "logo_url": None,
        "theme": "green", "bf": {"enabled": False, "ends_at": None},
    } if slug == "example" else None)
    app.dependency_overrides[get_current_superadmin] = lambda: {"role": "superadmin"}
    client = TestClient(app)
    prefix = f"/{config.URLPATH}"
    try:
        public = f"{prefix}/dashboard/branding"
        settings = f"{prefix}/superadmin/settings"
        before = settings_store.get_settings()
        assert client.get(public).json()["data"].get("christmas_enabled", False) is False
        assert client.get(public, params={"b": "example"}).json()["data"].get("christmas_enabled", False) is False

        assert client.put(settings, json={"christmas_enabled": True}).status_code == 200
        assert client.get(public).json()["data"]["christmas_enabled"] is True
        assert client.get(public, params={"b": "example"}).json()["data"]["christmas_enabled"] is True
        after = settings_store.get_settings()
        assert {k: v for k, v in after.items() if k != "christmas_enabled"} == {
            k: v for k, v in before.items() if k != "christmas_enabled"
        }

        assert client.put(settings, json={"christmas_enabled": False}).status_code == 200
        assert client.get(public).json()["data"].get("christmas_enabled", False) is False
        assert client.get(public, params={"b": "example"}).json()["data"].get("christmas_enabled", False) is False
    finally:
        app.dependency_overrides.pop(get_current_superadmin, None)
