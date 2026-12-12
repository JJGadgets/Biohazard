---
paths:
  - "kube/**"
---

# Flux reconciliation

For deployment changes, follow the active cluster's `flux/kustomization.yaml` through `flux-repo.yaml` patches, app Kustomizations and Helm values. Trace each changed substitution to a consumer and each changed patch to its intended rendered targets. Check all consumers of shared templates.

Compare what the controllers will create, update and remove. Check renamed resources, pruning, dependency order and recovery on a fresh cluster. Identify the controller responsible for replicas and PVCs. HelmRelease drift exclusions do not stop Flux from applying an explicit replica count on an operator's custom resource.

Check the resulting Pods, including operator-generated Jobs, against the target nodes' devices, taints, storage topology and available resources. Where a decision depends on live state, name the missing observation rather than inferring it from a successful render.
