import logging

import pytest
from django.db import transaction
from rest_framework import serializers

from apps.common.serializers import CommonModelSerializer
from apps.common.serializers.serializers import CommonListSerializer, CommonNestedModelSerializer
from apps.core.factories import DatasetFactory, MetadataProviderFactory
from apps.core.models import AccessRights, Dataset
from apps.core.models.concepts import Spatial
from apps.core.serializers import DatasetSerializer, SpatialModelSerializer

logger = logging.getLogger(__name__)


@pytest.mark.django_db
def test_nested_serializer_bulk_upsert(admin_user, location_reference_data, mocker):
    """Test that lazily saved nested model instances are upserted in bulk."""
    logging.disable(logging.NOTSET)
    dataset = DatasetFactory()

    # Normally Spatial list serializer does not support id data and only creates new spatials.
    # Make a dataset serializer class that accepts id for Spatial so we can verify that
    # bulk updating in deserialization works
    class SpatialModelSerializer2(SpatialModelSerializer):
        class Meta(SpatialModelSerializer.Meta):
            fields = SpatialModelSerializer.Meta.fields + ["id"]
            extra_kwargs = {"id": {"read_only": False, "required": False}}

    class DatasetSerializer2(DatasetSerializer):
        spatial = SpatialModelSerializer2(required=False, many=True, lazy=True)

    spatials = [
        {
            "geographic_name": "Alppikylä",
            "reference": {"url": "http://www.yso.fi/onto/onto/yso/c_9908ce39"},
        },
    ]

    create = mocker.spy(Spatial.objects, "create")
    bulk_create = mocker.spy(Spatial.objects, "bulk_create")

    class MockRequest:  # Mock required serializer context
        user = admin_user
        method = "PATCH"

        class View:
            query_params = {}

    # Updating dataset should create one spatial
    serializer = DatasetSerializer2(
        instance=dataset,
        data={"spatial": spatials},
        context={"request": MockRequest, "view": MockRequest.View},
        patch=True,
    )
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        dataset = serializer.save()

    assert Spatial.all_objects.count() == 1
    assert create.call_count == 0
    assert bulk_create.call_count == 1
    assert len(bulk_create.mock_calls[0].args[0]) == 1
    mocker.resetall()

    # Update the existing spatial name, add another spatial
    spatial_id = dataset.spatial.first().id
    spatials[0].update(
        {
            "id": spatial_id,
            "geographic_name": "Alppikylä is now Tapiola",
            "reference": {"url": "http://www.yso.fi/onto/yso/p105747"},
            "geolocations": {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "MultiPolygon",
                            "coordinates": [
                                [
                                    [
                                        [19.0, 59.0],
                                        [20.0, 59.0],
                                        [20.0, 65.0],
                                        [19.0, 65.0],
                                        [19.0, 59.0],
                                    ]
                                ],
                                [
                                    [
                                        [21.0, 61.0],
                                        [22.0, 61.0],
                                        [22.0, 62.0],
                                        [21.0, 62.0],
                                        [21.0, 61.0]
                                    ]
                                ]
                            ]
                        }
                    }
                ]
            },
        }
    )
    spatials.append(
        {
            "geographic_name": "Koitajoki",
            "reference": {"url": "http://www.yso.fi/onto/yso/p105080"},
        }
    )

    # Updating dataset should update one spatial and create one spatial
    serializer = DatasetSerializer2(
        instance=dataset,
        data={"spatial": spatials},
        context={"request": MockRequest, "view": MockRequest.View},
        patch=True,
    )
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        dataset = serializer.save()
    dataset.refresh_from_db()  # Make sure we check dataset state in DB

    assert Spatial.all_objects.count() == 2
    assert create.call_count == 0
    assert bulk_create.call_count == 1  # Spatials were created/updated in one query
    assert len(bulk_create.mock_calls[0].args[0]) == 2
    spatial_1, spatial_2 = dataset.spatial.all()
    assert spatial_1.id == spatial_id  # Existing object was updated
    assert spatial_1.geographic_name == "Alppikylä is now Tapiola"
    assert spatial_1.reference.pref_label["fi"] == "Tapiola (Espoo)"
    assert spatial_2.geographic_name == "Koitajoki"
    assert spatial_2.reference.pref_label["fi"] == "Koitajoki"


@pytest.mark.django_db(transaction=True)
def test_nested_serializer_lazy_transaction_warning(
    caplog, admin_user, location_reference_data, mocker
):
    """Test that lazily saved nested model instances are upserted in bulk."""
    logging.disable(logging.NOTSET)
    dataset = DatasetFactory()

    class MockRequest:  # Mock required serializer context
        user = admin_user
        method = "PATCH"

        class View:
            query_params = {}

    # Updating dataset should create one spatial
    serializer = DatasetSerializer(
        instance=dataset,
        data={},
        context={"request": MockRequest, "view": MockRequest.View},
        patch=True,
    )
    serializer.is_valid(raise_exception=True)

    with transaction.atomic():
        serializer.save()
    assert caplog.messages == []

    serializer.save()
    assert caplog.messages == [
        "DatasetSerializer has lazy serializer fields " \
        "(provenance, remote_resources, spatial, temporal) and should update in a transaction."
    ]


def test_nested_serializer_strict():
    class B(CommonModelSerializer):
        class Meta:
            model = AccessRights
            fields = ["description"]

    class A(CommonModelSerializer):
        access_rights = B()

        class Meta:
            model = Dataset
            fields = ["access_rights"]

    # Default to strict serializer
    serializer = A(
        data={"access_rights": {"fielddoesnotexist": "nope", "description": {"en": "Hello"}}}
    )
    with pytest.raises(serializers.ValidationError) as ec:
        serializer.is_valid(raise_exception=True)
    assert str(ec.value.detail["access_rights"]["fielddoesnotexist"][0]) == "Unexpected field"

    # Allow non-strict serializer by setting strict=False in context
    serializer = A(
        data={"access_rights": {"fielddoesnotexist": "nope", "description": {"en": "Hello"}}},
        context={"strict": False},
    )
    assert serializer.is_valid() is True


@pytest.mark.django_db()
def test_nested_serializer_self_source():
    """Test nested serializers with source="*"."""

    # Forward relation Dataset->AccessRights
    class AccessRightsSerializer(CommonModelSerializer):
        class Meta:
            model = AccessRights
            fields = ["description"]

    # Reverse relation Spatial->Dataset
    class SpatialSerializer(CommonModelSerializer):
        class Meta:
            model = Spatial
            list_serializer_class = CommonListSerializer
            fields = ["geographic_name"]

    # Represent dataset fields in nested "research_dataset" object
    class ResearchDatasetSerializer(CommonNestedModelSerializer):
        access_rights = AccessRightsSerializer()
        spatial = SpatialSerializer(many=True)

        class Meta:
            model = Dataset
            fields = ["title", "access_rights", "spatial"]

    class DatasetSerializer(CommonNestedModelSerializer):
        research_dataset = ResearchDatasetSerializer(source="*")

        class Meta:
            model = Dataset
            fields = [
                "research_dataset",
                "metadata_owner",  # Metadata owner is required by dataset, use primary key here
            ]

    # Create datasets, check that related objects get created
    provider = MetadataProviderFactory()
    data = {
        "research_dataset": {
            "title": {"en": "dataset title"},
            "access_rights": {"description": {"en": "access rights description"}},
            "spatial": [{"geographic_name": "Some location"}],
        },
        "metadata_owner": str(provider.id),
    }
    serializer = DatasetSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    dataset = serializer.save()
    dataset.refresh_from_db()
    assert dataset.title == {"en": "dataset title"}
    assert dataset.access_rights.description == {"en": "access rights description"}
    assert list(dataset.spatial.values_list("geographic_name", flat=True)) == ["Some location"]

    # Update dataset fields, check that relations get updated
    data = {
        "research_dataset": {
            "title": {"en": "updated dataset title"},
            "access_rights": {"description": {"en": "updated access rights description"}},
            "spatial": [{"geographic_name": "Updated location"}],
        },
        "metadata_owner": str(provider.id),
    }
    serializer = DatasetSerializer(data=data, instance=dataset)
    serializer.is_valid(raise_exception=True)
    dataset = serializer.save()
    dataset.refresh_from_db()
    assert dataset.title == {"en": "updated dataset title"}
    assert dataset.access_rights.description == {"en": "updated access rights description"}
    assert list(dataset.spatial.values_list("geographic_name", flat=True)) == ["Updated location"]
