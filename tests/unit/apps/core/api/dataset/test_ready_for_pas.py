import pytest
from django.utils.timezone import now

from apps.core.models.catalog_record.dataset import Dataset
from apps.files.factories import FileFactory, FileStorageFactory

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


def test_set_ready_for_pas(user_client, dataset_a_json, data_catalog, reference_data):
    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data

    id_ = resp.data["id"]
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas",
        {
            "draft_for_pas": True,
            "approve": True,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data
    assert resp.data["ready_for_pas"]["draft_for_pas"] is not None
    assert resp.data["ready_for_pas"]["approved"] is not None
    assert resp.data["ready_for_pas"]["approver"] == "test_user"

    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas",
        {
            "approve": False,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.data["ready_for_pas"]["draft_for_pas"] is not None
    assert resp.data["ready_for_pas"].get("approved") is None
    assert resp.data["ready_for_pas"].get("approver") is None

    # Not PAS draft, not ready for PAS -> clear ready_for_pas field
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas",
        {
            "draft_for_pas": False,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.data.get("ready_for_pas") == {}


def test_ready_for_pas_validate_published(
    user_client, dataset_a_json, data_catalog, reference_data
):
    actors = dataset_a_json.pop("actors")
    dataset_a_json["state"] = "draft"

    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data

    id_ = resp.data["id"]
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 400, resp.data
    data = resp.json()
    assert data["ready_for_pas"]["approved"] == "Dataset needs to be ready for publication."
    assert data["actors"] == [
        "An actor with creator role is required.",
        "Exactly one actor with publisher role is required.",
    ]

    resp = user_client.patch(
        f"/v3/datasets/{id_}",
        {"actors": actors},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data

    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 200, resp.data


def test_ready_for_pas_validate_files(
    user, user_client, dataset_a_json, data_catalog, reference_data
):
    user.csc_projects = ["proj"]
    user.save()
    dataset_a_json["state"] = "draft"

    storage = FileStorageFactory(storage_service="ida", csc_project="proj")
    file1 = FileFactory(storage=storage, pathname="/data.csv")
    file2 = FileFactory(storage=storage, pathname="/readme.pdf")
    file3 = FileFactory(storage=storage, pathname="/more.pdf")
    dataset_a_json["fileset"] = {
        "storage_service": "ida",
        "csc_project": "proj",
        "file_actions": [{"id": file1.id}, {"id": file2.id}, {"id": file3.id}],
    }

    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data

    id_ = resp.data["id"]
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 400, resp.data
    data = resp.json()
    assert data == {
        "fileset": {
            "files": [
                {
                    "error": "Missing dataset_metadata.use_category",
                    "files": ["/data.csv", "/more.pdf", "/readme.pdf"],
                    "code": "missing_use_category",
                },
                {
                    "error": "Missing characteristics.file_format_version",
                    "files": ["/data.csv", "/more.pdf", "/readme.pdf"],
                    "code": "missing_file_format_version",
                },
            ]
        }
    }

    # Add use_category values to files
    resp = user_client.patch(
        f"/v3/datasets/{id_}",
        {
            "fileset": {
                "storage_service": "ida",
                "csc_project": "proj",
                "file_actions": [
                    {
                        "id": file1.id,
                        "dataset_metadata": {
                            "use_category": {
                                "url": "http://uri.suomi.fi/codelist/fairdata/use_category/code/outcome"
                            }
                        },
                    },
                    {
                        "id": file2.id,
                        "dataset_metadata": {
                            "use_category": {
                                "url": "http://uri.suomi.fi/codelist/fairdata/use_category/code/documentation"
                            }
                        },
                    },
                    {
                        "id": file3.id,
                        "dataset_metadata": {
                            "use_category": {
                                "url": "http://uri.suomi.fi/codelist/fairdata/use_category/code/documentation"
                            }
                        },
                    },
                ],
            }
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data

    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 400, resp.data
    data = resp.json()
    assert data == {
        "fileset": {
            "files": [
                {
                    "error": "Missing characteristics.file_format_version",
                    "files": ["/data.csv", "/more.pdf", "/readme.pdf"],
                    "code": "missing_file_format_version",
                },
            ]
        }
    }

    # Add file_format_version to files
    resp = user_client.put(
        f"/v3/files/{file1.id}/characteristics",
        {
            "file_format_version": {
                "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/text_csv"
            }
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.data
    resp = user_client.put(
        f"/v3/files/{file2.id}/characteristics",
        {
            "file_format_version": {
                "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
            }
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.data
    resp = user_client.put(
        f"/v3/files/{file3.id}/characteristics",
        {
            "file_format_version": {
                "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/application_pdf_1.2"
            }
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.data

    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 400, resp.data
    data = resp.json()
    assert data == {
        "fileset": {
            "files": [
                {
                    "code": "missing_csv_fields",
                    "error": "CSV file characteristics missing encoding or one or more csv fields",
                    "files": ["/data.csv"],
                }
            ]
        }
    }

    # Add missing csv fields to csv file
    resp = user_client.put(
        f"/v3/files/{file1.id}/characteristics",
        {
            "file_format_version": {
                "url": "http://uri.suomi.fi/codelist/fairdata/file_format_version/code/text_csv",
            },
            "encoding": "UTF-8",
            "csv_has_header": True,
            "csv_quoting_char": '"',
            "csv_delimiter": ",",
            "csv_record_separator": "LF",
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas", {"approve": True}, content_type="application/json"
    )
    assert resp.status_code == 200, resp.data


def test_filter_by_eligible_for_pas(
    user_client, pas_client, dataset_a_json, data_catalog, reference_data
):
    dataset_a_json["state"] = "draft"
    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data
    id_ = resp.data["id"]

    # Dataset not yet eligible for PAS
    resp = pas_client.get("/v3/datasets?eligible_for_pas=true")
    assert resp.status_code == 200
    assert resp.data["count"] == 0

    resp = pas_client.get("/v3/datasets?eligible_for_pas=false")
    assert resp.status_code == 200
    assert resp.data["count"] == 1

    # User enables ready_for_pas -> dataset should be eligible for pas
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas",
        {"approve": True},
        content_type="application/json",
    )
    assert resp.status_code == 200

    # PAS service user needs to be member of datacatalog.dataset_groups_admin
    # for drafts to be visible
    resp = pas_client.get("/v3/datasets?eligible_for_pas=true")
    assert resp.status_code == 200
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == id_

    resp = pas_client.get("/v3/datasets?eligible_for_pas=false")
    assert resp.status_code == 200
    assert resp.data["count"] == 0

    dataset_a_json["ready_for_pas"] = {
        "approver": "test_user",
        "approved": now().isoformat(),
    }
    assert resp.status_code == 200
    assert resp.data["count"] == 0


def test_copy_ready_for_pas(user_client, dataset_a_json, data_catalog, reference_data):
    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data

    id_ = resp.data["id"]
    resp = user_client.post(
        f"/v3/datasets/{id_}/set-ready-for-pas",
        {
            "draft_for_pas": True,
            "approve": True,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data

    dataset = Dataset.objects.get(id=id_)
    copy = dataset.create_new_draft()

    dataset.refresh_from_db()
    assert dataset.ready_for_pas
    assert copy.ready_for_pas
    assert dataset.ready_for_pas != copy.ready_for_pas


def test_check_ready_for_pas(user_client, dataset_a_json, data_catalog, reference_data):
    actors = dataset_a_json.pop("actors")
    dataset_a_json["state"] = "draft"

    resp = user_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201, resp.data

    id_ = resp.data["id"]
    resp = user_client.get(
        f"/v3/datasets/{id_}/check-ready-for-pas",
        content_type="application/json",
    )
    assert resp.status_code == 400, resp.data
    data = resp.json()
    assert data["ready_for_pas"]["approved"] == "Dataset needs to be ready for publication."
    assert data["actors"] == [
        "An actor with creator role is required.",
        "Exactly one actor with publisher role is required.",
    ]

    resp = user_client.patch(
        f"/v3/datasets/{id_}",
        {"actors": actors},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data

    resp = user_client.get(
        f"/v3/datasets/{id_}/check-ready-for-pas",
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.data
