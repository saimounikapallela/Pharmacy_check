# Engineering audit — Pharmacy_check

Audit date: 2026-12-07. Scope: full backend, database layer, services, routes, frontend,
tests and deployment configuration. Every defect below was reproduced before being fixed;
measurements come from `unittest`, an ASGI latency/SQL-statement probe and a WCAG
contrast calculation over the real design tokens.

## Confirmed defects and their status

| # | Defect | Evidence | Status |
| --- | --- | --- | --- |
| 1 | Stock-in rewrote `medicines.unit_rate` for every facility, retroactively changing supply value, value-at-risk and procurement cost | probe: catalogue rate `2.50 → 99.99` from one delivery | **Fixed** — batch keeps its purchase rate, catalogue changes only with `update_catalogue_rate: true`, and a warning explains the difference |
| 2 | `status=expiring_soon` and `status=low_stock` filters returned rows whose displayed badge belonged to a different filter | probe: 6 rows returned, 2 labelled `low_stock` | **Fixed** — filters now match the badge the row renders |
| 3 | Concurrent transfers relied on a `CHECK` constraint and surfaced as `503 database unavailable` | two threads, full surplus each: one `CHECK constraint failed` | **Fixed** — writes run under `BEGIN IMMEDIATE`; integrity conflicts return `409` |
| 4 | Cross-facility search treated `%` and `_` from user input as SQL wildcards | probe: `query=%` returned all 12 medicines | **Fixed** — input is escaped with `ESCAPE '\'` |
| 5 | `/api/health` never touched SQLite, so a broken database looked healthy | code inspection | **Fixed** — the endpoint probes the database and returns `503 degraded` |
| 6 | Destructive `POST /api/demo/reset` was anonymous | verified `200` on the public deployment | **Mitigated** — optional `X-Demo-Token` (`PHARMACY_DEMO_RESET_TOKEN`), write rate limiting and same-origin enforcement |

## Security hardening added

- Security headers on every response: CSP, `X-Content-Type-Options`, `Referrer-Policy`,
  `X-Frame-Options`, `Permissions-Policy`; `Cache-Control: no-store` on `/api/*`.
- Cross-site write protection via `Origin` / `Sec-Fetch-Site` checks on `POST`-style methods.
- In-process write throttle (default 60 writes/minute per client and path, `429` with `Retry-After`).
- `/docs`, `/redoc` and `/openapi.json` are disabled unless `PHARMACY_ENABLE_DOCS=1`.
- Verified unchanged: all SQL is parameterised; database errors return a generic message with no traceback.

## Accessibility work

Contrast tokens retuned and re-measured against WCAG AA (small text 4.5:1):

| Token | Before | After |
| --- | --- | --- |
| `--muted-2` | 3.18:1 on white, 2.96:1 on paper | `#566c7f` — 5.46:1 / 5.07:1 |
| `--teal-600` (white text on it) | 3.74:1 | `#0b7a70` — 5.21:1 |
| `--warn` on `--warn-soft` | 3.14:1 | `#8a5a08` — 5.42:1 |
| `--danger` on `--danger-soft` | 4.32:1 | `#b3262a` — 5.70:1 |
| `--good` on `--good-soft` | 4.34:1 | `#0d6b4c` — 5.78:1 |
| `--info` on `--info-soft` | 4.45:1 | `#1f5c9e` — 6.03:1 |

Also added: skip link and focusable `<main>`, accessible names for every previously
placeholder-only input, `scope="col"` on all 50 column headers, `aria-label` on every data
table, `aria-current` on the active navigation item, `aria-expanded` plus `inert` for the
off-canvas sidebar, an `aria-live` view announcer, `role="status"` on toasts, 40 px icon
buttons, and a screen-reader data table mirroring every chart dataset.

## Efficiency work

- Replaced `substr(created_at, 1, 10) >= ?` with index-friendly `created_at >= ?` predicates.
- Added indexes: `batches(facility_id, expiry_date)`, `batches(medicine_id, expiry_date)`,
  `stock_movements(movement_type, facility_id, medicine_id, created_at)`,
  `redistribution_orders(medicine_id)`, `procurement_orders(facility_id, created_at)`.
- The catalogue dropdown is cached for 20 s and invalidated by any successful write.
- Measured on the seeded dataset: `/api/intelligence/summary` 16.0 ms → 9.2 ms;
  `/api/network/map` 9.0 ms → 7.5 ms (indexes dominate at larger volumes).

## Test coverage added

The suite grew from 17 to 25 tests. New coverage: catalogue repricing regression,
filter/badge consistency, LIKE-wildcard escaping, degraded health, security headers,
docs gating, cross-site write rejection, transfer validation without side effects,
concurrent double-spend (`BEGIN IMMEDIATE`), and write rate limiting.

## Still open (deliberately not changed)

- No authentication model: the app is a single-tenant demo. Adding accounts is a product
  decision, not a bug fix; the reset token and write throttle are the interim controls.
- No pagination on inventory/stockout tables (12 SKUs today). API-level `limit`/`offset`
  plus UI paging is the next step when the catalogue grows.
- Dependencies are lower-bound pinned only (`>=`). A lockfile with hashes is recommended
  before any production use.
- Charts still fall back to DOM bars if the bundled Chart.js fails; that fallback is a
  visual path, not an accessible substitute for the new hidden data tables.
