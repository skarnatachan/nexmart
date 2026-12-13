# Deployment

How NexMart runs in production: a single Hostinger KVM 2 VPS, everything in Docker, HTTPS by Caddy,
automatic deploys from GitHub Actions. Live at **https://nexmart.djangoloka.com**.

- [Architecture](#architecture)
- [Repository files](#repository-files)
- [Server setup (one time)](#server-setup-one-time)
- [DNS](#dns)
- [First deployment](#first-deployment)
- [Configuration (`.env`)](#configuration-env)
- [Automatic deploys (CI/CD)](#automatic-deploys-cicd)
- [Day-to-day operations](#day-to-day-operations)
- [Backups and restore](#backups-and-restore)
- [Adding another app to the same server](#adding-another-app-to-the-same-server)
- [Local Docker stack](#local-docker-stack)
- [Design decisions](#design-decisions)
- [Troubleshooting](#troubleshooting)
- [Known gaps](#known-gaps)

## Architecture

```
                       Internet
                          |
              ports 80 / 443 (TCP + UDP)
                          |
                 +--------v--------+
                 |      Caddy      |  automatic HTTPS, compression, security headers,
                 |  (deploy/proxy) |  serves /media/ straight from the media volume
                 +--------+--------+
                          |  "proxy" Docker network
                 +--------v--------+
                 |   web (gunicorn)|  Django, 1 process x 16 threads
                 +----+------+-----+
                      |      |
            +---------v-+  +-v----------+        +-----------------+
            | db        |  | redis      |<-------+ worker (Celery) |
            | Postgres16|  | queue+cache|        | emails, etc.    |
            +-----------+  +------------+        +-----------------+
```

- Only Caddy publishes ports. Postgres, Redis and Django are reachable only from inside Docker.
- The Anthropic API (Claude) is called from `web`; the support knowledge base (ChromaDB) lives in a volume.
- PayPal and SMTP (email) are outbound calls only.

| Service  | Image                | Role |
|----------|----------------------|------|
| `caddy`  | `caddy:2`            | TLS, routing by domain, static `/media/` |
| `web`    | built from `Dockerfile` | Django app under gunicorn; runs `migrate` + `collectstatic` on start |
| `worker` | same image as `web`  | Celery worker (order and account emails) |
| `db`     | `postgres:16-alpine` | PostgreSQL, data in the `pgdata` volume |
| `redis`  | `redis:7-alpine`     | Celery broker (db 0) and chat rate-limit cache (db 1), in memory only |

Named volumes: `nexmart_pgdata` (database), `nexmart_media` (uploads, shared read-only with Caddy),
`nexmart_chroma` (vector store), `nexmart_hfcache` (embedding model cache), plus Caddy's
`caddy_data` (certificates; do not lose it).

## Repository files

| Path | Purpose |
|------|---------|
| `Dockerfile` | Python 3.14-slim image, non-root `app` user |
| `docker/entrypoint.sh` | Runs `migrate` and `collectstatic` when `RUN_MIGRATIONS=1` (web only), then `exec`s the command |
| `docker-compose.yml` | Production stack (db, redis, web, worker) |
| `docker-compose.local.yml` | Standalone stack for trying it on your own machine |
| `deploy/proxy/` | Caddy `docker-compose.yml` and `Caddyfile` (shared by all apps on the server) |
| `deploy/backup.sh` | Nightly database + media backup |
| `.github/workflows/deploy.yml` | Test, then deploy over SSH on push to `main` |
| `.env.production.example` | Template for the server's `.env` |

## Server setup (one time)

Host: Hostinger VPS KVM 2 (2 vCPU, ~8 GB RAM), Ubuntu 26.04 LTS, no control panel.

1. **Update**, then reboot if a new kernel was installed:
   ```bash
   apt update && apt -y upgrade
   ```
2. **Create a non-root user** with sudo and your SSH public key:
   ```bash
   adduser deploy && usermod -aG sudo deploy
   mkdir -p /home/deploy/.ssh && chmod 700 /home/deploy/.ssh
   echo "<your public key>" >> /home/deploy/.ssh/authorized_keys
   chmod 600 /home/deploy/.ssh/authorized_keys && chown -R deploy:deploy /home/deploy/.ssh
   ```
   Confirm `ssh deploy@<VPS_IP>` and `sudo whoami` work **before** the next step.
3. **Harden SSH** (key-only, no root login). Ubuntu uses the first value it reads, so the file is named `00-`:
   ```bash
   sudo tee /etc/ssh/sshd_config.d/00-hardening.conf >/dev/null <<'EOF'
   PermitRootLogin no
   PasswordAuthentication no
   KbdInteractiveAuthentication no
   PubkeyAuthentication yes
   MaxAuthTries 3
   EOF
   sudo sshd -t && sudo systemctl restart ssh
   ```
   Test a fresh login (and that `root` is refused) before closing your existing session.
4. **Firewall and brute-force protection:**
   ```bash
   sudo apt install -y ufw fail2ban unattended-upgrades
   sudo ufw default deny incoming && sudo ufw default allow outgoing
   sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw allow 443/udp
   sudo ufw enable
   sudo systemctl enable --now fail2ban
   ```
   Never add `ports:` to `db` or `redis`: Docker-published ports can bypass `ufw`.
5. **Docker:**
   ```bash
   curl -fsSL https://get.docker.com -o get-docker.sh && sudo sh get-docker.sh
   sudo usermod -aG docker deploy      # log out and back in afterwards
   ```
6. **2 GB swap** (memory-spike safety net):
   ```bash
   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
   sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```
7. **Docker log rotation** so container logs cannot fill the disk (`/etc/docker/daemon.json`, then
   `sudo systemctl restart docker`):
   ```json
   {"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}
   ```
8. **Read-only GitHub access for the server** (deploy key):
   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N "" -C "nexmart-vps-deploy"
   cat ~/.ssh/github_deploy.pub     # add under the repo: Settings > Deploy keys (write access OFF)
   printf 'Host github.com\n    IdentityFile ~/.ssh/github_deploy\n    IdentitiesOnly yes\n' > ~/.ssh/config
   chmod 600 ~/.ssh/config && ssh -T git@github.com
   ```

## DNS

At the domain's DNS provider, point the names at the VPS IP:

| Type | Name | Value |
|------|------|-------|
| A | `nexmart` | `<VPS_IP>` |
| A | `@` | `<VPS_IP>` |
| CNAME | `www` | `djangoloka.com` (an `A` record to `<VPS_IP>` also works; a name cannot have both) |

Remove any old `A`/`AAAA` records on those names (a leftover `AAAA` is the usual cause of failed
certificates). Check with `dig +short nexmart.djangoloka.com`. Caddy cannot issue certificates until
DNS resolves to the server.

## First deployment

```bash
mkdir -p ~/apps && cd ~/apps
git clone git@github.com:skarnatachan/nexmart.git nexmart && cd nexmart

# from your own machine, copy the filled-in settings file (see "Configuration"):
#   scp .env.production deploy@<VPS_IP>:~/apps/nexmart/.env
chmod 600 .env

docker network create proxy                 # shared with Caddy
docker compose up -d --build                # creates the nexmart_media volume
docker compose ps                           # db, redis, web healthy; worker up

cd deploy/proxy && docker compose up -d     # Caddy: starts requesting certificates
```

One-time application setup:

```bash
cd ~/apps/nexmart
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py load_knowledge_base   # support chat knowledge base
docker compose exec web python manage.py check --deploy
```

The real admin is at `https://nexmart.djangoloka.com/<ADMIN_URL>/`; `/admin/` is a honeypot that logs
login attempts.

## Configuration (`.env`)

The server's `/home/deploy/apps/nexmart/.env` (mode `600`, never committed). Start from
`.env.production.example`. Values set directly in `docker-compose.yml` (`DEBUG=False`, `DATABASE_URL`,
`CELERY_BROKER_URL`, `CACHE_REDIS_URL`) override anything in the file.

| Variable | Notes |
|----------|-------|
| `SECRET_KEY` | Random; letters, digits, `-`, `_` only. **A `$` in an env file is treated as a variable by Docker Compose** and corrupts the value. Generate with `python3 -c "import secrets;print(secrets.token_urlsafe(64))"` |
| `APP_DOMAIN`, `ALLOWED_HOSTS` | `nexmart.djangoloka.com` |
| `CSRF_TRUSTED_ORIGINS` | `https://nexmart.djangoloka.com` |
| `USE_HTTPS` | `True` (secure cookies, HTTPS redirect, HSTS) |
| `ADMIN_URL` | Long random path for the real admin |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Create the database and build `DATABASE_URL`. Password: letters/digits only (it sits inside a URL). Only read on the **first** start of an empty volume |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | SMTP for order/account emails |
| `CLAUDE_API_KEY`, `CLAUDE_MODEL` | Support chat |
| `PAYPAL_CLIENT_ID`, `PAYPAL_SECRET_KEY`, `PAYPAL_API_BASE`, `PAYPAL_CURRENCY` | `PAYPAL_API_BASE` is the sandbox URL until you go live (`https://api-m.paypal.com`) |

## Automatic deploys (CI/CD)

`.github/workflows/deploy.yml`:

1. On every push and pull request to `main`: install requirements, run `python manage.py test`.
2. On a **push** to `main` only, and only if the tests passed: SSH to the server and run
   `git pull --ff-only`, `docker compose up -d --build`, `docker image prune -f`.

Repository secrets (Settings > Secrets and variables > Actions):

| Secret | Value |
|--------|-------|
| `VPS_HOST` | server IP |
| `VPS_USER` | `deploy` |
| `VPS_SSH_KEY` | private key of a **dedicated** key pair (public half in `deploy`'s `authorized_keys`) |

The `web` container restarts on each deploy and runs migrations, so expect 10 to 30 seconds of downtime.
Anything not committed and pushed is not deployed.

## Day-to-day operations

Run from `~/apps/nexmart` on the server.

```bash
docker compose ps                         # status and health
docker compose logs -f web                # follow app logs (also: worker, db, redis)
docker compose logs --tail 100 worker     # Celery / email problems
docker compose restart web                # restart one service
docker compose up -d --build              # apply a manual update
docker compose exec web python manage.py shell
cd deploy/proxy && docker compose logs --tail 50 caddy    # certificate / routing problems
docker stats --no-stream                  # CPU and memory per container
df -h                                     # disk space
```

Reload Caddy after editing the `Caddyfile`:
`docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile` (from `deploy/proxy`).

## Backups and restore

`deploy/backup.sh` runs nightly at 03:00 from cron (user `deploy`):

```
0 3 * * * /home/deploy/apps/nexmart/deploy/backup.sh >> /home/deploy/backups/backup.log 2>&1
```

It writes `~/backups/nexmart_db_<stamp>.sql.gz` (pg_dump) and `nexmart_media_<stamp>.tar.gz`, verifies the
archive before keeping it (temp file then rename), and deletes backups older than 14 days. The ChromaDB
store is not backed up: rebuild it with `load_knowledge_base`.

**Restore the database** (replaces data; stop writes first if the site is live):

```bash
cd ~/apps/nexmart
set -a; . <(grep -E '^(DB_USER|DB_NAME)=' .env); set +a
gunzip -c ~/backups/nexmart_db_<stamp>.sql.gz | docker compose exec -T db psql -U "$DB_USER" "$DB_NAME"
```

**Restore media:**

```bash
docker run --rm -v nexmart_media:/data -v ~/backups:/in alpine tar xzf /in/nexmart_media_<stamp>.tar.gz -C /data
```

**Test a restore without touching live data** (do this occasionally):

```bash
docker compose exec -T db createdb -U "$DB_USER" restore_test
gunzip -c ~/backups/<latest db file> | docker compose exec -T db psql -U "$DB_USER" -d restore_test -q
docker compose exec -T db psql -U "$DB_USER" -d restore_test -c "select count(*) from account_user;"
docker compose exec -T db dropdb -U "$DB_USER" restore_test
```

## Adding another app to the same server

1. Give the new app its own folder (`~/apps/<app>`) and compose stack with its own database and Redis, and
   a unique `container_name` for its web service.
2. Attach only its web service to the external `proxy` network.
3. Add a DNS `A` record for its subdomain.
4. Add a block to `deploy/proxy/Caddyfile` and reload Caddy:
   ```
   app2.djangoloka.com {
       reverse_proxy app2-web:8000
   }
   ```
5. Budget roughly 600 to 900 MB RAM per stack on the 8 GB server.

## Local Docker stack

`docker-compose.local.yml` is a self-contained copy of the stack that publishes port 8000 and has no Caddy.
It reads your local `.env` (and overrides the Docker-specific values), and takes the database name, user
and password from the `POSTGRESQL_DATABASE_*` variables.

```bash
docker compose -f docker-compose.local.yml up -d --build
docker compose -f docker-compose.local.yml exec web python manage.py createsuperuser
docker compose -f docker-compose.local.yml down        # add -v to also delete its database
```

Uploaded images do not display locally (no Caddy to serve `/media/` with `DEBUG=False`).

## Design decisions

- **Caddy over nginx:** automatic HTTPS and one short config block per app, which suits several apps on one
  small server. `flush_interval -1` keeps the live support stream unbuffered.
- **One gunicorn process, many threads:** `support/event_queue.py` keeps live-dashboard subscribers in process
  memory, so a second worker process would never receive events published in the first. Do not raise
  `--workers` without moving that queue to Redis.
- **Only `web` runs migrations** (`RUN_MIGRATIONS=1`), so the worker cannot race it.
- **Redis has no persistence** (`--save "" --appendonly no`, `noeviction`): queued emails are lost on a Redis
  restart; orders and users live in Postgres. Turn on AOF and add a volume if that stops being acceptable.
- **Backups run from cron, not Celery beat:** the script needs Docker on the host (a container would need the
  Docker socket, which is root-equivalent), and a backup must keep running when the app is down. Use Celery beat
  for in-app periodic jobs.
- **Non-root containers** and SSH key-only access with `fail2ban`.
- **HSTS `includeSubDomains`/`preload` are off** on purpose (`check --deploy` warns about them): they would bind
  every future subdomain of the domain and are hard to undo.

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| `Bad Request (400)` on the site | Domain missing from `ALLOWED_HOSTS` |
| 403 CSRF error on login/forms | `CSRF_TRUSTED_ORIGINS` missing `https://...` |
| Redirect loop | `SECURE_PROXY_SSL_HEADER` not set, or Caddy not forwarding `X-Forwarded-Proto` |
| Caddy cannot get a certificate | DNS not pointing at the server yet (check for a stale `AAAA`), or ports 80/443 blocked |
| `web` unhealthy / restarting | `docker compose logs --tail 60 web`; usually a missing or wrong `.env` value |
| `password authentication failed` after changing `DB_PASSWORD` | The database user/password are only set on the first start of an empty volume; reset the volume or change it inside Postgres |
| No emails sent | `docker compose logs worker`; wrong SMTP credentials, or `CELERY_BROKER_URL` pointing at `localhost` |
| Uploaded images missing after a deploy | `media` not on the named volume, or Caddy not mounting `nexmart_media` |
| Support chat stalls | Claude API key/limit, or gunicorn threads exhausted by open streams |
| `Secret key` looks wrong after deploy | A `$` in `SECRET_KEY` was interpreted by Compose; use only `A-Za-z0-9_-` |
| Deploy job fails at SSH | Missing/incorrect `VPS_*` secrets, or the CI key is not in `authorized_keys` |

## Known gaps

- **No off-server backup copy yet.** Backups sit on the same disk as the database; enable Hostinger snapshots
  and add an `rclone` copy (Google Drive or Backblaze B2) before storing real customer data.
- **PayPal is in sandbox mode.** Switch to live credentials and `PAYPAL_API_BASE=https://api-m.paypal.com`, then
  test one small real purchase and refund.
- **Set a monthly spending limit** in the Anthropic Console; the chat is also rate limited per user in the app.
- **Uptime monitoring** (for example UptimeRobot) is not configured in the repo.
