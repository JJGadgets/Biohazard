# CI (GitHub Actions)

- **Flux Diff** — runs `flux-local` diff on PRs against `main`, posts results as PR comments. All PRs to `main` trigger this.
- **Renovate** — runs in-cluster via renovate-operator (`kube/deploy/apps/renovate/`), hourly, opens PRs for dependency updates. Most automerge. Uses semantic commits with scopes like `oci/<image>`, `helm/<chart>`, `mise/<tool>`, `gha/<action>`.
  - The old GitHub Actions Renovate workflow is removed. The renovate-rebase automerge helper stays in GitHub Actions.
- **Flux Localhost Build** — rebuilds `kube/bootstrap/flux/flux-install-localhost-manifests.yaml` on Flux version bump, opens a PR.
- **OSTree Build** — weekly (Fri), builds and pushes OSTree images to GHCR.

## Change verification

- App structure conformance: Kustomizations rendering app manifests (`spec.path` under `kube/deploy/apps/`) outside `flux-system` must have a `vars.yaml` provider for their namespace (Flux resolves `postBuild.substituteFrom` in the referring Kustomization's namespace, and `SubstituteReference` has no namespace field). Run `task k8s:conformance` locally; the App Conformance workflow enforces it on PRs. Offline render gates cannot catch a missing `vars.yaml` (flate auto-skips Secret lookups).

- For fork work, resolve the current upstream main commit before branching. Base new work on that commit rather than a stale fork or unrelated feature branch. Review the complete diff and confirm the intended parent/base, head, repository and scope before opening the requested PR. Do not rewrite shared branches or sync a default branch implicitly.
- Git completion state: push feature branches with `-u` (or set upstream explicitly) so the branch tracks its remote. Before declaring a PR, task, or goal complete, verify the tracking ref exists and is in sync (`git status -sb`, `git branch -vv`) and that the PR head equals local HEAD. A PR created from a branch without upstream tracking is an incomplete state — restore tracking first (AGENTS.md rule 16).
- Use the repository's current tooling and pinned versions. For Kubernetes changes, render the affected chart and Kustomizations, check Flux substitutions, global patches, dependencies and cluster registration, and review the rendered resource diff against the intended baseline. See [FLATE.md](FLATE.md) for the offline renderer's limitations. Validate against the exact chart and CRD schemas when available.
- Inspect rendered and operator-generated workloads for security contexts, policy selectors, services, ports, PVC ownership, scheduling and resource behavior. Check the required startup, restart, reconciliation, upgrade, rollback and failure paths as applicable. Use runtime smoke tests and negative security checks when authorized and available. Do not claim a successful runtime deployment from offline rendering or count skipped checks as passes.
- Keep validation scoped to the actual change. Do not change CI workflows or shared policy to work around a feature branch failure unless that is the requested work. Do not expose secrets in logs, rendered outputs or fork CI; respect fork credential restrictions.
- Perform the required security audit and correct issues separately where applicable. Verify the final complete diff contains only intended changes.
