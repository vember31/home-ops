# CrossWatch

Self-hosted watch-history and playback sync hub, used here to keep Plex and
Silo aligned for a single household profile.

- UI: `https://crosswatch.local.${SECRET_DOMAIN}` (internal only)
- Image: `ghcr.io/cenodude/crosswatch:0.16.1`
- State: `crosswatch-config` Longhorn PVC (1 GiB) mounted at `/config`
- No database or Redis dependency; SQLite lives on the PVC

The ingress uses `networking-internal-with-errors`, so the UI is reachable from
LAN/VPN clients only. CrossWatch holds Plex and Silo tokens, so it should stay
off the public internet.

## What this deploys

- `crosswatch` Deployment in `media`, port `8787`
- `merge-config` init container that merges `overrides.json` into
  `/config/config.json` before CrossWatch starts
- `crosswatch-secret` from the `plex` GitLab variable plus the overrides
  ConfigMap, mounted read-only into the pod
- `crosswatch` Service and a Gatus check on `/healthz`
- `crosswatch-config` PVC (1 GiB, Longhorn, retained on uninstall)

## Declarative overrides

`kubernetes/apps/media/crosswatch/app/config/overrides.json` is the IaC surface.
On every pod start, the init container deep-merges it into CrossWatch's
`config.json`; arrays such as `pairs` and `scrobble.watch.routes` are replaced.
The file is rendered into the `crosswatch-secret` Secret by External Secrets, so
`{{ .PLEX_TOKEN }}` comes from the `plex` GitLab variable and
`{{ .TMDB_API_KEY }}` from the `tmdb` variable; neither appears in Git.

What the overrides currently enforce:

- Plex connection: `server_url`, `verify_ssl`, and `account_token`
- Silo connection: `server_url`, `verify_ssl`, `profile_id`, and `profile_name`
- TMDb: `api_key` from the `tmdb` GitLab variable
- Two one-way pairs, Plex → Silo and Silo → Plex, with **History** enabled
- Daily schedule at `03:30` for all enabled pairs
- Watcher enabled with Autostart and both routes, playback-only
  (`manual_marks: false`)

Two one-way pairs are how CrossWatch models a safe bidirectional sync: each
direction follows its own source. If you prefer one two-way pair, replace the
two entries with a single `"mode": "two-way"` pair after both directions are
proven. Add `"progress": {"enable": true}` to a pair's `features` if resume
positions should also be reconciled by the scheduled run.

### What is UI-owned vs. IaC-owned

- Keys present in `overrides.json` are Git-owned. UI edits to them revert on the
  next pod restart.
- Everything else is UI-owned, including Silo's access/refresh tokens, other
  TMDb metadata, sync defaults, and any pairing options not listed above.
- Because `pairs` and `scrobble.watch.routes` are arrays in the override, they
  are replaced wholesale. Pairs or routes created in the UI, and UI changes to
  their features/options, disappear on restart. Put the desired values in
  `overrides.json` if they should persist.
- Silo tokens are deliberately **not** in the overrides. They rotate when
  refreshed, so they stay on the PVC after the one-time device login.
- Plex needs no UI login when `PLEX_TOKEN` is valid. CrossWatch discovers the
  server details from the token and `server_url`; the UI may show them blank
  until the first sync.

### Applying changes

Commit the overrides; Flux updates the ConfigMap, External Secrets re-renders
`crosswatch-secret` (at most every 15 minutes), and Reloader restarts the pod so
the init container can merge it. To apply immediately:

```bash
kubectl -n media annotate externalsecret crosswatch \
  force-sync="$(date +%s)" --overwrite
kubectl -n media rollout restart deploy/crosswatch
```

## Environment variables

CrossWatch has runtime knobs, but no environment variables for connections,
pairs, or routes. Those are handled by `overrides.json` and `/config` state.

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

### 2. Verify Plex

The Plex connection is pre-seeded from the `plex` GitLab variable. Open
**Settings → Connections → Plex** and confirm it reports connected. If it does
not, check that the `plex` variable still contains `PLEX_TOKEN` and that
`crosswatch-secret` contains a rendered `overrides.json`. `PLEX_TOKEN` must be
the Plex account token, not a server-scoped/shared token, because history reads
need account access.

If CrossWatch asks for a server URL, use
`http://plex.media.svc.cluster.local:32400`. Plex's `ADVERTISE_IP` also includes
`http://192.168.10.21:32400`, so discovery normally works without entering one.

### 3. Authorize Silo once

Silo uses device authorization, so this one step cannot be seeded from Git:

1. In Silo, enable device sign-in under **Admin → Sign-in & Security**.
2. Open **Settings → Connections → Silo**. The URL is already
   `https://silo.${SECRET_DOMAIN}`.
3. Select **Connect Silo**, approve the code, choose the household profile, and
   **Save changes**.

Silo support is experimental. History is library-only, Silo sessions last 30
days (CrossWatch renews active sessions), and an unwatched Silo title can
suppress older watches. The tokens stay on the PVC and are not overwritten by
`overrides.json`.

### 4. Verify TMDb

TMDb is pre-seeded from the `tmdb` GitLab variable (`TMDB_API_KEY`). Open
**Settings → Connections → TMDb Metadata** and confirm the key is present. It
improves matching between Plex and Silo.

### 5. Verify pairs, schedule, and Watcher

The overrides create both one-way History pairs, the daily `03:30` schedule, and
both Watcher routes. In the UI:

1. **Synchronization** should show Plex → Silo and Silo → Plex. Run each once
   with **Dry run** enabled and inspect the plan before trusting it.
2. **Settings → Scheduling** should show daily at `03:30`.
3. **Settings → Scrobbler** should show both routes and Watcher running with
   Autostart enabled.

Do **not** also configure Plex webhooks for the same playback. Watcher and
webhooks writing the same events to the same destination can duplicate or
conflict. If you see echo/duplicate completions between the two directions,
check **Tools → Sync topology advisor**; manual-mark detection is already off
in the overrides, so playback-only routes stay clean. Manual marks sync on the
daily pair run; turn `manual_marks` back on for a route if you want them live.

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

Avoid creating pairs, schedules, or routes with the CLI while they are also in
`overrides.json`; the override wins on the next restart.

## Verification

```bash
kubectl -n media get helmrelease crosswatch
kubectl -n media get pods -l app.kubernetes.io/name=crosswatch -o wide
kubectl -n media logs deploy/crosswatch -f
kubectl -n media logs deploy/crosswatch -c merge-config
kubectl -n media get pvc crosswatch-config
curl -s https://crosswatch.local.${SECRET_DOMAIN}/healthz
```

The health endpoint returns `{"ok":true,"status":"ok"}`.

In the UI, use **Tools → Events** and **Analyzer** to confirm pair runs and
Watcher deliveries. Check **Settings → Scrobbler → Recent activity** after a
test playback.

## Persistence and backups

The PVC holds `config.json`, the SQLite databases, saved mappings, Silo tokens,
and `.cw_master_key`. One gigabyte is enough for a single profile with two
one-way pairs; local backups are also written under `/config/backups`, so keep
backup retention small or configure a WebDAV copy. A mounted-folder backup
destination needs a separate volume at `/backups` (or `CW_BACKUP_ROOT` pointing
at another mounted path). `retain: true` only keeps the PVC if the HelmRelease
is removed; it is not a backup.

If you want backups restorable without the PVC's generated key, add a
`CW_CONFIG_KEY` GitLab variable and expose it through an ExternalSecret. That
is not configured here; with the default setup, restore both the PVC contents
and the backup archive.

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
