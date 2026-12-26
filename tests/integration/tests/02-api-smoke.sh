#!/usr/bin/env bash
# Test 02: fresh cluster; apply the profile and assert the objects exist.
# cilium.io/v2 documents are filtered out: k8s-ir refuses them outside eBPF mode.
# The catalog needs a connected network mode: the upstream README requires one
# for catalog usage, and build/cluster.py always pairs K8S_IR_IMAGES with
# rootless. isolated works only WITHOUT a catalog, but without it containers
# with command/args are rejected 422 (pkg/apiserver/dispatch.sql), so the
# canary Deployment cannot apply.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers
trap test_cleanup EXIT # dump state on failure, then stop the server

need kubectl # the mock API is exercised through kubectl
ensure_build # the server binary must exist

server_start "$(network_for_workload)" # rootless by default; the catalog requires a connected mode

[[ "$(k get --raw=/readyz)" == "ok" ]] || die "readyz did not answer ok" # health endpoint answers ok
k get node local # the single node is named local

render_profile_apply # render without cilium.io/v2 documents
k apply --validate=false -f "$WORK_DIR/rendered-apply.yaml" # no CRD registry, so skip validation

k get namespace canary # canary namespace exists
k get namespace integration-system # vars namespace exists

value="$(k -n integration-system get configmap integration-vars -o jsonpath='{.data.CLUSTER_NAME}')" # vars value
[[ "$value" == "integration" ]] || die "CLUSTER_NAME: got [$value] want [integration]" # mismatch

k -n canary get deployment canary # workload object exists; readiness is test 03
k -n canary get service canary # Service object exists
k -n canary get configmap canary-www # page content exists

log "02-api-smoke passed" # success
