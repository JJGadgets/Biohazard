#!/usr/bin/env python3
"""Assemble a remote Dockerfile base for an image build (ADR-0010).

Fetches the upstream Dockerfile at the PINNED commit from
https://raw.githubusercontent.com/<owner>/<repo>/<commit>/<path>, verifies its
sha256 against build.upstream.dockerfileSha256 (fail-closed: a mismatch aborts
and names both hashes), applies build.upstream.patches in list order with
git apply (strict context checking inside a throwaway git repo), appends the
local build.dockerfile stages when that file exists and differs from the
fetched upstream Dockerfile, and materializes the result in
<image-dir>/.build/Dockerfile (a gitignored scratch dir).

Security: fetched bytes are data — written to disk only, never executed or
shell-interpolated. repository must be https://github.com/<owner>/<repo>
(public only). Path guards on the upstream dockerfile path and patch names
block traversal. --fetch-override is a test-only seam (see upstream_fetch.py).

Usage:
  assemble_remote.py --image-dir DIR [--check] [--out FILE] [--fetch-override PATH]
  assemble_remote.py --root ROOT --app APP [--check] [--out FILE] [--fetch-override PATH]

Exit codes: 0 assembled and verified; 1 any validation, fetch, hash, or patch
failure (fail-closed).
"""

import argparse
import os
import shutil
import subprocess
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - dependency hint for local runs
    sys.exit("PyYAML is required. Install it: pip install pyyaml (see .github/scripts/images/requirements.txt)")

import upstream_fetch as upstream
import validate

APPEND_MARKER = b"\n# === local stages appended (build.dockerfile) ===\n"


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def is_guarded_rel_path(value):
    # Relative path, no parent traversal, no hidden segments (blocks .git escape writes).
    return upstream.is_rel_path(value) and not any(part.startswith(".") for part in value.split("/"))


def load_image_meta(path):
    """Load one image.yaml; fail loudly on unreadable or malformed YAML."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError) as exc:
        fail(f"cannot parse {path}: {exc}")


def resolve_image_dir(args):
    """Return the absolute image dir from --image-dir or --root/--app."""
    if args.image_dir:
        image_dir = os.path.abspath(args.image_dir)
        if not os.path.isfile(os.path.join(image_dir, "image.yaml")):
            fail(f"no image.yaml in {image_dir}")
        return image_dir
    root = os.path.abspath(args.root)
    for rel in validate.discover_images(root):
        meta = load_image_meta(os.path.join(root, rel))
        if isinstance(meta, dict) and meta.get("app") == args.app:
            return os.path.dirname(os.path.join(root, rel))
    fail(f"no image definition with app {args.app!r} under {root}")


def load_upstream(image_dir):
    """Validate the build.upstream block and return (build, upstream)."""
    meta = load_image_meta(os.path.join(image_dir, "image.yaml"))
    build = meta.get("build")
    if not isinstance(build, dict):
        fail("image.yaml has no build block")
    upstream_block = build.get("upstream")
    if not isinstance(upstream_block, dict):
        fail("image.yaml has no build.upstream block; nothing to assemble")
    for field in ("repository", "ref", "commit", "dockerfile", "dockerfileSha256"):
        value = upstream_block.get(field)
        if not isinstance(value, str) or not value:
            fail(f"build.upstream.{field} is required (non-empty string)")
    try:
        upstream.parse_repository(upstream_block["repository"])
        upstream.check_pin(upstream_block["commit"], upstream_block["dockerfileSha256"])
    except upstream.UpstreamError as exc:
        fail(str(exc))
    if not is_guarded_rel_path(upstream_block["dockerfile"]):
        fail(f"build.upstream.dockerfile must be a safe relative path, got {upstream_block['dockerfile']!r}")
    patches = upstream_block.get("patches", [])
    if not isinstance(patches, list) or any(not isinstance(p, str) for p in patches):
        fail("build.upstream.patches must be a list of file paths")
    for patch in patches:
        if not is_guarded_rel_path(patch):
            fail(f"build.upstream.patches entry must be a safe relative path, got {patch!r}")
        if not os.path.isfile(os.path.join(image_dir, patch)):
            fail(f"build.upstream.patches entry does not exist: {patch}")
    return build, upstream_block


def git(args, cwd):
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
    if result.returncode != 0:
        fail(f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}")
    return result


def assemble(image_dir, build, upstream_block, fetch_override=None):
    """Fetch, verify, patch, and append; return (final bytes, actual sha256, appended)."""
    owner, repo = upstream.parse_repository(upstream_block["repository"])
    commit = upstream_block["commit"]
    dockerfile = upstream_block["dockerfile"]
    pinned = upstream_block["dockerfileSha256"]

    data = upstream.fetch_raw(owner, repo, commit, dockerfile, fetch_override)
    actual = upstream.sha256_hex(data)
    if actual != pinned:
        fail(
            f"sha256 mismatch for {owner}/{repo}@{commit}:{dockerfile}\n"
            f"  pinned:  {pinned}\n"
            f"  fetched: {actual}\n"
            "The upstream file does not match its pin (drift, force-push, or tampering). "
            "Run 'task images:sync-pins' to refresh the pin after review."
        )

    # Scratch dir: throwaway git repo so git apply gets strict context checking.
    build_dir = os.path.join(image_dir, ".build")
    if os.path.isdir(build_dir):
        shutil.rmtree(build_dir)
    os.makedirs(build_dir)
    work_path = os.path.join(build_dir, dockerfile)
    os.makedirs(os.path.dirname(work_path), exist_ok=True)
    with open(work_path, "wb") as handle:
        handle.write(data)

    # Empty template and hooks path: user-global git config must not affect the throwaway repo.
    git(["init", "-q", "--template="], cwd=build_dir)
    git(["add", "-A"], cwd=build_dir)
    git(["-c", "user.name=assemble-remote", "-c", "user.email=assemble-remote@localhost",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", "commit", "-qm", "upstream base"], cwd=build_dir)

    for patch in upstream_block.get("patches", []):
        result = subprocess.run(
            ["git", "apply", os.path.join(image_dir, patch)], cwd=build_dir, capture_output=True
        )
        if result.returncode != 0:
            fail(f"patch failed to apply: {patch}\n{result.stderr.decode(errors='replace').strip()}")

    with open(work_path, "rb") as handle:
        final = handle.read()

    # Local append stage: build.dockerfile contents go AFTER patches (ADR-0010 schema).
    # Optional: absent means zero local stages; declared paths fail closed like patches.
    appended = False
    local_rel = build.get("dockerfile")
    if local_rel is not None:
        if not isinstance(local_rel, str) or not local_rel:
            fail(f"build.dockerfile must be a non-empty string when set, got {local_rel!r}")
        if not is_guarded_rel_path(local_rel):
            fail(f"build.dockerfile must be a safe relative path, got {local_rel!r}")
        local_path = os.path.join(image_dir, local_rel)
        if not os.path.isfile(local_path):
            fail(f"build.dockerfile does not exist: {local_rel}")
        with open(local_path, "rb") as handle:
            local = handle.read()
        if local and local != data:
            if final and not final.endswith(b"\n"):
                final += b"\n"
            final += APPEND_MARKER + local
            appended = True
    return final, actual, appended


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image-dir", help="image directory containing image.yaml")
    parser.add_argument("--root", help="repository root (with --app)")
    parser.add_argument("--app", help="image app name (with --root)")
    parser.add_argument("--check", action="store_true",
                        help="verify and report drift state (task images:assemble and CI checks)")
    parser.add_argument("--out", help="write the assembled Dockerfile here instead of .build/Dockerfile")
    parser.add_argument("--fetch-override", help="TEST ONLY: read the fetched bytes from this local file instead of the network")
    args = parser.parse_args()
    if args.image_dir and args.app:
        parser.error("use --image-dir or --root/--app, not both")
    if not args.image_dir and not (args.root and args.app):
        parser.error("provide --image-dir, or --root with --app")
    if shutil.which("git") is None:
        fail("git is required for patch application (git apply)")
    image_dir = resolve_image_dir(args)
    build, upstream_block = load_upstream(image_dir)
    owner, repo = upstream.parse_repository(upstream_block["repository"])
    try:
        final, actual, appended = assemble(image_dir, build, upstream_block, args.fetch_override)
        out = os.path.abspath(args.out) if args.out else os.path.join(image_dir, ".build", "Dockerfile")
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(out, "wb") as handle:
            handle.write(final)
    except (upstream.UpstreamError, OSError) as exc:
        fail(str(exc))
    print(f"assembled: {out}")
    print(f"upstream: {owner}/{repo}@{upstream_block['commit']} ({upstream_block['dockerfile']})")
    print(f"sha256 verified: {actual}")
    print(f"patches applied: {len(upstream_block.get('patches', []))}")
    print(f"local append stage: {'yes' if appended else 'no'}")
    if args.check:
        print(f"assemble-check: OK {image_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
