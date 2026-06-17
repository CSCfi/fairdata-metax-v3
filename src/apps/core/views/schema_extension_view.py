from django.shortcuts import get_object_or_404

from django_filters import rest_framework as filters
from rest_framework.response import Response

from apps.common.views import CommonModelViewSet
from apps.common.serializers import IncludeRemovedQueryParamsSerializer
from apps.core.models import SchemaExtension
from apps.core.permissions import SchemaExtensionAccessPolicy
from apps.core.serializers import SchemaExtensionSerializer


class SchemaExtensionFilter(filters.FilterSet):
    schema_group = filters.CharFilter(lookup_expr="iexact")

    class Meta:
        model = SchemaExtension
        fields = ["schema_group"]


class SchemaExtensionViewSet(CommonModelViewSet):
    """
    Minimal Schema Extension API (read-only for now).
    """

    queryset = SchemaExtension.objects.all()
    queryset_include_removed = SchemaExtension.all_objects.all()

    serializer_class = SchemaExtensionSerializer

    filterset_class = SchemaExtensionFilter
    access_policy = SchemaExtensionAccessPolicy

    query_serializers = [
        {
            "class": IncludeRemovedQueryParamsSerializer,
            "actions": ["list", "retrieve"],
        },
    ]

    def get_queryset(self):
        queryset = self.queryset
        if self.query_params.get("include_removed"):
            queryset = self.queryset_include_removed
        return queryset
