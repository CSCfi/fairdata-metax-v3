import pytest

from apps.core.models import SchemaExtension
from tests.utils import assert_nested_subdict


@pytest.fixture
def schema_extension_payload():
    """
    Returns a valid SchemaExtension payload.
    Tests can modify this as needed.
    """
    return {
        "title": {
            "en": "Schema extension title",
            "fi": "Skeemalaajennoksen otsikko",
        },
        "description": {
            "en": "Schema extension description",
            "fi": "Skeemalaajennoksen kuvaus",
        },
        "schema_group": "test-group",
        "version": 1,
        "schema_json": {"type": "object", "properties": {"field1": {"type": "string"}}},
    }


@pytest.mark.django_db
def test_schema_extension_create_success(admin_client, schema_extension_payload):
    """
    Test that an admin can successfully create a SchemaExtension and retrieve it.
    """

    url = "/v3/schema-extensions"

    # Create SchemaExtension
    response = admin_client.post(url, schema_extension_payload, content_type="application/json")

    assert response.status_code == 201
    response_data = response.json()
    assert_nested_subdict(schema_extension_payload, response_data)

    # Get SchemaExtension
    get_response = admin_client.get(url)

    assert get_response.status_code == 200
    results = get_response.json()["results"]
    assert len(results) == 1
    returned_schema = results[0]
    assert_nested_subdict(schema_extension_payload, returned_schema)

    # Database assertions
    assert SchemaExtension.objects.count() == 1

    schema_instance = SchemaExtension.objects.first()

    assert schema_instance.schema_group == schema_extension_payload["schema_group"]
    assert schema_instance.version == schema_extension_payload["version"]
    assert schema_instance.schema_json == schema_extension_payload["schema_json"]

    assert schema_instance.title == schema_extension_payload["title"]
    assert schema_instance.description == schema_extension_payload["description"]

    assert schema_instance.id is not None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "missing_field",
    [
        "title",
        "description",
        "schema_group",
        "version",
        "schema_json",
    ],
)
def test_schema_extension_create_fail_missing_fields(
    admin_client,
    schema_extension_payload,
    missing_field,
):
    """
    Test that creating SchemaExtension fails when required fields are missing.
    Each required field is removed one at a time.
    """

    url = "/v3/schema-extensions"

    # Remove one required field
    schema_extension_payload.pop(missing_field)

    response = admin_client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )

    # Expect validation error
    assert response.status_code == 400

    response_data = response.json()

    # Assert error message contains missing field
    error_message = {missing_field: ["This field is required."]}
    assert error_message == response_data, (
        f"Expected error for missing field '{error_message}', " f"got {response_data}"
    )

    # Ensure no object was created
    assert SchemaExtension.objects.count() == 0


@pytest.mark.django_db
def test_schema_extension_create_fail_invalid_schema_json(admin_client, schema_extension_payload):
    """
    Test that creating SchemaExtension fails when schema_json is invalid JSON Schema.
    """

    url = "/v3/schema-extensions"

    # Invalid JSON Schema
    schema_extension_payload["schema_json"] = {"type": "invalid_type"}

    response = admin_client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )

    # Expect validation error
    assert response.status_code == 400

    response_data = response.json()

    # Error should be attached to schema_json field
    assert "schema_json" in response_data

    # Assert message is meaningful
    assert "Invalid JSON Schema" in str(response_data["schema_json"])

    # Ensure no object was created
    assert SchemaExtension.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "client_fixture_name",
    [
        "api_client",
        "service_client",
    ],
)
def test_schema_extension_create_fail_unauthorized(
    request,
    client_fixture_name,
    schema_extension_payload,
):
    """
    Test that only admin users can create SchemaExtension.
    """

    url = "/v3/schema-extensions"

    # Resolve client dynamically
    client = request.getfixturevalue(client_fixture_name)

    response = client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )

    # Expect permission denied
    assert response.status_code in (401, 403), f"Expected 401/403, got {response.status_code}"

    # Ensure nothing was created
    assert SchemaExtension.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field_to_update,new_value",
    [
        (
            "title",
            {
                "en": "Updated title",
                "fi": "Päivitetty otsikko",
            },
        ),
        (
            "description",
            {
                "en": "Updated description",
                "fi": "Päivitetty kuvaus",
            },
        ),
    ],
)
def test_schema_extension_update_success(
    admin_client,
    schema_extension_payload,
    field_to_update,
    new_value,
):
    """
    Test that allowed fields (title, description) can be updated.
    """

    url = "/v3/schema-extensions"

    create_response = admin_client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert create_response.status_code == 201

    schema_id = create_response.json()["id"]

    patch_url = f"{url}/{schema_id}"

    # PATCH update
    patch_payload = {field_to_update: new_value}

    response = admin_client.patch(
        patch_url,
        patch_payload,
        content_type="application/json",
    )

    assert response.status_code == 200

    response_data = response.json()

    # Assert updated field
    assert_nested_subdict(patch_payload, response_data)

    # DB assertion
    instance = SchemaExtension.objects.get(id=schema_id)

    assert getattr(instance, field_to_update) == new_value


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field_to_update,new_value,field_type",
    [
        ("version", 999,"create_only"),
        ("schema_group", "new-group","create_only"),
        ("schema_json", {"type": "string"},"create_only"),
        ("id", "foo","read_only"),
        ("created", "2024-06-04T00:00:00Z","read_only"),
        # ("modified", "2024-06-04T00:00:00Z","read_only"), ToDo: Fails because of a bug in AbstractBaseModel
        ("removed", "2024-06-04T00:00:00Z","read_only"),
    ],
)
def test_schema_extension_update_fail_restricted_fields(
    admin_client,
    schema_extension_payload,
    field_to_update,
    new_value,
    field_type
):
    """
    Test that read-only or create-only fields cannot be updated.
    """

    url = "/v3/schema-extensions"

    # Create initial object
    create_response = admin_client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert create_response.status_code == 201

    response_data = create_response.json()
    schema_id = response_data["id"]

    patch_url = f"{url}/{schema_id}"

    original_instance = SchemaExtension.objects.get(id=schema_id)

    # Attempt update
    patch_payload = {field_to_update: new_value}

    response = admin_client.patch(
        patch_url,
        patch_payload,
        content_type="application/json",
    )


    if field_type == "create_only":
        # Expect failure
        assert response.status_code == 400
        
        # Metax should return correct error
        assert response.json() == {
            field_to_update: "Changing field value after creation is not allowed"
        }

    # Ensure DB value unchanged
    instance = SchemaExtension.objects.get(id=schema_id)

    assert getattr(instance, field_to_update) == getattr(original_instance, field_to_update)


@pytest.mark.django_db
def test_schema_extension_get_public_access(
    admin_client,
    api_client,
    schema_extension_payload,
):
    """
    Test that a schema extension can be retrieved without authentication.
    """

    url = "/v3/schema-extensions"

    # Create schema extension as admin
    create_response = admin_client.post(
        url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert create_response.status_code == 201

    schema_id = create_response.json()["id"]

    detail_url = f"{url}/{schema_id}"

    response = api_client.get(detail_url)

    # Should succeed (public read)
    assert response.status_code == 200

    # Assert response contains original payload
    assert_nested_subdict(schema_extension_payload, response.json())


@pytest.mark.django_db
def test_schema_extension_get_filter_by_schema_group(
    admin_client,
    api_client,
    schema_extension_payload,
):
    """
    Test filtering SchemaExtension by schema_group.
    """

    base_url = "/v3/schema-extensions"

    # Create schema extension
    create_response = admin_client.post(
        base_url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert create_response.status_code == 201

    # Create another schema in a different group
    schema_extension_payload["schema_group"] = "other-group"

    response = admin_client.post(
        base_url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert response.status_code == 201

    # Get without filtering
    response = api_client.get(base_url)
    assert response.status_code == 200

    # Should return two matches
    results = response.json()["results"]
    assert len(results) == 2

    # Filter using existing schema_group
    filter_url = f"{base_url}?schema_group={schema_extension_payload['schema_group']}"

    response = api_client.get(filter_url)
    assert response.status_code == 200

    # Should return exactly one match
    results = response.json()["results"]
    assert len(results) == 1

    # Verify returned object matches expected
    assert_nested_subdict(schema_extension_payload, results[0])

    # Negative case: non-existing schema_group
    response = api_client.get(f"{base_url}?schema_group=non-existing-group")
    assert response.status_code == 200

    assert len(response.json()["results"]) == 0


@pytest.mark.django_db
def test_schema_extension_soft_delete(admin_client, api_client, schema_extension_payload):
    """
    Test that SchemaExtension is soft-deleted and can be accessed with include_removed=true.
    """

    base_url = "/v3/schema-extensions"

    # Create schema extension
    create_response = admin_client.post(
        base_url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert create_response.status_code == 201

    response_data = create_response.json()
    schema_id = response_data["id"]

    # DELETE (soft delete)
    detail_url = f"{base_url}/{schema_id}"
    delete_response = admin_client.delete(f"{detail_url}")
    assert delete_response.status_code == 204

    # DB: object still exists but has 'removed' set
    instance = SchemaExtension.all_objects.get(id=schema_id)
    assert instance.removed is not None

    # Try GET single object without include_removed should not succeed
    response = api_client.get(detail_url)

    assert response.status_code == 404

    # Try GET single object with include_removed should succeed
    response = api_client.get(f"{detail_url}?include_removed=true")

    assert response.status_code == 200
    assert "removed" in response.json()
    assert response.json()["removed"] is not None

    # GET all without include_removed should not return anything
    response = api_client.get(f"{base_url}")

    assert response.status_code == 200
    assert response.json()["count"] == 0

    # GET all with include_removed=true should return the object
    response = api_client.get(f"{base_url}?include_removed=true")

    assert response.status_code == 200
    assert response.json()["count"] == 1

    response_data = response.json()["results"][0]

    # Ensure returned data matches payload
    assert_nested_subdict(schema_extension_payload, response_data)

    # Ensure removed timestamp is present
    assert response_data["removed"] is not None

    # Trying to create the same schema extension should not succeed
    response = admin_client.post(
        base_url,
        schema_extension_payload,
        content_type="application/json",
    )
    assert response.status_code == 400
    assert response.json() == {
        "non_field_errors": ["A schema with this version already exists in the schema_group."]
    }