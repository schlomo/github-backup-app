"""Repository Discussions backup via GraphQL (D12, D16)."""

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
from github_backup.gaps import GapRecord
from github_backup.permissions import (
    format_missing_permission_guidance,
    has_permission,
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
        labels(first: 50) {
          pageInfo { hasNextPage }
          nodes { name color }
        }
        reactionGroups {
          content
          reactors { totalCount }
        }
        answer { id }
        answerChosenAt
        answerChosenBy { login }
        comments(last: 1) {
          totalCount
          nodes {
            updatedAt
            replies(last: 1) {
              nodes { updatedAt }
            }
          }
        }
      }
    }
  }
}
"""

_DISCUSSION_COMMENTS_QUERY = """
query DiscussionComments($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    discussion(number: $number) {
      comments(first: 50, after: $after) {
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
          replies(first: 50) {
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

_DISCUSSION_REPLIES_QUERY = """
query DiscussionCommentReplies($commentId: ID!, $after: String) {
  node(id: $commentId) {
    ... on DiscussionComment {
      replies(first: 50, after: $after) {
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


def _effective_updated_at(node: dict[str, Any]) -> str | None:
    """Compute latest timestamp across discussion, latest comment, and latest reply."""
    candidates: list[str] = []
    ts = normalize_timestamp(node.get("updatedAt"))
    if ts:
        candidates.append(ts)
    for comment in (node.get("comments") or {}).get("nodes", []):
        if not comment:
            continue
        c_ts = normalize_timestamp(comment.get("updatedAt"))
        if c_ts:
            candidates.append(c_ts)
        for reply in (comment.get("replies") or {}).get("nodes", []):
            if not reply:
                continue
            r_ts = normalize_timestamp(reply.get("updatedAt"))
            if r_ts:
                candidates.append(r_ts)
    return max(candidates) if candidates else None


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


def _fetch_remaining_replies(
    comment_id: str,
    cursor: str,
    installation_id: int,
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
) -> list[dict[str, Any]]:
    extra: list[dict[str, Any]] = []
    next_cursor: str | None = cursor
    while next_cursor:
        payload = graphql_fn(
            _DISCUSSION_REPLIES_QUERY,
            {"commentId": comment_id, "after": next_cursor},
            installation_id,
        )
        comment_node = (payload.get("data") or {}).get("node") or {}
        conn = comment_node.get("replies") or {}
        extra.extend(_normalize_reply(r) for r in conn.get("nodes", []) if r)
        page_info = conn.get("pageInfo") or {}
        next_cursor = (
            page_info.get("endCursor") if page_info.get("hasNextPage") else None
        )
    return extra


def _normalize_comment(
    node: dict[str, Any],
    installation_id: int,
    graphql_fn: Callable[[str, dict[str, Any], int], dict[str, Any]],
) -> dict[str, Any]:
    replies_conn = node.get("replies") or {}
    replies = [_normalize_reply(r) for r in replies_conn.get("nodes", []) if r]
    page_info = replies_conn.get("pageInfo") or {}
    if page_info.get("hasNextPage") and page_info.get("endCursor") and node.get("id"):
        replies.extend(
            _fetch_remaining_replies(
                node["id"], page_info["endCursor"], installation_id, graphql_fn
            )
        )
    return {
        "id": node.get("id"),
        "body": node.get("body"),
        "url": node.get("url"),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": normalize_timestamp(node.get("updatedAt")),
        "is_answer": node.get("isAnswer", False),
        "author": normalize_user(node.get("author")),
        "reactions": normalize_reactions(node.get("reactionGroups")),
        "replies": replies,
    }


def _normalize_discussion(
    node: dict[str, Any],
    comments: list[dict[str, Any]],
    effective_updated_at: str | None,
) -> dict[str, Any]:
    labels_conn = node.get("labels") or {}
    if (labels_conn.get("pageInfo") or {}).get("hasNextPage"):
        raise RuntimeError(
            f"GraphQL connection truncated (discussion#{node.get('number')}.labels)"
        )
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
        "fetched_parts": ["comments", "core"],
        "id": node.get("id"),
        "number": node["number"],
        "title": node.get("title"),
        "body": node.get("body"),
        "url": node.get("url"),
        "created_at": normalize_timestamp(node.get("createdAt")),
        "updated_at": (
            effective_updated_at or normalize_timestamp(node.get("updatedAt"))
        ),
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
            for lb in labels_conn.get("nodes", [])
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
) -> list[dict[str, Any]] | None:
    """Return all comments (with paginated replies), or ``None`` if the discussion was deleted."""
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
            return None
        conn = disc.get("comments") or {}
        comments.extend(
            _normalize_comment(n, installation_id, graphql_fn)
            for n in conn.get("nodes", [])
            if n
        )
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
    gap_record: GapRecord,
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> dict[str, int]:
    """Back up repository Discussions into ``{repo_cwd}/discussions/{number}.json``."""
    if repository.get("has_discussions") is False:
        gap_record.remove("permission", REQUIRED_DISCUSSIONS_PERMISSION)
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
        owner = (repository.get("owner") or {}).get("login", "unknown")
        name = repository.get("name", "unknown")
        logger.warning(
            f"Skipping discussions for '{owner}/{name}': {guidance['message']}"
        )
        gap_record.upsert(
            "permission",
            REQUIRED_DISCUSSIONS_PERMISSION,
            gap_class="open",
            reason="not_approved",
            detail=guidance["message"],
            links={
                "app_permissions_url": guidance.get("app_permissions_url"),
                "installation_url": guidance.get("installation_url"),
            },
        )
        gap_record.save()
        return {"total": 0, "skipped": 0}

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

    gap_record.remove("permission", REQUIRED_DISCUSSIONS_PERMISSION)

    if not discussions:
        return {"total": 0, "skipped": 0}

    discussions_dir = Path(repo_cwd) / "discussions"
    skipped = 0
    for node in discussions:
        number = node["number"]
        effective_ts = _effective_updated_at(node)
        disc_file = discussions_dir / f"{number}.json"

        if is_schema_current(
            disc_file,
            effective_ts,
            required_parts=("core", "comments"),
            force_full=getattr(args, "force_full", False),
        ):
            logger.debug(f"Skipping unchanged discussion #{number}")
            skipped += 1
            continue

        comments = _fetch_discussion_comments(
            owner, name, number, installation_id, graphql_fn
        )
        if comments is None:
            logger.info(
                f"Discussion {owner}/{name}#{number} was deleted before fetch; skipping."
            )
            continue
        atomic_write_json(
            disc_file, _normalize_discussion(node, comments, effective_ts)
        )

    if skipped:
        logger.info(f"Skipped {skipped} unchanged discussions")
    return {"total": len(discussions), "skipped": skipped}
