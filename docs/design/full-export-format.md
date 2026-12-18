# Full Export Format (`schema_version: 2`)

## 1. What this covers

How `github-backup-app` structures, versions, and cross-references non-git
GitHub data (organization Projects v2, issues, pull requests, discussions,
milestones, labels, hooks, releases, and user-attachments) so that the
incremental backup directory is itself a complete, self-describing export
ready for an AI agent or script to import into another tool or restore into
GitHub (D16). Gap handling, `degraded` status, `last-run.log`, and the
run overview are specified in [gaps-and-status.md](gaps-and-status.md)
(D12, D13).

## 2. The decision

Every backup directory carries `export-format.json` at its root alongside
`status.json` and `last-run.log`, generated from the single source of truth
in `github_backup/export_format.py`, and every versioned entity JSON carries
`"schema_version": 2`:

- **Organization Projects v2** live at `{owner}/projects/{project_number}.json`
  and include project metadata, all field definitions (including single-select
  options and iteration schedules), views (layout, filter, visible/group/sort
  fields), status updates, and paginated items (`ISSUE`, `PULL_REQUEST`,
  `DRAFT_ISSUE`) with typed, resolved `field_values` (preserving unknown
  future GitHub field value types with a `WARNING`). Per-project failures are
  isolated so one broken project does not abort the rest of the org.
- **Issues** (`{owner}/repositories/{repo}/issues/{number}.json`) include
  GraphQL global `id`, `assignees`, `state_reason`, `issue_type`, `parent`,
  `sub_issues`, `locked`, `active_lock_reason`, `reactions`, `project_items`,
  `comment_data`, `event_data`, and `fetched_parts`.
- **Pull requests** (`{owner}/repositories/{repo}/pulls/{number}.json`) include
  GraphQL global `id`, `draft`, `head_ref`, `base_ref`, `assignees`,
  `requested_reviewers` (including `User`, `Team`, `Bot`, `Mannequin`),
  `labels`, `milestone`, `reviews`, `reactions`, `project_items`, optional
  `--pull-details` fields, `comment_regular_data`, `comment_data`,
  `commit_data`, and `fetched_parts`.
- **Discussions** (`{owner}/repositories/{repo}/discussions/{number}.json`)
  include category metadata, labels, reactions, accepted answer metadata,
  paginated comments, paginated nested replies, and `fetched_parts`. Reply
  edits advance the effective update timestamp so unchanged discussion bodies
  still refresh when a reply changes.
- **Per-item `fetched_parts` and `null` for unfetched parts:** any sub-part
  not fetched on a run (for example `project_items` while
  `organization_projects: read` is unapproved, or `comment_data` during a
  narrow `--issues` run) is stored as `null`, never `[]`. Narrow-flag runs
  preserve previously fetched sub-parts on disk; incremental skips via
  `is_schema_current()` require `schema_version >= 2`, `updated_at` current,
  **and** every currently requested part present in `fetched_parts` so newly
  approved permissions backfill unchanged items automatically.
- **User-attachments (D13 own-content rule)** live at
  `{owner}/repositories/{repo}/attachments/`. Only exact GitHub upload URLs
  for the configured GitHub host (`/user-attachments/assets/...`,
  `/user-attachments/files/...`, same-repo `/{owner}/{repo}/assets/...`, and
  legacy `user-images.githubusercontent.com` without auth headers) are
  fetched; traversal (`..`), other hosts, other repositories, and non-upload
  URLs are ignored. Query strings are stripped for canonical deduplication.
  `attachments/index.json` is saved atomically after each file and maps
  downloaded URLs under `"files"` (`{filename, sha256, size_bytes, downloaded_at}`).
  Per-file size is capped by `--max-attachment-mb` (default `50`, `0`
  disables). Missing, refused (`403`), or oversize attachments are recorded
  in `{owner}/repositories/{repo}/gaps.json` per D12 (`404`/`410` becomes a
  permanent gap only with proof that the token can fetch attachments;
  otherwise an open gap). Rate limits (`429` or `403` with
  `x-ratelimit-remaining: 0` or `retry-after`) and `5xx` errors fail loudly.
- **Guided permission upgrades (D12):** `GET /app` and
  `GET /app/installations` detect whether the GitHub App itself lacks a
  permission (`organization_projects: read` or `discussions: read`) or
  whether an installation has not yet approved it, printing clickable deep
  links in `--dry-run`, logs, and the end-of-run overview. Missing
  permissions are always recorded as open gaps in `{owner}/gaps.json` or
  `{owner}/repositories/{repo}/gaps.json`, ending the run `degraded` (exit
  `0`) with no strict-mode split.

## 3. Why

- **One lossless source of truth:** making the incremental backup itself the
  export avoids duplicating gigabytes of data into a second format on every
  nightly NAS run.
- **Consistent cross-references:** using `{owner, repo, number}` alongside
  GraphQL `id` (`node_id`) lets any downstream importer reconstruct
  parent/child sub-issues, board memberships, and custom field values
  deterministically.
- **Immutability of markdown bodies:** keeping original attachment URLs in
  markdown and indexing local copies in `attachments/index.json` avoids
  fragile in-place markdown rewriting and lets each target importer rewrite
  URLs for its own storage backend.

## 4. What this doesn't cover / explicitly rejected alternatives

- **Reusing upstream `python-github-backup` implementations (rejected):**
  upstream `python-github-backup` is built around PAT auth, separate REST
  list calls, and opt-in checkpoint files without Projects v2, GraphQL bulk
  metadata, multi-installation App permission guidance, or the D12/D13 gap
  and own-content models.
- **GitHub's native Organization Migration API (rejected):** does not export
  Projects v2 boards/views/custom fields, requires `org:admin` rather than
  read-only GitHub App permissions, and generates a full non-incremental
  archive every run.
- **Separate nightly converter to SQLite or Markdown+YAML (deferred):** adds
  duplicate storage and I/O on every run; can be built later as an optional
  downstream consumer reading `export-format.json`.
- **Personal user-owned Projects v2 (GitHub API limit):** GitHub App
  installation tokens can read organization Projects v2 via
  `organization_projects: read`, but cannot read user-owned Projects v2.
  User installations log this clearly and skip org project queries.
- **Automated restore CLI (deferred):** this milestone guarantees
  completeness and self-consistency of the export; importers/restorers are
  separate consumers (subject to GitHub's API limits on preserving original
  authors, timestamps, and issue numbers across gaps).

## 5. Open questions

- Whether to add an optional downstream importer/restore CLI once the export
  format has been exercised on real company-wide project boards.
- Live verification (marked `UNVERIFIED` until run against a real private
  repo): whether a GitHub App installation token can download private-repo
  `user-attachments` URLs directly, and whether GitHub exposes any signal
  identifying which repository a `/user-attachments/` URL was uploaded to.
