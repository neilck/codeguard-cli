"""Check command for analyzing changed files in a git repository."""

import sys
from pathlib import Path

import click

from ..config import ConfigError, load_config
from ..git import GitError, get_all_changed_files, is_git_repo, is_github_repo
from ..llm import get_provider
from ..rules import get_rules_dir, load_rules
from ..updater import configure as configure_upstream
from ..cli_helpers import split_source_files, diff_for_changed_file, run_analysis, ensure_rules_current


@click.command()
@click.option("--staged", is_flag=True, help="Only check staged files")
@click.option("--unstaged", is_flag=True, help="Only check unstaged + untracked files")
@click.option("--silent", is_flag=True, help="Skip prompts and progress output")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text", help="Output format")
def check(staged: bool, unstaged: bool, silent: bool, fmt: str):
    """Check changed files in the current git repository."""
    if staged and unstaged:
        click.echo("Error: --staged and --unstaged are mutually exclusive", err=True)
        sys.exit(1)

    path = Path.cwd()

    if not is_git_repo(path):
        click.echo(f"Error: {path} is not a git repository", err=True)
        sys.exit(1)

    if not is_github_repo(path):
        click.echo(
            f"Warning: {path} does not appear to have a GitHub remote",
            err=True,
        )

    try:
        changed = get_all_changed_files(path)
    except GitError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    # Load config and LLM provider (required)
    try:
        config, config_path, api_key = load_config(path)
        provider = get_provider(config, api_key)
        configure_upstream(config["upstream_owner"], config["upstream_repo"])
    except ConfigError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except (ImportError, ValueError) as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    # Ensure rules are current before analysis
    ensure_rules_current(silent)

    # Load rules
    try:
        rules_dir = get_rules_dir()
        all_rules = load_rules(rules_dir)
    except Exception as e:
        click.echo(f"Error loading rules: {e}", err=True)
        sys.exit(1)

    # Filter files based on staged/unstaged flags
    if staged:
        all_files = changed["staged"]
    elif unstaged:
        all_files = changed["unstaged"] | changed["untracked"]
    else:
        all_files = changed["staged"] | changed["unstaged"] | changed["untracked"]

    files_to_check, files_ignored = split_source_files(sorted(all_files))

    # Run analysis
    run_analysis(
        base_path=path,
        files_to_check=files_to_check,
        files_ignored=files_ignored,
        config_path=config_path,
        provider=provider,
        all_rules=all_rules,
        silent=silent,
        fmt=fmt,
        mode="check",
        params={"command": "check", "staged": staged, "unstaged": unstaged, "silent": silent, "format": fmt},
        get_diff_fn=lambda f: diff_for_changed_file(path, f, changed),
        llm={"provider": config["provider"], "model": config["model"]},
    )
