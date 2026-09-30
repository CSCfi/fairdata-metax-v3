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


def _record(ror_id: str, name: str, status: str = "active", types=None) -> dict:
    return {
        "id": ror_id,
        "status": status,
        "types": types or ["education"],
        "domains": [],
        "established": None,
        "admin": {
            "created": {"date": "2018-01-01", "schema_version": "1.0"},
            "last_modified": {"date": "2023-01-01", "schema_version": "2.1"},
        },
        "names": [{"value": name, "types": ["label"], "lang": "en"}],
        "external_ids": [],
        "links": [],
        "locations": [],
        "relationships": [],
    }


_TWO_RECORDS = [
    _record("https://ror.org/000000101", "Fetch Org One", status="active", types=["education"]),
    _record(
        "https://ror.org/000000102", "Fetch Org Two", status="inactive", types=["healthcare"]
    ),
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

    monkeypatch.setattr(
        cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path
    )

    call_command("fetch_ror_dump")

    assert RorOrganization.all_objects.count() == 2
    assert RorOrganization.all_objects.filter(id="https://ror.org/000000101").exists()
    assert RorOrganization.all_objects.filter(id="https://ror.org/000000102").exists()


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

    monkeypatch.setattr(
        cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path
    )

    call_command("fetch_ror_dump", dest_dir=str(dest))

    assert dest.exists()


def test_fetch_ror_dump_passes_dest_dir_to_downloader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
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
    assert RorOrganization.all_objects.filter(id="https://ror.org/000000101").exists()
    assert RorOrganization.all_objects.filter(id="https://ror.org/000000102").exists()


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

    monkeypatch.setattr(
        cmd_module, "download_latest_ror_dump", lambda dest_dir, cleanup_archive: dump_path
    )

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
    assert "Processed 2 ROR records in 2 batches" in out.getvalue()


def test_fetch_ror_dump_default_batch_size_uses_single_batch(tmp_path: Path):
    """With the default batch size (2000), a small dump is upserted in a single batch."""
    json_path = _write_dump(tmp_path / "ror.json")

    out = StringIO()
    call_command("fetch_ror_dump", source_url=f"file://{json_path}", stdout=out)

    assert "Processed 2 ROR records in 1 batches" in out.getvalue()


def test_fetch_ror_dump_reports_unchanged_count_on_rerun(tmp_path: Path):
    """Re-running against the same dump reports the records as unchanged, not upserted."""
    json_path = _write_dump(tmp_path / "ror.json")
    call_command("fetch_ror_dump", source_url=f"file://{json_path}")

    out = StringIO()
    call_command("fetch_ror_dump", source_url=f"file://{json_path}", stdout=out)

    assert "Upserted 0, unchanged 2" in out.getvalue()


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
