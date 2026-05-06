"""System prompts for translation."""

import json
from pathlib import Path


def _load_prompts_config():
    config_path = Path(__file__).parent.parent.parent.parent / "prompts_config.json"
    if not config_path.exists():
        raise FileNotFoundError(
            f"prompts_config.json not found at {config_path}. "
            "Please ensure the configuration file exists in the project root."
        )

    with open(config_path, 'r', encoding='utf-8') as f:
        return json.load(f)


_PROMPTS_CONFIG = _load_prompts_config()

SYSTEM_ROLE = _PROMPTS_CONFIG["system_role"]
SYSTEM_STYLE = _PROMPTS_CONFIG["system_style"]
SYSTEM_FORMATTING = _PROMPTS_CONFIG["system_formatting"]
SYSTEM_OUTPUT_INTRO = _PROMPTS_CONFIG["system_output_intro"]
SYSTEM_OUTPUT_OUTRO = _PROMPTS_CONFIG["system_output_outro"]

CHARACTERS_RULE = _PROMPTS_CONFIG["characters_rule"]
PLACES_RULE = _PROMPTS_CONFIG["places_rule"]
TERMS_RULE = _PROMPTS_CONFIG["terms_rule"]
NOTES_RULE = _PROMPTS_CONFIG["notes_rule"]
TRANSLATION_RULE = _PROMPTS_CONFIG["translation_rule"]
TOC_RULE = _PROMPTS_CONFIG["toc_rule"]

TASK_INSTRUCTION = _PROMPTS_CONFIG["task_instruction"]
ALIASES_EXAMPLE = _PROMPTS_CONFIG["aliases_example"]
REVISIONS_RULE = _PROMPTS_CONFIG["revisions_rule"]
REMINDERS = _PROMPTS_CONFIG["reminders"]

TOC_SYSTEM_PROMPT = _PROMPTS_CONFIG["toc_system_prompt"]
