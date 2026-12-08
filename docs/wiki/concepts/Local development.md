---
type: concept
title: "Local development"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - development
related:
  - "[[wiki/concepts/Configuration|Configuration]]"
---

# Local development

## Native (recommended while coding)

```bash
cp .env.example .env                 # fill in MinIO and OpenRouter (SSO optional)
docker compose up -d postgres        # only the database in Docker
cd backend && uv sync && uv run backend api        # :8008
cd backend && uv run backend worker                # only when you want real renders
cd frontend && npm ci && npm run dev               # :3008
```

Open http://localhost:3008. With `SSO_ENABLED=false` you land straight on step 1.
Use a different port by setting `API_PORT` / `FRONTEND_PORT` and `BACKEND_URL`.

## Everything in Docker

`docker compose up --build` runs postgres, api, worker and web (host networking).
Images do not pick up code changes until rebuilt. `docker compose stop` keeps the
database volume; `down -v` deletes it.

## Checks

- Backend: `cd backend && uv run pytest` and `uv run ruff check src tests`.
- Frontend: `cd frontend && npx tsc --noEmit`.
- Agents: GitNexus `impact` before edits, `detect_changes` before commits.

## Cost warning

The worker submits every `pending` row to OpenRouter, which is paid. A photo uploaded
with no worker running stays `pending` and is rendered the next time any worker starts.
