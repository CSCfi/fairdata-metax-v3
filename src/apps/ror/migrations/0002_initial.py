import django.contrib.postgres.indexes
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("ror", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name='RorOrganization',
            fields=[
                ('id', models.CharField(max_length=255, primary_key=True, serialize=False, verbose_name='ID')),
                ('ror_id', models.CharField(max_length=64, unique=True, null=True)),
                ('status', models.CharField(choices=[('active', 'Active'), ('inactive', 'Inactive'), ('withdrawn', 'Withdrawn')], default='active', max_length=16)),
                ('primary_name', models.CharField(max_length=512, null=True)),
                ('types', models.JSONField(blank=True, default=list)),
                ('country_code', models.CharField(max_length=2, null=True)),
                ('country_subdivision_code', models.CharField(blank=True, max_length=32, null=True)),
                ('continent_code', models.CharField(blank=True, max_length=8, null=True)),
                ('external_ids', models.JSONField(blank=True, default=dict)),
                ('locations', models.JSONField(blank=True, default=list)),
                ('links', models.JSONField(blank=True, default=list)),
                ('redirects', models.JSONField(blank=True, default=list)),
                ('relationships', models.JSONField(blank=True, default=list)),
                ('raw_record', models.JSONField(null=True)),
            ],
            options={
                'indexes': [models.Index(fields=['ror_id'], name='ror_rororga_ror_id_a87008_idx'), models.Index(fields=['country_code'], name='ror_rororga_country_40fb7a_idx')],
            },
        ),
        migrations.CreateModel(
            name='RorOrganizationName',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=512, null=True)),
                ('type', models.CharField(choices=[('label', 'Label'), ('alias', 'Alias'), ('acronym', 'Acronym'), ('old_name', 'Old name')], max_length=32, null=True)),
                ('language', models.CharField(blank=True, max_length=16, null=True)),
                ('is_primary', models.BooleanField(default=False)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='names', to='ror.rororganization')),
            ],
            options={
                'indexes': [models.Index(fields=['type', 'name'], name='ror_rororga_type_3eaa46_idx'), django.contrib.postgres.indexes.GinIndex(fields=['name'], name='ror_orgname_name_trgm_gin', opclasses=['gin_trgm_ops'])],
            },
        ),
    ]
