import os
import re
from collections.abc import Mapping

import requests

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
CREDENTIAL = re.compile(r"\bgsk_[A-Za-z0-9_-]+")


class GroqError(Exception):
    """A fixed, user-facing provider error."""


def redact_groq_key(text: str, key: str = "") -> str:
    if key:
        text = text.replace(key, "[redacted]")
    return CREDENTIAL.sub("[redacted]", text)


class GroqClient:
    def __init__(self, api_key: str = "", model: str = DEFAULT_GROQ_MODEL):
        self._api_key = api_key.strip()
        self.model = model.strip() or DEFAULT_GROQ_MODEL

    @classmethod
    def from_settings(cls, secrets: Mapping[str, object] | None = None):
        settings = {} if secrets is None else secrets

        def setting(name: str) -> str:
            value = os.environ.get(name, "").strip() or settings.get(name, "")
            return value.strip() if isinstance(value, str) else ""

        return cls(setting("GROQ_API_KEY"), setting("GROQ_MODEL"))

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def redact(self, text: str) -> str:
        return redact_groq_key(text, self._api_key)

    def complete(self, messages):
        if not self.configured:
            raise GroqError("Groq API key is missing. Set GROQ_API_KEY on the server to enable general chat.")
        if any(char.isspace() or ord(char) < 33 or ord(char) > 126 for char in self._api_key):
            raise GroqError("Groq API key is invalid. Check GROQ_API_KEY on the server.")
        try:
            response = requests.post(
                GROQ_BASE_URL + "/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "max_completion_tokens": 1_024,
                    "response_format": {"type": "json_object"},
                },
                timeout=(3, 12),
                allow_redirects=False,
            )
        except requests.Timeout:
            raise GroqError("Groq timed out. Try your question again shortly.") from None
        except requests.RequestException:
            raise GroqError(
                "Could not reach Groq. Check the server’s internet connection and retry."
            ) from None
        if response.status_code == 401:
            raise GroqError("Groq rejected the API key. Replace or check GROQ_API_KEY on the server.")
        if response.status_code == 403:
            raise GroqError("Groq denied access. Check your key’s permissions and GROQ_MODEL.")
        if response.status_code == 429:
            raise GroqError("Groq’s rate limit was reached. Wait a moment and retry.")
        if response.status_code in {408, 504}:
            raise GroqError("Groq timed out. Try your question again shortly.")
        if response.status_code in {400, 404}:
            raise GroqError(
                "Groq rejected the request. Check GROQ_MODEL and whether it supports chat with JSON output."
            )
        if response.status_code != 200:
            raise GroqError("Groq is temporarily unavailable. Try again shortly.")
        try:
            content = response.json()["choices"][0]["message"]["content"]
            return self.redact(content)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            raise GroqError("Groq returned an unreadable response.") from None
