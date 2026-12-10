# ADR-0005: Expose the GitHub Webhooks via envoy-external with Authentication Secrets

## Status

Accepted

## Date

2026-12-11

## Deciders

Repo owner (JJGadgets / jj) directed this feature and made the key choices via an agent-led Q&A; the agent documented the decisions for traceability.

## Context

ADR-0004 replaces the flux-local CI workflow with the in-cluster konflate web app. Two inbound GitHub webhooks must work for the new flow. The owner decided both are required and are not mutually exclusive:

1. **konflate webhook.** konflate accepts POST /hooks, authenticated with KONFLATE_WEBHOOK_SECRET (GitHub HMAC signature verification); the secret unset means the endpoint returns 501. A delivery drives an immediate PR re-render in konflate. The missed-webhook backstop is refreshInterval 30m (ADR-0004). The konflate v0.7.2 README recommends Pull request events, with optional check_run and check_suite; Pushes are not needed.
2. **Flux notification Receiver webhook.** The flux-system Receiver 'github' (kube/deploy/core/flux-system/webhook/receiver.yaml; notification.toolkit.fluxcd.io/v1; events ping and push; secretRef webhook-token-github; resources: GitRepository flux-system) triggers an immediate GitRepository reconciliation on push. The endpoint path is /hook/sha256sum(token+name+namespace), verified from the Flux documentation; the WIP ingress's PathPrefix /hook/ match is correct. The secret is the webhook-token-github Secret, with token ${SECRET_FLUX_WEBHOOK_GITHUB} (webhook/secret-token.yaml, postBuild-substituted from biohazard-secrets).

The traffic path today: public DNS is Cloudflare-proxied, and inbound public traffic reaches the cluster through the cloudflared tunnel DaemonSet (kube/deploy/core/ingress/cloudflare/tunnel/hr.yaml, HelmRelease cloudflared; tunnel config in values). There are no inbound firewall ports.

The work-in-progress flux webhook exposure had two parts: an nginx networking.k8s.io Ingress (ingressClassName nginx-internal, host ${APP_DNS_FLUX_WEBHOOK}, path /hook/) and an explicit tunnel rule sending ${APP_DNS_FLUX_WEBHOOK} DIRECTLY to http://webhook-receiver.flux-system.svc.cluster.local:80, bypassing Envoy Gateway entirely. The webhook-receiver Service (port 80, targetPort 59292) is created by the Flux bootstrap manifests (kube/bootstrap/flux/flux-install-localhost.yaml: notification-controller runs with --receiverAddr=:59292, and the Service webhook-receiver is patched to port 80 / targetPort 59292).

The repo runs two Envoy Gateway instances (kube/deploy/core/ingress/envoy-gateway/gateways/): envoy-internal for internal apps, and envoy-external, which is internet-reachable. The envoy-external listeners are http:80 (same namespace), external:443 (HTTPS, all namespaces, certificates short-domain-tls for ${DNS_SHORT} and *.${DNS_SHORT}, and long-domain-tls for *.${DNS_MAIN} and *.oopsies4.${DNS_MAIN}), and public:443 (hostname *.jjgadgets.tech, certificate jjgadgets-tech-tls). Apps attach to a gateway with HTTPRoute parentRefs and sectionName.

The owner decision (goal): "use envoy-external for webhook only (everything else stays internal)". This ADR records how both webhooks are exposed through envoy-external, how their secrets are handled, and the network-policy corrections this requires in the default-deny repo.

## Decision Drivers

- Both webhooks must work: konflate re-render on PR events, Flux GitRepository reconciliation on push events.
- One consistent ingress model: all public routing through Envoy Gateway, not per-app bypasses.
- Path-scoped exposure: only the webhook paths are public; konflate's UI and all other flux and konflate surfaces stay internal.
- No inbound firewall ports: Cloudflare-proxied DNS plus the cloudflared tunnel stays in front.
- Secret hygiene: both webhook secrets live only in 1Password and never in Git.
- Least privilege and defense in depth: the apps verify the webhook secrets themselves (HMAC and token), so the gateway need not authenticate; default-deny netpols are corrected to the real ports.
- Simplicity: reuse existing shared components (envoy-external, external-dns, label-based netpols); add no new shared infrastructure.

## Scope

In scope: how the two inbound GitHub webhooks reach the cluster; the routing model (Cloudflare tunnel, tunnel rule retarget, envoy-external, path-scoped HTTPRoutes); webhook secret handling; the netpol corrections this change requires; and the Flux Kustomization wiring.

Out of scope: the GitHub-side webhook configuration (payload URLs, secrets, event selection), which is a manual repo-admin step documented in the PR runbook; the konflate app deployment itself (ADR-0004); the Flux Receiver resource and its Secret (unchanged); generalization of core netpols (they stay generalized per AGENTS.md rule 1); and any non-webhook ingress path.

## Considered Options

1. Status quo WIP: nginx-internal Ingress plus a direct cloudflared to webhook-receiver tunnel rule.
2. Direct internet ingress to envoy-external (no Cloudflare, no tunnel).
3. Keep per-app service exposure in the tunnel (extend the direct rules for konflate).
4. Cloudflare-proxied tunnel, retargeted to envoy-external, serving each webhook through a path-scoped HTTPRoute, with secrets verified at the app. **(Chosen.)**

## Decision

We will keep Cloudflare in front (proxied DNS plus the cloudflared tunnel; no inbound firewall ports), but retarget the tunnel rules so the webhook hostnames reach envoy-external, and serve each webhook through a path-scoped HTTPRoute.

Tunnel rules (kube/deploy/core/ingress/cloudflare/tunnel/hr.yaml values):

- ${APP_DNS_FLUX_WEBHOOK} goes to https://envoy-external.ingress.svc.cluster.local:443 with originServerName ${APP_DNS_FLUX_WEBHOOK}. This replaces the direct webhook-receiver rule.
- A new rule for ${APP_DNS_KONFLATE_WEBHOOK} goes to the same envoy-external service with originServerName ${APP_DNS_KONFLATE_WEBHOOK}.

HTTPRoutes:

- webhook-receiver (namespace flux-system): parentRef envoy-external with sectionName external, host ${APP_DNS_FLUX_WEBHOOK}, PathPrefix /hook/ to Service webhook-receiver:80. This replaces the deleted nginx Ingress. webhook/ingress.yaml is deleted; the webhook directory keeps receiver.yaml and secret-token.yaml. No kustomization.yaml is needed: flux kustomize-controller auto-generates one for plain-YAML directories (verified; the same pattern ADR-0002 records for toolhive/mcp).
- konflate-webhook (namespace konflate): parentRef envoy-external with sectionName external, host ${APP_DNS_KONFLATE_WEBHOOK}, PathPrefix /hooks to Service konflate:8080. Only the webhook path is exposed; konflate's UI route stays on envoy-internal (sectionName internal, host ${APP_DNS_KONFLATE}).

Hostname assumption (flagged for owner confirmation): ${APP_DNS_KONFLATE_WEBHOOK} is a new 1Password variable, and the assumption is that it is a subdomain of ${DNS_MAIN}, so it matches the external listener with the long-domain-tls certificate. If the hostname is instead under *.jjgadgets.tech, the route must use sectionName public instead.

DNS: both routes carry the external-dns annotations matching the WIP ingress pattern: target ${DNS_MAIN_CF}, cloudflare-proxied "true".

Network policy corrections (default-deny repo; label-based opt-in per AGENTS.md):

- kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml: the CNP 'envoy-external' (gateway pods) has an egress rule to flux-system pods labelled app=notification-controller on ports 9292 and 80. This is wrong: the receiver listens on 59292 in this cluster (the localhost bootstrap patch). Fix it to port 59292. Keep the explicit rule, because notification-controller carries no repo pod labels.
- konflate pod labels (app/hr.yaml podLabels): ingress.home.arpa/envoy-external: allow and ingress.home.arpa/envoy-internal: allow (the clusterwide CCNPs ingress-from-envoy-external and ingress-from-envoy-internal then allow the matching gateway pods, with no port restrictions); egress.home.arpa/internet: allow (owner decision; it covers the forge API, git, and Helm/OCI chart sources, including GitHub FQDNs and non-GitHub chart hosts, minus RFC1918; see ADR-0004); prom.home.arpa/kps: allow (VictoriaMetrics scrape). A default-deny CNP for the konflate namespace (same-namespace only) follows the repo pattern.
- kube/deploy/core/ingress/cloudflare/tunnel/netpol.yaml: remove the two now-dead egress rules (flux-system notification-controller 9292 and 80; host/remote-node 59292). cloudflared reaches only the ingress namespace now, and 443 and 10443 are already allowed.
- The flux-system namespace CNP (kube/deploy/core/_networking/cilium/netpols/flux.yaml) already allows ingress from any endpoint, so the receiver is reachable. The policy's over-breadth is pre-existing and out of scope: core netpols stay generalized per AGENTS.md rule 1.

Secret hygiene: both webhook secrets live only in 1Password and reach the cluster through ExternalSecret or postBuild substitution, never in Git.

- KONFLATE_WEBHOOK_SECRET: 1Password item "konflate - biohazard", then Secret konflate-secrets, then the chart's secret.existingSecret envFrom (ADR-0004).
- SECRET_FLUX_WEBHOOK_GITHUB: 1Password biohazard-secrets, then the webhook-token-github Secret in flux-system.

GitHub-side webhook configuration (payload URLs, secrets, event selection: Pull request events plus optional check_run and check_suite for konflate; push events for the Flux Receiver) is a manual repo-admin step documented in the PR runbook.

Kustomization wiring: zzz-flux-webhook (kube/deploy/core/flux-system/ks.yaml) changes dependsOn from 1-core-ingress-nginx-app to envoy-gateway-gateways (namespace ingress), and keeps 1-core-ingress-cloudflare-tunnel and 1-core-dns-external-dns-app. The konflate-app Kustomization dependsOn crds; global patches add the rest.

## Rationale

- The owner decision is explicit: use envoy-external for webhook only, everything else stays internal. Option 4 is the only option that satisfies this: one gateway, path-scoped routes, no bypasses.
- The WIP approach (option 1) was inconsistent with the envoy-centric ingress model and covered only the flux webhook. nginx-internal is an internal class, so public reachability came from the tunnel bypass anyway.
- Option 2 would require inbound firewall pinholes and public exposure of the gateway. Firewall changes live outside GitOps, and the attack surface grows. The tunnel plus Cloudflare keeps the cluster free of inbound ports.
- Option 3 duplicates routing logic outside Envoy Gateway, skips gateway TLS and policies, and contradicts the owner decision.
- Verifying secrets at the app is the right trust boundary: konflate checks the GitHub HMAC signature and the Flux Receiver checks the token itself. The gateway only routes, which keeps the exposure surface small and the app behavior unchanged.
- The netpol corrections make the policies match reality (port 59292, no dead tunnel rules) while keeping the default-deny posture and label-based opt-in.
- Backstops limit the availability risk: flux reconciles GitRepository on a 10m interval, and konflate re-renders on a 30m refreshInterval, so a missed webhook delivery delays results but does not block them.

## Pros and Cons of the Options

### 1. Status quo WIP: nginx-internal Ingress plus direct tunnel rule

- Pros: the flux webhook already worked this way.
- Cons: bypasses Envoy Gateway; inconsistent with the envoy-centric ingress model; covers only the flux webhook; nginx-internal is an internal class, so public reachability depended on the tunnel bypass anyway; konflate would need a second bypass.
- Rejected: inconsistent model, incomplete coverage.

### 2. Direct internet ingress to envoy-external (no Cloudflare, no tunnel)

- Pros: fewer hops; no tunnel dependency.
- Cons: requires inbound firewall pinholes; exposes the gateway directly to the internet; firewall changes live outside GitOps.
- Rejected: attack surface and firewall changes outside GitOps contradict the repo's security posture.

### 3. Keep per-app service exposure in the tunnel (extend direct rules for konflate)

- Pros: minimal change to the existing pattern.
- Cons: bypasses Envoy Gateway TLS and policies; duplicates routing logic in the tunnel config; contradicts "use envoy-external for webhook only".
- Rejected: contradicts the owner decision and the ingress model.

### 4. Cloudflare-proxied tunnel, retargeted to envoy-external, path-scoped HTTPRoutes (Chosen)

- Pros: one consistent ingress model for both webhooks; path-scoped exposure; no inbound firewall ports; external-dns keeps DNS in sync; the apps verify their own secrets; netpol ports corrected to reality.
- Cons: webhook availability depends on cloudflared and envoy-external health (backstops: flux interval 10m, konflate refreshInterval 30m); tunnel config lives in a HelmRelease values block, so changes roll the DaemonSet; the hostname assumption (${DNS_MAIN} subdomain) needs owner confirmation.
- Chosen: owner decision; best fit for every decision driver.

## Consequences

Positive:

- One consistent ingress model (Envoy Gateway) for both webhooks.
- Path-scoped exposure: the konflate UI and all other flux and konflate surfaces stay internal.
- Webhook secrets are verified by the apps themselves (HMAC and token); the gateway need not authenticate.
- No inbound firewall ports; Cloudflare proxy and tunnel stay in front.
- external-dns keeps DNS in sync for both webhook hostnames.
- Netpol ports are corrected to reality (59292), and dead tunnel egress rules are removed.

Negative:

- Webhook availability depends on cloudflared tunnel health and envoy-external health. Backstops: the flux interval of 10m and konflate's refreshInterval of 30m; GitHub webhook delivery retries mitigate transient failures.
- The tunnel config lives in a HelmRelease values block, so rule changes roll the cloudflared DaemonSet.
- The ruleset and automerge interaction is documented in ADR-0004; webhook delivery affects when konflate posts statuses, not the automerge gate itself.
- The hostname assumption for ${APP_DNS_KONFLATE_WEBHOOK} (subdomain of ${DNS_MAIN}) is flagged for owner confirmation; a *.jjgadgets.tech hostname would require sectionName public instead.

Neutral:

- The Flux Receiver and its Secret are unchanged.
- Removing the nginx Ingress does not affect other nginx-internal users; only this route used it.
- GitHub-side webhook configuration stays a manual repo-admin step in the PR runbook.

## Links

External:

- konflate (webhook POST /hooks and KONFLATE_WEBHOOK_SECRET): https://github.com/home-operations/konflate
- Flux notification Receivers (endpoint path /hook/sha256sum(token+name+namespace)): https://fluxcd.io/flux/components/notification/receivers/

Repository references:

- kube/deploy/core/flux-system/webhook/ (receiver.yaml, secret-token.yaml; ingress.yaml deleted by this change)
- kube/deploy/core/ingress/envoy-gateway/gateways/external.yaml (envoy-external listeners)
- kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml (port fix 9292+80 to 59292)
- kube/deploy/core/ingress/cloudflare/tunnel/{hr.yaml,netpol.yaml} (tunnel retarget; dead egress rules removed)
- kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml (shared internet egress label)
- kube/bootstrap/flux/flux-install-localhost.yaml (receiverAddr=:59292; webhook-receiver Service port 80 to targetPort 59292)
- .agents/networking.md (networking stack reference)

Related ADRs:

- ADR-0004: Migrate PR Review/Diff CI from flux-local to In-Cluster konflate — companion record; ADR-0004 defers the webhook exposure decision to this ADR.
- ADR-0002: Integrate Hosted Web-Search MCP Providers — establishes the docs/adr/ convention and the kustomize-controller auto-generation pattern this change relies on.
