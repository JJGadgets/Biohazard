#!/usr/bin/env bash
# Test 04: the Service routes to the canary; a bad selector has no endpoints.
# cilium.io/v2 documents are filtered out: k8s-ir refuses them outside eBPF mode.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers
trap test_cleanup EXIT # dump state on failure, then stop the server

FIXTURES_DIR="$(dirname "${BASH_SOURCE[0]}")/../fixtures" # manifests not in the profile

need kubectl # the mock API is exercised through kubectl
ensure_build # the server binary must exist
ensure_catalog # the workload needs the prepared image catalog

server_start "$(network_for_workload)" 1 # rootless by default; K8S_IR_NETWORK overrides

render_profile_apply # render without cilium.io/v2 documents
k apply --validate=false -f "$WORK_DIR/rendered-apply.yaml" # no CRD registry, so skip validation
wait_canary_ready 60 # the backend must be ready before routing

k apply --validate=false -f "$FIXTURES_DIR/routing-client.yaml" # start the client pod
wait_pod_phase canary canary-check Succeeded 90 # wget must succeed

body="$(k -n canary logs canary-check)" # read the captured output
[[ "$body" == *"integration-canary-ok"* ]] || die "routing body missing marker: [$body]" # content check

k apply --validate=false -f "$FIXTURES_DIR/no-endpoint-service.yaml" # negative control
endpoints="$(k -n canary get endpoints canary-negative -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null || true)" # endpoints lookup
[[ -z "$endpoints" ]] || die "negative Service unexpectedly has endpoints: [$endpoints]" # no endpoints

positive="$(k -n canary get endpoints canary -o jsonpath='{.subsets[*].addresses[*].ip}')" # positive control
[[ -n "$positive" ]] || die "canary Service has no endpoints" # endpoints exist

log "04-service-routing passed" # success
