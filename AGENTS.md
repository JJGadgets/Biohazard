# AGENTS.md

This is JJGadgets' homelab monorepo, covering all machines in the home infrastructure. The primary focus is the "biohazard" production Kubernetes cluster on Talos Linux, reconciled by Flux from this repo. There is no application code to build, lint, typecheck, or test — everything is Kubernetes YAML, Talos config, dotfiles, and OSTree build scripts. Verify Kubernetes changes with `flux-local` (pipx) or `kustomize build`, not a test suite.

This is a personal "production" environment used to explore security solutions and infrastructure patterns in a real-world setting. "Glorifying jank that *works*" is the operating philosophy.

## Start here

1. Find your task in the table below. Edit the file it names. Read only the docs it names.
2. Extend what exists. Do not make a new app, folder or Kustomization for something an existing template already owns. A feature for every Postgres cluster goes in the cluster template, not in a new app.
3. If the template you must extend looks broken or legacy, fix it in place or ask the user. Do not build a replacement next to it.
4. Before you commit, run `.agents/check.sh`. It must print `OK`. If it prints `FAIL`, do what the message says.

| Task | Edit | Read |
|------|------|------|
| Add an app | `task k8s:newapp APP=<app> IMAGENAME=<img> IMAGETAG=<tag>`, then `kube/deploy/apps/<app>/` | [`.agents/skills/new-app/SKILL.md`](.agents/skills/new-app/SKILL.md) |
| Give an app a Postgres database | an `<app>-db` Kustomization in `kube/deploy/apps/<app>/ks.yaml` | [`.agents/cnpg.md`](.agents/cnpg.md) |
| Change all Postgres clusters (backups, dumps, jobs, settings) | `kube/deploy/core/db/pg/clusters/template/` | [`.agents/cnpg.md`](.agents/cnpg.md) |
| Change one Postgres cluster | that cluster's `ks.yaml` (substitutions and patches only): `clusters/home/`, `clusters/default/`, `apps/authentik/` | [`.agents/cnpg.md`](.agents/cnpg.md) |
| Let an app reach a service, or be reached | a pod label in `kube/deploy/apps/<app>/app/hr.yaml`; list the labels with `.agents/check.sh labels` | [`.agents/networking.md`](.agents/networking.md) |
| Let many apps reach one service | one policy in the service's folder that selects a label, like `kube/deploy/apps/ntfy/app/netpol.yaml` | [`.agents/networking.md`](.agents/networking.md) |
| Give an app a backed-up volume | an `<app>-pvc` Kustomization on `kube/deploy/core/storage/volsync/template/` | [`.agents/storage.md`](.agents/storage.md) |
| Patch every HelmRelease or Kustomization | `kube/clusters/biohazard/flux/flux-repo.yaml` | [`.agents/flux.md`](.agents/flux.md) |
| Deploy or remove an app or component | `kube/clusters/biohazard/flux/kustomization.yaml` | [`.agents/flux.md`](.agents/flux.md) |

## Agent Rules

All agents must follow these rules:

1. Before writing any code, or when you are stuck, or when you are unable to troubleshoot, you are highly recommended to use web search and web fetch, check Kubesearch.dev, and check source code repositories like GitHub for relevant code or information, to research and understand anything and everything you are unsure of or have doubts about.

2. Always version control all changes with Git with semantic commits.

3. Always check for the latest versions of any software with web search and web fetch, and always use the latest versions.

4. Always pin all software versions, including adding digests/hashes.

5. Write the code yourself. Use subagents only to search or read, never to write files: a subagent does not see this file or the docs you read. Avoid parallelism with subagents.

6. Security should always be the first consideration.

7. Always write code adhering to secure coding practices.

8. Always security audit your work after completing for any potential security issues regardless of severity and fix them in a separate commit or change for clarity.

9. If vulnerable code has already been pushed to the Git remote (e.g. GitHub) and a release has been cut with the vulnerable commit, document the vulnerability clearly in a vulnerability disclosure format with the appropriate risk scoring (e.g. CVSS v3) and resultant severity. If the Git owner is "JJGadgets" or "ciel-shieru", publish the vulnerability documentation automatically in a forge issue (e.g. GitHub Issues, Forgejo Issues) and in the repo docs, else store it locally for user to manually publish.

10. Prefer YAML anchors where possible to keep manifests DRY.

11. Comments must be one-liners on the same line as the target line they apply to, and must follow ASD-STE100 standards.

12. Before implementing, inspect the current upstream baseline, the actual repository files, the relevant templates, comparable deployments, and shared infrastructure. Verify assumptions against the exact upstream version and its source, chart schema, CRDs, and runtime behavior where applicable. The current manifests take precedence over outdated examples.

13. Keep changes within the requested scope. Prefer native application or operator features, existing repository components, and declarative configuration. Do not introduce custom scripts, controllers, sidecars, shared infrastructure changes, or unrelated upgrades without a demonstrated need. Preserve existing behavior and tuning unless the task requires a change.

14. Verify the complete change against its intended upstream base, including rendered resources, controller ownership, runtime compatibility, security boundaries, and operational lifecycle where applicable. Do not equate successful rendering with successful deployment. See [`.agents/ci.md`](.agents/ci.md).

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
│   └── talos/                   # talhelper talconfig.yaml + Talos secrets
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
5. To find the label for a path, run `.agents/check.sh labels`. It lists every opt-in label and the policy file that defines it.
6. Intra-cluster traffic and traffic between pods does not need TLS encryption unless the user specifies otherwise. All cluster nodes are on a single flat L2 VLAN that contains only the cluster nodes. The network firewall filters traffic between the cluster and hosts outside it (due to the VLAN boundary), and Cilium-enforced netpols are the first line of defence for intra-cluster traffic, including pod-to-pod traffic.

## Conventions

- GitOps only: don't make imperative `kubectl apply` changes for ongoing state — everything lives in Git and is reconciled by Flux.
- `driftDetection.mode: warn` is set globally on HelmReleases; `/spec/replicas` is ignored so you can scale for debugging without Helm reverting it.
- Renovate ignorePaths: `**/archive/**`, `**/.archive/**`, `./.git`, `**/ignore/**` — do not reference `.archive/`.
- Commit signing is enabled (see `task gitconfig`).
- All network access is default-deny except explicit shared allowances; apps must opt into necessary paths using existing labels or narrowly scoped policies.
- Prefer defense-in-depth: user namespaces or gvisor/kata runtime isolation as appropriate + CiliumNetworkPolicy + Authentik auth + TLS hardening + security headers.
- App images are pinned with digests (`image.tag: version@sha256:...`); Renovate updates them.

## Detailed Topics

Detailed documentation is split across topic files under `.agents/`:

| File | Topic |
|------|-------|
| [`.agents/flux.md`](.agents/flux.md) | Multi-cluster setup, Flux labels, PostBuild substitution, secrets management |
| [`.agents/core-components.md`](.agents/core-components.md) | Kubernetes core components reference table |
| [`.agents/security.md`](.agents/security.md) | Security practices and defense-in-depth measures |
| [`.agents/storage.md`](.agents/storage.md) | Storage stack (Rook-Ceph, democratic-csi, VolSync, StorageClass guide) |
| [`.agents/networking.md`](.agents/networking.md) | Networking stack (Cilium, BIRD, Multus, Envoy Gateway, Cloudflare, Stunner) |
| [`.agents/monitoring.md`](.agents/monitoring.md) | Monitoring stack (KPS shell, VictoriaMetrics engine + converter, Alertmanager, Grafana, VictoriaLogs) |
| [`.agents/app-deployment.md`](.agents/app-deployment.md) | App deployment patterns, PVC/DB patterns, app examples |
| [`.agents/cnpg.md`](.agents/cnpg.md) | CNPG (CloudNativePG) Postgres for apps: shared vs dedicated cluster patterns |
| [`.agents/skills/new-app/SKILL.md`](.agents/skills/new-app/SKILL.md) | Step-by-step guide for adding a new app |
| [`.agents/ci.md`](.agents/ci.md) | CI/CD (GitHub Actions) |
| [`.agents/taskfiles.md`](.agents/taskfiles.md) | Taskfiles (go-task), common tasks, namespace aliases |
