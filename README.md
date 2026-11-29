# Eonify Warehouse & Sales

[![CI](https://github.com/msmaftuna/payfast-eonify-devops/actions/workflows/ci.yml/badge.svg)](https://github.com/msmaftuna/payfast-eonify-devops/actions/workflows/ci.yml)

Inventory and sales system for a small wholesale shop: products, suppliers, multi-item sales,
restocks and a full stock history, with a dashboard that shows the day's takings and what needs
reordering.

Built by team **Eonify** for the PDP University DevOps course (Unit 4).
Topic: *Ombor va savdo* (inventory, suppliers, sales, reports).

## Live demo

**https://payfast-eonify-devops.onrender.com/** (API docs: [/docs](https://payfast-eonify-devops.onrender.com/docs))

> **Note:** the demo runs on Render's free plan. After about 15 minutes without visitors the
> service goes to sleep, so the first visit can take up to a minute while it starts again.
> After that it responds normally.

## Features

| Area | What it does |
|---|---|
| Sales | One sale holds several products. It is all-or-nothing: if any line is short of stock, nothing is sold and the cashier sees exactly what is missing. |
| Stock history | Every change (opening stock, restock, sale, write-off) is a row in `stock_movements`. Each product's history adds up to its current stock. |
| Restocks | Deliveries from suppliers with purchase cost. Write-offs need a reason. |
| Reports | Dashboard (today, last 7 days, low stock, best sellers) and CSV export for accounting. |
| Roles | `admin` manages products, suppliers and stock. `cashier` records sales. |
| API | REST API with token sign-in and interactive docs at `/docs`. |
| Operations | `/health` (liveness), `/ready` (database check), `/metrics` (Prometheus), JSON logs with request ids. |

## Run it

### Locally

Needs Python 3.12 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Open http://127.0.0.1:8000. On first start the app creates an `admin` and a `cashier` account
and prints their generated passwords in the log. To choose them yourself:

```bash
ADMIN_PASSWORD=choose-one CASHIER_PASSWORD=choose-another python main.py
```

An empty database gets demo data: 3 suppliers, 10 products and a week of sales. Set
`SEED_DEMO_DATA=false` to start empty, or delete `data/warehouse.db` to start over.

### With Docker (app and PostgreSQL)

```bash
cp .env.example .env               # then change every value in .env
docker compose up -d --build
```

The app runs on http://localhost:8000. Sign in as `admin` with `ADMIN_PASSWORD` from `.env`.
Data is kept in the `pgdata` volume.

### Tests and lint

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

Each test gets a fresh SQLite database. To run the same tests on PostgreSQL, set
`TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/dbname`.

## Configuration

All settings are environment variables. Nothing secret is stored in the repository.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./data/warehouse.db` | Database. PostgreSQL: `postgresql+psycopg://user:password@host:5432/db` |
| `SECRET_KEY` | random on each start | Signs session cookies and API tokens. Set it, or everyone is signed out on restart |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | `admin`, generated | First admin account, created on an empty database |
| `CASHIER_PASSWORD` | generated | Password of the demo `cashier` account |
| `SEED_DEMO_DATA` | `true` | Load demo data into an empty database |
| `TOKEN_TTL_MINUTES` | `480` | How long API tokens and sign-in sessions last |
| `UTC_OFFSET_HOURS` | `5` | Time zone for reports (Tashkent) |
| `SECURE_COOKIES` | `false` | Set to `true` behind HTTPS |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Listen address (the Docker image uses `0.0.0.0`) |
| `LOG_LEVEL` | `INFO` | Log level |

## Using the API

Open http://127.0.0.1:8000/docs, click **Authorize**, sign in, and try every endpoint in the
browser. From a terminal:

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/token \
  -d "username=cashier&password=$CASHIER_PASSWORD" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

curl -s localhost:8000/api/products -H "Authorization: Bearer $TOKEN"

curl -s -X POST localhost:8000/api/sales \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"items": [{"product_id": 1, "quantity": 2}, {"product_id": 3, "quantity": 1}]}'
```

| Method | Path | Who |
|---|---|---|
| POST | `/api/auth/token` | anyone with a username and password |
| GET | `/api/products`, `/api/products/{id}`, `/api/products/{id}/movements` | signed in |
| POST | `/api/products`, `/api/products/{id}/restock`, `/api/products/{id}/adjust` | admin |
| GET, POST | `/api/sales`, `/api/sales/{id}` | signed in |
| GET, POST | `/api/suppliers` | read: signed in, create: admin |
| GET | `/api/reports/dashboard` | signed in |
| GET | `/api/reports/sales.csv` | admin |
| GET | `/health`, `/ready`, `/metrics` | anyone |

## Architecture

```mermaid
flowchart LR
    browser["Browser: pages and forms"] -->|session cookie| web["app/web.py"]
    client["API client or Swagger UI"] -->|bearer token| api["app/api.py"]
    web --> services["app/services.py: business rules"]
    api --> services
    services --> db[("SQLite locally, PostgreSQL in Docker and CI")]
    prometheus["Prometheus"] -->|scrapes /metrics| app["FastAPI app"]
```

```mermaid
erDiagram
    SUPPLIERS ||--o{ PRODUCTS : supplies
    PRODUCTS ||--o{ SALE_ITEMS : "sold in"
    SALES ||--|{ SALE_ITEMS : contains
    USERS ||--o{ SALES : records
    PRODUCTS ||--o{ STOCK_MOVEMENTS : "changed by"
    SALES ||--o{ STOCK_MOVEMENTS : causes
    SUPPLIERS ||--o{ STOCK_MOVEMENTS : delivers
```

## Design decisions

- **No overselling, even with two cashiers at once.** Every stock change is one conditional
  `UPDATE ... WHERE quantity + change >= 0`, so the database decides, not a read-then-write in
  Python. Rows are always locked in the same order, so concurrent sales cannot deadlock.
- **Rules in the schema too.** `CHECK` constraints keep stock and prices from going negative even
  if a bug slips past the code.
- **Money in whole so'm (`BIGINT`).** No floating-point rounding errors.
- **Each sale line keeps the price it was sold at.** Changing a price later never rewrites history.
- **Time stored in UTC, reports in Tashkent time.**
- **No secrets in the repository.** Passwords and keys come from environment variables, `.env` is
  git-ignored, and passwords are hashed with scrypt.
- **Safe CSV export.** Cells starting with `=`, `+`, `-` or `@` are neutralised so the file
  cannot run formulas in Excel.
- **CSRF and redirects.** Session cookies are `SameSite=Lax`, and the sign-in redirect only
  accepts paths on this site.

## Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and on every pull request:

1. `ruff check` and the full test suite, once on SQLite and once on PostgreSQL 17.
2. Builds the Docker image, starts the app and PostgreSQL with `docker compose`, waits for the
   health check, and checks `/health`, `/ready`, `/login` and `/metrics`.

## Project layout

```
app/
  main.py            app factory: middleware, routes, health and metrics
  config.py          settings from environment variables
  models.py          tables and constraints
  services.py        business rules: sales, stock, reports
  api.py             REST API under /api
  web.py             HTML pages
  security.py        password hashing and API tokens
  deps.py            sign-in checks for the API and the pages
  observability.py   JSON logs, request ids, Prometheus metrics
  seed.py            demo data
  templates/         Jinja pages
  static/            CSS and the sale form script
tests/               pytest: API rules, pages, demo data
main.py              `python main.py` starts the server
Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## Team

Each member adds their own row through a reviewed pull request.

| Name | GitHub | Role |
|---|---|---|

## Team agreement

- GitHub Flow: `main` is protected and every change goes through a pull request.
- One branch per issue, for example `feature/12-restock-form`.
- Every pull request needs one approval before it is merged.
- Reviews happen within 24 hours.
- Commit messages say what the change does: "Add restock form", not "update".
