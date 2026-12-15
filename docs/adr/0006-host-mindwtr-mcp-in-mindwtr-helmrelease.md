# ADR-0006: Host the mindwtr MCP Server in the mindwtr HelmRelease and Register It via MCPServerEntry

## Status

Accepted

## Date

2026-12-15

## Deciders

Repo owner (JJGadgets / jj) directed the migration via the task objective: "/manager move mindwtr MCP server from a Toolhive MCPServer to being deployed by the same mindwtr helmrelease as mindwtr cloud and using a toolhive MCPServerEntry in the mcp namespace to register in toolhive". The agent documented the decision for traceability.

## Context

The biohazard cluster exposes the mindwtr task manager through the ToolHive operator 0.63.0. Its VirtualMCPServer `mcp` (namespace `mcp`, `kube/deploy/apps/toolhive/mcp/mcp.yaml`) aggregates MCPGroup `mcp` and exposes MCP tools to AI assistants (see ADR-0002). The mindwtr application itself is deployed by the `mindwtr` HelmRelease (`kube/deploy/apps/mindwtr/app/hr.yaml`, bjw-s `app-template` chart 5.0.1, namespace `mindwtr`): a single `cloud` controller running the digest-pinned `ghcr.io/dongdongbh/mindwtr-cloud:1.4.0` image, plus its Service, HTTPRoute, and same-namespace NetworkPolicy. Commit `d2587fe88` ("fix(mindwtr): disable app due to nginx") commented out the SPA `app` controller; re-enabling it is a separate follow-up task and is untouched here.

The mindwtr MCP server is currently a ToolHive `MCPServer` CR (`kube/deploy/apps/toolhive/mcp/mindwtr.yaml`, namespace `mcp`): the operator runs a proxy pod inside the `mcp` namespace (gvisor, uid 65532, image `ghcr.io/dongdongbh/mindwtr-mcp:1.1.16`), the pod takes its two tokens from Secret `toolhive-secrets`, it references an `MCPExternalAuthConfig` (`headerInjection` of the `Authorization` header — which only ever acted when the VirtualMCPServer called the backend), and a dedicated `CiliumNetworkPolicy` `mindwtr-mcp` selects the proxy pods (`toolhive: "true"`, `app: mindwtr`, `toolhive-name: mindwtr`) to allow egress to the `mindwtr` namespace. This splits one application across two namespaces and two deployers, and the per-server CNPF plus hand-wired proxy pod labels are extra machinery the label-based netpol topology does not need.

The migration is also forced by a broken service URL. `app-template` 5.0.1 renders bare release names while a resource kind has a single item, and appends the controller identifier once two or more items exist (verified against the `app-template-5.0.1` tag: `bjw-s.common.lib.determineResourceNameFromValues` appends `-<identifier>` only when `itemCount > 1` or `global.alwaysAppendIdentifierToResourceName` is set; the itemCount is the number of enabled controllers, services, and routes respectively). Before `d2587fe88` the release had two controllers/services/routes (`cloud` + `app`), so the cloud Service was named `mindwtr-cloud`. Disabling the SPA controller left a single cloud item, renaming the Service to bare `mindwtr` — while the MCPServer's `MINDWTR_MCP_CLOUD_URL` still points at `http://mindwtr-cloud.mindwtr.svc.cluster.local`. The MCP server's cloud backend is therefore unreachable under the current naming, and adding an `mcp` controller to the release restores the two-item naming that heals the URL.

Upstream facts (verified 2026-12-15 against the dongdongbh/mindwtr v1.4.0 sources; see Links):

1. **Runtime image.** `docker/mcp/Dockerfile` builds the MCP server on a `node:24.22.3-alpine` runtime, runs as `USER node` (uid 1000 — matching the mindwtr release's pod `runAsUser: 1000`), and enters with `ENTRYPOINT ["node", "/app/dist/cli.js"]`. The image tag follows the MCP helper version (1.1.16), not the desktop version. Configuration is env-driven; the app itself needs no writable volume.
2. **Cloud backend mode.** `apps/mcp-server/src/index.ts` selects cloud mode from `MINDWTR_MCP_CLOUD_URL` + `MINDWTR_MCP_CLOUD_TOKEN`. It is read-only by default (`resolveServerModeFlags` defaults `allowWrite` to false; write mode requires an explicit `--write` flag, which the old MCPServer did not pass and the new controller does not add). `MINDWTR_MCP_CLOUD_ALLOW_INSECURE_HTTP` defaults to false.
3. **HTTP transport.** `apps/mcp-server/src/http-server.ts` implements the streamable-HTTP transport behind `MINDWTR_MCP_HTTP`/`MINDWTR_MCP_HTTP_HOST`/`MINDWTR_MCP_HTTP_PORT`/`MINDWTR_MCP_HTTP_TOKEN`; the token must be at least 16 characters (`MIN_HTTP_TOKEN_LENGTH = 16`). Endpoints: `POST /mcp` (Bearer auth, timing-safe comparison) and `GET /healthz` (unauthenticated 200 `ok`).
4. **In-cluster plain-HTTP cloud URL.** `packages/core/src/cloud.ts` (`assertCloudUrl`) spreads `SYNC_LOCAL_INSECURE_URL_OPTIONS` from `packages/core/src/http-utils.ts` (`allowLocalHostnames: true`, `allowPrivateIpRanges: true`), and `isLikelyLocalHostname` accepts any hostname ending in `.local`. `mindwtr-cloud.mindwtr.svc.cluster.local` ends in `.local`, so the `http://` in-cluster cloud URL is accepted **without** `MINDWTR_MCP_CLOUD_ALLOW_INSECURE_HTTP`; arbitrary (non-local) `http://` endpoints remain denied without that flag. The default-deny posture is preserved with no insecure flag.

The in-repo precedent is trilium (`kube/deploy/apps/toolhive/mcp/trilium.yaml` + `kube/deploy/apps/trilium/app/hr.yaml`): an app deployed by its own HelmRelease whose pod carries the single label `ingress.internal/toolhive: allow` is registered in ToolHive as an `MCPServerEntry` whose `headerForward.addHeadersFromSecret` injects the bearer token. The trilium namespace netpol (`kube/deploy/apps/trilium/app/netpol.yaml`) contains no ToolHive rule: vMCP ingress is covered clusterwide by the `CiliumClusterwideNetworkPolicy` `toolhive-vmcp-mcp-ingress-in-cluster` (`kube/deploy/apps/toolhive/mcp/netpol.yaml`), which allows ingress from the vMCP pods to any endpoint labeled `ingress.internal/toolhive: allow`; the counterpart `mcp`-namespace CNPF allows vMCP egress to the same label. Adding `egress.internal/toolhive: allow` would instead opt the pod into `toolhive-vmcp-mcp-egress-in-cluster`, which restricts that pod's egress to the vMCP pods on port 4483 only — the wrong direction for an MCP backend.

## Decision Drivers

- Owner directive to deploy the MCP server from the same mindwtr HelmRelease as mindwtr cloud and register it in ToolHive with an `MCPServerEntry` in the `mcp` namespace.
- One release owns all mindwtr workloads: single namespace (`mindwtr`), single HelmRelease, single security context and netpol story.
- Zero-infrastructure ToolHive registration: no operator-managed proxy pod, no per-server `MCPExternalAuthConfig`, no per-server CNPF.
- Heal `MINDWTR_MCP_CLOUD_URL`: restoring two-controller naming brings back the `mindwtr-cloud` Service name the MCP server needs.
- Consistent label-based netpol opt-in (AGENTS.md Network Policies 2-4; trilium precedent): one pod label, no paired source/destination netpol edits.
- Least privilege: the MCP container receives only the two MCP tokens, not the cloud-only secret keys that `envFrom` would grant.
- Supply chain: digest-pinned image managed by Renovate inside `hr.yaml`, like every other app image in the repo.
- Preserve the security posture: gvisor, non-root uid 1000, read-only rootfs, dropped capabilities, no write mode, no insecure-HTTP flag, no service-account token.
- Reversibility: `git revert` must restore the previous manifests cleanly.

## Scope

In scope: the new `mcp` controller in `kube/deploy/apps/mindwtr/app/hr.yaml` (image, env, port, probes, resources, security context, pod label, persistence restructure, Service), the replacement of `kube/deploy/apps/toolhive/mcp/mindwtr.yaml` with a single `MCPServerEntry`, the removal of the stale mcp-ns ingress rule from the release's same-ns netpol, and the naming/renaming transition that results.

Out of scope: `ks.yaml`, `kustomization.yaml`, `vars.yaml`, `ns.yaml`, `chart.yaml`, and `envoy.yaml` in both app directories (unchanged); `kube/deploy/apps/mindwtr/app/es.yaml` and `kube/deploy/apps/toolhive/mcp/es.yaml` (unchanged, see Decision); `kube/deploy/apps/toolhive/mcp/netpol.yaml` and `mcp.yaml` (unchanged); ToolHive operator or chart upgrades; any HTTPRoute for the mcp controller (in-cluster only); Reloader annotations (cluster Reloader runs with `autoReloadAll: true`, AGENTS.md rule 15); the commented-out SPA `app` controller (separate task, stays untouched); `mindwtr-pvc` / `VS_APP_CURRENT_VERSION` (the mcp container writes no PVC data).

## Considered Options

1. Status quo: keep the ToolHive `MCPServer` mindwtr with its operator-managed proxy pod, `MCPExternalAuthConfig`, and per-server CNPF.
2. `MCPServerEntry` plus a standalone `Deployment` outside the mindwtr release (or a ToolHive `MCPRemoteProxy`-style split deployment).
3. `MCPServerEntry` in the release but authenticated via `externalAuthConfigRef` (keeping an `MCPExternalAuthConfig`) instead of entry-native `headerForward`.
4. `MCPServerEntry` + an `mcp` controller inside the existing mindwtr HelmRelease, with the entry-native `headerForward`. **(Chosen.)**

## Decision

We will deploy the mindwtr MCP server as a second controller (`mcp`) inside the existing mindwtr HelmRelease and register it in ToolHive as an `MCPServerEntry` in the `mcp` namespace. The `MCPServer`, `MCPExternalAuthConfig`, and `CiliumNetworkPolicy` currently in `kube/deploy/apps/toolhive/mcp/mindwtr.yaml` are removed.

**1. New `mcp` controller in `kube/deploy/apps/mindwtr/app/hr.yaml`.**

- Image: `ghcr.io/dongdongbh/mindwtr-mcp:1.1.16@sha256:3d3ddc827cedc87dadc87234ffea69811ff923a304f2ff25c934c5fc4b212328` — digest-pinned, Renovate-managed like every other image in `hr.yaml`. The same tag/digest the removed MCPServer used; the moving tag plus digest matches repo convention (AGENTS.md "Conventions").
- Environment, plain values: `TZ` (from `${CONFIG_TZ}`), `MINDWTR_MCP_CLOUD_URL: "http://mindwtr-cloud.mindwtr.svc.cluster.local"` (the Service name restored by the two-controller naming — see item 2), `MINDWTR_MCP_HTTP: "true"`, `MINDWTR_MCP_HTTP_HOST: "0.0.0.0"`, `MINDWTR_MCP_HTTP_PORT: "8080"`.
- Tokens via explicit `env.valueFrom.secretKeyRef` from `mindwtr-secrets` (namespace `mindwtr`): `MINDWTR_MCP_CLOUD_TOKEN` and `MINDWTR_MCP_HTTP_TOKEN`. Least privilege: `mindwtr-secrets` also holds `MINDWTR_CLOUD_AUTH_TOKENS` and `MINDWTR_CLOUD_CORS_ORIGIN`, which the cloud container needs and the MCP container must not receive — so the cloud controller keeps `envFrom: mindwtr-secrets` while the MCP controller does not. Both ExternalSecrets (`kube/deploy/apps/mindwtr/app/es.yaml`, `kube/deploy/apps/toolhive/mcp/es.yaml`) extract the same 1Password item `mindwtr-mcp - ${CLUSTER_NAME}`, so the token values are identical across namespaces.
- Write mode is not enabled: upstream is read-only by default and enabling writes requires an explicit `--write` flag, which neither the old MCPServer nor the new controller sets — the read-only posture of the removed deployment is preserved.
- `MINDWTR_MCP_CLOUD_ALLOW_INSECURE_HTTP` is deliberately not set: upstream accepts the `http://` in-cluster cloud URL because `mindwtr-cloud.mindwtr.svc.cluster.local` is a `.local` hostname (`SYNC_LOCAL_INSECURE_URL_OPTIONS.allowLocalHostnames`), and the flag would weaken the default-deny posture for arbitrary plain-HTTP endpoints (Context item 4).
- Ports: named port `http`, containerPort 8080.
- Probes: liveness and readiness, HTTP GET `/healthz` on named port `http` (upstream serves `/healthz` unauthenticated with 200). No startup probe: plain Node startup is fast; a startup probe will be added only if the runtime shows a need.
- Resources preserved from the removed MCPServer's `resourceOverrides.proxyDeployment`: requests cpu `10m`; limits cpu `4`, memory `300Mi`.
- Security context: the container reuses the release's `&sc` anchor (`readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, capabilities `drop: ["ALL"]`); the pod inherits gvisor runtime, uid/gid/fsGroup 1000 (the image's `node` user), and seccomp `RuntimeDefault` from `defaultPodOptions`. The uid changes from the old proxy pod's 65532 to 1000 to match the upstream image's `USER node` and the release's existing pod security context.
- Pod label: ONLY `ingress.internal/toolhive: allow`. This single label opts the pod into the clusterwide `toolhive-vmcp-mcp-ingress-in-cluster` CCNP (vMCP ingress) and satisfies the `mcp`-namespace CNPF's vMCP egress rule, mirroring trilium. Explicitly NOT `egress.internal/toolhive: allow` (that label would restrict the pod's egress to the vMCP pods on port 4483 only, breaking cloud and DNS egress), and NOT `egress.home.arpa/apiserver: allow` (the old proxy pod carried it by hand-wiring; the new pod needs no API server access, and app-template 5.x defaults `automountServiceAccountToken: false` already).
- Persistence restructure: the current `tmp` emptyDir (16Mi Memory, `globalMounts` cache/run) becomes `advancedMounts` scoped to the `cloud` controller (`subPath: cache` -> `/var/cache/nginx`, `subPath: run` -> `/var/run`) so it is no longer mounted into the new controller; a new `tmp-mcp` emptyDir (50Mi Memory) mounts at the mcp container's `/tmp`, mirroring the removed MCPServer's tmp volume.
- Service `mcp`: port 80 -> targetPort 8080 (named `http`). With two Services, app-template renders it as `mindwtr-mcp` (see item 2).

**2. Resource naming transition (verified against the app-template chart sources at the `app-template-5.0.1` tag and by `helm template` render during planning).** `app-template` renders bare release names while a resource kind has a single item and identifier-suffixed names (`mindwtr-cloud`, `mindwtr-mcp`, and `mindwtr-app` when enabled) with two or more. Commit `d2587fe88` disabled the SPA controller, which renamed the cloud Service `mindwtr-cloud` -> `mindwtr` and broke `MINDWTR_MCP_CLOUD_URL=http://mindwtr-cloud.mindwtr.svc.cluster.local`. Adding the `mcp` controller and Service restores two-item naming, healing that URL: the cloud Deployment and Service names change back to the `-cloud`-suffixed forms and the new resources are named `mindwtr-mcp`. The cloud HTTPRoute keeps its current bare name — only one route is enabled (the SPA route stays commented out), and a single route does not receive an identifier suffix — and hostname routing is unaffected either way (hostnames come from `${APP_DNS_MINDWTR_CLOUD}`). Flux prunes the bare-named Deployment/Service that disappear; the rename transition carries a brief cloud downtime (see Consequences).

**3. `MCPServerEntry` replacing the three CRs.** `kube/deploy/apps/toolhive/mcp/mindwtr.yaml` is replaced by a single `MCPServerEntry` named `mindwtr` (namespace `mcp`): `groupRef` mcp; `remoteUrl: http://mindwtr-mcp.mindwtr.svc.cluster.local/mcp` (Service port 80, NOT container port 8080); `transport: streamable-http`; `allowPrivateEndpoint: true` (required for `*.svc.cluster.local` targets); `headerForward.addHeadersFromSecret`: `Authorization` <- `toolhive-secrets`/`MINDWTR_MCP_HTTP_TOKEN_BEARER` (the trilium precedent; the secret value is the full `Bearer <token>` header value, which the upstream Bearer check expects). The entry name stays `mindwtr` — the same name the removed MCPServer used — so the VirtualMCPServer's prefix aggregation keeps exposing the tools as `mindwtr_*` and clients are unaffected.

**4. Removals.** `MCPServer` mindwtr, `MCPExternalAuthConfig` mindwtr, and `CiliumNetworkPolicy` mindwtr-mcp are deleted with the file rewrite. The `MCPExternalAuthConfig` is redundant: `MCPServerEntry.headerForward` covers the same Authorization injection natively, and `headerInjection` only ever acted when the vMCP called the backend. The CNPF selected the now-dead proxy pods (`app: mindwtr`, `toolhive-name: mindwtr`). The `toolhive-mcp` Kustomization (`kube/deploy/apps/toolhive/ks.yaml`) has prune enabled, so Flux removes the deleted CRs and the ToolHive operator garbage-collects the old proxy Deployment/Service. The `toolhive-mcp-allow` CNPF stays: the sagemath `MCPServer` proxy still uses it.

**5. Netpol approach in `hr.yaml` `networkpolicies.same-ns`.** Remove the stale mcp-ns ingress rule (it matched the dead proxy pods' labels `app: mindwtr` + `toolhive-name: mindwtr` in namespace `mcp`); keep only the same-namespace ingress rule. Rationale: the clusterwide CCNP plus the `ingress.internal/toolhive: allow` label opt-in already covers vMCP ingress (trilium precedent: trilium's namespace netpol has no ToolHive rule), and duplicating a vMCP selector in the app HelmRelease would violate the netpol simplicity/label-opt-in rules (AGENTS.md Network Policies 2-4). Egress is unchanged: the same-ns egress rule covers mcp -> cloud (same namespace), and DNS reaches kube-dns through `cluster-default-kube-dns-egress` (`kube/deploy/core/_networking/cilium/netpols/cluster-default-kube-dns.yaml`), since mindwtr pods lack the `dns.home.arpa/l7` label. Documented runtime fallback if vMCP ingress is ever blocked: add an explicit rule to the release netpol selecting the vMCP pods (`app.kubernetes.io/name: virtualmcpserver`, `app.kubernetes.io/instance: mcp`, `io.kubernetes.pod.namespace: mcp`).

**6. `kube/deploy/apps/toolhive/mcp/es.yaml` unchanged.** `MINDWTR_MCP_HTTP_TOKEN_BEARER` is still required (the new entry's `headerForward`), and the `mindwtr-mcp - ${CLUSTER_NAME}` `dataFrom` extract must remain because the BEARER template references `.MINDWTR_MCP_HTTP_TOKEN`. Side effect: ESO still deposits the two now-unused token keys (`MINDWTR_MCP_CLOUD_TOKEN`, `MINDWTR_MCP_HTTP_TOKEN`) into `toolhive-secrets` — known residue, not a security regression (the secret was already cluster-internal and both keys were already present before this change).

**7. Scope boundaries.** No changes to `ks.yaml`/`kustomization.yaml`/`vars.yaml`/`ns.yaml`/`chart.yaml`/`envoy.yaml`, `mindwtr` `app/es.yaml`, or the toolhive mcp `netpol.yaml`/`mcp.yaml`; no operator/chart upgrades; no HTTPRoute for mcp (in-cluster only); no Reloader annotations; the commented-out SPA `app` controller is the separate follow-up task and stays untouched; `mindwtr-pvc` `VS_APP_CURRENT_VERSION` unchanged (mcp writes no PVC data).

## Rationale

- The owner's directive names both halves of the target architecture: deployment by the existing mindwtr HelmRelease, registration via an `MCPServerEntry` in the `mcp` namespace. The chosen option implements exactly that, with the trilium registration precedent applied unchanged.
- The operator-managed `MCPServer` proxy pod duplicates what the app-template release already provides: a digest-pinned image under Renovate management, a hardened security context, gvisor isolation, probes, and netpol coverage. Moving the controller into the release removes the duplication and the split-brain ownership (two namespaces, two deployers, two secret sources for the same 1Password item).
- The naming discovery makes the move self-healing: the current single-controller release renders the cloud Service as bare `mindwtr`, so `MINDWTR_MCP_CLOUD_URL=http://mindwtr-cloud.mindwtr.svc.cluster.local` is already broken (Context). Adding the `mcp` controller restores the `-cloud`-suffixed names the MCP server needs. This was verified against the chart's naming logic at the exact `app-template-5.0.1` tag, not assumed.
- `headerForward` on the entry replaces the `MCPExternalAuthConfig` with one fewer CR and the entry-native mechanism (trilium precedent). The `headerInjection` type only ever acted when the vMCP called the backend, so nothing is lost.
- Least-privilege env: `mindwtr-secrets` is a broad secret (it also holds `MINDWTR_CLOUD_AUTH_TOKENS` and `MINDWTR_CLOUD_CORS_ORIGIN`, which embed the cloud auth material). The MCP container receives only `MINDWTR_MCP_CLOUD_TOKEN` and `MINDWTR_MCP_HTTP_TOKEN` via explicit `secretKeyRef`; `envFrom` is reserved for the cloud container that legitimately needs the whole secret.
- The single `ingress.internal/toolhive: allow` label is the repo's established opt-in for vMCP-reachable backends (trilium). Adding `egress.internal/toolhive` would invert the direction (it restricts the pod's egress to vMCP:4483 only) and `egress.home.arpa/apiserver` has no consumer here because app-template 5.x does not mount a service-account token by default.
- Read-only and default-deny postures are preserved exactly: no `--write` flag, no `MINDWTR_MCP_CLOUD_ALLOW_INSECURE_HTTP` (upstream accepts the `.local` in-cluster cloud URL natively), HTTP Bearer auth on `/mcp` with the 16-character-minimum token.
- Netpol simplification follows AGENTS.md Network Policies 2-4: the clusterwide CCNP already allows vMCP ingress to label-opted endpoints, so the app's namespace policy needs no ToolHive-specific rule — and the rule it currently has matches labels that will no longer exist after the proxy pods are removed.
- Reversible: `git revert` restores the MCPServer manifests and the old netpol rule; the cloud data lives in the `mindwtr-data` PVC untouched by the mcp controller.

## Consequences

Positive:

- One release owns all mindwtr workloads; the `mcp` namespace loses a proxy pod, an `MCPExternalAuthConfig`, and a per-server CNPF.
- Zero-infrastructure catalog entry: the MCP server appears in the vMCP tool catalog through a declarative `MCPServerEntry` with no operator-run workload.
- Consistent label-based netpol opt-in (one pod label, clusterwide CCNP coverage, trilium-consistent), removing dead selector machinery.
- Least-privilege env for the MCP container (two token keys instead of the whole `mindwtr-secrets`).
- Renovate continues to manage the MCP image digest in `hr.yaml` alongside the cloud image.
- `MINDWTR_MCP_CLOUD_URL` is healed by the restored two-controller naming; the MCP server's cloud backend becomes reachable again.

Negative or limiting:

- Resource rename transition: the cloud Deployment and Service are renamed `mindwtr` -> `mindwtr-cloud` while the bare-named ones are pruned, causing a brief cloud downtime during the rollout. Hostnames are unaffected (`${APP_DNS_MINDWTR_CLOUD}` routing is unchanged).
- Ordering matters: the mindwtr HelmRelease must reconcile before (or together with) the toolhive-mcp Kustomization, otherwise the `MCPServerEntry` briefly points at a not-yet-existing Service and vMCP discovery of the `mindwtr` entry fails transiently. Stage the mindwtr HR first, then the toolhive entry; Flux retry converges either way.
- Secret key availability dependency: the MCP container's `secretKeyRef` depends on `mindwtr-secrets` carrying `MINDWTR_MCP_CLOUD_TOKEN` and `MINDWTR_MCP_HTTP_TOKEN` (they arrive via the `mindwtr-mcp - ${CLUSTER_NAME}` `dataFrom` extract). If the 1Password item is restructured, the container fails to start until the keys return.
- Netpol fallback risk: the plan relies on the clusterwide CCNP covering vMCP ingress after the stale same-ns rule is removed (trilium-consistent). If runtime verification shows vMCP blocked, the documented fallback is an explicit vMCP `podSelector`+`namespaceSelector` rule in the release netpol.

Neutral or operational:

- The ToolHive operator GCs the old proxy Deployment/Service when the `MCPServer` CR is pruned; no manual cleanup.
- `toolhive-secrets` keeps two unused token keys (`MINDWTR_MCP_CLOUD_TOKEN`, `MINDWTR_MCP_HTTP_TOKEN`) because the `dataFrom` extract and the BEARER template remain — known residue, already cluster-internal, no posture change.
- Tool names stay `mindwtr_*` (entry name unchanged), so MCP clients need no changes.
- No HTTPRoute, no ingress, no external exposure for the mcp controller: it is reachable only from the vMCP pods inside the cluster.

## Pros and Cons of the Options

### 1. Status quo: ToolHive `MCPServer` with operator-managed proxy pod

- Pros: no change; the operator handles pod lifecycle; the current manifests already work (modulo the broken cloud URL).
- Cons: duplicates the app-template release's job (image pinning, security context, probes, isolation); splits one app across two namespaces and deployers; needs a separate `MCPExternalAuthConfig` and a per-server CNPF; the proxy pod's egress label (`egress.home.arpa/apiserver`) needed hand-wiring with no API server consumer; does not fix the broken `mindwtr-cloud` Service URL.
- Rejected: contradicts the owner's directive and keeps the split ownership.

### 2. `MCPServerEntry` plus a standalone Deployment outside the release (or `MCPRemoteProxy`-style split)

- Pros: registration via `MCPServerEntry` is achieved; the MCP workload stays independent of the mindwtr release.
- Cons: same duplication as the status quo in a different shape — a second manifest tree for one app, losing digest-pinned Renovate management inside `hr.yaml`, the shared `&sc` security context, gvisor/uid defaults, and the same-ns netpol coverage; more files and more drift surface.
- Rejected: does not satisfy "deployed by the same mindwtr helmrelease" and keeps the duplication the move is meant to remove.

### 3. `MCPServerEntry` with `externalAuthConfigRef` instead of inline `headerForward`

- Pros: works; keeps the auth injection pattern the removed `MCPExternalAuthConfig` already used.
- Cons: one extra CR for behavior the entry supports natively; the trilium precedent already demonstrates the entry-native `headerForward.addHeadersFromSecret` mechanism.
- Rejected in favor of the trilium precedent: one fewer CR, entry-native mechanism.

### 4. `MCPServerEntry` + `mcp` controller inside the mindwtr HelmRelease (chosen)

- Pros: satisfies the directive exactly; single release owns all mindwtr workloads; zero-infra registration; label-based netpol opt-in consistent with trilium and AGENTS.md rules; least-privilege env; Renovate-managed digest; heals the broken cloud URL via restored naming; read-only and default-deny postures preserved; fully reversible.
- Cons: brief cloud downtime during the rename transition; reconcile-order dependency between the mindwtr HR and the toolhive-mcp KS; the stale same-ns netpol rule removal relies on the clusterwide CCNP (fallback documented).
- Chosen: best fit for every decision driver.

## Links

Upstream sources (verified 2026-12-15 against dongdongbh/mindwtr v1.4.0):

- Runtime image and entrypoint: `docker/mcp/Dockerfile` (node:24-alpine runtime, `USER node` uid 1000, `ENTRYPOINT ["node", "/app/dist/cli.js"]`, MCP_VERSION 1.1.16) — https://github.com/dongdongbh/mindwtr/blob/v1.4.0/docker/mcp/Dockerfile
- Server modes and env config: `apps/mcp-server/src/index.ts` (cloud backend via `MINDWTR_MCP_CLOUD_URL`/`MINDWTR_MCP_CLOUD_TOKEN`; `resolveServerModeFlags` read-only default; `MINDWTR_MCP_CLOUD_ALLOW_INSECURE_HTTP` default false) — https://github.com/dongdongbh/mindwtr/blob/v1.4.0/apps/mcp-server/src/index.ts
- HTTP transport: `apps/mcp-server/src/http-server.ts` (`MINDWTR_MCP_HTTP*` env, `MIN_HTTP_TOKEN_LENGTH = 16`, `POST /mcp` Bearer auth, `GET /healthz` unauthenticated 200) — https://github.com/dongdongbh/mindwtr/blob/v1.4.0/apps/mcp-server/src/http-server.ts
- Insecure-URL policy: `packages/core/src/http-utils.ts` (`SYNC_LOCAL_INSECURE_URL_OPTIONS.allowLocalHostnames`, `isLikelyLocalHostname` accepts `.local` suffixes) and `packages/core/src/cloud.ts` (`assertCloudUrl` spreads those options) — https://github.com/dongdongbh/mindwtr/blob/v1.4.0/packages/core/src/http-utils.ts
- Chart naming logic (verified at the `app-template-5.0.1` tag): `bjw-s.common.lib.determineResourceNameFromValues` (identifier suffix only when itemCount > 1), `lib/controller/_enabled_controllers.tpl`, `lib/service/_enabled_services.tpl`, `lib/routes/_enabled_routes.tpl`, and `automountServiceAccountToken: false` default — https://github.com/bjw-s-labs/helm-charts/tree/app-template-5.0.1

Repository references:

- Release being extended: `kube/deploy/apps/mindwtr/app/hr.yaml`
- File being replaced: `kube/deploy/apps/toolhive/mcp/mindwtr.yaml` (MCPServer + MCPExternalAuthConfig + CiliumNetworkPolicy -> single MCPServerEntry)
- Registration precedent: `kube/deploy/apps/toolhive/mcp/trilium.yaml`, `kube/deploy/apps/trilium/app/hr.yaml` (`ingress.internal/toolhive: allow` label), `kube/deploy/apps/trilium/app/netpol.yaml` (no ToolHive rule)
- Netpol topology: `kube/deploy/apps/toolhive/mcp/netpol.yaml` (`mcp` CNPF, `toolhive-mcp-allow` CNPF, `toolhive-vmcp-mcp-ingress-in-cluster` / `toolhive-vmcp-mcp-egress-in-cluster` CCNPs), `kube/deploy/core/_networking/cilium/netpols/cluster-default-kube-dns.yaml`
- Secrets: `kube/deploy/apps/mindwtr/app/es.yaml`, `kube/deploy/apps/toolhive/mcp/es.yaml` (both extract 1Password item `mindwtr-mcp - ${CLUSTER_NAME}`)
- Kustomizations: `kube/deploy/apps/toolhive/ks.yaml` (toolhive-mcp, prune enabled), `kube/deploy/apps/mindwtr/ks.yaml`
- Naming-break context: commit `d2587fe88` ("fix(mindwtr): disable app due to nginx")
- Governance: `AGENTS.md` (Network Policies 1-5, rules 4, 10-13, 15), `.agents/app-deployment.md`, `.agents/security.md`

Related ADRs:

- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) — documents the ToolHive MCP topology (VirtualMCPServer `mcp`, MCPGroup `mcp`, the `toolhive-mcp` Kustomization, the ADR convention). Its description of mindwtr as a containerized `MCPServer` reflects the state at that time; this record changes the mindwtr deployment model. ADR-0002 itself is unchanged and remains Accepted.
- ADR-0003 (keyless access for the web-search providers) and ADR-0001 (gVisor) are unaffected.

## Follow-Ups

- Owner runtime verification after Flux reconciles: the prunes complete (old `MCPServer`/`MCPExternalAuthConfig`/CNPF gone, ToolHive operator GC'd the proxy Deployment/Service); the `mindwtr-mcp` pod is Ready under gvisor as uid 1000; vMCP discovers the `mindwtr` entry and exposes `mindwtr_*` tools; the MCP cloud backend is reachable (cloud sync calls succeed — confirms the healed `mindwtr-cloud` URL); negative auth checks: unauthenticated `POST /mcp` returns 401, `GET /healthz` returns 200; cloud Deployment/Service renamed to `mindwtr-cloud` with the bare names pruned.
- If vMCP cannot reach the backend after the stale same-ns rule removal, apply the documented netpol fallback (explicit vMCP `podSelector`+`namespaceSelector` ingress rule in the release netpol) and record the outcome here via a follow-up note rather than editing this record.
- Reconcile order: stage the mindwtr HelmRelease before the toolhive-mcp Kustomization change to avoid a transient vMCP discovery failure.
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/mindwtr/app/hr.yaml` and `kube/deploy/apps/toolhive/mcp/mindwtr.yaml`).
- The SPA `app` controller re-enablement ("Task B") is a separate decision; when it lands, the two-item route naming changes the HTTPRoute name as well — revisit naming then, via a new ADR if the behavior surprises.
- No follow-up ADR is expected unless the deployment model changes again; any such change would supersede or amend this record via a new ADR.
