"""POST /api/authRoutes/logout clears the httpOnly auth cookies."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def _set_cookie_headers(response):
    return response.headers.get_list("set-cookie")


def test_logout_clears_auth_cookies_without_auth():
    response = client.post("/api/authRoutes/logout")
    assert response.status_code == 200
    assert response.json() == {"data": {"ok": True}}
    headers = " ".join(_set_cookie_headers(response))
    for name in ("access_token", "portal_permission_token", "refresh_token"):
        assert f"{name}=" in headers
    assert "Max-Age=0" in headers


def test_logout_uses_production_cookie_domain():
    prod = {"domain": ".example.com", "secure": True, "samesite": "None"}
    with patch("src.config.cookies.cookie_settings", return_value=prod):
        response = client.post("/api/authRoutes/logout")
    headers = _set_cookie_headers(response)
    access = [h for h in headers if h.startswith("access_token=")]
    # One delete for the shared domain, one for any host-only copy.
    assert len(access) == 2
    assert any("Domain=.example.com" in h for h in access)
    assert all("Secure" in h and "SameSite=none" in h for h in access)


# --- keepalive -------------------------------------------------------------
from datetime import timedelta  # noqa: E402

import jwt  # noqa: E402

from src.authorization.utils import ALGORITHM, SECRET_KEY, create_access_token  # noqa: E402


def _keepalive(token):
    c = TestClient(app)
    if token:
        c.cookies.set("access_token", token)
    return c.get("/api/authRoutes/keepalive")


def _new_cookie(response):
    for h in response.headers.get_list("set-cookie"):
        if h.startswith("access_token="):
            return h.split(";", 1)[0].split("=", 1)[1]
    return None


def test_keepalive_without_cookie_is_403():
    r = _keepalive(None)
    assert r.status_code == 403
    assert r.json()["detail"] == "No access token cookie provided"


def test_keepalive_fresh_token_not_renewed():
    r = _keepalive(create_access_token({"user_id": 5, "type": "portal"}))
    assert r.status_code == 200
    assert r.json()["data"]["renewed"] is False
    assert _new_cookie(r) is None


def test_keepalive_renews_token_near_expiry_keeping_claims():
    token = create_access_token(
        {"user_id": 5, "con_org_id": 7, "subdomain": "abc"}, expires_delta=timedelta(minutes=3)
    )
    r = _keepalive(token)
    assert r.status_code == 200 and r.json()["data"]["renewed"] is True
    payload = jwt.decode(_new_cookie(r), SECRET_KEY, algorithms=[ALGORITHM])
    assert payload["user_id"] == 5 and payload["con_org_id"] == 7 and payload["subdomain"] == "abc"
    assert payload["exp"] > jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])["exp"]


def test_keepalive_expired_token_without_refresh_is_401():
    token = create_access_token({"user_id": 5}, expires_delta=timedelta(minutes=-1))
    with patch("src.authorization.utils._fetch_refresh_token", return_value=None):
        r = _keepalive(token)
    assert r.status_code == 401


def test_keepalive_expired_token_refreshed_from_stored_refresh_token():
    token = create_access_token({"user_id": 5, "type": "portal"}, expires_delta=timedelta(minutes=-1))
    refresh = create_access_token({"user_id": 5}, expires_delta=timedelta(days=1))
    with patch("src.authorization.utils._fetch_refresh_token", return_value=refresh):
        r = _keepalive(token)
    assert r.status_code == 200 and r.json()["data"]["renewed"] is True
    assert jwt.decode(_new_cookie(r), SECRET_KEY, algorithms=[ALGORITHM])["type"] == "portal"
