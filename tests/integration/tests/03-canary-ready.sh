#!/usr/bin/env bash
# Test 03: rootless cluster with the catalog; the canary reaches Ready.
# cilium.io/v2 documents are filtered out: k8s-ir refuses them outside eBPF mode.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers
trap test_cleanup EXIT # dump state on failure, then stop the server

need kubectl # the mock API is exercised through kubectl
ensure_build # the server binary must exist
ensure_catalog # the workload needs the prepared image catalog

server_start "$(network_for_workload)" 1 # rootless by default; K8S_IR_NETWORK overrides

render_profile_apply # render without cilium.io/v2 documents
k apply --validate=false -f "$WORK_DIR/rendered-apply.yaml" # no CRD registry, so skip validation

wait_canary_ready 60 # readyReplicas plus the Pod Ready condition; separate from the Running phase

replicas="$(k -n canary get deployment canary -o jsonpath='{.spec.replicas}')" # desired replicas
[[ "$replicas" == "1" ]] || die "replicas: got [$replicas] want [1]" # single replica

image="$(k -n canary get deployment canary -o jsonpath='{.spec.template.spec.containers[0].image}')" # image reference
[[ "$image" == "registry.k8s.io/e2e-test-images/busybox:1.37.0-1" ]] || die "image: got [$image]" # catalog name check

phase="$(k -n canary get pods -l app=canary -o jsonpath='{.items[0].status.phase}')" # Running phase
[[ "$phase" == "Running" ]] || die "pod phase: got [$phase] want [Running]" # phase check

ready="$(k -n canary get pods -l app=canary -o jsonpath='{.items[0].status.conditions[?(@.type=="Ready")].status}')" # Ready condition
[[ "$ready" == "True" ]] || die "pod Ready: got [$ready] want [True]" # condition check

log "03-canary-ready passed" # success
