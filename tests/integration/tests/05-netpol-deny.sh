#!/usr/bin/env bash
# Test 05: guarded eBPF netpol pair; a labeled client passes, an unlabeled one is denied.
# Upstream tests/cilium guards the full Biohazard netpol matrix; this is a minimal pair only.
# This test runs in eBPF mode, where k8s-ir accepts and enforces cilium.io/v2 writes.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers
trap test_cleanup EXIT # dump state on failure, then stop the server

FIXTURES_DIR="$(dirname "${BASH_SOURCE[0]}")/../fixtures" # manifests not in the profile

if [[ "${K8S_IR_HAVE_EBPF_VM:-0}" != "1" ]]; then # capability guard
  log "SKIP 05-netpol-deny: set K8S_IR_HAVE_EBPF_VM=1 on a dedicated eBPF VM to run this test"
  exit 0 # clean skip
fi

if [[ -z "${K8S_IR_CGROUP:-}" ]]; then # eBPF mode needs a reserved cgroup
  log "SKIP 05-netpol-deny: K8S_IR_CGROUP must name an empty cgroup v2 subtree for eBPF mode"
  exit 0 # clean skip
fi

need kubectl # the mock API is exercised through kubectl
ensure_build # the server binary must exist
ensure_catalog # the workload needs the prepared image catalog

server_start ebpf 1 # eBPF mode is the only mode that enforces Cilium policies

render_profile # the full render includes the CiliumNetworkPolicy pair
k apply --validate=false -f "$WORK_DIR/rendered.yaml" # eBPF mode accepts cilium.io/v2
wait_canary_ready 60 # the backend must be ready before traffic checks

k apply --validate=false -f "$FIXTURES_DIR/netpol-clients.yaml" # labeled and unlabeled clients

wait_pod_phase canary canary-client-allow Succeeded 90 # labeled client is allowed
body="$(k -n canary logs canary-client-allow)" # read the captured output
[[ "$body" == *"integration-canary-ok"* ]] || die "allowed client body missing marker: [$body]" # content check

wait_pod_phase canary canary-client-deny Failed 90 # unlabeled client is denied

log "05-netpol-deny passed" # success
