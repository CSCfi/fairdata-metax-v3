from datetime import timedelta
import pytest
from altcha import Challenge, Payload, solve_challenge
from django.test import override_settings
from django.utils import timezone

from apps.download.sessions import PowSession
from apps.download.throttling import PowSessionRateThrottle


@pytest.mark.django_db
def test_download_challenge(client):
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200

    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    payload = Payload(challenge=challenge, solution=solution)

    resp = client.post(
        "/v3/download/challenges/verify", data=payload.to_dict(), content_type="application/json"
    )
    assert resp.status_code == 200, resp.data


@pytest.mark.django_db
def test_download_challenge_invalid_signature(client):
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200

    challenge = Challenge.from_dict(resp.json())
    challenge.signature += "jeejee"
    solution = solve_challenge(challenge)
    payload = Payload(challenge=challenge, solution=solution)

    resp = client.post(
        "/v3/download/challenges/verify", data=payload.to_dict(), content_type="application/json"
    )
    assert resp.status_code == 403
    assert "Invalid signature" in resp.text


@pytest.mark.django_db
def test_download_challenge_invalid_solution(client):
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200

    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    solution.counter += 10
    payload = Payload(challenge=challenge, solution=solution)

    resp = client.post(
        "/v3/download/challenges/verify", data=payload.to_dict(), content_type="application/json"
    )
    assert resp.status_code == 403
    assert "Invalid solution" in resp.text


@pytest.mark.django_db
def test_download_challenge_missing_payload(client):
    resp = client.post("/v3/download/challenges/verify", content_type="application/json")
    assert resp.status_code == 400
    assert "Missing challenge payload" in resp.text


@pytest.mark.django_db
def test_download_challenge_invalid_payload(client):
    resp = client.post(
        "/v3/download/challenges/verify", data={"bleh": 1}, content_type="application/json"
    )
    assert resp.status_code == 400
    assert "Invalid challenge payload" in resp.text


@pytest.mark.django_db
def test_download_challenge_prevent_reuse(client, settings):
    # Enable cache so used challenges can be stored
    settings.CACHES["default"] = {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }

    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200

    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    payload = Payload(challenge=challenge, solution=solution)

    data = payload.to_dict()
    resp = client.post(
        "/v3/download/challenges/verify", data=data, content_type="application/json"
    )
    assert resp.status_code == 200, resp.data

    resp = client.post(
        "/v3/download/challenges/verify", data=data, content_type="application/json"
    )
    assert resp.status_code == 403, resp.data
    assert "Challenge already used" in resp.text


@pytest.mark.django_db
def test_download_challenge_not_enabled(settings, client):
    settings.DOWNLOAD_ALTCHA_HMAC_SECRET = ""

    resp = client.post("/v3/download/challenges/create", content_type="application/json")
    assert resp.status_code == 503, resp.data
    assert "not enabled" in resp.text

    resp = client.post("/v3/download/challenges/verify", content_type="application/json")
    assert resp.status_code == 503, resp.data
    assert "not enabled" in resp.text


@pytest.mark.django_db
def test_download_challenge_too_soon(client, settings):
    settings.DOWNLOAD_POW_MIN_SESSION_AGE = 10
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 403
    assert int(resp.headers.get("Retry-After")) > 0
    assert "Session too new" in resp.text


@pytest.mark.django_db
def test_download_challenge_session_mismatch(client):
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200

    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    payload = Payload(challenge=challenge, solution=solution)

    client.cookies.clear()  # Reset session
    resp = client.post(
        "/v3/download/challenges/verify", data=payload.to_dict(), content_type="application/json"
    )
    assert resp.status_code == 403, resp.data
    assert "session mismatch" in resp.text


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
@pytest.mark.django_db
def test_download_challenge_rate_limit(client, settings, monkeypatch):
    settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["download_create_challenge"] = "3/min"

    # Fake the timer used by the rate limiter
    faketime: int = 0  # seconds
    monkeypatch.setattr(PowSessionRateThrottle, "timer", lambda *args: faketime)

    # Allow 3 requests/minute
    faketime = 0
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200, resp.data
    faketime = 10
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200, resp.data
    faketime = 20
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200, resp.data
    faketime = 30
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 429, resp.data
    assert int(resp.headers["Retry-After"]) > 0

    # 1 minute passed from first request, allow 1 more
    faketime = 60
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200, resp.data
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 429, resp.data
    assert int(resp.headers["Retry-After"]) > 0
