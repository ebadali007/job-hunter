# AI Engine Package
import json
import re
import time
from typing import Any, Dict, Optional

# Shared per-run cooldown timestamps so 429 quota errors stop hammering the same provider
_COOLDOWN_UNTIL: Dict[str, float] = {"gemini": 0.0, "groq": 0.0}


def is_provider_in_cooldown(provider: str) -> bool:
    return time.monotonic() < _COOLDOWN_UNTIL.get(provider, 0.0)


def mark_provider_cooldown(provider: str, seconds: float = 65.0) -> None:
    _COOLDOWN_UNTIL[provider] = max(_COOLDOWN_UNTIL.get(provider, 0.0), time.monotonic() + seconds)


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

