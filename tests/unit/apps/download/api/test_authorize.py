from uuid import UUID

import pytest

from apps.download.models import Share
from apps.refdata.models import AccessType

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def mock_authorization(requests_mock):
    def _mock_authorization(dataset_id: str | UUID, **extra):
        authorization = {
            "dataset_id": f"{dataset_id}",
            "scope": None,
            "access_id": "f123bc",
            "access_token": "sh4r3t0k3n",
            "expires": "2026-06-22T11:16:57Z",
            "sitemap_url": "https://download-test/sitemap.xml",
            "resourcelist_url": "https://download-test/.well-known/resourcesync/resourcelist.xml",
            "changelist_url": "https://download-test/.well-known/resourcesync/changelist.xml",
            "preview_url": f"https://download-test/api/preview/{dataset_id}",
            "metadata_url": f"https://download-test/api/metadata/{dataset_id}",
            "download_url": "https://download-test/api/download?access_id=fvdy1j&access_token=sh4r3t0k3n",
            "curl": "curl info",
            "wget": "wget info",
            "rclone_ls": "rclone_ls info",
            "rclone_copy": "rclone_copy info",
            "rclone_mount": "rclone_mount info",
            "windows_mount_en": "windows_mount_en info",
            "windows_mount_fi": "windows_mount_fi info",
            "windows_mount_sv": "windows_mount_sv info",
            "macos_mount_en": "macos_mount_en info",
            "macos_mount_fi": "macos_mount_fi info",
            "macos_mount_sv": "macos_mount_sv info",
            "linux_mount_en": "linux_mount_en info",
            "linux_mount_fi": "linux_mount_fi info",
            "linux_mount_sv": "linux_mount_sv info",
            **extra,
        }
        return requests_mock.post("https://download-test/api/authorize", json=authorization)

    return _mock_authorization


def test_authorize(client, mock_authorization, dataset_with_files):
    dataset_with_files.publish()

    mock_authorization(dataset_with_files.id)
    payload = {
        "dataset_id": dataset_with_files.id,
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text

    data = resp.json()
    assert data["curl"] == "curl info"
    assert data["dataset_id"] == f"{dataset_with_files.id}"

    assert Share.objects.count() == 1
    assert Share.objects.first().dataset == dataset_with_files
    assert Share.objects.first().user is None


def test_authorize_disabled(client, settings):
    settings.DOWNLOAD_ENABLED = False
    resp = client.post("/v3/download/authorize", {}, content_type="application/json")
    assert resp.status_code == 405, resp.text


def test_authorize_logged_in(
    client, user_client, mock_authorization, dataset_with_files_metadata_requires_login
):
    dataset = dataset_with_files_metadata_requires_login
    dataset.access_rights.access_type = AccessType.objects.get(
        url="http://uri.suomi.fi/codelist/fairdata/access_type/code/login"
    )
    dataset.access_rights.save()
    dataset.publish()

    mock_authorization(dataset.id)
    payload = {
        "dataset_id": dataset.id,
    }

    # Login required by dataset
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 403, resp.text
    assert "You do not have permission to download" in resp.json()["detail"]

    resp = user_client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text

    assert Share.objects.count() == 1
    assert Share.objects.first().dataset == dataset
    assert Share.objects.first().user == user_client._user


@pytest.mark.parametrize(
    "scope,ok",
    [
        ["", True],  # Root directory (same as no scope)
        ["dir2", True],  # Directory
        ["dir2/a.txt", True],  # File
        ["dir3", False],  # Not in dataset
        ["dir3/file.pdf", False],  # Not in dataset
        ["thisdoesnotexist/at/all", False],  # Does not exist
        ["/dir2", False],  # Wrong scope format
        ["dir2/", False],  # Wrong scope format
        ["dir2/////a.txt", False],  # Wrong scope format
    ],
)
def test_authorize_scope(scope, ok, client, mock_authorization, dataset_with_files):
    dataset_with_files.publish()

    mock_authorization(dataset_with_files.id)
    payload = {"dataset_id": dataset_with_files.id, "scope": scope}

    resp = client.post("/v3/download/authorize", payload, content_type="application/json")

    if ok:
        assert resp.status_code == 200, resp.text
        assert Share.objects.count() == 1
    else:
        assert resp.status_code == 400, resp.text
        assert Share.objects.count() == 0
