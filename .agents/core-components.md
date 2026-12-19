# Kubernetes Core Components (kube/deploy/core)

| Component | Role |
|-----------|------|
| `_networking/cilium` | CNI, kube-proxy replacement, NetworkPolicy (CiliumNetworkPolicy + CiliumClusterwideNetworkPolicy), LoadBalancer (BGP + LB-IPAM), Hubble observability, L7 proxy for DNS/FQDN policies |
| `_networking/multus` | Secondary network attachments for pods/VMs needing direct L2/VLAN access (e.g. Home Assistant to IoT VLAN) |
| `_networking/bird` | BIRD daemon for advertising Cilium LB IP routes to older L3 switches that don't speak BGP (FortiGate already peers with Cilium directly) |
| `storage/rook-ceph` | HA Ceph cluster (CephFS + RBD + RGW S3), the primary distributed storage |
| `storage/democratic-csi` | Local hostpath, local XFS, and NAS ZFS (dataset + zvol) CSI drivers |
| `storage/volsync` | Backup/restore of PVCs via Restic to Cloudflare R2 and Ceph RGW |
| `storage/snapscheduler` | Scheduled CephFS/RBD volume snapshots |
| `storage/fstrim` | Periodic fstrim on Ceph OSDs |
| `storage/_external-snapshotter` + `_csi-addons` | VolumeSnapshot CRDs and Ceph CSI add-ons |
| `dns/internal/k8s-gateway` | In-cluster DNS resolution for services; FortiGate's DNS server forwards cluster-domain queries here for all home network clients including VPN users |
| `dns/external-dns` | Syncs DNS records to Cloudflare |
| `tls/cert-manager` + `trust-manager` | TLS certificate issuance and CA trust distribution |
| `ingress/envoy-gateway` | Gateway API controller (internal + external Gateways), ClientTrafficPolicy (TLS hardening, security headers), BackendTrafficPolicy, SecurityPolicy (forward-auth to Authentik, IP allowlists) |
| `ingress/cloudflare` | Cloudflare Tunnel for public exposure |
| `ingress/secrets-sync` | Syncs TLS secrets across namespaces for ingress |
| `ingress/stunner` | TURN/STUN for WebRTC |
| `monitoring/victoria` | VictoriaMetrics engine (VMSingle + VMAgent + VMAlert + VictoriaLogs) — the actual metrics/log engine, see [monitoring.md](monitoring.md) |
| `monitoring/kps` | kube-prometheus-stack shell (operator CRDs, default rules/alerts, kube-state-metrics; Prometheus runs 0 replicas) — see [monitoring.md](monitoring.md) |
| `monitoring/grafana` | Dashboards |
| `monitoring/alertmanager` + `karma` | Alert routing and aggregation UI |
| `monitoring/fluentbit` + `vector` | Log collection and processing pipeline |
| `monitoring/node-exporter`, `smartctl-exporter`, `intel-gpu-exporter` | Hardware metrics |
| `monitoring/keda` | Event-driven autoscaling |
| `monitoring/metrics-server` | HPA metrics |
| `db/pg` | CloudNativePG (CNPG) operator + barman-cloud plugin — shared HA Postgres clusters (`pg-default`, `pg-home`) and per-app dedicated clusters, backups to RGW S3; see [cnpg.md](cnpg.md) |
| `db/redis` | Redis operator |
| `db/litestream` | Litestream for SQLite WAL replication |
| `db/mosquitto` | MQTT broker |
| `secrets/external-secrets` | Pulls secrets from 1Password via `ClusterSecretStore` named `1p` |
| `hardware/node-feature-discovery` | Labels nodes with hardware capabilities (GPU model, baremetal, etc.) |
| `hardware/intel-device-plugins` | Intel GPU / QAT device plugins |
| `hardware/nvidia` | NVIDIA GPU support (for LLM workloads) |
| `tuppr` | Automated, health-gated Talos Linux (and optional Kubernetes) node upgrades via TalosUpgrade/KubernetesUpgrade CRs, replacing the manual `task talos:upgrade` flow |
| `reloader` | Restarts workloads on Secret/ConfigMap changes; runs with `autoReloadAll: true` (app namespaces not ignored), so apps get secret-rotation restarts by default — no per-app annotations (see [app-deployment.md](app-deployment.md), "Secret rotation and Reloader") |
| `spegel` | P2P container registry cache |
| `flux-system` | Flux healthchecks and alerting templates |

## Hardware and node-level workloads

- Inspect actual node OS, labels, taints, topology, resources and existing driver/runtime ownership before making hardware changes. Do not assume all nodes run Talos. Keep required node-local services (networking, CSI, device discovery, drivers and monitoring) able to run on intended tainted nodes; avoid blanket tolerations for unrelated workloads.
- Prefer supported vendor device plugins or DRA and existing device allocation mechanisms to custom host-device mappings. Verify exact device attributes, claim scope and sharing semantics, host-to-container device mapping, and compatibility with non-root execution. GPU counts, time-slice resources and CUDA ordinals do not uniquely identify a physical GPU.
- Select the intended GPU or device class using supported scheduling/allocation constraints where available. Verify actual allocation rather than treating a startup script as a scheduler. Do not change node-wide time-slicing, drivers, runtime settings or allocation strategies for a single workload without explicit scope and impact review.
- Check resource requests and limits, device sharing, system RAM versus VRAM, node-local storage and concurrent workloads together. Keep host-facing privileged operations isolated from application workloads.
