# Credits

The container image build system in this repo (image layouts, build
workflows, and supporting scripts) descends from the pipeline in
[JJGadgets/containers](https://github.com/JJGadgets/containers), which was
forked 2023-12-01 from
[onedr0p/containers](https://github.com/onedr0p/containers).

A large part of that pipeline code was originally made by **@onedr0p** and
**@bjw-s** from the **Kubernetes@Home** community, and made available as open
source. This repo keeps the battle-tested parts of that pipeline (multi-channel
builds, pkgver version detection, skip-if-published, push-by-digest merge flow,
Discord notifications, goss hooks), adapted to this monorepo and extended with
JJGadgets changes.

Attribution is retained here per Apache-2.0 section 4. The JJGadgets/containers
repository is archived (not deleted) after the migration completes, preserving
its history and attribution.

The file images/forticertinetes/forticertinetes.sh is © 2026 JJGadgets and is
licensed under AGPL-3.0; it was migrated verbatim as a build input.

This file is the main source of attribution for the image build pipeline in
this repo.
