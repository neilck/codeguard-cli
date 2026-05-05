"""Configuration loading for codeguard."""

import os
from pathlib import Path
from typing import Optional

import yaml


class ConfigError(Exception):
    """Raised when config loading or validation fails."""
    pass


def _find_config(start_path: Path) -> Optional[Path]:
    """Search for .codeguard.yaml starting from start_path and walking up.

    Returns the first .codeguard.yaml found, or None if not found.
    """
    current = start_path.resolve()
    while True:
        config_path = current / ".codeguard.yaml"
        if config_path.exists():
            return config_path
        parent = current.parent
        if parent == current:  # Reached filesystem root
            return None
        current = parent


def load_config(path: Path) -> tuple[dict, Path]:
    """Load and validate .codeguard.yaml from the given path or parent directories.

    Searches for .codeguard.yaml starting from the given path and walking up
    the directory tree until found or filesystem root is reached.

    Args:
        path: Directory to start searching from

    Returns:
        Tuple of (config_dict, config_path) where config_dict contains
        llm.provider, llm.model, and resolved api_key

    Raises:
        ConfigError: If config file is missing, malformed, or invalid
    """
    config_path = _find_config(path)

    if not config_path:
        raise ConfigError(
            f"Config file not found: .codeguard.yaml\n"
            "Create a .codeguard.yaml file in {0} or a parent directory with your LLM provider and credentials.".format(path)
        )

    try:
        with open(config_path) as f:
            config = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in {config_path}: {e}") from e

    if not config or "llm" not in config:
        raise ConfigError(
            f"{config_path} must contain an 'llm' section with 'provider' and 'model'."
        )

    llm_config = config["llm"]

    # Validate required fields
    if "provider" not in llm_config:
        raise ConfigError(f"{config_path}: llm.provider is required")
    if "model" not in llm_config:
        raise ConfigError(f"{config_path}: llm.model is required")

    # Resolve API key: prefer env var, fall back to inline key
    api_key = None
    if "api_key_env" in llm_config:
        env_var = llm_config["api_key_env"]
        api_key = os.getenv(env_var)
        if not api_key:
            raise ConfigError(
                f"Environment variable {env_var} not set (referenced in {config_path})"
            )
    elif "api_key" in llm_config:
        api_key = llm_config["api_key"]

    if not api_key:
        raise ConfigError(
            f"{config_path}: must provide either llm.api_key or llm.api_key_env"
        )

    return {
        "provider": llm_config["provider"],
        "model": llm_config["model"],
        "api_key": api_key,
    }, config_path
