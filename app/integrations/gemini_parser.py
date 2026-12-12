"""Gemini Flash parser: unstructured text / photo -> ParsedMessage. No arithmetic.."""
import logging
import time
from typing import Optional, Protocol, Tuple

from app.parsing.schemas import ParsedMessage

log = logging.getLogger(__name__)

ATTEMPTS_PER_MODEL = 2
RETRY_DELAY_SECONDS = 1.0


class MessageParser(Protocol):
    def parse(self, prompt: str, image: Optional[Tuple[bytes, str]] = None) -> ParsedMessage: ...


class GeminiParser:
    def __init__(self, api_key: str, model: str, fallback_model: Optional[str] = None):
        self._api_key = api_key
        self._models = [model]
        if fallback_model and fallback_model != model:
            self._models.append(fallback_model)

    def parse(self, prompt: str, image: Optional[Tuple[bytes, str]] = None) -> ParsedMessage:
        from google import genai
        from google.genai import types

        contents = [prompt]
        if image is not None:
            contents.append(types.Part.from_bytes(data=image[0], mime_type=image[1]))
        client = genai.Client(api_key=self._api_key)
        config = types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
            response_json_schema=ParsedMessage.model_json_schema(),
        )
        response = self._generate(client, contents, config)
        return ParsedMessage.model_validate_json(response.text)

    def _generate(self, client, contents, config):
        """Retry on 503 UNAVAILABLE, then move to the fallback model. Other errors raise at once."""
        from google.genai import errors

        last_error = None
        for model in self._models:
            for attempt in range(1, ATTEMPTS_PER_MODEL + 1):
                try:
                    return client.models.generate_content(model=model, contents=contents, config=config)
                except errors.ServerError as exc:
                    if exc.code != 503:
                        raise
                    last_error = exc
                    log.warning("Gemini model %s returned 503 (attempt %d of %d)", model, attempt,
                                ATTEMPTS_PER_MODEL)
                    if attempt < ATTEMPTS_PER_MODEL:
                        time.sleep(RETRY_DELAY_SECONDS)
        raise last_error
