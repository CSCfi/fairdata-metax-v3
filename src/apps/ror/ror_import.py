from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db import transaction

from .models import RorOrganization, RorOrganizationName


def _extract_location_fields(record: dict[str, Any]) -> tuple[str, str, str]:
    """
    Extract country_code, country_subdivision_code and continent_code from
    the first location entry, if present.
    """
    locations = record.get("locations") or []
    if not locations:
        return "", "", ""

    first = locations[0] or {}
    # Prefer geonames_details as per ROR schema; fall back to country.
    geonames = first.get("geonames_details") or {}
    country = first.get("country") or {}

    country_code = geonames.get("country_code") or country.get("country_code") or ""
    continent_code = geonames.get("continent_code") or ""
    subdivision = (
        geonames.get("administrative_area")
        or geonames.get("state")
        or country.get("country_subdivision")
        or ""
    )
    return country_code, subdivision, continent_code


def parse_ror_record(record: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Parse a single ROR-like JSON record into RorOrganization and RorOrganizationName payloads.
    """
    ror_id = record["id"]
    name = record.get("name") or ""
    status = record.get("status") or RorOrganization.STATUS_ACTIVE
    types = record.get("types") or []
    country_code, country_subdivision_code, continent_code = _extract_location_fields(record)

    org_data: dict[str, Any] = {
        "ror_id": ror_id,
        "status": status,
        "primary_name": name,
        "types": types,
        "country_code": country_code,
        "country_subdivision_code": country_subdivision_code,
        "continent_code": continent_code,
        "external_ids": record.get("external_ids") or {},
        "locations": record.get("locations") or [],
        "links": record.get("links") or [],
        "redirects": record.get("redirects") or [],
        "relationships": record.get("relationships") or [],
        "raw_record": record,
    }

    names: list[dict[str, Any]] = []

    record_names = record.get("names") or []
    if record_names:
        for n in record_names:
            value = n.get("value") or n.get("name") or ""
            if not value:
                continue
            names.append(
                {
                    "name": value,
                    "type": n.get("type") or RorOrganizationName.NAME_TYPE_LABEL,
                    "language": n.get("lang") or "",
                    "is_primary": bool(n.get("primary")),
                }
            )
    elif name:
        # Fall back to the top-level name if there is no names array.
        names.append(
            {
                "name": name,
                "type": RorOrganizationName.NAME_TYPE_LABEL,
                "language": "",
                "is_primary": True,
            }
        )

    return org_data, names


_NAME_SORT_KEY = lambda x: (x["name"], x["type"], x["language"], x["is_primary"])


def _normalize_names_from_payload(
    payload_names: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return sorted(
        [
            {
                "name": n["name"],
                "type": n["type"],
                "language": n["language"],
                "is_primary": bool(n["is_primary"]),
            }
            for n in payload_names
        ],
        key=_NAME_SORT_KEY,
    )


def _normalize_names_from_model(model_names) -> list[dict[str, Any]]:
    return sorted(
        [
            {
                "name": n.name,
                "type": n.type,
                "language": n.language,
                "is_primary": bool(n.is_primary),
            }
            for n in model_names
        ],
        key=_NAME_SORT_KEY,
    )


@dataclass
class RorUpsertInfo:
    orgs: list[RorOrganization]
    org_count: int
    upsert_count: int


@transaction.atomic
def bulk_upsert_organizations_from_records(
    records: list[dict[str, Any]], return_orgs=True
) -> RorUpsertInfo:
    """
    Create or update a RorOrganization and its names from a single ROR-like record.

    Idempotent by ROR ID: subsequent calls with the same ROR ID will update the
    existing RorOrganization and replace its names with the new set.

    Set return_orgs=False to save resources by not returning the organizations.
    """

    ids = [record["id"] for record in records]
    existing_by_ror_id = (
        RorOrganization.all_objects.filter(ror_id__in=ids)
        .prefetch_related("names")
        .in_bulk(field_name="ror_id")
    )

    update_fields = [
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
        "raw_record",
    ]

    org_count = 0
    orgs = []
    orgs_to_upsert = []
    names = []
    for record in records:
        org_data, names_data = parse_ror_record(record)
        org: RorOrganization | None = existing_by_ror_id.pop(org_data["ror_id"], None)
        if org is None:
            org = RorOrganization(ror_id=org_data["ror_id"])
        org_count += 1
        if return_orgs:
            orgs.append(org)

        changed = org._state.adding  # new orgs are always changed
        for field in update_fields:
            old_value = getattr(org, field)
            new_value = org_data.get(field)
            if new_value != old_value:
                changed = True
                setattr(org, field, org_data.get(field))

        # Check if names have changed
        if not changed:
            existing_names = _normalize_names_from_model(org.names.all())
            incoming_names = _normalize_names_from_payload(names_data)

            if incoming_names == existing_names:
                continue

        # Organization is new or changed, needs upsert
        orgs_to_upsert.append(org)
        names.extend(
            [
                RorOrganizationName(
                    organization=org,
                    name=n["name"],
                    type=n["type"],
                    language=n["language"],
                    is_primary=n["is_primary"],
                )
                for n in names_data
            ]
        )

    upsert_count = len(orgs_to_upsert)
    RorOrganization.all_objects.bulk_create(
        orgs_to_upsert, update_conflicts=True, unique_fields=["id"], update_fields=update_fields
    )

    # Replace RorOrganizationNames for changed orgs
    changed_ids = [org.id for org in orgs_to_upsert]
    RorOrganizationName.objects.filter(organization_id__in=changed_ids).delete()
    RorOrganizationName.objects.bulk_create(names)

    return RorUpsertInfo(orgs=orgs, org_count=org_count, upsert_count=upsert_count)
