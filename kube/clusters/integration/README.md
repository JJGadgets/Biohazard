# Integration cluster profile

Disposable single-node profile for the k8s-ir integration tests (ADR-0007). It mirrors the multi-cluster layout but is stripped for a mock Kubernetes API. It is NOT wired into the biohazard cluster and is NOT reconciled by real Flux.

**Read this first:** k8s-ir refuses `cilium.io/v2` writes with 403 unless the server runs in eBPF mode. The harness therefore applies this profile WITHOUT the netpol pair in isolated/rootless tests, and only the eBPF-mode stretch test (05) applies it; test 01 still asserts the pair in the render. Details in `tests/integration/README.md`.

Apply with `kustomize build kube/clusters/integration/flux | kubectl apply --validate=false`. k8s-ir has no CRD registry, so validation must be skipped and the tests assert the outcome explicitly.

## Layout

- `flux/kustomization.yaml` — master list of integration-only resources. NO `flux-repo.yaml`: nothing polls GitHub.
- `config/` — plain ConfigMap vars (`CLUSTER_NAME=integration`) in the `integration-system` Namespace. No ExternalSecrets, no 1Password, no sops.
- `apps/canary/` — canary app: Namespace, Deployment (k8s-ir catalog image `registry.k8s.io/e2e-test-images/busybox:1.37.0-1`, 1 replica, busybox httpd on 8080, readiness + liveness probes), Service, ConfigMap page, and one simple label-based CiliumNetworkPolicy pair.

## k8s-ir limits this profile works around

- Label selectors are one label requirement plus `metadata.name`; the canary selector uses a single `app` label.
- k8s NetworkPolicy objects are served from v0.2.0, but eBPF-mode only: rootless mode still refuses policy writes, so the Cilium pair and the tests 02-04 filtering stay. The pair in `apps/canary/netpol.yaml` is the eBPF fixture for guarded stretch test 05.
- Catalog images only; the canary image is referenced by its exact catalog name.
- Probes work in catalog mode; the Ready condition is checked separately from the Running phase.
- Single node named `local`; no PV manager; rolling updates now have surge/unavailable semantics (upstream 605c914).

## Deliberate exclusions

- No `talos/` — there is no real node to provision.
- No rook-ceph/CSI/VolSync — k8s-ir has no PV manager.
- No external-secrets — the cluster is disposable; plaintext test data only.
- No real DNS/ingress/cert-manager — the mock API serves no CRDs.
- No multi-node/GPU — single node only.
- No production netpol complexity — one simple label-based pair; upstream `tests/cilium` guards the real Biohazard netpols, so this profile must not duplicate that work.
- No global-patch/label machinery — the profile is standalone.

## Renovate

The canary Deployment image is a k8s-ir catalog name, not a registry image, so `kube/clusters/integration/apps/canary/deployment.yaml` is in Renovate `ignorePaths` (see `.renovaterc.json5`). The k8s-ir submodule itself is pinned by SHA with a manual `task integration:pin` bump and is likewise ignored by Renovate.
