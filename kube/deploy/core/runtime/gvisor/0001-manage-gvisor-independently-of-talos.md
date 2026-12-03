# ADR-0001: Manage gVisor independently of Talos images

## Status

Proposed

## Date

2026-11-29

## Context

Biohazard currently obtains gVisor through Talos system extensions. Workloads depend on the existing `gvisor` and `gvisor-non-vm` RuntimeClasses and their respective `runsc-kvm` and `runsc` handlers. Updating gVisor with the Talos image couples runtime releases to node image upgrades. The cluster needs independent, reproducible runtime updates without interrupting existing sandboxes or weakening the surrounding default-deny security posture.

The current baseline is Talos 1.13 and containerd 2.2. Host runtime installation is security-sensitive: downloaded executables run with node privileges, and a running shim may execute `runsc` again by path. This decision assumes an executable persistent host path on the target Talos version; Talos 1.14 requires revalidation before migration.

## Decision drivers

- Decouple gVisor updates from Talos image releases while retaining existing workload interfaces.
- Verify and pin executable artifacts, minimize host access and network access, and retain GitOps ownership.
- Make rollout and rollback safe for already running sandboxes.

## Decision

Use a Flux-managed node installer to stage a complete, pinned upstream gVisor release in versioned host directories. A downloader with scoped HTTPS access and no host mount fetches the release; a separate host writer verifies its pinned cryptographic hash before installation. Pin the installer images by digest. Configure separate `runsc-flux` and `runsc-flux-kvm` handlers through the Talos configuration import, retaining both extension handlers and their existing RuntimeClasses. New Flux RuntimeClasses require a per-node readiness label and opt workloads in individually.

Initialize a stable `current` link only when absent. Staging a new version does not activate it: pause affected controllers, remove the readiness label, and activate or roll back explicitly per node after stopping every sandbox using `current`. Restore the label for directed smoke tests before resuming controllers; remove it again on failure. Extension-backed sandboxes can remain running. Keep both extensions in the Talos image schematics for reversible parallel adoption. On Talos 1.13.12, stage the installer first, then apply the machine configuration with a config-only reboot of one selected node on its current image before labeling and testing it.

Use upstream release `20261123.2` initially. It includes the cherry-pick of the fix for the pod startup regression reported in `20261123.1`. Renovate updates the release version and both architecture-specific archive digests atomically. See the [regression report](https://github.com/gvisor/gvisor/issues/18019) and [fix cherry-pick](https://github.com/gvisor/gvisor/pull/18055).

## Alternatives considered

- **Keep the Talos extensions.** This retains the integrated image and upgrade process, but continues coupling gVisor updates to Talos images and node upgrades.
- **Build and publish a custom OCI image containing upstream binaries.** This could avoid live downloads by nodes, but introduces a separate image build, registry, provenance, and maintenance path. The selected verified upstream download avoids that dependency. Cilium egress policy applies to the whole pod; the downloader has no host mount, and the separate host writer verifies the archive again.
- **Automatically replace the active runtime on every update.** This simplifies operations but can break running sandboxes when their existing shims execute a different `runsc` version. Explicit activation after stopping sandboxes using `current` accepts operational work to preserve compatibility.

## Consequences

- gVisor can be staged independently of Talos upgrades, and workloads retain their existing RuntimeClass names and handlers.
- The installer is a high-trust node component. A hash pin limits artifact substitution, but the pin itself must be obtained and reviewed through a trusted process. Host writes and download egress must remain narrowly scoped.
- Runtime activation and rollback require deliberate node-by-node validation and stopping sandboxes using `current`; extension-managed sandboxes are unaffected by activation. Staging alone does not update running or newly created sandboxes on an already initialized node.
- Future Talos versions may change persistent-path execution or containerd configuration behavior. Validate those assumptions before upgrading rather than relaxing host mount protections globally.
