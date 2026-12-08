# Video Intro

Personalised onboarding: the user uploads a photo, watches a static intro while a Wan
image-to-video render runs in the background, then watches their own personal welcome
video. It runs standalone with no sign-in by default, or inside the superapp's iframe
with Wise SSO (`SSO_ENABLED=true`).

> **Docs:** [`docs/`](docs/) is an Obsidian vault for onboarding people and agents. Start
> at [`docs/wiki/onboarding/Start here.md`](docs/wiki/onboarding/Start%20here.md). Design
> decisions and their reasons are in the
> [decision log](docs/wiki/decisions/Decision%20log.md); read the relevant record before
> changing a design, and add a new one when you change it.

```
browser (standalone, or iframe in SSO portal)
  └─ Next.js (frontend/, :3008) ── /api/* rewrite ──> FastAPI (backend/, :8008)
                                                     ├─ Postgres: users, sessions, intro_videos
                                                     ├─ MinIO/S3 (boto3): photos, static intro
                                                     └─ worker process ──> OpenRouter /videos (Wan)
browser <video> ── plays the finished clip from OpenRouter's pre-signed URL
```

## Flow

1. **Photo** – `POST /api/v1/intro/photo` (multipart). The backend checks the image
   bytes (JPEG/PNG/WebP, ≤ 10 MB), stores it at
   `{MINIO_ROOT_PREFIX}/users/{user_id}/photos/{uuid}.ext`, and inserts an
   `intro_videos` row with status `pending`. A newer photo supersedes a running one.
2. **Intro** – `GET /api/v1/intro/static` returns a presigned URL for
   `INTRO_VIDEO_KEY`; the `<video>` element streams it straight from S3 (range requests).
3. **Your video** – `GET /api/v1/intro/my-video` returns the latest row's status and,
   when `completed`, the video URL (see below). Otherwise the page shows
   a "please check back in a few minutes" hint and a **Check again** button (it also
   re-checks every 30 s). After the provider's expiry (~24 h) the status is `expired`
   and the user is asked to upload a photo again.

The current step lives only in page memory: a reload always starts at step 1.

### Generated videos are not stored

The worker keeps only OpenRouter's own video URLs and their `expires_at` (~24 h):

- `urls[0]` → `provider_public_url`: a pre-signed link that needs no API key. The browser's
  `<video>` plays it straight from OpenRouter. It is a bearer secret until it expires, so it
  is only returned to its owner and never logged.
- `unsigned_urls[0]` → `provider_video_url`: needs the API key. Used only when OpenRouter
  omitted `urls`: then `my-video` returns `/api/v1/intro/videos/{id}/stream`, which fetches
  the clip server-side (owner-only), keeps it briefly in the API's memory (LRU, 512 MB cap,
  30 min TTL, never past the provider expiry) and serves byte ranges from it, because
  OpenRouter ignores `Range` there and Safari/iOS need `206` responses.

If the player fails to load (e.g. an expired link), the page re-checks the status once.
See [ADR-002](docs/wiki/decisions/ADR-002%20Play%20generated%20videos%20from%20the%20provider%20URL.md).

### Worker (`backend worker`)

Ported from video-agent's job worker and OpenRouter client:

- claims a row with `FOR UPDATE SKIP LOCKED` and a lease (`locked_until`);
- `pending` → presigns the photo (public endpoint) → `POST videos` with
  `frame_images[first_frame]` → stores `provider_job_id`, status `processing`;
- `processing` → one poll per `VIDEO_POLL_INTERVAL_SECONDS`; on `completed` it stores the
  provider's video URLs and expiry on the row (no download, no copy in S3);
- resumes after a restart by polling, never re-submitting (a clip is paid once);
- 429/5xx/timeouts back off and retry (`VIDEO_MAX_ATTEMPTS`), refusals fail the row.

## Auth

`SSO_ENABLED` picks the mode; everything after sign-in (session guard, per-user scoping)
is the same in both. See
[ADR-003](docs/wiki/decisions/ADR-003%20SSO%20off%20by%20default%20with%20anonymous%20users.md).

### No sign-in (default, `SSO_ENABLED=false`)

- The middleware sends a cookieless visitor to `/api/v1/auth/login`, which creates an
  anonymous user (`sso_sub = anon:<random>`) and a server-side session
  (`ANONYMOUS_SESSION_MAX_AGE_SECONDS`, 1 year), sets `vi_session` and redirects back.
  A live session is reused.
- Identity is per browser: clearing cookies or switching device means a new user.
- Anyone who reaches the app can start paid renders; there is no rate limit yet.
- `POST /api/v1/auth/logout` clears the cookie and goes to `/signed-out`.

### Wise SSO (`SSO_ENABLED=true`)

- The user is already signed in to the portal, so on first load the middleware sends the
  frame to `/api/v1/auth/login`, which completes silently (state + PKCE S256, code
  exchanged on the backend, RS256 token verified against JWKS: `iss`, `aud`, `exp`).
- Users table keyed on the SSO `sub`. Sessions are server-side rows (cookie `vi_session`,
  `HttpOnly; SameSite=Lax`), refreshed on demand under a row lock.
- `POST /api/v1/auth/logout`, public `POST /api/v1/backchannel-logout` (also at
  `/backchannel-logout` on the API).
- `Content-Security-Policy: frame-ancestors 'self' {SSO_URL}`; no `X-Frame-Options`.
  The page posts `wise:ready` / `wise:title` to the portal origin.
- **Role model A**: whoever the SSO lets into this application may use it. There are no
  in-app roles and every route only needs a signed-in user; each user only ever sees
  their own photo and video (queries are scoped by `user_id`).

No menu/profile UI on purpose: the app runs inside the superapp.

## Run locally

```bash
cp .env.example .env          # fill in MinIO and OpenRouter (SSO only if SSO_ENABLED=true)
docker compose up -d postgres
cd backend && uv sync && uv run backend api       # :8008
cd backend && uv run backend worker               # second terminal
cd frontend && npm install && npm run dev         # :3008
```

The worker submits every `pending` row to OpenRouter, which is paid: a photo uploaded
while no worker runs is rendered the next time one starts.

`next build` bakes the `frame-ancestors` header from `SSO_URL` at build time, so rebuild
the frontend after changing it (`next dev` reads it on start).

Upload the static intro clip to the bucket under `INTRO_VIDEO_KEY` once.
`GET http://127.0.0.1:8008/health` reports database, storage and config status.

Everything in containers: `docker compose up --build` (postgres, api, worker, web; `docker compose stop` keeps the data).

## Needs an SSO admin (only with `SSO_ENABLED=true`)

- Register `SSO_REDIRECT_URI` (type **sign-in**) and, if used,
  `SSO_POST_LOGOUT_REDIRECT_URI` (type **after sign-out**).
- Set the provider's back-channel logout URI to `https://<app>/api/v1/backchannel-logout`.
- RSA signing key on the provider; `wise-portal` as a trusted provider; grant access.
- Add the app origin to the portal's `EMBED_FRAME_SRC`; host the app on the SSO's parent
  domain so cookies stay first-party inside the iframe.
