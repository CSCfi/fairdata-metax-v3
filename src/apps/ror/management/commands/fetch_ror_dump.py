from __future__ import annotations

from itertools import batched
from pathlib import Path
from typing import Any

import ijson
from cachalot.api import cachalot_disabled
from django.core.management.base import BaseCommand, CommandParser

from apps.ror.models import RorOrganization
from apps.ror.ror_import import RorUpsertInfo, bulk_upsert_organizations_from_records
from apps.ror.zenodo_client import download_latest_ror_dump

_DEFAULT_DEST_DIR = Path(__file__).resolve().parent.parent.parent / "data"


class Command(BaseCommand):
    help = "Fetch the latest ROR data dump from Zenodo and upsert it into the database."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dest-dir",
            dest="dest_dir",
            default=str(_DEFAULT_DEST_DIR),
            help="Directory where the downloaded dump is stored (default: src/apps/ror/data/).",
        )
        parser.add_argument(
            "--cleanup", action="store_true", help="Try cleaning up the dump file after use."
        )
        parser.add_argument(
            "--source-url",
            dest="source_url",
            default=None,
            type=str,
            help="URL of the Zenodo record containing the ROR. The newest package is downloaded from the Zenodo by default.",
        )
        parser.add_argument(
            "--batch-size",
            dest="batch_size",
            default=2000,
            type=int,
            help="Number of records to upsert in a single batch.",
        )
        parser.add_argument(
            "--flush",
            action="store_true",
            help="flush the Ror related data. Script does not fetch new dump or write anything when flushing."
        )

    def _get_dump_file_path(self, source_url, dest_dir):
        if not source_url:
            self.stdout.write("Fetching latest ROR dump from Zenodo…")
            return download_latest_ror_dump(dest_dir=dest_dir, cleanup_archive=True)
        if source_url.startswith("https://"):
            self.stdout.write(
                "Warning: Support for custom HTTP urls is not implemented and are ignored right now. Downloading latest file."
            )
            return download_latest_ror_dump(dest_dir=dest_dir, cleanup_archive=True)
        if source_url.startswith("file://"):
            return Path(source_url[7:])
        raise ValueError("invalid value for the parameter source_url, expected url")

    def handle(self, *args: Any, **options: Any) -> None:  # type: ignore[override]
        flush = options["flush"]
        if flush:
            self.stdout.write("Flushing Ror Organizations")
            res = RorOrganization.all_objects.all().delete()
            self.stdout.write(f"Flush summary: {res}")
            return

        dest_dir = Path(options["dest_dir"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        cleanup = options["cleanup"]
        source_url = options["source_url"]
        batch_size = options["batch_size"]

        dump_path = self._get_dump_file_path(source_url, dest_dir)
        self.stdout.write(f"ROR using dump: {dump_path}")

        batch_count = 0
        total = 0
        with cachalot_disabled(), open(dump_path, "rb") as f:
            items = ijson.items(f, "item", use_float=True)
            for batch in batched(items, batch_size):
                self.stdout.write(f"Processing {len(batch)} ROR records...")
                batch_count += 1
                info: RorUpsertInfo = bulk_upsert_organizations_from_records(
                    batch, return_orgs=False
                )
                total += info.org_count
                changed = info.upsert_count
                unchanged = info.org_count - changed
                self.stdout.write(
                    f"Upserted {changed}, unchanged {unchanged}, total {total} ROR records..."
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {total} ROR records in {batch_count} batches from fetched dump."
            )
        )

        if cleanup:
            self.stdout.write("Cleaning up files...")
            dump_path.unlink()
            self.stdout.write(self.style.SUCCESS("Done!"))
