# ParkShare Architecture & Security Reference

## 1. System Architecture

```
+-------------------------------------------------------------------+
|  Browser Client (Zero-Build Vanilla HTML5 / CSS3 / ES6+ JS)       |
|  - index.html, styles.css, data.js, store.js, app.js              |
|  - Sends HttpOnly cookie `ps_session` (credentials: same-origin)  |
|  - Automatic localStorage fallback when opened via file://        |
+---------------------------------+---------------------------------+
                                  | HTTP/JSON (Content-Type: application/json)
                                  | Same-origin CSRF checks (Origin, Sec-Fetch-Site)
                                  v
+-------------------------------------------------------------------+
|  Python 3 Stdlib Server (server.py — ThreadingHTTPServer)         |
|  - Static Allowlist: index.html, styles.css, data.js, store.js,   |
|    app.js, terms.html (/terms route; all other paths return 404)  |
|  - PBKDF2-SHA256 (200,000 iterations) + SHA-256 session tokens    |
|  - Sliding-window in-memory rate limiters (login, signup, pw chg) |
|  - Structured JSON audit logs to stderr (no PII/secrets)          |
|  - Per-request SQLite connection (timeout=15s, no global lock)    |
+---------------------------------+---------------------------------+
                                  | BEGIN IMMEDIATE transactions
                                  v
+-------------------------------------------------------------------+
|  SQLite 3 Database (parkshare.db — WAL mode, foreign_keys=ON)     |
|  - profiles (id, full_name, email UNIQUE, password_hash, role...) |
|  - sessions (token_hash PK, profile_id FK ON DELETE CASCADE...)   |
|  - parking_lots (id, owner_id FK, hourly_price, capacity...)      |
|  - bookings (id, booking_code UNIQUE, lot_id FK, driver_id FK...) |
+-------------------------------------------------------------------+
```

---

## 2. Business Rules
- **Roles:** `owner` and `driver` (validated at registration; no role escalation).
- **Currency & Pricing:** Indian Rupees (`₹`). Server computes `hours`, `grossTotal = hours * hourly_price`, `platformFee = 10%`, and `ownerEarnings = 90%` (rounded to 2 decimals). Client-sent totals are ignored.
- **Simulated Payments Only:** `payment_status` is always `'simulated'`. Allowed `paymentMethod` values: `"Demo Wallet (Simulated)"` or `"Pay at Gate (Simulated)"`. No real card or bank details are collected or stored.
- **Booking Constraints:**
  - Business timezone defaults to `Asia/Kolkata` (`PARKSHARE_TZ`) for determining "today" and checking passed times.
  - Strict `HH:MM` times, minimum 30 minutes, date from today up to 180 days ahead; bookings whose start time today has already passed are rejected (`400`).
  - Only `driver` accounts can create bookings; owners cannot book their own listing (`403`).
  - Per-driver caps: at most `3` `pending` and `10` active (`pending` + `approved`, today or later) bookings (`429`).
  - Half-open intervals `[start, end)` checked against **peak concurrent** `pending` + `approved` reservations inside `BEGIN IMMEDIATE` (returns `409` if peak >= `capacity`).
  - **Status Transition Table** (invalid transitions return `409`; non-participants return `404`):
    - Owner: `pending -> approved | declined`, `approved -> completed | cancelled` (`completed` allowed only after the booking's end time, else `409`)
    - Driver: `pending | approved -> cancelled`
- **Listing Constraints:**
  - `title <= 120`, `address <= 200`, `neighborhood <= 80`, `hourlyPrice` `1–10000`, `capacity` `1–100`, `features <= 12`, `description <= 1000`, `instructions <= 500`.
  - `PATCH /api/listings/{id}` merges with the existing row and saves all fields; owner may only toggle `approved <-> paused`.
  - `DELETE /api/listings/{id}` returns `409` if `pending`/`approved` bookings exist dated today or later.
  - Photos: max `4`, raster data-URLs `<= 600 KB` with magic-byte verification (`png`/`jpeg`/`gif`/`webp`), or script-free preset SVGs.

---

## 3. Privacy & Access Control Rules
- **Static Allowlist:** Only `index.html`, `styles.css`, `data.js`, `store.js`, `app.js`, and `terms.html` (plus `/` and `/terms`) are served; `server.py`, `parkshare.db`, `.env`, etc. return `404`.
- **Terms Acceptance:** Signup requires `acceptTerms === true` (`18+` and Terms agreement); server records `terms_version` and `terms_accepted_at` on `profiles`.
- **Audit Logging:** `audit(event, **fields)` writes single-line JSON to `stderr` for `signup`, `login`, `login_failed` (SHA-256 prefix of email only), `denied` (`401`/`403`/`429` with `method`, `path`, `ip`), `password_changed`, `listing_created`, `listing_updated`, `listing_deleted`, `booking_created`, and `booking_status`. Passwords, tokens, request bodies, and raw emails are never logged.
- **Handler Resilience:** Socket `timeout = 20` seconds; invalid or negative `Content-Length` returns `400`; timeouts and connection resets close quietly without `500` or tracebacks.
- **Cookie-Only Identity:** `ps_session` (`HttpOnly; SameSite=Lax; Path=/; Max-Age=604800`; `Secure` when `PARKSHARE_SECURE_COOKIES=true`). `X-User-Id` and `Authorization: Bearer` are ignored.
- **`GET /api/state` Scoping:**
  - `bookings`: only bookings where `driver_id == me.id` or `owner_id == me.id`.
  - `users`: caller (`me`, with `email` and `vehicle`) + public `{id, name, role, neighborhood, joinedAt}` of listing owners and booking counterparts only.
  - `occupied`: anonymized `{spaceId, date, startTime, endTime}` for `pending`/`approved` bookings.
  - **Address Masking:** Visitors and unbooked drivers see `neighborhood` in place of `address`, a placeholder for `instructions`, and `addressHidden: true`. Exact `address` and `instructions` are returned only to the listing owner and drivers with an `approved` or `completed` booking at that lot.

---

## 4. API Endpoints

| Method | Path | Auth | Validation / Rules | Status Codes |
|---|---|---|---|---|
| `GET` | `/api/health` | Public | Returns `{ok, database, demoSeed}` | `200` |
| `GET` | `/api/state` | Optional cookie | Scoped `me`, `users`, `listings`, `bookings`, `occupied` | `200`, `500` |
| `GET` | `/api/profile` | Required | Returns authenticated user's private profile | `200`, `401`, `500` |
| `POST` | `/api/signup`, `/api/register` | Public (10/hr/IP) | Name, valid email, password 8–128 chars, role `owner\|driver`, `acceptTerms: true` | `201`, `400`, `403`, `409`, `415`, `429` |
| `POST` | `/api/login` | Public (8/5m IP+email) | Generic `"Incorrect email or password."` + dummy hash | `200`, `400`, `401`, `403`, `415`, `429` |
| `POST` | `/api/logout` | Optional cookie | Deletes session `token_hash` and clears `ps_session` | `200`, `403`, `415` |
| `POST` | `/api/password/change` | Required (5/10m) | Verifies current password, revokes all sessions, issues new | `200`, `400`, `401`, `403`, `415`, `429` |
| `POST` | `/api/seed` | Public if `PARKSHARE_ENABLE_DEMO_SEED` | No-op if `profiles` non-empty; validates payload | `200`, `400`, `403`, `415` |
| `POST` | `/api/reset` | Required + `PARKSHARE_ENABLE_RESET` | Resets DB and clears session cookie | `200`, `400`, `401`, `403`, `415` |
| `POST` | `/api/listings` | Required (`owner`) | Full field + photo validation; `3 MB` max JSON | `201`, `400`, `401`, `403`, `413`, `415` |
| `PATCH` | `/api/listings/{id}` | Required (lot owner) | Merges all fields; `approved <-> paused` only; `3 MB` max | `200`, `400`, `401`, `403`, `404`, `409`, `413`, `415` |
| `DELETE` | `/api/listings/{id}` | Required (lot owner) | `409` if `pending`/`approved` bookings exist >= today | `200`, `401`, `403`, `404`, `409` |
| `POST` | `/api/bookings` | Required (`driver`) | `BEGIN IMMEDIATE`, peak concurrency, server pricing | `201`, `400`, `401`, `403`, `404`, `409`, `415` |
| `PATCH` | `/api/bookings/{id}` | Required (participant) | Transition table + peak capacity re-check on `approved` | `200`, `400`, `401`, `403`, `404`, `409`, `415` |

---

## 5. Schema, Migrations & Rollback Notes
- **Tables:** `profiles`, `sessions`, `parking_lots`, `bookings`.
- **Repeatable Migrations (`init_db()`):**
  - Checks `PRAGMA table_info(profiles)` and adds `password_hash`, `terms_version`, and `terms_accepted_at` (`TEXT NOT NULL DEFAULT ''`) if missing.
  - Checks `PRAGMA table_info(sessions)` and recreates `sessions` with `profile_id` if an older `user_id` column is present.
- **Rollback:** SQLite `ALTER TABLE ADD COLUMN` is backward-compatible with older code that ignores extra columns. For pre-existing accounts with empty `password_hash`, run `python3 server.py --set-password EMAIL` to set a password. Always back up `parkshare.db` before schema changes.

---

## 6. Environment Variables
See `.env.example` for all supported variables:
- `HOST` (default `127.0.0.1`, or `0.0.0.0` when `PORT` is set)
- `PORT` (default `4173`)
- `DB_PATH` (default `./parkshare.db`)
- `PARKSHARE_ENV` (`development` or `production`; `RENDER` env var also triggers production defaults)
- `PARKSHARE_SECURE_COOKIES` (default `false` locally, `true` in production)
- `PARKSHARE_ENABLE_DEMO_SEED` (default `true` locally, `false` in production)
- `PARKSHARE_ENABLE_RESET` (default `true` locally, `false` in production)
- `PARKSHARE_LISTING_DEFAULT_STATUS` (default `approved`)
- `PARKSHARE_DEMO_PASSWORD` (optional password for seeded demo accounts; random strong password generated and printed to `stderr` if unset)
- `PARKSHARE_TZ` (default `Asia/Kolkata`, used for business "today" and booking start/end checks)
- `PARKSHARE_TERMS_VERSION` (default `1.0`, stored in `profiles.terms_version` on signup)
- `PARKSHARE_TRUST_PROXY` (default `false` locally, `true` when `RENDER` is set; uses the **last** `X-Forwarded-For` hop for rate-limit and audit IP keying)

---

## 7. Honest Deployment Limits
- **Single-Instance Only:** `ThreadingHTTPServer` and in-memory `SlidingWindowRateLimiter` state are local to one Python process.
- **Ephemeral Disk on Free Render:** Render's free tier resets the local filesystem on restarts/deploys, wiping `parkshare.db` unless a persistent disk (`DB_PATH`) is attached.
- **Not Production-Ready:** Built as an academic/societal prototype with simulated payments only; lacks distributed rate limiting, automated backups, and email-based password recovery.
