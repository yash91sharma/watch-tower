# Design: Code Health

## Goal

Make the code safer, simpler and easier to read and change. Fix the bugs and silent failures that the evaluation found. Make the tests stronger.

### Scope
 - Fix 2 bugs and 9 error-path problems (Phase 1).
 - Make the tests stronger before the refactors (Phase 2).
 - Remove duplicate logic and weak types in the backend and the frontend (Phases 3 to 5).

### Not in scope
 - New, changed or removed features. The CUJs do not change.
 - New dependencies, new services, DB or migration changes.
 - A split of `wt/config.py`. The alerts worker on the METRICS bus message.
 - Update notifications go to the inbox only when a push is sent. This is a feature question.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | TDD for bug fixes | A new test fails on the current code. Then the fix makes it pass. |
| D2 | TDD for duplicate logic | The test for the shared function comes first. It fails because the function does not exist. |
| D3 | Copies that can differ | A test compares the old code and the new code on Hypothesis input first. If they differ, stop and ask the admin. |
| D4 | Move, rename, type change | A new failing test is not possible. The current tests, E2E, the visual baselines and the OpenAPI diff are the guard. |
| D5 | Error-path changes (approved) | `GET /a%00b` gives the SPA page. A crashed worker restarts after 60 s. Side-effect errors are logged and the core loop continues. WT tries once more after the 3rd rate-limit wait. Storage errors give the defaults. |
| D6 | Layout (approved) | New files `frontend/src/lib/paths.ts` and `frontend/src/lib/storage.ts`. SSE payload models in the OpenAPI doc. |
| D7 | CUJ guard | After each phase: `.devcontainer/check.sh`. At the end: the E2E run in the test containers, with no baseline update. |
| D8 | Commits | One small local commit per task or per group of small tasks. No push. |
