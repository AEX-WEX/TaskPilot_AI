"""Fixed facts about each supported AI provider: label, default model, default URL, help text.

The router uses it for defaults and ``services/ai_config.py`` for the settings screen. A user's own
choices are in the ``provider_configs`` table and win over these values.
"""
from __future__ import annotations

from app.core.config import settings

# The key is the provider name stored in the database. The order here is also the default order of cloud providers.
PROVIDER_INFO: dict[str, dict] = {
    "ollama": {
        "label": "Ollama (local)",
        "is_local": True,
        "requires_api_key": False,
        "suggested_model": "qwen3:4b",
        "default_base_url": settings.ollama_base_url,
        "help": "Free local inference. Install Ollama, then run `ollama pull qwen3:4b`.",
    },
    "openai": {
        "label": "OpenAI",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "gpt-4o-mini",
        "default_base_url": "https://api.openai.com/v1",
        "help": "Optional paid API. Only used after you explicitly enable cloud inference.",
    },
    "gemini": {
        "label": "Google Gemini",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "gemini-2.0-flash",
        "default_base_url": None,
        "help": "Google AI Studio API key. Optional cloud provider.",
    },
    "anthropic": {
        "label": "Anthropic",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "claude-3-5-haiku-latest",
        "default_base_url": "https://api.anthropic.com",
        "help": "Optional cloud provider. Only used when cloud inference is enabled.",
    },
    "groq": {
        "label": "Groq",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "llama-3.1-8b-instant",
        "default_base_url": "https://api.groq.com/openai/v1",
        "help": "OpenAI-compatible endpoint with generous free tier.",
    },
    "openrouter": {
        "label": "OpenRouter",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "openai/gpt-4o-mini",
        "default_base_url": "https://openrouter.ai/api/v1",
        "help": "OpenAI-compatible gateway with free and paid models.",
    },
    "nvidia": {
        "label": "NVIDIA",
        "is_local": False,
        "requires_api_key": True,
        "suggested_model": "nvidia/nemotron-3-ultra-550b-a55b",
        "default_base_url": "https://integrate.api.nvidia.com/v1",
        "help": "API key from build.nvidia.com. Many hosted models behind one key.",
    },
    "custom": {
        "label": "Custom OpenAI-compatible",
        "is_local": False,
        "requires_api_key": False,
        "suggested_model": "",
        "default_base_url": "",
        "help": "Any OpenAI-compatible server (LM Studio, vLLM, llama.cpp, LiteLLM...).",
    },
}

# Local models suggested to the user, with the memory each one needs.
LOCAL_RECOMMENDATIONS = [
    {"name": "qwen3:4b", "size": "2.5 GB", "needs": "4 GB VRAM or 8 GB RAM", "best_for": "Default: structured extraction, classification, planning"},
    {"name": "llama3.2:3b", "size": "2.0 GB", "needs": "4 GB VRAM or 6 GB RAM", "best_for": "Lightweight fallback on low-memory machines"},
    {"name": "qwen2.5:7b-instruct", "size": "4.7 GB", "needs": "8 GB VRAM or 16 GB RAM", "best_for": "Higher-quality planning and drafting"},
    {"name": "llama3:latest", "size": "4.7 GB", "needs": "8 GB VRAM or 16 GB RAM", "best_for": "General assistant answers"},
]
