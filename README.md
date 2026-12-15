# Watch Tower

Watch Tower (WT) watches the Docker containers of a home-lab server. It shows the state and the health of each container. It finds new versions on GitHub and Docker Hub and tells you which updates are important. It sends end-to-end encrypted Web Push notifications to browsers and to the Android PWA. It supports 1-tap passkey login (WebAuthn / FIDO2) with password and TOTP as a fallback. It shows the live logs. It shows the CPU, memory, disk and network use of the Docker VM and of each container.

WT is for 1 admin and some tens of containers on one Docker host.

## Deploy

1. Copy `compose.yaml` and `.env.example` to a folder on the Docker host.
2. Copy `.env.example` to `.env`. Set the values. Keep the secrets only in `.env`.
3. Start WT:

   ```sh
   docker compose up -d
   ```

`compose.yaml` needs the external Docker network `traefik_internal` from your Traefik stack. If you do not have it, make it: `docker network create --internal traefik_internal`.

WT reads Docker through a read-only socket proxy on the internal network `wt_docker`. WT gets to the internet (GitHub, Docker Hub, Web Push relays, LLM server) through `wt_egress`. The socket proxy has no internet access. No port is published. Both containers have a read-only root filesystem, no Linux capabilities and `no-new-privileges`. WT runs as a non-root user. The data is in the `wt-data` volume.

## First setup

1. Get the setup token from the WT log:

   ```sh
   docker logs wt
   ```

2. Open WT in the browser. Enter the token.
3. Add the TOTP key to your authenticator app. Set a password (12 characters or more). Enter a TOTP code.

The token works one time only. WT then asks for the password and a TOTP code at each login.

To enable 1-tap passkey login on the Android PWA (for example Pixel Chrome) or on desktop browsers:

1. Open **Settings** through WT's HTTPS domain name.
2. In **Passkeys**, enter a name and click **Add passkey**.
3. At the next login, click **Use a passkey**. Password and TOTP stay available below it as a fallback.

### Session lock

Every browser tab and PWA window gets its own session. WT requires two proofs on every API request: an `HttpOnly` browser-session cookie (`wt_browser`) and a per-tab Bearer token kept only in browser memory (RAM).

 - Opening the PWA, opening a new tab, or reloading a page requires a passkey (or password and TOTP) unlock.
 - Leaving the app idle or in the background for 5 minutes expires the session on the server and locks the app.
 - Continuous active use keeps the tab unlocked with no prompts, up to a 12-hour maximum session lifetime.
 - Switching away from the app shows an opaque privacy cover so the OS app switcher does not capture live data.
 - Sensitive security changes (adding or removing a passkey, creating an MCP token, or turning MCP log access on or off) require a confirmation if the last login or confirmation was more than 5 minutes ago. Revoking an MCP token works at once with no confirmation.

## Traefik

WT must have HTTPS, because the session cookie is `Secure`. Let Traefik do TLS. Traefik gets to WT at `http://wt:8000` on the `traefik_internal` network. Add this route to the Traefik dynamic config (file provider) and set your host name:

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

WT does not read the `X-Forwarded-*` headers, so the WT log shows the IP of Traefik, not the IP of the client. If WT is reachable from the internet, add a Traefik `rateLimit` middleware (or IP allowlist) on `/api/auth/` so one client cannot trigger the global login limit.

## Reset the admin

If you lose the password or the authenticator app:

```sh
docker exec wt wt reset-admin
docker restart wt
docker logs wt
```

The reset deletes the password, the TOTP key, all passkeys, all sessions, all push subscriptions and all MCP tokens. After the restart, the log has a new setup token. Do the first setup again. The settings and the container data stay.

To revoke all login sessions without resetting the admin or deleting passkeys:

```sh
docker exec wt wt revoke-sessions
```

## Backup

1. Stop WT: `docker compose stop wt`
2. Copy the `wt-data` volume:

   ```sh
   docker run --rm -v wt-data:/data:ro -v "$PWD":/backup alpine tar czf /backup/wt-data.tgz -C /data .
   ```

3. Start WT: `docker compose start wt`

Do not copy `wt.db` while WT runs. The copy can lose data that is still in the WAL file. Encrypt `wt-data.tgz` before you store it off the host, and set `WT_SECRET_KEY` to encrypt the TOTP secret and Web Push keys inside `wt.db` with AES-256-GCM.

To move only the settings and the release sources, use Export and Import on the Settings page. The export has no secrets.

## Resource metrics

The Overview page (`/`) shows the resources of the Docker VM (on OrbStack, the Linux VM of OrbStack), the number of apps and containers, and the CPU and memory of each app and container. App details (`/apps`) and the container page show the values of each container.

 - WT gets the values at the metrics interval on the Settings page (5 to 60 s, default 10 s). It saves the average of each minute in the DB.
 - The graphs show 1 hour to 30 days. A change of the range in one graph changes all graphs. WT keeps the 1-minute values for 24 h, the 15-minute values for 7 days and the 1-hour values for 30 days. For 100 containers, this is about 30 MB.
 - CPU % is the part of all cores of the VM (100% = all cores are busy). The label also gives the number of cores.
 - Memory is the memory of the container minus its inactive file cache, the same as `docker stats`. On OrbStack, the total memory of the VM is the memory limit in the OrbStack settings.
 - WT has its own network, so the VM network is the sum of the networks of the containers.
 - WT reads the VM values from `/proc` in its container, and the disk size of its data volume. The socket proxy already allows `GET /containers/{id}/stats`, so WT needs no more access.
 - WT does not get the values of the containers with `wt.enable=false` and does not count them. The VM values include them.
 - The Overview page shows a live **Top apps now** breakdown (CPU, Memory, Disk I/O), a **Total / By app** stacked chart toggle, a **Sort by** selector on the Apps list, and active anomaly alert banners.
 - System anomaly alerts run every minute using the **System alerts** preset on Settings (`Off`, `Low`, `Medium` default, `High`). When an LLM is set, WT generates a 1-line triage message from the metrics and recent container logs, with automatic fallback if the LLM is unavailable.
 - The header notification bell keeps 30 days of sent notifications (resource alerts, container health, app updates and script pushes) with unread counts and clear controls.

## Env vars

| Name | Default | Use |
| --- | --- | --- |
| `DOCKER_HOST` | none | Docker API URL. `compose.yaml` sets it to the socket proxy. |
| `WT_DATA_DIR` | `/data` | Folder for the SQLite DB. |
| `WT_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `WT_GITHUB_API_URL` | `https://api.github.com` | GitHub API URL. Change it only for tests. |
| `WT_DOCKERHUB_API_URL` | `https://hub.docker.com` | Docker Hub API URL. Change it only for tests. |
| `WT_GITHUB_TOKEN` | none | Secret. GitHub token for a higher API rate limit. |
| `WT_PUSH_TOKEN` | none | Secret. Bearer token for `POST /api/push/send` (notifications from scripts). No spaces in the token. |
| `WT_LLM_API_KEY` | none | Secret. API key of the LLM server. |
| `WT_SECRET_KEY` | none | Secret. Encrypts the TOTP secret and Web Push keys in `wt.db`. |
| `WT_PUSH_TEST_URL` | none | Override the allowed Web Push origin. Change it only for tests. |

`.env.example` does not have `DOCKER_HOST`, `WT_DATA_DIR`, `WT_GITHUB_API_URL`, `WT_DOCKERHUB_API_URL` and `WT_PUSH_TEST_URL`. `compose.yaml` sets `DOCKER_HOST`, and the defaults of the others are correct for a deploy.

Each secret can also come from a file: set `WT_<NAME>_FILE` (for example, `WT_PUSH_TOKEN_FILE=/run/secrets/push_token`). Do not set both.

All other settings (check interval, health check defaults, restart loop rule, metrics interval, LLM) are on the Settings page.

## Notifications

WT sends end-to-end encrypted Web Push notifications (RFC 8291 `aes128gcm` and RFC 8292 VAPID) with no external notification server or cloud account:

1. On Android (for example Pixel Chrome), install WT as an app from the browser menu, then open **Settings**.
2. In **Notifications**, enter a device name and click **Enable on this device**.
3. Click **Send test notification** to check delivery.

Scripts on the Docker host can send notifications through the same push path with no token:

```sh
docker exec wt wt notify --title "Backup failed" --body "restic exited with code 1" --priority high --path /
```

Scripts in other containers or on remote hosts can call the HTTP API when `WT_PUSH_TOKEN` is set:

```sh
curl -fsS -X POST https://wt.example.com/api/push/send \
  -H "Authorization: Bearer $WT_PUSH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title": "Backup failed", "body": "restic exited with code 1", "priority": "high", "path": "/"}'
```

Container labels:

 - `wt.enable=false`: WT does not show or watch this container.
 - `org.opencontainers.image.source`: the GitHub URL of the release source. You can change it on the container page.

## Health checks

WT does its own health checks. The **Health checks** section on the Settings page has the defaults. The **Health checks** card on the container page can change them for one container. An empty field uses the default.

 - **Uptime check:** WT sends an HTTP GET to the URL of the container at the interval (30 min to 24 h, default 6 h). HTTP 200 to 399 in 10 s is up. WT verifies TLS and does not follow redirects. After a failure, WT checks again after 1 min. After N failures in a row (default 3), WT sends "down". While the app is down, WT checks each 30 min. The first success sends "up again". **Check now** runs the check at once.
 - Use a URL that WT can reach: an internal URL on a shared network (for example `http://app:8080/health` on `traefik_internal`), or the public URL. WT does not check loopback and link-local addresses. A URL with a user name or a password is not allowed.
 - WT does the uptime check only while the container runs, and 2 min after a start. The Health badge shows the uptime check (`Up`, `Down`, `Uptime pending`). It shows `Uptime pending` until the first check passes or N checks fail. "Host not found" means that the host name does not resolve inside the WT container. A container with no URL shows the Docker healthcheck.
 - **Crash alert** (on by default): when a container stops with an exit code that is not 0 and does not start again in X min (default 5), WT sends "crashed". The message gives the exit code and tells if the cause was out of memory. The next start sends "runs again". A manual stop (`docker stop`, `compose down`, a recreate) does not send an alert.
 - **Restart loop:** N restarts in M minutes. See the Settings page.

When you add an uptime URL, remove the Compose `healthcheck` of that container. Then one problem gives one alert.

## Release sources

WT finds new versions from the release source of each container:

 - GitHub: the latest release, with its release notes. Enter `https://github.com/owner/repo`.
 - Docker Hub: the image tags, with no release notes. Enter `https://hub.docker.com/r/namespace/repo`. Use this for apps with no GitHub releases (for example SearXNG).

The source label comes first. An image on Docker Hub with no label gets its Docker Hub repo. On Docker Hub, WT compares only tags of the same kind: the same `v`, number of parts and suffix (`16.4-alpine` updates to `16.5-alpine`, not to `17`). A commit hash suffix matches any commit hash (`2026.11.20-a7959eeaf` updates to `2026.11.26-b5605b8f2`).

## MCP (Open WebUI and AI agents)

WT exposes a read-only, stateless Streamable HTTP MCP server at `/mcp` (`https://wt.example.com/mcp`, or `http://wt:8000/mcp` on an internal Docker network).

1. Open **Settings** and scroll to **MCP**.
2. Enter a token name (for example `Open WebUI`). Leave **Allow container logs** off unless you trust the client with capped, secret-redacted logs.
3. Click **Create token** and copy the token once. WT stores only its SHA-256 hash.
4. In Open WebUI (**Admin Settings > Integrations > External Tool Servers > Add Connection**):
   - Set **Type** to `MCP (Streamable HTTP)`.
   - Set **URL** to `https://wt.example.com/mcp` (or `http://wt:8000/mcp` if Open WebUI shares a Docker network with WT).
   - Set **Auth** to `Bearer` and paste the token.
5. To turn log access on or off for an existing client, use the **Allow logs** checkbox in Settings. To revoke access immediately, click **Remove**.

When no MCP tokens exist, `/mcp` rejects all requests. Containers with `wt.enable=false` stay hidden from all MCP tools. `wt reset-admin` deletes all MCP tokens; `wt revoke-sessions` keeps them.
