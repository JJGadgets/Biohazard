# Storage Stack

## Rook-Ceph (primary HA storage)

`kube/deploy/core/storage/rook-ceph/cluster/biohazard/` — hyperconverged Ceph on Talos. 3 OSDs on Intel SSDs (encrypted), 3 MONs on control-plane nodes, 2 MGRs. CephFS has 3 data pools; RBD has block pools; RGW provides S3-compatible storage.

StorageClasses (defined in `storageclass.yaml` + HR values):
- `block` (RBD, default, 3-replica SSD, reclaim Delete) — for RWO PVCs like databases, app data needing backups.
- `block-2` (RBD, 2-replica SSD, reclaim Delete) — for RWO PVCs of non-critical data.
- `block-ssd-ec-2-1` (RBD, erasure-coded 2+1 SSD) — lower-overhead block storage.
- `file` (CephFS, 3-replica SSD data pool, reclaim Delete) — for RWX PVCs, shared data.
- `file-ec-2-1` (CephFS erasure-coded pool, reclaim Delete) — for mass non-critical RWX storage (thumbnails, caches, game server files).
- `file-size-2` (CephFS 2-replica, reclaim **Retain**) — for important mass storage (e.g. Immich library) where accidental deletion must be prevented.
- `rgw-biohazard` (RGW S3-backed) — for object storage PVCs.

## democratic-csi (local + NAS)

`kube/deploy/core/storage/democratic-csi/` — two drivers:
- `local` (local-hostpath, WaitForFirstConsumer, reclaim Delete) — for node-local single-replica PVCs. No expansion support. (Legacy Crunchy Postgres default SC.)
- `local-xfs` (local XFS hostpath, reclaim Delete, expansion supported) — fork of democratic-csi with XFS support (custom image `ghcr.io/jjgadgets/democratic-csi:xfs`). Default SC for CNPG Postgres data + WAL.

## VolSync (backups)

`kube/deploy/core/storage/volsync/template/` — template consumed by per-app `<app>-pvc` Kustomizations (label `pvc.home.arpa/volsync: "true"`). Creates a PVC (from ReplicationDestination bootstrap), two ReplicationSources: scheduled (cron `0 */12 * * *`) and on-image-update (manual trigger keyed to `VS_APP_CURRENT_VERSION`), both via Restic to Cloudflare R2. Mover pods use `egress.home.arpa/r2: allow` label. Cache uses `block` SC.

## Kopiur (backups — trial)

`kube/deploy/core/storage/kopiur/template/` — Kopia-native backup operator (alpha, trial). Same template contract as VolSync: per-PVC `Repository`, `SnapshotPolicy` (GFS retention), `SnapshotSchedule`, a passive `Restore` populator that seeds the PVC via `dataSourceRef`, and an image-update `Snapshot` keyed to `VS_APP_CURRENT_VERSION`. Backs up to Cloudflare R2 with kopia; mover pods opt into the `egress.home.arpa/r2` and `egress.home.arpa/apiserver` labels, use an ephemeral cache, and get a 500m CPU request with a 4 CPU limit. Canary gating: `<app>-pvc` waits (kind-level healthCheckExprs) for the pre-update Snapshot to reach phase `Succeeded` or `Unchanged` before `<app>-app` applies. Canary state: atuin, silverbullet, and goatcounter are flipped; all other PVCs still use VolSync. The operator Kustomization `kopiur-app` follows the new app-namespace convention. Restic repos are not migratable — kopia repos seed from the first backup. VolSync stays the default until the migration completes.

## StorageClass selection guide

- **Databases (CNPG Postgres)**: `local-xfs` (RWO, node-local, fast) — data + WAL; backed up via barman-cloud to RGW S3 (+ nightly NAS `pg_dump`), not VolSync.
- **App data needing backups (RWX)**: `file` (CephFS 3-replica) + VolSync — e.g. Home Assistant config, OpenClaw data.
- **App data needing backups (RWO)**: `block` (RBD 3-replica) + VolSync — e.g. OpenClaw data PVC.
- **Important mass storage (RWX, retain)**: `file-size-2` (CephFS 2-replica, Retain) — e.g. Immich library.
- **Non-critical mass storage (RWX)**: `file-ec-2-1` (CephFS erasure-coded) — e.g. thumbnails, transcode, game server files. Cheap, no backup.
- **Non-critical RWO**: `block-2` (RBD 2-replica) — e.g. OpenClaw misc (Homebrew, Nix, Go cache).
- **NAS-attached**: mount NFS directly as a pod volume (not a PVC).

## Storage ownership and migrations

- Inspect which controller creates each PVC and which workload mounts it. Prefer one ownership mechanism per claim; do not combine redundant operator-managed and static caches or assume a default claim is selected. Verify prefetch and runtime use the intended claim and that local claims and consumers can schedule on the same node.
- Choose a StorageClass, access mode, reclaim policy, backup method and capacity from data durability and access requirements. Separate critical data from replaceable caches. Verify volume permissions, backup identity, snapshot compatibility, restore and prune behavior. Reuse the VolSync template and update its image-trigger value when the associated app image changes (atuin, silverbullet, and goatcounter use the Kopiur template instead).
- Preserve existing claims and user data during upgrades. Inspect format, cache path/revision, application migration, ownership and backup consistency; avoid implicit destructive changes or unnecessary data duplication. Check restart and restore behavior.
