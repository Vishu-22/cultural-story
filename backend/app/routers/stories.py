import hashlib
import json
import uuid
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth import get_current_user_id
from app.core.retries import classify_exception
from app.models.schemas import (
    AudioRenderRequest,
    AudioRenderResponse,
    FeedbackRequest,
    SegmentRequest,
    SegmentResponse,
    StoryDetail,
    StoryListItem,
    StoryPackageRequest,
    StoryPackageResponse,
    StoryStatus,
    SubtopicsRequest,
    SubtopicsResponse,
    UpdateAudioScriptRequest,
    VALID_TRANSITIONS,
    VoiceMapUpdateRequest,
)
from app.services.audio_service import render_audio, upload_audio
from app.services.gemini_service import (
    generate_subtopics,
    generate_story_package,
    generate_segments,
)
from app.services.murf_service import get_available_voices
from app.services.supabase_client import get_supabase
from app.utils.validators import validate_audio_script_for_segmentation

router = APIRouter(prefix="/api", tags=["stories"])
VOICE_FALLBACKS = {
    "en": "en-IN-priya",
    "hi": "hi-IN-shweta",
    "pa": "en-US-alicia",
}


def _validate_transition(current: str, target: StoryStatus):
    try:
        current_status = StoryStatus(current)
    except ValueError:
        return
    allowed = VALID_TRANSITIONS.get(current_status, [])
    if target not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status transition: {current} -> {target.value}",
        )


def _normalize_segments(segments: list[Any]) -> list[dict[str, Any]]:
    return [
        (s.model_dump() if hasattr(s, "model_dump") else s.dict() if hasattr(s, "dict") else s)
        for s in segments
    ]


def _compute_render_hash(segments: list[dict[str, Any]], voice_map: dict[str, str], pacing: str) -> str:
    canonical = json.dumps(
        {
            "segments": segments,
            "voice_map": dict(sorted((voice_map or {}).items())),
            "pacing": pacing or "normal",
        },
        sort_keys=True,
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _derive_error_code(exc: Exception, fallback: str) -> tuple[str, bool]:
    msg = str(exc)
    if "GEMINI_PARSE" in msg:
        return "GEMINI_PARSE", False
    if "GEMINI_LANGUAGE_MISMATCH" in msg:
        return "GEMINI_LANGUAGE_MISMATCH", False
    if "MURF_VOICE_INVALID" in msg:
        return "MURF_VOICE_INVALID", False
    if "UPLOAD" in msg.upper():
        return "UPLOAD_FAILED", True
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return fallback, True
    retryable, code = classify_exception(exc)
    if code.startswith("HTTP_"):
        return code, retryable
    return fallback, retryable


def _clear_image_outputs(outputs: dict[str, Any]) -> dict[str, Any]:
    next_outputs = dict(outputs or {})
    next_outputs.pop("images_status", None)
    next_outputs.pop("images", None)
    next_outputs.pop("images_error", None)
    return next_outputs


def _mark_failed(
    sb,
    story_id: str,
    user_id: str,
    *,
    failed_step: str,
    error_code: str,
    message: str,
    retryable: bool,
):
    sb.table("stories").update(
        {
            "status": StoryStatus.FAILED.value,
            "failed_step": failed_step,
            "error_code": error_code,
            "last_error": message[:2000],
            "retryable": retryable,
        }
    ).eq("id", story_id).eq("user_id", user_id).execute()


def _apply_voice_fallback(
    language: str,
    voice_map: dict[str, str],
    segments: list[dict[str, Any]],
) -> tuple[dict[str, str], list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    allowed_voice_ids = {v.get("id") for v in get_available_voices(language) if v.get("id")}
    fallback = VOICE_FALLBACKS.get(language, VOICE_FALLBACKS["en"])

    corrected_map = dict(voice_map or {})
    for speaker, voice_id in list(corrected_map.items()):
        if voice_id not in allowed_voice_ids:
            corrected_map[speaker] = fallback
            warnings.append(f"Voice '{voice_id}' for speaker '{speaker}' replaced with '{fallback}'.")

    corrected_segments: list[dict[str, Any]] = []
    for seg in segments:
        seg_out = dict(seg)
        speaker = seg_out.get("speaker", "Narrator")
        selected = seg_out.get("voice_id") or corrected_map.get(speaker)
        if selected not in allowed_voice_ids:
            selected = corrected_map.get(speaker) or fallback
        seg_out["voice_id"] = selected
        corrected_map.setdefault(speaker, selected)
        corrected_segments.append(seg_out)

    return corrected_map, corrected_segments, warnings


# ---------- Subtopics ----------

@router.post("/subtopics", response_model=SubtopicsResponse)
def create_subtopics(req: SubtopicsRequest, current_user_id: str = Depends(get_current_user_id)):
    sb = get_supabase()
    story_id = str(uuid.uuid4())
    sb.table("stories").insert({
        "id": story_id,
        "user_id": current_user_id,
        "topic": req.topic,
        "language": req.language.value,
        "tone": "educational",
        "status": StoryStatus.SUBTOPICS_GENERATING.value,
        "retryable": True,
        "outputs": {},
    }).execute()

    try:
        subtopics = generate_subtopics(req.topic, req.language.value)
    except Exception as exc:
        error_code, retryable = _derive_error_code(exc, "GEMINI_TIMEOUT")
        _mark_failed(
            sb,
            story_id,
            current_user_id,
            failed_step="subtopics_generating",
            error_code=error_code,
            message=str(exc),
            retryable=retryable,
        )
        raise HTTPException(status_code=500, detail=f"Subtopic generation failed: {error_code}")

    sb.table("stories").update({
        "status": StoryStatus.SUBTOPICS_READY.value,
        "failed_step": None,
        "error_code": None,
        "last_error": None,
        "retryable": True,
        "outputs": {"subtopics": subtopics},
    }).eq("id", story_id).eq("user_id", current_user_id).execute()

    return SubtopicsResponse(story_id=story_id, subtopics=subtopics)


@router.post("/subtopics/regenerate", response_model=SubtopicsResponse)
def regenerate_subtopics(
    story_id: str,
    req: SubtopicsRequest,
    current_user_id: str = Depends(get_current_user_id),
):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    sb.table("stories").update({
        "status": StoryStatus.SUBTOPICS_GENERATING.value,
    }).eq("id", story_id).eq("user_id", current_user_id).execute()

    try:
        subtopics = generate_subtopics(req.topic, req.language.value)
    except Exception as exc:
        error_code, retryable = _derive_error_code(exc, "GEMINI_TIMEOUT")
        _mark_failed(
            sb,
            story_id,
            current_user_id,
            failed_step="subtopics_generating",
            error_code=error_code,
            message=str(exc),
            retryable=retryable,
        )
        raise HTTPException(status_code=500, detail=f"Subtopic generation failed: {error_code}")

    outputs = row.data.get("outputs", {})
    outputs["subtopics"] = subtopics

    sb.table("stories").update({
        "outputs": outputs,
        "status": StoryStatus.SUBTOPICS_READY.value,
        "failed_step": None,
        "error_code": None,
        "last_error": None,
        "retryable": True,
    }).eq("id", story_id).eq("user_id", current_user_id).execute()

    return SubtopicsResponse(story_id=story_id, subtopics=subtopics)


# ---------- Story Package ----------

@router.post("/story-package", response_model=StoryPackageResponse)
def create_story_package(req: StoryPackageRequest, current_user_id: str = Depends(get_current_user_id)):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", req.story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    _validate_transition(row.data["status"], StoryStatus.STORY_GENERATING)
    sb.table("stories").update({"status": StoryStatus.STORY_GENERATING.value}).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    try:
        result = generate_story_package(
            topic=row.data["topic"],
            subtopic=req.chosen_subtopic,
            language=req.language.value,
            tone=req.tone.value,
            duration=req.duration,
            intensity=req.intensity,
            audience_level=req.audience_level,
        )
    except Exception as exc:
        error_code, retryable = _derive_error_code(exc, "GEMINI_TIMEOUT")
        _mark_failed(
            sb,
            req.story_id,
            current_user_id,
            failed_step="story_generating",
            error_code=error_code,
            message=str(exc),
            retryable=retryable,
        )
        raise HTTPException(status_code=500, detail=f"Story generation failed: {error_code}")

    outputs = _clear_image_outputs(row.data.get("outputs", {}))
    outputs["read_along"] = {"version": "rendered_audio_v1", "segments": []}
    sb.table("stories").update({
        "subtopic": req.chosen_subtopic,
        "tone": req.tone.value,
        "title": result["title"],
        "story_markdown": result["story_markdown"],
        "status": StoryStatus.STORY_READY.value,
        "outputs": outputs,
    }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    sb.table("stories").update({
        "audio_script": result["audio_script"],
        "status": StoryStatus.AUDIO_SCRIPT_READY.value,
        "failed_step": None,
        "error_code": None,
        "last_error": None,
        "retryable": True,
        "outputs": outputs,
    }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    return StoryPackageResponse(
        story_id=req.story_id,
        title=result["title"],
        story_markdown=result["story_markdown"],
        audio_script=result["audio_script"],
    )


# ---------- Audio Script Edit ----------

@router.patch("/stories/{story_id}/audio-script")
def update_audio_script(
    story_id: str,
    req: UpdateAudioScriptRequest,
    current_user_id: str = Depends(get_current_user_id),
):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("status")
        .eq("id", story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    sb.table("stories").update({
        "audio_script": req.audio_script,
        "status": StoryStatus.AUDIO_SCRIPT_READY.value,
        "failed_step": None,
        "error_code": None,
        "last_error": None,
        "retryable": True,
    }).eq("id", story_id).eq("user_id", current_user_id).execute()

    return {"ok": True}


# ---------- Segmentation ----------

@router.post("/tts/segment", response_model=SegmentResponse)
def create_segments(req: SegmentRequest, current_user_id: str = Depends(get_current_user_id)):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", req.story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    audio_script = req.audio_script or row.data.get("audio_script", "")
    if not audio_script:
        raise HTTPException(400, "No audio script available")
    audio_script = validate_audio_script_for_segmentation(
        audio_script,
        expected_language=row.data.get("language", "en"),
    )

    _validate_transition(row.data["status"], StoryStatus.SEGMENTING)
    sb.table("stories").update({
        "status": StoryStatus.SEGMENTING.value,
    }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    try:
        result = generate_segments(audio_script, row.data.get("language", "en"))
    except Exception as exc:
        error_code, retryable = _derive_error_code(exc, "GEMINI_TIMEOUT")
        _mark_failed(
            sb,
            req.story_id,
            current_user_id,
            failed_step="segmenting",
            error_code=error_code,
            message=str(exc),
            retryable=retryable,
        )
        raise HTTPException(status_code=500, detail=f"Segmentation failed: {error_code}")

    outputs = row.data.get("outputs", {})
    outputs["tts_segments"] = result["segments"]
    outputs["voice_map"] = result["voice_map"]

    sb.table("stories").update({
        "outputs": outputs,
        "status": StoryStatus.SEGMENTED.value,
        "failed_step": None,
        "error_code": None,
        "last_error": None,
        "retryable": True,
    }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    return SegmentResponse(
        story_id=req.story_id,
        segments=result["segments"],
        voice_map=result["voice_map"],
    )


# ---------- Voice Map Update ----------

@router.patch("/stories/{story_id}/voice-map")
def update_voice_map(
    story_id: str,
    req: VoiceMapUpdateRequest,
    current_user_id: str = Depends(get_current_user_id),
):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    outputs = row.data.get("outputs", {})
    outputs["voice_map"] = req.voice_map
    if req.segments:
        outputs["tts_segments"] = [s.model_dump() for s in req.segments]

    sb.table("stories").update({"outputs": outputs}).eq("id", story_id).eq("user_id", current_user_id).execute()
    return {"ok": True}


# ---------- Audio Render ----------

@router.post("/audio/render", response_model=AudioRenderResponse)
async def render_story_audio(req: AudioRenderRequest, current_user_id: str = Depends(get_current_user_id)):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", req.story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    outputs = row.data.get("outputs", {})
    segments = req.segments or [s for s in outputs.get("tts_segments", [])]
    voice_map = req.voice_map or outputs.get("voice_map", {})

    if not segments:
        raise HTTPException(400, "No segments available for rendering")

    seg_dicts = _normalize_segments(segments)
    pacing = req.pacing or "normal"
    render_hash = _compute_render_hash(seg_dicts, voice_map, pacing)
    current_status = row.data.get("status")
    if row.data.get("render_hash") == render_hash and current_status in (
        StoryStatus.AUDIO_RENDER_QUEUED.value,
        StoryStatus.AUDIO_RENDERING.value,
        StoryStatus.AUDIO_UPLOADING.value,
        StoryStatus.COMPLETE.value,
    ):
        return AudioRenderResponse(story_id=req.story_id, status=current_status, warnings=[])

    _validate_transition(current_status, StoryStatus.AUDIO_RENDER_QUEUED)
    render_job_id = str(uuid.uuid4())
    sb.table("stories").update(
        {
            "status": StoryStatus.AUDIO_RENDER_QUEUED.value,
            "render_job_id": render_job_id,
            "render_hash": render_hash,
            "failed_step": None,
            "error_code": None,
            "last_error": None,
            "retryable": True,
        }
    ).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    language = row.data.get("language", "en")
    voice_map, seg_dicts, warnings = _apply_voice_fallback(language, voice_map, seg_dicts)
    outputs["voice_map"] = voice_map
    outputs["tts_segments"] = seg_dicts
    sb.table("stories").update({"outputs": outputs}).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    current_render_step = "audio_rendering"
    sb.table("stories").update({
        "status": StoryStatus.AUDIO_RENDERING.value,
    }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

    try:
        mp3_data, duration, timeline = await render_audio(seg_dicts, voice_map, pacing)
        current_render_step = "audio_uploading"
        sb.table("stories").update({
            "status": StoryStatus.AUDIO_UPLOADING.value,
        }).eq("id", req.story_id).eq("user_id", current_user_id).execute()
        audio_url = upload_audio(mp3_data, req.story_id)

        outputs["audio"] = {
            "provider": "murf",
            "voice_ids": list(set(voice_map.values())),
            "mp3_url": audio_url,
        }
        outputs["read_along"] = {
            "version": "rendered_audio_v1",
            "segments": [
                {
                    "segment_index": item.get("segment_index"),
                    "speaker": item.get("speaker", "Narrator"),
                    "text": item.get("text", ""),
                    "start_ms": item.get("start_ms"),
                    "end_ms": item.get("end_ms"),
                    "pause_ms": item.get("pause_ms"),
                }
                for item in timeline
            ],
        }

        # Supabase column `audio_duration_seconds` is an integer, while
        # pydub returns a float. Round/cast so Postgres doesn't error.
        duration_seconds = float(duration)
        duration_seconds_int = int(round(duration_seconds))

        sb.table("stories").update({
            "audio_url": audio_url,
            "audio_duration_seconds": duration_seconds_int,
            "status": StoryStatus.COMPLETE.value,
            "failed_step": None,
            "error_code": None,
            "last_error": None,
            "retryable": True,
            "outputs": outputs,
        }).eq("id", req.story_id).eq("user_id", current_user_id).execute()

        return AudioRenderResponse(story_id=req.story_id, status="complete", warnings=warnings)
    except Exception as e:
        error_code, retryable = _derive_error_code(e, "MURF_TIMEOUT")
        _mark_failed(
            sb,
            req.story_id,
            current_user_id,
            failed_step=current_render_step,
            error_code=error_code,
            message=str(e),
            retryable=retryable,
        )
        raise HTTPException(500, f"Audio rendering failed: {error_code}")


# ---------- List / Detail ----------

@router.get("/stories", response_model=list[StoryListItem])
def list_stories(
    status: Optional[str] = None,
    language: Optional[str] = None,
    tone: Optional[str] = None,
    limit: int = Query(20, le=100),
    offset: int = 0,
    current_user_id: str = Depends(get_current_user_id),
):
    sb = get_supabase()
    query = sb.table("stories").select(
        "id, topic, subtopic, title, language, tone, status, audio_url, audio_duration_seconds, failed_step, error_code, last_error, retryable, render_job_id, render_hash, created_at"
    ).eq("user_id", current_user_id).order("created_at", desc=True).range(offset, offset + limit - 1)

    if status:
        query = query.eq("status", status)
    if language:
        query = query.eq("language", language)
    if tone:
        query = query.eq("tone", tone)

    try:
        result = query.execute()
    except Exception as exc:
        if "42703" in str(exc) and "failed_step" in str(exc):
            legacy_query = sb.table("stories").select(
                "id, topic, subtopic, title, language, tone, status, audio_url, audio_duration_seconds, created_at"
            ).eq("user_id", current_user_id).order("created_at", desc=True).range(offset, offset + limit - 1)
            if status:
                legacy_query = legacy_query.eq("status", status)
            if language:
                legacy_query = legacy_query.eq("language", language)
            if tone:
                legacy_query = legacy_query.eq("tone", tone)
            legacy_result = legacy_query.execute()
            normalized = []
            for row_data in legacy_result.data or []:
                row = dict(row_data)
                row.setdefault("failed_step", None)
                row.setdefault("error_code", None)
                row.setdefault("last_error", None)
                row.setdefault("retryable", True)
                row.setdefault("render_job_id", None)
                row.setdefault("render_hash", None)
                normalized.append(row)
            return normalized
        raise
    return result.data


@router.get("/stories/{story_id}", response_model=StoryDetail)
def get_story(story_id: str, current_user_id: str = Depends(get_current_user_id)):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("*")
        .eq("id", story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")
    outputs = row.data.get("outputs") or {}
    cleaned_outputs = _clear_image_outputs(outputs)
    if cleaned_outputs != outputs:
        sb.table("stories").update({"outputs": cleaned_outputs}).eq("id", story_id).eq("user_id", current_user_id).execute()
        row.data["outputs"] = cleaned_outputs
    return row.data


# ---------- Feedback ----------

@router.post("/stories/{story_id}/feedback")
def submit_feedback(
    story_id: str,
    req: FeedbackRequest,
    current_user_id: str = Depends(get_current_user_id),
):
    sb = get_supabase()
    row = (
        sb.table("stories")
        .select("outputs")
        .eq("id", story_id)
        .eq("user_id", current_user_id)
        .single()
        .execute()
    )
    if not row.data:
        raise HTTPException(404, "Story not found")

    outputs = row.data.get("outputs", {})
    outputs["feedback"] = {
        "cultural_accuracy": req.cultural_accuracy,
        "comment": req.comment,
    }

    sb.table("stories").update({"outputs": outputs}).eq("id", story_id).eq("user_id", current_user_id).execute()
    return {"ok": True}


# ---------- Voices ----------

@router.get("/voices")
def list_voices(language: Optional[str] = None):
    """
    List Murf voices, optionally filtered by story language.

    language uses our internal codes (India-focused):
      - "en" — English (India): en-IN catalog or voices that support en-IN
      - "hi" — Hindi (India): hi-IN
      - "pa" — Punjabi (India): pa-IN or voices that list pa-IN in Murf supportedLocales
    """
    return get_available_voices(language)
