"""Tests for listing dataset files with /dataset/<id>/files endpoint."""

import pytest
from django.contrib.auth.models import Group

from apps.core import factories
from apps.core.models import AccessType, RestrictionGrounds
from tests.utils import assert_nested_subdict

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


def test_dataset_files(admin_client, dataset_with_files, data_urls):
    url = data_urls(dataset_with_files)["files"]
    res = admin_client.get(url)
    assert res.status_code == 200
    assert_nested_subdict(
        {
            "results": [
                {"pathname": "/dir1/file.csv"},
                {"pathname": "/dir2/a.txt"},
                {"pathname": "/dir2/b.txt"},
                {"pathname": "/dir2/subdir/file1.txt"},
            ]
        },
        res.data,
        check_list_length=True,
    )


def test_dataset_files_single_file(admin_client, dataset_with_files, data_urls):
    file_id = dataset_with_files.file_set.files.get(filename="file.csv").id
    url = f'{data_urls(dataset_with_files)["files"]}/{file_id}'
    res = admin_client.get(url)
    assert res.status_code == 200
    assert_nested_subdict(
        {"pathname": "/dir1/file.csv"},
        res.data,
        check_list_length=True,
    )


def test_dataset_files_no_pagination(admin_client, dataset_with_files, data_urls):
    url = data_urls(dataset_with_files)["files"]
    res = admin_client.get(url, {"pagination": "false"})
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"pathname": "/dir1/file.csv"},
            {"pathname": "/dir2/a.txt"},
            {"pathname": "/dir2/b.txt"},
            {"pathname": "/dir2/subdir/file1.txt"},
        ],
        res.data,
        check_list_length=True,
    )


def test_dataset_directories(admin_client, dataset_with_files, data_urls):
    url = data_urls(dataset_with_files)["directories"]
    res = admin_client.get(
        url,
        {
            "pagination": False,
            "path": "/dir2/",
        },
    )
    assert res.status_code == 200
    assert_nested_subdict(
        {
            "directory": {
                "name": "dir2",
                "file_count": 3,
                "size": 3 * 1024,
            },
            "directories": [
                {"name": "subdir", "file_count": 1, "size": 1024},
            ],
            "files": [
                {"filename": "a.txt"},
                {"filename": "b.txt"},
            ],
        },
        res.data,
        check_list_length=True,
    )


def test_dataset_directories_no_files(admin_client, dataset_with_files, data_urls):
    another_dataset = factories.DatasetFactory()
    url = data_urls(another_dataset)["directories"]
    res = admin_client.get(
        url,
        {
            "pagination": False,
        },
    )
    assert res.status_code == 404


def test_dataset_file_set_no_files(admin_client, dataset_with_files, data_urls):
    another_dataset = factories.DatasetFactory()
    url = data_urls(another_dataset)["dataset"]
    res = admin_client.get(
        url,
        {
            "pagination": False,
        },
    )
    assert res.data.get("fileset") is None


def test_dataset_files_with_file_metadata_hidden(
    admin_client, user_client, client, dataset_with_files_metadata_requires_login, data_urls
):
    url = data_urls(dataset_with_files_metadata_requires_login)["files"]
    res = admin_client.get(url)
    assert res.status_code == 200
    assert_nested_subdict(
        {
            "results": [
                {"pathname": "/dir1/file.csv"},
                {"pathname": "/dir2/a.txt"},
                {"pathname": "/dir2/b.txt"},
                {"pathname": "/dir2/subdir/file1.txt"},
            ]
        },
        res.data,
        check_list_length=True,
    )

    res = user_client.get(url)
    assert res.status_code == 200
    assert_nested_subdict(
        {
            "results": [
                {"pathname": "/dir1/file.csv"},
                {"pathname": "/dir2/a.txt"},
                {"pathname": "/dir2/b.txt"},
                {"pathname": "/dir2/subdir/file1.txt"},
            ]
        },
        res.data,
        check_list_length=True,
    )

    res = client.get(url)
    assert res.status_code == 403
    assert (
        res.json()["detail"] == "You do not have permission to view file metadata of this dataset"
    )


def test_is_sensitive_hidden_for_nonpas(
    admin_client,
    pas_client,
    ida_client,
    user_client,
    data_urls,
    dataset_with_files_metadata_requires_login,
):
    """
    Test that 'is_sensitive' field is only visible for the PAS service user
    """
    url = data_urls(dataset_with_files_metadata_requires_login)["files"]

    # Visible for admin and PAS
    for client in [admin_client, pas_client]:
        res = client.get(url)
        data = res.data
        assert len(data["results"]) == 4
        assert all("is_sensitive" in file for file in data["results"])

    for client in [ida_client, user_client]:
        res = client.get(url)
        data = res.data
        assert len(data["results"]) == 4
        assert all("is_sensitive" not in file for file in data["results"])


def test_dataset_restricted_files_data_access(user_client, dataset_with_files, data_urls):
    dataset_with_files.access_rights.access_type = AccessType.objects.get(
        url="http://uri.suomi.fi/codelist/fairdata/access_type/code/restricted"
    )
    dataset_with_files.access_rights.restriction_grounds.add(RestrictionGrounds.objects.first())
    dataset_with_files.access_rights.show_file_metadata = False
    dataset_with_files.access_rights.save()
    group = Group.objects.create(name="data_access")
    dataset_with_files.data_catalog.dataset_groups_restricted_data_access.add(group)
    dataset_with_files.publish()

    file_url = data_urls(dataset_with_files)["files"]
    dir_url = data_urls(dataset_with_files)["directories"]

    # No data access
    res = user_client.get(file_url)
    assert res.status_code == 403
    assert (
        res.json()["detail"] == "You do not have permission to view file metadata of this dataset"
    )

    res = user_client.get(dir_url)
    assert res.status_code == 403
    assert (
        res.json()["detail"] == "You do not have permission to view file metadata of this dataset"
    )

    # Data access from group
    user_client._user.groups.add(group)

    res = user_client.get(file_url)
    assert res.status_code == 200
    assert res.data["count"] == 4

    res = user_client.get(dir_url)
    assert res.status_code == 200
    assert res.data["count"] == 2


def test_dataset_not_available(user_client, dataset_with_files, data_urls):
    group = Group.objects.create(name="data_access")
    dataset_with_files.data_catalog.dataset_groups_restricted_data_access.add(group)

    file_url = data_urls(dataset_with_files)["files"]
    dir_url = data_urls(dataset_with_files)["directories"]

    # Unpublished dataset
    res = user_client.get(file_url)
    assert res.status_code == 404
    assert res.json()["detail"] == "Dataset not found or you do not have permission to access it"

    res = user_client.get(dir_url)
    assert res.status_code == 404
    assert res.json()["detail"] == "Dataset not found or you do not have permission to access it"
