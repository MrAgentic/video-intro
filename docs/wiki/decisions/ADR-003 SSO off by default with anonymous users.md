---
type: concept
title: "ADR-003 SSO off by default with anonymous users"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
related:
  - "[[wiki/concepts/Authentication and identity|Authentication and identity]]"
---

# ADR-003 SSO off by default with anonymous users

- **Date:** 2026-12-08
- **Status:** active
- **Decided by:** project owner (request: disable SSO, usable without login)

## Context
The app was built for Wise SSO inside the portal iframe. The owner wants it usable
without any login. Videos are still per user, so some identity is needed.

## Decision
`SSO_ENABLED` (default `false`). When off, `/auth/login` creates an anonymous user
(`sso_sub = anon:<random>`) and a 1-year server-side session, then redirects back.
The guard, API and frontend are unchanged. SSO code stays and returns with
`SSO_ENABLED=true`.

## Alternatives considered
- One shared guest user: every visitor would see the same latest video.
- Delete the SSO code: harder to go back into the portal later.
- Create the anonymous user inside the guard: parallel first requests would create duplicates.

## Consequences
- Identity is per browser; clearing cookies loses access to earlier videos.
- Anyone who reaches the app can upload photos and start paid renders. No rate limit exists yet.

## Revisit when
The app is exposed publicly, render costs matter, or it goes back into the portal.
