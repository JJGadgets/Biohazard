# Taskfiles (go-task)

`task` (go-task) is the primary command interface. Root file is `Taskfile.dist.yaml`; per-domain includes live in `.taskfiles/`. Run `task` with no args to list all tasks.

Task namespace aliases: `bs` (bootstrap), `f` (flux), `k` (k8s), `t` (talos), `vs` (volsync), `r` (rook), `nas` (truenas), `pl` (pulumi).

## Common Tasks

```bash
task                                            # list all tasks
task talos:run C=biohazard                      # regenerate Talos config (requires `op` signed in)
task bootstrap:bootstrap C=biohazard            # full cluster bootstrap (Flux + 1Password + config)
task k8s:newapp APP=<name> IMAGENAME=<img> IMAGETAG=<tag>  # scaffold new app from template
task k8s:conformance                       # verify app structure conformance (kube/templates/test canonical rule)
task k8s:scale-to-0 APP=<app>                   # scale down (suspends Flux, saves replica count)
task k8s:scale-back-up APP=<app>                # restore (resumes Flux, restores replicas)
task rook:toolbox                               # Rook-Ceph toolbox shell
task pg:cnpg-rw APP=<app> -- <cmd>              # run a command against the CNPG primary instance
task flux:cantWait KS=<name> NS=flux-system      # force a stuck Kustomization to skip deps/wait
task vs:unlock NS=<namespace> REPO=<name>       # unlock a VolSync Restic repo via ReplicationSource patch
task vs:run NS=<namespace> REPO=<name> -- <cmd> # run restic commands against a VolSync repo using cluster secret env vars
```
