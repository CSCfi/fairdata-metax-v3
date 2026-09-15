import pytest

from apps.core import factories
from apps.core.models import SchemaExtensionFieldValue

pytestmark = pytest.mark.django_db


@pytest.fixture
def schema_extension():
    return factories.SchemaExtensionFactory(
        schema_json={
            "type": "object",
            "properties": {
                "text_field": {"type": "string"},
                "int_field": {"type": "integer"},
                "float_field": {"type": "number"},
                "bool_field": {"type": "boolean"},
                "date_field": {"type": "string", "format": "date"},
            },
        }
    )


@pytest.fixture
def dataset_with_schema_extension(schema_extension):
    return factories.DatasetFactory(
        schema_extension=schema_extension,
        schema_extension_data={
            "text_field": "hello",
            "int_field": 42,
            "float_field": 3.14,
            "bool_field": True,
            "date_field": "2024-01-15",
        },
    )


def test_sync_creates_eav_rows_with_correct_type_routing(dataset_with_schema_extension):
    """sync_for_dataset creates one EAV row per field, routing the value to the correct typed column."""
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset_with_schema_extension)

    rows = {
        r.field_name: r
        for r in SchemaExtensionFieldValue.objects.filter(dataset=dataset_with_schema_extension)
    }
    assert len(rows) == 5
    assert rows["text_field"].value_text == "hello"
    assert rows["int_field"].value_int == 42
    assert rows["float_field"].value_float == 3.14
    assert rows["bool_field"].value_bool is True
    assert rows["date_field"].value_date.isoformat() == "2024-01-15"


def test_sync_clears_eav_rows_when_schema_extension_is_none(dataset_with_schema_extension):
    """sync_for_dataset deletes all EAV rows when schema_extension is None."""
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset_with_schema_extension)
    assert SchemaExtensionFieldValue.objects.filter(dataset=dataset_with_schema_extension).count() == 5

    dataset_with_schema_extension.schema_extension = None
    dataset_with_schema_extension.schema_extension_data = None
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset_with_schema_extension)

    assert SchemaExtensionFieldValue.objects.filter(dataset=dataset_with_schema_extension).count() == 0


def test_sync_replaces_existing_rows(dataset_with_schema_extension):
    """sync_for_dataset replaces existing EAV rows rather than appending to them."""
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset_with_schema_extension)

    dataset_with_schema_extension.schema_extension_data = {"text_field": "updated"}
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset_with_schema_extension)

    rows = SchemaExtensionFieldValue.objects.filter(dataset=dataset_with_schema_extension)
    assert rows.count() == 1
    assert rows.get().value_text == "updated"
