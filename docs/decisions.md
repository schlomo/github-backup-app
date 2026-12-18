# Decisions

The project's decisions, one dated entry each. Every decision in force in
[architecture.md](architecture.md) cites its entry here; every ruling
and every principle change gets one too (see "Changing a principle" in
[principles/ai-working-process.md](principles/ai-working-process.md)).
Append-only: an entry is written after a human's yes, in the same
change as what it records. Entries are numbered D1, D2, … in order and
dated. A number is provisional until its entry is on the trunk: a
branch that merges the trunk in and finds the number taken renumbers
its entries and every reference in its files, and a commit message or
posted comment cites an unmerged entry by its title, not its number
(D15). An
entry is never deleted: a superseded one stays, marked with the entry
that superseded it.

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

- **Status:** superseded in part by D12 (what a clean `status.json`
  is)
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

## D12: Gaps are recorded: open ones degrade, permanent ones don't (principle change) (2026-12-18)

- **Status:** in force
- **Context:** the maintainer: "the deleted screenshot won't come back
  so we must recognize that situation and record it as a gap in the
  backup data that cannot be fixed, which in turn yields a success
  state because we did what can technically been done"; "we have to
  differenciate between access and network errors and "doesn't exist"
  errors, which are more final"; "the backup needs to keep a record of
  failed content"; "the tool should make honest monitoring simple";
  "a much more compact output option that leaves the full log in a
  file and writes only a very brief overview to stdout. That should
  then include the actionable gaps like permission upgrades"; "I'd
  prefer the full log always be written to the backup root ... the
  --quiet, --compact or whatever output controls are just that
  without information loss".
- **Decision:** "Fail early and loudly" gains one exception: an item
  GitHub will not serve, or data behind an App permission not yet
  approved, may be skipped only when it is written to a gap record
  kept in the backup. An open gap (permission not approved, access
  refused, a "not found" not yet confirmed) ends the run with the new
  status `degraded`, exit code 0, and is retried every run. A
  permanent gap (the source no longer exists) leaves the run `success`
  and is counted in every run's overview. Every run writes its run
  log to the backup root whatever it prints, and a failed run, any
  exception reaching the top of the program included, prints it.
  Designed, not built. Replaces D9 in part: a clean `status.json` is
  one with status `success`; `degraded` is not clean. The architect's reading, agreed in the
  session unless the design doc says open: network errors, server
  errors and rate limits stay failures while a refused access is an
  open gap; exit code 0 for `degraded`; a "not found" is permanent
  only with proof that the token can fetch attachments; a missing LFS
  object is a permanent gap; `last_success_at` moves only on
  `success` and a second timestamp moves on `success` and `degraded`;
  a missing permission is always a gap, with no strict mode;
  `--quiet` becomes the compact output, the overview alone unless
  the run failed, and no longer prints each warning. Signed off by the maintainer ("yes to
  all five"): what never existed or no App can read is not a gap;
  the proof is asking again for an attachment the backup holds; a
  file over the size cap is an open gap; wiki, hooks and release-asset
  errors stay as they are, outside this model; status counts only
  the repositories and accounts a run covered.
- **Consequences:** `success` means everything that still exists was
  backed up, not that nothing is missing. Accepted by the maintainer:
  a wrongly classified "not found" is reported `success` and retried
  only with `--force-full`. Monitors must learn the new status.
- **Evidence:** `docs/principles/engineering.md`,
  `docs/design/gaps-and-status.md`; the review of PR 16,
  <https://github.com/schlomo/github-backup-app/pull/16#issuecomment-7832373252>.

## D13: A backup holds only its repositories' own content (2026-12-18)

- **Status:** in force
- **Context:** the maintainer: "this is a backup tool, not a crawler.
  So (rule!) we always only store the actual content of our repos,
  nothing else and especially nothing external"; "uploads embedded in
  our items count as ours, unless you can find a way to filter them".
- **Decision:** the backup stores only content that belongs to the
  repositories it backs up; a link to anything else is kept as a link
  and never followed. A GitHub upload embedded in a backed-up issue,
  pull request or discussion counts as that repository's content.
  Designed, not built. The architect's reading: the Projects of a
  backed-up account are its own content too; only exact GitHub upload
  links are fetched, each stored once, with one size cap per file; an
  upload link that names another repository stays a link.
- **Consequences:** an upload pasted from elsewhere is stored too,
  because its link does not say where it was uploaded; a way to
  filter those replaces that part. Extends D6: backups will hold
  uploaded files.
- **Evidence:** the review of PR 16 (link in D12).

## D14: Fewer pull requests with bigger feature drops; `--all` means everything (2026-12-18)

- **Status:** in force
- **Context:** the maintainer: "I'd rather have less PRs with bigger
  feature drops"; "people using latest do so willingly and --all
  should mean that."
- **Decision:** related features ship together in one pull request,
  and a new feature joins `--all` in the release that adds it, with no
  opt-in period. Replaces the backlog's "each numbered step is its own
  PR". The architect's reading: refactors still do not share a pull
  request with behaviour changes.
- **Consequences:** a rollback reverts a whole drop, and `:latest`
  users get new features unattended (D2). The architect's reading: a
  drop is therefore tried in a real run of its PR image before the
  merge, a live action that needs the maintainer's go-ahead.
- **Evidence:** this session; `backlog.md` and `docs/architecture.md`
  still to be aligned by an architect session.

## D15: A claimed review links its findings; decision numbers are provisional until merged (principle change) (2026-12-18)

- **Status:** in force
- **Context:** PR 16's description said "adversarial review and delta
  reviews completed" with no review recorded anywhere. The maintainer,
  asked whether to add the rule: "yes, go ahead with that order and
  both rule edits".
- **Decision:** "Every change gets an adversarial review" gains: a
  review's findings are posted on the MR/PR by the session that ran
  it, and a description that claims a review links them; without the
  link the change is UNREVIEWED. The second rule edit is in this
  file's header: a decision number is provisional until its entry is
  on the trunk.
- **Consequences:** a review done in a session and never posted does
  not count; posting it is one comment.
- **Evidence:** `docs/principles/ai-working-process.md`, `AGENTS.md`.

## D16: Self-describing full metadata export (`schema_version: 2`) (provisional, 2026-12-18)

- **Status:** provisional (pending merge to `main`, per D15)
- **Context:** the maintainer uses a GitHub repository and Projects v2
  as a company-wide task and project management tool and wants the
  nightly backup to double as a complete, self-consistent export that
  another AI agent or script can import elsewhere or restore into
  GitHub (within GitHub API limits) without duplicating gigabytes of
  data into a second format.
- **Decision:** the incremental backup directory is itself the export
  (`schema_version: 2`), documented at its root by
  `export-format.json` (generated from a single source of truth shared
  with the writers). It adds organization Projects v2, repository
  discussions (with paginated replies), enriched issue/PR metadata
  (sub-issues, issue types, reactions, reviews, project memberships),
  and D13-compliant user-attachment mirroring. Every versioned item
  tracks `fetched_parts` and stores `null` (never `[]`) for parts not
  fetched so narrow-flag runs preserve existing sub-resources and newly
  approved scopes backfill unchanged items automatically.
- **Consequences:** existing v1 backups refresh each item once to
  populate v2 fields, then resume fast incremental skips. Missing
  permissions or unfetchable attachments are handled uniformly through
  the D12 gap model (`gaps.json`, `degraded` status, run log, and
  overview) rather than ad-hoc warning lists.
- **Evidence:** `docs/design/full-export-format.md`,
  `docs/design/gaps-and-status.md`, PR 16.
