from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_service_key: str = ""
    gemini_api_key: str = ""
    murf_api_key: str = ""
    frontend_url: str = "http://localhost:3000"
    audio_bucket: str = "story-audio"

    class Config:
        env_file = ".env"


@lru_cache
def get_settings() -> Settings:
    return Settings()
