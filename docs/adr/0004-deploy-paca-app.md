# ADR-0004: Deploy the Paca App to biohazard via Its Upstream Helm Chart with Dedicated CNPG and Ceph Storage

## Status

Accepted

## Date

2026-12-12

## Deciders

Repo owner (JJGadgets / jj) directed this feature. This record accompanies the implementation: the decision was made by the owner and documented here for traceability. Verbatim mandate: "deploy Paca using authentik OIDC, Ceph RGW for S3, CephFS for PVCs, and a dedicated CNPG cluster using local-xfs".

## Context

Paca (https://github.com/Paca-AI/paca) is an Apache-2.0, community-owned, AI-native project-management tool — the README positions it as "the fully customizable alternative to Jira, Trello, ClickUp, and Monday". Version 0.22.3 is the current release (published 2026-12-07; verified via the GitHub releases API). Its production stack (deploy/docker-compose.prod.yml) comprises six components: a Go API, a web UI, a realtime service, an agent-runner that executes AI-generated work inside sandboxed pods, a Caddy-based gateway, and a bundled Valkey. The official Helm chart (deploy/helm/paca, published to oci://ghcr.io/paca-ai/charts/paca) states in its own values.yaml that it "mirrors deploy/docker-compose.prod.yml component-for-component — same images, same defaults".

The biohazard cluster's defaults shape any new app (AGENTS.md; .agents/app-deployment.md): bjw-s app-template via app-local OCIRepository + Flux HelmRelease is the standard scaffold, with the explicit escape hatch "Use a native operator or upstream chart when it is required or better fits the application's lifecycle". Postgres comes from CNPG, whose decision table (.agents/cnpg.md) prefers dedicated, app-owned clusters for "apps related to AI, LLMs, or agents" because data churn, embedding vectors and size growth are unpredictable; Authentik's pg-authentik is the existing app-owned dedicated-cluster precedent. Object storage is Rook-Ceph RGW via ObjectBucketClaim on the rgw-biohazard StorageClass; RWX shared data uses the CephFS file StorageClass; CNPG data uses local-xfs. Networking is default-deny with label-based opt-in (db.home.arpa/pg, s3.home.arpa/store, authentik.home.arpa/oidc, ingress.home.arpa/envoy-internal, egress.home.arpa/*), and core netpols must remain generalized. Secrets come from 1Password via ExternalSecret, with cluster-generated credentials where an operator manages them. Internal apps attach HTTPRoutes to envoy-internal; nothing is exposed externally by default (.agents/security.md).

Facts about the upstream chart verified against v0.22.3 before deciding (see Links):

1. Chart templates are agent-runner, api, gateway, ingress.yaml, postgres, realtime, secret.yaml, valkey, and web — the postgres component exists to be scaled to zero or externalized, matching compose's --scale rustfs=0 / external-services idiom.
2. values.yaml has no pod label, annotation, runtimeClass, or securityContext extension points for any component.
3. The API computes ForcePathStyle = (storage.provider != "s3") — services/api/internal/bootstrap/plugin_migrate.go:26 ("self-hosted S3-compatible stores require path-style").
4. The gateway's STORAGE_UPSTREAM env is wired only when the bundled rustfs is enabled; STORAGE_UPSTREAM does not appear in values.yaml at all.
5. The chart creates the paca-sandbox namespace itself, and its namespace guard only skips creation when the target namespace equals the release namespace.
6. Chart images (api, web, agent-runner, gateway) run as root; there is no runtimeClassName support; dockerInSandbox defaults to true; workerConcurrency defaults to 10; trustedProxyHops defaults to 1; gateway autoHttps defaults to true.

The owner mandated the deployment stack: authentik OIDC, Ceph RGW S3, CephFS PVCs, and a dedicated CNPG cluster on local-xfs. The chart-choice and integration decisions below follow from that mandate plus the repo's standing constraints.

## Decision Drivers

- Owner mandate: authentik OIDC, Ceph RGW S3, CephFS PVCs, dedicated CNPG cluster on local-xfs.
- Respect the upstream application lifecycle: migrations, sandbox RBAC, and secret wiring stay owned by upstream rather than hand-rolled.
- Preserve the cluster default-deny posture without modifying any core or shared-infra netpol.
- Secret hygiene: no plaintext secrets in Git; 1Password for owner-managed credentials, CNPG/OBC for cluster-generated ones.
- Homelab app: internal-only exposure via envoy-internal; no external route.
- Isolate AI-app churn (credential scope, resource exhaustion, upgrade/restore lifecycle) in a dedicated database cluster.
- Supply chain: digest-pinned images, Renovate-trackable chart and image updates.
- Minimize custom surface: prefer native chart/operator features over scripts, sidecars, or forks (AGENTS.md rules 12–13).

## Scope

In scope: the deployment architecture for Paca on biohazard — chart choice, database, object storage, PVCs, authentication, network-policy labels, Pod Security Admission, secrets, ingress, and agent-runner limits.

Out of scope: Paca application configuration beyond deployment wiring (installed plugins, LLM provider choice, workspace content), the provisioning steps for the out-of-band prerequisites (1Password items, DNS record, authentik provider — enumerated in Consequences), and any change to existing apps or shared infrastructure.

## Considered Options

1. Deploy via the upstream Helm chart (oci://ghcr.io/paca-ai/charts/paca v0.22.3) through an app-local OCIRepository + Flux HelmRelease. **(Chosen.)**
2. Hand-roll the six components as controllers with the repo's default bjw-s app-template scaffold.
3. Fork or vendor the upstream chart and add repo-specific extensions (pod labels, securityContext, runtimeClass, STORAGE_UPSTREAM).
4. Shared CNPG cluster (pg-home or pg-default) via the pguser template.
5. Dedicated app-owned CNPG cluster pg-paca on local-xfs. **(Chosen.)**
6. S3 against RGW with storage.provider=s3 (virtual-host-style SigV4), or the bundled rustfs sidecar.
7. S3 via ObjectBucketClaim paca-s3 with storage.provider=rustfs plus a postRenderers STORAGE_UPSTREAM patch. **(Chosen.)**
8. Authentication via an envoy forward-auth SecurityPolicy.
9. Authentication via Paca's native OIDC against authentik, registered at runtime in the admin UI. **(Chosen.)**
10. PVCs via the VolSync template, plugins store=s3, or the chart's nfsProvisioner subchart.
11. PVCs on the CephFS file StorageClass without VolSync. **(Chosen.)**
12. Ingress via an external HTTPRoute on envoy-external.
13. Ingress via an internal-only HTTPRoute on envoy-internal. **(Chosen.)**

Sub-decision alternatives (database credentials, PSA mode, secret composition, agent-runner limits) are recorded under Decision and Pros and Cons.

## Decision

We will deploy Paca v0.22.3 to biohazard with the following decisions:

1. **Upstream Helm chart, not app-template.** Use the official chart oci://ghcr.io/paca-ai/charts/paca v0.22.3 (digest-pinned images) via an app-local OCIRepository + Flux HelmRelease, instead of the repo's default bjw-s app-template scaffold. Justification: .agents/app-deployment.md allows upstream charts when they fit the app lifecycle; Paca's chart mirrors its docker-compose stack component-for-component (api, web, realtime, agent-runner, gateway, valkey) and supports externalizing postgres/valkey/S3. Rejected: hand-rolling controllers with app-template (duplicates upstream lifecycle, migration tooling, sandbox RBAC).

2. **Dedicated CNPG cluster pg-paca, app-owned, local-xfs.** A <app>-db Kustomization in paca/ks.yaml pointing at kube/deploy/core/db/pg/clusters/template (the authentik pattern), with PG_SC=local-xfs, 3 replicas, 20Gi, barman-cloud backups to the RGW bucket pg-paca, and nightly NAS pg_dump. Two-phase bootstrap: PHASE-1 patches out bootstrap.recovery/externalClusters (a new cluster with an empty bucket cannot recover-bootstrap; .agents/cnpg.md), and a PHASE-2 follow-up commit restores them after the first base backup lands. Credentials: the CNPG-managed pg-paca-app Secret (authentik precedent for dedicated clusters). Rejected: shared pg-home/pg-default (the user explicitly mandated a dedicated cluster; it also isolates AI-app churn per the cnpg.md decision table), and the pguser template for a dedicated cluster (Database/DatabaseRole namespace-resolution gymnastics).

3. **Ceph RGW S3 via ObjectBucketClaim, provider=rustfs trick.** ObjectBucketClaim paca-s3 (StorageClass rgw-biohazard, bucket paca) plus chart rustfs.enabled=false with storage.provider=rustfs and endpoint rook-ceph-rgw-biohazard.rook-ceph.svc:6953. Reason: Paca code sets ForcePathStyle = (provider != "s3") (verified services/api/internal/bootstrap/plugin_migrate.go) and RGW requires path-style; provider=s3 would switch to virtual-host style, which RGW cannot serve. Chart gap: the gateway STORAGE_UPSTREAM env is only set when bundled rustfs is enabled — a postRenderers JSON6902 patch injects STORAGE_UPSTREAM into the gateway pod so /storage/* presigned-URL proxying works (the gateway Caddyfile rewrites Host to the signing host, keeping SigV4 valid). Rejected: storage.provider=s3 (breaks SigV4 on RGW), bundled rustfs (the user mandated Ceph RGW).

4. **CephFS (file SC) for both PVCs.** api.plugins store=local with an RWX PVC paca-plugins on StorageClass file (shared by the api writer and gateway reader; the cluster's RWX class), and bundled valkey persistence on file, 5Gi. No VolSync: chart-owned PVCs cannot be VolSync-template-backed without two-owner conflicts; plugins are re-installable from the marketplace and valkey state is ephemeral conversation data; the residual risk (RGW attachments unbacked) is documented. Rejected: plugins store=s3 (moves plugin state into unbacked RGW and drops the user-mandated CephFS PVC), VolSync (ownership conflict), nfsProvisioner subchart (the cluster has a real RWX class).

5. **Native OIDC against authentik, runtime-registered; no forward-auth.** Paca implements OIDC SSO natively (the provider is stored encrypted in the DB via ENCRYPTION_KEY and configured in the admin UI at runtime — no env/chart config exists). The authentik OAuth2 provider + application are created out-of-band; client credentials are held in 1Password item "paca - biohazard"; redirect URI {publicUrl}/api/v1/auth/sso/{slug}/callback; a group policy is recommended (GroupClaim groups, fallback profile.groups — open-webui precedent). Rejected: an envoy forward-auth SecurityPolicy as the primary gate (Paca keeps its own sessions; extAuth would break git webhooks, which carry no authentik cookie, with failOpen:false), and keycloak-side-only solutions (not applicable).

6. **postRenderers JSON6902 for netpol opt-in labels + hostAliases + TZ + STORAGE_UPSTREAM.** The upstream chart has NO pod label/annotation/runtimeClass extension points (verified), which breaks the repo's label-based netpol opt-in (db.home.arpa/pg, s3.home.arpa/store, authentik.home.arpa/oidc, ingress.home.arpa/envoy-internal, egress.home.arpa/*). Flux postRenderers patches add these labels to the rendered Deployments (precedent: llmkube/app/hr.yaml). No core netpol is modified (AGENTS.md rule: core netpols stay generalized). App-local CiliumNetworkPolicies provide namespace default-deny in paca (scoped to chart pods so the CNPG template policies independently govern pg-paca) and in paca-sandbox (full default-deny; ingress only from agent-runner on :3284; egress L4 internet 80/443 for LLM APIs + git + registries, and :8080 to paca-api/paca-gateway). Rejected: forking/vendoring the chart to add label support (maintenance burden; an upstream issue is suggested instead), modifying shared core policies (forbidden without justification), and leaving pods unlabelled (DB/S3/authentik traffic would be denied).

7. **PSA baseline for the paca namespace; sandbox namespace left chart-created.** Chart images (api/web/agent-runner/gateway) run as root — there is no securityContext support anywhere in the chart — so restricted PSA would reject every pod; the paca namespace gets baseline (reactive-resume precedent). paca-sandbox is created by the chart without PSA labels (no enforcement) and cannot be safely pre-created (the chart's namespace guard only skips when ns == release ns — verified against the v0.22.3 template); an optional hardening task k8s:race-ns-pod-security is documented. gvisor/kata runtimeClass is not possible (the chart has no runtimeClassName support) — residual risk documented. dockerInSandbox:false avoids privileged dind sidecars. The agent-runner sandbox RBAC is namespace-scoped to paca-sandbox (chart-managed Role).

8. **Secrets via one ExternalSecret composing 1Password + cluster-local sources.** secrets.existingSecret=paca-secrets; the ExternalSecret's dataFrom extracts 1Password item "paca - biohazard" (SECRET_PACA_JWT_SECRET, SECRET_PACA_ADMIN_PASSWORD, SECRET_PACA_ENCRYPTION_KEY [64 hex], SECRET_PACA_INTERNAL_API_KEY, SECRET_PACA_VALKEY_PASSWORD [alphanumeric — embedded raw in REDIS_URL]), and its data entries pull the pg-paca-app username/password and the paca-s3 AWS keys via sourceRef.storeRef -> SecretStore kubernetes-paca (rendered by the CNPG template with its own RBAC); the template composes DATABASE_URL postgres://user:pass@pg-paca-rw.paca.svc.cluster.local:5432/paca?sslmode=require and REDIS_URL. sslmode=require is the pragmatic floor: pgx/v5 supports verify-ca+sslrootcert but the chart has no volume to mount pg-paca-ca; intra-cluster TLS is non-mandatory per AGENTS.md and netpols gate 5432 to labelled pods. Rejected: pguser-generated password (same as decision 2), a 1Password-stored DB password (CNPG manages the password; would require initdb secret plumbing), and chart-generated secrets (would commit plaintext to Git).

9. **Internal-only ingress via envoy-internal HTTPRoute -> paca-gateway:80.** gateway.autoHttps=false (TLS terminates at envoy-internal; cookieSecure stays true), chart ingress.enabled=false, gateway.service.type=ClusterIP. WebSockets pass through (Gateway API passthrough; the internal BackendTrafficPolicy requestTimeout is 0s; Caddy auto-upgrade). No external route (homelab app). trustedProxyHops=2 (envoy and gateway Caddy each append XFF).

10. **agent-runner enabled with homelab caps.** workerConcurrency=2 (the default 10 would allow 20 CPU/40Gi sandbox bursts), portForward.enabled=false and sshBastion off (avoids per-environment NodePort exposure on every node), sandbox backend kubernetes (chart default).

## Rationale

- The upstream chart is the smallest honest integration: it mirrors the docker-compose stack component-for-component, so migrations, sandbox RBAC, and secret wiring stay upstream-owned. app-deployment.md explicitly permits upstream charts when they fit the lifecycle, and this one does — hand-rolling six controllers would duplicate that lifecycle for no functional gain.
- The dedicated pg-paca cluster satisfies the owner mandate and the cnpg.md decision table in one move: AI/agent apps get dedicated clusters precisely because their churn is unpredictable; blast radius (credentials, resource exhaustion, upgrade/restore) stays contained.
- The provider=rustfs + RGW combination is the only path-style SigV4 configuration the API code accepts against RGW (ForcePathStyle flips on any provider value except the literal "s3"); the STORAGE_UPSTREAM postRenderers patch closes the one chart gap that would otherwise break the /storage/* presigned-URL proxy.
- CephFS file satisfies the RWX requirement for the shared plugins PVC (api writes, gateway reads) and the user-mandated CephFS PVC requirement; skipping VolSync avoids the two-owner conflict on chart-owned PVCs while the data at risk is re-installable or ephemeral.
- Native OIDC is the only auth model that works with Paca's own session management and its git webhooks; forward-auth cannot carry a webhook request that has no authentik cookie.
- postRenderers label injection is the established repo precedent (llmkube) and the only way to keep core netpols generalized while the chart offers no label support.
- Baseline PSA is the pragmatic floor for root-running chart images (reactive-resume precedent); the sandbox namespace's lack of enforcement is documented with an optional hardening task rather than fought with an unsafe pre-create race.
- One composing ExternalSecret keeps the secret surface to a single reviewable manifest: owner credentials from 1Password, cluster-generated credentials (CNPG, OBC) from the kubernetes-paca SecretStore, no plaintext in Git.
- Internal-only ingress matches the homelab posture: no external route, TLS terminates at envoy-internal, WebSockets survive via the existing requestTimeout 0s policy.
- Capped agent-runner (2 workers, no port-forward/ssh-bastion exposure, dockerInSandbox off) keeps sandbox bursts within homelab capacity and removes privileged sidecars and per-node NodePorts.

## Consequences

Positive:

- The owner mandate is met in full: authentik OIDC, Ceph RGW S3, CephFS PVCs, dedicated CNPG cluster on local-xfs.
- The change set is additive: 12 files created plus 1 line in kube/clusters/biohazard/flux/kustomization.yaml; zero core/shared-infra changes.
- Upstream owns the application lifecycle (migrations, sandbox RBAC, secret wiring); the repo maintains values, patches, and wiring only.
- The dedicated pg-paca cluster isolates AI-app churn: credential scope, resource exhaustion, and upgrade/restore lifecycles stay contained to Paca.
- Default-deny is preserved: no core netpol is touched; paca pods opt in via labels; paca-sandbox gets full default-deny with the narrowest allowances (agent-runner :3284 ingress; L4 internet + :8080 to paca-api/paca-gateway egress).
- No plaintext secrets in Git: 1Password holds owner-managed credentials; CNPG and the OBC generate the rest in-cluster.
- Paca is internal-only; nothing is exposed on envoy-external.

Negative:

- **postRenderers coupling.** The JSON6902 patches target chart-rendered resource names and env arrays; a chart upgrade that renames resources or restructures env can silently break the netpol labels, hostAliases, TZ, or STORAGE_UPSTREAM injection until the patches are re-targeted.
- **Root containers, no runtime isolation.** Chart images run as root and the chart has no securityContext or runtimeClassName support, so gvisor/kata are impossible and paca-sandbox has no PSA enforcement until the optional race-task runs. Residual risk documented.
- **No VolSync for plugins/valkey; RGW attachments unbacked.** Plugins are re-installable and valkey state is ephemeral, but user attachments in RGW have no additional backup path beyond RGW's own redundancy.
- **sslmode=require without CA pinning.** The chart has no volume to mount pg-paca-ca, so verify-ca+sslrootcert (the immich pattern) is unavailable; intra-cluster TLS is non-mandatory per AGENTS.md and 5432 is netpol-gated, so this is accepted.
- **0.x chart maturity.** Renovate automerge is blocked by the !/^0\./ rule, so chart updates need manual review; the chart's own gaps (no label support, STORAGE_UPSTREAM, sandbox-ns guard) mean upstream releases may require patch rework.
- **Secret rotation requires a manual rollout.** secrets.existingSecret skips the checksum annotation, so rotating paca-secrets does not trigger a rolling restart by itself.
- **Workarounds depend on upstream behavior.** The provider=rustfs path-style trick and the STORAGE_UPSTREAM injection rely on current Paca code paths (ForcePathStyle logic; Caddyfile Host rewrite); an upstream refactor could invalidate them.

Neutral or operational:

- Out-of-band prerequisites (accepted gates): 1Password items — APP_DNS_PACA in .biohazard-vars and the "paca - biohazard" item — plus the DNS record, the authentik OAuth2 provider/application setup, and the runtime SSO registration in the Paca admin UI.
- Two-phase CNPG bootstrap: PHASE-1 ships with bootstrap.recovery/externalClusters patched out; a PHASE-2 follow-up commit restores them after the first base backup lands in the pg-paca bucket (self-healing then armed).
- Authentik group policy recommended for the OIDC provider (GroupClaim groups, fallback profile.groups — the open-webui precedent).
- trustedProxyHops=2 reflects the two XFF-appending hops (envoy-internal, gateway Caddy).
- Upstream issues worth filing against Paca-AI/paca: (1) a pod-label/annotation extension point in the chart, (2) STORAGE_UPSTREAM wiring for external S3 providers, (3) the sandbox-namespace guard README mismatch.

## Pros and Cons of the Options

### 1. Upstream Helm chart via app-local OCIRepository + HelmRelease (chosen)

- Pros: mirrors the docker-compose stack component-for-component; upstream owns migrations, sandbox RBAC, secret wiring; digest-pinned images; supports externalizing postgres/valkey/S3; smallest hand-rolled surface; sanctioned by app-deployment.md.
- Cons: no pod label/annotation/runtimeClass/securityContext extension points (worked around with postRenderers + baseline PSA); 0.x maturity; chart gaps need JSON6902 patches.
- Chosen: best fit for every decision driver.

### 2. Hand-rolled app-template controllers

- Pros: full control over securityContext, labels, runtimeClass, probes; matches every other app in the repo.
- Cons: duplicates the upstream lifecycle — six controllers, migration job/tooling, sandbox RBAC, and secret wiring rebuilt by hand; diverges from upstream on every release; far more YAML to maintain.
- Rejected: the chart already encodes the application's lifecycle; duplicating it adds maintenance without functional gain.

### 3. Vendored/forked chart with repo extensions

- Pros: labels, securityContext, runtimeClass, STORAGE_UPSTREAM all become first-class values.
- Cons: a fork must be rebased on every upstream release — exactly the maintenance burden postRenderers avoids; the same gaps are better raised as upstream issues.
- Rejected: maintenance burden; an upstream issue is suggested instead (see Consequences).

### 4. Shared CNPG cluster (pg-home / pg-default) via pguser template

- Pros: one fewer cluster to operate; generated no-symbol passwords; CA push already wired.
- Cons: contradicts the owner's explicit dedicated-cluster mandate; shares blast radius with other apps, which the cnpg.md decision table specifically avoids for AI/agent apps; pguser namespace-resolution for a dedicated cluster adds Database/DatabaseRole gymnastics for no benefit.
- Rejected: user mandate + cnpg.md decision table.

### 5. Dedicated app-owned CNPG cluster pg-paca (chosen)

- Pros: isolates credential scope, resource exhaustion, and upgrade/restore lifecycle; authentik precedent is a working template consumer; barman-cloud + NAS dump backups come from the template for free.
- Cons: one more cluster to run; two-phase bootstrap needed for a new empty bucket.
- Chosen: satisfies the mandate and the decision table.

### 6. storage.provider=s3 or bundled rustfs

- Pros (s3): the chart's documented "real S3" path. Cons: the API flips ForcePathStyle off for provider=s3, and virtual-host-style SigV4 cannot be served by RGW — uploads/downloads would fail.
- Pros (bundled rustfs): zero configuration. Cons: the user mandated Ceph RGW; rustfs would duplicate storage already in the cluster.
- Rejected: provider=s3 breaks SigV4 on RGW; bundled rustfs contradicts the mandate.

### 7. ObjectBucketClaim + provider=rustfs + STORAGE_UPSTREAM patch (chosen)

- Pros: path-style SigV4 against real RGW; bucket credentials generated in-cluster by the OBC; presigned-URL proxying preserved via the STORAGE_UPSTREAM injection; Caddyfile Host rewrite keeps SigV4 valid.
- Cons: the provider name "rustfs" is a semantic lie (it addresses RGW); one postRenderers patch to maintain.
- Chosen: the only configuration that satisfies both the code's path-style behavior and the RGW mandate.

### 8. Envoy forward-auth SecurityPolicy as primary auth

- Pros: SSO gate before the app, consistent with other internal apps.
- Cons: Paca keeps its own sessions; git webhooks arrive without an authentik cookie and would be blocked (failOpen:false), breaking integrations; forward-auth also cannot express Paca's per-user workspace permissions.
- Rejected: breaks webhooks and duplicates what native OIDC provides.

### 9. Native OIDC against authentik, runtime-registered (chosen)

- Pros: first-class application SSO with group policy; provider config stored encrypted in the DB (ENCRYPTION_KEY); no cluster-side auth proxy; open-webui-style group mapping available.
- Cons: registration happens at runtime in the admin UI (out-of-band step); no env/chart config exists for it.
- Chosen: matches Paca's design and the repo's OIDC integration pattern.

### 10. CephFS file PVCs without VolSync (chosen)

- Pros: real RWX class for the shared plugins PVC; satisfies the CephFS mandate; no two-owner conflict on chart-owned PVCs; at-risk data is re-installable (plugins) or ephemeral (valkey).
- Cons: no VolSync backup for plugins/valkey; RGW attachments unbacked (residual risk documented).
- Rejected alternatives: plugins store=s3 (unbacked RGW state, drops the CephFS mandate), VolSync (ownership conflict), nfsProvisioner subchart (the cluster already has a real RWX class).

### 11. PSA baseline for paca; sandbox left chart-created (chosen)

- Pros: baseline admits the root-running chart images (reactive-resume precedent); avoids the unsafe paca-sandbox pre-create race; dockerInSandbox:false removes privileged dind sidecars; sandbox RBAC stays namespace-scoped.
- Cons: paca-sandbox has no PSA enforcement until the optional k8s:race-ns-pod-security task runs; no gvisor/kata (chart limitation).
- Rejected alternatives: restricted PSA (would reject every chart pod), pre-created sandbox namespace (chart guard only skips when ns == release ns — verified), gvisor/kata (no runtimeClassName support).

### 12. Secrets: one composing ExternalSecret (chosen)

- Pros: single reviewable secret manifest; 1Password for owner credentials; CNPG/OBC-generated credentials via the kubernetes-paca SecretStore; no plaintext in Git.
- Cons: rotation needs a manual rollout (existingSecret skips the checksum annotation); sslmode=require without CA pinning (chart has no CA volume).
- Rejected alternatives: pguser-generated password (dedicated-cluster gymnastics), 1Password-stored DB password (CNPG owns the password; initdb plumbing), chart-generated secrets (plaintext in Git).

### 13. Internal-only envoy-internal route (chosen)

- Pros: homelab posture (no external exposure); TLS terminates at envoy-internal with cookieSecure intact; WebSockets pass through (Gateway API passthrough, requestTimeout 0s, Caddy auto-upgrade); ClusterIP gateway service.
- Cons: access requires VPN/LAN; trustedProxyHops must stay in sync with the hop count.
- Rejected: an envoy-external route for a homelab app contradicts the security posture and expands the public surface.

## Links

Upstream references (verified 2026-12-12 against v0.22.3):

- Paca repository: https://github.com/Paca-AI/paca (v0.22.3 is the latest release, published 2026-12-07)
- Chart values (components, storage.provider, trustedProxyHops, workerConcurrency, dockerInSandbox, sshBastion, portForward, autoHttps, no label/securityContext/runtimeClass keys): https://github.com/Paca-AI/paca/blob/v0.22.3/deploy/helm/paca/values.yaml
- ForcePathStyle logic: https://github.com/Paca-AI/paca/blob/v0.22.3/services/api/internal/bootstrap/plugin_migrate.go (line 26)
- Docker-compose stack the chart mirrors: https://github.com/Paca-AI/paca/blob/v0.22.3/deploy/docker-compose.prod.yml

Repository references:

- App-owned dedicated CNPG precedent: kube/deploy/apps/authentik/ks.yaml (authentik-db)
- CNPG cluster template (Cluster, ObjectStore, SecretStore kubernetes-<ns>, netpols, NAS dump): kube/deploy/core/db/pg/clusters/template/
- postRenderers label-injection precedent: kube/deploy/apps/llmkube/app/hr.yaml
- PSA baseline precedent: kube/deploy/apps/reactive-resume/ns.yaml
- ObjectBucketClaim pattern (rgw-<CLUSTER_NAME>): kube/deploy/apps/reactive-resume/app/s3.yaml, kube/deploy/core/db/pg/clusters/template/s3.yaml
- Group-claim fallback precedent: kube/deploy/apps/open-webui/app/hr.yaml (OAUTH_ROLES_CLAIM: "profile.groups")
- Netpol opt-in labels (destination side): kube/deploy/apps/authentik/app/netpol.yaml (authentik.home.arpa/oidc), kube/deploy/core/storage/rook-ceph/app/netpol.yaml (s3.home.arpa/store), kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml (ingress.home.arpa/envoy-internal), kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml (egress.home.arpa/*)
- Internal Gateway BackendTrafficPolicy requestTimeout 0s: kube/deploy/core/ingress/envoy-gateway/gateways/internal.yaml
- Master deployment list: kube/clusters/biohazard/flux/kustomization.yaml
- Conventions: AGENTS.md, .agents/app-deployment.md, .agents/cnpg.md, .agents/storage.md, .agents/security.md, .agents/networking.md

Related ADRs:

- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — no conflict; gvisor/kata is deliberately not used for Paca because the upstream chart has no runtimeClassName support (residual risk documented).
- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) / [ADR-0003](0003-use-keyless-access-for-web-search-mcp-providers.md) — unrelated topic (web-search MCP providers); no conflict. Numbering continues globally per the convention established in ADR-0002.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifests under kube/deploy/apps/paca/ plus the 1Password, DNS, and authentik prerequisites).
- PHASE-2 CNPG bootstrap follow-up: restore bootstrap.recovery/externalClusters in a commit after the first base backup lands in the pg-paca bucket (arms self-healing).
- Runtime SSO registration in the Paca admin UI after first boot (out-of-band; requires the authentik client credentials from 1Password item "paca - biohazard").
- Optional hardening task k8s:race-ns-pod-security: add PSA labels to the chart-created paca-sandbox namespace.
- Upstream issues worth filing against Paca-AI/paca: pod-label extension point, STORAGE_UPSTREAM for external S3, sandbox-namespace guard README mismatch.
- No follow-up ADR is expected unless the chart is replaced, the auth model changes, or the storage stack is reworked; any such change would amend or supersede this record via a new ADR.
