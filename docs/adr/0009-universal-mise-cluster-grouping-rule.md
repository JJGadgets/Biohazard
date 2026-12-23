# ADR-0009: Universal mise/Cluster Grouping Rule

## Status

Accepted

## Date

2026-12-20

## Deciders

Repo owner (JJGadgets / jj) directed this change via an agent-led conversation; the agent documented the decision for traceability.

## Context

ADR-0008 (this branch) established per-component named groups (Soft-serve, Esphome, Openclaw, Opencode, Velociraptor, Cert-manager) plus an extension of the Talos group, each with hardcoded `matchPackageNames`, because the earlier glob fix (commit `9970793f1`) only covered the Flux/Cilium/Kubernetes groups. Every new mise/cluster pair then needs a new hardcoded group rule.

The owner then asked to replace the six per-component groups with ONE universal rule that pairs mise updates with oci/helm/k8s/flux cluster updates without maintaining a hardcoded group list, keeping the Flux/Cilium/Kubernetes/Talos groups intact, delivered as a new separate PR based on the same branch.

Research against Renovate 45.43.9 established:

- There is NO built-in auto-pairing across managers/datasources: all builtin group presets are hardcoded lists.
- The only dynamic mechanism is a templated `groupName`: `lib/workers/repository/updates/branch-name.ts` compiles `update.groupName` with Handlebars (and derives `groupSlug`/the branch name from it). Available helpers include `replace` (regex, global), `lowercase`, `split`, `lookup`, `equals`, and `containsString` (`lib/util/template/index.ts`).
- Lexical pairing via the LAST PATH SEGMENT of `packageName` works for soft-serve (`charmbracelet/soft-serve` <-> `ghcr.io/charmbracelet/soft-serve`), esphome (`esphome` <-> `ghcr.io/home-operations/esphome`), openclaw (`openclaw` <-> `ghcr.io/openclaw/openclaw`), velociraptor (`Velocidex/velociraptor` <-> `docker.io/wlambert/velociraptor`), and future tools whose names align.
- It CANNOT pair opencode (npm `opencode-ai` <-> `ghcr.io/jjgadgets/opencode`) or cert-manager (github `cert-manager/cmctl` <-> the cert-manager chart): the tokens differ (`opencode-ai` vs `opencode`; `cmctl` vs `cert-manager`).
- Verified by rendering the template with Renovate's own `compile` against 30 real packageNames: 0 errors; all expected pairings equal, both exceptions unequal.

This ADR partially supersedes ADR-0008: the Soft-serve, Esphome, Openclaw, and Velociraptor group decisions are replaced by the universal rule; ADR-0008's Opencode/Cert-manager rules, its Talos extension, and its glob/automerge rationale remain in force.

## Decision Drivers

- Zero ongoing maintenance: new mise tools with name-aligned cluster packages pair automatically, no new group rule needed.
- One universal rule instead of six hardcoded component groups.
- Keep Flux/Cilium/Kubernetes/Talos (and all other existing component groups) behavior byte-identical.
- Do not change automerge policy: group automerge is the AND of members (`lib/workers/repository/updates/generate.ts`); the universal rule sets no automerge.
- Evidence-based: every pattern/template behavior verified against Renovate 45.43.9's own matcher/template code, not assumed.

## Considered Options

1. Keep the six hardcoded per-component groups from ADR-0008. Rejected - every new pair needs a new hardcoded rule; the owner wants zero group maintenance.
2. Renovate builtin group presets. Rejected - research shows all builtin presets are hardcoded lists; there is no auto-pairing across managers/datasources.
3. One universal rule with a templated `groupName` keyed on the last path segment of `packageName`, keeping the existing component groups and two hardcoded lexical exceptions (Opencode, Cert-manager). **(Chosen.)**

## Decision

We will replace the Soft-serve, Esphome, Openclaw, and Velociraptor rules from ADR-0008 with one universal rule in `.renovate/groups.json5`:

1. **UNIVERSAL RULE** - inserted immediately AFTER the 'Don't auto merge specific apps' rule and BEFORE the Cilium group, so every existing component group (Cilium, Flux, Flux-patch, authentik, Immich, 1Password, Talos, Kubernetes, Opencode, Cert-manager, app-template rules) is LATER in the array and therefore overrides the universal rule for its deps (Renovate applies packageRules top-to-bottom, later wins):

```json5
{
  "description": "Universal mise/cluster grouping: pair mise tools with same-name cluster packages",
  "groupName": "{{lowercase (replace '^.*/' '' packageName)}}", // one group per last package name segment
  "matchFileNames": [".mise.toml", "mise.toml", "kube/**"]
}
```

The template reduces each dep's `packageName` to its last path segment, lowercased, so a mise tool and its cluster counterpart (same final segment) share one dynamic group; groups are named after the tool, and the commit scope becomes `group/<token>` per `.renovate/commitMessage.json5`. No `automerge`, `versioning`, or `sourceUrl` is set.

2. **EXCEPTIONS** - the Opencode and Cert-manager rules from ADR-0008 are KEPT in place (they are already later than the universal rule, so they win for their deps) because lexical pairing is impossible for them (`opencode-ai` != `opencode`; `cmctl` != `cert-manager`).

3. **REMOVED** - the Soft-serve, Esphome, Openclaw, and Velociraptor rules from ADR-0008; the universal rule auto-pairs those four (verified tokens equal).

4. **UNTOUCHED** - Flux, Cilium, Kubernetes, Talos (incl. the `**/talosctl-image-pull-agent` extension), authentik, Immich, 1Password, the app-template rules, and every other rule - byte-identical (verified via complete-rule-object diff).

## Consequences

Positive:

- One universal rule; adding a new mise tool whose cluster image/chart shares its final name segment pairs automatically - no group maintenance.
- All existing component groups keep identical behavior (later-rule precedence verified rule-by-rule).
- No automerge change anywhere: the universal rule sets no automerge; group automerge is the AND of members; mise deps keep their automerge from the 'Auto merge all Mise versions' rule; the openclaw/opencode/cert-manager groups stay non-automerge per the existing rules.

Negative / accepted:

- Over-grouping: any two deps sharing a last segment group together. Concrete in-repo case: `ghcr.io/jjgadgets/minecraft-server` + `ghcr.io/itzg/minecraft-server` (unrelated images, minecraft2 + minecraft apps) now share the 'minecraft-server' group; a combined PR appears only when both have pending updates. Future same-segment collisions behave the same.
- Migration: deps gaining a dynamic `groupName` get NEW branch names (`groupName` -> `groupSlug` -> branch topic), so pre-existing solo PRs for soft-serve/esphome/openclaw/velociraptor (and other previously-ungrouped `kube/**` deps) may linger until closed or merged.
- The universal rule (later) overrides the pinDigest rule's `groupName: ""` for pinDigest deps in `.mise.toml`/`kube/**` - the same established pattern as every existing component group; the pinDigest `additionalBranchPrefix` is unaffected.
- kubernetes-api deps (depNames like HelmRelease/Kustomization/OCIRepository) and the gvisor release.conf custom dep now get single-member dynamic groups (e.g. 'helmrelease', 'gvisor'); behavior otherwise unchanged (solo PRs).
- opencode/cert-manager keep two small hardcoded exception rules - the irreducible minimum, since their names cannot be paired lexically.
- The `kube/bootstrap` flux-manifests dep (tag `'${FLUXCD_VERSION:=v2.8.5}'`) is skipped by lookup (invalid version) and is grouping-irrelevant; if it ever becomes concrete, the later Flux group captures it.

## References

- ADR-0008 (this branch): `docs/adr/0008-group-mise-tooling-updates-with-cluster-packages.md` - its per-component group decision is SUPERSEDED for Soft-serve/Esphome/Openclaw/Velociraptor by this ADR; the Opencode/Cert-manager rules and the Talos extension remain in force.
- Commits: `9970793f1` (prior glob fix), `577a6ba16` (this branch's six groups), `37e5cb021` (ADR-0008).
- Renovate 45.43.9 source: `lib/workers/repository/updates/branch-name.ts` (`groupName` compiled via Handlebars; `groupSlug` derived), `lib/util/template/index.ts` (helper registry: replace/lowercase/split/lookup/equals/containsString), `lib/workers/repository/updates/generate.ts` (group automerge = every), `lib/util/package-rules/` (rule precedence, matchFileNames-only rules), `lib/util/string-match.ts` (minimatch, dot:true nocase:true).
- Verification artifacts: template rendered with Renovate's own compile against 30 packageNames (0 errors); edited-config renovate-config-validator run (success); rule-ordering audit of all 256 lines of `.renovate/groups.json5`.
