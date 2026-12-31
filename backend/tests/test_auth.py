"""Authentication, profile and per-user isolation.

Covers sign-up, login by cookie and by bearer token, password change, and the rule that another
user's data answers 404 (not 403), so nobody can learn which ids exist. Deeper token and header
checks are in ``test_security.py``.
"""
from __future__ import annotations

from tests.conftest import API, DEFAULT_PASSWORD, _make_client, signup


async def test_register_seeds_categories_and_sets_cookie(client):
    res = await client.post(
        f"{API}/auth/register",
        json={"email": "ada@example.com", "name": "Ada Lovelace", "password": DEFAULT_PASSWORD, "timezone": "Europe/London"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["email"] == "ada@example.com"
    assert body["name"] == "Ada Lovelace"
    assert body["timezone"] == "Europe/London"
    assert "password" not in body and "password_hash" not in body
    assert client.cookies.get("tp_token")

    # Sign-up also copies the default categories into the new account.
    cats = (await client.get(f"{API}/categories")).json()
    assert len(cats) == 12
    assert all(c["is_system"] for c in cats)
    slugs = {c["slug"] for c in cats}
    assert {"job-applications", "development-coding", "interviews", "other"} <= slugs


async def test_duplicate_email_and_weak_password_are_rejected(client):
    payload = {"email": "dup@example.com", "name": "First", "password": DEFAULT_PASSWORD}
    assert (await client.post(f"{API}/auth/register", json=payload)).status_code == 201
    dup = await client.post(f"{API}/auth/register", json={**payload, "name": "Second"})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "conflict"

    weak = await client.post(f"{API}/auth/register", json={"email": "weak@example.com", "name": "Weak", "password": "short"})
    assert weak.status_code == 422
    assert weak.json()["error"]["code"] == "validation_error"


async def test_login_logout_and_session(client, user):
    assert (await client.get(f"{API}/auth/me")).json()["email"] == user["email"]
    assert (await client.get(f"{API}/auth/session")).status_code == 200

    out = await client.post(f"{API}/auth/logout")
    assert out.status_code == 204
    after = await client.get(f"{API}/auth/me")
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "unauthorized"

    bad = await client.post(f"{API}/auth/login", json={"email": user["email"], "password": "WrongPassword1!"})
    assert bad.status_code == 401

    # The email is matched without regard to upper or lower case.
    good = await client.post(f"{API}/auth/login", json={"email": user["email"].upper(), "password": DEFAULT_PASSWORD})
    assert good.status_code == 200, good.text
    assert (await client.get(f"{API}/auth/me")).json()["email"] == user["email"]


async def test_bearer_token_works_without_cookie(user):
    # A second client has no cookie, so only the header can sign it in.
    async with _make_client() as c:
        assert (await c.get(f"{API}/auth/me")).status_code == 401
        res = await c.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {user['token']}"})
        assert res.status_code == 200
        assert res.json()["email"] == user["email"]
        tampered = await c.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {user['token']}x"})
        assert tampered.status_code == 401


async def test_profile_update_and_password_change(client, user):
    res = await client.patch(f"{API}/auth/me", json={"name": "Renamed Pilot", "timezone": "Asia/Kolkata"})
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed Pilot"
    assert res.json()["timezone"] == "Asia/Kolkata"

    wrong_cur = await client.post(
        f"{API}/auth/change-password", json={"current_password": "NotThePassword1!", "new_password": "BrandNewPass456!"}
    )
    assert wrong_cur.status_code in (400, 401)
    ok = await client.post(
        f"{API}/auth/change-password", json={"current_password": DEFAULT_PASSWORD, "new_password": "BrandNewPass456!"}
    )
    assert ok.status_code == 204

    await client.post(f"{API}/auth/logout")
    old = await client.post(f"{API}/auth/login", json={"email": user["email"], "password": DEFAULT_PASSWORD})
    assert old.status_code == 401
    new = await client.post(f"{API}/auth/login", json={"email": user["email"], "password": "BrandNewPass456!"})
    assert new.status_code == 200


async def test_users_are_isolated_from_each_others_data():
    a = await signup(email="alice@example.com", name="Alice")
    b = await signup(email="bob@example.com", name="Bob")
    try:
        created = await a["client"].post(f"{API}/tasks", json={"title": "Alice private task"})
        assert created.status_code == 201
        task_id = created.json()["id"]

        assert (await b["client"].get(f"{API}/tasks/{task_id}")).status_code == 404
        assert (await b["client"].patch(f"{API}/tasks/{task_id}", json={"title": "Hijacked"})).status_code == 404
        assert (await b["client"].delete(f"{API}/tasks/{task_id}")).status_code == 404
        assert (await b["client"].post(f"{API}/tasks/{task_id}/complete")).status_code == 404
        assert (await b["client"].get(f"{API}/tasks")).json()["items"] == []
        assert (await b["client"].get(f"{API}/dashboard")).json()["counts"]["active"] == 0

        # Categories are per-user copies; Bob cannot touch Alice's category IDs.
        a_cat = (await a["client"].get(f"{API}/categories")).json()[0]["id"]
        assert (await b["client"].patch(f"{API}/categories/{a_cat}", json={"name": "Mine now"})).status_code == 404
        assert (await b["client"].delete(f"{API}/categories/{a_cat}")).status_code == 404

        # Alice still sees her task untouched.
        still = await a["client"].get(f"{API}/tasks/{task_id}")
        assert still.status_code == 200
        assert still.json()["title"] == "Alice private task"
    finally:
        await a["client"].aclose()
        await b["client"].aclose()


async def test_unauthenticated_requests_are_rejected(client):
    for method, path in [
        ("get", "/tasks"),
        ("post", "/tasks"),
        ("get", "/dashboard"),
        ("get", "/categories"),
        ("get", "/jobs"),
        ("get", "/analytics"),
        ("get", "/settings/export"),
        ("get", "/assistant/conversations"),
        ("get", "/ai/settings"),
        ("get", "/notifications"),
    ]:
        res = await getattr(client, method)(f"{API}{path}")
        assert res.status_code == 401, f"{method.upper()} {path} -> {res.status_code}"

    health = await client.get("/api/v1/health")
    assert health.status_code == 200
