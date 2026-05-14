# Cultural Storyteller V1 - Final LLM Project Report

This document is designed as a feed-ready project report for another LLM (audit, handoff, PM reporting, roadmap planning, or technical due diligence).

---

## 1) Project Snapshot

- **Project name:** Cultural Storyteller V1
- **Primary goal:** Generate culturally grounded stories and produce narrated MP3 audio with multi-speaker voice mapping.
- **User journey:** Topic -> subtopics -> story package -> script edit -> segmentation -> voice mapping -> audio render -> playback/feedback.
- **Current stack:**
  - Frontend: Next.js 16.1.6, React 19, TypeScript, Tailwind, Supabase JS
  - Backend: FastAPI, Pydantic, Supabase Python client, Gemini (`google-generativeai`), Murf API, pydub
  - Data/storage: Supabase Postgres (`stories`), Supabase Storage bucket for audio

---

## 2) Business and Product Objectives

1. Let users quickly generate culturally authentic stories in `en`, `hi`, or `pa`.
2. Preserve a canonical text story and a spoken-optimized audio script.
3. Convert scripts into TTS-ready multi-speaker segments.
4. Synthesize final downloadable audio.
5. Keep each user isolated to their own stories.

---

## 3) Codebase Layout

## Root
- `backend/` - FastAPI API, orchestration, services, schema
- `frontend/` - Next.js app (landing, auth, dashboard, story workflow UI)
- `PROJECT_ARC_FULLSTACK_AUDIT.md` - earlier architecture audit artifact

## Backend key files
- `backend/app/main.py` - FastAPI app bootstrap + CORS + router mounting
- `backend/app/routers/stories.py` - primary API orchestration layer
- `backend/app/models/schemas.py` - request/response + state transitions
- `backend/app/services/gemini_service.py` - subtopics/story/segmentation generation
- `backend/app/services/murf_service.py` - voice list + synthesis
- `backend/app/services/audio_service.py` - segment cleanup + stitch + upload
- `backend/app/auth.py` - bearer token validation and user id extraction
- `backend/app/utils/validators.py` - audio script validation before segmentation
- `backend/schema.sql` - DB table + enum + RLS policies

## Frontend key files
- `frontend/src/lib/api.ts` - centralized API client
- `frontend/src/context/AuthContext.tsx` - auth state
- `frontend/src/app/page.tsx` - marketing/landing
- `frontend/src/app/dashboard/page.tsx` - user story list and quick actions
- `frontend/src/app/stories/new/page.tsx` - creation flow
- `frontend/src/app/stories/[id]/edit/page.tsx` - canonical story/script editing
- `frontend/src/app/stories/[id]/voices/page.tsx` - segment + voice mapping + render trigger
- `frontend/src/app/stories/[id]/page.tsx` - result/playback/feedback

---

## 4) Feature Inventory (Implemented)

## Story Generation
- Topic input + language selection
- Subtopic generation
- Story package generation (title + canonical story + narration script)
- Advanced generation controls:
  - Duration (`1/3/5/10` min)
  - Intensity (tone-dependent)
  - Audience level (tone-dependent)

## Editing
- Separate canonical story and audio script
- Save edited script
- Regenerate story package
- Step-wise workflow progression

## Segmentation + Voice
- Segment narration into speaker chunks
- Auto-create `voice_map`
- Voice language filtering
- Manual per-speaker voice reassignment
- Regenerate segments
- Save updated voice map and segment list
- Pacing selection (`slow/normal/fast`)

## Audio Rendering
- Segment-by-segment TTS synthesis
- Stitching with dynamic pauses
- Upload MP3 to Supabase Storage
- Save URL + duration in story
- Result page rendering states and polling

## Dashboard and Playback
- Story list with status chips
- Inline playback and download when `audio_url` available
- View details action
- Duplicate/clone shortcut **removed** (UI cleanup; clone flow was not wired end-to-end)

## Auth and Ownership
- Bearer auth on backend endpoints
- Story access filtered by authenticated `user_id` at API query/update layer
- RLS policies present in SQL (primarily relevant for anon/JWT direct DB access)

---

## 5) API Surface (Operational Contract)

Base path: `/api`

## Core creation/edit
- `POST /subtopics`
- `POST /subtopics/regenerate?story_id=...`
- `POST /story-package`
- `PATCH /stories/{story_id}/audio-script`

## Segmentation/voice/audio
- `POST /tts/segment`
- `PATCH /stories/{story_id}/voice-map`
- `POST /audio/render`
- `GET /voices?language=en|hi|pa`

## Retrieval/feedback
- `GET /stories?status=&language=&tone=&limit=&offset=`
- `GET /stories/{story_id}`
- `POST /stories/{story_id}/feedback`

Health:
- `GET /health`

---

## 6) Data Model and Lifecycle

## Core table
`stories` includes (key columns):
- identity: `id`, `user_id`
- content: `topic`, `subtopic`, `title`, `story_markdown`, `audio_script`
- controls: `language`, `tone`
- media/result: `audio_url`, `audio_duration_seconds`, `outputs` (jsonb)
- state/error: `status`, `failed_step`, `error_code`, `last_error`, `retryable`
- metadata: `render_job_id`, `render_hash`, `created_at`, `updated_at`

## Status progression (effective)
`draft`/`subtopics_ready` -> `story_ready` -> `audio_script_ready` -> `segmenting`/`segmented` -> `audio_render_queued` -> `audio_rendering` -> `audio_uploading` -> `complete` or `failed`.

---

## 7) Minute-to-Minute Runtime Flow (Typical 3-minute Story)

This is an execution-level timeline you can use for reporting and SRE-style trace narration.

## T+00:00 to T+00:20 - Idea to subtopics
1. User submits topic + language.
2. Frontend calls `POST /subtopics`.
3. Backend creates story row with `user_id`.
4. Gemini returns subtopics list.
5. Backend saves subtopics in `outputs`, status -> `subtopics_ready`.

## T+00:20 to T+01:00 - Story package generation
1. User chooses subtopic, tone, advanced options.
2. Frontend calls `POST /story-package`.
3. Gemini returns `title`, `master_story`, `audio_script`.
4. Backend maps `master_story -> story_markdown`.
5. Status -> `story_ready` then `audio_script_ready`.

## T+01:00 to T+02:00 - Script curation
1. User edits audio script in editor.
2. Frontend calls `PATCH /stories/{id}/audio-script` on save/continue.
3. Backend persists script and confirms status readiness for segmentation.

## T+02:00 to T+03:00 - Segmentation and voices
1. Frontend calls `POST /tts/segment`.
2. Backend validates script (`validators.py`) and language context.
3. Gemini generates `segments[]` and `voice_map`.
4. Backend stores both in `outputs`.
5. User optionally adjusts voices and pacing; saves via `PATCH /voice-map`.

## T+03:00 onward - Audio synthesis/render
1. Frontend calls `POST /audio/render`.
2. Backend marks render statuses through queue/render/upload phases.
3. For each segment:
   - clean text and pause markers
   - synthesize via Murf
   - decode MP3 chunk and append
4. Stitch final MP3.
5. Upload to Supabase Storage and persist `audio_url` + duration.
6. Status -> `complete`.
7. Result page polls until render finishes and then displays playback.

Note: real timings vary significantly by story length, provider latency, and segment count.

---

## 8) Reliability and Bug History (Recent Practical Fixes)

## A) Missing validator import crash
- Issue: backend startup failed because `validate_audio_script_for_segmentation` import target was missing.
- Cause: `backend/app/utils/validators.py` had become empty.
- Resolution: validator function restored and wired.

## B) Hydration mismatch in theme toggle
- Issue: SSR/client icon mismatch (`system` server vs `dark` client from localStorage) caused recoverable hydration error.
- Resolution: defer localStorage-driven theme until mount, keep deterministic initial render.

## C) Segmentation first-run error then later success
- Issue observed: initial segmentation UI error on first try, then success after delay.
- Cause pattern: duplicate in-flight requests (dev Strict Mode/effect timing) leading to status transition conflicts.
- Resolution: in-flight deduping in voices page + timeout hardening for long segment requests.

## D) Dashboard duplicate action confusion
- Issue: duplicate/clone button visible but clone behavior not implemented in `/stories/new`.
- Resolution: removed duplicate/clone UI actions from dashboard.

## E) Image generation pipeline
- Project currently focuses on audio-first path; image-generation pipeline pieces were removed in this iteration.

---

## 9) Security Model

## API-layer controls
- Every story route uses authenticated user resolution from bearer token (`auth.py`).
- Story queries/updates include `user_id == current_user_id` filtering.

## DB-level controls
- SQL includes RLS policies on `stories` for owner-only CRUD.
- Important nuance: backend service-role usage bypasses RLS, so API-layer filtering remains critical.

## Secret handling
- Sensitive keys are expected in backend env:
  - Supabase service key
  - Gemini API key
  - Murf API key

---

## 10) Known Gaps / Constraints

1. Limited formal test coverage (unit/integration/e2e) in current repo state.
2. Rendering runs in request lifecycle (not queue workers), so long jobs can tie request capacity.
3. LLM output resilience depends on JSON compliance and parser repair; semantic consistency checks are limited.
4. Murf/Gemini API behavior introduces external latency and failure variance.
5. In-memory caching does not survive process restarts and does not scale horizontally.

---

## 11) Observability Readiness

Current:
- Basic exceptions and state writes.
- Some retry wrappers for transient failures.

Recommended:
1. Structured request tracing with correlation IDs.
2. Provider-level latency/error metrics (Gemini, Murf, Supabase).
3. Story-state transition audit log with causality fields.
4. Dashboard for render throughput, p95 render time, fail ratio by step.

---

## 12) Future Scope (Roadmap)

## Product
1. True story cloning workflow (prefill from existing story and track lineage).
2. Team/organization workspaces with shared story libraries.
3. Multi-export targets (podcast package, subtitles, scene markers).
4. Voice style presets and reusable narrator packs.

## Platform
1. Job queue + worker model for segmentation/render workloads.
2. Idempotent render orchestration and cancellation support.
3. Persistent distributed cache for synthesized segments.
4. Webhook/event-driven progress updates to avoid frequent polling.

## AI Quality
1. Semantic consistency validator: `audio_script` must not drift from canonical story.
2. Cultural authenticity scoring and review pipeline.
3. Automatic fallback prompts when JSON parse confidence is low.
4. Controlled multilingual transliteration/pronunciation layer.

## Reliability/Security
1. Full contract tests for all API request/response schemas.
2. Role-based admin ops and audit exports.
3. Secret scanning + CI policy checks.
4. Hardened rate limiting and abuse controls per user/API key.

---

## 13) Report-Ready Metrics You Can Track Next

Use these KPIs for weekly project reports:

- Story creation completion rate (`subtopics_ready` -> `complete`)
- Median time from story start to complete audio
- Segmentation success rate on first attempt
- Audio render failure rate by `error_code`
- Average segments per story by language/tone
- Cost per completed audio story (Gemini + Murf usage)
- User retention by stories generated/week

---

## 14) Prompt Block for External LLM (Copy-Paste)

Use this with another model:

> You are reviewing a full-stack AI story-to-audio product.  
> Read this project report and output:  
> 1) architecture assessment  
> 2) top 10 risks (ranked)  
> 3) missing tests and why they matter  
> 4) scaling bottlenecks  
> 5) security concerns  
> 6) a prioritized 30/60/90-day execution plan with engineering milestones and acceptance criteria.  
> Be evidence-driven and specific.

---

## 15) Current Status Summary

- End-to-end audio pipeline is implemented and operational.
- User story isolation is implemented at API query/update level.
- Dashboard clone shortcut has been removed to avoid dead-end UX.
- Theme hydration mismatch and segmentation first-run instability were addressed.
- Project is in a strong prototype/early-production shape with clear paths for reliability hardening and scale.
