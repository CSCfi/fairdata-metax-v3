from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from apps.ror.management.commands._ror_upsert import load_ror_records_from_json, upsert_ror_records
from apps.ror.models import RorOrganization

_DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"


class Command(BaseCommand):
    help = "Load an initial ROR data dump JSON file into the database."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--file",
            dest="file",
            default=None,
            help=(
                "Path to the ROR JSON dump file. "
                "If omitted, the command looks for a single .json file in src/apps/ror/data/."
            ),
        )
        parser.add_argument(
            "--truncate-existing",
            action="store_true",
            dest="truncate_existing",
            help="Remove existing organizations before loading the dump.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            dest="batch_size",
            default=1000,
            help=(
                "Deprecated (ignored). Kept for compatibility; the command now uses "
                "the same upsert strategy as fetch_ror_dump."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:  # type: ignore[override]
        if options["file"] is not None:
            file_path = Path(options["file"])
        else:
            candidates = sorted(
                _DEFAULT_DATA_DIR.glob("*.json"),
                key=lambda p: m.group(0) if (m := re.search(r"\d{4}-\d{2}-\d{2}", p.name)) else p.name,
            )
            if not candidates:
                raise SystemExit(
                    f"No .json dump file found in {_DEFAULT_DATA_DIR}. "
                    "Run fetch_ror_dump first, or pass --file explicitly."
                )
            if len(candidates) > 1:
                self.stdout.write(
                    self.style.WARNING(
                        f"Multiple .json files found in {_DEFAULT_DATA_DIR}; using {candidates[-1].name}."
                    )
                )
            file_path = candidates[-1]

        truncate_existing: bool = options.get("truncate_existing", False)

        if not file_path.exists():
            raise SystemExit(f"File not found: {file_path}")

        if truncate_existing:
            self.stdout.write("Truncating existing organizations…")
            RorOrganization.all_objects.all().delete()

        self.stdout.write(f"Loading ROR data from {file_path}…")
        records = load_ror_records_from_json(file_path)
        total = upsert_ror_records(records, stdout=self.stdout, progress_every=10_000)

        self.stdout.write(self.style.SUCCESS(f"Loaded {total} ROR records."))
