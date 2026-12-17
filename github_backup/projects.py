"""Organization-level GitHub Projects v2 backup."""

import logging
from pathlib import Path
from typing import Any, Callable

from github_backup.export_format import (
    SCHEMA_VERSION,
    atomic_write_json,
    is_schema_current,
    normalize_timestamp,
    normalize_user,
)
from github_backup.permissions import (
    format_missing_permission_guidance,
    has_permission,
    should_fail_on_missing_permission,
)

logger = logging.getLogger(__name__)

REQUIRED_ORG_PROJECTS_PERMISSION = "organization_projects"

_LIST_ORG_PROJECTS_QUERY = """
query OrgProjects($login: String!, $after: String) {
  organization(login: $login) {
    projectsV2(first: 50, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id
        number
        title
        shortDescription
        readme
        public
        closed
        createdAt
        updatedAt
        url
      }
    }
  }
}
"""

_PROJECT_DETAILS_QUERY = """
query OrgProjectDetails(
  $login: String!
  $number: Int!
  $fieldsAfter: String
  $viewsAfter: String
  $updatesAfter: String
) {
  organization(login: $login) {
    projectV2(number: $number) {
      fields(first: 100, after: $fieldsAfter) {
        pageInfo { hasNextPage endCursor }
        nodes {
          __typename
          ... on ProjectV2Field {
            id
            name
            dataType
          }
          ... on ProjectV2SingleSelectField {
            id
            name
            dataType
            options {
              id
              name
              color
              description
            }
          }
          ... on ProjectV2IterationField {
            id
            name
            dataType
            configuration {
              iterations {
                id
                title
                startDate
                duration
              }
              completedIterations {
                id
                title
                startDate
                duration
              }
            }
          }
        }
      }
      views(first: 50, after: $viewsAfter) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          number
          name
          layout
          filter
          fields(first: 50) {
            nodes {
              ... on ProjectV2FieldCommon { id name }
            }
          }
          groupByFields(first: 20) {
            nodes {
              ... on ProjectV2FieldCommon { id name }
            }
          }
          sortByFields(first: 20) {
            nodes {
              direction
              field {
                ... on ProjectV2FieldCommon { id name }
              }
            }
          }
          verticalGroupByFields(first: 20) {
            nodes {
              ... on ProjectV2FieldCommon { id name }
            }
          }
        }
      }
      statusUpdates(first: 50, after: $updatesAfter) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          body
          status
          startDate
          targetDate
          createdAt
          updatedAt
          creator { login }
        }
      }
    }
  }
}
"""

_PROJECT_ITEMS_QUERY = """
query OrgProjectItems($login: String!, $number: Int!, $itemsAfter: String) {
  organization(login: $login) {
    projectV2(number: $number) {
      items(first: 100, after: $itemsAfter) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          type
          isArchived
          createdAt
          updatedAt
          content {
            __typename
            ... on Issue {
              id
              number
              title
              state
              url
              repository { name owner { login } }
            }
            ... on PullRequest {
              id
              number
              title
              state
              url
              repository { name owner { login } }
            }
            ... on DraftIssue {
              id
              title
              body
              createdAt
              updatedAt
              creator { login }
              assignees(first: 50) { nodes { login } }
            }
          }
          fieldValues(first: 50) {
            nodes {
              __typename
              ... on ProjectV2ItemFieldTextValue {
                text
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldNumberValue {
                number
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldDateValue {
                date
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldSingleSelectValue {
                name
                optionId
                color
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldIterationValue {
                title
                iterationId
                startDate
                duration
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldUserValue {
                users(first: 20) { nodes { login } }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldLabelValue {
                labels(first: 50) { nodes { name color } }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldMilestoneValue {
                milestone { number title }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldRepositoryValue {
                repository { name owner { login } }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldPullRequestValue {
                pullRequests(first: 20) {
                  nodes { number repository { name owner { login } } }
                }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
              ... on ProjectV2ItemFieldReviewerValue {
                reviewers(first: 20) {
                  nodes {
                    ... on User { login }
                    ... on Team { slug }
                  }
                }
                field { ... on ProjectV2FieldCommon { id name dataType } }
              }
            }
          }
        }
      }
    }
  }
}
"""


def check_org_projects_permission(
    installation: dict[str, Any],
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> None:
    """Fail loudly if an Organization installation lacks ``organization_projects``."""
    if installation.get("account_type") != "Organization":
        return
    if not has_permission(
        installation.get("permissions"), REQUIRED_ORG_PROJECTS_PERMISSION
    ):
        guidance = format_missing_permission_guidance(
            REQUIRED_ORG_PROJECTS_PERMISSION,
            installation,
            app_info=app_info,
            github_host=github_host,
        )
        raise PermissionError(guidance["message"])


def normalize_field_definition(node: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ProjectV2FieldCommon node into a consistent dictionary."""
    result: dict[str, Any] = {
        "id": node.get("id"),
        "name": node.get("name"),
        "data_type": node.get("dataType"),
    }
    if "options" in node:
        result["options"] = [
            {
                "id": opt.get("id"),
                "name": opt.get("name"),
                "color": opt.get("color"),
                "description": opt.get("description"),
            }
            for opt in (node.get("options") or [])
        ]
    config = node.get("configuration")
    if config:
        result["iterations"] = [
            {
                "id": it.get("id"),
                "title": it.get("title"),
                "start_date": it.get("startDate"),
                "duration": it.get("duration"),
            }
            for it in (config.get("iterations") or [])
        ]
        result["completed_iterations"] = [
            {
                "id": it.get("id"),
                "title": it.get("title"),
                "start_date": it.get("startDate"),
                "duration": it.get("duration"),
            }
            for it in (config.get("completedIterations") or [])
        ]
    return result


def normalize_field_value(node: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a ProjectV2ItemFieldValue union member."""
    if not node:
        return None
    field = node.get("field") or {}
    typename = node.get("__typename") or ""
    if not field and not typename:
        return None

    value: Any = None
    if typename == "ProjectV2ItemFieldTextValue":
        value = node.get("text")
    elif typename == "ProjectV2ItemFieldNumberValue":
        value = node.get("number")
    elif typename == "ProjectV2ItemFieldDateValue":
        value = node.get("date")
    elif typename == "ProjectV2ItemFieldSingleSelectValue":
        value = {
            "option_id": node.get("optionId"),
            "name": node.get("name"),
            "color": node.get("color"),
        }
    elif typename == "ProjectV2ItemFieldIterationValue":
        value = {
            "iteration_id": node.get("iterationId"),
            "title": node.get("title"),
            "start_date": node.get("startDate"),
            "duration": node.get("duration"),
        }
    elif typename == "ProjectV2ItemFieldUserValue":
        value = [
            {"login": u["login"]}
            for u in (node.get("users") or {}).get("nodes", [])
            if u and u.get("login")
        ]
    elif typename == "ProjectV2ItemFieldLabelValue":
        value = [
            {"name": lb.get("name"), "color": lb.get("color")}
            for lb in (node.get("labels") or {}).get("nodes", [])
            if lb
        ]
    elif typename == "ProjectV2ItemFieldMilestoneValue":
        ms = node.get("milestone")
        value = {"number": ms.get("number"), "title": ms.get("title")} if ms else None
    elif typename == "ProjectV2ItemFieldRepositoryValue":
        repo = node.get("repository") or {}
        owner = (repo.get("owner") or {}).get("login")
        value = {"owner": owner, "repo": repo.get("name")} if repo else None
    elif typename == "ProjectV2ItemFieldPullRequestValue":
        value = [
            {
                "owner": ((pr.get("repository") or {}).get("owner") or {}).get("login"),
                "repo": (pr.get("repository") or {}).get("name"),
                "number": pr.get("number"),
            }
            for pr in (node.get("pullRequests") or {}).get("nodes", [])
            if pr
        ]
    elif typename == "ProjectV2ItemFieldReviewerValue":
        reviewers = []
        for rev in (node.get("reviewers") or {}).get("nodes", []):
            if not rev:
                continue
            if rev.get("login"):
                reviewers.append({"login": rev["login"]})
            elif rev.get("slug"):
                reviewers.append({"team": rev["slug"]})
        value = reviewers
    else:
        return None

    return {
        "field_id": field.get("id"),
        "field_name": field.get("name"),
        "data_type": field.get("dataType"),
        "value": value,
    }


def normalize_project_view(node: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ProjectV2View node."""
    visible = [
        {"id": f.get("id"), "name": f.get("name")}
        for f in (node.get("fields") or {}).get("nodes", [])
        if f
    ]
    group_by = [
        {"id": f.get("id"), "name": f.get("name")}
        for f in (node.get("groupByFields") or {}).get("nodes", [])
        if f
    ]
    vertical_group_by = [
        {"id": f.get("id"), "name": f.get("name")}
        for f in (node.get("verticalGroupByFields") or {}).get("nodes", [])
        if f
    ]
    sort_by = []
    for entry in (node.get("sortByFields") or {}).get("nodes", []):
        if not entry:
            continue
        f = entry.get("field") or {}
        sort_by.append(
            {
                "direction": entry.get("direction"),
                "field_id": f.get("id"),
                "field_name": f.get("name"),
            }
        )
    return {
        "id": node.get("id"),
        "number": node.get("number"),
        "name": node.get("name"),
        "layout": node.get("layout"),
        "filter": node.get("filter"),
        "visible_fields": visible,
        "group_by_fields": group_by,
        "vertical_group_by_fields": vertical_group_by,
        "sort_by_fields": sort_by,
    }


def normalize_status_update(node: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ProjectV2StatusUpdate node."""
    return {
        "id": node.get("id"),
        "body": node.get("body"),
        "status": node.get("status"),
        "start_date": node.get("startDate"),
        "target_date": node.get("targetDate"),
        "creator": normalize_user(node.get("creator")),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
    }


def normalize_project_item(node: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ProjectV2Item (Issue, PullRequest, or DraftIssue)."""
    content = node.get("content") or {}
    typename = content.get("__typename")
    normalized_content: dict[str, Any] | None = None

    if typename in ("Issue", "PullRequest"):
        repo = content.get("repository") or {}
        normalized_content = {
            "type": typename.upper(),
            "id": content.get("id"),
            "owner": (repo.get("owner") or {}).get("login"),
            "repo": repo.get("name"),
            "number": content.get("number"),
            "title": content.get("title"),
            "state": (content.get("state") or "").lower(),
            "url": content.get("url"),
        }
    elif typename == "DraftIssue":
        normalized_content = {
            "type": "DRAFT_ISSUE",
            "id": content.get("id"),
            "title": content.get("title"),
            "body": content.get("body"),
            "creator": normalize_user(content.get("creator")),
            "assignees": [
                {"login": a["login"]}
                for a in (content.get("assignees") or {}).get("nodes", [])
                if a and a.get("login")
            ],
            "created_at": normalize_timestamp(content.get("createdAt")),
            "updated_at": normalize_timestamp(content.get("updatedAt")),
        }

    field_values = []
    for fv in (node.get("fieldValues") or {}).get("nodes", []):
        normalized_fv = normalize_field_value(fv)
        if normalized_fv is not None:
            field_values.append(normalized_fv)

    return {
        "id": node.get("id"),
        "type": node.get("type"),
        "is_archived": node.get("isArchived", False),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
        "content": normalized_content,
        "field_values": field_values,
    }


def _fetch_project_details(
    login: str,
    project_number: int,
    installation_id: int,
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Fetch paginated fields, views, and status updates for one org project."""
    fields: list[dict[str, Any]] = []
    views: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    cursors: dict[str, str | None] = {"fields": None, "views": None, "updates": None}
    done = {"fields": False, "views": False, "updates": False}

    while not all(done.values()):
        payload = graphql_fn(
            _PROJECT_DETAILS_QUERY,
            {
                "login": login,
                "number": project_number,
                "fieldsAfter": cursors["fields"],
                "viewsAfter": cursors["views"],
                "updatesAfter": cursors["updates"],
            },
            installation_id,
        )
        proj = ((payload.get("data") or {}).get("organization") or {}).get("projectV2")
        if proj is None:
            raise RuntimeError(
                f"GraphQL could not access organization project {login}#{project_number}"
            )

        if not done["fields"]:
            conn = proj.get("fields") or {}
            fields.extend(
                normalize_field_definition(n) for n in conn.get("nodes", []) if n
            )
            page_info = conn.get("pageInfo") or {}
            if page_info.get("hasNextPage"):
                cursors["fields"] = page_info.get("endCursor")
            else:
                done["fields"] = True

        if not done["views"]:
            conn = proj.get("views") or {}
            views.extend(normalize_project_view(n) for n in conn.get("nodes", []) if n)
            page_info = conn.get("pageInfo") or {}
            if page_info.get("hasNextPage"):
                cursors["views"] = page_info.get("endCursor")
            else:
                done["views"] = True

        if not done["updates"]:
            conn = proj.get("statusUpdates") or {}
            updates.extend(
                normalize_status_update(n) for n in conn.get("nodes", []) if n
            )
            page_info = conn.get("pageInfo") or {}
            if page_info.get("hasNextPage"):
                cursors["updates"] = page_info.get("endCursor")
            else:
                done["updates"] = True

    return fields, views, updates


def _fetch_project_items(
    login: str,
    project_number: int,
    installation_id: int,
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Fetch all paginated items and field values for one org project."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None

    while True:
        payload = graphql_fn(
            _PROJECT_ITEMS_QUERY,
            {"login": login, "number": project_number, "itemsAfter": cursor},
            installation_id,
        )
        proj = ((payload.get("data") or {}).get("organization") or {}).get("projectV2")
        if proj is None:
            raise RuntimeError(
                f"GraphQL could not access items for project {login}#{project_number}"
            )
        conn = proj.get("items") or {}
        items.extend(normalize_project_item(n) for n in conn.get("nodes", []) if n)
        page_info = conn.get("pageInfo") or {}
        if page_info.get("hasNextPage"):
            cursor = page_info.get("endCursor")
        else:
            break

    return items


def backup_org_projects(
    args: Any,
    output_directory: str | Path,
    installation: dict[str, Any],
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> dict[str, Any]:
    """Back up all Projects v2 for an Organization installation.

    Writes ``{output_directory}/{owner}/projects/{number}.json`` atomically and
    skips unchanged projects when ``updated_at`` and ``schema_version`` match.
    """
    account_type = installation.get("account_type")
    login = installation.get("account_login", "unknown")
    installation_id = installation.get("installation_id")

    if account_type != "Organization":
        logger.info(
            f"Skipping Projects v2 for {account_type} '{login}': "
            "GitHub App installation tokens can only read organization-owned Projects v2."
        )
        return {"total": 0, "skipped": 0}

    resolved_app_info = app_info or installation.get("app_info")
    if not has_permission(
        installation.get("permissions"), REQUIRED_ORG_PROJECTS_PERMISSION
    ):
        guidance = format_missing_permission_guidance(
            REQUIRED_ORG_PROJECTS_PERMISSION,
            installation,
            app_info=resolved_app_info,
            github_host=github_host,
        )
        if should_fail_on_missing_permission(
            args, getattr(args, "include_projects", False)
        ):
            raise PermissionError(guidance["message"])
        logger.warning(
            f"Skipping Projects v2 for organization '{login}': {guidance['message']}"
        )
        return {"total": 0, "skipped": 0, "permission_warnings": [guidance]}

    projects_list: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        payload = graphql_fn(
            _LIST_ORG_PROJECTS_QUERY,
            {"login": login, "after": cursor},
            installation_id,
        )
        org_data = (payload.get("data") or {}).get("organization")
        if org_data is None:
            raise RuntimeError(
                f"GraphQL could not access organization '{login}' for Projects v2 backup."
            )
        conn = org_data.get("projectsV2")
        if conn is None:
            raise PermissionError(
                f"Could not list Projects v2 for organization '{login}'. "
                f"Ensure GitHub App permission '{REQUIRED_ORG_PROJECTS_PERMISSION}: read' "
                "is granted."
            )
        projects_list.extend(n for n in conn.get("nodes", []) if n)
        page_info = conn.get("pageInfo") or {}
        if page_info.get("hasNextPage"):
            cursor = page_info.get("endCursor")
        else:
            break

    projects_dir = Path(output_directory) / login / "projects"
    skipped = 0

    for node in projects_list:
        number = node["number"]
        updated_at = normalize_timestamp(node.get("updatedAt"))
        project_file = projects_dir / f"{number}.json"

        if is_schema_current(
            project_file, updated_at, force_full=getattr(args, "force_full", False)
        ):
            logger.debug(f"Skipping unchanged project {login}#{number}")
            skipped += 1
            continue

        fields, views, status_updates = _fetch_project_details(
            login, number, installation_id, graphql_fn
        )
        items = _fetch_project_items(login, number, installation_id, graphql_fn)

        project_doc = {
            "schema_version": SCHEMA_VERSION,
            "id": node.get("id"),
            "number": number,
            "owner": login,
            "title": node.get("title"),
            "short_description": node.get("shortDescription"),
            "readme": node.get("readme"),
            "public": node.get("public", False),
            "closed": node.get("closed", False),
            "created_at": normalize_timestamp(node.get("createdAt")),
            "updated_at": updated_at,
            "url": node.get("url"),
            "fields": fields,
            "views": views,
            "status_updates": status_updates,
            "items": items,
        }
        atomic_write_json(project_file, project_doc)

    logger.info(
        f"Backed up {len(projects_list)} project(s) for organization '{login}' "
        f"({skipped} skipped unchanged)"
    )
    return {"total": len(projects_list), "skipped": skipped}
