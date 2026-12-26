# ADR-0008: Replace Piped with Invidious as the YouTube Frontend

## Status

Accepted

## Date

2026-12-20

## Deciders

Repo owner (JJGadgets / jj) directed the change via the task objective: replace Piped as the cluster's privacy-friendly YouTube frontend with Invidious, deploying Invidious ALONGSIDE Piped — Piped is explicitly NOT deleted in this change and is retained until a later, separate decommission + DNS cutover. The owner also made three explicit sub-decisions recorded here: (1) a one-time migration of Piped subscriptions into Invidious will be performed out-of-band by the owner and must not be committed to the repo as runnable steps; (2) exposure stays internal-only, with public/Cloudflare exposure deliberately deferred to a follow-up; (3) the canonical `kube/templates/test/` scaffold is the base, with the deviations listed in Decision justified inline. The agent documented the decision for traceability.

## Context

The biohazard cluster runs Piped (`kube/deploy/apps/piped/`, TeamPiped/Piped-Backend, Java/Hibernate) as its privacy-friendly YouTube frontend: an `app-template` HelmRelease with frontend/backend/ytproxy controllers, exposed via an nginx-internal Kubernetes Ingress — the app-template `ingress:` key with `className: nginx-internal` and hosts `piped`, `pipedbackend`, and `pipedytproxy` (see the ingress section of `kube/deploy/apps/piped/app/hr.yaml`; Piped predates the template's Gateway API pattern) — a `piped-db` Kustomization provisioning a login role in the shared CNPG cluster `pg-home` from the `pguser` template (`kube/deploy/apps/piped/ks.yaml`), and an ExternalSecret from 1Password. Newer template-based apps, including the incoming Invidious app, instead use the template's `route:` key (a Gateway API HTTPRoute to the envoy-internal gateway). Piped's subscriptions key on YouTube `UC...` channel IDs (`users_subscribed(subscriber, channel)`; `unauthenticated_subscriptions`; `channels.uploader_id`).

The owner has decided to REPLACE Piped with Invidious (iv-org/invidious, Crystal) as the YouTube frontend. The replacement is additive: Invidious is deployed alongside Piped on its own hostname, and Piped stays in place until a later change decommissions it and cuts over DNS. This keeps the cutover reversible and avoids a second, riskier change during migration.

Facts verified against upstream releases, container registries, upstream docs, and this repo during the planning pass (2026-12):

1. **Invidious v2.20261114.0 is the latest stable release** (2026-11-14). Image `quay.io/invidious/invidious` tag `2.20261114.0`, digest `sha256:59c5548ec6028d453fead25ad2839bb630f706aed6be3fe6fe0720bd641a483c`. The main image runs as UID/GID 1000 (user `invidious`), listens on `:3000`, and serves health at `GET /api/v1/stats`.
2. **Invidious-companion is REQUIRED for video playback in this release.** Startup warns without it, and the official docs flag it as "MIGRATION NEEDED (NEW): Invidious companion". Image `quay.io/invidious/invidious-companion`; only date-based tags exist upstream (no stable semver), so it is pinned at tag `2026.11.27-2476628`, digest `sha256:1af9181595a226338ee3133cce04b34af4fd6491de12928496ec4df3067a181a`. The companion listens on `:8282` under base path `/companion`, serves health at `/healthz`, and needs `SERVER_SECRET_KEY` equal to the Invidious `invidious_companion_key` — exactly 16 characters — plus a writable cache dir `/var/tmp/youtubei.js`.
3. **Configuration is YAML via `INVIDIOUS_CONFIG` (or `INVIDIOUS_CONFIG_FILE`).** After config load, `INVIDIOUS_<OPTION>` env overrides apply to TOP-LEVEL options only (nested `db.*` options are not overridable); `database_url` takes precedence over `db.*`; `check_tables: true` auto-creates/repairs the schema; `hmac_key` is mandatory.
4. **An official Helm chart exists (`iv-org/invidious-helm-chart`) but is not used.** The repo standard for new apps is the bjw-s `app-template` chart (`kube/templates/test/`); the official chart bundles a legacy `inv-sig-helper` sidecar and an `--migrate` initContainer — patterns this repo avoids — and its own docs warn that `replicas > 1` can cause database deadlocks, forcing `replicas: 1` anyway.
5. **Piped and Invidious share a migration common ground: both key subscriptions on YouTube `UC...` channel IDs.** Piped stores them as rows; Invidious stores them as a `text[]` array in `users.subscriptions`. Passwords use different hashing schemes, so accounts/passwords are NOT migratable — a fresh Invidious account is created and subscriptions imported. Invidious has built-in subscription import (YouTube/NewPipe/FreeTube) and an import/export data page, which covers the one-time owner-performed migration (see Consequences; no migration steps are committed to this repo by owner directive).
6. **Repo conventions that shape the deployment.** New apps follow `kube/templates/test/` (bjw-s app-template via app-local OCIRepository, KS-namespace convention with a `vars.yaml` provider); `pg-home` is the shared CNPG cluster for sensitive/personal home data per the `.agents/cnpg.md` decision table, and Piped already uses it; TLS to CNPG uses `verify-ca` with the auto-pushed `pg-home-ca` CA secret (immich precedent); template-based apps are exposed via the `route:` key — a Gateway API HTTPRoute to the envoy-internal gateway on their own hostname — with k8s-gateway auto-creating the DNS record; cluster Reloader runs with `autoReloadAll: true` so no Reloader annotations are added (AGENTS rule 15); no app is exposed externally unless explicitly stated (`.agents/security.md`); images are digest-pinned and Renovate-tracked (AGENTS rules 3-4).

## Decision Drivers

- Owner directive: replace Piped with Invidious as the YouTube frontend, additively — Piped retained until a later decommission + DNS cutover.
- Privacy/anti-tracking frontend requirements are met by Invidious (no Google-tracked frontend, own accounts), and the owner prefers Invidious going forward.
- Pin everything (AGENTS rules 3-4): one registry digest per image, Renovate-managed; companion has no semver tags, so its date tag is pinned by digest.
- Security first (AGENTS rule 6): non-root, read-only rootfs, dropped capabilities, least-privilege egress to YouTube only, internal-only exposure, explicit `secretKeyRef` secret consumption, no service-account token.
- Repo standard over upstream convention: bjw-s app-template scaffold from `kube/templates/test/` rather than the official Invidious chart (AGENTS rules 12-13); every deviation from the template is recorded with justification.
- Reuse existing shared infrastructure: `pg-home` CNPG cluster via the `pguser` template, envoy-internal gateway, k8s-gateway DNS, external-secrets from 1Password, cluster Reloader (AGENTS rule 13).
- Reversibility: `git revert` removes the new Kustomizations; Piped is untouched, so rollback is trivial and the cutover decision stays open.
- No committed migration machinery: the owner performs the subscription migration out-of-band; the repo carries no SQL or step-by-step migration instructions.

## Scope

In scope: the decision to deploy Invidious (main + companion controllers) alongside Piped under `kube/deploy/apps/invidious/` from the `kube/templates/test/` scaffold; the chart choice (app-template 5.4.0 vs the official Invidious chart) and its rejected alternatives; image pinning for both images; database placement on `pg-home` via the `pguser` template; internal-only exposure on a dedicated hostname; the no-PVC decision; the security posture and netpol opt-in labels; the ExternalSecret layout; and the strategic (non-runnable) subscription-migration note.

Out of scope: any change to Piped (`kube/deploy/apps/piped/` is untouched, including its hostnames, Kustomizations, and secrets); Piped decommission and DNS cutover (a later, separate change); public/Cloudflare exposure of Invidious (deliberately deferred); the concrete subscription import mechanics (owner-performed out-of-band, not committed); `pg-home` cluster changes; envoy-internal gateway changes; k8s-gateway changes; Reloader configuration; Renovate configuration beyond the existing image-pinning presets.

## Considered Options

Central decision — the YouTube frontend going forward:

1. **Status quo: keep Piped only.** Rejected: the owner explicitly prefers Invidious and directed the replacement; retaining Piped alone does not satisfy the directive.
2. **Deploy Invidious alongside Piped; decommission Piped in a later change. (Chosen.)** Additive, reversible, and it separates the risky DNS cutover from the deployment change; the owner can verify Invidious (including playback via the companion) before any Piped removal.
3. **Replace Piped in place: delete Piped and expose Invidious on Piped's hostnames now.** Rejected: couples deployment with cutover, destroys the rollback path, and would break existing Piped bookmarks/clients mid-migration; the owner explicitly directed that Piped is NOT deleted in this change.

Sub-decisions:

4. **Chart: bjw-s app-template (repo standard) vs the official `iv-org/invidious-helm-chart`.** Official chart rejected: it bundles a legacy `inv-sig-helper` sidecar and an `--migrate` initContainer (patterns this repo avoids), deviates from the `kube/templates/test/` scaffold (AGENTS rule 12), and still forces `replicas: 1` per its own DB-deadlock warning. app-template chosen.
5. **Database: shared `pg-home` via the `pguser` template vs `pg-default` vs a dedicated CNPG cluster.** `pg-home` chosen per the `.agents/cnpg.md` decision table (subscriptions are sensitive/personal home data) and because Piped already uses it, keeping the migration source and target on the same cluster boundary; `pg-default` is for less sensitive data; a dedicated cluster adds shared-infrastructure cost without a demonstrated need (AGENTS rule 13).
6. **Exposure: internal-only envoy-internal HTTPRoute on its own hostname vs public Cloudflare exposure as Piped had.** Internal-only chosen: no app is exposed externally unless explicitly stated (`.agents/security.md`), and the owner deferred public exposure to a follow-up. Piped's hostnames are untouched.
7. **Persistence: template's `<app>-pvc` VolSync Kustomization vs dropping it.** Dropped: Invidious is stateless apart from Postgres (the official compose mounts no invidious volume), and the only state — the database — is backed up by CNPG barman to RGW plus the nightly NAS dump. Keeping a PVC would add storage and backup surface for data that does not exist.

## Decision

We will deploy Invidious v2.20261114.0 as the cluster's new YouTube frontend alongside the untouched Piped deployment, from the canonical `kube/templates/test/` scaffold under `kube/deploy/apps/invidious/`, with the following decisions:

**1. App structure and chart.** A `kube/deploy/apps/invidious/` app directory following the template: own Namespace, `vars.yaml` provider (KS-namespace convention), app-local OCIRepository, and an `app-template` HelmRelease at chart version **5.4.0** — the latest stable, versus the template's pinned 5.0.1. This deviation is justified by AGENTS rule 3 ("use latest"), render-verified, and Renovate-tracked. The official Invidious Helm chart is rejected (Considered Options 4).

**2. Controllers and images (both digest-pinned, AGENTS rule 4).**
- `invidious` controller: `quay.io/invidious/invidious:2.20261114.0@sha256:59c5548ec6028d453fead25ad2839bb630f706aed6be3fe6fe0720bd641a483c`, `replicas: 1`, container port 3000, probes on `GET /api/v1/stats`.
- `companion` controller: `quay.io/invidious/invidious-companion:2026.11.27-2476628@sha256:1af9181595a226338ee3133cce04b34af4fd6491de12928496ec4df3067a181a` (date-based tag; no stable semver exists upstream), `replicas: 1`, container port 8282, probes on `GET /healthz`. The companion is REQUIRED for video playback in this release (Context item 2), so it is a first-class second controller, not an optional sidecar. Its writable cache dir `/var/tmp/youtubei.js` is an emptyDir.

**3. Configuration.** YAML config supplied via the `INVIDIOUS_CONFIG` env var, with top-level `INVIDIOUS_<OPTION>` overrides only where needed (nested `db.*` cannot be overridden; `database_url` takes precedence). `hmac_key` is set from the ExternalSecret; `check_tables: true` lets Invidious create/repair its schema on first start; `invidious_companion_key` is exactly 16 characters and is shared with the companion as `SERVER_SECRET_KEY` (Context items 2-3).

**4. Database.** A `invidious-db` Kustomization renders the `pguser` template into the shared CNPG cluster `pg-home` (same pattern as `piped-db`, `kube/deploy/apps/piped/ks.yaml`), with the KS labeled `db.home.arpa/pg: pg-home`. Connections use TLS `verify-ca` with the auto-pushed `pg-home-ca` CA secret (immich precedent), and `database_url` points at `pg-home-rw.pg.svc.cluster.local`.

**5. Exposure.** Internal-only: an envoy-internal HTTPRoute on Invidious's OWN hostname (substitution `${APP_DNS_INVIDIOUS}`; Piped's `piped`/`pipedytproxy`/`pipedbackend` hostnames are untouched), with k8s-gateway auto-creating the DNS record. Public/Cloudflare exposure is deliberately deferred to a follow-up — no app is exposed externally unless explicitly stated.

**6. Persistence.** The template's `<app>-pvc` VolSync Kustomization is DROPPED: Invidious is stateless apart from Postgres, and the database is backed up by CNPG barman to RGW plus the nightly NAS dump (Considered Options 7).

**7. Security posture.** `readOnlyRootFilesystem: true`; `runAsNonRoot` UID/GID 1000 (the image's `invidious` user); drop ALL capabilities; seccomp `RuntimeDefault`; `hostUsers: false` (internal-only); `automountServiceAccountToken: false`; `dnsConfig` `ndots: 1`. Netpol opt-in labels: `ingress.home.arpa/envoy-internal: allow` (envoy-internal ingress), `db.home.arpa/pg: pg-home` (CNPG access), `egress.home.arpa/internet-https: allow` (443-only least-privilege egress to YouTube/Quay-adjacent HTTPS; no other egress). No Reloader annotations — the cluster Reloader runs with `autoReloadAll: true` (AGENTS rule 15).

**8. Secrets.** An ExternalSecret sourced from the 1Password item `invidious - biohazard`, exposing `APP_DNS_INVIDIOUS`, `INVIDIOUS_HMAC_KEY`, and `INVIDIOUS_COMPANION_KEY` (exactly 16 chars). No `envFrom`: every secret is consumed via explicit `secretKeyRef` (least privilege, mirroring the mindwtr precedent in ADR-0006).

**9. Piped is retained.** `kube/deploy/apps/piped/` is unchanged. Piped remains the active YouTube frontend until a later, separate change performs the decommission + DNS cutover. A one-time export/import of YouTube channel IDs will migrate Piped subscriptions into a fresh Invidious account, performed out-of-band by the owner (Consequences; no commands or step-by-step instructions are committed to this repo by owner directive).

## Rationale

- Additive deployment is the reversible choice: Invidious and Piped coexist on separate hostnames, so the owner can validate playback, accounts, and subscription import before any DNS cutover, and `git revert` cleanly removes Invidious while Piped keeps serving.
- app-template over the official chart keeps the app inside the repo's canonical scaffold and conformance machinery (AGENTS rule 12), avoids the legacy sidecar/initContainer patterns, and avoids the official chart's `replicas > 1` DB-deadlock constraint by pinning `replicas: 1` explicitly — which is also the right scale for a personal frontend.
- app-template 5.4.0 (latest stable) over the template's 5.0.1 pin follows AGENTS rule 3 and was render-verified; Renovate keeps it current like every other chart pin.
- The companion controller is a functional requirement, not scope creep: without it this release cannot play videos (Context item 2), so shipping Invidious without it would ship a broken frontend. Its 16-char secret constraint is enforced at the ExternalSecret/1Password field level and documented here.
- `pg-home` is the documented home for sensitive personal data (`.agents/cnpg.md` decision table) and already hosts Piped's subscriptions, keeping source and target on the same cluster and backup path. Reusing the `pguser` template and the `piped-db` Kustomization pattern adds no new shared infrastructure (AGENTS rule 13).
- Dropping the PVC is justified by verified statelessness (official compose mounts no invidious volume) and by the existing CNPG backup chain; a PVC would be dead weight and an extra VolSync/backup surface.
- Internal-only exposure follows the repo's security default (no external exposure unless explicitly stated) and defers the Cloudflare decision to a follow-up where it can be weighed on its own; the own-hostname route keeps Piped's Ingress untouched.
- Explicit `secretKeyRef` consumption and no service-account token keep the secret blast radius minimal and match the repo's least-privilege secret practice (ADR-0006 precedent).
- The subscription-migration note is kept strategic because the owner explicitly does not want migration steps in the repo; the common ground (both systems key subscriptions on YouTube `UC...` channel IDs) makes a one-time export/import feasible, and Invidious's built-in import/export covers it.

## Consequences

Positive:

- A second, privacy-friendly YouTube frontend (Invidious, with its own accounts and built-in subscription import/export) runs in-cluster while Piped keeps serving — zero downtime, zero breakage of existing Piped clients during the transition.
- Both images are digest-pinned and Renovate-managed; the companion requirement for playback is captured explicitly, so a future Renovate bump cannot silently drop playback support.
- Invidious lands on the documented shared-infrastructure paths (`pg-home`, envoy-internal, k8s-gateway, external-secrets, cluster Reloader) with no new cluster components.
- Rollback is a single `git revert`; nothing about Piped changes, so the fallback path is always live.

Negative or limiting:

- Two YouTube frontends run concurrently until the later cutover, doubling the idle resource footprint (two databases on `pg-home`, two sets of controllers) and temporarily splitting subscription state across Piped rows and Invidious's `users.subscriptions` array.
- The companion image has no stable semver tags; Renovate tracking relies on the date tag + digest pin, and future companion/Invidious version skew must be watched (upstream requires the companion to match the release line).
- `replicas: 1` is fixed (official-chart DB-deadlock warning plus personal-scale need); a node drain or rollout restart means brief frontend unavailability.
- Public exposure is absent until the follow-up; clients reach Invidious only inside the cluster (or via whatever internal path the owner chooses later).
- Accounts are NOT migrated (different password hashing); the owner creates a fresh Invidious account and imports subscriptions. Any Piped-side user accounts, playlists beyond subscriptions, or session data are left behind.

Neutral or operational:

- The one-time subscription migration (export YouTube channel IDs from Piped, import into the fresh Invidious account) is performed out-of-band by the owner; no migration commands, SQL, or step-by-step instructions are committed to this repo by owner directive.
- Piped decommission + DNS cutover is a separate future change; when it happens it should reference this ADR (and its own ADR) and remove `kube/deploy/apps/piped/` plus its Kustomization, ExternalSecret, and hostname records.
- If public exposure is ever wanted, it is a deliberate follow-up change (Cloudflare/envoy-external wiring), not a silent extension of this decision.
- Secret rotation needs no app-side action: cluster Reloader `autoReloadAll: true` rolls consumers of the changed Secret (AGENTS rule 15).

## Pros and Cons of the Options

### 1. Keep Piped only (status quo)

- Pros: zero change, zero migration, zero risk.
- Cons: does not satisfy the owner's explicit directive to move to Invidious; forgoes Invidious's account/import/export model.
- Rejected by owner directive.

### 2. Deploy Invidious alongside Piped; decommission later (chosen)

- Pros: additive and fully reversible; Piped keeps serving until the owner validates Invidious; the DNS cutover is isolated into a later, separately reviewable change; subscription migration can happen on the owner's schedule without cluster pressure.
- Cons: temporary double footprint and split subscription state; the cutover remains pending until a follow-up change.
- Chosen: satisfies the directive with the lowest risk and a clean rollback.

### 3. In-place replacement with immediate Piped deletion and hostname cutover

- Pros: no double footprint; single end state immediately.
- Cons: couples deployment with cutover and destroys the rollback path; breaks existing Piped clients/bookmarks mid-migration; contradicts the owner's explicit "do NOT delete Piped" instruction.
- Rejected.

### 4. Official `iv-org/invidious-helm-chart`

- Pros: upstream-maintained; knows Invidious internals.
- Cons: bundles a legacy `inv-sig-helper` sidecar and `--migrate` initContainer (patterns this repo avoids); deviates from the `kube/templates/test/` scaffold and KS-namespace conformance (AGENTS rule 12); its own docs warn `replicas > 1` can cause DB deadlocks, so it forces the same `replicas: 1` this design pins anyway.
- Rejected in favor of the repo-standard app-template.

### 5. Dedicated CNPG cluster for Invidious

- Pros: full isolation of Invidious data.
- Cons: new shared-infrastructure component without a demonstrated need (AGENTS rule 13); `.agents/cnpg.md` assigns sensitive personal home data to `pg-home`, where Piped's subscription data already lives — keeping source and target together simplifies the migration and the backup story (barman to RGW + nightly NAS dump).
- Rejected in favor of shared `pg-home` via the `pguser` template.

### 6. Keep the template's `<app>-pvc` VolSync Kustomization

- Pros: template conformance with no deviation to justify.
- Cons: Invidious is stateless apart from Postgres (official compose mounts no invidious volume), so the PVC would hold no data while adding a VolSync replication and backup surface; the database's backup chain already covers the only state.
- Rejected; the deviation is recorded in Decision item 6.

## Links

Upstream sources (verified during the planning pass, 2026-12):

- Invidious releases: https://github.com/iv-org/invidious/releases (latest stable v2.20261114.0, 2026-11-14)
- Main image: `quay.io/invidious/invidious:2.20261114.0@sha256:59c5548ec6028d453fead25ad2839bb630f706aed6be3fe6fe0720bd641a483c`
- Companion image: `quay.io/invidious/invidious-companion:2026.11.27-2476628@sha256:1af9181595a226338ee3133cce04b34af4fd6491de12928496ec4df3067a181a` (date-based tags only)
- Companion requirement: upstream startup warning + official docs "MIGRATION NEEDED (NEW): Invidious companion" (companion listens `:8282`, base path `/companion`, health `/healthz`, `SERVER_SECRET_KEY` == `invidious_companion_key`, exactly 16 chars, cache `/var/tmp/youtubei.js`)
- Configuration semantics: `INVIDIOUS_CONFIG` YAML; top-level-only `INVIDIOUS_<OPTION>` overrides; `database_url` precedence; `check_tables`; mandatory `hmac_key` (upstream config docs)
- Official chart (rejected): https://github.com/iv-org/invidious-helm-chart (legacy inv-sig-helper sidecar, --migrate initContainer, replicas>1 DB-deadlock warning)
- Piped backend (migration source): https://github.com/TeamPiped/Piped-Backend (Java/Hibernate; `users`, `users_subscribed`, `unauthenticated_subscriptions`, `channels` — subscriptions key on YouTube `UC...` channel IDs)

Repository references:

- Current Piped deployment (untouched): `kube/deploy/apps/piped/` (`ks.yaml` piped-db via pguser template; `app/hr.yaml` controllers and nginx-internal Ingress section with hosts piped/pipedbackend/pipedytproxy; netpol opt-in labels)
- Canonical scaffold: `kube/templates/test/` (app-local OCIRepository, `vars.yaml` provider, `<app>-pvc`/`<app>-db` Kustomizations)
- Database placement decision table: `.agents/cnpg.md` (personal/home data -> shared `pg-home`; consumers list includes piped)
- Netpol opt-in labels: `ingress.home.arpa/envoy-internal: allow` (CCNP `ingress-from-envoy-internal` in `kube/deploy/core/ingress/envoy-gateway/app/netpol.yaml`), `egress.home.arpa/internet-https: allow` (`kube/deploy/core/_networking/cilium/netpols/labelled-allow-egress.yaml`, 443-only), `db.home.arpa/pg` KS label
- Reloader default: `kube/deploy/core/reloader/app/hr.yaml` (`autoReloadAll: true`; AGENTS rule 15)
- Governance: `AGENTS.md` (rules 3-4 pinning, 6 security, 12 scaffold/conformance, 13 scope discipline, 15 cluster defaults), `.agents/security.md` (no external exposure unless stated), `.agents/app-deployment.md`

Related ADRs:

- [ADR-0006](0006-host-mindwtr-mcp-in-mindwtr-helmrelease.md) — precedent for explicit `secretKeyRef` secret consumption (no `envFrom`) and app-template controller layout; unchanged.
- [ADR-0007](0007-serve-qwen3-asr-realtime-on-the-tesla-t4.md) — Deciders phrasing precedent (owner-directed change, agent documenting for traceability); unaffected.
- No prior ADR governs the YouTube frontend; this record is initial for this topic. Piped's original deployment predates the ADR series and is unchanged.

## Follow-Ups

- **Owner-performed subscription migration (out-of-band):** a one-time export/import of YouTube channel IDs moves Piped subscriptions into a fresh Invidious account. No commands or migration steps are committed to this repo by owner directive.
- **Piped decommission + DNS cutover (separate future change):** remove `kube/deploy/apps/piped/`, its Kustomizations, ExternalSecret, and hostname records only after the owner confirms Invidious parity; that change should reference this ADR.
- **Public exposure (optional follow-up):** if external access is ever wanted, wire Cloudflare/envoy-external explicitly as its own change; do not extend this decision silently.
- Watch companion/Invidious version pairing on Renovate bumps: the companion must track the Invidious release line, and its date-tag-only scheme needs the digest pin maintained.
- Implementation tracking lives outside this ADR (manifests under `kube/deploy/apps/invidious/`, the master kustomization entry, and the ExternalSecret manifest).
- No follow-up ADR is expected unless the frontend choice, exposure model, or database placement changes; any such change would supersede or amend this record via a new ADR.
