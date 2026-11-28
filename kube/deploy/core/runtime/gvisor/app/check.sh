#!/bin/sh
set -eu
. /scripts/release.conf
check_release() {
  release=$1
  test -x "/host/releases/$release/containerd-shim-runsc-v1"
  test -x "/host/releases/$release/gvisor-bin/gvisor_sentry"
  "/host/releases/$release/runsc" --version | grep -Fx "runsc version release-$release"
}
check_release "$version"
if [ ! -L /host/current ]; then
  echo "Invalid current runtime link" >&2; exit 1
fi
current=$(readlink /host/current)
case "$current" in releases/*) current_version=${current#releases/} ;; *) echo "Invalid current target" >&2; exit 1 ;; esac
case "$current_version" in *[!0-9.]*|.*|*..*|'') echo "Invalid current version" >&2; exit 1 ;; esac
check_release "$current_version"
