# ADR-0008: Route Paca Natively via Envoy Gateway and Remove the Caddy Gateway, with a Rootless API and Enforced gvisor Sandboxes

## Status

Accepted

## Date

2026-12-20

## Deciders

Repo owner (JJGadgets / jj) directed this rework; an agent implemented it per AGENTS.md. This record documents the decision for traceability. Verbatim mandate:

"/manager migrate the caddy rules to native httproute rules, and remove caddy. remove the advancedMounts for tmp (which automatically mounts the persistence to `/{persistence name}` so /tmp in this case) in all pods. override entrypoint for the main paca app to allow full rootless usage of it, since fsGroupChangePolicy already handles the chowns. enforce that spawned sandboxes must use gvisor, everything else can use userns isolation via hostUsers=false. use full FQDN instead of relying on ndots expansion."

Answers to the five planning questions (verbatim selections):

1. Sandbox isolation mechanism: "MutatingAdmissionPolicy to mutate all sandbox pods, ValidatingAdmissionPolicy to validate that no sandbox pods are allowed to be created without the mutated runtime class (VAP runs after MAP)"
2. /storage routing and its core changes: "Approve both; primary HTTPRouteFilter"
3. Sandbox plugin bundles (PACA_GATEWAY_URL): "Remove it; accept the limitation"
4. 10MB request body limit: "Drop it"
5. DNS ndots: "Keep ndots:1 + full FQDNs"

## Context

ADR-0007 (2026-12-19) deployed Paca v0.23.0 on bjw-s app-template 5.0.1 as six controllers (api, web, realtime, agent-runner, gateway, valkey) and retained the upstream Caddy gateway (decision 6) because its routing table — prefix strips (/ws, /storage), mid-path WebSocket wildcards (/environments/*/terminal/ws, /environments/*/stats/ws), a SigV4 Host rewrite for /storage, an internal :8080 plugin-bundle port, and a 10MB request-body limit with a /storage exemption — was judged inexpressible in Gateway API. The Caddyfile is copied verbatim from upstream v0.23.0 into app/config/ and hand-synced on every version bump (an accepted ADR-0007 negative). The paca-api image ran as root: its entrypoint chowned the plugin directories, then su-exec dropped to the app user; ADR-0007 recorded "runAsNonRoot is not viable" and left sandbox pods without a runtimeClass — the gvisor hardening that ADR-0001 provides was explicitly deferred as "a possible future hardening, not a decision here".

The owner then issued the mandate quoted in Deciders. A planning phase verified every load-bearing claim against the repository, upstream paca v0.23.0 source, the live ghcr image layers, Envoy Gateway v1.9.3 source, Gateway API v1.6.1, Kubernetes source, and an actual app-template 5.0.1 render (2026-12-19/20; see Links). The decisive finding: ADR-0007 decision 6's premise ("HTTPRoute cannot express the gateway's routing") no longer holds — every capability is now expressible natively, or the owner dropped the requirement. Facts verified before deciding:

1. Envoy Gateway v1.9.3 (the pin in kube/deploy/core/ingress/envoy-gateway/app/chart.yaml; Gateway API v1.6.1 CRDs) supports Exact/PathPrefix/RegularExpression path matches, the URLRewrite filter (ReplacePrefixMatch with an empty replacement is spec-valid), ResponseHeaderModifier, and WebSocket passthrough with zero configuration; the internal BackendTrafficPolicy already runs requestTimeout 0s (gateways/internal.yaml).
2. RequestHeaderModifier explicitly rejects the Host header (Envoy Gateway filters.go:495-499). A Host rewrite therefore needs URLRewrite.hostname — which forbids ports — or the Envoy Gateway HTTPRouteFilter extension (gateway.envoyproxy.io/v1alpha1, hostname.type PathRegex). The extension's substitution validation allows ':' but its runtime behavior with a ported host is UNVERIFIED offline; a pre-merge live smoke test is mandatory. Repo precedent for the extension: the custom-error-page HTTPRouteFilter in gateways/common.yaml.
3. The api signs presigned storage URLs against STORAGE_ENDPOINT, whose host carries :6953 (the AWS SDK includes non-default ports in the SigV4 canonical host), so the Host forwarded to RGW must equal STORAGE_ENDPOINT. Caddy achieved this with header_up Host {$STORAGE_UPSTREAM}.
4. Reaching RGW from the gateway data plane needs two things that do not exist today: a ReferenceGrant in ns rook-ceph authorizing the cross-namespace backendRef (Gateway API; authentik precedent kube/deploy/apps/authentik/app/referencegrant.yaml), and the s3.home.arpa/store opt-in label on envoy pods, because the rook-ceph CCNP ceph-rgw-${CLUSTER_NAME} only admits sources labelled s3.home.arpa/store: rgw-${CLUSTER_NAME}. The envoy-internal CNP ALREADY carries envoy->RGW egress allowances (rook_object_store service selector plus rgw endpoints on :6953/:8080) — the design intent exists; the label is the missing opt-in. Gateway spec.infrastructure.labels is the cluster-native way to label the gateway data-plane pods (the Envoy Gateway translator maps them to pod labels; effect is a one-time gateway pod roll).
5. paca-api v0.23.0 serves GET /api/v1/plugin-assets/{frontend|mcp|skills}/{name}/* in BOTH PLUGINS_STORE modes (router.go:1339-1341; store_local.go:116-151, with .wasm content type and Caddy-parity cache headers), so plugin assets route natively through the api; the web SPA consumes them (apps/web/src/lib/plugins/loader.tsx). The internal :8080 bundle port dies with Caddy.
6. PACA_GATEWAY_URL (fed to sandbox MCP plugin loading; apps/mcp/src/plugin-loader.ts:285 resolves /plugins-mcp/* against it) has no in-cluster server once Caddy is gone: sandbox egress reaches only paca-api:8080 (sandbox/netpol.yaml), the api does not serve /plugins-mcp/*, and envoy is blocked for sandboxes by the RFC1918 egress exception with no matching rule.
7. agent-runner's entire public surface is /agent-bridge/ws + /environments/{id}/{terminal,stats}/ws (acpbridge/server.go:121-131); every api environment route lives under /api/v1, and there is no top-level /environments SPA route (the TanStack tree nests environments under /projects/$projectId/environments) — one PathPrefix /environments -> agent-runner safely replaces both Caddy wildcards. The api owns all /.well-known paths (Caddy matched /.well-known/oauth-*), so PathPrefix /.well-known -> api is safe and broader.
8. The paca-api image's app user is verified from the shipped image layers (ghcr.io/paca-ai/paca-api:0.23.0@sha256:3bf3e515... — the exact hr.yaml pin): /etc/passwd "app:x:100:101" => uid 100, gid 101. The image entrypoint (services/api/docker-entrypoint.sh) only mkdir/chmod/chowns the four plugin directories and execs su-exec app:app /app/api "$@"; DB migrations run in-binary (bootstrap/app.go:179-185), not in the entrypoint, and there is no entrypoint DB wait. The entrypoint is therefore overridable with command: ["/app/api"] at full argv parity, and su-exec — the only reason for the root phase and the missing capabilities.drop — disappears with it.
9. SUBPATH first-boot ownership gap (found during planning, evidence-backed): kubelet applies fsGroup at volume SetUpAt (pkg/volume/volume_linux.go:149-185) but auto-creates subPath directories later at container setup as root:root (pkg/kubelet/kubelet_pods.go:342-358). On a fresh PVC the four plugin subPath mounts would be root:root and the rootless api (uid 100) could not write them until a pod restart. Mounting the whole PVC once avoids the gap: the api MkdirAll's its own subdirectories (store_local.go, os.MkdirAll 0755).
10. app-template 5.0.1 renders a persistence entry WITHOUT advancedMounts at /<identifier> in every controller (charts/common _volumeMounts.tpl, default mountPath /%v; render-proven: tmp -> /tmp on all five surviving controllers). plugins and valkey-data keep their advancedMounts (non-default paths).
11. agent-runner has no runtimeClass knob (zero matches in upstream source — it builds sandbox pod specs itself), and the cluster has no admission policy engine (Kyverno archived/commented-out; no gatekeeper; PSA does not inspect runtimeClass). MutatingAdmissionPolicy and ValidatingAdmissionPolicy are built into the API server (no components to deploy); the cluster runs Kubernetes v1.35.4 (kube/clusters/biohazard/talos/talconfig.yaml). The gvisor RuntimeClass exists (kube/deploy/core/runtime/gvisor/app/runtimeclass.yaml; handler runsc-kvm; the baremetal nodeSelector is injected by the API server).
12. TRUSTED_PROXY_HOPS counts XFF-appending hops (config.go:132-138); only envoy-internal appends once Caddy is gone. The kubelet default ndots:5 makes 4-dot FQDNs try search paths first (wasted NXDOMAIN queries); the scaffold's ndots:1 tries the absolute name first.

## Decision Drivers

- Owner mandate (verbatim in Deciders): native HTTPRoute rules; remove Caddy; tmp auto-mount; rootless api; gvisor-enforced sandboxes with userns isolation elsewhere; full FQDNs.
- Remove the hand-synced Caddyfile (ADR-0007 negative: the repo syncs it by hand from upstream on every version bump).
- Cluster standard: envoy-internal HTTPRoutes are the repo's ingress pattern; Gateway API native routing over an app-private reverse proxy.
- Security / defense in depth: rootless api, user-namespace isolation everywhere, enforced sandbox runtime, capabilities dropped.
- Correctness: SigV4 stays valid for /storage; WebSocket routes keep zero-config passthrough; plugin assets keep Caddy-parity content types and cache headers.
- Backup compatibility: the plugins PVC layout must stay VolSync restic-compatible (no migration).
- No new components: admission policies are API-server built-ins; no Kyverno/gatekeeper revival (AGENTS.md rule 13).
- Minimal blast radius: only the two owner-approved core changes; everything else is app-scoped and reversible.

## Scope

In scope: the routing topology (HTTPRoute rule set plus its netpol label moves), Caddy removal (controller, Service, Caddyfile ConfigMap, volumes), native /storage routing (ReferenceGrant, envoy infrastructure label, HTTPRouteFilter, documented fallback), the rootless api (command override, uid/gid, fsGroup, whole-PVC mount), tmp auto-mount, hostUsers: false, sandbox gvisor enforcement (MutatingAdmissionPolicy + ValidatingAdmissionPolicy), PACA_GATEWAY_URL removal and the accepted MCP-plugin limitation, the dropped request-body limit, and the DNS/proxy-trust changes (FQDN table, TRUSTED_PROXY_HOPS, ndots).

Out of scope: chart choice and pin (ADR-0007 decision 1), the paca version and image digests (decision 2), RGW storage via ObjectBucketClaim (decision 3), the valkey shape (decision 5), the paca-sandbox namespace shape, PSA labels and RBAC (decision 7), secret composition (decision 8), the dedicated CNPG cluster pg-paca and the auth model (decision 10), the envoy-internal Gateway/ClientTrafficPolicy/BackendTrafficPolicy themselves, and any other app.

## Considered Options

1. Keep the Caddy gateway controller (ADR-0007 decision 6 status quo).
2. Express all routing as native Envoy Gateway HTTPRoutes; remove Caddy. **(Chosen.)**
3. /storage Host rewrite mechanism: app-owned HTTPRouteFilter paca-storage with urlRewrite.hostname.type PathRegex. **(Chosen — owner-approved primary.)**
4. /storage Host rewrite fallback: a port-80->6953 Service in rook-ceph plus the core URLRewrite filter's hostname (portless by spec). **(Documented fallback — activates only if the primary fails the pre-merge smoke gate.)**
5. /storage reachability core changes: ReferenceGrant in ns rook-ceph + s3.home.arpa/store label on the envoy-internal data-plane pods via Gateway spec.infrastructure.labels. **(Chosen — owner approved both.)**
6. Plugin asset serving: HTTPRoute -> api /api/v1/plugin-assets (works in both PLUGINS_STORE modes). **(Chosen.)** Alternatives: keep Caddy file_server (dies with Caddy); a sidecar static server (new component, rejected).
7. Sandbox plugin bundles (PACA_GATEWAY_URL): remove it and accept the MCP-plugin-in-conversation limitation. **(Chosen — owner.)** Alternative: keep some in-cluster bundle-serving path (rejected by owner).
8. 10MB request body limit: drop it. **(Chosen — owner.)** Alternatives: BackendTrafficPolicy requestBuffer (route/gateway-wide and WebSocket-incompatible, rejected); keep Caddy (rejected).
9. /environments and /.well-known matching: single PathPrefix rules. **(Chosen — planner default.)** Alternative: RegularExpression wildcards mirroring the Caddyfile (considered; unnecessary — no api-route or SPA-route collision exists).
10. api user: rootless uid 100/gid 101 via command override + fsGroup. **(Chosen — mandate.)** Alternatives: keep root + su-exec (rejected); PSA restricted for ns paca (impossible — web/agent-runner/realtime/valkey still run as root).
11. Plugin directory mounting: whole-PVC mount at /paca-plugins. **(Chosen.)** Alternatives: keep the four subPath mounts (rejected — first-boot ownership gap); an initContainer chown (rejected — extra surface for a problem the whole-PVC mount already solves).
12. tmp persistence: auto-mount at /<identifier> (advancedMounts removed). **(Chosen — mandate.)** Alternative: keep advancedMounts (rejected).
13. hostUsers: false on all controllers. **(Chosen — mandate.)** Alternative: hostUsers true (rejected).
14. Sandbox gvisor enforcement: MutatingAdmissionPolicy + ValidatingAdmissionPolicy. **(Chosen — owner design.)** Alternatives: an upstream agent-runner runtimeClass knob (no knob exists; upstream timeline); Kyverno or gatekeeper (absent/archived); PSA (cannot enforce runtimeClass); status quo (rejected — the mandate requires enforcement).
15. DNS names and proxy trust: full FQDNs everywhere + TRUSTED_PROXY_HOPS 1 + keep ndots:1. **(Chosen — owner on ndots.)** Alternatives: drop the dnsConfig (rejected — kubelet default ndots:5 wastes search-path queries on 4-dot names); keep short names (rejected — mandate).

## Decision

We rework the Paca deployment with the following decisions:

1. **Replace the Caddy gateway with one native HTTPRoute on envoy-internal (12 ordered rules).** The HTTPRoute keeps identifier paca, hostname ${APP_DNS_PACA}, and parentRefs (envoy-internal, sectionName internal); backendRefs now point directly at the four controllers (api, web, realtime, agent-runner) and at the cross-namespace RGW Service. Gateway API evaluates rules in order and the first full match wins, so the order is load-bearing. The Caddyfile's routing table maps to:

   1. /agent-bridge/ws — Exact — agent-runner. The only public agent-runner route; Exact keeps /agent-bridge/status/* and /agent-bridge/disconnect/* internal, exactly as the Caddyfile does.
   2. /environments — PathPrefix — agent-runner. Replaces both Caddy wildcards (/environments/*/terminal/ws, /environments/*/stats/ws): agent-runner's entire public surface is those two WebSocket routes plus /agent-bridge/ws; api environment routes are all under /api/v1 and no top-level /environments SPA route exists, so the broad prefix cannot shadow anything (Context fact 7).
   3. /.well-known — PathPrefix — api. The api owns all .well-known paths; the Caddy pattern was /.well-known/oauth-* and the wider prefix is safe for the same ownership reason.
   4. /oauth/consent — Exact — web. The consent page is a web route; it must precede /oauth exactly as the Caddyfile's file order requires.
   5. /oauth — PathPrefix — api.
   6. /api — PathPrefix — api, forwarded as-is (no rewrite filter).
   7. /storage — PathPrefix — rook-ceph-rgw-${CLUSTER_NAME}:6953 in ns rook-ceph (cross-namespace backendRef), with the app-owned HTTPRouteFilter paca-storage rewriting Host and stripping the /storage prefix (decision 3).
   8. /plugins-mcp — PathPrefix — api, URLRewrite ReplacePrefixMatch "/plugins-mcp" -> "/api/v1/plugin-assets/mcp". Must precede /plugins.
   9. /plugins-skills — PathPrefix — api, ReplacePrefixMatch -> "/api/v1/plugin-assets/skills". Must precede /plugins.
   10. /plugins — PathPrefix — api, ReplacePrefixMatch -> "/api/v1/plugin-assets/frontend". Last of the three because PathPrefix /plugins also matches the mcp/skills prefixes.
   11. /ws — PathPrefix — realtime, URLRewrite ReplacePrefixMatch "/ws" -> "" (the Caddy handle_path stripped the prefix).
   12. Catch-all (no match) — web (SPA).

   WebSocket passthrough needs zero configuration (Gateway API semantics; the internal BackendTrafficPolicy requestTimeout is already 0s). Plugin assets route through the api in BOTH PLUGINS_STORE modes with .wasm content types and Caddy-parity cache headers (Context fact 5), so the local-store file_server blocks are unnecessary; the internal :8080 bundle port dies with Caddy. Security headers ride a YAML-anchored ResponseHeaderModifier filter repeated on every rule (X-Frame-Options DENY; X-Content-Type-Options nosniff; Referrer-Policy strict-origin-when-cross-origin; Permissions-Policy camera=(), microphone=(), geolocation=(); X-XSS-Protection 0) — the Caddyfile header block minus the -Server line, which the cluster-wide ClientTrafficPolicy already handles together with HSTS (gateways/internal.yaml lateResponseHeaders). The /mcp remote-MCP route stays unrouted because the mcp component ships disabled (ADR-0007); enabling it later is an independent decision needing its own rule and Service. Netpol label moves accompany the topology: ingress.home.arpa/envoy-internal: allow moves from the gateway pod to ALL FOUR backends (api, web, realtime, agent-runner — consumed by the CCNP ingress-from-envoy-internal); s3.home.arpa/store stays on api + agent-runner; the gateway pod disappears. The app CNP structure is unchanged (comment updates only).

2. **Remove the Caddy gateway controller, its Service, the Caddyfile ConfigMap, and the caddy-data volume.** app/config/ (Caddyfile + kustomization) and the gateway-config persistence entry are deleted; the gateway controller, its two Service ports (:80 public, :8080 internal bundles), and its pod labels go with it. The repo no longer hand-syncs the Caddyfile from upstream — the ADR-0007 negative is removed, and one controller, one Service, one ConfigMap, and one volume leave the deployment.

3. **Route /storage natively to RGW with a SigV4-valid Host rewrite.** The api signs presigned URLs against STORAGE_ENDPOINT, whose host carries :6953, so the forwarded Host must equal STORAGE_ENDPOINT (Context fact 3). PRIMARY (owner-approved): an app-owned HTTPRouteFilter paca-storage in ns paca with urlRewrite.hostname.type PathRegex (pattern ^/storage.*, substitution rook-ceph-rgw-${CLUSTER_NAME}.rook-ceph.svc.cluster.local:6953 — must equal STORAGE_ENDPOINT; the manifests carry a keep-in-sync comment because the two values drift silently) + urlRewrite.path ReplacePrefixMatch "" (strip /storage). RequestHeaderModifier cannot do this: it rejects the Host header (Context fact 2). REACHABILITY — two core changes, both owner-approved ("Approve both; primary HTTPRouteFilter"): (a) a ReferenceGrant in ns rook-ceph authorizing the cross-namespace backendRef — the Gateway API's namespaced, app-scoped permission object for exactly this, with the authentik precedent (kube/deploy/apps/authentik/app/referencegrant.yaml); (b) the s3.home.arpa/store: rgw-${CLUSTER_NAME} label on the envoy-internal gateway DATA-plane pods via Gateway spec.infrastructure.labels (the Envoy Gateway translator maps infrastructure labels to pod labels; one-time gateway pod roll). Rule-15 justification for both: the envoy-internal CNP already carries the envoy->RGW egress allowances (rook_object_store selector + rgw endpoints on :6953/:8080), so the label completes an intended pairing rather than adding a new policy, and s3.home.arpa/store IS the cluster-wide label-based opt-in pattern (destination-side CCNP exists; one label line opts a pod in); the ReferenceGrant changes no policy at all — it is an app-scoped permission object, not a core-component override. FALLBACK (documented, activates only if the primary fails the smoke gate): a port-80->6953 Service in rook-ceph plus the core URLRewrite filter's hostname — portless by spec, SigV4-valid by construction because no port appears anywhere in the signing/forwarding path; the implementer must keep STORAGE_ENDPOINT consistent with whichever mechanism is live. MANDATORY PRE-MERGE GATE: the PathRegex substitution with a ":6953" host passes validation but is runtime-UNVERIFIED offline (Context fact 2) — a live smoke test of the /storage SigV4 round trip is required before merge (Follow-Ups).

4. **Run paca-api rootless (uid 100, gid 101).** Evidence: the shipped image layers of the pinned ghcr.io/paca-ai/paca-api:0.23.0@sha256:3bf3e515... contain /etc/passwd "app:x:100:101" => uid 100, gid 101 (Context fact 8). The image entrypoint only mkdir/chmod/chowns the four plugin directories and execs su-exec app:app /app/api "$@"; migrations run in-binary (bootstrap/app.go:179-185) with no DB wait — so controllers.api command: ["/app/api"] keeps full argv parity with the image CMD (./api) and drops the root phase entirely. Pod securityContext: runAsNonRoot true, runAsUser 100, runAsGroup 101, fsGroup 101, fsGroupChangePolicy Always (merges with the default seccompProfile via defaultPodOptionsStrategy: merge); the container adds capabilities.drop [ALL] (su-exec is gone; the current hr.yaml comment "entrypoint runs as root... no capabilities.drop" becomes stale). readOnlyRootFilesystem stays true. This AMENDS ADR-0007 decision 9's "runAsNonRoot is not viable" for the api specifically — web, agent-runner, realtime, and valkey still run as root and ns paca stays PSA baseline. It also resolves the ADR-0007 Follow-Up "record the api image's app user uid/gid after first boot": verified from the image layers, no first-boot step needed.

5. **Mount the whole plugins PVC once at /paca-plugins; defeat the subPath first-boot gap.** The kubelet applies fsGroup at volume SetUpAt but auto-creates subPath directories later as root:root (Context fact 9) — on a fresh PVC the four subPath mounts would be root:root and the rootless api could not write them until a restart. Instead: an api-only advancedMount of the entire paca-plugins PVC at /paca-plugins (no subPath), with env pointing at the subdirectories (PLUGINS_WASM_DIR=/paca-plugins/backend, PLUGINS_FRONTEND_DIR=/paca-plugins/frontend, PLUGINS_MCP_DIR=/paca-plugins/mcp, PLUGINS_SKILLS_DIR=/paca-plugins/skills). The api MkdirAll's the subdirectories itself (store_local.go, os.MkdirAll 0755); after the fsGroup pass the PVC root is root:101 with g+rwx and setgid, so uid 100/gid 101 can mkdir from FIRST BOOT. The on-PVC layout is IDENTICAL (backend/frontend/mcp/skills), so VolSync restic backups and restores stay layout-compatible — no migration. The mover (uid 1000) still reads api-written 0644/0755 files via the other-bits. The gateway read mounts disappear with the gateway controller (decision 2).

6. **Remove tmp's advancedMounts; every controller gets the automatic /tmp mount.** app-template 5.0.1 renders a persistence entry without advancedMounts at /<identifier> in every controller (Context fact 10; render-proven: tmp -> /tmp on all five surviving controllers). The tmp entry keeps type emptyDir, medium Memory, sizeLimit 128Mi; only the advancedMounts block is removed. plugins and valkey-data keep their advancedMounts (non-default paths).

7. **Set hostUsers: false on all controllers.** User-namespace isolation for every paca workload (the scaffold internal-only pattern), per the mandate ("everything else can use userns isolation via hostUsers=false"). PSA baseline compatible — hostUsers is not PSS-controlled — and no container needs host users. Combined with the rootless api (decision 4), no paca controller runs as host root anymore.

8. **Enforce gvisor on sandbox pods with a MutatingAdmissionPolicy plus a ValidatingAdmissionPolicy (owner design).** Verbatim: "MutatingAdmissionPolicy to mutate all sandbox pods, ValidatingAdmissionPolicy to validate that no sandbox pods are allowed to be created without the mutated runtime class (VAP runs after MAP)". Why this mechanism: agent-runner has no runtimeClass knob and builds sandbox pod specs itself (Context fact 11); the cluster has no admission policy engine (Kyverno archived/commented-out; no gatekeeper; PSA cannot enforce runtimeClass); MAP and VAP are built into the API server — no new components (rule 13). Semantics: the MAP mutates runtimeClassName: gvisor onto every pod in ns paca-sandbox (namespaceSelector on paca-sandbox); the VAP denies any sandbox pod created without it — belt-and-braces, because the VAP runs in the validating phase AFTER the mutating phase, so it sees the MAP's mutation and blocks creation if the MAP did not apply. The RuntimeClass "gvisor" exists (handler runsc-kvm; the baremetal nodeSelector is injected by the API server's scheduling; kube/deploy/core/runtime/gvisor/app/runtimeclass.yaml). Placement: app-owned — the sandbox/ directory rendered by the paca-sandbox Kustomization (cluster-scoped resources render fine from an app KS; precedent: the CNPG template renders cluster-scoped CCNPs from an app ks.yaml). Implementation duty: verify MAP/VAP availability against the cluster's Kubernetes version (v1.35.4 per talconfig.yaml) and write correct CEL + bindings at implementation time. COMPATIBILITY CAVEAT (residual risk): the goose sandbox image (root; apt/npm/sshd/cursor-agent) under gvisor is UNTESTED — smoke-test per the gvisor README (disposable-pod pattern) before and after enabling the policies (Follow-Ups). This decision takes up the isolation hardening ADR-0007 deferred (its ADR-0001 note: "Adding isolation is a possible future hardening, not a decision here") and closes the "gvisor/kata is not possible" residual risk ADR-0004 documented — that limitation was a chart gap (no runtimeClassName support); app-template offers the values path, but agent-runner never forwarded a runtimeClass to sandbox pods, which is why admission enforcement — not chart values — is the only route. The upstream issue suggestion PACA SANDBOX_RUNTIME_CLASS is no longer needed: the owner's mechanism obviates it. Non-sandbox controllers keep no runtimeClass (userns via hostUsers: false instead).

9. **Remove PACA_GATEWAY_URL and the sandbox netpol paca-gateway entry; accept the MCP-plugin-in-conversation limitation.** With Caddy gone, no in-cluster component can serve /plugins-mcp/* to sandboxes (Context fact 6): sandbox egress reaches only paca-api:8080, the api does not serve /plugins-mcp/*, and envoy is RFC1918-blocked for sandboxes with no matching rule. Owner decision: "Remove it; accept the limitation". Consequence: plugins whose plugin.json declares mcp.remoteEntryUrl will not load inside conversations — a graceful, log-only failure in the sandbox MCP plugin loader (plugin-loader.ts); the marketplace, installs, and the frontend plugin experience are unaffected. The limitation is documented in the README rewrite (Consequences).

10. **Drop the 10MB request body limit.** A per-route body limit is not natively expressible in Envoy Gateway without breaking the WebSocket routes: the BackendTrafficPolicy requestBuffer knob is route/gateway-wide and WebSocket-incompatible. Owner decision: "Drop it" — this is an internal-only app, and object uploads travel to RGW via /storage (presigned PUTs), not through the api. Behavior change accepted: oversized non-/storage bodies now reach upstreams instead of being rejected with a 413 at the gateway.

11. **Use full FQDNs everywhere; TRUSTED_PROXY_HOPS 1; keep ndots:1.** FQDN table (owner mandate "use full FQDN instead of relying on ndots expansion"): AI_AGENT_URL -> http://paca-agent-runner.paca.svc.cluster.local:8080; STORAGE_ENDPOINT -> rook-ceph-rgw-${CLUSTER_NAME}.rook-ceph.svc.cluster.local:6953 (KEEP IN SYNC with the /storage Host rewrite — decision 3); realtime API_URL -> http://paca-api.paca.svc.cluster.local:8080; agent-runner PACA_API_URL -> http://paca-api.paca.svc.cluster.local:8080 (forwarded verbatim into sandbox pods — cross-namespace resolution needs the full form); es.yaml REDIS_URL -> redis://:<valkey-password>@paca-valkey.paca.svc.cluster.local:6379/0; DATABASE_URL is already an FQDN (pg-paca-rw.paca.svc.cluster.local:5432, unchanged). TRUSTED_PROXY_HOPS 2 -> 1: only envoy-internal appends X-Forwarded-For now that Caddy is gone (config.go:132-138); this must land atomically with the Caddy removal. ndots (owner decision: "Keep ndots:1 + full FQDNs"): the scaffold dnsConfig stays — the kubelet default ndots:5 would make 4-dot FQDNs try search paths first (wasted NXDOMAIN queries), while ndots:1 tries the absolute name first.

### Relationship to ADR-0007 (and ADR-0004)

This ADR amends and partially supersedes ADR-0007:

- Supersedes decision 6 (gateway retention): the Caddy gateway is removed and all routing becomes native HTTPRoutes. The capabilities ADR-0007 listed as "HTTPRoute cannot express" are each resolved: prefix strips (URLRewrite ReplacePrefixMatch), WebSocket wildcards (one /environments PathPrefix covers both), the SigV4 Host rewrite (HTTPRouteFilter PathRegex, with the port-mapping Service as documented fallback), the internal :8080 bundle service (api /api/v1/plugin-assets in both store modes), and the body-limit exemption (the limit is dropped by owner decision).
- Amends the isolation statements: ADR-0007 decision 9's "upstream images run as root; runAsNonRoot is not viable" holds for web/agent-runner/realtime/valkey but is amended for the api (rootless uid 100/gid 101, verified from the image layers; ns paca stays PSA baseline). ADR-0007's note on ADR-0001 ("runtimeClass remains unset for Paca... Adding isolation is a possible future hardening, not a decision here") is taken up: sandbox pods get gvisor via MAP/VAP; the other controllers get userns via hostUsers: false.
- Amends decision 9: trustedProxyHops 2 -> 1 (Caddy gone; only envoy-internal appends XFF).
- Amends decision 4 (mounts): the gateway read mounts disappear with the gateway controller; the api's four subPath mounts become one whole-PVC mount at /paca-plugins (decision 5 above). The VolSync-backed paca-plugins PVC itself is carried over, layout-compatible.
- Amends decision 10 ("no core/shared-infra changes"): two core changes are now approved by the owner — the ReferenceGrant in ns rook-ceph and the s3.home.arpa/store label on the envoy-internal data-plane pods via the Gateway's infrastructure.labels (one-time gateway pod roll). The envoy-internal CNP itself is NOT modified: it already carries the RGW egress allowances.
- Carries over unchanged: decision 1 (app-template 5.0.1), decision 2 (paca 0.23.0 digest pins), decision 3 (RGW via ObjectBucketClaim; STORAGE_PROVIDER=rustfs path-style), decision 5 (valkey Deployment), decision 7 (repo-owned paca-sandbox with baseline PSA and the upstream-verified RBAC verb set), decision 8 (secret composition), and decision 10's CNPG/OIDC/vars/master-list items.

Relationship to ADR-0004:

- Supersedes the gateway half of decision 9 (envoy-internal HTTPRoute -> paca-gateway:80; trustedProxyHops=2): the HTTPRoute now lands directly on the four backends; hops = 1. The internal-only, TLS-terminates-at-envoy posture carries over.
- Amends decision 7 (root containers, no runtime isolation): the api is rootless; sandbox pods get enforced gvisor; ns paca stays baseline (web/agent-runner/realtime/valkey still run as root).
- Amends the STORAGE_UPSTREAM half of decision 3: the Caddyfile Host rewrite (header_up Host {$STORAGE_UPSTREAM}) becomes the HTTPRouteFilter Host rewrite (or the fallback Service). The OBC + provider=rustfs path-style half carries over unchanged.
- Carries over: decisions 2/5 (dedicated CNPG cluster pg-paca), decision 3's storage half, decision 5 (native OIDC against authentik), decision 10 (agent-runner caps: workerConcurrency 2, no port-forward/ssh-bastion, dockerInSandbox false).

ADR-0004 and ADR-0007 remain immutable historical records. Where this ADR and either of them appear to conflict, this ADR governs.

## Rationale

- The owner's mandate is the decision's origin; the planning verification changed the facts underneath ADR-0007 decision 6, not just the preference: every routing capability Caddy provided is expressible in Envoy Gateway v1.9.3 / Gateway API v1.6.1, or the owner dropped it (body limit, PACA_GATEWAY_URL). Once that is true, keeping Caddy means keeping a hand-synced config and an app-private proxy for no functional gain.
- Native HTTPRoutes are the cluster standard (envoy-internal is how every internal app is exposed), are declarative, and eliminate the Caddyfile sync burden that ADR-0007 accepted as a negative. The 12-rule table is a direct, ordered translation of the validated Caddyfile, so behavior parity is auditable rule by rule.
- The rootless api is clean because the image was already designed for it: the app user exists (uid 100/gid 101 in the shipped layers), the entrypoint is only chown + su-exec, and migrations run in-binary. Overriding the entrypoint removes root rather than fighting the image, and fsGroupChangePolicy Always does the chowning the owner noted.
- The whole-PVC mount is render-proven and defeats the kubelet subPath first-boot gap with zero extra components; the on-PVC layout is unchanged, so VolSync backups/restores and the restic mover are unaffected.
- MAP/VAP are the owner's chosen mechanism and the only Kubernetes-native route available: agent-runner has no runtimeClass knob, the cluster has no admission engine, and PSA cannot enforce runtimeClass. The mutate-then-validate pairing is belt-and-braces — the VAP runs after the MAP and blocks creation if the mutation did not apply — and both are API-server built-ins, so no component joins the cluster.
- The two core changes are the minimum needed for cross-namespace RGW routing, and both follow existing repo patterns rather than inventing new ones: the ReferenceGrant is the Gateway API's namespaced permission object (authentik precedent), and s3.home.arpa/store is the cluster-wide label opt-in the destination-side CCNP was built around — the envoy-internal CNP already carried the egress side, so the label completes an intended pairing (rule 15: cluster-wide components define the defaults; the label is the opt-in, not an override).
- Full FQDNs remove search-path dependence; keeping ndots:1 avoids the kubelet default's wasted NXDOMAIN queries on 4-dot names (owner decision). TRUSTED_PROXY_HOPS must follow the hop count exactly — with Caddy gone, only envoy appends XFF.

## Consequences

Positive:

- No Caddy to hand-sync: the ADR-0007 negative (Caddyfile sync-by-hand on every version bump) is removed; one controller, Service, ConfigMap, and volume leave the deployment, and the internal :8080 bundle port dies with it.
- Native Gateway API routing: the cluster's ingress standard, declarative rules, no app-private proxy to keep in sync with upstream behavior.
- The api runs as uid 100 with capabilities dropped and NO root phase at all; hostUsers: false gives every paca controller user-namespace isolation; the subPath first-boot gap is closed by design (whole-PVC mount).
- The sandbox runtime is enforced by admission design: every sandbox pod gets gvisor, and the VAP blocks creation without it — no agent-runner knob, no upstream dependency, no new component.
- The upstream issue suggestion PACA SANDBOX_RUNTIME_CLASS is obviated by the owner's MAP/VAP mechanism and no longer needed.
- Full FQDNs make DNS resolution independent of search-path expansion; TRUSTED_PROXY_HOPS now matches reality (1 hop).
- The plugins PVC layout is unchanged: VolSync restic backups and restores stay compatible; no migration step.

Negative:

- MCP plugins with mcp.remoteEntryUrl will not load inside conversations (accepted by owner: "Remove it; accept the limitation"). The failure is graceful and log-only; marketplace, installs, and the frontend are unaffected.
- No gateway-level request body limit: the 10MB Caddy limit is dropped; oversized bodies now reach upstreams (internal-only app; uploads go to RGW via /storage, not the api).
- Two core changes plus a one-time envoy-internal gateway pod roll: the ReferenceGrant in ns rook-ceph and the s3.home.arpa/store label on the gateway data-plane pods (Gateway spec.infrastructure.labels). Both are owner-approved and follow repo patterns, but they touch shared components' blast radius.
- The PathRegex Host substitution carrying ":6953" passes validation but is runtime-unverified offline: the pre-merge live smoke test is a merge gate, with the port-mapping-Service fallback ready.
- The goose sandbox image under gvisor is untested (root; apt/npm/sshd/cursor-agent): smoke-test per the gvisor README before and after enabling MAP/VAP; residual risk until tested.
- MAP/VAP availability and CEL correctness depend on the cluster's Kubernetes version (v1.35.4 per talconfig.yaml): the implementer must verify both APIs and write correct CEL + bindings at implementation time.

Neutral or operational:

- Pre-merge smoke steps are gates, not suggestions (Follow-Ups): the /storage SigV4 round trip through the HTTPRouteFilter, and the goose-under-gvisor smoke test.
- Post-deploy functional checks: SPA load, /ws Socket.IO, /agent-bridge/ws, terminal WS, stats WS, plugin asset fetch via the api, OAuth discovery (/.well-known), and a /storage upload/download round trip.
- README rewrite: kube/deploy/apps/paca/README.md documents the Caddy gateway, trustedProxyHops 2, and gateway STORAGE_UPSTREAM; it must be rewritten with this change, including the MCP-plugin-in-conversation limitation.
- TRUSTED_PROXY_HOPS 1 and the Caddy removal must land atomically (same HelmRelease values change); an intermediate state with Caddy gone and hops still 2 would mis-trust the XFF chain.
- The ADR-0007 Follow-Up "record the api image's app user uid/gid after first boot" is resolved: uid 100/gid 101 verified from the image layers.
- The one-time gateway pod roll after the infrastructure.labels change is expected and self-healing (Flux reconciles the Gateway; the Envoy Gateway translator recreates the data-plane pods with the new labels); verify the pods carry s3.home.arpa/store after the roll.

## Pros and Cons of the Options

### 1. Keep the Caddy gateway controller (status quo)

- Pros: preserves every validated routing behavior with zero routing work; the Caddyfile is copied verbatim from upstream.
- Cons: the hand-sync burden ADR-0007 accepted persists; an app-private proxy duplicates what envoy does; the root/su-exec api and unenforced sandbox runtime stay.
- Rejected: contradicts the owner mandate, and the planning verification removed the "functionally infeasible" premise that forced it in ADR-0007.

### 2. Native Envoy Gateway HTTPRoutes; remove Caddy (chosen)

- Pros: cluster-standard declarative routing; every Caddyfile capability maps to a rule or filter (Context facts 1-7); one fewer component and config surface to sync.
- Cons: two core changes for /storage reachability; the PathRegex Host substitution needs a pre-merge smoke gate; the MCP-plugin limitation is accepted.
- Chosen: satisfies the mandate and every other driver.

### 3. /storage Host rewrite: HTTPRouteFilter PathRegex (chosen primary)

- Pros: keeps the forwarded Host exactly equal to STORAGE_ENDPOINT (SigV4-valid); app-owned (no core change for the rewrite itself); repo precedent for the extension (custom-error-page).
- Cons: the ':'-in-substitution runtime behavior is unverified offline — mandatory pre-merge smoke test; keep-in-sync coupling between the filter substitution and STORAGE_ENDPOINT.
- Chosen: owner-approved primary ("Approve both; primary HTTPRouteFilter").

### 4. /storage fallback: port-80->6953 Service + core URLRewrite.hostname

- Pros: core URLRewrite.hostname is portless by spec and SigV4-valid by construction; no extension CRD involved.
- Cons: adds a Service to rook-ceph; the portless Host only matches the signature if the whole signing path is portless — the implementer must keep STORAGE_ENDPOINT consistent if this branch activates.
- Documented fallback: activates only if the primary fails the pre-merge smoke gate.

### 5. /storage reachability core changes (chosen)

- Pros: ReferenceGrant is the Gateway API's namespaced, app-scoped permission object (authentik precedent); the s3.home.arpa/store label is the cluster-wide opt-in the destination-side CCNP already expects, and the envoy-internal CNP already carries the egress side — the pairing is completed, not invented.
- Cons: two shared-component touches (ns rook-ceph ReferenceGrant; envoy-internal Gateway infrastructure.labels) and a one-time gateway pod roll.
- Chosen: owner approved both ("Approve both"); rule-15 justification in decision 3.

### 6. Plugin assets via the api (chosen)

- Pros: paca-api serves /api/v1/plugin-assets/* in BOTH store modes with .wasm content types and Caddy-parity cache headers; the SPA loader consumes them; no static-file server needed anywhere.
- Cons: asset requests traverse the api instead of a file server (internal-only app; negligible at this scale).
- Chosen: native, component-free, parity-preserving.

### 7. PACA_GATEWAY_URL: remove and accept the limitation (chosen)

- Pros: no dangling env, no dead netpol entry, no in-cluster component forced to exist for a disabled feature path.
- Cons: plugins with mcp.remoteEntryUrl will not load inside conversations (graceful, log-only; marketplace/install/frontend unaffected).
- Chosen: owner decision — "Remove it; accept the limitation"; documented in the README rewrite.

### 8. Body limit: drop (chosen)

- Pros: no per-route limit machinery needed; WebSocket routes stay zero-config.
- Cons: oversized non-/storage bodies reach upstreams instead of a gateway 413.
- Chosen: owner decision — "Drop it"; internal-only app, uploads go to RGW via /storage.

### 9. /environments and /.well-known: single PathPrefix rules (chosen)

- Pros: simpler rules; agent-runner's public surface is exactly the WS routes (Context fact 7), and the api owns all .well-known — no collision exists for a broad prefix to cause.
- Cons: a future top-level /environments SPA route or non-api .well-known owner would require re-visiting the rule (none exists at v0.23.0).
- Chosen: planner default; RegularExpression wildcards were considered and rejected as unnecessary complexity.

### 10. Rootless api (chosen)

- Pros: uid 100/gid 101 verified from the shipped image layers; the entrypoint override is argv-parity (migrations are in-binary); capabilities.drop ALL becomes possible; fsGroupChangePolicy Always does the chowns.
- Cons: none material — the image ships the app user precisely for this; readOnlyRootFilesystem stays true.
- Chosen: owner mandate; resolves the ADR-0007 "unverified until first boot" follow-up.

### 11. Whole-PVC /paca-plugins mount (chosen)

- Pros: defeats the kubelet subPath first-boot ownership gap (root:root subPath dirs vs rootless api); the api MkdirAll's its own subdirs; on-PVC layout identical, so VolSync stays compatible.
- Cons: the api sees the full PVC tree (it already had write access to every subdir); render differs from the current four-mount shape.
- Chosen: render-proven mitigation with zero extra components; subPath mounts and an initContainer chown were rejected (gap remains / extra surface).

### 12. tmp auto-mount (chosen)

- Pros: app-template default behavior (/<identifier> mount), less values, mandate satisfied; render-proven on all five controllers.
- Cons: none material — the mount path is /tmp either way.
- Chosen: owner mandate; advancedMounts removed, type/medium/sizeLimit kept.

### 13. hostUsers: false everywhere (chosen)

- Pros: user-namespace isolation for every controller; PSA baseline compatible; no container needs host users.
- Cons: none identified — the scaffold's internal-only pattern; root-running controllers simply run as userns-root.
- Chosen: owner mandate ("everything else can use userns isolation via hostUsers=false").

### 14. Sandbox gvisor via MAP + VAP (chosen)

- Pros: Kubernetes-native (API-server built-ins, no components); enforces by design (mutate + validate, VAP after MAP); no agent-runner knob or upstream dependency needed; obviates the PACA SANDBOX_RUNTIME_CLASS issue suggestion.
- Cons: goose-under-gvisor is untested (smoke gate); MAP/VAP availability depends on the cluster k8s version (verify at implementation); CEL + bindings must be written correctly.
- Chosen: owner design (verbatim in Deciders); alternatives — upstream knob (does not exist), Kyverno/gatekeeper (absent/archived), PSA (cannot enforce runtimeClass), status quo (mandate requires enforcement).

### 15. Full FQDNs + TRUSTED_PROXY_HOPS 1 + keep ndots:1 (chosen)

- Pros: DNS resolution independent of search-path expansion; hops match reality; ndots:1 avoids the kubelet default's wasted NXDOMAIN queries on 4-dot names.
- Cons: the FQDN table touches six values across hr.yaml and es.yaml; STORAGE_ENDPOINT stays coupled to the /storage Host rewrite (keep-in-sync comment).
- Chosen: owner mandate + owner ndots decision ("Keep ndots:1 + full FQDNs").

## Links

Upstream references (verified 2026-12-20 against the pinned versions; file/line citations per the planning-phase verification):

- Paca repository and tag: https://github.com/Paca-AI/paca/tree/v0.23.0
- api router — plugin-assets routes (router.go:1339-1341): https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/internal/transport/http/router/router.go
- local plugin store — serves assets (store_local.go:116-151) and MkdirAll 0755: https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/internal/platform/plugin/store_local.go
- in-binary migrations (bootstrap/app.go:179-185): https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/internal/bootstrap/app.go
- image entrypoint — mkdir/chmod/chown + su-exec app:app: https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/docker-entrypoint.sh
- TRUSTED_PROXY_HOPS hop counting (config.go:132-138): https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/internal/config/config.go
- agent-runner public surface (acpbridge/server.go:121-131): https://github.com/Paca-AI/paca/blob/v0.23.0/services/agent-runner/internal/acpbridge/server.go
- sandbox MCP plugin loader (plugin-loader.ts:285): https://github.com/Paca-AI/paca/blob/v0.23.0/apps/mcp/src/plugin-loader.ts
- web SPA module-federation loader: https://github.com/Paca-AI/paca/blob/v0.23.0/apps/web/src/lib/plugins/loader.tsx
- paca-api image layers — /etc/passwd "app:x:100:101" (uid 100, gid 101), digest equal to the hr.yaml pin: ghcr.io/paca-ai/paca-api:0.23.0@sha256:3bf3e515d545769f690000debd30cd049bc0a1c9a3a09ff558bb68aa9a00f39c
- Envoy Gateway v1.9.3 — RequestHeaderModifier rejects Host (filters.go:495-499); HTTPRouteFilter CRD (gateway.envoyproxy.io/v1alpha1) urlRewrite hostname/path: https://github.com/envoyproxy/gateway/tree/v1.9.3
- Gateway API v1.6.1 — HTTPRoute rules/filters (URLRewrite, ResponseHeaderModifier), ReferenceGrant, WebSocket passthrough semantics: https://github.com/kubernetes-sigs/gateway-api/tree/v1.6.1
- Kubernetes — kubelet fsGroup at volume SetUpAt (pkg/volume/volume_linux.go:149-185); subPath dir creation as root:root (pkg/kubelet/kubelet_pods.go:342-358); MutatingAdmissionPolicy/ValidatingAdmissionPolicy (admissionregistration.k8s.io, API-server built-in); hostUsers: https://github.com/kubernetes/kubernetes (cluster runs v1.35.4)
- AWS Signature V4 canonical request — Host includes non-default ports: https://docs.aws.amazon.com/general/latest/gr/signature-version-4.html

Repository references:

- App manifests (this change): kube/deploy/apps/paca/app/hr.yaml (controllers, env, persistence, route, defaultPodOptions), kube/deploy/apps/paca/app/config/ (Caddyfile — removed), kube/deploy/apps/paca/app/es.yaml (REDIS_URL), kube/deploy/apps/paca/sandbox/netpol.yaml (paca-gateway entry — removed), kube/deploy/apps/paca/ks.yaml (paca-sandbox KS renders sandbox/), kube/deploy/apps/paca/README.md (rewrite)
- Envoy Gateway: kube/deploy/core/ingress/envoy-gateway/app/chart.yaml (v1.9.3), app/netpol.yaml (envoy-internal CNP RGW egress allowances; CCNPs ingress-from-envoy-internal / egress-to-ingress-envoy-internal), gateways/internal.yaml (ClientTrafficPolicy Server removal + HSTS; BackendTrafficPolicy requestTimeout 0s), gateways/common.yaml (HTTPRouteFilter ExtensionRef precedent: custom-error-page)
- Rook-Ceph: kube/deploy/core/storage/rook-ceph/app/netpol.yaml (CCNP ceph-rgw-${CLUSTER_NAME} requires s3.home.arpa/store: rgw-${CLUSTER_NAME})
- ReferenceGrant precedent: kube/deploy/apps/authentik/app/referencegrant.yaml
- gvisor: kube/deploy/core/runtime/gvisor/README.md (smoke-test pattern), app/runtimeclass.yaml (gvisor: runsc-kvm + baremetal nodeSelector), 0001-manage-gvisor-independently-of-talos.md
- Cluster version: kube/clusters/biohazard/talos/talconfig.yaml (kubernetesVersion v1.35.4)
- Conventions: AGENTS.md (rules 10-15), .agents/networking.md, .agents/security.md, .agents/app-deployment.md

Related ADRs:

- [ADR-0007: Rework the Paca Deployment onto the app-template Chart](0007-rework-paca-deploy-on-app-template-chart.md) — the record this ADR amends and partially supersedes (mapping in "Relationship to ADR-0007 (and ADR-0004)" above).
- [ADR-0004: Deploy the Paca App to biohazard via Its Upstream Helm Chart with Dedicated CNPG and Ceph Storage](0004-deploy-paca-app.md) — the gateway half of its decision 9 is superseded; its decision 7 isolation statements are amended; its storage and CNPG decisions carry over via ADR-0007.
- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — the gvisor RuntimeClass this record's MAP mutates sandbox pods onto; no conflict. ADR-0007 deferred this hardening ("a possible future hardening, not a decision here"); this record decides it.
- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) — numbering continues globally per the convention established there; 0008 is the next free number (verified by listing docs/adr/; the tree carries historical duplicates at 0004/0005/0006). ADR-0003 is an unrelated topic.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifests under kube/deploy/apps/paca/ plus the out-of-band steps below).
- PRE-MERGE GATE: live smoke test of the HTTPRouteFilter PathRegex Host substitution + SigV4 /storage round trip (upload and download through envoy) before merge; the port-80->6953 Service + core URLRewrite.hostname fallback is ready if it fails.
- PRE-ENABLE: goose-under-gvisor smoke test per the gvisor README (disposable-pod pattern) before and after enabling the MAP/VAP; the goose image (root; apt/npm/sshd/cursor-agent) is untested under gvisor.
- IMPLEMENTATION DUTY: verify MutatingAdmissionPolicy/ValidatingAdmissionPolicy availability and CEL + bindings against the cluster's Kubernetes version (v1.35.4 per talconfig.yaml) before merging the policies.
- Post-deploy: verify the envoy-internal data-plane pods carry s3.home.arpa/store after the one-time infrastructure.labels roll; run the functional checks listed under Consequences (SPA, Socket.IO, agent-bridge/terminal/stats WebSockets, plugin assets, OAuth discovery, /storage round trip).
- README rewrite (kube/deploy/apps/paca/README.md) including the MCP-plugin-in-conversation limitation.
- MCP-plugin limitation revisit if the owner starts using plugins with mcp.remoteEntryUrl (the limitation is accepted, not permanent).
- PHASE-2 CNPG bootstrap follow-up (carried over from ADR-0004/ADR-0007): remove the bootstrap.recovery/externalClusters patch after the first base backup lands in the pg-paca bucket.
- Runtime SSO registration in the Paca admin UI after first boot (carried over; auth model unchanged).
- Upstream issue suggestions changed: PACA SANDBOX_RUNTIME_CLASS is no longer needed (the owner's MAP/VAP mechanism obviates it); the ADR-0004/ADR-0007 suggestions (pod-label extension point, STORAGE_UPSTREAM wiring, sandbox-namespace guard) remain moot — the chart is replaced.
