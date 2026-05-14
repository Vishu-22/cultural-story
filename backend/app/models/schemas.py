from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum


class Language(str, Enum):
    ENGLISH = "en"
    HINDI = "hi"
    PUNJABI = "pa"


class Tone(str, Enum):
    EDUCATIONAL = "educational"
    CINEMATIC = "cinematic"
    EMOTIONAL = "emotional"
    KIDS = "kids"


class StoryStatus(str, Enum):
    DRAFT = "draft"
    SUBTOPICS_GENERATING = "subtopics_generating"
    SUBTOPICS_READY = "subtopics_ready"
    STORY_GENERATING = "story_generating"
    STORY_READY = "story_ready"
    AUDIO_SCRIPT_READY = "audio_script_ready"
    SEGMENTING = "segmenting"
    SEGMENTED = "segmented"
    AUDIO_RENDER_QUEUED = "audio_render_queued"
    AUDIO_RENDERING = "audio_rendering"
    AUDIO_UPLOADING = "audio_uploading"
    COMPLETE = "complete"
    FAILED = "failed"


VALID_TRANSITIONS: dict[StoryStatus, list[StoryStatus]] = {
    StoryStatus.DRAFT: [StoryStatus.SUBTOPICS_GENERATING, StoryStatus.SUBTOPICS_READY],
    StoryStatus.SUBTOPICS_GENERATING: [StoryStatus.SUBTOPICS_READY, StoryStatus.FAILED],
    StoryStatus.SUBTOPICS_READY: [StoryStatus.SUBTOPICS_GENERATING, StoryStatus.STORY_GENERATING, StoryStatus.FAILED],
    StoryStatus.STORY_GENERATING: [StoryStatus.STORY_READY, StoryStatus.FAILED],
    StoryStatus.STORY_READY: [StoryStatus.AUDIO_SCRIPT_READY, StoryStatus.STORY_GENERATING, StoryStatus.FAILED],
    StoryStatus.AUDIO_SCRIPT_READY: [StoryStatus.SEGMENTING, StoryStatus.SEGMENTED, StoryStatus.STORY_GENERATING, StoryStatus.FAILED],
    StoryStatus.SEGMENTING: [StoryStatus.SEGMENTED, StoryStatus.FAILED],
    StoryStatus.SEGMENTED: [StoryStatus.SEGMENTING, StoryStatus.AUDIO_RENDER_QUEUED, StoryStatus.AUDIO_SCRIPT_READY, StoryStatus.FAILED],
    StoryStatus.AUDIO_RENDER_QUEUED: [StoryStatus.AUDIO_RENDERING, StoryStatus.FAILED],
    StoryStatus.AUDIO_RENDERING: [StoryStatus.AUDIO_UPLOADING, StoryStatus.FAILED],
    StoryStatus.AUDIO_UPLOADING: [StoryStatus.COMPLETE, StoryStatus.FAILED],
    StoryStatus.COMPLETE: [StoryStatus.AUDIO_RENDER_QUEUED, StoryStatus.SEGMENTING, StoryStatus.AUDIO_SCRIPT_READY, StoryStatus.FAILED],
    StoryStatus.FAILED: [StoryStatus.SUBTOPICS_GENERATING, StoryStatus.STORY_GENERATING, StoryStatus.SEGMENTING, StoryStatus.AUDIO_RENDER_QUEUED],
}


class TTSSegment(BaseModel):
    speaker: str
    text: str
    voice_id: Optional[str] = None
    pause_ms: Optional[int] = 400
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None


class ReadAlongSegment(BaseModel):
    segment_index: Optional[int] = None
    speaker: str
    text: str
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None
    pause_ms: Optional[int] = None


class StoryReadAlong(BaseModel):
    version: Optional[str] = None
    segments: list[ReadAlongSegment] = Field(default_factory=list)


class StoryOutputs(BaseModel):
    subtopics: Optional[list[str]] = None
    tts_segments: Optional[list[TTSSegment]] = None
    voice_map: Optional[dict[str, str]] = None
    audio: Optional[dict] = None
    read_along: Optional[StoryReadAlong] = None
    feedback: Optional[dict] = None


# --- Request models ---

class SubtopicsRequest(BaseModel):
    topic: str
    language: Language = Language.ENGLISH


class StoryPackageRequest(BaseModel):
    story_id: str
    chosen_subtopic: str
    language: Language = Language.ENGLISH
    tone: Tone = Tone.EDUCATIONAL
    duration: Optional[str] = None  # "1" | "3" | "5" | "10"
    intensity: Optional[str] = None  # "soft" | "balanced" | "powerful"
    audience_level: Optional[str] = None  # "6-10" | "11-15" | "16+" | "adults"


class SegmentRequest(BaseModel):
    story_id: str
    audio_script: Optional[str] = None


class AudioRenderRequest(BaseModel):
    story_id: str
    voice_map: Optional[dict[str, str]] = None
    segments: Optional[list[TTSSegment]] = None
    pacing: Optional[str] = "normal"


class UpdateAudioScriptRequest(BaseModel):
    audio_script: str


class VoiceMapUpdateRequest(BaseModel):
    voice_map: dict[str, str]
    segments: Optional[list[TTSSegment]] = None


class FeedbackRequest(BaseModel):
    cultural_accuracy: int = Field(ge=1, le=5)
    comment: Optional[str] = None


# --- Response models ---

class SubtopicsResponse(BaseModel):
    story_id: str
    subtopics: list[str]


class StoryPackageResponse(BaseModel):
    story_id: str
    title: str
    story_markdown: str
    audio_script: str


class SegmentResponse(BaseModel):
    story_id: str
    segments: list[TTSSegment]
    voice_map: dict[str, str]


class AudioRenderResponse(BaseModel):
    story_id: str
    status: str
    warnings: Optional[list[str]] = None


class StoryListItem(BaseModel):
    id: str
    topic: str
    subtopic: Optional[str] = None
    title: Optional[str] = None
    language: str
    tone: str
    status: str
    audio_url: Optional[str] = None
    audio_duration_seconds: Optional[int] = None
    failed_step: Optional[str] = None
    error_code: Optional[str] = None
    last_error: Optional[str] = None
    retryable: Optional[bool] = None
    render_job_id: Optional[str] = None
    render_hash: Optional[str] = None
    created_at: Optional[str] = None


class StoryDetail(StoryListItem):
    story_markdown: Optional[str] = None
    audio_script: Optional[str] = None
    outputs: Optional[StoryOutputs | dict] = None
