# ADR-0001: Run Renovate in-cluster via renovate-operator

## Status

Accepted

## Date

2026-12-11

## Context

Renovate currently runs in GitHub Actions. `.github/workflows/renovate.yaml` triggers hourly (cron `23 * * * *`), runs `renovatebot/github-action`, mints a token for the `tinfoild` GitHub App, and runs Renovate autodiscovery across `JJGadgets/*` with central config inheritance from `JJGadgets/Biohazard/.renovaterc.json5`. A separate workflow, `renovate-rebase.yaml`, rebases auto-merge-enabled Renovate pull requests and is independent of where Renovate runs.

This is not the first in-cluster attempt. Commit `db85210a4` (2023-11-24) deployed Renovate as an app-template deployment in a `renovate` namespace; commit `c32a0588b` reverted to GitHub Actions the next day over Docker Hub rate limits, not over the in-cluster concept. The master kustomization entry has stayed commented out since.

Running in GitHub Actions keeps dependency-update work outside the cluster: runs are invisible to `kubectl` and Flux, consume Actions runner minutes, and cluster security controls (default-deny Cilium network policies, restricted Pod Security Admission) do not apply to them.

Repo conventions constrain the replacement: one app per namespace; charts consumed through per-app `OCIRepository` + `HelmRelease`; secrets sourced from 1Password through ExternalSecret; images pinned by tag and digest; ingress is split between an internal gateway (VPN) and an external gateway, with public exposure limited to narrow, authenticated webhook paths.

## Decision drivers

- Reuse the existing `tinfoild` GitHub App with short-lived, auto-rotating tokens instead of long-lived credentials.
- Least privilege: namespace-scoped RBAC, purely label-based network policy opt-in, operator policy engine, and minimal public exposure (authenticated webhook paths only).
- Behaviour parity with the GitHub Actions runner: schedule, discovery filter, config inheritance, fork processing, platform commits.
- GitOps-native lifecycle: runs visible and auditable through `kubectl` and Flux.
- Stay within existing repo conventions so no new shared infrastructure is needed.

## Decision

We will run Renovate in-cluster using the `mogenius/renovate-operator` Helm chart (7.2.0), deployed through a per-app `OCIRepository` and `HelmRelease` in a new `renovate` namespace.

- One `RenovateJob` (`jjgadgets`) discovers `JJGadgets/*` (`discoveryFilters`), runs on schedule `23 * * * *` UTC (parity with the GitHub Actions cron), and bounds concurrent executor jobs with `parallelism: 3`.
- Authentication uses the operator's native `githubAppReference`: the operator reads `APP_ID`, `INSTALL_ID`, and `PEM` from an ExternalSecret sourced from the confirmed 1Password item `tinfoild - biohazard` (labelled `renovate-operator.mogenius.com/allow-ref`), mints short-lived GitHub App installation tokens, and injects them into every job. Tokens refresh automatically before expiry.
- CRDs install in `crd.mode: template`: Helm installs the five CRDs as ordinary release resources, and no CRD hook job exists. The repo's netpol convention is label-based opt-in, and chart 7.2.0 provides no way to label hook job pods, so an unlabelled hook job could not reach the API server under the cluster's default-deny policy; template mode keeps a purely label-driven netpol model.
- The template-mode cost is measured and user-approved: the rendered release manifest is 922,196 B, which base64-encodes to roughly 1.23 MB, about 78% of etcd's 1.5 MiB per-key limit, with roughly 337 KiB of headroom (stored release secrets are gzip-compressed, so stored size is smaller). No single object exceeds 1 MiB. The helm-controller v1.6.3 (the version in the cluster's Flux v2.9.4 manifest) applies release resources with server-side apply by default (`spec.install.serverSideApply` unset -> SSA enabled; upgrade SSA auto -> ssa with force-conflicts); Helm writes no kubectl last-applied annotation, and the global flux-repo `install/upgrade.crds: CreateReplace` patch is a no-op for this chart (empty `crds/` dir), so CRD upgrades follow Helm release semantics. Watch headroom as CRDs grow.
- `rbac.ownNamespaceOnly: true`: the operator gets Role/RoleBinding only, no ClusterRole.
- The operator policy engine is enabled with tightened lists: `allowedHosts: [api.github.com, github.com]` and `allowedImages: [ghcr.io/renovatebot/renovate]`.
- The UI and the webhook use separate HTTPRoutes. The UI route (operator service port 8081) targets only the internal Envoy gateway (parentRef `envoy-internal`, namespace `ingress`, `sectionName internal`): reachable from the VPN/LAN, never public, with a hostname from the repo's `APP_DNS_*` convention (`APP_DNS_RENOVATE`). The UI is unauthenticated; Authentik OIDC is a possible follow-up.
- The webhook is exposed on its endpoint paths only. The chart's own webhook route template always carries a catch-all `PathPrefix /` rule, so the implementation sets `webhook.enabled: true` with `webhook.route.enabled: false` and adds a manual `HTTPRoute` for `PathPrefix /webhook` (the operator's endpoints live under `/webhook/v1/`, e.g. `/github`, `/schedule`) to operator port 8082 on the external gateway (`envoy-external`, namespace `ingress`, `sectionName public`, the `*.jjgadgets.tech` HTTPS listener), with external-dns annotations following the gotosocial app pattern and the same hostname. Everything except `/webhook*` stays internal.
- Webhook authentication is enabled via `spec.webhook.authentication` on the `RenovateJob`: a bearer-token secret sourced from the same 1Password item `tinfoild - biohazard` (new field `WEBHOOK_TOKEN`), with the generated secret labelled `renovate-operator.mogenius.com/allow-ref` because the policy engine's `requireSecretRefOptIn` also covers `webhook.authentication.secretRef`. Because the path is publicly reachable, authentication plus the operator's `X-Hub-Signature-256` validation are required. The user configures the GitHub-side webhook (payload URL `https://<host>/webhook/v1/github`, same secret) as a prerequisite for PR-event-triggered runs.
- The `renovate` namespace has no namespace-wide `CiliumNetworkPolicy`; every pod opts in by label. The operator pod uses `egress.home.arpa/github` (token exchange), `egress.home.arpa/apiserver` (API server), `ingress.home.arpa/host` (kubelet probes), and `ingress.home.arpa/envoy-internal` (UI) plus `ingress.home.arpa/envoy-external` (webhook), all defined in the repo's shared netpols. Renovate job pods use `egress.home.arpa/github` and `egress.home.arpa/internet` via `spec.metadata.labels`; DNS is covered by the cluster default policy.
- Job resources: requests `cpu: 10m` and `memory: 128Mi`; limits `memory: 6000Mi` with no CPU limit, matching the 2023 deployment and an explicit requirement.
- Finished jobs are removed after 24 hours (`jobTTLSecondsAfterFinished: 86400`).
- The Renovate image (`ghcr.io/renovatebot/renovate:45.28.5`) is pinned by tag and digest.

`.github/workflows/renovate.yaml` is removed with this change. Renovate's own configuration (`.renovaterc.json5` and presets) is unchanged, and `renovate-rebase.yaml` stays in GitHub Actions.

## Alternatives considered

- **Keep the GitHub Actions runner.** Works today, but keeps runs outside GitOps visibility, consumes Actions minutes, and leaves cluster security controls unapplied. Rejected.
- **External Secrets Operator `GithubAccessToken` generator** (the `joryirving/home-ops` route). Same credentials with more moving parts; generator support was not verified against this cluster's ESO chart. Rejected in favour of operator-native token handling.
- **`GitHubAppInstallationSet` CRD.** Auto-discovers installations, but is overkill for a single user account. Revisit if private `ghcr.io` packages appear.
- **`crd.mode: hook` (the chart default).** The chart offers no way to label CRD-hook job pods, so the unlabelled hook job could not opt into the label-based apiserver netpol and cluster default-deny would block its API-server access; hook mode would force a namespace-wide netpol exception. Rejected in favour of template mode, which removes the hook job entirely.
- **A separate `renovate-operator` namespace.** The repo convention is one app per namespace; operator, jobs, and credentials belong together. Rejected.
- **The 2023 app-template CronJob/Deployment approach.** Would reintroduce manual secrets and no token rotation. Rejected.

Reference deployments in `bjw-s-labs/home-ops` and `joryirving/home-ops` informed the pattern, but this repo's conventions took priority: single namespace, `OCIRepository` `chartRef`, 1Password store, label-based netpols, restricted PSA.

## Consequences

- Renovate runs are plain in-cluster Jobs, visible through `kubectl`, retained for 24 hours, and reconciled by Flux like every other app.
- GitHub App tokens auto-rotate; no long-lived token is stored in the cluster.
- Runs are subject to the cluster's default-deny network policies, restricted PSA, and the operator policy engine; the UI is internal-only (VPN), and the only public surface is the authenticated `/webhook` path.
- Network policy is purely label-driven for this app, but the Helm release secret now carries the CRDs and sits near 78% of etcd's per-key limit; watch the headroom as CRDs grow.
- Manual triggers move from `workflow_dispatch` inputs to `RenovateJob` annotations (`renovate-operator.mogenius.com/discovery`, `schedule-all`, `schedule`); the operator removes each annotation after acting.
- The GitHub Actions cache persistence for the repository cache is gone; the cache now lives only within a run. A persistent cache (valkey or s3) is a possible follow-up.
- The Docker Hub rate-limit risk that ended the 2023 attempt is unchanged; no registry credentials are configured yet. Adding Docker Hub credentials is a possible follow-up.
- Config changes apply at the next hourly run; the push-triggered run on Renovate config changes is gone.
- The operator UI is reachable from the VPN for browsing discovered projects and triggering runs. GitHub can deliver PR events to the authenticated `/webhook` path once the user registers the GitHub-side webhook; until then, runs start on schedule or via annotations. UI authentication (Authentik OIDC) remains a possible follow-up.
- Renovate job pods do not set a runtime class in this change, although they clone and process arbitrary repository content. Follow-up: set `spec.runtimeClassName: kata` (or gvisor) on the `RenovateJob` after a runtime compatibility test in the cluster.
- Renovate job containers use a writable root filesystem. This is the operator's hardened default, and Renovate needs writable paths (the scratch emptyDir at `/tmp`); the restricted PSA does not require a read-only root filesystem. Revisit if a writable-path audit changes this.
