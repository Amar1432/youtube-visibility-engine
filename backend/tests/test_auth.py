from datetime import timedelta

from httpx import AsyncClient

from app.config import get_settings
from app.db import async_session_factory
from app.models import User
from app.security import create_access_token
from app.setup_admin import ensure_admin_user


async def _seed_admin(username: str = "admin", password: str = "correct-horse-battery") -> User:
    async with async_session_factory() as session:
        user, _ = await ensure_admin_user(session, username, password)
        return user


async def test_health_endpoint(client: AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_login_me_and_logout_flow(client: AsyncClient) -> None:
    await _seed_admin()
    settings = get_settings()

    login_resp = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    assert login_resp.status_code == 200
    body = login_resp.json()
    assert body["username"] == "admin"
    assert body["csrf_token"]
    assert settings.access_cookie_name in client.cookies
    assert settings.csrf_cookie_name in client.cookies

    set_cookie_headers = login_resp.headers.get_list("set-cookie")
    access_cookie_header = next(
        h for h in set_cookie_headers if h.startswith(f"{settings.access_cookie_name}=")
    )
    assert "HttpOnly" in access_cookie_header
    assert "SameSite=lax" in access_cookie_header

    me_resp = await client.get("/api/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json() == {
        "id": body["id"],
        "username": "admin",
        "workspace_id": None,
        "can_enroll_email": False,
        "is_superadmin": True,
    }

    logout_resp = await client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": body["csrf_token"]},
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json() == {"status": "logged_out"}

    me_after = await client.get("/api/auth/me")
    assert me_after.status_code == 401


async def test_invalid_credentials_and_sqli_attempt(client: AsyncClient) -> None:
    await _seed_admin()

    bad_pw = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong-password"},
    )
    assert bad_pw.status_code == 401

    sqli_user = await client.post(
        "/api/auth/login",
        json={"username": "admin' OR '1'='1", "password": "correct-horse-battery"},
    )
    assert sqli_user.status_code == 401


async def test_input_validation_on_login(client: AsyncClient) -> None:
    resp = await client.post("/api/auth/login", json={"username": "", "password": ""})
    assert resp.status_code == 422


async def test_missing_or_expired_session(client: AsyncClient) -> None:
    user = await _seed_admin()
    settings = get_settings()

    # Missing session
    assert (await client.get("/api/auth/me")).status_code == 401

    # Expired session
    expired_token = create_access_token(
        user_id=user.id,
        username=user.username,
        expires_delta=timedelta(minutes=-5),
    )
    client.cookies.set(settings.access_cookie_name, expired_token)
    resp = await client.get("/api/auth/me")
    assert resp.status_code == 401

    # Tampered token
    client.cookies.set(settings.access_cookie_name, "not-a-valid-jwt")
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_authenticated_write_requires_valid_csrf(client: AsyncClient) -> None:
    await _seed_admin()

    login_resp = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    assert login_resp.status_code == 200

    # Missing X-CSRF-Token header
    no_header = await client.post("/api/auth/logout")
    assert no_header.status_code == 403

    # Mismatched X-CSRF-Token header
    bad_header = await client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert bad_header.status_code == 403

    # Still authenticated after failed CSRF checks
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_login_rate_limiting(client: AsyncClient) -> None:
    await _seed_admin()
    max_attempts = get_settings().login_rate_limit_max_attempts

    for _ in range(max_attempts):
        resp = await client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "wrong-password"},
        )
        assert resp.status_code == 401

    blocked = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
