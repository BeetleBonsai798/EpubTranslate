"""Small LLM helper to translate book-metadata fields to English."""

import logging

from openai import OpenAI

logger = logging.getLogger(__name__)

_SYSTEM = (
    "Translate the following book-metadata text to natural English. "
    "Output ONLY the translation, with no quotes, labels, or extra commentary."
)


class MetadataTranslator:
    def __init__(self, endpoint_config, model):
        self._model = model
        self._client = OpenAI(
            base_url=endpoint_config.get("base_url"),
            api_key=endpoint_config.get("api_key"),
        )

    def translate(self, text: str) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        try:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": text},
                ],
                temperature=0.3,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            logger.error("Metadata translate failed: %s", e, exc_info=True)
            raise
