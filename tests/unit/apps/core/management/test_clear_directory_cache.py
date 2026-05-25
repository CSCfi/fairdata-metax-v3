import pytest
from django.core.management import call_command

from apps.files.models.directory import DirectoryCacheEntry

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.management,
]


def test_clear_directory_cache(admin_client, dataset_with_files):
    admin_client.get(f"/v3/datasets/{dataset_with_files.id}/directories")
    assert DirectoryCacheEntry.objects.count() > 0
    call_command("clear_directory_cache")
    assert DirectoryCacheEntry.objects.count() == 0
