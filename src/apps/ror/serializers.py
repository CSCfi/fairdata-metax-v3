from __future__ import annotations

from rest_framework import serializers

from .models import (
    RorOrganization,
    RorAdmin,
    RorAdminDate,
    RorExternalId,
    RorOrganizationName,
    RorOrgLink,
    Geonames,
    GeonamesDetails,
    RorRelationship,
)


class RorAdminDateSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorAdminDate
        fields = ["date", "schema_version"]


class RorAdminSerializer(serializers.ModelSerializer):
    created = RorAdminDateSerializer(read_only=True)
    last_modified = RorAdminDateSerializer(read_only=True)

    class Meta:
        model = RorAdmin
        fields = ["created", "last_modified"]


class RorExternalIdSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorExternalId
        fields = ["all", "preferred", "type"]


class RorLinkSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorOrgLink
        fields = ["type", "value"]


class RorOrganizationNameSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorOrganizationName
        fields = ["value", "types", "lang"]


class GeonamesDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = GeonamesDetails
        fields = [
            "continent_code",
            "continent_name",
            "country_code",
            "country_name",
            "country_subdivision_code",
            "country_subdivision_name",
            "lat",
            "lng",
            "name",
        ]


class GeonamesSerializer(serializers.ModelSerializer):
    geonames_details = GeonamesDetailsSerializer()

    class Meta:
        model = Geonames
        fields = ["geonames_id", "geonames_details"]


class RorRelationshipSerializer(serializers.ModelSerializer):
    class Meta:
        model = RorRelationship
        fields = ["ror_id", "label", "type"]


class RorOrganizationSerializer(serializers.ModelSerializer):
    admin = RorAdminSerializer(read_only=True)
    external_ids = RorExternalIdSerializer(many=True, read_only=True)
    links = RorLinkSerializer(many=True, read_only=True)
    locations = GeonamesSerializer(many=True, read_only=True)
    names = RorOrganizationNameSerializer(many=True, read_only=True)
    relationships = RorRelationshipSerializer(many=True, read_only=True)

    class Meta:
        model = RorOrganization
        fields = [
            "id",
            "admin",
            "domains",
            "established",
            "external_ids",
            "links",
            "locations",
            "names",
            "relationships",
            "status",
            "types",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if fields := self.context.get("fields"):
            return {k: v for k, v in data.items() if k in fields}
        return data
