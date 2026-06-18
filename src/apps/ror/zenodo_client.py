from __future__ import annotations

import hashlib
import json
import os
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


ZENODO_API_BASE = os.getenv("ROR_ZENODO_API_BASE", "https://zenodo.org/api")
ZENODO_CONCEPT_RECORD_ID = os.getenv("ROR_ZENODO_CONCEPT_RECORD_ID", "6347574")
ZENODO_ACCESS_TOKEN = os.getenv("ROR_ZENODO_ACCESS_TOKEN")


class ZenodoClientError(Exception):
    """Base error for Zenodo client failures."""


class ChecksumMismatchError(ZenodoClientError):
    """Raised when a downloaded file does not match the expected checksum."""


@dataclass
class ZenodoFile:
    key: str
    download_url: str
    checksum: Optional[str]


def fetch_latest_concept_record(concept_record_id: str | None = None) -> Dict[str, Any]:
    """
    Fetch the latest version of a Zenodo concept record as JSON.
    """
    record_id = concept_record_id or ZENODO_CONCEPT_RECORD_ID

    def _build_url_for_record(rid: str) -> str:
        params = {}
        if ZENODO_ACCESS_TOKEN:
            params["access_token"] = ZENODO_ACCESS_TOKEN
        query = f"?{urlencode(params)}" if params else ""
        return f"{ZENODO_API_BASE}/records/{rid}{query}"

    def _load_record(url: str) -> Dict[str, Any]:
        req = Request(url, headers={"Accept": "application/json"})
        with urlopen(req) as resp:  # type: ignore[call-arg]
            payload = resp.read()

        data = json.loads(payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise ZenodoClientError("Unexpected response structure from Zenodo.")
        return data

    # First, fetch the concept record itself.
    data = _load_record(_build_url_for_record(str(record_id)))

    # If this record already contains files, return it directly.
    if data.get("files"):
        return data

    # Some Zenodo concept records expose the actual file-carrying record
    # via the "latest" link. Follow that link if present.
    links = data.get("links") or {}
    latest_url = links.get("latest")
    if latest_url:
        parsed = urlparse(latest_url)
        latest_id = parsed.path.rstrip("/").split("/")[-1]
        if latest_id and latest_id != str(record_id):
            return fetch_latest_concept_record(latest_id)

    # Fall back to returning the original data; downstream callers will
    # raise a clearer error if no files are available.
    return data


def _iter_record_files(record: Dict[str, Any]) -> Iterable[ZenodoFile]:
    for f in record.get("files") or []:
        key = f.get("key") or ""
        links = f.get("links") or {}
        # Zenodo file links expose the actual content URL under "self" for
        # newer APIs, while some examples use "download". Support both.
        download_url = links.get("download") or links.get("self") or ""
        checksum = f.get("checksum")
        if not key or not download_url:
            continue
        yield ZenodoFile(key=key, download_url=download_url, checksum=checksum)


def _select_json_file(record: Dict[str, Any]) -> ZenodoFile:
    """
    Pick the JSON dump file from a Zenodo record.

    Prefer .json and .json.gz over other files. If none are present,
    fall back to a .zip file which is expected to contain the JSON dump.
    """
    candidates = list(_iter_record_files(record))
    if not candidates:
        raise ZenodoClientError("No files found in Zenodo record.")

    json_like = [f for f in candidates if f.key.endswith(".json") or f.key.endswith(".json.gz")]
    if not json_like:
        # Newer ROR releases are distributed as a ZIP archive that contains
        # the JSON data (and possibly CSV). Fall back to a .zip file so that
        # callers can handle extraction.
        zip_like = [f for f in candidates if f.key.endswith(".zip")]
        if not zip_like:
            raise ZenodoClientError("No JSON dump file found in Zenodo record.")
        return zip_like[0]

    # For now, just pick the first JSON-like file.
    return json_like[0]


def _stream_download(url: str, destination: Path) -> None:
    """
    Download a file from `url` into `destination` using a streaming approach.
    """
    req = Request(url)
    with urlopen(req) as resp:  # type: ignore[call-arg]
        with destination.open("wb") as f:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                f.write(chunk)


def _verify_checksum(path: Path, checksum: Optional[str]) -> None:
    if not checksum:
        return
    algo, _, hexdigest = checksum.partition(":")
    algo = algo.lower()
    if algo != "md5":
        # For now, only md5 is expected from Zenodo checksums in this project.
        return

    hasher = hashlib.md5()
    with path.open("rb") as f:
        while True:
            chunk = f.read(8192)
            if not chunk:
                break
            hasher.update(chunk)

    if hasher.hexdigest() != hexdigest:
        raise ChecksumMismatchError(
            f"Checksum mismatch for {path.name}: expected {hexdigest}, got {hasher.hexdigest()}"
        )


def download_latest_ror_dump(dest_dir: Path | None = None, *, cleanup_archive: bool = False) -> Path:
    """
    Fetch the latest ROR JSON dump from Zenodo and download it to `dest_dir`.

    Returns the path to the downloaded file.
    """
    dest = dest_dir or Path(os.getenv("ROR_DOWNLOAD_DIR", "."))  # pragma: no cover - env-based default
    dest.mkdir(parents=True, exist_ok=True)

    record = fetch_latest_concept_record(ZENODO_CONCEPT_RECORD_ID)

    # Provide a clearer error if the record does not expose any files at all.
    if not record.get("files"):
        links = record.get("links") or {}
        status = record.get("status")
        raise ZenodoClientError(
            "No files found in Zenodo record; "
            f"status={status!r}, links={links!r}"
        )

    file_info = _select_json_file(record)

    target_path = dest / file_info.key
    _stream_download(file_info.download_url, target_path)
    _verify_checksum(target_path, file_info.checksum)

    # If the downloaded artifact is a ZIP archive, extract the JSON file
    # inside it and return the path to that JSON file, since the rest of
    # the codebase expects a JSON dump.
    if target_path.suffix == ".zip":
        with zipfile.ZipFile(target_path, "r") as zf:
            json_members = [m for m in zf.namelist() if m.endswith(".json")]
            if not json_members:
                raise ZenodoClientError(
                    f"No JSON file found inside downloaded archive {target_path.name}"
                )
            # For now, assume there is a single JSON dump file and use the first.
            json_name = json_members[0]
            extracted_path = dest / Path(json_name).name
            with zf.open(json_name) as src, extracted_path.open("wb") as dst:
                while True:
                    chunk = src.read(8192)
                    if not chunk:
                        break
                    dst.write(chunk)
        if cleanup_archive:
            try:
                target_path.unlink()
            except OSError:
                # Best-effort cleanup; ignore failures so the caller still
                # receives the extracted JSON path.
                pass
        return extracted_path

    return target_path

