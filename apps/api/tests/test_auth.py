from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest

from cortexbi_api.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from cortexbi_api.services import Services
from cortexbi_api.settings import Settings

pytestmark = pytest.mark.integration


class TestPrimitives:
    def test_password_round_trip_and_unknown_user(self) -> None:
        hashed = hash_password("correct-horse-battery")
        assert hashed.startswith("$argon2id$")
        assert verify_password(hashed, "correct-horse-battery")
        assert not verify_password(hashed, "wrong")
        assert not verify_password(None, "anything")  # unknown user still costs a real verify

    def test_access_token_rejects_tampering_and_alg_none(self, settings: Settings) -> None:
        user_id = uuid.uuid4()
        token = create_access_token(user_id, settings)
        assert decode_access_token(token, settings).user_id == user_id

        forged = jwt.encode(
            {"sub": str(user_id), "iss": "cortexbi", "iat": 0, "exp": 2**31, "typ": "access"},
            key="",
            algorithm="none",
        )
        with pytest.raises(Exception, match="Invalid access token"):
            decode_access_token(forged, settings)
        with pytest.raises(Exception, match="Invalid access token"):
            decode_access_token(token[:-2] + "xx", settings)

    def test_expired_token(self, settings: Settings) -> None:
        old = datetime.now(UTC) - timedelta(hours=1)
        token = create_access_token(uuid.uuid4(), settings, now=old)
        with pytest.raises(Exception, match="expired"):
            decode_access_token(token, settings)


async def test_register_login_me_logout(client: httpx.AsyncClient, register: Any) -> None:
    body = await register(client, "Ada@Example.com", "Ada")
    assert body["user"]["email"] == "ada@example.com"
    assert "cbi_access" in client.cookies
    assert "cbi_refresh" in client.cookies

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["name"] == "Ada"

    workspaces = (await client.get("/api/v1/workspaces")).json()
    assert len(workspaces) == 1
    assert workspaces[0]["role"] == "owner"

    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    client.cookies.clear()
    assert (await client.get("/api/v1/auth/me")).status_code == 401

    login = await client.post(
        "/api/v1/auth/login", json={"email": "ada@example.com", "password": "correct-horse-battery"}
    )
    assert login.status_code == 200
    # Bearer works for non-browser clients, with no cookies at all.
    client.cookies.clear()
    token = login.json()["access_token"]
    bearer = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert bearer.status_code == 200


async def test_duplicate_email_and_bad_credentials(client: httpx.AsyncClient, register: Any) -> None:
    await register(client, "dup@example.com")
    again = await client.post(
        "/api/v1/auth/register",
        json={"email": "DUP@example.com", "name": "X", "password": "correct-horse-battery"},
    )
    assert again.status_code == 409
    assert again.headers["content-type"].startswith("application/problem+json")

    wrong = await client.post(
        "/api/v1/auth/login", json={"email": "dup@example.com", "password": "nope-nope"}
    )
    unknown = await client.post(
        "/api/v1/auth/login", json={"email": "who@example.com", "password": "nope-nope"}
    )
    # Same status and message: the API does not reveal which emails are registered.
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_weak_password_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register", json={"email": "w@example.com", "name": "W", "password": "short"}
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"][-1] == "password"


async def test_refresh_rotates_and_reuse_revokes_family(client: httpx.AsyncClient, register: Any) -> None:
    await register(client, "rot@example.com")
    stolen = client.cookies["cbi_refresh"]

    first = await client.post("/api/v1/auth/refresh")
    assert first.status_code == 200
    rotated = client.cookies["cbi_refresh"]
    assert rotated != stolen

    # An attacker replays the old token: detected, and the whole family dies...
    client.cookies.set("cbi_refresh", stolen, path="/api/v1/auth")
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401
    assert "reuse" in replay.json()["detail"]

    # ...including the legitimate user's newer token.
    client.cookies.set("cbi_refresh", rotated, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_csrf_origin_check_on_cookie_auth(client: httpx.AsyncClient, register: Any) -> None:
    await register(client, "csrf@example.com")
    evil = await client.post(
        "/api/v1/workspaces", json={"name": "x"}, headers={"Origin": "https://evil.example"}
    )
    assert evil.status_code == 403
    assert evil.json()["type"].endswith("/csrf")
    ok = await client.post("/api/v1/workspaces", json={"name": "Mine"})
    assert ok.status_code == 201
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert ok.headers["x-request-id"]


async def test_login_rate_limited(client: httpx.AsyncClient, services: Services) -> None:
    services.settings.auth_rate_limit_per_minute = 2
    payload = {"email": "rl@example.com", "password": "wrong-password"}
    statuses = [(await client.post("/api/v1/auth/login", json=payload)).status_code for _ in range(3)]
    assert statuses == [401, 401, 429]
    blocked = await client.post("/api/v1/auth/login", json=payload)
    assert int(blocked.headers["retry-after"]) > 0
