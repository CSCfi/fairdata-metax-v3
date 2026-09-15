from rest_framework import serializers
from jsonschema import Draft202012Validator

from apps.core.models import SchemaExtension


class DatasetSchemaExtensionSerializer(serializers.Serializer):
    """Handles dataset.schema_extension FK and dataset.schema_extension_data JSON as one nested field.

    Used with source="*" on DatasetSerializer. On read, returns a nested object.
    On write, validates and returns flat fields that the parent serializer sets on the dataset.
    """

    # id and version are read-only (present in GET responses, ignored on write).
    # schema_group and fields are write-only (processed entirely in to_internal_value).
    # All four are declared so that self.fields.keys() covers every allowed input key,
    # which drives the unknown-key rejection in to_internal_value.
    id = serializers.UUIDField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    schema_group = serializers.CharField(write_only=True)
    fields = serializers.DictField(write_only=True)

    def to_representation(self, instance):
        schema = instance.schema_extension
        if not schema:
            return None
        return {
            "id": str(schema.id),
            "schema_group": schema.schema_group,
            "version": schema.version,
            "fields": instance.schema_extension_data or {},
        }

    def to_internal_value(self, data):
        # data is the value of the 'schema_extension' input key (DRF extracts it via get_value
        # before calling to_internal_value when source="*"). Absent key is handled by DRF's
        # SkipField mechanism — we never reach here in that case.
        if data is None:
            return {"schema_extension": None, "schema_extension_data": None}

        if not isinstance(data, dict):
            raise serializers.ValidationError("Expected an object with 'schema_group' and 'fields'.")

        errors = {}

        for key in set(data.keys()) - set(self.fields.keys()):
            errors[key] = "Unexpected field."

        if "schema_group" not in data:
            errors["schema_group"] = "This field is required."
        else:
            schema_group = data["schema_group"]
            schema = SchemaExtension.get_active_for_group(schema_group)
            if not schema:
                errors["schema_group"] = "No active SchemaExtension found for this schema_group."

        if "fields" not in data:
            errors["fields"] = "This field is required."
        else:
            fields = data["fields"]
            if not isinstance(fields, dict):
                errors["fields"] = "Expected an object."
            elif "schema_group" not in errors:  # implies schema is defined and non-None
                validator = Draft202012Validator(schema.schema_json)
                field_errors = [e.message for e in validator.iter_errors(fields)]
                if field_errors:
                    errors["fields"] = field_errors

        if errors:
            raise serializers.ValidationError(errors)

        return {
            "schema_extension": schema,
            "schema_extension_data": fields,
        }
