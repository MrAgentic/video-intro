---
type: concept
title: "ADR-001 Postgres-backed job worker"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
related:
  - "[[wiki/concepts/Video generation pipeline|Video generation pipeline]]"
---

# ADR-001 Postgres-backed job worker

- **Date:** 2026-12-02 (initial commit `cd0cde3`), recorded 2026-12-08
- **Status:** active

## Context
A render takes minutes and is paid per submission. Jobs must survive restarts
without paying twice, and several workers must not process the same job.

## Decision
The `intro_videos` row is the job. A worker claims it with `FOR UPDATE SKIP LOCKED`
and a lease (`locked_until`), does one step per claim (submit, or one poll), and stores
`provider_job_id` immediately so a restart polls instead of re-submitting. Ported from
the sibling video-agent project's worker, reduced to one job type.

## Alternatives considered
- A message queue (Redis/RQ, Celery): another service to run for one job type.
- Polling inside the API request: ties up requests and loses jobs on restart.

## Consequences
No extra infrastructure; jobs and user state can never disagree. Throughput is bounded
by Postgres and the poll interval, which is fine at onboarding volumes.

## Revisit when
Volume needs many job types or high throughput, or video-agent's worker changes shape.
