# ADR-0011: Manage Image Build Dependencies With Renovate

## Status

Accepted

## Date

2026-12-21

## Deciders

Repo owner (JJGadgets / jj) directed this feature. The plan was produced by agent research and is recorded here for traceability, mirroring the Deciders wording style of ADR-0002, ADR-0009, and ADR-0010. Documented defaults for points still open are listed in Open Questions.

## Context

ADR-0009 integrates the JJGadgets/containers image builds into Biohazard (per-image `image.yaml` build definitions co-located under `kube/deploy/**/image/` or `images/<name>/`, Dockerfile lane default plus a Bazel lane). ADR-0010 adds remote-Dockerfile bases pinned by commit SHA plus raw-file sha256, maintained by Renovate (commit pin) and by the `images:sync-pins` tooling (file hash). Both records introduce new dependency classes that must stay current for the build system to remain pinned, supply-chain-safe, and reviewable: version pins inside `image.yaml`, `FROM`/base images in Dockerfiles, remote-Dockerfile commit pins, and digests of the built images in the consuming manifests.

Renovate is this repo's established update mechanism (app images are digest-pinned and Renovate-managed per AGENTS.md). The question this record answers: how Renovate governs every dependency of the in-repo image build system, using as much existing machinery as possible and adding only what is genuinely new.

Research findings from the planning phase (verified against the repo files):

1. **The central runner already reaches the build definitions.** `.github/workflows/renovate.yaml` runs renovatebot/github-action with `RENOVATE_AUTODISCOVER_FILTER: "${{ github.repository_owner }}/*"` (JJGadgets/*) and `RENOVATE_INHERIT_CONFIG: true` with `RENOVATE_INHERIT_CONFIG_REPO_NAME`/`FILE_NAME` pointing at Biohazard's `.renovaterc.json5` — so every autodiscovered JJGadgets repo inherits Biohazard's config (this is why JJGadgets/containers' own `.renovaterc.json5` is schema-only). `RENOVATE_REQUIRE_CONFIG` is `optional`, the workflow exposes a `dryRun` `workflow_dispatch` input, and pushes touching `.renovaterc.json5` or `.renovate/**` on main re-trigger it. Anything added to Biohazard's config applies to the build definitions once they live in this repo — no new plumbing.
2. **Three dependency classes already work with zero changes.** (a) Digest pins of built images in kube manifests: the extends list already carries `docker:enableMajor`, `docker:pinDigests`, and `:automergeDigest`, and the docker manager covers `ghcr.io/jjgadgets/*` plus the Cloudflare alias hosts (`registry.jjgadgets.tech`, `jank.ing`, `jjgadgets.tech` — all verified in ADR-0009 to 307-redirect to `ghcr.io/v2`). (b) GitHub Action SHA pins: `helpers:pinGitHubActionDigests` is already in the extends list. (c) `FROM`/base-image tags and digests in Dockerfiles: the docker manager scans Dockerfiles; its default `managerFilePatterns` are not narrowed by the `/^kube/.+\.ya?ml$/` overrides in `.renovaterc.json5` (those narrow only flux/helm-values/kubernetes/kustomize), so Dockerfiles under `kube/**/image/` and `images/**` should be covered — this is documented as a verification step during implementation, not an assumption to ship unverified.
3. **`image.yaml` version pins need no new manager.** Biohazard's `.renovaterc.json5` already carries a generic annotation customManager with `managerFilePatterns: ["/.*/"]` whose matchStrings extract `# renovate: datasource=X depName=Y` annotations followed by a quoted value on the next line, from ANY file. Version pins in `image.yaml` therefore work with zero new config once the definitions land. Exotic sources use `customDatasources` (the gvisor-bundle manager is the in-repo precedent) or the retained `ci/latest.sh` script fallback, which is deliberately not Renovate-managed.
4. **Remote-Dockerfile commit pins have proven prior art.** joryirving/containers (comfyui-xpu) runs the git-refs datasource in production: `datasource=git-refs`, `currentValueTemplate=branch/tag`, `currentDigest=40-hex SHA`. Renovate runs `git ls-remote`; when the tracked ref's HEAD moves it opens a PR bumping the `commit:` pin. This matches ADR-0010's requirement that a human-meaningful `ref` anchor remain trackable. The companion `dockerfileSha256` field cannot be Renovate-maintained: no Renovate datasource or custom-manager mechanism can compute the sha256 of an arbitrary remote file (ADR-0010, research finding 2); that field stays owned by the sync-pins GHA job and `task images:sync-pins`.
5. **Collision surface is known and testable.** The flux/helm-values/kubernetes/kustomize managers in `.renovaterc.json5` all use `managerFilePatterns: ["/^kube/.+\.ya?ml$/"]`. Once ADR-0009's layout lands, those patterns also scan the new `kube/**/image/image.yaml` files. They contain no Kubernetes kinds, so the managers should be inert, but this must be verified in a dry-run; if noisy, add an `ignorePaths` entry or narrow the patterns.
6. **The preset structure is ready to extend.** `.renovate/customManagers.json5` (app-template managers), `groups.json5` (packageRules with groupName/automerge/additionalBranchPrefix), `commitMessage.json5` (semanticCommitScope conventions per datasource, e.g. `oci/`, `gha/`, `helm/`), and `labels.json5` (`renovate/type/{{updateType}}`, `kube/deploy/<area>`) are all wired through the extends list in `.renovaterc.json5`. New rules for the image-build file types belong there.
7. **Bazel support is assumed, not verified.** Renovate ships a bazel manager and a bazel-bcr datasource; this is assumed here and must be verified at implementation against Renovate docs/repo. The Bazel lane is phase 3 of ADR-0009, so this record only records the intent and the fallback (regex customManager, or manual pins with sync-pins-style checks).

The problem: ADR-0009 and ADR-0010 introduce new file types and dependency classes with no agreed update strategy. Without a decision, the migration risks a parallel, unmanaged update path (manual version edits, stale base images, drifted upstream Dockerfiles) or duplicated Renovate plumbing that fragments governance.

## Decision Drivers

- One Renovate configuration governs both builds and deployments; no new runner, no repo-local config.
- Everything stays pinned: base images digest-pinned, upstream Dockerfiles commit-pinned, version pins tracked.
- Upstream changes surface as reviewable PRs, never as silent drift.
- Automerge only where it is safe (digests of already-published built images); version bumps of build dependencies get human review by default.
- Reuse proven machinery: the docker manager, the existing generic annotation customManager, the git-refs datasource (joryirving production precedent).
- Split responsibilities along the verified capability boundary (ADR-0010): Renovate tracks refs and opens PRs; repo-native sync-pins tooling recomputes content hashes; no unverifiable magic in the central renovate container.
- Empirical verification gate: dry-run evidence before any config change lands.
- Reversibility: the mechanism is additive — images without `upstream` blocks or annotations are unaffected.

## Scope

In scope: how Renovate manages every dependency of the in-repo image build system (ADR-0009) and of the remote-Dockerfile pins (ADR-0010) — where the configuration lives, which managers/datasources cover which file types, packageRules for grouping/labels/commit messages, the automerge policy, the division of labour with the sync-pins tooling, and the verification gate.

Out of scope: the `image.yaml` schema itself (ADR-0009), the dual-hash pinning mechanism and sync-pins tooling (ADR-0010), the build lanes and CI workflows (ADR-0009), and implementation-level regex tuning (tracked as implementation work, gated by the dry-run step below).

## Decision

We will manage every dependency of the in-repo image build system and of the remote-Dockerfile pins with the existing central Renovate runner and preset structure — no new Renovate runner, no repo-local Renovate configuration. Concretely:

1. **Central config only.** All changes land in Biohazard's existing config: `.renovate/customManagers.json5` for the new git-refs manager; `.renovate/groups.json5`, `.renovate/labels.json5`, and `.renovate/commitMessage.json5` for packageRules; `.renovaterc.json5` only where a central knob is required. `RENOVATE_INHERIT_CONFIG` already propagates this to all JJGadgets repos — JJGadgets/containers' schema-only `.renovaterc.json5` is the evidence the pattern works.

2. **Built-image digest flow unchanged (already works).** Manifests keep their `tag@sha256` pins for `ghcr.io/jjgadgets/*` (and the alias hosts); the docker manager with `docker:enableMajor` + `docker:pinDigests` + `:automergeDigest` already covers them. This keeps the ADR-0009 migration safe: image names and tags do not change, so digest bumps continue uninterrupted.

3. **`image.yaml` version pins via the existing annotation manager, plus packageRules.** Version pins use the `# renovate: datasource=X depName=Y` annotation format with a quoted pinned value on the following line — consumed by the existing generic customManager (`managerFilePatterns: ["/.*/"]`), so zero new manager config is needed. The annotation format is documented in `docs/images.md`. PackageRules in `.renovate/*.json5` scoped to `**/image/**/image.yaml` and `**/image/**/Dockerfile` control grouping, labels, and commit-message scopes (mirroring joryirving's semanticCommitType and additionalBranchPrefix patterns where sensible); built-image manifest updates stay in their existing groups. Exotic sources use `customDatasources` (gvisor-bundle precedent) or the retained `ci/latest.sh` fallback.

4. **Remote-Dockerfile commit pins via one new git-refs customManager.** Added to `.renovate/customManagers.json5`:

```json5
{
  "description": ["Remote Dockerfile upstream commit pins (git-refs)"],
  "customType": "regex",
  "managerFilePatterns": ["/(^|/)image(/[^/]+)?/image\\.yaml$/"],
  "matchStrings": ["upstream:\\s*\\n\\s*repository: (?<packageName>https://github\\.[\\w.-]+/[\\w.-]+)\\n\\s*ref: (?<ref>[\\w./+-]+)\\n\\s*commit: (?<currentDigest>[a-f0-9]{40})"],
  "currentValueTemplate": "{{{ref}}}",
  "datasourceTemplate": "git-refs"
}
```

(Sketch; the regex is tuned to the exact `image.yaml` layout during implementation.) Renovate runs `git ls-remote`; when the tracked `ref` moves it opens a PR bumping `commit:` to the new 40-hex SHA. The `dockerfileSha256` field is NOT Renovate-maintained — no datasource hashes arbitrary remote file content (ADR-0010) — and is refreshed by the `images-pin-sync` GHA job and `task images:sync-pins`. Renovate `postUpgradeTasks` for same-PR hash refresh is recorded as a deferred optimization (binaries in the central renovate container unverified).

5. **Dockerfile `FROM`/base-image updates rely on the docker manager.** Base images are digest-pinned via the existing `docker:pinDigests` preset — a supply-chain requirement, not an option. The docker manager's default file patterns must cover files under `kube/**/image/` and `images/**`; this coverage is verified during implementation (the `/^kube/.+\.ya?ml$/` overrides narrow only the flux/helm-values/kubernetes/kustomize managers, not docker).

6. **Verification gate.** Any Renovate config change lands only after a dry-run demonstrates expected extraction and no false positives: a self-hosted `docker run renovatebot/renovate` with `RENOVATE_DRY_RUN=true` against a branch carrying the new config, and/or `renovate.yaml` `workflow_dispatch` with `dryRun: true` (plus `actionlint` on any workflow change). The dry-run must confirm: image.yaml version pins extracted via annotations, git-refs upstream pins extracted, and the k8s managers scanning `kube/**/image/image.yaml` produce no spurious updates.

7. **Bazel dependencies (future).** Prefer Renovate's bazel manager / bazel-bcr datasource if verified at implementation; otherwise a regex customManager; until then, pins are manual and checked sync-pins-style. The Bazel lane is phase 3 of ADR-0009, so this item records intent only.

## Rationale

- The central runner and inheritance already exist and are production-proven across JJGadgets repos; a new runner or repo-local config would duplicate the preset system and multiply the places config can drift.
- Three of the four dependency classes need zero new manager config (built-image digests, Action SHAs, annotation version pins). The existing generic annotation manager with `managerFilePatterns: ["/.*/"]` is the linchpin: it already extracts `# renovate:` annotations from any file in the repo.
- git-refs for upstream commit pins is the only datasource that fits ADR-0010's ref-plus-commit anchor, and it has production prior art (joryirving comfyui-xpu) rather than being a novel bet.
- Splitting responsibility along the verified capability boundary keeps each tool doing what it can actually do: Renovate tracks refs and opens PRs; sync-pins recomputes content hashes deterministically and locally testably; nothing unverifiable runs inside the central renovate container.
- Automerge is scoped to digests of built images (`:automergeDigest`); version bumps of build dependencies default to human review, because a bad version bump breaks the build pipeline itself, unlike a digest bump of an already-published image.
- The dry-run gate turns the k8s-manager collision risk into an empirical check before merge instead of a guess after the fact.

## Alternatives Considered

### Repo-local Renovate config in the integrated tree

Rejected: the central runner plus `RENOVATE_INHERIT_CONFIG` already exists and keeps one configuration to govern. JJGadgets/containers' schema-only `.renovaterc.json5` is direct evidence the inheritance pattern works.

### Renovate-managed sha256 for remote Dockerfiles

Impossible: no Renovate datasource computes the sha256 of arbitrary remote file content, and JSONata cannot chain two fetches ("new commit -> hash the file at it"). Documented honestly in ADR-0010 rather than pretended away; the file hash stays owned by sync-pins.

### Renovate postUpgradeTasks for hash refresh as the primary mechanism

Deferred: binary availability in the central renovate container is unverified, and the GHA sync job is deterministic and locally testable. postUpgradeTasks remains an open optimization (ADR-0010 Open Questions item 4).

### Migrating version detection entirely into Renovate annotations

Partially adopted: annotations are used wherever the source is Renovate-trackable, but `ci/latest.sh` detectors are retained for exotic sources (Codeberg/GitLab/salsa/date-based versions) that Renovate datasources do not cover. A fully annotation-only scheme would either drop those images or force every source into a customDatasource.

### Per-app Renovate config files

Rejected: duplicates the preset system and fragments governance across dozens of app directories.

### A dedicated Renovate runner/workflow for image builds

Rejected: the autodiscover filter and config inheritance already deliver the central config to the build definitions once they live in Biohazard; a second runner would duplicate scheduling, secrets, and cache management.

## Consequences

Positive:

- A single Renovate configuration governs both image builds and their deployments.
- Digest automerge keeps cluster updates flowing with zero new plumbing during the ADR-0009 migration.
- Upstream Dockerfile changes become reviewable PRs (commit bump) with automatic hash refresh, instead of silent drift.
- Annotation-based version pins are zero-config thanks to the existing generic manager.
- The dry-run gate keeps every config change empirically verified before it lands.

Negative:

- The k8s managers (`/^kube/.+\.ya?ml$/`) will scan the new `kube/**/image/image.yaml` files. They should be inert (no k8s kinds) but this must be verified; add an `ignorePaths` entry if they prove noisy.
- The git-refs regex needs tuning to the exact `image.yaml` layout (implementation detail, gated by the dry-run). The two custom managers (git-refs and the generic annotation manager) both scan `image.yaml`, so the dry-run must also confirm they do not double-extract the same pin.
- Renovate bazel manager/BCR support is unverified (phase-3 concern; fallback documented in the decision).
- `:automergeDigest` on built images means a bad rebuild could propagate quickly — mitigated by PR builds before release, skip-if-published, provenance/SBOM, and the existing driftDetection/Flux review flow for manifests.
- The commit-bump-before-hash-refresh window persists unchanged from ADR-0010 (mitigation: the sync job runs on the same PR before merge gates; build-time verification is the backstop).

Neutral or operational:

- The `# renovate:` annotation format for `image.yaml` version pins is documented in `docs/images.md`.
- Verification runs are reproducible: self-hosted dry-run container (`RENOVATE_DRY_RUN=true`) and/or `renovate.yaml` dispatch with `dryRun: true`; `actionlint` covers workflow edits.

## Open Questions

Documented defaults, recorded for traceability (non-exclusive where relevant):

1. Whether to add an `ignorePaths` entry for `kube/**/image/image.yaml` if the dry-run shows k8s-manager noise (default: only if noisy).
2. Group name/label scheme for image-build-file PRs (default: follow the existing `labels.json5`/`groups.json5` conventions, e.g. a dedicated `images` label).
3. Whether version-pin PRs for build definitions should automerge (default: no automerge for version bumps of build dependencies; digests of built images keep `:automergeDigest`).
4. Renovate bazel manager verification owner: the implementation phase of the bazel lane (ADR-0009 phase 3).
5. postUpgradeTasks adoption: deferred until the renovate container binaries are verified (mirrors ADR-0010 Open Questions item 4).

## Links

Repository references:

- Parent/companion records: [ADR-0009: Integrate JJGadgets/containers Image Builds Into Biohazard](0009-integrate-containers-image-builds.md), [ADR-0010: Pin Remote Dockerfiles With Dual Hashes and Local Patches](0010-pin-remote-dockerfiles-with-hashes-and-patches.md)
- ADR convention established by: [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md)
- Biohazard Renovate config: `.renovaterc.json5` (extends list incl. `docker:enableMajor`, `docker:pinDigests`, `:automergeDigest`, `helpers:pinGitHubActionDigests`; generic annotation customManager; gvisor customManager/customDatasource; k8s manager patterns)
- Renovate presets: `.renovate/customManagers.json5`, `.renovate/groups.json5`, `.renovate/commitMessage.json5`, `.renovate/labels.json5`
- Central Renovate runner: `.github/workflows/renovate.yaml` (autodiscover filter, `RENOVATE_INHERIT_CONFIG`, `dryRun` dispatch input)
- Sync-pins tooling (hash owner): ADR-0010 decision 3 (`task images:sync-pins`, `images-pin-sync` GHA job)

Upstream references:

- Renovate git-refs datasource / custom managers docs: https://docs.renovatebot.com/key-concepts/managers/
- joryirving/containers comfyui-xpu — production git-refs usage (`datasource=git-refs`, `currentValueTemplate=branch/tag`, `currentDigest=40-hex SHA`)
- Renovate postUpgradeTasks docs (run "before a commit is made")
- Renovate bazel manager and bazel-bcr datasource (assumed; verify at implementation)

## Follow-Ups

- Implementation tracking lives outside this ADR (the customManagers.json5 addition, the packageRules, and the dry-run evidence).
- The git-refs regex tuning and the k8s-manager collision check are gated on the dry-run verification step (decision 6).
- Any change to the update strategy — automerge policy for version pins, postUpgradeTasks adoption, or moving hash maintenance into Renovate — would supersede or amend this record via a new ADR.
