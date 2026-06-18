from __future__ import annotations

from rest_framework import serializers

from .models import RorOrganization, RorOrganizationName


class RorOrganizationNameSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorOrganizationName
        fields = ["name", "type", "language", "is_primary"]


class RorOrganizationSerializer(serializers.ModelSerializer):
    names = RorOrganizationNameSerializer(many=True, read_only=True)

    class Meta:
        model = RorOrganization
        fields = [
            "ror_id",
            "status",
            "primary_name",
            "types",
            "country_code",
            "country_subdivision_code",
            "continent_code",
            "external_ids",
            "locations",
            "links",
            "redirects",
            "relationships",
            "names",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if fields := self.context.get("fields"):
            return {k: v for k, v in data.items() if k in fields}
        return data


class RorOrganizationDetailSerializer(RorOrganizationSerializer):
    class Meta(RorOrganizationSerializer.Meta):
        fields = RorOrganizationSerializer.Meta.fields + ["raw_record"]
