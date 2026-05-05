"""Rule discovery, parsing, language detection, and selection."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import yaml


# Master mapping of languages to file extensions
# Only includes executable languages / languages that can contain executable scripts
# (excludes markup, config, documentation formats like markdown, YAML, XML, HTML, LaTeX)
LANGUAGE_TO_EXTENSIONS = {
    "apex": [".cls", ".trigger"],
    "python": [".py", ".pyx", ".pyi"],
    "javascript": [".js", ".jsx", ".mjs"],
    "typescript": [".ts", ".tsx"],
    "java": [".java"],
    "c": [".c", ".h"],
    "cpp": [".cpp", ".hpp", ".cc", ".cxx"],
    "c++": [".cpp", ".hpp", ".cc", ".cxx"],
    "go": [".go"],
    "rust": [".rs"],
    "ruby": [".rb"],
    "php": [".php"],
    "swift": [".swift"],
    "kotlin": [".kt", ".kts"],
    "scala": [".scala"],
    "r": [".r", ".R"],
    "matlab": [".m"],
    "julia": [".jl"],
    "dart": [".dart"],
    "lua": [".lua"],
    "perl": [".pl", ".pm"],
    "shell": [".sh", ".bash"],
    "powershell": [".ps1"],
    "fsharp": [".fs", ".fsx"],
    "clojure": [".clj", ".cljs"],
    "elixir": [".ex", ".exs"],
    "erlang": [".erl", ".hrl"],
    "ocaml": [".ml", ".mli"],
    "nim": [".nim"],
    "vlang": [".v"],
    "zig": [".zig"],
    "d": [".d"],
    "solidity": [".sol"],
    "vyper": [".vy"],
    "cairo": [".cairo"],
    "sway": [".sway"],
    "docker": ["Dockerfile*", "docker-compose*", ".dockerfile"],
    "vue": [".vue"],
    "svelte": [".svelte"],
    "astro": [".astro"],
    "elm": [".elm"],
    "purescript": [".purs"],
    "verilog": [".v"],
    "vhdl": [".vhd", ".vhdl"],
    "cuda": [".cu", ".cuh"],
    "opencl": [".cl"],
    "glsl": [".glsl", ".vert", ".frag"],
    "hlsl": [".hlsl"],
    "wgsl": [".wgsl"],
    "sql": [".sql", ".ddl", ".dml"],
}

# Build reverse mapping
EXTENSION_TO_LANGUAGE = {}
for lang, exts in LANGUAGE_TO_EXTENSIONS.items():
    for ext in exts:
        if ext not in EXTENSION_TO_LANGUAGE:
            EXTENSION_TO_LANGUAGE[ext] = lang


@dataclass
class Rule:
    """A security rule loaded from a markdown file with YAML frontmatter."""

    rule_id: str
    description: str
    languages: List[str] = field(default_factory=list)
    always_apply: bool = False
    content: str = ""
    severity: str = "warning"


class RulesError(Exception):
    """Raised when rules cannot be loaded or parsed."""
    pass


def get_rules_dir() -> Path:
    """Locate rules directory, preferring cached over bundled.

    Priority:
    1. If ~/.cache/codeguard/rules/{active_version}/ exists with rules, use it
    2. Otherwise use bundled rules at project_root/rules/
    """
    try:
        from .updater import read_metadata, get_cached_rules_dir
        meta = read_metadata()
        active = meta.get("active_version")
        if active:
            cached = get_cached_rules_dir(active)
            if cached.exists() and any(cached.glob("codeguard-*.md")):
                return cached
    except Exception:
        pass
    return Path(__file__).resolve().parent.parent / "rules"


def get_rules_source_label() -> str:
    """Return a human-readable label for the current rules source.

    Examples: "main (rules date: 2026-04-30)", "v1.3.1 (rules date: 2026-01-29)", "bundled"
    """
    version, rules_date = get_rules_info()
    if version == "bundled":
        return "bundled"
    if rules_date:
        return f"{version} (rules date: {rules_date})"
    return version


def get_rules_info() -> tuple:
    """Return (version, rules_date) for the current rules source.

    Returns ("bundled", None) if using bundled rules.
    """
    try:
        from .updater import read_metadata, get_cached_rules_dir
        meta = read_metadata()
        active = meta.get("active_version")
        if active:
            cached = get_cached_rules_dir(active)
            if cached.exists() and any(cached.glob("codeguard-*.md")):
                rules_date = meta.get("versions", {}).get(active, {}).get("rules_date")
                return active, rules_date
    except Exception:
        pass
    return "bundled", None


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split YAML frontmatter from markdown body.

    Returns (frontmatter_dict, body_str). If no frontmatter is found,
    returns ({}, text).
    """
    if not text.startswith("---"):
        return {}, text

    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text

    try:
        frontmatter = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}, text

    body = parts[2].lstrip("\n")
    return frontmatter, body


def load_rules(rules_dir: Path) -> List[Rule]:
    """Load and parse all codeguard-*.md files from the rules directory."""
    if not rules_dir.exists():
        raise RulesError(f"Rules directory not found: {rules_dir}")

    rules = []
    for path in sorted(rules_dir.glob("codeguard-*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise RulesError(f"Failed to read {path}: {e}") from e

        frontmatter, body = _parse_frontmatter(text)
        rule_id = path.stem
        always_apply = bool(frontmatter.get("alwaysApply", False))

        # Tier-1 rules are always_apply (errors); tier-0 are language-specific (warnings)
        severity = "error" if rule_id.startswith("codeguard-1-") else "warning"

        rules.append(Rule(
            rule_id=rule_id,
            description=frontmatter.get("description", ""),
            languages=frontmatter.get("languages") or [],
            always_apply=always_apply,
            content=body,
            severity=severity,
        ))

    return rules


def detect_file_language(filename: str) -> Optional[str]:
    """Detect the programming language of a file based on its extension."""
    path = Path(filename)
    suffix = path.suffix.lower()

    # Direct extension match
    if suffix in EXTENSION_TO_LANGUAGE:
        return EXTENSION_TO_LANGUAGE[suffix]

    # Special filenames (e.g., Dockerfile)
    name_lower = path.name.lower()
    if name_lower.startswith("dockerfile"):
        return "docker"

    return None


def select_rules_for_file(all_rules: List[Rule], language: Optional[str]) -> List[Rule]:
    """Select rules that apply to a file with the given language.

    - All `always_apply` (tier-1) rules are always included
    - Tier-0 rules are included only if `language` is in the rule's languages list
    - If language is None, only tier-1 rules are returned
    """
    selected = []
    for rule in all_rules:
        if rule.always_apply:
            selected.append(rule)
        elif language and language in rule.languages:
            selected.append(rule)
    return selected


def is_source_code_file(filename: str) -> bool:
    """Check if a file is a source code file worth analyzing.

    Returns False for non-code files like license, readme, config files
    (unless they have a known language extension).
    """
    path = Path(filename)
    name_lower = path.name.lower()
    suffix_lower = path.suffix.lower()

    # Known non-code files to skip
    non_code_names = {
        "license", "license.md", "license.txt",
        "changelog", "changelog.md",
        "contributors", "contributors.md",
        ".gitignore", ".dockerignore",
        "makefile", "dockerfile",  # These are actually code but have special handling
    }

    if name_lower in non_code_names:
        return False

    # If it has a recognized language extension, it's source code
    if suffix_lower in EXTENSION_TO_LANGUAGE:
        return True

    # If it matches a docker/special pattern that we recognize, it's code
    if name_lower.startswith("dockerfile"):
        return True

    # Everything else without a recognized extension is not source code
    return False
