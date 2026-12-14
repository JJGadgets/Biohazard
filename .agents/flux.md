# Flux, Multi-Cluster, Labels & Secrets

## Multi-Cluster

The repo is structured for multi-cluster. Each cluster gets its own `kube/clusters/<name>/` directory with its own `flux/kustomization.yaml` (master list) and `flux/flux-repo.yaml` (global patches). The archived `nuclear` cluster (`.archive/kube/clusters/nuclear/`) is a reference example showing the same pattern: its `flux-repo.yaml` references `nuclear-vars`/`nuclear-secrets` and points paths at `./kube/clusters/nuclear/flux`. To add a cluster, copy the `biohazard` cluster dir structure and adjust cluster-name-substituted vars. Currently only `biohazard` is active.

- `kube/clusters/biohazard/flux/kustomization.yaml` — **the master kustomization**: the single list of every core component and app deployed to the cluster. Adding/removing an app requires editing this file.
- `kube/clusters/biohazard/flux/flux-repo.yaml` — root GitRepository + Kustomization containing **global patches** applied to all matching Kustomizations/HelmReleases via labelSelectors (see Labels below). Do not duplicate these patches per-app.
- `kube/deploy/apps/kustomization.yaml` — only declares the shared `apps` Namespace; individual apps are wired in via the master kustomization above.

## Secrets

**external-secrets** (runtime): pulls from 1Password via a `ClusterSecretStore` named `1p`. `ExternalSecret` resources in `kube/clusters/biohazard/config/` and per-app `vars.yaml` define what gets synced.

Secret rotation path: 1Password change → ExternalSecret refresh → Secret update → Reloader rolls the consuming workloads (cluster-wide `autoReloadAll: true`). Apps rely on this default and add no `reloader.stakater.com/*` annotations — see [app-deployment.md](app-deployment.md), "Secret rotation and Reloader".

Never commit plaintext secrets or key material.

## Labels Drive Flux Behavior

The global patches in `flux-repo.yaml` key off labels on Kustomizations/HelmReleases. Set these on a resource to opt in/out:

| Label | Effect |
|-------|--------|
| `kustomization.flux.home.arpa/default: "false"` | Excluded from default patches |
| `kustomization.flux.home.arpa/helmpatches: "false"` | No HelmRelease patches applied |
| `wait.flux.home.arpa/disabled: "true"` | Wait disabled |
| `prune.flux.home.arpa/disabled: "true"` / `=true` | Prune disabled |
| `substitution.flux.home.arpa/disabled: "true"` | No postBuild var substitution |
| `pvc.home.arpa/volsync: "true"` | VolSync PVC dependency wiring |

HelmReleases get global defaults (interval 5m, timeout 1h, CRDs CreateReplace, remediation retries 5, driftDetection warn with `/spec/replicas` ignored). Don't re-apply these per-app unless overriding.

## PostBuild Substitution

Kustomizations receive `CLUSTER_NAME` plus vars from `biohazard-vars` and `biohazard-secrets` Secrets (synced from 1Password). Apps reference `${APP_DNS_<NAME>}`, `${APP_IP_<NAME>}`, `${APP_UID_<NAME>}`, `${CONFIG_TZ}`, etc. in their YAML — Flux substitutes these at build time.

## Reconciliation and lifecycle ownership

- Inspect the global patches, actual chart values and live CRD/controller semantics before adding local overrides. Verify Kustomization paths, chart references, substitutions, dependency order, namespaces, and generated resource names. Register only intended components at the cluster root.
- Prefer native operator-managed lifecycle and prefetch to duplicate Jobs. Distinguish source artifact configuration, staging and serving configuration. Ensure bootstrap can complete before a component that depends on it exists; avoid circular dependencies.
- Give each mutable field a clear owner. Check whether Flux, Helm, an operator or an autoscaler manages replicas, PVCs, resources and lifecycle state. Global HelmRelease drift exclusions do not automatically apply to other reconcilers or custom resources. Avoid fighting another controller's intended mutations.
- For node-level or shared infrastructure changes, inspect the real upgrade/reboot tasks and scheduling behavior. Stage and verify before activation; retain a working rollback path. Do not assume a drain alone stops DaemonSets or pinned/tolerating workloads or that a reboot task preserves the cordon. Preserve quorum and storage availability, and test on a canary before broad rollout.
