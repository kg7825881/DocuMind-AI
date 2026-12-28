"""Signing in, staying signed in, and being signed out."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from documind.api.routes.auth import COOKIE
from documind.core.logging import configure_logging
from documind.core.settings import ApiSettings
from tests.integration.world import PASSWORD, Person, World


@pytest.fixture
async def user(world: World) -> Person:
    return await world.person(await world.tenant())


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/auth/login", json={"email": email, "password": password})


def bearer(response: Response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def refresh_with(client: AsyncClient, cookie: str) -> Response:
    client.cookies.clear()
    return await client.post("/auth/refresh", headers={"Cookie": f"{COOKIE}={cookie}"})


async def test_login_gives_a_working_token_and_a_protected_cookie(
    client: AsyncClient, user: Person, settings: ApiSettings
) -> None:
    response = await login(client, user.email.upper())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"

    cookie = response.headers["set-cookie"]
    for attribute in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/auth;"):
        assert attribute in cookie
    assert client.cookies[COOKIE] not in response.text

    me = (await client.get("/me", headers=bearer(response))).json()
    assert me["email"] == user.email
    assert me["organization"]["id"] == str(user.tenant_id)

    claims = jwt.decode(
        response.json()["access_token"],
        settings.access_token_secret.get_secret_value(),
        algorithms=["HS256"],
    )
    assert set(claims) == {"iss", "sub", "org", "sid", "iat", "exp"}


async def test_only_hashes_of_tokens_are_stored(
    client: AsyncClient, world: World, user: Person
) -> None:
    await login(client, user.email)
    token = client.cookies[COOKIE]
    count = "SELECT count(*) FROM refresh_tokens WHERE token_hash = "
    assert await world.sql(count + "sha256(:token)", token=token.encode()) == 1
    dump = await world.sql(
        "SELECT string_agg(t::text, '') FROM refresh_tokens t WHERE tenant_id = :tenant",
        tenant=user.tenant_id,
    )
    assert token not in dump


async def test_wrong_password_unknown_email_and_inactive_user_look_the_same(
    client: AsyncClient, world: World, user: Person
) -> None:
    inactive = await world.person(user.tenant_id)
    await world.sql("UPDATE memberships SET is_active = false WHERE user_id = :i", i=inactive.id)
    answers = [
        await login(client, user.email, "wrong password entirely"),
        await login(client, "nobody@example.com"),
        await login(client, inactive.email),
    ]
    bodies = [{k: v for k, v in a.json().items() if k != "request_id"} for a in answers]
    assert [a.status_code for a in answers] == [401, 401, 401]
    assert bodies[0] == bodies[1] == bodies[2]
    assert bodies[0]["code"] == "invalid_credentials"


async def test_unknown_emails_cost_as_much_as_known_ones(
    client: AsyncClient, user: Person, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counts password checks instead of timing them, which would be unreliable."""
    from documind.modules.identity import passwords

    checked: list[str] = []
    verify = type(passwords._hasher).verify

    def counting(self: object, password_hash: str, password: str) -> bool:
        checked.append(password_hash)
        return verify(passwords._hasher, password_hash, password)

    monkeypatch.setattr(type(passwords._hasher), "verify", counting)
    await login(client, user.email, "wrong password entirely")
    await login(client, "nobody@example.com")
    assert len(checked) == 2


@pytest.mark.parametrize("known", [True, False])
async def test_guessing_is_limited_whether_or_not_the_account_exists(
    client: AsyncClient, user: Person, settings: ApiSettings, known: bool
) -> None:
    email = user.email if known else "nobody@example.com"
    # Sent together, so a limit that only counted finished attempts would fail.
    attempts = await asyncio.gather(*(login(client, email, "wrong password") for _ in range(15)))
    statuses = sorted(a.status_code for a in attempts)
    assert statuses == [401] * settings.login_attempts_per_account + [429] * 5

    refused = await login(client, email)  # the right password, for the known account
    assert refused.status_code == 429
    assert 0 < int(refused.headers["retry-after"]) <= settings.login_window_seconds


async def test_a_successful_login_resets_the_limit(client: AsyncClient, user: Person) -> None:
    for _ in range(3):
        for _ in range(6):
            assert (await login(client, user.email, "wrong password")).status_code == 401
        assert (await login(client, user.email)).status_code == 200


async def test_one_address_cannot_try_many_accounts(
    app: FastAPI, client: AsyncClient, settings: ApiSettings
) -> None:
    app.state.sessions._settings = settings.model_copy(update={"login_attempts_per_ip": 3})
    statuses = [(await login(client, f"{n}@example.com")).status_code for n in range(5)]
    assert statuses == [401, 401, 401, 429, 429]


# --- Refreshing -------------------------------------------------------------


async def test_refresh_replaces_the_token(client: AsyncClient, user: Person) -> None:
    await login(client, user.email)
    first = client.cookies[COOKIE]
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200
    assert client.cookies[COOKIE] != first
    assert (await client.get("/me", headers=bearer(refreshed))).status_code == 200
    assert (await client.post("/auth/refresh")).status_code == 200


async def test_reusing_an_old_token_ends_the_session(
    client: AsyncClient, world: World, user: Person
) -> None:
    signed_in = await login(client, user.email)
    stolen = client.cookies[COOKIE]
    await client.post("/auth/refresh")
    current = client.cookies[COOKIE]
    await world.sql("UPDATE refresh_tokens SET used_at = used_at - interval '11 seconds'")

    assert (await refresh_with(client, stolen)).status_code == 401
    # The thief and the owner are both out, including tokens issued earlier.
    assert (await refresh_with(client, current)).status_code == 401
    assert (await client.get("/me", headers=bearer(signed_in))).status_code == 401
    assert "session.token_reuse_detected" in await world.actions(user.tenant_id)


async def test_two_tabs_refreshing_together_both_work_without_forking(
    client: AsyncClient, world: World, user: Person
) -> None:
    await login(client, user.email)
    cookie = client.cookies[COOKIE]
    responses = await asyncio.gather(*(refresh_with(client, cookie) for _ in range(4)))
    assert [r.status_code for r in responses] == [200] * 4
    assert sum("set-cookie" in r.headers for r in responses) == 1
    unused = await world.sql(
        "SELECT count(*) FROM refresh_tokens WHERE tenant_id = :t AND used_at IS NULL",
        t=user.tenant_id,
    )
    assert unused == 1


@pytest.mark.parametrize("cookie", ["", "x", "0" * 32 + ".guess", "not-hex.guess", "é"])
async def test_invalid_refresh_cookies_are_refused(client: AsyncClient, cookie: str) -> None:
    client.cookies.clear()
    headers = {"Cookie": f"{COOKIE}={cookie}".encode()}
    assert (await client.post("/auth/refresh", headers=headers)).status_code == 401  # type: ignore[arg-type]


async def test_a_token_cannot_be_used_in_another_organization(
    client: AsyncClient, world: World, user: Person
) -> None:
    await login(client, user.email)
    secret = client.cookies[COOKIE].partition(".")[2]
    other = await world.tenant()
    assert (await refresh_with(client, f"{other.hex}.{secret}")).status_code == 401


async def test_sessions_expire_when_idle_and_at_the_maximum_age(
    client: AsyncClient, world: World, user: Person
) -> None:
    signed_in = await login(client, user.email)
    await world.sql(
        "UPDATE sessions SET created_at = now() - interval '89 days' WHERE user_id = :id",
        id=user.id,
    )
    await client.post("/auth/refresh")
    remaining = await world.sql(
        "SELECT max(expires_at) - now() FROM sessions s WHERE user_id = :id"
        " AND EXISTS (SELECT 1 FROM refresh_tokens r WHERE r.session_id = s.id)",
        id=user.id,
    )
    assert timedelta(hours=23) < remaining <= timedelta(days=1), "refreshing passed the maximum"

    await world.sql("UPDATE sessions SET expires_at = now() WHERE user_id = :id", id=user.id)
    assert (await client.post("/auth/refresh")).status_code == 401
    assert (await client.get("/me", headers=bearer(signed_in))).status_code == 401


# --- Signing out ------------------------------------------------------------


async def test_logout_ends_only_this_session(client: AsyncClient, user: Person) -> None:
    signed_in = await login(client, user.email)
    cookie = client.cookies[COOKIE]
    assert (await client.post("/auth/logout")).status_code == 204
    assert COOKIE not in client.cookies
    assert (await client.get("/me", headers=bearer(signed_in))).status_code == 401
    assert (await refresh_with(client, cookie)).status_code == 401
    assert (await client.get("/me", headers=user.headers)).status_code == 200


async def test_logout_all_ends_every_session(client: AsyncClient, user: Person) -> None:
    signed_in = await login(client, user.email)
    response = await client.post("/auth/logout-all", headers=bearer(signed_in))
    assert response.status_code == 204
    for headers in (bearer(signed_in), user.headers):
        assert (await client.get("/me", headers=headers)).status_code == 401


# --- Attacks on the access token and cookie ---------------------------------


async def test_forged_access_tokens_are_refused(
    client: AsyncClient, world: World, user: Person, settings: ApiSettings
) -> None:
    key = settings.access_token_secret.get_secret_value()
    victim = await world.person(await world.tenant(), "admin")
    now = datetime.now(UTC)
    valid = {
        "iss": "documind",
        "sub": str(user.id),
        "org": str(user.tenant_id),
        "sid": str(user.session_id),
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }

    async def status(claims: dict[str, object], key: str = key, algorithm: str = "HS256") -> int:
        token = jwt.encode(claims, key, algorithm=algorithm)
        response = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
        return response.status_code

    assert await status(valid) == 200
    assert await status(valid, key="another-signing-key-of-sufficient-length") == 401
    assert await status(valid, key="", algorithm="none") == 401
    assert await status(valid | {"exp": now - timedelta(seconds=1)}) == 401
    assert await status(valid | {"iss": "someone-else"}) == 401
    assert await status({k: v for k, v in valid.items() if k != "exp"}) == 401
    assert await status(valid | {"sub": "not-an-id"}) == 401
    # Correctly signed but inconsistent claims must not combine two identities.
    assert await status(valid | {"org": str(victim.tenant_id)}) == 401
    assert await status(valid | {"sub": str(victim.id)}) == 401
    assert await status(valid | {"sid": str(victim.session_id)}) == 401


async def test_other_websites_cannot_use_the_cookie(client: AsyncClient, user: Person) -> None:
    await login(client, user.email)
    for origin in ("https://evil.example", "null", "https://test.evil.example"):
        for path in ("/auth/refresh", "/auth/logout", "/auth/login"):
            response = await client.post(path, headers={"Origin": origin})
            assert (response.status_code, response.json()["code"]) == (403, "wrong_origin")
    allowed = await client.post("/auth/refresh", headers={"Origin": "https://test"})
    assert allowed.status_code == 200


async def test_logs_identify_the_caller_but_hold_no_secrets(
    client: AsyncClient, user: Person, capsys: pytest.CaptureFixture[str]
) -> None:
    # As when deployed, and again now so that it writes to the captured output.
    configure_logging("INFO", include_exception_messages=False)
    signed_in = await login(client, user.email)
    await login(client, user.email, "a wrong password")
    await client.get("/me", headers=bearer(signed_in))
    captured = capsys.readouterr()
    output = captured.out + captured.err
    records = [json.loads(line) for line in output.splitlines()]
    me = next(r for r in records if r.get("route") == "/api/v1/me")
    assert me["user_id"] == str(user.id)
    assert me["tenant_id"] == str(user.tenant_id)
    for private in (
        user.email,
        PASSWORD,
        "a wrong password",
        signed_in.json()["access_token"],
        client.cookies[COOKIE],
    ):
        assert private not in output
