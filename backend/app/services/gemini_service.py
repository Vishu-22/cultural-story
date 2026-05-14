import json
import re

import google.generativeai as genai
from app.config import get_settings
from app.core.retries import NonRetryableServiceError, run_with_retries

def _get_model():
    settings = get_settings()
    genai.configure(api_key=settings.gemini_api_key)
    return genai.GenerativeModel("gemini-3-flash-preview")


def _strip_markdown_fences(text: str) -> str:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json|JSON)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _extract_json_payload(text: str) -> str:
    cleaned = _strip_markdown_fences(text)
    if cleaned.startswith("[") or cleaned.startswith("{"):
        return cleaned
    object_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if object_match:
        return object_match.group(0)
    array_match = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if array_match:
        return array_match.group(0)
    return cleaned


def _repair_json(text: str) -> str:
    repaired = text
    repaired = re.sub(r",(\s*[}\]])", r"\1", repaired)  # trailing commas
    repaired = repaired.replace("\u201c", '"').replace("\u201d", '"')
    repaired = repaired.replace("\u2018", "'").replace("\u2019", "'")
    return repaired


def _load_json_or_raise(text: str):
    payload = _extract_json_payload(text)
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        repaired = _repair_json(payload)
        try:
            return json.loads(repaired)
        except json.JSONDecodeError as exc:
            raise NonRetryableServiceError(f"GEMINI_PARSE: {exc.msg}") from exc


def _generate_text(prompt: str) -> str:
    model = _get_model()

    def _run():
        response = model.generate_content(prompt)
        return (response.text or "").strip()

    return run_with_retries(_run, operation="gemini.generate_content")


_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_GURMUKHI_RE = re.compile(r"[\u0A00-\u0A7F]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _is_language_consistent(text: str, language: str) -> bool:
    content = (text or "").strip()
    if not content:
        return False

    devanagari = len(_DEVANAGARI_RE.findall(content))
    gurmukhi = len(_GURMUKHI_RE.findall(content))
    latin = len(_LATIN_RE.findall(content))
    letter_total = devanagari + gurmukhi + latin
    if letter_total == 0:
        return False

    if language == "hi":
        return devanagari / letter_total >= 0.6
    if language == "pa":
        return gurmukhi / letter_total >= 0.6
    if language == "en":
        return latin / letter_total >= 0.75 and (devanagari + gurmukhi) / letter_total <= 0.2
    return True


def _validate_story_language(payload: dict, language: str) -> bool:
    story_text = (payload.get("master_story") or payload.get("story_markdown") or "").strip()
    audio_script = (payload.get("audio_script") or "").strip()
    return _is_language_consistent(story_text, language) and _is_language_consistent(audio_script, language)


def generate_subtopics(topic: str, language: str) -> list[str]:
    lang_name = {"en": "English", "hi": "Hindi", "pa": "Punjabi"}.get(language, "English")

    prompt = f"""You are an expert cultural storyteller. Given the topic below, generate exactly 10 engaging subtopics suitable for an audio story in {lang_name}.

Topic: {topic}

Return ONLY a JSON array of 10 strings. No markdown, no explanation.
Example: ["Subtopic 1", "Subtopic 2", ...]"""

    text = _generate_text(prompt)
    parsed = _load_json_or_raise(text)
    if not isinstance(parsed, list):
        raise NonRetryableServiceError("GEMINI_PARSE: expected JSON array for subtopics")
    return parsed


def generate_story_package(
    topic: str,
    subtopic: str,
    language: str,
    tone: str,
    duration: str | None = None,
    intensity: str | None = None,
    audience_level: str | None = None,
) -> dict:
    lang_name = {"en": "English", "hi": "Hindi", "pa": "Punjabi"}.get(language, "English")
    tone_guidance = {
        "educational": "informative and engaging, suitable for learning",
        "cinematic": "dramatic, vivid imagery, compelling narrative arc",
        "emotional": "heartfelt, evocative, personal and touching",
        "kids": "simple vocabulary, fun, age-appropriate for 6-12 year olds",
    }.get(tone, "engaging")

    DURATION_TARGETS = {
        "1": "250-400 words",
        "3": "700-1000 words",
        "5": "1200-1700 words",
        "10": "2200-3000 words",
    }
    target_length = DURATION_TARGETS.get(str(duration or ""), DURATION_TARGETS["3"])

    intensity_guidance = ""
    if tone in ("cinematic", "emotional") and intensity in ("soft", "balanced", "powerful"):
        intensity_guidance = f"- Intensity: {intensity} (soft/balanced/powerful)\n"

    audience_guidance = ""
    if tone in ("educational", "kids") and audience_level:
        audience_guidance = f"- Audience level: {audience_level}\n"

    prompt = f"""You are an expert cultural storyteller specializing in South Asian heritage.

Write a story about the following:
- Main topic: {topic}
- Specific subtopic: {subtopic}
- Language: {lang_name}
- Tone: {tone_guidance}
{intensity_guidance}{audience_guidance}

Requirements:
1. Create a compelling title
2. Write ONE canonical master story ({target_length})
3. Include cultural authenticity — use proper names, terms, and context
4. Keep paragraphs short for readability

Then create an audio narration script version adapted ONLY from the same master story:
- Rewrite for spoken delivery (shorter sentences, natural rhythm)
- Add pronunciation hints for cultural terms in parentheses where needed
- Keep cultural words intact
- Do NOT add new facts, scenes, characters, subplots, or a different ending
- Preserve the same plot, facts, characters, and ending as master_story

Return ONLY valid JSON (no markdown fences):
{{
  "title": "Story Title",
  "master_story": "Canonical story text...",
  "audio_script": "Narration-friendly script..."
}}"""

    last_error = "GEMINI_LANGUAGE_MISMATCH: empty response"
    for _ in range(2):
        text = _generate_text(prompt)
        result = _load_json_or_raise(text)
        if not isinstance(result, dict):
            raise NonRetryableServiceError("GEMINI_PARSE: expected JSON object for story package")

        master_story = (result.get("master_story") or "").strip()
        result["story_markdown"] = master_story

        if _validate_story_language(result, language):
            return result

        last_error = (
            "GEMINI_LANGUAGE_MISMATCH: generated story/audio script language does not match "
            f"requested language '{language}'"
        )

    raise NonRetryableServiceError(last_error)


def generate_segments(audio_script: str, language: str = "en") -> dict:
    """
    Segment script into TTS chunks. Defaults use Murf voices for India locales
    (en-IN, hi-IN, pa-IN / multilingual with pa support) matching story language.
    """
    lang_defaults = {
        "en": """
  - Narrator: "en-IN-priya"
  - Male characters: "en-IN-rohan"
  - Female characters: "en-IN-isha"
  - Child characters: "en-IN-aarav"
  - Elder/wise characters: "en-IN-eashwar"
""",
        "hi": """
  - Narrator: "hi-IN-shweta"
  - Male characters: "hi-IN-kabir"
  - Female characters: "hi-IN-ayushi"
  - Child characters: "hi-IN-amit"
  - Elder/wise characters: "hi-IN-shaan"
""",
        "pa": """
  - Narrator: "en-US-alicia"
  - Male characters: "en-US-zion"
  - Female characters: "de-DE-lia"
  - Child characters: "en-US-ariana"
  - Elder/wise characters: "en-US-caleb"
Use only these multilingual Punjabi-capable Falcon voices (they list pa-IN support in Murf) unless the narration clearly needs another voice ID from Murf's library that supports Punjabi (pa-IN).
""",
    }
    voice_rules = lang_defaults.get(language, lang_defaults["en"])
    ex_voice = {"en": "en-IN-priya", "hi": "hi-IN-shweta", "pa": "en-US-alicia"}.get(language, "en-IN-priya")

    prompt = f"""You are an audio production assistant. Given the narration script below, segment it into speaker chunks for multi-voice audio production.

Rules:
- Identify distinct speakers: "Narrator" for narration parts, and character names for dialogue
- Each segment should be a manageable chunk (1-4 sentences)
- Assign appropriate pauses between segments (200-800ms)
- For the voice_id field, use these defaults:{voice_rules}

Script:
{audio_script}

Return ONLY valid JSON (no markdown fences):
{{
  "segments": [
    {{"speaker": "Narrator", "text": "...", "voice_id": "{ex_voice}", "pause_ms": 400}},
    ...
  ],
  "voice_map": {{
    "Narrator": "{ex_voice}",
    ...
  }}
}}"""

    text = _generate_text(prompt)
    parsed = _load_json_or_raise(text)
    if not isinstance(parsed, dict):
        raise NonRetryableServiceError("GEMINI_PARSE: expected JSON object for segments")

    return parsed
