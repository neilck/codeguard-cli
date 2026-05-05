"""Git operations for codeguard."""

import subprocess
from pathlib import Path
from typing import List, Set


class GitError(Exception):
    """Raised when a git operation fails."""
    pass


def is_git_repo(path: Path) -> bool:
    """Check if the given path is a git repository."""
    try:
        subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--git-dir"],
            capture_output=True,
            check=True,
        )
        return True
    except subprocess.CalledProcessError:
        return False


def is_github_repo(path: Path) -> bool:
    """Check if the git repo has a GitHub remote."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            check=True,
        )
        origin_url = result.stdout.strip()
        return "github.com" in origin_url
    except subprocess.CalledProcessError:
        return False


def get_staged_files(path: Path) -> Set[str]:
    """Get list of staged files (added to index but not committed)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "diff", "--cached", "--name-only"],
            capture_output=True,
            text=True,
            check=True,
        )
        return set(line.strip() for line in result.stdout.strip().split("\n") if line.strip())
    except subprocess.CalledProcessError as e:
        raise GitError(f"Failed to get staged files: {e.stderr}") from e


def get_unstaged_files(path: Path) -> Set[str]:
    """Get list of unstaged files (modified but not added to index)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "diff", "--name-only"],
            capture_output=True,
            text=True,
            check=True,
        )
        return set(line.strip() for line in result.stdout.strip().split("\n") if line.strip())
    except subprocess.CalledProcessError as e:
        raise GitError(f"Failed to get unstaged files: {e.stderr}") from e


def get_untracked_files(path: Path) -> Set[str]:
    """Get list of untracked files."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "ls-files", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            check=True,
        )
        return set(line.strip() for line in result.stdout.strip().split("\n") if line.strip())
    except subprocess.CalledProcessError as e:
        raise GitError(f"Failed to get untracked files: {e.stderr}") from e


def get_all_changed_files(path: Path) -> dict:
    """Get all changed files organized by status."""
    return {
        "staged": get_staged_files(path),
        "unstaged": get_unstaged_files(path),
        "untracked": get_untracked_files(path),
    }


def get_file_diff(path: Path, filename: str, staged: bool) -> str:
    """Get the diff for a single file.

    Args:
        path: Repository path
        filename: File path relative to repo root
        staged: If True, get staged diff; if False, get unstaged diff

    Returns:
        Unified diff text

    Raises:
        GitError: If git command fails
    """
    try:
        cmd = ["git", "-C", str(path), "diff"]
        if staged:
            cmd.append("--cached")
        cmd.extend(["--", filename])

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout
    except subprocess.CalledProcessError as e:
        raise GitError(f"Failed to get diff for {filename}: {e.stderr}") from e


def is_file_tracked(path: Path, filename: str) -> bool:
    """Check if a file is tracked by git (helps identify truly new files)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(path), "ls-files", "--error-unmatch", filename],
            capture_output=True,
            check=False,
        )
        return result.returncode == 0
    except subprocess.CalledProcessError:
        return False
