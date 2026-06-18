from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from django.db import transaction

from apps.ror.models import RorOrganization
from apps.ror.ror_import import upsert_organization_from_record


def load_ror_records_from_json(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("Expected top-level JSON array of records.")
    return data


def upsert_ror_records(
    records: Sequence[dict[str, Any]],
    *,
    stdout: TextIO,
    progress_every: int = 10_000,
) -> int:
    """
    Upsert ROR records into the database.

    Preloads existing RorOrganization rows in one query to avoid N+1 lookups,
    then runs all upserts in a single transaction with periodic progress output.
    """
    total_records = len(records)
    stdout.write(f"Loaded {total_records} records from dump. Starting database upsert…\n")

    total = 0
    with transaction.atomic():
        ids = [record["id"] for record in records]
        existing_orgs = (
            RorOrganization.all_objects.filter(ror_id__in=ids)
            .prefetch_related("names")
            .in_bulk(field_name="ror_id")
        )
        for record in records:
            upsert_organization_from_record(
                record,
                existing_orgs=existing_orgs,
            )
            total += 1
            if progress_every > 0 and total % progress_every == 0:
                stdout.write(f"Upserted {total} ROR records so far…\n")

    return total
