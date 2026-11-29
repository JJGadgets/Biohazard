#!/bin/sh
set -eu
# Run only after draining the node and removing all gVisor sandboxes.
version=${1:?Usage: activate.sh VERSION}
case "$version" in *[!0-9.]*|.*|*..*|'') echo "Invalid version" >&2; exit 1 ;; esac
test -x "/host/releases/$version/runsc"
test -x "/host/releases/$version/containerd-shim-runsc-v1"
test -x "/host/releases/$version/gvisor-bin/gvisor_sentry"
"/host/releases/$version/runsc" --version | grep -Fx "runsc version release-$version"
if [ -e /host/current ] && [ ! -L /host/current ]; then
  echo "Refusing to replace non-symlink current" >&2; exit 1
fi
tmp=$(mktemp -d /host/.activation.XXXXXX)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
ln -s "releases/$version" "$tmp/current"
mv -Tf "$tmp/current" /host/current
rmdir "$tmp"
trap - EXIT HUP INT TERM
echo "Activated $version"
