# ADR-0007: Deploy caldav-mcp as a stdio ToolHive MCPServer Connected to Radicale

## Status

Accepted

## Date

2026-12-16

## Deciders

Repo owner (JJGadgets / jj) directed this feature. This record accompanies the implementation: the decision was made by the owner and documented here for traceability.

## Context

The biohazard cluster runs ToolHive operator 0.63.0 (`kube/deploy/apps/toolhive/app/chart.yaml`). Its VirtualMCPServer `mcp` (namespace `mcp`, `kube/deploy/apps/toolhive/mcp/mcp.yaml`) aggregates MCPGroup `mcp` with prefix conflict resolution, accepts anonymous incoming auth, and is exposed on the envoy-internal gateway by HTTPRoute `mcp` with a SecurityPolicy that denies by default and allows only `${IP_JJ_V4}` (`kube/deploy/apps/toolhive/mcp/httproute.yaml`). The Flux Kustomization `toolhive-mcp` (`kube/deploy/apps/toolhive/ks.yaml`) reconciles `./kube/deploy/apps/toolhive/mcp`; that directory intentionally has no `kustomization.yaml` (kustomize-controller auto-generates one), so adding a server is additive: new files only, no wiring changes (ADR-0002).

After ADR-0006 moved mindwtr to an `MCPServerEntry`, sagemath (`kube/deploy/apps/toolhive/mcp/sagemath.yaml`) is the only operator-managed `MCPServer` in the repo, and it runs a streamable-HTTP image. caldav-mcp ships stdio only, so this record is the first stdio `MCPServer` here. The operator behavior was verified against stacklok/toolhive v0.63.0 sources (see Links): an `MCPServer` CR produces two workloads — a proxy Deployment `<name>` (container `toolhive`, running the thv proxy-runner, `proxyPort` default 8080) targeted by Service `mcp-<name>-proxy`, and a StatefulSet `<name>` created by the proxy-runner via server-side apply that runs the configured image in container `mcp`. For stdio, the proxy bridges MCP traffic through Kubernetes API-server attach (SPDY) from the proxy pod, so caldav's proxy pod legitimately needs API-server egress. sagemath's proxy pod carries the same `egress.home.arpa/apiserver: allow` label even though sagemath uses streamable-http; caldav follows the same label for parity. The operator labels the proxy Deployment and Service with `app: mcpserver`, `app.kubernetes.io/name: mcpserver`, `app.kubernetes.io/instance: <name>`, `toolhive: "true"`, and `toolhive-name: <name>`; the proxy-runner labels the StatefulSet pods with `app: <name>` plus `toolhive: "true"`. The egress CNP's `endpointSelector` (`app: caldav` + `toolhive: "true"`) therefore matches only the StatefulSet pods, never the proxy pods (`app: mcpserver`).

Upstream facts for caldav-mcp (v0.2.2, latest release 2026-12-08; verified against the project README/config table and the image):

1. **Runtime image.** `ghcr.io/ni-c/caldav-mcp:0.2.2@sha256:b3e52c5687d82808edb5f3e16393a29cd07287f057b3df5651b7e54f3106766c` (multi-arch amd64+arm64; digest re-verified via the GHCR API). Node.js stdio MCP server on a `node:26-alpine` base; runs as uid 1000 (`node`); npm/npx/yarn/corepack removed from the image; never writes to the filesystem; `ENTRYPOINT ["node", "dist/index.js"]`.
2. **Auth surface.** Standard `Authorization: Basic` (CALDAV_USERNAME + CALDAV_PASSWORD) or `Authorization: Bearer` (CALDAV_TOKEN) headers only — the server cannot send custom headers. A plain `http://` URL to a non-loopback host is refused unless `CALDAV_ALLOW_PLAINTEXT=true`. The server starts without credentials (tools listable; calls fail with setup instructions). Optional env: `CALDAV_CALENDARS`, `CALDAV_TIMEZONE`, `CALDAV_USER_EMAIL`, `CALDAV_READ_ONLY`, and `CALDAV_ALLOW_TOOLS` (`essential` = a curated seven tools versus the default 22).

Radicale facts (deployed version 3.9.3, `kube/deploy/apps/radicale/app/hr.yaml`, image `ghcr.io/jjgadgets/radicale`):

3. **In-cluster shape.** Service `radicale` (namespace `radicale`), port 80 -> targetPort 8080. Config (built by `kube/deploy/apps/radicale/app/es.yaml` from 1Password item "radicale - ${CLUSTER_NAME}") sets `[auth] type = http_x_remote_user` and `[rights] type = owner_only`.
4. **External path.** envoy-internal gateway HTTPRoute `radicale-app` -> SecurityPolicy extAuth (component `kube/deploy/core/ingress/envoy-gateway/forward-auth/`, substituted by `kube/deploy/apps/radicale/ks.yaml` with `AUTH_ROUTE: radicale-app`, `AUTH_HEADER: X-Remote-User`, `failOpen: false`) -> authentik outpost endpoint `/outpost.goauthentik.io/auth/envoy`. An EnvoyExtensionPolicy Lua filter (`kube/deploy/apps/radicale/app/envoyextensionpolicy.yaml`) forces 401 unless the request carries an Authorization header — iOS CalDAV clients authenticate there with Basic.
5. **Critical auth behavior (verified against Kozea/Radicale v3.9.3 source — `radicale/app/__init__.py`, `auth/http_x_remote_user.py`, `auth/none.py`).** With `http_x_remote_user`, `get_external_login` returns the `X-Remote-User` header value with an empty password. When that header is ABSENT and `Authorization: Basic` is present, the Basic credentials are decoded and passed to `auth.login()`; `http_x_remote_user` inherits `none.Auth`, whose `_login(login, password)` returns the login name WITHOUT validating the password. Consequences: (a) in-cluster Basic auth against the Radicale Service authenticates as whatever username is sent, with any password; (b) Radicale has no bearer-token auth; (c) the `X-Remote-User` trust only makes sense behind the gateway, where authentik injects it.

Two constraints follow. First, caldav-mcp cannot perform authentik forward-auth (a session-cookie, browser-oriented OAuth flow) and cannot send `X-Remote-User`. Second, switching Radicale to `htpasswd` would break the existing forward-auth flow for all current clients, and Radicale supports one auth type at a time — out of scope (AGENTS.md rule 13).

The netpol model (`kube/deploy/apps/toolhive/mcp/netpol.yaml`): `toolhive-mcp-allow` selects pods labeled `toolhive: "true"` in namespace `mcp` and allows ingress/egress only between toolhive pods in that namespace (covering VMCP<->proxy<->StatefulSet traffic); per-remote egress CNPs target the VMCP pod (firecrawl pattern, `toFQDNs`); clusterwide CCNPs provide labelled egress (`egress.home.arpa/apiserver`) and plain kube-dns egress for pods without `dns.home.arpa/l7: "true"`. The radicale namespace has no namespace-scoped netpol, but its pods are not unrestricted: they carry the label `ingress.home.arpa/envoy-internal: allow` (`kube/deploy/apps/radicale/app/hr.yaml` pod labels) and are therefore selected by the clusterwide CCNP `ingress-from-envoy-internal` (`kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`), which restricts their ingress to the envoy-internal gateway pods only. Cilium requires BOTH ends to authorize a flow, so a new in-cluster client needs a destination-side ingress allowance. The repo's established destination-owned pattern for app->app cross-namespace access pairs a source egress rule with a destination-side ingress allow in the destination app's netpol file (openclaw->trilium and openclaw->sit-ics-go: source egress in `kube/deploy/apps/openclaw/app/netpol.yaml`; destination ingress in the trilium and sit-ics-go app netpols, each selecting `io.kubernetes.pod.namespace: openclaw`). Cross-namespace CNPs target pods by `io.kubernetes.pod.namespace` + `app.kubernetes.io/name`, and `toPorts` use the pod/container target port (openclaw -> sit-ics-go uses container port 42748, `kube/deploy/apps/openclaw/app/netpol.yaml`).

Secrets: Secret `toolhive-secrets` (namespace `mcp`) is built by `kube/deploy/apps/toolhive/mcp/es.yaml` from 1Password items "ToolHive - ${CLUSTER_NAME}" and "mindwtr-mcp - ${CLUSTER_NAME}" through ClusterSecretStore `1p`. ADR-0002 established the accepted-risk pattern: referenced 1Password fields must exist before the ExternalSecret template references them, or the whole `toolhive-secrets` sync fails (existing keys keep working from the last successful sync). An `MCPServer` CR's `spec.secrets` injects Secret keys as container env vars (`{name, key, targetEnvName}`; `targetEnvName` defaults to the key).

## Decision Drivers

- Owner directive: deploy caldav-mcp as a stdio ToolHive MCP server connected to the Radicale behind authentik forward-auth.
- Calendar tools must reach AI assistants through the existing VirtualMCPServer aggregation (tools appear as `caldav_*`).
- No plaintext secrets in Git; credentials follow the established 1Password -> ExternalSecret -> Secret path.
- Preserve the cluster default-deny posture with a narrow, label-based netpol pair authorized at both ends (Cilium requires both source and destination to allow a flow).
- No change to Radicale or its existing clients (forward-auth flow, iOS Basic clients, webcal).
- Supply chain: digest-pinned image (AGENTS.md rule 4).
- Hardening consistent with the sagemath MCPServer pattern: gvisor, non-root uid 1000, read-only root filesystem, dropped capabilities, seccomp RuntimeDefault, no service-account token.
- Reversibility: removal must be a small, reviewable change.

## Scope

In scope: a new `MCPServer` `caldav` plus its egress CiliumNetworkPolicy in one new file `kube/deploy/apps/toolhive/mcp/caldav.yaml`; a new namespace-scoped CiliumNetworkPolicy in `kube/deploy/apps/radicale/app/netpol.yaml` — the destination-side ingress half of the caldav-radicale policy pair, required for the connection to work under Cilium's both-ends authorization (Context) and additive with zero wiring, because the `radicale-app` Kustomization's app directory has no `kustomization.yaml` and kustomize-controller auto-generates one; two new template entries in `kube/deploy/apps/toolhive/mcp/es.yaml`; the 1Password prerequisite fields `CALDAV_USERNAME` and `CALDAV_PASSWORD` on item "ToolHive - biohazard".

Out of scope: any change to Radicale's configuration or existing network paths — auth type, gateway routes, EnvoyExtensionPolicy, HelmRelease values, or the behavior of any existing network path (the destination-side netpol above is additive and grants one new ingress path only); the `MCPServerEntry` remote variants; VirtualMCPServer/MCPGroup configuration; a Renovate custom manager for `MCPServer` images (suggested as follow-up, not implemented); `CALDAV_ALLOW_TOOLS` tuning (the default 22-tool surface ships; the escape hatch is documented).

## Considered Options

1. Gateway route + authentik forward-auth from caldav-mcp.
2. Switch Radicale auth to `htpasswd` with a dedicated MCP user.
3. Bearer token (`CALDAV_TOKEN`) against Radicale.
4. `MCPServerEntry` remote entry pointing at the gateway route.
5. Operator-managed stdio `MCPServer` connecting directly to the in-cluster Radicale Service with Basic auth and a minimal Cilium policy pair (source egress + destination-side ingress). **(Chosen.)**

## Decision

We will deploy caldav-mcp as an operator-managed stdio `MCPServer` named `caldav` in namespace `mcp` (groupRef `mcp`), connecting directly to the in-cluster Radicale Service with Basic auth over plain HTTP, guarded by a narrow Cilium network policy pair: an egress CNP in namespace `mcp` and a destination-side ingress CNP in namespace `radicale`.

**1. `MCPServer` `caldav` (new file `kube/deploy/apps/toolhive/mcp/caldav.yaml`).**

- Image: `ghcr.io/ni-c/caldav-mcp:0.2.2@sha256:b3e52c5687d82808edb5f3e16393a29cd07287f057b3df5651b7e54f3106766c` — digest-pinned, multi-arch.
- `transport: stdio`; `groupRef.name: mcp`.
- Env: `CALDAV_URL: http://radicale.radicale.svc.cluster.local` (the Service, port 80 -> targetPort 8080) and `CALDAV_ALLOW_PLAINTEXT: "true"` — required because a plain `http://` URL to a non-loopback host is otherwise refused (README); justified by AGENTS.md Network Policies rule 5 (Rationale). The manifest also sets `CALDAV_TIMEZONE` to `Asia/Singapore`.
- Credentials via `spec.secrets`: `{name: toolhive-secrets, key: CALDAV_USERNAME}` and `{name: toolhive-secrets, key: CALDAV_PASSWORD}`, injected as same-named env vars (`targetEnvName` defaults to the key).
- `podTemplateSpec` hardening mirroring sagemath: `runtimeClassName: gvisor`; `automountServiceAccountToken: false`; `enableServiceLinks: false`; pod security context `runAsNonRoot: true`, `runAsUser`/`runAsGroup`/`fsGroup: 1000` (the image's `node` user), `seccompProfile: RuntimeDefault`; container security context `privileged: false`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true` (the image never writes to the filesystem), `capabilities.drop: [ALL]`, `seccompProfile: RuntimeDefault`. No writable volume is needed.
- `resourceOverrides.proxyDeployment.podTemplateMetadataOverrides.labels`: `egress.home.arpa/apiserver: allow` (the proxy-runner attaches to the StatefulSet through the API server, same as sagemath) and `ingress.internal/toolhive: allow` (opts the proxy pod into the clusterwide `toolhive-vmcp-mcp-ingress-in-cluster` CCNP, same as sagemath).

**2. Egress CNP (same file).** One dedicated CiliumNetworkPolicy allows egress from the caldav StatefulSet pods to the radicale pods on TCP 8080 only:

- `endpointSelector`: `app: caldav` + `toolhive: "true"` — the labels the proxy-runner guarantees on the StatefulSet pod template (Context). The selector cannot match the proxy pod, which the operator labels `app: mcpserver` + `app.kubernetes.io/instance: caldav`; only the StatefulSet pods carry `app: caldav` + `toolhive: "true"`. Verify at runtime after merge; documented fallback selector `toolhive-name: caldav`.
- `toEndpoints`: `io.kubernetes.pod.namespace: radicale` + `app.kubernetes.io/name: radicale`.
- `toPorts`: TCP `8080` — the pod/container target port, per the cross-namespace netpol convention (openclaw -> sit-ics-go precedent).

This is the egress half of the caldav-radicale netpol pair; the ingress half is item 3. Both halves are required: Cilium authorizes a flow only when the source allows egress AND the destination allows ingress.

**3. Destination-side ingress CNP (new file `kube/deploy/apps/radicale/app/netpol.yaml`).** A namespace-scoped CiliumNetworkPolicy named `radicale` (namespace `radicale`) is the ingress half of the pair:

- `endpointSelector: {}` — selects every pod in the namespace (the namespace default-deny convention; same shape as the trilium and sit-ics-go app netpols).
- Exactly one ingress rule: `fromEndpoints` `io.kubernetes.pod.namespace: mcp` + `app: caldav` + `toolhive: "true"` — the caldav StatefulSet pods are the only permitted source — with `toPorts` TCP `8080` (pod target port; the Radicale Service maps 80 -> 8080).
- No egress section, deliberately: Radicale's egress stays unrestricted (restricting it would be an out-of-scope behavior change, AGENTS.md rule 13); kube-dns egress comes from the clusterwide `cluster-default-kube-dns-egress` CCNP, and shared DNS rules are not duplicated per namespace (.agents/networking.md).
- Pickup with zero wiring: the `radicale-app` Kustomization reconciles `./kube/deploy/apps/radicale/app`, which has no `kustomization.yaml`, so kustomize-controller auto-generates one from every YAML file in the directory (same mechanism as the mcp directory, ADR-0002).
- Pattern precedent: this is the destination-owned pattern for app->app cross-namespace access — openclaw->trilium and openclaw->sit-ics-go each pair a source egress rule (`kube/deploy/apps/openclaw/app/netpol.yaml`) with a destination-side ingress allow in the destination app's netpol file (`kube/deploy/apps/trilium/app/netpol.yaml`, `kube/deploy/apps/sit-ics-go/app/netpol.yaml`, each selecting `io.kubernetes.pod.namespace: openclaw`).

**4. Secrets (`kube/deploy/apps/toolhive/mcp/es.yaml` extension).** The existing ExternalSecret `toolhive-secrets` gains two template entries: `CALDAV_USERNAME: '{{ .CALDAV_USERNAME }}'` and `CALDAV_PASSWORD: '{{ .CALDAV_PASSWORD }}'`, sourced from 1Password fields of the same names on item "ToolHive - biohazard". The fields must use identifier-safe names (no dashes) because the ESO Go template maps them as `{{ .FIELD }}`. Documented prerequisite (accepted risk, ADR-0002 pattern): the two fields must exist before the ExternalSecret template references them, or the whole `toolhive-secrets` sync fails.

**5. Exposure and tool names.** The operator creates Service `mcp-caldav-proxy` (proxyPort 8080); the stdio MCP surface is at `http://mcp-caldav-proxy.mcp.svc.cluster.local:8080/mcp`. The VirtualMCPServer discovers group members via `groupRef` automatically, and the existing prefix aggregation exposes the tools as `caldav_*`. No HTTPRoute change: caldav-mcp gets no external exposure.

**6. No change to Radicale configuration or existing network paths.** The `http_x_remote_user` trust property (Context item 5) is a property of the EXISTING Radicale configuration. This record does not modify Radicale's auth type, gateway routes, EnvoyExtensionPolicy, or HelmRelease values, and no existing network path changes: the envoy/forward-auth ingress path stays governed by the existing clusterwide CCNP and HTTPRoute/SecurityPolicy. The only Radicale-side addition is the additive netpol file (item 3), which grants one new ingress path. The policy pair is the effective security boundary: only the caldav StatefulSet pods may reach the Radicale pods on TCP 8080, in addition to the pre-existing envoy-internal gateway path.

## Rationale

- The owner's request names both halves — a stdio ToolHive deployment and a connection to the existing Radicale. caldav-mcp is stdio-only, so the operator-managed `MCPServer` is the native abstraction, and sagemath is the in-repo precedent for its hardening and proxy-pod labels.
- Direct in-cluster connection is the only auth path that works: caldav-mcp supports only Basic/Bearer headers; Radicale accepts Basic in-cluster via the `http_x_remote_user` fallback (Context item 5) and has no bearer support; forward-auth is a browser session-cookie flow a stdio server cannot perform. The MCP user's credentials authenticate as that user under `owner_only` rights.
- Plain HTTP is acceptable here because AGENTS.md Network Policies rule 5 exempts intra-cluster traffic from TLS: all cluster nodes sit on a single flat L2 VLAN that contains only cluster nodes, the firewall filters at the VLAN boundary, and Cilium-enforced netpols are the first line of defence. `CALDAV_ALLOW_PLAINTEXT=true` is the documented opt-in for non-loopback `http://` URLs.
- The policy pair is the smallest possible allowance: one source (caldav StatefulSet pods), one destination (radicale pods), one port (TCP 8080), authorized at both ends. The destination-side half is required, not optional: Cilium authorizes a flow only when both ends allow it, and the Radicale pods' ingress is locked to the envoy-internal gateway by the clusterwide `ingress-from-envoy-internal` CCNP, so an egress-only policy could never deliver traffic. The `mcp` namespace default-deny posture is untouched; VMCP<->proxy<->StatefulSet traffic stays covered by `toolhive-mcp-allow`.
- The destination-side file follows the repo's established destination-owned pattern for app->app cross-namespace access (openclaw->trilium, openclaw->sit-ics-go): the source app carries the egress rule, the destination app carries the ingress allow in its own netpol file. Placing the ingress half in `kube/deploy/apps/radicale/app/netpol.yaml` keeps the boundary with the resource it protects.
- Credentials follow the established 1Password -> ExternalSecret -> `toolhive-secrets` -> `spec.secrets` path (trilium/mindwtr precedent); no plaintext in Git, and the operator injects them into the workload container only.
- The image's properties (uid 1000, no filesystem writes, package-manager tooling removed) make the sagemath-style hardening cost-free: read-only root filesystem, dropped capabilities, gvisor, no service-account token.
- Reversible: the deployment is one `MCPServer` CR, two CNPs (one in the mcp directory, one in the radicale app directory), two `es.yaml` template lines, and two 1Password fields; removing it is a delete of the CR and the two policy resources, with no effect on the other group members or on Radicale's existing paths.

## Consequences

Positive:

- Calendar tools become available to every AI assistant consuming VirtualMCPServer `mcp` as `caldav_*` tools, via the existing prefix aggregation. No new namespace and no wiring changes (the mcp directory uses an auto-generated kustomization).
- Secrets follow the existing 1Password -> ExternalSecret -> Secret path; no plaintext credentials in Git.
- Default-deny is preserved at both ends: the caldav workloads reach exactly one destination (the radicale pods) on exactly one port, and the Radicale pods' ingress remains restricted to the union of the pre-existing envoy-internal gateway path and this one new source. Nothing else changes for the `mcp` namespace.
- Radicale and its existing clients are untouched: the forward-auth flow, iOS Basic clients, and webcal behavior do not change; the destination-side netpol is additive and grants one new ingress path only.

Negative or accepted risks:

- **ExternalSecret failure coupling (accepted risk, ADR-0002 pattern).** ESO templating fails the entire `toolhive-secrets` sync if the two 1Password fields `CALDAV_USERNAME` / `CALDAV_PASSWORD` are missing. Existing keys keep working from the last successful sync, but the PR must list the 1Password fields as a merge prerequisite.
- **Radicale accepts any Basic password.** Under `http_x_remote_user`, Radicale authenticates in-cluster Basic requests as whatever username is sent, with any password (Context item 5). This is a pre-existing property of the deployed Radicale configuration, not introduced by this change. The fallback is reachable only from pods that network policy permits to reach the Radicale pods: before this change, only the envoy-internal gateway path; after this change, also the caldav StatefulSet pods on TCP 8080, via the policy pair. This change adds exactly one permitted source and does not widen the property itself. If the cluster ever needs real password auth for MCP clients, the path is a future change to Radicale's auth (or a sidecar/proxy in front of it) — explicitly out of scope here.
- **Plaintext HTTP intra-cluster.** Credentials and calendar data travel unencrypted between the caldav pod and the radicale pod. This is explicitly waived by AGENTS.md Network Policies rule 5 for intra-cluster traffic (flat L2 node VLAN, firewall at the VLAN boundary, Cilium netpols first line of defence).
- **Full 22-tool surface includes writes.** The default tool set includes write tools. Rights are `owner_only` (the MCP user touches only its own collections) and the policy pair limits who can reach Radicale. `CALDAV_ALLOW_TOOLS=essential` (curated seven tools) is the documented hardening escape hatch if the owner later prefers a read-mostly surface.
- **Proxy pod needs API-server egress.** The stdio bridge attaches through the Kubernetes API server (SPDY), so the proxy pod carries `egress.home.arpa/apiserver: allow` (same as sagemath). The workload pod itself has `automountServiceAccountToken: false` and needs no API-server access.

Neutral or operational:

- Credential rotation is a 1Password edit plus an ESO refresh, with no Git change. Operator-managed workloads roll via the operator's RunConfig/checksum mechanism; Reloader semantics for operator-managed workloads were not verified here and are not claimed.
- Renovate does not currently track `MCPServer` `spec.image` with a custom manager, so the caldav-mcp digest is bumped manually (or a follow-up custom manager is added — see Follow-Ups).
- caldav-mcp starts without credentials and lists its tools; if the two secret keys were missing, tool calls would fail with setup instructions rather than crashing the workload.
- The new namespace CNP also establishes the namespace default-deny ingress convention for the `radicale` namespace (`endpointSelector: {}` — same posture as trilium/sit-ics-go/openclaw), which changes nothing for the current single-pod namespace: the pod's ingress posture becomes the union of the existing clusterwide envoy rule and the one new caldav rule.
- The ingress-only CNP deliberately leaves Radicale's egress unrestricted (AGENTS.md rule 13): restricting egress would be an out-of-scope behavior change, and kube-dns egress is already granted by the clusterwide `cluster-default-kube-dns-egress` CCNP.

## Pros and Cons of the Options

### 1. Gateway route + authentik forward-auth from caldav-mcp

- Pros: reuses the existing external auth path; no in-cluster Basic fallback needed.
- Cons: authentik's envoy forward-auth is a session-cookie/OAuth flow for browsers. caldav-mcp supports only Basic/Bearer headers and cannot send custom headers, so it cannot complete or maintain that flow.
- Rejected: technically impossible with caldav-mcp's auth surface.

### 2. Switch Radicale auth to htpasswd with a dedicated MCP user

- Pros: real password auth; caldav-mcp's Basic auth would then be meaningful end to end.
- Cons: Radicale supports one auth type at a time; switching breaks the existing forward-auth flow for all current clients (iOS CalDAV apps, web). Violates AGENTS.md rule 13 (preserve existing behavior; keep changes in scope).
- Rejected: breaks existing clients for a gain this decision does not require.

### 3. Bearer token (CALDAV_TOKEN) against Radicale

- Pros: token-based auth with no password in the request.
- Cons: Radicale has no bearer-token auth (verified against v3.9.3 sources, Context item 5).
- Rejected: the backend does not support it.

### 4. MCPServerEntry remote entry pointing at the gateway route

- Pros: zero operator-managed workloads; matches the ADR-0002 remote pattern.
- Cons: same forward-auth impossibility as option 1; the entry would still face the `X-Remote-User`/Basic constraint at the gateway. Also not a stdio deployment as the owner requested.
- Rejected: fails the auth requirement and the requested deployment model.

### 5. Operator-managed stdio MCPServer -> in-cluster Radicale Service, Basic auth, minimal policy pair (chosen)

- Pros: native stdio support via the operator; uses exactly the auth Radicale accepts in-cluster; reuses the sagemath hardening and proxy-pod label pattern; a narrow policy pair that satisfies Cilium's both-ends authorization and follows the destination-owned pattern; fully reversible.
- Cons: relies on Radicale's any-password Basic property (mitigated by the policy pair, which admits exactly one new source); plaintext HTTP intra-cluster (waived by repo policy for intra-cluster traffic); two policies to maintain instead of one, and the destination-side file lives in the radicale app directory — a conscious, documented scope widening that is required for the connection to work; manual digest bumps until a Renovate manager exists.
- Chosen: the only option that satisfies every decision driver.

## Links

Upstream sources (verified 2026-12-16):

- caldav-mcp README and config table (env vars, Basic/Bearer auth, `CALDAV_ALLOW_PLAINTEXT`, `CALDAV_ALLOW_TOOLS`): https://github.com/ni-c/caldav-mcp
- caldav-mcp v0.2.2 image digest (re-verified via the GHCR API): `ghcr.io/ni-c/caldav-mcp:0.2.2@sha256:b3e52c5687d82808edb5f3e16393a29cd07287f057b3df5651b7e54f3106766c`
- Radicale v3.9.3 auth sources: https://github.com/Kozea/Radicale — `radicale/app/__init__.py` (Basic fallback under `http_x_remote_user`), `auth/http_x_remote_user.py`, `auth/none.py` (`_login` returns the username without a password check)
- ToolHive operator v0.63.0: https://github.com/stacklok/toolhive — `docs/operator/mcpserver-workloads.md` (proxy Deployment + StatefulSet topology, stdio attach), `cmd/thv-operator` sources

Repository references:

- MCPServer precedent: `kube/deploy/apps/toolhive/mcp/sagemath.yaml`
- Remote-entry and FQDN-netpol patterns: `kube/deploy/apps/toolhive/mcp/firecrawl.yaml`
- VMCP netpol topology: `kube/deploy/apps/toolhive/mcp/netpol.yaml` (`mcp`, `toolhive-mcp-allow`, `toolhive-vmcp-mcp-ingress-in-cluster`)
- Cross-namespace netpol port convention: `kube/deploy/apps/openclaw/app/netpol.yaml` (sit-ics-go, container port 42748)
- Destination-owned netpol pattern: `kube/deploy/apps/trilium/app/netpol.yaml`, `kube/deploy/apps/sit-ics-go/app/netpol.yaml` (destination-side ingress for openclaw)
- Destination-side ingress half of the pair: `kube/deploy/apps/radicale/app/netpol.yaml`
- Clusterwide envoy ingress lock: `kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml` (`ingress-from-envoy-internal` CCNP)
- ExternalSecret: `kube/deploy/apps/toolhive/mcp/es.yaml`
- Kustomization and VMCP: `kube/deploy/apps/toolhive/ks.yaml` (`toolhive-mcp`), `kube/deploy/apps/toolhive/mcp/mcp.yaml`, `kube/deploy/apps/toolhive/mcp/httproute.yaml`
- Radicale: `kube/deploy/apps/radicale/app/hr.yaml` (Service 80 -> 8080, image 3.9.3), `kube/deploy/apps/radicale/app/es.yaml` (`http_x_remote_user`, `owner_only`), `kube/deploy/apps/radicale/app/envoyextensionpolicy.yaml` (Authorization-required Lua filter), `kube/deploy/apps/radicale/ks.yaml` (AUTH_ROUTE/AUTH_HEADER substitution)
- Forward-auth component: `kube/deploy/core/ingress/envoy-gateway/forward-auth/securitypolicy.yaml`
- Governance: `AGENTS.md` (Network Policies 1-5, rules 4 and 13), `.agents/security.md`

Related ADRs:

- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) — documents the ToolHive MCP topology, the auto-generated mcp-directory kustomization, and the ExternalSecret failure-coupling accepted risk this record reuses. Unchanged.
- [ADR-0006](0006-host-mindwtr-mcp-in-mindwtr-helmrelease.md) — moved mindwtr off the operator-managed MCPServer to an MCPServerEntry; sagemath remains the only operator-managed MCPServer precedent. Unchanged.
- ADR-0001 (gVisor, co-located at `kube/deploy/core/runtime/gvisor/`) — unaffected; the caldav workload uses the same gvisor runtime class.

## Follow-Ups

- 1Password prerequisite (before merge): create fields `CALDAV_USERNAME` and `CALDAV_PASSWORD` on item "ToolHive - biohazard". Names must be identifier-safe (no dashes) because the ESO Go template maps them as `{{ .FIELD }}`.
- Runtime verification checklist after merge (owner/lead with cluster access):
  1. MCPServer `caldav` reports Ready; the operator created Deployment `caldav`, Service `mcp-caldav-proxy`, and StatefulSet `caldav`.
  2. The proxy pod attaches to the StatefulSet (API-server attach works; the apiserver egress label is honoured).
  3. VirtualMCPServer `mcp` lists `caldav_*` tools (prefix aggregation).
  4. Confirm the StatefulSet pod labels match the egress CNP `endpointSelector` (`app: caldav` + `toolhive: "true"`); if not, apply the documented fallback selector `toolhive-name: caldav`.
  5. Confirm the same labels satisfy the ingress CNP `fromEndpoints` in `kube/deploy/apps/radicale/app/netpol.yaml` (`io.kubernetes.pod.namespace: mcp` + `app: caldav` + `toolhive: "true"`).
  6. One CalDAV call succeeds end to end (e.g. a listing call) — proves both halves of the policy pair.
  7. Existing Radicale clients are unaffected: the envoy/forward-auth path, iOS Basic clients, and webcal behavior still work.
- Renovate: `MCPServer` `spec.image` is not currently tracked by a custom manager; consider adding one in a follow-up (not implemented here).
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/toolhive/mcp/caldav.yaml`, `kube/deploy/apps/toolhive/mcp/es.yaml`, and `kube/deploy/apps/radicale/app/netpol.yaml`).
- No follow-up ADR is expected unless the auth model or the deployment model changes; any such change would amend or supersede this record via a new ADR.
