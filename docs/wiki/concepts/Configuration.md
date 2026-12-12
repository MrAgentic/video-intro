---
type: concept
title: "Configuration"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - configuration
related:
  - "[[wiki/concepts/Local development|Local development]]"
---

# Configuration

All settings live in `backend/src/app/config.py` and are read from the repo-root `.env`
(template: `.env.example`). Names follow the sibling **video-agent** project so values
can be copied across. Never commit `.env`.

| Group | Key settings | Notes |
| --- | --- | --- |
| Database | `DATABASE_HOST/PORT/USER/PASS/DB` | Postgres on 127.0.0.1:5438 locally |
| API | `API_HOST`, `API_PORT`, `MAX_PHOTO_BYTES` | |
| Storage | `MINIO_INTERNAL_ENDPOINT_URL`, `MINIO_PUBLIC_ENDPOINT_URL`, `MINIO_BUCKET`, keys, `MINIO_ROOT_PREFIX` | Public endpoint must be reachable by OpenRouter |
| Intro | `INTRO_VIDEO_KEY`, `INTRO_UNLOCK_BEFORE_END_S` | Object key of the static welcome clip; seconds before its end when step 2's "Next" unlocks (default 10, frontend) |
| Generation | `OPENROUTER_API_KEY`, `VIDEO_MODEL_NAME`, `VIDEO_PROMPT`, `VIDEO_DURATION_SECONDS`, `VIDEO_RESOLUTION`, `VIDEO_ASPECT_RATIO`, `VIDEO_GENERATE_AUDIO` | Default model `alibaba/wan-3.0-prime`, 5 s, 480p, 16:9 |
| Worker | `VIDEO_POLL_INTERVAL_SECONDS`, `VIDEO_MAX_WAIT_SECONDS`, `VIDEO_MAX_ATTEMPTS`, `WORKER_IDLE_SLEEP_SECONDS` | |
| Auth | `SSO_ENABLED`, `ANONYMOUS_SESSION_MAX_AGE_SECONDS`, `SSO_*`, `SESSION_*` | See [[wiki/concepts/Authentication and identity|Authentication and identity]] |

`GET /health` reports database, storage, `sso_enabled`, and whether SSO, OpenRouter and
the intro clip are configured.

The frontend reads only `BACKEND_URL` / `API_PORT`, `SSO_URL` and
`INTRO_UNLOCK_BEFORE_END_S` from the same `.env` (`frontend/next.config.ts`). `next build`
bakes the CSP and `INTRO_UNLOCK_BEFORE_END_S` at build time.
