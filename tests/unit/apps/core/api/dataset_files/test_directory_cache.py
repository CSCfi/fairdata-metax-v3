"""Tests for directory cache interactions with datasets files."""

from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlencode

from django.db.models import Q
import pytest
from apps.core import factories
from apps.core.models.catalog_record.dataset import Dataset
from apps.core.models.catalog_record.dataset_index import DatasetIndexEntry
from apps.files.models.directory import DirectoryCacheEntry

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


def get_timestamp(timestamp_filters: list = []) -> datetime | None:
    timestamps = (
        DirectoryCacheEntry.objects.order_by()
        .values_list("timestamp", flat=True)
        .filter(*timestamp_filters)
        .distinct()
    )
    assert len(timestamps) <= 1
    if not timestamps:
        return None
    return timestamps[0]


@pytest.fixture
def file_json(file_tree):
    return {
        "pathname": "/some/file/path/file.pdf",
        "modified": "2017-09-27T12:38:18Z",
        "frozen": "2017-09-27T12:38:18Z",
        "size": 1024,
        "storage_service": file_tree["storage"].storage_service,
        "csc_project": file_tree["storage"].csc_project,
        "checksum": "md5:string",
        "storage_identifier": "identifier",
        "user": "string",
    }


@pytest.fixture
def other_dataset(file_tree) -> Dataset:
    dataset = factories.PublishedDatasetFactory(state="draft")
    fileset = factories.FileSetFactory(dataset=dataset, storage=file_tree["storage"])
    fileset.files.add(
        file_tree["files"]["/dir2/a.txt"],
        file_tree["files"]["/dir2/c.txt"],  # not in dataset_with_files
    )
    return dataset


@pytest.fixture
def check_timestamp(admin_client, dataset_with_files, data_urls):
    """Context manager fixture to assert directory cache timestamps invalidation.

    Usage:
        with check_timestamp(should_invalidate=True):
            # perform action that may or may not invalidate the cache

    Args:
        should_invalidate (bool): Is the operation expected to invalidate (update) the timestamp.
        url (str): Request url. By default, requests directories for dataset_with_files.
    """
    url = data_urls(dataset_with_files)["directories"]

    @contextmanager
    def fn(should_invalidate: bool, url: str = url, timestamp_filters: list = []):
        # Request dataset directories -> diretories are cached
        res = admin_client.get(url)
        assert res.status_code == 200, res.json()
        ts = get_timestamp(timestamp_filters)
        assert ts is not None

        yield  # Execute test actions

        # Request directories again, check if directory cache was updated
        res = admin_client.get(url)
        assert res.status_code == 200, res.json()
        new_ts = get_timestamp(timestamp_filters)
        if should_invalidate:
            assert new_ts > ts
        else:
            assert new_ts == ts

    return fn


def test_directories_caching(check_timestamp):
    assert get_timestamp() is None  # Directories not in cache yet
    with check_timestamp(should_invalidate=False):
        pass  # Repeated gets should not invalidate timestamp


def test_directories_caching_add_file(
    admin_client, dataset_with_files, file_tree, data_urls, check_timestamp, subtests
):
    url = data_urls(dataset_with_files)["dataset"]
    file_id = file_tree["files"]["/dir2/c.txt"].id

    tests = [("add file", True), ("add same file", False)]

    for description, invalidate in tests:
        with subtests.test(f"{description}->{invalidate=}"):
            with check_timestamp(should_invalidate=invalidate):
                res = admin_client.patch(
                    url,
                    {
                        "fileset": {
                            **file_tree["params"],
                            "file_actions": [{"id": file_id}],
                        }
                    },
                    content_type="application/json",
                )
                assert res.status_code == 200
                assert res.data["fileset"]["added_files_count"] == (1 if invalidate else 0)


def test_directories_caching_remove_file(
    admin_client, dataset_with_files, file_tree, data_urls, check_timestamp, subtests
):
    url = data_urls(dataset_with_files)["dataset"]
    file_id = file_tree["files"]["/dir2/a.txt"].id

    tests = [("remove file", True), ("remove same file", False)]
    for description, should_invalidate in tests:
        with subtests.test(f"{description}->{should_invalidate=}"):
            with check_timestamp(should_invalidate=should_invalidate):
                res = admin_client.patch(
                    url,
                    {
                        "fileset": {
                            **file_tree["params"],
                            "file_actions": [{"id": file_id, "action": "remove"}],
                        }
                    },
                    content_type="application/json",
                )
                assert res.status_code == 200
                assert res.data["fileset"]["removed_files_count"] == (
                    1 if should_invalidate else 0
                )


def test_directories_caching_add_file_metadata(
    admin_client,
    dataset_with_files,
    file_tree,
    data_urls,
    check_timestamp,
    subtests,
    use_category_reference_data,
):
    """Updating file metadata should not invalidate cache."""
    url = data_urls(dataset_with_files)["dataset"]
    file_id = file_tree["files"]["/dir2/b.txt"].id  # Existing file
    with check_timestamp(should_invalidate=False):
        res = admin_client.patch(
            url,
            {
                "fileset": {
                    **file_tree["params"],
                    "file_actions": [
                        {
                            "id": file_id,
                            "dataset_metadata": {
                                "title": "hello world",
                                "use_category": {
                                    "url": "http://uri.suomi.fi/codelist/fairdata/use_category/code/documentation"
                                },
                            },
                            "action": "update",
                        }
                    ],
                }
            },
            content_type="application/json",
        )
        assert res.status_code == 200, res.data
        assert res.data["fileset"]["added_files_count"] == 0


def test_directories_caching_delete(admin_client, dataset_with_files, check_timestamp):
    with check_timestamp(should_invalidate=True):
        file_id = dataset_with_files.file_set.files.first().id
        res = admin_client.delete(f"/v3/files/{file_id}")
        assert res.status_code == 204, res.data


def test_directories_caching_delete_many(admin_client, dataset_with_files, check_timestamp):
    with check_timestamp(should_invalidate=True):
        file_id = dataset_with_files.file_set.files.first().id
        res = admin_client.post(
            "/v3/files/delete-many", [{"id": file_id}], content_type="application/json"
        )
        assert res.status_code == 200, res.data


@pytest.mark.parametrize("published", [True, False])
def test_directories_caching_change_storage_files(
    published,
    admin_client,
    dataset_with_files,
    file_tree,
    data_urls,
    check_timestamp,
    subtests,
    file_json,
    other_dataset,
):
    """File modifications in file storage should not affect directory cache for published datasets.

    For draft datasets, published_file_count may change when an included file
    gets published or unpublished but we don't have a separate timestamp for that
    so we use storage modification timestamp which updates also for file addition/deletion.
    """
    invalidate = True
    if published:
        dataset_with_files.publish()
        invalidate = False

    with subtests.test(f"add file to storage, {invalidate=}"):
        with check_timestamp(should_invalidate=invalidate):
            res = admin_client.post("/v3/files", file_json, content_type="application/json")
            assert res.status_code == 201, res.data

    with subtests.test(f"delete unrelated file from storage, {invalidate=}"):
        with check_timestamp(should_invalidate=invalidate):
            file_id = file_tree["files"]["/dir2/c.txt"].id  # File not in dataset
            res = admin_client.delete(f"/v3/files/{file_id}")
            assert res.status_code == 204, res.data

    with subtests.test(f"publish file, {invalidate=}"):
        with check_timestamp(
            should_invalidate=invalidate,
            timestamp_filters=[Q(params__contains=str(dataset_with_files.id))],
        ):
            other_dataset.publish()


@pytest.mark.parametrize("include_all", [[True], [False]])
def test_directories_caching_change_storage_files_with_include_all_or_no_dataset(
    admin_client,
    dataset_with_files,
    file_tree,
    data_urls,
    check_timestamp,
    subtests,
    file_json,
    other_dataset,
    include_all,
):
    """With include_all, files being created, deleted or published will affect cached totals."""
    assert other_dataset.file_set.storage == dataset_with_files.file_set.storage

    dataset_with_files.cumulative_state = Dataset.CumulativeState.ACTIVE  # allow adding files
    dataset_with_files.save()
    dataset_with_files.publish()
    if include_all:
        params = {
            "dataset": dataset_with_files.id,
            "csc_project": dataset_with_files.file_set.storage.csc_project,
            "storage_service": dataset_with_files.file_set.storage.storage_service,
            "include_all": "true",
        }
    else:
        # Cached results should be the same for "include_all" and without dataset
        params = {
            "csc_project": dataset_with_files.file_set.storage.csc_project,
            "storage_service": dataset_with_files.file_set.storage.storage_service,
        }

    url = f"/v3/directories?{urlencode(params)}"

    with subtests.test("add file to storage"):
        with check_timestamp(should_invalidate=True, url=url):
            res = admin_client.post("/v3/files", file_json, content_type="application/json")
            assert res.status_code == 201, res.data

    with subtests.test("delete unrelated file from storage"):
        with check_timestamp(should_invalidate=True, url=url):
            file_id = file_tree["files"]["/rootfile.txt"].id  # File not in either dataset
            res = admin_client.delete(f"/v3/files/{file_id}")
            assert res.status_code == 204, res.data

    with subtests.test("publish file"):
        with check_timestamp(should_invalidate=True, url=url):
            other_dataset.publish()

    # With include_all it should not matter which files are in the dataset
    with subtests.test("add already published file to cumulative dataset, should not invalidate"):
        with check_timestamp(should_invalidate=False, url=url):
            res = admin_client.patch(
                f"/v3/datasets/{dataset_with_files.id}",
                {
                    "fileset": {
                        **file_tree["params"],
                        "file_actions": [{"pathname": "/dir2/c.txt"}],
                    }
                },
                content_type="application/json",
            )
            assert res.status_code == 200, res.data
            assert res.data["fileset"]["added_files_count"] == 1


def test_directories_caching_change_storage_files_with_exclude_dataset(
    admin_client,
    dataset_with_files,
    file_tree,
    data_urls,
    check_timestamp,
    subtests,
    file_json,
    other_dataset,
):
    """With exclude_dataset, changes to storage or fileset should invalidate cache."""
    assert other_dataset.file_set.storage == dataset_with_files.file_set.storage

    dataset_with_files.cumulative_state = Dataset.CumulativeState.ACTIVE  # allow adding files
    dataset_with_files.save()
    dataset_with_files.publish()
    params = {
        "dataset": dataset_with_files.id,
        "csc_project": dataset_with_files.file_set.storage.csc_project,
        "storage_service": dataset_with_files.file_set.storage.storage_service,
        "exclude_dataset": "true",
    }
    url = f"/v3/directories?{urlencode(params)}"

    with subtests.test("add file to storage"):
        with check_timestamp(should_invalidate=True, url=url):
            res = admin_client.post("/v3/files", file_json, content_type="application/json")
            assert res.status_code == 201, res.data

    with subtests.test("delete unrelated file from storage"):
        with check_timestamp(should_invalidate=True, url=url):
            file_id = file_tree["files"]["/rootfile.txt"].id  # File not in either dataset
            res = admin_client.delete(f"/v3/files/{file_id}")
            assert res.status_code == 204, res.data

    with subtests.test("publish file"):
        with check_timestamp(should_invalidate=True, url=url):
            other_dataset.publish()

    with subtests.test("add already published file to cumulative dataset"):
        with check_timestamp(should_invalidate=True, url=url):
            res = admin_client.patch(
                f"/v3/datasets/{dataset_with_files.id}",
                {
                    "fileset": {
                        **file_tree["params"],
                        "file_actions": [{"pathname": "/dir2/c.txt"}],
                    }
                },
                content_type="application/json",
            )
            assert res.status_code == 200, res.data
            assert res.data["fileset"]["added_files_count"] == 1


def test_directories_caching_params(admin_client, dataset_with_files, subtests):
    """Test that correct cache params key is used for queries."""
    storage = dataset_with_files.file_set.storage
    csc_project = storage.csc_project
    storage_service = storage.storage_service
    common_params = {
        "csc_project": csc_project,
        "storage_service": storage_service,
    }

    tests = [
        {
            "description": "dataset",
            "params": {
                "dataset": dataset_with_files.id,
            },
            "expected_cache_params": f"storage={storage.id}&dataset={dataset_with_files.id}",
        },
        {
            "description": "exclude_dataset",
            "params": {
                "dataset": dataset_with_files.id,
                "exclude_dataset": "true",
            },
            "expected_cache_params": (
                f"storage={storage.id}&exclude_dataset=True&dataset={dataset_with_files.id}"
            ),
        },
        {
            "description": "include_all",
            "params": {
                "dataset": dataset_with_files.id,
                "include_all": "true",
            },
            "expected_cache_params": f"storage={storage.id}",
        },
        {
            "description": "project",
            "params": {},
            "expected_cache_params": f"storage={storage.id}",
        },
    ]
    for test in tests:
        url = f"/v3/directories?{urlencode(common_params | test['params'])}"

        with subtests.test(test["description"]):
            assert admin_client.get(url).status_code == 200
            cache_params = list(
                DirectoryCacheEntry.objects.order_by().values_list("params", flat=True).distinct()
            )
            assert cache_params == [test["expected_cache_params"]]
            DirectoryCacheEntry.objects.all().delete()
