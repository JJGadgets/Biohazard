# ADR-0012: Host the VictoriaMetrics and VictoriaLogs MCP Servers in the monitoring Namespace and Register Them via MCPServerEntry

## Status

Accepted

## Date

2026-12-25

## Deciders

Repo owner (JJGadgets / jj) directed this feature via the task objective: "deploy victoriametrics and victorialogs mcp servers next to the existing victoriametrics and victorialogs in the same namespaces, and add MCPServerEntry resources in the mcp namespace to reference the 2 MCP servers (to separate RBAC & netpol concerns). victoriametrics should reference vmsingle-victoria." This record accompanies the implementation (commits `70fa470da` and `ec7f71a12` on branch `dsh-9c96cb02-7d7d`); the decision was made by the owner and documented here for traceability.

## Context

The biohazard cluster exposes MCP tools to AI assistants through ToolHive operator 0.63.0 (`kube/deploy/apps/toolhive/app/chart.yaml`, OCI tag 0.63.0). Its VirtualMCPServer `mcp` (namespace `mcp`, `kube/deploy/apps/toolhive/mcp/mcp.yaml`) aggregates MCPGroup `mcp` with prefix conflict resolution (`prefixFormat: "{workload}_" `), accepts anonymous incoming auth, and is exposed on the envoy-internal gateway by HTTPRoute `mcp`. The Flux Kustomization `toolhive-mcp` (`kube/deploy/apps/toolhive/ks.yaml`) reconciles `./kube/deploy/apps/toolhive/mcp`; that directory intentionally has no `kustomization.yaml` (kustomize-controller auto-generates one from every YAML file), so adding catalog entries is additive: new files only, no wiring changes (ADR-0002). The operator's RBAC is namespace-scoped: `rbac.scope: namespace, allowedNamespaces: [mcp]` (`kube/deploy/apps/toolhive/app/hr.yaml`) — the operator can only manage resources in the `mcp` namespace.

The monitoring stack (namespace `monitoring`, `.agents/monitoring.md`) runs the VictoriaMetrics engine: VMAgent scrapes, VMSingle stores, VMAlert evaluates. The long-term store is VMSingle `victoria` (`kube/deploy/core/monitoring/victoria/cluster/vmsingle.yaml`), whose operator-managed Service is `vmsingle-victoria.monitoring.svc.cluster.local:8429` (the endpoint vmagent remoteWrites to and Grafana's `VictoriaMetrics` datasource queries). Logs go to VictoriaLogs single-node (`kube/deploy/core/monitoring/victoria/logs/hr.yaml`, chart `victoria-logs-single`), whose Service is `victoria-logs-victoria-logs-single-server.monitoring.svc.cluster.local:9428` (the ingest endpoint fluent-bit writes to). Both stores are unauthenticated in-cluster HTTP. The victoria stack's Flux Kustomizations (`victoria/ks.yaml`) render plain YAML directories (`app/`, `cluster/`, `logs/`) that have no `kustomization.yaml` — the same auto-generation mechanism the mcp directory uses.

Upstream facts for the two official MCP servers (verified 2026-12-25 against the GitHub repos, release API, GHCR registry API, and chart sources; see Links):

1. **Upstream projects and releases.** `VictoriaMetrics/mcp-victoriametrics` (latest v1.23.0, released 2026-12-18) and `VictoriaMetrics/mcp-victorialogs` (latest v1.12.0, released 2026-12-18). Both are Go implementations of read-only MCP surfaces over the VictoriaMetrics/VictoriaLogs HTTP APIs, with an embedded docs vector database.
2. **Runtime images.** `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0` and `ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0`. Both Dockerfiles use an `alpine:latest` runtime stage with ca-certificates and NO `USER` directive — containers default to root (uid 0) unless the deployment overrides it. Multi-arch (amd64/arm64/armv6/i386); the pinned digests below are the multi-arch OCI index digests re-verified via the GHCR API: `sha256:b3a829204e7e3e900b8c10adff8d956598ecced54d13ceb5a109638c046348cc` (metrics) and `sha256:ff1850217a3ce09f27a07497f1aea54306959f151c6020139368ec340d448fd8` (logs).
3. **Configuration and modes.** Env-driven: `VM_INSTANCE_ENTRYPOINT` + `VM_INSTANCE_TYPE` (`single`| `cluster`) for metrics, `VL_INSTANCE_ENTRYPOINT` for logs; `MCP_SERVER_MODE` (`stdio`| `sse`| `http`, default `stdio`), `MCP_LISTEN_ADDR`, optional `MCP_AUTH_TOKEN` bearer auth for sse/http modes. In `http` mode the server exposes `/mcp` (Streamable HTTP), `/metrics`, `/health/liveness`, `/health/readiness`, and a setup UI at `/`. The http-mode DNS-rebinding guard rejects only loopback requests whose Host is not localhost; it is irrelevant for cluster-internal Service-FQDN traffic, so neither it nor `MCP_STATELESS` needs disabling.
4. **Filesystem writes at startup.** The embedded docs index is unpacked under `os.TempDir()` at startup (`cmd/mcp-victoriametrics/resources/docs_index.go`: hash-prefixed directory under the temp dir, `os.MkdirAll` + `os.Create`; the prebuilt index variant opens read-only via bleve). A read-only root filesystem therefore requires a writable `/tmp`. The upstream FAQ names the embedded vector database as the main resource consumer.
5. **Official Helm charts.** `victoria-metrics-mcp` 0.5.0 and `victoria-logs-mcp` 0.3.0 in `oci://ghcr.io/victoriametrics/helm-charts` — the same OCI registry the repo's `victoria` HelmRepository (`kube/repos/flux/helm/victoria.yaml`, flux-system) already points at. The published charts lag the newest images by one version: 0.5.0 bundles appVersion v1.22.0, 0.3.0 bundles v1.11.0 (the charts' Chart.yaml on master is bumped ahead of publication). Chart values cover image pinning (`image.tag`), instance entrypoints (`vm.*`, `vl.*`), `podLabels`, `podSecurityContext`, `securityContext`, `volumes`/`volumeMounts`, `serviceAccount.automount`, resources, and default-off `ingress`/`route`/`networkPolicy`/`scrape` blocks. Rendered with release name equal to chart name, resources carry the clean names `victoria-metrics-mcp` / `victoria-logs-mcp` (verified by `helm template` against the pulled OCI artifacts).

The netpol model (`kube/deploy/apps/toolhive/mcp/netpol.yaml`): the `mcp` CNP allows VirtualMCPServer pods to egress to ANY pod labeled `ingress.internal/toolhive: allow` in any namespace (no port restriction), and the clusterwide CCNP `toolhive-vmcp-mcp-ingress-in-cluster` lets pods carrying that label accept ingress from the vMCP pods. This is the repo's established destination-opt-in for vMCP-reachable backends (trilium, ADR-0006; mindwtr). The `monitoring` namespace CNP (`kube/deploy/core/monitoring/kps/app/netpol.yaml`, `endpointSelector: {}`) already allows same-namespace ingress/egress and cluster-entity ingress (marked "# temporary"); the victoria-logs pods additionally carry a standard NetworkPolicy (`logs/netpol.yaml`) restricting ingress to fluent-bit, vector, and the router VLAN. Cilium policies are additive (union): repo precedent proves it — the VictoriaLogs nginx-internal UI path and vmagent→vmsingle remoteWrite function only under union semantics (each is permitted by the `monitoring` CNP while NOT permitted by the narrower victoria/logs policies that also select those pods).

In-repo registration precedents: trilium (`kube/deploy/apps/toolhive/mcp/trilium.yaml`) and mindwtr (`mindwtr.yaml`, ADR-0006) register app-hosted MCP servers as passive `MCPServerEntry` CRs (`remoteUrl` + `transport: streamable-http` + `allowPrivateEndpoint: true` for `*.svc.cluster.local` targets), with the backend pod carrying the single `ingress.internal/toolhive: allow` label and no ToolHive rule in its namespace netpol. The operator-managed `MCPServer` path (sagemath, caldav, ADR-0007/0010) places workloads in the `mcp` namespace and needs paired cross-namespace netpols.

## Decision Drivers

- Owner directive (quoted above): servers deployed NEXT TO the existing VictoriaMetrics/VictoriaLogs in the same namespace (`monitoring`), registered via `MCPServerEntry` resources in the `mcp` namespace, explicitly to separate RBAC & netpol concerns; the metrics server must reference `vmsingle-victoria`.
- ToolHive operator RBAC stays namespace-scoped to `mcp`; the ToolHive control-plane surface must not gain monitoring-namespace reach.
- Zero new NetworkPolicies: reuse the label-based vMCP opt-in (AGENTS.md Network Policies 2-4) and the existing `monitoring` CNP for server→store traffic.
- Supply chain: digest-pinned multi-arch images (AGENTS.md rule 4) from the official VictoriaMetrics org, charts from the official OCI repo, both versions pinned.
- Security: the upstream images run as root by default, so the deployment must impose the repo's hardened posture explicitly (non-root, read-only rootfs, dropped capabilities, seccomp, no service-account token).
- Follow repo structure: the victoria stack's plain render dirs and Flux Kustomization conventions; conformance check must stay green (AGENTS.md rule 12).
- Reversibility: removal must be a small, reviewable change.

## Scope

In scope: two new HelmReleases (`victoria-metrics-mcp`, `victoria-logs-mcp`) in one new plain render directory `kube/deploy/core/monitoring/victoria/mcp/hr.yaml`; one new Flux Kustomization `1-core-monitoring-victoria-mcp` in `kube/deploy/core/monitoring/victoria/ks.yaml`; two new `MCPServerEntry` CRs (`kube/deploy/apps/toolhive/mcp/victoriametrics.yaml`, `victorialogs.yaml`); a documentation section in `.agents/monitoring.md`.

Out of scope: any change to the VictoriaMetrics engine (operator, VMAgent/VMSingle/VMAlert CRs), VictoriaLogs, KPS, or Grafana; the `mcp` namespace netpols, MCPGroup, VirtualMCPServer, HTTPRoute, or ExternalSecrets (`toolhive-secrets` gains no keys — no auth material is involved); the ToolHive operator/chart version; ingress/HTTPRoute for the MCP servers (in-cluster only); metrics scraping for the MCP servers (the servers expose `/metrics` but no PodMonitor/VMServiceScrape is added — candidate follow-up); `MCP_AUTH_TOKEN` (see Rationale); Renovate custom managers for the new charts/images (suggested as follow-up, not implemented).

## Considered Options

1. Status quo: no MCP servers for the Victoria stack.
2. Operator-managed `MCPServer` CRs in the `mcp` namespace with paired cross-namespace netpols into `monitoring` (sagemath/caldav pattern, ADR-0007/0010).
3. `MCPServerEntry` pointing at the upstream public playground instances (`play-mcp.victoriametrics.com`, `play-vmlogs-mcp.victoriametrics.com`).
4. Hand-written Deployment/Service/SA manifests in `monitoring` (no chart).
5. MCP servers as extra controllers inside the existing victoria HelmReleases (mindwtr pattern, ADR-0006).
6. Official `victoria-metrics-mcp`/`victoria-logs-mcp` charts as HelmReleases in a new `victoria/mcp/` render directory (namespace `monitoring`), wired by a new Flux Kustomization, registered via two passive `MCPServerEntry` CRs in `mcp`. **(Chosen.)**

## Decision

We will deploy the two official upstream MCP servers as HelmReleases in the `monitoring` namespace, next to the stores they query, and register them in ToolHive as passive `MCPServerEntry` CRs in the `mcp` namespace. No NetworkPolicy, RBAC, secret, or external-exposure change is introduced anywhere.

**1. `victoria-metrics-mcp` HelmRelease (new file `kube/deploy/core/monitoring/victoria/mcp/hr.yaml`).**

- Chart `victoria-metrics-mcp` 0.5.0 from the `victoria` HelmRepository (OCI `oci://ghcr.io/victoriametrics/helm-charts`, flux-system); interval 5m like the sibling releases.
- Image `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0@sha256:b3a829204e7e3e900b8c10adff8d956598ecced54d13ceb5a109638c046348cc` — explicit `image.tag` with moving tag plus digest (repo convention, AGENTS.md rule 4), multi-arch index digest.
- `vm.type: single`, `vm.entrypoint: "http://vmsingle-victoria.monitoring.svc.cluster.local:8429"` — the owner's "reference vmsingle-victoria" requirement, the long-term store (not `vmsingle-alerts`).
- `serviceAccount.automount: false` — the server never calls the Kubernetes API.
- `podLabels: { ingress.internal/toolhive: allow }` — the single label that opts the pod into the vMCP egress CNP and ingress CCNP (trilium/mindwtr precedent).
- Security contexts: pod- and container-level `runAsNonRoot`/`runAsUser`/`runAsGroup`/`fsGroup: 65534` (alpine's `nobody` — the upstream image has no `USER` and defaults to root, Context item 2), `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, `seccompProfile: RuntimeDefault`.
- A memory-backed `/tmp` emptyDir (256Mi sizeLimit) mounted at `/tmp` — the server unpacks its embedded docs index under `os.TempDir()` at startup (Context item 4), which a read-only root filesystem would otherwise block.
- Resources: requests 50m/256Mi, limits 2/1Gi — the embedded docs vector database is the main consumer (upstream FAQ, Context item 4); headroom for index unpacking under the memory-backed tmpfs.
- Chart defaults kept: `mcp.mode: http` (Streamable HTTP on `MCP_LISTEN_ADDR=0.0.0.0:8080`), Service port 8080, chart probes on `/health/liveness` and `/health/readiness`; `ingress`/`route`/`networkPolicy`/`scrape` stay disabled.

**2. `victoria-logs-mcp` HelmRelease (same file).** Chart `victoria-logs-mcp` 0.3.0; image `ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0@sha256:ff1850217a3ce09f27a07497f1aea54306959f151c6020139368ec340d448fd8`; `vl.entrypoint: "http://victoria-logs-victoria-logs-single-server.monitoring.svc.cluster.local:9428"`; identical hardening, label, tmp volume, and resources as item 1.

**3. Flux wiring (edit `kube/deploy/core/monitoring/victoria/ks.yaml`).** New Kustomization `1-core-monitoring-victoria-mcp` (namespace flux-system, labels `app.kubernetes.io/name: victoria` + `app.kubernetes.io/instance: mcp`, commonMetadata, `targetNamespace: monitoring`, path `./kube/deploy/core/monitoring/victoria/mcp`). `dependsOn`: `1-core-monitoring-victoria-cluster` (provides the `vmsingle-victoria` Service) and `1-core-monitoring-victoria-logs` (provides the VictoriaLogs Service) — transitively covering the operator Kustomization, so no explicit app dependency. The render directory is a plain YAML directory with no `kustomization.yaml`, matching the sibling `app/`/`cluster/`/`logs/` directories (kustomize-controller auto-generates one). The cluster-wide global patches (sourceRef, interval, wait, prune, postBuild substitution, driftDetection warn) apply via the existing label selectors; no vars.yaml provider is needed because the Kustomization lives in flux-system (AGENTS.md rule 12 — conformance check passes).

**4. `MCPServerEntry` registration (new files `kube/deploy/apps/toolhive/mcp/victoriametrics.yaml`, `victorialogs.yaml`).** Two passive entries, namespace `mcp`, `groupRef.name: mcp`, `transport: streamable-http`, `allowPrivateEndpoint: true` (required for `*.svc.cluster.local` targets, trilium/mindwtr precedent):

- `victoriametrics` → `remoteUrl: http://victoria-metrics-mcp.monitoring.svc.cluster.local:8080/mcp`
- `victorialogs` → `remoteUrl: http://victoria-logs-mcp.monitoring.svc.cluster.local:8080/mcp`

No `headerForward`: neither the servers nor the stores carry auth, so no bearer injection exists to forward. The entry names become the VirtualMCPServer tool prefix (`{workload}_`), exposing the tools as `victoriametrics_*` and `victorialogs_*`. The `toolhive-mcp` Kustomization picks the files up with zero wiring changes (auto-generated directory kustomization, ADR-0002).

**5. Netpol approach: zero new NetworkPolicies.** The server pods' `ingress.internal/toolhive: allow` label satisfies both ends of the vMCP path: the `mcp` CNP allows vMCP egress to the label in any namespace, and the clusterwide `toolhive-vmcp-mcp-ingress-in-cluster` CCNP admits vMCP ingress to the label. Server→store traffic (`vmsingle-victoria:8429`, `victoria-logs-...-server:9428`) is same-namespace and already covered by the `monitoring` CNP's same-namespace rules; DNS is covered both ways (vMCP pods carry `dns.home.arpa/l7: "true"` for L7-DNS egress; server pods reach kube-dns through the `monitoring` CNP's kube-system egress rule). Cilium's additive semantics make the narrower victoria/logs policies non-blocking for these flows (Context). Adding a destination-side pair (caldav-style, ADR-0007/0010) would duplicate allowances the existing policies already grant and violate the netpol-simplicity rules (AGENTS.md Network Policies 2-4).

**6. Version pinning policy.** The published charts lag the newest images (0.5.0 bundles appVersion v1.22.0, 0.3.0 bundles v1.11.0 — Context item 5). The explicit `image.tag` (moving tag + digest) overrides the chart appVersion, so the deployment runs the latest upstream releases (v1.23.0/v1.12.0, both 2026-12-18) regardless of the chart's default; chart config is env-driven and compatible across the one-version gap (verified by rendering and by the upstream README config tables). When upstream publishes charts bundling the newer appVersions, bump the chart version and keep the digest pin (Follow-Ups).

**7. No auth token, no external exposure.** `MCP_AUTH_TOKEN` is deliberately not set: vmsingle and VictoriaLogs are unauthenticated in-cluster HTTP, AGENTS.md Network Policies rule 5 waives intra-cluster TLS/auth for pod-to-pod traffic, and the MCP tool surface is read-only — it exposes no more than direct store API access, which the current (temporary, cluster-entity) `monitoring` CNP ingress posture already permits cluster-wide. The servers are ClusterIP-only: no ingress, no HTTPRoute, no external path. If the owner later tightens the `monitoring` CNP, MCP access tightens with it (same policies select the pods).

## Rationale

- The owner's directive names the exact target architecture: servers next to the stores in `monitoring`, entries in `mcp`, separation of RBAC & netpol concerns. The chosen option implements exactly that. The separation is structural, not cosmetic: the ToolHive operator (RBAC scope `mcp`) never touches the monitoring namespace, and the data-plane path (servers → stores) never leaves `monitoring`; the `mcp` namespace holds only passive catalog entries.
- The operator-managed `MCPServer` alternative would place the workloads in `mcp` — contradicting the directive — and would need a paired cross-namespace netpol set (source egress in `mcp` + destination-side ingress in `monitoring`, the caldav/sit-ics-go pattern) to reach the stores, adding policy machinery the label opt-in already covers. It would also split store-access controls across two namespaces, the exact coupling the directive separates.
- The official charts are the native deployment path (AGENTS.md rule 13: prefer native application features): probes, image helper, security-context plumbing, and the instance-entrypoint env wiring ship upstream; hand-written manifests would re-implement them and add drift surface.
- Hosting the servers inside the existing victoria HelmReleases (mindwtr pattern) has no natural host: vmsingle is operator-managed (a VMSingle CR, not a HelmRelease), and `victoria-logs-single` is a third-party single-node chart whose values schema does not accommodate an unrelated MCP workload. A dedicated `victoria/mcp/` render directory keeps the stack's `app/`/`cluster/`/`logs/` structure clean and puts both MCP servers under one Kustomization with one dependency edge.
- The public-playground entries would not work: the public instances are wired to the public playground data and cannot be pointed at in-cluster stores; they would also add internet egress and expose query patterns to a third party.
- Hardening is imposed explicitly because the upstream images default to root (Context item 2): uid/gid/fsGroup 65534, read-only rootfs, dropped capabilities, seccomp, no privilege escalation, no service-account token. The memory `/tmp` is the minimum writable surface the servers need (docs-index unpacking, Context item 4), size-limited and counted against the memory limit rather than node disk.
- The single `ingress.internal/toolhive: allow` label is the repo's established vMCP opt-in (trilium; ADR-0006). `egress.internal/toolhive` would invert the direction (restricting the pod's egress to vMCP:4483 only — wrong for a backend), and no apiserver label is needed (`automountServiceAccountToken: false`).
- Reversible: two HelmReleases in one new file, one Kustomization block, two entry files, one docs section; `git revert` of the three commits restores the prior state with no residue (no secrets, no RBAC, no policies were added).

## Consequences

Positive:

- Metrics and logs tools become available to every AI assistant consuming VirtualMCPServer `mcp` as `victoriametrics_*` and `victorialogs_*` tools, via the existing prefix aggregation. No new namespace, no wiring changes to existing Kustomizations, no RBAC change.
- RBAC/netpol separation holds structurally: the ToolHive control plane stays `mcp`-scoped; the data plane (servers → `vmsingle-victoria` / VictoriaLogs) stays inside `monitoring`; zero new NetworkPolicies anywhere.
- Supply chain: digest-pinned multi-arch images and version-pinned charts from the official VictoriaMetrics org, through the existing `victoria` OCI HelmRepository.
- Hardened posture exceeds the upstream default (root → uid 65534, read-only rootfs, dropped caps, seccomp, no SA token); the servers are ClusterIP-only with chart health probes.
- The metrics server reads the long-term store (`vmsingle-victoria`) as directed, and both servers degrade gracefully if a store is briefly unavailable (the MCP server starts regardless; tool calls fail until the store answers).

Negative or accepted risks:

- **Chart appVersion lag.** Published charts bundle v1.22.0/v1.11.0 while the pinned images are v1.23.0/v1.12.0. The env-driven config is compatible across the gap (verified by rendering and README config tables), but the mismatch is real until upstream publishes bumped charts; the digest pin keeps the running image deterministic regardless (Follow-Ups: bump chart versions when published).
- **No `MCP_AUTH_TOKEN`.** Any pod that can reach the server pods on TCP 8080 can use the tools without a token. Accepted because the stores themselves are unauthenticated and the current `monitoring` CNP already permits cluster-entity ingress to every monitoring pod (marked "# temporary" in `kps/app/netpol.yaml`) — the servers expose strictly less than direct store API access. This risk is inherited from the pre-existing posture, not introduced here; tightening the `monitoring` CNP (or adding `MCP_AUTH_TOKEN` + entry-side `headerForward`, the trilium pattern) is a future change to both the stores' and the MCP servers' posture together.
- **Memory-backed `/tmp` accounting.** The docs-index unpacking (up to the 256Mi sizeLimit) counts against the 1Gi memory limit during startup; a pathological index would fail writes (tool errors), not the node. The upstream FAQ's escape hatch (`MCP_DISABLED_TOOLS` including `documentation`) removes the docs index entirely if resources ever need cutting.
- **Ordering gate.** `1-core-monitoring-victoria-mcp` waits for `1-core-monitoring-victoria-cluster` and `1-core-monitoring-victoria-logs` to be Ready; backend maintenance or a stuck PVC delays the MCP deployment. Intended: the servers are useless without their stores, and Flux retry converges.
- **Renovate coverage gap.** No custom manager tracks the two chart versions or image tags/digests yet (same gap as ADR-0007 noted for caldav-mcp); bumps are manual until a manager is added (Follow-Ups).

Neutral or operational:

- Resource cost: two additional pods in `monitoring` (requests 50m/256Mi each), idle-light; the embedded docs index is the standing memory consumer.
- The servers expose `/metrics` on port 8080 but nothing scrapes them yet (chart `scrape` disabled, no PodMonitor) — a candidate follow-up per `.agents/monitoring.md` (standard `monitoring.coreos.com` objects preferred; the converter turns them into VM CRs).
- Tool names are stable (`victoriametrics_*`, `victorialogs_*`); MCP clients need no changes.
- Documentation: `.agents/monitoring.md` gained an "MCP servers for VictoriaMetrics and VictoriaLogs" section describing placement, labeling, and the RBAC/netpol separation.
- The `/tmp` unpacking happens on every pod start (the index is bundled in the release, v1.11.0+); startup is slightly slower than a bare API proxy but needs no network or PVC.

## Pros and Cons of the Options

### 1. Status quo: no MCP servers for the Victoria stack

- Pros: nothing to deploy, maintain, or secure.
- Cons: AI assistants cannot query metrics or logs through the vMCP catalog; the owner explicitly wants the tools.
- Rejected: does not meet the requirement.

### 2. Operator-managed `MCPServer` CRs in `mcp` with paired cross-namespace netpols (ADR-0007/0010 pattern)

- Pros: native ToolHive abstraction; sagemath/caldav precedents exist; operator handles pod lifecycle.
- Cons: places the workloads in `mcp`, contradicting the "next to the stores in `monitoring`" directive; requires a paired netpol set (source egress in `mcp` + destination-side ingress in `monitoring`) instead of the single-label opt-in; splits store-access controls across two namespaces — the coupling the directive separates; the operator's proxy/StatefulSet topology adds machinery these streamable-HTTP servers do not need (no stdio attach, no API-server egress).
- Rejected: contradicts the directive and adds policy machinery the label opt-in already covers.

### 3. `MCPServerEntry` pointing at the upstream public playground instances

- Pros: zero deployment; the public instances exist (`play-mcp.victoriametrics.com`, `play-vmlogs-mcp.victoriametrics.com`).
- Cons: the public instances are wired to the public playground data and cannot be pointed at this cluster's `vmsingle-victoria`/VictoriaLogs; querying cluster data through a third-party instance would expose query patterns externally and require internet egress (a FQDN netpol pair).
- Rejected: cannot serve this cluster's data; adds external exposure.

### 4. Hand-written Deployment/Service/SA manifests in `monitoring`

- Pros: full control; no chart dependency.
- Cons: re-implements what the official charts ship (probes, image helper, security plumbing, entrypoint env wiring); more manifest surface and drift (AGENTS.md rule 13 prefers native features); the charts are maintained by the same upstream org as the images.
- Rejected: the official charts are the native, lower-maintenance path.

### 5. MCP servers as extra controllers inside the existing victoria HelmReleases (ADR-0006 mindwtr pattern)

- Pros: one release owns server + backend; mindwtr precedent.
- Cons: no natural host — vmsingle is operator-managed (VMSingle CR, not Helm), and `victoria-logs-single` is a third-party single-node chart whose values schema cannot carry an unrelated MCP workload without forking/patching it; would entangle MCP server upgrades with store upgrades.
- Rejected: no viable host release; a dedicated directory is cleaner.

### 6. Official charts in a new `victoria/mcp/` render directory + `MCPServerEntry` registration (chosen)

- Pros: satisfies the directive exactly (servers next to the stores in `monitoring`; entries in `mcp`; RBAC/netpol separation); zero new NetworkPolicies (single-label opt-in + existing `monitoring` CNP); upstream-maintained charts with pinned digests; hardened posture imposed explicitly over the root-default images; consistent with the stack's existing Flux structure and the trilium/mindwtr registration pattern; fully reversible.
- Cons: chart appVersion lags the pinned images by one release (mitigated by the explicit digest pin); no Renovate manager yet (manual bumps); two extra pods in `monitoring`.
- Chosen: the only option that satisfies every decision driver.

## Links

Upstream sources (verified 2026-12-25):

- mcp-victoriametrics (README config table, modes, endpoints, docs-DB FAQ): https://github.com/VictoriaMetrics/mcp-victoriametrics — releases: v1.23.0 (2026-12-18)
- mcp-victorialogs (README config table): https://github.com/VictoriaMetrics/mcp-victorialogs — releases: v1.12.0 (2026-12-18)
- Runtime Dockerfiles (alpine runtime stage, no `USER` directive): `Dockerfile` in both repos
- Docs-index temp-dir unpacking: `cmd/mcp-victoriametrics/resources/docs_index.go` (`os.TempDir()` + hash-prefixed dir, bleve open/create)
- Official charts: https://github.com/VictoriaMetrics/helm-charts/tree/master/charts/victoria-metrics-mcp and .../victoria-logs-mcp; OCI `oci://ghcr.io/victoriametrics/helm-charts` (victoria-metrics-mcp 0.5.0, victoria-logs-mcp 0.3.0; pulled artifacts render-verified)
- Image digests (multi-arch OCI index, via the GHCR registry API): `ghcr.io/victoriametrics/mcp-victoriametrics:v1.23.0@sha256:b3a829204e7e3e900b8c10adff8d956598ecced54d13ceb5a109638c046348cc`, `ghcr.io/victoriametrics/mcp-victorialogs:v1.12.0@sha256:ff1850217a3ce09f27a07497f1aea54306959f151c6020139368ec340d448fd8`

Repository references:

- New manifests: `kube/deploy/core/monitoring/victoria/mcp/hr.yaml`, `kube/deploy/apps/toolhive/mcp/victoriametrics.yaml`, `kube/deploy/apps/toolhive/mcp/victorialogs.yaml`
- Wiring: `kube/deploy/core/monitoring/victoria/ks.yaml` (`1-core-monitoring-victoria-mcp`)
- Stores: `kube/deploy/core/monitoring/victoria/cluster/vmsingle.yaml` (`vmsingle-victoria`:8429), `kube/deploy/core/monitoring/victoria/logs/hr.yaml` (`victoria-logs-victoria-logs-single-server`:9428)
- Netpol topology: `kube/deploy/apps/toolhive/mcp/netpol.yaml` (`mcp` CNP, `toolhive-vmcp-mcp-ingress-in-cluster` CCNP), `kube/deploy/core/monitoring/kps/app/netpol.yaml` (`monitoring` CNP), `kube/deploy/core/monitoring/victoria/cluster/netpol.yaml`, `kube/deploy/core/monitoring/victoria/logs/netpol.yaml`
- ToolHive: `kube/deploy/apps/toolhive/app/hr.yaml` (RBAC scope `mcp`), `kube/deploy/apps/toolhive/app/chart.yaml` (operator 0.63.0), `kube/deploy/apps/toolhive/mcp/mcp.yaml` (VirtualMCPServer, prefix aggregation), `kube/deploy/apps/toolhive/ks.yaml` (`toolhive-mcp`)
- Registration precedents: `kube/deploy/apps/toolhive/mcp/trilium.yaml`, `kube/deploy/apps/toolhive/mcp/mindwtr.yaml`
- Helm source: `kube/repos/flux/helm/victoria.yaml` (OCI `victoria` HelmRepository)
- Documentation: `.agents/monitoring.md` ("MCP servers for VictoriaMetrics and VictoriaLogs")
- Governance: `AGENTS.md` (rule 4 pinning, rule 12 conformance/vars, rule 13 scope/native features, Network Policies 1-5), `.agents/security.md`

Related ADRs:

- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) — documents the ToolHive MCP topology, the auto-generated mcp-directory kustomization, and the `MCPServerEntry` remote pattern this record reuses. Unchanged.
- [ADR-0006](0006-host-mindwtr-mcp-in-mindwtr-helmrelease.md) — established the co-located-server + `MCPServerEntry` registration pattern and the `ingress.internal/toolhive: allow` label opt-in; this record applies the same registration pattern to the Victoria stack, with the workloads hosted by dedicated HelmReleases in `monitoring` rather than inside a backend app release. Unchanged.
- [ADR-0007](0007-deploy-caldav-mcp-as-stdio-mcpserver.md) and [ADR-0010](0010-pin-caldav-mcp-user-with-cilium-sa-l7-header-rewrite.md) — the operator-managed `MCPServer` model with paired cross-namespace netpols, considered and not used here (Considered Options 2). Unchanged.

## Follow-Ups

- Runtime verification checklist after Flux reconciles (owner/lead with cluster access):
  1. HelmReleases `victoria-metrics-mcp` and `victoria-logs-mcp` report Ready in `monitoring`; pods run as uid 65534 with the read-only rootfs and `/tmp` emptyDir.
  2. Services `victoria-metrics-mcp` and `victoria-logs-mcp` exist on port 8080; `/health/readiness` returns ready.
  3. VirtualMCPServer `mcp` lists `victoriametrics_*` and `victorialogs_*` tools (prefix aggregation).
  4. One metrics tool call succeeds against `vmsingle-victoria` (e.g. a `query`) and one logs tool call succeeds against VictoriaLogs — proves the vMCP → server → store path and the netpol coverage end to end.
  5. Negative check: a pod from an unrelated namespace (without the label path) cannot reach the servers on TCP 8080.
- Bump the chart versions when upstream publishes charts bundling appVersion v1.23.0/v1.12.0, keeping the digest pins; then the chart default and the pinned image agree.
- Renovate: consider a custom manager for the two chart versions and image tags/digests (not implemented here; same gap ADR-0007 documented for caldav-mcp).
- Optional: scrape the servers' `/metrics` via standard `monitoring.coreos.com` objects (converter turns them into VM CRs, per `.agents/monitoring.md` rules) or the charts' `scrape` option — deliberately not implemented (out of scope).
- Implementation tracking lives outside this ADR (commits `70fa470da`, `ec7f71a12`, and the ADR commit on branch `dsh-9c96cb02-7d7d`).
- No follow-up ADR is expected unless the placement, auth model, or registration mechanism changes; any such change would amend or supersede this record via a new ADR.
