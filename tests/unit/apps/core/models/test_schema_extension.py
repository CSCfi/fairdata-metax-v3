import pytest
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from apps.core import factories
from apps.core.models import SchemaExtension, SchemaExtensionFieldValue

pytestmark = pytest.mark.django_db


def test_get_active_returns_latest_non_deprecated():
    """When multiple non-deprecated versions exist, the highest version is returned."""
    v1 = factories.SchemaExtensionFactory(schema_group="test-group", version=1)
    v2 = factories.SchemaExtensionFactory(schema_group="test-group", version=2)
    v3 = factories.SchemaExtensionFactory(schema_group="test-group", version=3)

    result = SchemaExtension.get_active_for_group("test-group")

    assert result == v3


def test_get_active_returns_none_when_group_missing():
    """Returns None when no schemas exist for the given schema_group."""
    result = SchemaExtension.get_active_for_group("nonexistent-group")

    assert result is None


def test_get_active_returns_none_when_all_deprecated():
    """Returns None when every version in the group is deprecated."""
    factories.SchemaExtensionFactory(schema_group="test-group", version=1, deprecated=timezone.now())
    factories.SchemaExtensionFactory(schema_group="test-group", version=2, deprecated=timezone.now())

    result = SchemaExtension.get_active_for_group("test-group")

    assert result is None


def test_get_active_does_not_return_other_group():
    """Schemas from a different schema_group are not returned."""
    factories.SchemaExtensionFactory(schema_group="other-group", version=1)

    result = SchemaExtension.get_active_for_group("test-group")

    assert result is None


def test_hard_delete_blocked_when_field_values_exist():
    """Django's PROTECT FK on SchemaExtensionFieldValue.schema_extension prevents hard delete."""
    schema = factories.SchemaExtensionFactory(
        schema_group="test-group",
        schema_json={
            "type": "object",
            "properties": {"text_field": {"type": "string"}},
        },
    )
    dataset = factories.DatasetFactory(
        schema_extension=schema,
        schema_extension_data={"text_field": "value"},
    )
    SchemaExtensionFieldValue.objects.sync_for_dataset(dataset)

    with pytest.raises(ProtectedError):
        schema.delete(soft=False)

    assert SchemaExtension.all_objects.filter(id=schema.id).exists()
