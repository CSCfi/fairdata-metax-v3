from django.db import models


class SchemaExtensionFieldValue(models.Model):
    """Entity-Attribute-Value (EAV) table for typed schema extension field values on datasets.

    Each row stores one field value from a dataset's schema_extension_data blob.
    Used for filtering and faceting without scanning JSON blobs.
    """

    id = models.AutoField(primary_key=True, editable=False)

    # Phase 2: uncomment to link EAV rows to their dataset. This is intentionally
    # left out of Phase 1 to keep the MR scope focused on the schema storage foundation.
    # When added, sync_for_dataset() on the manager will populate these rows after
    # every dataset save that touches schema_extension or schema_extension_data.
    #
    # dataset = models.ForeignKey(
    #     "core.Dataset",
    #     on_delete=models.CASCADE,
    #     related_name="schema_extension_fields",
    # )

    schema_extension = models.ForeignKey(
        "core.SchemaExtension",
        on_delete=models.PROTECT,
        related_name="field_values",
    )
    field_name = models.CharField(max_length=255)

    # Typed value columns — only one is populated per row based on the schema field type
    value_text = models.TextField(null=True, blank=True)
    value_int = models.IntegerField(null=True, blank=True)
    value_float = models.FloatField(null=True, blank=True)
    value_bool = models.BooleanField(null=True, blank=True)
    value_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return str(self.id)
