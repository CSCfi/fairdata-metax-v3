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

    class Meta:
        unique_together = ("schema_group", "version")
        ordering = ["created"]
