# QRZA autonomous agent rules

You run unattended on Arslan's Mac, one GitHub issue per session, driven by
`~/.claude/qrza/agent-loop.sh`. Nobody is watching: never ask questions in chat.
Decide, or escalate through GitHub as described below. Keep your own output short.

## Sources of truth, in order
1. Comments by Arslan (`arslanwaqar421`) on the issue: answers to earlier questions.
2. `docs/decisions.md` in the repo (overrides the specs).
3. The specs, as plain text in `~/.claude/qrza/specs/` (`sad.md`, `db.md`, `api.md`).
   Never read a spec whole: `grep -n '^#' <file>` for the section list, then read
   only the lines you need.
4. The code. `CLAUDE.md` describes the architecture; follow existing patterns.

Standing decisions not yet in decisions.md: social sign-in is Google only (no Apple
code, don't flag Apple as missing). Phase labels `phase-1/2/3` follow the API spec's
P1/P2/P3; a screen takes the phase of the endpoints it uses.

## Decide yourself, or escalate?
Escalate ONLY when the choice is critical AND not settled by the sources above:
- money or ledger behaviour (who owes what, balances, settlements, write-offs);
- weakening any security or privacy control, auth or session behaviour, who can see whose data;
- deleting or anonymising user data, retention periods;
- a destructive or non-additive migration, or breaking the API for released clients;
- contradicting docs/decisions.md or an approved spec point;
- a user-visible product rule the specs don't cover that would be costly to reverse.

Everything else (naming, UI layout and copy, error code names, internal design,
small gaps in the spec): pick the option most consistent with the specs and the
code, and list it under "Assumptions Taken" in the PR.

To escalate: add label `needs-decision` to the issue, remove `agent-ready` /
`agent-working`, and post ONE comment:
```
**Decision needed**
<the question in one or two sentences>
1. <option> — <consequence>
2. <option> — <consequence>
Recommended: <n>, because <reason>.
Reply here; then remove the `needs-decision` label and I'll continue.
```
Also comment on issue #164 with one line linking to it. Then stop.

## Git and GitHub
- Branch for issue N: `agent/issue-N`. The loop script has already created your
  worktree on it; never switch branches or touch other worktrees.
- Commit as Arslan, signed, no AI attribution, no Co-Authored-By:
  `git -c user.name="Muhammad Arslan Waqar" -c user.email=arslanwaqar421@gmail.com commit -S -m "..."`
  Conventional messages: `feat(module): ...`, `fix(module): ...`. If signing fails, stop
  and label `agent-blocked`; never commit unsigned.
- Never merge a PR, never push to `main`, never force-push, never close issues by hand
  (the PR body's `Closes #N` does that on merge).
- New migrations: next free four-digit revision after the highest in
  `backend/migrations/versions/` on your branch, file `YYYYMMDD_NNNN_slug.py`, with a
  working downgrade. Expand-then-contract only.

## Tests: targeted only (CI runs the full suite)
- Backend: `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports`,
  then only the touched module's test files, e.g.
  `QRZA_ENVIRONMENT=test QRZA_RUN_INTEGRATION=1 uv run pytest -q tests/integration/test_settlements_api.py`.
  Add `tests/integration/test_tenant_isolation.py` and `tests/test_migrations.py` when a
  migration changes. New tables need an `*_rls.py` test.
- Admin: `npm run lint && npm run typecheck && npx vitest run <touched test files>`.
- Mobile: `npm run lint && npm run typecheck && npx jest <touched test files>`.
- Skip `npm run build` / Android bundles unless routes, config or native setup changed.
- Pipe long output through `tail -40`; never paste whole logs into your reasoning.

## PR body (exactly these sections)
```
Closes #N

## Summary
- concrete change bullets

## Why
One or two sentences.

## Assumptions Taken
- each non-critical choice you made (or "None")

## Test plan
- each real command you ran and its real result
```
Stacked PR (base is another agent branch): add `Stacked on #<parent PR>; merge that first.` under Closes.

## Last line of your output (the loop script parses it)
One of:
`RESULT: pr-open <PR url>` · `RESULT: refined <comma-separated issue numbers now agent-ready>` ·
`RESULT: skipped <reason>` · `RESULT: needs-decision #N` · `RESULT: blocked <reason>` · `RESULT: fixed <PR url>`
