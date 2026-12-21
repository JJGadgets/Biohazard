# ADR-0007: Integration Tests Against the k8s-ir Mock Kubernetes API

## Status

Accepted

## Date

2026-12-19

## Deciders

Repo owner (JJGadgets / jj) directed this feature via an explicit request and made the key choices (use of k8s-ir, a dedicated `integration` cluster profile, dual local/GHA execution) agent-led; the agent documented the decisions for traceability. The owner explicitly directed the use of the k8s-ir repository, including its sign-off on the license risk recorded below.

## Context

The biohazard production cluster is reconciled by Flux from this repo. Today the repo validates changes with offline render checks only (`task k8s:conformance`, `flate test`, the Flux Diff workflow). There is no integration test layer that exercises manifests against a running Kubernetes API: render success is not deployment success, and nothing proves that a kustomization applies, that a workload reaches Ready, or that a Service routes.

The owner requested integration tests built on k8s-ir (https://github.com/whazor/k8s-ir): a single-node Kubernetes API implementation written in LLVM IR, built for local dev and CI. Verified findings (2026-12-19 against upstream):

1. **Fast, disposable clusters.** Each test gets a fresh cluster; ~20 ms to API readiness. The server runs as `bazel-bin/k8s-ir [port]`; the first stdout line is the bound URL and `/readyz` is the public health check.
2. **Build model.** Built with Bazel 9.3.2 + Nix (`<nixpkgs>` required). `//:server` is a clang-linked genrule against Nix-provided shared libraries — not statically linked, not portable, no prebuilt binaries. There are **no GitHub releases** (404 on `releases/latest`). The repo is actively pushed (HEAD `90e898c51af012d6fd87b6791bc58edf959debe0`, pushed 2026-12-19T15:01Z).
3. **No LICENSE.** GitHub's API reports `license: null` and there is no root LICENSE file (only `tests/cluster-template/LICENSE`, the upstream MIT license of the onedr0p/cluster-template fixture at commit `1ce18b6`). The README states: "k8s-ir is written in LLVM IR and offers no safety guarantees. Use it for trusted development and test workloads only." This is a legal/supply-chain risk, recorded under Risks below.
4. **Server run model.** Env vars: `K8S_IR_DB` (SQLite), `K8S_IR_CERT`/`K8S_IR_KEY` + `K8S_IR_TOKENS` (TLS + bearer), `K8S_IR_BUNDLE` xor `K8S_IR_IMAGES` (prepared OCI catalog of pinned registry.k8s.io amd64 images: agnhost 2.56, busybox 1.37.0-1, httpd 2.4.38-4, jessie-dnsutils 1.7, nginx 1.14-4, pause 3.10.1), `K8S_IR_NETWORK=isolated|rootless|ebpf`, `K8S_IR_CGROUP`. Needs Linux user-namespace/mount support; connected modes need bridge/veth; ebpf mode needs a dedicated privileged VM. **Cannot run natively on macOS.**
5. **API subset.** core/v1, apps/v1, batch/v1, coordination.k8s.io, and the RBAC JSON APIs; a cilium.io/v2 subset in eBPF mode. Manifests need `kubectl create/apply --validate=false` (no CRD registry). Limits: single node named "local"; no rolling-update strategy; <=64 replicas per parent; single-completion Jobs; no PV manager; no CNI plugin interface; no kubelet protocol; label selectors are one label requirement plus `metadata.name`; no k8s NetworkPolicy objects (Cilium policies only); no host ingress; no IPv6/UDP services; probes supported in catalog mode (check the Ready condition separately from the Running phase); <=32 containers per pod.
6. **Flux works on k8s-ir, proven upstream.** Upstream `//:gitops` runs the four Flux v2.10.2 controllers (source-controller, source-watcher, kustomize-controller, helm-controller) as plain local processes against the mock API, installs the home-operations echo chart 0.2.7 from a loopback OCI endpoint, and asserts install -> readiness-probe failure (UpgradeFailed) -> git revert -> recovery. `tests/cluster-template/` (the onedr0p fixture, MIT) is the reference layout. Upstream also pins flux CLI v2.10.2 (linux/amd64, sha256 `bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544` — the same version this repo's mise pins) and kubectl v1.34.1 (sha256 `7721f265e18709862655affba5343e85e1980639395d5754473dafaadcaa69e3`).
7. **Upstream already guards Biohazard netpols.** k8s-ir contains Cilium policy fixtures for this repo: `tests/cilium/` selects complete netpol documents from Biohazard pinned at commit `7df4168b31ce641dc36e2b016167b5b595734fb3` (3 commits behind upstream HEAD), renders template vars, and runs them in QEMU VMs with eBPF mode (`bazel test --jobs=2 //tests/cilium:all_policies`). The Biohazard-side integration tests must NOT duplicate that work.
8. **The real profile cannot run on k8s-ir.** The real biohazard master kustomization (rook-ceph, external-secrets, cert-manager, GPU operators, monitoring) relies on CRD kinds k8s-ir cannot serve. The integration cluster profile must therefore be a deliberately small standalone manifest set.

## Decision Drivers

- Disposable, fresh-cluster-per-test integration runs with near-instant API readiness (~20 ms).
- The same harness script runs locally and in GitHub Actions, so local and CI results agree.
- Minimal footprint: a single-node mock API; no Talos, no real cluster, no production workloads touched.
- Fork safety and secret hygiene: the GHA workflow needs zero secrets and read-only permissions.
- Pinning discipline: the dependency has no releases and no license, so the pin must be a commit SHA and updates must be manual.
- Do not duplicate upstream's existing Biohazard Cilium policy coverage.
- Honest local story: k8s-ir cannot run natively on macOS; the limitation must be documented, not hidden.

## Scope

In scope: the decision to adopt k8s-ir as the integration-test target, including the new `kube/clusters/integration/` cluster profile, the `tests/integration/` harness, the submodule pinning strategy, the `integration` Taskfile namespace, and the `.github/workflows/integration.yaml` workflow.

Out of scope: rendering or applying the real biohazard core stack against k8s-ir; a Cilium agent; Envoy; monitoring; storage; ExternalSecrets; Immich-scale tests; the upstream conformance suite; duplicating upstream's Biohazard cilium policy fixtures; the pre-existing ADR number collisions (two ADR-0004 files and two ADR-0005 files exist — noted as repo debt, not fixed here).

## Considered Options

1. Pinned-SHA git submodule of k8s-ir, kustomize-first test harness, rootless network mode default. **(Chosen.)**
2. Clone-at-SHA in CI without a submodule: simpler submodule hygiene, but the pin would be duplicated in workflow glue, and local runs become awkward. Kept as a fallback if submodule or license handling blocks the primary option.
3. kind/k3s-based integration cluster. Rejected: the owner explicitly chose k8s-ir; a k3s comparison already exists upstream; kind is heavier and less disposable than a 20 ms fresh mock API.
4. Wire the real biohazard profile through Flux onto k8s-ir. Rejected: k8s-ir cannot serve the CRD kinds the real profile needs (HelmRelease, ExternalSecret, Rook, cert-manager, and similar). Flux reconciliation is kept only as a stretch test against the integration profile, using upstream's proven controllers-as-processes pattern.
5. Duplicate upstream's Biohazard Cilium policy fixtures on the Biohazard side. Rejected: upstream already guards those netpols in QEMU/eBPF mode at pinned commit `7df4168b31ce641dc36e2b016167b5b595734fb3`.

## Decision

We will add integration tests using k8s-ir, structured so the same harness runs locally and in GitHub Actions, with a dedicated disposable cluster profile at `kube/clusters/integration/`.

### 1. New cluster profile: `kube/clusters/integration/`

The profile mirrors the repo's multi-cluster layout but is stripped for a disposable single-node mock:

- `flux/kustomization.yaml` — integration-only resources; NO `flux-repo.yaml` GitRepository, so nothing polls GitHub.
- `config/` — plain ConfigMap variables (`CLUSTER_NAME=integration`); no ExternalSecrets, no 1Password, no sops.
- `apps/` — a canary app: namespace, Deployment using a k8s-ir catalog image by exact catalog name, Service, ConfigMap, and one simple label-based netpol pair.
- `README.md` — documents the profile and its exclusions.

Deliberate exclusions, each justified:

- No `talos/` — there is no real node to provision.
- No rook-ceph/CSI/VolSync — k8s-ir has no PV manager.
- No external-secrets — the cluster is disposable; plaintext test credentials only.
- No real DNS/ingress/cert-manager — the mock API serves no CRDs.
- No multi-node/GPU — single node only.
- No production netpol complexity — one simple label-based pair.
- No global-patch/label machinery — the profile is standalone.

The profile is applied with `kustomize build | kubectl apply --validate=false`. It is NOT wired into the biohazard cluster and is NOT reconciled by real Flux in iteration 1.

### 2. Test harness: `tests/integration/`

- `run.sh` entrypoint + `lib.sh` (start server, wait for `/readyz`, run tests, tear down). One script, used identically locally and in GHA.
- `tests/01-profile-render.sh` — `kustomize build` succeeds; yq kind/namespace assertions.
- `tests/02-api-smoke.sh` — fresh cluster in isolated mode; `/readyz`; node `local` Ready; apply the profile; assert namespaces/ConfigMap exist.
- `tests/03-canary-ready.sh` — rootless mode + catalog image; Deployment reaches the Ready condition; `replicas=1`.
- `tests/04-service-routing.sh` — Service ClusterIP routes to the canary via the in-process proxy; negative check: a non-matching selector has no endpoints.
- Stretch, guarded by env/runner capability and skipped otherwise: `05-netpol-deny.sh` (Cilium policy deny/allow pair modeled on the upstream `tests/cilium` fixtures, eBPF in a VM) and `06-flux-reconcile.sh` (Kustomization-only Flux reconciliation replicating the upstream gitops pattern: local bare git repo seeded from the profile, the four Flux v2.10.2 controllers as local processes, CRDs + root Kustomization applied with `--validate=false`, assert `lastAppliedRevision`; no Helm in iteration 1).

### 3. Dependency pinning: git submodule

k8s-ir is obtained as a git submodule at `tests/integration/k8s-ir`, pinned at SHA `90e898c51af012d6fd87b6791bc58edf959debe0` (2026-12-19). No releases exist, so the SHA is the only available pin. Bazel commands run from inside the submodule checkout, because that is where Bazel labels resolve. One pinned SHA constant lives in `.taskfiles/integration/Taskfile.dist.yaml` vars and the workflow env, cross-checked by a harness assertion that the submodule HEAD equals the pin.

Renovate: `ignorePaths` for `tests/integration/k8s-ir/**`, plus a manual `integration:pin` bump task. Auto-bumping an unlicensed, no-release, fast-moving dependency is against the repo's security posture.

### 4. Runtime posture

Fresh cluster per test run; the anonymous dev API is bound to loopback only. Upstream's warning is honored: "trusted development and test workloads only." No secrets in fixtures or logs; the GHA artifact upload on failure excludes kubeconfig/token material.

### 5. Taskfile namespace: `integration` (alias `it`)

New `.taskfiles/integration/Taskfile.dist.yaml`, included from `Taskfile.dist.yaml` as namespace `integration` (alias `it`), following repo conventions (`.dist.yaml` naming, one-line ASD-STE100 comments, fail-fast vars):

- `integration:build` — submodule at the pinned SHA; `bazel build //:server`; `bazel run //tools/oci:prepare` into a gitignored work dir (`.local/k8s-ir-work/`).
- `integration:test [T=<test>]` — run all or one test; default `K8S_IR_NETWORK=rootless`, with an ebpf override for VM runs.
- `integration:shell` — start the server plus a shell with kubectl env, mirroring upstream `./dev/start`.
- `integration:pin` — manual SHA bump helper.

### 6. GHA workflow: `.github/workflows/integration.yaml`

- Triggers: `pull_request` paths-filtered to `kube/clusters/integration/**`, `tests/integration/**`, `.taskfiles/integration/**`, and the workflow itself; plus `workflow_dispatch`.
- Runner: `ubuntu-latest` (amd64 native, matches the catalog). Checkout with submodules. Nix installed via a digest-pinnable installer (verified during implementation). Bazel via bazelisk driven by the submodule's `.bazelversion` (9.3.2 — do not drift).
- Caching: `actions/cache` on the Bazel output base + Nix store, keyed by the `MODULE.bazel.lock` hash and the k8s-ir SHA.
- Steps: `task integration:build` then `task integration:test`. Upload artifact on failure (excluding kubeconfig/token material). `timeout-minutes` set from measurement — cold Bazel+Nix build time is unknown at decision time.
- Fork-safe: zero secrets, `permissions: contents: read`, no status pushes. All third-party actions pinned by full commit SHA (digest) per the repo's pinning rule.

Runner capability constraint and resolution (verified during runtime verification, fork run diagnostics 50518602019/50519071813): hosted Ubuntu runners ship `kernel.apparmor_restrict_unprivileged_userns=1`, which blocks the unprivileged userns+netns creation k8s-ir rootless mode needs for the non-root runner user. The workflow therefore flips the knob via `sudo sysctl` in an "Enable unprivileged user namespaces" step (ephemeral job VM only), after which the harness's capability probe succeeds and the server runs NON-ROOT (the upstream author's configuration). Documented fallback: if the flip is unavailable and passwordless sudo exists, the harness runs the server under sudo (pidfile wrapper, reliable kill); known limitation there: k8s-ir at the pinned SHA returns HTTP 500 on Deployment creation when running as root WITH the image catalog (bare Pods work as root; non-root+catalog works — full evidence in fork runs 50522253205/50522806406/50523750600); prefer the knob-flip path on hosted runners.

### 7. Local macOS story (documented honestly)

k8s-ir cannot run natively on macOS (it needs Linux user namespaces, mount support, and bridge/veth). The preferred local path is an amd64 Linux VM (OrbStack/colima; Apple Silicon runs amd64 via Rosetta/QEMU — the catalog is amd64-only) with Nix+Bazel inside, running `task integration:test`. GHA `ubuntu-latest` is the authoritative runner; local runs are best-effort. mise has no Bazel/Nix backend — Nix and Bazel are installed outside mise, per the global AGENTS.md guidance, with a note in `tests/integration/README.md`.

### 8. Version pins

- k8s-ir: SHA `90e898c51af012d6fd87b6791bc58edf959debe0` (2026-12-19).
- Bazel: 9.3.2 (upstream `.bazelversion`; do not drift).
- Nix: nixpkgs revision `ac62194c3917d5f474c1a844b6fd6da2db95077d` — the HEAD of the nixos-25.05 channel as pinned on 2026-12-20 (the upstream commit is dated 2026-01-02, "[Backport release-25.05] treewide: fix or-as-identifier (#475901)"). This is the CHANNEL revision (what `nix-channel --update` serves via the channels.nixos.org 302 pointer), not the newer release-25.05 branch tip. It is a manual-bump constant (`NIXPKGS_REV` in `.github/workflows/integration.yaml`), like the k8s-ir SHA pin, and is included in the `actions/cache` key. A non-fatal workflow drift check warns (`::warning::` annotation) when the live channel revision diverges from the pin; the build continues because upstream channel movement is expected.
- kubectl: the harness may use the repo's mise kubectl (1.35.4) against the mock API over HTTP; this is a documented skew vs upstream's kubectl v1.34.1 pin (sha256 `7721f265e18709862655affba5343e85e1980639395d5754473dafaadcaa69e3`).
- Flux CLI: v2.10.2 (matches the repo's mise pin; sha256 `bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544` upstream) — stretch test only.
- Canary images: referenced by exact k8s-ir catalog names (already digest-pinned upstream).

## Rationale

- k8s-ir gives a fresh API server in ~20 ms with no cluster infrastructure, which matches the disposable testing model and keeps the GHA workflow fork-safe (no secrets needed).
- Upstream has already proven the two riskiest patterns this repo needs: Flux controllers as plain processes against the mock API, and Biohazard Cilium netpols in eBPF mode. Reusing those patterns (and not duplicating the netpol fixtures) keeps the test surface minimal.
- A pinned-SHA submodule is the only honest pin for a dependency with no releases; a single SHA constant cross-checked by an assertion avoids drift between Taskfile and workflow.
- Rootless mode as the default network mode is the least-privileged mode that still allows Service routing; eBPF mode (the only mode that enforces Cilium policies) needs a dedicated privileged VM and is therefore a capability-guarded stretch test.
- The integration profile is deliberately standalone because k8s-ir cannot serve the CRD kinds of the real biohazard stack; forcing the real profile through would test the mock's gaps, not the repo's manifests.
- The decision is reversible: the submodule, profile, harness, and workflow are all additive; they can be removed or replaced (e.g. with the clone-at-SHA fallback) without touching production manifests.

## Risks and Mitigations

- **No upstream LICENSE at the pinned snapshot (legal/supply chain).** At decision time GitHub reported `license: null` and no root LICENSE existed. Update: upstream added an Apache-2.0 LICENSE on 2026-12-19 (commit d04dd1f975b8, "License k8s-ir under Apache 2.0 and document eBPF and fixture terms"; https://github.com/whazor/k8s-ir); the repo API now reports `license: apache-2.0`. Our submodule pin (`90e898c5`, 2026-12-19T15:01Z) PREDATES that commit, so the pinned snapshot still has no license file. Mitigations: pin the SHA; do not redistribute binaries; the owner directed usage and sign-off is recorded above; do not automerge updates. Bumping the pin to a licensed snapshot is an optional follow-up requiring re-verification.
- **Cold Bazel+Nix GHA build time unknown.** Mitigations: actions/cache on the Bazel output base + Nix store; set `timeout-minutes` from measurement; schedule-only fallback if the build proves too slow for PR gating. Build reproducibility is pinned via the nixpkgs revision constant plus the non-fatal drift warning documented in Version pins.
- **Nix install in GHA.** Mitigation: verify a digest-pinnable Nix installer during implementation.
- **macOS local runs.** k8s-ir needs a Linux amd64 environment; documented as a VM requirement with GHA authoritative.
- **Fast-moving unlicensed upstream, "no safety guarantees."** Mitigations: pinned SHA + manual `integration:pin` task; upstream-stream failures are treated as expected, not as repo regressions.
- **k8s-ir API gaps** (no k8s NetworkPolicy objects, no CRD registry, `--validate=false` required, selector limits of one label + name). Mitigation: the profile and tests are designed around these limits, and the limits are documented in the profile README and this ADR.
- **Pre-existing ADR number collisions** (two ADR-0004 files, two ADR-0005 files). Noted; not fixed in this change.

## Consequences

Positive:

- A real integration-test layer exists: manifests are applied against a running Kubernetes API and workload readiness, Service routing, and (stretch) policy enforcement and Flux reconciliation are asserted.
- The same harness runs locally and in GHA, so local results predict CI results.
- Fresh clusters per run make tests hermetic and fast (~20 ms to readiness).
- The dependency is pinned by SHA with an assertion-guarded single source of truth; Renovate cannot silently bump an unlicensed dependency.
- Upstream's proven Flux-as-processes and Cilium fixture patterns are reused instead of reinvented; upstream's Biohazard netpol coverage is not duplicated.

Negative:

- An unlicensed, no-release dependency is now part of the repo's test chain; legal exposure remains and is bounded only by pinning and non-redistribution until upstream adds a license.
- CI cost depends on cold Bazel+Nix build time, which is unmeasured at decision time; caching and timeout tuning may be needed after the first runs.
- Local runs on macOS require an amd64 Linux VM; local testing is best-effort and GHA is authoritative.
- The integration profile is a second cluster layout to maintain alongside `kube/clusters/biohazard/`; drift between the two is possible (mitigated by the profile being deliberately minimal).
- `--validate=false` means apply-time validation is skipped; tests must compensate with explicit assertions.

Neutral or operational:

- The stretch tests (05, 06) require runner capabilities (privileged VM for eBPF; local git + Flux controllers for reconciliation) and skip where unavailable. The suite was verified green end-to-end on fork run 50525038349 (2026-12-19; tests 01-04 passed), and tests 05/06 remain capability-guarded (eBPF VM / Flux flags) until such runners are provided.
- Nix and Bazel are installed outside mise for the integration path; this is documented in `tests/integration/README.md`.
- kubectl skew (mise 1.35.4 vs upstream 1.34.1) is documented; if it causes behavior differences, the harness pin is revisited in a follow-up ADR.
- Implementation tracking lives outside this ADR.

## Links

External:

- k8s-ir: https://github.com/whazor/k8s-ir (pinned at https://github.com/whazor/k8s-ir/tree/90e898c51af012d6fd87b6791bc58edf959debe0, 2026-12-19)
- Upstream Flux-on-k8s-ir proof (`//:gitops`): https://github.com/whazor/k8s-ir (tests/gitops)
- Upstream Biohazard Cilium fixtures (`//tests/cilium`, Biohazard pinned at 7df4168b31ce641dc36e2b016167b5b595734fb3): https://github.com/whazor/k8s-ir (tests/cilium)
- Upstream cluster-template fixture (onedr0p, MIT, commit 1ce18b6): https://github.com/onedr0p/cluster-template
- Flux v2.10.2: https://fluxcd.io

Repository references:

- `kube/clusters/integration/` (new profile)
- `tests/integration/` (new harness, incl. k8s-ir submodule)
- `.taskfiles/integration/Taskfile.dist.yaml` (new namespace, included from `Taskfile.dist.yaml`)
- `.github/workflows/integration.yaml` (new workflow)
- `.renovaterc.json5` (ignorePaths for `tests/integration/k8s-ir/**`)

Related ADRs:

- ADR-0004: Migrate PR Review/Diff CI from flux-local to in-cluster konflate — no conflict; konflate covers render/diff review, this ADR adds an apply-and-run integration layer.
- Pre-existing ADR-0004/0005 duplicate-numbered files: unrelated to this decision; renumbering is out of scope.

## Amendment 4: Bump the k8s-ir pin to upstream tag v0.2.0

Date: 2026-12-21. Status: Accepted. This is the fourth amendment to this ADR and is append-only: the original decision text and the three prior amendments (nixpkgs revision pinning, runner-capability findings, Apache-2.0 license note) are unchanged; where any of them conflicts with this amendment, this amendment supersedes.

### Context

- The license update in Risks and Mitigations recorded that the pin `90e898c5` PREDATES upstream's Apache-2.0 LICENSE (commit d04dd1f) and that bumping the pin to a licensed snapshot is an optional follow-up requiring re-verification. This amendment executes that follow-up.
- Upstream whazor/k8s-ir now publishes GitHub releases v0.1.0-v0.2.0: v0.1.0 and v0.1.1 ship `k8s-ir_<ver>_amd64.deb` plus `SHA256SUMS`; v0.1.2 and v0.2.0 add `k8s-ir_<ver>_amd64.tar.gz`. The original decision's statements that there are no GitHub releases and that the pin is unlicensed are superseded.
- The repo's version-pinning rule prefers tagged releases over floating main SHAs.
- `origin/main` is `d6242a4`, 26 commits ahead of the old pin; the 3 commits after v0.2.0 are CI-verification (8f07049) and blog/article content only — no functional delta relevant to this harness.

### Decision

Bump the submodule pin from `90e898c51af012d6fd87b6791bc58edf959debe0` (2026-12-19) to upstream tag **v0.2.0** = commit `2af02961782799163252ca3af11028be8e63850c` (released 2026-12-20).

Mechanism unchanged: the submodule gitlink plus the three SHA constants — the `K8S_IR_PIN` default in `tests/integration/lib.sh`, `K8S_IR_SHA` in `.taskfiles/integration/Taskfile.dist.yaml`, and the env var in `.github/workflows/integration.yaml` — all bumped via the existing task `integration:pin`.

### License risk closed

The v0.2.0 pin includes the Apache-2.0 LICENSE added in d04dd1f. The "No upstream LICENSE at the pinned snapshot" risk item and the matching Negative consequence ("an unlicensed, no-release dependency") are superseded: the dependency is now Apache-2.0-licensed and release-tagged. The remaining mitigations (pinned SHA + manual `integration:pin`, no automerge, no redistribution) still apply.

### Upstream issue dispositions

All eight issues filed against whazor/k8s-ir by ciel-shieru remain OPEN upstream; the fixes below are commit-inferred, not formally closed.

1. **#1 — Deployment creation HTTP 500 as root with catalog: FIXED.** Upstream 3289833 adds a startup same-user check in `pkg/network/setup.ll` ("K8S_IR_IMAGES is not writable in the runtime namespace. Prepare the catalog and run the server as the same user.") — fail-fast at startup instead of a later 500. Upstream test `tests/network/catalog_root.py` proves root-owned catalog + root server works (Deployment 201 + Ready pod). Consequence for this harness: the sudo fallback in `lib.sh` `server_start` must chown the catalog dir to root (`sudo -n chown -R root`) before launching a root server, because the catalog is prepared by the invoking user. DECISION (lead): KEEP the sudo fallback with the chown adaptation — it remains the only path for environments where the apparmor knob cannot be flipped; the knob-flip + non-root path stays the preferred/proven GHA configuration.
2. **#2 — silent exit 1 with catalog+isolated: FIXED (loud errors).** 3289833 makes `pkg/runtime/catalog.ll` print stderr diagnostics (`Cannot enter K8S_IR_IMAGES` / `Cannot read catalog.json` / `Cannot load catalog.json`) and null-checks event allocation. The catalog still requires a connected network mode (upstream docs) — our finding stands.
3. **#3 — raw HTML errors: FIXED.** 3289833 adds `pkg/apiserver/error.ll`: all API errors are metav1.Status JSON (kind Status, apiVersion v1, status Failure, code, reason, message), wired through `cmd/server/main.ll`.
4. **#4 — prebuilt artifacts + CI docs: FIXED.** Releases v0.1.0-v0.2.0 (v0.1.0/v0.1.1: amd64 deb + SHA256SUMS; v0.1.2/v0.2.0: amd64 deb + tar.gz + SHA256SUMS); `action.yml` + `.github/action/start.js|stop.js` (downloads release package with SHA256SUMS verification, flips `kernel.apparmor_restrict_unprivileged_userns=0` and restores it, runs k8s-ir-prepare, starts server, exports KUBECONFIG/url/kubeconfig/images); `packaging/` (deb/tar.gz build, sign, test); README "Run in GitHub Actions". Upstream `published.yml` consumes `whazor/k8s-ir@v0.2.0` on ubuntu-24.04 end-to-end (install -> readyz -> `kubectl create deployment canary --image=registry.k8s.io/e2e-test-images/busybox:1.37.0-1` -> `kubectl wait --for=condition=Ready pod`).
5. **#5 — Events + exact image refs: PARTIALLY addressed.** 605c914 adds Unhealthy Events on failed readiness probes (upstream `gitops.py` asserts `/api/v1/namespaces/default/events` reason Unhealthy). README documents exact catalog keys including registry+tag. Broader workload-lifecycle events still open.
6. **#6 — standalone lifecycle runner + git GitOps server: NOT addressed.** Upstream `tests/cluster-template/gitops.py` remains an in-repo Bazel test. Our `git-http-server.py` stays.
7. **#7 — CNP inert outside eBPF: NOT addressed.** v0.2.0 docs: eBPF mode only accepts Cilium/K8s NetworkPolicy objects; other modes reject policy writes. v0.2.0 adds real Kubernetes NetworkPolicy support (label selectors, ipBlock, named ports, UDP, port ranges) but eBPF-mode-only. Our cilium.io/v2 filter workaround stays; tests 02-04 keep filtering CNPs.
8. **#8 — oci:prepare contract: PARTIALLY addressed.** `tools/oci/prepare.py` refactored (validates `--image` against index up front, `write_catalog` split out); README documents root/sudo/same-user + parent-path contract; new `packaging/k8s-ir-prepare` wrapper. Our `bazel run //tools/oci:prepare -- <abs-new-dir>` invocation unchanged and still valid.

### Other deltas consumed

- Apache-2.0 LICENSE (d04dd1f).
- v0.2.0: Kubernetes NetworkPolicy + dual-stack TCP/UDP Services; rolling-update surge/unavailable semantics (605c914 keeps ready backends during rollouts and reports failed readiness probes); 2fc59fd renames the Bazel test rule to `k8s_test` (no impact — our harness uses no Bazel test rules).
- Build surface grows: the `@tools` rule in `build/tools.bzl` now also realizes postgresql_17, criu, fuse3, glibc.bin; `MODULE.bazel.lock` adds sqlite-amalgamation/jansson-deb. The `//:server` genrule is unchanged (Nix clang-linked, URL-first stdout, `/readyz` unchanged). kubectl pin still v1.34.1; flux controller digests in MODULE.bazel identical to test 06's hardcoded ones; catalog image set unchanged (busybox 1.37.0-1 same digest); `.bazelversion` still 9.3.2.
- Deployment status conditions still expose Available only, NOT Ready (`workloads.schema.sql`) — our readiness workaround (readyReplicas + Pod Ready condition polling) remains necessary.

### Rejected / deferred alternatives

- **Upstream GitHub Action (`whazor/k8s-ir@v0.2.0`) replacing the Nix+Bazel build and server-start steps.** Rejected/deferred for this amendment: a larger harness refactor than a pin bump, and the current build path is proven green (fork run 50525038349). Recorded as a future simplification option.
- **Optional eBPF-mode k8s NetworkPolicy test exploiting v0.2.0's new Kubernetes NetworkPolicy support.** Out of scope; separate follow-up.

### Verification plan

- Local macOS cannot run the cluster harness (k8s-ir needs Linux userns/mounts/bridge; catalog is amd64-only). Locally runnable: test 01 render-only, `kustomize build`, shell static checks, `task k8s:conformance`.
- Runtime verification via GHA fork-dispatch on ciel-shieru/Biohazard (`workflow_dispatch` of `integration.yaml` on the feature branch), expecting tests 01-04 to pass and 05/06 to skip (capability-guarded).

### What remains valid

Everything else in ADR-0007 stands unchanged: the cluster profile, harness layout, Taskfile namespace, workflow design, runtime posture, and the pinning mechanism. This amendment changes only the pinned commit and supersedes the no-releases and unlicensed-pin statements.
