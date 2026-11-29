# gVisor runtime

The DaemonSet downloads the pinned upstream archive for each Linux amd64 or arm64 node, verifies it twice, and stages the complete release in `/var/lib/gvisor/releases/<version>`. Renovate updates the release and both official archive hashes together in `app/release.conf`. Review release notes and the hashes before merging each update. It initializes `current` only when absent. Subsequent release updates stage files without switching an existing node. The installer uses the native default runtime, so it can bootstrap before gVisor is available.

The staging init container exits successfully after installation. A separate idle runtime-manager container checks readiness and provides the activation command.

The Talos CRI patch targets Talos 1.13.12 and containerd 2.2.10. It leaves the default runtime unchanged and configures the existing `runsc` (systrap) and `runsc-kvm` handlers. `/var/lib/gvisor` must permit execution. Talos 1.14 changes `/var` execution behavior; revalidate the design before upgrading, without globally relaxing mount protections.

## Initial migration

1. Reconcile the installer and verify that it is ready on every intended node and that `current` points to the staged version. Keep the existing gVisor extensions in the **running** Talos images during the canary; the repository's schematic is the extension-free target, so do not upgrade nodes to it yet.
2. Select one physical node, cordon and drain it, and verify that all old gVisor sandboxes have terminated. Temporarily keep gVisor workload DaemonSets and pinned or cordon-tolerating workloads off that node until the smoke tests pass; a drain alone does not prevent them returning. Apply the Talos CRI patch to that node, following the normal Talos configuration workflow, and restart containerd or reboot as required. With the old extensions still installed, verify both RuntimeClasses with disposable `gvisor` and `gvisor-non-vm` pods on that node, including workload creation, execution, and deletion.
3. Both repository Talos reboot and upgrade tasks automatically uncordon nodes. Instead, use a node-specific `talosctl` workflow that preserves the cordon throughout the canary and validation. Only after the canary succeeds, upgrade that drained node to its extension-free Talos image and repeat both smoke tests. Uncordon after success. Repeat one node at a time, preserving control-plane quorum and storage availability. If smoke tests fail, keep the node drained and roll back its Talos image/configuration and active runtime before retrying.

## Smoke tests on a cordoned node

Create a disposable pod using the example below, substituting the exact node name and running it once with each RuntimeClass (`gvisor` and `gvisor-non-vm`). `nodeName` deliberately bypasses the scheduler and cordon. Confirm the pod starts, execute `kubectl exec gvisor-smoke -- uname -a`, inspect its status, and delete it before testing the other class. Use a physical node for `gvisor` and check that it meets the RuntimeClass bare-metal requirement; direct assignment bypasses scheduler checks. Delete each smoke pod and confirm its sandbox is gone before a runtime switch.

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: gvisor-smoke
spec:
  nodeName: <drained-node-name>
  runtimeClassName: gvisor # repeat with gvisor-non-vm
  restartPolicy: Never
  automountServiceAccountToken: false
  enableServiceLinks: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: smoke
      image: docker.io/library/alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
      command: ["sleep", "3600"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities: {drop: [ALL]}
```

## Activation, upgrades, and rollback

A shim can execute `runsc` from the configured path again after startup. Never switch `current` while any old gVisor sandbox remains on the node. Cordon and drain the node, verify that all gVisor sandboxes are gone using the Talos/containerd tooling, and locate its installer pod. Then activate a version already staged on that node:

```sh
kubectl -n gvisor-system exec <installer-pod-on-drained-node> -c runtime-manager -- /scripts/activate.sh <staged-version>
```

Run both RuntimeClass smoke tests on the drained node, then uncordon it. For rollback, repeat the drain and sandbox verification, activate a retained previous version using the same command, and smoke test before uncordoning. Staged releases are retained; remove old versions only after they are no longer needed for rollback and no nodes use them. Changing the pinned release in Git stages it on reconciliation but does not activate it on already initialized nodes.

Register a new or rebuilt node with a scheduling gate, such as an appropriate NoSchedule taint, before any gVisor workload can land on it. Keep gVisor DaemonSets and workloads that tolerate the gate or use `nodeName` off the node until validation is complete. Ensure Cilium and DNS reachability so the native-runtime installer can stage and initialize `current`. The CRI configuration can exist before staging, but gVisor workloads cannot start until the installer succeeds. Verify both RuntimeClasses before removing the gate and admitting those workloads. The directory persists across ordinary reboots; a rebuilt node with an empty directory bootstraps again.
