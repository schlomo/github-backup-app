# Gaps and run status

Status: designed, not built (D12, D13). The first change to build it
is the rework of PR 16.

## What this covers

What a backup does with an item it cannot fetch, how that shows in
`status.json` and in the run's output, and which attachments are
fetched at all. It applies to every part of the backup that fetches
from GitHub. Terms: [glossary](../glossary.md) ("Gap", "Gap record",
"Degraded").

## The decision

### Three outcomes for an item that was not fetched

| What happened | Outcome | Retried | Run status |
|---|---|---|---|
| Network error, GitHub `5xx`, rate limit, local error, a bug | failure, as before | next run | `partial` or `failed` |
| App permission not approved; `401`/`403`; a `404`/`410` not yet confirmed | open gap | every run | `degraded` |
| The source no longer exists | permanent gap | only with `--force-full` | `success` |

Nothing else may be skipped. An item that is skipped and not in the
gap record is a bug.

### When a gap is permanent

- **Attachment:** `404` or `410`, and the gap record or the backup
  shows at least one attachment of the same repository that the same
  kind of token did fetch. GitHub answers `404` for "you may not see
  this" too, so without that proof the gap stays open.
- **Git LFS object** that GitHub does not have: permanent. Whether
  the nightly LFS fetch asks for it again, so that one pushed later
  is picked up, is not checked yet.
- An attachment the backup already holds is kept for good and is
  never a gap, whatever GitHub answers later.

Accepted risk (D12): a `404` with another cause, while other
attachments of the repository download, is recorded as permanent and
retried only with `--force-full`.

### The gap record

One JSON file per repository, and one per account for account-level
data such as Projects. It replaces `lfs_warnings`,
`permission_warnings`, `attachment_warnings` and the `missing` list
in `attachments/index.json`. One entry per item:

- `kind`: what the item is (attachment, LFS object, permission);
- `key`: what identifies it (the URL, the object id, the permission
  name), and for a permission the links to approve it;
- `referenced_by`: where the backup refers to it;
- `class`: `open` or `permanent`, and `reason` (access refused, not
  found, not approved);
- `first_seen_at`, `last_attempt_at`;
- `last_fetched_at`: when it was last fetched, or `null` for never.

An entry is removed when its item is fetched. The file is written
atomically and before the repository counts as backed up, so a run
that dies cannot lose it. File name and exact field names are the
builder's to propose in the rework; this list is the content.

### Status and timestamps

`status.json` is computed from the gap records on disk after the run,
never from what this run happened to see, so a gap cannot disappear
on the second night.

- `status`: `failed`, `interrupted` and `partial` as before;
  otherwise `degraded` when any open gap exists; otherwise `success`.
- Exit code for `degraded`: `0`.
- `last_success_at` moves only on `success`.
- `last_completed_at` moves on `success` and on `degraded`: the
  backup is fresh, with or without open gaps.
- `summary` counts open and permanent gaps, and how many of each are
  new since the previous run.

### Permissions

Data behind an App permission that is not approved is an open gap
with the links to approve it. That holds for `--all` and for an
explicit flag alike; there is no strict mode. After the approval the
next run fetches the data and removes the gap. For that to work, each
item file says which parts of it were fetched, and the incremental
skip compares them: see `full-export-format.md` once PR 16 lands.

### The result, in words, first and last

The run's output states the result in one line, with the gap counts
and how many are new, as its first lines and again as its last line,
for example `DEGRADED: 2 open gaps (1 new), 3 permanent gaps`. The
maintainer reads the run's email, and "the important info is on top
too, not only at the end". How a run that prints as it goes puts its
result first is not designed yet; the rework proposes it and a human
signs it off.

### Which attachments are fetched (D13)

A backup holds only its repositories' own content.

- Fetched: an exact GitHub upload link embedded in a backed-up issue,
  pull request or discussion. Each shape is matched in full; a path
  with `..`, another host, or any other GitHub page is not an upload.
- Not fetched, kept as the link it is: everything else, and an upload
  link that names another repository.
- Stored once per upload, keyed by its id without the query string.
- One size cap per file. `status.json` reports the attachment bytes
  added by the run.
- The token goes only to the configured GitHub host.

## Why

A nightly backup must not stop for something nobody can fix, and it
must not look healthy while something fixable is missing. Two classes
keep both true: `degraded` always means someone can act, and
`success` means everything that still exists was backed up. A record
in the backup, read after every run, is what keeps a gap from being
reported once and then forgotten.

## Not covered, and rejected

- **Not verified:** whether an App installation token can fetch an
  upload of a private repository at all, and whether GitHub's API
  tells where an upload was made (which would let the backup leave
  out uploads pasted from elsewhere, D13). Both need one live check,
  with a human's go-ahead, before attachments are built.
- **Rejected: every gap degrades forever.** A deleted screenshot
  would keep a backup `degraded` for good, and the status would stop
  meaning "act now".
- **Rejected: warn once and report `success`** (PR 16 as first
  written). The gap vanished from the status after the first night.
- **Rejected: a strict mode** that fails on a missing permission. One
  rule for every flag is simpler, and `degraded` already says it.
- **Rejected: a byte budget per run** for attachments. One cap per
  file and a reported byte count are enough until a flood happens.
- **Rejected: rechecking permanent gaps on a schedule.**
  `--force-full` is the recheck.
