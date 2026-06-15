import pytest

pytestmark = [pytest.mark.django_db]


def test_download_status_ok(client, requests_mock):
    requests_mock.get(
        url="https://download-test/api/status",
        json={"service_started": "2026-06-09T11:22:33Z"},
        status_code=200,
    )

    resp = client.get("/v3/download/status")
    assert resp.status_code == 200


def test_download_status_fail(client, requests_mock):
    requests_mock.get(
        url="https://download-test/api/status",
        json={"service_started": "2026-06-09T11:22:33Z"},
        status_code=500,
    )

    resp = client.get("/v3/download/status")
    assert resp.status_code == 503


def test_download_status_not_enabled(client, requests_mock, settings):
    settings.DOWNLOAD_ENABLED = False
    resp = client.get("/v3/download/status")
    assert resp.status_code == 405
