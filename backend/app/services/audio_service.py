from io import BytesIO
import re
from typing import Any, Dict, List, Tuple

from pydub import AudioSegment

from app.core.retries import run_with_retries
from app.services.media_paths import build_story_audio_path, get_story_media_bucket
from app.services.murf_service import synthesize_segment
from app.services.supabase_client import get_supabase

PAUSE_MARKER_MS = 450


def _prepare_tts_text(raw_text: str) -> tuple[str, int]:
    """
    Clean script annotations before sending text to TTS.
    Converts [Pause] markers to extra pause duration and removes parenthetical
    pronunciation hints from spoken text.
    """
    text = raw_text or ""
    pause_count = len(re.findall(r"\[\s*pause\s*\]", text, flags=re.IGNORECASE))
    extra_pause_ms = pause_count * PAUSE_MARKER_MS
    text = re.sub(r"\[\s*pause\s*\]", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text, extra_pause_ms


async def render_audio(
    segments: List[Dict[str, Any]],
    voice_map: Dict[str, str],
    pacing: str = "normal",
) -> Tuple[bytes, float, List[Dict[str, Any]]]:
    """
    Given TTS segments and a voice map, call Murf TTS for each segment,
    stitch the MP3 chunks together with pauses, and return (mp3_bytes, duration_seconds).
    """
    pacing_factor = {
        "fast": 0.5,
        "normal": 1.0,
        "slow": 1.5,
    }.get(pacing, 1.0)

    combined = AudioSegment.silent(duration=0)
    current_ms = 0
    timeline: List[Dict[str, Any]] = []

    for idx, seg in enumerate(segments):
        speaker = seg.get("speaker", "Narrator")
        raw_text = seg.get("text", "")
        text, extra_pause_ms = _prepare_tts_text(raw_text)
        pause_ms = int(seg.get("pause_ms", 400) * pacing_factor) + extra_pause_ms

        voice_id = seg.get("voice_id") or voice_map.get(speaker) or "en-IN-priya"

        try:
            mp3_bytes = await synthesize_segment(text, voice_id)
        except Exception as e:
            raise

        try:
            audio_chunk = AudioSegment.from_file(BytesIO(mp3_bytes), format="mp3")
        except Exception as e:
            raise

        chunk_duration_ms = len(audio_chunk)
        start_ms = current_ms
        end_ms = start_ms + chunk_duration_ms
        timeline.append(
            {
                "segment_index": idx,
                "speaker": speaker,
                "text": text,
                "start_ms": int(start_ms),
                "end_ms": int(end_ms),
                "duration_ms": int(chunk_duration_ms),
                "pause_ms": int(pause_ms),
            }
        )

        combined += audio_chunk
        current_ms = end_ms
        if pause_ms > 0:
            combined += AudioSegment.silent(duration=pause_ms)
            current_ms += pause_ms

    out_buffer = BytesIO()
    try:
        combined.export(out_buffer, format="mp3")
    except Exception as e:
        raise
    mp3_data = out_buffer.getvalue()
    duration_seconds = combined.duration_seconds
    return mp3_data, float(duration_seconds), timeline


def upload_audio(mp3_data: bytes, story_id: str) -> str:
    """
    Upload the rendered MP3 to Supabase storage and return its public URL.
    """
    sb = get_supabase()
    bucket = get_story_media_bucket()
    path = build_story_audio_path(story_id)

    def _upload():
        sb.storage.from_(bucket).upload(
            path,
            mp3_data,
            {"content-type": "audio/mpeg", "upsert": "true"},
        )
        return sb.storage.from_(bucket).get_public_url(path)

    public_url = run_with_retries(_upload, operation="supabase.upload_audio")
    if isinstance(public_url, dict):
        return public_url.get("publicUrl") or public_url.get("public_url") or path
    return str(public_url)

    