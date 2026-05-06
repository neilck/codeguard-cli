"""Rules command group for managing security rule versions."""

import sys
from pathlib import Path

import click

from ..config import get_upstream_config
from ..updater import (
    UpdateError,
    configure as configure_upstream,
    download_and_cache,
    get_cache_base,
    get_latest_rule_change_date,
    list_releases,
    read_metadata,
    resolve_version,
    use_version,
)


@click.group()
def rules():
    """Manage security rules from the upstream project-codeguard repo.

    Rules are cached in platform-specific locations:
    \b
    - macOS:   ~/Library/Caches/codeguard/rules/
    - Linux:   ~/.cache/codeguard/rules/
    - Windows: %LOCALAPPDATA%/codeguard/rules/

    Each version is stored in its own subdirectory (e.g. rules/v1.3.1/ or rules/main/).
    """
    owner, repo = get_upstream_config(Path.cwd())
    configure_upstream(owner, repo)


@rules.command()
@click.argument("version", default="latest", required=False)
def download(version: str):
    """Download and cache rules from the upstream repo.

    VERSION can be:
    \b
    - 'latest' (default): main branch — the actual latest rules
    - 'main': same as latest
    - 'v1.3.1', 'v1.3.0', etc.: frozen snapshot at that release date

    When downloading 'latest' or 'main', skips if rules have not changed
    since the last download.
    """
    try:
        resolved = resolve_version(version)

        # For main branch, skip if nothing has changed since last download
        if resolved == "main":
            latest_date = get_latest_rule_change_date("main")
            cached_info = read_metadata().get("versions", {}).get("main", {})
            last_download_date = cached_info.get("downloaded_at", "")[:10]

            if last_download_date and latest_date <= last_download_date:
                click.echo(
                    f"Rules have not been changed since last download {last_download_date}. No update required."
                )
                return

        click.echo(f"Downloading rules from {resolved}...", err=True)
        rules_dir = download_and_cache(resolved)
        click.echo(f"✓ Downloaded to {rules_dir}", err=True)
        click.echo(f"✓ Active rules set to {resolved}")
    except UpdateError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@rules.command()
@click.argument("version")
def use(version: str):
    """Switch to an already-downloaded version without re-downloading.

    VERSION must already be cached. Use 'codeguard rules list' to see
    which versions are available locally, or 'codeguard rules download VERSION'
    to download one first.
    """
    try:
        use_version(version)
        click.echo(f"✓ Active rules set to {version}")
    except UpdateError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@rules.command()
def clear():
    """Remove all cached rules and metadata from the local cache directory."""
    import shutil
    cache_dir = get_cache_base()
    if not cache_dir.exists():
        click.echo("Cache directory does not exist. Nothing to clear.")
        return
    click.echo(f"This will permanently delete: {cache_dir}")
    try:
        if not click.confirm("Proceed?", default=False):
            click.echo("Cancelled.")
            return
    except click.Abort:
        click.echo("\nCancelled.")
        return
    shutil.rmtree(cache_dir)
    click.echo(f"✓ Cleared {cache_dir}")


@rules.command("list")
def list_versions():
    """List available rule versions and local cache status."""
    try:
        releases = list_releases()
    except UpdateError as e:
        click.echo(f"Error fetching releases: {e}", err=True)
        releases = []

    meta = read_metadata()
    active = meta.get("active_version")
    cached_versions = meta.get("versions", {})

    latest_date = None
    try:
        latest_date = get_latest_rule_change_date("main")
    except UpdateError:
        pass

    cache_path = get_cache_base() / "rules"
    click.echo(f"Cache: {cache_path}\n")
    click.echo("Available versions:")

    # main
    main_info = cached_versions.get("main", {})
    main_markers = []
    if active == "main":
        main_markers.append("← current")
        download_date = main_info.get("downloaded_at", "")[:10]
        if download_date:
            if latest_date and latest_date <= download_date:
                main_markers.append("no changes since last download")
            else:
                main_markers.append(f"downloaded {download_date}")
    elif "main" in cached_versions:
        main_markers.append("cached")

    latest_str = f"latest — updated {latest_date}" if latest_date else "latest"
    marker_str = "  " + " | ".join(main_markers) if main_markers else ""
    click.echo(f"  main  ({latest_str}){marker_str}")

    # releases
    if releases:
        for r in releases:
            tag = r["tag_name"]
            tag_info = cached_versions.get(tag, {})
            # Show stored rules_date if cached, otherwise fall back to release published_at
            rules_date = tag_info.get("rules_date") or r["published_at"][:10]
            markers = []
            if tag == active:
                markers.append("← current")
            elif tag in cached_versions:
                markers.append("cached")
            marker_str = "  " + " | ".join(markers) if markers else ""
            click.echo(f"  {tag}  ({rules_date}){marker_str}")
    else:
        click.echo("  (no releases available)")

    click.echo()
    if active:
        version_info = active
        info = cached_versions.get(active, {})
        rules_date = info.get("rules_date")
        download_date = info.get("downloaded_at", "")[:10]
        if rules_date:
            version_info += f"  rules date: {rules_date}"
        if download_date:
            version_info += f"  downloaded: {download_date}"
        click.echo(f"Currently using: {version_info}")
    else:
        click.echo("Currently using: bundled (packaged with cli)")
