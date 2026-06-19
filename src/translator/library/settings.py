"""Resolve effective per-book settings from global defaults + overrides."""

from typing import Any, Dict

DEFAULT_OVERRIDABLE_KEYS = (
    "model",
    "temperature",
    "max_tokens",
    "chunk_tokens",
    "context_mode",
    "notes_mode",
    "frequency_penalty",
    "top_p",
    "top_k",
    "json_output_mode",
)


def resolve_settings(
    global_config: Dict[str, Any], overrides: Dict[str, Any]
) -> Dict[str, Any]:
    """Return global_config with allowed override keys applied. Inputs untouched."""
    resolved = dict(global_config)
    for key in DEFAULT_OVERRIDABLE_KEYS:
        if key in overrides:
            resolved[key] = overrides[key]
    return resolved
