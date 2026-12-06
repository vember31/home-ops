# CrossWatch

Self-hosted watch-history and playback sync hub, used here to keep Plex and
Silo aligned for a single household profile.

- UI: `https://crosswatch.local.${SECRET_DOMAIN}` (internal only)
- Image: `ghcr.io/cenodude/crosswatch:0.16.1`
- State: `crosswatch-config` Longhorn PVC (1 GiB) mounted at `/config`
- Config: fully UI-managed, stored in `/config/config.json` on the PVC
- No database or Redis dependency; SQLite lives on the PVC

The ingress uses `networking-internal-with-errors`, so the UI is reachable from
LAN/VPN clients only. CrossWatch holds Plex and Silo tokens, so it should stay
off the public internet.

## What this deploys

- `crosswatch` Deployment in `media`, port `8787`
- `crosswatch` Service and a Gatus check on `/healthz`
- `crosswatch-config` PVC (1 GiB, Longhorn, retained on uninstall)

Nothing about CrossWatch's own configuration lives in Git. Connections, pairs,
schedules, and scrobble routes are all created in the UI and persisted on the
PVC.

## Environment variables

CrossWatch has runtime knobs, but no environment variables for connections,
pairs, or routes. Those are all set in the UI and stored in `/config`.

| Variable | Purpose |
| --- | --- |
| `TZ` | Timezone for logs and schedules (already set) |
| `WEB_PORT` | UI/API port, default `8787` (already set) |
| `CW_CONFIG_KEY` | Optional external key for `config.json` encryption. If set, it replaces `/config/.cw_master_key` and backups are portable; keep it stable, or existing encrypted values cannot be read |
| `CW_BACKUP_ROOT` | Root for the mounted-folder backup destination, default `/backups` |
| `CW_ALLOCATOR` | `jemalloc` (default) or `default` |
| `CW_CLI_ONLY` | `1` keeps the API/CLI/webhooks but disables the web UI |
| `CW_RESET_AUTH_ONCE` | One-time recovery flag that clears UI auth on next start |
| `CROSSWATCH_DB` | Alternate SQLite path; only change if you have a specific reason |
| `CW_LOG_LEVEL`, `CW_LOG_FORMAT`, `CW_LOG_COLOR` | Logging verbosity and format |
| `CW_URL`, `CW_TOKEN`, `CW_CLI_HOME` | CLI client settings, normally unnecessary inside the pod |

Provider debug/tuning variables (`CW_PLEX_*`, `CW_JELLYFIN_*`, `CW_API_HITS`,
and similar) exist for troubleshooting, but none are needed here.

## First-time setup

### 1. Create the UI account

Open `https://crosswatch.local.${SECRET_DOMAIN}` and set the local admin
account (the setup flow, or **Settings → Security** if it does not prompt).
CrossWatch does not use Pocket ID.

### 2. Connect Plex

Open **Settings → Connections → Plex**, enter the server URL
(`http://plex.media.svc.cluster.local:32400` if discovery does not find it), and
paste the Plex account token. The token must be the Plex account token, not a
server-scoped/shared token, because history reads need account access. Plex's
`ADVERTISE_IP` includes `http://192.168.10.21:32400`, so discovery normally
works without entering a URL.

### 3. Authorize Silo once

Silo uses device authorization:

1. In Silo, enable device sign-in under **Admin → Sign-in & Security**.
2. Open **Settings → Connections → Silo** and set the URL to
   `https://silo.${SECRET_DOMAIN}`.
3. Select **Connect Silo**, approve the code, choose the household profile, and
   **Save changes**.

Silo support is experimental. History is library-only, Silo sessions last 30
days (CrossWatch renews active sessions), and an unwatched Silo title can
suppress older watches. The tokens stay on the PVC.

### 4. Add a TMDb key

In **Settings → Connections → TMDb Metadata**, enter a TMDb API key. It improves
matching between Plex and Silo.

### 5. Create pairs, schedule, and Watcher routes

1. **Synchronization**: create Plex → Silo and Silo → Plex, both one-way with
   **History** enabled. Run each once with **Dry run** enabled and inspect the
   plan before trusting it.
2. **Settings → Scheduling**: enable a schedule, e.g. daily at `03:30`.
3. **Settings → Scrobbler**: add both routes and enable Watcher with Autostart
   if you want live playback sync.

Two one-way pairs are how CrossWatch models a safe bidirectional sync: each
direction follows its own source. A single two-way pair works too once both
directions are proven. Add `progress` to a pair's features if resume positions
should also be reconciled by the scheduled run.

Do **not** also configure Plex webhooks for the same playback. Watcher and
webhooks writing the same events to the same destination can duplicate or
conflict. If you see echo/duplicate completions between the two directions,
check **Tools → Sync topology advisor**. Manual marks sync on the daily pair run;
turn `manual_marks` on for a route if you want them live.

## CLI alternative

The image also includes `cw`, which talks to the same API. It is useful for
one-time Silo auth and for debugging without the UI:

```bash
kubectl -n media exec -it deploy/crosswatch -- \
  cw auth login silo --field silo.server_url=https://silo.${SECRET_DOMAIN}
kubectl -n media exec -it deploy/crosswatch -- cw pair list -o json
kubectl -n media exec -it deploy/crosswatch -- cw sync run --follow
kubectl -n media exec -it deploy/crosswatch -- cw watcher status
```

Avoid creating pairs, schedules, or routes in two places at once (UI and CLI);
each writes the same `config.json`, so the last write wins.

## Verification

```bash
kubectl -n media get helmrelease crosswatch
kubectl -n media get pods -l app.kubernetes.io/name=crosswatch -o wide
kubectl -n media logs deploy/crosswatch -f
kubectl -n media get pvc crosswatch-config
curl -s https://crosswatch.local.${SECRET_DOMAIN}/healthz
```

The health endpoint returns `{"ok":true,"status":"ok"}`.

In the UI, use **Tools → Events** and **Analyzer** to confirm pair runs and
Watcher deliveries. Check **Settings → Scrobbler → Recent activity** after a
test playback.

## Persistence and backups

The PVC holds `config.json`, the SQLite databases, saved mappings, Plex and Silo
tokens, and `.cw_master_key`. One gigabyte is enough for a single profile with
two one-way pairs; local backups are also written under `/config/backups`, so
keep backup retention small or configure a WebDAV copy. A mounted-folder backup
destination needs a separate volume at `/backups` (or `CW_BACKUP_ROOT` pointing
at another mounted path). `retain: true` only keeps the PVC if the HelmRelease
is removed; it is not a backup.

Because all configuration lives on that PVC, the PVC (or a recent archive) is
the only copy of the setup. If you want backups restorable without the PVC's
generated key, set `CW_CONFIG_KEY`; that is not configured here, so with the
default setup restore both the PVC contents and the backup archive.

## Updates

Renovate tracks `ghcr.io/cenodude/crosswatch` by tag and digest. CrossWatch is
in beta, so take a backup before applying a new image; database migrations may
not be reversible.

## Notes

- The container starts as UID/GID `1000`; the image entrypoint skips user
  creation when it is not root and only needs `/config` to be writable.
- `HOME=/tmp` keeps rclone/Python caches on the writable `emptyDir` while the
  root filesystem stays read-only.
- The 1 GiB memory limit matches upstream guidance for roughly 50k items with
  one pair. Raise it if the first full sync is OOM-killed.
- Watcher stays connected to both servers, so it creates more API traffic than
  webhooks. The home servers are local, so this is acceptable here.
