# This file is part of the Metax API service
#
# Copyright 2017-2023 Ministry of Education and Culture, Finland
#
# :author: CSC - IT Center for Science Ltd., Espoo Finland <servicedesk@csc.fi>
# :license: MIT
import logging
from typing import List, Optional

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.settings import api_settings
from watson.search import skip_index_update
from django.db.models import prefetch_related_objects

from apps.cache.serializer_cache import SerializerCacheSerializer
from apps.common.serializers import (
    CommonListSerializer,
    CommonModelSerializer,
    CommonNestedModelSerializer,
    OneOf,
)
from apps.common.serializers.fields import (
    CommaSeparatedListField,
    ConstantField,
    ListValidChoicesField,
    NoopField,
    handle_private_emails,
)
from apps.common.helpers import get_attr_or_item, omit_none
from apps.core.models.access_rights import AccessTypeChoices
from apps.core.helpers import clean_pid
from apps.core.models import DataCatalog, Dataset
from apps.core.models.catalog_record.data_sensitivity import DatasetSensitivityRationale
from apps.core.models.catalog_record.dataset_index import DatasetIndexEntry
from apps.core.models.concepts import FieldOfScience, Language, ResearchInfra, Theme
from apps.core.models.preservation import Preservation
from apps.core.models.data_catalog import GeneratedPIDType
from apps.core.serializers.common_serializers import (
    AccessRightsModelSerializer,
    OtherIdentifierModelSerializer,
    RemoteResourceSerializer,
    TemporalModelSerializer,
)
from apps.core.serializers.concept_serializers import SpatialModelSerializer
from apps.core.serializers.data_catalog_serializer import DataCatalogModelSerializer
from apps.core.serializers.dataset_actor_serializers import DatasetActorSerializer
from apps.core.serializers.dataset_allowed_actions import DatasetAllowedActionsSerializer
from apps.core.serializers.dataset_metrics_serializer import DatasetMetricsSerializer
from apps.core.serializers.dataset_user_roles import DatasetUserRolesSerializer
from apps.core.serializers.metadata_provider_serializer import MetadataProviderModelSerializer
from apps.core.serializers.preservation_serializers import (
    PreservationModelSerializer,
    ReadyForPASModelSerializer,
)
from apps.core.serializers.project_serializer import ProjectModelSerializer
from apps.core.serializers.dataset_sensitivity_serializer import DatasetDataSensitivitySerializer
from apps.core.serializers.dataset_schema_extension_serializer import (
    DatasetSchemaExtensionSerializer,
)
from apps.core.models import SchemaExtensionFieldValue

# for preventing circular import, using submodule instead of apps.core.serializers
from apps.core.serializers.provenance_serializers import ProvenanceModelSerializer
from apps.core.serializers.relation_serializers import EntityRelationSerializer
from apps.users.models import MetaxUser

from .dataset_files_serializer import FileSetSerializer

logger = logging.getLogger(__name__)


MISSING = object()


class VersionSerializer(CommonModelSerializer):
    version = serializers.IntegerField(source="version_number", read_only=True)
    preservation = PreservationModelSerializer()

    # Fields only shown when in query_params.extra_version_fields
    optional_fields = {"preservation"}

    class Meta:
        model = Dataset
        fields = [
            "id",
            "title",
            "persistent_identifier",
            "state",
            "created",
            "removed",
            "deprecated",
            "next_draft",
            "draft_of",
            "version",
            "preservation",
        ]
        list_serializer_class = CommonListSerializer

    @property
    def extra_version_fields(self) -> set:
        query_params = getattr(self.context.get("view"), "query_params", {})
        return query_params.get("extra_version_fields", set())

    @property
    def omitted_fields(self) -> set:
        if extra_fields := self.extra_version_fields:
            return self.optional_fields - set(extra_fields)
        return self.optional_fields

    @property
    def _readable_fields(self):
        # Omit optional fields not in extra_version_fields
        if omitted_fields := self.omitted_fields:
            return [
                field
                for field in super()._readable_fields
                if field.field_name not in omitted_fields
            ]
        return super()._readable_fields

    def get_version(self, instance):
        return instance.version_number

    def to_representation(self, instance):
        ret = super().to_representation(instance)

        if not instance.has_permission_to_see_drafts(self.context["request"].user):
            ret.pop("next_draft", None)
            ret.pop("draft_of", None)

        return ret


class LinkedDraftSerializer(CommonNestedModelSerializer):
    class Meta:
        model = Dataset
        fields = (
            "id",
            "persistent_identifier",
            "created",
            "modified",
            "title",
            "cumulative_state",
        )
        read_only_fields = fields


class DatasetListSerializer(CommonListSerializer):

    def collect_pids(self, data: List[Dataset]):
        """Collect persistent identifiers used in dataset relations."""
        pids = set()
        for dataset in data:
            # Relations and other_identifiers should be prefetched
            for relation in dataset.relation.all():
                if pid := relation.entity.entity_identifier:
                    pids.add(clean_pid(pid))
            for oi in dataset.other_identifiers.all():
                if pid := oi.notation:
                    pids.add(clean_pid(pid))
        return pids

    def map_pids_to_datasets(self, data):
        """Save mapping of persistent_identifier to dataset id to serializer context."""
        pids = self.collect_pids(data)
        pids_ids = Dataset.available_objects.filter(
            persistent_identifier__in=pids, state=Dataset.StateChoices.PUBLISHED
        ).values_list("persistent_identifier", "id")
        mapping = {}
        for pid, id in pids_ids:
            mapping.setdefault(pid, []).append(id)
        self.context["datasets_by_pid"] = mapping

    def to_representation(self, data):
        self.map_pids_to_datasets(data)
        return super().to_representation(data)


class IncludeDatasetUserRolesQueryParamsSerializer(serializers.Serializer):
    include_user_roles = serializers.BooleanField(
        default=False,
        help_text="Enable to include user roles in the response.",
    )


class DatasetSerializer(CommonNestedModelSerializer, SerializerCacheSerializer):
    metadata_repository = ConstantField(value="Fairdata")
    access_rights = AccessRightsModelSerializer(required=False, allow_null=True, many=False)
    field_of_science = FieldOfScience.get_serializer_field(required=False, many=True)
    infrastructure = ResearchInfra.get_serializer_field(required=False, many=True)
    actors = DatasetActorSerializer(required=False, many=True)
    fileset = FileSetSerializer(required=False, source="file_set", allow_null=True)
    remote_resources = RemoteResourceSerializer(many=True, required=False, lazy=True)
    language = Language.get_serializer_field(required=False, many=True)
    metadata_owner = MetadataProviderModelSerializer(required=False)
    other_identifiers = OtherIdentifierModelSerializer(required=False, many=True)
    theme = Theme.get_serializer_field(required=False, many=True)
    spatial = SpatialModelSerializer(required=False, many=True, lazy=True)
    temporal = TemporalModelSerializer(required=False, many=True, lazy=True)
    relation = EntityRelationSerializer(required=False, many=True)
    preservation = PreservationModelSerializer(required=False, many=False)
    data_sensitivity = DatasetDataSensitivitySerializer(source="*", required=False)
    provenance = ProvenanceModelSerializer(required=False, many=True, lazy=True)
    projects = ProjectModelSerializer(required=False, many=True)
    dataset_versions = serializers.SerializerMethodField()
    allowed_actions = DatasetAllowedActionsSerializer(read_only=True, source="*")
    user_roles = DatasetUserRolesSerializer(read_only=True, source="*")
    created = serializers.DateTimeField(required=False, read_only=False)
    modified = serializers.DateTimeField(required=False, read_only=False)
    next_draft = LinkedDraftSerializer(read_only=True)
    draft_of = LinkedDraftSerializer(read_only=True)
    version = serializers.IntegerField(source="version_number", read_only=True)
    metrics = DatasetMetricsSerializer(read_only=True)  # Included when include_metrics=true
    pid_type = NoopField(help_text="No longer in use. Replaced by generate_pid_on_publish.")
    generate_pid_on_publish = ListValidChoicesField(
        choices=GeneratedPIDType.choices, required=False, allow_null=True
    )
    pid_generated_by_fairdata = serializers.BooleanField(read_only=True)
    ready_for_pas = ReadyForPASModelSerializer(read_only=True)
    schema_extension = DatasetSchemaExtensionSerializer(
        source="*", required=False, allow_null=True
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.versions_serializer = VersionSerializer(
            many=True
        )  # Avoid initing VersionSerializer multiple times

    def can_view_drafts(self, instance) -> bool:
        """Return true if user can see drafts related to an instance they can see."""
        return (
            instance.state == Dataset.StateChoices.DRAFT
            or instance.has_permission_to_see_drafts(self.context["request"].user)
        )

    def can_view_data_sensitivity(self) -> bool:
        """
        Determine if user has permission to view data sensitivity
        information
        """
        user = self.context["request"].user

        if user.is_superuser:
            return True
        if not user.is_authenticated:
            return False

        return user.is_pas_service

    def get_version(self, instance):
        return instance.version_number

    def get_dataset_versions(self, instance):
        if version_set := instance.dataset_versions:
            # Use prefetched results stored in _datasets when available
            versions = getattr(version_set, "_datasets", None)
            if versions is None:
                extra_fields = list(self.versions_serializer.child.extra_version_fields)
                versions = (
                    version_set.datasets(manager="all_objects")
                    .order_by("-dataset_versions_order")
                    .prefetch_related(
                        *Dataset.get_versions_prefetch_fields(extra_fields=extra_fields)
                    )
                )

            has_drafts = any(
                dataset for dataset in versions if dataset.state != Dataset.StateChoices.PUBLISHED
            )
            if has_drafts and not self.can_view_drafts(instance):
                versions = [
                    dataset
                    for dataset in versions
                    if dataset.state == Dataset.StateChoices.PUBLISHED
                ]

            self.versions_serializer._context = self.context
            return self.versions_serializer.to_representation(versions)

    # Fields that should be left unchanged when omitted from PUT
    no_put_default_fields = {
        "id",
        "state",
        "metadata_owner",
        "cumulative_state",
    }

    def apply_partial_prefetch(self, datasets: List[Dataset], prefetches: list):
        """Prefetch related objects with support for partial prefetch for cached datasets.

        If any datasets are in the serialized datasets cache, only uncached relations
        are prefetched for them. Other relations are assumed do be in the cache.
        """
        values = {}
        if cache := self.cache:
            values = cache.values
        uncached_datasets = [d for d in datasets if d.id not in values]
        cached_datasets = [d for d in datasets if d.id in values]

        # Do normal prefetch for datasets not in cache
        prefetch_related_objects(uncached_datasets, *prefetches)

        # For cached datasets, prefetch only uncached relations, e.g. draft_of, other_identifiers
        cached_fields = set(self.get_cached_field_sources())
        partial_prefetches = []  # Prefetches that are not in cached_fields
        for prefetch in prefetches:
            if type(prefetch) is str:
                prefix = prefetch.split("__", 1)[0]
                if prefix in cached_fields:
                    continue
            partial_prefetches.append(prefetch)

        prefetch_related_objects(cached_datasets, *partial_prefetches)

        # Mark datasets as having been prefetched so
        # dataset.ensure_prefetch() won't trigger another prefetch
        for dataset in cached_datasets:
            dataset.is_prefetched = True
        for dataset in uncached_datasets:
            dataset.is_prefetched = True

    def get_fields(self):
        fields = super().get_fields()
        view = self.context.get("view")
        query_params = getattr(view, "query_params", {})
        if not query_params.get("include_allowed_actions"):
            fields.pop("allowed_actions", None)
        if not query_params.get("include_metrics"):
            fields.pop("metrics", None)
        if not query_params.get("include_user_roles"):
            fields.pop("user_roles", None)
        return fields

    def save(self, **kwargs):
        if self.instance:
            if (
                "state" in self._validated_data
                and self._validated_data["state"] != self.instance.state
            ):
                raise serializers.ValidationError(
                    {"state": "Value cannot be changed directly for an existing dataset."}
                )

        # If missing, assign metadata owner with metadata_owner.save()
        if not (self.instance and self.instance.metadata_owner):
            # Nested serializer is not called with None,
            # so use {} as "empty" value.
            if not self._validated_data.get("metadata_owner"):
                self._validated_data["metadata_owner"] = {}
        instance = super().save(**kwargs)
        # Only sync EAV rows when the request actually touched schema_extension fields.
        # If neither key is in validated_data, DRF skipped the field entirely (SkipField),
        # meaning the schema extension was not part of this request and the rows are already correct.
        if (
            "schema_extension" in self._validated_data
            or "schema_extension_data" in self._validated_data
        ):
            SchemaExtensionFieldValue.objects.sync_for_dataset(instance)
        instance.update_index()
        return instance

    def omit_pid_fields(self, instance: Dataset, ret: dict):
        if instance.persistent_identifier:
            ret.pop("generate_pid_on_publish", None)
        else:
            ret.pop("pid_generated_by_fairdata", None)

    def handle_owner_user(self, instance: Dataset, ret: dict):
        """Show dataset owner user if request user has editing permission."""
        has_edit_permission = instance.has_permission_to_edit(self.context["request"].user)
        metadata_owner = ret.get("metadata_owner")
        if metadata_owner and "user" in metadata_owner:
            if has_edit_permission:
                metadata_owner["user"] = metadata_owner["user"].value
            else:
                metadata_owner.pop("user")

        ready_for_pas = ret.get("ready_for_pas")
        if ready_for_pas and ready_for_pas.get("approver"):
            if has_edit_permission:
                ready_for_pas["approver"] = ready_for_pas["approver"].value
            else:
                ready_for_pas.pop("approver")

    def handle_access_rights_private_fields(self, instance: Dataset, ret: dict):
        access_rights = ret.get("access_rights")
        if not access_rights:
            return

        field = "data_access_reviewer_instructions"
        if access_rights.get(field):
            has_edit_permission = instance.has_permission_to_edit(self.context["request"].user)
            if has_edit_permission:
                access_rights[field] = access_rights[field].value
            else:
                access_rights.pop(field)

    def to_representation(self, instance: Dataset):
        include_nulls = self.context.pop("include_nulls", False)
        self.context["include_nulls"] = True
        instance.ensure_prefetch()
        request = self.context["request"]
        ret = super().to_representation(instance)

        # Drafts should be hidden from users without access to them
        if not self.can_view_drafts(instance):
            ret.pop("draft_revision", None)
            ret.pop("next_draft", None)
            ret.pop("draft_of", None)

        # Data sensitivity should be hidden from non-PAS users
        if not self.can_view_data_sensitivity():
            ret.pop("data_sensitivity", None)

        has_emails = self.context.pop("has_emails", False)

        # Save to serializer cache
        if cache := self.cache:
            if value_context := cache.get_value_context(instance):
                has_emails = has_emails or value_context.get("has_emails", False)
            cache.set_value(
                instance, ret, value_context={"has_emails": has_emails}, only_if_modified=True
            )

        view = self.context["view"]
        if view.query_params.get("expand_catalog") and instance.data_catalog:
            ret["data_catalog"] = DataCatalogModelSerializer(
                instance.data_catalog, context={"request": request}
            ).data

        if fields := view.query_params.get("fields"):
            not_found = [field for field in fields if field not in self.fields]
            if len(not_found):
                raise serializers.ValidationError(
                    {"fields": f"Fields not found in dataset: {','.join(not_found)}"}
                )
            ret = {k: v for k, v in ret.items() if k in fields}

        self.omit_pid_fields(instance, ret)
        self.handle_owner_user(instance, ret)
        if (
            view.query_params.get("expand_user")
            and instance.has_permission_to_edit(request.user)
            and ret.get("metadata_owner")
            and "user" in ret["metadata_owner"]
        ):
            ret["metadata_owner"]["user"] = ExpandedMetadataOwnerUserSerializer(
                instance.metadata_owner.user, context={"request": request}
            ).data
        self.handle_access_rights_private_fields(instance, ret)

        if has_emails:
            # Handle email values. Copies dicts and lists to avoid accidentally modifying
            # data that has not yet been committed to cache.
            handle_private_emails(
                ret,
                show_emails=instance.has_permission_to_edit(request.user),
                ignore_fields={  # These fields should not contain PrivateEmailValue objects
                    "access_rights",
                    "api_version",
                    "created",
                    "cumulative_state",
                    "data_catalog",
                    "infrastructure",
                    "dataset_versions",
                    "description",
                    "field_of_science",
                    "fileset",
                    "id",
                    "issued",
                    "keyword",
                    "language",
                    "metadata_owner",
                    "metadata_repository",
                    "modified",
                    "other_identifiers",
                    "persistent_identifier",
                    "published_revision",
                    "relation",
                    "remote_resources",
                    "spatial",
                    "state",
                    "temporal",
                    "theme",
                    "user_roles",
                    "title",
                    "version",
                },
            )

        if not include_nulls:
            ret = omit_none(ret, recurse=True)

        self.context["include_nulls"] = include_nulls
        return ret

    class Meta:
        model = Dataset
        read_only_fields = (
            "created",
            "cumulation_started",
            "cumulation_ended",
            "last_cumulative_addition",
            "deprecated",
            "removed",
            "modified",
            "dataset_versions",
            "published_revision",
            "draft_revision",
            "allowed_actions",
            "draft_of",
            "next_draft",
            "version",
            "api_version",
            "metadata_repository",
            "metrics",
            "user_roles",
            "record_created",
            "record_modified",
        )
        fields = (
            "id",  # read only
            "access_rights",
            "actors",
            "bibliographic_citation",
            "cumulative_state",
            "data_catalog",
            "data_sensitivity",
            "description",
            "field_of_science",
            "fileset",
            "generate_pid_on_publish",
            "infrastructure",
            "issued",
            "keyword",
            "language",
            "metadata_owner",
            "other_identifiers",
            "persistent_identifier",
            "pid_generated_by_fairdata",  # read only
            "pid_type",  # deprecated
            "preservation",
            "projects",
            "provenance",
            "ready_for_pas",
            "relation",
            "remote_resources",
            "schema_extension",
            "spatial",
            "state",
            "temporal",
            "theme",
            "title",
            *read_only_fields,
        )
        # Fields only writable by PAS
        pas_only_fields = (
            # data_sensitivity
            "is_sensitive",
            "rationales",
            "preservation",
        )
        list_serializer_class = DatasetListSerializer

    def _validate_timestamps(self, data, errors):
        _now = timezone.now()

        if "modified" in data and data["modified"] > _now:
            errors["modified"] = "Timestamp cannot be in the future"
        if "created" in data and data["created"] > _now:
            errors["created"] = "Timestamp cannot be in the future"

        if self.context["request"].method == "POST":
            if data["modified"] < data["created"]:
                errors["timestamps"] = "Date modified earlier than date created"

        elif self.context["request"].method in {"PUT", "PATCH"}:
            data["created"] = self.instance.created
            if "modified" in data and data["modified"] < data["created"].replace(microsecond=0):
                errors["timestamps"] = "Date modified earlier than date created"
        return errors

    def _validate_data(self, data, errors):
        """Check data constraints."""
        existing_fileset = None
        existing_remote_resources = None
        if self.instance:
            existing_fileset = getattr(self.instance, "file_set", None)
            existing_remote_resources = self.instance.remote_resources.all()
        _user = self.context["request"].user

        # If PAS fields provided for writing, check PAS permission
        found_pas_fields = set(self.Meta.pas_only_fields) & set(data.keys())
        for field_name in found_pas_fields:
            has_pas_rights = _user.is_superuser or _user.is_pas_service

            field_value = data.get(field_name, None)
            if field_value is not None and not has_pas_rights:
                errors[field_name] = f"Only PAS users are allowed to set {field_name}"

        fileset = data.get("file_set", existing_fileset)
        remote_resources = data.get("remote_resources", existing_remote_resources)
        if fileset and remote_resources:
            errors[api_settings.NON_FIELD_ERRORS_KEY] = (
                "Cannot have files and remote resources in the same dataset."
            )
        return errors

    @classmethod
    def validate_new_catalog(
        cls, dataset: Optional[Dataset], new_data_catalog: Optional[DataCatalog] = None
    ):
        old_catalog = None
        if dataset:  # Omit dataset to indicate creating new dataset
            old_catalog = dataset.data_catalog

        if old_catalog and old_catalog != new_data_catalog:
            raise serializers.ValidationError({"data_catalog": "Cannot change data catalog."})

    @classmethod
    def validate_new_pid(
        cls,
        dataset: Optional["Dataset"],
        new_pid: Optional[str] = None,
        new_data_catalog: Optional[DataCatalog] = None,
    ):
        """Validate that user-provided persistent_identifier is allowed for dataset."""
        msg = None
        data_catalog = new_data_catalog
        old_pid = None
        if dataset:  # Omit dataset to indicate creating new dataset
            old_pid = dataset.persistent_identifier
            data_catalog = data_catalog or dataset.data_catalog

        if new_pid == old_pid:
            return  # No change, no need to validate new value

        if data_catalog and not data_catalog.allow_external_pid:
            msg = "Assigning user-defined PID is not supported by the catalog."

        if dataset:
            if dataset.pid_generated_by_fairdata:
                msg = "Changing generated PID is not allowed."
            elif dataset.generate_pid_on_publish:
                msg = "Cannot assign user-defined PID when using generate_pid_on_publish."

        # PIDs starting wih draft: are reserved for "draft_of" draft datasets
        if new_pid and new_pid.startswith("draft:"):
            msg = "Cannot assign draft PID."

        if msg:
            raise serializers.ValidationError({"persistent_identifier": msg})

    @classmethod
    def validate_new_data_sensitivity(
        cls,
        dataset: Optional["Dataset"],
        new_is_sensitive: Optional[bool] = None,
        new_rationales: Optional[list[dict] | models.QuerySet] = None,
        new_preservation: Optional[Preservation] = None,
    ):
        """
        Validate that new data sensitivity and the corresponding contract are
        consistent:

        * if dataset is sensitive, contract must be sensitive as well
        * any rationales listed in dataset must be listed in the
          contract as well
        """
        new_contract = new_preservation["contract"] if new_preservation else MISSING

        if dataset:
            # For values not being updated, use their existing values
            if new_contract is MISSING:
                new_contract = dataset.preservation.contract if dataset.preservation else None
            if new_is_sensitive is None:
                new_is_sensitive = dataset.is_sensitive
            if new_rationales is None:
                new_rationales = dataset.rationales.all()

        contract_rationale_urls = set()
        if new_contract not in (None, MISSING):
            contract_rationale_urls = set(
                rationale.rationale.url
                for rationale in new_contract.rationales.prefetch_related("rationale")
            )

        # Check contract has 'is_sensitive' set to True if we attempt
        # to set it in the dataset
        if new_is_sensitive:
            if not new_contract:
                raise serializers.ValidationError(
                    {"is_sensitive": "Linked contract with is_sensitive=true is required"}
                )

            if not new_contract.is_sensitive:
                raise serializers.ValidationError(
                    {"is_sensitive": "Linked contract must have 'is_sensitive' set"}
                )

        # Check any rationales to be added into the dataset are also
        # listed in the contract
        if new_rationales:
            new_rationale_urls = {
                get_attr_or_item(rationale, "rationale").url for rationale in new_rationales
            }
            missing_rationale_urls = new_rationale_urls - contract_rationale_urls

            if missing_rationale_urls:
                raise serializers.ValidationError(
                    {
                        "rationales": (
                            f"Following rationales are not listed in the "
                            f"linked contract: {', '.join(missing_rationale_urls)}"
                        )
                    }
                )

    def to_internal_value(self, data):
        if self.instance:  # dataset actors need dataset in context
            self.context["dataset"] = self.instance
        else:
            self.context["dataset"] = None
        _data = super().to_internal_value(data)

        errors = {}
        errors = self._validate_timestamps(_data, errors)
        errors = self._validate_data(_data, errors)

        if errors:
            raise serializers.ValidationError(errors)

        # Assign API version
        _data["api_version"] = 3
        return _data

    def update(self, instance: Dataset, validated_data):
        instance._updating = True
        validated_data["last_modified_by"] = self.context["request"].user

        if "data_catalog" in validated_data:
            self.validate_new_catalog(
                dataset=instance,
                new_data_catalog=validated_data["data_catalog"],
            )

        if "persistent_identifier" in validated_data:
            self.validate_new_pid(
                dataset=instance,
                new_pid=validated_data["persistent_identifier"],
                new_data_catalog=validated_data.get("data_catalog"),
            )

        if (
            "is_sensitive" in validated_data
            or "rationales" in validated_data
            or "preservation" in validated_data
        ):
            self.validate_new_data_sensitivity(
                dataset=instance,
                new_is_sensitive=validated_data.get("is_sensitive"),
                new_rationales=validated_data.get("rationales"),
                new_preservation=validated_data.get("preservation"),
            )

        # Ensure modification timestamp gets set on PATCH which does not use model defaults
        if "modified" not in validated_data:
            validated_data["modified"] = timezone.now()

        dataset: Dataset = super().update(instance, validated_data=validated_data)
        instance._updating = False

        # Remove old data from prefetched objects cache
        # to ensure stale data is not used in V2 integration.
        if prefetch_cache := getattr(dataset, "_prefetched_objects_cache", None):
            dataset.is_prefetched = False
            prefetch_cache.clear()
        return dataset

    def create(self, validated_data):
        validated_data["last_modified_by"] = self.context["request"].user
        self.validate_new_catalog(
            dataset=None,
            new_data_catalog=validated_data.get("data_catalog"),
        )
        self.validate_new_pid(
            dataset=None,
            new_pid=validated_data.get("persistent_identifier"),
            new_data_catalog=validated_data.get("data_catalog"),
        )
        self.validate_new_data_sensitivity(
            dataset=None,
            new_is_sensitive=validated_data.get("is_sensitive"),
            new_rationales=validated_data.get("rationales"),
            new_preservation=validated_data.get("preservation"),
        )

        if validated_data.get("access_rights", False):
            is_in_internal_storage_service = validated_data.get("data_catalog") and (
                "ida" in validated_data.get("data_catalog").storage_services
                or "pas" in validated_data.get("data_catalog").storage_services
            )
            is_open_access = (
                validated_data["access_rights"]["access_type"].url == AccessTypeChoices.OPEN
            )

            if (
                is_in_internal_storage_service
                and validated_data.get("access_rights", {}).get("show_file_metadata") is None
            ):
                if not is_open_access:
                    validated_data["access_rights"]["show_file_metadata"] = False
                else:
                    validated_data["access_rights"]["show_file_metadata"] = True

        # Always initialize dataset as draft. This allows assigning
        # reverse and many-to-many relations to the newly created
        # dataset before it is actually published.
        state = validated_data.pop("state", None)
        instance: Dataset
        if state == Dataset.StateChoices.PUBLISHED:
            with skip_index_update():  # Don't add draft to search index if publish fails
                instance = super().create(validated_data=validated_data)
            # Now reverse and many-to-many relations have been assigned, try to publish
            instance.publish()
        else:
            instance = super().create(validated_data=validated_data)
        return instance


class ExpandedMetadataOwnerUserSerializer(serializers.ModelSerializer):
    """Read-only serializer for metadata owner user when expand_user=true.

    Exposes first_name, last_name, organization, username, admin_organizations.
    Only used when the requesting user has permission to see the metadata owner.
    """

    class Meta:
        model = MetaxUser
        fields = ("first_name", "last_name", "organization", "username", "admin_organizations")
        read_only_fields = fields

    def to_representation(self, instance):
        return super().to_representation(instance)


class ExpandCatalogQueryParamsSerializer(serializers.Serializer):
    expand_catalog = serializers.BooleanField(
        default=False, help_text=_("Include expanded data catalog in response.")
    )


class ExpandUserQueryParamsSerializer(serializers.Serializer):
    expand_user = serializers.BooleanField(
        default=False,
        help_text=_(
            "Include expanded metadata owner user (first_name, last_name, organization, "
            "username, admin_organizations) in response. Only visible when user has edit access."
        ),
    )


class LatestVersionQueryParamsSerializer(serializers.Serializer):
    latest_versions = serializers.BooleanField(
        default=False,
        help_text=_("Return only latest datasets versions available for the requesting user."),
    )


class DatasetFieldsQueryParamsSerializer(serializers.Serializer):
    fields = CommaSeparatedListField(
        required=False,
        child=serializers.ChoiceField(
            choices=sorted(
                list(DatasetSerializer().get_fields())
                # Add fields that are not enabled in get_fields by default
                + ["allowed_actions", "metrics", "user_roles"]
            )
        ),
        help_text=_("Filter specific fields of the dataset."),
    )


class ExtraVersionFieldsQueryParamsSerializer(serializers.Serializer):
    extra_version_fields = CommaSeparatedListField(
        required=False,
        child=ListValidChoicesField(choices=VersionSerializer.optional_fields),
        help_text=_("Include extra fields in dataset_versions."),
    )


class FacetLanguageQueryParamsSerializer(serializers.Serializer):
    filter_language = serializers.ChoiceField(
        choices=("en", "fi"),
        help_text="Language used for faceted filtering. Omit to match any language.",
        required=False,
    )


class DatasetAggregationQueryParamsSerializer(serializers.Serializer):
    expand_data_services = serializers.BooleanField(
        help_text="Include aggregated data services under each data_catalog hit.",
        required=False,
        default=False,
    )

    organization_facet_search = serializers.CharField(
        help_text="Filter dataset aggregation by organization", required=False
    )

    creator_facet_search = serializers.CharField(
        help_text="Filter dataset aggregation by creator", required=False
    )

    field_of_science_facet_search = serializers.CharField(
        help_text="Filter dataset aggregation by field of science", required=False
    )

    keyword_facet_search = serializers.CharField(
        help_text="Filter dataset aggregation by keyword", required=False
    )

    project_facet_search = serializers.CharField(
        help_text="Filter dataset aggregation by keyword", required=False
    )

    language = NoopField(help_text="No longer in use. Use filter_language instead.")
    filter_language = serializers.CharField(
        help_text="Language used for faceted filtering and aggregation return values.",
        required=True,
    )

    limit_hits = serializers.IntegerField(
        help_text="Limit the number of results", required=False, default=20
    )

    def validate_language(self, value):
        if value not in ["en", "fi"]:
            raise serializers.ValidationError("Invalid value")
        return value

    class Meta:
        validators = [
            OneOf(
                [
                    "organization_facet_search",
                    "creator_facet_search",
                    "field_of_science_facet_search",
                    "keyword_facet_search",
                    "project_facet_search",
                ],
                required=False,
                count_all_falsy=True,
            )
        ]
