"""Read translated TOC titles for export."""

import json
import logging
from typing import Dict

logger = logging.getLogger(__name__)


def read_toc_titles(toc_json_path: str) -> Dict[int, str]:
    try:
        with open(toc_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.debug("No TOC titles at %s: %s", toc_json_path, e)
        return {}

    titles: Dict[int, str] = {}
    for key, entries in data.items():
        if not entries:
            continue
        first = entries[0]
        title = first.get("translated") or first.get("original") or ""
        if title:
            titles[int(key)] = title
    return titles
