from datetime import datetime
from urllib.parse import urlencode

import msgspec
from django.db import connection, models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Directory(msgspec.Struct, order=True):
    """Directory struct optimized for aggregation.

    Directories are determined dynamically from files, or from cache when available.

    Uses msgspect.Struct instead of dicts or dataclasses for performance."""

    # Ordering uses field order, so pathname should be first
    pathname: str  # Starts and ends with a slash, e.g. /some/path/
    size: int = 0
    file_count: int = 0
    published_file_count: int = 0
    created: str | None = None  # Str for performance reasons
    modified: str | None = None  # Str for performance reasons
    name: str = ""  # Not stored in cache
    parent: "Directory | None" = None  # Not stored in cache


class DirectoryCacheEntry(models.Model):
    """Model for storing directory aggregation data for specific directory query parameters."""

    id = models.AutoField(primary_key=True, editable=False)
    pathname = models.TextField()
    size = models.BigIntegerField(default=0, help_text=_("File size in bytes."))
    created = models.DateTimeField(default=timezone.now, null=True, blank=True)
    modified = models.DateTimeField(default=timezone.now, null=True, blank=True)
    file_count = models.IntegerField(default=0)
    published_file_count = models.IntegerField(default=0)
    params = models.TextField(help_text="Cache key containing url-encoded parameters.")
    timestamp = models.DateTimeField()  # Modification timestamp of file storage or fileset
    cached = models.DateTimeField(default=timezone.now)  # Timestamp for the cache entry itself

    @staticmethod
    def get_params(params_dict: dict):
        return urlencode(params_dict)  # Format params dict as urlencoded string

    @classmethod
    def is_cached(cls, params: str, timestamp: datetime) -> bool:
        # All cache entries with the same params should have
        # the same timestamp, so check only one entry
        cache_entry = cls.objects.filter(params=params).first()
        if cache_entry is None:
            return False

        # Invalidate if entry exists but timestamp does not match
        return cache_entry.timestamp == timestamp

    @classmethod
    def refresh_entries(cls, directories: list[Directory], params: str, timestamp: datetime):
        """Delete old cache entries for params and create new ones."""
        cached = timezone.now()
        cls.objects.filter(params=params).delete()

        # COPY is the fastest way to insert many rows at once
        sql = """
            COPY files_directorycacheentry
            (cached, params, timestamp, pathname,
            created, modified, size, file_count, published_file_count)
            FROM STDIN
        """
        with connection.cursor() as cur:
            with cur.copy(sql) as copy:
                for d in directories:
                    copy.write_row(
                        (
                            cached,
                            params,
                            timestamp,
                            d.pathname,
                            d.created,
                            d.modified,
                            d.size,
                            d.file_count,
                            d.published_file_count,
                        )
                    )

    class Meta:
        ordering = ("params", "pathname")

        # Keep number of indexes and constraints
        # minimal to ensure insertion stays fast.
        constraints = [
            models.UniqueConstraint(
                fields=("params", "pathname"),
                opclasses=["", "text_pattern_ops"],  # Support LIKE '/path/%' for non-C-locales
                name="%(app_label)s_%(class)s_lkup",
            )
        ]
