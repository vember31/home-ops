# Reclaimerr

Media cleanup service intended to replace Maintainerr. It scans Plex (or
Jellyfin/Emby) libraries with configurable rules, tracks protection/deletion
requests, and deletes or moves media through Plex, Radarr, or Sonarr.

- UI: `https://reclaimerr.local.${SECRET_DOMAIN}` (internal only)
- Image: `ghcr.io/jessielw/reclaimerr:0.6.23`
- Upstream docs: <https://jessielw.github.io/Reclaimerr/>
- State: `reclaimerr-config` Longhorn PVC (2 GiB) mounted at `/app/data`
- Single replica, `Recreate` strategy — SQLite and the in-process workflow locks
  do not tolerate concurrent processes

## What this deploys

- `reclaimerr` Deployment in `media`, port `8000`, `/health` probes
- `reclaimerr-config` PVC for the SQLite DB, logs, avatars, and built-in backups
- `reclaimerr-secret` from the `reclaimerr` and shared `tmdb` GitLab variables
- Read-only ingress via `networking-internal-with-errors`, TLS from
  `letsencrypt-production`, external-dns record, Homepage entry, Gatus check
- Read-write NFS mounts at the same paths Plex and the *arr apps use:
  `/media`, `/media2/movies`, `/media2/tv`

## Secrets (GitLab)

Create one GitLab CI/CD variable named **`reclaimerr`** (All environments) whose
value is this JSON object, with fresh values:

```json
{
  "RECLAIMERR_JWT_SECRET": "<openssl rand -hex 32>",
  "RECLAIMERR_ENCRYPTION_KEY": "<openssl rand -hex 32>"
}
```

TMDb uses the shared **`tmdb`** variable. It must contain both credentials:
`TMDB_API_KEY` (the v3 API key, used by Kometa and Crosswatch) and
`TMDB_API_READ_ACCESS_TOKEN` (the v4 read access token, used only by
Reclaimerr because its TMDB client sends the credential as a Bearer token).
Both `reclaimerr` values are injected as `JWT_SECRET` and `ENCRYPTION_KEY`.

Store the JSON in Vaultwarden as well. `ENCRYPTION_KEY` decrypts service API
keys and tokens in the database; losing it means re-entering every integration.
The app's own generated `DATA_DIR/secrets.env` is not used because both values
are supplied explicitly.

### Initial admin

Open the UI on first start and complete the setup wizard. There is
deliberately no `ADMIN_PASSWORD` in the Secret: the app treats that variable as
a startup reset for the first admin, so keeping it in Git would reset the admin
password on every pod restart.

If you need a one-shot bootstrap instead, temporarily add
`RECLAIMERR_ADMIN_PASSWORD` to the GitLab JSON and uncomment the matching line
in `app/externalsecret.yaml`, sync, log in, then remove both.

## What is (and is not) Git-owned

Git owns everything in this directory plus the secrets above: image version,
data paths, proxy/CORS/cookie settings, resource sizing, network exposure, and
mounts.

The app stores these in SQLite and they remain UI-owned (there are no env vars
for them):

- Plex/Jellyfin/Emby servers, main server selection, and library selection
- Radarr/Sonarr and Seerr/Tautulli/Tracearr connections
- Reclaim rules, protection and approval policy, path mappings
- Scheduled tasks, notification destinations (Discord/Apprise/SMTP), and the
  automatic-deletion opt-in

That is the same boundary Maintainerr had. Configure them once in the UI; the
database lives on the retained PVC and is covered by the app's built-in weekly
backups (4 retained, zipped).

## Hardening

- Runs as UID/GID `1000` with `runAsNonRoot`, no privilege escalation, all
  capabilities dropped, `RuntimeDefault` seccomp, and a read-only root
  filesystem; only `/app/data` and `/tmp` are writable
- `COOKIE_SECURE=true`, restrictive `CORS_ORIGINS`, and `PROXY_TRUSTED_HOSTS`
  limited to the internal client/pod networks (Traefik uses
  `externalTrafficPolicy: Local`, so it forwards the real client IP)
- Ingress uses the internal Traefik middleware only; do not publish this app
- Media is mounted read-write because local delete/move fallback needs it; the
  app normally routes deletions through Plex/Radarr/Sonarr
- `TZ` is intentionally not set: the upstream entrypoint rewrites
  `/etc/localtime`, which a non-root user cannot do on a read-only root
  filesystem. Instead `/usr/share/zoneinfo/${TIMEZONE}` is mounted read-only at
  `/etc/localtime`, which is what Python and tzlocal read. Change the timezone
  via the `TIMEZONE` cluster setting, not an env var here

## Replacing Maintainerr

Maintainerr is left in place so both can run side by side during cutover.

1. Commit/sync this app. Complete the setup wizard and add the Plex server,
   Radarr, Sonarr, Tautulli/Seerr/Tracearr as needed. Keep **automatic cleanup
   deletion disabled** initially.
2. Let **Sync Media** and a scan run, and compare Reclaimerr candidates against
   Maintainerr's collections/rules. Recreate the important rules and exclusions.
3. Check `Settings → Media Servers` library selection and `Settings → Storage`
   paths: container paths should be `/media/...` and `/media2/...` to match the
   mounts here.
4. When candidates look right, enable the scan/cleanup schedule and then the
   automatic-deletion opt-in. Disable Maintainerr's cleanup tasks first so two
   tools never delete in the same window.
5. Optionally remove Maintainerr after a clean billing cycle:
   `kubernetes/apps/media/maintainerr/` and its line in
   `kubernetes/apps/media/kustomization.yaml`. Its `maintainerr-config` PVC is
   retained by the chart; delete it by hand when you no longer need the
   Maintainerr history.
