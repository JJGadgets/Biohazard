---
name: new-app
description: >
  Deploy a new application into the Biohazard Kubernetes cluster using Flux GitOps. Use when adding, installing, scaffolding, migrating, or integrating an application, Helm chart, operator, or service into this repository.
---

# Deploy a New Application

## Mandatory prerequisites

All paths below are relative to the repository root.

Before implementing anything:

1. Read and follow `AGENTS.md`.
2. Read `.agents/app-deployment.md` in full.
3. Read `.agents/security.md`, `.agents/flux.md`, and `.agents/ci.md` in full.
4. Read the applicable topic documentation:
   - Storage, databases, S3, backups: `.agents/storage.md`
   - Networking and ingress: `.agents/networking.md`
   - Shared infrastructure: `.agents/core-components.md`
   - Monitoring: `.agents/monitoring.md`
5. Inspect the current `kube/templates/test/` scaffold and comparable active deployments. The scaffold is canonical: comparable deployments are reference/inspiration only — where they differ from the scaffold, the scaffold overrules (AGENTS.md rule 12).

Do not proceed to implementation until the mandatory references have been read.

## Deployment workflow

# Adding a New App

0. **Research first.** Before scaffolding, read and analyze the app's official documentation for its "container" or "Docker" deployment and configuration methods — look for supported environment variables, config file paths and formats, volumes/mounts, exposed ports, and required runtime privileges. Also search [kubesearch.dev](https://kubesearch.dev) for the app to find how other Kubernetes homelab users have deployed and configured it, and reference their patterns where appropriate. Kubesearch is exposed through the toolhive MCP as tools prefixed `kubesearch_`: `kubesearch_search_releases` (query: app name) finds chart groups and release ids, `kubesearch_get_release` digests community configuration (`view: summary` returns common settings and example configs; `view: values` with `repo` and `value_paths` drills into a specific deployment; `view: deployments` lists the repos deploying the chart), `kubesearch_grep_values` greps Helm values keys/values across repos for a literal substring, `kubesearch_search_images` reports container image repositories with observed, digest-pinned tags, and `kubesearch_repo_clone` + `kubesearch_repo_list_files` + `kubesearch_repo_read_file` read an indexed repo's stored manifests (`kubesearch_repo_cleanup` releases the handle). Call these directly through the MCP tool-calling interface; use the MCP's `find_tool` only to discover an unfamiliar tool or to get the full parameter schema for an advanced call. Full details: `.agents/kubesearch.md`. Prefer configuration via environment variables over config files where the app supports both. Inspect the exact image version's entrypoint, default UID/GID, writable paths, health endpoints, and configuration precedence. Check the current scaffold and multiple comparable active deployments before writing manifests.

1. Read the current files under `kube/templates/test/`, including the chart source and Kustomizations. Match the actual chart version and schema (the scaffold's schema comment can lag behind its chart source). Remove unused example fields, components, secrets, mounts, labels and comments. Do not delete or restructure scaffold files — including `vars.yaml` and its `kustomization.yaml` wiring — without explicit justification in the PR: app-rendering Kustomizations outside `flux-system` require a `vars.yaml` provider for their namespace (Flux resolves `postBuild.substituteFrom` in the referring Kustomization's namespace). Use `task k8s:newapp APP=<name> IMAGENAME=<img> IMAGETAG=<tag>` — the task automatically copies `kube/templates/test/` to `kube/deploy/apps/<name>/`, substituting `APPNAME`/`IMAGENAME`/`IMAGETAG`.
2. Configure the app via env vars or config file. For config files, place them in `./kube/deploy/apps/<app>/app/config/` and add a `configMapGenerator` with `disableNameSuffixHash: true` in `./kube/deploy/apps/<app>/app/config/kustomization.yaml`, then mount the config files in the containers that need them.
3. If the app requires secrets, add them via `envFrom` (referencing a Secret named `<app>-secrets`) and edit `es.yaml` accordingly (ExternalSecret pulling from 1Password key `<app> - ${CLUSTER_NAME}`). Do not add `reloader.stakater.com/*` annotations — the cluster Reloader runs with `autoReloadAll: true`, so the pod rolls automatically when `<app>-secrets` rotates; opt out only with a demonstrated need (see `.agents/app-deployment.md`, "Secret rotation and Reloader").
4. Edit the generated files: set pod labels for netpol/ingress/auth opt-in, runtimeClassName, securityContext UID/GID, persistence (create `<app>-pvc` Kustomization for VolSync-backed PVC or inline PVC for misc), route (internal/external Gateway refs), service (LB if non-HTTP ports), optionally DB Kustomization.
5. Add the app path to `kube/clusters/biohazard/flux/kustomization.yaml`.
6. Identify only the required 1Password entries for secrets and vars, matching the keys referenced in `es.yaml` and `vars.yaml`. Do not create unnecessary secret resources.
7. Validate the rendered application and cluster composition using the checks in [ci.md](ci.md), including `task k8s:conformance` (also enforced in CI via the App Conformance workflow). Commit and push to the requested branch. Flux reconciles changes only after they reach the configured source; Renovate tracks supported image/chart references.
