"""Settings from the environment, and the working copy of the mock data."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .budget import Limits
from .ratelimit import RateLimits
from .recovery import FAULTS

ROOT = Path(__file__).resolve().parent.parent
MCP_ROOT = ROOT / "mcp"
SEED_DATASET = MCP_ROOT / "dataset"
RUNTIME_DATASET = ROOT / "runtime" / "dataset"
DEFAULT_USER = "U001"

# The MCP servers get these and nothing else from the shell: no API keys, and
# never TRAVEL_ALLOW_BOOKING_MUTATIONS.
SERVER_ENV_NAMES = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ")


# One budget for a whole plan: every step of it shares these.
PLAN_LIMITS = Limits(model_calls=24, tool_calls=32, seconds=120, replans=2)


class ConfigError(Exception):
    """A setting is missing or wrong. The message is safe to show."""


@dataclass(frozen=True)
class Settings:
    model_key: str = field(repr=False)
    model_name: str
    model_base_url: str
    tracing: bool
    langsmith_key: str = field(repr=False)
    langsmith_project: str
    langsmith_endpoint: str | None
    server_python: str
    react_limits: Limits = Limits()
    plan_limits: Limits = PLAN_LIMITS
    rate_limits: RateLimits = RateLimits()
    approval_ttl: int = 300
    fault: str = ""

    @property
    def secrets(self) -> list[str]:
        return [value for value in (self.model_key, self.langsmith_key) if value]


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env

    def read(name: str, default: str = "") -> str:
        return (env.get(name) or "").strip() or default

    def limit(name: str, default: int) -> int:
        value = read(name, str(default))
        if not value.isdigit() or int(value) < 1:
            raise ConfigError(f"{name} must be a whole number of 1 or more")
        return int(value)

    fault = read("TRAVEL_FAULT")
    if fault and fault not in FAULTS:
        raise ConfigError(f"TRAVEL_FAULT must be one of: {', '.join(FAULTS)}")
    langsmith_key = read("LANGSMITH_API_KEY")
    wants_tracing = read("LANGSMITH_TRACING", "true").lower() in {"1", "true", "yes", "on"}
    return Settings(
        model_key=read("OPENAI_API_KEY"),
        model_name=read("OPENAI_MODEL", "openai/gpt-oss-120b"),
        model_base_url=read("OPENAI_BASE_URL", "https://api.groq.com/openai/v1"),
        tracing=wants_tracing and bool(langsmith_key),
        langsmith_key=langsmith_key,
        langsmith_project=read("LANGSMITH_PROJECT", "travel-companion"),
        langsmith_endpoint=read("LANGSMITH_ENDPOINT") or None,
        server_python=read("MCP_SERVER_PYTHON", str(MCP_ROOT / ".venv" / "bin" / "python")),
        react_limits=Limits(
            model_calls=limit("TRAVEL_REACT_MAX_MODEL_CALLS", 8),
            tool_calls=limit("TRAVEL_REACT_MAX_TOOL_CALLS", 10),
            seconds=limit("TRAVEL_REACT_MAX_SECONDS", 60),
        ),
        plan_limits=Limits(
            model_calls=limit("TRAVEL_PLAN_MAX_MODEL_CALLS", PLAN_LIMITS.model_calls),
            tool_calls=limit("TRAVEL_PLAN_MAX_TOOL_CALLS", PLAN_LIMITS.tool_calls),
            seconds=limit("TRAVEL_PLAN_MAX_SECONDS", PLAN_LIMITS.seconds),
            replans=limit("TRAVEL_PLAN_MAX_REPLANS", PLAN_LIMITS.replans),
        ),
        approval_ttl=limit("TRAVEL_APPROVAL_TTL_SECONDS", 300),
        fault=fault,
        rate_limits=RateLimits(
            requests_per_minute=limit("TRAVEL_MODEL_REQUESTS_PER_MINUTE", 10),
            tokens_per_minute=limit("TRAVEL_MODEL_TOKENS_PER_MINUTE", 8000),
            requests_per_day=limit("TRAVEL_MODEL_REQUESTS_PER_DAY", 100),
            tokens_per_day=limit("TRAVEL_MODEL_TOKENS_PER_DAY", 200_000),
        ),
    )


def server_env(dataset: Path, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The full environment for an MCP server process."""
    env = os.environ if env is None else env
    result = {name: env[name] for name in SERVER_ENV_NAMES if name in env}
    result["TRAVEL_DATASET_DIR"] = str(dataset)
    return result


def prepare_dataset(
    reset: bool = False, seed: Path = SEED_DATASET, target: Path = RUNTIME_DATASET
) -> bool:
    """Copy the seed data if the working copy is missing, or if reset is asked for."""
    if target.exists() and not reset:
        return False
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(seed, target)
    return True


def load_travelers(dataset: Path) -> dict:
    return json.loads((dataset / "travelers.json").read_text(encoding="utf-8"))


def check_user(user_id: str, travelers: dict) -> str:
    known = [user["id"] for user in travelers["users"]]
    if user_id not in known:
        raise ConfigError(f"Unknown user {user_id}. Choose one of: {', '.join(known)}")
    return user_id
