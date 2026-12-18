# Full Export Format (`schema_version: 2`)

## 1. What this covers

How `github-backup-app` structures, versions, and cross-references non-git
GitHub data (organization Projects v2, issues, pull requests, discussions,
milestones, labels, releases, and user-attachments) so that the incremental
backup directory is itself a complete, self-describing export ready for an AI
agent or script to import into another tool or restore into GitHub (D12).

## 2. The decision

Every backup directory carries `export-format.json` at its root alongside
`status.json`, and every versioned entity JSON carries `"schema_version": 2`:

- **Organization Projects v2** live at `{owner}/projects/{project_number}.json`
  and include project metadata, all field definitions (including single-select
  options and iteration schedules), views (layout, filter, visible/group/sort
  fields), status updates, and paginated items (`ISSUE`, `PULL_REQUEST`,
  `DRAFT_ISSUE`) with typed, resolved `field_values`.
- **Issues** (`{owner}/repositories/{repo}/issues/{number}.json`) include
  GraphQL global `id`, `assignees`, `state_reason`, `issue_type`, `parent`,
  `sub_issues`, `locked`, `active_lock_reason`, `reactions`, `project_items`
  (when `--projects` or `--all` is active), plus full `comment_data` and
  `event_data`.
- **Pull requests** (`{owner}/repositories/{repo}/pulls/{number}.json`) include
  GraphQL global `id`, `draft`, `head_ref`, `base_ref`, `assignees`,
  `requested_reviewers`, `labels`, `milestone`, `reviews`, `reactions`,
  `project_items` (when `--projects` or `--all` is active), plus
  `comment_regular_data`, `comment_data`, and `commit_data`.
- **Discussions** (`{owner}/repositories/{repo}/discussions/{number}.json`)
  include category metadata, labels, reactions, accepted answer metadata,
  comments, and nested replies.
- **User-attachments** (`{owner}/repositories/{repo}/attachments/`) mirror
  GitHub attachment URLs referenced in issue, PR, and discussion bodies and
  comments. Markdown bodies keep original URLs verbatim; `attachments/index.json`
  maps each downloaded URL under `"files"` (`{filename, sha256, size_bytes, downloaded_at}`)
  and records dead (`404`/`410`) or inaccessible (`403`) URLs under `"missing"`
  (`{status_code, error, checked_at}`) plus `summary.attachment_warnings` in
  `status.json`, without aborting other downloads or wedging the repo (D13).
  Permanent `404`/`410` URLs are skipped on repeat runs unless `--force-full`
  is set; `403` URLs are retried and self-heal if access is granted later;
  `5xx`/network/disk errors persist partial progress and still fail loudly.
- **Incremental upgrade at scale:** `is_schema_current()` skips an item only
  when both `stored["schema_version"] >= 2` and `stored["updated_at"] >= api_updated_at`.
  Existing v1 backups (without `schema_version`) refresh each item once
  automatically, then resume fast incremental skips.
- **Guided permission upgrades & soft migration:** `GET /app` and
  `GET /app/installations` are compared to detect whether the GitHub App itself
  lacks a permission (`organization_projects: read` or `discussions: read`) or
  whether an installation has not yet approved it, printing clickable deep
  links for each step (and in `--dry-run`). Explicit flags (`--projects`,
  `--discussions`) or `--strict-permissions` fail loudly with `PermissionError`
  (`status: "partial"`, exit code `2`); `--all` alone skips only the unapproved
  scope, emits a loud warning, and records `permission_warnings` in
  `status.json` so existing nightly backups keep running during rollout.

## 3. Why

- **One lossless source of truth:** making the incremental backup itself the
  export avoids duplicating gigabytes of data into a second format on every
  nightly NAS run.
- **Consistent cross-references:** using `{owner, repo, number}` alongside
  GraphQL `id` (`node_id`) lets any downstream importer reconstruct parent/child
  sub-issues, board memberships, and custom field values deterministically.
- **Immutability of markdown bodies:** keeping original attachment URLs in
  markdown and indexing local copies in `attachments/index.json` avoids fragile
  in-place markdown rewriting and lets each target importer rewrite URLs for its
  own storage backend.

## 4. What this doesn't cover / explicitly rejected alternatives

- **GitHub's native Organization Migration API (rejected):** does not export
  Projects v2 boards/views/custom fields, requires `org:admin` rather than
  read-only GitHub App permissions, and generates a full non-incremental archive
  every run.
- **Separate nightly converter to SQLite or Markdown+YAML (deferred):** adds
  duplicate storage and I/O on every run; can be built later as an optional
  downstream consumer reading `export-format.json`.
- **Personal user-owned Projects v2 (GitHub API limit):** GitHub App
  installation tokens can read organization Projects v2 via
  `organization_projects: read`, but cannot read user-owned Projects v2. User
  installations log this clearly and skip org project queries.
- **Automated restore CLI (Milestone 2 / deferred):** Milestone 1 guarantees
  completeness and self-consistency of the export; importers/restorers are
  separate consumers (subject to GitHub's API limits on preserving original
  authors, timestamps, and issue numbers across gaps).

## 5. Open questions

- Tracked in `backlog.md`: whether to add an optional downstream importer/restore
  CLI once the export format has been exercised on real company-wide project
  boards.
