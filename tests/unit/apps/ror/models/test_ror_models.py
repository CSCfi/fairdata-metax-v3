from __future__ import annotations

import pytest
from django.contrib.postgres.indexes import GinIndex
from django.db import IntegrityError

from apps.ror.models import (
    Geonames,
    GeonamesDetails,
    RorAdmin,
    RorAdminDate,
    RorExternalId,
    RorOrganization,
    RorOrganizationName,
    RorOrgLink,
    RorRelationship,
)

pytestmark = [pytest.mark.django_db]


def _make_admin(date="2020-01-01") -> RorAdmin:
    created = RorAdminDate.objects.create(date=date, schema_version="1.0")
    modified = RorAdminDate.objects.create(date=date, schema_version="2.1")
    return RorAdmin.objects.create(created=created, last_modified=modified)


def _make_org(ror_id: str, **kwargs) -> RorOrganization:
    defaults = dict(
        status=RorOrganization.STATUS_ACTIVE,
        types=["education"],
        domains=[],
    )
    defaults.update(kwargs)
    defaults.setdefault("admin", _make_admin())
    return RorOrganization.all_objects.create(id=ror_id, **defaults)


def test_create_organization_maps_fields_correctly():
    """Creating a RorOrganization persists its flat fields as expected."""
    org = _make_org(
        "https://ror.org/012345678",
        types=["education", "funder"],
        domains=["example.fi"],
        established=1920,
    )

    assert org.id == "https://ror.org/012345678"
    assert org.status == RorOrganization.STATUS_ACTIVE
    assert org.types == ["education", "funder"]
    assert org.domains == ["example.fi"]
    assert org.established == 1920


def test_organization_id_must_be_unique():
    """Creating two organizations with the same id raises IntegrityError."""
    _make_org("https://ror.org/012345678")

    with pytest.raises(IntegrityError):
        _make_org("https://ror.org/012345678")


def test_default_manager_returns_only_active():
    """RorOrganization.objects filters to active; all_objects returns all."""
    active = _make_org("https://ror.org/000000001", status=RorOrganization.STATUS_ACTIVE)
    inactive = _make_org("https://ror.org/000000002", status=RorOrganization.STATUS_INACTIVE)
    withdrawn = _make_org("https://ror.org/000000003", status=RorOrganization.STATUS_WITHDRAWN)

    assert list(RorOrganization.objects.all()) == [active]
    assert {o.id for o in RorOrganization.all_objects.all()} == {
        active.id,
        inactive.id,
        withdrawn.id,
    }


def test_organization_has_status_id_index():
    """RorOrganization defines a DB index on (status, id)."""
    index_fields = {tuple(idx.fields) for idx in RorOrganization._meta.indexes}
    assert ("status", "id") in index_fields


def test_organization_name_has_types_value_index_and_trigram_gin_index():
    """RorOrganizationName has a (types, value) index and a trigram GIN index on value."""
    index_fields = {tuple(idx.fields) for idx in RorOrganizationName._meta.indexes}
    assert ("types", "value") in index_fields

    gin_indexes = [idx for idx in RorOrganizationName._meta.indexes if isinstance(idx, GinIndex)]
    assert gin_indexes, "Expected at least one GinIndex on RorOrganizationName"

    value_index = next((idx for idx in gin_indexes if idx.fields == ["value"]), None)
    assert value_index is not None
    assert value_index.opclasses == ["gin_trgm_ops"]
    assert value_index.name == "ror_orgname_value_trgm_gin"


def test_organization_name_supports_multiple_types():
    """A single name can carry more than one type tag, e.g. label + ror_display."""
    org = _make_org("https://ror.org/multitype1")
    name = RorOrganizationName.objects.create(
        organization=org,
        value="Example University",
        types=[RorOrganizationName.NAME_TYPE_LABEL, RorOrganizationName.NAME_TYPE_ROR_DISPLAY],
        lang="en",
    )

    assert set(name.types) == {"label", "ror_display"}


@pytest.mark.parametrize(
    "related_name,factory",
    [
        ("names", lambda org: RorOrganizationName.objects.create(organization=org, value="X")),
        (
            "external_ids",
            lambda org: RorExternalId.objects.create(
                organization=org, type="grid", all=["grid.1.1"], preferred="grid.1.1"
            ),
        ),
        (
            "links",
            lambda org: RorOrgLink.objects.create(
                organization=org, type="website", value="https://example.fi"
            ),
        ),
        (
            "relationships",
            lambda org: RorRelationship.objects.create(
                organization=org, ror_id="https://ror.org/parent01", type="parent", label="Parent"
            ),
        ),
    ],
)
def test_child_rows_cascade_delete_with_organization(related_name, factory):
    """Deleting a RorOrganization cascades to each of its child relation tables."""
    org = _make_org("https://ror.org/cascade01")
    factory(org)
    org_pk = org.pk

    org.delete()

    model = {
        "names": RorOrganizationName,
        "external_ids": RorExternalId,
        "links": RorOrgLink,
        "relationships": RorRelationship,
    }[related_name]
    assert not model.objects.filter(organization_id=org_pk).exists()


def test_deleting_geonames_details_cascades_to_geonames():
    """Deleting GeonamesDetails cascades onto the Geonames row that points at it.

    This is the mechanism ror_import.py relies on to clean up both tables with a
    single delete when replacing an organization's locations.
    """
    org = _make_org("https://ror.org/geoncascade")
    details = GeonamesDetails.objects.create(country_code="FI", name="Helsinki")
    geonames = Geonames.objects.create(organization=org, geonames_id=658225, geonames_details=details)

    details.delete()

    assert not Geonames.objects.filter(pk=geonames.pk).exists()


def test_deleting_organization_does_not_cascade_to_admin():
    """Deleting a RorOrganization does NOT delete its RorAdmin/RorAdminDate rows.

    The CASCADE on RorOrganization.admin only fires in the other direction (deleting
    the RorAdmin would delete the RorOrganization) -- Django's on_delete never cascades
    from the referencing side to the referenced side.
    """
    admin = _make_admin()
    org = _make_org("https://ror.org/adminorphan", admin=admin)

    org.delete()

    assert RorAdmin.objects.filter(pk=admin.pk).exists()


def test_deleting_admin_cascades_to_organization():
    """Deleting the RorAdmin an organization points at deletes the organization too."""
    admin = _make_admin()
    org = _make_org("https://ror.org/admindelete", admin=admin)

    admin.delete()

    assert not RorOrganization.all_objects.filter(pk=org.pk).exists()


def test_organization_str_returns_id():
    org = _make_org("https://ror.org/strtest01")
    assert str(org) == "https://ror.org/strtest01"


def test_organization_can_have_geonames_locations_from_the_same_geonames_id():
    """Two different organizations located in the same city share a geonames_id.

    Geonames.geonames_id is intentionally not a primary key: it identifies a place,
    not an org-location pair, so it must not be unique across organizations.
    """
    org1 = _make_org("https://ror.org/samecity01")
    org2 = _make_org("https://ror.org/samecity02")
    details1 = GeonamesDetails.objects.create(country_code="FI", name="Helsinki")
    details2 = GeonamesDetails.objects.create(country_code="FI", name="Helsinki")

    Geonames.objects.create(organization=org1, geonames_id=658225, geonames_details=details1)
    Geonames.objects.create(organization=org2, geonames_id=658225, geonames_details=details2)

    assert Geonames.objects.filter(geonames_id=658225).count() == 2
