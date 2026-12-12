"""Gemini 503 retry / fallback and WhatsApp error logging. No network."""
import logging

import httpx
import pytest
from google.genai import errors

from app.integrations import gemini_parser
from app.integrations.gemini_parser import GeminiParser
from app.integrations.whatsapp_client import HttpWhatsAppClient


def server_error(code):
    return errors.ServerError(code, {"error": {"code": code, "message": "x", "status": "x"}})


class FakeModels:
    def __init__(self, failures):
        self.failures = failures  # model name -> error code it always raises
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        if model in self.failures:
            raise server_error(self.failures[model])
        return model


class FakeGenai:
    def __init__(self, failures):
        self.models = FakeModels(failures)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(gemini_parser.time, "sleep", lambda _: None)


def test_503_retries_then_falls_back():
    client = FakeGenai({"primary": 503})
    assert GeminiParser("k", "primary", "backup")._generate(client, [], None) == "backup"
    assert client.models.calls == ["primary", "primary", "backup"]


def test_503_on_both_models_raises():
    client = FakeGenai({"primary": 503, "backup": 503})
    with pytest.raises(errors.ServerError):
        GeminiParser("k", "primary", "backup")._generate(client, [], None)
    assert client.models.calls == ["primary", "primary", "backup", "backup"]


def test_other_server_errors_do_not_fall_back():
    client = FakeGenai({"primary": 500})
    with pytest.raises(errors.ServerError):
        GeminiParser("k", "primary", "backup")._generate(client, [], None)
    assert client.models.calls == ["primary"]


def test_send_failure_logs_meta_error_body(monkeypatch, caplog):
    def fake_post(url, **kwargs):
        return httpx.Response(400, json={"error": {"code": 10, "message": "no access"}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    with caplog.at_level(logging.ERROR), pytest.raises(httpx.HTTPStatusError):
        HttpWhatsAppClient("secret-token", "1", "v21.0").send_text("+910000000000", "hi")
    assert "no access" in caplog.text
    assert "secret-token" not in caplog.text
