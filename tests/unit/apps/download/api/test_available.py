from uuid import UUID

import pytest
from django.test.client import Client
from django.utils import timezone

from apps.download.models import Share
from apps.files.factories import FileFactory
from apps.refdata.models import AccessType

pytestmark = [pytest.mark.django_db]


def test_download_available(client, requests_mock, dataset_with_files):
    dataset_with_files.publish()

    requests_mock.get(
        f"https://download-test/api/available/{dataset_with_files.id}",
        text="Dataset share exists and is available for access",
        status_code=200,
    )
    resp = client.get(
        f"/v3/download/available/{dataset_with_files.id}", content_type="application/json"
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == "Dataset share exists and is available for access"


def test_download_available_not_ready(client, requests_mock, dataset_with_files):
    dataset_with_files.publish()

    requests_mock.get(
        f"https://download-test/api/available/{dataset_with_files.id}",
        json={"detail": "Dataset share not found or not ready"},
        status_code=404,
    )
    resp = client.get(
        f"/v3/download/available/{dataset_with_files.id}", content_type="application/json"
    )
    assert resp.status_code == 404, resp.text
    assert resp.json() == {"detail": "Dataset share not found or not ready"}


def test_download_available_service_unavailable(client, requests_mock, dataset_with_files):
    dataset_with_files.publish()

    requests_mock.get(
        f"https://download-test/api/available/{dataset_with_files.id}",
        status_code=500,
    )
    resp = client.get(
        f"/v3/download/available/{dataset_with_files.id}", content_type="application/json"
    )
    assert resp.status_code == 503, resp.text
    assert resp.json() == {"detail": "Service temporarily unavailable, try again later."}


def test_download_available_no_perm(client, dataset_with_files):
    resp = client.get(
        f"/v3/download/available/{dataset_with_files.id}", content_type="application/json"
    )
    assert resp.status_code == 404, resp.text  # Dataset not published
