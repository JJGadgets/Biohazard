# images/

Top-level tree for container image build definitions that have no
in-repo consumer directory: shared base images (example:
`caddy-distroless-base`) and orphan images.

Images that belong to an app live next to its manifests under
`kube/deploy/**/image/` instead.

Full rules, the `image.yaml` schema reference, version pin conventions,
the build flow, and security requirements: [docs/images.md](../docs/images.md).
