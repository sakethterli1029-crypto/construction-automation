"""Gemini Flash parser: unstructured text / photo -> ParsedMessage. No arithmetic."""
from typing import Optional, Protocol, Tuple

from app.parsing.schemas import ParsedMessage


class MessageParser(Protocol):
    def parse(self, prompt: str, image: Optional[Tuple[bytes, str]] = None) -> ParsedMessage: ...


class GeminiParser:
    def __init__(self, api_key: str, model: str):
        self._api_key = api_key
        self._model = model

    def parse(self, prompt: str, image: Optional[Tuple[bytes, str]] = None) -> ParsedMessage:
        from google import genai
        from google.genai import types

        contents = [prompt]
        if image is not None:
            contents.append(types.Part.from_bytes(data=image[0], mime_type=image[1]))
        client = genai.Client(api_key=self._api_key)
        response = client.models.generate_content(
            model=self._model,
            contents=contents,
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
                response_json_schema=ParsedMessage.model_json_schema(),
            ),
        )
        return ParsedMessage.model_validate_json(response.text)
