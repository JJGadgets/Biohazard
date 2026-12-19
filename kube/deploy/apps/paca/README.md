# Paca (pinned to 0.23.0)

Internal-only AI-native project management tool. Deployed through the repo-standard
bjw-s app-template chart (oci://ghcr.io/bjw-s-labs/helm/app-template, tag 5.0.1,
digest-pinned images) via an app-local OCIRepository + Flux HelmRelease. See
docs/adr/0007-rework-paca-deploy-on-app-template-chart.md for the full
decision record.

## Architecture

| Piece | What it is |
|-------|------------|
| paca-api | Go API (:8080), runs DB migrations, owns plugin installs |
| paca-web | React SPA (:3000), served by Caddy |
| paca-realtime | Socket.IO event hub (:3001) |
| paca-agent-runner | AI agent executor (:8080), creates goose sandbox pods |
| paca-gateway | Caddy reverse proxy (:80 public, :8080 internal plugin bundles) |
| paca-valkey | Valkey Deployment (:6379), session/pub-sub data |
| paca-sandbox | Repo-owned namespace; one goose serve pod (:3284) per conversation |

- **Database**: dedicated CNPG cluster pg-paca (3 replicas, local-xfs, 20Gi),
  app-owned paca-db Kustomization. Credentials come from the CNPG-managed
  pg-paca-app Secret; the ExternalSecret composes DATABASE_URL from its
  username, password, and dbname keys (CNPG names the database itself).
  Effective backup: barman-cloud to the RGW bucket pg-paca via ScheduledBackup.
  The template's NAS pg_dump CronJob renders, but its Pod fails until the core
  template is fixed (it reads pguser credentials that dedicated clusters never
  create — identical for pg-authentik); that template fix is a follow-up.
- **Object storage**: Ceph RGW through ObjectBucketClaim paca-s3 (SC
  rgw-biohazard, bucket paca). paca-api has no non-S3 storage backend, so the API
  talks S3 path-style to rook-ceph-rgw-biohazard.rook-ceph.svc:6953
  (STORAGE_PROVIDER=rustfs keeps ForcePathStyle on: any provider value except
  "s3" makes the API use path-style, which RGW needs). The gateway
  STORAGE_UPSTREAM is a native app-template value now, so no postRenderers patch
  is needed for it.
- **PVCs**: paca-plugins (file, RWX, 5Gi, VolSync-backed) holds installed plugin
  state, which the api writes and the gateway reads; paca-valkey-data (block-2,
  RWO, 5Gi) is ephemeral Valkey session/event data and is not backed up. The
  plugins PVC comes from the paca-plugins-pvc Kustomization; there is no
  paca-data PVC — app object data lives in the RGW bucket.
- **Auth**: native OIDC against authentik, registered at runtime in the Paca
  admin UI. The provider config is stored encrypted in the DB (ENCRYPTION_KEY).
  No envoy forward-auth: Paca keeps its own sessions, and extAuth would break
  git webhooks.
- **Ingress**: internal-only HTTPRoute paca on envoy-internal (sectionName
  internal) to paca-gateway:80. TLS ends at envoy; the gateway Caddy serves plain
  HTTP behind it (SITE_ADDRESS ":80"); cookieSecure=true; trustedProxyHops=2
  (envoy + Caddy each append XFF). WebSockets pass through (internal
  BackendTrafficPolicy requestTimeout 0s).
- **Storage public path**: the API signs presigned URLs against
  http://rook-ceph-rgw-biohazard.rook-ceph.svc:6953 (path-style) and rewrites
  the host to https://<APP_DNS_PACA>/storage. The gateway Caddyfile proxies
  /storage/* to STORAGE_UPSTREAM with header_up Host STORAGE_UPSTREAM, so the
  SigV4 host stays valid.
- **Network policies**: app-local CNPs give default-deny in paca (paca pods only)
  and paca-sandbox (all pods). Pod labels opt into shared paths:
  db.home.arpa/pg=pg-paca (api, agent-runner), s3.home.arpa/store=rgw-biohazard
  (api, agent-runner, gateway — opts the pods into the rook-ceph RGW netpol),
  authentik.home.arpa/oidc=allow (api), egress.home.arpa/github=allow (api),
  egress.home.arpa/apiserver=allow (agent-runner),
  ingress.home.arpa/envoy-internal=allow (gateway). No core netpol is touched.
- **PSA**: both paca and paca-sandbox enforce baseline and are repo-owned (ns.yaml),
  so the labels apply from creation. Upstream images run as root (the api entrypoint
  chowns plugin dirs, Caddy, agent-runner, goose), so baseline is the strictest
  level that fits. The agent-runner alone mounts its ServiceAccount token
  (automountServiceAccountToken) to manage sandbox pods.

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
   and AUTHENTIK_CLIENT_SECRET to the same item. Storage credentials are not
   1Password fields: the ObjectBucketClaim generates them in-cluster.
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
   pulls of the ghcr.io/paca-ai images must work. The CNPG pg-paca bucket is
   still used for database backups.
6. **Sandbox egress residual check**: confirm the 1Password-resolved pod and
   service CIDRs (IP_POD_CIDR_*) and the internal LB CIDR (IP_LB_INTERNAL_CIDR)
   sit inside RFC1918, because sandbox egress blocks only RFC1918 plus
   169.254.0.0/16 and 100.64.0.0/10.

## Runtime SSO registration (after first boot)

1. Log in to Paca as admin: the username is ADMIN_USERNAME (admin), set as a
   plain env; the password is ADMIN_PASSWORD from paca-secrets.
2. Register the OIDC provider in the admin UI:
   - Issuer: https://<APP_DNS_AUTHENTIK>/application/o/paca/
   - Client ID/Secret: from the 1Password item "paca - biohazard"
     (AUTHENTIK_CLIENT_ID/AUTHENTIK_CLIENT_SECRET)
   - Callback URI: copy it from the Paca SSO dialog and make sure authentik
     has the same redirect URI.
3. Keep group policy on (see above). Auto-provision ON; link-by-email is
   acceptable for this single-tenant instance. Leave SSO-only mode OFF at
   first so the admin password still works.

## The mcp component (off by default)

paca 0.23.0 adds an mcp component (remote MCP server for Claude connectors). It
ships off by default and is not deployed here. Enabling it later requires an
https publicUrl, OAUTH_HMAC_SECRET (at least 32 bytes) in paca-secrets, an mcp
controller, and the gateway MCP_REMOTE/MCP_UPSTREAM env plus the OAuth routes.
That is a future decision, not part of this deployment.

## Residual risks

- RGW attachments have no backup path beyond RGW's own redundancy (the
  ADR-0004 residual risk, accepted again by the 2026-12-19 owner direction);
  only the plugins PVC gets VolSync backups.
- Upstream images run as root, so gvisor/kata and runAsNonRoot are not viable;
  PSA baseline is the floor for paca and paca-sandbox.
- DATABASE_URL uses sslmode=require without CA pinning (the chart has no volume
  to mount pg-paca-ca); intra-cluster TLS is non-mandatory per AGENTS.md and
  5432 is netpol-gated.
- The gateway Caddyfile is copied verbatim from upstream and kept in sync by hand;
  a paca version bump must re-copy deploy/helm/paca/files/Caddyfile into
  app/config/Caddyfile.
- Rotating paca-secrets rolls the workloads through the cluster Reloader default
  (autoReloadAll=true); no per-app Reloader annotations are needed.

## Validation after deployment

- Confirm the paca-db Kustomization rendered Cluster pg-paca without
  bootstrap/externalClusters (PHASE-1) and that the Cluster reaches healthy
  state.
- Confirm the ObjectBucketClaim paca-s3 reaches Bound phase and the paca bucket
  exists on RGW.
- Confirm the paca-plugins-pvc Kustomization rendered PVC paca-plugins plus its
  ReplicationDestination/ReplicationSource, and that the first Restic backup to
  R2 succeeds.
- Confirm paca-api serves /api/healthz and that an object upload and download
  through /storage/* via the paca-gateway succeed.
- Confirm paca-secrets exists in ns paca with the expected keys (JWT_SECRET,
  ADMIN_PASSWORD, ENCRYPTION_KEY, INTERNAL_API_KEY, VALKEY_PASSWORD,
  DATABASE_URL, REDIS_URL, STORAGE_ACCESS_KEY_ID, STORAGE_SECRET_ACCESS_KEY).
- Confirm both Namespaces (paca, paca-sandbox) carry the baseline PSA labels and
  the pods are admitted; confirm the CNPs deny unlabelled paths (Hubble or
  cilium monitor).
- Confirm paca-agent-runner can create sandbox pods in paca-sandbox (the Role and
  RoleBinding are rendered by the paca-sandbox Kustomization).
- Validate the effective HelmRelease and Kustomizations with flux-local or
  flate; no live cluster verification is performed by this PR.
