# CLAUDE.md — home-ops Repository Guide

## What This Is

GitOps-managed home Kubernetes infrastructure. A k3s cluster running on Ubuntu VMs in Proxmox, reconciled by **Flux CD** (via Flux Operator). All changes go through Git — no manual `kubectl apply`.

**Owner**: @vember31  
**Repo**: https://github.com/vember31/home-ops  
**Timezone**: America/Chicago

## Directory Structure

```
kubernetes/
├── apps/                  # All application manifests, organized by namespace
│   ├── <namespace>/       # e.g., monitoring, downloads, media, networking
│   │   ├── namespace.yaml
│   │   └── <app>/
│   │       ├── ks.yaml              # Flux Kustomization (entry point for Flux)
│   │       └── app/                 # Actual resources
│   │           ├── helmrelease.yaml
│   │           ├── kustomization.yaml
│   │           ├── externalsecret.yaml
│   │           └── config/          # ConfigMap files
├── bootstrap/             # Cluster init docs and k3s setup
├── flux/                  # Flux config: repositories, vars, FluxInstance
│   ├── apps.yaml          # Top-level: defines cluster-apps, flux-repositories, flux-vars
│   ├── repositories/      # HelmRepository and OCIRepository sources
│   └── vars/
│       ├── cluster-settings.yaml   # ConfigMap with IPs, CIDRs, names
│       └── cluster-secrets.yaml    # ExternalSecret pulling from GitLab
└── templates/
    ├── yaml-templates/    # Boilerplate for new apps (helmrelease, ks, externalsecret)
    └── gatus/             # Gatus health-check templates (internal, external, dns)

configs/                   # Network device configs (frr)
scripts/                   # Utility scripts (node setup, blocky, redis)
.github/
├── renovate.json5         # Renovate main config
├── renovate/              # Modular Renovate config files
└── workflows/             # GitHub Actions (cloudflare-ips, qbt-versions)
```

## App Conventions

### Adding/Modifying an App

Every app follows the same pattern: `kubernetes/apps/<namespace>/<app-name>/`

1. **`ks.yaml`** — Flux Kustomization. Tells Flux what to reconcile, with dependency ordering and variable substitution.
2. **`app/helmrelease.yaml`** — HelmRelease defining the chart, version, and values.
3. **`app/kustomization.yaml`** — Kustomize resource list. Often includes `externalsecret.yaml`, gatus templates, configMapGenerators.
4. **`app/externalsecret.yaml`** — Pulls secrets from GitLab via `gitlab-secret-store` ClusterSecretStore.
5. **Namespace-level `kustomization.yaml`** — The `kustomization.yaml` at `kubernetes/apps/<namespace>/kustomization.yaml` must include a reference to the new app's `ks.yaml` (e.g., `- ./my-app/ks.yaml`). **This is required for Flux to discover the app.**

Templates live in `kubernetes/templates/yaml-templates/` — use them as starting points.

### Key Patterns

- **Schema comments**: Every YAML file starts with `# yaml-language-server: $schema=...` for IDE validation.
- **Variable substitution**: Flux `postBuild.substitute` injects `${VARIABLE}` from `cluster-settings` ConfigMap and `cluster-secrets` Secret. Per-app vars like `${APP}` and `${GATUS_SUBDOMAIN}` are set in `ks.yaml`.
- **Secrets**: Never committed to git. Stored in GitLab CI/CD variables, fetched by External-Secrets operator via `gitlab-secret-store`. The agent can create/update variables via the GitLab API — see "Managing GitLab CI/CD variables (secrets)" under Common Tasks.
- **Config reload**: Apps using ConfigMaps have `reloader.stakater.com/auto: "true"` annotation for automatic restarts on config changes.
- **Ingress**: Uses Traefik with annotations for cert-manager (`letsencrypt-production`), external-dns (`traefik.local.${SECRET_DOMAIN}`), and Traefik middlewares.
- **RBAC**: Most apps have a ServiceAccount with minimal Role for ConfigMap access.
- **HelmRelease boilerplate**: `interval: 30m`, rollback strategy, `maxHistory: 1`, remediation retries. See `kubernetes/templates/yaml-templates/helmrelease.tmpl`.
- **chartRef vs chart.spec**: Newer HelmReleases use `spec.chartRef` (OCIRepository); older ones use `spec.chart.spec` (HelmRepository). Both work.
- **ConfigMapGenerator**: Uses `disableNameSuffixHash: true` for stable names. Often paired with `generatorOptions.annotations` for Flux substitution.

## Core Infrastructure

| Component | Purpose |
|---|---|
| **Flux CD** (Flux Operator) | GitOps reconciliation from this repo |
| **Traefik** | Ingress controller, reverse proxy |
| **Cilium** | CNI (eBPF), replaces kube-proxy + flannel |
| **MetalLB** | BGP-based LoadBalancer IP assignment |
| **cert-manager** | TLS certificates (Let's Encrypt) |
| **External-Secrets** | Secrets from GitLab CI/CD variables |
| **CloudNative-PG** | PostgreSQL operator + clusters |
| **Dragonfly** | Redis-compatible in-memory store |
| **Longhorn** | Distributed block storage |
| **VictoriaMetrics** | Metrics (Prometheus-compatible) |
| **VictoriaLogs** + Fluent Bit | Log aggregation |
| **Grafana** (operator) | Dashboards |
| **Blocky** | Primary DNS (daemonset) |
| **external-dns** | Syncs ingress to Cloudflare DNS |
| **system-upgrade-controller** | Automated k3s rolling updates |
| **Reloader** | Restarts pods on ConfigMap/Secret changes |

## Networking

- **Cluster**: k3s with Cilium CNI, MetalLB for LoadBalancer
- **Ingress**: Traefik at `192.168.10.20`
- **DNS**: Blocky (primary, `192.168.10.22`), AdGuard Home (secondary, LXC)
- **Domain**: `*.local.${SECRET_DOMAIN}` for internal services
- Key CIDRs: Secure `192.168.2.0/24`, LB `192.168.10.0/24`, Pods `10.42.0.0/16`, Services `10.43.0.0/16`

## Renovate

Automated dependency management with modular config in `.github/renovate/`:
- **Semantic commits**: `chore(container)`, `fix(helm)`, `feat(...)` format
- **Auto-merge**: Digest updates for specific containers, some chart updates
- **Custom managers**: Regex-based detection for Helm, Docker, GitHub releases, Grafana dashboards
- **Special versioning**: k3s (`+k3s1` suffix), CNPG images (`-trixie` suffix), date-based versions

## Cluster Access

SSH into nodes directly via the secure subnet. Control-plane nodes 11–15, worker nodes 51–53:

```
ssh <user>@192.168.2.11   # node 1 (control-plane)
ssh <user>@192.168.2.12   # node 2 (control-plane)
ssh <user>@192.168.2.13   # node 3 (control-plane)
ssh <user>@192.168.2.14   # node 4 (control-plane)
ssh <user>@192.168.2.15   # node 5 (control-plane)
ssh <user>@192.168.2.51   # worker 1
ssh <user>@192.168.2.52   # worker 2
ssh <user>@192.168.2.53   # worker 3
```

(`<user>` is the local admin account — not committed here for privacy.)

## Common Tasks

### Checking etcd fragmentation

Port-forward to VictoriaMetrics and query the two key metrics:

```bash
kubectl port-forward svc/vmsingle-victoria-metrics-k8s-stack 8428:8428 -n monitoring &
sleep 3

curl -s "http://localhost:8428/api/v1/query" \
  --data-urlencode "query=etcd_mvcc_db_total_size_in_bytes" > /tmp/etcd_total.json
curl -s "http://localhost:8428/api/v1/query" \
  --data-urlencode "query=etcd_mvcc_db_total_size_in_use_in_bytes" > /tmp/etcd_inuse.json

kill %1

python3 << 'EOF'
import json
total_data = json.load(open('/tmp/etcd_total.json'))
inuse_data = json.load(open('/tmp/etcd_inuse.json'))
inuse_map = {r['metric']['instance']: float(r['value'][1]) for r in inuse_data['data']['result']}
print(f"{'Instance':<22} {'Total':>10} {'In-Use':>10} {'Fragment':>10} {'Frag%':>7}")
print("-" * 65)
for r in sorted(total_data['data']['result'], key=lambda x: x['metric']['instance']):
    inst = r['metric']['instance']
    total = float(r['value'][1])
    inuse = inuse_map.get(inst, 0)
    frag = total - inuse
    pct = (frag / total * 100) if total > 0 else 0
    print(f"{inst:<22} {total/1024/1024:>9.1f}M {inuse/1024/1024:>9.1f}M {frag/1024/1024:>9.1f}M {pct:>6.1f}%")
EOF
```

**What to look for**: Fragmentation (absolute bytes) is the defrag trigger — threshold is **50 MB**. Fragmentation % of 40–50% is normal mid-cycle; it spikes before the nightly defrag (23:30 CT) and drops immediately after. The `etcd-defrag` CronJob in `kube-system` handles this automatically.

### Debugging cluster outages

See `docs/runbooks/cluster-investigation.md` for ready-to-run queries covering:
- etcd WAL fsync latency (start here — slow etcd cascades into everything)
- Node iowait across all nodes (known chronic baseline: node3 ~29%, node4 ~43%)
- VictoriaLogs app log queries
- Redis/Dragonfly, CNPG leader election, Flux upgrade, API server signals
- Node → IP mapping and port-forward quick-start

### Finding an app's config
```
kubernetes/apps/<namespace>/<app-name>/app/helmrelease.yaml
```

### Finding what secrets an app uses
Check `kubernetes/apps/<namespace>/<app-name>/app/externalsecret.yaml` — the `remoteRef.key` values are GitLab CI/CD variable names.

### Managing GitLab CI/CD variables (secrets)

The agent can create/update/delete project CI/CD variables directly through the GitLab REST API v4 — no browser needed.

- **GitLab**: `https://gitlab.com`, project **`52307911`** (parsed from `projectID` in `kubernetes/apps/kube-system/external-secrets/stores/gitlab-cluster-secret-store.yaml`).
- **Auth**: the same PAT external-secrets uses lives in the Kubernetes secret `kube-system/gitlab-secret` key `token`. It has `read_user` + `api` scope, so it can write variables. Read it on demand — never commit, log, or echo it (or variable values):

```bash
TOKEN=$(kubectl get secret gitlab-secret -n kube-system -o jsonpath='{.data.token}' | base64 -d)
PROJECT=52307911
BASE="https://gitlab.com/api/v4/projects/$PROJECT/variables"

# list variable names only
curl -sS -H "PRIVATE-TOKEN: $TOKEN" "$BASE?per_page=100" | jq -r '.[].key'

# create (POST) or update (PUT) — JSON body avoids quoting issues with multiline/quoted values
jq -n --arg key "my_new_key" --arg value "$SECRET_VALUE" \
  '{key: $key, value: $value, variable_type: "env_var", protected: false, masked: false, raw: true, environment_scope: "*"}' \
  | curl -sS -X POST -H "PRIVATE-TOKEN: $TOKEN" -H "Content-Type: application/json" -d @- "$BASE"

jq -n --arg value "$NEW_VALUE" '{value: $value}' \
  | curl -sS -X PUT -H "PRIVATE-TOKEN: $TOKEN" -H "Content-Type: application/json" -d @- "$BASE/my_new_key"

# delete
curl -sS -X DELETE -H "PRIVATE-TOKEN: $TOKEN" "$BASE/my_new_key"
```

Rules / gotchas:
- **Variable keys cannot contain `-`** — use underscores (e.g. `pocket_id_users_dm`, `cluster_secrets`). ExternalSecrets reference them via `remoteRef.key`.
- Keep `environment_scope: "*"` (All environments), `raw: true` ("Expand variable reference" off), `masked: false` (GitLab rejects JSON punctuation), `protected: false` unless a workflow needs it.
- Values consumed by `dataFrom.extract` must be valid JSON — minify with `jq -c` (single line).
- ExternalSecrets re-pull on their `refreshInterval` (often `1h`). Force immediately after changing a variable:
  `kubectl annotate externalsecret <name> -n <ns> force-sync=$(date +%s) --overwrite`
  New ExternalSecrets created by Flux pick up the variable on first sync.
- The project currently has ~74 variables; list with `?per_page=100` (paginate with `&page=N` if it grows past 100).
- `scripts/add-pocket-id-user.py` uses this API to push `pocket_id_users_<initials>` automatically (skip with `--skip-gitlab`). Reuse its helper functions (`resolve_gitlab_project_id`, `resolve_gitlab_token`, `upsert_gitlab_variable`) if scripting another secret.

### Checking Flux variable substitution
Global vars: `kubernetes/flux/vars/cluster-settings.yaml`  
Per-app vars: the `postBuild.substitute` section in the app's `ks.yaml`

### Understanding dependencies
Check `spec.dependsOn` in `ks.yaml` files. Common chain: `external-secrets` -> `external-secrets-stores` -> apps that use secrets.

## Commit Conventions

- Semantic commits: `type(scope): message`
- Types: `feat`, `fix`, `chore`, `docs`
- Scope is usually the app name or category
- Recent examples from git log: `fix(grafana): ...`
