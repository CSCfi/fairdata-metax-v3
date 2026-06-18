from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.ror.management.commands._ror_upsert import load_ror_records_from_json, upsert_ror_records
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

    def handle(self, *args: Any, **options: Any) -> None:  # type: ignore[override]
        dest_dir = Path(options["dest_dir"])
        dest_dir.mkdir(parents=True, exist_ok=True)

        self.stdout.write("Fetching latest ROR dump from Zenodo…")
        dump_path = download_latest_ror_dump(dest_dir=dest_dir, cleanup_archive=True)
        self.stdout.write(f"Downloaded ROR dump to {dump_path}")

        self.stdout.write("Loading ROR dump JSON into memory…")
        records = load_ror_records_from_json(dump_path)
        total = upsert_ror_records(records, stdout=self.stdout, progress_every=10_000)

        self.stdout.write(self.style.SUCCESS(f"Upserted {total} ROR records from fetched dump."))
