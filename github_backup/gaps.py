"""Gap records for items GitHub cannot or will not serve (D12)."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from github_backup.export_format import (
    SCHEMA_VERSION,
    atomic_write_json,
    read_json_file,
)

GAPS_FILENAME = "gaps.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class GapRecord:
    """In-memory view of one ``gaps.json`` file (per repository or per account)."""

    def __init__(self, scope_dir: str | Path) -> None:
        self.scope_dir = Path(scope_dir)
        self.path = self.scope_dir / GAPS_FILENAME
        self._entries: dict[tuple[str, str], dict[str, Any]] = {}
        self._existed = False
        self._load()

    def _load(self) -> None:
        data = read_json_file(self.path)
        if not data:
            return
        self._existed = True
        for entry in data.get("gaps") or []:
            if not isinstance(entry, dict):
                continue
            kind = entry.get("kind")
            key = entry.get("key")
            if kind and key:
                self._entries[(kind, key)] = dict(entry)

    @property
    def entries(self) -> list[dict[str, Any]]:
        return [
            self._entries[k]
            for k in sorted(self._entries.keys(), key=lambda pair: (pair[0], pair[1]))
        ]

    def get(self, kind: str, key: str) -> dict[str, Any] | None:
        return self._entries.get((kind, key))

    def upsert(
        self,
        kind: str,
        key: str,
        *,
        gap_class: str,
        reason: str,
        detail: str = "",
        referenced_by: list[str] | None = None,
        links: dict[str, str | None] | None = None,
        now: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a gap entry, preserving ``first_seen_at``."""
        ts = now or _utc_now()
        prior = self._entries.get((kind, key))
        first_seen = (prior or {}).get("first_seen_at") or ts
        last_fetched = (prior or {}).get("last_fetched_at")

        entry: dict[str, Any] = {
            "kind": kind,
            "key": key,
            "referenced_by": sorted(set(referenced_by or [])),
            "class": gap_class,
            "reason": reason,
            "detail": detail,
            "first_seen_at": first_seen,
            "last_attempt_at": ts,
            "last_fetched_at": last_fetched,
        }
        if links:
            entry["links"] = {k: v for k, v in links.items() if v is not None}
        self._entries[(kind, key)] = entry
        return entry

    def remove(self, kind: str, key: str) -> bool:
        """Remove a resolved gap entry; returns True if an entry was removed."""
        return self._entries.pop((kind, key), None) is not None

    def prune_unreferenced(self, kind: str, active_keys: set[str]) -> int:
        """Remove entries of ``kind`` whose keys are no longer in ``active_keys``."""
        to_drop = [
            pair
            for pair in self._entries
            if pair[0] == kind and pair[1] not in active_keys
        ]
        for pair in to_drop:
            del self._entries[pair]
        return len(to_drop)

    def save(self) -> Path | None:
        """Atomically persist ``gaps.json`` when gaps exist or an existing file changed."""
        if not self._entries and not self._existed:
            return None
        written = atomic_write_json(
            self.path,
            {
                "schema_version": SCHEMA_VERSION,
                "gaps": self.entries,
            },
        )
        self._existed = True
        return written


def collect_covered_gaps(
    output_directory: str | Path,
    covered_accounts: list[str],
    covered_repos: list[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Read gap records strictly for the accounts and repositories covered by a run.

    Each returned item is ``{"scope": "<owner>" or "<owner>/<repo>", "path": Path,
    "entry": <gap dict>}``. Uncovered repositories and accounts are never read.
    """
    root = Path(output_directory)
    collected: list[dict[str, Any]] = []

    for owner in sorted(set(covered_accounts)):
        rec = GapRecord(root / owner)
        for entry in rec.entries:
            collected.append({"scope": owner, "path": rec.path, "entry": entry})

    for owner, repo_name in sorted(set(covered_repos)):
        rec = GapRecord(root / owner / "repositories" / repo_name)
        for entry in rec.entries:
            collected.append(
                {
                    "scope": f"{owner}/{repo_name}",
                    "path": rec.path,
                    "entry": entry,
                }
            )

    return collected


def summarize_gaps(
    covered_gaps: list[dict[str, Any]],
    run_started_at: str | None = None,
) -> dict[str, int]:
    """Compute open/permanent/new gap counts from ``covered_gaps``."""
    open_total = 0
    open_new = 0
    perm_total = 0
    perm_new = 0

    for item in covered_gaps:
        entry = item["entry"]
        is_new = bool(
            run_started_at
            and isinstance(entry.get("first_seen_at"), str)
            and entry["first_seen_at"] >= run_started_at
        )
        if entry.get("class") == "permanent":
            perm_total += 1
            if is_new:
                perm_new += 1
        else:
            open_total += 1
            if is_new:
                open_new += 1

    return {
        "open_gaps": open_total,
        "open_gaps_new": open_new,
        "permanent_gaps": perm_total,
        "permanent_gaps_new": perm_new,
    }
