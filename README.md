# Pharmacy_check

**AI-powered medicine supply intelligence platform for a network of healthcare facilities.**

Healthcare facilities run out of medicines even when a nearby facility is holding surplus stock.
Pharmacy_check closes that gap: it tracks every batch, predicts stockouts from real dispensing
history, flags shelf-life risk, matches surplus to shortage across the facility network and
explains each recommendation with the inventory data behind it.

All data is simulated. There are no paid APIs, no external services and no real hospital
integration.

## Live demo

### **[Open the live dashboard →](https://pharmacy-check.onrender.com)**

Permanent public deployment of this `main` branch (FastAPI + SQLite, seeded four-facility demo
dataset), hosted on Render's free tier from the [`render.yaml`](render.yaml) blueprint in this repo.
The free instance sleeps after ~15 minutes of inactivity, so the first request after a quiet spell
can take 30–60 seconds to wake up.

Demo data is stored in SQLite at `/tmp/pharmacy.db`, so the service re-seeds itself on every
restart and `POST /api/demo/reset` restores the seeded dataset on demand. To deploy your own copy,
use **New → Blueprint** in Render with this repository, or run the app locally with the steps below.

---

## What the platform does

| Module | What it answers | Where it lives |
| --- | --- | --- |
| **Executive dashboard** | How many facilities, how much usable stock, what is short, what is surplus, which batches expire soon? | Dashboard view |
| **Stockout intelligence** | Average daily consumption, days of cover, predicted stockout date and a 0–100 risk score per medicine | Intelligence view |
| **Expiry intelligence** | Batch-level countdown, value at risk, projected waste, FEFO / transfer / clearance action | Expiry view |
| **Redistribution intelligence** | Donor and receiver facilities, transferable quantity, distance, urgency and a one-click transfer | Network view |
| **Procurement intelligence** | Suggested purchase quantity from burn rate, safety stock, lead time and target cover, plus "do not reorder" advisories | Procurement view |
| **AI decision intelligence** | Why a recommendation exists, which facilities are affected, the evidence used and the expected impact | Intelligence view |

Supporting stock operations:

- **Barcode stock-in** — USB wedge scanner, webcam (`html5-qrcode`) or a custom QR payload
  (`CODE|NAME|RATE|EXPIRY`) that registers a new medicine.
- **FEFO dispensing** — sells from the earliest non-expired batch first, blocks expired stock,
  warns on near-expiry batches and records every unit movement.
- **Multi-facility search** — live availability, expiry and distance for every medicine across
  all facilities.
- **Facility network map** — an SVG map built from facility coordinates with stock health per
  node and aggregated redistribution routes (no tile provider, no external map API).
- **Facility registry** — add partner facilities; coordinates are derived from distance when not
  supplied so new nodes appear on the map immediately.
- **Demo reset** — restores the seeded dataset without leaving AUTOINCREMENT gaps.

---

## How the intelligence works

All figures come from SQLite; nothing on the dashboard is hardcoded.

**Consumption velocity** — blend of recent and monthly dispensing, so a spike is respected but
not over-weighted:

```
daily_burn = 0.6 × (units sold in last 7 days ÷ 7) + 0.4 × (units sold in last 30 days ÷ 30)
days_remaining = usable non-expired units ÷ daily_burn
```

**Stockout risk** — `critical` ≤ 7 days of cover, `warning` ≤ 14 days or stock at/below the
minimum level, `watch` ≤ 30 days, otherwise `healthy`. The published risk score compares cover
with the supplier lead time plus a 30-day horizon, and is floored at 65 when usable stock is at or
below the minimum level. Projections beyond one year are reported as stable rather than a date.

**Procurement quantity**:

```
safety_stock   = max(ceil(min_stock × 0.5), ceil(daily_burn × 4))
target_stock   = ceil(daily_burn × (lead_time + 21)) + safety_stock
order_quantity = max(0, target_stock - usable_units)
```

Slow movers with more than 30 days of excess stock are excluded from buying and listed as
"Do not reorder" advisories instead.

**Redistribution** — a facility in critical/warning condition is a receiver. Any facility holding
stock above its own cover floor is a potential donor. A transfer is only proposed when the donor
batches retain at least the 14-day shelf-life buffer (plus transport time) and the candidate is the
best combination of fill ratio, distance and near-expiry stock saved from wastage.

**Expiry actions** — projected sales before expiry are compared with batch quantity to estimate
waste. A transfer is only recommended when a partner has enough genuine demand to absorb the stock;
otherwise the platform suggests FEFO dispensing plus clearance.

**Decision intelligence** — every explanation is assembled from the same metrics (`sold_7d`,
`daily_burn`, `usable_units`, `lead_time_days`, batch expiry, value at risk) and returned with a
structured evidence list, affected facilities and expected impact.

---

## Architecture

```text
Pharmacy_check/
├── app.py                      FastAPI factory, lifespan seeding, DB error handler
├── config.py                   Thresholds, currency, limits
├── database/
│   ├── db.py                   Connections (WAL, busy timeout), schema, migrations
│   └── seed.py                 Deterministic 4-facility, 12-medicine, 30-day dataset
├── routes/
│   ├── pages.py                Serves the single-page dashboard
│   ├── inventory_routes.py     Inventory, barcode, stock-in/out, demo reset
│   ├── intelligence_routes.py  Dashboard + the five intelligence modules
│   ├── network_routes.py       Facilities, network search, map, transfers
│   └── common.py               Shared facility validation
├── services/
│   ├── inventory_service.py    Expiry classification, FEFO movement, barcode parsing
│   ├── intelligence_engine.py  Metrics, risk, expiry, redistribution, procurement, decisions
│   ├── network_service.py      Facility health, map overview, atomic transfers
│   └── cache.py                5-second TTL cache for dashboard and summary payloads
├── static/
│   ├── css/styles.css          Navy / teal / white design system
│   ├── js/api.js               Fetch wrappers with consistent error messages
│   ├── js/charts.js            Chart.js renderers + DOM fallbacks
│   ├── js/scanner.js           Camera + USB scanner input
│   ├── js/app.js               Shell, navigation and start-up (ES module)
│   ├── js/modules/dom.js       DOM builders, escaping and formatters
│   ├── js/modules/state.js     Shared state and controller hooks
│   ├── js/modules/alerts.js    Toasts, stock banner and view announcer
│   ├── js/modules/facilities.js Facility list, selector and sidebar
│   ├── js/modules/inventory.js  Inventory, stock-in/out, scanner, expiry
│   ├── js/modules/network.js    Network search, SVG map, transfers
│   ├── js/modules/intelligence.js Dashboard, procurement, stockout
│   └── vendor/                 Local chart.umd.min.js and html5-qrcode.min.js (lazy-loaded)
├── templates/index.html        Application shell and all nine views
└── tests/test_pharmacy.py      Backend, API, FEFO, intelligence and regression tests
```

**Database.** SQLite with WAL journaling, `synchronous = NORMAL`, a 5-second busy timeout, a 16 MB
page cache (`cache_size = -16000`), in-memory temp tables and foreign keys enforced.
Tables: `facilities`, `medicines`, `batches`, `stock_movements`, `redistribution_orders`,
`procurement_orders`, plus `schema_migrations` for additive migrations (older databases gain the
facility coordinate columns on startup). A unique index on
`(facility_id, medicine_id, batch_number, expiry_date)` prevents duplicate batches.

**Performance.** A dashboard request computes the facility × medicine metric table once and passes
it to every intelligence module instead of rescanning the database per module. `GET /api/dashboard`
and `GET /api/intelligence/summary` are cached in process for 5 seconds (`config.ANALYTICS_CACHE_TTL_SECONDS`),
and every successful write clears the cache, so repeated view switches cost microseconds and stock
changes appear at once. Composite indexes cover `batches(facility_id, expiry_date)`,
`stock_movements(facility_id, medicine_id)`, `medicines(barcode)` and the existing
`(movement_type, facility_id, medicine_id, created_at)` scan.

All HTML, CSS, JS and JSON responses at or above 500 bytes are gzip-compressed. Cache-Control is
`public, max-age=31536000, immutable` for `static/vendor/*` (versioned filenames), `public, max-age=86400`
for other static assets, and `no-store` for `/api/*`.

**Offline readiness.** The page makes no third-party network requests. Chart.js is served from
`static/vendor/`; `html5-qrcode` lives there too but loads only when the user opens the scanner or
clicks a Camera button, so the first page load stays light. Fonts use system stacks and the CSP
allows only same-origin scripts, styles, fonts and connections. Load the page once from the app
server and the whole dashboard, including camera scanning where the browser supports it, works
without internet.

---

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Status, server date, currency, thresholds, version |
| GET | `/api/facilities` | Facilities with usable stock, alerts, SKUs, coordinates |
| POST | `/api/facilities` | Register a facility (duplicate names rejected) |
| GET | `/api/dashboard?facility_id=` | KPIs, chart datasets, top decisions |
| GET | `/api/inventory?facility_id=&search=&status=&limit=&offset=` | Batch-level inventory with filter and paging (`limit` defaults to 100, maximum 500) |
| GET | `/api/barcode/{code}?facility_id=` | Medicine, batches, warnings, partner stock |
| POST | `/api/stock-in` | Receive units / register a barcode |
| POST | `/api/stock-out` | FEFO dispense |
| GET | `/api/network/search?query=&facility_id=` | Cross-facility availability |
| GET | `/api/network/map` | Map nodes, redistribution routes, network totals |
| POST | `/api/redistribution/execute` | Atomic inter-facility transfer |
| GET | `/api/redistribution/history` | Recent completed transfers |
| GET | `/api/intelligence/stockout?facility_id=&limit=&offset=` | Module 1 with paging (`limit` defaults to 100, maximum 500) |
| GET | `/api/intelligence/expiry` | Module 2 |
| GET | `/api/intelligence/redistribution` | Module 3 |
| GET | `/api/intelligence/procurement` | Module 4 |
| GET | `/api/intelligence/decisions` | Module 5 |
| GET | `/api/intelligence/summary` | All modules in one response |
| POST | `/api/procurement/create` | Persist an approved purchase order |
| POST | `/api/demo/reset` | Restore the seeded dataset |

Errors return `{"detail": "..."}`. Validation failures return `422`, unknown facilities and
medicines return `404`, business-rule failures return `400`, and database failures return `503`
with a generic message.

---

## Running locally

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:8000>. The database is created and seeded on first start in `data/pharmacy.db`.

Optional environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `PHARMACY_DB_PATH` | `data/pharmacy.db` | SQLite database location |
| `PHARMACY_CURRENCY` | `₹` | Display currency for simulated prices |
| `PHARMACY_ENABLE_DOCS` | off | Serve `/docs`, `/redoc` and `/openapi.json` |
| `PHARMACY_DEMO_RESET_TOKEN` | unset | Require `X-Demo-Token` on `POST /api/demo/reset` |
| `PHARMACY_ADMIN_TOKEN` | unset | Require an admin token or session on every mutating endpoint |
| `ALLOWED_HOSTS` | unset | Comma-separated host list for `TrustedHostMiddleware`; a leading dot (`.onrender.com`) accepts any subdomain |
| `PHARMACY_ENV` | unset | `production` locks `ALLOWED_HOSTS` to `localhost,127.0.0.1,.onrender.com` |
| `PHARMACY_WRITE_RATE_LIMIT` | `60` | Max writes per minute per client and path (`0` disables) |
| `LOG_LEVEL` | `WARNING` | Root log level; application logs stay at `INFO` |

## Security posture

- Dependencies are pinned to exact tested versions in `requirements.txt`. Audit them with
  `python -m pip_audit -r requirements.txt`; install a hash-pinned lock with
  `python -m pip install --require-hashes -r requirements.lock`.
- `PHARMACY_ADMIN_TOKEN` and `PHARMACY_DEMO_RESET_TOKEN` default to `None`. With no token set, the
  public demo stays interactive and never returns `403`.
- When `PHARMACY_ADMIN_TOKEN` is set, every mutating endpoint (`/api/facilities`, `/api/stock-in`,
  `/api/stock-out`, `/api/redistribution/execute`, `/api/procurement/create`, `/api/demo/reset`)
  needs a matching `X-Admin-Token` header or a signed-in session and returns `403` otherwise.
- `POST /api/auth/session` exchanges the admin token for an `HttpOnly; SameSite=Strict; Path=/`
  cookie that holds a SHA-256 digest, never the token. The browser UI sends the cookie
  (`credentials: "same-origin"`) and keeps no secret in `sessionStorage`; API clients keep using
  the `X-Admin-Token` header. Token checks use `secrets.compare_digest`, and the cookie is marked
  `Secure` on HTTPS deployments.
- Security events are written by `services/audit.py` as one-line `key=value` records: rejected
  tokens with client IP, session logins, demo resets, facility registrations, stock-in/out,
  transfers, procurement orders, cross-site write denials and rate-limit hits. Tokens and stack
  traces are never logged.
- Request models use Pydantic `Field` bounds: identifiers `ge=1`, quantities `1..100000`,
  rates `gt=0`, and text `max_length` limits on every free-form string. Control characters are
  stripped from all free text, barcodes must match `^[A-Za-z0-9|._-]+$` and batch numbers
  `^[A-Za-z0-9._/-]*$`; anything else returns `422`.
- `TrustedHostMiddleware` validates the `Host` header. `ALLOWED_HOSTS` sets the list; with it
  unset a local demo accepts any host, and `PHARMACY_ENV=production` (or a Render deployment)
  locks the list to `localhost,127.0.0.1,.onrender.com`.
- Every response carries CSP (`default-src 'self'`, `base-uri 'self'`, `form-action 'self'`,
  `frame-ancestors 'none'`, `object-src 'none'`), `X-Content-Type-Options`, `Referrer-Policy`,
  `X-Frame-Options` and `Permissions-Policy`; `/api/*` responses are `no-store` and static assets
  carry long-lived public caching. The CSP allows same-origin assets only.
- Writes (`POST`-style) reject cross-site `Origin`/`Sec-Fetch-Site` values and are throttled.
- API documentation is off by default and enabled per deployment with `PHARMACY_ENABLE_DOCS=1`.
- A stock-in no longer changes the catalogue price unless `update_catalogue_rate` is sent, so
  delivery rates cannot silently revalue existing stock.
- Stock mutations run under `BEGIN IMMEDIATE`; conflicting writes return `409` instead of `503`.
- SQLite and unexpected errors return a generic `500`/`503` message — no tracebacks or connection
  details reach clients.
- `X-Frame-Options: DENY` means the app cannot be embedded in an iframe; open the URL directly.

A full audit of the defects found and fixed, with the measurements behind each item, is in
[`docs/ENGINEERING_AUDIT.md`](docs/ENGINEERING_AUDIT.md).

## Code quality

- Every business threshold and formula weight lives in `config.py` with a descriptive name:
  `BURN_WEIGHT_7D`/`BURN_WEIGHT_30D`, `RISK_CRITICAL_DAYS`/`RISK_WARNING_DAYS`/`RISK_WATCH_DAYS`,
  `RISK_MIN_STOCK_FLOOR`, `PROCUREMENT_TARGET_COVER_DAYS`, `REDISTRIBUTION_SHELF_BUFFER_DAYS`,
  the demand tiers and the redistribution offer limits. Services import them; no formula carries a
  bare magic number.
- `services/intelligence_engine.py` and `services/inventory_service.py` are split into small
  single-purpose helpers (`_calculate_daily_burn`, `_classify_stockout_risk`, `_score_donor_candidate`,
  `_upsert_batch`, `_deduct_sellable_batches`, ...). The public function of each module only
  orchestrates those helpers.
- `pyproject.toml` configures Ruff with `line-length = 100` and the `E`, `F`, `W`, `I`, `B`, `UP`
  and `SIM` rule sets, plus the formatter settings:

```bash
pip install ruff
ruff check .          # zero warnings
ruff format --check . # already formatted
```
- Every module, public function and helper carries a docstring or a JSDoc block that states its
  parameters and return shape. JavaScript helpers keep `try/catch` around every API call and fall
  back to a toast or an empty state instead of throwing into the console.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite (44 tests) covers expiry classification boundaries, barcode registration, stock-in
validation, FEFO dispensing and expired-stock blocking, inventory filters and error contracts,
dashboard KPI invariants, value-at-risk consistency, redistribution invariants, facility health and
map contracts, procurement persistence, duplicate-facility rejection, the demo-reset ID regression,
catalogue-pricing regressions, filter/badge consistency, LIKE-wildcard escaping, degraded health,
security headers, docs gating, cross-site write rejection, transfer validation, concurrent
double-spend, the write rate limiter, stock-out alert payloads, inventory/stockout pagination,
HTML accessibility semantics (alert roles, live regions, labels, SVG roles), admin-token
protection on every write endpoint, `403` on facility registration without a valid token,
timing-safe token comparison, the HttpOnly/SameSite session cookie login, `422` on unsafe barcode
and batch characters, CSP directives with TrustedHost rejection, the security audit trail,
same-origin writes behind a host-rewriting proxy, offline-only asset loading, exact dependency
pinning, gzip
compression, static `Cache-Control` policies, dashboard/summary cache invalidation after stock
writes, the TTL cache, lazy camera-library loading and 200 ms search debouncing.

## Notes and limitations

- Data is simulated and prices are illustrative; the currency label is configurable.
- Authentication and multi-user roles are out of scope for this hackathon build; the optional
  admin token, session cookie and write throttling are the interim controls on mutating endpoints.
  `render.yaml` intentionally leaves both tokens unset so the public demo stays usable — add
  `PHARMACY_DEMO_RESET_TOKEN` / `PHARMACY_ADMIN_TOKEN` (Render `generateValue: true`) before you
  expose a non-demo deployment.
- Inventory and stockout endpoints page by default at 100 rows with `limit`/`offset`; the UI
  requests the default page, so add paging controls before the catalogue grows past that size.
- Every dependency is pinned to an exact version. A hash-pinned lockfile (`pip-compile --generate-hashes`)
  is still recommended before production use.
- Camera scanning requires HTTPS or localhost; USB keyboard-wedge scanners work everywhere.
- Chart.js and `html5-qrcode` are vendored, and charts fall back to readable HTML tables if
  Chart.js cannot load. No web fonts are requested.
