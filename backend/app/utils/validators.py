import re
import unicodedata

from fastapi import HTTPException

_MAX_AUDIO_SCRIPT_CHARS = 200_000
# Rough guardrail: script should not be mostly punctuation / symbols
_MIN_LETTER_RATIO = 0.05


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _has_disallowed_controls(text: str) -> bool:
    for ch in text:
        if ch in "\n\t":
            continue
        if unicodedata.category(ch) == "Cc":
            return True
    return False


def _letter_ratio(text: str) -> float:
    letters = sum(1 for ch in text if ch.isalpha())
    denom = max(len(text), 1)
    return letters / denom


def validate_audio_script_for_segmentation(
    audio_script: str,
    *,
    expected_language: str = "en",
) -> str:
    """
    Sanitize and validate user/stored audio script before Gemini segmentation.
    Raises HTTPException(400) on unusable input.
    """
    if not isinstance(audio_script, str):
        raise HTTPException(status_code=400, detail="Audio script must be a string")

    text = _normalize_newlines(audio_script.strip())
    if not text:
        raise HTTPException(status_code=400, detail="Audio script is empty")

    if len(text) > _MAX_AUDIO_SCRIPT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"Audio script too long (max {_MAX_AUDIO_SCRIPT_CHARS} characters)",
        )

    if "\x00" in text:
        raise HTTPException(status_code=400, detail="Audio script contains invalid characters")

    if _has_disallowed_controls(text):
        raise HTTPException(
            status_code=400,
            detail="Audio script contains disallowed control characters",
        )

    if _letter_ratio(text) < _MIN_LETTER_RATIO:
        raise HTTPException(
            status_code=400,
            detail="Audio script must contain readable text, not only punctuation or symbols",
        )

    # Light normalization: collapse excessive blank lines (keeps paragraph breaks)
    text = re.sub(r"\n{4,}", "\n\n\n", text)

    return text
