from src.translator.library.settings import (
    DEFAULT_OVERRIDABLE_KEYS,
    resolve_settings,
)


def test_resolve_returns_global_when_no_overrides():
    g = {"model": "m1", "temperature": 0.9, "context_mode": True}
    out = resolve_settings(g, {})
    assert out == g
    assert out is not g  # new dict, no mutation


def test_overrides_apply_for_allowed_keys():
    g = {"model": "m1", "temperature": 0.9, "context_mode": True}
    out = resolve_settings(g, {"model": "m2", "context_mode": False})
    assert out["model"] == "m2"
    assert out["context_mode"] is False
    assert out["temperature"] == 0.9


def test_unknown_override_keys_ignored():
    g = {"model": "m1"}
    out = resolve_settings(g, {"api_key": "secret", "model": "m2"})
    assert "api_key" not in out
    assert out["model"] == "m2"


def test_inputs_not_mutated():
    g = {"model": "m1"}
    overrides = {"model": "m2"}
    resolve_settings(g, overrides)
    assert g == {"model": "m1"}
    assert overrides == {"model": "m2"}


def test_overridable_keys_constant():
    assert "context_mode" in DEFAULT_OVERRIDABLE_KEYS
    assert "model" in DEFAULT_OVERRIDABLE_KEYS
    assert "api_key" not in DEFAULT_OVERRIDABLE_KEYS
