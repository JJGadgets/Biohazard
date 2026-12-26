# Monitoring Stack

`kube/deploy/core/monitoring/` — everything runs in the `monitoring` Namespace (created by `_deps/ns.yaml`; the Prometheus CRDs come from KPS `crds.enabled: true`, not a separate CRD manifest).

The stack is deliberately split in two layers:

- **kube-prometheus-stack (KPS) is a shell.** It supplies the Prometheus Operator CRDs, the default Kubernetes rules/alerts, scrape definitions, and kube-state-metrics. Its Prometheus server runs with **0 replicas** and never scrapes anything.
- **VictoriaMetrics is the real engine.** VMAgent scrapes, VMSingle stores, VMAlert evaluates rules and notifies Alertmanager. The VictoriaMetrics operator converts the KPS `monitoring.coreos.com` resources into its own CRs, so apps only ever declare standard Prometheus Operator objects.

## KPS shell vs VictoriaMetrics engine

- KPS does not run a Prometheus server. `kps/app/helm-values/prom.yaml` sets `prometheus.enabled: true` with `replicas: 0` — the lightweight prompp image was tried first (comment: "prompp still froze nodes :(") and was then scaled to zero. The Prometheus Operator itself still runs and reconciles the CRs; the Prometheus config (external URL `${APP_DNS_PROMETHEUS}`, Thanos-style `replicaExternalLabelName`, `alertingEndpoints` to the external Alertmanager) is kept as reference only.
- The bridge is the VictoriaMetrics operator's **Prometheus converter**, on by default (chart value `disable_prometheus_converter` defaults to `false`). It converts:

  | KPS resource (monitoring.coreos.com) | VictoriaMetrics CR |
  |---|---|
  | ServiceMonitor | VMServiceScrape |
  | PodMonitor | VMPodScrape |
  | Probe | VMProbe |
  | ScrapeConfig | VMScrapeConfig |
  | PrometheusRule | VMRule |
  | AlertmanagerConfig | VMAlertmanagerConfig |

- `victoria/app/hr.yaml` sets `operator.enable_converter_ownership: true`: each converted CR gets an ownerReference back to its source object, so deleting the KPS object deletes the VictoriaMetrics object too.
- VMAgent and VMAlert both run `selectAllByDefault: true`, and KPS sets every `*SelectorNilUsesHelmValues: false` (`prom.yaml`), so all ServiceMonitors/PodMonitors/Probes/ScrapeConfigs/PrometheusRules in the cluster are consumed regardless of Helm release labels. The KPS default Kubernetes rules and alerts (the chart ships them as PrometheusRule objects) reach vmalert through this path.

## kube-prometheus-stack (shell)

`kps/` — chart `kube-prometheus-stack` 83.4.0 (prometheus-community), `fullnameOverride: kps`, `cleanPrometheusOperatorObjectNames: true`. What KPS actually provides:

- Prometheus Operator CRDs and controller.
- kube-state-metrics (enabled; metric label allowlist for deployments/PVCs/pods; node name relabeled to `kubernetes_node`).
- Control-plane scrape configs: `kubeApiServer` and `kubeEtcd` against the three control-plane IPs (`${IP_ROUTER_VLAN_K8S_PREFIX}1/2/3`), with metricRelabelings that drop high-cardinality duration/size buckets. `kubeScheduler`, `kubeControllerManager`, and `kubeProxy` are disabled (kubeProxy: eBPF).
- `kps/external/` (Flux Kustomization `1-core-monitoring-kps-external`, dependsOn the app): custom `PrometheusRule` objects (`alerts` — OomKilled etc.; `low-battery`) and a `ScrapeConfig` for non-node node-exporter targets (e.g. the blackhawk laptop). Plain monitoring.coreos.com objects — the converter turns them into VMRule/VMScrapeConfig.
- KPS still renders its dashboard ConfigMaps via `grafana.forceDeployDashboards` (`grafana.enabled` stays false), but they are consumed by GrafanaDashboard CRs in `kps/app/dashboards/` (configMapRef); the postRenderer annotation patch was removed.

KPS's Alertmanager, node-exporter, and Grafana subcharts are all disabled (`kps/app/hr.yaml`) — those run as standalone components below. Do not re-enable them.

## VictoriaMetrics engine

`victoria/` — Flux order: operator (`victoria/app`) → PVC (VolSync template, 100Gi `block`) → `victoria/cluster` CRs; logs last (`victoria/ks.yaml`). All VM CRs use `useStrictSecurity: true`.

- **Operator**: chart `victoria-metrics-operator` 0.59.5, `createCRD: true`, config-reloader CPU capped via env.
- **VMAgent `victoria`**: 2 replicas (Deployment, topology spread), `selectAllByDefault`, scrapeInterval 60s, remoteWrite to both VMSingles, external labels `prometheus` (`vmAgentExternalLabelName`) and `cluster`, `promscrape.maxScrapeSize` raised for kubelet/cadvisor.
- **VMSingle `victoria`**: long-term store — 2-month retention, 100Gi, `dedup.minScrapeInterval: 10s`, `maxLabelsPerTimeseries: 60`, `search.minStalenessInterval: 5m`. Internal nginx Ingress (`${APP_DNS_VMSINGLE}`, source-range allowlist `${IP_JJ_V4}`).
- **VMSingle `alerts`**: short-lived (2d retention, emptyDir) store dedicated to VMAlert rule evaluation, so alerting does not compete with long-term queries.
- **VMAlert `victoria`**: 2 replicas, evaluationInterval 1m, `selectAllByDefault` (rules = converted VMRule), datasource `vmsingle-alerts`, remoteRead `vmsingle-victoria`, remoteWrite back through vmagent, notifiers `alertmanager` + `alertmanager-local-0/1/2` on port 9093.
- Netpols: label-based `victoria-egress-labelled`/`victoria-ingress-labelled` (selector `app.kubernetes.io/instance: victoria`) and `kps-prometheus-egress/ingress-labelled` (selector `prometheus: kps`) in `kps/app/netpol.yaml`.

## Alertmanager + Karma

`alertmanager/` — bjw-s `app-template` 2.6.0 running `quay.io/prometheus/alertmanager` v0.32.0. Two controllers in one HelmRelease form an Alertmanager cluster via `--cluster.peer`:

- `main`: 1-replica Deployment, Service `alertmanager`.
- `local`: 3-replica StatefulSet (2Gi `local` PVC each), Services `alertmanager-local` (all pods) and `alertmanager-local-0/1/2` (per pod).

Ingress: nginx-external, Cloudflare-proxied `${APP_DNS_ALERTMANAGER}`. Egress netpol labels: `discord`, `heartbeat`. Config from `app/config/alertmanager.yaml` + ExternalSecret. `karma/` is the alert aggregation UI proxying `alertmanager-local:9093`.

## Grafana

Grafana runs as a Grafana Operator CR, not a Helm chart. The operator: `grafana-operator/` — HelmRelease `grafana-operator`, chart `grafana-operator` 5.26.0 (HelmRepository `grafana`), ns `monitoring`, `namespaceScope: false` (cluster-scoped watch), image digest-pinned.

`grafana/app/cr.yaml` — Grafana CR `grafana` (ns `monitoring`, label `app.kubernetes.io/name: grafana`): image `docker.io/grafana/grafana:13.2.8` (digest-pinned), non-persistent (no PVC; emptyDir), Authentik OIDC preserved, `auth.basic` enabled with the login form hidden (operator API requirement), exposed via the operator-owned HTTPRoute `grafana-httproute` on the envoy-internal Gateway listener `internal` (HTTPS 443), hostname `${APP_DNS_GRAFANA}`. The nginx-internal Ingress is gone. `grafana/app/es.yaml` — unchanged ExternalSecret `grafana-secrets`. `grafana/app/sm.yaml` — ServiceMonitor (port `grafana`, `/metrics`), consumed cluster-wide like every other ServiceMonitor.

Datasources are 3 `GrafanaDatasource` CRs in `grafana/app/ds.yaml`, same endpoints as before (all use type `prometheus`; the native VictoriaMetrics datasource type is disabled — comment: "wonky and doesn't work"):

- `Prometheus` → `vmsingle-alerts:8429` (fresh data, used by most dashboards)
- `VictoriaMetrics` → `vmsingle-victoria:8429` (long-term)
- `AlertManager` → `alertmanager-local:9093`

The chart's sidecar + dashboardProviders are gone; no remote dashboard fetches at deploy time anymore. All dashboards are `GrafanaDashboard` CRs (`grafana.integreatly.org/v1beta1`) with `instanceSelector` `app.kubernetes.io/name: grafana`:

- 91 CRs in repo YAML under per-app `dashboards/` dirs (e.g. `rook-ceph/app/dashboards`, `kps/app/dashboards`, `cilium/app/dashboards`, `monitoring/grafana/app/dashboards` for dashboards without a matching app), each with a `configMapGenerator` (vendored JSON with provenance comments, annotation `kustomize.toolkit.fluxcd.io/substitute: disabled`); `kps/app/dashboards` instead references the ConfigMaps the KPS chart renders. Folders come from `spec.folder` (Ceph, Cilium, Flux, Kubernetes, Ingress-NGINX, Postgres, VictoriaMetrics, Windows, LLM; General = folder omitted).
- 2 CRs helm-rendered by the victoria-logs-single chart via `dashboards.grafanaOperator.enabled` (`victoria/logs/hr.yaml`).

## Logs: VictoriaLogs + Fluent Bit + Vector

- `victoria/logs/` — chart `victoria-logs-single`; ingest endpoint `victoria-logs-victoria-logs-single-server:9428`; PVC `victoria-logs-data`.
- `fluentbit/` — DaemonSet tailing node logs (dmesg, Kubernetes container logs) into VictoriaLogs via `/insert/jsonline` with stream fields.
- `vector/` — processing pipelines (e.g. FortiGate syslog; its VictoriaLogs sink is currently commented out; FortiGate metrics are normalized with a `prometheus_exporter` pipeline).

## MCP servers for VictoriaMetrics and VictoriaLogs

- `victoria/mcp/` — HelmReleases for the official `victoria-metrics-mcp` and `victoria-logs-mcp` charts (OCI `victoria` HelmRepository, Flux Kustomization `1-core-monitoring-victoria-mcp`). They run in the `monitoring` Namespace next to the stores they query: the metrics server reads `vmsingle-victoria:8429`, the logs server reads `victoria-logs-victoria-logs-single-server:9428`. Images are digest-pinned; pods run as `nobody` (65534) with a read-only rootfs and a memory `/tmp` emptyDir for the embedded docs index; ServiceAccount tokens are not mounted.
- The pods carry the label `ingress.internal/toolhive: allow`, which opts them into the VMCP egress CNP and ingress CCNP in `kube/deploy/apps/toolhive/mcp/netpol.yaml`. No extra netpol is needed: the `monitoring` CNP already allows intra-namespace traffic, and Cilium policies are additive.
- `kube/deploy/apps/toolhive/mcp/victoriametrics.yaml` and `victorialogs.yaml` hold the `MCPServerEntry` resources in the `mcp` Namespace, pointing at the in-cluster Service URLs (`allowPrivateEndpoint: true`). The ToolHive operator RBAC is namespace-scoped to `mcp`, so running the servers in `monitoring` and referencing them via entries keeps the ToolHive RBAC/netpol surface separate from the data-plane access to the stores.

## Exporters and other components

- `node-exporter/` — chart `prometheus-node-exporter`, hostNetwork, ServiceMonitor (30s) enabled → converted to VMServiceScrape.
- `smartctl-exporter/`, `intel-gpu-exporter/` — hardware metrics, same pattern.
- `metrics-server/` — HPA metrics.
- `keda/` — event-driven autoscaling (lives here but is not part of the metrics pipeline).
- snmp-exporter and fortigate-exporter are listed in the master kustomization but commented out.

## Rules for agents

- Add scrape targets as standard `monitoring.coreos.com` objects (ServiceMonitor/PodMonitor/Probe/ScrapeConfig) or PrometheusRule — the converter turns them into VM CRs. Do not hand-write VMServiceScrape/VMRule for apps unless you need VM-only fields.
- Do not enable the KPS Alertmanager, node-exporter, or Grafana subcharts; use the standalone components.
- Do not scale the KPS Prometheus replicas back up without resolving the node-freeze issue documented in `prom.yaml`.
- vmagent/vmalert consume everything cluster-wide (`selectAllByDefault`) and selectors are deliberately label-less (`*SelectorNilUsesHelmValues: false`); do not rely on release-label selectors.
- VictoriaMetrics UIs are internal-only; Alertmanager is the externally exposed UI (Cloudflare-proxied). Keep the label-based netpol opt-in pattern when adding exporters or new UIs.
- Add Grafana dashboards as GrafanaDashboard CRs under the owning app's `dashboards/` dir (or reference chart-rendered ConfigMaps via `configMapRef`) — never via the removed sidecar labels; dashboards need a `dashboards/` kustomization.yaml + configMapGenerator with substitute disabled, or chart-native support when available.
