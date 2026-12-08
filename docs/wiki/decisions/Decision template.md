---
type: concept
title: "Decision template"
created: 2026-12-08
updated: 2026-12-08
status: evergreen
tags:
  - decision
  - template
related:
  - "[[wiki/decisions/Decision log|Decision log]]"
---

# Decision template

Copy into `wiki/decisions/ADR-NNN Short title.md`, then add a line to the
[[wiki/decisions/Decision log|Decision log]].

```markdown
---
type: concept
title: "ADR-NNN Short title"
created: YYYY-MM-DD
updated: YYYY-MM-DD
status: active          # active | provisional | superseded | deprecated
tags:
  - decision
related:
  - "[[wiki/decisions/ADR-XXX ...|ADR-XXX]]"
---

# ADR-NNN Short title

- **Date:** YYYY-MM-DD
- **Status:** active
- **Decided by:** who asked for or approved it

## Context
What problem or constraint forced a choice.

## Decision
What we do now, concretely (files, settings).

## Alternatives considered
Each option and why it lost.

## Consequences
What gets easier, what gets harder, risks accepted.

## Revisit when
The condition that should make someone reopen this.
```

Rules: never edit an old decision's Decision section to change history. Write a new
record, mark the old one `superseded`, and link both ways.
