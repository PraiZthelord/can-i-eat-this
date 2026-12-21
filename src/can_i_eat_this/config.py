"""Load and validate config.yaml."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"


class ConfigError(Exception):
    """Raised when config.yaml is missing, unreadable or invalid."""


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DataConfig(_Section):
    raw_dir: Path
    images_dir: Path
    sample_size: int = Field(gt=0)  # stop once this many products are kept
    max_pages: int = Field(gt=0)  # ...or after fetching this many search pages
    user_agent: str = Field(min_length=1)
    country: str = Field(min_length=1)  # Open Food Facts countries_tags_en value
    request_delay_seconds: float = Field(ge=0)


_LOCAL_HOSTNAMES = {"localhost", "host.docker.internal"}


def _is_local_host(hostname: str) -> bool:
    """True for loopback, private addresses, and single-label names (Docker services)."""
    if hostname in _LOCAL_HOSTNAMES:
        return True
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return "." not in hostname
    return ip.is_loopback or ip.is_private


class ModelsConfig(_Section):
    provider: Literal["ollama"]  # local models only; no paid API providers
    small: str = Field(min_length=1)
    large: str = Field(min_length=1)
    baseline: Literal["tesseract"]
    ollama_host: str

    @field_validator("ollama_host")
    @classmethod
    def _host_must_be_local(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"must be a full URL such as http://localhost:11434, got {value!r}")
        if not _is_local_host(parsed.hostname):
            raise ValueError(
                f"{parsed.hostname!r} is not a local host; this project never calls remote APIs"
            )
        return value


class RulesConfig(_Section):
    rules_dir: Path


class EvalConfig(_Section):
    labels_path: Path
    split_path: Path
    results_dir: Path
    dev_fraction: float = Field(gt=0, lt=1)
    seed: int


class BudgetConfig(_Section):
    # No paid APIs in this project: the only allowed value is 0.
    max_usd_per_eval_run: Literal[0]


class Config(_Section):
    data: DataConfig
    models: ModelsConfig
    rules: RulesConfig
    eval: EvalConfig
    budget: BudgetConfig


def _format_errors(error: ValidationError) -> str:
    lines = []
    for err in error.errors():
        location = ".".join(str(part) for part in err["loc"])
        lines.append(f"  - {location}: {err['msg']}")
    return "\n".join(lines)


def load_config(path: Path | str = DEFAULT_CONFIG_PATH) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Config file is not valid YAML: {path}\n{exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Config file must contain a mapping at the top level: {path}")
    env_host = os.environ.get("OLLAMA_HOST")
    if env_host and isinstance(raw.get("models"), dict):
        raw["models"]["ollama_host"] = env_host
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid config in {path}:\n{_format_errors(exc)}") from exc
