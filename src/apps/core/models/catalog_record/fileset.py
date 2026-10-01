from itertools import batched
import logging
import uuid
from typing import Iterable, Optional

from django.db import connection, models
from django.db.models import Count, Sum, prefetch_related_objects
from django.db.models.functions import Coalesce, Concat
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework.serializers import ValidationError
from typing_extensions import Self

from apps.common.copier import ModelCopier
from apps.common.helpers import prepare_for_copy
from apps.common.models import AbstractBaseModel
from apps.core.models.file_metadata import FileSetDirectoryMetadata, FileSetFileMetadata
from apps.files.models import File, FileStorage
from apps.files.models.file_characteristics import FileCharacteristics

from .dataset import Dataset

logger = logging.getLogger(__name__)


class FileSet(AbstractBaseModel):
    """Collection of files associated with a Dataset

    Attributes:
        dataset(models.OneToOneField): Dataset associated with the fileset
        files(models.ManyToManyField): Files associated with the fileset
        storage(models.ForeignKey): FileStorage of the fileset

    """

    copier = ModelCopier(
        copied_relations=["file_metadata", "directory_metadata"], parent_relations=["dataset"]
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    storage = models.ForeignKey(FileStorage, related_name="file_sets", on_delete=models.CASCADE)
    dataset = models.OneToOneField(Dataset, related_name="file_set", on_delete=models.CASCADE)
    files = models.ManyToManyField(File, related_name="file_sets")
    files_modified = models.DateTimeField(default=timezone.now)

    # Cache total file count and size in the DB. Cached values are invalidated when
    # when the cache timestamp does not match the storage modification timestamp.
    cached_total_files_count = models.IntegerField(null=True, blank=True)
    cached_total_files_size = models.BigIntegerField(null=True, blank=True)
    cached_totals_timestamp = models.DateTimeField(null=True, blank=True)

    added_files_count: Optional[int] = None  # files added in request

    removed_files_count: Optional[int] = None  # files removed in request

    skip_files_m2m_changed = False  # enable to skip signal handler on file changes

    @property
    def total_files_aggregates(self) -> dict:
        """Return total file count and size from cache, recalculate if needed."""
        if self.cached_totals_timestamp == self.files_modified:
            return {
                "total_files_count": self.cached_total_files_count,
                "total_files_size": self.cached_total_files_size,
            }

        # Storage modification timestamp has changed, update aggregates
        aggregates = (
            self.files(manager="available_objects")
            .filter(storage=self.storage)  # helps DB filter files more efficiently
            .aggregate(total_files_count=Count("*"), total_files_size=Coalesce(Sum("size"), 0))
        )

        self.cached_total_files_count = aggregates["total_files_count"]
        self.cached_total_files_size = aggregates["total_files_size"]
        self.cached_totals_timestamp = self.files_modified
        models.Model.save(
            self,
            update_fields=[
                "cached_total_files_count",
                "cached_total_files_size",
                "cached_totals_timestamp",
            ],
        )
        return aggregates

    @property
    def file_types(self):
        return self.file_metadata.values_list("file_type__pref_label", flat=True)

    @property
    def total_files_size(self) -> int:
        return self.total_files_aggregates["total_files_size"]

    @property
    def total_files_count(self) -> int:
        return self.total_files_aggregates["total_files_count"]

    @property
    def csc_project(self) -> str:
        return self.storage.csc_project

    @property
    def storage_service(self) -> str:
        return self.storage.storage_service

    def clear_cached_file_properties(self):
        """Clear cached file properties after changes to FileSet files."""
        self.cached_total_files_count = None
        self.cached_total_files_size = None
        self.cached_totals_timestamp = None
        models.Model.save(
            self,
            update_fields=[
                "cached_total_files_count",
                "cached_total_files_size",
                "cached_totals_timestamp",
            ],
        )

    def add_files_by_id(self, files_to_add: Iterable[uuid.UUID]):
        """Add files to fileset using list of file ids.

        A replacement for FileSet.files.add(*files_to_add) with the following differences:
        - Assumes files don't already exist (duplicates will trigger IntegrityError)
        - Does not send m2m_changed signals
        - Does not return the created relation objects
        - Around 10x faster with large file counts

        Cachalot automatically invalidates the core_fileset_file table
        when running raw SQL insert into the table in Django.
        """
        with connection.cursor() as c:
            for batch in batched(files_to_add, 100000):
                sql = "COPY core_fileset_files (fileset_id, file_id) FROM STDIN (FORMAT BINARY)"
                with c.copy(sql) as copy:
                    # Types should be explicitly set in binary mode
                    copy.set_types(["uuid", "uuid"])
                    for file_id in batch:
                        copy.write_row((self.id, file_id))

    def add_files(self, files_to_add: Iterable[File]):
        """Optimized file addition using list of files, see add_files_by_id for details."""
        self.add_files_by_id([file.id for file in files_to_add])

    def update_published(self, queryset=None, exclude_self=False):
        """Update publication timestamps of files."""
        if not queryset:
            queryset = self.files.all()

        if (
            not exclude_self
            and self.dataset
            and self.dataset.state == "published"
            and self.dataset.deprecated is None
            and self.dataset.removed is None
        ):
            # Current dataset is public, all files should be published
            files_to_publish = queryset.filter(published__isnull=True)
            if files_to_publish.update(published=timezone.now()):
                self.storage.save(update_fields=["modified"])

        # Current dataset is non-public, so we have to check if files
        # are in any public dataset to find their publication state
        published_filesets = FileSet.objects.filter(
            dataset__state="published",
            dataset__deprecated__isnull=True,
            dataset__removed__isnull=True,
        )

        if exclude_self:
            # Count current fileset as non-published. Use when
            # files will be removed from fileset or dataset will be removed.
            published_filesets = published_filesets.exclude(id=self.id)

        # Published files that should be marked non-published
        files_to_unpublish = queryset.filter(published__isnull=False).exclude(
            file_sets__in=published_filesets
        )
        unpublished_count = files_to_unpublish.update(published=None)

        # Non-published files that should be marked published
        files_to_publish = queryset.filter(published__isnull=True).filter(
            file_sets__in=published_filesets
        )
        published_count = files_to_publish.update(published=timezone.now())

        # Update storage modified timestamp
        if unpublished_count or published_count:
            self.storage.save(update_fields=["modified"])

    def deprecate_dataset(self):
        """Files are removed, deprecate dataset if needed."""
        if dataset := getattr(self, "dataset", None):
            if dataset.has_published_files and not dataset.deprecated:
                dataset.deprecate()

    def remove_unused_file_metadata(self):
        """Remove file and directory metadata for files and directories not in FileSet."""

        # remove metadata for files not in FileSet
        unused_file_metadata = FileSetFileMetadata.objects.filter(file_set=self).exclude(
            file__file_sets=self
        )
        unused_file_metadata.delete()

        # remove metadata for directories not in FileSet
        storages = FileStorage.objects.filter(
            filesetdirectorymetadata__in=self.directory_metadata.all()
        ).distinct()
        # only one storage project is expected but this works with multiple
        for storage in storages:
            dataset_pathnames = storage.get_directory_paths(file_set=self, include_removed=True)
            unused_directory_metadata = FileSetDirectoryMetadata.objects.filter(
                storage=storage
            ).exclude(pathname__in=dataset_pathnames)
            unused_directory_metadata.delete()

    def validate_pas_compatible_files(self):
        """
        Validate that the dataset contains both files if any `pas_compatible_file`
        or `non_pas_compatible_file` is included in the file set
        """
        file = (
            self.files.filter(pas_compatible_file__isnull=False)
            .exclude(pas_compatible_file__file_sets=self)
            .only("id", "storage_identifier", "directory_path", "filename")
            .order_by("id")
            .first()
        )
        if file:
            pas_file = file.pas_compatible_file
            msg = (
                f"The PAS compatible file {pas_file.pathname} "
                f"({pas_file.storage_identifier}) linked to "
                f"{file.pathname} ({file.storage_identifier}) is not "
                f"included in this dataset."
            )
            raise ValidationError({"detail": msg})

        file = (
            self.files.filter(non_pas_compatible_file__isnull=False)
            .exclude(non_pas_compatible_file__file_sets=self)
            .only("id", "storage_identifier", "directory_path", "filename")
            .order_by("id")
            .first()
        )
        if file:
            non_pas_file = file.non_pas_compatible_file
            msg = (
                f"The non-PAS compatible file {non_pas_file.pathname} "
                f"({non_pas_file.storage_identifier}) linked to "
                f"{file.pathname} ({file.storage_identifier}) is not "
                f"included in this dataset."
            )
            raise ValidationError({"detail": msg})

    def save(self, *args, **kwargs):
        # Verify that dataset is allowed to have files in the storage_service.
        # When _updating is set, dataset is responsible for the check.
        if (dataset := getattr(self, "dataset", None)) and not getattr(
            dataset, "_updating", False
        ):
            dataset.validate_allow_storage_service(self.storage_service)
        return super().save(*args, **kwargs)

    def create_preservation_copy(self, preservation_dataset: Dataset) -> Self:
        if self.storage.storage_service == "pas":
            raise ValidationError({"detail": "Files are already in PAS storage"})

        # Validate that every file pair exists in the dataset
        self.validate_pas_compatible_files()

        # Make sure there is no file metadata data pointing to nonexistent files
        self.remove_unused_file_metadata()

        storage, _created = FileStorage.objects.get_or_create(
            storage_service="pas", csc_project=self.storage.csc_project
        )
        old_preservation_files = {
            f.storage_identifier: f
            for f in File.objects.filter(
                storage__storage_service="pas",
                storage_identifier__in=self.files.values("storage_identifier"),
            )
        }

        file_mapping = {}
        new_files = []
        new_file_characteristics = []
        files = []
        for file in self.files.all():
            if old_file := old_preservation_files.get(file.storage_identifier):
                # Looks like file has already been copied to preservation storage,
                # make sure it is the same file.
                if old_file.pathname != file.pathname:
                    msg = (
                        f"File {file.pathname} ({file.storage_identifier}) already "
                        f"exists in PAS storage with a different path {old_file.pathname}"
                    )
                    raise ValidationError({"detail": msg})
                file_mapping[file.id] = old_file
                files.append(old_file)
            else:
                # File entry is copied to PAS storage.
                # V2 does not support multiple files with same identifier or project+path
                # even if they are in different storages, so the PAS copies are not synced to V2.
                old_id = file.id
                file: File = prepare_for_copy(file)
                file.id = File.id.field.get_default()
                file.is_legacy_syncable = False
                file.legacy_id = None
                file.storage = storage
                if characteristics := file.characteristics:
                    characteristics.id = FileCharacteristics.id.field.get_default()
                    file.characteristics = characteristics
                    new_file_characteristics.append(characteristics)
                new_files.append(file)
                file_mapping[old_id] = file
                files.append(file)

        # Set 'pas_compatible_file/non_pas_compatible_file' mappings to point
        # toward copies
        prefetch_related_objects(new_files, "pas_compatible_file")
        for file_ in new_files:
            if old_pas_file := file_.pas_compatible_file:
                file_.pas_compatible_file = file_mapping[old_pas_file.id]

        # Create new copies of files and file characteristics
        FileCharacteristics.objects.bulk_create(new_file_characteristics)
        File.objects.bulk_create(new_files)

        # Copy self
        copy = prepare_for_copy(self)
        copy.skip_files_m2m_changed = True  # Avoid triggering dataset update
        copy.id = FileSet.id.field.get_default()
        copy.dataset = preservation_dataset
        copy.storage = storage
        copy.save()
        copy.add_files(files)

        # Copy and assign file and directory metadata
        file_metadata = []
        for fm in self.file_metadata.all():
            fm = prepare_for_copy(fm)
            fm.file = file_mapping[fm.file_id]
            fm.file_set = copy
            file_metadata.append(fm)
        FileSetFileMetadata.objects.bulk_create(file_metadata)

        directory_metadata = []
        for dm in self.directory_metadata.all():
            dm = prepare_for_copy(dm)
            dm.storage = storage
            dm.file_set = copy
            directory_metadata.append(dm)
        FileSetDirectoryMetadata.objects.bulk_create(directory_metadata)

        copy.skip_files_m2m_changed = False
        return copy
