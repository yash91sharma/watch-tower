# Watch Tower

Watch Tower (WT) watches the Docker containers on your home-lab server. It shows the health and the resource use of each app, finds new versions, and sends alerts to your phone. It is for 1 admin and some tens of containers on 1 Docker host.

![Overview: Docker VM, top apps and charts](docs/screenshots/overview.png)

## Features

- **Health:** the state of each container, Docker healthchecks and uptime checks. Alerts when an app crashes, runs out of memory, restarts in a loop, is down, or does not start after a server restart. Also when WT cannot connect to Docker, and 14 days before the HTTPS certificate of an uptime check ends.
- **Updates:** new versions from GitHub releases or Docker Hub tags. Release notes with "security" or a CVE make an update critical. An optional LLM writes a short summary.
- **Resources:** CPU, memory, disk and network of the Docker VM and of each container, for up to 30 days. Alerts when the use is not normal.
- **Traffic:** the requests, server errors, response times and error log lines of each app, from the Traefik access log and the container logs. Alerts when they are not normal. The result of each update, for example `Errors 0.2% → 4.1%`.
- **Logs:** live logs in columns, with search, level filters, closed stack traces, and colors for errors and warnings.
- **Notifications:** encrypted Web Push to your phone. No cloud account is necessary. Your scripts can send notifications too.
- **Login:** a passkey, or a password and a TOTP code.
- **MCP:** read-only access for AI agents, for example Open WebUI.

| | |
| --- | --- |
| ![Apps: groups, health and updates](docs/screenshots/apps.png) | ![Container: release notes of a critical update](docs/screenshots/container.png) |
| ![Traffic of an app for 7 days, with an update that made it slower](docs/screenshots/traffic.png) | ![Live logs](docs/screenshots/logs.png) |

<img src="docs/screenshots/phone-overview.png" width="180" alt="Overview on a phone"> <img src="docs/screenshots/phone-container.png" width="180" alt="Container on a phone">

## Set up

You need a Docker host and Traefik with HTTPS. WT must have HTTPS, because its session cookie is `Secure`.

1. Copy `compose.yaml` and `.env.example` to a folder on the Docker host. Rename `.env.example` to `.env` and set the values that you need (see [Configuration](#configuration)).
2. If you do not have the network `traefik_internal` of your Traefik stack, make it:

   ```sh
   docker network create --internal traefik_internal
   ```

3. Start WT:

   ```sh
   docker compose up -d
   ```

4. Add a route in the Traefik dynamic config (file provider). Use your host name:

   ```yaml
   http:
     routers:
       wt:
         rule: Host(`wt.example.com`)
         entryPoints: [websecure]
         tls: {}
         service: wt
     services:
       wt:
         loadBalancer:
           servers:
             - url: http://wt:8000
   ```

5. Get the setup token with `docker logs wt`. Open WT in the browser and enter the token. Add the TOTP key to your authenticator app and set a password (12 characters or more).

Optional, on the Settings page:

- **Passkey:** in **Passkeys**, click **Add passkey**.
- **Phone notifications:** on Android, install WT as an app from the browser menu. In **Notifications**, click **Enable on this device**.
- **LLM:** set the URL and the model of an OpenAI-compatible server (for example llama.cpp or LM Studio).

## Traffic and log alerts

WT reads the error lines of all containers. For the requests, it reads the Traefik access log. Turn it on in the Traefik static config, with the default fields:

```yaml
accessLog:
  format: json
```

Traefik writes the access log on stdout. Do not exclude Traefik from WT (`wt.enable=false`). WT finds the app of each request from the backend URL (the container name, a network alias or the IP address). The Settings page shows the status, for example `Access log: found in traefik. 1,204 requests in the last hour.`

Set the alerts in **Traffic and log alerts** on the Settings page (Off, Low, Medium or High). Change them for one app in **Traffic alerts** and **Log alerts** on the container page.

A slow responses alert needs many slow requests, so that some slow requests of a quiet app give no alert. With Medium, in 10 minutes:

- 1 of 4 requests is slower than the limit (the p75). The limit is 3 times the normal of the last 24 hours, and at least 1 s. An app with fewer than 100 requests in 24 hours has no normal: its limit is 2.5 s.
- 10 or more requests are slow, in 3 or more different minutes.

WT does not use the response time of WebSockets, requests longer than 60 s and uploads above 1 MB, also not in the charts.

WT saves only counts and error types. An error type is an error line with `<*>` in place of the numbers, IDs and IP addresses. WT deletes error types after 7 days. The client IP addresses of failed logins stay in memory for 15 minutes.

WT does not look for secrets in the logs. An error type can contain a secret that an app wrote to its log.

## Security

- WT reads Docker through a read-only socket proxy. The proxy has no internet access.
- No port is published. Both containers have a read-only file system and no Linux capabilities. WT runs as a non-root user.
- Each browser tab has its own session. It locks after 5 minutes with no activity and ends after 12 hours.
- After 5 failed logins, WT blocks password logins for 15 minutes. Passkey login still works. If WT is on the internet, add a Traefik rate limit on `/api/auth/`.

## Configuration

Set these values in `.env`. All are optional.

| Name | Use |
| --- | --- |
| `WT_SECRET_KEY` | Encrypts the TOTP key and the Web Push keys in the database. Keep a copy with your backups. |
| `WT_GITHUB_TOKEN` | A GitHub token with no scopes, for a higher API rate limit. |
| `WT_PUSH_TOKEN` | Lets scripts send notifications through the HTTP API. Use 32 characters or more (`openssl rand -base64 32`): then wrong tokens from other clients cannot block your scripts. |
| `WT_LLM_API_KEY` | The API key of the LLM server, if it needs one. |
| `WT_LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING` or `ERROR`. |

A secret can also come from a file: set `WT_<NAME>_FILE`, for example `WT_PUSH_TOKEN_FILE=/run/secrets/push_token`. All other settings are on the Settings page.

Container labels:

- `wt.enable=false`: WT does not show or watch the container.
- `org.opencontainers.image.source`: the GitHub URL that WT uses to find new versions. You can also set a GitHub or Docker Hub URL on the container page.

## Notifications from scripts

On the Docker host:

```sh
docker exec wt wt notify --title "Backup failed" --body "restic exited with code 1" --priority high
```

From other hosts, when `WT_PUSH_TOKEN` is set:

```sh
curl -fsS -X POST https://wt.example.com/api/push/send \
  -H "Authorization: Bearer $WT_PUSH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title": "Backup failed", "body": "restic exited with code 1", "priority": "high"}'
```

If no device gets the notification because of a temporary fault, the HTTP API answers `202` and WT tries again. `wt notify` does not try again: it exits with 1.

## MCP

1. On the Settings page, in **MCP**, create a token. Copy it, because WT shows it only 1 time.
2. In your MCP client, add a Streamable HTTP server with the URL `https://wt.example.com/mcp` and the token as a Bearer token.

The tools are read-only. Logs are off by default. To let a client read logs and error types, turn on **Allow logs** for its token. WT sends the log lines as they are, with any secrets in them.

## Maintenance

**Lost password or authenticator:**

```sh
docker exec wt wt reset-admin
docker restart wt
docker logs wt
```

This deletes the password, the TOTP key, the passkeys, the sessions, the push subscriptions and the MCP tokens. Then do step 5 of the setup again. The settings and the container data stay.

**End all login sessions:** `docker exec wt wt revoke-sessions`

**Backup:** stop WT, copy the `wt-data` volume, then start WT. Do not copy the database while WT runs.

```sh
docker compose stop wt
docker run --rm -v wt-data:/data:ro -v "$PWD":/backup alpine tar czf /backup/wt-data.tgz -C /data .
docker compose start wt
```

To move only the settings, use **Export and import** on the Settings page. The export has no secrets.

## Screenshots

The screenshots come from a demo stack with only demo containers and demo data. To make them again, run `bash e2e/demo/run.sh` in the dev container.
