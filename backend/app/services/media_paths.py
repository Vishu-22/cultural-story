from app.config import get_settings


def get_story_media_bucket() -> str:
    return get_settings().audio_bucket


def build_story_audio_path(story_id: str) -> str:
    return f"{story_id}/audio/final.mp3"
