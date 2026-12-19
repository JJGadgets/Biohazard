# CloudNativePG (CNPG) — Giving Apps a PostgreSQL Database

Instructions for wiring an app to PostgreSQL via the cluster's **CloudNativePG** (CNPG) operator. Two modes:

1. **Shared cluster** — the app gets a database + login role inside an existing multi-app CNPG `Cluster` (`pg-default` or `pg-home`). **Default for most user-facing apps.**
2. **Dedicated cluster** — a CNPG `Cluster` that exists only for that app. **Preferred for AI/LLM/agent-related apps and for core components/core services.**

The repo migrated from Crunchy PGO to CNPG in May 2026 (PGO is archived). Only follow the CNPG patterns below — see [Legacy remnants](#legacy-remnants-do-not-extend) for what must not be copied.

## Decision: shared vs dedicated

When the user has not specified:

| App type | Cluster mode |
|----------|--------------|
| Most user-facing apps (feeds, bookmarks, resumes, readers, utilities) | **Shared cluster** |
| Apps whose data is sensitive/personal home data (finance, documents, photos, social, notes, bookmarks-of-record) | **Shared cluster `pg-home`** |
| Apps related to AI, LLMs, or agents | **Dedicated cluster** |
| Core components / core services (identity, monitoring backends, policy engines, …) | **Dedicated cluster** |

Dedicated clusters isolate blast radius: credential scope, resource exhaustion (a runaway workload cannot starve other apps), and upgrade/backup/restore lifecycles all stay contained to one app. That is why core services and AI/agent apps — whose data churn, embedding vectors and size growth are unpredictable — get their own cluster.

Choosing between the two shared clusters:

- **`pg-home`** — "sensitive-enough" home data that should not be accessible from other apps (per the `1-core-db-pg-clusters-home` description). Current consumers: immich, firefly, paperless-ngx, gotosocial, linkding, joplin, vikunja, kanboard, reactive-resume, davis, miniflux, piped, … (see the `users:` history in `kube/deploy/core/db/pg/clusters/home/ks.yaml`).
- **`pg-default`** — general app data that is not sensitive. **No active consumers right now**: the apps historically listed in its `users:` patch (atuin, zipline, kyverno, grafana, blocky, soft-serve, readeck, godiscordmodtools, yagpdb, redbot) are archived or no longer use Postgres (SQLite etc.); the patch itself is inert (see [Legacy remnants](#legacy-remnants-do-not-extend)). New general apps land here; the cluster is the standby shared cluster.

`pg-home` runs with `pg_stat_statements` + VectorChord (`vchord`) preloaded (see its ks patch) — use it (or a dedicated cluster) when an app needs pgvector-style extensions.

Existing dedicated example: **`pg-authentik`** (Authentik — core identity service) — app-owned Kustomization, cluster in the `authentik` namespace.

## What is deployed (file map)

| Path | Contents |
|------|----------|
| `kube/deploy/core/db/pg/ns.yaml` | Namespaces: `cnpg` (operator), `crunchy-pgo` (legacy, inert), `pg` (shared clusters) |
| `kube/deploy/core/db/pg/app/hr.yaml` | CNPG operator + `plugin-barman-cloud` plugin: OCIRepository + HelmRelease, chart tags pinned, cosign-verified |
| `kube/deploy/core/db/pg/app/` | Operator netpols, ES PushSecret RBAC (`rbac-pushsecret.yaml`), legacy NFS StorageClasses, legacy Crunchy alerts |
| `kube/deploy/core/db/pg/clusters/template/` | Cluster template: `Cluster`, `ObjectStore`, `ScheduledBackup`, per-update `Backup`s, netpols, S3 creds, NAS dump CronJob, R2 backup CronJob + ExternalSecret (`r2-backup.yaml`) |
| `kube/deploy/core/db/pg/clusters/template/pguser/` | Per-app database onboarding: password generator, `Database`, `DatabaseRole`, SecretStore + PushSecrets into the app namespace |
| `kube/deploy/core/db/pg/clusters/default/` | `pg-default` shared cluster: ks.yaml renders the template with substitutions + patches |
| `kube/deploy/core/db/pg/clusters/home/` | `pg-home` shared cluster: same pattern |
| `.taskfiles/pg/Taskfile.dist.yaml` | Ops tasks: `cnpg-rw`, `adminer`, `cnpg-restore` (+ legacy Crunchy tasks — use the CNPG ones; the Crunchy sunset is a separate task) |
| `kube/clusters/biohazard/flux/kustomization.yaml` | Master list — core-owned cluster dirs (`clusters/default/`, `clusters/home/`) and every app dir are registered here |

Runtime facts (all from the template unless noted):

- **Operator**: `cloudnative-pg` chart (pinned `0.29.0`) + `plugin-barman-cloud` (pinned `0.7.0`), OCI images from `oci://ghcr.io/cloudnative-pg/charts`, cosign-verified (GitHub OIDC). Chart values: `crds.create: true`, `monitoring.podMonitorEnabled: true`, `monitoring.grafanaDashboard.create: true`. Renovate tracks the tags.
- **Postgres image**: pinned with digest in `template/cnpg.yaml` — `ghcr.io/cloudnative-pg/postgresql:18.4-standard-trixie@sha256:802cb43a…`. Renovate tracks it.
- **Upgrades**: `primaryUpdateStrategy: unsupervised` + `primaryUpdateMethod: switchover` — image updates roll via primary switchover, no manual intervention.
- **Storage**: data and WAL on `local-xfs` (democratic-csi XFS; override with `PG_SC`). Defaults: 10Gi data (`PG_CONFIG_SIZE`), 20Gi WAL (`PG_CONFIG_SIZE_WAL`), requests 50m/512Mi, limits 2/2Gi (`PG_CPU_*`/`PG_MEM_*`).
- **Scheduling**: required pod anti-affinity + nodeAffinity pinning instances to control-plane nodes.
- **Backups**: barman-cloud plugin → Rook-Ceph RGW ObjectStore (`s3://pg-<cluster>/cnpg/`, 30d retention, WAL lz4 / data bzip2). Daily `ScheduledBackup` at midnight (`target: prefer-standby`). Per-image-update `Backup` pair (barman + volumeSnapshot) keyed to `PG_APP_CURRENT_VERSION`. Nightly `pg_dump` CronJob to NAS. Daily `pg_dumpall` → age (PQC) → rclone crypt CronJob to Cloudflare R2 (`r2-backup.yaml`), rendered per cluster by its owning Kustomization. See [Backups and restore](#backups-and-restore).
- **Flux wiring**: `1-core-db-pg-app` (operator; `wait: false`, `prune: false`) → `1-core-db-pg-clusters-default` / `1-core-db-pg-clusters-home` (each `dependsOn` the operator, `1-core-storage-democratic-csi-local-hostpath`, `1-core-secrets-es-k8s`, `1-core-secrets-es-1p`).

## Consuming a shared cluster

### Step 1 — add a `<app>-db` Kustomization

Add this to the app's `kube/deploy/apps/<app>/ks.yaml` (real example: miniflux):

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: miniflux-db
  namespace: flux-system
  labels: &l
    prune.flux.home.arpa/enabled: "true" # prune db resources when the app is removed
    db.home.arpa/pg: "pg-home" # informational: which shared cluster this app uses
    app.kubernetes.io/name: "miniflux"
spec:
  commonMetadata:
    labels: *l
  path: ./kube/deploy/core/db/pg/clusters/template/pguser
  targetNamespace: "pg"
  dependsOn:
    - name: 1-core-db-pg-clusters-home # the shared cluster (…-default for pg-default)
    - name: 1-core-secrets-es-k8s # external-secrets (Password generator + PushSecret)
  postBuild:
    substitute:
      PG_NAME: "home" # cluster suffix: renders cluster pg-home
      PG_DB_USER: &app "miniflux" # role name AND database name (both)
      PG_APP_NS: *app # namespace the credentials are pushed into
```

Then make the app's main Kustomization `dependsOn` `<app>-db` so the database exists before the app starts.

The pguser template derives every name from `PG_NAME` + `PG_DB_USER` and creates (all in `pg` unless noted):

| Resource | Name | Purpose |
|----------|------|---------|
| `generators.external-secrets.io/v1alpha1 Password` | `pg-<cluster>-pguser-<user>-cnpg` | Generated password: 90 chars, no symbols (some ORMs choke on symbols), repeatable chars allowed |
| `ExternalSecret` | same | Materializes the basic-auth Secret (`username`/`password`) in `pg`; label `cnpg.io/reload: "true"` |
| `postgresql.cnpg.io/v1 Database` | `<user>` | Database owned by `<user>`; `ensure: present`, `databaseReclaimPolicy: retain` |
| `postgresql.cnpg.io/v1 DatabaseRole` | `<user>` | Login role, `superuser: false`, `createdb: false`, `createrole: false`; password from the secret above; `clientCertificate: enabled` → cluster CA Secret `pg-<cluster>-ca` |
| `SecretStore` | `pg-<cluster>-<app-ns>-<user>` | Kubernetes-provider store scoped to the app namespace (SA `external-secrets-kubernetes-provider-pg-pushsecret`, RBAC in `app/rbac-pushsecret.yaml`) |
| `PushSecret` | same | Pushes `username`/`password` (from `pg-<cluster>-pguser-<user>-cnpg`) into the app namespace under the same name |
| `PushSecret` | `pg-<cluster>-ca-<user>` | Pushes the cluster CA (`pg-<cluster>-ca`, key `ca.crt`) into the app namespace |

Conventions enforced by the template: **database name == role name == app name**; the role owns only its own database; no superuser. Never hand-create roles/databases/secrets for a shared cluster — everything goes through the pguser template so credentials, pushes and reclaims stay declarative.

### Step 2 — optional: extensions

Patch the rendered `Database` CR when the app needs extensions (real example: immich, for pgvector + VectorChord embeddings):

```yaml
  patches:
    - target:
        group: postgresql.cnpg.io
        kind: Database
      patch: |-
        apiVersion: postgresql.cnpg.io/v1
        kind: Database
        metadata:
          name: not-used
        spec:
          extensions:
            - name: vector
              ensure: present
            - name: vchord
              ensure: present
            - name: earthdistance
              ensure: present
            - name: cube
              ensure: present
```

The extension must exist in the cluster image or be loaded via `postgresql.shared_preload_libraries`/`extensions` on the `Cluster` (pg-home preloads `vchord.so` + `pg_stat_statements` and pins the vchord image in its ks patch — copy that pattern for other extension-needing clusters).

### Step 3 — wire the app (HelmRelease values)

- **Pod label (required — network policy opt-in)**: `db.home.arpa/pg: pg-<cluster>`. Without it the app cannot reach the database (default-deny).
- **Host**: `pg-<cluster>-rw.pg.svc.cluster.local` (primary, read-write). Read services: `-r` (all ready instances, including the primary), `-ro` (ready standby replicas, excluding the primary). Prefer `-rw` unless the app explicitly handles read scaling.
- **Credentials**: `secretKeyRef` on `pg-<cluster>-pguser-<user>-cnpg`, keys `username` / `password`.
- **TLS (recommended)**: mount Secret `pg-<cluster>-ca` as a volume (`defaultMode: 0400`, `subPath: ca.crt` → `/secrets/pg/ca.crt`) and connect with `sslmode=verify-ca&sslrootcert=/secrets/pg/ca.crt`. immich is the reference implementation.
- **Migrations**: add a generous `startup` probe for apps that run database migrations on first boot (see the scaffold in `kube/templates/test/app/hr.yaml`).

immich's DB_URL, built from the pieces above:

```yaml
DB_URL: "postgresql://$(AAA_DATABASE_USERNAME):$(AAA_DATABASE_PASSWORD)@$(AAA_DATABASE_HOST):5432/$(AAA_DATABASE_USERNAME)?sslmode=verify-ca&sslrootcert=/secrets/pg/ca.crt"
AAA_DATABASE_HOST: "pg-home-rw.pg.svc.cluster.local"
AAA_DATABASE_USERNAME:
  valueFrom:
    secretKeyRef:
      name: pg-home-pguser-immich-cnpg
      key: "username"
```

### Step 4 — validate

Render and diff per [ci.md](ci.md) (`kustomize build` / `flux-local`): substitutions resolve (no leftover `${…}`), `dependsOn` names match real Kustomization names, and the pguser resources render into `pg` + the app namespace. Post-apply: `kubectl get database,databaserole -n pg`, Secrets present in the app namespace, app logs show a successful connection.

## Consuming a dedicated cluster

Use for AI/LLM/agent-related apps and core components/core services (see [decision table](#decision-shared-vs-dedicated)). Two ownership patterns — pick by who operates the service:

- **App-owned** (e.g. Authentik): the `<app>-db` Kustomization lives in the app's `ks.yaml` and points directly at `clusters/template`.
- **Core-owned** (for cluster-critical services): declare it like the shared clusters — `kube/deploy/core/db/pg/clusters/<name>/ks.yaml` + `kustomization.yaml`, then register `../../../deploy/core/db/pg/clusters/<name>/` in `kube/clusters/biohazard/flux/kustomization.yaml`.

### Step 1 — cluster Kustomization

Real example (authentik, app-owned):

```yaml
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: authentik-db
  namespace: &ns authentik
  labels: &l
    kustomization.flux.home.arpa/helmpatches: "false"
    app.kubernetes.io/name: "authentik"
spec:
  targetNamespace: *ns
  commonMetadata:
    labels: *l
  path: ./kube/deploy/core/db/pg/clusters/template
  dependsOn:
    - name: 1-core-db-pg-app # CNPG operator + barman plugin
    - name: 1-core-storage-democratic-csi-local-hostpath # local-xfs StorageClass
    - name: 1-core-secrets-es-k8s # ObjectBucketClaim → S3 credentials
    - name: 1-core-secrets-es-1p # R2 backup ExternalSecret → ClusterSecretStore 1p
  postBuild:
    substitute:
      PG_APP_NAME: &app "authentik" # renders cluster pg-authentik
      PG_APP_NS: *app # dedicated clusters live in the APP namespace (shared ones live in pg)
      PG_DB_NAME: *app
      PG_DB_USER: *app
      PG_REPLICAS: "3"
      PG_SC: "local-xfs"
      PG_CONFIG_SIZE: "20Gi"
      PG_APP_CURRENT_VERSION: "ghcr.io/goauthentik/server:2026.5.10@sha256:546bf46…" # per-update backup trigger
```

The template renders, in `PG_APP_NS`: `Cluster pg-<app>`, `ObjectStore pg-<app>` (bucket via `ObjectBucketClaim pg-<app>-s3` on the `rgw-<CLUSTER_NAME>` StorageClass), `ScheduledBackup`, per-update `Backup` pair, netpols, the NAS dump CronJob, and the R2 backup CronJob + ExternalSecret (`r2-backup.yaml`).

### Step 2 — first bootstrap (critical)

The template's `Cluster` bootstraps via `bootstrap.recovery` from **its own** barman `ObjectStore` (self-referencing `externalClusters`). That gives self-healing rebuilds (a deleted/recreated cluster restores from S3) and clone-from-backup — but recovery requires at least one base backup in the bucket, so a **brand-new cluster with an empty bucket fails to bootstrap**. (Precedent: commit `8546ad14c` "fix(cnpg): initial bootstrap no backup" commented the block out for exactly this reason; `af2970451` re-enabled it once the existing clusters had backups.)

For a new dedicated cluster:

1. First apply with the `bootstrap:` + `externalClusters:` block commented out in the rendered Cluster (temporary patch or template edit) so CNPG runs `initdb` and creates an empty cluster.
2. Wait for a base backup to land in the bucket — the daily `ScheduledBackup` (midnight) or create one manually (`kubectl cnpg backup` / a `Backup` CR).
3. Restore the `bootstrap.recovery` block (it is already enabled in the template; for an existing running cluster the `bootstrap` field is ignored by the operator, so flipping it back is safe and arms self-healing for future recreations).

Alternative: seed the bucket by pointing `bootstrap.recovery.source` at another cluster's `externalClusters` entry (restore/clone scenario) — see the upstream CNPG recovery docs.

The `cnpg.io/skipEmptyWalArchiveCheck: enabled` annotation on the template resources avoids the empty-WAL-archive check during this flow.

### Step 3 — wire the app

- **Host**: `pg-<app>-rw.<app-ns>.svc.cluster.local` (cluster lives in the app's namespace).
- **Pod label**: `db.home.arpa/pg: pg-<app>` (same netpol opt-in as shared clusters; the template renders the cluster-scoped `CiliumClusterwideNetworkPolicy apps-to-pg-<app>` and the CNPG-side `CiliumNetworkPolicy pg-<app>-cnpg` into `PG_APP_NS`).
- **Credentials** — two options:
  - **CNPG-managed app secret** (authentik pattern, simplest): CNPG auto-creates the basic-auth Secret `pg-<app>-app` with keys `username`, `password`, `hostname`, `port`, `dbname`, `uri`, `jdbc-uri`, `fqdn-uri`, `fqdn-jdbc-uri` (plus a `.pgpass`). The app user owns the database. Consume via `secretKeyRef` on `pg-<app>-app`. (Not created when `.spec.bootstrap.initdb.secret.name` is provided. Superuser access IS enabled on pg-default, pg-home and pg-authentik (`enableSuperuserAccess: true`) so the R2 backup CronJobs can run pg_dumpall with globals; the operator then creates the `pg-<cluster>-superuser` Secret. Apps never use the postgres role.)
  - **pguser template** (shared-cluster pattern, works with dedicated clusters too): set `PG_NAME: <app>` and follow [Step 1 above](#step-1--add-a-app-db-kustomization) — gives the generated-password Secret `pg-<app>-pguser-<user>-cnpg` plus the CA push. Use this when you want the no-symbol generated password and explicit `Database`/`DatabaseRole` management (extensions, etc.).
- **TLS**: mount the cluster CA Secret `pg-<app>-ca` (`defaultMode: 0400`, `subPath: ca.crt` → `/secrets/pg/ca.crt`). Authentik uses `sslmode=require` with the CA; immich's stricter `verify-ca` pattern also works.

### Step 4 — validate

Same as shared clusters, plus verify the Cluster CR reached `Cluster in healthy state` (`kubectl get cluster -n <app-ns>`, `status.currentPrimary`) and that the `-app` Secret (or pguser Secret) exists in the app namespace.

## Network policies and labels

Every rendered cluster brings (from `template/netpol.yaml`):

- `CiliumClusterwideNetworkPolicy apps-to-pg-<cluster>` — egress from **any pod labelled `db.home.arpa/pg: pg-<cluster>`** to that cluster's pods on port 5432 (+ ICMP). One label per app opts the app in; no paired source/destination policy changes (matches the repo's label-based netpol convention).
- `CiliumNetworkPolicy pg-<cluster>-cnpg` (in `PG_APP_NS`) — ingress to cluster pods from: same-cluster pods, the CNPG operator (ns `cnpg`, `app.kubernetes.io/name: cloudnative-pg`), and labelled pods (5432 only); egress to same-cluster pods, the operator, and the `cnpg-webhook-service`.
- The cluster's own pods inherit labels `egress.home.arpa/apiserver: allow`, `s3.home.arpa/store: rgw-<CLUSTER_NAME>`, `db.home.arpa/pg: pg-<cluster>`, `prom.home.arpa/kps: allow` (apiserver, RGW and Prometheus opt-ins).
- Default-deny holds: an unlabelled app pod cannot reach Postgres at all.

## Backups and restore

- **barman-cloud → RGW**: `ObjectStore pg-<cluster>` targets `s3://pg-<cluster>/cnpg/` on the in-cluster Rook-Ceph RGW (`rook-ceph-rgw-<CLUSTER_NAME>.rook-ceph.svc.cluster.local:6953`), 30d retention, WAL compressed lz4 (maxParallel 3), data bzip2. Credentials come from the `ObjectBucketClaim`-created Secret `pg-<cluster>-s3` (consumed directly by CNPG).
- **ScheduledBackup**: daily at 00:00, `method: plugin` (barman-cloud), `target: prefer-standby`.
- **Per-update Backups**: the template renders a `Backup` pair (barman + volumeSnapshot) whose name embeds a short key derived from `PG_APP_CURRENT_VERSION` (the digest of the app's pinned image ref). Bumping that substitution in the consuming ks.yaml creates new Backup objects → a fresh backup on every app image update (same trigger idea as VolSync's `VS_APP_CURRENT_VERSION`). Dedicated clusters set it to their app image; shared clusters with many apps use a zero-digest placeholder (`@sha256:000…`) or omit it.
- **NAS dumps**: `dump-local` CronJob runs daily 06:00 Asia/Singapore, `pg_dump`s via `prodrigestivill/postgres-backup-local` into the TrueNAS share (`pg-<cluster>-<db>-dump-local` PV/PVC). `PG_DUMPALL`/`PG_DUMP_FROM` substitutions control dump scope and host (shared clusters set `PG_DUMP_FROM: primary`). `PG_USER_SECRET_SUFFIX` overrides the dump credential secret suffix `pg-<cluster>-<suffix>` (default `app`, the CNPG application secret; shared clusters can point it at another credential secret).
- **R2 (off-cluster logical copy)**: `r2-backup.yaml` renders one CronJob per cluster — daily 05:00 Asia/Singapore, `pg_dumpall` as superuser (`--clean --if-exists`) → `age` (PQC, `AGE_PQC_REQUIRED=YES`) → `rclone rcat` through the crypt backend into bucket `<CLUSTER_NAME>-pg-backup` under the `pg-<cluster>/` prefix. The pipeline lives in the image entrypoint (ghcr.io/jjgadgets/pg-dump-s3, digest-pinned): `DUMPALL=true` selects the dumpall branch and `PG_APP_NAME` feeds the object path. Expiration is R2 lifecycle rules only — the job deletes nothing, and a missed run is skipped (no `startingDeadlineSeconds`; acceptable for a daily backup). The 1Password item `"pg-backup - <CLUSTER_NAME>"` (fields `age_recipient`, `r2_endpoint`, `r2_access_key_id`, `r2_secret_access_key`, `rclone_crypt_password`) syncs through ClusterSecretStore `1p` into Secret `pg-<cluster>-backup`, rendered by the same file. Adding a cluster needs little here: the template renders the backup automatically. The cluster ks.yaml must carry the substitution block and the `enableSuperuserAccess: true` patch that the three existing clusters carry — without it the operator creates no superuser Secret, and pg_dumpall fails on the first run. The rendered pod opts into the existing netpols via the labels `db.home.arpa/pg` and `egress.home.arpa/r2`.
- **Restore / ad-hoc access** (`.taskfiles/pg/`): `task pg:cnpg-rw APP=<app> -- <cmd>` (runs against the current primary), `task pg:adminer APP=<app>` (adminer sidecar on the primary via netshoot), `task pg:cnpg-restore APP=<app> DUMP=<file>` (pg_restore into the primary). CNPG-native restore: `bootstrap.recovery` from the ObjectStore or a `Backup`/`VolumeSnapshot` — see upstream docs.

**R2 backup owner to-dos** (first runs fail loudly until done; failures are self-healing, nothing is lost):

1. Create the R2 bucket `<CLUSTER_NAME>-pg-backup` (bucket names are globally unique on R2). Renaming it later: edit the single `RCLONE_CONFIG_CRYPT_REMOTE` line in `template/r2-backup.yaml`.
2. Add an R2 lifecycle rule (expire objects by age or prefix) — the only purge path.
3. Create the 1Password item `pg-backup - <CLUSTER_NAME>` with the five fields above. Generate `age_recipient` offline with `age-keygen` v1.4.0 (PQC recipient `age1pq1...`; the private identity never enters the cluster). Generate `rclone_crypt_password` with `openssl rand -base64 48` — it must stay stable forever; rotation orphans every existing backup.

The image is done: ghcr.io/jjgadgets/pg-dump-s3:rolling (stable channel) is built from jjgadgets/containers apps/pg-dump-s3/ and published; the package is public (the job uses no imagePullSecret); template/r2-backup.yaml pins the digest and Renovate docker:pinDigests bumps it.

**R2 restore**:

```bash
rclone lsf crypt:<cluster> # list objects
rclone cat crypt:<cluster>/<object> | age --decrypt --identity <offline-identity> | psql "host=pg-<cluster>-rw.<ns>.svc.cluster.local user=postgres dbname=postgres"
```

Take the password from the `pg-<cluster>-superuser` Secret. The dump replays DROP statements (`--clean --if-exists`) — prefer restoring into a fresh cluster or a maintenance window. CNPG-native restore tooling is untouched.

**R2 known deviations**: apk rclone (1.76.0) lags upstream (1.76.1) — accepted; Alpine digest bumps close the gap. The apk package versions are pinned in the containers Dockerfile (apps/pg-dump-s3/), inside the pinned alpine:3.25 base; the image digest is pinned in template/r2-backup.yaml (the rolling tag is mutable; Renovate bumps the pin).

## Monitoring

- `Cluster.spec.monitoring.enablePodMonitor: true` makes CNPG create the cluster's PodMonitor (postgres_exporter), and the operator chart values enable its own PodMonitor + Grafana dashboard (`app/hr.yaml`).
- Legacy: `template/podmonitor.yaml` selects `postgres-operator.crunchydata.com/*` pod labels (matches nothing under CNPG) and `app/prometheusrule-alerts.yaml` uses PGO `ccp_*` metrics in the `crunchy-pgo` namespace. When adding alerts, target CNPG's own metrics from its PodMonitor.

## Version pinning and upgrades

- Operator + barman plugin: OCI chart tags pinned in `kube/deploy/core/db/pg/app/hr.yaml` (cosign-verified via GitHub OIDC); Renovate opens update PRs. Currently pinned: chart `0.29.0`, barman-cloud `0.7.0`.
- PostgreSQL image: pinned with digest in `template/cnpg.yaml` (`imageName`); Renovate tracks it. Currently pinned: `postgresql:18.4-standard-trixie@sha256:802cb43a…`.
- Before changing any version, check upstream for the latest release (repo rule) and the CNPG upgrade guidance: minor image updates roll automatically (unsupervised + switchover); **major** PostgreSQL upgrades need a planned `pg_upgrade`/dump-restore path per the upstream postgres-upgrades docs — never bump the major version casually.

## Legacy remnants (do not extend)

The PGO→CNPG migration left inert artifacts. Do not copy these patterns, and update them to CNPG equivalents when you touch the files:

- `users:` patches in `clusters/default/ks.yaml`, `clusters/home/ks.yaml` and `apps/authentik/ks.yaml` target `postgres-operator.crunchydata.com/v1beta1 PostgresCluster` — that CRD is gone; the patches match nothing. Add users via the pguser template instead.
- `template/podmonitor.yaml` (Crunchy pod labels), `app/prometheusrule-alerts.yaml` (PGO metrics), the legacy Crunchy half of `template/netpol.yaml` + `app/netpol.yaml` (`crunchy-pgo` namespace policies), and the `crunchy-pgo` namespace itself.
- Substitutions no longer read by the CNPG template: `PG_CONFIG_VERSION`, `PGBOUNCER_REPLICAS` (there is no pgBouncer in the CNPG setup).
- `template/s3.yaml`'s ExternalSecret (`pg-<cluster>-s3-crunchy`, `s3-rgw.conf`) is the Crunchy consumer; CNPG reads the ObjectBucketClaim Secret keys directly. `template/nfs.yaml` (NFS WAL PV) is unused — WAL lives on `local-xfs`.

## Security checklist

- **Least privilege**: per-app non-superuser role, no `createdb`/`createrole`, owning only its own database (pguser template enforces all of this). Apps never use the postgres role. Superuser access IS enabled on pg-default, pg-home and pg-authentik (`enableSuperuserAccess: true`) so the R2 backup CronJobs can run pg_dumpall with globals; the operator then creates the `pg-<cluster>-superuser` Secret.
- **Secret hygiene**: passwords are generated in-cluster (external-secrets `Password`), never committed, and delivered to app namespaces via PushSecret with `deletionPolicy: Retain`. Dedicated-cluster `-app` Secrets are operator-managed.
- **Encryption**: TLS with the cluster CA — `verify-ca` + `sslrootcert` where the app supports it (immich), `require` minimum (authentik). Intra-cluster traffic does not require TLS per AGENTS.md, but the CA/TLS pattern is the standard for shared clusters because the CA is already pushed to app namespaces.
- **Backup encryption**: R2 backups are doubly encrypted — an age PQC envelope (`AGE_PQC_REQUIRED=YES`, private identity offline) plus the rclone crypt layer. R2 credentials are least-privilege (Object Read & Write, bucket-scoped) and arrive only via ExternalSecret.
- **Default-deny networking**: the database is reachable only from pods carrying the `db.home.arpa/pg` label, on port 5432 only.
- **Blast radius**: dedicated clusters for AI/agent apps and core services also contain credential scope, resource exhaustion and upgrade/restore lifecycles — one more reason the decision rule prefers them for those workloads.
