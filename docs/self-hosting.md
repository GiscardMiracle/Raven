# Self-hosting Raven

This guide deploys Raven on a Linux server with Docker Compose, behind a reverse proxy that handles HTTPS. It takes about half an hour.

## What you need

- A Linux server with [Docker Engine](https://docs.docker.com/engine/install/) and the Compose plugin (`docker compose version` must work).
- A domain name, for example `raven.example.com`, with a DNS `A` record (and `AAAA` if your server has IPv6) pointing to the server.
- A reverse proxy that terminates HTTPS. This guide uses [Caddy](https://caddyserver.com), which gets certificates automatically. Any other proxy works too, see [Other reverse proxies](#other-reverse-proxies).
- A Discord account with the **Manage Server** permission on the servers you want to connect.

The commands below use `sudo docker`. Drop `sudo` if your user is in the `docker` group.

## 1. Create the Discord bot

Raven posts through a single bot account, shared by all your projects.

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**. The name you choose is the name people see on messages.
2. In **Installation**, set **Install Link** to **None**.
3. In **Bot**:
   - turn **Public Bot** off, so only you can add it to a server;
   - turn **Message Content Intent** on, otherwise the bot reads empty messages;
   - click **Reset Token** and save the token in your password manager. It is shown only once.

Treat the token like a password: never commit it, paste it in a chat or put it in an issue. If it leaks, reset it in the portal and update your `.env`.

You invite the bot to servers later, from the admin page.

## 2. Get the code and configure it

```sh
git clone https://github.com/GiscardMiracle/Raven.git raven
cd raven
cp .env.example .env
chmod 600 .env
mkdir data
sudo chown 10001:10001 data   # the user the container runs as
```

Edit `.env`:

| Variable | Value |
|---|---|
| `DISCORD_TOKEN` | The bot token from step 1. |
| `RAVEN_SECRET_KEY` | Leave empty for now, it is generated in the next step. |
| `RAVEN_DB` | Leave as is. Compose sets it to `/app/data/raven.db` inside the container. |
| `RAVEN_PUBLIC_URL` | Your public URL, for example `https://raven.example.com`, without a trailing slash. |
| `RAVEN_FORWARDED_ALLOW_IPS` | Leave as is. Compose sets it, see [Network](#network). |

## 3. Build and generate the secret key

```sh
sudo docker compose build
sed -i "s|^RAVEN_SECRET_KEY=.*|RAVEN_SECRET_KEY=$(sudo docker compose run --rm raven raven gen-secret)|" .env
```

`RAVEN_SECRET_KEY` encrypts the authenticator secrets of admin accounts. Keep a copy in your password manager: without it, a restored database is useless for logging in, and every admin has to reset their authenticator.

## 4. Start Raven

```sh
sudo docker compose up -d
curl http://127.0.0.1:8100/healthz   # prints "ok"
sudo docker compose ps               # STATUS becomes "healthy" after a few seconds
```

The database is created and migrated automatically at startup.

## 5. Create your admin account

```sh
sudo docker compose exec raven raven admin create <username>
```

The command asks for a password (at least 12 characters), shows a QR code to scan with an authenticator app (Aegis, 2FAS, Google Authenticator, 1Password...), and asks for a first code to check it works.

It then prints **10 recovery codes**. Save them in your password manager: each one replaces a TOTP code once, if you lose your phone.

## 6. Configure the reverse proxy

Add this block to your Caddyfile (often `/etc/caddy/Caddyfile`), with your domain. The same block is in [`deploy/Caddyfile.example`](../deploy/Caddyfile.example).

```caddyfile
raven.example.com {
	encode zstd gzip

	header {
		Strict-Transport-Security "max-age=31536000"
		-Server
	}

	request_body {
		max_size 1MB
	}

	reverse_proxy 127.0.0.1:8100
}
```

Back up the file, then check it before reloading, so a typo cannot take down the other sites Caddy serves:

```sh
sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy
```

### Other reverse proxies

Any proxy works if it:

- terminates HTTPS and forwards to `127.0.0.1:8100`;
- keeps the original `Host` header (Raven rejects other hosts with `421 Invalid Host header`);
- sets `X-Forwarded-For` and `X-Forwarded-Proto`.

## 7. Check the deployment

From another machine:

```sh
curl https://raven.example.com/healthz
# ok

curl -s -o /dev/null -w '%{http_code}\n' -X POST https://raven.example.com/p/test/mcp
# 401: no key, as expected

curl -m 5 http://<server-ip>:8100/healthz
# must fail: the port is not reachable from the Internet
```

Then open `https://raven.example.com/admin/` and log in. Continue with [Managing projects](managing-projects.md).

## Network

Compose publishes Raven on `127.0.0.1:8100` only. Keep it that way: **Docker bypasses host firewalls such as ufw** for published ports, so `8100:8000` without the address would expose Raven to the whole Internet, without HTTPS.

Because only the local reverse proxy can reach the container, Raven trusts the `X-Forwarded-For` header it receives (`RAVEN_FORWARDED_ALLOW_IPS="*"` in `compose.yaml`). Raven uses the real client IP for the admin login throttling. If you change the network setup so that other machines can reach the container, set this variable to the address of your proxy instead.

To use another local port, change `127.0.0.1:8100` in `compose.yaml` and in the reverse proxy configuration.

## Updating

```sh
cd raven
git pull
sudo docker compose up -d --build
```

Database migrations run automatically at startup. Check `sudo docker compose ps` and the [changes](https://github.com/GiscardMiracle/Raven/commits/main) before updating a production instance.

## What to back up

All the state is in two places:

- the `data/` directory, which holds the SQLite database;
- `RAVEN_SECRET_KEY`, which you saved in your password manager in step 3.

`DISCORD_TOKEN` can always be reset from the Developer Portal.

## Troubleshooting

| Symptom | Cause |
|---|---|
| The container restarts in a loop, logs say `unable to open database file` | `data/` is not owned by `10001:10001`. Run `sudo chown 10001:10001 data`. |
| `DISCORD_TOKEN is not set` | The variable is empty in `.env`. |
| `/admin/` returns 404 | `RAVEN_SECRET_KEY` is empty, which disables the admin page. |
| MCP requests get `421 Invalid Host header` | `RAVEN_PUBLIC_URL` does not match the domain people use, or the proxy rewrites the `Host` header. |
| The admin page shows `Discord: 401: Unauthorized` | The bot token is wrong or was reset. Update `.env`, then `sudo docker compose up -d`. |
| Messages are read with empty content | **Message Content Intent** is off in the Developer Portal. |

To read the logs: `sudo docker compose logs -f`.
