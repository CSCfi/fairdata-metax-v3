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
# fetch_ror_dump — --source-url file://
# ---------------------------------------------------------------------------

def test_fetch_ror_dump_source_url_file_loads_local_dump(tmp_path: Path):
    """--source-url file://<path> loads a local dump without downloading."""
    json_path = _write_dump(tmp_path / "ror.json")

    call_command("fetch_ror_dump", source_url=f"file://{json_path}")

    assert RorOrganization.all_objects.count() == 2
    assert RorOrganization.all_objects.filter(ror_id="https://ror.org/000000101").exists()
    assert RorOrganization.all_objects.filter(ror_id="https://ror.org/000000102").exists()


def test_fetch_ror_dump_source_url_file_does_not_call_downloader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """--source-url file://<path> never calls download_latest_ror_dump."""
    json_path = _write_dump(tmp_path / "ror.json")

    from apps.ror.management.commands import fetch_ror_dump as cmd_module

    def _fail(dest_dir, cleanup_archive):
        raise AssertionError("downloader should not be called for file:// source_url")

    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", _fail)

    call_command("fetch_ror_dump", source_url=f"file://{json_path}")

    assert RorOrganization.all_objects.count() == 2


def test_fetch_ror_dump_source_url_file_missing_raises(tmp_path: Path):
    """A non-existent file:// path surfaces as a normal file-not-found error."""
    with pytest.raises(OSError):
        call_command("fetch_ror_dump", source_url=f"file://{tmp_path / 'missing.json'}")


def test_fetch_ror_dump_source_url_https_falls_back_to_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """--source-url https://... is not implemented: it warns and downloads the latest dump instead."""
    dump_path = _write_dump(tmp_path / "ror.json")

    from apps.ror.management.commands import fetch_ror_dump as cmd_module
    monkeypatch.setattr(cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path)

    out = StringIO()
    call_command("fetch_ror_dump", source_url="https://example.org/some-dump.json", stdout=out)

    assert "not implemented" in out.getvalue()
    assert RorOrganization.all_objects.count() == 2


def test_fetch_ror_dump_source_url_invalid_scheme_raises(tmp_path: Path):
    """A source_url that is neither file:// nor https:// raises ValueError."""
    with pytest.raises(ValueError, match="invalid value for the parameter source_url"):
        call_command("fetch_ror_dump", source_url="ftp://example.org/dump.json")


# ---------------------------------------------------------------------------
# fetch_ror_dump — --batch-size
# ---------------------------------------------------------------------------

def test_fetch_ror_dump_batch_size_splits_into_multiple_batches(tmp_path: Path):
    """A --batch-size smaller than the record count upserts in multiple batches."""
    json_path = _write_dump(tmp_path / "ror.json")

    out = StringIO()
    call_command("fetch_ror_dump", source_url=f"file://{json_path}", batch_size=1, stdout=out)

    assert RorOrganization.all_objects.count() == 2
    assert "Upserted 2 ROR records in 2 batches" in out.getvalue()


def test_fetch_ror_dump_default_batch_size_uses_single_batch(tmp_path: Path):
    """With the default batch size, a small dump is upserted in a single batch."""
    json_path = _write_dump(tmp_path / "ror.json")

    out = StringIO()
    call_command("fetch_ror_dump", source_url=f"file://{json_path}", stdout=out)

    assert "Upserted 2 ROR records in 1 batches" in out.getvalue()


# ---------------------------------------------------------------------------
# fetch_ror_dump — --cleanup
# ---------------------------------------------------------------------------

def test_fetch_ror_dump_cleanup_removes_dump_file(tmp_path: Path):
    """--cleanup deletes the dump file after a successful upsert."""
    json_path = _write_dump(tmp_path / "ror.json")

    call_command("fetch_ror_dump", source_url=f"file://{json_path}", cleanup=True)

    assert RorOrganization.all_objects.count() == 2
    assert not json_path.exists()


def test_fetch_ror_dump_without_cleanup_keeps_dump_file(tmp_path: Path):
    """Without --cleanup (the default), the dump file is left in place."""
    json_path = _write_dump(tmp_path / "ror.json")

    call_command("fetch_ror_dump", source_url=f"file://{json_path}")

    assert json_path.exists()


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
