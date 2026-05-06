"""Rule update and caching logic for codeguard-cli."""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

GITHUB_API_BASE = "https://api.github.com"
GITHUB_RAW_BASE = "https://raw.githubusercontent.com"
UPSTREAM_OWNER = "cosai-oasis"
UPSTREAM_REPO = "project-codeguard"


def configure(owner: str, repo: str) -> None:
    """Override the upstream GitHub owner and repo used for rule fetching."""
    global UPSTREAM_OWNER, UPSTREAM_REPO
    UPSTREAM_OWNER = owner
    UPSTREAM_REPO = repo


class UpdateError(Exception):
    """Raised for all update-rules failures."""

    pass


def get_cache_base() -> Path:
    """Get the platform-appropriate cache base directory."""
    if sys.platform == "darwin":
        # macOS: ~/Library/Caches
        base = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        # Windows: %LOCALAPPDATA%
        base = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        )
    else:
        # Linux/Unix: $XDG_CACHE_HOME or ~/.cache
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "codeguard"


def get_cached_rules_dir(version: str) -> Path:
    """Get the directory where rules for a specific version would be cached."""
    return get_cache_base() / "rules" / version


def get_metadata_path() -> Path:
    """Get the path to the metadata.json file."""
    return get_cache_base() / "metadata.json"


def read_metadata() -> Dict[str, Any]:
    """Read metadata.json; return empty dict on any error."""
    try:
        path = get_metadata_path()
        if path.exists():
            with open(path, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def write_metadata(data: Dict[str, Any]) -> None:
    """Atomically write metadata.json using temp file + rename."""
    path = get_metadata_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp_path = path.with_suffix(".json.tmp")
    with open(tmp_path, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, path)


def _api_get(url: str) -> Union[Dict[str, Any], List[Any]]:
    """
    Make a GET request to a GitHub API URL.

    Respects GITHUB_TOKEN env var for auth.
    Returns parsed JSON.
    Raises UpdateError on any HTTP error.
    """
    headers = {"User-Agent": "codeguard-cli"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise UpdateError(
                "GitHub API rate limit exceeded. Set GITHUB_TOKEN to increase limit."
            )
        elif e.code == 404:
            raise UpdateError(f"Not found: {url}")
        else:
            raise UpdateError(f"HTTP {e.code}: {e.reason}")
    except urllib.error.URLError as e:
        raise UpdateError(f"Network error: {e.reason}")
    except Exception as e:
        raise UpdateError(f"Failed to fetch {url}: {e}")


def list_releases() -> List[Dict[str, str]]:
    """
    Fetch list of releases from upstream repo.

    Returns list of dicts with 'tag_name' and 'published_at' keys,
    sorted newest-first.
    """
    url = f"{GITHUB_API_BASE}/repos/{UPSTREAM_OWNER}/{UPSTREAM_REPO}/releases"
    data = _api_get(url)
    if not isinstance(data, list):
        raise UpdateError("Unexpected response format from GitHub API")
    if not data:
        raise UpdateError("No releases found in upstream repository")

    return [
        {"tag_name": r["tag_name"], "published_at": r["published_at"]}
        for r in data
    ]


def get_latest_rule_change_date(branch: str = "main") -> str:
    """
    Get the date of the most recent commit that modified any rule file.

    Returns ISO8601 date string (YYYY-MM-DD format).
    Raises UpdateError if unable to fetch commit history.
    """
    # Try both possible paths (newer and older repo structures)
    for rules_path in ["sources/rules/core", "sources/core"]:
        url = (
            f"{GITHUB_API_BASE}/repos/{UPSTREAM_OWNER}/{UPSTREAM_REPO}/commits"
            f"?path={rules_path}&sha={branch}&per_page=1"
        )
        try:
            data = _api_get(url)
            if isinstance(data, list) and len(data) > 0:
                commit_date = data[0]["commit"]["author"]["date"]
                return commit_date[:10]  # Return just YYYY-MM-DD
        except UpdateError:
            continue

    raise UpdateError(f"Unable to fetch rule modification date for {branch}")


def resolve_version(version_arg: str) -> str:
    """
    Resolve version string to actual ref.

    If version_arg is 'latest', returns 'main' (the actual latest rules).
    Otherwise returns version_arg unchanged (tag name or branch name).
    """
    if version_arg.lower() == "latest":
        return "main"
    return version_arg


def fetch_rules_for_version(version: str) -> List[Tuple[str, str]]:
    """
    Fetch rule files for a specific version from GitHub.

    Returns list of (filename, content) tuples for each codeguard-*.md file.
    Raises UpdateError if no rules found or API fails.
    """
    # Try both possible paths: newer repos use sources/rules/core/, older use sources/core/
    for rules_path in ["sources/rules/core", "sources/core"]:
        contents_url = (
            f"{GITHUB_API_BASE}/repos/{UPSTREAM_OWNER}/{UPSTREAM_REPO}/"
            f"contents/{rules_path}?ref={version}"
        )
        try:
            items = _api_get(contents_url)
            if isinstance(items, list):
                break
        except UpdateError:
            continue
    else:
        raise UpdateError(f"Version {version} not found in upstream repository")

    rule_files = [item for item in items if item.get("name", "").startswith("codeguard-") and item.get("name", "").endswith(".md")]

    if not rule_files:
        raise UpdateError(f"No codeguard rules found in {rules_path}/ for {version}")

    rules = []
    for item in rule_files:
        filename = item["name"]
        download_url = f"{GITHUB_RAW_BASE}/{UPSTREAM_OWNER}/{UPSTREAM_REPO}/{version}/{rules_path}/{filename}"
        try:
            content = _download_file(download_url)
            rules.append((filename, content))
        except UpdateError as e:
            raise UpdateError(f"Failed to download {filename}: {e}")

    return rules


def _download_file(url: str) -> str:
    """Download file content as string; raise UpdateError on failure."""
    try:
        headers = {"User-Agent": "codeguard-cli"}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise UpdateError(f"HTTP {e.code}: {e.reason}")
    except urllib.error.URLError as e:
        raise UpdateError(f"Network error: {e.reason}")
    except Exception as e:
        raise UpdateError(f"Failed to download: {e}")


def use_version(version: str) -> None:
    """
    Switch active version to an already-cached version.

    Raises UpdateError if the version is not cached.
    """
    cached_dir = get_cached_rules_dir(version)
    if not cached_dir.exists() or not any(cached_dir.glob("codeguard-*.md")):
        raise UpdateError(
            f"Version '{version}' is not cached. Run 'codeguard rules download {version}' first."
        )
    meta = read_metadata()
    meta["active_version"] = version
    meta["updated_at"] = datetime.utcnow().isoformat() + "Z"
    write_metadata(meta)


def download_and_cache(version: str) -> Path:
    """
    Download rules for a version and cache them locally.

    Returns the path to the cached rules directory.
    Updates metadata.json with the new active version.
    Raises UpdateError on any failure.
    """
    resolved = resolve_version(version)

    # Fetch rules date: latest rule commit date at this ref
    try:
        rules_date = get_latest_rule_change_date(resolved)
    except UpdateError:
        rules_date = None

    now = datetime.utcnow().isoformat() + "Z"

    cached_dir = get_cached_rules_dir(resolved)
    if cached_dir.exists() and any(cached_dir.glob("codeguard-*.md")):
        meta = read_metadata()
        meta["active_version"] = resolved
        meta["updated_at"] = now
        if "versions" not in meta:
            meta["versions"] = {}
        if resolved not in meta["versions"]:
            meta["versions"][resolved] = {
                "downloaded_at": now,
                "rules_date": rules_date,
                "rule_count": len(list(cached_dir.glob("codeguard-*.md"))),
            }
        write_metadata(meta)
        return cached_dir

    rules = fetch_rules_for_version(resolved)

    cached_dir.parent.mkdir(parents=True, exist_ok=True)
    cached_dir.mkdir(parents=True, exist_ok=True)

    for filename, content in rules:
        file_path = cached_dir / filename
        file_path.write_text(content, encoding="utf-8")

    meta = read_metadata()
    meta["active_version"] = resolved
    meta["updated_at"] = now
    if "versions" not in meta:
        meta["versions"] = {}
    meta["versions"][resolved] = {
        "downloaded_at": now,
        "rules_date": rules_date,
        "rule_count": len(rules),
    }
    write_metadata(meta)

    return cached_dir
