---
type: concept
title: "ADR-005 Prompt avoids invasive dental scenes"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - decision
related:
  - "[[wiki/concepts/Video generation pipeline|Video generation pipeline]]"
---

# ADR-005 Prompt avoids invasive dental scenes

- **Date:** before 2026-12-08 (recorded from the comment in `config.py`)
- **Status:** active

## Context
The default prompt turns the user into a dentist at a modern clinic. Alibaba's output
moderation rejected renders that showed an invasive procedure (handpiece in an open
mouth, masks, "operating").

## Decision
`VIDEO_PROMPT` explicitly forbids instruments in the mouth, open-mouth close-ups,
blood, masks, on-screen text, logos and watermarks, and keeps the scene to a
consultation with a tablet.

## Consequences
Fewer moderation failures; less clinical realism.

## Revisit when
Changing the model (`VIDEO_MODEL_NAME`) or the scene. Use `backend bench` to compare prompts.
