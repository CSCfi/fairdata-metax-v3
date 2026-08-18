import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0075_alter_schemaextension_options"),
    ]

    operations = [
        migrations.CreateModel(
            name="SchemaExtensionFieldValue",
            options={"ordering": ["id"]},
            fields=[
                ("id", models.AutoField(primary_key=True, serialize=False, editable=False)),
                ("field_name", models.CharField(max_length=255)),
                ("value_text", models.TextField(blank=True, null=True)),
                ("value_int", models.IntegerField(blank=True, null=True)),
                ("value_float", models.FloatField(blank=True, null=True)),
                ("value_bool", models.BooleanField(blank=True, null=True)),
                ("value_date", models.DateField(blank=True, null=True)),
                (
                    "schema_extension",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="field_values",
                        to="core.schemaextension",
                    ),
                ),
            ],
        ),
    ]
