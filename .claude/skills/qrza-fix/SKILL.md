---
name: qrza-fix
description: QRZA autonomous loop only. Fix failing CI or merge conflicts on one agent PR in the current worktree. Invoked by agent-loop.sh as "qrza-fix <PR number>".
---

# Fix QRZA PR $ARGUMENTS

Read `.claude/agent-rules.md` (repo root) first and follow it. You are in a worktree on the PR's
head branch, already up to date with origin.

1. `gh pr checks $ARGUMENTS` and `gh pr view $ARGUMENTS --json mergeable,baseRefName,headRefName`.
2. Failing checks: find the failed job with `gh run view <run id> --log-failed | tail -80`.
   Fix the cause in the code (never weaken or skip a test to make it pass), re-run the
   matching targeted check locally, commit signed as Arslan, push.
3. Conflicts: `git fetch origin && git rebase --gpg-sign origin/<base>`, resolve, run the
   targeted checks, then `git push --force-with-lease` (the only force push allowed, and
   only on this agent branch).
4. Unresolved review comments from Arslan on the PR: address them the same way.
5. Comment on the PR with one line per fix.
6. Last line: `RESULT: fixed <PR url>`, or `RESULT: blocked <reason>` after labelling the
   PR's issue `agent-blocked` with a comment, if the failure is outside the PR (CI
   infrastructure, a flaky service) or needs a critical decision.
