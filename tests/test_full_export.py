"""Tests for full export format, Projects v2, Discussions, Attachments, and enriched metadata."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from github_backup.attachments import (
    backup_attachments,
    collect_urls_from_item,
    collect_urls_from_repo_backup,
    extract_attachment_urls,
)
from github_backup.discussions import (
    backup_discussions,
    check_discussions_permission,
)
from github_backup.export_format import (
    EXPORT_FORMAT_FILENAME,
    SCHEMA_VERSION,
    atomic_write_json,
    build_export_format_document,
    is_schema_current,
    write_export_format_file,
)
from github_backup.projects import (
    backup_org_projects,
    check_org_projects_permission,
)


def _make_args(**overrides):
    defaults = {
        "force_full": False,
        "skip_existing": False,
        "include_projects": True,
        "include_discussions": True,
        "include_attachments": True,
        "include_everything": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


# ---------------------------------------------------------------------------
# Export format contract & schema versioning
# ---------------------------------------------------------------------------


def test_write_export_format_file_creates_complete_contract(tmp_path):
    written = write_export_format_file(tmp_path, "0.5.0")
    assert written == tmp_path / EXPORT_FORMAT_FILENAME
    data = json.loads(written.read_text(encoding="utf-8"))

    assert data["schema_version"] == SCHEMA_VERSION
    assert data["tool"] == "github-backup-app"
    assert data["tool_version"] == "0.5.0"
    assert "directory_layout" in data
    assert "cross_references" in data
    assert "restore_notes" in data
    for entity in (
        "project_v2",
        "issue",
        "pull_request",
        "discussion",
        "milestone",
        "label",
        "release",
        "attachment_index",
        "repository_mirror",
    ):
        assert entity in data["entities"]


def test_is_schema_current_handles_version_upgrade_and_timestamps(tmp_path):
    item_file = tmp_path / "1.json"

    # Legacy v1 file (no schema_version) must NOT be skipped even if updated_at matches
    atomic_write_json(item_file, {"number": 1, "updated_at": "2026-12-01T10:00:00Z"})
    assert not is_schema_current(item_file, "2026-12-01T10:00:00Z")

    # Current v2 file with matching timestamp IS skipped
    atomic_write_json(
        item_file,
        {
            "schema_version": SCHEMA_VERSION,
            "number": 1,
            "updated_at": "2026-12-01T10:00:00Z",
        },
    )
    assert is_schema_current(item_file, "2026-12-01T10:00:00Z")

    # Newer API timestamp forces refresh
    assert not is_schema_current(item_file, "2026-12-02T00:00:00Z")

    # force_full always forces refresh
    assert not is_schema_current(item_file, "2026-12-01T10:00:00Z", force_full=True)


# ---------------------------------------------------------------------------
# Organization Projects v2
# ---------------------------------------------------------------------------


def test_org_projects_fails_loudly_on_missing_permission(tmp_path):
    installation = {
        "installation_id": 42,
        "account_type": "Organization",
        "account_login": "acme",
        "permissions": {"contents": "read", "issues": "read"},
    }
    with pytest.raises(PermissionError, match="organization_projects"):
        check_org_projects_permission(installation)

    with pytest.raises(PermissionError, match="organization_projects"):
        backup_org_projects(
            _make_args(),
            tmp_path,
            installation,
            graphql_fn=lambda q, v, iid: pytest.fail("should not query GraphQL"),
        )


def test_user_installation_skips_org_projects_cleanly(tmp_path):
    installation = {
        "installation_id": 7,
        "account_type": "User",
        "account_login": "schlomo",
        "permissions": {"contents": "read"},
    }
    calls = []
    result = backup_org_projects(
        _make_args(),
        tmp_path,
        installation,
        graphql_fn=lambda q, v, iid: calls.append(q),
    )
    assert result == {"total": 0, "skipped": 0}
    assert calls == []


def test_org_projects_full_backup_and_incremental_skip(tmp_path):
    installation = {
        "installation_id": 42,
        "account_type": "Organization",
        "account_login": "acme",
        "permissions": {"organization_projects": "read"},
    }

    list_response = {
        "data": {
            "organization": {
                "projectsV2": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {
                            "id": "PVT_1",
                            "number": 3,
                            "title": "Company Roadmap",
                            "shortDescription": "All company tasks",
                            "readme": "# Roadmap",
                            "public": False,
                            "closed": False,
                            "createdAt": "2026-01-01T00:00:00Z",
                            "updatedAt": "2026-12-10T12:00:00Z",
                            "url": "https://github.com/orgs/acme/projects/3",
                        }
                    ],
                }
            }
        }
    }

    detail_response = {
        "data": {
            "organization": {
                "projectV2": {
                    "fields": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "__typename": "ProjectV2Field",
                                "id": "PVTF_title",
                                "name": "Title",
                                "dataType": "TITLE",
                            },
                            {
                                "__typename": "ProjectV2SingleSelectField",
                                "id": "PVTSSF_status",
                                "name": "Status",
                                "dataType": "SINGLE_SELECT",
                                "options": [
                                    {
                                        "id": "opt_todo",
                                        "name": "Todo",
                                        "color": "GREEN",
                                        "description": "Not started",
                                    },
                                    {
                                        "id": "opt_done",
                                        "name": "Done",
                                        "color": "PURPLE",
                                        "description": "Completed",
                                    },
                                ],
                            },
                            {
                                "__typename": "ProjectV2IterationField",
                                "id": "PVTIF_sprint",
                                "name": "Sprint",
                                "dataType": "ITERATION",
                                "configuration": {
                                    "iterations": [
                                        {
                                            "id": "iter_1",
                                            "title": "Sprint 1",
                                            "startDate": "2026-12-01",
                                            "duration": 14,
                                        }
                                    ],
                                    "completedIterations": [],
                                },
                            },
                        ],
                    },
                    "views": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "PVTV_1",
                                "number": 1,
                                "name": "Board",
                                "layout": "BOARD_LAYOUT",
                                "filter": "is:open",
                                "fields": {
                                    "nodes": [{"id": "PVTSSF_status", "name": "Status"}]
                                },
                                "groupByFields": {
                                    "nodes": [{"id": "PVTSSF_status", "name": "Status"}]
                                },
                                "sortByFields": {"nodes": []},
                                "verticalGroupByFields": {"nodes": []},
                            }
                        ],
                    },
                    "statusUpdates": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "PVTSU_1",
                                "body": "On track",
                                "status": "ON_TRACK",
                                "startDate": "2026-12-01",
                                "targetDate": "2026-12-31",
                                "createdAt": "2026-12-05T08:00:00Z",
                                "updatedAt": "2026-12-05T08:00:00Z",
                                "creator": {"login": "schlomo"},
                            }
                        ],
                    },
                }
            }
        }
    }

    items_page_1 = {
        "data": {
            "organization": {
                "projectV2": {
                    "items": {
                        "pageInfo": {"hasNextPage": True, "endCursor": "cur1"},
                        "nodes": [
                            {
                                "id": "PVTI_1",
                                "type": "ISSUE",
                                "isArchived": False,
                                "createdAt": "2026-12-01T10:00:00Z",
                                "updatedAt": "2026-12-10T11:00:00Z",
                                "content": {
                                    "__typename": "Issue",
                                    "id": "I_1",
                                    "number": 10,
                                    "title": "Build export",
                                    "state": "OPEN",
                                    "url": "https://github.com/acme/tasks/issues/10",
                                    "repository": {
                                        "name": "tasks",
                                        "owner": {"login": "acme"},
                                    },
                                },
                                "fieldValues": {
                                    "nodes": [
                                        {
                                            "__typename": "ProjectV2ItemFieldSingleSelectValue",
                                            "name": "Todo",
                                            "optionId": "opt_todo",
                                            "color": "GREEN",
                                            "field": {
                                                "id": "PVTSSF_status",
                                                "name": "Status",
                                                "dataType": "SINGLE_SELECT",
                                            },
                                        },
                                        {
                                            "__typename": "ProjectV2ItemFieldIterationValue",
                                            "title": "Sprint 1",
                                            "iterationId": "iter_1",
                                            "startDate": "2026-12-01",
                                            "duration": 14,
                                            "field": {
                                                "id": "PVTIF_sprint",
                                                "name": "Sprint",
                                                "dataType": "ITERATION",
                                            },
                                        },
                                    ]
                                },
                            }
                        ],
                    }
                }
            }
        }
    }

    items_page_2 = {
        "data": {
            "organization": {
                "projectV2": {
                    "items": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "PVTI_2",
                                "type": "DRAFT_ISSUE",
                                "isArchived": False,
                                "createdAt": "2026-12-02T10:00:00Z",
                                "updatedAt": "2026-12-02T10:00:00Z",
                                "content": {
                                    "__typename": "DraftIssue",
                                    "id": "DI_2",
                                    "title": "Unlinked board note",
                                    "body": "Remember to review Q1",
                                    "createdAt": "2026-12-02T10:00:00Z",
                                    "updatedAt": "2026-12-02T10:00:00Z",
                                    "creator": {"login": "schlomo"},
                                    "assignees": {"nodes": [{"login": "alice"}]},
                                },
                                "fieldValues": {"nodes": []},
                            }
                        ],
                    }
                }
            }
        }
    }

    calls = []

    def fake_graphql(query, variables, iid):
        assert iid == 42
        calls.append((query, variables))
        if "projectsV2(" in query:
            return list_response
        if "statusUpdates(" in query:
            return detail_response
        if "items(" in query:
            return (
                items_page_2 if variables.get("itemsAfter") == "cur1" else items_page_1
            )
        raise AssertionError(f"Unexpected query: {query}")

    res1 = backup_org_projects(_make_args(), tmp_path, installation, fake_graphql)
    assert res1 == {"total": 1, "skipped": 0}
    assert len(calls) == 4  # list + details + 2 item pages

    project_file = tmp_path / "acme" / "projects" / "3.json"
    assert project_file.exists()
    saved = json.loads(project_file.read_text(encoding="utf-8"))
    assert saved["schema_version"] == SCHEMA_VERSION
    assert saved["number"] == 3
    assert saved["owner"] == "acme"
    assert len(saved["fields"]) == 3
    assert saved["fields"][1]["options"][0]["name"] == "Todo"
    assert saved["fields"][2]["iterations"][0]["title"] == "Sprint 1"
    assert saved["views"][0]["layout"] == "BOARD_LAYOUT"
    assert saved["status_updates"][0]["status"] == "ON_TRACK"
    assert len(saved["items"]) == 2
    assert saved["items"][0]["content"]["owner"] == "acme"
    assert saved["items"][0]["content"]["repo"] == "tasks"
    assert saved["items"][0]["content"]["number"] == 10
    assert saved["items"][0]["field_values"][0]["value"]["name"] == "Todo"
    assert saved["items"][1]["type"] == "DRAFT_ISSUE"
    assert saved["items"][1]["content"]["assignees"] == [{"login": "alice"}]

    # Second run: unchanged updated_at -> skips details and items
    calls.clear()
    res2 = backup_org_projects(_make_args(), tmp_path, installation, fake_graphql)
    assert res2 == {"total": 1, "skipped": 1}
    assert len(calls) == 1  # only the listing query


# ---------------------------------------------------------------------------
# Discussions
# ---------------------------------------------------------------------------


def test_discussions_skips_when_disabled_and_fails_on_missing_permission(tmp_path):
    repo_disabled = {
        "owner": {"login": "acme"},
        "name": "tasks",
        "has_discussions": False,
        "_installation_id": 42,
        "_installation_permissions": {"contents": "read"},
    }
    res = backup_discussions(
        _make_args(),
        tmp_path,
        repo_disabled,
        graphql_fn=lambda q, v, iid: pytest.fail("should not call GraphQL"),
    )
    assert res == {"total": 0, "skipped": 0}

    repo_enabled_no_perm = {
        "owner": {"login": "acme"},
        "name": "tasks",
        "has_discussions": True,
        "_installation_id": 42,
        "_installation_permissions": {"contents": "read"},
    }
    with pytest.raises(PermissionError, match="discussions"):
        check_discussions_permission(repo_enabled_no_perm)


def test_discussions_backup_with_nested_replies_and_incremental_skip(tmp_path):
    repo = {
        "owner": {"login": "acme"},
        "name": "tasks",
        "has_discussions": True,
        "_installation_id": 42,
        "_installation_permissions": {"discussions": "read"},
    }

    list_resp = {
        "data": {
            "repository": {
                "discussions": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {
                            "id": "D_1",
                            "number": 5,
                            "title": "Q1 Planning",
                            "body": "See ![img](https://github.com/user-attachments/assets/abc-123)",
                            "url": "https://github.com/acme/tasks/discussions/5",
                            "createdAt": "2026-12-01T09:00:00Z",
                            "updatedAt": "2026-12-09T09:00:00Z",
                            "closed": False,
                            "closedAt": None,
                            "stateReason": None,
                            "locked": False,
                            "activeLockReason": None,
                            "upvoteCount": 3,
                            "author": {"login": "schlomo"},
                            "category": {
                                "id": "DIC_1",
                                "name": "General",
                                "slug": "general",
                                "description": "General chat",
                                "isAnswerable": True,
                            },
                            "labels": {
                                "nodes": [{"name": "planning", "color": "0052cc"}]
                            },
                            "reactionGroups": [
                                {"content": "THUMBS_UP", "reactors": {"totalCount": 2}}
                            ],
                            "answer": {"id": "DC_1"},
                            "answerChosenAt": "2026-12-02T10:00:00Z",
                            "answerChosenBy": {"login": "schlomo"},
                        }
                    ],
                }
            }
        }
    }

    comments_resp = {
        "data": {
            "repository": {
                "discussion": {
                    "comments": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "DC_1",
                                "body": "Agreed!",
                                "url": "https://github.com/acme/tasks/discussions/5#discussioncomment-1",
                                "createdAt": "2026-12-01T10:00:00Z",
                                "updatedAt": "2026-12-01T10:00:00Z",
                                "isAnswer": True,
                                "author": {"login": "alice"},
                                "reactionGroups": [],
                                "replies": {
                                    "pageInfo": {
                                        "hasNextPage": False,
                                        "endCursor": None,
                                    },
                                    "nodes": [
                                        {
                                            "id": "DC_2",
                                            "body": "Thanks!",
                                            "url": "https://github.com/acme/tasks/discussions/5#discussioncomment-2",
                                            "createdAt": "2026-12-01T11:00:00Z",
                                            "updatedAt": "2026-12-01T11:00:00Z",
                                            "author": {"login": "schlomo"},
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

    calls = []

    def fake_graphql(query, variables, iid):
        calls.append(query)
        if "discussions(" in query:
            return list_resp
        if "discussion(number:" in query:
            return comments_resp
        raise AssertionError(f"Unexpected query: {query}")

    res1 = backup_discussions(_make_args(), tmp_path, repo, fake_graphql)
    assert res1 == {"total": 1, "skipped": 0}
    disc_file = tmp_path / "discussions" / "5.json"
    saved = json.loads(disc_file.read_text(encoding="utf-8"))
    assert saved["schema_version"] == SCHEMA_VERSION
    assert saved["category"]["slug"] == "general"
    assert saved["answer_id"] == "DC_1"
    assert saved["reactions"] == {"THUMBS_UP": 2}
    assert len(saved["comments"]) == 1
    assert saved["comments"][0]["replies"][0]["body"] == "Thanks!"

    # Second run skips unchanged discussion
    calls.clear()
    res2 = backup_discussions(_make_args(), tmp_path, repo, fake_graphql)
    assert res2 == {"total": 1, "skipped": 1}
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# User-attachments
# ---------------------------------------------------------------------------


def test_extract_and_backup_attachments_idempotent_and_fails_loudly(tmp_path):
    md = (
        "Here is an image ![s](https://github.com/user-attachments/assets/1111-2222) "
        "and a file [doc.pdf](https://github.com/user-attachments/files/999/doc.pdf), "
        'plus legacy <img src="https://user-images.githubusercontent.com/1/shot.png"> '
        "and unrelated https://example.com/foo.png."
    )
    urls = extract_attachment_urls([md])
    assert urls == [
        "https://github.com/user-attachments/assets/1111-2222",
        "https://github.com/user-attachments/files/999/doc.pdf",
        "https://user-images.githubusercontent.com/1/shot.png",
    ]

    # Write a fake issue JSON on disk and verify repo scanner finds URLs
    issue_dir = tmp_path / "issues"
    issue_dir.mkdir()
    atomic_write_json(
        issue_dir / "1.json",
        {
            "body": md,
            "comment_data": [
                {"body": "dup https://github.com/user-attachments/assets/1111-2222"}
            ],
        },
    )
    found = collect_urls_from_repo_backup(tmp_path)
    assert found == urls

    downloaded = []

    def fake_download(url, dest_path):
        downloaded.append(url)
        Path(dest_path).write_bytes(f"bytes:{url}".encode("utf-8"))

    res1 = backup_attachments(_make_args(), tmp_path, urls, fake_download)
    assert res1 == {"downloaded": 3, "skipped": 0}
    assert len(downloaded) == 3

    index = json.loads(
        (tmp_path / "attachments" / "index.json").read_text(encoding="utf-8")
    )
    assert set(index["files"].keys()) == set(urls)
    for entry in index["files"].values():
        assert (tmp_path / "attachments" / entry["filename"]).exists()
        assert len(entry["sha256"]) == 64

    # Repeat run skips all 3
    downloaded.clear()
    res2 = backup_attachments(_make_args(), tmp_path, urls, fake_download)
    assert res2 == {"downloaded": 0, "skipped": 3}
    assert downloaded == []

    # Download failure must raise loudly (never swallow)
    def failing_download(url, dest_path):
        raise RuntimeError("HTTP 403 Forbidden")

    with pytest.raises(RuntimeError, match="403"):
        backup_attachments(
            _make_args(force_full=True), tmp_path, [urls[0]], failing_download
        )


# ---------------------------------------------------------------------------
# Enriched Issues & PRs GraphQL + CLI + App Creator
# ---------------------------------------------------------------------------


def test_enriched_issue_and_pr_graphql_normalization_and_query_gating(tmp_path):
    from github_backup.github_backup import (
        _build_repo_metadata_graphql_query,
        _graphql_issue_to_rest,
        _graphql_milestone_to_rest,
        _graphql_pull_to_rest,
        parse_args,
    )

    q_without_projects = _build_repo_metadata_graphql_query(
        {"issues": True, "pulls": True, "projects": False}
    )
    assert "assignees" in q_without_projects
    assert "subIssues" in q_without_projects
    assert "issueType" in q_without_projects
    assert "reviews(" in q_without_projects
    assert "projectItems(" not in q_without_projects

    q_with_projects = _build_repo_metadata_graphql_query(
        {"issues": True, "pulls": True, "projects": True}
    )
    assert "projectItems(" in q_with_projects

    issue = _graphql_issue_to_rest(
        {
            "id": "I_99",
            "number": 12,
            "title": "Task",
            "body": "- [ ] step",
            "state": "OPEN",
            "stateReason": "REOPENED",
            "createdAt": "2026-12-01T00:00:00Z",
            "updatedAt": "2026-12-02T00:00:00Z",
            "closedAt": None,
            "url": "https://github.com/acme/tasks/issues/12",
            "author": {"login": "schlomo"},
            "assignees": {"nodes": [{"login": "alice"}]},
            "labels": {"nodes": [{"name": "p1", "color": "ff0000"}]},
            "milestone": {"number": 1, "title": "M1"},
            "issueType": {
                "id": "IT_1",
                "name": "Task",
                "description": "Work item",
                "color": "BLUE",
            },
            "parent": {
                "number": 1,
                "repository": {"name": "tasks", "owner": {"login": "acme"}},
            },
            "subIssues": {
                "nodes": [
                    {
                        "number": 13,
                        "repository": {"name": "tasks", "owner": {"login": "acme"}},
                    }
                ]
            },
            "locked": True,
            "activeLockReason": "RESOLVED",
            "reactionGroups": [{"content": "ROCKET", "reactors": {"totalCount": 1}}],
            "projectItems": {
                "nodes": [
                    {
                        "id": "PVTI_9",
                        "project": {
                            "number": 3,
                            "title": "Roadmap",
                            "owner": {"login": "acme"},
                        },
                    }
                ]
            },
            "comments": {"totalCount": 4},
        }
    )
    assert issue["schema_version"] == SCHEMA_VERSION
    assert issue["id"] == "I_99"
    assert issue["assignees"] == [{"login": "alice"}]
    assert issue["state_reason"] == "REOPENED"
    assert issue["issue_type"]["name"] == "Task"
    assert issue["parent"] == {"owner": "acme", "repo": "tasks", "number": 1}
    assert issue["sub_issues"] == [{"owner": "acme", "repo": "tasks", "number": 13}]
    assert issue["locked"] is True
    assert issue["reactions"] == {"ROCKET": 1}
    assert issue["project_items"][0]["project_number"] == 3

    pull = _graphql_pull_to_rest(
        {
            "id": "PR_5",
            "number": 20,
            "title": "Add export",
            "body": "Details",
            "state": "OPEN",
            "isDraft": True,
            "headRefName": "feat/export",
            "baseRefName": "main",
            "createdAt": "2026-12-01T00:00:00Z",
            "updatedAt": "2026-12-02T00:00:00Z",
            "closedAt": None,
            "mergedAt": None,
            "url": "https://github.com/acme/tasks/pull/20",
            "author": {"login": "schlomo"},
            "assignees": {"nodes": [{"login": "bob"}]},
            "reviewRequests": {
                "nodes": [
                    {"requestedReviewer": {"login": "alice"}},
                    {"requestedReviewer": {"slug": "core-team"}},
                ]
            },
            "labels": {"nodes": [{"name": "enhancement", "color": "a2eeef"}]},
            "milestone": {"number": 1, "title": "M1"},
            "reviews": {
                "nodes": [
                    {
                        "id": "PRR_1",
                        "author": {"login": "alice"},
                        "state": "APPROVED",
                        "body": "LGTM",
                        "submittedAt": "2026-12-02T01:00:00Z",
                        "url": "https://github.com/acme/tasks/pull/20#pullrequestreview-1",
                    }
                ]
            },
            "reactionGroups": [],
            "projectItems": {"nodes": []},
        }
    )
    assert pull["schema_version"] == SCHEMA_VERSION
    assert pull["draft"] is True
    assert pull["head_ref"] == "feat/export"
    assert pull["base_ref"] == "main"
    assert pull["requested_reviewers"] == [{"login": "alice"}, {"team": "core-team"}]
    assert pull["reviews"][0]["state"] == "APPROVED"

    ms = _graphql_milestone_to_rest(
        {
            "number": 1,
            "title": "M1",
            "description": "",
            "state": "OPEN",
            "createdAt": "2026-12-01T00:00:00Z",
            "updatedAt": "2026-12-01T00:00:00Z",
            "closedAt": None,
            "dueOn": None,
            "openIssueCount": 2,
            "closedIssueCount": 1,
        }
    )
    assert ms["schema_version"] == SCHEMA_VERSION

    parsed = parse_args(
        [
            "--app-id",
            "1",
            "--private-key",
            "k.pem",
            "--projects",
            "--discussions",
            "--attachments",
        ]
    )
    assert parsed.include_projects is True
    assert parsed.include_discussions is True
    assert parsed.include_attachments is True


# ---------------------------------------------------------------------------
# Permission deep links & graceful degradation (soft migration)
# ---------------------------------------------------------------------------


def test_permission_guidance_distinguishes_app_vs_installation_and_builds_links(
    tmp_path,
):
    from github_backup.permissions import (
        build_app_permissions_url,
        build_installation_url,
        format_missing_permission_guidance,
    )

    personal_app = {
        "slug": "gh-backup-schlomo",
        "owner": {"type": "User", "login": "schlomo"},
        "permissions": {"contents": "read", "issues": "read"},
    }
    org_app = {
        "slug": "tektit-backup",
        "owner": {"type": "Organization", "login": "tektit"},
        "permissions": {
            "contents": "read",
            "organization_projects": "read",
            "discussions": "read",
        },
    }
    assert (
        build_app_permissions_url(personal_app)
        == "https://github.com/settings/apps/gh-backup-schlomo/permissions"
    )
    assert (
        build_app_permissions_url(org_app)
        == "https://github.com/organizations/tektit/settings/apps/tektit-backup/permissions"
    )

    installation = {
        "installation_id": 99,
        "account_type": "Organization",
        "account_login": "acme",
        "html_url": "https://github.com/organizations/acme/settings/installations/99",
        "permissions": {"contents": "read", "issues": "read"},
    }
    assert (
        build_installation_url(installation)
        == "https://github.com/organizations/acme/settings/installations/99"
    )

    # Case 1: App itself does not request organization_projects yet
    g1 = format_missing_permission_guidance(
        "organization_projects", installation, app_info=personal_app
    )
    assert g1["state"] == "app_missing_permission"
    assert g1["app_permissions_url"] == (
        "https://github.com/settings/apps/gh-backup-schlomo/permissions"
    )
    assert g1["installation_url"] == (
        "https://github.com/organizations/acme/settings/installations/99"
    )
    assert "Step 1" in g1["message"] and "Step 2" in g1["message"]

    # Case 2: App already requests it, only installation approval is pending
    g2 = format_missing_permission_guidance(
        "organization_projects", installation, app_info=org_app
    )
    assert g2["state"] == "installation_pending_approval"
    assert "has not approved" in g2["message"]
    assert g2["installation_url"] in g2["message"]


def test_soft_migration_degrades_gracefully_under_all_and_fails_when_strict(tmp_path):
    installation = {
        "installation_id": 42,
        "account_type": "Organization",
        "account_login": "acme",
        "html_url": "https://github.com/organizations/acme/settings/installations/42",
        "permissions": {"contents": "read", "issues": "read"},
    }
    app_info = {
        "slug": "gh-backup-schlomo",
        "owner": {"type": "User", "login": "schlomo"},
        "permissions": {"contents": "read", "organization_projects": "read"},
    }

    # --all without explicit --projects or --strict-permissions: soft degradation
    soft_args = _make_args(
        include_everything=True,
        include_projects=False,
        include_discussions=False,
        strict_permissions=False,
    )
    res = backup_org_projects(
        soft_args,
        tmp_path,
        installation,
        graphql_fn=lambda q, v, iid: pytest.fail("should skip without querying"),
        app_info=app_info,
    )
    assert res["total"] == 0
    assert res["skipped"] == 0
    assert len(res["permission_warnings"]) == 1
    assert (
        res["permission_warnings"][0]["installation_url"]
        == "https://github.com/organizations/acme/settings/installations/42"
    )

    # --all with --strict-permissions: fails loudly with deep link
    strict_args = _make_args(
        include_everything=True,
        include_projects=False,
        strict_permissions=True,
    )
    with pytest.raises(PermissionError, match="settings/installations/42"):
        backup_org_projects(
            strict_args,
            tmp_path,
            installation,
            graphql_fn=lambda q, v, iid: pytest.fail("should fail before querying"),
            app_info=app_info,
        )

    # Discussions under --all without explicit --discussions: soft degradation
    repo = {
        "owner": {"login": "acme"},
        "name": "tasks",
        "has_discussions": True,
        "_installation_id": 42,
        "_account_type": "Organization",
        "_account_login": "acme",
        "_installation_html_url": (
            "https://github.com/organizations/acme/settings/installations/42"
        ),
        "_installation_permissions": {"contents": "read"},
        "_app_info": app_info,
    }
    disc_res = backup_discussions(
        soft_args,
        tmp_path,
        repo,
        graphql_fn=lambda q, v, iid: pytest.fail("should skip without querying"),
    )
    assert disc_res["total"] == 0
    assert len(disc_res["permission_warnings"]) == 1
    assert disc_res["permission_warnings"][0]["permission"] == "discussions"


# ---------------------------------------------------------------------------
# D13 External-defect isolation: broken attachments recovery
# ---------------------------------------------------------------------------


def test_broken_attachments_warn_and_record_while_transient_errors_fail(tmp_path):
    from github_backup.attachments import AttachmentHTTPError

    url_ok = "https://github.com/user-attachments/assets/good-1"
    url_404 = "https://github.com/user-attachments/assets/gone-404"
    url_403 = "https://github.com/user-attachments/assets/private-403"
    url_500 = "https://github.com/user-attachments/assets/server-500"

    attempts = []

    def mixed_download(url, dest_path):
        attempts.append(url)
        if url == url_404:
            raise AttachmentHTTPError(url, 404, "Not Found")
        if url == url_403:
            raise AttachmentHTTPError(url, 403, "Forbidden")
        Path(dest_path).write_bytes(b"ok-bytes")

    # 404 and 403 must NOT abort downloading url_ok, and must record in index["missing"]
    res1 = backup_attachments(
        _make_args(), tmp_path, [url_404, url_ok, url_403], mixed_download
    )
    assert res1["downloaded"] == 1
    assert res1["skipped"] == 0
    assert len(res1["attachment_warnings"]) == 2
    assert {w["status_code"] for w in res1["attachment_warnings"]} == {403, 404}

    index = json.loads(
        (tmp_path / "attachments" / "index.json").read_text(encoding="utf-8")
    )
    assert url_ok in index["files"]
    assert index["missing"][url_404]["status_code"] == 404
    assert index["missing"][url_403]["status_code"] == 403

    # Repeat run: url_ok skipped, permanent 404 skipped, 403 retried (and self-heals if granted)
    attempts.clear()

    def healed_download(url, dest_path):
        attempts.append(url)
        Path(dest_path).write_bytes(b"healed")

    res2 = backup_attachments(
        _make_args(), tmp_path, [url_404, url_ok, url_403], healed_download
    )
    assert attempts == [url_403]
    assert res2["downloaded"] == 1
    assert res2["skipped"] == 2
    index2 = json.loads(
        (tmp_path / "attachments" / "index.json").read_text(encoding="utf-8")
    )
    assert url_403 in index2["files"]
    assert url_403 not in index2["missing"]
    assert url_404 in index2["missing"]

    # Transient 5xx error must STILL fail loudly
    def server_error(url, dest_path):
        raise AttachmentHTTPError(url, 500, "Internal Server Error")

    with pytest.raises(AttachmentHTTPError, match="500"):
        backup_attachments(_make_args(), tmp_path, [url_500], server_error)
