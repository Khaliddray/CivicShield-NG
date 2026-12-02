# CivicShield NG — Phased Implementation Checklist

> Living document. Updated at the end of every phase. Do not delete completed entries.
> Rules: never run the full suite against `civicshield.db`; never delete DB rows/uploads;
> never commit or push without explicit user instruction.

## Phase execution order (exact)
1. Command Centre reachability & auth contract
2. Security invariants (dual-key, roles, ledger)
3. Secrets & deployment bootstrap
4. Citizen transparency
5. Dashboard UX
6. Backend security hardening
7. Voice honesty
8. Offline / service worker
9. Testing isolation & coverage
10. CI / docs / final engineering report (A–H)

---

## Phase 1 — Command Centre & auth contract

**Status: COMPLETE**

### Files changed
- `backend/app/modules/auth/schemas.py` — added computed `role_names` + flattened `permissions` to `UserOut`
- `frontend/src/auth/contract.ts` (new) — single normalizer for `RoleOut`/`UserOut` shapes
- `frontend/src/types/index.ts` — aligned `ReportStatus`, `AlertStatus`, `SecurityMetrics`, added `RoleDetail`
- `frontend/src/api/client.ts` — single-flight refresh, `401` state sync, server logout helper
- `frontend/src/context/AuthContext.tsx` — normalized session apply/restore, refresh, logout, `isInstitutionalUser`
- `frontend/src/App.tsx` — uses context role gate + loading state
- `frontend/src/components/common/Navbar.tsx` — uses context role gate
- `frontend/src/components/common/AlertBanner.tsx` — hardened against empty/shrinking feeds, retry/error states
- `frontend/src/components/command/CommandDashboard.tsx` — fixed `clusters_updated_or_formed`, `total_audit_records_logged`, query params, `ACTIVE` status
- `frontend/src/components/citizen/CitizenHome.tsx` — status enum alignment

### Validation performed
- `tsc --noEmit` → exit 0
- `vite build` → exit 0 (chunk-size warning only)
- Backend `UserOut.model_dump()` → includes `role_names` and `permissions`
- `GET /api/v1/health` → 200 healthy

### Outstanding
- [x] Runtime check of `/auth/login` envelope shape against normalizer
      (`/tmp/opencode/civicshield/validate_phase1.py`: register 201, login 200, `/auth/me` 200,
      `role_names` + flattened `permissions` present and consistent)
- [ ] Browser login check as institutional + citizen account (Command Centre tab visible)
- [ ] Minimal automated regression test for `normalizeUser` (Phase 9 harness)

---

## Phase 2 — Security invariants

**Status: COMPLETE**

### Files changed
- `backend/app/core/config.py` — dedicated `IP_HASH_SALT` setting
- `backend/app/core/security.py` — separated IP salt; added full-payload v2 audit hash
- `backend/app/modules/security_audit/{service,schemas,router}.py` — genesis-root verification,
  no client-controlled limit, full-payload tamper detection with explicit legacy v1 count,
  raw IP hashed before audit persistence
- `backend/app/modules/notifications/service.py` — dual-key enforcement: PENDING_APPROVAL gate,
  author != approver, approver role allow-list; status gates on withdraw/reject/submit
- `backend/app/modules/reporting/{service,schemas}.py` — enum + allowed-transition validation
- `backend/app/common/enums.py` — added `WITHDRAWN`, `APPROVED`, `REJECTED`
- `frontend/src/types/index.ts` — `WITHDRAWN` report status

### Validation performed
`/tmp/opencode/civicshield/validate_phase2.py` (isolated DB): draft 201; self-approve 422;
independent approve 200; re-approve 422; arbitrary report status 422; ledger valid=True;
details-field tamper detected (valid=False). Backend compileall PASS.

Planned: dual-key approval (creator != approver, `PENDING_APPROVAL` gate, distinct roles),
report status enum/transitions authoritative in backend, ledger verification from genesis
with full payload + no limit bypass, IP salt separation.

---

## Phase 3 — Secrets & deployment bootstrap

**Status: COMPLETE**

### Files changed
- `backend/app/core/config.py` — removed hardcoded JWT secret; production/staging secret gates
  (`SECRET_KEY`, `IP_HASH_SALT`, DB credentials, `DEBUG`); ephemeral dev key
- `.env.example` (new) — deployment template with required placeholders
- `docker-compose.yml` — no hardcoded secrets, required env substitutions, correct backend
  healthcheck, removed unused Redis service
- `backend/app/main.py` — idempotent schema/RBAC bootstrap on startup; health returns HTTP 503
  when database is degraded
- `backend/alembic/versions/51b55dfbf272_*.py` — real metadata-driven baseline
- `backend/alembic/versions/90b0e4806036_*.py` — idempotent guard

### Validation performed
`/tmp/opencode/civicshield/validate_phase3.sh`: production config without secrets fails closed;
`alembic upgrade head` on empty DB creates all 26 required tables; app lifespan bootstraps an
empty DB and `/api/v1/health` returns 200 healthy.

Planned: remove hardcoded JWT secret, production secret gate, `.env.example`, fresh-DB
bootstrap via authoritative baseline, Docker healthcheck correctness.

---

## Phase 4 — Citizen transparency

**Status: COMPLETE**

### Files changed
- `backend/app/modules/reporting/schemas.py` — `ReportPublicOut` now exposes only human decisions,
  safe status events, counts and an explicit transparency note
- `backend/app/modules/reporting/router.py` — `_to_public_out` builds decisions from latest
  `VerificationRecord` with official-document citations; no narrative/AI/internal data
- `frontend/src/types/index.ts` — `PublicReportTracking`, `PublicVerificationItem`, `PublicStatusEvent`
- `frontend/src/components/citizen/CitizenHome.tsx` — tracking view renders authoritative decisions,
  explicit "no human decision yet" copy, status timeline; removed fabricated AI/claim display

### Validation performed
`tsc --noEmit` PASS. `/tmp/opencode/civicshield/validate_phase4.py` (isolated DB): tracking 200;
0 leaks of narrative/claim text, AI fields, internal notes; human VERIFIED decision and
status history present.

Planned: tracking endpoint returns honest status with verification citations; no fabricated
claim/decision data; uncertainty copy.

---

## Phase 5 — Dashboard UX

**Status: COMPLETE**

### Files changed
- `frontend/src/components/command/CommandDashboard.tsx` — all `alert()` calls replaced by inline
  `role=status`/`role=alert` feedback with dismiss; per-source load errors with Retry; reports
  panel renders real paginated data; active/pending alert counts derived from actual lifecycle
  state; no fabricated ledger status; correct query parameters (`page_size`, canonical
  `/security/audit-logs/verify-ledger`); single-flight reload ref, polling via ref with hidden-tab
  pause and interval cleanup; accessible status labels and keyboard activation for queue/cluster/graph
  cards; verified-record selector for CONFIRMED_MISINFORMATION drafts; no fabricated justification text
- `backend/app/modules/notifications/{service,router}.py` — new permission-gated `GET /api/v1/alerts`
  institutional listing (drafts/pending included; public `/alerts/active` unchanged)
- `backend/app/modules/verification/{service,router}.py` — new `GET /api/v1/verification/decisions`
  so alert drafts can cite a real human finding

### Validation performed
`tsc --noEmit` PASS; `vite build` PASS (chunk-size warning only); backend compileall PASS.
`/tmp/opencode/civicshield/validate_phase5.py` (isolated DB): all 9 dashboard source endpoints 200;
citizen blocked 403 on institutional alert/decision lists; decision 201; draft 201; pending draft
absent from public feed, present in institutional queue; independent approval 200 and draft then
present in public feed.

---

## Phase 6 — Backend security hardening

**Status: COMPLETE**

### Files changed
- `backend/app/core/privacy.py` (new) — central email/IP/credential redaction helpers
- `backend/app/core/security.py` — salted identifier pseudonymisation; 5s JWT clock-skew tolerance
- `backend/app/core/config.py` — config-driven rate limits + `TRUST_PROXY_HEADERS` opt-in
- `backend/app/core/rate_limit.py` — safe client-IP resolution, path-alias/bypass coverage,
  bounded-memory stale eviction
- `backend/app/main.py` — rate-limit middleware uses resolved IP, config gate and normalised path
- `backend/app/modules/reporting/service.py` — evidence staged and fully validated (magic bytes
  vs extension, 10-file cap, size cap) *before* any report row or final file is written;
  authoritative sniffed MIME stored, client `content_type` ignored; all staged/promoted files
  removed on failure
- `backend/app/modules/security_audit/{service,schemas}.py` — new audit/security-event rows store
  salted IP + pseudonymous identifier + scrubbed details; legacy rows redacted on output
- `backend/app/modules/auth/service.py` — failed-login events no longer persist raw email/IP
- `backend/app/modules/verification/router.py` — claim/decision detail endpoints require
  `claims:verify`/`claims:analyze` (internal justification notes are not public)
- `backend/app/modules/ai_engine/router.py` — `/ai/similar-reports` (returns report full text)
  now requires `claims:analyze`
- `backend/app/modules/narratives/router.py` — live narrative WebSocket requires a valid,
  unrevoked access token with `narratives:view`; unauthorised clients closed with code 1008

### Validation performed
`compileall` and all module imports PASS. `/tmp/opencode/civicshield/validate_phase6.py`
(isolated DB + temp uploads): `.exe` and mismatched magic bytes rejected 422 with zero files
written; valid PNG accepted 201 with server-sniffed `image/png` despite a false client
`content_type`; audit/event APIs contain no raw IP or email and show redaction markers; new
failed-login event stores `ident-*` identifier + salted IP hash; citizen 403 on verification
detail and similarity search; anonymous WS closed 1008 and authorised WS receives
`INITIAL_CLUSTERS`; rate-limit alias shares the same policy and spoofed `X-Forwarded-For` is
ignored by default.

---

## Phase 7 — Voice honesty

**Status: COMPLETE**

### Files changed
- `backend/app/core/config.py` — explicit voice provider settings (`local_demo`/`disabled`,
  browser-only TTS); no credentials imply no live provider
- `backend/app/modules/ai_engine/speech.py` — honest demo adapter (`confidence=0`,
  `is_uncertain=True`, no fabricated duration, `demo_mode=True`), strict magic-byte audio
  sniffing that ignores client `content_type`, unimplemented cloud stub fails closed
- `backend/app/modules/ai_engine/voice.py` — transcription response/message explicitly state
  the audio was not analysed; `/voice/synthesize` now returns `NOT_AVAILABLE`, no audio URL
  and no claim of generated speech
- `frontend/src/context/AccessibilityContext.tsx` — real `recognition.stop()` with retained
  instance, cleanup on unmount, supported/unsupported copy and accessible live-region
  fallback when TTS is unavailable
- `frontend/src/components/citizen/CitizenHome.tsx` — voice errors shown inline (no `alert()`),
  explicit disclosure that dictation is browser-only and audio is not sent to CivicShield STT
- `frontend/src/components/common/AlertBanner.tsx` — "Listen" button hidden unless browser TTS
  is supported
- `backend/tests/test_member1_extensions.py` — voice assertions updated to the honest contract
- `AGENT.md`, `README.md` — removed claims of server STT/TTS and full media transcripts

### Validation performed
`/tmp/opencode/civicshield/validate_phase7.py` (isolated DB): PNG disguised as `audio/wav`
rejected; valid WAV returns `demo_mode=true`, `confidence=0`, `duration=null`, `DEMO SAMPLE`
prefix and honest message; `/synthesize` returns `NOT_AVAILABLE` with no audio. `tsc --noEmit`
PASS; `vite build` PASS; grep confirms no blocking `alert()` in voice surfaces.

---

## Phase 8 — Offline / service worker

**Status: COMPLETE**

### Files changed
- `frontend/public/sw.js` (new) — caches the static shell only; explicitly bypasses every
  `/api/`, `/auth`, `/docs`, tokenised or reference-bearing request; network-first navigation
  with cached-shell fallback; old cache cleanup
- `frontend/src/main.tsx` — production-only service-worker registration
- `frontend/src/vite-env.d.ts` (new) — Vite client types for `import.meta.env`
- `frontend/src/components/citizen/CitizenHome.tsx` — explicit offline disclaimer: queued
  reports are local-only and unsubmitted, official tracking/registry/alerts may be stale;
  sync results now show the actual accepted tracking references
- `backend/app/main.py` — `Cache-Control: no-store` on all `/api/` responses so official data
  is never replayed from browser/proxy cache

### Validation performed
`/tmp/opencode/civicshield/validate_phase8_sw.js` (mocked SW runtime): API/auth/docs/token paths
bypass the worker, non-GET and cross-origin requests are ignored, offline navigation returns the
cached shell. `tsc --noEmit` PASS; `vite build` PASS with `dist/sw.js` present; isolated API check
confirms `Cache-Control: no-store, no-cache, must-revalidate`.

---

## Phase 9 — Testing isolation & coverage

**Status: COMPLETE**

### Files changed
- `backend/tests/conftest.py`, `run_tests.py` — force temp DB/uploads before any backend import;
  no machine-specific paths; `RATE_LIMIT_ENABLED=false` for the suite because all `TestClient`s
  share one process and the in-memory limiter would otherwise couple unrelated tests.
  Production throttling remains enabled and is validated separately in Phase 6.
- `backend/tests/test_e2e_workflows.py` — monolithic master workflow A–G split into seven
  independently reported tests; dual-key admin approver added.
- `backend/tests/test_e2e_ai_workflow.py`, `backend/tests/test_verification.py`,
  `backend/tests/test_ai_evaluation.py`, `backend/tests/test_member1_extensions.py` —
  tests updated to the authenticated/RBAC/narrative contracts established in Phases 2/5/6/7.
- `backend/app/modules/notifications/service.py` — `reject_alert` fixed from a `@staticmethod`
  incorrectly using `cls` to `@classmethod`.
- `backend/app/modules/security_audit/service.py` — root-cause fix for intermittent ledger
  verification failures: chain writes are serialized for the whole caller transaction
  (`serialized_ledger_write`), head lookup follows hash links instead of `recorded_at`, and
  full-chain verification traverses genesis links (detect forks, cycles and orphans) rather
  than relying on a non-monotonic wall clock.
- `backend/app/modules/auth/service.py`, `backend/app/modules/registry/service.py`,
  `backend/app/modules/reporting/service.py`, `backend/app/modules/verification/service.py`,
  `backend/app/modules/notifications/service.py` — audited service methods wrapped with the
  transaction-level ledger lock.
- `backend/tests/test_security.py` — regression tests for backwards-clock chain ordering and
  for legacy v1 entries remaining verifiable under the narrow original hash scheme.

### Defects found and fixed
1. Full suite was coupled to the real `civicshield.db`/`uploads` and to shared in-process rate
   limits; isolated temp fixtures now prevent any destructive interaction.
2. `NotificationService.reject_alert` used `cls` in a static method and could fail at runtime.
3. Several tests assumed unauthenticated access to claim detail, similar-report and WebSocket
   endpoints; they now exercise the actual permission gates.
4. Audit ledger intermittently failed verification because `record_audit(commit=False)` released
   its lock before callers committed, and both head lookup and verification ordered by
   `recorded_at`. A backwards host-clock jump made valid links appear out of order. The chain
   is now serialized through commit and ordered by hash linkage from genesis.
5. Master acceptance workflow A–G was one test, so a single failure hid all other outcomes.

### Validation performed
- `PYTHONPATH=/mnt/c/Users/USER/CivicShield-NG /tmp/opencode/civicshield/venv/bin/python run_tests.py`
  — **Ran 95 tests, OK**, repeated three consecutive times with isolated temp DB/uploads
  (logs: `/tmp/opencode/civicshield/phase9_run10_{1,2,3}.log`). No real DB or uploads touched.
- All Phase 1–8 validators re-run after the ledger fix: `validate_phase1.py`, `validate_phase2.py`,
  `validate_phase3.sh`, `validate_phase4.py`, `validate_phase5.py`, `validate_phase6.py`,
  `validate_phase7.py`, `validate_phase8_sw.js` — **all PASS**.
- `tsc --noEmit` PASS; `vite build` PASS (the Linux Rollup native optional package had to be
  installed into `node_modules` with `--no-save --package-lock=false` because the checked-out
  `node_modules` only contained Windows binaries; no tracked dependency files changed).
- Ledger regression: tampering is still detected at the altered entry; clock-skew test verifies
  link-based ordering; legacy v1 test reports `legacy_entries_verified >= 1`.

### Exact next step
Phase 10: add CI that runs the isolated 95-test suite and frontend build, correct documented
test counts/claims, then produce the final A–H engineering report.

---

## Phase 10 — CI / docs / final report

**Status: COMPLETE**

### Files changed
- `.github/workflows/ci.yml` (new) — backend job installs `backend/requirements.txt`, compiles
  sources and runs `python run_tests.py`; frontend job uses `npm ci`, `npm run build` and verifies
  `dist/sw.js` is emitted.
- `README.md` — corrected badge/test count to 95, API docs URLs to `/api/v1/*`, isolated-test
  explanation, Compose stack description (no Redis).
- `AGENT.md` — all test counts corrected to 95; test isolation and disabled in-process limiter
  explained.
- `docs/DEVELOPMENT.md` — corrected API docs URLs, 95-test count, isolation note and added the
  E2E/voice test modules to the coverage list.
- `docs/DEPLOYMENT.md` — documented required `IP_HASH_SALT`, separate from `SECRET_KEY`, proxy
  header trust rule, no default DB credentials, and the honest voice provider settings.
- `CHANGELOG.md` — Unreleased entry for CI, ledger fix and documentation corrections.
- `FINAL_ENGINEERING_REPORT.md` (new) — A–H report: executive summary, phase-by-phase delivery,
  security posture, DB/deployment, test results, blockers, exact deployment commands and Git status.

### Validation performed
- CI workflow parsed successfully (2 jobs: `backend-tests`, `frontend-build`).
- `python run_tests.py` final run: **Ran 95 tests — OK** (`/tmp/opencode/civicshield/final_run.log`).
- `tsc --noEmit` PASS; `vite build` PASS with `dist/sw.js` present.
- Documentation scan: no stale test-count or root-level docs-URL claims remain in project docs.

### Exact next step
None — all ten phases are complete. Outstanding non-blocking items are recorded in Section F of
`FINAL_ENGINEERING_REPORT.md` (interactive browser login check, local Windows Rollup binary
caveat, multi-worker rate limiting and legacy stored PII redaction).

---

## Global regression log
| Date | Command | Result |
|---|---|---|
| 2026-11-29 | `tsc --noEmit` | PASS |
| 2026-11-29 | `vite build` | PASS |
| 2026-11-29 | `GET /api/v1/health` | 200 healthy |
| 2026-11-29 | `validate_phase1.py` (isolated DB) | PASS — auth contract normalized |
| 2026-11-29 | `validate_phase2.py` (isolated DB) | PASS — dual-key + ledger tamper detection |
| 2026-11-29 | `validate_phase3.sh` (isolated DB) | PASS — production gates + fresh bootstrap |
| 2026-11-29 | `validate_phase4.py` (isolated DB) | PASS — public tracking has no PII/AI leaks |
| 2026-11-29 | `validate_phase5.py` (isolated DB) | PASS — dashboard contracts + dual-key feed |
| 2026-11-29 | `validate_phase6.py` (isolated DB) | PASS — upload sniffing, PII redaction, WS/RBAC, rate limits |
| 2026-11-29 | `validate_phase7.py` (isolated DB) | PASS — demo-labelled STT, no fake TTS |
| 2026-11-29 | `validate_phase8_sw.js` (mocked SW) | PASS — shell-only caching, API bypass |
| 2026-11-29 | `run_tests.py` (isolated DB/uploads, 3 runs) | PASS — 95/95 tests, no real-DB access |
| 2026-11-29 | Phases 1–8 validators (re-run after ledger fix) | PASS — no regressions |
| 2026-11-29 | `tsc --noEmit` + `vite build` | PASS |
| 2026-11-29 | `.github/workflows/ci.yml` YAML parse | PASS — 2 jobs |
| 2026-11-29 | Final `run_tests.py` | PASS — 95/95 tests |
