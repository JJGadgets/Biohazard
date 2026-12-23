# ADR-0009: Integrate JJGadgets/containers Image Builds Into Biohazard

## Status

Accepted

## Date

2026-12-21

## Deciders

Repo owner (JJGadgets / jj) directed this integration. The plan was produced by agent research and is recorded here for traceability, mirroring the Deciders wording style of ADR-0002. Documented defaults for points still open are listed in Open Questions.

## Context

Biohazard is a Flux-reconciled homelab monorepo (Talos Linux, `biohazard` cluster). Applications live at `kube/deploy/apps/<name>/` as bjw-s app-template HelmReleases; app images are digest-pinned (`tag@sha256`) and managed by Renovate. There are currently 71 app directories. Tooling is managed with mise + go-task. ADRs live in `docs/adr/`; numbering is currently messy (duplicate 0004/0005/0007 on main). This repo is Apache-2.0 licensed.

Container image build definitions live in a separate repository, JJGadgets/containers (Apache-2.0, forked 2023-12-01 from onedr0p/containers, pre-Go-rewrite pipeline). It holds 29 apps under `apps/<name>/` with the layout `{Dockerfile, metadata.yaml, ci/latest.sh|pkgver.sh, patches/}`, driven by the old onedr0p Python pipeline: `.github/scripts/prepare-matrices.py` builds GitHub Actions matrices, version detection happens via the ci scripts, and skip-if-published queries the ghcr packages API. Its workflows are `build-images.yaml` (docker/build-push-action per platform, push-by-digest artifacts plus `docker buildx imagetools create` merge, `BUILDKIT_SBOM_SCAN` + `sbom:true` + provenance `mode=max`, goss hooks disabled, Discord webhook), `pr-validate`, `release-on-merge`, `release-scheduled`, `render-readme` (Jinja2), `simple-checks` (CUE metadata validation), and an openssf scorecard run. Images publish to `ghcr.io/jjgadgets/<app>`; `registry.jjgadgets.tech`, `jank.ing`, and `jjgadgets.tech` are Cloudflare aliases that 307-redirect to `ghcr.io/v2` (verified).

Renovate is central to this decision: Biohazard's `.github/workflows/renovate.yaml` runs renovatebot/github-action with `RENOVATE_AUTODISCOVER_FILTER JJGadgets/*` and inherits Biohazard's `.renovaterc.json5` into other JJGadgets repos — so the containers repo's Renovate config is schema-only, and anything added to Biohazard's config applies to the integrated build definitions automatically.

Research findings from the planning phase (verified against the repos):

1. **Reference repos moved on.** home-operations/containers, joryirving/containers, and bjw-s(-labs)/container-images all rewrote (2025-03) to per-app Dockerfile + `docker-bake.hcl` + Go testcontainers tests, Renovate-annotation version pins in bake files, native arm runners (`ubuntu-24.04-arm` proven by home-operations 2025-02; `ubuntu-26.04-arm` currently working), registry build cache, push-by-digest + imagetools merge, SBOM (syft/anchore sbom-action) + attestations, droast Dockerfile lint, zizmor GHA lint, and mise-pinned tooling. joryirving's bluetts shows the patches-next-to-Dockerfile pattern with fail-closed grep verification.
2. **Bazel ecosystem is ready.** Bazel 9.4.0 is stable (2026-12-18); rules_oci v2.3.5 is in the BCR (its README says maintenance mode); rules_docker is legacy. mise can install bazel (reads `.bazelversion`); aqua packages docker/cli, docker/buildx, and anchore/syft exist.
3. **JJGadgets/containers deviates from the old onedr0p baseline.** Diffing the yoinked baseline in JJGadgets' own git history against home-operations' March-2024 tree shows: distroless digest-pinned bases as the norm (static/python3/nodejs18/nodejs24/cc-debian12/13:nonroot); a `caddy-distroless-base` (xcaddy: replace-response, caddy-l4/layer4, caddy-dns/cloudflare; XDG dirs; no CMD); a redbot base image plus custom entrypoint.py and a redbot-distroless variant; a musepack source build with 11 Arch patches, SHA-256-pinned tarballs, and static-ELF verification; amd-gpu-dra-driver with an embedded PR patch; custom apps (jjgadgets-error-page-ingress-nginx, forticertinetes, hf, joplin, k8s-crd-extractor, lean-lsp-mcp, mindwtr-mcp, opencode, pg-dump-s3, samba-debian, talosctl-image-pull-agent, vaultwarden, yt-dlp, fava, bird); and `BUILDKIT_SBOM_SCAN_CONTEXT/STAGE` + sbom + provenance build args. Inherited-but-not-JJG items (present in the onedr0p baseline) include: amd64-only test platforms, `base: bool` metadata + OCI base label, the Discord webhook, the goss action, the push-by-digest merge flow, and skip-if-published.
4. **Consumers are verified.** Biohazard manifests reference jjgadgets images via the alias hosts: apps/cinny, phanpy, piped, cryptpad, goatcounter, fortidynasync, radicale, redbot, talosctl-image-pull-agent, k8s-schemas, media/navidrome (musepack ImageVolume), openclaw (opencode), core bird, core ingress-nginx (error page), apps/elk (image consumed; build definition in the containers repo's `.archive/`), and CNPG R2 backups on the `ciel-shieru/feat/pg-r2-backup-cronjobs` branch, which consumes `pg-dump-s3:rolling@sha256` built out-of-band. Biohazard's gotosocial currently runs the UPSTREAM image, not the distroless repackage.
5. **GHCR package linkage.** Packages are owned by the JJGadgets user/org and keep working when the building repo changes (to be verified with the first pilot push).

The problem: image build definitions live in a separate repository from the Kubernetes manifests that consume them, so understanding one app requires navigating two repos, two CI pipelines, and two Renovate configurations, while the containers repo's 2023-era onedr0p pipeline (amd64-only tests, Python matrix generation, CUE validation, Jinja2 README rendering) has drifted far behind the patterns the reference repos converged on in 2025.

## Decision Drivers

- One-folder visibility: an app's image build definition sits next to the manifests that consume it.
- A single Renovate configuration governs both deployment digests and build definitions (Biohazard's config already inherits into JJGadgets repos).
- Supply-chain hardening retained: digest pins, SBOM, provenance, hash-verified remote sources, least-privilege GHA permissions.
- Native arm64 builds without QEMU emulation.
- Preserve everything that works in JJGadgets/containers: multi-channel builds, pkgver version detection, skip-if-published, distroless-first bases, patches.
- Do not break consumers: GHCR image names and the digest-pinned manifest flow stay unchanged during migration.
- Minimize third-party GitHub Actions surface; self-implement where self-implementation is cheaper or safer.
- Reversibility: manifests are untouched during migration, so the wind-down is additive until the containers repo is archived.

## Scope

In scope: the location and layout of container image build definitions in Biohazard, the per-image build-definition format, the two build lanes (Dockerfile and Bazel), the CI workflow model, third-party action policy, version management, retention of JJGadgets deviations, the migration of all 29 containers-repo apps plus elk, and the wind-down of JJGadgets/containers.

Out of scope: the detailed remote-Dockerfile hash-pinning mechanism (companion ADR-0010), the Renovate integration specifics (companion ADR-0011), individual app Dockerfile contents, and runtime image selection in manifests (image names/tags/digest flow are unchanged).

## Decision

We will integrate the JJGadgets/containers image-build repository into Biohazard so container image build definitions live next to the Kubernetes manifests that consume them. Numbering note: ADR-0008 is reserved by the in-flight branch `ciel-shieru/feat/pg-r2-backup-cronjobs` (pg-dump R2 backups ADR), so this record takes 0009. Status: Accepted — the repo owner (JJGadgets) directed this integration; documented defaults are listed in Open Questions.

1. **Layout.** Image build definitions are co-located with consuming manifests in an `image/` subdirectory of the owning app/component dir (`kube/deploy/apps/<name>/image/`, `kube/deploy/core/.../<component>/image/`; `image/<image-name>/` when one app dir owns multiple images). Images with no in-repo consumer, or shared base images, live in a top-level `images/<name>/` tree documented in `docs/images.md`. Existing GHCR image names are never renamed (`cryptpad-sso`, `piped-frontend`, `k8s-crd-extractor` keep their names even where the app dir differs).

2. **Per-image build definition.** One `image.yaml` per image dir describing: app name; `base` flag; a build block `{type: dockerfile|bazel, dockerfile, context, platforms, optional upstream/patches}`; a version block (Renovate annotation plus pinned value, or `script: ci/latest.sh`, optional pkgver); and channels with a stable flag plus test hooks. Dockerfiles, bazel files, patches, and support files live beside it.

3. **Two build lanes behind `build.type`.** The `dockerfile` lane is the default: docker/buildx, per-platform push-by-digest plus `imagetools create` merge — the proven JJGadgets flow. The `bazel` lane uses rules_oci `oci_image`/`oci_image_index`, one job per app, for hermetic distroless builds. The Dockerfile lane retains Dockerfile compatibility wherever distroless is not necessary or appropriate.

4. **CI.** Native arm64 GitHub Actions runners for arm64 builds (matrix runner selection per platform; no QEMU). Workflows: `images-pr.yaml` (validate plus build changed images, no push), `images-release.yaml` (push on main touching image dirs), `images-scheduled.yaml` (daily rolling rebuilds plus dispatch with force). Changed-image detection is self-implemented via `git diff` — no dorny/paths-filter or tj-actions/changed-files.

5. **Third-party GHA actions minimized.** Kept only where self-implementation would be more work or risk: actions/checkout, setup-python, upload/download-artifact, docker/setup-buildx-action, docker/login-action, docker/build-push-action — all GitHub- or Docker-published, SHA-pinned. Dropped: create-github-app-token (GITHUB_TOKEN `packages:write` suffices for ghcr push, matching the ostree-build.yaml pattern), dorny/paths-filter, the e1himself goss action (self-installed pinned goss binary), the sarisia Discord action (one curl), and cue-lang/setup-cue (Python validator). All actions are SHA-pinned via the existing Renovate preset.

6. **Version management.** Renovate-annotation version pins in `image.yaml` are picked up by Biohazard's existing generic annotation customManager (`managerFilePatterns /.*/`). Exotic sources keep `ci/latest.sh` detectors or customDatasources (gvisor-bundle precedent). Skip-if-published plus force semantics are retained.

7. **Retain JJGadgets deviations.** Distroless-first Dockerfiles move as-is (digest pins stay Renovate-managed); `caddy-distroless-base`, redbot (+distroless), musepack patches, the SBOM/provenance/scan build args, pkgver support, channels (gotosocial-rc, radicale-beta), goss hooks (default off), and the per-platform merge flow all survive the move. Known fix during migration: bump the cinny/phanpy/piped/error-page `FROM caddy-distroless-base` versions to one pinned version (resolving a 2.7.6-vs-2.10.2 consumer skew). The inherited amd64-only test restriction is intentionally superseded by native arm64 runners. Dropped: README auto-render (replaced by static `docs/images.md`), CUE validation (replaced by a Python `validate.py` matching the check-app-conformance.py precedent), and the repo-wide build context (fixed to per-image-dir context).

8. **Migration.** All 29 containers apps plus elk (recovered from `.archive/`) migrate per a mapping table: co-located where a consumer exists, `images/` for orphans. pg-dump-s3 migrates when the R2-backup branch merges (its ADR's "build source of truth is the containers repo" note is superseded by this ADR). Manifests are untouched during migration — image names, tags, and digest flow are unchanged, so Renovate digest pins keep working. After migration, JJGadgets/containers gets a README pointer to Biohazard, its workflows are disabled, and the repo is archived (not deleted), preserving history and Apache-2.0 attribution; a root `CREDITS.md` retains the onedr0p/bjw-s/Kubernetes@Home attribution.

9. **Security posture.** Hash pinning everywhere (base image digests; remote Dockerfile commit plus file sha256 — documented in companion ADR-0010), SBOM plus provenance retained, least-privilege GHA permissions (`contents:read` default; `packages:write` only on build/merge jobs), `persist-credentials:false`, no secrets in build args, and SHA-pinned actions.

## Rationale

- Co-location is the entire point of the integration: a reader opening `kube/deploy/apps/cinny/` sees the deployment and the Dockerfile that produces its image in one folder.
- Keeping JJGadgets orchestration (rather than porting the home-operations Go/bake model wholesale) preserves working multi-channel, pkgver, and skip-published semantics while adopting the reference repos' proven improvements incrementally — annotation versioning, native arm runners, and the patches pattern.
- The Dockerfile default lane is the lowest-risk path: it is the flow that has been building these images successfully, and it keeps rules_oci's maintenance-mode risk from gating anything. Bazel is available per-image for hermetic distroless builds without changing the default.
- Renovate already reaches across the repos via autodiscovery and config inheritance, so a single Biohazard config can govern both deployment digests and build-definition versions with no new plumbing.
- Minimizing third-party actions shrinks the supply-chain surface of the build CI itself; every kept action is GitHub- or Docker-published and SHA-pinned.
- Migration is designed to be non-breaking: manifests and GHCR names are untouched, so digest-pinned Renovate updates continue uninterrupted while definitions move.

## Alternatives Considered

### Full port of the home-operations model

docker-bake.hcl plus Go testcontainers tests plus composite actions: the right direction, but it discards JJGadgets' working multi-channel/pkgver/skip-published semantics and adds a Go test toolchain to a repo that has none. The plan instead keeps JJGadgets orchestration and adopts the reference repos' good parts incrementally (annotation versioning, native arm runners, patches pattern). Rejected as the primary approach.

### Keep two repos and only sync

Rejected: the whole point is single-folder visibility; syncing definitions between repos recreates the two-repo navigation problem and a dual source of truth.

### Top-level containers/apps/ tree in Biohazard

Rejected: recreates the two-repo navigation problem inside the monorepo. Orphans go to `images/` instead, and everything with a consumer is co-located.

### Renaming GHCR images to match app dirs

Rejected: breaks consumers (manifests, alias hosts) and Renovate history. Image names are kept exactly as published.

### Bazel-only or Dockerfile-only

Rejected per the requirement to support both: bazel for hermetic distroless builds, Dockerfile for compatibility where distroless is not necessary or appropriate.

### Renovate-native remote-Dockerfile hash tracking

Not possible: no Renovate datasource computes a remote file's sha256. Delegated to companion ADR-0010 (build-time fail-closed verification plus sync-pins tooling).

## Consequences

Positive:

- One-folder app visibility: every app's manifests and image build definition live in the same directory.
- A single Renovate configuration governs both deployment digests and build definitions.
- Native arm64 builds replace QEMU emulation and the inherited amd64-only test restriction.
- Supply-chain hardening is retained and extended: digest pins, SBOM, provenance, hash-verified remote sources, least-privilege workflow permissions.
- The containers repo is archived cleanly with history and Apache-2.0 attribution preserved.

Negative:

- kustomize/helm Renovate manager patterns (`/^kube/.+\.ya?ml$/`) will scan the new `image.yaml` files under `kube/`. They are inert (no k8s kinds), but this must be verified; add an ignorePath if they prove noisy.
- The app-conformance script must tolerate `image/` dirs inside app directories.
- GHCR package linkage across repos must be verified with the first pilot push.
- rules_oci is in maintenance mode; mitigated by the Dockerfile lane remaining the default.
- A dual source of truth exists during migration; mitigated by digest-pinned manifests plus the archive-only wind-down.

Neutral or operational:

- `docs/images.md` becomes the static catalog of the `images/` tree (orphan and base images), replacing the Jinja2 README auto-render.
- `validate.py` replaces CUE metadata validation, matching the existing check-app-conformance.py precedent.

## Open Questions

Documented defaults, recorded for traceability (non-exclusive where relevant):

1. Orphan/base home = top-level `images/` (alternative: containers-like `apps/` tree — rejected above).
2. Image names are kept as published.
3. Manifest registry host spellings are left as-is (aliases all work; optional later normalization).
4. elk migrates from `.archive/` to `kube/deploy/apps/elk/image/` (live consumer) — the user may override.
5. README auto-render is dropped in favor of `docs/images.md`.
6. ADR numbering: 0008 is reserved for the R2-backup branch; this record is 0009; companion ADRs are 0010 (remote Dockerfile pinning) and 0011 (Renovate integration).
7. The lean-lsp-mcp remote-Dockerfile pilot may need restructuring (upstream Dockerfile is not self-contained) — fallback documented in ADR-0010.
8. The Discord webhook step is wired but has no secret configured (no-op).
9. goss tests remain disabled.
10. Bazel pilot = yt-dlp (static content image).
11. License: Biohazard is Apache-2.0, the same as the containers repo — compatible; attribution is retained via `CREDITS.md`.

## Links

Repository references:

- Biohazard Renovate workflow: `.github/workflows/renovate.yaml`
- Biohazard Renovate config: `.renovaterc.json5`
- ostree-build action pattern (GITHUB_TOKEN ghcr push): `.github/workflows/ostree-build.yaml`
- App conformance precedent: `check-app-conformance.py`
- ADR convention established by: [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md)
- Numbering reserved by: `ciel-shieru/feat/pg-r2-backup-cronjobs` (pg-dump R2 backups ADR, reserved as 0008)

Upstream references:

- JJGadgets/containers (the repo being integrated; to be archived after migration)
- home-operations/containers (2025-03 rewrite reference: bake files, native arm, SBOM/attestations, lint)
- joryirving/containers (patches-next-to-Dockerfile with fail-closed grep verification, bluetts)
- bjw-s-labs/container-images (reference rewrite)
- rules_oci (BCR v2.3.5, maintenance mode): https://github.com/bazel-contrib/rules_oci
- onedr0p/containers (pre-Go-rewrite pipeline baseline, forked 2023-12-01)

Companion ADRs (to be written):

- ADR-0010: Remote Dockerfile hash pinning (build-time fail-closed verification, sync-pins tooling)
- ADR-0011: Renovate integration for image build definitions

## Follow-Ups

- Implementation tracking lives outside this ADR (the migration mapping table and the migrated `image/` trees).
- The first pilot push must verify GHCR package linkage across the repo boundary before the full migration proceeds.
- ADR-0010 and ADR-0011 follow from this record; any change to the layout, lanes, or wind-down would supersede or amend this record via a new ADR.
- **Errata (2026-12-21, HLT-1 review).** The "OCI base label" item in Context research finding 3 was never applied as a label in either baseline lineage: label_type was computed but never consumed (git log -S 'label_type' over .github/workflows/ = zero commits). The integration drops label_type from the build matrix and keeps `base` as validated metadata only. No decision changed; this record is unchanged elsewhere.
