from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.ror.models import RorOrganization

pytestmark = [pytest.mark.django_db]


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

_TWO_RECORDS = [
    {
        "id": "https://ror.org/000000101",
        "name": "Fetch Org One",
        "status": "active",
        "types": ["Education"],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [{"value": "Fetch Org One", "type": "label", "lang": "en", "primary": True}],
    },
    {
        "id": "https://ror.org/000000102",
        "name": "Fetch Org Two",
        "status": "inactive",
        "types": ["Healthcare"],
        "locations": [],
        "external_ids": {},
        "links": [],
        "redirects": [],
        "relationships": [],
        "names": [{"value": "Fetch Org Two", "type": "label", "lang": "en", "primary": True}],
    },
]


def _write_dump(path: Path, records=None) -> Path:
    path.write_text(json.dumps(records if records is not None else _TWO_RECORDS), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# fetch_ror_dump
# ---------------------------------------------------------------------------

def test_fetch_ror_dump_upserts_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mocking the downloader, fetch_ror_dump upserts all records from the dump."""
    dump_path = _write_dump(tmp_path / "ror.json")

    from apps.ror.management.commands import fetch_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path)

    call_command("fetch_ror_dump")

    assert RorOrganization.all_objects.count() == 2
    assert RorOrganization.all_objects.filter(ror_id="https://ror.org/000000101").exists()
    assert RorOrganization.all_objects.filter(ror_id="https://ror.org/000000102").exists()


def test_fetch_ror_dump_propagates_zenodo_errors(monkeypatch: pytest.MonkeyPatch):
    """ZenodoClientError from the downloader bubbles out of the command."""
    from apps.ror.management.commands import fetch_ror_dump as cmd_module
    from apps.ror.zenodo_client import ZenodoClientError

    def _fail(dest_dir, cleanup_archive):
        raise ZenodoClientError("simulated failure")

    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", _fail)

    with pytest.raises(ZenodoClientError):
        call_command("fetch_ror_dump")


def test_fetch_ror_dump_creates_dest_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """fetch_ror_dump creates --dest-dir when it does not exist yet."""
    dest = tmp_path / "new_subdir"
    assert not dest.exists()

    dump_path = _write_dump(tmp_path / "ror.json")
    from apps.ror.management.commands import fetch_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path)

    call_command("fetch_ror_dump", dest_dir=str(dest))

    assert dest.exists()


def test_fetch_ror_dump_passes_dest_dir_to_downloader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The dest_dir option is forwarded to download_latest_ror_dump."""
    dump_path = _write_dump(tmp_path / "ror.json")
    received: list[Path] = []

    def _capture(dest_dir, cleanup_archive):
        received.append(dest_dir)
        return dump_path

    from apps.ror.management.commands import fetch_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", _capture)

    call_command("fetch_ror_dump", dest_dir=str(tmp_path))

    assert received == [tmp_path]


# ---------------------------------------------------------------------------
# load_ror_dump — explicit --file
# ---------------------------------------------------------------------------

def test_load_ror_dump_with_explicit_file(tmp_path: Path):
    """load_ror_dump --file loads organizations from the given path."""
    json_path = _write_dump(tmp_path / "ror.json")

    call_command("load_ror_dump", file=str(json_path))

    assert RorOrganization.all_objects.count() == 2


def test_load_ror_dump_with_truncate_existing(tmp_path: Path):
    """--truncate-existing removes all previous orgs before loading."""
    RorOrganization.all_objects.create(
        ror_id="https://ror.org/999999999",
        primary_name="To Be Removed",
        country_code="FI",
        raw_record={"id": "https://ror.org/999999999"},
    )

    json_path = _write_dump(tmp_path / "ror.json", records=[_TWO_RECORDS[0]])

    call_command("load_ror_dump", file=str(json_path), truncate_existing=True)

    all_orgs = list(RorOrganization.all_objects.all())
    assert len(all_orgs) == 1
    assert all_orgs[0].ror_id == "https://ror.org/000000101"


def test_load_ror_dump_explicit_file_not_found(tmp_path: Path):
    """A non-existent --file path exits with a SystemExit."""
    with pytest.raises(SystemExit):
        call_command("load_ror_dump", file=str(tmp_path / "missing.json"))


# ---------------------------------------------------------------------------
# load_ror_dump — auto-discover from default data dir
# ---------------------------------------------------------------------------

def test_load_ror_dump_auto_discovers_json_in_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Without --file, the command picks the .json file from the data dir."""
    json_path = _write_dump(tmp_path / "ror-dump.json")

    import apps.ror.management.commands.load_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "_DEFAULT_DATA_DIR", tmp_path)

    call_command("load_ror_dump")

    assert RorOrganization.all_objects.count() == 2


def test_load_ror_dump_no_json_in_data_dir_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Without --file and an empty data dir, the command exits with SystemExit."""
    import apps.ror.management.commands.load_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "_DEFAULT_DATA_DIR", tmp_path)

    with pytest.raises(SystemExit):
        call_command("load_ror_dump")


def test_load_ror_dump_multiple_json_files_uses_last_alphabetically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """With multiple .json files, the last alphabetically is used and a warning is printed."""
    _write_dump(tmp_path / "a-dump.json", records=[_TWO_RECORDS[0]])
    _write_dump(tmp_path / "z-dump.json", records=[_TWO_RECORDS[1]])

    import apps.ror.management.commands.load_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "_DEFAULT_DATA_DIR", tmp_path)

    out = StringIO()
    call_command("load_ror_dump", stdout=out)

    assert RorOrganization.all_objects.count() == 1
    assert RorOrganization.all_objects.filter(ror_id="https://ror.org/000000102").exists()


# ---------------------------------------------------------------------------
# _ror_upsert helpers
# ---------------------------------------------------------------------------

def test_load_ror_records_from_json_reads_array(tmp_path: Path):
    """load_ror_records_from_json reads a JSON array from disk."""
    from apps.ror.management.commands._ror_upsert import load_ror_records_from_json

    path = tmp_path / "records.json"
    path.write_text(json.dumps(_TWO_RECORDS), encoding="utf-8")

    records = load_ror_records_from_json(path)

    assert len(records) == 2
    assert records[0]["id"] == "https://ror.org/000000101"


def test_load_ror_records_from_json_raises_for_non_array(tmp_path: Path):
    """load_ror_records_from_json raises ValueError when the root is not a list."""
    from apps.ror.management.commands._ror_upsert import load_ror_records_from_json

    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"not": "a list"}), encoding="utf-8")

    with pytest.raises(ValueError, match="Expected top-level JSON array"):
        load_ror_records_from_json(path)


def test_upsert_ror_records_creates_database_rows():
    """upsert_ror_records inserts all supplied records and returns the count."""
    from apps.ror.management.commands._ror_upsert import upsert_ror_records

    out = StringIO()
    total = upsert_ror_records(_TWO_RECORDS, stdout=out, progress_every=0)

    assert total == 2
    assert RorOrganization.all_objects.count() == 2


def test_upsert_ror_records_empty_list_returns_zero():
    """upsert_ror_records with an empty list returns 0 without error."""
    from apps.ror.management.commands._ror_upsert import upsert_ror_records

    out = StringIO()
    total = upsert_ror_records([], stdout=out)

    assert total == 0
    assert RorOrganization.all_objects.count() == 0


def test_upsert_ror_records_emits_progress_at_interval():
    """upsert_ror_records writes a progress line every progress_every records."""
    from apps.ror.management.commands._ror_upsert import upsert_ror_records

    out = StringIO()
    upsert_ror_records(_TWO_RECORDS, stdout=out, progress_every=1)

    output = out.getvalue()
    assert "Upserted 1 ROR records so far" in output
    assert "Upserted 2 ROR records so far" in output
