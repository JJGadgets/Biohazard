#!/bin/sh
set -eu
. /scripts/release.conf
case "$(uname -m)" in
  x86_64) hash=$x86_64_hash ;;
  aarch64) hash=$aarch64_hash ;;
  *) echo "Unsupported architecture" >&2; exit 1 ;;
esac
echo "$hash  /download/gvisor.tar.bz2" | sha256sum -c -
mkdir -p /host/releases
if [ ! -e "/host/releases/$version" ]; then
  stage=$(mktemp -d /host/releases/.staging.XXXXXX)
  trap 'rm -rf "$stage"' EXIT HUP INT TERM
  tar -xjf /download/gvisor.tar.bz2 -C "$stage" --no-same-owner
  test -x "$stage/runsc"
  test -x "$stage/containerd-shim-runsc-v1"
  test -x "$stage/gvisor-bin/gvisor_sentry"
  "$stage/runsc" --version | grep -Fx "runsc version release-$version"
  chmod -R go-w "$stage"
  chmod 755 "$stage"
  mv -T "$stage" "/host/releases/$version"
  trap - EXIT HUP INT TERM
fi
if [ ! -e /host/current ] && [ ! -L /host/current ]; then
  /scripts/activate.sh "$version"
fi
/scripts/check.sh
echo "Staged $version; current is $(readlink /host/current)"
exec sleep infinity
