# gVisor runtime

The DaemonSet downloads the pinned upstream archive for each Linux amd64 or arm64 node, verifies it twice, and stages the complete release in `/var/lib/gvisor/releases/<version>`. Renovate updates the release and both official archive hashes together in `app/release.conf`. Review release notes and the hashes before merging each update. It initializes `current` only when absent. Subsequent release updates stage files without switching an existing node. The installer uses the native default runtime, so it can bootstrap before gVisor is available.

The staging init container exits successfully after installation. A separate idle runtime-manager container checks readiness and provides the activation command.

The Talos CRI patch targets Talos 1.13.12 and containerd 2.2.10. It leaves the default runtime and extension-provided `runsc` (systrap) and `runsc-kvm` handlers unchanged. The new `runsc-flux` and `runsc-flux-kvm` handlers use the staged runtime. `/var/lib/gvisor` must permit execution. Talos 1.14 changes `/var` execution behavior; revalidate the design before upgrading, without globally relaxing mount protections.

## Initial canary

1. Reconcile the installer first. On the selected physical node, verify the installer is ready and `current` points to the staged version. Keep its current Talos extension image; this procedure does not upgrade the image. If the previous invalid CRI configuration has already been staged, replace it with this configuration before the next boot.
2. Cordon and drain the node, preserving control-plane quorum and storage availability. Keep workload DaemonSets and pinned or cordon-tolerating workloads off it during validation; Cilium and the installer DaemonSets must remain available. Stage the generated node configuration with `talosctl apply-config --nodes <talos-node> --file <generated-node-config> --mode=staged`, replacing any previously staged invalid configuration. At the scheduled maintenance time, run `talosctl reboot --nodes <talos-node>` for a **config-only reboot** on the current image; no image upgrade is needed. Talos 1.13.12 cannot apply `machine.files` with no reboot, and the CRI service does not support API restart. Do not use the repository reboot or upgrade tasks: they automatically uncordon nodes.
3. After reboot, verify the existing gVisor extensions are installed and inspect `/etc/cri/conf.d/cri.toml` for both extension handlers and both new Flux handlers. Verify the two `/var/lib/gvisor/runsc-flux*.toml` files and the staged binaries on the node. Add `gvisor.home.arpa/flux-ready: "true"` to the node only after the configuration is loaded. Smoke test all four RuntimeClasses below; uncordon only after success. Repeat one node at a time. If validation fails, keep the node drained, remove its readiness label, and restore its prior machine configuration before retrying.

## Smoke tests on a selected node

Create a disposable pod using the example below, substituting the exact node name and running it once with each RuntimeClass (`gvisor`, `gvisor-non-vm`, `gvisor-flux`, and `gvisor-flux-non-vm`). `nodeName` bypasses the scheduler and cordon, but the kubelet still enforces the admitted RuntimeClass node selector. Verify the node is physical and has the readiness label before testing the Flux classes. Confirm each pod starts, execute `kubectl exec gvisor-smoke -- uname -a`, inspect its status, delete it, and confirm its sandbox is gone before the next test.

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: gvisor-smoke
spec:
  nodeName: <kubernetes-node>
  runtimeClassName: gvisor # repeat with all four classes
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

A shim can execute `runsc` from the configured path again after startup. For activation or rollback, pause affected Flux-runtime workload controllers, remove `gvisor.home.arpa/flux-ready` from the selected Kubernetes node, and stop their pods. Use Talos/containerd tooling to verify that every sandbox using `current` has terminated; leave extension-backed pods running. Locate the installer pod and activate a version already staged on that node:

```sh
kubectl label node <kubernetes-node> gvisor.home.arpa/flux-ready-
kubectl -n gvisor-system exec <installer-pod-on-node> -c runtime-manager -- /scripts/activate.sh <staged-version>
```

Temporarily restore `gvisor.home.arpa/flux-ready=true` before directing the two Flux smoke pods to the node, keeping workload controllers paused. On success, leave the label in place and resume controllers. On failure, remove the label again and keep controllers paused; stop any test sandbox using `current` before activating a retained previous version and repeating the smoke tests. Staged releases are retained; remove old versions only after they are no longer needed for rollback and no nodes use them. Changing the pinned release in Git rolls the installer via the ConfigMap hash and stages it on reconciliation; it does not activate it or roll workloads.

For a new or rebuilt node, verify the extension image and legacy handlers independently before admitting extension-backed workloads. Ensure Cilium and DNS reachability so the native-runtime installer can stage and initialize `current`; verify the Flux handlers, shim files and installer before adding the Flux readiness label and testing both Flux classes. Keep Flux workloads away until validation succeeds. The directory persists across ordinary reboots; a rebuilt node with an empty directory bootstraps again.
