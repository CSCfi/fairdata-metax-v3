from itertools import batched
from urllib.parse import urlencode

import pytest

from apps.core import factories
from apps.files import factories as filefactories
from apps.users.models import MetaxUser
from apps.core.models import AccessType

pytestmark = [pytest.mark.django_db, pytest.mark.file]


@pytest.fixture
def project_user(file_tree_a):
    user, created = MetaxUser.objects.get_or_create(
        username="test_project_user",
        first_name="Project User",
        last_name="Testaaja",
        is_hidden=False,
        csc_projects=[file_tree_a["storage"].csc_project],
    )
    return user


@pytest.fixture
def project_client(client, project_user):
    client.force_login(project_user)
    return client


@pytest.fixture
def dataset(file_tree_a, access_type_reference_data):
    dataset = factories.DatasetFactory(
        persistent_identifier="somepid",
        access_rights__access_type=AccessType.objects.get(
            url="http://uri.suomi.fi/codelist/fairdata/access_type/code/open"
        ),
    )
    dataset.access_rights.restriction_grounds.clear()
    dataset.actors.add(factories.DatasetActorFactory(roles=["creator", "publisher"]))
    factories.FileSetFactory(
        dataset=dataset,
        storage=file_tree_a["storage"],
        files=[
            file_tree_a["files"]["/dir/a.txt"],
            file_tree_a["files"]["/dir/b.txt"],
            file_tree_a["files"]["/dir/c.txt"],
        ],
    )
    return dataset


def test_files_get(admin_client, file_tree_a, file_tree_b):
    res = admin_client.get(
        "/v3/files",
        file_tree_a["params"],  # only files from file_tree_a
        content_type="application/json",
    )
    assert res.data["count"] == 16


def test_files_get_all(admin_client, file_tree_a, file_tree_b):
    res = admin_client.get(
        "/v3/files",  # files from both projects
        content_type="application/json",
    )
    assert res.data["count"] == 19


def test_files_get_anonymous(client, file_tree_a):
    """Anonymous user should get a permission error without specifying dataset."""
    res = client.get("/v3/files")
    assert res.status_code == 403


def test_files_get_project_user(project_client, file_tree_b):
    """Project user should get all files from the project."""
    filefactories.create_project_with_files(
        file_paths=[
            "/filefromanotherproject.txt",
        ]
    )
    res = project_client.get(
        "/v3/files",
        content_type="application/json",
    )
    assert res.data["count"] == 16


def test_files_get_no_dataset(admin_client, file_tree_a):
    res = admin_client.get(
        "/v3/files",
        file_tree_a["params"],
        content_type="application/json",
    )
    # no dataset parameter, dataset_metadata should not be included
    assert "dataset_metadata" not in res.data["results"][0]


def test_files_get_dataset_files_dataset_not_found(admin_client, dataset):
    res = admin_client.get(
        "/v3/files",
        {"dataset": "00000000-0000-0000-0000-000000001234"},
        content_type="application/json",
    )
    assert res.data["results"] == []


def test_files_get_dataset_files(admin_client, dataset):
    res = admin_client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert [f["pathname"] for f in res.json()["results"]] == [
        "/dir/a.txt",
        "/dir/b.txt",
        "/dir/c.txt",
    ]


def test_files_get_dataset_files_anonymous_nonpublic(client, dataset):
    res = client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert res.status_code == 404


def test_files_get_dataset_files_anonymous_published(client, dataset):
    dataset.publish()
    res = client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert res.data["count"] == 3


def test_files_get_dataset_files_non_owner_nonpublic(user_client, dataset):
    res = user_client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert res.status_code == 404, res.json()


def test_files_get_dataset_files_non_owner_published(user_client, dataset):
    dataset.publish()
    res = user_client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert res.data["count"] == 3


def test_files_get_dataset_files_dataset_owner(user_client, user, dataset):
    data_catalog = factories.DataCatalogFactory()
    data_catalog.dataset_groups_update.set([user.groups.first()])
    dataset.data_catalog = data_catalog
    dataset.save()
    dataset.metadata_owner.user = user
    dataset.metadata_owner.save(allow_change=True)
    res = user_client.get(
        "/v3/files",
        {"dataset": dataset.id},
        content_type="application/json",
    )
    assert res.data["count"] == 3


def test_files_get_dataset_files_empty(admin_client, dataset):
    res = admin_client.get(
        "/v3/files",
        {"dataset": dataset.id, "csc_project": "pröject_does_not_exist"},
        content_type="application/json",
    )
    assert res.data["results"] == []


def test_files_get_multiple_storage_projects(admin_client, file_tree_a, file_tree_b):
    res = admin_client.get(
        "/v3/files",
        file_tree_a["params"],
        content_type="application/json",
    )
    assert res.json()["count"] == 16

    res = admin_client.get(
        "/v3/files",
        file_tree_b["params"],
        content_type="application/json",
    )
    assert res.json()["count"] == 3

    res = admin_client.get(
        "/v3/files",
        content_type="application/json",
    )
    assert res.json()["count"] == 19


def test_files_list_include_removed(admin_client, file_tree_a):
    file_tree_a["files"]["/dir/c.txt"].delete(soft=True)
    storage_identifier = file_tree_a["files"]["/dir/c.txt"].storage_identifier
    params = {
        **file_tree_a["params"],
        "pagination": False,
        "include_removed": False,
    }
    res = admin_client.get(
        f"/v3/files",
        {**params, "storage_identifier": storage_identifier},
        content_type="application/json",
    )
    assert [f["pathname"] for f in res.json()] == []

    # also non-removed files should be included
    res = admin_client.get(
        f"/v3/files",
        {**params, "storage_identifier": storage_identifier, "include_removed": True},
        content_type="application/json",
    )
    assert [f["pathname"] for f in res.json()] == [
        "/dir/c.txt",
    ]

    # also non-removed files should be included
    res = admin_client.get(
        f"/v3/files",
        {**params, "pathname__startswith": "/dir/", "include_removed": True},
        content_type="application/json",
    )
    assert len(res.json()) == 15


def test_files_retrieve_include_removed(admin_client, file_tree_a):
    file_tree_a["files"]["/dir/c.txt"].delete(soft=True)
    file_id = file_tree_a["files"]["/dir/c.txt"].id
    res = admin_client.get(
        f"/v3/files/{file_id}",
        {"include_removed": False},
        content_type="application/json",
    )
    assert res.status_code == 404

    res = admin_client.get(
        f"/v3/files/{file_id}",
        {"include_removed": True},
        content_type="application/json",
    )
    assert res.status_code == 200
    assert res.json()["pathname"] == "/dir/c.txt"

    # also non-removed files should be included
    file_b_id = file_tree_a["files"]["/dir/b.txt"].id
    res = admin_client.get(
        f"/v3/files/{file_b_id}",
        {"include_removed": True},
        content_type="application/json",
    )
    assert res.status_code == 200
    assert res.json()["pathname"] == "/dir/b.txt"


def test_files_list_invalid_storage_service(admin_client, file_tree_a):
    res = admin_client.get(
        f"/v3/files?storage_service=doesnotexist",
        content_type="application/json",
    )
    assert res.status_code == 400
    assert "'doesnotexist' is not a valid choice. Valid choices are" in str(
        res.data["storage_service"]
    )


def test_files_list_fields(admin_client, file_tree_a):
    params = {
        **file_tree_a["params"],
        "pagination": False,
        "fields": "id,pathname,storage_service,csc_project",
    }
    res = admin_client.get("/v3/files", params, content_type="application/json")
    assert res.status_code == 200
    fields = sorted(res.data[0].keys())
    assert fields == ["csc_project", "id", "pathname", "storage_service"]


def test_files_list_fields_invalid(admin_client, file_tree_a):
    params = {
        **file_tree_a["params"],
        "pagination": False,
        "fields": "id,höpö,csc_project",
    }
    res = admin_client.get("/v3/files", params, content_type="application/json")
    assert res.status_code == 400
    assert res.json()["fields"] == {"1": ['"höpö" is not a valid choice.']}


def test_files_get(admin_client, file_tree_a):
    res = admin_client.get(
        "/v3/files",
        file_tree_a["params"],
        content_type="application/json",
    )
    assert res.data["count"] == 16


def test_files_filter_name(admin_client, file_tree_a):
    """Test filtering files by name and path."""
    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "pathname": "/dir/sub1/file1.csv"},
        content_type="application/json",
    )
    assert res.data["count"] == 1  # exact match

    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "pathname": "/dir/sub1/file"},
        content_type="application/json",
    )
    assert res.data["count"] == 0  # pathname requires exact match

    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "pathname__startswith": "/dir/sub1/"},
        content_type="application/json",
    )
    assert res.data["count"] == 3  # match by directory

    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "pathname__startswith": "/dir/sub1/file"},
        content_type="application/json",
    )
    assert res.data["count"] == 3  # match by directory + partial filename

    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "filename": "file.csv"},
        content_type="application/json",
    )
    assert res.data["count"] == 4  # exact match by filename

    res = admin_client.get(
        "/v3/files",
        {**file_tree_a["params"], "filename": "file"},
        content_type="application/json",
    )
    assert res.data["count"] == 0  # filename requires exact match


def test_files_invalid_dataset_id(client):
    res = client.get("/v3/files?dataset=123")
    assert res.status_code == 400


@pytest.mark.parametrize(
    "ordering,descending",
    [("record_created", False), ("-record_created", True)],
)
def test_files_cursor_pagination(admin_client, file_tree_a, ordering, descending):
    """Test filtering files by name and path."""
    storage_service = file_tree_a["params"]["storage_service"]
    csc_project = file_tree_a["params"]["csc_project"]
    params = {
        "storage_service": storage_service,
        "csc_project": csc_project,
        "fields": "id,pathname",
        "limit": 5,
        "pagination_type": "cursor",
        "ordering": ordering,
    }
    url = f"/v3/files?{urlencode(params)}"
    expected = [
        "/dir/sub1/file1.csv",
        "/dir/sub1/file2.csv",
        "/dir/sub1/file3.csv",
        "/dir/sub2/file.csv",
        "/dir/sub3/file.csv",
        "/dir/sub4/file.csv",
        "/dir/sub5/file1.csv",
        "/dir/sub5/file2.csv",
        "/dir/sub6/file.csv",
        "/dir/a.txt",
        "/dir/b.txt",
        "/dir/c.txt",
        "/dir/d.txt",
        "/dir/e.txt",
        "/dir/f.txt",
        "/rootfile.txt",
    ]
    if descending:
        expected = reversed(expected)

    # Expect files to be returned 5 at a time in order of creation (or reverse)
    for expected_batch in batched(expected, 5):
        res = admin_client.get(url, content_type="application/json")
        assert res.status_code == 200
        paths = tuple(f["pathname"] for f in res.data["results"])
        assert paths == expected_batch
        url = res.data.get("next")
    assert url is None


def test_files_cursor_pagination_invalid_ordering(admin_client, file_tree_a):
    storage_service = file_tree_a["params"]["storage_service"]
    csc_project = file_tree_a["params"]["csc_project"]
    params = {
        "storage_service": storage_service,
        "csc_project": csc_project,
        "fields": "id,pathname",
        "limit": 5,
        "pagination_type": "cursor",
        "ordering": "id",
    }
    res = admin_client.get("/v3/files", params, content_type="application/json")
    assert res.status_code == 400
    assert "not allowed for cursor" in res.json()["ordering"]


def test_is_sensitive_hidden_for_nonpas(
    admin_client, pas_client, ida_client, user_client, dataset
):
    """
    Test that 'is_sensitive' field is only visible for the PAS service user
    """
    dataset.publish()

    # Visible for admin and PAS
    for client in [admin_client, pas_client]:
        res = client.get(
            "/v3/files",
            {"dataset": dataset.id},
            content_type="application/json",
        )
        data = res.data
        assert len(data["results"]) == 3
        assert all("is_sensitive" in file for file in data["results"])

    for client in [ida_client, user_client]:
        res = client.get(
            "/v3/files",
            {"dataset": dataset.id},
            content_type="application/json",
        )
        data = res.data
        assert len(data["results"]) == 3
        assert all("is_sensitive" not in file for file in data["results"])


def test_list_files_head(admin_client, dataset):
    res = admin_client.head("/v3/files")
    assert res.status_code == 200
    assert res.text == ""
