---
type: concept
title: "Start here"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - onboarding
related:
  - "[[wiki/concepts/Architecture|Architecture]]"
  - "[[wiki/decisions/Decision log|Decision log]]"
  - "[[wiki/questions/Open questions|Open questions]]"
---

# Start here

**Video Intro** is a small onboarding app. A user uploads a photo, watches a static
welcome clip while an image-to-video model (Wan, through OpenRouter) renders a
personal intro from that photo, then watches their own video.

It is meant to run inside the Wise superapp's iframe, but as of 2026-12-08 it also
runs standalone with **no sign-in** (see [[wiki/decisions/ADR-003 SSO off by default with anonymous users|ADR-003]]).

## Reading order

1. [[wiki/concepts/Architecture|Architecture]]: the pieces and how a request flows.
2. [[wiki/concepts/Video generation pipeline|Video generation pipeline]]: the worker, OpenRouter, video URLs.
3. [[wiki/concepts/Authentication and identity|Authentication and identity]]: SSO on/off, anonymous users.
4. [[wiki/concepts/Configuration|Configuration]] and [[wiki/concepts/Local development|Local development]].
5. [[wiki/decisions/Decision log|Decision log]]: *why* things are the way they are. Read before changing a design.
6. [[wiki/questions/Open questions|Open questions]]: known gaps and undecided items.

## Repository map

| Path | What it is |
| --- | --- |
| `backend/src/app/api.py` | FastAPI routes: `/me`, photo upload, static intro, my-video, stream, health |
| `backend/src/app/auth.py` | Sign-in (SSO or anonymous), session guard, logout |
| `backend/src/app/worker.py` | Postgres-backed job loop that drives OpenRouter |
| `backend/src/app/video_client.py` | OpenRouter `/videos` client: submit, poll, URLs, stream |
| `backend/src/app/video_cache.py` | In-memory clip cache for the fallback stream |
| `backend/src/app/storage.py` | MinIO/S3 via boto3: photos and the static intro |
| `backend/src/app/db.py` | SQLAlchemy models: users, sessions, auth_states, intro_videos |
| `backend/src/app/config.py` | Every setting, read from the root `.env` |
| `backend/src/app/bench.py` | `backend bench`: times generation runs end to end |
| `frontend/src/app/page.tsx` | The 3-step onboarding UI |
| `frontend/src/middleware.ts` | Sends cookieless visitors to `/api/v1/auth/login` |
| `frontend/next.config.ts` | `/api/*` rewrite to FastAPI; `frame-ancestors` CSP |

## For AI agents working in this repo

- The repo is indexed by **GitNexus**. `CLAUDE.md` / `AGENTS.md` require an `impact`
  analysis before editing any symbol and `detect_changes` before committing. Treat
  `risk: UNKNOWN` as unresolved (FastAPI routes often show it because they are
  reached through decorators, not calls).
- Before changing a behaviour covered by a decision record, read it and either
  follow it or write a new record that supersedes it. Use the
  [[wiki/decisions/Decision template|Decision template]].
- A generation costs real OpenRouter credit. Do not upload test photos while a
  worker is running unless the user agreed to pay for a render.
- `README.md` at the repo root is the quick reference and links back here. If the
  README, this vault and the code ever disagree, the code wins; fix the other two.

## Other documents in this folder

- [[Dr_Arpan_Patel_Pitch_Video_Prompts]]: Wan 3.0 prompts for a separate sales pitch video. Not used by the app.
