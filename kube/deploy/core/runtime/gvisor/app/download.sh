#!/bin/sh
set -eu
. /scripts/release.conf
case "$(uname -m)" in
  x86_64) arch=x86_64; hash=$x86_64_hash ;;
  aarch64) arch=aarch64; hash=$aarch64_hash ;;
  *) echo "Unsupported architecture" >&2; exit 1 ;;
esac
curl --disable --fail --show-error --proto '=https' --retry 5 --connect-timeout 15 --max-time 300 --output /download/gvisor.tar.bz2 "https://storage.googleapis.com/gvisor/releases/release/$version/$arch/gvisor.tar.bz2"
echo "$hash  /download/gvisor.tar.bz2" | sha256sum -c -
