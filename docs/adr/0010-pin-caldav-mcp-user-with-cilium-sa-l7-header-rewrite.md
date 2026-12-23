# ADR-0010: Pin caldav-mcp's Radicale User with SA-Based Cilium L7 Header Rewrite

## Status

Accepted

## Date

2026-12-23

## Deciders

Repo owner (JJGadgets / jj) directed the goal. This record accompanies the approved design; the decision was made by the owner and documented here for traceability. Implementation follows separately.

## Context

The owner's goal, verbatim: "implement k8s SA based Cilium netpol L7 HTTP serviceaccount authorization to allow caldav-mcp to access Radicale using the CALDAV_USERNAME while ensuring it can access CALDAV_USERNAME user's data and not others, without the traffic going through Envoy Gateway which would allow caldav-mcp to theoretically perform DNS rebinding or SNI spoofing to access other apps fronted by envoy-internal."

ADR-0007 deployed caldav-mcp (ToolHive `MCPServer` `caldav`, namespace `mcp`, image `ghcr.io/ni-c/caldav-mcp:0.2.2`) and connected it to Radicale through the envoy-internal gateway (`CALDAV_URL: https://${APP_DNS_RADICALE}`, `kube/deploy/apps/toolhive/mcp/caldav.yaml`), with a paired netpol: an egress CNP in `mcp` using `toFQDNs` (L7-DNS, the reason the pod carries the vestigial `dns.home.arpa/l7: "true"` label) and an ingress CNP in `kube/deploy/apps/radicale/app/netpol.yaml` selecting the caldav StatefulSet pods by `io.kubernetes.pod.namespace: mcp` + `app: caldav` + `toolhive: "true"`. The owner rejected that connection path: a compromised caldav-mcp sharing the envoy-internal listener could attempt DNS rebinding or SNI-vs-Host domain fronting against other apps fronted by envoy-internal. (caldav-mcp also cannot complete authentik's session-cookie forward-auth flow — a constraint already documented in ADR-0007 — so the gateway path adds exposure without adding usable auth.)

The trust model behind the netpol pair is weak in a way this record now closes. Radicale (namespace `radicale`, v3.9.3) runs `[auth] type = http_x_remote_user` + `[rights] type = owner_only` (`kube/deploy/apps/radicale/app/es.yaml`). Verified against Kozea/Radicale v3.9.3 sources (as in ADR-0007 Context item 5): `get_external_login` returns the `X-Remote-User` header value (`HTTP_X_REMOTE_USER`); when that header is ABSENT and `Authorization: Basic` is present, Radicale falls back to `none.Auth._login`, which returns the submitted username WITHOUT any password validation. Any pod that can reach Radicale:8080 can therefore authenticate as ANY user with ANY password; the only thing isolating users is `owner_only` rights keyed on the (spoofable) identity. The existing netpol pair restricts WHO can reach Radicale but does NOT restrict WHICH USER a reaching pod claims.

Cilium supplies the missing control. A pod's Kubernetes security identity is derived from `pod.Spec.ServiceAccountName` and exposed as the label `io.cilium.k8s.policy.serviceaccount` (Cilium v1.19.10, `pkg/k8s/utils/utils.go` `SanitizePodLabels`) — independent of any mounted ServiceAccount token, so `automountServiceAccountToken: false` stays. An ingress rule whose `fromEndpoints` uses unprefixed label keys (`io.cilium.k8s.policy.serviceaccount`, `io.kubernetes.pod.namespace`) is an official Cilium pattern (LabelSourceAny) and matches the repo convention for cross-namespace netpols. Cilium 1.19.10 L7 HTTP policies can rewrite headers on the forwarded request: `rules.http` with `headerMatches` in `mismatch: REPLACE` mode performs `headers.setCopy` (add-if-absent, overwrite-if-present, collapses duplicates) on the FORWARDED request (cilium/proxy, `cilium/network_policy.cc` `HeaderMatch::allowed`; Envoy `header_map_impl` `setCopy` = remove + addCopy). This matters because Envoy treats dash- and underscore-variants as distinct header names while Radicale's wsgiref `environ` folds `x-remote-user`, `x-remote_user`, `x_remote-user`, and `x_remote_user` all to `HTTP_X_REMOTE_USER` — a single REPLACE rule would leave a header-smuggling window, so all four separator variants must be forced.

Two upstream verifications shape the design. ToolHive operator 0.63.0: `MCPServerSpec` has `ServiceAccount *string` (`cmd/thv-operator/api/v1beta1/mcpserver_types.go`); `ensureRBACResources` returns early when it is set (no auto-created `<name>-sa`), and the SA name flows via `WithServiceAccount` into the proxy-runner config that builds the workload StatefulSet (`cmd/thv-operator/controllers/mcpserver_controller.go` lines ~1146-1159, ~1261-1267, ~2140-2153). Cilium 1.19 BPF policy map keys include the source Identity (`pkg/maps/policymap/policymap.go` `PolicyKey`) with a per-entry `ProxyPort`, so only caldav-SA traffic matching the L7 rule is redirected to cilium-envoy; envoy-internal gateway traffic matches the L4-only clusterwide `ingress-from-envoy-internal` CCNP entry (ProxyPort=0) and stays in-kernel. The cluster already runs the dedicated cilium-envoy DaemonSet (`kube/deploy/core/_networking/cilium/app/hr.yaml`, `envoy.enabled: true`), so no new cluster component is needed (AGENTS.md rules 13/15).

## Decision Drivers

- Owner directive (quoted goal above): SA-based Cilium netpol L7 HTTP authorization; access pinned to CALDAV_USERNAME's own data; no traffic through Envoy Gateway.
- Compromise containment: a compromised caldav-mcp must not be able to impersonate any other Radicale user, even via spoofed headers or the any-password Basic fallback.
- Exposure reduction: caldav-mcp must not share the envoy-internal listener (DNS rebinding / SNI-vs-Host domain-fronting surface against other apps fronted by envoy-internal).
- Zero regression for existing Radicale clients: the envoy-internal -> Radicale path (HTTPRoute, authentik forward-auth, EnvoyExtensionPolicy Lua) is unchanged.
- No new cluster-wide components or shared-infrastructure changes (AGENTS.md rules 13/15); reuse the existing cilium-envoy DaemonSet.
- Explicit, GitOps-visible identity anchor: a dedicated ServiceAccount reviewed in Git, not an operator-implicit auto-SA.
- Fail-closed configuration: a missing username substitution must fail the Flux Kustomization, not silently degrade.
- No plaintext secrets in Git; the username value follows the established 1Password -> ExternalSecret -> Secret -> postBuild substitution path (AGENTS.md rules 12/13, `.agents/flux.md`).
- Reversibility: the change must remain small and reviewable.

## Scope

In scope: a new file `kube/deploy/apps/toolhive/mcp/caldav-sa.yaml` (ServiceAccount `caldav-mcp`, namespace `mcp`); edits to `kube/deploy/apps/toolhive/mcp/caldav.yaml` (`spec.serviceAccount`, `CALDAV_URL` -> in-cluster Service URL, egress CNP endpointSelector -> SA label, egress `toFQDNs` -> `toEndpoints`, removal of the `dns.home.arpa/l7` pod label); edits to `kube/deploy/apps/radicale/app/netpol.yaml` (SA-based `fromEndpoints` + `rules.http` with four headerMatches in REPLACE mode); an addition to `kube/deploy/apps/radicale/vars.yaml` (a ToolHive extract and a `CALDAV_USERNAME` template line). This record AMENDS ADR-0007: it replaces the trust model (netpol pair + any-password Basic fallback) and changes the connection path (gateway -> direct in-cluster). ADR-0007's deployment model (operator-managed stdio `MCPServer`, hardening, tool aggregation) is unchanged.

Out of scope: the envoy-internal -> Radicale gateway path (HTTPRoute `radicale-app`, SecurityPolicy extAuth, EnvoyExtensionPolicy Lua) — untouched by design; Radicale's configuration (auth type, rights type, HelmRelease values); new Kustomizations, wiring changes, or new 1Password fields (the same "ToolHive - ${CLUSTER_NAME}" item already feeds `toolhive-secrets`); path-regex path restriction (deliberately not the primary control — see Decision item 4 and the rejected options); switching Radicale to `htpasswd` (ADR-0007 option 2, rejected again here).

## Considered Options

1. Keep the status quo: caldav-mcp through the envoy-internal gateway with the ADR-0007 netpol pair.
2. REPLACE + DELETE-with-empty-value headerMatches (the initial sketch): force the dash variants with REPLACE and strip the underscore variants with DELETE.
3. Cilium HeaderMatch Secret reference (SDS) for the username value instead of Flux postBuild substitution.
4. Path-regex path restriction (`rules.http` paths) as the primary user-isolation control.
5. Switch Radicale to `htpasswd` with a dedicated MCP user (ADR-0007 option 2).
6. Reuse the ToolHive operator's auto-created `caldav-sa` instead of an explicit ServiceAccount.
7. Direct in-cluster connection + dedicated ServiceAccount + destination-owned SA-based ingress CNP with all-four-variant X-Remote-User REPLACE, value supplied by Flux substitution. **(Chosen.)**

## Decision

We will give caldav-mcp a dedicated Kubernetes ServiceAccount, point it directly at the in-cluster Radicale Service (bypassing Envoy Gateway), and enforce its Radicale user identity on the destination side with a Cilium L7 header rewrite keyed on that ServiceAccount.

**1. Bypass Envoy Gateway entirely for caldav-mcp.** `CALDAV_URL` becomes `http://radicale.radicale.svc.cluster.local` (in-cluster Service `radicale`, namespace `radicale`, port 80 -> targetPort 8080). The egress CNP in `kube/deploy/apps/toolhive/mcp/caldav.yaml` switches from `toFQDNs` to `toEndpoints` selecting the radicale pods (`io.kubernetes.pod.namespace: radicale` + `app.kubernetes.io/name: radicale`) on TCP 8080 (post-DNAT pod target port, per the cross-namespace netpol convention). The vestigial `dns.home.arpa/l7: "true"` pod label — added only for the `toFQDNs` L7-DNS approach — is removed; plain kube-dns egress is covered by the clusterwide egress CCNP.

**2. Dedicated ServiceAccount.** New manifest `kube/deploy/apps/toolhive/mcp/caldav-sa.yaml` creates ServiceAccount `caldav-mcp` in namespace `mcp`, and the `MCPServer` spec gains `serviceAccount: caldav-mcp`. ToolHive operator 0.63.0 verified: `MCPServerSpec` has `ServiceAccount *string`; `ensureRBACResources` returns early when set (no auto-created `<name>-sa`); the name flows via `WithServiceAccount` into the proxy-runner config that builds the workload StatefulSet. `automountServiceAccountToken` stays `false` — Cilium derives the pod's security identity from `pod.Spec.ServiceAccountName` (label `io.cilium.k8s.policy.serviceaccount`), independent of any mounted token.

**3. Destination-owned L7 enforcement on Radicale ingress** (`kube/deploy/apps/radicale/app/netpol.yaml`). The caldav ingress rule's `fromEndpoints` becomes SA-based: `io.cilium.k8s.policy.serviceaccount: caldav-mcp` + `io.kubernetes.pod.namespace: mcp` — unprefixed keys = LabelSourceAny, the official Cilium pattern and the repo convention. The rule gains `rules.http` with FOUR `headerMatches`, all `mismatch: REPLACE`, forcing every `X-Remote-User` separator variant (`x-remote-user`, `x-remote_user`, `x_remote-user`, `x_remote_user` — Envoy treats dash/underscore as distinct header names; Radicale's wsgiref `environ` folds all four to `HTTP_X_REMOTE_USER`) to the trusted value `${CALDAV_USERNAME}`. Cilium 1.19.10 semantics verified upstream: REPLACE_ON_MISMATCH performs `headers.setCopy` on the FORWARDED request, so Radicale ALWAYS sees user `CALDAV_USERNAME` for caldav-mcp traffic regardless of what the client claims via Basic auth or headers; `owner_only` rights then isolate it to its own collections. A compromised caldav-mcp can no longer impersonate any other user. This replaces the weaker ADR-0007 trust model (netpol pair + any-password Basic fallback).

**4. No path regex in the policy (deliberate).** With the effective user pinned by header REPLACE and `owner_only` rights, path-level filtering is redundant and fragile (caldav-mcp does `PROPFIND /`, `/.well-known/caldav` probe, principal discovery, then operations under `/<username>/...`). This is documented as an optional future hardening, not part of this decision. (If ever added: Cilium path regexes are egrep/POSIX, must start with `/`, and Envoy normalizes dot-segments by default, so `/<user>/../../<other>/` cannot bypass.)

**5. Username value plumbing.** Flux postBuild substitution `${CALDAV_USERNAME}` (no `:=` default — fail-closed). `kube/deploy/apps/radicale/vars.yaml` gains an extract of 1Password item "ToolHive - ${CLUSTER_NAME}" and a template line `CALDAV_USERNAME: '{{ .CALDAV_USERNAME }}'`. ESO template filtering verified: when `target.template.data` is set, the ExternalSecret controller emits ONLY the declared template keys, so `CALDAV_PASSWORD` never lands in the ns-radicale `biohazard-vars` Secret. The same 1Password field already feeds `toolhive-secrets` (namespace `mcp`) — no new 1Password fields. Rotation: 1Password edit -> ESO refresh (1m) -> `biohazard-vars` -> Flux re-render (the pre-existing repo lifecycle).

**6. Envoy Gateway path preservation (regression requirement).** The existing envoy-internal -> Radicale path (HTTPRoute `radicale-app` + authentik forward-auth + EnvoyExtensionPolicy Lua) is UNCHANGED. Cilium 1.19 BPF policy map keys include the source Identity (`pkg/maps/policymap/policymap.go` `PolicyKey`) with per-entry `ProxyPort`, so ONLY caldav-SA traffic (the L7 rule) is redirected to cilium-envoy; envoy-internal gateway traffic matches the L4-only clusterwide `ingress-from-envoy-internal` entry (ProxyPort=0) and stays in-kernel. The cluster already runs the dedicated cilium-envoy DaemonSet (`kube/deploy/core/_networking/cilium/app/hr.yaml`, `envoy.enabled: true`) — no new cluster component (AGENTS.md rules 13/15). A runtime regression check for the gateway path is mandatory post-merge.

**7. Operational facts (verified).** Cilium sets the Envoy L7 route timeout to 3600s (`pkg/envoy/config/config.go`, `http-request-timeout`) and stream idle to 300s — NOT Envoy's 15s default — so long CalDAV syncs are fine. Radicale's wsgiref server is HTTP/1.0 (closes per request); cilium-envoy handles it (runtime check included below). This is the first `headerMatches`/header-rewrite L7 usage in this cluster (HTTP L7 exists via `rules.http {}` in thelounge/continuwuity; no headerMatches precedent) — the mechanism is source-verified, and runtime adversarial probes are mandatory.

## Rationale

- The owner's goal is the decisive constraint, and every element of the chosen option serves it: the SA anchor makes the identity explicit and reviewable in Git; the destination-side header rewrite pins the effective user independent of anything the (potentially compromised) caldav-mcp sends; dropping the gateway path removes the DNS-rebinding/SNI-fronting exposure surface.
- Direct in-cluster connection is the only path that avoids envoy-internal while remaining functional: caldav-mcp cannot complete authentik's forward-auth (ADR-0007), so the gateway hop offered no auth value to caldav-mcp — only risk.
- All-four-variant REPLACE closes the header-smuggling window completely. Envoy treats `x-remote-user` and `x_remote_user` as distinct headers while Radicale folds both to `HTTP_X_REMOTE_USER`, so forcing only some variants would leave an attacker-chosen fallback. The alternative DELETE-with-empty-value approach does not work: cilium/proxy DELETE_ON_MISMATCH with an empty value is a PRESENCE match — a present header matches it, so nothing is removed (and an attacker sending exactly the sentinel keeps it). All-REPLACE has no sentinel edge case.
- `owner_only` rights plus a pinned identity is the natural isolation primitive here: Radicale already scopes collections per user, so pinning the user to CALDAV_USERNAME is equivalent to path isolation without path filtering's fragility.
- Flux substitution over a Cilium Secret reference: the repo idiom is 1Password -> ESO -> Secret -> postBuild substitution (AGENTS.md rules 12/13, `.agents/flux.md`); Cilium policy-secret sync is disabled by default (`pkg/crypto/certificatemanager`, `enable-policy-secrets-sync=false`, not set in this cluster's helm values); a secret reference could not feed a future path regex; and Cilium's `GetSecretString` requires a single-item Secret, which would force a new per-key Secret + ExternalSecret.
- An explicit SA beats the operator's auto-created `caldav-sa`: the auto-SA is implicit and invisible in Git, while an explicit manifest is a reviewable security anchor. The SA costs nothing because `automountServiceAccountToken` stays false.
- No new cluster components: cilium-envoy already runs as a dedicated DaemonSet, and the per-entry ProxyPort keying guarantees the L7 redirect applies only to caldav-SA traffic, leaving the gateway path in-kernel and untouched.
- Fail-closed substitution: no `:=` default means a missing 1Password field fails the Kustomization loudly instead of rendering an empty header value.

## Consequences

Positive:

- A compromised caldav-mcp can no longer impersonate any other Radicale user: every four-variant `X-Remote-User` is forced to CALDAV_USERNAME on the forwarded request, so the any-password Basic fallback can never select a user for caldav-mcp traffic (the forced header takes precedence), and `owner_only` confines it to its own collections.
- caldav-mcp no longer shares the envoy-internal listener, removing the DNS-rebinding / SNI-vs-Host domain-fronting exposure to other apps fronted by envoy-internal.
- Egress is tighter than before: `toEndpoints` on the radicale pods (TCP 8080 post-DNAT) instead of a DNS-name match, and the `dns.home.arpa/l7` label (an L7-DNS opt-in) disappears.
- Existing Radicale clients and the gateway path are untouched; the change is four files, no new Kustomizations, no new 1Password fields, no cluster-wide component changes.
- Rotation stays on the pre-existing lifecycle: 1Password edit -> ESO refresh (1m) -> `biohazard-vars` -> Flux re-render.

Negative or accepted risks:

- **Fail-closed on MISSING, degraded on EMPTY.** `${CALDAV_USERNAME}` has no `:=` default, so a missing value fails the Flux Kustomization (fail-closed, as intended). A present-but-EMPTY value would degrade to presence-match semantics (the header would not be forced) — mitigated by a misconfiguration guard plus runtime checks: verify the rendered CNP value is non-empty and the 1Password field is non-empty. This mirrors the ADR-0002 ESO coupling accepted risk.
- **Post-merge transient.** The `radicale-app` Kustomization may briefly fail until ESO syncs the new variable into ns-radicale `biohazard-vars`; Flux retries, and the old CNP stays applied meanwhile. A two-phase rollout is possible if CI (konflate) chokes on the unresolved placeholder.
- **cilium-envoy dependency for caldav L7.** The L7 rule depends on the existing cilium-envoy DaemonSet; the gateway path is unaffected. This is a pre-existing dependency (kube-dns L7 already relies on it).
- **First headerMatches usage in this cluster.** No headerMatches precedent exists here; the mechanism is source-verified but runtime adversarial probes are mandatory (see Follow-Ups).
- **Plaintext HTTP intra-cluster.** Credentials and calendar data travel unencrypted between the caldav pod and the radicale pod. Waived by AGENTS.md Network Policies rule 5 (pre-existing, ADR-0007).
- **Radicale's any-password Basic fallback is PRE-EXISTING and NOT widened.** With the forced header, caldav-mcp traffic can never use the fallback (the header takes precedence); other sources still cannot reach Radicale:8080 except through the unchanged envoy-internal gateway path.

Neutral or operational:

- Long CalDAV syncs are safe: Cilium's Envoy L7 route timeout is 3600s (`http-request-timeout`), stream idle 300s — not Envoy's 15s default.
- Radicale's wsgiref HTTP/1.0 (closes per request) behavior through cilium-envoy is covered by the mandatory runtime checks.
- The L7 rule's destination-side placement keeps the boundary with the resource it protects (destination-owned pattern, ADR-0007).
- The username value appears in the rendered CiliumNetworkPolicy in namespace `radicale` as a plaintext header value; this is accepted because it is a username, not a secret (the password stays in `toolhive-secrets`, namespace `mcp`, and never enters ns-radicale thanks to ESO template filtering).

## Pros and Cons of the Options

### 1. Keep the status quo: through envoy-internal with the ADR-0007 netpol pair

- Pros: zero change; the gateway path already works for other Radicale clients.
- Cons: shares the envoy-internal listener with every other fronted app — a compromised caldav-mcp could attempt DNS rebinding / SNI-vs-Host domain fronting; caldav-mcp cannot complete authentik's forward-auth anyway, so the hop adds exposure without adding usable auth; the netpol pair does not constrain WHICH user the reaching pod claims.
- Rejected: directly contradicts the owner's goal and leaves the impersonation window open.

### 2. REPLACE + DELETE-with-empty-value for the underscore variants (initial sketch)

- Pros: fewer rules than all-REPLACE; superficially removes the underscore variants.
- Cons: cilium/proxy DELETE_ON_MISMATCH with an empty value is a presence match — a present header MATCHES, so nothing is removed; only a never-matching sentinel deletes, and an attacker sending exactly the sentinel keeps it. The smuggling window stays open.
- Rejected: semantically broken; all-REPLACE (four variants) closes the window with no sentinel edge case.

### 3. Cilium HeaderMatch Secret reference (SDS) instead of Flux substitution

- Pros: keeps the username out of the rendered policy plaintext; no vars.yaml change.
- Cons: not the repo idiom (1Password -> ESO -> Secret -> postBuild substitution, AGENTS.md rules 12/13); Cilium policy-secret sync is disabled by default (`enable-policy-secrets-sync=false`, not enabled in this cluster); a secret ref cannot feed a future path regex; `GetSecretString` requires a single-item Secret, forcing a new per-key Secret + ExternalSecret.
- Rejected: more moving parts, against repo convention, and less capable.

### 4. Path-regex path restriction as the primary control

- Pros: defense in depth at the URL level.
- Cons: redundant given a pinned identity plus `owner_only` rights; fragile against caldav-mcp's real request sequence (PROPFIND `/`, `/.well-known/caldav` probe, principal discovery, then `/<username>/...` operations); egrep/POSIX regex constraints add maintenance risk.
- Rejected as primary; documented as an optional future hardening (Decision item 4).

### 5. Switch Radicale to htpasswd with a dedicated MCP user (ADR-0007 option 2)

- Pros: real password auth end to end.
- Cons: breaks the existing gateway forward-auth flow for all current clients; Radicale supports one auth type at a time; violates AGENTS.md rule 13 (preserve existing behavior).
- Rejected: same reasons as ADR-0007; this decision does not require it.

### 6. Reuse the operator's auto-created caldav-sa

- Pros: no new manifest.
- Cons: implicit and invisible in Git; no reviewable identity anchor; security posture favors explicit resources.
- Rejected: the explicit ServiceAccount is the point of the design.

### 7. Direct in-cluster connection + dedicated SA + destination-side SA-based ingress CNP with four-variant X-Remote-User REPLACE (chosen)

- Pros: satisfies every decision driver — identity pinned on the destination side regardless of client claims; no envoy-internal exposure; tight `toEndpoints` egress; existing gateway path untouched; no new cluster components; fail-closed value plumbing; fully reversible (one SA file, one CR field, two CNP edits, one vars addition).
- Cons: first headerMatches usage in this cluster (runtime adversarial probes mandatory); dependency on the pre-existing cilium-envoy DaemonSet for caldav L7; plaintext username value visible in the rendered policy (accepted); a present-but-EMPTY substitution would degrade to presence-match (guarded by checks).
- Chosen: the only option that satisfies the owner's goal end to end.

## Links

Upstream sources (verified 2026-12-23):

- Cilium v1.19.10: https://github.com/cilium/cilium — `pkg/k8s/utils/utils.go` (`SanitizePodLabels`, `io.cilium.k8s.policy.serviceaccount` from `pod.Spec.ServiceAccountName`), `pkg/maps/policymap/policymap.go` (`PolicyKey` includes source Identity + per-entry `ProxyPort`), `pkg/envoy/config/config.go` (`http-request-timeout` 3600s), `pkg/crypto/certificatemanager` (`enable-policy-secrets-sync=false` default)
- cilium/proxy: https://github.com/cilium/proxy — `cilium/network_policy.cc` (`HeaderMatch::allowed`; REPLACE_ON_MISMATCH -> `headers.setCopy`: add-if-absent, overwrite-if-present, collapses duplicates, on the forwarded request; DELETE_ON_MISMATCH empty-value is a presence match)
- ToolHive operator v0.63.0: https://github.com/stacklok/toolhive — `cmd/thv-operator/api/v1beta1/mcpserver_types.go` (`ServiceAccount *string`), `ensureRBACResources` early-return, `cmd/thv-operator/controllers/mcpserver_controller.go` lines ~1146-1159, ~1261-1267, ~2140-2153 (`WithServiceAccount` -> proxy-runner -> StatefulSet)
- Radicale v3.9.3: https://github.com/Kozea/Radicale — `radicale/app/__init__.py` (Basic fallback under `http_x_remote_user`), `auth/http_x_remote_user.py` (`get_external_login` returns the `X-Remote-User` value), `auth/none.py` (`_login` returns the username without a password check)
- External Secrets Operator: template filtering — with `target.template.data` set, the controller emits only the declared template keys

Repository references:

- Record amended by this one: `docs/adr/0007-deploy-caldav-mcp-as-stdio-mcpserver.md`
- caldav MCPServer + egress CNP: `kube/deploy/apps/toolhive/mcp/caldav.yaml`
- New ServiceAccount manifest (this decision): `kube/deploy/apps/toolhive/mcp/caldav-sa.yaml`
- Destination-side ingress CNP (this decision): `kube/deploy/apps/radicale/app/netpol.yaml`
- vars provider for ns-radicale (this decision): `kube/deploy/apps/radicale/vars.yaml`; existing ExternalSecrets: `kube/deploy/apps/toolhive/mcp/es.yaml` (toolhive-secrets), `kube/deploy/apps/radicale/app/es.yaml` (Radicale config)
- Gateway path left unchanged: HTTPRoute/SecurityPolicy extAuth (`kube/deploy/core/ingress/envoy-gateway/forward-auth/`), EnvoyExtensionPolicy Lua (`kube/deploy/apps/radicale/app/envoyextensionpolicy.yaml`), clusterwide `ingress-from-envoy-internal` CCNP (`kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`)
- cilium-envoy DaemonSet: `kube/deploy/core/_networking/cilium/app/hr.yaml` (`envoy.enabled: true`)
- Destination-owned netpol precedent: `kube/deploy/apps/trilium/app/netpol.yaml`, `kube/deploy/apps/sit-ics-go/app/netpol.yaml`; HTTP L7 precedent (`rules.http {}`): thelounge/continuwuity netpols
- Governance: `AGENTS.md` (Network Policies 1-5, rules 4, 12, 13, 15), `.agents/flux.md`, `.agents/security.md`

Related ADRs:

- [ADR-0007](0007-deploy-caldav-mcp-as-stdio-mcpserver.md) — AMENDED by this record: the trust model (netpol pair + any-password Basic fallback) and the connection path (envoy-internal gateway) are replaced by the SA-based L7 header-rewrite model and the direct in-cluster path. ADR-0007's deployment model (operator-managed stdio `MCPServer`, hardening, VirtualMCPServer aggregation, secrets path) is unchanged. ADR-0007 stated: "No follow-up ADR is expected unless the auth model or the deployment model changes; any such change would amend or supersede this record via a new ADR." The auth model has changed, so this record is that amendment.
- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) — source of the ExternalSecret failure-coupling accepted risk this record reuses in its fail-closed/empty-value posture, and of the auto-generated-kustomization mechanism that keeps the new SA file additive.

## Follow-Ups

- Implementation tracking lives outside this ADR (the four files under Scope).
- Mandatory runtime adversarial probes post-merge (owner/lead with cluster access); this is the first headerMatches usage in the cluster:
  1. Missing `X-Remote-User` header -> request succeeds as CALDAV_USERNAME.
  2. Spoofed `X-Remote-User` (any value) -> still authenticated as CALDAV_USERNAME.
  3. Duplicate `X-Remote-User` headers -> collapsed to the single forced value.
  4. All underscore variants (`x-remote-user`, `x-remote_user`, `x_remote-user`, `x_remote_user`) -> all forced.
  5. Cross-user path access (e.g. another user's collection) -> denied by `owner_only`.
  6. Egress confinement: caldav-mcp cannot reach envoy-internal or other apps (only the radicale endpoints on TCP 8080).
  7. Gateway-path regression: envoy-internal -> Radicale (forward-auth, iOS Basic clients, webcal) still works and stays in-kernel (no cilium-envoy redirect for gateway traffic).
  8. Large sync completes (3600s route timeout); Radicale's HTTP/1.0 wsgiref behavior works through cilium-envoy.
- Misconfiguration guards: verify the rendered CNP's forced header value is non-empty and the 1Password `CALDAV_USERNAME` field is non-empty; watch for the post-merge transient where the `radicale-app` Kustomization fails until ESO syncs the var (Flux retries; possible two-phase rollout if konflate chokes on the unresolved placeholder).
- Optional future hardening (not decided here): path-regex restriction under `rules.http` paths (egrep/POSIX, must start with `/`, Envoy dot-segment normalization).
- If the auth model or connection path changes again, amend or supersede this record via a new ADR (immutability rule).