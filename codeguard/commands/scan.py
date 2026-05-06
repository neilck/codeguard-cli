"""Scan command for analyzing all source files in a directory."""

import sys
from pathlib import Path

import click

from ..config import ConfigError, load_config
from ..llm import get_provider
from ..rules import get_rules_dir, load_rules
from ..updater import configure as configure_upstream
from ..cli_helpers import walk_source_files, split_source_files, run_analysis, ensure_rules_current


@click.command()
@click.argument("path", type=click.Path(exists=True, file_okay=False, dir_okay=True))
@click.option("--no-recursive", is_flag=True, help="Only check top-level files")
@click.option("--silent", is_flag=True, help="Skip prompts and progress output")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text", help="Output format")
def scan(path: str, no_recursive: bool, silent: bool, fmt: str):
    """Scan all source files in a folder (regardless of git state)."""
    base = Path(path).resolve()

    # Load config and LLM provider (required)
    try:
        config, config_path, api_key = load_config(base)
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

    # Walk filesystem
    all_files = walk_source_files(base, recursive=not no_recursive)
    files_to_check, files_ignored = split_source_files(sorted(all_files))

    # Run analysis
    run_analysis(
        base_path=base,
        files_to_check=files_to_check,
        files_ignored=files_ignored,
        config_path=config_path,
        provider=provider,
        all_rules=all_rules,
        silent=silent,
        fmt=fmt,
        mode="scan",
        params={"command": "scan", "path": path, "no_recursive": no_recursive, "silent": silent, "format": fmt},
        get_diff_fn=lambda f: "",  # no diff in scan mode
        llm={"provider": config["provider"], "model": config["model"]},
    )
