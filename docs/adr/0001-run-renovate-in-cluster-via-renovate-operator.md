# ADR-0001: Run Renovate in-cluster via renovate-operator

## Status

Accepted

## Date

2026-12-11

## Deciders

Repo owner (JJGadgets / jj) directed this feature and made the key choices via an agent-led review; the agent documented the decisions for traceability.

## Context

Renovate currently runs in GitHub Actions. `.github/workflows/renovate.yaml` triggers hourly (cron `23 * * * *`), runs `renovatebot/github-action`, mints a token for the `tinfoild` GitHub App, and runs Renovate autodiscovery across `JJGadgets/*` with central config inheritance from `JJGadgets/Biohazard/.renovaterc.json5`. A separate workflow, `renovate-rebase.yaml`, rebases auto-merge-enabled Renovate pull requests and is independent of where Renovate runs.

This is not the first in-cluster attempt. Commit `db85210a4` (2023-11-24) deployed Renovate as an app-template deployment in a `renovate` namespace; commit `c32a0588b` reverted to GitHub Actions the next day over Docker Hub rate limits, not over the in-cluster concept. The master kustomization entry has stayed commented out since.

Running in GitHub Actions keeps dependency-update work outside the cluster: runs are invisible to `kubectl` and Flux, consume Actions runner minutes, and cluster security controls (default-deny Cilium network policies, restricted Pod Security Admission) do not apply to them.

Repo conventions constrain the replacement: one app per namespace; charts consumed through per-app `OCIRepository` + `HelmRelease`; secrets sourced from 1Password through ExternalSecret; images pinned by tag and digest; ingress is split between an internal gateway (VPN) and an external gateway, with public exposure limited to narrow, authenticated webhook paths.

## Decision Drivers

- Reuse the existing `tinfoild` GitHub App with short-lived, auto-rotating tokens instead of long-lived credentials.
- Least privilege: namespace-scoped RBAC, purely label-based network policy opt-in, operator policy engine, and minimal public exposure (authenticated webhook paths only).
- Behaviour parity with the GitHub Actions runner: schedule, discovery filter, config inheritance, fork processing, platform commits.
- GitOps-native lifecycle: runs visible and auditable through `kubectl` and Flux.
- Stay within existing repo conventions so no new shared infrastructure is needed.
- Persist dependency lookups between runs to cut registry rate-limit risk without adding storage or backups.

## Decision

We will run Renovate in-cluster using the `mogenius/renovate-operator` Helm chart (7.2.0), deployed through a per-app `OCIRepository` and `HelmRelease` in a new `renovate` namespace.

- One `RenovateJob` (`jjgadgets`) discovers `JJGadgets/*` (`discoveryFilters`), runs on schedule `23 * * * *` UTC (parity with the GitHub Actions cron), and bounds concurrent executor jobs with `parallelism: 3`.
- Authentication uses the operator's native `githubAppReference`: the operator reads `APP_ID`, `INSTALL_ID`, and `PEM` from an ExternalSecret sourced from the confirmed 1Password item `tinfoild - biohazard` (labelled `renovate-operator.mogenius.com/allow-ref`), mints short-lived GitHub App installation tokens, and injects them into every job. Tokens refresh automatically before expiry.
- All app secrets follow the ESO `dataFrom` extract plus `target.template.data` whitelist pattern (the `kube/templates/test` pattern; konflate, gotosocial, and code-server on main use it): the whitelist decides which 1Password fields reach each Secret, so a future extra field on a 1Password item cannot leak into an unrelated Secret. `engineVersion` is not set: the cluster's external-secrets chart 2.2.0 defaults to engine v2, which hard-fails (`missingkey=error`) when a whitelisted key is absent from the provider data, so the 1Password fields are mandatory prerequisites, not optional.
- The commit author is a secret value, not repo config: ExternalSecret `renovate-git-author` extracts the `GIT_AUTHOR` field of the same 1Password item, and `RenovateJob.spec.secretRef` makes the operator envFrom-inject it into every discovery and executor container. Forks of this repo get no author value: their ExternalSecret sync fails and their RenovateJob cannot run, which is the intended fork behavior.
- CRDs install in `crd.mode: template`: Helm installs the five CRDs as ordinary release resources, and no CRD hook job exists. The repo's netpol convention is label-based opt-in, and chart 7.2.0 provides no way to label hook job pods, so an unlabelled hook job could not reach the API server under the cluster's default-deny policy; template mode keeps a purely label-driven netpol model.
- The template-mode cost is measured and user-approved: the rendered release manifest is 935,069 B (re-measured 2026-12-20 against the chart 7.2.0 render with the bundled valkey enabled), which base64-encodes to roughly 1.25 MB, about 79% of etcd's 1.5 MiB per-key limit, with roughly 318 KiB of headroom (stored release secrets are gzip-compressed, so stored size is smaller). No single object exceeds 1 MiB. The helm-controller v1.6.3 (the version in the cluster's Flux v2.9.4 manifest) applies release resources with server-side apply by default (`spec.install.serverSideApply` unset -> SSA enabled; upgrade SSA auto -> ssa with force-conflicts); Helm writes no kubectl last-applied annotation, and the global flux-repo `install/upgrade.crds: CreateReplace` patch is a no-op for this chart (empty `crds/` dir), so CRD upgrades follow Helm release semantics. Watch headroom as CRDs grow.
- `rbac.ownNamespaceOnly: true`: the operator gets Role/RoleBinding only, no ClusterRole.
- The operator policy engine is enabled with tightened lists: `allowedHosts: [api.github.com, github.com]` and `allowedImages: [ghcr.io/renovatebot/renovate]`.
- The UI and the webhook use separate HTTPRoutes. The UI route (operator service port 8081) targets only the internal Envoy gateway (parentRef `envoy-internal`, namespace `ingress`, `sectionName internal`): reachable from the VPN/LAN, never public, with a hostname from the repo's `APP_DNS_*` convention (`APP_DNS_RENOVATE`). The UI is unauthenticated; Authentik OIDC is a possible follow-up.
- The webhook is exposed on its endpoint paths only. The chart's own webhook route template always carries a catch-all `PathPrefix /` rule, so the implementation sets `webhook.enabled: true` with `webhook.route.enabled: false` and adds a manual `HTTPRoute` for `PathPrefix /webhook` (the operator's endpoints live under `/webhook/v1/`, e.g. `/github`, `/schedule`) to operator port 8082 on the external gateway (`envoy-external`, namespace `ingress`, `sectionName external`). The external listener has no hostname restriction and serves the short/long-domain certs, so the webhook host must be a `${DNS_MAIN}` subdomain. The webhook uses its own hostname variable `APP_DNS_RENOVATE_WEBHOOK` (the UI keeps `APP_DNS_RENOVATE`), matching the flux and konflate webhook precedent, and the external-dns target annotation uses the bare `DNS_CF` variable. Everything except `/webhook*` stays internal.
- Webhook authentication is enabled via `spec.webhook.authentication` on the `RenovateJob`: a bearer-token secret sourced from the same 1Password item `tinfoild - biohazard` (new field `WEBHOOK_TOKEN`), with the generated secret labelled `renovate-operator.mogenius.com/allow-ref` because the policy engine's `requireSecretRefOptIn` also covers `webhook.authentication.secretRef`. Because the path is publicly reachable, authentication plus the operator's `X-Hub-Signature-256` validation are required. The user configures the GitHub-side webhook (payload URL `https://<host>/webhook/v1/github`, same secret) as a prerequisite for PR-event-triggered runs.
- Cross-run cache: the bundled valkey subchart is enabled (`valkey.enabled: true`; chart dependency valkey 1.1.1, image `docker.io/valkey/valkey:9.2.2`). The operator forwards a Redis-compatible cache URL (`RENOVATE_REDIS_URL`; `config.forwardCacheToJobs` stays at its default true) to every executor job, so Renovate reuses dependency lookups between runs — the rate-limit mitigation. Valkey auth is on: the password comes from ExternalSecret `renovate-valkey-auth` (1Password field `VALKEY_PASSWORD` on the `renovate - biohazard` item), so no password material enters Git or the release manifest. Persistence is off, so the cache lives in RAM and is lost on restart — acceptable for a cache, and it consumes no Ceph storage and takes no backups. The valkey pod requests and limits 256Mi memory.
- The `renovate` namespace has a same-namespace `CiliumNetworkPolicy` (`app/netpol.yaml`, the konflate pattern): it allows all intra-namespace traffic and nothing else. Every pod still opts into cluster paths by label, and the policy is additive to the clusterwide label policies. The operator pod uses `egress.home.arpa/github` (token exchange), `egress.home.arpa/apiserver` (API server), `ingress.home.arpa/host` (kubelet probes), and `ingress.home.arpa/envoy-internal` (UI) plus `ingress.home.arpa/envoy-external` (webhook), all defined in the repo's shared netpols. Renovate job pods use `egress.home.arpa/github` and `egress.home.arpa/internet` via `spec.metadata.labels`; the valkey pod needs no clusterwide labels (exec-only probes, same-namespace traffic only). DNS is covered by the cluster default policy.
- Job resources: requests `cpu: 10m` and `memory: 2Gi`; limits `memory: 2Gi` (request equals limit) with no CPU limit. The 2Gi value is a judgment default, flagged as such: it is 16x the 128Mi memory request of the two reference deployments found via kubesearch (bjw-s-labs and joryirving home-ops; neither sets a memory limit), and three concurrent executors at 2Gi keep the worst-case total at 6Gi, near the old single-ceiling 6000Mi. A single run that exceeds 2Gi OOMs; Renovate reports it in the job logs and the value can be raised.
- The app variables Secret extracts two 1Password items: the cluster vars item `.${CLUSTER_NAME}-vars` and `renovate - ${CLUSTER_NAME}`. The template whitelist is explicit: `CLUSTER_NAME`, `CONFIG_TZ`, `DNS_CF`, `APP_DNS_RENOVATE`, `APP_DNS_RENOVATE_WEBHOOK`. Renovate has no Authentik OIDC, so the template's optional authentik extract is omitted.
- Finished jobs are removed after 24 hours (`jobTTLSecondsAfterFinished: 86400`).
- The Renovate image (`ghcr.io/renovatebot/renovate:45.44.0`) is pinned by tag and digest (GHCR manifest-list digest, re-verified at implementation time 2026-12-20; Renovate ships multiple releases per day and the repo's custom manager keeps tag and digest current).

`.github/workflows/renovate.yaml` is removed with this change. Renovate's own configuration (`.renovaterc.json5` and presets) is unchanged, and `renovate-rebase.yaml` stays in GitHub Actions.

## Considered Options

- **Keep the GitHub Actions runner.** Works today, but keeps runs outside GitOps visibility, consumes Actions minutes, and leaves cluster security controls unapplied. Rejected.
- **External Secrets Operator `GithubAccessToken` generator** (the `joryirving/home-ops` route). Same credentials with more moving parts; generator support was not verified against this cluster's ESO chart. Rejected in favour of operator-native token handling.
- **`GitHubAppInstallationSet` CRD.** Auto-discovers installations, but is overkill for a single user account. Revisit if private `ghcr.io` packages appear. Verified 2026-12-20: every JJGadgets GHCR package referenced by active config is public — an anonymous GHCR token plus a manifest fetch returned HTTP 200 for 13 of 13; the only private reference sits under `.archive/`, which the `**/.archive/**` ignorePath in `.renovaterc.json5` excludes — so the old workflow's `RENOVATE_HOST_RULES` ghcr.io rule was dropped with no behavior change. Follow-up recipe if a package becomes private: mount a `renovateConfig` ConfigMap whose config.js reads a token from `process.env` (the operator already envFrom-injects the minted `RENOVATE_TOKEN` into job pods) and source the credential via ExternalSecret; VERIFY-RUNTIME first whether GHCR accepts a GitHub App installation token for docker auth.
- **Repository-cache (clone-time) persistence.** Renovate's repository cache supports local or s3 backends only (`lib/util/cache/repository/impl/cache-factory.ts`); the remote LOOKUP cache is the redisUrl path taken here with valkey. A cache PVC is possible without operator changes via `spec.extraVolumes`/`extraVolumeMounts` (the CRD rejects hostPath). Options: a `block-ssd-ec-2-1` PVC (RBD, erasure-coded 2+1 — the smallest Ceph footprint, matching the owner's storage hint; RWO, so parallelism 3 would need single-node pinning and a node failure stalls Renovate), a `file-ec-2-1` CephFS PVC (RWX, no contention, 1.5x raw overhead — the owner asked that the CephFS choice not be made silently), or S3 via the cluster's RGW (no PVC; needs a credentials secret and a netpol egress path to RGW, a shared-infra change). Deferred to a follow-up; the `block-ssd-ec-2-1` option is recommended if repo-cache persistence is wanted.
- **`crd.mode: hook` (the chart default).** The chart offers no way to label CRD-hook job pods, so the unlabelled hook job could not opt into the label-based apiserver netpol and cluster default-deny would block its API-server access; hook mode would force a namespace-wide netpol exception. Rejected in favour of template mode, which removes the hook job entirely.
- **A separate `renovate-operator` namespace.** The repo convention is one app per namespace; operator, jobs, and credentials belong together. Rejected.
- **The 2023 app-template CronJob/Deployment approach.** Would reintroduce manual secrets and no token rotation. Rejected.

Reference deployments in `bjw-s-labs/home-ops` and `joryirving/home-ops` informed the pattern, but this repo's conventions took priority: single namespace, `OCIRepository` `chartRef`, 1Password store, label-based netpols, restricted PSA.

## Consequences

- Renovate runs are plain in-cluster Jobs, visible through `kubectl`, retained for 24 hours, and reconciled by Flux like every other app.
- GitHub App tokens auto-rotate; no long-lived token is stored in the cluster.
- Runs are subject to the cluster's default-deny network policies, restricted PSA, and the operator policy engine; the UI is internal-only (VPN), and the only public surface is the authenticated `/webhook` path.
- Network policy is label-driven for cluster paths, plus one same-namespace CNP for this app; the Helm release secret now carries the CRDs and sits near 79% of etcd's per-key limit; watch the headroom as CRDs grow.
- Manual triggers move from `workflow_dispatch` inputs to `RenovateJob` annotations (`renovate-operator.mogenius.com/discovery`, `schedule-all`, `schedule`); the operator removes each annotation after acting.
- The GitHub Actions repository cache is gone. The cross-run lookup cache now persists in the bundled valkey: RAM only, lost on valkey restart — acceptable for a cache, with no backups and no Ceph usage. Repository-cache (clone-time) persistence is a follow-up; see Considered Options for the three options.
- The git author is no longer in Git: forks of this repo get no author value and their RenovateJob cannot run until they provide their own 1Password fields.
- Valkey adds one pod (256Mi memory request and limit); the operator reads its password from the `renovate-valkey-auth` Secret, so no password material enters Git or the release manifest.
- On first deploy the operator and valkey pods wait until the ExternalSecrets sync after the 1Password fields exist; the wait is visible and self-healing.
- The Docker Hub rate-limit risk that ended the 2023 attempt is unchanged; no registry credentials are configured yet. Adding Docker Hub credentials is a possible follow-up.
- Config changes apply at the next hourly run; the push-triggered run on Renovate config changes is gone.
- The operator UI is reachable from the VPN for browsing discovered projects and triggering runs. GitHub can deliver PR events to the authenticated `/webhook` path once the user registers the GitHub-side webhook; until then, runs start on schedule or via annotations. UI authentication (Authentik OIDC) remains a possible follow-up.
- Renovate job pods do not set a runtime class in this change, although they clone and process arbitrary repository content. Follow-up: set `spec.runtimeClassName: kata` (or gvisor) on the `RenovateJob` after a runtime compatibility test in the cluster.
- Renovate job containers use a writable root filesystem. This is the operator's hardened default, and Renovate needs writable paths (the scratch emptyDir at `/tmp`); the restricted PSA does not require a read-only root filesystem. Revisit if a writable-path audit changes this.
