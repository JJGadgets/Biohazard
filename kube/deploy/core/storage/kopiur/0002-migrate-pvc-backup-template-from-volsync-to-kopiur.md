# ADR-0002: Migrate PVC backup template from VolSync to Kopiur (canary trial first)

## Status

Accepted

## Date

2026-12-11

## Context

The biohazard cluster backs up application PVCs with VolSync. The template at `kube/deploy/core/storage/volsync/template/` is a Flux postBuild-substituted template. It creates a VolSync `ReplicationSource` and `ReplicationDestination` pair that backs up with restic to Cloudflare R2. It bootstraps each PVC from a `ReplicationDestination` through `dataSourceRef`. The VolSync operator 0.15.0 runs as a HelmRelease. About 39 active PVC Kustomizations consume the template with the label `pvc.home.arpa/volsync: "true"`.

Issue #9032 ("Try out Kopiur") asks us to try [Kopiur](https://github.com/home-operations/kopiur). Kopiur is a Kopia-native backup operator written in Rust. It is alpha software. Its API group is `kopiur.home-operations.com/v1alpha1`. It has 9 CRDs: Repository, ClusterRepository, SnapshotPolicy, Snapshot, SnapshotSchedule, Restore, Maintenance, RepositoryReplication, and SnapshotReplication. The latest release is 0.11.4. The OCI chart `oci://ghcr.io/home-operations/charts/kopiur` pins all images by digest. The chart requires Kubernetes 1.32 or newer. The cluster runs v1.35.4, so the floor is satisfied.

Kopia offers benefits that restic does not: one tool for backup, restore, and browse; grandfather-father-son (GFS) retention; and a `kubectl` plugin for day-2 operations.

Constraints:

- restic and kopia repository formats are not compatible. An existing restic repository cannot be converted to a kopia repository in place. Upstream `cli/migrate-volsync` states this; a kopia repository starts empty and seeds from the first backup. A new `KOPIA_PASSWORD` is required.
- Existing Bound PVCs hold user data and must stay untouched.
- Applications that do not migrate must keep their restic backups running.
- This PR is a trial. It is not a full migration. VolSync stays in place during the trial.

## Scope

This ADR decides to adopt Kopiur as a trial backup operator and to migrate PVC consumers canary-first. It does not decide when the full migration happens, when VolSync retires, or when new-app documentation changes.

## Decision drivers

- Low risk and reversibility while trialing alpha software.
- Data safety: existing PVCs and backups stay unaffected during the trial.
- Least privilege and a small attack surface (repo security rules).
- Reuse of existing shared infrastructure (egress netpol, Rook VolumeSnapshotClasses) instead of new shared-infrastructure changes (repo rule 13).
- Validate the trial before migrating the remaining consumers.

## Considered options

- **a. Keep VolSync only (status quo).** No new code, but no trial of Kopiur either.
- **b. Big-bang migration of all ~39 consumers at once.** One PR, one cutover.
- **c. ClusterRepository with credentialProjection.** One shared repository object for all PVCs.
- **d. In-place restic to kopia data migration.** Convert existing repositories without data loss.
- **e. Migrate `.taskfiles/volsync` to a kopiur taskfile in this PR.** Bundle tooling changes with the trial.

## Decision

We will adopt Kopiur as a trial backup operator for PVCs, and we will migrate consumers canary-first.

Specifics:

- Add the Kopiur operator as a HelmRelease with `installScope: cluster` and self-managed webhook certs. Add a new template at `kube/deploy/core/storage/kopiur/template/`. Keep the VolSync operator and the volsync template in place during the trial.
- Deploy the operator through a Kustomization under the repo's app-namespace convention: name `kopiur-app` (renamed from `1-core-storage-kopiur-app`), `metadata.namespace: kopiur` (renamed from `flux-system`), label `app.kubernetes.io/name: kopiur`, `spec.targetNamespace`, `spec.commonMetadata.labels`, and `spec.components` that include the shared alerts template (`../../../flux-system/alerts/template/`). It `dependsOn` the `crds` Kustomization in `flux-system`. This Kustomization opts out of the global substitution patch with the label `substitution.flux.home.arpa/disabled: "true"` (the patch injects `substituteFrom biohazard-vars` with `optional: false`, Flux resolves it only in the Kustomization's own namespace, and the `kopiur` namespace has no `biohazard-vars` Secret; this opt-out is an established repo pattern), and sets `CLUSTER_NAME: biohazard` inline in `postBuild.substitute` for the alerts component.
- Flip only 2-3 low-criticality PVC Kustomizations to the Kopiur template in this PR. Candidates: atuin (block/RWO), silverbullet (file/RWX), and goatcounter. Migrate the remaining ~36 consumers in follow-up PRs once the trial validates. Each consumer flips back by reverting one `ks.yaml`.
- Bootstrap the PVC with a Kopiur `Restore` as a passive volume populator (`target.populator`, `onMissingSnapshot: Continue`), claimed by the PVC `dataSourceRef`. This is the same AnyVolumeDataSource handshake that VolSync used.
- Supply secrets per PVC with an ExternalSecret from the 1Password store "1p" (well-known keys `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `KOPIA_PASSWORD`). Add the new `KOPIA_PASSWORD` field to the 1P item out-of-band. Do not reuse the restic password across both systems. The template also reads `SECRET_VOLSYNC_R2_BUCKET` and `SECRET_VOLSYNC_R2_HOST` as Flux postBuild variables; see Consequences for the prerequisite.
- Use a namespaced `Repository` per PVC instead of `ClusterRepository` + `credentialProjection`.
- Route egress with shared label-based CCNPs. Movers opt into `egress.home.arpa/r2: allow` (via `Repository.spec.moverDefaults.podLabels`), reusing the existing CCNP `labelled-allow-egress-cloudflare-r2`. Controller, webhook, and mover pods opt into `egress.home.arpa/apiserver: allow` for the apiserver on port 6443. Webhook admission uses `ingress.home.arpa/apiserver: allow` (unchanged), and scraping uses `prom.home.arpa/kps: allow` (unchanged). No new shared netpol.
- Replace the old namespace-wide CNP (empty `endpointSelector`) with label-based policies. The single file `kopiur/app/netpol.yaml` holds one label-based policy `kopiur-probes` that allows kubelet (host entity) probes to pods labeled `app.kubernetes.io/name: kopiur` on ports 8081 (controller) and 8443 (webhook). Source-verified non-flows: no controller<->mover pod traffic (Jobs run via the apiserver), no direct controller->R2 traffic (in-process kopia is filesystem-backend only; S3 operations run as mover Jobs), and no webhook->controller traffic.
- Use `copyMethod: Snapshot` with the existing Rook VolumeSnapshotClasses (`cephBlockPoolsVolumeSnapshotClass`, `cephFileSystemVolumeSnapshotClass`). A CephFS shallow-staging StorageClass is a deferred follow-up.
- Gate each canary `-pvc` Kustomization on its pre-update backup with a kind-level `healthCheckExprs` entry (apiVersion `kopiur.home-operations.com/v1alpha1`, kind `Snapshot`, `current: status.phase == 'Succeeded' || status.phase == 'Unchanged'`, `failed: status.phase == 'Failed'`). `healthCheckExprs` matches by GroupKind, so no static Snapshot name is needed: each `-pvc` inventory holds exactly one Snapshot, the version-keyed pre-update one. The cluster's global `wait: true` patch makes the expression the actual gate, so `<app>-app` (which `dependsOn` `<app>-pvc`) never applies until the backup succeeds. Remove the Repository `healthChecks` entry.
- Size mover pods with `requests.cpu: 500m` and `limits.cpu: '4'` (4 cores); the memory limit is unchanged (`${LMEM:=2Gi}`). Use an ephemeral mover cache (`mode: Ephemeral`, capacity `${CACHESIZE:=2Gi}`, `storageClassName: ${CACHE:=block}`): each run gets a fresh generic ephemeral volume that Kubernetes auto-garbage-collects.
- Map restic `retain.daily`/`retain.weekly` to kopia `keepDaily`/`keepWeekly`. Drop `retain.within` and `pruneIntervalDays` (no kopia equivalent; maintenance is default-managed).

## Rationale

- The canary-first approach limits the blast radius of alpha software and keeps each flip reversible. A big-bang migration would run ~39 first-run backups at once and would be hard to reverse.
- A namespaced `Repository` per PVC keeps each secret scoped to one PVC. `ClusterRepository` + `credentialProjection` needs a cluster-wide secrets read/write grant, which is a larger attack surface.
- Restic data cannot be migrated in place, so kopia repositories seed from the first backup. Existing data and backups stay safe: the populator is passive at provision time, and Bound PVCs stay untouched.
- Label-based egress reuses the existing policy, so the trial adds no new shared netpol.

## Consequences

Positive:

- One tool (kopia) covers backup, restore, and browse. GFS retention becomes available. The `kubectl-kopiur` plugin supports day-2 operations.
- The trial validates the operator before mass migration. Each consumer flip is reversible with one file.
- Secrets stay least-privilege, and no new shared infrastructure is introduced.

Negative:

- The alpha `v1alpha1` CRD surface can change. Mitigations: the pinned chart, Renovate bumps, and the global `crds` CreateReplace patch.
- The webhook runs a single replica with `failurePolicy: Fail`. A webhook outage can block reconciliation. Hardening is a follow-up.
- Retention loses the `retain.within` and `pruneIntervalDays` semantics.
- Each migrated PVC adds a `KOPIA_PASSWORD` secret.
- Known trade-off: the Snapshot name encodes only the last 11 hex chars of the image digest, so two consecutive updates that share that tail would collide. The probability is negligible.

Neutral or operational:

- Before merge, `SECRET_VOLSYNC_R2_BUCKET` and `SECRET_VOLSYNC_R2_HOST` must exist in biohazard-vars or biohazard-secrets, which the 1P items backing them feed. The VolSync template only proves the two fields exist in the 1P item "VolSync - biohazard". That item is the ESO Go-template source, not a Flux postBuild source. If a key is missing, the canary PVC Kustomizations fail postBuild substitution and show Ready=False. The failure is loud. It has no app or PVC impact. The trial stalls until the keys are added out-of-band.
- After full migration, orphaned restic repositories and ExternalSecret-created Secrets need cleanup (follow-up).
- Each canary `-pvc` Kustomization is gated on its pre-update Snapshot by a kind-level `healthCheckExprs` entry plus the cluster's global `wait: true` patch: `<app>-app` waits until `status.phase` is `Succeeded` or `Unchanged`. The chart PrometheusRule and `kubectl kopiur doctor` remain supplementary observability, not the gate.
- The `pvc.home.arpa/volsync` label stays for Flux global-patch wiring until VolSync retires. The name is a known inaccuracy.
- The CephFS shallow-staging StorageClass is deferred (shared-infrastructure change, repo rule 13).
- The `.taskfiles/volsync` taskfile migration is deferred (kubectl-kopiur is not yet in krew/mise).
- Docs update only for the trial. `.agents/new-app.md` stays on VolSync until migration completes. VolSync remains the documented default for new apps.

## Alternatives considered

- **a. Keep VolSync only (status quo).** This keeps a working, documented backup path, but it ignores the request in issue #9032 and forgoes the kopia benefits (single-tool backup/restore/browse, GFS retention, kubectl plugin). Rejected. VolSync stays in place during the trial, so this path remains the fallback.
- **b. Big-bang migration of all ~39 consumers at once.** This finishes migration in one step, but it concentrates the risk of an alpha operator across the whole estate, triggers a burst of first-run backups, and is not practically reversible. Rejected.
- **c. ClusterRepository with credentialProjection.** This shares one repository object across PVCs, but the projection feature needs a cluster-wide secrets read/write grant. That is a larger attack surface than per-PVC namespaced Repositories. Rejected.
- **d. In-place restic to kopia data migration.** Not possible. The repository formats are incompatible, and a kopia repository starts empty. Rejected as infeasible.
- **e. Migrate `.taskfiles/volsync` to a kopiur taskfile in this PR.** This bundles tooling changes with the trial, but the kubectl-kopiur plugin is not yet available in krew/mise. Deferred.

## References

- Issue #9032 "Try out Kopiur" (empty body; scope is a trial).
- [Kopiur upstream](https://github.com/home-operations/kopiur) and docs at kopiur.home-operations.com.
- Upstream `cli/migrate-volsync`: restic and kopia repository formats are incompatible.
- `.agents/storage.md`: VolSync backup baseline and StorageClass guide.
- ADR-0001 (`kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md`): establishes the co-located ADR numbering used here.
