# SurfSense (pinned to v2.4.0)

Internal-only, Authentik forward-auth-protected SurfSense all-in-one with gVisor,
Restricted Pod Security, a single non-root replica, and a VolSync-backed `block`
PVC. See [ADR-0013](../../../../../docs/adr/0013-deploy-surfsense-all-in-one-to-ai-namespace.md).

SurfSense v2.4.0 ships as one container: a Node headless supervisor runs the API,
Huey workers, llama-server, audio.cpp, sd.cpp, and opencode, fronted by Caddy on
port 80. Data (SQLite, Huey queue, bundled bge-small embeddings, uploads, the
generated secret, and the user home) all lives under `/data` on one PVC. There is
no external database and no separate vector store. The image is linux/amd64 only
and CPU-only.

The app manifests follow `kube/templates/test/` (app-template chart `5.0.1`,
app-local `app/chart.yaml`, Flux PVC metadata and namespace-scoped network
policy). No `app/es.yaml` is deployed because SurfSense stores its generated
secret in `/data/secret` (mode 600, never regenerated) instead of a Kubernetes
Secret; the only required variable is loaded through the shared `ai/vars.yaml`
ExternalSecret. gVisor is retained for isolation rather than switching to the
template's alternative user-namespace runtime.

## Before enabling

1. In 1Password create `surfsense - ${CLUSTER_NAME}` containing
   `APP_DNS_SURFSENSE`. Create its corresponding internal DNS record pointing at
   the `envoy-internal` Gateway load-balancer IP.
2. Ensure the Authentik Envoy forward-auth outpost permits the chosen
   internal hostname. The gateway route is `surfsense` — app-template 5.0.1
   names a single route after the release name, so AUTH_ROUTE is `surfsense`,
   not `surfsense-app`.
3. Confirm the `llmkube` router is reachable at
   `http://llmkube.llmkube.svc.cluster.local/v1` (pod label
   `ai.internal/llmkube=allow` opts in; see the llmkube netpol precedent).
4. Confirm the Pod is permitted by the existing ingress cluster policies:
   `ingress.home.arpa/envoy-internal=allow`. No public Gateway or world egress
   is granted.

## Security

The application has no external/public HTTPRoute or Internet egress. Incoming
traffic is gated through Authentik forward auth at the Envoy internal Gateway.
SurfSense's built-in sign-in is disabled (`SURFSENSE_AUTH=none`, the documented
mode for proxies with their own login); with it disabled, `SURFSENSE_ALLOWED_HOSTS`
is the only DNS-rebinding defense and is set to the app hostname. Direct access
to its Service would bypass Gateway auth, so the cluster's default-deny and
Envoy-only ingress label must remain enforced. The container does not receive a
Kubernetes API token or Linux capabilities. Its agent runtime executes shell
commands, which is why gVisor isolation is required. TLS is terminated at the
Gateway; `SURFSENSE_TLS`/`SURFSENSE_DOMAIN` stay unset per upstream guidance to
leave them empty behind your own proxy.

Deliberately not set, with reasons:

- `SURFSENSE_PASSWORD` — not needed with `SURFSENSE_AUTH=none`.
- `SURFSENSE_SECRET` — auto-generated into `/data/secret` on first start and
  never regenerated; presetting it would fight that mechanism. The file is
  VolSync-backed, so it survives rebuilds and restores.
- `SURFSENSE_TLS` / `SURFSENSE_DOMAIN` — Envoy terminates TLS; upstream says
  leave these empty behind your own proxy.
- `SURFSENSE_BIND` — Caddy listens on :80 inside the Pod; the Service targets it.
- `SURFSENSE_LOCAL_DATA_DIR` / `SURFSENSE_LOCAL_CADDYFILE` /
  `SURFSENSE_LOCAL_FRONTEND_DIR` / `SURFSENSE_LOCAL_RUNTIMES_DIR` /
  `SURFSENSE_LOCAL_CORS_ORIGINS` — the image defaults are correct in-cluster.

## Bootstrap and persistence

The first start runs SQLite migrations and loads the parser pack, so it is slow;
the startup probe allows up to 10 minutes (120 failures x 5s) before giving up.
Before the very first start, the plan is to back up `/data` — VolSync's
image-update trigger (`VS_APP_CURRENT_VERSION`) covers on-upgrade backups, and
the 12-hour schedule covers steady state. The full `/data` tree (SQLite, Huey
queue, embeddings, uploads, `secret`, `access.json`, models, home) is backed up
to Cloudflare R2 via Restic.

## Runbook: post-deploy in-app setup

1. Sign in through Authentik (forward-auth), then open Settings > Network and
   allow host `llmkube.llmkube.svc.cluster.local`.
2. Settings > Connections: add an OpenAI-compatible connection with URL
   `http://llmkube.llmkube.svc.cluster.local/v1`.
3. Keep the bundled bge-small embeddings model; do not switch embedding
   providers without reindexing.
4. Enabling remote providers, plugins, or web sources later requires adding the
   `egress.home.arpa/internet` (or `internet-https`) pod label — that is a
   deliberate, separate change, not part of this deployment.

## Deviations from the scaffold

- `runtimeClassName: gvisor` instead of `hostUsers: false` — the agent runtime
  executes shell commands and the app writes to mounted volumes; deeptutor
  (same namespace, same workload class) sets the precedent.
- Disk-backed `emptyDir` for `/tmp` (1Gi) instead of the scaffold's Memory/16Mi
  tmpfs — Docling and Office document parsing write large temp files; a RAM
  tmpfs would count against the memory limit and risk OOM kills.
- `strategy: Recreate` — one replica exclusively owns the RWO PVC.
- No `app/es.yaml` — no runtime secrets exist (see Security above); the shared
  `ai/vars.yaml` provider satisfies the KS-namespace conformance rule.
- Resource requests/limits (100m/2Gi, 4/8Gi) are initial estimates for an image
  carrying torch-CPU, Docling, and bundled models; tune from the app's
  Settings > Resources.
- `terminationGracePeriodSeconds: 30` — supported by app-template 5.0.1
  (`defaultPodOptions.terminationGracePeriodSeconds` in the chart values
  schema); matches the upstream compose value for a clean supervisor shutdown.
  No app in this repo sets it today.
- `automountServiceAccountToken: false` and `enableServiceLinks: false` —
  least-privilege hardening; SurfSense needs no Kubernetes API token and no
  service environment variables. The deeptutor app in this namespace sets both.
