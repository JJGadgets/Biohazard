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
  type: dockerfile            # required: dockerfile | bazel (two build lanes, ADR-0009 decision 3)
  dockerfile: Dockerfile      # optional (ADR-0010): defaults to Dockerfile when absent;
                              # required only when build.upstream is absent (zero local stages)
  target: //images/demo:demo  # required for build.type bazel: the Bazel label to build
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
   datasource). Add a comment line directly above the pinned value that
   starts with `# renovate:` and carries two keys: `datasource` set to the
   Renovate datasource name, and `depName` set to the dependency
   (`owner/repo` on GitHub). Put the version as a quoted `pinned:` value
   on the line directly below the annotation. See
   `kube/deploy/apps/cinny/image/image.yaml` for a working example.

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

## Bazel Build Lane (build.type: bazel)

The bazel lane builds images with Bazel and rules_oci (ADR-0009 decision 3).
Pick it for hermetic scratch/distroless images that need no Dockerfile
compatibility. The dockerfile lane stays the default for everything else.

Why bazel:

- Hermetic builds: every input is pinned by digest or sha256 in MODULE.bazel.
- One invocation builds the full multi-arch index (`oci_image_index`), so the
  per-platform matrix does not apply.
- Scratch-based images are first-class (no base image needed).

Caveats:

- rules_oci is "Unfunded, stable in maintenance mode" (its README). The
  Dockerfile lane remains the default, so this risk gates nothing.
- One job per image, always on `ubuntu-24.04` (amd64): rules_oci never
  executes target-arch binaries during the build, so no QEMU and no arm runner.
- The PR lane (images-pr.yaml) validates bazel definitions but does not build
  them; the first bazel build of a target happens in the release lane.
- goss tests and SBOM/attestation are not wired for the bazel lane yet.

### Add a bazel image

1. Create the image dir (`images/<name>/` or a co-located `image/` dir) with:
   - `image.yaml` with `build.type: bazel` and `build.target` (a Bazel label,
     example: `//images/yt-dlp:yt-dlp`)
   - `BUILD.bazel` with the rules_oci targets
   - a version block per the conventions below
2. Pin every artifact in the root `MODULE.bazel`: `http_file` with a sha256
   for release binaries (use the release checksums when they exist, example:
   the yt-dlp SHA2-256SUMS asset); `oci.pull` for base images when needed.
3. Define the targets in `BUILD.bazel`:
   - stage each pinned artifact into the package with `copy_file` (mtree
     content paths must be main-repo paths)
   - one `tar` layer per platform (mtree lines fix path, mode, and owner)
   - one `oci_image` per platform (`os` + `architecture`; no base on scratch)
   - one `oci_image_index` named to match `build.target`
   - a `:push` `oci_push` target beside the index; the release lane derives it
     from `build.target` by swapping the target name for `push`
   - an `oci_load` target for local `docker load` verification
4. Toolchain pins: `.bazelversion` holds the Bazel release (the Renovate
   bazelisk manager keeps it current); `.mise.toml` pins the same
   `aqua:bazelbuild/bazel` for local development. The BCR is the default
   registry, so MODULE.bazel needs no registry overrides.

### Artifact pin refresh (sync-pins class)

No Renovate datasource hashes a release asset, so artifact pins move by hand
with each version bump (the same problem class as ADR-0010 remote Dockerfile
hashes; a sync-pins extension for MODULE.bazel is future work):

1. Read the new release checksums (example: yt-dlp publishes SHA2-256SUMS).
2. Update the `http_file` URL and sha256 in MODULE.bazel.
3. The release lane fails closed until the pin matches the resolved version:
   the bazel job greps MODULE.bazel for the release download URL.

### yt-dlp pilot

The pilot (`images/yt-dlp/`) builds the ghcr `yt-dlp` image from the pinned
yt-dlp 2026.12.12 standalone release binaries (`yt-dlp_linux`,
`yt-dlp_linux_aarch64`; sha256 from the release SHA2-256SUMS asset, pinned in
MODULE.bazel). The source Dockerfile put the Python zipapp on an empty
scratch image; that image cannot run (no system Python), so the pilot uses
the standalone PyInstaller one-file binaries instead.

Those binaries need the glibc loader (`PT_INTERP`), libc, libdl, libpthread,
libz, and a writable /tmp for PyInstaller unpacking. The base image is
`gcr.io/distroless/base-debian13:nonroot`, digest-pinned in MODULE.bazel via
`oci.pull` (index digest
`sha256:90ec1ffea069bc956aefca8e868eaf22db7126950e25fc63913c07a5c518ec75`;
per-arch manifests `sha256:b3ad66008b92865440cee1e6b792346619808497651ae660567e41b99a59514e`
amd64 and `sha256:1dc675ba0ede83bcdeea2ad8eb8e715a8762d8d0c4d8682a17a78fa9b7e89434`
arm64/v8; verified live 2026-12-21). base-debian13 provides all of it: the
loader under usr/lib64 (reached through the usrmerge /lib64 symlink),
libz.so.1 (a libssl dependency since Debian 13; the debian12 distroless
flavors ship no libz), and /tmp mode 1777. The binaries' highest glibc
symbols are 2.14 (amd64) / 2.17 (arm64), so glibc 2.41 satisfies both. The
image config keeps the Dockerfile semantics: user 1000:1000, workdir /,
entrypoint /yt-dlp, layers at 0555
owned by 1000:1000.

Runtime proof is pending: static checks pass (the interpreter resolves
through the symlink chain, every NEEDED lib is present, /tmp is 1777), but
`docker run` needs a docker daemon (`bazel run //images/yt-dlp:load`, or the
first-push CI inspection). Until then the image is build-verified, not
run-verified.

### Local development

```bash
task images:bazel APP=images/yt-dlp   # validate + bazel build the target
bazel run //images/yt-dlp:load        # docker-load the built index (needs docker)
```

Bazel writes convenience symlinks (`bazel-bin`, `bazel-out`, ...); .gitignore
excludes them.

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
- **Fail-closed version resolution**: when an image is named explicitly
  (`--apps`) or the push lane runs (`--strict`), an unresolvable version
  fails the run instead of skipping; only unnamed all-runs keep the skip
  behavior (the next day's schedule retries).
- **Per-platform builds** run one job per image per platform, each pushing
  by digest; the merge job then creates the tagged multi-arch manifest with
  `docker buildx imagetools create` and fails the run (status gate) if any
  platform digest is missing.
- **Bazel builds** (`build.type: bazel`) run one job per image on
  `ubuntu-24.04`: `bazel build` verifies the target, and the push lane runs
  `bazel run :push` (rules_oci `oci_push`), which pushes the multi-arch index
  by digest and then applies the tags. The merge job skips these images (no
  per-platform digests exist) and verifies the pushed tag with
  `imagetools inspect`. See "Bazel Build Lane" above.
- **Build args**: `VERSION`, `PKGVER`, `REVISION`, `CHANNEL`, plus the SBOM
  scan flags. The old `CONTEXT` build arg is no longer passed; Dockerfiles
  must use paths relative to the image dir. The `ARG CONTEXT=.` default
  remains for source compatibility (example: the musepack patches COPY).
- **Remote Dockerfile bases**: when a matrix image declares `build.upstream`,
  the build job assembles it first (see "Remote Dockerfile Bases") and
  builds the assembled `.build/Dockerfile`. `build.type: bazel` with
  `build.upstream` is rejected by validate.py (bazel-lane assembly is not
  implemented).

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

**Fork PR action limit.** Fork PR workflows in this repo may only use
GitHub-published actions (`actions/*`). Any third-party action (`docker/*`,
`renovatebot/*`, personal-repo actions) fails the fork PR workflow graph
validation with `startup_failure` (bisect-proven 2026-12-21; the same
actions work on main events and same-repo PRs). Consequence: the PR lane
(`images-pr.yaml`) is inline — raw docker/buildx CLI plus GitHub actions
only. The release and scheduled lanes run on main, where third-party
actions are allowed.

## Security Requirements

- Base images in Dockerfiles are digest-pinned; Renovate keeps them current.
- Remote Dockerfile bases are dual-pinned: commit SHA plus raw-file sha256,
  verified fail-closed at build time; fetched content is never executed
  (ADR-0010).
- `images-pin-sync.yaml` least privilege: every job runs on `contents: read`
  (checkout only); pushes and the sync PR use short-lived bot-app tokens
  whose permissions come from the app installation, not the workflow block;
  event-derived values reach run blocks via `env:` only.
- Pushed artifacts carry SBOM and provenance attestations (`sbom: true`,
  `provenance: mode=max`); these flags are gated to the push lane (commit
  6a3f55781). PR-lane and local builds carry no attestations: the docker
  exporter cannot carry manifest lists. The SBOM scan flags
  (`BUILDKIT_SBOM_SCAN_CONTEXT/STAGE`) stay on for every build.
- Least-privilege permissions per job: `contents: read` default;
  `packages: write` only where images are pushed or merged;
  `persist-credentials: false` on every checkout.
- No secrets in build args or logs; the Discord webhook step is a no-op
  when the secret is absent.
- Every downloaded binary (goss, actionlint) is version-pinned and
  checksum-verified.
- Trust boundary for workflow expressions: `matrix.image.*` values come from
  the repo-owned `image.yaml` files; `validate.py` validates them on every
  PR and the build workflow re-validates them before building. Every matrix
  field reaches run blocks through `env:` values, quoted in the script;
  structured values (tags, platforms) pass through `toJSON` and `jq`. No
  run-block script text carries raw `${{ }}` interpolation. Workflow inputs
  likewise reach the shell only as env values (`PUSH`, `FORCE`, `APPS`).

## Inherited Risk Register

The migrated Dockerfiles carry pre-audit supply-chain risks inherited from
the containers repo. The follow-up path is Renovate `docker:pinDigests`
(digest pins), explicit checksum pins for downloads and ADDs, and
commit-pinned refs for mutable sources. These items do not block the
migration; each is a follow-up PR per image.

| Image(s) | Inherited risk |
| --- | --- |
| fava, samba-debian, redbot, k8s-crd-extractor, goatcounter, bird, radicale, talosctl-image-pull-agent, fortidynasync, musepack, rclone | Digestless base or toolchain FROM lines (debian:12, debian:12.2-slim, python:3.11-slim-bookworm, alpine:3.19.x/3.20, alpine:${ALPINE_VERSION}, ${VERSION} tags; radicale's digestless alpine:3.20.1 'jj' stage) |
| talosctl-image-pull-agent | Fully mutable source: digestless talosctl:v${VERSION} plus a webhook fetch from /releases/latest/download |
| joplin | Hardcoded server tag; tag drift between the version script (2.13.5-beta) and the fetched content (2.14.2-beta) |
| amd-gpu-dra-driver, cryptpad-sso, forticertinetes | ADD lines pinned by git tag (tag-mutable) |
| phanpy, radicale, goatcounter, opencode | Downloads or ADDs without checksums |
| caddy-distroless-base | xcaddy plugins built without @version pins |
| gotosocial, vaultwarden, cinny | ${VERSION}-tagged upstream stages (mutable tags) |
| Various | pip installs without hash pins |
| Root forticertinetes.sh | Known stale duplicate of the image support script; kept pending an owner decision (do not delete) |

## Containers Repo Wind-Down

This repo is the single source of truth for the container image build
definitions (ADR-0009 decision 8). After this integration merges,
JJGadgets/containers is superseded. Its remaining content stays there:
the deferred build defs (archived `elk` and deferred `lean-lsp-mcp`, see
the deferral notes above), `.archive/`, and the full git history.

Pending user steps for the repo owner (GitHub-side actions, not in this
repo):

1. Point the containers repo README at this repo.
2. Disable the containers repo workflows.
3. Archive (not delete) the containers repo, so the history and the
   attribution stay readable.

The Apache-2.0 attribution is retained via the root `CREDITS.md`.

## Local Development

```bash
task images:validate                  # validate all image.yaml definitions
task images:prepare APPS=cinny        # print the build matrices JSON
task images:changed BASE=HEAD^        # map a git diff to changed images
task images:sync-pins CHECK=true      # report dockerfileSha256 drift (no writes)
task images:assemble                  # verify assembly for every upstream image
task images:test                      # fixture-based self-checks for the scripts
task images:build APP=images/caddy-distroless-base   # local smoke build (needs docker)
task images:bazel APP=images/yt-dlp    # local bazel-lane build (needs bazel via mise)
```

`task images:build` assembles remote Dockerfile bases first for images with
`build.upstream` (ADR-0010) and smoke-builds the assembled `.build/Dockerfile`.

The offline test suite covers the remote-Dockerfile mechanism through the
`--fetch-override` test seam. The live-network test is env-gated:
`IMAGE_LIVE_TEST=1 task images:test` runs it against a real pinned upstream.

Scripts need Python 3 with PyYAML (`.github/scripts/images/requirements.txt`);
the repo venv (`.venv`) provides it via mise.
