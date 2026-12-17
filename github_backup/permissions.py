"""GitHub App permission checks, deep links, and soft-migration guidance."""

from typing import Any

PERMISSION_LABELS: dict[str, str] = {
    "organization_projects": "Organization permissions -> Projects: Read",
    "discussions": "Repository permissions -> Discussions: Read",
}


def has_permission(permissions: dict[str, Any] | None, name: str) -> bool:
    """Return True when ``permissions`` grants read/write for ``name`` (or is unknown)."""
    if permissions is None:
        return True
    return permissions.get(name) in ("read", "write")


def build_app_permissions_url(
    app_info: dict[str, Any] | None, github_host: str = "github.com"
) -> str | None:
    """Return the GitHub deep link to edit the GitHub App's permissions."""
    if not app_info:
        return None
    slug = app_info.get("slug")
    if not slug:
        return None
    owner = app_info.get("owner") or {}
    if owner.get("type") == "Organization" and owner.get("login"):
        return (
            f"https://{github_host}/organizations/{owner['login']}"
            f"/settings/apps/{slug}/permissions"
        )
    return f"https://{github_host}/settings/apps/{slug}/permissions"


def build_installation_url(
    installation: dict[str, Any], github_host: str = "github.com"
) -> str | None:
    """Return the GitHub deep link to review/approve permissions for an installation."""
    html_url = installation.get("html_url")
    if html_url:
        return html_url
    installation_id = installation.get("installation_id")
    if not installation_id:
        return None
    login = installation.get("account_login")
    if installation.get("account_type") == "Organization" and login:
        return (
            f"https://{github_host}/organizations/{login}"
            f"/settings/installations/{installation_id}"
        )
    return f"https://{github_host}/settings/installations/{installation_id}"


def should_fail_on_missing_permission(args: Any, explicit_flag: bool) -> bool:
    """Decide whether a missing permission fails loudly or degrades gracefully.

    - Passing an explicit feature flag (e.g. ``--projects``, ``--discussions``)
      or ``--strict-permissions`` fails loudly.
    - Running ``--all`` alone degrades gracefully: skips only the unapproved
      resource, logs a loud warning with deep links, and records it in
      ``status.json`` so existing backups keep succeeding during rollout.
    """
    return bool(explicit_flag or getattr(args, "strict_permissions", False))


def format_missing_permission_guidance(
    permission: str,
    installation: dict[str, Any],
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> dict[str, Any]:
    """Build structured guidance with clickable GitHub deep links for a missing scope."""
    account = installation.get("account_login", "unknown")
    label = PERMISSION_LABELS.get(permission, f"{permission}: read")
    app_url = build_app_permissions_url(app_info, github_host)
    install_url = build_installation_url(installation, github_host)

    app_perms = (app_info or {}).get("permissions") if app_info else None
    if app_perms is not None:
        if has_permission(app_perms, permission):
            state = "installation_pending_approval"
            message = (
                f"Account '{account}' has not approved GitHub App permission "
                f"'{permission}: read' ({label}) yet. "
                f"Approve the permission update here: {install_url or '(open GitHub App installation settings)'}"
            )
        else:
            state = "app_missing_permission"
            app_slug = app_info.get("slug", "your GitHub App")
            message = (
                f"GitHub App '{app_slug}' does not request '{permission}: read' "
                f"({label}) yet. "
                f"Step 1: Add the permission on the App -> {app_url or '(open GitHub App settings)'}. "
                f"Step 2: Approve the update on '{account}' -> {install_url or '(open installation settings)'}"
            )
    else:
        state = "unknown_app_state"
        message = (
            f"Account '{account}' installation is missing GitHub App permission "
            f"'{permission}: read' ({label}). "
            f"Add it in your GitHub App permissions settings, then approve the update on "
            f"'{account}': {install_url or '(open installation settings)'}"
        )

    return {
        "account": account,
        "permission": permission,
        "state": state,
        "app_permissions_url": app_url,
        "installation_url": install_url,
        "message": message,
    }


def collect_plan_permission_warnings(
    backup_plan: list[dict[str, Any]],
    args: Any,
    *,
    app_info: dict[str, Any] | None = None,
    github_host: str = "github.com",
) -> list[dict[str, Any]]:
    """Return all missing-permission guidance entries for ``--dry-run`` reporting."""
    want_projects = getattr(args, "include_projects", False) or getattr(
        args, "include_everything", False
    )
    want_discussions = getattr(args, "include_discussions", False) or getattr(
        args, "include_everything", False
    )
    warnings: list[dict[str, Any]] = []
    for inst in backup_plan:
        perms = inst.get("permissions")
        if (
            want_projects
            and inst.get("account_type") == "Organization"
            and not has_permission(perms, "organization_projects")
        ):
            warnings.append(
                format_missing_permission_guidance(
                    "organization_projects",
                    inst,
                    app_info=app_info,
                    github_host=github_host,
                )
            )
        if want_discussions and not has_permission(perms, "discussions"):
            has_any_disc = any(
                r.get("has_discussions", True) for r in inst.get("repositories", [])
            )
            if has_any_disc:
                warnings.append(
                    format_missing_permission_guidance(
                        "discussions",
                        inst,
                        app_info=app_info,
                        github_host=github_host,
                    )
                )
    return warnings
