# tv (Dispatch TV BFF)

Backend-for-frontend for the Android TV app in [vember31/dispatcharr-tv](https://github.com/vember31/dispatcharr-tv).

- **Image:** `ghcr.io/vember31/tv-bff` (CI publishes on pushes to `main` and `v*` tags)
- **Public URL:** `https://tv.${SECRET_DOMAIN}` (DNS-only Cloudflare record, `external-direct-with-errors`; Blocky resolves it to Traefik on the LAN/VPN)
- **Internal service:** `tv.media.svc.cluster.local:8080` (API), `:9090` (Prometheus metrics)
- **DB:** `tv` database + role on `postgres-18-rw`, created by the `postgres-init` container
- **Cache:** Dragonfly DB 5 (`redis://dragonfly.database.svc.cluster.local:6379/5`)
- **Recordings:** `nfs-omv-media-recordings` mounted read-only at `/recordings` for comskip `.edl` markers
- **Secrets:** ExternalSecret `tv-secret` from GitLab `tv` + `cloudnativepg` + `dispatcharr` variables
- **OIDC:** public Pocket ID client `tv-android` (device code flow), only `tv-users` group may approve; BFF reads `client_id` from the operator-generated `tv-android-oidc-credentials` Secret

Full deployment notes, Dispatcharr settings (mark-mode comskip, webhooks, recordings mount) and verification steps live in the app repo: `deploy/README.md`.

Do not expose Dispatcharr itself; only this BFF is reachable from the TV, and every API call requires a Pocket ID access token (media URLs use short-lived signed play tokens).

## Verification

```bash
kubectl -n media get pods,svc,ingress,externalsecret -l app.kubernetes.io/name=tv
kubectl -n media logs deploy/tv -f
curl -sS https://tv.${SECRET_DOMAIN}/healthz
curl -sS https://tv.${SECRET_DOMAIN}/readyz
curl -sS https://tv.${SECRET_DOMAIN}/api/v1/auth/config
```
