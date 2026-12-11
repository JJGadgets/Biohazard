# PG R2 Backups

Daily backups of every CNPG cluster to Cloudflare R2. The pipeline is simple:

pg_dumpall -> age (PQC) -> rclone rcat (crypt) -> R2 bucket

R2 lifecycle rules are the only purge path. The job deletes nothing.

## How it works

- One CronJob per cluster. Each job runs in the cluster's own namespace (pg for pg-default and pg-home, authentik for pg-authentik).
- The backup pod opts into the network policies with two labels: db.home.arpa/pg (egress to its cluster on 5432) and egress.home.arpa/r2 (egress to R2 on 443).
- pg_dumpall needs the superuser role. It dumps globals (roles, tablespaces) that a normal app role cannot read. CNPG 1.30 sets enableSuperuserAccess to false by default. The cluster Kustomizations now set it to true. CNPG then creates the Secret pg-<cluster>-superuser with the username and password keys. The job reads both keys.
- Encryption is post-quantum. age v1.4.0 makes post-quantum keys the default. The job sets AGE_PQC_REQUIRED=YES, so age refuses any recipient that is not post-quantum. The recipient is a PQC public key that starts with age1pq1 (an mlkem768x25519 hybrid). The private identity stays offline. It is never in the cluster.
- The secret chain is: 1Password item "pg-backup - biohazard" -> ExternalSecret -> Secret pg-backup -> job env. The secret holds the age recipient and the rclone config. rclone uses the crypt backend, so data is encrypted twice: once with age, once with rclone crypt.
- If a run is missed, Kubernetes skips it. The jobs set no startingDeadlineSeconds. This is acceptable for a daily backup.

## 1Password item contract

Create one item per cluster namespace pattern: "pg-backup - biohazard". It needs these fields:

| Field | Meaning |
|-------|---------|
| age_recipient | PQC public recipient (age1pq1...). Generate it offline with age-keygen v1.4.0. |
| r2_endpoint | The R2 bucket endpoint URL for the account. |
| r2_access_key_id | R2 API token access key. |
| r2_secret_access_key | R2 API token secret key. |
| rclone_crypt_password | The rclone crypt password. It must stay stable forever. Generate it with openssl rand -base64 48. Rotation orphans old backups, because old objects cannot be decrypted with a new password. |

## Owner to-dos

1. Create the R2 bucket biohazard-pg-backup. Bucket names are globally unique on R2. If you rename the bucket, edit the two RCLONE_CONFIG_CRYPT_REMOTE lines in app/es.yaml.
2. Add an R2 lifecycle rule to the bucket. Expire objects by age or prefix, per your retention choice. This is the only purge path.
3. Create the 1Password item "pg-backup - biohazard" with the fields above.
4. Build and push the image ghcr.io/jjgadgets/pg-backup:1.0.0 from the Dockerfile in this directory. Make the ghcr.io/jjgadgets/pg-backup package public. The job uses no imagePullSecret.
5. Pin the image digest in the three CronJob image lines. You can do this by hand, or let Renovate pin it.

## Adding a cluster

1. Copy one CronJob document in app/cronjobs.yaml.
2. Change these values:
   - metadata.name
   - metadata.namespace
   - both app.kubernetes.io/instance labels (metadata and pod template)
   - the db.home.arpa/pg label value
   - PGHOST
   - both superuser Secret name references
   - the crypt prefix in the rclone target
   - the header comment
3. If the cluster lives in a new namespace, add a second ExternalSecret document in app/es.yaml for that namespace.
4. In ks.yaml, add a dependsOn entry for the cluster's Kustomization and a healthChecks entry for the new Cluster.

## Restore

1. List the objects: rclone lsf crypt:<cluster>
2. Decrypt and replay the dump:

   rclone cat crypt:<cluster>/<object> | age --decrypt --identity <offline-identity> | psql "host=pg-<cluster>-rw.<namespace>.svc.cluster.local user=postgres dbname=postgres"

   Take the password from the pg-<cluster>-superuser Secret.

3. Warning: the dump was made with --clean --if-exists. It replays DROP statements before the CREATE statements. Prefer restoring into a fresh cluster, or work in a maintenance window.
4. The CNPG-native restore tooling (bootstrap.recovery, Backup CRs, barman) is untouched. Use it for cluster-level restores.

## Known deviations

- The apk rclone package (1.76.0) lags upstream (1.76.1). This is accepted. Alpine digest bumps close the gap.
- apk package versions are unpinned inside the pinned alpine:3.25 base. Renovate bumps the base digest. Package versions follow the repo at build time.
- The image digest is not pinned yet. Pin it after the owner's first build. The three CronJob image lines carry a TODO.
