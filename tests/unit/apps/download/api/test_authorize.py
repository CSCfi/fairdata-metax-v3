from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from altcha import Challenge, Payload, solve_challenge
from django.test import override_settings
from django.test.client import Client
from django.utils import timezone

from apps.core import factories
from apps.download.models import Share
from apps.files.factories import FileFactory
from apps.refdata.models import AccessType

pytestmark = [pytest.mark.django_db]


@dataclass
class MockShares:
    mock: Any
    share_dataset: Callable[[str | dict], None]
    reset_shares: Callable[[], None]


@pytest.fixture
def mock_shares(requests_mock) -> MockShares:
    mock_shares: dict[str, dict] = {}
    counter = 0

    def callback(request, context):
        nonlocal counter

        data = request.json()
        access_id = data.get("access_id")
        dataset_id = data.get("dataset_id")
        token = data.get("access_token")

        if dataset_id not in mock_shares:
            context.status_code = 404
            return f"Share not found for dataset {dataset_id}"

        share: dict | None = None
        if access_id and token:
            # Throws error access id or token is wrong. The actual
            # service will just create a new temporary share in that case.
            share = mock_shares[dataset_id][f"{access_id}:{token}"]

        if not (access_id and token):
            counter += 1
            access_id = f"access_id-{counter}"
            token = f"sh4r3t0k3n-{counter}"

        expires = timezone.now() + timezone.timedelta(days=7)

        if not share:
            share = {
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
            }
            mock_shares[dataset_id][f"{access_id}:{token}"] = share

        return share

    def create_share(dataset_id: str | UUID, **extra):
        """Create mock share for dataset."""
        mock_shares[str(dataset_id)] = {}

    def reset_shares():
        """Clear shares and counter."""
        nonlocal counter
        counter = 0
        mock_shares.clear()

    return MockShares(
        mock=requests_mock.post("https://download-test/api/authorize", json=callback),
        share_dataset=create_share,
        reset_shares=reset_shares,
    )


def test_authorize(client, mock_shares, dataset_with_files):
    dataset_with_files.publish()

    mock_shares.share_dataset(dataset_with_files.id)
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


def test_authorize_multiple_datasets(
    client, mock_shares, dataset_with_files, file_tree, data_catalog
):
    dataset_with_files.publish()

    # Create another dataset with fiels
    other_dataset = factories.PublishedDatasetFactory(
        data_catalog=data_catalog,
        persistent_identifier="somepid2",
        access_rights__access_type=AccessType.objects.get(
            url="http://uri.suomi.fi/codelist/fairdata/access_type/code/open"
        ),
        access_rights__restriction_grounds=[],
    )
    storage = next(iter(file_tree["files"].values())).storage
    file_set = factories.FileSetFactory(dataset=other_dataset, storage=storage)
    file_set.files.set(
        [
            file_tree["files"]["/dir1/file.csv"],
            file_tree["files"]["/dir2/a.txt"],
        ]
    )

    mock_shares.share_dataset(other_dataset.id)
    mock_shares.share_dataset(dataset_with_files.id)

    # Authorize share for first dataset
    payload = {
        "dataset_id": dataset_with_files.id,
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text

    data = resp.json()
    assert data["dataset_id"] == f"{dataset_with_files.id}"

    assert Share.objects.count() == 1
    assert Share.objects.first().dataset == dataset_with_files

    # Authorize share for second dataset
    payload = {
        "dataset_id": other_dataset.id,
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200, resp.text

    data = resp.json()
    assert data["dataset_id"] == f"{other_dataset.id}"

    shares = list(Share.objects.order_by("expires"))
    assert len(shares) == 2
    assert shares[0].dataset == dataset_with_files
    assert shares[1].dataset == other_dataset


def test_authorize_disabled(client, settings):
    settings.DOWNLOAD_ENABLED = False
    resp = client.post("/v3/download/authorize", {}, content_type="application/json")
    assert resp.status_code == 405, resp.text


def test_authorize_logged_in(
    client, user_client, mock_shares, dataset_with_files_metadata_requires_login
):
    dataset = dataset_with_files_metadata_requires_login
    dataset.access_rights.access_type = AccessType.objects.get(
        url="http://uri.suomi.fi/codelist/fairdata/access_type/code/login"
    )
    dataset.access_rights.save()
    dataset.publish()

    mock_shares.share_dataset(dataset.id)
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
def test_authorize_scope(scope, ok, client, mock_shares, dataset_with_files, file_tree):
    file = FileFactory(
        pathname="/deeply/nested/file/path/filee.csv",
        storage=file_tree["storage"],
    )
    dataset_with_files.file_set.files.add(file)
    dataset_with_files.publish()

    mock_shares.share_dataset(dataset_with_files.id)
    payload = {"dataset_id": dataset_with_files.id, "scope": scope}

    resp = client.post("/v3/download/authorize", payload, content_type="application/json")

    if ok:
        assert resp.status_code == 200, resp.text
        assert Share.objects.count() == 1
    else:
        assert resp.status_code == 400, resp.text
        assert Share.objects.count() == 0


def test_authorize_auth_to_anon_to_auth(user, mock_shares, dataset_with_files):
    dataset_with_files.publish()
    mock_shares.share_dataset(dataset_with_files.id)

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


def test_authorize_auth_flows(user, mock_shares, dataset_with_files, subtests, settings):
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
            mock_shares.reset_shares()
            mock_shares.share_dataset(dataset_with_files.id)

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


def test_authorize_revoked(client, mock_shares, dataset_with_files):
    """Test that existing share is not used if it is marked as revoked."""
    dataset_with_files.publish()
    mock_shares.share_dataset(dataset_with_files.id)
    mock = mock_shares.mock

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


def test_authorize_challenge(client, mock_shares, dataset_with_files, settings):
    dataset_with_files.publish()
    mock_shares.share_dataset(dataset_with_files.id)
    settings.DOWNLOAD_POW_REQUIRE_CHALLENGE = True

    # Successful challenge
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200
    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    payload = {
        "dataset_id": dataset_with_files.id,
        "challenge": Payload(challenge=challenge, solution=solution).to_dict(),
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200

    data = resp.json()
    assert data["curl"] == "curl info"
    assert Share.objects.count() == 1


# Enable cache so used challenges can be stored
@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    DOWNLOAD_POW_REQUIRE_CHALLENGE=True,
)
def test_authorize_challenge_twice(client, mock_shares, dataset_with_files):
    dataset_with_files.publish()
    mock_shares.share_dataset(dataset_with_files.id)

    # Successful challenge
    resp = client.post("/v3/download/challenges/create")
    assert resp.status_code == 200
    challenge = Challenge.from_dict(resp.json())
    solution = solve_challenge(challenge)
    payload = {
        "dataset_id": dataset_with_files.id,
        "challenge": Payload(challenge=challenge, solution=solution).to_dict(),
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 200

    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 403, resp.data
    assert resp.json()["detail"] == "Challenge already used"


def test_authorize_challenge_required(client, mock_shares, dataset_with_files, settings):
    dataset_with_files.publish()
    mock_shares.share_dataset(dataset_with_files.id)
    settings.DOWNLOAD_POW_REQUIRE_CHALLENGE = True

    # Missing payload
    payload = {
        "dataset_id": dataset_with_files.id,
    }
    resp = client.post("/v3/download/authorize", payload, content_type="application/json")
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "Missing challenge payload"
