#!/usr/bin/env python3
"""App structure conformance check for the Biohazard monorepo.

Canonical rule (AGENTS.md rule 12, .agents/app-deployment.md):
kube/templates/test/ is the canonical structure for new apps, and one part of
that structure is the vars.yaml ExternalSecret pattern. Flux resolves
postBuild.substituteFrom references in the namespace of the *referring*
Kustomization (fluxcd/pkg/kustomize LoadVariables uses the KS object's own
namespace, and SubstituteReference carries no namespace field), so:

  - a Kustomization outside "flux-system" needs a vars.yaml provider that
    creates the biohazard-vars Secret in *that* namespace. The provider may
    live in the app dir (wired into the app's kustomization.yaml), in a
    shared parent dir (e.g. kube/deploy/apps/ai/), or in a sibling _deps
    tree (e.g. kube/deploy/apps/media/_deps/app/).
  - a Kustomization in "flux-system" uses the cluster-wide
    biohazard-vars/biohazard-secrets directly and needs no app-local vars.yaml.
  - a Kustomization labelled substitution.flux.home.arpa/disabled: "true"
    opts out of the global substitution patch and is exempt.

Additionally, an app-local vars.yaml must be wired as an active resource of
the app's kustomization.yaml, otherwise the ExternalSecret is never built.

Stdlib only (Python 3.9+), no cluster access needed. Exits 0 when conformant,
1 with a violation report otherwise.

Usage: check-app-conformance.py [--apps-root PATH]
"""

import os
import re
import sys

FLUX_SYSTEM = "flux-system"
SUBSTITUTION_OPT_OUT_KEY = "substitution.flux.home.arpa/disabled"


def repo_root():
    # .github/scripts/check-app-conformance.py -> repo root
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def clean_value(raw, anchors):
    """Strip inline comment, quotes, anchor definitions, and resolve *aliases."""
    v = raw.strip()
    anchor_def = re.match(r"^&[\w.-]+\s*(.*)$", v)
    if anchor_def:
        return clean_value(anchor_def.group(1), anchors)
    if v.startswith("*"):
        parts = v[1:].split()
        alias = parts[0] if parts else ""
        return clean_value(anchors.get(alias, alias), anchors)
    if v.startswith('"') or v.startswith("\'"):
        quote = v[0]
        end = v.find(quote, 1)
        while end != -1 and end + 1 < len(v) and not v[end + 1].isspace():
            end = v.find(quote, end + 1)
        if end != -1:
            return v[1:end]
        return v.strip(quote)
    hash_idx = v.find(" #")
    if hash_idx != -1:
        v = v[:hash_idx]
    return v.strip()


def collect_anchors(text):
    """File-scoped anchor map: &name value -> cleaned value (first wins)."""
    anchors = {}
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        m = re.search(r"(?:^|:\s)&([\w.-]+)(?:\s+(\S.*))?$", line.rstrip())
        if m:
            name, rest = m.group(1), m.group(2) or ""
            if name not in anchors:
                anchors[name] = clean_value(rest, {})
    return anchors


def split_docs(text):
    docs, current = [], []
    for line in text.splitlines():
        if re.match(r"^---\s*(#.*)?$", line):
            docs.append(current)
            current = []
        else:
            current.append(line)
    docs.append(current)
    return ["\n".join(d) for d in docs]


def doc_kind(doc):
    for line in doc.splitlines():
        if line.strip().startswith("#"):
            continue
        m = re.match(r"^kind:\s*(\S+)\s*$", line)
        if m:
            return clean_value(m.group(1), {})
    return None


def _metadata_field(doc, anchors, field):
    """First top-level metadata.<field> value of a document."""
    in_metadata = False
    child_indent = None
    for raw in doc.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if indent == 0:
            in_metadata = re.match(r"^metadata:\s*$", stripped) is not None
            child_indent = None
            continue
        if in_metadata:
            if child_indent is None:
                child_indent = indent
            if indent == child_indent:
                m = re.match(r"^%s:\s*(.*)$" % re.escape(field), stripped)
                if m:
                    return clean_value(m.group(1), anchors)
    return None


def _spec_path(doc, anchors):
    """First top-level spec.path value of a document."""
    in_spec = False
    child_indent = None
    for raw in doc.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if indent == 0:
            in_spec = re.match(r"^spec:\s*$", stripped) is not None
            child_indent = None
            continue
        if in_spec:
            if child_indent is None:
                child_indent = indent
            if indent == child_indent:
                m = re.match(r"^path:\s*(.*)$", stripped)
                if m:
                    return clean_value(m.group(1), anchors)
    return None


def renders_app_tree(path):
    """True when a KS spec.path renders manifests under kube/deploy/apps/."""
    p = (path or "").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.startswith("kube/deploy/apps/")


def opted_out(doc):
    pattern = re.compile(re.escape(SUBSTITUTION_OPT_OUT_KEY) + r""":\s*["']?true["']?\s*(#.*)?$""")
    for line in doc.splitlines():
        if line.strip().startswith("#"):
            continue
        if pattern.search(line):
            return True
    return False


def kustomization_namespace(app_dir):
    """Top-level 'namespace:' field of the app kustomization.yaml."""
    kust = os.path.join(app_dir, "kustomization.yaml")
    if not os.path.isfile(kust):
        return None
    with open(kust, encoding="utf-8") as fh:
        text = fh.read()
    anchors = collect_anchors(text)
    for raw in text.splitlines():
        if raw.strip().startswith("#"):
            continue
        m = re.match(r"^namespace:\s*(.*)$", raw.rstrip())
        if m:
            return clean_value(m.group(1), anchors)
    return None


def build_provider_map(apps_root):
    """namespace -> list of vars.yaml files providing it (any ExternalSecret doc)."""
    providers = {}
    for dirpath, _dirnames, filenames in os.walk(apps_root):
        if "vars.yaml" not in filenames:
            continue
        path = os.path.join(dirpath, "vars.yaml")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        anchors = collect_anchors(text)
        for doc in split_docs(text):
            if doc_kind(doc) != "ExternalSecret":
                continue
            ns = _metadata_field(doc, anchors, "namespace")
            if ns:
                providers.setdefault(ns, []).append(os.path.relpath(path, apps_root))
    return providers


def wired_in_kustomization(app_dir):
    kust = os.path.join(app_dir, "kustomization.yaml")
    if not os.path.isfile(kust):
        return False
    with open(kust, encoding="utf-8") as fh:
        for raw in fh:
            if raw.strip().startswith("#"):
                continue
            if re.match(r"""^\s*-\s*["']?vars\.yaml["']?\s*(#.*)?$""", raw.rstrip()):
                return True
    return False


def main():
    apps_root = os.path.join(repo_root(), "kube", "deploy", "apps")
    args = sys.argv[1:]
    if args and args[0] == "--apps-root":
        if len(args) < 2:
            print("--apps-root requires a path", file=sys.stderr)
            return 2
        apps_root = args[1]
    if not os.path.isdir(apps_root):
        print("apps root not found: %s" % apps_root, file=sys.stderr)
        return 2

    providers = build_provider_map(apps_root)
    violations = []
    apps_scanned = 0
    external_ks = 0

    for dirpath, _dirnames, filenames in os.walk(apps_root):
        if "ks.yaml" not in filenames:
            continue
        apps_scanned += 1
        rel = os.path.relpath(dirpath, apps_root)
        ks_path = os.path.join(dirpath, "ks.yaml")
        with open(ks_path, encoding="utf-8") as fh:
            text = fh.read()
        anchors = collect_anchors(text)
        fallback_ns = kustomization_namespace(dirpath)

        # app-local vars.yaml must be wired into the app's kustomization.yaml
        if os.path.isfile(os.path.join(dirpath, "vars.yaml")) and not wired_in_kustomization(dirpath):
            violations.append(
                "%s: vars.yaml exists but is not wired as an active resource of kustomization.yaml" % rel
            )

        for doc in split_docs(text):
            if doc_kind(doc) != "Kustomization":
                continue
            # Only Kustomizations rendering the app's own manifests (spec.path
            # under kube/deploy/apps/) are in scope. Core-rendering KSs defined
            # by apps (pguser, volsync, alerts templates) are core-infrastructure
            # concerns and out of scope for the canonical app structure rule.
            if not renders_app_tree(_spec_path(doc, anchors)):
                continue
            ns = _metadata_field(doc, anchors, "namespace") or fallback_ns or FLUX_SYSTEM
            if ns == FLUX_SYSTEM:
                continue
            if opted_out(doc):
                continue
            external_ks += 1
            name = _metadata_field(doc, anchors, "name") or "<unnamed>"
            if ns not in providers:
                violations.append(
                    "%s: Kustomization %r targets namespace %r but no vars.yaml provides biohazard-vars there "
                    "(add one in the app dir, a shared parent dir, or a _deps tree; Flux resolves "
                    "postBuild.substituteFrom in the referring Kustomization's namespace)" % (rel, name, ns)
                )

    if violations:
        print("App structure conformance: %d violation(s)" % len(violations))
        for v in violations:
            print("  FAIL %s" % v)
        print("")
        print("Canonical rule: kube/templates/test is the authoritative structure (AGENTS.md rule 12).")
        return 1

    print(
        "App structure conformance: OK (%d app dirs scanned, %d Kustomizations outside %s all have a vars.yaml provider)"
        % (apps_scanned, external_ks, FLUX_SYSTEM)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
