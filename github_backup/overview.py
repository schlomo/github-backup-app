"""Run log (last-run.log) and concise run overview built from status.json and gaps (D12)."""

import logging
from collections import defaultdict
from pathlib import Path
from typing import Any

RUN_LOG_FILENAME = "last-run.log"
DEFAULT_OVERVIEW_MAX_LINES = 10

_REASON_LABELS: dict[str, str] = {
    "access_refused": "refused (403)",
    "not_found": "not found (404/410)",
    "not_approved": "not approved",
    "too_large": "over size cap",
}


class PreLockLogBuffer(logging.Handler):
    """Buffer log records emitted before the run lock is acquired."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class WarningCounterHandler(logging.Handler):
    """Count WARNING-level records emitted during a run."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno == logging.WARNING:
            self.count += 1


def attach_run_log(
    output_directory: str | Path,
    run_log_level: int,
    pre_lock_buffer: PreLockLogBuffer | None = None,
    formatter: logging.Formatter | None = None,
) -> tuple[Path, logging.FileHandler]:
    """Open ``{output_directory}/last-run.log`` (overwrite), replay buffered lines, and attach."""
    log_path = Path(output_directory) / RUN_LOG_FILENAME
    file_handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    file_handler.setLevel(min(logging.INFO, run_log_level))
    if formatter is None:
        formatter = logging.Formatter(
            fmt="%(asctime)s.%(msecs)03d: %(levelname)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    file_handler.setFormatter(formatter)

    if pre_lock_buffer is not None:
        for record in pre_lock_buffer.records:
            if record.levelno >= file_handler.level:
                file_handler.emit(record)
        pre_lock_buffer.records.clear()

    logging.getLogger().addHandler(file_handler)
    return log_path, file_handler


def _first_line(text: Any) -> str:
    if not text:
        return "unknown error"
    return str(text).splitlines()[0].strip()


def format_overview(
    status_data: dict[str, Any],
    covered_gaps: list[dict[str, Any]],
    output_directory: str | Path,
    *,
    warning_count: int = 0,
    max_lines: int = DEFAULT_OVERVIEW_MAX_LINES,
) -> str:
    """Build the short run overview strictly from ``status_data`` and ``covered_gaps``."""
    root = Path(output_directory)
    version = status_data.get("version", "unknown")
    status = str(status_data.get("status", "unknown")).upper()
    summary = status_data.get("summary") or {}
    error = status_data.get("error")
    run_started_at = status_data.get("started_at")

    lines: list[str] = [f"github-backup-app {version}: {status}"]

    if error:
        lines.append(f"Error: {_first_line(error.get('message') or error)}")

    if summary:
        total = summary.get("repositories_total", 0)
        succeeded = summary.get("repositories_succeeded", 0)
        failed = summary.get("repositories_failed", 0)
        lines.append(
            f"{succeeded}/{total} repositories backed up, {failed} failed"
        )
        git_skip = summary.get("repositories_git_skipped_unchanged", 0)
        iss_skip = summary.get("issues_skipped_unchanged", 0)
        pr_skip = summary.get("pulls_skipped_unchanged", 0)
        disc_skip = summary.get("discussions_skipped_unchanged", 0)
        lines.append(
            f"{git_skip} git fetches skipped, {iss_skip} issues + "
            f"{pr_skip} pulls + {disc_skip} discussions unchanged"
        )

    # Failures first
    failed_repos = summary.get("failed_repositories") or []
    failed_accounts = summary.get("failed_accounts") or []
    if failed_repos or failed_accounts:
        lines.append("")
        lines.append("Failures:")
        for item in failed_repos:
            lines.append(
                f"  {item.get('repository', 'unknown')}: {_first_line(item.get('error'))}"
            )
        for item in failed_accounts:
            lines.append(
                f"  {item.get('account', 'unknown')}: {_first_line(item.get('error'))}"
            )

    # Open gaps grouped by (scope, kind, reason)
    open_items = [
        item for item in covered_gaps if item["entry"].get("class") != "permanent"
    ]
    perm_items = [
        item for item in covered_gaps if item["entry"].get("class") == "permanent"
    ]
    open_new = summary.get("open_gaps_new", 0)
    perm_new = summary.get("permanent_gaps_new", 0)

    if open_items:
        lines.append("")
        lines.append(
            f"Open gaps: {len(open_items)} ({open_new} new) - you can act on these"
        )
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for item in open_items:
            entry = item["entry"]
            grouped[
                (item["scope"], entry.get("kind", "item"), entry.get("reason", ""))
            ].append(item)

        shown = 0
        omitted = 0
        last_path: Path | None = None
        for (scope, kind, reason), group in sorted(grouped.items()):
            last_path = group[0]["path"]
            if shown >= max_lines:
                omitted += len(group)
                continue
            reason_text = _REASON_LABELS.get(reason, reason)
            if kind == "permission":
                for item in group:
                    if shown >= max_lines:
                        omitted += 1
                        continue
                    entry = item["entry"]
                    lines.append(
                        f"  {scope}: permission \"{entry['key']}: read\" {reason_text}"
                    )
                    links = entry.get("links") or {}
                    if links.get("app_permissions_url"):
                        lines.append(f"    app:     {links['app_permissions_url']}")
                    if links.get("installation_url"):
                        lines.append(f"    approve: {links['installation_url']}")
                    shown += 1
            else:
                lines.append(f"  {scope}: {len(group)} {kind}(s) {reason_text}")
                shown += 1

        if omitted:
            lines.append(f"  ... and {omitted} more (see {last_path})")

    if perm_items:
        lines.append("")
        lines.append(f"Permanent gaps: {len(perm_items)} ({perm_new} new)")
        if perm_new > 0 and run_started_at:
            new_perm = [
                item
                for item in perm_items
                if (item["entry"].get("first_seen_at") or "") >= run_started_at
            ]
            for item in new_perm[:max_lines]:
                entry = item["entry"]
                lines.append(
                    f"  {item['scope']}: {entry.get('kind')} {entry.get('key')} "
                    f"({_REASON_LABELS.get(entry.get('reason', ''), entry.get('reason', ''))})"
                )
            if len(new_perm) > max_lines:
                lines.append(
                    f"  ... and {len(new_perm) - max_lines} more "
                    f"(see {new_perm[0]['path']})"
                )

    if warning_count > 0:
        lines.append("")
        lines.append(f"Warnings: {warning_count} (see {root / RUN_LOG_FILENAME})")

    lines.append("")
    lines.append(f"Run log: {root / RUN_LOG_FILENAME}")
    lines.append(f"Status:  {root / 'status.json'}")
    return "\n".join(lines)
