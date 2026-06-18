from __future__ import annotations

from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination

from apps.common.permissions import ReadOnlyAccessPolicy
from apps.common.views import CommonReadOnlyModelViewSet

from .models import RorOrganization, RorOrganizationName
from .serializers import RorOrganizationDetailSerializer, RorOrganizationSerializer

_ALLOWED_STATUSES = [s[0] for s in RorOrganization.STATUS_CHOICES]
_ALLOWED_NAME_TYPES = [t[0] for t in RorOrganizationName.NAME_TYPE_CHOICES]


class RorPagination(PageNumberPagination):
    """Page-number pagination for ROR with graceful handling of invalid inputs."""

    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 50
    # Declare params so QueryParamsMixin allows them in strict mode.
    params = {"page", "page_size"}

    def get_page_size(self, request) -> int:
        raw = request.query_params.get(self.page_size_query_param)
        if raw is None:
            return self.page_size
        try:
            size = int(raw)
        except (TypeError, ValueError):
            return self.page_size
        if size < 1:
            return self.page_size
        return min(size, self.max_page_size)

    def paginate_queryset(self, queryset, request, view=None):
        raw = request.query_params.get(self.page_query_param, 1)
        try:
            page_number = max(1, int(raw))
        except (TypeError, ValueError):
            page_number = 1

        page_size = self.get_page_size(request)
        paginator = self.django_paginator_class(queryset, page_size)
        page_number = min(page_number, max(1, paginator.num_pages))

        self.page = paginator.page(page_number)
        self.request = request
        return list(self.page)


def _normalize_ror_id(ror_id: str) -> str:
    if ror_id.startswith("http://") or ror_id.startswith("https://"):
        return ror_id
    return f"https://ror.org/{ror_id}"


def _parse_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


class RorFieldsQueryParamsSerializer(serializers.Serializer):
    fields = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_fields(self, value: str) -> set[str]:
        return {f.strip() for f in value.split(",") if f.strip()} if value else set()


class RorOrganizationListQueryParamsSerializer(RorFieldsQueryParamsSerializer):
    filter_status = serializers.CharField(required=False, allow_blank=True, default="")
    filter_country_code = serializers.CharField(required=False, allow_blank=True, default="")
    name = serializers.CharField(required=False, allow_blank=True, default="")
    name_type = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_filter_status(self, value: str) -> list[str]:
        statuses = _parse_csv(value)
        if not statuses:
            return [RorOrganization.STATUS_ACTIVE]
        invalid = [s for s in statuses if s not in _ALLOWED_STATUSES]
        if invalid:
            allowed = ", ".join(sorted(_ALLOWED_STATUSES))
            raise serializers.ValidationError(f"Allowed values: {allowed}.")
        return list(dict.fromkeys(statuses))

    def validate_name_type(self, value: str) -> list[str]:
        name_types = _parse_csv(value)
        if not name_types:
            return []
        invalid = [t for t in name_types if t not in _ALLOWED_NAME_TYPES]
        if invalid:
            allowed = ", ".join(sorted(_ALLOWED_NAME_TYPES))
            raise serializers.ValidationError(f"Allowed values: {allowed}.")
        return list(dict.fromkeys(name_types))

    def validate_filter_country_code(self, value: str) -> list[str]:
        return list(dict.fromkeys(c.upper() for c in _parse_csv(value)))


class RorOrganizationViewSet(CommonReadOnlyModelViewSet):
    """Read-only endpoint for ROR organizations."""

    queryset = RorOrganization.all_objects.prefetch_related("names").order_by("id")
    serializer_class = RorOrganizationSerializer
    access_policy = ReadOnlyAccessPolicy
    pagination_class = RorPagination
    lookup_field = "ror_id"
    query_serializers = [
        {"class": RorOrganizationListQueryParamsSerializer, "actions": ["list"]},
        {"class": RorFieldsQueryParamsSerializer, "actions": ["retrieve"]},
    ]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return RorOrganizationDetailSerializer
        return RorOrganizationSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if fields := self.query_params.get("fields"):
            ctx["fields"] = fields
        return ctx

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action != "list":
            return qs

        params = self.query_params
        qs = qs.filter(status__in=params["filter_status"])

        if codes := params["filter_country_code"]:
            qs = qs.filter(country_code__in=codes)

        if name := params["name"]:
            filter_kwargs: dict = {"names__name__icontains": name}
            if name_types := params["name_type"]:
                filter_kwargs["names__type__in"] = name_types
            qs = qs.filter(**filter_kwargs).distinct()

        return qs

    def get_object(self):
        self.kwargs[self.lookup_field] = _normalize_ror_id(self.kwargs[self.lookup_field])
        return super().get_object()
