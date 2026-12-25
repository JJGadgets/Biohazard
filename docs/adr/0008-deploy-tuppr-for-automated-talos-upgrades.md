# ADR-0008: Deploy tuppr for Automated, Health-Gated Talos Upgrades

## Status

Accepted

## Date

2026-12-20

## Deciders

Repo owner (JJGadgets / jj) issued the objective via the task objective: "Deploy tuppr for automated talos upgrades based on talos upgrade taskfile task." The agent documented the decision for traceability. Owner-decision items (the target Talos/Kubernetes upgrade version(s), whether KubernetesUpgrade is also deployed, whether notification (apprise) and Alertmanager silencing are wired, whether `task talos:upgrade` is kept or deprecated once tuppr is proven) are recorded as pending in Follow-Ups and do not affect the controller-deployment decisions recorded here.

## Context

The biohazard cluster is a Talos Linux Kubernetes cluster reconciled by Flux from this repo (AGENTS.md "Repo Layout", "Conventions"). It has four nodes: control planes ange, charlotte, and chise (`kube/clusters/biohazard/talos/talconfig.yaml:51,132,140`) and worker dorothy (`talconfig.yaml:154`, `controlPlane: false` at :156). The cluster pins `talosVersion: v1.13.14` and `kubernetesVersion: v1.35.4` (`talconfig.yaml:4-5`).

Node upgrades are today fully manual. `task talos:upgrade` (`.taskfiles/talos/Taskfile.dist.yaml:80-95`) runs an imperative per-node sequence: `kubectl drain` (with a `rook_cluster!=rook-ceph` pod-selector protecting Ceph pods, :91), `sleep 60` (:92), `talosctl upgrade --reboot-mode powercycle` against a talhelper-generated installer image (`task t:run ... genurl installer ... --secure-boot --version`, :93), `kubectl uncordon` (:94), then `kubectl wait` for every `cephcluster` to reach `HEALTH_OK` (:95). The sequence itself is sound, but it is operator-driven: a human runs it per node, nothing validates the target version at admission, the upgrade ordering (including the Talos sequential-upgrade-path rules) is human knowledge, and there is no declarative record of upgrade state. The repo's former automation, system-upgrade-controller (SUC), has been removed; `kube/clusters/biohazard/flux/kustomization.yaml:76-77` still carries two commented-out entries pointing at a directory that no longer exists. There is currently no active node-upgrade automation in the cluster.

tuppr (home-operations) is a maintained Kubernetes controller for automated, orchestrated Talos Linux and Kubernetes upgrades (API group `tuppr.home-operations.com/v1alpha1`; CRDs `TalosUpgrade` and `KubernetesUpgrade`). It replaces the manual taskfile flow with a declarative, health-gated, GitOps-friendly rollout that drives each node from a healthy node and never self-upgrades the node it runs on. Verified upstream facts (confirmed 2026-12-20 during the planning phase against the repo files, the upstream tuppr chart 0.5.16, ghcr.io, and kubesearch release `df1645de919dfab3`; see Links):

1. **Chart and image.** The latest tuppr chart is `oci://ghcr.io/home-operations/charts/tuppr` version 0.5.16 (GitHub release 0.5.16, published 2026-12-02). The controller image is `ghcr.io/home-operations/tuppr:0.5.16` with multi-arch index digest `sha256:f7126e38f49a6e66bcf2d41e2298a02ad6993f9207544d882d4bcf1458c95861` (verified live via the ghcr.io docker-content-digest API). kubesearch shows 71 community deployments of the chart, all previously on chart 0.5.14.
2. **Talos API access is per-node machine config.** tuppr must reach the Talos API (ports 50000/50001) on every node it upgrades. Access is granted per node by `machine.features.kubernetesTalosAPIAccess` in the Talos machine config, authorized per Kubernetes namespace via `allowedKubernetesNamespaces`. In this repo that feature was defined by the `&talosAPI` anchor under `controlPlane.patches` at decision time (pre-change `talconfig.yaml:609-621`): `enabled: true`, `allowedRoles: [os:admin, os:operator]`, `allowedKubernetesNamespaces: [system-upgrade-controller, talos-backup, code-server, talosctl-image-pull-agent]`; the anchor now sits in the top-level `patches` list (`talconfig.yaml:534-547`, Decision item 3). talhelper semantics (verified against budimanjojo/talhelper `pkg/config/config.go` + `nodeconfigs.go`): top-level `patches` apply to ALL nodes, `controlPlane.patches` to control planes only, `worker.patches` to workers only. ange/charlotte/chise are `controlPlane: true`; dorothy is `controlPlane: false` (`talconfig.yaml:156`). So `kubernetesTalosAPIAccess` is TODAY enabled ONLY on the three control planes, NOT on worker dorothy.
3. **talosconfig Secret is Talos-generated.** For each upgrade target, tuppr mounts a Talos-generated `<name>-talosconfig` Secret. Talos creates that Secret once `kubernetesTalosAPIAccess` is enabled for tuppr's namespace; the tuppr chart cannot create or annotate it.
4. **Version choice is external.** tuppr does not choose target versions and does not enforce Talos's sequential upgrade path (upstream docs `/versioning/`). Choosing the target version(s) remains an owner decision.
5. **Admission webhook.** The chart's webhook (port 9443) validates `TalosUpgrade`/`KubernetesUpgrade` CRs at admission and rejects an unsafe Talos jump or an unsupported Kubernetes pairing BEFORE any node is drained.
6. **Default RBAC is broad.** The chart's default `rbac.healthCheckRules` is `apiGroups ["*"]`, `resources ["*"]`, `verbs [get,list,watch]` — read access to every resource cluster-wide, including Secrets. The configured `healthChecks` determine which rules are actually needed.
7. **Job pod labels are global.** Upgrade Job pods are created by the controller; their labels come from a single `controller.jobPodLabels` value (they cannot differ per Job type), and the controller refuses to start if those labels collide with reserved keys tuppr/Kubernetes set on Job pods.
8. **Chart security defaults.** The chart runs the controller as uid/gid 65532 non-root, drops ALL capabilities, sets `readOnlyRootFilesystem: true`, and seccomp `RuntimeDefault` — matching `.agents/security.md`.

Monitoring context (`.agents/monitoring.md`): the cluster runs the VictoriaMetrics engine (VMSingle + VMAgent + VMAlert + VictoriaLogs); kube-prometheus-stack is a shell with Prometheus at 0 replicas; the VM operator converter turns standard `monitoring.coreos.com` objects into VM CRs, and vmagent/vmalert run `selectAllByDefault`. There is no grafana-operator or `GrafanaDashboard` CR anywhere in this repo; dashboards are delivered through the kube-prometheus-stack Grafana SIDECAR ConfigMap mechanism (label `grafana_dashboard: "1"`, folder annotation `grafana_folder`, already used by e.g. `kube/deploy/core/storage/rook-ceph/app/dashboards/`).

## Decision Drivers

- Owner objective: automated Talos upgrades based on the existing `task talos:upgrade` flow, replacing it with declarative automation.
- tuppr is cluster-essential node-upgrade infrastructure and the successor to the removed system-upgrade-controller, so it belongs with the core operators under `kube/deploy/core/` and renders through a Kustomization in the `flux-system` namespace.
- Security first (AGENTS.md rules 5-8): admission-time validation of upgrade CRs before any drain; least-privilege RBAC narrowed to what health checks actually read; non-root hardened pod; default-deny network posture preserved via existing label-based netpols.
- Hard prerequisite: `kubernetesTalosAPIAccess` must exist on EVERY node (including worker dorothy) or tuppr cannot reach the Talos API to upgrade it.
- Repo conventions: digest-pinned images with Renovate (AGENTS.md rules 3-4); generalized label-based netpols (Network Policies rules 1-3); canonical scaffold deviations require explicit justification (rule 12); cluster-wide defaults are not duplicated per-app (rule 15); security audit after implementation (rule 7).
- Scope discipline: ship the controller first, with no active upgrade; version choice and any actual upgrade stay explicit owner/ops actions; the manual taskfile remains the fallback until tuppr is proven.
- Reversibility: `git revert` must restore the previous state cleanly; no irreversible steps in the GitOps change itself.

## Scope

In scope: deploying the tuppr controller as a new core component (`kube/deploy/core/tuppr/`); its dedicated `system-upgrade` namespace; the required Talos machine-config change (moving the `&talosAPI` anchor from `controlPlane.patches` to top-level `patches` and adding `system-upgrade` to `allowedKubernetesNamespaces`); the Reloader `ignoreNamespaces` edit; monitoring, netpol-label, and security-context wiring in the HelmRelease values; master kustomization and `.agents/core-components.md` documentation wiring; offline validation.

Out of scope: any active `TalosUpgrade`/`KubernetesUpgrade` CR (not even a placeholder-version one); selection of target upgrade version(s); notification (apprise) wiring; Alertmanager auto-silencing; deprecation or removal of `task talos:upgrade`; cleanup of the obsolete `allowedKubernetesNamespaces` entries (`system-upgrade-controller`, dangling `talos-backup`); the actual out-of-band Talos machine-config re-apply (a user/ops action — this ADR records the required manifest change and the ordering constraint, not the execution); runtime verification against a live cluster.

## Considered Options

1. Status quo: keep `task talos:upgrade` as the only upgrade path.
2. Re-introduce system-upgrade-controller (the repo's former automation).
3. Deploy tuppr as an app via the `task k8s:newapp` scaffold under `kube/deploy/apps/`.
4. Deploy tuppr as a core operator under `kube/deploy/core/tuppr/`, controller-first with no active upgrade CRs, with the `kubernetesTalosAPIAccess` prerequisite moved to all nodes. **(Chosen.)**

## Decision

We will deploy tuppr as a core cluster component under `kube/deploy/core/tuppr/`, reconciled by Flux through a Kustomization in the `flux-system` namespace, with the controller-only posture: no active upgrade CR ships with the initial deploy. The manual `task talos:upgrade` remains the fallback until tuppr is proven.

**1. Placement and structure — core operator pattern, not the app scaffold.** New directory `kube/deploy/core/tuppr/` hand-built following the core-operator pattern: `kustomization.yaml` + `ns.yaml` + `ks.yaml` + `app/chart.yaml` + `app/hr.yaml` (the reloader/spegel/core-operator shape), NOT scaffolded with `task k8s:newapp` (which copies the `kube/templates/test/` app-template app scaffold into `kube/deploy/apps/`). This is a deliberate, justified deviation from the canonical app scaffold (AGENTS.md rule 12): the scaffold governs new *apps*; tuppr is core infrastructure that ships its own upstream OCI chart, not the bjw-s app-template. Core operators render via a Kustomization in the `flux-system` namespace, so they use the cluster-wide `biohazard-vars` directly and are exempt from the app-conformance vars.yaml rule — `.github/scripts/check-app-conformance.py` only scans `spec.path` values under `kube/deploy/apps/` (`renders_app_tree`, :149-154). tuppr's `ks.yaml` follows the reloader precedent (`kube/deploy/core/reloader/ks.yaml`: Kustomization in the `flux-system` namespace, `spec.path: ./kube/deploy/core/tuppr/app`).

**2. Namespace = `system-upgrade`, with two reconciliation edits.** tuppr runs in a dedicated `system-upgrade` namespace (tuppr docs + community convention: billimek/k8s-gitops, larivierec/home-cluster, Darkflame72/home-ops). The obsolete `system-upgrade-controller` namespace name is NOT reused. Two edits are required so the rest of the cluster treats the namespace consistently:

- (a) Add `system-upgrade` to `allowedKubernetesNamespaces` in the talconfig `&talosAPI` patch (see item 3) so Talos generates the `<name>-talosconfig` Secret for tuppr.
- (b) Add `system-upgrade` to Reloader's `ignoreNamespaces` (`kube/deploy/core/reloader/app/hr.yaml:21`, which already ignores the obsolete `system-upgrade-controller`). Reloader runs `autoReloadAll: true` (`hr.yaml:20`); the chart cannot annotate the Talos-generated talosconfig Secret (Talos, not the chart, creates it), so a Secret change would otherwise roll the controller and could drop leader election mid-upgrade. Namespace exclusion is the clean fit.

**3. HARD PREREQUISITE — Talos machine config change (`talconfig.yaml`).** Move the `&talosAPI` anchor from `controlPlane.patches` (pre-change `talconfig.yaml:609-621`; anchor now at `talconfig.yaml:534-547`) to the top-level `patches` list (:250), so it applies to ALL nodes, and add `system-upgrade` to its `allowedKubernetesNamespaces`. Verified against talhelper source: top-level `patches` apply to all nodes; `controlPlane.patches` to control planes only; `worker.patches` to workers only. Today the feature is enabled only on the three control planes; worker dorothy lacks it, and tuppr must reach the Talos API on EVERY node to upgrade it. This is a behavior change: dorothy gains `kubernetesTalosAPIAccess` for the listed namespaces (it also fixes `talosctl-image-pull-agent`, a DaemonSet that runs on all nodes). The manifest change requires an operational re-apply OUTSIDE GitOps (`talhelper genconfig` + `talosctl apply-config` per node; canary dorothy first, then control planes one at a time to preserve etcd quorum; `kubernetesTalosAPIAccess` may need a reboot — verify). This re-apply is a user/ops action, NOT executed by the GitOps change. Ordering constraint: apply the prerequisite before or together with the chart deploy, else the tuppr pod stays `ContainerCreating` until Talos generates the talosconfig Secret.

**4. Version pinning.** The chart version is pinned via the OCIRepository ref tag in `app/chart.yaml` (`oci://ghcr.io/home-operations/charts/tuppr`, tag `0.5.16`) — tag-only like every other OCIRepository in this repo, because digest-pinning OCIRepository refs is blocked upstream on renovate#29768; Renovate's built-in flux manager tracks that tag. The controller image digest lives in the chart, not the HelmRelease: the chart's `values.yaml` sets `image.digest: sha256:f7126e38f49a6e66bcf2d41e2298a02ad6993f9207544d882d4bcf1458c95861` for `ghcr.io/home-operations/tuppr` (multi-arch index digest, verified live via ghcr.io docker-content-digest), and the chart's `tuppr.image` helper renders `repository@digest` when `image.digest` is set (ignoring `image.tag`). `app/hr.yaml` deliberately sets NO `image.*` override — an explicit `image.digest`/`image.tag` override would shadow the chart's baked digest and pin a stale image when the chart is upgraded. A chart bump carries the matching new image digest, so the pin cannot go stale; digest-pinning is preserved per AGENTS.md rules 3-4.

**5. Monitoring — VictoriaMetrics engine wiring.** Enable `monitoring.serviceMonitor` (converted by the VM operator to `VMServiceScrape`, scraped by VMAgent), `monitoring.prometheusRule` (-> `VMRule`, evaluated by VMAlert -> Alertmanager), and `monitoring.dashboards` via the kube-prometheus-stack Grafana SIDECAR ConfigMap (label `grafana_dashboard: "1"`, folder annotation `grafana_folder`; set `annotations.grafana_folder: "System"`). Do NOT enable `grafanaOperator` — no grafana-operator/`GrafanaDashboard` exists anywhere in this repo. Add pod label `prom.home.arpa/kps: allow` so VMAgent may scrape (the victoria netpol pair `victoria-egress-labelled`/ingress-labelled in `kube/deploy/core/monitoring/victoria/cluster/netpol.yaml` already keys on `egress.home.arpa/kps` / `prom.home.arpa/kps`).

**6. NetworkPolicy — existing generalized label policies, no new core netpol.** Per AGENTS.md Network Policy rules 1-3, no new or app-tailored netpol is created; tuppr opts into the existing label-based policies in `kube/deploy/core/_networking/cilium/netpols/`. Controller pod labels: `egress.home.arpa/apiserver: allow` (K8s API, `labelled-allow-egress.yaml:22`), `egress.home.arpa/talos: allow` (Talos API :50000/:50001 on every node, `labelled-allow-egress.yaml:53`), `prom.home.arpa/kps: allow` (scrape), and `ingress.home.arpa/apiserver: allow` (kube-apiserver -> tuppr webhook :9443, `labelled-allow-ingress.yaml:66`). Upgrade Job pods get `controller.jobPodLabels: egress.home.arpa/talos: allow + egress.home.arpa/apiserver: allow` — `jobPodLabels` cannot differ per Job type, so both labels go on both Talos and Kubernetes upgrade Jobs; reserved keys tuppr/Kubernetes set on Job pods must be avoided or the controller refuses to start. The VMAgent scrape path is already covered by the victoria-egress/ingress-labelled policies. No new/tailored netpol.

**7. Security posture.** Keep the admission webhook enabled (`webhook.enabled: true`, port 9443, `failurePolicy: Fail`) — it validates `TalosUpgrade`/`KubernetesUpgrade` at admission and rejects an unsafe Talos jump or unsupported Kubernetes pairing BEFORE any node is drained. NARROW the chart's broad default `rbac.healthCheckRules` (`apiGroups ["*"]`, `resources ["*"]`, `verbs [get,list,watch]` — reads every resource cluster-wide including Secrets) to only the kinds the configured health checks read (e.g. `ceph.rook.io/cephclusters` for the Ceph `HEALTH_OK` gate that mirrors the taskfile's ceph wait). The controller runs as uid/gid 65532 non-root, drops ALL capabilities, `readOnlyRootFilesystem`, seccomp `RuntimeDefault` (chart defaults already match `.agents/security.md`). Namespace gets the `restricted` Pod Security Admission level. The talosconfig Secret is Talos-generated and mounted read-only. The metrics port :8081 is ClusterIP-only (restricted via netpol, not disabled). `automountServiceAccountToken: true` is required — the controller talks to the Kubernetes API. A security audit follows implementation (AGENTS.md rule 7), with fixes in a separate commit.

**8. Upgrade CRs — controller-first, no active upgrade.** Deploy the controller with NO active upgrade CR. The `TalosUpgrade` CR target version is a USER decision: tuppr does not choose versions and does not enforce Talos's sequential upgrade path (upstream docs `/versioning/`); the cluster is currently talosVersion `v1.13.14` / kubernetesVersion `v1.35.4` (`talconfig.yaml:4-5`). Do NOT ship an active — or even placeholder-version — upgrade CR in the initial deploy; document how to create the `TalosUpgrade` CR (suspended, or with an explicit user-chosen target version) as a deliberate follow-up act. `KubernetesUpgrade` is an optional follow-up (the taskfile only automates Talos). Keep `task talos:upgrade` as the manual fallback until tuppr is proven; deprecating it is a separate decision.

**9. Notification (apprise) and Alertmanager silences — OFF initially.** Both default off in the chart. Wire them only if the owner wants upgrade notifications or auto-silencing during upgrades (would need a 1Password secret, an `es.yaml`, and egress labels). Left off for scope; recorded as a follow-up option.

**10. Master kustomization and docs wiring.** Add `- ../../../deploy/core/tuppr/` to `kube/clusters/biohazard/flux/kustomization.yaml` in the core section (near the commented SUC entries at :76-77 / after reloader at :75). Documentation: add a row to `.agents/core-components.md`; optionally note the change in `.agents/monitoring.md` and `.agents/taskfiles.md`.

**11. Validation is OFFLINE only.** No cluster access is available for this change (and `mise exec` is sandbox-blocked, so binaries are called by absolute path). Validation gates: `task k8s:conformance` (`python3 .github/scripts/check-app-conformance.py`), `kustomize build`, `helm template`, flate offline Flux render, yq/jq lint, and a Renovate compatibility check. Do NOT claim runtime success from offline rendering (`.agents/ci.md`: "Do not claim a successful runtime deployment from offline rendering"). Runtime checks — controller Ready, talosconfig Secret generated, webhook serving, canary upgrade — require a cluster and are follow-ups.

## Rationale

- The owner objective names the target: automated Talos upgrades modeled on the `task talos:upgrade` flow. tuppr reproduces exactly that flow declaratively (drain -> upgrade with reboot -> uncordon -> health gate), keeps the Ceph `HEALTH_OK` gate as a health check, and adds what the manual flow cannot: admission-time validation, per-node health gating, no self-upgrade of the running node, and declarative state.
- Core placement matches reality: tuppr is the successor to the removed SUC (the commented-out flux entries at `kube/clusters/biohazard/flux/kustomization.yaml:76-77` point at a now-absent directory), it is cluster-essential infrastructure, and every other core operator (reloader, spegel, fstrim, external-secrets, cert-manager, rook-ceph, volsync, keda, CNPG) follows the same `kube/deploy/core/` + flux-system Kustomization pattern.
- Hand-building instead of `task k8s:newapp` is justified under AGENTS.md rule 12: the scaffold governs new *apps* in `kube/deploy/apps/` and assumes the bjw-s app-template; tuppr ships its own upstream OCI chart and is core infrastructure. The app-conformance vars.yaml rule does not apply because core Kustomizations render in `flux-system` and use the cluster-wide `biohazard-vars`.
- The dedicated `system-upgrade` namespace follows tuppr's docs and community convention, and the two reconciliation edits (talconfig `allowedKubernetesNamespaces`, Reloader `ignoreNamespaces`) keep the cluster's existing defaults coherent: Reloader's `autoReloadAll: true` (AGENTS.md rule 15) would otherwise roll the controller whenever Talos regenerates the talosconfig Secret — a mid-upgrade leader-election risk the chart cannot solve by annotation because Talos, not the chart, owns that Secret.
- Moving `&talosAPI` to top-level patches is forced by a verified fact, not preference: tuppr must reach the Talos API on every node, and dorothy (worker) has no `kubernetesTalosAPIAccess` today. The move also repairs the pre-existing gap for `talosctl-image-pull-agent`. The out-of-band re-apply, canary ordering (dorothy first, then CPs one at a time for etcd quorum), and possible reboot requirement are recorded as an ops action with an explicit ordering constraint against the chart deploy.
- Monitoring wiring follows the cluster's actual engine (VictoriaMetrics + converter, `.agents/monitoring.md`): standard `monitoring.coreos.com` objects are the portable, converter-friendly form; grafanaOperator is rejected because it does not exist in this repo and the Grafana SIDECAR ConfigMap path is the established dashboard mechanism.
- No new netpol: AGENTS.md Network Policy rules 1-3 keep core policies generalized and label-based; the four controller labels and two Job pod labels opt into policies that already exist, and the VMAgent scrape path is already covered.
- Security: keeping the webhook with `failurePolicy: Fail` is the strongest guard (unsafe jumps are rejected before any drain); narrowing `healthCheckRules` from `*/*` to the kinds the health checks read removes cluster-wide Secret read access the controller does not need; the remaining hardening (non-root uid 65532, drop ALL caps, read-only rootfs, seccomp RuntimeDefault, PSA restricted, ClusterIP-only metrics) matches the chart defaults and `.agents/security.md`. The security audit still follows implementation as a separate commit (AGENTS.md rules 7-8).
- Controller-first with no active CR respects the owner-decision boundary: tuppr does not choose versions and does not enforce the Talos sequential upgrade path, so shipping even a placeholder CR would encode a version decision that belongs to the owner. The manual taskfile stays as the fallback until tuppr is proven in this cluster.
- Reversible: the change is additive manifests plus one talconfig patch move; `git revert` restores the previous state. The irreversible part (the Talos machine-config re-apply) is deliberately kept as an explicit user/ops action, never a silent default (AGENTS.md "Conventions").

## Consequences

Positive:

- Node upgrades become declarative, health-gated, and GitOps-managed: `TalosUpgrade` CRs replace imperative per-node taskfile runs, with admission-time rejection of unsafe Talos jumps and unsupported Kubernetes pairings before any drain.
- The removed-SUC gap is closed by a maintained, community-proven controller (71 kubesearch deployments) instead of reviving deprecated automation.
- The upgrade path no longer depends on the operator remembering ordering rules; the controller drives each node from a healthy node and never self-upgrades the node it runs on.
- dorothy gains `kubernetesTalosAPIAccess`, fixing the pre-existing gap for `talosctl-image-pull-agent` (a DaemonSet running on all nodes) as a side effect.
- The cluster keeps its defaults: digest-pinned Renovate-managed image, generalized label-based netpols with no new core policy, VictoriaMetrics-native monitoring, cluster-wide Reloader behavior preserved via namespace exclusion.
- `task talos:upgrade` remains available as a manual fallback during the proving period.

Negative or limiting:

- The `&talosAPI` patch move is a behavior change requiring an out-of-band Talos re-apply (`talhelper genconfig` + `talosctl apply-config` per node, canary dorothy then CPs one at a time, possible reboot). Until that re-apply happens, the tuppr pod stays `ContainerCreating` — the GitOps change alone does not make tuppr functional.
- Narrowing `healthCheckRules` means any future health check that reads a kind outside the narrowed set needs a matching RBAC edit; the narrowing must be kept in sync with the configured health checks.
- `jobPodLabels` applies to both Talos and Kubernetes upgrade Jobs (both egress labels on both), which is broader than a per-type split would be; reserved-key collisions would block controller startup.
- The initial deploy ships no upgrade CR, so tuppr does nothing until the owner creates a `TalosUpgrade` CR (suspended or with a chosen target) — the capability is dormant by design.

Neutral or operational:

- Offline validation (conformance, kustomize build, helm template, flate render, yq/jq lint, Renovate check) proves rendering, not runtime; runtime checks (controller Ready, talosconfig Secret generated, webhook serving, canary upgrade) are follow-ups that require a cluster.
- The obsolete `system-upgrade-controller` entry in Reloader's `ignoreNamespaces` and the obsolete/dangling `allowedKubernetesNamespaces` entries (`system-upgrade-controller`, `talos-backup`) are left in place for scope discipline and flagged for the owner.
- A security audit follows implementation with fixes in a separate commit (AGENTS.md rules 7-8).

## Pros and Cons of the Options

### 1. Status quo: keep `task talos:upgrade` as the only upgrade path

- Pros: zero change; the sequence is proven in practice; no new moving parts.
- Cons: imperative and operator-driven (per-node manual runs); no admission-time validation of version jumps or Kubernetes pairings; upgrade ordering (Talos sequential path) is human knowledge; no declarative state; the repo has already moved away from manual-only automation by removing SUC without a replacement.
- Rejected: does not satisfy the owner objective of automated upgrades; the manual flow remains the only path with no health-gated declarative alternative.

### 2. Re-introduce system-upgrade-controller

- Pros: it was the repo's former automation; plans-based Talos upgrades are familiar.
- Cons: SUC has been deliberately removed from this cluster (the flux kustomization entries are commented out and the directory is absent); it is not the maintained successor for this workload — tuppr is purpose-built for orchestrated Talos + Kubernetes upgrades with health gating and never-self-upgrade semantics; reviving removed automation contradicts the repo's current direction.
- Rejected: tuppr is the maintained, community-validated successor; re-introducing SUC adds a second, deprecated upgrade mechanism alongside nothing else.

### 3. Deploy tuppr via the `task k8s:newapp` app scaffold under `kube/deploy/apps/`

- Pros: follows the canonical app structure (AGENTS.md rule 12) and the new-app skill without deviation.
- Cons: the scaffold copies the bjw-s app-template app layout for *applications*; tuppr ships its own upstream OCI chart and is cluster-essential infrastructure, so the scaffold's app-template assumptions and the `kube/deploy/apps/` conformance rules (vars.yaml provider requirement) do not fit; core operators consistently live under `kube/deploy/core/` with flux-system Kustomizations.
- Rejected: wrong category of component; would misplace core infrastructure and pull in app-conformance machinery the component does not need. The deviation from the scaffold is explicitly justified here per rule 12.

### 4. Core operator deployment, controller-first (chosen)

- Pros: satisfies the owner objective exactly; matches the core-operator pattern and the SUC-successor role; digest-pinned Renovate-managed image; existing label-based netpols and VictoriaMetrics monitoring wiring; admission webhook guards unsafe upgrades; least-privilege RBAC narrowing; hard prerequisite (`kubernetesTalosAPIAccess` on all nodes) identified and planned with canary ordering; fully reversible GitOps change with the irreversible Talos re-apply kept as an explicit user action; manual taskfile retained as fallback.
- Cons: requires the out-of-band Talos machine-config re-apply before tuppr can run; the initial deploy is dormant (no active CR) until the owner picks target version(s); `jobPodLabels` is shared across Job types; offline validation cannot prove runtime behavior.
- Chosen: best fit for every decision driver.

## Links

Upstream sources (verified 2026-12-20):

- tuppr project and chart: https://github.com/home-operations/tuppr — chart `oci://ghcr.io/home-operations/charts/tuppr` 0.5.16 (GitHub release 0.5.16, published 2026-12-02); controller image `ghcr.io/home-operations/tuppr:0.5.16`, multi-arch index digest `sha256:f7126e38f49a6e66bcf2d41e2298a02ad6993f9207544d882d4bcf1458c95861` (verified via ghcr.io docker-content-digest)
- tuppr versioning guidance (sequential upgrade path, not enforced by tuppr): upstream docs `/versioning/`
- talhelper patch semantics (top-level vs `controlPlane.patches` vs `worker.patches`): budimanjojo/talhelper `pkg/config/config.go` + `pkg/config/nodeconfigs.go`
- kubesearch community deployment data: release `df1645de919dfab3` (71 deployments, previously all on chart 0.5.14); community namespace convention examples: billimek/k8s-gitops, larivierec/home-cluster, Darkflame72/home-ops

Repository references:

- Manual upgrade flow being replaced: `.taskfiles/talos/Taskfile.dist.yaml:80-95` (drain :91, sleep :92, `talosctl upgrade ... genurl installer` :93, uncordon :94, ceph HEALTH_OK wait :95)
- Removed SUC's commented-out entries: `kube/clusters/biohazard/flux/kustomization.yaml:76-77`; core section anchor: reloader entry :75
- Talos machine config: `kube/clusters/biohazard/talos/talconfig.yaml` — versions :4-5, worker dorothy :154/:156, top-level `patches` :250, `&talosAPI` anchor :534-547 (pre-change: anchor :609-621 under `controlPlane.patches`, then at :535)
- Reloader reconciliation edit: `kube/deploy/core/reloader/app/hr.yaml:20-21` (`autoReloadAll: true`, `ignoreNamespaces` incl. obsolete `system-upgrade-controller`); core KS pattern precedent: `kube/deploy/core/reloader/ks.yaml`
- Label-based netpols: `kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml` (`egress.home.arpa/apiserver` :22, `egress.home.arpa/talos` :53), `labelled-allow-ingress.yaml` (`ingress.home.arpa/apiserver` :66); VMAgent scrape path: `kube/deploy/core/monitoring/victoria/cluster/netpol.yaml` (`victoria-egress-labelled` et al.)
- App-conformance scope: `.github/scripts/check-app-conformance.py` (`renders_app_tree` matches `spec.path` under `kube/deploy/apps/`, :149-154); governance: `AGENTS.md` (rules 3-4, 7-8, 12, 15; Network Policies 1-3), `.agents/security.md`, `.agents/monitoring.md`, `.agents/ci.md`

Related ADRs:

- This is an initial ADR for tuppr/node-upgrade automation; no prior ADR governs this topic. ADR-0002 through ADR-0007 are unaffected and remain as they are.

## Follow-Ups

Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/core/tuppr/`, the talconfig patch move, the Reloader edit, the master kustomization entry, and `.agents/core-components.md`).

Owner decisions (pending — do not block the controller deploy; they gate the *upgrade* act, not tuppr itself):

- Target Talos (and Kubernetes) upgrade version(s): the owner must pick; Talos sequential-path rules apply and tuppr does not enforce them.
- Whether to also deploy `KubernetesUpgrade` (optional; the taskfile only automates Talos).
- Whether to wire notification (apprise) and/or Alertmanager silences (would need a 1Password secret + `es.yaml` + egress labels).
- Whether to keep or deprecate `task talos:upgrade` once tuppr is proven.
- Optional cleanup of obsolete `talconfig.yaml` `allowedKubernetesNamespaces` entries (`system-upgrade-controller` is obsolete since SUC removal; `talos-backup` is dangling — no such namespace exists). Left in place for scope discipline; flagged for the owner.

Verification and operational follow-ups:

- User/ops action (not part of the GitOps change): re-apply the Talos machine config with `&talosAPI` moved to top-level patches — `talhelper genconfig` + `talosctl apply-config` per node, canary dorothy first, then control planes one at a time to preserve etcd quorum. Verify whether `kubernetesTalosAPIAccess` hot-reloads or needs a reboot.
- Ordering: the prerequisite must be applied before or together with the chart deploy; otherwise the tuppr pod stays `ContainerCreating` until Talos generates the talosconfig Secret.
- Residual offline uncertainties to verify at implementation/runtime: whether the published 0.5.16 OCI chart bundles the `TalosUpgrade`/`KubernetesUpgrade` CRDs (`charts/tuppr/crds` is gitignored upstream; CRDs are generated at release — verify `install.crds` works); the exact healthCheck CEL spec for a Ceph `HEALTH_OK` check; whether the `restricted` PSA level is satisfiable by the upgrade Job pods (verify; else relax to audit/warn).
- Runtime checks after reconciliation (require a cluster; follow-ups, not claims of this ADR): controller Ready; talosconfig Secret generated in `system-upgrade`; webhook serving on :9443; VMAgent scrape of the metrics endpoint; a canary `TalosUpgrade` with the owner-chosen target version.
- A security audit follows implementation with fixes in a separate commit (AGENTS.md rules 7-8).
- No follow-up ADR is expected unless the deployment model changes; any such change would supersede or amend this record via a new ADR.
