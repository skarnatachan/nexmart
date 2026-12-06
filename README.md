# NexMart

An online store built with Django, with an AI support desk: customers chat about an order, and three Claude-powered agents look up the facts, decide on refunds and check for fraud. It runs as Docker containers on a single VPS.

**Live demo:** https://nexmart.djangoloka.com

## What it does

- **Shop.** Categories, products with size and colour variants, reviews with half-star ratings, and tax.
- **Accounts.** Email login, profiles with a shipping address, account activation and password-reset emails.
- **Carts.** Guests get a session cart. When they log in it merges into their saved cart.
- **Checkout.** PayPal Orders v2 through a small hand-written client. Stock is taken when payment completes and restored if the order is cancelled.
- **Refunds and tracking.** Customers can request refunds and see tracking details.
- **AI support desk.** An order-scoped chat backed by three cooperating agents, with a live staff dashboard that shows every step as it happens.
- **Admin protection.** `/admin/` is a honeypot that logs login attempts. The real admin sits at a secret path.

## Architecture

![System overview](docs/architecture/01-system-overview.png)

Everything sits behind Caddy, which handles HTTPS and serves uploaded files. Only Caddy publishes ports, so PostgreSQL and Redis are reachable only from other containers. Email goes through a Celery worker, so a mail outage never rolls back an order.

### The support agents

![Support agents](docs/architecture/02-support-agents.png)

A chat message passes the guards first (login, order ownership, rate limit, length). The support agent runs a tool loop against Claude. For refund requests it escalates to a manager agent, which asks a risk agent for a fraud verdict. The logged-in user is attached by the server to every tool call, and the model never chooses whose data it reads.

### Live staff dashboard

![Live dashboard](docs/architecture/03-live-dashboard.png)

Each saved message or log row is pushed to the dashboard over Server-Sent Events. The event queue lives in the web process's memory, which is why gunicorn runs a single process with many threads. Scaling out would need a shared channel such as Redis pub/sub first.

### Deployment

![Deploy path](docs/architecture/04-deploy-path.png)

A push to `main` runs the tests in GitHub Actions and, if they pass, deploys to the VPS over SSH. Pull requests run the tests only.

## Tech stack

| Area | Choice |
|---|---|
| Backend | Django 6, Python 3.14 |
| Database | PostgreSQL 16 (SQLite for quick local runs) |
| Async | Celery with Redis |
| AI | Anthropic Claude through the official Python SDK |
| Payments | PayPal Orders v2 |
| Frontend | Django templates, Tailwind CSS, a little vanilla JavaScript |
| Serving | gunicorn, WhiteNoise for static files, Caddy for HTTPS |
| Delivery | Docker Compose, GitHub Actions |

## Run it locally

You need Python 3.14, Node (for Tailwind) and, if you want emails, a Redis server.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npm install

cp .env.example .env        # then edit it: set SECRET_KEY and your SMTP details
python manage.py migrate
python manage.py createsuperuser
```

Run these in separate terminals:

```bash
python manage.py runserver                 # the site, at http://localhost:8000
npm run dev                                # rebuilds the CSS when templates change
celery -A nexmart worker --loglevel=info   # sends emails (needs Redis)
```

Things to know:

- `SECRET_KEY`, `EMAIL_HOST`, `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` are required. The app refuses to start without them.
- Without `CLAUDE_API_KEY` the shop works but the support chat does not.
- The real admin is at `/manage-admin/` while `ADMIN_URL` is unset in development. In production, `ADMIN_URL` is required.

## Tests

```bash
python manage.py test               # everything
python manage.py test support       # one app
```

The tests never call the Claude API; the model client is mocked. Settings still need the required variables above, so export dummy values or use your `.env`.

## Deploying your own copy

`docker-compose.yml` defines the app stack (database, Redis, web, worker). `deploy/proxy/` holds the shared Caddy proxy, which can front several apps on one server, and `deploy/backup.sh` makes nightly database and media backups. Copy `.env.production.example` to `.env` on the server and fill it in.

## Project layout

| Path | Contents |
|---|---|
| `account/`, `category/`, `store/`, `carts/`, `orders/` | The shop |
| `support/` | The AI agents, their tools, rate limiting and the live dashboard |
| `admin_honeypot/` | The vendored honeypot app (third-party code, kept as is) |
| `deploy/`, `docker/` | Caddy proxy, backup script and container entrypoint |
| `docs/architecture/` | The diagrams above |
