import hashlib
import time
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_settings
from app.core.retries import NonRetryableServiceError, run_with_retries_async

_cache: dict[str, bytes] = {}
_voice_cache: Optional[tuple[float, list[dict[str, Any]]]] = None


def _cache_key(text: str, voice_id: str) -> str:
    return hashlib.sha256(f"{voice_id}:{text}".encode()).hexdigest()


async def synthesize_segment(text: str, voice_id: str, retries: int = 3) -> bytes:
    """Call Murf TTS API for a single segment and return MP3 bytes."""
    key = _cache_key(text, voice_id)
    if key in _cache:
        return _cache[key]

    settings = get_settings()
    url = "https://api.murf.ai/v1/speech/generate"
    headers = {
        "Content-Type": "application/json",
        "api-key": settings.murf_api_key,
    }
    payload = {
        "voiceId": voice_id,
        "text": text,
        "format": "MP3",
        "sampleRate": 48000,
    }

    async def _run() -> bytes:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code == 400:
                raise NonRetryableServiceError("MURF_VOICE_INVALID")
            resp.raise_for_status()
            data = resp.json()
            audio_url = data.get("audioFile")
            if not audio_url:
                raise NonRetryableServiceError("MURF_EMPTY_AUDIO_URL")
            audio_resp = await client.get(audio_url)
            audio_resp.raise_for_status()
            return audio_resp.content

    mp3_bytes = await run_with_retries_async(
        _run,
        operation="murf.synthesize_segment",
        max_retries=retries,
    )
    _cache[key] = mp3_bytes
    return mp3_bytes


def _fetch_murf_voices() -> List[Dict[str, Any]]:
    """
    Fetch the full voice list from Murf API.

    This is a blocking HTTP call and is cached in-memory to avoid
    hitting the Murf API on every request.
    """
    global _voice_cache
    settings = get_settings()
    # Return cached voices if we fetched them within the last hour
    if _voice_cache is not None:
        ts, voices = _voice_cache
        if time.time() - ts < 3600:
            return voices

    url = "https://api.murf.ai/v1/speech/voices"
    headers = {
        "Content-Type": "application/json",
        "api-key": settings.murf_api_key,
    }

    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        # On any failure, fall back to a small static list (valid Murf voiceIds)
        voices = [
            {"id": "en-US-natalie", "name": "Natalie", "gender": "female", "style": "narrator", "locale": "en-US", "supportedLocaleKeys": ["en-US"]},
            {"id": "en-IN-priya", "name": "Priya", "gender": "female", "style": "", "locale": "en-IN", "supportedLocaleKeys": ["en-IN"]},
            {"id": "en-IN-rohan", "name": "Rohan", "gender": "male", "style": "", "locale": "en-IN", "supportedLocaleKeys": ["en-IN"]},
            {"id": "en-IN-eashwar", "name": "Eashwar", "gender": "male", "style": "", "locale": "en-IN", "supportedLocaleKeys": ["en-IN"]},
            {"id": "en-US-alicia", "name": "Alicia", "gender": "female", "style": "", "locale": "en-US", "supportedLocaleKeys": ["en-US", "pa-IN", "hi-IN"]},
            {"id": "hi-IN-kabir", "name": "Kabir", "gender": "male", "style": "", "locale": "hi-IN", "supportedLocaleKeys": ["hi-IN"]},
            {"id": "hi-IN-shweta", "name": "Shweta", "gender": "female", "style": "", "locale": "hi-IN", "supportedLocaleKeys": ["hi-IN"]},
            {"id": "hi-IN-ayushi", "name": "Ayushi", "gender": "female", "style": "", "locale": "hi-IN", "supportedLocaleKeys": ["hi-IN"]},
        ]
        _voice_cache = (time.time(), voices)
        return voices

    # Murf may return either a list or an object with a "voices" field.
    if isinstance(data, list):
        voices = data
    elif isinstance(data, dict):
        voices = data.get("voices", [])
        if not isinstance(voices, list):
            voices = []
    else:
        voices = []

    # Normalize to the minimal structure the frontend expects.
    normalized: List[Dict[str, Any]] = []
    for v in voices:
        vid = v.get("id") or v.get("voiceId")
        if not vid:
            continue
        sl = v.get("supportedLocales") or {}
        locale_keys = list(sl.keys()) if isinstance(sl, dict) else []
        normalized.append(
            {
                "id": vid,
                "name": v.get("displayName") or v.get("name") or vid,
                "gender": (v.get("gender") or ""),
                "style": (v.get("style") or v.get("defaultStyle") or ""),
                "locale": v.get("locale") or v.get("languageCode") or "",
                "supportedLocaleKeys": locale_keys,
            }
        )

    _voice_cache = (time.time(), normalized)
    return normalized


def _voice_matches_region(v: Dict[str, Any], language: str) -> bool:
    """Match Murf catalogue story languages to India locales (en-IN, hi-IN, pa-IN)."""
    vid = str(v.get("id", ""))
    loc = str(v.get("locale") or "")
    keys: List[str] = v.get("supportedLocaleKeys") or []
    if language == "en":
        # English stories: voices native to India *or* that support synthesis in English (India)
        return vid.startswith("en-IN") or loc == "en-IN" or ("en-IN" in keys)
    if language == "hi":
        return vid.startswith("hi-IN") or loc.startswith("hi-IN") or ("hi-IN" in keys)
    if language == "pa":
        # Punjabi: native Gurmukhi voices under pa-IN, or multilingual models that list pa-IN
        return vid.startswith("pa-IN") or loc.startswith("pa-IN") or ("pa-IN" in keys)
    return False


def get_available_voices(language: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Return the list of voices for the given language.

    language uses our story language codes:
      - "en" -> English (India) – en-IN native or Murf voices that support en-IN
      - "hi" -> Hindi (India) – hi-IN
      - "pa" -> Punjabi (India) – pa-IN native or voices that list pa-IN in supported locales
    """
    voices = _fetch_murf_voices()

    if not language:
        return voices

    if language not in ("en", "hi", "pa"):
        return voices

    filtered = [v for v in voices if _voice_matches_region(v, language)]
    return filtered or voices

