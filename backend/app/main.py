from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import get_settings
from app.routers.stories import router as stories_router

settings = get_settings()

app = FastAPI(
    title="Cultural Storyteller 2.0 API",
    version="1.0.0",
    description="Audio-first cultural story generation with Gemini + Murf",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url, "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(stories_router)


@app.get("/health")
def health():
    return {"status": "ok", "version": "1.0.0"}
