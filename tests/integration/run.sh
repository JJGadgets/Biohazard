#!/usr/bin/env bash
# Integration harness entrypoint; the same script runs locally and in GitHub Actions.
set -euo pipefail

HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" # harness root
source "$HARNESS_DIR/lib.sh" # shared helpers

TESTS_DIR="$HARNESS_DIR/tests" # numbered test scripts

# Available tests in run order; stretch tests skip by capability guard.
ALL_TESTS=(01-profile-render 02-api-smoke 03-canary-ready 04-service-routing 05-netpol-deny 06-flux-reconcile)

# Tear the server down and dump state on failure before exiting.
# Tests run as child processes: they dump their own state and stop the server,
# so this backstop never re-dumps against a dead API or clobbers good dumps.
cleanup() {
  local status=$? # capture the exit status
  if ((status != 0)); then # any failure keeps artifacts for review
    if compgen -G "$DUMP_DIR/*.yaml" >/dev/null 2>&1; then # child dumps already exist
      log "Keeping existing failure artifacts in $DUMP_DIR" # first writer wins
    else
      dump_state || true # best-effort state capture when no dumps exist
    fi
  fi
  server_stop # always tear the server down
  exit "$status"
}
trap cleanup EXIT

# Ensure the submodule pin before anything else.
ensure_pin # SHA cross-check with a clear failure

mode="${T:-${1:-all}}" # T var or first arg; default runs every test
case "$mode" in
  build) # artifacts only
    ensure_build
    ensure_catalog
    ;;
  shell) # server plus an interactive shell with the kubectl env
    ensure_build
    ensure_catalog
    server_start "${K8S_IR_NETWORK:-rootless}" 1
    export KUBECONFIG="$KUBECONFIG_FILE" # kubectl finds the loopback API
    log "Server is up at $SERVER_URL; opening a shell"
    "${SHELL:-/bin/bash}" -i # child process; the EXIT trap stops the server afterwards
    ;;
  all) # every test in order; each test declares its own tool needs
    rm -rf "$DUMP_DIR" # each session starts with clean failure artifacts
    for t in "${ALL_TESTS[@]}"; do
      bash "$TESTS_DIR/$t.sh"
    done
    ;;
  *) # one named test
    rm -rf "$DUMP_DIR" # each session starts with clean failure artifacts
    found=0
    for t in "${ALL_TESTS[@]}"; do
      [[ "$t" == "$mode" ]] && found=1
    done
    ((found != 0)) || die "unknown test: $mode (choose one of: ${ALL_TESTS[*]}, all, build, shell)"
    bash "$TESTS_DIR/$mode.sh"
    ;;
esac
