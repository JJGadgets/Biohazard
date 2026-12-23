# ADR-0010: Deploy the NousResearch Hermes Agent in the ai Namespace

## Status

Accepted

## Date

2026-12-13

## Deciders

Repo owner (JJGadgets / jj) directed this feature. This record accompanies the implementation: the decision was made by the owner during planning and documented here for traceability. The owner (jj) additionally performs the manual pre-merge `agent-misc` data migration described below.

## Context

The biohazard cluster is reconciled by Flux from this monorepo, and every deployed app is listed in the master kustomization `kube/clusters/biohazard/flux/kustomization.yaml`. The repo owner requested deployment of the NousResearch Hermes Agent (`docker.io/nousresearch/hermes-agent` — an AI agent runtime with an HTTP API on port 8642, a single state directory `/opt/data`, and bundled Chromium/Playwright browser tooling) into the existing `ai` namespace.

The `ai` namespace (`kube/deploy/apps/ai/`) already exists and enforces Pod Security Admission `restricted` (enforce/audit/warn) via `kube/deploy/apps/ai/ns.yaml`. It currently hosts DeepTutor (`kube/deploy/apps/ai/deeptutor/` — app-template chart 5.0.1, gvisor, VolSync-backed `block` PVC, UID 1000) and the shared app-vars ExternalSecret (`kube/deploy/apps/ai/vars.yaml`). OpenClaw, the other agent workload, runs in its own `openclaw` namespace as UID 1000 (the upstream `node` user) and keeps regenerable tool caches in a non-VolSync misc PVC `openclaw-misc` (storageClass `block-2`, ReadWriteOnce, `prune: Disabled`) mounted via subPaths for Homebrew, mise, Go, Gradle, and cache trees (`kube/deploy/apps/openclaw/app/pvc.yaml`, `kube/deploy/apps/openclaw/app/hr.yaml`).

Two image facts established during planning constrain everything else (image reference verified against Docker Hub on 2026-12-23: tag `v1.0.8`, pushed 2026-12-20, is the latest stable release tag, and its manifest-list digest matches the pin in this record):

1. The image is s6-overlay based, and its stage2 hook / main wrapper only accepts UID 0 (root) or the image's build-time `hermes` user UID, which is **10000**. No other UID is supported.
2. The application keeps all of its state in one directory, `/opt/data`, and serves its API on port 8642.

The `ai` namespace's `restricted` Pod Security Admission (`runAsNonRoot: true`, no root) therefore rules out UID 0, and the image rules out every other UID including 1000. The only viable runtime UID is **10000**. Because the `openclaw-misc` trees are owned by UID/GID 1000, giving hermes those caches requires a migrated copy re-owned to 10000 — not a shared mount.

The repo already contains scaffolding for that migration: `kube/deploy/apps/openclaw/app/pvc-migrate.yaml` declares VolumeSnapshot `openclaw-misc` (a snapshot of the openclaw misc PVC) and a ReferenceGrant authorizing a PersistentVolumeClaim in namespace `ai` to reference that snapshot cross-namespace.

The memini memory server's ExternalSecret already provisions a `biohazard-hermes` API key (`kube/deploy/apps/memini/app/es.yaml`), so hermes's memory integration needs no new memini-side 1Password field.

Standing cluster constraints apply: default-deny egress with label-based opt-in network policies (`AGENTS.md` "Network Policies", `.agents/networking.md`), secret hygiene via 1Password → ExternalSecret only, digest-pinned images, and gvisor/kata runtime isolation as defense in depth (ADR-0001; `kube/deploy/core/runtime/gvisor/`, `kube/clusters/biohazard/config/kata.yaml`).

**ADR convention.** Per the convention established by ADR-0002, ADRs live in `docs/adr/`, filenames are `NNNN-<slug>.md`, and titles are `ADR-NNNN: <title>`. This record takes the next free number above the highest existing ADR number in `docs/adr/` (0009), so it is ADR-0010.

## Decision Drivers

- Owner-directed deployment of the Hermes Agent into the existing `ai` namespace; no new namespace.
- Hard compatibility floor: the image only runs as UID 0 or 10000, and `restricted` PSA forbids UID 0 → UID 10000 is forced.
- Reuse of existing agent tool caches (Homebrew, mise, Go, Gradle) without re-downloading tens of GiB, via a migrated copy of `openclaw-misc` rather than a shared mount.
- Preserve the cluster default-deny egress posture and least privilege; hermes does not call the Kubernetes API (unlike openclaw), so it needs no RBAC and no service-account token.
- Consistency with the ai-namespace deployment pattern: deeptutor's app-template 5.0.1 layout, Flux app + PVC Kustomizations with `dependsOn`, gvisor runtime, VolSync-backed data PVC.
- No plaintext secrets in Git; 1Password → ExternalSecret only.
- Reversibility: removing hermes must be a small, reviewable change (drop the master-kustomization entry and the app tree).

## Scope

In scope: the deployment decision for hermes as a whole — placement and Flux wiring, the forced runtime UID, the `agent-misc` PVC and its owner-performed migration, the VolSync-backed hermes data PVC, runtime-class choice, container security posture, ingress/egress exposure and policy scoping, and secret sourcing. These are one deployment decision whose sub-choices are forced or shaped by the UID/PSA constraint intersection; they are recorded together following the ADR-0002 precedent.

Out of scope: exhaustive manifest contents (tracked in the implementation PR), hermes application configuration and tuning (models, channels, prompts), the migration mechanics themselves (owner-executed; only the claim declaration and the migration prerequisites are decided here), any change to openclaw, deeptutor, or cluster-wide policies, and the open runtime-verification questions listed in Consequences and Follow-Ups.

## Considered Options

1. Run hermes as UID 0 (root) in `ai`.
2. Run hermes as UID 1000 (openclaw's convention) and share `openclaw-misc` directly.
3. Run hermes as UID 10000 (the image's `hermes` user) — the only UID both the image and `restricted` PSA accept. **(Chosen.)**
4. Deploy hermes in its own new namespace instead of `ai`.
5. Give hermes a fresh, empty misc PVC instead of migrating `openclaw-misc` data.
6. Data PVC: VolSync-backed (deeptutor/openclaw pattern) vs. plain PVC without backups. **(VolSync chosen.)**
7. Runtime class: `gvisor` (ai-namespace convention) vs. `kata` (fallback defined in `kube/clusters/biohazard/config/kata.yaml`) vs. plain `runc`.
8. Network-policy scoping: a namespace-wide `endpointSelector: {}` CiliumNetworkPolicy (openclaw's pattern) vs. a hermes-scoped policy keyed on `app.kubernetes.io/name: hermes`. **(hermes-scoped chosen.)**
9. Secrets: a dedicated `hermes-secrets` ExternalSecret (openclaw-secrets pattern) vs. folding hermes keys into the shared `ai` vars ExternalSecret. **(dedicated chosen.)**

## Decision

We will deploy the NousResearch Hermes Agent (`docker.io/nousresearch/hermes-agent`, pinned `v1.0.8@sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0`) as a new app in the existing `ai` namespace, reconciled by Flux via the bjw-s app-template chart (5.0.1), running as non-root UID/GID 10000 under gvisor.

1. **Placement and structure.** New app tree `kube/deploy/apps/ai/hermes/` mirroring `kube/deploy/apps/ai/deeptutor/` — the cleanest ai-namespace example: app-local `app/chart.yaml` (OCIRepository pinning app-template 5.0.1), `app/hr.yaml` (HelmRelease), explicit `app/kustomization.yaml`, and app + PVC Flux Kustomizations in `ks.yaml`. Registered by adding `../../../deploy/apps/ai/hermes/` to the master kustomization `kube/clusters/biohazard/flux/kustomization.yaml`, alongside the existing `ai/` and `ai/deeptutor/` entries. No new Namespace: `ai` already exists and enforces `restricted` (`kube/deploy/apps/ai/ns.yaml`).

2. **Forced runtime UID 10000.** The image's s6 stage2 hook / main wrapper only accepts UID 0 or the build-time `hermes` UID (10000), and `restricted` PSA forbids UID 0. The workload therefore runs with `runAsNonRoot: true` and `runAsUser`/`runAsGroup`/`fsGroup` 10000. Consequence: the image cannot run as UID 1000 (openclaw's convention), so hermes cannot reuse `openclaw-misc`'s UID-1000 ownership in place.

3. **`agent-misc` PVC (owner-performed, pre-merge).** A PVC named `agent-misc` in namespace `ai` holds a migrated **copy** of `openclaw/openclaw-misc` (mise toolchains, Homebrew, Go cache, Gradle cache, etc.), mounted with the same subPath layout openclaw uses for its misc PVC (`kube/deploy/apps/openclaw/app/hr.yaml`: brew, mise, go, gradle, cache). The repo declares the claim mirroring `openclaw-misc` (`kube/deploy/apps/openclaw/app/pvc.yaml`): storageClassName `block-2`, ReadWriteOnce, `kustomize.toolkit.fluxcd.io/prune: Disabled`, and **not** VolSync-backed. The data copy and the hard re-ownership `chown -R 10000:10000` of the migrated trees are performed **manually by the repo owner (jj) before the PR merges** — Flux never touches the data. The pre-existing `kube/deploy/apps/openclaw/app/pvc-migrate.yaml` already declares VolumeSnapshot `openclaw-misc` and a ReferenceGrant authorizing a PVC in namespace `ai` to reference that snapshot.

4. **Hermes data PVC.** A separate VolSync-backed PVC for hermes's single state directory `/opt/data`, created by a `hermes-pvc` Flux Kustomization (label `pvc.home.arpa/volsync: "true"`) pointing at the VolSync template (`kube/deploy/core/storage/volsync/template`) with SC `block`, ReadWriteOnce, and RUID/RGID/RFSG 10000 — the deeptutor/openclaw pattern (`kube/deploy/apps/ai/deeptutor/ks.yaml`). `hermes-app` dependsOn `hermes-pvc`.

5. **Runtime class.** `runtimeClassName: gvisor`, matching the ai-namespace convention (openclaw, deeptutor) and ADR-0001's isolation posture. Residual risk: the image's bundled Chromium/Playwright browser tools may need a real kernel; the fallback `kata` RuntimeClass is already defined (`kube/clusters/biohazard/config/kata.yaml`). This is a runtime-verification item, not a settled fact (see Consequences and Follow-Ups).

6. **Security posture.** `runAsNonRoot: true`; `runAsUser`/`runAsGroup`/`fsGroup` 10000; `readOnlyRootFilesystem: true` with memory-backed emptyDir mounts for `/tmp` and `/run` (s6-overlay requires a writable `/run`, and a non-root container cannot create its own tmpfs mounts); drop ALL capabilities; `allowPrivilegeEscalation: false`; `seccompProfile: RuntimeDefault`. No RBAC and `automountServiceAccountToken: false` — hermes does not call the Kubernetes API, unlike openclaw (`kube/deploy/apps/openclaw/app/hr.yaml` grants pods/exec plus a `view` ClusterRoleBinding for its LLM-deploy workflow; hermes needs neither). The image is pinned by digest.

7. **Networking.** Pod opt-in labels: `ingress.home.arpa/envoy-internal`, `ai.internal/llmkube`, `egress.internal/toolhive`, `egress.home.arpa/github`, `egress.home.arpa/pypi`, `dns.home.arpa/l7` — each consuming an existing label-based policy (`kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`, `kube/deploy/apps/llmkube/app/netpol.yaml`, `kube/deploy/apps/toolhive/mcp/netpol.yaml`, `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml`, `kube/deploy/core/_networking/cilium/netpols/cluster-default-kube-dns.yaml`). An HTTPRoute to the `envoy-internal` Gateway (`sectionName: internal`) on hostname `${APP_DNS_HERMES}`, following the deeptutor route pattern. One **hermes-scoped** CiliumNetworkPolicy (`endpointSelector` matching `app.kubernetes.io/name: hermes`) for FQDN egress — explicitly **not** a namespace-wide `endpointSelector: {}` policy: the `ai` namespace is shared with deeptutor, and a namespace-wide policy would hijack or restrict it.

8. **Secrets and vars.** ExternalSecret `hermes-secrets` extracting 1Password items "hermes - ${CLUSTER_NAME}" and "memini - ${CLUSTER_NAME}" (the memini item already scaffolds the `biohazard-hermes` key, `kube/deploy/apps/memini/app/es.yaml`), following the `openclaw-secrets` pattern (`kube/deploy/apps/openclaw/app/es.yaml`). `APP_DNS_HERMES` is added to `kube/deploy/apps/ai/vars.yaml`. No plaintext secrets in Git.

9. **Boundaries.** The deployment uses the image's native entrypoint/CMD (gateway run) — no sidecars, no wrapper scripts; an initContainer is added only if hermes setup turns out to be mandatory (likely not, since the ExternalSecret seeds the `.env` hermes expects). No unrelated refactors; changes stay within the requested scope (`AGENTS.md` rule 13).

## Rationale

- UID 10000 is not a preference but the intersection of two hard constraints: the image accepts only UID 0 or 10000, and `restricted` PSA rejects UID 0. Every other choice in this record (misc PVC copy + re-ownership, VolSync RUID/RGID/RFSG 10000) follows from it.
- A migrated **copy** of `openclaw-misc` re-uses the tool caches hermes needs without making two workloads share one PVC across namespaces: ReadWriteOnce plus divergent UID ownership make a direct share impossible. Copy + `chown -R 10000:10000` before merge keeps the merge gate clean — the PR is only valid once the owner has completed the migration.
- The cross-namespace reference is already authorized in-cluster by the ReferenceGrant in `kube/deploy/apps/openclaw/app/pvc-migrate.yaml`; the exact migration mechanics (snapshot-based `dataSourceRef` vs. rsync) are the owner's choice at execution time and deliberately left open.
- VolSync for `/opt/data` matches the repo's established pattern for app data needing backups (`.agents/storage.md`, `.agents/app-deployment.md`): scheduled plus on-image-update Restic replication to R2, health-checked by the PVC Kustomization. The misc PVC deliberately stays non-VolSync because its contents are regenerable caches (same rationale as `openclaw-misc`).
- gvisor preserves the ai-namespace isolation convention (ADR-0001) and defense in depth. kata is recorded as the fallback because browser sandboxing under gvisor is unverified; switching runtime class later is a one-line change, subject to kata's baremetal nodeSelector.
- The hermes-scoped netpol keeps default-deny egress intact for hermes without affecting deeptutor: an `endpointSelector: {}` policy in the `ai` namespace would apply to every pod in the shared namespace. The six connectivity needs reuse cluster-wide label-based policies that already exist, adding no new core policy (`AGENTS.md` "Network Policies" rules 1–4).
- No RBAC and no service-account token shrink hermes's blast radius: it is an agent runtime that talks to LLM endpoints, ToolHive, GitHub, and PyPI — not to the Kubernetes API. openclaw's `automountServiceAccountToken: true` + pods/exec Role exists solely for its LLM-deploy workflow and is deliberately not inherited.
- A dedicated `hermes-secrets` ExternalSecret isolates hermes credentials from the shared ai vars secret and follows the per-app secret pattern (`openclaw-secrets`, `qwen-code-secrets`), so a missing 1Password field fails only hermes's sync — the ExternalSecret failure-coupling risk ADR-0002 accepted is contained to this one app.

## Consequences

Positive:

- hermes joins deeptutor in `ai` with the full default-deny posture, gvisor isolation, a digest-pinned image, and least-privilege container settings; no new namespace and no new core policies.
- Tool caches (mise, Homebrew, Go, Gradle) are available to hermes on day one from the migrated copy, avoiding large re-downloads at first run under a default-deny egress policy.
- `/opt/data` is backed up by VolSync alongside the other ai-namespace app data, and the PVC Kustomization health-checks the ReplicationSource.
- Removal is cheap: delete the master-kustomization entry and the app tree; data-bearing PVCs carry `prune: Disabled`.

Negative:

- **UID-10000 lock-in.** The image's UID surface (0 or 10000) plus `restricted` PSA leaves no flexibility; any future workload needing a different UID cannot use this namespace's PSA level without a policy change.
- **Manual pre-merge migration.** The change is not deployable until jj has copied `openclaw-misc` into `agent-misc` and run `chown -R 10000:10000` on the migrated trees. This is a documented owner prerequisite, not an automation the repo provides.
- **Duplicated cache data.** The migrated copy consumes additional `block-2` capacity alongside `openclaw-misc`; after migration the two PVCs diverge and openclaw's caches keep evolving independently.
- One additional CiliumNetworkPolicy and one ExternalSecret to maintain per app.

Neutral or operational — **runtime-verification items (intentionally open; not resolved by this record):**

- **Top risk — s6 under gvisor as non-root:** whether the image's s6-overlay `/init` + `s6-setuidgid` path completes cleanly as UID 10000 under gvisor is unverified. If it does not, hermes may be incompatible with the `restricted` `ai` namespace altogether, and a follow-up ADR would be required (options include a namespace with a different PSA level or a patched/rebuilt image).
- **Browser tools under gvisor:** the bundled Chromium/Playwright tools may need a real kernel; if so, switch `runtimeClassName` to `kata` (`kube/clusters/biohazard/config/kata.yaml`; note its baremetal nodeSelector).
- **Migration mechanism:** the exact cross-namespace snapshot→PVC path the owner uses (VolumeSnapshot `dataSourceRef` vs. rsync) is not decided here; the existing ReferenceGrant covers the PVC-references-snapshot case.
- **Probe endpoint:** the exact health endpoint path on hermes's `:8642` API is not yet confirmed; probes are configured against it once verified in-cluster.
- **1Password prerequisite:** item "hermes - ${CLUSTER_NAME}" must exist before `hermes-secrets` can sync; the memini-side `biohazard-hermes` key already exists (`kube/deploy/apps/memini/app/es.yaml`).

## Pros and Cons of the Options

### 1. UID 0 (root) in `ai`

- Pros: matches the image's default accepted UIDs; no re-ownership needed for shared caches.
- Cons: violates `pod-security.kubernetes.io/enforce: restricted` on the `ai` namespace (`kube/deploy/apps/ai/ns.yaml`); the API server would reject the pod. Root in an agent runtime that executes model-driven shell and browser actions is also the worst possible security posture.
- Rejected: impossible under the namespace's PSA level, and unacceptable on security grounds.

### 2. UID 1000 (openclaw's convention), sharing `openclaw-misc`

- Pros: would match openclaw's UID and allow direct reuse of the existing misc PVC data and its ownership.
- Cons: the hermes image does not accept UID 1000 (only 0 or 10000); a cross-namespace RWO share would also conflict with openclaw's exclusive ownership.
- Rejected: image incompatibility. The UID-1000 convention exists only because openclaw's image uses the upstream `node` user.

### 3. UID 10000 (chosen)

- Pros: the only UID satisfying both the image and `restricted` PSA; keeps the ai namespace's non-root posture; aligns VolSync RUID/RGID/RFSG with the runtime UID.
- Cons: forces the migrated-copy + `chown -R 10000:10000` owner prerequisite and locks in the UID (see Consequences).
- Chosen: it is the only viable option, not a preference.

### 4. New dedicated namespace for hermes

- Pros: would allow a different PSA level (e.g. if the s6-under-gvisor verification fails) and isolate netpol scoping.
- Cons: the owner directed the `ai` namespace; `ai` already hosts the ai workload family, the shared vars, and the restricted baseline; a new namespace adds cluster surface (Namespace, vars ExternalSecret, netpols) for no current need.
- Rejected: contrary to the owner's placement decision; retained as the documented escape hatch if the s6/gvisor verification fails.

### 5. Fresh empty misc PVC (no migration)

- Pros: simplest declaration; no owner prerequisite; no duplicated data.
- Cons: hermes would re-install Homebrew, mise toolchains, and Go/Gradle caches on first use — tens of GiB of egress and setup time inside a default-deny egress policy that only allows the github/pypi FQDNs.
- Rejected: the owner wants the existing caches available; the migration is a one-time owner task.

### 6. Runtime class: gvisor vs. kata vs. runc

- gvisor (chosen): ai-namespace convention (openclaw, deeptutor) and the strongest sandboxing per ADR-0001; risk that the bundled Chromium/Playwright tools need a real kernel.
- kata: real-kernel VM isolation, already defined (`kube/clusters/biohazard/config/kata.yaml`), but its nodeSelector targets baremetal nodes and it departs from the ai convention; documented fallback.
- runc: no sandboxing; rejected — defense in depth is a repo-wide requirement for agent workloads that execute arbitrary model-driven code.

### 7. Netpol scoping: hermes-scoped vs. namespace-wide

- hermes-scoped (chosen): `endpointSelector` matching `app.kubernetes.io/name: hermes` affects only hermes; deeptutor keeps its current connectivity.
- Namespace-wide (`endpointSelector: {}`, openclaw's pattern in `kube/deploy/apps/openclaw/app/netpol.yaml`): acceptable in a single-app namespace, but `ai` is shared, so a namespace-wide policy would hijack or restrict deeptutor.
- Chosen: hermes-scoped, consistent with `AGENTS.md` "Network Policies" (keep core policies generalized; apps opt in via labels).

### 8. Secrets: dedicated ExternalSecret vs. shared ai vars

- Dedicated (chosen): `hermes-secrets` from "hermes - ${CLUSTER_NAME}" + "memini - ${CLUSTER_NAME}", mirroring `openclaw-secrets`; a missing item fails only hermes's sync.
- Folding hermes keys into the shared `ai` vars ExternalSecret: would couple every ai app's vars sync to hermes credentials and mix app secrets into the shared vars secret.
- Chosen: dedicated.

## Links

Repository references:

- Master kustomization: `kube/clusters/biohazard/flux/kustomization.yaml`
- ai namespace and PSA: `kube/deploy/apps/ai/ns.yaml`; shared vars: `kube/deploy/apps/ai/vars.yaml`
- Mirrored app pattern: `kube/deploy/apps/ai/deeptutor/` (`ks.yaml`, `app/chart.yaml`, `app/hr.yaml`, `app/kustomization.yaml`, `README.md`)
- Misc PVC pattern: `kube/deploy/apps/openclaw/app/pvc.yaml`; subPath mounts in `kube/deploy/apps/openclaw/app/hr.yaml`
- Migration scaffolding: `kube/deploy/apps/openclaw/app/pvc-migrate.yaml` (VolumeSnapshot + ReferenceGrant)
- VolSync PVC template: `kube/deploy/core/storage/volsync/template/`
- Runtime classes: `kube/deploy/core/runtime/gvisor/app/runtimeclass.yaml`, `kube/clusters/biohazard/config/kata.yaml`
- Label-based netpols: `kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`, `kube/deploy/apps/llmkube/app/netpol.yaml`, `kube/deploy/apps/toolhive/mcp/netpol.yaml`, `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml`, `kube/deploy/core/_networking/cilium/netpols/cluster-default-kube-dns.yaml`
- Secret patterns: `kube/deploy/apps/openclaw/app/es.yaml`; memini `biohazard-hermes` key: `kube/deploy/apps/memini/app/es.yaml`
- Conventions: `AGENTS.md`, `.agents/app-deployment.md`, `.agents/storage.md`, `.agents/networking.md`, `.agents/security.md`

External:

- Hermes Agent image: docker.io/nousresearch/hermes-agent tag `v1.0.8`, manifest-list digest `sha256:9e2becbb852d515be0261ae813bffbfc5bd0389446e90e7518f93b4d58be90a0` (verified against Docker Hub on 2026-12-23: v1.0.8, pushed 2026-12-20, is the latest stable release tag; canary and main tags are pre-release channels and are excluded; multi-arch linux/amd64 + linux/arm64; Renovate maintains the pin thereafter).

Related ADRs:

- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — gvisor isolation posture; this record applies it to hermes without changing runtime management.
- [ADR-0002: Integrate Six Hosted Web-Search MCP Providers as Remote MCPServerEntries](0002-integrate-hosted-web-search-mcp-providers.md) — establishes the `docs/adr/` convention and the ExternalSecret / default-deny patterns reused here.
- [ADR-0003: Use Keyless Access for the Six Web-Search MCP Providers](0003-use-keyless-access-for-web-search-mcp-providers.md) — no conflict; web-search MCP authentication is unrelated to this deployment.

## Follow-Ups

- Implementation tracking lives outside this ADR: the app tree `kube/deploy/apps/ai/hermes/`, the master-kustomization entry, `hermes-secrets`, and the `APP_DNS_HERMES` var.
- Owner prerequisites before merge: 1Password item "hermes - ${CLUSTER_NAME}"; the `agent-misc` data copy plus `chown -R 10000:10000`; the internal DNS record for `APP_DNS_HERMES`.
- Runtime-verification items (see Consequences): s6-overlay under gvisor as UID 10000; Chromium/Playwright under gvisor (kata fallback); the snapshot→PVC migration mechanism; the `:8642` health endpoint for probes.
- If the s6/gvisor verification fails, the runtime class must change to kata, or the UID constraint changes, revisit via a new follow-up ADR — this record is immutable once Accepted.
