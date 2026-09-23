from datetime import datetime
from operator import attrgetter
from typing import TYPE_CHECKING

from django.db.models import CharField, Count, F, Max, Min, Sum
from django.db.models.functions import Cast, Concat
from django.http import HttpResponse
from drf_yasg.utils import swagger_auto_schema
from rest_access_policy import AccessViewSetMixin
from rest_framework import fields, serializers, viewsets
from rest_framework.response import Response

from apps.common.helpers import cachalot_toggle, deduplicate_list, get_attr_or_item
from apps.common.locks import lock_directory_cache
from apps.common.serializers.fields import (
    CommaSeparatedListField,
    ListValidChoicesField,
)
from apps.common.views import CommonViewSet
from apps.core.models.catalog_record.fileset import FileSet
from apps.files.helpers import (
    get_directory_metadata_model,
    get_file_metadata_model,
    remove_query_param,
    replace_query_param,
)
from apps.files.models.directory import Directory, DirectoryCacheEntry
from apps.files.models.file import File, FileStorage
from apps.files.permissions import DirectoriesAccessPolicy
from apps.files.serializers.directory_serializer import (
    DirectoryFileSerializer,
    DirectorySerializer,
    SubDirectorySerializer,
)
from apps.files.serializers.fields import (
    OptionalSlashDirectoryPathField,
    StorageServiceField,
)

if TYPE_CHECKING:
    from apps.core.models import Dataset, FileSet


class DirectoryCommonQueryParams(serializers.Serializer):
    """Serializer for parsing directory query parameters."""

    allowed_file_fields = sorted(DirectoryFileSerializer().get_fields())
    allowed_file_orderings = [
        "filename",
        "pathname",
        "size",
        "frozen",
        "modified",
        "deleted",
    ]
    allowed_file_orderings += [f"-{field}" for field in allowed_file_orderings]

    allowed_directory_fields = sorted(SubDirectorySerializer().get_fields())
    allowed_directory_orderings = [
        "created",
        "modified",
        "file_count",
        "name",
        "pathname",
        "published_file_count",
        "size",
    ]
    allowed_directory_orderings += [f"-{field}" for field in allowed_directory_orderings]

    path = OptionalSlashDirectoryPathField(default="/")
    include_parent = fields.BooleanField(default=True)

    published = fields.BooleanField(default=None, allow_null=True)

    count_published = fields.BooleanField(default=False)

    # directory filters (only affect direct children of current directory)
    name = fields.CharField(default=None)
    directory_fields = CommaSeparatedListField(
        default=None,
        child=ListValidChoicesField(choices=allowed_directory_fields),
    )
    directory_ordering = CommaSeparatedListField(
        default=list,
        child=ListValidChoicesField(choices=allowed_directory_orderings),
    )
    file_fields = CommaSeparatedListField(
        default=None,
        child=ListValidChoicesField(choices=allowed_file_fields),
    )
    file_ordering = CommaSeparatedListField(
        default=list,
        child=ListValidChoicesField(choices=allowed_file_orderings),
    )

    # pagination
    pagination = fields.BooleanField(default=True)
    offset = fields.IntegerField(default=0)
    limit = fields.IntegerField(default=100)


class DirectoryQueryParams(DirectoryCommonQueryParams):
    """Add project, storage and dataset specific parameters for directory."""

    storage_service = StorageServiceField(write_only=True)
    csc_project = fields.CharField(write_only=True, default=None)

    # FileStorage is determined from project and storage_service
    storage_id = fields.CharField(read_only=True)

    # project-wide filters (affect nested files and returned file_count, size)
    dataset = fields.UUIDField(
        default=None, help_text="List items in dataset and associated dataset_metadata."
    )
    include_all = fields.BooleanField(
        default=False, help_text="When enabled and dataset is set, list also items not in dataset."
    )
    exclude_dataset = fields.BooleanField(
        default=False, help_text="When enabled, only list items missing from dataset."
    )

    def validate(self, data):
        if data["include_all"] and data["exclude_dataset"]:
            raise serializers.ValidationError(
                {
                    "exclude_dataset": "Fields include_all and exclude_dataset cannot be used together."
                }
            )
        if data["exclude_dataset"] and not data["dataset"]:
            raise serializers.ValidationError(
                {
                    "exclude_dataset": "The dataset field is required when exclude_dataset is enabled."
                }
            )
        return data

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        value["storage_id"] = FileStorage.objects.get_for_object(value).id
        return value


class DirectoryViewSet(CommonViewSet, AccessViewSetMixin, viewsets.ViewSet):
    """API for browsing directories of a storage project.

    Directories are transient and do not have a model of their own.
    Instead, they are generated dynamically from files that match
    the requested path."""

    access_policy = DirectoriesAccessPolicy

    # Query serializer info for query_params and swagger generation
    query_serializers = [
        {
            "class": DirectoryQueryParams,
        }
    ]

    def get_project_files(self, params):
        """Get relevant project files."""
        filter_args = {
            "storage_id": params["storage_id"],
        }
        exclude_args = {}
        if params["dataset"]:
            if fileset := self.get_fileset(params):
                if params["exclude_dataset"]:
                    exclude_args["file_sets"] = fileset
                elif not params["include_all"]:
                    filter_args["file_sets"] = fileset
            else:
                if not params["exclude_dataset"] and not params["include_all"]:
                    # Dataset has no fileset so cannot have any files
                    return File.available_objects.none()

        filter_args = {key: value for (key, value) in filter_args.items() if value is not None}

        return File.available_objects.filter(**filter_args).exclude(**exclude_args)

    def annotate_file_property_fields(self, params, files):
        """Add File properties as annotations so they can be used with file_fields
        and file_ordering.

        When using the file_fields parameter, the File QuerySet uses .values()
        and returns dicts so File properties (e.g. pathname) are not available
        for the serializer unless explicitly added by annotation.

        Also, model properties cannot be used directly in queries (e.g. order_by)
        since they don't exist in the DB, but can be replicated with annotations.
        """
        used_file_fields = set(params["file_fields"] or [])
        used_ordering_fields = set(params["file_ordering"] or [])
        used_fields = used_file_fields | used_ordering_fields
        if "pathname" in used_fields or "-pathname" in used_fields:
            files = files.annotate(pathname=Concat("directory_path", "filename"))
        if "csc_project" in used_file_fields:
            files = files.annotate(csc_project=F("storage__csc_project"))
        return files

    def get_directory_files(self, params):
        """Get files that are directly contained in directory."""
        files = self.get_project_files(params).filter(
            directory_path=params["path"],
        )
        if name := params["name"]:
            files = files.filter(filename__icontains=name)
        if params["published"] is not None:
            files = files.filter(published__isnull=not params["published"])

        # retrieve only requested fields
        files = self.annotate_file_property_fields(params, files)
        if file_fields := params["file_fields"]:
            files = files.values(*file_fields, "id", storage_service=F("storage__storage_service"))

        return files.order_by(*params["file_ordering"], "filename").prefetch_related(
            "storage",
            "characteristics",
            "characteristics__file_format_version",
            "pas_compatible_file",
            "non_pas_compatible_file",
        )

    def fetch_directories_from_db(self, params: dict, timestamp) -> list[Directory]:
        """Get directory data for path from DB.

        The query aggregates all the directories that have files,
        only counting direct children, not files in subdirectories.
        """
        dirs = (
            self.get_project_files(params)
            .values(
                pathname=F("directory_path"),
            )
            .annotate(
                file_count=Count("*"),
                published_file_count=Count("published"),
                size=Sum("size"),
                # Keeping datetimes as text can make the query a lot faster
                created=Cast(Min("modified"), output_field=CharField()),
                modified=Cast(Max("modified"), output_field=CharField()),
            )
            .order_by("-pathname")
        )

        dirs = [
            Directory(
                pathname=d["pathname"],
                size=d["size"],
                file_count=d["file_count"],
                published_file_count=d["published_file_count"],
                created=d["created"],
                modified=d["modified"],
            )
            for d in dirs
        ]

        # No matching content, return empty directory
        # to indicate "no matching files found" in the cache
        if not dirs:
            dirs = [Directory(pathname="/")]

        # Pathname is not filtered until after caching so all directories are cached at once
        cache_params = self.get_cache_params(params)
        DirectoryCacheEntry.refresh_entries(
            directories=dirs, params=cache_params, timestamp=timestamp
        )

        path = params["path"]
        return [d for d in dirs if d.pathname.startswith(path)]

    def fetch_directories_from_cache(self, params: dict) -> list[Directory]:
        """Get directory data for path from directory cache."""
        path = params["path"]
        dirs = (
            DirectoryCacheEntry.objects.filter(
                pathname__startswith=path, params=self.get_cache_params(params)
            )
            .values_list(  # Using values_list is faster than returning dicts
                "pathname",
                "size",
                "file_count",
                "published_file_count",
                Cast("created", output_field=CharField()),
                Cast("modified", output_field=CharField()),
            )
            .order_by()  # Sorted in aggregation
        )
        return [
            Directory(
                pathname=d[0],
                size=d[1],
                file_count=d[2],
                published_file_count=d[3],
                created=d[4],
                modified=d[5],
            )
            for d in dirs
        ]

    def get_cache_params(self, params: dict) -> str:
        """Return params string for DirectoryIndexEntry.

        The result is used as a cache key and should contain all the
        parameters that are used for computing the directory cache entries.
        """
        effective_params = {
            "storage": params["storage_id"],
        }
        if params["exclude_dataset"]:
            effective_params["exclude_dataset"] = True

        # For the directory cache, include_all is effectively the same as having no dataset
        dataset = params["dataset"]
        if dataset and not params["include_all"]:
            effective_params["dataset"] = dataset
        return DirectoryCacheEntry.get_params(effective_params)

    def get_cache_timestamp(self, params: dict) -> datetime:
        """Return timestamp used for checking cache validity."""
        storage = self.get_storage(params)
        fileset = self.get_fileset(params)
        if params["include_all"] or not fileset:
            # No dataset files to consider, use storage timestamp
            return storage.modified

        if params["exclude_dataset"]:
            # Listing files not in dataset, both timestamps need to be considered
            return max(storage.modified, fileset.files_modified)

        dataset = fileset.dataset
        if dataset.state == "draft" or dataset.removed or dataset.deprecated:
            # Published file count may change, so we need to include storage.modified timestamp
            return max(storage.modified, fileset.files_modified)

        # Published dataset
        # - only files in dataset are shown
        # - all files are published
        # --> changes to fileset should not affect totals
        return fileset.files_modified

    def get_directories(self, params: dict) -> list[Directory]:
        """Get list of directories in current path with aggregated data from all descendants.

        - The first returned item is the parent directory
        - The remaining items are the direct child directories of the parent, sorted
        - Uses cached data when available
        """
        timestamp = self.get_cache_timestamp(params)

        # Check if cache entries exist with these parameters
        cache_params = self.get_cache_params(params)

        if DirectoryCacheEntry.is_cached(cache_params, timestamp):
            # Get shared lock for cache entries
            lock_directory_cache(cache_params, shared=True)
            dirs = self.fetch_directories_from_cache(params)
        else:
            # Get exclusive lock, check again to make sure cache needs to be refreshed
            lock_directory_cache(cache_params)
            if DirectoryCacheEntry.is_cached(cache_params, timestamp):
                dirs = self.fetch_directories_from_cache(params)
            else:
                dirs = self.fetch_directories_from_db(params, timestamp=timestamp)

        return self.aggregate_subdirs(params, dirs)

    def aggregate_subdirs(self, params: dict, directories: list[Directory]) -> list:
        """Aggregate directories.

        Returns current directory and its direct descendants with aggregated totals.
        - directories are assumed to be within params["path"]
        - parent, name are assigned to directories
        - directories are sorted
        - current directory is always the entry in the returned list and has no parent

        """
        path = params["path"]
        pathlen = len(path)

        # Map pathname -> Directory
        dir_map = {d.pathname: d for d in directories}

        # Find parents, create missing parent directories
        for d in directories:
            current = d
            dir_path = current.pathname
            while True:
                pos = dir_path.rfind("/", 0, -1)  # Remove rightmost directory level
                dir_path = dir_path[: pos + 1]
                if dir_path in dir_map:
                    current.parent = dir_map[dir_path]
                    current = current.parent
                    break
                if len(dir_path) < pathlen:
                    break  # not in path
                current.parent = Directory(
                    pathname=dir_path,
                    name=dir_path[pathlen:-1],
                    created=current.created,
                    modified=current.modified,
                )
                current = current.parent
                dir_map[dir_path] = current

        # Get directory matching current path
        top_parent = dir_map.get(path)
        if not top_parent:
            return []

        top_parent.name = top_parent.pathname[:-1].rsplit("/", 1)[-1]

        # Sort using descending pathname, so subdirectories are before parents
        # and we can accumulate values in one pass
        dirs_sorted: list[Directory] = sorted(dir_map.values(), reverse=True)

        # Aggregate directories
        output = []
        for d in dirs_sorted:
            if parent := d.parent:
                # Output includes only direct children of current path
                if parent is top_parent:
                    d.name = d.pathname[pathlen:-1]  # Relative path without /
                    output.append(d)

                parent.file_count += d.file_count
                parent.published_file_count += d.published_file_count
                parent.size += d.size
                if d.created < parent.created:
                    parent.created = d.created
                if d.modified > parent.modified:
                    parent.modified = d.modified

        # Sort output, add top directory as the first directory
        self.sort_directories(params["directory_ordering"], output)
        output.insert(0, top_parent)
        return output

    def sort_directories(self, ordering: list[str], directories: list[Directory]):
        """Sort directories in-place."""
        ordering = deduplicate_list(ordering + ["pathname"])

        # Repeatedly sort with each ordering field starting with the least significant field.
        for field in reversed(ordering):
            reverse = field.startswith("-")
            field_name = field[1:] if reverse else field
            directories.sort(
                key=attrgetter(field_name),
                reverse=reverse,
            )

    def paginate(self, params, subdirectories, files):
        """Paginate directories and files together."""
        limit = params["limit"]
        offset = params["offset"]

        subdirectories_list = list(subdirectories)
        paginated_dirs = subdirectories_list[offset : offset + limit]
        dir_count = len(subdirectories_list)

        paginated_files = []
        file_offset = max(0, offset - dir_count)
        file_limit = max(0, limit - len(paginated_dirs))
        paginated_files = files[file_offset : file_offset + file_limit]
        file_count = files.count()

        count = file_count + dir_count
        has_more = count > offset + limit
        last_idx = offset + len(paginated_dirs) + len(paginated_files)
        return {
            "count": file_count + dir_count,
            "directories": paginated_dirs,
            "files": paginated_files,
            "last_idx": last_idx,
            "has_more": has_more,
        }

    def get_pagination_data(self, request, params, paginated):
        """Get pagination count and links for the response."""
        data = {"count": paginated["count"], "next": None, "previous": None}

        previous_idx = None
        uri = request.build_absolute_uri()
        if paginated["has_more"] and paginated["last_idx"]:
            data["next"] = replace_query_param(uri, "offset", paginated["last_idx"])

        if params["offset"] > 0:
            previous_idx = max(params["offset"] - params["limit"], 0)
            if previous_idx > 0:
                data["previous"] = replace_query_param(uri, "offset", previous_idx)
            else:
                data["previous"] = remove_query_param(uri, "offset")
        return data

    def get_matching_subdirectories(self, params, directories) -> list[dict]:
        """Get subdirectories that match the filters."""
        subdirs = [d for d in directories if d.parent is not None]  # exclude current dir
        if name := params.get("name"):
            lname = name.lower()  # case-insensitive match
            subdirs = [d for d in subdirs if lname in d.name.lower()]
        if params["published"] is True:
            subdirs = [d for d in subdirs if d.published_file_count > 0]
        elif params["published"] is False:
            subdirs = [d for d in subdirs if d.file_count > d.published_file_count]
        return subdirs

    def get_parent_directory(self, params: dict, directories: list[Directory]) -> Directory:
        """Return parent directory."""
        try:
            return next(d for d in directories if d.parent is None)
        except StopIteration:
            path = params["path"]
            return Directory(pathname=path)  # empty dir

    def get_storage(self, params) -> FileStorage:
        """Return storage project common for all subdirectories and files."""
        storage_id = params.get("storage_id")
        if getattr(self, "_storage_id", None) != storage_id:
            self._storage_id = storage_id
            self._storage = FileStorage.objects.get(id=storage_id)
        return self._storage

    def get_dataset(self, params) -> "Dataset | None":
        """Return dataset."""
        from apps.core.models import Dataset

        dataset_id = params["dataset"]
        if getattr(self, "_dataset_id", "") != dataset_id:
            self._dataset_id = dataset_id
            self._dataset = (
                Dataset.objects.order_by().filter(id=dataset_id).select_related("file_set").first()
            )
        return self._dataset

    def get_fileset(self, params) -> "FileSet | None":
        """Return fileset."""
        if dataset := self.get_dataset(params):
            return getattr(dataset, "file_set", None)
        return None

    def get_dataset_metadata(self, params, matching_subdirs: list[Directory], files):
        """Fetch dataset-specific file/directory metadata as key-value pairs."""

        metadata = {}
        dataset = params.get("dataset")
        if dataset and not params.get("exclude_dataset"):
            file_fields = params.get("file_fields")
            if (not file_fields) or ("dataset_metadata" in file_fields):
                # Get file metadata with file id as key.
                # Files may be or File instances or .values() dicts.
                file_metadata = (
                    get_file_metadata_model()
                    .objects.filter(file_set__dataset_id=dataset)
                    .prefetch_related("file_type", "use_category")
                    .order_by()
                    .distinct("file_id")
                    .in_bulk([get_attr_or_item(f, "id") for f in files], field_name="file_id")
                )
                metadata["file_metadata"] = file_metadata

            directory_fields = params.get("directory_fields")
            if (not directory_fields) or ("dataset_metadata" in directory_fields):
                # Get directory metadata, directory path as key.
                pathnames = [params["path"]]
                pathnames += [d.pathname for d in matching_subdirs]
                directory_metadata_list = (
                    get_directory_metadata_model()
                    .objects.filter(file_set__dataset_id=dataset, pathname__in=pathnames)
                    .prefetch_related("use_category")
                )
                directory_metadata = {d.pathname: d for d in directory_metadata_list}
                metadata["directory_metadata"] = directory_metadata
        return metadata

    @swagger_auto_schema(responses={200: DirectorySerializer})
    def list(self, request, *args, **kwargs):
        """Directory content view."""
        # Avoid doing actual directory queries for HEAD request
        if request.method == "HEAD":
            return HttpResponse("")

        params = self.query_params
        with cachalot_toggle(enabled=params["pagination"]):
            directories = self.get_directories(params)
            parent_data = {}
            if params.get("include_parent"):
                parent_data = {"directory": self.get_parent_directory(params, directories)}

            # Evaluate all subdirectories into a list so they can be
            # counted and sliced in a single DB query.
            matching_subdirs = self.get_matching_subdirectories(params, directories)
            files = self.get_directory_files(params)

            pagination_data = {}
            if params.get("pagination"):
                paginated = self.paginate(params, matching_subdirs, files)
                matching_subdirs = paginated["directories"]
                files = paginated["files"]
                pagination_data = self.get_pagination_data(request, params, paginated)

            dataset_metadata = self.get_dataset_metadata(params, matching_subdirs, files)

            instance = {
                **parent_data,
                "directories": matching_subdirs,
                "files": files,
            }

            # all directories and files have the same project, pass it through context
            storage = self.get_storage(params)
            serialized_data = DirectorySerializer(
                instance,
                context={
                    "include_nulls": self.include_nulls,
                    "request": self.request,
                    "directory_fields": params.get("directory_fields"),
                    "file_fields": params.get("file_fields"),
                    "count_published": params["count_published"],
                    "storage": storage,
                    **dataset_metadata,  # add file and directory metadata to context
                },
            ).data
            results = serialized_data
            if params.get("pagination"):
                results = {"results": serialized_data}

            return Response({**pagination_data, **results})
