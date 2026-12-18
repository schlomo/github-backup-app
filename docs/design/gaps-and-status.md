# Gaps and run status

Status: designed, not built (D12, D13).

## What this covers

What a backup does with an item it cannot fetch, how that shows in
`status.json`, what a run prints and logs, and which attachments are
fetched at all. Terms: [glossary](../glossary.md) ("Gap", "Gap
record", "Degraded").

Scope: Git LFS objects, attachments, discussions, Projects, and the
parts of issues and pull requests that need an App permission. What
`main` does today on a wiki, hooks or release-asset error is
unchanged and outside this design.

## The decision

### Four outcomes for an item that was not fetched

| What happened | Outcome | Retried | Run status |
|---|---|---|---|
| Network error, GitHub `5xx`, a rate limit (the `403` and `429` forms included), a `401` that survives a token refresh, a local error, a bug | failure, as before | next run | `partial` or `failed` |
| An App permission not approved; a `403` that is not a rate limit; a `404`/`410` without proof (below); a file over the size cap | open gap | every run | `degraded` |
| The source no longer exists | permanent gap | only with `--force-full` | `success` |
| It never existed, no GitHub App can read it, or it was deleted before the backup ever held it (a repository without discussions, a user account's Projects, a discussion that is listed and gone when fetched) | not a gap: nothing to record; a standing limit is named in the README | no | unchanged |

Within this scope nothing else may be skipped: an item that is
skipped and is neither in the gap record nor a named limit is a bug.

Telling a refusal from a rate limit is new work. `main` treats every
`403` whose `x-ratelimit-remaining` header is zero or absent as a
rate limit, retries and then fails, and knows no `429` and no
`retry-after`. Within this scope a rate limit is a `429`, or a `403`
with that header present and zero or with `retry-after`; it waits or
fails. A `401` is handled as on `main`, a token refresh within the
retry cap, and fails when the retries run out. A `403` that is none
of these is an open gap.

### When a gap is permanent

- **Attachment:** `404` or `410`, with proof from the same run that
  the token can fetch attachments: the run asks GitHub again for one
  attachment the backup already holds, from the same repository, or
  else from a repository of the same installation and the same
  visibility, and gets it. Without such a held attachment there is no
  proof and the gap stays open: the token may not be able to fetch
  attachments at all, which someone has to look at. GitHub answers
  `404` for "you may not see this" too, which is why proof is needed.
- **Git LFS object** that GitHub does not have: permanent. Whether
  the nightly LFS fetch asks for it again, so that one pushed later
  is picked up, is not checked yet.
- An attachment the backup already holds is kept for good and is
  never a gap, whatever GitHub answers later.

Accepted risk (D12): a `404` with another cause, while other
attachments download, is recorded as permanent and retried only with
`--force-full`.

### The gap record

One JSON file per repository, and one per account for account-level
data such as Projects. It is the only place a gap is recorded. One
entry per item:

- `kind`: what the item is (attachment, LFS object, permission);
- `key`: what identifies it (the URL, the object id, the permission
  name), and for a permission the links to approve it;
- `referenced_by`: where the backup refers to it;
- `class`: `open` or `permanent`, and `reason` (access refused, not
  found, not approved, too large);
- `first_seen_at`, `last_attempt_at`;
- `last_fetched_at`: when it was last fetched, or `null` for never.

An entry is removed when its item is fetched, or when nothing in the
backup refers to it any more. The file is written atomically and
before the repository counts as backed up, so a run that dies cannot
lose it. The file's name and the exact field names are proposed by
whoever builds it; this list is the content.

### Status and timestamps

`status.json` is computed after the run from the gap records of the
repositories and accounts that run covered, never from what the run
happened to see, so a gap cannot disappear on the second night. The
record of a repository the run did not cover (deleted, uninstalled,
filtered out) is left as it is and does not count.

- `status`: `failed`, `interrupted` and `partial` as before;
  otherwise `degraded` when any open gap exists; otherwise `success`.
- Exit code for `degraded`: `0`.
- `last_success_at` moves only on `success`.
- `last_ok_at` moves on `success` and on `degraded`: the backup is
  fresh, with or without open gaps.
- `summary` counts open and permanent gaps, and how many of each are
  new since the previous run. The gap records name them.

### Permissions

Data behind an App permission that is not approved is an open gap
with the links to approve it. That holds for `--all` and for an
explicit flag alike; there is no strict mode. After the approval the
next run fetches the data and removes the gap.

For that to work, each item file carries a list of the parts of it
that were fetched (the Project memberships of an issue are one
part). The incremental skip treats a file as current only when every
part this run asks for is in that list. The fields of a part that
was not fetched are `null`, never an empty list, so a reader cannot
take "not asked" for "none".

Cost: an item file written before this exists has no such list, so
the first run after the upgrade fetches every issue and pull request
again, once. That run takes longer and may wait on the rate limit;
the operator pays in run time, nothing else.

### What a run prints and logs

Every run writes its run log, the full log, to `last-run.log` in the
backup root, next to `status.json`, whatever it prints. The file is overwritten by
each run, and only by the run that holds the lock; `--dry-run` writes
none. Output options change what is printed, never what is logged.

Every run ends by printing the overview: a short text built from
`status.json` and the gap records, so it cannot disagree with them.
With `--quiet` the overview is all a run prints, except on a failed
run (below). This replaces
`--quiet`'s earlier meaning, warnings only: a user of `-q` no longer
sees each warning printed, only their count in the overview. The
maintainer's NAS mails each run's output, so its task must pass
`--quiet` to get the short mail.

- **Level.** The run log is written at `INFO`, or at the level
  `--log-level` names when that is more verbose. `--log-level` also
  sets what is printed without `--quiet`; with `--quiet` it changes
  only the run log.
- **Streams.** The overview goes to standard output; log lines stay
  on standard error, as today.
- **Before the lock.** Lines logged before the run holds the lock are
  kept in memory and written to the run log first.
- **No overview and no run log,** only the error that `main` prints
  today: another run holds the lock (exit code 3, which must not
  touch that run's files), any other error before the run holds the
  lock, and `--dry-run`, which prints its plan.

```
github-backup-app 0.5.0: DEGRADED
148/148 repositories backed up, 0 failed
137 git fetches skipped, 2324 issues + 1956 pulls unchanged

Open gaps: 2 (1 new) - you can act on these
  example-org: permission "Projects: read" not approved
    approve: https://github.com/organizations/example-org/settings/installations/1
  example-org/example: 1 attachment refused (403)

Permanent gaps: 3 (0 new)

Run log: /backup/last-run.log
Status:  /backup/status.json
```

- Failures come first when there are any: each failed repository or
  account with the first line of its error.
- Open gaps are grouped by account or repository and by reason, with
  the links to approve a permission. A long list is cut after a fixed
  number of lines, with "and N more" and the gap record's path.
- Permanent gaps are a count, and are listed only in the run that
  first records them.
- Warnings are a count, with the run log's path.
- A run that ends `failed` (it aborted, or any exception reached the
  top of the program) is never short: it prints the overview with
  `FAILED` and the error, and under `--quiet` the run log after it
  on standard output, so the mail carries everything. An
  `interrupted` run (Ctrl-C) prints the overview only. A process that
  is killed outright prints nothing more; its exit code and
  `last-run.log` remain.

### Which attachments are fetched (D13)

A backup holds only its repositories' own content.

- Fetched: an exact GitHub upload link embedded in a backed-up issue,
  pull request or discussion. Each shape is matched in full; a path
  with `..`, another host, or any other GitHub page is not an upload.
- Not fetched, kept as the link it is: everything else, and an upload
  link that names another repository.
- Stored once per upload, keyed by its id without the query string.
- One size cap per file; a larger file is an open gap, because the
  operator can raise the cap. `status.json` reports the attachment
  bytes added by the run.
- The token goes only to the configured GitHub host.

## Why

A nightly backup must not stop for something nobody can fix, and it
must not look healthy while something fixable is missing. `degraded`
means someone can act or has to look; `success` means everything
that still exists was backed up. A record in the backup, read after
every run, is what keeps a gap from being reported once and then
forgotten.

## Not covered, and rejected

- **Rejected: every gap degrades forever.** A deleted screenshot
  would keep a backup `degraded` for good, and the status would stop
  meaning "act now".
- **Rejected: warn once and report `success`.** The gap vanishes from
  the status after the first night.
- **Rejected: a strict mode** that fails on a missing permission. One
  rule for every flag is simpler, and `degraded` already says it.
- **Rejected: a byte budget per run** for attachments. One cap per
  file and a reported byte count are enough until a flood happens.
- **Rejected: rechecking permanent gaps on a schedule.**
  `--force-full` is the recheck.
- **Rejected: a log file only on request.** A short output without
  the run log kept somewhere loses what is needed when a run fails.
- **Rejected: keeping older run logs.** The overview carries the
  failure; a snapshot of the backup directory keeps the rest.

## Open questions

- Whether an App installation token can fetch an upload of a private
  repository at all, and whether GitHub's API tells where an upload
  was made (which would let the backup leave out uploads pasted from
  elsewhere, D13). Both need one live check, with a human's
  go-ahead, before attachments are built.
- Wiki, hooks and release-asset errors under this model: not
  designed.
