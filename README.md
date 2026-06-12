# Lightsail Auto IP

Lightweight web automation panel for AWS Lightsail IP rotation, latency monitoring, Cloudflare DNS sync, and multi-region probe reporting.

## Features

- Admin login with signed HTTP-only sessions.
- Encrypted storage for AWS, Cloudflare, Telegram, and webhook secrets.
- AWS Lightsail account management and instance discovery.
- Monitor task management for TCP, HTTP, and HTTPS targets.
- Built-in local probe plus optional remote probe agent.
- Latency, packet loss, status cards, history charts, and operation logs.
- Failure threshold logic with automatic Lightsail IP rotation.
- Cloudflare A record synchronization after rotation.
- Telegram and generic webhook notifications.
- Manual pause, resume, DNS sync, and emergency rotation controls.
- One-command Docker deployment.

## Quick Start

```bash
cp .env.example .env
docker compose up -d --build
```

Open `http://localhost:8080` and log in with the admin credentials from `.env`.

`ROTATION_DRY_RUN=true` is the default safety mode. Set it to `false` only after AWS, Cloudflare, and notification settings are verified.

## Optional China Probe

1. Log in to the panel.
2. Create a probe in the Probes tab.
3. Copy the generated token into `.env` as `PROBE_TOKEN`.
4. Start the probe profile:

```bash
docker compose --profile china-probe up -d --build
```

The probe pulls enabled monitor tasks from `/api/agent/v1/tasks` and posts samples to `/api/agent/v1/samples`.

## AWS Rotation Modes

- `static_ip`: allocates a new Lightsail static IP and attaches it to the configured instance.
- `reboot`: stops and starts the Lightsail instance, then reads the new public IP.

Both modes require an AWS account, Lightsail region, and instance name on the monitor task.

## Cloudflare DNS Sync

Add a Cloudflare account with an API token that can edit DNS records. On each monitor task, set:

- Cloudflare account
- Zone ID
- Record ID or record name
- `Sync DNS`

If only the record name is set, the panel looks up the A record and stores its ID after the first successful sync.

## Notifications

Supported channel config examples:

```json
{"bot_token":"123456:telegram-token","chat_id":"123456789"}
```

```json
{"url":"https://example.com/webhook","headers":{"X-Token":"secret"}}
```

## Local Development

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

## Security Notes

- Set a stable `PANEL_SECRET_KEY`; changing it makes stored secrets undecryptable.
- Use HTTPS and `SECURE_COOKIE=true` when exposed outside a trusted network.
- Keep `ROTATION_DRY_RUN=true` until your monitor thresholds are tuned.
- Use least-privilege AWS and Cloudflare credentials.

