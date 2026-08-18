from django.contrib.postgres.fields import HStoreField
from django.db import models

from apps.common.models import AbstractBaseModel


class SchemaExtension(AbstractBaseModel):
    title = HStoreField(help_text='example: {"en":"title", "fi":"otsikko"}')
    description = HStoreField(help_text='example: {"en":"description", "fi":"kuvaus"}')

    version = models.IntegerField()
    schema_group = models.CharField()

    schema_json = models.JSONField(help_text="schema in JSONSchema format")

    deprecated = models.DateTimeField(null=True, blank=True)

    @classmethod
    def get_active_for_group(cls, schema_group: str) -> "SchemaExtension | None":
        """Return the latest non-deprecated version in a schema_group."""
        return (
            cls.objects.filter(schema_group=schema_group, deprecated__isnull=True)
            .order_by("-version")
            .first()
        )

    class Meta:
        unique_together = ("schema_group", "version")
        ordering = ["created"]
