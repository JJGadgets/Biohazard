# CI (GitHub Actions)

- **Repository checks** — compare the proposed merge with the PR base using the Go fixtures, source manifests and three local Kustomize builds. The optional flate comparison runs separately.
- **Flux Diff** — runs `flux-local` diff on PRs against `main`, then attempts to post the results as PR comments. Check the Kustomization and HelmRelease jobs separately. A failure while posting comments can hide a successful render, and one passing job says nothing about the other.
- **Renovate** — hourly, opens PRs for dependency updates. Most automerge. Uses semantic commits with scopes like `oci/<image>`, `helm/<chart>`, `mise/<tool>`, `gha/<action>`.
- **Flux Localhost Build** — rebuilds `kube/bootstrap/flux/flux-install-localhost-manifests.yaml` on Flux version bump, opens a PR.
- **OSTree Build** — weekly (Fri), builds and pushes OSTree images to GHCR.

## Change verification

Run [repository checks](../validation/README.md) against the intended base. Use paired flate inventories when both revisions render successfully. Record skipped checks and inspect storage lifecycle findings before recommending a merge.

- For fork work, resolve the current upstream main commit before branching. Base new work on that commit rather than a stale fork or unrelated feature branch. Review the complete diff and confirm the intended parent/base, head, repository and scope before opening the requested PR. Do not rewrite shared branches or sync a default branch implicitly.
- Use the repository's current tooling and pinned versions. For Kubernetes changes, render the affected chart and Kustomizations, check Flux substitutions, global patches, dependencies and cluster registration, and review the rendered resource diff against the intended baseline. See [FLATE.md](FLATE.md) for the offline renderer's limitations. Validate against the exact chart and CRD schemas when available.
- Inspect rendered and operator-generated workloads for security contexts, policy selectors, services, ports, PVC ownership, scheduling and resource behavior. Check the required startup, restart, reconciliation, upgrade, rollback and failure paths as applicable. Use runtime smoke tests and negative security checks when authorized and available. Do not claim a successful runtime deployment from offline rendering or count skipped checks as passes.
- Keep validation scoped to the actual change. Do not change CI workflows or shared policy to work around a feature branch failure unless that is the requested work. Do not expose secrets in logs, rendered outputs or fork CI; respect fork credential restrictions.
- Perform the required security audit and correct issues separately where applicable. Verify the final complete diff contains only intended changes.
