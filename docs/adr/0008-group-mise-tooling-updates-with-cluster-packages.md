# ADR-0008: Group mise Tooling Updates with Cluster Component Packages

## Status

Accepted

## Date

2026-12-20

## Deciders

Repo owner (JJGadgets / jj) directed this change via an agent-led conversation; the agent documented the decision for traceability.

## Context

The repo tracks the same tools on two sides: cluster-side deps (docker images via the helm-values/flux/custom-regex managers, Helm charts via the helm manager, Kubernetes manifests, and Flux OCIRepository sources) and host/dev tooling in `.mise.toml` (the mise manager). For several components both sides exist, and their updates historically shipped as separate PRs, so the tool version and the deployed version drifted between update runs.

Evidence of drift:

- soft-serve v0.12.4 shipped as two PRs: `5b1ea1882` (mise) and `446a38384` (oci).
- esphome 2026.12.1 shipped as two PRs: `3df94c853` (mise) and `72f075a77` (oci).
- Talos: `aqua:siderolabs/talos` is pinned at 1.13.0 in `.mise.toml` while the cluster image `jank.ing/jjgadgets/talosctl-image-pull-agent` (which tracks Talos releases) is already at 1.14.8.

Commit `9970793f1` fixed three existing component groups (Flux, Cilium, Kubernetes) whose `matchPackageNames` globs never matched slash-containing `packageName`s, so mise tools never grouped with their cluster counterparts. This ADR extends that work: add new component groups and extend the Talos group so all remaining mise/cluster pairs land in one PR where possible.

Two Renovate internals constrain the design (verified against Renovate 45.43.9, the pinned self-update version in `.mise.toml`):

1. **`matchPackageNames` matches each dependency's `packageName`, not `depName`** (`lib/util/package-rules/package-names.ts`), and globs are evaluated with minimatch using `{ dot: true, nocase: true }` (`lib/util/string-match.ts`, `lib/util/minimatch.ts`). Pitfall: a pattern like `'**foo**'` behaves as single-segment `'*foo*'` and does NOT match slash-containing package names; `'**/foo'` (standalone leading `**/` segment) matches both bare and multi-segment names. All new patterns in this change were verified against Renovate 45.43.9's own minimatch (38/38 pass).
2. **mise `packageName` shapes**: `aqua:X/Y` -> `X/Y` (github-tags), `github:X/Y` -> `X/Y` (github-releases), `npm:X` -> `X`, `pipx:esphome` -> `esphome` (pypi); the core tool `soft-serve` resolves via the bundled mise registry to `charmbracelet/soft-serve` (github-releases). Cluster-side docker deps from the helm-values/flux/custom-regex managers get `packageName` = `depName` (the full image reference including registry).

## Decision Drivers

- Version consistency: tooling and deployment versions should move together, from one PR, so neither side drifts between runs.
- The oci/helm/k8s/flux cluster packages remain the PR main focus; mise updates are the secondary focus, but both land in the same PR.
- Do not change automerge policy: grouping must not silently enable automerge for members that were previously excluded, and must not disable it for members that were previously eligible.
- Evidence-based grouping: only pair dependencies that actually exist on both sides in this repo's inventory.
- Minimal, reversible change: `packageRules` entries in `.renovate/groups.json5` only; no manager or datasource changes.

## Considered Options

1. Status quo: separate mise and cluster PRs. Rejected - the drift evidence above shows the two sides diverge in practice.
2. One catch-all rule grouping every mise package with any cluster package. Rejected - there is no reliable glob for this: `packageName` shapes differ per backend (slash-containing vs bare), and a catch-all would over-group unrelated dependencies.
3. Per-component named groups, one rule per pair, named after the cluster component, with solo-update fallback. **(Chosen.)**
4. Pinning tool versions to cluster versions via talhelper/`talconfig.yaml`. Rejected - those pins are not Renovate-tracked, so they would drift silently.

## Decision

We will add or extend the following `packageRules` in `.renovate/groups.json5` (after the Kubernetes group, ~line 143, except the Talos extension):

1. **Talos (extended)** - `matchPackageNames` becomes `['**siderolabs/installer', '**siderolabs/talos', '**/talosctl-image-pull-agent']`. Groups the cluster image `jank.ing/jjgadgets/talosctl-image-pull-agent` (currently 1.14.8, tracks Talos releases) with mise `aqua:siderolabs/talos` (currently 1.13.0; a Renovate update to 1.14.8 is pending).
2. **Soft-serve** - `groupName` `Soft-serve`, `matchPackageNames` `['**/soft-serve']`, `sourceUrl` `https://github.com/charmbracelet/soft-serve`. Groups the `ghcr.io/charmbracelet/soft-serve` image (soft-serve app) with mise `soft-serve` (resolves to charmbracelet/soft-serve, github-releases).
3. **Esphome** - `groupName` `Esphome`, `matchPackageNames` `['**/esphome']`, `sourceUrl` `https://github.com/esphome/esphome`. Groups the `ghcr.io/home-operations/esphome` image (esphome app) with mise `pipx:esphome` (pypi).
4. **Openclaw** - `groupName` `Openclaw`, `matchPackageNames` `['**/openclaw']`, `sourceUrl` `https://github.com/openclaw/openclaw`. Groups the `ghcr.io/openclaw/openclaw` image (openclaw app) with mise `npm:openclaw`.
5. **Opencode** - `groupName` `Opencode`, `matchPackageNames` `['opencode-ai', '**/opencode']`, `sourceUrl` `https://github.com/anomalyco/opencode` (sst/opencode redirects here). Groups the `ghcr.io/jjgadgets/opencode` mirror image (openclaw app sidecar) with mise `npm:opencode-ai`. Versions may lag/diverge (image 1.18.31 vs npm 1.19.6 at time of writing); grouping keeps them visible together.
6. **Velociraptor** - `groupName` `Velociraptor`, `matchPackageNames` `['**/velociraptor']`, `sourceUrl` `https://github.com/Velocidex/velociraptor`. Groups the `docker.io/wlambert/velociraptor` image (velociraptor app; `latest` tag, digest-tracked) with mise `github:Velocidex/velociraptor` (github-releases).
7. **Cert-manager** - `groupName` `Cert-manager`, `matchPackageNames` `['**/cert-manager', '**/cmctl']`, `sourceUrl` `https://github.com/cert-manager/cert-manager`. Groups the cert-manager Helm chart (`kube/deploy/core/tls/cert-manager`, helm datasource) with mise `github:cert-manager/cmctl`. cmctl releases are built against matching cert-manager v1.x releases (cmctl v2.7.0 built against cert-manager v1.22.0), though version lines diverge (chart v1.20.1 vs cmctl v2.6.2).

Glob rationale: every cluster-side pattern uses a standalone leading `**/` segment (or a bare-name pattern for the npm case) so it matches full slash-containing image refs like `ghcr.io/charmbracelet/soft-serve`; every mise-side pattern uses the shape that matches the backend's `packageName` (bare `opencode-ai` for npm, `**/esphome` for pipx, `**/cmctl` for github). All patterns were verified against Renovate 45.43.9's own minimatch implementation (38/38 pass).

Automerge rationale: the new groups intentionally do NOT set `automerge`. Renovate generates group branch config in `lib/workers/repository/updates/generate.ts` (renovate 45.43.9), where `config.automerge` is the AND (`every`) of the members' automerge values, so omitting it preserves each member's existing policy:

- soft-serve, esphome, and velociraptor group PRs remain automerge-eligible (apps rule + mise rule) when all members are minor/patch/digest.
- openclaw and opencode group PRs are not automerge-eligible (exclusion rule, ~line 66).
- cert-manager group PRs are not automerge-eligible (`kube/deploy/core/**` rule near the end of the file).
- Solo updates in a named group keep their own resolved config, so solo behavior is unchanged.

Grouping semantics: a pair only shares a PR when both sides have updates in the same run; Renovate's single-update-group fallback gives a solo update its own PR. Renovate has no primary/secondary dependency concept for groups - the "main focus" is expressed by naming each group after the cluster component and by the commit-message scope `group/<groupName>` from `.renovate/commitMessage.json5`.

## Consequences

Positive:

- Tool and deployment versions for the seven components move together in one PR when both sides update in the same run, removing the drift shown by the soft-serve and esphome evidence commits.
- Each member's automerge policy is preserved exactly; no policy regression in either direction.
- The change is confined to `packageRules` in `.renovate/groups.json5` and is trivially reversible.

Negative / accepted:

- Extending the Talos group makes `talosctl-image-pull-agent` image updates non-automerge: the Talos rule sets `automerge: false` and is evaluated later than the apps rule, so it wins. Accepted because Talos tooling is security-sensitive core infrastructure and the agent image tracks Talos versions.
- The `kube/deploy/core` rule sets `separateMinorPatch` on the cert-manager chart dep; if the chart gets a patch while cmctl gets a minor, the update-type slugs diverge and the pair splits into two branches for that run. Flagged, not fixed - inherent to keeping the intentional core-component rule.
- The opencode pair can still show divergent versions in one PR (image 1.18.31 vs npm 1.19.6 at time of writing); grouping keeps them visible together but does not force them to equal versions.

Explicitly out of scope / not grouped (no matching cluster package, or no mise-side updates found in the `kube/` inventory): k9s, stern, kustomize, helm, restic (the volsync restic sidecar is not value-tracked), krew, krewfile, kubectx, kubecolor, flux-local, talhelper, gh, uv, pipx, language runtimes, and personal TUI tools.

Noted, not fixed here:

- `aqua:1password/cli` is not tracked by Renovate (`github.com/1Password/cli` returns 404; the aqua package has no repo mapping), so the 1Password pair has no mise side. The existing `1Password Group` pattern `'**1password**'` is also ineffective for the slash-containing `docker.io/1password/connect-api` / `connect-sync` names - a pre-existing bug noted for a future change.
- `talconfig.yaml` `talosVersion`/`kubernetesVersion` pins are not Renovate-tracked.
- The renovate-operator app (potential `npm:renovate` pairing) is unmerged.

Neutral:

- A pair only shares a PR when both sides update in the same run; solo updates still get their own PR via the single-update-group fallback.

## References

- Commit `9970793f1` - prior glob fix for the Flux, Cilium, and Kubernetes groups (this branch).
- Evidence commits: `5b1ea1882` (mise soft-serve v0.12.4), `446a38384` (oci soft-serve v0.12.4), `3df94c853` (mise esphome 2026.12.1), `72f075a77` (oci esphome 2026.12.1).
- Renovate 45.43.9 source: `lib/util/package-rules/package-names.ts` (matchPackageNames vs packageName), `lib/util/string-match.ts` and `lib/util/minimatch.ts` (glob evaluation, `{ dot: true, nocase: true }`), `lib/workers/repository/updates/generate.ts` (group branch config generation; `config.automerge` = `every` of member automerge; compiled as `dist/workers/repository/updates/generate.js` in the npm package).
- Repository files: `.renovate/groups.json5`, `.renovate/commitMessage.json5` (`group/<groupName>` scope), `.mise.toml`.
- Renovate grouping docs: https://docs.renovatebot.com/configuration-options/#groupname
