"""Tests for full export (schema v2), gaps, degraded status, overview, and security."""

from datetime import datetime, timezone
import json
import logging
import os
from unittest.mock import MagicMock, patch

import pytest

from github_backup import __main__ as main_mod
from github_backup import github_backup as gb
from github_backup.attachments import (
    AttachmentHTTPError,
    AttachmentRateLimitError,
    AttachmentTooLargeError,
    backup_attachments,
    canonicalize_attachment_url,
    collect_attachments_from_repo_backup,
    extract_attachment_urls,
)
from github_backup.discussions import backup_discussions
from github_backup.export_format import (
    SCHEMA_VERSION,
    build_export_format_document,
    is_schema_current,
    merge_preserved_parts,
    write_export_format_file,
)
from github_backup.gaps import GapRecord, collect_covered_gaps, summarize_gaps
from github_backup.overview import (
    PreLockLogBuffer,
    WarningCounterHandler,
    attach_run_log,
    format_overview,
)
from github_backup.permissions import (
    build_app_permissions_url,
    build_installation_url,
    format_missing_permission_guidance,
    has_permission,
)
from github_backup.projects import (
    backup_org_projects,
    normalize_field_value,
)


def _make_args(**overrides):
    defaults = {
        "projects": True,
        "discussions": True,
        "attachments": True,
        "issues": True,
        "include_issue_comments": False,
        "include_issue_events": False,
        "issue_comments": False,
        "issue_events": False,
        "pulls": True,
        "include_pull_comments": False,
        "include_pull_commits": False,
        "pull_comments": False,
        "pull_commits": False,
        "pull_details": False,
        "include_everything": False,
        "include_lfs": False,
        "lfs_clone": False,
        "include_gists": False,
        "include_starred_gists": False,
        "include_starred": False,
        "include_watched": False,
        "include_followers": False,
        "include_following": False,
        "include_wiki": False,
        "include_hooks": False,
        "include_repository": False,
        "include_projects": True,
        "include_discussions": True,
        "include_attachments": True,
        "milestones": True,
        "labels": True,
        "releases": True,
        "force_full": False,
        "max_attachment_mb": 50,
        "github_host": None,
        "quiet": False,
        "dry_run": False,
        "log_level": "info",
    }
    defaults.update(overrides)
    return MagicMock(**defaults)


def _sample_issue_node(number=1, updated_at="2026-01-01T00:00:00Z"):
    return {
        "id": f"I_kwDO_{number}",
        "number": number,
        "title": f"Issue {number}",
        "body": "See https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
        "state": "OPEN",
        "stateReason": None,
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": updated_at,
        "closedAt": None,
        "url": f"https://github.com/acme/app/issues/{number}",
        "locked": False,
        "activeLockReason": None,
        "author": {"login": "alice"},
        "assignees": {"pageInfo": {"hasNextPage": False}, "nodes": [{"login": "bob"}]},
        "comments": {"totalCount": 0},
        "labels": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [{"name": "bug", "color": "d73a4a"}],
        },
        "milestone": {"number": 1, "title": "v1"},
        "issueType": {
            "id": "IT_1",
            "name": "Bug",
            "description": "A bug",
            "color": "RED",
        },
        "parent": None,
        "subIssues": {"pageInfo": {"hasNextPage": False}, "nodes": []},
        "reactionGroups": [{"content": "THUMBS_UP", "reactors": {"totalCount": 2}}],
        "projectItems": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {
                    "id": "PVTI_1",
                    "project": {
                        "number": 3,
                        "title": "Roadmap",
                        "owner": {"login": "acme"},
                    },
                }
            ],
        },
    }


def _sample_pull_node(number=2, updated_at="2026-01-02T00:00:00Z"):
    return {
        "id": f"PR_kwDO_{number}",
        "number": number,
        "title": f"PR {number}",
        "body": "Body",
        "state": "OPEN",
        "isDraft": False,
        "headRefName": "feat",
        "baseRefName": "main",
        "createdAt": "2026-01-02T00:00:00Z",
        "updatedAt": updated_at,
        "closedAt": None,
        "mergedAt": None,
        "url": f"https://github.com/acme/app/pull/{number}",
        "author": {"login": "alice"},
        "assignees": {"pageInfo": {"hasNextPage": False}, "nodes": []},
        "reviewRequests": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {"requestedReviewer": {"__typename": "User", "login": "bob"}},
                {"requestedReviewer": {"__typename": "Team", "slug": "core"}},
                {"requestedReviewer": {"__typename": "Bot", "login": "dependabot"}},
                {"requestedReviewer": {"__typename": "Mannequin", "login": "old-dev"}},
            ],
        },
        "labels": {"pageInfo": {"hasNextPage": False}, "nodes": []},
        "milestone": None,
        "reviews": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {
                    "id": "PRR_1",
                    "state": "APPROVED",
                    "body": "LGTM",
                    "submittedAt": "2026-01-02T01:00:00Z",
                    "url": "https://github.com/acme/app/pull/2#pullrequestreview-1",
                    "author": {"login": "bob"},
                }
            ],
        },
        "reactionGroups": [],
        "projectItems": {"pageInfo": {"hasNextPage": False}, "nodes": []},
        "additions": 10,
        "deletions": 2,
        "changedFiles": 1,
        "merged": False,
        "mergeable": "MERGEABLE",
        "rebaseable": True,
        "mergeCommit": {"oid": "abc123"},
        "commits": {"totalCount": 1},
    }


def test_export_format_schema_matches_every_writer(tmp_path):
    """Every key emitted by every writer must be declared in export-format.json."""
    doc = build_export_format_document("1.2.3")
    entities = doc["entities"]

    issue = gb._graphql_issue_to_rest(_sample_issue_node(), include_projects=True)
    issue["comment_data"] = []
    issue["event_data"] = []
    assert set(issue.keys()) <= set(entities["issue"]["fields"])

    pull = gb._graphql_pull_to_rest(
        _sample_pull_node(), include_details=True, include_projects=True
    )
    pull["comment_regular_data"] = []
    pull["comment_data"] = []
    pull["commit_data"] = []
    assert set(pull.keys()) <= set(entities["pull_request"]["fields"])

    milestone = gb._graphql_milestone_to_rest(
        {
            "number": 1,
            "title": "v1",
            "description": "first",
            "state": "OPEN",
            "createdAt": "2026-01-01T00:00:00Z",
            "updatedAt": "2026-01-01T00:00:00Z",
            "closedAt": None,
            "dueOn": None,
            "openIssueCount": 1,
            "closedIssueCount": 0,
        }
    )
    assert set(milestone.keys()) <= set(entities["milestone"]["fields"])

    label = gb._graphql_label_to_rest(
        {"name": "bug", "color": "d73a4a", "description": "Bug"}
    )
    assert set(label.keys()) <= set(entities["label"]["fields"])

    release = gb._graphql_release_to_rest(
        {
            "tagName": "v1.0.0",
            "name": "v1.0.0",
            "description": "notes",
            "createdAt": "2026-01-01T00:00:00Z",
            "publishedAt": "2026-01-01T00:00:00Z",
            "updatedAt": "2026-01-01T00:00:00Z",
            "isDraft": False,
            "isPrerelease": False,
            "url": "https://github.com/acme/app/releases/tag/v1.0.0",
            "releaseAssets": {
                "pageInfo": {"hasNextPage": False},
                "nodes": [
                    {
                        "name": "app.tar.gz",
                        "size": 100,
                        "updatedAt": "2026-01-01T00:00:00Z",
                        "url": "https://github.com/acme/app/releases/download/v1.0.0/app.tar.gz",
                    }
                ],
            },
        }
    )
    assert set(release.keys()) <= set(entities["release"]["fields"])

    # Gap record keys
    gap_rec = GapRecord(tmp_path)
    gap_rec.upsert(
        "permission",
        "discussions",
        gap_class="open",
        reason="not_approved",
        detail="needs discussions: read",
    )
    gap_rec.save()
    gap_json = json.loads((tmp_path / "gaps.json").read_text(encoding="utf-8"))
    assert set(gap_json.keys()) <= set(entities["gap_record"]["fields"])

    # Attachment index keys
    repo_cwd = str(tmp_path / "repo")
    os.makedirs(repo_cwd, exist_ok=True)
    att_url = "https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111"
    backup_attachments(
        _make_args(),
        repo_cwd,
        {att_url: {"send_auth": True, "referenced_by": ["issues/1.json"]}},
        lambda url, dest, send_auth, max_bytes: open(dest, "wb").write(b"abc"),
        GapRecord(repo_cwd),
    )
    att_index = json.loads(
        (tmp_path / "repo" / "attachments" / "index.json").read_text(encoding="utf-8")
    )
    assert set(att_index.keys()) <= set(entities["attachment_index"]["fields"])

    # Export format file write
    out_path = write_export_format_file(str(tmp_path), "1.2.3")
    assert os.path.exists(out_path)


def test_permissions_admin_and_cli_flags():
    assert has_permission({"discussions": "read"}, "discussions") is True
    assert has_permission({"discussions": "write"}, "discussions") is True
    assert has_permission({"discussions": "admin"}, "discussions") is True
    assert has_permission({"discussions": "none"}, "discussions") is False
    assert has_permission({}, "discussions") is False

    args = gb.parse_args(["--output-directory", "/tmp/out"])
    assert args.max_attachment_mb == 50
    assert not hasattr(args, "strict_permissions")

    installation = {
        "installation_id": 99,
        "account_login": "acme",
        "account_type": "Organization",
        "permissions": {"metadata": "read"},
    }
    app_info = {"slug": "my-backup-app", "permissions": {"metadata": "read"}}
    assert (
        build_app_permissions_url(app_info, "github.com")
        == "https://github.com/settings/apps/my-backup-app/permissions"
    )
    assert (
        build_installation_url(installation, "github.com")
        == "https://github.com/organizations/acme/settings/installations/99"
    )
    guidance = format_missing_permission_guidance(
        "organization_projects", installation, app_info=app_info
    )
    assert "my-backup-app/permissions" in guidance["message"]
    assert "installations/99" in guidance["message"]


def test_hostile_attachment_urls_and_dedup(tmp_path):
    """D13 own-content rule: strict URL validation, no traversal, no cross-repo, no GHES leak."""
    assert canonicalize_attachment_url(
        "https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111?n=1",
        repo_owner="acme",
        repo_name="app",
    ) == (
        "https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
        True,
    )
    assert canonicalize_attachment_url(
        "https://github.com/user-attachments/files/12345/spec.pdf?download=1",
        repo_owner="acme",
        repo_name="app",
    ) == ("https://github.com/user-attachments/files/12345/spec.pdf", True)
    assert canonicalize_attachment_url(
        "https://github.com/acme/app/assets/42/abcdef-1234",
        repo_owner="acme",
        repo_name="app",
    ) == ("https://github.com/acme/app/assets/42/abcdef-1234", True)
    # Legacy user-images host NEVER receives auth token
    assert canonicalize_attachment_url(
        "https://user-images.githubusercontent.com/42/img.png?raw=1",
        repo_owner="acme",
        repo_name="app",
    ) == ("https://user-images.githubusercontent.com/42/img.png", False)

    hostile = [
        "https://github.com/user-attachments/assets/../../settings/tokens",
        "https://github.com/user-attachments/assets/%2e%2e/secret",
        "https://evil.example.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
        "https://github.com/other-org/other-repo/assets/42/abcdef",
        "https://github.com/acme/app/issues/1",
        "http://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
    ]
    for bad in hostile:
        assert (
            canonicalize_attachment_url(bad, repo_owner="acme", repo_name="app") is None
        )

    # GHES: never send GHES token to github.com!
    assert (
        canonicalize_attachment_url(
            "https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
            repo_owner="acme",
            repo_name="app",
            github_host="ghes.internal.example",
        )
        is None
    )
    assert canonicalize_attachment_url(
        "https://ghes.internal.example/user-attachments/assets/11111111-1111-1111-1111-111111111111",
        repo_owner="acme",
        repo_name="app",
        github_host="ghes.internal.example",
    ) == (
        "https://ghes.internal.example/user-attachments/assets/11111111-1111-1111-1111-111111111111",
        True,
    )

    # Query-string dedup: ?n=1 and ?n=2 collapse to one canonical entry
    found = extract_attachment_urls(
        [
            "![a](https://github.com/user-attachments/assets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa?n=1)",
            "![b](https://github.com/user-attachments/assets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa?n=2)",
        ],
        repo_owner="acme",
        repo_name="app",
    )
    assert found == [
        "https://github.com/user-attachments/assets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    ]

    # Collector tracks referenced_by across issues/pulls/discussions
    repo_dir = tmp_path / "repo"
    (repo_dir / "issues").mkdir(parents=True)
    (repo_dir / "issues" / "1.json").write_text(
        json.dumps(
            {
                "body": "https://github.com/user-attachments/assets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa?x=1"
            }
        ),
        encoding="utf-8",
    )
    refs = collect_attachments_from_repo_backup(
        str(repo_dir), repo_owner="acme", repo_name="app"
    )
    key = "https://github.com/user-attachments/assets/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    assert refs[key]["referenced_by"] == ["issues/1.json"]


def test_two_night_degraded_to_approved_success_flow(tmp_path):
    """Night 1 degraded -> Night 2 degraded (no new gap) -> Night 3 approved -> success + project_items backfilled."""
    out_dir = str(tmp_path)
    repo_cwd = str(tmp_path / "acme" / "repositories" / "app")
    os.makedirs(repo_cwd, exist_ok=True)
    issue_path = os.path.join(repo_cwd, "issues", "1.json")
    repo = {
        "name": "app",
        "full_name": "acme/app",
        "owner": {"login": "acme"},
        "has_issues": True,
        "has_discussions": False,
        "_installation_id": 10,
    }
    unapproved_inst = {
        "installation_id": 10,
        "account_login": "acme",
        "account_type": "Organization",
        "permissions": {"issues": "read", "metadata": "read"},
    }
    approved_inst = {
        "installation_id": 10,
        "account_login": "acme",
        "account_type": "Organization",
        "permissions": {
            "issues": "read",
            "metadata": "read",
            "organization_projects": "read",
        },
    }
    args = _make_args()
    issue_node = _sample_issue_node(number=1, updated_at="2026-01-01T00:00:00Z")

    # --- Night 1: permission missing -> open gap, project_items is null, status degraded ---
    backup_org_projects(args, out_dir, unapproved_inst, MagicMock())
    prefetched_n1 = [gb._graphql_issue_to_rest(issue_node, include_projects=False)]
    gb.backup_issues(
        args,
        repo_cwd,
        repo,
        "https://api.github.com/repos",
        prefetched_issues=prefetched_n1,
        include_project_items=False,
    )
    saved_n1 = json.loads(open(issue_path, encoding="utf-8").read())
    assert saved_n1["project_items"] is None
    assert "project_items" not in saved_n1["fetched_parts"]

    covered_n1 = collect_covered_gaps(out_dir, ["acme"], [("acme", "app")])
    gap_summary_n1 = summarize_gaps(covered_n1, "2026-01-01T00:00:00Z")
    assert gap_summary_n1["open_gaps"] == 1
    assert gap_summary_n1["open_gaps_new"] == 1
    gb.write_status_file(
        out_dir, "degraded", datetime(2026, 1, 1, tzinfo=timezone.utc), gap_summary_n1
    )
    status_n1 = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status_n1["status"] == "degraded"
    assert status_n1["last_ok_at"] is not None
    assert status_n1["last_success_at"] is None
    first_seen = covered_n1[0]["entry"]["first_seen_at"]

    # --- Night 2: still unapproved -> first_seen_at preserved, open_gaps_new == 0 ---
    backup_org_projects(args, out_dir, unapproved_inst, MagicMock())
    covered_n2 = collect_covered_gaps(out_dir, ["acme"], [("acme", "app")])
    assert covered_n2[0]["entry"]["first_seen_at"] == first_seen
    gap_summary_n2 = summarize_gaps(covered_n2, "2099-01-02T00:00:00Z")
    assert gap_summary_n2["open_gaps"] == 1
    assert gap_summary_n2["open_gaps_new"] == 0

    # --- Night 3: permission approved, issue updated_at UNCHANGED -> backfills project_items! ---
    def fake_projects_graphql(query, variables, installation_id):
        if "OrgProjects(" in query:
            return {
                "data": {
                    "organization": {
                        "projectsV2": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [],
                        }
                    }
                }
            }
        raise AssertionError(f"Unexpected query: {query}")

    backup_org_projects(args, out_dir, approved_inst, fake_projects_graphql)
    prefetched_n3 = [gb._graphql_issue_to_rest(issue_node, include_projects=True)]
    assert (
        is_schema_current(
            issue_path,
            "2026-01-01T00:00:00Z",
            required_parts=("core", "project_items"),
        )
        is False
    )
    gb.backup_issues(
        args,
        repo_cwd,
        repo,
        "https://api.github.com/repos",
        prefetched_issues=prefetched_n3,
        include_project_items=True,
    )
    saved_n3 = json.loads(open(issue_path, encoding="utf-8").read())
    assert saved_n3["project_items"] is not None
    assert len(saved_n3["project_items"]) == 1
    assert "project_items" in saved_n3["fetched_parts"]

    covered_n3 = collect_covered_gaps(out_dir, ["acme"], [("acme", "app")])
    gap_summary_n3 = summarize_gaps(covered_n3, "2026-01-03T00:00:00Z")
    assert gap_summary_n3["open_gaps"] == 0
    gb.write_status_file(
        out_dir, "success", datetime(2026, 1, 3, tzinfo=timezone.utc), gap_summary_n3
    )
    status_n3 = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status_n3["status"] == "success"
    assert status_n3["last_success_at"] is not None
    assert status_n3["last_ok_at"] is not None


def test_narrow_flag_preserves_existing_parts(tmp_path):
    """Running --issues without --issue-comments preserves existing comment_data and fetched_parts."""
    item_path = str(tmp_path / "1.json")
    existing = {
        "schema_version": SCHEMA_VERSION,
        "number": 1,
        "title": "Old title",
        "comment_data": [{"id": 101, "body": "keep me"}],
        "event_data": [{"id": 202, "event": "labeled"}],
        "fetched_parts": ["comments", "core", "events"],
    }
    with open(item_path, "w", encoding="utf-8") as f:
        json.dump(existing, f)

    new_item = {
        "schema_version": SCHEMA_VERSION,
        "number": 1,
        "title": "New title",
        "comment_data": None,
        "event_data": None,
        "fetched_parts": ["core"],
    }
    merged = merge_preserved_parts(
        item_path,
        new_item,
        {"comments": ["comment_data"], "events": ["event_data"]},
    )
    assert merged["title"] == "New title"
    assert merged["comment_data"] == [{"id": 101, "body": "keep me"}]
    assert merged["event_data"] == [{"id": 202, "event": "labeled"}]
    assert set(merged["fetched_parts"]) == {"core", "comments", "events"}


def test_attachments_proof_permanent_vs_open_gaps(tmp_path):
    """404 with proof -> permanent gap (skipped next run, still counted); 404 without proof -> open gap."""
    repo_cwd = str(tmp_path / "repo")
    os.makedirs(repo_cwd, exist_ok=True)
    url_proved = "https://github.com/acme/app/assets/1/proved-dead"
    url_unproved = "https://github.com/user-attachments/assets/22222222-2222-2222-2222-222222222222"
    url_403 = "https://github.com/user-attachments/assets/33333333-3333-3333-3333-333333333333"
    refs = {
        url_proved: {"send_auth": True, "referenced_by": ["issues/1.json"]},
        url_unproved: {"send_auth": True, "referenced_by": ["issues/1.json"]},
        url_403: {"send_auth": True, "referenced_by": ["issues/2.json"]},
    }
    calls = []

    def dl_night1(url, dest, send_auth, max_bytes):
        calls.append(url)
        if url == url_403:
            raise AttachmentHTTPError(url, 403, "Forbidden")
        raise AttachmentHTTPError(url, 404, "Not Found")

    gap_rec = GapRecord(repo_cwd)
    backup_attachments(
        _make_args(),
        repo_cwd,
        {url_proved: refs[url_proved]},
        dl_night1,
        gap_rec,
        proof_fn=lambda: True,
    )
    backup_attachments(
        _make_args(),
        repo_cwd,
        {
            url_proved: refs[url_proved],
            url_unproved: refs[url_unproved],
            url_403: refs[url_403],
        },
        dl_night1,
        gap_rec,
        proof_fn=lambda: False,
    )
    assert gap_rec.get("attachment", url_proved)["class"] == "permanent"
    assert gap_rec.get("attachment", url_unproved)["class"] == "open"
    assert gap_rec.get("attachment", url_403)["class"] == "open"
    assert gap_rec.get("attachment", url_403)["reason"] == "access_refused"

    # Night 2: proved-dead is NOT re-fetched, 403 self-heals when access granted
    calls.clear()

    def dl_night2(url, dest, send_auth, max_bytes):
        calls.append(url)
        if url == url_403:
            with open(dest, "wb") as f:
                f.write(b"recovered")
            return
        raise AttachmentHTTPError(url, 404, "Not Found")

    gap_rec2 = GapRecord(repo_cwd)
    result = backup_attachments(
        _make_args(), repo_cwd, refs, dl_night2, gap_rec2, proof_fn=lambda: False
    )
    assert url_proved not in calls
    assert url_unproved in calls
    assert url_403 in calls
    assert gap_rec2.get("attachment", url_403) is None
    assert gap_rec2.get("attachment", url_proved)["class"] == "permanent"
    assert result["bytes_added"] == len(b"recovered")

    # --force-full DOES retry permanent gaps
    calls.clear()
    backup_attachments(
        _make_args(force_full=True),
        repo_cwd,
        {url_proved: refs[url_proved]},
        dl_night2,
        gap_rec2,
        proof_fn=lambda: True,
    )
    assert url_proved in calls


def test_attachments_rate_limit_oversize_and_incremental_save(tmp_path):
    """Rate limit fails loudly; oversize records open gap; index saves after each file."""
    repo_cwd = str(tmp_path / "repo")
    os.makedirs(repo_cwd, exist_ok=True)
    url_ok = "https://github.com/user-attachments/assets/44444444-4444-4444-4444-444444444444"
    url_big = "https://github.com/user-attachments/assets/55555555-5555-5555-5555-555555555555"
    url_500 = "https://github.com/user-attachments/assets/66666666-6666-6666-6666-666666666666"
    url_rl = "https://github.com/user-attachments/assets/77777777-7777-7777-7777-777777777777"

    gap_rec = GapRecord(repo_cwd)

    def dl_with_500(url, dest, send_auth, max_bytes):
        if url == url_ok:
            with open(dest, "wb") as f:
                f.write(b"hello")
        elif url == url_big:
            raise AttachmentTooLargeError(url, 50 * 1024 * 1024, 60 * 1024 * 1024)
        elif url == url_500:
            raise AttachmentHTTPError(url, 502, "Bad Gateway")

    with pytest.raises(AttachmentHTTPError):
        backup_attachments(
            _make_args(),
            repo_cwd,
            {
                url_ok: {"send_auth": True, "referenced_by": ["issues/1.json"]},
                url_big: {"send_auth": True, "referenced_by": ["issues/1.json"]},
                url_500: {"send_auth": True, "referenced_by": ["issues/1.json"]},
            },
            dl_with_500,
            gap_rec,
        )
    # File 1 was already saved atomically to index.json before file 3 failed
    index = json.loads(
        (tmp_path / "repo" / "attachments" / "index.json").read_text(encoding="utf-8")
    )
    assert url_ok in index["files"]
    assert gap_rec.get("attachment", url_big)["reason"] == "too_large"

    # Rate limit fails loudly and is NOT recorded as a gap
    def dl_rl(url, dest, send_auth, max_bytes):
        raise AttachmentRateLimitError("rate limited")

    with pytest.raises(AttachmentRateLimitError):
        backup_attachments(
            _make_args(),
            repo_cwd,
            {url_rl: {"send_auth": True, "referenced_by": ["issues/1.json"]}},
            dl_rl,
            gap_rec,
        )
    assert gap_rec.get("attachment", url_rl) is None


def test_is_rate_limit_response():
    assert gb.is_rate_limit_response(429, {}) is True
    assert gb.is_rate_limit_response(403, {"X-RateLimit-Remaining": "0"}) is True
    assert gb.is_rate_limit_response(403, {"Retry-After": "120"}) is True
    assert gb.is_rate_limit_response(403, {"X-RateLimit-Remaining": "4999"}) is False
    assert gb.is_rate_limit_response(404, {}) is False


def test_graphql_truncation_raises():
    node = _sample_issue_node()
    node["assignees"]["pageInfo"]["hasNextPage"] = True
    with pytest.raises(RuntimeError, match="truncated"):
        gb._graphql_issue_to_rest(node, include_projects=True)


def test_discussions_replies_pagination_and_reply_edit_detection(tmp_path):
    """Replies paginate via node(id:) and an edited reply triggers incremental re-fetch."""
    repo_cwd = str(tmp_path / "repo")
    os.makedirs(repo_cwd, exist_ok=True)
    repo = {
        "name": "app",
        "owner": {"login": "acme"},
        "has_discussions": True,
        "_installation_id": 10,
        "_installation_permissions": {"discussions": "read"},
    }
    gap_rec = GapRecord(repo_cwd)
    reply_updated = ["2026-01-01T01:00:00Z"]
    comment_fetches = [0]

    def fake_graphql(query, variables, installation_id):
        if "RepoDiscussions(" in query:
            return {
                "data": {
                    "repository": {
                        "discussions": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [
                                {
                                    "id": "D_1",
                                    "number": 7,
                                    "title": "Q&A",
                                    "body": "Question",
                                    "url": "https://github.com/acme/app/discussions/7",
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "updatedAt": "2026-01-01T00:00:00Z",
                                    "closed": False,
                                    "closedAt": None,
                                    "stateReason": None,
                                    "locked": False,
                                    "activeLockReason": None,
                                    "upvoteCount": 1,
                                    "author": {"login": "alice"},
                                    "category": {
                                        "id": "DC_1",
                                        "name": "Q&A",
                                        "slug": "q-a",
                                        "description": "Questions",
                                        "isAnswerable": True,
                                    },
                                    "labels": {
                                        "pageInfo": {"hasNextPage": False},
                                        "nodes": [],
                                    },
                                    "reactionGroups": [],
                                    "answer": None,
                                    "answerChosenAt": None,
                                    "answerChosenBy": None,
                                    "comments": {
                                        "totalCount": 1,
                                        "nodes": [
                                            {
                                                "updatedAt": "2026-01-01T00:30:00Z",
                                                "replies": {
                                                    "nodes": [
                                                        {"updatedAt": reply_updated[0]}
                                                    ]
                                                },
                                            }
                                        ],
                                    },
                                }
                            ],
                        }
                    }
                }
            }
        if "DiscussionComments(" in query:
            comment_fetches[0] += 1
            return {
                "data": {
                    "repository": {
                        "discussion": {
                            "comments": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "id": "DC_c1",
                                        "body": "Answer",
                                        "url": "https://github.com/acme/app/discussions/7#c1",
                                        "createdAt": "2026-01-01T00:30:00Z",
                                        "updatedAt": "2026-01-01T00:30:00Z",
                                        "isAnswer": False,
                                        "author": {"login": "bob"},
                                        "reactionGroups": [],
                                        "replies": {
                                            "pageInfo": {
                                                "hasNextPage": True,
                                                "endCursor": "cur_r1",
                                            },
                                            "nodes": [
                                                {
                                                    "id": "DC_r1",
                                                    "body": "Reply 1",
                                                    "url": "https://github.com/acme/app/discussions/7#r1",
                                                    "createdAt": "2026-01-01T00:40:00Z",
                                                    "updatedAt": "2026-01-01T00:40:00Z",
                                                    "author": {"login": "alice"},
                                                    "reactionGroups": [],
                                                }
                                            ],
                                        },
                                    }
                                ],
                            }
                        }
                    }
                }
            }
        if "DiscussionCommentReplies(" in query:
            assert variables["commentId"] == "DC_c1"
            assert variables["after"] == "cur_r1"
            return {
                "data": {
                    "node": {
                        "replies": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [
                                {
                                    "id": "DC_r2",
                                    "body": "Reply 2",
                                    "url": "https://github.com/acme/app/discussions/7#r2",
                                    "createdAt": "2026-01-01T01:00:00Z",
                                    "updatedAt": reply_updated[0],
                                    "author": {"login": "bob"},
                                    "reactionGroups": [],
                                }
                            ],
                        }
                    }
                }
            }
        raise AssertionError(f"Unexpected query: {query}")

    backup_discussions(_make_args(), repo_cwd, repo, fake_graphql, gap_rec)
    saved = json.loads(
        (tmp_path / "repo" / "discussions" / "7.json").read_text(encoding="utf-8")
    )
    assert [r["id"] for r in saved["comments"][0]["replies"]] == ["DC_r1", "DC_r2"]
    assert comment_fetches[0] == 1

    # Unchanged reply -> skipped
    backup_discussions(_make_args(), repo_cwd, repo, fake_graphql, gap_rec)
    assert comment_fetches[0] == 1

    # Edited reply (discussion.updatedAt unchanged!) -> triggers re-fetch!
    reply_updated[0] = "2026-01-02T00:00:00Z"
    backup_discussions(_make_args(), repo_cwd, repo, fake_graphql, gap_rec)
    assert comment_fetches[0] == 2


def test_discussions_deleted_race_skips_cleanly(tmp_path):
    repo_cwd = str(tmp_path / "repo")
    os.makedirs(repo_cwd, exist_ok=True)
    repo = {
        "name": "app",
        "owner": {"login": "acme"},
        "has_discussions": True,
        "_installation_id": 10,
        "_installation_permissions": {"discussions": "read"},
    }
    gap_rec = GapRecord(repo_cwd)

    def fake_graphql(query, variables, installation_id):
        if "RepoDiscussions(" in query:
            return {
                "data": {
                    "repository": {
                        "discussions": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [
                                {
                                    "id": "D_gone",
                                    "number": 9,
                                    "title": "Vanished",
                                    "body": "",
                                    "url": "https://github.com/acme/app/discussions/9",
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "updatedAt": "2026-01-01T00:00:00Z",
                                    "closed": False,
                                    "closedAt": None,
                                    "stateReason": None,
                                    "locked": False,
                                    "activeLockReason": None,
                                    "upvoteCount": 0,
                                    "author": None,
                                    "category": {
                                        "id": "DC_1",
                                        "name": "General",
                                        "slug": "general",
                                        "description": None,
                                        "isAnswerable": False,
                                    },
                                    "labels": {
                                        "pageInfo": {"hasNextPage": False},
                                        "nodes": [],
                                    },
                                    "reactionGroups": [],
                                    "answer": None,
                                    "answerChosenAt": None,
                                    "answerChosenBy": None,
                                    "comments": {"totalCount": 0, "nodes": []},
                                }
                            ],
                        }
                    }
                }
            }
        # Deleted between list and comment fetch
        return {"data": {"repository": {"discussion": None}}}

    backup_discussions(_make_args(), repo_cwd, repo, fake_graphql, gap_rec)
    assert not os.path.exists(os.path.join(repo_cwd, "discussions", "9.json"))
    assert gap_rec.entries == []


def test_projects_per_project_isolation_and_unknown_field_value(tmp_path, caplog):
    """One failing project does not abort the org; unknown field values are preserved with WARNING."""
    with caplog.at_level(logging.WARNING):
        val = normalize_field_value(
            {
                "__typename": "ProjectV2ItemFieldFutureTypeValue",
                "customPayload": 42,
                "field": {"id": "F_9", "name": "Future", "dataType": "TEXT"},
            }
        )
    assert val["typename"] == "ProjectV2ItemFieldFutureTypeValue"
    assert val["value"]["customPayload"] == 42
    assert any(
        "Preserving unknown ProjectV2 field value type" in r.getMessage()
        for r in caplog.records
    )

    installation = {
        "installation_id": 10,
        "account_login": "acme",
        "account_type": "Organization",
        "permissions": {"organization_projects": "read"},
    }

    def fake_graphql(query, variables, installation_id):
        if "OrgProjects(" in query:
            return {
                "data": {
                    "organization": {
                        "projectsV2": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [
                                {
                                    "id": "PVT_1",
                                    "number": 1,
                                    "title": "Broken",
                                    "shortDescription": "",
                                    "readme": "",
                                    "public": False,
                                    "closed": False,
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "updatedAt": "2026-01-01T00:00:00Z",
                                    "url": "https://github.com/orgs/acme/projects/1",
                                },
                                {
                                    "id": "PVT_2",
                                    "number": 2,
                                    "title": "Healthy",
                                    "shortDescription": "",
                                    "readme": "",
                                    "public": False,
                                    "closed": False,
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "updatedAt": "2026-01-01T00:00:00Z",
                                    "url": "https://github.com/orgs/acme/projects/2",
                                },
                            ],
                        }
                    }
                }
            }
        if variables.get("number") == 1:
            raise RuntimeError("transient error on project 1")
        if "OrgProjectDetails(" in query:
            return {
                "data": {
                    "organization": {
                        "projectV2": {
                            "fields": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [],
                            },
                            "views": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [],
                            },
                            "statusUpdates": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [],
                            },
                        }
                    }
                }
            }
        if "OrgProjectItems(" in query:
            return {
                "data": {
                    "organization": {
                        "projectV2": {
                            "items": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [],
                            }
                        }
                    }
                }
            }
        raise AssertionError(f"Unexpected query: {query}")

    stats = backup_org_projects(_make_args(), str(tmp_path), installation, fake_graphql)
    assert os.path.exists(tmp_path / "acme" / "projects" / "2.json")
    assert stats["total"] == 2
    assert len(stats["failed"]) == 1


def test_download_attachment_auth_rate_limit_and_size_cap(tmp_path):
    """Real download_attachment call path: auth header gating, rate limit, size cap."""
    args = _make_args()
    dest = str(tmp_path / "file.bin")

    class _FakeResp:
        def __init__(self, status_code, headers=None, chunks=None):
            self.status_code = status_code
            self.headers = headers or {}
            self._chunks = chunks or []
            self.reason = "ERR"

        def iter_content(self, chunk_size=65536):
            return iter(self._chunks)

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    session = MagicMock()
    with (
        patch.object(gb, "get_github_http_session", return_value=session),
        patch.object(gb, "get_auth", return_value="secret-tok"),
    ):
        # 1. send_auth=False must NOT attach Authorization header
        session.get.return_value = _FakeResp(200, {"Content-Length": "3"}, [b"abc"])
        gb.download_attachment(
            args,
            10,
            "https://user-images.githubusercontent.com/1/a.png",
            dest,
            send_auth=False,
        )
        sent_headers = session.get.call_args[1]["headers"]
        assert "Authorization" not in sent_headers
        assert open(dest, "rb").read() == b"abc"

        # 2. send_auth=True attaches Bearer token
        session.get.return_value = _FakeResp(200, {"Content-Length": "2"}, [b"ok"])
        gb.download_attachment(
            args,
            10,
            "https://github.com/user-attachments/assets/11111111-1111-1111-1111-111111111111",
            dest,
            send_auth=True,
        )
        assert (
            session.get.call_args[1]["headers"]["Authorization"] == "Bearer secret-tok"
        )

        # 3. 429 raises AttachmentRateLimitError
        session.get.return_value = _FakeResp(429, {"Retry-After": "60"})
        with pytest.raises(AttachmentRateLimitError):
            gb.download_attachment(
                args, 10, "https://github.com/user-attachments/assets/x", dest
            )

        # 4. Streaming oversize raises AttachmentTooLargeError and deletes partial file
        session.get.return_value = _FakeResp(200, {}, [b"123456", b"789012"])
        oversize_dest = str(tmp_path / "big.bin")
        with pytest.raises(AttachmentTooLargeError):
            gb.download_attachment(
                args,
                10,
                "https://github.com/user-attachments/assets/x",
                oversize_dest,
                max_bytes=10,
            )
        assert not os.path.exists(oversize_dest)


def test_fetch_github_app_info_logs_warning_on_failure(caplog):
    with (
        patch.object(gb.jwt, "encode", side_effect=RuntimeError("boom")),
        caplog.at_level(logging.WARNING),
    ):
        result = gb.fetch_github_app_info("123", "bad-key")
    assert result is None
    assert any("GET /app" in r.getMessage() for r in caplog.records)


def test_overview_and_main_quiet_and_run_log(tmp_path, capsys):
    """Overview format, truncation at 10 lines, pre-lock log buffering, and --quiet behavior."""
    buf = PreLockLogBuffer()
    logger = logging.getLogger("test_prelock_logger")
    logger.setLevel(logging.INFO)
    logger.addHandler(buf)
    logger.info("before lock line")
    logger.removeHandler(buf)

    log_path, handler = attach_run_log(
        str(tmp_path),
        logging.INFO,
        buf,
        logging.Formatter("%(levelname)s %(message)s"),
    )
    handler.close()
    assert "before lock line" in open(log_path, encoding="utf-8").read()

    # Overview truncation + ordering
    gaps = [
        {
            "scope": f"acme/app-{i}",
            "path": str(tmp_path / "acme" / "repositories" / f"app-{i}" / "gaps.json"),
            "entry": {
                "kind": "attachment",
                "key": f"https://github.com/user-attachments/assets/{i}",
                "class": "open",
                "reason": "access_refused",
                "detail": f"403 on {i}",
                "first_seen_at": "2026-01-01T00:00:00Z",
                "last_attempt_at": "2026-01-01T00:00:00Z",
            },
        }
        for i in range(15)
    ]
    status_data = {
        "status": "degraded",
        "started_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:01:00Z",
        "summary": {
            "repositories_backed_up": 1,
            "open_gaps": 15,
            "open_gaps_new": 15,
            "permanent_gaps": 0,
            "permanent_gaps_new": 0,
        },
        "errors": [],
    }
    text = format_overview(
        status_data, gaps, str(tmp_path), warning_count=3, max_lines=10
    )
    assert "degraded" in text.lower()
    assert "more" in text
    assert "last-run.log" in text
    assert "status.json" in text

    # WarningCounterHandler counts WARNING
    wc = WarningCounterHandler()
    rec_info = logging.LogRecord("x", logging.INFO, "", 0, "ok", (), None)
    rec_warn = logging.LogRecord("x", logging.WARNING, "", 0, "warn", (), None)
    wc.emit(rec_info)
    wc.emit(rec_warn)
    assert wc.count == 1

    # 1. --dry-run must NOT create last-run.log
    dry_dir = tmp_path / "dry"
    dry_dir.mkdir()
    with (
        patch.object(
            main_mod,
            "parse_args",
            return_value=_make_args(
                output_directory=str(dry_dir),
                quiet=False,
                dry_run=True,
                include_projects=False,
                include_everything=False,
                include_discussions=False,
            ),
        ),
        patch.object(main_mod, "collect_backup_plan", return_value=[]),
    ):
        main_mod.main([])
    capsys.readouterr()
    assert not os.path.exists(dry_dir / "last-run.log")

    # 2. --quiet on success prints overview and creates last-run.log
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()

    def fake_backup_ok(args, output_directory, repositories):
        return {
            "repositories_backed_up": 1,
            "repositories_failed": 0,
            "errors": [],
            "_covered_repos": [],
        }

    with (
        patch.object(
            main_mod,
            "parse_args",
            return_value=_make_args(
                output_directory=str(ok_dir),
                quiet=True,
                dry_run=False,
                include_projects=False,
                include_everything=False,
                include_discussions=False,
            ),
        ),
        patch.object(main_mod, "collect_backup_plan", return_value=[]),
        patch.object(main_mod, "filter_repositories", return_value=[]),
        patch.object(main_mod, "backup_repositories", side_effect=fake_backup_ok),
    ):
        main_mod.main([])
    out_ok = capsys.readouterr().out
    assert "success" in out_ok.lower()
    assert os.path.exists(ok_dir / "last-run.log")

    # 3. --quiet on failed prints overview AND last-run.log to stdout
    fail_dir = tmp_path / "fail"
    fail_dir.mkdir()
    with (
        patch.object(
            main_mod,
            "parse_args",
            return_value=_make_args(
                output_directory=str(fail_dir),
                quiet=True,
                dry_run=False,
                include_projects=False,
                include_everything=False,
                include_discussions=False,
            ),
        ),
        patch.object(
            main_mod, "collect_backup_plan", side_effect=RuntimeError("fatal boom")
        ),
    ):
        with pytest.raises(SystemExit) as exc:
            main_mod.main([])
        assert exc.value.code == 1
    out_fail = capsys.readouterr().out
    assert "failed" in out_fail.lower()
    assert "fatal boom" in out_fail
    assert os.path.exists(fail_dir / "last-run.log")
