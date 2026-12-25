# AGENTS.md

This is JJGadgets' homelab monorepo, covering all machines in the home infrastructure. The primary focus is the "biohazard" production Kubernetes cluster on Talos Linux, reconciled by Flux from this repo. There is no application code to build, lint, typecheck, or test — everything is Kubernetes YAML, Talos config, dotfiles, and OSTree build scripts. Verify Kubernetes changes with `flux-local` (pipx) or `kustomize build`, not a test suite.

This is a personal "production" environment used to explore security solutions and infrastructure patterns in a real-world setting.

Before making any changes or running anything, always refer to the additional documentation in [`.agents/`](.agents/) — it contains detailed topic-specific guides that expand on the summaries in this file.

## Agent Rules

All agents must follow these rules:

1. Before writing any code, or when you are stuck, or when you are unable to troubleshoot, you are highly recommended to use web search and web fetch, kubesearch, and check source code repositories like GitHub for relevant code or information, to research and understand anything and everything you are unsure of or have doubts about.
   - Kubesearch indexes HelmRelease/HelmApplication manifests and parsed Helm values crawled from public GitOps repositories, and is exposed through the toolhive MCP as tools prefixed `kubesearch_`. Call them directly through the MCP tool-calling interface; use the MCP's `find_tool` only to discover an unfamiliar tool or to get the full parameter schema for an advanced call.
   - Most operations: `kubesearch_search_releases` (query: substring of release name, chart name, or chart source URL) finds chart groups and release ids, then `kubesearch_get_release` (id) digests community configuration (`view: summary` returns common settings and example configs; `view: values` with `repo` and `value_paths` drills into a specific deployment's configuration; `view: deployments` lists the repos deploying the chart). `kubesearch_grep_values` greps Helm values keys/values across repos for a literal substring, and `kubesearch_search_images` reports container image repositories with observed, digest-pinned tags.
   - To read an indexed repo's stored manifests: `kubesearch_repo_clone` (indexed owner/repo) returns a handle and a curated file tree; `kubesearch_repo_list_files` and `kubesearch_repo_read_file` browse it; `kubesearch_repo_cleanup` releases the handle (unused handles expire after 30 minutes).
   - Full parameter semantics, workflow, and limits: [`.agents/kubesearch.md`](.agents/kubesearch.md).

2. Always version control all changes with Git with semantic commits.

3. Always check for the latest versions of any software with web search and web fetch, and always use the latest versions.

4. Always pin all software versions, including adding digests/hashes.

5. Always use subagents to build code.

6. Security should always be the first consideration.

7. Always write code adhering to secure coding practices.

8. Always security audit your work after completing for any potential security issues regardless of severity and fix them in a separate commit or change for clarity.

9. If vulnerable code has already been pushed to the Git remote (e.g. GitHub) and a release has been cut with the vulnerable commit, document the vulnerability clearly in a vulnerability disclosure format with the appropriate risk scoring (e.g. CVSS v3) and resultant severity. If the Git owner is "JJGadgets" or "ciel-shieru", publish the vulnerability documentation automatically in a forge issue (e.g. GitHub Issues, Forgejo Issues) and in the repo docs, else store it locally for user to manually publish.

10. Prefer YAML anchors where possible to keep manifests DRY.

11. Comments must be one-liners on the same line as the target line they apply to, and must follow ASD-STE100 standards.

12. Before implementing, inspect the current upstream baseline, the actual repository files, the relevant templates, comparable deployments, and shared infrastructure. Verify assumptions against the exact upstream version and its source, chart schema, CRDs, and runtime behavior where applicable. The current manifests take precedence over outdated examples. `kube/templates/test/` is the canonical structure for new apps: existing apps are reference and inspiration only, and where an existing app's structure differs from the template the template overrules it — any deviation requires explicit justification in the PR. The KS-namespace convention is part of the canonical structure: Flux resolves `postBuild.substituteFrom` references in the namespace of the referring Kustomization, so a Kustomization rendering app manifests (`spec.path` under `kube/deploy/apps/`) outside `flux-system` requires a `vars.yaml` provider syncing `biohazard-vars` into that namespace (app dir wired into `kustomization.yaml`, shared parent dir, or `_deps` tree), while a Kustomization in `flux-system` uses the cluster-wide `biohazard-vars`/`biohazard-secrets` directly. `task k8s:conformance` and the App Conformance CI workflow enforce this.

13. Keep changes within the requested scope. Prefer native application or operator features, existing repository components, and declarative configuration. Do not introduce custom scripts, controllers, sidecars, shared infrastructure changes, or unrelated upgrades without a demonstrated need. Preserve existing behavior and tuning unless the task requires a change.

14. Verify the complete change against its intended upstream base, including rendered resources, controller ownership, runtime compatibility, security boundaries, and operational lifecycle where applicable. Do not equate successful rendering with successful deployment. See [`.agents/ci.md`](.agents/ci.md).

15. Cluster-wide components define the defaults; do not add per-app opt-outs or overrides that duplicate or contradict them without a demonstrated need. Read the deployed component's actual configuration in this repo before deviating from it — e.g., Reloader runs with `autoReloadAll: true` (`kube/deploy/core/reloader/app/hr.yaml`), so app workloads need no `reloader.stakater.com/*` annotations for secret rotation (see `.agents/app-deployment.md`, "Secret rotation and Reloader"). Never copy an annotation or label pattern from an existing app without first understanding why it exists there (inspect that app's full secret layout and workload type); "harmless" is not a justification for deviating from the cluster default. When explaining or defending a configuration choice, cite only facts you verified against the repo, chart, or upstream source — never speculate about runtime behavior (e.g., secret-rotation churn) or cite precedent you have not checked.

16. Verify git state end-to-end before declaring any task, PR, or goal complete: the branch must have upstream tracking (push with `-u` or set it explicitly), and local HEAD must equal the remote branch and the PR head. A PR created from a branch without upstream tracking is an incomplete state — restore tracking and verify sync before closing out.

## Tooling

- `mise` installs all tools from `.mise.toml` (kubectl, flux, talosctl, helm, kustomize, yq, jq, op, etc.). Run `mise install` first.
- `task` (go-task) is the primary command interface. Root file is `Taskfile.dist.yaml`; per-domain includes live in `.taskfiles/`. Run `task` with no args to list all tasks. See [`.agents/taskfiles.md`](.agents/taskfiles.md) for common tasks and namespace aliases.
- A Python venv lives at `.venv` (created by mise).
- Files are named `*.dist.yaml` (committed); local overrides drop the `.dist` segment.

## Repo Layout

```
kube/
├── clusters/<cluster>/          # one dir per cluster, multi-cluster-ready
│   ├── flux/
│   │   ├── kustomization.yaml   # MASTER list of everything deployed to that cluster
│   │   ├── flux-repo.yaml       # GitRepository + root Kustomization with global patches
│   │   └── externalsecret.yaml
│   ├── config/                  # cluster vars + ExternalSecret manifests
│   └── talos/                   # minijinja multi-doc templates + node patches + schematics (Talos 1.14+)
├── deploy/
│   ├── core/                    # cluster-essential components
│   └── apps/<name>/             # one dir per app
├── repos/flux/                  # HelmRepository / OCIRepository sources
└── templates/test/              # scaffold template for new apps
.taskfiles/                      # go-task includes per domain
.renovaterc.json5 + .renovate/    # Renovate config and presets
ostree/                          # rpm-ostree host image build (outside k8s)
dots/                            # dotfiles (k9s, nvim, starship, etc.)
```

## Multi-Cluster

The repo is structured for multi-cluster. Each cluster gets its own `kube/clusters/<name>/` directory with its own `flux/kustomization.yaml` (master list) and `flux/flux-repo.yaml` (global patches). Currently only `biohazard` is active. See [`.agents/flux.md`](.agents/flux.md) for full details on multi-cluster setup, Flux labels, PostBuild substitution, and secrets management.

Key files:
- `kube/clusters/biohazard/flux/kustomization.yaml` — **the master kustomization**: the single list of every core component and app deployed to the cluster. Adding/removing an app requires editing this file.
- `kube/clusters/biohazard/flux/flux-repo.yaml` — root GitRepository + Kustomization containing **global patches** applied to all matching Kustomizations/HelmReleases via labelSelectors. Do not duplicate these patches per-app.
- `kube/deploy/apps/kustomization.yaml` — only declares the shared `apps` Namespace; individual apps are wired in via the master kustomization above.

## Security (always first consideration)

Security is the top priority in this repo. Key principles (non-exhaustive) include defense in depth, least privilege, default deny, zero trust, encryption at trust boundaries, secret hygiene, attack surface minimization, secure by default, and supply chain & vulnerability management. Security posture should always be continuously improved and adaptable to both old and emerging threats.

See [`.agents/security.md`](.agents/security.md) for full principles explanation and concrete implementation details.

## Network Policies

1. Core netpols in the Cilium folder must always remain generalized. Do not tailor them to a specific app unless the user explicitly specifies otherwise or there is a strongly justifiable reason.
2. Netpols must be as simple as possible for maintainability. Prefer label-based netpols where possible; for most apps, label-based netpols are sufficient. If an app's namespace has multiple deployments or pods, a single netpol allowing all traffic within that namespace is sufficient.
3. Label-based netpols use pod labels to opt into a netpol: a one-line change per label. The netpol exists on only one side (generally the destination side) instead of requiring paired changes to both source-side and destination-side netpols, which gets lengthy and tedious to maintain.
4. Core components and core services are more likely to require app-specific netpols. If more than 2 apps access a given core component or core service, convert its netpols from paired app-side and core-side changes into a label-based netpol that exists only on the core component's side (with a clusterwide netpol if necessary). Any app in the cluster can opt in by adding the appropriate pod label.
5. Intra-cluster traffic and traffic between pods does not need TLS encryption unless the user specifies otherwise. All cluster nodes are on a single flat L2 VLAN that contains only the cluster nodes. The network firewall filters traffic between the cluster and hosts outside it (due to the VLAN boundary), and Cilium-enforced netpols are the first line of defence for intra-cluster traffic, including pod-to-pod traffic.

## Conventions

- GitOps only: don't make imperative `kubectl apply` changes for ongoing state — everything lives in Git and is reconciled by Flux.
- `driftDetection.mode: warn` is set globally on HelmReleases; `/spec/replicas` is ignored so you can scale for debugging without Helm reverting it.
- Renovate ignorePaths: `**/archive/**`, `**/.archive/**`, `**/**.sops.**`, `./.git`, `**/ignore/**` — do not reference `.archive/`.
- Commit signing is enabled (see `task gitconfig`).
- All network access is default-deny except explicit shared allowances; apps must opt into necessary paths using existing labels or narrowly scoped policies.
- Prefer defense-in-depth: user namespaces or gvisor/kata runtime isolation as appropriate + CiliumNetworkPolicy + Authentik auth + TLS hardening + security headers.
- App images are pinned with digests (`image.tag: version@sha256:...`); Renovate updates them.
- New apps follow `kube/templates/test/` (rule 12); app-rendering Kustomizations outside `flux-system` require a `vars.yaml` vars provider for their namespace — enforced by `task k8s:conformance` and the App Conformance CI workflow.
- Secret rotation: the cluster Reloader runs with `autoReloadAll: true` and app namespaces are not ignored, so a Secret change rolls the workloads that consume it — apps rely on this default and add no Reloader annotations. Opt out (`auto: "false"` + explicit reload list) only with a demonstrated need, e.g., unrelated Secrets in the namespace or filesystem-mounted Secrets that kubelet live-reloads (code-server's opt-out exists for exactly this reason). See `.agents/app-deployment.md`.
- Push feature branches with `-u` so the branch tracks its remote; before declaring completion, confirm the tracking ref is in sync and the PR head matches local HEAD (rules 2 and 16). See `.agents/ci.md`.
- When asking the user to decide, present non-exclusive options as non-exclusive, and recommendations must not narrow the requested scope. If a decision-critical question goes unanswered, proceed only with reversible, documented defaults and flag them prominently; keep irreversible or breaking steps as explicit user actions instead of silent defaults.

## Detailed Topics

Detailed documentation is split across topic files under `.agents/`:

| File | Topic |
|------|-------|
| [`.agents/flux.md`](.agents/flux.md) | Multi-cluster setup, Flux labels, PostBuild substitution, secrets management |
| [`.agents/FLATE.md`](.agents/FLATE.md) | Offline Flux rendering and diffing via flate (no cluster/CLI dependencies) |
| [`.agents/core-components.md`](.agents/core-components.md) | Kubernetes core components reference table |
| [`.agents/security.md`](.agents/security.md) | Security practices and defense-in-depth measures |
| [`.agents/storage.md`](.agents/storage.md) | Storage stack (Rook-Ceph, democratic-csi, VolSync, StorageClass guide) |
| [`.agents/networking.md`](.agents/networking.md) | Networking stack (Cilium, BIRD, Multus, Envoy Gateway, Cloudflare, Stunner) |
| [`.agents/monitoring.md`](.agents/monitoring.md) | Monitoring stack (KPS shell, VictoriaMetrics engine + converter, Alertmanager, Grafana, VictoriaLogs) |
| [`.agents/app-deployment.md`](.agents/app-deployment.md) | App deployment patterns, PVC/DB patterns, app examples |
| [`.agents/cnpg.md`](.agents/cnpg.md) | CNPG (CloudNativePG) Postgres for apps: shared vs dedicated cluster patterns |
| [`.agents/kubesearch.md`](.agents/kubesearch.md) | Kubesearch via ToolHive MCP: community Helm values, images, and repo manifest research |
| [`.agents/skills/new-app/SKILL.md`](.agents/skills/new-app/SKILL.md) | Step-by-step guide for adding a new app |
| [`.agents/ci.md`](.agents/ci.md) | CI/CD (GitHub Actions) |
| [`.agents/taskfiles.md`](.agents/taskfiles.md) | Taskfiles (go-task), common tasks, namespace aliases |
