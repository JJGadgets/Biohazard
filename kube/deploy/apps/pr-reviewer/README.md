# Self-hosted PR reviewer on Biohazard

This app runs [misospace/pr-reviewer-action](https://github.com/misospace/pr-reviewer-action)
**operator mode**, with its own GitHub App, Flux HelmRelease, PostgreSQL,
and ephemeral Kubernetes Jobs. It does **not** use GitHub ARC/Actions
runners, or publish any `llmkube-router` endpoint. GitHub delivers review
events to the controller's public webhook intake over HTTPS; polling
reconciliation stays enabled as a fallback.

## Runtime and trust boundary

1. GitHub delivers webhook events to the controller's public HTTPS
   hostname, guarded by the `X-Hub-Signature-256` HMAC secret. The
   controller also polls **only** `JJGadgets/Biohazard` via its GitHub App
   every five minutes; `allowlist` + `discovered-default: adopt` permits
   only that repository and cannot be widened by PR-authored config. The
   instance declares exactly one forge platform (`github`), so the
   webhook intake and the reconcile polling serve the same platform.
2. An in-cluster controller schedules one hardened worker Job per review.
   The worker has **no Kubernetes API token**, uses the upstream restricted
   PodSpec, and shares CephFS RWX run/workspace claims with the controller.
   The controller alone has namespace-scoped Job and ephemeral-Secret RBAC.
3. Each worker reaches `http://llmkube.llmkube.svc.cluster.local/v1` via
   service DNS and port 8080, permitted by the matching Cilium egress and
   router ingress policies. The reviewer exposes no other Service, Gateway
   route, or NodePort; the llmkube-router endpoint stays internal.
4. The webhook intake is the only public surface. An HTTPRoute on the
   envoy-external `public` listener forwards to the controller's webhook
   Service; the controller verifies the HMAC signature on every request
   and answers `401` otherwise. The admin/dashboard listener stays
   disabled.
5. GitHub egress uses the shared `egress.home.arpa/github` cluster policy:
   the controller carries that pod label and reaches the GitHub API and
   clone FQDNs over TLS. Worker Jobs keep the app-local egress policy and
   reach the GitHub API only, because clone and publish stay
   controller-side. The controller additionally reaches the Kubernetes API
   and `pg-home` through the existing opt-in cluster policies. DNS follows
   the cluster's default Cilium DNS policy. No broad Internet egress label
   is assigned.

**Security note:** The executor pins worker Jobs to a `runtimeClassName`
via the profile's `runtime-class-name` setting (#1422); this deployment sets
gVisor, matching the controller. Worker Jobs also use upstream
nonroot/seccomp/readonly-rootfs restrictions and PSS `restricted` in this
dedicated namespace. The pinned images are **linux/amd64-only**; don't
schedule this workload on ARM nodes.

## Versions and provenance

Both images and the Helm chart are pinned to upstream source commit
`1799b9f750a28764b0afc441a7e840acbfe50137`, from the successful
[upstream image build](https://github.com/misospace/pr-reviewer-action/actions/runs/44340992609)
on 2026-11-18. The controller and worker digests are recorded in
`app/hr.yaml`. The chart is loaded from the pinned GitRepository at
`deploy/charts/pr-reviewer` (chart 0.1.0, application 3.9.0).

## Prerequisites before Flux reconciliation

1. Create a GitHub App and install it on **JJGadgets/Biohazard**. Grant
   Metadata (read), Contents (read), Pull requests (read/write), Issues
   (read/write for sticky comments), and Checks/Commit statuses permissions
   only if the chosen publication mode uses them. Enable webhooks with
   these settings:

   - Payload URL: `https://<APP_DNS_PR_REVIEWER_WEBHOOK>/`
   - Content type: `application/json`
   - Events: **pull request** (GitHub sends a `ping` event when you save
     the form, which tests delivery)
   - Secret: the `WEBHOOK_SECRET` value from the 1Password item below

   The controller verifies the `X-Hub-Signature-256` HMAC secret on every
   delivery. Reconciliation polling stays enabled as a fallback. Obtain
   the numeric App ID and *installation* ID and a private PEM key.
   Restrict the installation to the single target repo. Validate the
   minimal permissions needed for the chosen review/publish configuration
   before enabling the App.
2. Provision a dedicated `pr-reviewer` database and non-superuser role on
   existing `pg-home`. The GitOps overlay adds that role and database to
   `kube/deploy/core/db/pg/clusters/home/ks.yaml`. Obtain the generated
   credential from the `pg` namespace and prepare a PostgreSQL DSN with
   TLS certificate verification to `pg-home`. **Do not put it in Git.**
3. Create a 1Password item named `pr-reviewer - biohazard` with the
   following exact field names (supply values, not quoted templates):

   | Field | Purpose |
   | --- | --- |
   | `GITHUB_APP_ID` | Numeric GitHub App ID |
   | `GITHUB_INSTALLATION_ID` | Numeric GitHub App installation ID |
   | `GITHUB_APP_PRIVATE_KEY` | Multiline GitHub App PEM |
   | `POSTGRES_DSN` | Dedicated PostgreSQL DSN (TLS verified) |
   | `MODEL_API_KEY` | Non-empty private model credential; required by reviewer runtime |
   | `WEBHOOK_SECRET` | HMAC signing secret for the GitHub webhook intake |

   Add `APP_DNS_PR_REVIEWER_WEBHOOK` to the cluster vars 1Password item
   (`.biohazard-vars`) with the other `APP_DNS_*` names. The name must be
   a subdomain of the cluster's public wildcard domain
   (`*.jjgadgets.tech`), which the Cloudflare tunnel routes to
   envoy-external. External Secrets
   creates `pr-reviewer-secrets` (PEM, DSN and model key), a separate
   `pr-reviewer-ids` Secret, and `pr-reviewer-webhook` (the webhook HMAC
   secret). **Only IDs and public DNS names are exposed to Flux postBuild
   substitution**; no credentials appear in HelmRelease objects or Git
   history.
4. Ensure `ghcr.io/misospace/pr-reviewer-{controller,worker}` images are
   pullable by cluster nodes (upstream notes GHCR packages may be private;
   attach a read-only registry pull Secret if necessary). The Helm chart
   requires source-controller to resolve its pinned bjw-s `common` chart
   dependency 5.3.0. The run/workspace claims use CephFS `file`
   `ReadWriteMany`; state uses `block` `ReadWriteOnce`.

The reviewer refuses to start if required credentials, configuration, or DB
access are unavailable. Deployment is incomplete until the prerequisites
are fulfilled; no credential or numeric GitHub App ID is fabricated here.

## Storage

The app defines three inline PVCs in `app/pvc.yaml` instead of a separate
VolSync-backed PVC Kustomization. `pr-reviewer-state` holds durable state on
`block` (RWO). `pr-reviewer-runs` and `pr-reviewer-workspace` hold shared run
and cache data on `file` (RWX), and both are regenerable from GitHub. These
StorageClasses match `.agents/storage.md`. All three claims carry
`kustomize.toolkit.fluxcd.io/prune: disabled`. Adding VolSync backup for
`pr-reviewer-state` through a separate PVC Kustomization is a deliberate
follow-up candidate, not part of this PR, to keep the change in scope.

## Network / operations

- `app/netpol.yaml`: a namespace-wide default-deny ingress policy
  (`endpointSelector: {}`, `ingress: []`) plus the worker egress policy.
  The worker policy and the llmkube exception below are **temporary**:
  they stay until upstream
  [misospace/pr-reviewer-action#1964](https://github.com/misospace/pr-reviewer-action/pull/1964)
  (merged 2026-12-10 as `9ef607a`) ships in a release and the app is
  re-pinned. No release contains the merge yet; latest `v3.11.2` predates
  it. The staged follow-up re-pins the chart and images to a release that
  contains `9ef607a` (full upgrade to chart >= 3.11.3 / common 5.4.0), adds
  `workerExecutor.podLabels` (`ai.internal/llmkube: allow`,
  `egress.home.arpa/github: allow`), deletes the worker policy, and
  reverts the llmkube exception.
- Controller egress uses shared cluster policies selected by pod labels:
  `egress.home.arpa/github`, `egress.home.arpa/apiserver`, and the
  `pg-home` opt-in (`db.home.arpa/pg`). The controller has no app-local
  egress policy.
- Webhook ingress: the controller pod carries
  `ingress.home.arpa/envoy-external: allow`, which opts it into the
  shared `ingress-from-envoy-external` cluster policy. `app/httproute.yaml`
  on the envoy-external `public` listener is the only public path to the
  controller.
- `kube/deploy/apps/llmkube/app/netpol.yaml`: narrow router ingress
  exception for **only** labeled worker Jobs in `pr-reviewer` namespace.
  Temporary, with the worker policy.
- `app/configmap.yaml`: deliberately empty evidence providers config,
  staged into the shared workspace claim by a startup initContainer. No
  repository-controlled commands or external evidence tools are enabled.
- The in-cluster controller admin/dashboard listener is disabled. Logs and
  Job state remain accessible through normal Kubernetes operations
  (RBAC-gated).
- The webhook secret is a startup environment snapshot. To rotate it:
  update `WEBHOOK_SECRET` in 1Password, wait for the ExternalSecret
  refresh, restart the controller, then update the GitHub App webhook
  secret. Expect a short window of `401` webhook deliveries; GitHub
  redelivers them. When rotating any other backing Secret, restart the
  controller: its credential environment is a startup snapshot.
- The upstream chart's own `networkPolicy` is intentionally disabled;
  generic port-443 rules would undermine the scoped cluster policies and
  would omit the HTTP model endpoint.
- Start with a test PR in `JJGadgets/Biohazard`; verify controller
  readiness, webhook delivery, GitHub reconciliation, ephemeral Jobs,
  pull-request publication, no access to unapproved cluster services, and
  that only the webhook path is reachable from outside.
- Fork PRs are governed by upstream fork privilege separation; verify
  the desired fork behavior before granting broader permissions.

Reference: [upstream self-hosted deployment runbook](https://github.com/misospace/pr-reviewer-action/blob/1799b9f750a28764b0afc441a7e840acbfe50137/docs/self-hosted-deployment.md).
