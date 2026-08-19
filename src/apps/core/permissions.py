import logging

from django.db.models import Q

from apps.common.permissions import BaseAccessPolicy

logger = logging.getLogger(__name__)


class DatasetAccessPolicy(BaseAccessPolicy):
    statements = [
        {
            "action": [
                "update",
                "destroy",
                "partial_update",
                "new_version",
                "create_draft",
                "publish",
                "set_ready_for_pas",
                "restore",
            ],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_edit_allowed",
        },
        {
            "action": ["convert_from_legacy", "contact"],
            "principal": "*",
            "effect": "allow",
        },
        {
            "action": ["create_preservation_version"],
            "principal": "group:pas",
            "effect": "allow",
        },
        {
            # Note that there is no actual "download" action in the viewset
            "principal": "*",
            "action": ["<op:download>"],
            "effect": "allow",
            "condition": "is_download_allowed",
        },
        {
            "action": ["<op:custom_metadata_owner>"],
            "principal": "group:service",
            "effect": "allow",
        },
        {
            "action": ["<op:flush>"],  # hard delete dataset
            "effect": "allow",
            "principal": "authenticated",
            "condition": ["is_edit_allowed", "is_flush_allowed"],
        },
        {
            "action": ["create"],
            "principal": "authenticated",
            "effect": "allow",  # Catalog permission checked in viewset perform_create
        },
        {
            "action": ["create_rems_application", "submit_rems_application"],
            "principal": "authenticated",
            "effect": "allow",
        },
    ] + BaseAccessPolicy.statements

    def is_edit_allowed(self, request, view, action) -> bool:
        from .models import Dataset

        dataset: Dataset = view.get_object()
        if not dataset.has_permission_to_edit(request.user):
            return False

        if reason := dataset.get_lock_reason(request.user):
            self.message = reason
            self.code = "locked"  # Special code handled by CommonModelViewSet
            return False
        return True

    def is_flush_allowed(self, request, view, action) -> bool:
        dataset = view.get_object()
        if dataset.state == "draft":
            return True  # Drafts are always hard deleted
        if catalog := dataset.data_catalog:
            # Hard delete is allowed for catalog admins in external catalogs
            return catalog.is_external and DataCatalogAccessPolicy().query_object_permission(
                user=request.user, object=catalog, action="<op:admin_dataset>"
            )
        return False

    def is_metadata_owner(self, request, view, action) -> bool:
        dataset = view.get_object()
        logger.info(request.user)
        if dataset.metadata_owner:
            return request.user == dataset.metadata_owner.user
        else:
            return False

    def is_download_allowed(self, request, view, action) -> bool:
        dataset = view.get_object()
        catalog = dataset.data_catalog
        if not (catalog and catalog.allow_download):
            return False

        if access_rights := dataset.access_rights:
            return access_rights.is_data_available(request, dataset)
        return False

    @classmethod
    def scope_queryset(cls, request, queryset):
        from .models import Dataset

        if (q := super().scope_queryset(request, queryset)) is not None:
            return q
        elif request.user.is_anonymous:
            return queryset.filter(state=Dataset.StateChoices.PUBLISHED)
        groups = request.user.groups.all()
        csc_projects = getattr(request.user, "csc_projects", [])

        return queryset.filter(
            Q(state=Dataset.StateChoices.PUBLISHED)
            | Q(metadata_owner__user=request.user)
            | Q(permissions__editors=request.user)
            | Q(file_set__storage__csc_project__in=csc_projects)
            | Q(data_catalog__dataset_groups_admin__in=groups)
            | Q(metadata_owner__admin_organization__in=request.user.admin_organizations)
        ).distinct()

    @classmethod
    def scope_queryset_owned_or_shared(cls, request, queryset):
        if request.user.is_anonymous:
            return queryset.none()

        csc_projects = getattr(request.user, "csc_projects", [])
        return queryset.filter(
            Q(metadata_owner__user=request.user)
            | Q(permissions__editors=request.user)
            | Q(file_set__storage__csc_project__in=csc_projects)
        ).distinct()

    @classmethod
    def scope_queryset_admin(cls, request, queryset):
        if request.user.is_anonymous:
            return queryset.none()

        user_admin_organizations = request.user.admin_organizations

        return queryset.filter(
            metadata_owner__admin_organization__in=user_admin_organizations
        ).distinct()


class DataCatalogAccessPolicy(BaseAccessPolicy):
    statements = [
        {
            "action": ["create"],
            "principal": "group:service",
            "effect": "allow",
        },
        {
            "action": ["update", "partial_update", "destroy"],
            "principal": "group:service",
            "effect": "allow",
            "condition": "is_system_creator",
        },
        {
            "action": ["<op:create_dataset>"],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_creating_datasets_allowed",
        },
        {
            "action": ["<op:update_dataset>"],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_updating_datasets_allowed",
        },
        {
            "action": ["<op:admin_dataset>"],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_dataset_admin",
        },
    ] + BaseAccessPolicy.statements

    def is_creating_datasets_allowed(self, request, view, action) -> bool:
        """Return True if user is allowed to create datasets in this catalog."""
        user = request.user
        if user.is_superuser:
            return True

        catalog = view.get_object()
        user_groups = user.groups.all()
        return catalog.dataset_groups_create.intersection(user_groups).exists()

    def is_updating_datasets_allowed(self, request, view, action) -> bool:
        """Return True if user is allowed to update datasets in this catalog."""
        user = request.user
        if user.is_superuser:
            return True

        catalog = view.get_object()
        user_groups = user.groups.all()
        return catalog.dataset_groups_update.intersection(user_groups).exists()

    def is_dataset_admin(self, request, view, action) -> bool:
        """Return True if user is allowed to edit all datasets in this catalog."""
        user = request.user
        if user.is_superuser:
            return True

        # This function is often called multiple times per dataset listing request.
        # Optimize by using prefetched values instead of making a new intersection query here.
        catalog = view.get_object()
        catalog_admin_groups = set(catalog.dataset_groups_admin.all())
        user_groups = user.groups.all()
        return any(group in catalog_admin_groups for group in user_groups)


class LegacyDatasetAccessPolicy(BaseAccessPolicy):
    statements = [
        {
            "action": ["create", "update", "partial_update", "destroy"],
            "principal": "group:v2_migration",
            "effect": "allow",
        },
        {
            # Only authenticated users can see legacy datasets
            "action": ["list", "retrieve", "<safe_methods>"],
            "principal": "authenticated",
            "effect": "allow",
        },
    ] + BaseAccessPolicy.admin_statements

    @classmethod
    def scope_queryset(cls, request, queryset):
        if request.user.is_anonymous:
            return queryset.none()

        groups = request.user.groups.all()
        if (q := super().scope_queryset(request, queryset)) is not None:
            return q  # Admin can see everything
        elif groups.filter(Q(name="v2_migration") | Q(name="appsupport")).exists():
            return queryset.all()

        # Users can only see the legacy datasests they can edit.
        csc_projects = getattr(request.user, "csc_projects", [])
        return queryset.filter(
            Q(dataset__metadata_owner__user=request.user)
            | Q(dataset__permissions__editors=request.user)
            | Q(dataset__file_set__storage__csc_project__in=csc_projects)
            | Q(dataset__data_catalog__dataset_groups_admin__in=groups)
            | Q(dataset__metadata_owner__admin_organization__in=request.user.admin_organizations)
        ).distinct()


class DatasetNestedAccessPolicy(BaseAccessPolicy):
    statements = [
        {
            "action": ["create", "update", "partial_update", "destroy"],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_edit_allowed",
        },
    ] + BaseAccessPolicy.statements

    def is_edit_allowed(self, request, view, action) -> bool:
        from .models import Dataset

        dataset: Dataset = view.get_dataset_instance()
        if not dataset.has_permission_to_edit(request.user):
            return False

        if reason := dataset.get_lock_reason(request.user):
            self.message = reason
            self.code = "locked"  # Special code handled by CommonModelViewSet
            return False

        return True


class DatasetPermissionsAccessPolicy(DatasetNestedAccessPolicy):
    """Dataset permissions are viewable only by users who can edit the dataset."""

    statements = [
        {
            "action": ["list", "retrieve", "create", "update", "partial_update", "destroy"],
            "principal": "authenticated",
            "effect": "allow",
            "condition": "is_edit_allowed",
        },
    ] + BaseAccessPolicy.admin_statements


class ContractAccessPolicy(BaseAccessPolicy):
    statements = [
        {
            "action": ["*"],
            "principal": "group:pas",
            "effect": "allow",
        },
        {
            "action": ["from_legacy"],
            "principal": "group:v2_migration",
            "effect": "allow",
        },
    ] + BaseAccessPolicy.statements


class TaskAccessPolicy(BaseAccessPolicy):
    statements = [
        {"action": "*", "principal": "admin", "effect": "allow"},
    ]


class SchemaExtensionAccessPolicy(BaseAccessPolicy):
    """
    Access policy for SchemaExtension resource.

    Rules:
    - Anyone can list and retrieve
    - Only admins can create, update, delete
    """

    statements = [
        {
            "action": ["list", "retrieve"],
            "principal": "*",
            "effect": "allow",
        },
        {
            "action": ["create", "update", "partial_update", "destroy"],
            "principal": "admin",
            "effect": "allow",
        },
    ] + BaseAccessPolicy.statements
