# ADR-0004: Migrate PR Review/Diff CI from flux-local to In-Cluster konflate

## Status

Accepted

## Date

2026-12-11

## Deciders

Repo owner (JJGadgets / jj) directed this feature and made the key choices via an agent-led Q&A; the agent documented the decisions for traceability.

## Context

Today, `.github/workflows/kube-flux-diff.yaml` runs `allenporter/flux-local/action/diff@8.1.0` on every pull request to `main` (matrix: path `kube`, resource `helmrelease` and `kustomization`). The action posts split diffs as PR comments using a BOT GitHub App (secrets `BOT_APP_ID` / `BOT_JWT_PRIVATE_KEY` via `actions/create-github-app-token`). flux-local requires a kind cluster per run, so it is slow and costly. It also performs no postBuild substitution, so it never exercises the repo's variable resolution offline.

The repo has standardized on flate (home-operations/flate v0.8.2, pinned in `.mise.toml`). flate is a static Go binary that renders Flux GitOps repositories fully offline, without cluster, kubectl, helm, kustomize, or flux CLIs. It is a native rewrite of flux-local. `.agents/FLATE.md` documents it.

konflate (home-operations/konflate v0.7.2, released 2026-12-10) builds on flate and embeds flate v0.8.2 (verified in its go.mod). It is a long-running, single-instance web app shipped as an OCI Helm chart (`oci://ghcr.io/home-operations/charts/konflate`; image `ghcr.io/home-operations/konflate`, digest pre-pinned in the published chart). It lists the open pull requests of one repository, renders the cluster at the merge-base and at the head with flate, and presents resource-level diffs with impact, image-change, render-failure, and danger-lint signals in a web UI. Opt-in write-back posts a commit status and a PR summary comment using a GitHub App identity with short-lived installation tokens. No standing PAT is used.

Two verified constraints shape the migration:

1. **Render-failure gate.** konflate's engine fails the check on any render failure, on either side. On current main, `flate test all --path ./kube --allow-missing-kinds Secret` returns 398 passed / 2 skipped / 5 failed / 5 blocked. The five failures are the HelmReleases of excalidraw, reactive-resume, nfs-web, rclone-retro, and velociraptor. Each has unresolved postBuild substitutions (`${APP_DNS_*}`, `${CONFIG_TZ}`, `${IP_*}`) whose values are synced from 1Password into `biohazard-vars` / `biohazard-secrets` at render time and are unavailable offline. The fix is inert `:=` defaults on those references; in-cluster behavior is unchanged because 1Password supplies the real values. This fix is a prerequisite for a passing konflate status.
2. **Ruleset gate.** The "Automerge when approved" ruleset (id 4185606) requires the status context "Flux Diff (kube, kustomization)" pinned to integration_id 15368. This was verified to be the GitHub Actions app (the workflow's own matrix check-run), not the BOT app. konflate posts as the BOT app, so the ruleset integration_id must switch to the BOT App ID after konflate posts a passing status. This is a repo-admin action. The context name is preserved. The old workflow is deleted once konflate is proven in-cluster. The PR runbook documents the ordered steps: deploy konflate, configure GitHub webhooks, verify a passing status, switch the ruleset integration_id, then delete the workflow. The owner chose a single PR for the whole change and accepts a short automerge-blocked window until the runbook runs.

Offline validation also established that `flate --path .` from the repo root hangs for more than 10 minutes, while `--path ./kube` renders in about 15-25 seconds. The clusterPath is therefore `kube`, matching the old flux-local CI path.

## Decision Drivers

- Faster and cheaper PR review: no kind cluster per run.
- A rendered-diff review UI with impact, image-change, render-failure, and danger-lint signals.
- Write-back that replaces both old workflow jobs: a commit status and a PR comment.
- Secret hygiene: no standing PAT; short-lived GitHub App installation tokens; secrets only via 1Password and ExternalSecret.
- Security: default-deny egress preserved; fork PRs not rendered (SSRF and untrusted-code surface); read-only HTTP surface toward the forge.
- Pinning: latest versions (AGENTS.md), digest-pinned image, Renovate-tracked chart.
- Offline validation parity: flate 0.8.2 is the repo pin, so the render engine matches local developer validation.
- Reversibility: the old workflow can be restored from Git until deletion.

## Scope

In scope: the decision to replace the flux-local GitHub Actions diff workflow with the in-cluster konflate web app, including the rendering engine (flate), the GitHub App write-back model, the status-check contract ("Flux Diff (kube, kustomization)"), the render-failure prerequisites, the egress decision, and the deployment shape of the konflate app.

Out of scope: the webhook exposure decision (companion ADR-0005); keeping flux-local in `.mise.toml` for local developer validation; implementation steps and file contents beyond the deployment shape; the five HelmRelease render-default fixes themselves (tracked as a separate atomic commit).

## Considered Options

1. Status quo: flux-local in GitHub Actions (kind cluster per run, slow, no postBuild substitution coverage, no rendered-review UI, PR comments only).
2. flate CLI in GitHub Actions: offline render and diff in CI without a cluster. Good, but no persistent review UI, no PR list or merge-base automation beyond custom scripting, and no write-back status. It would duplicate effort that konflate already packages.
3. In-cluster konflate web app with flate rendering, GitHub App write-back, and webhook-driven refresh. **(Chosen.)**
4. Other forge-native diff bots or custom scripting. Rejected: maintenance burden, and no flate equivalence for this repo's postBuild and SOPS patterns.

## Decision

We will replace `.github/workflows/kube-flux-diff.yaml` with the in-cluster konflate web app, deployed as a new app at `kube/deploy/apps/konflate/` following the repo template.

konflate configuration (chosen values):

- `config.repo=github://JJGadgets/Biohazard`, `clusterPath=kube`.
- `statusChecks=true`, `statusCheckName="Flux Diff (kube, kustomization)"` — the context name is preserved so the ruleset contract changes only in its integration_id.
- `prComments=true`, `publicUrl=https://${APP_DNS_KONFLATE}` (internal UI).
- App identity: `appClientId=${KONFLATE_APP_CLIENT_ID}` plus secret `KONFLATE_APP_PRIVATE_KEY`. konflate mints short-lived installation tokens for the CI BOT GitHub App.
- Secrets: `secret.existingSecret=konflate-secrets`, populated by ExternalSecret from 1Password item "konflate - biohazard". Keys: `KONFLATE_WEBHOOK_SECRET` and `KONFLATE_APP_PRIVATE_KEY`. No secret enters Git.
- `refreshInterval=30m` as a missed-webhook backstop.
- `renderForkPrs=false`: forks are an SSRF and untrusted-code surface and stay hidden.
- Persistence: RWO PVC, 10Gi, storageClass `block-ssd-ec-2-1` (Ceph erasure-coded k=2,m=1 pool — the lowest total storage use across disks; acceptable because the data is a disposable render cache). There is no VolSync backup and the PVC is chart-managed (no separate VolSync PVC Kustomization).
- Memory limit 2Gi. Chart guidance says sweeping renders of about 180 apps can exceed 1Gi; this repo has about 200 Kustomizations.
- PDB maxUnavailable 1; single instance, no horizontal scale.
- ServiceMonitor enabled for VictoriaMetrics scraping; pod label `prom.home.arpa/kps: allow`.
- Pod labels for netpols: `ingress.home.arpa/envoy-internal` and `ingress.home.arpa/envoy-external`: allow; `egress.home.arpa/internet`: allow.

Deployment shape:

- New app `kube/deploy/apps/konflate/` following the repo template: namespace `konflate` (PSA restricted), `ks.yaml` (Kustomization `konflate-app` with alerts component and dependsOn crds), `kustomization.yaml`, `app/chart.yaml` (OCIRepository, tag 0.7.2, tracked by Renovate's built-in flux manager), `app/es.yaml` (ExternalSecret), `app/hr.yaml` (HelmRelease).
- Renovate: no automerge for 0.x versions; manual review is expected.
- Global Flux patches (`flux-repo.yaml`) supply postBuild substitution, dependsOn, and HelmRelease defaults automatically.
- The UI is exposed internally only, via envoy-internal (chart httpRoute values). The webhook exposure is decided in companion ADR-0005 (GitHub webhook ingress via envoy-external).
- The published chart embeds image digest `sha256:cd0f218ce6786f37a6a29a3dac268842a4c4c5078f71f39c23211fba019f03e0` (verified), satisfying the repo's digest-pinning rule without a separate image tag patch.

Egress (owner decision): the pod carries label `egress.home.arpa/internet: allow`, opting into the existing shared CiliumClusterwideNetworkPolicy (0.0.0.0/0 minus RFC1918 plus kube-dns). konflate must fetch the forge API, git, and Helm/OCI chart sources to render. Most sources are GitHub (github.com, *.github.io, ghcr.io), but some charts live on non-GitHub hosts (helm.cilium.io, charts.jetstack.io, charts.external-secrets.io, registry.developers.crunchydata.com). The `internet` label blocks internal ranges, so it is SSRF-safe, and it is an existing shared policy, so no new netpol is created. See the option analysis below for why narrower labels were rejected.

Security posture:

- Secrets reach the cluster only via 1Password and ExternalSecret, never in Git.
- Fork rendering is off; `restrictEgress` follows the `renderForkPrs` setting.
- The GitHub App is least-privilege: Checks and Commit statuses read/write, Pull requests read/write, Contents read.
- The ruleset still gates automerge on a status; konflate cannot merge anything itself.
- konflate's HTTP surface is read-only toward the forge; writes come only from its own render loop.
- Single instance; no horizontal scale.

Migration sequence (the owner chose a single PR; the ordered steps live in the PR runbook):

1. Add the inert `:=` postBuild defaults for the five failing HelmReleases (separate atomic commit; prerequisite for a passing status).
2. Deploy konflate in-cluster.
3. Configure GitHub webhooks (ADR-0005).
4. Verify a passing status posted by the BOT app.
5. Switch ruleset 4185606 integration_id from 15368 (GitHub Actions app) to the BOT App ID (repo-admin action).
6. Delete `.github/workflows/kube-flux-diff.yaml`, which merges with this PR per the owner's single-PR choice.

A short automerge-blocked window exists between the workflow deletion and the runbook completing; the owner accepted it.

## Rationale

- konflate uses flate, the repo's pinned render engine, so the CI-equivalent render path is identical to the offline validation path developers already use. This removes the coverage gap where flux-local never exercised postBuild substitution.
- In-cluster execution removes the kind cluster per run. Review is faster and cheaper, and results are persistent (PR list, merge-base automation, review UI) instead of ephemeral per-run comments.
- Write-back via a GitHub App with short-lived installation tokens replaces both old workflow jobs (diff comments and the status context) without a standing PAT.
- Preserving the context name keeps the ruleset contract stable; only the integration_id changes, and the runbook orders that change after a passing status so automerge never gates on a missing check.
- The `internet` egress label is the narrowest existing option that covers the real, mixed-host source set; it adds no new shared infrastructure and blocks internal ranges.
- The decision is reversible until the workflow file is deleted: the workflow can be restored from Git, and konflate can simply be suspended.

## Pros and Cons of the Options

### 1. Status quo: flux-local in GitHub Actions

- Pros: already works; no new in-cluster workload.
- Cons: slow (kind cluster per run), no postBuild substitution coverage, no review UI, PR comments only, duplicated diff logic per matrix leg.
- Rejected: the drivers require speed, substitution coverage, and a review UI.

### 2. flate CLI in GitHub Actions

- Pros: offline render without a cluster; fast; uses the pinned engine.
- Cons: no persistent review UI; no PR list or merge-base automation without custom scripting; no write-back status; custom glue would duplicate what konflate packages.
- Rejected: konflate already provides all of this on the same engine.

### 3. In-cluster konflate web app (Chosen)

- Pros: flate-equivalent rendering; PR list and merge-base automation; rendered-diff review UI with impact, image-change, render-failure, and danger-lint signals; commit-status and PR-comment write-back; webhook-driven refresh with a 30m backstop; digest-pinned image; Renovate-tracked chart.
- Cons: a new always-on workload (single replica, Recreate strategy, RWO PVC); manual ruleset integration switch; 0.x updates do not automerge.
- Chosen: best fit for every decision driver; owner decision.

### 4. Other forge-native diff bots or custom scripting

- Pros: off-the-shelf options exist.
- Cons: maintenance burden; no flate equivalence for this repo's postBuild and SOPS patterns; would not reproduce the current status contract.
- Rejected.

### Egress sub-decision (within option 3)

- `egress.home.arpa/github` label: rejected as incomplete. It covers github.com, *.github.io, and ghcr.io, but charts from helm.cilium.io, charts.jetstack.io, charts.external-secrets.io, and registry.developers.crunchydata.com would fail to fetch.
- `egress.home.arpa/world` label: rejected as broader than needed; it allows RFC1918 ranges.
- `egress.home.arpa/internet` label (chosen): owner decision. Existing shared policy, blocks internal ranges (SSRF-safe), covers all real sources.

## Consequences

Positive:

- PR review is faster and cheaper: no kind cluster per run.
- A rendered-diff review UI shows impact, image-change, render-failure, and danger-lint signals per resource.
- Commit-status and PR-comment write-back replace both old workflow jobs.
- Webhook-driven refresh gives immediate results, with a 30m refresh interval as a missed-webhook backstop.
- The image is digest-pinned via the published chart; the chart tag is Renovate-tracked.
- Offline validation parity: flate 0.8.2 is the repo pin, so `flate test all` in review predicts the konflate result.
- The five postBuild defaults removed a real coverage gap: the render path now exercises variable resolution offline.

Negative:

- The ruleset integration switch is a manual admin step. If it is mis-ordered, automerge is blocked until it is fixed; the runbook gates the order.
- Five HelmRelease render-default fixes are required first, as a separate atomic commit.
- konflate is a new always-on workload: a single replica with Recreate strategy and an RWO PVC, so the pod must land on a node with the `block-ssd-ec-2-1` storage class; PDB maxUnavailable 1 limits voluntary disruption.
- Render failures on main block the check until fixed; the `flate test all` gate in review is the mitigation.
- 0.x chart updates do not automerge; each needs manual review.
- The SOPS file `velociraptor config.sops.yaml` renders as placeholders identically on both sides: no noise, no decryption.

Neutral:

- flux-local stays in `.mise.toml` for local developer validation; that is out of scope for this decision.
- Doc updates to `.agents/ci.md` and `.agents/FLATE.md` accompany the change.

## Links

External:

- konflate v0.7.2 (2026-12-10): https://github.com/home-operations/konflate
- flate v0.8.2: https://github.com/home-operations/flate
- flux-local: https://github.com/allenporter/flux-local
- Flux notification receiver (webhook reference): https://fluxcd.io/flux/components/notification/receivers/

Repository references:

- `.github/workflows/kube-flux-diff.yaml` (deleted by this change)
- `.agents/ci.md`, `.agents/FLATE.md` (updated with this change)
- `kube/deploy/apps/konflate/` (new app)
- `kube/clusters/biohazard/flux/kustomization.yaml` (master list wiring)
- `.renovaterc.json5` and `.renovate/groups.json5` (chart update tracking)

Related ADRs:

- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — no conflict; konflate runs on the default runtime.
- ADR-0005: GitHub webhook ingress via envoy-external — companion record for the webhook exposure decision.
