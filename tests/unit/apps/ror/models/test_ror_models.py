from __future__ import annotations

import pytest
from django.contrib.postgres.indexes import GinIndex
from django.db import IntegrityError

from apps.ror.models import RorOrganization, RorOrganizationName

pytestmark = [pytest.mark.django_db]


def _make_org(ror_id: str, **kwargs) -> RorOrganization:
    defaults = dict(
        primary_name="Example University",
        country_code="FI",
        raw_record={"id": ror_id},
    )
    defaults.update(kwargs)
    return RorOrganization.all_objects.create(ror_id=ror_id, **defaults)


def test_create_organization_with_names_maps_fields_correctly():
    """Creating a RorOrganization and names persists all fields as expected."""
    org = _make_org(
        "https://ror.org/012345678",
        primary_name="Example University",
        types=["Education"],
        external_ids={"ror": {"all": ["012345678"]}},
        locations=[{"country": {"country_code": "FI"}}],
        links=["https://www.example.fi"],
        raw_record={"id": "https://ror.org/012345678", "name": "Example University"},
    )
    RorOrganizationName.objects.create(
        organization=org, name="Example University", type="label", language="en", is_primary=True
    )
    RorOrganizationName.objects.create(
        organization=org, name="Esimerkkikorkeakoulu", type="alias", language="fi", is_primary=False
    )

    assert org.id is not None
    assert org.ror_id == "https://ror.org/012345678"
    assert org.primary_name == "Example University"
    assert org.country_code == "FI"
    assert org.types == ["Education"]
    assert org.external_ids["ror"]["all"] == ["012345678"]
    assert org.links == ["https://www.example.fi"]

    names = list(org.names.order_by("name"))
    assert len(names) == 2
    assert {n.name for n in names} == {"Example University", "Esimerkkikorkeakoulu"}


def test_ror_id_must_be_unique():
    """Creating two organizations with the same ror_id raises IntegrityError."""
    _make_org("https://ror.org/012345678")

    with pytest.raises(IntegrityError):
        _make_org("https://ror.org/012345678", primary_name="Duplicate")


def test_default_manager_returns_only_active():
    """RorOrganization.objects filters to active; all_objects returns all."""
    active = _make_org("https://ror.org/000000001", status="active")
    inactive = _make_org("https://ror.org/000000002", status="inactive")
    withdrawn = _make_org("https://ror.org/000000003", status="withdrawn")

    assert list(RorOrganization.objects.all()) == [active]
    assert {o.ror_id for o in RorOrganization.all_objects.all()} == {
        active.ror_id,
        inactive.ror_id,
        withdrawn.ror_id,
    }


def test_organization_has_indexes_for_ror_id_and_country_code():
    """RorOrganization defines DB indexes on ror_id and country_code."""
    index_fields = {tuple(idx.fields) for idx in RorOrganization._meta.indexes}
    assert ("ror_id",) in index_fields
    assert ("country_code",) in index_fields


def test_organization_name_has_trigram_gin_index():
    """RorOrganizationName has a trigram GIN index on name for fast ILIKE."""
    gin_indexes = [
        idx for idx in RorOrganizationName._meta.indexes if isinstance(idx, GinIndex)
    ]
    assert gin_indexes, "Expected at least one GinIndex on RorOrganizationName"

    name_index = next((idx for idx in gin_indexes if idx.fields == ["name"]), None)
    assert name_index is not None
    assert name_index.opclasses == ["gin_trgm_ops"]
    assert name_index.name == "ror_orgname_name_trgm_gin"


def test_organization_name_cascade_deletes_with_org():
    """Deleting a RorOrganization cascades to its RorOrganizationName rows."""
    org = _make_org("https://ror.org/cascade01")
    RorOrganizationName.objects.create(
        organization=org, name="Cascade Org", type="label", language="en", is_primary=True
    )
    org_pk = org.pk

    org.delete()

    assert not RorOrganizationName.objects.filter(organization_id=org_pk).exists()
