# AI Engine Package
import json
import re
import time
from typing import Any, Dict, List, Optional

# Shared per-(provider, model) cooldown timestamps so 429/503/404 errors immediately fail over cleanly
_COOLDOWN_UNTIL: Dict[str, float] = {}

DEFAULT_GEMINI_MODELS = [
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-3.5-flash-lite",
]

DEFAULT_GROQ_MODELS = [
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
]


def _key(provider: str, model: str = "") -> str:
    return f"{provider}:{model}" if model else provider


def is_provider_in_cooldown(provider: str, model: str = "") -> bool:
    now = time.monotonic()
    if now < _COOLDOWN_UNTIL.get(provider, 0.0):
        return True
    if model and now < _COOLDOWN_UNTIL.get(_key(provider, model), 0.0):
        return True
    return False


def mark_provider_cooldown(provider: str, seconds: float = 65.0, model: str = "") -> None:
    target = _key(provider, model) if model else provider
    _COOLDOWN_UNTIL[target] = max(_COOLDOWN_UNTIL.get(target, 0.0), time.monotonic() + seconds)


def get_candidate_models(provider: str, primary: str = "") -> List[str]:
    base = DEFAULT_GEMINI_MODELS if provider == "gemini" else DEFAULT_GROQ_MODELS
    ordered: List[str] = []
    for m in [primary] + base:
        clean = (m or "").strip()
        if clean and clean not in ordered and not is_provider_in_cooldown(provider, clean):
            ordered.append(clean)
    return ordered


def parse_llm_json(text: str) -> Optional[Dict[str, Any]]:
    """Extract and parse a JSON object from LLM output, stripping thinking/code fences."""
    if not text or not isinstance(text, str):
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        obj_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if obj_match:
            try:
                parsed = json.loads(obj_match.group(0))
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
        return None
