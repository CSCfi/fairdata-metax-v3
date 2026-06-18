from __future__ import annotations

from django.contrib.postgres.indexes import GinIndex
from django.db import models


class ActiveOrganizationManager(models.Manager):
    def get_queryset(self) -> models.QuerySet:
        return super().get_queryset().filter(status="active")

    def active(self) -> models.QuerySet:
        return self.get_queryset()


class RorOrganization(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_INACTIVE = "inactive"
    STATUS_WITHDRAWN = "withdrawn"

    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_INACTIVE, "Inactive"),
        (STATUS_WITHDRAWN, "Withdrawn"),
    ]

    ror_id = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )
    primary_name = models.CharField(max_length=512)
    types = models.JSONField(default=list, blank=True)
    country_code = models.CharField(max_length=2)
    country_subdivision_code = models.CharField(max_length=32, blank=True)
    continent_code = models.CharField(max_length=8, blank=True)
    external_ids = models.JSONField(default=dict, blank=True)
    locations = models.JSONField(default=list, blank=True)
    links = models.JSONField(default=list, blank=True)
    redirects = models.JSONField(default=list, blank=True)
    relationships = models.JSONField(default=list, blank=True)
    raw_record = models.JSONField()

    objects = ActiveOrganizationManager()
    all_objects = models.Manager()

    class Meta:
        indexes = [
            models.Index(fields=["ror_id"]),
            models.Index(fields=["country_code"]),
        ]

    def __str__(self) -> str:  # pragma: no cover - human-readable only
        return f"{self.primary_name} ({self.ror_id})"


class RorOrganizationName(models.Model):
    NAME_TYPE_LABEL = "label"
    NAME_TYPE_ALIAS = "alias"
    NAME_TYPE_ACRONYM = "acronym"
    NAME_TYPE_OLD_NAME = "old_name"

    NAME_TYPE_CHOICES = [
        (NAME_TYPE_LABEL, "Label"),
        (NAME_TYPE_ALIAS, "Alias"),
        (NAME_TYPE_ACRONYM, "Acronym"),
        (NAME_TYPE_OLD_NAME, "Old name"),
    ]

    organization = models.ForeignKey(
        RorOrganization,
        on_delete=models.CASCADE,
        related_name="names",
    )
    name = models.CharField(max_length=512)
    type = models.CharField(max_length=32, choices=NAME_TYPE_CHOICES)
    language = models.CharField(max_length=16, blank=True)
    is_primary = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=["type", "name"]),
            GinIndex(fields=["name"], opclasses=["gin_trgm_ops"], name="ror_orgname_name_trgm_gin"),
        ]

    def __str__(self) -> str:  # pragma: no cover - human-readable only
        return self.name
