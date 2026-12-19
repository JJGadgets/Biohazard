# ADR-0007: Rework the Paca Deployment onto the app-template Chart

## Status

Accepted

## Date

2026-12-19

## Deciders

Repo owner (JJGadgets / jj) directed the rework; an agent implemented it per AGENTS.md. This record accompanies the implementation on the feat/paca-app branch (PR #9188, JJGadgets/Biohazard) and is documented here for traceability. Verbatim mandate: "/manager rebase the feat/paca-app PR branch onto the latest main branch, and based on the latest AGENTS.md and .agents/ files, update the paca app manifests accordingly. also switch to app-template chart since we seem to need a lot of patches to the chart for the things we want and we disable a lot of what the chart offers anyway. also wherever possible, stick to PVC data instead of S3."

Follow-up direction (2026-12-19), verbatim: "sorry, change it to use Ceph RGW since native filesystem for storage backend isn't available anyways. then create a new PR for it." The follow-up reverses the PVC-first storage mandate: paca-api has no native filesystem storage backend, so the cluster-managed object storage (Ceph RGW) is preferred over adding a rustfs component. This record reflects the follow-up; every other decision is unchanged.

## Context

ADR-0004 (2026-12-12) deployed Paca v0.22.3 to biohazard via its upstream Helm chart (oci://ghcr.io/paca-ai/charts/paca) with Ceph RGW S3 object storage (ObjectBucketClaim paca-s3, storage.provider=rustfs path-style trick), chart-owned PVCs without VolSync (plugins on CephFS file, valkey on file), and a chart-created paca-sandbox namespace without PSA labels. Its Follow-Ups section anticipated this change: "No follow-up ADR is expected unless the chart is replaced, the auth model changes, or the storage stack is reworked; any such change would amend or supersede this record via a new ADR." This rework replaces the chart and reworks the storage stack; the auth model is untouched. A same-day owner follow-up (verbatim quote in Deciders) then reversed the storage half of the rework before merge: object storage stays on Ceph RGW.

Facts verified against the repository and upstream v0.23.0 before deciding (see Links):

1. The upstream chart needed extensive postRenderers JSON6902 patching: six Deployment/StatefulSet targets carried patches for netpol opt-in labels (db.home.arpa/pg, s3.home.arpa/store, authentik.home.arpa/oidc, egress.home.arpa/github, egress.home.arpa/apiserver, ingress.home.arpa/envoy-internal), hostAliases, TZ, STORAGE_UPSTREAM injection, and the automountServiceAccountToken/enableServiceLinks hardening defaults. The chart has no pod label/annotation/runtimeClass/securityContext extension points (ADR-0004 Context fact 2), so every such value is a JSON6902 patch targeting chart-rendered resource names and env arrays.
2. Many of the chart's components were disabled anyway: postgres (externalized to the dedicated CNPG cluster pg-paca), rustfs (replaced by RGW in ADR-0004), ingress (replaced by the envoy-internal HTTPRoute), nfsProvisioner (the cluster has a real RWX class), sshBastion, and portForward (no per-environment NodePort exposure).
3. Storage feasibility: paca-api has no non-S3 storage backend. services/api/internal/platform/storage/ at v0.23.0 contains exactly three files — storage.go (the Client interface), s3.go (S3Client, the only implementation), disposition.go. config.go declares Provider string with values "s3" or "rustfs" (default "rustfs"); load.go reads STORAGE_ACCESS_KEY_ID and STORAGE_SECRET_ACCESS_KEY via requireEnv unconditionally and defaults STORAGE_PROVIDER to "rustfs". "PVC data instead of S3" therefore cannot mean dropping the S3 API; it means running an S3-API-compatible server on a PVC instead of on RGW.
4. Version: paca v0.23.0 is the latest release (published 2026-12-17, verified via the GitHub releases API). The diff vs 0.22.3 is purely additive: a new mcp component (chart value mcp.enabled defaults to false; image ghcr.io/paca-ai/paca-mcp), OAUTH_* env gated on it (config.go: "unreleased until it is complete. Configure via OAUTH_ENABLED"), and AGENT_EVENTS_STREAM_MAXLEN. No renames or removals; storage handling unchanged.
5. Chart landscape: the canonical scaffold kube/templates/test/app/chart.yaml pins oci://ghcr.io/bjw-s-labs/helm/app-template tag 5.0.1, and six apps (stirling-pdf, lunar-ics, ai/deeptutor, mindwtr, sit-ics-go, minecraft) pin the same 5.0.1. Upstream's latest is 5.4.0; the 5.1.0–5.4.0 releases only bump the bundled common library (verified against the release notes).
6. PR #9188 is unmerged, so the rework is greenfield: there is no live Paca deployment to migrate, and the storage switch needs no data migration.
7. The upstream chart bundles rustfs 1.0.7 as a Chart.yaml dependency, and deploy/docker-compose.prod.yml runs rustfs/rustfs:1.0.7 with its main process as uid/gid 10001 — the exact image and UID the rustfs-on-PVC option (rejected by the owner's follow-up) would have reused.

## Decision Drivers

- Owner mandate: switch to the app-template chart; stick to PVC data instead of S3 wherever possible — reversed for object storage by the owner's 2026-12-19 follow-up (verbatim quote in Deciders): Ceph RGW, because paca-api has no native filesystem storage backend.
- Remove the JSON6902 postRenderers fragility (ADR-0004 negative consequence: chart upgrades can silently break label/env injection).
- Repo standardization: match the canonical app-template scaffold (AGENTS.md rule 12) and pass the app-conformance checks.
- Backup coverage: give the plugin state a real backup path (VolSync, Restic → Cloudflare R2). App data stays on RGW, whose redundancy is the accepted backup story (the follow-up's accepted tradeoff).
- Security: PSA labels on every namespace from creation; no new privileged surface; OBC-generated storage credentials (no new 1Password fields); Reloader-default secret rotation (rule 15).
- Minimal blast radius: reuse the existing VolSync and CNPG templates, change no core/shared-infra component, keep every choice reversible.
- Supply chain: digest-pinned images, Renovate-trackable, and a backup trigger wired through VS_APP_CURRENT_VERSION.

## Scope

In scope: the reworked Paca deployment architecture — chart choice and pin, paca version bump, app-data storage stack, plugins PVC backup, valkey workload shape, gateway retention, sandbox namespace ownership and PSA, secret composition, and the replacement of postRenderers with native app-template values and netpol labels.

Out of scope: the auth model (carried over unchanged), the dedicated CNPG cluster pg-paca's design (carried over, including its PHASE-1/PHASE-2 bootstrap dance), ingress topology (carried over), any change to core or shared-infra components, enabling the mcp component, and any other app.

## Considered Options

1. Keep the upstream paca chart (ADR-0004 status quo).
2. Replace it with the repo-standard bjw-s app-template 5.0.1. **(Chosen.)**
3. Fork or vendor the upstream chart and add extension points.
4. App data on Ceph RGW via ObjectBucketClaim (ADR-0004 status quo). **(Chosen — carried over by the owner's 2026-12-19 follow-up.)**
5. App data on rustfs 1.0.7 as an app-template controller on a VolSync-backed PVC. **(Rejected by the owner's 2026-12-19 follow-up; see Pros and Cons.)**
6. App data on a different S3-API server on a PVC (e.g. MinIO).
7. Plugins PVC without VolSync (status quo) vs. a second VolSync Kustomization. **(Chosen: VolSync.)**
8. Valkey as a StatefulSet with volumeClaimTemplates (chart shape) vs. a Deployment with an inline PVC. **(Chosen: Deployment.)**
9. Drop the Caddy gateway and express routing with HTTPRoute only.
10. Keep the Caddy gateway controller, syncing its Caddyfile by hand from upstream. **(Chosen.)**
11. Leave paca-sandbox chart-created without PSA labels (status quo).
12. Make paca-sandbox a repo-owned Namespace with PSA baseline. **(Chosen.)**
13. Storage keys generated by the ObjectBucketClaim vs. 1Password fields shared by rustfs and api. **(Chosen: ObjectBucketClaim — the rustfs consumer is gone.)**
14. Pin app-template 5.4.0 (upstream latest) vs. 5.0.1 (canonical scaffold). **(Chosen: 5.0.1.)**
15. Stay on paca 0.22.3 vs. bump to 0.23.0. **(Chosen: 0.23.0.)**

## Decision

We rework the Paca deployment (PR #9188) with the following decisions:

1. **Replace the upstream chart with bjw-s app-template 5.0.1.** Deploy Paca through oci://ghcr.io/bjw-s-labs/helm/app-template, tag 5.0.1 — the pin in the canonical scaffold kube/templates/test/app/chart.yaml — via an app-local OCIRepository + Flux HelmRelease, as six controllers (api, web, realtime, agent-runner, gateway, valkey). Rule-3 tension noted: upstream's latest app-template is 5.4.0, while the scaffold and six apps pin 5.0.1; AGENTS.md rule 12 makes the canonical template overruling, and the 5.1.0–5.4.0 releases are common-library bumps only, so moving the pin later is an independent low-risk chore rather than rework. Rejected: keeping the upstream chart (patch fragility, disabled components); forking the chart (rebase burden — ADR-0004 rejected the same).

2. **Bump Paca 0.22.3 → 0.23.0, all five images digest-pinned.** v0.23.0 is the latest release (2026-12-17) and the diff vs 0.22.3 is purely additive (mcp component off by default, OAUTH_* env gated on it, AGENT_EVENTS_STREAM_MAXLEN; no renames or removals; storage handling unchanged). paca-api, paca-web, paca-realtime, paca-agent-runner, and paca-agent-server-goose are pinned at 0.23.0@sha256:... digests fetched live from ghcr via the Docker-Content-Digest method; the method was validated by reproducing all five existing 0.22.3 pins. The digest values live in the manifests, not here.

3. **App data stays on Ceph RGW via the ObjectBucketClaim (ADR-0004 decision 3 CARRIED OVER).** The owner's 2026-12-19 follow-up reverses the PVC-first storage mandate: paca-api has no native filesystem storage backend (Context fact 3), so the cluster-managed object storage is preferred over adding a single-replica rustfs component. ObjectBucketClaim paca-s3 (storageClassName rgw-${CLUSTER_NAME}, bucketName paca) is restored exactly as in ADR-0004, and the api storage keys come from the OBC-generated credentials via the kubernetes-paca SecretStore exactly as in ADR-0004 (S3_ACCESS_KEY_ID/S3_SECRET_ACCESS_KEY data entries; template keys STORAGE_ACCESS_KEY_ID/STORAGE_SECRET_ACCESS_KEY). The simplification versus ADR-0004: the gateway STORAGE_UPSTREAM (rook-ceph-rgw-${CLUSTER_NAME}.rook-ceph.svc:6953) is a native app-template value instead of a postRenderers JSON6902 patch, and the s3.home.arpa/store=rgw-${CLUSTER_NAME} netpol opt-in labels are native pod labels (api, agent-runner, gateway). paca-api talks S3 path-style to the RGW endpoint (STORAGE_PROVIDER=rustfs keeps ForcePathStyle on; any value except "s3" selects path-style, which RGW needs). Accepted tradeoff: RGW attachments have no backup path beyond RGW's own redundancy — ADR-0004's residual risk returns; the plugins PVC remains VolSync-backed (decision 4). The rustfs-on-PVC option is REJECTED (Considered Options 5): it added a single-replica component whose restarts take attachments offline, for data the cluster already stores redundantly in RGW. CNPG database backups KEEP using RGW barman-cloud via the core pg template (the cluster standard for DB backups; untouched).

4. **Plugins PVC becomes VolSync-backed.** PLUGINS_STORE=local on PVC paca-plugins (file CephFS RWX 5Gi), now also VolSync-backed through a dedicated VolSync Kustomization ("paca-plugins-pvc") — the linkding KS precedent. ADR-0004's VolSync two-owner conflict was an artifact of chart-owned PVCs; app-template's persistence.existingClaim removes it (the VolSync template owns the claim, the app-template consumes it). Mounts: api writes the backend/frontend/mcp/skills subPaths; gateway reads frontend/mcp/skills read-only.

5. **Valkey becomes a Deployment with an inline PVC, not a StatefulSet.** app-template 5.0.1 renders volumeClaimTemplates but has no values path to mount VCT volumes into containers (verified against the chart during planning), so the chart's StatefulSet shape is not portable. PVC paca-valkey-data: block-2 (RBD, 2-replica) RWO 5Gi, labelled kustomize.toolkit.fluxcd.io/prune: Disabled, ephemeral (no VolSync — conversation data). valkey/valkey:8-alpine digest unchanged (still latest).

6. **The Caddy gateway controller is retained.** HTTPRoute cannot express the gateway's routing: the /ws/* prefix-strip, mid-path WebSocket wildcards (/environments/*/terminal/ws, /environments/*/stats/ws), the /storage/* Host rewrite that keeps SigV4 valid, the internal :8080 plugin-bundle service, or the 10MB request-body-limit exemption for object-storage uploads. The Caddyfile is copied verbatim from upstream v0.23.0 deploy/helm/paca/files/Caddyfile into app/config/ and rendered with a configMapGenerator with disableNameSuffixHash (the insurgency-sandstorm precedent). caddy:2-alpine digest unchanged.

7. **paca-sandbox becomes a repo-owned Namespace with PSA baseline.** Second document in ns.yaml (the toolhive two-Namespace precedent), labelled PSA baseline/audit/warn with prune disabled — this FIXES ADR-0004's "chart creates paca-sandbox without PSA labels" gap. Goose sandbox images run as root by design, so baseline is the ceiling. The agent-runner RBAC (Role/RoleBinding in paca-sandbox, sandbox/rbac.yaml) is rendered by the paca-sandbox Kustomization because app-template cannot render cross-namespace Roles; the verb set matches the upstream chart role.yaml exactly: batch/jobs create/get/list/watch/delete; apps/deployments create/get/list/watch/patch/delete; persistentvolumeclaims create/get/list/watch/delete; services create/get/list/watch/patch/delete; pods get/list/watch; pods/log get; pods/exec create. dockerInSandbox=false stays (no privileged dind). The optional task k8s:race-ns-pod-security becomes obsolete.

8. **Secrets: one composing ExternalSecret; storage keys stay OBC-generated.** paca-secrets keeps the 1Password item "paca - biohazard" fields (JWT_SECRET, ADMIN_PASSWORD, ENCRYPTION_KEY 64-hex, INTERNAL_API_KEY, VALKEY_PASSWORD), the CNPG pg-paca-app composition (DATABASE_URL/REDIS_URL/POSTGRES_PASSWORD), and the OBC S3 key sources exactly as in ADR-0004: S3_ACCESS_KEY_ID/S3_SECRET_ACCESS_KEY read from the paca-s3 OBC-generated Secret via the kubernetes-paca SecretStore, composed into the template keys STORAGE_ACCESS_KEY_ID/STORAGE_SECRET_ACCESS_KEY. No new 1Password fields: the SECRET_PACA_STORAGE_ACCESS_KEY_ID/SECRET_PACA_STORAGE_SECRET_ACCESS_KEY fields the rustfs-on-PVC option needed do not exist. Reloader's cluster-wide autoReloadAll=true handles rotation (ADR-0004's manual-rollout caveat was chart-checksum coupling; obsolete). No Reloader annotations (repo default, rule 15).

9. **All postRenderers are eliminated; native app-template values replace them.** Pod labels provide the netpol opt-ins: db.home.arpa/pg=pg-paca + s3.home.arpa/store=rgw-${CLUSTER_NAME} + authentik.home.arpa/oidc=allow + egress.home.arpa/github=allow (api); db.home.arpa/pg + s3.home.arpa/store=rgw-${CLUSTER_NAME} + egress.home.arpa/apiserver=allow (agent-runner); ingress.home.arpa/envoy-internal=allow + s3.home.arpa/store=rgw-${CLUSTER_NAME} (gateway). hostAliases for authentik, TZ, and automountServiceAccountToken/enableServiceLinks become native values. PSA stays baseline for ns paca (upstream images run as root; runAsNonRoot is not viable). The internal-only HTTPRoute paca on envoy-internal (sectionName internal) → paca-gateway:80 is unchanged; TLS ends at envoy; cookieSecure=true; trustedProxyHops=2.

10. **Unchanged.** The dedicated CNPG cluster pg-paca (app-owned paca-db Kustomization, local-xfs, 3 replicas, 20Gi; the PHASE-1 bootstrap patch stays until the first base backup — separate follow-up); authentik native OIDC (runtime-registered; auth model unchanged); the vars.yaml provider; the master kustomization registration; the CNPG template and VolSync template themselves; no core/shared-infra changes.

### Relationship to ADR-0004

This ADR amends and partially supersedes ADR-0004:

- Supersedes decision 1 (chart choice): upstream chart → app-template 5.0.1.
- Carries over decision 3 (object storage): Ceph RGW via ObjectBucketClaim stays — NOT superseded. Simplified versus ADR-0004: the gateway STORAGE_UPSTREAM is a native app-template value instead of a postRenderers patch, and the s3.home.arpa/store opt-in labels are native pod labels. The api storage keys come from the OBC-generated credentials via the kubernetes-paca SecretStore exactly as in ADR-0004.
- Supersedes decision 4 (PVCs): chart-owned PVCs without VolSync → VolSync-backed paca-plugins only; valkey moves from chart StatefulSet to app-template Deployment. No paca-data PVC exists: app data stays on RGW (decision 3 carried over).
- Supersedes decision 6 (postRenderers JSON6902 patching): native app-template values.
- Supersedes the sandbox half of decision 7: chart-created paca-sandbox without PSA → repo-owned Namespace with baseline PSA (the baseline level for ns paca itself carries over).
- Carries over the storage-keys half of decision 8: OBC-generated S3 keys via the kubernetes-paca SecretStore, composed by the ExternalSecret exactly as in ADR-0004 (no new 1Password fields; the composing-ExternalSecret pattern is unchanged).
- Carries over unchanged: decisions 2/5 (dedicated CNPG cluster pg-paca), decision 5/9 (native OIDC against authentik, runtime-registered), decision 9/13 (internal-only ingress via envoy-internal).

ADR-0004 remains immutable as the historical record; its Follow-Ups anticipated exactly this trigger ("No follow-up ADR is expected unless the chart is replaced ... or the storage stack is reworked"). Where this ADR and ADR-0004 appear to conflict, this ADR governs.

## Rationale

- The owner's mandates (app-template; storage per the 2026-12-19 follow-up: Ceph RGW because paca-api has no native filesystem storage backend) are the decision's origin; everything else follows from them plus the repo's standing constraints.
- app-template removes the entire patch surface that made ADR-0004 fragile: labels, hostAliases, TZ, and the hardening defaults become native values, and the chart the scaffold already standardizes on is Renovate-tracked like every other app. The 5.0.1 pin follows rule 12 (canonical template overruling) rather than rule 3 (latest); the gap is narrow (5.1.0–5.4.0 are common-library bumps) and closing it later is an independent chore.
- The follow-up storage decision is the owner's call and the safer engineering one: paca-api's storage layer has exactly one backend implementation (S3Client) with unconditional credential requirements, so "PVC data instead of S3" could only mean an extra S3-API server on a PVC — a single-replica component whose restarts take attachments offline. The cluster already runs RGW as its object-storage standard (rook-ceph; the OBC pattern is proven by ADR-0004 and the pg-paca barman-cloud backups), so reusing it adds no component, no image, and no new supply-chain surface.
- VolSync on the plugins PVC closes that part of the backup gap ADR-0004 documented; the two-owner conflict that blocked VolSync under the chart disappears because app-template consumes existingClaim instead of creating PVCs. App data stays on RGW, whose redundancy is the accepted backup story (the ADR-0004 residual risk returns by owner decision).
- Retaining the Caddy gateway is forced by routing features the Gateway API cannot express (prefix-strip, mid-path WebSocket wildcards, Host rewrite for SigV4, internal bundle service, body-limit exemption); copying the Caddyfile verbatim from the pinned upstream tag keeps the routing behavior identical to what ADR-0004 validated.
- A repo-created paca-sandbox with baseline PSA is strictly better than the chart-created namespace (no enforcement, race-task workaround) and costs one Namespace document plus a Role/RoleBinding with the upstream-verified verb set.
- OBC-generated storage keys need no owner-managed fields at all: the api is the only consumer, the ExternalSecret composition pattern from ADR-0004 covers it, and Reloader's cluster default handles rotation without annotations.
- The version bump is safe because 0.23.0's diff is purely additive and PR #9188 is unmerged, so no migration exists to complicate it.

## Consequences

Positive:

- No extra component: app data stays on the cluster's object-storage standard (Ceph RGW); the OBC pattern is proven (ADR-0004; the pg-paca barman-cloud backups). The storage change adds no images, PVCs, controllers, or Kustomizations.
- No more JSON6902 postRenderers: netpol labels (including s3.home.arpa/store), hostAliases, TZ, and the hardening defaults are native app-template values, so chart upgrades cannot silently break them.
- paca-sandbox has PSA baseline labels from creation; the k8s:race-ns-pod-security workaround is obsolete.
- Paca now matches the canonical app-template scaffold (rule 12) and the app-conformance checks; the repo maintains one chart shape instead of two.
- Storage credentials are generated in-cluster by the OBC and compose through the existing ExternalSecret; rotation rides Reloader's cluster default, with no new 1Password fields.
- The plugins PVC keeps real VolSync backups (Restic → Cloudflare R2, scheduled plus an on-image-update trigger keyed to the paca-api image ref).

Negative:

- RGW attachments have no backup path beyond RGW's own redundancy — ADR-0004's residual risk returns (accepted by the owner's 2026-12-19 direction).
- The app-template rewrite means the repo now owns the six-component lifecycle (api, web, realtime, agent-runner, gateway, valkey) — including Caddyfile sync-by-hand from upstream on every version bump (upstream itself hand-syncs files/Caddyfile from deploy/caddy/Caddyfile; that burden transfers to this repo).
- Rule-3 tension: the pin is 5.0.1 while upstream's latest is 5.4.0; the canonical scaffold justifies it, but a future reader may ask why the repo lags the chart.
- Greenfield-only benefit: PR #9188 is unmerged, so no live migration, rollback, or restore path is exercised by this change; reversibility is theoretical until the first deployment.
- sslmode=require without CA pinning carries over from ADR-0004 (unchanged).

Neutral or operational:

- Out-of-band prerequisite delta: none for storage — the 1Password item "paca - biohazard" keeps the original five SECRET_PACA_* fields (the SECRET_PACA_STORAGE_* fields the rustfs option needed do not exist); pre-merge, confirm the bucket name "paca" is free on RGW.
- The mcp component ships off by default; enabling it later requires trusted HTTPS (OAUTH_* gating) plus OAUTH_HMAC_SECRET — a future decision, not this one.
- PHASE-2 CNPG follow-up unchanged: remove the bootstrap patch after the first base backup lands in the pg-paca bucket.
- The sandbox netpol and vars wiring are unchanged; only the sandbox RBAC moves from chart to repo.

## Pros and Cons of the Options

### 1. Keep the upstream paca chart (status quo)

- Pros: zero rewrite; upstream owns migrations and sandbox RBAC.
- Cons: the patch surface ADR-0004 documented persists and grows (labels, hostAliases, TZ, STORAGE_UPSTREAM, hardening defaults are all JSON6902); most components are disabled anyway; the chart's gaps (no label/securityContext/runtimeClass extension points) are upstream's to fix, on upstream's timeline.
- Rejected: contradicts the owner mandate; the disabled components and patch fragility outweigh lifecycle ownership.

### 2. bjw-s app-template 5.0.1 (chosen)

- Pros: repo-standard chart (canonical scaffold pin, six apps match); native pod labels, hostAliases, TZ, securityContext, existingClaim persistence — every ADR-0004 postRenderer becomes a value; Renovate-tracked like every other app.
- Cons: the repo owns the component lifecycle; Caddyfile sync-by-hand; rule-3 tension with the 5.4.0 latest.
- Chosen: satisfies the owner mandate and every other driver.

### 3. Fork or vendor the upstream chart

- Pros: extension points become first-class values.
- Cons: rebase on every upstream release — the burden postRenderers already avoids (ADR-0004 rejected the same option).
- Rejected: maintenance burden.

### 4. App data on Ceph RGW via ObjectBucketClaim (ADR-0004 status quo)

- Pros: zero new components; the cluster's object-storage standard; bucket credentials generated in-cluster; the pattern is proven by ADR-0004 and the pg-paca barman-cloud backups.
- Cons: attachments stay outside VolSync backup coverage (beyond RGW redundancy); requires the s3.home.arpa/store egress labels and the provider=rustfs path-style trick.
- Chosen: the owner's 2026-12-19 follow-up — paca-api has no native filesystem storage backend, so cluster-managed object storage beats adding a single-replica rustfs component.

### 5. rustfs 1.0.7 on a VolSync-backed PVC (rejected by the 2026-12-19 follow-up)

- Pros: real Restic → R2 backups of app data; reuses the exact image upstream bundles and compose runs (1.0.7, uid/gid 10001); VS_APP_CURRENT_VERSION backup trigger wired per storage.md; the maximal move for "PVC data instead of S3" (paca-api's only backend is S3-API, so an S3-API server on a PVC is it).
- Cons: one extra single-replica component; attachments briefly unavailable during restarts; a new supply-chain image to vet and track.
- Rejected: the owner determined that, since paca-api has no native filesystem storage backend, the cluster-managed object storage (RGW) is preferred over adding a single-replica rustfs component. Accepted tradeoff: RGW attachments unbacked beyond RGW redundancy — the ADR-0004 residual risk returns; the plugins PVC remains VolSync-backed.

### 6. A different S3-API server on a PVC (e.g. MinIO)

- Pros: also satisfies the mandate.
- Cons: a second, separately vetted supply-chain component for no gain — rustfs is already the upstream-supported storage component.
- Rejected: no advantage over reusing upstream's own choice.

### 7. Plugins PVC: VolSync vs. none

- Pros (VolSync): off-cluster backups of plugin state at the cost of one more Kustomization.
- Cons (none): plugins lose their backup path; ADR-0004 accepted this only because re-installability lowered the risk.
- Chosen: VolSync (second KS, linkding precedent) — the two-owner conflict was a chart artifact; app-template existingClaim removes it.

### 8. Valkey: StatefulSet vs. Deployment

- Pros (StatefulSet): stable network identity; chart-parity shape.
- Cons (StatefulSet): app-template 5.0.1 renders volumeClaimTemplates but has no values path to mount VCT volumes into containers — the chart shape is not portable.
- Chosen: Deployment + inline block-2 PVC (prune Disabled, ephemeral). Valkey data is conversation state; stability requirements are low.

### 9. Drop the Caddy gateway (HTTPRoute only)

- Pros: one fewer component; Gateway API native.
- Cons: cannot express the /ws/* prefix-strip, mid-path WebSocket wildcards, the /storage/* Host rewrite for SigV4, the internal :8080 plugin-bundle service, or the body-limit exemption — the app would break.
- Rejected: functionally infeasible.

### 10. Keep the Caddy gateway (chosen)

- Pros: preserves every validated routing behavior; Caddyfile copied verbatim from the pinned upstream tag.
- Cons: the repo hand-syncs the Caddyfile per upstream bump.
- Chosen: the only option that keeps the app working.

### 11. Chart-created paca-sandbox (status quo)

- Pros: nothing to render.
- Cons: no PSA enforcement (ADR-0004 residual risk); the race-task workaround; the chart's namespace guard only skips when ns == release ns.
- Rejected: the repo can own it cleanly now.

### 12. Repo-owned paca-sandbox with baseline PSA (chosen)

- Pros: PSA labels from creation; prune-disabled Namespace document (toolhive precedent); RBAC with the upstream-verified verb set rendered by the sandbox KS.
- Cons: one more repo-owned resource; cross-namespace RBAC cannot live in the app-template release.
- Chosen: strictly better security posture at trivial cost.

### 13. Storage keys: OBC-generated vs. 1Password

- Pros (OBC): generated in-cluster; zero owner-managed fields; the ExternalSecret composition pattern is proven by ADR-0004; rotation rides Reloader's cluster default. Cons: none material — the api is the only consumer.
- Pros (1Password): would give rustfs and api one source of truth. Cons: two new fields for a component that no longer exists.
- Chosen: ObjectBucketClaim-generated keys (the rustfs consumer that motivated the 1Password option is gone).

### 14. app-template 5.4.0 vs. 5.0.1

- Pros (5.4.0): rule-3 latest. Cons: departs from the canonical scaffold pin the six apps share.
- Chosen: 5.0.1 (rule 12 canonical overruling); the 5.1.0–5.4.0 releases are common-library bumps only, so a later bump is an independent chore.

### 15. paca 0.22.3 vs. 0.23.0

- Pros (0.23.0): latest release (2026-12-17), additive-only diff, five digest-pinned images.
- Chosen: 0.23.0.

## Links

Upstream references (verified 2026-12-19 against v0.23.0):

- Paca repository and tag: https://github.com/Paca-AI/paca/tree/v0.23.0 (release published 2026-12-17)
- Storage package (Client interface + the only implementation): https://github.com/Paca-AI/paca/tree/v0.23.0/services/api/internal/platform/storage (storage.go, s3.go, disposition.go)
- Storage config: https://github.com/Paca-AI/paca/blob/v0.23.0/services/api/internal/config/config.go (Provider values "s3" or "rustfs", default "rustfs") and load.go (requireEnv STORAGE_ACCESS_KEY_ID/STORAGE_SECRET_ACCESS_KEY; STORAGE_PROVIDER default)
- mcp component (off by default): https://github.com/Paca-AI/paca/blob/v0.23.0/deploy/helm/paca/values.yaml (mcp.enabled: false)
- Chart rustfs dependency 1.0.7: https://github.com/Paca-AI/paca/blob/v0.23.0/deploy/helm/paca/Chart.yaml
- Gateway Caddyfile: https://github.com/Paca-AI/paca/blob/v0.23.0/deploy/helm/paca/files/Caddyfile
- agent-runner RBAC verbs: https://github.com/Paca-AI/paca/blob/v0.23.0/deploy/helm/paca/templates/agent-runner/role.yaml
- docker-compose stack (rustfs/rustfs:1.0.7, uid/gid 10001): https://github.com/Paca-AI/paca/blob/v0.23.0/deploy/docker-compose.prod.yml
- app-template releases (5.4.0 latest; 5.1.0–5.4.0 common-library bumps): https://github.com/bjw-s-labs/helm-charts/releases
- rustfs image: docker.io/rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c (digest verified on Docker Hub)

Repository references:

- Canonical scaffold chart pin: kube/templates/test/app/chart.yaml (app-template 5.0.1)
- VolSync template: kube/deploy/core/storage/volsync/template/
- CNPG cluster template: kube/deploy/core/db/pg/clusters/template/
- Two-VolSync-KS precedent: kube/deploy/apps/linkding/ks.yaml
- block + RWO + VolSync precedent: kube/deploy/apps/openclaw/ks.yaml (openclaw-pvc)
- Two-Namespace ns.yaml precedent: kube/deploy/apps/toolhive/ns.yaml
- configMapGenerator precedent: kube/deploy/apps/insurgency-sandstorm/app/config/kustomization.yaml
- Reloader cluster default: kube/deploy/core/reloader/app/hr.yaml (autoReloadAll: true)
- Master deployment list: kube/clusters/biohazard/flux/kustomization.yaml (paca entry)
- Conventions: AGENTS.md, .agents/app-deployment.md, .agents/storage.md, .agents/cnpg.md, .agents/security.md

Related ADRs:

- [ADR-0004: Deploy the Paca App to biohazard via Its Upstream Helm Chart with Dedicated CNPG and Ceph Storage](0004-deploy-paca-app.md) — the record this ADR amends and partially supersedes (mapping in "Relationship to ADR-0004" above). The tree also carries two historical 0004 duplicates (0004-migrate-flux-local-ci-to-konflate.md, 0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) and two historical 0005 duplicates; numbering continues globally per the convention established in ADR-0002, and 0007 is the next free number.
- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — no conflict; runtimeClass remains unset for Paca because upstream images run as root (PSA baseline is the ceiling), even though app-template now offers a runtimeClassName values path. Adding isolation is a possible future hardening, not a decision here.
- [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) / [ADR-0003](0003-use-keyless-access-for-web-search-mcp-providers.md) — unrelated topics (web-search MCP providers); no conflict.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifests under kube/deploy/apps/paca/ plus the out-of-band prerequisites).
- Pre-merge: confirm the bucket name "paca" is free on RGW (the ObjectBucketClaim cannot bind on a taken name); anonymous ghcr.io/paca-ai pulls must work.
- PHASE-2 CNPG bootstrap follow-up (carried over from ADR-0004): remove the bootstrap.recovery/externalClusters patch in a commit after the first base backup lands in the pg-paca bucket (arms self-healing).
- Core pg template NAS-dump pguser fix (out of scope): the template's nightly pg_dump CronJob reads pguser credentials dedicated clusters never create (identical for pg-authentik); fixing it is a separate change.
- Runtime SSO registration in the Paca admin UI after first boot (carried over; auth model unchanged).
- Record the api image's "app" user uid/gid after first boot and align the paca-plugins PVC ownership if needed (the api side is unverified until first boot).
- Upstream issue suggestions from ADR-0004 (pod-label extension point, STORAGE_UPSTREAM wiring, sandbox-namespace guard) are now moot for this deployment — the chart is replaced; the Caddyfile sync-by-hand burden is repo-owned instead.
- The optional task k8s:race-ns-pod-security is obsolete (paca-sandbox is repo-created with PSA baseline).
- Render review of the reworked manifests through the konflate CI pipeline (the flux-local → konflate migration record is docs/adr/0004-migrate-flux-local-ci-to-konflate.md).
