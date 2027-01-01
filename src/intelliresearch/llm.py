"""One client for any OpenAI-compatible chat endpoint: Gemini (default), Ollama, Lemonade, others."""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Protocol
from urllib.parse import urlparse

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.1-flash-lite"   # same worker default as irys-stateful-swarms
LIST_KEYS = {"planner": "questions", "reader": "claims", "repairer": "repairs", "skeptic": "reviews", "writer": "sections",
             "file-answerer": "sentences", "file-checker": "checks"}
RETRY_CODES = {429, 500, 502, 503, 504, 529}


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def ask(self, role: str, prompt: str) -> dict: ...


def parse_json(text: str, list_key: str | None = None) -> dict:
    """Read a JSON object from a model reply, tolerating a ```json fence.

    Models sometimes return the bare list, or wrap the object in a list; list_key names that list.
    """
    body = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text or "")
    try:
        value = json.loads(body)
    except json.JSONDecodeError as exc:
        raise LLMError(f"The model did not return valid JSON: {exc}") from exc
    if isinstance(value, list) and list_key:
        if len(value) == 1 and isinstance(value[0], dict) and list_key in value[0]:
            return value[0]
        return {list_key: value}
    if not isinstance(value, dict):
        raise LLMError("The model returned JSON that is not an object.")
    return value


def _connect_ipv4_first(address, timeout, source_address=None):
    """Like socket.create_connection, but IPv4 first: on some networks IPv6 connects and then hangs."""
    host, port = address
    found = sorted(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM), key=lambda a: a[0] != socket.AF_INET)
    problem: OSError | None = None
    for family, kind, protocol, _, target in found:
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(timeout)
            sock.connect(target)
            return sock
        except OSError as exc:
            sock.close()
            problem = exc
    raise problem or OSError(f"No address found for {host}")


class _Https(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_ipv4_first


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req)


_OPENER = urllib.request.build_opener(_HttpsHandler)


class ChatLLM:
    def __init__(self, base_url: str, model: str, api_key: str = "", timeout: int = 60):
        url = urlparse(base_url)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if url.scheme != "https" and not (url.scheme == "http" and local):
            raise LLMError("The model URL must use https (http is allowed only for localhost).")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.api_key, self.timeout = model, api_key, timeout
        self.tokens = 0
        self.tries = 5
        self.headers: dict[str, str] = {}   # only for the model list
        self.left_out: set[str] = set()   # options this model refused
        self.local = threading.local()   # tokens used by the current thread's request
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "ChatLLM":
        base = os.environ.get("IR_BASE_URL")
        model = os.environ.get("IR_MODEL", DEFAULT_MODEL)
        if base:   # never send the Gemini key to a custom endpoint
            return cls(base, model, os.environ.get("IR_API_KEY", ""))
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMError("No model is configured. Set GEMINI_API_KEY, or IR_BASE_URL and IR_MODEL.")
        return cls(GEMINI_URL, model, key)

    def list_models(self) -> list[str]:
        """Names of the models the provider offers now."""
        headers = self.headers or ({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})
        request = urllib.request.Request(self.url.removesuffix("/chat/completions") + "/models", headers=headers)
        try:
            with _OPENER.open(request, timeout=20) as response:
                return sorted({m["id"].removeprefix("models/") for m in json.load(response)["data"]})
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise LLMError(f"The provider's model list could not be read: {exc}") from exc

    def ask(self, role: str, prompt: str) -> dict:
        try:
            return parse_json(self._complete(prompt), LIST_KEYS.get(role))
        except LLMError as exc:
            if "JSON" not in str(exc):
                raise
            return parse_json(self._complete(prompt + "\n\nReturn ONLY one valid JSON object."), LIST_KEYS.get(role))

    def _request(self, prompt) -> tuple[dict, dict, dict]:
        """Headers, body, and the options a model may refuse."""
        return ({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                {"model": self.model, "messages": [{"role": "user", "content": prompt}]},
                {"temperature": 0, "response_format": {"type": "json_object"}})

    def _read(self, data: dict) -> tuple[str, int]:
        """Text and tokens used."""
        return data["choices"][0]["message"]["content"] or "", (data.get("usage") or {}).get("total_tokens", 0)

    def _complete(self, prompt) -> str:
        headers, fixed, options = self._request(prompt)
        headers["Content-Type"] = "application/json"
        for attempt in range(self.tries):
            problem, last = "", attempt == self.tries - 1
            body = json.dumps(fixed | {k: v for k, v in options.items() if k not in self.left_out}).encode()
            try:
                request = urllib.request.Request(self.url, body, headers)
                with _OPENER.open(request, timeout=self.timeout) as response:
                    data = json.load(response)
                text, used = self._read(data)
                with self._lock:
                    self.tokens += used
                self.local.tokens = getattr(self.local, "tokens", 0) + used
                return text
            except urllib.error.HTTPError as exc:
                detail = exc.read(300).decode("utf-8", "replace")
                refused = {k for k in options if k in detail or k == "output_config" and "effort" in detail} - self.left_out
                if exc.code == 400 and refused and not last:   # providers do not all accept the same options
                    self.left_out |= refused
                    continue
                if exc.code == 429 and last:
                    raise LLMError("The AI provider says you have reached its limit (HTTP 429). Wait a minute and try again. If it "
                                   "keeps happening, your daily limit may be used up.") from exc
                if exc.code >= 500 and last:
                    raise LLMError(f"The AI provider is busy or has a problem (HTTP {exc.code}). Please try again in a few minutes.") from exc
                if "credit balance" in detail:
                    raise LLMError("Your AI account has no credit left. Add credit at the provider, or choose another AI.") from exc
                if exc.code == 401:
                    raise LLMError("The AI provider did not accept your key (HTTP 401). Save the key again, then start the app again.") from exc
                if exc.code not in RETRY_CODES or last:
                    raise LLMError(f"Model request failed: HTTP {exc.code} {detail}") from exc
                problem = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError) as exc:
                if last:
                    raise LLMError(f"Could not reach the model: {exc}") from exc
                problem = str(exc)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise LLMError(f"Unexpected reply from the model endpoint: {exc!r}") from exc
            print(f"Model request failed ({problem}), retrying in {2 ** attempt}s", file=sys.stderr)
            time.sleep(2 ** attempt)
        raise LLMError("Model request failed.")


class ClaudeLLM(ChatLLM):
    """Claude through Anthropic's own Messages API. Its newest models refuse options the shared format sends."""
    HEADERS = {"anthropic-version": "2026-10-21"}

    def __init__(self, base_url: str, model: str, api_key: str):
        super().__init__(base_url, model, api_key)
        self.url = base_url.rstrip("/") + "/messages"

    @property
    def timeout(self) -> int:
        return self._timeout

    @timeout.setter
    def timeout(self, seconds: int) -> None:
        self._timeout = max(seconds, 120)   # these models think before they answer

    def list_models(self) -> list[str]:
        other = ChatLLM(self.url.removesuffix("/messages"), self.model)
        other.headers = {"x-api-key": self.api_key, **self.HEADERS}
        return other.list_models()

    def _request(self, prompt) -> tuple[dict, dict, dict]:
        if isinstance(prompt, list):   # text and a picture
            prompt = [p if p["type"] == "text" else {"type": "image", "source": {
                "type": "base64", "media_type": p["image_url"]["url"][5:].split(";")[0], "data": p["image_url"]["url"].split(",", 1)[1]}} for p in prompt]
        return ({"x-api-key": self.api_key, **self.HEADERS},
                {"model": self.model, "max_tokens": 16000, "system": "Reply with exactly one JSON object and no other text.",
                 "messages": [{"role": "user", "content": prompt}]},
                {"output_config": {"effort": "medium"}})

    def _read(self, data: dict) -> tuple[str, int]:
        if data["stop_reason"] == "refusal":
            raise LLMError("Claude declined to answer this. Ask in another way, or choose Gemini.")
        if data["stop_reason"] == "max_tokens":
            raise LLMError("Claude's answer was too long and was cut off. Ask a smaller question.")
        usage = data.get("usage") or {}
        return "".join(b["text"] for b in data["content"] if b["type"] == "text"), usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
