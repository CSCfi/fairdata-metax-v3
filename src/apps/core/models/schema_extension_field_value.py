from django.db import models, transaction


class SchemaExtensionFieldValueManager(models.Manager):
    def sync_for_dataset(self, dataset):
        """Rebuild EAV rows for a dataset from its schema_extension_data blob."""
        with transaction.atomic():
            self.filter(dataset=dataset).delete()
            schema = dataset.schema_extension
            data = dataset.schema_extension_data
            if not schema or not data:
                return

            properties = schema.schema_json.get("properties", {})
            rows = []
            for field_name, value in data.items():
                field_schema = properties.get(field_name, {})
                field_type = field_schema.get("type")
                field_format = field_schema.get("format")

                row = SchemaExtensionFieldValue(
                    dataset=dataset,
                    schema_extension=schema,
                    field_name=field_name,
                )
                if field_type == "integer":
                    row.value_int = value
                elif field_type == "number":
                    row.value_float = value
                elif field_type == "boolean":
                    row.value_bool = value
                elif field_type == "string" and field_format == "date":
                    row.value_date = value
                else:  # string, enum (no type), or unknown
                    row.value_text = value
                rows.append(row)

            self.bulk_create(rows)


class SchemaExtensionFieldValue(models.Model):
    """Entity-Attribute-Value (EAV) table for typed schema extension field values on datasets.

    Each row stores one field value from a dataset's schema_extension_data blob.
    Used for filtering and faceting without scanning JSON blobs.
    """

    id = models.AutoField(primary_key=True, editable=False)

    dataset = models.ForeignKey(
        "core.Dataset",
        on_delete=models.CASCADE,
        related_name="schema_extension_fields",
    )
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

    objects = SchemaExtensionFieldValueManager()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return str(self.id)
