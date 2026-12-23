---
name: qrza-build
description: QRZA autonomous loop only. Implement one refined, agent-ready QRZA issue in the current worktree, test it, review it, and open a signed PR. Invoked by agent-loop.sh as "qrza-build <issue number>".
---

# Build QRZA issue $ARGUMENTS

Read `.claude/agent-rules.md` (repo root) first and follow it. You are already in a worktree on
branch `agent/issue-$ARGUMENTS`, based on `main` or on the branch of the issue it is
stacked on (see the PR base the loop passes you in the prompt).

1. `gh issue view $ARGUMENTS --comments`. The acceptance criteria are your spec; also
   read the `Spec:` sections it cites (grep, don't read whole specs) and the parent
   issue only if something is unclear.
2. Setup, quietly: backend `cd backend && uv sync -q`; admin/mobile `npm ci --silent`.
3. Implement, following CLAUDE.md and the module's existing patterns. Stay inside the
   issue's scope; no unrelated refactors. If you hit a critical, unsettled decision,
   escalate (rules.md) and stop without opening a PR.
4. Run the targeted checks from rules.md. Fix until they pass. If a failure is
   unrelated to your change and also fails on the base branch, note it in the Test plan
   and continue.
5. Review your own diff once with the `code-review` skill at `low` effort on the
   current diff. Fix real bugs it finds (logic, security, RLS, money); ignore style nits.
   Re-run the affected tests.
6. Commit (signed, as Arslan, per rules.md), `git push -u origin agent/issue-$ARGUMENTS`,
   then `gh pr create --base <base from the prompt> --title "<conventional title>" --body ...`
   using the rules.md PR template.
7. Swap the issue's `agent-working` label for `agent-pr-open`.
8. Last line: `RESULT: pr-open <PR url>`.

If you cannot finish (setup broken, tests you cannot make pass, scope far larger than
one PR), push nothing broken: comment on the issue with what you found, label it
`agent-blocked`, and end with `RESULT: blocked <reason>`.
