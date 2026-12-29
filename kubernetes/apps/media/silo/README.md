# Silo

Silo media server plus a GPU transcode node pinned to `k3s-gpu-worker`.

## What this deploys

- `silo` Deployment in the `media` namespace
  - Web/API on `8080`
  - Jellyfin-compatible listener on `8096`
  - Metrics on `9091`
  - Local artwork, plugins, and compatibility assets on the `silo-config` Longhorn PVC
- `transcode` Deployment pinned to `k3s-gpu-worker`
  - `MODE=transcode`
  - `NODE_NAME=gpu-worker`
  - `NODE_URL=http://silo-transcode.media.svc.cluster.local:8080`
  - `/dev/dri` mounted from the host
  - Supplemental groups `44` (video) and `992` (render)
- DNS-only public ingress for the web/API and Jellyfin-compatible listeners
  - `https://silo.${SECRET_DOMAIN}` → port `8080`
  - `https://silo-jf.${SECRET_DOMAIN}` → port `8096`
  - `external-direct-with-errors` (CrowdSec AppSec + error pages, no Cloudflare
    IP allowlist)
  - Cloudflare proxy disabled so video streaming is not subject to the free-tier
    proxy limits

Both workloads use the existing CNPG `postgres-18` cluster and Dragonfly. The
database `silo` and the `vector`, `pg_trgm`, and `citext` extensions are created
by the `postgres-init` init container.

## Before Flux applies this

Create a GitLab CI/CD variable named **`silo`** whose value is a JSON object:

```json
{
  "SILO_POSTGRES_USER": "silo",
  "SILO_POSTGRES_PASS": "replace-with-openssl-rand-hex-24",
  "SILO_SECRET_KEY": "replace-with-openssl-rand-base64-48"
}
```

Generate a single-line JSON value for the GitLab variable with:

```bash
printf '{"SILO_POSTGRES_USER":"silo","SILO_POSTGRES_PASS":"%s","SILO_SECRET_KEY":"%s"}\n' \
  "$(openssl rand -hex 24)" "$(openssl rand -base64 48 | tr -d '\n')"
```

The existing `gitlab-secret-store` reads variables from the "All environments"
scope, so the variable does not need an environment scope. Use a single-line
JSON value if you want GitLab to allow masking the variable. Keep
`SILO_SECRET_KEY` backed up separately from database backups. Silo cannot start
on an existing database without it.

The existing `cloudnativepg` variable supplies `POSTGRES_SUPER_PASS` for the
init container.

## After the first reconcile

1. Open `https://silo.${SECRET_DOMAIN}` and create the admin account. LAN, VPN,
   Guest, and IoT clients resolve the hostname to Traefik through Blocky;
   everything else uses the public DNS record.
2. Add libraries using the mounted paths:
   - `/media/movies`
   - `/media/tv`
   - `/media/videos`
   - `/media/recordings`
   - `/media/books`
   - `/media2/movies`
   - `/media2/tv`
3. Open **Admin → Playback → Nodes** and add a **Transcode** node:
   - **Name:** `gpu-worker`
   - **URL:** `http://silo-transcode.media.svc.cluster.local:8080`
   - **Group:** leave blank unless more nodes are added
   - **Max Transcodes:** `2` (or whatever your iGPU handles reliably)
4. Set the node’s **Hardware Acceleration** to **Auto**. It should report
   **VA-API** on `/dev/dri/renderD128`.
5. Under **Routing**, choose **GPU offload** so direct play and remuxing stay on
   the main server and video transcodes go to `gpu-worker`.
6. Play something that needs conversion and check **Admin → Activity** for
   `HW VAAPI`. The node’s **Acceleration** block should show **VAAPI** in green.

## Pocket ID single sign-on

Flux creates the Pocket ID side of the integration:

- `PocketIDUserGroup/silo-users` in `security` (members: `as`, `dm`, `emm`,
  `mfm`)
- `PocketIDOIDCClient/silo` in `media`, which creates the `Silo` client and
  writes its credentials to the `silo-oidc-credentials` Secret

Silo builds its callback URL from the sign-in plugin's installation ID, which
is assigned when the plugin is installed. The client therefore registers
wildcard callback URLs:

```text
https://silo.${SECRET_DOMAIN}/api/v2/auth/oauth/*/callback
https://silo.${SECRET_DOMAIN}/api/v1/auth/oauth/*/callback
```

Pocket ID itself stays behind the Cloudflare proxy at
`https://id.${SECRET_DOMAIN}`. Only Silo is DNS-only; the login redirect works
across the two hostnames.

Silo has no environment variables for OIDC or plugin settings. The plugin is
installed and configured in the admin UI, and its settings are stored in Silo's
database. After the first reconcile:

1. Sign in to `https://silo.${SECRET_DOMAIN}` and complete onboarding.
2. Confirm **Silo public URL** under **Admin → Server → General** is
   `https://silo.${SECRET_DOMAIN}`. It is set by `SILO_PUBLIC_URL` in the
   HelmRelease and is read-only in the UI. The sign-in page does not show a
   redirect URI until this is set.
3. Install **OpenID Connect Sign-in** under
   **Admin → Integrations → Plugins → Catalog**.
4. Open **Admin → Sign-in & Security → Sign-in** and configure the provider:
   - **Provider name:** `Pocket ID`
   - **Issuer URL:** `https://id.${SECRET_DOMAIN}` (or `issuer_url` from the
     `silo-oidc-credentials` Secret; it must match exactly, including any
     trailing slash)
   - **Client ID / Client secret:** from the same Secret
   - **Request the groups scope:** on
   - **Allowed groups:** `silo-users` (Pocket ID already enforces this on the
     client; leaving it blank is also fine)
   - **Admin groups:** `admins` if Pocket ID admins should also be Silo admins
   - **Request offline access:** on, if Silo should re-check access at Pocket ID
5. Run **Test the connection**, then **Turn on**.
6. Keep `dm` able to sign in with a Silo password (or another break-glass
   admin). If the provider is unavailable, use
   `https://silo.${SECRET_DOMAIN}/login?local=1`.

Read the generated client credentials with:

```bash
kubectl -n media get secret silo-oidc-credentials \
  -o jsonpath='{.data.client_id}' | base64 -d; echo
kubectl -n media get secret silo-oidc-credentials \
  -o jsonpath='{.data.client_secret}' | base64 -d; echo
```

If the operator ever rotates the client secret, update **Client secret** in
Silo. The client's `clientSecretOverlap: 168h` keeps the previous secret valid
for seven days while that change is made.

## Autopulse scans

Autopulse pushes file-scoped updates to Silo through the Jellyfin-compatible
listener on port `8096`. Silo implements Jellyfin's
`POST /Library/Media/Updated` autoscan endpoint, so autopulse's Silo target uses
`refresh_metadata: false`.

Create an API key under **Admin → Sign-in & Security → API Keys**, owned by an
admin account, and add it to the existing `silo` GitLab CI/CD variable as
`SILO_TOKEN`. Silo requires an admin key for the autoscan endpoint. The
autopulse ExternalSecret reads the token from there.

## CPU fallback

The `silo` server runs in the default `integrated` mode and has no `/dev/dri`,
so its own transcodes use software (CPU) encoding. It is the fallback when the
GPU node is unavailable.

- With **Routing → GPU offload**, video transcodes prefer a healthy transcode
  node, but the main server remains a legal candidate. Routes ending in
  “only” never fall back, so don’t use those if you want CPU fallback.
- Set the node’s **Max Transcodes** to the number of simultaneous GPU jobs you
  want (for example `2`). Without a cap, Silo keeps sending new work to a
  busy-but-healthy node instead of falling back.
- If the node is unhealthy, draining, at its job cap, or rejected by the
  planner, new work goes to the main server. If it crashes mid-stream, Silo
  moves playback to the main server or another node, usually within about 10
  seconds.
- The main server’s hardware acceleration setting should stay on **Auto**; it
  will report **SW** because there is no GPU in that pod.
- CPU fallback is best-effort. A 4K transcode may not keep up on the server’s
  CPU, and the server has a 6 GiB memory limit.

## GPU access

The iGPU is passed through to VM 405 and appears on `k3s-gpu-worker` as:

```text
/dev/dri/card0        root:video   (gid 44)
/dev/dri/card1        root:video   (gid 44)
/dev/dri/renderD128   root:render  (gid 992)
```

The transcode pod runs as UID/GID `1000` with supplemental groups `44` and
`992`. No Intel device plugin or DRA driver is required for this single GPU, but
the container must be privileged so the device cgroup allows opening
`/dev/dri`. The device is mounted read-write because VAAPI opens the render node
`O_RDWR`. The image already includes the Intel `iHD` driver.

## Scratch space

The GPU worker’s disk was expanded to 128 GiB on 2026-11-04 (about 109 GiB free
in the guest). Longhorn reports roughly 108 GiB available on the same disk. The
transcode scratch and prepared-download directory still share a 10 GiB
`emptyDir` at `/tmp` for the initial rollout. That is deliberately conservative;
once 4K transcoding is tested, `transcode-tmp` can be raised (for example to
`40Gi`). Note that the Node object may keep reporting the old 30 GiB
`ephemeral-storage` capacity until kubelet refreshes it, so don’t raise the
limit until `kubectl get node k3s-gpu-worker` reflects the new disk. A dedicated
disk remains the cleaner long-term option if Longhorn and transcode scratch
start competing for space.

Chapter thumbnails are intentionally left off because the transcode node does
not share the server’s artwork PVC. If they are needed later, move artwork to
S3 or a shared RWX volume first.

## Updates

Update the transcode node before the server when a Silo release says the node
protocol changed. Both workloads use the same versioned SemVer release pinned by
digest (`0.24.0`), so Renovate opens a PR for each new release instead of
tracking every dev build.

Before updating, take a CNPG backup and remember that database migrations cannot
be rolled back by reverting the image.

## Verification

```bash
kubectl -n media get pods -l app.kubernetes.io/instance=silo -o wide
kubectl -n media logs deploy/silo -f
kubectl -n media logs deploy/silo-transcode -f
kubectl -n media get pvc silo-config
```

Confirm the public DNS records are not proxied and the direct origin answers:

```bash
dig +short silo.${SECRET_DOMAIN} @1.1.1.1
dig +short silo-jf.${SECRET_DOMAIN} @1.1.1.1
curl -sSI https://silo.${SECRET_DOMAIN}/api/v1/health
```

The `dig` answers should be the WAN IP (`ipv4.${SECRET_DOMAIN}`), not a
Cloudflare address in `104.16.0.0/13` or `172.64.0.0/13`.

On `k3s-gpu-worker`, confirm the device is still present:

```bash
ssh duke@192.168.2.15 'ls -ln /dev/dri; LIBVA_DRIVER_NAME=iHD vainfo --display drm --device /dev/dri/renderD128 | head'
```

## Notes

- The server is pinned away from `k3s-gpu-worker` so it remains the CPU
  fallback; it can schedule on control-plane nodes.
- Media is mounted read-only at `/media` and `/media2`.
- The `silo-config` PVC holds local artwork, plugins, uploads, downloaded
  subtitles, and Jellyfin compatibility assets. Back it up with the database.
- `SILO_TRUSTED_PROXIES` is set to the pod CIDR so Traefik can supply the real
  client address. `SILO_PUBLIC_URL` and `SILO_JELLYFIN_PUBLIC_URL` set the
  canonical URLs in `server_settings` at startup.
- The Jellyfin-compatible listener is exposed at
  `https://silo-jf.${SECRET_DOMAIN}`.
- Both hostnames are public, DNS-only Cloudflare records. The Cloudflare proxy
  is disabled so streaming is not subject to the free-tier proxy limits; the
  ingresses use `external-direct-with-errors`, which keeps CrowdSec AppSec and
  the error pages in front of the app without the Cloudflare IP allowlist.
- Because no Cloudflare WAF sits in front of these hostnames, CrowdSec carries
  the whole edge policy for Silo: the `local/edge-waf` AppSec config adds the
  US-only geo allowlist, per-IP rate ceilings on the login, device-code,
  password-reset, Quick Connect, invitation/webhook-token and fingerprint
  endpoints, and drops requests for scanner paths and traversal before the rule
  sets run. OWASP CRS runs out-of-band on the same AppSec instance, so Silo gets
  SQLi/XSS/LFI/RCE coverage without single-hit blocking.
- Trusted `SECURE_CIDR` and `VPN_CIDR` clients are matched by the
  `trusted_networks_no_ban` LAPI profile before the default remediation, so a
  WAF false positive can reject a request but never leaves a household or VPN
  address with a 4h ban on every service behind the shared bouncer.
- WAN TCP 443 is the only public port. Port 80 is not forwarded, so clients
  must use `https://` explicitly.
- Blocky's global `customDNS.mapping` resolves `silo` and `silo-jf` to
  Traefik for every internal client, including Guest, IoT, and the in-cluster
  Gatus checks, so media traffic stays on the LAN. External clients use the
  public DNS record and connect over the WAN.
- The Gatus checks for both hostnames are in the `external` group and use the
  public URLs through Blocky, so they exercise the public ingress without
  hairpinning through the WAN.
- The app pods set `net.ipv4.tcp_wmem` to `4096 16384 67108864` so Silo can
  autotune its TCP send buffer for remote streams. Without it, Silo logs
  `no_net_admin` and the kernel caps the buffer at 4 MiB.
- The old `silo.local.${SECRET_DOMAIN}` and `silo-jf.local.${SECRET_DOMAIN}`
  ingress hostnames are gone. Use the public hostnames on every network; use
  `https://silo.${SECRET_DOMAIN}/login?local=1` for password break-glass.
