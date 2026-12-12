---
name: review-upgrade
description: Check dependency changes in Biohazard PRs, including Renovate groups, chart upgrades and digest-only changes. Use alongside the general PR review.
---

# Review a dependency upgrade

1. Enumerate changed artifacts from the full diff. For a group, match each image, chart or tool to its old and new version and digest. Check whether a moving tag hides a version change.
2. Identify the upstream repository from the artifact or chart. Inspect the exact release range, including breaking changes, known regressions and required client versions. Search the affected path's history for reverts or holds and check whether the reason still applies.
3. Find consumers of each affected API, default or flag. Compare rendered defaults with local overrides. For an operator, check the CRDs actually installed by this repository and the order in which they change. For a chart, check the resulting image versions and Jobs.
4. Check the rollout and recovery path for the affected workloads. Trace any data migration to a usable recovery point. If a previously installed operator could still own resources, request evidence about finalizers before attributing a stalled rollout to the release.
5. Summarise the changes that affect this deployment. Cite the relevant upstream evidence and repository usage. List any versions you could not check and say whether the gap affects the recommendation. Keep unrelated upstream features out of the findings.
