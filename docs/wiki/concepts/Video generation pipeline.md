---
type: concept
title: "Video generation pipeline"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - pipeline
  - openrouter
related:
  - "[[wiki/decisions/ADR-001 Postgres-backed job worker|ADR-001]]"
  - "[[wiki/decisions/ADR-002 Play generated videos from the provider URL|ADR-002]]"
  - "[[wiki/decisions/ADR-004 Photos stay in object storage|ADR-004]]"
  - "[[wiki/decisions/ADR-005 Prompt avoids invasive dental scenes|ADR-005]]"
---

# Video generation pipeline

## Worker (`backend worker`, `backend/src/app/worker.py`)

Each loop iteration claims one active row (`FOR UPDATE SKIP LOCKED`, leased through
`locked_until`) and does **one step**, then re-schedules the row:

- `pending` → presign the photo on the **public** MinIO endpoint → `POST videos` with
  the photo as `frame_images[first_frame]` → store `provider_job_id`, status `processing`.
- `processing` → one poll. On `completed`, store:
  - `provider_video_url`: `unsigned_urls[0]` (or `videos/{id}/content`); needs the API key;
  - `provider_public_url`: `urls[0]`, the pre-signed link a browser can play without a key;
  - `provider_expires_at`, `cost`.
- 429 / 5xx / timeouts are `RetryableError` (exponential backoff, up to
  `VIDEO_MAX_ATTEMPTS`); a refused request is `PermanentError` (row fails).
- After a restart the row is polled, never re-submitted, so a clip is paid once.
- `VIDEO_MAX_WAIT_SECONDS` (default 1800) fails a render that never finishes.

## Serving the finished clip

`/intro/my-video` returns `provider_public_url` when present, so the browser's
`<video>` plays straight from OpenRouter (it redirects to signed storage).
When OpenRouter omitted `urls`, it returns `/api/v1/intro/videos/{id}/stream`: the API
fetches the keyed URL server-side, keeps it in memory (`video_cache.py`: 64 MB per clip,
512 MB total, 30 min TTL) and answers byte ranges, because OpenRouter's content URL
ignores `Range` and Safari/iOS need `206` responses.

After `expires_at` (about 24 h) the status becomes `expired` and the user is asked to
upload again. If the player fails to load, the page re-checks status once per URL.

## OpenRouter facts relied on

From OpenRouter's video docs (read 2026-12-08):

- `unsigned_urls` need `Authorization: Bearer <key>`; browsers cannot attach that.
- `urls` are pre-signed `/api/v1/videos/media/<token>` links, documented as safe for
  `<video src>`, valid until `expires_at`, and **may be omitted**.
- Anyone holding a `urls` link can download the video until it expires: never log them.
- The docs do not say whether these URLs support HTTP `Range`.

## Benchmarking

`backend bench` (`backend/src/app/bench.py`, example in `backend/bench.example.yaml`)
runs the same upload → presign → submit → poll → download steps with per-run overrides
(prompt, model, duration, resolution, references) and writes JSON + Markdown reports.
Every run is a paid generation.
