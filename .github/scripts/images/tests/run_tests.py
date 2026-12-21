#!/usr/bin/env python3
"""Fixture-based self-checks for the image build scripts (validate/prepare/changed_images/
assemble_remote/sync_pins) and the Renovate git-refs customManager regex mirror
(HLT-2, ADR-0011).

Runs offline: fixture images use version.pinned literals and stub ci scripts, and
the remote-Dockerfile tests use the --fetch-override test seam, so no network
calls are made. The live upstream test (IMAGE_LIVE_TEST=1) is the only network
path and is skipped by default. Plain Python 3, no test framework. Run via:
task images:test  (or python3 .github/scripts/images/tests/run_tests.py)
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VALIDATE = os.path.join(SCRIPTS_DIR, "validate.py")
PREPARE = os.path.join(SCRIPTS_DIR, "prepare.py")
CHANGED = os.path.join(SCRIPTS_DIR, "changed_images.py")
ASSEMBLE = os.path.join(SCRIPTS_DIR, "assemble_remote.py")
SYNC_PINS = os.path.join(SCRIPTS_DIR, "sync_pins.py")
FIXTURES = os.path.join(SCRIPTS_DIR, "tests", "fixtures")
UPSTREAM_DEMO = os.path.join(FIXTURES, "upstream-demo")
UPSTREAM_DEMO_REMOTE = os.path.join(UPSTREAM_DEMO, "remote", "upstream-Dockerfile")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(SCRIPTS_DIR)))  # repo root

TASKFILE = os.path.join(ROOT, ".taskfiles", "images", "Taskfile.dist.yaml")
# Mirror of the upstream-detection one-liner in .taskfiles/images/Taskfile.dist.yaml images:build.
TASK_BUILD_DETECT = 'import sys,yaml; meta=yaml.safe_load(open(sys.argv[1])) or {}; build=meta.get("build") or {}; sys.exit(0 if build.get("upstream") else 1)'

# Live upstream test target (env-gated): small, stable public Dockerfile at a pinned commit.
LIVE_REPO = "pypiserver/pypiserver"
LIVE_COMMIT = "066bc8b39ae9dd8890302f10e5e0c62b07489419"
LIVE_DOCKERFILE = "Dockerfile"
LIVE_IMAGE_YAML = """---
app: live-demo
base: false
build:
  type: dockerfile
  context: .
  platforms:
    - linux/amd64
  upstream:
    repository: https://github.com/pypiserver/pypiserver
    ref: main
    commit: 066bc8b39ae9dd8890302f10e5e0c62b07489419
    dockerfile: Dockerfile
    dockerfileSha256: {sha}
version:
  pinned: "0.0.0"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""

# Mirror of the git-refs customManager regexes in .renovate/customManagers.json5
# (JS/RE2 flavor); test_renovate_git_refs_manager asserts the two stay in sync.
GIT_REFS_JS_PATTERN = (
    r"(?m)^[ \t]*upstream:[ \t]*(?:#[^\n]*)?\n"
    r"[ \t]*repository:[ \t]*https://github\.com/(?<depName>[\w.-]+(?:/[\w.-]+)+)"
    r"[ \t]*(?:#[^\n]*)?\n"
    r"[ \t]*ref:[ \t]*(?<ref>[\w./+-]+)"
    r"[ \t]*(?:#[^\n]*)?\n"
    r"[ \t]*commit:[ \t]*(?<currentDigest>[a-f0-9]{40})\b"
)
GIT_REFS_FILE_PATTERN = r"(^|/)images?(/[^/]+)?/image\.yaml$"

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

# Annotation form from docs/images.md: the pinned path with a Renovate comment line above it.
ANNOTATED_YAML = """---
app: annotated
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
version:
  # renovate: datasource=github-releases depName=owner/repo
  pinned: "1.2.3"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""


# Bazel lane definition (ADR-0009 decision 3): build.target is a Bazel label, no Dockerfile.
BAZEL_YAML = """---
app: bazeldemo
base: false
build:
  type: bazel
  target: //images/bazeldemo:bazeldemo
  platforms:
    - linux/amd64
    - linux/arm64
version:
  pinned: "1.0.0"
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
    annotated = os.path.join(root, "images/annotated")
    write(os.path.join(annotated, "image.yaml"), ANNOTATED_YAML)
    write(os.path.join(annotated, "Dockerfile"), "FROM scratch\n")
    bazeldemo = os.path.join(root, "images/bazeldemo")
    write(os.path.join(bazeldemo, "image.yaml"), BAZEL_YAML)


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
    check("prepare: expected image names", set(images) == {"alpha", "annotated", "baseimg", "baseimg-beta", "gamma-tool", "bazeldemo"}, sorted(images))
    check("prepare: stable channel publishes as <app>", "baseimg" in images and "baseimg-beta" in images)
    check("prepare: script version resolved", images["baseimg"]["version"] == "9.9.9", images["baseimg"])
    check("prepare: pkgver resolved", images["baseimg"]["pkgver"] == "7", images["baseimg"])
    check("prepare: pinned version kept", images["alpha"]["version"] == "1.2.3")
    check("prepare: annotated pinned version kept", images["annotated"]["version"] == "1.2.3")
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


def test_bazel_lane(root):
    result = run([sys.executable, VALIDATE, root])
    check("validate: bazel definition passes", result.returncode == 0, result.stderr.decode())
    result = run([sys.executable, PREPARE, "--root", root, "--apps", "all"])
    check("prepare: bazel lane exits 0", result.returncode == 0, result.stderr.decode())
    if result.returncode != 0:
        return
    matrices = json.loads(result.stdout.decode())
    bazel = {i["name"]: i for i in matrices["bazelImages"]}
    check("prepare: bazel image in bazelImages", set(bazel) == {"bazeldemo"}, sorted(bazel))
    check("prepare: bazel target passthrough", bazel["bazeldemo"]["target"] == "//images/bazeldemo:bazeldemo")
    check("prepare: bazel build_type passthrough", bazel["bazeldemo"]["build_type"] == "bazel")
    check("prepare: bazel keeps rolling + version tags", bazel["bazeldemo"]["tags"] == ["rolling", "1.0.0"])
    check("prepare: bazel keeps platform list", bazel["bazeldemo"]["platforms"] == ["linux/amd64", "linux/arm64"])
    check("prepare: bazel images leave the per-platform matrix", not any(p["name"] == "bazeldemo" for p in matrices["imagePlatforms"]))
    check("prepare: dockerfile images keep build_type", all(i["build_type"] == "dockerfile" for i in matrices["images"] if i["name"] != "bazeldemo"))


def test_validate_bazel_failures(root, tmp):
    bad = os.path.join(tmp, "bazelbad")
    os.makedirs(os.path.join(bad, "images/nobazel"))
    write(os.path.join(bad, "images/nobazel", "image.yaml"), """---
app: nobazel
base: false
build:
  type: bazel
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
    result = run([sys.executable, VALIDATE, bad])
    check("validate: rejects bazel without target", result.returncode == 1 and b"build.target is required" in result.stderr, result.stderr.decode())
    bad2 = os.path.join(tmp, "bazelup")
    os.makedirs(os.path.join(bad2, "images/upbazel"))
    write(os.path.join(bad2, "images/upbazel", "image.yaml"), """---
app: upbazel
base: false
build:
  type: bazel
  target: //images/upbazel:upbazel
  platforms:
    - linux/amd64
  upstream:
    repository: https://github.com/owner/repo
    ref: main
    commit: 0000000000000000000000000000000000000000
    dockerfile: Dockerfile
    dockerfileSha256: 0000000000000000000000000000000000000000000000000000000000000000
version:
  pinned: "1.0.0"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
""")
    result = run([sys.executable, VALIDATE, bad2])
    check("validate: rejects bazel with upstream", result.returncode == 1 and b"build.upstream requires build.type dockerfile" in result.stderr, result.stderr.decode())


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


def read_text(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def remote_sha():
    # Real sha256 of the fixture's simulated upstream Dockerfile content.
    return hashlib.sha256(read_bytes(UPSTREAM_DEMO_REMOTE)).hexdigest()


def fixture_copy(tmp, name):
    dest = os.path.join(tmp, name)
    shutil.copytree(UPSTREAM_DEMO, dest)
    return dest


def edit_yaml(image_dir, old, new):
    path = os.path.join(image_dir, "image.yaml")
    text = read_text(path)
    assert old in text, f"fixture drift: {old!r} not in image.yaml"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace(old, new, 1))


def test_fixture_self_consistency():
    # The fixture pin must equal the real sha256 of the simulated remote file.
    pinned = re.search(r"dockerfileSha256: ([a-f0-9]{64})", read_text(os.path.join(UPSTREAM_DEMO, "image.yaml")))
    check("fixture: pin matches simulated remote content",
          pinned is not None and pinned.group(1) == remote_sha(),
          f"pinned={pinned.group(1) if pinned else None} actual={remote_sha()}")


def test_assemble_ok(tmp):
    image_dir = fixture_copy(tmp, "assemble-ok")
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: exit 0 on hash match", result.returncode == 0, output)
    assembled = read_text(os.path.join(image_dir, ".build", "Dockerfile"))
    check("assemble: patch applied in order", "patched-marker" in assembled and "upstream-marker" not in assembled, assembled)
    check("assemble: local append stage applied", "local-append-marker" in assembled, assembled)
    check("assemble: summary names upstream repo@commit",
          "fixture-owner/fixture-repo@0123456789abcdef0123456789abcdef01234567" in result.stdout.decode(),
          result.stdout.decode())
    check("assemble: summary reports sha256 verified", f"sha256 verified: {remote_sha()}" in result.stdout.decode(), result.stdout.decode())


def test_assemble_hash_mismatch(tmp):
    image_dir = fixture_copy(tmp, "assemble-mismatch")
    wrong = "c" * 64
    assert wrong != remote_sha()
    edit_yaml(image_dir, f"dockerfileSha256: {remote_sha()}", f"dockerfileSha256: {wrong}")
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: hash mismatch aborts (fail-closed)", result.returncode != 0, output)
    check("assemble: mismatch message names both hashes", wrong in output and remote_sha() in output, output)


def test_assemble_patch_failure(tmp):
    image_dir = fixture_copy(tmp, "assemble-badpatch")
    patch_path = os.path.join(image_dir, "patches", "01_demo.patch")
    text = read_text(patch_path)
    assert "-RUN echo upstream-marker" in text
    with open(patch_path, "w", encoding="utf-8") as handle:
        handle.write(text.replace("-RUN echo upstream-marker", "-RUN echo nope", 1))
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: patch context mismatch aborts", result.returncode != 0 and "01_demo.patch" in output, output)


def test_assemble_guards(tmp):
    cases = {
        "dockerfile path traversal": (("    dockerfile: Dockerfile\n", "    dockerfile: ../escape\n"), "safe relative path"),
        "patch path traversal": (("      - patches/01_demo.patch", "      - ../escape.patch"), "safe relative path"),
        "non-github repository": (("https://github.com/fixture-owner", "https://gitlab.com/fixture-owner"), "github.com"),
        "malformed sha256": ((f"dockerfileSha256: {remote_sha()}", "dockerfileSha256: not-a-hash"), "64-hex"),
    }
    for label, ((old, new), expected) in cases.items():
        image_dir = fixture_copy(tmp, "guard-" + label.replace(" ", "-"))
        edit_yaml(image_dir, old, new)
        result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
        output = result.stdout.decode() + result.stderr.decode()
        check(f"assemble: rejects {label}", result.returncode != 0 and expected in output, output)
    # A commented-out upstream block is not an upstream block.
    image_dir = fixture_copy(tmp, "guard-commented")
    text = read_text(os.path.join(image_dir, "image.yaml"))
    start = text.index("  upstream:\n")
    end = text.index("version:\n")
    commented = "".join("# " + line if line.strip() else line for line in text[start:end].splitlines(keepends=True))
    with open(os.path.join(image_dir, "image.yaml"), "w", encoding="utf-8") as handle:
        handle.write(text[:start] + commented + text[end:])
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: rejects commented-out upstream block", result.returncode != 0 and "no build.upstream block" in output, output)


def test_assemble_check_mode(tmp):
    image_dir = fixture_copy(tmp, "assemble-check")
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--check", "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: --check exits 0 when in sync", result.returncode == 0 and "assemble-check: OK" in output, output)
    check("assemble: --check still writes the assembled file", os.path.isfile(os.path.join(image_dir, ".build", "Dockerfile")), output)
    edit_yaml(image_dir, f"dockerfileSha256: {remote_sha()}", f"dockerfileSha256: {'e' * 64}")
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--check", "--fetch-override", UPSTREAM_DEMO_REMOTE])
    check("assemble: --check fails closed on drift", result.returncode != 0, result.stdout.decode() + result.stderr.decode())


def test_assemble_out(tmp):
    image_dir = fixture_copy(tmp, "assemble-out")
    out = os.path.join(tmp, "custom-Dockerfile")
    result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--out", out, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    check("assemble: --out writes the custom path",
          result.returncode == 0 and os.path.isfile(out) and "patched-marker" in read_text(out),
          result.stdout.decode() + result.stderr.decode())


def test_sync_zero_upstream(root):
    # The shared fixture repo has no upstream blocks: a no-op everywhere.
    result = run([sys.executable, SYNC_PINS, "--root", root, "--check"])
    check("sync: zero upstream repos exit 0 (--check)", result.returncode == 0, result.stdout.decode() + result.stderr.decode())
    check("sync: zero upstream repos report no-op", b"nothing to do" in result.stdout, result.stdout.decode())
    result = run([sys.executable, SYNC_PINS, "--root", root])
    check("sync: zero upstream repos exit 0 (write)", result.returncode == 0, result.stdout.decode() + result.stderr.decode())


def test_sync_pins(tmp):
    repo = os.path.join(tmp, "sync-repo")
    os.makedirs(os.path.join(repo, "images"))
    shutil.copytree(UPSTREAM_DEMO, os.path.join(repo, "images", "upstream-demo"))
    image_yaml = os.path.join(repo, "images", "upstream-demo", "image.yaml")
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--check", "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: correct pin reports no drift", result.returncode == 0 and "IN SYNC" in output, output)
    # Wrong pin: drift detected by --check, refreshed by write mode.
    wrong = "d" * 64
    assert wrong != remote_sha()
    original = read_text(image_yaml)
    with open(image_yaml, "w", encoding="utf-8") as handle:
        handle.write(original.replace(f"dockerfileSha256: {remote_sha()}", f"dockerfileSha256: {wrong}", 1))
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--check", "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: wrong pin detected as drift", result.returncode == 1 and "DRIFT" in output and wrong in output and remote_sha() in output, output)
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: write mode refreshes the pin", result.returncode == 0 and "UPDATE" in output, output)
    after = read_text(image_yaml)
    check("sync: rewrite preserves surrounding YAML",
          after == original.replace(f"dockerfileSha256: {wrong}", f"dockerfileSha256: {remote_sha()}", 1),
          after)
    # Machine-readable mode.
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--check", "--json", "--fetch-override", UPSTREAM_DEMO_REMOTE])
    try:
        data = json.loads(result.stdout.decode())
    except json.JSONDecodeError:
        data = None
    check("sync: --json emits machine output",
          result.returncode == 0 and isinstance(data, dict) and data.get("drift") is False and len(data.get("images", [])) == 1,
          result.stdout.decode())
    check("sync: --json reports matching pins",
          data is not None and data["images"][0]["pinned"] == data["images"][0]["actual"],
          data)


def test_validate_optional_dockerfile(root, tmp):
    # upstream image without build.dockerfile and without a Dockerfile file: valid (zero local stages)
    ok = os.path.join(tmp, "opt-dockerfile-ok")
    shutil.copytree(root, ok)
    alpha = os.path.join(ok, "kube/deploy/apps/alpha/image")
    text = UPSTREAM_BASE.format(patch="patches/01_x.patch").replace("\n  dockerfile: Dockerfile\n", "\n", 1)
    write(os.path.join(alpha, "image.yaml"), text)
    write(os.path.join(alpha, "patches/01_x.patch"), "dummy patch\n")
    os.remove(os.path.join(alpha, "Dockerfile"))
    result = run([sys.executable, VALIDATE, ok])
    check("validate: upstream image without build.dockerfile is valid", result.returncode == 0, result.stdout.decode() + result.stderr.decode())
    # plain image without build.dockerfile but with a Dockerfile file: valid (defaults to Dockerfile)
    defaulted = os.path.join(tmp, "opt-dockerfile-default")
    shutil.copytree(root, defaulted)
    gamma = os.path.join(defaulted, "kube/deploy/apps/gamma/image/gamma-tool")
    write(os.path.join(gamma, "image.yaml"), GAMMA_YAML.replace("\n  dockerfile: Dockerfile\n", "\n", 1))
    result = run([sys.executable, VALIDATE, defaulted])
    check("validate: absent dockerfile defaults to existing Dockerfile", result.returncode == 0, result.stdout.decode() + result.stderr.decode())
    # plain image without build.dockerfile and without a Dockerfile file: error
    bad = os.path.join(tmp, "opt-dockerfile-bad")
    shutil.copytree(root, bad)
    gamma_bad = os.path.join(bad, "kube/deploy/apps/gamma/image/gamma-tool")
    write(os.path.join(gamma_bad, "image.yaml"), GAMMA_YAML.replace("\n  dockerfile: Dockerfile\n", "\n", 1))
    os.remove(os.path.join(gamma_bad, "Dockerfile"))
    result = run([sys.executable, VALIDATE, bad])
    output = result.stdout.decode() + result.stderr.decode()
    check("validate: plain image without dockerfile errors", result.returncode == 1 and "build.dockerfile is required" in output, output)


def test_validate_duplicate_sha(root, tmp):
    broken = os.path.join(tmp, "dup-sha")
    shutil.copytree(root, broken)
    alpha = os.path.join(broken, "kube/deploy/apps/alpha/image")
    write(os.path.join(alpha, "image.yaml"), UPSTREAM_BASE.format(patch="patches/01_x.patch"))
    write(os.path.join(alpha, "patches/01_x.patch"), "dummy patch\n")
    path = os.path.join(alpha, "image.yaml")
    sha_line = "    dockerfileSha256: " + "b" * 64 + " # 64-hex placeholder"
    assert sha_line in read_text(path), "fixture drift: sha line not found"
    # duplicate active key: PyYAML would resolve last-wins before any field check
    text = read_text(path)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace(sha_line, sha_line + "\n    dockerfileSha256: " + "c" * 64, 1))
    result = run([sys.executable, VALIDATE, broken])
    output = result.stdout.decode() + result.stderr.decode()
    check("validate: rejects duplicate dockerfileSha256 keys", result.returncode == 1 and "dockerfileSha256 appears 2 times" in output, output)
    # a commented-out duplicate stays inert
    text = read_text(path)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace("\n    dockerfileSha256: " + "c" * 64, "\n    # dockerfileSha256: " + "c" * 64, 1))
    result = run([sys.executable, VALIDATE, broken])
    check("validate: commented duplicate dockerfileSha256 stays inert", result.returncode == 0, result.stdout.decode() + result.stderr.decode())


def test_validate_unparseable(root, tmp):
    # a malformed image.yaml must report cleanly, never crash the validator
    broken = os.path.join(tmp, "unparseable")
    shutil.copytree(root, broken)
    with open(os.path.join(broken, "kube/deploy/apps/alpha/image/image.yaml"), "w", encoding="utf-8") as handle:
        handle.write("app: [unclosed\n")
    result = run([sys.executable, VALIDATE, broken])
    output = result.stdout.decode() + result.stderr.decode()
    check("validate: unparseable image.yaml reports cleanly",
          result.returncode == 1 and "cannot parse YAML" in output and "Traceback" not in output,
          output)


def test_assemble_append_guard(tmp):
    anchor = "  dockerfile: Dockerfile # local append-stage file (ADR-0010 build.dockerfile)"
    cases = {
        "traversal": ("  dockerfile: ../escape #", "safe relative path"),
        "hidden segment": ("  dockerfile: .hidden/Dockerfile #", "safe relative path"),
        "absolute": ("  dockerfile: /etc/passwd #", "safe relative path"),
        "missing file": ("  dockerfile: Missing #", "does not exist"),
    }
    for label, (new, expected) in cases.items():
        image_dir = fixture_copy(tmp, "append-" + label.replace(" ", "-"))
        edit_yaml(image_dir, anchor, new)
        result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir, "--fetch-override", UPSTREAM_DEMO_REMOTE])
        output = result.stdout.decode() + result.stderr.decode()
        check(f"assemble: rejects unsafe build.dockerfile ({label})", result.returncode != 0 and expected in output, output)
    # absent build.dockerfile: zero local stages, assembly still succeeds
    absent = fixture_copy(tmp, "append-absent")
    edit_yaml(absent, anchor + "\n", "")
    result = run([sys.executable, ASSEMBLE, "--image-dir", absent, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: absent build.dockerfile means zero local stages",
          result.returncode == 0 and "local append stage: no" in output and "local-append-marker" not in read_text(os.path.join(absent, ".build", "Dockerfile")),
          output)


def test_assemble_root_malformed(tmp):
    repo = os.path.join(tmp, "root-malformed")
    os.makedirs(os.path.join(repo, "images", "broken"))
    write(os.path.join(repo, "images", "broken", "image.yaml"), "app: [unclosed\n")
    result = run([sys.executable, ASSEMBLE, "--root", repo, "--app", "anything"])
    output = result.stdout.decode() + result.stderr.decode()
    check("assemble: --root malformed YAML fails cleanly",
          result.returncode == 1 and "cannot parse" in output and "Traceback" not in output,
          output)


def test_sync_missing_root(tmp):
    result = run([sys.executable, SYNC_PINS, "--root", os.path.join(tmp, "does-not-exist"), "--check"])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: missing root fails loudly", result.returncode != 0 and "does not exist" in output, output)


def test_sync_atomic(tmp):
    # A mid-set rewrite failure must leave zero files modified (atomic refresh).
    repo = os.path.join(tmp, "sync-atomic")
    os.makedirs(os.path.join(repo, "images"))
    for name in ("img-a", "img-b"):
        shutil.copytree(UPSTREAM_DEMO, os.path.join(repo, "images", name))
    sha_line = f"dockerfileSha256: {remote_sha()}"
    wrong = "d" * 64
    for name in ("img-a", "img-b"):
        path = os.path.join(repo, "images", name, "image.yaml")
        text = read_text(path)
        assert sha_line in text, f"fixture drift: {sha_line!r} not in {name}"
        text = text.replace(sha_line, f"dockerfileSha256: {wrong}", 1)
        if name == "img-b":
            # a duplicate sha line makes this file's rewrite unvalidatable
            text = text.replace(f"dockerfileSha256: {wrong}", f"dockerfileSha256: {wrong}\n    dockerfileSha256: {'e' * 64}", 1)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
    before = {name: read_text(os.path.join(repo, "images", name, "image.yaml")) for name in ("img-a", "img-b")}
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: ambiguous rewrite fails the whole set", result.returncode == 2, output)
    check("sync: failed set prints no UPDATE lines", "UPDATE" not in output, output)
    after = {name: read_text(os.path.join(repo, "images", name, "image.yaml")) for name in ("img-a", "img-b")}
    check("sync: failure leaves zero files modified", after == before, after)
    check("sync: no temp files left behind",
          not any(f.endswith(".sync-tmp") for name in ("img-a", "img-b") for f in os.listdir(os.path.join(repo, "images", name))),
          output)


def test_taskfile_build(tmp, root):
    taskfile = read_text(TASKFILE)
    check("taskfile: images:build assembles upstream images",
          "assemble_remote.py --image-dir" in taskfile and '"${APP}/.build/Dockerfile"' in taskfile, taskfile)
    check("taskfile: images:build keeps the local Dockerfile default", 'FILE="${APP}/Dockerfile"' in taskfile, taskfile)
    check("taskfile: detection one-liner matches the mirror", TASK_BUILD_DETECT in taskfile, taskfile)
    image_dir = fixture_copy(tmp, "task-detect")
    result = run([sys.executable, "-c", TASK_BUILD_DETECT, os.path.join(image_dir, "image.yaml")])
    check("taskfile: upstream detection fires for upstream image", result.returncode == 0, result.stderr.decode())
    result = run([sys.executable, "-c", TASK_BUILD_DETECT, os.path.join(root, "kube/deploy/apps/alpha/image/image.yaml")])
    check("taskfile: upstream detection silent for plain image", result.returncode == 1, result.stderr.decode())


def test_sync_rewritten(tmp):
    # FIX A: --rewritten-out lists exactly the files sync_pins rewrote; the
    # workflow stages them with a targeted add, so bytecode/temp debris never lands in a commit.
    repo = os.path.join(tmp, "rewritten-repo")
    os.makedirs(os.path.join(repo, "images"))
    shutil.copytree(UPSTREAM_DEMO, os.path.join(repo, "images", "upstream-demo"))
    image_yaml = os.path.join(repo, "images", "upstream-demo", "image.yaml")
    text = read_text(image_yaml)
    with open(image_yaml, "w", encoding="utf-8") as handle:
        handle.write(text.replace(f"dockerfileSha256: {remote_sha()}", f"dockerfileSha256: {'f' * 64}", 1))
    # debris that must never be staged by the targeted add
    os.makedirs(os.path.join(repo, ".github", "scripts", "images", "__pycache__"))
    write(os.path.join(repo, ".github", "scripts", "images", "__pycache__", "validate.pyc"), "debris\n")
    write(os.path.join(repo, "images", "upstream-demo", "stale.yaml.sync-tmp"), "debris\n")  # not the rewritten file's temp path, which sync consumes
    out = os.path.join(tmp, "rewritten.txt")
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--rewritten-out", out, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    output = result.stdout.decode() + result.stderr.decode()
    check("sync: --rewritten-out run exits 0", result.returncode == 0, output)
    check("sync: --rewritten-out lists exactly the rewritten file", read_text(out) == "images/upstream-demo/image.yaml\n", read_text(out))
    check("sync: UPDATE reported after the write succeeds", "UPDATE images/upstream-demo/image.yaml" in output, output)
    # simulate the workflow push step: mapfile + targeted add, then inspect git status
    subprocess.run(["git", "init", "-q", "-b", "main"], capture_output=True, cwd=repo)
    # mirrors the workflow's mapfile+git add; while-read keeps this compatible with bash 3.2
    add = subprocess.run(
        ["bash", "-c", 'FILES=(); while IFS= read -r line; do FILES+=("$line"); done < "$1"; if (( ${#FILES[@]} > 0 )); then git add -- "${FILES[@]}"; fi', "bash", out],
        capture_output=True, cwd=repo,
    )
    check("sync: targeted-add simulation exits 0", add.returncode == 0, add.stderr.decode())
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], capture_output=True, cwd=repo).stdout.decode()
    staged = [line for line in status.splitlines() if not line.startswith("??")]
    check("sync: targeted add stages only the rewritten image.yaml", staged == ["A  images/upstream-demo/image.yaml"], status)
    check("sync: bytecode/temp debris stays untracked",
          any("__pycache__" in line for line in status.splitlines()) and any(".sync-tmp" in line for line in status.splitlines()),
          status)
    # no drift: the rewritten list is empty
    out2 = os.path.join(tmp, "rewritten2.txt")
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--rewritten-out", out2, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    check("sync: --rewritten-out empty when no drift",
          result.returncode == 0 and os.path.isfile(out2) and read_text(out2) == "",
          result.stdout.decode() + result.stderr.decode())
    # usage guard: the flag is write-mode only
    result = run([sys.executable, SYNC_PINS, "--root", repo, "--check", "--rewritten-out", out2, "--fetch-override", UPSTREAM_DEMO_REMOTE])
    check("sync: --rewritten-out requires write mode", result.returncode == 2, result.stdout.decode() + result.stderr.decode())


def test_live_upstream():
    # Env-gated live test against a real pinned upstream (network permitting).
    if os.environ.get("IMAGE_LIVE_TEST") != "1":
        print("SKIP: live upstream test (set IMAGE_LIVE_TEST=1 to run)")
        return
    sys.path.insert(0, SCRIPTS_DIR)
    import upstream_fetch as upstream
    owner, repo = upstream.parse_repository(f"https://github.com/{LIVE_REPO}")
    try:
        data = upstream.fetch_raw(owner, repo, LIVE_COMMIT, LIVE_DOCKERFILE)
    except upstream.UpstreamError as exc:
        print(f"SKIP: live upstream fetch failed: {exc}")
        return
    actual = upstream.sha256_hex(data)
    check("live: real content hashes to 64-hex", len(actual) == 64 and all(c in "0123456789abcdef" for c in actual), actual)
    tmp = tempfile.mkdtemp(prefix="images-live-")
    try:
        image_dir = os.path.join(tmp, "images", "live-demo")
        os.makedirs(image_dir)
        write(os.path.join(image_dir, "image.yaml"), LIVE_IMAGE_YAML.format(sha=actual))
        result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir])
        output = result.stdout.decode() + result.stderr.decode()
        check("live: assemble succeeds with the correct pin", result.returncode == 0, output)
        assembled_path = os.path.join(image_dir, ".build", "Dockerfile")
        check("live: assembled file equals upstream bytes",
              os.path.isfile(assembled_path) and read_bytes(assembled_path) == data,
              output)
        result = run([sys.executable, SYNC_PINS, "--root", tmp, "--check"])
        check("live: sync_pins --check reports no drift", result.returncode == 0, result.stdout.decode() + result.stderr.decode())
        # A wrong pin must fail closed.
        wrong = "e" * 64
        assert wrong != actual
        with open(os.path.join(image_dir, "image.yaml"), "w", encoding="utf-8") as handle:
            handle.write(read_text(os.path.join(image_dir, "image.yaml")).replace(actual, wrong, 1))
        result = run([sys.executable, ASSEMBLE, "--image-dir", image_dir])
        check("live: wrong sha256 fails closed", result.returncode != 0, result.stdout.decode() + result.stderr.decode())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_renovate_git_refs_manager():
    """Offline checks for the git-refs customManager regexes mirrored above (HLT-2, ADR-0011)."""
    # Drift guard: .renovate/customManagers.json5 must contain the mirrored regexes verbatim (JSON5-escaped).
    config_path = os.path.join(ROOT, ".renovate", "customManagers.json5")
    with open(config_path, "r", encoding="utf-8") as handle:
        config_text = handle.read()
    check("renovate: config contains mirrored matchStrings regex", GIT_REFS_JS_PATTERN.replace("\\", "\\\\") in config_text)
    check("renovate: config contains mirrored file pattern", GIT_REFS_FILE_PATTERN.replace("\\", "\\\\") in config_text)
    # Python mirror of the JS regex: (?<name> becomes (?P<name>); re.ASCII keeps \w ASCII-only like RE2.
    pattern = re.compile(GIT_REFS_JS_PATTERN.replace("(?<", "(?P<"), re.ASCII)
    file_pattern = re.compile(GIT_REFS_FILE_PATTERN, re.ASCII)
    sha = "a" * 40
    valid_block = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        f"    commit: {sha}\n"
        "    dockerfile: Dockerfile\n"
    )
    match = pattern.search(valid_block)
    check("renovate: valid upstream block matches", match is not None)
    if match:
        check("renovate: depName captured", match.group("depName") == "owner/repo", match.group("depName"))
        check("renovate: ref captured", match.group("ref") == "main", match.group("ref"))
        check("renovate: commit captured", match.group("currentDigest") == sha, match.group("currentDigest"))
    trailing_comments = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo # note\n"
        "    ref: main # note\n"
        f"    commit: {sha} # 40-hex\n"
    )
    check("renovate: trailing comments tolerated", pattern.search(trailing_comments) is not None)
    missing_commit = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        "    dockerfile: Dockerfile\n"
    )
    check("renovate: missing commit does not match", pattern.search(missing_commit) is None)
    short_sha = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        f"    commit: {'a' * 39}\n"
    )
    check("renovate: short sha does not match", pattern.search(short_sha) is None)
    long_sha = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        f"    commit: {'a' * 41}\n"
    )
    check("renovate: 41-hex sha does not match", pattern.search(long_sha) is None)
    prefixed_key = (
        "build:\n"
        "  auto-upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        f"    commit: {sha}\n"
    )
    check("renovate: key ending in upstream does not match", pattern.search(prefixed_key) is None)
    bad_sha = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        "    ref: main\n"
        f"    commit: {'g' * 40}\n"
    )
    check("renovate: non-hex sha does not match", pattern.search(bad_sha) is None)
    missing_ref = (
        "build:\n"
        "  upstream:\n"
        "    repository: https://github.com/owner/repo\n"
        f"    commit: {sha}\n"
    )
    check("renovate: missing ref does not match", pattern.search(missing_ref) is None)
    commented_out = (
        "build:\n"
        "  # upstream:\n"
        "  #   repository: https://github.com/owner/repo\n"
        "  #   ref: main\n"
        f"  #   commit: {sha}\n"
    )
    check("renovate: commented-out block does not match", pattern.search(commented_out) is None)
    for rel in (
        "kube/deploy/apps/cinny/image/image.yaml",
        "kube/deploy/apps/media/navidrome/image/musepack/image.yaml",
        "images/caddy-distroless-base/image.yaml",
    ):
        check(f"renovate: file pattern matches {rel}", file_pattern.search(rel) is not None)
    for rel in (
        "kube/deploy/apps/cinny/app/hr.yaml",
        "kube/deploy/apps/cinny/image/ci/goss.yaml",
        "images/caddy-distroless-base/Dockerfile",
        "images/README.md",
        "docs/images.md",
        ".github/scripts/images/tests/fixtures/upstream-demo/image.yaml", # fixture, never Renovate-managed
    ):
        check(f"renovate: file pattern skips {rel}", file_pattern.search(rel) is None)
    # Every real image definition must be covered by the manager file pattern.
    sys.path.insert(0, SCRIPTS_DIR)
    import validate as validate_module
    discovered = validate_module.discover_images(ROOT)
    check("renovate: real image.yaml files discovered", len(discovered) >= 3, discovered)
    uncovered = [rel for rel in discovered if file_pattern.search(rel) is None]
    check("renovate: all real image.yaml covered", not uncovered, uncovered)
    # Test fixtures live outside discovery paths: they are never scanned or built.
    check("fixture: tests/fixtures excluded from discovery", not any("tests/fixtures" in rel for rel in discovered), discovered)


def test_validate_version_charset(root, tmp):
    # L3: version.pinned charset rejects shell metacharacters and newlines
    cases = {
        "semicolon": '  pinned: "1.2.3;rm -rf /"',
        "backtick": "  pinned: '1.2.3`id`'",
        "newline": '  pinned: "1.2.3\\nrm -rf /"',
    }
    for label, replacement in cases.items():
        broken = os.path.join(tmp, "charset-" + label)
        shutil.copytree(root, broken)
        broken_yaml = os.path.join(broken, "kube/deploy/apps/alpha/image/image.yaml")
        with open(broken_yaml, "r", encoding="utf-8") as handle:
            text = handle.read()
        assert '  pinned: "1.2.3"' in text, "fixture drift: pinned line not in alpha image.yaml"
        with open(broken_yaml, "w", encoding="utf-8") as handle:
            handle.write(text.replace('  pinned: "1.2.3"', replacement, 1))
        result = run([sys.executable, VALIDATE, broken])
        check(f"validate: rejects version charset {label}", result.returncode == 1, result.stdout.decode() + result.stderr.decode())
    # valid charset characters still pass
    good = os.path.join(tmp, "charset-good")
    shutil.copytree(root, good)
    good_yaml = os.path.join(good, "kube/deploy/apps/alpha/image/image.yaml")
    with open(good_yaml, "r", encoding="utf-8") as handle:
        text = handle.read()
    with open(good_yaml, "w", encoding="utf-8") as handle:
        handle.write(text.replace('  pinned: "1.2.3"', '  pinned: "2.0.0-rc1+build.meta~1"', 1))
    result = run([sys.executable, VALIDATE, good])
    check("validate: accepts valid version charset", result.returncode == 0, result.stdout.decode() + result.stderr.decode())


DUPLICATE_UPSTREAM_YAML = """---
app: dupapp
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
    commit: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
    dockerfile: Dockerfile
    dockerfileSha256: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
    commit: cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
version:
  pinned: "1.0.0"
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""


def test_validate_duplicate_upstream_keys(root, tmp):
    # I8: the raw-text duplicate guard covers commit and repository too
    broken = os.path.join(tmp, "dup-upstream")
    shutil.copytree(root, broken)
    image_dir = os.path.join(broken, "images/dupapp")
    write(os.path.join(image_dir, "image.yaml"), DUPLICATE_UPSTREAM_YAML)
    write(os.path.join(image_dir, "Dockerfile"), "FROM scratch\n")
    result = run([sys.executable, VALIDATE, broken])
    check("validate: rejects duplicate upstream commit key", result.returncode == 1 and b"commit appears 2 times" in result.stderr, result.stdout.decode() + result.stderr.decode())
    dup_repo = DUPLICATE_UPSTREAM_YAML.replace("    repository: https://github.com/owner/repo\n", "    repository: https://github.com/owner/repo\n    repository: https://github.com/owner/other\n", 1)
    write(os.path.join(image_dir, "image.yaml"), dup_repo)
    result = run([sys.executable, VALIDATE, broken])
    check("validate: rejects duplicate upstream repository key", result.returncode == 1 and b"repository appears 2 times" in result.stderr, result.stdout.decode() + result.stderr.decode())


def test_upstream_fetch_repo_re():
    # I4: tightened GitHub owner/repo charset
    sys.path.insert(0, SCRIPTS_DIR)
    import upstream_fetch
    re_obj = upstream_fetch.REPO_URL_RE
    valid = [
        ("https://github.com/valid-owner/valid.repo", ("valid-owner", "valid.repo")),
        ("https://github.com/JJGadgets/containers", ("JJGadgets", "containers")),
        ("https://github.com/foo/bar.git", ("foo", "bar")),
        ("https://github.com/foo/my_repo-x.y", ("foo", "my_repo-x.y")),
    ]
    for url, groups in valid:
        match = re_obj.match(url)
        check(f"upstream_fetch: accepts {url}", bool(match) and (match.group(1), match.group(2)) == groups, url)
    invalid = [
        "https://github.com/./x",
        "https://github.com/foo/.",
        "https://github.com/foo/..",
        "https://github.com/foo/bar-",
        "https://github.com/-foo/bar",
        "https://gitlab.com/foo/bar",
    ]
    for url in invalid:
        check(f"upstream_fetch: rejects {url}", re_obj.match(url) is None, url)


FLAKY_IMAGE_YAML = """---
app: flaky
base: false
build:
  type: dockerfile
  dockerfile: Dockerfile
  context: .
  platforms:
    - linux/amd64
version:
  script: ci/latest.sh
channels:
  - name: stable
    stable: true
    tests:
      enabled: false
"""


def test_prepare_strict_fail_closed(root, tmp):
    # L2: unresolvable versions fail closed for named apps and strict runs
    flaky_root = os.path.join(tmp, "flaky-repo")
    shutil.copytree(root, flaky_root)
    image_dir = os.path.join(flaky_root, "images/flaky")
    write(os.path.join(image_dir, "image.yaml"), FLAKY_IMAGE_YAML)
    write(os.path.join(image_dir, "Dockerfile"), "FROM scratch\n")
    write(os.path.join(image_dir, "ci/latest.sh"), "#!/usr/bin/env bash\nprintf ''\n")  # empty output simulates a transient API outage
    result = run([sys.executable, PREPARE, "--root", flaky_root, "--apps", "flaky"])
    check("prepare: named app with empty version fails closed", result.returncode == 1 and b"::error::" in result.stderr and b"flaky" in result.stderr, result.stderr.decode())
    result = run([sys.executable, PREPARE, "--root", flaky_root, "--apps", "all", "--strict"])
    check("prepare: strict all-run with empty version fails closed", result.returncode == 1 and b"::error::" in result.stderr, result.stderr.decode())
    result = run([sys.executable, PREPARE, "--root", flaky_root, "--apps", "all"])
    check("prepare: unnamed rolling run keeps skip behavior", result.returncode == 0 and b"flaky" not in result.stdout, result.stderr.decode())
    matrices = json.loads(result.stdout.decode())
    check("prepare: unnamed rolling run excludes the flaky image", all(i["name"] != "flaky" for i in matrices["images"]), matrices["images"])


def test_prepare_version_charset(root, tmp):
    # L3: resolved versions with shell metacharacters fail closed
    bad_root = os.path.join(tmp, "bad-version-repo")
    shutil.copytree(root, bad_root)
    image_dir = os.path.join(bad_root, "images/badver")
    write(os.path.join(image_dir, "image.yaml"), FLAKY_IMAGE_YAML.replace("app: flaky", "app: badver"))
    write(os.path.join(image_dir, "Dockerfile"), "FROM scratch\n")
    write(os.path.join(image_dir, "ci/latest.sh"), "#!/usr/bin/env bash\nprintf '1.0;rm -rf /'\n")
    result = run([sys.executable, PREPARE, "--root", bad_root, "--apps", "badver"])
    check("prepare: resolved version charset failure fails closed", result.returncode == 1 and b"::error::" in result.stderr and b"invalid characters" in result.stderr, result.stderr.decode())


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
        test_validate_version_charset(root, tmp)
        test_validate_duplicate_upstream_keys(root, tmp)
        test_upstream_fetch_repo_re()
        test_prepare_strict_fail_closed(root, tmp)
        test_prepare_version_charset(root, tmp)
        test_prepare_matrix(root)
        test_prepare_filters(root)
        test_bazel_lane(root)
        test_validate_bazel_failures(root, tmp)
        test_changed_images(root, tmp)
        test_fixture_self_consistency()
        test_validate_optional_dockerfile(root, tmp)
        test_validate_duplicate_sha(root, tmp)
        test_validate_unparseable(root, tmp)
        test_assemble_ok(tmp)
        test_assemble_hash_mismatch(tmp)
        test_assemble_patch_failure(tmp)
        test_assemble_guards(tmp)
        test_assemble_append_guard(tmp)
        test_assemble_check_mode(tmp)
        test_assemble_out(tmp)
        test_assemble_root_malformed(tmp)
        test_sync_zero_upstream(root)
        test_sync_pins(tmp)
        test_sync_missing_root(tmp)
        test_sync_atomic(tmp)
        test_sync_rewritten(tmp)
        test_taskfile_build(tmp, root)
        test_live_upstream()
        test_renovate_git_refs_manager()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed", file=sys.stderr)
        return 1
    print("\nAll checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
