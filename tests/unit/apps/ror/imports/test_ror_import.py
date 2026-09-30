from __future__ import annotations

import copy

import pytest

from apps.ror import ror_import
from apps.ror.models import Geonames, GeonamesDetails, RorAdmin, RorOrganization

pytestmark = [pytest.mark.django_db]


def _record(ror_id: str, **overrides) -> dict:
    record = {
        "id": ror_id,
        "status": "active",
        "types": ["education"],
        "domains": ["example.fi"],
        "established": 1920,
        "admin": {
            "created": {"date": "2018-11-14", "schema_version": "1.0"},
            "last_modified": {"date": "2023-01-01", "schema_version": "2.1"},
        },
        "names": [
            {"value": "Example University", "types": ["ror_display", "label"], "lang": "en"},
            {"value": "Esimerkkikorkeakoulu", "types": ["label"], "lang": "fi"},
        ],
        "external_ids": [
            {"type": "grid", "all": ["grid.1.1"], "preferred": "grid.1.1"},
        ],
        "links": [
            {"type": "website", "value": "https://www.example.fi"},
        ],
        "locations": [
            {
                "geonames_id": 658225,
                "geonames_details": {
                    "continent_code": "eu",
                    "continent_name": "Europe",
                    "country_code": "FI",
                    "country_name": "Finland",
                    "country_subdivision_code": "18",
                    "country_subdivision_name": "Uusimaa",
                    "lat": 60.16952,
                    "lng": 24.93545,
                    "name": "Helsinki",
                },
            }
        ],
        "relationships": [
            {"id": "https://ror.org/parent0001", "type": "parent", "label": "Parent Org"},
        ],
    }
    record.update(overrides)
    return record


# ---------------------------------------------------------------------------
# Creating new organizations
# ---------------------------------------------------------------------------


def test_upsert_creates_org_and_all_child_rows_from_record():
    """Upserting a full record creates the organization and every child relation."""
    record = _record("https://ror.org/012345678")

    info = ror_import.bulk_upsert_organizations_from_records([record])

    assert info.org_count == 1
    assert info.upsert_count == 1
    org = RorOrganization.all_objects.get(id="https://ror.org/012345678")
    assert org.status == "active"
    assert org.types == ["education"]
    assert org.domains == ["example.fi"]
    assert org.established == 1920

    assert org.admin is not None
    assert org.admin.created.date == "2018-11-14"
    assert org.admin.created.schema_version == "1.0"
    assert org.admin.last_modified.date == "2023-01-01"
    assert org.admin.last_modified.schema_version == "2.1"

    names = {n.value: n for n in org.names.all()}
    assert set(names) == {"Example University", "Esimerkkikorkeakoulu"}
    assert set(names["Example University"].types) == {"ror_display", "label"}

    ext_id = org.external_ids.get()
    assert ext_id.type == "grid"
    assert ext_id.all == ["grid.1.1"]
    assert ext_id.preferred == "grid.1.1"

    link = org.links.get()
    assert link.type == "website"
    assert link.value == "https://www.example.fi"

    location = org.locations.get()
    assert location.geonames_id == 658225
    assert location.geonames_details.country_code == "FI"
    assert location.geonames_details.name == "Helsinki"

    relationship = org.relationships.get()
    assert relationship.ror_id == "https://ror.org/parent0001"
    assert relationship.type == "parent"


def test_upsert_multiple_records_in_one_batch():
    """A batch of several records upserts each of them independently."""
    records = [_record("https://ror.org/batch0001"), _record("https://ror.org/batch0002")]

    info = ror_import.bulk_upsert_organizations_from_records(records)

    assert info.org_count == 2
    assert info.upsert_count == 2
    assert RorOrganization.all_objects.count() == 2


def test_return_orgs_false_skips_returning_organizations():
    """return_orgs=False still counts records but doesn't populate .orgs."""
    record = _record("https://ror.org/noorgs001")

    info = ror_import.bulk_upsert_organizations_from_records([record], return_orgs=False)

    assert info.org_count == 1
    assert info.upsert_count == 1
    assert info.orgs == []
    assert RorOrganization.all_objects.filter(id="https://ror.org/noorgs001").exists()


# ---------------------------------------------------------------------------
# Change detection via admin.last_modified
# ---------------------------------------------------------------------------


def test_upsert_skips_unchanged_record_based_on_last_modified():
    """Re-importing a record with an identical admin.last_modified is a no-op."""
    record = _record("https://ror.org/unchanged1")
    ror_import.bulk_upsert_organizations_from_records([record])

    org_before = RorOrganization.all_objects.get(id="https://ror.org/unchanged1")
    admin_pk_before = org_before.admin_id
    name_ids_before = set(org_before.names.values_list("id", flat=True))

    info = ror_import.bulk_upsert_organizations_from_records([copy.deepcopy(record)])

    assert info.org_count == 1
    assert info.upsert_count == 0
    org_after = RorOrganization.all_objects.get(id="https://ror.org/unchanged1")
    assert org_after.admin_id == admin_pk_before
    assert set(org_after.names.values_list("id", flat=True)) == name_ids_before


def test_upsert_replaces_child_rows_when_last_modified_changes():
    """A changed admin.last_modified triggers a full replace of names and other children."""
    record = _record("https://ror.org/changed001")
    ror_import.bulk_upsert_organizations_from_records([record])

    updated_record = _record(
        "https://ror.org/changed001",
        names=[{"value": "Renamed University", "types": ["label"], "lang": "en"}],
    )
    updated_record["admin"]["last_modified"] = {"date": "2024-06-01", "schema_version": "2.1"}

    info = ror_import.bulk_upsert_organizations_from_records([updated_record])

    assert info.upsert_count == 1
    org = RorOrganization.all_objects.get(id="https://ror.org/changed001")
    assert list(org.names.values_list("value", flat=True)) == ["Renamed University"]
    assert org.admin.last_modified.date == "2024-06-01"


def test_upsert_treats_schema_version_only_change_as_changed():
    """A bumped schema_version with the same date still counts as a change."""
    record = _record("https://ror.org/schemabump")
    ror_import.bulk_upsert_organizations_from_records([record])

    bumped = _record("https://ror.org/schemabump")
    bumped["admin"]["last_modified"]["schema_version"] = "3.0"

    info = ror_import.bulk_upsert_organizations_from_records([bumped])

    assert info.upsert_count == 1


def test_upsert_reuses_existing_admin_row_on_update():
    """Updating an existing organization's admin dates updates in place, no new RorAdmin row."""
    record = _record("https://ror.org/adminreuse")
    ror_import.bulk_upsert_organizations_from_records([record])
    admin_count_before = RorAdmin.objects.count()
    admin_pk_before = RorOrganization.all_objects.get(id="https://ror.org/adminreuse").admin_id

    updated = _record("https://ror.org/adminreuse")
    updated["admin"]["last_modified"] = {"date": "2025-01-01", "schema_version": "2.1"}
    ror_import.bulk_upsert_organizations_from_records([updated])

    assert RorAdmin.objects.count() == admin_count_before
    org = RorOrganization.all_objects.get(id="https://ror.org/adminreuse")
    assert org.admin_id == admin_pk_before
    assert org.admin.last_modified.date == "2025-01-01"


# ---------------------------------------------------------------------------
# Locations: GeonamesDetails cleanup on replace
# ---------------------------------------------------------------------------


def test_upsert_does_not_orphan_geonames_details_on_replace():
    """Replacing a changed organization's locations leaves no orphaned GeonamesDetails rows."""
    record = _record("https://ror.org/geoclean01")
    ror_import.bulk_upsert_organizations_from_records([record])
    assert GeonamesDetails.objects.count() == 1
    assert Geonames.objects.count() == 1

    updated = _record("https://ror.org/geoclean01", locations=[])
    updated["admin"]["last_modified"] = {"date": "2024-01-01", "schema_version": "2.1"}
    ror_import.bulk_upsert_organizations_from_records([updated])

    assert GeonamesDetails.objects.count() == 0
    assert Geonames.objects.count() == 0


def test_upsert_only_touches_child_rows_of_changed_organizations():
    """Upserting one changed org doesn't delete/recreate an unrelated unchanged org's rows."""
    record_a = _record("https://ror.org/isolatea1")
    record_b = _record("https://ror.org/isolateb1")
    ror_import.bulk_upsert_organizations_from_records([record_a, record_b])

    org_b_name_ids_before = set(
        RorOrganization.all_objects.get(id="https://ror.org/isolateb1").names.values_list(
            "id", flat=True
        )
    )

    updated_a = _record(
        "https://ror.org/isolatea1",
        names=[{"value": "Changed A", "types": ["label"], "lang": "en"}],
    )
    updated_a["admin"]["last_modified"] = {"date": "2024-02-02", "schema_version": "2.1"}
    ror_import.bulk_upsert_organizations_from_records([updated_a, record_b])

    org_b_name_ids_after = set(
        RorOrganization.all_objects.get(id="https://ror.org/isolateb1").names.values_list(
            "id", flat=True
        )
    )
    assert org_b_name_ids_after == org_b_name_ids_before


# ---------------------------------------------------------------------------
# Minimal / defensive records
# ---------------------------------------------------------------------------


def test_upsert_handles_record_with_no_optional_relations():
    """A record with empty lists for every relation still creates a bare organization."""
    record = _record(
        "https://ror.org/bareorg01",
        names=[],
        external_ids=[],
        links=[],
        locations=[],
        relationships=[],
    )

    info = ror_import.bulk_upsert_organizations_from_records([record])

    assert info.upsert_count == 1
    org = RorOrganization.all_objects.get(id="https://ror.org/bareorg01")
    assert org.names.count() == 0
    assert org.external_ids.count() == 0
    assert org.links.count() == 0
    assert org.locations.count() == 0
    assert org.relationships.count() == 0


def test_upsert_defaults_status_to_active_when_missing():
    """A record with no status field defaults to active, matching STATUS_ACTIVE."""
    record = _record("https://ror.org/nostatus01")
    del record["status"]

    ror_import.bulk_upsert_organizations_from_records([record])

    org = RorOrganization.all_objects.get(id="https://ror.org/nostatus01")
    assert org.status == RorOrganization.STATUS_ACTIVE
