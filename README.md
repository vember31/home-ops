
<div align="center">

<img src="https://raw.githubusercontent.com/vember31/home-ops/main/home-ops%20logo.png" align="center" width="144px" height="144px"/>

### My Home Operations Repository :house_with_garden:

_... managed via Kubernetes, Flux, and Renovate_ 🤖

</div>

<div align="center">

[![Kubernetes](https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fvember31%2Fhome-ops%2Fmain%2Fkubernetes%2Fapps%2Finfrastructure%2Fsystem-upgrade-controller%2Fplans%2Fserver.yaml&query=spec.version&style=for-the-badge&logo=kubernetes&logoColor=white&label=%20)](https://k3s.io/)&nbsp;&nbsp;
[![Status-Page](https://img.shields.io/endpoint?url=https%3A%2F%2Fstatus.vember31.xyz%2Fapi%2Fv1%2Fendpoints%2Fexternal_status%2Fhealth%2Fbadge.shields&style=for-the-badge&logo=statuspage&logoColor=white&label=Status%20Page)](https://status.vember31.xyz/endpoints/external_status)&nbsp;&nbsp;
[![Plex](https://img.shields.io/endpoint?url=https%3A%2F%2Fstatus.vember31.xyz%2Fapi%2Fv1%2Fendpoints%2Finternal_plex%2Fhealth%2Fbadge.shields&style=for-the-badge&logo=plex&logoColor=white&label=Plex)](https://status.vember31.xyz/endpoints/internal_plex)


</div>

## 📖 Overview

This is a mono repository for my home infrastructure and Kubernetes cluster. This follows Infrastructure as Code (IaC) and GitOps practices using [Kubernetes](https://kubernetes.io/), [Flux](https://github.com/fluxcd/flux2) and [Renovate](https://github.com/renovatebot/renovate).

## ⛵ Kubernetes

There is a template over at [onedr0p/flux-cluster-template](https://github.com/onedr0p/flux-cluster-template) if you want to follow along with some of the practices in use here. This repository was not created via this template, but was heavily inspired by its structure.

### Installation

This cluster is [k3s](https://k3s.io/) provisioned atop Ubuntu Server VMs, which are hosted in Proxmox. This is a semi-hyper-converged cluster, where workloads and block storage share the same available resources on nodes.  Two of the nodes also run OpenMediaVault, utilizing XFS & MergerFS as file systems, and serve NFS, SMB, S3 (via [MinIO](https://min.io)) and provide bulk file storage and Longhorn backups. These bulk storage drives are backed up via SnapRAID on a weekly schedule.

### Core Components

- [cert-manager](https://cert-manager.io/docs/): manages SSL X509 certificates for all http-based services
- [cilium](https://github.com/cilium/cilium): eBPF-based networking, observability, and security for Kubernetes
- [cloudnative-pg](https://cloudnative-pg.io): high-availability PostgreSQL database built for Kubernetes
- [external-dns](https://github.com/kubernetes-sigs/external-dns): automatically syncs DNS records from cluster ingresses to a DNS provider (Cloudflare)
- [external-secrets](https://github.com/external-secrets/external-secrets/): managed Kubernetes secrets using Gitlab CI/CD variables
- [kured](https://github.com/kubereboot/kured): Kubernetes daemonset that performs safe automatic node reboots when the need to do so is indicated by the package management system of the underlying OS
- [longhorn](https://github.com/longhorn/longhorn): distributed block storage for Kubernetes volume persistence
- [system-upgrade-controller](https://github.com/rancher/system-upgrade-controller): automated, rolling k3s version upgrades
- [traefik](https://github.com/traefik/traefik): ingress controller for Kubernetes, acting as a modern HTTP reverse proxy and load balancer
- [VictoriaLogs](https://github.com/VictoriaMetrics/VictoriaMetrics/tree/master/app/victoria-logs): log management and exploration engine optimized for high performance and low resource usage
- [VictoriaMetrics](https://github.com/VictoriaMetrics/VictoriaMetrics): fast, scalable, and cost-effective time series database and monitoring solution

### GitOps

[Flux](https://github.com/fluxcd/flux2) watches the cluster defined in the [kubernetes](./kubernetes/) folder (see Directories below) and makes the changes to the cluster based on the state of this Git repository.

Flux works by recursively searching the `kubernetes/apps` folder until it finds the most top-level `kustomization.yaml` per directory, and then applies all resources listed in it. That aforementioned `kustomization.yaml` will generally have a namespace resource and one or many Flux kustomizations (`ks.yaml`). Under the control of those Flux kustomizations there will be a `HelmRelease` or other resources related to the application which will be applied.

[Renovate](https://github.com/renovatebot/renovate) watches the **entire** repository looking for dependency updates. When updates are found, PRs are automatically created. Flux applies the changes to the cluster once PRs are merged.

### Directories

This Git repository contains the following directories under [Kubernetes](./kubernetes/).

```sh
📁 kubernetes
├── 📁 apps           # applications
├── 📁 bootstrap      # bootstrap procedures
├── 📁 flux           # core flux configuration
└── 📁 templates      # reusable components
```

### Flux Workflow

This is a high-level look at how Flux deploys applications with dependencies. Pushes to [GitHub](https://github.com/vember31/home-ops) fire the `flux-webhook` Receiver, which asks Flux to reconcile the `flux-system` GitRepository and the `cluster-apps` Kustomization right away, instead of waiting for the next interval. The Flux Operator's `FluxInstance` generates the `flux-system` GitRepository and Kustomization, and the latter reconciles `kubernetes/flux` to create `cluster-apps` — the Kustomization that discovers every app under `kubernetes/apps` — along with `flux-repositories` and `flux-vars`, which manage the Helm/OCI sources and cluster-wide variables.

Below there are a few example apps: `cloudnative-pg`, `cloudnative-pg-cluster` and the `pocket-id` stack. `cloudnative-pg` (the Postgres operator) is the first app that needs to be running and healthy before `cloudnative-pg-cluster`, which creates the `postgres-18` cluster. Similarly, `pocket-id` waits for `pocket-id-operator`, then `pocket-id-users` waits for `pocket-id`, and `pocket-id-groups` waits for `pocket-id-users`. An app like `outline` is only deployed once both the Postgres cluster and `pocket-id-groups` are healthy.

```mermaid
graph TD;
  id1([GitHub: vember31/home-ops]) -->|Push event| id2[Receiver: flux-webhook];
  id2 -->|Requests reconcile| id3[GitRepository: flux-system];
  id2 -->|Requests reconcile| id4>Kustomization: cluster-apps];
  id5(FluxInstance: flux) -->|Generates| id3;
  id5 -->|Generates| id6>Kustomization: flux-system];
  id3 -->|Artifact| id6;
  id6 -->|Creates| id4;
  id4 -->|Creates| id7>Kustomization: cloudnative-pg];
  id4 -->|Creates| id9>Kustomization: cloudnative-pg-cluster];
  id4 -->|Creates| id11>Kustomization: pocket-id-operator];
  id4 -->|Creates| id13>Kustomization: pocket-id];
  id4 -->|Creates| id15>Kustomization: pocket-id-users];
  id4 -->|Creates| id17>Kustomization: pocket-id-groups];
  id4 -->|Creates| id19>Kustomization: outline];
  id7 -->|Creates| id8[HelmRelease: cloudnative-pg];
  id9 -->|Depends on| id7;
  id9 -->|Creates| id10([Cluster: postgres-18]);
  id11 -->|Creates| id12[HelmRelease: pocket-id-operator];
  id13 -->|Depends on| id11;
  id13 -->|Creates| id14([PocketIDInstance: pocket-id]);
  id15 -->|Depends on| id13;
  id15 -->|Creates| id16([PocketIDUser resources]);
  id17 -->|Depends on| id15;
  id17 -->|Creates| id18([PocketIDUserGroup resources]);
  id19 -->|Depends on| id9;
  id19 -->|Depends on| id17;
  id19 -->|Creates| id20[HelmRelease: outline];
```

## 🌐 DNS

A UDM Pro SE is the center of the network. DHCP leases point to [Blocky](https://github.com/0xERR0R/blocky) as the primary DNS and [AdGuard Home](https://github.com/AdguardTeam/AdGuardHome) as secondary. Blocky is hosted within the Kubernetes cluster as a daemonset for high availability across 4 nodes (5 VMs), and AdGuard Home is hosted in an LXC container on one of the nodes. MetalLB announces these routes via BGP to achieve true high-availability for clients to have direct routes to each node. A spare Raspberry Pi is available for further redundancy.

Blocky / AdGuard Home resolve all local (`*.local.${SECRET_DOMAIN}`) DNS entries to Traefik (reverse proxy), which directs to the appropriate ingress. All forwarded DNS queries that leave the cluster are sent via DoT to Cloudflare.


## 🔧 Hardware


| Device                   | Count | CPU                       | OS Disk Size | Data Disk Size                 | Ram  | Operating System         | Purpose                 |
|--------------------------|-------|---------------------------|--------------|--------------------------------|------|--------------------------|-------------------------|
| HP Workstation Z620      | 1     | 2x Xeon E5-2670 (16C/32T) | 1TB SSD      | -                              | 96GB | Proxmox VE 9 (Debian 13) | Kubernetes Server       |
| Lenovo ThinkServer TS140 | 1     | Core i3-4170 (2C/4T)      | 250GB SSD    | 4TB HDD                        | 32GB | Proxmox VE 9 (Debian 13) | Kubernetes Server + OMV |
| Dell OptiPlex 9020       | 1     | Core i7-4790 (4C/8T)      | 512GB SSD    | 3x8TB HDD (mergerfs, snapraid) | 32GB | Proxmox VE 9 (Debian 13) | Kubernetes Server + OMV |
| GMKtec NucBox K3 Pro     | 1     | Core i7-12650H (10C/16T)  | 1TB NVMe     | -                              | 24GB | Proxmox VE 9 (Debian 13) | Kubernetes Server (GPU) |
| Dell OptiPlex 5090       | 3     | Core i5-10600T (6C/12T)   | 256GB NVMe   | -                              | 16GB | Proxmox VE 9 (Debian 13) | Kubernetes Server       |
| Unifi UDM Pro SE         | 1     | -                         | -            | -                              | -    | -                        | 2.5Gb PoE Router        |
| Unifi U6 AP Pro          | 4     | -                         | -            | -                              | -    | -                        | Access Points           |
| Unifi Switch 24 Pro      | 1     | -                         | -            | -                              | -    | -                        | 1Gb PoE Switch          |
| Unifi NVR                | 1     | -                         | -            | 8TB HDD                        | -    | -                        | NVR                     |
| Unifi G4 Bullet          | 5     | -                         | -            | -                              | -    | -                        | Security Camera         |
| Unifi G4 Instant         | 1     | -                         | -            | -                              | -    | -                        | Security Camera         |
| Unifi G4 Doorbell Pro    | 1     | -                         | -            | -                              | -    | -                        | Doorbell Camera         |
| Unifi SuperLink Gateway  | 1     | -                         | -            | -                              | -    | -                        | LoRa Sensor Gateway     |
| Unifi Smoke Alarm        | 4     | -                         | -            | -                              | -    | -                        | Smoke Detection         |

### Home Automation

| Device                               | Count | Protocol          | Purpose                                        |
|--------------------------------------|-------|-------------------|------------------------------------------------|
| Home Assistant Connect ZBT-2         | 1     | Zigbee / Thread   | Zigbee/Thread Coordinator (ZHA)                |
| Home Assistant Connect ZWA-2         | 1     | Z-Wave            | Z-Wave Coordinator (Z-Wave JS)                 |
| Konnected Alarm Panel Pro            | 1     | ESPHome           | Wired Alarm Panel                              |
| Hue Bridge                           | 1     | Zigbee            | Hue Lighting Bridge                            |
| Ecobee4 Smart Thermostat             | 1     | Wi-Fi             | Main Floor Thermostat                          |
| Ecobee Room Sensor                   | 1     | Proprietary RF    | Bedroom Temp/Occupancy Sensor                  |
| Google Nest Thermostat               | 1     | Wi-Fi             | Upstairs Thermostat                            |
| Yale Assure 2 Lock                   | 1     | Z-Wave            | Front Door Lock                                |
| Zooz ZEN04 Smart Plug                | 1     | Z-Wave            | Front Door Plug                                |
| Zooz ZSE18 Motion Sensor             | 1     | Z-Wave            | Garage Motion Sensor                           |
| Third Reality Temp & Humidity Sensor | 1     | Zigbee            | Family Room Sensor                             |
| Third Reality Smart Plugs            | 2     | Zigbee            | Humidifier / Water Heater Pump                 |
| Third Reality Door Sensors           | 3     | Zigbee            | Garage / Patio Door Sensors                    |
| SONOFF S31 Smart Plugs               | 4     | Wi-Fi             | Outdoor Lighting / Water Heater Pump / Garland |
| SONOFF ZBM5 Wall Switch              | 1     | Zigbee            | Garage Switch                                  |
| TP-Link KS230 / HS220 Switches       | 2     | Wi-Fi             | Front Down Lights                              |
| Govee H60A1 Lights                   | 2     | Wi-Fi / MQTT      | Pantry / Closet Lights                         |
| Eufy Smart Locks                     | 2     | Wi-Fi / Bluetooth | Basement & Garage Doors                        |
| Eufy Key Ring Tracker                | 1     | Bluetooth         | Key Tracker                                    |
| Roborock Q7 Max                      | 1     | Wi-Fi             | Robot Vacuum + Dock                            |
| iRobot Roomba                        | 1     | Wi-Fi             | Robot Vacuum                                   |



## 🤝 Gratitude and Thanks

Thanks to all the people who donate their time to the [Home Operations](https://discord.gg/home-operations) Discord community. Be sure to check out [kubesearch.dev](https://kubesearch.dev/) for ideas on how to deploy applications or get ideas on what you may deploy.
