---
name: qrza-refine
description: QRZA autonomous loop only. Turn one broad QRZA GitHub issue into buildable, single-stack issues with acceptance criteria, or escalate a critical decision. Invoked by agent-loop.sh as "qrza-refine <issue number>".
---

# Refine QRZA issue $ARGUMENTS

Read `.claude/agent-rules.md` (repo root) first and follow it. This session only plans: do not
change code or create branches.

1. `gh issue view $ARGUMENTS --comments`. Note labels, and any answers from Arslan.
2. Skip it (label `agent-skip`, one comment saying why, `RESULT: skipped`) when the
   issue says it is deferred, is a question or tracking issue, duplicates an open
   issue, or is already done in the code (then say where, and suggest closing).
3. Find what the specs and decisions say: grep `~/.claude/qrza/specs/*.md` and
   `docs/decisions.md` for the endpoints, tables and rules involved; read only those
   sections. Check the code for what already exists (`rg` in the module), so you never
   re-plan built work.
4. If a critical, unsettled decision blocks the work (rules.md list), escalate and stop.
   Non-critical gaps: decide and write the choice into the criteria.
5. Plan the work as the fewest issues that each touch ONE stack and fit one PR
   (roughly under 600 changed lines): backend first, then admin, then mobile.
   - If the issue is already one stack and specific enough, don't split: post the
     criteria as a comment and label it `agent-ready`.
   - Otherwise create each child with
     `gh issue create --title "<parent title>: <part>" --label agent-ready,<stack>,<phase> --body ...`
     and label the parent `agent-epic` with a comment listing the children.
6. Every buildable issue body or criteria comment has:
   ```
   Parent: #<parent>            (children only)
   Blocked by: #<n>             (one line per prerequisite issue, or omit)
   Spec: API §x.y, DB §x.y, decisions.md <entry>

   ## Scope
   ## Acceptance criteria
   - [ ] checkable, testable statements (endpoints, status codes, error codes, rules, screens)
   ## Tests
   - the exact test files to add or run
   ## Decided while refining
   - non-critical choices made here
   ```
   Admin and mobile children are `Blocked by:` their backend child when they need its endpoints.
7. Last line: `RESULT: refined <numbers labelled agent-ready>`.
