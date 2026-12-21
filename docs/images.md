# Container Image Builds

Operator guide for the image build system (ADR-0009, ADR-0010, ADR-0011).
Images publish to `ghcr.io/jjgadgets/<name>`; manifests consume them with
digest pins that Renovate keeps current.

## Layout Rules

- An image build definition lives in an `image/` directory **next to the
  manifests that consume it**: `kube/deploy/apps/<name>/image/`, or
  `kube/deploy/core/.../<component>/image/`.
- When one app dir owns multiple images, use `image/<image-name>/`
  (example: `kube/deploy/apps/media/navidrome/image/musepack/`).
- Images with no in-repo consumer, and shared base images, live in the
  top-level `images/<name>/` tree (see `images/README.md`).
- Existing GHCR image names are never renamed. The `app` field of
  `image.yaml` is the published image name and must match it exactly.
- Dockerfiles, support files (Caddyfiles, configs), patches, and `ci/`
  version scripts all live beside `image.yaml`.

## image.yaml Schema Reference

One `image.yaml` per image directory. Schema: ADR-0009 (build definition)
and ADR-0010 (`build.upstream`).

```yaml
---
app: cinny                    # required: GHCR image name, must match ^[a-z0-9_-]+$
base: false                   # required: true for shared base images
semantic_versioning: false    # optional: add truncated major.minor tags (default false)
build:
  type: dockerfile            # required: dockerfile | bazel (bazel lane is a later phase)
  dockerfile: Dockerfile      # required for dockerfile: path relative to the image dir
  context: .                  # optional: build context relative to the image dir (default .)
  platforms:                  # required: non-empty; linux/amd64 and/or linux/arm64
    - linux/amd64
    - linux/arm64
  # upstream:                 # optional (ADR-0010): remote Dockerfile base, not yet built
  #   repository: https://github.com/owner/repo
  #   ref: main               # human-meaningful anchor Renovate tracks (git-refs)
  #   commit: 0000000000000000000000000000000000000000   # 40-hex SHA, Renovate-managed
  #   dockerfile: Dockerfile  # path within the upstream repo at that commit
  #   dockerfileSha256: <64-hex>  # raw file content hash, sync-pins managed
  #   patches:                # ordered local git-apply format patches
  #     - 01_example.patch
version:                      # required: exactly one of pinned or script
  pinned: "1.2.3"             # literal version (Renovate annotation goes on the line above)
  # script: ci/latest.sh      # version detector, called with the channel name as $1
  pkgver: ci/pkgver.sh        # optional: package version detector (auto-detects ci/pkgver.sh)
channels:                     # required: non-empty list
  - name: stable              # required: ^[a-zA-Z0-9._-]+$
    stable: true              # required bool: stable channels publish as <app>,
                              # non-stable channels publish as <app>-<channel>
    tests:
      enabled: false          # required bool: run goss tests against the built image
      type: web               # optional: web | cli (cli overrides the container CMD)
```

Validation: `task images:validate` (or
`python3 .github/scripts/images/validate.py`) checks every definition; the
`Images PR` workflow runs it on every pull request.

## How to Add a New App Image

1. Find the consuming app dir (`kube/deploy/apps/<name>/`). For an image
   with no consumer, use `images/<name>/` instead.
2. Create `image/` (or `image/<image-name>/`) inside it with:
   - `image.yaml` following the schema above
   - `Dockerfile` (and support files such as a Caddyfile)
   - `ci/latest.sh` (or another version detector) when the version is not
     a static pin
3. Digest-pin every base image `FROM` line; Renovate keeps them current.
4. Add nothing else. The `Images PR` workflow picks the new image up
   automatically (changed-image detection is path-based).
5. Do not edit Kubernetes manifests to reference the new image in this
   step; the manifest digest-pin flow is unchanged by the migration.

## Version Pin Conventions

Two supported forms, exactly one per image:

1. **Renovate annotation pin** (preferred when the source is a Renovate
   datasource). Put the annotation on the line above the pinned value:

   ```yaml
   version:
     # renovate: datasource=github-releases depName=owner/repo
     pinned: "1.2.3"
   ```

   The existing generic annotation custom manager (`.renovaterc.json5`,
   `managerFilePatterns: ["/.*/"]`) consumes this format from any file, so
   no new Renovate config is needed (ADR-0011). Keep the annotation and the
   pinned line adjacent, with no trailing comment on either line: the
   extraction regex reads the quoted value on the line directly below the
   annotation. Version bumps found this way get human review (no automerge);
   digest bumps of already-published images stay automerge-safe (ADR-0011).

2. **Script pin** for exotic sources Renovate cannot track (Codeberg/GitLab
   hosts, date-based versions, custom APIs): keep a `ci/latest.sh` detector
   and reference it as `version.script`. These are deliberately
   not Renovate-managed.

`version.pkgver` (or an auto-detected `ci/pkgver.sh`) adds a package
version build arg for images that track an upstream package separately.

Remote-Dockerfile bases (`build.upstream`) use dual hash pins: a 40-hex
`commit` (Renovate git-refs manager) plus a 64-hex `dockerfileSha256`
refreshed by the sync-pins tooling (ADR-0010). Build-time assembly for
upstream bases is not implemented yet; the build workflow fails loudly if a
selected image declares `build.upstream`.

## Build Flow

Workflows: `images-build.yaml` (reusable pipeline), `images-pr.yaml`,
`images-release.yaml`, `images-scheduled.yaml`.

- **Pull request**: validate all definitions, lint the image workflows, then
  build the images changed by the PR without pushing (local `zztesting`
  images). Fork PRs are safe: no secrets are required anywhere in the flow.
- **Merge to main**: images whose dirs changed are rebuilt and pushed
  (force rebuild even at a published version, because image-dir edits must
  take effect). A push touching `.github/scripts/images/**` or
  `.github/workflows/images-*` rebuilds everything.
- **Scheduled**: daily rolling rebuilds at 04:30 UTC. `skip-if-published`
  compares the resolved version against published ghcr tags and skips
  images that are already current, so an idle day costs almost nothing.
- **skip-if-published** is active only when a GitHub token is provided to
  the prepare step; without a token everything builds (this is what keeps
  fork PR builds working). `force` overrides skipping.
- **Per-platform builds** run one job per image per platform, each pushing
  by digest; the merge job then creates the tagged multi-arch manifest with
  `docker buildx imagetools create` and fails the run (status gate) if any
  platform digest is missing.
- **Build args**: `VERSION`, `PKGVER`, `REVISION`, `CHANNEL`, plus the SBOM
  scan flags. The old `CONTEXT` build arg is no longer passed; Dockerfiles
  must use paths relative to the image dir. The `ARG CONTEXT=.` default
  remains for source compatibility (example: the musepack patches COPY).

## Runner Policy

Native arm64 runners, no QEMU emulation:

- `linux/amd64` -> `ubuntu-24.04`
- `linux/arm64` -> `ubuntu-24.04-arm` (GA per actions/runner-images)

The runner choice is emitted per matrix entry by `prepare.py`.

## Action Minimization Policy

Third-party actions are kept only where self-implementation would be more
work or risk, and every action is SHA-pinned (Renovate
`helpers:pinGitHubActionDigests`):

- Kept: actions/checkout, actions/setup-python,
  actions/upload-artifact, actions/download-artifact,
  docker/setup-buildx-action, docker/login-action, docker/build-push-action.
- Self-implemented: changed-image detection (git diff, no
  dorny/paths-filter), Discord notifications (one curl, no sarisia action),
  goss (pinned binary from GitHub releases with checksum verify, no
  e1himself action), actionlint (pinned CLI download with checksum verify),
  metadata validation (Python `validate.py`, no CUE toolchain),
  ghcr login (GITHUB_TOKEN with `packages: write`, matching
  `ostree-build.yaml`; no create-github-app-token).

## Security Requirements

- Base images in Dockerfiles are digest-pinned; Renovate keeps them current.
- Remote Dockerfile bases (when enabled) are dual-pinned: commit SHA plus
  raw-file sha256, verified fail-closed at build time (ADR-0010).
- Builds emit SBOM (`BUILDKIT_SBOM_SCAN_CONTEXT/STAGE` + `sbom: true`) and
  provenance (`mode=max`).
- Least-privilege permissions per job: `contents: read` default;
  `packages: write` only where images are pushed or merged;
  `persist-credentials: false` on every checkout.
- No secrets in build args or logs; the Discord webhook step is a no-op
  when the secret is absent.
- Every downloaded binary (goss, actionlint) is version-pinned and
  checksum-verified.
- Trust boundary for workflow expressions: `matrix.image.*` values come from
  the repo-owned `image.yaml` files; `validate.py` validates them on every
  PR and the build workflow re-validates them before building. Structured
  values (tags, platforms) pass through `toJSON` and `jq`, not raw
  interpolation. Workflow inputs never enter run-block script text; boolean
  inputs (`PUSH`, `FORCE`) reach the shell only as env values.

## Local Development

```bash
task images:validate                  # validate all image.yaml definitions
task images:prepare APPS=cinny        # print the build matrices JSON
task images:changed BASE=HEAD^        # map a git diff to changed images
task images:test                      # fixture-based self-checks for the scripts
task images:build APP=images/caddy-distroless-base   # local smoke build (needs docker)
```

Scripts need Python 3 with PyYAML (`.github/scripts/images/requirements.txt`);
the repo venv (`.venv`) provides it via mise.
