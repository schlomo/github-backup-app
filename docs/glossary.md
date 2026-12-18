# Glossary

Reference page, not an essay. Every term below is defined **once**,
here, and used verbatim everywhere else in this project — no synonyms,
no reusing a defined term for a second meaning (see
`principles/engineering.md`'s "One word per concept").

Where a concept is designed but not yet implemented, say so explicitly
rather than letting the definition imply it already exists.

## github-backup-app

This project: the `github-backup` command, the `github-backup-create-app`
helper, the PyPI package and the GHCR image. Not to be confused with
`github-backup`, the PyPI name of python-github-backup, the project it
was derived from.

## GitHub App

The App an operator creates for backups; the tool authenticates as it.
It must be **public** to be installed on more than one account; a
private App can only be installed on the account that owns it. Anyone
can install a public App, so a run names the accounts it backs up.

## Installation

One account (organization or user) the GitHub App is installed on. A
run discovers all installations and backs up each one's repositories.

## Operator

Whoever runs backups with their own GitHub App and storage; the
controller for the personal data in their backups (D6; the
maintainer's reading, not legally reviewed).

## Maintainer's NAS

The project's one environment (D4): the maintainer's own nightly
backup, configured outside this repo.

## Mirror

The bare git repository the tool keeps per backed-up repository, with
every ref GitHub advertises (branches, tags, pull-request heads) except
pull-request merge refs. The only part of a backup
that is restorable, by push (D9).

## Archive ref

A ref under `refs/backup/<UTC timestamp>/<original ref>` in a mirror,
preserving a ref GitHub deleted or force-moved since the previous run.
Never overwritten.

## Metadata dump

The JSON metadata (organization Projects v2, issues, pull requests,
discussions, comments, milestones, labels, hooks, releases), release
assets, and mirrored user-attachments in a backup (`schema_version: 2`),
described by `export-format.json`. Kept deliberately without a built-in
restore CLI, as preparation for a possible exit from GitHub (D9, D16).

## Export format (`export-format.json`)

The machine-readable schema contract written at the backup root on every
run, describing the directory layout, entity field lists, and
cross-reference keys (`schema_version: 2`, D16).

## `status.json`

The machine-readable summary each run writes for monitoring. A clean
`status.json` (status `success`) after every run is half of what "working" means (D9).

## Gap

An item a backup does not hold because GitHub will not serve it or an
App permission is not approved. An **open gap** could still be
fetched and is retried every run; a **permanent gap** has no source
any more (D12).

## Gap record

The `gaps.json` file in a backup (per account at `{owner}/gaps.json` and
per repository at `{owner}/repositories/{repo}/gaps.json`) that lists its
gaps. A skipped item that is not in it is a bug (D12,
[design](design/gaps-and-status.md)).

## Degraded

The `status.json` status of a run that otherwise succeeded and has
at least one open gap (exit code `0`). Permanent gaps alone leave a run
`success`. `last_ok_at` in `status.json` is the last run that ended
`success` or `degraded`; `last_success_at` only `success` (D12).

## Overview

The short text a run prints last to `stdout`, built from `status.json`
and the covered gap records; with `--quiet`, all it prints unless the
run failed (D12).

## Run log

`last-run.log` in the backup root: the full log of the latest run,
written whatever the run prints once the run lock is held (D12).

## PR image

The container image `ghcr.io/schlomo/github-backup-app:pr-<n>` that a
pull request from a branch in this repo publishes, for trying a change
before merging.
