from django.db import models
from rest_framework import serializers


class LazyInstanceSaver:
    """Bulk upserts deserialized model instances at the end of deserialization."""

    def __init__(self):
        self.upserts_by_serializer: dict[serializers.Serializer, models.Model] = {}
        self.deletes_by_model: dict[type[models.Model], models.Model] = {}

    @classmethod
    def create_in_context(cls, context: dict):
        self = cls()
        context["lazy_saver"] = self

    @classmethod
    def get_from_context(cls, context) -> "LazyInstanceSaver":
        if saver := context.get("lazy_saver"):
            return saver
        raise ValueError("LazyInstanceSaver not found in serializer context.")

    def add_upsert(self, serializer: serializers.Serializer, instance: models.Model):
        """Add model instance to be saved later."""
        instances = self.upserts_by_serializer.setdefault(serializer, [])
        instances.append(instance)

    def add_delete(self, *instances: models.Model):
        """Add model instances to be deleted later.

        When supplied with an AbstractChildProperty object, also deletes
        the child AbstractChildProperty objects that would be orphaned.
        """
        for instance in instances:
            model_instances = self.deletes_by_model.setdefault(instance.__class__, [])
            model_instances.append(instance)

    def save(self):
        """Save added instances."""
        # Perform bulk upsert for each serializer instance
        serializer: LazyableModelSerializer
        for serializer, instances in self.upserts_by_serializer.items():
            model: models.Model = serializer.Meta.model
            concrete_fields = {f.name for f in model._meta.get_fields() if f.concrete}
            update_fields = serializer.lazy_update_model_fields or [
                f.source
                for f in serializer._writable_fields
                if f.source in concrete_fields and f.source != "id"
            ]
            model.objects.bulk_create(
                instances,
                update_conflicts=True,
                update_fields=update_fields,
                unique_fields=["id"],
            )

        # Perform bulk delete for each model
        for model, instances in self.deletes_by_model.items():
            model.objects.filter(id__in=[i.id for i in instances]).delete()


class LazyableModelSerializer(serializers.ModelSerializer):
    """LazyableModelSerializer allows model instances to be bulk upserted at end of serialization.

    When lazy is True, creating or updating an instance does not save the instance to
    the database. Instead, the instance is added to the LazyInstanceSaver (created by
    the root serializer) in the serializer context.

    Lazy instances have several restrictions, including:
    - Saving a ForeignKey to a lazy instance requires a transaction
    - Lazy instances are not actually in the database until end of transaction
    - Model.save is not called for lazy instances
    - Save signals are not sent for lazy instances

    Lazy serializers may contain non-lazy nested serializer fields.
    """

    # Set to define which model fields are updated in lazy update,
    # otherwise determined automatically from serializer fields
    lazy_update_model_fields = None

    def __init__(self, *args, lazy=False, **kwargs):
        # Lazy serializer does not save the created or updated instance
        # but passes the instances to a LazyInstanceSaver from context.
        self.lazy = lazy
        super().__init__(*args, **kwargs)

    def create(self, validated_data):
        if self.lazy:
            saver = LazyInstanceSaver.get_from_context(self.context)
            instance = self.Meta.model(**validated_data)
            saver.add_upsert(self, instance)  # Instance will be saved later
            return instance
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if self.lazy:
            saver = LazyInstanceSaver.get_from_context(self.context)
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            saver.add_upsert(self, instance)  # Instance will be saved later
            return instance
        return super().update(instance, validated_data)
