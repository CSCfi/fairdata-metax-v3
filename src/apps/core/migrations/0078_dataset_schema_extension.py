import django.db.models.deletion
from django.db import migrations, models


def delete_field_values(apps, schema_editor):
    SchemaExtensionFieldValue = apps.get_model("core", "SchemaExtensionFieldValue")
    SchemaExtensionFieldValue.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0077_readyforpas"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataset",
            name="schema_extension",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="datasets",
                to="core.schemaextension",
            ),
        ),
        migrations.AddField(
            model_name="dataset",
            name="schema_extension_data",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="historicaldataset",
            name="schema_extension",
            field=models.ForeignKey(
                blank=True,
                db_constraint=False,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                to="core.schemaextension",
            ),
        ),
        migrations.AddField(
            model_name="historicaldataset",
            name="schema_extension_data",
            field=models.JSONField(blank=True, null=True),
        ),
        # Non-nullable FK added without a default. Safe because SchemaExtensionFieldValue
        # was created empty in migration 0076 and no rows exist at this point.
        migrations.AddField(
            model_name="schemaextensionfieldvalue",
            name="dataset",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="schema_extension_fields",
                to="core.dataset",
            ),
        ),
        # On reversal, delete all EAV rows before the dataset FK column is dropped —
        # rows without a dataset reference would be orphaned garbage.
        migrations.RunPython(migrations.RunPython.noop, delete_field_values),
    ]
