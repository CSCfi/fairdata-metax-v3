from rest_framework import serializers


class CreateOnlyFieldsMixin:
    create_only_fields = []
    def update(self, instance, validated_data):
        self.check_create_only_fields(instance, validated_data)
        return super().update(instance, validated_data)

    def check_create_only_fields(self, instance, validated_data):
        for field in self.create_only_fields:
            if field in validated_data and getattr(instance, field) != validated_data[field]:
                raise serializers.ValidationError(
                    {field: "Changing field value after creation is not allowed"}
                )
