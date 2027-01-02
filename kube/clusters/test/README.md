# test cluster

Development/review cluster profile: carries the same core component set as `biohazard`
(minus `rook-ceph` and minus all apps), with `CLUSTER_NAME=test` and the same envsubst/
ExternalSecrets structure. Also usable alongside the [k8s-ir](https://github.com/whazor/k8s-ir)
cluster for integration testing (see PR #9336's minimal `integration` profile for the
disposable mock-cluster harness; this profile is the fuller, real-cluster counterpart).

## Structure

- `flux/kustomization.yaml` — master list (biohazard's active core components minus rook-ceph, apps, and vm/)
- `flux/flux-repo.yaml` — GitRepository + root Kustomization `0-test-config` with the same global patches as biohazard
- `flux/externalsecret.yaml` — `agekey` + `github-ssh` from the 1Password `Flux` item
- `flux/storageclasses.yaml` — Ceph SC name shims (below)
- `config/` — `test-vars`/`test-secrets` ExternalSecrets (biohazard structure, `test` names)

## Storage

No rook-ceph on test. The biohazard Ceph StorageClass names are shimmed in
`flux/storageclasses.yaml` to the democratic-csi `local-xfs-hostpath` driver
(provisioner `local-xfs-hostpath.democratic-csi.${CLUSTER_NAME}.home.arpa`, matching the
`local-xfs-hostpath` HelmRelease in `kube/deploy/core/storage/democratic-csi/xfs`):
`block` (default), `block-2`, `block-ssd-ec-2-1`, `file`, `file-ec-2-1`, `file-size-2`
(Retain), plus VolumeSnapshotClass shims `block`/`file`.

Caveats:

- `local-xfs-hostpath` is node-local: the RWX `file*` names only behave as shared on a single node.
- `rgw-${CLUSTER_NAME}` is intentionally NOT shimmed (no object-storage equivalent); the RGW-backed
  ObjectBucketClaims (`volsync-rgw`, `pg-*-s3`) stay unbound until an object store is added.

## rook-dependent healthchecks

The root Kustomization carries two extra patches (vs. biohazard) that drop healthchecks which
would never resolve without rook-ceph: the `CephCluster` check/exprs in `storage-ready` and the
`rook-ceph-rgw-*` Deployment check in `1-core-db-pg-app`.

## Cilium

`kube/deploy/core/_networking/cilium/app/config/test/helm-values.yaml` is a minimal baseline
(tunnel routing, kubernetes IPAM, no required vars); biohazard's production tuning is not inherited.

## 1Password prerequisites

Same layout as biohazard, with `test` names (all fetched via the `1p` ClusterSecretStore):

- `test Credentials File` and `test Access Token: test` — 1Password Connect credentials for external-secrets
- `.test-vars` — vault item holding the `CLUSTER_*`/`IP_*`/`DNS_*`/`APP_*`/`CONFIG_*`/`SECRET_*` vars
  consumed into the `test-vars`/`test-secrets` Secrets
- `Flux` — `agekey` (+ optional ssh identity fields) for sops decryption and git access
- `Envoy Gateway - test` — envoy gateway ingress vars (ingress `_deps`/`stunner` vars providers)
- `stunner - test` — stunner gateway vars
- `Cloudflare - test` — external-dns Cloudflare API credentials
- `AD CS - test` — AD CS certificate integration consumed by envoy-gateway
- `Flux Alerts - test` — only needed if the (currently disabled) flux-system alerts Kustomizations are enabled

## Excluded vs. biohazard

- `rook-ceph` (app + cluster) — replaced by the SC shims above
- all apps and the shared `apps` Namespace — none included by design
- `deploy/vm/` (kubevirt/ad/jj) — workload, not core
- soft-serve GitRepository + root Kustomization — apps-only source
- `config/kata.yaml` — Kata RuntimeClass, only consumed by excluded apps
- commented-out biohazard entries stay commented
