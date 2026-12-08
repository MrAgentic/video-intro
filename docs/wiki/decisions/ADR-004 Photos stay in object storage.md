---
type: concept
title: "ADR-004 Photos stay in object storage"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
related:
  - "[[wiki/concepts/Video generation pipeline|Video generation pipeline]]"
---

# ADR-004 Photos stay in object storage

- **Date:** 2026-12-02 (initial commit), recorded 2026-12-08
- **Status:** active

## Context
OpenRouter fetches the first-frame image itself from a URL. Removing generated videos
from storage (ADR-002) did not remove the need to host the photo.

## Decision
Uploaded photos go to MinIO at `{MINIO_ROOT_PREFIX}/users/{user_id}/photos/{uuid}.ext`.
The database stores object keys, never URLs; keys are presigned on the **public**
endpoint when needed. The static intro clip is also served from MinIO.

## Alternatives considered
- Send the photo inline (data URL / base64) to OpenRouter: not verified to be supported for `frame_images`.

## Consequences
`MINIO_PUBLIC_ENDPOINT_URL` must be reachable from the internet. Photos are not deleted
automatically.

## Revisit when
OpenRouter accepts inline images, or photo retention rules are set.
