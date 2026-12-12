---
paths:
  - "kube/**"
  - ".github/workflows/**"
  - ".mise.toml"
  - ".renovate/**"
  - ".renovaterc.json5"
---

# Dependency upgrades

For each changed dependency, compare the exact old and new releases with upstream notes or source. For digest-only updates, identify what the new artifact contains. Check repository holds and earlier reverts before recommending a previously rejected version.

Trace changed defaults, removed flags, CRDs and client requirements to their uses in this repository. Check upgrade ordering and the rollback path, especially for shared infrastructure and database migrations. Explain the affected consumer or report which comparison was unavailable. A patch version or Renovate automerge setting alone gives no compatibility guarantee.
