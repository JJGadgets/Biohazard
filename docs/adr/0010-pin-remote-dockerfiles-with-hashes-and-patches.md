# ADR-0010: Pin Remote Dockerfiles With Dual Hashes and Local Patches

## Status

Accepted

## Date

2026-12-21

## Deciders

Repo owner (JJGadgets / jj) directed this feature. The plan was produced by agent research and is recorded here for traceability, mirroring the Deciders wording style of ADR-0002 and ADR-0009. Documented defaults for points still open are listed in Open Questions.

## Context

ADR-0009 integrates the JJGadgets/containers image builds into Biohazard: per-image `image.yaml` build definitions with two build lanes (dockerfile default, bazel opt-in), co-located under `kube/deploy/apps/<name>/image/` or `images/<name>/`. ADR-0009's per-image schema already reserves an optional `upstream` block; this record decides what that block means and how it is verified. (Numbering note: ADR-0008 remains reserved by the in-flight `ciel-shieru/feat/pg-r2-backup-cronjobs` branch; this record is the companion 0010 named in ADR-0009's Open Questions item 6.)

The requirement, verbatim: "support the ability to directly use remote dockerfiles as base, with hash pin (both git hash and raw dockerfile file hash), and add patches on top, to avoid having to maintain a full copy of other projects' upstream Dockerfile (including tracking upstream changes) but still be able to customize and patch Dockerfiles."

Motivation: some upstream projects ship Dockerfiles that are the right base for our images — sensible build logic, multi-stage structure, pinned toolchains. Maintaining a full copied fork means tracking upstream changes forever. Remote-base-with-patches keeps only the delta.

Research findings from the planning phase (verified):

1. **Prior art.** joryirving/containers apps/bluetts keeps `*.patch` files next to the Dockerfile and applies them in-Dockerfile with fail-closed verification (patch plus a grep for a marker so a silently-unapplied patch fails the build). The reference repos otherwise copy Dockerfiles wholesale; none implements upstream-base-with-hash-pinning, so this mechanism is novel here.
2. **Renovate capability boundary.** Renovate's git-refs datasource (used in production by joryirving for comfyui-xpu: `datasource=git-refs`, `currentValueTemplate=branch/tag`, `currentDigest=40-hex SHA`) tracks when a ref moves. But NO Renovate datasource or custom-manager mechanism can compute the sha256 of an arbitrary remote file: datasources return version metadata, not content hashes, and JSONata cannot fetch two endpoints to chain "new commit -> hash the file at it". The file-hash pin therefore cannot be auto-maintained by Renovate alone — this is the honest limitation the design must work around.
3. **Biohazard precedent for multi-hash atomic versioning.** The gvisor `customManager` + `customDatasource` in `.renovaterc.json5` packs "date-sha256-sha256" into one version string, and `.github/scripts/check-app-conformance.py` is the established pattern for self-implemented verification scripts.
4. **Security context.** AGENTS.md: security first; supply-chain and vulnerability management; pin everything with hashes; default-deny posture. The build-time verification defined here is the security invariant: a mismatched or force-pushed upstream Dockerfile fails the build rather than silently building different content.

## Decision Drivers

- No Dockerfile forks: never maintain a full copied upstream Dockerfile again for a base we do not control.
- Upstream changes become reviewable: when the upstream Dockerfile changes, the change surfaces as a Renovate PR, not as silent drift.
- Supply-chain hardening: dual hash pinning (git commit SHA plus sha256 of the raw file) with fail-closed build-time verification, matching the repo's pin-everything posture.
- Customization stays minimal and reviewable: local delta lives in small ordered patches, not in forked files.
- Full Dockerfile flexibility: local-only stages can still be appended when a patch is not enough.
- Renovate compatibility: a human-meaningful ref anchor must remain trackable by the existing git-refs datasource.
- Deterministic, locally testable tooling: prefer repo-native scripts over unverifiable magic in the central renovate container.
- Reversibility: the mechanism is additive to ADR-0009's lanes; images without an `upstream` block are unaffected.

## Scope

In scope: the `build.upstream` schema in `image.yaml`, the build-time assembly and fail-closed verification flow, hash-pin maintenance tooling (sync-pins task and GHA job), the split of responsibilities with Renovate, patch file conventions, and the security posture of the mechanism.

Out of scope: the Renovate configuration specifics for the upstream blocks (companion ADR-0011), the build lanes themselves (ADR-0009), private-repo support, and individual app Dockerfile contents.

## Decision

We will pin remote (upstream) Dockerfiles as image build bases using dual hash pinning — a pinned git commit SHA plus the sha256 of the raw Dockerfile content at that commit — apply local patches on top at build time, and enforce drift fail-closed. Concretely:

1. **Schema.** `image.yaml` gains an optional `build.upstream` block:

   - `repository`: https URL of the upstream git repo
   - `ref`: branch or tag name that Renovate tracks (human-meaningful anchor)
   - `commit`: 40-hex git SHA the build pins to (Renovate-managed via the git-refs manager, ADR-0011)
   - `dockerfile`: path to the Dockerfile within the upstream repo at that commit
   - `dockerfileSha256`: 64-hex sha256 of the raw file content at that commit (enforced at build time)
   - `patches`: ordered list of local `.patch` files (git-apply format) applied after fetch
   - `build.dockerfile` (top-level, optional): local file whose stages are appended AFTER patches, for local-only stages (e.g. copying local support files)

   Fetch happens at the pinned commit via `https://raw.githubusercontent.com/<owner>/<repo>/<commit>/<path>`; commit-pinned raw fetches are immutable content.

2. **Assembly (`assemble_remote.py`).** Fetch the raw file, compute its sha256, and ABORT on mismatch (fail-closed; covers force-pushes, stale pins, and tampering). Materialize the assembled Dockerfile in a scratch `.build/` dir, `git init` + commit there, `git apply` each `patches/*.patch` in order with strict context checking (any failure aborts the build), append the local `build.dockerfile` if present, and hand the result to the normal build lane (dockerfile lane: buildx with the assembled file; per-image-dir context still applies for local support files).

3. **Hash maintenance (since Renovate cannot compute it).**
   - `task images:sync-pins` (local): recomputes `dockerfileSha256` for all upstream blocks; `--check` mode fails on drift (used by CI and pre-commit-style verification).
   - `images-pin-sync` GHA job: runs on PRs touching `image.yaml` files with upstream blocks and on a daily schedule. On PRs it pushes the recomputed pin to the PR branch (same-repo branch push, `contents: write` — same mechanics as Biohazard's `flux-localhost-build.yaml` bot push); on main it opens/updates a PR via the existing bot-app pattern.
   - Deferred optimization: Renovate `postUpgradeTasks` — docs confirm postUpgradeTasks run "before a commit is made", so file changes could land in the same PR; deferred because the central renovate container's available binaries are unverified, and the GHA job is deterministic and locally testable.

4. **Renovate's role (details in ADR-0011).** One new regex customManager matches upstream blocks and uses the git-refs datasource to detect when the tracked ref's HEAD moves, opening PRs that bump `commit:` to the new SHA. The `dockerfileSha256` field is then refreshed by the sync-pins job (step 3). Net effect: upstream Dockerfile changes surface as Renovate PRs (commit bump) plus automatic hash refresh, with build-time verification as the backstop.

5. **Known limitation.** Upstream Dockerfiles that COPY files from their own repo (not self-contained) cannot build from the remote file alone — such images keep a local Dockerfile that fetches pinned release artifacts by SHA (the musepack/goatcounter pattern). The lean-lsp-mcp pilot app falls in this class; its default treatment (ADR-0009 Open Questions item 7) is to restructure with a patch swapping COPY-stages for pinned release-artifact fetches, or fall back to a synthetic fixture for the mechanism pilot if restructuring proves costly.

6. **Patch conventions.** git-apply format (not plain diff/patch), numbered prefix for order (`01_`, `02_`, ...), one concern per patch, each patch expected to be verifiable: fail-closed by construction (`git apply` rejects on context mismatch), and Dockerfiles that mutate upstream lines further should grep-verify like joryirving's bluetts.

7. **Security posture.** Dual pinning means an attacker must control both the git object at the pinned SHA (impossible without breaking SHA-1/2 collision resistance or GitHub) AND the raw content hash to substitute content; a mismatch fails the build. No secrets in fetch URLs (public repos only; private-repo support is explicitly out of scope). Assembled Dockerfiles are not committed (scratch `.build/`, gitignored).

## Rationale

- The dual pin closes both attack surfaces the requirement names: the commit SHA pins what upstream content was reviewed, and the file sha256 pins what actually gets built. Either alone leaves a gap (see Alternatives).
- Verification before the build layer, in the runner, is where this repo can make it fail-closed and locally testable: build-time hash mismatch aborts deterministically, without layer-cache interference.
- Splitting responsibilities along the verified capability boundary keeps each tool doing what it can actually do: Renovate tracks refs and opens PRs (git-refs); repo-native scripts compute content hashes and refresh pins (sync-pins). No unverifiable magic in the central renovate container.
- Patches-next-to-Dockerfile follows the bluetts pattern already validated in the reference repos: the delta stays small, ordered, and reviewable in PRs.
- Appending a local Dockerfile after patches preserves ADR-0009's full Dockerfile flexibility for local-only stages without forking upstream content.
- The mechanism is additive: images without an `upstream` block are untouched, so adoption can proceed per-image.

## Alternatives Considered

### Vendoring full copies of upstream Dockerfiles

The status-quo problem: permanent fork maintenance and unnoticed upstream drift. Rejected by the requirement itself.

### Pinning only the git commit SHA (no file sha256)

Insufficient: a force-push or repo transfer can change content under the same SHA spelling on some hosts, and raw.githubusercontent content can differ from a locally-computed expectation. The requirement explicitly demands both hashes.

### Pinning only the file sha256 (no commit)

No trackable anchor for Renovate (git-refs needs a ref plus commit) and no way to review what changed upstream.

### In-Dockerfile fetch (RUN curl plus hash check inside the Dockerfile)

Moves verification into the build layer: harder to fail before layer caching, pollutes layer cache keys, no easy local tooling. Rejected in favor of pre-build assembly in the runner.

### Renovate-computed sha256 via custom datasource

Impossible: no datasource hashes arbitrary file content, and JSONata cannot chain two fetches. Documented honestly rather than pretended away.

### Renovate postUpgradeTasks for hash refresh

Viable but deferred: binary availability in the central renovate container is unverified. The GHA sync job is deterministic and locally testable; postUpgradeTasks adoption remains an open question.

### Base-image-level remote references (e.g. upstream FROM lines) instead of Dockerfile-level

Narrower: it only redirects FROM lines, not build logic. The requirement is Dockerfile-as-base.

## Consequences

Positive:

- No Dockerfile forks to maintain; only the delta (patches) is ours.
- Upstream changes become reviewable Renovate PRs (commit bump) with automatic hash refresh.
- Fail-closed verification hardens the supply chain: mismatched or force-pushed upstream content fails the build instead of silently building different content.
- Patches keep customizations minimal and reviewable; one concern per patch.
- Appended local stages preserve full Dockerfile flexibility.

Negative:

- Builds require a network fetch of the upstream file at build time (mitigation: raw.githubusercontent at immutable commit; retries; failures are loud).
- The two-field pin means a commit bump without a hash refresh transiently fails builds until sync-pins runs (mitigation: the sync job runs on the same PR before merge gates; documented workflow).
- The git-refs datasource tracks refs but cannot detect content changes at an unchanged ref (mitigation: daily sync plus build-time verification).
- Scratch-dir assembly adds a runner step (kept simple, no secrets).

Neutral or operational:

- Assembled Dockerfiles live in a scratch `.build/` dir (gitignored), not committed.
- Hash maintenance is CI-driven: PR-time push and a daily schedule; `task images:sync-pins --check` provides the same check locally.

## Open Questions

Documented defaults, recorded for traceability (non-exclusive where relevant):

1. Private upstream repos: out of scope (public only) — default; revisit if needed.
2. Pilot app: lean-lsp-mcp restructure (default) vs synthetic fixture fallback (documented).
3. Sync-job push mechanics: PR-branch push for PRs, bot PR for main (default, mirrors `flux-localhost-build.yaml`).
4. postUpgradeTasks adoption: deferred until renovate container binaries are verified.
5. Patch format: git-apply only (default).
6. Whether assemble output is cached for reproducibility debugging: `.build/` kept in runner workspace only (default).

## Links

Repository references:

- Parent record: [ADR-0009: Integrate JJGadgets/containers Image Builds Into Biohazard](0009-integrate-containers-image-builds.md) (per-image schema, build lanes, `upstream`/`patches` placeholders)
- ADR convention established by: [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md)
- Companion (to be written): ADR-0011 — Renovate integration for image build definitions (git-refs customManager for upstream blocks)
- Biohazard multi-hash precedent: gvisor `customManager`/`customDatasource` in `.renovaterc.json5` ("date-sha256-sha256" version string)
- Self-implemented script precedent: `.github/scripts/check-app-conformance.py`
- Bot-push precedent: `.github/workflows/flux-localhost-build.yaml`

Upstream references:

- joryirving/containers apps/bluetts — patches-next-to-Dockerfile with fail-closed grep verification
- joryirving comfyui-xpu — production git-refs datasource usage (`currentValueTemplate=branch/tag`, `currentDigest=40-hex SHA`)
- Renovate git-refs datasource docs: https://docs.renovatebot.com/key-concepts/managers/
- Renovate postUpgradeTasks docs (run "before a commit is made"): https://docs.renovatebot.com/docker/getting-started/
- raw.githubusercontent.com commit-pinned fetch semantics (immutable content at a commit)

## Follow-Ups

- Implementation tracking lives outside this ADR (the `assemble_remote.py` script, `task images:sync-pins`, and the `images-pin-sync` workflow).
- ADR-0011 (Renovate integration) follows from this record; the git-refs customManager details live there.
- Any change to the dual-pinning scheme, the assembly flow, or the sync tooling would supersede or amend this record via a new ADR.
