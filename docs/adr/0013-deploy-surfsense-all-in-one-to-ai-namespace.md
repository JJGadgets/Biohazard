# ADR-0013: Deploy SurfSense v2.4.0 as a Single All-in-One HelmRelease in the ai Namespace

## Status

Accepted

## Date

2026-12-27

## Deciders

Repo owner (JJGadgets / jj) directed this deployment. This record accompanies the implementation on the feat/surfsense branch (JJGadgets/Biohazard) and is documented here for traceability. The decision facts were verified against SurfSense v2.4.0 upstream and the repository before deciding (see Links).

## Context

SurfSense (https://github.com/MODSetter/SurfSense, Apache-2.0) is an open-source NotebookLM alternative — "private AI for confidential documents". Version 2.4.0 ships a single all-in-one image, ghcr.io/modsetter/surfsense:2.4.0 (linux/amd64 only, CPU-only): one container runs the whole stack — a Node headless supervisor, Caddy (the only listener, :80/:443), the Python API, Huey workers, llama-server, audio.cpp, sd.cpp, and opencode, the bundled agent runtime. Upstream docs/architecture/docker.md states the stack assumes one machine: SQLite and the Huey queue share a filesystem, and splitting the stack across containers breaks it. The legacy multi-container layout (backend/web/Postgres/Redis/vector DB) lives only on the upstream `legacy` branch and is deprecated.

Facts about upstream v2.4.0 verified before deciding (see Links):

1. **Data is self-contained.** SQLite lives at /data/surfsense.db and /data/huey.db; embeddings are computed in-process by bundled bge-small models and stored under /data/embeddings/. There is no external database, no pgvector, and no Qdrant — no CNPG cluster or Qdrant deployment is needed.
2. **Auth is a single password or none.** Built-in auth is one shared password, or SURFSENSE_AUTH=none for use behind a proxy with its own login (a documented upstream case), with SURFSENSE_ALLOWED_HOSTS as the DNS-rebinding defense when no password is set. There is no native OIDC. SURFSENSE_SECRET auto-generates into /data/secret (mode 600, never regenerated) and encrypts stored provider API keys.
3. **Health is one unauthenticated endpoint.** GET /api/health via Caddy; the upstream HEALTHCHECK uses a 120s start period because first start runs SQLite migrations and loads the parser pack.
4. **The container runs as uid 1000 (user surfsense) with a single /data volume.** Egress to the internet is consent-gated and OFF by default (upstream ADR 0017); the license server and hosted SearXNG are shut down (upstream ADR 0092); models are bundled and HF_HUB_OFFLINE=1, so the app needs no outbound network at runtime.
5. **No Helm chart exists for SurfSense.** Verified against the upstream repository, Artifact Hub, and kubesearch — all empty — so the deployment uses the repo's standard bjw-s app-template 5.0.1 scaffold (kube/templates/test/) with a raw HelmRelease, following the kube/deploy/apps/ai/deeptutor in-namespace precedent.

The biohazard cluster's defaults shape any new app (AGENTS.md; .agents/app-deployment.md): the ai namespace exists with restricted Pod Security Admission (kube/deploy/apps/ai/ns.yaml) and a shared-parent vars provider (kube/deploy/apps/ai/vars.yaml); app PVCs are VolSync-backed through kube/deploy/core/storage/volsync/template (the deeptutor-data precedent: block StorageClass, ReadWriteOnce, Recreate strategy, one replica exclusively owning the RWO claim); networking is default-deny with label-based opt-in (ingress.home.arpa/envoy-internal, ai.internal/llmkube); Authentik forward-auth is a shared component (kube/deploy/core/ingress/envoy-gateway/forward-auth/); internal apps attach HTTPRoutes to envoy-internal and nothing is exposed externally by default; images are digest-pinned and Renovate-tracked; agent-capable apps run under gvisor (deeptutor, open-webui, openclaw precedent).

## Decision Drivers

- Repo rule 12: new apps follow the canonical kube/templates/test/ scaffold (bjw-s app-template 5.0.1, app-local OCIRepository + Flux HelmRelease); no official or community Helm chart exists for SurfSense, so a raw HelmRelease is the only chart-choice option.
- Honor upstream's one-machine assumption: the v2.4.0 stack shares a filesystem between SQLite and the Huey queue, so it must run as one pod, not as split controllers.
- Minimize the deployment surface: no external database, no vector database, no extra components — the app brings its own data layer.
- Preserve the cluster default-deny posture without modifying any core or shared-infra netpol; opt in only to the paths the app needs (envoy-internal ingress, llmkube egress).
- Security: gvisor isolation for an app whose bundled agent runtime (opencode) executes shell commands; restricted PSA; read-only root filesystem; non-root uid 1000.
- Secret hygiene: no plaintext secrets in Git and no unnecessary secret resources — SURFSENSE_SECRET self-generates into a backed-up volume, and AUTH=none removes the password entirely.
- Homelab posture: internal-only exposure via envoy-internal with TLS at the gateway; no external route, no internet egress by default.
- Supply chain: tag+digest-pinned image, Renovate-tracked (AGENTS.md rules 3–4).

## Scope

In scope: the deployment architecture for SurfSense v2.4.0 in the ai namespace — chart choice, workload shape, storage and backups, authentication, network-policy labels, ingress, LLM provider wiring, runtime isolation, secrets, image pinning, and probes.

Out of scope: in-app configuration (documents, collections, provider credentials beyond the endpoint URL, model selection — all runtime user actions), the out-of-band prerequisites (the 1Password item and DNS record, enumerated in Consequences), any change to existing apps or shared infrastructure, and enabling internet egress (a documented future opt-in, not this decision).

## Considered Options

1. Deploy the single all-in-one image as one app-template controller (one Deployment, one /data PVC). **(Chosen.)**
2. Deploy the legacy multi-container stack (backend/web/Postgres/Redis/vector DB) from the upstream `legacy` branch.
3. Split the stack and front it with dedicated CNPG Postgres and a dedicated Qdrant/vector database.
4. Authenticate with SurfSense's built-in single password.
5. Authenticate with Authentik forward-auth via the shared envoy-gateway forward-auth component, SURFSENSE_AUTH=none. **(Chosen.)**
6. Expose the app on envoy-external.
7. Keep the app internal-only on envoy-internal. **(Chosen.)**
8. Grant egress.home.arpa/internet at deploy time.
9. Grant no internet egress; opt in only to envoy-internal ingress and llmkube. **(Chosen.)**
10. Preset SURFSENSE_SECRET via an ExternalSecret.
11. Let SURFSENSE_SECRET self-generate into the backed-up /data volume; no app/es.yaml. **(Chosen.)**
12. Run with the scaffold-default runtime (hostUsers: false user namespaces) vs. gvisor runtimeClass. **(Chosen: gvisor, with a documented fallback.)**

## Decision

We will deploy SurfSense v2.4.0 to biohazard with the following decisions:

1. **One all-in-one HelmRelease, not the legacy multi-container layout.** A single app-template 5.0.1 controller runs ghcr.io/modsetter/surfsense:2.4.0 (tag+digest-pinned) as one Deployment with one container. Upstream deprecates the multi-container layout (`legacy` branch only) and its docs state the stack assumes one machine: SQLite and the Huey queue share a filesystem, and splitting across containers breaks it.

2. **No external DB or vector DB; SQLite + bundled embeddings on a VolSync-backed PVC.** PVC surfsense-data mounts /data and holds surfsense.db, huey.db, the embeddings, and the self-generated secret. It follows the deeptutor-data precedent exactly: VolSync template, block StorageClass, ReadWriteOnce, 20Gi, uid/gid/fsGroup 1000, Recreate strategy, one replica exclusively owning the RWO claim. Backups are VolSync replications of /data — which includes the secret file and access.json, so a restore is self-contained. No CNPG cluster, no Qdrant: v2.4.0 has no external data-service requirement.

3. **Authentik forward-auth, not the built-in password.** The app is gated by the shared core/ingress/envoy-gateway/forward-auth/ component (deeptutor precedent) with SURFSENSE_AUTH=none and SURFSENSE_ALLOWED_HOSTS=${APP_DNS_SURFSENSE} as the DNS-rebinding defense — a mode upstream explicitly documents for proxy-fronted deployments. The built-in single shared password is rejected: it is single-factor, does not integrate with SSO/MFA, and breaks the ai-namespace auth convention.

4. **Internal-only ingress on envoy-internal.** An HTTPRoute on envoy-internal (sectionName internal) with hostname ${APP_DNS_SURFSENSE:=surfsense}; TLS terminates at Envoy and the container speaks plain HTTP on :80. No envoy-external route: the repo posture is internal-only by default, and SurfSense holds confidential documents.

5. **Minimal egress: no internet by default.** The pod carries only ingress.home.arpa/envoy-internal=allow (Envoy ingress netpol) and ai.internal/llmkube=allow (llmkube router opt-in); the cluster default-deny covers everything else. Upstream egress is consent-gated and OFF by default, licensing/hosted services are gone (upstream ADR 0092), and models ship bundled with HF_HUB_OFFLINE=1 — so the app needs no outbound network. Internet egress becomes a documented future opt-in only if the user enables remote providers or plugins.

6. **LLM inference via the in-cluster llmkube router, configured in-app.** The user configures an OpenAI-compatible provider in SurfSense pointing at http://llmkube.llmkube.svc.cluster.local/v1 (the memini/toolhive precedent). Bundled bge-small embeddings are kept as-is: changing the embedding model or dimensions forces a full reindex of every document.

7. **gvisor runtime isolation with the ai namespace's restricted PSA.** runtimeClassName gvisor plus readOnlyRootFilesystem, runAsNonRoot uid 1000, and seccomp RuntimeDefault (deeptutor/open-webui/openclaw precedent). SurfSense runs an agent runtime (opencode) that executes shell commands — the largest syscall surface in the ai namespace — so user-space kernel isolation is the right default. Fallback: if runtime verification shows gvisor incompatibility, fall back to the scaffold default (hostUsers: false user-namespace runtime) rather than the host runtime.

8. **No app/es.yaml; one 1Password item for the hostname only.** No runtime secrets exist: SURFSENSE_SECRET self-generates into the backed-up volume and never needs presetting, and AUTH=none removes the password (deeptutor precedent; the repo skill forbids unnecessary secret resources). The only out-of-band prerequisite is 1Password item "surfsense - biohazard" with field APP_DNS_SURFSENSE, consumed through the existing shared-parent vars provider kube/deploy/apps/ai/vars.yaml (the conformance checker accepts shared-parent providers).

9. **Image pinned with tag+digest; Renovate tracks it.** ghcr.io/modsetter/surfsense:2.4.0@sha256:8e8686e27f40d6b606044451938cb7f961a9c7f628ce45e30ec71c58d8c093ef. No official or community Helm chart exists (verified: upstream repo, Artifact Hub, kubesearch — all empty), hence the app-template raw HelmRelease rather than a chart source.

10. **Probes sized for first-start migrations.** Startup probe GET /api/health with failureThreshold 120 — a ten-minute budget for the SQLite migrations and parser-pack load that first start performs (the upstream HEALTHCHECK uses a 120s start period); liveness periodSeconds 30 and readiness periodSeconds 10 afterwards.

## Rationale

- The one-container shape is not a simplification preference; it is what upstream's architecture requires. The one-machine assumption (shared SQLite/Huey filesystem) makes any split deployment fragile, and upstream itself deprecated the multi-container path.
- No external data services means no CNPG cluster, no Qdrant, no pgvector, and no backup coordination beyond VolSync of /data — the smallest possible footprint, and the VolSync replication of the whole /data tree (secret included) makes restore self-contained.
- Forward-auth is the ai-namespace convention (deeptutor) and strictly stronger than SurfSense's single shared password: it brings Authentik's SSO/MFA/group policy to the gate, while upstream documents the AUTH=none proxy mode as supported, with SURFSENSE_ALLOWED_HOSTS covering the DNS-rebinding risk that AUTH=none introduces.
- Internal-only ingress matches the repo posture and the app's purpose (confidential documents); TLS at Envoy keeps the container simple on :80.
- Skipping internet egress at deploy time follows least privilege on both sides: upstream needs no outbound network by default (bundled models, consent-gated egress, dead license/hosted services), and the cluster default-deny stays untouched — the labels are the only network change.
- Pointing inference at llmkube reuses the cluster's existing OpenAI-compatible router (memini/toolhive precedent) instead of running per-app inference; keeping bge-small avoids a reindex treadmill.
- gvisor is the proportionate isolation for an app that executes agent shell commands, and the ai namespace already enforces restricted PSA — the two combine with the deeptutor precedent. The documented fallback keeps the decision reversible if gvisor proves incompatible.
- No es.yaml follows the repo's secret-hygiene rules: a preset SURFSENSE_SECRET would add an ExternalSecret and a 1Password field for a value the app already generates safely into a backed-up volume.

## Consequences

Positive:

- The smallest honest deployment: one HelmRelease, one Deployment, one PVC, zero new components, zero core/shared-infra changes.
- No external data services to operate, back up, or upgrade: the app's entire state (databases, embeddings, secret, access.json) lives in one VolSync-backed /data volume.
- Default-deny is preserved: only two opt-in labels, no new netpols; the app needs no internet path at runtime.
- Auth is stronger than the app's native option (SSO/MFA via Authentik) while remaining a documented upstream mode.
- The image is digest-pinned and Renovate-tracked like every other app; there is no chart to fork or patch.

Negative:

- **Single-replica RWO constraint.** The Recreate strategy means updates and PVC-bound failures take the app offline; there is no high availability (acceptable for a homelab app, consistent with deeptutor).
- **AUTH=none widens the in-cluster trust boundary.** Anything that can reach the Service directly bypasses Authentik; the cluster default-deny and the Envoy-only ingress label must remain enforced (the deeptutor README warns of exactly this).
- **gvisor compatibility is unverified at decision time.** SurfSense's stack (llama-server, audio.cpp, sd.cpp, opencode) has not been exercised under gvisor in this repo; the fallback (scaffold hostUsers: false runtime) is documented but would weaken isolation.
- **amd64-only image.** The deployment is pinned to amd64 nodes; a future arm64 migration would need an upstream image change.
- **First-start slowness.** Migrations plus parser-pack loading can take minutes; a mis-sized startup probe would cause a crash-loop. The failureThreshold 120 budget mitigates this.

Neutral or operational:

- Out-of-band prerequisites: 1Password item "surfsense - biohazard" with APP_DNS_SURFSENSE, the internal DNS record, and the Authentik forward-auth outpost permitting the hostname.
- Post-deploy runtime configuration (not GitOps): the OpenAI-compatible provider pointing at llmkube, and any document/collection setup, happen in the SurfSense UI.
- If the user later enables remote providers or plugins, internet egress is a future opt-in decision (add the egress.home.arpa label), not a change to this record.
- Changing the embedding model later forces a full reindex; treat bge-small as pinned unless that cost is accepted.

## Pros and Cons of the Options

### 1. Single all-in-one app-template controller (chosen)

- Pros: matches upstream's one-machine architecture; one Deployment, one PVC, minimal surface; follows the canonical scaffold and the deeptutor precedent exactly.
- Cons: none relative to the drivers; the workload shape is forced by upstream, not chosen for its own sake.

### 2. Legacy multi-container stack (`legacy` branch)

- Pros: none — the branch is deprecated upstream.
- Cons: splits a stack that shares a SQLite/Huey filesystem across containers, which upstream documents as broken; multiplies images, controllers, and DB wiring for a layout upstream no longer supports.
- Rejected: deprecated upstream and architecturally broken per upstream's own docs.

### 3. Dedicated CNPG Postgres + Qdrant

- Pros: follows the paca-style dedicated-DB pattern for AI apps; external vector DBs scale better for large corpora.
- Cons: v2.4.0 has no external DB or vector DB requirement — SQLite and bundled bge-small embeddings are the shipped data layer; adds two components, backup coordination, and migration paths for data that would just be re-derived.
- Rejected: unnecessary machinery; the app's own data layer is complete and backed up with /data.

### 4. Built-in single password

- Pros: zero cluster-side auth configuration.
- Cons: single shared factor, no SSO/MFA/group integration, inconsistent with the ai-namespace forward-auth convention; SurfSense has no native OIDC to offer instead.
- Rejected: weaker auth and convention break when forward-auth is a one-component addition upstream already supports.

### 5. Authentik forward-auth + SURFSENSE_AUTH=none (chosen)

- Pros: SSO/MFA at the gateway; upstream-documented proxy mode; SURFSENSE_ALLOWED_HOSTS covers the DNS-rebinding risk; deeptutor precedent.
- Cons: direct Service access bypasses the gate — mitigated by cluster default-deny and the Envoy-only ingress label.

### 6/7. envoy-external vs. envoy-internal (chosen: internal-only)

- Pros (external): accessible off-LAN. Cons: expands the public surface for an app holding confidential documents, contradicting the repo's internal-only-by-default posture.
- Rejected: external exposure is a deliberate future decision, not a default.

### 8/9. Internet egress at deploy time vs. none (chosen: none)

- Pros (internet): remote LLM providers and plugins would work out of the box. Cons: unnecessary attack surface — upstream egress is consent-gated/off by default, models are bundled with HF_HUB_OFFLINE=1, and licensing/hosted services are gone (upstream ADRs 0017/0092).
- Rejected: least privilege; the opt-in label is a one-line future change if the user enables remote providers.

### 10/11. Preset SURFSENSE_SECRET via ExternalSecret vs. self-generated (chosen: self-generated)

- Pros (preset): the secret exists before first boot. Cons: an ExternalSecret plus a 1Password field for a value the app generates safely into /data (mode 600, never regenerated), which VolSync already backs up.
- Rejected: unnecessary secret resource (repo rule); the self-generated value is equally durable because it lives on the backed-up volume.

### 12. gvisor vs. scaffold-default runtime (chosen: gvisor, with fallback)

- Pros (gvisor): user-space kernel isolation for the largest syscall surface in the ai namespace (opencode executes shell commands); deeptutor/open-webui/openclaw precedent.
- Pros (hostUsers: false): the scaffold default, guaranteed compatible. Cons: weaker isolation than gvisor.
- Chosen: gvisor first, verified at deployment; fall back to the scaffold default only if runtime verification shows incompatibility.

## Links

Upstream references (verified against v2.4.0):

- SurfSense repository: https://github.com/MODSetter/SurfSense (v2.4.0 release; Apache-2.0)
- One-machine architecture assumption: https://github.com/MODSetter/SurfSense/blob/main/docs/architecture/docker.md
- Egress consent-gating (upstream ADR 0017) and license server/hosted SearXNG shutdown (upstream ADR 0092): upstream ADRs referenced by the v2.4.0 docs
- Image: ghcr.io/modsetter/surfsense:2.4.0@sha256:8e8686e27f40d6b606044451938cb7f961a9c7f628ce45e30ec71c58d8c093ef (linux/amd64 only)

Repository references:

- In-namespace precedent: kube/deploy/apps/ai/deeptutor/ (app/hr.yaml, ks.yaml, README.md) — forward-auth, llmkube label, gvisor, VolSync block PVC, no es.yaml
- Canonical scaffold: kube/templates/test/ (app/chart.yaml pins app-template 5.0.1)
- ai namespace and shared-parent vars provider: kube/deploy/apps/ai/ns.yaml (restricted PSA), kube/deploy/apps/ai/vars.yaml
- VolSync PVC template: kube/deploy/core/storage/volsync/template/
- Forward-auth component: kube/deploy/core/ingress/envoy-gateway/forward-auth/
- llmkube OpenAI-compatible endpoint precedent: kube/deploy/apps/memini/app/hr.yaml, kube/deploy/apps/toolhive/mcp/mcp.yaml
- Master deployment list: kube/clusters/biohazard/flux/kustomization.yaml
- Conventions: AGENTS.md, .agents/app-deployment.md, .agents/security.md, .agents/storage.md, .agents/networking.md

Related ADRs:

- No prior ADR governs SurfSense; this is an initial record. ADR-0004 and ADR-0007 (rework) established the app-template deployment pattern this record follows for an app whose upstream chart exists; SurfSense has no chart, so the scaffold's raw-HelmRelease path applies directly. Numbering continues globally per the convention established in ADR-0002.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifests under kube/deploy/apps/ai/surfsense/ plus the 1Password, DNS, and forward-auth prerequisites).
- Verify gvisor compatibility during deployment validation; if incompatible, apply the documented fallback (hostUsers: false) and note it in the PR.
- Post-deploy runtime configuration in the SurfSense UI: llmkube OpenAI-compatible provider, documents, collections.
- Future opt-in decision if remote providers/plugins are enabled: internet egress via the egress.home.arpa label — amend this record with a new ADR only if the deployment topology itself changes.
- No follow-up ADR is expected unless the auth model, storage stack, or exposure topology changes; any such change would amend or supersede this record via a new ADR.
