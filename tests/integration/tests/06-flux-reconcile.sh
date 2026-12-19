#!/usr/bin/env bash
# Test 06: guarded Flux reconcile; Kustomization-only, no Helm (upstream gitops pattern).
# The seeded repo excludes cilium.io/v2 documents: k8s-ir refuses them outside eBPF mode.
# The repo is served over loopback http:// because the flux CLI rejects git:// URLs.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh" # shared helpers

if [[ "${K8S_IR_HAVE_FLUX:-0}" != "1" ]]; then # capability guard
  log "SKIP 06-flux-reconcile: set K8S_IR_HAVE_FLUX=1 to run the Flux reconcile test"
  exit 0 # clean skip
fi

FLUX_VERSION="2.10.2" # matches the repo mise pin
FLUX_SHA256="bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544" # upstream pin, linux amd64
CURL_RETRY=(--retry 10 --retry-delay 2) # retry transient download failures
# Controller executable layers match flux install --export v2.10.2 (upstream MODULE.bazel).
CONTROLLER_NAMES=(source-controller source-watcher kustomize-controller helm-controller) # upstream order
CONTROLLER_PIDS=() # running controller processes
HTTP_SERVER_PID="" # loopback git http server pid

# Print the pinned digest for one controller name.
controller_sha256() {
  case "$1" in
    source-controller) echo "fa70bc5955ec440ac3d6ca5d13c45160095a850098276f7ab2a66edaf310e5f6" ;;
    source-watcher) echo "3638dfa6ecb1dd226a68a376d20a93d95de741d04770215539f6cdda0c9a180b" ;;
    kustomize-controller) echo "30cdbd67a12291a352f2c57e3cdc4ff24cdb9442d36af55c4fa20ca8bee60e79" ;;
    helm-controller) echo "9abb3f49be03040f5f705c1a32e790c94e114b7c5cf2a05272ff3c35d0299a2f" ;;
    *) die "unknown controller: $1" ;;
  esac
}

# Stop controllers, the git server and the mock API; dump state on failure.
cleanup() {
  local status=$? # test exit status
  if ((status != 0)); then
    dump_state || true # keep state for artifacts
  fi
  local pid # controller pid
  for pid in "${CONTROLLER_PIDS[@]:-}"; do
    [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true # stop controllers
  done
  [[ -z "$HTTP_SERVER_PID" ]] || kill "$HTTP_SERVER_PID" 2>/dev/null || true # stop the git server
  server_stop # stop the mock API
}
trap cleanup EXIT # always tear down

need kubectl # the mock API is exercised through kubectl
need git # the source repo is a local git repository
need python3 # serves the repo over loopback git http-backend
need yq # parses the GHCR token JSON
ensure_build # the server binary must exist
ensure_catalog # the profile workload needs the catalog

server_start "$(network_for_workload)" 1 # rootless by default; K8S_IR_NETWORK overrides

FLUX_BIN_DIR="$WORK_DIR/flux-bin" # pinned controller and CLI binaries
mkdir -p "$FLUX_BIN_DIR" # binary dir

# Download the pinned flux CLI once.
if [[ ! -x "$FLUX_BIN_DIR/flux" ]]; then # first run
  curl -fsS "${CURL_RETRY[@]}" -o "$WORK_DIR/flux.tar.gz" "https://github.com/fluxcd/flux2/releases/download/v$FLUX_VERSION/flux_${FLUX_VERSION}_linux_amd64.tar.gz" # pinned release
  verify_sha256 "$WORK_DIR/flux.tar.gz" "$FLUX_SHA256" # integrity check
  tar -xzf "$WORK_DIR/flux.tar.gz" -C "$FLUX_BIN_DIR" flux # extract the CLI
  chmod +x "$FLUX_BIN_DIR/flux"
fi

# Download each pinned controller layer once.
for name in "${CONTROLLER_NAMES[@]}"; do
  [[ -x "$FLUX_BIN_DIR/$name" ]] && continue # already fetched
  digest="$(controller_sha256 "$name")" # pinned layer digest
  # Anonymous GHCR token; the pull scope is read-only.
  token="$(curl -fsS "${CURL_RETRY[@]}" "https://ghcr.io/token?service=ghcr.io&scope=repository:fluxcd/$name:pull" | yq eval '.token' -)"
  curl -fsS "${CURL_RETRY[@]}" -H "Authorization: Bearer $token" -o "$WORK_DIR/$name.tar.gz" "https://ghcr.io/v2/fluxcd/$name/blobs/sha256:$digest" # pinned blob
  verify_sha256 "$WORK_DIR/$name.tar.gz" "$digest" # integrity check
  tmp="$(mktemp -d)" # extract outside the target
  tar -xzf "$WORK_DIR/$name.tar.gz" -C "$tmp"
  mv "$tmp/usr/local/bin/$name" "$FLUX_BIN_DIR/$name" # move the executable
  chmod +x "$FLUX_BIN_DIR/$name"
  rm -rf "$tmp"
done

export KUBECONFIG="$KUBECONFIG_FILE" # controllers read the kubeconfig env var
export RUNTIME_NAMESPACE="flux-system" # matches the upstream controller setup

# Bootstrap: flux install --export emits all manifests; keep only the CRDs.
"$FLUX_BIN_DIR/flux" install --export --components-extra=source-watcher >"$WORK_DIR/flux-install.yaml" # full export
awk 'BEGIN { RS = "\n---\n" } /\nkind: CustomResourceDefinition\n/ { print "---\n" $0 "\n" }' "$WORK_DIR/flux-install.yaml" >"$WORK_DIR/flux-crds.yaml" # CRD documents only
{
  echo "apiVersion: v1"
  echo "kind: Namespace"
  echo "metadata:"
  echo "  name: flux-system"
  cat "$WORK_DIR/flux-crds.yaml"
} | k create --validate=false -f - # namespace plus CRDs

# Start the four controllers as plain local processes, as upstream gitops.py does.
start_controller() {
  local name="$1" # controller name
  local args=("--metrics-addr=0" "--health-addr=0" "--enable-leader-election=false" "--log-level=info") # quiet flags
  if [[ "$name" == source-* ]]; then # source controllers keep artifacts
    mkdir -p "$WORK_DIR/flux/$name" # storage dir
    local port # loopback storage endpoint
    port="$(free_port 21000 21999)"
    args+=("--storage-path=$WORK_DIR/flux/$name" "--storage-addr=127.0.0.1:$port" "--storage-adv-addr=127.0.0.1:$port")
  fi
  if [[ "$name" == "kustomize-controller" || "$name" == "helm-controller" ]]; then # upstream feature gate
    args+=("--feature-gates=ExternalArtifact=true")
  fi
  GOMAXPROCS=2 KUBE_FEATURE_WatchListClient=false "$FLUX_BIN_DIR/$name" "${args[@]}" >"$LOG_DIR/flux-$name.log" 2>&1 & # run
  CONTROLLER_PIDS+=("$!") # remember for cleanup
}
for name in "${CONTROLLER_NAMES[@]}"; do
  start_controller "$name"
done

# Seed a local bare git repo from the live profile, minus cilium.io/v2 documents.
git_dir="$WORK_DIR/git" # repo root
rm -rf "$git_dir" # start fresh
mkdir -p "$git_dir/work"
cp -R "$PROFILE_DIR" "$git_dir/work/integration" # seed from the profile
rm "$git_dir/work/integration/apps/canary/netpol.yaml" # k8s-ir refuses cilium.io/v2 writes here
awk '!/- netpol\.yaml$/ { print }' "$git_dir/work/integration/apps/canary/kustomization.yaml" >"$git_dir/work/integration/apps/canary/kustomization.yaml.tmp" # drop the resource line
mv "$git_dir/work/integration/apps/canary/kustomization.yaml.tmp" "$git_dir/work/integration/apps/canary/kustomization.yaml" # keep the edit
git -C "$git_dir/work" init --quiet --initial-branch=main # branch main
git -C "$git_dir/work" add -A
git -C "$git_dir/work" -c user.name=Integration -c user.email=integration@example.test commit --quiet -m "seed integration profile" # local identity only
git init --quiet --bare --initial-branch=main "$git_dir/repo.git" # bare target
git -C "$git_dir/work" push --quiet "$git_dir/repo.git" main # publish
rev="main@sha1:$(git -C "$git_dir/work" rev-parse HEAD)" # revision Flux must apply

# Serve the bare repo read-only over loopback http:// with git http-backend.
# The flux CLI only accepts ssh/http/https source URLs, exactly as upstream gitops.py does.
python3 "$(dirname "${BASH_SOURCE[0]}")/../git-http-server.py" "$git_dir" >"$LOG_DIR/git-http.log" 2>&1 & # loopback only
HTTP_SERVER_PID=$! # remember the server pid
http_port="" # bound port from the first stdout line
for i in $(seq 1 100); do # wait up to ~10s for the port line
  http_port="$(head -n 1 "$LOG_DIR/git-http.log" 2>/dev/null || true)" # read the port
  [[ -n "$http_port" ]] && break # port captured
  kill -0 "$HTTP_SERVER_PID" 2>/dev/null || die "git http server exited early; see $LOG_DIR/git-http.log" # crash check
  sleep 0.1
done
[[ -n "$http_port" ]] || die "git http server did not publish a port" # no port means failure
# Prove the repo is servable before Flux ever asks for it.
git ls-remote "http://127.0.0.1:$http_port/repo.git" >/dev/null || die "git http server does not serve repo.git" # preflight

# Create the source and the root Kustomization, as upstream bootstraps them.
source_yaml="$("$FLUX_BIN_DIR/flux" create source git flux-system --url="http://127.0.0.1:$http_port/repo.git" --branch=main --export)" # GitRepository
# Add the upstream timeout so a bad fetch fails fast instead of waiting for the default.
source_yaml="$(printf '%s\n' "$source_yaml" | awk '!done && $0 == "spec:" { print; print "  timeout: 15s"; done=1; next } { print }')" # timeout 15s
ks_yaml="$("$FLUX_BIN_DIR/flux" create ks flux-system --export --prune --source=Git/flux-system --path=integration/flux)" # root Kustomization
printf '%s\n---\n%s\n' "$source_yaml" "$ks_yaml" | k create --validate=false -f - # apply both

# Wait for the root Kustomization to report the seeded revision.
i=0 # poll counter
ready="" # Ready condition status
last="" # lastAppliedRevision
while ((i < 1200)); do # 120s deadline
  sleep 0.1
  i=$((i + 1))
  ready="$(k -n flux-system get kustomization flux-system -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)" # Ready status
  last="$(k -n flux-system get kustomization flux-system -o jsonpath='{.status.lastAppliedRevision}' 2>/dev/null || true)" # applied revision
  if [[ "$ready" == "True" && "$last" == "$rev" ]]; then
    break # reconciled
  fi
  for pid in "${CONTROLLER_PIDS[@]}"; do # controller liveness check
    kill -0 "$pid" 2>/dev/null || die "a Flux controller exited early; see $LOG_DIR" # crash detection
  done
done
if [[ "$ready" != "True" || "$last" != "$rev" ]]; then # reconcile failed or timed out
  for name in "${CONTROLLER_NAMES[@]}"; do # show why
    log "tail of flux-$name.log"
    tail -n 40 "$LOG_DIR/flux-$name.log" 2>/dev/null || true
  done
  die "Kustomization did not reconcile to $rev (last=$last ready=$ready)" # timeout
fi

k get namespace canary # Flux applied the profile

log "06-flux-reconcile passed" # success
