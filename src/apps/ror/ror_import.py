from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db import transaction

from .models import (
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


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _is_unchanged(existing_admin: RorAdmin | None, incoming_last_modified: dict) -> bool:
    """
    ROR bumps admin.last_modified.date whenever any part of a record changes, so it
    doubles as a cheap change marker - no need to fetch or diff every child relation.
    """
    if existing_admin is None:
        return False
    lm = existing_admin.last_modified
    return lm.date == (incoming_last_modified.get("date") or "") and lm.schema_version == str(
        incoming_last_modified.get("schema_version") or ""
    )


@dataclass
class RorUpsertInfo:
    orgs: list[RorOrganization]
    org_count: int
    upsert_count: int


@transaction.atomic
def bulk_upsert_organizations_from_records(
    records: list[dict[str, Any]], return_orgs: bool = True
) -> RorUpsertInfo:
    """
    Create or update RorOrganization rows and all of their related rows
    (admin, names, external ids, links, locations, relationships) from
    ROR schema 2.1 records.

    Idempotent by ROR ID: subsequent calls with the same ROR ID fully
    replace that organization's related rows with the new set. Records whose
    admin.last_modified is unchanged from what's stored are skipped without
    touching any of their child rows.

    Set return_orgs=False to save resources by not returning the organizations.
    """
    ids = [record["id"] for record in records]
    existing_by_id = (
        RorOrganization.all_objects.filter(id__in=ids)
        .select_related("admin", "admin__created", "admin__last_modified")
        .in_bulk(field_name="id")
    )

    org_count = 0
    unchanged_orgs = []
    changed_orgs = []
    changed_existing_ids = []
    admin_dates_to_create: list[RorAdminDate] = []
    admins_to_create: list[RorAdmin] = []
    pending_new_admins: list[tuple[RorOrganization, RorAdmin]] = []
    admin_dates_to_update: list[RorAdminDate] = []
    names: list[RorOrganizationName] = []
    external_ids: list[RorExternalId] = []
    links: list[RorOrgLink] = []
    relationships: list[RorRelationship] = []
    geonames_details_to_create: list[GeonamesDetails] = []
    pending_locations: list[tuple[RorOrganization, int, GeonamesDetails]] = []

    for record in records:
        org_id = record["id"]
        org_count += 1
        existing = existing_by_id.get(org_id)
        admin_data = record.get("admin") or {}

        if existing is not None and _is_unchanged(
            existing.admin, admin_data.get("last_modified") or {}
        ):
            unchanged_orgs.append(existing)
            continue

        org = RorOrganization(
            id=org_id,
            status=record.get("status") or RorOrganization.STATUS_ACTIVE,
            domains=sorted(record.get("domains") or []),
            established=record.get("established"),
            types=sorted(record.get("types") or []),
        )

        created_data = admin_data.get("created") or {}
        modified_data = admin_data.get("last_modified") or {}

        if existing is not None and existing.admin is not None:
            admin = existing.admin
            admin.created.date = created_data.get("date", "")
            admin.created.schema_version = str(created_data.get("schema_version") or "")
            admin.last_modified.date = modified_data.get("date", "")
            admin.last_modified.schema_version = str(modified_data.get("schema_version") or "")
            admin_dates_to_update.extend([admin.created, admin.last_modified])
            org.admin = admin
        else:
            created_date = RorAdminDate(
                date=created_data.get("date", ""),
                schema_version=str(created_data.get("schema_version") or ""),
            )
            modified_date = RorAdminDate(
                date=modified_data.get("date", ""),
                schema_version=str(modified_data.get("schema_version") or ""),
            )
            admin_dates_to_create.extend([created_date, modified_date])
            admin = RorAdmin(created=created_date, last_modified=modified_date)
            admins_to_create.append(admin)
            pending_new_admins.append((org, admin))

        changed_orgs.append(org)
        if existing is not None:
            changed_existing_ids.append(org_id)

        for n in record.get("names") or []:
            names.append(
                RorOrganizationName(
                    organization=org,
                    value=n.get("value", ""),
                    types=sorted(n.get("types") or []),
                    lang=n.get("lang") or "",
                )
            )
        for e in record.get("external_ids") or []:
            external_ids.append(
                RorExternalId(
                    organization=org,
                    all=sorted(e.get("all") or []),
                    preferred=e.get("preferred"),
                    type=e.get("type") or "",
                )
            )
        for link in record.get("links") or []:
            links.append(
                RorOrgLink(organization=org, type=link.get("type") or "", value=link.get("value") or "")
            )
        for r in record.get("relationships") or []:
            relationships.append(
                RorRelationship(
                    organization=org,
                    ror_id=r.get("id", ""),
                    type=r.get("type") or "",
                    label=r.get("label") or "",
                )
            )
        for loc in record.get("locations") or []:
            details = loc.get("geonames_details") or {}
            geonames_details = GeonamesDetails(
                continent_code=(details.get("continent_code") or "").lower(),
                continent_name=details.get("continent_name") or "",
                country_code=details.get("country_code") or "",
                country_name=details.get("country_name") or "",
                country_subdivision_code=details.get("country_subdivision_code") or "",
                country_subdivision_name=details.get("country_subdivision_name") or "",
                lat=_to_decimal(details.get("lat")),
                lng=_to_decimal(details.get("lng")),
                name=details.get("name") or "",
            )
            geonames_details_to_create.append(geonames_details)
            pending_locations.append((org, loc.get("geonames_id"), geonames_details))

    upsert_count = len(changed_orgs)

    if admin_dates_to_create:
        RorAdminDate.objects.bulk_create(admin_dates_to_create)
    if admins_to_create:
        RorAdmin.objects.bulk_create(admins_to_create)
        for org, admin in pending_new_admins:
            org.admin = admin
    if admin_dates_to_update:
        RorAdminDate.objects.bulk_update(admin_dates_to_update, ["date", "schema_version"])

    RorOrganization.all_objects.bulk_create(
        changed_orgs,
        update_conflicts=True,
        unique_fields=["id"],
        update_fields=["admin", "domains", "established", "status", "types"],
    )

    if changed_existing_ids:
        RorOrganizationName.objects.filter(organization_id__in=changed_existing_ids).delete()
        RorExternalId.objects.filter(organization_id__in=changed_existing_ids).delete()
        RorOrgLink.objects.filter(organization_id__in=changed_existing_ids).delete()
        RorRelationship.objects.filter(organization_id__in=changed_existing_ids).delete()
        # Deleting GeonamesDetails cascades onto the Geonames rows pointing at it.
        GeonamesDetails.objects.filter(geonames__organization_id__in=changed_existing_ids).delete()

    if names:
        RorOrganizationName.objects.bulk_create(names)
    if external_ids:
        RorExternalId.objects.bulk_create(external_ids)
    if links:
        RorOrgLink.objects.bulk_create(links)
    if relationships:
        RorRelationship.objects.bulk_create(relationships)
    if geonames_details_to_create:
        GeonamesDetails.objects.bulk_create(geonames_details_to_create)
        Geonames.objects.bulk_create(
            [
                Geonames(organization=org, geonames_id=geonames_id, geonames_details=details)
                for org, geonames_id, details in pending_locations
            ]
        )

    orgs = (unchanged_orgs + changed_orgs) if return_orgs else []
    return RorUpsertInfo(orgs=orgs, org_count=org_count, upsert_count=upsert_count)
