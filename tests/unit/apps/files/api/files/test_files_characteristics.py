import pytest
from rest_framework.reverse import reverse
from tests.utils import assert_nested_subdict

from apps.core import factories
from apps.files.models import File
from apps.files.models.file import FileCharacteristics

pytestmark = [pytest.mark.django_db, pytest.mark.file]


@pytest.fixture
def characteristics_detail_json():
    return {
        "file_format_version": {
            "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/text_csv"
        },
        "encoding": "UTF-8",
        "csv_has_header": False,
        "csv_quoting_char": '"',
        "csv_delimiter": ",",
        "csv_record_separator": "LF",
    }


@pytest.fixture
def characteristics_json(characteristics_detail_json):
    return {
        "characteristics": characteristics_detail_json,
        "characteristics_extension": {"some_stuff_here": "value"},
    }


def assert_csv_characteristics(characteristics: FileCharacteristics, encoding="UTF-8"):
    assert characteristics.encoding == encoding
    assert characteristics.csv_quoting_char == '"'
    assert characteristics.csv_delimiter == ","
    assert characteristics.csv_record_separator == "LF"
    assert (
        characteristics.file_format_version.url
        == "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/text_csv"
    )


def assert_pdf_characteristics(characteristics: FileCharacteristics):
    assert characteristics.encoding is None
    assert characteristics.csv_quoting_char is None
    assert characteristics.csv_delimiter is None
    assert characteristics.csv_record_separator is None
    assert (
        characteristics.file_format_version.url
        == "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
    )


def test_files_create_file_with_characteristics(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Create file with characteristics."""
    file_json = {**ida_file_json, **characteristics_json}

    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201
    assert_nested_subdict(file_json, res.json())
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}


def test_files_update_file_with_characteristics(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Update characteristics of existing file."""
    res = ida_client.post(reverse("file-list"), ida_file_json, content_type="application/json")
    assert res.status_code == 201

    # Add characteristics to existing file
    file_id = res.json()["id"]
    file_json = {"id": file_id, **characteristics_json}
    res = ida_client.patch(
        reverse("file-detail", kwargs={"pk": file_id}), file_json, content_type="application/json"
    )
    assert res.status_code == 200
    assert_nested_subdict(file_json, res.json())
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Update characteristics
    file_json["characteristics"] = {
        "file_format_version": {
            "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
        }
    }
    res = ida_client.patch(
        reverse("file-detail", kwargs={"pk": file_id}), file_json, content_type="application/json"
    )
    assert res.status_code == 200
    assert_nested_subdict(file_json, res.json())
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_pdf_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Remove characteristics
    file_json = {"id": file_id, "characteristics": None}
    res = ida_client.patch(
        reverse("file-detail", kwargs={"pk": file_id}), file_json, content_type="application/json"
    )
    assert res.status_code == 200
    assert "characteristics" not in res.json()
    assert FileCharacteristics.objects.count() == 0  # Orphaned characteristics object is deleted


def test_files_insert_many_characteristics(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Create file with characteristics using bulk API."""
    file_json = {**ida_file_json, **characteristics_json}

    res = ida_client.post(reverse("file-post-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"object": file_json, "action": "insert"},
        ],
        res.json()["success"],
    )
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}


def test_files_update_many_characteristics(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Update characteristics of existing file using bulk API."""
    res = ida_client.post(
        reverse("file-post-many"), [ida_file_json], content_type="application/json"
    )

    # Add characteristics to existing file
    file_id = res.json()["success"][0]["object"]["id"]
    file_json = {"id": file_id, **characteristics_json}
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"object": file_json, "action": "update"},
        ],
        res.json()["success"],
    )
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Update characteristics
    file_json["characteristics"] = {
        "file_format_version": {
            "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
        }
    }
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"object": file_json, "action": "update"},
        ],
        res.json()["success"],
    )
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_pdf_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Remove characteristics
    file_json = {"id": file_id, "characteristics": None}
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert "characteristics" not in res.json()["success"][0]["object"]
    assert FileCharacteristics.objects.count() == 0  # Orphaned characteristics object is deleted


def test_files_update_many_characteristics(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Update characteristics of existing file using bulk API."""
    res = ida_client.post(
        reverse("file-post-many"), [ida_file_json], content_type="application/json"
    )

    # Add characteristics to existing file
    file_id = res.json()["success"][0]["object"]["id"]
    file_json = {"id": file_id, **characteristics_json}
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"object": file_json, "action": "update"},
        ],
        res.json()["success"],
    )
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Update characteristics
    file_json["characteristics"] = {
        "file_format_version": {
            "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
        }
    }
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict(
        [
            {"object": file_json, "action": "update"},
        ],
        res.json()["success"],
    )
    assert FileCharacteristics.objects.count() == 1
    file = File.objects.first()
    assert_pdf_characteristics(file.characteristics)
    assert file.characteristics_extension == {"some_stuff_here": "value"}

    # Remove characteristics
    file_json = {"id": file_id, "characteristics": None}
    res = ida_client.post(reverse("file-patch-many"), [file_json], content_type="application/json")
    assert res.status_code == 200
    assert "characteristics" not in res.json()["success"][0]["object"]
    assert FileCharacteristics.objects.count() == 0  # Orphaned characteristics object is deleted


def test_files_file_characteristics_create(
    ida_client, ida_file_json, file_format_reference_data, characteristics_detail_json
):
    """Add characteristics to existing file using characteristic endpoint."""
    res = ida_client.post(reverse("file-list"), ida_file_json, content_type="application/json")
    assert res.status_code == 201

    # Add characteristics to existing file
    file_id = res.json()["id"]
    res = ida_client.put(
        reverse("file-characteristics-detail", kwargs={"pk": file_id}),
        characteristics_detail_json,
        content_type="application/json",
    )
    assert res.status_code == 201
    assert_nested_subdict(characteristics_detail_json, res.json())
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics)
    assert FileCharacteristics.objects.count() == 1


def test_files_file_characteristics_patch(
    ida_client,
    ida_file_json,
    file_format_reference_data,
    characteristics_json,
    characteristics_detail_json,
):
    """Update existing characteristics using characteristic endpoint."""
    file_json = {**ida_file_json, **characteristics_json}
    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201

    # Patch characteristics
    file_id = res.json()["id"]
    res = ida_client.patch(
        reverse("file-characteristics-detail", kwargs={"pk": file_id}),
        {"encoding": "UTF-16"},
        content_type="application/json",
    )
    assert res.status_code == 200
    assert_nested_subdict({**characteristics_detail_json, "encoding": "UTF-16"}, res.json())
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics, encoding="UTF-16")
    assert FileCharacteristics.objects.count() == 1


def test_files_file_characteristics_patch_error(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Patch using invalid encoding value."""
    file_json = {**ida_file_json, **characteristics_json}
    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201

    # Patch characteristics
    file_id = res.json()["id"]
    res = ida_client.patch(
        reverse("file-characteristics-detail", kwargs={"pk": file_id}),
        {"encoding": "UTF-1337"},
        content_type="application/json",
    )
    assert res.status_code == 400
    assert "not a valid choice" in res.json()["encoding"][0]
    assert FileCharacteristics.objects.count() == 1


@pytest.mark.usefixtures("file_format_reference_data")
@pytest.mark.parametrize(
    "post_content,patch_content,expected_error",
    [
        # Attempting to use an unsupported encoding fails
        ({}, {"encoding": "UTF-17"}, '"UTF-17" is not a valid choice.'),
        # Removing file format version and leaving encoding in-place is not
        # allowed
        (
            {},
            {"file_format_version": None},
            "'file_format_version' must be set when an encoding is provided",
        ),
        # Changing file format version to a different file format version
        # which does not support the encoding is not allowed
        (
            {},
            {
                "file_format_version": {
                    "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
                }
            },
            "Encoding not supported by the file format",
        ),
        # Removing both encoding and file format allowed
        ({}, {"file_format_version": None, "encoding": None}, None),
        # Adding both file format and valid encoding to a file at the same
        # time works
        (
            {"file_format_version": None, "encoding": None},
            {
                "file_format_version": {
                    "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/text_csv"
                },
                "encoding": "UTF-16",
            },
            None,
        ),
    ],
)
def test_files_file_characteristics_allowed_encodings(
    ida_client, ida_file_json, characteristics_json, post_content, patch_content, expected_error
):
    """
    Update the encoding and/or file format version for a file and ensure
    that correct errors are produced, or that the request succeeds if allowed
    """
    initial_data = {**ida_file_json, **characteristics_json}
    initial_data["characteristics"].update(post_content)
    res = ida_client.post(reverse("file-list"), initial_data, content_type="application/json")

    file_id = res.json()["id"]
    assert res.status_code == 201

    res = ida_client.patch(
        reverse("file-characteristics-detail", kwargs={"pk": file_id}),
        patch_content,
        query_params={"include_nulls": True},
        content_type="application/json",
    )

    if expected_error:
        # Request should fail, check that the correct error was found
        assert res.status_code == 400

        assert any(error for error in res.json()["encoding"] if expected_error in error)
    else:
        # Request should succeed
        assert res.status_code == 200

        assert_nested_subdict({**post_content, **patch_content}, res.json())


def test_files_file_characteristics_delete(
    ida_client, ida_file_json, file_format_reference_data, characteristics_json
):
    """Update existing characteristics using characteristic endpoint."""
    file_json = {**ida_file_json, **characteristics_json}
    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201
    assert FileCharacteristics.objects.count() == 1

    # Remove characteristics
    file_id = res.json()["id"]
    res = ida_client.delete(reverse("file-characteristics-detail", kwargs={"pk": file_id}))
    assert res.status_code == 204
    assert FileCharacteristics.objects.count() == 0


def test_files_file_characteristics_permissions_project_member(
    user_client,
    ida_client,
    ida_file_json,
    file_format_reference_data,
    characteristics_json,
    characteristics_detail_json,
):
    """Update existing characteristics using characteristic endpoint as csc_project member."""
    file_json = {**ida_file_json, **characteristics_json}
    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201

    # Patch characteristics should fail without permission to dataset or project
    file_id = res.json()["id"]
    url = reverse("file-characteristics-detail", kwargs={"pk": file_id})
    res = user_client.patch(url, {"encoding": "UTF-16"}, content_type="application/json")
    assert res.status_code == 404

    # Add user to csc_project, patch should now work
    user = user_client._user
    user.csc_projects = [file_json["csc_project"]]
    user.save()

    res = user_client.patch(url, {"encoding": "UTF-16"}, content_type="application/json")
    assert res.status_code == 200
    assert_nested_subdict({**characteristics_detail_json, "encoding": "UTF-16"}, res.json())
    file = File.objects.first()
    assert_csv_characteristics(file.characteristics, encoding="UTF-16")
    assert FileCharacteristics.objects.count() == 1


def test_files_file_characteristics_permissions_shared_dataset(
    user_client,
    ida_client,
    ida_file_json,
    file_format_reference_data,
    characteristics_json,
    characteristics_detail_json,
):
    """Update existing characteristics using characteristic endpoint as a dataset editor."""
    file_json = {**ida_file_json, **characteristics_json}
    res = ida_client.post(reverse("file-list"), file_json, content_type="application/json")
    assert res.status_code == 201

    # Patch characteristics should fail without permission to dataset or project
    file_id = res.json()["id"]
    url = reverse("file-characteristics-detail", kwargs={"pk": file_id})
    res = user_client.patch(url, {"encoding": "UTF-16"}, content_type="application/json")
    assert res.status_code == 404

    # Create dataset that contains file
    data_catalog = factories.DataCatalogFactory()
    data_catalog.dataset_groups_update.set([user_client._user.groups.first()])

    dataset = factories.DatasetFactory(data_catalog=data_catalog)
    dataset.permissions.editors.add(user_client._user)
    file = File.objects.first()
    factories.FileSetFactory(dataset=dataset, storage=file.storage, files=[file])

    # Patch should still fail unless dataset is explicitly set in the query string
    res = user_client.patch(url, {"encoding": "UTF-16"}, content_type="application/json")
    assert res.status_code == 404

    res = user_client.patch(
        f"{url}?dataset={dataset.id}", {"encoding": "UTF-16"}, content_type="application/json"
    )
    assert res.status_code == 200
    assert_nested_subdict({**characteristics_detail_json, "encoding": "UTF-16"}, res.json())
    file.refresh_from_db()
    assert_csv_characteristics(file.characteristics, encoding="UTF-16")
    assert FileCharacteristics.objects.count() == 1


@pytest.mark.parametrize(
    "client,should_work", [("admin_client", True), ("pas_client", True), ("ida_client", False)]
)
def test_add_files_characteristics_update_pas_process_running(
    request,
    client,
    admin_client,
    should_work,
    ida_file_json,
    file_format_reference_data,
    characteristics_detail_json,
):
    """Test that updating characteristics is prevented when pas_process_running is enabled."""
    client = request.getfixturevalue(client)  # Select client fixture based on parameter
    ida_file_json["pas_process_running"] = True
    res = admin_client.post("/v3/files", ida_file_json, content_type="application/json")
    assert res.status_code == 201

    # Add characteristics to existing file
    file_id = res.json()["id"]
    characteristics_url = reverse("file-characteristics-detail", kwargs={"pk": file_id})
    res = client.put(
        characteristics_url, characteristics_detail_json, content_type="application/json"
    )
    if should_work:
        assert res.status_code == 201
    else:
        assert res.status_code == 423
        assert "Only PAS service is allowed to modify the file" in res.json()["detail"]

    # Request should be successful after lock is removed
    file_url = reverse("file-detail", kwargs={"pk": file_id})
    res = admin_client.patch(
        file_url, {"pas_process_running": False}, content_type="application/json"
    )
    assert res.status_code == 200
    res = client.put(
        characteristics_url, characteristics_detail_json, content_type="application/json"
    )
    if should_work:
        assert res.status_code == 200
    else:
        assert res.status_code == 201


def test_characteristics_invalid_file_pk(client):
    resp = client.get("/v3/files/notauuid/characteristics")
    assert resp.status_code == 400
    assert "Must be a valid UUID" in str(resp.data)
