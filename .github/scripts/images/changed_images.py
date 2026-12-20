#!/usr/bin/env python3
"""Map a git diff to the image build definitions it changes.

Self-implemented changed-image detection (ADR-0009 decision 4: no
dorny/paths-filter, no tj-actions/changed-files). An image dir changed when any
file under it changed. Changes to .github/scripts/images/** or
.github/workflows/images-* mean the build system itself changed: rebuild ALL
images (output "all": true).

Output JSON: {"images": [<app names>], "all": <bool>}

Usage: changed_images.py [BASE] [HEAD]   # default: HEAD^..HEAD

Fetch-depth awareness: HEAD^ must exist in the checkout. Push workflows use
fetch-depth: 2; PR workflows use fetch-depth: 0 so the PR base ref resolves.
The script fails loudly when the base ref is missing.
"""

import json
import os
import re
import subprocess
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - dependency hint for local runs
    sys.exit("PyYAML is required. Install it: pip install pyyaml (see .github/scripts/images/requirements.txt)")

# An image dir is kube/<...>/image*/ or kube/<...>/image*/<name>/ or images/<name>/
IMAGE_DIR_RE = re.compile(r"^(?:kube/(?:.*/)?image[^/]*(?:/[^/]+)?|images/[^/]+)$")
PIPELINE_RE = re.compile(r"^\.github/(?:scripts/images/|workflows/images-[^/]+$)")


def git_diff_names(base, head):
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{base}..{head}"],
        capture_output=True, check=False,
    )
    if result.returncode != 0:
        sys.exit(
            "git diff failed (is the checkout deep enough? use fetch-depth: 2 for HEAD^ or "
            f"fetch-depth: 0 for PR refs): {result.stderr.decode().strip()}"
        )
    return [line for line in result.stdout.decode("utf-8").splitlines() if line]


def is_image_dir(root, rel):
    return bool(IMAGE_DIR_RE.match(rel)) and os.path.isfile(os.path.join(root, rel, "image.yaml"))


def image_dir_for_path(root, path):
    """Nearest ancestor directory of path that is an image dir."""
    parts = path.split("/")
    for index in range(len(parts) - 1, 0, -1):
        candidate = "/".join(parts[:index])
        if is_image_dir(root, candidate):
            return candidate
    return None


def app_name(root, image_dir):
    with open(os.path.join(root, image_dir, "image.yaml"), "r", encoding="utf-8") as handle:
        meta = yaml.safe_load(handle) or {}
    return meta.get("app")


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "HEAD^"
    head = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    root = os.getcwd()
    changed = {"images": [], "all": False}
    for path in git_diff_names(base, head):
        if PIPELINE_RE.match(path):
            changed["all"] = True
            changed["images"] = []
            break
        image_dir = image_dir_for_path(root, path)
        if image_dir is None:
            continue
        name = app_name(root, image_dir)
        if name and name not in changed["images"]:
            changed["images"].append(name)
    changed["images"].sort()
    print(json.dumps(changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
