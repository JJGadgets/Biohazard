#!/usr/bin/env python3
"""Recompute build.upstream.dockerfileSha256 pins for every image definition (ADR-0010).

Renovate bumps the pinned commit (git-refs manager, ADR-0011) but no Renovate
datasource can hash remote file content, so this tool refreshes the sha256 side
of the dual pin. For every image.yaml with a build.upstream block it fetches the
upstream Dockerfile at the pinned commit (same raw.githubusercontent.com path as
assemble_remote.py), hashes it, and rewrites the dockerfileSha256 value.

Rewrite approach: line-based replacement of the dockerfileSha256 value token
only. The rest of the YAML file stays byte-identical (formatting, comments,
key order, and trailing comments are preserved). The new value is validated as
64-hex before writing, and a file whose value line is not found exactly once
is an error (fail-closed; keep the value unquoted on one line).

Modes and exit codes:
  default   write refreshed pins; report old -> new per image only after the
            writes succeed; exit 0 on success
  --check   report drift only; exit 0 in sync, 1 on any drift, 2 on error
  --json    machine-readable report on stdout (exit codes unchanged)

--fetch-override is a test-only seam (see upstream_fetch.py). A repo with zero
upstream images is a no-op everywhere (exit 0). Never write when any pin could
not be verified (fail-closed). Write mode is atomic: every rewrite renders in
memory first, then all temp files are written, then replaced; UPDATE lines
print only after every write succeeds. --rewritten-out lists exactly those
files (root-relative, one per line) so callers can stage them with a targeted
git add instead of git add -A.

Usage additions: sync_pins.py --rewritten-out FILE (write mode only).

Usage: sync_pins.py [--root PATH] [--check] [--json] [--fetch-override PATH]
"""

import argparse
import json
import os
import re
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - dependency hint for local runs
    sys.exit("PyYAML is required. Install it: pip install pyyaml (see .github/scripts/images/requirements.txt)")

import upstream_fetch as upstream
import validate

# dockerfileSha256 value line: prefix + optional quotes + 64-hex + trailing comment.
SHA_LINE_RE = re.compile(
    r"(?m)^(?P<prefix>[ \t]*dockerfileSha256:[ \t]*)(?P<quote>['\"]?)(?P<value>[a-f0-9]{64})(?P=quote)(?P<tail>[ \t]*(?:\#.*)?)$"
)


def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def repo_root():
    # .github/scripts/images/sync_pins.py -> repo root
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def collect(root, fetch_override=None):
    """Fetch and hash every upstream Dockerfile; return (results, errors)."""
    results = []
    errors = []
    for rel in validate.discover_images(root):
        path = os.path.join(root, rel)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                meta = yaml.safe_load(handle) or {}
        except (OSError, yaml.YAMLError) as exc:
            errors.append(f"{rel}: cannot parse YAML: {exc}")
            continue
        build = meta.get("build") if isinstance(meta, dict) else None
        upstream_block = build.get("upstream") if isinstance(build, dict) else None
        if upstream_block is None:
            continue
        if not isinstance(upstream_block, dict):
            errors.append(f"{rel}: build.upstream must be a mapping")
            continue
        try:
            for field in ("repository", "commit", "dockerfile", "dockerfileSha256"):
                value = upstream_block.get(field)
                if not isinstance(value, str) or not value:
                    raise upstream.UpstreamError(f"build.upstream.{field} is required (non-empty string)")
            owner, repo = upstream.parse_repository(upstream_block["repository"])
            upstream.check_pin(upstream_block["commit"], upstream_block["dockerfileSha256"])
            if not upstream.is_rel_path(upstream_block["dockerfile"]):
                raise upstream.UpstreamError(
                    f"build.upstream.dockerfile must be a relative path, got {upstream_block['dockerfile']!r}"
                )
            data = upstream.fetch_raw(owner, repo, upstream_block["commit"], upstream_block["dockerfile"], fetch_override)
        except upstream.UpstreamError as exc:
            errors.append(f"{rel}: {exc}")
            continue
        actual = upstream.sha256_hex(data)
        results.append({
            "rel": rel,
            "app": meta.get("app"),
            "pinned": upstream_block["dockerfileSha256"],
            "actual": actual,
            "drift": actual != upstream_block["dockerfileSha256"],
        })
    return results, errors


def render_pin_update(path, new_sha):
    """Return file text with the dockerfileSha256 value token replaced; fail closed on ambiguity."""
    if not upstream.SHA256_RE.match(new_sha or ""):
        raise upstream.UpstreamError(f"refusing to write a non-64-hex sha256: {new_sha!r}")
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    matches = list(SHA_LINE_RE.finditer(text))
    if len(matches) != 1:
        raise upstream.UpstreamError(f"{path}: expected exactly one dockerfileSha256 value line, found {len(matches)}")
    match = matches[0]
    return (
        text[: match.start()]
        + f"{match.group('prefix')}{match.group('quote')}{new_sha}{match.group('quote')}{match.group('tail')}"
        + text[match.end():]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=repo_root(), help="repository root (default: script location)")
    parser.add_argument("--check", action="store_true", help="report drift without writing; exit 1 on drift")
    parser.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    parser.add_argument("--rewritten-out", help="write mode only: write the rewritten image.yaml paths (root-relative, one per line) to this file for a targeted git add")
    parser.add_argument("--fetch-override", help="TEST ONLY: read the fetched bytes from this local file instead of the network")
    args = parser.parse_args()
    if args.check and args.rewritten_out:
        parser.error("--rewritten-out requires write mode (not --check)")
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):  # mirror validate.py: fail loudly on a missing root
        eprint(f"root does not exist: {root}")
        return 2
    results, errors = collect(root, args.fetch_override)
    drift = [entry for entry in results if entry["drift"]]
    if errors:
        exit_code = 2
    elif args.check and drift:
        exit_code = 1
    else:
        exit_code = 0
    if args.json:
        print(json.dumps({"root": root, "images": results, "drift": bool(drift), "errors": errors}))
    else:
        if not results and not errors:
            print("no image definitions with build.upstream; nothing to do")
        for entry in results:
            if entry["drift"]:
                # write-mode UPDATE lines print only after the writes succeed (below)
                if args.check:
                    print(f"DRIFT {entry['rel']}: {entry['app']} {entry['pinned']} -> {entry['actual']}")
            else:
                print(f"IN SYNC {entry['rel']}: {entry['app']} ({entry['pinned']})")
        for message in errors:
            eprint(f"ERROR {message}")
    if errors:
        # Fail closed: never write a partial refresh when any pin could not be verified.
        return 2
    if not args.check:
        # Atomic refresh: render every rewrite in memory first, write only if all render.
        pending = []
        for entry in drift:
            path = os.path.join(root, entry["rel"])
            try:
                pending.append((entry, path, render_pin_update(path, entry["actual"])))
            except (OSError, upstream.UpstreamError) as exc:
                eprint(f"ERROR {exc}")
                return 2
        # Phase 1: all temp files; a failure here leaves zero real files modified.
        temps = []
        try:
            for _entry, path, rendered in pending:
                tmp_path = path + ".sync-tmp"
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.write(rendered)
                temps.append((tmp_path, path))
        except OSError as exc:
            eprint(f"ERROR write failed: {exc}")
            for tmp_path, _path in temps:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return 2
        # Phase 2: atomic per-file replaces.
        for tmp_path, path in temps:
            try:
                os.replace(tmp_path, path)
            except OSError as exc:
                eprint(f"ERROR replace failed for {path}: {exc}")
                return 2
        # Report UPDATE only now: every rewrite has succeeded.
        for entry, _path, _rendered in pending:
            print(f"UPDATE {entry['rel']}: {entry['app']} {entry['pinned']} -> {entry['actual']}")
        if args.rewritten_out:
            try:
                with open(args.rewritten_out, "w", encoding="utf-8") as handle:
                    for _entry, path, _rendered in pending:
                        handle.write(os.path.relpath(path, root) + "\n")
            except OSError as exc:
                eprint(f"ERROR cannot write rewritten list {args.rewritten_out}: {exc}")
                return 2
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
