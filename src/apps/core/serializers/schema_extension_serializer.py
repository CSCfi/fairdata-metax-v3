from rest_framework import serializers
from apps.common.helpers import get_attr_or_item, omit_empty
from apps.common.mixins import CreateOnlyFieldsMixin
from apps.common.serializers import CommonModelSerializer

from jsonschema import Draft202012Validator as validator, exceptions as jsonschema_exceptions

from apps.core.models import SchemaExtension


class SchemaExtensionSerializer(CreateOnlyFieldsMixin, CommonModelSerializer):
    create_only_fields = [
        "version",
        "schema_group",
        "schema_json",
    ]

    class Meta:
        model = SchemaExtension
        fields = [
            "id",
            "title",
            "description",
            "schema_group",
            "version",
            "schema_json",
            "deprecated",
            "created",
            "modified",
            "removed",
        ]
        read_only_fields = [
            "id",
            "created",
            "modified",
            "removed",
        ]

    def validate_schema_json(self, value):
        """
        Validate that the provided schema is a valid JSON Schema.
        """
        try:
            validator.check_schema(value)
        except jsonschema_exceptions.SchemaError as e:
            raise serializers.ValidationError(f"Invalid JSON Schema: {e.message}")
        return value

    def validate(self, data):
        """
        Ensure version uniqueness within a schema_group.
        """
        schema_group = data.get("schema_group")
        version = data.get("version")

        # Handle update vs create correctly
        queryset = SchemaExtension.all_objects.all()

        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)

        if schema_group and version:
            if queryset.filter(schema_group=schema_group, version=version).exists():
                raise serializers.ValidationError(
                    "A schema with this version already exists in the schema_group."
                )

        return data
