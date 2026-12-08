---
type: concept
title: "Authentication and identity"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - auth
related:
  - "[[wiki/decisions/ADR-003 SSO off by default with anonymous users|ADR-003]]"
---

# Authentication and identity

One switch, `SSO_ENABLED` (default `false`), picks the mode. Everything after sign-in
(the session guard `current_user`, per-user scoping of photos and videos) is the same
in both modes.

## Entry point

`frontend/src/middleware.ts` sends any page request without a `vi_session` cookie to
`/api/v1/auth/login?return_to=…`. A `401` from the API does the same (`signIn()` in
`frontend/src/lib/api.ts`).

## SSO off (default)

`/auth/login` creates a `users` row with `sso_sub = anon:<random>` and a session lasting
`ANONYMOUS_SESSION_MAX_AGE_SECONDS` (1 year), sets the HttpOnly cookie and redirects back.
If the browser already has a live session, it is reused. `/auth/callback` just redirects
home; `/auth/logout` clears the cookie and goes to `/signed-out`.

Consequences: identity is per browser. Clearing cookies or switching device means a new
user who cannot see earlier videos. Anyone who can reach the app can start paid renders.

## SSO on (`SSO_ENABLED=true`, Wise SSO)

- Silent sign-in inside the portal iframe: state + PKCE S256, code exchanged server-side,
  RS256 access token verified against JWKS (`iss`, `aud`, `exp`, `sub`).
- Users keyed on SSO `sub`, never on email. Sessions refresh on demand under a row lock.
- `POST /api/v1/auth/logout`, public `POST /api/v1/backchannel-logout`.
- Role model A: whoever the SSO lets in may use the app; no in-app roles.
- Needs an SSO admin: register redirect URIs, back-channel logout URI, embed origin.
  Required settings are listed by `Settings.missing_sso()`.

The `frame-ancestors` CSP (Next.js and FastAPI) uses `SSO_URL` in both modes.
