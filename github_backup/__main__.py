#!/usr/bin/env python

import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from github_backup.github_backup import (
    VERSION,
    RunLockedError,
    acquire_run_lock,
    backup_projects,
    backup_repositories,
    check_git_lfs_install,
    check_git_version,
    close_github_http_session,
    collect_backup_plan,
    collect_plan_permission_warnings,
    filter_repositories,
    format_exception,
    get_github_host,
    log_runtime_environment,
    logger,
    mkdir_p,
    parse_args,
    read_json_file,
    validate_args,
    write_export_format_file,
    write_status_file,
)
from github_backup.gaps import collect_covered_gaps, summarize_gaps
from github_backup.overview import (
    PreLockLogBuffer,
    WarningCounterHandler,
    attach_run_log,
    format_overview,
)


def _configure_logging(args):
    """Set up stderr logging, pre-lock buffer, and warning counter."""
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    stderr_formatter = logging.Formatter(
        fmt="%(asctime)s.%(msecs)03d: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    if args.log_level:
        requested = logging.getLevelName(args.log_level.upper())
        run_log_level = requested if isinstance(requested, int) else logging.INFO
    else:
        run_log_level = logging.INFO

    # Reset only our own handlers so repeated in-process invocations stay clean
    # without stripping external handlers (e.g. pytest's caplog handler).
    for handler in list(root.handlers):
        if getattr(handler, "_ghb_managed", False):
            root.removeHandler(handler)

    pre_lock_buffer = PreLockLogBuffer()
    pre_lock_buffer._ghb_managed = True
    warning_counter = WarningCounterHandler()
    warning_counter._ghb_managed = True
    root.addHandler(pre_lock_buffer)
    root.addHandler(warning_counter)

    if not args.quiet:
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler._ghb_managed = True
        stderr_handler.setLevel(run_log_level)
        stderr_handler.setFormatter(stderr_formatter)
        root.addHandler(stderr_handler)

    logger.setLevel(logging.DEBUG)
    return run_log_level, pre_lock_buffer, warning_counter


def _print_overview(
    status_path,
    covered_gaps,
    output_directory,
    warning_count,
    *,
    include_run_log=False,
    run_log_path=None,
):
    status_data = read_json_file(status_path) if status_path else None
    if not status_data:
        return
    print(
        format_overview(
            status_data,
            covered_gaps,
            output_directory,
            warning_count=warning_count,
        )
    )
    if include_run_log and run_log_path and Path(run_log_path).is_file():
        print("\n--- Run log ---")
        print(Path(run_log_path).read_text(encoding="utf-8", errors="replace"), end="")


def main(argv=None):
    args = parse_args(argv)
    run_log_level, pre_lock_buffer, warning_counter = _configure_logging(args)

    log_runtime_environment()

    started_at = datetime.now(timezone.utc)
    started_at_iso = started_at.isoformat().replace("+00:00", "Z")
    output_directory = None
    lock_acquired = False
    run_log_path = None
    run_log_handler = None
    covered_gaps = []

    try:
        validate_args(args)

        output_directory = os.path.realpath(args.output_directory)
        if not os.path.isdir(output_directory):
            logger.info("Creating output directory {0}".format(output_directory))
            mkdir_p(output_directory)

        uses_git = (
            args.include_repository or args.include_wiki or args.include_everything
        )
        if not args.dry_run:
            run_lock = acquire_run_lock(output_directory)  # noqa: F841
            lock_acquired = True
            run_log_path, run_log_handler = attach_run_log(
                output_directory, run_log_level, pre_lock_buffer
            )
            logging.getLogger().removeHandler(pre_lock_buffer)
        if uses_git and not args.dry_run:
            logger.info(f"Using {check_git_version()}")
        if args.lfs_clone:
            check_git_lfs_install()

        # Dry-run: print plan and permission warnings, never touch last-run.log.
        if args.dry_run:
            backup_plan = collect_backup_plan(args)

            print("\n" + "=" * 80)
            print("BACKUP PLAN (DRY RUN)")
            print("=" * 80)

            total_repos = 0
            for installation in backup_plan:
                counts = installation["counts"]
                total_repos += counts["total"]

                print(
                    f"\n📁 {installation['account_type']}: {installation['account_login']}"
                )
                print(f"   Installation ID: {installation['installation_id']}")
                print(f"   Repositories: {counts['repositories']}")

                repos_list = installation["repositories"]
                if repos_list:
                    print("   📋 Repositories to backup:")
                    for repo in repos_list:
                        repo_name = repo.get("name", "unknown")
                        repo_private = "🔒" if repo.get("private") else "🌐"
                        repo_lang = repo.get("language", "No language")
                        print(f"      {repo_private} {repo_name} ({repo_lang})")
                else:
                    print("   📋 No repositories to backup")

            print(f"\n📊 SUMMARY:")
            print(f"   Total installations: {len(backup_plan)}")
            print(f"   Total repositories: {total_repos}")

            print(f"\n📂 Directory structure:")
            print(f"   {output_directory}/{{owner}}/repositories/{{repo_name}}")

            app_info = backup_plan[0].get("app_info") if backup_plan else None
            perm_warnings = collect_plan_permission_warnings(
                backup_plan,
                args,
                app_info=app_info,
                github_host=get_github_host(args),
            )
            if perm_warnings:
                print("\n⚠️  PERMISSION WARNINGS:")
                for warn in perm_warnings:
                    print(f"   • {warn['message']}")

            print("\n" + "=" * 80)
            return

        # Regular backup mode: discover installations once so both repository
        # and account-level (Projects v2) backups share the same plan.
        backup_plan = collect_backup_plan(args)
        repositories = []
        covered_accounts = []
        for installation in backup_plan:
            covered_accounts.append(installation["account_login"])
            repositories.extend(installation["repositories"])

        repositories = filter_repositories(args, repositories)
        stats = backup_repositories(args, output_directory, repositories)
        covered_repos = stats.pop("_covered_repos", [])
        covered_accounts = sorted(
            set(covered_accounts) | set(stats.get("accounts") or [])
        )

        if not stats.get("interrupted") and (
            args.include_projects or args.include_everything
        ):
            project_stats = backup_projects(args, output_directory, backup_plan)
            stats.update(project_stats)

        write_export_format_file(output_directory, VERSION)

        covered_gaps = collect_covered_gaps(
            output_directory, covered_accounts, covered_repos
        )
        gap_summary = summarize_gaps(covered_gaps, started_at_iso)
        stats.update(gap_summary)

        if stats.get("interrupted"):
            status_path = write_status_file(
                output_directory, "interrupted", started_at, stats=stats
            )
            logger.warning("Backup interrupted by user; partial progress saved.")
            _print_overview(
                status_path, covered_gaps, output_directory, warning_counter.count
            )
            sys.exit(130)

        has_failures = bool(
            stats.get("repositories_failed") or stats.get("projects_failed")
        )
        if has_failures:
            status = "partial"
        elif gap_summary["open_gaps"] > 0:
            status = "degraded"
        else:
            status = "success"

        status_path = write_status_file(
            output_directory, status, started_at, stats=stats
        )
        _print_overview(
            status_path, covered_gaps, output_directory, warning_counter.count
        )

        if status == "partial":
            logger.warning(
                "Backup finished with errors: "
                f"{stats['repositories_failed']} repository(ies) failed, "
                f"{stats.get('projects_failed', 0)} account project backup(s) failed. "
                "See the status file and logs above for details."
            )
            sys.exit(2)
    except RunLockedError as e:
        # The other run owns status.json and last-run.log; do not touch them.
        logger.error(str(e))
        sys.exit(3)
    except KeyboardInterrupt:
        logger.warning("Interrupted by user (Ctrl-C). Aborting.")
        if lock_acquired:
            status_path = _write_failure_status(
                output_directory,
                started_at,
                KeyboardInterrupt("Interrupted by user"),
                status="interrupted",
            )
            _print_overview(
                status_path, covered_gaps, output_directory, warning_counter.count
            )
        sys.exit(130)
    except Exception as e:
        logger.error(format_exception(e), exc_info=logger.isEnabledFor(logging.DEBUG))
        if lock_acquired:
            status_path = _write_failure_status(output_directory, started_at, e)
            if run_log_handler:
                run_log_handler.flush()
            _print_overview(
                status_path,
                covered_gaps,
                output_directory,
                warning_counter.count,
                include_run_log=bool(args.quiet),
                run_log_path=run_log_path,
            )
        else:
            print(format_exception(e), file=sys.stderr)
        sys.exit(1)
    finally:
        if run_log_handler is not None:
            logging.getLogger().removeHandler(run_log_handler)
            run_log_handler.close()
        close_github_http_session()


def _write_failure_status(output_directory, started_at, exc, status="failed"):
    """Record a failed/interrupted run in the status file (best effort)."""
    if not output_directory or not os.path.isdir(output_directory):
        return None
    return write_status_file(
        output_directory,
        status,
        started_at,
        error={"type": type(exc).__name__, "message": format_exception(exc)},
    )


if __name__ == "__main__":
    main()
