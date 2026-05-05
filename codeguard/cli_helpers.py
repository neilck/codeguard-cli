"""Shared CLI helpers for analysis and output."""

import json
from datetime import datetime, timezone
from pathlib import Path

import click

from .rules import detect_file_language, select_rules_for_file


SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", "dist", "build", "target", ".cache"}


def ensure_rules_current(silent: bool) -> None:
    """Check rules state before running an analysis command.

    - If rules have never been downloaded: warn and recommend running
      'codeguard rules download', then continue with bundled rules.
    - If rules have been downloaded before: check for updates and
      download if rules have changed since the last download.
      Network errors are non-fatal — analysis continues with cached rules.
    """
    from .updater import (
        UpdateError,
        read_metadata,
        download_and_cache,
        get_latest_rule_change_date,
    )

    meta = read_metadata()
    versions = meta.get("versions", {})

    if not versions:
        # Download has never been run
        if not silent:
            click.echo(
                "Warning: rules have never been downloaded from the upstream repo.",
                err=True,
            )
            try:
                if click.confirm("Download latest rules now?", default=True, err=True):
                    click.echo("Downloading rules...", err=True)
                    download_and_cache("main")
                    click.echo("✓ Rules updated.", err=True)
                    return
            except click.Abort:
                pass
            click.echo("Continuing with bundled rules.", err=True)
        return

    # Download has been run — check if main has new changes
    try:
        latest_date = get_latest_rule_change_date("main")
        cached_info = versions.get("main", {})
        last_download_date = cached_info.get("downloaded_at", "")[:10]

        if last_download_date and latest_date <= last_download_date:
            return  # Already up to date, no output needed

        if not silent:
            click.echo("Updating rules...", err=True)
        download_and_cache("main")
        if not silent:
            click.echo(f"✓ Rules updated to main ({latest_date})", err=True)

    except UpdateError:
        # Network or API failure — continue silently with whatever is cached
        pass


def walk_source_files(base: Path, recursive: bool) -> list[str]:
    """Walk a folder and return relative paths to all source files.

    Skips common build/dependency directories. Returns paths relative to base.
    If not recursive, only direct children.
    """
    source_files = []

    def walk(current: Path, depth: int = 0) -> None:
        try:
            for entry in sorted(current.iterdir()):
                if entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    if entry.name in SKIP_DIRS:
                        continue
                    if recursive or depth == 0:
                        walk(entry, depth + 1)
                elif entry.is_file():
                    rel_path = entry.relative_to(base)
                    from .rules import is_source_code_file
                    if is_source_code_file(str(rel_path)):
                        source_files.append(str(rel_path))
        except (PermissionError, OSError):
            pass

    walk(base)
    return source_files


def split_source_files(filenames: list[str]) -> tuple[list[str], list[str]]:
    """Split filenames into source code and ignored files."""
    from .rules import is_source_code_file
    to_check = []
    ignored = []
    for filename in filenames:
        if is_source_code_file(filename):
            to_check.append(filename)
        else:
            ignored.append(filename)
    return to_check, ignored


def diff_for_changed_file(path: Path, filename: str, changed: dict) -> str:
    """Get diff for a changed file, or synthesize for untracked files."""
    from .git import is_file_tracked, get_file_diff
    is_staged = filename in changed["staged"]
    is_tracked = is_file_tracked(path, filename)
    if is_tracked:
        return get_file_diff(path, filename, is_staged)
    else:
        # For untracked files, show as all additions
        file_path = path / filename
        content = file_path.read_text(encoding="utf-8", errors="replace")
        return f"--- /dev/null\n+++ {filename}\n" + "\n".join(f"+{line}" for line in content.split("\n"))


def run_analysis(
    base_path: Path,
    files_to_check: list[str],
    files_ignored: list[str],
    config_path: Path,
    provider,
    all_rules,
    silent: bool,
    fmt: str,
    mode: str,
    params: dict,
    get_diff_fn,
) -> None:
    """Run the analysis loop and output results."""
    from .checker import check_file
    from .rules import get_rules_source_label, get_rules_info

    run_timestamp = datetime.now(timezone.utc).isoformat()
    rules_version, rules_date = get_rules_info()

    always_apply_rules = [r for r in all_rules if r.always_apply]
    language_specific_rules = [r for r in all_rules if not r.always_apply]

    # Display rules source (unless --silent)
    if not silent:
        rules_label = get_rules_source_label()
        click.echo(f"Rules: {rules_label}", err=True)

    # Display pre-check summary (unless --silent)
    if not silent:
        click.echo("", err=True)
        click.echo("=" * 60, err=True)
        click.echo("PRE-CHECK SUMMARY", err=True)
        click.echo("=" * 60, err=True)

        click.echo(f"\nConfig file: {config_path.relative_to(Path.cwd()) if config_path.is_relative_to(Path.cwd()) else config_path}", err=True)

        # Show files to check
        click.echo(f"\nFiles to check ({len(files_to_check)}):", err=True)
        if files_to_check:
            for filename in files_to_check:
                language = detect_file_language(filename)
                lang_str = f" [{language}]" if language else " [unknown]"
                click.echo(f"  ✓ {filename}{lang_str}", err=True)
        else:
            click.echo("  (none)", err=True)

        # Show files to ignore
        if files_ignored:
            click.echo(f"\nFiles to ignore - non-source-code ({len(files_ignored)}):", err=True)
            for filename in files_ignored:
                click.echo(f"  ✗ {filename}", err=True)

        # Show rules to apply
        click.echo(f"\nRules to apply ({len(always_apply_rules) + len(language_specific_rules)}):", err=True)
        click.echo(f"  Always-apply (tier-1): {len(always_apply_rules)}", err=True)
        for rule in always_apply_rules:
            click.echo(f"    - {rule.rule_id}", err=True)

        # Group language-specific rules by language
        rules_by_lang = {}
        for filename in files_to_check:
            language = detect_file_language(filename)
            if language:
                if language not in rules_by_lang:
                    rules_by_lang[language] = set()
                for rule in language_specific_rules:
                    if language in rule.languages:
                        rules_by_lang[language].add(rule.rule_id)

        if rules_by_lang:
            click.echo(f"  Language-specific (tier-0):", err=True)
            for lang in sorted(rules_by_lang.keys()):
                click.echo(f"    {lang}: {len(rules_by_lang[lang])} rule(s)", err=True)
                for rule_id in sorted(rules_by_lang[lang]):
                    click.echo(f"      - {rule_id}", err=True)

        click.echo("=" * 60, err=True)

        # Confirm before making LLM calls
        import sys
        if files_to_check:
            if not click.confirm("\nProceed with analysis?", default=True, err=True):
                click.echo("Cancelled.", err=True)
                sys.exit(0)
        else:
            click.echo("\nNo source code files to check.", err=True)
            sys.exit(0)
    else:
        # Silent mode: skip empty check
        import sys
        if not files_to_check:
            sys.exit(0)

    # Check each file
    check_results = []
    analysis_header = "ANALYZING CHANGED FILES" if mode == "check" else "ANALYZING FOLDER"
    if not silent:
        click.echo("\n" + "=" * 60, err=True)
        click.echo(analysis_header, err=True)
        click.echo("=" * 60, err=True)

    for idx, filename in enumerate(files_to_check, 1):
        try:
            language = detect_file_language(filename)
            lang_str = f" [{language}]" if language else ""
            if not silent:
                click.echo(f"\n[{idx}/{len(files_to_check)}] Checking {filename}{lang_str}...", nl=False, err=True)

            # Read file content
            file_path = base_path / filename
            if not file_path.exists():
                click.echo(" ERROR: File not found", err=True)
                continue
            content = file_path.read_text(encoding="utf-8", errors="replace")

            # Get diff via callback
            diff = get_diff_fn(filename)

            # Detect language and select rules
            selected_rules = select_rules_for_file(all_rules, language)

            # Check the file
            result = check_file(provider, filename, content, diff, language, selected_rules)
            check_results.append(result)

            # Show result for this file with inline failures (unless --silent)
            if not silent:
                status = f"{result.passed_count}/{len(result.results)} passed"
                if result.failed_count > 0:
                    click.echo(f" {status} ❌", err=True)
                    for failure in result.failures:
                        marker = " [introduced by recent change]" if failure.related_to_change else ""
                        click.echo(f"    ❌ {failure.rule_id}{marker}", err=True)
                        for line in failure.details.split("\n"):
                            if line.strip():
                                click.echo(f"       {line}", err=True)
                else:
                    click.echo(f" {status} ✓", err=True)
        except Exception as e:
            click.echo(f" ERROR: {e}", err=True)

    if not silent:
        click.echo("\n" + "=" * 60, err=True)

    # Output results
    if fmt == "json":
        output_json(check_results, files_ignored, always_apply_rules, language_specific_rules, all_rules, run_timestamp, params, rules_version, rules_date)
    else:
        output_text(check_results, files_ignored, always_apply_rules, language_specific_rules, rules_version, rules_date)


def output_text(check_results, files_ignored, always_apply_rules, language_specific_rules, rules_version=None, rules_date=None):
    """Print summary after analysis completes."""
    total_passed = sum(r.passed_count for r in check_results)
    total_failed = sum(r.failed_count for r in check_results)
    total_checks = total_passed + total_failed

    click.echo("\nSUMMARY")
    click.echo("=" * 60)

    if rules_version:
        rules_str = rules_version
        if rules_date:
            rules_str += f"  rules date: {rules_date}"
        click.echo(f"Rules version: {rules_str}")

    click.echo(f"\nTotal: {total_passed}/{total_checks} checks passed")

    if total_failed > 0:
        failed_files = sum(1 for r in check_results if r.failed_count > 0)
        click.echo(f"Files with failures: {failed_files}/{len(check_results)}")
    else:
        click.echo(f"\n✓ All checks passed!")


def output_json(check_results, files_ignored, always_apply_rules, language_specific_rules, all_rules, run_timestamp, params, rules_version=None, rules_date=None):
    """Print results as JSON."""
    # Group language-specific rules by language
    rules_by_lang = {}
    for result in check_results:
        if result.language:
            if result.language not in rules_by_lang:
                rules_by_lang[result.language] = []
            for rule in language_specific_rules:
                if result.language in rule.languages and rule.rule_id not in rules_by_lang[result.language]:
                    rules_by_lang[result.language].append(rule.rule_id)

    output = {
        "timestamp": run_timestamp,
        "parameters": params,
        "rules": {
            "version": rules_version or "bundled",
            "rules_date": rules_date,
        },
        "files": {
            "checked": [{"path": r.filename, "language": r.language} for r in check_results],
            "ignored": files_ignored,
        },
        "rules": {
            "always_apply": [r.rule_id for r in always_apply_rules],
            "language_specific": {lang: sorted(rules) for lang, rules in rules_by_lang.items()},
        },
        "results": [
            {
                "file": result.filename,
                "language": result.language,
                "passed": result.passed_count,
                "failed": result.failed_count,
                "rules_checked": result.rules_checked,
                "failures": [
                    {
                        "rule_id": f.rule_id,
                        "details": f.details,
                        "related_to_change": f.related_to_change,
                    }
                    for f in result.failures
                ],
            }
            for result in check_results
        ],
    }
    click.echo(json.dumps(output, indent=2))
