# ADR-0004: Expose the pr-reviewer GitHub Webhook via envoy-external and Adopt Label-Based Shared Network Policies

## Status

Accepted

## Date

2026-12-11

## Deciders

Repo owner (JJGadgets / jj) directed this feature. Verbatim instruction: "make these new netpols changes. also expose the GitHub webhook publicly using envoy-external but only the webhook itself, nothing more. use an authentication secret for the GitHub webhook." This record accompanies the implementation on branch `feat/pr-reviewer-kubernetes` (upstream PR JJGadgets/Biohazard#8899); the pr-reviewer app is not yet deployed or reconciled by Flux. A planning pass verified the decisions against the pinned upstream baseline before implementation (see Links and Context).

## Context

The biohazard cluster runs the self-hosted [misospace/pr-reviewer-action](https://github.com/misospace/pr-reviewer-action) reviewer in operator mode (`kube/deploy/apps/pr-reviewer/`), with the Helm chart and both container images pinned to upstream commit `1799b9f750a28764b0afc441a7e840acbfe50137` (chart 0.1.0, application 3.9.0, bjw-s `common` 5.3.0). The deployment as planned on the branch is outbound-polling only: the controller's webhook intake and webhook Service are disabled (`controller.webhook.enabled: false`, `service.webhook.enabled: false`), reconciliation polls `JJGadgets/Biohazard` every five minutes through the GitHub App, the admin listener (port 8081) and operations dashboard are off, and a ServiceMonitor is not rendered.

The repo owner asked for two coupled changes:

1. Replace the polling-only intake with a real GitHub App webhook exposed **publicly via the envoy-external Gateway** — but "only the webhook itself, nothing more" — and authenticate it with a secret.
2. Rework the app's network policies to follow the repo's netpol rules: replace the two app-specific CiliumNetworkPolicies (`pr-reviewer-controller`, `pr-reviewer-worker`) and the temporary pr-reviewer exception inside llmkube's `llmkube-router-proxy` policy with the AGENTS.md "Network Policies" shape — a namespace-wide deny-all policy plus label-based opt-ins into the existing shared, generalized clusterwide policies (rules 1-4).

Facts verified against the repository and the pinned upstream baseline shaped both decisions:

- **Public ingress path already exists.** The envoy-external Gateway (`kube/deploy/core/ingress/envoy-gateway/gateways/external.yaml`) has a `public` listener bound to hostname `*.jjgadgets.tech` (dedicated `jjgadgets-tech-tls` certificate). The Cloudflare tunnel config (`kube/deploy/core/ingress/cloudflare/tunnel/hr.yaml`) already routes the wildcard `*.${DNS_MAIN}` to `https://envoy-external.ingress.svc.cluster.local:443`. No tunnel or core changes are needed to reach a new subdomain behind that listener.
- **Shared netpol building blocks exist.** `labelled-allow-egress-github` (clusterwide CCNP keyed on `egress.home.arpa/github: allow`) allows the GitHub FQDN family — `github.com`, `*.github.com`, `*.github.dev`, `*.github.io`, `ghcr.io`, `*.ghcr.io`, `*.githubusercontent.com` on 443 TCP/UDP — with L7 DNS proxying; it is a superset of the app-specific controller egress rules. `ingress-from-envoy-external` (CCNP keyed on `ingress.home.arpa/envoy-external: allow`, no port restriction) admits gateway traffic, and the gateway-side `envoy-external` CNP egresses **only** to pods carrying that ingress label — the label is mandatory for the gateway to reach any pod. `cluster-default-kube-dns-egress` selects every pod without `dns.home.arpa/l7: "true"` and allows DNS egress; Cilium policies are additive per direction, so pods without a permissive egress policy are already in egress default-deny.
- **The webhook contract is verified at the pinned commit.** The chart's `values.yaml` at `1799b9f7` defines `controller.webhook` (`enabled`, `port: 8080`, `secret`, `existingSecret` with key `webhook-secret`) and states that the secret is required whenever intake is enabled — "the daemon refuses to serve an unauthenticated intake" (fail-closed). `service.webhook` is a bjw-s `common` passthrough rendering a ClusterIP Service on port 8080. Upstream `daemon.ts` (lines 1062-1089) serves the whole webhook port for the GitHub family without path checks — GitHub App webhook intake is path-agnostic; only the Gitea family gets route checks. The chart at this commit has **no** HTTPRoute template (verified: the template does not exist at the pinned ref; upstream added one later, post-#1768).
- **Worker pod labels are not yet customizable upstream.** misospace/pr-reviewer-action PR #1964 (custom worker pod labels) merged on 2026-12-10 as `9ef607a`, but no release contains it — the latest release, v3.11.2, predates the merge. Worker Jobs therefore cannot carry opt-in labels until upstream releases and this repo re-pins (a chart + image upgrade to the first release containing 9ef607a, chart >= 3.11.3 / common 5.4.0 — a full upgrade that is its own change).
- **Standing repo constraints.** AGENTS.md rules 12-14 (inspect the upstream baseline; keep changes in scope; verify rendered resources against runtime behavior without equating rendering with deployment), `.agents/security.md` secret hygiene (public DNS names are `APP_*` variables stored in 1Password and surfaced via ExternalSecret, never committed in plaintext — security.md line 61), and default-deny network posture (`.agents/networking.md`).

## Decision Drivers

- Push-driven review intake: webhook delivery removes up to five minutes of polling latency per review.
- Minimal public surface: "only the webhook itself, nothing more" — no dashboard, admin, metrics, or other routes exposed.
- Authenticated intake: HMAC-SHA256 signature verification with a fail-closed server contract.
- Secret hygiene: no secret material in Git or the HelmRelease; 1Password → ExternalSecret only.
- Netpol rules 1-4: core policies stay generalized; apps opt in with labels; policies stay as simple as possible.
- Do not break worker review execution mid-migration (workers still need llmkube-router and GitHub API egress).
- Scope discipline: no tunnel or core component changes; prefer existing repository components.
- Reversibility and incrementalism: each layer (process, service, L7, L4, topology) can be tightened or loosened independently; the worker migration can complete later without redoing the controller work.

## Scope

In scope: the architecture of the webhook intake (exposure path, hostname source, authentication, secret flow, layered exposure controls), the pr-reviewer network-policy migration shape (namespace deny-all + label opt-ins), and the boundary of the staged worker migration.

Out of scope: file-by-file mechanics (they live in the PR), execution of the runtime verification items (listed under Consequences), 1Password provisioning and GitHub App configuration mechanics (owner prerequisites), the chart/image re-pin upgrade itself, and any change to other apps or core components.

## Considered Options

1. Status quo: outbound polling only, no public webhook.
2. Webhook on a dedicated hostname with an explicit Cloudflare tunnel rule (the `APP_DNS_FLUX_WEBHOOK` pattern).
3. Webhook on a dedicated hostname under the existing `*.jjgadgets.tech` wildcard → envoy-external `public` listener → repo-side HTTPRoute → chart-rendered webhook Service, with an HMAC secret via 1Password/ExternalSecret. **(Chosen.)**
4. Chart-rendered HTTPRoute for the webhook.
5. Webhook ingress additionally restricted by a CIDR allowlist of GitHub delivery IP ranges.
6. Webhook secret supplied inline in HelmRelease values.
7. Network policies: keep the two app-specific CNPs plus the llmkube exception.
8. Network policies: label-based shared policies, and remove the worker CNP and llmkube exception immediately. **(Chosen: label-based, with the worker part staged.)**

## Decision

We will make one coupled architectural decision for this feature, in two parts.

### Part 1 — Public webhook intake via envoy-external, HMAC-authenticated

We will enable the controller's GitHub App webhook intake (`controller.webhook.enabled: true`, port 8080) and keep reconciliation polling enabled as the missed-webhook fallback. Both platforms are GitHub, so the daemon's single-forge/platform-match invariant holds with both intake paths active.

Exposure path (all existing components, no tunnel or core changes):

1. Cloudflare tunnel wildcard `*.jjgadgets.tech` (the tunnel's existing `*.${DNS_MAIN}` rule) → envoy-external Gateway port 443.
2. envoy-external Gateway `public` listener (hostname `*.jjgadgets.tech`, `jjgadgets-tech-tls`).
3. A repo-side HTTPRoute (the chart at the pinned commit has no HTTPRoute template; the repo-side HTTPRoute follows the toolhive/mcp precedent) bound to the webhook Service.
4. The chart-rendered webhook Service: `backendRefs` name `pr-reviewer`, port 8080 (bjw-s `common` 5.3.0 renders the webhook Service under that name — verified by `helm template` during planning).

Hostname: a dedicated Flux variable `APP_DNS_PR_REVIEWER_WEBHOOK`, a subdomain of the public listener domain, following the security.md pattern for public DNS names — stored in 1Password, surfaced via ExternalSecret, substituted at build time. A dedicated `APP_DNS` plus an explicit tunnel rule was rejected as scope creep (AGENTS.md rule 13): the wildcard already routes to envoy-external.

Routing shape: no path match is needed. GitHub's App webhook intake is path-agnostic (upstream `daemon.ts:1062-1089`: the daemon serves its whole webhook port for the GitHub family; only Gitea-family forges get route checks), so a single hostname-level HTTPRoute is sufficient — the port itself is the webhook surface.

Authentication: HMAC-SHA256 over the raw request body, verified from the `X-Hub-Signature-256` header. The chart contract is fail-closed: intake refuses to serve unauthenticated traffic and requires either `webhook.secret` or `webhook.existingSecret` (verified in the chart values at the pinned commit).

Secret flow (no secrets in Git):

1. The owner provisions `WEBHOOK_SECRET` and `APP_DNS_PR_REVIEWER_WEBHOOK` in the 1Password item `pr-reviewer - biohazard`.
2. A new ExternalSecret `pr-reviewer-webhook` extracts the 1Password item and templates Secret key `webhook-secret`.
3. The controller consumes it via `secretKeyRef` (chart `webhook.existingSecret`).

An inline chart secret is forbidden: it would land in the HelmRelease and therefore in Git.

The owner additionally configures the GitHub App webhook itself (payload URL from `APP_DNS_PR_REVIEWER_WEBHOOK`, selected events, shared secret) — outside the cluster, as a prerequisite.

"Only the webhook itself, nothing more" is enforced in layers, so no single misconfiguration exposes anything else:

- **Process:** the admin listener (8081) stays disabled and the dashboard stays off; the webhook port is the only listener the controller serves.
- **Service:** only the webhook Service exists; the ServiceMonitor stays off (it targets the admin metrics port).
- **L7:** a single HTTPRoute, a single hostname, path-agnostic intake — the port is the surface.
- **L4/netpol:** namespace-wide deny-all ingress plus the `ingress.home.arpa/envoy-external: allow` opt-in; the core envoy-external gateway CNP egresses only to pods carrying that label, so the gateway cannot reach unlabeled pods in this or any other namespace.
- **Topology:** the Cloudflare tunnel terminates at envoy only; no NodePort, LoadBalancer, or direct pod exposure.

No CIDR restriction is applied to the webhook ingress: GitHub's delivery IPs are dynamic published ranges, the repo has no feed to keep them current, HMAC is the authentication, and the repo's own public webhook precedent (the Flux webhook-receiver) applies no CIDR restriction. (openclaw-style `clientCIDRs` SecurityPolicy rules exist for static internal clients such as the owner's IP — a different problem.)

DoS posture: the envoy-external BackendTrafficPolicy applies `requestTimeout: 10s` and a 100Ki `requestBuffer` limit (`gateways/external.yaml`, lines 239-245) against the daemon's 1 MiB body cap; typical GitHub payloads fit. This is flagged for runtime verification, with an optional app-side route-scoped BackendTrafficPolicy as the contingency if needed.

### Part 2 — Netpol migration to label-based shared policies, with a staged worker migration

We will replace the two app-specific CNPs (`pr-reviewer-controller`, `pr-reviewer-worker`, ~54 lines each) and the PR's llmkube exception with the AGENTS.md netpol rules 2-4 shape:

- **One namespace-wide CNP**: `endpointSelector: {}` with `ingress: []` (deny-all ingress for every pod in the namespace).
- **Label opt-ins instead of bespoke policies:**
  - Controller egress: `egress.home.arpa/github: allow` → the shared `labelled-allow-egress-github` CCNP (an FQDN superset of the old app-CNP rules: the full GitHub family on 443 plus L7 DNS).
  - Controller ingress: `ingress.home.arpa/envoy-external: allow` → the shared `ingress-from-envoy-external` CCNP plus the gateway-side egress rule; the label is mandatory for the gateway to reach the pod at all. The CCNP carries no port restriction; this is backstopped by the pod listening only on the webhook port 8080.
  - The controller keeps its existing opt-ins: `egress.home.arpa/apiserver: allow` (`labelled-allow-egress-apiserver`) and `db.home.arpa/pg: pg-home` (`apps-to-pg-home`).
- **No egress default-deny CNP is needed for the app**: `cluster-default-kube-dns-egress` already selects every pod without `dns.home.arpa/l7: "true"` and allows DNS; Cilium policies are additive per direction (Cilium docs, "Endpoint default policy"), so pods without a permissive egress policy remain in egress default-deny and the label CCNPs add exactly the specific allows.

**Staged worker migration (accepted, documented temporary state).** Worker Jobs cannot carry custom labels until upstream PR #1964 is released and this repo re-pins (no release contains it; v3.11.2 predates the 2026-12-10 merge; the re-pin is a full chart + image upgrade to a release containing 9ef607a — chart >= 3.11.3 / common 5.4.0 — and is its own PR). Therefore the worker CNP egress rules (llmkube-router on 8080, `api.github.com` on 443) and the llmkube netpol exception (the pr-reviewer `matchLabels` exception — 2 label lines + 1 comment — accepting `io.kubernetes.pod.namespace: pr-reviewer` + `app.kubernetes.io/managed-by: pr-reviewer-action`) **stay** as documented temporary measures. Removing them now would leave workers with DNS-only egress and break review execution.

Post-re-pin follow-up (separate PR): set `workerExecutor.podLabels` to `{ai.internal/llmkube: allow, egress.home.arpa/github: allow}` — the `llmkube-router-proxy-egress` CCNP covers worker egress to the router and the router's ingress already accepts `ai.internal/llmkube` (the trilium/openclaw/memini mechanism); then delete the worker CNP and revert the llmkube exception.

## Rationale

- **The wildcard path is free.** The tunnel wildcard and the envoy-external `public` listener already exist and already meet at envoy-external:443; a dedicated hostname rides on them with zero core changes, while a dedicated tunnel rule would touch the tunnel config and cluster vars for no security gain (AGENTS.md rule 13).
- **Path-agnostic intake keeps the L7 surface minimal and honest.** Because the daemon serves the whole port for the GitHub family, a path match would add configuration without reducing the surface; the hostname + port combination is the true surface, and it is exactly one webhook endpoint.
- **HMAC is the correct authentication for public webhook intake.** GitHub signs every delivery (`X-Hub-Signature-256`); the chart's fail-closed contract means a misconfigured deployment serves nothing rather than serving unauthenticated intake. A CIDR allowlist would add a maintenance burden (dynamic ranges, no refresh feed) while HMAC already provides integrity and authenticity.
- **Secret hygiene is non-negotiable in this repo.** The 1Password → ExternalSecret → `secretKeyRef` path matches every existing app secret flow and keeps the webhook secret out of Git and the HelmRelease entirely.
- **Label-based netpols follow the repo's own rules.** AGENTS.md netpol rules 1-4 require generalized core policies and label opt-ins; the shared CCNPs already cover GitHub egress and envoy ingress, so the app needs labels, not policies. The ingress label is doubly justified: it is mandatory for gateway reachability, so an "app-local" envoy-ingress rule would be redundant.
- **Default-deny egress needs no app-side policy.** The clusterwide `cluster-default-kube-dns-egress` already denies egress for every unlabeled pod while allowing DNS; adding an app deny-all egress CNP would be dead weight.
- **Staging the worker migration is the only safe sequencing.** Upstream label support is merged but unreleased; removing the worker allowances before the re-pin would break worker egress (DNS-only) and review execution. The exception is small, documented, and time-boxed by the re-pin.
- **The decision is reversible.** Each exposure layer is independent; disabling the webhook is a values change plus removing one HTTPRoute; the netpol shape can be re-tightened or relaxed per label without touching core policies.

## Consequences

Positive:

- Reviews start on webhook delivery instead of up to five minutes of polling latency; polling remains as a silent fallback for missed deliveries.
- Security posture improves: fewer bespoke policies, shared generalized policies, a layered and independently verifiable exposure surface, HMAC-authenticated intake, secret hygiene via 1Password/ExternalSecret, and the admin/dashboard/metrics surfaces stay off.
- The namespace gains a uniform deny-all ingress posture; every future inbound path must be explicitly labeled and routed.
- Core components are untouched: no tunnel, gateway, or shared-policy changes.

Negative:

- A minimal but real public attack surface exists: the webhook hostname is reachable from the internet. Mitigations are HMAC verification, the envoy traffic policy (10s request timeout, 100Ki request buffer), and fail-closed intake; residual risk is accepted.
- The envoy request buffer (100Ki) is smaller than the daemon's 1 MiB body cap; atypical oversized GitHub payloads could be truncated or rejected at the gateway. Flagged for runtime verification; optional route-scoped BackendTrafficPolicy is the contingency.
- The webhook secret is a startup environment snapshot: rotation requires 1Password update → ExternalSecret refresh → controller restart → GitHub App secret update, with a brief 401 window covered by GitHub's delivery redelivery.
- The worker CNP and the llmkube exception remain in place until the re-pin lands — temporary bespoke policy debt with a defined exit.
- The HTTPRoute is a repo-side resource rather than chart-rendered at the pinned commit; at the re-pin (upstream main has a chart HTTPRoute template post-#1768) the route may move into the chart — relevant only then.

Neutral or operational:

- Owner prerequisites before the feature works end-to-end: create `WEBHOOK_SECRET` and `APP_DNS_PR_REVIEWER_WEBHOOK` in the 1Password item, and configure the GitHub App webhook (payload URL, events, secret).
- Runtime verification items that cannot be verified offline (AGENTS.md rule 14), to be confirmed after deployment:
  - kubelet TCP readiness probe against port 8080 under deny-all ingress — cluster precedents (trilium, memini, openclaw) suggest this works; contingency: after observing the probe's identity in `cilium monitor`, add a narrow probe-source ingress rule. Never allow world on 8080.
  - external-dns target annotation: gotosocial's records use `DNS_CF` while the Gateway uses `DNS_MAIN_CF`; verify the new record against working records before trusting it.
  - existence of the wildcard `*.jjgadgets.tech` DNS record.
  - a real GitHub webhook delivery with HMAC verification end-to-end.
- The staged worker migration follow-up is a separate PR: full chart + image re-validation under common 5.4.0, including re-verification of the webhook Service name rendered by the newer common library.

## Alternatives Considered

### 1. Status quo: outbound polling only

- Pros: zero public surface; already implemented on the branch.
- Cons: up to five minutes of intake latency per review; the owner explicitly requested public webhook intake.
- Rejected by owner decision. Polling is retained inside the chosen option as the missed-webhook fallback, so nothing is lost.

### 2. Dedicated hostname plus explicit tunnel rule (APP_DNS_FLUX_WEBHOOK pattern)

- Pros: a named tunnel rule makes the exposure visible at the tunnel layer; matches the Flux webhook-receiver precedent.
- Cons: requires a tunnel config change and a new cluster var rule in core components — scope creep for a hostname the wildcard already covers; two places to maintain instead of one.
- Rejected: AGENTS.md rule 13 (keep changes in scope; prefer existing components). The wildcard `*.jjgadgets.tech` → envoy-external path already exists and needs no changes.

### 3. Wildcard hostname, repo-side HTTPRoute, ExternalSecret HMAC (chosen)

- Pros: zero core changes; one HTTPRoute and one ExternalSecret; HMAC authentication with a fail-closed chart contract; follows the toolhive/mcp repo-side HTTPRoute precedent and the security.md `APP_DNS` pattern.
- Cons: the route lives in the app directory rather than the chart at the pinned commit; the public surface exists at all (mitigated in layers).
- Chosen: best fit for every decision driver.

### 4. Chart-rendered HTTPRoute

- Pros: the route travels with the chart and is re-validated on every upgrade.
- Cons: unavailable at the pinned commit — the chart has no HTTPRoute template at `1799b9f7` (verified); upstream added one later (post-#1768).
- Rejected for now on availability grounds; relevant again only at the re-pin, when moving the route into the chart should be reconsidered.

### 5. CIDR allowlist for webhook ingress

- Pros: would drop non-GitHub-range traffic before it reaches the gateway.
- Cons: GitHub delivery IPs are dynamic published ranges; the repo has no feed to keep them current; a stale allowlist would silently break deliveries; HMAC already authenticates every delivery. The repo's Flux webhook-receiver precedent applies no CIDR restriction; openclaw's `clientCIDRs` rules exist for static internal clients, a different problem.
- Rejected: maintenance burden without a security gain over HMAC.

### 6. Inline webhook secret in HelmRelease values

- Pros: simplest wiring.
- Cons: the secret would be committed to Git and stored in the HelmRelease — a direct violation of the repo's secret hygiene rules.
- Rejected as forbidden.

### 7. Keep the two app-specific CNPs (status quo)

- Pros: already written; policies are explicit per component.
- Cons: bespoke policies duplicate what the shared CCNPs already provide and violate AGENTS.md netpol rules 1-4 (generalized core policies, label opt-ins, simplicity); the llmkube exception adds paired maintenance.
- Rejected: the label-based shape achieves the same boundaries with fewer, simpler, generalized policies.

### 8. Remove the worker CNP and llmkube exception immediately

- Pros: cleanest end state in one change.
- Cons: worker Jobs cannot carry opt-in labels until upstream PR #1964 is released and re-pinned (v3.11.2 predates the merge); removing the allowances now would leave workers with DNS-only egress and break review execution.
- Rejected on sequencing grounds: the exception stays as a documented temporary measure until the re-pin PR completes the worker migration.

## Links

Repository references:

- App: `kube/deploy/apps/pr-reviewer/` (app HelmRelease, netpol, ExternalSecrets, README)
- envoy-external Gateway, `public` listener, BackendTrafficPolicy: `kube/deploy/core/ingress/envoy-gateway/gateways/external.yaml`
- Gateway-side netpol and `ingress-from-envoy-external` CCNP: `kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`
- Shared label egress CCNPs (incl. `labelled-allow-egress-github`): `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml`
- Cluster DNS/default-deny egress: `kube/deploy/core/_networking/cilium/netpols/cluster-default-kube-dns.yaml`
- llmkube router policies (exception block, `llmkube-router-proxy-egress` CCNP): `kube/deploy/apps/llmkube/app/netpol.yaml`
- Cloudflare tunnel ingress rules: `kube/deploy/core/ingress/cloudflare/tunnel/hr.yaml`
- Repo-side HTTPRoute precedent: `kube/deploy/apps/toolhive/mcp/httproute.yaml`
- Flux webhook-receiver (dedicated `APP_DNS_FLUX_WEBHOOK`, no CIDR restriction): `kube/deploy/core/flux-system/webhook/`
- `ai.internal/llmkube` opt-in users: trilium, openclaw, memini, deeptutor, toolhive HelmReleases
- Policy and security guidance: `AGENTS.md` (Network Policies, Agent Rules 12-14), `.agents/security.md` (secret hygiene, line 61), `.agents/networking.md`, `.agents/app-deployment.md`, `.agents/flux.md`

Upstream references (verified 2026-12-11):

- Pinned chart values (webhook contract, fail-closed secret requirement, admin/dashboard, reconcile, `service.webhook`): https://raw.githubusercontent.com/misospace/pr-reviewer-action/1799b9f750a28764b0afc441a7e840acbfe50137/deploy/charts/pr-reviewer/values.yaml
- Path-agnostic webhook intake: upstream `daemon.ts` lines 1062-1089 (GitHub family serves the whole port; only Gitea family gets route checks)
- Worker pod labels: misospace/pr-reviewer-action PR #1964, merged 2026-12-10 as `9ef607a`; unreleased as of v3.11.2

Related ADRs:

- No prior ADR governs this topic; this is the first record for the pr-reviewer app. Numbering continues the global sequence: ADR-0001 (gVisor) is collocated at [kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md), and ADR-0002/ADR-0003 (web-search MCP providers) established the docs/adr convention in this record's sibling work — `NNNN-<slug>.md` filenames, `ADR-NNNN: <title>` headings, and the status vocabulary Proposed | Accepted | Rejected | Deprecated | Superseded — on an unmerged branch, so they are referenced by number only until that branch merges. The controller and worker Jobs continue to run under gVisor; this ADR does not change runtime isolation.

## Follow-Ups

- Staged worker migration (separate PR, after the first upstream release containing #1964): re-pin chart + images to a release containing 9ef607a (chart >= 3.11.3, common 5.4.0) with full re-validation (including webhook Service name re-verification under the newer common library), set `workerExecutor.podLabels` to `{ai.internal/llmkube: allow, egress.home.arpa/github: allow}`, delete the worker CNP, and revert the llmkube exception.
- Runtime verification items listed under Consequences, executed after deployment.
- No follow-up ADR is expected unless the exposure model changes (e.g., a different gateway, path-based routing, or CIDR restrictions are adopted); any such change would amend or supersede this record via a new ADR.
