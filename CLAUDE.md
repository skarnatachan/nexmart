# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Run the dev server (uses .env; local sqlite/Postgres + local media)
python manage.py runserver

# Migrations (app migration dirs are gitignored - see "Migrations" below)
python manage.py makemigrations
python manage.py migrate

# Tests - unittest-style, one tests.py per app
python manage.py test                          # all apps
python manage.py test account                  # one app
python manage.py test carts.tests.CartTests.test_add_to_cart  # one test

# Tailwind CSS (output is static/css/style.css, built from static/css/input.css)
npm run dev     # watch mode
npm run prod    # minified, for collectstatic

# Celery worker (needed for order confirmation / account emails - see "Async tasks")
celery -A nexmart worker --loglevel=info
```

There is no linter/formatter configured in this repo.

## Architecture

Five first-party apps plus one vendored app, wired together through Django signals and context processors rather than direct calls — look for the connection, not just the app, when tracing a flow.

- **account** – custom user model (`account.User`, email as `USERNAME_FIELD`) plus `UserProfile` (shipping address, photo, etc.). `AUTH_USER_MODEL = "account.User"`. A `post_save` signal auto-creates a `UserProfile` for every new `User` (`account/signals.py`).
- **category** – just `Category`. Exposes `nav_categories` via a context processor wired into every template for site-wide nav.
- **store** – `Product` (variants keyed by `(product_name, size, color)` with `unique_together`), `Size`, `Color`, `Review` (one per user per product, half-star ratings), `Tax`. `Product.variants()` finds sibling size/color variants of the same product.
- **carts** – `Cart`/`CartItem`. A cart belongs to a session (`cart_id` from `carts.models.get_cart_id`) until the user logs in, then `user_logged_in` triggers `carts/signals.py` -> `merge_session_cart`, which moves guest items onto the user's persistent cart and deletes the guest cart. `carts/context_processors.py` computes cart totals (with tax) for the nav on every request.
- **orders** – `Order`/`OrderItem` (`OrderItem` snapshots product name/price/size/color at purchase time, so later edits to `Product` don't change historical orders) and `RefundRequest`. PayPal Orders v2 integration is a hand-rolled client in `orders/paypal.py` (stdlib `urllib` only, no SDK). `Order.cancel()` is the only place stock is restored, and only when the order was in `new` status (stock is taken when the order moves from `awaiting_payment` to `new`, not before).
- **admin_honeypot** – vendored third-party app (not in `requirements.txt`; lives fully in-repo under `admin_honeypot/`, see `LICENSE-NOTICE.txt`). Treat it as external code; don't "clean it up" as if it were project code.

### Admin honeypot routing

`/admin/` is a fake login that logs every attempt (`nexmart/urls.py`). The real Django admin lives at `settings.ADMIN_URL` (from env var `ADMIN_URL`), required and validated at startup when `DEBUG=False`. When testing admin-only features locally, use the path from `.env`'s `ADMIN_URL`, not `/admin/`.

### Settings (`nexmart/settings.py`)

Everything runs locally:
- **Database**: `DATABASE_URL` (default: sqlite at `db.sqlite3`). With `DEBUG=True` and `POSTGRESQL_DATABASE_NAME` set, local Postgres via `POSTGRESQL_DATABASE_*` env vars takes over.
- **Media storage**: local filesystem (`media/`), served by Django's `static()` route in `nexmart/urls.py` when `DEBUG=True`.
- **Celery broker**: `CELERY_BROKER_URL`, default `redis://localhost:6379/0`.
- **Static files**: WhiteNoise `CompressedStaticFilesStorage`.
- **Production hardening** (`SECURE_*`, secure cookies) only applies when `DEBUG=False`, and `ADMIN_URL` is required then.

### Migrations are committed

`*/migrations/` used to be gitignored; that was reversed for deployment because the Docker image runs `migrate` on start and needs the migration files. After changing a model run `makemigrations` and commit the result.

### Deployment (Docker, VPS)

`Dockerfile`, `docker-compose.yml` (db, redis, web, worker), `.env.production.example`, `deploy/proxy/` (shared Caddy reverse proxy), `deploy/backup.sh`, `.github/workflows/deploy.yml`. Gunicorn must stay at `--workers 1` (threads only): `support/event_queue.py` keeps SSE subscribers in process memory. Chroma data lives at `/app/chroma_db` (volume).

### Async tasks (Celery)

All outbound email goes through Celery tasks (`account/tasks.py`, `orders/tasks.py`), both calling a shared `_send_html_email` helper that renders an HTML template with a `.txt` fallback. Views call `.delay(...)` and catch exceptions around queuing (a broker outage must never roll back an order or signup - see `orders/views.py:_send_confirmation`). Broker is Redis (see settings above).

### PayPal flow

`orders/paypal.py` is a minimal stdlib-only PayPal Orders v2 client (no `paypalrestsdk`/`paypal-checkout-serversdk` dependency). `create_order` builds the PayPal order from an `Order`'s `subtotal`/`tax_total`/`total`; `capture_order` captures and tolerates `ORDER_ALREADY_CAPTURED` by fetching the existing capture instead of erroring. Idempotency keys (`PayPal-Request-Id`) are derived from the order number (+ total for creation).

### Session timeout vs. guest carts

`nexmart/middleware.py` subclasses `django-session-timeout`'s middleware to skip anonymous sessions - the stock middleware would expire guest sessions too, wiping out guest shopping carts. If touching session/auth middleware, keep this override; it must stay ordered after `AuthenticationMiddleware` and `MessageMiddleware` in `MIDDLEWARE`.
