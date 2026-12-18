"""Self-describing export format contract and shared JSON helpers."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
EXPORT_FORMAT_FILENAME = "export-format.json"
PROJECT_URL = "https://github.com/schlomo/github-backup-app"


def normalize_timestamp(value: str | None) -> str | None:
    """Normalize an ISO-8601 UTC timestamp to trailing-Z format."""
    if not value:
        return None
    return value.replace("+00:00", "Z")


def normalize_user(node: dict[str, Any] | None) -> dict[str, str] | None:
    """Extract a minimal user reference ``{"login": ...}`` from a GraphQL actor."""
    if not node or not isinstance(node, dict):
        return None
    login = node.get("login")
    if not login:
        return None
    return {"login": login}


def normalize_reactions(reaction_groups: list[dict[str, Any]] | None) -> dict[str, int]:
    """Convert GraphQL ``reactionGroups`` into ``{CONTENT: count}`` for non-zero counts."""
    counts: dict[str, int] = {}
    for group in reaction_groups or []:
        content = group.get("content")
        total = (group.get("reactors") or {}).get("totalCount", 0)
        if content and total:
            counts[content] = total
    return counts


def atomic_write_json(path: str | Path, data: Any) -> Path:
    """Write ``data`` as pretty-printed UTF-8 JSON atomically via temp-file replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(target.name + ".tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as handle:
            json.dump(
                data,
                handle,
                ensure_ascii=False,
                sort_keys=True,
                indent=4,
                separators=(",", ": "),
            )
            handle.write("\n")
        os.replace(tmp_path, target)
        return target
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def read_json_file(path: str | Path) -> dict[str, Any] | None:
    """Read a JSON object from ``path``, returning ``None`` when missing or invalid."""
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def is_schema_current(
    path: str | Path,
    api_updated_at: str | None,
    *,
    schema_version: int = SCHEMA_VERSION,
    force_full: bool = False,
) -> bool:
    """Return True when the stored JSON matches ``schema_version`` and ``api_updated_at``.

    Legacy files without ``schema_version`` (or with an older version) always
    return False so upgrading ``github-backup-app`` automatically refreshes each
    item once without requiring ``--force-full``.
    """
    if force_full or not api_updated_at:
        return False
    stored = read_json_file(path)
    if not stored:
        return False
    stored_version = stored.get("schema_version")
    if not isinstance(stored_version, int) or stored_version < schema_version:
        return False
    stored_updated_at = stored.get("updated_at")
    return isinstance(stored_updated_at, str) and stored_updated_at >= api_updated_at


def build_export_format_document(tool_version: str) -> dict[str, Any]:
    """Return the self-describing export contract written to ``export-format.json``."""
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "github-backup-app",
        "tool_version": tool_version,
        "url": PROJECT_URL,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "directory_layout": {
            "status": "status.json",
            "export_format": EXPORT_FORMAT_FILENAME,
            "org_projects": "{owner}/projects/{project_number}.json",
            "repo_metadata": "{owner}/repositories/{repo}/repo.json",
            "repo_git_mirror": "{owner}/repositories/{repo}/repository/",
            "repo_wiki_mirror": "{owner}/repositories/{repo}/wiki/",
            "repo_labels": "{owner}/repositories/{repo}/labels/labels.json",
            "repo_milestones": "{owner}/repositories/{repo}/milestones/{number}.json",
            "repo_issues": "{owner}/repositories/{repo}/issues/{number}.json",
            "repo_pulls": "{owner}/repositories/{repo}/pulls/{number}.json",
            "repo_discussions": "{owner}/repositories/{repo}/discussions/{number}.json",
            "repo_releases": "{owner}/repositories/{repo}/releases/{tag}.json",
            "repo_attachments_index": "{owner}/repositories/{repo}/attachments/index.json",
            "repo_attachments_dir": "{owner}/repositories/{repo}/attachments/",
        },
        "cross_references": {
            "issue_or_pull": {
                "key": ["owner", "repo", "number"],
                "description": (
                    "Stable human- and API-level reference across project items, "
                    "parent/sub-issue links, and repository files."
                ),
            },
            "node_id": {
                "key": "id",
                "description": (
                    "GitHub GraphQL global node ID preserved on issues, PRs, "
                    "discussions, projects, fields, views, and items."
                ),
            },
            "project_v2": {
                "key": ["owner", "project_number"],
                "description": (
                    "Links an issue/PR project_items entry to "
                    "{owner}/projects/{project_number}.json."
                ),
            },
            "attachments": {
                "key": "original_url",
                "description": (
                    "Markdown bodies keep original GitHub URLs untouched; "
                    "attachments/index.json maps each URL to its local file and sha256."
                ),
            },
        },
        "entities": {
            "project_v2": {
                "path": "{owner}/projects/{project_number}.json",
                "scope": "organization",
                "fields": [
                    "schema_version",
                    "id",
                    "number",
                    "owner",
                    "title",
                    "short_description",
                    "readme",
                    "public",
                    "closed",
                    "created_at",
                    "updated_at",
                    "url",
                    "fields",
                    "views",
                    "status_updates",
                    "items",
                ],
            },
            "issue": {
                "path": "{owner}/repositories/{repo}/issues/{number}.json",
                "fields": [
                    "schema_version",
                    "id",
                    "number",
                    "title",
                    "body",
                    "state",
                    "state_reason",
                    "created_at",
                    "updated_at",
                    "closed_at",
                    "url",
                    "user",
                    "assignees",
                    "labels",
                    "milestone",
                    "issue_type",
                    "parent",
                    "sub_issues",
                    "locked",
                    "active_lock_reason",
                    "reactions",
                    "project_items",
                    "comments",
                    "comment_data",
                    "event_data",
                ],
            },
            "pull_request": {
                "path": "{owner}/repositories/{repo}/pulls/{number}.json",
                "fields": [
                    "schema_version",
                    "id",
                    "number",
                    "title",
                    "body",
                    "state",
                    "draft",
                    "head_ref",
                    "base_ref",
                    "created_at",
                    "updated_at",
                    "closed_at",
                    "merged_at",
                    "url",
                    "user",
                    "assignees",
                    "requested_reviewers",
                    "labels",
                    "milestone",
                    "reviews",
                    "reactions",
                    "project_items",
                    "comment_regular_data",
                    "comment_data",
                    "commit_data",
                ],
            },
            "discussion": {
                "path": "{owner}/repositories/{repo}/discussions/{number}.json",
                "fields": [
                    "schema_version",
                    "id",
                    "number",
                    "title",
                    "body",
                    "url",
                    "created_at",
                    "updated_at",
                    "closed",
                    "closed_at",
                    "state_reason",
                    "locked",
                    "active_lock_reason",
                    "upvote_count",
                    "author",
                    "category",
                    "labels",
                    "reactions",
                    "answer_id",
                    "answer_chosen_at",
                    "answer_chosen_by",
                    "comments",
                ],
            },
            "milestone": {
                "path": "{owner}/repositories/{repo}/milestones/{number}.json",
                "fields": [
                    "schema_version",
                    "number",
                    "title",
                    "description",
                    "state",
                    "created_at",
                    "updated_at",
                    "closed_at",
                    "due_on",
                    "open_issues",
                    "closed_issues",
                ],
            },
            "label": {
                "path": "{owner}/repositories/{repo}/labels/labels.json",
                "fields": ["name", "color", "description"],
            },
            "release": {
                "path": "{owner}/repositories/{repo}/releases/{tag}.json",
                "fields": [
                    "tag_name",
                    "name",
                    "body",
                    "created_at",
                    "published_at",
                    "updated_at",
                    "prerelease",
                    "draft",
                    "assets",
                ],
            },
            "attachment_index": {
                "path": "{owner}/repositories/{repo}/attachments/index.json",
                "fields": ["schema_version", "files", "missing"],
            },
            "repository_mirror": {
                "path": "{owner}/repositories/{repo}/repository/",
                "description": (
                    "Bare git mirror with all branches, tags, PR heads, and "
                    "archived refs under refs/backup/<timestamp>/."
                ),
            },
        },
        "restore_notes": [
            (
                "GitHub standard APIs cannot preserve original authors, original "
                "timestamps, or exact issue/PR numbers across gaps when restoring; "
                "importers should embed attribution headers and maintain a "
                "source->target number map."
            ),
            (
                "GitHub App installation tokens can read organization-owned "
                "Projects v2 (organization_projects: read) but cannot read "
                "personal user-owned Projects v2."
            ),
            (
                "Attachment URLs inside markdown bodies are preserved verbatim; "
                "importers should consult attachments/index.json ('files' for "
                "downloaded assets, 'missing' for dead/inaccessible 403/404/410 "
                "URLs) to upload local files and rewrite links."
            ),
        ],
    }


def write_export_format_file(output_directory: str | Path, tool_version: str) -> Path:
    """Write ``export-format.json`` atomically to the root of ``output_directory``."""
    target = Path(output_directory) / EXPORT_FORMAT_FILENAME
    return atomic_write_json(target, build_export_format_document(tool_version))
