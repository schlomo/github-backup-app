"""Mirror GitHub user-attachments under the own-content and gap rules (D12, D13)."""

import hashlib
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote, urlparse

from github_backup.export_format import (
    SCHEMA_VERSION,
    atomic_write_json,
    read_json_file,
)
from github_backup.gaps import GapRecord

logger = logging.getLogger(__name__)

DEFAULT_MAX_ATTACHMENT_MB = 50

_URL_CANDIDATE_RE = re.compile(r"https://[^\s\"'<>)\]]+")
_TRAILING_PUNCT = ".,;:!?)]\"'>"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_USER_ATTACHMENTS_ASSETS_RE = re.compile(r"^/user-attachments/assets/[A-Za-z0-9-]+$")
_USER_ATTACHMENTS_FILES_RE = re.compile(r"^/user-attachments/files/[0-9]+/[^/]+$")
_USER_IMAGES_PATH_RE = re.compile(r"^/[0-9]+/[^/]+$")
_LEGACY_IMAGE_HOSTS = frozenset(
    {"user-images.githubusercontent.com", "private-user-images.githubusercontent.com"}
)


class AttachmentHTTPError(RuntimeError):
    """HTTP error raised when downloading a GitHub user-attachment fails."""

    def __init__(self, url: str, status_code: int, reason: str = "") -> None:
        self.url = url
        self.status_code = status_code
        self.reason = reason
        detail = f"HTTP {status_code} {reason}".strip()
        super().__init__(f"Failed to download attachment {url}: {detail}")


class AttachmentTooLargeError(RuntimeError):
    """Raised when an attachment exceeds the configured per-file size cap."""

    def __init__(self, url: str, max_bytes: int, observed_bytes: int) -> None:
        self.url = url
        self.max_bytes = max_bytes
        self.observed_bytes = observed_bytes
        super().__init__(
            f"Attachment {url} exceeds size cap ({observed_bytes} > {max_bytes} bytes)"
        )


class AttachmentRateLimitError(RuntimeError):
    """Raised when an attachment request hits a GitHub rate limit (429 or 403 limit)."""


def canonicalize_attachment_url(
    raw_url: str,
    *,
    repo_owner: str,
    repo_name: str,
    github_host: str = "github.com",
) -> tuple[str, bool] | None:
    """Validate and canonicalize a candidate GitHub upload URL.

    Returns ``(canonical_url_without_query, send_auth)`` when ``raw_url`` is an
    exact GitHub upload URL belonging to this repository (or an opaque
    ``/user-attachments/`` upload), or ``None`` for anything else (other hosts,
    ``..`` traversal, other repositories' uploads, or non-upload GitHub pages).
    """
    cleaned = raw_url.rstrip(_TRAILING_PUNCT)
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None

    host = (parsed.hostname or "").lower()
    if parsed.port is not None:
        return None

    raw_path = parsed.path or ""
    decoded_path = unquote(raw_path)
    if "\\" in raw_path or "\\" in decoded_path or "//" in raw_path:
        return None
    segments = [s for s in decoded_path.split("/") if s]
    if any(seg in (".", "..") for seg in segments):
        return None
    if any(seg in (".", "..") for seg in raw_path.split("/")):
        return None

    target_host = github_host.lower()
    canonical = f"https://{host}{raw_path}"

    if host == target_host:
        if _USER_ATTACHMENTS_ASSETS_RE.match(raw_path):
            return canonical, True
        if _USER_ATTACHMENTS_FILES_RE.match(raw_path):
            return canonical, True
        repo_prefix = f"/{re.escape(repo_owner)}/{re.escape(repo_name)}"
        if re.match(rf"^{repo_prefix}/assets/[0-9]+/[A-Za-z0-9-]+$", raw_path):
            return canonical, True
        if re.match(rf"^{repo_prefix}/files/[0-9]+/[^/]+$", raw_path):
            return canonical, True
        return None

    # Legacy githubusercontent image hosts are only valid for public github.com,
    # and the installation token is never sent to them.
    if (
        target_host == "github.com"
        and host in _LEGACY_IMAGE_HOSTS
        and _USER_IMAGES_PATH_RE.match(raw_path)
    ):
        return canonical, False

    return None


def extract_attachment_urls(
    texts: Iterable[str | None],
    *,
    repo_owner: str,
    repo_name: str,
    github_host: str = "github.com",
) -> list[str]:
    """Return unique canonical GitHub upload URLs from ``texts``."""
    seen: set[str] = set()
    urls: list[str] = []
    for text in texts:
        if not text:
            continue
        for candidate in _URL_CANDIDATE_RE.findall(text):
            matched = canonicalize_attachment_url(
                candidate,
                repo_owner=repo_owner,
                repo_name=repo_name,
                github_host=github_host,
            )
            if matched and matched[0] not in seen:
                seen.add(matched[0])
                urls.append(matched[0])
    return urls


def _collect_bodies(item: Any) -> list[str]:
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
    return texts


def collect_attachments_from_repo_backup(
    repo_cwd: str | Path,
    *,
    repo_owner: str,
    repo_name: str,
    github_host: str = "github.com",
) -> dict[str, dict[str, Any]]:
    """Scan saved issue, PR, and discussion JSONs for upload URLs and their sources.

    Returns ``{canonical_url: {"fetch_url": raw_url, "send_auth": bool,
    "referenced_by": [rel_paths...]}}``.
    """
    root = Path(repo_cwd)
    refs: dict[str, dict[str, Any]] = {}
    for subdir in ("issues", "pulls", "discussions"):
        folder = root / subdir
        if not folder.is_dir():
            continue
        for json_path in sorted(folder.glob("*.json")):
            data = read_json_file(json_path)
            if not data:
                continue
            rel = f"{subdir}/{json_path.name}"
            for body in _collect_bodies(data):
                for candidate in _URL_CANDIDATE_RE.findall(body):
                    matched = canonicalize_attachment_url(
                        candidate,
                        repo_owner=repo_owner,
                        repo_name=repo_name,
                        github_host=github_host,
                    )
                    if not matched:
                        continue
                    canonical, send_auth = matched
                    entry = refs.setdefault(
                        canonical,
                        {
                            "fetch_url": candidate.rstrip(_TRAILING_PUNCT),
                            "send_auth": send_auth,
                            "referenced_by": [],
                        },
                    )
                    if rel not in entry["referenced_by"]:
                        entry["referenced_by"].append(rel)
    return refs


def _attachment_filename(canonical_url: str) -> str:
    url_hash = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16]
    basename = os.path.basename(urlparse(canonical_url).path)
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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def backup_attachments(
    args: Any,
    repo_cwd: str | Path,
    attachment_refs: dict[str, dict[str, Any]],
    download_fn: Callable[..., None],
    gap_record: GapRecord,
    *,
    proof_fn: Callable[[], bool] | None = None,
) -> dict[str, int]:
    """Download validated upload URLs into ``{repo_cwd}/attachments/``.

    - Persists ``attachments/index.json`` atomically after each file so an
      interrupt never loses completed downloads.
    - Records gaps exclusively in ``gap_record`` (``gaps.json``):
      - ``403`` (non-rate-limit) -> open gap (``access_refused``).
      - ``404``/``410`` with ``proof_fn() == True`` -> permanent gap (``not_found``).
      - ``404``/``410`` without proof -> open gap (``not_found``).
      - File exceeding ``max_attachment_mb`` -> open gap (``too_large``).
    - Rate limits, ``5xx``, other ``4xx``, network and disk errors fail loudly.
    """
    gap_record.prune_unreferenced("attachment", set(attachment_refs.keys()))
    if not attachment_refs:
        gap_record.save()
        return {"downloaded": 0, "skipped": 0, "bytes_added": 0}

    attachments_dir = Path(repo_cwd) / "attachments"
    attachments_dir.mkdir(parents=True, exist_ok=True)
    index_path = attachments_dir / "index.json"
    existing = read_json_file(index_path) or {}
    files_map: dict[str, dict[str, Any]] = dict(existing.get("files") or {})

    force_full = getattr(args, "force_full", False)
    max_mb = getattr(args, "max_attachment_mb", DEFAULT_MAX_ATTACHMENT_MB)
    max_bytes = max_mb * 1024 * 1024 if max_mb and max_mb > 0 else 0

    downloaded = 0
    skipped = 0
    bytes_added = 0

    def _save_index() -> None:
        atomic_write_json(
            index_path,
            {
                "schema_version": SCHEMA_VERSION,
                "files": files_map,
            },
        )

    for canonical_url, meta in attachment_refs.items():
        refs = meta.get("referenced_by") or []
        prior = files_map.get(canonical_url)
        if (
            not force_full
            and prior
            and prior.get("filename")
            and (attachments_dir / prior["filename"]).is_file()
        ):
            gap_record.remove("attachment", canonical_url)
            skipped += 1
            continue

        prior_gap = gap_record.get("attachment", canonical_url)
        if not force_full and prior_gap and prior_gap.get("class") == "permanent":
            gap_record.upsert(
                "attachment",
                canonical_url,
                gap_class="permanent",
                reason=prior_gap.get("reason", "not_found"),
                detail=prior_gap.get("detail", ""),
                referenced_by=refs,
            )
            skipped += 1
            continue

        filename = _attachment_filename(canonical_url)
        dest_path = attachments_dir / filename
        tmp_path = attachments_dir / (filename + ".tmp")
        fetch_url = meta.get("fetch_url") or canonical_url
        send_auth = bool(meta.get("send_auth", True))

        try:
            download_fn(
                fetch_url,
                str(tmp_path),
                send_auth=send_auth,
                max_bytes=max_bytes,
            )
            os.replace(tmp_path, dest_path)
        except AttachmentTooLargeError as exc:
            _unlink_quiet(tmp_path)
            logger.warning(str(exc))
            gap_record.upsert(
                "attachment",
                canonical_url,
                gap_class="open",
                reason="too_large",
                detail=str(exc),
                referenced_by=refs,
            )
            continue
        except AttachmentHTTPError as exc:
            _unlink_quiet(tmp_path)
            if exc.status_code == 403:
                logger.warning(str(exc))
                gap_record.upsert(
                    "attachment",
                    canonical_url,
                    gap_class="open",
                    reason="access_refused",
                    detail=str(exc),
                    referenced_by=refs,
                )
                continue
            if exc.status_code in (404, 410):
                has_proof = bool(proof_fn and proof_fn())
                gap_class = "permanent" if has_proof else "open"
                logger.warning(f"{exc} (recorded as {gap_class} gap)")
                gap_record.upsert(
                    "attachment",
                    canonical_url,
                    gap_class=gap_class,
                    reason="not_found",
                    detail=str(exc),
                    referenced_by=refs,
                )
                continue
            gap_record.save()
            raise
        except Exception:
            _unlink_quiet(tmp_path)
            gap_record.save()
            raise

        size = dest_path.stat().st_size
        files_map[canonical_url] = {
            "filename": filename,
            "sha256": _file_sha256(dest_path),
            "size_bytes": size,
            "downloaded_at": _utc_now(),
        }
        _save_index()
        gap_record.remove("attachment", canonical_url)
        bytes_added += size
        downloaded += 1

    gap_record.save()
    return {
        "downloaded": downloaded,
        "skipped": skipped,
        "bytes_added": bytes_added,
    }


def _unlink_quiet(path: Path) -> None:
    if path.exists():
        try:
            path.unlink()
        except OSError:
            pass
