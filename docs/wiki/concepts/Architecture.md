---
type: concept
title: "Architecture"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - architecture
related:
  - "[[wiki/concepts/Video generation pipeline|Video generation pipeline]]"
  - "[[wiki/concepts/Authentication and identity|Authentication and identity]]"
---

# Architecture

```
browser (standalone, or iframe in the SSO portal)
  └─ Next.js (frontend/, :3008) ── /api/* rewrite ──> FastAPI (backend/, :8008)
                                                     ├─ Postgres: users, sessions, intro_videos
                                                     ├─ MinIO/S3: uploaded photos, static intro clip
                                                     └─ worker process ──> OpenRouter /videos (Wan)
  browser <video> ── plays the finished clip from OpenRouter's pre-signed URL
```

- **One origin.** The browser only talks to Next.js; `/api/*` is rewritten to FastAPI,
  so the session cookie is first-party (this mattered for the iframe).
- **One backend image, two processes.** `backend api` and `backend worker`
  (`backend/src/app/cli.py`). They share Postgres; the `intro_videos` row is both the
  user-facing record and the worker's job row.
- **No copy of generated videos.** See [[wiki/decisions/ADR-002 Play generated videos from the provider URL|ADR-002]].

## The user flow

1. **Photo**: `POST /api/v1/intro/photo`. The bytes are sniffed (JPEG/PNG/WebP, ≤ 10 MB),
   stored in MinIO, and a `pending` row is inserted. A newer photo marks any running
   row for that user as failed ("superseded").
2. **Welcome**: `GET /api/v1/intro/static` returns a presigned MinIO URL for `INTRO_VIDEO_KEY`.
3. **Your video**: `GET /api/v1/intro/my-video` returns status
   (`none | pending | processing | completed | failed | expired`) and, when completed,
   `video_url`. The page polls every 30 s while in progress.

The current step lives only in page memory; a reload starts at step 1.

## Data model (`backend/src/app/db.py`)

- `users`: keyed on `sso_sub` (an SSO subject, or `anon:<random>` for anonymous users).
- `sessions`: server-side; the `vi_session` cookie only carries the id.
- `auth_states`: pending SSO sign-ins (state + PKCE verifier).
- `intro_videos`: photo key, status, provider job id, provider URLs and expiry, cost,
  lease (`locked_until`), attempts, error.

Tables are created at startup with `create_all`; added columns are applied with
`ALTER TABLE … ADD COLUMN IF NOT EXISTS` in `_ADDED_COLUMNS`. There is no Alembic yet.
