from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.ror.zenodo_client import (
    ChecksumMismatchError,
    ZenodoClientError,
    _iter_record_files,
    _select_json_file,
    _verify_checksum,
    download_latest_ror_dump,
    fetch_latest_concept_record,
)

# ---------------------------------------------------------------------------
# _iter_record_files
# ---------------------------------------------------------------------------


def test_iter_record_files_yields_valid_entries():
    record = {
        "files": [
            {
                "key": "dump.json",
                "links": {"self": "https://example.com/dump.json"},
                "checksum": "md5:abc",
            },
            {
                "key": "dump.csv",
                "links": {"download": "https://example.com/dump.csv"},
                "checksum": None,
            },
        ]
    }
    files = list(_iter_record_files(record))
    assert len(files) == 2
    assert files[0].key == "dump.json"
    assert files[0].download_url == "https://example.com/dump.json"
    assert files[0].checksum == "md5:abc"
    assert files[1].download_url == "https://example.com/dump.csv"


def test_iter_record_files_skips_entries_without_key_or_url():
    record = {
        "files": [
            {"key": "", "links": {"self": "https://example.com/x.json"}},
            {"key": "ok.json", "links": {}},
            {"key": "good.json", "links": {"self": "https://example.com/good.json"}},
        ]
    }
    files = list(_iter_record_files(record))
    assert len(files) == 1
    assert files[0].key == "good.json"


def test_iter_record_files_returns_empty_when_no_files_key():
    files = list(_iter_record_files({}))
    assert files == []


# ---------------------------------------------------------------------------
# _select_json_file
# ---------------------------------------------------------------------------


def _make_record(*keys: str) -> dict:
    return {
        "files": [
            {"key": k, "links": {"self": f"https://example.com/{k}"}, "checksum": None}
            for k in keys
        ]
    }


def test_select_json_file_prefers_json_over_zip():
    record = _make_record("dump.zip", "dump.json")
    f = _select_json_file(record)
    assert f.key == "dump.json"


def test_select_json_file_accepts_json_gz():
    record = _make_record("dump.json.gz")
    f = _select_json_file(record)
    assert f.key == "dump.json.gz"


def test_select_json_file_falls_back_to_zip_when_no_json():
    record = _make_record("dump.zip")
    f = _select_json_file(record)
    assert f.key == "dump.zip"


def test_select_json_file_raises_when_no_files():
    with pytest.raises(ZenodoClientError, match="No files found"):
        _select_json_file({"files": []})


def test_select_json_file_raises_when_no_json_or_zip():
    record = _make_record("dump.csv", "README.txt")
    with pytest.raises(ZenodoClientError, match="No JSON dump"):
        _select_json_file(record)


# ---------------------------------------------------------------------------
# _verify_checksum
# ---------------------------------------------------------------------------


def _md5_of(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def test_verify_checksum_passes_for_correct_md5(tmp_path: Path):
    content = b"hello world"
    f = tmp_path / "file.json"
    f.write_bytes(content)
    _verify_checksum(f, f"md5:{_md5_of(content)}")  # must not raise


def test_verify_checksum_raises_for_wrong_md5(tmp_path: Path):
    f = tmp_path / "file.json"
    f.write_bytes(b"hello world")
    with pytest.raises(ChecksumMismatchError):
        _verify_checksum(f, "md5:0000000000000000000000000000000000")


def test_verify_checksum_skips_non_md5_algorithm(tmp_path: Path):
    f = tmp_path / "file.json"
    f.write_bytes(b"data")
    _verify_checksum(f, "sha256:aaaa")  # must not raise — only md5 is verified


def test_verify_checksum_skips_when_none(tmp_path: Path):
    f = tmp_path / "file.json"
    f.write_bytes(b"data")
    _verify_checksum(f, None)  # must not raise


# ---------------------------------------------------------------------------
# fetch_latest_concept_record
# ---------------------------------------------------------------------------


def _make_urlopen_response(payload: dict):
    data = json.dumps(payload).encode()
    mock_resp = MagicMock()
    mock_resp.read.return_value = data
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    return mock_resp


def test_fetch_latest_concept_record_returns_record_when_files_present():
    record = {
        "files": [{"key": "dump.json", "links": {"self": "https://x/dump.json"}, "checksum": None}]
    }
    with patch("apps.ror.zenodo_client.urlopen", return_value=_make_urlopen_response(record)):
        result = fetch_latest_concept_record("123456")
    assert result["files"]


def test_fetch_latest_concept_record_follows_latest_link():
    """When the first record has no files, the latest link is followed."""
    first = {"files": [], "links": {"latest": "https://zenodo.org/api/records/999"}}
    second = {
        "files": [{"key": "d.json", "links": {"self": "https://x/d.json"}, "checksum": None}]
    }

    responses = [_make_urlopen_response(first), _make_urlopen_response(second)]
    with patch("apps.ror.zenodo_client.urlopen", side_effect=responses):
        result = fetch_latest_concept_record("123456")
    assert result["files"]


def test_fetch_latest_concept_record_raises_for_non_dict_response():
    with patch("apps.ror.zenodo_client.urlopen", return_value=_make_urlopen_response([])):
        with pytest.raises(ZenodoClientError, match="Unexpected response"):
            fetch_latest_concept_record("123456")


# ---------------------------------------------------------------------------
# download_latest_ror_dump — JSON file path
# ---------------------------------------------------------------------------


def _make_stream_response(content: bytes):
    chunks = [content, b""]
    mock_resp = MagicMock()
    mock_resp.read.side_effect = chunks
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    return mock_resp


def test_download_latest_ror_dump_downloads_json_file(tmp_path: Path):
    """download_latest_ror_dump writes the JSON file and returns its path."""
    json_content = b'[{"id": "https://ror.org/001"}]'
    record = {
        "files": [
            {
                "key": "ror-data.json",
                "links": {"self": "https://x/ror-data.json"},
                "checksum": None,
            }
        ]
    }

    api_resp = _make_urlopen_response(record)
    file_resp = _make_stream_response(json_content)

    with patch("apps.ror.zenodo_client.urlopen", side_effect=[api_resp, file_resp]):
        result = download_latest_ror_dump(dest_dir=tmp_path)

    assert result == tmp_path / "ror-data.json"
    assert result.read_bytes() == json_content


def test_download_latest_ror_dump_extracts_zip_and_deletes_archive(tmp_path: Path):
    """When the download is a ZIP, the inner JSON is extracted and the archive removed."""
    json_content = b'[{"id": "https://ror.org/002"}]'

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ror-dump.json", json_content)
    zip_bytes = buf.getvalue()

    record = {
        "files": [
            {"key": "ror-data.zip", "links": {"self": "https://x/ror-data.zip"}, "checksum": None}
        ]
    }

    api_resp = _make_urlopen_response(record)
    file_resp = _make_stream_response(zip_bytes)

    with patch("apps.ror.zenodo_client.urlopen", side_effect=[api_resp, file_resp]):
        result = download_latest_ror_dump(dest_dir=tmp_path, cleanup_archive=True)

    assert result.suffix == ".json"
    assert result.read_bytes() == json_content
    assert not (tmp_path / "ror-data.zip").exists()


def test_download_latest_ror_dump_raises_when_no_files(tmp_path: Path):
    """ZenodoClientError is raised when the record exposes no files."""
    record = {"files": [], "status": "published", "links": {}}

    with patch("apps.ror.zenodo_client.fetch_latest_concept_record", return_value=record):
        with pytest.raises(ZenodoClientError, match="No files found"):
            download_latest_ror_dump(dest_dir=tmp_path)


def test_download_latest_ror_dump_raises_when_zip_has_no_json(tmp_path: Path):
    """ZenodoClientError is raised when a downloaded ZIP contains no JSON file."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data.csv", "id,name\n")
    zip_bytes = buf.getvalue()

    record = {
        "files": [{"key": "ror.zip", "links": {"self": "https://x/ror.zip"}, "checksum": None}]
    }

    api_resp = _make_urlopen_response(record)
    file_resp = _make_stream_response(zip_bytes)

    with patch("apps.ror.zenodo_client.urlopen", side_effect=[api_resp, file_resp]):
        with pytest.raises(ZenodoClientError, match="No JSON file found inside"):
            download_latest_ror_dump(dest_dir=tmp_path)
