#!/usr/bin/env python3
"""Build GitHub Actions matrices for the Biohazard image build system.

Port of JJGadgets/containers .github/scripts/prepare-matrices.py, adapted to
the per-image image.yaml layout of ADR-0009. Semantics kept from the original:

  - per-channel version detection via version.script (ci/latest.sh convention)
    or the version.pinned literal
  - optional pkgver detection via version.pkgver or an auto-detected ci/pkgver.sh
  - skip-if-published against the ghcr packages API, but ONLY when a GitHub
    token is provided via the TOKEN env var; without a token every image
    builds (fork-PR safe)
  - force overrides skip-if-published
  - tags per channel: rolling + version, plus truncated semantic version tags
    when semantic_versioning is set
  - non-stable channels publish as <app>-<channel>, stable channels as <app>

New in this port: native arm64 runners (no QEMU), per-image-dir build context,
build_type/upstream passthrough for the workflow matrix.

The bazel lane (ADR-0009 decision 3) gets its own matrix: a bazel image builds the
full multi-arch index in one job, so it leaves the per-platform imagePlatforms
matrix and appears in bazelImages with its build.target instead.

Usage: prepare.py [--root PATH] [--apps a,b|all] [--channels c1,c2] [--force]
Output: one JSON object on stdout: {"images": [...], "imagePlatforms": [...], "bazelImages": [...]}
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

try:
    import yaml
except ImportError:  # pragma: no cover - dependency hint for local runs
    sys.exit("PyYAML is required. Install it: pip install pyyaml (see .github/scripts/images/requirements.txt)")

# Native arm64 runners replace QEMU emulation; ubuntu-24.04-arm is GA per actions/runner-images.
RUNNER_AMD64 = "ubuntu-24.04"
RUNNER_ARM64 = "ubuntu-24.04-arm"

KUBE_IMAGE_RE = re.compile(r"^kube/(?:.*/)?image[^/]*/(?:[^/]+/)?image\.yaml$")
VERSION_RE = re.compile(r"^[A-Za-z0-9._+~-]+$") # resolved version charset; newlines and shell metacharacters fail closed


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def repo_root():
    # .github/scripts/images/prepare.py -> repo root
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def discover_images(root):
    """Return sorted image.yaml paths for every image definition under root."""
    found = []
    for dirpath, _dirnames, filenames in os.walk(os.path.join(root, "kube")):
        if "image.yaml" not in filenames:
            continue
        rel = os.path.relpath(os.path.join(dirpath, "image.yaml"), root)
        if KUBE_IMAGE_RE.match(rel):
            found.append(rel)
    images_dir = os.path.join(root, "images")
    if os.path.isdir(images_dir):
        for entry in sorted(os.listdir(images_dir)):
            if os.path.isfile(os.path.join(images_dir, entry, "image.yaml")):
                found.append(f"images/{entry}/image.yaml")
    return sorted(found)


def load_image_yaml(path):
    with open(path, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def run_version_script(root, image_dir, script_rel, channel_name):
    """Run a version detection script with the channel name as its argument."""
    script = os.path.join(root, image_dir, script_rel)
    argv = [script, channel_name]
    if not os.access(script, os.X_OK):
        argv = ["bash", script, channel_name]
    result = subprocess.run(argv, capture_output=True, check=False, cwd=os.path.join(root, image_dir))
    if result.returncode != 0:
        sys.exit(f"{image_dir}/{script_rel} failed for channel {channel_name!r}: {result.stderr.decode().strip()}")
    return result.stdout.decode("utf-8").strip()


def resolve_version(root, image_dir, version_block, channel_name):
    script = version_block.get("script")
    if script:
        return run_version_script(root, image_dir, script, channel_name)
    pinned = version_block.get("pinned")
    if pinned:
        return str(pinned)
    return None


def resolve_pkgver(root, image_dir, version_block, channel_name):
    pkgver_rel = version_block.get("pkgver")
    if not pkgver_rel:
        auto = "ci/pkgver.sh"  # original pipeline convention: ci/pkgver.sh next to ci/latest.sh
        if os.path.isfile(os.path.join(root, image_dir, auto)):
            pkgver_rel = auto
    if not pkgver_rel:
        return None
    return run_version_script(root, image_dir, pkgver_rel, channel_name)


def repo_owner():
    owner = os.environ.get("REPO_OWNER") or os.environ.get("GITHUB_REPOSITORY_OWNER")
    if not owner and os.environ.get("GITHUB_REPOSITORY"):
        owner = os.environ["GITHUB_REPOSITORY"].split("/")[0]
    return owner or "jjgadgets"


def get_published_version(image_name):
    """Longest non-rolling published tag, or None. Requires the TOKEN env var."""
    token = os.environ.get("TOKEN")
    if not token:
        return None
    url = f"https://api.github.com/users/{repo_owner()}/packages/container/{image_name}/versions"
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github.v3+json",
        "Authorization": f"Bearer {token}",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        eprint(f"published-version query failed for {image_name}: HTTP {exc.code}")
        return None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        eprint(f"published-version query failed for {image_name}: {exc}")
        return None
    for image in data:
        tags = image.get("metadata", {}).get("container", {}).get("tags", [])
        if "rolling" in tags:
            tags = [tag for tag in tags if tag != "rolling"]
            if tags:
                # Assume the longest string is the complete version number
                return max(tags, key=len)
    return None


def get_image_metadata(root, rel, meta, channels_filter=None, force=False, strict=False):
    """Build matrix entries for one image definition (port of get_image_metadata)."""
    image_dir = os.path.dirname(rel)
    images_to_build = {"images": [], "imagePlatforms": []}
    channels = meta.get("channels") or []
    if channels_filter:
        channels = [channel for channel in channels if channel.get("name") in channels_filter]
    build = meta.get("build") or {}
    version_block = meta.get("version") or {}
    upstream = build.get("upstream")
    build_type = build.get("type", "dockerfile")
    target = build.get("target")

    for channel in channels:
        channel_name = channel.get("name", "")
        version = resolve_version(root, image_dir, version_block, channel_name)
        if not version:
            # strict runs (named apps or push lane) must not silently drop an image
            if strict:
                print(f"::error::{rel}: no version resolved for channel {channel_name!r}; strict runs fail closed", file=sys.stderr)
                sys.exit(1)
            eprint(f"{rel}: no version resolved for channel {channel_name!r}, skipping")
            continue
        if not VERSION_RE.match(version):
            print(f"::error::{rel}: resolved version for channel {channel_name!r} contains invalid characters", file=sys.stderr)
            sys.exit(1)

        # Image Name: stable channels publish as <app>, others as <app>-<channel>
        to_build = {}
        if channel.get("stable", False):
            to_build["name"] = meta["app"]
        else:
            to_build["name"] = "-".join([meta["app"], channel_name])

        # Skip if the latest version is already published (token-gated, force overrides)
        if not force:
            published = get_published_version(to_build["name"])
            if published is not None and published == version:
                eprint(f"{rel}: {version} already published, skipping")
                continue

        to_build["version"] = version
        to_build["channel"] = channel_name
        to_build["pkgver"] = resolve_pkgver(root, image_dir, version_block, channel_name)
        to_build["build_type"] = build_type
        to_build["target"] = target

        # Image Tags: rolling + version, plus truncated semver tags when enabled
        to_build["tags"] = ["rolling", version]
        if meta.get("semantic_versioning", False):
            parts = version.split(".")[:-1]
            while len(parts) > 0:
                to_build["tags"].append(".".join(parts))
                parts = parts[:-1]

        to_build["platforms"] = []
        tests = channel.get("tests") or {}
        for platform in build.get("platforms") or []:
            to_build["platforms"].append(platform)
            if build_type == "bazel":
                continue  # the bazel lane builds the multi-arch index in one job, no per-platform matrix
            target_os, _, target_arch = platform.partition("/")
            entry = {
                "name": to_build["name"],
                "platform": platform,
                "target_os": target_os,
                "target_arch": target_arch,
                "version": version,
                "channel": channel_name,
                "pkgver": to_build["pkgver"],
                "build_type": build.get("type", "dockerfile"),
                "runner": RUNNER_ARM64 if target_arch == "arm64" else RUNNER_AMD64,
                "upstream": upstream,
                "context": os.path.normpath(os.path.join(image_dir, build.get("context", "."))),
                "dockerfile": os.path.normpath(os.path.join(image_dir, build.get("dockerfile", "Dockerfile"))),
                "dir": image_dir,
                "goss_config": None,
                "goss_args": "tail -f /dev/null" if tests.get("type", "web") == "cli" else "",
                "tests_enabled": bool(tests.get("enabled", False)),
            }
            goss_config = os.path.join(image_dir, "ci", "goss.yaml")
            if os.path.isfile(os.path.join(root, goss_config)):
                entry["goss_config"] = goss_config
            images_to_build["imagePlatforms"].append(entry)
        images_to_build["images"].append(to_build)
    return images_to_build


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=repo_root(), help="repository root (default: script location)")
    parser.add_argument("--apps", default="all", help="comma-separated image app names, or 'all'")
    parser.add_argument("--channels", default="", help="comma-separated channel name filter")
    parser.add_argument("--force", action="store_true", help="rebuild even when the version is published")
    parser.add_argument("--strict", action="store_true", help="fail closed on unresolvable versions even for unnamed all-runs")
    args = parser.parse_args()
    # named apps always fail closed; --strict extends that to unnamed runs (push lane)
    strict = args.strict or args.apps != "all"

    root = os.path.abspath(args.root)
    if not os.environ.get("TOKEN"):
        eprint("no TOKEN env var: skip-if-published disabled, building everything (fork-PR safe)")

    images_to_build = {"images": [], "imagePlatforms": []}
    channels_filter = [c for c in args.channels.split(",") if c] or None

    if args.apps != "all":
        wanted = [a for a in args.apps.split(",") if a]
        available = {}
        for rel in discover_images(root):
            meta = load_image_yaml(os.path.join(root, rel)) or {}
            app = meta.get("app")
            if app:
                available.setdefault(app, []).append(rel)
        for app in wanted:
            if app not in available:
                sys.exit(f'Image "{app}" not found')
            for rel in available[app]:
                meta = load_image_yaml(os.path.join(root, rel))
                result = get_image_metadata(root, rel, meta, channels_filter=channels_filter, force=args.force, strict=strict)
                images_to_build["images"].extend(result["images"])
                images_to_build["imagePlatforms"].extend(result["imagePlatforms"])
    else:
        for rel in discover_images(root):
            meta = load_image_yaml(os.path.join(root, rel))
            if not isinstance(meta, dict) or not meta.get("app"):
                eprint(f"{rel}: skipping (no valid app field)")
                continue
            result = get_image_metadata(root, rel, meta, channels_filter=channels_filter, force=args.force, strict=strict)
            images_to_build["images"].extend(result["images"])
            images_to_build["imagePlatforms"].extend(result["imagePlatforms"])

    # bazel lane matrix: images that build through Bazel instead of the per-platform
    # dockerfile matrix (ADR-0009 decision 3)
    images_to_build["bazelImages"] = [i for i in images_to_build["images"] if i["build_type"] == "bazel"]

    print(json.dumps(images_to_build))
    return 0


if __name__ == "__main__":
    sys.exit(main())
