"""Recheck command — re-run analysis from a previously saved JSON results file."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import click

from ..checker import FileCheckResult, RuleResult, check_file
from ..cli_helpers import SCHEMA_VERSION, compute_file_hash, ensure_rules_current, output_json, output_text
from ..config import ConfigError, load_config
from ..llm import get_provider
from ..rules import detect_file_language, get_rules_dir, get_rules_info, load_rules, select_rules_for_file
from ..updater import configure as configure_upstream


SUPPORTED_SCHEMA_VERSIONS = {"1.0"}


def _resolve_file_path(filename: str, candidates: List[Path]) -> Optional[Path]:
    """Try each candidate base directory and return the first that resolves."""
    for base in candidates:
        if base is None:
            continue
        resolved = base / filename
        if resolved.exists():
            return resolved
    return None


def _reconstruct_result(entry: dict, current_hash: str) -> FileCheckResult:
    """Rebuild a FileCheckResult from a JSON result entry without re-checking."""
    failures_ids = {f["rule_id"] for f in entry.get("failures", [])}
    rule_results = []

    for rule_id in entry.get("rules_checked", []):
        if rule_id in failures_ids:
            failure = next(f for f in entry["failures"] if f["rule_id"] == rule_id)
            rule_results.append(RuleResult(
                rule_id=rule_id,
                passed=False,
                details=failure.get("details", ""),
                related_to_change=failure.get("related_to_change", False),
            ))
        else:
            rule_results.append(RuleResult(rule_id=rule_id, passed=True))

    return FileCheckResult(
        filename=entry["file"],
        language=entry.get("language"),
        rules_checked=entry.get("rules_checked", []),
        results=rule_results,
        file_hash=current_hash,
    )


@click.command()
@click.argument("results_json", type=click.Path(exists=True, dir_okay=False))
@click.option("--force", is_flag=True, help="Re-check all files regardless of stored hash")
@click.option("--silent", is_flag=True, help="Skip progress output")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text",
              help="Output format (default: text)")
def recheck(results_json: str, force: bool, silent: bool, fmt: str):
    """Re-run analysis from a previously saved JSON results file.

    Skips files whose content hash matches the stored hash (file unchanged).
    Use --force to re-check all files regardless.

    The output JSON is in the same format as check/scan and can be used as
    input to recheck again.
    """
    json_path = Path(results_json).resolve()

    # Load and validate source JSON
    try:
        source_data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as e:
        click.echo(f"Error reading {results_json}: {e}", err=True)
        sys.exit(1)

    schema_version = source_data.get("schema_version")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        if schema_version:
            click.echo(
                f"Error: {results_json} uses schema version '{schema_version}' "
                f"which is not supported. Supported versions: {sorted(SUPPORTED_SCHEMA_VERSIONS)}",
                err=True,
            )
        else:
            click.echo(
                f"Error: {results_json} has no schema_version. "
                f"Re-generate it with a current version of codeguard.",
                err=True,
            )
        sys.exit(1)

    source_timestamp = source_data.get("timestamp", "")
    source_rules_version = source_data.get("rules", {}).get("version", "unknown")
    stored_base_path = source_data.get("base_path")

    # Build candidate base directories for resolving file paths (in priority order)
    candidates = [
        Path(stored_base_path) if stored_base_path else None,
        json_path.parent,
        Path.cwd(),
    ]

    # Locate config — walk up from stored base path, then JSON dir, then cwd
    config_base = next(
        (c for c in candidates if c is not None and c.exists()), Path.cwd()
    )

    try:
        config, config_path, api_key = load_config(config_base)
        provider = get_provider(config, api_key)
        configure_upstream(config["upstream_owner"], config["upstream_repo"])
    except ConfigError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except (ImportError, ValueError) as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    ensure_rules_current(silent)

    try:
        rules_dir = get_rules_dir()
        all_rules = load_rules(rules_dir)
    except Exception as e:
        click.echo(f"Error loading rules: {e}", err=True)
        sys.exit(1)

    # Process each file from source results
    check_results = []
    files_rechecked = 0
    files_skipped = 0
    files_missing = 0
    run_timestamp = datetime.now(timezone.utc).isoformat()

    if not silent:
        click.echo("", err=True)
        click.echo("=" * 60, err=True)
        click.echo("RECHECK", err=True)
        click.echo("=" * 60, err=True)

    for entry in source_data.get("results", []):
        filename = entry["file"]
        stored_hash = entry.get("file_hash")

        file_path = _resolve_file_path(filename, candidates)
        if file_path is None:
            if not silent:
                click.echo(f"  WARNING: {filename} not found — skipping", err=True)
            files_missing += 1
            continue

        content = file_path.read_text(encoding="utf-8", errors="replace")
        current_hash = compute_file_hash(content)

        if not force and stored_hash and current_hash == stored_hash:
            result = _reconstruct_result(entry, current_hash)
            check_results.append(result)
            files_skipped += 1
            if not silent:
                click.echo(f"  [unchanged] {filename}", err=True)
            continue

        # Re-run LLM analysis
        if not silent:
            reason = "forced" if force and stored_hash and current_hash == stored_hash else "changed"
            click.echo(f"  [re-checking — {reason}] {filename}...", nl=False, err=True)

        language = detect_file_language(filename)
        selected_rules = select_rules_for_file(all_rules, language)
        result = check_file(provider, filename, content, diff="", language=language, rules=selected_rules)
        result.file_hash = current_hash
        check_results.append(result)
        files_rechecked += 1

        if not silent:
            status = f"{result.passed_count}/{len(result.results)} passed"
            if result.failed_count > 0:
                click.echo(f" {status} ❌", err=True)
                for failure in result.failures:
                    click.echo(f"    ❌ {failure.rule_id}", err=True)
                    for line in failure.details.split("\n"):
                        if line.strip():
                            click.echo(f"       {line}", err=True)
            else:
                click.echo(f" {status} ✓", err=True)

    if not silent:
        click.echo("=" * 60, err=True)

    recheck_meta = {
        "source_file": str(json_path),
        "source_timestamp": source_timestamp,
        "source_rules_version": source_rules_version,
        "files_rechecked": files_rechecked,
        "files_skipped_unchanged": files_skipped,
        "files_missing": files_missing,
        "force": force,
    }

    rules_version, rules_date = get_rules_info()
    always_apply_rules = [r for r in all_rules if r.always_apply]
    language_specific_rules = [r for r in all_rules if not r.always_apply]

    if fmt == "json":
        output_json(
            check_results, [], always_apply_rules, language_specific_rules, all_rules,
            run_timestamp,
            params={"command": "recheck", "source": str(json_path), "force": force,
                    "silent": silent, "format": fmt},
            rules_version=rules_version,
            rules_date=rules_date,
            base_path=config_base,
            recheck_meta=recheck_meta,
            llm={"provider": config["provider"], "model": config["model"]},
        )
    else:
        output_text(
            check_results, [], always_apply_rules, language_specific_rules,
            rules_version=rules_version,
            rules_date=rules_date,
            recheck_meta=recheck_meta,
        )
