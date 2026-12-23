#!/usr/bin/env python3
"""Validate image.yaml build definitions for the Biohazard image build system.

Schema source of truth: docs/adr/0009-integrate-containers-image-builds.md
(per-image build definition) and docs/adr/0010-pin-remote-dockerfiles-with-hashes-and-patches.md
(optional build.upstream block).

Checks every image.yaml under kube/**/image*/ and images/*/:

  - app: image name, must match ^[a-z0-9_-]+$
  - base: bool flag (true for shared base images)
  - build.type: dockerfile | bazel
  - build.target (when build.type is bazel): non-empty Bazel label (ADR-0009 decision 3);
    build.upstream is rejected with the bazel type (dockerfile-lane assembly only)
  - build.dockerfile optional (ADR-0010): absent defaults to Dockerfile when
    that file exists; required only without build.upstream; context/platforms
    sane; script paths exist
  - build.upstream (when present): repository URL form, ref non-empty, commit
    40-hex, dockerfile path, dockerfileSha256 64-hex with no duplicate keys,
    patches exist as files
  - version: pinned XOR script, optional pkgver, paths exist
  - channels: non-empty, name ^[a-zA-Z0-9._-]+$, stable bool flag semantics
    (a channel named "stable" must be stable: true; non-stable channels build
    as <app>-<channel>)
  - image names resolve uniquely across all definitions

Style follows .github/scripts/check-app-conformance.py: plain Python 3,
stdlib plus PyYAML, one report, non-zero exit on any violation.

Usage: validate.py [ROOT]
"""

import os
import re
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - dependency hint for local runs
    sys.exit("PyYAML is required. Install it: pip install pyyaml (see .github/scripts/images/requirements.txt)")

APP_RE = re.compile(r"^[a-z0-9_-]+$")
CHANNEL_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
COMMIT_RE = re.compile(r"^[a-f0-9]{40}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9._+~-]+$") # version literal charset; newlines and shell metacharacters are rejected
PLATFORMS = {"linux/amd64", "linux/arm64"}
BUILD_TYPES = {"dockerfile", "bazel"}
TEST_TYPES = {"cli", "web"}

# kube/<...>/image*/[<image-name>/]image.yaml or images/<name>/image.yaml
KUBE_IMAGE_RE = re.compile(r"^kube/(?:.*/)?image[^/]*/(?:[^/]+/)?image\.yaml$")
IMAGES_RE = re.compile(r"^images/[^/]+/image\.yaml$")


def repo_root():
    # .github/scripts/images/validate.py -> repo root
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


def is_rel_path(value):
    """True for a relative path with no parent traversal."""
    return isinstance(value, str) and bool(value) and not value.startswith("/") and ".." not in value.split("/")


def err(errors, rel, message):
    errors.append(f"{rel}: {message}")


def validate_build(build, image_dir, rel, errors):
    if not isinstance(build, dict):
        err(errors, rel, "build must be a mapping")
        return
    build_type = build.get("type")
    if build_type not in BUILD_TYPES:
        err(errors, rel, f"build.type must be one of {sorted(BUILD_TYPES)}, got {build_type!r}")
    if build_type == "bazel":
        # bazel lane: build.target names the oci_image_index target (ADR-0009 decision 3)
        target = build.get("target")
        if not isinstance(target, str) or not target:
            err(errors, rel, "build.target is required for build.type bazel")
        elif not (target.startswith("//") or target.startswith(":")):
            err(errors, rel, f"build.target must be a Bazel label starting with // or :, got {target!r}")
    dockerfile = build.get("dockerfile")
    if build_type == "dockerfile":
        # build.dockerfile is optional (ADR-0010): absent defaults to Dockerfile;
        # required only when there is no remote upstream base (zero local stages).
        if dockerfile is None:
            if build.get("upstream") is None and not os.path.isfile(os.path.join(image_dir, "Dockerfile")):
                err(errors, rel, "build.dockerfile is required for build.type dockerfile (no Dockerfile file and no build.upstream)")
        elif not isinstance(dockerfile, str) or not dockerfile:
            err(errors, rel, "build.dockerfile must be a non-empty string when set")
        elif not is_rel_path(dockerfile):
            err(errors, rel, f"build.dockerfile must be a relative path, got {dockerfile!r}")
        elif not os.path.isfile(os.path.join(image_dir, dockerfile)):
            err(errors, rel, f"build.dockerfile does not exist: {dockerfile}")
    context = build.get("context", ".")
    if not is_rel_path(context):
        err(errors, rel, f"build.context must be a relative path, got {context!r}")
    platforms = build.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        err(errors, rel, "build.platforms must be a non-empty list")
    else:
        for platform in platforms:
            if platform not in PLATFORMS:
                err(errors, rel, f"build.platforms entry {platform!r} not in {sorted(PLATFORMS)}")
    upstream = build.get("upstream")
    if build_type == "bazel" and upstream is not None:
        err(errors, rel, "build.upstream requires build.type dockerfile (bazel-lane assembly is not implemented)")
    if upstream is None:
        return
    if not isinstance(upstream, dict):
        err(errors, rel, "build.upstream must be a mapping")
        return
    # Raw-text duplicate guard: PyYAML resolves duplicate mapping keys last-wins before any check.
    with open(os.path.join(image_dir, "image.yaml"), "r", encoding="utf-8") as handle:
        raw_text = handle.read()
    for field in ("dockerfileSha256", "commit", "repository"):
        field_count = len(re.findall(rf"(?m)^[ \t]*{field}:", raw_text))
        if field_count > 1:
            err(errors, rel, f"{field} appears {field_count} times; duplicate keys resolve last-wins in PyYAML")
    repository = upstream.get("repository")
    if not isinstance(repository, str) or not repository.startswith("https://"):
        err(errors, rel, "build.upstream.repository must be an https:// URL")
    ref = upstream.get("ref")
    if not isinstance(ref, str) or not ref:
        err(errors, rel, "build.upstream.ref must be a non-empty string")
    commit = upstream.get("commit")
    if not isinstance(commit, str) or not COMMIT_RE.match(commit):
        err(errors, rel, "build.upstream.commit must be a 40-hex git SHA")
    upstream_dockerfile = upstream.get("dockerfile")
    if not isinstance(upstream_dockerfile, str) or not upstream_dockerfile:
        err(errors, rel, "build.upstream.dockerfile must be a non-empty path")
    sha256 = upstream.get("dockerfileSha256")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        err(errors, rel, "build.upstream.dockerfileSha256 must be a 64-hex sha256")
    patches = upstream.get("patches", [])
    if not isinstance(patches, list) or any(not isinstance(p, str) for p in patches):
        err(errors, rel, "build.upstream.patches must be a list of file paths")
    else:
        for patch in patches:
            if not is_rel_path(patch):
                err(errors, rel, f"build.upstream.patches entry must be a relative path, got {patch!r}")
            elif not os.path.isfile(os.path.join(image_dir, patch)):
                err(errors, rel, f"build.upstream.patches entry does not exist: {patch}")


def validate_version(version, image_dir, rel, errors):
    if not isinstance(version, dict):
        err(errors, rel, "version must be a mapping")
        return
    pinned = version.get("pinned")
    script = version.get("script")
    if pinned is not None and script is not None:
        err(errors, rel, "version.pinned and version.script are mutually exclusive")
    elif pinned is not None:
        if not isinstance(pinned, str) or not pinned:
            err(errors, rel, "version.pinned must be a non-empty string")
        elif not VERSION_RE.match(pinned):
            err(errors, rel, f"version.pinned contains invalid characters: {pinned!r}")
    elif script is not None:
        if not isinstance(script, str) or not script:
            err(errors, rel, "version.script must be a non-empty path")
        elif not is_rel_path(script):
            err(errors, rel, f"version.script must be a relative path, got {script!r}")
        elif not os.path.isfile(os.path.join(image_dir, script)):
            err(errors, rel, f"version.script does not exist: {script}")
    else:
        err(errors, rel, "version must set exactly one of pinned or script")
    pkgver = version.get("pkgver")
    if pkgver is not None:
        if not isinstance(pkgver, str) or not pkgver:
            err(errors, rel, "version.pkgver must be a non-empty path")
        elif not is_rel_path(pkgver):
            err(errors, rel, f"version.pkgver must be a relative path, got {pkgver!r}")
        elif not os.path.isfile(os.path.join(image_dir, pkgver)):
            err(errors, rel, f"version.pkgver does not exist: {pkgver}")


def validate_channels(channels, rel, errors):
    if not isinstance(channels, list) or not channels:
        err(errors, rel, "channels must be a non-empty list")
        return
    for index, channel in enumerate(channels):
        where = f"{rel} channels[{index}]"
        if not isinstance(channel, dict):
            err(errors, rel, f"channels[{index}] must be a mapping")
            continue
        name = channel.get("name")
        if not isinstance(name, str) or not CHANNEL_RE.match(name):
            err(errors, where, "name must match ^[a-zA-Z0-9._-]+$")
            continue
        stable = channel.get("stable")
        if not isinstance(stable, bool):
            err(errors, where, "stable must be a bool")
        elif name == "stable" and not stable:
            err(errors, where, 'a channel named "stable" must set stable: true')
        tests = channel.get("tests")
        if not isinstance(tests, dict):
            err(errors, where, "tests must be a mapping")
            continue
        enabled = tests.get("enabled")
        if not isinstance(enabled, bool):
            err(errors, where, "tests.enabled must be a bool")
        test_type = tests.get("type", "web")
        if test_type not in TEST_TYPES:
            err(errors, where, f"tests.type must be one of {sorted(TEST_TYPES)}, got {test_type!r}")


def validate_file(root, rel, errors):
    """Validate one image.yaml, return every image name it publishes."""
    path = os.path.join(root, rel)
    image_dir = os.path.dirname(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            meta = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        err(errors, rel, f"cannot parse YAML: {exc}")
        return None
    if not isinstance(meta, dict):
        err(errors, rel, "document must be a mapping")
        return None
    app = meta.get("app")
    if not isinstance(app, str) or not APP_RE.match(app):
        err(errors, rel, "app must match ^[a-z0-9_-]+$")
        app = None
    base = meta.get("base")
    if not isinstance(base, bool):
        err(errors, rel, "base must be a bool")
    semantic = meta.get("semantic_versioning")
    if semantic is not None and not isinstance(semantic, bool):
        err(errors, rel, "semantic_versioning must be a bool")
    validate_build(meta.get("build"), image_dir, rel, errors)
    validate_version(meta.get("version"), image_dir, rel, errors)
    validate_channels(meta.get("channels"), rel, errors)
    names = []
    if app is not None and isinstance(meta.get("channels"), list):
        for channel in meta["channels"]:
            if not isinstance(channel, dict):
                continue
            channel_name = channel.get("name")
            if not isinstance(channel_name, str) or not CHANNEL_RE.match(channel_name):
                continue  # validate_channels already reports bad names
            if channel.get("stable", False) is True:
                names.append(app)  # the stable channel publishes as <app>
            else:
                names.append(f"{app}-{channel_name}")  # non-stable channels publish as <app>-<channel>
    return names


def main():
    root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else repo_root()
    if not os.path.isdir(root):
        sys.exit(f"root does not exist: {root}")
    rels = discover_images(root)
    errors = []
    names = {}
    for rel in rels:
        for image_name in validate_file(root, rel, errors) or []:  # None means a parse/schema error already reported
            if image_name in names:
                err(errors, rel, f"image name {image_name!r} collides with {names[image_name]}")
            else:
                names[image_name] = rel
    if not rels:
        print(f"OK: no image definitions found under {root}")
        return 0
    if errors:
        print(f"FAIL: {len(rels)} image definitions checked, {len(errors)} problems:", file=sys.stderr)
        for line in errors:
            print(f"  {line}", file=sys.stderr)
        return 1
    print(f"OK: validated {len(rels)} image definitions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
