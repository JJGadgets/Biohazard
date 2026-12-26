# Integration tests (k8s-ir)

Integration tests against the k8s-ir mock Kubernetes API, per [ADR-0007](../../docs/adr/0007-integration-tests-with-k8s-ir.md). The same harness (`run.sh`) runs locally and in GitHub Actions; GHA `ubuntu-latest` is the **authoritative runtime verifier**. Offline render checks alone do not prove that manifests apply or that a workload reaches Ready.

## What k8s-ir is

[k8s-ir](https://github.com/whazor/k8s-ir) is a single-node mock Kubernetes API written in LLVM IR, built with Bazel 9.3.2 + Nix. Each run gets a fresh cluster and the API is ready in milliseconds. The server binds loopback only and the anonymous dev API allows any caller who can reach the port — **trusted development and test workloads only** (upstream warning).

## License caveat

k8s-ir is **Apache-2.0 licensed** (LICENSE added upstream in d04dd1f) and publishes releases v0.1.0-v0.2.0 with deb, tar.gz and SHA256SUMS assets; the v0.2.0 pin is licensed. The dependency stays pinned by commit SHA (tag v0.2.0) and is updated only manually via `task integration:pin SHA=<sha>`; do not redistribute its binaries. Upstream is fast-moving, so upstream-stream failures are expected, not repo regressions. See ADR-0007 Amendment 4.

## Local runs need an amd64 Linux VM

k8s-ir needs Linux user namespaces, mount support, and bridge/veth. It **cannot run natively on macOS**. On Apple Silicon use an amd64 Linux VM (OrbStack or colima; the image catalog is amd64-only):

1. Create an amd64 Linux VM, e.g. `orb create --arch amd64 ubuntu test` or `colima start --arch amd64`.
2. Inside the VM install Nix and Bazel **outside mise** (mise has no Bazel/Nix backend; see the global AGENTS.md guidance): install Nix with the Determinate installer or `nix-installer`, then install Bazel 9.3.2 (bazelisk resolves the submodule's `.bazelversion`).
3. Configure `<nixpkgs>` for the build, e.g. `nix-channel --add https://channels.nixos.org/nixos-25.05 nixpkgs && nix-channel --update`.
4. Clone this repo in the VM, then run `mise install` (kubectl, kustomize, yq) and `task integration:build`, followed by `task integration:test`.

Local runs are best-effort. GHA is authoritative.

## Server privileges on GitHub runners

GitHub `ubuntu-latest` (Ubuntu 24.04) sets `kernel.apparmor_restrict_unprivileged_userns=1`, which blocks unprivileged user namespace creation for the non-root `runner` user. k8s-ir's connected network modes need exactly that capability (`network_start`: userns, then `unshare(CLONE_NEWNET)`, then bridge setup).

The Integration Tests workflow flips the knob before the tests: the permanent "Enable unprivileged user namespaces" step runs `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (guarded, non-fatal) and then probes `unshare -Urn`. With the knob off, unprivileged userns+netns work, `network_capable()` succeeds, and the harness takes the **non-sudo** path — the upstream author's exact configuration (a non-root rootless server). The flip is scoped to the ephemeral job VM only. Evidence: fork runs 50522253205 and 50522806406 showed the flip succeeds and a non-root rootless+catalog server creates workloads cleanly; by contrast a **root** server with the catalog returned HTTP 500 on Deployment creation (bare Pods still worked), which is why the unprivileged path is preferred (that root+catalog 500 is fixed upstream at v0.2.0; see below).

The harness still auto-detects the capability before every connected-mode server start: `network_capable()` runs `timeout 5 unshare -Urn true` (the exact op class k8s-ir needs). If it fails and passwordless sudo exists, the server is launched under sudo as a fallback for environments where the knob cannot be flipped; the wrapper records the root server pid in `.local/k8s-ir-work/server.pid` (via `exec`, so the pidfile holds the real server pid), and `server_stop` kills it with `sudo -n kill` (escalating to KILL), so the root server is never orphaned. Set `K8S_IR_SUDO=0` to force the unprivileged path or `K8S_IR_SUDO=1` to force sudo; auto-detection is the default. Isolated mode never uses sudo (it needs no netns). The root+catalog HTTP 500 seen at the old pin is fixed upstream: v0.2.0 fail-fasts at startup when the server user cannot write the catalog (same-user contract), and upstream `tests/network/catalog_root.py` proves a root-owned catalog with a root server works. The harness chowns the catalog dir to root before a sudo launch, so sudo mode requires a root-owned catalog. The reverse also holds: after a sudo-mode run the catalog stays root-owned, so a later non-sudo run fail-fasts at the same-user startup check until the catalog is regenerated (`task integration:clean`, or remove the catalog dir). The knob-flip + non-root path remains the preferred and proven configuration on GitHub runners.

Local Linux VMs where `unshare -Urn` works keep the ordinary non-sudo path, unchanged.

## Running in GitHub Actions

The [Integration Tests workflow](../../.github/workflows/integration.yaml) runs on PRs touching `kube/clusters/integration/**`, `tests/integration/**`, `.taskfiles/integration/**`, `Taskfile.dist.yaml`, or the workflow itself, plus `workflow_dispatch`. It is fork-safe: zero secrets, `permissions: contents: read`, every action pinned by commit SHA, every downloaded binary checksum-verified. On failure it uploads server logs and kubectl state dumps (kubeconfig/token material is excluded).

## Tests

Run all: `task integration:test` or `tests/integration/run.sh`. Run one: `task integration:test T=03-canary-ready` or `tests/integration/run.sh 03-canary-ready`. Artifacts only: `task integration:build`. Interactive server shell: `task integration:shell`.

`NETWORK` (or `K8S_IR_NETWORK`) overrides the server mode for the workload tests (02, 03, 04, 06; default `rootless`). Test 05 always runs `ebpf` by design.

**Network mode and the image catalog:** k8s-ir needs a connected network mode (`rootless` or `ebpf`) for the offline image catalog. Upstream README: "This requires user namespaces, OverlayFS and one of the two connected network modes", and upstream's own launcher (submodule `build/cluster.py`) always pairs `K8S_IR_IMAGES` with `K8S_IR_NETWORK=rootless`. `isolated` works only WITHOUT a catalog — and without a catalog, containers with `command`/`args` are rejected (422 per `pkg/apiserver/dispatch.sql`), so the canary Deployment cannot apply. Every test therefore attaches the catalog and uses a connected mode.

**CiliumNetworkPolicy handling:** k8s-ir refuses `cilium.io/v2` writes with 403 unless the server runs in eBPF mode. The profile keeps the netpol pair as the eBPF fixture, but tests 02–04 filter `cilium.io/v2` documents out of the rendered stream before apply (the filter asserts it drops exactly the two CNPs and nothing else), and test 06 seeds its git repo without `netpol.yaml`. Test 01 still asserts the pair in the render, and test 05 applies the full render in eBPF mode.

- `01-profile-render` — `kustomize build kube/clusters/integration/flux` succeeds; yq assertions on expected kinds, namespaces and values (including the netpol pair). No cluster needed.
- `02-api-smoke` — fresh cluster in the workload network mode (rootless default); `/readyz`; node `local` exists; apply the profile (without `cilium.io/v2` documents) with `--validate=false`; namespaces and the vars ConfigMap exist. The catalog is attached because k8s-ir rejects container command/args with 422 without it; readiness assertions live in test 03.
- `03-canary-ready` — `rootless` mode with the catalog; apply without `cilium.io/v2`; the canary workload reaches readiness (Deployment `readyReplicas` == `spec.replicas` == 1 plus the Pod `Ready` condition — k8s-ir Deployments expose `Available`, not `Ready`, like upstream Kubernetes); `replicas=1`.
- `04-service-routing` — the Service ClusterIP routes to the canary through the in-process proxy (a client pod fetches the canary page); negative check: a non-matching selector has no endpoints. Apply without `cilium.io/v2`.
- `05-netpol-deny` — **guarded stretch test.** Applies the profile's label-based CiliumNetworkPolicy pair and checks a labeled client succeeds while an unlabeled client is denied. Requires eBPF mode: set `K8S_IR_HAVE_EBPF_VM=1` and `K8S_IR_CGROUP` to an empty cgroup v2 subtree on a dedicated privileged VM. Skips cleanly otherwise. This is a minimal pair only — upstream `tests/cilium` guards the full Biohazard netpol matrix in QEMU/eBPF mode and is not duplicated here.
- `06-flux-reconcile` — **guarded stretch test.** Set `K8S_IR_HAVE_FLUX=1` to run. Kustomization-only Flux reconciliation (no Helm): seeds a local bare git repo from the profile (minus `netpol.yaml`, since kustomize-controller would hit the same 403), serves it over loopback HTTP with `git http-backend` (`git-http-server.py`, adapted from upstream `tests/cluster-template/gitops.py`), runs the four Flux v2.10.2 controllers as plain local processes (the pinned controller binary layers come from the submodule's own `MODULE.bazel`), applies CRDs + GitRepository + root Kustomization with `--validate=false`, and asserts the Kustomization reaches Ready with `lastAppliedRevision` equal to the seeded commit. Skips cleanly otherwise.

Note: test 06 serves the seeded repo over loopback HTTP using `git http-backend` (`git-http-server.py`), exactly as upstream `tests/cluster-template/gitops.py` does, because the flux CLI only accepts ssh/http/https source URLs (it rejects `git://` with "scheme not supported"). The helper binds `127.0.0.1` only, serves `/repo.git` only, and holds no credentials.

## Version pins

- k8s-ir: submodule at `tests/integration/k8s-ir`, pinned at upstream tag v0.2.0 = SHA `2af02961782799163252ca3af11028be8e63850c` (released 2026-12-20). One pin lives in `.taskfiles/integration/Taskfile.dist.yaml` (also exported as `K8S_IR_SHA` by the workflow); `lib.sh` asserts the checkout HEAD equals it and fails otherwise. Bump manually with `task integration:pin SHA=<sha>`.
- Bazel: 9.3.2 (submodule `.bazelversion`; do not drift). bazelisk resolves it.
- Nix: the nixpkgs channel revision available on the runner/VM (`nixos-25.05` in the workflow); Renovate can track it later.
- kubectl: the harness uses whatever kubectl is on PATH — the repo's mise pin (1.35.4) locally, or kubectl v1.34.1 (sha256 `7721f265e18709862655affba5343e85e1980639395d5754473dafaadcaa69e3`, the upstream pin) in GHA. This skew vs upstream's tested client is documented; revisit in a follow-up ADR if it causes behavior differences.
- Flux CLI v2.10.2 (sha256 `bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544`) and the four controller binary layers (digests in `tests/integration/tests/06-flux-reconcile.sh`, matching the submodule `MODULE.bazel`) for the guarded reconcile test.
- Canary images: referenced by exact k8s-ir catalog names (`registry.k8s.io/e2e-test-images/busybox:1.37.0-1`); upstream digest-pins them.

### Upstream changes consumed at v0.2.0

- metav1.Status JSON API errors instead of raw HTML (upstream `pkg/apiserver/error.ll`).
- Unhealthy Events on failed readiness probes.
- Kubernetes NetworkPolicy objects plus dual-stack TCP/UDP Services; policies are eBPF-mode-only, so the cilium.io/v2 filter workaround stays.
- Rolling-update surge/unavailable semantics; ready backends stay during rollouts.
- Apache-2.0 LICENSE (closes the license caveat above).

## Security posture

- Fresh cluster per test; the anonymous API is bound to loopback only; nothing listens outside the VM.
- No secrets anywhere: fixtures are plaintext, the kubeconfig holds no credentials, and failure artifacts exclude kubeconfig/token material.
- The workflow has zero secrets and read-only permissions, so it is safe for fork PRs.

## Deviations from the ADR recorded during implementation

1. Test 06 serves the seeded repo over loopback HTTP with `git http-backend` (the upstream pattern). An earlier iteration used loopback `git daemon` instead, but that was wrong: the flux CLI only accepts ssh/http/https source URLs and rejects `git://` outright, so the HTTP scheme is required for the CLI, not just for source-controller. Verified locally with flux v2.10.2: `create source git --export` accepts the http URL and rejects `git://`.
2. kubectl in GHA is the upstream-pinned v1.34.1 rather than the repo's mise 1.35.4, so the workflow needs no mise install step; local runs use mise 1.35.4. The skew is documented above.
3. Test 01's assertions use per-document `yq eval select` instead of `yq eval-all` array aggregation: in the pinned yq 4.55.1, `eval-all` evaluates per document rather than loading all documents into one array, so the array form was not viable; verified against the real binary.
4. Renovate guards the k8s-ir pin with a scoped `ignoreDeps` entry instead of ignoring `.gitmodules` wholesale, because `.gitmodules` also covers the pre-existing `dots/k9s/.source` submodule and ignoring it would change behavior for that dependency. The `git-submodules` manager is not enabled in this repo; the guard protects it if it ever is.
5. The workflow caches `/nix` as the ADR directs but restores the cache after `nix-installer-action` has run; first-run tuning of that ordering (and of `timeout-minutes`) is expected, as the ADR anticipates.
