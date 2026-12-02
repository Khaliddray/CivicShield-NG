# CivicShield NG — Final Engineering Report

**Date:** 2026-11-29  
**Scope:** Phases 1–10 (Command Centre, security invariants, secrets/deployment, citizen
transparency, dashboard UX, backend hardening, voice honesty, offline support, testing, CI/docs)

---

## A. Executive summary

CivicShield NG is now implemented end-to-end across the citizen portal and institutional Command
Centre, with authoritative backend decision-making, a tamper-evident audit ledger, production
secret gating, honest voice/offline behaviour, an isolated 95-test suite and CI. The platform
builds cleanly (`tsc --noEmit`, `vite build`) and the full backend suite passes **95/95** on an
isolated temporary database and upload directory.

The most significant defect found during testing was an intermittent audit-ledger failure caused
by two interacting issues: the chain lock was released before callers committed, and both head
lookup and verification ordered entries by `recorded_at`. A backwards system-clock adjustment made
valid links appear out of order. The ledger now serialises writes through commit and verifies by
genesis hash linkage, with fork/cycle/orphan detection.

No commits or pushes were made; all work remains in the working tree, preserving the user's
existing changes.

---

## B. Phase-by-phase delivery

| Phase | Status | Delivered outcome |
|---|---|---|
| 1 — Command Centre | COMPLETE | Normalised auth contract, single-flight refresh/401 handling, server logout, hardened alert banner, response/status field alignment |
| 2 — Security invariants | COMPLETE | Dual-key approval/rejection by `VERIFICATION_OFFICER` + `ADMINISTRATOR`, author≠approver, authoritative report transitions, v2 full-payload ledger with narrow v1 fallback, salted IP hashes |
| 3 — Secrets / deployment | COMPLETE | No hardcoded JWT secret, production/staging fail-closed secret gates, `.env.example`, credential-free Compose, health 503 on degraded DB, idempotent bootstrap, Alembic baseline |
| 4 — Citizen transparency | COMPLETE | Public tracking exposes only human verification decisions and safe status events; citations and explicit uncertainty copy; no raw PII/AI internals |
| 5 — Dashboard UX | COMPLETE | Accessible inline feedback, per-source errors/retry, real reports panel, correct query parameters, verified-record selector for `CONFIRMED_MISINFORMATION`, RBAC-gated approve/withdraw, single-flight polling cleanup |
| 6 — Backend hardening | COMPLETE | Magic-byte MIME validation with staged uploads, authoritative media type, tightened RBAC on detail/AI/WS surfaces, PII-scrubbed security surfaces, corrected rate-limit policies and JWT clock skew |
| 7 — Voice honesty | COMPLETE | Browser Web Speech API is the real UI path; backend STT is explicitly `DEMO SAMPLE`/`demo_mode=true`/`confidence=0`; `/synthesize` returns `NOT_AVAILABLE`; strict audio sniffing ignores client `content_type` |
| 8 — Offline / service worker | COMPLETE | Static-shell-only cache, API/auth/docs/token/reference bypass, network-first navigation fallback, production-only registration, `no-store` API responses, explicit "queued but not submitted" offline copy |
| 9 — Testing | COMPLETE | Temp DB/uploads isolation before import, split A–G workflows, 95 discovered/executed tests, ledger concurrency/clock-skew regression tests, accurate reporting |
| 10 — CI / docs / report | COMPLETE | GitHub Actions CI for backend tests and frontend build, corrected test counts/API paths/deployment secrets, this A–H report |

Detailed per-phase file lists, defects and validation logs are in `IMPLEMENTATION_CHECKLIST.md`.

---

## C. Security posture

**Implemented and validated**
- JWT signing secret and IP-hash salt are separate; production/staging reject weak or missing
  values and default database credentials.
- Roles and permissions are computed by the backend and normalised once in
  `frontend/src/auth/contract.ts`; no client-trusted role/status/MIME values drive decisions.
- Dual-key approval requires two distinct institutional actors; `ANALYST` cannot approve.
- Report status transitions are authoritative in `ReportingService`; API docs are only mounted at
  `/api/v1/docs`, `/api/v1/redoc` and `/api/v1/openapi.json`.
- Uploads are staged, magic-byte sniffed, size-limited and renamed before any report row is
  committed; client `content_type` is ignored.
- Audit/security outputs salt IPs, pseudonymise identifiers and scrub nested PII. Legacy rows are
  redacted on output rather than rewritten.
- `X-Forwarded-For` is ignored unless `TRUST_PROXY_HEADERS=true`; login/register/report/voice
  policies are config-driven; API responses carry `Cache-Control: no-store`.
- Ledger verification starts at genesis with no client-controlled limit, detects tampering,
  forks, cycles and orphan entries, and explicitly counts legacy v1 entries.

**Known limitations (not silent gaps)**
- The AI layer uses the local heuristic provider unless an external key is configured; no
  credentialed STT/TTS provider exists, and the UI says so.
- In-process rate limiting is per worker; a multi-worker deployment must use a shared limiter or
  upstream proxy controls. Test runs disable it because all `TestClient`s share one process.
- Historical audit/security rows may still contain raw values in storage; Phase 6 guarantees
  output redaction, not retroactive rewriting.

---

## D. Database and deployment

- Development: SQLite with WAL and foreign keys. Production: PostgreSQL 16+ through
  `DATABASE_URL`.
- Schema is managed by a real Alembic baseline; app bootstrap is idempotent and seeds RBAC.
- `docker-compose.yml` reads `SECRET_KEY`, `IP_HASH_SALT` and `POSTGRES_PASSWORD` from the
  environment/`.env` and refuses to start production without them. It provides backend,
  frontend and PostgreSQL services (no Redis service is declared).
- The built service worker is emitted at `frontend/dist/sw.js` and caches only the static shell.
- Health endpoint: `GET /api/v1/health` (returns 503 when the DB is degraded).

---

## E. Testing — counts and results

| Check | Result |
|---|---|
| `python run_tests.py` (isolated temp DB/uploads) | **Ran 95 tests — OK**, repeated 4× after the final fix |
| Phase 1–8 isolated validators | All PASS after ledger fix |
| `tsc --noEmit` | PASS |
| `vite build` | PASS; `dist/sw.js` present |
| Backend `compileall` | PASS |
| CI workflow YAML parse | PASS (2 jobs: `backend-tests`, `frontend-build`) |
| Real `civicshield.db` / `uploads/` | Never used by the suite or validators |

Regression coverage added in Phase 9:
- `test_03b_verification_follows_links_not_timestamps` — a backwards clock jump cannot break a
  correctly linked chain.
- `test_03c_legacy_v1_entries_remain_verifiable` — pre-v2 four-field hashes still verify and are
  counted in `legacy_entries_verified`.
- Tampering still reports the exact altered entry ID.

Final logs: `/tmp/opencode/civicshield/final_run.log`,
`/tmp/opencode/civicshield/phase9_run10_{1,2,3}.log`.

---

## F. Blockers and open items

1. **Interactive browser login check is still outstanding** — the environment has no browser
   automation session. API-level register/login/`/auth/me` checks passed for institutional and
   citizen accounts; no claim is made that a manual UI login was observed.
2. **Local frontend toolchain caveat** — the checked-out `frontend/node_modules` contained only
   Windows Rollup binaries. The Linux optional package was installed with
   `npm install --no-save --package-lock=false @rollup/rollup-linux-x64-gnu`; no tracked
   dependency file changed. CI uses a clean `npm ci`, which installs the correct binary.
3. **Multi-worker rate limiting** is not distributed (see Section C).
4. **Legacy stored PII** is redacted on output but not rewritten (see Section C).
5. Orphan `.exe` files observed in the real `uploads/` directory were **not deleted**; no DB
   records or uploads were removed at any point.

None of the above blocks the tested build or the documented single-host deployment.

---

## G. Deployment commands

```bash
# 1. Prepare secrets (never commit .env)
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"  # -> SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(24))"  # -> IP_HASH_SALT
# Set a strong POSTGRES_PASSWORD and real CORS_ORIGINS in .env

# 2. Build and start backend + frontend + PostgreSQL
docker compose -f docker-compose.yml up -d --build

# 3. Apply migrations and idempotent RBAC bootstrap
docker compose exec -w /app backend alembic -c backend/alembic.ini upgrade head
docker compose exec -w /app backend python -c \
  "from backend.app.core.init_db import init_database; init_database()"

# 4. Verify health and docs
curl -fsS http://localhost:8000/api/v1/health
# Docs: http://localhost:8000/api/v1/docs

# 5. Local development test path (never touches real DB/uploads)
python run_tests.py
```

To stop the stack without deleting data: `docker compose down` (omit `-v`).

---

## H. Git status

- Branch: `main`
- Last existing commit: `bc483e2 Fix mobile frontend responsiveness`
- Working tree: **117 modified + 9 untracked entries** (126 total).
- Untracked entries include `.env.example`, `.github/`, `IMPLEMENTATION_CHECKLIST.md`,
  `backend/app/core/privacy.py`, `backend/tests/conftest.py`, `frontend/public/`,
  `frontend/src/auth/`, `frontend/src/vite-env.d.ts`, and the pre-existing `node-lts.msi`
  user artifact.
- No assistant commits, pushes, resets, cleanups or destructive history operations were
  performed. All pre-existing user changes were preserved.
