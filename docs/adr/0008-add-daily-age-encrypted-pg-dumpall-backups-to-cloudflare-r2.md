# ADR-0008: Add Daily Age-Encrypted pg_dumpall Backups to Cloudflare R2 via rclone Crypt

## Status

Accepted

## Date

2026-12-12

## Revision

- 2026-12-12 — initial draft: standalone per-cluster CronJobs under their own app and Kustomization.
- 2026-12-12 — revised before merge per the owner's amending instruction (verbatim in Deciders): the backup is not its own app/Kustomization; it is DRY-ed into the CNPG cluster template and rendered by each individual cluster's existing `ks.yaml`. The pipeline, secret contract, and security decisions are unchanged. This record had not merged and had not been applied to the cluster, so it is revised in place rather than superseded, keeping a single source of truth.
- 2026-12-19 — renumbered 0004 → 0007 because upstream merged two ADR-0004 and two ADR-0005 records since this draft; 0007 is the next free number. Revised for the image handoff: the owner built and pushed the image as ghcr.io/jjgadgets/pg-dump-s3 (tag rolling, stable channel) from jjgadgets/containers apps/pg-dump-s3/ with an entrypoint that owns the pg_dumpall → age → rclone pipeline; the CronJob delegates to it (DUMPALL=true, PG_APP_NAME env, uid/gid 1000); the manifest pins the digest (sha256:2654210f7066720da9861792402e573e282cf08fef053af4e2b8f724d3b9ffc6); the in-repo Dockerfile is removed (build source of truth is the containers repo). Pipeline flags, secret contract, and security decisions are unchanged.
- 2026-12-20 — renumbered 0007 → 0008 because upstream merged ADR-0007 (Qwen3-ASR) while this draft was open. Revised per the owner's instruction: `enableSuperuserAccess: true` is set directly in the cluster template (`template/cnpg.yaml`) instead of per-cluster strategic-merge patches in the three owning `ks.yaml` files; the per-cluster patches are removed. The pipeline, secret contract, and security decisions are unchanged.
- 2026-12-20 — renamed all current pg-backup name references to pg-dump-s3 per the owner's instruction, matching the image name: the Kubernetes label `app.kubernetes.io/name`, the 1Password item name (`pg-dump-s3 - <CLUSTER_NAME>`), and the R2 bucket name (`<CLUSTER_NAME>-pg-dump-s3`, renders `biohazard-pg-dump-s3`). The historical KS name `1-core-db-pg-backup` in the initial-draft note is left as-is — it documents a removed resource, not a current name.

## Deciders

Repo owner (JJGadgets / jj), with agent assistance for research, verification, and drafting. Verbatim objective:

> "create a PR to create a SIMPLE, readable and maintainable daily CronJob (without app-template) for a postgres backup job that backs up to S3. use rclone crypt backend, to Cloudflare R2. before rclone sends anything, the pg-dumpall should include age encryption using the cluster's age key (fetched from 1Password) with PQC enforced. rely on S3 level object lifecycle to automatically expire backups on the S3 provider's side (so R2 in this instance), the CronJob itself doesn't need to handle expiration and purging."

Amending instruction (2026-12-12, before merge), verbatim:

> "don't make the backup its own app and ks. instead, DRY it and put it inside the CNPG cluster template such that it's owned by the individual CNPG cluster's ks.yaml."

Amending instruction (2026-12-20, before merge), verbatim:

> "set the CNPG cluster template itself to enable superuser access rather than patching it for every CNPG cluster instance."

## Context

The biohazard monorepo is reconciled by Flux. Postgres runs on CloudNativePG (CNPG): chart `0.29.0` → operator 1.30.0 (`kube/deploy/core/db/pg/app/hr.yaml`, cosign-verified OCI source; `.agents/cnpg.md`). Three clusters render from `kube/deploy/core/db/pg/clusters/template/`:

- `pg-default` and `pg-home` — shared clusters in namespace `pg`, owned by the Kustomizations `kube/deploy/core/db/pg/clusters/default/ks.yaml` and `kube/deploy/core/db/pg/clusters/home/ks.yaml`.
- `pg-authentik` — dedicated cluster in namespace `authentik`, owned by the `authentik-db` Kustomization in `kube/deploy/apps/authentik/ks.yaml`.

Two backup layers already exist and are unchanged by this decision:

1. **Physical layer:** the CNPG barman-cloud plugin to the in-cluster Rook-Ceph RGW ObjectStore (`s3://pg-<cluster>/cnpg/`, 30d retention, daily `ScheduledBackup` at midnight, `template/cnpg.yaml`).
2. **Legacy logical layer:** the `dump-local` CronJob to a NAS share over NFS (`template/dump-local.yaml`).

The repo owner requested an **additional** logical-dump escape hatch: an independent, encrypted, off-cluster copy of each cluster, kept simple, readable, and maintainable.

Owner decisions confirmed via questions on 2026-12-12:

1. **Scope:** all three clusters, including the dedicated `pg-authentik`.
2. **Secrets:** a NEW 1Password item contract `"pg-dump-s3 - biohazard"` with fields `age_recipient`, `r2_endpoint`, `r2_access_key_id`, `r2_secret_access_key`, `rclone_crypt_password`, synced by ExternalSecret through ClusterSecretStore `1p` (`kube/deploy/core/secrets/external-secrets/stores/1password/clustersecretstore.yaml`).
3. **Image:** the custom backup image is built and pushed by the owner out-of-band; the PR commits the Dockerfile only — no CI build workflow. **Outcome (2026-12-19):** the image is now built in jjgadgets/containers apps/pg-dump-s3/ (tag rolling); the in-repo Dockerfile is removed.

Owner amendment (2026-12-12, before merge): the backup must not be its own app/Kustomization. The earlier "without app-template" wording referred to the `kube/templates/test/` app scaffold; the owner now explicitly directs that the backup be DRY-ed into the CNPG cluster template (`kube/deploy/core/db/pg/clusters/template/`) and owned by each individual cluster's existing `ks.yaml`. This record reflects that amended direction; the pipeline, secret contract, and security posture are unchanged.

Standing repo constraints shape the design: secrets live in 1Password and reach the cluster only via ExternalSecret (no plaintext in Git); all network access is default-deny with label-based opt-in (AGENTS.md "Security" and "Network Policies"; `.agents/security.md`; `.agents/networking.md`); netpols stay simple and label-based.

Two verified baselines make this decision concrete:

- **Netpol baseline** (`template/netpol.yaml`, `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml`): CiliumClusterwideNetworkPolicy `apps-to-pg-<cluster>` grants egress to a cluster's pods on 5432 to pods labelled `db.home.arpa/pg: pg-<cluster>`, and namespace-scoped CiliumNetworkPolicy `pg-<cluster>-cnpg` admits ingress to the cluster pods from pods carrying that same label. The label `db.home.arpa/pg` holds **exactly one value per pod**. Egress to Cloudflare R2 is already covered by CiliumClusterwideNetworkPolicy `labelled-allow-egress-cloudflare-r2` (label `egress.home.arpa/r2: allow` → `*.r2.cloudflarestorage.com` on 443 TCP/UDP plus kube-dns).
- **Superuser correction discovered during planning:** CNPG 1.30 `enableSuperuserAccess` defaults to **false** (verified against the operator source, `api/v1/cluster_types.go`, `+kubebuilder:default:=false`, "Disabled by default"; `.agents/cnpg.md` documented the pre-change posture: "enableSuperuserAccess stays false; no -superuser Secret is created"; this decision changes that posture and updates the doc). The operator-generated `pg-<cluster>-app` Secret is therefore NOT superuser, while `pg_dumpall` requires superuser to dump globals (roles, tablespaces, etc.) for a complete logical dump.

## Decision Drivers

- The owner's explicit spec: SIMPLE, readable, maintainable daily CronJob; age PQC encryption applied before rclone sends anything; rclone crypt backend to Cloudflare R2; expiration via S3-provider-side object lifecycle only; no purge logic in the job. The original "without app-template" wording referred to the `kube/templates/test/` app scaffold; the 2026-12-12 amendment directs DRY via the CNPG cluster template instead.
- Completeness: a superuser `pg_dumpall` (globals included), not a per-database dump.
- Defense in depth: age post-quantum envelope plus rclone crypt filename/content encryption; private age identity never enters the cluster.
- No secrets in Git; one reviewable 1Password contract.
- Zero netpol changes: reuse the existing per-cluster label opt-ins and the existing R2 egress label.
- Supply-chain simplicity: pinned base image and apk packages from pinned Alpine repositories; Renovate-managed digests.
- Reversibility: the cluster spec change must be trivially reversible; deleting the jobs must be a clean delete.

## Scope

In scope: the design of the additional logical-dump backup path — per-cluster CronJob shape, the pg_dumpall → age → rclone crypt → R2 pipeline, the 1Password/ExternalSecret contract, image composition, the enabling `enableSuperuserAccess` cluster change, and the legacy healthChecks fix those Kustomizations require.

Out of scope: the existing barman-cloud → RGW and NAS `dump-local` jobs (unchanged); CNPG-native restore tooling (untouched); R2 bucket provisioning and lifecycle-rule configuration (owner operational tasks); retention tuning; any further Crunchy PGO decommission beyond the healthChecks fix `.agents/cnpg.md` mandates when editing those files.

## Considered Options

1. Status quo: barman-cloud → RGW plus legacy NAS dump-local only (no off-cluster logical copy).
2. CNPG barman-cloud plugin targeting R2 directly.
3. One multi-cluster CronJob pod dumping all three clusters.
4. Render the job from the pg cluster template (`clusters/template/`) or the `kube/templates/test/` app-template scaffold. **(Chosen for the manifest structure — the pg cluster template half, per the 2026-12-12 owner amendment; the app-scaffold half stays excluded.)**
5. rclone plain `s3` remote to R2, without the crypt backend.
6. GitHub Actions workflow in this repo builds and pushes the image.
7. Runtime `apk add` of age/rclone into an official rclone or postgres image.
8. external-secrets `Password` generator for the rclone crypt password.
9. restic or another backup tool instead of pg_dumpall + age + rclone.
10. One hand-written CronJob per cluster: pg_dumpall → age (PQC) → rclone crypt → R2, expiration via R2 lifecycle only. **(Chosen for the pipeline; its hand-written rendering form is superseded by option 4 per the owner's amendment.)**

## Decision

We will add ONE template file, `kube/deploy/core/db/pg/clusters/template/r2-backup.yaml`, rendered per CNPG cluster by its owning Kustomization — three renders total — each producing a daily CronJob `pg-<PG_APP_NAME>-r2-backup` plus an ExternalSecret `pg-<PG_APP_NAME>-backup` in that cluster's own namespace. Each render pipes `pg_dumpall` (superuser) through age encryption and `rclone rcat` into a Cloudflare R2 bucket, with expiration handled exclusively by R2 bucket lifecycle rules. The backup is not a standalone app or Kustomization: each cluster's existing `ks.yaml` (`1-core-db-pg-clusters-default`, `1-core-db-pg-clusters-home`, `authentik-db`) renders the shared template with its `postBuild.substitute` (`PG_APP_NAME`, `PG_APP_NS`); `CLUSTER_NAME` comes from the global substituteFrom patch, as `template/s3.yaml` already proves with `rgw-<CLUSTER_NAME>`. Future clusters get backups automatically, with zero backup-specific work.

| Cluster | Namespace | R2 prefix | Owning Kustomization |
|---------|-----------|-----------|----------------------|
| pg-default | `pg` | `pg-default/` | `kube/deploy/core/db/pg/clusters/default/ks.yaml` |
| pg-home | `pg` | `pg-home/` | `kube/deploy/core/db/pg/clusters/home/ks.yaml` |
| pg-authentik | `authentik` | `pg-authentik/` | `kube/deploy/apps/authentik/ks.yaml` (`authentik-db`) |

The "Owning Kustomization" column lists each cluster's existing Kustomization; each one renders the shared `template/r2-backup.yaml` alongside the rest of the template directory. The backup has no Kustomization of its own.

Per-pod pipeline (runs inside the image entrypoint, `/bin/sh -ec`, selected by `DUMPALL=true` and parameterized by `PG_APP_NAME`):

1. `pg_dumpall` as superuser, reading the operator-generated `pg-<cluster>-superuser` Secret (username `postgres`).
2. age encryption with recipient `age1pq1…` (public key delivered via the 1Password field `age_recipient`; the private identity stays on offline storage and is never referenced by the job). Post-quantum enforcement: age v1.4.0 is post-quantum by default and `AGE_PQC_REQUIRED=YES` hard-fails on non-PQ recipients; the recipient stanza is the ML-KEM-768+X25519 hybrid `mlkem768x25519`.
3. `rclone rcat` through a crypt remote (`type = crypt`, stacked on an `s3` remote with `provider = Cloudflare`, `region = auto`, `no_check_bucket = true`) into bucket `biohazard-pg-dump-s3` under the per-cluster prefix. rclone credentials arrive via `RCLONE_CONFIG_*` environment variables — no config file.
4. Nothing else: the job never deletes. Expiration is R2 bucket lifecycle on the provider's side.

Secret flow (no secrets in Git): 1Password item `"pg-dump-s3 - biohazard"` (fields `age_recipient`, `r2_endpoint`, `r2_access_key_id`, `r2_secret_access_key`, `rclone_crypt_password`) → per-cluster ExternalSecret `pg-<PG_APP_NAME>-backup` via ClusterSecretStore `1p` → Secret in each cluster's namespace → pod env via `envFrom`/`secretKeyRef`.

Enabling changes decided together with this record (required for the job to work):

- **Enable superuser access:** the cluster template (`template/cnpg.yaml`) sets `spec.enableSuperuserAccess: true` directly, so every cluster rendered from the template gets it — no per-cluster patches. Reversible: flipping it back to false NULLs the password and the operator deletes the Secret; no app uses the `postgres` role today.
- **Fix legacy healthChecks:** the `healthChecks` in `clusters/default/ks.yaml` and `clusters/home/ks.yaml` still reference the removed PGO `PostgresCluster` kind; switch them to `postgresql.cnpg.io/v1 Cluster` as part of this change. `.agents/cnpg.md` mandates this switch when editing those files, and without it those Kustomizations stay NotReady and the new jobs' `dependsOn` would stall.
- **Add `1-core-secrets-es-1p` to `dependsOn`:** the three cluster Kustomizations gain `1-core-secrets-es-1p` in `dependsOn`, symmetric with their existing `1-core-secrets-es-k8s` dependency, so the backup ExternalSecrets wait for the 1Password-backed ExternalSecret path. The repo is already 1P-coupled via the global substituteFrom `biohazard-vars` with `optional: false`, so this adds no new coupling.

Image: `ghcr.io/jjgadgets/pg-dump-s3:rolling@sha256:2654210f7066720da9861792402e573e282cf08fef053af4e2b8f724d3b9ffc6`, built by the owner from jjgadgets/containers apps/pg-dump-s3/ — `alpine:3.25` digest-pinned base; apk versions pinned (catatonit 0.2.1-r0, postgresql18-client 18.7-r1, age 1.4.0-r0, rclone 1.76.0-r0); runs as `backup` (uid/gid 1000). The image ENTRYPOINT+CMD owns the pipeline; the CronJob sets `DUMPALL=true` and `PG_APP_NAME`. The rolling tag is rebuilt on merge to containers main, so the manifest pins the digest; Renovate docker:pinDigests bumps it. The in-repo Dockerfile (`clusters/template/Dockerfile`) is removed — the build source of truth is the containers repo.

Pod hardening: `runAsNonRoot`, `readOnlyRootFilesystem` with an emptyDir `/tmp`, drop ALL capabilities, `allowPrivilegeEscalation: false`, seccompProfile RuntimeDefault, `automountServiceAccountToken: false`, `enableServiceLinks: false`. R2 credentials use a least-privilege token (Object Read & Write scoped to the bucket).

Egress: each job pod carries `db.home.arpa/pg: pg-<cluster>` (the existing per-cluster netpol opt-in) and `egress.home.arpa/r2: allow` (the existing R2 egress label). DNS, R2 on 443, and Postgres on 5432 are the only allowed paths; the default-deny posture is preserved with zero netpol changes and zero cross-namespace secret RBAC.

DRY note: one template file is the DRY mechanism — the anchors limitation that forced hand-written triplication no longer applies, because the three renders share a single source. Per-render names embed `PG_APP_NAME` because `clusters/default/ks.yaml` and `clusters/home/ks.yaml` both render into namespace `pg` — a shared name would collide across the two Flux Kustomizations. Future clusters get backups automatically by rendering the template from their cluster `ks.yaml` — zero backup-specific work.

## Rationale

- The owner's spec is the primary driver: simple, readable daily CronJob, age PQC envelope before anything leaves, rclone crypt to R2, provider-side lifecycle. The 2026-12-12 amendment adds the manifest-structure driver: DRY it inside the CNPG cluster template, owned by each individual cluster's existing `ks.yaml`. Option 10's pipeline substance plus option 4's rendering satisfies every clause.
- Superuser `pg_dumpall` is a hard technical requirement for a complete logical dump (globals), and the verified CNPG 1.30 default (`enableSuperuserAccess: false`) means the existing app Secret cannot do the job. The template setting is one line, applies to every cluster rendered from the template, and is fully reversible.
- Per-cluster jobs are the only shape that reuses the existing label-based netpols: `db.home.arpa/pg` holds one value per pod and the ingress CNP `pg-<cluster>-cnpg` is namespace-scoped, so a single multi-cluster pod could not opt into three clusters' policies without new netpols or cross-namespace secret RBAC. Running each job in its cluster's namespace with the existing labels means zero netpol changes and the smallest possible secret blast radius.
- age before rclone satisfies "before rclone sends anything" with a hard PQC guarantee: v1.4.0 is post-quantum by default and `AGE_PQC_REQUIRED=YES` turns a non-PQ recipient into an error rather than a silent downgrade. The private identity never enters the cluster.
- rclone crypt adds a second, independent encryption layer (filenames and content) on top of the age envelope — defense in depth the owner explicitly required.
- Provider-side lifecycle keeps the job simple: no retention state, no purge logic, no delete permissions in the cluster; expiration is enforced where the objects live.
- Template rendering beats explicit triplication per the owner's amendment (2026-12-12): the backup is DRY-ed into the CNPG cluster template, giving one source of truth instead of three near-identical documents, and future clusters get backups automatically with zero backup-specific work. Readability is preserved — the template is small and stable, and the owner explicitly directed this shape.
- apk packages from the pinned Alpine repository beat runtime installs and cross-image binary copying: one pinned supply chain (`alpine:3.25` digest), no unpinned runtime network fetches, no egress to an Alpine CDN. The accepted cost is that apk's rclone 1.76.0 lags upstream 1.76.1 by days.
- The crypt password is a stable, owner-generated secret rather than a generated one: rotating it would orphan every existing backup in the bucket, so the 1Password contract holds it forever (documented operational consequence).

## Consequences

Positive:

- An off-cluster, doubly encrypted (age PQC envelope + rclone crypt), logically complete escape hatch per cluster, independent of in-cluster storage and of the RGW barman path; the existing layers remain untouched.
- Zero netpol changes and zero cross-namespace RBAC: existing labels cover DNS, R2 :443, and pg :5432 under the default-deny posture.
- No secrets in Git; one reviewable 1Password contract per the established ExternalSecret pattern.
- No expiration or purge logic in the cluster; lifecycle is enforced provider-side.
- No standalone app or Kustomization is introduced: the backup is owned by the three existing cluster Kustomizations. The standalone scaffolding from the initial draft (`kube/deploy/core/db/pg/backup/`, KS `1-core-db-pg-backup`) is removed before any merge, so nothing deployed breaks.
- Future clusters get backups automatically by rendering the template from their cluster `ks.yaml` — zero backup-specific work.
- Reversible: flip `enableSuperuserAccess` back to false (password NULL, Secret deleted) and delete the rendered CronJobs and Secrets (a clean delete).

Negative:

- One template file rendered three times instead of one document; mitigated by per-cluster substitutions only (`PG_APP_NAME`, `PG_APP_NS`) — a single source of truth. New clusters get backups automatically.
- A superuser password for the `postgres` role now exists in cluster Secrets (reversible; no app uses the role today).
- **Documented prerequisite (accepted risk):** first runs fail loudly until the owner completes the to-dos — create the R2 bucket with its lifecycle rule, create the 1Password item. Failures are self-healing and recoverable; nothing is lost.
- apk's rclone 1.76.0 lags upstream 1.76.1 by days — accepted for supply-chain simplicity.

Neutral or operational:

- Three per-cluster ExternalSecrets (`pg-default-backup`, `pg-home-backup`, `pg-authentik-backup`) instead of two shared-name ones — a consequence of two Kustomizations rendering into namespace `pg`; each Secret still lives only in its cluster's namespace.
- The rclone crypt password must stay stable forever; rotation orphans existing backups.
- Restore path: `rclone cat crypt:<cluster>/<obj> | age --decrypt --identity <offline identity> | psql` (superuser from `pg-<cluster>-superuser`). Because the dump replays with `--clean --if-exists` semantics, restores replay DROPs — prefer fresh clusters or a maintenance window. CNPG-native restore tooling is untouched.
- Renovate's docker:pinDigests tracks `ghcr.io/jjgadgets/pg-dump-s3:rolling`; the manifest carries the pin now.

## Pros and Cons of the Options

### 1. Status quo (RGW barman + NAS dump-local only)

- Pros: nothing to build; already in place.
- Cons: no off-cluster logical copy; the NAS dump is unencrypted and legacy; does not satisfy the owner's explicit request.
- Rejected because the requirement is the additional escape hatch itself.

### 2. CNPG barman-cloud directly to R2

- Pros: operator-native, no custom image; incremental and WAL-aware.
- Cons: loses the owner-required age PQC envelope and the `pg_dumpall` logical dump; would replace rather than supplement the RGW physical layer.
- Rejected: the RGW barman backups remain as the physical layer; this record adds a logical escape hatch.

### 3. One multi-cluster CronJob pod

- Pros: one document instead of three.
- Cons: `db.home.arpa/pg` holds one value per pod and the ingress CNP is namespace-scoped, so a single pod cannot opt into three clusters' netpols; would also need cross-namespace secret RBAC, widening the blast radius.
- Rejected on netpol-label and RBAC grounds.

### 4. Render via the pg cluster template or app-template scaffold

- Pros: DRY across clusters; one source of truth; future clusters get the backup automatically by rendering the template.
- Cons: the app-scaffold half (`kube/templates/test/`) stays excluded — the earlier "without app-template" wording referred to it; names must embed `PG_APP_NAME` because two Kustomizations render into namespace `pg`.
- Chosen for the manifest structure per the 2026-12-12 owner amendment (the pg cluster template half only).

### 5. rclone plain s3 remote (no crypt backend)

- Pros: simpler config, one less secret.
- Cons: object content and filenames visible to the R2 provider in plaintext; the owner explicitly required the crypt backend.
- Rejected: fails the owner spec and removes a defense-in-depth layer.

### 6. GitHub Actions image build workflow

- Pros: reproducible in-repo builds.
- Cons: the owner chose to build and push the image manually, out-of-band; a workflow would add CI surface the owner did not ask for.
- Rejected by owner decision.

### 7. Runtime apk install into official images

- Pros: no Dockerfile to maintain.
- Cons: unpinned runtime supply chain (versions drift between runs) and netpol egress to an Alpine CDN that no existing label allows.
- Rejected on supply-chain and netpol grounds.

### 8. external-secrets Password generator for the crypt password

- Pros: no manual secret creation.
- Cons: the generator regenerates on sync, which would orphan every existing backup in the bucket.
- Rejected: the crypt password must be stable forever.

### 9. restic or another backup tool

- Pros: dedup, snapshots, mature tooling.
- Cons: outside the owner's spec; adds a database-aware backup model the owner did not request.
- Rejected: the owner specified pg_dumpall + age + rclone crypt.

### 10. Per-cluster hand-written CronJob

- Pros: satisfies every clause of the owner pipeline spec; reuses all existing netpol labels; complete superuser logical dumps; double encryption with enforced PQC; provider-side expiration keeps the job trivial; fully reversible.
- Cons: three near-identical hand-written documents to maintain; owner to-dos gate the first successful run.
- Chosen for the pipeline (its substance stands); its hand-written rendering form is superseded by option 4 per the owner's 2026-12-12 amendment.

## Links

Owner direction (verified this session, 2026-12-12):

- Verbatim objective quoted in Deciders; scope, secret contract, and image-build decisions confirmed via owner questions.
- Verbatim amending instruction quoted in Deciders (2026-12-12, before merge): no standalone app/KS; DRY into the CNPG cluster template, owned by each individual cluster's ks.yaml.

Repository references (all inspected 2026-12-12):

- CNPG chart/operator pins: `kube/deploy/core/db/pg/app/hr.yaml` (chart 0.29.0)
- Cluster, ObjectStore, ScheduledBackup templates: `kube/deploy/core/db/pg/clusters/template/cnpg.yaml`
- Legacy NAS dump CronJob: `kube/deploy/core/db/pg/clusters/template/dump-local.yaml`
- Per-cluster netpol opt-ins: `kube/deploy/core/db/pg/clusters/template/netpol.yaml` (`apps-to-pg-<cluster>`, `pg-<cluster>-cnpg`)
- R2 egress label policy: `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml` (`labelled-allow-egress-cloudflare-r2`)
- Cluster template setting the superuser flag: `kube/deploy/core/db/pg/clusters/template/cnpg.yaml`
- ClusterSecretStore `1p`: `kube/deploy/core/secrets/external-secrets/stores/1password/clustersecretstore.yaml`
- CNPG guide and legacy-migration mandate: `.agents/cnpg.md`
- Posture: `AGENTS.md`, `.agents/security.md`, `.agents/networking.md`

External references:

- CNPG source, `enableSuperuserAccess` default (`api/v1/cluster_types.go`, verified against operator 1.30.0 source this session): https://github.com/cloudnative-pg/cloudnative-pg
- age (v1.4.0, post-quantum by default; `AGE_PQC_REQUIRED`): https://github.com/FiloSottile/age
- rclone crypt backend: https://rclone.org/crypt/
- Cloudflare R2: https://developers.cloudflare.com/r2/
- pg-dump-s3 image source: https://github.com/JJGadgets/containers/tree/main/apps/pg-dump-s3

Related ADRs:

- None — no prior ADR governs database backup architecture. This record follows the ADR conventions established in [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) (`docs/adr/`, `NNNN-<slug>.md`, global numbering).

## Follow-Ups

- Implementation tracking lives outside this ADR: the template file `kube/deploy/core/db/pg/clusters/template/r2-backup.yaml` (CronJob + ExternalSecret renders), the `.agents/cnpg.md` doc updates, and the `dependsOn` additions to the three cluster `ks.yaml` files; plus the remaining owner to-dos (R2 bucket + lifecycle rule, 1Password item). The image source is jjgadgets/containers apps/pg-dump-s3/.
- If the pipeline shape later changes — different toolchain, job-side retention, or crypt-password rotation — write a new ADR amending or superseding this record; do not edit this one.
