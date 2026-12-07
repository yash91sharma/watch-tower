# Tasks: Code Health

Design: `design.md` (this folder). Do the phases in sequence.

Rules:
 - TDD: write the failing test (**Test**) first. Then write the code.
 - Run all tools in `wt_dev`. Name test containers `wt_test_<suffix>`.
 - The CUJs do not change. Only the error paths in D5 change.

## 1. Bugs and silent failures

- [x] **1.1** `wt/api/stream.py`: subscribe inside the generator.
  - **Test:** a client lost before the first byte leaves 0 bus subscribers.
- [x] **1.2** `wt/api/logs.py`: add the log stream slot inside the generator.
  - **Test:** 10 lost clients, then a normal client gets 200, not 429.
- [x] **1.3** `wt/api/static.py`: a path that `resolve()` rejects is "not a file".
  - **Test:** `GET /a%00b` gives the SPA page, not 500.
- [x] **1.4** `wt/health/monitor.py`, `wt/metrics/worker.py`: `asyncio.TaskGroup`, not `gather`.
  - **Test:** when `watch_settings` fails, the poll loop stops too.
- [x] **1.5** `wt/main.py`: restart a crashed worker after 60 s.
  - **Test:** a worker that fails once is logged and starts again after the delay.
- [x] **1.6** `wt/docker/connection.py`: set `connected=False` on an unexpected error.
  - **Test:** a listener error gives `connected` false.
- [x] **1.7** Sampler alert check and Docker health notify: catch and log errors.
  - **Test:** a failed side effect is logged; the next poll or event runs.
- [x] **1.8** `wt/versions/check.py`: log a failed "Check now" run.
  - **Test:** the run fails; a WT log line shows the error.
- [x] **1.9** `wt/llm/client.py`: catch `httpx.HTTPError`.
  - **Test:** bad gzip from the LLM server gives the normal failed result.
- [x] **1.10** `wt/versions/fetch.py`: try again after each rate-limit wait.
  - **Test:** limited 3 times, then OK, gives OK.
- [x] **1.11** `wt/net.py`: public httpcore names.
  - **Test:** ruff bans `httpcore._backends`.

## 2. Stronger tests

- [x] **2.1** Ruff rule sets `B`, `ASYNC` (not `ASYNC109`) and `PT`. A shared `wait_until` test helper.
- [x] **2.2** Hypothesis: `LogDecoder` gives the same lines for any chunk split.
- [x] **2.3** mutmut on `wt/auth/`, `wt/net.py`, `wt/api/headers.py`, `wt/api/deps.py`. Kill the survivors.

## 3. Backend: one rule in one place

- [x] **3.1** One "https:// with an API key" rule. The host checks stay apart: they differ on purpose (DNS, error text).
- [x] **3.2** One origin check (comparison test first).
- [x] **3.3** One copy of the safe methods, cookie attributes and 429 text. The push-token Bearer parse is stricter: ask the admin (D3).
- [ ] **3.4** One Disk I/O sum, `VM_OVERHEAD_LABEL`, CPU cores fallback and alert keys.
- [ ] **3.5** `eval_vm_memory` uses `_eval_cap_and_anomaly` (comparison test first). Named factors. `run_alerts` uses `watch_settings`.
- [ ] **3.6** LLM client: one `strip_text`, one reply model, one httpx client setup.
- [ ] **3.7** `wt notify` and `POST /api/push/send` use one send function.

## 4. Backend: types and readability

- [ ] **4.1** Split `_load_snapshot` and `vm_history_by_app` (output tests first).
- [ ] **4.2** Pydantic models for the stored check status and VAPID keys.
- [ ] **4.3** `LlmTarget | None`, not an `assert`, in triage.
- [ ] **4.4** Rename the `logout` parameter `all`. The API name stays.
- [ ] **4.5** Tests import Docker types from their own modules. No re-exports.

## 5. Frontend

- [ ] **5.1** One "lock, then go to Login" function.
- [ ] **5.2** One "save the login result" function.
- [ ] **5.3** `useDownload` hook.
- [ ] **5.4** `lib/paths.ts`: container links.
- [ ] **5.5** `OverviewSort`, `HistoryView` and the import body from `schema.d.ts`.
- [ ] **5.6** SSE payload models in the OpenAPI doc.
- [ ] **5.7** One idle default. One notification refresh function.
- [ ] **5.8** `lib/storage.ts`: safe `localStorage` read and write.

## 6. Verification

- [ ] **6.1** `.devcontainer/check.sh` passes.
- [ ] **6.2** The E2E run in the test containers passes with no baseline update.
