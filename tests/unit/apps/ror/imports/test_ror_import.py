from __future__ import annotations

import pytest

from apps.ror.models import RorOrganization, RorOrganizationName
from apps.ror import ror_import

pytestmark = [pytest.mark.django_db]


_MINIMAL_RECORD = {
    "id": "https://ror.org/012345678",
    "name": "Example University",
    "status": "active",
    "types": ["Education"],
    "locations": [
        {
            "geonames_details": {
                "country_code": "FI",
                "continent_code": "EU",
                "administrative_area": "Uusimaa",
            }
        }
    ],
    "external_ids": {"ror": {"all": ["012345678"]}},
    "links": ["https://www.example.fi"],
    "redirects": [],
    "relationships": [],
    "names": [
        {"value": "Example University", "type": "label", "lang": "en", "primary": True},
        {"value": "Esimerkkikorkeakoulu", "type": "alias", "lang": "fi", "primary": False},
    ],
}


# ---------------------------------------------------------------------------
# parse_ror_record (T-15)
# ---------------------------------------------------------------------------

def test_parse_ror_record_returns_org_and_names_payloads():
    """parse_ror_record extracts all fields into org_data and names_data."""
    org_data, names_data = ror_import.parse_ror_record(_MINIMAL_RECORD)

    assert org_data["ror_id"] == "https://ror.org/012345678"
    assert org_data["primary_name"] == "Example University"
    assert org_data["status"] == "active"
    assert org_data["country_code"] == "FI"
    assert org_data["country_subdivision_code"] == "Uusimaa"
    assert org_data["continent_code"] == "EU"
    assert org_data["external_ids"]["ror"]["all"] == ["012345678"]
    assert org_data["raw_record"] is _MINIMAL_RECORD

    assert len(names_data) == 2
    label = next(n for n in names_data if n["type"] == "label")
    alias = next(n for n in names_data if n["type"] == "alias")
    assert label["name"] == "Example University"
    assert label["is_primary"] is True
    assert label["language"] == "en"
    assert alias["name"] == "Esimerkkikorkeakoulu"
    assert alias["is_primary"] is False
    assert alias["language"] == "fi"


def test_parse_ror_record_falls_back_to_top_level_name_when_names_missing():
    """When no names array, the top-level name is used as primary label."""
    record = {
        "id": "https://ror.org/nnames0001",
        "name": "Fallback University",
        "status": "active",
        "types": [],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
    }

    org_data, names_data = ror_import.parse_ror_record(record)

    assert len(names_data) == 1
    assert names_data[0]["name"] == "Fallback University"
    assert names_data[0]["type"] == RorOrganizationName.NAME_TYPE_LABEL
    assert names_data[0]["is_primary"] is True


def test_parse_ror_record_extracts_location_from_country_fallback():
    """When geonames_details is absent, country.country_code is used."""
    record = {
        "id": "https://ror.org/locfall01",
        "name": "Country Fallback Org",
        "status": "active",
        "types": [],
        "locations": [{"country": {"country_code": "SE", "country_subdivision": "Stockholm"}}],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [],
    }

    org_data, _ = ror_import.parse_ror_record(record)

    assert org_data["country_code"] == "SE"
    assert org_data["country_subdivision_code"] == "Stockholm"
    assert org_data["continent_code"] == ""


def test_parse_ror_record_returns_empty_location_fields_when_no_locations():
    """When locations is empty, country/continent fields are empty strings."""
    record = {
        "id": "https://ror.org/noloc0001",
        "name": "No Location Org",
        "status": "active",
        "types": [],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [],
    }

    org_data, _ = ror_import.parse_ror_record(record)

    assert org_data["country_code"] == ""
    assert org_data["country_subdivision_code"] == ""
    assert org_data["continent_code"] == ""


# ---------------------------------------------------------------------------
# upsert_organization_from_record
# ---------------------------------------------------------------------------

def test_upsert_creates_org_and_names_from_record():
    """Upserting a record creates a RorOrganization with its names."""
    org = ror_import.upsert_organization_from_record(_MINIMAL_RECORD)

    assert org.id is not None
    assert org.ror_id == "https://ror.org/012345678"
    assert org.primary_name == "Example University"
    assert org.status == "active"
    assert org.country_code == "FI"
    assert {n.name for n in org.names.all()} == {"Example University", "Esimerkkikorkeakoulu"}


def test_upsert_is_idempotent_updates_existing_record():
    """Upserting the same ROR ID twice updates the org, doesn't create a duplicate."""
    first_record = {
        "id": "https://ror.org/000000001",
        "name": "First Name",
        "status": "active",
        "types": ["Education"],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [{"value": "First Name", "type": "label", "lang": "en", "primary": True}],
    }
    second_record = {**first_record, "name": "Updated Name", "status": "inactive",
                     "names": [{"value": "Updated Name", "type": "label", "lang": "en", "primary": True}]}

    first_org = ror_import.upsert_organization_from_record(first_record)
    second_org = ror_import.upsert_organization_from_record(second_record)

    assert first_org.id == second_org.id
    assert RorOrganization.all_objects.count() == 1
    updated = RorOrganization.all_objects.get()
    assert updated.primary_name == "Updated Name"
    assert updated.status == "inactive"
    assert list(updated.names.values_list("name", flat=True)) == ["Updated Name"]


def test_upsert_skips_writes_when_record_unchanged():
    """Upserting an identical record twice preserves existing DB row IDs."""
    record = {
        "id": "https://ror.org/999999999",
        "name": "No Change University",
        "status": "active",
        "types": ["Education"],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [{"value": "No Change University", "type": "label", "lang": "en", "primary": True}],
    }

    first_org = ror_import.upsert_organization_from_record(record)
    first_name_ids = {n.id for n in first_org.names.all()}

    second_org = ror_import.upsert_organization_from_record(record)
    second_name_ids = {n.id for n in second_org.names.all()}

    assert second_org.id == first_org.id
    assert second_name_ids == first_name_ids


def test_upsert_uses_prefetched_existing_orgs_map():
    """Providing an existing_orgs mapping avoids an extra DB lookup."""
    record = {
        "id": "https://ror.org/777777777",
        "name": "Prefetched Org",
        "status": "active",
        "types": [],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [{"value": "Prefetched Org", "type": "label", "lang": "en", "primary": True}],
    }

    first_org = ror_import.upsert_organization_from_record(record)
    existing_orgs = {
        first_org.ror_id: RorOrganization.all_objects.prefetch_related("names").get(pk=first_org.pk)
    }

    second_org = ror_import.upsert_organization_from_record(record, existing_orgs=existing_orgs)

    assert second_org.id == first_org.id


# ---------------------------------------------------------------------------
# parse_ror_record — additional name edge cases
# ---------------------------------------------------------------------------

def test_parse_ror_record_accepts_name_key_in_names_array():
    """Names using 'name' key (instead of 'value') are parsed correctly."""
    record = {
        "id": "https://ror.org/namekey001",
        "name": "Name Key Org",
        "status": "active",
        "types": [],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [
            {"name": "Name Key Org", "type": "label", "lang": "en", "primary": True}
        ],
    }

    _, names_data = ror_import.parse_ror_record(record)

    assert len(names_data) == 1
    assert names_data[0]["name"] == "Name Key Org"


def test_parse_ror_record_skips_names_with_empty_value():
    """Name entries with neither 'value' nor 'name' are silently skipped."""
    record = {
        "id": "https://ror.org/emptyname01",
        "name": "Empty Name Org",
        "status": "active",
        "types": [],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [
            {"value": "", "type": "label", "lang": "en", "primary": False},
            {"value": "Real Name", "type": "label", "lang": "en", "primary": True},
        ],
    }

    _, names_data = ror_import.parse_ror_record(record)

    assert len(names_data) == 1
    assert names_data[0]["name"] == "Real Name"


def test_extract_location_uses_state_when_administrative_area_absent():
    """geonames_details.state is used when administrative_area is not present."""
    record = {
        "id": "https://ror.org/stateloc01",
        "name": "State Org",
        "status": "active",
        "types": [],
        "locations": [
            {"geonames_details": {"country_code": "US", "continent_code": "NA", "state": "California"}}
        ],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [],
    }

    org_data, _ = ror_import.parse_ror_record(record)

    assert org_data["country_code"] == "US"
    assert org_data["country_subdivision_code"] == "California"
    assert org_data["continent_code"] == "NA"
