# Hermes Agent (NousResearch)

Internal-only, gVisor-isolated Hermes Agent gateway in the shared `ai`
namespace. Runs as the image's forced non-root UID 10000 (the s6 stage2
hook accepts only UID 0 or the build-time `hermes` UID, and the namespace
enforces `restricted` Pod Security). Serves the OpenAI-compatible API
server on :8642 behind the `envoy-internal` Gateway; the dashboard and
webapp are not enabled. See
`docs/adr/0010-deploy-hermes-agent-in-ai-namespace.md` for the decision
record.

The app manifests mirror `kube/deploy/apps/ai/deeptutor/` (app-template
chart 5.0.1, app-local `app/chart.yaml`, Flux app + PVC Kustomizations,
gvisor, VolSync-backed `block` PVC).

## Before enabling (owner prerequisites)

1. In 1Password create `hermes - ${CLUSTER_NAME}` with fields:
   - `api_server_key` — a strong secret of at least 16 characters
     (e.g. `openssl rand -hex 32`); the gateway refuses weaker keys.
   - `APP_DNS_HERMES` — the internal DNS hostname; create the matching
     internal DNS record.
   The memini item already carries `MEMINI_KEY_BIOHAZARD_HERMES`; no
   memini-side change is needed.
2. **agent-misc migration (hard requirement):** copy
   `openclaw/openclaw-misc` into a new `ai/agent-misc` PVC
   (`block-2`, ReadWriteOnce, 55Gi) and run
   `chown -R 10000:10000` on the migrated trees (brew, mise, go, gradle,
   cache) **before the PR merges**. Flux never touches the data; the
   `prune: Disabled` label keeps the claim safe. The subPaths must match
   what the migration produces (the openclaw misc PVC also carries `nix`
   and `go-local` trees that hermes does not mount — add mounts later if
   a hermes toolchain needs them).
3. The VolSync `hermes-data` PVC (20Gi, `block`, RWO) is created by the
   `hermes-pvc` Kustomization with RUID/RGID/RFSG 10000; the
   `hermes-app` Kustomization depends on it.

## Runtime notes

- **UID 10000 lock-in.** The image's s6 bootstrap accepts only UID 0 or
  10000; `restricted` PSA forbids UID 0. Do not change the UID without a
  follow-up ADR.
- **Top runtime risk:** s6-overlay `/init` under gvisor as non-root and
  the bundled Chromium/Playwright tools are unverified offline. The image
  guards and bootstrap degrade gracefully for UID 10000, but if boot fails
  under gvisor, switch `runtimeClassName` to `kata`
  (`kube/clusters/biohazard/config/kata.yaml`; note its baremetal
  nodeSelector) as a one-line change.
- **Auth model:** the API server is authenticated with the
  `API_SERVER_KEY` Bearer token from `hermes-secrets` (`GET /health`
  is unauthenticated for probes). Authentik forward-auth is deliberately
  NOT attached: it would break key-authenticated API clients and there is
  no UI surface (dashboard/webapp disabled). The route is internal-only
  and the pod is behind default-deny network policies.
- **No `hermes setup` needed.** The image seeds `.env`, `config.yaml`
  and `SOUL.md` on first boot; env + secrets seeding is sufficient. Model
  and provider configuration (e.g. pointing hermes at llmkube) is a
  post-deploy app-level task.
- Tool discovery: PATH/GOPATH/GRADLE_USER_HOME point at the migrated
  caches under `/opt/data` (mise shims, Go, Gradle) plus
  `/home/linuxbrew` for Homebrew.

## Validation after deployment

- Confirm the pod boots under gvisor as UID 10000 and `GET :8642/health`
  returns `{"status":"ok"}` inside the pod.
- Confirm `hermes-data` and `agent-misc` mount with the expected
  subPaths and are writable by UID 10000.
- Confirm an unauthenticated request to the internal Gateway is handled
  by the api_server key check (401 without a Bearer token), and that no
  path through the Service is exposed publicly.
- Validate the rendered manifests with `kustomize build` / `helm
  template`; no live cluster verification is performed offline.
