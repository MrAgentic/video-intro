---
type: question
title: "Open questions"
created: 2026-12-08
updated: 2026-12-08
status: active
tags:
  - question
question: "What is still undecided or unverified in Video Intro?"
assessment: unsupported
risk: medium
related:
  - "[[wiki/decisions/Decision log|Decision log]]"
---

# Open questions

Known gaps as of 2026-12-08. When one is resolved, record the outcome in a decision
record and remove it here.

1. **Cost and abuse without login.** With SSO off, anyone can trigger paid renders.
   Rate limit per session/IP, a captcha, a daily budget, or SSO back on? (ADR-003)
2. **Safari seeking on pre-signed URLs.** OpenRouter does not document `Range` support
   for `urls`. Needs a real render tested on Safari/iOS. (ADR-002)
3. **Video lifetime.** Clips expire after about 24 h. Is that acceptable, or should
   finished clips be copied somewhere permanent? (ADR-002)
4. **Schema migrations. `create_all` plus `_ADDED_COLUMNS` will not scale; adopt Alembic
   once a column changes type or is removed.
5. **Photo retention.** Uploaded photos are never deleted from MinIO.
6. **Anonymous identity loss.** A user who clears cookies loses their videos. Acceptable?
