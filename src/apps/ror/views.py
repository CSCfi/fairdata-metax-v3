from __future__ import annotations

from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination

from apps.common.permissions import ReadOnlyAccessPolicy
from apps.common.views import CommonReadOnlyModelViewSet
from apps.common.serializers.fields import CommaSeparatedListField, ListValidChoicesField

from .models import RorOrganization, RorOrganizationName
from .serializers import RorOrganizationSerializer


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


class RorFieldsQueryParamsSerializer(serializers.Serializer):
    fields = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_fields(self, value: str) -> set[str]:
        return {f.strip() for f in value.split(",") if f.strip()} if value else set()


class RorOrganizationListQueryParamsSerializer(RorFieldsQueryParamsSerializer):
    status = CommaSeparatedListField(
        child=ListValidChoicesField(choices=RorOrganization.STATUS_CHOICES),
        default=[RorOrganization.STATUS_ACTIVE],
    )
    country_code = CommaSeparatedListField(
        child=serializers.CharField(),
        default=[],
    )
    types = CommaSeparatedListField(
        child=ListValidChoicesField(choices=RorOrganization.ROR_TYPE_CHOICES),
        default=[],
    )
    name = serializers.CharField(required=False, allow_blank=True, default="")
    name_type = CommaSeparatedListField(
        child=ListValidChoicesField(choices=RorOrganizationName.NAME_TYPE_CHOICES),
        default=[],
    )

    def validate_country_code(self, value: list[str]) -> list[str]:
        return [c.upper() for c in value]


class RorOrganizationViewSet(CommonReadOnlyModelViewSet):
    """Read-only endpoint for ROR organizations."""

    queryset = (
        RorOrganization.all_objects.select_related(
            "admin", "admin__created", "admin__last_modified"
        )
        .prefetch_related(
            "names", "external_ids", "links", "locations__geonames_details", "relationships"
        )
        .order_by("id")
    )
    serializer_class = RorOrganizationSerializer
    access_policy = ReadOnlyAccessPolicy
    pagination_class = RorPagination
    lookup_field = "id"
    lookup_url_kwarg = "ror_id"
    lookup_value_regex = ".+"  # Allow slashes in the lookup value
    query_serializers = [
        {"class": RorOrganizationListQueryParamsSerializer, "actions": ["list"]},
        {"class": RorFieldsQueryParamsSerializer, "actions": ["retrieve"]},
    ]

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
        qs = qs.filter(status__in=params["status"])
        needs_distinct = False

        if codes := params["country_code"]:
            qs = qs.filter(locations__geonames_details__country_code__in=codes)
            needs_distinct = True

        if types := params["types"]:
            qs = qs.filter(types__overlap=types)

        if name := params["name"]:
            filter_kwargs: dict = {"names__value__icontains": name}
            if name_types := params["name_type"]:
                filter_kwargs["names__types__overlap"] = name_types
            qs = qs.filter(**filter_kwargs)
            needs_distinct = True

        if needs_distinct:
            qs = qs.distinct()

        return qs

    def get_object(self):
        self.kwargs[self.lookup_url_kwarg] = _normalize_ror_id(self.kwargs[self.lookup_url_kwarg])
        return super().get_object()
