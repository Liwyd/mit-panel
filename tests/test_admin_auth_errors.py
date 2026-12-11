import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.auth.auth import create_access_token, get_current_admin, get_current_superadmin
from backend.db.engin import get_db


@pytest.mark.parametrize("claims", [None, {}, {"role": "admin", "sub": "reseller"}])
def test_invalid_sessions_and_subadmins_receive_auth_errors(claims, monkeypatch):
    monkeypatch.setattr("backend.bot.db.is_locked_admin", lambda _: False)
    app = FastAPI()
    app.dependency_overrides[get_db] = lambda: None

    @app.get("/")
    def protected(_=Depends(get_current_admin)):
        return {"ok": True}

    @app.get("/superadmin")
    def restricted(_=Depends(get_current_superadmin)):
        return {"ok": True}

    token = create_access_token(claims) if claims is not None else "invalid-session"
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    if claims and claims.get("sub"):
        assert client.get("/", headers=headers).status_code == 200
        assert client.get("/superadmin", headers=headers).status_code == 403
    else:
        response = client.get("/", headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
