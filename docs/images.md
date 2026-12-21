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
  dockerfile: Dockerfile      # optional (ADR-0010): defaults to Dockerfile when absent;
                              # required only when build.upstream is absent (zero local stages)
  context: .                  # optional: build context relative to the image dir (default .)
  platforms:                  # required: non-empty; linux/amd64 and/or linux/arm64
    - linux/amd64
    - linux/arm64
  # upstream:                 # optional (ADR-0010): remote Dockerfile base, assembled fail-closed
  #   repository: https://github.com/owner/repo   # public GitHub repos only
  #   ref: main               # human-meaningful anchor Renovate tracks (git-refs)
  #   commit: <40-hex SHA>    # pinned commit, Renovate-managed (ADR-0011)
  #   dockerfile: Dockerfile  # path within the upstream repo at that commit
  #   dockerfileSha256: <64-hex>  # raw file content hash, sync-pins managed
  #   patches:                # ordered local git-apply format patches
  #     - 01_example.patch
  # context must stay "." for upstream images: the assembled Dockerfile lives in
  # the image dir and buildx requires the file inside the build context.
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
refreshed by the sync-pins tooling (ADR-0010). See "Remote Dockerfile
Bases" below for the assembly, verification, and pin-sync flow.

## Remote Dockerfile Bases (build.upstream)

An image with `build.upstream` uses an upstream project's Dockerfile as its
base instead of maintaining a forked copy (ADR-0010). Assembly happens in the
build runner before docker login/build:

1. **Fetch at the pinned commit.** `assemble_remote.py` fetches the raw file
   from `https://raw.githubusercontent.com/<owner>/<repo>/<commit>/<path>`.
   Commit-pinned raw content is immutable. Only `https://github.com/` URLs
   are accepted (matching the Renovate git-refs manager scope); private repos
   are out of scope. One retry on transient failures, loud failure otherwise.
2. **Dual-hash verification, fail-closed.** The fetched bytes are hashed and
   compared to `dockerfileSha256`. A mismatch aborts the build and names both
   hashes — this is the security invariant covering drift, force-pushes, and
   tampering. Fetched bytes are data: they are written to disk only, never
   executed or interpolated into a shell.
3. **Patches in order.** Each `build.upstream.patches` entry (git-apply
   format, numbered `01_`, `02_`, ... per ADR-0010 patch conventions) is
   applied with `git apply` strict context checking inside a throwaway git
   repo under `<image-dir>/.build/`. Any failure aborts the build.
4. **Local append stage.** `build.dockerfile` is optional (ADR-0010): when
   absent, the image has zero local stages. When it exists and differs from
   the fetched upstream Dockerfile, its content is appended AFTER patches for
   local-only stages.
5. **Materialize.** The assembled Dockerfile is written to
   `<image-dir>/.build/Dockerfile` (gitignored scratch dir) and passed to
   buildx with the image dir as context — the assembled file must stay inside
   the build context, so upstream images keep `build.context: "."`.

Renovate bumps `commit` when the tracked ref moves (ADR-0011 git-refs
manager); no Renovate datasource can hash remote file content, so the
`dockerfileSha256` side is refreshed by repo tooling:

- `task images:sync-pins` recomputes every pin; `CHECK=true` (or
  `sync_pins.py --check`) reports drift and exits non-zero. The rewrite is
  line-based: only the `dockerfileSha256` value token changes, the rest of
  the YAML file stays byte-identical.
- `images-pin-sync.yaml` runs `sync_pins.py` on pull requests touching
  `image.yaml` files and daily at 04:45 UTC. On same-repo PRs it pushes the
  recomputed pin to the PR head branch with a short-lived bot-app token
  (flux-localhost-build pattern) as a `github-actions[bot]` commit, so the
  push re-triggers the PR's checks; on a schedule it opens
  `chore/images-sync-pins-<date>` PRs against main with the same token
  (those PRs trigger workflows like any human PR). Pushes stage only the
  image.yaml files sync_pins rewrote, never `git add -A`.
- **Fork PR caveat:** fork PRs get a read-only token, so the push is skipped
  and a warning annotation tells the maintainer to run
  `task images:sync-pins` locally.
- A transient commit bump without a hash refresh fails builds fail-closed
  until sync-pins runs (the PR-time job and the daily schedule close the
  window; build-time verification is the backstop).
- `task images:assemble` verifies assembly for every upstream image locally
  (validate + `assemble_remote.py --check` per image).

**Non-self-contained upstream Dockerfiles (known limitation).** An upstream
Dockerfile that COPYs files from its own repo cannot build from the remote
file alone: the raw fetch delivers only the Dockerfile bytes, and the build
context is the image dir. Such images keep a local Dockerfile that fetches
pinned release artifacts by SHA-256 (the musepack/goatcounter pattern).
Assessment of the lean-lsp-mcp pilot: its upstream Dockerfile at the pinned
commit COPYs `docker/refresh_ensurepip.py`, `pyproject.toml`/`README.md`/
`uv.lock`, `src/`, and `docker/entrypoint.sh` from the upstream repo, so the
restructure-with-patches option was assessed and the fallback chosen — the
mechanism is proven by the synthetic fixture at
`.github/scripts/images/tests/fixtures/upstream-demo/` (never discovered by
`validate.py`/`prepare.py`, never built by CI; see `tests/fixtures/README.md`).

**lean-lsp-mcp migration deferral (HLT-4).** The phase-2 bulk migration deferred
`apps/lean-lsp-mcp` from JJGadgets/containers; it stays there until the image
becomes buildable. Evidence: the containers-repo Dockerfile is an as-is upstream
snapshot whose COPY lines reference six paths (`docker/refresh_ensurepip.py`,
`pyproject.toml`, `README.md`, `uv.lock`, `src/`, `docker/entrypoint.sh`). Five
of the six exist neither under `apps/lean-lsp-mcp/` nor at the containers repo
root; `README.md` exists only at the containers repo root, and it is the
containers repo's own README, not the app's. The image is not buildable in-repo
under the old repo-root context or the new per-image-dir context. The upstream
latest release (v0.33.0, verified 2026-12-21 via the GitHub API) has zero release
assets, so no release artifact exists to pin by SHA-256. A source-tarball
restructure would need a per-version sha256 pin with no refresh mechanism in the
build system (build args carry only VERSION/PKGVER/REVISION/CHANNEL; sync-pins
covers only `build.upstream.dockerfileSha256`), so every version bump would fail
the build until a human recomputed the hash. Revisit when the upstream Dockerfile
is self-contained or ships a release artifact.

**elk migration deferral (HLT-4).** The phase-2 bulk migration deferred `elk`
(recovered from the containers repo's `.archive/apps/elk/`); no elk image builds
from this repo until the build is viable. Evidence (verified 2026-12-21): the
archived Dockerfile git-clones the upstream repo at the pinned version and COPYs
`/build/.npmrc` and `/build/patches` from that clone; both paths exist at v0.16.0
but are missing at v1.0.1 (the current latest release, GitHub API), so the
definition is build-red at any version Renovate would propose. The
remote-Dockerfile-base route (ADR-0010) was also assessed and rejected: the
current upstream Dockerfile (elk-zone/elk at commit
`8b6ffc779891afa4282fd50545e90719a5e575b7`, raw-file sha256
`ade14d28b2976655c7a1f94515f1f6c86c286cc0dc3fed7c2469086c2fb2e1de`) is not
self-contained — it COPYs `package.json`, `pnpm-workspace.yaml`,
`pnpm-lock.yaml`, and the source tree (`COPY . ./`) from the build context, while
the remote-base mechanism delivers only the Dockerfile bytes with the image dir
as context. Pinning 0.16.0 is not an option either: the github-releases
annotation would be proposed back to 1.0.1 by Renovate. Meanwhile the live
consumer (`kube/deploy/apps/elk/app/hr.yaml`) stays on its
`elk:0.16.0@sha256:c16ee...` digest pin. Revisit when upstream ships a
self-contained Dockerfile or a pinned release artifact.

## Build Flow

Workflows: `images-build.yaml` (reusable pipeline), `images-pr.yaml`,
`images-release.yaml`, `images-scheduled.yaml`, `images-pin-sync.yaml`
(daily dockerfileSha256 refresh; scheduled PRs use the bot-app token
pattern, so they trigger workflows like any human PR).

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
- **Remote Dockerfile bases**: when a matrix image declares `build.upstream`,
  the build job assembles it first (see "Remote Dockerfile Bases") and
  builds the assembled `.build/Dockerfile`. `build.type: bazel` with
  `build.upstream` is still rejected (bazel assembly lands in HLT-5).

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
  docker/setup-buildx-action, docker/login-action, docker/build-push-action,
  actions/create-github-app-token (images-pin-sync PR-branch pushes and
  scheduled PRs, matching flux-localhost-build; the image build lanes stay
  on GITHUB_TOKEN `packages: write` like ostree-build.yaml).
- Self-implemented: changed-image detection (git diff, no
  dorny/paths-filter), Discord notifications (one curl, no sarisia action),
  goss (pinned binary from GitHub releases with checksum verify, no
  e1himself action), actionlint (pinned CLI download with checksum verify),
  metadata validation (Python `validate.py`, no CUE toolchain),
  ghcr login (GITHUB_TOKEN with `packages: write`, matching
  `ostree-build.yaml`).

## Security Requirements

- Base images in Dockerfiles are digest-pinned; Renovate keeps them current.
- Remote Dockerfile bases are dual-pinned: commit SHA plus raw-file sha256,
  verified fail-closed at build time; fetched content is never executed
  (ADR-0010).
- `images-pin-sync.yaml` least privilege: every job runs on `contents: read`
  (checkout only); pushes and the sync PR use short-lived bot-app tokens
  whose permissions come from the app installation, not the workflow block;
  event-derived values reach run blocks via `env:` only.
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
task images:sync-pins CHECK=true      # report dockerfileSha256 drift (no writes)
task images:assemble                  # verify assembly for every upstream image
task images:test                      # fixture-based self-checks for the scripts
task images:build APP=images/caddy-distroless-base   # local smoke build (needs docker)
```

`task images:build` assembles remote Dockerfile bases first for images with
`build.upstream` (ADR-0010) and smoke-builds the assembled `.build/Dockerfile`.

The offline test suite covers the remote-Dockerfile mechanism through the
`--fetch-override` test seam. The live-network test is env-gated:
`IMAGE_LIVE_TEST=1 task images:test` runs it against a real pinned upstream.

Scripts need Python 3 with PyYAML (`.github/scripts/images/requirements.txt`);
the repo venv (`.venv`) provides it via mise.
