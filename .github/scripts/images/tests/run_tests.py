#!/usr/bin/env python3
"""Fixture-based self-checks for the image build scripts (validate/prepare/changed_images).

Runs offline: fixture images use version.pinned literals and stub ci scripts,
so no network calls are made. Plain Python 3, no test framework. Run via:
task images:test  (or python3 .github/scripts/images/tests/run_tests.py)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VALIDATE = os.path.join(SCRIPTS_DIR, "validate.py")
PREPARE = os.path.join(SCRIPTS_DIR, "prepare.py")
CHANGED = os.path.join(SCRIPTS_DIR, "changed_images.py")

FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        FAILURES.append(name)
        print(f"FAIL: {name} {detail}")


ALPHA_YAML = """---
app: alpha
base: false
semantic_versioning: true
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
    - linux/arm64
version:
  pinned: "1.2.3"
channels:
  - name: stable
    stable: true
    tests:
      enabled: true
      type: web
"""

BASEIMG_YAML = """---
app: baseimg
base: true
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
    - linux/arm64
version:
  script: ci/latest.sh
  pkgver: ci/pkgver.sh
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
  - name: beta
    stable: false
    tests:
      enabled: false
"""

GAMMA_YAML = """---
app: gamma-tool
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
version:
  pinned: "4.5.6"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""


def write(path, content, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    if mode is not None:
        os.chmod(path, mode)


def make_fixture(root):
    """Build a synthetic repo root with three image definitions."""
    alpha = os.path.join(root, "kube/deploy/apps/alpha/image")
    write(os.path.join(alpha, "image.yaml"), ALPHA_YAML)
    write(os.path.join(alpha, "Dockerfile"), "FROM scratch\n")
    write(os.path.join(alpha, "ci/goss.yaml"), "---\nport:\n  tcp:8080:\n    listening: true\n")
    baseimg = os.path.join(root, "images/baseimg")
    write(os.path.join(baseimg, "image.yaml"), BASEIMG_YAML)
    write(os.path.join(baseimg, "Dockerfile"), "FROM scratch\n")
    write(os.path.join(baseimg, "ci/latest.sh"), "#!/usr/bin/env bash\nprintf '9.9.9'\n")
    write(os.path.join(baseimg, "ci/pkgver.sh"), "#!/usr/bin/env bash\nprintf '7'\n")
    gamma = os.path.join(root, "kube/deploy/apps/gamma/image/gamma-tool")
    write(os.path.join(gamma, "image.yaml"), GAMMA_YAML)
    write(os.path.join(gamma, "Dockerfile"), "FROM scratch\n")


def run(argv, cwd=None, env=None):
    merged = dict(os.environ)
    merged.pop("TOKEN", None)  # tests must never hit the ghcr API
    if env:
        merged.update(env)
    return subprocess.run(argv, capture_output=True, cwd=cwd, env=merged)


def test_validate_ok(root):
    result = run([sys.executable, VALIDATE, root])
    check("validate: clean repo passes", result.returncode == 0, result.stderr.decode())


def test_validate_empty(tmp):
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty)
    result = run([sys.executable, VALIDATE, empty])
    check("validate: zero-image repo reports clean", result.returncode == 0 and b"no image definitions" in result.stdout, result.stdout.decode() + result.stderr.decode())


def test_validate_failures(root, tmp):
    cases = {
        "bad app name": ("kube/deploy/apps/alpha/image/image.yaml", "app: alpha", "app: ALPHA"),
        "pinned and script together": ("kube/deploy/apps/alpha/image/image.yaml", '  pinned: "1.2.3"', '  pinned: "1.2.3"\n  script: ci/latest.sh'),
        "missing dockerfile": ("kube/deploy/apps/alpha/image/image.yaml", "dockerfile: Dockerfile", "dockerfile: Missing"),
        "bad platform": ("kube/deploy/apps/alpha/image/image.yaml", "- linux/arm64", "- windows/amd64"),
        "channel without stable flag": ("kube/deploy/apps/alpha/image/image.yaml", "  - name: stable\n    stable: true", "  - name: stable"),
    }
    for label, (rel, old, new) in cases.items():
        broken = os.path.join(tmp, "broken-" + label.replace(" ", "-"))
        shutil.copytree(root, broken)
        path = os.path.join(broken, rel)
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        assert old in text, f"fixture drift: {old!r} not in {rel}"
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text.replace(old, new, 1))
        result = run([sys.executable, VALIDATE, broken])
        check(f"validate: rejects {label}", result.returncode == 1, result.stdout.decode() + result.stderr.decode())


UPSTREAM_BASE = """---
app: alpha
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
  upstream:
    repository: https://github.com/owner/repo
    ref: main
    commit: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa # 40-hex placeholder, non-zero because PyYAML reads all-zero numerics as ints
    dockerfile: Dockerfile
    dockerfileSha256: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb # 64-hex placeholder
    patches:
      - {patch}
version:
  pinned: "1.2.3"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""


def test_validate_upstream_patches(root, tmp):
    # traversal in patches is rejected
    broken = os.path.join(tmp, "upstream-escape")
    shutil.copytree(root, broken)
    alpha_yaml = os.path.join(broken, "kube/deploy/apps/alpha/image/image.yaml")
    with open(alpha_yaml, "w", encoding="utf-8") as handle:
        handle.write(UPSTREAM_BASE.format(patch="../escape.patch"))
    result = run([sys.executable, VALIDATE, broken])
    check("validate: rejects upstream patch traversal", result.returncode == 1 and b"relative path" in result.stderr, result.stdout.decode() + result.stderr.decode())
    # a real patch file next to the Dockerfile passes
    ok = os.path.join(tmp, "upstream-ok")
    shutil.copytree(root, ok)
    with open(os.path.join(ok, "kube/deploy/apps/alpha/image/image.yaml"), "w", encoding="utf-8") as handle:
        handle.write(UPSTREAM_BASE.format(patch="patches/01_x.patch"))
    write(os.path.join(ok, "kube/deploy/apps/alpha/image/patches/01_x.patch"), "dummy patch\n")
    result = run([sys.executable, VALIDATE, ok])
    check("validate: accepts existing upstream patch", result.returncode == 0, result.stdout.decode() + result.stderr.decode())


def test_validate_name_collisions(root, tmp):
    # non-stable channel names resolve to <app>-<channel> and must not collide either
    colliding = os.path.join(tmp, "collisions")
    shutil.copytree(root, colliding)
    write(os.path.join(colliding, "images/collide-a/image.yaml"), """---
app: collide
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
version:
  pinned: "1.0.0"
channels:
  - name: beta
    stable: false
    tests:
      enabled: false
""")
    write(os.path.join(colliding, "images/collide-a/Dockerfile"), "FROM scratch\n")
    write(os.path.join(colliding, "images/collide-b/image.yaml"), """---
app: collide-beta
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
version:
  pinned: "1.0.0"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
""")
    write(os.path.join(colliding, "images/collide-b/Dockerfile"), "FROM scratch\n")
    result = run([sys.executable, VALIDATE, colliding])
    check("validate: rejects non-stable name collision", result.returncode == 1 and b"collides" in result.stderr, result.stdout.decode() + result.stderr.decode())


def test_prepare_matrix(root):
    result = run([sys.executable, PREPARE, "--root", root, "--apps", "all"])
    check("prepare: exits 0", result.returncode == 0, result.stderr.decode())
    if result.returncode != 0:
        return
    matrices = json.loads(result.stdout.decode())
    images = {image["name"]: image for image in matrices["images"]}
    check("prepare: expected image names", set(images) == {"alpha", "baseimg", "baseimg-beta", "gamma-tool"}, sorted(images))
    check("prepare: stable channel publishes as <app>", "baseimg" in images and "baseimg-beta" in images)
    check("prepare: script version resolved", images["baseimg"]["version"] == "9.9.9", images["baseimg"])
    check("prepare: pkgver resolved", images["baseimg"]["pkgver"] == "7", images["baseimg"])
    check("prepare: pinned version kept", images["alpha"]["version"] == "1.2.3")
    check("prepare: semver truncation tags", images["alpha"]["tags"] == ["rolling", "1.2.3", "1.2", "1"], images["alpha"]["tags"])
    check("prepare: rolling + version tags", images["gamma-tool"]["tags"] == ["rolling", "4.5.6"])
    platforms = {(p["name"], p["platform"]): p for p in matrices["imagePlatforms"]}
    check("prepare: arm64 gets native arm runner", platforms[("alpha", "linux/arm64")]["runner"] == "ubuntu-24.04-arm")
    check("prepare: amd64 gets amd64 runner", platforms[("alpha", "linux/amd64")]["runner"] == "ubuntu-24.04")
    check("prepare: build_type present", all(p["build_type"] == "dockerfile" for p in platforms.values()))
    check("prepare: upstream null without block", all(p["upstream"] is None for p in platforms.values()))
    check("prepare: label_type dropped (baseline never applied it as a label)", all("label_type" not in p for p in platforms.values()))
    check("prepare: published_version dropped (dead field)", all("published_version" not in i for i in matrices["images"]))
    check("prepare: tests_enabled from channel", platforms[("alpha", "linux/amd64")]["tests_enabled"] is True and platforms[("baseimg", "linux/amd64")]["tests_enabled"] is False)
    check("prepare: goss config discovered", platforms[("alpha", "linux/amd64")]["goss_config"] == "kube/deploy/apps/alpha/image/ci/goss.yaml")
    check("prepare: context and dockerfile repo-relative", platforms[("alpha", "linux/amd64")]["context"] == "kube/deploy/apps/alpha/image" and platforms[("alpha", "linux/amd64")]["dockerfile"] == "kube/deploy/apps/alpha/image/Dockerfile")
    check("prepare: nested image dir discovered", ("gamma-tool", "linux/amd64") in platforms)


def test_prepare_filters(root):
    result = run([sys.executable, PREPARE, "--root", root, "--apps", "alpha"])
    matrices = json.loads(result.stdout.decode())
    check("prepare: --apps filter", {i["name"] for i in matrices["images"]} == {"alpha"})
    result = run([sys.executable, PREPARE, "--root", root, "--apps", "baseimg", "--channels", "beta"])
    matrices = json.loads(result.stdout.decode())
    check("prepare: --channels filter keeps non-stable naming", {i["name"] for i in matrices["images"]} == {"baseimg-beta"})
    result = run([sys.executable, PREPARE, "--root", root, "--apps", "nope"])
    check("prepare: unknown app fails", result.returncode == 1, result.stderr.decode())


def test_changed_images(root, tmp):
    repo = os.path.join(tmp, "gitrepo")
    shutil.copytree(root, repo)
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, cwd=repo)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD").stdout.decode().strip()
    # change one file inside alpha, add a file in gamma-tool, touch an unrelated file
    with open(os.path.join(repo, "kube/deploy/apps/alpha/image/Dockerfile"), "a") as handle:
        handle.write("RUN true\n")
    with open(os.path.join(repo, "kube/deploy/apps/gamma/image/gamma-tool/extra.txt"), "w") as handle:
        handle.write("x\n")
    os.makedirs(os.path.join(repo, "docs"), exist_ok=True)
    with open(os.path.join(repo, "docs/notes.md"), "w") as handle:
        handle.write("notes\n")
    git("add", "-A")
    git("commit", "-qm", "change images")
    result = run([sys.executable, CHANGED, base, "HEAD"], cwd=repo)
    check("changed: exits 0", result.returncode == 0, result.stderr.decode())
    data = json.loads(result.stdout.decode())
    check("changed: maps diffs to app names", data == {"images": ["alpha", "gamma-tool"], "all": False}, data)
    # touching the build system marks everything for rebuild
    os.makedirs(os.path.join(repo, ".github/scripts/images"), exist_ok=True)
    with open(os.path.join(repo, ".github/scripts/images/validate.py"), "a") as handle:
        handle.write("# touched\n")
    git("add", "-A")
    git("commit", "-qm", "touch pipeline")
    head = git("rev-parse", "HEAD").stdout.decode().strip()
    result = run([sys.executable, CHANGED, head + "^", head], cwd=repo)
    data = json.loads(result.stdout.decode())
    check("changed: pipeline change marks all", data == {"images": [], "all": True}, data)


def main():
    tmp = tempfile.mkdtemp(prefix="images-tests-")
    try:
        root = os.path.join(tmp, "repo")
        os.makedirs(root)
        make_fixture(root)
        test_validate_empty(tmp)
        test_validate_ok(root)
        test_validate_failures(root, tmp)
        test_validate_upstream_patches(root, tmp)
        test_validate_name_collisions(root, tmp)
        test_prepare_matrix(root)
        test_prepare_filters(root)
        test_changed_images(root, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed", file=sys.stderr)
        return 1
    print("\nAll checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
