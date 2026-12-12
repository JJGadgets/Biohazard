# Paca (pinned to 0.22.3)

Internal-only AI-native project management tool. Deployed with the upstream Helm
chart (oci://ghcr.io/paca-ai/charts/paca, digest-pinned images) through an
app-local OCIRepository + Flux HelmRelease. See
docs/adr/0004-deploy-paca-app.md for the full decision record.

## Architecture

| Piece | What it is |
|-------|------------|
| paca-api | Go API (:8080), runs DB migrations, owns plugin installs |
| paca-web | React SPA (:3000), served by Caddy |
| paca-realtime | Socket.IO event hub (:3001) |
| paca-agent-runner | AI agent executor (:8080), creates goose sandbox pods |
| paca-gateway | Caddy reverse proxy (:80 public, :8080 internal plugin bundles) |
| paca-valkey | Bundled Valkey StatefulSet (:6379), session/pub-sub data |
| paca-sandbox | Chart-created namespace; one goose serve pod (:3284) per conversation |

- **Database**: dedicated CNPG cluster pg-paca (3 replicas, local-xfs, 20Gi),
  app-owned paca-db Kustomization. Credentials come from the CNPG-managed
  pg-paca-app Secret; the ExternalSecret composes DATABASE_URL from its
  username, password, and dbname keys (CNPG names the database itself).
  Effective backup: barman-cloud to the RGW bucket pg-paca via ScheduledBackup.
  The template's NAS pg_dump CronJob renders, but its Pod fails until the core
  template is fixed (it reads pguser credentials that dedicated clusters never
  create — identical for pg-authentik); that template fix is a follow-up.
- **Object storage**: Ceph RGW through ObjectBucketClaim paca-s3 (SC
  rgw-biohazard, bucket paca). The chart uses storage.provider=rustfs because
  the API only switches to path-style for any provider value except "s3", and
  RGW needs path-style. The gateway STORAGE_UPSTREAM env is injected through
  postRenderers because the chart only sets it for the bundled rustfs.
- **PVCs**: plugins store on the RWX file SC (paca-plugins, api writes and
  gateway reads); valkey data on file. No VolSync: chart-owned PVCs cannot be
  VolSync-template-backed without a two-owner conflict, and the data is
  re-installable (plugins) or ephemeral (valkey).
- **Auth**: native OIDC against authentik, registered at runtime in the Paca
  admin UI. The provider config is stored encrypted in the DB (ENCRYPTION_KEY).
  No envoy forward-auth: Paca keeps its own sessions, and extAuth would break
  git webhooks.
- **Ingress**: internal-only HTTPRoute paca on envoy-internal (sectionName
  internal) to paca-gateway:80. TLS ends at envoy; gateway.autoHttps=false;
  cookieSecure=true; trustedProxyHops=2 (envoy + Caddy each append XFF).
  WebSockets pass through (internal BackendTrafficPolicy requestTimeout 0s).
- **Storage public path**: the API signs presigned URLs against
  http://rook-ceph-rgw-biohazard.rook-ceph.svc:6953 (path-style) and rewrites
  the host to https://<APP_DNS_PACA>/storage. The gateway Caddyfile proxies
  /storage/* to STORAGE_UPSTREAM with header_up Host STORAGE_UPSTREAM, so the
  SigV4 host stays valid.
- **Network policies**: app-local CNPs give default-deny in paca (chart pods
  only) and paca-sandbox (all pods). Chart pods opt into shared paths with
  labels added by postRenderers: db.home.arpa/pg=pg-paca (api, agent-runner),
  s3.home.arpa/store=rgw-biohazard (api, agent-runner, gateway),
  authentik.home.arpa/oidc=allow (api), egress.home.arpa/github=allow (api),
  egress.home.arpa/apiserver=allow (agent-runner),
  ingress.home.arpa/envoy-internal=allow (gateway). No core netpol is touched.
- **PSA**: paca namespace enforces baseline (chart images run as root and the
  chart has no securityContext support; reactive-resume precedent).
  paca-sandbox is created by the chart without PSA labels.

## Before enabling (out-of-band steps)

1. **1Password vars**: add APP_DNS_PACA to the ".biohazard-vars" item and
   create the internal DNS record APP_DNS_PACA pointing at the
   envoy-internal LB IP.
2. **1Password secrets**: create item "paca - biohazard" with these exact
   fields:
   - SECRET_PACA_JWT_SECRET (strong random string)
   - SECRET_PACA_ADMIN_PASSWORD (admin login password)
   - SECRET_PACA_ENCRYPTION_KEY (exactly 64 hex characters; encrypts plugin
     secrets and LLM API keys at rest)
   - SECRET_PACA_INTERNAL_API_KEY (api <-> agent-runner shared key)
   - SECRET_PACA_VALKEY_PASSWORD (alphanumeric only; it goes raw into REDIS_URL)
   Later, after the authentik provider exists, also add AUTHENTIK_CLIENT_ID
   and AUTHENTIK_CLIENT_SECRET to the same item.
3. **authentik**: create an OAuth2/OpenID Connect provider and application for
   Paca. Confidential client, RS256, PKCE S256, scopes openid profile email,
   groups claim. Redirect URI: {publicUrl}/api/v1/auth/sso/{slug}/callback
   (copy the exact URI the Paca SSO dialog shows). Enable the group policy:
   GroupClaim "groups" with fallback "profile.groups" (open-webui precedent),
   AllowedGroups set to the homelab group.
4. **CNPG two-phase bootstrap** (see .agents/cnpg.md):
   - PHASE-1 (shipped): the paca-db Kustomization patches spec.bootstrap and
     spec.externalClusters out of the rendered Cluster pg-paca, because a new
     cluster with an empty bucket cannot recovery-bootstrap. CNPG runs initdb
     and creates an empty cluster.
   - PHASE-2 (follow-up commit): after the first base backup lands in the
     pg-paca bucket (daily ScheduledBackup at midnight, or trigger one with
     kubectl cnpg backup), remove the PHASE-1 patch to arm self-healing.
5. **Pre-merge checks**: bucket name "paca" must be free on RGW; anonymous
   pulls of the ghcr.io/paca-ai images must work.

## Runtime SSO registration (after first boot)

1. Log in to Paca as admin: the username is the chart value
   api.admin.username (default admin), set as a plain env; the password is
   ADMIN_PASSWORD from paca-secrets.
2. Register the OIDC provider in the admin UI:
   - Issuer: https://<APP_DNS_AUTHENTIK>/application/o/paca/
   - Client ID/Secret: from the 1Password item "paca - biohazard"
     (AUTHENTIK_CLIENT_ID/AUTHENTIK_CLIENT_SECRET)
   - Callback URI: copy it from the Paca SSO dialog and make sure authentik
     has the same redirect URI.
3. Keep group policy on (see above). Auto-provision ON; link-by-email is
   acceptable for this single-tenant instance. Leave SSO-only mode OFF at
   first so the admin password still works.

## Optional hardening

- paca-sandbox has no Pod Security labels (the chart creates it). Run
  task k8s:race-ns-pod-security NS=paca-sandbox PS=baseline to label it while
  it is being created. Sandboxes run the goose image; dockerInSandbox=false
  keeps privileged dind sidecars out.

## Residual risks

- Chart images run as root and the chart has no securityContext or
  runtimeClassName support, so gvisor/kata are not possible; PSA baseline is
  the floor for paca and paca-sandbox is unenforced until the race task runs.
- No VolSync for the plugins PVC or valkey; RGW attachments have no backup
  path beyond RGW's own redundancy.
- DATABASE_URL uses sslmode=require without CA pinning (the chart has no
  volume to mount pg-paca-ca); intra-cluster TLS is non-mandatory per
  AGENTS.md and 5432 is netpol-gated.
- postRenderers JSON6902 patches target chart-rendered resource names and env
  arrays; a chart upgrade that renames them can silently break labels,
  hostAliases, TZ, or STORAGE_UPSTREAM until the patches are re-targeted.
- The chart is 0.x: Renovate automerge is blocked, so chart updates need
  manual review.
- Rotating paca-secrets does not trigger a rolling restart by itself
  (secrets.existingSecret skips the checksum annotation); rollout manually.
- The provider=rustfs path-style trick and the STORAGE_UPSTREAM injection
  depend on current Paca code paths; an upstream refactor could invalidate
  them.

## Validation after deployment

- Confirm the paca-db Kustomization rendered Cluster pg-paca without
  bootstrap/externalClusters (PHASE-1) and that the Cluster reaches healthy
  state.
- Confirm the paca-secrets Secret exists in ns paca with the chart's key
  names (JWT_SECRET, ADMIN_PASSWORD, ENCRYPTION_KEY, INTERNAL_API_KEY,
  VALKEY_PASSWORD, DATABASE_URL, REDIS_URL, STORAGE_ACCESS_KEY_ID,
  STORAGE_SECRET_ACCESS_KEY).
- Confirm pods in paca and paca-sandbox are admitted and the CNPs deny
  unlabelled paths (Hubble or cilium monitor).
- Validate the effective HelmRelease and Kustomizations with flux-local or
  flate; no live cluster verification is performed by this PR.
