---
type: concept
title: "ADR-002 Play generated videos from the provider URL"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
related:
  - "[[wiki/concepts/Video generation pipeline|Video generation pipeline]]"
---

# ADR-002 Play generated videos from the provider URL

- **Date:** 2026-12-08
- **Status:** active
- **Decided by:** project owner (request: use OpenRouter's video URL in the frontend, no download/upload to object storage)

## Context
Originally (initial commit) finished clips were not copied to MinIO, but the API
proxied OpenRouter's keyed `unsigned_urls` link, buffering each clip in memory to
answer Range requests. That costs backend bandwidth and memory for every play.
OpenRouter also returns `urls`: pre-signed links a browser can play without the API key.

## Decision
The worker stores `urls[0]` as `provider_public_url` (resolved against the OpenRouter
host, rejected if on another host). `/intro/my-video` returns it directly. Only when
OpenRouter omitted `urls` does it return the old `/stream` proxy (owner-only).
Code: `OpenRouterVideoClient.public_video_url`, `worker.process`, `api.my_video`.

## Alternatives considered
- Copy clips to MinIO: permanent playback, but storage cost and upload time; rejected by the owner.
- Remove the proxy entirely: simpler, but a job would fail whenever `urls` is missing.
- Keep proxying everything: works on Safari for sure, but the backend carries all video traffic.

## Consequences
- Videos expire with the provider copy (about 24 h); users must re-upload after that.
- The public URL is a bearer secret: stored in the DB, returned only to its owner, never logged.
- Range support on the pre-signed URLs is not documented; Safari seeking is unverified.

## Revisit when
Users need videos longer than ~24 h, OpenRouter changes `urls`, or Safari playback fails.
