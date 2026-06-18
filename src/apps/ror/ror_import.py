from __future__ import annotations

from typing import Any, Dict, List, Tuple

from django.db import transaction

from .models import RorOrganization, RorOrganizationName


def _extract_location_fields(record: Dict[str, Any]) -> Tuple[str, str, str]:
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


def parse_ror_record(record: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Parse a single ROR-like JSON record into RorOrganization and RorOrganizationName payloads.
    """
    ror_id = record["id"]
    name = record.get("name") or ""
    status = record.get("status") or RorOrganization.STATUS_ACTIVE
    types = record.get("types") or []
    country_code, country_subdivision_code, continent_code = _extract_location_fields(
        record
    )

    org_data: Dict[str, Any] = {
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

    names: List[Dict[str, Any]] = []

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
    payload_names: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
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


def _normalize_names_from_model(model_names) -> List[Dict[str, Any]]:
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


@transaction.atomic
def upsert_organization_from_record(
    record: Dict[str, Any],
    existing_orgs: dict[str, RorOrganization] | None = None,
) -> RorOrganization:
    """
    Create or update a RorOrganization and its names from a single ROR-like record.

    Idempotent by ROR ID: subsequent calls with the same ROR ID will update the
    existing RorOrganization and replace its names with the new set.
    """
    org_data, names_data = parse_ror_record(record)

    existing: RorOrganization | None = None

    if existing_orgs is None:
        try:
            existing = (
                RorOrganization.all_objects.prefetch_related("names")
                .get(ror_id=org_data["ror_id"])
            )
        except RorOrganization.DoesNotExist:
            existing = None
    else:
        existing = existing_orgs.get(org_data["ror_id"])

    if existing is not None:
        existing_org_data: Dict[str, Any] = {
            "status": existing.status,
            "primary_name": existing.primary_name,
            "types": existing.types,
            "country_code": existing.country_code,
            "country_subdivision_code": existing.country_subdivision_code,
            "continent_code": existing.continent_code,
            "external_ids": existing.external_ids,
            "locations": existing.locations,
            "links": existing.links,
            "redirects": existing.redirects,
            "relationships": existing.relationships,
            "raw_record": existing.raw_record,
        }
        incoming_defaults = {k: v for k, v in org_data.items() if k != "ror_id"}

        existing_names = _normalize_names_from_model(existing.names.all())
        incoming_names = _normalize_names_from_payload(names_data)

        if existing_org_data == incoming_defaults and existing_names == incoming_names:
            return existing

    org, _created = RorOrganization.all_objects.update_or_create(
        ror_id=org_data["ror_id"],
        defaults={k: v for k, v in org_data.items() if k != "ror_id"},
    )

    org.names.all().delete()
    RorOrganizationName.objects.bulk_create(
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

    return org
