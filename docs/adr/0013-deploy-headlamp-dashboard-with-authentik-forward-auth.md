# ADR-0013: Deploy the Headlamp Kubernetes Dashboard to biohazard, Gated by Authentik Forward-Auth at Envoy Gateway, Acting as cluster-admin via Its Own ServiceAccount

## Status

Accepted

## Date

2026-12-29

## Deciders

Repo owner (JJGadgets / jj) directed the deployment and decided the auth model and RBAC scope on 2026-12-29; an agent implemented the manifests per AGENTS.md. This record accompanies the implementation PR and is documented here for traceability. Owner decisions of 2026-12-29: (1) secure Headlamp with Authentik forward-auth at Envoy Gateway — the repo's established SSO pattern — plus Headlamp's `-unsafe-use-service-account-token` flag so Headlamp authenticates to the Kubernetes API with its own ServiceAccount; (2) bind that ServiceAccount to the `cluster-admin` ClusterRole, with access intended to be gated by an Authentik-side whitelist/policy restricted to the Kubernetes administrators who are meant to act as cluster-admin. The implementation PR also notes the deviation from the official Headlamp Helm chart in favor of the canonical app-template scaffold, per AGENTS.md rule 12.

## Context

The biohazard cluster has no web-based Kubernetes dashboard. Cluster administration is done with kubectl and k9s from the owner's machines; a browser dashboard would make cluster inspection and day-2 operations convenient from any device on the LAN/VPN.

Headlamp (https://headlamp.dev, https://github.com/headlamp-k8s/headlamp) is the CNCF-incubated Kubernetes dashboard chosen for this. Facts verified against upstream and this repository on 2026-12-29 before deciding (see Links):

1. Headlamp v0.47.0 is the latest release as of 2026-12-29. The container image is ghcr.io/headlamp-k8s/headlamp:v0.47.0; the digest pin will be set at implementation time in the manifests and is deliberately NOT stated here (it must never be fabricated).
2. Headlamp's default listen port is 4466. The app is stateless: it needs no PVC and no database — session and cluster state live in the browser and the API server.
3. In-cluster mode is Headlamp's designed deployment shape for a dashboard running inside the cluster it administers: the `-in-cluster` flag plus `automountServiceAccountToken` makes Headlamp use its pod's ServiceAccount token against the kube-apiserver.
4. The canonical scaffold kube/templates/test/ (bjw-s app-template via an app-local OCIRepository + Flux HelmRelease, internal-only HTTPRoute on envoy-internal, DNS via the k8s-gateway fallthrough with the `${APP_DNS_*}` postBuild substitution pattern) is the repo's standard for new apps (AGENTS.md rule 12); the paca deployment is the closest full precedent (ADR-0007).
5. The repo's established SSO pattern for internal apps is Authentik forward-auth at Envoy Gateway: the existing component kube/deploy/core/ingress/envoy-gateway/forward-auth/ (SecurityPolicy with `extAuth` to authentik:9000 at path /outpost.goauthentik.io/auth/envoy, `failOpen: false`, `recomputeRoute: true`, Cookie forwarded, authentik identity headers echoed back) is attached to an app's HTTPRoute via the `${AUTH_ROUTE}` substitution, and the app's namespace is allow-listed in the ReferenceGrant in ns authentik. Seven apps already use it: deeptutor, konflate, firefly, openclaw, navidrome (media), silverbullet, and radicale. A cross-namespace SecurityPolicy backendRef needs that ReferenceGrant entry — the headlamp namespace must be added to kube/deploy/apps/authentik/app/referencegrant.yaml.
6. Headlamp's native OIDC support works by authenticating the user against an OIDC provider and then forwarding the user's ID token to the kube-apiserver, which must be OIDC-aware to accept it. Verified: the apiServer `extraArgs` in kube/clusters/biohazard/talos/talconfig.yaml contain NO OIDC flags — the only apiServer extraArg is `audit-log-path: /dev/null`. Native Headlamp OIDC would therefore require a Talos control-plane change (kube-apiserver `oidc-issuer-url`/`oidc-client-id`/`oidc-username-claim` etc.) first; without it, Headlamp sign-in would succeed against authentik but the API server would reject every user token.
7. Headlamp supports `-unsafe-use-service-account-token`: with it, Headlamp ignores per-user credentials and authenticates to the kube-apiserver using the pod's own mounted ServiceAccount token, while the frontend auth is handled externally (e.g. by a forward-auth proxy). This decouples "who is the human" (authentik) from "what identity does the API call carry" (the headlamp ServiceAccount).

The owner mandated the deployment (Headlamp into biohazard) and, on 2026-12-29, chose the forward-auth + own-ServiceAccount auth model over native OIDC precisely because of Context fact 6: no Talos OIDC change exists yet, and adding one is a control-plane operation that should not be a prerequisite for a dashboard. The owner also chose cluster-admin RBAC for the ServiceAccount, on the rationale that access is intended to be gated by an Authentik-side whitelist/policy restricted to the actual Kubernetes administrators who are meant to act as cluster-admin.

## Decision Drivers

- Provide a browser-based Kubernetes dashboard for cluster administration, internal-only (homelab posture: nothing exposed on envoy-external by default).
- Reuse the repo's established SSO pattern (Authentik forward-auth at Envoy Gateway) rather than inventing a per-app auth path; no per-app Authentik OIDC client should be needed.
- Do not require a Talos control-plane change (kube-apiserver OIDC flags) as a prerequisite for shipping the dashboard.
- Respect the canonical scaffold (AGENTS.md rule 12): app-template OCIRepository + HelmRelease, internal HTTPRoute, label-based netpol opt-ins, PSA labels, no custom scripts or sidecars (rules 12–13).
- Supply chain: digest-pinned images, Renovate-trackable chart and image updates.
- Give the dashboard real administrative power (cluster-admin) because its intended users are the cluster administrators — but record the security consequences of that choice honestly.
- Minimize blast radius: stateless app, no PVC, no database, no new components, one ReferenceGrant entry in ns authentik as the only shared-file change.

## Scope

In scope: the Headlamp deployment architecture on biohazard — scaffold/chart choice, version and image pinning policy, exposure topology, the auth model (forward-auth + own ServiceAccount token), the RBAC decision (cluster-admin) with its prerequisite gating and audit-identity consequences, and the future direction (kube-apiserver OIDC).

Out of scope: Headlamp application configuration beyond deployment wiring (plugins, per-user UI preferences), the Authentik outpost internals, the envoy-internal Gateway/SecurityPolicy components themselves (untouched — only referenced via the existing `${AUTH_ROUTE}` pattern), any Talos change (explicitly deferred, see Follow-Ups), and any other app.

## Considered Options

1. Deploy via the canonical scaffold: bjw-s app-template (HelmRelease → OCIRepository chart) from kube/templates/test/. **(Chosen.)**
2. Deploy via the official Headlamp Helm chart.
3. Headlamp v0.47.0, image digest-pinned at implementation. **(Chosen.)**
4. Authentication: Authentik forward-auth at Envoy Gateway (existing `${AUTH_ROUTE}` pattern) + `-unsafe-use-service-account-token`. **(Chosen — owner, 2026-12-29.)**
5. Authentication: Headlamp's native OIDC against authentik (per-app OIDC client).
6. Authentication: no SSO at all (Headlamp token/ServiceAccount login only, no forward-auth gate).
7. RBAC: ClusterRoleBinding of the headlamp ServiceAccount to `cluster-admin`. **(Chosen — owner, 2026-12-29.)**
8. RBAC: leave the default least-privilege headlamp ServiceRole or a hand-tuned custom Role (view-first).
9. Exposure: internal-only HTTPRoute on envoy-internal with DNS via the k8s-gateway fallthrough. **(Chosen.)**
10. Exposure: HTTPRoute on envoy-external (public).

## Decision

We will deploy Headlamp v0.47.0 to biohazard with the following decisions:

1. **Canonical scaffold, not the official Headlamp chart.** Deploy through bjw-s app-template via an app-local OCIRepository + Flux HelmRelease, scaffolded from kube/templates/test/ — the shape every other app in the repo uses and the pin the canonical template standardizes on (the paca precedent, ADR-0007 decision 1). The official Headlamp Helm chart is rejected; the implementation PR documents this deviation from upstream's own chart explicitly, per AGENTS.md rule 12 (the canonical template overrules existing examples, and any deviation requires explicit justification — here the justification is uniformity with the repo's one chart shape and Renovate tracking). The app is stateless: a single Deployment, no PVC, no database.

2. **Headlamp v0.47.0, digest-pinned at implementation.** v0.47.0 is the latest release as of 2026-12-29. The image ghcr.io/headlamp-k8s/headlamp:v0.47.0 is pinned with its digest in the manifests; the digest value is fetched live at implementation time and recorded there, not in this ADR (a digest must never be fabricated or carried from memory). Renovate tracks the image and chart thereafter, per repo convention.

3. **In-cluster mode on port 4466.** Headlamp runs with `-in-cluster` and `automountServiceAccountToken: true`, the designed shape for a dashboard inside the cluster it administers (Context facts 2–3). The Service exposes the default port 4466.

4. **Authentik forward-auth at Envoy Gateway + `-unsafe-use-service-account-token` (owner, 2026-12-29).** The HTTPRoute is protected by the existing forward-auth component (kube/deploy/core/ingress/envoy-gateway/forward-auth/) via the `${AUTH_ROUTE}` substitution: Envoy Gateway calls authentik:9000 at /outpost.goauthentik.io/auth/envoy with `failOpen: false`, so an unauthenticated request never reaches Headlamp. Headlamp itself runs with `-unsafe-use-service-account-token` so it authenticates to the kube-apiserver with its own ServiceAccount (decision 7) instead of per-user credentials. This is the repo's established SSO pattern, already used by seven apps (Context fact 5); it needs no per-app Authentik OIDC client — only the standard authentik application/outpost wiring — and the single shared-file change is adding the headlamp namespace to the ReferenceGrant in ns authentik (kube/deploy/apps/authentik/app/referencegrant.yaml). The flag name says "unsafe"; it is unsafe exactly in the way decision 7 describes (shared API identity), and that tradeoff is owned here explicitly.

5. **Internal-only exposure on envoy-internal.** One HTTPRoute on the envoy-internal Gateway (sectionName internal), DNS via the k8s-gateway fallthrough using the `${APP_DNS_HEADLAMP}` substitution pattern. No envoy-external route: a dashboard that can act as cluster-admin is the worst possible candidate for public exposure.

6. **cluster-admin ClusterRoleBinding for the headlamp ServiceAccount (owner, 2026-12-29).** The headlamp ServiceAccount is bound to the `cluster-admin` ClusterRole. Rationale: access is intended to be gated by an Authentik-side whitelist/policy restricted to the actual Kubernetes administrators who are meant to act as cluster-admin — the dashboard's users are the cluster admins, and a read-only or hand-tuned Role would defeat the purpose on day one.

   **REQUIRED PREREQUISITE (not optional).** The forward-auth gate alone admits ANY valid Authentik session: anyone who can authenticate to authentik reaches the dashboard, and with decision 7 they reach it as cluster-admin. Until the Authentik-side group/policy restriction on the Headlamp application is in place, the live exposure is cluster-admin for every authentik-authenticated user. The restriction is therefore a required prerequisite before this deployment goes live, not a hardening nicety; it is recorded as a Follow-Up gate.

7. **Shared API identity is an accepted consequence.** Every Kubernetes API action performed through Headlamp is attributed to the headlamp ServiceAccount in the API server's view; per-user identity is lost. Mitigations recorded: the internal-only route (no public surface), PSA restricted for the headlamp namespace, `readOnlyRootFilesystem: true`, no external exposure, and the planned future restoration of per-user identity (Context fact 6 / Follow-Ups).

8. **Kube-apiserver OIDC is deferred, not adopted here.** Native Headlamp OIDC and kubectl OIDC both require OIDC flags on the Talos kube-apiserver, which do not exist (Context fact 6). Adding them is the owner's stated long-run direction (Follow-Ups); it does not gate this deployment.

## Rationale

- The scaffold choice follows AGENTS.md rule 12 mechanically: kube/templates/test/ is canonical, the official Headlamp chart is an "existing example" at best, and uniformity gives every app the same render shape, conformance checks, and Renovate treatment. Headlamp needs no upstream lifecycle machinery (migrations, bundled dependencies) that would justify an upstream chart — it is a stateless single-binary app, the easiest case for app-template.
- Forward-auth is the repo's established SSO pattern (seven apps, one existing core component, one variable), so Headlamp adds no new auth surface to the cluster. `failOpen: false` means the gate fails closed.
- `-unsafe-use-service-account-token` is the only configuration that makes forward-auth and Headlamp compose without a control-plane change: authentik answers "who is the human" at the edge, and Headlamp's API calls carry the pod's ServiceAccount identity, which the API server already trusts via normal RBAC. Native OIDC would fail at the API server (no OIDC flags — Context fact 6), so choosing it would have meant a Talos control-plane migration as a prerequisite for a dashboard.
- cluster-admin matches the intended user base (Kubernetes administrators acting as admins), and the owner explicitly accepted the gating model: an Authentik-side whitelist/policy restricts who may open the Headlamp application at all. The ADR records — without softening — that this prerequisite is REQUIRED, because the forward-auth gate by itself admits any valid authentik session.
- Internal-only exposure is the cluster default posture (AGENTS.md; .agents/security.md) and is especially load-bearing here: cluster-admin in a browser is an internal-only tool by definition.
- PSA restricted + readOnlyRootFilesystem + no PVC are viable precisely because Headlamp's image is designed to run non-root and stateless; the app-template scaffold makes these native values rather than patches.

## Consequences

Positive:

- A browser dashboard for cluster administration exists, behind the cluster's standard SSO gate, with zero new components (no auth proxy sidecar, no OIDC client plumbing, no database).
- No per-app Authentik OIDC client and no Talos control-plane change are required to ship; the only shared-file change is one ReferenceGrant allow-list entry in ns authentik.
- The deployment shape is the repo standard (canonical scaffold, app-template, internal HTTPRoute, label-based netpols, PSA, digest pins, Renovate) — auditable against every other app.
- Statelessness means the app is trivially disposable: delete the HelmRelease, nothing persists.
- Headlamp's upstream OIDC path remains available for later: once the kube-apiserver gains OIDC flags, switching off `-unsafe-use-service-account-token` and pointing Headlamp at authentik is a values-level change plus a per-app OIDC client (see Follow-Ups).

Negative:

- **Exposure window until the Authentik restriction lands.** The forward-auth gate admits any valid authentik session; with the cluster-admin binding, every authentik-authenticated user would hold cluster-admin through the dashboard. Until the Authentik-side group/policy restriction on the Headlamp application is in place, this is the live state. The restriction is a required go-live prerequisite (Follow-Ups), and this consequence is the price of shipping the app before or alongside it.
- **Lost per-user identity in the Kubernetes audit trail.** All Headlamp-driven API actions are attributed to the headlamp ServiceAccount; who-did-what analysis through the dashboard collapses to one identity. Mitigations (internal-only, PSA restricted, readOnlyRootFilesystem, no public exposure) bound the blast radius but do not restore attribution; only the deferred kube-apiserver OIDC work does (Follow-Ups).
- **cluster-admin is a blunt instrument.** Any future expansion of who may reach the Headlamp application (a loosened Authentik policy, an outpost misconfiguration, a stolen session cookie valid at authentik) converts directly into cluster-admin. The gate's strength equals the Authentik policy's strength.
- **The flag name is honest.** `-unsafe-use-service-account-token` will read alarmingly in the manifests forever; future readers must consult this ADR to understand that the "unsafe" part (shared API identity) was a deliberate, scoped owner decision.
- **Official-chart deviation.** Upstream's Helm chart is not used; upstream features that only exist in the official chart (if any become relevant later) would need re-evaluation.

Neutral or operational:

- Out-of-band prerequisites: the standard authentik application/outpost wiring for the `${AUTH_ROUTE}` pattern, the DNS value in biohazard-vars (`${APP_DNS_HEADLAMP}`), and the headlamp namespace entry in the ns authentik ReferenceGrant (in-repo, not out-of-band).
- Netpol opt-in labels follow the established pattern (ingress from envoy-internal; egress toward authentik for the forward-auth path is envoy-side, already policy-covered; egress toward the kube-apiserver per the cluster's apiserver-egress allowance) — no core netpol is modified.
- The digest pin is set at implementation time in the manifests; this ADR intentionally contains no digest value.
- Reloader's cluster-wide autoReloadAll default applies (no annotations); the app has no secrets of its own beyond the projected ServiceAccount token.

## Pros and Cons of the Options

### 1. Canonical scaffold: bjw-s app-template from kube/templates/test/ (chosen)

- Pros: repo-standard render shape and conformance checks; native values for every hardening knob (PSA, securityContext, labels, probes); Renovate-tracked like every other app; zero upstream lifecycle to own (Headlamp is a stateless single binary).
- Cons: deviates from upstream's official chart (documented in the PR per rule 12); any future feature only wired in the official chart needs re-evaluation.
- Chosen: AGENTS.md rule 12 makes the canonical template overruling, and Headlamp is the simplest possible app-template case.

### 2. Official Headlamp Helm chart

- Pros: upstream's own packaging; upstream-maintained wiring.
- Cons: second chart shape in a repo that standardized on app-template; would need post-render or values work to match repo hardening defaults; no lifecycle machinery in Headlamp justifies the exception the upstream-chart escape hatch exists for.
- Rejected: rule 12 uniformity; the deviation is documented in the PR.

### 3. Authentik forward-auth at Envoy Gateway + `-unsafe-use-service-account-token` (chosen)

- Pros: the repo's established SSO pattern (seven apps); one existing core component; `failOpen: false` fails closed; no per-app OIDC client; no Talos change; Headlamp's API auth works immediately via its ServiceAccount.
- Cons: shared API identity (decision 7 consequences); the gate admits any valid authentik session unless restricted app-side (required prerequisite); the flag's name invites misreading without this ADR.
- Chosen: owner decision, 2026-12-29; the only model that composes with the current non-OIDC API server.

### 4. Headlamp native OIDC against authentik

- Pros: per-user identity end-to-end (user token reaches the API server; audit attribution preserved); no shared ServiceAccount identity.
- Cons: Headlamp forwards the user's ID token to the kube-apiserver, which must be OIDC-aware — verified ABSENT (no OIDC flags in the talconfig apiServer extraArgs). Sign-in would succeed and every API call would be rejected. Requires a Talos control-plane change first; a per-app OIDC client is also needed.
- Rejected for now: infeasible without the deferred control-plane work (Follow-Ups); the owner's stated direction is to do that work later for BOTH Headlamp and kubectl.

### 5. No SSO (Headlamp token login only)

- Pros: zero auth infrastructure.
- Cons: token-based login means pasting ServiceAccount tokens or kubeconfigs into a browser; no SSO session, no centrally revocable identity, weaker than every other internal app in the repo.
- Rejected: contradicts the repo's SSO posture and the owner's mandate.

### 6. cluster-admin ClusterRoleBinding (chosen)

- Pros: the dashboard is immediately useful to its intended users (Kubernetes administrators); no hand-tuned Role to maintain as the cluster grows.
- Cons: full cluster write/delete power behind the gate; audit attribution collapses to the headlamp SA.
- Chosen: owner decision, 2026-12-29, with the Authentik-side restriction as a required prerequisite.

### 7. Least-privilege or hand-tuned Role

- Pros: smallest possible blast radius per session.
- Cons: a view-first or hand-tuned Role would require ongoing curation as cluster usage grows, and would not meet the owner's stated intent (administrators acting as cluster-admin); the curation burden falls on exactly the users who need the power.
- Rejected: owner decision; revisit only if the user population broadens beyond administrators.

### 8. Internal-only envoy-internal HTTPRoute (chosen)

- Pros: cluster default posture; TLS terminates at envoy; DNS via the established k8s-gateway fallthrough pattern; a cluster-admin tool never touches the public internet.
- Cons: access requires the LAN/VPN path.
- Chosen: matches every other internal app; an envoy-external route for a cluster-admin dashboard was rejected outright (public exposure of cluster-admin is unacceptable).

## Links

Upstream references (verified 2026-12-29):

- Headlamp project and repository: https://headlamp.dev / https://github.com/headlamp-k8s/headlamp (v0.47.0 is the latest release as of 2026-12-29)
- Headlamp in-cluster and service-account-token behavior (the `-in-cluster` and `-unsafe-use-service-account-token` flags; ID-token forwarding to the kube-apiserver for native OIDC): https://github.com/headlamp-k8s/headlamp (docs and cmd flags)
- Headlamp container image: ghcr.io/headlamp-k8s/headlamp:v0.47.0 (digest pinned in the manifests at implementation; intentionally not stated here)

Repository references:

- Canonical scaffold: kube/templates/test/ (app/ HelmRelease + OCIRepository chart, ks.yaml, ns.yaml, vars.yaml)
- Forward-auth component (extAuth → authentik:9000 /outpost.goauthentik.io/auth/envoy, failOpen: false): kube/deploy/core/ingress/envoy-gateway/forward-auth/securitypolicy.yaml
- ReferenceGrant allow-list to extend (namespaces of the seven existing forward-auth apps): kube/deploy/apps/authentik/app/referencegrant.yaml
- Existing forward-auth consumers (`AUTH_ROUTE` substitution): kube/deploy/apps/konflate/ks.yaml, kube/deploy/apps/firefly/, kube/deploy/apps/openclaw/, kube/deploy/apps/radicale/, kube/deploy/apps/silverbullet/, kube/deploy/apps/media/navidrome/, kube/deploy/apps/ai/deeptutor/
- kube-apiserver extraArgs (NO OIDC flags; only audit-log-path): kube/clusters/biohazard/talos/talconfig.yaml (apiServer patch)
- Closest full app precedent: docs/adr/0007-rework-paca-deploy-on-app-template-chart.md, docs/adr/0008-route-paca-natively-via-envoy-gateway-and-remove-caddy.md
- Conventions: AGENTS.md (rules 12–15), .agents/app-deployment.md, .agents/security.md, .agents/networking.md

Related ADRs:

- [ADR-0007: Rework the Paca Deployment onto the app-template Chart](0007-rework-paca-deploy-on-app-template-chart.md) — precedent for the scaffold/chart choice and the app-template pin rationale; no conflict.
- [ADR-0008: Route Paca Natively via Envoy Gateway and Remove the Caddy Gateway](0008-route-paca-natively-via-envoy-gateway-and-remove-caddy.md) — precedent for internal-only envoy-internal HTTPRoutes and the netpol label pattern; no conflict.
- Numbering: existing ADRs run up to 0012 with historical duplicate numbers and a gap at 0011; per the convention documented in ADR-0007/ADR-0008 (numbering continues globally, numbers are never reused or backfilled), 0013 is the next free number.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifests under kube/deploy/apps/headlamp/ plus the PR).
- **REQUIRED GO-LIVE GATE:** the Authentik-side group/policy restriction on the Headlamp application (whitelist of Kubernetes administrators) MUST be in place before this deployment is reachable — until then, any valid authentik session reaches cluster-admin (Consequences, negative). This is a prerequisite, not optional hardening.
- Add the headlamp namespace to the ReferenceGrant in kube/deploy/apps/authentik/app/referencegrant.yaml (in-repo change accompanying the app manifests).
- Set the ghcr.io/headlamp-k8s/headlamp:v0.47.0 digest pin in the manifests at implementation time, fetched live (never fabricated).
- **Future work (owner's stated direction, 2026-12-29):** add OIDC configuration to the Talos kube-apiserver (`oidc-issuer-url`, `oidc-client-id`, and related flags) in the long run, so that BOTH native Headlamp OIDC and kubectl OIDC work and per-user Kubernetes identity/audit attribution is restored. At that point Headlamp can move off `-unsafe-use-service-account-token` to native OIDC against authentik (with a per-app OIDC client); that migration would amend this decision via a new ADR.
- Re-evaluate the cluster-admin binding if the intended user population broadens beyond Kubernetes administrators.
- No follow-up ADR is expected unless the auth model changes (kube-apiserver OIDC landing and Headlamp moving off the service-account token would supersede decisions 4 and 7), the scaffold is replaced, or the RBAC scope changes; any such change would amend or supersede this record via a new ADR.