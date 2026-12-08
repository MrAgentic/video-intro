---
type: concept
title: "Decision log"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
  - moc
related:
  - "[[wiki/decisions/Decision template|Decision template]]"
---

# Decision log

Newest first. Each record says what was chosen, why, and when to revisit.
Before changing anything listed here, read the record; to change it, add a new record
with the [[wiki/decisions/Decision template|Decision template]].

| ADR | Decision | Date | Status |
| --- | --- | --- | --- |
| [[wiki/decisions/ADR-003 SSO off by default with anonymous users\|ADR-003]] | No login by default; anonymous per-browser users | 2026-12-08 | active |
| [[wiki/decisions/ADR-002 Play generated videos from the provider URL\|ADR-002]] | Browser plays OpenRouter's pre-signed URL; proxy only as fallback | 2026-12-08 | active |
| [[wiki/decisions/ADR-005 Prompt avoids invasive dental scenes\|ADR-005]] | Prompt avoids procedures that trip moderation | before 2026-12-08 | active |
| [[wiki/decisions/ADR-004 Photos stay in object storage\|ADR-004]] | Photos in MinIO, presigned for the provider | 2026-12-02 | active |
| [[wiki/decisions/ADR-001 Postgres-backed job worker\|ADR-001]] | Postgres row is the job; lease, resume, never re-submit | 2026-12-02 | active |
