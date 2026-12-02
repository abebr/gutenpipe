"""SHA-256 deduplicated media uploader for WordPress wp/v2/media."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from gutenpipe.client import GutenbergClient


@dataclass(slots=True)
class MediaEntry:
    """Uploaded WordPress media record."""

    id: int
    source_url: str
    filename: str
    sha256: str


def compute_sha256(file_path: Path) -> str:
    """Compute hex SHA-256 digest for a local file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class MediaLedger:
    """Persistent JSON ledger mapping SHA-256 hashes to WordPress media entries."""

    def __init__(self, ledger_path: Path) -> None:
        self.ledger_path = ledger_path
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.ledger_path.exists():
            raw = self.ledger_path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if isinstance(data, dict):
                self._entries = data

    def save(self) -> None:
        """Persist the ledger to disk using UTF-8 without ASCII escaping."""
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(
            json.dumps(self._entries, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get(self, sha256: str) -> MediaEntry | None:
        """Return a cached MediaEntry if the SHA-256 hash exists in the ledger."""
        item = self._entries.get(sha256)
        if not item:
            return None
        return MediaEntry(
            id=int(item["id"]),
            source_url=str(item["source_url"]),
            filename=str(item["filename"]),
            sha256=sha256,
        )

    def put(self, entry: MediaEntry) -> None:
        """Store a MediaEntry in the ledger and persist to disk."""
        self._entries[entry.sha256] = {
            "id": entry.id,
            "source_url": entry.source_url,
            "filename": entry.filename,
        }
        self.save()


def upload_media(
    client: GutenbergClient,
    file_path: Path,
    ledger: MediaLedger | None = None,
) -> tuple[MediaEntry, bool]:
    """Upload a local media file to wp/v2/media with SHA-256 deduplication.

    Returns ``(MediaEntry, was_cached)``.
    """
    if not file_path.is_file():
        raise FileNotFoundError(f"Media file not found: {file_path}")

    file_hash = compute_sha256(file_path)
    if ledger is not None:
        cached = ledger.get(file_hash)
        if cached is not None:
            return cached, True

    mime_type, _ = mimetypes.guess_type(file_path.name)
    content_type = mime_type or "application/octet-stream"

    with file_path.open("rb") as fh:
        resp = client._request_with_retry(
            "POST",
            "/wp-json/wp/v2/media",
            auth=(client.config.wp_user, client.config.wp_app_password),
            files={"file": (file_path.name, fh, content_type)},
        )

    data = resp.json()
    entry = MediaEntry(
        id=int(data["id"]),
        source_url=str(data.get("source_url", "")),
        filename=file_path.name,
        sha256=file_hash,
    )
    if ledger is not None:
        ledger.put(entry)
    return entry, False


_IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc=)(["\'])([^"\']+)\2', re.IGNORECASE)


def _is_remote_or_data_url(src: str) -> bool:
    lower = src.strip().lower()
    return lower.startswith(("http://", "https://", "data:", "//"))


def resolve_local_media(
    content: str,
    base_dir: Path,
    client: GutenbergClient,
    ledger: MediaLedger | None = None,
    *,
    dry_run: bool = False,
) -> tuple[str, list[str]]:
    """Find local <img src="..."> paths in HTML/Gutenberg content and upload them.

    Returns ``(updated_content, summary_messages)``.
    In ``dry_run`` mode, no network uploads are performed; planned uploads are reported.
    """
    notes: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        prefix, quote, raw_src = match.group(1), match.group(2), match.group(3)
        if _is_remote_or_data_url(raw_src):
            return match.group(0)

        rel_path = Path(unquote(raw_src))
        local_path = rel_path if rel_path.is_absolute() else (base_dir / rel_path).resolve()
        if not local_path.is_file():
            raise FileNotFoundError(f"Referenced local image not found: {local_path}")

        if dry_run:
            file_hash = compute_sha256(local_path)
            cached = ledger.get(file_hash) if ledger is not None else None
            if cached is not None:
                notes.append(f"cached media: {local_path.name} -> {cached.source_url}")
                return f"{prefix}{quote}{cached.source_url}{quote}"
            notes.append(f"would upload: {local_path}")
            return match.group(0)

        entry, was_cached = upload_media(client, local_path, ledger=ledger)
        status = "cached" if was_cached else "uploaded"
        notes.append(f"{status} media: {local_path.name} -> {entry.source_url}")
        return f"{prefix}{quote}{entry.source_url}{quote}"

    updated = _IMG_SRC_RE.sub(_replace, content)
    return updated, notes
