"""AI providers. Claude has its own format, the others share one. Agents never depend on any of them.

A model is written "provider:model", such as "openai:gpt-x". Without a known provider it belongs to the main one.
"""
from __future__ import annotations

import os

from .llm import GEMINI_URL, ChatLLM, ClaudeLLM, LLMError

# id: (name, address, name of the environment variable that holds the key)
PROVIDERS = {
    "gemini": ("Google Gemini", GEMINI_URL, "GEMINI_API_KEY"),
    "openai": ("OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "anthropic": ("Anthropic Claude", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"),
    "mistral": ("Mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "deepseek": ("DeepSeek", "https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "ollama": ("Ollama, for Llama and others on this computer", "http://localhost:11434/v1", "OLLAMA_ON"),
}


# What a person can choose in the app. "" is the main provider.
CHOICES = {"": "Gemini", "anthropic:claude-opus-5-6": "Claude Opus 5.6", "anthropic:claude-sonnet-5-6": "Claude Sonnet 5.6",
           "anthropic:claude-haiku-5-5": "Claude Haiku 5.5"}


def choices() -> list[dict]:
    """Every choice, and the key that is still missing."""
    found = []
    for model, label in CHOICES.items():
        provider = split(model)[0] or main_provider()
        key = PROVIDERS[provider][2] if provider else ""
        found.append({"id": model, "label": label if provider else os.environ.get("IR_MODEL", "Your own model"),
                      "missing": "" if not key or os.environ.get(key) else key})
    return found


def main_provider() -> str:
    return "" if os.environ.get("IR_BASE_URL") else "gemini"


def connected() -> list[str]:
    return [p for p, (_, _, key) in PROVIDERS.items() if os.environ.get(key)]


def split(model: str) -> tuple[str, str]:
    """("openai", "gpt-x") for "openai:gpt-x". Ollama names such as "llama3:8b" also hold a colon."""
    provider, _, name = model.partition(":")
    return (provider, name) if name and provider in PROVIDERS else ("", model)


def client(model: str) -> ChatLLM:
    provider, name = split(model)
    title, address, key = PROVIDERS[provider]
    if not os.environ.get(key):
        raise LLMError(f"{title} is not connected. Set {key}, then start the app again.")
    if provider == "anthropic":
        return ClaudeLLM(address, name, os.environ[key])
    return ChatLLM(address, name, "" if provider == "ollama" else os.environ[key])
