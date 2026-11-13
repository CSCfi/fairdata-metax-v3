import logging
from collections.abc import Iterable
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib.postgres.aggregates import ArrayAgg
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import F, Q, QuerySet, Value
from django.db.models.functions import Concat
from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_filters import OrderingFilter
from django_filters import rest_framework as filters
from drf_yasg.utils import swagger_auto_schema
from rest_framework import exceptions, serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.common.exceptions import ResourceLocked
from apps.common.filters import VerboseChoiceFilter
from apps.common.helpers import (
    cachalot_toggle,
    deduplicate_list,
    get_attr_or_item,
    get_filter_openapi_parameters,
    is_valid_uuid,
)
from apps.common.locks import select_queryset_for_update
from apps.common.serializers import (
    DeleteListReturnValueSerializer,
    FlushQueryParamsSerializer,
)
from apps.common.serializers.fields import CommaSeparatedListField
from apps.common.serializers.serializers import IncludeRemovedQueryParamsSerializer
from apps.common.views import CommonModelViewSet
from apps.core.models.catalog_record import FileSet
from apps.core.serializers.dataset_serializer import DatasetFieldsQueryParamsSerializer
from apps.files.helpers import get_file_metadata_model
from apps.files.models.file import File
from apps.files.models.file_storage import FileStorage
from apps.files.permissions import FilesAccessPolicy
from apps.files.serializers import FileSerializer
from apps.files.serializers.fields import StorageServiceField
from apps.files.serializers.file_bulk_serializer import (
    BulkAction,
    FileBulkReturnValueSerializer,
    FileBulkSerializer,
)
from apps.files.serializers.legacy_files_serializer import LegacyFilesSerializer
from apps.files.signals import pre_files_deleted, sync_files
from apps.files.views.file_pagination import FileOffsetOrCursorPagination

logger = logging.getLogger(__name__)


class FileCommonFilterset(filters.FilterSet):
    """File attribute specific filters for files."""

    filename = filters.CharFilter()
    pathname = filters.CharFilter(method="pathname_filter")

    pathname__startswith = filters.CharFilter(method="pathname_startswith_filter")

    storage_identifier = filters.CharFilter()

    frozen__gt = filters.DateTimeFilter(field_name="frozen", lookup_expr="gt")

    def pathname_filter(self, queryset, name, value):
        return queryset.alias(pathname=Concat("directory_path", "filename")).filter(pathname=value)

    def pathname_startswith_filter(self, queryset, name, value):
        if value.endswith("/"):
            # Filtering by directory path, no need to include filename
            return queryset.filter(directory_path__startswith=value)
        return queryset.alias(pathname=Concat("directory_path", "filename")).filter(
            pathname__startswith=value
        )

    ordering = OrderingFilter(
        fields=(
            "directory_path",
            "filename",
            "id",
            "storage_id",
            "storage_identifier",
            "record_created",
        )
    )

    class Meta:
        model = File
        fields = ()


class FileFilterSet(FileCommonFilterset):
    """Add project and dataset filters to file filterset."""

    csc_project = filters.CharFilter(
        method="filter_noop", field_name="storage__csc_project", max_length=200
    )
    storage_service = VerboseChoiceFilter(
        method="filter_noop",
        field_name="storage__storage_service",
        choices=[(v, v) for v in settings.STORAGE_SERVICE_FILE_STORAGES],
    )

    dataset = filters.UUIDFilter(method="filter_dataset", field_name="file_sets__dataset_id")
    published = filters.BooleanFilter(lookup_expr="isnull", exclude=True)

    def filter_noop(self, queryset, name, value):
        return queryset  # Filter implemented in filter_queryset

    def filter_dataset(self, queryset, name, value):
        # Use fileset instead of file_sets__dataset_id in the query to avoid an extra join.
        # Include storage_id so indexes with storage_id as the leftmost column can be used.
        try:
            file_set = FileSet.objects.get(dataset=value)
            return queryset.filter(file_sets=file_set.id, storage_id=file_set.storage_id)
        except FileSet.DoesNotExist:
            return queryset.none()

    def filter_queryset(self, queryset):
        data = self.form.cleaned_data

        # Filter by storage
        storage_service = data["storage_service"]
        csc_project = data["csc_project"]
        storage_filters = Q()
        if storage_service:
            storage_filters &= Q(storage_service=storage_service)
        if csc_project:
            storage_filters &= Q(csc_project=csc_project)

        if storage_filters:
            storages = FileStorage.objects.filter(storage_filters).order_by()
            storage_ids = list(storages.values_list("id", flat=True))
            queryset = queryset.filter(storage_id__in=storage_ids)

        return super().filter_queryset(queryset)

    class Meta:
        model = File
        fields = ()


class FileDeleteListFilterSet(FileFilterSet):
    """Add project and dataset filters to file filterset."""

    csc_project = filters.CharFilter(
        field_name="storage__csc_project", max_length=200, required=True
    )


class FilesRetrieveQueryParamsSerializer(serializers.Serializer):
    dataset = serializers.UUIDField(required=False)


class FilesDatasetsQueryParamsSerializer(serializers.Serializer):
    relations = serializers.BooleanField(
        default=False, help_text="List dataset relations per file"
    )
    storage_service = StorageServiceField(default=None)


class FileFieldsQueryParamsSerializer(serializers.Serializer):
    fields = CommaSeparatedListField(
        default=None,
        child=serializers.ChoiceField(choices=sorted(FileSerializer().get_fields().keys())),
        help_text=_("Return only specific file fields."),
    )


class FilesDatasetsBodySerializer(serializers.ListSerializer):
    child = serializers.CharField()


class BaseFileViewSet(CommonModelViewSet):
    """Basic read-only files view."""

    # Allow to select paginator by setting pagination_type to "offset" or "cursor".
    # For cursor pagination, record_created is always needed in the queryset.
    pagination_class = FileOffsetOrCursorPagination

    serializer_class = FileSerializer
    filterset_class = FileFilterSet
    filter_actions = ["list", "destroy_list"]
    http_method_names = ["get", "head"]
    queryset = File.available_objects
    queryset_include_removed = File.all_objects
    access_policy: FilesAccessPolicy = FilesAccessPolicy

    # Query serializer info for query_params and swagger generation
    query_serializers = [
        {
            "class": IncludeRemovedQueryParamsSerializer,
            "actions": ["list", "retrieve"],
        },
        {
            "class": FileFieldsQueryParamsSerializer,
            "actions": ["list"],
        },
    ]

    @classmethod
    def get_fast_fields(cls) -> set[str]:
        """Return serializer fields supported when listing files using queryset.value()."""
        # Determine which serializer fields map directly to a non-relation field of File
        serializer_fields = set(FileSerializer().get_fields())
        concrete_nonrelations = {f.name for f in File._meta.fields if not f.is_relation}
        fast_fields = serializer_fields & concrete_nonrelations

        # Storage fields and pathname are handled separately
        fast_fields |= {"storage_service", "csc_project", "pathname"}
        return fast_fields

    def get_queryset(self):
        queryset = self.queryset
        if self.query_params.get("include_removed"):
            queryset = self.queryset_include_removed

        queryset = queryset.prefetch_related(
            "storage",
            "characteristics",
            "characteristics__file_format_version",
            "pas_compatible_file",
            "non_pas_compatible_file",
        )

        if fields := self.query_params.get("fields"):
            # When all requested fields are supported here, use queryset.values() to
            # request only needed fields and avoid instantiating Django objects.
            # FileSerializer supports both File objects and dicts in to_representation.
            fast_fields = self.get_fast_fields()
            if all(field in fast_fields for field in fields):
                queryset.prefetch_related(None)
                if "pathname" in fields:
                    queryset = queryset.annotate(pathname=Concat("directory_path", "filename"))
                if "csc_project" in fields:
                    queryset = queryset.annotate(csc_project=F("storage__csc_project"))

                # Ensure id and storage_service are always present since FileSerializer needs them
                queryset = queryset.annotate(storage_service=F("storage__storage_service"))
                extra_fields = ["storage_service", "id"]
                if self.paginator.pagination_type == "cursor":
                    extra_fields.append("record_created")  # Needed by cursor pagination
                queryset = queryset.values(*fields, *extra_fields)

        return self.access_policy.scope_queryset(
            self.request, queryset, dataset_id=self.get_dataset_id()
        )

    def enforce_authenticated_or_dataset_id(self):
        """Raise error when user is not authenticated and dataset param is not set.

        Unauthenticated users don't have csc_projects so they can only see
        files of public datasets, and cannot access any files if dataset is not set.
        """
        if not (self.request.user.is_authenticated or self.get_dataset_id()):
            raise exceptions.PermissionDenied(
                detail="Authentication is required, "
                "or you must specify a public dataset in the request."
            )

    @property
    def paginator(self):
        """The paginator instance associated with the view."""
        # Modified to include request in the paginator init
        if not hasattr(self, "_paginator"):
            self._paginator = self.pagination_class(self.request)
        return self._paginator

    def list(self, request, *args, **kwargs):
        self.enforce_authenticated_or_dataset_id()
        pagination_enabled = self.paginator.pagination_enabled(request)

        # Avoid doing actual file queries for HEAD request
        if request.method == "HEAD":
            return HttpResponse("")

        with cachalot_toggle(pagination_enabled):
            return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        self.enforce_authenticated_or_dataset_id()
        return super().retrieve(request, *args, **kwargs)

    def get_serializer(self, instance=None, *args, **kwargs):
        """Modified get_serializer that passes instance to get_serializer_context."""
        serializer_class = self.get_serializer_class()
        kwargs.setdefault("context", self.get_serializer_context(instance))
        if fields := self.query_params.get("fields"):
            kwargs["only_fields"] = fields  # Allow listing only specific fields
        return serializer_class(instance, *args, **kwargs)

    def get_dataset_id(self) -> str | None:
        """Get dataset id from kwargs (i.e. from url) or query parameters."""
        dataset_id = self.kwargs.get("dataset_id")
        if not dataset_id and self.request:
            dataset_id = forms.CharField(required=False).clean(
                self.request.query_params.get("dataset")
            )
        if dataset_id and not is_valid_uuid(dataset_id):
            raise exceptions.ValidationError({"dataset": f"'{dataset_id}' is not a valid UUID."})
        return dataset_id

    def get_serializer_context(self, instance):
        """Add dataset file metadata to serializer context when listing files."""
        context = super().get_serializer_context()
        if self.request and self.request.method != "GET":
            return context

        # Get dataset_metadata for files if dataset is set
        dataset_id = self.get_dataset_id()
        fields = self.query_params.get("fields")
        if fields and "dataset_metadata" not in fields:
            dataset_id = None  # Avoid querying for dataset_metadata when not needed
        if dataset_id:
            # Convert single instance to list
            files = instance
            if not (isinstance(files, (list, QuerySet))):
                files = [files]

            # Get file metadata objects as dict by file id
            file_ids = [get_attr_or_item(f, "id") for f in files]
            file_metadata = (
                get_file_metadata_model()
                .objects.filter(file_set__dataset_id=dataset_id)
                .order_by()
                .prefetch_related("file_type")
                .order_by()
                .distinct("file_id")
                .in_bulk(file_ids, field_name="file_id")
            )
            context["file_metadata"] = file_metadata
        return context


class FileBulkQuerySerializer(serializers.Serializer):
    ignore_errors = serializers.BooleanField(
        default=False, help_text=_("Commit changes and return 200 even if there are errors.")
    )


bulk_response_schemas = {
    200: FileBulkReturnValueSerializer(),
    207: FileBulkReturnValueSerializer(),
    400: FileBulkReturnValueSerializer(),
}


class FileViewSet(BaseFileViewSet):
    http_method_names = ["get", "post", "patch", "put", "delete", "head"]

    # TODO: Restore files action (=convert removed files to "not removed", should not undeprecate datasets)

    query_serializers = BaseFileViewSet.query_serializers + [
        {
            "class": FilesRetrieveQueryParamsSerializer,
            "actions": ["retrieve"],
        },
        {
            "class": FilesDatasetsQueryParamsSerializer,
            "actions": ["datasets"],
        },
        {
            "class": DatasetFieldsQueryParamsSerializer,
            "actions": ["datasets"],
        },
        {
            "class": FileBulkQuerySerializer,
            "actions": ["post_many", "patch_many", "put_many", "delete_many"],
        },
        {"class": FlushQueryParamsSerializer, "actions": ["destroy_list"]},
    ]

    @property
    def filterset_class(self):
        if self.action == "destroy_list":
            # DELETE on list requires project to be set
            return FileDeleteListFilterSet
        else:
            return FileFilterSet

    def _get_serialized_datasets_from_ids(
        self, ids: Iterable[UUID], fields: list[str], by_id=False
    ) -> list[dict] | dict[UUID, dict]:
        """Return serialized datasets for given list of dataset ids.

        When by_id is enabled, return dict of dataset id -> serialized dataset."""
        from apps.core.cache import DatasetSerializerCache
        from apps.core.models import Dataset
        from apps.core.serializers import DatasetSerializer

        # DatasetSerializer expects view and request in context,
        # so we create dummy objects containing the required attributes.
        class DummyView:
            query_params = {"fields": fields}

        class DummyRequest:
            user = self.request.user

        # Fetch datasets and reorder them to be in the same order as ids.
        # Assumes all requested datasets exist.
        id_list = list(ids)
        datasets_by_id = Dataset.objects.filter(id__in=id_list).in_bulk()
        datasets = [datasets_by_id[_id] for _id in id_list]

        serializer_cache = DatasetSerializerCache(datasets, autocommit=True)
        list_serializer = DatasetSerializer(
            instance=datasets,
            context={
                "view": DummyView(),
                "request": DummyRequest(),
                "include_nulls": self.include_nulls,
            },
            cache=serializer_cache,
            many=True,
        )
        dataset_serializer = list_serializer.child
        dataset_serializer.apply_partial_prefetch(
            datasets, prefetches=Dataset.common_prefetch_fields
        )
        serialized_datasets = list_serializer.data
        if by_id:  # Create (id, dict) tuples and convert them to mapping id->dict
            return dict(zip(id_list, serialized_datasets))
        return serialized_datasets

    @swagger_auto_schema(
        request_body=FilesDatasetsBodySerializer,
    )
    @action(detail=False, methods=["post"])
    def datasets(self, request):
        """Return active datasets belonging to files.

        Only datasets that are not deprecated or removed are returned.

        The request body should contain an array of file identifiers.
        By default, the file identifiers are internal Metax `id` values.
        If `storage_service` is set, the identifiers are `storage_identifier`
        values specific to that storage service. The file identifiers in
        the response will be of the same type as the input identifiers.

        `relations=false` (default): Return list of dataset ids.

        `relations=true`: Return object with a list of dataset ids
        for each file identifier. Files with no datasets are omitted.

        `storage_service`: List only files in specific storage service, and
        use `storage_identifier` as file identifier in both input and output.

        `fields`: When set, instead of returning identifiers, return objects containing
        specified dataset fields.

        POST is used instead of GET because of query parameter length limitations for GET requests.
        """
        params = self.query_params
        relations: bool = params["relations"]
        fields = params.get("fields")

        body_serializer = FilesDatasetsBodySerializer(data=self.request.data)
        body_serializer.is_valid(raise_exception=True)
        ids = body_serializer.validated_data

        # File identifiers are metax internal ids unless storage_service is defined
        file_id_type = "id"

        # Allow limiting results to specific storage_service
        storage_filter = Q()
        if storage_service := params["storage_service"]:
            file_id_type = "storage_identifier"
            storage_filter = Q(storage__storage_service=storage_service)

        try:
            if relations:
                # Return dict of file ids -> list of dataset ids
                file_id_filter = Q(**{f"{file_id_type}__in": ids})
                queryset = File.objects.filter(
                    file_id_filter, storage_filter, file_sets__isnull=False
                ).values(key=F(file_id_type))
                queryset = queryset.annotate(
                    values=ArrayAgg(  # Values is a list of dataset ids for a file
                        "file_sets__dataset_id",
                        filter=Q(
                            file_sets__dataset__deprecated__isnull=True,
                            file_sets__dataset__removed__isnull=True,
                        ),
                        default=Value(None),
                    )
                )

                if not fields:
                    return Response(
                        {str(v["key"]): v["values"] for v in queryset if v["values"] is not None}
                    )

                # Fields requested, so we convert the lists of dataset ids to lists of dataset dicts
                dataset_ids = deduplicate_list(_id for file in queryset for _id in file["values"])
                serialized_datasets_by_id = self._get_serialized_datasets_from_ids(
                    dataset_ids, fields, by_id=True
                )
                return Response(
                    {
                        str(v["key"]): [serialized_datasets_by_id[_id] for _id in v["values"]]
                        for v in queryset
                        if v["values"] is not None
                    }
                )

            else:
                # Return list of dataset ids
                file_id_filter = Q(**{f"files__{file_id_type}__in": ids})
                file_set_model = File.file_sets.rel.related_model
                queryset = (
                    file_set_model.objects.filter(
                        file_id_filter,
                        storage_filter,
                        dataset__deprecated__isnull=True,
                        dataset__removed__isnull=True,
                    )
                    .values_list("dataset__id", flat=True)
                    .distinct()
                )

                if fields:
                    return Response(self._get_serialized_datasets_from_ids(queryset, fields))
                return Response(queryset)

        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages)  # avoid 500 from invalid uuid

    def bulk_action(self, files, action):
        ignore_errors = self.query_params["ignore_errors"]
        serializer = FileBulkSerializer(
            data=files,
            action=action,
            ignore_errors=ignore_errors,
            context={"request": self.request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        status = 200
        if serializer.data.get("failed"):
            if serializer.data.get("success"):
                status = 207  # Multi-status, both successes and failures
            else:
                status = 400  # Everything failed

        if serializer.instance:
            sync_files.send(sender=File, actions=serializer.instance)

        return Response(serializer.data, status=status)

    @swagger_auto_schema(
        request_body=FileBulkSerializer(action=BulkAction.INSERT),
        responses=bulk_response_schemas,
    )
    @action(detail=False, methods=["post"], url_path="post-many")
    def post_many(self, request):
        return self.bulk_action(request.data, action=BulkAction.INSERT)

    @swagger_auto_schema(
        request_body=FileBulkSerializer(action=BulkAction.UPDATE),
        responses=bulk_response_schemas,
    )
    @action(detail=False, methods=["post"], url_path="patch-many")
    def patch_many(self, request):
        return self.bulk_action(request.data, action=BulkAction.UPDATE)

    @swagger_auto_schema(
        request_body=FileBulkSerializer(action=BulkAction.UPSERT),
        responses=bulk_response_schemas,
    )
    @action(detail=False, methods=["post"], url_path="put-many")
    def put_many(self, request):
        return self.bulk_action(request.data, action=BulkAction.UPSERT)

    @swagger_auto_schema(
        request_body=FileBulkSerializer(action=BulkAction.DELETE),
        responses=bulk_response_schemas,
    )
    @action(detail=False, methods=["post"], url_path="delete-many")
    def delete_many(self, request):
        return self.bulk_action(request.data, action=BulkAction.DELETE)

    @swagger_auto_schema(
        operation_id="v3_files_delete_list",
        manual_parameters=get_filter_openapi_parameters(FileDeleteListFilterSet),
        responses={200: DeleteListReturnValueSerializer()},
    )
    def destroy_list(self, request):
        """Delete files matching query parameters.

        The `csc_project` parameter is required. If no `storage_service` is defined,
        matching files from all storage services are deleted.

        By default the files are flagged as removed.
        When flush is enabled, the files are removed from the database.
        """

        flush = self.query_params["flush"]
        queryset: QuerySet
        if flush:
            queryset = File.all_objects
        else:
            queryset = File.available_objects
        queryset = self.filter_queryset(queryset)

        count = queryset.count()
        if count > 0:
            if lock_reasons := File.get_lock_reasons_for_queryset(request.user, queryset):
                raise ResourceLocked(
                    detail=f"Delete aborted due to {len(lock_reasons)} locked files."
                )

            pre_files_deleted.send(sender=File, queryset=queryset)
            files_to_sync = None
            now = timezone.now()
            if not request.user.is_v2_migration:
                # Collect files before they are potentially deleted from DB
                files_to_sync = list(queryset.all())

            queryset.delete()
            if files_to_sync:
                # Sync removals to V2.
                # Flush is not currently implemented in sync,
                # soft delete is used instead.
                if not flush:
                    # When not flushing, get removal timestamp from
                    # first removed file and use it for all files.
                    first = files_to_sync[0]
                    first.refresh_from_db()
                    now = first.removed

                for file in files_to_sync:
                    file.removed = now
                sync_files.send(
                    sender=File,
                    actions=[
                        {"action": BulkAction.DELETE, "object": file} for file in files_to_sync
                    ],
                )
        return Response(DeleteListReturnValueSerializer(instance={"count": count}).data, 200)

    def _lock_file(self, file: File):
        """Lock file for update."""
        try:
            select_queryset_for_update(
                File.objects.filter(id=file.id).values("id"),
                timeout=settings.FILE_LOCK_TIMEOUT,
            )
        except ResourceLocked as err:
            err.detail = "The file is locked for update by another request."
            raise

    def perform_create(self, serializer):
        super().perform_create(serializer)
        sync_files.send(
            sender=File,
            actions=[{"action": BulkAction.INSERT, "object": serializer.instance}],
        )

    def perform_update(self, serializer):
        self._lock_file(serializer.instance)
        super().perform_update(serializer)
        sync_files.send(
            sender=File,
            actions=[{"action": BulkAction.UPDATE, "object": serializer.instance}],
        )

    def perform_destroy(self, instance):
        self._lock_file(instance)
        pre_files_deleted.send(sender=File, queryset=File.objects.filter(id=instance.id))
        super().perform_destroy(instance)
        sync_files.send(
            sender=File,
            actions=[{"action": BulkAction.DELETE, "object": instance}],
        )

    @swagger_auto_schema(request_body=LegacyFilesSerializer())
    @action(detail=False, methods=["post"], url_path="from-legacy")
    def from_legacy(self, request):
        serializer = LegacyFilesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        counts = serializer.save()
        return Response(counts.__dict__, status=200)
