"""Resolve effective per-book settings from global defaults + overrides."""

from typing import Any, Dict

DEFAULT_OVERRIDABLE_KEYS = (
    # Model & tuning
    "model",
    "temperature",
    "top_p",
    "top_k",
    "frequency_penalty",
    "chunk_tokens",
    "max_tokens",
    "timeout",
    "retries_per_provider",
    # Reasoning
    "reasoning_enabled",
    "reasoning_effort",
    "reasoning_max_tokens",
    "reasoning_exclude",
    # Previous context
    "send_previous",
    "previous_chapters",
    "send_previous_chunks",
    "previous_toc_count",
    # Context & notes
    "context_mode",
    "notes_mode",
    "context_filter_enabled",
    "context_filter_characters",
    "context_filter_places",
    "context_filter_terms",
    # Advanced
    "log_requests",
    "loosen_restrictions",
    "repair_attribute_blocks",
    "reject_structural_mismatch",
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
