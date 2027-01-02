#!/usr/bin/env bash
# Shared helpers for the k8s-ir integration harness; sourced by run.sh and tests.
set -euo pipefail

HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" # directory of this harness
REPO_ROOT="$(cd "$HARNESS_DIR/../.." && pwd)" # repository root
SUBMODULE_DIR="$HARNESS_DIR/k8s-ir" # pinned k8s-ir checkout
PROFILE_DIR="$REPO_ROOT/kube/clusters/integration" # disposable integration profile
K8S_IR_REPO_URL="https://github.com/whazor/k8s-ir" # upstream clone source
# Default pin; the Taskfile and workflow pass K8S_IR_SHA and must match this value.
K8S_IR_PIN="${K8S_IR_SHA:-2af02961782799163252ca3af11028be8e63850c}" # Upstream tag v0.2.0 (2026-12-20).
WORK_DIR="${K8S_IR_WORK:-$REPO_ROOT/.local/k8s-ir-work}" # scratch dir; gitignored
if [[ "$WORK_DIR" != /* ]]; then WORK_DIR="$PWD/$WORK_DIR"; fi # oci:prepare requires absolute paths
LOG_DIR="$WORK_DIR/logs" # server and controller logs
DUMP_DIR="$WORK_DIR/dumps" # failure state dumps
CATALOG_DIR="$WORK_DIR/images" # prepared OCI catalog
SERVER_BIN="$SUBMODULE_DIR/bazel-bin/k8s-ir" # built mock API server
KUBECONFIG_FILE="$WORK_DIR/kubeconfig" # anonymous loopback kubeconfig; never uploaded
SERVER_PID="" # current server process id
SERVER_URL="" # bound loopback URL of the current server
SERVER_SUDO="" # 1 when the server runs under sudo as root
SUDO_WRAPPER_PID="" # pid of the sudo wrapper process, empty in non-sudo mode
SERVER_PIDFILE="$WORK_DIR/server.pid" # root-written pidfile of the server process

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"; } # timestamped log line
die() { log "ERROR: $*"; exit 1; } # fail fast with a message
need() { command -v "$1" >/dev/null 2>&1 || die "required tool not found: $1"; } # tool presence check

# Print a free loopback TCP port by probing candidates; pass start and end.
free_port() {
  local start="$1" end="$2" p # scan range and candidate port
  for p in $(seq "$start" "$end"); do # scan the given range
    if ! (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null; then # refused means free
      echo "$p"
      return 0
    fi
  done
  die "no free port found in range $start-$end" # exhausted range
}

# Assert the submodule (or fallback clone) HEAD equals the pinned SHA.
ensure_pin() {
  if [[ ! -e "$SUBMODULE_DIR/.git" ]]; then # submodule missing or uninitialized
    log "Submodule missing; cloning k8s-ir at the pinned SHA" # clone fallback path
    mkdir -p "$(dirname "$SUBMODULE_DIR")" # parent dir may not exist
    git clone --quiet "$K8S_IR_REPO_URL" "$SUBMODULE_DIR" # clone once to reach any SHA
    git -C "$SUBMODULE_DIR" fetch --quiet origin "$K8S_IR_PIN" # fetch the pinned commit
    git -C "$SUBMODULE_DIR" checkout --quiet "$K8S_IR_PIN" # detach at the pin
  fi
  local head # actual submodule HEAD
  head="$(git -C "$SUBMODULE_DIR" rev-parse HEAD)" # read the checked-out commit
  [[ "$head" == "$K8S_IR_PIN" ]] || die "k8s-ir HEAD $head does not match pin $K8S_IR_PIN" # pin cross-check
  log "k8s-ir pinned at $head" # confirm the pin
}

# Build the server binary with the submodule's own Bazel version.
ensure_build() {
  need bazel # Bazel drives the Nix build; installed outside mise
  command -v nix-instantiate >/dev/null 2>&1 || die "Nix is required for the k8s-ir build" # <nixpkgs> check
  (cd "$SUBMODULE_DIR" && bazel build //:server) # Bazel labels resolve inside the submodule
  [[ -x "$SERVER_BIN" ]] || die "server binary missing after build" # verify the artifact
}

# Prepare the offline image catalog once; reuse it across runs.
ensure_catalog() {
  if [[ -f "$CATALOG_DIR/catalog.json" ]]; then # catalog already prepared
    log "Reusing image catalog at $CATALOG_DIR" # cache hit
    return 0
  fi
  need bazel # Bazel runs the prepare tool
  mkdir -p "$WORK_DIR" # oci:prepare mkdirs only the catalog dir, not its parent
  rm -rf "$CATALOG_DIR" # prepare needs a new absolute path; it fails on existing dirs
  (cd "$SUBMODULE_DIR" && bazel run //tools/oci:prepare -- "$CATALOG_DIR") # materialize pinned amd64 images
  [[ -f "$CATALOG_DIR/catalog.json" ]] || die "catalog preparation failed" # verify the artifact
}

# Return 0 when the invoking user can create userns+netns unprivileged, the
# exact op class k8s-ir network_start needs (userns, then CLONE_NEWNET, bridge).
network_capable() {
  command -v unshare >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1 || return 1 # tools present
  timeout 5 unshare -Urn true >/dev/null 2>&1 # cheap probe, no side effects
}

# Return 0 when the tracked server pid is alive; sudo-aware in sudo mode.
server_alive() {
  [[ -n "$SERVER_PID" ]] || return 1 # nothing tracked
  if [[ "$SERVER_SUDO" == "1" ]]; then # root-owned server process
    sudo -n kill -0 "$SERVER_PID" >/dev/null 2>&1 # kill -0 hits EPERM cross-user
  else
    kill -0 "$SERVER_PID" >/dev/null 2>&1 # ordinary ownership check
  fi
}

# Start a fresh server; arg 1 is the network mode, arg 2 enables the catalog (default on).
# The catalog is network-mode-independent and required for any container command/args.
# Connected modes need unprivileged userns+netns; when that is blocked and
# passwordless sudo exists, the server runs under sudo (K8S_IR_SUDO=0/1 overrides).
server_start() {
  local network="$1" with_images="${2:-1}" # mode and catalog flag
  [[ -x "$SERVER_BIN" ]] || die "server binary not found; run: task integration:build" # fail with guidance
  mkdir -p "$LOG_DIR" "$DUMP_DIR" # log and dump dirs
  local log_file="$LOG_DIR/k8s-ir-$network.log" # per-mode server log
  local env_args=("K8S_IR_NETWORK=$network") # base environment
  if [[ "$with_images" == "1" ]]; then # catalog-backed mode
    [[ -f "$CATALOG_DIR/catalog.json" ]] || ensure_catalog # catalog must exist
    env_args+=("K8S_IR_IMAGES=$CATALOG_DIR") # point the server at the catalog
  fi
  if [[ "$network" == "ebpf" && -n "${K8S_IR_CGROUP:-}" ]]; then # privileged eBPF mode
    env_args+=("K8S_IR_CGROUP=$K8S_IR_CGROUP") # dedicated cgroup subtree
  fi
  # Optional K8S_IR_SERVER_ENV passthrough: extra KEY=VAL pairs for the server process only.
  if [[ -n "${K8S_IR_SERVER_ENV:-}" ]]; then # diagnostics may need env parity with upstream
    local extra_env # split the passthrough on whitespace
    read -r -a extra_env <<<"$K8S_IR_SERVER_ENV"
    env_args+=("${extra_env[@]}") # appended for both launch paths
  fi
  log "Starting k8s-ir in $network mode" # announce
  local use_sudo="${K8S_IR_SUDO:-}" # explicit override wins
  if [[ -z "$use_sudo" && "$network" != "isolated" ]]; then # auto-detect for connected modes
    if ! network_capable && sudo -n true >/dev/null 2>&1; then # unprivileged userns+netns blocked
      use_sudo=1 # run under sudo
      log "unprivileged userns+netns unavailable; running the server under sudo" # one-line notice
    else
      use_sudo=0 # unprivileged path stays the default
    fi
  fi
  use_sudo="${use_sudo:-0}" # default: no sudo
  if [[ "$use_sudo" == "1" ]]; then # sudo launch with pidfile process control
    sudo -n true >/dev/null 2>&1 || die "K8S_IR_SUDO=1 but passwordless sudo is unavailable" # fail with guidance
    SERVER_SUDO=1
    rm -f "$SERVER_PIDFILE" # start from a clean pidfile
    if [[ -d "$CATALOG_DIR" ]]; then sudo -n chown -R root "$CATALOG_DIR"; fi # The root server needs a root-owned catalog.
    # The wrapper writes the server pid (exec keeps it) to the pidfile, then execs.
    # shellcheck disable=SC2024 # the redirect runs in the invoking shell on purpose, so logs stay user-owned
    sudo -n bash -c 'echo "$$" > "$1"; shift; exec env "$@"' k8s-ir-sudo "$SERVER_PIDFILE" "${env_args[@]}" "$SERVER_BIN" >"$log_file" 2>&1 &
    SUDO_WRAPPER_PID=$! # the sudo wrapper process, ours to reap
    local i=0 # pidfile deadline counter
    while [[ ! -s "$SERVER_PIDFILE" ]]; do # wait for the pidfile
      kill -0 "$SUDO_WRAPPER_PID" 2>/dev/null || die "sudo wrapper exited early; see $log_file" # fail fast
      ((i += 1)); ((i < 100)) || die "server pid never published" # 10s cap
      sleep 0.1
    done
    SERVER_PID="$(cat "$SERVER_PIDFILE")" # the root server pid
  else # non-sudo launch, unchanged path
    SERVER_SUDO=0
    env "${env_args[@]}" "$SERVER_BIN" >"$log_file" 2>&1 & # anonymous loopback-only API
    SERVER_PID=$! # remember the process for cleanup
  fi
  local i # read deadline counter
  for i in $(seq 1 300); do # wait up to ~30s for the bind line
    SERVER_URL="$(head -n 1 "$log_file" 2>/dev/null || true)" # first stdout line is the URL
    [[ -n "$SERVER_URL" ]] && break # URL captured
    server_alive || die "server exited early; see $log_file" # fail fast on crash
    sleep 0.1
  done
  [[ -n "$SERVER_URL" ]] || die "server did not publish a URL" # no URL means failure
  wait_readyz # block until the API is healthy
  write_kubeconfig # kubectl talks to this URL
  log "k8s-ir ready at $SERVER_URL (pid $SERVER_PID)" # ready
}

# Poll /readyz until the API reports ok.
wait_readyz() {
  local i # deadline counter
  for i in $(seq 1 300); do # readiness deadline
    if curl -fsS "$SERVER_URL/readyz" >/dev/null 2>&1; then # public health check
      return 0
    fi
    server_alive || die "server died before readyz; see logs" # crash detection
    sleep 0.1
  done
  die "readyz not reached within 30s" # timeout
}

# Write a loopback-only kubeconfig; it holds no credentials and is never uploaded.
write_kubeconfig() {
  cat >"$KUBECONFIG_FILE" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: k8s-ir
    cluster:
      server: $SERVER_URL
contexts:
  - name: k8s-ir
    context:
      cluster: k8s-ir
      user: local
      namespace: default
current-context: k8s-ir
users:
  - name: local
    user: {}
EOF
  chmod 600 "$KUBECONFIG_FILE" # keep it private even though it is anonymous
}

# Stop the running server if any; safe to call repeatedly. In sudo mode the
# kill goes through sudo using the root-written pidfile, so the root server
# is never orphaned.
server_stop() {
  if [[ -n "$SERVER_PID" ]] && server_alive; then # server still alive
    log "Stopping k8s-ir (pid $SERVER_PID)" # announce
    if [[ "$SERVER_SUDO" == "1" ]]; then # root-owned server process
      sudo -n kill "$SERVER_PID" >/dev/null 2>&1 || true # ask it to exit
    else
      kill "$SERVER_PID" >/dev/null 2>&1 || true # ask it to exit
      wait "$SERVER_PID" 2>/dev/null || true # reap the child
    fi
    local i=0 # reap deadline counter
    while ((i < 50)) && server_alive; do # wait up to 5s for exit
      sleep 0.1
      i=$((i + 1))
    done
    if server_alive; then # TERM ignored; escalate
      log "server ignored TERM; sending KILL" # escalate
      if [[ "$SERVER_SUDO" == "1" ]]; then
        sudo -n kill -9 "$SERVER_PID" >/dev/null 2>&1 || true # force the exit
      else
        kill -9 "$SERVER_PID" >/dev/null 2>&1 || true # force the exit
      fi
    fi
  fi
  if [[ -n "$SUDO_WRAPPER_PID" ]] && kill -0 "$SUDO_WRAPPER_PID" 2>/dev/null; then # wrapper cleanup
    kill "$SUDO_WRAPPER_PID" >/dev/null 2>&1 || true # stop the sudo wrapper
  fi
  if [[ -f "$SERVER_PIDFILE" ]]; then # pidfile cleanup
    rm -f "$SERVER_PIDFILE" # remove the root-written pidfile
  fi
  SERVER_PID="" # clear state
  SERVER_URL=""
  SERVER_SUDO=""
  SUDO_WRAPPER_PID=""
}

# kubectl against the current mock API.
k() { kubectl --kubeconfig "$KUBECONFIG_FILE" "$@"; } # thin wrapper for tests

# Render the integration profile to a YAML file.
render_profile() {
  need kustomize # the repo pins kustomize 5.3.0
  need yq # assertions parse YAML with yq
  mkdir -p "$WORK_DIR" # output dir
  kustomize build "$PROFILE_DIR/flux" >"$WORK_DIR/rendered.yaml" # the same render GHA applies
  [[ -s "$WORK_DIR/rendered.yaml" ]] || die "kustomize build produced no output" # verify render
}

# Render the profile for apply; k8s-ir refuses cilium.io/v2 writes outside eBPF mode.
render_profile_apply() {
  render_profile # the full render still contains the CiliumNetworkPolicy pair
  local src="$WORK_DIR/rendered.yaml" dst="$WORK_DIR/rendered-apply.yaml" # input and output
  # The source must carry exactly two cilium.io/v2 documents for the filter check.
  local cnp_count # number of CiliumNetworkPolicy documents
  cnp_count="$(yq eval 'select(.apiVersion == "cilium.io/v2") | .kind' "$src" | grep -c '^CiliumNetworkPolicy$' || true)" # count cilium docs
  [[ "$cnp_count" == "2" ]] || die "expected 2 cilium.io/v2 documents, found $cnp_count" # sanity
  yq eval 'select(.apiVersion != "cilium.io/v2")' "$src" >"$dst" # drop only cilium docs
  # The filter must drop exactly those two documents and no other kinds.
  local src_kinds dst_kinds expected_kinds # kind multisets
  src_kinds="$(yq eval '.kind' "$src" | grep -v '^---$' | sort)" # kinds before filtering
  dst_kinds="$(yq eval '.kind' "$dst" | grep -v '^---$' | sort)" # kinds after filtering
  expected_kinds="$(printf '%s\n' "$src_kinds" | grep -v '^CiliumNetworkPolicy$')" # expected remainder
  [[ "$dst_kinds" == "$expected_kinds" ]] || die "cilium filter dropped unexpected kinds" # integrity
  [[ -s "$dst" ]] || die "filtered render is empty" # non-empty
}

# Workload tests use this network mode; K8S_IR_NETWORK overrides the rootless default.
network_for_workload() { echo "${K8S_IR_NETWORK:-rootless}"; } # override point for VM runs

# Test cleanup: dump API state on failure, then stop the server.
test_cleanup() {
  local status=$? # test exit status
  if ((status != 0)); then
    dump_state || true # keep state for artifacts
    log "Failure detected; artifacts are in $DUMP_DIR" # point at the dumps
  fi
  server_stop # always stop the server
}

# Wait for the canary workload to be ready. k8s-ir Deployments expose the
# Available condition, not a Ready condition, like upstream Kubernetes; the
# Ready condition lives on the Pods. Readiness = Deployment
# .status.readyReplicas == .spec.replicas == 1 AND the canary Pod's Ready
# condition == True (all signals proven present in run-11 dumps).
wait_canary_ready() {
  local timeout="${1:-60}" # deadline in seconds
  local i=0 # poll counter
  local ready_replicas replicas pod_ready # readiness signals
  while ((i < timeout * 10)); do # poll every 100ms
    ready_replicas="$(k -n canary get deployment canary -o jsonpath='{.status.readyReplicas}' 2>/dev/null || true)" # ready count
    replicas="$(k -n canary get deployment canary -o jsonpath='{.spec.replicas}' 2>/dev/null || true)" # desired count
    pod_ready="$(k -n canary get pods -l app=canary -o jsonpath='{.items[0].status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)" # pod condition
    if [[ "$ready_replicas" == "1" && "$replicas" == "1" && "$pod_ready" == "True" ]]; then
      return 0 # workload ready
    fi
    sleep 0.1
    i=$((i + 1))
  done
  k -n canary get deployment canary -o yaml || true # dump for diagnosis
  k -n canary get pods -l app=canary -o yaml || true # dump for diagnosis
  die "canary Deployment did not reach Ready within ${timeout}s" # timeout
}

# Wait for a pod to reach a phase; prints the final phase on success.
wait_pod_phase() {
  local ns="$1" name="$2" phase="$3" timeout="${4:-60}" # pod identity and target
  local i=0 # poll counter
  local current # observed phase
  while ((i < timeout * 10)); do # poll every 100ms
    current="$(k -n "$ns" get pod "$name" -o jsonpath='{.status.phase}' 2>/dev/null || true)" # read phase
    if [[ "$current" == "$phase" ]]; then
      return 0 # phase reached
    fi
    sleep 0.1
    i=$((i + 1))
  done
  k -n "$ns" get pod "$name" -o yaml || true # dump for diagnosis
  die "pod $ns/$name did not reach $phase within ${timeout}s" # timeout
}

# Publish one dump file atomically; the first writer wins so good dumps survive.
publish_dump() {
  local target="$1" source="$2" # final and temp paths
  if [[ -s "$target" ]]; then # a non-empty dump already exists
    rm -f "$source" # first writer wins; drop this temp file
    return 0
  fi
  if [[ -s "$source" ]]; then # only good output is published
    mv "$source" "$target" # publish atomically
  else
    rm -f "$source" # discard empty or failed output
  fi
}

# Dump one API kind to a file; never truncates an existing good dump.
dump_kind() {
  local kind="$1" tmp="$DUMP_DIR/$1.yaml.tmp.$$" # unique temp path
  if k get "$kind" -A -o yaml >"$tmp" 2>/dev/null; then # capture the output
    publish_dump "$DUMP_DIR/$kind.yaml" "$tmp" # publish on success
  else
    rm -f "$tmp" # keep failed output out of the artifacts
  fi
}

# Keep a log tail next to the dumps; never clobbers an existing tail.
dump_log_tail() {
  local file="$1" # log file to tail
  local base # file name without directories
  base="$(basename "$file")" # name for the tail file
  local target="$DUMP_DIR/$base.tail" # tail destination
  local tmp="$target.tmp.$$" # unique temp path
  [[ -s "$target" ]] && return 0 # a tail already exists
  if tail -n 200 "$file" >"$tmp" 2>/dev/null && [[ -s "$tmp" ]]; then # capture output
    mv "$tmp" "$target" # publish good output
  else
    rm -f "$tmp" # discard empty output
  fi
}

# Collect API state and log tails for failure artifacts; never includes kubeconfig or tokens.
dump_state() {
  mkdir -p "$DUMP_DIR" # dump dir
  local kind # resource kinds to dump
  for kind in namespaces deployments services configmaps pods endpoints events ciliumnetworkpolicies; do # safe kind list
    dump_kind "$kind" # best-effort per-kind dump
  done
  dump_kind_nodes # node state
  local f # log file
  for f in "$LOG_DIR"/*.log; do # keep log tails for diagnosis
    [[ -f "$f" ]] || continue
    dump_log_tail "$f" # tail without clobbering good dumps
  done
}

# Dump cluster nodes with the same atomic first-writer-wins rules.
dump_kind_nodes() {
  local tmp="$DUMP_DIR/nodes.yaml.tmp.$$" # unique temp path
  if k get nodes -o yaml >"$tmp" 2>/dev/null; then # capture the output
    publish_dump "$DUMP_DIR/nodes.yaml" "$tmp" # publish on success
  else
    rm -f "$tmp" # keep failed output out of the artifacts
  fi
}

# Verify a downloaded file against an expected sha256.
verify_sha256() {
  local file="$1" expected="$2" actual # computed digest
  if command -v sha256sum >/dev/null 2>&1; then # GNU coreutils
    actual="$(sha256sum "$file" | cut -d' ' -f1)"
  else # macOS and other POSIX hosts
    actual="$(shasum -a 256 "$file" | cut -d' ' -f1)"
  fi
  [[ "$actual" == "$expected" ]] || die "sha256 mismatch for $file" # integrity check
}
