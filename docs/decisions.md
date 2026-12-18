# Decisions

The project's decisions, one dated entry each. Every decision in force in
[architecture.md](architecture.md) cites its entry here; every ruling
and every principle change gets one too (see "Changing a principle" in
[principles/ai-working-process.md](principles/ai-working-process.md)).
Append-only: an entry is written after a human's yes, in the same
change as what it records. Entries are numbered D1, D2, … in order and
dated. An entry is never deleted: a superseded one stays, marked with
the entry that superseded it.

A deliberate omission (something left out of the system or the docs
on purpose) is a decision too: its entry gives the reason, so a later
session doesn't add it back as a fix, and any count or list that would
include it says so ("four of five, see D<n>").

An entry is lean: the decision, one line of why, what it replaces, and
links to its evidence (the PR, the design doc, the commit). The
evidence stays where it lives; an entry carries no incident narrative,
no measurements and no list of what was carried out. A decision that
needs more room gets a design doc, linked. A ruling's entry quotes the
human's words in its Context and marks any elaboration as the
architect's reading.

## Format

```markdown
## D<n>: <title> (<YYYY-MM-DD>)

- **Status:** in force | superseded (in whole or in part) by D<m>
- **Context:** why it was needed, one or two sentences; for a ruling,
  the human's words, quoted.
- **Decision:** what was chosen; replaces D<m>, in whole or in part,
  where it does.
- **Consequences:** what gets harder, what is hard to undo.
- **Evidence:** links to the PR, the design doc, the commit.
```

## D1: GitHub, trunk `main`, squash merges (2026-11-16)

- **Status:** in force
- **Context:** recorded at setup; recent changes (#12 to #14) already
  arrived as squash merges, older history as direct pushes to `main`.
- **Decision:** every change goes through a PR on
  `schlomo/github-backup-app` that the maintainer squash-merges; a
  branch catches up by merging `main` in. The architect-maintained
  docs (`docs/architecture.md`, `backlog.md`) go straight to `main`.
- **Consequences:** no direct code pushes to `main`; nothing is
  rebased or force-pushed. Squash is the maintainer's practice; the
  repository still allows rebase merges and has no branch protection.
- **Evidence:** setup session, 2026-11-16.

## D2: Pipeline, and merging publishes the image (2026-11-16)

- **Status:** in force
- **Context:** recorded at setup from `.github/workflows/ci-cd.yml`,
  confirmed by the maintainer.
- **Decision:** every PR, and every branch push that changes a build
  input (the `paths` list in `ci-cd.yml`: package, tests, `pyproject.toml`,
  `uv.lock`, README, license, Dockerfile, `.dockerignore`, `.flake8`,
  workflows),
  runs lint, tests and a package build; such a push to `main` publishes
  `ghcr.io/schlomo/github-backup-app` `:latest` and `:main`, while a
  push that changes no build input (the architect's backlog) publishes
  nothing; a `v*` tag publishes to PyPI (trusted
  publishing, environment `pypi`) and the semver image tags; PRs from
  this repo push `:pr-<n>`. Only the maintainer registers pipelines
  and edits branch protection; workflow files change through PRs like
  any other file (Dependabot updates actions).
  The sdist holds only `github_backup/`, `tests/`, README, license and
  the metadata hatchling adds (`tests/test_packaging.py`).
- **Consequences:** every merge that changes code is a release of the
  image; such a merge request is a deploy request. The maintainer chose
  "limit the build to code changes" so architect pushes to `main` do
  not republish `:latest`; pull requests stay unfiltered, because a
  check skipped by a path filter stays pending and would block a
  required check.
- **Evidence:** `.github/workflows/ci-cd.yml`, `pyproject.toml`.

## D3: Work tracked in `backlog.md`, Issues for bug reports (2026-11-16)

- **Status:** in force
- **Context:** one maintainer, who chose "backlog.md plus Issues for bug
  reports but backlog doesn't go through PRs". The architect's reading
  of why it fits: the plan travels with the git history, the part of a
  backup that can be restored, rather than living only in the metadata
  dump.
- **Decision:** `backlog.md` is the plan; GitHub Issues take bug
  reports only, and an architect session triages them into
  `backlog.md`.
- **Consequences:** outside users can report bugs; planning stays in
  the repo.
- **Evidence:** setup session, 2026-11-16.

## D4: One environment, the maintainer's NAS (2026-11-16)

- **Status:** in force
- **Context:** a one-person tool; the `:pr-<n>` image already allows
  trying a change before merging.
- **Decision:** one environment: the maintainer's NAS,
  which pulls the image from GHCR and is configured outside this repo.
  No separate test environment.
- **Consequences:** a broken `:latest` reaches the maintainer's NAS at its
  next run; its image reference is changed there, not here.
- **Evidence:** setup session, 2026-11-16.

## D5: MIT license, Python 3.14 minimum (2026-11-16)

- **Status:** in force
- **Context:** the maintainer's answer at setup: no other
  organizational rules.
- **Decision:** the MIT license stays (the project is
  derived from python-github-backup); `requires-python >= 3.14`.
  Raising the Python minimum is deferred in `backlog.md` with its
  triggers.
- **Consequences:** budget is the maintainer's own concern and is
  deliberately not recorded here.
- **Evidence:** `pyproject.toml`, `LICENSE.txt`.

## D6: Each operator is responsible for the personal data in their backups (2026-11-16)

- **Status:** in force
- **Context:** backups hold other people's personal data (commit author
  names and emails, issue and PR comments, logins).
- **Decision:** the tool processes personal data; each operator is the
  controller for their own backups under GDPR. For the maintainer's
  NAS, the maintainer speaks for it. The maintainer is
  responsible for the security of the code and the release chain; each
  operator for their App key and backup storage.
- **Consequences:** the README must not promise more than this; a
  feature that sends backup data anywhere needs a new decision.
- **Evidence:** setup session, 2026-11-16; the maintainer's reading,
  not legally reviewed.

## D7: Agents push branches and open draft PRs (2026-11-16)

- **Status:** in force
- **Context:** the maintainer chose the recommended write level, with
  undrafting (D11) and Copilot reviews on top.
- **Decision:** agents push their own work branches and open draft PRs;
  once reviewed they mark the PR ready (D11), check for an optional
  Copilot review and fix each comment or reply why not. Only
  the maintainer merges.
- **Consequences:** a pushed branch with a PR publishes an image (see
  "Facts that bite" in `AGENTS.md`).
- **Evidence:** setup session, 2026-11-16.

## D8: Attribution stays the tool's default (2026-11-16)

- **Status:** in force
- **Context:** recent commits already carry co-author trailers.
- **Decision:** `attribution` stays unset in `.claude/settings.json`,
  so AI-written commits name the model and PR descriptions carry a
  generated-with line.
- **Consequences:** a default, not enforced; only managed settings or a
  CI trailer check would enforce it.
- **Evidence:** `.claude/settings.json`.

## D9: Only git repositories are restorable; metadata is a dump (2026-11-16)

- **Status:** in force
- **Context:** the maintainer: "I only tested git push, everything else
  is only a dump on purpose as a preparation for a potential exit
  strategy."
- **Decision:** success means a clean `status.json` after every run and
  a working restore of the git mirrors by push. Metadata (issues, PRs,
  comments, milestones, labels, hooks, releases) and release assets are
  kept as JSON and files with no restore path, deliberately.
- **Consequences:** a metadata restore is deferred in `backlog.md`
  until an actual exit; a session must not add one as a "fix".
- **Evidence:** setup session, 2026-11-16.

## D10: Live GitHub backup test in CI (principle change) (2026-11-16)

- **Status:** in force
- **Context:** the maintainer: "this special case is fine to couple the
  CI test to GH itself, obviously. indeed it won't run on laptop and
  that is the exception here."
- **Decision:** "A pipeline never depends on a third party being
  reachable" gains one exception: a CI job may run a real backup of
  this repository against GitHub's API with the job's own token. It
  stays out of the offline suite, which keeps needing no network and
  no credentials. The test itself is queued in `backlog.md`, not
  built.
- **Consequences:** CI can go red because of GitHub's API, not the
  code; the run is repeated. Easy to undo by removing the job.
- **Evidence:** `docs/principles/engineering.md`, setup session.

## D11: Agents undraft reviewed PRs (principle change) (2026-11-16)

- **Status:** in force
- **Context:** the maintainer asked agents to "undraft the PR when the
  reviews are done".
- **Decision:** the work-branch guardrail ("an agent at most pushes and
  opens a draft MR/PR") gains: the agent marks its PR ready for review
  once it meets "Every change gets an adversarial review" (review done,
  fix commits delta-reviewed, no BLOCKER or SHOULD-FIX open). Fixes
  from a later review, Copilot's included, are pushed to the ready PR
  and delta-reviewed the same way; until then its status line says
  UNREVIEWED. Merging stays the maintainer's.
- **Consequences:** "ready" means agent-reviewed, not safe; the
  maintainer's merge stays the last check before `:latest`.
- **Evidence:** `AGENTS.md` Guardrails,
  `docs/principles/ai-working-process.md`.

## D12: Self-describing full metadata export (`schema_version: 2`) (2026-12-17)

- **Status:** in force (extends D9)
- **Context:** the maintainer: "we are starting to use a GH repo as
  company-wide task and project management tool ... 1st milestone is full
  export in a format that is consistent within itself and complete enough
  for another AI agent to write an import for any other destination, or
  write an importer for restoring into GH (with the known limits)."
- **Decision:** the backup directory becomes a versioned, self-describing
  export (`export-format.json`, `schema_version: 2`) covering organization
  Projects v2 (`{owner}/projects/{number}.json`), enriched issues and pull
  requests (assignees, sub-issues/parent, issue types, state reasons,
  reactions, reviews, project memberships), repository discussions, and
  mirrored user-attachments (`attachments/index.json`). Explicit feature flags
  (`--projects`, `--discussions`) or `--strict-permissions` fail loudly on
  missing permissions with clickable GitHub deep links; `--all` alone degrades
  gracefully (skips only the unapproved scope, logs a warning with deep links,
  and records `permission_warnings` in `status.json`) so existing nightly
  backups keep succeeding during permission rollout. Building a restore/import
  tool itself remains out of scope for Milestone 1 (D9's git-only restore
  boundary still holds for the CLI itself).
- **Consequences:** existing installations can approve the two new read-only
  GitHub App permissions (`Organization Projects: Read`, `Discussions: Read`)
  incrementally using the printed deep links without interrupting nightly
  backups; existing v1 item JSON files refresh once automatically on the next
  run.
- **Evidence:** `docs/design/full-export-format.md`, `github_backup/export_format.py`,
  `github_backup/permissions.py`, `github_backup/projects.py`,
  `github_backup/discussions.py`, `github_backup/attachments.py`.

## D13: External-defect isolation — warn and record, never wedge backups (2026-12-18)

- **Status:** in force
- **Context:** the maintainer: "we need to keep doing backups ... Graceful
  degradation as soft migration strategy? ... And what is the recovery for
  broken attachments? ... make sure that other problems outside our control
  will be dealt with similarly."
- **Decision:** distinguish two classes of failure across all backup
  subsystems:
  1. **Actionable, transient, or local failures** (code bugs, local disk or
     permission errors, network outages, GitHub `5xx`, rate limits, invalid
     credentials, or missing permissions for explicitly requested flags such
     as `--projects`, `--discussions`, or `--strict-permissions`) **fail
     loudly** (fail the repository or account, omit `repo.json`, mark
     `status.json` as `partial`/`failed`, exit non-zero).
  2. **External defects outside the operator's control** (objects GitHub
     permanently lost or refuses to serve — missing Git LFS objects,
     dead `404`/`410` or cross-repo `403` user-attachments, or unapproved
     new GitHub App scopes under `--all` during rollout) **never silently
     disappear and never wedge nightly backups forever**: continue backing
     up every other healthy item, log a loud `WARNING` (with clickable
     deep links where remediation exists), record the defect in
     `status.json` (`lfs_warnings`, `attachment_warnings`,
     `permission_warnings`), and record it in the backup artifact itself
     where relevant (e.g. `attachments/index.json["missing"]`) so
     downstream importers know explicitly what is missing and why. Skip
     re-fetching permanently gone `404`/`410` items on repeat runs unless
     `--force-full` is passed; retry `403` items so they self-heal if
     access is granted later.
- **Consequences:** every future backup subsystem that fetches external
  objects or introduces new GitHub App scopes follows this same two-class
  model instead of wedging nightly runs or silently dropping data.
- **Evidence:** `github_backup/attachments.py`, `github_backup/permissions.py`,
  `docs/design/full-export-format.md`, `AGENTS.md`.
