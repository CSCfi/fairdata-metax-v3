import pytest

from apps.core import factories
from apps.core.models import SchemaExtensionFieldValue

pytestmark = [pytest.mark.django_db, pytest.mark.dataset]


@pytest.fixture
def schema_extension():
    return factories.SchemaExtensionFactory(
        schema_json={
            "type": "object",
            "properties": {
                "text_field": {"type": "string"},
                "int_field": {"type": "integer"},
            },
            "additionalProperties": False,
        }
    )


def test_create_dataset_with_schema_extension(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Creating a dataset with schema_extension stores the data and creates EAV rows."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 42},
    }

    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")

    assert resp.status_code == 201
    assert resp.data["schema_extension"]["id"] == str(schema_extension.id)
    assert resp.data["schema_extension"]["schema_group"] == schema_extension.schema_group
    assert resp.data["schema_extension"]["fields"] == {"text_field": "hello", "int_field": 42}

    dataset_id = resp.data["id"]
    rows = SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id)
    assert rows.count() == 2
    assert rows.get(field_name="text_field").value_text == "hello"
    assert rows.get(field_name="int_field").value_int == 42


def test_update_dataset_schema_extension(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """PATCHing schema_extension updates the stored data and rebuilds EAV rows."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "original", "int_field": 1},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset_id = resp.data["id"]

    resp = admin_client.patch(
        f"/v3/datasets/{dataset_id}",
        {"schema_extension": {"schema_group": schema_extension.schema_group, "fields": {"text_field": "updated", "int_field": 99}}},
        content_type="application/json",
    )

    assert resp.status_code == 200
    assert resp.data["schema_extension"]["fields"] == {"text_field": "updated", "int_field": 99}

    rows = SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id)
    assert rows.count() == 2
    assert rows.get(field_name="text_field").value_text == "updated"
    assert rows.get(field_name="int_field").value_int == 99


def test_clear_dataset_schema_extension(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """PATCHing schema_extension to null removes it from the dataset and deletes EAV rows."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 42},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset_id = resp.data["id"]

    resp = admin_client.patch(
        f"/v3/datasets/{dataset_id}",
        {"schema_extension": None},
        content_type="application/json",
    )

    assert resp.status_code == 200
    assert "schema_extension" not in resp.data

    assert SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id).count() == 0


def test_merge_draft_syncs_eav_rows(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Publishing a draft with schema_extension rebuilds EAV rows on the published dataset."""
    # Create published dataset without schema_extension
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset_id = resp.data["id"]

    # Create a draft and add schema_extension to it
    resp = admin_client.post(f"/v3/datasets/{dataset_id}/create-draft", content_type="application/json")
    assert resp.status_code == 201
    draft_id = resp.data["id"]

    resp = admin_client.patch(
        f"/v3/datasets/{draft_id}",
        {"schema_extension": {"schema_group": schema_extension.schema_group, "fields": {"text_field": "draft-value", "int_field": 7}}},
        content_type="application/json",
    )
    assert resp.status_code == 200

    # Before publishing: published dataset has no EAV rows, draft has them
    assert SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id).count() == 0
    assert SchemaExtensionFieldValue.objects.filter(dataset_id=draft_id).count() == 2

    # Publish the draft — triggers merge_draft which must sync EAV rows onto the published dataset
    resp = admin_client.post(f"/v3/datasets/{draft_id}/publish", content_type="application/json")
    assert resp.status_code == 200

    rows = SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id)
    assert rows.count() == 2
    assert rows.get(field_name="text_field").value_text == "draft-value"
    assert rows.get(field_name="int_field").value_int == 7
    assert SchemaExtensionFieldValue.objects.filter(dataset_id=draft_id).count() == 0


def test_create_copy_syncs_eav_rows(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Creating a new version copies EAV rows; updating the copy rebuilds only its own rows."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "original", "int_field": 5},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset_id = resp.data["id"]

    resp = admin_client.post(f"/v3/datasets/{dataset_id}/new-version", content_type="application/json")
    assert resp.status_code == 201
    copy_id = resp.data["id"]

    # Copy initially has the same EAV rows as the original
    assert SchemaExtensionFieldValue.objects.filter(dataset_id=copy_id).count() == 2

    # Update the copy with new values
    resp = admin_client.patch(
        f"/v3/datasets/{copy_id}",
        {"schema_extension": {"schema_group": schema_extension.schema_group, "fields": {"text_field": "updated", "int_field": 99}}},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.data["schema_extension"]["fields"] == {"text_field": "updated", "int_field": 99}

    # Copy has updated EAV rows
    copy_rows = SchemaExtensionFieldValue.objects.filter(dataset_id=copy_id)
    assert copy_rows.count() == 2
    assert copy_rows.get(field_name="text_field").value_text == "updated"
    assert copy_rows.get(field_name="int_field").value_int == 99

    # Original rows are unchanged
    original_rows = SchemaExtensionFieldValue.objects.filter(dataset_id=dataset_id)
    assert original_rows.count() == 2
    assert original_rows.get(field_name="text_field").value_text == "original"
    assert original_rows.get(field_name="int_field").value_int == 5


def test_schema_extension_read_then_patch_roundtrip(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Using the GET response as a PATCH body should not fail (read-only fields are ignored)."""
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 42},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 201
    dataset_id = resp.data["id"]

    # Read the dataset — response includes id and version alongside schema_group and fields
    resp = admin_client.get(f"/v3/datasets/{dataset_id}", content_type="application/json")
    assert resp.status_code == 200
    read_body = resp.json()

    # PATCH using the full read response as the body
    resp = admin_client.patch(
        f"/v3/datasets/{dataset_id}",
        read_body,
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.data["schema_extension"]["fields"] == {"text_field": "hello", "int_field": 42}


def test_schema_extension_validation_errors(
    admin_client, dataset_a_json, data_catalog, reference_data, schema_extension
):
    """Invalid schema_extension input returns 400 with field-level errors."""
    # Non-existent schema_group
    dataset_a_json["schema_extension"] = {
        "schema_group": "nonexistent_group",
        "fields": {},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert resp.data["schema_extension"]["schema_group"] == "No active SchemaExtension found for this schema_group."

    # Fields failing JSON schema validation (int_field given a string)
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"int_field": "not-an-integer"},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert any(
        "'not-an-integer' is not of type 'integer'" in msg
        for msg in resp.data["schema_extension"]["fields"]
    )

    # Field not defined in the schema
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"unknown_field": "value"},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert any(
        "Additional properties are not allowed" in msg
        for msg in resp.data["schema_extension"]["fields"]
    )

    # Unknown key in schema_extension wrapper
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
        "fields": {"text_field": "hello", "int_field": 42},
        "non_existing_field": "value",
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert resp.data["schema_extension"]["non_existing_field"] == "Unexpected field."

    # Missing fields key
    dataset_a_json["schema_extension"] = {
        "schema_group": schema_extension.schema_group,
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert resp.data["schema_extension"]["fields"] == "This field is required."

    # Missing schema_group key
    dataset_a_json["schema_extension"] = {
        "fields": {"text_field": "hello", "int_field": 42},
    }
    resp = admin_client.post("/v3/datasets", dataset_a_json, content_type="application/json")
    assert resp.status_code == 400
    assert resp.data["schema_extension"]["schema_group"] == "This field is required."
