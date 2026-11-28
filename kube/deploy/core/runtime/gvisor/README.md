# gVisor runtime

The DaemonSet downloads the pinned upstream 20261123.0 archive for each Linux amd64 or arm64 node, verifies it twice, and stages the complete release in `/var/lib/gvisor/releases/20261123.0`. It initializes `current` only when absent. Subsequent release updates stage files without switching an existing node. The current pin deliberately avoids [20261123.1's startup regression](https://github.com/gvisor/gvisor/issues/18019); check for a release containing [the fix](https://github.com/gvisor/gvisor/pull/18033) before updating the pin and both architecture hashes. The installer uses the native default runtime, so it can bootstrap before gVisor is available.

The Talos CRI patch targets Talos 1.13.12 and containerd 2.2.10. It leaves the default runtime unchanged and configures the existing `runsc` (systrap) and `runsc-kvm` handlers. `/var/lib/gvisor` must permit execution. Talos 1.14 changes `/var` execution behavior; revalidate the design before upgrading, without globally relaxing mount protections.

## Initial migration

1. Reconcile the installer and verify that it is ready on every intended node and that `current` points to the staged version. Keep the existing gVisor extensions in the **running** Talos images during the canary; the repository's schematic is the extension-free target, so do not upgrade nodes to it yet.
2. Select one physical node, cordon and drain it, and verify that all old gVisor sandboxes have terminated. Apply the Talos CRI patch to that node, following the normal Talos configuration workflow, and restart containerd or reboot as required. With the old extensions still installed, verify both RuntimeClasses with disposable `gvisor` and `gvisor-non-vm` pods on that node, including workload creation, execution, and deletion.
3. Only after the canary succeeds, upgrade that drained node to its extension-free Talos image and repeat both smoke tests. Uncordon after success. Repeat one node at a time, preserving control-plane quorum and storage availability. If smoke tests fail, keep the node drained and roll back its Talos image/configuration and active runtime before retrying.

## Activation, upgrades, and rollback

A shim can execute `runsc` from the configured path again after startup. Never switch `current` while any old gVisor sandbox remains on the node. Cordon and drain the node, verify that all gVisor sandboxes are gone using the Talos/containerd tooling, and locate its installer pod. Then activate a version already staged on that node:

```sh
kubectl -n gvisor-system exec <installer-pod-on-drained-node> -c installer -- /scripts/activate.sh 20261123.0
```

Run both RuntimeClass smoke tests on the drained node, then uncordon it. For rollback, repeat the drain and sandbox verification, activate a retained previous version using the same command, and smoke test before uncordoning. Staged releases are retained; remove old versions only after they are no longer needed for rollback and no nodes use them. Changing the pinned release in Git stages it on reconciliation but does not activate it on already initialized nodes.

For a new or rebuilt node, ensure Cilium and DNS reachability so the native-runtime installer can stage and initialize `current`. The CRI configuration can exist before staging, but gVisor workloads cannot start until the installer succeeds. Verify both RuntimeClasses before admitting those workloads. The directory persists across ordinary reboots; a rebuilt node with an empty directory bootstraps again.
