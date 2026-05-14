# Cultural Storyteller V1 - Full Project Arc (Backend + Frontend)

This document captures the full system flow, architecture, contracts, and known risk areas so another LLM can verify implementation quality and identify bugs/regressions.

---

## 1) Product Purpose

Cultural Storyteller generates culturally grounded stories and narrated audio in multiple languages.

Primary experience:
1. User enters a topic.
2. System generates subtopics.
3. User picks language/tone and advanced settings.
4. System generates a canonical story + narration script.
5. User edits script.
6. System segments script for TTS and maps voices.
7. System synthesizes and stitches audio.
8. User reviews/listens on result page and can submit feedback.

Supported story languages:
- `en` (English)
- `hi` (Hindi)
- `pa` (Punjabi)

Supported tones:
- `educational`
- `cinematic`
- `emotional`
- `kids`

---

## 2) High-Level Architecture

### Frontend
- Framework: Next.js App Router (TypeScript)
- Auth: Supabase auth client in context
- API access: `frontend/src/lib/api.ts`
- Main story pages:
  - `frontend/src/app/stories/new/page.tsx`
  - `frontend/src/app/stories/[id]/edit/page.tsx`
  - `frontend/src/app/stories/[id]/voices/page.tsx`
  - `frontend/src/app/stories/[id]/page.tsx`
- Landing page:
  - `frontend/src/app/page.tsx`

### Backend
- Framework: FastAPI
- Single main router:
  - `backend/app/routers/stories.py`
- Request/response models:
  - `backend/app/models/schemas.py`
- Domain services:
  - `backend/app/services/gemini_service.py` (content generation + segmentation prompt)
  - `backend/app/services/murf_service.py` (voice catalog + TTS synthesis)
  - `backend/app/services/audio_service.py` (text cleanup, audio stitching, upload)
  - `backend/app/services/supabase_client.py` (DB/storage client creation)
- Config:
  - `backend/app/config.py`

### External Dependencies
- Gemini API (story/subtopic/segment generation)
- Murf API (voice list + speech synthesis)
- Supabase (stories table + storage bucket)
- pydub/ffmpeg path for MP3 decoding and stitching

---

## 3) Data Model and Status Lifecycle

### Core story record (Supabase `stories` row)
Key persisted columns inferred from usage:
- `id`, `topic`, `subtopic`, `title`
- `language`, `tone`
- `story_markdown`, `audio_script`
- `audio_url`, `audio_duration_seconds`
- `status`
- `outputs` (JSON blob carrying subtopics, segments, voice map, audio metadata, feedback)

### Status enum
Defined in `schemas.py`:
- `draft`
- `subtopics_ready`
- `story_ready`
- `audio_script_ready`
- `segmented`
- `audio_rendering`
- `complete`
- `failed`

### Transition map
`VALID_TRANSITIONS` exists and is partially enforced via `_validate_transition(...)` in story-package route.

Important observation:
- `create_subtopics` inserts directly with `subtopics_ready` (skips `draft` at creation).
- Only story package route validates transition explicitly.
- Other transitions are mostly write-through updates (less strict).

---

## 4) API Contract (Backend ↔ Frontend)

All frontend calls are centralized in `frontend/src/lib/api.ts`.

### Story generation and editing
- `POST /api/subtopics`
  - req: `{ topic, language }`
  - res: `{ story_id, subtopics[] }`

- `POST /api/subtopics/regenerate?story_id=...`
  - req: `{ topic, language }`
  - res: `{ story_id, subtopics[] }`

- `POST /api/story-package`
  - req:
    - `story_id`
    - `chosen_subtopic`
    - `language`
    - `tone`
    - optional: `duration`, `intensity`, `audience_level`
  - res: `{ story_id, title, story_markdown, audio_script }`

- `PATCH /api/stories/{story_id}/audio-script`
  - req: `{ audio_script }`
  - res: `{ ok: true }`

### Audio prep/render
- `POST /api/tts/segment`
  - req: `{ story_id, audio_script? }`
  - res: `{ story_id, segments[], voice_map{} }`

- `PATCH /api/stories/{story_id}/voice-map`
  - req: `{ voice_map, segments? }`
  - res: `{ ok: true }`

- `POST /api/audio/render`
  - req: `{ story_id, voice_map?, segments?, pacing? }`
  - res: `{ story_id, status }`

### Retrieval + feedback + voice library
- `GET /api/stories?status=&language=&tone=&limit=&offset=`
- `GET /api/stories/{story_id}`
- `POST /api/stories/{story_id}/feedback`
  - req: `{ cultural_accuracy(1..5), comment? }`

- `GET /api/voices?language=en|hi|pa`

---

## 5) Canonical Story Model (Conflict Prevention)

Current canonical model in `gemini_service.generate_story_package(...)`:
- Prompt asks Gemini to return:
  - `title`
  - `master_story` (canonical)
  - `audio_script` (spoken rewrite derived only from master story)
- Backend sets:
  - `story_markdown = master_story`

Benefits:
- Prevents drift between readable story and narration script.
- Constrains model from inventing new scenes in audio script.

Remaining risk:
- LLM can still violate instructions subtly (hallucinated details) unless validated.
- No automated semantic diff currently verifies script fidelity to master story.

---

## 6) Frontend Page-by-Page Flow

### 6.1 Create Story (`/stories/new`)
File: `frontend/src/app/stories/new/page.tsx`

Step flow:
1. Topic entry.
2. Settings selection:
   - language/tone
   - advanced controls:
     - `duration` ("1","3","5","10")
     - `intensity` for cinematic/emotional
     - `audience_level` for educational/kids
3. Subtopic selection/custom input.
4. Calls `createStoryPackage(...)`.
5. Navigates to `/stories/{id}/edit`.

### 6.2 Edit Story (`/stories/[id]/edit`)
File: `frontend/src/app/stories/[id]/edit/page.tsx`

Behavior:
- Fetches story detail.
- Shows story markdown (left) and editable audio script (right).
- Actions:
  - regenerate via `/story-package` using existing subtopic/language/tone
  - save script via PATCH audio-script
  - local undo stack for script versions
  - copy selected text from rendered story into script
- Next button routes to voices page, saving if changed.

### 6.3 Voices & Segments (`/stories/[id]/voices`)
File: `frontend/src/app/stories/[id]/voices/page.tsx`

Behavior:
- Fetch story and voice list (by story language).
- Loads existing `outputs.tts_segments` and `outputs.voice_map` if present, otherwise creates segments.
- User can:
  - change voice per speaker
  - change voice language filter (`en`, `hi`, `pa`, all)
  - regenerate segments
  - choose pacing (`slow`, `normal`, `fast`)
  - save voice map/segments
  - render final audio
- On render success routes to result page.

### 6.4 Story Result (`/stories/[id]`)
File: `frontend/src/app/stories/[id]/page.tsx`

Behavior:
- Polls story while status is `audio_rendering`.
- Shows audio player, metadata chips, action buttons, collapsible full story.
- Handles failed status with retry link to voices page.
- Accepts feedback (cultural accuracy + optional comment).

---

## 7) Backend Service Deep Dive

### 7.1 Gemini service
File: `backend/app/services/gemini_service.py`

Responsibilities:
- `generate_subtopics(topic, language)` -> strict JSON array of 10 strings.
- `generate_story_package(...)` -> canonical package generation with advanced options.
- `generate_segments(audio_script, language)` -> speaker chunks + default voice suggestions.

Important defaults:
- Duration map:
  - 1 min: 250-400 words
  - 3 min: 700-1000 words
  - 5 min: 1200-1700 words
  - 10 min: 2200-3000 words

Potential fragility:
- JSON parsing assumes model compliance; malformed LLM output throws.
- No retries/repair parser for invalid JSON.
- Punjabi default voice IDs include non-`pa-IN` primary IDs (multilingual fallback strategy).

### 7.2 Murf service
File: `backend/app/services/murf_service.py`

Responsibilities:
- Synthesize each segment (`synthesize_segment`).
- Maintain in-memory cache by hash(voice_id + text).
- Fetch and cache voice catalog for 1 hour.
- Filter voices by language-region mapping via `_voice_matches_region`.

Notable behavior:
- TTS has exponential backoff retries.
- Voice list fetch has static fallback list if API fails.
- If language filter yields no matches, returns full list fallback.

### 7.3 Audio service
File: `backend/app/services/audio_service.py`

Responsibilities:
- `_prepare_tts_text(raw_text)`:
  - remove `[Pause]` markers from spoken text
  - convert pause markers to additional silence
  - remove parenthetical pronunciation hints
  - normalize whitespace/punctuation
- `render_audio(...)`:
  - resolve speaker voice
  - synthesize each segment
  - decode MP3 bytes with pydub
  - append pause
  - export combined MP3
- `upload_audio(...)`:
  - writes `stories/{story_id}.mp3` in Supabase bucket
  - upserts and returns public URL

### 7.4 Router orchestration
File: `backend/app/routers/stories.py`

Orchestrates all user-facing flows:
- Story lifecycle writes to Supabase.
- Segmentation and voice map persistence in `outputs`.
- Audio render path normalizes segment objects to dicts before calling `render_audio`.
- Casts float duration to integer for DB compatibility.
- Marks status `failed` on render exceptions and returns HTTP 500.

---

## 8) Critical Path: End-to-End Audio Pipeline

1. `POST /subtopics` creates story row and subtopic options.
2. `POST /story-package` generates title + canonical master story + audio script.
3. User edits script (optional), `PATCH /audio-script`.
4. `POST /tts/segment` generates segments + initial voice map.
5. User adjusts voices and pacing, `PATCH /voice-map`.
6. `POST /audio/render`:
   - status -> `audio_rendering`
   - normalize segments to dicts
   - sanitize segment text
   - Murf synthesis per segment
   - stitch audio + pauses
   - upload MP3
   - update story status + URL + duration
7. Result page polls until status no longer rendering.

---

## 9) Historical Production Failures and Applied Fixes

### A) `'TTSSegment' object has no attribute 'get'`
Root cause:
- `audio_service.render_audio` expects dict segments and uses `.get(...)`.
- Route passed Pydantic model instances.

Fix:
- Normalize to plain dicts in `/audio/render` before render call.

### B) Postgres integer cast error for duration
Error shape:
- `invalid input syntax for type integer: "179.228625"`

Root cause:
- pydub returns float duration; DB column is integer.

Fix:
- Cast/round duration to `int(round(...))` before DB update.

### C) TTS speaking annotations
Symptoms:
- `[Pause]` and pronunciation hints were read aloud.

Fix:
- Added `_prepare_tts_text` to strip annotation artifacts and convert pause markers to silence.

### D) Voice filter/default mismatch risk
Context:
- Defaults from segmentation prompt may not always align with filtered language subset.

Current mitigation:
- Voices endpoint filters by region, but falls back to full list when no match.
- UI lets user manually choose voice IDs.

---

## 10) Error Boundaries and Reliability

### Good coverage present
- Backend raises 404 for missing story.
- Segment creation blocks empty script.
- Audio render catches broad exceptions and marks story failed.
- Murf synthesis retries with backoff.

### Gaps
- Minimal structured logging (no durable per-request tracing currently).
- No strict schema validation for LLM JSON beyond `json.loads`.
- No background job queue; render runs in request context.
- No circuit-breaker/timeout aggregation for slow multi-segment renders.

---

## 11) Security and Configuration Notes

Config source:
- `backend/app/config.py` with `.env`.

Sensitive keys:
- `supabase_service_key`
- `gemini_api_key`
- `murf_api_key`

Observations:
- Backend uses service key for database/storage operations.
- Frontend auth uses Supabase client-side auth context.
- Ensure `.env` never committed and logs never include secrets.

---

## 12) Performance Considerations

- Long duration stories increase:
  - token generation load
  - number/size of TTS segments
  - total render latency
- Sequential per-segment synthesis can become bottleneck.
- In-memory caches reset on process restart (no distributed cache).
- pydub export/concat is CPU and memory bound for very long outputs.

Potential optimizations:
- Parallel synthesis for independent segments (with ordering join).
- Background queue worker for render jobs.
- Persistent cache (Redis) for repeated TTS segments.
- Partial progress updates for better UX.

---

## 13) LLM Verification Checklist (Use This for Audit)

Use this checklist to run a rigorous external LLM review:

1. Contract consistency:
   - Ensure frontend request fields exactly match backend schema names/types.
   - Verify optional advanced controls are correctly gated and transmitted.

2. State machine soundness:
   - Verify transitions are consistently validated on every mutating endpoint.
   - Check if any route can write illegal status jumps.

3. Canonical story integrity:
   - Confirm `story_markdown` always derives from canonical master source.
   - Detect drift risk when script is later manually edited.

4. Segment and voice safety:
   - Validate every segment has non-empty text and resolvable voice.
   - Confirm fallback voice behavior for missing voice_map entries.

5. Rendering robustness:
   - Verify handling of Murf failures, decode failures, and upload failures.
   - Ensure failed status path cannot leave partial inconsistent data.

6. Data persistence:
   - Confirm `outputs` merge/update patterns do not drop existing keys.
   - Check race conditions from repeated regenerate/save/render actions.

7. UI race conditions:
   - Evaluate concurrent button clicks (save + next, regenerate + render, etc.).
   - Check stale state risks after async calls and route transitions.

8. Lint/type health:
   - Identify strict-mode and hook rule violations.
   - Confirm no hidden `any` coercion in request/response mapping.

9. Security:
   - Ensure no secret leakage in logs/errors/frontend.
   - Validate Supabase row-level assumptions if anon access is used elsewhere.

10. Testability gaps:
   - Missing unit/integration/e2e tests for critical transitions and failure injection.

---

## 14) Suggested Test Matrix

### Unit tests
- `_prepare_tts_text`:
  - strips `[Pause]`, strips parenthetical hints, punctuation cleanup
- `_voice_matches_region` for all language combinations
- duration mapping and tone-conditional advanced prompt guidance

### Integration tests (backend)
- Happy path: subtopics -> story-package -> segment -> voice-map -> render
- Segment creation with empty script -> 400
- Render with missing segments -> 400
- Render failure marks status `failed`
- Duration saved as integer

### E2E tests (frontend)
- Full create-to-audio flow per language (`en`, `hi`, `pa`)
- Tone-specific advanced controls visibility and request payload correctness
- Edit flow save + undo + copy selection
- Voices flow language filter switching
- Result page polling transitions rendering -> complete/failed

---

## 15) File Index for Fast Code Navigation

Backend:
- `backend/app/routers/stories.py`
- `backend/app/models/schemas.py`
- `backend/app/services/gemini_service.py`
- `backend/app/services/murf_service.py`
- `backend/app/services/audio_service.py`
- `backend/app/services/supabase_client.py`
- `backend/app/config.py`

Frontend:
- `frontend/src/lib/api.ts`
- `frontend/src/context/AuthContext.tsx`
- `frontend/src/app/stories/new/page.tsx`
- `frontend/src/app/stories/[id]/edit/page.tsx`
- `frontend/src/app/stories/[id]/voices/page.tsx`
- `frontend/src/app/stories/[id]/page.tsx`
- `frontend/src/app/page.tsx`

---

## 16) Ready-to-Use Prompt for External LLM Auditor

Use this directly with another model:

> You are auditing a full-stack story-to-audio app for correctness and reliability. Use the attached project arc document and evaluate the implementation against it.  
>  
> Output:
> 1. Critical bugs (production-impacting)  
> 2. Data consistency risks  
> 3. API contract mismatches  
> 4. Race conditions / async hazards  
> 5. Reliability gaps and missing retries/fallbacks  
> 6. Security or secret-handling concerns  
> 7. Prioritized fix plan (P0/P1/P2) with concrete code-level recommendations  
>  
> Be strict and evidence-driven. Prefer high-signal findings over style feedback.

