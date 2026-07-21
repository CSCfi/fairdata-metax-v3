from uuid import UUID

import pytest
from django.test.client import Client
from django.utils import timezone

from apps.download.models import Share
from apps.files.factories import FileFactory
from apps.refdata.models import AccessType

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def mock_authorization(requests_mock):

    def _mock_authorization(dataset_id: str | UUID, **extra):
        counter = 0

        def callback(request, context):
            nonlocal counter

            data = request.json()
            access_id = data.get("access_id")
            token = data.get("access_token")
            if not (access_id and token):
                counter += 1
                access_id = f"access_id-{counter}"
                token = f"sh4r3t0k3n-{counter}"

            expires = timezone.now() + timezone.timedelta(days=7)

            return {
                "dataset_id": f"{dataset_id}",
                "scope": None,
                "access_id": access_id,
                "access_token": token,
                "expires": expires.isoformat(),
                "sitemap_url": "https://download-test/sitemap.xml",
                "resourcelist_url": "https://download-test/.well-known/resourcesync/resourcelist.xml",
                "changelist_url": "https://download-test/.well-known/resourcesync/changelist.xml",
                "preview_url": f"https://download-test/api/preview/{dataset_id}",
                "metadata_url": f"https://download-test/api/metadata/{dataset_id}",
                "download_url": f"https://download-test/api/download?access_id={access_id}&access_token={token}",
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

        return requests_mock.post("https://download-test/api/authorize", json=callback)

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
        ["deeply/nested", True],  # Dir itself has no but has subdir with files
        ["dir3", False],  # Not in dataset
        ["dir3/file.pdf", False],  # Not in dataset
        ["thisdoesnotexist/at/all", False],  # Does not exist
        ["/dir2", False],  # Wrong scope format
        ["dir2/", False],  # Wrong scope format
        ["dir2/////a.txt", False],  # Wrong scope format
    ],
)
def test_authorize_scope(scope, ok, client, mock_authorization, dataset_with_files, file_tree):
    file = FileFactory(
        pathname="/deeply/nested/file/path/filee.csv",
        storage=file_tree["storage"],
    )
    dataset_with_files.file_set.files.add(file)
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


def test_authorize_auth_to_anon_to_auth(user, mock_authorization, dataset_with_files):
    dataset_with_files.publish()
    mock_authorization(dataset_with_files.id)

    payload = {
        "dataset_id": dataset_with_files.id,
    }

    client = Client()
    client.force_login(user)
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_id"] == "access_id-1"
    assert resp.json()["access_token"] == "sh4r3t0k3n-1"

    client.logout()
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_id"] == "access_id-2"
    assert resp.json()["access_token"] == "sh4r3t0k3n-2"

    # Forget anonymously created shares, use user share
    client = Client()
    client.force_login(user)
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_id"] == "access_id-1"
    assert resp.json()["access_token"] == "sh4r3t0k3n-1"


def test_authorize_auth_flows(user, mock_authorization, dataset_with_files, subtests, settings):
    settings.SESSION_COOKIE_NAME = "django_session"

    dataset_with_files.publish()
    payload = {
        "dataset_id": dataset_with_files.id,
    }

    # req1_authd, req2_authd, clear_session -> expect token reuse?
    cases = [
        # Download session kept between requests
        [0, 0, 0, 1],  # anon, anon -> keep token
        [1, 0, 0, 0],  # auth, anon -> new token
        [0, 1, 0, 1],  # anon, auth -> keep token
        [1, 1, 0, 1],  # auth, auth -> keep token
        # Download session cleared between requests
        [0, 0, 1, 0],  # anon, anon -> new token
        [1, 0, 1, 0],  # auth, anon -> new token
        [0, 1, 1, 0],  # anon, auth -> new token
        [1, 1, 1, 1],  # auth, auth -> keep token
    ]

    for case in cases:
        req1_authd, req2_authd, clear_session, expect_reuse = case
        with subtests.test(f"{req1_authd=}, {req2_authd=}, {clear_session=}, {expect_reuse=}"):
            Share.objects.all().delete()
            mock_authorization(dataset_with_files.id)

            client = Client()
            if req1_authd:
                client.force_login(user)
            resp = client.post("/v3/download/authorize", payload, content_type="application/json")
            assert resp.status_code == 200, resp.text
            assert resp.json()["access_id"] == "access_id-1"
            assert resp.json()["access_token"] == "sh4r3t0k3n-1"

            if clear_session:
                del client.cookies["dl_session"]  # Clear download session
            if req2_authd and ("django_session" not in client.cookies):
                client.force_login(user)
            if not req2_authd and ("django_session" in client.cookies):
                # Simulate logout by Django session expiring so download session is kept
                del client.cookies["django_session"]

            resp = client.post("/v3/download/authorize", payload, content_type="application/json")
            assert resp.status_code == 200, resp.text
            if expect_reuse:
                assert resp.json()["access_id"] == "access_id-1"
                assert resp.json()["access_token"] == "sh4r3t0k3n-1"
            else:
                assert resp.json()["access_id"] == "access_id-2"
                assert resp.json()["access_token"] == "sh4r3t0k3n-2"


def test_authorize_revoked(client, mock_authorization, dataset_with_files):
    """Test that existing share is not used if it is marked as revoked."""
    dataset_with_files.publish()
    mock = mock_authorization(dataset_with_files.id)

    payload = {
        "dataset_id": dataset_with_files.id,
    }

    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_id"] == "access_id-1"
    assert resp.json()["access_token"] == "sh4r3t0k3n-1"

    Share.objects.filter(access_id="access_id-1").update(revoked=timezone.now())

    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text
    assert resp.json()["access_id"] == "access_id-2"
    assert resp.json()["access_token"] == "sh4r3t0k3n-2"

    assert mock.call_count == 2
    request_data = mock.last_request.json()
    assert "access_id" not in request_data
    assert "access_token" not in request_data
