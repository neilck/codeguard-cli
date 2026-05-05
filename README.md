# Codeguard CLI
This CLI uses the security coding rules defined in [Project Codeguard](https://github.com/cosai-oasis/project-codeguard) and allows checking via a CLI.

While Project Codeguard’s primary mission is to enable AI-assisted development that generates code conforming to these rules from the start (the better approach), this CLI is designed to:
- validate existing code against the rules
- reduce token usage by running checks only when files are ready to commit

This approach is less robust than enforcing security by design during code generation, but it is more cost-efficient and deterministic—providing clear visibility into which files were evaluated against which rules.

Two workflows are supported:

- **`codeguard check`** — analyze changed files in a git repository (pre-commit)
- **`codeguard scan PATH`** — analyze every source file in a folder (audit, regardless of git state)

Both commands evaluate files against the Project CodeGuard security rules (3 always-apply tier-1 + 20 language-specific tier-0) and report pass/fail per rule with details for failures.

## Lack of Warranty
This project is 99% written by AI, and currently fails its own checks. In other words, its not secure and should never be deployed. Use entirely at your own risk.

## Installation

### Option 1: Using a Virtual Environment (Recommended)

```bash
# Create a virtual environment
python3 -m venv venv

# Activate it
source venv/bin/activate

# Upgrade pip (required for modern pyproject.toml support)
python3 -m pip install --upgrade pip

# Install the package
pip install -e .
```

### Option 2: Direct Installation (System Python)

```bash
python3 -m pip install -e . --user
```

This installs the package in editable mode, which means:
- The `codeguard` command becomes available
- Changes to the source code are immediately reflected without reinstalling
- Ideal for development and testing

**Note:** Virtual environments are recommended to avoid permission issues and keep dependencies isolated per project.

## Configuration (Required)

Create a `.codeguard.yaml` file in your project root. Use the example as a template:

```bash
cp .codeguard.yaml.example .codeguard.yaml
```

Then edit `.codeguard.yaml` with your LLM provider and credentials:

```yaml
llm:
  provider: anthropic              # anthropic | openai | google
  model: claude-haiku-4-5          # LLM model to use
  api_key: sk-ant-xxx              # Option 1: inline key
  # api_key_env: ANTHROPIC_API_KEY  # Option 2: read from environment variable
```

`.codeguard.yaml` is searched for in the current directory and walks up parent directories until found, so you can keep one config at the project root and run `codeguard` from any subdirectory.

**Important:** `.codeguard.yaml` is automatically in `.gitignore` to prevent committing API credentials. Use an environment variable (`api_key_env`) in CI/CD pipelines for safer credential management.

## Quick Start

### Set up an alias (recommended)

Add this to your `~/.zshrc` (or `~/.bash_profile` for bash):
```bash
alias codeguard='/Users/neil/Dev/codeguard-cli/venv/bin/codeguard'
```

Reload your shell:
```bash
source ~/.zshrc
```

Now run from anywhere:
```bash
codeguard check
codeguard scan /path/to/folder
```

### Or activate the virtual environment

```bash
cd /Users/neil/Dev/codeguard-cli
source venv/bin/activate
codeguard check
```

### Or run directly with Python

```bash
python3 -m codeguard.cli check
python3 -m codeguard.cli scan /path/to/folder
```

## Usage

### `codeguard check` — analyze changed files in a git repo

Run from anywhere inside a git repository. By default, all changed files (staged + unstaged + untracked) are analyzed.

```bash
# All changed files (default)
codeguard check

# Only staged files
codeguard check --staged

# Only unstaged + untracked files
codeguard check --unstaged
```

`--staged` and `--unstaged` are mutually exclusive.

### `codeguard scan PATH` — analyze all source files in a folder

Walk a folder and analyze every source file found, regardless of git state. Recursive by default.

```bash
# Recursive (default)
codeguard scan ./src

# Only top-level files in the folder
codeguard scan ./src --no-recursive

# Scan the entire current project
codeguard scan .
```

Common dependency / build directories are skipped automatically: `.git`, `node_modules`, `__pycache__`, `venv`, `.venv`, `dist`, `build`, `target`, `.cache`.

In scan mode, no diff is sent to the LLM — every file is reviewed in full.

### Common flags (both subcommands)

```bash
# Skip pre-check summary, confirmation prompt, and progress output (for CI/CD)
--silent

# Output format (default: text)
--format text
--format json
```

### Output redirection

Progress and prompts go to **stderr**; the final summary or JSON goes to **stdout**. This means you can pipe the result to a file without polluting it with progress output:

```bash
# Terminal shows activity; file contains only JSON
codeguard check --format json > results.json

# Fully silent CI/CD usage
codeguard check --silent --format json > results.json
codeguard scan . --silent --format json > results.json
```

## Output

Codeguard displays a multi-stage output (unless `--silent`):

### Stage 1: Pre-Check Summary (stderr)

Before making any LLM calls, codeguard shows:
- **Config file** — path to the `.codeguard.yaml` being used
- **Files to check** — source files that will be analyzed (with detected language)
- **Files to ignore** — non-source-code files that are skipped
- **Rules to apply** — always-apply tier-1 + language-specific tier-0
- **Confirmation prompt** — `Proceed with analysis? [Y/n]`

### Stage 2: Analysis Progress (stderr)

As each file is analyzed:
```
[1/3] Checking codeguard/cli.py [python]... 4/5 passed ❌
  ❌ codeguard-1-hardcoded-credentials [introduced by recent change]
     Line 42: hardcoded API key 'api_key = "sk-..."' added in this diff

[2/3] Checking config.py [python]... 5/5 passed ✓
```

The `[introduced by recent change]` marker appears for `check` mode when a failure relates to a diff hunk. In `scan` mode there is no diff, so this marker never appears.

### Stage 3: Summary or JSON (stdout)

After all files are analyzed, the final result is written to stdout:

**Text format (default):**
```
SUMMARY
============================================================

Total: 13/15 checks passed
Files with failures: 2/3
```

**JSON format:**
```bash
codeguard check --format json
codeguard scan ./src --format json
```

Returns a JSON object with:
- `timestamp` — ISO timestamp of the run (UTC)
- `parameters` — exact CLI parameters used
- `files.checked` — analyzed files with detected language
- `files.ignored` — non-source-code files skipped
- `rules.always_apply` — tier-1 rules used
- `rules.language_specific` — tier-0 rules by language
- `results` — per-file pass/fail counts and failure details

## Command Reference

```
Usage: codeguard [COMMAND] [OPTIONS]

Commands:
  check    Check changed files in the current git repository
  scan     Scan all source files in a folder (regardless of git state)

Run `codeguard COMMAND --help` for command-specific options.
```

### `codeguard check`

```
Usage: codeguard check [OPTIONS]

Options:
  --staged                Only check staged files (mutually exclusive with --unstaged)
  --unstaged              Only check unstaged + untracked files
  --silent                Skip prompts and progress output
  --format [text|json]    Output format (default: text)
  --help                  Show this help message
```

### `codeguard scan`

```
Usage: codeguard scan PATH [OPTIONS]

Arguments:
  PATH                    Folder to scan (required)

Options:
  --no-recursive          Only check top-level files (default: recursive)
  --silent                Skip prompts and progress output
  --format [text|json]    Output format (default: text)
  --help                  Show this help message
```

## How It Works

1. **Identify files**
   - `check`: git identifies staged, unstaged, and untracked files
   - `scan`: filesystem walk under the given folder, skipping common build/dependency dirs
2. **Filter source code** — skips non-code files (LICENSE, README, files without known extensions)
3. **Detect languages** — by file extension
4. **Select applicable rules** — always-apply (tier-1) on every file, language-specific (tier-0) only on matching languages
5. **Send to LLM** — file content (and diff, in `check` mode) plus applicable rules in a single call per file
6. **Parse results** — pass/fail per rule with details and (for `check`) change-relevance flags
7. **Report** — pre-check summary, per-file inline results, and final summary or JSON

## Features

- **Two clear workflows** — `check` for git-aware diffs, `scan` for folder audits
- **LLM-powered analysis** — Claude, GPT, or Gemini
- **Project CodeGuard rules** — 23 curated security rules (3 always-apply + 20 language-specific)
- **Smart file filtering** — automatically skips non-source-code files and common build/dependency dirs
- **Change-aware (in `check` mode)** — LLM sees both full content and diff, prioritises modified lines
- **Real-time progress on stderr** — final output on stdout means clean piping to files
- **Silent mode** — `--silent` for CI/CD usage with no prompts or progress
- **Multiple output formats** — text or JSON (with run timestamp + parameters)
- **Environment variable support** — `api_key_env` in `.codeguard.yaml` for secure credentials
- **Config search** — `.codeguard.yaml` is found by walking up from the working directory

## Requirements

- Python 3.8+
- Git repository (only for `codeguard check`; `codeguard scan` works on any folder)
- `.codeguard.yaml` config file with LLM provider settings
- API key for at least one of: Anthropic Claude, OpenAI GPT, or Google Gemini

## Development

### Updating After Repository Changes

If you're developing and the repository has been updated (dependencies changed):

```bash
# If using virtual environment, activate it first
source venv/bin/activate

# Reinstall to pick up any new or updated dependencies
python3 -m pip install -e .

# Or explicitly update dependencies from requirements.txt
python3 -m pip install -r requirements.txt
```

Since the package is installed in editable mode (`-e`), source code changes are automatically reflected. You only need to reinstall if `pyproject.toml` or `requirements.txt` have been modified.
