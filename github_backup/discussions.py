"""Repository Discussions backup via GraphQL."""

import logging
from pathlib import Path
from typing import Any, Callable

from github_backup.export_format import (
    SCHEMA_VERSION,
    atomic_write_json,
    is_schema_current,
    normalize_reactions,
    normalize_timestamp,
    normalize_user,
)
from github_backup.permissions import (
    format_missing_permission_guidance,
    has_permission,
    should_fail_on_missing_permission,
)

logger = logging.getLogger(__name__)

REQUIRED_DISCUSSIONS_PERMISSION = "discussions"

_LIST_DISCUSSIONS_QUERY = """
query RepoDiscussions($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    discussions(first: 50, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id
        number
        title
        body
        url
        createdAt
        updatedAt
        closed
        closedAt
        stateReason
        locked
        activeLockReason
        upvoteCount
        author { login }
        category {
          id
          name
          slug
          description
          isAnswerable
        }
        labels(first: 100) {
          nodes { name color }
        }
        reactionGroups {
          content
          reactors { totalCount }
        }
        answer { id }
        answerChosenAt
        answerChosenBy { login }
      }
    }
  }
}
"""

_DISCUSSION_COMMENTS_QUERY = """
query DiscussionComments($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    discussion(number: $number) {
      comments(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          body
          url
          createdAt
          updatedAt
          isAnswer
          author { login }
          reactionGroups {
            content
            reactors { totalCount }
          }
          replies(first: 100) {
            pageInfo { hasNextPage endCursor }
            nodes {
              id
              body
              url
              createdAt
              updatedAt
              author { login }
              reactionGroups {
                content
                reactors { totalCount }
              }
            }
          }
        }
      }
    }
  }
}
"""


def _repo_installation_dict(repository: dict[str, Any]) -> dict[str, Any]:
    return {
        "installation_id": repository.get("_installation_id"),
        "account_type": repository.get("_account_type"),
        "account_login": repository.get("_account_login")
        or (repository.get("owner") or {}).get("login", "unknown"),
        "html_url": repository.get("_installation_html_url"),
        "permissions": repository.get("_installation_permissions"),
    }


def check_discussions_permission(
    repository: dict[str, Any],
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> None:
    """Fail loudly if the installation lacks ``discussions: read`` for a repo with discussions."""
    if not has_permission(
        repository.get("_installation_permissions"), REQUIRED_DISCUSSIONS_PERMISSION
    ):
        guidance = format_missing_permission_guidance(
            REQUIRED_DISCUSSIONS_PERMISSION,
            _repo_installation_dict(repository),
            app_info=app_info or repository.get("_app_info"),
            github_host=github_host,
        )
        raise PermissionError(guidance["message"])


def _normalize_reply(node: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node.get("id"),
        "body": node.get("body"),
        "url": node.get("url"),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
        "author": normalize_user(node.get("author")),
        "reactions": normalize_reactions(node.get("reactionGroups")),
    }


def _normalize_comment(node: dict[str, Any]) -> dict[str, Any]:
    replies_conn = node.get("replies") or {}
    return {
        "id": node.get("id"),
        "body": node.get("body"),
        "url": node.get("url"),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
        "is_answer": node.get("isAnswer", False),
        "author": normalize_user(node.get("author")),
        "reactions": normalize_reactions(node.get("reactionGroups")),
        "replies": [_normalize_reply(r) for r in replies_conn.get("nodes", []) if r],
    }


def _normalize_discussion(
    node: dict[str, Any], comments: list[dict[str, Any]]
) -> dict[str, Any]:
    cat = node.get("category") or {}
    category = (
        {
            "id": cat.get("id"),
            "name": cat.get("name"),
            "slug": cat.get("slug"),
            "description": cat.get("description"),
            "is_answerable": cat.get("isAnswerable", False),
        }
        if cat
        else None
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "id": node.get("id"),
        "number": node["number"],
        "title": node.get("title"),
        "body": node.get("body"),
        "url": node.get("url"),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
        "closed": node.get("closed", False),
        "closed_at": normalize_timestamp(node.get("closedAt")),
        "state_reason": node.get("stateReason"),
        "locked": node.get("locked", False),
        "active_lock_reason": node.get("activeLockReason"),
        "upvote_count": node.get("upvoteCount", 0),
        "author": normalize_user(node.get("author")),
        "category": category,
        "labels": [
            {"name": lb.get("name"), "color": lb.get("color")}
            for lb in (node.get("labels") or {}).get("nodes", [])
            if lb
        ],
        "reactions": normalize_reactions(node.get("reactionGroups")),
        "answer_id": (node.get("answer") or {}).get("id"),
        "answer_chosen_at": normalize_timestamp(node.get("answerChosenAt")),
        "answer_chosen_by": normalize_user(node.get("answerChosenBy")),
        "comments": comments,
    }


def _fetch_discussion_comments(
    owner: str,
    name: str,
    number: int,
    installation_id: int,
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        payload = graphql_fn(
            _DISCUSSION_COMMENTS_QUERY,
            {"owner": owner, "name": name, "number": number, "after": cursor},
            installation_id,
        )
        disc = ((payload.get("data") or {}).get("repository") or {}).get("discussion")
        if disc is None:
            raise RuntimeError(
                f"GraphQL could not access discussion {owner}/{name}#{number}"
            )
        conn = disc.get("comments") or {}
        comments.extend(_normalize_comment(n) for n in conn.get("nodes", []) if n)
        page_info = conn.get("pageInfo") or {}
        if page_info.get("hasNextPage"):
            cursor = page_info.get("endCursor")
        else:
            break
    return comments


def backup_discussions(
    args: Any,
    repo_cwd: str | Path,
    repository: dict[str, Any],
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> dict[str, Any]:
    """Back up repository Discussions into ``{repo_cwd}/discussions/{number}.json``."""
    if repository.get("has_discussions") is False:
        return {"total": 0, "skipped": 0}

    if not has_permission(
        repository.get("_installation_permissions"), REQUIRED_DISCUSSIONS_PERMISSION
    ):
        guidance = format_missing_permission_guidance(
            REQUIRED_DISCUSSIONS_PERMISSION,
            _repo_installation_dict(repository),
            app_info=app_info or repository.get("_app_info"),
            github_host=github_host,
        )
        if should_fail_on_missing_permission(
            args, getattr(args, "include_discussions", False)
        ):
            raise PermissionError(guidance["message"])
        owner = (repository.get("owner") or {}).get("login", "unknown")
        name = repository.get("name", "unknown")
        logger.warning(
            f"Skipping discussions for '{owner}/{name}': {guidance['message']}"
        )
        return {"total": 0, "skipped": 0, "permission_warnings": [guidance]}

    owner = repository["owner"]["login"]
    name = repository["name"]
    installation_id = repository.get("_installation_id")

    discussions: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        payload = graphql_fn(
            _LIST_DISCUSSIONS_QUERY,
            {"owner": owner, "name": name, "after": cursor},
            installation_id,
        )
        repo_data = (payload.get("data") or {}).get("repository")
        if repo_data is None:
            raise RuntimeError(
                f"GraphQL could not access repository {owner}/{name} for discussions"
            )
        conn = repo_data.get("discussions") or {}
        discussions.extend(n for n in conn.get("nodes", []) if n)
        page_info = conn.get("pageInfo") or {}
        if page_info.get("hasNextPage"):
            cursor = page_info.get("endCursor")
        else:
            break

    if not discussions:
        return {"total": 0, "skipped": 0}

    discussions_dir = Path(repo_cwd) / "discussions"
    skipped = 0
    for node in discussions:
        number = node["number"]
        updated_at = normalize_timestamp(node.get("updatedAt"))
        disc_file = discussions_dir / f"{number}.json"

        if is_schema_current(
            disc_file, updated_at, force_full=getattr(args, "force_full", False)
        ):
            logger.debug(f"Skipping unchanged discussion #{number}")
            skipped += 1
            continue

        comments = _fetch_discussion_comments(
            owner, name, number, installation_id, graphql_fn
        )
        atomic_write_json(disc_file, _normalize_discussion(node, comments))

    if skipped:
        logger.info(f"Skipped {skipped} unchanged discussions")
    return {"total": len(discussions), "skipped": skipped}
