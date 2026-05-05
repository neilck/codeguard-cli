"""Command-line interface for codeguard."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import click

from .checker import FileCheckResult, check_file
from .config import ConfigError, load_config
from .git import (
    GitError,
    get_all_changed_files,
    get_file_diff,
    is_file_tracked,
    is_github_repo,
    is_git_repo,
)
from .llm import get_provider
from .rules import (
    detect_file_language,
    get_rules_dir,
    is_source_code_file,
    load_rules,
    select_rules_for_file,
)


# Skip common dependency / build directories when walking the filesystem
SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", "dist", "build", "target", ".cache"}


def _walk_source_files(base: Path, recursive: bool) -> list[str]:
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
                    if is_source_code_file(str(rel_path)):
                        source_files.append(str(rel_path))
        except (PermissionError, OSError):
            pass

    walk(base)
    return source_files


def _split_source_files(filenames: list[str]) -> tuple[list[str], list[str]]:
    """Split filenames into source code and ignored files."""
    to_check = []
    ignored = []
    for filename in filenames:
        if is_source_code_file(filename):
            to_check.append(filename)
        else:
            ignored.append(filename)
    return to_check, ignored


def _diff_for_changed_file(path: Path, filename: str, changed: dict) -> str:
    """Get diff for a changed file, or synthesize for untracked files."""
    is_staged = filename in changed["staged"]
    is_tracked = is_file_tracked(path, filename)
    if is_tracked:
        return get_file_diff(path, filename, is_staged)
    else:
        # For untracked files, show as all additions
        file_path = path / filename
        content = file_path.read_text(encoding="utf-8", errors="replace")
        return f"--- /dev/null\n+++ {filename}\n" + "\n".join(f"+{line}" for line in content.split("\n"))


def _run_analysis(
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
    run_timestamp = datetime.now(timezone.utc).isoformat()

    always_apply_rules = [r for r in all_rules if r.always_apply]
    language_specific_rules = [r for r in all_rules if not r.always_apply]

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
        if files_to_check:
            if not click.confirm("\nProceed with analysis?", default=True, err=True):
                click.echo("Cancelled.", err=True)
                sys.exit(0)
        else:
            click.echo("\nNo source code files to check.", err=True)
            sys.exit(0)
    else:
        # Silent mode: skip empty check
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
        _output_json(check_results, files_ignored, always_apply_rules, language_specific_rules, all_rules, run_timestamp, params)
    else:
        _output_text(check_results, files_ignored, always_apply_rules, language_specific_rules)


@click.group()
def cli():
    """CodeGuard: LLM-powered security rule checking."""
    pass


@cli.command()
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
        config, config_path = load_config(path)
        provider = get_provider(config)
    except ConfigError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except (ImportError, ValueError) as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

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

    files_to_check, files_ignored = _split_source_files(sorted(all_files))

    # Run analysis
    _run_analysis(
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
        get_diff_fn=lambda f: _diff_for_changed_file(path, f, changed),
    )


@cli.command()
@click.argument("path", type=click.Path(exists=True, file_okay=False, dir_okay=True))
@click.option("--no-recursive", is_flag=True, help="Only check top-level files")
@click.option("--silent", is_flag=True, help="Skip prompts and progress output")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text", help="Output format")
def scan(path: str, no_recursive: bool, silent: bool, fmt: str):
    """Scan all source files in a folder (regardless of git state)."""
    base = Path(path).resolve()

    # Load config and LLM provider (required)
    try:
        config, config_path = load_config(base)
        provider = get_provider(config)
    except ConfigError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    except (ImportError, ValueError) as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)

    # Load rules
    try:
        rules_dir = get_rules_dir()
        all_rules = load_rules(rules_dir)
    except Exception as e:
        click.echo(f"Error loading rules: {e}", err=True)
        sys.exit(1)

    # Walk filesystem
    all_files = _walk_source_files(base, recursive=not no_recursive)
    files_to_check, files_ignored = _split_source_files(sorted(all_files))

    # Run analysis
    _run_analysis(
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
    )


def _output_text(check_results, files_ignored, always_apply_rules, language_specific_rules):
    """Print summary after analysis completes."""
    total_passed = sum(r.passed_count for r in check_results)
    total_failed = sum(r.failed_count for r in check_results)
    total_checks = total_passed + total_failed

    click.echo("\nSUMMARY")
    click.echo("=" * 60)
    click.echo(f"\nTotal: {total_passed}/{total_checks} checks passed")

    if total_failed > 0:
        failed_files = sum(1 for r in check_results if r.failed_count > 0)
        click.echo(f"Files with failures: {failed_files}/{len(check_results)}")
    else:
        click.echo(f"\n✓ All checks passed!")


def _output_json(check_results, files_ignored, always_apply_rules, language_specific_rules, all_rules, run_timestamp, params):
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


if __name__ == "__main__":
    cli()
