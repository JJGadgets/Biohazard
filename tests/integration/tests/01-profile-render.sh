#!/usr/bin/env bash
# Test 01: the profile renders and declares the expected kinds, names and values.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers
trap test_cleanup EXIT # dump state on failure, then stop the server

render_profile # kustomize build plus tool checks
rendered="$WORK_DIR/rendered.yaml" # the render under test

# Assert one helper that compares a per-document yq select result to an expectation.
assert_yq() {
  local expr="$1" expected="$2" label="$3" actual # yq result
  actual="$(yq eval "$expr" "$rendered")" # select across all documents
  [[ "$actual" == "$expected" ]] || die "$label: got [$actual] want [$expected]" # mismatch
}

# Count how many documents match a kind filter.
count_kind() {
  yq eval "select(.kind == \"$1\") | .kind" "$rendered" | grep -v '^---$' | grep -c . || true # lines equal matches
}

# Every expected kind appears in the render.
for kind in Namespace ConfigMap Service Deployment CiliumNetworkPolicy; do
  count="$(count_kind "$kind")" # count by kind
  ((count >= 1)) || die "no $kind found in the render" # kind missing
done

# Namespaces: canary and integration-system exist.
actual="$(yq eval 'select(.kind == "Namespace") | .metadata.name' "$rendered" | grep -v '^---$' | sort | paste -sd, -)" # namespace names
[[ "$actual" == "canary,integration-system" ]] || die "namespace names: got [$actual]" # mismatch

# Vars ConfigMap carries CLUSTER_NAME=integration.
assert_yq 'select(.kind == "ConfigMap" and .metadata.name == "integration-vars") | .data.CLUSTER_NAME' "integration" "CLUSTER_NAME value"

# Canary Deployment: one replica, catalog image, both probe kinds present.
assert_yq 'select(.kind == "Deployment" and .metadata.name == "canary") | .spec.replicas' "1" "canary replicas"
assert_yq 'select(.kind == "Deployment" and .metadata.name == "canary") | .spec.template.spec.containers[0].image' "registry.k8s.io/e2e-test-images/busybox:1.37.0-1" "canary image"
assert_yq 'select(.kind == "Deployment" and .metadata.name == "canary") | .spec.template.spec.containers[0].readinessProbe.httpGet.port' "8080" "readiness probe port"
assert_yq 'select(.kind == "Deployment" and .metadata.name == "canary") | .spec.template.spec.containers[0].livenessProbe.tcpSocket.port' "8080" "liveness probe port"

# Canary Service: port 80 to targetPort 8080 with a single-label selector.
assert_yq 'select(.kind == "Service" and .metadata.name == "canary") | .spec.ports[0].port' "80" "service port"
assert_yq 'select(.kind == "Service" and .metadata.name == "canary") | .spec.ports[0].targetPort' "8080" "service targetPort"
assert_yq 'select(.kind == "Service" and .metadata.name == "canary") | .spec.selector | keys | join(",")' "app" "service selector keys"

# Exactly two CiliumNetworkPolicies, both namespaced to canary.
(("$(count_kind CiliumNetworkPolicy)" == 2)) || die "expected exactly 2 CiliumNetworkPolicies" # netpol count
actual="$(yq eval 'select(.kind == "CiliumNetworkPolicy") | .metadata.namespace' "$rendered" | grep -v '^---$' | sort -u | paste -sd, -)" # policy namespaces
[[ "$actual" == "canary" ]] || die "netpol namespaces: got [$actual]" # mismatch

# No k8s NetworkPolicy: k8s-ir serves Cilium policies only.
(("$(count_kind NetworkPolicy)" == 0)) || die "k8s NetworkPolicy found; k8s-ir supports Cilium policies only" # wrong kind

log "01-profile-render passed" # success
