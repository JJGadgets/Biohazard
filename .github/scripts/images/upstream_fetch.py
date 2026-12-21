#!/usr/bin/env python3
"""Shared fetch + hash helpers for the remote Dockerfile tools (ADR-0010).

Used by assemble_remote.py and sync_pins.py. The production fetch is locked to
https://raw.githubusercontent.com/<owner>/<repo>/<commit>/<path>: commit-pinned
raw content is immutable, secrets-free, and public repos only (private repos
are out of scope per ADR-0010). --fetch-override is a test-only seam (no repo
workflow ever passes it) that replaces the network fetch with a local file so
the test suite runs offline; it never relaxes the repository/commit validation.

Fetched bytes are DATA: callers write them to disk only and never execute,
eval, or shell-interpolate them.
"""

import hashlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# https://github.com/<owner>/<repo> only (optional .git suffix); matches the Renovate git-refs manager scope.
# GitHub naming charset: alphanumerics, hyphens, underscores, dots; a segment cannot start or end with a
# hyphen or a dot, so dot-only segments like "." or ".." are rejected.
_GH_NAME = r"(?![.-])[A-Za-z0-9_.-]+?(?<![.-])"
REPO_URL_RE = re.compile(rf"^https://github\.com/({_GH_NAME})/({_GH_NAME})(?:\.git)?/?$")
COMMIT_RE = re.compile(r"^[a-f0-9]{40}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
FETCH_URL = "https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{path}"
TIMEOUT_SECONDS = 30
ATTEMPTS = 2  # one retry on transient failure, then fail loudly
RETRY_DELAY_SECONDS = 2


class UpstreamError(Exception):
    """Fail-closed error: bad pin, bad URL, or unrecoverable fetch failure."""


def is_rel_path(value):
    # Mirrors validate.py is_rel_path: relative path with no parent traversal.
    return isinstance(value, str) and bool(value) and not value.startswith("/") and ".." not in value.split("/")


def sha256_hex(data):
    """sha256 hex digest of bytes (the dockerfileSha256 pin algorithm)."""
    return hashlib.sha256(data).hexdigest()


def parse_repository(url):
    """Return (owner, repo) for a public GitHub repo URL; reject everything else."""
    match = REPO_URL_RE.match(url or "")
    if match is None:
        raise UpstreamError(
            f"build.upstream.repository must be https://github.com/<owner>/<repo>, got {url!r}"
        )
    return match.group(1), match.group(2)


def check_pin(commit, sha256):
    """Validate the 40-hex commit and 64-hex sha256 pin shapes; raise otherwise."""
    if not COMMIT_RE.match(commit or ""):
        raise UpstreamError(f"build.upstream.commit must be a 40-hex git SHA, got {commit!r}")
    if not SHA256_RE.match(sha256 or ""):
        raise UpstreamError(f"build.upstream.dockerfileSha256 must be a 64-hex sha256, got {sha256!r}")


def fetch_raw(owner, repo, commit, path, fetch_override=None):
    """Return the raw file bytes at the pinned commit. Data only: never executed."""
    if fetch_override:
        # Test-only seam: a local file stands in for the network fetch.
        try:
            with open(fetch_override, "rb") as handle:
                return handle.read()
        except OSError as exc:
            raise UpstreamError(f"fetch override is not readable: {fetch_override}: {exc}") from exc
    url = FETCH_URL.format(owner=owner, repo=repo, commit=commit, path=urllib.parse.quote(path))
    last_error = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "biohazard-assemble-remote"})
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            # 404/403 at a pinned commit means a wrong path or commit: not transient.
            if exc.code in (429, 500, 502, 503, 504) and attempt < ATTEMPTS:
                last_error = f"HTTP {exc.code}"
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise UpstreamError(f"fetch failed: HTTP {exc.code} for {url}") from exc
        except (urllib.error.URLError, OSError) as exc:
            if attempt < ATTEMPTS:
                last_error = str(exc)
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise UpstreamError(f"fetch failed after {ATTEMPTS} attempts: {last_error} for {url}") from exc
    raise UpstreamError(f"fetch failed after {ATTEMPTS} attempts: {last_error} for {url}")
