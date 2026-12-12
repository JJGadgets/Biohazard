# Repository checks

From the repository root, use the Go and Kustomize versions in `.mise.toml`. Set `BASE` to the intended target revision. On a fork this is usually `upstream/main`. The command compares a snapshot of that revision with the working tree, including uncommitted files.

```sh
task validate BASE=origin/main
```

With an existing base checkout, run `BASE_DIR=/absolute/path/to/base go -C validation test -count=1 -v ./...`. Without `BASE_DIR`, Go runs only the fixtures and skips the repository comparison. Always disable test caching when reading external files. Review untrusted changes to the tests and tooling before running them in isolation without production credentials.

## Coverage

The comparison reads non-SOPS manifest YAML under `kube/deploy`, including inactive definitions. It builds the shared Postgres, pguser and VolSync templates with Kustomize. Verbose output lists existing findings. New findings fail the comparison. An edit to an unmatched patch counts as new.

- Check patch target group, version, kind and name against the selected template. Label selectors and resources added by components still need review.
- Trace shared pguser inputs to a CNPG cluster, database owner, login role and credentials pushed to the app. Check HelmRelease references to those credentials.
- Compare declared app backup versions with adjacent Helm image pins or OCI chart tags. Check the VolSync manual trigger. Verify successful backup completion and rollout ordering separately.
- Check cross-namespace HTTPRoute, GRPCRoute and Envoy SecurityPolicy backendRefs against ReferenceGrants, including the forward-auth component.
- Flag storage removals, identity changes, class changes and retention changes for migration review. A source file move can also trigger this check. Inspect size changes separately.
- Check explicit replica counts on HPA and KEDA targets and LLMKube ModelPool members.
- Resolve inline local Markdown links from AGENTS.md and .agents. Heading anchors and external URLs are outside this check.

## Check rendered objects

For effective namespaces, Flux substitutions and component output, run a second comparison with paired multi-document YAML inventories. Use the same flate version and flags for both revisions. Keep output private. From the repository root with `BASE_DIR` exported, run the following in Bash.

```bash
(
  set -eu
  umask 077
  dir=$(mktemp -d)
  trap 'rm -rf "$dir"' EXIT
  flate build ks --restrict-egress --path "$BASE_DIR/kube" --allow-missing-kinds Secret > "$dir/base.yaml"
  flate build ks --restrict-egress --path ./kube --allow-missing-kinds Secret > "$dir/head.yaml"
  BASE_RENDER="$dir/base.yaml" HEAD_RENDER="$dir/head.yaml" go -C validation test -count=1 -v ./...
)
```

A failed render can still write partial YAML. Stop on failure and report the missing coverage. This mode uses rendered resources for database dependencies, backend grants, replica ownership, storage and VolSync triggers. It retains source checks for declared inputs. Helm-generated workloads, cluster registration, CRD validation and live behaviour still need separate checks.
