# ADR-0013: Target Talos 1.15 with Native Docs, %d Link Aliases, and a Per-Node Config Layout

## Status

Accepted

## Date

2026-12-25

## Revision

- 2026-12-25 — reviewer correction: legacy `.cluster.etcd` is deprecated in 1.15, not removed (still supported alone; it errors only when combined with the new kinds); citation fixed to `pkg/machinery/config/types/etcd/ca.go:171-174` (`v1alpha1ConflictValidate`); file-count claims corrected to 6 -> 8 (net +2); ange's cpu-scaler nodeLabels example restored; dorothy's no-op `primaryReselect` removed (1.15 warns when set without a primary).
- 2026-12-25 — implementation landed: template CP-conditional dissolution, three per-node CP files, dorothy rework, schematic multipath removal, `.mise.toml` 1.15.0 pin, Taskfile NODE_PATCH mechanism; all four nodes strict-validated offline with talosctl 1.15.0.
- 2026-12-25 — initial draft: records the round-2 owner-directed Talos 1.15 decisions before implementation. Implementation is pending; this record amends/supersedes the specific parts of ADR-0011 listed under "Relationship to ADR-0011" below. The planning investigation that produced the cited evidence ran against the Talos v1.15.0 source tree (local checkout, tag v1.15.0), the generated v1.15.0 config schema, the v1.15 website docs, and empirical patch-merge tests with talosctl 1.15.0.

## Deciders

Repo owner (JJGadgets / jj) directed this work via an agent-led goal; the agent documented the decision for traceability. Verbatim objective:

> "make the following changes: 1. update the talos config to be 1.15 ready and optimized. 2. where possible, change anything that's now supported as native talos config docs to said native talos config docs from whatever it was previously. 3. LinkAliasConfig use the %d alias syntax. 4. remove multipath. 5. move node-specific stuff into ./kube/clusters/biohazard/talos/<machine type>/<node name>.yaml.j2. keep these files as minimal as possible. once done, push to ciel and PR to orign."

## Context

ADR-0011 migrated the biohazard Talos config from talhelper to a minijinja multi-document pipeline targeting Talos 1.14.9; that migration has landed in the tree, but no node has yet run the new config — the cluster still runs Talos 1.13.14 with Kubernetes v1.35.4. Talos v1.15.0 is now the latest stable release (v1.14.9 remains the latest 1.14.x; v1.16.0-alpha.0 is out of scope). 1.15 adds exactly the kinds and fields this round converts to: `EtcdMemberConfig`/`EtcdCAConfig`, `CPUScalingConfig`, `BondConfig.primary`, and the `%d` alias syntax in `LinkAliasConfig`.

Facts verified for this decision (evidence pointers in Links):

1. **Talos 1.15.0 is latest stable.** Its default Kubernetes is 1.38.0 with a 6-version support window (1.33-1.38), so the repo's explicit v1.35.4 component-image pins (ADR-0011 decision 4) remain valid and are KEPT — no Kubernetes upgrade was requested or is smuggled in.
2. **Legacy `cluster.etcd` is deprecated in 1.15** (CHANGELOG v1.15.0: deprecated but still supported; it cannot be combined with the new kinds). The replacement kinds are new in 1.15: `EtcdMemberConfig` is a ControlplaneOnlyDocument and `EtcdCAConfig` is required alongside it (`pkg/machinery/config/container/validate.go:629-630`); the new kinds conflict with legacy `.cluster.etcd` (`pkg/machinery/config/types/etcd/ca.go:171-174`, `v1alpha1ConflictValidate`). This discharges ADR-0011 decision 2's etcd revisit trigger ("Revisit when Talos 1.15 lands").
3. **`CPUScalingConfig` is the native equivalent of the cpufreq sysfs tuning.** Its selector binds a cpufreq POLICY by property (`core_type`/`capacity`/`frequency`/`driver`) via the CEL env locator (`celenv.CPUScalingLocator`) — there is no per-index selection. "If several documents match the same policy, the one whose name sorts first wins" (v1.15 docs). dorothy's i5-8500T is 6C6T, so its current `cpu6`-`cpu15` sysfs lines are no-ops.
4. **`BondConfig.primary` exists in 1.15** (added vs 1.14: `pkg/machinery/config/types/network/bond.go:251` `BondPrimary`, `:405-415` `validatePrimary`; website v1.15 `bondconfig.md:149`). The live 1.15 warning "primaryReselect has no effect unless primary is specified" confirms the model: a failback preference needs `primary`. This reverses ADR-0011's bond-primary drop, which was forced by 1.14's missing field.
5. **`LinkAliasConfig` `%d` syntax (1.15 docs, `network/linkaliasconfig.md`).** A name may contain a single `%d`; each matched link gets a sequential alias in hardware-address order; with `%d` the selector may match multiple links, whereas fixed names require exactly one match. `%d` is therefore meaningful exactly where a selector matches several links (dorothy's four MAC-glob aliases); where each selector matches one link (the control planes), `%d` would only add MAC-order nondeterminism.
6. **Patch merge semantics are empirically verified with talosctl 1.15.0:** same-kind + same-name documents across the base config and patches merge field-wise (base `BridgeConfig br0 {links, stp, mtu, routes}` + patch `{addresses}` -> merged doc has all fields; a same-name `CPUScalingConfig` override field-wise-merges over the global doc). This is the mechanism the per-node layout relies on.
7. **`KubeletConfig` doc still cannot replace legacy `machine.kubelet` in 1.15:** it still has no `extraMounts` and still conflicts with `.machine.kubelet` (`pkg/machinery/config/types/k8s/kubelet.go:163-168`).
8. **`WorkloadResourceConfig` is rejected by design** while kubelet `system-reserved`/`kube-reserved` are set (v1.15 docs `workloadresourceconfig.md:18-20`) — the repo sets both, so the doc is not applicable.
9. **Schematic ids are content-addressed and version-independent.** Changing the controlplane schematic's content (multipath removal) produces a NEW factory schematic id; the same new id works for both `:v1.14.9` and `:v1.15.0` installer images. Already-installed nodes keep their old installed schematic/extensions until an upgrade applies the new installer image.
10. **Rollout constraint.** 1.13.14 nodes cannot parse 1.15-only kinds, and the live 1.13 config lacks `UnattendedInstallConfig` until the new config is applied (which requires 1.15). The only valid path is therefore per node: 1.13.14 -> 1.14.9 -> 1.15.0, with an explicit `IMAGE=factory.talos.dev/metal-installer-secureboot/<id>:<ver>` pin at each step.

The owner then issued the mandate quoted in Deciders. Its five numbered items map to decisions 1-6 below (item 5 also carries the push/PR instruction, recorded under Follow-Ups). The planning investigation verified each item's feasibility against the v1.15.0 sources and surfaced the honest deltas recorded under Consequences.

## Decision Drivers

- Owner mandate (verbatim above): 1.15-ready and optimized; convert to native docs "where possible"; `%d` alias syntax; remove multipath; per-node files under `kube/clusters/biohazard/talos/<machine type>/<node>.yaml.j2`, kept as minimal as possible; push and PR when done.
- Minimal-override philosophy inherited from ADR-0011: only fields deviating from Talos defaults; drift detectable with `talosctl apply-config --dry-run`.
- Behavior preservation: the effective CPU tuning must not change; the control-plane bond must keep its deliberate Intel-first active slave; the Ceph RBD CSI noise fix (nbd) must survive.
- Determinism where intent matters: `%d` must not silently substitute for an explicit preference the config is meant to express (CP bond primary).
- Auditability: every conversion, retention, and drop cites upstream evidence (v1.15.0 tree, schema, website docs, or empirical talosctl tests).
- Rollout safety: offline strict validation first; cluster-mutating steps user-invoked only; two-step upgrade because 1.13 cannot parse 1.15 kinds.

## Scope

In scope: the Talos target version and toolchain pin (decision 1); the etcd native-doc conversion (decision 2); the cpufreq-to-`CPUScalingConfig` conversion (decision 3); the `LinkAliasConfig`/`BondConfig.primary` decisions (decision 4); the multipath removal (decision 5); the per-node file layout and role-patch dissolution (decision 6); the re-verified legacy retentions (decision 7); the two-step rollout sequence (decision 8).

Out of scope: Kubernetes version changes (v1.35.4 pin kept); the secrets contract and PKI (unchanged from ADR-0011 decision 6); the gvisor `machine.files` strict-validate exception (unchanged from ADR-0011 decision 5); execution of the rollout (user-invoked); schematic/system-extension contents beyond the multipath removal.

The sub-decisions below were taken as one package under a single owner mandate: they share one context (the Talos 1.15 round-2 upgrade), one driver set, and one consequence set. If a future change varies any axis independently, it gets a follow-up ADR referencing this record, not an edit here.

## Considered Options

Target version:

1. Status quo — stay on Talos 1.14.9. Rejected: the mandate explicitly targets 1.15; 1.15.0 is latest stable and unlocks every native conversion below.
2. Target v1.16.0-alpha.0. Rejected: alpha, out of scope for a production cluster.
3. **Target Talos v1.15.0** (mise pin 1.14.9 -> 1.15.0; installer URLs `:v1.15.0`). **(Chosen.)**

etcd:

4. Keep legacy `cluster.etcd`. Rejected: the mandate requires native docs; `.cluster.etcd` is deprecated in 1.15 (hidden from the generated schema, bridged to the new interfaces for compatibility) and errors when combined with the new kinds; the ADR-0011 revisit trigger has fired.
5. **`EtcdMemberConfig` (controlplane) + `EtcdCAConfig`.** **(Chosen.)**

CPU tuning:

6. Keep the sysfs `cpufreq` lines. Rejected: mandate item 2 — `CPUScalingConfig` is now the native equivalent.
7. Per-core-index `CPUScalingConfig` documents on dorothy to preserve the P-core/E-core split. Rejected as inexpressible: the selector binds a cpufreq policy by property, not by index (`celenv.CPUScalingLocator`); moot anyway because dorothy's cpu6-15 lines are no-ops on a 6C6T i5-8500T.
8. **Global `CPUScalingConfig` (`all-cores`, `balance_power`) + dorothy same-name override (`balance_performance`); drop the cpu6-15 no-op lines; keep RAPL power-cap sysfs entries as `SysfsConfig`.** **(Chosen.)**

Bond aliases and primary:

9. `%d` aliases on ALL nodes, including the control planes. Rejected for CP: each CP selector matches exactly one link, so `%d` adds nothing but MAC-order nondeterminism to the active slave, and would lose the deliberate Intel-first preference — which 1.15's `primary` now enforces explicitly. Flagged as a user-overridable decision.
10. **`%d` on dorothy (the genuine multi-match case); fixed aliases (`bond0-intel`, `bond0-mellanox`) + restored `primary: bond0-intel` on the control planes.** **(Chosen.)**

multipath:

11. **Remove `siderolabs/multipath-tools` from the controlplane schematic and the `dm_multipath` + `dm_round-robin` `KernelModuleConfig` docs; KEEP `nbd`.** **(Chosen.)**
12. Keep multipath "to be safe". Rejected: explicit mandate item 4; the cluster has no multipath devices (Ceph RBD uses nbd, not dm-multipath).
13. Remove `nbd` together with multipath. Rejected: `nbd` is not a multipath module — it silences the Ceph RBD CSI kernel noise and must stay.

Per-node layout:

14. Per-node files carrying each node's FULL config (full br0 stack per CP node). Rejected: violates "keep these files as minimal as possible" — the three CP nodes are homogeneous and would carry near-duplicate network stacks.
15. **Per-node minimal files (`HostnameConfig` + `BridgeConfig` addresses + the node's commented tuning example) with the shared CP skeleton dissolved into CP-conditional blocks in `machineconfig.yaml.j2`.** **(Chosen.)** Enabled by the empirically verified field-wise patch merge.
16. Keep `controlplane/controlplane.yaml.j2` as a role patch and add per-node files on top of it. Rejected: two layers for the same CP content; the mandate puts node-specific content in the per-node files, and the CP role content is cluster-level skeleton, not node-specific — dissolution into the base template's CP conditionals is the smaller structure. File count goes 6 -> 8 under `talos/`, net +2: the role patch is deleted (-1) and three CP node files are added (+3) — the price of the mandated layout.

WorkloadResourceConfig:

17. Adopt `WorkloadResourceConfig` (native doc for kubelet resource reservations). Rejected by design: the doc is rejected while kubelet `system-reserved`/`kube-reserved` are set (`workloadresourceconfig.md:18-20`), and the repo sets both.
18. **Skip it; keep the legacy kubelet reservation settings.** **(Chosen.)**

## Decision

We will upgrade the biohazard Talos config to Talos 1.15.0 with the following decisions:

1. **Target Talos v1.15.0** (latest stable). `.mise.toml` `aqua:siderolabs/talos` 1.14.9 -> 1.15.0; factory installer image URLs `:v1.14.9` -> `:v1.15.0`. The default Kubernetes 1.38.0 and its 6-version window (1.33-1.38) keep the repo's explicit v1.35.4 component-image pins (ADR-0011 decision 4) valid; the pins are KEPT — no Kubernetes upgrade is requested or smuggled in.

2. **Convert etcd to native 1.15 docs.** Remove legacy `cluster.etcd` (deprecated in 1.15; superseded by the native docs). Add controlplane-only `EtcdMemberConfig` carrying `advertisedSubnets` and `extraArgs` (`quota-backend-bytes: 4294967296`, `listen-metrics-urls: http://0.0.0.0:2381`, `heartbeat-interval: 500`, `election-timeout: 5000` — the current values, unchanged), plus the required `EtcdCAConfig` whose `issuingCA` is built from the existing 1Password `certs_etcd_crt`/`certs_etcd_key` values; the pipeline's `DECODE_PEM` step already decodes `issuingCA` for other cert docs, so no new secret-handling path is introduced. This discharges ADR-0011 decision 2's etcd revisit trigger.

3. **Convert cpu tuning to `CPUScalingConfig`.** The global sysfs `cpufreq` line (all nodes, `balance_power`) becomes a global `CPUScalingConfig` named `all-cores` (selector `"true"`, `energyPerformancePreference: balance_power`; no governor override — minimal override). dorothy's per-cpu sysfs lines become a same-named `CPUScalingConfig` (`all-cores`, `balance_performance`) in dorothy's per-node file, which field-wise-merges over the global doc on dorothy (merge semantics empirically verified; the name-sort tie-break is moot since one doc matches each node's policies). dorothy's `cpu6`-`cpu15` entries were NO-OPS (i5-8500T is 6C6T) — dropping them preserves effective behavior. The RAPL power-cap sysfs entries STAY `SysfsConfig` (no native equivalent exists).

4. **`LinkAliasConfig`: `%d` where it is meaningful; fixed aliases plus restored `primary` on the control planes.** dorothy's four fixed MAC-glob aliases become two `%d` docs: `bond0-igc-%d` (selector `link.driver == "igc"`) and `bond0-i40e-%d` (selector `link.driver == "i40e"`), with `BondConfig.links` referencing `bond0-igc-0/1` and `bond0-i40e-0/1`. The control planes KEEP fixed aliases (`bond0-intel`, `bond0-mellanox` — each selector matches exactly one link) and restore `BondConfig.primary: bond0-intel`, reversing ADR-0011's bond-primary drop now that 1.15 has the field: this recovers the original talhelper `primary: eno1` Intel-first preference deterministically, instead of relying on slave ordering. Honest delta: with `%d` on dorothy, the physical NIC behind `bond0-igc-0` is MAC-order-determined (may differ from today's 9d-first); both are identical i226 NICs in active-backup. Flagged as a user-overridable decision (see Open verification items).

5. **Remove multipath.** Drop `siderolabs/multipath-tools` from `controlplane/schematic.yaml`; remove the `dm_multipath` and `dm_round-robin` `KernelModuleConfig` docs; KEEP `nbd` (Ceph RBD CSI noise fix — not a multipath module). Consequence: the controlplane schematic content changes, so factory assigns a NEW schematic id; schematic ids are version-independent, so the same new id works for both the `:v1.14.9` and `:v1.15.0` installer URLs used in the rollout. Already-installed nodes keep their old installed schematic/extensions until an upgrade applies the new installer image.

6. **Move node-specific content into per-node files; dissolve the role patch.** New `kube/clusters/biohazard/talos/controlplane/{ange,charlotte,chise}.yaml.j2` — kept minimal per the mandate: `HostnameConfig` + a `BridgeConfig br0` carrying ONLY the node's `addresses` + that node's commented tuning example. `worker/dorothy.yaml.j2` is modified to carry her full own network stack (the `%d` aliases, the `CPUScalingConfig` override, the RAPL `SysfsConfig`, hostname) — workers get no CP skeleton. `controlplane/controlplane.yaml.j2` is DELETED and dissolved into CP-conditional blocks in `machineconfig.yaml.j2` (the two fixed aliases, `BondConfig` with `primary`, the `BridgeConfig br0` skeleton — `links`/`stp`/`mtu`/`routes` WITHOUT addresses — `DHCPv4Config`, `Layer2VIPConfig`). This layout is enabled by the empirically verified talosctl 1.15.0 field-wise merge of same-kind + same-name docs across base and patches. File count under `talos/`: 8 (template + 4 node files + 3 schematics) vs 6 before (template + role patch + dorothy node file + 3 schematics); net +2 (role patch -1, three CP node files +3) is the price of the owner-mandated per-node layout.

7. **Re-verify the legacy retentions for 1.15 — these are the "where possible" items that are NOT possible.** `machine.kubelet` stays legacy: the `KubeletConfig` doc still has no `extraMounts` and still conflicts with `.machine.kubelet` (`k8s/kubelet.go:163-168`). `machine.systemDiskEncryption` stays legacy: no native equivalent; it is LUKS2 TPM on already-provisioned disks, while `block.VolumeConfig` encryption is a reinstall-time operation. `WorkloadResourceConfig` is SKIPPED: rejected by design while kubelet `system-reserved`/`kube-reserved` are set (`workloadresourceconfig.md:18-20`). Unchanged from ADR-0011: `machine.certSANs`/token/ca base-doc fields, `UnattendedInstallConfig` shape, the feature gates (MutatingAdmissionPolicy, ResourceHealthStatus, CrossNamespaceVolumeDataSource), the apiserver `runtime-config` MAP arg, and secretbox at-rest encryption (ADR-0011 decision 9).

8. **Two-step rollout (user-invoked only).** A 1.13.14 node cannot parse 1.15-only kinds, and the live 1.13 config lacks `UnattendedInstallConfig` until the new config is applied (which requires 1.15), so each node upgrades 1.13.14 -> 1.14.9 (explicit `IMAGE=factory.talos.dev/metal-installer-secureboot/<id>:v1.14.9`) -> 1.15.0 (still explicit `IMAGE`), then receives the new per-node config, then is verified with `talosctl apply-config --dry-run`. Offline validation first: talosctl 1.15.0 `validate --strict` for all four nodes (base + per-node patch merged; the gvisor `.machine.files` non-strict exception per ADR-0011 decision 5). The current template already passes 1.15.0 strict validation (planner-verified); the merge-semantics evidence comes from the /tmp talosctl 1.15.0 patch-merge tests.

## Relationship to ADR-0011

This record AMENDS/SUPERSEDES the following specific parts of ADR-0011, which remains untouched as the historical round-1 record (its Appendix A remains the round-1 element mapping):

- 1.14.9 target -> 1.15.0 (ADR-0011 decision 1 file layout survives except as amended below; decision 7's talos pin supersedes: 1.14.9 -> 1.15.0).
- etcd: ADR-0011 decision 2's retention of legacy `cluster.etcd` with a 1.15 revisit trigger -> superseded by decision 2 here (trigger discharged).
- Bond primary: ADR-0011's drop of `primary` (no 1.14 field) -> reversed by decision 4 here (field exists in 1.15; `primary: bond0-intel` restored).
- Role patch: ADR-0011 decision 1's `controlplane/controlplane.yaml.j2` role patch -> dissolved into the base template's CP conditionals by decision 6 here.
- multipath: kept in ADR-0011 (carried over unchanged) -> removed by decision 5 here.
- CPU tuning: ADR-0011 migrated it to sysfs `SysfsConfig` (the only 1.14 option) -> converted to `CPUScalingConfig` by decision 3 here.

Still valid from ADR-0011: the minijinja multi-document pipeline and rendering mechanics (decision 1, as amended by decision 6's file layout); the secrets contract (decision 6); the gvisor `machine.files` exception (decision 5); the Kubernetes v1.35.4 pin policy (decision 4, reaffirmed — 1.15's window keeps it valid); secretbox encryption (decision 9); the minimal-override philosophy; and the rollout discipline (user-invoked, drain/upgrade/uncordon/Ceph-health-wait, dry-run verification).

## Rationale

- The mandate is the decision's origin; the v1.15.0 investigation confirmed every item is feasible and quantified each delta. 1.15.0 is latest stable, so the status quo is the only option that requires no work — and it is rejected by an explicit owner directive.
- The etcd conversion follows the supported path: `.cluster.etcd` is deprecated in 1.15 and errors when combined with the new kinds, so the native docs are the supported 1.15+ path. The native docs carry the exact current values, so the conversion is behavior-preserving, and it discharges the revisit trigger ADR-0011 deliberately left open.
- The `CPUScalingConfig` conversion is the native equivalent the mandate asks for; the same-name override pattern exploits empirically verified field-wise merge rather than assuming it, and the no-op drop is justified by hardware (6C6T): effective behavior is identical while the config gets smaller. RAPL stays sysfs because no native doc exists — the "where possible" qualifier cuts both ways.
- The `%d` split honors both halves of the mandate: `%d` is used exactly where its multi-match semantics are meaningful (dorothy), and the control planes keep deterministic fixed aliases because `%d` there would convert a deliberate Intel-first preference into MAC-order luck — the one place in the config where nondeterminism is a regression, not a simplification. The restored `primary: bond0-intel` makes the preference explicit and enforceable (1.15 validates it; the live warning about `primaryReselect` without `primary` confirms the model).
- multipath removal is a straight mandate item with a real (if small) benefit: one fewer system extension and two fewer kernel modules on the attack surface. `nbd` is kept because it is not multipath — removing it would break the Ceph RBD CSI noise fix, violating behavior preservation.
- The per-node layout is the mandate's explicit file shape; minimality is preserved by keeping shared CP skeleton in the base template's conditionals (dissolution enabled by verified merge semantics) and by putting only hostname + addresses + commented examples in the CP node files. The cost (net +2 files) is owned and stated rather than hidden; the alternative (full per-node stacks) was rejected as duplicating the homogeneous CP network definition three times.
- Skipping `WorkloadResourceConfig` is not a choice against native docs — the doc is rejected by upstream design while reserved settings exist, which is exactly the "where possible" filter the mandate applies.
- The two-step rollout is forced by the parse boundary (1.13 nodes cannot parse 1.15 kinds) and the missing `UnattendedInstallConfig` on the live 1.13 config; explicit `IMAGE` pins at each step keep the installer path deterministic through the schematic-id change.

## Consequences

Positive:

- The cluster targets the latest stable Talos with a maintained toolchain; the legacy-surface retentions shrink: etcd moves from legacy `cluster.etcd` to native docs, cpu tuning moves from raw sysfs to `CPUScalingConfig`, and the bond gains a first-class `primary`.
- Deterministic Intel-first active slave on the control planes (`primary: bond0-intel`), where ADR-0011 could only approximate it with slave ordering.
- dorothy's config simplifies: four fixed MAC-glob aliases become two `%d` docs, and eight no-op cpu lines disappear.
- Smaller schematic and kernel surface: one fewer system extension, two fewer kernel modules.
- Node-specific content lives in the node's own file, matching the owner's preferred layout; the CP skeleton is defined once in the base template.
- Every load-bearing claim is evidence-backed (v1.15.0 source lines, schema, website docs, empirical talosctl merge tests), so future reviewers can verify or challenge each item.

Negative / accepted:

- dorothy's active slave behind `bond0-igc-0` becomes MAC-order-determined under `%d` (may differ from today's 9d-first). Both candidates are identical i226 NICs in active-backup, so effective behavior is equivalent — but the identity is no longer pinned. This is the honest cost of applying `%d` where it is meaningful; the CP-alias decision is flagged user-overridable.
- The controlplane schematic content change produces a NEW factory schematic id, so installer URLs change; already-installed nodes keep their old installed schematic/extensions until an upgrade applies the new installer image. The id is version-independent, so the same id serves both the `:v1.14.9` and `:v1.15.0` steps.
- File count under `talos/` goes 6 -> 8, net +2 (template + 4 node files + 3 schematics vs template + role patch + dorothy node file + 3 schematics): the role patch is deleted (-1) and three CP node files are added (+3).
- Rollout needs two upgrade steps per node (1.13.14 -> 1.14.9 -> 1.15.0) instead of one, because 1.13 cannot parse 1.15 kinds and the live config lacks `UnattendedInstallConfig` until the new config lands.
- Three legacy retentions remain (`machine.kubelet`, `machine.systemDiskEncryption`, and the gvisor `machine.files` exception), each with its revisit trigger unchanged from ADR-0011; `WorkloadResourceConfig` stays skipped until reserved settings are reconsidered.

Neutral:

- `nbd` kept; Kubernetes v1.35.4 pins kept (1.15's 6-version window 1.33-1.38 covers them); secretbox encryption (ADR-0011 decision 9), the secrets contract, and the gvisor exception all unchanged.
- dorothy has no bond primary by design (the old talconfig had it commented out); her `primaryReselect` was dropped because it is a no-op without a primary and 1.15 warns when set without one — the warning-free CP bond keeps `primary: bond0-intel` + `primaryReselect: better`.
- ADR-0011 stays untouched as the round-1 historical record; its Appendix A remains the round-1 mapping. This record is the round-2 delta.
- The commented per-node examples stay as comments in the per-node files: ange's powercap/intel_pstate tuning example and its cpu-scaler nodeLabels example, chise's intel_pstate example, and dorothy's cpu-scaler nodeLabels + nvidia kernel-module examples.

## Open verification items (implementation-time checks — they do not change this decision)

No critical open items: the patch-merge semantics this layout depends on were verified empirically with talosctl 1.15.0, and the current template already passes 1.15.0 strict validation. Remaining items:

- User-overridable decision: the control-plane fixed aliases (`bond0-intel`/`bond0-mellanox` + `primary`) instead of `%d`. Flagged for owner review; the default stands unless the owner overrides it.
- Pre-rollout checks inherited from ADR-0011: confirm the 1Password `secrets_secretboxencryptionsecret` value is a valid base64 32-byte secretbox key before the first controlplane apply; run `mise install` on the user machine to pick up talosctl 1.15.0.

## Links

Upstream references (verified 2026-12-25 against a local checkout of the Talos v1.15.0 source tree, tag v1.15.0, the generated v1.15.0 config schema, the v1.15 website docs, and empirical patch-merge tests with talosctl 1.15.0):

- Talos v1.15.0: https://github.com/siderolabs/talos/tree/v1.15.0
  - Legacy etcd conflict / CA validation: `pkg/machinery/config/types/etcd/ca.go:171-174` (`v1alpha1ConflictValidate`); deprecation marker: `pkg/machinery/config/types/v1alpha1/v1alpha1_types.go:339-340` (`docgen:nodoc` + `Deprecated`); compat bridge: `pkg/machinery/config/types/v1alpha1/v1alpha1_etcd_bridge.go`
  - `EtcdCAConfig` required alongside `EtcdMemberConfig`: `pkg/machinery/config/container/validate.go:629-630`
  - `BondConfig.primary`: `pkg/machinery/config/types/network/bond.go:251` (`BondPrimary`), `:405-415` (`validatePrimary`); website v1.15 `bondconfig.md:149`; live warning "primaryReselect has no effect unless primary is specified"
  - `LinkAliasConfig` `%d` semantics: website v1.15 `network/linkaliasconfig.md` (single `%d`; sequential aliases in hardware-address order; fixed names require exactly one match)
  - `CPUScalingConfig` selector binds policies by property, no index selection: `celenv.CPUScalingLocator`; name-sort tie-break: "if several documents match the same policy, the one whose name sorts first wins" (v1.15 docs)
  - `KubeletConfig` still lacks `extraMounts` and conflicts with `.machine.kubelet`: `pkg/machinery/config/types/k8s/kubelet.go:163-168`
  - `WorkloadResourceConfig` rejected while reserved settings are set: website v1.15 `workloadresourceconfig.md:18-20`
- Factory schematic ids (content-addressed, version-independent): https://factory.talos.dev

Repository references:

- Config tree: `kube/clusters/biohazard/talos/machineconfig.yaml.j2`, `controlplane/controlplane.yaml.j2` (deleted by decision 6), `controlplane/schematic.yaml` (multipath removal), `worker/dorothy.yaml.j2` (modified), `worker/dorothy-schematic.yaml`, `iso-schematic.yaml`
- Toolchain: `.mise.toml` (`aqua:siderolabs/talos` 1.14.9 -> 1.15.0)
- Rollout tasks: `.taskfiles/talos/Taskfile.dist.yaml`

Related ADRs:

- [ADR-0011: Migrate the biohazard Talos Config from talhelper to a minijinja Multi-Document Pipeline for Talos 1.14](0011-migrate-talos-config-from-talhelper-to-minijinja-multidoc.md) (Accepted) — amended/superseded in the specific parts listed under "Relationship to ADR-0011"; untouched as the round-1 historical record.
- gvisor ADR-0001 (`kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md`) — unaffected; the `machine.files` exception carries over unchanged.
- Numbering: 0013 is the next free number (verified by listing docs/adr/ on 2026-12-25; the tree tops out at 0012 and carries historical duplicates at 0004/0005/0007/0008/0009).

## Follow-Ups

- Implementation tracking lives outside this ADR (the round-2 change itself: template CP-conditional dissolution, three new CP node files, dorothy rework, schematic edits, `.mise.toml` pin bump, strict-validation run).
- Push + PR (explicit owner instruction in the mandate): push branch `dsh-b1bddabe-9109` to the `ciel-shieru` fork with `-u`, then open a PR to `JJGadgets/Biohazard` main; the PR contains round-1's commits plus round-2's.
- Per-node rollout is user-invoked (two-step 1.13.14 -> 1.14.9 -> 1.15.0 with explicit `IMAGE` pins; drain/upgrade/uncordon/Ceph-health-wait discipline; `apply-config --dry-run` verification).
- Revisit triggers carried forward from ADR-0011 and still open: node reinstall (LUKS encryption migration via `block.VolumeConfig`); Kubernetes version upgrade (separate deliberate decision); gvisor DaemonSet file creation (opt-in alternative); `WorkloadResourceConfig` adoption (only if reserved settings change).
