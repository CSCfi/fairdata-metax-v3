from django.core.management.base import BaseCommand

from apps.files.models.directory import DirectoryCacheEntry


class Command(BaseCommand):
    """Clear directory cache entries."""

    def handle(self, *args, **kwargs):
        self.stdout.write("The serialized_datasets cache is not enabled")
        _, counts = DirectoryCacheEntry.objects.all().delete()
        entry_count = counts.get(DirectoryCacheEntry._meta.label, 0)
        self.stdout.write(f"Cleared {entry_count} entries from directory cache.")
