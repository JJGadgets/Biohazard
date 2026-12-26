# Paca (pinned to 0.23.0)

Internal-only AI-native project management tool. Deployed through the repo-standard
bjw-s app-template chart (oci://ghcr.io/bjw-s-labs/helm/app-template, tag 5.0.1,
digest-pinned images) via an app-local OCIRepository + Flux HelmRelease. See
docs/adr/0007-rework-paca-deploy-on-app-template-chart.md and
docs/adr/0008-route-paca-natively-via-envoy-gateway-and-remove-caddy.md for the
decision records.

## Architecture

| Piece | What it is |
|-------|------------|
| paca-api | Go API (:8080), runs DB migrations, owns plugin installs, serves plugin assets |
| paca-web | React SPA (:3000), served by the Caddy built into its own image |
| paca-realtime | Socket.IO event hub (:3001) |
| paca-agent-runner | AI agent executor (:8080), creates goose sandbox pods |
| paca-valkey | Valkey Deployment (:6379), session/pub-sub data |
| paca-sandbox | Repo-owned namespace; one gvisor goose serve pod (:3284) per conversation |

There is no gateway controller: ADR-0008 removed the Caddy gateway and routes
every path natively through one HTTPRoute on envoy-internal.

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
  talks S3 path-style to rook-ceph-rgw-biohazard.rook-ceph.svc.cluster.local:6953
  (STORAGE_PROVIDER=rustfs keeps ForcePathStyle on: any provider value except
  "s3" makes the API use path-style, which RGW needs). The public /storage path
  is proxied by the envoy-internal HTTPRoute: a cross-namespace backendRef to
  rook-ceph-rgw-biohazard:6953, authorized by the paca-storage ReferenceGrant in
  ns rook-ceph, reachable because the envoy-internal data-plane pods carry the
  s3.home.arpa/store label (Gateway spec.infrastructure.labels).
- **PVCs**: paca-plugins (file, RWX, 5Gi, VolSync-backed) holds installed plugin
  state. It is mounted whole at /paca-plugins in the api only (no subPath: the
  kubelet creates subPath dirs root:root on first boot, which a rootless api
  could not write; the api MkdirAll's its subdirs itself). The api runs as uid
  100/gid 101 with fsGroup 101 and fsGroupChangePolicy Always. The on-PVC layout
  (backend/frontend/mcp/skills) is unchanged, so VolSync restic backups and
  restores stay compatible; the mover (uid 1000) reads the api-written
  0644/0755 files through the other-bits. paca-valkey-data (block-2, RWO, 5Gi)
  is ephemeral Valkey session/event data, mounted at /data on valkey only, and
  is not backed up. The plugins PVC comes from the paca-plugins-pvc Kustomization;
  there is no paca-data PVC — app object data lives in the RGW bucket.
- **Auth**: native OIDC against authentik, registered at runtime in the Paca
  admin UI. The provider config is stored encrypted in the DB (ENCRYPTION_KEY).
  No envoy forward-auth: Paca keeps its own sessions, and extAuth would break
  git webhooks.
- **Ingress**: internal-only HTTPRoute paca on envoy-internal (sectionName
  internal) with twelve ordered rules; TLS ends at envoy and the four
  controllers serve plain HTTP behind it (cookieSecure=true; TRUSTED_PROXY_HOPS=
  "1" because only envoy appends X-Forwarded-For now that the gateway is gone).
  Rule order (most specific first; Gateway API evaluates the most specific
  match first, so the list order mirrors that precedence):
  1. Exact /oauth/consent -> web (must precede /oauth)
  2. Exact /agent-bridge/ws -> agent-runner (status/disconnect stay internal)
  3. PathPrefix /environments -> agent-runner (terminal + stats WebSockets)
  4. PathPrefix /ws -> realtime, URLRewrite strips /ws (/ws/socket.io ->
     /socket.io)
  5. PathPrefix /plugins-mcp -> api, rewritten to /api/v1/plugin-assets/mcp
  6. PathPrefix /plugins-skills -> api, rewritten to /api/v1/plugin-assets/skills
  7. PathPrefix /plugins -> api, rewritten to /api/v1/plugin-assets/frontend
     (mcp/skills rules must precede this one)
  8. PathPrefix /storage -> rook-ceph-rgw-biohazard:6953 in ns rook-ceph,
     HTTPRouteFilter paca-storage rewrites Host and strips the prefix
  9. PathPrefix /api -> api (forwarded as-is)
  10. PathPrefix /oauth -> api
  11. PathPrefix /.well-known -> api
  12. Catch-all -> web (SPA)
  WebSockets pass through with zero configuration (Gateway API semantics;
  internal BackendTrafficPolicy requestTimeout 0s). Security headers ride a
  ResponseHeaderModifier filter repeated on every rule (X-Frame-Options DENY;
  X-Content-Type-Options nosniff; Referrer-Policy strict-origin-when-cross-origin;
  Permissions-Policy camera=(), microphone=(), geolocation=(); X-XSS-Protection
  0); the cluster-wide ClientTrafficPolicy removes Server and sets HSTS.
- **Storage public path**: the API signs presigned URLs against STORAGE_ENDPOINT
  (http://rook-ceph-rgw-biohazard.rook-ceph.svc.cluster.local:6953, path-style)
  and rewrites the host to https://<APP_DNS_PACA>/storage before returning them.
  SigV4 includes the non-default port in the canonical host, so the forwarded
  Host must equal STORAGE_ENDPOINT. The paca-storage HTTPRouteFilter (app-owned,
  ns paca) rewrites Host with urlRewrite.hostname.type PathRegex and strips the
  /storage prefix with urlRewrite.path ReplaceRegexMatch (the Envoy Gateway
  v1.9.3 extension only supports ReplaceRegexMatch for path). WARNING: the
  filter substitution and STORAGE_ENDPOINT in hr.yaml drift silently — keep them
  in sync. The PathRegex substitution with ":6953" passes validation but is
  runtime-unverified offline; the pre-merge smoke gate below is mandatory.
- **Network policies**: app-local CNPs give default-deny in paca (paca pods
  only) and paca-sandbox (all pods). Pod labels opt into shared paths:
  db.home.arpa/pg=pg-paca (api, agent-runner), s3.home.arpa/store=rgw-biohazard
  (api, agent-runner — the gateway label died with the gateway controller),
  authentik.home.arpa/oidc=allow (api), egress.home.arpa/github=allow (api),
  egress.home.arpa/apiserver=allow (agent-runner),
  ingress.home.arpa/envoy-internal=allow (api, web, realtime, agent-runner —
  consumed by the CCNP ingress-from-envoy-internal). Sandbox egress reaches only
  paca-api:8080 (the paca-gateway entry is removed). Two core changes carry the
  /storage path: the paca-storage ReferenceGrant in ns rook-ceph and the
  s3.home.arpa/store label on the envoy-internal data-plane pods (one-time
  gateway pod roll). The envoy-internal CNP itself is untouched — it already
  carried the envoy->RGW egress allowances.
- **PSA**: both paca and paca-sandbox enforce baseline and are repo-owned
  (ns.yaml), so the labels apply from creation. The api is rootless: uid 100/
  gid 101 verified from the image layers (/etc/passwd app:x:100:101); the
  command ["/app/api"] override bypasses the entrypoint chown/su-exec phase and
  the container drops all capabilities. web, realtime, agent-runner, valkey, and
  the goose sandbox image still boot as root, so baseline is the strictest level
  that fits. hostUsers: false gives every controller user-namespace isolation.
  The agent-runner alone mounts its ServiceAccount token
  (automountServiceAccountToken) to manage sandbox pods.
- **Sandbox isolation**: every sandbox pod is forced onto the gvisor RuntimeClass
  by admission policy (sandbox/admission.yaml): a MutatingAdmissionPolicy
  (admissionregistration.k8s.io/v1beta1) mutates runtimeClassName: gvisor onto
  every pod CREATE in ns paca-sandbox, and a ValidatingAdmissionPolicy (v1, runs
  after the mutating phase) denies any sandbox pod that reaches admission
  without it. agent-runner has no runtimeClass knob and the cluster has no
  admission engine, so admission policies are the enforcement point; both are
  API-server built-ins and the cluster enables the MutatingAdmissionPolicy gate
  in kube/clusters/biohazard/talos/machineconfig.yaml.j2.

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
   still used for database backups. MANDATORY GATES: a live smoke test of the
   /storage SigV4 round trip (upload and download through the HTTPRouteFilter —
   the PathRegex Host substitution with ":6953" is runtime-unverified offline;
   the fallback is a port-80->6953 Service plus the core URLRewrite hostname),
   and a goose-under-gvisor smoke test per the gvisor README before and after
   enabling the MAP/VAP.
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
controller, and its own HTTPRoute rules plus Service — the gateway MCP_REMOTE/
MCP_UPSTREAM env no longer exists, because the Caddy gateway is removed. That
is a future decision, not part of this deployment.

## Residual risks

- RGW attachments have no backup path beyond RGW's own redundancy (the
  ADR-0004 residual risk, accepted again by the 2026-12-19 owner direction);
  only the plugins PVC gets VolSync backups.
- DATABASE_URL uses sslmode=require without CA pinning (the chart has no volume
  to mount pg-paca-ca); intra-cluster TLS is non-mandatory per AGENTS.md and
  5432 is netpol-gated.
- No gateway-level request body limit: the 10MB Caddy limit was dropped by
  owner decision; oversized bodies now reach upstreams instead of a gateway
  413. Internal-only app; uploads go to RGW via /storage, not the api.
- MCP plugins with mcp.remoteEntryUrl will not load inside conversations:
  PACA_GATEWAY_URL and the sandbox paca-gateway netpol entry are removed, and
  no in-cluster component serves /plugins-mcp/* to sandboxes. The failure is
  graceful and log-only; marketplace, installs, and the frontend are unaffected.
- gvisor enforcement depends on the MAP/VAP pair and on the cluster Kubernetes
  version (v1.35.4: MAP v1beta1 gate enabled in machineconfig.yaml.j2, VAP v1 GA); the
  goose sandbox image under gvisor is untested (smoke gate above).
- The envoy-internal data-plane pods roll once when the s3.home.arpa/store
  label lands; verify the pods carry the label after the roll.
- Rotating paca-secrets rolls the workloads through the cluster Reloader default
  (autoReloadAll=true); no per-app Reloader annotations are needed.
- TRUSTED_PROXY_HOPS is now 1, so only envoy-internal appends X-Forwarded-For.
  A pod that reaches paca-api:8080 directly (paca-sandbox can, per the netpol)
  can send its own single XFF entry and be believed; rate-limit buckets and
  audit-log IPs are spoofable over that path. The weakness is pre-existing
  (hops=2 needed two entries), the threat surface is internal-only, and strong
  ADMIN_PASSWORD plus short JWT TTLs bound it.

## Validation after deployment

- Confirm the paca-db Kustomization rendered Cluster pg-paca without
  bootstrap/externalClusters (PHASE-1) and that the Cluster reaches healthy
  state.
- Confirm the ObjectBucketClaim paca-s3 reaches Bound phase and the paca bucket
  exists on RGW.
- Confirm the paca-plugins-pvc Kustomization rendered PVC paca-plugins plus its
  ReplicationDestination/ReplicationSource, and that the first Restic backup to
  R2 succeeds.
- Confirm HTTPRoute paca reaches Accepted and ResolvedRefs conditions; watch
  the /storage rule for RefNotPermitted (the cross-namespace RGW backendRef
  needs the paca-storage ReferenceGrant in ns rook-ceph).
- Confirm paca-api serves /api/healthz and that a /storage SigV4 round trip
  (upload and download) through the envoy-internal HTTPRoute succeeds.
- Confirm a plugin asset fetch works: GET /plugins/<id>/assets/remoteEntry.js
  reaches the api via /api/v1/plugin-assets/frontend.
- Confirm paca-secrets exists in ns paca with the expected keys (JWT_SECRET,
  ADMIN_PASSWORD, ENCRYPTION_KEY, INTERNAL_API_KEY, VALKEY_PASSWORD,
  DATABASE_URL, REDIS_URL, STORAGE_ACCESS_KEY_ID, STORAGE_SECRET_ACCESS_KEY).
- Confirm both Namespaces (paca, paca-sandbox) carry the baseline PSA labels and
  the pods are admitted; confirm the CNPs deny unlabelled paths (Hubble or
  cilium monitor).
- Confirm paca-agent-runner can create sandbox pods in paca-sandbox (the Role
  and RoleBinding are rendered by the paca-sandbox Kustomization) and that a
  created sandbox pod carries runtimeClassName gvisor (MAP) and that a pod
  without it is denied (VAP).
- Confirm the sandbox can call back to the api at
  http://paca-api.paca.svc.cluster.local:8080 (PACA_API_URL, full FQDN).
- Confirm the envoy-internal data-plane pods carry s3.home.arpa/store after
  the one-time gateway pod roll.
- Validate the effective HelmRelease and Kustomizations with flux-local or
  flate; no live cluster verification is performed by this PR.
