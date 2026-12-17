"""Mirror GitHub user-attachments referenced in issues, PRs, and discussions."""

import hashlib
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

from github_backup.export_format import (
    SCHEMA_VERSION,
    atomic_write_json,
    read_json_file,
)

logger = logging.getLogger(__name__)

_ATTACHMENT_URL_RE = re.compile(
    r"https://(?:"
    r"github\.com/user-attachments/(?:assets|files)/[^\s\"'<>)\]]+"
    r"|github\.com/[^/\s\"'<>)\]]+/[^/\s\"'<>)\]]+/(?:assets|files)/[^\s\"'<>)\]]+"
    r"|(?:private-)?user-images\.githubusercontent\.com/[^\s\"'<>)\]]+"
    r")"
)
_TRAILING_PUNCT = ".,;:!?)]\"'>"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def extract_attachment_urls(texts: Iterable[str | None]) -> list[str]:
    """Return unique GitHub attachment URLs found in ``texts``, preserving order."""
    seen: set[str] = set()
    urls: list[str] = []
    for text in texts:
        if not text:
            continue
        for match in _ATTACHMENT_URL_RE.findall(text):
            cleaned = match.rstrip(_TRAILING_PUNCT)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                urls.append(cleaned)
    return urls


def collect_urls_from_item(item: Any) -> list[str]:
    """Recursively collect attachment URLs from ``body`` fields inside a JSON object."""
    texts: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            body = obj.get("body")
            if isinstance(body, str):
                texts.append(body)
            for key, val in obj.items():
                if key != "body" and isinstance(val, (dict, list)):
                    _walk(val)
        elif isinstance(obj, list):
            for entry in obj:
                if isinstance(entry, (dict, list)):
                    _walk(entry)

    _walk(item)
    return extract_attachment_urls(texts)


def collect_urls_from_repo_backup(repo_cwd: str | Path) -> list[str]:
    """Scan saved issue, pull-request, and discussion JSON files for attachment URLs."""
    root = Path(repo_cwd)
    seen: set[str] = set()
    urls: list[str] = []
    for subdir in ("issues", "pulls", "discussions"):
        folder = root / subdir
        if not folder.is_dir():
            continue
        for json_path in sorted(folder.glob("*.json")):
            data = read_json_file(json_path)
            if not data:
                continue
            for url in collect_urls_from_item(data):
                if url not in seen:
                    seen.add(url)
                    urls.append(url)
    return urls


def _attachment_filename(url: str) -> str:
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    basename = os.path.basename(urlparse(url).path)
    safe_base = _SAFE_FILENAME_RE.sub("_", basename).strip("._")
    if safe_base:
        return f"{url_hash}-{safe_base[:80]}"
    return url_hash


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_attachments(
    args: Any,
    repo_cwd: str | Path,
    urls: list[str],
    download_fn: Callable[[str, str], None],
) -> dict[str, int]:
    """Download unique attachment URLs into ``{repo_cwd}/attachments/`` with ``index.json``.

    Skips URLs already present in ``index.json`` whose local file exists (unless
    ``--force-full`` is set). Any download failure raises loudly.
    """
    if not urls:
        return {"downloaded": 0, "skipped": 0}

    attachments_dir = Path(repo_cwd) / "attachments"
    attachments_dir.mkdir(parents=True, exist_ok=True)
    index_path = attachments_dir / "index.json"
    existing = read_json_file(index_path) or {}
    files_map: dict[str, dict[str, Any]] = dict(existing.get("files") or {})

    force_full = getattr(args, "force_full", False)
    downloaded = 0
    skipped = 0

    for url in urls:
        prior = files_map.get(url)
        if (
            not force_full
            and prior
            and prior.get("filename")
            and (attachments_dir / prior["filename"]).is_file()
        ):
            skipped += 1
            continue

        filename = _attachment_filename(url)
        dest_path = attachments_dir / filename
        tmp_path = attachments_dir / (filename + ".tmp")
        try:
            download_fn(url, str(tmp_path))
            os.replace(tmp_path, dest_path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        files_map[url] = {
            "filename": filename,
            "sha256": _file_sha256(dest_path),
            "size_bytes": dest_path.stat().st_size,
            "downloaded_at": datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
        }
        downloaded += 1

    atomic_write_json(
        index_path,
        {
            "schema_version": SCHEMA_VERSION,
            "files": files_map,
        },
    )
    return {"downloaded": downloaded, "skipped": skipped}
